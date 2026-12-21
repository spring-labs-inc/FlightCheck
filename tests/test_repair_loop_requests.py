"""Witnesses for independently requested repair-loop checkpoint and freshness checks."""
import copy
import hashlib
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

    def copy_fixture(self):
        self.handoff('preflight', 0)
        self.pass_all()
        packet = self.ready_packet()
        # Deliberate formatting distinguishes exact retention from reserialization.
        report = self.evidence / 'reviewer-access.json'
        raw = (' \n' + json.dumps(json.loads(report.read_bytes()), indent=3) + '\n\n').encode()
        report.write_bytes(raw)
        packet = self.handoff('review', 0)
        retained = self.evidence / 'reviews' / ('access-' + hashlib.sha256(raw).hexdigest() + '.json')
        retained.parent.mkdir(exist_ok=True)
        review = self.review_file(packet, sufficient=('a', 'b'), findings=[self.blocker('c')])
        return retained, raw, review

    def injected_copy_verdict(self, review, retained, mode):
        # Exercise the actual public verdict command in a separate process. The
        # injection observes final-path visibility while a write is incomplete.
        events = self.root / 'copy-events.json'
        code = r"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import handoff
mode, destination, events = sys.argv[5], Path(sys.argv[6]), Path(sys.argv[7])
task_path = Path(sys.argv[2])
observed = {'attempts': [], 'during': [], 'guard_rejected': False, 'injected': False}
real_claim, real_verify = handoff.claim_checkpoint, handoff.verify_checkout
real_save = handoff.write_json
real_write, real_replace = Path.write_bytes, Path.replace
prepared = False
recovering = False
before = destination.read_bytes() if destination.exists() else None

def is_copy(path):
    return path.parent == destination.parent and path.name.startswith(('access-', '.access-'))

def claim(*args, **kwargs):
    global prepared
    result = real_claim(*args, **kwargs)
    prepared = True
    return result

def verify(*args, **kwargs):
    if prepared and mode == 'guard':
        observed['guard_rejected'] = True
        raise ValueError('Injected checkout rejection before retention')
    return real_verify(*args, **kwargs)

def write(path, data):
    global recovering
    if is_copy(path):
        observed['attempts'].append(str(path))
        if mode in ('interrupt', 'write-failure', 'recovery-stop-write'):
            real_write(path, data[:17])
            current = destination.read_bytes() if destination.exists() else None
            observed['during'].append(current == before)
            observed['injected'] = True
            recovering = True
            if mode == 'interrupt':
                raise KeyboardInterrupt('Injected during access copy write')
            raise OSError('Injected during access copy write')
    return real_write(path, data)

def replace(path, target):
    global recovering
    if is_copy(path) and Path(target) == destination and mode in ('publish-failure', 'recovery-stop-publish'):
        # The task reference must precede publication, so an interrupted process
        # cannot leave a final retained report unreferenced by its checkpoint.
        task = json.loads(task_path.read_bytes())
        observed['during'].append(task.get('review_checkpoint', {}).get('access', {}).get('reference')
                                  == 'reviews/' + destination.name and not destination.exists())
        observed['injected'] = True
        recovering = True
        raise OSError('Injected atomic publication failure')
    return real_replace(path, target)

def save(path, value):
    if mode == 'metadata-failure' and path == task_path and 'review_checkpoint' in value:
        observed['during'].append(not destination.exists())
        observed['injected'] = True
        raise OSError('Injected checkpoint metadata write failure')
    result = real_save(path, value)
    if recovering and path == task_path and mode.startswith('recovery-stop-'):
        observed['recovery_stopped'] = True
        observed['recovery_checkpoint_claims'] = value.get('review_checkpoint', {}).get('claims')
        real_write(events, json.dumps(observed).encode())
        # Immediate process termination bypasses Python recovery/finally. The
        # observer reads the next packet in a different process below.
        os._exit(88)
    return result

handoff.write_json = save
handoff.claim_checkpoint, handoff.verify_checkout = claim, verify
Path.write_bytes, Path.replace = write, replace
sys.argv = ['handoff.py', 'verdict', '--task', sys.argv[2], '--evidence-dir', sys.argv[3], '--review', sys.argv[4]]
try:
    handoff.main()
except BaseException as error:
    observed['error'] = type(error).__name__
finally:
    real_write(events, json.dumps(observed).encode())
"""
        self.manifest.write_text(json.dumps(self.task))
        result = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPTS), str(self.manifest),
                                 str(self.evidence), str(review), mode, str(retained), str(events)],
                                cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 88 if mode.startswith('recovery-stop-') else 0,
                         result.stdout + result.stderr)
        self.task = json.loads(self.manifest.read_text())
        observed = json.loads(events.read_text())
        observed['output'] = result.stdout + result.stderr
        return observed

    def assert_retained_process_review(self, review):
        raw = review.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        self.assertEqual((self.evidence / 'reviews' / (sha + '.json')).read_bytes(), raw)
        finding = json.loads(raw)['findings'][0]
        process = json.loads((self.evidence / 'process-findings.json').read_text())[finding['id']]
        self.assertEqual(process['review_sha256'], sha)
        self.assertEqual(process['spec'], finding)

    def test_access_copy_guard_before_retention(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                self.setUp()
                retained, raw, review = self.copy_fixture()
                if existing:
                    retained.write_bytes(raw)
                observed = self.injected_copy_verdict(review, retained, 'guard')
                self.assertTrue(observed['guard_rejected'])
                self.assertEqual(observed['attempts'], [], 'The guard must run before even staging the copy')
                self.assertNotIn('review_checkpoint', self.task)
                self.assertEqual(retained.read_bytes() if retained.exists() else None, raw if existing else None)
                self.assert_retained_process_review(review)

    def test_access_copy_atomic_interruption(self):
        for mode in ('interrupt', 'write-failure', 'metadata-failure', 'publish-failure'):
            with self.subTest(mode=mode):
                # A valid REVISE records its process finding even if the
                # checkpoint copy fails. Each trial needs its own current
                # review basis and independent retained evidence.
                self.setUp()
                retained, raw, review = self.copy_fixture()
                observed = self.injected_copy_verdict(review, retained, mode)
                self.assertTrue(observed['injected'], observed)
                self.assertTrue(observed['during'] and all(observed['during']), observed)
                self.assertFalse(retained.exists(), 'An interrupted first publication must not leave a retained orphan')
                self.assertEqual(list(retained.parent.glob('.access-*.tmp')), [])
                self.assertNotIn('review_checkpoint', self.task)
                self.assert_retained_process_review(review)
        # An uninterrupted control starts from an equivalent initial state.
        self.setUp()
        retained, raw, review = self.copy_fixture()
        self.handoff('verdict', 1, review)
        self.assertEqual(retained.read_bytes(), raw)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), self.task['review_checkpoint']['access']['sha256'])
        for mode in ('interrupt', 'write-failure', 'publish-failure'):
            with self.subTest(preexisting=mode):
                self.setUp()
                retained, raw, review = self.copy_fixture()
                retained.write_bytes(raw)
                observed = self.injected_copy_verdict(review, retained, mode)
                self.assertEqual(observed['attempts'], [], 'A complete identical copy needs no rewrite')
                self.assertEqual(retained.read_bytes(), raw)
                self.assertEqual(self.task['review_checkpoint']['access']['sha256'], hashlib.sha256(raw).hexdigest())
                self.assert_retained_process_review(review)

    def test_access_copy_existing_bytes_preserved(self):
        retained, raw, review = self.copy_fixture()
        retained.write_bytes(raw)
        self.handoff('verdict', 1, review)
        original = copy.deepcopy(self.task)
        self.assertEqual(retained.read_bytes(), raw)
        self.assertEqual(self.states(self.handoff('review')), {'a': 'accepted', 'b': 'accepted', 'c': 'reopened'})
        for mismatch in ('digest', 'session', 'basis'):
            with self.subTest(mismatch=mismatch):
                self.task = copy.deepcopy(original)
                if mismatch == 'digest':
                    retained.write_bytes(raw + b' ')
                elif mismatch == 'session':
                    self.task['review_checkpoint']['access']['session'] = 'wrong-session'
                else:
                    self.task['review_checkpoint']['incremental_context']['decision_basis_sha256'] = '0' * 64
                packet = self.handoff('review')
                self.assertTrue(any(item.startswith('incremental claim checkpoint:') for item in packet['blockers']))
                self.assertNotIn('accepted', self.states(packet).values())
                if mismatch == 'digest':
                    retained.write_bytes(raw)
                self.assertEqual(retained.read_bytes(), raw)
        self.task = original
        self.assertEqual(self.states(self.handoff('review'))['a'], 'accepted')

    def test_failed_checkpoint_replacement_retires_stale_reuse(self):
        for mode in ('write-failure', 'publish-failure', 'success'):
            with self.subTest(mode=mode):
                # Each trial has an independent old checkpoint and obligation ledger.
                self.setUp()
                old_copy, old_raw, old_review = self.copy_fixture()
                self.handoff('verdict', 1, old_review)
                self.assertEqual(self.task['review_checkpoint']['claims'], ['a', 'b'])
                packet = self.ready_packet()
                new_raw = (self.evidence / 'reviewer-access.json').read_bytes()
                new_copy = old_copy.parent / ('access-' + hashlib.sha256(new_raw).hexdigest() + '.json')
                self.assertNotEqual(old_copy, new_copy)
                review = self.review_file(packet, sufficient=('a',),
                    findings=[self.blocker('c', kind='functional', ident='replacement-defect-c')])
                review_sha = hashlib.sha256(review.read_bytes()).hexdigest()
                if mode == 'success':
                    result = self.handoff('verdict', 1, review)
                    self.assertFalse(result['ready_for_approval'])
                    self.assertEqual(self.task['review_checkpoint']['claims'], ['a'])
                    self.assertEqual(new_copy.read_bytes(), new_raw)
                else:
                    observed = self.injected_copy_verdict(review, new_copy, mode)
                    self.assertTrue(observed['injected'], observed)
                    self.assertFalse(new_copy.exists())
                    self.assertNotIn('review_validation', self.task)
                self.assertEqual(old_copy.read_bytes(), old_raw)
                self.assertEqual((old_copy.parent / (review_sha + '.json')).read_bytes(), review.read_bytes())
                ledger = json.loads((self.evidence / 'review-obligations.json').read_text())
                finding = ledger['findings']['replacement-defect-c']
                self.assertEqual(finding['review_sha256'], review_sha)
                self.assertEqual(finding['spec']['dependency_ids'], ['criterion-c'])
                later = self.handoff('review')
                self.assertNotEqual(self.states(later)['b'], 'accepted',
                    'The newer review marked unchanged b insufficient; a copy failure must not revive its older acceptance')
                self.assertIn('regression:replacement-defect-c', later['blockers'])
                if mode == 'success':
                    self.assertEqual(self.states(later)['a'], 'accepted')

    def test_failed_checkpoint_recovery_interruption(self):
        for mode in ('recovery-stop-write', 'recovery-stop-publish'):
            with self.subTest(mode=mode):
                self.setUp()
                old_copy, old_raw, old_review = self.copy_fixture()
                self.handoff('verdict', 1, old_review)
                packet = self.ready_packet()
                new_raw = (self.evidence / 'reviewer-access.json').read_bytes()
                new_copy = old_copy.parent / ('access-' + hashlib.sha256(new_raw).hexdigest() + '.json')
                self.assertNotEqual(old_copy, new_copy)
                review = self.review_file(packet, sufficient=('a',), findings=[self.blocker(
                    'c', kind='functional', ident='interrupted-replacement-defect-c')])
                review_sha = hashlib.sha256(review.read_bytes()).hexdigest()
                observed = self.injected_copy_verdict(review, new_copy, mode)
                self.assertTrue(observed['injected'] and observed['recovery_stopped'], observed)
                self.assertEqual(old_copy.read_bytes(), old_raw)
                self.assertFalse(new_copy.exists())
                self.assertNotIn('review_validation', self.task)
                self.assertEqual((old_copy.parent / (review_sha + '.json')).read_bytes(), review.read_bytes())
                ledger = json.loads((self.evidence / 'review-obligations.json').read_text())
                finding = ledger['findings']['interrupted-replacement-defect-c']
                self.assertEqual(finding['review_sha256'], review_sha)
                self.assertEqual(finding['spec']['dependency_ids'], ['criterion-c'])
                # Do not rewrite/reset the task before the independent reader.
                result = subprocess.run([sys.executable, '-B', str(SCRIPTS / 'handoff.py'), 'review',
                    '--task', str(self.manifest), '--evidence-dir', str(self.evidence)],
                    cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                later = json.loads(result.stdout)
                self.assertNotEqual(self.states(later)['b'], 'accepted',
                    'The first durable recovery write must not expose superseded old acceptance')
                self.assertIn('regression:interrupted-replacement-defect-c', later['blockers'])

    def test_stop_after_native_review_recording(self):
        for writer, cache in (('verdict', 'normal'), ('verdict', 'corrupt'),
                              ('requests', 'normal'), ('requests', 'corrupt')):
            with self.subTest(writer=writer, cache=cache):
                self.setUp()
                old_copy, old_raw, old_review = self.copy_fixture()
                self.handoff('verdict', 1, old_review)
                packet = self.ready_packet()
                new_raw = (self.evidence / 'reviewer-access.json').read_bytes()
                new_copy = old_copy.parent / ('access-' + hashlib.sha256(new_raw).hexdigest() + '.json')
                self.assertNotEqual(old_copy, new_copy)
                review = self.review_file(packet, sufficient=('a',), findings=[self.blocker(
                    'c', kind='functional', ident='recorded-revise-defect-c')])
                review_sha = hashlib.sha256(review.read_bytes()).hexdigest()
                cached = self.evidence / 'responses' / (review_sha + '.json')
                self.assertFalse(cached.exists())
                cached_raw = b' \n\t{"cached": ' if cache == 'corrupt' else review.read_bytes()
                if cache == 'corrupt':
                    # A corrupt optional response representation must neither
                    # replace validated incoming data nor be silently repaired.
                    cached.write_bytes(cached_raw)
                events = self.root / 'record-review-events.json'
                code = r"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import handoff
real_record = handoff.record_review
events = Path(sys.argv[5])
def record(*args, **kwargs):
    result = real_record(*args, **kwargs)
    events.write_text(json.dumps({'record_review_returned': True}))
    # Terminate at the earliest durable native/ledger boundary, before the
    # public caller can process a replacement or run exception recovery.
    os._exit(89)
handoff.record_review = record
sys.argv = ['handoff.py', sys.argv[6], '--task', sys.argv[2],
            '--evidence-dir', sys.argv[3], '--review', sys.argv[4]]
handoff.main()
"""
                self.manifest.write_text(json.dumps(self.task))
                result = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPTS),
                    str(self.manifest), str(self.evidence), str(review), str(events), writer],
                    cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 89, result.stdout + result.stderr)
                self.assertTrue(json.loads(events.read_text())['record_review_returned'])
                self.assertEqual(cached.read_bytes(), cached_raw)
                self.assertEqual((old_copy.parent / (review_sha + '.json')).read_bytes(), review.read_bytes())
                ledger = json.loads((self.evidence / 'review-obligations.json').read_text())
                finding = ledger['findings']['recorded-revise-defect-c']
                self.assertEqual(finding['review_sha256'], review_sha)
                self.assertEqual(finding['spec']['dependency_ids'], ['criterion-c'])
                self.assertEqual(old_copy.read_bytes(), old_raw)
                self.assertFalse(new_copy.exists())
                self.assertNotIn('review_validation', json.loads(self.manifest.read_text()))
                # Read the interrupted process's exact persisted state without
                # the fixture helper writing its in-memory task back first.
                reader = subprocess.run([sys.executable, '-B', str(SCRIPTS / 'handoff.py'),
                    'review', '--task', str(self.manifest), '--evidence-dir', str(self.evidence)],
                    cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=60)
                self.assertEqual(reader.returncode, 1, reader.stdout + reader.stderr)
                later = json.loads(reader.stdout)
                self.assertNotEqual(self.states(later)['b'], 'accepted',
                    'A durably recorded newer REVISE must immediately retire older acceptance')
                self.assertIn('regression:recorded-revise-defect-c', later['blockers'])

    def test_approving_requests_then_verdict_preserves_basis(self):
        for verdict in ('APPROVE', 'APPROVE_WITH_NITS', 'APPROVE_WITH_OBSERVATIONS'):
            with self.subTest(verdict=verdict):
                self.setUp()
                self.handoff('preflight', 0)
                self.pass_all()
                findings = [] if verdict == 'APPROVE' else [self.blocker('c', kind='process',
                    severity='NIT' if verdict == 'APPROVE_WITH_NITS' else 'CONCERN', ident='approved-note')]
                if verdict == 'APPROVE_WITH_OBSERVATIONS':
                    observations = {'findings': findings, 'regression_exceptions': []}
                    self.task['observation_approval'] = 'observations.json'
                    (self.evidence / 'observations.json').write_text(json.dumps({
                        'candidate': self.task['candidate'], 'authority': 'owner', 'accepted': True,
                        'observations_sha256': hashlib.sha256(json.dumps(observations, sort_keys=True).encode()).hexdigest(),
                        'source': 'Synthetic owner instruction', 'reason': 'Accept this fixture observation'}))
                packet = self.ready_packet()
                review = self.review_file(packet, findings=findings, verdict=verdict)
                self.handoff('requests', 0, review)
                self.assertNotIn('review_superseded', self.task)
                self.assertEqual(self.handoff('review', 0)['incremental_evidence']['decision_basis_sha256'],
                                 packet['incremental_evidence']['decision_basis_sha256'])
                result = self.handoff('verdict', 0, review)
                self.assertTrue(result['ready_for_approval'])
                self.assertEqual(self.task['review_validation']['verdict'], verdict)

    def test_rejected_native_response_exact_retention(self):
        for writer in ('requests', 'verdict'):
            with self.subTest(writer=writer):
                self.setUp()
                old_copy, old_raw, old_review = self.copy_fixture()
                self.handoff('verdict', 1, old_review)
                original_ledger = (self.evidence / 'review-obligations.json').read_bytes()
                original_copies = {path.name: path.read_bytes()
                                   for path in old_copy.parent.glob('access-*.json')}
                # Deliberately truncated, with distinct noncanonical whitespace
                # for each public writer. Rejected originals must not be lost.
                raw = (b' \n\t{ "role" : "EVIDENCE",\n "verdict": "REVISE", '
                       + (b'\t  ' if writer == 'requests' else b' \t\t') + b'\n')
                review = self.evidence / 'truncated-native-review.json'
                review.write_bytes(raw)
                self.handoff(writer, 2, review)
                self.assertNotIn('review_validation', self.task)
                self.assertEqual((self.evidence / 'review-obligations.json').read_bytes(), original_ledger)
                self.assertEqual(old_copy.read_bytes(), old_raw)
                self.assertEqual({path.name: path.read_bytes()
                                  for path in old_copy.parent.glob('access-*.json')}, original_copies)
                retained = self.evidence / 'responses' / (hashlib.sha256(raw).hexdigest() + '.json')
                self.assertTrue(retained.is_file(), 'The malformed native response must be retained before parsing')
                self.assertEqual(retained.read_bytes(), raw)

    def test_stale_requests_preserves_valid_checkpoint(self):
        old_copy, old_raw, old_review = self.copy_fixture()
        self.handoff('verdict', 1, old_review)
        original_checkpoint = copy.deepcopy(self.task['review_checkpoint'])
        packet = self.ready_packet()
        original_ledger = (self.evidence / 'review-obligations.json').read_bytes()
        original_copies = {path.name: path.read_bytes()
                           for path in old_copy.parent.glob('access-*.json')}
        review = self.review_file(packet, sufficient=('a',), findings=[self.blocker(
            'c', kind='functional', ident='rejected-stale-defect-c')], decision_basis_sha256='0' * 64)
        raw = review.read_bytes()
        self.handoff('requests', 2, review)
        self.assertEqual((self.evidence / 'responses' / (hashlib.sha256(raw).hexdigest() + '.json')).read_bytes(), raw)
        self.assertEqual((self.evidence / 'review-obligations.json').read_bytes(), original_ledger)
        self.assertEqual(old_copy.read_bytes(), old_raw)
        self.assertEqual({path.name: path.read_bytes()
                          for path in old_copy.parent.glob('access-*.json')}, original_copies)
        self.assertNotIn('review_validation', self.task)
        # Inspect the rejected caller's exact persisted state in a fresh public
        # process, without resetting its checkpoint from fixture memory.
        reader = subprocess.run([sys.executable, '-B', str(SCRIPTS / 'handoff.py'), 'review',
            '--task', str(self.manifest), '--evidence-dir', str(self.evidence)],
            cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertIn(reader.returncode, (0, 1), reader.stdout + reader.stderr)
        later = json.loads(reader.stdout)
        self.assertEqual(self.states(later), {'a': 'accepted', 'b': 'accepted', 'c': 'reopened'},
                         'A rejected stale requests response must preserve valid prior reuse')
        self.assertEqual(self.task['review_checkpoint'], original_checkpoint)
        self.assertNotIn('review_superseded', self.task)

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
