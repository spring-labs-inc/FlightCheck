"""CODE T-150-03/05/07: durable release, recovery and audit boundaries.

Only fixture helpers are inherited. Every test observes real Registry publication
and disposable Git state; no live client or contributor Registry is involved.
"""
import builtins
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
import unittest
from unittest.mock import patch

from deferred_disposition_cases import DeferredDispositionCases
from checkout_guard_cases import PRODUCT


class DeferredBoundaryRequestTests(DeferredDispositionCases, unittest.TestCase):
    def reload_registry(self):
        self.registry = self.associations.Registry(self.registry.directory)
        return self.registry.get('fixture')

    def release(self, reference='Boundary-tested owner release'):
        return self.guard.release(self.registry, 'fixture', reference, policy=self.policy,
            control_checkout=self.root, client_state=self.client_state, preservation=self.saved_assets)

    def assert_unknown(self, record, original):
        item = next(x for x in record['cleanup']['inventory'] if x['id'] == 'unknown-B')
        self.assertEqual(item, original)
        obligations = self.associations.retained_artifacts(record)
        pending = next(x for x in obligations if x['id'] == original['id'])
        self.assertEqual(pending['operation_state'], 'unknown')
        self.assertEqual(pending['reservations'], original['reservations'])
        for ref in original['reservations']['refs']:
            self.assertTrue(self.associations.reservation_conflicts(record, ref=ref))
        for name in original['reservations']['names']:
            self.assertTrue(self.associations.reservation_conflicts(record, name=name))
        self.assertFalse(any(x.get('event') == 'native_ack' and x.get('state') == 'removed'
                             for x in record['cleanup']['operations']))

    def retain_unknown(self, decision):
        record = self.registry.get('fixture')
        unknown = copy.deepcopy(next(x for x in record['cleanup']['inventory'] if x['id'] == 'unknown-B'))
        retained = copy.deepcopy(decision)
        retained.update(kind='deferred-disposition', reference='Owner retains exact unknown B pending maintenance',
                        retention=DeferredDispositionCases.policy())
        retained['artifacts'] = [{'id': unknown['id'], 'identity': unknown['identity'],
            'expected_oid': self.head, 'reservations': unknown['reservations']}]
        self.life.amend_owner(self.root, self.registry, 'fixture', retained)
        return unknown

    @contextlib.contextmanager
    def publication(self, predicate, side, observations):
        """Interrupt a real Registry replace on either side of atomic visibility."""
        replace = os.replace
        fired = []
        def boundary(source, destination, *args, **kwargs):
            if Path(destination) != self.registry.path:
                return replace(source, destination, *args, **kwargs)
            payload = json.loads(Path(source).read_bytes())
            record = next(x for x in payload['records'] if x['flight'] == 'fixture')
            selected = predicate(record) and not fired
            if selected and side == 'before':
                fired.append(True)
                observations.append(self.registry.get('fixture'))
                raise OSError('Fixture interruption before durable publication')
            outcome = replace(source, destination, *args, **kwargs)
            observations.append(self.registry.get('fixture'))
            if selected and side == 'after':
                fired.append(True)
                raise OSError('Fixture interruption after durable publication')
            return outcome
        with patch.object(self.associations.os, 'replace', side_effect=boundary):
            yield fired

    def test_request03_first_durable_release_prerequisites(self):
        defects = ('source_acceptance', 'helper_runtime', 'card_history', 'private_preservation',
                   'delivery_authority', 'integration', 'inventory_artifact', None)
        self.extra_unknown = True
        try:
            for defect in defects:
                self.deferred = DeferredDispositionCases.policy()
                with self.subTest(defect=defect), self.world():
                    proof = self.handoff()
                    self.client_state.update(handoff=proof, reference='Observed primary ownership')
                    # Preserve a genuine native failure, not an invented unknown
                    # result; the independent unknown B is already scoped.
                    self.apply(self.plan(), native_cleanup=lambda request: dict(request, success=False,
                        reason='Fixture owning primary native protection'))
                    before = self.registry.get('fixture')
                    native = copy.deepcopy([x for x in before['cleanup']['operations'] if x.get('event') == 'native_ack'])
                    self.assertTrue(native)
                    self.client_state['primary_checkout'] = str(self.source)
                    if defect in proof:
                        self.client_state['handoff'] = copy.deepcopy(proof)
                        self.client_state['handoff'].pop(defect)
                    elif defect == 'delivery_authority':
                        record = copy.deepcopy(before)
                        record['grants']['cleanup'][0]['authority'] = 'unapproved-caller'
                        record['grant_reference'] = 'Fixture malformed authority negative control'
                        self.registry.save(record, expected_revision=self.registry.read()['revision'])
                    elif defect == 'integration':
                        self.git(self.root, 'push', '--quiet', 'origin', self.base + ':refs/heads/trunk', '--force')
                    elif defect == 'inventory_artifact':
                        # Corrupted durable input cannot erase the original frozen
                        # inventory. A normal Registry save would reject this edit.
                        intact = self.registry.read()
                        corrupted = copy.deepcopy(before)
                        corrupted['cleanup']['inventory'] = [x for x in corrupted['cleanup']['inventory'] if x['id'] != 'unknown-B']
                        with self.assertRaises(ValueError):
                            self.registry.save(corrupted, expected_revision=intact['revision'])
                        self.assertEqual(self.registry.read(), intact)
                        raw = json.loads(self.registry.path.read_bytes())
                        record = next(x for x in raw['records'] if x['flight'] == 'fixture')
                        record['cleanup']['inventory'] = [x for x in record['cleanup']['inventory'] if x['id'] != 'unknown-B']
                        self.registry.path.write_bytes(self.associations.encoded(raw))
                    observed = []
                    replace = os.replace
                    def first_closed(source, destination, *args, **kwargs):
                        value = replace(source, destination, *args, **kwargs)
                        if Path(destination) == self.registry.path:
                            record = self.registry.get('fixture')
                            if record['lifecycle']['state'] == 'closed':
                                observed.append(copy.deepcopy(record))
                                closure = record['cleanup']['closure']
                                self.assertTrue(closure['disposition_complete'])
                                self.assertFalse(closure['cleanup_complete'])
                                self.assertEqual(closure['accountable_handoff'], proof)
                                self.assertEqual({x['id'] for x in closure['artifacts']},
                                                 {x['id'] for x in before['cleanup']['inventory']})
                                for row in closure['artifacts']:
                                    original = next(x for x in before['cleanup']['inventory'] if x['id'] == row['id'])
                                    self.assertEqual((row['kind'], row['identity']), (original['kind'], original['identity']))
                                    self.assertEqual(row['owner'], {'flight': 'fixture', 'client': 'codex'})
                                    self.assertIn(row['operation_state'], ('failed', 'unknown', 'blocked', 'removed', 'already_absent'))
                                    if row['disposition'] == 'retained_accepted':
                                        self.assertTrue(row['reservations'])
                                        self.assertTrue(row['reason'])
                                        self.assertEqual(row['responsible'], 'Fixture owner')
                                        self.assertIn(row['identity'], row['next_action'])
                                        self.assertTrue(row['policy_reference'])
                                self.assertEqual([x for x in record['cleanup']['operations'] if x.get('event') == 'native_ack'], native)
                        return value
                    with patch.object(self.associations.os, 'replace', side_effect=first_closed):
                        if defect:
                            with self.assertRaises((ValueError, OSError)):
                                self.release()
                        else:
                            released = self.release()
                            self.assertEqual(released['record']['lifecycle']['state'], 'closed')
                    current = json.loads(self.registry.path.read_bytes())
                    current = next(x for x in current['records'] if x['flight'] == 'fixture')
                    self.assertTrue(self.source.exists())
                    if defect:
                        self.assertEqual(current['lifecycle']['state'], 'active')
                        self.assertEqual(observed, [])
                        self.assertFalse(any(x.get('action') == 'release' for x in current['checkout_guard']['history']))
                    else:
                        self.assertEqual(len(observed), 1)
                        self.assertEqual(len([x for x in current['checkout_guard']['history'] if x.get('action') == 'release']), 1)
                        self.assert_unknown(current, next(x for x in before['cleanup']['inventory'] if x['id'] == 'unknown-B'))
        finally:
            self.deferred = None
            self.extra_unknown = False

    def test_request05_mixed_publication_prefixes_reload_and_retry(self):
        self.extra_unknown = True
        try:
            for stage in ('manual', 'release'):
                for side in ('before', 'after'):
                    with self.subTest(stage=stage, side=side), self.world():
                        decision, result, _ = self.manual_fixture(scope_local_ref=True)
                        unknown = self.retain_unknown(decision)
                        initial = self.registry.get('fixture')
                        original_operations = copy.deepcopy(initial['cleanup']['operations'])
                        prefixes = []
                        predicate = (lambda r: any(x.get('event') == 'owner_manual' for x in r['cleanup']['operations'])) if stage == 'manual' else (lambda r: r['lifecycle']['state'] == 'closed')
                        if stage == 'release':
                            self.reconcile(result)
                        def action():
                            return self.reconcile(result) if stage == 'manual' else self.release()
                        with self.publication(predicate, side, prefixes) as fired:
                            with self.assertRaises(OSError):
                                action()
                        self.assertTrue(fired)
                        record = self.reload_registry()
                        prefixes.append(copy.deepcopy(record))
                        for prefix in prefixes:
                            self.assert_unknown(prefix, unknown)
                            self.assertEqual(prefix['cleanup']['operations'][:len(original_operations)], original_operations)
                            manual = [x for x in prefix['cleanup']['operations'] if x.get('event') == 'owner_manual']
                            if prefix['lifecycle']['state'] == 'closed':
                                self.assertEqual(len(manual), len(decision['artifacts']))
                                self.assertTrue(prefix['cleanup']['closure']['disposition_complete'])
                                self.assertEqual(len([x for x in prefix['checkout_guard']['history'] if x.get('action') == 'release']), 1)
                            if stage == 'manual' and side == 'before':
                                self.assertEqual(manual, [])
                                self.assertEqual(prefix['lifecycle']['state'], 'active')
                        # Observe every retry publication too. No cleanup operation
                        # may be dispatched by either reconciliation or release.
                        with self.publication(lambda r: False, 'before', prefixes), patch.object(self.life, '_git', wraps=self.life._git) as commands:
                            self.reconcile(result)
                            self.release()
                            self.reload_registry()
                            self.reconcile(result)
                            self.release()
                        self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'worktree', 'prune', 'fetch')
                                             for call in commands.call_args_list))
                        final = self.reload_registry()
                        for prefix in prefixes:
                            self.assert_unknown(prefix, unknown)
                            self.assertEqual(prefix['cleanup']['operations'][:len(original_operations)], original_operations)
                            if prefix['lifecycle']['state'] == 'closed':
                                published_manual = [x for x in prefix['cleanup']['operations'] if x.get('event') == 'owner_manual']
                                self.assertEqual(len(published_manual), len(decision['artifacts']))
                                self.assertTrue(all(x['result'] == result for x in published_manual))
                                self.assertEqual(len([x for x in prefix['checkout_guard']['history'] if x.get('action') == 'release']), 1)
                        self.assert_unknown(final, unknown)
                        self.assertEqual(final['cleanup']['operations'][:len(original_operations)], original_operations)
                        manual = [x for x in final['cleanup']['operations'] if x.get('event') == 'owner_manual']
                        self.assertEqual(len(manual), len(decision['artifacts']))
                        self.assertEqual(len({x['operation_id'] for x in manual}), len(manual))
                        self.assertEqual(len(final['cleanup']['owner_amendments']), 2)
                        self.assertEqual(len([x for x in final['checkout_guard']['history'] if x.get('action') == 'release']), 1)
                        self.assertFalse(self.associations.reservation_conflicts(final, path=str(self.source)))
        finally:
            self.extra_unknown = False

    def test_request05_invalid_absence_release_preserves_reservations(self):
        self.extra_unknown = True
        try:
            for defect in ('provenance', 'archive', 'reappeared', 'moved', 'changed-ref', 'unknown'):
                with self.subTest(defect=defect), self.world():
                    decision, result, _ = self.manual_fixture(scope_local_ref=True)
                    unknown = self.retain_unknown(decision)
                    if defect == 'provenance':
                        result['observation'] = self.evidence('wrong-owner.json', {'removed_by_owner': True})
                    elif defect == 'archive':
                        Path(result['recovery']['archive']['reference']).write_bytes(b'Invalid recovery archive')
                    elif defect == 'reappeared':
                        self.source.mkdir()
                    elif defect == 'moved':
                        self.git(self.root, 'worktree', 'add', '-q', '-b', self.topic,
                                 str(self.area / 'moved-original'), self.head)
                    elif defect == 'changed-ref':
                        self.git(self.root, 'update-ref', 'refs/heads/' + self.topic, self.base)
                    else:
                        record = self.registry.get('fixture')
                        prior = next(x for x in reversed(record['cleanup']['operations']) if x.get('event') == 'native_ack')
                        event = copy.deepcopy(prior); event.update(state='unknown', operation_state='unknown')
                        record['cleanup']['operations'].append(event)
                        self.registry.save(record, expected_revision=self.registry.read()['revision'])
                    snapshot = self.registry.read()
                    with self.assertRaises((ValueError, OSError)):
                        self.reconcile(result)
                    with self.assertRaises((ValueError, OSError)):
                        self.release()
                    current = self.reload_registry()
                    self.assertEqual(self.registry.read(), snapshot)
                    self.assertEqual(current['lifecycle']['state'], 'active')
                    self.assert_unknown(current, unknown)
                    original = next(x for x in snapshot['records'] if x['flight'] == 'fixture')
                    self.assertEqual(current['checkout'], original['checkout'])
        finally:
            self.extra_unknown = False

    def deferred_primary_record(self):
        """A second real native primary handoff, not a fabricated audit row."""
        path = self.worktree(self.area / 'deferred-primary', 'deferred-topic')
        self.git(path, 'reset', '--hard', self.head)
        self.deferred = DeferredDispositionCases.policy()
        try:
            record = self.record(path)
        finally:
            self.deferred = None
        record.update(flight='deferred-flight', task='deferred-flight', card='deferred-flight', issues=[998], pull_requests=[182])
        record['checkout'].update(commit=self.head, kind='disposable-temporary')
        inventory = [{'id': 'deferred-primary', 'kind': 'worktree', 'identity': str(path),
                      'owned_ignored_prefixes': ['.flightcheck/project.json']}]
        reference = 'Owner approves separately scoped deferred primary handoff'
        record['grants']['cleanup'] = [{'authority': 'owner', 'reference': reference, 'inventory': inventory}]
        self.guard.adopt(path, self.registry, record, base=self.base, client_observation=self.observation,
                         decision={'reference': reference, 'dependent_flight': True}, policy=self.policy)
        self.life.register_cleanup(self.root, self.registry, 'deferred-flight', inventory=inventory, reference=reference)
        source = path / '.flightcheck/project.json'
        copies = self.area / 'deferred-preserved'; copies.mkdir(mode=0o700)
        target = copies / 'configuration.json'; shutil.copyfile(source, target)
        mode = stat.S_IMODE(source.stat().st_mode); target.chmod(mode)
        item = {'path': '.flightcheck/project.json', 'sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                'mode': mode, 'copy': str(target)}
        producer = self.evidence('deferred-producer.json', {'schema': 1, 'kind': 'generated-private-assets',
            'flight': 'deferred-flight', 'checkout': str(path), 'reference': reference,
            'source': 'Explicit fixture configured private file',
            'files': [{k: item[k] for k in ('path', 'sha256', 'mode')}]})
        preservation = {'flight': 'deferred-flight', 'checkout': str(path), 'producer': producer, 'files': [item]}
        accepted = self.evidence('deferred-accepted.json', {'accepted': True, 'source_head': self.head,
            'reference': reference, 'evidence': [self.evidence('deferred-review.json', {'accepted': True})]})
        handoff = {'flight': 'deferred-flight', 'source_head': self.head, 'source_acceptance': accepted}
        for kind in ('helper_runtime', 'card_history', 'private_preservation'):
            content = self.evidence('deferred-' + kind + '-bytes.json', {'preserved': kind})
            handoff[kind] = self.evidence('deferred-' + kind + '.json', {'schema': 1, 'kind': kind,
                'flight': 'deferred-flight', 'verified': True, 'files': [content]})
        client = {'client': 'codex', 'available': True, 'safely_left': False, 'primary_checkout': str(path),
                  'reference': 'Fixture actual primary observation', 'handoff': handoff}
        delivery = dict(self.delivery, pull_request=182)
        with patch.object(self.guard, '_gh', return_value=delivery):
            released = self.guard.release(self.registry, 'deferred-flight', reference, control_checkout=self.root,
                policy=self.policy, client_state=client, preservation=preservation)
        row = released['record']['cleanup']['closure']['artifacts'][0]
        self.assertEqual(row['reason_code'], 'deferred_primary')
        self.assertEqual(row['disposition'], 'retained_accepted')
        self.assertTrue(path.exists())
        return path

    @contextlib.contextmanager
    def audit_trace(self, audit):
        """Record attempted mutations, including ones a caller might catch/revert."""
        attempts, commands = [], []
        report_parent = Path(self.env['TMPDIR']).resolve()
        directory_fds = {}
        run, popen, opened, io_opened, os_opened = subprocess.run, subprocess.Popen, builtins.open, io.open, os.open
        assessor_codes = {
            "import sys,json;sys.path.insert(0,sys.argv[1]);from checkout_guard import resolve_policy;"
            "print(json.dumps(resolve_policy(sys.argv[2],sys.argv[3],branch_names=json.loads(sys.argv[4]))))",
            "import sys,json;sys.path.insert(0,sys.argv[1]);from flight_lifecycle import integration_status;"
            "print(json.dumps(integration_status(sys.argv[2],sys.argv[3],sys.argv[4],"
            "delivery=json.loads(sys.argv[5]),remote_observation=json.loads(sys.argv[6]))))"}
        runtime_assessor = (
            "import sys,json;sys.path.insert(0,sys.argv[1]);from flight_lifecycle import runtime_inventory;"
            "print(json.dumps(runtime_inventory(sys.argv[2],sys.argv[3],sys.argv[4])))")
        runtime_flights = {record['flight'] for record in self.registry.read()['records']}
        def bounded_assessor(argv):
            if (argv[:4] != [sys.executable, '-I', '-B', '-c'] or len(argv) < 6
                    or argv[5] != str(PRODUCT / 'workflow/scripts')):
                return False
            if argv[4] == runtime_assessor:
                return (len(argv) == 9 and argv[6:8] == [str(self.root), str(self.registry.directory)]
                        and argv[8] in runtime_flights)
            return argv[4] in assessor_codes
        def dispatch(argv, *args, **kwargs):
            argv = list(map(str, argv)); commands.append(argv)
            helper = str(PRODUCT / 'workflow/scripts/repository_audit.py')
            if argv[:3] == [sys.executable, '-B', helper]:
                # The public installer actually dispatches this pinned child.
                # Run only that exact body in-process so all transient mutation
                # spies cover it too; this is adapter coverage, not OS isolation.
                with contextlib.redirect_stdout(io.StringIO()) as captured, patch.object(sys, 'argv', [helper, *argv[3:]]):
                    try:
                        runpy.run_path(helper, run_name='__main__')
                    except SystemExit as stopped:
                        status = stopped.code
                    else:
                        status = 0
                text = captured.getvalue()
                if kwargs.get('capture_output'):
                    return subprocess.CompletedProcess(argv, status, text, '')
                sys.stdout.write(text)
                return subprocess.CompletedProcess(argv, status)
            executable = Path(argv[0]).name
            if executable not in ('git', 'gh') and not executable.startswith('python'):
                attempts.append(('unexpected executable', argv)); raise AssertionError('Configured/client/check execution attempted by audit')
            forbidden = {'fetch', 'prune', 'push', 'update-ref', 'switch', 'checkout', 'archive', 'remove', 'stash', 'commit'}
            if set(argv) & forbidden or any(x.startswith('--output=') or x == '--output' for x in argv):
                attempts.append(('subprocess', argv)); raise AssertionError('Forbidden audit dispatch')
            if Path(argv[0]).name == 'gh':
                if 'api' not in argv or '--method' not in argv or argv[argv.index('--method') + 1] != 'GET':
                    attempts.append(('provider', argv)); raise AssertionError('Forbidden audit provider method')
            if Path(argv[0]).name.startswith('python'):
                self.assertTrue(bounded_assessor(argv), 'Audit may execute only exact bounded read-only assessors: ' + repr(argv))
            return run(argv, *args, **kwargs)
        def mutation(name):
            def denied(*args, **kwargs):
                attempts.append((name, str(args))); raise AssertionError('Audit mutation interface: ' + name)
            return denied
        def resolved_output(path, kwargs=None):
            if isinstance(path, int):
                return None
            path = Path(path)
            if not path.is_absolute() and kwargs and kwargs.get('dir_fd') in directory_fds:
                path = directory_fds[kwargs['dir_fd']] / path
            return path.resolve()
        def owned_report_path(path, kwargs=None):
            value = resolved_output(path, kwargs)
            return value is not None and report_parent in value.parents
        def file_open(original):
            def read_only(file, mode='r', *args, **kwargs):
                if any(flag in mode for flag in 'wax+') and not owned_report_path(file):
                    return mutation('file write')(file, mode)
                return original(file, mode, *args, **kwargs)
            return read_only
        def descriptor_open(path, flags, *args, **kwargs):
            if path == os.devnull:
                return os_opened(path, flags, *args, **kwargs)
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND) and not owned_report_path(path, kwargs):
                return mutation('descriptor write')(path, flags)
            descriptor = os_opened(path, flags, *args, **kwargs)
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                directory_fds[descriptor] = resolved_output(path, kwargs)
            else:
                directory_fds.pop(descriptor, None)
            return descriptor
        def report_operation(name, original):
            def restricted(*args, **kwargs):
                paths = args[:2] if name in ('replace', 'rename') else args[:1]
                if paths and all(owned_report_path(path, kwargs) for path in paths):
                    return original(*args, **kwargs)
                return mutation(name)(*args, **kwargs)
            return restricted
        def launch(argv, *args, **kwargs):
            # run() passes through this too; direct Popen cannot evade tracing.
            args_text = list(map(str, argv)); commands.append(args_text)
            executable = Path(args_text[0]).name
            if executable not in ('git', 'gh') and not executable.startswith('python'):
                return mutation('direct client/check process')(args_text)
            if executable == 'gh' and ('--method' not in args_text or args_text[args_text.index('--method') + 1] != 'GET'):
                return mutation('direct provider method')(args_text)
            if executable.startswith('python'):
                if not bounded_assessor(args_text):
                    return mutation('direct configured/check process')(args_text)
            if set(args_text) & {'fetch', 'prune', 'push', 'update-ref', 'switch', 'checkout', 'archive', 'remove', 'stash', 'commit'}:
                return mutation('direct process mutation')(args_text)
            return popen(argv, *args, **kwargs)
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(audit.subprocess, 'run', side_effect=dispatch))
            stack.enter_context(patch.object(subprocess, 'Popen', side_effect=launch))
            stack.enter_context(patch.object(builtins, 'open', side_effect=file_open(opened)))
            stack.enter_context(patch.object(io, 'open', side_effect=file_open(io_opened)))
            stack.enter_context(patch.object(os, 'open', side_effect=descriptor_open))
            stack.enter_context(patch.object(shutil, 'rmtree', side_effect=mutation('rmtree')))
            for owner, names in ((self.associations.Registry, ('save',)),
                (self.life, ('apply', 'amend_owner', 'reconcile_owner', 'acknowledge_native')),
                (self.guard, ('adopt', 'reconcile', 'release')),
                (os, ('fchmod', 'chown', 'fchown', 'lchown', 'utime'))):
                for name in names:
                    stack.enter_context(patch.object(owner, name, side_effect=mutation(name)))
            for name in ('replace', 'unlink', 'remove', 'rmdir', 'mkdir', 'rename', 'chmod'):
                original = getattr(os, name)
                stack.enter_context(patch.object(os, name, side_effect=report_operation(name, original)))
            yield attempts, commands

    def assert_stateful_audit(self, report, manual_id, unknown):
        self.assertIs(report['read_only'], True)
        self.assertIs(report['cleanup_authorized'], False)
        self.assertTrue(report['artifacts'])
        owners = [owner for row in report['artifacts'] for owner in row['owners'] if owner['flight'] == 'fixture']
        self.assertTrue(owners)
        for owner in owners:
            disposition = owner['disposition']
            self.assertTrue(disposition['disposition_complete'])
            self.assertFalse(disposition['cleanup_complete'])
            self.assertIn('do not establish native archival success', disposition['native_archive_coverage'])
            manual = [x for x in disposition['actual_operations'] if x['event'] == 'owner_manual']
            self.assertTrue(any(x['artifact_id'] == manual_id and x['method'] == 'owner_cli'
                                and x['native_archive_success'] is False for x in manual))
            self.assertTrue(any(x['event'] == 'native_ack' and x['state'] == 'failed'
                                for x in disposition['actual_operations']))
        pending = [obligation for row in report['artifacts'] for obligation in row.get('retained_obligations', [])
                   if obligation['id'] == 'unknown-B']
        self.assertTrue(pending)
        for row in pending:
            self.assertEqual(row['operation_state'], 'unknown')
            self.assertEqual(row['reservations'], unknown['reservations'])
            self.assertTrue(row['next_action'])
        for row in report['artifacts']:
            self.assertFalse(row['recommendation']['cleanup_authorized'])
            self.assertTrue(row['recommendation']['reason'])
            self.assertTrue(row['recommendation']['prerequisites'])

    def test_request07_stateful_public_backend_readonly_trace(self):
        self.extra_unknown = True
        try:
            with self.world():
                deferred_path = self.deferred_primary_record()
                decision, result, _ = self.manual_fixture(scope_local_ref=True)
                unknown = self.retain_unknown(decision)
                self.reconcile(result)
                self.release()
                # Leave the original cached feature ref stale and a genuine,
                # unrelated checkout with pending cleanup in the same clone.
                pending = self.worktree(self.area / 'pending-cleanup', 'pending-cleanup')
                (pending / 'unfinished.txt').write_text('Owner work must survive audit')
                audit = self.feature('repository_audit')
                before = self.snapshot([self.root, self.remote, pending, deferred_path, self.registry.directory])
                with self.audit_trace(audit) as (attempts, commands):
                    backend = audit.audit(self.root, self.registry, 'fixture/repo', remote=False, policy=self.policy)
                    arguments = [str(PRODUCT / 'setup/install.py'), 'audit', '--checkout', str(self.root),
                        '--registry', str(self.registry.directory), '--repository', 'fixture/repo', '--offline']
                    with contextlib.redirect_stdout(io.StringIO()) as stdout, patch.object(sys, 'argv', arguments):
                        with self.assertRaises(SystemExit) as stopped:
                            runpy.run_path(arguments[0], run_name='__main__')
                    self.assertEqual(stopped.exception.code, 0)
                    public = json.loads(stdout.getvalue())
                self.assertEqual(attempts, [])
                self.assertTrue(commands)
                helper = str(PRODUCT / 'workflow/scripts/repository_audit.py')
                self.assertTrue(any(argv[:3] == [sys.executable, '-B', helper] for argv in commands),
                                'The public installer must dispatch the exact pinned audit helper')
                self.assertEqual(self.snapshot([self.root, self.remote, pending, deferred_path, self.registry.directory]), before)
                for report in (backend, public):
                    self.assert_stateful_audit(report, decision['artifacts'][0]['id'], unknown)
                    runtime = report['runtime']
                    self.assertIs(runtime['cleanup_authorized'], False)
                    flights = {row['flight']: row for row in runtime['flights']}
                    for flight in ('fixture', 'deferred-flight'):
                        self.assertEqual(flights[flight]['state'], 'observed')
                        self.assertIs(flights[flight]['cleanup_authorized'], False)
                    deferred = [x for row in report['artifacts'] for x in row.get('retained_obligations', [])
                                if x['flight'] == 'deferred-flight']
                    self.assertTrue(deferred)
                    self.assertTrue(all(x['reason_code'] == 'deferred_primary' for x in deferred))
                    self.assertTrue(all(x['responsible'] and x['next_action'] for x in deferred))
                    self.assertTrue(any(x['kind'] == 'remote_tracking_ref' and x['identity']['ref'].endswith(self.topic)
                                        for x in report['artifacts']))
                    self.assertTrue(any(x['identity'].get('path') == str(pending) and x['state'].get('untracked_count')
                                        for x in report['artifacts']))
        finally:
            self.extra_unknown = False
