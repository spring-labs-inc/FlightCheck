"""Historical REVISE provenance must not make approving observations self-invalidating."""
import hashlib
import json
import unittest

from checkout_guard_cases import CheckoutCases
import test_process_review_reconciliation as process_fixture


class ReviseObservationBasisTests(CheckoutCases, unittest.TestCase):
    setup_review = process_fixture.ProcessReviewReconciliationTests.setup_review
    ctl = process_fixture.ProcessReviewReconciliationTests.ctl
    record_required = process_fixture.ProcessReviewReconciliationTests.record_required
    prepare = process_fixture.ProcessReviewReconciliationTests.prepare
    submit = process_fixture.ProcessReviewReconciliationTests.submit
    landing_ready = process_fixture.ProcessReviewReconciliationTests.landing_ready

    def test_revise_to_repeated_approving_observation_keeps_current_basis(self):
        with self.fixture():
            self.setup_review(process_fixture.LIGHT)
            blocker = dict(process_fixture.FINDING, id="blocking-proof-gap")
            concern = {"id": "retained-observation", "kind": "process", "severity": "CONCERN",
                       "reference": "Independent remaining observation", "impact": "Owner approval remains applicable after repair"}
            revise, first_sha = self.submit("final-code-review", "original-revise.json", "REVISE", [blocker, concern], expected=1)
            self.assertEqual(revise["verdict"], "REVISE")
            ledger = self.evidence / "process-findings.json"
            original = json.loads(ledger.read_text())
            self.assertEqual(original[concern["id"]]["review_sha256"], first_sha)
            self.assertEqual(original[blocker["id"]]["review_sha256"], first_sha)
            pre_assessment = self.prepare("final-code-review")["code_evidence"]
            resolution = {"id": blocker["id"], "reason": "Current independent assessment verifies the previously blocking proof",
                          "finding_review_sha256": first_sha}
            pending, approving_sha = self.submit("final-code-review", "current-observation.json", "APPROVE_WITH_OBSERVATIONS",
                                                [concern], resolutions=[resolution], expected=1)
            approving_native = self.evidence / "current-observation.json"
            judgment = json.loads(approving_native.read_text())
            self.assertEqual(judgment["decision_basis_sha256"], pre_assessment["decision_basis_sha256"])
            self.assertNotEqual(approving_sha, first_sha)
            current = json.loads(self.ctl("final-code-review", "--prepare").stdout)
            current_proof = current["code_evidence"]
            before_replay = ledger.read_bytes()
            entries = json.loads(before_replay)
            self.assertEqual(entries[concern["id"]]["review_sha256"], approving_sha)
            self.assertEqual(entries[concern["id"]]["history"],
                             [{key: value for key, value in original[concern["id"]].items() if key != "history"}])
            self.assertEqual(entries[blocker["id"]]["resolved_by"]["review_sha256"], approving_sha)
            self.assertFalse(self.landing_ready())
            # Exercise the exact current native replay after candidate-specific
            # owner approval before asserting the basis. The before product
            # must reproduce its real self-invalidation, not merely a changed
            # internal hash.
            owner = self.evidence / "current-observation-owner.json"
            owner.write_text(json.dumps({"candidate": self.candidate, "observations_sha256": pending["observations_sha256"],
                "authority": "owner", "accepted": True, "source": "Actual fixture owner accepts applicable observations",
                "reason": "Accept the remaining concern for this verified candidate"}))
            task = json.loads(self.task_file.read_text())
            task["observation_approval"] = owner.name
            self.task_file.write_text(json.dumps(task))
            revalidation = self.ctl("verdict", "--review", str(approving_native), expected=None)
            approved = json.loads(revalidation.stdout)
            self.assertTrue(approved["ready_for_approval"], approved)
            self.assertEqual(pending["blockers"], ["explicit owner approval of observations"])
            self.assertEqual(current_proof["decision_basis_sha256"], pre_assessment["decision_basis_sha256"])
            self.assertTrue(current["ready_for_review"])
            self.assertEqual([row["review_sha256"] for row in current["process_findings"]], [approving_sha])
            required = {row["sha256"] for row in current_proof["access_manifest"]["files"]}
            self.assertIn(first_sha, required, "The earlier native REVISE remains governing and accessible")
            self.assertNotIn(approving_sha, required, "An approving judgment cannot be its own decision premise")
            self.assertEqual(ledger.read_bytes(), before_replay)
            self.assertTrue(self.landing_ready())
            for sha in (first_sha, approving_sha):
                original_native = self.evidence / "reviews" / (sha + ".json")
                self.assertEqual(hashlib.sha256(original_native.read_bytes()).hexdigest(), sha)
