"""Process findings must survive review-role, scope and saved-resolution transitions."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from checkout_guard_cases import CheckoutCases, PRODUCT


LIGHT = {"code_review": True, "detailed_evidence": False, "evidence_review": False}
EVIDENCE_ONLY = {"code_review": False, "detailed_evidence": True, "evidence_review": True}
FINDING = {"id": "proof-gap", "kind": "process", "severity": "BLOCKER",
           "reference": "Required native evidence", "impact": "Current assertion needs independent reconciliation"}


class ProcessReviewReconciliationTests(CheckoutCases, unittest.TestCase):
    def setup_review(self, policy, early_required=False):
        self.path = self.worktree(self.area / "selected", "topic")
        self.configure(self.path, review_policy=policy)
        verified = self.adopt(self.path)
        self.evidence = self.area / "review-evidence"
        self.evidence.mkdir(mode=0o700)
        self.task_file = self.evidence / "task.json"
        self.binding = verified["checkout_binding"]
        self.candidate = verified["checkout"]["commit"]
        self.native_command = [sys.executable, "-c", "print('required native witness')"]
        self.fingerprint = [sys.executable, "-c", "print('unchanged fixture input')"]
        self.request_data = {"command": self.native_command, "scope": "Required process proof", "summary": None,
                             "fingerprint_command": self.fingerprint, "artifacts": [], "configuration_dependencies": []}
        task = {"candidate": self.candidate, "saved_candidate": self.candidate,
                "checkout_binding": self.binding, "review_policy": policy,
                "plan": {"complete": True}, "preview": {"applicable": False, "reason": "Fixture"},
                "gates": [{"id": "required", "phase": "cheap", "owner": "controller", "request": self.request_data}],
                "acceptance": [{"id": "fixture", "description": "Required gate passes", "proofs": [
                    {"kind": "check", "gate": "required", "assertion": "Native evidence passes"}]}],
                "early_code_decision": {"candidate": self.candidate, "required": early_required, "reason": "Fixture"},
                "resume_state": {"phase": "awaiting_final_review", "pending_work": False,
                                 "pending_decisions": False, "active_processes": False},
                "diff": "candidate.diff", "delivery": "Fixture only"}
        (self.evidence / "candidate.diff").write_text("Fixture diff")
        self.task_file.write_text(json.dumps(task))
        self.ctl("preflight")
        self.record_required()

    def ctl(self, mode, *args, expected=0):
        result = subprocess.run([sys.executable, "-B", str(PRODUCT / "workflow/scripts/handoff.py"),
            mode, "--task", str(self.task_file), "--evidence-dir", str(self.evidence), *args], cwd=self.path,
            env=self.env, capture_output=True, text=True, timeout=60)
        if expected is not None:
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def record_required(self):
        result = subprocess.run([sys.executable, "-B", str(PRODUCT / "workflow/scripts/capture_check.py"),
            "--evidence-dir", str(self.evidence), "--candidate", self.candidate, "--scope", self.request_data["scope"],
            "--gate", "required", "--owner", "controller", "--fingerprint-command", json.dumps(self.fingerprint),
            "--configuration-dependencies", "[]", "--checkout-binding", json.dumps(self.binding), "--refresh", "--",
            *self.native_command], cwd=self.path, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def prepare(self, mode):
        pending = json.loads(self.ctl(mode, expected=None).stdout)
        proof = pending.get("code_evidence") or pending["incremental_evidence"]
        task = json.loads(self.task_file.read_text())
        task["reviewer_access"] = {"session": "fixture-independent-reviewer", "boundary": {"read_only": True, "write_rejected": True}}
        report = dict(task["reviewer_access"], manifest_sha256=proof["access_manifest_sha256"],
                      files=[{**row, "readable": True} for row in proof["access_manifest"]["files"]])
        (self.evidence / proof["access_report"]).write_text(json.dumps(report))
        self.task_file.write_text(json.dumps(task))
        ready = json.loads(self.ctl(mode).stdout)
        self.assertTrue(ready.get("ready_for_review", ready.get("action") != "blocked"))
        return ready

    def submit(self, mode, filename, verdict, findings=(), resolutions=(), expected=None):
        self.prepare(mode)
        target = "code" if mode == "code-review" else "final"
        admission = json.loads(self.ctl("review-admit", "--target", target).stdout)
        review = {"candidate": admission["candidate"], "role": admission["role"], "phase": admission["phase"],
                  "admission_id": admission["admission_id"], "decision_basis_sha256": admission["decision_basis_sha256"],
                  "verdict": verdict, "coverage": "Independent fixture proof assessment", "challenge": "Fixture proof gap challenged",
                  "criteria": [{"id": "fixture", "sufficient": True, "reason": "Current native gate assessed"}],
                  "case_assessments": [], "findings": list(findings), "test_requests": [],
                  "resolved_process_findings": list(resolutions)}
        source = self.evidence / filename
        source.write_text(json.dumps(review))
        result = self.ctl("requests" if target == "code" else "verdict", "--review", str(source), expected=expected)
        return json.loads(result.stdout), hashlib.sha256(source.read_bytes()).hexdigest()

    def process_entry(self):
        return json.loads((self.evidence / "process-findings.json").read_text())[FINDING["id"]]

    def landing_ready(self):
        command = [sys.executable, "-B", "-c", "import json,sys; from pathlib import Path; "
            "sys.path.insert(0,sys.argv[1]); from handoff import landing_final_code; "
            "print(json.dumps(landing_final_code(Path(sys.argv[2]),Path(sys.argv[3]))))",
            str(PRODUCT / "workflow/scripts"), str(self.task_file), str(self.evidence)]
        result = subprocess.run(command, cwd=self.path, env=self.env, capture_output=True, text=True, timeout=60)
        return result.returncode == 0 and json.loads(result.stdout)["ready_for_approval"]

    def test_process_scope_id_collision_cannot_authorize_final_code(self):
        for transition in ("evidence-to-code", "early-to-final"):
            with self.subTest(transition=transition), self.fixture():
                if transition == "evidence-to-code":
                    self.setup_review(EVIDENCE_ONLY)
                    revise, original_sha = self.submit("review", "evidence-revise.json", "REVISE", [FINDING], expected=1)
                    self.assertEqual(revise["verdict"], "REVISE")
                    previous = self.verify(self.path)
                    revised = self.guard.request_review_policy(self.path, self.registry, "fixture",
                        previous["review_policy_revision"], LIGHT, "Owner selects final CODE")
                    self.assertEqual(revised["policy"], LIGHT)
                else:
                    self.setup_review(LIGHT, early_required=True)
                    _, original_sha = self.submit("code-review", "early-revise.json", "REVISE", [FINDING], expected=0)
                    # A legitimately changed candidate has a new conditional
                    # early decision. Its historical process blocker persists.
                    self.candidate = self.commit(self.path)
                    self.ctl("refresh", "--candidate", self.candidate)
                    task = json.loads(self.task_file.read_text())
                    task["saved_candidate"] = self.candidate
                    task["early_code_decision"] = {"candidate": self.candidate, "required": False,
                                                   "reason": "Current bounded native proof"}
                    self.task_file.write_text(json.dumps(task))
                    self.record_required()
                original = self.process_entry()
                self.assertEqual(original["review_sha256"], original_sha)
                self.assertNotIn("resolved_by", original)
                collision = dict(FINDING, severity="NIT", reference="Ordinary formatting note", impact="Minor readability suggestion")
                verdict, _ = self.submit("final-code-review", "colliding-nit.json", "APPROVE_WITH_NITS", [collision])
                # Observe the actual native landing reobserver even on the
                # vulnerable implementation before asserting either result.
                landing = self.landing_ready()
                self.assertEqual((verdict["ready_for_approval"], landing), (False, False),
                                 "Same-ID NIT cannot exclude another review's unresolved BLOCKER")
                self.assertIn("unresolved process finding:" + FINDING["id"], verdict["blockers"])
                self.assertEqual(self.process_entry(), original)
                resolution = {"id": FINDING["id"], "reason": "Current independent proof resolves the exact earlier statement",
                              "finding_review_sha256": original_sha}
                approved, fresh_sha = self.submit("final-code-review", "resolve-current.json", "APPROVE",
                                                   resolutions=[resolution], expected=0)
                self.assertTrue(approved["ready_for_approval"])
                self.assertTrue(self.landing_ready())
                finding = self.process_entry()
                self.assertEqual(finding["review_sha256"], original_sha)
                self.assertEqual(finding["resolved_by"]["review_sha256"], fresh_sha)
                self.assertEqual(hashlib.sha256((self.evidence / "reviews" / (original_sha + ".json")).read_bytes()).hexdigest(), original_sha)

    def test_legacy_process_resolution_can_be_renewed_against_exact_provenance(self):
        with self.fixture():
            self.setup_review(LIGHT)
            _, original_sha = self.submit("final-code-review", "legacy-original.json", "REVISE", [FINDING], expected=1)
            explicit = {"id": FINDING["id"], "reason": "Independent current proof resolves the original statement",
                        "finding_review_sha256": original_sha}
            _, prior_sha = self.submit("final-code-review", "legacy-prior.json", "APPROVE", resolutions=[explicit], expected=0)
            ledger_path = self.evidence / "process-findings.json"
            ledger = json.loads(ledger_path.read_text())
            original_resolution = ledger[FINDING["id"]]["resolved_by"]
            self.assertEqual(original_resolution["review_sha256"], prior_sha)
            legacy = {"review_sha256": prior_sha, "reason": original_resolution["reason"]}
            # Use actual original native reviews with the preceding saved
            # resolution metadata shape, rather than inventing a review result.
            ledger[FINDING["id"]]["resolved_by"] = legacy
            ledger_path.write_text(json.dumps(ledger))
            self.assertFalse(self.landing_ready(), "Incomplete legacy resolution is not automatic current approval")
            retained = self.evidence / "reviews" / (original_sha + ".json")
            raw = retained.read_bytes()
            for provenance in ("changed", "missing"):
                if provenance == "changed":
                    retained.write_bytes(raw + b" ")
                else:
                    retained.unlink()
                try:
                    blocked = json.loads(self.ctl("final-code-review", "--prepare").stdout)
                    self.assertFalse(blocked["ready_for_review"])
                    self.assertIn("process finding provenance:" + FINDING["id"], blocked["blockers"])
                    self.assertNotEqual(self.ctl("review-admit", "--target", "final", expected=None).returncode, 0)
                finally:
                    retained.write_bytes(raw)
            renewed, current_sha = self.submit("final-code-review", "legacy-renewed.json", "APPROVE", resolutions=[explicit])
            self.assertTrue(renewed["ready_for_approval"], "Fresh exact assessment must renew incomplete legacy resolution")
            self.assertTrue(self.landing_ready())
            current = self.process_entry()
            self.assertEqual(current["review_sha256"], original_sha)
            self.assertEqual(current["resolved_by"]["review_sha256"], current_sha)
            self.assertEqual(current["resolution_history"], [legacy])
            self.assertEqual(hashlib.sha256(retained.read_bytes()).hexdigest(), original_sha)
            self.assertTrue((self.evidence / "reviews" / (prior_sha + ".json")).is_file())
