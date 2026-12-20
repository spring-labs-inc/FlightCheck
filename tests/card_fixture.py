"""Truthful complete initialization for disposable active-flight fixtures."""

import contextlib
import json
import subprocess
import sys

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


def verify_runtime_fixture(root):
    """Stop and verify only runtime generations registered for this fixture."""
    import importlib.util
    import os
    from pathlib import Path

    root = Path(root).resolve()
    product = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1]))
    spec = importlib.util.spec_from_file_location("fixture_runtime_resources", product / "status-card/runtime_resources.py")
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    external = os.environ.get(runtime.LEDGER)
    results = []
    if external:
        runtime.verify_external_ledger(external)
        results.extend(runtime.reconcile_scope(external, scope=os.environ[runtime.SCOPE], stop=True, owner_root=root))
    # A nested compatibility fixture may intentionally clear the inherited
    # qualification environment. Its own private registration still applies.
    local_results = []
    observed_ledgers = {}

    def local_ledgers():
        current = {}
        for ledger in root.rglob("runtime-resources"):
            if external and ledger == Path(external):
                continue
            if ledger.is_symlink() or not ledger.is_dir() or ledger != ledger.resolve():
                raise AssertionError(f"Runtime teardown could not be verified; retained {root}: invalid local ledger {ledger}")
            identity = runtime.owner_identity(ledger)
            if ledger in observed_ledgers and observed_ledgers[ledger] != identity:
                raise AssertionError(f"Runtime teardown could not be verified; retained {root}: replaced local ledger {ledger}")
            current[ledger] = identity
        if observed_ledgers.keys() - current.keys():
            raise AssertionError(f"Runtime teardown could not be verified; retained {root}: local ledger disappeared")
        observed_ledgers.update(current)
        return sorted(current)

    settled = False
    for _ in range(3):
        ledgers = local_ledgers()
        if not ledgers:
            settled = True
            break
        local_results = [row for ledger in ledgers
                         for row in runtime.reconcile_scope(ledger, scope=ledger.parent, stop=True)]
        # Other fixture-owned producer ledgers can be stopped later in the
        # first pass. Recheck the complete local inventory before removing it.
        final_ledgers = local_ledgers()
        final = [row for ledger in final_ledgers
                 for row in runtime.reconcile_scope(ledger, scope=ledger.parent, stop=True)]
        local_results = final
        settled = local_ledgers() == final_ledgers
        if settled and all(row["state"] == "absent" for row in final):
            break
    if not settled:
        raise AssertionError(f"Runtime teardown could not be verified; retained {root}: local inventory did not settle")
    if external:
        results = runtime.reconcile_scope(external, scope=os.environ[runtime.SCOPE], stop=True, owner_root=root)
    results.extend(local_results)
    if external:
        runtime.verify_external_ledger(external)
    unresolved = [row for row in results if row["state"] not in ("stopped", "absent")]
    if unresolved:
        raise AssertionError(f"Runtime teardown could not be verified; retained {root}: {unresolved}")
    return results


def cleanup_runtime_fixture(root):
    """Preserve the scratch area if verified teardown cannot complete."""
    import shutil
    verify_runtime_fixture(root)
    shutil.rmtree(root)


@contextlib.contextmanager
def owned_fixture_directory(prefix):
    import tempfile
    root = tempfile.mkdtemp(prefix=prefix)
    try:
        yield root
    finally:
        cleanup_runtime_fixture(root)
