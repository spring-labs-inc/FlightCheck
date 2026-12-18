"""Cheap editorial and contributor-contract checks without artifact setup."""
import ast
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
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

    def test_packaging_backend_decision(self):
        guide = (ROOT / 'docs/maintainers/releasing.md').read_text()
        self.assertIn('### Backend and source identity\n', guide)
        section = guide.split('### Backend and source identity\n', 1)[1].split('### Embedded archive scope and size\n', 1)[0]
        for claim in (
            'Keep the existing PEP 517 backend',
            '`git archive` and the actual clean Git HEAD commit and tree',
            '`FLIGHTCHECK_BUILD_DEVELOPMENT=1` opt-in',
            'separately labeled immutable development snapshot with the original base revision',
            'source revision and tree, archive and raw commit SHA-256 digests, and staged CLI file hashes',
            '`source-commit.txt` contains the raw Git commit object',
            'Temporary staging copies the CLI modules, `manifest.json`, `source.tar`, `source-commit.txt`',
            'No generated package resources are written into the source checkout',
            "Staging changes the sdist's backend to `setuptools.build_meta`",
            'offline without the original checkout or `.git`',
            'Setuptools handles ordinary metadata generation, package discovery, the console entry point, and wheel and sdist construction',
            'Standard setuptools package data can include these resources and `importlib.resources` can read them',
            'These facilities do not establish immutable Git source capture',
            'Those guarantees would need an equivalent reviewed implementation',
        ):
            with self.subTest(claim=claim):
                self.assertIn(claim, section)
        backend = ast.parse((ROOT / 'build_backend.py').read_text())
        hooks = {node.name for node in backend.body if isinstance(node, ast.FunctionDef)}
        self.assertTrue({'build_wheel', 'build_sdist', 'prepare_metadata_for_build_wheel'} <= hooks)
        self.assertNotIn('build_editable', hooks)
        self.assertIn('Editable installation is unsupported', section)
        self.assertIn('has no PEP 660 `build_editable` hook', section)

    def test_packaging_archive_decision(self):
        guide = (ROOT / 'docs/maintainers/releasing.md').read_text()
        self.assertIn('### Embedded archive scope and size\n', guide)
        section = guide.split('### Embedded archive scope and size\n', 1)[1].split('### Python and platform evidence\n', 1)[0]
        # Exact historical measurements independently recomputed from the
        # accepted artifacts. They must not drift with later checkout contents.
        for measurement in (
            '1b6796bb179e4244e96b816abf3884575d815d83',
            '0447d620c37cc901585939ff32cb939383215d05',
            '`flightcheck-0.2.2-py3-none-any.whl` | 1,594,306 | `7a2ca7d999662158080c634f464d37ed60903b08376ba3ec409cf57d3257c797`',
            '`flightcheck-0.2.2.tar.gz` | 1,570,298 | `a03a65add065d0172015fd12c9208a6da5b40d6550216a5c2770a23ecddfaa1a`',
            '`source.tar` (uncompressed) | 5,990,400 | `9b0c23eedba1984e6db7e5c73bb1bacab46b6d39eeed0cf40c067f4f400e16af`',
            'Compressed `source.tar` member inside the wheel | 1,433,609',
            '370 members, comprising 309 regular files and 61 directories',
            'regular file bodies total 5,711,936 bytes',
            '95 installation records referencing 87 unique source files, totaling 1,964,349 bytes',
        ):
            with self.subTest(measurement=measurement):
                self.assertIn(measurement, section)
        for distinction in (
            '`setup/manifest.json`', '`setup/install.py`',
            'workflow scripts, instructions and reviewer definitions, status-card assets',
            'direct installation inputs and does not establish a minimal runtime dependency inventory',
            'contributor tests, documentation, release tools, benchmarks and example material',
            '`src/flightcheck_cli/source.py:installer` can verify `git write-tree`',
            '`tools/release.py:source_payload` can independently recompute the same tree',
            'Trimming the archive to the installation manifest would change the reconstructed tree',
            'Retain the full archive and canonical installer',
        ):
            with self.subTest(distinction=distinction):
                self.assertIn(distinction, section)

    def test_contributor_noneditable_install(self):
        guide = (ROOT / 'CONTRIBUTING.md').read_text()
        self.assertIn('## Local non-editable installation\n', guide)
        section = guide.split('## Local non-editable installation\n', 1)[1].split('## Qualify a FlightCheck change\n', 1)[0]
        self.assertIn('Editable installation (`pip install -e .`) is unsupported', section)
        self.assertIn('does not implement the PEP 660 editable build hooks', section)
        self.assertIn('separate fresh tool environments', section)
        self.assertIn('outside both the checkout and unpacked sdist, with `PYTHONPATH` excluded', section)
        commands = [line.strip() for block in re.findall(r'```sh\n(.*?)```', section, re.DOTALL)
                    for line in block.splitlines()]
        for command in (
            'unset PYTHONPATH PYTHONHOME VIRTUAL_ENV',
            '"$scratch/build-tools/bin/python" -m pip install -r requirements.dev.txt',
            '"$scratch/build-tools/bin/python" -B -m build --no-isolation --wheel --sdist --outdir "$scratch/dist"',
            'cd "$scratch"',
            'tar -xf "$scratch/dist/flightcheck-$version.tar.gz" -C "$scratch/unpacked"',
            'PIP_NO_INDEX=1 "$scratch/build-tools/bin/python" -B -m build --no-isolation --wheel --outdir "$scratch/rebuilt" "$scratch/unpacked/flightcheck-$version"',
            'for route in dist rebuilt; do',
            'tool="$scratch/tool-$route"',
            'wheel="$scratch/$route/flightcheck-$version-py3-none-any.whl"',
            '"$build_python" -m venv "$tool"',
            '"$tool/bin/python" -B -m pip install --no-index --no-deps "$wheel"',
            '"$tool/bin/flightcheck" --version',
        ):
            with self.subTest(command=command):
                self.assertIn(command, commands)
        import_probe = next(command for command in commands if 'import flightcheck_cli' in command)
        self.assertIn('"$tool/bin/python" -I -B -c ', import_probe)
        self.assertIn('assert Path(sys.prefix).resolve() in origin.parents', import_probe)

    def test_packaging_support_scope(self):
        guide = (ROOT / 'docs/maintainers/releasing.md').read_text()
        self.assertIn('### Python and platform evidence\n', guide)
        section = guide.split('### Python and platform evidence\n', 1)[1].split('## Local owner review\n', 1)[0]
        config = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
        self.assertEqual(config['requires-python'], '>=3.9')
        self.assertIn('Operating System :: POSIX', config['classifiers'])
        for claim in (
            '`requires-python = ">=3.9"` and POSIX',
            'Python 3.9+ on POSIX compatibility floor',
            'Contributor qualification and release preparation require Python 3.11+',
            'own existing persistent interpreter, separately from the installed FlightCheck tool',
            'Linux x86_64, Python 3.13.18 contributor qualification',
            'macOS, Python 3.13.18, isolated published wheel and sdist-derived wheel setup and Doctor',
            '[#122](https://github.com/spring-labs-inc/FlightCheck/issues/122)',
            'ARM64 Omarchy guest under Parallels, Python 3.14.7, published 0.2.2 wheel',
            '[#124](https://github.com/spring-labs-inc/FlightCheck/issues/124#issuecomment-7791413402)',
            'Plain Arch Linux x86_64, Python 3.14.10, frozen 0.2.2-1 recipe',
            'system/adopter Python separation through upgrade and removal',
            'macOS Apple silicon, Python 3.13.18, isolated clean installation and upgrade',
            'Python 3.9.6 on macOS with separate fresh tool and project environments',
            'installed import, explicit setup preview/apply and Doctor from outside the source checkout',
            'Retain its actual artifact identity, interpreter, commands and outcome with the flight evidence',
            'Keep the declared floor and platform limits',
            'Native Windows is unsupported', 'WSL 2 is experimental',
            'the `py3-none-any` wheel tag does not establish cross-platform runtime qualification',
        ):
            with self.subTest(claim=claim):
                self.assertIn(claim, section)

    def test_contributor_packaging_links(self):
        contributor = ROOT / 'CONTRIBUTING.md'
        maintainer = ROOT / 'docs/maintainers/releasing.md'
        for source, link, heading in (
            (contributor, 'docs/maintainers/releasing.md#backend-and-source-identity', '### Backend and source identity'),
            (contributor, 'docs/maintainers/releasing.md#python-and-platform-evidence', '### Python and platform evidence'),
            (maintainer, '../../CONTRIBUTING.md#local-non-editable-installation', '## Local non-editable installation'),
            (maintainer, '#python-and-platform-evidence', '### Python and platform evidence'),
        ):
            with self.subTest(source=source.name, link=link):
                self.assertIn('](' + link + ')', source.read_text())
                relative, _, anchor = link.partition('#')
                target = source.parent / relative if relative else source
                self.assertEqual(heading.lstrip('# ').lower().replace(' ', '-'), anchor)
                self.assertIn(heading + '\n', target.read_text())
        self.assertIn('No publication is involved', contributor.read_text())
        self.assertIn('Keep the declared floor and platform limits', maintainer.read_text())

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
