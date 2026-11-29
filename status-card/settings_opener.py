"""A project connection's browser-machine Settings opener.

The HTTP caller receives status only. The private bootstrap travels from the
trusted local/SSH issuer directly to the selected browser opener. This listener
neither proxies traffic nor grants authority to the requesting browser.
"""

from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit


OPEN_PATH = "/settings/open"
ACTION_HEADER = "X-FlightCheck-Settings-Open"
LIFETIME = 8 * 60 * 60


def origin(value):
    try:
        parsed = urlsplit(value)
        authority = "[::1]" if parsed.hostname == "::1" else parsed.hostname
        if parsed.port is not None:
            authority += ":" + str(parsed.port)
        if (parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
                or parsed.netloc != authority or parsed.port == 0 or parsed.path
                or parsed.query or parsed.fragment or any(c.isspace() or ord(c) < 32 for c in value)):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Settings opener needs an exact loopback browser origin") from None
    return value


def bootstrap_url(value, browser_origin, settings_path):
    """Accept only the issuer's fixed destination, never a caller's URL."""
    try:
        parsed = urlsplit(value)
        fragment = parse_qs(parsed.fragment, strict_parsing=True)
        if (parsed.scheme + "://" + parsed.netloc != browser_origin
                or parsed.path != settings_path or parsed.query
                or set(fragment) != {"bootstrap"} or len(fragment["bootstrap"]) != 1
                or not 32 <= len(fragment["bootstrap"][0]) <= 256):
            raise ValueError()
    except (ValueError, TypeError, AttributeError, KeyError):
        raise ValueError("Settings issuer returned an invalid private destination") from None
    return value


def open_owner_browser(private_url):
    # The secret travels only on the child stdin pipe, never argv or logs.
    # A timeout is an unconfirmed open, not permission to repeat it blindly.
    code = "import json,sys,webbrowser;v=json.load(sys.stdin);sys.exit(0 if webbrowser.open(v['url']) else 1)"
    try:
        result = subprocess.run([sys.executable, "-B", "-c", code], input=json.dumps({"url": private_url}),
                                text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class _BoundedServer(ThreadingHTTPServer):
    request_queue_size = 8
    daemon_threads = True

    def __init__(self, *args):
        self._slots = threading.BoundedSemaphore(8)
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class SettingsOpener:
    def __init__(self, browser_origin, settings_path, mint, *, authorize=None,
                 open_browser=None, expires_at=None, clock=time.time, monotonic=time.monotonic, port=0):
        self.origin = origin(browser_origin)
        if not isinstance(settings_path, str) or not settings_path.startswith("/project/") or not settings_path.endswith("/settings/"):
            raise ValueError("Settings opener needs the fixed project Settings path")
        self.settings_path, self.mint = settings_path, mint
        self.authorize = authorize or (lambda: True)
        self.open_browser = open_browser or open_owner_browser
        self.clock, self.monotonic = clock, monotonic
        self.expires_at = expires_at if expires_at is not None else clock() + LIFETIME
        if not clock() < self.expires_at <= clock() + LIFETIME:
            raise ValueError("Settings opener lifetime is unavailable")
        self._deadline = monotonic() + max(0, self.expires_at - clock())
        self._lock, self._opens = threading.Lock(), deque()
        self._last_open, self._last_success, self._closed = None, False, False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def setup(self):
                super().setup()
                self.connection.settimeout(5)

            def log_message(self, *args):
                pass  # Request values, SSH payloads and private URLs stay private.

            def allowed(self):
                return (self.path == OPEN_PATH
                        and self.headers.get_all("Host", []) == [outer.authority]
                        and self.headers.get_all("Origin", []) == [outer.origin])

            def send(self, status, data, preflight=False):
                raw = b"" if preflight else json.dumps(data, separators=(",", ":")).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                if self.headers.get_all("Origin", []) == [outer.origin]:
                    self.send_header("Access-Control-Allow-Origin", outer.origin)
                    self.send_header("Vary", "Origin")
                if preflight:
                    self.send_header("Access-Control-Allow-Methods", "GET, POST")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type, " + ACTION_HEADER)
                    self.send_header("Access-Control-Max-Age", "0")
                self.end_headers()
                if raw and self.command != "HEAD":
                    self.wfile.write(raw)

            def do_OPTIONS(self):
                methods = self.headers.get_all("Access-Control-Request-Method", [])
                requested = self.headers.get_all("Access-Control-Request-Headers", [])
                expected = {"content-type", ACTION_HEADER.lower()}
                if (not self.allowed() or methods not in (["POST"], ["GET"])
                        or len(requested) > 1 or (methods == ["POST"] and
                        (len(requested) != 1 or {x.strip().lower() for x in requested[0].split(",")} != expected))
                        or (methods == ["GET"] and requested and requested != [""])):
                    self.send(403, {"status": "denied"}); return
                status = outer.readiness()
                self.send(204 if status in ("ready", "unavailable") else 403, {"status": status},
                          preflight=status in ("ready", "unavailable"))

            def do_GET(self):
                if not self.allowed():
                    self.send(403, {"status": "denied"}); return
                status = outer.readiness()
                self.send(200 if status == "ready" else 503 if status == "unavailable" else 403, {"status": status})

            def do_POST(self):
                if (not self.allowed() or self.headers.get_all(ACTION_HEADER, []) != ["1"]):
                    self.send(403, {"status": "denied"}); return
                if (self.headers.get_all("Content-Length", []) != ["2"]
                        or self.headers.get_all("Content-Type", []) != ["application/json"]
                        or self.headers.get_all("Transfer-Encoding", []) or self.headers.get_all("Expect", [])):
                    self.send(400, {"status": "denied"}); return
                try:
                    if self.rfile.read(2) != b"{}":
                        self.send(400, {"status": "denied"}); return
                    code, result = outer.open()
                    self.send(code, result)
                except (OSError, ValueError):
                    self.send(503, {"status": "unavailable"})

            def do_HEAD(self):
                self.send(405, {"status": "denied"})
            do_PUT = do_HEAD
            do_PATCH = do_HEAD
            do_DELETE = do_HEAD

        self.server = _BoundedServer(("127.0.0.1", port), Handler)
        self.authority = "127.0.0.1:" + str(self.server.server_port)
        self.url = "http://" + self.authority + OPEN_PATH
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def readiness(self):
        if self._closed or self.clock() >= self.expires_at or self.monotonic() >= self._deadline:
            return "expired"
        try:
            return "ready" if self.authorize() else "denied"
        except PermissionError:
            return "denied"
        except (OSError, ValueError, TimeoutError):
            return "unavailable"

    def open(self):
        if not self._lock.acquire(blocking=False):
            return 409, {"status": "unavailable", "reason": "opening_in_progress"}
        try:
            state = self.readiness()
            if state not in ("ready", "unavailable"):
                return 403, {"status": state}
            # An explicit POST may restore interrupted Settings transport. Mint
            # must freshly verify policy/identity before any private opening.
            now = self.monotonic()
            if self._last_open is not None and now - self._last_open < 30:
                return ((200, {"status": "opening_requested"}) if self._last_success else
                        (503, {"status": "unavailable", "reason": "browser_open_unconfirmed"}))
            while self._opens and now - self._opens[0] >= 300:
                self._opens.popleft()
            if len(self._opens) >= 3:
                return 429, {"status": "unavailable", "reason": "opening_rate_limited"}
            self._last_open, self._last_success = now, False
            self._opens.append(now)
            # Mint rechecks live policy/identity after readiness and any reconnect.
            private = bootstrap_url(self.mint(), self.origin, self.settings_path)
            if self._closed or self.clock() >= self.expires_at or self.monotonic() >= self._deadline:
                return 403, {"status": "expired"}
            if not self.open_browser(private):
                return 503, {"status": "unavailable", "reason": "browser_open_unconfirmed"}
            self._last_success = True
            return 200, {"status": "opening_requested"}
        except PermissionError:
            return 403, {"status": "denied"}
        except (OSError, ValueError, TimeoutError):
            return 503, {"status": "unavailable"}
        finally:
            self._lock.release()

    def start(self):
        self.thread.start()
        return self

    def close(self):
        self._closed = True
        if self.thread.is_alive():
            self.server.shutdown()
            self.thread.join(timeout=3)
        self.server.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.close()
