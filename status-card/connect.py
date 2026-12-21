"""Start and verify an SSH card from the machine running the user's browser.

The remote worker cannot create a forward on this machine. Run this helper here;
it uses the existing SSH configuration and never changes it or exposes a bind.
"""

import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import select
import signal
import shutil
import tempfile
import shlex
import socket
import stat
import subprocess
import sys
import time
import uuid
import threading
import webbrowser
from urllib.parse import urlsplit

import maintainer
from task_status import task_id, validate_task_url


class ConnectionUnavailable(ValueError):
    def __init__(self, layer, message, *, next_action=None, inspection=None):
        super().__init__(message)
        self.layer = layer
        self.next_action = next_action
        self.inspection = inspection


def port(value):
    number = int(value)
    if not 1 <= number <= 65535:
        raise ValueError("Port must be between 1 and 65535")
    return number


def ssh_command(args, *, verbose=False):
    return ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
            "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "ForwardAgent=no",
            *(["-v"] if verbose else []), "--", args.ssh]


def qualify_profile(args):
    """Observe the browser machine's effective existing profile, never edit it."""
    result = subprocess.run(["ssh", "-G", "-o", "BatchMode=yes", "--", args.ssh],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8)
    fields = {}
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        if key in ("hostname", "user", "port") and key not in fields:
            fields[key] = value.strip()
    if result.returncode or set(fields) != {"hostname", "user", "port"}:
        raise ConnectionUnavailable("ssh-profile", "Existing SSH profile unavailable on " + socket.gethostname() + "; choose its configured worker connection once")
    fields["port"] = port(fields["port"])
    fields.update(authentication="unobserved", host_trust="unobserved",
                  host_key_fingerprint="unavailable", execution_host=socket.gethostname())
    return fields


def remote_path(value):
    if not value.startswith("/") or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Remote paths must be absolute paths without control characters")
    return value


def validate(args):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@:-]*", args.ssh):
        raise ValueError("Use an SSH host alias or user@hostname, without SSH options")
    remote_path(args.checkout)
    if args.remote_state_dir:
        remote_path(args.remote_state_dir)
    if args.details:
        remote_path(args.details)
    path = PurePosixPath(args.card_dir)
    if path.is_absolute() or ".." in path.parts or str(path) != args.card_dir:
        raise ValueError("Card directory must be a normalized relative path in the remote checkout")
    if args.remote_python.startswith("/"):
        remote_path(args.remote_python)
    elif not re.fullmatch(r"[A-Za-z0-9_][\w.-]*", args.remote_python):
        raise ValueError("Use a remote Python executable name or absolute path")


def ssh_failure(phase, code, diagnostic="", log=None):
    detail = " ".join("".join(c if c.isprintable() else " " for c in diagnostic).split())[-1000:]
    message = (f"{phase} failed (SSH exit code {code})" if code is not None else
               f"{phase} did not verify the expected task and candidate before the timeout")
    if detail:
        message += ": " + detail
    if log:
        message += "; SSH log: " + str(log)
    layer = "endpoint-readiness" if phase == "SSH forward" and code is None else "ssh-transport"
    if "Permission denied" in diagnostic:
        layer = "ssh-authentication"
    elif "Host key verification failed" in diagnostic or "HOST IDENTIFICATION HAS CHANGED" in diagnostic:
        layer = "ssh-host-trust"
    elif "Could not resolve hostname" in diagnostic:
        layer = "ssh-profile"
    elif "No such file" in diagnostic or "not found" in diagnostic:
        layer = "worker-helper"
    return ConnectionUnavailable(layer, message)


def prepare_remote(args, user_url=None, confirmation=None):
    command = [args.remote_python, "-B", str(PurePosixPath(args.card_dir) / "reply.py"),
               "prepare", "--task", args.task, "--execution", "remote", "--connection-adapter"]
    if args.title is not None:
        command += ["--title", args.title]
    if args.details:
        command += ["--details", args.details]
    if user_url:
        command += ["--user-url", user_url]
        command += ["--connection-confirmation", json.dumps(confirmation)]
        if getattr(args, "reconcile_route", False):
            command += ["--reconcile-route"]
    if args.remote_state_dir:
        command = ["env", "FLIGHTCHECK_STATE_DIR=" + args.remote_state_dir, *command]
    script = "cd " + shlex.quote(args.checkout) + " && " + shlex.join(command)
    result = subprocess.run(
        [*ssh_command(args), script],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
    )
    try:
        data = json.loads(result.stdout)
    except ValueError:
        raise ssh_failure("Remote preparation", result.returncode,
                          result.stderr or "No valid startup JSON; check SSH access and the installed card helper") from None
    if not isinstance(data, dict):
        raise ssh_failure("Remote preparation", result.returncode, "Startup response must be a JSON object")
    if (result.returncode not in (0, 1) or data.get("task") != args.task
            or data.get("publication") != "verified"
            or not isinstance(data.get("context"), dict)
            or not data.get("completeness", {}).get("ready")
            or not re.fullmatch(r"[a-f0-9]{64}", data.get("candidate", ""))):
        raise ValueError("Remote card is not ready: " + str(data.get("error") or data.get("guidance") or "SSH preparation failed"))
    validate_task_url(data.get("host_url", ""), args.task)
    return data


def connection_observation_remote(args, confirmation, renew=False, timeout=20):
    command = [args.remote_python, "-B", str(PurePosixPath(args.card_dir) / "reply.py"),
               "confirm-connection" if renew else "reject-connection", "--task", args.task, "--connection-adapter",
               "--connection-confirmation", json.dumps(confirmation)]
    if args.remote_state_dir:
        command = ["env", "FLIGHTCHECK_STATE_DIR=" + args.remote_state_dir, *command]
    script = "cd " + shlex.quote(args.checkout) + " && " + shlex.join(command)
    result = subprocess.run([*ssh_command(args), script],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    try:
        value = json.loads(result.stdout)
    except ValueError:
        raise ValueError("Connector observation update was not confirmed") from None
    if (result.returncode or not isinstance(value, dict)
            or value.get("status") not in (("connection-confirmed", "connection-superseded") if renew else
                                          ("connection-rejected", "connection-superseded")) or value.get("task") != args.task):
        raise ValueError("Connector observation update was not confirmed")
    return value


def reject_remote(args, confirmation, stopping_forward=False):
    connection_observation_remote(args, dict(confirmation, stopping_forward=stopping_forward), timeout=3)


class RetainedForward(ValueError):
    def __init__(self, process):
        super().__init__(f"Route rejection unavailable; retained this attempt's SSH forward PID {process.pid}. "
                         "Restore worker access before retrying cleanup; do not start a competing forward.")
        self.process = process


def available(number):
    with socket.socket() as probe:
        # SSH reuses a recently closed loopback listener. TIME_WAIT is not
        # an active port owner; use the same bind policy for this probe.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", number))
        except OSError:
            return False
    return True


def private_connection_directory(path, *, recovery=False):
    try:
        return maintainer.private_dir(path)
    except ValueError as error:
        if not recovery:
            raise
        try:
            metadata = path.lstat()
        except OSError:
            # The failed directory may have disappeared or changed ownership.
            # Retain the original privacy diagnostic when its identity is uncertain.
            raise error from None
        if (not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid()
                or not metadata.st_mode & 0o077):
            raise
        machine = socket.gethostname()
        instruction = "Make this directory private to the current user by removing group and other access (mode 0700)."
        raise ConnectionUnavailable(
            "browser-state-directory",
            f"On {machine}, the local browser state directory {path} is not private. {instruction}",
            next_action={"machine": machine, "context": "browser execution",
                         "action": "make-private-directory", "path": str(path), "instruction": instruction},
        ) from None


def connection_state(*, recovery=False):
    base = Path(os.environ.get("FLIGHTCHECK_STATE_DIR") or
                Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "flightcheck")
    if not base.is_absolute():
        raise ValueError("Connection state must use an absolute private directory")
    if base.is_symlink():
        raise ValueError("Connection state cannot use a symlink directory")
    return private_connection_directory(base, recovery=recovery).resolve()


def resolve_profile(args):
    """Resolve recorded transport; stage an explicit local-name reconciliation only."""
    args = argparse.Namespace(**vars(args))
    recovery = getattr(args, "recovery", False)
    if not getattr(args, "checkout", None) and not recovery:
        raise ValueError("Select the exact recorded flight checkout with --checkout; a transport profile cannot select execution ownership")
    profiles = connection_state(recovery=recovery) / "connection-profiles"
    name = getattr(args, "profile", None)
    if name and not re.fullmatch(r"[a-f0-9]{24}", name):
        raise ValueError("Choose the recorded 24-character connection profile ID")
    selected, renamed = [], []
    if profiles.exists():
        private_connection_directory(profiles, recovery=recovery)
        paths = [profiles / (name + ".json")] if name else sorted(profiles.glob("*.json"))
        for path in paths:
            if path.is_symlink() or path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
                raise ValueError("Connection profiles must remain private regular files")
            raw = path.read_bytes()
            value = json.loads(raw)
            settings = value.get("settings", {})
            if (value.get("schema") != 1 or not isinstance(value.get("context"), dict)
                    or not isinstance(settings, dict)):
                raise ValueError("Invalid saved connection profile; reconcile it explicitly")
            if not all(getattr(args, key, None) in (None, settings.get(key))
                       for key in ("ssh", "card_dir", "remote_python")):
                continue
            row = (path.stem, value, hashlib.sha256(raw).hexdigest())
            if value.get("browser_host") not in (None, socket.gethostname()):
                renamed.append(row)
            else:
                selected.append(row)
    staged = False
    if not selected and renamed:
        if not recovery or not getattr(args, "reconcile_route", False):
            reason = "The saved browser-machine name differs from " + socket.gethostname() + "; confirm the same physical machine before explicitly reconciling its existing connection, or select this machine's connection"
            if getattr(args, "reconcile_route", False):
                reason = "Reconcile the browser-machine name through flightcheck-card locally before using direct connect"
            raise ConnectionUnavailable("browser-host-identity", reason, next_action={"machine": socket.gethostname(), "context": "confirm same browser machine and explicitly reconcile or select its existing connection", "action": "confirm-browser-host-reconciliation", "codex": "$flightcheck-card", "claude": "/flightcheck-card"})
        if len(renamed) != 1:
            raise ConnectionUnavailable("browser-host-identity", "More than one saved connection has an earlier browser-machine name; choose the existing profile once before reconciliation")
        selected, staged = renamed, True
    checkout = getattr(args, "checkout", None)
    if recovery and checkout and not name:
        matching = [row for row in selected if row[1].get("discovery", {}).get("checkout") == checkout]
        if matching:
            selected = matching
    explicit = getattr(args, "ssh", None) and checkout and not name
    if explicit and not staged and (not recovery or getattr(args, "remote_state_dir", None)):
        if not selected or not any(row[1].get("browser_host_reconciliations") for row in selected):
            return args
        # Reuse still permits a distinct recorded flight checkout. The remote
        # identity preflight binds its repository before any preparation, and
        # opening callers separately bind task/candidate/route/session.
        if len(selected) != 1:
            raise ConnectionUnavailable("browser-host-identity", "Choose the existing connection once before direct connect after a browser-machine name reconciliation")
    if recovery and getattr(args, "ssh", None) and not selected:
        return args  # Existing first setup: discover the configured worker project.
    if recovery and len(selected) > 1 and not name and not staged:
        projects = [row[1] for row in selected]
        transports = [transport_identity(project) for project in projects]
        known_keys = {item[-1] for item in transports if item and item[-1] not in (None, "unavailable")}
        if (transports[0] and all(item and item[:-1] == transports[0][:-1] for item in transports)
                and len(known_keys) <= 1):
            profile = projects[0]
            args.ssh = profile["settings"]["ssh"]
            args.expected_ssh_profile = dict(profile["ssh_profile"])
            if known_keys:
                args.expected_ssh_profile["host_key_fingerprint"] = next(iter(known_keys))
            args.profile_context = {"host": profile["context"]["host"]}
            args.transport_projects = [{"context": project["context"],
                                        "checkout": project.get("discovery", {}).get("checkout")}
                                       for project in projects]
            return args
    if len(selected) != 1:
        raise ValueError("No unique compatible connection profile; run connect once on the browser machine with --ssh EXISTING_ALIAS and --checkout, or select --profile ID. No URL is needed.")
    ident, value, digest = selected[0]
    discovery = value.get("discovery", {})
    other_project = recovery and checkout and checkout != discovery.get("checkout")
    fields = ("ssh",) if other_project else ("ssh", "card_dir", "remote_python", "remote_state_dir")
    for key in fields:
        if getattr(args, key, None) is None and key in value["settings"]:
            setattr(args, key, value["settings"][key])
    args.profile = ident
    args.profile_context = value["context"]
    args.expected_ssh_profile = value.get("ssh_profile")
    args.browser_host_reconciliations = value.get("browser_host_reconciliations", [])
    args.discovery = {} if other_project else discovery
    if staged:
        expected = args.expected_ssh_profile
        if (not isinstance(value.get("browser_host"), str) or not value["browser_host"]
                or not isinstance(expected, dict)
                or any(not expected.get(key) for key in ("hostname", "user", "port"))
                or expected.get("authentication") != "verified" or expected.get("host_trust") != "verified"):
            raise ConnectionUnavailable("browser-host-identity", "The saved browser binding lacks a previously verified SSH profile; no automatic host-name adoption is available")
        args.pending_browser_host_reconciliation = {"profile": ident, "digest": digest,
            "from": value["browser_host"], "to": socket.gethostname(), "context": value["context"]}
    return args


def transport_identity(profile):
    """Compare verified transport independently of a profile's project."""
    ssh = profile.get("ssh_profile")
    host = profile["context"].get("host")
    alias = profile["settings"].get("ssh")
    if (not host or not alias or not isinstance(ssh, dict)
            or ssh.get("authentication") != "verified" or ssh.get("host_trust") != "verified"
            or any(not ssh.get(key) for key in ("hostname", "user", "port"))):
        return None
    return alias, host, ssh["hostname"], ssh["user"], ssh["port"], ssh.get("host_key_fingerprint")


def reconcile_browser_host(args):
    """Commit one explicitly staged local binding after read-only authentication."""
    pending = getattr(args, "pending_browser_host_reconciliation", None)
    if not pending:
        return
    if (not getattr(args, "reconcile_route", False) or pending["profile"] != args.profile
            or pending["to"] != socket.gethostname() or pending["context"] != args.profile_context
            or args.ssh_profile.get("authentication") != "verified"
            or args.ssh_profile.get("host_trust") != "verified"
            or any(args.expected_ssh_profile.get(key) != args.ssh_profile.get(key)
                   for key in ("hostname", "user", "port"))):
        raise ConnectionUnavailable("browser-host-identity", "Browser-machine name reconciliation needs the unchanged authenticated worker profile and project")
    profiles = maintainer.private_dir(connection_state() / "connection-profiles")
    lock_path = profiles / "profiles.lock"
    if lock_path.is_symlink():
        raise ValueError("Connection profile lock cannot be a symlink")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = profiles / (args.profile + ".json")
        if path.is_symlink() or path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
            raise ValueError("Connection profiles must remain private regular files")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != pending["digest"]:
            raise ConnectionUnavailable("browser-host-identity", "The selected connection changed during verification; retry explicit reconciliation without replacing it")
        value = json.loads(raw)
        if value.get("browser_host") != pending["from"] or value.get("context") != pending["context"]:
            raise ConnectionUnavailable("browser-host-identity", "The selected browser binding changed; no reconciliation was written")
        history = value.get("browser_host_reconciliations", [])
        if not isinstance(history, list):
            raise ValueError("Invalid private browser reconciliation provenance")
        provenance = {"profile": args.profile, "from": pending["from"], "to": pending["to"],
                      "context": pending["context"], "at": time.time(), "source": "explicit --reconcile-route"}
        value["browser_host"] = pending["to"]
        value["browser_host_reconciliations"] = [*history[-7:], provenance]
        maintainer.write_json(path, value)
        args.browser_host_reconciliations = value["browser_host_reconciliations"]
        args.pending_browser_host_reconciliation = None


def opening_context_matches(args, context):
    """Preserve an exact operation across its explicitly reconciled local name."""
    current = {"host": socket.gethostname(), "session": getattr(args, "session", None)}
    if context == current:
        return True
    if (not isinstance(context, dict) or set(context) != set(current)
            or context.get("session") != current["session"]):
        return False
    history = getattr(args, "browser_host_reconciliations", [])
    if not isinstance(history, list) or not isinstance(context.get("host"), str):
        return False
    # Follow only the existing bounded, explicitly verified same-profile chain.
    # The intent itself is never rewritten, including after another rename.
    names = {context["host"]}
    for row in history[-8:]:
        if (isinstance(row, dict) and row.get("profile") == getattr(args, "profile", None)
                and row.get("context") == getattr(args, "profile_context", None)
                and row.get("source") == "explicit --reconcile-route"
                and isinstance(row.get("from"), str) and isinstance(row.get("to"), str)
                and row["from"] in names):
            names.add(row["to"])
    return current["host"] in names


def remember_profile(args, remote):
    context = remote.get("context")
    if not isinstance(context, dict) or not context.get("host") or not context.get("repository"):
        return  # An absent identity cannot establish a reusable profile.
    context = {key: context[key] for key in ("host", "repository")}
    if getattr(args, "profile_context", context) != context:
        raise ValueError("Saved connection belongs to another host or repository; no route was adopted")
    settings = {key: getattr(args, key) for key in ("ssh", "card_dir", "remote_python", "remote_state_dir")}
    identity = {key: settings[key] for key in ("ssh", "card_dir", "remote_python")}
    key = hashlib.sha256(json.dumps([identity, context], sort_keys=True).encode()).hexdigest()[:24]
    profiles = maintainer.private_dir(connection_state() / "connection-profiles")
    # A flight override is not a new transport profile or a change to defaults.
    # Serialize first use so parallel flights cannot replace established defaults.
    lock_path = profiles / "profiles.lock"
    if lock_path.is_symlink():
        raise ValueError("Connection profile lock cannot be a symlink")
    with lock_path.open("a") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for path in profiles.glob("*.json"):
            if path.is_symlink() or path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
                raise ValueError("Connection profiles must remain private regular files")
            value = maintainer.read_json(path)
            saved = value.get("settings", {})
            if (value.get("schema") == 1 and value.get("context") == context
                    and isinstance(saved, dict)
                    and all(saved.get(k) == v for k, v in identity.items())):
                if value.get("browser_host") not in (None, socket.gethostname()):
                    raise ConnectionUnavailable("browser-host-identity", "The saved browser-machine name differs; use explicit same-machine profile reconciliation before continuing")
                # Extend the established profile in place; never replace its
                # transport defaults with a new flight's private state root.
                if getattr(args, "discovery", None) and not value.get("discovery"):
                    value["discovery"] = args.discovery
                if getattr(args, "ssh_profile", None):
                    value["ssh_profile"] = args.ssh_profile
                value["browser_host"] = socket.gethostname()
                maintainer.write_json(path, value)
                return
        path = profiles / (key + ".json")
        if path.exists() or path.is_symlink():
            raise ValueError("Connection profile identity conflicts; reconcile it explicitly")
        value = {"schema": 1, "settings": settings, "context": context, "browser_host": socket.gethostname(),
                 "discovery": getattr(args, "discovery", None) or
                 {"checkout": args.checkout, "card_dir": args.card_dir,
                  "remote_state_dir": args.remote_state_dir, "remote_python": args.remote_python}}
        if getattr(args, "ssh_profile", None):
            value["ssh_profile"] = args.ssh_profile
        maintainer.write_json(path, value)


def connection_directory(args, *, create=True):
    validate(args)
    base = connection_state()
    key = hashlib.sha256(json.dumps([args.ssh, args.checkout, args.card_dir, args.remote_state_dir, args.task]).encode()).hexdigest()[:24]
    root = base / "connections"
    if not create:
        if not root.exists():
            return None
        maintainer.private_dir(root)
        if not (root / key).exists():
            return None
    return maintainer.private_dir(maintainer.private_dir(root) / key)


def identify_remote(args):
    """Check a saved profile before any mutating remote preparation."""
    command = [args.remote_python, "-B", str(PurePosixPath(args.card_dir) / "reply.py"), "identify", "--task", args.task]
    script = "cd " + shlex.quote(args.checkout) + " && " + shlex.join(command)
    result = subprocess.run([*ssh_command(args), script],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    try:
        value = json.loads(result.stdout)
    except ValueError:
        raise ValueError("Read-only connection identity unavailable; no remote preparation attempted") from None
    if (result.returncode or not isinstance(value, dict) or value.get("status") != "identified"
            or value.get("task") != args.task or not isinstance(value.get("context"), dict)):
        raise ValueError("Read-only connection identity unavailable; no remote preparation attempted")
    return {key: value.get("context", {}).get(key) for key in ("host", "repository")}


def establish(args, directory, allow_start=True):
    with (directory / "connection.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        saved = maintainer.read_json(directory / "connection.json")
        expected = getattr(args, "profile_context", None)
        if expected is not None and identify_remote(args) != expected:
            raise ValueError("Saved connection belongs to another host or repository; no publication or forward was started")
        remote = prepare_remote(args)
        if expected is not None and {key: remote.get("context", {}).get(key) for key in ("host", "repository")} != expected:
            raise ValueError("Saved connection belongs to another host or repository; no forward was started")
        resume = getattr(args, "resume_request", None)
        if resume and any(remote.get(key) != resume[key] for key in ("candidate", "context")):
            raise ConnectionUnavailable("worker-candidate", "The current card changed after resume discovery; no forward was started")
        remote_port = urlsplit(remote["host_url"]).port
        local_port = args.local_port or saved.get("local_port") or remote_port
        port(local_port)
        if saved and (saved.get("local_port") != local_port or saved.get("remote_port") != remote_port) and not getattr(args, "reconcile_route", False):
            raise ValueError("The recorded route changed; reconcile the saved connection explicitly")
        if not saved and args.local_port is None and not available(local_port):
            # Ask the OS for one free loopback port; never scan or evict an owner.
            with socket.socket() as free:
                free.bind(("127.0.0.1", 0))
                local_port = free.getsockname()[1]
        url = maintainer.card_url(args.task, local_port)
        process = None
        confirmation = None
        try:
            live = (maintainer.current_card(args.task, local_port, remote["candidate"], remote_port)
                    if saved else None)
            if not live:
                if not allow_start:
                    raise ValueError("The existing route monitor owns recovery; wait for it or restore the recorded forward")
                if not available(local_port):
                    raise ValueError("The preserved local port is occupied or serves the wrong task/candidate; leave its owner running and restore the recorded forward")
                log_path = directory / "ssh.log"
                log_start = log_path.stat().st_size if log_path.exists() else 0
                process = start_forward(args, directory, local_port, remote_port)
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and process.poll() is None:
                    live = maintainer.current_card(args.task, local_port, remote["candidate"], remote_port)
                    if live:
                        break
                    time.sleep(.05)
                if not live or process.poll() is not None:
                    with log_path.open("rb") as log:
                        log.seek(max(log_start, log_path.stat().st_size - 4096))
                        diagnostic = log.read(4096).decode("utf-8", errors="replace")
                    raise ssh_failure("SSH forward", process.poll(), diagnostic, log_path)
            # Complete browser-side verification before making the worker route
            # usable. The worker atomically checks this exact identity at commit;
            # a changed candidate cannot acquire a fresh verification stamp.
            if not maintainer.current_card(args.task, local_port, remote["candidate"], remote_port):
                raise ValueError("Forwarded route changed before confirmation; retry on the same route")
            if not allow_start:
                # The live monitor retains transport ownership. A caller that
                # borrows its forward may refresh that proof, never replace it.
                owner = saved.get("confirmation")
                if (not isinstance(owner, dict) or not re.fullmatch(r"[a-f0-9]{32}", str(owner.get("attempt", "")))
                        or any(owner.get(key) != value for key, value in
                               (("user_url", url), ("host_url", remote["host_url"])))
                        or not isinstance(owner.get("context"), dict) or any(owner["context"].get(key) !=
                            remote.get("context", {}).get(key) for key in ("host", "repository"))):
                    raise ValueError("The live route monitor has no compatible attempt identity; wait for its ownership to end before reconnecting")
                route_confirmation = dict(owner, candidate=remote["candidate"])
                refreshed = connection_observation_remote(args, route_confirmation, renew=True)
                if refreshed["status"] != "connection-confirmed":
                    raise ValueError("The owning monitor's route changed; no new attempt was adopted")
                confirmed = dict(remote, user_url=url, context=owner["context"])
            else:
                confirmation = {key: remote.get(key) for key in ("candidate", "host_url", "context")}
                confirmation["attempt"] = uuid.uuid4().hex
                confirmation["user_url"] = url
                route_confirmation = confirmation
                confirmed = prepare_remote(args, url, confirmation=confirmation)
            args.connection_confirmation = route_confirmation
            if (confirmed.get("user_url") != url or confirmed["candidate"] != remote["candidate"]
                    or confirmed["host_url"] != remote["host_url"]
                    or confirmed.get("context") != route_confirmation.get("context")):
                raise ValueError("Remote card or forwarded route changed during verification; retry on the same route")
            current = {
                "task": args.task, "local_port": local_port, "remote_port": remote_port,
                "user_url": url, "candidate": remote["candidate"],
                "pid": process.pid if process else saved.get("pid"),
                "supervisor_pid": saved.get("supervisor_pid"),
                "helper_directory": saved.get("helper_directory"),
                "confirmation": route_confirmation,
                "request_at": saved.get("request_at", 0),
            }
            opening = saved.get("opening")
            if (saved.get("task") == args.task and isinstance(opening, dict)
                    and opening.get("url") == url and opening.get("candidate") == remote["candidate"]
                    and isinstance(opening.get("context"), dict)
                    and opening_context_matches(args, opening["context"])
                    and isinstance(saved.get("confirmation"), dict)
                    and saved["confirmation"].get("context") == route_confirmation.get("context")):
                # Every card connection writer uses connection.lock. This is
                # the current intent, not a stale pre-opening manifest copy.
                current["opening"] = opening
            confirmed.update(status="published", user_url=url, footer="FlightCheck: [&lt; status /&gt;](" + url + ")",
                             browser_reachability="verified", browser_rendering="unobserved",
                             guidance="Forwarded task and candidate verified on this machine. Open the status link in your regular browser.")
            remember_profile(args, confirmed)
            maintainer.write_json(directory / "connection.json", current)
            if isinstance(confirmed.get("context"), dict):
                args.profile_context = {key: confirmed["context"].get(key) for key in ("host", "repository")}
            return confirmed, process
        except BaseException:
            if confirmation is not None:
                try:
                    reject_remote(args, confirmation, stopping_forward=process is not None)
                except (OSError, ValueError, subprocess.SubprocessError):
                    if process and process.poll() is None:
                        raise RetainedForward(process)
            # Only a process created by this attempt belongs to us. A reused
            # route or unrelated port owner must never be signalled by PID.
            if process:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            raise



MONITOR_INTERVAL = 5
MONITOR_LIFETIME = 8 * 60 * 60
OWNER_LEASE = 120
STALE_AFTER = 30
RECOVERY_ATTEMPTS = 3
RECOVERY_DEADLINE = 15


def stop_child(process, timeout=7):
    # A saved PID is never an ownership handle. Only this runtime's child is.
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def release_forward(args, process):
    if process is None:
        return True
    confirmation = getattr(args, "connection_confirmation", None)
    if confirmation is not None:
        try:
            reject_remote(args, confirmation, stopping_forward=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            if process.poll() is None:
                print(str(RetainedForward(process)), file=sys.stderr, flush=True)
                return False
    stop_child(process)
    return True


def start_forward(args, directory, local_port, remote_port):
    from runtime_resources import Launch, await_registration
    forward = f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}"
    command = ["ssh", "-N", "-T", "-S", "none", "-o", "ControlMaster=no",
               "-o", "ControlPersist=no", "-o", "ForkAfterAuthentication=no",
               "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
               "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "ForwardAgent=no",
               "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
               "-L", forward, "--", args.ssh]
    task = getattr(args, "task", None) or "project-settings"
    launch = Launch("forward", task, directory)
    # The independent forward owner keeps the actual SSH child handle even
    # when its route supervisor ends or is interrupted.
    fd, request = tempfile.mkstemp(prefix="forward-", suffix=".json", dir=directory)
    with os.fdopen(fd, "w") as stream:
        json.dump({"command": command, "port": local_port, "task": task,
                   "checkout": args.checkout}, stream)
    process = None
    log_path = directory / "ssh.log"
    try:
        with log_path.open("ab") as log:
            log_start = log.tell()
            process = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "--own-forward", request],
                                       env=launch.environment, stdin=subprocess.DEVNULL, stdout=log,
                                       stderr=log, start_new_session=True)
        try:
            await_registration(process, directory, "forward", launch.generation)
        except BaseException as error:
            exit_code = process.poll()
            stop_child(process)
            launch.abandoned(process)
            if isinstance(error, ValueError) and exit_code is not None and exit_code != 0:
                with log_path.open("rb") as log:
                    log.seek(max(log_start, log_path.stat().st_size - 4096))
                    diagnostic = log.read(4096).decode("utf-8", errors="replace")
                raise ssh_failure("SSH forward", exit_code, diagnostic, log_path) from error
            raise
        return process
    except OSError:
        if process is None:
            launch.abandoned(None)
        raise
    finally:
        Path(request).unlink(missing_ok=True)


def own_forward(request):
    from runtime_resources import GENERATION, Runtime
    request = Path(request)
    data = json.loads(request.read_text())
    request.unlink(missing_ok=True)
    child = None

    def interrupted(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        environment = dict(os.environ)
        environment.pop(GENERATION, None)
        child = subprocess.Popen(data["command"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 env=environment)
        resource = Runtime("forward", data["task"], request.parent, port=data["port"],
                           checkout=data["checkout"], child_process=child)
        while child.poll() is None and not resource.stop_requested():
            time.sleep(.05)
        return child.returncode or 0
    finally:
        stop_child(child, timeout=3)


class RouteMismatch(ValueError):
    pass


def remote_observation(args, recover=False, timeout=4.5):
    command = [args.remote_python, "-B", str(PurePosixPath(args.card_dir) / "reply.py"),
               "recover" if recover else "observe", "--task", args.task, "--execution", "remote"]
    if args.remote_state_dir:
        command = ["env", "FLIGHTCHECK_STATE_DIR=" + args.remote_state_dir, *command]
    script = "cd " + shlex.quote(args.checkout) + " && " + shlex.join(command)
    result = subprocess.run(
        [*ssh_command(args), script],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    try:
        data = json.loads(result.stdout)
    except ValueError:
        raise ssh_failure("Remote observation", result.returncode, result.stderr) from None
    if isinstance(data, dict) and (data.get("error_code") == "wrong_task"
                                   or (data.get("task") is not None and data.get("task") != args.task)):
        raise RouteMismatch("Wrong remote task; leave its owner running")
    expected = getattr(args, "profile_context", None)
    if expected is not None and (not isinstance(data, dict)
            or {key: data.get("context", {}).get(key) for key in ("host", "repository")} != expected):
        raise RouteMismatch("Remote host or repository changed; leave its owner running")
    if result.returncode or not isinstance(data, dict) or data.get("task") != args.task:
        raise ValueError("Remote observation unavailable: " + str(data.get("error", "wrong task") if isinstance(data, dict) else "invalid response"))
    return data


def forward_snapshot(number, task, timeout=2):
    # Bound the whole response in a disposable read-only process, including
    # trickled bytes. The monitor must distinguish a wrong task from no HTTP.
    try:
        result = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()),
                                 "--probe-forward", str(number), task], capture_output=True, text=True, timeout=timeout)
        value = json.loads(result.stdout)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class OwnerExpired(ValueError):
    pass


def observed_lease(observed, task, host_url, started, previous_expiry, previous_deadline):
    """Bind a remote freshness observation to elapsed time, never a new lease."""
    if observed.get("host_url") != host_url:
        raise ValueError("Worker route changed; restore the recorded task route")
    snapshot = observed.get("snapshot", {})
    if snapshot.get("task") != task:
        raise RouteMismatch("Wrong task; leave its owner running")
    freshness = snapshot.get("freshness", {})
    remaining = freshness.get("owner_remaining_seconds")
    age = freshness.get("heartbeat_age_seconds")
    if (not isinstance(remaining, (int, float)) or isinstance(remaining, bool)
            or not isinstance(age, (int, float)) or isinstance(age, bool)
            or not math.isfinite(remaining) or not math.isfinite(age)
            or freshness.get("state") not in ("active", "stale", "expired", "closed")):
        raise ValueError("Worker producer ownership/freshness is unavailable")
    expiry = freshness.get("owner_expires_at")
    if not isinstance(expiry, str) or not expiry:
        raise ValueError("Worker ownership expiry identity is unavailable")
    # The observation was made no earlier than request start. Counting from
    # response receipt would grant transport/recovery time as extra ownership.
    limit = started + min(OWNER_LEASE, max(0, remaining))
    if expiry == previous_expiry:
        limit = min(previous_deadline, limit)
    return snapshot, freshness, expiry, limit


def monitor(args, directory, initial, process, clock=time.monotonic, sleep=time.sleep,
            lifetime=MONITOR_LIFETIME, interval=MONITOR_INTERVAL):
    deadline = clock() + lifetime
    lease_deadline = clock() + OWNER_LEASE
    attempts = 0
    observed_expiry = None
    local_port = urlsplit(initial["user_url"]).port
    remote_port = urlsplit(initial["host_url"]).port
    state = {"task": args.task, "user_url": initial["user_url"], "status": "monitoring",
             "transport": "verified", "attempts": 0, "supervisor_pid": os.getpid()}

    def record(status, **fields):
        state.update(status=status, attempts=attempts, **fields)
        maintainer.write_json(directory / "monitor.json", state)

    def authorized_timeout(limit):
        remaining = min(deadline, lease_deadline) - clock()
        if remaining <= 0:
            raise OwnerExpired("Producer ownership lease ended; resume the selected flight")
        return min(limit, remaining)

    try:
        record("monitoring")
        while clock() < deadline:
            sleep(min(interval, max(0, min(deadline, lease_deadline) - clock())))
            if clock() >= deadline:
                break
            if clock() >= lease_deadline:
                record("producer_expired", error="Producer ownership lease ended; resume the selected flight")
                break
            observation_started = clock()
            try:
                observed = remote_observation(args, timeout=authorized_timeout(4.5))
            except RouteMismatch as error:
                record("unavailable", error=str(error))
                break
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                if clock() >= lease_deadline:
                    record("producer_expired", error="Producer ownership lease ended; resume the selected flight")
                    break
                attempts += 1
                record("disconnected", transport="disconnected", error=str(error))
                if attempts >= RECOVERY_ATTEMPTS or clock() >= lease_deadline:
                    break
                continue
            try:
                snapshot, freshness, observed_expiry, lease_deadline = observed_lease(
                    observed, args.task, initial["host_url"], observation_started, observed_expiry, lease_deadline)
            except ValueError as error:
                record("unavailable", error=str(error))
                break
            if freshness.get("state") == "closed":
                remaining = min(deadline, lease_deadline) - clock()
                # Closing ends active ownership. Retain an already owned final
                # route without starting a probe after the lease has ended.
                retained = (bool(maintainer.current_card(args.task, local_port, snapshot.get("candidate"), remote_port,
                                                         timeout=min(2, remaining))) if remaining > 0
                            else bool(process and process.poll() is None))
                record("producer_closed", transport="verified", forward_retained=retained,
                       ownership="relinquished" if retained else "ended")
                break
            if freshness.get("state") == "expired" or clock() >= lease_deadline:
                record("producer_expired", transport="verified",
                       error="Producer ownership lease ended; resume the selected flight")
                break
            if freshness.get("state") == "stale" or not 0 <= freshness["heartbeat_age_seconds"] <= STALE_AFTER or snapshot.get("candidate") != observed.get("candidate"):
                record("producer_stale", transport="verified")
                continue
            expected = snapshot["candidate"]
            try:
                authorized_timeout(RECOVERY_DEADLINE)
                if observed.get("publication") != "verified":
                    if attempts >= RECOVERY_ATTEMPTS:
                        record("unavailable", error="Worker listener recovery budget exhausted")
                        break
                    recovery_timeout = authorized_timeout(RECOVERY_DEADLINE)
                    attempts += 1
                    recovery_started = clock()
                    observed = remote_observation(args, recover=True, timeout=recovery_timeout)
                    snapshot, freshness, observed_expiry, lease_deadline = observed_lease(
                        observed, args.task, initial["host_url"], recovery_started, observed_expiry, lease_deadline)
                    if freshness["state"] == "expired":
                        raise OwnerExpired("Producer ownership lease ended; resume the selected flight")
                    if freshness["state"] == "closed":
                        record("producer_closed", transport="verified", forward_retained=bool(process and process.poll() is None),
                               ownership="relinquished")
                        break
                    authorized_timeout(RECOVERY_DEADLINE)
                    if (freshness["state"] == "stale" or not 0 <= freshness["heartbeat_age_seconds"] <= STALE_AFTER
                            or snapshot.get("candidate") != observed.get("candidate")):
                        record("producer_stale", transport="verified")
                        continue
                    expected = snapshot["candidate"]
                    if observed.get("publication") != "verified":
                        raise ValueError("Worker listener could not restore the recorded route")
                local = forward_snapshot(local_port, args.task, timeout=authorized_timeout(2))
                authorized_timeout(2)
                if local and (local.get("task") != args.task or local.get("publicationPort") != remote_port):
                    record("unavailable", error="Wrong forwarded task or publication port; leave its owner running")
                    break
                if local and local.get("candidate") != expected:
                    record("producer_stale", transport="verified")
                    continue
                live = maintainer.current_card(args.task, local_port, expected, remote_port,
                                               timeout=authorized_timeout(2))
                authorized_timeout(2)
                if not live:
                    if attempts >= RECOVERY_ATTEMPTS:
                        record("unavailable", error="SSH route recovery budget exhausted")
                        break
                    # Stop only our exact runtime child, never connection.json's PID.
                    authorized_timeout(RECOVERY_DEADLINE)
                    if process is None and not available(local_port):
                        record("unavailable", error="Ownership unavailable: restore or stop the recorded forward on the browser machine, then rerun the same connector command and port")
                        break
                    authorized_timeout(RECOVERY_DEADLINE)
                    attempts += 1
                    stop_child(process)
                    authorized_timeout(RECOVERY_DEADLINE)
                    if not available(local_port):
                        record("unavailable", error="Recorded local port remains occupied; leave its owner running")
                        break
                    authorized_timeout(RECOVERY_DEADLINE)
                    process = start_forward(args, directory, local_port, remote_port)
                    authorized_timeout(RECOVERY_DEADLINE)
                    recovery_end = min(deadline, lease_deadline, clock() + RECOVERY_DEADLINE)
                    while clock() < recovery_end and process.poll() is None:
                        ready = maintainer.current_card(args.task, local_port, expected, remote_port,
                                                        timeout=min(authorized_timeout(2), recovery_end - clock()))
                        authorized_timeout(2)
                        if ready:
                            break
                        sleep(min(.1, max(0, recovery_end - clock())))
                    else:
                        authorized_timeout(RECOVERY_DEADLINE)
                        raise ValueError("SSH route did not recover before its deadline")
                    if process.poll() is not None:
                        raise ValueError("Owned SSH forward exited during recovery")
                    with (directory / "connection.lock").open("a") as lock:
                        while True:
                            authorized_timeout(RECOVERY_DEADLINE)
                            try:
                                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                break
                            except BlockingIOError:
                                sleep(authorized_timeout(.05))
                        authorized_timeout(RECOVERY_DEADLINE)
                        saved = maintainer.read_json(directory / "connection.json")
                        authorized_timeout(RECOVERY_DEADLINE)
                        saved.update(pid=process.pid, candidate=expected)
                        maintainer.write_json(directory / "connection.json", saved)
                authorized_timeout(RECOVERY_DEADLINE)
                if getattr(args, "connection_confirmation", None) is not None:
                    # Only this actual browser-side probe renews connector
                    # evidence. The worker command leaves producer leases alone.
                    confirmation = dict(args.connection_confirmation, candidate=expected)
                    connection_observation_remote(args, confirmation, renew=True, timeout=authorized_timeout(4.5))
                record("monitoring", transport="verified", candidate=expected, error=None)
            except OwnerExpired as error:
                record("producer_expired", error=str(error))
                break
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                if clock() >= lease_deadline:
                    record("producer_expired", error="Producer ownership lease ended; resume the selected flight")
                    break
                record("disconnected", transport="disconnected", error=str(error))
                if attempts >= RECOVERY_ATTEMPTS:
                    break
        if clock() >= deadline:
            record("expired", error="Monitor lifetime ended; rerun the connector to resume the same route")
        return state
    finally:
        if not state.get("forward_retained"):
            state["forward_retained"] = not release_forward(args, process)


def settings_remote(args, action, **values):
    """Private control RPC over the connector's existing authenticated SSH.

    Only this function receives credential-bearing mint output. Callers must
    never include that object in ordinary output or the connection journal.
    """
    installer = ("setup/install.py" if len(PurePosixPath(args.card_dir).parts) == 1
                 else str(PurePosixPath(args.card_dir).parent / "install.py"))
    command = [args.remote_python, "-B", installer, "settings", args.checkout,
               "--connector-action", action]
    if args.remote_state_dir:
        command = ["env", "FLIGHTCHECK_STATE_DIR=" + args.remote_state_dir, *command]
    script = "cd " + shlex.quote(args.checkout) + " && " + shlex.join(command)
    timeout = min(20, values.pop("_timeout", 20))
    if timeout <= 0:
        raise ValueError("Settings connection deadline ended")
    try:
        result = subprocess.run([*ssh_command(args), script], input=json.dumps(values),
                                capture_output=True, text=True, timeout=timeout)
        value = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("Trusted project Settings connection is unavailable") from None
    if not isinstance(value, dict):
        raise ValueError("Trusted project Settings response is invalid")
    if result.returncode or value.get("status") in ("disabled", "denied", "browser_settings_disabled"):
        # Never replay raw stdout/stderr: mint output may contain a bootstrap.
        if value.get("status") in ("disabled", "denied", "browser_settings_disabled"):
            raise PermissionError("Browser Settings is disabled or unauthorized")
        raise ValueError("Trusted project Settings request was not accepted")
    return value


def settings_probe(url, project, timeout=1, *, endpoint=None):
    """Observe the forwarded project and, when known, its exact worker session."""
    from http.client import HTTPConnection, HTTPException
    from settings_opener import origin
    connection = None
    try:
        parsed = urlsplit(url)
        origin(parsed.scheme + "://" + parsed.netloc)
        if (not parsed.path.startswith("/project/") or not parsed.path.endswith("/settings/")
                or parsed.query or parsed.fragment):
            return False
        connection = HTTPConnection(parsed.hostname, parsed.port, timeout=timeout)
        connection.request("GET", parsed.path + "api/context", headers={"Origin": "http://" + parsed.netloc})
        reply = connection.getresponse()
        length = int(reply.getheader("Content-Length") or 0)
        if reply.status != 200 or not 0 < length <= 1024 * 1024:
            return False
        body = reply.read(length)
        if len(body) != length:
            return False
        data = json.loads(body)
        if not isinstance(data, dict) or data.get("project") != project:
            return False
        if endpoint is None:
            return True  # A legacy worker can still establish editing access.
        context = data.get("context")
        return (isinstance(context, dict) and parsed.path == urlsplit(endpoint["url"]).path
                and context.get("project") == endpoint["project"] and context.get("task") == endpoint["task"]
                and context.get("session") == endpoint["session"] and data.get("service_revision") == endpoint["service_revision"])
    except (OSError, ValueError, TypeError, KeyError, HTTPException):
        return False
    finally:
        if connection is not None:
            connection.close()


def settings_opener_probe(url, browser_origin, timeout=2):
    from http.client import HTTPConnection
    from settings_opener import origin, OPEN_PATH
    connection = None
    try:
        parsed = urlsplit(url)
        origin(parsed.scheme + "://" + parsed.netloc)
        if parsed.path != OPEN_PATH or parsed.query or parsed.fragment:
            return False
        connection = HTTPConnection(parsed.hostname, parsed.port, timeout=timeout)
        connection.request("GET", parsed.path, headers={"Origin": origin(browser_origin)})
        reply = connection.getresponse()
        data = json.loads(reply.read(1024))
        return ((reply.status == 200 and data.get("status") == "ready")
                or (reply.status == 503 and data.get("status") == "unavailable"))
    except (OSError, ValueError, TypeError):
        return False
    finally:
        if connection is not None:
            connection.close()


class SettingsConnection:
    """Own a persistent project's Settings transport, separately from its card.

    Reconnect occurs only on an explicit Settings opener POST. No card producer
    lease, card recovery budget or unrelated SSH process is changed here.
    """
    def __init__(self, args, *, open_browser=None, clock=time.time):
        self.args, self.clock, self.open_browser = args, clock, open_browser
        self.process = self.opener = self.lock = None
        self.owned = False
        self._mutex = __import__("threading").RLock()
        self._action_deadline = time.monotonic() + 40
        expected = getattr(args, "profile_context", None)
        if expected is not None:
            identity = self._rpc("prepare", observe_only=True, identity_only=True).get("connection_identity")
            if identity != expected:
                raise ValueError("Settings connection belongs to another host or repository")
        self.initial = self._rpc("prepare")
        self.project = self.initial.get("project")
        self.identity = self.initial.get("connection_identity")
        self._validate_remote(self.initial)
        key = hashlib.sha256(json.dumps([args.ssh, self.identity, args.checkout, self.project], sort_keys=True).encode()).hexdigest()[:24]
        self.directory = maintainer.private_dir(maintainer.private_dir(connection_state() / "project-settings") / key)
        self.record = {}

    def _rpc(self, action, **values):
        budget = 20 if self._action_deadline is None else self._action_deadline - time.monotonic()
        if budget <= 0:
            raise ValueError("Settings connection deadline ended")
        return settings_remote(self.args, action, _timeout=min(budget, values.pop("_timeout", 20)), **values)

    def _validate_remote(self, value):
        from settings_opener import origin
        identity = value.get("connection_identity")
        if (value.get("status") != "available" or not isinstance(value.get("project"), str)
                or not value["project"] or not isinstance(identity, dict)
                or set(identity) != {"host", "repository"} or not all(isinstance(x, str) and x for x in identity.values())):
            raise ValueError("Project Settings identity is unavailable")
        expected = getattr(self.args, "profile_context", None)
        if expected is not None and identity != expected:
            raise ValueError("Settings connection belongs to another host or repository")
        if hasattr(self, "project") and self.project and value["project"] != self.project:
            raise ValueError("Project Settings identity changed")
        if hasattr(self, "identity") and self.identity and identity != self.identity:
            raise ValueError("Settings host or repository changed")
        parsed = urlsplit(value.get("host_url", ""))
        origin(parsed.scheme + "://" + parsed.netloc)
        if (not parsed.path.startswith("/project/") or not parsed.path.endswith("/settings/")
                or parsed.query or parsed.fragment):
            raise ValueError("Project Settings endpoint is invalid")
        endpoint = value.get("endpoint_identity")
        if endpoint is not None and (not isinstance(endpoint, dict)
                or set(endpoint) != {"url", "project", "task", "session", "service_revision"}
                or not all(isinstance(field, str) and field for field in endpoint.values())
                or endpoint["url"] != value["host_url"] or endpoint["project"] != value["project"]
                or parsed.path != "/project/" + endpoint["task"] + "/settings/"):
            raise ValueError("Verified worker Settings endpoint identity is invalid")

    def _observe(self):
        value = self._rpc("prepare", observe_only=True, identity_only=True, _timeout=5)
        if (value.get("status") != "available" or value.get("project") != self.project
                or value.get("connection_identity") != self.identity):
            raise ValueError("Project Settings identity changed")
        return value

    def _authorize(self):
        if self.clock() >= self.record.get("expires_at", 0):
            return False
        self._observe()
        return True

    def _ensure_forward(self):
        remote = self._rpc("prepare")
        self._validate_remote(remote)
        parsed = urlsplit(remote["host_url"])
        endpoint = remote.get("endpoint_identity")
        if parsed.path != self.record["settings_path"]:
            raise ValueError("Project Settings route changed")
        if (self.process is not None and self.process.poll() is None
                and self.record.get("remote_port") == parsed.port
                and settings_probe(self.record["settings_url"], self.project, endpoint=endpoint)):
            self.record["verified_worker_endpoint"] = endpoint
            return
        # Only the actual child handle created by this runtime may be stopped.
        stop_child(self.process)
        self.process = None
        if not available(self.record["local_port"]):
            raise ValueError("The Settings port is occupied; leave its owner running")
        self.process = start_forward(self.args, self.directory, self.record["local_port"], parsed.port)
        deadline = min(time.monotonic() + 10, self._action_deadline or float("inf"))
        while time.monotonic() < deadline and self.process.poll() is None:
            if settings_probe(self.record["settings_url"], self.project, timeout=min(1, max(.01, deadline-time.monotonic())), endpoint=endpoint):
                self.record["remote_port"] = parsed.port
                self.record["verified_worker_endpoint"] = endpoint
                self._save()
                return
            time.sleep(.05)
        stop_child(self.process)
        self.process = None
        raise ValueError("Project Settings forward could not be verified")

    def _save(self):
        value = dict(self.record, pid=self.process.pid if self.process else None)
        maintainer.write_json(self.directory / "connection.json", value)

    def _register(self):
        values = {"origin": self.record["origin"],
                  "recovery_url": self.opener.url if self.opener else self.record["recovery_url"],
                  "lease_expires": self.record["expires_at"], "connection_id": self.record["connection_id"]}
        entry_origin = getattr(self.args, "settings_entry_origin", None)
        if entry_origin is not None:
            from settings_opener import origin
            values["entry_origin"] = origin(entry_origin)
        if self.record.get("verified_worker_endpoint") is not None:
            values["forwarded_endpoint"] = self.record["verified_worker_endpoint"]
        result = self._rpc("register", **values)
        if result.get("status") != "registered" or result.get("project") != self.project:
            raise ValueError("Settings registration belongs to another project")

    def _mint(self):
        from settings_opener import bootstrap_url
        with self._mutex:
            if self.clock() >= self.record["expires_at"] or time.monotonic() >= self.lease_deadline:
                raise PermissionError("Settings opener lifetime ended")
            self._action_deadline = time.monotonic() + 20
            try:
                self._ensure_forward()
                self._register()
                result = self._rpc("mint", origin=self.record["origin"],
                                   connection_id=self.record["connection_id"])
                if (result.get("status") != "browser_bootstrap" or result.get("project") != self.project
                        or result.get("origin") != self.record["origin"]):
                    raise ValueError("Settings bootstrap context changed")
                return bootstrap_url(result.get("private_url"), self.record["origin"], self.record["settings_path"])
            finally:
                self._action_deadline = None

    def start(self):
        from settings_opener import SettingsOpener
        self.lock = (self.directory / "owner.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close(); self.lock = None
            saved = maintainer.read_json(self.directory / "connection.json")
            remote = urlsplit(self.initial["host_url"])
            endpoint = self.initial.get("endpoint_identity")
            if (saved.get("project") != self.project or saved.get("identity") != self.identity
                    or saved.get("expires_at", 0) <= self.clock()
                    or saved.get("remote_port") != remote.port or saved.get("settings_path") != remote.path
                    or not settings_probe(saved.get("settings_url", ""), self.project, endpoint=endpoint)
                    or not settings_opener_probe(saved.get("recovery_url", ""), saved.get("origin", ""))):
                raise ValueError("Existing Settings connection is unavailable; leave its owner running")
            self.record = saved
            self.record["verified_worker_endpoint"] = endpoint
            if getattr(self.args, "settings_entry_origin", None):
                self._register()
            return self.public()
        saved = maintainer.read_json(self.directory / "connection.json")
        parsed = urlsplit(self.initial["host_url"])
        local_port = getattr(self.args, "settings_local_port", None) or saved.get("local_port")
        if local_port is None:
            with socket.socket() as free:
                free.bind(("127.0.0.1", 0)); local_port = free.getsockname()[1]
        port(local_port)
        if not available(local_port):
            raise ValueError("The preserved Settings port is occupied; leave its owner running")
        browser_origin = "http://127.0.0.1:" + str(local_port)
        self.record = {"schema": 1, "project": self.project, "identity": self.identity,
                       "connection_id": uuid.uuid4().hex, "local_port": local_port,
                       "remote_port": parsed.port, "origin": browser_origin,
                       "settings_path": parsed.path, "settings_url": browser_origin + parsed.path,
                       "expires_at": self.clock() + MONITOR_LIFETIME, "supervisor_pid": os.getpid()}
        self.owned = True
        self.lease_deadline = time.monotonic() + max(0, self.record["expires_at"] - self.clock())
        try:
            self._ensure_forward()
            self.opener = SettingsOpener(browser_origin, parsed.path, self._mint,
                                         authorize=self._authorize, open_browser=self.open_browser,
                                         expires_at=self.record["expires_at"], clock=self.clock).start()
            self.record["recovery_url"] = self.opener.url
            self._register()
            self._save()
            remember_profile(self.args, {"context": self.identity})
            self._action_deadline = None
            return self.public()
        except BaseException:
            self.close()
            raise

    def public(self):
        return {"status": "available", "project": self.project,
                "url": self.record["settings_url"],
                "recovery": {"url": self.record["recovery_url"], "state": "ready",
                             "expires_at": self.record["expires_at"]}}

    def open(self):
        if self.opener is not None:
            return self.opener.open()
        # A trusted repeated native launch uses the existing owner endpoint. It
        # cannot remint privately here or acquire/extend that owner's lease.
        from http.client import HTTPConnection
        from settings_opener import origin, OPEN_PATH, ACTION_HEADER
        parsed = urlsplit(self.record.get("recovery_url", ""))
        origin(parsed.scheme + "://" + parsed.netloc)
        if parsed.path != OPEN_PATH or parsed.query or parsed.fragment:
            raise ValueError("The existing Settings opener is unavailable")
        connection = HTTPConnection(parsed.hostname, parsed.port, timeout=35)
        try:
            connection.request("POST", parsed.path, body=b"{}", headers={
                "Origin": origin(self.record["origin"]), "Content-Type": "application/json", ACTION_HEADER: "1"})
            response = connection.getresponse()
            result = json.loads(response.read(1024))
            if not isinstance(result, dict) or result.get("status") not in ("opening_requested", "unavailable", "denied", "expired"):
                raise ValueError("The existing Settings opener response is invalid")
            return response.status, {"status": result["status"]}
        finally:
            connection.close()

    def wait(self):
        # Independent of card freshness/closure. No automatic transport recovery:
        # an explicit page POST performs the bounded reconnect when necessary.
        while self.owned and self.clock() < self.record["expires_at"] and time.monotonic() < self.lease_deadline:
            time.sleep(min(1, max(0, self.lease_deadline - time.monotonic())))

    def close(self):
        if self.opener is not None:
            self.opener.close(); self.opener = None
        # A request that began before shutdown may still be minting. Serialize
        # revocation after it; the closed opener refuses its private result.
        with self._mutex:
            if self.owned:
                try:
                    settings_remote(self.args, "clear", connection_id=self.record.get("connection_id"), _timeout=3)
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass  # Expiry still denies the stale registration server-side.
                stop_child(self.process); self.process = None
                saved = maintainer.read_json(self.directory / "connection.json")
                if saved.get("connection_id") == self.record.get("connection_id"):
                    self.record["closed_at"] = self.clock(); self._save()
            self.owned = False
        if self.lock is not None:
            self.lock.close(); self.lock = None


def supervise_settings(args):
    connection = None
    try:
        connection = SettingsConnection(args)
        public = connection.start()
        result = {"status": "published", "kind": "project-settings", "settings": public,
                  "browser_reachability": "verified", "browser_rendering": "unobserved"}
        if getattr(args, "open_settings", False):
            code, opened = connection.open()
            result["opening"] = opened["status"]
            if code != 200:
                result["status"] = "unavailable"
        print(json.dumps(result), flush=True)
        sys.stdout.close()
        connection.wait()
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        if not sys.stdout.closed:
            print(json.dumps({"status": "unavailable", "kind": "project-settings",
                              "reason": "settings_connection_unavailable"}), flush=True)
        return 1
    finally:
        if connection is not None:
            connection.close()


def supervise(args):
    if getattr(args, "settings", False):
        return supervise_settings(args)
    directory = connection_directory(args)
    with (directory / "monitor.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            owns_monitor = True
        except BlockingIOError:
            owns_monitor = False
        process = None
        retained = False
        stop_watching = threading.Event()
        watcher = None
        resume = getattr(args, "resume_request", None)
        try:
            if resume and (not owns_monitor or not pending_resume(args, directory)):
                print(json.dumps({"status": "deferred", "task": args.task}), flush=True)
                return 0
            result, process = establish(args, directory, allow_start=owns_monitor)
            if not resume:
                open_card(args, directory, result)
            if getattr(args, "watch_cards", False):
                ready = threading.Event()
                watcher = threading.Thread(target=watch_requests, args=(args, stop_watching, ready), daemon=True)
                watcher.start()
                ready.wait(1)
                result["discovery"] = "active" if watcher.is_alive() else "existing"
            # Settings has its own project supervisor/forward lifetime. Closing
            # this card monitor never keeps or tears down a Settings lease.
            if not resume and result.get("settings", {}).get("status") == "available":
                card_url = urlsplit(result["user_url"])
                settings_args = argparse.Namespace(**dict(vars(args), settings=True, open_settings=False,
                    settings_entry_origin=card_url.scheme + "://" + card_url.netloc))
                try:
                    connected = connect(settings_args)
                    result["settings"] = connected.get("settings", {"status": "unavailable"})
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                    result["settings"] = {"status": "unavailable", "reason": "settings_connection_unavailable"}
            result["monitor"] = "active" if owns_monitor else "existing"
            result["monitor_lifetime_seconds"] = MONITOR_LIFETIME
            if owns_monitor:
                with (directory / "connection.lock").open("a") as connection_lock:
                    fcntl.flock(connection_lock, fcntl.LOCK_EX)
                    saved = maintainer.read_json(directory / "connection.json")
                    previous_request = saved.get("request_at", 0)
                    # The worker's request clock is independent of browser
                    # time. A request is consumed only when its new owner is ready.
                    saved["request_at"] = max(previous_request, getattr(args, "request_at", 0))
                    saved["supervisor_pid"] = os.getpid()
                    saved["helper_directory"] = str(Path(__file__).resolve().parent)
                    maintainer.write_json(directory / "connection.json", saved)
                    try:
                        print(json.dumps(result), flush=True)
                    except OSError:
                        saved["request_at"] = previous_request
                        maintainer.write_json(directory / "connection.json", saved)
                        raise
            else:
                print(json.dumps(result), flush=True)
            sys.stdout.close()
            if owns_monitor:
                final = monitor(args, directory, result, process)
                retained = final.get("forward_retained", False)
                # Release this flight's ownership before retaining the same
                # bounded browser-machine supervisor for later requests.
                fcntl.flock(lock, fcntl.LOCK_UN)
                if watcher is not None:
                    watcher.join(MONITOR_LIFETIME)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            if isinstance(error, RetainedForward):
                process, retained = error.process, True
            if sys.stdout.closed:
                maintainer.write_json(directory / "monitor.json", {"task": args.task, "status": "unavailable",
                                      "transport": "unobserved", "error": str(error)})
            else:
                unavailable = {"status": "unavailable", "task": args.task,
                               "footer": "FlightCheck: &lt; status /&gt;", "error": str(error),
                               "failed_layer": getattr(error, "layer", "connector"),
                               "browser_inspection": getattr(error, "inspection", None) or "unavailable",
                               "browser_reachability": "unobserved", "browser_rendering": "unobserved"}
                if getattr(error, "next_action", None):
                    unavailable["next_action"] = error.next_action
                print(json.dumps(unavailable), flush=True)
            return 1
        finally:
            stop_watching.set()
            if not retained:
                release_forward(args, process)
    return 0


def bind_helpers(directory):
    # Installed CLI source is materialized in a temporary directory. Bind only
    # the imported Python helpers privately so later bounded probes survive
    # that directory disappearing; this is not a project installation.
    names = ("connect.py", "maintainer.py", "task_status.py", "task_details.py", "settings_opener.py", "task_tab.py", "runtime_resources.py")
    sources = {name: Path(__file__).with_name(name).read_bytes() for name in names}
    identity = hashlib.sha256(json.dumps({name: hashlib.sha256(body).hexdigest()
                                         for name, body in sources.items()}, sort_keys=True).encode()).hexdigest()
    root = maintainer.private_dir(directory / "helpers")
    with (directory / "helpers.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        target = root / identity
        if target.exists() or target.is_symlink():
            maintainer.private_dir(target)
            if {path.name for path in target.iterdir()} != set(names):
                raise ValueError("Private connector helper binding changed; restore its exact source bytes")
            for name, body in sources.items():
                bound = target / name
                if bound.is_symlink() or not bound.is_file() or bound.read_bytes() != body:
                    raise ValueError("Private connector helper binding changed: " + name)
            return target
        pending = Path(tempfile.mkdtemp(prefix=".pending-", dir=root))
        try:
            for name, body in sources.items():
                (pending / name).write_bytes(body)
                (pending / name).chmod(0o600)
            pending.rename(target)
        finally:
            if pending.exists():
                shutil.rmtree(pending)
        return target


def connect(args, *, resolved=False):
    if not resolved:
        args = resolve_profile(args)
    args.card_dir = args.card_dir or ".flightcheck/status-card"
    args.remote_python = args.remote_python or "python3"
    if getattr(args, "settings", False):
        validate(args)
        key = hashlib.sha256(json.dumps([args.ssh, args.checkout, args.card_dir,
                                        args.remote_state_dir]).encode()).hexdigest()[:24]
        directory = maintainer.private_dir(maintainer.private_dir(connection_state() / "settings-launches") / key)
    else:
        directory = connection_directory(args)
    helpers = bind_helpers(directory)
    fd, name = tempfile.mkstemp(prefix="supervisor-", suffix=".json", dir=directory)
    with os.fdopen(fd, "w") as stream:
        json.dump(vars(args), stream)
    from runtime_resources import Launch
    launch = Launch("supervisor", getattr(args, "task", None) or "project-settings", directory)
    try:
        with (directory / "monitor.log").open("ab") as log:
            child = subprocess.Popen([sys.executable, "-B", str(helpers / "connect.py"), "--supervise", name],
                                     env=launch.environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=log, start_new_session=True)
    except OSError:
        launch.abandoned(None)
        Path(name).unlink(missing_ok=True)
        raise
    try:
        deadline = time.monotonic() + 60
        line = b""
        while b"\n" not in line and len(line) < 1024 * 1024:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([child.stdout], [], [], remaining)[0]:
                raise ValueError("SSH route supervisor did not report startup before timeout")
            chunk = os.read(child.stdout.fileno(), 65536)
            if not chunk:
                raise ValueError("SSH route supervisor exited before reporting startup; inspect monitor.log")
            line += chunk
        return json.loads(line)
    except BaseException:
        stop_child(child)
        launch.abandoned(child)
        raise
    finally:
        child.stdout.close()
        Path(name).unlink(missing_ok=True)


def internal_main():
    if len(sys.argv) == 3 and sys.argv[1] == "--own-forward":
        return own_forward(sys.argv[2])
    if len(sys.argv) == 3 and sys.argv[1] == "--supervise":
        from runtime_resources import Runtime
        request = Path(sys.argv[2])
        args = argparse.Namespace(**json.loads(request.read_text()))
        request.unlink(missing_ok=True)
        resource = Runtime("supervisor", getattr(args, "task", None) or "project-settings",
                           request.parent, checkout=args.checkout)
        stopped = threading.Event()

        def interrupted(signum, frame):
            raise SystemExit(0)

        def watch_stop():
            while not stopped.wait(.1):
                if resource.stop_requested():
                    # Only this process signals itself; the existing finally
                    # path releases its own SSH child using the live handle.
                    os.kill(os.getpid(), signal.SIGTERM)
                    return

        signal.signal(signal.SIGTERM, interrupted)
        signal.signal(signal.SIGINT, interrupted)
        watcher = threading.Thread(target=watch_stop, daemon=True)
        watcher.start()
        try:
            return supervise(args)
        finally:
            stopped.set()
            watcher.join()
    if len(sys.argv) == 4 and sys.argv[1] == "--probe-forward":
        from http.client import HTTPConnection
        connection = HTTPConnection("127.0.0.1", port(sys.argv[2]), timeout=.75)
        try:
            connection.request("GET", "/task/" + task_id(sys.argv[3]) + "/status.json")
            response = connection.getresponse()
            print(json.dumps(json.loads(response.read(1024 * 1024))))
            return 0
        except (OSError, ValueError):
            print("null")
            return 1
        finally:
            connection.close()
    return None


def remote_targets(args, timeout=8, *, resolve_checkout=False):
    """Read confirmed registered requests through the established SSH direction."""
    discovery = getattr(args, "discovery", None) or {
        "checkout": args.checkout, "card_dir": args.card_dir,
        "remote_state_dir": args.remote_state_dir, "remote_python": args.remote_python}
    command = [discovery.get("remote_python") or args.remote_python, "-B",
               str(PurePosixPath(discovery.get("card_dir") or args.card_dir) / "reply.py"), "recovery-targets"]
    if discovery.get("remote_state_dir"):
        command = ["env", "FLIGHTCHECK_STATE_DIR=" + discovery["remote_state_dir"], *command]
    checkout = shlex.quote(remote_path(discovery["checkout"]))
    script = ("if [ ! -d " + checkout + " ]; then printf '%s\\n' flightcheck-checkout-missing; exit 44; fi; cd "
              + checkout + " && ")
    if resolve_checkout:
        script += ('physical_checkout=$(pwd -P) && '
                   'printf "flightcheck-physical-checkout:%s\\n" "$physical_checkout" >&2 && ')
    script += shlex.join(command)
    run = subprocess.run([*ssh_command(args, verbose=True), script], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=timeout)
    if run.returncode == 44 and run.stdout.strip() == "flightcheck-checkout-missing":
        raise ConnectionUnavailable("worker-checkout", "The saved discovery checkout is unavailable on the SSH worker")
    if run.returncode:
        if (run.returncode == 2 and re.search(
                r"(?m)^reply\.py: error: argument command: invalid choice: ['\"]recovery-targets['\"](?:\s|$)", run.stderr)):
            machine = (getattr(args, "profile_context", None) or {}).get("host") or args.ssh
            raise ConnectionUnavailable("worker-helper",
                "The configured worker helper does not support card recovery discovery. Use flightcheck-init's reviewed helper update on that worker, then retry card recovery.",
                next_action={"machine": machine, "context": "configured worker project",
                             "action": "reviewed-helper-update", "codex": "$flightcheck-init", "claude": "/flightcheck-init"})
        raise ssh_failure("Browser-machine authenticated project discovery", run.returncode, run.stderr)
    value = json.loads(run.stdout)
    if value.get("status") != "recovery-targets" or not isinstance(value.get("targets"), list):
        raise ValueError("The worker helper cannot discover registered cards; use flightcheck-init's reviewed helper update on that worker")
    expected = getattr(args, "profile_context", None)
    if expected and any(value.get("context", {}).get(key) != expected[key]
                        for key in ("host", "repository") if key in expected):
        raise ConnectionUnavailable("worker-identity", "The authenticated SSH destination is a different worker/project; no connection was started")
    if resolve_checkout:
        paths = re.findall(r"(?m)^flightcheck-physical-checkout:(.+)$", run.stderr)
        if len(paths) != 1:
            raise ConnectionUnavailable("worker-identity", "The worker did not confirm the explicit checkout path")
        args.checkout = remote_path(paths[0])
        args.discovery = dict(discovery, checkout=args.checkout)
    if getattr(args, "ssh_profile", None) is not None:
        args.ssh_profile.update(authentication="verified", host_trust="verified")
        match = re.search(r"Server host key: [^\s]+ (SHA256:[A-Za-z0-9+/=]+)", run.stderr)
        if match:
            args.ssh_profile["host_key_fingerprint"] = match.group(1)
        elif previous := getattr(args, "expected_ssh_profile", None):
            # OpenSSH multiplexing can authenticate through an existing
            # master without repeating its verbose server-key line.
            if all(previous.get(key) == args.ssh_profile[key] for key in ("hostname", "user", "port")):
                args.ssh_profile["host_key_fingerprint"] = previous.get("host_key_fingerprint", "unavailable")
    return value


def bootstrap_discovery(args):
    """Use only the host's existing registered active-checkouts index.

    This small standard-library read needs no FlightCheck source checkout on
    the browser machine and does not search the worker filesystem for projects.
    """
    script = '''import hashlib,json,os,stat,sys
from pathlib import Path
base=Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")/"flightcheck"
checkout=str(Path(sys.argv[1]).resolve()) if sys.argv[1] else ""
task=sys.argv[2]
name=hashlib.sha256(os.fsencode(checkout)).hexdigest()+".json" if checkout else "*.json"
fields=("checkout","task","state","card_dir","remote_python")
rows={}
truncated=False
for count,p in enumerate(base.glob("*/active-checkouts/"+name)):
 if count==1024:
  truncated=True
  break
 try:
  stat=p.stat()
  if p.is_symlink() or stat.st_uid!=os.geteuid() or stat.st_mode&0o077 or stat.st_size>65536: continue
  v=json.loads(p.read_text())
 except (OSError,ValueError): continue
 path=v.get("checkout") if isinstance(v,dict) else None
 if (isinstance(path,str) and Path(path).is_absolute() and Path(path).is_dir()
     and v.get("checkout_binding") and isinstance(v.get("task"),str) and v["task"]
     and isinstance(v.get("state"),str) and v["state"]
     and (not checkout or path==checkout) and (not task or v["task"]==task)):
  key=(path,v["task"])
  if key not in rows and len(rows)==32:
   truncated=True
   break
  rows[key]={k:v.get(k) for k in fields}
print(json.dumps({"rows":list(rows.values()),"truncated":truncated}))'''
    command = [args.remote_python, "-B", "-c", script, args.checkout or "", args.task or ""]
    run = subprocess.run([*ssh_command(args, verbose=True), shlex.join(command)],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    if run.returncode:
        raise ssh_failure("Browser-machine existing SSH access", run.returncode, run.stderr)
    result = json.loads(run.stdout)
    if (not isinstance(result, dict) or not isinstance(result.get("rows"), list)
            or type(result.get("truncated")) is not bool):
        raise ValueError("The worker returned an invalid project discovery result")
    return result


def select_discovery(args, row):
    args.checkout = row["checkout"]
    # Installed projects publish their actual helper path in their request;
    # try the recorded source form only after resolving this exact project.
    args.remote_state_dir = str(Path(row["state"]).parent)
    args.card_dir = row.get("card_dir") or args.card_dir
    args.remote_python = row.get("remote_python") or args.remote_python
    args.discovery = {"checkout": args.checkout, "card_dir": args.card_dir,
                      "remote_python": args.remote_python, "remote_state_dir": args.remote_state_dir}
    validate(args)


def has_owned_project_route(args, *, selected_checkout=None):
    """Retain an unavailable recorded flight instead of selecting its neighbor."""
    projects = getattr(args, "transport_projects", None) or [
        {"context": getattr(args, "profile_context", None) or {}, "checkout": None}]
    contexts = [project["context"] for project in projects if project["context"].get("repository")
                and (selected_checkout is None or project["checkout"] != selected_checkout)]
    if not contexts:
        return False
    paths = sorted((connection_state() / "connections").glob("*/connection.json"))
    if len(paths) > 32:
        return True
    for path in paths:
        if path.is_symlink() or path.parent.is_symlink():
            continue
        saved = maintainer.read_json(path)
        confirmation = saved.get("confirmation")
        context = confirmation.get("context") if isinstance(confirmation, dict) else None
        if context and any(all(context.get(key) == expected.get(key) for key in ("host", "repository"))
                           for expected in contexts):
            return True
    return False


def discover_registered_project(args, *, require_choice=False):
    discovery = bootstrap_discovery(args)
    rows = discovery["rows"]
    if (len(rows) == 1 and not (args.checkout or args.task)
            and getattr(args, "transport_projects", None)):
        require_choice = has_owned_project_route(args, selected_checkout=rows[0]["checkout"])
    if len(rows) != 1 or require_choice or discovery["truncated"]:
        choices = [{key: row[key] for key in ("checkout", "task")} for row in rows]
        message = ("Choose the registered worker project to recover." if choices else
                   "No matching configured worker project is registered. Resume its existing flight on the worker.")
        if discovery["truncated"]:
            message = "Project discovery exceeded its limit. Select the checkout from the worker handoff."
        return {"status": "blocked", "failed_layer": "project-selection", "choices": choices,
                "choices_truncated": discovery["truncated"], "error": message,
                "next_action": {"machine": socket.gethostname(), "context": "registered worker project selection",
                                "action": "select-registered-project", "ssh": args.ssh,
                                "reconcile_route": bool(getattr(args, "reconcile_route", False))},
                "footer": "FlightCheck: &lt; status /&gt;"}
    select_discovery(args, rows[0])
    return None


def open_card(args, directory, result):
    """Browser-machine-only OS opening, after exact endpoint verification."""
    if not getattr(args, "open_card", False):
        return
    connection_path = directory / "connection.json"
    with (directory / "connection.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        saved = maintainer.read_json(connection_path)
        if any(saved.get(key) != result.get(key) for key in ("task", "candidate", "user_url")):
            raise ValueError("The owned connection changed before native opening; retry recovery on the same recorded route")
        previous = saved.get("opening", {})
        url = result["user_url"]
        observer = getattr(args, "session", None)
        current_context = {"host": socket.gethostname(), "session": observer}
        observed_path = getattr(args, "browser_observation", None)
        result["browser_inspection"] = "unavailable"
        action = None
        inventory_confirms_absence = False
        if observed_path:
            from task_tab import discover
            try:
                observation_path = Path(observed_path)
                info = observation_path.stat()
                if observation_path.is_symlink() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise ValueError("Browser observation must remain private")
                observed = maintainer.read_json(observation_path)
                if not isinstance(observed, dict):
                    raise ValueError("Browser observation must be an object")
                if (observed.get("schema") != 1 or observed.get("context") != result.get("context") or
                        not -5 <= time.time() - observed.get("observed_at", 0) <= 30):
                    raise ValueError("Browser observation is stale or belongs to another worker/session")
            except (OSError, ValueError, TypeError) as error:
                raise ConnectionUnavailable("browser-observation", str(error), inspection="rejected") from None
            plan = discover(args.task, result["candidate"], observed, urlsplit(result["host_url"]).port)
            result["browser_inspection"] = plan["inspection"]
            action = plan["action"]
            selected_url = plan.get("user_url")
            activation = observed.get("activation", {})
            if not selected_url and action == "requested" and isinstance(activation, dict):
                selected_url = activation.get("url")
            if selected_url and selected_url != url:
                # Rendering/navigation observations belong to their exact
                # route. They cannot silently replace this owned connector.
                result.update(browser_action="fallback", opening="unavailable", browser_rendering="unobserved",
                              guidance="The browser observation identifies another route for this card. Reconcile the existing connection explicitly before using that tab.")
                return
            result["browser_action"] = action
            result["browser_rendering"] = plan.get("browser_rendering", "unobserved")
            if action == "fallback":
                result["opening"] = "unavailable"
                result["guidance"] = plan.get("reason", "Refresh the existing card through supported native controls; no duplicate tab was opened.")
                return
            if action in ("keep", "reveal", "requested"):
                if plan.get("tab_id"):
                    result["tab_id"] = plan["tab_id"]
                result["opening"] = "requested" if action == "requested" else "already-open" if action == "keep" else "reveal-required"
                return
            inventory_confirms_absence = (isinstance(observed.get("tabs"), list)
                                          and action == "open" and selected_url == url)
        same_request = (previous.get("url") == url and previous.get("candidate") == result["candidate"]
                        and opening_context_matches(args, previous.get("context")))
        if same_request and previous.get("status") in ("requested", "unknown") and not inventory_confirms_absence:
            result["opening"] = previous["status"]
            if action == "open":
                result["browser_action"] = "requested"
            return
        if not maintainer.current_card(args.task, urlsplit(url).port, result["candidate"], urlsplit(result["host_url"]).port):
            raise ValueError("The browser-facing candidate changed before opening")
        # Retain intent before the external request. An interruption is unknown,
        # never permission to repeatedly open duplicate tabs.
        saved["opening"] = {"url": url, "candidate": result["candidate"], "context": current_context,
                             "status": "unknown", "at": time.time()}
        maintainer.write_json(connection_path, saved)
        outcome = []
        def request():
            try:
                outcome.append(bool(webbrowser.open(url)))
            except (OSError, webbrowser.Error):
                outcome.append(False)
        opening = threading.Thread(target=request, daemon=True)
        opening.start()
        opening.join(3)
        saved["opening"]["status"] = "unknown" if opening.is_alive() else "requested" if outcome and outcome[0] else "unavailable"
        maintainer.write_json(connection_path, saved)
        result["opening"] = saved["opening"]["status"]
        result["browser_rendering"] = "unobserved"


def discovery_directory(args):
    identity = hashlib.sha256(json.dumps([args.ssh, args.profile_context], sort_keys=True).encode()).hexdigest()[:24]
    return maintainer.private_dir(maintainer.private_dir(connection_state() / "connection-profiles") / identity)


def pending_resume(args, directory):
    """Check the retained exact route and request under the monitor lock."""
    saved = maintainer.read_json(directory / "connection.json")
    context = saved.get("confirmation", {}).get("context", {})
    return (saved.get("task") == args.task and saved.get("user_url")
            and all(context.get(key) == args.resume_request["context"].get(key)
                    for key in ("host", "repository"))
            and saved.get("request_at", 0) < args.request_at)


def restart_connection(args, target, directory):
    if not target.get("resume_eligible"):
        return None
    args.resume_request = {key: target[key] for key in ("candidate", "context")}
    # Avoid launching a supervisor every time we poll a busy owner. The
    # supervisor repeats the same decision while holding the authoritative lock.
    with (directory / "monitor.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        if not pending_resume(args, directory):
            return None
    return connect(args, resolved=True)


def watch_requests(args, stop, ready):
    """Watch verified flight requests for this authenticated project."""
    directory = discovery_directory(args)
    with (directory / "discovery.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            ready.set()
            return
        ready.set()
        deadline = time.monotonic() + MONITOR_LIFETIME
        failures = 0
        seen = {(args.checkout, args.task): getattr(args, "request_at", 0)}
        while not stop.wait(MONITOR_INTERVAL) and time.monotonic() < deadline:
            try:
                observed = resume_targets(args, timeout=4.5)
                failures = 0
                target_failures = []
                for row in observed["targets"][:32]:
                    key = row["checkout"], row["task"]
                    if row.get("resume_eligible") is not True or seen.get(key, 0) >= row["requested_at"]:
                        continue
                    try:
                        child = target_args(args, row, automatic=True)
                        owned = connection_directory(child, create=False)
                        if owned and (owned / "connection.json").is_file():
                            result = restart_connection(child, row, owned)
                        elif key != (args.checkout, args.task):
                            result = connect(child)
                        else:
                            continue
                    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                        target_failures.append({"task": row["task"], "reason": str(error)})
                        continue
                    if result and result.get("status") == "published":
                        seen[key] = row["requested_at"]
                snapshot = {"status": "observed", "at": time.time(), "host": observed["context"].get("host")}
                if target_failures:
                    snapshot["target_failures"] = target_failures
                maintainer.write_json(directory / "discovery.json", snapshot)
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                failures += 1
                maintainer.write_json(directory / "discovery.json", {"status": "unavailable", "reason": str(error), "at": time.time()})
                if failures >= RECOVERY_ATTEMPTS:
                    return


def target_args(args, target, *, automatic=False):
    values = dict(vars(args), checkout=target["checkout"], task=target["task"],
                  card_dir=target["card_dir"], remote_state_dir=target["remote_state_dir"],
                  remote_python=target.get("remote_python") or args.remote_python,
                  settings=False, open_settings=False, open_card=True, watch_cards=not automatic,
                  reconcile_route=not automatic and getattr(args, "reconcile_route", False),
                  request_at=target["requested_at"], title=None, details=None, local_port=None,
                  settings_local_port=None, recovery=False)
    if isinstance(values.get("browser_observation"), Path):
        values["browser_observation"] = str(values["browser_observation"])
    if getattr(args, "task", None) not in (None, target["task"]):
        values["browser_observation"] = None
    return argparse.Namespace(**values)


def resume_targets(args, timeout=8):
    """Check project identity and preserve the authenticated host key."""
    profile = getattr(args, "ssh_profile", None)
    if profile is None:
        return remote_targets(args, timeout=timeout)
    probe = argparse.Namespace(**dict(vars(args), ssh_profile=dict(profile)))
    expected = getattr(args, "expected_ssh_profile", None) or profile
    probe.expected_ssh_profile = expected
    observed = remote_targets(probe, timeout=timeout)
    fingerprint = expected.get("host_key_fingerprint")
    if fingerprint not in (None, "unavailable", probe.ssh_profile["host_key_fingerprint"]):
        raise ConnectionUnavailable("ssh-host-trust", "The authenticated SSH host key differs from the saved profile")
    args.ssh_profile = probe.ssh_profile
    return observed


def resume_once(args):
    """One browser-machine polling cycle for a previously connected profile."""
    if any(os.environ.get(key) for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")):
        raise ConnectionUnavailable("browser-machine-execution", "Run the resume poll on the machine displaying the browser")
    try:
        args = resolve_profile(argparse.Namespace(**dict(vars(args), recovery=True)))
        saved = args.expected_ssh_profile
        if not args.discovery or not saved or any(saved.get(key) != "verified" for key in ("authentication", "host_trust")):
            raise ValueError("The selected profile needs an existing authenticated browser connection")
        args.ssh_profile = qualify_profile(args)
        if any(args.ssh_profile[key] != saved.get(key) for key in ("hostname", "user", "port")):
            raise ValueError("The saved SSH profile destination changed; reconcile it explicitly before automatic resume")
    except ConnectionUnavailable:
        raise
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        raise ConnectionUnavailable("ssh-profile", str(error)) from None
    directory = discovery_directory(args)
    outcome = {"status": "idle", "footer": "FlightCheck: &lt; status /&gt;", "connections": [],
               "browser_reachability": "unobserved", "browser_rendering": "unobserved"}
    with (directory / "discovery.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return outcome
        observed = resume_targets(args)
        failures = []
        for target in observed["targets"][:32]:
            try:
                child = target_args(args, target, automatic=True)
                owned = connection_directory(child, create=False)
                if owned is None:
                    continue
                result = restart_connection(child, target, owned)
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                result = {"status": "unavailable", "failed_layer": getattr(error, "layer", "connector"),
                          "error": str(error)}
            if not result or result["status"] == "deferred":
                continue
            if result["status"] != "published":
                failures.append({"task": target.get("task"), "failed_layer": result.get("failed_layer", "connector"),
                                 "error": result["error"]})
            else:
                outcome["connections"].append({key: result[key] for key in ("task", "candidate", "user_url")})
        if failures:
            outcome["failures"] = failures
        if outcome["connections"]:
            outcome.update(status="resumed", browser_reachability="verified")
        elif failures:
            outcome.update(status="blocked", failed_layer=failures[0]["failed_layer"], error=failures[0]["error"])
    return outcome


def recovery_choices(args, targets):
    return [row for row in targets if (not args.task or row["task"] == args.task)
            and (not args.checkout or row["checkout"] == args.checkout)]


def recover_browser(args):
    # A remote execution context cannot become a browser machine by changing a
    # role flag. Native remote desktop clients must invoke their local skill.
    if any(os.environ.get(key) for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")):
        return {"status": "blocked", "failed_layer": "browser-machine-execution",
                "error": "This session executes on the SSH worker. Run flightcheck-card in a local session on the machine displaying the browser.",
                "next_action": {"context": "browser-machine local execution", "codex": "$flightcheck-card", "claude": "/flightcheck-card"},
                "footer": "FlightCheck: &lt; status /&gt;"}
    # A caller can name an exact checkout and runtime without a host index.
    explicit_checkout = bool(args.ssh and args.checkout and not args.profile)
    helper_keys = ("card_dir", "remote_python", "remote_state_dir")
    direct_options = {key: getattr(args, key) for key in helper_keys if getattr(args, key)}
    args = argparse.Namespace(**dict(vars(args), recovery=True, settings=False, open_settings=False,
                                     title=None, details=None, settings_local_port=None))
    try:
        args = resolve_profile(args)
    except ConnectionUnavailable:
        raise
    except ValueError as error:
        if not str(error).startswith(("No unique compatible", "This older connection")):
            raise
        aliases = []
        config = Path.home() / ".ssh/config"
        if config.is_file():
            for line in config.read_text().splitlines():
                fields = shlex.split(line, comments=True)
                if fields and fields[0].lower() == "host":
                    aliases += [value for value in fields[1:] if not any(char in value for char in "*?!")]
        return {"status": "blocked", "failed_layer": "ssh-profile", "machine": "browser",
                "choices": [{"ssh": alias, "label": alias} for alias in sorted(set(aliases))[:32]],
                "error": "On " + socket.gethostname() + ", choose the existing SSH connection to the worker once. The skill will discover its registered project/card; no URLs, ports or private paths are needed.",
                "next_action": {"machine": socket.gethostname(), "context": "local existing SSH connection selection"},
                "footer": "FlightCheck: &lt; status /&gt;"}
    saved_discovery = getattr(args, "discovery", None)
    pending_reconciliation = getattr(args, "pending_browser_host_reconciliation", None)
    if explicit_checkout and not (pending_reconciliation or getattr(args, "browser_host_reconciliations", None)):
        # Keep saved SSH identity checks while trying the exact caller’s
        # helper options and conventional defaults before discovery.
        args.discovery = {}
        for key in helper_keys:
            setattr(args, key, direct_options.get(key))
    elif args.checkout and direct_options and saved_discovery:
        args.discovery = dict(saved_discovery, **direct_options)
    args.card_dir = args.card_dir or ".flightcheck/status-card"
    args.remote_python = args.remote_python or "python3"
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@:-]*", args.ssh):
        raise ValueError("Choose an existing SSH alias, without SSH options")
    args.ssh_profile = qualify_profile(args)
    previous_profile = getattr(args, "expected_ssh_profile", None)
    if (getattr(args, "pending_browser_host_reconciliation", None)
            and any(previous_profile.get(key) != args.ssh_profile[key] for key in ("hostname", "user", "port"))):
        raise ConnectionUnavailable("ssh-profile", "A browser-machine name reconciliation cannot also change its effective SSH destination, user or port")
    if (isinstance(previous_profile, dict) and any(previous_profile.get(key) != args.ssh_profile[key]
            for key in ("hostname", "user", "port")) and not args.reconcile_route):
        raise ValueError("The browser machine's effective SSH destination/user/port changed; reconcile this recorded connection explicitly")
    previous_context = getattr(args, "profile_context", None)
    from_index = not getattr(args, "discovery", None) and not args.checkout
    allow_locator_fallback = bool(args.checkout and not direct_options)
    direct_without_match = False
    direct_discovery = {"checkout": args.checkout, "card_dir": args.card_dir,
                        "remote_python": args.remote_python, "remote_state_dir": args.remote_state_dir}
    if not from_index and not getattr(args, "discovery", None):
        args.discovery = direct_discovery
        if previous_context and not saved_discovery and not pending_reconciliation:
            # The explicitly selected checkout gets its own repository
            # binding on the authenticated worker. Keep the saved one intact.
            args.profile_context = {"host": previous_context["host"]}
    if not from_index:
        try:
            observed = remote_targets(args, resolve_checkout=bool(args.checkout))
        except ConnectionUnavailable as error:
            moved_checkout = error.layer == "worker-checkout" and previous_context
            missing_default_helper = (allow_locator_fallback
                                      and error.layer == "worker-helper" and not error.next_action)
            if not (moved_checkout or missing_default_helper):
                raise
            from_index = True
        else:
            # An exact locator can know a private state directory that
            # the default checkout helper did not see.
            direct_without_match = (allow_locator_fallback
                                    and not recovery_choices(args, observed["targets"]))
            from_index = direct_without_match
    if from_index:
        chosen = bool(args.checkout or args.task)
        previous_checkout = (saved_discovery or {}).get("checkout")
        require_choice = not chosen and has_owned_project_route(args)
        # The stale runtime was scoped to its checkout. A host-level index
        # probe uses the worker's standard Python; its locator supplies the
        # confirmed interpreter for the selected project.
        args.remote_python = "python3"
        blocked = discover_registered_project(args, require_choice=require_choice)
        if blocked:
            if not direct_without_match or blocked["choices"] or blocked["choices_truncated"]:
                return blocked
        else:
            if previous_context and args.checkout != previous_checkout:
                args.profile_context = {"host": previous_context["host"]}
            observed = remote_targets(args)
    args.profile_context = {key: observed["context"].get(key) for key in ("host", "repository")}
    choices = recovery_choices(args, observed["targets"])
    if len(choices) != 1:
        return {"status": "blocked", "failed_layer": "flight-selection", "choices": choices,
                "error": "Choose the existing flight to recover." if choices else "Run flightcheck-card in the worker's existing flight first; no eligible card request is currently registered.",
                "footer": "FlightCheck: &lt; status /&gt;"}
    selected = target_args(args, choices[0])
    if choices[0].get("producer_state") in ("expired", "stale"):
        return {"status": "blocked", "failed_layer": "worker-producer",
                "error": "The existing flight's producer lease ended. Resume that flight on " + str(observed["context"].get("host")) + "; then invoke flightcheck-card there and on this browser machine.",
                "next_action": {"machine": observed["context"].get("host"), "context": "existing worker flight", "codex": "$flightcheck-card", "claude": "/flightcheck-card"},
                "footer": "FlightCheck: &lt; status /&gt;"}
    if previous_context and previous_context.get("repository") not in (None, args.profile_context["repository"]):
        # Create a separate verified binding; the new project cannot prove
        # that the old project's browser-host reconciliation was completed.
        selected.profile = None
        selected.pending_browser_host_reconciliation = None
        selected.browser_host_reconciliations = []
    reconcile_browser_host(selected)
    result = connect(selected, resolved=True)
    result["ssh_profile"] = selected.ssh_profile
    result["machine"] = "browser"
    result["execution_host"] = socket.gethostname()
    result["browser_machine_context"] = "Explicit local skill context; qualify this observed host through the native client"
    if result.get("status") == "published":
        result["status"] = "already-connected" if result.get("monitor") == "existing" else "recovered"
    else:
        result["status"] = "blocked"
        result.setdefault("failed_layer", "connector")
    result["layers"] = {"publication": result.get("publication", "unobserved"),
                        "native_open": result.get("opening", "unobserved"), "inspection": result.get("browser_inspection", "unavailable"),
                        "local_execution": "browser-machine", "ssh_profile": "verified",
                        "connector": result.get("monitor", "unavailable"),
                        "endpoint": result.get("browser_reachability", "unobserved"),
                        "rendering": result.get("browser_rendering", "unobserved")}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssh", help="Existing SSH alias; optional after one compatible successful connection")
    parser.add_argument("--checkout", required=True, help="Exact recorded flight checkout on the SSH worker; never selected by a transport profile")
    parser.add_argument("--profile", help="Select a private saved connection profile when more than one is compatible")
    parser.add_argument("--task", type=task_id, help="Task card; omitted only for a project Settings connection")
    parser.add_argument("--settings", action="store_true", help="Internal/native project Settings connection independent of a flight")
    parser.add_argument("--open-settings", action="store_true", help="Privately open Settings in the selected OS browser")
    parser.add_argument("--settings-local-port", type=port)
    parser.add_argument("--title")
    parser.add_argument("--card-dir")
    parser.add_argument("--remote-python")
    parser.add_argument("--remote-state-dir")
    parser.add_argument("--details", help="Existing initialized private details file on the SSH worker")
    parser.add_argument("--local-port", type=port)
    parser.add_argument("--reconcile-route", action="store_true", help="Explicitly reconcile a changed saved route without stopping unrelated owners")
    args = parser.parse_args()
    if (not args.settings and not args.task) or (args.open_settings and not args.settings):
        parser.error("Supply --task for a card or use --settings; --open-settings requires --settings")
    try:
        result = connect(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        result = {"status": "unavailable", "task": args.task, "footer": "FlightCheck: &lt; status /&gt;",
                  "error": str(error), "browser_reachability": "unobserved", "browser_rendering": "unobserved"}
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "published" else 1


if __name__ == "__main__":
    internal = internal_main()
    raise SystemExit(main() if internal is None else internal)
