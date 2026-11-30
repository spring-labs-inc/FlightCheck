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
import tarfile
import unittest
from unittest.mock import patch

from lifecycle_cases import LifecycleCases


class DeferredDispositionTests(LifecycleCases, unittest.TestCase):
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
        plan = self.plan()
        self.apply(plan, native_cleanup=lambda request: dict(request, success=False, reason='Native primary owner refusal'))
        record = self.registry.get('fixture')
        binding = record['cleanup']['frozen_binding']
        proof = self.handoff()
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

    def independent_worker(self):
        path = self.area / 'independent-worker'
        branch = 'independent-integrated-worker'
        self.git(self.root, 'worktree', 'add', '-q', '-b', branch, str(path), self.head)
        record = self.record(self.source)
        for key in ('checkout_guard', 'cleanup'):
            record.pop(key, None)
        record.update(flight='independent', task='independent', card='independent', issues=[999], pull_requests=[])
        record['checkout'].update(path=str(path), branch=branch, commit=self.head, management='manual', kind='disposable-temporary')
        values = copy.deepcopy(record['configuration']['values']); values.pop(self.config.META, None)
        values['checkout_policy'].update(git_fallback=True, fallback_reference='Fixture owner explicitly grants independent Git-managed worker')
        values = self.config.normalize(path, values, {'default_branch': 'trunk'}, origin='setup')
        record['configuration'] = {'revision': self.config.revision(self.config.encoded(values)), 'values': values}
        inventory = [{'id': 'independent-worker', 'kind': 'worktree', 'identity': str(path), 'git_managed': True},
                     {'id': 'independent-ref', 'kind': 'local_branch', 'identity': 'refs/heads/' + branch}]
        reference = 'Fixture owner grants exact independent integrated worker cleanup'
        record['grants'] = {'cleanup': [{'authority': 'owner', 'reference': reference, 'inventory': inventory}], 'delivery': []}
        observation = dict(self.observation, selection='manual')
        self.guard.adopt(path, self.registry, record, base=self.base, client_observation=observation,
                         decision={'reference': reference, 'dependent_flight': True}, policy=self.policy)
        self.life.register_cleanup(self.root, self.registry, 'independent', inventory=inventory, reference=reference)
        delivery = copy.deepcopy(self.delivery)
        plan = self.life.plan(self.root, self.registry, 'independent', delivery=delivery, policy=self.policy,
                              client_state=self.client_state)
        return path, plan, delivery, copy.deepcopy(self.client_state)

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
        # The original eligibility path must keep checking current data. Global
        # delivery failure is scoped to its own flight; unrelated work is intact.
        for drift in ('dirty', 'locked', 'source', 'private', 'owner', 'protection', 'integration', 'active', 'preservation', 'ref_oid'):
            with self.subTest(drift=drift), self.world():
                planned = self.plan()
                independent, independent_plan, independent_delivery, independent_client = self.independent_worker()
                unrelated = self.worktree(self.area / 'unrelated', 'unrelated-topic')
                unrelated_before = self.snapshot([unrelated])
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
                else: self.delivery['merged'] = False
                calls = []
                selected = self.row(planned, 'remote_branch')['id'] if drift == 'ref_oid' else None
                self.client_state['claimed_eligible'] = True
                result = self.apply(planned, artifact_id=selected, native_cleanup=lambda request: calls.append(request))
                self.assertFalse(calls, result)
                self.assertTrue(self.source.exists())
                if drift in ('dirty', 'locked', 'source', 'private', 'active', 'preservation'):
                    self.assertIsNone(self.remote_tip(), 'Per-artifact A hold must not prevent independent eligible same-flight remote cleanup')
                self.assertEqual(self.snapshot([unrelated]), unrelated_before)
                other = self.life.apply(self.root, self.registry, 'independent', independent_plan,
                                       delivery=independent_delivery, policy=self.policy, client_state=independent_client)
                self.assertTrue(other['cleanup_complete'], other)
                self.assertFalse(independent.exists())
        with self.world():
            result = self.apply(self.plan(), native_cleanup=self.remove_native)
            self.assertTrue(result['cleanup_complete'])
            self.assertFalse(self.source.exists())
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
