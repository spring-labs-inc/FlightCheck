"""Truthful complete initialization for disposable active-flight fixtures."""

import contextlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

STAGES = ("Plan", "Implement", "Cheap Tests", "Interactive UI Approval",
          "Independent Code Review", "Authoritative Gates", "Skeptical Evidence Review",
          "Final Verdict", "PR & Merge")


def complete(candidate, stage="Plan"):
    return {"stages": {name: "current" if name == stage else "pending" for name in STAGES},
            "check_plan": ["Fixture check"],
            "checks": [{"name": "Fixture check", "candidate": candidate, "state": "pending",
                        "counts": {}, "observed_at": "2026-01-01T00:00:00Z"}],
            "links_unavailable": {"issue": "Disposable fixture has no issue.", "pr": "No PR exists."}}


def initialized_details(checkout, path, args, stage="Plan", card_path="status-card"):
    code = ("import sys;from pathlib import Path;sys.path.insert(0," + repr(card_path)
            + ");import maintainer;print(maintainer.candidate(Path('.')))")
    candidate = subprocess.check_output([sys.executable, "-B", "-c", code], cwd=checkout, text=True).strip()
    details = complete(candidate, stage)
    args = list(args)
    if "--details" in args:
        index = args.index("--details")
        from pathlib import Path
        update = json.loads(Path(args[index + 1]).read_text())
        if "stages" in update:
            update["stages"] = {name: update["stages"].get(name, "pending") for name in STAGES}
        details.update(update)
        del args[index:index + 2]
    for row in details.get("links", []):
        details["links_unavailable"].pop(row["kind"], None)
    path.write_text(json.dumps(details))
    return ["--details", str(path), *args]


_fixture_owners = {}


def _fixture_identity(root):
    metadata = root.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid():
        raise AssertionError(f"Fixture scope must be an owned real directory; retained {root}")
    return {"device": metadata.st_dev, "inode": metadata.st_ino}


def _verify_fixture_identity(root, expected):
    try:
        if _fixture_identity(root) == expected and root.resolve(strict=True) == root:
            return
    except (OSError, AssertionError) as error:
        raise AssertionError(f"Original fixture scope changed; retained {root}") from error
    raise AssertionError(f"Original fixture scope changed; retained {root}")


def _create_fixture_directory(prefix=None):
    created = Path(tempfile.mkdtemp(prefix=prefix))
    identity = _fixture_identity(created)
    root = created.resolve(strict=True)
    _verify_fixture_identity(root, identity)
    _fixture_owners[root] = identity
    return root, identity


def create_runtime_fixture(testcase, prefix=None):
    """Bind ownership before a disposable unittest fixture is used."""
    root, identity = _create_fixture_directory(prefix)
    testcase.addCleanup(cleanup_runtime_fixture, root, expected_identity=identity)
    return root


def _selected_fixture(root, expected_identity=None):
    selected = Path(os.path.abspath(root))
    bound = expected_identity is not None
    if bound:
        _verify_fixture_identity(selected, expected_identity)
    # Verify any creation-bound enclosing scope before observing either its
    # whole tree or a child state directory through an earlier stop callback.
    for ancestor in (selected, *selected.parents):
        if ancestor in _fixture_owners:
            _verify_fixture_identity(ancestor, _fixture_owners[ancestor])
            bound = True
    if selected.is_symlink():
        raise AssertionError(f"Fixture scope is a symlink; retained {selected}")
    resolved = selected.resolve()
    if bound and resolved != selected:
        raise AssertionError(f"Original fixture scope changed; retained {selected}")
    return resolved


def verify_runtime_fixture(root, *, dispose=False, expected_identity=None):
    """Stop and verify only runtime generations registered for this fixture."""
    import importlib.util
    root = _selected_fixture(root, expected_identity)
    product = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1]))
    spec = importlib.util.spec_from_file_location("fixture_runtime_resources", product / "status-card/runtime_resources.py")
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    original_identity = None
    if dispose:
        observed_identity = runtime.owner_identity(root)
        original_identity = expected_identity or _fixture_owners.get(root) or observed_identity
        _verify_fixture_identity(root, original_identity)
        if observed_identity != original_identity:
            raise AssertionError(f"Original fixture scope changed; retained {root}")
    external = os.environ.get(runtime.LEDGER)
    results = []
    if external:
        runtime.verify_external_ledger(external)
        results.extend(runtime.reconcile_scope(external, scope=os.environ[runtime.SCOPE], stop=True, owner_root=root))
    # A nested compatibility fixture may clear the inherited registration
    # environment. Use the same local settlement as the outer controller.
    local = runtime.reconcile_local_scope(root, stop=True)
    if not local["clean"]:
        raise AssertionError(f"Runtime teardown could not be verified; retained {root}: {local}")
    local_results = [row for ledger in local["ledgers"] for row in ledger["resources"]]
    if external:
        results = runtime.reconcile_scope(external, scope=os.environ[runtime.SCOPE], stop=True, owner_root=root)
    unresolved = [row for row in (*results, *local_results) if row["state"] not in ("stopped", "absent")]
    if unresolved:
        raise AssertionError(f"Runtime teardown could not be verified; retained {root}: {unresolved}")
    # A clean preliminary settlement alone cannot authorize removal. Close
    # selected registration admission and reobserve both ledgers while holding
    # the exact filesystem scope handle through disposal.
    boundary = (runtime.runtime_admission(root, dispose=True, expected_identity=original_identity)
                if dispose else contextlib.nullcontext())
    with boundary:
        if external or dispose:
            final_local = runtime.reconcile_local_scope(root)
            if (not final_local["clean"] or runtime.local_scope_generation_proof(local)
                    != runtime.local_scope_generation_proof(final_local)):
                raise AssertionError(f"Local runtime generation inventory changed before fixture disposal; retained {root}: {final_local}")
        if external:
            runtime.verify_external_ledger(external, observed=results, owner_root=root)
        if dispose:
            import shutil
            _verify_fixture_identity(root, original_identity)
            if runtime.owner_identity(root) != original_identity:
                raise AssertionError(f"Original fixture scope changed before disposal; retained {root}")
            shutil.rmtree(root)
            if _fixture_owners.get(root) == original_identity:
                del _fixture_owners[root]
    return results + local_results


def cleanup_runtime_fixture(root, *, expected_identity=None):
    """Dispose a bound fixture or an explicitly selected current real scope.

    Delayed callers use the creation helper or pass its captured identity;
    direct private witnesses may select their current disposable scope.
    """
    verify_runtime_fixture(root, dispose=True, expected_identity=expected_identity)


@contextlib.contextmanager
def owned_fixture_directory(prefix):
    root, identity = _create_fixture_directory(prefix)
    try:
        yield str(root)
    finally:
        cleanup_runtime_fixture(root, expected_identity=identity)
