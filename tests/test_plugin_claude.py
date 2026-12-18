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
import re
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
PRIOR_WHEEL_SHA256 = "4ed198aee9722e2b05395245d0b305fa05f3e8a9821821dea12b398327e3ff95"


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
    assert source.resolve() == (root / "plugins/claude/flightcheck").resolve(), "marketplace source mismatch"
    manifest = load_json(source / ".claude-plugin/plugin.json")
    assert market["name"] == "flightcheck", "marketplace name mismatch"
    assert entry["name"] == PLUGIN_NAME, "marketplace entry name mismatch"
    assert manifest["name"] == PLUGIN_NAME, "plugin manifest name mismatch"
    assert market["version"] == manifest["version"] == VERSION, "release version mismatch"
    assert "version" not in entry, "manifest must own plugin version"
    assert (source / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes(), "plugin license mismatch"


def assert_selector_identity(text):
    # Match complete selector tokens. The former technical ID is a suffix
    # of springlabs-flightcheck and must not pass a substring check.
    selectors = set(re.findall(r"(?<![\w-])[\w-]+@flightcheck\b", text))
    commands = set(re.findall(r"/[\w-]+:flightcheck-onboarding\b", text))
    assert selectors <= {IDENTITY}, "unexpected marketplace selector"
    assert commands <= {f"/{PLUGIN_NAME}:flightcheck-onboarding"}, "unexpected slash namespace"


def copy_marketplace(root):
    (root / ".claude-plugin").mkdir(parents=True)
    shutil.copy2(MARKET, root / ".claude-plugin/marketplace.json")
    shutil.copytree(PLUGIN, root / "plugins/claude/flightcheck")
    return root / "plugins/claude/flightcheck"


def test_manifest_marketplace(tmp_path):
    assert_marketplace_identity(ROOT)
    source = copy_marketplace(tmp_path / "mismatch")
    market_path = tmp_path / "mismatch/.claude-plugin/marketplace.json"
    manifest_path = source / ".claude-plugin/plugin.json"
    market_original = market_path.read_text()
    manifest_original = manifest_path.read_text()
    for market_fields, entry_fields, manifest_fields, expected in (
        ({}, {}, {"version": "9.9.9"}, "release version mismatch"),
        ({}, {"name": "flightcheck"}, {}, "marketplace entry name mismatch"),
        ({}, {"name": "flightcheck"}, {"name": "flightcheck"}, "marketplace entry name mismatch"),
        ({}, {}, {"name": "flightcheck"}, "plugin manifest name mismatch"),
        ({"name": "other"}, {}, {}, "marketplace name mismatch"),
        ({}, {"source": "./elsewhere"}, {}, "marketplace source mismatch"),
    ):
        market = json.loads(market_original)
        market.update(market_fields)
        market["plugins"][0].update(entry_fields)
        manifest = json.loads(manifest_original)
        manifest.update(manifest_fields)
        market_path.write_text(json.dumps(market))
        manifest_path.write_text(json.dumps(manifest))
        with pytest.raises(AssertionError, match=expected):
            assert_marketplace_identity(tmp_path / "mismatch")
    market_path.write_text(market_original)
    manifest_path.write_text(manifest_original)
    (source / "LICENSE").write_text("synthetic incompatible license")
    with pytest.raises(AssertionError, match="plugin license mismatch"):
        assert_marketplace_identity(tmp_path / "mismatch")

    for file in (PLUGIN / "README.md", PLUGIN / "MAINTAINERS.md", SKILL):
        document = file.read_text()
        assert_selector_identity(document)
        with pytest.raises(AssertionError, match="unexpected marketplace selector"):
            assert_selector_identity(document + "\nclaude plugin install flightcheck@flightcheck\n")
        with pytest.raises(AssertionError, match="unexpected slash namespace"):
            assert_selector_identity(document + "\n/flightcheck:flightcheck-onboarding\n")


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


def test_contributor_collection_prerequisites():
    assert "Python 3.11+ development environment" in (ROOT / "CONTRIBUTING.md").read_text()
    requirements = (ROOT / "requirements.dev.txt").read_text().splitlines()
    assert any(requirement == f"PyYAML=={yaml.__version__}" for requirement in requirements)
    assert sys.version_info >= (3, 11)
    assert tomllib.loads('ready = true')["ready"] is True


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
    assert "Apply only after the owner approves that exact plan path and both digests" in body
    assert "Immediately before Apply, recheck the confirmed executable" in body
    assert "If the executable or either digest differs from the approved values" in body
    assert "Do not resolve it from PATH again at Apply time" in body
    assert "hashlib.sha256(data).hexdigest()" in body
    assert 'json.loads(data)["plan_sha256"]' in body
    assert "After explicit owner approval of the exact plan path and both digests" in body
    assert "If the executable path, plan path, or either digest differs" in body
    assert "symbolic placeholder for an owner-controlled writable directory" in body
    assert "/path/to/flightcheck init /path/to/project --apply /path/to/private-dir/install-preview.json" in body
    assert "/path/to/flightcheck upgrade apply /path/to/project --apply /path/to/private-dir/upgrade-preview.json --confirm REVIEWED_PLAN_SHA256" in body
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


def checkout_association(project, env):
    commands = (
        ("rev-parse", "HEAD", "--show-toplevel", "--git-common-dir"),
        ("symbolic-ref", "HEAD"),
        ("symbolic-ref", "refs/remotes/origin/HEAD"),
        ("for-each-ref", "--format=%(refname) %(objectname)"),
        ("config", "--local", "--list"),
        ("worktree", "list", "--porcelain"),
    )
    return {" ".join(command): subprocess.check_output(
        ["git", "--no-optional-locks", *command], cwd=project, env=env, text=True
    ) for command in commands}


def protected_snapshot(project, env, root):
    paths = (project, Path(env["FLIGHTCHECK_STATE_DIR"]), Path(env["FLIGHTCHECK_INSTALLER_STATE_DIR"]), root / "evidence")
    return {"trees": {str(path): (path.exists(), tree_snapshot(path)) for path in paths},
            "checkout": checkout_association(project, env)}


def approval_record(tool, plan):
    data = plan.read_bytes()
    return {"plan": str(plan.absolute()), "cli": str(Path(tool).absolute()),
            "plan_sha256": json.loads(data)["plan_sha256"], "file_sha256": digest(data)}


def assert_approval_unchanged(approved, tool, plan, project, env, logs, label):
    # A test driver for the skill's documented human consent procedure, not
    # an executable plugin permission mechanism. Native model behavior is a
    # separately observed witness.
    current = approval_record(tool, plan)
    (logs / f"{label}-recheck.json").write_text(json.dumps(current, indent=2) + "\n")
    assert current["cli"] == approved["cli"], "approved executable path changed"
    assert current["plan"] == approved["plan"], "approved plan path changed"
    version = run([tool, "--version"], project, env, logs, f"{label}-version")
    assert version.stdout.strip() == f"flightcheck {VERSION}", "approved executable version changed"
    assert current["plan_sha256"] == approved["plan_sha256"], "approved plan digest changed"
    assert current["file_sha256"] == approved["file_sha256"], "approved plan bytes changed"


def approved_init(tool, plan, approved, project, env, logs, label):
    assert_approval_unchanged(approved, tool, plan, project, env, logs, label)
    run([tool, "init", project, "--apply", plan, "--json"], project, env, logs, f"{label}-apply")


def plan_and_apply(tool, root, project, env, logs, config):
    plan = root / "approved.json"
    run([tool, "init", project, "--agent", "claude", "--config", config, "--plan", plan, "--json"], project, env, logs, "preview")
    approved = approval_record(tool, plan)
    (logs / "approved-preview.json").write_text(json.dumps(approved, indent=2) + "\n")
    approved_init(tool, plan, approved, project, env, logs, "reviewed")
    report = json.loads(run([tool, "doctor", project, "--json"], project, env, logs, "doctor").stdout)
    assert report["status"] == "ready_for_client_probe"
    return report


def test_canonical_approved_setup(tmp_path):
    tool = native_tool()
    project, env, logs, config = fixture_project(tmp_path)
    plan = tmp_path / "stale.json"
    before = protected_snapshot(project, env, tmp_path)
    run([tool, "init", project, "--agent", "claude", "--config", config, "--plan", plan, "--json"], project, env, logs, "stale-preview")
    assert protected_snapshot(project, env, tmp_path) == before
    (logs / "declined.json").write_text(json.dumps({"approved": False, "plan": str(plan)}) + "\n")
    assert protected_snapshot(project, env, tmp_path) == before
    approved = approval_record(tool, plan)
    raw = plan.read_bytes()
    document = json.loads(raw)
    plan.write_text(json.dumps(document, separators=(",", ":")))
    assert load_json(plan)["plan_sha256"] == approved["plan_sha256"]
    with pytest.raises(AssertionError, match="approved plan bytes changed"):
        approved_init(tool, plan, approved, project, env, logs, "reserialized")
    assert not (logs / "reserialized-apply.exit").exists()
    assert protected_snapshot(project, env, tmp_path) == before

    document["operations"][0]["after"] = "0" * 64
    plan.write_text(json.dumps(document))
    with pytest.raises(AssertionError, match="approved plan bytes changed"):
        approved_init(tool, plan, approved, project, env, logs, "tampered")
    assert not (logs / "tampered-apply.exit").exists()
    assert protected_snapshot(project, env, tmp_path) == before
    refused = run([tool, "init", project, "--apply", plan, "--json"], project, env, logs, "direct-tampered-apply", expected=None)
    assert refused.returncode != 0 and "digest" in json.loads(refused.stdout)["error"].lower()
    assert protected_snapshot(project, env, tmp_path) == before

    plan.write_bytes(raw)
    other_plan = tmp_path / "substituted-plan.json"
    other_plan.write_bytes(raw)
    with pytest.raises(AssertionError, match="approved plan path changed"):
        approved_init(tool, other_plan, approved, project, env, logs, "other-plan")
    assert not (logs / "other-plan-apply.exit").exists()
    assert protected_snapshot(project, env, tmp_path) == before
    other_tool = tmp_path / "other-flightcheck"
    shutil.copy2(tool, other_tool)
    assert run([other_tool, "--version"], project, env, logs, "other-tool-version").stdout.strip() == f"flightcheck {VERSION}"
    with pytest.raises(AssertionError, match="approved executable path changed"):
        approved_init(str(other_tool), plan, approved, project, env, logs, "other-tool")
    assert not (logs / "other-tool-apply.exit").exists()
    assert protected_snapshot(project, env, tmp_path) == before

    (project / "CLAUDE.md").write_text("Owner changed policy after preview.\n")
    after_edit = protected_snapshot(project, env, tmp_path)
    stale = run([tool, "init", project, "--apply", plan, "--json"], project, env, logs, "stale-apply", expected=None)
    assert stale.returncode != 0
    assert "stale" in json.loads(stale.stdout)["error"]
    after_stale = protected_snapshot(project, env, tmp_path)
    # CLI 0.2.2 checks drift while holding its cooperating transaction lock.
    # On the first Apply this can create only an empty, private lock file;
    # all project, checkout, evidence, and other state must be identical.
    installer = str(Path(env["FLIGHTCHECK_INSTALLER_STATE_DIR"]))
    if not after_edit["trees"][installer][0]:
        created = after_stale["trees"][installer][1]
        assert len(created) == 1
        name, identity = next(iter(created.items()))
        assert re.fullmatch(r"[0-9a-f]{24}/lock", name)
        assert identity == (digest(b""), 0o600)
        after_edit["trees"][installer] = (True, created)
    assert after_stale == after_edit
    plan_and_apply(tool, tmp_path, project, env, logs, config)
    assert "Owner changed policy after preview." in (project / "CLAUDE.md").read_text()


def test_upgrade_denied_plan(tmp_path):
    tool = native_tool()
    release = os.environ.get("ISSUE193_RELEASE_WHEEL")
    if not release:
        pytest.skip("Set ISSUE193_RELEASE_WHEEL to the exact published 0.2.0 wheel for the upgrade witness")
    wheel = Path(release).resolve(strict=True)
    assert digest(wheel.read_bytes()) == PRIOR_WHEEL_SHA256
    project, env, logs, config = fixture_project(tmp_path)
    env.update(PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    prior = tmp_path / "prior-tool"
    run([sys.executable, "-B", "-m", "venv", prior], project, env, logs, "prior-venv")
    run([prior / "bin/python", "-B", "-m", "pip", "install", "--no-deps", wheel], project, env, logs, "prior-install")
    previous = prior / "bin/flightcheck"
    assert run([previous, "--version"], project, env, logs, "prior-version").stdout.strip() == "flightcheck 0.2.0"
    setup_plan = tmp_path / "prior-setup.json"
    run([previous, "init", project, "--agent", "claude", "--config", config, "--plan", setup_plan, "--json"], project, env, logs, "prior-preview")
    run([previous, "init", project, "--apply", setup_plan, "--json"], project, env, logs, "prior-apply")
    plan = tmp_path / "upgrade-plan.json"
    before = protected_snapshot(project, env, tmp_path)
    preview = run([tool, "upgrade", "preview", project, "--plan", plan, "--json"], project, env, logs, "upgrade-preview")
    assert not json.loads(preview.stdout)["conflicts"]
    assert protected_snapshot(project, env, tmp_path) == before
    (logs / "upgrade-declined.json").write_text(json.dumps({"approved": False, "plan": str(plan)}) + "\n")
    assert protected_snapshot(project, env, tmp_path) == before
    original = approval_record(tool, plan)
    with (project / "CLAUDE.md").open("a") as instructions:
        instructions.write("\nRetain this subsequent owner note.\n")
    after_edit = protected_snapshot(project, env, tmp_path)
    refused = run([tool, "upgrade", "apply", project, "--apply", plan, "--confirm", original["plan_sha256"], "--json"], project, env, logs, "stale-upgrade-apply", expected=None)
    assert refused.returncode != 0 and "stale" in json.loads(refused.stdout)["error"].lower()
    assert protected_snapshot(project, env, tmp_path) == after_edit
    plan = tmp_path / "fresh-upgrade-plan.json"
    run([tool, "upgrade", "preview", project, "--plan", plan, "--json"], project, env, logs, "fresh-upgrade-preview")
    fresh = approval_record(tool, plan)
    assert fresh["plan_sha256"] != original["plan_sha256"]
    assert_approval_unchanged(fresh, tool, plan, project, env, logs, "fresh-upgrade")
    run([tool, "upgrade", "apply", project, "--apply", plan, "--confirm", fresh["plan_sha256"], "--json"], project, env, logs, "fresh-upgrade-apply")
    report = json.loads(run([tool, "doctor", project, "--json"], project, env, logs, "upgrade-doctor").stdout)
    assert report["status"] == "ready_for_client_probe"
    assert "Retain this subsequent owner note." in (project / "CLAUDE.md").read_text()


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
    preserved_before = protected_snapshot(project, env, tmp_path)
    package_before = tree_snapshot(package)

    def assert_project_preserved():
        assert protected_snapshot(project, env, tmp_path) == preserved_before
        assert {path.parent.name for path in (project / ".claude/skills").glob("*/SKILL.md")} == canonical_names
        assert {path.name for path in (project / ".claude/agents").glob("*.md")} == {
            "workflow-code-reviewer.md", "workflow-evidence-reviewer.md",
        }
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
    def assert_native_inventory(label):
        details = run([claude, "plugin", "details", IDENTITY], project, env, logs, label)
        assert "Skills (1)  flightcheck-onboarding" in details.stdout
        assert all(component in details.stdout for component in ("Agents (0)", "Hooks (0)", "MCP servers (0)", "LSP servers (0)"))

    assert_native_inventory("details")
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
            if enabled:
                assert_native_inventory(f"details-{action}")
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


def test_onboarding_prerequisites(tmp_path):
    # Deterministic prerequisite/skill-contract witness. The separately
    # recorded authenticated session proves the model's actual routing.
    project, env, logs, _ = fixture_project(tmp_path)
    before = protected_snapshot(project, env, tmp_path)
    isolated_bin = tmp_path / "isolated-bin"
    isolated_bin.mkdir()
    assert shutil.which("flightcheck", path=str(isolated_bin)) is None
    incompatible = isolated_bin / "flightcheck"
    incompatible.write_text("#!/bin/sh\nprintf 'flightcheck 0.1.0\\n'\n")
    incompatible.chmod(0o700)
    resolved = shutil.which("flightcheck", path=str(isolated_bin))
    assert resolved == str(incompatible)
    version = run([resolved, "--version"], project, env, logs, "incompatible-version")
    assert version.stdout.strip() != f"flightcheck {VERSION}"
    body = SKILL.read_text().split("---", 2)[2]
    assert "CLI is missing, cannot run, or reports any version other than 0.2.2" in body
    assert "normal-terminal installation or version reconciliation instructions" in body
    assert body.index("Stop before inspecting or changing the project") < body.index("## Inspect or verify")
    assert "Do not download code" in body
    assert protected_snapshot(project, env, tmp_path) == before


def test_native_first_flight():
    # This cannot be reduced to file presence or shell smoke. The supported
    # manual native qualification in MAINTAINERS.md is a separate review gate.
    pytest.skip("Requires an authorized authenticated local Claude session, independent reviewer observation, rendered browser card and resume; complete the native qualification separately")
