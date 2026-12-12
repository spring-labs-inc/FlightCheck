import os
import unittest

import test_governing_evidence as fixture


class GoverningEvidenceTargetTests(unittest.TestCase):
    def setUp(self):
        self.flight = fixture.GoverningEvidenceTests('test_delegated_refresh_holds_admission_and_stale_verdict')
        self.addCleanup(self.flight.doCleanups)
        self.flight.setUp()

    def test_blank_registration_target_does_not_create_a_job(self):
        flight = self.flight
        flight.initial_proof()
        state = flight.evidence / 'governing-evidence.json'
        before = state.read_bytes()
        for targets in (('--gate', 'a', '--evidence-name', ' \t'),
                        ('--gate', 'a', '--evidence-name', ''),
                        ('--evidence-name', ' \t'),
                        ('--gate', '')):
            with self.subTest(targets=targets):
                result, _ = flight.handoff('evidence-register', '--job', 'invalid-a', *targets, expected=None)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(state.read_bytes(), before)

        flight.collect('valid-a', flight.run_gate('a', 'valid-a'))
        flight.handoff('evidence-confirm')
        flight.probe(flight.handoff('review', expected=None)[1])
        flight.read_routes(True, 'final_review')

    def test_late_registration_invalidates_the_open_verdict(self):
        flight = self.flight
        original = os.environ.get('FLIGHTCHECK_ORIGINAL_QUEUE_CONTROL') == '1'
        baseline = flight.initial_proof(governing=not original)
        opened = flight.handoff('review')[1]
        if not original:
            flight.register('a', 'late-a')
        process = flight.delegate(None if original else 'late-a')
        self.assertIsNone(process.poll())
        self.assertEqual(flight.latest_receipt('a'), baseline['a'])

        old_review = flight.review_file(opened)
        result, verdict = flight.handoff('verdict', '--review', str(old_review), expected=None)
        observed = {'exit': result.returncode, 'verdict': verdict, 'stderr': result.stderr}
        self.assertFalse(verdict.get('ready_for_approval', False), observed)
        self.assertNotEqual(result.returncode, 0, observed)

    def test_a_refresh_preserves_b_accepted_proof(self):
        flight = self.flight
        original = os.environ.get('FLIGHTCHECK_ORIGINAL_QUEUE_CONTROL') == '1'
        baseline = flight.initial_proof(governing=not original)
        (flight.checkout / 'input-a').write_text('fresh A proof')
        receipt = flight.run_gate('a', None if original else 'fresh-a')
        if not original:
            flight.collect('fresh-a', receipt)
            flight.handoff('evidence-confirm')
        flight.probe(flight.handoff('review', expected=None)[1])
        _, packet = flight.read_routes(True, 'final_review') if not original else flight.handoff('review')

        self.assertEqual(flight.dependencies(packet), {'a': 'changed', 'b': 'accepted'})
        self.assertEqual(flight.latest_receipt('b'), baseline['b'])
        self.assertEqual((flight.checkout / 'executed').read_text().splitlines().count('b'), 1)
