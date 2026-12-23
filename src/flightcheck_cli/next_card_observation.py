"""Disposable, process-local change hints for inexpensive card observations.

These metadata hints never qualify workflow operations or authorize publication.
A bounded full observation is still required even when every hint is unchanged.
"""
from pathlib import Path
import os
import stat

from . import next_controller as controller
from . import next_qualification as qualification
from . import next_review as review


MAX_WATCH_PATHS = 2048
MAX_DIRECTORY_ENTRIES = 16384
VERIFY_INTERVAL = 3.0
PAUSED_VERIFY_INTERVAL = 30.0
CACHE_LIMIT = 64


class WatchUnavailable(ValueError):
    """The observation is too large or uncertain for the inexpensive path."""


def stamp(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    value = (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    if stat.S_ISLNK(info.st_mode):
        try:
            target = os.stat(path)
        except FileNotFoundError:
            return value, None
        return value, (target.st_dev, target.st_ino, target.st_mode, target.st_size, target.st_mtime_ns, target.st_ctime_ns)
    return value


class Watch:
    def __init__(self):
        self.paths = {}
        self.environment = {}
        self.trees = set()

    def add(self, path):
        path = Path(path)
        if path not in self.paths:
            if len(self.paths) >= MAX_WATCH_PATHS:
                raise WatchUnavailable("Observation change hints exceed the local limit")
            self.paths[path] = stamp(path)

    def tree(self, path):
        path = Path(path)
        if path in self.trees:
            return
        self.trees.add(path)
        self.add(path)
        resolved = path.resolve(strict=True)
        self.add(resolved)
        if resolved.is_dir():
            # Do not follow links inside a declared tree; the authoritative binding
            # rejects them. Bound traversal as well as retained metadata.
            with os.scandir(resolved) as entries:
                for entry in entries:
                    item = Path(entry.path)
                    self.add(item)
                    if entry.is_dir(follow_symlinks=False):
                        self.tree(item)

    def env(self, names):
        for name in names:
            self.environment[name] = os.environ.get(name)

    def matches(self):
        try:
            return all(os.environ.get(name) == value for name, value in self.environment.items()) and all(
                stamp(path) == value for path, value in self.paths.items())
        except OSError:
            return False


def watch_worktree_directories(watch, root):
    """Watch directory membership, including in pre-existing empty directories."""
    pending = [root]
    scanned = 0
    while pending:
        directory = pending.pop()
        watch.add(directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                if directory == root and entry.name == ".git":
                    continue  # Git administration is observed separately.
                scanned += 1
                if scanned > MAX_DIRECTORY_ENTRIES:
                    raise WatchUnavailable("Worktree discovery exceeds the local limit")
                if entry.name == ".git":
                    # An embedded repository or submodule has its own checkout
                    # semantics; do not claim a complete metadata inventory.
                    raise WatchUnavailable("Nested Git checkout requires full observation")
                path = Path(entry.path)
                if entry.name == ".gitignore":
                    watch.add(path)
                if entry.is_dir(follow_symlinks=False):
                    watch.add(path)
                    pending.append(path)


def watch_git_configuration(watch, root):
    """Use Git's effective configuration origins and watch configured ignore paths."""
    records = controller.git(root, "config", "--includes", "--null", "--show-origin", "--list").split("\0")
    if records[-1] or len(records) % 2 != 1:
        raise WatchUnavailable("Uncertain Git configuration inventory")
    for origin, setting in zip(records[:-1:2], records[1:-1:2]):
        if not origin.startswith("file:"):
            raise WatchUnavailable("Git configuration origin is not a local file")
        path = root / origin.removeprefix("file:")
        watch.add(path)
        name, _, value = setting.partition("\n")
        include = name == "include.path" or (name.startswith("includeif.") and name.endswith(".path"))
        if include or name == "core.excludesfile":
            if not value or value.startswith("%("):
                raise WatchUnavailable("Git configuration path requires full observation")
            try:
                configured = Path(value).expanduser()
            except RuntimeError:
                raise WatchUnavailable("Git configuration path cannot be resolved") from None
            watch.add((path.parent if include else root) / configured)


def watch_checkout(watch, source, state, *, worktree):
    root = source.root
    identity = state["checkout"]
    admin = Path(identity["git_dir"])
    common = Path(identity["common_dir"])
    watch.env(("PATH", "HOME", "XDG_CONFIG_HOME"))
    for path in (source.path, root, root / ".git", admin, common, admin / "HEAD", admin / "index",
                 admin / "commondir", admin / "config.worktree", common / "config", common / "packed-refs",
                 common / "refs", common / "refs" / "heads", common / "refs" / "heads" / identity["branch"]):
        watch.add(path)
    watch.add(Path.home() / ".gitconfig")
    user_git = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "git"
    watch.add(user_git / "config")
    watch.add(user_git / "ignore")
    watch.add(common / "info" / "exclude")
    watch.add(admin / "info" / "exclude")
    watch_git_configuration(watch, root)
    if not worktree:
        return
    # Git supplies tracked content paths on a miss. Directory membership requires
    # a separate bounded inventory so empty directories cannot hide new files.
    watch_worktree_directories(watch, root)
    for name in controller.git(root, "ls-files", "-z").split("\0"):
        if not name:
            continue
        path = root / name
        if root not in path.parents:
            raise WatchUnavailable("Uncertain worktree inventory")
        watch.add(path)
        for parent in path.parents:
            watch.add(parent)
            if parent == root:
                break


def watch_qualification(watch, source, state):
    candidate = state["candidate"]
    if candidate is None:
        passes = {}
    else:
        passes = {item["check_id"]: item for item in state["attempts"] if item["candidate"] == candidate}
    for check in qualification.required_checks(state["contract"]):
        attempt = passes.get(check["id"])
        if not attempt or attempt["outcome"] != "PASSED":
            continue
        if "qualification" not in state["contract"]:
            watch.add(source.directory / attempt["log"])
            continue
        proof = check["proof"]
        watch.env(proof["environment"])
        for declared in proof["inputs"]:
            if declared != ".":
                watch.tree(source.root / declared)
        executable = Path(attempt["binding"]["executable"])
        watch.tree(executable)
        if "/" not in check["command"][0]:
            for entry in os.environ.get("PATH", os.defpath).split(os.pathsep):
                directory = source.root / entry
                watch.add(directory)
                if directory / check["command"][0] == executable:
                    break
        for declared in proof["runtime_inputs"]:
            watch.tree(declared)
        for path in qualification.artifact_paths(source.directory, attempt.get("source_attempt", attempt["id"])).values():
            watch.add(path)
    decisions = []
    if state.get("ui_decision"):
        decisions.append(state["ui_decision"].get("provenance"))
    for item in state["reviews"]:
        if candidate is not None and item["candidate"] == candidate:
            decisions.extend((item.get("provenance"), item.get("owner_provenance")))
    for proof in decisions:
        if proof:
            watch.add(review.artifact_path(source.directory, proof["admission_id"], "response"))
            if proof.get("evidence_digest"):
                watch.add(review.artifact_path(source.directory, proof["admission_id"], "evidence"))
