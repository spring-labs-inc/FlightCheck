"""Focused POSIX synthetic fixtures for the independent Phase 1 controller."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flightcheck_cli import next_controller as nextc


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="flightcheck-next-test-")
        self.addCleanup(self.scratch.cleanup)
        self.area = Path(self.scratch.name)
        self.root = self.area / "work"
        self.root.mkdir()
        self.git("init", "-q", "-b", "next-fixture")
        self.git("config", "user.name", "Synthetic")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.hooksPath", os.devnull)
        self.git("remote", "add", "origin", "https://example.invalid/fixture.git")
        (self.root / "product.txt").write_text("initial\n")
        self.git("add", "product.txt")
        self.git("commit", "-qm", "initial")
        self.registry = self.area / "registry"
        self.controller = nextc.Controller(self.root, self.registry)
        self.contract = {"title": "Synthetic", "scope": "Exercise local transitions", "acceptance": ["Required checks pass"],
                         "owner_reference": "Synthetic fixture owner", "checkout_branch": "next-fixture", "material_risk": False,
                         "risk_reason": "Bounded fixture", "ui": {"applicable": False, "reason": "CLI only"},
                         "checks": [{"id": "cheap", "stage": "CHEAP_TESTS", "command": [sys.executable, "-c", "print('cheap')"]},
                                    {"id": "gate", "stage": "AUTHORITATIVE_GATES", "command": [sys.executable, "-c", "print('gate')"]}]}
        self.counter = 0

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], stderr=subprocess.STDOUT, text=True).strip()

    def request(self, revision=None, request_id=None):
        self.counter += 1
        if revision is None:
            revision = self.controller.status()["revision"]
        return SimpleNamespace(flight=None, expected_revision=revision, request_id=request_id or str(self.counter))

    def progress(self, kind, surface=None):
        return self.controller.mutate(self.request(), "progress", {"kind": kind, "surface": surface, "reference": "synthetic reference"})

    def advance(self):
        return self.controller.mutate(self.request(), "next", {})

    def check(self, check_id):
        args = self.request()
        args.id = check_id
        return self.controller.check(args)

    def review(self, role="CODE", verdict="APPROVE"):
        return self.controller.mutate(self.request(), "review", {"role": role, "verdict": verdict, "reference": "synthetic independent response"})

    def start_work(self):
        started = self.controller.start(self.contract)
        self.progress("plan")
        self.advance()
        self.progress("implemented")
        self.advance()
        return started

    def to_final(self):
        self.start_work()
        self.check("cheap")
        self.advance()
        self.check("gate")
        return self.advance()

    def test_standard_workflow_and_stale_approval(self):
        started = self.start_work()
        self.assertEqual(started["policy"], "standard")
        self.assertTrue(self.controller.start(self.contract)["replayed"])
        self.assertEqual(self.controller.status()["next_action"], {"command": "check", "id": "cheap"})
        with self.assertRaisesRegex(nextc.Blocked, "required check cheap"):
            self.advance()
        with self.assertRaisesRegex(nextc.Blocked, "out of order"):
            self.check("gate")
        self.check("cheap")
        self.assertEqual(self.advance()["stage"], "AUTHORITATIVE_GATES")
        self.check("gate")
        self.assertEqual(self.advance()["stage"], "FINAL_VERDICT")
        with self.assertRaisesRegex(nextc.Blocked, "CODE final"):
            self.advance()
        self.review()
        final = self.advance()
        self.assertEqual((final["stage"], final["result"]), ("PR_MERGE", "APPROVE"))
        with self.assertRaisesRegex(nextc.Blocked, "Delivery"):
            self.advance()
        (self.root / "product.txt").write_text("changed\n")
        current = self.controller.status()
        self.assertEqual(current["flight_id"], started["flight_id"])
        self.assertEqual(current["stage"], "IMPLEMENT")
        self.assertIsNone(current["result"])
        self.assertIsNone(current["final_judgment"])
        self.assertEqual((current["historical_attempts"], current["historical_reviews"]), (2, 1))
        self.git("add", "product.txt")
        self.git("commit", "-qm", "repair")
        self.progress("implemented")
        renewed = self.advance()
        self.assertGreater(renewed["work_revision"], final["work_revision"])
        self.assertNotEqual(renewed["candidate"], final["candidate"])
        self.assertTrue(all(check["outcome"] == "PENDING" for check in renewed["checks"]))

    def test_ui_approval_and_surface_change(self):
        self.contract["ui"] = {"applicable": True, "surface": "screen-v1"}
        self.controller.start(self.contract)
        with self.assertRaisesRegex(nextc.Blocked, "Plan"):
            self.advance()
        self.progress("plan")
        self.assertEqual(self.advance()["stage"], "UI_APPROVAL")
        with self.assertRaisesRegex(nextc.Blocked, "prototype"):
            self.progress("ui-approve", "screen-v1")
        with self.assertRaisesRegex(nextc.Blocked, "IMPLEMENT"):
            self.progress("implemented")
        self.progress("prototype", "screen-v1")
        with self.assertRaisesRegex(nextc.Blocked, "current UI surface"):
            self.progress("ui-approve", "wrong")
        self.progress("ui-approve", "screen-v1")
        self.advance()
        self.progress("surface-change", "screen-v2")
        self.assertIsNone(self.controller.status()["ui_decision"])
        with self.assertRaisesRegex(nextc.Blocked, "UI approval"):
            self.advance()
        self.progress("prototype", "screen-v2")
        self.progress("ui-waive", "screen-v2")
        self.assertEqual(self.advance()["stage"], "IMPLEMENT")

    def test_material_risk_early_code_and_repair(self):
        self.contract.update(material_risk=True, risk_reason="Shared interface")
        self.start_work()
        self.check("cheap")
        self.assertEqual(self.advance()["stage"], "EARLY_CODE")
        with self.assertRaisesRegex(nextc.Blocked, "CODE early"):
            self.advance()
        self.review(verdict="REVISE")
        with self.assertRaisesRegex(nextc.Blocked, "Repair"):
            self.review()
        self.progress("repair")
        self.assertEqual(self.controller.status()["stage"], "IMPLEMENT")
        self.progress("implemented")
        self.advance()
        self.check("cheap")
        self.advance()
        self.review(verdict="APPROVE_WITH_OBSERVATIONS")
        with self.assertRaisesRegex(nextc.Blocked, "owner acceptance"):
            self.advance()
        self.progress("accept-observations")
        self.assertEqual(self.advance()["stage"], "AUTHORITATIVE_GATES")

    def test_essential_check_only(self):
        self.contract.update(policy="essential", material_risk=True)
        self.assertEqual(self.to_final()["stage"], "FINAL_VERDICT")
        with self.assertRaisesRegex(nextc.Blocked, "Wrong reviewer role"):
            self.review()
        final = self.advance()
        self.assertEqual(final["result"], "CHECKS_PASSED")
        self.assertIsNone(final["final_judgment"])

    def test_high_assurance_evidence(self):
        self.contract.update(policy="high-assurance", evidence_review=True, detailed_evidence=False)
        with self.assertRaisesRegex(nextc.Blocked, "requires detailed"):
            self.controller.start(self.contract)
        self.contract["detailed_evidence"] = True
        self.assertEqual(self.to_final()["stage"], "EVIDENCE_REVIEW")
        with self.assertRaisesRegex(nextc.Blocked, "Wrong reviewer role"):
            self.review()
        self.review("EVIDENCE")
        self.assertEqual(self.advance()["stage"], "FINAL_VERDICT")
        self.assertEqual(self.advance()["result"], "APPROVE")

    def test_policy_combinations(self):
        for policy in nextc.POLICIES:
            for code in (False, True):
                for collection in (False, True):
                    for evidence in (False, True):
                        raw = dict(self.contract, policy=policy, independent_code=code,
                                   detailed_evidence=collection, evidence_review=evidence)
                        allowed = (policy == "essential" or code) and (policy == "high-assurance" or not (collection or evidence)) and (not evidence or collection)
                        with self.subTest(policy=policy, code=code, collection=collection, evidence=evidence):
                            if allowed:
                                normalized = nextc.contract_from(raw)
                                self.assertEqual(normalized["evidence_review"], evidence)
                            else:
                                with self.assertRaises(nextc.Blocked):
                                    nextc.contract_from(raw)

    def test_collection_only_still_requires_final_code(self):
        self.contract.update(policy="high-assurance", detailed_evidence=True)
        self.assertEqual(self.to_final()["stage"], "FINAL_VERDICT")
        with self.assertRaisesRegex(nextc.Blocked, "CODE final"):
            self.advance()
        self.review()
        self.assertEqual(self.advance()["result"], "APPROVE")

    def test_concurrent_updates_and_exact_replay(self):
        state = self.controller.start(self.contract)
        request = self.request(state["revision"], "same")
        payload = {"kind": "plan", "reference": "plan", "surface": None}
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: self.controller.mutate(request, "progress", payload), range(2)))
        self.assertEqual(sorted(result["replayed"] for result in results), [False, True])
        self.assertEqual(results[0]["revision"], results[1]["revision"])
        with self.assertRaisesRegex(nextc.Blocked, "different input"):
            self.controller.mutate(request, "progress", dict(payload, reference="changed"))
        with self.assertRaisesRegex(nextc.Blocked, "Stale state revision"):
            self.controller.mutate(self.request(state["revision"], "other"), "next", {})
        revision = self.controller.status()["revision"]
        requests = [self.request(revision), self.request(revision)]
        def competing(request):
            try:
                return self.controller.mutate(request, "next", {})["stage"]
            except nextc.Blocked as error:
                return str(error)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(competing, requests))
        self.assertEqual(results.count("IMPLEMENT"), 1)
        self.assertTrue(any("Stale state revision" in result for result in results))

    def test_atomic_interruption_and_resume(self):
        start = self.controller.start(self.contract)
        previous = self.controller.path.read_bytes()
        with patch.object(nextc.os, "replace", side_effect=OSError("simulated interrupted replace")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.progress("plan")
        self.assertEqual(self.controller.path.read_bytes(), previous)
        abandoned = self.registry / (self.controller.path.name + ".tmp-abandoned")
        abandoned.write_text("{partial")
        resumed = self.controller.status(resume=True)
        self.assertEqual(resumed["revision"], start["revision"])
        self.assertFalse(abandoned.exists())
        self.progress("plan")
        self.assertEqual(self.advance()["stage"], "IMPLEMENT")

    def test_unacknowledged_commit_and_native_check_exact_retry(self):
        self.controller.start(self.contract)
        args = self.request()
        payload = {"kind": "plan", "reference": "plan", "surface": None}
        sync = nextc.os.fsync
        calls = []
        def after_replace(fd):
            calls.append(fd)
            if len(calls) == 2:
                raise OSError("simulated interruption after replace")
            sync(fd)
        with patch.object(nextc.os, "fsync", side_effect=after_replace):
            with self.assertRaisesRegex(OSError, "after replace"):
                self.controller.mutate(args, "progress", payload)
        result = self.controller.mutate(args, "progress", payload)
        self.assertTrue(result["replayed"])
        self.advance()
        self.progress("implemented")
        self.advance()
        args = self.request()
        args.id = "cheap"
        passed = self.controller.check(args)
        self.assertEqual(passed["checks"][0]["outcome"], "PASSED")
        replayed = self.controller.check(args)
        self.assertTrue(replayed["replayed"])
        self.assertEqual(replayed["revision"], passed["revision"])
        self.assertEqual(len(self.controller.load()["attempts"]), 1)

    def test_live_check_does_not_hold_state_lock(self):
        self.start_work()
        args = self.request()
        args.id = "cheap"
        native = nextc.subprocess.run
        started, finish = threading.Event(), threading.Event()
        def pause(command, *a, **kw):
            if command[0] == sys.executable:
                started.set()
                self.assertTrue(finish.wait(10))
            return native(command, *a, **kw)
        with patch.object(nextc.subprocess, "run", side_effect=pause), ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.controller.check, args)
            try:
                self.assertTrue(started.wait(10))
                state = self.controller.status(resume=True)
                self.assertEqual(state["checks"][0]["outcome"], "RUNNING")
                with self.assertRaisesRegex(nextc.Blocked, "running or interrupted"):
                    self.advance()
                with self.assertRaisesRegex(nextc.Blocked, "already running"):
                    self.controller.check(args)
            finally:
                finish.set()
            self.assertEqual(future.result()["checks"][0]["outcome"], "PASSED")

    def test_native_failure_and_interrupted_attempts(self):
        self.contract["checks"][0]["command"] = [sys.executable, "-c", "print('original failure'); raise SystemExit(4)"]
        self.start_work()
        failed = self.check("cheap")
        self.assertEqual(failed["checks"][0]["outcome"], "FAILED")
        record = self.controller.load()
        attempt = record["attempts"][-1]
        self.assertEqual(attempt["exit_code"], 4)
        self.assertIn("original failure", (self.registry / attempt["log"]).read_text())
        with self.assertRaisesRegex(nextc.Blocked, "FAILED"):
            self.advance()
        args = self.request()
        args.id = "cheap"
        native = nextc.subprocess.run
        def interrupt(command, *a, **kw):
            if command[0] == sys.executable:
                raise KeyboardInterrupt
            return native(command, *a, **kw)
        with patch.object(nextc.subprocess, "run", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.controller.check(args)
        self.assertEqual(self.controller.status()["checks"][0]["outcome"], "RUNNING")
        with nextc.locked(self.controller.run_lock):
            self.assertEqual(self.controller.status(resume=True)["checks"][0]["outcome"], "RUNNING")
        resumed = self.controller.status(resume=True)
        self.assertEqual(resumed["checks"][0]["outcome"], "INTERRUPTED")
        self.assertTrue(self.controller.check(args)["replayed"])
        with self.assertRaisesRegex(nextc.Blocked, "INTERRUPTED"):
            self.advance()
        self.assertEqual(len(self.controller.load()["attempts"]), 2)

    def test_wrong_checkout_and_branch(self):
        state = self.controller.start(self.contract)
        with self.assertRaisesRegex(nextc.Blocked, "Wrong flight"):
            self.controller.status("another-flight")
        self.git("switch", "-qc", "wrong-branch")
        with self.assertRaisesRegex(nextc.Blocked, "Checkout identity changed"):
            self.controller.status()
        self.git("switch", "-q", "next-fixture")
        self.assertEqual(self.controller.status()["flight_id"], state["flight_id"])
        self.git("remote", "set-url", "origin", "https://example.invalid/other.git")
        with self.assertRaisesRegex(nextc.Blocked, "Checkout identity changed"):
            self.controller.status()

    def test_combined_git_observation_in_linked_checkout(self):
        linked = self.area / "linked checkout"
        self.git("worktree", "add", "-q", "-b", "linked-topic", str(linked))
        flight = nextc.Controller(linked, self.registry)
        state = flight.start({**self.contract, "checkout_branch": "linked-topic"})
        captured = flight.load()["checkout"]
        self.assertEqual(captured["root"], str(linked.resolve()))
        self.assertEqual(captured["common_dir"], str((self.root / ".git").resolve()))
        self.assertNotEqual(captured["git_dir"], captured["common_dir"])
        self.assertEqual(flight.status()["flight_id"], state["flight_id"])
        (linked / "untracked\nfile.txt").write_text("dirty\n")
        self.assertFalse(flight.status()["checkout"]["clean"])
        subprocess.run(["git", "-C", str(linked), "switch", "-qc", "wrong-linked-branch"], check=True)
        with self.assertRaisesRegex(nextc.Blocked, "Checkout identity changed"):
            flight.status()

    def test_missing_check_log_invalidates_candidate(self):
        self.to_final()
        self.review()
        self.advance()
        attempt = self.controller.load()["attempts"][0]
        (self.registry / attempt["log"]).unlink()
        state = self.controller.status()
        self.assertIsNone(state["result"])
        self.assertEqual(state["stage"], "IMPLEMENT")

    def test_cli_machine_readable_and_resume(self):
        contract = self.area / "contract.json"
        contract.write_text(json.dumps(self.contract))
        base = [sys.executable, "-B", "-m", "flightcheck_cli.next_controller", "--checkout", str(self.root), "--state-dir", str(self.registry)]
        result = subprocess.run(base + ["start", "--contract", str(contract)], capture_output=True, text=True, check=True)
        started = json.loads(result.stdout)
        resumed = json.loads(subprocess.check_output(base + ["resume"], text=True))
        self.assertEqual(started["flight_id"], resumed["flight_id"])
        blocked = subprocess.run(base + ["next", "--request-id", "skip", "--expected-revision", str(resumed["revision"])], capture_output=True, text=True)
        self.assertEqual(blocked.returncode, 1)
        self.assertFalse(json.loads(blocked.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
