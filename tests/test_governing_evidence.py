"""Public CLI witness for controller collection before independent final review."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import time
import unittest


PRODUCT = Path(os.environ.get('FLIGHTCHECK_PRODUCT_ROOT', Path(__file__).resolve().parents[1]))
SCRIPTS = PRODUCT.resolve() / 'workflow/scripts'
BOUNDARY = {'read_only': True, 'write_rejected': True}
CHECKOUT_READER = dict(BOUNDARY, profile='checkout-and-evidence')
EVIDENCE_READER = dict(BOUNDARY, profile='evidence-only')
FINAL_ROUTES = ('review', 'resume', 'next-action')

NATIVE_CHECK = '''
import os
from pathlib import Path
import signal
import sys
import time

gate = sys.argv[1]
with Path('executed').open('a') as history:
    history.write(gate + '\\n')
if os.environ.get('FC_WITNESS_HOLD') == 'yes':
    Path('started').touch()
    while not Path('release').exists():
        time.sleep(0.02)
result = Path('input-' + gate).read_text()
if result == 'interrupt':
    os.kill(os.getpid(), signal.SIGTERM)
print('Native outcome:', result, flush=True)
sys.exit(int(result == 'fail'))
'''

QUEUE_WRAPPER = '''
from pathlib import Path
import os
import sys
import time

Path('delegate-ready').touch()
while not Path('dispatch').exists():
    time.sleep(0.02)
os.execv(sys.argv[1], sys.argv[1:])
'''

READ_ONLY_PROBE = '''
import hashlib
import json
import os
from pathlib import Path
import sys

checkout, profile = sys.argv[1:]

def enforce_read_only(event, args):
    if event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
        raise PermissionError('fixture reviewer is read-only')
    if (event == 'open' and profile == 'evidence-only' and isinstance(args[0], str)
            and args[0].startswith(checkout + os.sep)):
        raise PermissionError('fixture reviewer cannot read checkout files')

sys.addaudithook(enforce_read_only)
if profile in ('checkout-and-evidence', 'evidence-only'):
    try:
        (Path(checkout) / 'input-a').read_bytes()
    except PermissionError:
        assert profile == 'evidence-only'
    else:
        assert profile != 'evidence-only'
paths = [Path(name) for name in json.load(sys.stdin)]
try:
    paths[0].open('ab').close()
except PermissionError:
    pass
else:
    raise AssertionError('fixture reviewer could open governing evidence for writing')
print(json.dumps([{'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'readable': True}
                  for path in paths]))
'''


class GoverningEvidenceTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix='governing-evidence-')
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.checkout = self.root / 'checkout'
        self.checkout.mkdir()
        self.evidence = self.root / 'evidence'
        self.evidence.mkdir(mode=0o700)
        self.task_path = self.evidence / 'task.json'
        (self.evidence / 'candidate.diff').write_text('two independent claims\n')
        self.env = dict(os.environ, FLIGHTCHECK_STATE_DIR=str(self.root / 'state'))
        for key in ('FLIGHTCHECK_FLIGHT', 'FLIGHTCHECK_REGISTRY', 'FLIGHTCHECK_CHECKOUT_REGISTRY',
                    'FC_WITNESS_HOLD'):
            self.env.pop(key, None)
        self.gates = {}
        for name, owner, phase in (('a', 'worker', 'cheap'), ('b', 'controller', 'authoritative')):
            (self.checkout / f'input-{name}').write_text('pass')
            self.gates[name] = {'id': name, 'owner': owner, 'phase': phase, 'request': {
                'command': [sys.executable, '-B', '-c', NATIVE_CHECK, name],
                'scope': f'Gate {name.upper()} alone', 'summary': None, 'artifacts': [],
                'fingerprint_command': [sys.executable, '-B', '-c',
                                        'from pathlib import Path; import sys; print(Path(sys.argv[1]).read_text())',
                                        f'input-{name}'],
            }}
        self.task = {'scope': 'Two independent claims', 'candidate': 'candidate-1', 'saved_candidate': 'candidate-1',
                     'plan': {'complete': True}, 'resume_state': {'phase': 'awaiting_final_review', 'pending_work': False,
                                                               'pending_decisions': False, 'active_processes': False},
                     'preview': {'applicable': False, 'reason': 'No UI change'}, 'gates': list(self.gates.values()),
                     'delivery': 'local qualification', 'diff': 'candidate.diff',
                     'acceptance': [{'id': name, 'kind': 'policy', 'description': f'Independent claim {name.upper()}',
                                     'proofs': [{'kind': 'check', 'gate': name, 'assertion': f'{name} detects failure'}]}
                                    for name in self.gates]}

    def handoff(self, mode, *args, expected=0):
        self.task_path.write_text(json.dumps(self.task))
        argv = [sys.executable, '-B', str(SCRIPTS / 'handoff.py'), mode,
                '--task', str(self.task_path), '--evidence-dir', str(self.evidence), *args]
        if mode == 'next-action':
            argv += ['--target', 'final']
        result = subprocess.run(argv, cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=30)
        self.task = json.loads(self.task_path.read_text())
        if expected is not None:
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result, json.loads(result.stdout) if result.stdout.strip() else {}

    def register(self, gate, job):
        self.handoff('evidence-register', '--job', job, '--gate', gate, '--owner', self.gates[gate]['owner'])

    def recorder(self, gate, job=None, *, refresh=True):
        spec = self.gates[gate]
        request = spec['request']
        return [sys.executable, '-B', str(SCRIPTS / 'capture_check.py'), '--gate', gate,
                '--owner', spec['owner'], '--scope', request['scope'], '--candidate', self.task['candidate'],
                '--evidence-dir', str(self.evidence), '--fingerprint-command', json.dumps(request['fingerprint_command']),
                *(['--refresh'] if refresh else []), *(['--job', job] if job else []), '--', *request['command']]

    def latest_receipt(self, gate):
        run = json.loads((self.evidence / f'gate-{gate}.json').read_text())
        return self.evidence / run / 'run.json'

    def run_gate(self, gate, job=None, expected=0):
        if job:
            self.register(gate, job)
        result = subprocess.run(self.recorder(gate, job), cwd=self.checkout, env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return self.latest_receipt(gate)

    def collect(self, job, receipt):
        self.handoff('evidence-collect', '--job', job, '--receipt', str(receipt))

    def probe(self, packet, session='fixture-reviewer', boundary=BOUNDARY):
        # Probe exact manifest bytes and write rejection through the fixture adapter.
        evidence = packet['incremental_evidence']
        paths = [row['path'] for row in evidence['access_manifest']['files']]
        observed = subprocess.run([sys.executable, '-B', '-c', READ_ONLY_PROBE, str(self.checkout),
                                   boundary.get('profile', '')],
                                  input=json.dumps(paths), capture_output=True, text=True, timeout=15)
        self.assertEqual(observed.returncode, 0, observed.stdout + observed.stderr)
        reads = json.loads(observed.stdout)
        self.assertEqual(reads, [dict(row, readable=True) for row in evidence['access_manifest']['files']])
        (self.evidence / 'reviewer-access.json').write_text(json.dumps({
            'manifest_sha256': evidence['access_manifest_sha256'], 'session': session,
            'boundary': boundary, 'files': reads,
        }))

    def review_file(self, packet, role='EVIDENCE'):
        review = {'candidate': self.task['candidate'], 'role': role,
                  'phase': 'final' if role == 'EVIDENCE' else 'code', 'verdict': 'APPROVE',
                  'decision_basis_sha256': packet['incremental_evidence']['decision_basis_sha256'],
                  'coverage': 'Inspected the applicable claim and gate receipts in this fixture.',
                  'criteria': [{'id': name, 'sufficient': True, 'reason': 'Reviewed the exact required gate.'}
                               for name in self.gates],
                  'challenge': 'Considered failed, stale, and interrupted execution.',
                  'findings': [], 'test_requests': [], 'case_assessments': [], 'withdrawals': []}
        path = self.evidence / f'{role}-{time.monotonic_ns()}.json'
        path.write_text(json.dumps(review))
        return path

    def read_routes(self, ready, route, *, job=None, receipt=None, job_state=None, reports=None):
        if reports is None:
            reports = {mode: self.handoff(mode, expected=None) for mode in FINAL_ROUTES}
        actual = {mode: {'exit': result.returncode, 'decision': reply.get('final_readiness'),
                         'route': reply.get('route', reply.get('review_route')),
                         'admitted': reply.get('ready_for_review'), 'blockers': reply.get('blockers')}
                  for mode, (result, reply) in reports.items()}
        self.assertEqual(reports['review'][0].returncode, 0 if ready else 1, actual)
        decisions = [reply['final_readiness'] for _, reply in reports.values()]
        self.assertTrue(all(decision == decisions[0] for decision in decisions), actual)
        decision = decisions[0]
        self.assertIs(decision['ready'], ready, actual)
        self.assertEqual(decision['route'], route, actual)
        if job:
            rows = [row for row in decision['blockers'] if row.get('job') == job]
            self.assertTrue(rows, actual)
            if receipt:
                self.assertTrue(any(str(row.get('receipt', '')).endswith(str(receipt.relative_to(self.evidence)))
                                    for row in rows), actual)
            if job_state:
                self.assertIn(job_state, [row.get('state') for row in rows], actual)
        return decision, reports['review'][1]

    def wait_for(self, marker):
        path = self.checkout / marker
        deadline = time.monotonic() + 15
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(path.exists(), f'Native process did not reach {marker}')

    @staticmethod
    def stop(process):
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate(timeout=10)

    def delegate(self, job=None):
        argv = [sys.executable, '-B', '-c', QUEUE_WRAPPER, *self.recorder('a', job)]
        process = subprocess.Popen(argv, cwd=self.checkout, env=dict(self.env, FC_WITNESS_HOLD='yes'),
                                   text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        self.addCleanup(self.stop, process)
        self.wait_for('delegate-ready')
        return process

    def initial_proof(self, *, governing=True):
        if governing:
            self.task['governing_evidence'] = True
        self.handoff('preflight')
        receipts = {}
        for gate in self.gates:
            job = f'baseline-{gate}' if governing else None
            receipts[gate] = self.run_gate(gate, job)
            if job:
                self.collect(job, receipts[gate])
        if governing:
            self.handoff('evidence-confirm')
        access = self.task.get('reviewer_access', {})
        self.probe(self.handoff('review', expected=1)[1], **access)
        proof = self.handoff('review')[1]
        verdict = self.handoff('verdict', '--review', str(self.review_file(proof)))[1]
        self.assertTrue(verdict['ready_for_approval'])
        self.probe(self.handoff('review', expected=None)[1], **access)
        packet = self.handoff('review')[1]
        self.assertEqual(self.dependencies(packet), {'a': 'accepted', 'b': 'accepted'})
        return receipts

    @staticmethod
    def dependencies(packet):
        return {item['criterion']: item['state'] for item in packet['incremental_evidence']['dependencies']}

    def ready_for_access_renewal(self):
        self.task['reviewer_access'] = {'session': 'reviewer-a', 'boundary': CHECKOUT_READER}
        self.initial_proof()
        _, packet = self.read_routes(True, 'final_review')
        self.assertTrue(packet['ready_for_review'])
        self.assertTrue(packet['evidence_collection']['confirmed'])
        self.assertEqual(packet['incremental_evidence']['access_status'], 'verified')
        return packet

    def test_access_stays_verified_on_repeat_preparation(self):
        previous = self.ready_for_access_renewal()
        self.assertEqual(self.handoff('review')[1], previous)

    def assert_access_renewal(self, **change):
        previous = self.ready_for_access_renewal()
        original = previous['incremental_evidence']
        report = self.evidence / 'reviewer-access.json'
        former_report = report.read_bytes()
        governing = self.evidence / 'governing-evidence.json'
        former_governing = governing.read_bytes()
        history = self.checkout / 'executed'
        former_history = history.read_bytes()
        paths = [row['path'] for row in original['access_manifest']['files']]
        self.assertTrue(paths)
        self.task['reviewer_access'].update(change)
        reports = {mode: self.handoff(mode, expected=None) for mode in FINAL_ROUTES}
        result, pending = reports['review']
        self.assertEqual(report.read_bytes(), former_report)

        def assert_same_proof(packet):
            evidence = packet['incremental_evidence']
            self.assertEqual(packet['candidate'], previous['candidate'])
            for key in ('decision_basis_sha256', 'access_manifest_sha256', 'access_manifest'):
                self.assertEqual(evidence[key], original[key])
            self.assertEqual(self.dependencies(packet), {'a': 'accepted', 'b': 'accepted'})
            self.assertEqual(governing.read_bytes(), former_governing)
            self.assertEqual(history.read_bytes(), former_history)

        assert_same_proof(pending)
        self.assertEqual((result.returncode, pending['ready_for_review'],
                          pending['incremental_evidence']['access_status']), (1, False, 'pending'))
        self.assertEqual(pending['blockers'], ['incremental reviewer access'])
        self.assertEqual(pending['incremental_evidence']['access_delta'], paths)
        decision, _ = self.read_routes(False, 'resume_work', reports=reports)
        self.assertEqual([row['requirement'] for row in decision['blockers']],
                         ['incremental reviewer access'])

        self.probe(pending, **self.task['reviewer_access'])
        _, restored = self.read_routes(True, 'final_review')
        assert_same_proof(restored)
        self.assertTrue(restored['ready_for_review'])
        self.assertEqual(restored['incremental_evidence']['access_status'], 'verified')
        self.assertEqual(restored['incremental_evidence']['access_delta'], [])

    def test_access_requires_fresh_probe_when_only_session_changes(self):
        self.assert_access_renewal(session='reviewer-b')

    def test_access_requires_fresh_probe_when_only_boundary_changes(self):
        self.assert_access_renewal(boundary=EVIDENCE_READER)

    def test_delegated_refresh_holds_admission_and_stale_verdict(self):
        # Only the explicitly selected original-product control uses an external
        # queue without a product registration command. Its ready baseline and
        # real delegate exercise the same admission assertion as current product.
        original = os.environ.get('FLIGHTCHECK_ORIGINAL_QUEUE_CONTROL') == '1'
        baseline = self.initial_proof(governing=not original)
        job = 'delegated-a'
        if not original:
            self.read_routes(True, 'final_review')
            self.register('a', job)
        process = self.delegate(job if not original else None)
        self.assertEqual(self.latest_receipt('a'), baseline['a'])
        self.read_routes(False, 'collect_evidence', job=job, job_state='queued')
        prepared = self.handoff('review', '--prepare')[1]
        self.assertFalse(prepared['ready_for_review'])
        self.assertTrue(prepared['incremental_evidence']['access_manifest']['files'])

        (self.checkout / 'dispatch').touch()
        self.wait_for('started')
        self.assertIsNone(process.poll())
        running = self.latest_receipt('a')
        self.assertEqual(json.loads(running.read_text())['status'], 'incomplete')
        self.read_routes(False, 'collect_evidence', job=job, receipt=running, job_state='running')
        (self.checkout / 'release').touch()
        output, _ = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 0, output)
        self.assertEqual(json.loads(running.read_text())['status'], 'finished')
        self.read_routes(False, 'collect_evidence', job=job, receipt=running, job_state='uncollected')

        wrong, _ = self.handoff('evidence-collect', '--job', job, '--receipt', str(baseline['a']), expected=None)
        self.assertNotEqual(wrong.returncode, 0, wrong.stdout + wrong.stderr)
        self.read_routes(False, 'collect_evidence', job=job, receipt=running)
        self.collect(job, running)
        self.probe(self.handoff('review', expected=1)[1])
        self.read_routes(False, 'collect_evidence')
        self.handoff('evidence-confirm')
        self.probe(self.handoff('review', expected=None)[1])
        initial, packet = self.read_routes(True, 'final_review')
        self.handoff('evidence-confirm')
        self.assertEqual(initial, self.read_routes(True, 'final_review')[0])

        old = self.review_file(packet)
        self.register('a', 'late-a')
        self.read_routes(False, 'collect_evidence', job='late-a')
        stale, verdict = self.handoff('verdict', '--review', str(old), expected=None)
        self.assertNotEqual(stale.returncode, 0, stale.stdout + stale.stderr)
        self.assertFalse(verdict.get('ready_for_approval', False))
        run = subprocess.run(self.recorder('a', 'late-a'), cwd=self.checkout, env=self.env,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.collect('late-a', self.latest_receipt('a'))
        self.handoff('evidence-confirm')
        self.probe(self.handoff('review', expected=None)[1])
        _, refreshed = self.read_routes(True, 'final_review')
        self.assertNotEqual(packet['incremental_evidence']['decision_basis_sha256'],
                            refreshed['incremental_evidence']['decision_basis_sha256'])
        stale, verdict = self.handoff('verdict', '--review', str(old), expected=None)
        self.assertNotEqual(stale.returncode, 0, stale.stdout + stale.stderr)
        self.assertFalse(verdict.get('ready_for_approval', False))
        _, current = self.read_routes(True, 'final_review')
        self.assertEqual(self.dependencies(current), {'a': 'changed', 'b': 'accepted'})
        self.assertEqual(self.latest_receipt('b'), baseline['b'])
        self.assertEqual((self.checkout / 'executed').read_text().splitlines().count('b'), 1)
        renewed = self.handoff('verdict', '--review', str(self.review_file(current)))[1]
        self.assertTrue(renewed['ready_for_approval'])

    def test_failure_repairs_and_interruption_requires_reconciliation(self):
        self.initial_proof()
        (self.checkout / 'input-a').write_text('fail')
        failure = self.run_gate('a', 'failure-a', expected=1)
        self.assertEqual(json.loads(failure.read_text())['exit_code'], 1)
        self.collect('failure-a', failure)
        self.handoff('evidence-confirm')
        self.read_routes(False, 'repair', job='failure-a', receipt=failure, job_state='failed')

        (self.checkout / 'input-a').write_text('interrupt')
        interruption = self.run_gate('a', 'interrupted-a', expected=143)
        self.assertEqual(json.loads(interruption.read_text())['status'], 'interrupted')
        self.read_routes(False, 'collect_evidence', job='interrupted-a', receipt=interruption, job_state='uncollected')
        pending, _ = self.handoff('evidence-confirm', expected=None)
        self.assertNotEqual(pending.returncode, 0, pending.stdout + pending.stderr)
        self.collect('interrupted-a', interruption)
        self.handoff('evidence-confirm')
        self.read_routes(False, 'resume_work', job='interrupted-a', receipt=interruption, job_state='interrupted')
        (self.checkout / 'input-a').write_text('pass')
        recovered = self.run_gate('a', 'rerun-a')
        self.collect('rerun-a', recovered)
        self.handoff('evidence-confirm')
        self.probe(self.handoff('review', expected=None)[1])
        self.read_routes(True, 'final_review')

    def test_verified_reuse_carries_unaffected_b_to_current_candidate(self):
        baseline = self.initial_proof()
        self.handoff('refresh', '--candidate', 'candidate-2')
        self.task['saved_candidate'] = self.task['candidate']
        (self.checkout / 'input-a').write_text('renewed proof')
        self.collect('current-a', self.run_gate('a', 'current-a'))

        self.register('b', 'reuse-b')
        result = subprocess.run(self.recorder('b', 'reuse-b', refresh=False), cwd=self.checkout, env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        reuse, = self.evidence.glob('reuse-*/reuse.json')
        self.collect('reuse-b', reuse)
        next(gate for gate in self.task['gates'] if gate['id'] == 'b')['reuse'] = str(reuse.relative_to(self.evidence))
        self.handoff('evidence-confirm')
        self.probe(self.handoff('review', expected=None)[1])
        _, packet = self.read_routes(True, 'final_review')
        self.assertEqual(self.dependencies(packet), {'a': 'changed', 'b': 'accepted'})
        observed = next(check for check in packet['checks'] if check['id'] == 'b')
        self.assertEqual(observed['status'], 'reused')
        self.assertEqual(Path(observed['receipt']), baseline['b'])
        self.assertEqual((self.checkout / 'executed').read_text().splitlines().count('b'), 1)

    def test_required_proof_and_non_gate_job_need_current_confirmation(self):
        proof = self.evidence / 'assertion-a.txt'
        proof.write_text('initial assertion')
        self.task['incremental'] = {'required_evidence': [{
            'reference': proof.name, 'sha256': hashlib.sha256(proof.read_bytes()).hexdigest(),
            'criteria': ['a'], 'phase': 'final',
        }]}
        self.initial_proof()

        job = 'assertion-a'
        self.handoff('evidence-register', '--job', job, '--evidence-name', 'Claim A assertion review',
                     '--owner', 'controller')
        self.read_routes(False, 'collect_evidence', job=job)
        previous = set(self.evidence.glob('check-*/run.json'))
        result = subprocess.run([sys.executable, '-B', str(SCRIPTS / 'capture_check.py'), '--job', job,
                                 '--evidence-dir', str(self.evidence), '--candidate', self.task['candidate'],
                                 '--scope', 'Record the independent assertion source', '--', sys.executable, '-B',
                                 '-c', 'from pathlib import Path; import sys; print(Path(sys.argv[1]).read_text())',
                                 str(proof)], cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt, = set(self.evidence.glob('check-*/run.json')) - previous
        self.read_routes(False, 'collect_evidence', job=job, receipt=receipt)
        self.collect(job, receipt)
        self.handoff('evidence-confirm')
        self.probe(self.handoff('review', expected=None)[1])
        self.read_routes(True, 'final_review')

        # A governing proof edit also invalidates confirmation without dispatch.
        proof.write_text('updated assertion')
        self.task['incremental']['required_evidence'][0]['sha256'] = hashlib.sha256(proof.read_bytes()).hexdigest()
        self.probe(self.handoff('review', '--prepare')[1])
        decision, _ = self.read_routes(False, 'collect_evidence')
        self.assertIn('confirmation_required', [row.get('state') for row in decision['blockers']])
        self.handoff('evidence-confirm')
        self.probe(self.handoff('review', expected=None)[1])
        _, packet = self.read_routes(True, 'final_review')
        self.assertEqual(self.dependencies(packet), {'a': 'changed', 'b': 'accepted'})


    def test_saved_flight_without_collection_keeps_current_proof(self):
        self.initial_proof(governing=False)
        self.assertEqual(self.handoff('resume')[1]['route'], 'final_review')
        self.assertTrue(self.handoff('review')[1]['ready_for_review'])

    def test_required_early_code_precedes_final_review(self):
        self.task['governing_evidence'] = True
        self.task['early_code_decision'] = {'candidate': self.task['candidate'], 'required': True,
                                            'reason': 'The fixture changes a shared review boundary.'}
        self.handoff('preflight')
        self.collect('cheap-a', self.run_gate('a', 'cheap-a'))
        self.handoff('evidence-confirm')
        _, code = self.handoff('code-review', expected=None)
        self.probe(code)
        code = self.handoff('code-review')[1]
        self.assertNotEqual(code['action'], 'blocked')
        self.assertFalse((self.evidence / 'gate-b.json').exists())
        self.read_routes(False, 'code_review')
        self.handoff('requests', '--review', str(self.review_file(code, role='CODE')))
        self.collect('final-b', self.run_gate('b', 'final-b'))
        self.handoff('evidence-confirm')
        self.probe(self.handoff('review', expected=None)[1])
        self.read_routes(True, 'final_review')


class InstalledCollectionInstructionsTests(unittest.TestCase):
    def test_installed_codex_and_claude_reach_collection(self):
        source = PRODUCT.resolve()
        installer = runpy.run_path(str(source / 'setup/install.py'))
        manifest = json.loads((source / 'setup/manifest.json').read_text())
        paths = {(row[0], row[1]) for row in manifest['files']}
        config = {'activation': 'opt-in'}
        guide = 'workflow/docs/development-workflow.md'
        destination = '.flightcheck/docs/development-workflow.md'
        skill = 'workflow/skills/flightcheck/SKILL.md'
        section = 'collect-governing-evidence-before-final-review'
        self.assertIn((guide, destination), paths)
        rendered = installer['render']((source / guide).read_bytes(), guide, destination, config).decode()
        heading = '## Collect governing evidence before final review'
        self.assertIn(heading, rendered, 'Installed guide has no governing evidence collection procedure')
        start = rendered.index(heading)
        body = rendered[start:rendered.index('\n## ', start + 1)]
        for command in ('evidence-register', 'evidence-collect', 'evidence-confirm'):
            self.assertIn('.flightcheck/scripts/handoff.py ' + command, body)
        self.assertIn('.flightcheck/scripts/capture_check.py', body)
        self.assertIn(('workflow/scripts/governing_evidence.py', '.flightcheck/scripts/governing_evidence.py'), paths)
        for helper in ('handoff.py', 'proof.py'):
            self.assertIn((f'workflow/scripts/{helper}', f'.flightcheck/scripts/{helper}'), paths)
        for client, location in (('codex', '.agents'), ('claude', '.claude')):
            with self.subTest(client=client):
                installed = f'{location}/skills/flightcheck/SKILL.md'
                self.assertIn((skill, installed), paths)
                block = installer['instruction_block'](client, config).decode()
                self.assertIn(destination, block)
                text = installer['render']((source / skill).read_bytes(), skill, installed, config).decode()
                self.assertIn(f'../../../{destination}#{section}', text)
