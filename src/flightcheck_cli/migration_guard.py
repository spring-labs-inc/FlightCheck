"""Serialize project migration against the Registry used by released clients.

The Registry lock alone cannot protect an interrupted transaction. An installed
0.2.0 reader ignores sidecars, but fails closed on an unsupported envelope. The
migration keeps that envelope in place until the project is verified and gives
waiting writers a new revision when the normal Registry is restored.
"""

from contextlib import contextmanager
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


INTENT = "project-migration.json"
FENCE_SCHEMA = "flightcheck-project-migration-v1"


def pending(state):
    return tx.no_links(Path(state) / INTENT).exists()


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


def conflicts(root, common_dir, registry, *, reservations=None):
    """Report conflicts without creating a Registry or taking write authority."""
    try:
        records = registry.read()["records"]
    except ValueError:
        raw = _private_bytes(registry.path)
        value = json.loads(raw) if raw is not None else None
        if isinstance(value, dict) and value.get("schema") == FENCE_SCHEMA:
            return ["A project migration is reserved; run flightcheck upgrade recover from its original project"]
        raise
    return _ownership_conflicts(records, root, common_dir, reservations)


@contextmanager
def _registry_lock(registry):
    directory = registry._private(create=True)
    path = tx.no_links(directory / "lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "a+b") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Migration requires the private regular Registry lock")
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def _fence(intent):
    return encoded({"schema": FENCE_SCHEMA, "migration": intent["migration"]})


def _original(intent):
    value = intent["original"]
    raw = None if value is None else base64.b64decode(value, validate=True)
    if (sha(raw) if raw is not None else None) != intent["original_sha256"]:
        raise ValueError("Migration Registry backup digest mismatch; retain recovery state")
    return raw


def _released(intent):
    raw = _original(intent)
    document = json.loads(raw) if raw is not None else {"schema": 1, "records": []}
    document["project_migration_generation"] = intent["migration"]
    return encoded(document)


class _Migration:
    def __init__(self, path, registry, intent=None, armed=False):
        self.path = path
        self.registry = registry
        self.intent = intent
        self.armed = armed

    @property
    def token(self):
        return self.intent["migration"] if self.intent is not None else None

    def complete(self):
        """Reopen activation only after the caller verifies a coherent project."""
        if self.intent is None:
            return
        if self.armed:
            if _private_bytes(self.registry.path) != _fence(self.intent):
                raise ValueError("Migration Registry reservation changed; retain recovery state")
            self.intent["phase"] = "releasing"
            tx.atomic(self.path, encoded(self.intent))
            tx.atomic(self.registry.path, _released(self.intent))
            self.armed = False
        self.path.unlink()
        tx.sync_dir(self.path.parent)
        self.intent = None


def _recover(path, registry, binding):
    raw = _private_bytes(path)
    if raw is None:
        registry.read()
        return _Migration(path, registry)
    intent = json.loads(raw)
    if (not isinstance(intent, dict) or intent.get("schema") != 1 or intent.get("binding") != binding
            or not isinstance(intent.get("migration"), str) or not re.fullmatch(r"[0-9a-f]{32}", intent["migration"])
            or intent.get("phase") not in ("arming", "guarded", "releasing")):
        raise ValueError("Migration recovery must use its recorded project, clone and Registry")
    registry_bytes = _private_bytes(registry.path)
    if registry_bytes == _fence(intent):
        _released(intent)  # Validate the retained original envelope before any recovery writes.
        return _Migration(path, registry, intent, armed=True)
    if intent["phase"] == "guarded" or (intent["phase"] == "releasing" and registry_bytes is None):
        raise ValueError("Migration Registry reservation is missing or changed; retain recovery state")
    # A crash before arming reserved nothing. A crash after reopening may have
    # been followed by a normal Registry save. Preserve the live Registry.
    registry.read()
    return _Migration(path, registry, intent)


@contextmanager
def migration(root, common_dir, registry, state, *, recovering=False, reservations=None):
    """Hold the released activation lock and maintain the durable write fence."""
    root, common_dir = Path(root), Path(common_dir)
    if any(parent in (root, common_dir) for parent in (registry.directory, *registry.directory.parents)):
        raise ValueError("Keep the migration Registry outside the project and Git administrative directory")
    path = tx.no_links(Path(state) / INTENT)
    binding = {"project": str(root), "git_common_dir": str(common_dir), "registry": str(registry.directory)}
    with _registry_lock(registry):
        if recovering:
            yield _recover(path, registry, binding)
            return
        if pending(state):
            raise ValueError("A project migration is reserved; run flightcheck upgrade recover first")
        blockers = conflicts(root, common_dir, registry, reservations=reservations)
        if blockers:
            raise ValueError("; ".join(blockers))
        original = _private_bytes(registry.path)
        intent = {"schema": 1, "binding": binding, "migration": uuid.uuid4().hex, "phase": "arming",
                  "original": base64.b64encode(original).decode("ascii") if original is not None else None,
                  "original_sha256": sha(original) if original is not None else None}
        tx.atomic(path, encoded(intent))
        tx.atomic(registry.path, _fence(intent))
        intent["phase"] = "guarded"
        tx.atomic(path, encoded(intent))
        yield _Migration(path, registry, intent, armed=True)
