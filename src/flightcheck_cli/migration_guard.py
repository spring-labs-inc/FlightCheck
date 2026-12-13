"""Serialize project migration against the Registry used by released clients.

The Registry lock alone cannot protect an interrupted transaction. An installed
0.2.0 reader ignores sidecars, but fails closed on an unsupported envelope. The
migration keeps that envelope in place until the project is verified and gives
waiting writers a new revision when the normal Registry is restored.
"""

from contextlib import contextmanager, ExitStack
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import uuid

from . import transaction as tx
from .source import encoded, sha


FENCE_SCHEMA = "flightcheck-project-migration-v1"


def _private_bytes(path):
    try:
        fd = os.open(tx.no_links(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Migration requires a private regular file: " + str(path))
        return stream.read()


def _same_clone(record, common_dir):
    return record["repository"]["git_common_dir"] == str(common_dir)


def _ownership_conflicts(records, root, common_dir, reservations):
    blockers = []
    for record in records:
        if not _same_clone(record, common_dir):
            continue
        flight = record["flight"]
        if record["lifecycle"]["state"] != "closed":
            blockers.append("Unfinished flight " + flight + " owns resources in this clone")
        elif reservations is not None and reservations(record, path=root):
            blockers.append("Retained flight " + flight + " reserves this project path")
    return blockers


def _ordered(registries):
    if hasattr(registries, "directory"):
        registries = (registries,)
    by_path = {registry.directory: registry for registry in registries}
    if not by_path:
        raise ValueError("Project migration needs at least the clone Registry")
    return [by_path[path] for path in sorted(by_path, key=os.fsencode)]


def verify_lock_layout(state, registries):
    """Keep the installer lock and every Registry lock independently owned."""
    state = Path(state)
    for registry in _ordered(registries):
        directory = registry.directory
        if (directory == state or state in directory.parents
                or state.is_dir() and directory.is_dir() and state.samefile(directory)):
            raise ValueError("Use a separate Registry directory outside the project's private installer state: "
                             + str(directory))


def _conflicts_for(root, common_dir, registry, reservations):
    try:
        records = registry.read()["records"]
    except ValueError:
        raw = _private_bytes(registry.path)
        value = json.loads(raw) if raw is not None else None
        if isinstance(value, dict) and value.get("schema") == FENCE_SCHEMA:
            return ["A project migration is reserved; run flightcheck upgrade recover from its original project"]
        raise
    return _ownership_conflicts(records, root, common_dir, reservations)


def conflicts(root, common_dir, registries, *, reservations=None):
    """Report conflicts without creating a Registry or taking write authority."""
    return [f"{conflict} ({registry.directory})" for registry in _ordered(registries)
            for conflict in _conflicts_for(root, common_dir, registry, reservations)]


@contextmanager
def _registry_lock_file(registry):
    directory = registry._private(create=True)
    path = tx.no_links(directory / "lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "a+b") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) & 0o077 or info.st_nlink != 1):
            raise ValueError("Migration requires the private regular Registry lock")
        yield (info.st_dev, info.st_ino), stream


@contextmanager
def _registry_locks(registries):
    with ExitStack() as stack:
        locks = [stack.enter_context(_registry_lock_file(registry)) for registry in registries]
        if len({identity for identity, _ in locks}) != len(locks):
            raise ValueError("Use a single path per Registry; declared paths refer to the same lock")
        # Order by file identity so lexical aliases cannot invert the lock order
        # between two migrations with overlapping Registry sets.
        for _, stream in sorted(locks):
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def _fence(intent, registry):
    return encoded({"schema": FENCE_SCHEMA, "migration": intent["migration"],
                    "registry": str(registry.directory)})


def _backup(registry):
    original = _private_bytes(registry.path)
    return {"original": base64.b64encode(original).decode("ascii") if original is not None else None,
            "original_sha256": sha(original) if original is not None else None}


def _released(intent, registry):
    backup = intent["backups"][str(registry.directory)]
    original = backup["original"]
    raw = None if original is None else base64.b64decode(original, validate=True)
    if (sha(raw) if raw is not None else None) != backup["original_sha256"]:
        raise ValueError("Migration Registry backup digest mismatch; retain recovery state")
    document = json.loads(raw) if raw is not None else {"schema": 1, "records": []}
    if not isinstance(document, dict) or document.get("schema") != 1 or not isinstance(document.get("records"), list):
        raise ValueError("Migration Registry backup has an invalid envelope; retain recovery state")
    document["project_migration_generation"] = intent["migration"]
    return encoded(document)


class _Migration:
    def __init__(self, path, intent=None, armed=()):
        self.path = path
        self.intent = intent
        self.armed = armed

    @property
    def token(self):
        return self.intent["migration"] if self.intent is not None else None

    def complete(self):
        """Reopen activation only after the caller verifies a coherent project."""
        if self.intent is None:
            return
        released = []
        for registry in self.armed:
            if _private_bytes(registry.path) != _fence(self.intent, registry):
                raise ValueError("Migration Registry reservation changed; retain recovery state")
            released.append((registry.path, _released(self.intent, registry)))
        if released and self.intent["phase"] != "releasing":
            self.intent["phase"] = "releasing"
            self.intent["releasing"] = [str(registry.directory) for registry in self.armed]
            tx.atomic(self.path, encoded(self.intent))
        for path, raw in released:
            tx.atomic(path, raw)
        self.path.unlink()
        tx.sync_dir(self.path.parent)
        self.intent = None
        self.armed = ()


def _recovery_intent(path, binding):
    raw = _private_bytes(path)
    if raw is None:
        return None
    intent = json.loads(raw)
    if (not isinstance(intent, dict) or intent.get("schema") != 2 or intent.get("binding") != binding
            or not isinstance(intent.get("migration"), str) or not re.fullmatch(r"[0-9a-f]{32}", intent["migration"])
            or intent.get("phase") not in ("arming", "guarded", "releasing")):
        raise ValueError("Migration recovery must use its recorded project, clone and exact Registry set")
    release_paths = intent.get("releasing", [])
    if (not isinstance(release_paths, list) or any(path not in binding["registries"] for path in release_paths)
            or (intent["phase"] == "releasing") != bool(release_paths)):
        raise ValueError("Invalid migration Registry release intent; retain recovery state")
    return intent


def _recover(path, registries, intent):
    if intent is None:
        for registry in registries:
            registry.read()
        return _Migration(path)
    armed = []
    release_paths = intent.get("releasing", [])
    for registry in registries:
        observed = _private_bytes(registry.path)
        releasing = str(registry.directory) in release_paths
        if observed == _fence(intent, registry) and (intent["phase"] != "releasing" or releasing):
            _released(intent, registry)  # Verify the backup before the caller writes any project files.
            armed.append(registry)
            continue
        if intent["phase"] == "guarded" or (releasing and observed is None):
            raise ValueError("Migration Registry reservation is missing or changed; retain recovery state")
        # An unarmed or reopened Registry may already have committed a normal
        # save. Validate and preserve those live bytes.
        registry.read()
    return _Migration(path, intent, armed)


@contextmanager
def migration(root, common_dir, registries, state, *, recovering=False, reservations=None):
    """Hold the released activation locks and maintain the durable write fence."""
    root, common_dir = Path(root), Path(common_dir)
    registries = _ordered(registries)
    verify_lock_layout(state, registries)
    if any(root in registry.directory.parents or common_dir in registry.directory.parents
           or registry.directory in (root, common_dir) for registry in registries):
        raise ValueError("Keep the migration Registry outside the project and Git administrative directory")
    path = tx.no_links(Path(state) / tx.MIGRATION_INTENT)
    binding = {"project": str(root), "git_common_dir": str(common_dir),
               "registries": [str(registry.directory) for registry in registries]}
    intent = _recovery_intent(path, binding) if recovering else None
    with _registry_locks(registries):
        if recovering:
            yield _recover(path, registries, intent)
            return
        if tx.pending_migration(state):
            raise ValueError("A project migration is reserved; run flightcheck upgrade recover first")
        blockers = conflicts(root, common_dir, registries, reservations=reservations)
        if blockers:
            raise ValueError("; ".join(blockers))
        intent = {"schema": 2, "binding": binding, "migration": uuid.uuid4().hex, "phase": "arming",
                  "backups": {str(registry.directory): _backup(registry) for registry in registries}}
        tx.atomic(path, encoded(intent))
        for registry in registries:
            tx.atomic(registry.path, _fence(intent, registry))
        intent["phase"] = "guarded"
        tx.atomic(path, encoded(intent))
        yield _Migration(path, intent, registries)
