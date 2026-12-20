"""Native guard, recorder and isolated-fixture witnesses for contributor cost."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from checkout_guard_cases import PRODUCT
from deferred_disposition_cases import DeferredDispositionCases
from contributor_driver import invalidated_proof


class ContributorEfficiencyTests(DeferredDispositionCases, unittest.TestCase):
    def setUp(self):
        scripts = str(PRODUCT / "workflow/scripts")
        sys.path.insert(0, scripts)
        self.addCleanup(lambda: sys.path.remove(scripts))

    def _record(self, path, gate, inputs, candidate=None, code=None, dependencies=(), *, command=None):
        directory = self.area / 'recorded-checks'
        probe = [sys.executable, '-B', '-c',
                 "import hashlib,json,sys;from pathlib import Path;print(json.dumps({p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in sys.argv[1:]},sort_keys=True))",
                 *map(str, inputs)]
        argv = [sys.executable, '-B', str(PRODUCT / 'workflow/scripts/capture_check.py'),
                '--evidence-dir', str(directory), '--create-evidence-dir', '--candidate',
                candidate or self.git(path, 'rev-parse', 'HEAD'), '--scope', gate,
                '--checkout-binding', json.dumps({'registry': str(self.registry.directory), 'flight': 'fixture'}),
                '--gate', gate, '--owner', 'controller', '--fingerprint-command', json.dumps(probe)]
        if dependencies is not None:
            argv += ['--configuration-dependencies', json.dumps(list(dependencies))]
        argv += ['--', *(command or [sys.executable, '-B', '-c', code or "print('Native selected check passed')"])]
        result = subprocess.run(argv, cwd=path, env=self.env, text=True, capture_output=True, timeout=45)
        return result, directory

    def test_seed_keys_and_mutable_isolation(self):
        # This loads the fixture SUT from the explicit product, not the current
        # overlay on both sides of an original/current comparison.
        path = PRODUCT / 'tests/checkout_guard_cases.py'
        spec = importlib.util.spec_from_file_location('seed_product_cases', path)
        product = importlib.util.module_from_spec(spec); spec.loader.exec_module(product)
        class SeedCase(product.CheckoutCases, unittest.TestCase):
            pass
        case = SeedCase(); self.addCleanup(case.doCleanups)
        with tempfile.TemporaryDirectory(prefix='flightcheck-seed-private-xdg-') as private_xdg, \
                patch.dict(os.environ, XDG_CONFIG_HOME=private_xdg, GIT_ATTR_NOSYSTEM='1'), \
                case.fixture():
            original_run = product.subprocess.run
            calls = []
            def counted(argv, *args, **kwargs):
                calls.append(argv)
                return original_run(argv, *args, **kwargs)
            # Observe native Git without changing the qualified producer.
            with patch.object(product.subprocess, 'run', side_effect=counted):
                a = case.repo(case.area / 'a')
                b = case.repo(case.area / 'b')
                self.assertEqual(sum('init' in args for args in calls), 0)
                # B was constructed before A's mutation; C is constructed
                # afterward. Both creation orders must retain initial state.
                (a / 'existing.txt').write_text('A unfinished private mutation\n')
                case.git(a, 'config', 'fixture.private', 'A')
                c = case.repo(case.area / 'c')
                self.assertEqual((b / 'existing.txt').read_text(), 'owner file\n')
                self.assertEqual((c / 'existing.txt').read_bytes(), (b / 'existing.txt').read_bytes())
                self.assertNotIn('fixture.private', case.git(c, 'config', '--list'))
                case.git(b, 'update-ref', 'refs/heads/B-only', 'HEAD')
                self.assertNotIn('B-only', case.git(c, 'show-ref'))
                self.assertFalse((a / '.git/objects/info/alternates').exists())
                self.assertNotEqual((a / '.git').resolve(), (b / '.git').resolve())
                before_miss = sum('init' in args for args in calls)
                case.env['GIT_CONFIG_COUNT'] = '1'
                case.env['GIT_CONFIG_KEY_0'], case.env['GIT_CONFIG_VALUE_0'] = 'core.autocrlf', 'false'
                case.repo(case.area / 'changed-input')
                self.assertEqual(sum('init' in args for args in calls) - before_miss, 1, calls)
            seed_path = PRODUCT / 'tests/fixture_seed.py'
            self.assertTrue(seed_path.is_file(), 'Required keyed seed implementation absent')
            name = 'fixture_seed_' + hashlib.sha256(str(seed_path).encode()).hexdigest()
            seed = sys.modules[name]
            # A fixed include pathname and unchanged Git environment must not
            # hide changed bytes. Isolate the store for each order, exactly as
            # separate test processes do; exercise the actual repo entry point.
            included = case.area / 'producer-include.gitconfig'
            saved_environment = case.env
            fixed = dict(saved_environment, GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='include.path',
                         GIT_CONFIG_VALUE_0=str(included), GIT_AUTHOR_DATE='2001-01-01T00:00:00Z',
                         GIT_COMMITTER_DATE='2001-01-01T00:00:00Z')
            for identity in ('GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL'):
                fixed.pop(identity, None)
            injection = tuple(fixed[key] for key in ('GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'GIT_CONFIG_VALUE_0'))
            try:
                case.env = fixed
                for order_index, order in enumerate((('A', 'B'), ('B', 'A'))):
                    isolated_spec = importlib.util.spec_from_file_location('isolated_seed_store', seed_path)
                    isolated_seed = importlib.util.module_from_spec(isolated_spec)
                    isolated_spec.loader.exec_module(isolated_seed)
                    with patch.dict(sys.modules, {name: isolated_seed}):
                        for state_index, value in enumerate(order):
                            with self.subTest(config_order=order, config_value=value):
                                author = 'Included fixture author ' + value
                                included.write_text('[user]\n    name = ' + author + '\n')
                                included.chmod(0o600)
                                self.assertEqual(tuple(case.env[key] for key in (
                                    'GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'GIT_CONFIG_VALUE_0')), injection)
                                fresh = case._fresh_repo(case.area / ('fresh-%s-%s' % (order_index, state_index)))
                                # Establish the fixture's real observable before
                                # judging seed equivalence; never accept a failed
                                # fresh producer as the expected stale-hit proof.
                                self.assertEqual(case.git(fresh, 'log', '-1', '--format=%an'), author)
                                returned = case.repo(case.area / ('returned-%s-%s' % (order_index, state_index)))
                                self.assertEqual(case.git(returned, 'log', '-1', '--format=%an'), author)
                                self.assertEqual(case.git(returned, 'rev-parse', 'HEAD'),
                                                 case.git(fresh, 'rev-parse', 'HEAD'))
            finally:
                case.env = saved_environment
            # Default ignore/attributes are also file-backed Git inputs, even
            # with the global config file disabled. Use only our private XDG;
            # no real HOME or system file is changed or consulted by this case.
            ambient = {key: value for key, value in saved_environment.items() if not key.startswith('GIT_')}
            ambient.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                           GIT_TERMINAL_PROMPT='0', GIT_ATTR_NOSYSTEM='1', GIT_PAGER='cat',
                           GIT_AUTHOR_DATE='2001-01-01T00:00:00Z', GIT_COMMITTER_DATE='2001-01-01T00:00:00Z',
                           XDG_CONFIG_HOME=private_xdg)
            try:
                case.env = ambient
                clean = case._fresh_repo(case.area / 'ambient-clean-fresh')
                clean_head = case.git(clean, 'rev-parse', 'HEAD')
                baseline = case.repo(case.area / 'ambient-clean-returned')
                self.assertEqual(case.git(baseline, 'rev-parse', 'HEAD'), clean_head)
                data = Path(private_xdg) / 'git'; data.mkdir()
                (data / 'ignore').write_text('existing.txt\n')
                (data / 'attributes').write_text('* fixture_ambient=ambient\n')
                for kind, produce in (('fresh', case._fresh_repo), ('returned', case.repo)):
                    with self.subTest(private_xdg_input=kind):
                        repository = produce(case.area / ('ambient-' + kind))
                        self.assertEqual(set(case.git(repository, 'ls-files').splitlines()), {'.gitignore', 'existing.txt'})
                        self.assertEqual(case.git(repository, 'check-attr', 'fixture_ambient', '--', 'existing.txt'),
                                         'existing.txt: fixture_ambient: unspecified')
                        self.assertEqual(case.git(repository, 'rev-parse', 'HEAD'), clean_head)
            finally:
                case.env = saved_environment
            # Each order has a separate process/store. Changing its creation
            # mask never changes the test runner or a concurrent fixture.
            mode_driver = r'''
import importlib.util, json, os, stat, sys, unittest
from pathlib import Path
from unittest.mock import patch
root = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location('creation_mode_product', root / 'tests/checkout_guard_cases.py')
product = importlib.util.module_from_spec(spec); spec.loader.exec_module(product)
class Case(product.CheckoutCases, unittest.TestCase):
    pass
case = Case()
order = [int(value, 8) for value in sys.argv[2].split(',')]
previous = os.umask(order[0])
rows = []
try:
    with case.fixture():
        actual_run = product.subprocess.run
        calls = []
        def observe(argv, *args, **kwargs):
            calls.append(argv)
            return actual_run(argv, *args, **kwargs)
        def modes(path):
            return [stat.S_IMODE(path.stat().st_mode), stat.S_IMODE((path / 'existing.txt').stat().st_mode)]
        with patch.object(product.subprocess, 'run', side_effect=observe):
            for index, mask in enumerate(order):
                os.umask(mask)
                fresh = case._fresh_repo(case.area / ('mode-fresh-' + str(index)))
                returned = case.repo(case.area / ('mode-returned-' + str(index)))
                before = sum(argv[0] == 'git' and 'init' in argv for argv in calls)
                warm = case.repo(case.area / ('mode-warm-' + str(index)))
                rows.append({'mask': mask, 'fresh': modes(fresh), 'returned': modes(returned),
                             'warm': modes(warm), 'warm_git_inits': sum(argv[0] == 'git' and 'init' in argv for argv in calls) - before})
finally:
    case.doCleanups()
    os.umask(previous)
print(json.dumps(rows))
'''
            child_environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            child_environment.update(FLIGHTCHECK_PRODUCT_ROOT=str(PRODUCT), GIT_PAGER='cat',
                                     GIT_AUTHOR_DATE='2001-01-01T00:00:00Z', GIT_COMMITTER_DATE='2001-01-01T00:00:00Z')
            for order in ('022,077', '077,022'):
                child = subprocess.run([sys.executable, '-B', '-I', '-c', mode_driver, str(PRODUCT), order],
                                       env=child_environment, capture_output=True, text=True, timeout=30)
                self.assertEqual(child.returncode, 0, child.stderr + child.stdout)
                rows = json.loads(child.stdout)
                self.assertEqual(len(rows), 2, rows)
                for row in rows:
                    with self.subTest(creation_mask=row['mask'], order=order):
                        self.assertEqual(row['fresh'], [0o777 & ~row['mask'], 0o666 & ~row['mask']], rows)
                        self.assertEqual(row['warm_git_inits'], 0, rows)
                        self.assertEqual(row['warm'], row['returned'], rows)
                        self.assertEqual(row['returned'], row['fresh'], rows)
            try:
                case.env = dict(child_environment, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                                GIT_TERMINAL_PROMPT='0', GIT_ATTR_NOSYSTEM='1')
                case.repo(case.area / 'unreadable-mask-prime')
                fresh = case._fresh_repo(case.area / 'unreadable-mask-fresh')
                actual_run = product.subprocess.run
                probes, initializations = [], []
                def unreadable_mask(argv, *args, **kwargs):
                    if argv[:5] == [sys.executable, '-B', '-I', '-S', '-c']:
                        probes.append(argv)
                        return SimpleNamespace(returncode=1, stdout='', stderr='Controlled unavailable creation mask')
                    if argv[0] == 'git' and 'init' in argv:
                        initializations.append(argv)
                    return actual_run(argv, *args, **kwargs)
                with patch.object(product.subprocess, 'run', side_effect=unreadable_mask):
                    returned = case.repo(case.area / 'unreadable-mask-returned')
                with self.subTest(creation_mask_unreadable=True):
                    self.assertTrue(probes, 'Exercise the new mask observation, not an unrelated fallback')
                    self.assertEqual(len(initializations), 1, 'Unreadable input must use fresh production')
                    self.assertEqual([returned.stat().st_mode & 0o7777, (returned / 'existing.txt').stat().st_mode & 0o7777],
                                     [fresh.stat().st_mode & 0o7777, (fresh / 'existing.txt').stat().st_mode & 0o7777])
            finally:
                case.env = saved_environment
            def producer(path):
                path.mkdir(); (path / '.git').mkdir(); (path / 'payload').write_text('immutable')
            inputs = {'source': 'exact fixture corruption control', 'mode': 0o644}
            seed.copy_repo(case.area / 'clean-copy', producer, inputs)
            key = hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            original, expected = seed._SEEDS[key]
            file = original / 'payload'; raw = file.read_bytes()
            try:
                file.write_text('contaminated seed')
                with self.assertRaisesRegex(ValueError, 'seed changed'):
                    seed.copy_repo(case.area / 'must-not-copy', lambda p: self.fail('No hidden rebuild'), inputs)
            finally:
                file.write_bytes(raw)
            self.assertEqual(seed.manifest(original), expected)
            for label, directory in (('root', original), ('git', original / '.git')):
                mode = directory.stat().st_mode & 0o7777
                with self.subTest(seed_directory_mode=label):
                    try:
                        directory.chmod(mode ^ 0o010)
                        self.assertNotEqual(directory.stat().st_mode & 0o7777, mode)
                        with self.assertRaisesRegex(ValueError, 'seed changed'):
                            seed.copy_repo(case.area / ('must-not-copy-' + label), lambda p: self.fail('No hidden rebuild'), inputs)
                    finally:
                        directory.chmod(mode)
                self.assertEqual(seed.manifest(original), expected)
            mode = file.stat().st_mode & 0o7777
            with self.subTest(seed_file_special_mode=True):
                try:
                    file.chmod(mode ^ 0o1000)
                    self.assertEqual(file.stat().st_mode & 0o7777, mode ^ 0o1000)
                    with self.assertRaisesRegex(ValueError, 'seed changed'):
                        seed.copy_repo(case.area / 'must-not-copy-special', lambda p: self.fail('No hidden rebuild'), inputs)
                finally:
                    file.chmod(mode)
            self.assertEqual(seed.manifest(original), expected)

    def test_native_timing_and_identity_reporting(self):
        report = self.module('pytest_report').Reports()
        report.collected = {'native::parent'}
        for phase, duration in [('setup', 0.2), ('call', 0.7), ('teardown', 0.1)]:
            report.pytest_runtest_logreport(SimpleNamespace(nodeid='native::parent', when=phase,
                outcome='passed', duration=duration))
        outcomes, incomplete = report.result()
        self.assertEqual(outcomes['passed'], ['native::parent'])
        self.assertFalse(incomplete)
        self.assertTrue(all('duration_seconds' in x for x in report.events['native::parent']))
        self.assertEqual([x['duration_seconds'] for x in report.events['native::parent']], [0.2, 0.7, 0.1])
        report.pytest_runtest_logreport(SimpleNamespace(nodeid='native::parent', when='call',
            outcome='failed', duration=0.3, context='actual subtest'))
        self.assertEqual(report.result()[0]['failed'], ['native::parent'])
        self.assertEqual(len(report.collected), 1)

    def test_repair_selection_effective_inputs(self):
        with self.fixture():
            path = self.worktree(self.area / 'selected', 'topic'); self.adopt(path)
            editorial, behavior, shared = [path / name for name in ('editorial.txt', 'behavior.txt', 'shared.txt')]
            for file in (editorial, behavior, shared): file.write_text('original\n')
            self.git(path, 'add', '.'); self.git(path, 'commit', '-qm', 'Frozen native gate dependencies')
            selections = {'docs': [editorial, shared], 'behavior': [behavior, shared],
                          'unknown': [editorial, behavior, shared]}
            originals = {}
            for gate, inputs in selections.items():
                result, evidence = self._record(path, gate, inputs, dependencies=None if gate == 'unknown' else ())
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                originals[gate] = json.loads((evidence / ('gate-' + gate + '.json')).read_text())
            editorial.write_text('bounded editorial repair\n')
            self.git(path, 'add', '.'); self.git(path, 'commit', '-qm', 'Editorial-only repair')
            for gate in selections:
                result, evidence = self._record(path, gate, selections[gate], dependencies=None if gate == 'unknown' else ())
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                latest = json.loads((evidence / ('gate-' + gate + '.json')).read_text())
                self.assertEqual(latest == originals[gate], gate == 'behavior', result.stdout)
                if gate == 'behavior':
                    self.assertIn('Check reused:', result.stdout)
                    receipt = json.loads((evidence / latest / 'run.json').read_text())
                    self.assertEqual(self.handoff_gate_status_for(path, evidence, gate, receipt)['status'], 'reusable')
            shared.write_text('shared contract repair\n')
            self.git(path, 'add', '.'); self.git(path, 'commit', '-qm', 'Shared impact')
            for gate, inputs in selections.items():
                before = (evidence / ('gate-' + gate + '.json')).read_bytes()
                result, evidence = self._record(path, gate, inputs, dependencies=None if gate == 'unknown' else ())
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn('Check reused:', result.stdout)
                self.assertNotEqual((evidence / ('gate-' + gate + '.json')).read_bytes(), before)

    def handoff_gate_status_for(self, path, evidence, gate, receipt):
        descriptor = self.area / (gate + '-task.json')
        descriptor.write_text(json.dumps({'candidate': self.git(path, 'rev-parse', 'HEAD'),
            'gates': [{'id': gate, 'request': receipt['request']}],
            'checkout_binding': {'registry': str(self.registry.directory), 'flight': 'fixture'}}))
        result = self.handoff_checks(path, evidence, json.loads(descriptor.read_text()))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)['checks'][0]

    def test_subset_cannot_clear_failed_full(self):
        with self.fixture():
            path = self.worktree(self.area / 'selected', 'topic'); self.adopt(path)
            original = path / 'existing.txt'
            failed, evidence = self._record(path, 'full', [original], code="print('real required failure');raise SystemExit(1)")
            self.assertNotEqual(failed.returncode, 0)
            full_id = json.loads((evidence / 'gate-full.json').read_text())
            receipt = json.loads((evidence / full_id / 'run.json').read_text())
            passed, _ = self._record(path, 'subset', [original])
            self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
            self.assertEqual(self.handoff_gate_status_for(path, evidence, 'full', receipt)['status'], 'failed')
            self.assertEqual(json.loads((evidence / full_id / 'run.json').read_text())['exit_code'], 1)

    def test_failed_or_missing_required_audit_blocks_review(self):
        with self.fixture():
            path = self.worktree(self.area / 'selected', 'topic')
            self.configure(path, review_policy={'code_review': True, 'detailed_evidence': True, 'evidence_review': True})
            self.adopt(path)
            candidate = self.git(path, 'rev-parse', 'HEAD')
            # Keep the recorder's valid checkout binding separate from the
            # conflicting record observed by the actual read-only audit.
            audit_registry = self.associations.Registry(self.area / 'audit-observation')
            observed = self.record(path)
            observed['repository']['id'] = 'fixture/other'
            audit_registry.save(observed, expected_revision=audit_registry.read()['revision'])
            audit = [sys.executable, '-B', str(PRODUCT / 'workflow/scripts/repository_audit.py'),
                     '--checkout', str(path), '--registry', str(audit_registry.directory), '--offline']
            fast = [sys.executable, '-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                    str(PRODUCT / 'tests/test_contributor_efficiency.py')
                    + '::ContributorEfficiencyTests::test_native_timing_and_identity_reporting',
                    str(PRODUCT / 'tests/test_contributor_docs.py')]
            inputs = [path / 'existing.txt', audit_registry.path, PRODUCT / 'CONTRIBUTING.md',
                      PRODUCT / 'workflow/scripts/repository_audit.py']
            passed, evidence = self._record(path, 'fast', inputs, candidate, command=fast)
            self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
            fast_id = json.loads((evidence / 'gate-fast.json').read_text())
            fast_receipt = evidence / fast_id / 'run.json'
            fast_bytes = fast_receipt.read_bytes()
            fast_request = json.loads(fast_bytes)['request']
            audit_request = dict(fast_request, scope='required-audit', command=audit)
            (evidence / 'candidate.diff').write_text('Fixture checkout for required audit qualification')
            task = evidence / 'required-audit-task.json'
            task.write_text(json.dumps({
                'candidate': candidate, 'saved_candidate': candidate,
                'plan': {'complete': True}, 'preview': {'applicable': False, 'reason': 'Non-UI audit fixture'},
                'checkout_binding': {'registry': str(self.registry.directory), 'flight': 'fixture'},
                'gates': [
                    {'id': 'fast', 'phase': 'cheap', 'request': fast_request},
                    {'id': 'required-audit', 'phase': 'authoritative', 'request': audit_request},
                ],
                'acceptance': [{
                    'id': 'audit', 'kind': 'policy', 'description': 'The required read-only audit passes',
                    'proofs': [{'kind': 'check', 'gate': 'required-audit',
                                'assertion': 'The audit result governs readiness for review'}],
                }],
                'diff': 'candidate.diff', 'delivery': 'local fixture only',
            }))

            def handoff(mode, expected):
                outcome = subprocess.run(
                    [sys.executable, '-B', str(PRODUCT / 'workflow/scripts/handoff.py'), mode,
                     '--task', str(task), '--evidence-dir', str(evidence)],
                    cwd=path, env=self.env, capture_output=True, text=True, timeout=45)
                self.assertEqual(outcome.returncode, expected, outcome.stdout + outcome.stderr)
                return json.loads(outcome.stdout)

            def blocked_with(audit_status):
                packet = handoff('review', 1)
                self.assertFalse(packet['ready_for_review'])
                self.assertIn('required-audit', packet['blockers'])
                checks = {check['id']: check for check in packet['checks']}
                self.assertEqual(checks['fast']['status'], 'passed')
                self.assertEqual(checks['required-audit']['status'], audit_status)
                self.assertEqual(fast_receipt.read_bytes(), fast_bytes)
                return checks['required-audit']

            self.assertTrue(handoff('preflight', 0)['ready'])
            blocked_with('missing')
            before = self.snapshot([path, self.registry.directory, audit_registry.directory])
            failed, _ = self._record(path, 'required-audit', inputs, candidate, command=audit)
            self.assertEqual(failed.returncode, 2, failed.stdout + failed.stderr)
            self.assertEqual(self.snapshot([path, self.registry.directory, audit_registry.directory]), before)

            check = blocked_with('failed')
            self.assertTrue(check['current_failure'])
            receipt = Path(check['receipt'])
            packet = json.loads(receipt.read_bytes())
            self.assertEqual(packet['command'], audit)
            self.assertEqual(packet['exit_code'], 2)
            output = (receipt.parent / 'output.log').read_bytes()
            self.assertEqual(hashlib.sha256(output).hexdigest(), packet['output']['sha256'])
            result = json.loads(output)
            self.assertEqual(result['status'], 'unavailable')
            self.assertTrue(result['read_only'])
            self.assertFalse(result['cleanup_authorized'])
            self.assertIn('Registry repository fixture/other conflicts with origin fixture/repo', result['reason'])

    def test_runtime_cleanup_registration_preserves_check_reuse(self):
        with self.fixture(runtime_cleanup=True):
            self.transport()
            path = self.worktree(self.area / 'selected', 'topic')
            evidence = self.area / 'recorded-checks'
            policy = {'code_review': False, 'detailed_evidence': False, 'evidence_review': False}
            self.configure(path, review_policy=policy, evidence_dir=str(evidence))
            self.adopt(path)
            life = self.feature('flight_lifecycle')
            helper = self.module('capture_check')
            candidate = self.git(path, 'rev-parse', 'HEAD')
            inputs = [path / 'existing.txt']
            result, _ = self._record(path, 'runtime-policy', inputs, dependencies=None)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            run = evidence / json.loads((evidence / 'gate-runtime-policy.json').read_text())
            receipt = json.loads((run / 'run.json').read_text())
            before = receipt['checkout_context_after']
            (evidence / 'candidate.diff').write_text('Fixture landing')
            task = evidence / 'task.json'
            task.write_text(json.dumps({
                'scope': 'Fixture runtime cleanup registration', 'candidate': candidate,
                'saved_candidate': candidate, 'review_policy': policy,
                'plan': {'complete': True}, 'preview': {'applicable': False, 'reason': 'Non-UI fixture'},
                'checkout_binding': before['checkout_binding'],
                'gates': [{'id': 'runtime-policy', 'phase': 'cheap', 'request': receipt['request']}],
                'acceptance': [{'id': 'fixture', 'kind': 'policy', 'description': 'Fixture check passes',
                    'proofs': [{'kind': 'check', 'gate': 'runtime-policy', 'assertion': 'Native fixture check passes'}]}],
                'diff': 'candidate.diff', 'delivery': 'Fixture landing',
                'resume_state': {'phase': 'awaiting_disposition', 'pending_work': False,
                                 'pending_decisions': False, 'active_processes': False},
            }))

            def handoff(mode):
                outcome = subprocess.run([sys.executable, '-B', str(PRODUCT / 'workflow/scripts/handoff.py'),
                    mode, '--task', str(task), '--evidence-dir', str(evidence)], cwd=path,
                    env=self.env, capture_output=True, text=True, timeout=45)
                self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
                return json.loads(outcome.stdout)

            self.assertTrue(handoff('preflight')['ready'])
            disposition = handoff('disposition')
            self.assertEqual(disposition['disposition'], 'CHECKS_PASSED')
            record = self.registry.get('fixture')
            owner = self.registry.directory.parent / 'tasks' / record['card']
            owner.mkdir(parents=True, mode=0o700)
            runtime = life._runtime_module()
            local_env = dict(self.env)
            for name in (runtime.SCOPE, runtime.LEDGER, runtime.LEDGER_IDENTITY,
                         runtime.EXTERNAL_BINDING_REQUIRED, runtime.GENERATION):
                local_env.pop(name, None)
            register = ('import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); '
                        'from runtime_resources import Runtime; '
                        'Runtime("monitor", sys.argv[2], Path(sys.argv[3]), checkout=sys.argv[4])')
            subprocess.run([sys.executable, '-B', '-c', register, str(PRODUCT / 'status-card'),
                            record['card'], str(owner), str(path)], env=local_env, check=True, timeout=10)
            resource, = life.runtime_inventory(self.root, self.registry, 'fixture')['resources']
            self.assertEqual(resource['state'], 'absent')
            runtime_item = resource['artifact']
            branch = 'refs/heads/topic'
            decision = {'schema': 1, 'authority': 'owner', 'choice': 'Land and clean up',
                        'reference': 'Fixture owner grants exact runtime cleanup', 'flight': 'fixture',
                        'repository': record['repository'], 'target': 'trunk',
                        'inventory': [{'kind': 'local_branch', 'identity': branch},
                                      {'kind': 'remote_branch', 'identity': branch, 'remote': 'origin'}, runtime_item]}
            life.record_landing(self.root, self.registry, 'fixture', decision, validation=disposition)
            after = self.guard.verify(path, self.registry, 'fixture')
            self.assertEqual(after['binding_digest'], before['binding_digest'])
            self.assertTrue(helper.same_checkout(before, after))
            self.assertEqual(handoff('disposition')['disposition_basis_sha256'], disposition['disposition_basis_sha256'])
            reused, _ = self._record(path, 'runtime-policy', inputs, dependencies=None)
            self.assertEqual(reused.returncode, 0, reused.stdout + reused.stderr)
            self.assertIn('Check reused:', reused.stdout)
            self.assertEqual(json.loads((evidence / 'gate-runtime-policy.json').read_text()), run.name)

            for malformed in (dict(runtime_item, runtime_sha256='invalid'),
                              {'kind': 'native_operation', 'identity': 'unknown-scope'}):
                saved = self.registry.get('fixture')
                saved['cleanup']['inventory'][-1] = malformed
                self.assertIsNone(self.guard._execution_policy(saved, after['checkout'], after['policy']))

    def test_unrelated_policy_preserves_midrun_and_reuse(self):
        with self.fixture():
            path = self.worktree(self.area / 'selected', 'topic'); self.adopt(path)
            def fresh():
                return self.guard.verify(path, self.registry, 'fixture', session='session-1')
            before = fresh()
            branches = [{'name': 'trunk', 'protected': True}, {'name': 'release', 'protected': True},
                        {'name': 'gh-pages', 'protected': True}]
            # The actual recorder observes this change while the native check
            # runs, then verifies fresh provider state before publishing a pass.
            code = "import json;from pathlib import Path;p=Path(" + repr(str(self.provider_control)) + ");v=json.loads(p.read_text());v['branches']=" + repr(branches) + ";p.write_text(json.dumps(v))"
            result, evidence = self._record(path, 'policy', [path / 'existing.txt'], code=code)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            after = fresh()
            self.assertIn('gh-pages', after['policy']['protected_branches'])
            self.assertNotEqual(before['binding_digest'], after['binding_digest'])
            helper = self.module('capture_check')
            self.assertTrue(helper.same_checkout(before, after))
            result, _ = self._record(path, 'policy', [path / 'existing.txt'], code=code)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('Check reused:', result.stdout)
            latest = json.loads((evidence / 'gate-policy.json').read_text())
            receipt = json.loads((evidence / latest / 'run.json').read_text())
            self.assertEqual(self.handoff_gate_status_for(path, evidence, 'policy', receipt)['status'], 'passed')
            for change in ('target_protection', 'classic_target', 'unknown_scope'):
                policy = copy.deepcopy(after['policy'])
                if change == 'target_protection':
                    policy['observed_protected_branches'].remove('trunk')
                elif change == 'classic_target':
                    policy['classic_patterns'] = ['tr*']
                else:
                    policy['future_policy_dimension'] = {'unknown': True}
                changed = self.guard.verify(path, self.registry, 'fixture', policy=policy, session='session-1')
                self.assertFalse(helper.same_checkout(after, changed), change)
                self.assertFalse(helper.same_pass_checkout(after, changed, []), change)
            # Relevant working branch protection still blocks actual execution,
            # rather than being hidden by the projected comparison identity.
            control = json.loads(self.provider_control.read_text())
            control['branches'] = branches + [{'name': 'topic', 'protected': True}]
            self.provider_control.write_text(json.dumps(control))
            with self.assertRaisesRegex(ValueError, 'protected'):
                fresh()
            control['branches'] = branches; control['malformed'] = True
            self.provider_control.write_text(json.dumps(control))
            with self.assertRaises(ValueError): fresh()
            # Recognized scope is required even when a legitimate settings
            # adoption would otherwise select a matching scoped digest.
            legacy_before = copy.deepcopy(after)
            legacy_after = copy.deepcopy(after)
            for context in (legacy_before, legacy_after): context['execution_policy']['version'] = 99
            for context in (legacy_before, legacy_after):
                context['configuration_dependency_paths'] = ['resources.used']
            legacy_before['configuration_revision'] = 'cfg-before'
            legacy_after['configuration_revision'] = 'cfg-after'
            legacy_after['binding_digest'] = legacy_after['head_binding'] = legacy_after['execution_digest'] = 'different'
            legacy_after['settings_adoptions'] = [{'from_revision': 'cfg-before', 'to_revision': 'cfg-after',
                'changed_fields': ['resources'], 'changed_segments': [['resources', 'unused']]}]
            self.assertFalse(helper.same_pass_checkout(legacy_before, legacy_after, ['resources.used']))
            self.assertFalse(helper.same_pass_checkout(legacy_before, legacy_after, None))
            legacy_after['execution_policy'] = None
            self.assertFalse(helper.same_pass_checkout(legacy_before, legacy_after, []))
            for context in (legacy_before, legacy_after): context['execution_policy'] = {'version': 1}
            self.assertTrue(helper.same_pass_checkout(legacy_before, legacy_after, ['resources.used']))
            self.assertFalse(helper.same_pass_checkout(legacy_before, legacy_after, ['resources']))
            control.pop('malformed'); self.provider_control.write_text(json.dumps(control))
            commit = "import subprocess;subprocess.run(['git','commit','--allow-empty','-qm','Concurrent HEAD advance'],check=True)"
            result, evidence = self._record(path, 'midrun-head', [path / 'existing.txt'], code=commit)
            self.assertNotEqual(result.returncode, 0)
            current = json.loads((evidence / json.loads((evidence / 'gate-midrun-head.json').read_text()) / 'run.json').read_text())
            self.assertEqual(current['status'], 'checkout-drift')

    def test_absent_ref_and_required_proofs(self):
        self.deferred = self.policy(); self.addCleanup(setattr, self, 'deferred', None)
        with self.world(kinds=('local_branch',)):
            result, _ = self.ref_only_manual_fixture('local_branch')
            original = self.registry.get('fixture'); item = original['cleanup']['inventory'][0]
            self.assertIsNone(self.life._local_ref(self.root, item['identity']))
            self.assertTrue(self.life._manual_done(self.root, original, item, self.head))
            for defect in ('observation', 'archive', 'bundle', 'manifest'):
                pointer = result['observation'] if defect == 'observation' else result['recovery'][defect]
                with self.subTest(defect=defect), invalidated_proof(pointer):
                    with self.assertRaises(self.life._RequiredVerification):
                        self.life._manual_done(self.root, original, item, self.head)
            # A real ref reappearing is not affirmative manual-removal proof.
            self.git(self.root, 'update-ref', item['identity'], self.head)
            with self.assertRaises(self.life._RequiredVerification):
                self.life._manual_done(self.root, original, item, self.head)
            self.assertEqual(self.life._local_ref(self.root, item['identity']), self.head)
            # Cheap direct private-preservation combinations use the actual
            # saved-copy verifier, not another whole native fixture. This unit
            # record is not published or treated as cleanup authority.
            worktree = {'id': 'private-unit', 'kind': 'worktree', 'identity': str(self.source)}
            proof = dict(self.saved_assets, verified=True)
            unit = {'cleanup': {'inventory': [worktree], 'operations': [
                {'event': 'intent', 'artifact_id': worktree['id'], 'preservation': proof}]}}
            self.assertTrue(self.life._required_verification(self.life._saved_preservation, unit, worktree)['verified'])
            for pointer in (proof['producer'], {'reference': proof['files'][0]['copy']}):
                with self.subTest(private_proof=pointer['reference']), invalidated_proof(pointer):
                    with self.assertRaises(self.life._RequiredVerification):
                        self.life._required_verification(self.life._saved_preservation, unit, worktree)
            self.assertEqual(self.registry.get('fixture'), original)

    def test_authorized_retention_and_unknown_results(self):
        self.deferred, self.extra_unknown = self.policy(), True
        self.addCleanup(setattr, self, 'deferred', None); self.addCleanup(setattr, self, 'extra_unknown', False)
        with self.world(kinds=('worktree',)):
            self.client_state['handoff'] = self.handoff()
            self.client_state.update(safely_left=False, primary_checkout=str(self.source),
                                     reference='Fixture owner approved primary retention')
            report = self.plan()
            self.assertTrue(report['disposition_complete'], report)
            unknown = next(x for x in report['artifacts'] if x['id'] == 'unknown-B')
            self.assertEqual(unknown['operation_state'], 'unknown')
            self.assertIn('refs/heads/unresolved-B', unknown['reservations']['refs'])
            with patch.object(self.guard, '_gh', return_value=self.delivery):
                closed = self.guard.release(self.registry, 'fixture', 'Supported retained handoff',
                    policy=self.policy, control_checkout=self.root, client_state=self.client_state,
                    preservation=self.saved_assets)['record']
            self.assertTrue(self.source.exists())
            self.assertTrue(self.associations.reservation_conflicts(closed, ref='refs/heads/unresolved-B'))
            self.assertFalse(any(x.get('event') == 'native_ack' for x in closed['cleanup'].get('operations', [])))

        # Only approval varies between the two independently isolated worlds.
        # Pin the Git clock so the source/ref/delivery identities also match.
        self.extra_unknown = False
        matched = None
        with patch.dict(os.environ, GIT_AUTHOR_DATE='2001-01-01T00:00:00Z',
                        GIT_COMMITTER_DATE='2001-01-01T00:00:00Z'):
            for approved in (False, True):
                retention = DeferredDispositionCases.policy()
                retention['allowed_reasons']['uncertain'] = {
                    'next_action': 'Owner revalidates this ordinary observation', 'responsible': 'Fixture owner'}
                self.deferred = retention if approved else None
                with self.subTest(retention_approved=approved), self.world(kinds=('remote_branch',)):
                    self.client_state['handoff'] = self.handoff()
                    original = self.registry.get('fixture'); item = original['cleanup']['inventory'][0]
                    signature = (self.head, item['identity'], item['endpoint'], self.delivery)
                    if matched is None: matched = signature
                    else: self.assertEqual(signature, matched)
                    real = self.life._advertised
                    def unavailable(root, endpoint, ref):
                        if ref == item['identity']:
                            raise OSError('Same ordinary target-only observation unavailable')
                        return real(root, endpoint, ref)
                    with patch.object(self.life, '_advertised', side_effect=unavailable), \
                            patch.object(self.guard, '_gh', return_value=self.delivery), \
                            patch.object(self.life, '_git', wraps=self.life._git) as calls:
                        report = self.plan(); row = report['artifacts'][0]
                        self.assertTrue(report['integration']['verified'])
                        self.assertEqual(row['reason_code'], 'uncertain')
                        self.assertEqual(row['disposition'], 'retained_accepted' if approved else 'pending')
                        self.assertEqual(report['disposition_complete'], approved)
                        self.assertFalse(report['cleanup_complete'])
                        if approved:
                            closed = self.guard.release(self.registry, 'fixture', 'Approved ordinary uncertainty',
                                policy=self.policy, control_checkout=self.root, client_state=self.client_state,
                                preservation=self.saved_assets)['record']
                            self.assertTrue(self.associations.reservation_conflicts(closed, ref=item['identity']))
                            self.assertEqual(closed['lifecycle']['state'], 'closed')
                        else:
                            with self.assertRaises(ValueError):
                                self.guard.release(self.registry, 'fixture', 'Unapproved uncertainty cannot release',
                                    policy=self.policy, control_checkout=self.root, client_state=self.client_state,
                                    preservation=self.saved_assets)
                            self.assertEqual(self.registry.get('fixture'), original)
                        self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'fetch', 'prune')
                                             for call in calls.call_args_list))
                    self.assertEqual(self.remote_tip(item['identity']), self.head)
                    self.assertFalse(any(event.get('event') == 'native_ack'
                                         for event in self.registry.get('fixture')['cleanup']['operations']))

    def test_fixture_git_transport_preserves_native_contract(self):
        with self.fixture():
            self.transport()
            shim = self.area / 'tools/git'
            origin = 'https://github.com/fixture/repo.git'
            prefix = ['-C', str(self.root), '-c', 'core.pager=fixture with spaces']

            def call(*args, env=None):
                return subprocess.run([str(shim), *prefix, *args],
                                      env=env or self.env, capture_output=True, timeout=20)

            ref = 'refs/heads/fixture-transport'
            push = ['push', origin, 'HEAD:' + ref]
            created = call(*push)
            self.assertEqual(created.returncode, 0, created.stderr)
            self.assertEqual(self.remote_tip(ref), self.base)
            observed = call('ls-remote', 'origin', ref)
            self.assertEqual(observed.returncode, 0, observed.stderr)
            self.assertEqual(observed.stdout, f'{self.base}\t{ref}\n'.encode())

            failed_args = ['rev-parse', '--verify', '--end-of-options', 'absent-ref']
            failed = call(*failed_args)
            real = subprocess.run([self.real_git, *prefix, *failed_args], env=self.env,
                                  capture_output=True, timeout=20)
            self.assertNotEqual(real.returncode, 0)
            self.assertEqual((failed.returncode, failed.stdout, failed.stderr),
                             (real.returncode, real.stdout, real.stderr))

            denied = call('push', origin, ':' + ref, env=dict(self.env, FC_AUDIT_READONLY='1'))
            self.assertEqual(denied.returncode, 91)
            self.assertIn(b'AUDIT_MUTATION_DENIED:push', denied.stderr)
            self.assertEqual(self.remote_tip(ref), self.base)
            unavailable = call('ls-remote', 'origin', ref, env=dict(self.env, FC_REMOTE_UNAVAILABLE='1'))
            self.assertEqual(unavailable.returncode, 75)
            self.assertIn(b'Fixture remote observation unavailable', unavailable.stderr)
            calls = [json.loads(row) for row in self.git_calls.read_text().splitlines()]
            self.assertEqual(calls[-5:], [
                {'args': prefix + push, 'readonly': False},
                {'args': prefix + ['ls-remote', 'origin', ref], 'readonly': False},
                {'args': prefix + failed_args, 'readonly': False},
                {'args': prefix + ['push', origin, ':' + ref], 'readonly': True},
                {'args': prefix + ['ls-remote', 'origin', ref], 'readonly': False},
            ])

    def test_verification_precedes_observation_errors(self):
        self.deferred = self.policy(); self.deferred['allowed_reasons']['uncertain'] = {
            'next_action': 'Owner verifies ordinary observation', 'responsible': 'Fixture owner'}
        self.addCleanup(setattr, self, 'deferred', None)
        with self.world(kinds=('local_branch',)):
            result, saved = self.ref_only_manual_fixture('local_branch')
            original = self.registry.get('fixture'); item = original['cleanup']['inventory'][0]
            real = self.life._local_ref
            def unavailable(root, ref):
                if ref == item['identity']: raise OSError('Target-only observation failure')
                return real(root, ref)
            with invalidated_proof(result['observation']), patch.object(self.life, '_local_ref', side_effect=unavailable):
                report = self.plan(); self.assertFalse(report['disposition_complete'], report)
                self.assertTrue(report['artifacts'][0]['verification_blocked'])
                with patch.object(self.guard, '_gh', return_value=self.delivery), self.assertRaises(ValueError):
                    self.guard.release(self.registry, 'fixture', 'Must preserve active owner', policy=self.policy,
                        control_checkout=self.root, client_state=self.client_state)
            self.assertEqual(self.registry.get('fixture'), original)
            self.assertEqual(self.guard.verify(self.source, self.registry, policy=self.policy,
                session={'client': 'codex', 'session': 'session-1'})['flight'], 'fixture')

        # A known native intent requires completed saved-copy verification
        # before a later ordinary worktree observation can fail. This fixture
        # adapter refuses removal; no live native action or deletion occurs.
        self.deferred = DeferredDispositionCases.policy()
        with self.world(kinds=('worktree',)):
            self.client_state['handoff'] = self.handoff()
            self.apply(self.plan(), native_cleanup=lambda request: dict(
                request, success=False, reason='Sanitized fixture native refusal'))
            original = self.registry.get('fixture')
            verify = self.life._saved_preservation
            observe = self.life.launch_detection._state
            for available in (True, False):
                events = []
                def verified(*args, **kwargs):
                    events.append('verification-start')
                    result = verify(*args, **kwargs)
                    events.append('verification-complete')
                    return result
                def observed(path, common):
                    if Path(path) == self.source:
                        events.append('observation-success' if available else 'observation-failure')
                        if not available:
                            return {'available': False, 'reason': 'Scoped target state unavailable after valid copies'}
                    return observe(path, common)
                with self.subTest(target_observation_available=available), \
                        patch.object(self.life, '_saved_preservation', side_effect=verified), \
                        patch.object(self.life.launch_detection, '_state', side_effect=observed), \
                        patch.object(self.life, '_git', wraps=self.life._git) as calls:
                    report = self.plan()
                    outcome = 'observation-success' if available else 'observation-failure'
                    self.assertIn('verification-complete', events)
                    self.assertIn(outcome, events)
                    self.assertLess(events.index('verification-complete'), events.index(outcome), events)
                    self.assertFalse(report['cleanup_complete'])
                    self.assertEqual(report['disposition_complete'], available, report)
                    self.assertEqual(report['artifacts'][0]['disposition'], 'retained_accepted' if available else 'pending')
                    self.assertFalse(any(call.args[1] in ('push', 'update-ref', 'fetch', 'prune')
                        or call.args[1] == 'worktree' and call.args[2] != 'list' for call in calls.call_args_list))
                self.assertEqual(self.registry.get('fixture'), original)
                self.assertTrue(self.source.exists())
                self.assertFalse(any(event.get('event') == 'native_ack' and event.get('state') == 'removed'
                                     for event in original['cleanup']['operations']))

    def test_cleanup_cas_then_release_without_retention(self):
        # Actual Git CAS race after planning/advertisement, no retention policy
        # covering the changed ref, followed by the actual release boundary.
        with self.world(kinds=('remote_branch',)):
            saved = self.plan(); actual = self.life.subprocess.run; changed = []
            def race(argv, *args, **kwargs):
                if 'push' in argv and not changed:
                    with patch.object(self.life.subprocess, 'run', actual):
                        changed.append(self.advance_remote())
                return actual(argv, *args, **kwargs)
            with patch.object(self.life.subprocess, 'run', side_effect=race):
                report = self.apply(saved)
            self.assertEqual(len(changed), 1)
            self.assertFalse(report['disposition_complete'])
            self.assertEqual(self.remote_tip(), changed[0])
            with patch.object(self.guard, '_gh', return_value=self.delivery), self.assertRaises(ValueError):
                self.guard.release(self.registry, 'fixture', 'CAS failure preserves owner', policy=self.policy,
                    control_checkout=self.root, client_state=self.client_state)
            self.assertEqual(self.registry.get('fixture')['lifecycle']['state'], 'active')
        # Independent uncontended world; never restore the raced ref/history.
        with self.world():
            completed = self.apply(self.plan(), native_cleanup=self.remove_native)
            self.assertTrue(completed['cleanup_complete'], completed)
            self.assertIsNone(self.remote_tip())
            with patch.object(self.guard, '_gh', return_value=self.delivery):
                closed = self.guard.release(self.registry, 'fixture', 'Uncontended cleanup permits release',
                    policy=self.policy, control_checkout=self.root, client_state=self.client_state,
                    preservation=self.saved_assets)['record']
            self.assertEqual(closed['lifecycle']['state'], 'closed')
            self.assertTrue(closed['cleanup']['closure']['cleanup_complete'])

    def test_readonly_and_release_boundaries(self):
        # The real stateful public-audit trace remains in the affected sample;
        # this fast boundary checks lifecycle reporting does not mutate records.
        with self.world(grant=False, kinds=('local_branch',)):
            before = self.snapshot([self.registry.directory, self.source, self.remote])
            self.plan()
            after = self.snapshot([self.registry.directory, self.source, self.remote])
            self.assertEqual(before, after)
            original = self.registry.get('fixture')
            with patch.object(self.guard, '_gh', return_value=self.delivery), self.assertRaises(ValueError):
                self.guard.release(self.registry, 'fixture', 'Unfinished source cannot release',
                    policy=self.policy, control_checkout=self.root, client_state=self.client_state)
            self.assertEqual(self.registry.get('fixture'), original)
