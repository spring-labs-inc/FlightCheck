"""Native Phase 3 qualification fixtures; all checkouts and process leases are disposable."""
import copy
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_next_controller
from flightcheck_cli import next_controller as nextc, next_qualification as qualification
from flightcheck_cli.next_card import CardStore


ROOT = Path(__file__).resolve().parents[1]
NATIVE_CHECK = '''import json, os, signal, sys, time
from pathlib import Path
name, runtime = sys.argv[1:3]
print("Native unit " + name, flush=True)
if name == "slow":
    time.sleep(3)
if name == "interrupt":
    os.kill(os.getpid(), signal.SIGTERM)
if name == "runner-interrupt":
    parent = os.getppid()
    assert parent > 1 and os.getpgid(parent) == parent and os.getppid() == parent
    os.kill(parent, signal.SIGTERM)  # Only this fixture's direct session-leading native runner.
    time.sleep(2)
    print("Synthetic child finished after runner loss", flush=True)
value = Path("product.txt").read_text()
assert "fail" not in value
assert Path("dep.txt").read_text().strip()
assert Path(runtime).read_text().strip()
results = [{"test": name, "assertion": "product-and-dependency", "outcome": "PASSED"}]
if name == "overlap":
    results = []
    for test in range(146):
        assert value.strip() and Path(runtime).read_text().strip()
        results.append({"test": f"synthetic-test-{test}", "assertion": "parent", "outcome": "PASSED"})
        for subtest in range(3 + (test < 54)):
            assert len(value) + test + subtest >= 1
            results.append({"test": f"synthetic-test-{test}", "assertion": f"subtest-{subtest}", "outcome": "PASSED"})
elif name != "incomplete":
    results.append({"test": name, "assertion": "runtime-readable", "outcome": "PASSED"})
Path(os.environ["FLIGHTCHECK_NEXT_COVERAGE"]).write_text(json.dumps({"schema": 1, "results": results}))
'''


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_next_controller.ControllerTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.controller = self.fixture.controller
        self.registry = self.fixture.registry
        self.runtime = self.fixture.area / "runtime.txt"
        self.runtime.write_text("runtime-v1\n")
        (self.root / "dep.txt").write_text("dependency-v1\n")
        (self.root / "unrelated.txt").write_text("unrelated\n")
        (self.root / "native_check.py").write_text(NATIVE_CHECK)
        self.fixture.git("add", "dep.txt", "unrelated.txt", "native_check.py")
        self.fixture.git("commit", "-qm", "Synthetic native unit contract")

    def unit(self, identity, stage="CHEAP_TESTS", name="unit", **proof):
        return {"id": identity, "stage": stage, "command": [sys.executable, "-B", "native_check.py", name, str(self.runtime)],
                "proof": {"identities": [{"test": name, "assertion": "product-and-dependency"}, {"test": name, "assertion": "runtime-readable"}],
                          "report": "json", "inputs": ["product.txt", "dep.txt", "native_check.py"],
                          "runtime_inputs": [str(self.runtime)], "environment": [], "isolation": "checkout-readonly",
                          "arrangement": "Synthetic source native command", "reuse": True,
                          "reuse_reason": "Synthetic fixture has explicit source and runtime dependencies", **proof}}

    def contract(self, checks, *, impact="bounded", affected=None, mandatory=None, policy="essential", risk=False):
        contract = dict(self.fixture.contract, checks=checks, policy=policy, material_risk=risk,
                        qualification={"impact": impact, "reason": "Synthetic scope declaration", "affected": affected or [checks[0]["id"]],
                                       "mandatory": mandatory or []})
        if not any(check["stage"] == "CHEAP_TESTS" for check in checks):
            contract["cheap_skip_reason"] = "No separate cheap check in this fixture"
        if not any(check["stage"] == "AUTHORITATIVE_GATES" for check in checks):
            contract["authoritative_skip_reason"] = "Captured native unit is the entire synthetic required inventory"
        return contract

    def start(self, raw):
        self.fixture.contract = raw
        return self.fixture.start_work()

    def check(self, identity, rerun=False):
        args = self.fixture.request()
        args.id, args.rerun = identity, rerun
        return self.controller.check(args)

    def commit(self, name, value):
        (self.root / name).write_text(value)
        self.fixture.git("add", name)
        self.fixture.git("commit", "-qm", "Synthetic change " + name)

    def renew(self):
        invalidated = self.controller.status()
        self.assertEqual(invalidated["stage"], "IMPLEMENT")
        self.assertIsNone(invalidated["result"])
        self.fixture.progress("implemented")
        return self.fixture.advance()

    def last(self):
        return self.controller.load()["attempts"][-1]

    def approved_card(self, check):
        initial = self.start(self.contract([check], policy="standard"))
        self.check(check["id"])
        self.fixture.advance()
        self.fixture.review()
        self.assertEqual(self.fixture.advance()["result"], "APPROVE")
        identity = initial["flight_id"]
        self.now = 1000.0
        store = CardStore(self.registry, clock=lambda: self.now, monotonic=lambda: self.now)
        store.publish(self.controller, identity, b"q" * 32)
        return store, identity

    def test_passive_card_uses_recorded_environment_on_cold_cached_and_full_reads(self):
        path = os.environ["PATH"]
        duplicated = path + os.pathsep + path.split(os.pathsep)[-1]
        check = self.unit("affected", environment=["NEXT_TEST_FLAG"])
        with patch.dict(os.environ, {"NEXT_TEST_FLAG": "producer"}):
            store, identity = self.approved_card(check)
            original = store.path(identity).read_bytes(), self.controller.path.read_bytes()
            with patch.dict(os.environ, {"PATH": duplicated, "NEXT_TEST_FLAG": "reader"}), \
                 patch.object(qualification, "execution_environment", side_effect=AssertionError("reader execution")):
                for step, mode in ((0, "full"), (1, "metadata"), (3, "full")):
                    self.now += step
                    view = store.view(identity)
                    self.assertEqual(view["source_observation"], mode)
                    self.assertEqual(view["current"]["result"], "APPROVE")
                    self.assertEqual(view["producer_expires_at"], 1030)
                with patch.dict(os.environ, {"PATH": str(self.fixture.area / "no-tools")}):
                    self.assertEqual(store.view(identity)["state"], "degraded")
                self.now = 1030
                paused = store.view(identity)
                self.assertEqual(paused["state"], "paused")
                self.assertIsNone(paused["current"])
                self.assertEqual(paused["last_coherent"]["result"], "APPROVE")
            self.assertEqual(original, (store.path(identity).read_bytes(), self.controller.path.read_bytes()))
            # Each execution-environment change alone still prevents a new pass
            # from being admitted or reused in that context.
            state = self.controller.load()
            observed = self.controller.verify(state)
            current_check = state["contract"]["checks"][0]
            for changed_env in ({"NEXT_TEST_FLAG": "reader"}, {"PATH": duplicated}):
                with self.subTest(changed=list(changed_env)), patch.dict(os.environ, changed_env):
                    self.assertEqual(CardStore(self.registry, clock=lambda: 1001).view(identity)["state"], "current")
                    self.assertIsNotNone(self.controller.candidate_problem(state, observed))
                    changed = qualification.binding(current_check, self.controller.root)
                    self.assertIsNone(qualification.reuse_decision(state, self.registry, current_check, changed)[0])
            with patch.dict(os.environ, {"PATH": duplicated}):
                self.assertEqual(self.controller.status()["stage"], "IMPLEMENT")
                self.fixture.progress("implemented")
                self.fixture.advance()
                self.check("affected")
                self.assertEqual(self.last()["execution"], "native")
                self.assertIn("environment changed", self.last()["decision"])

    def test_bare_command_observes_only_the_receipted_executable(self):
        producer, reader = self.fixture.area / "producer", self.fixture.area / "reader"
        for directory in (producer, reader):
            directory.mkdir()
            tool = directory / "fixture-tool"
            tool.write_text("#!/bin/sh\nexec " + shlex.quote(sys.executable) + ' "$@"\n')
            tool.chmod(0o700)
        check = self.unit("affected")
        check["command"][0] = "fixture-tool"
        original = os.environ["PATH"]
        with patch.dict(os.environ, {"PATH": os.pathsep.join((str(producer), str(reader), original))}):
            store, identity = self.approved_card(check)
            self.assertEqual(self.last()["binding"]["executable"], str(producer / "fixture-tool"))
        with patch.dict(os.environ, {"PATH": os.pathsep.join((str(reader), str(producer), original))}):
            with patch.object(qualification.shutil, "which", side_effect=AssertionError("reader lookup")):
                self.assertEqual(store.view(identity)["current"]["result"], "APPROVE")
                (reader / "fixture-tool").unlink()
                self.assertEqual(store.view(identity)["source_observation"], "metadata")
            state = self.controller.load()
            self.assertIsNotNone(self.controller.candidate_problem(state, self.controller.verify(state)))
            original_bytes = (producer / "fixture-tool").read_bytes()
            (producer / "fixture-tool").write_bytes(original_bytes + b"# changed\n")
            self.assertEqual(store.view(identity)["state"], "updating")
            (producer / "fixture-tool").write_bytes(original_bytes)
            self.assertEqual(store.view(identity)["state"], "current")
            (producer / "fixture-tool").unlink()
            self.assertIsNone(store.view(identity)["current"])

    def test_recorded_pass_requires_intact_evidence_runtime_and_exact_checkout(self):
        store, identity = self.approved_card(self.unit("affected"))
        attempt = self.last()
        artifacts = qualification.artifact_paths(self.registry, attempt["id"])
        with patch.dict(os.environ, {"PATH": os.environ["PATH"] + os.pathsep + "/usr/bin"}):
            self.assertEqual(store.view(identity)["state"], "current")
            for path in [*artifacts.values(), self.runtime]:
                with self.subTest(path=path.name):
                    saved = path.read_bytes()
                    path.unlink()
                    self.assertIsNone(store.view(identity)["current"])
                    path.write_bytes(b"{}")
                    self.assertIsNone(store.view(identity)["current"])
                    path.write_bytes(saved)
                    self.assertEqual(store.view(identity)["state"], "current")
            with patch.object(qualification.platform, "machine", return_value="other-architecture"):
                self.now += 3
                self.assertEqual(store.view(identity)["state"], "updating")
            self.now += 3
            self.assertEqual(store.view(identity)["state"], "current")
            runtime_bytes = self.runtime.read_bytes()
            self.runtime.write_text("modified runtime\n")
            self.assertEqual(store.view(identity)["state"], "updating")
            self.runtime.write_bytes(runtime_bytes)
            self.assertEqual(store.view(identity)["state"], "current")
            (self.root / "product.txt").write_text("uncommitted change\n")
            self.assertIsNone(store.view(identity)["current"])
            self.commit("product.txt", "changed HEAD\n")
            self.assertTrue(self.controller.verify(self.controller.load())["clean"])
            self.assertIsNone(store.view(identity)["current"])
            self.assertEqual(store.view(identity)["last_coherent"]["result"], "APPROVE")

    def test_passive_native_source_rejects_superseding_attempts_and_altered_bindings(self):
        store, identity = self.approved_card(self.unit("affected"))
        state = self.controller.load()
        original = state["attempts"][0]
        problem = self.controller.observation_problem
        observed = self.controller.verify(state)
        for outcome in ("FAILED", "INTERRUPTED", "UNAVAILABLE"):
            with self.subTest(outcome=outcome):
                other = {**original, "id": "other-attempt", "outcome": outcome, "candidate": None}
                altered = {**state, "attempts": [original, other]}
                self.assertIn("supersedes", problem(altered, observed))
        for field, invalid in (("environment", "a" * 64), ("key", "b" * 64),
                               ("executable", "relative-tool"), ("executable", "/usr/bin/false")):
            with self.subTest(field=field):
                changed = copy.deepcopy(state)
                changed["attempts"][0]["binding"][field] = invalid
                self.assertIsNotNone(problem(changed, observed))
        self.assertEqual(store.view(identity)["state"], "current")

    def test_overlapping_affected_and_comprehensive_requirements(self):
        # Model the approved plan's #250 overlap (146 parent identities and 492 subtests)
        # using synthetic actual assertions rather than private or legacy qualification logs.
        coverage = [{"test": f"synthetic-test-{index}", "assertion": assertion} for index in range(146)
                    for assertion in ["parent", *[f"subtest-{sub}" for sub in range(3 + (index < 54))]]]
        self.assertEqual(len(coverage), 146 + 492)
        cheap = self.unit("affected", name="overlap", identities=coverage)
        alias = self.unit("same-authoritative", "AUTHORITATIVE_GATES", name="overlap", identities=coverage)
        remaining = self.unit("full-other", "AUTHORITATIVE_GATES", name="other")
        initial = self.start(self.contract([cheap, alias, remaining], impact="broad", mandatory=["same-authoritative"], policy="standard", risk=True))
        self.assertEqual(initial["qualification_plan"]["inventory"], ["affected", "same-authoritative", "full-other"])
        first = self.check("affected")
        self.assertEqual(first["checks"][0]["outcome"], "PASSED")
        original = self.last()
        self.assertEqual(self.fixture.advance()["stage"], "EARLY_CODE")
        with self.assertRaisesRegex(nextc.Blocked, "out of order"):
            self.check("same-authoritative")
        self.fixture.review(); self.fixture.advance()
        reused = self.check("same-authoritative")
        self.assertEqual(self.last()["execution"], "reused")
        self.assertEqual(self.last()["source_attempt"], original["id"])
        self.assertEqual(reused["qualification_plan"]["reused_obligations"], 1)
        self.assertFalse(reused["qualification_plan"]["comprehensive_complete"])
        with self.assertRaisesRegex(nextc.Blocked, "full-other"):
            self.fixture.advance()
        finished = self.check("full-other")
        self.assertTrue(finished["qualification_plan"]["comprehensive_complete"])
        self.assertEqual(finished["qualification_plan"]["native_attempts"], 2)
        self.assertEqual(finished["qualification_plan"]["required_identities"], 146 + 492 + 2)
        self.assertEqual(finished["qualification_plan"]["covered_identities"], 146 + 492 + 2)
        self.assertGreater(finished["qualification_plan"]["observed_equivalent_native_seconds"], 0)
        self.assertEqual(len(list(self.registry.glob("check-*.log"))), 2)
        self.fixture.advance(); self.fixture.review(); completed = self.fixture.advance()
        self.assertEqual(completed["result"], "APPROVE")
        self.assertEqual(completed["flight_id"], initial["flight_id"])
        # Reused obligations must still lead to precise, intact native evidence.
        reader = CardStore(self.registry)
        identity = completed["flight_id"]
        reader.publish(self.controller, identity, b"s" * 32)
        with patch.dict(os.environ, {"PATH": os.environ["PATH"] + os.pathsep + "/usr/bin"}):
            self.assertEqual(reader.view(identity)["current"]["result"], "APPROVE")
            qualification.artifact_paths(self.registry, original["id"])["receipt"].unlink()
            self.assertIsNone(reader.view(identity)["current"])

    def test_bounded_required_subset_never_claims_comprehensive(self):
        cheap = self.unit("affected")
        mandatory = self.unit("mandatory", "AUTHORITATIVE_GATES", name="mandatory")
        extra = self.unit("whole-inventory-only", "AUTHORITATIVE_GATES", name="other")
        self.start(self.contract([cheap, mandatory, extra], mandatory=["mandatory"]))
        self.check("affected"); self.fixture.advance()
        with self.assertRaisesRegex(nextc.Blocked, "unselected"):
            self.check("whole-inventory-only")
        passed = self.check("mandatory")
        self.assertTrue(passed["qualification_plan"]["required_complete"])
        self.assertFalse(passed["qualification_plan"]["comprehensive_complete"])
        self.fixture.advance(); result = self.fixture.advance()
        self.assertEqual(result["result"], "CHECKS_PASSED")
        self.assertFalse(result["qualification_plan"]["comprehensive_complete"])

    def test_repair_reuses_only_unchanged_declared_inputs_and_runtime(self):
        raw = self.contract([self.unit("affected", environment=["NEXT_TEST_FLAG"])])
        with patch.dict(os.environ, {"NEXT_TEST_FLAG": "one"}):
            self.start(raw); self.check("affected"); first = self.last()
            self.fixture.advance(); self.fixture.advance()
            self.commit("unrelated.txt", "unrelated change\n")
            self.renew(); self.check("affected")
            self.assertEqual(self.last()["execution"], "reused")
            self.assertEqual(self.last()["source_attempt"], first["id"])
            self.assertNotEqual(self.last()["candidate"], first["candidate"])
            self.commit("dep.txt", "dependency-v2\n")
            self.renew(); self.check("affected")
            self.assertEqual(self.last()["execution"], "native")
            self.assertIn("inputs changed", self.last()["decision"])
            self.runtime.write_text("runtime-v2\n")
            self.renew(); self.check("affected")
            self.assertIn("runtime changed", self.last()["decision"])
        with patch.dict(os.environ, {"NEXT_TEST_FLAG": "two"}):
            self.renew(); self.check("affected")
            self.assertIn("environment changed", self.last()["decision"])
            self.check("affected", rerun=True)
            self.assertEqual(self.last()["decision"], "Explicit native rerun requested")

    def test_damage_revokes_current_approval_and_forces_native_rerun(self):
        self.start(self.contract([self.unit("affected")], policy="standard"))
        self.check("affected"); self.fixture.advance(); self.fixture.review(); result = self.fixture.advance()
        self.assertEqual(result["result"], "APPROVE")
        store = CardStore(self.registry)
        store.publish(self.controller, result["flight_id"], b"p" * 32)
        first = self.last()
        paths = qualification.artifact_paths(self.registry, first["id"])
        paths["log"].unlink()
        self.assertIsNone(store.view(result["flight_id"])["current"])
        self.renew(); self.check("affected")
        self.assertEqual(self.last()["execution"], "native")
        self.assertIn("damaged", self.last()["decision"])
        for artifact in ("report", "receipt"):
            paths = qualification.artifact_paths(self.registry, self.last()["id"])
            paths[artifact].write_text("{}\n")
            self.renew(); self.check("affected")
            self.assertEqual(self.last()["execution"], "native")
            self.assertIn("damaged", self.last()["decision"])

    def test_distinct_arrangement_and_ordered_checks_are_separate(self):
        first = self.unit("affected")
        distinct = self.unit("packaging", "AUTHORITATIVE_GATES", arrangement="Separate packaging arrangement")
        ordered = self.unit("ordered", "AUTHORITATIVE_GATES", reuse=False, requires=["packaging"], arrangement="Ordered execution")
        self.start(self.contract([first, distinct, ordered], impact="release"))
        self.check("affected"); self.fixture.advance()
        with self.assertRaisesRegex(nextc.Blocked, "prerequisite check packaging"):
            self.check("ordered")
        self.check("packaging")
        self.assertEqual(self.last()["execution"], "native")
        done = self.check("ordered")
        self.assertEqual(self.last()["execution"], "native")
        self.assertIn("Separate native execution", self.last()["decision"])
        self.assertEqual(done["qualification_plan"]["native_attempts"], 3)
        self.assertTrue(done["qualification_plan"]["comprehensive_complete"])

    def test_incomplete_native_coverage_cannot_pass_despite_exit_zero(self):
        self.start(self.contract([self.unit("affected", name="incomplete")]))
        state = self.check("affected")
        self.assertEqual(self.last()["exit_code"], 0)
        self.assertEqual(state["checks"][0]["outcome"], "FAILED")
        self.assertIn("exact declared assertions", self.last()["native_reason"])
        self.assertTrue(qualification.artifact_paths(self.registry, self.last()["id"])["report"].exists())
        with self.assertRaisesRegex(nextc.Blocked, "FAILED"):
            self.fixture.advance()

    def test_more_recent_failure_blocks_prior_equivalent_pass(self):
        self.start(self.contract([self.unit("affected")]))
        self.check("affected"); old = self.last()
        self.commit("product.txt", "fail\n")
        self.renew(); failed = self.check("affected")
        self.assertEqual(failed["checks"][0]["outcome"], "FAILED")
        self.commit("product.txt", "initial\n")
        self.renew(); self.check("affected")
        self.assertEqual(self.last()["binding"], old["binding"])
        self.assertIn("more recent overlapping failure", self.last()["decision"])
        self.assertEqual(self.last()["execution"], "native")

    def test_later_failure_of_same_test_reopens_affected_pass(self):
        cheap = self.unit("affected")
        other_assertion = self.unit("other-assertion", "AUTHORITATIVE_GATES",
                                    identities=[{"test": "unit", "assertion": "unobserved-required-assertion"}])
        self.start(self.contract([cheap, other_assertion], impact="uncertain"))
        self.check("affected"); self.fixture.advance()
        result = self.check("other-assertion")
        self.assertEqual(self.last()["outcome"], "FAILED")
        self.assertEqual(result["stage"], "IMPLEMENT")
        self.assertIsNone(result["candidate"])
        self.fixture.progress("implemented"); self.fixture.advance(); self.check("affected")
        self.assertEqual(self.last()["execution"], "native")
        self.assertIn("more recent overlapping failure", self.last()["decision"])

    def test_unresolved_review_prevents_historical_reuse(self):
        self.start(self.contract([self.unit("affected")], policy="standard"))
        self.check("affected"); self.fixture.advance(); self.fixture.review(verdict="REVISE")
        self.fixture.progress("repair"); self.fixture.progress("implemented"); self.fixture.advance()
        self.check("affected")
        self.assertIn("Unresolved independent review", self.last()["decision"])
        self.assertEqual(self.last()["execution"], "native")

    def test_native_child_interruption_retains_attempt(self):
        self.start(self.contract([self.unit("affected", name="interrupt")]))
        response = self.check("affected")
        self.assertEqual(response["checks"][0]["outcome"], "INTERRUPTED")
        self.assertEqual(self.last()["exit_code"], -signal.SIGTERM)
        self.assertTrue(qualification.artifact_paths(self.registry, self.last()["id"])["receipt"].is_file())
        with self.assertRaisesRegex(nextc.Blocked, "INTERRUPTED"):
            self.fixture.advance()

    def test_interrupted_controller_recovers_native_receipt_without_duplicate(self):
        self.start(self.contract([self.unit("affected", name="slow")]))
        request = self.fixture.request()
        command = [sys.executable, "-B", "-m", "flightcheck_cli.next_controller", "--checkout", str(self.root), "--state-dir", str(self.registry),
                   "check", "--id", "affected", "--expected-revision", str(request.expected_revision), "--request-id", request.request_id]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 6
            while True:
                attempts = self.controller.load()["attempts"]
                if attempts:
                    path = qualification.artifact_paths(self.registry, attempts[0]["id"])["log"]
                    if path.exists() and b"Native unit slow" in path.read_bytes():
                        break
                self.assertLess(time.monotonic(), deadline, "Native fixture did not start")
                time.sleep(0.05)
            process.terminate(); process.wait(timeout=3)
            active = self.controller.status(resume=True)
            self.assertEqual(active["checks"][0]["outcome"], "RUNNING")
            with self.assertRaisesRegex(nextc.Blocked, "already running"):
                self.check("affected")
            deadline = time.monotonic() + 7
            while True:
                resumed = self.controller.status(resume=True)
                if resumed["checks"][0]["outcome"] != "RUNNING":
                    break
                self.assertLess(time.monotonic(), deadline, "Admitted native check did not finish")
                time.sleep(0.1)
            self.assertEqual(resumed["checks"][0]["outcome"], "PASSED")
            self.assertEqual(len(self.controller.load()["attempts"]), 1)
            self.assertTrue(self.last()["receipt_digest"])
            self.assertEqual(self.fixture.advance()["stage"], "FINAL_VERDICT")
        finally:
            if process.poll() is None:
                process.terminate(); process.wait(timeout=3)

    def test_changed_dependency_during_execution_cannot_qualify(self):
        self.start(self.contract([self.unit("affected", name="slow")]))
        request = self.fixture.request(); request.id = "affected"
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.controller.check, request)
            deadline = time.monotonic() + 6
            while True:
                attempts = self.controller.load()["attempts"]
                if attempts:
                    path = qualification.artifact_paths(self.registry, attempts[0]["id"])["log"]
                    if path.exists() and b"Native unit slow" in path.read_bytes(): break
                self.assertLess(time.monotonic(), deadline, "Native fixture did not reach the assertion")
                time.sleep(0.05)
            self.runtime.write_text("runtime changed during execution\n")
            state = future.result(timeout=8)
        self.assertEqual(self.last()["exit_code"], 0)
        self.assertEqual(state["checks"][0]["outcome"], "FAILED")
        self.assertIn("changed during native execution", self.last()["native_reason"])

    def test_lost_runner_does_not_release_a_live_child_lease(self):
        self.start(self.contract([self.unit("affected", name="runner-interrupt")]))
        state = self.check("affected")
        self.assertEqual(state["checks"][0]["outcome"], "RUNNING")
        with self.assertRaisesRegex(nextc.Blocked, "already running"):
            self.check("affected")
        deadline = time.monotonic() + 6
        while True:
            state = self.controller.status(resume=True)
            if state["checks"][0]["outcome"] != "RUNNING": break
            self.assertLess(time.monotonic(), deadline, "Synthetic child did not release its inherited lease")
            time.sleep(0.1)
        self.assertEqual(state["checks"][0]["outcome"], "INTERRUPTED")
        paths = qualification.artifact_paths(self.registry, self.last()["id"])
        self.assertIn("Synthetic child finished", paths["log"].read_text())
        self.assertTrue(paths["report"].exists())
        self.assertFalse(paths["receipt"].exists())
        self.assertEqual(len(self.controller.load()["attempts"]), 1)

    def test_invalid_plan_and_opaque_dependencies(self):
        valid = self.contract([self.unit("affected")]); invalid = copy.deepcopy(valid)
        invalid["qualification"]["affected"] = ["not-declared"]
        with self.assertRaisesRegex(ValueError, "outside the required inventory"):
            self.controller.start(invalid)
        invalid = copy.deepcopy(valid); invalid["checks"][0]["proof"]["report"] = "exit"
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.controller.start(invalid)
        invalid = copy.deepcopy(valid); invalid["checks"][0]["proof"]["inputs"] = ["../other"]
        with self.assertRaisesRegex(ValueError, "canonical relative"):
            self.controller.start(invalid)
        invalid = copy.deepcopy(valid); invalid["checks"][0]["proof"]["isolation"] = "command-managed"
        with self.assertRaisesRegex(ValueError, "separate native executions"):
            self.controller.start(invalid)
        plan = self.contract([self.unit("full", "AUTHORITATIVE_GATES", name="full"), self.unit("affected", "AUTHORITATIVE_GATES"),
                              self.unit("cheap", "CHEAP_TESTS", name="cheap")], impact="transitive", affected=["affected"], mandatory=["cheap"])
        self.assertEqual(nextc.contract_from(plan)["qualification"]["selected"], ["affected", "cheap", "full"])
        valid["checks"][0]["proof"].update(reuse=False, reuse_reason="External dependencies uncertain")
        self.start(valid); self.check("affected")
        self.assertEqual(self.last()["execution"], "native")
        self.check("affected")
        self.assertIn("Separate native execution", self.last()["decision"])


if __name__ == "__main__":
    unittest.main()
