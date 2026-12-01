"""Process-local immutable Git seeds; mutable test repositories are always copies.

This is fixture implementation, not an assertion overlay or a production cache.
The caller supplies the complete producer inputs. No ports, Registry, installed
state, worktree administration, or live provider observation enters a seed.
"""
import atexit
import hashlib
import json
from pathlib import Path
import shutil
import stat
import tempfile


_AREA = None
_SEEDS = {}


def manifest(root):
    root = Path(root)
    result = {}
    for path in [root, *sorted(root.rglob("*"))]:
        if path.is_symlink():
            raise ValueError("Fixture seed cannot contain external or mutable links")
        if path.is_dir():
            result[str(path.relative_to(root))] = {"kind": "directory", "mode": stat.S_IMODE(path.stat().st_mode)}
        elif path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(65536), b""):
                    digest.update(block)
            result[str(path.relative_to(root))] = {"kind": "file", "sha256": digest.hexdigest(),
                                                   "mode": stat.S_IMODE(path.stat().st_mode)}
    return result


def copy_repo(path, producer, inputs):
    global _AREA
    key = hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if _AREA is None:
        _AREA = tempfile.TemporaryDirectory(prefix="flightcheck-immutable-fixture-")
        atexit.register(_AREA.cleanup)
    if key not in _SEEDS:
        seed = Path(_AREA.name) / key
        producer(seed)
        # A linked worktree or alternates file would retain another case's
        # administrative ownership even if its working files were copied.
        if (not (seed / ".git").is_dir() or (seed / ".git/worktrees").exists()
                or (seed / ".git/objects/info/alternates").exists()
                or (seed / ".flightcheck").exists()):
            raise ValueError("Seed must be an independent, unconfigured Git repository")
        _SEEDS[key] = seed, manifest(seed)
    seed, expected = _SEEDS[key]
    if manifest(seed) != expected:
        raise ValueError("Immutable fixture seed changed; do not conceal contamination")
    shutil.copytree(seed, path)
    if manifest(seed) != expected:
        raise ValueError("Fixture seed changed while copying")
    return Path(path)
