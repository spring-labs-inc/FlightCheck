"""Private, exact ownership records for disposable card runtime processes.

A request is addressed to one generation of a cooperative child, not to a PID.
The child observes its own request and exits; the controller independently
checks process and endpoint absence. Records survive interruption for replay.
"""

import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import tempfile
import time
import uuid


SCOPE = "FLIGHTCHECK_RUNTIME_SCOPE"
LEDGER = "FLIGHTCHECK_RUNTIME_LEDGER"
GENERATION = "FLIGHTCHECK_RUNTIME_GENERATION"


def private_directory(path):
    path = Path(path)
    if not path.is_absolute() or path != path.resolve():
        raise ValueError("Runtime records require an exact absolute nonsymlink path")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = path.stat()
    if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
        raise ValueError("Runtime records require an owner-only directory")
    return path


def write_record(path, value, *, replace=True):
    path = Path(path)
    fd, pending = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(pending, path)
        else:
            os.link(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


def read_record(path):
    path = Path(path)
    metadata = path.lstat()
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid()
            or stat.S_IMODE(metadata.st_mode) & 0o077 or path != path.resolve()):
        raise ValueError("Runtime records must be exact private regular files")
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def process_identity(pid):
    if type(pid) is not int or pid < 2:
        raise ValueError("Invalid runtime process identifier")
    result = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "uid=", "-o", "stat=",
                             "-o", "lstart=", "-o", "command="],
                            capture_output=True, text=True, timeout=2,
                            env=dict(os.environ, LC_ALL="C"))
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return None
    result.check_returncode()
    fields = result.stdout.strip().split(maxsplit=7)
    if len(fields) != 8:
        raise ValueError("Process identity observation was incomplete")
    if fields[1].startswith("Z"):
        return None
    return {"pid": pid, "uid": int(fields[0]), "started": " ".join(fields[2:7]),
            "command": fields[7]}


def endpoint_open(port):
    if type(port) is not int or not 0 < port <= 65535:
        raise ValueError("Invalid runtime endpoint")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(.2)
        result = connection.connect_ex(("127.0.0.1", port))
        if result == 0:
            return True
        if result == errno.ECONNREFUSED:
            return False
        raise OSError(result, "Loopback endpoint absence could not be established")


class Runtime:
    """A record written by the actual process before announcing readiness."""

    def __init__(self, kind, task, owner, *, port=None, checkout=None, child_process=None):
        owner = Path(owner).resolve()
        scope_value, ledger_value = os.environ.get(SCOPE), os.environ.get(LEDGER)
        if bool(scope_value) != bool(ledger_value):
            raise ValueError("Runtime scope and evidence ledger must be supplied together")
        if scope_value:
            scope = Path(scope_value).resolve()
            if owner != scope and scope not in owner.parents:
                raise ValueError("Disposable runtime owner lies outside its assigned scope")
            ledger = private_directory(Path(ledger_value))
            if scope == ledger or scope in ledger.parents:
                raise ValueError("Disposable runtime evidence must survive scratch disposal")
        else:
            scope = owner
            ledger = private_directory(owner / "runtime-resources")
        identity = process_identity(os.getpid())
        if identity is None or identity["uid"] != os.geteuid():
            raise ValueError("Cannot establish the runtime process identity")
        generation = os.environ.pop(GENERATION, None) or uuid.uuid4().hex
        if len(generation) != 32 or any(char not in "0123456789abcdef" for char in generation):
            raise ValueError("Invalid runtime generation")
        owner_stat = owner.stat()
        if not stat.S_ISDIR(owner_stat.st_mode) or owner_stat.st_uid != os.geteuid():
            raise ValueError("Runtime owner must be a directory belonging to the current user")
        self.record = {"schema": 1, "id": generation, "kind": kind, "task": task,
                       "owner": str(owner), "scope": str(scope), "process": identity,
                       "owner_identity": {"device": owner_stat.st_dev, "inode": owner_stat.st_ino},
                       "host": socket.gethostname(),
                       "port": port, "checkout": str(checkout) if checkout is not None else None}
        if child_process is not None:
            child = process_identity(child_process.pid)
            if child is None or child["uid"] != os.geteuid():
                raise ValueError("Cannot establish the SSH child identity")
            self.record["child_process"] = child
        self.path = ledger / (self.record["id"] + ".json")
        write_record(self.path, self.record, replace=False)

    def stop_requested(self):
        # A closed/missing fixture owner must not leave a live detached server.
        try:
            owner = Path(self.record["owner"]).lstat()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        if (not stat.S_ISDIR(owner.st_mode)
                or {"device": owner.st_dev, "inode": owner.st_ino} != self.record["owner_identity"]):
            return True
        try:
            request = read_record(self.path.with_suffix(".stop"))
        except FileNotFoundError:
            return False
        return request == {"id": self.record["id"], "record_sha256": digest(self.record)}


def await_registration(process, owner, kind, generation, timeout=5):
    """Require this detached child generation to register before readiness."""
    owner = Path(owner).resolve()
    ledger = Path(os.environ.get(LEDGER, owner / "runtime-resources"))
    path = ledger / (generation + ".json")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and process.poll() is None:
        try:
            record = read_record(path)
        except FileNotFoundError:
            time.sleep(.025)
            continue
        if (record.get("owner") != str(owner) or record.get("kind") != kind
                or record.get("process", {}).get("pid") != process.pid
                or process_identity(process.pid) != record.get("process")):
            raise ValueError("Detached runtime registration does not match its launch")
        return record
    raise ValueError("Detached runtime did not register before readiness")


def entries(ledger):
    ledger = Path(ledger)
    if not ledger.exists():
        return []
    private_directory(ledger)
    return sorted(ledger.glob("*.json"))


def observe(path, *, scope):
    """Read one registered generation without requesting a stop."""
    path = Path(path)
    record = read_record(path)
    if (record.get("schema") != 1 or path.name != record.get("id", "") + ".json"
            or record.get("scope") != str(Path(scope).resolve())
            or record.get("host") != socket.gethostname()):
        raise ValueError("Runtime resource is outside its authorized scope")
    expected = record["process"]
    if expected["uid"] != os.geteuid():
        raise ValueError("Runtime resource belongs to another user")
    try:
        outcome = read_record(path.with_suffix(".outcome"))
    except FileNotFoundError:
        outcome = None
    if outcome == {"record_sha256": digest(record), "state": "verified_absent"}:
        return record, "absent", "Recorded generation previously verified absent"
    current = process_identity(expected["pid"])
    port = record.get("port")
    if current is None:
        child = record.get("child_process")
        if child is not None and process_identity(child["pid"]) is not None:
            return record, "unresolved", "Recorded forward owner exited; its SSH child identity requires reconciliation"
        if port is not None and endpoint_open(port):
            return record, "unresolved", "Recorded process exited but its endpoint is occupied"
        return record, "absent", "Recorded process and endpoint are absent"
    if current != expected:
        return record, "unresolved", "Process identity changed; preserve the current owner"
    return record, "running", "Exact registered process identity is present"


def reconcile(path, *, scope, stop=False, timeout=5):
    """Preview or stop an exact generation using a private cooperative request.

    The caller supplies the verified ownership/cleanup scope. No signal is sent
    to an independently probed PID, and an endpoint replacement is preserved.
    """
    record, state, reason = observe(path, scope=scope)
    requested = Path(path).with_suffix(".stop")
    result = {"resource": record, "state": state, "reason": reason}
    if not stop:
        return result
    if state == "absent":
        write_record(Path(path).with_suffix(".outcome"), {"record_sha256": digest(record), "state": "verified_absent"})
        return result
    if state != "running":
        return result
    if read_record(path) != record:
        raise ValueError("Runtime record changed before stop request")
    request = {"id": record["id"], "record_sha256": digest(record)}
    try:
        previous = read_record(requested)
    except FileNotFoundError:
        write_record(requested, request)
    else:
        if previous != request:
            return dict(result, state="unresolved", reason="Existing stop request belongs to a different generation")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current, state, reason = observe(path, scope=scope)
        if current != record:
            return dict(result, state="unresolved", reason="Runtime record changed during cleanup")
        if state == "absent":
            write_record(Path(path).with_suffix(".outcome"), {"record_sha256": digest(record), "state": "verified_absent"})
            return dict(result, state="stopped", reason="Verified registered process and endpoint absence")
        # A process may briefly present a different command while exiting.
        # Continue observing without requesting anything from a replacement.
        # A persistent mismatch or occupied endpoint remains unresolved.
        time.sleep(.05)
    if state == "unresolved":
        return dict(result, state=state, reason=reason)
    return dict(result, state="unresolved", reason="Registered runtime did not exit after its stop request")


def reconcile_scope(ledger, *, scope, stop=False, owner_root=None):
    results = []
    seen = set()
    for attempt in range(4 if stop else 1):
        selected = []
        for path in entries(ledger):
            if path in seen:
                continue
            try:
                record = read_record(path)
                owner = Path(record["owner"])
                if owner_root is not None and not owner.is_relative_to(Path(owner_root).resolve()):
                    continue
                _, state, _ = observe(path, scope=scope)
                selected.append(({"supervisor": 0, "monitor": 0, "forward": 1, "listener": 2}.get(record["kind"], 1),
                                 state != "running", path))
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                seen.add(path)
                results.append({"record": str(path), "state": "unresolved", "reason": str(error)})
        if not selected:
            return results
        # Stop publishers/supervisors first to prevent replacement listeners.
        for _, _, path in sorted(selected):
            seen.add(path)
            try:
                results.append(reconcile(path, scope=scope, stop=stop, timeout=15))
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                results.append({"record": str(path), "state": "unresolved", "reason": str(error)})
    if stop:
        results.append({"state": "unresolved", "reason": "Runtime registration did not settle during teardown"})
    return results
