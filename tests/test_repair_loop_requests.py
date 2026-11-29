"""Witnesses for independently requested repair-loop checkpoint and freshness checks."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_repair_loop as fixture

SCRIPTS = fixture.SCRIPTS


class RepairLoopRequestTests(unittest.TestCase):
    # Reuse the public-command fixture without collecting its tests again here.
    setUp = fixture.RepairLoopTests.setUp
    handoff = fixture.RepairLoopTests.handoff
    record = fixture.RepairLoopTests.record
    pass_all = fixture.RepairLoopTests.pass_all
    probe = fixture.RepairLoopTests.probe
    ready_packet = fixture.RepairLoopTests.ready_packet
    review_file = fixture.RepairLoopTests.review_file
    blocker = fixture.RepairLoopTests.blocker
    partial_revise = fixture.RepairLoopTests.partial_revise
    states = fixture.RepairLoopTests.states

    def checkpointed(self):
        self.probe(self.handoff('review'))
        packet = self.handoff('review', 0)
        result = self.handoff('verdict', 1, self.review_file(packet, sufficient=('a', 'b'), findings=[self.blocker('c')]))
        self.assertEqual(result['claim_checkpoint']['claims'], ['a', 'b'])
        self.assertEqual(self.task['review_checkpoint']['claims'], ['a', 'b'])

    def assert_superseded(self):
        self.assertNotIn('review_checkpoint', self.task)
        self.assertIn('review_superseded', self.task)
        packet = self.handoff('review')
        self.assertNotIn('accepted', self.states(packet).values())
        self.assertEqual(set(self.states(packet).values()), {'reopened'})
        self.assertIsNone(packet['incremental_evidence']['accepted_context'])
        self.assertEqual(packet['incremental_evidence']['review_superseded'], self.task['review_superseded'])

    def test_stale_checkpoint_superseded_by_later_revise(self):
        self.handoff('preflight', 0)
        self.partial_revise()
        with self.subTest('unlinked-blocker'):
            self.probe(self.handoff('review'))
            packet = self.handoff('review', 0)
            result = self.handoff('verdict', 1, self.review_file(packet, sufficient=(), findings=[self.blocker(None)]))
            self.assertEqual(result['claim_checkpoint']['status'], 'not-recorded')
            self.assertEqual(result['review_superseded']['review_sha256'], self.task['review_superseded']['review_sha256'])
            self.assert_superseded()
        with self.subTest('missing-decision-basis'):
            self.checkpointed()
            self.assertNotIn('review_superseded', self.task)
            output = self.handoff('verdict', 2, self.review_file(self.handoff('review'), sufficient=('a',),
                                  findings=[self.blocker(None)], decision_basis_sha256=None))
            self.assertEqual(output, {})
            self.assert_superseded()
        with self.subTest('access-removed'):
            self.checkpointed()
            packet = self.handoff('review')
            (self.evidence / 'reviewer-access.json').unlink()
            result = self.handoff('verdict', 1, self.review_file(packet, sufficient=('a', 'b'), findings=[self.blocker('c')]))
            self.assertEqual(result['claim_checkpoint'], {'status': 'not-recorded',
                             'reason': 'Actual reviewer access for this packet is unverified'})
            self.assertEqual(result['review_superseded']['checkpoint_native_review']['reference'][:8], 'reviews/')
            self.assert_superseded()

    def test_checkpoint_retains_own_obligations(self):
        self.handoff('preflight', 0)
        self.pass_all()
        packet = self.ready_packet()
        defect = self.blocker('c', kind='functional', ident='defect-c')
        result = self.handoff('verdict', 1, self.review_file(packet, sufficient=('a', 'b'), findings=[defect]))
        self.assertEqual(result['claim_checkpoint']['claims'], ['a', 'b'])
        self.assertIn('functional-finding:defect-c', self.task['review_checkpoint']['unresolved_obligations'])

    def test_gate_status_fresh_for_in_process_callers(self):
        self.handoff('preflight', 0)
        self.pass_all()
        code = ('import importlib.util, json, sys; sys.path.insert(0, sys.argv[1]); '
                'spec = importlib.util.spec_from_file_location("handoff", sys.argv[1] + "/handoff.py"); '
                'handoff = importlib.util.module_from_spec(spec); spec.loader.exec_module(handoff); '
                'from pathlib import Path; gate = json.loads(sys.argv[3]); root = Path(sys.argv[2]); '
                'first = handoff.gate_status(root, gate, "A", True)["status"]; '
                'sys.stdout.write(first + "\\n"); sys.stdout.flush(); sys.stdin.readline(); '
                'print(handoff.gate_status(root, gate, "A", True)["status"])')
        process = subprocess.Popen([sys.executable, '-B', '-c', code, str(SCRIPTS), str(self.evidence), json.dumps(self.gates[0])],
                                   cwd=self.checkout, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.assertEqual(process.stdout.readline().strip(), 'passed')
        (self.checkout / 'input-a').write_text('broken')
        self.assertEqual(self.record('a').returncode, 1)
        process.stdin.write('\n')
        process.stdin.flush()
        second = process.stdout.readline().strip()
        process.wait(timeout=30)
        self.assertEqual(second, 'failed')


if __name__ == '__main__':
    unittest.main()
