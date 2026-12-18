"""Claude Code plugin packaging and opt-in, disposable native integration checks.

Run the local lifecycle witnesses with FLIGHTCHECK_CLAUDE_TEST_CLI set to the
reviewed FlightCheck 0.2.2 executable. They need Claude Code and the normal
FlightCheck loopback permissions. Native model-session, browser, and portal
claims require separate authenticated observations; the lifecycle tests never
use a publisher's account or real project.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tomllib

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/claude/flightcheck"
MARKET = ROOT / ".claude-plugin/marketplace.json"
SKILL = PLUGIN / "skills/flightcheck-onboarding/SKILL.md"
VERSION = "0.2.2"
IDENTITY = "springlabs-flightcheck@flightcheck"
PLUGIN_NAME = "springlabs-flightcheck"


def load_json(path):
    return json.loads(path.read_text())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tree_snapshot(root):
    return {
        path.relative_to(root).as_posix(): (digest(path.read_bytes()), path.stat().st_mode & 0o777)
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def assert_marketplace_identity(root):
    market = load_json(root / ".claude-plugin/marketplace.json")
    entry, = market["plugins"]
    source = root / entry["source"]
    manifest = load_json(source / ".claude-plugin/plugin.json")
    assert source.resolve() == (root / "plugins/claude/flightcheck").resolve()
    assert (market["name"], entry["name"], manifest["name"]) == ("flightcheck", PLUGIN_NAME, PLUGIN_NAME)
    assert market["version"] == manifest["version"] == VERSION
    assert "version" not in entry  # Let the plugin manifest own its version.
    assert (source / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()


def copy_marketplace(root):
    (root / ".claude-plugin").mkdir(parents=True)
    shutil.copy2(MARKET, root / ".claude-plugin/marketplace.json")
    shutil.copytree(PLUGIN, root / "plugins/claude/flightcheck")
    return root / "plugins/claude/flightcheck"


def test_manifest_marketplace(tmp_path):
    assert_marketplace_identity(ROOT)
    # The native validator accepts marketplace display metadata independently
    # of release policy. Catch a mismatched source identity in that policy.
    source = copy_marketplace(tmp_path / "mismatch")
    path = source / ".claude-plugin/plugin.json"
    manifest = load_json(path)
    manifest["version"] = "9.9.9"
    path.write_text(json.dumps(manifest))
    with pytest.raises(AssertionError):
        assert_marketplace_identity(tmp_path / "mismatch")


def test_package_version_and_license():
    manifest = load_json(PLUGIN / ".claude-plugin/plugin.json")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert manifest["version"] == project["version"] == VERSION
    assert manifest["name"] == PLUGIN_NAME
    assert manifest["displayName"] == "FlightCheck"
    assert manifest["icon"] == "./.claude-plugin/icon.png"
    assert manifest["license"] == project["license"] == "FSL-1.1-MIT"
    assert (PLUGIN / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    icon = (PLUGIN / manifest["icon"]).read_bytes()
    assert icon[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", icon[16:24]) == (512, 512)
    assert len(icon) < 2_000_000


def test_onboarding_contract():
    _, frontmatter, body = SKILL.read_text().split("---", 2)
    metadata = yaml.safe_load(frontmatter)
    assert metadata["name"] == SKILL.parent.name == "flightcheck-onboarding"
    assert metadata["disable-model-invocation"] is True
    assert "allowed-tools" not in metadata  # No plugin-supplied permission grant.
    assert f"precisely FlightCheck {VERSION}" in body
    assert body.index("/path/to/flightcheck --version") < body.index("/path/to/flightcheck inspect /path/to/project --json")
    assert "Stop before inspecting or changing the project" in body
    assert "If this session cannot access that terminal or checkout" in body
    assert "If the CLI is missing, cannot run, or reports any version other than 0.2.2" in body
    assert "Do not download code" in body
    assert "Apply only after the owner approves that exact plan" in body
    assert "Apply only after the owner approves that exact plan path and both digests" in body
    assert "Immediately before Apply, recheck the confirmed executable" in body
    assert "If the executable or either digest differs from the approved values" in body
    assert "Do not resolve it from PATH again at Apply time" in body
    assert "hashlib.sha256(data).hexdigest()" in body
    assert 'json.loads(data)["plan_sha256"]' in body
    assert "After explicit owner approval of the exact plan and both digests" in body
    assert "/path/to/flightcheck init /path/to/project --apply /private/install-preview.json" in body
    assert "/path/to/flightcheck upgrade apply /path/to/project --apply /private/upgrade-preview.json --confirm REVIEWED_PLAN_SHA256" in body
    assert "ready_for_client_probe" in body and "fresh project session" in body
    assert all(f"`{path.parent.name}`" in body for path in (ROOT / "workflow/skills").glob("*/SKILL.md"))


def test_no_duplicate_assets():
    manifest = load_json(PLUGIN / ".claude-plugin/plugin.json")
    entry, = load_json(MARKET)["plugins"]
    assert not ({"skills", "agents", "commands", "hooks", "mcpServers", "lspServers", "dependencies"} & manifest.keys())
    assert not ({"skills", "agents", "commands", "hooks", "mcpServers", "lspServers", "dependencies"} & entry.keys())
    assert {path.relative_to(PLUGIN).as_posix() for path in PLUGIN.rglob("*") if path.is_file()} == {
        ".claude-plugin/plugin.json", "LICENSE", "README.md", "PRIVACY.md", "MAINTAINERS.md",
        ".claude-plugin/icon.png", "skills/flightcheck-onboarding/SKILL.md",
    }
    assert not any(path.is_symlink() for path in PLUGIN.rglob("*"))
    canonical_names = {path.parent.name for path in (ROOT / "workflow/skills").glob("*/SKILL.md")}
    assert SKILL.parent.name not in canonical_names


def test_package_disclosures():
    manifest = load_json(PLUGIN / ".claude-plugin/plugin.json")
    assert manifest["supportUrl"] == "https://github.com/spring-labs-inc/FlightCheck/issues"
    assert manifest["privacyPolicyUrl"].endswith("/plugins/claude/flightcheck/PRIVACY.md")
    readme = (PLUGIN / "README.md").read_text()
    assert len(readme.split("## Three use cases")[1].split("## ")[0].split("\n\n")) >= 3
    assert all(case in readme for case in ("Prepare a new project", "Verify an existing project", "Review a project upgrade"))
    assert f"claude plugin install {IDENTITY}" in readme
    assert f"/{PLUGIN_NAME}:flightcheck-onboarding" in readme
    assert "The publisher operates no plugin data service" in (PLUGIN / "PRIVACY.md").read_text()
    maintainer = (PLUGIN / "MAINTAINERS.md").read_text()
    assert "Keep automatic publication disabled" in maintainer
    assert "separate publication approval" in maintainer
    assert "A blocked client or account remains an unqualified surface" in maintainer


def native_tool():
    tool = os.environ.get("FLIGHTCHECK_CLAUDE_TEST_CLI")
    if not tool:
        pytest.skip("Set FLIGHTCHECK_CLAUDE_TEST_CLI to the reviewed 0.2.2 executable for disposable native tests")
    assert Path(tool).is_absolute() and Path(tool).is_file()
    assert subprocess.check_output([tool, "--version"], text=True).strip() == f"flightcheck {VERSION}"
    return tool


def run(command, project, env, logs, name, expected=0):
    completed = subprocess.run([str(part) for part in command], cwd=project, env=env,
                               capture_output=True, text=True, timeout=60)
    (logs / f"{name}.stdout").write_text(completed.stdout)
    (logs / f"{name}.stderr").write_text(completed.stderr)
    (logs / f"{name}.exit").write_text(f"{completed.returncode}\n")
    if expected is not None:
        assert completed.returncode == expected, (name, completed.stdout, completed.stderr)
    return completed


def fixture_project(root):
    project = root / "project"
    project.mkdir(parents=True)
    logs = root / "logs"
    logs.mkdir()
    private = root / "evidence"
    private.mkdir(mode=0o700)
    claude = root / "claude-config"
    claude.mkdir(mode=0o700)
    test_home = root / "home"
    test_home.mkdir(mode=0o700)
    test_temp = root / "tmp"
    test_temp.mkdir(mode=0o700)
    env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TERM") if key in os.environ}
    env.update(HOME=str(test_home), TMPDIR=str(test_temp), CLAUDE_CONFIG_DIR=str(claude),
               FLIGHTCHECK_STATE_DIR=str(root / "private-state"),
               FLIGHTCHECK_INSTALLER_STATE_DIR=str(root / "installer-state"),
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")
    for name, content in {"AGENTS.md": "Owner policy: require explicit scope.\n",
                          "CLAUDE.md": "Owner policy: no provider writes.\n",
                          "sample.txt": "sample data only\n"}.items():
        (project / name).write_text(content)
    for index, command in enumerate((
        ("git", "init", "-q", "-b", "trunk"),
        ("git", "add", "."),
        ("git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Owner fixture"),
        ("git", "update-ref", "refs/remotes/origin/trunk", "HEAD"),
        ("git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk"),
    )):
        run(command, project, env, logs, f"git-{index}")
    config = root / "choices.json"
    config.write_text(json.dumps({"activation": "opt-in", "delivery": "No provider writes",
                                  "evidence_dir": str(private), "python": sys.executable,
                                  "default_branch": "trunk", "policy_reference": "Disposable owner policy",
                                  "checks": [{"name": "Whitespace", "command": ["git", "diff", "--check"], "phase": "cheap"}]}))
    return project, env, logs, config


def plan_and_apply(tool, root, project, env, logs, config):
    plan = root / "approved.json"
    run([tool, "init", project, "--agent", "claude", "--config", config, "--plan", plan, "--json"], project, env, logs, "preview")
    approved = {"plan": str(plan), "cli": tool, "plan_sha256": load_json(plan)["plan_sha256"], "file_sha256": digest(plan.read_bytes())}
    (logs / "approved-preview.json").write_text(json.dumps(approved, indent=2) + "\n")
    version = run([tool, "--version"], project, env, logs, "pre-apply-version")
    assert version.stdout.strip() == f"flightcheck {VERSION}"
    rechecked = {"plan": str(plan), "cli": tool, "plan_sha256": load_json(plan)["plan_sha256"], "file_sha256": digest(plan.read_bytes())}
    (logs / "pre-apply-recheck.json").write_text(json.dumps(rechecked, indent=2) + "\n")
    assert rechecked == approved
    run([tool, "init", project, "--apply", plan, "--json"], project, env, logs, "apply")
    report = json.loads(run([tool, "doctor", project, "--json"], project, env, logs, "doctor").stdout)
    assert report["status"] == "ready_for_client_probe"
    return report


def test_canonical_approved_setup(tmp_path):
    tool = native_tool()
    project, env, logs, config = fixture_project(tmp_path)
    plan = tmp_path / "stale.json"
    before = tree_snapshot(project)
    run([tool, "init", project, "--agent", "claude", "--config", config, "--plan", plan, "--json"], project, env, logs, "stale-preview")
    assert tree_snapshot(project) == before  # Preview and declined approval are read-only in the project.
    (project / "CLAUDE.md").write_text("Owner changed policy after preview.\n")
    after_edit = tree_snapshot(project)
    stale = run([tool, "init", project, "--apply", plan, "--json"], project, env, logs, "stale-apply", expected=None)
    assert stale.returncode != 0
    assert "stale" in json.loads(stale.stdout)["error"]
    assert tree_snapshot(project) == after_edit
    plan_and_apply(tool, tmp_path, project, env, logs, config)
    assert "Owner changed policy after preview." in (project / "CLAUDE.md").read_text()


def test_native_lifecycle(tmp_path):
    tool = native_tool()
    claude = shutil.which("claude")
    if not claude:
        pytest.skip("Native Claude Code executable is required for marketplace lifecycle qualification")
    project, env, logs, config = fixture_project(tmp_path)
    doctor_before = plan_and_apply(tool, tmp_path, project, env, logs, config)
    canonical_names = {path.parent.name for path in (ROOT / "workflow/skills").glob("*/SKILL.md")}
    assert {path.parent.name for path in (project / ".claude/skills").glob("*/SKILL.md")} == canonical_names
    assert {path.name for path in (project / ".claude/agents").glob("*.md")} == {
        "workflow-code-reviewer.md", "workflow-evidence-reviewer.md",
    }
    package = copy_marketplace(tmp_path / "marketplace")
    assert_marketplace_identity(tmp_path / "marketplace")
    evidence = tmp_path / "evidence"
    (evidence / "owner-note.txt").write_text("Retain disposable prior evidence.\n")
    private_state = tmp_path / "private-state"
    private_state.mkdir(mode=0o700, exist_ok=True)
    (private_state / "owner-note.txt").write_text("Retain disposable FlightCheck state.\n")
    cli_before = digest(Path(tool).read_bytes())
    project_before = tree_snapshot(project)
    evidence_before = tree_snapshot(evidence)
    installer_before = tree_snapshot(tmp_path / "installer-state")
    private_before = tree_snapshot(private_state)
    package_before = tree_snapshot(package)

    def assert_project_preserved():
        assert tree_snapshot(project) == project_before
        assert tree_snapshot(evidence) == evidence_before
        assert tree_snapshot(tmp_path / "installer-state") == installer_before
        assert tree_snapshot(private_state) == private_before
        assert digest(Path(tool).read_bytes()) == cli_before

    def assert_installed_package(record, version, name, expected):
        assert record["version"] == record["folderVersion"] == version
        assert Path(record["readFromFolder"]).resolve() == package.resolve()
        assert tree_snapshot(package) == expected
        cache = Path(record["installPath"])
        assert cache.is_absolute()
        assert cache.is_relative_to(Path(env["CLAUDE_CONFIG_DIR"]) / "plugins/cache")
        cache_manifest = cache / ".claude-plugin/plugin.json"
        if cache_manifest.is_file():
            assert cache_manifest.read_bytes() == (package / ".claude-plugin/plugin.json").read_bytes()
        observation = {"selector": record["id"], "version": version, "readFromFolder": str(package),
                       "installPath": str(cache), "cache_present": cache.exists(),
                       "loaded_source_files": tree_snapshot(package), "cache_files": tree_snapshot(cache)}
        (logs / f"package-{name}.json").write_text(json.dumps(observation, indent=2) + "\n")

    for name, command in (
        ("plugin-validate", ("plugin", "validate", "--strict", "--json", str(package))),
        ("market-validate", ("plugin", "validate", "--strict", "--json", str(tmp_path / "marketplace/.claude-plugin/marketplace.json"))),
        ("directory-validate", ("plugin", "validate", "--strict", "--profile", "directory", "--json", str(package))),
        ("market-add", ("plugin", "marketplace", "add", "--json", str(tmp_path / "marketplace"))),
        ("install", ("plugin", "install", "--json", IDENTITY)),
    ):
        run([claude, *command], project, env, logs, name)
        assert_project_preserved()
    installed = run([claude, "plugin", "list", "--json"], project, env, logs, "installed")
    record, = [row for row in json.loads(installed.stdout) if row["id"] == IDENTITY]
    assert record["enabled"] is True
    assert_installed_package(record, VERSION, "installed", package_before)
    expected_source = package_before
    details = run([claude, "plugin", "details", IDENTITY], project, env, logs, "details")
    assert "Skills (1)  flightcheck-onboarding" in details.stdout
    assert all(component in details.stdout for component in ("Agents (0)", "Hooks (0)", "MCP servers (0)", "LSP servers (0)"))
    for action, enabled in (("disable", False), ("enable", True), ("update", True), ("uninstall", None)):
        if action == "update":
            # A synthetic subsequent version in this disposable local catalog
            # exercises native refresh without changing the reviewed package.
            manifest_path = package / ".claude-plugin/plugin.json"
            manifest = load_json(manifest_path)
            manifest["version"] = "0.2.3"
            manifest_path.write_text(json.dumps(manifest))
            market_path = tmp_path / "marketplace/.claude-plugin/marketplace.json"
            market = load_json(market_path)
            market["version"] = "0.2.3"
            market_path.write_text(json.dumps(market))
            expected_source = tree_snapshot(package)
            assert {path for path in package_before if package_before[path] != expected_source[path]} == {".claude-plugin/plugin.json"}
        result = run([claude, "plugin", action, "--json", IDENTITY], project, env, logs, action)
        if action == "update":
            outcome = json.loads(result.stdout)
            assert outcome["updateOutcome"] == "updated"
            assert (outcome["oldVersion"], outcome["newVersion"]) == (VERSION, "0.2.3")
        listed = run([claude, "plugin", "list", "--json"], project, env, logs, f"list-{action}")
        rows = [row for row in json.loads(listed.stdout) if row["id"] == IDENTITY]
        if enabled is None:
            assert not rows
        else:
            assert len(rows) == 1 and rows[0]["enabled"] is enabled
            version = "0.2.3" if action == "update" else VERSION
            assert_installed_package(rows[0], version, action, expected_source)
        assert_project_preserved()
    listed_market = run([claude, "plugin", "marketplace", "list", "--json"], project, env, logs, "market-before-remove")
    catalog, = [row for row in json.loads(listed_market.stdout) if row["name"] == "flightcheck"]
    assert catalog["source"] == "directory"
    assert Path(catalog["path"]).resolve() == (tmp_path / "marketplace").resolve()
    run([claude, "plugin", "marketplace", "remove", "--json", "flightcheck"], project, env, logs, "market-remove")
    remaining_market = run([claude, "plugin", "marketplace", "list", "--json"], project, env, logs, "market-after-remove")
    assert all(row["name"] != "flightcheck" for row in json.loads(remaining_market.stdout))
    assert_project_preserved()
    version_after = run([tool, "--version"], project, env, logs, "tool-after-market-remove")
    assert version_after.stdout.strip() == f"flightcheck {VERSION}"
    doctor = json.loads(run([tool, "doctor", project, "--json"], project, env, logs, "doctor-after-uninstall").stdout)
    assert doctor["status"] == "ready_for_client_probe"
    assert doctor["distribution"] == doctor_before["distribution"]
    assert doctor["source"] == doctor_before["source"]


def test_onboarding_prerequisites():
    # The skill's actual response and command inventory remain native session evidence.
    pytest.skip("Static prerequisite instructions verified; actual missing/incompatible CLI responses require separate authenticated local Claude session")


def test_native_first_flight():
    # This cannot be reduced to file presence or shell smoke. The supported
    # manual native qualification in MAINTAINERS.md is a separate review gate.
    pytest.skip("Requires an authorized authenticated local Claude session, independent reviewer observation, rendered browser card and resume; complete the native qualification separately")
