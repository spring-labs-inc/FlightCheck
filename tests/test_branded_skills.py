"""#135/#140 witnesses: branded skill install, update, recovery, audit context and package.

Every test exercises public installer/audit/package behavior in disposable
repositories and a disposable HOME. FLIGHTCHECK_PRODUCT_ROOT selects the product
under test; FLIGHTCHECK_ORIGINAL_ROOT selects the pre-#135 product used to create
existing installations (otherwise it is archived from the pinned base commit).
"""
import atexit
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import yaml

PRODUCT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
BASE_REVISION = "d7e7c7db3b938c1eae43ff789ee31b50f53f6926"
README_SKILLS = ("flightcheck", "flightcheck-audit", "flightcheck-init", "flightcheck-card")
INSTALLED_SKILLS = (*README_SKILLS, "flightcheck-benchmark")
EXPLICIT_ONLY = ("flightcheck-audit", "flightcheck-init", "flightcheck-card")
LEGACY = "develop-change"
CLIENT_ROOTS = {"codex": ".agents/skills", "claude": ".claude/skills"}
INSTRUCTIONS = {"codex": ("AGENTS.md", "$flightcheck"), "claude": ("CLAUDE.md", "/flightcheck")}
SKILL_FILES = {"SKILL.md", "agents/openai.yaml"}
# Text that would make a setup/audit skill start or report a development flight.
FLIGHT_ENTRY = ("reply.py", "handoff.py", "capture_check.py", "status-sync", "status_sync",
                "lifecycle launch", "## Installed status card")
OWNER_AGENTS = b"# Local model policy\n\nKeep this exact owner text.\n"
OWNER_CLAUDE = b"# Claude policy\n\nThis file has independent instructions.\n"
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache"}
_ORIGINAL = []
_LOADED = []


PUBLIC_UPGRADE_FAULT_DRIVER = r"""import json, os, runpy, sys
from pathlib import Path
sys.dont_write_bytecode = True
installer, project, choices, boundary, retired_name, marker_name = sys.argv[1:]
project = Path(project)
retired = project / retired_name
marker = Path(marker_name)
def observed(value):
    with marker.open('w') as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
if boundary == 'first-legacy-unlink':
    original_unlink = Path.unlink
    def unlink_then_crash(path, *args, **kwargs):
        result = original_unlink(path, *args, **kwargs)
        if path == retired:
            observed({'boundary': boundary, 'retired': retired_name, 'absent': not path.exists()})
            os._exit(17)
        return result
    Path.unlink = unlink_then_crash
elif boundary == 'verification-after-retirement':
    def fail_verification(frame, event, arg):
        if event == 'call' and frame.f_code.co_name == 'verify' and Path(frame.f_code.co_filename) == Path(installer):
            retired_roots = [project / '.agents/skills/develop-change', project / '.claude/skills/develop-change']
            observed({'boundary': boundary, 'all_retired': all(not folder.exists() for folder in retired_roots)})
            sys.setprofile(None)
            raise ValueError('Injected public-source verification failure after retirement')
    sys.setprofile(fail_verification)
else:
    raise AssertionError('Unknown fixture boundary')
sys.argv = [installer, 'apply', '--target', str(project), '--agent', 'both', '--config', choices]
runpy.run_path(installer, run_name='__main__')
"""

def sha(data):
    return hashlib.sha256(data).hexdigest()


def original_root():
    if _ORIGINAL:
        return _ORIGINAL[0]
    configured = os.environ.get("FLIGHTCHECK_ORIGINAL_ROOT")
    if configured:
        root = Path(configured).resolve()
        if not (root / "setup/install.py").is_file():
            raise RuntimeError("FLIGHTCHECK_ORIGINAL_ROOT is not the original product: " + str(root))
    else:
        archive = subprocess.run(["git", "-C", str(PRODUCT), "archive", "--format=tar", BASE_REVISION],
                                 capture_output=True)
        if archive.returncode:
            raise unittest.SkipTest("Original product " + BASE_REVISION + " is unavailable")
        root = Path(tempfile.mkdtemp(prefix="fc135-original-")).resolve()
        atexit.register(shutil.rmtree, root, True)
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as stream:
            stream.extractall(root, filter="data")
    _ORIGINAL.append(root)
    return root


def load_module(path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("fc135_module_" + str(len(_LOADED)), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _LOADED.append(module)
    return module


def product_package():
    """The product's own terminal CLI package, never another copy on sys.path."""
    source = str(PRODUCT / "src")
    if source not in sys.path:
        sys.path.insert(0, source)
    from flightcheck_cli import cli, transaction
    for module in (cli, transaction):
        if PRODUCT not in Path(module.__file__).resolve().parents:
            raise RuntimeError("flightcheck_cli was imported from outside the product: " + module.__file__)
    return cli, transaction


def product_scripts_module(name):
    scripts = str(PRODUCT / "workflow/scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    module = __import__(name)
    if PRODUCT not in Path(module.__file__).resolve().parents:
        raise RuntimeError(name + " was imported from outside the product: " + module.__file__)
    return module


def product_files(root):
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if name == ".git" or name.endswith(".pyc") or name == ".DS_Store":
                continue
            yield Path(folder) / name


def frontmatter(path):
    text = path.read_text()
    if not text.startswith("---\n"):
        raise AssertionError("Missing frontmatter: " + str(path))
    end = text.index("\n---", 4)
    value = yaml.safe_load(text[4:end])
    if not isinstance(value, dict):
        raise AssertionError("Frontmatter is not a mapping: " + str(path))
    return value


def body(path):
    text = path.read_text()
    return text[text.index("\n---", 4) + 4:]


def codex_policy(folder):
    value = yaml.safe_load((folder / "agents/openai.yaml").read_text())
    return value["policy"]["allow_implicit_invocation"]


def code_text(text):
    blocks = re.findall(r"```[^\n]*\n(.*?)```", text, re.S)
    spans = re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.S))
    return "\n".join(blocks + spans)


def link_targets(path, root):
    targets = set()
    for target in re.findall(r"\]\(([^)\s]+)\)", path.read_text()):
        if re.match(r"[a-z]+:", target) or target.startswith("#"):
            continue
        resolved = os.path.normpath(path.parent / target.split("#", 1)[0])
        targets.add(Path(resolved).relative_to(root).as_posix())
    return targets


def cli_commands(product):
    text = (product / "src/flightcheck_cli/cli.py").read_text()
    choices = re.search(r'add_argument\("command", choices=\(([^)]*)\)\)', text)
    return set(re.findall(r'"([a-z-]+)"', choices.group(1))) | set(re.findall(r'argv\[0\] == "([a-z-]+)"', text))


def skill_dirs(base):
    return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.is_dir() else []


def managed_block(path):
    text = path.read_text()
    start, end = text.index("<!-- FlightCheck:begin -->"), text.index("<!-- FlightCheck:end -->")
    return text[start:end]


class Fixture(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="fc135-")
        self.addCleanup(temporary.cleanup)
        self.area = Path(temporary.name).resolve()
        for name in ("home", "xdg-state", "xdg-config", "state", "installer-state", "audit-report-output"):
            (self.area / name).mkdir(mode=0o700)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "FLIGHTCHECK_REGISTRY", "FLIGHTCHECK_FLIGHT")}
        self.env.update(HOME=str(self.area / "home"), XDG_STATE_HOME=str(self.area / "xdg-state"),
                        XDG_CONFIG_HOME=str(self.area / "xdg-config"), FLIGHTCHECK_STATE_DIR=str(self.area / "state"),
                        FLIGHTCHECK_INSTALLER_STATE_DIR=str(self.area / "installer-state"),
                        TMPDIR=str(self.area / "audit-report-output"),
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                        GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                        GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid",
                        PYTHONDONTWRITEBYTECODE="1")

    def git(self, root, *args):
        return subprocess.check_output(["git", "-C", str(root), *args], env=self.env, text=True).strip()

    def source(self, product, name):
        """A clean pinned source checkout containing the product's manifest inventory."""
        root = self.area / name
        manifest = json.loads((product / "setup/manifest.json").read_text())
        for relative in sorted({row[0] for row in manifest["files"]} | {"setup/install.py", "setup/manifest.json"}):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(product / relative, path)
        self.git(root, "init", "-q", "-b", "trunk")
        self.git(root, "add", ".")
        self.git(root, "commit", "-qm", "Pinned fixture source")
        return root

    def renamed_source(self, product, name):
        """Synthetic source INPUT, identical for original and current engines (not an original product definition).

        Desired assets are the retained original manifest and canonical skill with only the skill path/frontmatter
        name renamed develop-change -> flightcheck, so the old adapter path is no longer desired. Every other
        file, including setup/install.py (the engine under test), is the product's own bytes.
        """
        original = original_root()
        old_dir, new_dir = "/" + LEGACY + "/", "/flightcheck/"
        rows = [[row[0].replace(old_dir, new_dir), row[1].replace(old_dir, new_dir), row[2]]
                for row in json.loads((original / "setup/manifest.json").read_text())["files"]]
        root = self.area / name
        for source_name in sorted({row[0] for row in rows} | {"setup/install.py"}):
            path = root / source_name
            path.parent.mkdir(parents=True, exist_ok=True)
            if source_name.startswith("workflow/skills/flightcheck/"):
                data = (original / source_name.replace(new_dir, old_dir)).read_bytes()
                data = data.replace(b"name: " + LEGACY.encode() + b"\n", b"name: flightcheck\n", 1)
            else:
                data = (product / source_name).read_bytes()
            path.write_bytes(data)
        (root / "setup/manifest.json").write_text(json.dumps({"schema": 1, "files": rows}, indent=2) + "\n")
        self.git(root, "init", "-q", "-b", "trunk")
        self.git(root, "add", ".")
        self.git(root, "commit", "-qm", "Synthetic renamed-skill source input")
        return root

    def project(self, name="project", origin=None):
        root = self.area / name
        root.mkdir()
        self.git(root, "init", "-q", "-b", "trunk")
        (root / "AGENTS.md").write_bytes(OWNER_AGENTS)
        (root / "CLAUDE.md").write_bytes(OWNER_CLAUDE)
        self.git(root, "add", ".")
        self.git(root, "commit", "-qm", "Existing project")
        self.git(root, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        if origin:
            self.git(root, "remote", "add", "origin", origin)
        return root

    def choices(self, **changes):
        value = {"evidence_dir": str(self.area / "evidence"), "python": sys.executable,
                 "nit_tracker": "Fixture tracker; permission required",
                 "policy_reference": "Fixture owner's setup decision",
                 "checks": [{"name": "Fixture check", "command": [sys.executable, "-B", "-c", "pass"], "phase": "cheap"}]}
        value.update(changes)
        path = self.area / ("choices-" + sha(json.dumps(value, sort_keys=True).encode())[:12] + ".json")
        path.write_text(json.dumps(value))
        return path

    def run_installer(self, source, command, project, agent, choices):
        result = subprocess.run([sys.executable, "-B", str(source / "setup/install.py"), command, "--target", str(project),
                                 "--agent", agent, "--config", str(choices)],
                                capture_output=True, text=True, env=self.env, timeout=120)
        try:
            value = json.loads(result.stdout)
        except ValueError:
            value = {"unparsed": result.stdout + result.stderr}
        return result.returncode, value

    def install(self, source, project, agent="both", choices=None, command="apply"):
        code, value = self.run_installer(source, command, project, agent, choices or self.choices())
        self.assertEqual(code, 0, value)
        self.assertEqual(value["status"], "planned" if command == "plan" else "ready_for_client_probe", value)
        return value

    def original_install(self, agent="both", **changes):
        choices = self.choices(**changes)
        project = self.project()
        self.install(self.source(original_root(), "original-source"), project, agent, choices)
        for client, base in CLIENT_ROOTS.items():
            if agent in (client, "both"):
                self.assertTrue((project / base / LEGACY / "SKILL.md").is_file(), "fixture needs the old adapter")
        return project, choices

    def tree(self, root, include_git=False):
        result = {}
        for path in sorted(Path(root).rglob("*")):
            relative = path.relative_to(root)
            if not include_git and ".git" in relative.parts:
                continue
            mode = stat.S_IMODE(path.lstat().st_mode)
            if path.is_symlink():
                result[relative.as_posix()] = ("link", os.readlink(path))
            elif path.is_file():
                result[relative.as_posix()] = ("file", mode, sha(path.read_bytes()))
            else:
                result[relative.as_posix()] = ("dir", mode)
        return result

    def state(self, project):
        return json.loads((project / ".flightcheck/installation.json").read_text())


class RenameAndRenderTests(Fixture):
    def assert_proportional_guidance(self, project, clients):
        guide = project / ".flightcheck/docs/development-workflow.md"
        guide_text = guide.read_text()
        section = re.search(r"^## Select proportional checks\n(.*?)(?=^## |\Z)", guide_text, re.M | re.S)
        with self.subTest(guidance="selection section"):
            self.assertIsNotNone(section, "fresh adopters receive the default Plan selection rule")
        # Keep checking each obligation when the original lacks the new section.
        # Existing overlapping instructions remain genuine positive controls.
        selection = section.group(1) if section else guide_text
        clauses = {
            "Plan discovers native commands": r"during Plan.{0,180}(?:discover|identify).{0,100}native.{0,40}commands",
            "Plan traces callers and dependencies": r"callers.{0,100}dependencies",
            "Plan discovers mandatory policy": r"mandatory.{0,60}(?:policy|checks)",
            "isolated fast coverage": r"fast.{0,100}isolated",
            "known callers get affected integration": r"affected integration.{0,180}(?:callers|integrations)",
            "record command scope and reason": r"commands?.{0,80}scope.{0,80}(?:reason|rationale)",
            "use existing gate definitions": r"existing gate definitions",
            "ordinary owner need not name a tier": r"owner.{0,100}(?:not|without).{0,60}name.{0,60}(?:tier|vocabulary)",
            "comprehensive broad shared transitive uncertainty": r"require comprehensive.{0,180}broad.{0,80}shared.{0,80}transitive.{0,80}uncertain",
            "comprehensive release or explicit requirement": r"require comprehensive.{0,300}release.{0,120}(?:explicit|project requirement)",
            "mandatory and frozen checks survive selection": r"(?:honor|preserve|keep).{0,60}mandatory.{0,100}frozen",
            "subset is not a full pass": r"(?:subset|selected checks).{0,100}not.{0,80}(?:full|comprehensive)",
            "repair uses existing planner and recorder": r"repair.{0,180}planner.{0,80}recorder",
            "reuse binds effective inputs": r"unchanged.{0,100}effective inputs",
            "renew affected evidence": r"(?:renew|refresh).{0,80}affected.{0,60}(?:proof|evidence)",
            "preserve failures": r"(?:preserve|retain).{0,100}(?:material )?failures",
            "current candidate and independent final review": r"current[ -]candidate.{0,180}independent final review",
            "never narrow inputs for reuse": r"(?:do not|never).{0,60}narrow.{0,100}(?:effective inputs|fingerprints)",
            "fresh updated instructions are default": r"fresh.{0,100}(?:updated|new).{0,120}default",
            "pinned instructions await supported update": r"pinned.{0,100}retain.{0,100}instructions.{0,140}supported update",
            "commands belong to adopting project": r"(?:adopting|own|this) project.{0,100}(?:native )?(?:check )?commands",
        }
        for requirement, pattern in clauses.items():
            with self.subTest(guidance=requirement):
                self.assertRegex(selection, re.compile(pattern, re.I | re.S))
        with self.subTest(guidance="no contributor commands imposed"):
            self.assertNotRegex(selection, r"(?:pytest|python[^\n]*)[^\n]*tests/test_")

        def resolve_guidance(origin, target):
            relative, _, anchor = target.partition("#")
            resolved = (origin.parent / relative).resolve() if relative else origin.resolve()
            self.assertTrue(resolved.is_relative_to(project.resolve()), target)
            self.assertTrue(resolved.is_file(), target)
            if anchor:
                headings = re.findall(r"^#{1,6}\s+(.+?)\s*#*\s*$", resolved.read_text(), re.M)
                anchors = {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in headings}
                self.assertIn(anchor, anchors, target)
            return resolved

        for client in clients:
            skill = project / CLIENT_ROOTS[client] / "flightcheck/SKILL.md"
            targets = [target for target in re.findall(r"\]\(([^)\s]+)\)", skill.read_text())
                       if "development-workflow.md" in target]
            with self.subTest(client=client, guidance="Plan links to governing selection section"):
                self.assertTrue(any(target.endswith("#select-proportional-checks") for target in targets))
            for target in targets:
                with self.subTest(client=client, guidance="installed workflow link", target=target):
                    self.assertEqual(resolve_guidance(skill, target), guide.resolve())
            instructions, _ = INSTRUCTIONS[client]
            block = managed_block(project / instructions)
            with self.subTest(client=client, guidance="root entry reaches same guide"):
                self.assertIn(".flightcheck/docs/development-workflow.md", block)
                self.assertEqual(resolve_guidance(project / instructions, ".flightcheck/docs/development-workflow.md"), guide.resolve())
                owner = OWNER_AGENTS if client == "codex" else OWNER_CLAUDE
                self.assertTrue((project / instructions).read_bytes().startswith(owner))
        if section:
            for target in re.findall(r"\]\(([^)\s]+)\)", selection):
                if not re.match(r"[a-z]+:", target):
                    with self.subTest(guidance="selection section link", target=target):
                        resolve_guidance(guide, target)

    def assert_fresh(self, agent):
        project = self.project()
        self.install(self.source(PRODUCT, "current-source"), project, agent)
        clients = ("codex", "claude") if agent == "both" else (agent,)
        for client, base in CLIENT_ROOTS.items():
            folder = project / base
            if client not in clients:
                self.assertFalse(folder.exists(), client + " adapters must not be installed for " + agent)
                continue
            self.assertEqual(skill_dirs(folder), sorted(INSTALLED_SKILLS))
            for name in INSTALLED_SKILLS:
                self.assertEqual(frontmatter(folder / name / "SKILL.md").get("name"), name)
            for path in folder.rglob("*"):
                self.assertNotIn(LEGACY, path.relative_to(project).as_posix())
                if path.is_file():
                    self.assertNotIn(LEGACY.encode(), path.read_bytes(), path)
            instructions, entry = INSTRUCTIONS[client]
            block = managed_block(project / instructions)
            self.assertRegex(block, re.escape(entry) + r"(?![\w-])")
            self.assertNotIn(LEGACY, block)
        self.assertEqual([name for name in self.state(project)["files"] if LEGACY in name], [])
        self.assert_proportional_guidance(project, clients)

    def test_a1_fresh_install_codex(self):
        self.assert_fresh("codex")

    def test_a1_fresh_install_claude(self):
        self.assert_fresh("claude")

    def test_a1_fresh_install_both(self):
        self.assert_fresh("both")

    def test_a2_single_canonical_workflow(self):
        project = self.project()
        self.install(self.source(PRODUCT, "current-source"), project)
        files = self.state(project)["files"]
        for relative in ("SKILL.md", "references/task-status.md"):
            sources = {files[base + "/flightcheck/" + relative]["source"] for base in CLIENT_ROOTS.values()}
            self.assertEqual(sources, {"workflow/skills/flightcheck/" + relative})
        codex, claude = (project / base / "flightcheck" for base in CLIENT_ROOTS.values())
        self.assertEqual(body(codex / "SKILL.md"), body(claude / "SKILL.md"))
        self.assertIn("flightcheck start #42", (PRODUCT / "README.md").read_text())
        for folder in (codex, claude):
            self.assertEqual(frontmatter(folder / "SKILL.md")["description"],
                             "start a flight — e.g. flightcheck issue #42")
        self.assertEqual((codex / "references/task-status.md").read_bytes(), (claude / "references/task-status.md").read_bytes())
        self.assertFalse((PRODUCT / "workflow/skills" / LEGACY).exists(), "no legacy canonical skill remains")
        original = original_root()
        before = {target.replace("workflow/skills/" + LEGACY + "/", "workflow/skills/flightcheck/")
                  for target in link_targets(original / "workflow/skills" / LEGACY / "SKILL.md", original)}
        current = link_targets(PRODUCT / "workflow/skills/flightcheck/SKILL.md", PRODUCT)
        self.assertEqual(before - current, set(), "the renamed skill must delegate to the same authoritative workflow")
        for target in current:
            self.assertTrue((PRODUCT / target).exists(), target)
        instructions = (PRODUCT / "workflow/skills/flightcheck/SKILL.md").read_text()
        guide = (PRODUCT / "workflow/docs/development-workflow.md").read_text()
        for requirement, text, pattern in (
            ("mandatory gates", instructions, r"(?:keep|preserve|honor).{0,80}mandatory gates"),
            ("frozen requirements", instructions, r"frozen (?:acceptance )?contract"),
            ("existing required checks remain in force", guide, r"keep.{0,160}requirements.{0,60}in force"),
        ):
            with self.subTest(preserved=requirement):
                self.assertRegex(text, re.compile(pattern, re.I | re.S))

    def assert_flight_skill_codex_policy(self, project):
        policy = project / ".agents/skills/flightcheck/agents/openai.yaml"
        if policy.exists():
            self.assertIsNot(codex_policy(policy.parent.parent), False, "flightcheck Codex activation policy is unchanged")

    def test_a3_activation_opt_in(self):
        project = self.project()
        self.install(self.source(PRODUCT, "current-source"), project, choices=self.choices(activation="opt-in"))
        self.assertIs(frontmatter(project / ".claude/skills/flightcheck/SKILL.md").get("disable-model-invocation"), True)
        self.assert_flight_skill_codex_policy(project)

    def test_a3_activation_default_for_coding(self):
        project = self.project()
        self.install(self.source(PRODUCT, "current-source"), project, choices=self.choices(
            activation="default-for-coding", activation_reference="Fixture owner default-for-coding decision"))
        self.assertNotEqual(frontmatter(project / ".claude/skills/flightcheck/SKILL.md").get("disable-model-invocation"), True)
        self.assert_flight_skill_codex_policy(project)

    def test_a3_setup_audit_explicit_only(self):
        project = self.project()
        self.install(self.source(PRODUCT, "current-source"), project, choices=self.choices(
            activation="default-for-coding", activation_reference="Fixture owner default-for-coding decision"))
        for name in EXPLICIT_ONLY:
            self.assertIs(frontmatter(project / ".claude/skills" / name / "SKILL.md").get("disable-model-invocation"), True, name)
            self.assertIs(codex_policy(project / ".agents/skills" / name), False, name)
            self.assertIs(codex_policy(PRODUCT / "workflow/skills" / name), False, name)


class WorkflowCompatibilityTests(Fixture):
    """Name-resolving witnesses: valid for the original (former name) and current product."""

    def workflow_skill(self, base):
        names = [name for name in ("flightcheck", LEGACY) if (base / name / "SKILL.md").is_file()]
        self.assertEqual(len(names), 1, "exactly one development-workflow entry point per client")
        return names[0]

    def test_compat_a2_both_clients_resolve_one_workflow(self):
        project = self.project()
        self.install(self.source(PRODUCT, "current-source"), project)
        files = self.state(project)["files"]
        resolved = {client: self.workflow_skill(project / base) for client, base in CLIENT_ROOTS.items()}
        self.assertEqual(len(set(resolved.values())), 1, resolved)
        name = resolved["codex"]
        folders = [project / base / name for base in CLIENT_ROOTS.values()]
        sources = {files[base + "/" + name + "/SKILL.md"]["source"] for base in CLIENT_ROOTS.values()}
        self.assertEqual(sources, {"workflow/skills/" + name + "/SKILL.md"}, "one canonical source, no fork")
        self.assertEqual(body(folders[0] / "SKILL.md"), body(folders[1] / "SKILL.md"))
        self.assertEqual((folders[0] / "references/task-status.md").read_bytes(), (folders[1] / "references/task-status.md").read_bytes())
        for folder in folders:
            self.assertIn(".flightcheck/docs/development-workflow.md", (folder / "SKILL.md").read_text())

    def test_compat_a3_configured_activation_resolved_name(self):
        for activation, expected in (("opt-in", True), ("default-for-coding", None)):
            project = self.project("project-" + activation)
            changes = {"activation": activation}
            if activation == "default-for-coding":
                changes["activation_reference"] = "Fixture owner default-for-coding decision"
            self.install(self.source(PRODUCT, "current-source-" + activation), project, choices=self.choices(**changes))
            base = project / ".claude/skills"
            value = frontmatter(base / self.workflow_skill(base) / "SKILL.md").get("disable-model-invocation")
            self.assertEqual(value, expected, activation)


class UpdateTests(Fixture):
    def test_a4_update_idempotent_rerun(self):
        project, choices = self.original_install()
        current = self.source(PRODUCT, "current-source")
        self.install(current, project, choices=choices)
        self.assertEqual(skill_dirs(project / ".claude/skills"), sorted(INSTALLED_SKILLS))
        before = self.tree(project)
        plan = self.install(current, project, choices=choices, command="plan")
        self.assertEqual({op["action"] for op in plan["operations"]}, {"unchanged"}, plan["operations"])
        self.assertFalse(plan.get("legacy_unmanaged"), plan)
        self.install(current, project, choices=choices)
        self.assertEqual(self.tree(project), before)

    def test_a5_new_name_user_collision_conflicts(self):
        current = self.source(PRODUCT, "current-source")
        user = b"---\nname: flightcheck-init\ndescription: Owner's unrelated skill\n---\n\nOwner text.\n"
        for label in ("fresh", "update"):
            if label == "fresh":
                project, choices = self.project("project-fresh"), self.choices()
            else:
                project, choices = self.original_install()
            own = project / ".claude/skills/flightcheck-init/SKILL.md"
            own.parent.mkdir(parents=True)
            own.write_bytes(user)
            other = project / ".claude/skills/owner-other/SKILL.md"
            other.parent.mkdir(parents=True)
            other.write_bytes(b"owner other skill\n")
            before = self.tree(project)
            for command in ("plan", "apply"):
                code, value = self.run_installer(current, command, project, "both", choices)
                self.assertNotEqual(code, 0, value)
                self.assertEqual(value.get("status"), "incomplete", value)
                self.assertIn(".claude/skills/flightcheck-init/SKILL.md", value.get("error", ""), label)
                self.assertEqual(self.tree(project), before, label + " " + command)

    def test_a4_update_removes_pristine_old_adapters(self):
        project, choices = self.original_install()
        self.install(self.source(PRODUCT, "current-source"), project, choices=choices)
        for base in CLIENT_ROOTS.values():
            self.assertFalse((project / base / LEGACY).exists(), base)
            self.assertEqual(skill_dirs(project / base), sorted(INSTALLED_SKILLS))
        self.assertEqual([name for name in self.state(project)["files"] if LEGACY in name], [])
        self.assertTrue((project / "AGENTS.md").read_bytes().startswith(OWNER_AGENTS))
        self.assertTrue((project / "CLAUDE.md").read_bytes().startswith(OWNER_CLAUDE))

    def test_a5_modified_old_adapter_conflicts(self):
        project, choices = self.original_install()
        modified = project / ".claude/skills" / LEGACY / "SKILL.md"
        modified.write_bytes(modified.read_bytes() + b"\nOwner customization.\n")
        before = self.tree(project)
        # The old adapter must be retired (no longer desired), not merely a desired file that differs.
        renamed = self.renamed_source(PRODUCT, "renamed-source")
        self.assertFalse(any(LEGACY in row[1] for row in json.loads((renamed / "setup/manifest.json").read_text())["files"]))
        for command in ("plan", "apply"):
            code, value = self.run_installer(renamed, command, project, "both", choices)
            self.assertNotEqual(code, 0, value)
            self.assertEqual(value.get("status"), "incomplete", value)
            self.assertIn(".claude/skills/" + LEGACY + "/SKILL.md", value.get("error", ""))
            self.assertEqual(self.tree(project), before, command + " must not write after a conflict")

    def test_a6_unrecorded_legacy_skill_reported(self):
        project = self.project()
        own = project / ".claude/skills" / LEGACY / "SKILL.md"
        own.parent.mkdir(parents=True)
        own.write_bytes(b"---\nname: " + LEGACY.encode() + b"\ndescription: Owner's own skill\n---\n\nOwner workflow.\n")
        before = own.read_bytes()
        current = self.source(PRODUCT, "current-source")
        choices = self.choices()
        plan = self.install(current, project, "claude", choices, command="plan")
        notices = plan.get("legacy_unmanaged")
        self.assertIsInstance(notices, list, plan)
        self.assertTrue(any(str(item).startswith(".claude/skills/" + LEGACY) for item in notices), notices)
        self.assertFalse([op for op in plan["operations"] if LEGACY in op["path"]], plan["operations"])
        self.install(current, project, "claude", choices)
        self.assertEqual(own.read_bytes(), before)

    def test_a6_unrelated_file_in_owned_old_dir_retained(self):
        project, choices = self.original_install()
        notes = project / ".claude/skills" / LEGACY / "notes.md"
        notes.write_bytes(b"Owner notes kept beside the old adapter.\n")
        self.install(self.source(PRODUCT, "current-source"), project, choices=choices)
        self.assertEqual(notes.read_bytes(), b"Owner notes kept beside the old adapter.\n")
        self.assertFalse((project / ".claude/skills" / LEGACY / "SKILL.md").exists())
        self.assertFalse((project / ".claude/skills" / LEGACY / "references").exists())
        self.assertFalse((project / ".agents/skills" / LEGACY).exists())

    def test_a7_failed_update_restores_removed_adapters(self):
        project, choices = self.original_install()
        before = self.tree(project)
        current = self.source(PRODUCT, "current-source")
        _, tx = product_package()
        module = load_module(current / "setup/install.py")
        with patch.dict(os.environ, self.env, clear=True):
            result, _, operations = module.plan_installation(current, project, module.load_manifest(), "both",
                                                             json.loads(choices.read_text()))
            removals = {op["path"] for op in result["operations"] if op["action"] == "remove"}
            self.assertLessEqual({base + "/" + LEGACY + "/SKILL.md" for base in CLIENT_ROOTS.values()}, removals,
                                 result["operations"])

            def interrupted():
                raise ValueError("Injected verification failure after removals")
            with self.assertRaisesRegex(ValueError, "original project restored"):
                tx.apply(module, project, operations, interrupted)
        self.assertEqual(self.tree(project), before)

    def test_a7_hard_crash_recovers_retirement(self):
        """A real process exits hard after retirement starts; the pending journal recovers the exact tree.

        Planned writes precede every removal, so "old removed before new written" is unreachable; the
        earliest post-removal boundary is just after the first unlink. The later boundary follows pruning.
        """
        script = (
            "import json, os, sys\nfrom pathlib import Path\nsys.dont_write_bytecode = True\n"
            "sys.path.insert(0, str(Path(sys.argv[1]) / 'src'))\n"
            "from flightcheck_cli import transaction as tx\nfrom flightcheck_cli.source import load_installer\n"
            "module = load_installer(Path(sys.argv[2]) / 'setup/install.py')\nroot = Path(sys.argv[3])\n"
            "_, _, ops = module.plan_installation(Path(sys.argv[2]), root, module.load_manifest(), 'both',\n"
            "                                     json.loads(Path(sys.argv[4]).read_text()))\n"
            "actions = [op['action'] for op in ops]\nfirst = actions.index('remove')\n"
            "assert first > max(i for i, a in enumerate(actions) if a in ('create', 'update') and ops[i]['path'] != '"
            ".flightcheck/installation.json'), actions\n"
            "assert ops[-1]['path'] == '.flightcheck/installation.json' and 'remove' not in actions[:first], actions\n"
            "if sys.argv[5] == 'first-removal':\n"
            "    original = module.remove_file\n"
            "    def remove_then_exit(*args):\n"
            "        original(*args)\n"
            "        os._exit(17)\n"
            "    module.remove_file = remove_then_exit\n"
            "tx.apply(module, root, ops, lambda: os._exit(17))\n")
        for boundary in ("first-removal", "after-prune"):
            with self.subTest(boundary=boundary):
                project, choices = self.original_install()
                (project / ".claude/skills" / LEGACY / "references").chmod(0o750)
                (project / ".agents/skills" / LEGACY).chmod(0o711)
                before = self.tree(project)
                current = self.source(PRODUCT, "current-source-" + boundary)
                crashed = subprocess.run([sys.executable, "-B", "-c", script, str(PRODUCT), str(current), str(project),
                                          str(choices), boundary], env=self.env, capture_output=True, text=True, timeout=120)
                self.assertEqual(crashed.returncode, 17, crashed.stdout + crashed.stderr)
                self.assertNotEqual(self.tree(project), before, "the crash must leave a partially retired tree")
                if boundary == "after-prune":
                    self.assertFalse((project / ".claude/skills" / LEGACY).exists())
                _, tx = product_package()
                module = load_module(PRODUCT / "setup/install.py")
                with patch.dict(os.environ, self.env, clear=True):
                    pending = tx.pending(project)
                    self.assertIsNotNone(pending, "a real pending journal remains")
                    tx.restore(module, project, *pending)
                    self.assertIsNone(tx.pending(project))
                self.assertEqual(self.tree(project), before)
                for base in CLIENT_ROOTS.values():
                    self.assertEqual(skill_dirs(project / base), [LEGACY], "no new skill or alias survives recovery")
                # The next boundary reuses the fixture's fixed project/source names.
                shutil.rmtree(project)
                shutil.rmtree(self.area / "original-source")

    def test_compat_a7_legacy_journal_restores(self):
        project = self.project()
        before = self.tree(project)
        script = (
            "import os, sys\nfrom pathlib import Path\nsys.dont_write_bytecode = True\n"
            "sys.path.insert(0, str(Path(sys.argv[1]) / 'src'))\n"
            "from flightcheck_cli import transaction as tx\nfrom flightcheck_cli.source import load_installer\n"
            "module = load_installer(Path(sys.argv[1]) / 'setup/install.py')\nroot = Path(sys.argv[2])\n"
            "ops = [{'path': 'AGENTS.md', 'before': (root / 'AGENTS.md').read_bytes(), 'after': b'interrupted\\n', 'action': 'update'},\n"
            "       {'path': 'added/new.txt', 'before': None, 'after': b'new\\n', 'action': 'create'}]\n"
            "tx.apply(module, root, ops, lambda: os._exit(17))\n")
        interrupted = subprocess.run([sys.executable, "-B", "-c", script, str(original_root()), str(project)],
                                     env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(interrupted.returncode, 17, interrupted.stdout + interrupted.stderr)
        self.assertEqual((project / "AGENTS.md").read_bytes(), b"interrupted\n")
        _, tx = product_package()
        module = load_module(PRODUCT / "setup/install.py")
        with patch.dict(os.environ, self.env, clear=True):
            pending = tx.pending(project)
            self.assertIsNotNone(pending, "an interrupted original journal remains recoverable")
            tx.restore(module, project, *pending)
        self.assertEqual(self.tree(project), before)

    def test_compat_a8_packaged_init_refuses_existing_update(self):
        base_python = str(Path(getattr(sys, "_base_executable", sys.executable)).resolve())
        project, choices = self.original_install(python=base_python,
                                                 checks=[{"name": "Fixture check", "command": [base_python, "-B", "-c", "pass"], "phase": "cheap"}])
        before = self.tree(project)
        current = self.source(PRODUCT, "current-source")
        cli, _ = product_package()
        module = load_module(current / "setup/install.py")
        manifest = {"distribution": "flightcheck", "version": "0.0.0", "development": False,
                    "source_revision": self.git(current, "rev-parse", "HEAD")}
        with patch.dict(os.environ, self.env, clear=True):
            with self.assertRaisesRegex(ValueError, "Existing installation differs"):
                cli.make_plan(module, current, manifest, "fixture-bundle", project, "both", json.loads(choices.read_text()))
        self.assertEqual(self.tree(project), before)


    def _public_upgrade_fixture(self):
        project, choices = self.original_install()
        special = project / ".claude/skills" / LEGACY / "references"
        special.chmod(0o2750)
        self.assertEqual(stat.S_IMODE(special.stat().st_mode), 0o2750,
                         "the fixture must actually retain the set-group-ID directory mode")
        (project / ".agents/skills" / LEGACY).chmod(0o711)
        (project / ".claude/skills" / LEGACY / "SKILL.md").chmod(0o640)
        (project / ".flightcheck/installation.json").chmod(0o640)
        before = self.tree(project)
        current = self.source(PRODUCT, "current-source")
        code, plan = self.run_installer(current, "plan", project, "both", choices)
        self.assertEqual(code, 0, plan)
        removals = [op["path"] for op in plan["operations"] if op["action"] == "remove"]
        self.assertTrue(removals, "the public source plan must retire the pristine legacy adapters")
        self.assertTrue(all(LEGACY in name for name in removals), removals)
        return project, choices, before, current, removals[0]

    def _public_source_recover(self, current, project):
        # This is the existing source dispatcher for the shared recovery engine;
        # it does not need a published bundle or the partially updated project's CLI.
        recovered = subprocess.run([sys.executable, "-B", str(current / "setup/install.py"), "config", "recover",
                                    str(project), "--json"], env=self.env,
                                   capture_output=True, text=True, timeout=120)
        self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
        value = json.loads(recovered.stdout)
        self.assertEqual(value["status"], "rolled_back", value)

    def test_public_source_upgrade_crash_is_recoverable(self):
        project, choices, before, current, first_retired = self._public_upgrade_fixture()
        marker = self.area / "public-upgrade-boundary.json"
        crashed = subprocess.run([sys.executable, "-B", "-c", PUBLIC_UPGRADE_FAULT_DRIVER,
                                  str(current / "setup/install.py"), str(project), str(choices),
                                  "first-legacy-unlink", first_retired, str(marker)],
                                 env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(crashed.returncode, 17, crashed.stdout + crashed.stderr)
        observed = json.loads(marker.read_text())
        self.assertEqual(observed, {"boundary": "first-legacy-unlink", "retired": first_retired, "absent": True})
        partial = self.tree(project)
        self.assertNotEqual(partial, before, "the public command must actually have crossed the first unlink")
        journal = Path(self.env["FLIGHTCHECK_INSTALLER_STATE_DIR"]) / sha(str(project).encode())[:24] / "transaction.json"
        self.assertTrue(journal.is_file(), "public apply must leave a recognizable durable recovery journal")
        saved = json.loads(journal.read_text())
        self.assertEqual(saved["target"], str(project))
        self.assertIn(saved["status"], ("prepared", "rollback_required"))
        self.assertTrue([row for row in saved["files"] if row["path"] == first_retired and row["after"] is None])
        # A repeat cannot silently bless the missing old adapter before recovery.
        code, blocked = self.run_installer(current, "apply", project, "both", choices)
        self.assertNotEqual(code, 0, blocked)
        self.assertIn("recover", blocked.get("error", ""))
        self.assertEqual(self.tree(project), partial, "pending recovery must preserve the interrupted tree")
        self._public_source_recover(current, project)
        self.assertEqual(self.tree(project), before, "recover restores exact files, modes, directories and ownership state")
        self.assertEqual(json.loads(journal.read_text())["status"], "rolled_back")
        for base in CLIENT_ROOTS.values():
            self.assertEqual(skill_dirs(project / base), [LEGACY], "no branded adapter survives rollback")

    def test_public_source_upgrade_verify_failure_restores(self):
        project, choices, before, current, first_retired = self._public_upgrade_fixture()
        marker = self.area / "public-upgrade-boundary.json"
        failed = subprocess.run([sys.executable, "-B", "-c", PUBLIC_UPGRADE_FAULT_DRIVER,
                                 str(current / "setup/install.py"), str(project), str(choices),
                                 "verification-after-retirement", first_retired, str(marker)],
                                env=self.env, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        self.assertEqual(json.loads(marker.read_text()), {"boundary": "verification-after-retirement", "all_retired": True})
        result = json.loads(failed.stdout)
        self.assertEqual(result["status"], "incomplete", result)
        self.assertIn("Injected public-source verification failure after retirement", result.get("error", ""))
        self.assertEqual(self.tree(project), before, "verification failure restores the exact pre-upgrade tree")
        # Public recovery remains safe/idempotent after automatic rollback.
        self._public_source_recover(current, project)
        self.assertEqual(self.tree(project), before)

class CardRecoverySkillTests(Fixture):
    """Public installation upgrade and user-scope recovery discovery contracts."""

    def three_skill_source(self):
        # This is the actual merged #135/#136 source, not a synthetic engine
        # which merely omits the fourth entry from the current manifest.
        revision = "1b28ecdf3decc2181d1a9d78f92b6741fcdf3296"
        root = self.area / "delivered-three-skill-product"
        root.mkdir()
        archive = subprocess.run(["git", "-C", str(PRODUCT), "archive", "--format=tar", revision],
                                 capture_output=True, env=self.env)
        self.assertEqual(archive.returncode, 0, archive.stderr.decode(errors="replace"))
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as stream:
            stream.extractall(root, filter="data")
        return self.source(root, "delivered-three-skill-source")

    def test_card_upgrade_from_three_skills_preserves_policy_and_repeats(self):
        project = self.project()
        choices = self.choices(browser_settings_enabled=False, activation="default-for-coding",
                               activation_reference="Fixture owner's existing automatic-flight policy")
        self.install(self.three_skill_source(), project, choices=choices)
        for base in CLIENT_ROOTS.values():
            self.assertEqual(skill_dirs(project / base), ["flightcheck", "flightcheck-audit", "flightcheck-init"])
        prior = json.loads((project / ".flightcheck/project.json").read_text())
        source = self.source(PRODUCT, "card-recovery-source")
        before_plan = self.tree(project, include_git=True)
        self.install(source, project, choices=choices, command="plan")
        self.assertEqual(self.tree(project, include_git=True), before_plan, "upgrade preview is read-only")
        self.install(source, project, choices=choices)
        installed = self.tree(project, include_git=True)
        current = json.loads((project / ".flightcheck/project.json").read_text())
        self.assertIs(current["browser_settings_enabled"], False, "card recovery must not re-enable Settings")
        self.assertEqual(current["_flightcheck"]["browser_settings_generation"],
                         prior["_flightcheck"]["browser_settings_generation"])
        self.assertEqual(current["activation"], prior["activation"], "adding recovery does not weaken configured activation")
        for client, base in CLIENT_ROOTS.items():
            self.assertEqual(skill_dirs(project / base), sorted(INSTALLED_SKILLS))
            entry = INSTRUCTIONS[client][1] + "-card"
            self.assertIn(entry, managed_block(project / INSTRUCTIONS[client][0]))
            self.assertIs(frontmatter(project / base / "flightcheck-card/SKILL.md").get("disable-model-invocation"), True)
        self.assertIs(codex_policy(project / ".agents/skills/flightcheck-card"), False)
        self.assertTrue((project / ".flightcheck/status-card/recovery.py").is_file())
        self.install(source, project, choices=choices)
        self.assertEqual(self.tree(project, include_git=True), installed, "identical explicit upgrade is idempotent")

    def test_card_upgrade_keeps_owner_skill_and_all_existing_files_on_conflict(self):
        project = self.project()
        choices = self.choices()
        self.install(self.three_skill_source(), project, choices=choices)
        owned = project / ".claude/skills/flightcheck-card/SKILL.md"
        owned.parent.mkdir()
        owned.write_text("---\nname: flightcheck-card\ndescription: Owner's existing operation\n---\n\nKeep this exact owner skill.\n")
        before = self.tree(project, include_git=True)
        code, result = self.run_installer(self.source(PRODUCT, "conflicting-card-source"),
                                          "apply", project, "both", choices)
        self.assertNotEqual(code, 0, result)
        self.assertIn(".claude/skills/flightcheck-card/SKILL.md", result.get("error", ""))
        self.assertEqual(self.tree(project, include_git=True), before, "card discovery must not overwrite owner files")

    def test_card_skill_user_scope_needs_no_local_project_or_source_checkout(self):
        canonical = PRODUCT / "workflow/skills/flightcheck-card"
        files = {path.relative_to(canonical).as_posix() for path in canonical.rglob("*") if path.is_file()}
        self.assertEqual(files, SKILL_FILES, "the skill delegates to installed helpers, not another connector")
        for base in CLIENT_ROOTS.values():
            destination = self.area / "home" / base / "flightcheck-card"
            shutil.copytree(canonical, destination)
            value = frontmatter(destination / "SKILL.md")
            self.assertEqual(value["name"], "flightcheck-card")
            self.assertIs(value.get("disable-model-invocation"), True)
            self.assertIs(codex_policy(destination), False)
            text = (destination / "SKILL.md").read_text()
            for target in re.findall(r"\]\(([^)\s]+)\)", text):
                if re.match(r"[a-z]+:", target) or target.startswith("#"):
                    continue
                resolved = (destination / target.split("#", 1)[0]).resolve()
                self.assertTrue(resolved.exists() and destination.resolve() in (resolved, *resolved.parents),
                                "standalone browser-machine skill has an unresolved project link: " + target)
            self.assertIn("flightcheck card recover --json --machine browser", code_text(text))
            self.assertIn("flightcheck card recover --json --project . --machine worker", code_text(text))
            for entry in FLIGHT_ENTRY:
                self.assertNotIn(entry, code_text(text), "operational skill must not call development lifecycle")
            self.assertFalse((destination / ".flightcheck").exists())


class InitSkillTests(Fixture):
    def test_a9_init_skill_delegates_to_existing_setup(self):
        project = self.project()
        self.install(self.source(PRODUCT, "current-source"), project)
        permitted = {"inspect", "init", "doctor", "recover", "config", "settings"} & cli_commands(PRODUCT)
        for base in CLIENT_ROOTS.values():
            folder = project / base / "flightcheck-init"
            files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
            self.assertLessEqual(files, SKILL_FILES, "no second initializer or helper is shipped")
            text = (folder / "SKILL.md").read_text()
            code = code_text(text)
            used = set(re.findall(r"(?<![\w./$-])flightcheck ([a-z][a-z-]*)", code))
            self.assertLessEqual({"inspect", "init", "doctor", "recover"}, used, used)
            self.assertLessEqual(used, permitted, used)
            for option in ("--plan", "--apply"):
                self.assertIn(option, code)
            for label in ("**Local file**", "**Project**"):
                self.assertIn(label, text)
            self.assertIn("run `flightcheck doctor /path/to/project` instead of reinitializing", text)
            self.assertIn("to `flightcheck config` or `flightcheck settings`", text)
            self.assertIn("installer-state directory", text)
            self.assertIn("loopback listener", text)
            self.assertIn("If **Project** is missing in a configured project", text)
            self.assertIn("same saved plan in Terminal", text)
            self.assertLess(text.index("Before asking for approval"), text.index("same saved plan in Terminal"))
            self.assertLess(text.index("same saved plan in Terminal"), text.index("Apply only after explicit approval"))
            self.assertIn("`ready_for_client_probe`", text)
            self.assertIn("Run doctor after a successful Apply", text)
            for entry in FLIGHT_ENTRY:
                self.assertNotIn(entry, text)

    def test_a10_init_skill_standalone_user_scope_copy(self):
        canonical = PRODUCT / "workflow/skills/flightcheck-init"
        files = {p.relative_to(canonical).as_posix() for p in canonical.rglob("*") if p.is_file()}
        self.assertLessEqual(files, SKILL_FILES)
        value = frontmatter(canonical / "SKILL.md")
        self.assertEqual(value.get("name"), "flightcheck-init")
        self.assertTrue(isinstance(value.get("description"), str) and value["description"].strip())
        self.assertIs(value.get("disable-model-invocation"), True)
        self.assertIs(codex_policy(canonical), False)
        for base in CLIENT_ROOTS.values():
            destination = self.area / "home" / base / "flightcheck-init"
            shutil.copytree(canonical, destination)
            self.assertEqual(frontmatter(destination / "SKILL.md").get("name"), "flightcheck-init")
            for target in re.findall(r"\]\(([^)\s]+)\)", (destination / "SKILL.md").read_text()):
                if re.match(r"[a-z]+:", target) or target.startswith("#"):
                    continue
                resolved = (destination / target.split("#", 1)[0]).resolve()
                self.assertTrue(resolved.exists() and destination.resolve() in (resolved, *resolved.parents),
                                "user-scope copy has an unresolved project link: " + target)

    def test_compat_a9_existing_setup_engine_semantics(self):
        """The engine flightcheck-init delegates to: inspect/plan write nothing, apply then installed verify."""
        project = self.project()
        source = self.source(PRODUCT, "current-source")
        before = self.tree(project, include_git=True)
        inspected = subprocess.run([sys.executable, "-B", str(source / "setup/install.py"), "inspect", "--target", str(project)],
                                   capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        self.assertEqual(json.loads(inspected.stdout)["configuration"]["status"], "unconfigured")
        self.install(source, project, command="plan")
        self.assertEqual(self.tree(project, include_git=True), before, "inspect and plan must not write")
        self.install(source, project)
        verified = subprocess.run([sys.executable, "-B", str(project / ".flightcheck/install.py"), "verify", "--target", str(project)],
                                  capture_output=True, text=True, env=self.env, timeout=120)
        self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
        self.assertEqual(json.loads(verified.stdout)["status"], "ready_for_client_probe")
        for name in ("home", "xdg-config"):
            self.assertEqual(list((self.area / name).rglob("*")), [], name)

    def test_compat_a10_project_setup_writes_no_user_scope(self):
        project = self.project()
        self.install(self.source(PRODUCT, "current-source"), project)
        for name in ("home", "xdg-config"):
            self.assertEqual(list((self.area / name).rglob("*")), [], name + " must not change during project setup")


class AuditTests(Fixture):
    def test_canonical_actionable_contract(self):
        project = self.project(origin="https://github.com/acme/widget.git")
        source = self.source(PRODUCT, "actionable-canonical-source")
        self.install(source, project)
        helper = "workflow/scripts/repository_audit.py"
        self.assertEqual((project / ".flightcheck/scripts/repository_audit.py").read_bytes(),
                         (source / helper).read_bytes(), "Both clients must use the actual shared backend")
        source_skill = source / "workflow/skills/flightcheck-audit/SKILL.md"
        canonical = source_skill.read_text()
        source_guide = "../../../docs/flight-lifecycle.md"
        installed_guide = "../../../.flightcheck/docs/flight-lifecycle.md"
        self.assertIn(f"]({source_guide})", canonical)
        expected_body = body(source_skill).replace(f"]({source_guide})", f"]({installed_guide})")
        for base in CLIENT_ROOTS.values():
            installed = project / base / "flightcheck-audit"
            text = (installed / "SKILL.md").read_text()
            self.assertEqual(body(installed / "SKILL.md"), expected_body)
            self.assertIn("## Optional on-demand audit", (installed / installed_guide).read_text())
            for required in ("HTML", "JSON", "report_files", "--offline"):
                self.assertIn(required, text)
            self.assertNotIn("Offer to save", text)
            public_commands = [line.strip() for line in code_text(text).splitlines()
                               if " audit" in line and not line.strip().startswith("#")]
            self.assertTrue(any("--offline" not in line for line in public_commands),
                            "Normal permitted enrichment must not be hardcoded offline")
            self.assertIs(frontmatter(installed / "SKILL.md")["disable-model-invocation"], True)
        self.assertIn("read-only", canonical)

    def run_audit(self, project, *args, entry=None):
        command = [sys.executable, "-B", str(entry or PRODUCT / "workflow/scripts/repository_audit.py")]
        command += ["audit"] if entry else ["--checkout", str(project)]
        result = subprocess.run([*command, *map(str, args)], cwd=project, env=self.env,
                                capture_output=True, text=True, timeout=120)
        try:
            value = json.loads(result.stdout)
        except ValueError:
            value = {"unparsed": result.stdout + result.stderr}
        return result.returncode, value

    def common(self, project):
        return str(Path(self.git(project, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve())

    def default_registry(self, project):
        return Path(self.env["FLIGHTCHECK_STATE_DIR"]) / sha(os.fsencode(self.common(project)))[:24] / "flight-associations"

    def save_record(self, registry, project, repository, flight="fixture-flight"):
        associations = product_scripts_module("flight_associations")
        record = {"schema": 1, "flight": flight, "task": "task-" + flight, "card": "card-" + flight,
                  "repository": {"id": repository, "git_common_dir": self.common(project)},
                  "issues": [135], "pull_requests": [], "client": {"name": "codex", "sessions": ["fixture-session"]},
                  "checkout": {"path": str(project), "kind": "preserved-existing", "management": "native",
                               "branch": "trunk", "commit": self.git(project, "rev-parse", "HEAD")},
                  "children": [], "configuration": {"revision": "0" * 64,
                                                    "values": {"default_branch": "trunk", "checkout_policy": {"mode": "native-choice"}}},
                  "grants": {"delivery": [], "cleanup": []}, "lifecycle": {"state": "active", "disposition": "pending"},
                  "delivery": {"target": "trunk"}}
        store = associations.Registry(registry)
        store.save(record, expected_revision=store.read()["revision"])

    def assert_reported(self, code, report, repository):
        self.assertEqual(code, 0, report)
        self.assertEqual(report.get("status"), "reported", report)
        self.assertIs(report["read_only"], True)
        self.assertIs(report["cleanup_authorized"], False)
        self.assertEqual(report["repository"]["id"], repository)

    def assert_limitation(self, code, report):
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report.get("status"), "unavailable", report)
        self.assertIs(report.get("read_only"), True)
        self.assertIs(report.get("cleanup_authorized"), False)
        self.assertIn("--repository", report.get("reason", ""))

    def test_a11_default_context_from_origin_registry_absent(self):
        project = self.project(origin="https://github.com/acme/widget.git")
        state = self.area / "state"
        before = self.tree(state)
        code, report = self.run_audit(project, "--offline")
        self.assert_reported(code, report, "acme/widget")
        self.assertEqual(report["context"]["repository"]["source"], "origin")
        self.assertEqual(report["context"]["registry"]["source"], "default")
        self.assertIs(report["context"]["registry"]["exists"], False)
        self.assertEqual(self.tree(state), before, "the default Registry is never created")
        self.assertFalse(self.default_registry(project).exists())

    def test_a11_context_from_registry_record(self):
        project = self.project()
        registry = self.default_registry(project)
        self.save_record(registry, project, "acme/widget")
        before = self.tree(self.area / "state")
        code, report = self.run_audit(project, "--offline")
        self.assert_reported(code, report, "acme/widget")
        self.assertEqual(report["context"]["repository"]["source"], "registry")
        self.assertEqual(report["context"]["registry"]["source"], "default")
        self.assertIs(report["context"]["registry"]["exists"], True)
        self.assertEqual(report["coverage"]["associations"]["records"], 1)
        self.assertEqual(self.tree(self.area / "state"), before)

    def test_a11_conflicting_context_limitation(self):
        project = self.project(origin="https://github.com/other/thing.git")
        self.save_record(self.default_registry(project), project, "acme/widget")
        before = self.tree(self.area / "state")
        code, report = self.run_audit(project, "--offline")
        self.assert_limitation(code, report)
        self.assertEqual(self.tree(self.area / "state"), before)

    def test_a11_ambiguous_registry_limitation(self):
        project = self.project(origin="https://github.com/acme/widget.git")
        registry = self.default_registry(project)
        self.save_record(registry, project, "acme/widget", flight="fixture-one")
        child = self.area / "child"
        self.git(project, "worktree", "add", "-q", "-b", "child", str(child))
        self.save_record(registry, child, "acme/other", flight="fixture-two")
        before = self.tree(self.area / "state")
        code, report = self.run_audit(project, "--offline")
        self.assert_limitation(code, report)
        self.assertEqual(self.tree(self.area / "state"), before)

    def test_a11_missing_context_limitation(self):
        project = self.project()
        before = self.tree(self.area / "state")
        code, report = self.run_audit(project, "--offline")
        self.assert_limitation(code, report)
        self.assertEqual(self.tree(self.area / "state"), before)
        self.assertFalse(self.default_registry(project).exists())

    def test_compat_a11_explicit_arguments_unchanged(self):
        project = self.project(origin="https://github.com/acme/widget.git")
        explicit = self.area / "explicit-registry"
        for repository in ("acme/widget", "acme/explicit"):
            code, report = self.run_audit(project, "--registry", explicit, "--repository", repository, "--offline")
            self.assert_reported(code, report, repository)
            self.assertFalse(explicit.exists(), "an explicit absent Registry stays absent")

    def test_compat_a12_audit_readonly_during_active_flight(self):
        project = self.project(origin="https://github.com/acme/widget.git")
        registry = self.area / "explicit-registry"
        self.save_record(registry, project, "acme/widget")
        card = self.area / "state/tasks/task-fixture-flight/status.json"
        card.parent.mkdir(parents=True)
        card.write_text('{"stages": {"Plan": "current"}}\n')
        (project / "work-in-progress.txt").write_text("unfinished owner work\n")
        watched = (project, registry, self.area / "state")
        before = [self.tree(path, include_git=True) for path in watched]
        code, report = self.run_audit(project, "--registry", registry, "--repository", "acme/widget", "--offline")
        self.assert_reported(code, report, "acme/widget")
        self.assertEqual([self.tree(path, include_git=True) for path in watched], before)
        self.assertFalse((project / ".git/FETCH_HEAD").exists())

    def test_a12_audit_skill_readonly_delegation(self):
        project = self.project(origin="https://github.com/acme/widget.git")
        self.install(self.source(PRODUCT, "current-source"), project)
        for base in CLIENT_ROOTS.values():
            folder = project / base / "flightcheck-audit"
            files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
            self.assertLessEqual(files, SKILL_FILES, "no second audit implementation is shipped")
            text = (folder / "SKILL.md").read_text()
            self.assertRegex(code_text(text), r"(\.flightcheck/install\.py|flightcheck) audit")
            for entry in FLIGHT_ENTRY:
                self.assertNotIn(entry, text)
        watched = (project, self.area / "state")
        before = [self.tree(path, include_git=True) for path in watched]
        code, report = self.run_audit(project, "--offline", entry=project / ".flightcheck/install.py")
        self.assert_reported(code, report, "acme/widget")
        self.assertEqual([self.tree(path, include_git=True) for path in watched], before)


    def test_review_installed_audit_confirmed_binding(self):
        project = self.project(name="audit-bound-project")
        self.install(self.source(PRODUCT, "audit-bound-source"), project)
        registry = self.area / "confirmed-registry"
        flight = "confirmed-audit-flight"
        self.save_record(registry, project, "acme/widget", flight=flight)
        self.env.update(FLIGHTCHECK_REGISTRY=str(registry), FLIGHTCHECK_FLIGHT=flight)
        card = self.area / "state/tasks/confirmed-audit-flight/status.json"
        card.parent.mkdir(parents=True)
        card.write_text('{"stages":{"Plan":"current"}}\n')
        (project / "owner-work.txt").write_text("unfinished owner work\n")
        watched = (project, registry, self.area / "state", self.area / "installer-state", self.area / "home",
                   self.area / "xdg-config")
        before = [self.tree(path, include_git=True) for path in watched]
        self.assertFalse(self.default_registry(project).exists())
        code, report = self.run_audit(project, "--offline", entry=project / ".flightcheck/install.py")
        self.assert_reported(code, report, "acme/widget")
        self.assertEqual(report["coverage"]["associations"]["records"], 1)
        worktree = next(row for row in report["artifacts"]
                        if row["kind"] == "worktree" and row["identity"]["path"] == str(project))
        self.assertEqual([owner["flight"] for owner in worktree["owners"]], [flight])
        self.assertIs(worktree["active"]["recorded_unfinished_owner"], True)
        self.assertEqual([self.tree(path, include_git=True) for path in watched], before)
        self.assertFalse(self.default_registry(project).exists(), "a bound audit never creates the default Registry")
        self.assertFalse((project / ".git/FETCH_HEAD").exists())

    def test_review_installed_audit_conflicting_binding(self):
        source = self.source(PRODUCT, "audit-conflict-source")
        for conflict in ("origin", "foreign-clone"):
            with self.subTest(conflict=conflict):
                project = self.project(name="audit-conflict-" + conflict, origin="https://github.com/acme/widget.git")
                self.install(source, project)
                registry = self.area / ("confirmed-registry-" + conflict)
                bound = project if conflict == "origin" else self.project(name="foreign-bound-project")
                repository = "acme/other" if conflict == "origin" else "acme/widget"
                flight = "conflicting-audit-flight"
                self.save_record(registry, bound, repository, flight=flight)
                with patch.dict(self.env, FLIGHTCHECK_REGISTRY=str(registry), FLIGHTCHECK_FLIGHT=flight):
                    watched = (project, bound, registry, self.area / "state", self.area / "installer-state",
                               self.area / "home", self.area / "xdg-config")
                    before = [self.tree(path, include_git=True) for path in watched]
                    self.assertFalse(self.default_registry(project).exists())
                    code, report = self.run_audit(project, "--offline", entry=project / ".flightcheck/install.py")
                    self.assertNotEqual(code, 0, report)
                    self.assertEqual(report.get("status"), "unavailable", report)
                    self.assertIs(report.get("read_only"), True)
                    self.assertIs(report.get("cleanup_authorized"), False)
                    reason = report.get("reason", "")
                    self.assertRegex(reason.lower(), r"conflict|disagree|binding|clone")
                    self.assertRegex(reason, r"--repository|--registry|FLIGHTCHECK_REGISTRY|FLIGHTCHECK_FLIGHT")
                    self.assertEqual([self.tree(path, include_git=True) for path in watched], before)
                    self.assertFalse(self.default_registry(project).exists())
                    self.assertFalse((project / ".git/FETCH_HEAD").exists())


class DocsPackageTests(Fixture):
    HISTORICAL = {"docs/claude-trial-report.md", "docs/claude-trial-status.json"}
    EXCLUDED = {"benchmarks", "tests"}
    MARKER = re.compile(r"(?i)\b(former|formerly|renamed|no longer|removed|no alias|previous|legacy|old|historical|pinned)\b")

    def test_a13_readme_available_skills(self):
        lines = (PRODUCT / "README.md").read_text().splitlines()
        start = next(index for index, line in enumerate(lines) if "Available skills" in line)
        end = next((index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")), len(lines))
        section = "\n".join(lines[start:end])
        for name in README_SKILLS:
            for prefix in ("$", "/"):
                self.assertRegex(section, re.escape(prefix + name) + r"(?![\w-])", prefix + name)
        rows = "\n".join(line for line in lines[start:end] if line.startswith("|"))
        self.assertNotIn(LEGACY, rows, "published historical names are not an available current skill or alias")

    def test_a13_no_stray_legacy_name(self):
        audit_guides = {
            "workflow/skills/flightcheck-audit/SKILL.md": ("## Run", "## Boundary"),
            "docs/flight-lifecycle.md": ("## Optional on-demand audit", None),
        }
        for relative, (start, end) in audit_guides.items():
            with self.subTest(audit_context_guide=relative):
                guidance = (PRODUCT / relative).read_text().split(start, 1)[1]
                if end:
                    guidance = guidance.split(end, 1)[0]
                for binding_name in ("FLIGHTCHECK_REGISTRY", "FLIGHTCHECK_FLIGHT"):
                    self.assertIn(binding_name, guidance,
                                  "Audit guidance must disclose both names of the existing confirmed Registry binding")

        offenders = []
        for path in product_files(PRODUCT):
            relative = path.relative_to(PRODUCT).as_posix()
            if relative.split("/", 1)[0] in self.EXCLUDED or relative in self.HISTORICAL:
                continue
            if LEGACY in relative:
                offenders.append(relative)
                continue
            try:
                text = path.read_text()
            except UnicodeDecodeError:
                continue
            offenders += [relative + ":" + str(number) for number, line in enumerate(text.splitlines(), 1)
                          if LEGACY in line and not self.MARKER.search(line)]
        self.assertEqual(offenders, [], "current material must use the branded names; mark deliberate historical references")

    def test_a14_source_archive_carries_branded_skills(self):
        copy = self.area / "package-source"
        for path in product_files(PRODUCT):
            destination = copy / path.relative_to(PRODUCT)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
            destination.chmod((path.stat().st_mode & 0o755) | 0o600)
        self.git(copy, "init", "-q", "-b", "trunk")
        self.git(copy, "config", "core.hooksPath", os.devnull)
        self.git(copy, "add", "-A")
        self.git(copy, "commit", "-qm", "Package fixture")
        backend = load_module(copy / "build_backend.py")
        with patch.dict(os.environ, self.env, clear=True):
            manifest, archive, _ = backend.payload()
        self.assertEqual(manifest["source_revision"], self.git(copy, "rev-parse", "HEAD"))
        with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
            names = stream.getnames()
            packaged = json.loads(stream.extractfile("setup/manifest.json").read())
        for name in INSTALLED_SKILLS:
            self.assertIn("workflow/skills/" + name + "/SKILL.md", names)
        self.assertEqual([name for name in names if LEGACY in name], [])
        rows = {row[1]: (row[0], row[2]) for row in packaged["files"]}
        for name in INSTALLED_SKILLS:
            for client, base in CLIENT_ROOTS.items():
                self.assertEqual(rows.get(base + "/" + name + "/SKILL.md"), ("workflow/skills/" + name + "/SKILL.md", client))
        for name in EXPLICIT_ONLY:
            self.assertEqual(rows.get(".agents/skills/" + name + "/agents/openai.yaml"),
                             ("workflow/skills/" + name + "/agents/openai.yaml", "codex"))
        self.assertEqual([row for row in packaged["files"] if LEGACY in row[0] or LEGACY in row[1]], [])


if __name__ == "__main__":
    unittest.main()
