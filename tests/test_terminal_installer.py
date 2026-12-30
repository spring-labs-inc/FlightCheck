"""Run built terminal artifacts against real disposable Git projects, offline."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile

PRODUCT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1])).resolve()
BASE_PYTHON = str(Path(getattr(sys, "_base_executable", sys.executable)).resolve())
MANUAL_CHECK_PHASE = "Check phase (cheap or authoritative) [authoritative] (enter to accept): "
EXPECTED_TERMINAL_BANNER = """██████  ██      ██████   █████  ██  ██  ██████   █████  ██  ██  ██████   █████  ██  ██
██      ██        ██    ██      ██  ██    ██    ██      ██  ██  ██      ██      ██ ██
██      ██        ██    ██      ██  ██    ██    ██      ██  ██  ██      ██      ████
█████   ██        ██    ██ ███  ██████    ██    ██      ██████  █████   ██      ███
██      ██        ██    ██  ██  ██  ██    ██    ██      ██  ██  ██      ██      ████
██      ██        ██    ██  ██  ██  ██    ██    ██      ██  ██  ██      ██      ██ ██
██      ██████  ██████   █████  ██  ██    ██     █████  ██  ██  ██████   █████  ██  ██"""


class TerminalInstallerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area = tempfile.TemporaryDirectory(prefix="terminal-artifacts-")
        cls.addClassCleanup(cls.area.cleanup)
        cls.artifacts = Path(cls.area.name).resolve() / "artifacts"
        cls.env = dict(os.environ, FLIGHTCHECK_BUILD_DEVELOPMENT="1", PYTHONDONTWRITEBYTECODE="1",
                       GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", PIP_NO_INDEX="1")
        cls.env.pop("PYTHONPATH", None)
        # Build from a disposable checkout, then remove it before any tool runs.
        # Installed behavior must not depend on either this checkout or that copy.
        cls.build_source = Path(cls.area.name).resolve() / "build-source"
        cls.build_source.mkdir()
        names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=PRODUCT).decode().split("\0")
        for name in set(names) - {""}:
            source = PRODUCT / name
            if source.is_file():
                target = cls.build_source / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                target.chmod(stat.S_IMODE(source.stat().st_mode))
        for args in (("init", "-q", "--template="), ("config", "core.hooksPath", os.devnull),
                     ("add", "--force", "."), ("-c", "user.name=Terminal fixture", "-c", "user.email=fixture@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic terminal build fixture")):
            subprocess.run(["git", "-C", str(cls.build_source), *args], env=cls.env, check=True, capture_output=True)
        result = subprocess.run([sys.executable, "-B", "-m", "build", "--wheel", "--sdist", "--no-isolation",
                                 "--outdir", str(cls.artifacts), str(cls.build_source)], env=cls.env, capture_output=True, text=True)
        if result.returncode:
            raise AssertionError("Artifact build failed: " + result.stdout + result.stderr)
        cls.wheel = next(cls.artifacts.glob("*.whl"))
        cls.sdist = next(cls.artifacts.glob("*.tar.gz"))
        shutil.rmtree(cls.build_source)
        cls.tool = Path(cls.area.name).resolve() / "tool"
        cls.install_tool(cls.tool, cls.wheel)

    @classmethod
    def install_tool(cls, destination, wheel):
        subprocess.run([BASE_PYTHON, "-B", "-m", "venv", str(destination)], env=cls.env, check=True, capture_output=True)
        r = subprocess.run([str(destination / "bin/python"), "-B", "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)],
                           env=cls.env, capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(r.stdout + r.stderr)

    def setUp(self):
        from card_fixture import create_runtime_fixture
        self.root = create_runtime_fixture(self, prefix="terminal-project-")
        self.project = self.root / "project"
        self.project.mkdir()
        self.environ = dict(self.env, FLIGHTCHECK_INSTALLER_STATE_DIR=str(self.root / "private-state"))
        for args in (("init", "-q", "-b", "trunk"), ("config", "user.name", "Terminal fixture"),
                     ("config", "user.email", "fixture@example.invalid")):
            self.git(*args)
        owners = {"AGENTS.md": "# Owner policy\n\nDo not replace this.\n", "CLAUDE.md": "# Independent Claude policy\n\nNo provider writes.\n",
                  ".claude/settings.json": '{"permissions":{"allow":["Read(existing/**)"]},"hooks":{}}\n',
                  ".codex/config.toml": 'sandbox_mode = "read-only"\n', "nested/AGENTS.md": "Nested owner policy\n",
                  "LICENSE": "Existing application license\n", "requirements.txt": "# Existing project dependencies\n"}
        for name, text in owners.items():
            p = self.project / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        (self.project / "AGENTS.md").chmod(0o640)
        (self.project / "CLAUDE.md").chmod(0o600)
        self.git("add", ".")
        self.git("-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "commit", "-qm", "Owner project")
        self.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.config = self.root / "choices.json"
        self.values = {"activation": "opt-in", "delivery": "No provider writes; leave edits uncommitted",
                       "evidence_dir": str(self.root / "evidence"), "python": BASE_PYTHON,
                       "default_branch": "trunk", "nit_tracker": "Private notes; no provider writes",
                       "reviewer_access": "Pending native read-only qualification; no grants",
                       "policy_reference": "Owner policy and explicit terminal fixture setup",
                       "checks": [{"name": "Must not run during setup", "command": [BASE_PYTHON, "-c", "raise SystemExit(93)"], "phase": "cheap"}]}
        self.save_config()
        self.plan_path = self.root / "reviewed-plan.json"
        self.before = self.files()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.project), *args], env=self.environ, text=True).strip()

    def save_config(self):
        self.config.write_text(json.dumps(self.values))

    def files(self):
        return {str(p.relative_to(self.project)): (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
                for p in self.project.rglob("*") if p.is_file() and ".git" not in p.relative_to(self.project).parts}

    def cli(self, *args, expected=0, tool=None):
        r = subprocess.run([str((tool or self.tool) / "bin/flightcheck"), *map(str, args), "--json"],
                           cwd=self.project, env=self.environ, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, expected, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def plan(self, agent="both", tool=None):
        return self.cli("init", self.project, "--agent", agent, "--config", self.config, "--plan", self.plan_path, tool=tool)

    def apply(self, expected=0, tool=None):
        return self.cli("init", self.project, "--apply", self.plan_path, expected=expected, tool=tool)

    def assert_inert_tool(self, tool):
        label = tool.name
        home = self.root / ('inert-home-' + label)
        work = self.root / ('inert-cwd-' + label)
        guard = self.root / ('inert-guard-' + label)
        for path in (home, work, guard):path.mkdir()
        (home / 'owner-policy').write_text('Existing global owner policy\n')
        attempts = guard / 'network-attempts'
        attempts.write_text('')
        (guard / 'sitecustomize.py').write_text(
            'import sys\n'
            'def guard(event,args):\n'
            " if event in ('socket.connect','socket.connect_ex','socket.getaddrinfo','socket.bind','subprocess.Popen','os.system','os.posix_spawn','os.exec','os.spawn'):\n"
            '  with open(' + repr(str(attempts)) + ',"a") as log:log.write(event+"\\n")\n'
            '  raise RuntimeError("Network and child processes are blocked during inert import/help")\n'
            'sys.addaudithook(guard)\n')
        def snapshot(root):
            return {str(p.relative_to(root)):
                    (("symlink", os.readlink(p), stat.S_IMODE(p.lstat().st_mode)) if p.is_symlink()
                     else ("directory", stat.S_IMODE(p.stat().st_mode)) if p.is_dir()
                     else (p.read_bytes(), stat.S_IMODE(p.stat().st_mode)))
                    for p in [root, *root.rglob('*')]}
        original_home, original_work, original_project = snapshot(home), snapshot(work), snapshot(self.project)
        env = {**self.environ, 'HOME': str(home), 'PYTHONPATH': str(guard)}
        commands = ([str(tool / 'bin/python'), '-B', '-c', 'import flightcheck_cli; import flightcheck_cli.cli'],
                    [str(tool / 'bin/flightcheck'), '--help'])
        for command in commands:
            result = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(snapshot(home), original_home)
            self.assertEqual(snapshot(work), original_work)
            self.assertEqual(snapshot(self.project), original_project)
            self.assertEqual(attempts.read_text(), '', 'Import/help must not attempt network access or child-process execution')

    def test_import_and_help_preserve_project_and_user_state(self):
        self.assert_inert_tool(self.tool)

    def test_preview_complete_install_and_preservation(self):
        plan = self.plan()
        self.assertEqual(self.files(), self.before, "Preview must not write the project")
        self.assertTrue(plan["plan_sha256"])
        self.assertTrue(all(set(("before", "after", "action", "mode")) <= set(row) for row in plan["operations"]))
        result = self.apply()
        self.assertEqual(result["status"], "ready_for_client_probe")
        self.assertEqual(result["runtime"]["card_http"], "passed")
        self.assertIn("pending", result["client_qualification"])
        for name in ("AGENTS.md", "CLAUDE.md"):
            self.assertTrue((self.project / name).read_bytes().startswith(self.before[name][0]))
            self.assertEqual(stat.S_IMODE((self.project / name).stat().st_mode), self.before[name][1])
        for name in set(self.before) - {"AGENTS.md", "CLAUDE.md"}:
            self.assertEqual(self.files()[name], self.before[name], name)
        for path in (".agents/skills/flightcheck/SKILL.md", ".claude/skills/flightcheck/SKILL.md",
                     ".claude/agents/workflow-code-reviewer.md", ".claude/agents/workflow-evidence-reviewer.md",
                     ".flightcheck/status-card/reply.py", ".flightcheck/scripts/capture_check.py", ".flightcheck/LICENSE"):
            self.assertTrue((self.project / path).is_file(), path)
        installed = self.files()
        again = self.plan()
        self.assertTrue(all(row["action"] == "unchanged" for row in again["operations"]))
        self.apply()
        self.assertEqual(self.files(), installed)
        self.assertEqual(self.cli("doctor", self.project)["status"], "ready_for_client_probe")
        normal_env = dict(self.environ)
        normal_env.pop("PYTHONDONTWRITEBYTECODE", None)
        checked = subprocess.run([str(self.tool / "bin/flightcheck"), "doctor", str(self.project), "--json"],
                                 cwd=self.project, env=normal_env, capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertEqual(self.files(), installed, "Doctor in a normal shell must not create project bytecode or other files")

    def terminal(self, answers, *args):
        code = (
            "import sys\n"
            "from unittest.mock import patch\n"
            "from flightcheck_cli.cli import main\n"
            "def unexpected_prompt(*args):\n"
            "    raise AssertionError('Headless setup attempted to read terminal input')\n"
            "if '--json' in sys.argv:\n"
            "    with patch('builtins.input', unexpected_prompt):\n"
            "        raise SystemExit(main(sys.argv[1:]))\n"
            "with patch.object(sys.stdin, 'isatty', return_value=True):\n"
            "    raise SystemExit(main(sys.argv[1:]))\n"
        )
        return subprocess.run([str(self.tool / "bin/python"), "-B", "-c", code,
                               "init", str(self.project), *map(str, args)], cwd=self.project,
                              env=self.environ, input="\n".join(answers) + "\n", capture_output=True,
                              text=True, timeout=60)

    def terminal_plan(self, transcript):
        path = next(line.removeprefix("Saved plan: ") for line in transcript.splitlines()
                    if line.startswith("Saved plan: "))
        return json.loads(Path(path).read_text())

    @contextmanager
    def first_time_terminal(self, *args, lock_probe=False):
        command = [str(self.tool / "bin/flightcheck"), "init", str(self.project), *map(str, args)]
        if lock_probe:
            # Signal immediately before waiting on the real OS lock.
            probe = """
import fcntl, sys
from flightcheck_cli.cli import main
original = fcntl.flock
def observed(fd, operation):
    print("waiting on installer lock", flush=True)
    return original(fd, operation)
fcntl.flock = observed
raise SystemExit(main(sys.argv[1:]))
"""
            command = [str(self.tool / "bin/python"), "-uB", "-c", probe, *command[1:]]
        master, slave = pty.openpty()
        try:
            with subprocess.Popen(command, cwd=self.project, env=dict(self.environ, PYTHONUNBUFFERED="1"),
                                  stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
                os.close(slave)
                slave = None
                transcript = bytearray()

                def send(*lines):
                    os.write(master, ("\n".join(lines) + "\n").encode())

                def wait_for(fragment):
                    deadline = time.monotonic() + 30
                    while fragment.encode() not in transcript:
                        ready, _, _ = select.select([child.stdout], [], [], max(0, deadline - time.monotonic()))
                        self.assertTrue(ready, transcript.decode(errors="replace"))
                        chunk = os.read(child.stdout.fileno(), 8192)
                        self.assertTrue(chunk, transcript.decode(errors="replace"))
                        transcript.extend(chunk)

                def finish():
                    output, _ = child.communicate(timeout=30)
                    transcript.extend(output)
                    return child.returncode, transcript.decode()

                try:
                    yield send, wait_for, finish
                finally:
                    if child.poll() is None:
                        child.kill()
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)

    def first_time_run(self, answers, *args):
        with self.first_time_terminal(*args) as (send, _, finish):
            if answers:
                send(*answers)
            return finish()

    def terminal_at_prompts(self, exchanges, *, options=()):
        trace = self.root / "terminal-processes.jsonl"
        if trace.exists():
            trace.unlink()
        code = (
            "import json,os,subprocess,sys\n"
            "from unittest.mock import patch\n"
            "from flightcheck_cli.cli import main\n"
            "start=subprocess.Popen\n"
            "def observed(args,*rest,**kwargs):\n"
            "    with open(os.environ['TERMINAL_TEST_TRACE'],'a') as out:\n"
            "        print(json.dumps(args,default=str),file=out)\n"
            "    return start(args,*rest,**kwargs)\n"
            "with patch.object(sys.stdin,'isatty',return_value=True), patch.object(subprocess,'Popen',observed):\n"
            "    raise SystemExit(main(sys.argv[1:]))\n"
        )
        command = [str(self.tool / "bin/python"), "-IBu", "-c", code, "init", str(self.project), *options]
        before = self.files()
        transcript = bytearray()
        offset = 0
        with subprocess.Popen(command, cwd=self.project, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, env=dict(self.environ, TERMINAL_TEST_TRACE=str(trace))) as child:
            try:
                for prompt, answer in exchanges:
                    marker = ("\n\n" + prompt).encode()
                    deadline = time.monotonic() + 20
                    while transcript.find(marker, offset) < 0:
                        ready, _, _ = select.select([child.stdout], [], [], max(0, deadline - time.monotonic()))
                        self.assertTrue(ready, transcript.decode(errors="replace"))
                        output = os.read(child.stdout.fileno(), 4096)
                        self.assertTrue(output, transcript.decode(errors="replace"))
                        transcript.extend(output)
                    offset = transcript.index(marker, offset) + len(marker)
                    self.assertEqual(self.files(), before, "Detection and preview must leave project files untouched")
                    child.stdin.write((answer + "\n").encode())
                    child.stdin.flush()
                output, _ = child.communicate(timeout=30)
                transcript.extend(output)
            finally:
                if child.poll() is None:
                    child.kill()
        argv = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertFalse(any("-m" in args and {"unittest", "pytest"}.intersection(args) for args in argv))
        return child.returncode, transcript.decode()

    def test_terminal_choices_and_noninteractive_requirements(self):
        denied = self.cli("init", self.project, expected=1)
        self.assertIn("--config", denied["error"])
        self.assertEqual(self.files(), self.before)
        plan = self.terminal([], "--agent", "claude", "--config", self.config,
                             "--plan", self.plan_path, "--json")
        self.assertEqual(plan.returncode, 0, plan.stdout + plan.stderr)
        document = json.loads(plan.stdout)
        self.assertEqual(document["configuration_input"], self.values)
        self.assertEqual(self.files(), self.before)
        self.assertFalse((self.project / ".agents").exists())

    def test_configured_terminal_keeps_custom_check_despite_detection(self):
        (self.project / "tests").mkdir()
        (self.project / "tests/test_smoke.py").write_text("def test_smoke(): pass\n")
        (self.project / "pytest.ini").write_text("[pytest]\n")
        self.git("add", "pytest.ini", "tests/test_smoke.py")
        self.plan()
        self.apply()
        before = self.files()
        again = self.terminal([], "--plan", self.plan_path, "--json")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertEqual(json.loads(again.stdout)["configuration"]["checks"], self.values["checks"])
        self.assertEqual(self.files(), before)

    def test_fresh_terminal_interview_previews_defaults_and_apply(self):
        check = "git diff --check"
        for approval in ("", "n"):
            with self.subTest(approval=approval):
                denied = self.terminal(["claude", "", "trunk", "", check, "", approval])
                self.assertEqual(denied.returncode, 0, denied.stdout + denied.stderr)
                self.assertTrue(denied.stdout.startswith(
                    EXPECTED_TERMINAL_BANNER + "\n\n\nThanks for starting FlightCheck configuration! Crew boards first, let's get started:"))
                for fragment in ("\n\nClient (codex, claude, or both): ",
                                 "\n\nProject Python (existing environment) [" + BASE_PYTHON + "] (enter to accept): ",
                                 "\n\nActual default branch (suggested: trunk) (type in the branch name): ",
                                 "\n\nPrivate evidence directory outside project [",
                                 "\n\nExisting non-mutating project check command",
                                 "\n\n" + MANUAL_CHECK_PHASE,
                                 "\n\nApply this complete installation? [y/N]: ",
                                 "(enter to accept): ",
                                 "Activation: opt-in", "Delivery: No provider writes without owner approval",
                                 "Minor follow-ups: Inherit the main tracker when configured",
                                 "Project policy: Existing project instructions and owner-confirmed terminal setup",
                                 "Reviewer access: Pending native read-only probe; no automatic grants",
                                 "Status sync: disabled", "Automatic cleanup: Off"):
                    self.assertIn(fragment, denied.stdout)
                for obsolete in ("Project instructions/configuration", "Confirm project choices together",
                                 "Project policy/setup decision reference ("):
                    self.assertNotIn(obsolete, denied.stdout)
                self.assertLess(denied.stdout.index("Project checks (authoritative): git diff --check"),
                                denied.stdout.index("Apply this complete installation? [y/N]"))
                self.assertEqual(self.files(), self.before)
        result = self.terminal(["", "trunk", "", check, "", "yes"], "--agent", "claude")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Client (codex, claude, or both)", result.stdout)
        self.assertIn("Setup verified", result.stdout)
        self.assertIn("ready_for_client_probe", result.stdout)
        project = json.loads((self.project / ".flightcheck/project.json").read_text())
        self.assertEqual(project["activation"], "opt-in")
        self.assertEqual(project["delivery"], "No provider writes without owner approval")
        self.assertIsNone(project["nit_tracker"])
        self.assertEqual(project["checks"], [
            {"name": "Project checks", "command": ["git", "diff", "--check"], "phase": "authoritative"}])
        self.assertFalse((self.project / ".agents").exists(), "Explicit Claude selection must not install Codex")
        saved = self.terminal_plan(result.stdout)
        self.assertEqual(saved["configuration"]["checks"], project["checks"])

    def test_terminal_check_suggestion_requires_confirmation(self):
        tests = self.project / "tests"
        tests.mkdir()
        test_file = tests / "test_smoke.py"
        test_file.write_text("import unittest\nraise RuntimeError('setup must not run tests')\n"
                             "class Smoke(unittest.TestCase):\n    def test_smoke(self):\n        pass\n")
        self.git("add", "tests/test_smoke.py")
        answers = ["", "trunk", ""]
        args = ("--agent", "codex", "--plan", self.plan_path)
        for response in ("Y", "yes"):
            result = self.terminal([*answers, response, "n"], *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Evidence: tracked unittest TestCase files in tests/", result.stdout)
            self.assertIn("\n\nUse this project check? [y/N]: ", result.stdout)
            plan = json.loads(self.plan_path.read_text())
            self.assertEqual(plan["configuration"]["checks"][0]["command"],
                             [BASE_PYTHON, "-B", "-m", "unittest", "discover", "-s", "tests"])
        self.plan_path.unlink()
        for response in ("", "n"):
            with self.subTest(response=response):
                empty = self.terminal([*answers, response, ""], *args)
                self.assertEqual(empty.returncode, 1, empty.stdout + empty.stderr)
                self.assertIn("leave setup pending", empty.stdout)
                self.assertFalse(self.plan_path.exists())
                self.assertFalse((self.project / ".flightcheck").exists())

        (self.project / "pytest.ini").write_text("[pytest]\n")
        self.git("add", "pytest.ini")
        pytest_answers = [sys.executable, *answers[1:]]
        mixed = self.terminal([*pytest_answers, ""], *args)
        self.assertEqual(mixed.returncode, 1, mixed.stdout + mixed.stderr)
        self.assertNotIn("Detected project check", mixed.stdout)
        self.assertFalse(self.plan_path.exists())

        test_file.write_text("def test_smoke():\n    raise RuntimeError('setup must not run tests')\n")
        result = self.terminal([*pytest_answers, "y", "n"], *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Evidence: tracked pytest.ini and tests/test_*.py", result.stdout)
        plan = json.loads(self.plan_path.read_text())
        self.assertEqual(plan["configuration"]["checks"][0]["command"], [sys.executable, "-B", "-m", "pytest"])
        override = self.terminal([*pytest_answers, "n", "git diff --check", "", "n"], *args)
        self.assertEqual(override.returncode, 0, override.stdout + override.stderr)
        plan = json.loads(self.plan_path.read_text())
        self.assertEqual(plan["configuration"]["checks"][0]["command"], ["git", "diff", "--check"])
        if sys.version_info >= (3, 11):
            self.git("rm", "-f", "pytest.ini")
            (self.project / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
            self.git("add", "pyproject.toml")
            result = self.terminal([*pytest_answers, "yes", "n"], *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('tracked pyproject.toml declares pytest testpaths = ["tests"]', result.stdout)
            plan = json.loads(self.plan_path.read_text())
            self.assertEqual(plan["configuration"]["checks"][0]["command"], [sys.executable, "-B", "-m", "pytest"])

    def test_terminal_rejects_nonrunnable_check_signals(self):
        tests = self.project / "tests"
        tests.mkdir()
        smoke = tests / "test_smoke.py"
        args = ("--agent", "codex", "--plan", self.plan_path)
        cases = [
            {"tests/test_smoke.py": "import unittest\nclass Empty(unittest.TestCase):\n    pass\n"},
            {"tests/test_smoke.py": "def test_smoke():\n    pass\n", "pytest.ini": "invalid config\n"},
            {"tests/test_smoke.py": "def test_smoke():\n    pass\n",
             "pytest.ini": "[pytest]\npython_files = check_*.py\n"},
            {"subproject_a/pytest.ini": "[pytest]\n", "subproject_a/tests/test_smoke.py": "def test_a(): pass\n",
             "subproject_b/pytest.ini": "[pytest]\n", "subproject_b/tests/test_smoke.py": "def test_b(): pass\n"},
        ]
        for files in cases:
            with self.subTest(files=tuple(files)):
                for name, contents in files.items():
                    target = self.project / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(contents)
                self.git("add", "--", *files)
                result = self.terminal([sys.executable, "trunk", "", ""], *args)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn("Detected project check", result.stdout)
                self.assertFalse(self.plan_path.exists())
                self.assertFalse((self.project / ".flightcheck").exists())
                self.git("rm", "-f", "--", *files)
        self.assertFalse(smoke.exists())

    @unittest.skipUnless(sys.version_info >= (3, 11), "pytest pyproject detection uses tomllib")
    def test_untracked_pytest_ini_overrides_tracked_pyproject_evidence(self):
        (self.project / "tests").mkdir()
        (self.project / "tests/test_smoke.py").write_text(
            "raise RuntimeError('setup must not import tests')\ndef test_smoke(): pass\n")
        (self.project / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
        self.git("add", "pyproject.toml", "tests/test_smoke.py")
        shadow = self.project / "pytest.ini"
        shadow.write_text("[pytest]\npython_files = check_*.py\n")
        answers = [sys.executable, "trunk", ""]
        args = ("--agent", "codex", "--plan", self.plan_path)

        pending = self.terminal([*answers, ""], *args)
        self.assertEqual(pending.returncode, 1, pending.stdout + pending.stderr)
        self.assertIn("Existing non-mutating project check command", pending.stdout)
        self.assertNotIn("Detected project check", pending.stdout)
        self.assertFalse(self.plan_path.exists())
        self.assertFalse((self.project / ".flightcheck").exists())

        shadow.unlink()
        suggested = self.terminal([*answers, "Y", "n"], *args)
        self.assertEqual(suggested.returncode, 0, suggested.stdout + suggested.stderr)
        self.assertIn('tracked pyproject.toml declares pytest testpaths = ["tests"]', suggested.stdout)
        plan = json.loads(self.plan_path.read_text())
        self.assertEqual(plan["configuration"]["checks"][0]["command"], [sys.executable, "-B", "-m", "pytest"])

    def test_terminal_prompts_are_visible_before_each_answer(self):
        startup = [
            ("Client (codex, claude, or both): ", "codex"),
            ("Project Python (existing environment) [", ""),
            ("Actual default branch (suggested: trunk) (type in the branch name): ", "trunk"),
            ("Private evidence directory outside project [", ""),
        ]
        manual = ("Existing non-mutating project check command", "git diff --check")
        apply = ("Apply this complete installation? [y/N]: ", "n")
        code, output = self.terminal_at_prompts([*startup, manual, (MANUAL_CHECK_PHASE, ""), apply])
        self.assertEqual(code, 0, output)
        self.assertTrue(output.startswith(EXPECTED_TERMINAL_BANNER + "\n"))
        (self.project / "tests").mkdir()
        (self.project / "tests/test_smoke.py").write_text("def test_smoke():\n    raise RuntimeError('never run during setup')\n")
        (self.project / "pytest.ini").write_text("[pytest]\n")
        self.git("add", "pytest.ini", "tests/test_smoke.py")
        startup[1] = (startup[1][0], sys.executable)
        confirm = "Use this project check? [y/N]: "
        code, output = self.terminal_at_prompts([*startup, (confirm, "Y"), apply])
        self.assertEqual(code, 0, output)
        self.assertIn("Detected project check", output)

    @unittest.skipUnless(sys.version_info >= (3, 11), "pytest pyproject detection uses tomllib")
    def test_confirmed_pyproject_suggestion_is_applied_without_running_it(self):
        for response in ("Y", "yes", "override"):
            with self.subTest(response=response):
                self.setUp()
                (self.project / "tests").mkdir()
                (self.project / "tests/test_smoke.py").write_text(
                    "raise RuntimeError('setup must not import this module')\ndef test_smoke(): pass\n")
                (self.project / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
                self.git("add", "pyproject.toml", "tests/test_smoke.py")
                expected = [sys.executable, "-B", "-m", "pytest"]
                prompts = [
                    ("Project Python (existing environment) [", sys.executable),
                    ("Actual default branch (suggested: trunk) (type in the branch name): ", "trunk"),
                    ("Private evidence directory outside project [", ""),
                    ("Use this project check? [y/N]: ", response if response != "override" else "n"),
                ]
                if response == "override":
                    prompts.extend([("Existing non-mutating project check command", "python -m pytest -q"),
                                    (MANUAL_CHECK_PHASE, "")])
                    expected = ["python", "-m", "pytest", "-q"]
                prompts.append(("Apply this complete installation? [y/N]: ", "Y"))
                code, output = self.terminal_at_prompts(prompts, options=("--agent", "codex"))
                self.assertEqual(code, 0, output)
                self.assertIn('tracked pyproject.toml declares pytest testpaths = ["tests"]', output)
                confirmed = json.loads((self.project / ".flightcheck/project.json").read_text())
                self.assertEqual(confirmed["checks"][0]["command"], expected)

    def test_pytest_suggestion_requires_pytest_in_selected_python(self):
        (self.project / "tests").mkdir()
        (self.project / "tests/test_smoke.py").write_text("def test_smoke(): pass\n")
        (self.project / "pytest.ini").write_text("[pytest]\n")
        self.git("add", "pytest.ini", "tests/test_smoke.py")
        environment = self.root / "python-without-pytest"
        subprocess.run([BASE_PYTHON, "-B", "-m", "venv", "--without-pip", str(environment)],
                       env=self.environ, check=True, capture_output=True)
        missing = str(environment / "bin/python")
        absent = subprocess.run(
            [missing, "-I", "-B", "-c", "import importlib.util; assert importlib.util.find_spec('pytest') is None"],
            env=self.environ, capture_output=True, text=True)
        self.assertEqual(absent.returncode, 0, absent.stdout + absent.stderr)
        manual = ("Existing non-mutating project check command", "")
        confirm = ("Use this project check? [y/N]: ", "Y")
        apply = ("Apply this complete installation? [y/N]: ", "Y")
        rest = [("Actual default branch (suggested: trunk)", "trunk"),
                ("Private evidence directory outside project [", "")]
        python_prompt = "Project Python (existing environment) ["
        options = ("--agent", "codex")

        code, output = self.terminal_at_prompts([(python_prompt, missing), *rest, manual], options=options)
        self.assertEqual(code, 1, output)
        self.assertNotIn("Detected project check", output)
        self.assertFalse(self.plan_path.exists())
        self.assertFalse((self.project / ".flightcheck").exists())

        code, output = self.terminal_at_prompts(
            [(python_prompt, sys.executable), *rest, confirm, apply], options=options)
        self.assertEqual(code, 0, output)
        confirmed = json.loads((self.project / ".flightcheck/project.json").read_text())
        self.assertEqual(confirmed["checks"][0]["command"], [sys.executable, "-B", "-m", "pytest"])

    def test_pytest_suggestion_ignores_module_that_opts_out(self):
        (self.project / "tests").mkdir()
        test_file = self.project / "tests/test_smoke.py"
        smoke = "def test_smoke(): pass\n"
        test_file.write_text("__test__ = False\n" + smoke)
        (self.project / "pytest.ini").write_text("[pytest]\n")
        self.git("add", "pytest.ini", "tests/test_smoke.py")
        startup = [("Project Python (existing environment) [", sys.executable),
                   ("Actual default branch (suggested: trunk)", "trunk"),
                   ("Private evidence directory outside project [", "")]
        options = ("--agent", "codex")
        manual = ("Existing non-mutating project check command", "")
        code, output = self.terminal_at_prompts([*startup, manual], options=options)
        self.assertEqual(code, 1, output)
        self.assertNotIn("Detected project check", output)
        self.assertFalse(self.plan_path.exists())
        self.assertFalse((self.project / ".flightcheck").exists())

        test_file.write_text(smoke)
        confirm = ("Use this project check? [y/N]: ", "Y")
        apply = ("Apply this complete installation? [y/N]: ", "n")
        code, output = self.terminal_at_prompts([*startup, confirm, apply], options=options)
        self.assertEqual(code, 0, output)
        plan = self.terminal_plan(output)
        self.assertEqual(plan["configuration"]["checks"][0]["command"], [sys.executable, "-B", "-m", "pytest"])

    def test_pytest_suggestion_ignores_function_that_opts_out(self):
        (self.project / "tests").mkdir()
        test_file = self.project / "tests/test_smoke.py"
        imported = self.root / "test-smoke-imported"
        smoke = "from pathlib import Path\n" + f"Path({str(imported)!r}).touch()\n" + "def test_smoke(): pass\n"
        test_file.write_text(smoke + "test_smoke.__test__ = False\n")
        (self.project / "pytest.ini").write_text("[pytest]\n")
        self.git("add", "pytest.ini", "tests/test_smoke.py")
        startup = [("Project Python (existing environment) [", sys.executable),
                   ("Actual default branch (suggested: trunk)", "trunk"),
                   ("Private evidence directory outside project [", "")]
        options = ("--agent", "codex")
        manual = ("Existing non-mutating project check command", "")
        code, output = self.terminal_at_prompts([*startup, manual], options=options)
        self.assertEqual(code, 1, output)
        self.assertNotIn("Detected project check", output)
        self.assertFalse(self.plan_path.exists())
        self.assertFalse((self.project / ".flightcheck").exists())
        self.assertFalse(imported.exists())

        test_file.write_text(smoke)
        confirm = ("Use this project check? [y/N]: ", "Y")
        apply = ("Apply this complete installation? [y/N]: ", "n")
        code, output = self.terminal_at_prompts([*startup, confirm, apply], options=options)
        self.assertEqual(code, 0, output)
        plan = self.terminal_plan(output)
        self.assertEqual(plan["configuration"]["checks"][0]["command"], [sys.executable, "-B", "-m", "pytest"])
        self.assertFalse(imported.exists())

    def test_pytest_suggestion_ignores_fixture_named_like_a_test(self):
        (self.project / "tests").mkdir()
        test_file = self.project / "tests/test_smoke.py"
        imported = self.root / "test-smoke-imported"
        prefix = "import pytest\nfrom pathlib import Path\n" + f"Path({str(imported)!r}).touch()\n"
        smoke = "def test_smoke(): pass\n"
        test_file.write_text(prefix + "@pytest.fixture\n" + smoke)
        (self.project / "pytest.ini").write_text("[pytest]\n")
        self.git("add", "pytest.ini", "tests/test_smoke.py")
        startup = [("Project Python (existing environment) [", sys.executable),
                   ("Actual default branch (suggested: trunk)", "trunk"),
                   ("Private evidence directory outside project [", "")]
        options = ("--agent", "codex")
        manual = ("Existing non-mutating project check command", "")
        code, output = self.terminal_at_prompts([*startup, manual], options=options)
        self.assertEqual(code, 1, output)
        self.assertNotIn("Detected project check", output)
        self.assertFalse(self.plan_path.exists())
        self.assertFalse((self.project / ".flightcheck").exists())
        self.assertFalse(imported.exists())

        test_file.write_text(prefix + smoke)
        confirm = ("Use this project check? [y/N]: ", "Y")
        apply = ("Apply this complete installation? [y/N]: ", "n")
        code, output = self.terminal_at_prompts([*startup, confirm, apply], options=options)
        self.assertEqual(code, 0, output)
        plan = self.terminal_plan(output)
        self.assertEqual(plan["configuration"]["checks"][0]["command"], [sys.executable, "-B", "-m", "pytest"])
        self.assertFalse(imported.exists())

    def test_pytest_suggestion_rejects_a_project_module_that_shadows_pytest(self):
        (self.project / "tests").mkdir()
        (self.project / "tests/test_smoke.py").write_text("def test_smoke(): pass\n")
        (self.project / "pytest.ini").write_text("[pytest]\n")
        self.git("add", "pytest.ini", "tests/test_smoke.py")
        shadow = self.project / "pytest.py"
        marker = self.root / "project-pytest-imported"
        shadow.write_text("from pathlib import Path\n" + f"Path({str(marker)!r}).touch()\n")
        startup = [("Project Python (existing environment) [", sys.executable),
                   ("Actual default branch (suggested: trunk)", "trunk"),
                   ("Private evidence directory outside project [", "")]
        options = ("--agent", "codex")
        manual = ("Existing non-mutating project check command", "")
        code, output = self.terminal_at_prompts([*startup, manual], options=options)
        self.assertEqual(code, 1, output)
        self.assertNotIn("Detected project check", output)
        self.assertFalse(self.plan_path.exists())
        self.assertFalse((self.project / ".flightcheck").exists())
        self.assertFalse(marker.exists())

        shadow.unlink()
        confirm = ("Use this project check? [y/N]: ", "Y")
        apply = ("Apply this complete installation? [y/N]: ", "n")
        code, output = self.terminal_at_prompts([*startup, confirm, apply], options=options)
        self.assertEqual(code, 0, output)
        plan = self.terminal_plan(output)
        self.assertEqual(plan["configuration"]["checks"][0]["command"], [sys.executable, "-B", "-m", "pytest"])
        self.assertFalse(marker.exists())

    def test_unittest_suggestion_rejects_a_project_module_that_shadows_unittest(self):
        (self.project / "tests").mkdir()
        (self.project / "tests/test_smoke.py").write_text(
            "import unittest\nclass Smoke(unittest.TestCase):\n    def test_smoke(self): pass\n")
        self.git("add", "tests/test_smoke.py")
        shadow = self.project / "unittest.py"
        marker = self.root / "project-unittest-imported"
        shadow.write_text("from pathlib import Path\n" + f"Path({str(marker)!r}).touch()\n")
        startup = [("Project Python (existing environment) [", BASE_PYTHON),
                   ("Actual default branch (suggested: trunk)", "trunk"),
                   ("Private evidence directory outside project [", "")]
        options = ("--agent", "codex")
        manual = ("Existing non-mutating project check command", "")
        code, output = self.terminal_at_prompts([*startup, manual], options=options)
        self.assertEqual(code, 1, output)
        self.assertNotIn("Detected project check", output)
        self.assertFalse(self.plan_path.exists())
        self.assertFalse((self.project / ".flightcheck").exists())
        self.assertFalse(marker.exists())

        shadow.unlink()
        confirm = ("Use this project check? [y/N]: ", "Y")
        apply = ("Apply this complete installation? [y/N]: ", "Y")
        code, output = self.terminal_at_prompts([*startup, confirm, apply], options=options)
        self.assertEqual(code, 0, output)
        saved = json.loads((self.project / ".flightcheck/project.json").read_text())
        self.assertEqual(saved["checks"][0]["command"], [BASE_PYTHON, "-B", "-m", "unittest", "discover", "-s", "tests"])
        self.assertFalse(marker.exists())

    def test_unittest_suggestion_leaves_custom_discovery_pending(self):
        (self.project / "tests").mkdir()
        test_file = self.project / "tests/test_smoke.py"
        smoke = "import unittest\nclass Smoke(unittest.TestCase):\n    def test_smoke(self): pass\n"
        test_file.write_text(smoke + "\ndef load_tests(loader, tests, pattern):\n    return unittest.TestSuite()\n")
        self.git("add", "tests/test_smoke.py")
        startup = [("Project Python (existing environment) [", BASE_PYTHON),
                   ("Actual default branch (suggested: trunk)", "trunk"),
                   ("Private evidence directory outside project [", "")]
        options = ("--agent", "codex")
        manual = ("Existing non-mutating project check command", "")
        code, output = self.terminal_at_prompts([*startup, manual], options=options)
        self.assertEqual(code, 1, output)
        self.assertNotIn("Detected project check", output)
        self.assertFalse(self.plan_path.exists())
        self.assertFalse((self.project / ".flightcheck").exists())

        test_file.write_text(smoke)
        confirm = ("Use this project check? [y/N]: ", "Y")
        apply = ("Apply this complete installation? [y/N]: ", "Y")
        code, output = self.terminal_at_prompts([*startup, confirm, apply], options=options)
        self.assertEqual(code, 0, output)
        saved = json.loads((self.project / ".flightcheck/project.json").read_text())
        self.assertEqual(saved["checks"][0]["command"], [BASE_PYTHON, "-B", "-m", "unittest", "discover", "-s", "tests"])

    def test_terminal_pending_check_stays_unconfigured(self):
        for hints in ((), ("Makefile", "package.json")):
            with self.subTest(hints=hints):
                for hint in hints:
                    (self.project / hint).write_text("")
                before = self.files()
                result = self.terminal(["", "trunk", "", ""], "--agent", "codex", "--plan", self.plan_path)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("Project check: pending. Setup is incomplete.", result.stdout)
                self.assertIn("enter to leave setup pending", result.stdout)
                self.assertIn("guided flightcheck-init", result.stderr)
                self.assertIn("--config", result.stderr)
                self.assertNotIn("Apply this complete installation?", result.stdout)
                self.assertFalse(self.plan_path.exists())
                self.assertFalse((self.root / "private-state").exists())
                self.assertEqual(self.files(), before)
                self.assertEqual(self.cli("inspect", self.project)["configuration"]["status"], "unconfigured")
                self.assertEqual(self.cli("doctor", self.project, expected=1)["status"], "incomplete")
        missing_branch = self.terminal(["", ""], "--agent", "codex")
        self.assertEqual(missing_branch.returncode, 1, missing_branch.stdout + missing_branch.stderr)
        self.assertIn("A value is required for Actual default branch", missing_branch.stderr)
        self.assertFalse(self.plan_path.exists())

    def test_denied_apply_at_installer_state_reuses_reviewed_plan(self):
        self.plan()
        original = self.plan_path.read_bytes()
        code = (
            "import sys\n"
            "from unittest.mock import patch\n"
            "from flightcheck_cli.cli import main\n"
            "with patch('flightcheck_cli.transaction.directory', "
            "side_effect=PermissionError('private installer-state directory blocked')):\n"
            "    raise SystemExit(main(sys.argv[1:]))\n"
        )
        denied = subprocess.run([str(self.tool / "bin/python"), "-B", "-c", code, "init", str(self.project),
                                 "--apply", str(self.plan_path), "--json"], cwd=self.project,
                                env=self.environ, capture_output=True, text=True, timeout=60)
        self.assertEqual(denied.returncode, 1, denied.stdout + denied.stderr)
        result = json.loads(denied.stdout)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("private installer-state directory blocked", result["error"])
        self.assertEqual(self.files(), self.before)
        self.assertEqual(self.plan_path.read_bytes(), original)
        self.assertEqual(self.apply()["status"], "ready_for_client_probe")
        self.assertEqual(self.cli("doctor", self.project)["status"], "ready_for_client_probe")

    def test_plan_drift_links_and_conflicts(self):
        self.plan()
        (self.project / "CLAUDE.md").write_text("Later owner edit\n")
        edited = self.files()
        self.assertIn("stale", self.apply(expected=1)["error"])
        self.assertEqual(self.files(), edited)
        (self.project / "CLAUDE.md").write_bytes(self.before["CLAUDE.md"][0])
        self.plan()
        (self.project / "AGENTS.md").chmod(0o600)
        self.assertIn("stale", self.apply(expected=1)["error"])
        (self.project / "AGENTS.md").chmod(self.before["AGENTS.md"][1])
        # A reviewed plan cannot be silently retargeted or have its config edited.
        raw = self.plan_path.read_bytes()
        changed = json.loads(raw)
        changed["configuration"]["delivery"] = "Changed grant"
        self.plan_path.write_text(json.dumps(changed))
        self.assertIn("digest", self.apply(expected=1)["error"])
        self.plan_path.write_bytes(raw)
        original = self.project / "CLAUDE.md"
        owner_copy = self.root / "owner-copy"
        owner_copy.write_bytes(original.read_bytes())
        original.unlink()
        original.symlink_to(owner_copy)
        self.assertIn("symlink", self.apply(expected=1)["error"].lower())
        self.assertEqual(owner_copy.read_bytes(), self.before["CLAUDE.md"][0])
        original.unlink()
        original.write_bytes(self.before["CLAUDE.md"][0])
        original.chmod(self.before["CLAUDE.md"][1])
        # Replace the entire CLI with another source/asset version, then apply
        # the old reviewed plan. This is an actual independent Plan challenge.
        other = self.variant_tool()
        self.assertIn("stale", self.apply(tool=other, expected=1)["error"])
        self.assertEqual(self.files(), self.before)
        self.apply()
        owned = self.project / ".flightcheck/scripts/handoff.py"
        owned.write_bytes(owned.read_bytes() + b"\n# Owner change\n")
        modified = self.files()
        self.cli("init", self.project, "--agent", "both", "--config", self.config, expected=1)
        self.assertEqual(self.files(), modified)

    def test_failed_verification_restores_bytes_and_modes(self):
        runtime = self.root / "fail-runtime"
        runtime.write_text("#!" + BASE_PYTHON + "\nimport os,sys\nif '--runtime-worker' in sys.argv: raise SystemExit(89)\nos.execv(" + repr(BASE_PYTHON) + ",[" + repr(BASE_PYTHON) + "]+sys.argv[1:])\n")
        runtime.chmod(0o700)
        self.values["python"] = str(runtime)
        self.save_config()
        self.plan()
        result = self.apply(expected=1)
        self.assertIn("original project restored", result["error"])
        self.assertEqual(self.files(), self.before)
        self.assertFalse((self.project / ".flightcheck").exists(), "New empty staging directories should be removed")
        journals = list((self.root / "private-state").rglob("transaction.json"))
        self.assertEqual(len(journals), 1)
        self.assertEqual(json.loads(journals[0].read_text())["status"], "rolled_back")
        self.assertEqual(self.cli("recover", self.project)["status"], "rolled_back")

    def interrupt_installation(self):
        self.plan()
        code = """from contextlib import contextmanager
import os
import flightcheck_cli.cli as cli
original=cli.installer
@contextmanager
def interrupted():
    with original() as (module,*rest):
        write=module.write_file
        def crash(root,name,before,after,**kwargs):
            write(root,name,before,after,**kwargs)
            if name=='CLAUDE.md':os._exit(77)
        module.write_file=crash
        yield (module,*rest)
cli.installer=interrupted
raise SystemExit(cli.main(['init',TARGET,'--apply',PLAN,'--json']))
""".replace("TARGET", repr(str(self.project))).replace("PLAN", repr(str(self.plan_path)))
        r = subprocess.run([str(self.tool / "bin/python"), "-B", "-c", code], cwd=self.project, env=self.environ, capture_output=True)
        self.assertEqual(r.returncode, 77, r.stdout + r.stderr)

    def test_crash_recovery_refuses_new_owner_edits(self):
        self.interrupt_installation()
        after = self.files()
        self.assertNotEqual(after["CLAUDE.md"], self.before["CLAUDE.md"])
        self.assertIn("recover", self.cli("doctor", self.project, expected=1)["error"])
        (self.project / "CLAUDE.md").write_text("New owner work after interruption\n")
        changed = self.files()
        self.assertIn("Recovery conflict", self.cli("recover", self.project, expected=1)["error"])
        self.assertEqual(self.files(), changed, "Refused recovery must not mix in restoration of other files")
        (self.project / "CLAUDE.md").write_bytes(after["CLAUDE.md"][0])
        self.assertEqual(self.cli("recover", self.project)["status"], "rolled_back")
        self.assertEqual(self.files(), self.before)

    def write_check_fixture(self, name, body):
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        self.git("add", name)
        return path

    def marker_check(self, name, marker):
        return self.write_check_fixture(name, f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")

    def test_first_time_contributor_checkout_identity(self):
        renamed = self.root / "renamed-fork"
        self.project.rename(renamed)
        self.project = renamed
        for name in ("AGENTS.md", "CONTRIBUTING.md", "pyproject.toml", "setup/install.py",
                     "src/flightcheck_cli/cli.py", "workflow/skills/flightcheck/SKILL.md"):
            self.write_check_fixture(name, (PRODUCT / name).read_text())
        self.git("remote", "add", "origin", "https://example.invalid/other-org/renamed-fork.git")
        before = self.files()
        code, output = self.first_time_run(["", "", "", "", ""])
        self.assertEqual(code, 1, output)
        self.assertIn("FlightCheck contributor checkout", output)
        self.assertIn("AGENTS.md and CONTRIBUTING.md", output)
        self.assertNotIn("Client (codex", output)
        self.assertNotIn("Project Python", output)
        self.assertEqual(self.files(), before)
        self.assertFalse((self.root / "private-state").exists())

        self.setUp()
        namesake = self.root / "FlightCheck"
        self.project.rename(namesake)
        self.project = namesake
        code, output = self.first_time_run(["codex", "", "trunk", "", ""])
        self.assertEqual(code, 1, output)
        self.assertIn("Client (codex", output)
        self.assertNotIn("contributor checkout", output)

        for conflict in (".agents/skills/flightcheck/SKILL.md", ".flightcheck/distribution.json"):
            with self.subTest(conflict=conflict):
                self.setUp()
                self.write_check_fixture(conflict, '{"owner": "keep these bytes"}\n')
                before = self.files()
                code, output = self.first_time_run(["", "trunk", "", "git diff --check", "", "yes"], "--agent", "codex")
                self.assertEqual(code, 1, output)
                self.assertIn("unmanaged", output)
                self.assertIn(conflict, output)
                self.assertNotIn("Apply this complete installation?", output)
                self.assertEqual(self.files(), before)

    def test_first_time_check_discovery_precedence(self):
        inferred, documented, declared = [self.root / label for label in ("inferred", "documented", "declared")]
        self.marker_check("scripts/check_declared.py", declared)
        self.marker_check("scripts/check_documented.py", documented)
        self.marker_check("scripts/check_untracked.py", self.root / "untracked")
        self.git("rm", "--cached", "-f", "scripts/check_untracked.py")
        (self.project / "scripts/check_link.py").symlink_to("check_declared.py")
        self.git("add", "scripts/check_link.py")
        test_marker = "from pathlib import Path\n" + f"Path({str(inferred)!r}).touch()\n"
        unittest_case = ("import unittest\n" + test_marker
                         + "class Smoke(unittest.TestCase):\n    def test_smoke(self): pass\n")
        self.write_check_fixture("tests/test_smoke.py", unittest_case)
        for index in range(120):
            path = self.project / "web" / f"module_{index}.js"
            path.parent.mkdir(exist_ok=True)
            path.write_text("export const ready = true;\n")
        self.git("add", "web")
        docs = "CONTRIBUTING.md"
        self.write_check_fixture(docs,
                                 "You could mention python scripts/check_declared.py in prose.\n\n"
                                 "```sh\ncd other\npython scripts/check_declared.py\n```\n\n"
                                 "```sh\npython scripts/check_declared.py && git push\n```\n\n"
                                 "```sh\npython scripts/check_untracked.py\n```\n\n"
                                 "```sh\npython scripts/check_link.py\n```\n\n"
                                 "```sh\npython3 scripts/check_documented.py\n```\n")
        declaration = ".flightcheck-check.json"
        self.write_check_fixture(declaration, json.dumps(
            {"command": ["python", "scripts/check_declared.py"], "phase": "cheap"}))
        cases = [
            (None, [BASE_PYTHON, "scripts/check_declared.py"], "tracked " + declaration, "cheap"),
            (declaration, [BASE_PYTHON, "scripts/check_documented.py"], "tracked " + docs, "authoritative"),
            (docs, [BASE_PYTHON, "-B", "-m", "unittest", "discover", "-s", "tests"],
             "tracked unittest TestCase files in tests/", "authoritative"),
        ]
        for remove, command, evidence, phase in cases:
            with self.subTest(source=evidence):
                if remove:
                    self.git("rm", "-f", remove)
                self.assert_check_preview(command, evidence, phase)
        self.write_check_fixture(docs, "```sh\npython3 -m unittest discover -s tests\n```\n")
        fallback_doc = "DEVELOPMENT.md"
        self.write_check_fixture(fallback_doc, "```sh\npython3 scripts/check_documented.py\n```\n")
        self.write_check_fixture("tests/test_smoke.py", test_marker + "def test_smoke(): pass\n")
        self.assert_check_preview([BASE_PYTHON, "scripts/check_documented.py"],
                                  "tracked " + fallback_doc, "authoritative")
        self.assertFalse(inferred.exists())

        self.write_check_fixture("tests/test_smoke.py", unittest_case)
        documented_unittest = [BASE_PYTHON, "-m", "unittest", "discover", "-s", "tests"]
        self.assert_check_preview(documented_unittest, "tracked " + docs, "authoritative")
        self.assertFalse(inferred.exists())

        for index in range(33):
            (self.project / "tests" / f"test_extra_{index}.py").write_text("# Mixed test layout\n")
        self.git("add", "tests")
        self.assert_check_preview(documented_unittest, "tracked " + docs, "authoritative")

        initializer_marker = self.root / "initializer-executed"
        self.write_check_fixture(docs, "```sh\npython3 -m unittest\n```\n")
        self.write_check_fixture("tests/__init__.py",
                                 "import unittest\nfrom pathlib import Path\n"
                                 f"Path({str(initializer_marker)!r}).touch()\n"
                                 "def load_tests(loader, tests, pattern):\n    return unittest.TestSuite()\n")
        self.assert_check_preview([BASE_PYTHON, "scripts/check_documented.py"],
                                  "tracked " + fallback_doc, "authoritative")
        self.assertFalse(initializer_marker.exists())
        self.assertFalse(inferred.exists())

        self.write_check_fixture("tests/__init__.py", "")
        self.assert_check_preview([BASE_PYTHON, "-m", "unittest"], "tracked " + docs, "authoritative")
        self.assertFalse(initializer_marker.exists())
        self.assertFalse(inferred.exists())

        self.git("rm", "-f", docs)
        self.assert_check_preview([BASE_PYTHON, "scripts/check_documented.py"],
                                  "tracked " + fallback_doc, "authoritative")
        self.write_check_fixture(docs, "```sh\npython3 -m pytest tests/test_smoke.py\n```\n")
        self.write_check_fixture("tests/test_smoke.py", test_marker + "def helper(): pass\n")
        self.assert_check_preview([sys.executable, "scripts/check_documented.py"],
                                  "tracked " + fallback_doc, "authoritative", python=sys.executable)
        self.write_check_fixture("tests/test_smoke.py", test_marker + "def test_smoke(): pass\n")
        self.write_check_fixture("pytest.ini", "[pytest]\npython_functions = spec_*\n")
        self.assert_check_preview([sys.executable, "scripts/check_documented.py"],
                                  "tracked " + fallback_doc, "authoritative", python=sys.executable)
        self.assertFalse(inferred.exists())
        self.assertFalse(documented.exists())

        self.write_check_fixture("pytest.ini", "[pytest]\ntestpaths = tests\n")
        self.assert_check_preview([sys.executable, "-m", "pytest", "tests/test_smoke.py"],
                                  "tracked " + docs, "authoritative", python=sys.executable)
        conftest_marker = self.root / "conftest-executed"
        conftest = self.project / "tests/conftest.py"
        conftest.write_text("from pathlib import Path\n"
                            f"Path({str(conftest_marker)!r}).touch()\n"
                            "def pytest_collection_modifyitems(items):\n    items.clear()\n")
        self.assert_check_preview([sys.executable, "scripts/check_documented.py"],
                                  "tracked " + fallback_doc, "authoritative", python=sys.executable)
        conftest.unlink()
        self.environ["PYTEST_ADDOPTS"] = "-k nonexistent_test"
        self.assert_check_preview([sys.executable, "scripts/check_documented.py"],
                                  "tracked " + fallback_doc, "authoritative", python=sys.executable)
        self.assertFalse(conftest_marker.exists())
        for marker in (inferred, documented, declared, self.root / "untracked"):
            self.assertFalse(marker.exists())

        for layout in ("nested hook", "small", "large"):
            with self.subTest(layout=layout):
                self.setUp()
                self.write_check_fixture("pytest.ini", "[pytest]\ntestpaths = tests\n")
                markers = [self.root / name for name in ("smoke-executed", "nested-executed", "hook-executed")]
                for name, marker in zip(("tests/test_smoke.py", "tests/nested/test_nested.py"), markers):
                    self.write_check_fixture(name, "from pathlib import Path\n"
                                             f"Path({str(marker)!r}).touch()\n"
                                             "def test_smoke(): pass\n")
                if layout == "large":
                    web = self.project / "web"
                    web.mkdir()
                    for index in range(4097):
                        (web / f"source_{index}.js").write_text("export const value = 1;\n")
                if layout == "nested hook":
                    self.write_check_fixture("tests/nested/conftest.py", "from pathlib import Path\n"
                                             f"Path({str(markers[2])!r}).touch()\n"
                                             "def pytest_collection_modifyitems(items):\n    items.clear()\n")
                    code, output = self.first_time_run([sys.executable, "trunk", "", "", ""], "--agent", "codex")
                    self.assertEqual(code, 1, output)
                    self.assertIn("Existing non-mutating project check command", output)
                    self.assertNotIn("Detected project check", output)
                    self.assertNotIn("Saved plan:", output)
                else:
                    self.assert_check_preview([sys.executable, "-B", "-m", "pytest"],
                                              "tracked pytest.ini and tests/test_*.py",
                                              "authoritative", python=sys.executable)
                if layout == "large":
                    self.write_check_fixture(docs, "```sh\npython3 -m pytest\n```\n")
                    self.assert_check_preview([sys.executable, "-m", "pytest"],
                                              "tracked " + docs, "authoritative", python=sys.executable)
                    self.git("rm", "-f", docs)
                    self.write_check_fixture("pytest.ini", "[pytest]\n")
                    code, output = self.first_time_run([sys.executable, "trunk", "", "", ""], "--agent", "codex")
                    self.assertEqual(code, 1, output)
                    self.assertIn("Existing non-mutating project check command", output)
                    self.assertNotIn("Detected project check", output)
                    if sys.version_info >= (3, 11):
                        self.git("rm", "-f", "pytest.ini")
                        self.write_check_fixture("pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
                        self.assert_check_preview([sys.executable, "-B", "-m", "pytest"],
                                                  'tracked pyproject.toml declares pytest testpaths = ["tests"]',
                                                  "authoritative", python=sys.executable)
                for marker in markers:
                    self.assertFalse(marker.exists())

    def assert_check_preview(self, command, evidence, phase, *, python=BASE_PYTHON):
        code, output = self.first_time_run([python, "trunk", "", "yes", "no"], "--agent", "codex")
        self.assertEqual(code, 0, output)
        self.assertEqual(output.count("Detected project check"), 1, output)
        self.assertIn("Evidence: " + evidence, output)
        check, = self.terminal_plan(output)["configuration"]["checks"]
        self.assertEqual((check["command"], check["phase"]), (command, phase), output)
        self.assertFalse((self.project / ".flightcheck").exists())

    def test_first_time_check_selection_retains_runtime_and_phase(self):
        for choice in ("accept", "override", "pending"):
            with self.subTest(choice=choice):
                self.setUp()
                selected = self.root / "selected-python"
                selected.symlink_to(BASE_PYTHON)
                suggested_marker, override_marker = self.root / "suggested-marker", self.root / "override-marker"
                self.marker_check("scripts/check_suggested.py", suggested_marker)
                self.marker_check("scripts/check_override.py", override_marker)
                self.write_check_fixture(".flightcheck-check.json", json.dumps(
                    {"command": ["python3", "scripts/check_suggested.py"], "phase": "cheap"}))
                command = [str(selected), "scripts/check_suggested.py"]
                phase = "cheap"
                answers = ["yes", "no"]
                if choice == "override":
                    command = [str(selected), "scripts/check_override.py"]
                    answers = ["no", " ".join(command), "cheap", "no"]
                elif choice == "pending":
                    answers = ["no", ""]
                code, output = self.first_time_run([str(selected), "trunk", "", *answers], "--agent", "codex")
                self.assertIn("Use this project check?", output)
                if choice == "override":
                    self.assertIn(MANUAL_CHECK_PHASE, output)
                else:
                    self.assertNotIn(MANUAL_CHECK_PHASE, output)
                if choice == "pending":
                    self.assertEqual(code, 1, output)
                    self.assertIn("Setup is pending", output)
                    self.assertNotIn("Saved plan:", output)
                    self.assertNotIn("Apply this complete installation?", output)
                    self.assertFalse((self.root / "private-state").exists())
                else:
                    self.assertEqual(code, 0, output)
                    config = self.terminal_plan(output)["configuration"]
                    self.assertEqual(config["python"], str(selected))
                    self.assertEqual(config["checks"], [
                        {"name": "Project checks", "command": command, "phase": phase}])
                self.assertFalse((self.project / ".flightcheck").exists())
                self.assertFalse(suggested_marker.exists())
                self.assertFalse(override_marker.exists())

    def test_first_time_blank_check_retries_without_transaction(self):
        code, output = self.first_time_run(["", "trunk", "", "", "yes"], "--agent", "codex")
        self.assertEqual(code, 1, output)
        self.assertIn("rerun flightcheck init", output)
        self.assertNotIn("Detected project check", output)
        self.assertNotIn("Saved plan:", output)
        self.assertNotIn(MANUAL_CHECK_PHASE, output)
        self.assertNotIn("Apply this complete installation?", output)
        self.assertFalse((self.root / "private-state").exists())
        self.assertEqual(self.files(), self.before)

        self.marker_check("scripts/check_real.py", self.root / "executed")
        code, output = self.first_time_run(["", "trunk", "", "python3 scripts/check_real.py", "", "no"], "--agent", "codex")
        self.assertEqual(code, 0, output)
        self.assertIn("Apply this complete installation?", output)
        self.assertEqual(self.terminal_plan(output)["configuration"]["checks"][0]["command"],
                         ["python3", "scripts/check_real.py"])
        self.assertFalse((self.root / "executed").exists())
        self.assertFalse(list((self.root / "private-state").rglob("transaction.json")))

    def interruption_snapshot(self, state):
        private = {}
        for path in state.rglob("*"):
            mode = path.lstat().st_mode
            contents = path.readlink() if stat.S_ISLNK(mode) else None
            if stat.S_ISREG(mode):
                contents = path.read_bytes()
            private[str(path.relative_to(state))] = (mode, contents)
        return self.files(), private

    def interrupted_state(self):
        self.interrupt_installation()
        journal, = (self.root / "private-state").rglob("transaction.json")
        return journal.parent, journal

    def test_first_time_interactive_recovery(self):
        for fault in ("owner edit", "corrupt backup", "missing backup", "symlink backup", "fifo backup"):
            with self.subTest(fault=fault):
                self.setUp()
                state, journal = self.interrupted_state()
                row = next(row for row in reversed(json.loads(journal.read_text())["files"]) if row["backup"])
                backup = state / row["backup"]
                if fault == "owner edit":
                    affected = "CLAUDE.md"
                    (self.project / affected).write_text("Owner edit made after the interruption\n")
                else:
                    affected = backup.name
                    if fault == "corrupt backup":
                        backup.write_bytes(b"unexpected backup bytes")
                    else:
                        backup.unlink()
                        if fault == "symlink backup":
                            backup.symlink_to(self.project / row["path"])
                        elif fault == "fifo backup":
                            os.mkfifo(backup)
                snapshot = self.interruption_snapshot(state)
                code, output = self.first_time_run(["both", "", "trunk", "", "", "no"])
                self.assertEqual(code, 1, output)
                self.assertIn(affected, output)
                self.assertIn("Recovery journal and backups retained", output)
                self.assertIn(str(state), output)
                self.assertNotIn("Project Python", output)
                self.assertEqual(self.interruption_snapshot(state), snapshot)
                error = self.cli("recover", self.project, expected=1)["error"]
                self.assertIn(error, output)
                self.assertEqual(self.interruption_snapshot(state), snapshot)

        self.setUp()
        state, journal = self.interrupted_state()
        interrupted = self.interruption_snapshot(state)
        self.assertNotEqual(self.files(), self.before)
        with (state / "lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.first_time_terminal("--agent", "both", lock_probe=True) as (send, wait_for, finish):
                wait_for("waiting on installer lock")
                self.assertEqual(self.interruption_snapshot(state), interrupted)
                fcntl.flock(lock, fcntl.LOCK_UN)
                wait_for("Rolled back interrupted first-time setup")
                wait_for("Project Python (existing environment)")
                send("", "trunk", "", "git diff --check", "")
                wait_for("Apply this complete installation? [y/N]: ")
                self.assertEqual(self.files(), self.before)
                self.assertEqual(json.loads(journal.read_text())["status"], "rolled_back")
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(lock, fcntl.LOCK_UN)
                send("yes")
                code, output = finish()
        self.assertEqual(code, 0, output)
        self.assertIn("Setup verified", output)
        self.assertEqual(json.loads(journal.read_text())["status"], "committed")

    def test_first_time_interruption_read_only_commands(self):
        for command in ("doctor", "plan", "recover"):
            with self.subTest(command=command):
                self.setUp()
                state, journal = self.interrupted_state()
                interrupted = self.interruption_snapshot(state)
                saved = self.plan_path.read_bytes()
                if command == "doctor":
                    result = self.cli("doctor", self.project, expected=1)
                    self.assertIn("flightcheck recover", result["error"])
                elif command == "plan":
                    code, output = self.first_time_run(["yes"], "--agent", "both", "--config", self.config,
                                                       "--plan", self.plan_path)
                    self.assertEqual(code, 1, output)
                    self.assertIn("flightcheck recover", output)
                    self.assertNotIn("Apply this complete installation?", output)
                else:
                    self.assertEqual(self.cli("recover", self.project)["status"], "rolled_back")
                    self.assertEqual(self.files(), self.before)
                    self.assertEqual(json.loads(journal.read_text())["status"], "rolled_back")
                    continue
                self.assertEqual(self.interruption_snapshot(state), interrupted)
                self.assertEqual(self.plan_path.read_bytes(), saved)

        self.setUp()
        code, output = self.first_time_run(["yes"], "--agent", "both", "--config", self.config,
                                           "--plan", self.plan_path)
        self.assertEqual(code, 0, output)
        self.assertNotIn("Apply this complete installation?", output)
        self.assertEqual(self.files(), self.before)
        self.assertFalse((self.root / "private-state").exists())
        self.assertEqual(self.terminal_plan(output)["configuration"]["checks"], self.values["checks"])
        guide = (PRODUCT / "setup/README.md").read_text().split("### Failure, recovery and version limits", 1)[1]
        self.assertIn("leave an interrupted installation untouched", guide)
        self.assertIn("flightcheck recover /path/to/project", guide)

    def assert_installed_origin(self, tool):
        self.assertFalse(self.build_source.exists(), "The producing checkout must already be gone")
        code = """import hashlib,json,sys
from pathlib import Path
from importlib import metadata,resources
import flightcheck_cli
root=Path(TOOL).resolve()
module=Path(flightcheck_cli.__file__).resolve()
assert root in module.parents,(root,module)
entry=next(e for e in metadata.distribution('flightcheck').entry_points if e.group=='console_scripts' and e.name=='flightcheck')
assert entry.value=='flightcheck_cli.cli:main'
assert entry.load().__module__=='flightcheck_cli.cli'
for value in sys.path:
 p=Path(value or '.').resolve()
 for forbidden in FORBIDDEN:
  f=Path(forbidden).resolve()
  assert p!=f and f not in p.parents,(p,f)
package=resources.files('flightcheck_cli')
manifest=json.loads(package.joinpath('manifest.json').read_bytes())
for name,digest in manifest['cli_files'].items():
 assert hashlib.sha256(package.joinpath(name).read_bytes()).hexdigest()==digest,name
assert hashlib.sha256(package.joinpath('source.tar').read_bytes()).hexdigest()==manifest['source_archive_sha256']
assert hashlib.sha256(package.joinpath('source-commit.txt').read_bytes()).hexdigest()==manifest['source_commit_sha256']
print(json.dumps({'module':str(module),'entrypoint':entry.value,'sys_path':sys.path,'cli_files':sorted(manifest['cli_files'])}))
""".replace('TOOL',repr(str(tool))).replace('FORBIDDEN',repr([str(PRODUCT),str(self.build_source)]))
        env = dict(self.environ)
        env.pop('PYTHONPATH',None)
        result = subprocess.run([str(tool/'bin/python'),'-I','-B','-c',code], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn(str(tool),json.loads(result.stdout)['module'])
        entry = tool/'bin/flightcheck'
        self.assertTrue(entry.is_file())
        self.assertIn(str(tool),entry.read_text().splitlines()[0])
        help_result = subprocess.run([str(entry),'--help'],cwd=self.root,env=env,capture_output=True,text=True)
        self.assertEqual(help_result.returncode,0,help_result.stdout+help_result.stderr)
        # Deliberately break isolation so this assertion sees a REAL source import.
        source_path = PRODUCT/'src' if (PRODUCT/'src/flightcheck_cli').is_dir() else PRODUCT
        leaked = subprocess.run([str(tool/'bin/python'),'-B','-c',code],cwd=self.root,
                                env={**env,'PYTHONPATH':str(source_path)},capture_output=True,text=True)
        self.assertNotEqual(leaked.returncode,0,"The origin assertion must reject an actual checkout import")
        self.assertIn('AssertionError',leaked.stderr)

    def test_wheel_sdist_offline_and_tool_removal(self):
        self.assert_installed_origin(self.tool)
        with zipfile.ZipFile(self.wheel) as archive:
            metadata = archive.read(next(n for n in archive.namelist() if n.endswith("/METADATA"))).decode()
            self.assertIn("License-Expression: LicenseRef-PolyForm-Perimeter-1.0.0", metadata)
            self.assertNotIn("Requires-Dist:", metadata)
            license_text = archive.read(next(n for n in archive.namelist() if n.endswith("/licenses/LICENSE")))
            self.assertEqual(license_text, (PRODUCT / "LICENSE").read_bytes())
            self.assertIn("Required Notice: Copyright © 2026 Spring Labs, Inc.".encode(), license_text)
        unpacked = self.root / "sdist"
        unpacked.mkdir()
        with tarfile.open(self.sdist) as archive:
            # The artifact is built locally above; never extract untrusted input.
            archive.extractall(unpacked, filter="data")
        source = next(unpacked.iterdir())
        self.assertFalse((source / ".git").exists())
        self.assertEqual((source / "LICENSE").read_bytes(), license_text)
        rebuilt = self.root / "offline-wheel"
        r = subprocess.run([sys.executable, "-B", "-m", "build", "--wheel", "--no-isolation", "--outdir", str(rebuilt), str(source)],
                           cwd=self.root, env={**self.environ, "PIP_NO_INDEX": "1"}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tool = self.root / "offline-tool"
        rebuilt_wheel = next(rebuilt.glob("*.whl"))
        with zipfile.ZipFile(self.wheel) as direct, zipfile.ZipFile(rebuilt_wheel) as roundtrip:
            members = {n for n in direct.namelist() if n.startswith('flightcheck_cli/')}
            self.assertEqual(members,{n for n in roundtrip.namelist() if n.startswith('flightcheck_cli/')})
            for name in members:
                self.assertEqual(direct.read(name),roundtrip.read(name),name)
        bad = self.root/'sdist-without-config'
        shutil.copytree(source,bad)
        (bad/'pyproject.toml').unlink()
        denied = subprocess.run([sys.executable,'-B','-m','build','--wheel','--no-isolation','--outdir',str(self.root/'bad-wheel'),str(bad)],
                                cwd=self.root,env=self.environ,capture_output=True,text=True)
        self.assertNotEqual(denied.returncode,0,'Missing generated sdist configuration must not build silently')
        shutil.rmtree(source)
        self.install_tool(tool, rebuilt_wheel)
        self.assert_installed_origin(tool)
        self.assert_inert_tool(tool)
        self.assertEqual(self.files(), self.before, "Installing/importing the package cannot configure a project")
        self.plan(tool=tool)
        self.apply(tool=tool)
        installed = self.files()
        shutil.rmtree(tool)
        result = subprocess.run([BASE_PYTHON, "-B", str(self.project / ".flightcheck/install.py"), "verify", "--target", str(self.project)],
                                cwd=self.root, env=self.environ, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "ready_for_client_probe")
        self.assertEqual(self.files(), installed)
        self.assertEqual(json.loads((self.project / ".flightcheck/project.json").read_text())["python"], BASE_PYTHON)

    def variant_tool(self):
        tool = self.root / "variant-tool"
        artifacts = self.root / "variant-artifacts"
        code = """from pathlib import Path
import subprocess,sys
from flightcheck_cli.source import installer
with installer() as (_,root,*rest):
    path=root/'workflow/docs/project-resources.md'
    path.write_bytes(path.read_bytes()+b'\\nChanged source resource for stale-plan control.\\n')
    pyproject=root/'pyproject.toml'
    import re
    content = pyproject.read_text()
    version = re.search(r'(?m)^version = "([^"]+)"$', content).group(1)
    changed, count = re.subn(r'(?m)^version = "[^"]+"$', 'version = "' + version + '.post1"', content)
    assert count == 1 and changed != content
    pyproject.write_text(changed)
    for args in (['add','.'],['-c','user.name=Variant fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','commit','-qm','Different packaged source fixture']):
        subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
    subprocess.run([BUILD_PYTHON,'-B','-m','build','--wheel','--no-isolation','--outdir',ARTIFACTS,str(root)],check=True,capture_output=True)
""".replace("BUILD_PYTHON", repr(sys.executable)).replace("ARTIFACTS", repr(str(artifacts)))
        r = subprocess.run([str(self.tool / "bin/python"), "-B", "-c", code], cwd=self.root, env=self.environ, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.install_tool(tool, next(artifacts.glob("*.whl")))
        versions = [subprocess.run([str(path / "bin/flightcheck"), "--version"], env=self.environ,
                                  capture_output=True, text=True, check=True).stdout.strip()
                    for path in (self.tool, tool)]
        self.assertNotEqual(versions[0], versions[1], "The refusal fixture needs a genuinely different version")
        return tool

    def test_provenance_corruption_and_existing_version_refusal(self):
        self.plan()
        self.apply()
        installed = self.files()
        other = self.variant_tool()
        self.cli("init", self.project, "--agent", "both", "--config", self.config, tool=other, expected=1)
        self.assertEqual(self.files(), installed)
        self.assertEqual(self.cli("doctor", self.project, tool=other)["status"], "ready_for_client_probe")
        corrupt = self.root / "corrupt-tool"
        self.install_tool(corrupt, self.wheel)
        package = next((corrupt / "lib").glob("python*/site-packages/flightcheck_cli"))
        (package / "source.tar").write_bytes(b"corrupted")
        result = self.cli("inspect", self.project, tool=corrupt, expected=1)
        self.assertIn("hash mismatch", result["error"])
        self.assertEqual(self.files(), installed)
        # A project interpreter from the disposable CLI environment is forbidden.
        fresh = self.root / "fresh"
        fresh.mkdir()
        subprocess.run(["git", "-C", str(fresh), "init", "-q", "-b", "trunk"], env=self.environ, check=True)
        self.values["python"] = str(self.tool / "bin/python")
        self.save_config()
        error = self.cli("init", fresh, "--agent", "claude", "--config", self.config, expected=1)
        self.assertIn("tool environment", error["error"])
        self.assertFalse((fresh / ".flightcheck").exists())
        wrapper = self.root / "aliased-tool-python"
        wrapper.write_text("#!/bin/sh\nexec " + str(self.tool / "bin/python") + " \"$@\"\n")
        wrapper.chmod(0o700)
        self.values["python"] = str(wrapper)
        self.save_config()
        alias_error = self.cli("init", fresh, "--agent", "claude", "--config", self.config, expected=1)
        self.assertIn("tool environment", alias_error["error"])
        self.assertFalse((fresh / ".flightcheck").exists())

    def runtime_environment(self, label):
        environment = self.root / (label + "-venv")
        subprocess.run([BASE_PYTHON, "-B", "-m", "venv", "--without-pip", str(environment)],
                       env=self.environ, check=True, capture_output=True)
        return environment / "bin/python"

    def runtime_wrapper(self, label, python, launcher=None):
        if launcher is None:
            launcher = self.root / (label + "-bin") / "python"
            launcher.parent.mkdir()
            (launcher.parent / "python3").symlink_to(launcher)
        marker = self.root / (label + "-invocations")
        launcher.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + shlex.quote(str(marker))
                            + "\nexec " + shlex.quote(str(python)) + " \"$@\"\n")
        launcher.chmod(0o700)
        return launcher, marker

    def select_runtime_fixture(self):
        self.environ.pop("FLIGHTCHECK_STATE_DIR", None)
        self.environ["XDG_STATE_HOME"] = str(self.root / "xdg-state")
        selected, selected_marker = self.runtime_wrapper("selected", self.runtime_environment("selected"))
        alternative, alternative_marker = self.runtime_wrapper("alternative", self.runtime_environment("alternative"))
        self.environ["PATH"] = str(alternative.parent) + os.pathsep + self.environ["PATH"]
        self.values["python"] = str(selected)
        self.save_config()
        self.plan(); self.apply()
        self.assertTrue(selected_marker.is_file())
        self.assertFalse(alternative_marker.exists())
        selected_marker.unlink()
        return selected, selected_marker, alternative, alternative_marker

    def runtime_revision(self):
        return self.cli("inspect", self.project)["configuration"]["revision"]

    def runtime_preview(self, candidate, revision, *, expected=0):
        return self.cli("config", "runtime-preview", self.project,
                        "--python", candidate, "--execute-approved-runtime", "--expected-revision", revision,
                        "--reference", "Confirmed fixture replacement", "--plan", self.root / "runtime-plan.json",
                        expected=expected)

    def runtime_apply(self, *, authorize=True, expected=0):
        options = ["--execute-approved-runtime"] if authorize else []
        return self.cli("config", "apply", self.project, "--apply", self.root / "runtime-plan.json", *options,
                        expected=expected)

    def ordinary_config_preview(self, revision, *, expected=0):
        changes = self.root / "ordinary-changes.json"
        changes.write_text(json.dumps({"review_client": "Newer configuration revision"}))
        return self.cli("config", "preview", self.project, "--changes", changes, "--expected-revision", revision,
                        "--reference", "Fixture owner changes", "--plan", self.root / "ordinary-plan.json",
                        expected=expected)

    def test_configured_runtime_drift_refused_in_structural_preview(self):
        selected, old_marker, alternative, alternative_marker = self.select_runtime_fixture()
        revision = self.runtime_revision()
        _, drift_marker = self.runtime_wrapper("drift", alternative, launcher=selected)
        before = self.files()
        result = self.ordinary_config_preview(revision, expected=1)
        self.assertIn("Pinned runtime bytes changed", result["error"])
        self.assertFalse(any(marker.exists() for marker in (old_marker, drift_marker, alternative_marker)))
        self.assertEqual(before, self.files())

    def assert_runtime_reconciliation(self, missing):
        selected, old_marker, alternative, alternative_marker = self.select_runtime_fixture()
        revision = self.runtime_revision()
        if missing:
            selected.unlink()
            before = self.files()
            diagnostic = self.cli("config", "read", self.project)
            self.assertEqual(diagnostic["runtime"]["status"], "unavailable")
            self.assertIn("saved pin preserved", diagnostic["runtime"]["reason"])
            drift_marker = old_marker
        else:
            _, drift_marker = self.runtime_wrapper("drift", alternative, launcher=selected)
            before = self.files()
            diagnostic = self.ordinary_config_preview(revision, expected=1)
            self.assertIn("explicit reconciliation required", diagnostic["error"])
        self.assertEqual(self.files(), before, "Runtime diagnosis must preserve the committed project files")
        self.assertFalse(drift_marker.exists())
        self.assertFalse(alternative_marker.exists())
        preview = self.runtime_preview(alternative, revision)
        if not missing:
            self.assertIn("runtime-preview", diagnostic["error"])
        self.assertEqual(preview["expected_revision"], revision)
        self.assertEqual(preview["configuration"]["python"], str(alternative))
        self.assertEqual(preview["runtime_reconciliation"]["identity"]["requested"], str(alternative))
        self.assertEqual(self.files(), before)
        self.assertFalse(drift_marker.exists())
        self.assertTrue(alternative_marker.exists())
        applied = self.runtime_apply()
        self.assertEqual(applied["status"], "configuration_updated")
        self.assertEqual(applied["values"]["python"], str(alternative))
        installed = self.files()
        changed = {name for name in set(before) | set(installed) if before.get(name) != installed.get(name)}
        expected = {row["path"] for row in preview["operations"] if row["action"] != "unchanged"}
        self.assertEqual(changed, expected)
        pin = json.loads((self.project / ".flightcheck/distribution.json").read_text())
        self.assertEqual(pin["runtime"], preview["runtime_reconciliation"]["identity"])
        alternative_marker.unlink()
        self.assertEqual(self.cli("doctor", self.project)["status"], "ready_for_client_probe")
        self.assertTrue(alternative_marker.exists())
        self.assertFalse(drift_marker.exists())
        self.assertEqual(self.files(), installed)

    def test_explicit_runtime_reconciliation_after_missing(self):
        self.assert_runtime_reconciliation(missing=True)

    def test_explicit_runtime_reconciliation_after_drift(self):
        self.assert_runtime_reconciliation(missing=False)

    def test_runtime_reconciliation_rejections_preserve_project(self):
        for scenario in ("stale", "unauthorized", "corrupt"):
            with self.subTest(scenario=scenario):
                if scenario != "stale":
                    self.setUp()  # An independent disposable project and private transaction directory.
                selected, old_marker, alternative, alternative_marker = self.select_runtime_fixture()
                revision = self.runtime_revision()
                if scenario == "corrupt":
                    config = self.project / ".flightcheck/project.json"
                    config.write_text(config.read_text() + "corrupt state\n")
                    before = self.files()
                    rejected = self.runtime_preview(alternative, revision, expected=1)
                    self.assertIn("Modified installed component", rejected["error"])
                else:
                    self.runtime_preview(alternative, revision)
                    alternative_marker.unlink()
                    if scenario == "stale":
                        self.ordinary_config_preview(revision)
                        self.cli("config", "apply", self.project, "--apply", self.root / "ordinary-plan.json")
                        self.assertNotEqual(self.runtime_revision(), revision)
                    before = self.files()
                    rejected = self.runtime_apply(authorize=scenario == "stale", expected=1)
                    self.assertIn("Stale configuration revision" if scenario == "stale" else "execute-approved-runtime",
                                  rejected["error"])
                self.assertEqual(self.files(), before)
                self.assertFalse(alternative_marker.exists(), "Rejected operation must not probe the proposed interpreter")
                self.assertFalse(old_marker.exists())

    def test_global_tool_lifecycle_preserves_adopter_runtime(self):
        # #124 accepted the frozen 0.2.2-1 Arch x86_64 package lifecycle. Repeat
        # the affected isolation observations locally using actual wheel installations.
        adopter = self.runtime_environment("adopter")
        library = Path(subprocess.check_output([str(adopter), "-B", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                                              env=self.environ, text=True).strip())
        dependency = library / "fixture_adopter_dependency.py"
        dependency.write_text("VALUE = 'adopter-only dependency'\n")
        self.values["python"] = str(adopter); self.save_config()
        tool = self.root / "lifecycle-tool"; self.install_tool(tool, self.wheel)
        self.plan(tool=tool); self.apply(tool=tool)
        before = self.files()
        probe = ("import hashlib,json,sys,fixture_adopter_dependency as dep; from pathlib import Path; "
                 "resolved=Path(sys.executable).resolve(); print(json.dumps({'path':sys.executable,"
                 "'resolved':str(resolved),'sha256':hashlib.sha256(resolved.read_bytes()).hexdigest(),"
                 "'prefix':sys.prefix,'dependency':dep.__file__,'value':dep.VALUE}))")
        def observation():
            return json.loads(subprocess.check_output([str(adopter), "-B", "-c", probe], env=self.environ, text=True))
        original = observation()
        self.assertEqual(Path(original["dependency"]), dependency)
        self.assertEqual(original["value"], "adopter-only dependency")
        old_version = subprocess.check_output([str(tool / "bin/flightcheck"), "--version"], env=self.environ, text=True)
        self.variant_tool()
        replacement = next((self.root / "variant-artifacts").glob("*.whl"))
        subprocess.run([str(tool / "bin/python"), "-B", "-m", "pip", "install", "--no-index", "--no-deps", str(replacement)],
                       env=self.environ, check=True, capture_output=True)
        new_version = subprocess.check_output([str(tool / "bin/flightcheck"), "--version"], env=self.environ, text=True)
        self.assertNotEqual(old_version, new_version)
        self.assertEqual(self.cli("doctor", self.project, tool=tool)["status"], "ready_for_client_probe")
        self.assertEqual(observation(), original)
        self.assertEqual(self.files(), before)
        subprocess.run([str(tool / "bin/python"), "-B", "-m", "pip", "uninstall", "-y", "flightcheck"],
                       env=self.environ, check=True, capture_output=True)
        self.assertFalse((tool / "bin/flightcheck").exists())
        verified = subprocess.run([str(adopter), "-B", str(self.project / ".flightcheck/install.py"), "verify", "--target", str(self.project)],
                                  env=self.environ, text=True, capture_output=True, timeout=60)
        self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
        self.assertEqual(json.loads(verified.stdout)["status"], "ready_for_client_probe")
        self.assertEqual(observation(), original)
        self.assertEqual(self.files(), before)

    def test_documented_terminal_entrypoint(self):
        readme = (PRODUCT / "README.md").read_text()
        quickstart = readme.split("## Get started", 1)[1].split("**Available skills**", 1)[0]
        self.assertNotIn("Install FlightCheck from https://github.com", readme)
        self.assertIn("   flightcheck init .\n", quickstart)
        self.assertIn("Setup verified", quickstart)
        self.assertNotIn("[PyPI distribution]", readme)
        self.assertLess(readme.index("## Get started"), readme.index("## Guides"))
        self.assertTrue(readme.rstrip().endswith("[bug reports and feature requests are welcome](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md)."))
        guide = (PRODUCT / "setup/README.md").read_text()
        reviewed_install = guide.split("### Install the CLI from a reviewed checkout", 1)[1].split("\n## ", 1)[0]
        self.assertIn("pip install /path/to/FlightCheck", reviewed_install)
        troubleshooting = guide.split("## Troubleshooting", 1)[1].split("\n## ", 1)[0]
        self.assertIn("flightcheck doctor .", troubleshooting)
        self.assertIn("ready_for_client_probe", guide)
        self.assertIn("flightcheck recover", guide)
        self.assertIn("--apply", guide)
        self.assertIn("#14", guide)
        result = subprocess.run([str(self.tool / "bin/flightcheck"), "--help"], env=self.environ, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        for command in ("init", "doctor", "recover"):
            self.assertIn(command, result.stdout)


if __name__ == "__main__":
    unittest.main()
