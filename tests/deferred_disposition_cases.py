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
import sys
import tarfile
import unittest
from unittest.mock import patch

from lifecycle_cases import LifecycleCases, PRODUCT


class DeferredDispositionCases(LifecycleCases):
    deferred = None
    extra_unknown = False

    def record(self, *args, **kwargs):
        record = super().record(*args, **kwargs)
        if self.deferred is not None:
            values = copy.deepcopy(record['configuration']['values'])
            values.pop(self.config.META, None)
            values['cleanup_policy']['deferred_disposition'] = self.deferred
            values['policy_reference'] = 'Fixture owner explicitly approves persistent deferred handoff'
            values = self.config.normalize(args[0], values, {'default_branch': 'trunk'}, origin='setup')
            record['configuration'] = {'revision': self.config.revision(self.config.encoded(values)), 'values': values}
        return record

    def inventory(self, *args, **kwargs):
        result = super().inventory(*args, **kwargs)
        if self.extra_unknown:
            result.append({'id': 'unknown-B', 'kind': 'native_operation', 'identity': 'native-request-B',
                           'client': 'codex', 'requested_name': 'unresolved-B', 'outcome': 'unknown',
                           'observation_reference': 'Actual fixture native request has no known physical target',
                           'reservations': {'paths': [], 'refs': ['refs/heads/unresolved-B'], 'names': ['unresolved-B']}})
        return result

    @staticmethod
    def policy():
        return {'schema': 1, 'authority': 'owner', 'reference': 'Fixture setup owner decision',
                'allowed_reasons': {reason: {'next_action': 'Independent maintenance revalidates exact scoped cleanup',
                                            'responsible': 'Fixture owner'}
                                    for reason in ('deferred_primary', 'client_protection', 'checked_out', 'native_failed', 'native_unknown')}}

    def pointer(self, path):
        return {'reference': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

    def evidence(self, name, value):
        directory = self.area / 'private-handoff'; directory.mkdir(exist_ok=True); directory.chmod(0o700)
        path = directory / name
        path.write_text(json.dumps(value, sort_keys=True) + '\n'); path.chmod(0o600)
        return self.pointer(path)

    def handoff(self):
        native_review = self.evidence('accepted-review.json', {'fixture': 'Accepted source review, no replay'})
        acceptance = self.evidence('source-acceptance.json', {'accepted': True, 'source_head': self.head,
            'reference': 'Fixture accepted original source/check/review', 'evidence': [native_review]})
        result = {'flight': 'fixture', 'source_head': self.head, 'source_acceptance': acceptance}
        for kind in ('helper_runtime', 'card_history', 'private_preservation'):
            retained = self.evidence(kind + '-bytes.json', {'kind': kind, 'bytes': 'retained independent fixture runtime/history'})
            result[kind] = self.evidence(kind + '.json', {'schema': 1, 'flight': 'fixture', 'kind': kind,
                                                         'verified': True, 'files': [retained]})
        return result

    def manual_fixture(self, scope_local_ref=False):
        proof = self.handoff()
        self.client_state['handoff'] = proof
        plan = self.plan()
        self.apply(plan, native_cleanup=lambda request: dict(request, success=False, reason='Native primary owner refusal'))
        # Account for independently eligible remote cleanup before the later
        # reconciliation/release window; do not retry the refused native call.
        remote = next((x for x in plan['artifacts'] if x['kind'] == 'remote_branch'), None)
        if remote is not None:
            self.apply(self.plan(), artifact_id=remote['id'])
        record = self.registry.get('fixture')
        binding = record['cleanup']['frozen_binding']
        return self.owner_cli_fixture(record, proof, scope_local_ref=scope_local_ref)

    def owner_cli_fixture(self, record, proof, scope_local_ref=False):
        """Actual disposable owner action after native refusal OR deferred close."""
        binding = record['cleanup']['frozen_binding']
        item = next(x for x in record['cleanup']['inventory'] if x['kind'] == 'worktree')
        scoped = {'id': item['id'], 'identity': item['identity'], 'expected_oid': self.head, 'git_dir': item['git_dir']}
        decision = {'schema': 1, 'authority': 'owner', 'kind': 'manual-removal', 'flight': 'fixture',
                    'reference': 'Fixture owner separately authorizes and performs exact external cleanup',
                    'original_binding_sha256': self.life._hash(binding), 'source_head': self.head,
                    'artifacts': [scoped], 'handoff': proof}
        directory = self.area / 'manual-recovery'; directory.mkdir(); directory.chmod(0o700)
        bundle = directory / 'history.bundle'; self.git(self.source, 'bundle', 'create', str(bundle), 'HEAD')
        archive = directory / 'worktree.tar.gz'
        manifest = []
        for path in sorted(self.source.rglob('*')):
            if path.is_file() and not path.is_symlink():
                manifest.append({'path': str(path.relative_to(self.source)), 'mode': stat.S_IMODE(path.stat().st_mode),
                                 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
        with tarfile.open(archive, 'w:gz') as tar:
            for entry in manifest:
                tar.add(self.source / entry['path'], arcname=entry['path'], recursive=False)
        manifest_pointer = self.evidence('archive-baseline.json', {'flight': 'fixture', 'source_head': self.head, 'files': manifest})
        self.git(self.root, 'worktree', 'remove', str(self.source))
        if scope_local_ref:
            local = next(x for x in record['cleanup']['inventory'] if x['kind'] == 'local_branch')
            self.git(self.root, 'update-ref', '-d', local['identity'], self.head)
            decision['artifacts'].append({'id': local['id'], 'identity': local['identity'], 'expected_oid': self.head})
        amended = self.life.amend_owner(self.root, self.registry, 'fixture', decision)
        observation = self.evidence('owner-observation.json', {'flight': 'fixture', 'source_head': self.head,
            'artifacts': decision['artifacts'], 'removed_by_owner': True, 'preservation_verified': True,
            'owner_action_reference': 'Actual fixture CLI removal and independently verified original archive'})
        result = {'schema': 1, 'flight': 'fixture', 'amendment': amended['amendment'], 'method': 'owner_cli',
                  'native_archive_performed': False, 'observation': observation,
                  'recovery': {'bundle': self.pointer(bundle), 'archive': self.pointer(archive), 'manifest': manifest_pointer}}
        return decision, result, record

    def reconcile(self, result):
        return self.life.reconcile_owner(self.root, self.registry, 'fixture', result['amendment'], result,
                                         delivery=self.delivery, policy=self.policy)

    def ref_only_manual_fixture(self, kind):
        """Preserve the live source owner; independently remove only one ref."""
        proof = self.handoff()
        self.client_state['handoff'] = proof
        if kind == 'local_branch':
            self.git(self.source, 'switch', '--detach', self.head)
            self.guard.reconcile(self.registry, 'fixture', self.source,
                'Owner observed safely detached original native checkout before ref maintenance',
                client_observation=self.observation, policy=self.policy)
        planned = self.plan()
        self.assertEqual([x['kind'] for x in planned['artifacts']], [kind])
        self.assertEqual(planned['artifacts'][0]['state'], 'eligible')
        execute = self.life._git
        def refused(root, *args, **kwargs):
            if args[0] in ('update-ref', 'push'):
                return subprocess.CompletedProcess(['git', *args], 1, b'', b'Known fixture CLI refusal')
            return execute(root, *args, **kwargs)
        with patch.object(self.life, '_git', side_effect=refused):
            self.assertFalse(self.apply(planned)['complete'])
        record = self.registry.get('fixture')
        item = record['cleanup']['inventory'][0]
        scoped = {key: item[key] for key in ('id', 'identity')}
        scoped['expected_oid'] = self.head
        if kind == 'remote_branch':
            scoped['endpoint'] = item['endpoint']
        decision = {'schema': 1, 'authority': 'owner', 'kind': 'manual-removal', 'flight': 'fixture',
            'reference': 'Owner independently completes only this exact ref cleanup',
            'original_binding_sha256': self.life._hash(record['cleanup']['frozen_binding']),
            'source_head': self.head, 'artifacts': [scoped], 'handoff': proof}
        directory = self.area / 'ref-recovery'; directory.mkdir(mode=0o700)
        bundle = directory / 'history.bundle'; self.git(self.source, 'bundle', 'create', str(bundle), 'HEAD')
        archive = directory / 'source.tar.gz'
        files = [{'path': str(path.relative_to(self.source)), 'mode': stat.S_IMODE(path.stat().st_mode),
                  'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                 for path in sorted(self.source.rglob('*')) if path.is_file() and not path.is_symlink()]
        with tarfile.open(archive, 'w:gz') as tar:
            for row in files:
                tar.add(self.source / row['path'], arcname=row['path'], recursive=False)
        manifest = self.evidence('ref-recovery-baseline.json', {'flight': 'fixture', 'source_head': self.head, 'files': files})
        if kind == 'local_branch':
            self.git(self.root, 'update-ref', '-d', item['identity'], self.head)
        else:
            self.git(self.root, 'push', '--quiet', '--force-with-lease=' + item['identity'] + ':' + self.head,
                     'origin', ':' + item['identity'])
        amended = self.life.amend_owner(self.root, self.registry, 'fixture', decision)
        observation = self.evidence('ref-owner-observation.json', {'flight': 'fixture', 'source_head': self.head,
            'artifacts': [scoped], 'removed_by_owner': True, 'preservation_verified': True,
            'owner_action_reference': 'Actual disposable fixture owner CLI removed only the exact ref'})
        result = {'schema': 1, 'flight': 'fixture', 'amendment': amended['amendment'], 'method': 'owner_cli',
            'native_archive_performed': False, 'observation': observation,
            'recovery': {'bundle': self.pointer(bundle), 'archive': self.pointer(archive), 'manifest': manifest}}
        self.reconcile(result)
        eligible = self.plan()
        self.assertTrue(eligible['cleanup_complete'])
        return result, eligible

    def cli_lifecycle(self, action, *arguments, expected=0):
        command = [sys.executable, '-B', str(PRODUCT / 'setup/install.py'), 'lifecycle', action,
                   '--checkout', str(self.root), '--registry', str(self.registry.directory), '--flight', 'fixture',
                   *map(str, arguments)]
        run = subprocess.run(command, cwd=self.root, env=self.env, capture_output=True, text=True, timeout=50)
        self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def cli_input(self, name, value):
        return self.evidence(name, value)['reference']

    def assert_unknown_reservation(self, record, expected):
        row = next(x for x in self.associations.retained_artifacts(record) if x['id'] == expected['id'])
        self.assertEqual(row['operation_state'], 'unknown')
        self.assertEqual(row['reservations'], expected['reservations'])
        for ref in expected['reservations']['refs']:
            self.assertTrue(self.associations.reservation_conflicts(record, ref=ref))

    def independent_worker(self):
        path = self.area / 'independent-worker'
        branch = 'independent-integrated-worker'
        source_base = self.git(self.root, 'rev-parse', 'HEAD')
        self.git(self.root, 'worktree', 'add', '-q', '-b', branch, str(path), source_base)
        head = self.commit(path, 'independent-delivery.txt')
        self.assertNotEqual(head, self.head)
        self.git(path, 'push', '--quiet', 'origin', 'HEAD:refs/heads/' + branch)
        self.git(self.root, 'merge', '--no-ff', '--no-edit', branch)
        merge = self.git(self.root, 'rev-parse', 'HEAD')
        self.assertNotEqual(merge, self.merge)
        self.git(self.root, 'push', '--quiet', 'origin', 'refs/heads/trunk:refs/heads/trunk')
        self.git(self.root, 'update-ref', 'refs/remotes/origin/trunk', merge)
        delivery = {'repository': 'fixture/repo', 'merged': True, 'source_base': source_base,
                    'head': head, 'head_ref': branch, 'merge_commit': merge, 'target': 'trunk', 'method': 'merge', 'pull_request': 182}
        record = self.record(self.source)
        for key in ('checkout_guard', 'cleanup'):
            record.pop(key, None)
        record.update(flight='independent', task='independent', card='independent', issues=[999], pull_requests=[182])
        record['checkout'].update(path=str(path), branch=branch, commit=head, management='manual', kind='disposable-temporary')
        values = copy.deepcopy(record['configuration']['values']); values.pop(self.config.META, None)
        values['cleanup_policy'].pop('deferred_disposition', None)
        values['checkout_policy'].update(git_fallback=True, fallback_reference='Fixture owner explicitly grants independent Git-managed worker')
        values = self.config.normalize(path, values, {'default_branch': 'trunk'}, origin='setup')
        record['configuration'] = {'revision': self.config.revision(self.config.encoded(values)), 'values': values}
        inventory = [{'id': 'independent-worker', 'kind': 'worktree', 'identity': str(path), 'git_managed': True},
                     {'id': 'independent-ref', 'kind': 'local_branch', 'identity': 'refs/heads/' + branch},
                     {'id': 'independent-remote', 'kind': 'remote_branch', 'identity': 'refs/heads/' + branch, 'remote': 'origin'}]
        reference = 'Fixture owner grants only independently accepted source182 and exact B cleanup'
        record['grants'] = {'cleanup': [{'authority': 'owner', 'reference': reference, 'inventory': inventory}],
                            'delivery': [{'authority': 'owner', 'reference': reference, **delivery}]}
        observation = dict(self.observation, selection='manual')
        self.guard.adopt(path, self.registry, record, base=source_base, client_observation=observation,
                         decision={'reference': reference, 'dependent_flight': True}, policy=self.policy)
        self.life.register_cleanup(self.root, self.registry, 'independent', inventory=inventory, reference=reference)
        plan = self.life.plan(self.root, self.registry, 'independent', delivery=delivery, policy=self.policy,
                              client_state=self.client_state)
        return path, plan, delivery, copy.deepcopy(self.client_state)
