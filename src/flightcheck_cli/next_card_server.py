"""Read-only loopback route and bounded, foreground-owned Next card recovery."""
import argparse
import hashlib
import io
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import tarfile
import threading
import time

from .next_card import CardStore, PROTOCOL, credential, flight_id, validate_projection, valid_time, LEASE_SECONDS
from .next_controller import Blocked, Controller, require


ROUTE = re.compile(r"/card/([a-f0-9-]{36})/(status\.json)?")
MAX_RESPONSE = 512 * 1024
RECOVERY_PROTOCOL = "flightcheck-next-recovery-v1"
ASSETS = {
    "/card.css": ("status-card/card.css", "text/css"),
    "/shared.css": ("status-card/shared.css", "text/css"),
    "/next-card.css": ("status-card/next-card.css", "text/css"),
    "/next-task.js": ("status-card/next-task.js", "text/javascript"),
    "/flightcheck-wordmark.svg": ("docs/flightcheck-wordmark-tm-dark.svg", "image/svg+xml"),
}
PAGE = "status-card/next-task.html"


def card_assets():
    """Load only the designated renderer and shared assets from this source or its verified bundle."""
    names = [PAGE] + [path for path, _ in ASSETS.values()]
    root = Path(__file__).resolve().parents[2]
    if not Path(__file__).with_name("manifest.json").is_file() and all((root / name).is_file() for name in names):
        return {name: (root / name).read_bytes() for name in names}
    from .source import bundle
    _, _, archive, _ = bundle()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as source:
        result = {}
        for name in names:
            member = source.getmember(name)
            require(member.isfile(), "Invalid packaged card resource")
            with source.extractfile(member) as stream:
                result[name] = stream.read()
        return result


def registry_route(store):
    return registry_route_for(store.registry)


def registry_route_for(registry):
    info = registry.stat()
    return hashlib.sha256(os.fsencode(registry) + f":{info.st_dev}:{info.st_ino}".encode()).hexdigest()


def card_url(port, identity):
    return f"http://127.0.0.1:{port}/card/{flight_id(identity)}/"


class CardHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_asset(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type + ("; charset=utf-8" if content_type.startswith("text/") or content_type == "application/json" else ""))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # A disconnected observer never changes the producer record.

    def do_GET(self):
        expected_host = self.headers.get("Host")
        match = ROUTE.fullmatch(self.path)
        if not self.server.admits(expected_host, match.group(1) if match else None) or self.headers.get("Origin") not in (None, "http://" + expected_host):
            self.send_error(403, "Use the exact local card route")
            return
        if self.path in ASSETS:
            filename, content_type = ASSETS[self.path]
            self.send_asset(self.server.assets[filename], content_type)
            return
        if not match:
            self.send_error(404)
            return
        try:
            identity = flight_id(match.group(1))
            if match.group(2) is None:
                self.server.store.load(identity)
                body = self.server.assets[PAGE].replace(b"__FLIGHT_ID__", identity.encode("ascii")).replace(
                    b"__ROUTE_ID__", self.server.route_id.encode("ascii"))
                self.send_asset(body, "text/html")
                return
            payload = self.server.store.view(identity)
            response = {**payload, "route_id": self.server.route_id, "recovery_protocol": RECOVERY_PROTOCOL}
            body = json.dumps(response, allow_nan=False).encode("utf-8")
            require(len(body) <= MAX_RESPONSE, "Projection exceeds the local response limit")
        except FileNotFoundError:
            self.send_error(404, "Unknown card identity")
            return
        except (Blocked, OSError, ValueError, TypeError, KeyError):
            self.send_error(503, "Card observation unavailable")
            return
        self.send_asset(body, "application/json")


class CardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, store, port, browser_port=None, viewing=None):
        self.store = store
        self.route_id = registry_route(store)
        self.assets = card_assets()
        self.viewing = viewing
        self.last_request = time.monotonic()
        super().__init__(("127.0.0.1", port), CardHandler)
        self.allowed_hosts = {f"127.0.0.1:{self.server_address[1]}"}
        if browser_port is not None:
            self.allowed_hosts.add(f"127.0.0.1:{browser_port}")

    def admits(self, host, identity):
        permitted = host in self.allowed_hosts or (self.viewing is not None and self.viewing.admits(host, identity))
        if permitted:
            self.last_request = time.monotonic()
        return permitted


def probe(port, identity, route_id, timeout=2, *, recovery=False):
    """An HTTP observation only. Neither a successful render nor a renewal."""
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", f"/card/{flight_id(identity)}/status.json")
        response = connection.getresponse()
        require(response.status == 200 and response.getheader("Content-Type", "").startswith("application/json"),
                "Endpoint did not return the expected card protocol")
        raw = response.read(MAX_RESPONSE + 1)
        require(len(raw) <= MAX_RESPONSE, "Oversized card endpoint response")
        data = json.loads(raw)
        require(data.get("protocol") == PROTOCOL and data.get("route_id") == route_id and data.get("flight_id") == identity,
                "Incompatible or wrong-flight card endpoint")
        if recovery:
            require(data.get("recovery_protocol") == RECOVERY_PROTOCOL,
                    "Incompatible worker recovery capability; use a matching verified Next helper")
        require(type(data.get("publication_revision")) is int and data["publication_revision"] > 0,
                "Endpoint did not return a valid publication revision")
        state = data.get("state")
        require(state in ("current", "updating", "degraded", "paused"), "Invalid card state")
        current = state == "current"
        require((data.get("last_coherent") is None) if current else (data.get("current") is None), "Invalid historical attribution")
        facts = validate_projection(data["current"] if current else data["last_coherent"])
        require(facts["flight_id"] == identity, "Wrong-flight publication facts")
        require(all(valid_time(data.get(key)) for key in ("published_at", "activity_at", "producer_expires_at", "server_time"))
                and data["activity_at"] <= data["published_at"]
                and data["producer_expires_at"] == data["published_at"] + LEASE_SECONDS
                and (not current or data["published_at"] <= data["server_time"] < data["producer_expires_at"]),
                "Invalid publication timestamps")
        route = card_url(port, identity)
        return {"endpoint_available": True, "protocol": PROTOCOL, "recovery_protocol": data.get("recovery_protocol"), "route_id": route_id,
                "flight_id": identity, "publication_revision": data["publication_revision"],
                "published_at": data["published_at"], "candidate": facts["candidate"], "port": port,
                "card_state": data["state"], "card_url": route, "endpoint_url": route + "status.json"}
    finally:
        connection.close()


def probe_page(port, identity, route_id, timeout=2):
    """Observe the matching HTML response independently of JSON or rendering."""
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", f"/card/{flight_id(identity)}/")
        response = connection.getresponse()
        require(response.status == 200 and response.getheader("Content-Type", "").startswith("text/html"),
                "Matching card page is unavailable")
        body = response.read(MAX_RESPONSE + 1)
        require(len(body) <= MAX_RESPONSE and f'data-flight="{identity}"'.encode() in body
                and f'data-route="{route_id}"'.encode() in body, "Page belongs to another card route")
        return True
    finally:
        connection.close()


class LocalCardHost:
    """One bounded listener owner in a foreground process, with no daemon or remote operations."""
    def __init__(self, store, port=0, browser_port=None):
        require(type(port) is int and 0 <= port <= 65535, "Invalid local card port")
        require(browser_port is None or type(browser_port) is int and 0 < browser_port <= 65535, "Invalid forwarded browser port")
        self.store = store
        self.port = port
        self.browser_port = browser_port
        self.server = None
        self.thread = None
        self.open_requests = set()
        self.lock = threading.Lock()
        self.route_id = registry_route(store)

    def _stop_listener(self):
        if self.server is not None:
            if self.thread.is_alive():
                self.server.shutdown()
                self.thread.join(timeout=3)
            self.server.server_close()
            self.server = self.thread = None

    def stop_listener(self):
        with self.lock:
            self._stop_listener()

    def ensure(self, identity):
        """Reuse only a verified compatible route; recover a stopped owned listener on the same port."""
        self.store.load(identity)  # Invalid/unknown identities cannot authorize a listener.
        with self.lock:
            if self.port:
                try:
                    return probe(self.port, identity, self.route_id)
                except (OSError, HTTPException):
                    pass  # No usable response; attempt to bind only the selected local port.
                # A responding incompatible endpoint is a Blocked error and is never replaced.
            self._stop_listener()
            try:
                self.server = CardServer(self.store, self.port, self.browser_port)
            except OSError as error:
                raise Blocked("Local card port is occupied or unavailable; select an authorized unused port") from error
            self.port = self.server.server_address[1]
            self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
            self.thread.start()
            try:
                return probe(self.port, identity, self.route_id)
            except (OSError, HTTPException, ValueError, Blocked):
                self._stop_listener()
                raise Blocked("Local card listener did not become available") from None

    def request_open(self, identity, opener):
        observation = self.ensure(identity)
        with self.lock:
            if identity in self.open_requests:
                return {**observation, "opening_requested": False, "already_requested": True}
            self.open_requests.add(identity)  # Retain an uncertain request; do not automatically repeat it.
        opener(observation["card_url"])
        return {**observation, "opening_requested": True, "already_requested": False}

    def maintain(self, identity, stop, interval=1):
        """Recover a stopped owned listener; the caller bounds the foreground lifetime."""
        delay = interval
        while not stop.wait(delay):
            with self.lock:
                listening = self.thread is not None and self.thread.is_alive()
            if not listening:
                try:
                    self.ensure(identity)
                except (Blocked, OSError, HTTPException, ValueError):
                    delay = min(delay * 2, 8)
                    continue
            delay = interval

    def close(self):
        self.stop_listener()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="FlightCheck-Next local card publisher and read-only route")
    parser.add_argument("--state-dir", required=True, type=Path, help="Same private Registry as the Next controller")
    parser.add_argument("--flight", required=True, help="Exact stable flight identity")
    commands = parser.add_subparsers(dest="command", required=True)
    publish = commands.add_parser("publish", help="Verify and publish using explicit producer authority")
    publish.add_argument("--checkout", required=True, type=Path)
    publish.add_argument("--producer-key", required=True, type=Path, help="Private producer credential file")
    commands.add_parser("status", help="Read the card observation without publishing or renewing")
    serve = commands.add_parser("serve", help="Keep a disposable loopback listener available in the foreground")
    serve.add_argument("--port", type=int, required=True, help="Explicit local port; 0 selects an unused port")
    serve.add_argument("--browser-port", type=int, help="Explicit authorized browser-machine loopback port")
    args = parser.parse_args(argv)
    try:
        identity = flight_id(args.flight)
        store = CardStore(args.state_dir)
        if args.command == "publish":
            result = store.publish(Controller(args.checkout, store.registry), identity, credential(args.producer_key))
        elif args.command == "status":
            result = store.view(identity)
        else:
            with LocalCardHost(store, args.port, args.browser_port) as host:
                print(json.dumps(host.ensure(identity), sort_keys=True), flush=True)
                # Foreground lifetime; only probe again if the owned listener stops.
                host.maintain(identity, threading.Event())
        print(json.dumps(result, sort_keys=True))
        return 0
    except KeyboardInterrupt:
        return 0
    except (Blocked, OSError, HTTPException, ValueError, TypeError, KeyError) as error:
        print(json.dumps({"ok": False, "reason": str(error)[:180]}, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
