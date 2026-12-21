"""Statement-scoped owner disposition through an actual registered flight."""

import hashlib
import json
import subprocess
import sys
import unittest

from checkout_guard_cases import CheckoutCases, PRODUCT
from test_review_policy_revisions import LIGHT


class ProcessOwnerDispositionTests(CheckoutCases, unittest.TestCase):
    def test_owner_disposition_does_not_cover_restatement_after_review_disabled(self):
        with self.fixture():
            path = self.worktree(self.area / "owner-disposition", "owner-disposition")
            self.configure(path, review_policy=LIGHT)
            verified = self.adopt(path)
            evidence = self.area / "process-evidence"
            evidence.mkdir(mode=0o700)
            candidate = verified["checkout"]["commit"]
            task_file = evidence / "task.json"
            native = [sys.executable, "-c", "print('required native proof')"]
            fingerprint = [sys.executable, "-c", "print('unchanged native inputs')"]
            request = {"command": native, "scope": "Required review proof", "summary": None,
                       "fingerprint_command": fingerprint, "artifacts": []}
            task = {"candidate": candidate, "saved_candidate": candidate,
                    "checkout_binding": verified["checkout_binding"], "review_policy": LIGHT,
                    "plan": {"complete": True}, "preview": {"applicable": False, "reason": "Fixture"},
                    "gates": [{"id": "required", "phase": "cheap", "owner": "controller", "request": request}],
                    "acceptance": [{"id": "fixture", "description": "Required gate passes", "proofs": [
                        {"kind": "check", "gate": "required", "assertion": "Native proof passes"}]}],
                    "early_code_decision": {"candidate": candidate, "required": False, "reason": "Fixture"},
                    "resume_state": {"phase": "awaiting_final_review", "pending_work": False,
                                     "pending_decisions": False, "active_processes": False},
                    "diff": "candidate.diff", "delivery": "Local fixture only"}
            (evidence / "candidate.diff").write_text("Candidate under independent review")

            def ctl(mode, *args, expected=0):
                task_file.write_text(json.dumps(task))
                result = subprocess.run([sys.executable, "-B", str(PRODUCT / "workflow/scripts/handoff.py"),
                    mode, "--task", str(task_file), "--evidence-dir", str(evidence), *args],
                    cwd=path, env=self.env, capture_output=True, text=True, timeout=60)
                if expected is not None:
                    self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                return result.returncode, json.loads(result.stdout)

            def admit():
                packet = ctl("final-code-review", "--prepare")[1]["code_evidence"]
                task["reviewer_access"] = {"session": "fixture-independent-reviewer",
                    "boundary": {"read_only": True, "write_rejected": True}}
                report = dict(task["reviewer_access"], manifest_sha256=packet["access_manifest_sha256"],
                    files=[{**row, "readable": True} for row in packet["access_manifest"]["files"]])
                (evidence / packet["access_report"]).write_text(json.dumps(report))
                return ctl("review-admit", "--target", "final")[1]

            def revise(admission, finding, filename):
                response = {"candidate": candidate, "role": "CODE", "phase": "final", "verdict": "REVISE",
                    "admission_id": admission["admission_id"],
                    "decision_basis_sha256": admission["decision_basis_sha256"],
                    "criteria": [{"id": "fixture", "sufficient": True, "reason": "Native gate passed"}],
                    "case_assessments": [], "coverage": "Required native proof",
                    "challenge": "Process obligation requires owner action",
                    "findings": [finding], "test_requests": []}
                reply = evidence / filename
                reply.write_text(json.dumps(response))
                self.assertEqual(ctl("verdict", "--review", str(reply), expected=1)[1]["verdict"], "REVISE")
                return hashlib.sha256(reply.read_bytes()).hexdigest()

            finding_id = "process-owner-blocker"
            first_spec = {"id": finding_id, "kind": "process", "severity": "BLOCKER",
                          "reference": "Original acceptance witness", "impact": "Original missing process evidence"}
            second_spec = {**first_spec, "reference": "Different required witness",
                           "impact": "Later materially different independent evidence objection"}
            ledger_path = evidence / "process-findings.json"
            proof = self.module("proof")

            def owner_disposition(statement, filename):
                decision = evidence / filename
                decision.write_text(json.dumps({"candidate": candidate, "finding": finding_id,
                    "authority": "owner", "accepted": True, "source": "Exact fixture owner decision",
                    "reason": "Owner expressly accepts the specified independent statement",
                    "statement_sha256": proof.content_hash(proof.process_statement(statement))}))
                task["process_dispositions"] = {finding_id: filename}
                return decision

            ctl("preflight")
            recorded = subprocess.run([sys.executable, "-B", str(PRODUCT / "workflow/scripts/capture_check.py"),
                "--evidence-dir", str(evidence), "--candidate", candidate, "--scope", request["scope"],
                "--gate", "required", "--owner", "controller", "--fingerprint-command", json.dumps(fingerprint),
                "--checkout-binding", json.dumps(verified["checkout_binding"]), "--", *native],
                cwd=path, env=self.env, capture_output=True, text=True, timeout=60)
            self.assertEqual(recorded.returncode, 0, recorded.stdout + recorded.stderr)
            run = json.loads((evidence / "gate-required.json").read_text())
            receipt = evidence / run / "run.json"
            receipt_bytes = receipt.read_bytes()
            first_review = revise(admit(), first_spec, "first-native.json")
            task = json.loads(task_file.read_text())
            first = json.loads(ledger_path.read_text())[finding_id]
            self.assertEqual(first["review_sha256"], first_review)
            old_decision = owner_disposition(first, "owner-first.json")
            old_decision_bytes = old_decision.read_bytes()
            accepted_original = ctl("final-code-review", "--prepare")[1]
            self.assertEqual(accepted_original["process_findings"], [])

            second_review = revise(admit(), second_spec, "second-native.json")
            task = json.loads(task_file.read_text())
            second = json.loads(ledger_path.read_text())[finding_id]
            self.assertEqual(second["review_sha256"], second_review)
            self.assertEqual(second["spec"], second_spec)
            self.assertEqual(second["history"][0], {key: value for key, value in first.items() if key != "history"})
            self.assertNotEqual(proof.content_hash(proof.process_statement(first)),
                                proof.content_hash(proof.process_statement(second)))
            self.assertEqual(old_decision.read_bytes(), old_decision_bytes)

            disabled = {key: False for key in LIGHT}
            revised = self.guard.request_review_policy(path, self.registry, "fixture", verified["review_policy_revision"],
                disabled, "Owner confirms both optional reviewers disabled")
            self.assertEqual(revised["policy"], disabled)
            self.assertIsNone(revised["pending"])
            self.assertEqual(self.verify(path)["checkout"]["commit"], candidate)
            status, blocked = ctl("disposition", expected=None)
            with self.subTest(boundary="old-owner-decision"):
                self.assertEqual(status, 1)
                self.assertFalse(blocked["ready"])
                self.assertNotEqual(blocked["disposition"], "CHECKS_PASSED")
                self.assertIn("unresolved process finding:" + finding_id, blocked["blockers"])
                self.assertEqual(blocked["checks"][0]["status"], "passed")

            # An independent new owner decision binds the restatement instead
            # of modifying the original disposition or its native provenance.
            current_decision = owner_disposition(second, "owner-second.json")
            self.assertNotEqual(current_decision.read_bytes(), old_decision_bytes)
            final = ctl("disposition")[1]
            self.assertTrue(final["ready"])
            self.assertEqual(final["disposition"], "CHECKS_PASSED")
            self.assertEqual(final["checks"][0]["status"], "passed")
            self.assertEqual(receipt.read_bytes(), receipt_bytes)
            self.assertEqual(old_decision.read_bytes(), old_decision_bytes)
            for reference in (first_review, second_review):
                retained = evidence / "reviews" / (reference + ".json")
                self.assertEqual(hashlib.sha256(retained.read_bytes()).hexdigest(), reference)
            self.assertEqual(json.loads(ledger_path.read_text())[finding_id], second)
