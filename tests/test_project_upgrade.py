"""Qualify explicit upgrade using the published wheel and a pinned candidate."""

import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile


RELEASE_WHEEL = os.environ.get("ISSUE193_RELEASE_WHEEL")
CANDIDATE_WHEEL = os.environ.get("ISSUE193_CANDIDATE_WHEEL")
RELEASE_SHA256 = "4ed198aee9722e2b05395245d0b305fa05f3e8a9821821dea12b398327e3ff95"
PROJECT_PYTHON = str(Path(getattr(sys, "_base_executable", sys.executable)).resolve())
PIN = ".flightcheck/distribution.json"
CONFIG = ".flightcheck/project.json"
INSTRUCTIONS = "AGENTS.md"
OWNER_SUFFIX = b"\nRetain the owner policy revision ALPHA.\n"

# Instrument the normal CLI's installer object only in this test subprocess.
# A pipe result alone does not prove interruption after durable publication.
PAUSE_AFTER_WRITE = """
import json
import os
from pathlib import Path
import sys
import time

from flightcheck_cli import cli, transaction

original_apply = transaction.apply

def pause_after_write(module, *args, **kwargs):
    original_write = module.write_file
    original_remove = module.remove_file

    def report_publication(name, after):
        marker = Path(sys.argv[1])
        pending = marker.with_suffix(".pending")
        pending.write_text(json.dumps({"path": name, "bytes": len(after) if after is not None else None}))
        os.replace(pending, marker)
        while True:
            time.sleep(0.1)

    def write_and_pause(root, name, before, after, *args, **kwargs):
        result = original_write(root, name, before, after, *args, **kwargs)
        if before != after:
            report_publication(name, after)
        return result

    def remove_and_pause(root, name, before):
        original_remove(root, name, before)
        report_publication(name, None)

    module.write_file = write_and_pause
    module.remove_file = remove_and_pause
    return original_apply(module, *args, **kwargs)

transaction.apply = pause_after_write
raise SystemExit(cli.main(sys.argv[2:]))
"""

PROVIDER_METADATA = """
import json
import sys

args = sys.argv[1:]
if args[1] == "graphql":
    assert "owner=fixture" in args and "name=repo" in args, args
    query = next(arg for arg in args if arg.startswith("query="))
    assert query.startswith("query=query FlightCheckBranchProtection("), query
    value = {"data": {"repository": {"nameWithOwner": "fixture/repo", "branchProtectionRules": {
        "nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}
else:
    assert args[0] == "api" and args[args.index("--method") + 1] == "GET", args
    value = {
        "repos/fixture/repo": {"full_name": "fixture/repo", "default_branch": "main"},
        "repos/fixture/repo/branches?per_page=100&page=1": [{"name": "main", "protected": True}],
        "repos/fixture/repo/rulesets?includes_parents=true&per_page=100&page=1": [],
    }[args[1]]
print(json.dumps(value))
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wheel_identity(path):
    with zipfile.ZipFile(path) as wheel:
        manifest = json.loads(wheel.read("flightcheck_cli/manifest.json"))
    return {
        "version": manifest["version"],
        "source_revision": manifest["source_revision"],
        "bundle": sha((json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()),
    }


def snapshot(root, omit_git=False):
    return {str(path.relative_to(root)): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
            for path in root.rglob("*") if path.is_file()
            and (not omit_git or ".git" not in path.relative_to(root).parts)}


@unittest.skipUnless(RELEASE_WHEEL and CANDIDATE_WHEEL,
                     "Dedicated release upgrade gate supplies verified 0.2.0 and candidate wheels")
class ProjectUpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools = tempfile.TemporaryDirectory(prefix="flightcheck-upgrade-tools-")
        cls.addClassCleanup(tools.cleanup)
        cls.tools = Path(tools.name).resolve()
        cls.release_wheel = Path(RELEASE_WHEEL).resolve(strict=True)
        cls.candidate_wheel = Path(CANDIDATE_WHEEL).resolve(strict=True)
        if sha(cls.release_wheel.read_bytes()) != RELEASE_SHA256:
            raise AssertionError("The fixture must use the exact public FlightCheck 0.2.0 wheel")
        cls.env = {name: value for name, value in os.environ.items()
                   if not name.startswith(("FLIGHTCHECK_", "GIT_", "PIP_"))
                   and name not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CODEX_THREAD_ID", "CLAUDE_SESSION_ID")}
        cls.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                       PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONDONTWRITEBYTECODE="1")
        cls.released_tool = cls.tools / "released-tool"
        cls.candidate_tool = cls.tools / "candidate-tool"
        for path, wheel in ((cls.released_tool, cls.release_wheel), (cls.candidate_tool, cls.candidate_wheel)):
            cls.install_tool(path, wheel, cls.env)

    @staticmethod
    def install_tool(tool, wheel, env):
        commands = ([PROJECT_PYTHON, "-B", "-m", "venv", str(tool)],
                    [str(tool / "bin/python"), "-B", "-m", "pip", "install", "--no-deps", str(wheel)])
        for command in commands:
            result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="flightcheck-upgrade-adopter-")
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name).resolve()
        self.root = self.area / "adopter"
        self.root.mkdir()
        self.evidence = self.area / "evidence"
        self.evidence.mkdir(mode=0o700)
        self.resource = self.area / "retained-resource.txt"
        self.resource.write_text("The owner's retained resource.\n")
        self.resource.chmod(0o640)
        self.env = dict(type(self).env, HOME=str(self.area),
                        FLIGHTCHECK_INSTALLER_STATE_DIR=str(self.area / "installer-state"),
                        FLIGHTCHECK_STATE_DIR=str(self.area / "flight-state"))
        reports = os.environ.get("ISSUE193_WITNESS_REPORTS")
        self.transcript = Path(reports) / (self._testMethodName + ".jsonl") if reports else self.area / "transcript.jsonl"
        self.git("init", "--quiet", "--template=", "-b", "main")
        for key, value in (("user.name", "Upgrade fixture"), ("user.email", "fixture@example.invalid"),
                           ("commit.gpgsign", "false"), ("core.hooksPath", os.devnull)):
            self.git("config", key, value)
        owner_instructions = self.root / INSTRUCTIONS
        owner_instructions.write_text("# Independent owner policy\n\nUse the project-owned commands.\n")
        self.git("add", INSTRUCTIONS)
        self.git("commit", "-qm", "Initial adopter policy")
        self.git("remote", "add", "origin", "https://github.com/fixture/repo.git")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        choices = self.area / "configuration.json"
        choices.write_text(json.dumps({
            "activation": "opt-in",
            "browser_settings_enabled": False,
            "checkout_policy": {"mode": "native-choice", "git_fallback": False},
            "checks": [{"name": "Owner-defined check", "command": [PROJECT_PYTHON, "-B", "-c", "raise SystemExit(94)"],
                        "phase": "cheap"}],
            "default_branch": "main",
            "delivery": "No provider writes. Preserve current project policy.",
            "evidence_dir": str(self.evidence),
            "policy_reference": "Owner-approved synthetic adopter settings",
            "python": PROJECT_PYTHON,
            "resources": {"retained_reference": str(self.resource)},
        }))
        initial_plan = self.area / "setup-preview.json"
        self.cli("init", self.root, "--agent", "both", "--config", choices, "--plan", initial_plan, tool=self.released_tool)
        self.cli("init", self.root, "--apply", initial_plan, tool=self.released_tool)
        owner_instructions.write_bytes(owner_instructions.read_bytes() + OWNER_SUFFIX)
        owner_instructions.chmod(0o640)
        retained = self.evidence / "original-proof.txt"
        retained.write_text("Evidence retained outside the installation.\n")
        retained.chmod(0o600)
        (self.root / ".flightcheck/owner-notes.txt").write_text("Unmanaged owner notes.\n")
        state = self.installed_pin()
        self.assertEqual(state["version"], "0.2.0")
        for key, expected in wheel_identity(self.release_wheel).items():
            self.assertEqual(state[key], expected)
        self.record("fixture", project=str(self.root), released_tool=str(self.released_tool),
                    candidate_tool=str(self.candidate_tool), released_wheel_sha256=RELEASE_SHA256,
                    candidate_wheel_sha256=sha(self.candidate_wheel.read_bytes()))

    def record(self, event, **observation):
        with self.transcript.open("a") as stream:
            stream.write(json.dumps({"event": event, "time": time.monotonic(), **observation}) + "\n")

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.root), *args], env=self.env, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def invoke(self, command):
        result = subprocess.run([str(arg) for arg in command], cwd=self.area, env=self.env, capture_output=True,
                                text=True, timeout=60)
        self.record("command", command=[str(arg) for arg in command], returncode=result.returncode,
                    stdout=result.stdout, stderr=result.stderr)
        return result

    def cli(self, *args, tool=None, expected=0):
        selected = tool or self.candidate_tool
        result = self.invoke((selected / "bin/flightcheck", *args, "--json"))
        if expected == 0:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout) if result.stdout else {"error": result.stderr}

    def installed_pin(self):
        return json.loads((self.root / PIN).read_bytes())

    def project_snapshot(self, event):
        result = snapshot(self.root, omit_git=True)
        self.record(event, files={name: {"sha256": sha(raw), "mode": mode}
                                  for name, (raw, mode) in sorted(result.items())})
        return result

    def preview(self, action="preview", expected=0):
        result = self.cli("upgrade", action, self.root, expected=expected)
        if expected == 0:
            self.assertFalse(result["conflicts"], result["conflicts"])
            location = Path(result["plan"])
            self.assertTrue(location.is_absolute())
            self.assertNotIn(self.root, location.parents)
            self.assertEqual(stat.S_IMODE(location.stat().st_mode), 0o600)
            self.assertRegex(result["plan_sha256"], "^[0-9a-f]{64}$")
        return result

    def action_args(self, action, plan):
        return ("upgrade", action, str(self.root), "--apply", plan["plan"], "--confirm", plan["plan_sha256"])

    def changed_operations(self, plan):
        return {row["path"]: row for row in plan["operations"] if row["action"] != "unchanged"}

    def assert_plan_effect(self, before, after, operations):
        paths = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
        self.assertEqual(paths, operations.keys())
        for name in paths:
            row = operations[name]
            self.assertEqual(row["before"], sha(before[name][0]) if name in before else None)
            self.assertEqual(row["after"], sha(after[name][0]) if name in after else None)
            self.assertEqual(row["mode"], before[name][1] if name in before else None)
            self.assertEqual(row["after_mode"], after[name][1] if name in after else None)
            self.assertEqual(row["action"], "create" if name not in before else "remove" if name not in after else "update")

    def test_public_release_upgrade(self):
        before = self.project_snapshot("published-release-project")
        evidence = snapshot(self.evidence)
        resource = (self.resource.read_bytes(), stat.S_IMODE(self.resource.stat().st_mode))
        tool = self.area / "maintenance-tool"
        self.install_tool(tool, self.release_wheel, self.env)
        for argv in (("install", "--force-reinstall", "--no-deps", self.candidate_wheel),
                     ("uninstall", "--yes", "flightcheck")):
            result = self.invoke((tool / "bin/python", "-B", "-m", "pip", *argv))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(snapshot(self.root, omit_git=True), before)
            self.assertEqual(snapshot(self.evidence), evidence)

        # A fresh-setup invocation must continue to refuse implicit migration.
        config = self.area / "configuration.json"
        self.cli("init", self.root, "--agent", "both", "--config", config, expected=1)
        self.assertEqual(self.project_snapshot("inert-tool-maintenance"), before)

        source_command = """
import subprocess
import sys

from flightcheck_cli.source import installer

with installer() as (_, source, _, _):
    result = subprocess.run([sys.executable, "-B", str(source / "setup/install.py"),
                             "apply", "--target", sys.argv[1], "--agent", "both",
                             "--config", sys.argv[2]])
raise SystemExit(result.returncode)
"""
        source_entry = self.invoke((self.candidate_tool / "bin/python", "-B", "-c",
                                    source_command, self.root, config))
        self.assertEqual(source_entry.returncode, 1, source_entry.stdout + source_entry.stderr)
        self.assertIn("confirmed flightcheck upgrade", source_entry.stdout)
        self.assertEqual(self.project_snapshot("source-apply-cannot-upgrade-packaged-project"), before)

        plan = self.preview()
        self.assertEqual(self.project_snapshot("preview-is-read-only"), before)
        self.assertEqual(plan["installed"], self.installed_pin())
        target = plan["target_pin"]
        for key, expected in wheel_identity(self.candidate_wheel).items():
            self.assertEqual(target[key], expected)
        self.assertNotEqual(target["bundle"], plan["installed"]["bundle"])
        self.assertEqual(target["runtime"], plan["installed"]["runtime"])

        self.cli(*self.action_args("apply", plan))
        upgraded = self.project_snapshot("candidate-project")
        self.assert_plan_effect(before, upgraded, self.changed_operations(plan))
        self.assertEqual(self.installed_pin(), target)
        self.assertEqual(upgraded[CONFIG], before[CONFIG])
        self.assertEqual(upgraded[INSTRUCTIONS][1], 0o640)
        self.assertTrue(upgraded[INSTRUCTIONS][0].startswith(b"# Independent owner policy\n"))
        self.assertTrue(upgraded[INSTRUCTIONS][0].endswith(OWNER_SUFFIX))
        self.assertEqual(upgraded[".flightcheck/owner-notes.txt"], before[".flightcheck/owner-notes.txt"])
        self.assertEqual(snapshot(self.evidence), evidence)
        self.assertEqual((self.resource.read_bytes(), stat.S_IMODE(self.resource.stat().st_mode)), resource)
        doctor = self.cli("doctor", self.root)
        self.assertEqual(doctor["status"], "ready_for_client_probe")
        self.assertEqual(doctor["distribution"], target)
        read = self.cli("config", "read", self.root)
        self.assertEqual(read["values"]["resources"]["retained_reference"], str(self.resource))

    def test_preview_confirmation_and_drift(self):
        original = self.project_snapshot("before-preview")
        first = self.preview()
        changed = self.changed_operations(first)
        self.assertIn(INSTRUCTIONS, changed)
        self.assertEqual(self.project_snapshot("after-preview"), original)
        unconfirmed = self.cli("upgrade", "apply", self.root, "--apply", first["plan"], expected=1)
        self.assertIn("confirm", unconfirmed.get("error", "").lower())
        wrong_confirmation = self.cli("upgrade", "apply", self.root, "--apply", first["plan"], "--confirm", "0" * 64, expected=1)
        self.assertIn("confirm", wrong_confirmation.get("error", "").lower())
        self.assertEqual(snapshot(self.root, omit_git=True), original)

        instructions = self.root / INSTRUCTIONS
        instructions.write_bytes(instructions.read_bytes().replace(b"revision ALPHA", b"revision BRAVO"))
        after_edit = self.project_snapshot("owner-edited-outside-block")
        second = self.preview()
        self.assertEqual(first["installed"], second["installed"])
        self.assertEqual(first["target_pin"], second["target_pin"])
        self.assertEqual(changed.keys(), self.changed_operations(second).keys())
        self.assertNotEqual(first["plan_sha256"], second["plan_sha256"])
        second_row = self.changed_operations(second)[INSTRUCTIONS]
        self.assertNotEqual(changed[INSTRUCTIONS]["before"], second_row["before"])
        self.assertIn("revision ALPHA", changed[INSTRUCTIONS]["diff"])
        self.assertIn("revision BRAVO", second_row["diff"])

        declined = self.cli(*self.action_args("apply", first), expected=1)
        self.assertIn("stale", declined.get("error", "").lower())
        self.assertEqual(self.project_snapshot("stale-apply-preserved-owner"), after_edit)

    def test_managed_conflict(self):
        clean = self.preview()
        pinned_resource = self.root / ".flightcheck/install.py"
        self.assertIn(str(pinned_resource.relative_to(self.root)), self.changed_operations(clean))
        current = self.cli("config", "read", self.root, tool=self.released_tool)
        changes = self.area / "resource-changes.json"
        changes.write_text(json.dumps({"resources": {"local_pinned_helper": pinned_resource.as_uri()}}))
        plan_path = self.area / "resource-preview.json"
        self.cli("config", "preview", self.root, "--changes", changes, "--expected-revision", current["revision"],
                 "--reference", "The fixture owner pins the installed helper", "--plan", plan_path, tool=self.released_tool)
        self.cli("config", "apply", self.root, "--apply", plan_path, tool=self.released_tool)
        before_resource_conflict = self.project_snapshot("configured-file-uri-pins-old-helper")
        resource_report = self.cli("upgrade", "preview", self.root)
        self.assertIn("resources.local_pinned_helper", json.dumps(resource_report["conflicts"]))
        self.cli(*self.action_args("apply", resource_report), expected=1)
        self.assertEqual(self.project_snapshot("resource-conflict-preserved-project"), before_resource_conflict)

        instruction = self.root / INSTRUCTIONS
        skill = self.root / ".agents/skills/flightcheck/SKILL.md"
        instruction.write_bytes(instruction.read_bytes().replace(b"## FlightCheck\n", b"## Owner-adapted FlightCheck\n"))
        skill.write_bytes(skill.read_bytes() + b"\nOwner's managed skill edit.\n")
        before = self.project_snapshot("conflicting-owner-edits")
        result = self.invoke((self.candidate_tool / "bin/flightcheck", "upgrade", "preview", self.root, "--json"))
        report = json.loads(result.stdout)
        conflicts = json.dumps(report["conflicts"])
        self.assertIn(INSTRUCTIONS, conflicts)
        self.assertIn(".agents/skills/flightcheck/SKILL.md", conflicts)
        self.assertEqual(self.project_snapshot("conflict-preview-preserved-owner"), before)
        self.cli(*self.action_args("apply", clean), expected=1)
        self.assertEqual(self.project_snapshot("conflicting-apply-preserved-owner"), before)

    def pause_after_write(self, action, plan):
        marker = self.area / (action + "-first-write.json")
        marker.unlink(missing_ok=True)
        argv = [str(self.candidate_tool / "bin/python"), "-B", "-c", PAUSE_AFTER_WRITE,
                str(marker), *self.action_args(action, plan), "--json"]
        child = subprocess.Popen(argv, cwd=self.area, env=self.env, text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        self.addCleanup(self.kill_upgrade, child)
        deadline = time.monotonic() + 30
        while not marker.is_file() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if not marker.is_file():
            self.kill_upgrade(child)
            self.fail("The confirmed migration never reached the first durable project write")
        row = json.loads(marker.read_text())
        self.record("first-durable-write", action=action, **row)
        return child, row["path"]

    def kill_upgrade(self, child):
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
        stdout, stderr = child.communicate(timeout=10)
        self.record("upgrade-process-stopped", returncode=child.returncode, stdout=stdout, stderr=stderr)

    def verify_interrupted_snapshot(self, before, written):
        interrupted = self.project_snapshot("partially-written-project")
        changed = {name for name in before.keys() | interrupted.keys() if before.get(name) != interrupted.get(name)}
        self.assertEqual(changed, {written})
        return interrupted

    def test_interruption_and_rollback(self):
        original = self.project_snapshot("before-interrupted-apply")
        evidence = snapshot(self.evidence)
        plan = self.preview()
        child, written = self.pause_after_write("apply", plan)
        interrupted = self.verify_interrupted_snapshot(original, written)
        self.kill_upgrade(child)
        self.assertEqual(child.returncode, -signal.SIGKILL)
        untouched = next(name for name, row in self.changed_operations(plan).items()
                         if name != written and row["action"] == "update" and name in (INSTRUCTIONS, "CLAUDE.md"))
        owner_edit = self.root / untouched
        owner_edit.write_bytes(interrupted[untouched][0] + b"\nOwner changed this during interrupted Apply.\n")
        recovery_conflict = self.project_snapshot("owner-edit-during-interrupted-apply")
        self.cli("upgrade", "recover", self.root, expected=1)
        self.assertEqual(self.project_snapshot("recovery-conflict-preserved-owner"), recovery_conflict)
        owner_edit.write_bytes(interrupted[untouched][0])
        self.cli("upgrade", "recover", self.root)
        self.assertEqual(self.project_snapshot("recovered-apply-restored-original"), original)
        self.cli("upgrade", "recover", self.root)
        self.assertEqual(self.project_snapshot("repeat-apply-recovery"), original)

        reviewed = self.preview()
        self.cli(*self.action_args("apply", reviewed))
        applied = self.project_snapshot("after-retried-apply")
        self.assertEqual(self.installed_pin(), reviewed["target_pin"])
        rollback = self.preview("rollback-preview")
        operations = self.changed_operations(rollback)
        self.assertIn(INSTRUCTIONS, operations)
        instructions = self.root / INSTRUCTIONS
        instructions.write_bytes(instructions.read_bytes() + b"\nNewer owner edit after rollback preview.\n")
        edited = self.project_snapshot("owner-edit-after-rollback-preview")
        self.cli(*self.action_args("rollback", rollback), expected=1)
        self.assertEqual(self.project_snapshot("stale-rollback-preserved-owner"), edited)
        instructions.write_bytes(applied[INSTRUCTIONS][0])
        self.assertEqual(self.project_snapshot("owner-restored-rollback-preimage"), applied)

        rollback = self.preview("rollback-preview")
        rollback_operations = self.changed_operations(rollback)
        child, written = self.pause_after_write("rollback", rollback)
        self.verify_interrupted_snapshot(applied, written)
        self.kill_upgrade(child)
        self.assertEqual(child.returncode, -signal.SIGKILL)
        self.cli("upgrade", "recover", self.root)
        recovered = self.project_snapshot("recovered-interrupted-rollback")
        self.assertIn(recovered, (original, applied))
        self.cli("upgrade", "recover", self.root)
        self.assertEqual(self.project_snapshot("repeat-rollback-recovery"), recovered)
        if recovered == applied:
            self.cli(*self.action_args("rollback", self.preview("rollback-preview")))
        rolled_back = self.project_snapshot("rollback-restored-published-release")
        self.assertEqual(rolled_back, original)
        self.assert_plan_effect(applied, rolled_back, rollback_operations)
        self.assertEqual(snapshot(self.evidence), evidence)
        doctor = self.cli("doctor", self.root, tool=self.released_tool)
        self.assertEqual(doctor["distribution"], plan["installed"])

    def flight_proposal(self):
        tools = self.area / "provider-fixture"
        tools.mkdir()
        provider = tools / "gh"
        provider.write_text("#!" + PROJECT_PYTHON + "\n" + PROVIDER_METADATA)
        provider.chmod(0o700)
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]
        self.git("switch", "-qc", "case/real-flight")
        common = Path(self.git("rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
        base = self.git("rev-parse", "HEAD")
        raw = (self.root / CONFIG).read_bytes()
        private = {}
        payloads = {
            "record": {
                "schema": 1, "flight": "real-flight", "task": "task-real-flight", "card": "card-real-flight",
                "repository": {"id": "fixture/repo", "git_common_dir": str(common)},
                "issues": [], "pull_requests": [], "client": {"name": "codex", "sessions": ["fixture-session"]},
                "checkout": {"path": str(self.root), "branch": "case/real-flight", "commit": base,
                             "kind": "preserved-existing", "management": "native"},
                "children": [], "configuration": {"revision": sha(raw), "values": json.loads(raw)},
                "grants": {}, "lifecycle": {"state": "active", "disposition": "pending"},
                "delivery": {"target": "main"},
            },
            "client-observation": {"client": "codex", "available": True, "selection": "native",
                                   "session": "fixture-session", "capabilities": {}},
            "decision": {"reference": "Fixture owner authorizes adoption of configured changes", "adopt_existing": True},
        }
        for flag, body in payloads.items():
            private[flag] = self.area / (flag + ".json")
            private[flag].write_text(json.dumps(body))
            private[flag].chmod(0o600)
        options = [part for key, path in private.items() for part in ("--" + key, path)]
        registry = Path(self.env["FLIGHTCHECK_STATE_DIR"]) / sha(os.fsencode(common))[:24] / "flight-associations"
        return base, options, registry

    def released_checkout(self, *options):
        # Intentionally use the separately installed release entry point. A
        # partial update of the adopter's scripts cannot disguise a race here.
        return self.invoke((self.released_tool / "bin/flightcheck", "checkout", *options, "--checkout", self.root))

    def test_active_flight_boundary(self):
        base, options, registry = self.flight_proposal()
        plan = self.preview()
        original = self.project_snapshot("before-real-flight-race")
        evidence = snapshot(self.evidence)

        child, written = self.pause_after_write("apply", plan)
        self.verify_interrupted_snapshot(original, written)
        activation = self.released_checkout("adopt", "--base", base, *options)
        self.assertNotEqual(activation.returncode, 0, activation.stdout + activation.stderr)
        self.assertIn("registr", activation.stdout.lower() + activation.stderr.lower())

        self.kill_upgrade(child)
        self.assertEqual(child.returncode, -signal.SIGKILL)
        activation = self.released_checkout("adopt", "--base", base, *options)
        self.assertNotEqual(activation.returncode, 0, activation.stdout + activation.stderr)
        self.assertIn("registr", activation.stdout.lower() + activation.stderr.lower())

        self.cli("upgrade", "recover", self.root)
        self.assertEqual(self.project_snapshot("coherent-before-released-activation"), original)
        activated = self.released_checkout("adopt", "--base", base, *options)
        self.assertEqual(activated.returncode, 0, activated.stdout + activated.stderr)
        self.assertEqual(json.loads(activated.stdout)["status"], "verified")
        verify = self.released_checkout("verify", "--flight", "real-flight")
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertEqual(json.loads(verify.stdout)["status"], "verified")
        registry_before = snapshot(registry)
        self.assertEqual(json.loads((registry / "associations.json").read_text())["records"][0]["flight"], "real-flight")
        denied = self.cli(*self.action_args("apply", plan), expected=1)
        self.assertIn("real-flight", json.dumps(denied))
        self.assertEqual(self.project_snapshot("active-flight-kept-installed-generation"), original)
        self.assertEqual(snapshot(registry), registry_before)
        self.assertEqual(snapshot(self.evidence), evidence)


if __name__ == "__main__":
    unittest.main()
