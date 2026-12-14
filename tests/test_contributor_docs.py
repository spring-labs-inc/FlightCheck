"""Cheap editorial and contributor-contract checks without artifact setup."""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import yaml
from contributor_driver import editorial_docs

ROOT = Path(os.environ.get('FLIGHTCHECK_PRODUCT_ROOT', Path(__file__).resolve().parents[1])).resolve()


class ContributorDocsTests(unittest.TestCase):
    def test_editorial_docs_and_publication_guard(self):
        editorial_docs(self, ROOT)
        with tempfile.TemporaryDirectory(prefix='flightcheck-cheap-docs-') as area:
            fixture = Path(area)
            for name in ('README.md', 'setup/README.md', 'docs/maintainers/releasing.md',
                         'docs/status-card.md', 'workflow/docs/development-workflow.md',
                         'docs/flight-lifecycle.md', 'docs/benchmark.md', 'CONTRIBUTING.md'):
                target = fixture / name; target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            readme = fixture / 'README.md'
            readme.write_text(readme.read_text() + '\nAn incidental editorial sentence.\n')
            editorial_docs(self, fixture)
            readme.write_text('\n'.join(line for line in readme.read_text().splitlines()
                                        if not line.startswith('| [Lifecycle]')) + '\n')
            with self.assertRaises(AssertionError): editorial_docs(self, fixture)
        workflow = yaml.load((ROOT / '.github/workflows/release.yml').read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow['on']), {'workflow_dispatch'})
        self.assertEqual(workflow['on']['workflow_dispatch']['inputs']['mode']['default'], 'prepare')
        publish = workflow['jobs']['publish']
        for requirement in ("inputs.mode == 'publish'", "vars.FLIGHTCHECK_PYPI_PUBLISH_ENABLED == 'true'",
                            "needs.verify-publication.result == 'success'"):
            self.assertIn(requirement, publish['if'])
        self.assertEqual(publish['environment']['name'], 'pypi')
        self.assertEqual(publish['permissions']['id-token'], 'write')
        self.assertFalse(any('checkout' in step.get('uses', '') for step in publish['steps']))
        self.assertFalse(any('build ' in step.get('run', '') or 'release.py' in step.get('run', '')
                             for step in publish['steps']))

    def test_setup_quickstart_and_settings_menu(self):
        readme = (ROOT / 'README.md').read_text()
        setup_step = readme.split('3. **Set up or upgrade your project.**', 1)[1].split(
            '4. **Review your settings.**', 1
        )[0]
        upgrade, fresh = setup_step.split('**New to FlightCheck in this project?**', 1)
        self.assertIn('FlightCheck 0.2.1 or later', upgrade)
        self.assertIn('`flightcheck upgrade preview .`', upgrade)
        self.assertIn('/setup/README.md#upgrade-a-configured-project)', upgrade)
        self.assertIn('`flightcheck doctor .`', upgrade)
        commands = re.findall(r'^ +flightcheck .+$', fresh, re.MULTILINE)
        self.assertEqual([command.strip() for command in commands],
                         ['flightcheck init .', 'flightcheck doctor .'])

        skill = (ROOT / 'workflow/skills/flightcheck-init/SKILL.md').read_text()
        review = skill.split('## Review or change an existing setup', 1)[1].split(
            '## Approve, apply and verify', 1
        )[0]
        options = re.findall(r'^\d+\. (.+)$', review, re.MULTILINE)
        self.assertGreater(len(options), 1)
        self.assertEqual(options[-1], 'EXIT')
        self.assertNotIn('EXIT', options[:-1])

    def test_github_release_asset_download_contract(self):
        setup = (ROOT / 'setup/README.md').read_text()
        section = setup.split('### Version-pinned GitHub release assets\n', 1)[1]
        section = section.split('### Reviewed configuration and headless setup\n', 1)[0]
        availability = section.strip().split('\n\n', 1)[0]
        self.assertTrue(availability.startswith(
            'Use this route only after the corresponding GitHub release has been published\n'
            'and its public assets and installations verified.'))
        version = '0.2.0'
        wheel = f'flightcheck-{version}-py3-none-any.whl'
        sdist = f'flightcheck-{version}.tar.gz'
        self.assertIn(f'https://github.com/spring-labs-inc/FlightCheck/releases/tag/v{version})', section)
        self.assertIn(f'https://pypi.org/pypi/flightcheck/{version}/json)', section)
        for asset in (wheel, sdist, 'release.json', 'SHA256SUMS'):
            self.assertIn(f'`{asset}`', section)
        self.assertIn('shasum -a 256 -c SHA256SUMS', section)
        self.assertIn(f'-m pip install ./{wheel}\n', section)
        self.assertIn(f'replace the pip argument with `./{sdist}`', ' '.join(section.split()))
        self.assertNotIn('0.1.0', section)

    def test_homebrew_release_download_contract(self):
        setup = (ROOT / 'setup/README.md').read_text()
        homebrew = setup.split('### Homebrew (macOS Apple silicon)\n', 1)[1]
        homebrew = homebrew.split('### Other terminal installation methods\n', 1)[0]
        self.assertIn('installs the verified `0.2.0` wheel', homebrew)
        self.assertIn('https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.0)', homebrew)
        self.assertIn('4ed198aee9722e2b05395245d0b305fa05f3e8a9821821dea12b398327e3ff95', homebrew)
        self.assertIn('brew upgrade spring-labs-inc/tap/flightcheck', homebrew)
        self.assertIn('macOS 27.2.1 on Apple silicon, Homebrew 7.0.13 and Python 3.13.18', homebrew)
        self.assertIn('upgrade from `0.1.0` to `0.2.0` preserved the configured test project’s '
                      'files and recorded FlightCheck version', homebrew)
        self.assertIn("Tool maintenance does not migrate", homebrew)
        self.assertIn('## Upgrade a configured project', setup)

    def test_required_content_and_release_holds(self):
        self.test_editorial_docs_and_publication_guard()
        guide = (ROOT / 'CONTRIBUTING.md').read_text()
        for phrase in ('passing subset', 'failed comprehensive', 'comprehensive', 'supported reuse',
                       'release holds', 'effective bindings', 'compatibility', 'regression', 'specification'):
            self.assertIn(phrase, guide)

    def test_documented_validation_commands(self):
        guide = (ROOT / 'CONTRIBUTING.md').read_text()
        commands = [shlex.split(line) for block in re.findall(r'```sh\n(.*?)```', guide, re.DOTALL)
                    for line in block.splitlines() if line.strip()]
        self.assertIn(['git', 'diff', '--check'], commands)
        fast = next(argv for argv in commands if argv[:5] == ['python3', '-B', '-m', 'pytest', '-q'])
        self.assertEqual(fast[5:7], ['-p', 'no:cacheprovider'])
        self.assertEqual(fast[7:], [
            'tests/test_contributor_efficiency.py::ContributorEfficiencyTests::test_native_timing_and_identity_reporting',
            'tests/test_contributor_docs.py',
        ])
        self.assertTrue(all((ROOT / node.split('::')[0]).is_file() for node in fast[7:]))
        comprehensive = ['python3', '-B', 'tools/qualify.py', '--evidence-dir', '/private/flightcheck-qualification']
        self.assertIn(comprehensive, commands)
        self.assertTrue((ROOT / comprehensive[2]).is_file())
        workflow = yaml.load((ROOT / '.github/workflows/release.yml').read_text(), Loader=yaml.BaseLoader)
        prepare = workflow['jobs']['prepare']
        steps = prepare['steps']
        checks = next(step for step in steps if step.get('name') == 'Contributor checks')
        retained = next(step for step in steps if step.get('name') == 'Retain contributor qualification evidence')
        build = next(step for step in steps if step.get('name') == 'Prepare exact tagged artifacts')
        self.assertEqual(shlex.split(checks['run']), ['python', *comprehensive[1:-1],
                                                   '$RUNNER_TEMP/flightcheck-qualification'])
        self.assertEqual(prepare['if'], "${{ inputs.mode == 'prepare' }}")
        self.assertLess(steps.index(checks), steps.index(retained))
        self.assertLess(steps.index(retained), steps.index(build))
        self.assertEqual(retained['if'], '${{ always() }}')
        self.assertNotIn('continue-on-error', checks)
        self.assertNotIn('if', build)

        with tempfile.TemporaryDirectory(prefix='flightcheck-fast-path-') as folder:
            fixture = Path(folder) / 'tests'
            fixture.mkdir()
            (fixture / 'test_contributor_efficiency.py').write_text(
                'import unittest\n\n'
                'class ContributorEfficiencyTests(unittest.TestCase):\n'
                '    def test_native_timing_and_identity_reporting(self):\n'
                '        self.fail("fast check fixture failure")\n'
            )
            (fixture / 'test_contributor_docs.py').write_text('def test_selected_docs():\n    pass\n')
            (fixture / 'test_unselected.py').write_text('def test_unselected():\n    raise AssertionError\n')
            environment = {key: value for key, value in os.environ.items() if not key.startswith('PYTEST_')}
            result = subprocess.run([sys.executable, *fast[1:]], cwd=folder, env=environment,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn(f'FAILED {fast[7]}', result.stdout)
            self.assertIn('1 failed, 1 passed', result.stdout)
        self.assertIn('CONTRIBUTING.md', (ROOT / 'AGENTS.md').read_text())
