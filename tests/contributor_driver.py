"""Unchanged assertion drivers, separate from fixture and guard products."""
from contextlib import contextmanager
from pathlib import Path
import re


@contextmanager
def invalidated_proof(pointer):
    """Restore only the injected evidence fault, never durable flight state."""
    if pointer is None:
        yield
        return
    path = Path(pointer['reference'])
    original = path.read_bytes()
    try:
        path.write_bytes(original + b'invalidated-proof')
        yield
    finally:
        path.write_bytes(original)


@contextmanager
def endpoint_drift(case, enabled):
    if not enabled:
        yield
        return
    # The original fixture has no pushurl. Its exact frozen remote inventory,
    # grants and published operations are never edited/restored by this driver.
    case.git(case.root, 'config', 'remote.secondary.pushurl', 'https://github.com/other/repo.git')
    try:
        yield
    finally:
        case.git(case.root, 'config', '--unset', 'remote.secondary.pushurl')


def editorial_docs(case, root):
    """Cheap required-content checks; no release artifact preparation."""
    readme = (root / 'README.md').read_text()
    quickstart = readme.split('## Get started', 1)[1].split('## Guides', 1)[0]
    case.assertIn('"$HOME/.local/share/flightcheck/tool/bin/python" -m pip install --index-url https://pypi.org/simple flightcheck\n',
                  quickstart)
    case.assertNotIn('0.2.0rc3', quickstart)
    case.assertRegex(quickstart, r'(?s)1\. \*\*Check your GitHub connection\.\*\*.*standalone terminal'
                     r'.*flightcheck init \..*flightcheck doctor \.'
                     r'.*4\. \*\*Review your settings\.\*\* Open your project in Codex or Claude Code and start a fresh chat')
    case.assertRegex(quickstart, r'(?s)flightcheck init \..*Setup verified'
                     r'.*4\. \*\*[^\n]+\*\*.*fresh chat.*\$flightcheck-init.*/flightcheck-init'
                     r'.*5\. \*\*[^\n]+\*\*.*fresh chat.*check that `flightcheck` appears'
                     r'.*\$flightcheck start #42.*/flightcheck start #42')
    case.assertNotIn('pipx install "git+https://github.com/spring-labs-inc/FlightCheck.git"', quickstart)
    rows = re.findall(r'^\| \[([^]]+)\]\(([^)]+)\)', readme, re.MULTILINE)
    required = {'Status Card': 'docs/status-card.md', 'Workflow': 'workflow/docs/development-workflow.md',
                'Verdict': 'workflow/docs/development-workflow.md#landing', 'Lifecycle': 'docs/flight-lifecycle.md',
                'Setup': 'setup/README.md', 'Benchmarks': 'docs/benchmark.md', 'Contributing': 'CONTRIBUTING.md'}
    for label, target in required.items():
        matches = [link for name, link in rows if name == label]
        case.assertEqual(len(matches), 1, 'Required guide must be linked exactly once: ' + label)
        case.assertTrue(matches[0].startswith('https://github.com/spring-labs-inc/FlightCheck/blob/main/'))
        case.assertEqual(matches[0].split('/blob/main/', 1)[-1], target)
        case.assertTrue((root / target.split('#', 1)[0]).is_file())
    guide = (root / 'docs/maintainers/releasing.md').read_text()
    for phrase in ('Retained published a2 checkpoint', 'required human reviewers', 'same bytes', 'actual PyPI', 'simulated_registry_match', '#14'):
        case.assertIn(phrase, guide)
    shared = (root / 'setup/README.md').read_text()
    bootstrap = shared.split('### Before a project is configured', 1)[1].split('\n## ', 1)[0]
    case.assertIn('**Local file** is the optional user-scope bootstrap', bootstrap)
    case.assertIn('**Project**, the installed copy', bootstrap)
    discovery = shared.split('## Branded skills, discovery and upgrades', 1)[1].split('\n### ', 1)[0]
    case.assertRegex(discovery, r'(?s)After Apply succeeds.*flightcheck doctor \..*ready_for_client_probe'
                     r'.*fresh chat.*verify the skills provided by the installed version before starting the first flight')
    case.assertIn('python3 -m venv', shared)
    case.assertIn('pip install --index-url https://pypi.org/simple flightcheck', shared)
    case.assertIn('flightcheck doctor .', shared.split('## Troubleshooting', 1)[1].split('\n## ', 1)[0])
    case.assertIn('pipx uninstall flightcheck-cli', shared)
    case.assertIn('Retained published PyPI checkpoint: `flightcheck`, version `0.1.0a2`', shared)
    case.assertIn('pipx install "git+https://github.com/spring-labs-inc/FlightCheck.git"', shared)
    case.assertNotIn('not yet a verified public release', shared)
    uv_blocks = [block.split('```', 1)[0] for block in shared.split('```sh\n')[1:] if block.lstrip().startswith('uv tool install ')]
    case.assertEqual(len(uv_blocks), 1, 'Expected one persistent uv installation alternative')
    uv_command = ' '.join(uv_blocks[0].replace('\\\n', ' ').split())
    case.assertEqual(uv_command, 'uv tool install --python /absolute/path/to/python3 --no-python-downloads --no-config --default-index https://pypi.org/simple flightcheck')
