"""Private, exact ownership records for disposable card runtime processes.

A request is addressed to one generation of a cooperative child, not to a PID.
The child observes its own request and exits; the controller independently
checks process and endpoint absence. Records survive interruption for replay.
"""

import contextlib
import errno
import fcntl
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
LEDGER_IDENTITY = "FLIGHTCHECK_RUNTIME_LEDGER_IDENTITY"
EXTERNAL_BINDING_REQUIRED = "FLIGHTCHECK_RUNTIME_EXTERNAL_BINDING_REQUIRED"
GENERATION = "FLIGHTCHECK_RUNTIME_GENERATION"
LOCAL_LEDGER_BINDING = "runtime-resources.binding.json"


def private_directory(path, *, create=True):
    path = Path(path)
    if not path.is_absolute() or path != path.resolve():
        raise ValueError("Runtime records require an exact absolute nonsymlink path")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = path.stat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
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


def verify_external_ledger(ledger, *, observed=None, owner_root=None):
    ledger = Path(ledger)
    if not ledger.is_dir() or ledger.is_symlink():
        raise ValueError("Required external runtime ledger is unavailable")
    ledger = private_directory(ledger, create=False)
    expected = os.environ.get(LEDGER_IDENTITY)
    if expected and owner_identity(ledger) != json.loads(expected):
        raise ValueError("Original external runtime ledger identity changed")
    if os.environ.get(SCOPE):
        external_generation_index(ledger, os.environ[SCOPE], required=external_binding_required(ledger),
                                  observed=observed, owner_root=owner_root)
    return ledger


def local_ledger_identity(owner, ledger):
    metadata = ledger.lstat()
    if (not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid()
            or stat.S_IMODE(metadata.st_mode) & 0o077 or ledger != ledger.resolve()):
        raise ValueError("Original local runtime ledger must be an exact private directory")
    return {"owner": str(owner), "owner_identity": owner_identity(owner),
            "ledger": str(ledger), "ledger_identity": {"device": metadata.st_dev, "inode": metadata.st_ino},
            "host": socket.gethostname()}


def ledger_generation_records(ledger):
    return {path.name: read_record(path)
            for pattern in ("*.json", "*.intent") for path in ledger.glob(pattern)}


def generation_ownership(record):
    return {key: record.get(key) for key in ("task", "kind", "checkout")}


def generation_bindings(records):
    return {name: digest(record) for name, record in records.items()}


def binding_ownership(records):
    return {name: generation_ownership(record) for name, record in records.items()}


def read_local_binding(owner):
    owner = Path(owner)
    ledger = owner / "runtime-resources"
    binding = read_record(owner / LOCAL_LEDGER_BINDING)
    identity = local_ledger_identity(owner, ledger)
    if binding.get("schema") == 1 and binding == {"schema": 1, **identity}:
        return binding  # Retain exact pre-index local binding compatibility.
    expected = binding.get("generations")
    schema = binding.get("schema")
    if (schema not in (2, 3) or not isinstance(expected, dict)
            or any(not isinstance(name, str) or Path(name).name != name
                   or Path(name).suffix not in (".json", ".intent") or not isinstance(value, str)
                   or len(value) != 64 for name, value in expected.items())):
        raise ValueError("Original local runtime ledger identity or generation binding changed")
    required = {"schema": schema, **identity, "generations": expected}
    if schema == 3:
        ownership = binding.get("ownership")
        if (not isinstance(ownership, dict) or ownership.keys() != expected.keys()
                or any(not isinstance(claim, dict) or set(claim) != {"task", "kind", "checkout"}
                       or not isinstance(claim["task"], str) or not isinstance(claim["kind"], str)
                       or (claim["checkout"] is not None and not isinstance(claim["checkout"], str))
                       for claim in ownership.values())):
            raise ValueError("Original local runtime generation ownership is incomplete")
        required["ownership"] = ownership
    if binding != required:
        raise ValueError("Original local runtime ledger identity or generation binding changed")
    return binding


def verify_local_ledger(owner):
    """Observe original directory and generation bindings without recreating them."""
    owner = Path(owner)
    ledger = owner / "runtime-resources"
    binding = read_local_binding(owner)
    records = ledger_generation_records(ledger)
    if (binding.get("schema") in (2, 3) and binding["generations"] != generation_bindings(records)
            or binding.get("schema") == 3 and binding["ownership"] != binding_ownership(records)):
        raise ValueError("Original local runtime generation or reservation evidence is missing or changed")
    return ledger



def reconcile_local_ledger(owner, decision, *, task, checkouts, validate_current=None):
    """Renew only a device-number change on an idle, exact indexed card ledger.

    The lifecycle controller binds the owner decision to the selected flight and
    candidate and reobserves that boundary before publishing. Preserve the original binding and the observed absence
    before publishing the compatible replacement binding. No generation is edited.
    """
    owner = Path(owner)
    if not owner.is_dir() or owner != owner.resolve() or stat.S_IMODE(owner.stat().st_mode) & 0o077:
        raise ValueError("Reconciliation requires the existing exact private card owner")
    ledger = owner / "runtime-resources"
    binding_path = owner / LOCAL_LEDGER_BINDING
    original_sha = decision["original_binding_sha256"]
    if not isinstance(original_sha, str) or len(original_sha) != 64 or any(c not in "0123456789abcdef" for c in original_sha):
        raise ValueError("Reconciliation requires the exact original binding digest")
    history = owner / ("runtime-resources.reconciliation-" + original_sha + ".json")
    with runtime_admission(owner, dispose=True), generation_lock(owner / "runtime-resources.binding.lock", write=True):
        identity = local_ledger_identity(owner, ledger)
        if identity != decision["observed_identity"]:
            raise ValueError("Observed runtime ledger identity changed since the owner decision")
        binding = read_record(binding_path)
        try:
            previous = read_record(history)
        except FileNotFoundError:
            previous = None
        if previous is not None:
            if (previous.get("schema") != 1 or previous.get("decision") != decision
                    or digest(previous.get("original_binding")) != original_sha):
                raise ValueError("Runtime ledger reconciliation already has a different recorded decision")
            original = previous["original_binding"]
        else:
            original = binding
        if digest(original) != original_sha or original.get("schema") != 3:
            raise ValueError("Original schema-3 runtime generation binding changed or is unavailable")
        if set(original) != {"schema", "generations", "ownership", *identity}:
            raise ValueError("Original runtime ledger binding is incomplete")
        prior_identity = {key: original[key] for key in identity}
        if any(prior_identity[key] != identity[key] for key in ("owner", "ledger", "host")):
            raise ValueError("Reconciliation requires the same owner path, ledger path and host")
        for name in ("owner_identity", "ledger_identity"):
            before, after = prior_identity[name], identity[name]
            if (set(before) != {"device", "inode"} or before["inode"] != after["inode"]
                    or before["device"] == after["device"]):
                raise ValueError("Reconciliation requires unchanged directory inodes and a changed device number")
        if (prior_identity["owner_identity"]["device"] != prior_identity["ledger_identity"]["device"]
                or identity["owner_identity"]["device"] != identity["ledger_identity"]["device"]):
            raise ValueError("Owner and ledger must remain on the same filesystem")
        renewed = {**original, **identity}
        if binding not in (original, renewed) or binding == renewed and previous is None:
            raise ValueError("Runtime ledger binding changed outside this reconciliation")
        if previous is not None and previous.get("renewed_binding") != renewed:
            raise ValueError("Recorded reconciliation does not match the observed identity")
        records = ledger_generation_records(ledger)
        if original["generations"] != generation_bindings(records) or original["ownership"] != binding_ownership(records):
            raise ValueError("Original runtime generation evidence or ownership changed")
        def observe_absence():
            registered = set()
            observations = []
            for name, record in sorted(records.items()):
                path = ledger / name
                if (record.get("schema") != 1 or len(path.stem) != 32
                        or any(c not in "0123456789abcdef" for c in path.stem)
                        or path.stem != record.get("id") or record.get("host") != identity["host"]
                        or record.get("task") != task or record.get("owner") != str(owner)
                        or record.get("scope") != str(owner) or record.get("kind") not in ("monitor", "listener")
                        or record.get("checkout") not in (None, *checkouts)
                        or record.get("owner_identity", {}).get("inode") != identity["owner_identity"]["inode"]):
                    raise ValueError("Runtime generation does not belong to the selected card")
                if path.suffix == ".json":
                    observed, state, reason = observe(path, scope=owner)
                    if observed != record or state != "absent" or process_identity(record["process"]["pid"]) is not None:
                        raise ValueError("Registered runtime is not independently absent: " + name)
                    if record.get("child_process") and process_identity(record["child_process"]["pid"]) is not None:
                        raise ValueError("Registered runtime child is not independently absent: " + name)
                    if record.get("port") is not None and endpoint_open(record["port"]):
                        raise ValueError("Registered runtime endpoint is occupied: " + name)
                    registered.add(path)
                    observations.append({"id": record["id"], "state": state, "reason": reason})
            reservations = launch_dispositions(ledger, owner, None, registered)
            if any(row["state"] != "absent" for row in reservations):
                raise ValueError("Original runtime launch reservation is unresolved")
            return registered, observations, reservations

        registered, observations, reservations = observe_absence()
        receipt = {"schema": 1, "decision": decision, "original_binding": original,
                   "renewed_binding": renewed, "observations": observations, "reservations": reservations}
        if previous is not None:
            saved_reservations = previous.get("reservations")
            if (set(previous) != set(receipt) or previous.get("observations") != observations
                    or not isinstance(saved_reservations, list)
                    or sorted(saved_reservations, key=digest) != sorted(reservations, key=digest)):
                raise ValueError("The recorded runtime absence evidence changed or is incomplete")

        def verify_inventory():
            if (local_ledger_identity(owner, ledger) != identity or read_record(binding_path) != binding
                    or ledger_generation_records(ledger) != records):
                raise ValueError("Runtime owner or generation inventory changed during reconciliation")

        def reobserve_before_publication():
            if validate_current is not None:
                validate_current()
            verify_inventory()
            current_registered, current_observations, current_reservations = observe_absence()
            if (current_registered != registered or current_observations != observations
                    or sorted(current_reservations, key=digest) != sorted(reservations, key=digest)):
                raise ValueError("Runtime absence evidence changed during reconciliation")
            verify_inventory()

        reobserve_before_publication()
        if previous is None:
            write_record(history, receipt, replace=False)
        directory = os.open(owner, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
            if binding == original:
                reobserve_before_publication()
                write_record(binding_path, renewed)
                os.fsync(directory)
            verify_local_ledger(owner)
        finally:
            os.close(directory)
        return {"status": "reconciled" if binding == original else "already_reconciled",
                "original_binding_sha256": original_sha, "renewed_binding_sha256": digest(renewed),
                "history": str(history), "registered_absent": len(registered),
                "reservations_absent": len(reservations)}


def local_ledger(owner):
    binding = owner / LOCAL_LEDGER_BINDING
    try:
        binding.lstat()
    except FileNotFoundError:
        ledger = private_directory(owner / "runtime-resources")
        records = ledger_generation_records(ledger)
        try:
            write_record(binding, {"schema": 3, **local_ledger_identity(owner, ledger),
                         "generations": generation_bindings(records), "ownership": binding_ownership(records)}, replace=False)
        except FileExistsError:
            pass  # Concurrent generations must use the same original binding.
    read_local_binding(owner)
    return owner / "runtime-resources"


@contextlib.contextmanager
def generation_lock(lock, *, write=False):
    flags = (os.O_RDWR | os.O_CREAT) if write else os.O_RDONLY
    descriptor = os.open(lock, flags | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+" if write else "r") as stream:
        metadata = os.fstat(stream.fileno())
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid()
                or stat.S_IMODE(metadata.st_mode) & 0o077):
            raise ValueError("Runtime generation binding lock must be an exact private regular file")
        fcntl.flock(stream, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        yield


def external_binding_required(ledger):
    return os.environ.get(EXTERNAL_BINDING_REQUIRED) == str(Path(ledger))


def external_binding_path(ledger):
    ledger = Path(ledger)
    return ledger.with_name(ledger.name + ".binding.json")


def external_generation_index(ledger, scope, *, required=False, initialize=False, registration=None,
                              observed=None, owner_root=None):
    """Bind external registrations outside their ledger before readiness.

    Native attempts initialize an empty index before any worker starts. Legacy
    external ledgers without an index remain readable for historical recovery.
    """
    ledger = Path(ledger)
    marker = external_binding_path(ledger)
    write = initialize or registration is not None
    if not write and not marker.exists() and not marker.is_symlink():
        if required or any(record.get("external_binding") for record in ledger_generation_records(ledger).values()):
            raise ValueError("Original external runtime generation binding is missing")
        return None
    if not ledger.is_dir() or ledger.is_symlink():
        raise ValueError("Required external runtime ledger is unavailable")
    private_directory(ledger, create=False)
    lock = marker.with_suffix(".lock")
    with generation_lock(lock, write=write):
        records = ledger_generation_records(ledger)
        binding = {"schema": 1, "ledger": str(ledger), "ledger_identity": owner_identity(ledger),
                   "scope": str(Path(scope).resolve()), "host": socket.gethostname(),
                   "generations": generation_bindings(records)}
        try:
            original = read_record(marker)
        except FileNotFoundError:
            if (required or not write or any(record.get("external_binding") for record in records.values())):
                raise ValueError("Original external runtime generation binding is missing")
            write_record(marker, binding, replace=False)
        else:
            if original != binding:
                raise ValueError("Original external runtime generation or reservation evidence is missing or changed")
        if registration is not None:
            path, record = registration
            if path.name in records:
                raise FileExistsError(str(path))
            binding["generations"][path.name] = digest(record)
            write_record(marker, binding)
            write_record(path, record, replace=False)
        if observed is not None:
            selected = {name: value for name, value in binding["generations"].items()
                        if owner_root is None or Path(records[name]["owner"]).is_relative_to(Path(owner_root).resolve())}
            dispositions = {}
            for row in observed:
                intent = row.get("intent")
                resource = row.get("resource")
                if intent is not None:
                    dispositions[intent["id"] + ".intent"] = digest(intent)
                if resource is not None:
                    identifier = resource["id"]
                    dispositions[identifier + ".json"] = digest(resource)
                    if resource.get("intent_sha256"):
                        dispositions[identifier + ".intent"] = resource["intent_sha256"]
            if selected != dispositions:
                raise ValueError("External runtime generation inventory changed before verified settlement")
        return binding


def write_generation_record(owner, ledger, path, record):
    """Bind each intent and direct registration before exposing the record."""
    if ledger != owner / "runtime-resources":
        external_generation_index(ledger, record["scope"], required=external_binding_required(ledger),
                                  registration=(path, record))
        return
    lock = owner / "runtime-resources.binding.lock"
    with generation_lock(lock, write=True):
        verify_local_ledger(owner)
        binding = read_local_binding(owner)
        records = ledger_generation_records(ledger)
        if path.name in records:
            raise FileExistsError(str(path))
        records[path.name] = record
        binding = {**binding, "schema": 3, "generations": generation_bindings(records),
                   "ownership": binding_ownership(records)}
        write_record(owner / LOCAL_LEDGER_BINDING, binding)
        write_record(path, record, replace=False)


@contextlib.contextmanager
def runtime_admission(owner, *, dispose=False, expected_identity=None):
    """Share owner ancestry during registration; close one exact scope for disposal.

    Directory handles bind the actual inodes without creating lock files in
    scratch. Nested scopes and registrations use the same ordered ancestry.
    The exclusive scope handle remains open until the caller finishes removal.
    """
    owner = Path(owner).resolve(strict=True)
    uid = os.geteuid()
    with contextlib.ExitStack() as handles:
        for path in (*reversed(owner.parents), owner):
            before = path.lstat()
            if before.st_uid != uid and path != owner:
                continue
            descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            handles.callback(os.close, descriptor)
            actual = os.fstat(descriptor)
            identity = {"device": actual.st_dev, "inode": actual.st_ino}
            if (actual.st_uid != uid or not stat.S_ISDIR(actual.st_mode)
                    or identity != {"device": before.st_dev, "inode": before.st_ino}):
                raise ValueError("Original runtime admission directory identity changed")
            exclusive = dispose and path == owner
            if exclusive and expected_identity is not None and any(
                    identity[key] != expected_identity[key] for key in ("device", "inode")):
                raise ValueError("Original runtime disposal admission scope identity changed")
            try:
                fcntl.flock(descriptor, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            except BlockingIOError as error:
                reason = "Runtime disposal admission could not be closed" if dispose else "Runtime registration admission is closed"
                raise ValueError(reason + ": " + str(path)) from error
        yield owner


def location(owner):
    owner = Path(owner).resolve()
    scope_value, ledger_value = os.environ.get(SCOPE), os.environ.get(LEDGER)
    if bool(scope_value) != bool(ledger_value):
        raise ValueError("Runtime scope and evidence ledger must be supplied together")
    if scope_value:
        scope = Path(scope_value).resolve()
        if owner != scope and scope not in owner.parents:
            raise ValueError("Disposable runtime owner lies outside its assigned scope")
        ledger = (verify_external_ledger(ledger_value) if os.environ.get(LEDGER_IDENTITY)
                  else private_directory(Path(ledger_value)))
        if scope == ledger or scope in ledger.parents:
            raise ValueError("Disposable runtime evidence must survive scratch disposal")
    else:
        scope = owner
        ledger = local_ledger(owner)
    return owner, scope, ledger


def owner_identity(owner):
    metadata = owner.stat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid():
        raise ValueError("Runtime owner must be a directory belonging to the current user")
    return {"device": metadata.st_dev, "inode": metadata.st_ino}


class Launch:
    """Reserve ownership before starting a detached process."""

    def __init__(self, kind, task, owner):
        with runtime_admission(owner) as owner:
            owner, scope, ledger = location(owner)
            self.generation = uuid.uuid4().hex
            self.path = ledger / (self.generation + ".intent")
            self.intent = {"schema": 1, "id": self.generation, "kind": kind, "task": task,
                           "owner": str(owner), "scope": str(scope), "owner_identity": owner_identity(owner),
                           "host": socket.gethostname()}
            if ledger == owner / "runtime-resources":
                self.intent["local_binding"] = "generation-index-v3"
            else:
                self.intent["external_binding"] = "generation-index-v1"
            write_generation_record(owner, ledger, self.path, self.intent)
            self.environment = dict(os.environ, **{GENERATION: self.generation})

    def abandoned(self, process):
        # Only the launcher with its original direct Popen handle can establish
        # failed startup without a registered generation.
        if process is not None and process.poll() is None:
            raise ValueError("Cannot abandon a live runtime launch")
        if not self.path.with_suffix(".json").exists():
            if self.intent["kind"] == "forward" and process is not None:
                # The owner may have been interrupted while starting its SSH
                # child. Only registration can establish that child's identity.
                return
            write_record(self.path.with_suffix(".abandoned"), {"intent_sha256": digest(self.intent),
                         "state": "not_registered_after_verified_launch_exit"})


class Runtime:
    """A record written by the actual process before announcing readiness."""

    def __init__(self, kind, task, owner, *, port=None, checkout=None, child_process=None):
        with runtime_admission(owner) as owner:
            owner, scope, ledger = location(owner)
            identity = process_identity(os.getpid())
            if identity is None or identity["uid"] != os.geteuid():
                raise ValueError("Cannot establish the runtime process identity")
            reserved = os.environ.pop(GENERATION, None)
            generation = reserved or uuid.uuid4().hex
            if len(generation) != 32 or any(char not in "0123456789abcdef" for char in generation):
                raise ValueError("Invalid runtime generation")
            directory_identity = owner_identity(owner)
            self.record = {"schema": 1, "id": generation, "kind": kind, "task": task,
                           "owner": str(owner), "scope": str(scope), "process": identity,
                           "owner_identity": directory_identity,
                           "host": socket.gethostname(),
                           "port": port, "checkout": str(checkout) if checkout is not None else None}
            if ledger == owner / "runtime-resources":
                self.record["local_binding"] = "generation-index-v3"
            else:
                self.record["external_binding"] = "generation-index-v1"
            if child_process is not None:
                child = process_identity(child_process.pid)
                if child is None:
                    code = child_process.poll()
                    if code is None:
                        raise ValueError("Cannot establish the SSH child identity")
                    self.record["child_exit_code"] = code
                elif child["uid"] != os.geteuid():
                    raise ValueError("Cannot establish the SSH child identity")
                else:
                    self.record["child_process"] = child
            self.path = ledger / (self.record["id"] + ".json")
            if reserved:
                intent = read_record(self.path.with_suffix(".intent"))
                expected = {key: self.record[key] for key in ("schema", "id", "kind", "task", "owner", "scope", "owner_identity", "host")}
                if ledger == owner / "runtime-resources" and intent.get("local_binding") in ("generation-index-v2", "generation-index-v3"):
                    expected["local_binding"] = intent["local_binding"]
                if ledger != owner / "runtime-resources" and intent.get("external_binding") == "generation-index-v1":
                    expected["external_binding"] = intent["external_binding"]
                if intent != expected:
                    raise ValueError("Detached runtime does not match its original launch reservation")
                self.record["intent_sha256"] = digest(intent)
            write_generation_record(owner, ledger, self.path, self.record)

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
    private_directory(ledger, create=False)
    return sorted(ledger.glob("*.json"))


def observe(path, *, scope):
    """Read one registered generation without requesting a stop."""
    path = Path(path)
    record = read_record(path)
    if (record.get("schema") != 1 or path.name != record.get("id", "") + ".json"
            or record.get("scope") != str(Path(scope).resolve())
            or record.get("host") != socket.gethostname()):
        raise ValueError("Runtime resource is outside its authorized scope")
    if record.get("intent_sha256") and digest(read_record(path.with_suffix(".intent"))) != record["intent_sha256"]:
        raise ValueError("Original runtime launch reservation changed")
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


def launch_dispositions(ledger, scope, owner_root, observed):
    """Account for every reservation against the records actually observed this pass."""
    results = []
    reported = set()
    for path in Path(ledger).glob("*.intent"):
        try:
            intent = read_record(path)
            if owner_root is not None and not Path(intent["owner"]).is_relative_to(Path(owner_root).resolve()):
                continue
            if intent["scope"] != str(Path(scope).resolve()) or path.stem != intent["id"]:
                raise ValueError("Launch reservation lies outside the exact authorized scope")
            record = path.with_suffix(".json")
            if record.exists():
                if read_record(record).get("intent_sha256") != digest(intent):
                    raise ValueError("Runtime registration has no matching original launch reservation")
                if record not in observed:
                    reported.add(record)
                    results.append({"intent": intent, "state": "unresolved",
                                    "reason": "Runtime registered after the observed inventory; reconcile its exact generation"})
                continue
            try:
                abandoned = read_record(path.with_suffix(".abandoned"))
            except FileNotFoundError:
                abandoned = None
            if abandoned == {"intent_sha256": digest(intent), "state": "not_registered_after_verified_launch_exit"}:
                results.append({"intent": intent, "state": "absent", "reason": "Direct owner verified startup exit without registration"})
            else:
                results.append({"intent": intent, "state": "unresolved", "reason": "Detached launch has no reconciled generation or verified startup exit"})
        except (OSError, ValueError, KeyError, TypeError) as error:
            results.append({"record": str(path), "state": "unresolved", "reason": str(error)})
    # Reobserve records after reservations, including direct registrations that
    # have no launch intent. A generation missing from the earlier observation
    # never supplies a terminal disposition simply by appearing in the ledger.
    for path in entries(ledger):
        if path in observed or path in reported:
            continue
        try:
            record = read_record(path)
            if owner_root is not None and not Path(record["owner"]).is_relative_to(Path(owner_root).resolve()):
                continue
            results.append({"resource": record, "state": "unresolved",
                            "reason": "Runtime registration changed during inventory; reconcile its exact generation"})
        except (OSError, ValueError, KeyError, TypeError) as error:
            results.append({"record": str(path), "state": "unresolved", "reason": str(error)})
    return results


def reconcile_scope(ledger, *, scope, stop=False, owner_root=None):
    results = []
    seen = set()
    ledger = Path(ledger)
    external = ledger != Path(scope).resolve() / "runtime-resources"
    required = external_binding_required(ledger)
    if external:
        try:
            external_generation_index(ledger, scope, required=required)
        except (OSError, ValueError, KeyError, TypeError) as error:
            return [{"state": "unresolved", "reason": str(error)}]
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
            break
        # Stop publishers/supervisors first to prevent replacement listeners.
        for _, _, path in sorted(selected):
            seen.add(path)
            try:
                results.append(reconcile(path, scope=scope, stop=stop, timeout=15))
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                results.append({"record": str(path), "state": "unresolved", "reason": str(error)})
    else:
        if stop:
            results.append({"state": "unresolved", "reason": "Runtime registration did not settle during teardown"})
    results.extend(launch_dispositions(ledger, scope, owner_root, seen))
    if external:
        try:
            external_generation_index(ledger, scope, required=required, observed=results, owner_root=owner_root)
        except (OSError, ValueError, KeyError, TypeError) as error:
            results.append({"state": "unresolved", "reason": str(error)})
    return results


def local_scope_generation_proof(scope):
    """The original local ledger and generation evidence, independent of stop state."""
    return [(ledger["ledger"], ledger["identity"], ledger["binding"], ledger["files"])
            for ledger in scope["ledgers"]]


def empty_qualification_archive(ledger, root):
    """Recognize a nested, disposed report with no runtime generations.

    A qualification report groups its external ledgers under the same basename
    as a local ledger. Copies of an inert report can retain the original paths;
    neither a nonempty nor an unverified archive is excluded from settlement.
    """
    names = ("c", "1", "2")
    expected = {name + suffix for name in names for suffix in ("", ".binding.json", ".binding.lock")}
    if {path.name for path in ledger.iterdir()} != expected:
        return False
    try:
        plan = read_record(ledger.parent / "runtime-plan.json")
        cleanup = read_record(ledger.parent / "runtime-cleanup.json")
        scratch = Path(plan["scratch"])
        if (plan["schema"] != 2 or plan["runtime_policy"] != "registered-v5"
                or plan["host"] != socket.gethostname() or not scratch.is_relative_to(root)
                or scratch.exists() or scratch.is_symlink()
                or cleanup["attempt"] != plan["attempt"] or cleanup["scratch"] != str(scratch)
                or cleanup["clean"] is not True or cleanup["blockers"]
                or cleanup["scratch_disposition"] not in ("removed", "already_absent")
                or set(plan["workers"]) != set(names)
                or any(row["state"] != "terminal" for row in plan["workers"].values())):
            return False
        scopes = {row["scope"]: row for row in cleanup["scopes"]}
        local = {row["scope"]: row for row in cleanup["local_scopes"]}
        for name in names:
            child = ledger / name
            metadata = child.lstat()
            if (not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid()
                    or stat.S_IMODE(metadata.st_mode) & 0o077 or any(child.iterdir())):
                return False
            lock = (ledger / (name + ".binding.lock")).lstat()
            if (not stat.S_ISREG(lock.st_mode) or lock.st_uid != os.geteuid()
                    or stat.S_IMODE(lock.st_mode) & 0o077):
                return False
            binding = read_record(ledger / (name + ".binding.json"))
            original = plan["ledgers"][name]
            scope = str(scratch / name)
            if (binding != {"schema": 1, "scope": scope, "host": plan["host"],
                            "ledger": original["path"], "generations": {},
                            "ledger_identity": {key: original["identity"][key] for key in ("device", "inode")}}
                    or scopes[scope]["binding"] != binding or scopes[scope]["resources"]
                    or scopes[scope]["final_binding"] != binding or scopes[scope]["final_observation"]
                    or local[scope]["clean"] is not True or local[scope]["ledgers"]
                    or local[scope]["final_observation"]["clean"] is not True
                    or local[scope]["final_observation"]["ledgers"]):
                return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def reconcile_local_scope(root, *, stop=False):
    """Settle compatibility ledgers inside an exact disposable fixture scope.

    Return the observed binding, generation records and disposition before the
    owning caller considers removing scratch. No local evidence is recreated.
    """
    root = Path(root).resolve()
    observed = {}
    observed_bindings = {}
    report = {"schema": 1, "scope": str(root), "ledgers": [], "blockers": [], "clean": False}

    def local_ledgers():
        current = {}
        bindings = {}
        for binding_path in root.rglob(LOCAL_LEDGER_BINDING):
            ledger = verify_local_ledger(binding_path.parent)
            bindings[ledger] = read_local_binding(binding_path.parent)
        for ledger in root.rglob("runtime-resources"):
            if ledger.is_symlink() or not ledger.is_dir() or ledger != ledger.resolve():
                raise ValueError(f"Invalid local runtime ledger: {ledger}")
            identity = owner_identity(ledger)
            if ledger in observed and observed[ledger] != identity:
                raise ValueError(f"Original local runtime ledger changed: {ledger}")
            binding = bindings.get(ledger)
            if binding is None:
                # A local generation can register between the marker scan and
                # this directory scan. Observe its actual sibling binding now.
                marker = ledger.parent / LOCAL_LEDGER_BINDING
                try:
                    marker.lstat()
                except FileNotFoundError:
                    pass
                else:
                    verify_local_ledger(ledger.parent)
                    binding = read_local_binding(ledger.parent)
                    bindings[ledger] = binding
            if binding is None and ledger not in observed and empty_qualification_archive(ledger, root):
                continue
            previous = observed_bindings.get(ledger)
            if previous is not None:
                def creation(value):
                    return {key: data for key, data in value.items() if key not in ("schema", "generations", "ownership")}
                if (binding is None or creation(previous) != creation(binding)
                        or any(binding.get("generations", {}).get(key) != value
                               for key, value in previous.get("generations", {}).items())
                        or any(binding.get("ownership", {}).get(key) != value
                               for key, value in previous.get("ownership", {}).items())):
                    raise ValueError(f"Original local runtime binding changed: {ledger}")
            if binding is None and any(read_record(path).get("local_binding")
                                       for path in (*entries(ledger), *ledger.glob("*.intent"))):
                raise ValueError(f"Original local runtime generation binding is missing: {ledger}")
            current[ledger] = {"identity": identity, "binding": binding}
        if (observed.keys() - current.keys()) or (bindings.keys() - current.keys()):
            raise ValueError("Original local runtime ledger disappeared")
        observed.update({ledger: data["identity"] for ledger, data in current.items()})
        observed_bindings.update(bindings)
        return current

    def generations(ledgers):
        return {path: digest(read_record(path)) for ledger in ledgers
                for pattern in ("*.json", "*.intent", "*.abandoned") for path in ledger.glob(pattern)}

    try:
        for _ in range(3 if stop else 1):
            first = local_ledgers()
            if stop:
                for ledger in sorted(first):
                    reconcile_scope(ledger, scope=ledger.parent, stop=True)
            final_ledgers = local_ledgers()
            before = generations(final_ledgers)
            results = {ledger: reconcile_scope(ledger, scope=ledger.parent, stop=stop)
                       for ledger in sorted(final_ledgers)}
            current = local_ledgers()
            if current != final_ledgers or generations(current) != before:
                continue
            snapshots = [{"ledger": str(ledger), "identity": current[ledger]["identity"],
                          "binding": current[ledger]["binding"], "resources": results[ledger],
                          "files": {path.name: read_record(path)
                                    for pattern in ("*.json", "*.intent", "*.abandoned", "*.outcome")
                                    for path in ledger.glob(pattern)}} for ledger in sorted(current)]
            latest = local_ledgers()
            if latest != current or generations(latest) != before:
                continue
            report["ledgers"] = snapshots
            terminal = ("stopped", "absent") if stop else ("absent",)
            report["clean"] = all(row["state"] in terminal for rows in results.values() for row in rows)
            if report["clean"] or not stop:
                return report
        report["blockers"].append("Local runtime inventory or dispositions did not settle")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        report["blockers"].append(str(error))
    return report
