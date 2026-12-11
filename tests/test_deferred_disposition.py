"""Sanitized native witnesses for accountable deferred/manual disposition."""
import copy
import contextlib
import io
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tarfile
import unittest
from unittest.mock import patch

from contributor_driver import invalidated_proof
from deferred_disposition_cases import DeferredDispositionCases


class DeferredDispositionTests(DeferredDispositionCases, unittest.TestCase):
    endpoint_alias_matrix = False

    def inventory(self, *args, **kwargs):
        rows = super().inventory(*args, **kwargs)
        if self.endpoint_alias_matrix:
            # Both aliases and exact artifacts enter the owner grant BEFORE
            # adoption/registration; no frozen inventory is amended by tests.
            self.git(self.root, 'remote', 'add', 'secondary', 'https://github.com/fixture/repo.git')
            rows.append({'id': 'remote-secondary', 'kind': 'remote_branch',
                         'identity': 'refs/heads/' + self.topic + '-secondary', 'remote': 'secondary'})
        return rows

    def _endpoint_manual_fixture(self, retained=False):
        record = self.registry.get('fixture')
        first = next(x for x in record['cleanup']['inventory'] if x.get('remote') == 'origin')
        second = next(x for x in record['cleanup']['inventory'] if x.get('remote') == 'secondary')
        self.git(self.source, 'push', '--quiet', 'origin', 'HEAD:' + second['identity'])
        proof = self.handoff(); self.client_state['handoff'] = proof
        planned = self.plan()
        self.assertTrue(all(x['state'] == 'eligible' for x in planned['artifacts']))
        execute = self.life._git
        def refused(root, *args, **kwargs):
            if args[0] == 'push' and args[-1] == ':' + second['identity']:
                return subprocess.CompletedProcess(['git', *args], 1, b'', b'Known scoped fixture CLI refusal')
            return execute(root, *args, **kwargs)
        with patch.object(self.life, '_git', side_effect=refused):
            self.apply(planned, artifact_id=second['id'])
        if retained:
            self.apply(self.plan(), artifact_id=first['id'])
            with patch.object(self.guard, '_gh', return_value=self.delivery):
                closed = self.guard.release(self.registry, 'fixture', 'T11 supported retained closure',
                    policy=self.policy, control_checkout=self.root, client_state=self.client_state)['record']
            self.assertEqual(closed['cleanup']['closure']['artifacts'][1]['disposition'], 'retained_accepted')
            self.assertTrue(self.associations.reservation_conflicts(closed, ref=second['identity']))
        record = self.registry.get('fixture')
        scoped = {key: second[key] for key in ('id', 'identity', 'endpoint')}
        scoped['expected_oid'] = self.head
        decision = {'schema': 1, 'authority': 'owner', 'kind': 'manual-removal', 'flight': 'fixture',
            'reference': 'Fixture owner completes only the exact registered secondary remote ref',
            'original_binding_sha256': self.life._hash(record['cleanup']['frozen_binding']),
            'source_head': self.head, 'artifacts': [scoped], 'handoff': proof}
        directory = self.area / 'endpoint-recovery'; directory.mkdir(mode=0o700)
        bundle = directory / 'history.bundle'; self.git(self.source, 'bundle', 'create', str(bundle), 'HEAD')
        archive = directory / 'source.tar.gz'
        files = [{'path': str(path.relative_to(self.source)), 'mode': stat.S_IMODE(path.stat().st_mode),
                  'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                 for path in sorted(self.source.rglob('*')) if path.is_file() and not path.is_symlink()]
        with tarfile.open(archive, 'w:gz') as tar:
            for row in files:
                tar.add(self.source / row['path'], arcname=row['path'], recursive=False)
        manifest = self.evidence('endpoint-recovery-baseline.json',
            {'flight': 'fixture', 'source_head': self.head, 'files': files})
        self.git(self.root, 'push', '--quiet', '--force-with-lease=' + second['identity'] + ':' + self.head,
                 'origin', ':' + second['identity'])
        amended = self.life.amend_owner(self.root, self.registry, 'fixture', decision)
        observation = self.evidence('endpoint-owner-observation.json',
            {'flight': 'fixture', 'source_head': self.head, 'artifacts': [scoped],
             'removed_by_owner': True, 'preservation_verified': True,
             'owner_action_reference': 'Real disposable-fixture owner CLI removed secondary ref at its original endpoint'})
        result = {'schema': 1, 'flight': 'fixture', 'amendment': amended['amendment'], 'method': 'owner_cli',
                  'native_archive_performed': False, 'observation': observation,
                  'recovery': {'bundle': self.pointer(bundle), 'archive': self.pointer(archive), 'manifest': manifest}}
        return first, second, result

    def test_request11_remote_endpoint_binding_all_callers(self):
        retention = DeferredDispositionCases.policy()
        for reason in ('uncertain', 'cleanup_failed'):
            retention['allowed_reasons'][reason] = {
                'next_action': 'Owner independently revalidates this exact retained fixture artifact',
                'responsible': 'Fixture owner'}
        self.deferred, self.endpoint_alias_matrix = retention, True
        try:
            phases = ('initial_active', 'initial_retained', 'manual_active', 'manual_closed')
            for phase in phases:
                # Active rows need a real independent A cleanup in EVERY fault
                # variant. Retained/closed rows already have A absent, so only
                # their non-mutating observation faults share the fixture.
                groups = (('valid',), ('drift',), ('unavailable',)) if phase in (
                    'initial_active', 'manual_active') else (('drift', 'unavailable', 'valid'),)
                for defects in groups:
                    with self.world(kinds=('remote_branch',)):
                        # This matrix exercises saved multi-ref cleanup contracts.
                        # Current exact-source registrations are covered separately.
                        record = self.registry.get('fixture')
                        record['cleanup']['registration'].pop('require_remote_head_ref', None)
                        legacy_registry = type(self.registry)(self.area / 'legacy-endpoint-registry')
                        legacy_registry.save(record, expected_revision=legacy_registry.read()['revision'])
                        self.registry = legacy_registry
                        self.delivery.pop('head_ref', None)
                        first, second, result = self._endpoint_manual_fixture(retained=phase == 'initial_retained')
                        manual_before = phase.startswith('manual_')
                        if manual_before:
                            self.reconcile(result)
                        if phase == 'manual_closed':
                            self.apply(self.plan(), artifact_id=first['id'])
                            with patch.object(self.guard, '_gh', return_value=self.delivery):
                                self.guard.release(self.registry, 'fixture', 'T11 valid manual closure',
                                    policy=self.policy, control_checkout=self.root, client_state=self.client_state)
                        saved = self.plan()
                        for defect in defects:
                            with self.subTest(phase=phase, defect=defect):
                                original = self.registry.get('fixture')
                                old_binding = copy.deepcopy(original['cleanup']['frozen_binding'])
                                observer = contextlib.nullcontext()
                                if defect == 'unavailable':
                                    actual = self.life._push_endpoint
                                    def unavailable(root, remote, repository):
                                        if remote == 'secondary':
                                            raise self.life.LifecycleError('Only secondary named endpoint lookup is unavailable')
                                        return actual(root, remote, repository)
                                    observer = patch.object(self.life, '_push_endpoint', side_effect=unavailable)
                                invalid = defect != 'valid'
                                from contributor_driver import endpoint_drift
                                with endpoint_drift(self, defect == 'drift'), observer, patch.object(self.life, '_git', wraps=self.life._git) as calls:
                                    if not manual_before:
                                        with self.subTest(call='initial_reconcile'):
                                            if invalid:
                                                with self.assertRaises(ValueError): self.reconcile(result)
                                            else:
                                                self.reconcile(result)
                                                self.assertTrue(self.reconcile(result)['idempotent'])
                                        with self.subTest(call='initial_publication_and_retained_lease'):
                                            current = self.registry.get('fixture')
                                            if invalid:
                                                self.assertEqual(current, original)
                                                if phase == 'initial_retained':
                                                    self.assertTrue(self.associations.reservation_conflicts(current, ref=second['identity']))
                                            else:
                                                manual = [x for x in current['cleanup']['operations']
                                                          if x.get('artifact_id') == second['id'] and x.get('event') == 'owner_manual']
                                                self.assertEqual(len(manual), 1)
                                                self.assertFalse(manual[0]['native_archive_success'])
                                    with self.subTest(call='fresh_status'):
                                        report = self.plan()
                                        self.assertTrue(report['integration']['verified'])
                                        self.assertFalse(report['global_blockers'])
                                        row = next(x for x in report['artifacts'] if x['id'] == second['id'])
                                        if invalid:
                                            self.assertTrue(row.get('verification_blocked'), row)
                                            self.assertEqual(row['disposition'], 'pending')
                                        else:
                                            self.assertEqual(row['disposition'], 'cleanup_complete')
                                    before_apply = self.registry.get('fixture')
                                    with self.subTest(call='saved_apply_secondary'):
                                        applied = self.apply(saved, artifact_id=second['id'],
                                            native_cleanup=lambda request: self.fail('No native cleanup for remote proof'))
                                        row = next(x for x in applied['artifacts'] if x['id'] == second['id'])
                                        self.assertEqual(row['disposition'], 'pending' if invalid else 'cleanup_complete')
                                        self.assertEqual(self.registry.get('fixture')['cleanup']['operations'],
                                                         before_apply['cleanup']['operations'])
                                    if phase in ('initial_active', 'manual_active'):
                                        with self.subTest(call='independent_first_alias_apply'):
                                            report = self.plan()
                                            self.assertEqual(next(x for x in report['artifacts'] if x['id'] == first['id'])['state'], 'eligible')
                                            self.apply(report, artifact_id=first['id'],
                                                native_cleanup=lambda request: self.fail('No native cleanup'))
                                            self.assertIsNone(self.remote_tip(first['identity']))
                                    before_release = self.registry.get('fixture')
                                    reference = ('T11 supported retained closure' if phase == 'initial_retained' else
                                                 'T11 valid manual closure' if phase == 'manual_closed' else 'T11 first release')
                                    with self.subTest(call='first_or_closed_release'):
                                        with patch.object(self.guard, '_gh', return_value=self.delivery):
                                            if invalid:
                                                with self.assertRaises(ValueError):
                                                    self.guard.release(self.registry, 'fixture', reference,
                                                        policy=self.policy, control_checkout=self.root, client_state=self.client_state)
                                                self.assertEqual(self.registry.get('fixture'), before_release)
                                            else:
                                                closed = self.guard.release(self.registry, 'fixture', reference,
                                                    policy=self.policy, control_checkout=self.root, client_state=self.client_state)['record']
                                                self.assertEqual(closed['lifecycle']['state'], 'closed')
                                    self.assertFalse(any(c.args[1] == 'push' and c.args[-1] == ':' + second['identity']
                                                         or c.args[1] in ('update-ref', 'fetch', 'prune')
                                                         for c in calls.call_args_list))
                                current = self.registry.get('fixture')
                                self.assertEqual(current['cleanup']['frozen_binding'], old_binding)
                                self.assertEqual(current['grants'], original['grants'])
                                for key in ('inventory', 'registration', 'frozen_delivery', 'grant_sha256'):
                                    self.assertEqual(current['cleanup'][key], original['cleanup'][key])
                                if manual_before:
                                    self.assertEqual([x for x in current['cleanup']['operations'] if x.get('artifact_id') == second['id']],
                                                     [x for x in original['cleanup']['operations'] if x.get('artifact_id') == second['id']])
                                self.assertFalse(any(x.get('event') == 'native_ack' for x in current['cleanup']['operations']))
        finally:
            self.deferred, self.endpoint_alias_matrix = None, False

    def test_request10_required_proof_precedes_observation_retention(self):
        retention = DeferredDispositionCases.policy()
        retention['allowed_reasons']['uncertain'] = {
            'next_action': 'Owner revalidates ordinary observation uncertainty', 'responsible': 'Fixture owner'}
        self.deferred = retention
        try:
            for kind in ('local_branch', 'remote_branch'):
                with self.world(kinds=(kind,)):
                    result, _ = self.ref_only_manual_fixture(kind)
                    before = self._ref_only_state()
                    for defect in ('observation', 'archive', 'bundle', 'manifest', None):
                        pointer = self._observation_proof_pointer(result, defect)
                        path = Path(pointer['reference']) if pointer else None
                        saved_bytes = path.read_bytes() if path else None
                        with self.subTest(kind=kind, defect=defect):
                            self._check_observation_order(kind, defect, pointer)
                        if path:
                            self.assertEqual(path.read_bytes(), saved_bytes)
                        self.assertEqual(self._ref_only_state(), before)

            # These transitions can close or reserve a worktree and therefore
            # each require an independently prepared fixture.
            for kind, defect in (('worktree', None), ('native_success', 'copy'), ('native_unknown', 'copy'),
                                 ('native_success', None), ('native_unknown', None)):
                with self.subTest(kind=kind, defect=defect), self.world(kinds=('worktree',)):
                    if kind == 'worktree':
                        _, result, _ = self.manual_fixture()
                        self.reconcile(result)
                    else:
                        self.client_state['handoff'] = self.handoff()

                        def native_fixture(request):
                            value = self.remove_native(request)
                            if kind == 'native_unknown':
                                raise OSError('Unit-only native result unavailable after fixture removal')
                            return value

                        self.apply(self.plan(), native_cleanup=native_fixture)
                        result = None
                    self._check_observation_order(kind, defect, self._observation_proof_pointer(result, defect))
        finally:
            self.deferred = None

    def _observation_proof_pointer(self, result, defect):
        if defect == 'copy':
            return {'reference': self.saved_assets['files'][0]['copy']}
        if defect == 'observation':
            return result['observation']
        return result['recovery'][defect] if defect else None

    def _check_observation_order(self, kind, defect, pointer):
        retainable = kind.startswith('native_') and defect is None
        saved = self.plan()
        self.assertTrue(saved['disposition_complete'])
        original = self.registry.get('fixture')
        item = original['cleanup']['inventory'][0]
        with invalidated_proof(pointer):
            self.registry = self.associations.Registry(self.registry.directory)
            if kind in ('local_branch', 'remote_branch'):
                observer_name = '_local_ref' if kind == 'local_branch' else '_advertised'
                actual = getattr(self.life, observer_name)
                def unavailable(*args, **kwargs):
                    if args[-1] == item['identity']:
                        raise self.life.LifecycleError('Only the scoped artifact ref read is unavailable')
                    return actual(*args, **kwargs)
                observer = patch.object(self.life, observer_name, side_effect=unavailable)
            else:
                actual_lstat, actual_stat = os.lstat, os.stat
                def unreadable_lstat(path, *args, **kwargs):
                    if os.fspath(path) == str(self.source):
                        raise PermissionError('Only scoped worktree metadata is unreadable')
                    return actual_lstat(path, *args, **kwargs)
                def unreadable_stat(path, *args, **kwargs):
                    if os.fspath(path) == str(self.source) and kind != 'worktree':
                        raise PermissionError('Early native worktree observation unavailable')
                    return actual_stat(path, *args, **kwargs)
                observer = contextlib.ExitStack()
                observer.enter_context(patch.object(os, 'lstat', side_effect=unreadable_lstat))
                observer.enter_context(patch.object(os, 'stat', side_effect=unreadable_stat))
            with observer, patch.object(self.life, '_git', wraps=self.life._git) as calls:
                with self.subTest(call='status'):
                    status = self.plan()
                    self.assertEqual(status['disposition_complete'], retainable, status)
                    row = status['artifacts'][0]
                    self.assertEqual(bool(row.get('verification_blocked')), not retainable, row)
                    if retainable:
                        self.assertEqual(row['disposition'], 'retained_accepted')
                    namespace = 'refs' if kind in ('local_branch', 'remote_branch') else 'paths'
                    self.assertIn(item['identity'], row['reservations'][namespace])
                with self.subTest(call='saved_apply'):
                    self.assertEqual(self.apply(saved, native_cleanup=lambda request: self.fail('No cleanup dispatch'))['disposition_complete'], retainable)
                with self.subTest(call='first_release'):
                    with patch.object(self.guard, '_gh', return_value=self.delivery):
                        if retainable:
                            closed = self.guard.release(self.registry, 'fixture', 'Required verification precedes every retention route',
                                policy=self.policy, control_checkout=self.root, client_state=self.client_state)['record']
                            self.assertEqual(closed['lifecycle']['state'], 'closed')
                            self.assertTrue(self.associations.reservation_conflicts(closed, path=item['identity']))
                        else:
                            with self.assertRaises(ValueError):
                                self.guard.release(self.registry, 'fixture', 'Required verification precedes every retention route',
                                    policy=self.policy, control_checkout=self.root, client_state=self.client_state)
                self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'fetch', 'prune')
                    or call.args[1] == 'worktree' and call.args[2] != 'list' for call in calls.call_args_list))
            current = self.registry.get('fixture')
            self.assertEqual(current['cleanup']['operations'], original['cleanup']['operations'])
            self.assertEqual(current['grants'], original['grants'])
            for field in ('inventory', 'registration', 'frozen_binding', 'frozen_delivery', 'grant_sha256'):
                self.assertEqual(current['cleanup'][field], original['cleanup'][field])
            if not retainable:
                self.assertEqual(current, original)
            if kind in ('local_branch', 'remote_branch'):
                self.assertEqual(self.guard.verify(self.source, self.registry, policy=self.policy,
                    session={'client': 'codex', 'session': 'session-1'})['flight'], 'fixture')

    def test_request09_integrity_cannot_be_approved_as_uncertainty(self):
        retention = DeferredDispositionCases.policy()
        retention['allowed_reasons']['uncertain'] = {
            'next_action': 'Owner revalidates ordinary uncertain observation in independent maintenance',
            'responsible': 'Fixture owner'}
        self.deferred = retention
        try:
            for kind in ('worktree', 'local_branch', 'remote_branch'):
                with self.world(kinds=(kind,)):
                    if kind == 'worktree':
                        _, result, _ = self.manual_fixture()
                        self.reconcile(result)
                    else:
                        result, _ = self.ref_only_manual_fixture(kind)
                    saved = self.plan()
                    self.assertTrue(saved['cleanup_complete'])
                    original = self.registry.get('fixture')
                    item = original['cleanup']['inventory'][0]
                    self.assertEqual(original['cleanup']['registration']['retention_policy'], retention)
                    for defect in ('observation', 'archive', 'bundle', 'manifest', None):
                        with self.subTest(kind=kind, defect=defect):
                            from contributor_driver import invalidated_proof
                            pointer = (result['observation'] if defect == 'observation'
                                       else result['recovery'][defect] if defect else None)
                            with invalidated_proof(pointer):
                                self.registry = self.associations.Registry(self.registry.directory)
                                with patch.object(self.life, '_git', wraps=self.life._git) as calls:
                                    with self.subTest(call='status'):
                                        status = self.life.closure_status(self.root, self.registry, 'fixture',
                                            delivery=self.delivery, policy=self.policy, client_state=self.client_state)
                                        self.assertEqual(status['disposition_complete'], defect is None, status)
                                        self.assertEqual(status['cleanup_complete'], defect is None, status)
                                        row = status['artifacts'][0]
                                        if defect:
                                            namespace = 'paths' if kind == 'worktree' else 'refs'
                                            self.assertIn(item['identity'], row['reservations'][namespace])
                                            self.assertNotEqual(row['disposition'], 'retained_accepted')
                                    with self.subTest(call='apply_saved_plan'):
                                        current = self.apply(saved, native_cleanup=lambda request: self.fail('No native dispatch'))
                                        self.assertEqual(current['disposition_complete'], defect is None, current)
                                    with self.subTest(call='first_release'):
                                        with patch.object(self.guard, '_gh', return_value=self.delivery):
                                            if defect:
                                                with self.assertRaises(ValueError):
                                                    self.guard.release(self.registry, 'fixture', 'Required integrity before release',
                                                        policy=self.policy, control_checkout=self.root,
                                                        client_state=self.client_state)
                                            else:
                                                closed = self.guard.release(self.registry, 'fixture', 'Required integrity before release',
                                                    policy=self.policy, control_checkout=self.root, client_state=self.client_state)
                                                self.assertEqual(closed['record']['lifecycle']['state'], 'closed')
                                    self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'fetch', 'prune')
                                        or call.args[1] == 'worktree' and call.args[2] != 'list' for call in calls.call_args_list))
                                current = self.registry.get('fixture')
                                self.assertEqual(current['cleanup']['operations'], original['cleanup']['operations'])
                                self.assertFalse(any(x.get('event') == 'native_ack' and x.get('state') == 'removed'
                                                     for x in current['cleanup']['operations']))
                                for key in ('inventory', 'registration', 'frozen_binding', 'frozen_delivery', 'grant_sha256'):
                                    self.assertEqual(current['cleanup'][key], original['cleanup'][key])
                                self.assertEqual(current['grants'], original['grants'])
                                if defect:
                                    self.assertEqual(current, original)
                                    if kind != 'worktree':
                                        self.assertEqual(self.guard.verify(self.source, self.registry, policy=self.policy,
                                            session={'client': 'codex', 'session': 'session-1'})['flight'], 'fixture')

            # This is a deterministic native adapter fixture, not a live native
            # qualification or a new archive/probe of an accepted source flight.
            with self.subTest(completed_native_preservation='invalid'), self.world(kinds=('worktree',)):
                self.client_state['handoff'] = self.handoff()
                self.apply(self.plan(), native_cleanup=self.remove_native)
                saved = self.plan()
                self.assertTrue(saved['cleanup_complete'])
                original = self.registry.get('fixture')
                self.assertTrue(any(x.get('event') == 'native_ack' and x.get('state') == 'removed'
                                    for x in original['cleanup']['operations']))
                copy_path = Path(self.saved_assets['files'][0]['copy'])
                copy_path.write_bytes(copy_path.read_bytes() + b'invalidated-required-private-copy')
                self.registry = self.associations.Registry(self.registry.directory)
                with patch.object(self.life, '_git', wraps=self.life._git) as calls:
                    with self.subTest(call='native_status'):
                        self.assertFalse(self.plan()['disposition_complete'])
                    with self.subTest(call='native_apply_saved'):
                        self.assertFalse(self.apply(saved, native_cleanup=lambda request: self.fail('No repeat native call'))['disposition_complete'])
                    with self.subTest(call='native_release'):
                        with patch.object(self.guard, '_gh', return_value=self.delivery), self.assertRaises(ValueError):
                            self.guard.release(self.registry, 'fixture', 'Invalid required preservation cannot release',
                                policy=self.policy, control_checkout=self.root, client_state=self.client_state)
                    self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'fetch', 'prune') for call in calls.call_args_list))
                self.assertEqual(self.registry.get('fixture'), original)

            for invalid_copy in (False, True):
                with self.subTest(known_cleanup_unknown_result=invalid_copy), self.world(kinds=('worktree',)):
                    self.client_state['handoff'] = self.handoff()
                    def unknown_after_fixture_removal(request):
                        self.remove_native(request)
                        raise OSError('Unit-only adapter result unavailable after disposable fixture removal')
                    self.apply(self.plan(), native_cleanup=unknown_after_fixture_removal)
                    saved = self.plan()
                    self.assertTrue(saved['disposition_complete'])
                    original = self.registry.get('fixture')
                    intent = next(x for x in original['cleanup']['operations'] if x.get('event') == 'intent')
                    self.assertTrue(intent['preservation']['verified'])
                    self.assertTrue(intent['preservation']['files'])
                    self.assertFalse(self.source.exists())
                    if invalid_copy:
                        copy_path = Path(self.saved_assets['files'][0]['copy'])
                        copy_path.write_bytes(copy_path.read_bytes() + b'bad-copy-after-unknown-cleanup-result')
                    self.registry = self.associations.Registry(self.registry.directory)
                    with patch.object(self.life, '_git', wraps=self.life._git) as calls:
                        with self.subTest(call='unknown_status'):
                            status = self.plan()
                            self.assertEqual(status['disposition_complete'], not invalid_copy, status)
                            self.assertFalse(status['cleanup_complete'])
                            self.assertEqual(status['artifacts'][0]['operation_state'], 'unknown')
                            self.assertIn(str(self.source), status['artifacts'][0]['reservations']['paths'])
                        with self.subTest(call='unknown_apply_saved'):
                            self.assertEqual(self.apply(saved, native_cleanup=lambda request: self.fail('No repeated native call'))['disposition_complete'],
                                             not invalid_copy)
                        with self.subTest(call='unknown_first_release'):
                            with patch.object(self.guard, '_gh', return_value=self.delivery):
                                if invalid_copy:
                                    with self.assertRaises(ValueError):
                                        self.guard.release(self.registry, 'fixture', 'Known intent requires intact preservation',
                                            policy=self.policy, control_checkout=self.root, client_state=self.client_state)
                                else:
                                    closed = self.guard.release(self.registry, 'fixture', 'Known intent requires intact preservation',
                                        policy=self.policy, control_checkout=self.root, client_state=self.client_state)['record']
                                    self.assertTrue(self.associations.reservation_conflicts(closed, path=str(self.source)))
                                    self.assertTrue(self.associations.reservation_conflicts(closed, ref='refs/heads/' + self.topic))
                        self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'fetch', 'prune')
                            or call.args[1] == 'worktree' and call.args[2] != 'list' for call in calls.call_args_list))
                    current = self.registry.get('fixture')
                    self.assertEqual(current['cleanup']['operations'], original['cleanup']['operations'])
                    self.assertFalse(any(x.get('event') == 'native_ack' for x in current['cleanup']['operations']))
                    if invalid_copy:
                        self.assertEqual(current, original)

            for kind in ('worktree', 'local_branch', 'remote_branch'):
                with self.subTest(ordinary_uncertainty=kind), self.world(kinds=(kind,)):
                    self.client_state['handoff'] = self.handoff()
                    if kind == 'local_branch':
                        self.git(self.source, 'switch', '--detach', self.head)
                        self.guard.reconcile(self.registry, 'fixture', self.source,
                            'Owner safely detaches before ordinary ref-only observation uncertainty',
                            client_observation=self.observation, policy=self.policy)
                    saved = self.plan()
                    original = self.registry.get('fixture')
                    target = original['cleanup']['inventory'][0]
                    if kind == 'worktree':
                        actual_state = self.life.launch_detection._state
                        def unavailable_state(path, common):
                            if Path(path) == self.source:
                                return {'available': False, 'reason': 'Ordinary independent checkout observation unavailable'}
                            return actual_state(path, common)
                        observer = patch.object(self.life.launch_detection, '_state', side_effect=unavailable_state)
                    else:
                        name = '_local_ref' if kind == 'local_branch' else '_advertised'
                        actual = getattr(self.life, name)
                        def unavailable(*args, **kwargs):
                            if args[-1] == target['identity']:
                                raise self.life.LifecycleError('Ordinary independent ref observation unavailable')
                            return actual(*args, **kwargs)
                        observer = patch.object(self.life, name, side_effect=unavailable)
                    with observer, patch.object(self.guard, '_gh', return_value=self.delivery), patch.object(self.life, '_git', wraps=self.life._git) as calls:
                        status = self.plan()
                        self.assertFalse(status['cleanup_complete'])
                        self.assertTrue(status['disposition_complete'], status)
                        self.assertEqual(status['artifacts'][0]['reason_code'], 'uncertain')
                        self.assertEqual(status['artifacts'][0]['disposition'], 'retained_accepted')
                        self.assertTrue(self.apply(saved, native_cleanup=lambda request: self.fail('No uncertain cleanup'))['disposition_complete'])
                        closed = self.guard.release(self.registry, 'fixture', 'Approved ordinary uncertainty remains supported',
                            policy=self.policy, control_checkout=self.root, client_state=self.client_state)['record']
                        self.assertEqual(closed['lifecycle']['state'], 'closed')
                        self.assertFalse(closed['cleanup']['closure']['cleanup_complete'])
                        self.assertEqual(closed['cleanup']['operations'], original['cleanup']['operations'])
                        self.assertTrue(self.associations.reservation_conflicts(closed,
                            **({'path': target['identity']} if kind == 'worktree' else {'ref': target['identity']})))
                        self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'fetch', 'prune') for call in calls.call_args_list))
        finally:
            self.deferred = None

    def _ref_only_state(self):
        return (
            self.registry.path.read_bytes(),
            self.snapshot([self.source, self.root / '.git' / 'worktrees']),
            self.git(self.root, 'show-ref'),
            self.git(self.root, '--git-dir', str(self.remote), 'show-ref'),
        )

    def test_request08_ref_only_manual_revalidates_proof(self):
        for kind in ('local_branch', 'remote_branch'):
            with self.world(kinds=(kind,)):
                result, eligible = self.ref_only_manual_fixture(kind)
                original = self.registry.get('fixture')
                item = original['cleanup']['inventory'][0]
                self.assertEqual(len(original['cleanup']['inventory']), 1)
                self.assertEqual(item['kind'], kind)
                history = copy.deepcopy(original['cleanup']['operations'])
                self.assertEqual(history[-1]['event'], 'owner_manual')
                self.assertFalse(history[-1]['native_archive_success'])
                before = self._ref_only_state()
                # A successful release closes the flight, so it runs last.
                for defect in ('observation', 'archive', 'bundle', 'manifest', None):
                    pointer = (result['observation'] if defect == 'observation'
                               else result['recovery'][defect] if defect else None)
                    restored = Path(pointer['reference']) if pointer else None
                    pristine = restored.read_bytes() if restored else None
                    with self.subTest(kind=kind, defect=defect), invalidated_proof(pointer):
                        self.registry = self.associations.Registry(self.registry.directory)
                        with patch.object(self.life, '_git', wraps=self.life._git) as calls:
                            with self.subTest(call='status'):
                                status = self.life.closure_status(self.root, self.registry, 'fixture',
                                    delivery=self.delivery, policy=self.policy)
                                self.assertEqual(status['cleanup_complete'], defect is None, status)
                                self.assertEqual(status['disposition_complete'], defect is None, status)
                                row = status['artifacts'][0]
                                self.assertEqual(row['method'], 'owner_cli')
                                self.assertFalse(row['native_archive_success'])
                                if defect:
                                    self.assertEqual(row['state'], 'retained')
                                    self.assertEqual(row['reservations']['refs'], [item['identity']])
                            with self.subTest(call='apply_saved_eligible_plan'):
                                applied = self.apply(eligible, native_cleanup=lambda request: self.fail('No native call is authorized'))
                                self.assertEqual(applied['cleanup_complete'], defect is None, applied)
                                self.assertEqual(self.registry.get('fixture')['cleanup']['operations'], history)
                            with self.subTest(call='first_release'):
                                with patch.object(self.guard, '_gh', return_value=self.delivery):
                                    if defect:
                                        with self.assertRaises(ValueError):
                                            self.guard.release(self.registry, 'fixture', 'Ref-only verified owner release',
                                                policy=self.policy, control_checkout=self.root)
                                    else:
                                        released = self.guard.release(self.registry, 'fixture', 'Ref-only verified owner release',
                                            policy=self.policy, control_checkout=self.root)
                                        self.assertEqual(released['record']['lifecycle']['state'], 'closed')
                                        self.assertTrue(self.guard.release(self.registry, 'fixture', 'Ref-only verified owner release',
                                            policy=self.policy, control_checkout=self.root)['idempotent'])
                            self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'fetch', 'prune')
                                or call.args[1] == 'worktree' and call.args[2] != 'list' for call in calls.call_args_list))
                        current = self.registry.get('fixture')
                        self.assertEqual(current['cleanup']['operations'], history)
                        self.assertFalse(any(x.get('event') == 'native_ack' for x in history))
                        for key in ('inventory', 'registration', 'frozen_binding', 'frozen_delivery', 'grant_sha256'):
                            self.assertEqual(current['cleanup'][key], original['cleanup'][key])
                        self.assertEqual(current['grants'], original['grants'])
                        if defect:
                            self.assertEqual(current, original)
                            # Exercise the actual active-ownership verifier, including
                            # its caller guard, rather than asserting inventory labels.
                            owner = self.guard.verify(self.source, self.registry, policy=self.policy,
                                session={'client': 'codex', 'session': 'session-1'})
                            self.assertEqual(owner['flight'], 'fixture')
                            with self.assertRaisesRegex(ValueError, 'Native session is not associated'):
                                self.guard.verify(self.source, self.registry, policy=self.policy,
                                    session={'client': 'codex', 'session': 'attached-unowned-session'})
                        self.assertTrue(self.source.exists(), 'Ref-only maintenance never removes the original checkout')

                    if pointer:
                        # Fail before reusing the fixture if either the proof
                        # restoration or anything outside the fault changed.
                        self.assertEqual(restored.read_bytes(), pristine)
                        self.assertEqual(self._ref_only_state(), before)

    def test_deferred_policy(self):
        # A fresh adoption captures confirmed persistent owner choice. Reloading
        # the Registry must not depend on a caller-supplied eligibility flag.
        for choice in (self.policy(), False, None):
            self.deferred = choice
            with self.subTest(choice=choice is not False and choice is not None), self.world():
                self.client_state.update(primary_checkout=str(self.source), reference='Actual native primary protection',
                                         protected=True, handoff=self.handoff())
                with patch.object(Path, 'cwd', return_value=self.source):
                    planned = self.plan()
                    if isinstance(choice, dict):
                        planned = self.apply(planned)
                record = self.registry.get('fixture')
                if isinstance(choice, dict):
                    self.assertEqual(record['cleanup']['registration']['retention_policy'], choice)
                    self.assertTrue(planned['disposition_complete'], planned)
                    self.assertFalse(planned['cleanup_complete'])
                    row = self.row(planned, 'worktree')
                    self.assertEqual(row['reason_code'], 'deferred_primary')
                    self.assertEqual(row['disposition'], 'retained_accepted')
                    self.assertTrue(self.source.exists())
                    self.assertIn('accountable_handoff', planned)
                else:
                    self.assertFalse(planned['disposition_complete'])
                    self.client_state['allow_deferred'] = True
                    self.client_state['retention'] = DeferredDispositionTests.policy()
                    self.assertFalse(self.plan()['disposition_complete'])
                    self.assertEqual(record['lifecycle']['state'], 'active')
                    self.assertNotIn('retention_policy', record['cleanup']['registration'])
        self.deferred = None

    def test_accountable_handoff(self):
        self.deferred = self.policy()
        with self.world():
            proof = self.handoff()
            self.client_state.update(primary_checkout=str(self.source), reference='Observed primary checkout', handoff=proof)
            for key in ('source_acceptance', 'helper_runtime', 'card_history', 'private_preservation'):
                changed = copy.deepcopy(proof); changed.pop(key)
                self.client_state['handoff'] = changed
                self.assertFalse(self.plan()['disposition_complete'], key)
            self.client_state['handoff'] = proof
            report = self.apply(self.plan())
            self.assertTrue(report['disposition_complete'], report)
            # Freeze through existing apply, then release must atomically carry
            # the complete artifact accounting before changing lifecycle state.
            self.apply(report)
            before = self.registry.get('fixture')
            original_save = self.registry.save
            def boundary(value, **kwargs):
                if value['lifecycle']['state'] == 'closed':
                    self.assertTrue(value['cleanup']['closure']['accountable_handoff'])
                    self.assertEqual(len(value['cleanup']['closure']['artifacts']), len(before['cleanup']['inventory']))
                return original_save(value, **kwargs)
            with patch.object(self.registry, 'save', side_effect=boundary):
                released = self.guard.release(self.registry, 'fixture', 'Accountable release', policy=self.policy,
                    control_checkout=self.root, client_state=self.client_state, preservation=self.saved_assets)
            self.assertEqual(released['record']['lifecycle']['state'], 'closed')
            self.assertTrue(self.associations.retained_artifacts(released['record']))
            repeated = self.guard.release(self.registry, 'fixture', 'Accountable release', policy=self.policy,
                    control_checkout=self.root, client_state=self.client_state, preservation=self.saved_assets)
            self.assertTrue(repeated['idempotent'])
        self.deferred = self.policy() if callable(self.policy) else DeferredDispositionTests.policy()
        with self.world(kinds=('worktree',)):
            self.client_state.update(primary_checkout=str(self.source), reference='Primary-only complete approved handoff', handoff=self.handoff())
            def provider(endpoint, deadline):
                self.assertEqual(endpoint, 'repos/fixture/repo/pulls/181')
                return copy.deepcopy(self.delivery)
            with patch.object(self.guard, '_gh', side_effect=provider) as observed_provider, patch.object(self.life, '_git', wraps=self.life._git) as calls:
                result = self.guard.release(self.registry, 'fixture', 'No physical removal needed', policy=self.policy,
                    control_checkout=self.root, client_state=self.client_state, preservation=self.saved_assets)
            observed_provider.assert_called_once()
            self.assertEqual(result['record']['cleanup']['frozen_binding']['source_head'], self.head)
            self.assertEqual(result['record']['cleanup']['frozen_delivery']['head'], self.head)
            self.assertTrue(self.source.exists())
            self.assertFalse(any(call.args[1] in ('push', 'update-ref') for call in calls.call_args_list))
        self.deferred = None

    def test_safe_maintenance(self):
        self.extra_unknown = True
        self.addCleanup(setattr, self, 'extra_unknown', False)
        # The original eligibility path must keep checking current data. Global
        # delivery failure is scoped to its own flight; unrelated work is intact.
        for drift in ('dirty', 'locked', 'source', 'private', 'owner', 'protection', 'integration', 'active', 'preservation', 'ref_oid', 'authority'):
            with self.subTest(drift=drift), self.world():
                planned = self.plan()
                independent, independent_plan, independent_delivery, independent_client = self.independent_worker()
                unrelated = self.worktree(self.area / 'unrelated', 'unrelated-topic')
                unrelated_before = self.snapshot([unrelated])
                unknown = copy.deepcopy(next(x for x in self.registry.get('fixture')['cleanup']['inventory'] if x['id'] == 'unknown-B'))
                if drift == 'dirty': (self.source / 'tool.sh').write_text('unfinished')
                elif drift == 'locked': self.git(self.root, 'worktree', 'lock', str(self.source))
                elif drift == 'source': self.commit(self.source)
                elif drift == 'private': (self.source / '.flightcheck/new-private').write_text('unknown private')
                elif drift == 'owner':
                    state = self.registry.read(); record = self.registry.get('fixture'); record['checkout']['management'] = 'manual'; self.registry.save(record, expected_revision=state['revision'])
                elif drift == 'protection': self.policy['protected_branches'].append(self.topic)
                elif drift == 'active': self.client_state['safely_left'] = False
                elif drift == 'preservation': self.saved_assets['producer']['sha256'] = '0' * 64
                elif drift == 'ref_oid': self.advance_remote()
                elif drift == 'authority':
                    state = self.registry.read(); changed = self.registry.get('fixture')
                    changed['grants']['cleanup'][0]['authority'] = 'unapproved-caller'
                    changed['grant_reference'] = 'Malformed fixture authority negative'
                    self.registry.save(changed, expected_revision=state['revision'])
                else: self.delivery['merged'] = False
                calls = []
                before_operations = copy.deepcopy(self.registry.get('fixture')['cleanup']['operations'])
                before_path = self.snapshot([self.source])
                before_local = self.life._local_ref(self.root, 'refs/heads/' + self.topic)
                before_remote = self.remote_tip()
                selected = self.row(planned, 'remote_branch')['id'] if drift == 'ref_oid' else None
                self.client_state['claimed_eligible'] = True
                if drift == 'authority':
                    with self.assertRaises(ValueError):
                        self.apply(planned, artifact_id=selected, native_cleanup=lambda request: calls.append(request))
                    result = {'blocked': True}
                else:
                    result = self.apply(planned, artifact_id=selected, native_cleanup=lambda request: calls.append(request))
                self.assertFalse(calls, result)
                self.assertEqual(self.snapshot([self.source]), before_path)
                self.assertEqual(self.life._local_ref(self.root, 'refs/heads/' + self.topic), before_local)
                if drift in ('owner', 'protection', 'integration', 'authority'):
                    self.assertEqual(self.registry.get('fixture')['cleanup']['operations'], before_operations)
                    self.assertEqual(self.remote_tip(), before_remote)
                self.assert_unknown_reservation(self.registry.get('fixture'), unknown)
                self.assertTrue(self.source.exists())
                if drift in ('dirty', 'locked', 'source', 'private', 'active', 'preservation'):
                    self.assertIsNone(self.remote_tip(), 'Per-artifact A hold must not prevent independent eligible same-flight remote cleanup')
                self.assertEqual(self.snapshot([unrelated]), unrelated_before)
                other = self.life.apply(self.root, self.registry, 'independent', independent_plan,
                                       delivery=independent_delivery, policy=self.policy, client_state=independent_client)
                self.assertTrue(other['cleanup_complete'], other)
                self.assertFalse(independent.exists())
                self.assertNotEqual(independent_delivery['head'], self.head)
                self.assertNotEqual(independent_delivery['merge_commit'], self.merge)
                self.assertNotEqual(independent_delivery['pull_request'], self.delivery['pull_request'])
                self.assert_unknown_reservation(self.registry.get('fixture'), unknown)
        with self.world():
            independent, independent_plan, independent_delivery, independent_client = self.independent_worker()
            unknown = copy.deepcopy(next(x for x in self.registry.get('fixture')['cleanup']['inventory'] if x['id'] == 'unknown-B'))
            result = self.apply(self.plan(), native_cleanup=self.remove_native)
            self.assertTrue(all(x['state'] in ('removed', 'already_absent') for x in result['artifacts'] if x['kind'] != 'native_operation'))
            self.assertFalse(self.source.exists())
            self.assertIsNone(self.remote_tip())
            other = self.life.apply(self.root, self.registry, 'independent', independent_plan,
                                   delivery=independent_delivery, policy=self.policy, client_state=independent_client)
            self.assertTrue(other['cleanup_complete']); self.assertFalse(independent.exists())
            self.assert_unknown_reservation(self.registry.get('fixture'), unknown)
        # Attachment claims do not satisfy actual owner cleanup or absence.
        with self.world():
            planned = self.plan()
            # Even an independently performed owner removal cannot make an
            # attached caller's mismatched native identity a successful archive.
            def attached_result(request):
                actual = self.remove_native(request)
                return dict(actual, client='attached-chat')
            result = self.apply(planned, native_cleanup=attached_result)
            self.assertFalse(result['complete'])
            self.assertFalse(self.source.exists())
            record = self.registry.get('fixture')
            self.assertEqual(record['client']['name'], 'codex')
            native = [x for x in record['cleanup']['operations'] if x.get('event') == 'native_ack']
            self.assertTrue(native)
            self.assertTrue(all(x['state'] == 'failed' for x in native))

    def test_manual_amendment(self):
        with self.world():
            decision, result, before = self.manual_fixture()
            current = self.registry.get('fixture')
            for field in ('inventory', 'registration', 'grant_sha256', 'frozen_binding', 'frozen_delivery'):
                self.assertEqual(current['cleanup'][field], before['cleanup'][field])
            self.assertEqual(current['grants'], before['grants'])
            original_events = copy.deepcopy(current['cleanup']['operations'])
            self.assertTrue(any(x.get('event') == 'native_ack' and x['state'] == 'failed' for x in original_events))
            self.assertEqual(self.life.amend_owner(self.root, self.registry, 'fixture', decision)['amendment'], result['amendment'])
            with patch.object(self.life, '_git', wraps=self.life._git) as commands:
                first = self.reconcile(result); second = self.reconcile(result)
            self.assertFalse(first['idempotent']); self.assertTrue(second['idempotent'])
            for call in commands.call_args_list:
                self.assertNotIn(call.args[1], ('push', 'update-ref', 'worktree'))
            after = self.registry.get('fixture')
            self.assertEqual(after['cleanup']['operations'][:len(original_events)], original_events)
            self.assertEqual(len(after['cleanup']['owner_amendments']), 1)
            manual = [x for x in after['cleanup']['operations'] if x.get('event') == 'owner_manual']
            self.assertEqual(len(manual), 1); self.assertFalse(manual[0]['native_archive_success'])
            reservation = {'id': decision['artifacts'][0]['id'], 'kind': 'worktree', 'identity': str(self.source),
                           'expected_oid': self.head, 'last_operation': next(x for x in reversed(original_events) if x.get('event') == 'native_ack')}
            self.assertTrue(self.associations._resolved_artifact(after['cleanup'], reservation))
            later = copy.deepcopy(after['cleanup']); later['operations'].append({'event': 'intent', 'artifact_id': reservation['id'], 'operation_id': 'later-unresolved', 'state': 'started'})
            self.assertFalse(self.associations._resolved_artifact(later, reservation))
            sibling = copy.deepcopy(after['cleanup']); sibling['owner_amendments'][0]['decision']['artifacts'][0]['id'] = 'sibling'
            self.assertFalse(self.associations._resolved_artifact(sibling, reservation))
            self.assertTrue(self.apply(self.plan())['disposition_complete'])

    def test_recreated_manual_artifact(self):
        with self.world():
            decision, result, _ = self.manual_fixture(scope_local_ref=True)
            self.reconcile(result)
            self.git(self.root, 'worktree', 'add', '-q', '-b', self.topic, str(self.source), self.head)
            planned = self.plan()
            self.assertEqual(self.row(planned, 'worktree').get('reason_code'), 'reappeared')
            self.assertEqual(self.row(planned, 'local_branch').get('reason_code'), 'reappeared')
            invoked = []
            self.apply(planned, native_cleanup=lambda request: invoked.append(request))
            self.assertFalse(invoked)
            self.assertTrue(self.source.exists())
            self.assertEqual(self.git(self.root, 'rev-parse', 'refs/heads/' + self.topic), self.head)

    def test_uncertain_replay(self):
        for defect in ('scope', 'authority', 'same-reference', 'preservation', 'provenance', 'source', 'archive', 'reappeared', 'moved', 'changed-ref', 'unknown', 'replay'):
            with self.subTest(defect=defect), self.world():
                decision, result, before = self.manual_fixture()
                if defect in ('scope', 'authority', 'source', 'same-reference'):
                    bad = copy.deepcopy(decision)
                    if defect == 'scope': bad['artifacts'][0]['identity'] += '-sibling'
                    elif defect == 'authority': bad['authority'] = 'attached-chat'
                    elif defect == 'same-reference': bad['extra'] = 'changed decision payload'
                    else: bad['source_head'] = self.base
                    with self.assertRaises(ValueError): self.life.amend_owner(self.root, self.registry, 'fixture', bad)
                    continue
                if defect == 'preservation': result['recovery'].pop('manifest')
                elif defect == 'provenance': result['observation'] = self.evidence('wrong-observation.json', {'removed_by_owner': True})
                elif defect == 'archive': Path(result['recovery']['archive']['reference']).write_bytes(b'corrupt')
                elif defect == 'reappeared': self.source.mkdir()
                elif defect == 'moved': self.git(self.root, 'worktree', 'add', '-q', str(self.area / 'moved-original'), self.topic)
                elif defect == 'changed-ref':
                    actor = self.worktree(self.area / 'later-owner', 'later-owner-topic')
                    new_tip = self.commit(actor)
                    self.git(self.root, 'update-ref', 'refs/heads/' + self.topic, new_tip, self.head)
                elif defect == 'unknown':
                    state = self.registry.read(); record = self.registry.get('fixture'); last = copy.deepcopy(record['cleanup']['operations'][-1]); last.update(event='native_ack', artifact_id=decision['artifacts'][0]['id'], operation_state='unknown', state='unknown'); record['cleanup']['operations'].append(last); self.registry.save(record, expected_revision=state['revision'])
                elif defect == 'replay':
                    self.reconcile(result); result = copy.deepcopy(result); result['extra'] = 'changed payload'
                snapshot = self.registry.read()
                with self.assertRaises((ValueError, OSError, tarfile.TarError)): self.reconcile(result)
                self.assertEqual(self.registry.read(), snapshot)
        with self.world():
            decision, result, _ = self.manual_fixture()
            save = self.registry.save
            with patch.object(self.registry, 'save', side_effect=OSError('Interrupted before atomic publication')):
                with self.assertRaises(OSError): self.reconcile(result)
            self.assertFalse(any(x.get('event') == 'owner_manual' for x in self.registry.get('fixture')['cleanup']['operations']))
            self.reconcile(result)
            self.assertEqual(len([x for x in self.registry.get('fixture')['cleanup']['operations'] if x.get('event') == 'owner_manual']), 1)

        self.extra_unknown = True
        with self.world():
            decision, result, _ = self.manual_fixture()
            unknown = copy.deepcopy(next(x for x in self.registry.get('fixture')['cleanup']['inventory'] if x['id'] == 'unknown-B'))
            self.reconcile(result)
            self.assertFalse(self.plan()['disposition_complete'])
            record = self.registry.get('fixture')
            deferred = copy.deepcopy(decision)
            deferred.update(kind='deferred-disposition', reference='Separate owner approval retains unknown B with exact reservation', retention=DeferredDispositionTests.policy())
            deferred['artifacts'] = [{'id': unknown['id'], 'identity': unknown['identity'], 'expected_oid': self.head,
                                      'reservations': unknown['reservations']}]
            self.life.amend_owner(self.root, self.registry, 'fixture', deferred)
            complete = self.apply(self.plan())
            self.assertTrue(complete['disposition_complete'], complete)
            self.assertFalse(complete['cleanup_complete'])
            released = self.guard.release(self.registry, 'fixture', 'Mixed manual A and retained unknown B',
                         policy=self.policy, control_checkout=self.root)
            reservations = self.associations.retained_artifacts(released['record'])
            pending = next(x for x in reservations if x['id'] == 'unknown-B')
            self.assertEqual(pending['operation_state'], 'unknown')
            self.assertEqual(pending['reservations'], unknown['reservations'])
            self.assertTrue(self.associations.reservation_conflicts(released['record'], ref='refs/heads/unresolved-B'))
            self.assertFalse(any(x.get('event') == 'native_ack' and x.get('state') == 'removed'
                                 for x in released['record']['cleanup']['operations']))
        self.extra_unknown = False

    def test_readonly_audit(self):
        with self.world():
            audit = self.feature('repository_audit')
            before = self.snapshot()
            with patch.object(audit.subprocess, 'run', wraps=audit.subprocess.run) as calls:
                report = audit.audit(self.root, self.registry, 'fixture/repo', policy=self.policy)
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    exit_code = audit.main(['--checkout', str(self.root), '--registry', str(self.registry.directory),
                                            '--repository', 'fixture/repo', '--offline'])
                self.assertEqual(exit_code, 0)
                self.assertTrue(json.loads(output.getvalue())['read_only'])
            self.assertEqual(self.snapshot(), before)
            for call in calls.call_args_list:
                args = call.args[0]
                self.assertFalse(set(args) & {'fetch', 'prune', 'push', 'update-ref', 'switch', 'archive', 'remove'}, args)
            self.assertIsInstance(report, dict)

    def test_legacy_compatibility(self):
        with self.world():
            record = self.registry.get('fixture')
            self.assertNotIn('owner_amendments', record['cleanup'])
            self.assertNotIn('deferred_disposition', record['configuration']['values']['cleanup_policy'])
            accepted = {'candidate': self.head, 'review': self.evidence('legacy-accepted-review.json', {'accepted': True}),
                        'source_checks': 'Already accepted original checks; do not run them for disposition'}
            record['accepted_evidence'] = copy.deepcopy(accepted)
            state = self.registry.read(); self.registry.save(record, expected_revision=state['revision'])
            original = copy.deepcopy(self.registry.get('fixture'))
            workflow = self.feature('handoff')
            historical = {'preview': {'applicable': False, 'reason': 'Saved non-UI flight'}, 'accepted_evidence': accepted}
            decision = workflow.workflow_prerequisite(historical, self.area / 'historical-evidence')
            expected = ['Plan', 'Implement', 'Cheap Tests', 'Interactive UI Approval', 'Independent Code Review',
                        'Authoritative Gates', 'Skeptical Evidence Review', 'Final Verdict', 'PR & Merge']
            self.assertEqual(decision['workflow_version'], 'legacy-v1')
            self.assertEqual(decision['stages'], expected)
            self.assertEqual(historical['accepted_evidence'], accepted)
            planned = self.plan()
            self.assertTrue(planned['integration']['verified'])
            self.assertEqual(self.registry.get('fixture'), original)
            with patch.object(self.life.subprocess, 'run', wraps=self.life.subprocess.run) as invoked:
                complete = self.apply(planned, native_cleanup=self.remove_native)
                self.assertTrue(complete['cleanup_complete'])
                released = self.guard.release(self.registry, 'fixture', 'Saved flight operational closeout',
                                              policy=self.policy, control_checkout=self.root)
            self.assertEqual(released['record']['accepted_evidence'], accepted)
            self.assertEqual(released['record']['cleanup']['inventory'], original['cleanup']['inventory'])
            self.assertEqual(workflow.workflow_prerequisite(historical, self.area / 'historical-evidence')['stages'], expected)
            for call in invoked.call_args_list:
                self.assertEqual(call.args[0][0], 'git', 'Operational disposition must not replay source checks/reviews')

    def test_request01_persistent_policy_public_manual_composition(self):
        self.deferred = DeferredDispositionCases.policy()
        self.deferred['allowed_reasons'].pop('native_unknown')
        try:
            with self.world():
                decision, result, before = self.manual_fixture(scope_local_ref=True)
                amended = self.cli_lifecycle('amend-owner', '--decision', self.cli_input('public-decision.json', decision))
                self.assertEqual(amended['amendment'], result['amendment'])
                for defect in ('missing', 'mismatched'):
                    bad = copy.deepcopy(decision); bad['reference'] += '-' + defect
                    if defect == 'missing': bad.pop('handoff')
                    else: bad['handoff']['source_head'] = self.base
                    snapshot = self.registry.read()
                    self.cli_lifecycle('amend-owner', '--decision', self.cli_input('public-bad-' + defect + '.json', bad), expected=2)
                    self.assertEqual(self.registry.read(), snapshot)
                    self.assertFalse(self.cli_lifecycle('status', expected=2)['disposition_complete'])
                    with self.assertRaises(ValueError):
                        self.guard.release(self.registry, 'fixture', 'Invalid admission cannot close',
                            policy=self.policy, control_checkout=self.root, client_state=self.client_state)
                    self.assertEqual(self.registry.read(), snapshot)
                snapshot = self.registry.read()
                self.git(self.root, 'push', '--quiet', 'origin', self.base + ':refs/heads/trunk', '--force')
                self.cli_lifecycle('reconcile-owner', '--amendment', result['amendment'],
                    '--result', self.cli_input('public-result.json', result), expected=2)
                self.assertEqual(self.registry.read(), snapshot)
                self.git(self.root, 'push', '--quiet', 'origin', self.merge + ':refs/heads/trunk', '--force')
                value = self.cli_lifecycle('reconcile-owner', '--amendment', result['amendment'],
                    '--result', self.cli_input('public-result.json', result))
                self.assertEqual(value['method'], 'owner_cli'); self.assertFalse(value['native_archive_success'])
                current = self.registry.get('fixture')
                for key in ('inventory', 'registration', 'frozen_binding', 'frozen_delivery', 'grant_sha256'):
                    self.assertEqual(current['cleanup'][key], before['cleanup'][key])
                self.assertEqual(current['grants'], before['grants'])
                self.assertEqual(current['cleanup']['operations'][:len(before['cleanup']['operations'])], before['cleanup']['operations'])
                snapshot = self.registry.read()
                repeated = self.cli_lifecycle('reconcile-owner', '--amendment', result['amendment'],
                    '--result', self.cli_input('public-result.json', result))
                self.assertTrue(repeated['idempotent']); self.assertEqual(self.registry.read(), snapshot)
                status = self.cli_lifecycle('status')
                self.assertTrue(status['cleanup_complete']); self.assertTrue(status['disposition_complete'])
                released = self.guard.release(self.registry, 'fixture', 'Persistent manual owner release',
                    policy=self.policy, control_checkout=self.root)
                self.assertEqual(released['record']['lifecycle']['state'], 'closed')
        finally:
            self.deferred = None

    def test_request01_deferred_close_then_manual_without_native_attempt(self):
        self.deferred = DeferredDispositionCases.policy()
        try:
            with self.world(kinds=('worktree',)):
                proof = self.handoff()
                self.client_state.update(primary_checkout=str(self.source), safely_left=False,
                    reference='Observed owning primary: defer without futile native action', handoff=proof)
                with patch.object(self.guard, '_gh', return_value=self.delivery):
                    closed = self.guard.release(self.registry, 'fixture', 'Original approved deferred close',
                        policy=self.policy, control_checkout=self.root, client_state=self.client_state,
                        preservation=self.saved_assets)['record']
                self.assertTrue(closed['cleanup']['closure']['disposition_complete'])
                self.assertFalse(closed['cleanup']['closure']['cleanup_complete'])
                self.assertEqual(closed['cleanup']['operations'], [])
                self.assertEqual(closed['cleanup']['frozen_binding']['source_head'], self.head)
                original_closure = copy.deepcopy(closed['cleanup']['closure'])
                decision, result, _ = self.owner_cli_fixture(closed, proof)
                amendment = next(x for x in self.registry.get('fixture')['cleanup']['owner_amendments']
                                 if x['id'] == result['amendment'])
                self.life._verify_manual(self.root, self.registry.get('fixture'), amendment, result)
                self.cli_lifecycle('reconcile-owner', '--amendment', result['amendment'],
                    '--result', self.cli_input('deferred-later-manual.json', result))
                status = self.cli_lifecycle('status')
                self.assertTrue(status['cleanup_complete']); self.assertTrue(status['disposition_complete'])
                current = self.registry.get('fixture')
                self.assertEqual(current['cleanup']['closure'], original_closure)
                self.assertFalse(any(x.get('event') in ('intent', 'native_ack') for x in current['cleanup']['operations']))
                self.assertEqual(len([x for x in current['cleanup']['operations'] if x['event'] == 'owner_manual']), 1)
                self.assertFalse(self.associations.reservation_conflicts(current, path=str(self.source)))
                repeated = self.guard.release(self.registry, 'fixture', 'Original approved deferred close',
                    policy=self.policy, control_checkout=self.root)
                self.assertTrue(repeated['idempotent'])
                self.assertEqual(self.registry.get('fixture'), current)
        finally:
            self.deferred = None

    def test_request02_manual_provenance_survives_apply_release_replay(self):
        with self.world():
            decision, result, original = self.manual_fixture(scope_local_ref=True)
            self.reconcile(result)
            before = self.registry.get('fixture')
            per_artifact = {x['id']: [e for e in before['cleanup']['operations'] if e['artifact_id'] == x['id']]
                            for x in decision['artifacts']}
            plan = self.cli_lifecycle('plan')
            self.cli_lifecycle('apply', '--plan', self.cli_input('post-manual-plan.json', plan))
            self.registry = self.associations.Registry(self.registry.directory)
            after = self.registry.get('fixture')
            for item in decision['artifacts']:
                self.assertEqual([e for e in after['cleanup']['operations'] if e['artifact_id'] == item['id']], per_artifact[item['id']])
            status = self.cli_lifecycle('status')
            for item in decision['artifacts']:
                row = next(x for x in status['artifacts'] if x['id'] == item['id'])
                self.assertEqual(row['last_operation']['event'], 'owner_manual')
                self.assertEqual(row['method'], 'owner_cli'); self.assertIs(row['native_archive_success'], False)
            intent = next(e for e in original['cleanup']['operations'] if e['event'] == 'intent'
                          and e['artifact_id'] == decision['artifacts'][0]['id'])
            claimed = {'client': 'codex', 'path': str(self.source), 'operation_id': intent['operation_id'], 'success': True}
            snapshot = self.registry.read()
            self.cli_lifecycle('ack-native', '--plan', self.cli_input('original-bound-plan.json', plan),
                '--artifact', decision['artifacts'][0]['id'], '--result', self.cli_input('not-native-success.json', claimed), expected=2)
            self.assertEqual(self.registry.read(), snapshot)
            released = self.guard.release(self.registry, 'fixture', 'Manual replay-safe final release',
                                          policy=self.policy, control_checkout=self.root)
            self.assertEqual(released['record']['lifecycle']['state'], 'closed')
            self.cli_lifecycle('apply', '--plan', self.cli_input('post-manual-plan.json', plan))
            self.cli_lifecycle('reconcile-owner', '--amendment', result['amendment'],
                '--result', self.cli_input('manual-replay.json', result))
            final = self.registry.get('fixture')
            for item in decision['artifacts']:
                self.assertEqual([e for e in final['cleanup']['operations'] if e['artifact_id'] == item['id']], per_artifact[item['id']])
            self.assertEqual([e for e in final['cleanup']['operations'] if e['event'] == 'native_ack'],
                             [e for e in original['cleanup']['operations'] if e['event'] == 'native_ack'])

    def test_scoped_bundle_ref_must_match_accepted_oid(self):
        for conflicting in (True, False):
            with self.subTest(conflicting=conflicting), self.world():
                decision, result, _ = self.manual_fixture(scope_local_ref=True)
                self.git(self.root, 'update-ref', 'refs/tags/accepted-source', self.head)
                refs = ['refs/tags/accepted-source']
                if conflicting:
                    tree = self.git(self.root, 'rev-parse', self.head + '^{tree}')
                    later = self.git(self.root, 'commit-tree', tree, '-p', self.head, '-m', 'Post-merge same-tree source work')
                    self.assertNotEqual(later, self.head)
                    self.git(self.root, 'update-ref', 'refs/heads/' + self.topic, later)
                    refs.append('refs/heads/' + self.topic)
                else:
                    refs.append('refs/heads/trunk')
                bundle = self.area / ('contradictory.bundle' if conflicting else 'unrelated-target.bundle')
                self.git(self.root, 'bundle', 'create', str(bundle), *refs)
                if conflicting:
                    self.git(self.root, 'update-ref', '-d', 'refs/heads/' + self.topic, later)
                result['recovery']['bundle'] = self.pointer(bundle)
                snapshot = self.registry.read()
                self.cli_lifecycle('reconcile-owner', '--amendment', result['amendment'],
                    '--result', self.cli_input('ref-bound-result.json', result), expected=2 if conflicting else 0)
                if conflicting:
                    self.assertEqual(self.registry.read(), snapshot)
                else:
                    self.assertTrue(self.cli_lifecycle('status')['cleanup_complete'])
    def test_request06_installed_policy_fresh_process(self):
        """T-150-06: real installer -> saved config -> fresh installed CLI owner.

        Integration note: append to DeferredDispositionTests; do not inherit
        InstallationTests. PRODUCT is selected by FLIGHTCHECK_PRODUCT_ROOT.
        Requires the normal fixture Git/gh shim plus loopback for installer
        verification. No normalize()/record() fixture override supplies policy.
        """
        import hashlib
        import shutil
        import stat
        import subprocess
        import sys
        from checkout_guard_cases import PRODUCT

        for choice in ('allow', 'deny', 'absent'):
            with self.subTest(persisted_setup_choice=choice), self.fixture():
                self.prepare_base()
                self.transport()
                self.topic = 'installed-primary'
                self.source = self.area / 'installed-project'
                # Native Git fixture selection, deliberately without worktree()
                # or configure(): the actual installer writes project.json.
                self.git(self.root, 'worktree', 'add', '-q', '-b', self.topic, str(self.source), self.base)
                pinned = self.area / 'pinned-flightcheck-source'
                pinned.mkdir()
                manifest = json.loads((PRODUCT / 'setup/manifest.json').read_text())
                for name in sorted({row[0] for row in manifest['files']}):
                    destination = pinned / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(PRODUCT / name, destination)
                self.git(pinned, 'init', '-q', '--template=', '-b', 'trunk')
                for key, value in (('user.email', 'fixture@example.invalid'), ('user.name', 'Persisted setup fixture'),
                                   ('core.hooksPath', os.devnull), ('commit.gpgsign', 'false')):
                    self.git(pinned, 'config', key, value)
                self.git(pinned, 'add', '.')
                self.git(pinned, 'commit', '-qm', 'Pinned intended product bytes')
                self.assertEqual(self.git(pinned, 'status', '--porcelain'), '')
                policy = DeferredDispositionCases.policy()
                preferences = {'local_branches': False, 'remote_branches': False, 'temporary_worktrees': False,
                               'retained_artifacts': []}
                if choice != 'absent':
                    preferences['deferred_disposition'] = policy if choice == 'allow' else False
                owner_reference = 'Owner confirms persisted ' + choice + ' deferred-disposition setup'
                checks_marker = self.area / 'configured-check-must-not-run'
                choices = {'python': sys.executable, 'evidence_dir': str(self.area / 'retained-evidence'),
                    'nit_tracker': 'Private fixture notes', 'policy_reference': owner_reference,
                    'default_branch': 'trunk', 'protected_branches': ['trunk', 'release'],
                    'checkout_policy': {'mode': 'worktree-required', 'git_fallback': False},
                    'cleanup_policy': preferences,
                    'checks': [{'name': 'Recorded only', 'phase': 'cheap', 'command': [sys.executable, '-B', '-c',
                        'from pathlib import Path;Path(' + repr(str(checks_marker)) + ').write_text("bad")']}]}
                choices_path = self.area / 'setup-choices.json'
                choices_path.write_text(json.dumps(choices)); choices_path.chmod(0o600)
                environment = dict(self.env, FLIGHTCHECK_INSTALLER_STATE_DIR=str(self.area / 'installer-state'))
                # No ambient selected flight/session or user's global client
                # configuration participates in the child process.
                for name in ('PYTHONPATH', 'FLIGHTCHECK_PRODUCT_ROOT', 'FLIGHTCHECK_ORIGINAL_ROOT'):
                    environment.pop(name, None)
                installed = self.source / '.flightcheck/install.py'
                def execute(arguments, expected=0, *, parse=True):
                    command = [sys.executable, '-B', *map(str, arguments)]
                    completed = subprocess.run(command, cwd=self.root, env=environment,
                        capture_output=True, text=True, timeout=60)
                    self.assertEqual(completed.returncode, expected,
                        json.dumps(command) + '\n' + completed.stdout + completed.stderr)
                    return json.loads(completed.stdout) if parse else completed.stdout
                applied = execute([pinned / 'setup/install.py', 'apply', '--target', self.source,
                    '--agent', 'both', '--config', choices_path])
                self.assertEqual(applied['status'], 'ready_for_client_probe')
                self.assertEqual(applied['runtime']['card_http'], 'passed')
                config_path = self.source / '.flightcheck/project.json'
                persisted_bytes = config_path.read_bytes()
                persisted = json.loads(persisted_bytes)
                field = persisted['_flightcheck']['fields']['cleanup_policy']
                self.assertIs(field['confirmed'], True)
                if choice == 'absent':
                    self.assertNotIn('deferred_disposition', persisted['cleanup_policy'])
                else:
                    self.assertEqual(persisted['cleanup_policy']['deferred_disposition'], preferences['deferred_disposition'])
                self.assertFalse(checks_marker.exists())
                self.git(self.source, 'add', '.')
                self.git(self.source, 'commit', '-qm', 'Accepted installed-project fixture source')
                self.head = self.git(self.source, 'rev-parse', 'HEAD')
                self.git(self.root, 'merge', '--no-ff', '--no-edit', self.topic)
                self.merge = self.git(self.root, 'rev-parse', 'HEAD')
                self.git(self.root, 'push', '--quiet', 'origin', 'refs/heads/trunk:refs/heads/trunk')
                # Fresh CLI provider lookup is served by fixture metadata, not
                # by patching lifecycle delivery in the test's Python process.
                delivery = {'repository': 'fixture/repo', 'merged': True, 'source_base': self.base,
                    'head': self.head, 'head_ref': self.topic, 'merge_commit': self.merge, 'target': 'trunk',
                    'method': 'merge', 'pull_request': 181}
                provider = json.loads(self.provider_control.read_text()); provider['delivery'] = delivery
                self.provider_control.write_text(json.dumps(provider))
                gh = self.area / 'tools/gh'
                text = gh.read_text()
                old = " elif e=='repos/fixture/repo/rulesets?includes_parents=true&per_page=100&page=1':v=[]\n"
                self.assertIn(old, text)
                text = text.replace(old, old + " elif e=='repos/fixture/repo/pulls/181':v=c['delivery']\n")
                gh.write_text(text)
                # Every generated ignored asset has exact known producer bytes,
                # modes and an external copy, including all installed helpers.
                ignored = self.git(self.source, 'ls-files', '--others', '--ignored', '--exclude-standard', '-z')
                ignored_names = [name for name in ignored.split('\0') if name]
                preserved = self.area / 'preserved-installed-assets'; preserved.mkdir(mode=0o700)
                rows = []
                for number, name in enumerate(sorted(ignored_names)):
                    original = self.source / name
                    self.assertTrue(original.is_file() and not original.is_symlink(), name)
                    target = preserved / ('asset-' + str(number))
                    shutil.copyfile(original, target)
                    mode = stat.S_IMODE(original.stat().st_mode); target.chmod(mode)
                    rows.append({'path': name, 'mode': mode, 'sha256': hashlib.sha256(original.read_bytes()).hexdigest(),
                                 'copy': str(target)})
                producer = self.evidence('installed-producer.json', {'schema': 1, 'kind': 'generated-private-assets',
                    'flight': 'fixture', 'checkout': str(self.source), 'reference': owner_reference,
                    'source': 'Actual pinned installer applied the exact isolated project assets',
                    'files': [{key: row[key] for key in ('path', 'mode', 'sha256')} for row in rows]})
                preservation = {'flight': 'fixture', 'checkout': str(self.source), 'producer': producer, 'files': rows}
                preservation_path = self.area / 'preservation.json'; preservation_path.write_text(json.dumps(preservation))
                proof = self.handoff()
                caller = {'client': 'codex', 'available': True, 'safely_left': False, 'protected': True,
                    'primary_checkout': str(self.source), 'reference': 'Sanitized actual primary fixture observation',
                    'handoff': proof, 'allow_deferred': True, 'retention': policy, 'claimed_eligible': True}
                caller_path = self.area / 'caller-state.json'; caller_path.write_text(json.dumps(caller))
                observation_path = self.area / 'native-selection.json'
                observation_path.write_text(json.dumps({'client': 'codex', 'session': 'session-1',
                    'available': True, 'selection': 'native', 'capabilities': {'qualification': 'Sanitized fixture only'}}))
                decision_path = self.area / 'adoption-decision.json'
                decision_path.write_text(json.dumps({'reference': owner_reference}))
                record_path = self.area / 'adoption-record.json'
                inventory_path = self.area / 'inventory.json'
                driver = self.area / 'read-installed-config.py'
                driver.write_text('''import json,sys
from pathlib import Path
target,control,registry,head,record_path,inventory_path,reference=sys.argv[1:]
sys.path.insert(0,str(Path(target)/'.flightcheck/scripts'))
import project_config,flight_associations
snapshot=project_config.snapshot(target)
inventory=[{'id':'installed-primary','kind':'worktree','identity':target,'owned_ignored_prefixes':['.flightcheck/']}]
record={'schema':1,'flight':'fixture','task':'fixture','card':'fixture',
 'repository':flight_associations.repository_identity(control,'fixture/repo'),'issues':[81],'pull_requests':[181],
 'client':{'name':'codex','sessions':['session-1']},'checkout':{'path':target,'branch':'installed-primary',
 'commit':head,'kind':'disposable-temporary','management':'native'},'children':[],
 'configuration':snapshot,'grants':{'delivery':[],'cleanup':[{'authority':'owner','reference':reference,'inventory':inventory}]},
 'lifecycle':{'state':'active','disposition':'pending'},'delivery':{'target':'trunk'}}
for path,value in ((record_path,record),(inventory_path,inventory)):
 p=Path(path);p.write_text(json.dumps(value));p.chmod(0o600)
print(json.dumps({'configuration':snapshot,'registry':registry}))
''')
                loaded = execute([driver, self.source, self.root, self.registry.directory, self.head,
                    record_path, inventory_path, owner_reference])
                self.assertEqual(loaded['configuration']['revision'], hashlib.sha256(persisted_bytes).hexdigest())
                execute([installed, 'checkout', 'adopt', '--checkout', self.source, '--registry', self.registry.directory,
                    '--record', record_path, '--base', self.base, '--client-observation', observation_path,
                    '--decision', decision_path])
                execute([installed, 'lifecycle', 'register', '--checkout', self.root, '--registry', self.registry.directory,
                    '--flight', 'fixture', '--inventory', inventory_path, '--reference', owner_reference])
                # The following plan and release each load installed modules and
                # Registry from disk in a new process. No test override supplies
                # policy, delivery, normalization or an accepted plan result.
                trace_start = len(self.git_calls.read_text().splitlines())
                report = execute([installed, 'lifecycle', 'plan', '--checkout', self.root, '--registry', self.registry.directory,
                    '--flight', 'fixture', '--client-state', caller_path, '--preservation', preservation_path],
                    expected=0 if choice == 'allow' else 2)
                initial_raw = json.loads(self.registry.path.read_bytes())
                initial = next(x for x in initial_raw['records'] if x['flight'] == 'fixture')
                if choice == 'allow':
                    self.assertEqual(initial['grants']['retention'], policy)
                    self.assertEqual(initial['cleanup']['registration']['retention_policy'], policy)
                    self.assertTrue(report['disposition_complete'])
                    self.assertFalse(report['cleanup_complete'])
                    self.assertEqual(report['artifacts'][0]['reason_code'], 'deferred_primary')
                else:
                    self.assertNotIn('retention', initial['grants'])
                    self.assertNotIn('retention_policy', initial['cleanup']['registration'])
                    self.assertFalse(report['disposition_complete'])
                released = execute([installed, 'checkout', 'release', '--registry', self.registry.directory,
                    '--flight', 'fixture', '--reference', 'Accepted persisted-policy fixture handoff',
                    '--control-checkout', self.root, '--client-state', caller_path, '--preservation', preservation_path],
                    expected=0 if choice == 'allow' else 2)
                final_raw = json.loads(self.registry.path.read_bytes())
                final = next(x for x in final_raw['records'] if x['flight'] == 'fixture')
                self.assertEqual(final['lifecycle']['state'], 'closed' if choice == 'allow' else 'active')
                self.assertEqual(final['client'], {'name': 'codex', 'sessions': ['session-1']})
                self.assertEqual(final['configuration']['revision'], loaded['configuration']['revision'])
                self.assertEqual(config_path.read_bytes(), persisted_bytes)
                self.assertTrue(self.source.exists())
                self.assertFalse(checks_marker.exists())
                self.assertEqual(final['cleanup']['operations'], [])
                calls = [json.loads(line)['args'] for line in self.git_calls.read_text().splitlines()[trace_start:]]
                for argv in calls:
                    self.assertFalse(set(argv) & {'fetch', 'prune', 'push', 'update-ref', 'archive', 'remove', 'switch'}, argv)
                if choice != 'allow':
                    self.assertEqual(final_raw, initial_raw, 'Denied/absent policy must preserve exact persisted ownership')

    def test_request04_attachment_preserves_original_native_authority(self):
        # Sanitized current model of accepted live attachment/refusal evidence:
        # links expose a target; only the native owning task can archive it.
        # This deterministic engine is not a new native-client qualification.
        for actor in ('attached-task', 'native-owner'):
            with self.subTest(actor=actor), self.world():
                original = self.registry.get('fixture')
                plan = self.plan()
                links, attempts, removals = [], [], []
                native_owner = original['client']['sessions'][0]
                def attach(caller, path):
                    link = {'caller': caller, 'path': str(path), 'native_owner': native_owner}
                    links.append(link)
                    return link
                link = attach('attached-task', self.source)
                self.assertEqual(self.registry.get('fixture'), original)
                with self.assertRaises(ValueError):
                    self.guard.verify(self.source, self.registry, 'fixture', policy=self.policy,
                        session={'client': 'codex', 'session': link['caller']}, phase='delivery')
                def native_archive(request):
                    caller = link['caller'] if actor == 'attached-task' else native_owner
                    attempts.append({'caller': caller, 'native_owner': native_owner, 'request': copy.deepcopy(request)})
                    if caller != native_owner:
                        return {'client': 'codex', 'path': str(self.source), 'operation_id': request['operation_id'],
                                'success': False, 'caller_session': caller, 'owner_session': native_owner,
                                'reason': 'Native owning-task protection; attachment grants no archival rights'}
                    value = self.remove_native(request); removals.append(str(self.source))
                    return dict(value, caller_session=caller, owner_session=native_owner)
                result = self.apply(plan, native_cleanup=native_archive)
                current = self.registry.get('fixture')
                self.assertEqual(current['client'], original['client'])
                self.assertEqual(current['checkout'], original['checkout'])
                self.assertEqual(current['grants'], original['grants'])
                self.assertEqual(current['cleanup']['frozen_binding'], plan['binding'])
                self.assertEqual(len(attempts), 1)
                events = [x for x in current['cleanup']['operations'] if x.get('event') == 'native_ack']
                self.assertEqual(len(events), 1)
                if actor == 'attached-task':
                    self.assertEqual(removals, [])
                    self.assertTrue(self.source.exists())
                    self.assertFalse(result['complete'])
                    self.assertEqual(events[0]['state'], 'failed')
                    self.assertEqual(events[0]['operation_state'], 'failed')
                    self.assertEqual(events[0]['result']['caller_session'], 'attached-task')
                    self.assertEqual(self.life._local_ref(self.root, 'refs/heads/' + self.topic), self.head)
                    self.assertIsNone(self.remote_tip(), 'Native ownership protection leaves independent remote cleanup eligible')
                    self.assertEqual(self.guard.verify(self.source, self.registry, 'fixture', policy=self.policy)['flight'], 'fixture')
                else:
                    self.assertEqual(removals, [str(self.source)])
                    self.assertFalse(self.source.exists())
                    self.assertTrue(result['cleanup_complete'])
                    self.assertEqual(events[0]['state'], 'removed')
