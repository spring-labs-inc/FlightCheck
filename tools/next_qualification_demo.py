"""Bounded native CLI demonstration of consolidated Phase 3 qualification."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import uuid


SOURCE = Path(__file__).resolve().parents[1] / "src"
CHECK = '''import json, os, sys
from pathlib import Path
unit = sys.argv[1]
assert Path('product.txt').read_text().strip()
assert Path('dependency.txt').read_text().strip()
Path(os.environ['FLIGHTCHECK_NEXT_COVERAGE']).write_text(json.dumps({'schema': 1, 'results': [
    {'test': unit, 'assertion': 'product-readable', 'outcome': 'PASSED'},
    {'test': unit, 'assertion': 'dependency-readable', 'outcome': 'PASSED'}]}))
'''


def demonstrate():
    with tempfile.TemporaryDirectory(prefix="flightcheck-next-qualification-demo-") as temporary:
        area = Path(temporary)
        checkout = area / "checkout"
        checkout.mkdir()
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env["PYTHONPATH"] = str(SOURCE)

        def git(*args):
            subprocess.run(["git", "-C", str(checkout), *args], env=env, check=True, capture_output=True)

        git("init", "-q", "-b", "synthetic-topic", "--template=")
        git("config", "user.name", "Synthetic owner")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "core.hooksPath", os.devnull)
        git("remote", "add", "origin", "https://example.invalid/qualification.git")
        for name, value in {"unit.py": CHECK, "product.txt": "fixture\n", "dependency.txt": "v1\n"}.items():
            (checkout / name).write_text(value)
        git("add", "unit.py", "product.txt", "dependency.txt")
        git("commit", "-qm", "Synthetic candidate")

        def unit(identity, stage, name):
            return {"id": identity, "stage": stage, "command": [sys.executable, "-B", "unit.py", name],
                    "proof": {"identities": [{"test": name, "assertion": assertion} for assertion in ("product-readable", "dependency-readable")],
                              "report": "json", "inputs": ["product.txt", "dependency.txt", "unit.py"], "runtime_inputs": [],
                              "environment": [], "arrangement": "Synthetic read-only source unit", "isolation": "checkout-readonly",
                              "reuse": True, "reuse_reason": "Declared fixture files and native interpreter in this bounded synthetic example"}}

        contract = {"title": "Synthetic overlapping qualification", "scope": "Demonstrate exact native unit overlap and dependency renewal",
                    "acceptance": ["All captured native identities are covered"], "owner_reference": "Synthetic fixture authorization",
                    "checkout_branch": "synthetic-topic", "policy": "essential", "material_risk": False, "risk_reason": "Synthetic scope",
                    "ui": {"applicable": False, "reason": "Local CLI"},
                    "checks": [unit("affected", "CHEAP_TESTS", "unit"), unit("same-required", "AUTHORITATIVE_GATES", "unit"),
                               unit("remaining", "AUTHORITATIVE_GATES", "other")],
                    "qualification": {"impact": "broad", "reason": "Exercise the full synthetic inventory", "affected": ["affected"],
                                      "mandatory": ["same-required"]}}
        contract_file = area / "contract.json"
        contract_file.write_text(json.dumps(contract))
        command = [sys.executable, "-B", "-m", "flightcheck_cli.next_controller", "--checkout", str(checkout),
                   "--state-dir", str(area / "registry")]
        timings = []

        def invoke(*args):
            start = time.perf_counter()
            result = subprocess.run(command + list(args), env=env, capture_output=True, text=True, check=True)
            if args[0] == "status":
                timings.append((time.perf_counter() - start) * 1000)
            return json.loads(result.stdout)

        state = invoke("start", "--contract", str(contract_file))
        identity = state["flight_id"]

        def act(operation, *args):
            nonlocal state
            state = invoke(operation, "--expected-revision", str(state["revision"]), "--request-id", str(uuid.uuid4()), *args)
            return state

        def qualify():
            act("progress", "--kind", "implemented", "--reference", "Synthetic candidate ready")
            act("next")
            act("check", "--id", "affected")
            act("next")
            act("check", "--id", "same-required")
            act("check", "--id", "remaining")
            act("next")
            return act("next")

        act("progress", "--kind", "plan", "--reference", "Synthetic inventory and impact accepted")
        act("next")
        first = qualify()
        for _ in range(10):
            state = invoke("status")
        (checkout / "dependency.txt").write_text("v2\n")
        git("add", "dependency.txt"); git("commit", "-qm", "Changed declared dependency")
        state = invoke("status")
        assert state["result"] is None and state["flight_id"] == identity
        second = qualify()
        assert first["result"] == second["result"] == "CHECKS_PASSED"
        assert first["qualification_plan"]["comprehensive_complete"] and second["qualification_plan"]["comprehensive_complete"]
        assert first["qualification_plan"]["native_attempts"] == 2 and second["qualification_plan"]["native_attempts"] == 4
        return {"stable_flight_id": True, "initial": first["qualification_plan"], "changed_dependency": second["qualification_plan"],
                "result": second["result"], "status_samples": len(timings), "status_median_ms": round(statistics.median(timings), 2),
                "status_max_ms": round(max(timings), 2)}


if __name__ == "__main__":
    print(json.dumps(demonstrate(), indent=2))
