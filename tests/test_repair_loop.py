"""Public-entrypoint witnesses for repair-loop reuse, routing and preparation."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest

PRODUCT = Path(os.environ.get('FLIGHTCHECK_PRODUCT_ROOT', Path(__file__).resolve().parents[1])).resolve()
SCRIPTS = PRODUCT / 'workflow/scripts'
GUIDE = PRODUCT / 'workflow/docs/development-workflow.md'
CRITERIA = ('a', 'b', 'c')
BOUNDARY = {'read_only': True, 'write_rejected': True}
LEGACY_STAGES = ['Plan', 'Implement', 'Cheap Tests', 'Interactive UI Approval', 'Independent Code Review',
                 'Authoritative Gates', 'Skeptical Evidence Review', 'Final Verdict', 'PR & Merge']
ROUTES = ('brief', 'checks', 'resume', 'next-action', 'code-review', 'review')


class RepairLoopTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix='repair-loop-')
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.checkout = self.root / 'checkout'
        self.checkout.mkdir()
        self.evidence = self.root / 'evidence'
        self.evidence.mkdir(mode=0o700)
        self.manifest = self.evidence / 'task.json'
        self.counter = self.root / 'fingerprints.log'
        (self.evidence / 'candidate.diff').write_text('current diff')
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', FC_COUNT=str(self.counter),
                        FLIGHTCHECK_STATE_DIR=str(self.root / 'isolated-state'))
        for key in ('FLIGHTCHECK_FLIGHT', 'FLIGHTCHECK_REGISTRY', 'FLIGHTCHECK_CHECKOUT_REGISTRY', 'FC_SLOW'):
            self.env.pop(key, None)
        self.gates = []
        for name in CRITERIA:
            (self.checkout / f'input-{name}').write_text('original')
            request = {
                'command': [sys.executable, '-c', 'import sys; from pathlib import Path; '
                            f"sys.exit(int(Path('input-{name}').read_text() == 'broken'))"],
                'scope': f'Required check {name}', 'summary': None,
                'fingerprint_command': [sys.executable, '-c', 'import os, time; from pathlib import Path; '
                                        "open(os.environ['FC_COUNT'], 'a').write('probe\\n'); "
                                        "slow = os.environ.get('FC_SLOW'); "
                                        "slow and Path(slow).write_text('started') and time.sleep(30); "
                                        f"print(Path('input-{name}').read_text())"],
                'artifacts': []}
            self.gates.append({'id': name, 'request': request})
        self.task = {
            'scope': 'Synthetic repair-loop fixture', 'candidate': 'A', 'saved_candidate': 'A',
            'plan': {'complete': True}, 'preview': {'applicable': False, 'reason': 'No UI change'},
            'gates': self.gates, 'diff': 'candidate.diff', 'delivery': 'local only',
            'acceptance': [{'id': name, 'kind': 'policy', 'description': f'Requirement {name}',
                            'proofs': [{'kind': 'check', 'gate': name,
                                        'assertion': f'Native check {name} rejects broken input'}]}
                           for name in CRITERIA]}

    # Public command helpers -------------------------------------------------
    def handoff(self, mode, expected=None, review=None, target=None):
        self.manifest.write_text(json.dumps(self.task))
        result = subprocess.run(
            [sys.executable, '-B', str(SCRIPTS / 'handoff.py'), mode, '--task', str(self.manifest),
             '--evidence-dir', str(self.evidence), *(['--review', str(review)] if review else []),
             *(['--target', target] if target else [])],
            cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=60)
        if expected is not None:
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.task = json.loads(self.manifest.read_text())
        self.gates = self.task['gates']
        self.last_exit = result.returncode
        return json.loads(result.stdout) if result.stdout.strip() else {}

    def record(self, name, *, readiness=None, extra=()):
        gate = next(gate for gate in self.gates if gate['id'] == name)
        request = gate['request']
        readiness = readiness or request.get('readiness_command')
        return subprocess.run(
            [sys.executable, '-B', str(SCRIPTS / 'capture_check.py'), '--gate', name, '--refresh',
             '--owner', 'controller', '--scope', request['scope'], '--candidate', self.task['candidate'],
             '--fingerprint-command', json.dumps(request['fingerprint_command']),
             *(['--readiness-command', json.dumps(readiness)] if readiness else []), *extra,
             '--evidence-dir', str(self.evidence), '--', *request['command']],
            cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=60)

    def pass_all(self):
        for name in CRITERIA:
            self.assertEqual(self.record(name).returncode, 0)

    def probe(self, packet, session='reviewer-1', boundary=BOUNDARY):
        # Synthetic stand-in for an adapter's actual reviewer probe report.
        evidence = packet['incremental_evidence']
        rows = [{'path': row['path'], 'sha256': hashlib.sha256(Path(row['path']).read_bytes()).hexdigest(),
                 'readable': True} for row in evidence['access_manifest']['files']]
        (self.evidence / 'reviewer-access.json').write_text(json.dumps({
            'manifest_sha256': evidence['access_manifest_sha256'], 'session': session,
            'boundary': boundary, 'files': rows}))

    def ready_packet(self):
        self.probe(self.handoff('review'))
        packet = self.handoff('review', 0)
        self.assertEqual(packet['incremental_evidence']['access_status'], 'verified')
        return packet

    def review_file(self, packet, *, sufficient=CRITERIA, findings=(), requests=(), **changes):
        review = {'candidate': self.task['candidate'], 'role': 'EVIDENCE', 'phase': 'final',
                  'verdict': 'REVISE' if findings and any(f['severity'] == 'BLOCKER' for f in findings) or requests else 'APPROVE',
                  'decision_basis_sha256': packet.get('incremental_evidence', {}).get('decision_basis_sha256'),
                  'coverage': 'Inspected the synthetic packet and its native receipts',
                  'criteria': [{'id': name, 'sufficient': name in sufficient,
                                'reason': f'Assessed criterion {name} against its receipt'} for name in CRITERIA],
                  'challenge': 'Considered broken inputs and stale receipts',
                  'findings': list(findings), 'test_requests': list(requests)}
        if 'incremental_evidence' not in packet:
            review.pop('decision_basis_sha256')
        review.update(changes)
        path = self.evidence / f'native-review-{time.monotonic_ns()}.json'
        path.write_text(json.dumps(review))
        return path

    def blocker(self, criterion=None, kind='process', severity='BLOCKER', ident='defect-c'):
        finding = {'id': ident, 'kind': kind, 'severity': severity,
                   'reference': f'input-{criterion or "c"}', 'impact': 'Synthetic blocking defect'}
        if criterion:
            finding['dependency_ids'] = ['criterion-' + criterion]
        return finding

    def partial_revise(self):
        self.pass_all()
        packet = self.ready_packet()
        result = self.handoff('verdict', 1, self.review_file(packet, sufficient=('a', 'b'),
                                                               findings=[self.blocker('c')]))
        return packet, result

    def states(self, packet):
        return {row['criterion']: row['state'] for row in packet['incremental_evidence']['dependencies']}

    def evidence_tree(self):
        return {str(path.relative_to(self.evidence)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(self.evidence.rglob('*')) if path.is_file()
                and path.name not in ('task.json',) and not path.name.endswith('.lock')}

    def probes(self):
        count = len(self.counter.read_text().splitlines()) if self.counter.exists() else 0
        self.counter.write_text('')
        return count

    # claim-checkpoint ---------------------------------------------------------
    def test_partial_revise_retains_sufficient_claims(self):
        self.handoff('preflight', 0)
        _, result = self.partial_revise()
        self.assertEqual(result['claim_checkpoint'], {'status': 'recorded', 'claims': ['a', 'b'], 'cases': []})
        self.assertEqual(self.task['review_checkpoint']['claims'], ['a', 'b'])
        self.assertEqual(self.task['review_checkpoint']['access']['session'], 'reviewer-1')
        packet = self.handoff('review')
        self.assertEqual(self.states(packet), {'a': 'accepted', 'b': 'accepted', 'c': 'reopened'})
        self.assertEqual([row['criterion'] for row in packet['incremental_evidence']['delta']], ['c'])
        self.assertEqual(packet['incremental_evidence']['accepted_context']['claims'], ['a', 'b'])

    def test_checkpoint_never_approves(self):
        self.handoff('preflight', 0)
        _, result = self.partial_revise()
        self.assertFalse(result['ready_for_approval'])
        self.assertEqual(result['verdict'], 'REVISE')
        self.assertNotIn('review_validation', self.task)
        self.assertFalse(self.task['review_checkpoint']['ready_for_approval'])
        packet = self.handoff('review')
        # Reused claims never remove blockers or authorize review/landing by themselves.
        self.assertIn('incremental reviewer access', packet['blockers'])
        self.assertFalse(packet['ready_for_review'])

    def test_repair_reopens_only_affected_claim(self):
        self.handoff('preflight', 0)
        self.partial_revise()
        (self.checkout / 'input-c').write_text('repaired')
        self.assertEqual(self.record('c').returncode, 0)
        packet = self.handoff('review')
        self.assertEqual(self.states(packet), {'a': 'accepted', 'b': 'accepted', 'c': 'reopened'})
        self.assertEqual(packet['checks'][2]['status'], 'passed')

    def test_changed_dependency_reopens_claim(self):
        self.handoff('preflight', 0)
        self.partial_revise()
        (self.checkout / 'input-a').write_text('changed')
        self.assertEqual(self.record('a').returncode, 0)
        packet = self.handoff('review')
        self.assertEqual(self.states(packet), {'a': 'changed', 'b': 'accepted', 'c': 'reopened'})

    def test_conflicting_evidence_reopens_claim(self):
        self.handoff('preflight', 0)
        self.partial_revise()
        self.probe(self.handoff('review'))
        packet = self.handoff('review')
        # A later independent final review contradicts accepted claim b.
        result = self.handoff('verdict', 1, self.review_file(packet, sufficient=('a',), findings=[self.blocker('c')]))
        self.assertEqual(result['claim_checkpoint']['claims'], ['a'])
        self.assertEqual(self.states(self.handoff('review')), {'a': 'accepted', 'b': 'reopened', 'c': 'reopened'})

    def test_wrong_review_session_or_basis_rejected(self):
        self.handoff('preflight', 0)
        self.partial_revise()
        original = json.loads(json.dumps(self.task['review_checkpoint']))
        tampered = [
            ('session', lambda c: c['access'].__setitem__('session', 'another-reviewer')),
            ('basis', lambda c: c['incremental_context']['decision_basis'].__setitem__('delivery', 'changed')),
            ('review', lambda c: c['incremental_context']['native_review'].__setitem__('sha256', '0' * 64)),
            ('claims', lambda c: c.__setitem__('claims', ['a', 'b', 'c'])),
        ]
        for label, change in tampered:
            with self.subTest(label):
                checkpoint = json.loads(json.dumps(original))
                change(checkpoint)
                self.task['review_checkpoint'] = checkpoint
                packet = self.handoff('review')
                self.assertTrue(any(b.startswith('incremental claim checkpoint:') for b in packet['blockers']))
                self.assertEqual(set(self.states(packet).values()), {'reopened'})
                self.assertIsNone(packet['incremental_evidence']['accepted_context'])

    def test_missing_original_rejected(self):
        self.handoff('preflight', 0)
        self.partial_revise()
        Path(self.evidence / self.task['review_checkpoint']['incremental_context']['native_review']['reference']).unlink()
        packet = self.handoff('review')
        self.assertTrue(any(b.startswith('incremental claim checkpoint:') for b in packet['blockers']))
        self.assertNotIn('accepted', self.states(packet).values())

    def test_new_material_finding_reopens_claim(self):
        self.handoff('preflight', 0)
        self.partial_revise()
        self.probe(self.handoff('review'))
        packet = self.handoff('review')
        defect = self.blocker('a', kind='functional', ident='defect-a')
        result = self.handoff('verdict', 1, self.review_file(packet, sufficient=('a', 'b'),
                                                               findings=[self.blocker('c'), defect]))
        self.assertEqual(result['claim_checkpoint']['claims'], ['b'])
        self.assertIn('blocking finding', result['blockers'])
        self.assertEqual(self.states(self.handoff('review')), {'a': 'reopened', 'b': 'accepted', 'c': 'reopened'})

    # incremental-preparation --------------------------------------------------
    def changed_decision_packet(self):
        self.task['decisions'] = [{'reference': 'synthetic-owner-note', 'decision': 'unchanged scope'}]
        return self.handoff('review')

    def test_access_reuse_requires_same_session_and_bytes(self):
        self.handoff('preflight', 0)
        self.pass_all()
        first = self.ready_packet()
        self.task['reviewer_access'] = {'session': 'reviewer-1', 'boundary': BOUNDARY}
        packet = self.changed_decision_packet()
        evidence = packet['incremental_evidence']
        self.assertNotEqual(evidence['access_manifest_sha256'], first['incremental_evidence']['access_manifest_sha256'])
        self.assertEqual(evidence['access_status'], 'reused')
        self.assertEqual(evidence['access_delta'], [])
        self.assertTrue(packet['ready_for_review'])

    def test_access_new_session_rejected(self):
        self.handoff('preflight', 0)
        self.pass_all()
        self.ready_packet()
        for declared in ({'session': 'reviewer-2', 'boundary': BOUNDARY},
                         {'session': 'reviewer-1', 'boundary': dict(BOUNDARY, profile='broader')}, None):
            with self.subTest(declared=declared):
                if declared is None:
                    self.task.pop('reviewer_access', None)
                else:
                    self.task['reviewer_access'] = declared
                packet = self.changed_decision_packet()
                evidence = packet['incremental_evidence']
                self.assertEqual(evidence['access_status'], 'pending')
                self.assertEqual(len(evidence['access_delta']), len(evidence['access_manifest']['files']))
                self.assertIn('incremental reviewer access', packet['blockers'])

    def test_access_changed_bytes_rejected(self):
        self.handoff('preflight', 0)
        self.pass_all()
        self.ready_packet()
        self.task['reviewer_access'] = {'session': 'reviewer-1', 'boundary': BOUNDARY}
        diff = self.evidence / 'candidate.diff'
        stat = diff.stat()
        diff.write_text('CURRENT DIFF')  # identical size
        os.utime(diff, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        packet = self.handoff('review')
        evidence = packet['incremental_evidence']
        self.assertEqual(evidence['access_status'], 'pending')
        self.assertEqual(evidence['access_delta'], [str(diff)])

    def test_controller_read_is_not_reviewer_access(self):
        self.handoff('preflight', 0)
        self.pass_all()
        packet = self.handoff('review', 1)
        self.assertEqual(packet['incremental_evidence']['access_status'], 'pending')
        self.assertIn('incremental reviewer access', packet['blockers'])
        for row in packet['incremental_evidence']['access_manifest']['files']:
            self.assertTrue(Path(row['path']).is_file())  # readable by the controller, still not access

    def test_repeated_preparation_is_idempotent(self):
        self.handoff('preflight', 0)
        self.pass_all()
        self.probe(self.handoff('review'))
        before = self.evidence_tree()
        first = self.handoff('review', 0)
        tree = self.evidence_tree()
        second = self.handoff('review', 0)
        self.assertEqual(first, second)
        self.assertEqual(tree, self.evidence_tree())
        self.assertEqual(before, tree)

    def test_preparation_probes_each_gate_once(self):
        self.handoff('preflight', 0)
        self.pass_all()
        packet = self.ready_packet()
        for mode, review in (('code-review', None), ('review', None), ('resume', None), ('checks', None),
                             ('verdict', self.review_file(packet))):
            with self.subTest(mode):
                self.probes()
                self.handoff(mode, review=review)
                self.assertEqual(self.probes(), len(CRITERIA))

    # proportionate-repair -----------------------------------------------------
    def repaired(self, early_code):
        self.task.update(candidate='B', final_review={'session': 'final-1', 'candidate': 'A', 'verdict': 'REVISE'})
        if early_code is not None:
            self.task['repair_assessment'] = {'early_code': early_code,
                'reason': 'Repair changes a shared contract' if early_code else 'Bounded in-scope repair; focused checks cover it'}
        self.pass_all()
        return self.handoff('next-action', target='final')

    def test_final_repair_routes_to_same_final_reviewer(self):
        self.handoff('preflight', 0)
        route = self.repaired(False)['review_route']
        self.assertEqual(route['next'], 'final')
        self.assertEqual(route['session'], 'final-1')
        self.assertEqual(route['reviewed_candidate'], 'A')

    def test_recorded_scope_risk_requires_code(self):
        self.handoff('preflight', 0)
        plan = self.repaired(True)
        self.assertEqual(plan['review_route']['next'], 'code')
        self.assertEqual(plan['review_route']['reason'], 'Repair changes a shared contract')
        self.task.pop('repair_assessment')
        plan = self.handoff('next-action', target='final')
        self.assertEqual(plan['review_route']['next'], 'assess_early_code')
        self.assertIn('repair-routing', [row['requirement'] for row in plan['remaining_blockers']])

    def test_current_failed_check_returns_to_repair(self):
        self.handoff('preflight', 0)
        self.pass_all()
        (self.checkout / 'input-b').write_text('broken')
        self.assertEqual(self.record('b').returncode, 1)
        plan = self.handoff('next-action', target='final')
        self.assertEqual(plan['action'], 'repair')
        self.assertIn({'action': 'repair', 'reason': 'The current required check failed', 'gate': 'b'}, plan['actions'])

    def test_remaining_blockers_identify_requirement_failure_and_evidence(self):
        self.handoff('preflight', 0)
        self.pass_all()
        packet = self.ready_packet()
        request = {'id': 'request-c', 'criterion': 'c', 'input': 'broken input-c', 'expected': 'check c fails',
                   'reason': 'Prove sensitivity', 'dependency_ids': ['criterion-c']}
        nit = self.blocker(None, kind='nit', severity='NIT', ident='wording')
        self.handoff('requests', 0, self.review_file(packet, requests=[request], findings=[nit], verdict='REVISE'))
        (self.checkout / 'input-a').write_text('broken')
        self.assertEqual(self.record('a').returncode, 1)
        rows = self.handoff('next-action', target='final')['remaining_blockers']
        self.assertEqual(sorted(row['requirement'] for row in rows), ['gate:a', 'test-request:request-c'])
        for row in rows:
            self.assertTrue(all(isinstance(row[key], str) and row[key] for key in ('requirement', 'failure', 'closing_evidence')))
        self.assertNotIn('wording', json.dumps(rows))

    def test_repair_routing_retains_obligations(self):
        self.handoff('preflight', 0)
        self.pass_all()
        packet = self.ready_packet()
        request = {'id': 'request-a', 'criterion': 'a', 'input': 'broken input-a', 'expected': 'check a fails',
                   'reason': 'Prove sensitivity'}
        self.handoff('requests', 0, self.review_file(packet, requests=[request], verdict='REVISE'))
        later = self.review_file(self.handoff('review'))  # A later APPROVE omits the request.
        self.handoff('requests', 0, later)
        plan = self.handoff('next-action', target='final')
        self.assertIn('test-request:request-a', plan['blockers'])
        self.assertNotEqual(plan['state'], 'ready')

    # gate-readiness -----------------------------------------------------------
    def test_unavailable_environment_is_not_failure_or_pass(self):
        readiness = [sys.executable, '-c', 'import sys; print("pytest missing"); sys.exit(3)']
        self.gates[0]['request']['readiness_command'] = readiness
        self.handoff('preflight', 0)
        result = self.record('a', readiness=readiness)
        self.assertEqual(result.returncode, 127, result.stderr)
        run = self.evidence / json.loads((self.evidence / 'gate-a.json').read_text())
        receipt = json.loads((run / 'run.json').read_text())
        self.assertEqual(receipt['status'], 'unavailable')
        self.assertIsNone(receipt['exit_code'])
        self.assertEqual(receipt['readiness']['exit_code'], 3)
        self.assertIn('pytest missing', (run / 'readiness.log').read_text())
        checks = {row['id']: row for row in self.handoff('checks')['checks']}
        self.assertEqual((checks['a']['status'], checks['a']['action']), ('pending', 'restore_environment'))
        plan = self.handoff('next-action', target='final')
        self.assertEqual(plan['action'], 'restore_environment')
        self.assertNotIn('repair', [row['action'] for row in plan['actions']])

    def test_readiness_runs_before_native_command(self):
        marker = self.root / 'native-started'
        flag = self.root / 'capability-ready'
        self.gates[0]['request'].update(
            command=[sys.executable, '-c', f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')"],
            readiness_command=[sys.executable, '-c', f"from pathlib import Path; raise SystemExit(0 if Path({str(flag)!r}).exists() else 4)"])
        self.handoff('preflight', 0)
        readiness = self.gates[0]['request']['readiness_command']
        self.assertEqual(self.record('a', readiness=readiness).returncode, 127)
        self.assertFalse(marker.exists())
        flag.write_text('restored')
        self.assertEqual(self.record('a', readiness=readiness).returncode, 0)
        self.assertTrue(marker.exists())
        checks = {row['id']: row for row in self.handoff('checks')['checks']}
        self.assertEqual(checks['a']['status'], 'passed')

    def test_reuse_requires_unchanged_declared_inputs(self):
        self.handoff('preflight', 0)
        self.pass_all()
        (self.checkout / 'input-c').write_text('changed input')
        checks = {row['id']: row for row in self.handoff('checks')['checks']}
        self.assertEqual((checks['c']['status'], checks['c']['action']), ('stale', 'run'))
        self.assertEqual(checks['a']['action'], 'carry')

    # prerequisite-decision ----------------------------------------------------
    def bound_packet(self):
        # The packet a reviewer would be bound to, even while public routes are blocked.
        self.manifest.write_text(json.dumps(self.task))
        code = ('import sys, json; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import handoff; '
                'print(json.dumps(handoff.build_packet(json.loads(Path(sys.argv[3]).read_text()), Path(sys.argv[2]), final=True)))')
        result = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPTS), str(self.evidence), str(self.manifest)],
                                cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def decisions(self, include_verdict=True, approval=False, preserve_legacy=False):
        observed = {}
        self.route_outputs = {}
        original = copy.deepcopy(self.task)
        captured_contract = (self.evidence / 'acceptance-contract.json').read_bytes()

        def observe_record(route):
            if preserve_legacy:
                persisted = json.loads(self.manifest.read_text())
                for key in ('workflow_version', 'plan', 'preview', 'stages', 'stage'):
                    self.assertEqual({key: persisted[key]} if key in persisted else {},
                                     {key: original[key]} if key in original else {}, (route, key))
                self.assertEqual((self.evidence / 'acceptance-contract.json').read_bytes(), captured_contract, route)
                self.assertNotIn('workflow_version', persisted, route)
                self.assertNotIn('workflow_version', json.loads(captured_contract), route)

        for route in ROUTES:
            self.task = copy.deepcopy(original)
            output = self.handoff(route, target='final' if route == 'next-action' else None)
            observed[route] = output.get('workflow_prerequisite')
            self.route_outputs[route] = output
            observe_record(route)
        if include_verdict:
            self.task = copy.deepcopy(original)
            verdict = self.handoff('verdict', 0 if approval else 1, review=self.review_file(self.bound_packet()))
            self.assertEqual(verdict['ready_for_approval'], approval)
            observed['verdict'] = verdict.get('workflow_prerequisite')
            self.route_outputs['verdict'] = verdict
            observe_record('verdict')
        self.task = original
        return observed

    def test_public_routes_share_one_prerequisite_decision(self):
        self.handoff('preflight', 0)
        self.pass_all()
        for label, change, allowed in (
                ('plan-incomplete', lambda t: t.__setitem__('plan', {'complete': False}), False),
                ('non-ui', lambda t: None, True),
                ('prototype-pending', lambda t: t.update(preview={'surface': 'S1', 'approved_surface': 'S0'}), False),
                ('approved', lambda t: t.update(plan={'complete': True, 'prototype_ready': True, 'loading_checks_passed': True},
                                                preview={'surface': 'S1', 'approved_surface': 'S1', 'decision_reference': 'owner.json'}), True),
                ('reused', lambda t: t.update(plan={'complete': True, 'prototype_ready': True, 'loading_checks_passed': True},
                                              preview={'surface': 'S1', 'approved_surface': 'S1', 'decision_reference': 'owner.json', 'approval_reused': True}), True),
                ('ui-pending', lambda t: t.update(plan={'complete': True, 'prototype_ready': True, 'loading_checks_passed': True},
                                                   preview={'surface': 'S1', 'approved_surface': 'S0'}), False),
                ('waived', lambda t: t.update(plan={'complete': True, 'prototype_ready': True, 'loading_checks_passed': True},
                                               preview={'surface': 'S1', 'waiver': 'owner-waiver.json', 'waived_surface': 'S1'}), True)):
            with self.subTest(label):
                self.task['plan'] = {'complete': True}
                self.task['preview'] = {'applicable': False, 'reason': 'No UI change'}
                change(self.task)
                observed = self.decisions()
                values = list(observed.values())
                self.assertTrue(all(value == values[0] for value in values), observed)
                self.assertEqual(values[0]['implementation_allowed'], allowed)
                self.assertEqual(values[0]['review_blockers'], [] if allowed else ['workflow prerequisite'])
                expected = {
                    'plan-incomplete': ('Plan', 'plan', None, None),
                    'prototype-pending': ('Plan', 'plan', None, None),
                    'non-ui': ('Implement', 'implement', 'not-applicable', None),
                    'ui-pending': ('Interactive UI Approval', 'ui_approval', 'stale', None),
                    'approved': ('Implement', 'implement', 'current', 'approved'),
                    'reused': ('Implement', 'implement', 'current', 'reused'),
                    'waived': ('Implement', 'implement', 'missing', 'waived'),
                }[label]
                for route, decision in observed.items():
                    approval_state = decision.get('ui_approval', {})
                    self.assertEqual((decision['stage'], decision['action'], approval_state.get('status'),
                                      approval_state.get('outcome')), expected, (label, route))
                    self.assertEqual(decision['stages'], [LEGACY_STAGES[0], LEGACY_STAGES[3],
                                                        *LEGACY_STAGES[1:3], *LEGACY_STAGES[4:]])
                    if label == 'prototype-pending':
                        self.assertIn('Load the minimal interactive prototype', decision['reason'])
                    elif label == 'plan-incomplete':
                        self.assertIn('Complete bounded Plan', decision['reason'])

        # Use the same seven-route loop for a genuinely markerless historical
        # contract. Each caller starts from equivalent state, including verdict.
        contract_path = self.evidence / 'acceptance-contract.json'
        contract = json.loads(contract_path.read_text())
        contract.pop('workflow_version')
        contract.pop('review_protocol')
        contract_path.write_text(json.dumps(contract))
        captured = contract_path.read_bytes()
        self.task.pop('workflow_version', None)
        self.task.pop('plan')
        self.task['resume_state'] = {'phase': 'awaiting_final_review', 'pending_work': False,
                                     'pending_decisions': False, 'active_processes': False}
        for preview, approved, resumable in (
                ({'surface': 'S1', 'approved_surface': 'S0'}, False, False),
                ({'surface': 'S1', 'approved_surface': 'S1', 'decision_reference': 'owner.json'}, True, True),
                ({'surface': 'S2', 'waiver': 'owner-waiver.json'}, True, False)):
            with self.subTest(markerless=preview):
                self.task['preview'] = preview
                observed = self.decisions(approval=approved, preserve_legacy=True)
                self.assertEqual(set(observed), {*ROUTES, 'verdict'})
                decision = observed['brief']
                self.assertTrue(all(value == decision for value in observed.values()), observed)
                self.assertEqual(decision['workflow_version'], 'legacy-v1')
                self.assertEqual(decision['stages'], LEGACY_STAGES)
                self.assertTrue(decision['implementation_allowed'])
                self.assertEqual(decision['review_blockers'], [] if approved else ['preview approval'])
                self.assertEqual(decision['resume_allowed'], resumable)
                self.assertEqual(self.route_outputs['brief']['stages'], LEGACY_STAGES)
                self.assertEqual(self.route_outputs['resume']['route'], 'final_review' if resumable else 'resume_work')
                self.assertEqual('preview approval' in self.route_outputs['review']['blockers'], not approved)
                self.assertEqual(self.route_outputs['code-review']['action'], 'start')
                self.assertEqual(self.task['preview'], preview)
                self.assertNotIn('workflow_version', json.loads(self.manifest.read_text()))
                self.assertNotIn('workflow_version', json.loads(contract_path.read_text()))
                self.assertEqual(contract_path.read_bytes(), captured)

    def test_legacy_prerequisite_unchanged(self):
        contract = {'acceptance': self.task['acceptance'], 'required_gates': list(CRITERIA),
                    'gates': {g['id']: {'request': g['request'], 'coverage': None, 'phase': 'authoritative'} for g in self.gates},
                    'baseline_candidate': 'A'}
        (self.evidence / 'acceptance-contract.json').write_text(json.dumps(contract))
        self.task.update(workflow_version='legacy-v1', preview={'surface': 'S1', 'approved_surface': 'S0'})
        self.task.pop('plan')
        self.handoff('preflight', 0)
        self.pass_all()
        brief = self.handoff('brief', 0)
        self.assertEqual((brief['stages'], brief['implementation_allowed']), (LEGACY_STAGES, True))
        packet = self.handoff('review', 1)
        self.assertIn('preview approval', packet['blockers'])
        self.task['resume_state'] = {'phase': 'awaiting_final_review', 'pending_work': False,
                                     'pending_decisions': False, 'active_processes': False}
        self.assertEqual(self.handoff('resume')['route'], 'resume_work')
        self.task['preview'] = {'surface': 'S1', 'approved_surface': 'S1', 'decision_reference': 'owner.json'}
        self.assertEqual(self.handoff('resume')['route'], 'final_review')
        self.task['preview'] = {'surface': 'S2', 'waiver': 'owner-waiver.json'}
        self.assertNotIn('preview approval', self.handoff('review')['blockers'])

    def test_documented_task_fields_accepted_by_public_routes(self):
        guide = GUIDE.read_text()
        non_ui = json.loads(re.search(r'`(\{"applicable": false, "reason": "No UI change"\})`', guide).group(1))
        waiver = json.loads(re.search(r'`(\{"surface": "CURRENT", "waiver": "OWNER_REFERENCE", "waived_surface": "CURRENT"\})`',
                                      guide).group(1))
        self.handoff('preflight', 0)
        self.pass_all()
        self.task['preview'] = non_ui
        decisions = self.decisions(include_verdict=False)
        self.assertEqual({value['action'] for value in decisions.values()}, {'implement'})
        self.assertEqual(decisions['brief']['ui_approval'], {'status': 'not-applicable', 'reason': 'No UI change'})
        self.task.update(preview=waiver, plan={'complete': True, 'prototype_ready': True, 'loading_checks_passed': True})
        decisions = self.decisions(include_verdict=False)
        self.assertEqual({value['ui_approval']['outcome'] for value in decisions.values()}, {'waived'})
        self.assertEqual(self.handoff('brief', 0)['workflow_version'], 'ui-after-plan-v1')

    # independent Plan challenge cases ---------------------------------------
    def test_challenge_revise_checkpoint_never_delivers(self):
        self.handoff('preflight', 0)
        packet, result = self.partial_revise()
        self.assertFalse(result['ready_for_approval'])
        self.assertEqual(self.last_exit, 1)
        checkpoint = json.loads(json.dumps(self.task['review_checkpoint']))
        original = checkpoint['incremental_context']['native_review']['sha256']
        self.task['review_checkpoint']['incremental_context']['native_review']['sha256'] = (
            ('0' if original[0] != '0' else '1') + original[1:])  # one-character change
        damaged = self.handoff('review')
        self.assertEqual(set(self.states(damaged).values()), {'reopened'})
        self.task['review_checkpoint'] = checkpoint
        (self.checkout / 'input-b').write_text('changed dependency')
        self.assertEqual(self.record('b').returncode, 0)
        self.assertEqual(self.states(self.handoff('review')), {'a': 'accepted', 'b': 'changed', 'c': 'reopened'})

    def test_challenge_finding_linked_claim_not_checkpointed(self):
        self.handoff('preflight', 0)
        self.pass_all()
        packet = self.ready_packet()
        linked = self.handoff('verdict', 1, self.review_file(packet, findings=[self.blocker('a')]))
        self.assertEqual(linked['claim_checkpoint']['claims'], ['b', 'c'])
        request = {'id': 'request-b', 'criterion': 'b', 'input': 'x', 'expected': 'y', 'reason': 'z'}
        self.task.pop('review_checkpoint')
        self.probe(self.handoff('review'))
        packet = self.handoff('review', 0)
        unlinked = self.handoff('verdict', 1, self.review_file(packet, requests=[request]))
        self.assertEqual(unlinked['claim_checkpoint'], {'status': 'not-recorded',
                         'reason': 'A blocking finding or request is not linked to specific claims'})
        self.assertNotIn('review_checkpoint', self.task)
        self.probe(self.handoff('review'))
        packet = self.handoff('review')
        reference_only = self.handoff('verdict', 1, self.review_file(packet, findings=[self.blocker(None)]))
        self.assertEqual(reference_only['claim_checkpoint'], unlinked['claim_checkpoint'])
        self.handoff('verdict', 2, self.review_file(packet, findings=[self.blocker('c')], decision_basis_sha256=None))
        self.assertNotIn('review_checkpoint', self.task)

    def test_challenge_access_reuse_boundary_variants(self):
        self.handoff('preflight', 0)
        self.pass_all()
        self.ready_packet()
        cases = (('same', {'session': 'reviewer-1', 'boundary': BOUNDARY}, 'reused'),
                 ('new-session', {'session': 'reviewer-2', 'boundary': BOUNDARY}, 'pending'),
                 ('narrower', {'session': 'reviewer-1', 'boundary': {'read_only': True, 'write_rejected': True, 'paths': ['x']}}, 'pending'),
                 ('unknown', None, 'pending'))
        for label, declared, expected in cases:
            with self.subTest(label):
                self.task.pop('reviewer_access', None)
                if declared:
                    self.task['reviewer_access'] = declared
                self.assertEqual(self.changed_decision_packet()['incremental_evidence']['access_status'], expected)
        self.task['reviewer_access'] = {'session': 'reviewer-1', 'boundary': BOUNDARY}
        receipt = Path(next(row for row in self.handoff('review')['checks'] if row['id'] == 'a')['output'])
        stat = receipt.stat()
        receipt.write_bytes(receipt.read_bytes()[:-1] + b'#')
        os.utime(receipt, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        packet = self.handoff('review')
        self.assertEqual(packet['incremental_evidence']['access_status'], 'pending')
        (self.evidence / 'reviewer-access.json').unlink()
        self.assertEqual(self.handoff('review')['incremental_evidence']['access_status'], 'pending')

    def test_challenge_interrupted_preparation_idempotent(self):
        self.handoff('preflight', 0)
        self.pass_all()
        self.probe(self.handoff('review'))
        expected = self.handoff('review', 0)
        before = self.evidence_tree()
        started = self.root / 'slow-started'
        env = dict(self.env, FC_SLOW=str(started))
        self.manifest.write_text(json.dumps(self.task))
        process = subprocess.Popen([sys.executable, '-B', str(SCRIPTS / 'handoff.py'), 'review', '--task', str(self.manifest),
                                    '--evidence-dir', str(self.evidence)], cwd=self.checkout, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        self.addCleanup(lambda: process.poll() is None and os.killpg(process.pid, signal.SIGKILL))
        deadline = time.monotonic() + 20
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started.exists())
        self.assertIsNone(process.poll())  # still open: no packet has been offered yet
        os.killpg(process.pid, signal.SIGKILL)  # the handoff and its in-flight probe child
        stdout, _ = process.communicate(timeout=10)
        self.assertEqual(stdout, b'')
        self.assertEqual(self.evidence_tree(), before)
        self.probes()
        self.assertEqual(self.handoff('review', 0), expected)
        self.assertEqual(self.probes(), len(CRITERIA))

    def test_challenge_repair_routing(self):
        self.handoff('preflight', 0)
        self.assertEqual(self.repaired(False)['review_route']['next'], 'final')
        self.task['repair_assessment']['early_code'] = True
        self.assertEqual(self.handoff('next-action', target='final')['review_route']['next'], 'code')
        (self.checkout / 'input-c').write_text('broken')
        self.assertEqual(self.record('c').returncode, 1)
        plan = self.handoff('next-action', target='final')
        self.assertEqual(plan['review_route']['next'], 'repair')
        self.assertEqual([row['requirement'] for row in plan['remaining_blockers']], ['gate:c'])

    def test_challenge_prerequisite_decision_consistency(self):
        self.handoff('preflight', 0)
        self.pass_all()
        fixtures = (
            ('plan-incomplete', {'plan': {'complete': False}}, True),
            ('non-ui', {}, False),
            ('mismatched-waiver', {'plan': {'complete': True, 'prototype_ready': True, 'loading_checks_passed': True},
                                   'preview': {'surface': 'S1', 'waiver': 'owner.json', 'waived_surface': 'S0'}}, True),
            ('reused-approval', {'plan': {'complete': True, 'prototype_ready': True, 'loading_checks_passed': True},
                                 'preview': {'surface': 'S1', 'approved_surface': 'S1', 'decision_reference': 'owner.json',
                                             'approval_reused': True}}, False))
        for label, changes, blocked in fixtures:
            with self.subTest(label):
                fixture = {'plan': {'complete': True}, 'preview': {'applicable': False, 'reason': 'No UI change'}}
                fixture.update(changes)
                self.task.update(fixture)
                outcomes = {}
                for route in ROUTES + ('verdict',):
                    review = self.review_file({'incremental_evidence': {'decision_basis_sha256': None}}) if route == 'verdict' else None
                    output = self.handoff(route, review=review, target='final' if route == 'next-action' else None)
                    prerequisite_blocked = (output.get('next_action') in ('plan', 'ui_approval')
                                            or 'workflow prerequisite' in output.get('blockers', []))
                    outcomes[route] = prerequisite_blocked if route != 'verdict' else not output.get('ready_for_approval', False)
                    if route == 'brief' and not blocked:
                        self.assertEqual(output['stages'][:2], ['Plan', 'Interactive UI Approval'])
                if blocked:
                    self.assertEqual(set(outcomes.values()), {True}, outcomes)
                else:
                    self.assertEqual({k for k, v in outcomes.items() if v}, {'verdict'}, outcomes)


if __name__ == '__main__':
    unittest.main()
