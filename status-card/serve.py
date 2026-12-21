"""Serve the FlightCheck status card on IPv4 loopback with no write routes."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit

from appearance import resolve_appearance, stylesheet
from task_details import issue_stages
from task_status import read_task, task_path
from progress import freshness_observation
from runtime_resources import Runtime

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/card.css": ("card.css", "text/css; charset=utf-8"),
    "/shared.css": ("shared.css", "text/css; charset=utf-8"),
    "/card.js": ("card.js", "text/javascript; charset=utf-8"),
    "/flightcheck-wordmark.svg": ("../docs/flightcheck-wordmark-tm-dark.svg", "image/svg+xml"),
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
)


class StatusHandler(BaseHTTPRequestHandler):
    def allowed_request(self):
        """Reject rebinding origins; forwarding may use another loopback port."""
        def loopback(value, origin=False):
            if not value or any(char.isspace() or ord(char) < 32 for char in value):
                return False
            try:
                route = urlsplit(value if origin else "http://" + value)
                port = route.port
                host = route.hostname
                authority = "[::1]" if host == "::1" else host
                if port is not None:
                    authority += f":{port}"
                return (route.scheme == "http" and host in ("127.0.0.1", "localhost", "::1")
                        and route.netloc == authority and port != 0
                        and not route.path and not route.query and not route.fragment)
            except (ValueError, TypeError):
                return False
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        target = self.requestline.split()[1]
        if (not target.startswith("/") or target.startswith("//")
                or len(hosts) != 1 or not loopback(hosts[0])
                or (origins and (len(origins) != 1 or not loopback(origins[0], origin=True)))):
            self.reply(403, b"Use a loopback Host and, when supplied, a loopback HTTP Origin.\n",
                       "text/plain; charset=utf-8")
            return False
        return True

    def do_GET(self):
        if not self.allowed_request():
            return
        path = urlsplit(self.path).path
        if self.server.task_route and path.startswith(self.server.task_route + "settings/"):
            adapter = self.settings_request()
            if adapter is not None:
                adapter.do_GET()
                return
            self.settings_unavailable()
            return
        if self.server.task_route:
            route = self.server.task_route
            if path == f"{route}status.json":
                self.task_status()
                return
            if path == f"{route}appearance.css":
                _, appearance = self.appearance_policy()
                self.reply(200, stylesheet(appearance), "text/css; charset=utf-8")
                return
            assets = {
                route: ("task.html", "text/html; charset=utf-8"),
                "/task.js": ("task.js", "text/javascript; charset=utf-8"),
                "/card.css": ASSETS["/card.css"],
                "/shared.css": ASSETS["/shared.css"],
                "/flightcheck-wordmark.svg": ASSETS["/flightcheck-wordmark.svg"],
                route + "settings/": ("settings.html", "text/html; charset=utf-8"),
                route + "settings/settings.js": ("settings.js", "text/javascript; charset=utf-8"),
                route + "settings/card.css": ASSETS["/card.css"],
                route + "settings/shared.css": ASSETS["/shared.css"],
                route + "settings/settings.css": ("settings.css", "text/css; charset=utf-8"),
            }
        else:
            if path == "/status.json":
                self.json_status(self.server.snapshot)
                return
            assets = ASSETS
        if path in assets:
            filename, content_type = assets[path]
            try:
                body = (ROOT / filename).read_bytes()
            except FileNotFoundError:
                pass
            else:
                self.reply(200, body, content_type)
                return
        self.reply(404, b"Not found.\n", "text/plain; charset=utf-8")

    do_HEAD = do_GET

    def task_status(self):
        try:
            snapshot = read_task(self.server.task_file)
            if task_path(snapshot["task"]) != self.server.task_route:
                raise ValueError("Snapshot belongs to a different task")
        except (OSError, ValueError):
            self.reply(503, b"Task snapshot unavailable.\n", "text/plain; charset=utf-8")
            return
        snapshot["issue_stages"] = issue_stages(snapshot)
        freshness = freshness_observation(snapshot)
        if freshness is not None:
            snapshot["freshness"] = freshness
        snapshot.pop("tracked_flights", None)
        policy, appearance = self.appearance_policy("http://" + self.headers["Host"])
        snapshot.update(policy)
        if policy.get("card_theme") is not None:
            snapshot["card_appearance"] = appearance
        snapshot.pop("card_theme", None)
        status = 503 if snapshot["mode"] == "flight" and not snapshot["completeness"]["ready"] else 200
        self.json_status(snapshot, status)

    def appearance_policy(self, origin=None):
        policy = self.project_policy(origin)
        preference = policy.get("card_theme")
        return policy, resolve_appearance(preference) if preference is not None else None

    def project_policy(self, origin):
        route_path = self.server.task_file.parent / "reply-route.json"
        unavailable = {"browser_settings_enabled": False, "card_theme": None,
                       "settings_unavailable_reason": "Settings connection unavailable. Reopen Settings from verified project control."}
        try:
            try:
                route_mode = route_path.lstat().st_mode
            except FileNotFoundError:
                # A genuinely standalone publication can follow system colors.
                # Losing a previously observed or privately registered route
                # leaves the project preference unknown.
                if getattr(self.server, "appearance_route_observed", False):
                    return unavailable
                for name in ("monitor.json", "settings-session.json"):
                    try:
                        (route_path.parent / name).lstat()
                        return unavailable
                    except FileNotFoundError:
                        continue
                return {"browser_settings_enabled": False, "card_theme": "system",
                        "settings_unavailable_reason": unavailable["settings_unavailable_reason"]}
            if not stat.S_ISREG(route_mode):
                return unavailable
            route_info = json.loads(route_path.read_bytes())
            checkout = Path(route_info["checkout"])
            if not self.appearance_route_matches(route_info, checkout):
                return unavailable
            self.server.appearance_route_observed = True
            source = ROOT.parent / "src"
            if not (source / "flightcheck_cli/settings.py").exists():
                source = ROOT.parent / "cli"
            if str(source) not in sys.path:
                sys.path.insert(0, str(source))
            from flightcheck_cli.settings import policy_projection
            checkout = checkout.resolve()
            policy = policy_projection(checkout, origin, self.server.task_file)
            if "card_theme" in policy and policy.get("configuration_revision"):
                # A committed preference remains readable even when browser
                # editing or the Settings navigation connection is unavailable.
                self.server.appearance_configured_checkout = checkout
                return policy
            if "project" in policy:
                self.server.appearance_configured_checkout = checkout
                policy["card_theme"] = None
                return policy
            if self.appearance_project_configured(checkout):
                self.server.appearance_configured_checkout = checkout
                return unavailable
            if getattr(self.server, "appearance_configured_checkout", None) == checkout:
                # Complete loss of a previously observed project configuration
                # leaves its preference and Settings authority unavailable.
                return unavailable
            policy["card_theme"] = "system"
            return policy
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            return unavailable

    @staticmethod
    def appearance_project_configured(checkout):
        directory = checkout / ".flightcheck"
        try:
            if not stat.S_ISDIR(directory.lstat().st_mode):
                return True
        except FileNotFoundError:
            return False
        for name in ("project.json", "installation.json", "install.py"):
            try:
                (directory / name).lstat()
                return True
            except FileNotFoundError:
                continue
        return False

    def appearance_route_matches(self, route, checkout):
        if (self.server.task_route != f"/task/{route.get('task')}/"
                or not checkout.is_absolute() or not checkout.is_dir()):
            return False
        try:
            host = urlsplit(route.get("host_url", ""))
            return (host.scheme == "http" and host.hostname == "127.0.0.1"
                    and host.port == self.server.server_port and host.path == self.server.task_route
                    and not (host.username or host.password or host.query or host.fragment))
        except (ValueError, TypeError, AttributeError):
            return False

    def json_status(self, snapshot, status=200):
        body = json.dumps({**snapshot, "publicationPort": self.server.server_port}).encode()
        self.reply(status, body, "application/json; charset=utf-8")

    def do_POST(self):
        if not self.allowed_request():
            return
        if self.server.task_route and urlsplit(self.path).path.startswith(self.server.task_route + "settings/api/"):
            adapter = self.settings_request()
            if adapter is not None:
                adapter.do_POST()
                return
            self.settings_unavailable()
            return
        self.reply(405, b"Read-only endpoint.\n", "text/plain; charset=utf-8")

    def settings_unavailable(self):
        if self.command in ("GET", "HEAD") and urlsplit(self.path).path == self.server.task_route + "settings/":
            projection = self.project_policy("http://" + self.headers["Host"])
            if projection["browser_settings_enabled"] is False and not projection.get("settings_unavailable_reason"):
                text = "Browser Settings is disabled. Reopen Settings from verified project control after its owner re-enables browser access."
            else:
                text = "The trusted Settings context could not be verified. Return to Status and reopen Settings from verified project control."
            self.reply(403, ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Settings unavailable</title></head><body><main><h1>Settings unavailable</h1><p>' + text + '</p><p><a href="../">Return to Status</a></p></main></body></html>').encode(), "text/html; charset=utf-8")
            return
        self.reply(403, b'{"status":"context_unavailable","error":"Settings connection unavailable. Reopen Settings from verified project control."}', "application/json; charset=utf-8")

    def read_only(self):
        if not self.allowed_request(): return
        if self.server.task_route and urlsplit(self.path).path.startswith(self.server.task_route + "settings/"):
            adapter = self.settings_request()
            if adapter is not None: adapter.denied_method()
            else: self.settings_unavailable()
            return
        self.reply(405, b"Read-only endpoint.\n", "text/plain; charset=utf-8")

    do_PUT = read_only
    do_PATCH = read_only
    do_DELETE = read_only

    def settings_request(self):
        if not (self.server.task_file.parent / "settings-session.json").exists():
            return None
        import sys
        source = ROOT.parent / "src"
        if not (source / "flightcheck_cli/settings.py").exists():
            source = ROOT.parent / "cli"
            import hashlib
            try:
                state = json.loads((ROOT.parent / "installation.json").read_bytes())
                for name in ("__init__.py", "cli.py", "source.py", "transaction.py", "settings.py"):
                    path = source / "flightcheck_cli" / name
                    relative = ".flightcheck/cli/flightcheck_cli/" + name
                    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != state["files"][relative]["sha256"]:
                        return None
            except (OSError, ValueError, KeyError, TypeError):
                return None
        sys.path.insert(0, str(source))
        from flightcheck_cli.settings import card_request
        try:
            return card_request(self, ROOT)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 405:
            self.send_header("Allow", "GET, HEAD")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--task-status", type=Path, help="Private curated snapshot for one task")
    args = parser.parse_args()
    try:
        if args.task_status:
            snapshot = read_task(args.task_status)
            route = task_path(snapshot["task"])
        else:
            snapshot = json.loads((ROOT / "pilot.json").read_text(encoding="utf-8"))
            route = ""
    except (OSError, ValueError) as error:
        parser.error(str(error))
    with ThreadingHTTPServer(("127.0.0.1", args.port), StatusHandler) as server:
        server.snapshot = snapshot
        server.task_file = args.task_status
        server.task_route = route
        runtime = (Runtime("listener", snapshot["task"], args.task_status.resolve().parent,
                           port=server.server_port, checkout=snapshot.get("execution", {}).get("path"))
                   if args.task_status else None)
        print(f"FlightCheck status card at http://127.0.0.1:{server.server_port}{route or '/'}", flush=True)
        if runtime is None:
            server.serve_forever()
        else:
            server.timeout = .2
            while not runtime.stop_requested():
                server.handle_request()


if __name__ == "__main__":
    main()
