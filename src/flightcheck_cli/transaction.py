"""Private, recoverable project writes around the canonical installer.

The installer lock coordinates project writes and recovery. The migration
guard separately reserves the applicable activation Registries.
"""
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import uuid

from .source import encoded, sha


def no_links(path):
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError("Symlink path is unsupported: " + str(part))
    return path


def private_dir(path, create=True):
    no_links(path)
    if create:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
    if path.exists() and (not path.is_dir() or path.stat().st_uid != os.geteuid() or stat.S_IMODE(path.stat().st_mode) & 0o077):
        raise ValueError("Private installer storage must be owner-only (0700): " + str(path))
    return path


def directory(root, create=True):
    configured = os.environ.get("FLIGHTCHECK_INSTALLER_STATE_DIR")
    base = Path(configured).expanduser() if configured else Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "flightcheck/installer"
    if not base.is_absolute():
        raise ValueError("Installer state directory must be absolute")
    if base == root or root in base.parents:
        raise ValueError("Keep installer plans/backups outside the project")
    base = private_dir(base, create)
    return private_dir(base / sha(str(root).encode())[:24], create)


def private_file_bytes(path):
    try:
        fd = os.open(no_links(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Migration requires a private regular file: " + str(path))
        return stream.read()


def atomic(path, data, *, replace=True):
    no_links(path)
    fd, pending = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(pending, path)
        else:
            os.link(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)
    sync_dir(path.parent)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def locked(root):
    import fcntl
    state = directory(root)
    path = no_links(state / "lock")
    with path.open("a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield state


def journal(state):
    path = no_links(state / "transaction.json")
    if not path.exists():
        return None
    value = json.loads(path.read_text())
    if value.get("schema") != 1 or value.get("status") not in ("prepared", "rollback_required", "rolled_back", "committed"):
        raise ValueError("Invalid recovery journal: " + str(path))
    return value


MIGRATION_INTENT = "project-migration.json"


def pending_migration(state):
    return no_links(Path(state) / MIGRATION_INTENT).exists()


def pending(root):
    state = directory(root, False)
    value = journal(state)
    if value and value["status"] in ("prepared", "rollback_required"):
        return state, value
    return None


def file_state(module, root, name):
    path = module.safe_path(root, name)
    if not path.exists():
        return None, None
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Managed path is not a regular file: " + name)
    return path.read_bytes(), stat.S_IMODE(path.stat().st_mode)


def planned_after(op, mode):
    """Published identity and mode; a removal publishes an absent file (None, None)."""
    if (op["action"] == "remove") != (op["after"] is None) or (op["action"] == "remove" and op["before"] is None):
        raise ValueError("Invalid removal operation: " + op["path"])
    if op["after"] is None:
        return None, None
    return sha(op["after"]), op.get("after_mode", mode if mode is not None else 0o644)


def removed_directories(module, root, op):
    """Existing directories a removal may prune, bounded to the file's own ancestors."""
    rows = []
    ancestors = {str(parent) for parent in Path(op["path"]).parents if str(parent) != "."}
    for name in op.get("prune", ()) if op["action"] == "remove" else ():
        if name not in ancestors:
            raise ValueError("Directory pruning outside the removed file's ancestors: " + name)
        path = module.safe_path(root, name + "/.recovery-path-check").parent
        if path.is_dir():
            rows.append({"path": name, "mode": stat.S_IMODE(path.stat().st_mode)})
    return rows


def operation_state(module, root, operations):
    rows = []
    for op in operations:
        before, mode = file_state(module, root, op["path"])
        if before != op["before"]:
            raise ValueError("Project changed during planning: " + op["path"])
        after, after_mode = planned_after(op, mode)
        rows.append({"path": op["path"], "action": op["action"], "before": sha(before) if before is not None else None,
                     "after": after, "mode": mode, "after_mode": after_mode})
    return rows


def snapshot(module, root, state, operations, migration=None):
    folder = private_dir(state / ("backup-" + uuid.uuid4().hex))
    records, dirs, removed = [], set(), {}
    for op in operations:
        if op["action"] == "unchanged":
            continue
        before, mode = file_state(module, root, op["path"])
        if before != op["before"]:
            raise ValueError("Project changed before backup: " + op["path"])
        after, after_mode = planned_after(op, mode)
        for row in removed_directories(module, root, op):
            removed[row["path"]] = row
        path = module.safe_path(root, op["path"])
        for parent in path.parents:
            if parent == root:
                break
            if not parent.exists():
                dirs.add(str(parent.relative_to(root)))
        backups = {"backup": None}
        stem = str(len(records))
        if before is not None:
            backups["backup"] = str((folder / (stem + ".bin")).relative_to(state))
            atomic(state / backups["backup"], before)
        if migration is not None and op["after"] is not None:
            # An interrupted staging write can be recognized only against the
            # complete, digest-bound image intended for that file.
            backups["after_backup"] = str((folder / (stem + ".after.bin")).relative_to(state))
            atomic(state / backups["after_backup"], op["after"])
        temporary = str(path.with_name(".flightcheck-" + uuid.uuid4().hex + ".tmp").relative_to(root))
        if module.safe_path(root, temporary).exists():
            raise ValueError("Temporary write path already exists")
        records.append({"path": op["path"], "temporary": temporary, "before": sha(before) if before is not None else None,
                        "before_mode": mode, "after": after, "after_mode": after_mode,
                        "mode_transition": after is not None and "after_mode" in op and op["after_mode"] != (mode if mode is not None else 0o644),
                        **backups})
    value = {"schema": 1, "target": str(root), "status": "prepared", "files": records,
             "created_directories": sorted(dirs, key=lambda n: len(Path(n).parts), reverse=True)}
    if removed:
        # Recreated shallowest first with their original modes on rollback.
        value["removed_directories"] = sorted(removed.values(), key=lambda row: len(Path(row["path"]).parts))
    if migration is not None:
        value["migration"] = migration
    atomic(state / "transaction.json", encoded(value))
    return value


def recovery_backup(state, row, *, after=False):
    name = row.get("after_backup" if after else "backup")
    suffix = r"\.after\.bin" if after else r"\.bin"
    if not isinstance(name, str) or not re.fullmatch(r"backup-[a-f0-9]{32}/[0-9]+" + suffix, name):
        raise ValueError("Unsafe recovery backup path for " + row["path"] + ": " + repr(name))
    path = state / name
    try:
        no_links(path)
        if not path.is_file():
            raise ValueError("expected an existing regular file")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("expected a regular file")
            data = stream.read()
    except (OSError, ValueError) as error:
        raise ValueError("Invalid recovery backup for " + row["path"] + " at " + str(path)
                         + ": " + str(error)) from error
    if sha(data) != row["after" if after else "before"]:
        raise ValueError("Recovery backup hash mismatch for " + row["path"] + " at " + str(path))
    return data


def is_migration_prefix(state, journal, row, original, data, mode):
    if journal.get("migration") is None or mode != 0o600 or not data:
        return False
    # A recovery write can itself be interrupted before it publishes the
    # original file. Only a strict prefix of a known image is disposable.
    if original is not None and len(data) < len(original) and original.startswith(data):
        return True
    if "after_backup" not in row:
        return False
    intended = recovery_backup(state, row, after=True)
    return len(data) < len(intended) and intended.startswith(data)


def restore(module, root, state, value):
    if value.get("target") != str(root) or not isinstance(value.get("files"), list):
        raise ValueError("Recovery journal targets another project")
    # Check EVERY file before restoring anything; later owner edits are never
    # overwritten or partially mixed with a rollback of the other files.
    originals = {}
    temporaries = []
    for row in value["files"]:
        name = row["path"]
        current, mode = file_state(module, root, name)
        identity = sha(current) if current is not None else None
        allowed = {(row["before"], row["before_mode"]), (row["after"], row["after_mode"])}
        if row.get("mode_transition"):
            allowed.add((row["after"], row["before_mode"] if row["before_mode"] is not None else 0o644))
        if (identity, mode) not in allowed:
            raise ValueError("Recovery conflict; preserve owner changes at " + name + ". Original backup retained in " + str(state))
        if row["before"] is not None:
            originals[name] = recovery_backup(state, row)

        temporary = row.get("temporary")
        if temporary is not None:
            path = module.safe_path(root, temporary)
            if (path.parent != module.safe_path(root, name).parent
                    or not re.fullmatch(r"\.flightcheck-[a-f0-9]{32}\.tmp", path.name)):
                raise ValueError("Unsafe journaled temporary path")
            staged = file_state(module, root, temporary)
            data, temporary_mode = staged
            if data is not None:
                complete = (sha(data) in {sha(b""), row["before"], row["after"]}
                            and temporary_mode in {0o600, row["before_mode"], row["after_mode"]})
                if not complete and not is_migration_prefix(state, value, row, originals.get(name), data, temporary_mode):
                    raise ValueError("Recovery incomplete: modified or partial temporary write retained at " + str(path)
                                     + "; inspect it with the original backup and journal at " + str(state))
            temporaries.append((temporary, path, staged))
    # Journals written before removals were supported have no such entry.
    directories = []
    ancestors = {str(parent) for row in value["files"] for parent in Path(row["path"]).parents if str(parent) != "."}
    for row in value.get("removed_directories", []):
        # Snapshot records full stat.S_IMODE, including set-ID and sticky bits.
        if (row.get("path") not in ancestors or type(row.get("mode")) is not int or row["mode"] < 0 or row["mode"] & ~0o7777):
            raise ValueError("Unsafe journaled directory: " + str(row.get("path")))
        path = module.safe_path(root, row["path"] + "/.recovery-path-check").parent
        if path.exists() and not path.is_dir():
            raise ValueError("Recovery conflict; preserve owner changes at " + row["path"] + ". Original backup retained in " + str(state))
        directories.append((path, row["mode"]))
    for name, path, staged in temporaries:
        if file_state(module, root, name) != staged:
            raise ValueError("Recovery conflict; preserve concurrent changes to the temporary at " + str(path))
    for _, path, (data, _) in temporaries:
        if data is not None:
            path.unlink()
            sync_dir(path.parent)
    for path, mode in sorted(directories, key=lambda item: len(item[0].parts)):
        if not path.exists():
            path.mkdir(mode=mode)
            path.chmod(mode)
    for row in reversed(value["files"]):
        current, mode = file_state(module, root, row["path"])
        if (sha(current) if current is not None else None, mode) == (row["before"], row["before_mode"]):
            continue
        path = module.safe_path(root, row["path"])
        if row["before"] is None:
            path.unlink()
            sync_dir(path.parent)
        else:
            # Publish original bytes and permissions together. A crash after
            # replacement is already a complete, recognizable restored state.
            module.write_file(root, row["path"], current, originals[row["path"]],
                              temporary=row.get("temporary"), mode=row["before_mode"])
    for name in value["created_directories"]:
        # Reuse file-safe validation on a nonexistent child before rmdir.
        path = module.safe_path(root, name + "/.recovery-path-check").parent
        try:
            path.rmdir()
            sync_dir(path.parent)
        except FileNotFoundError:
            pass
        except OSError:
            # Unrelated owner files in an otherwise newly created directory stay.
            if not path.is_dir() or not any(path.iterdir()):
                raise
    value["status"] = "rolled_back"
    atomic(state / "transaction.json", encoded(value))


def apply(module, root, operations, verify, state=None, *, migration=None):
    with (locked(root) if state is None else nullcontext(state)) as state:
        if migration is None and pending_migration(state):
            raise ValueError("Interrupted project migration; run flightcheck upgrade recover")
        existing = journal(state)
        if existing and existing["status"] in ("prepared", "rollback_required"):
            raise ValueError("Interrupted installation; run flightcheck recover first. Journal: " + str(state / "transaction.json"))
        if any(op["action"] == "remove" for op in operations) and not getattr(module, "SUPPORTS_REMOVAL", False):
            raise ValueError("The selected installer cannot apply removals; nothing was changed")
        record = snapshot(module, root, state, operations, migration)
        try:
            # The durable transaction owns rollback. The source CLI retains its
            # legacy fallback, but must not restore files before our conflict check.
            extra = {"prune_recorded": True} if migration is not None else {}
            module.apply_plan(root, operations, rollback_on_error=False, **extra,
                              temporary_paths={row["path"]: row["temporary"] for row in record["files"]})
            # Older pinned installers preserve old modes; the journal also records
            # this intermediate state so interruption remains recoverable.
            for row in record["files"]:
                if row.get("mode_transition") and migration is None:
                    module.safe_path(root, row["path"]).chmod(row["after_mode"])
            if migration is not None:
                directories = {root}
                for row in record["files"]:
                    directories.update(parent for parent in (root / row["path"]).parents if root in parent.parents)
                for directory in sorted(directories, key=lambda path: len(path.parts), reverse=True):
                    if directory.is_dir():
                        sync_dir(directory)
            result = verify()
            record["status"] = "committed"
            atomic(state / "transaction.json", encoded(record))
            return result
        except BaseException as error:
            record["status"] = "rollback_required"
            try:
                atomic(state / "transaction.json", encoded(record))
                restore(module, root, state, record)
            except Exception as recovery:
                raise ValueError("Installation failed: " + str(error) + "; recovery required: " + str(recovery)
                                 + ". Journal: " + str(state / "transaction.json")) from error
            raise ValueError("Installation failed and original project restored: " + str(error)
                             + ". Backups: " + str(state)) from error
