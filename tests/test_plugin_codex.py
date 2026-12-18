"""Structural tests and opt-in native witnesses for the Codex marketplace."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import stat
import subprocess
import sys
import time
import tomllib
import xml.etree.ElementTree as ET

import pytest


ROOT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1])).resolve()
PLUGIN = ROOT / "plugins/codex/flightcheck"
CATALOG = ROOT / ".agents/plugins/marketplace.json"
SKILL = PLUGIN / "skills/flightcheck-onboarding/SKILL.md"
PLUGIN_VERSION = "0.2.2"
CLI_VERSION = "0.2.2"
SELECTOR = "flightcheck@flightcheck"
ONBOARDING = "flightcheck:flightcheck-onboarding"
CANONICAL_SKILLS = {"flightcheck", "flightcheck-init", "flightcheck-card", "flightcheck-audit", "flightcheck-benchmark"}


def manifest():
    return json.loads((PLUGIN / "plugin.json").read_text())


def verify_identity(catalog, entry_manifest):
    assert catalog["name"] == "flightcheck"
    assert len(catalog["plugins"]) == 1
    entry = catalog["plugins"][0]
    assert entry["name"] == entry_manifest["name"] == "flightcheck"
    assert entry_manifest["version"] == PLUGIN_VERSION
    assert entry["source"] == {"source": "local", "path": "./plugins/codex/flightcheck"}
    assert (ROOT / entry["source"]["path"]).resolve() == PLUGIN
    assert entry["policy"] == {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}
    assert entry["category"] == entry_manifest["extensions"]["com.openai"]["interface"]["category"]


def snapshot(root, omit_git=False):
    return {str(path.relative_to(root)): (hashlib.sha256(path.read_bytes()).hexdigest(),
                                         stat.S_IMODE(path.stat().st_mode))
            for path in root.rglob("*") if path.is_file() and
            (not omit_git or ".git" not in path.relative_to(root).parts)}


def verify_cache(installed, reviewed):
    expected = {name: record[0] for name, record in snapshot(reviewed).items()}
    actual = {name: record[0] for name, record in snapshot(installed).items()}
    assert actual == expected, "Installed cache differs from the reviewed package bytes"


def test_manifest_marketplace():
    catalog = json.loads(CATALOG.read_text())
    entry_manifest = manifest()
    verify_identity(catalog, entry_manifest)
    assert entry_manifest["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    extension = entry_manifest["extensions"]["com.openai"]
    assert extension["requires_local_executor"] is True
    assert extension["onboardingSkill"] == "./skills/flightcheck-onboarding/SKILL.md"
    for field in ("logo", "composerIcon"):
        relative = extension["interface"][field]
        assert relative.startswith("./")
        path = (PLUGIN / relative).resolve()
        assert path.is_relative_to(PLUGIN)
        icon = ET.parse(path).getroot()
        width, height = int(icon.attrib["width"]), int(icon.attrib["height"])
        assert width == height >= 48
        assert path.stat().st_size <= 5 * 1024 * 1024
    entry_manifest["version"] = "999.0.0"
    with pytest.raises(AssertionError):
        verify_identity(catalog, entry_manifest)
    entry_manifest["version"] = PLUGIN_VERSION
    catalog["plugins"][0]["name"] = "unreviewed-plugin"
    with pytest.raises(AssertionError):
        verify_identity(catalog, entry_manifest)


def test_package_version_and_license():
    data = manifest()
    assert data["version"] == PLUGIN_VERSION
    assert data["license"] == "FSL-1.1-MIT"
    assert data["author"]["name"] == "Jeff Maddocks"
    assert (PLUGIN / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    assert b"Copyright 2026 Jeff Maddocks" in (PLUGIN / "LICENSE").read_bytes()
    guidance = (PLUGIN / "MAINTAINERS.md").read_text()
    assert "1b6796bb179e4244e96b816abf3884575d815d83" in guidance
    assert "7a2ca7d999662158080c634f464d37ed60903b08376ba3ec409cf57d3257c797" in guidance
    assert "Never replace a published package version with different bytes" in guidance


def test_onboarding_contract():
    skill = SKILL.read_text()
    version_check = skill.index("flightcheck --version")
    assert version_check < skill.index("flightcheck inspect") < skill.index("flightcheck doctor")
    prerequisite_response = skill.split("If the CLI prerequisite is missing, older, or of uncertain provenance, stop before step 3.", 1)[1].split("3. Before running inspect or Doctor", 1)[0]
    assert "final response must include all four details" in prerequisite_response
    assert "**FlightCheck CLI 0.2.2** is required" in prerequisite_response
    assert "[FlightCheck 0.2.2 terminal installation guide](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md)" in prerequisite_response
    assert "verify their chosen executable with `flightcheck --version` and explicitly invoke this onboarding skill again" in prerequisite_response
    assert "inspect, Doctor, CLI installation or upgrade, and project writes did not run" in prerequisite_response
    assert "accepts exactly **FlightCheck CLI 0.2.2**" in skill
    assert "Preserve the newer CLI; do not downgrade it or direct the owner to install an older CLI" in skill
    assert skill.index("`.flightcheck/distribution.json`") < skill.index("flightcheck inspect /path/to/project")
    assert "Preserve the newer project pin and do not downgrade the project or run inspect, Doctor, initialization, upgrade, or project writes against it" in skill
    unsupported = skill.split("If this session cannot access the local checkout or run the necessary commands", 1)[1].split("2. Locate", 1)[0]
    assert "FlightCheck CLI 0.2.2 is required" in unsupported
    assert "https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md" in unsupported
    assert "verify `flightcheck --version` and re-invoke onboarding" in unsupported
    assert "inspect, Doctor, CLI installation or upgrade, and project writes did not run" in unsupported
    assert "If the user explicitly requested only inspection of configuration metadata, report the inspection result and stop." in skill
    assert "and the user requests readiness, verification or setup, run `flightcheck doctor /path/to/project`" in skill
    assert "A readiness or verification request stops after reporting `doctor` for a configured project" in skill
    assert skill.index("explicit approval of that exact plan") < skill.index("flightcheck init /path/to/project --apply")
    assert "flightcheck init /path/to/project --agent codex --config /private/choices.json --plan /private/init-plan.json" in skill
    assert "flightcheck upgrade preview /path/to/project --plan /private/upgrade-plan.json" in skill
    assert "flightcheck upgrade apply /path/to/project --apply /private/upgrade-plan.json --confirm REVIEWED_PLAN_SHA256" in skill
    assert "flightcheck recover /path/to/project" in skill and "flightcheck upgrade recover /path/to/project" in skill
    assert "Do not reinitialize an existing configuration" in skill
    assert "Run only when the user explicitly selects" in skill
    assert "Do not start or resume a development flight merely by installing the plugin" in skill
    assert (SKILL.parent / "agents/openai.yaml").read_text() == "policy:\n  allow_implicit_invocation: false\n"


def test_no_duplicate_assets():
    skills = {path.parent.name for path in PLUGIN.rglob("SKILL.md")}
    assert skills == {"flightcheck-onboarding"}
    assert not skills.intersection(CANONICAL_SKILLS)
    assert not any(path.is_symlink() for path in PLUGIN.rglob("*"))
    assert {path.name for path in PLUGIN.iterdir()} == {
        "plugin.json", "skills", "assets", "README.md", "LICENSE", "MAINTAINERS.md", "PRIVACY.md"
    }
    assert set(manifest()["extensions"]["com.openai"]) == {"requires_local_executor", "interface", "onboardingSkill", "publication"}
    assert not any(p.suffix in {".py", ".sh", ".js", ".toml"} for p in PLUGIN.rglob("*"))
    skill = SKILL.read_text()
    assert "canonical installed `$flightcheck-init`" in skill
    assert "Never bypass the configured reviewer read-only boundary" in skill
    assert "private state" in skill


class NativeFixture:
    """All native commands use an isolated home and synthetic checkout."""

    def __init__(self, tmp_path, require_cli=True):
        self.root = tmp_path
        self.root.mkdir(parents=True, exist_ok=True)
        self.codex = os.environ.get("FLIGHTCHECK_CODEX_PLUGIN_CODEX")
        self.cli = os.environ.get("FLIGHTCHECK_CODEX_PLUGIN_CLI")
        self.old_cli = os.environ.get("FLIGHTCHECK_CODEX_PLUGIN_OLD_CLI")
        self.project_python = os.environ.get("FLIGHTCHECK_CODEX_PLUGIN_PROJECT_PYTHON", getattr(sys, "_base_executable", sys.executable))
        if not self.codex or (require_cli and not self.cli):
            pytest.skip("Set FLIGHTCHECK_CODEX_PLUGIN_CODEX and FLIGHTCHECK_CODEX_PLUGIN_CLI for native qualification")
        self.home = tmp_path / "home"
        self.codex_home = tmp_path / "codex-home"
        self.catalog = tmp_path / "marketplace"
        self.project = tmp_path / "project"
        self.evidence = tmp_path / "project-evidence"
        self.state = tmp_path / "installer-state"
        self.flight_state = tmp_path / "flight-state"
        self.reports = tmp_path / "raw-observations"
        for path in (self.home, self.codex_home, self.catalog, self.project, self.evidence, self.reports, tmp_path / "tmp"):
            path.mkdir(mode=0o700)
        self.env = {
            "HOME": str(self.home), "CODEX_HOME": str(self.codex_home),
            "PATH": os.pathsep.join([str(Path(self.codex).parent), "/opt/homebrew/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]),
            "TMPDIR": str(tmp_path / "tmp") + os.sep, "LANG": "en_US.UTF-8",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "FLIGHTCHECK_INSTALLER_STATE_DIR": str(self.state), "FLIGHTCHECK_STATE_DIR": str(self.flight_state),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        (self.catalog / ".agents/plugins").mkdir(parents=True)
        shutil.copyfile(CATALOG, self.catalog / ".agents/plugins/marketplace.json")
        self.catalog_plugin = self.catalog / "plugins/codex/flightcheck"
        shutil.copytree(PLUGIN, self.catalog_plugin)
        self.git("init", "-q", "-b", "main", "--template=")
        self.git("config", "user.name", "Synthetic owner")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", os.devnull)
        (self.project / "AGENTS.md").write_text("# Synthetic owner policy\n\nNo provider writes.\n")
        (self.project / "sample.txt").write_text("Synthetic fixture.\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Synthetic base")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        self.choices = tmp_path / "choices.json"
        self.choices.write_text(json.dumps({"activation": "opt-in", "delivery": "No provider writes; retain fixture",
            "evidence_dir": str(self.evidence), "python": self.project_python, "default_branch": "main",
            "reviewer_access": "Native review pending", "policy_reference": "Synthetic fixture decision",
            "checks": [{"name": "Whitespace", "command": ["git", "diff", "--check", "HEAD"], "phase": "cheap"}]}))
        (self.evidence / "owner-note.txt").write_text("Private synthetic evidence.\n")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.project), *args], check=True, capture_output=True, env=self.env, timeout=10)

    def run(self, label, *argv, success=True, json_output=True, env=None, cwd=None):
        result = subprocess.run(list(map(str, argv)), cwd=self.project if cwd is None else cwd, env=self.env if env is None else env, capture_output=True, text=True, timeout=60)
        (self.reports / (label + ".json")).write_text(json.dumps({"argv": list(map(str, argv)), "exit_code": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr}, indent=2))
        assert (result.returncode == 0) == success, result.stdout + result.stderr
        return json.loads(result.stdout) if json_output else result.stdout

    def flightcheck(self, label, *args, executable=None, success=True):
        return self.run(label, executable or self.cli, *args, "--json", success=success)

    def install_project(self, executable=None):
        plan = self.root / "init-plan.json"
        before = snapshot(self.project, omit_git=True)
        preview = self.flightcheck("init-preview", "init", self.project, "--agent", "codex", "--config", self.choices, "--plan", plan,
                                   executable=executable)
        assert preview["plan_sha256"]
        assert snapshot(self.project, omit_git=True) == before
        applied = self.flightcheck("init-apply", "init", self.project, "--apply", plan, executable=executable)
        assert applied["status"] == "ready_for_client_probe"
        assert (self.project / "AGENTS.md").read_text().startswith("# Synthetic owner policy\n\nNo provider writes.\n")
        return self.flightcheck("doctor", "doctor", self.project, executable=executable)

    def codex_run(self, label, *args, json_output=True):
        return self.run(label, self.codex, *args, json_output=json_output)

    def install_plugin(self, label, reviewed=PLUGIN):
        result = self.codex_run(label, "plugin", "add", SELECTOR, "--json")
        assert result["version"] == json.loads((self.catalog_plugin / "plugin.json").read_text())["version"]
        assert result["pluginId"] == SELECTOR
        installed = Path(result["installedPath"]).resolve()
        assert installed.is_relative_to(self.codex_home)
        verify_cache(installed, reviewed)
        return installed

    def discover(self, label):
        argv = [self.codex, "app-server", "--stdio"]
        with (self.reports / (label + ".jsonl")).open("w") as log, (self.reports / (label + ".stderr")).open("w") as stderr:
            process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                       cwd=self.project, env=self.env)
            assert process.stdin is not None and process.stdout is not None
            buffer = b""

            def send(message):
                log.write(json.dumps({"send": message}) + "\n")
                log.flush()
                process.stdin.write((json.dumps(message) + "\n").encode())
                process.stdin.flush()

            def receive(request_id):
                nonlocal buffer
                deadline = time.monotonic() + 30
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while time.monotonic() < deadline:
                        if b"\n" not in buffer:
                            for key, _ in selector.select(timeout=1):
                                chunk = os.read(key.fileobj.fileno(), 65536)
                                assert chunk, "app-server exited before native response"
                                buffer += chunk
                        while b"\n" in buffer:
                            line, buffer = buffer.split(b"\n", 1)
                            message = json.loads(line)
                            log.write(json.dumps({"receive": message}) + "\n")
                            log.flush()
                            if message.get("id") == request_id:
                                assert "error" not in message, message
                                return message["result"]
                raise AssertionError("app-server native request timeout")

            try:
                send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "flightcheck-plugin-test", "version": "0.1.0"}}})
                initialized = receive(1)
                assert Path(initialized["codexHome"]).resolve() == self.codex_home.resolve()
                send({"method": "initialized", "params": {}})
                send({"id": 2, "method": "skills/list", "params": {"cwds": [str(self.project)], "forceReload": True}})
                return [skill for data in receive(2)["data"] for skill in data["skills"]]
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)

    def seed_flight_state(self):
        # A schema-valid private association is a preservation sentinel, not a completed or verified native flight.
        record_script = """
import hashlib,json,subprocess,sys
from pathlib import Path
project=Path(sys.argv[1]); state=Path(sys.argv[2]); sys.path.insert(0,str(project/'.flightcheck/scripts'))
from flight_associations import Registry,repository_identity
common=Path(subprocess.check_output(['git','rev-parse','--git-common-dir'],cwd=project,text=True).strip()); common=(project/common).resolve()
registry=Registry(state/hashlib.sha256(str(common).encode()).hexdigest()[:24]/'flight-associations')
raw=(project/'.flightcheck/project.json').read_bytes(); head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=project,text=True).strip()
record={'schema':1,'flight':'synthetic-retained-flight','task':'synthetic-retained-task','card':'synthetic-retained-card','repository':repository_identity(project,'synthetic/local-fixture'),'issues':[],'pull_requests':[],'client':{'name':'codex','sessions':['synthetic-fixture-sentinel']},'checkout':{'path':str(project),'kind':'preserved-existing','management':'manual','branch':'main','commit':head},'children':[],'configuration':{'revision':hashlib.sha256(raw).hexdigest(),'values':json.loads(raw)},'grants':{},'delivery':{'target':None},'lifecycle':{'state':'paused','disposition':'Synthetic preservation sentinel; not verified native flight or resume'}}
registry.save(record,expected_revision=None)
assert registry.read()['records']==[record]
print(json.dumps({'registry':str(registry.path),'identity':record['flight'],'state':record['lifecycle']['state']}))
"""
        result = self.run("synthetic-flight-state", self.project_python, "-B", "-c", record_script, self.project, self.flight_state)
        self.registry_file = Path(result["registry"])
        self.flight_identity = result["identity"]
        assert self.registry_file.is_file() and self.registry_file.is_relative_to(self.flight_state)
        assert snapshot(self.flight_state)

    def verify_preserved(self, before):
        assert self.project_snapshot() == before
        record = json.loads(self.registry_file.read_text())["records"][0]
        assert record["flight"] == self.flight_identity and record["lifecycle"]["state"] == "paused"
        reviewers = self.project / ".codex/agents"
        names = {tomllib.loads(path.read_text())["name"] for path in reviewers.glob("*.toml")}
        assert names == {"workflow-code-reviewer", "workflow-evidence-reviewer"}

    def project_snapshot(self):
        return (snapshot(self.project, omit_git=True), snapshot(self.evidence), snapshot(self.state), snapshot(self.flight_state))


def test_native_lifecycle(tmp_path):
    fixture = NativeFixture(tmp_path)
    assert fixture.install_project()["status"] == "ready_for_client_probe"
    fixture.seed_flight_state()
    before = fixture.project_snapshot()
    assert before[1] and before[3]
    fixture.verify_preserved(before)
    # Deliberately alter only the disposable Registry bytes; the same preservation assertion must detect it.
    original_registry = fixture.registry_file.read_bytes()
    fixture.registry_file.write_bytes(original_registry + b" ")
    with pytest.raises(AssertionError):
        fixture.verify_preserved(before)
    fixture.registry_file.write_bytes(original_registry)
    fixture.verify_preserved(before)
    fixture.codex_run("marketplace-add", "plugin", "marketplace", "add", fixture.catalog, json_output=False)
    available = fixture.codex_run("plugin-available", "plugin", "list", "--marketplace", "flightcheck", "--available", "--json")
    assert [plugin["pluginId"] for plugin in available["available"]] == [SELECTOR]
    installed = fixture.install_plugin("plugin-install")
    discovered = fixture.discover("fresh-discovery")
    counts = Counter(skill["name"] for skill in discovered)
    assert counts[ONBOARDING] == 1
    assert all(counts[name] == 1 for name in CANONICAL_SKILLS)
    assert next(skill for skill in discovered if skill["name"] == ONBOARDING)["pluginId"] == SELECTOR
    fixture.verify_preserved(before)

    config_path = fixture.codex_home / "config.toml"
    config_before = config_path.read_text()
    enabled_setting = f'[plugins."{SELECTOR}"]\nenabled = true'
    assert enabled_setting in config_before
    config_path.write_text(config_before.replace(enabled_setting, enabled_setting.replace("true", "false")))
    listing = fixture.codex_run("disabled-list", "plugin", "list", "--marketplace", "flightcheck", "--json")
    assert listing["installed"][0]["enabled"] is False
    disabled = fixture.discover("disabled-discovery")
    assert not any(skill["name"] == ONBOARDING and skill["enabled"] for skill in disabled)
    assert all(Counter(skill["name"] for skill in disabled)[name] == 1 for name in CANONICAL_SKILLS)
    fixture.verify_preserved(before)
    assert installed.exists()
    config_path.write_text(config_before)

    # Update the disposable marketplace only; this is deliberately not a new real release.
    candidate = json.loads((fixture.catalog_plugin / "plugin.json").read_text())
    candidate["version"] = "999.0.0"
    (fixture.catalog_plugin / "plugin.json").write_text(json.dumps(candidate, indent=2))
    # The version-bumped update fixture is a separate deliberately reviewed test copy.
    reviewed_update = fixture.root / "reviewed-update"
    shutil.copytree(fixture.catalog_plugin, reviewed_update)
    updated = fixture.install_plugin("plugin-update", reviewed=reviewed_update)
    assert updated != installed
    fixture.verify_preserved(before)

    fixture.codex_run("plugin-remove", "plugin", "remove", SELECTOR, "--json")
    assert not updated.exists()
    uninstalled = fixture.discover("uninstalled-discovery")
    assert not any(skill["name"] == ONBOARDING for skill in uninstalled)
    assert all(Counter(skill["name"] for skill in uninstalled)[name] == 1 for name in CANONICAL_SKILLS)
    fixture.verify_preserved(before)
    assert fixture.flightcheck("doctor-after-uninstall", "doctor", fixture.project)["status"] == "ready_for_client_probe"
    fixture.codex_run("marketplace-remove", "plugin", "marketplace", "remove", "flightcheck", json_output=False)


def test_native_package_integrity(tmp_path):
    altered = NativeFixture(tmp_path / "altered", require_cli=False)
    altered.codex_run("altered-marketplace", "plugin", "marketplace", "add", altered.catalog, json_output=False)
    (altered.catalog_plugin / "README.md").write_text((altered.catalog_plugin / "README.md").read_text() + "\nAltered fixture bytes.\n")
    installed = altered.codex_run("altered-install", "plugin", "add", SELECTOR, "--json")
    with pytest.raises(AssertionError, match="Installed cache differs from the reviewed package bytes"):
        verify_cache(Path(installed["installedPath"]), PLUGIN)

    mismatch = NativeFixture(tmp_path / "mismatch", require_cli=False)
    data = manifest()
    data["name"] = "unreviewed-flightcheck"
    (mismatch.catalog_plugin / "plugin.json").write_text(json.dumps(data, indent=2))
    with pytest.raises(AssertionError):
        verify_identity(json.loads((mismatch.catalog / ".agents/plugins/marketplace.json").read_text()), data)
    mismatch.codex_run("mismatch-marketplace", "plugin", "marketplace", "add", mismatch.catalog, json_output=False)
    outcome = subprocess.run([mismatch.codex, "plugin", "add", SELECTOR, "--json"], cwd=mismatch.project,
                             env=mismatch.env, capture_output=True, text=True, timeout=60)
    (mismatch.reports / "mismatch-install.json").write_text(json.dumps({"argv": outcome.args,
        "exit_code": outcome.returncode, "stdout": outcome.stdout, "stderr": outcome.stderr}, indent=2))
    if outcome.returncode == 0:
        with pytest.raises(AssertionError, match="Installed cache differs from the reviewed package bytes"):
            verify_cache(Path(json.loads(outcome.stdout)["installedPath"]), PLUGIN)


def test_onboarding_prerequisites(tmp_path):
    fixture = NativeFixture(tmp_path)
    before = fixture.project_snapshot()
    empty_bin = fixture.root / "empty-bin"
    empty_bin.mkdir()
    assert not list(empty_bin.iterdir())
    assert fixture.run("missing-path", "/bin/sh", "-c", "command -v flightcheck", json_output=False,
                       env={**fixture.env, "PATH": str(empty_bin)}, success=False).strip() == ""
    nonproject = fixture.root / "no-local-project"
    nonproject.mkdir()
    fixture.run("unverified-local-root", "git", "rev-parse", "--show-toplevel", cwd=nonproject,
                json_output=False, success=False)
    version = fixture.run("cli-version", fixture.cli, "--version", json_output=False).strip()
    assert version == "flightcheck " + CLI_VERSION
    if not fixture.old_cli:
        pytest.skip("Set FLIGHTCHECK_CODEX_PLUGIN_OLD_CLI to a reviewed older executable for the native version control")
    old_version = fixture.run("incompatible-cli-version", fixture.old_cli, "--version", json_output=False).strip()
    assert old_version == "flightcheck 0.2.0"
    # Model a newer version without pretending a published newer CLI exists. Any non-version command would fail.
    newer_bin = fixture.root / "synthetic-newer-bin"
    newer_bin.mkdir()
    newer_executable = newer_bin / "flightcheck"
    newer_executable.write_text('#!/bin/sh\n[ "$1" = "--version" ] || exit 97\nprintf "flightcheck 0.2.3\\n"\n')
    newer_executable.chmod(0o700)
    assert fixture.run("newer-cli-version", newer_executable, "--version", json_output=False).strip() == "flightcheck 0.2.3"
    assert fixture.project_snapshot() == before
    inspected = fixture.flightcheck("compatible-inspect", "inspect", fixture.project)
    assert Path(inspected["target"]).resolve() == fixture.project
    assert fixture.project_snapshot() == before
    # Simulated newer installed pin, separate from the real old/current installer upgrade witness.
    pin = fixture.project / ".flightcheck/distribution.json"
    pin.parent.mkdir()
    pin.write_text(json.dumps({"schema": 1, "distribution": "flightcheck", "version": "0.2.3"}))
    newer_before = fixture.project_snapshot()
    assert json.loads(pin.read_text())["version"] == "0.2.3"
    assert fixture.project_snapshot() == newer_before
    # These are command and instruction-contract controls; authenticated model invocation is a separately named live observation.
    test_onboarding_contract()


def test_canonical_approved_setup(tmp_path):
    fixture = NativeFixture(tmp_path)
    before = fixture.project_snapshot()
    stale = fixture.root / "stale-init.json"
    fixture.flightcheck("declined-preview", "init", fixture.project, "--agent", "codex", "--config", fixture.choices, "--plan", stale)
    assert fixture.project_snapshot() == before
    original_text = (fixture.project / "AGENTS.md").read_text()
    (fixture.project / "AGENTS.md").write_text(original_text + "\nNew owner text.\n")
    changed = fixture.project_snapshot()
    fixture.flightcheck("stale-apply", "init", fixture.project, "--apply", stale, success=False)
    after = fixture.project_snapshot()
    assert after[:2] == changed[:2] and after[3] == changed[3]
    # The canonical installer may create its empty lock to serialize stale Apply.
    assert {name: record for name, record in after[2].items() if name in changed[2]} == changed[2]
    assert all(name.endswith("/lock") and digest == hashlib.sha256(b"").hexdigest()
               for name, (digest, _) in after[2].items() if name not in changed[2])
    if not fixture.old_cli:
        pytest.skip("Set FLIGHTCHECK_CODEX_PLUGIN_OLD_CLI for the real project upgrade witness")
    assert fixture.install_project(executable=fixture.old_cli)["status"] == "ready_for_client_probe"
    pin = fixture.project / ".flightcheck/distribution.json"
    old_pin = json.loads(pin.read_text())
    assert old_pin["version"] == "0.2.0"
    configured = fixture.project_snapshot()
    upgrade_plan = fixture.root / "upgrade-plan.json"
    preview = fixture.flightcheck("upgrade-preview", "upgrade", "preview", fixture.project, "--plan", upgrade_plan)
    assert fixture.project_snapshot() == configured
    assert preview["plan_sha256"]
    assert json.loads(pin.read_text()) == old_pin
    assert preview["installed"] == old_pin and preview["target_pin"]["version"] == CLI_VERSION
    fixture.flightcheck("upgrade-wrong-confirm", "upgrade", "apply", fixture.project, "--apply", upgrade_plan, "--confirm", "0" * 64, success=False)
    assert fixture.project_snapshot() == configured
    assert json.loads(pin.read_text()) == old_pin
    fixture.flightcheck("upgrade-apply", "upgrade", "apply", fixture.project, "--apply", upgrade_plan, "--confirm", preview["plan_sha256"])
    assert json.loads(pin.read_text()) == preview["target_pin"]
    assert json.loads(pin.read_text())["version"] == CLI_VERSION
    assert fixture.flightcheck("upgraded-doctor", "doctor", fixture.project)["status"] == "ready_for_client_probe"
    assert snapshot(fixture.evidence) == configured[1]
    assert (fixture.project / "AGENTS.md").read_text().startswith(original_text + "\nNew owner text.\n")
    assert json.loads((fixture.project / ".flightcheck/project.json").read_text())["activation"] == "opt-in"


def test_native_first_flight():
    pytest.skip("Interactive client activation, independent reviewer access, current-candidate verdict, actual browser render and resume are live observation obligations")


def test_package_disclosures():
    interface = manifest()["extensions"]["com.openai"]["interface"]
    assert 0 < len(interface["displayName"]) <= 30 and 0 < len(interface["shortDescription"]) <= 30
    assert 0 < len(interface["longDescription"]) <= 4000 and 0 < len(interface["developerName"]) <= 80
    prompts = interface["defaultPrompt"]
    assert len(prompts) == len(set(prompts)) == 3
    assert all(0 < len(prompt) <= 128 and "@" not in prompt for prompt in prompts)
    assert all(interface[key].startswith("https://") for key in ("websiteURL", "supportURL", "privacyPolicyURL", "termsOfServiceURL"))
    assert interface["privacyPolicyURL"].endswith("/plugins/codex/flightcheck/PRIVACY.md")
    privacy = (PLUGIN / "PRIVACY.md").read_text()
    assert "may leave the machine through the client" in privacy
    assert "does not remove project-local FlightCheck assets" in privacy
    maintenance = (PLUGIN / "MAINTAINERS.md").read_text()
    assert "Owner-specific access, portal validation, public listing and publication are unverified until observed" in maintenance
    assert "owner authorization for **submission**" in maintenance
    assert "separate owner authorization for **publication**" in maintenance
