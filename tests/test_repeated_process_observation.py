"""Repeated independent observations retain their actual current native identity."""
import hashlib
import json
import unittest

from checkout_guard_cases import CheckoutCases
import test_process_review_reconciliation as process_fixture


class RepeatedProcessObservationTests(CheckoutCases, unittest.TestCase):
    # Reuse the actual registered-flight, native-gate and admitted-review
    # fixture without collecting unrelated test methods in this module.
    setup_review = process_fixture.ProcessReviewReconciliationTests.setup_review
    ctl = process_fixture.ProcessReviewReconciliationTests.ctl
    record_required = process_fixture.ProcessReviewReconciliationTests.record_required
    prepare = process_fixture.ProcessReviewReconciliationTests.prepare
    submit = process_fixture.ProcessReviewReconciliationTests.submit
    process_entry = process_fixture.ProcessReviewReconciliationTests.process_entry
    landing_ready = process_fixture.ProcessReviewReconciliationTests.landing_ready

    def owner_observation(self, result, filename):
        decision = self.evidence / filename
        decision.write_text(json.dumps({"candidate": self.candidate, "observations_sha256": result["observations_sha256"],
            "authority": "owner", "accepted": True, "source": "Actual fixture owner accepts shown observations",
            "reason": "Accept this candidate's current independent observations"}))
        task = json.loads(self.task_file.read_text())
        task["observation_approval"] = filename
        self.task_file.write_text(json.dumps(task))
        return decision

    def owner_statement(self, statement):
        proof = self.module("proof")
        decision = self.evidence / "original-statement-owner.json"
        decision.write_text(json.dumps({"candidate": self.candidate, "finding": statement["spec"]["id"],
            "statement_sha256": proof.content_hash(proof.process_statement(statement)), "authority": "owner", "accepted": True,
            "source": "Actual fixture owner accepts the exact original statement", "reason": "Accept only the first native statement"}))
        task = json.loads(self.task_file.read_text())
        task["process_dispositions"] = {statement["spec"]["id"]: decision.name}
        self.task_file.write_text(json.dumps(task))
        return decision

    def test_distinct_admitted_observations_renew_provenance_and_exact_replay_is_idempotent(self):
        concern = dict(process_fixture.FINDING, severity="CONCERN", reference="Current process evidence",
                       impact="This independent assessment requires explicit owner observation approval")
        for transition in ("candidate", "policy-with-first-statement-decision"):
            with self.subTest(transition=transition), self.fixture():
                self.setup_review(process_fixture.LIGHT)
                first_result, first_sha = self.submit("final-code-review", "observation-first.json",
                    "APPROVE_WITH_OBSERVATIONS", [concern], expected=1)
                self.assertEqual(first_result["verdict"], "APPROVE_WITH_OBSERVATIONS")
                self.assertIn("explicit owner approval of observations", first_result["blockers"])
                first = self.process_entry()
                self.assertEqual(first["review_sha256"], first_sha)
                first_native = self.evidence / "observation-first.json"
                initial_revision = self.verify(self.path)["review_policy_revision"]
                first_owner_bytes = None
                if transition == "candidate":
                    owner = self.owner_observation(first_result, "owner-observations-first.json")
                    first_owner_bytes = owner.read_bytes()
                    approved = json.loads(self.ctl("verdict", "--review", str(first_native)).stdout)
                    self.assertTrue(approved["ready_for_approval"])
                    prior_candidate = self.candidate
                    self.candidate = self.commit(self.path)
                    self.assertNotEqual(self.candidate, prior_candidate)
                    self.ctl("refresh", "--candidate", self.candidate)
                    task = json.loads(self.task_file.read_text())
                    task["saved_candidate"] = self.candidate
                    task["early_code_decision"] = {"candidate": self.candidate, "required": False,
                                                   "reason": "Current bounded native proof"}
                    self.task_file.write_text(json.dumps(task))
                    self.record_required()
                else:
                    owner = self.owner_statement(first)
                    first_owner_bytes = owner.read_bytes()
                    original = json.loads(self.ctl("final-code-review", "--prepare").stdout)
                    self.assertEqual(original["process_findings"], [])
                    # Revise away and back on the same actual candidate. An
                    # exact statement owner decision about this candidate is
                    # still present, but must not cover the new native claim.
                    disabled = {key: False for key in process_fixture.LIGHT}
                    pause = self.guard.request_review_policy(self.path, self.registry, "fixture",
                        initial_revision, disabled, "Owner disables optional review")
                    renewed = self.guard.request_review_policy(self.path, self.registry, "fixture",
                        pause["revision"], process_fixture.LIGHT, "Owner renews optional review")
                    self.assertNotEqual(renewed["revision"], initial_revision)
                    self.assertEqual(self.verify(self.path)["checkout"]["commit"], self.candidate)
                current_revision = self.verify(self.path)["review_policy_revision"]
                second_result, second_sha = self.submit("final-code-review", "observation-second.json",
                    "APPROVE_WITH_OBSERVATIONS", [concern], expected=1)
                second_native = self.evidence / "observation-second.json"
                self.assertNotEqual(first_sha, second_sha)
                self.assertNotEqual(json.loads(first_native.read_text())["admission_id"],
                                    json.loads(second_native.read_text())["admission_id"])
                # Inspect the current unresolved projection, then try current
                # candidate-specific acceptance even against the vulnerable
                # implementation that still retains the older statement.
                pending = json.loads(self.ctl("final-code-review", "--prepare").stdout)
                ledger = self.evidence / "process-findings.json"
                before_replay = ledger.read_bytes()
                second = self.process_entry()
                self.owner_observation(second_result, "owner-observations-current.json")
                replay = self.ctl("verdict", "--review", str(second_native), expected=None)
                replayed = json.loads(replay.stdout)
                self.assertTrue(replayed["ready_for_approval"], replayed)
                self.assertEqual([item["review_sha256"] for item in pending["process_findings"]], [second_sha],
                                 "The old statement-specific owner decision cannot dispose the new observation")
                self.assertEqual(second["spec"], first["spec"])
                self.assertEqual(second["review_sha256"], second_sha)
                self.assertEqual(second["candidate"], self.candidate)
                self.assertEqual(second["review_policy_revision"], current_revision)
                self.assertEqual(second["history"], [{key: value for key, value in first.items() if key != "history"}])
                self.assertEqual(ledger.read_bytes(), before_replay, "Exact native replay must not add a statement")
                self.assertTrue(self.landing_ready())
                self.assertEqual(owner.read_bytes(), first_owner_bytes)
                self.assertEqual(hashlib.sha256((self.evidence / "reviews" / (first_sha + ".json")).read_bytes()).hexdigest(), first_sha)
                self.assertEqual(hashlib.sha256((self.evidence / "reviews" / (second_sha + ".json")).read_bytes()).hexdigest(), second_sha)
