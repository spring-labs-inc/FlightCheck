"""Public handoff witnesses for final routing and required early CODE proof."""

import unittest

import test_governing_evidence as witnesses


class GoverningEvidenceRepairTests(unittest.TestCase):
    def setUp(self):
        self.flight = witnesses.GoverningEvidenceTests()
        self.addCleanup(self.flight.doCleanups)
        self.flight.setUp()

    def probe_final(self):
        self.flight.probe(self.flight.handoff('review', '--prepare')[1])

    def approve_code(self):
        flight = self.flight
        flight.probe(flight.handoff('code-review', expected=None)[1])
        packet = flight.handoff('code-review')[1]
        self.assertNotEqual(packet['action'], 'blocked')
        flight.handoff('requests', '--review', str(flight.review_file(packet, role='CODE')))
        return packet['incremental_evidence']['decision_basis_sha256']

    def test_confirmed_evidence_waits_for_reconciled_resume_state(self):
        flight = self.flight
        flight.initial_proof()
        flight.read_routes(True, 'final_review')
        clean = dict(flight.task['resume_state'])
        current = flight.task['saved_candidate']

        # Each invalid state holds independently despite identical collected proof.
        states = [
            ('wrong phase', dict(clean, phase='Implement'), current),
            ("saved candidate", clean, 'predecessor-candidate'),
            *((f'missing {flag}', {key: value for key, value in clean.items() if key != flag}, current)
              for flag in ('pending_work', 'pending_decisions', 'active_processes')),
        ]
        for label, resume, saved in states:
            with self.subTest(label=label):
                flight.task.update(resume_state=resume, saved_candidate=saved)
                self.probe_final()
                flight.read_routes(False, 'resume_work')

        flight.task.update(resume_state=clean, saved_candidate=current)
        flight.handoff('evidence-confirm')
        self.probe_final()
        flight.read_routes(True, 'final_review')

    def test_required_early_code_reopens_for_cheap_evidence_only(self):
        flight = self.flight
        flight.task['governing_evidence'] = True
        flight.task['early_code_decision'] = {'candidate': flight.task['candidate'], 'required': True,
                                             'reason': 'The fixture changes a shared review boundary.'}
        flight.handoff('preflight')
        flight.collect('cheap-a', flight.run_gate('a', 'cheap-a'))
        flight.handoff('evidence-confirm')
        approved_basis = self.approve_code()
        flight.collect('authoritative-b', flight.run_gate('b', 'authoritative-b'))
        flight.handoff('evidence-confirm')
        self.probe_final()
        flight.read_routes(True, 'final_review')

        # B is outside the CODE packet. Its refresh leaves that approval usable.
        (flight.checkout / 'input-b').write_text('updated authoritative proof')
        flight.collect('refresh-b', flight.run_gate('b', 'refresh-b'))
        flight.handoff('evidence-confirm')
        self.probe_final()
        flight.read_routes(True, 'final_review')
        b_basis = flight.handoff('code-review', expected=None)[1]['incremental_evidence']['decision_basis_sha256']
        self.assertEqual(b_basis, approved_basis)

        (flight.checkout / 'input-a').write_text('updated cheap proof')
        flight.collect('refresh-a', flight.run_gate('a', 'refresh-a'))
        flight.handoff('evidence-confirm')
        self.probe_final()
        a_basis = flight.handoff('code-review', expected=None)[1]['incremental_evidence']['decision_basis_sha256']
        self.assertNotEqual(a_basis, approved_basis)
        flight.read_routes(False, 'code_review')

        self.assertEqual(self.approve_code(), a_basis)
        flight.handoff('evidence-confirm')
        self.probe_final()
        flight.read_routes(True, 'final_review')
