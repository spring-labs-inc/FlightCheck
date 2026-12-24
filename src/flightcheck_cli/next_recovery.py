"""Foreground browser-machine recovery for one explicitly authorized Next route.

The runtime directory belongs to the viewing context. Its opening journal and
locks are disposable; startup and retention policy are deliberately external.
"""
import argparse
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from http.client import HTTPException
import hashlib
import json
import os
from pathlib import Path
from queue import Queue, Empty
import re
import socket
import stat
import subprocess
import threading
import time
import uuid
import webbrowser

from .next_card import PROTOCOL, flight_id, private_directory
from .next_card_server import RECOVERY_PROTOCOL, card_url, probe, probe_page
from .next_controller import Blocked, atomic_write, locked, require


def validate_view_binding(route_id, profile, profile_digest):
    require(isinstance(route_id, str) and re.fullmatch(r"[0-9a-f]{64}", route_id), "Invalid worker Registry route identity")
    require(isinstance(profile, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", profile),
            "Select an existing authorized SSH profile alias")
    require(profile_digest == "" or isinstance(profile_digest, str) and re.fullmatch(r"[0-9a-f]{64}", profile_digest),
            "Invalid authorized SSH profile fingerprint")


@dataclass(frozen=True)
class ViewingRoute:
    flight_id: str
    route_id: str
    profile: str
    worker_port: int
    browser_port: int
    protocol: str = RECOVERY_PROTOCOL
    card_protocol: str = PROTOCOL
    profile_digest: str = ""

    def __post_init__(self):
        flight_id(self.flight_id)
        validate_view_binding(self.route_id, self.profile, self.profile_digest)
        require(all(type(port) is int and 0 < port <= 65535 for port in (self.worker_port, self.browser_port)), "Use exact loopback ports")
        require(self.protocol == RECOVERY_PROTOCOL and self.card_protocol == PROTOCOL,
                "Incompatible worker or browser recovery capability; use matching verified Next helpers")

    @classmethod
    def from_worker(cls, observation, profile, browser_port, profile_digest=""):
        require(isinstance(observation, dict) and observation.get("endpoint_available") is True and observation.get("protocol") == PROTOCOL
                and observation.get("recovery_protocol") == RECOVERY_PROTOCOL,
                "Worker publication requires a matching verified recovery capability")
        return cls(observation["flight_id"], observation["route_id"], profile, observation["port"], browser_port,
                   observation["recovery_protocol"], observation["protocol"], profile_digest)

    @property
    def url(self):
        return card_url(self.browser_port, self.flight_id)


def viewing_journal(path, route, *, create=False):
    """Read or reserve the existing opening journal while holding the flight lock."""
    expected = asdict(route)
    require(not path.is_symlink(), "Viewing journal must be a private regular file")
    if path.exists():
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "Viewing journal must be a private regular file")
        record = json.loads(path.read_text(encoding="utf-8"))
        require(isinstance(record, dict) and record.get("route") == expected,
                "Viewing authorization differs from the existing exact route")
        require(record.get("opening") in ("none", "requested"), "Invalid opening journal")
        return record
    require(create, "Existing viewing journal unavailable; reconcile explicitly")
    record = {"route": expected, "opening": "none", "opening_result": None}
    atomic_write(path, record)
    return record


def profile_fingerprint(profile):
    """Resolve only the explicitly selected, already trusted profile.

    Effective configuration is private. Refuse configured additional forwards
    to keep the source connector scoped to the one authorized local endpoint.
    """
    require(isinstance(profile, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", profile),
            "Select an existing authorized SSH profile alias")
    result = subprocess.run(["ssh", "-G", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", profile],
                            capture_output=True, timeout=5)
    require(result.returncode == 0 and result.stdout, "Authorized SSH profile could not be resolved")
    entries = result.stdout.decode("utf-8").splitlines()
    require(not any(line.split(" ", 1)[0] in ("localforward", "remoteforward", "dynamicforward") for line in entries),
            "Selected SSH profile defines additional forwards; use an authorized scoped profile")
    return hashlib.sha256(result.stdout).hexdigest()


class OpenSSHForward:
    """Only a foreground-owned outbound, loopback-only forwarding process."""
    def __init__(self, route):
        self.route = route
        self.process = None

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def start(self):
        require(not self.alive(), "The owned forward is already running")
        require(self.route.profile_digest and profile_fingerprint(self.route.profile) == self.route.profile_digest,
                "SSH profile identity changed or is unverified; owner reconciliation required")
        # Refuse any pre-existing listener, even a matching HTTP response. The
        # browser machine must not adopt or stop a process it did not launch.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            try:
                listener.bind(("127.0.0.1", self.route.browser_port))
            except OSError as error:
                raise Blocked("Browser loopback port is occupied; reconcile the selected route") from error
        forward = f"127.0.0.1:{self.route.browser_port}:127.0.0.1:{self.route.worker_port}"
        self.process = subprocess.Popen([
            "ssh", "-N", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5",
            "-o", "ServerAliveCountMax=2", "-o", "ControlMaster=no", "-o", "ControlPath=none",
            "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "PermitLocalCommand=no",
            "-o", "ForkAfterAuthentication=no", "-o", "GatewayPorts=no", "-L", forward, self.route.profile,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def close(self):
        if self.alive():
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self.process = None


class RecoveryOwner:
    """One local viewing context, with a fixed route and bounded foreground retry."""
    def __init__(self, runtime, route, transport, *, clock=time.time, monotonic=time.monotonic, healthy_interval=3):
        self.runtime = private_directory(runtime)
        self.route = route
        self.transport = transport
        self.clock = clock
        self.monotonic = monotonic
        require(0 < healthy_interval <= 5, "Invalid healthy route observation interval")
        self.healthy_interval = healthy_interval
        self.page_checked = None
        self.page_observed_at = None
        self.path = self.runtime / (route.flight_id + ".view.json")
        self.stack = None
        self.record = None
        self.retry_at = 0
        self.delay = 1
        self.last = None
        self.generation = None
        self.forward_generation = None
        self.guard = threading.Lock()

    def __enter__(self):
        require(self.stack is None, "Recovery context already active")
        stack = ExitStack()
        try:
            # The flight lock fences overlapping owners; the port lock also
            # prevents a neighboring flight in this context from using it.
            for name in (self.route.flight_id, f"port-{self.route.browser_port}"):
                try:
                    stack.enter_context(locked(self.runtime / (name + ".recovery.lock"), nonblocking=True))
                except Blocked:
                    raise Blocked("A recovery owner already holds this flight or browser port") from None
            self.record = viewing_journal(self.path, self.route, create=True)
            self.stack = stack
            self.generation = str(uuid.uuid4())
            self.forward_generation = None
            self.page_checked = self.page_observed_at = None
            self.retry_at = 0
            self.delay = 1
            self.last = None
            return self
        except BaseException:
            stack.close()
            raise

    def __exit__(self, *args):
        with self.guard:
            try:
                self.transport.close()
            finally:
                self.stack.close()
                self.stack = None

    def _active(self):
        require(self.stack is not None, "Recovery owner no longer holds the viewing lease")

    def tick(self, opener=None, *, authorized=None):
        """One bounded observation/recovery step. Publication is always read-only."""
        with self.guard:
            return self._tick(opener, authorized)

    def _tick(self, opener, authorized=None):
        self._active()
        if self.monotonic() < self.retry_at:
            return {**self.last, "opening_requested": False, "retry_deferred": True}
        endpoint = None
        page_available = None
        warning = None
        try:
            if not self.transport.alive():
                self.transport.start()
                self.forward_generation = str(uuid.uuid4())
                self.page_checked = self.page_observed_at = None
            if self.transport.alive():
                endpoint = probe(self.route.browser_port, self.route.flight_id, self.route.route_id, timeout=1, recovery=True)
                require(self.transport.alive(), "Forward exited during endpoint verification")
                # A page observation is separate from both a projection and an actual render.
                if self.page_checked is None or self.monotonic() - self.page_checked >= 15:
                    try:
                        page_available = probe_page(self.route.browser_port, self.route.flight_id, self.route.route_id, timeout=1)
                        self.page_checked = self.monotonic()
                        self.page_observed_at = self.clock()
                    except (Blocked, HTTPException, OSError, ValueError):
                        page_available = False
                        self.page_checked = self.page_observed_at = None
                        warning = "Matching card page unavailable"
                else:
                    page_available = True
        except (Blocked, HTTPException, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as error:
            endpoint = None
            warning = str(error)[:180] if isinstance(error, Blocked) else "Selected browser route unavailable"
        if endpoint is None:
            self.page_checked = self.page_observed_at = None
            self.retry_at = self.monotonic() + self.delay
            self.delay = min(self.delay * 2, 8)
        else:
            self.retry_at = self.monotonic() + self.healthy_interval
            self.delay = 1
        attempted = False
        if (endpoint and page_available and opener is not None and self.record["opening"] == "none" and
                (authorized is None or authorized())):
            # Journal before dispatch. A lost reply or queued opening is
            # uncertain and must survive an owner replacement in this context.
            self.record["opening"] = "requested"
            self.record["opening_result"] = "unknown"
            atomic_write(self.path, self.record)
            attempted = True
            # The native opener may queue indefinitely. Bound its observation
            # and retain the durable uncertain attempt even if it later completes.
            replies = Queue(maxsize=1)
            def request_open():
                try:
                    outcome = opener(self.route.url)
                    replies.put("returned-true" if outcome is True else "returned-false" if outcome is False else "returned")
                except Exception:
                    replies.put("unknown")
            threading.Thread(target=request_open, daemon=True).start()
            try:
                self.record["opening_result"] = replies.get(timeout=2)
                atomic_write(self.path, self.record)
            except Empty:
                warning = "Opening request outcome unknown"
            if self.record["opening_result"] == "unknown":
                warning = "Opening request outcome unknown"
        self.last = {"flight_id": self.route.flight_id, "route_id": self.route.route_id,
                     "observed_at": self.clock(), "card_url": self.route.url,
                     "recovery_generation": self.generation, "forward_generation": self.forward_generation,
                     "forward_running": self.transport.alive(), "endpoint": endpoint, "page_available": page_available,
                     "page_observed_at": self.page_observed_at,
                     "opening_requested": attempted, "opening_history": self.record["opening"],
                     "opening_result": self.record.get("opening_result"),
                     "rendered_revision": None, "foreground_visible": None, "warning": warning}
        return self.last

    def maintain(self, stop, opener=None, report=None, *, authorized=None):
        """Caller owns the foreground lifetime; no startup or background registration."""
        previous = None
        while not stop.is_set() and (authorized is None or authorized()):
            observation = self.tick(opener, authorized=authorized)
            changed = {key: value for key, value in observation.items() if key != "observed_at"}
            if report is not None and changed != previous:
                report(observation)
            previous = changed
            stop.wait(max(0.05, self.retry_at - self.monotonic()))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Foreground Next browser-machine recovery (explicit scoped viewing authorization)")
    parser.add_argument("--runtime-dir", required=True, type=Path, help="Existing private disposable browser runtime directory")
    selected = parser.add_mutually_exclusive_group(required=True)
    selected.add_argument("--route", type=Path, help="Owner-selected exact worker and browser route JSON")
    selected.add_argument("--worker-observation", type=Path, help="Verified worker serve observation supplied by the authorized host")
    parser.add_argument("--profile", help="Existing authorized SSH profile for the worker observation")
    parser.add_argument("--browser-port", type=int, help="Selected browser-machine loopback port for the worker observation")
    parser.add_argument("--open", action="store_true", help="Authorize one browser opening request in this viewing context")
    args = parser.parse_args(argv)
    try:
        if args.worker_observation:
            route = ViewingRoute.from_worker(json.loads(args.worker_observation.read_text(encoding="utf-8")), args.profile, args.browser_port)
            route = replace(route, profile_digest=profile_fingerprint(route.profile))
        else:
            require(args.profile is None and args.browser_port is None, "Use the exact stored route without overrides")
            descriptor = json.loads(args.route.read_text(encoding="utf-8"))
            require(isinstance(descriptor, dict) and set(descriptor) == {"flight_id", "route_id", "profile", "worker_port", "browser_port", "protocol", "card_protocol", "profile_digest"},
                    "Use the explicit current recovery capability and exact route descriptor")
            route = ViewingRoute(**descriptor)
        require(route.profile_digest, "Select an owner-authorized verified SSH profile")
        with RecoveryOwner(args.runtime_dir, route, OpenSSHForward(route)) as owner:
            owner.maintain(threading.Event(), webbrowser.open if args.open else None,
                           lambda value: print(json.dumps(value, sort_keys=True), flush=True))
    except KeyboardInterrupt:
        return 0
    except (Blocked, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"ok": False, "reason": str(error)[:180]}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
