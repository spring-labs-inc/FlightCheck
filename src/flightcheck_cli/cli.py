"""Explicit terminal setup; no package-install/import-time project mutations."""
import argparse
import ast
import configparser
import difflib
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
from importlib import metadata
from itertools import islice

from . import transaction as tx
from .source import encoded, installer, load_installer, sha

TERMINAL_BANNER = """██████  ██      ██████   █████  ██  ██  ██████   █████  ██  ██  ██████   █████  ██  ██
██      ██        ██    ██      ██  ██    ██    ██      ██  ██  ██      ██      ██ ██
██      ██        ██    ██      ██  ██    ██    ██      ██  ██  ██      ██      ████
█████   ██        ██    ██ ███  ██████    ██    ██      ██████  █████   ██      ███
██      ██        ██    ██  ██  ██  ██    ██    ██      ██  ██  ██      ██      ████
██      ██        ██    ██  ██  ██  ██    ██    ██      ██  ██  ██      ██      ██ ██
██      ██████  ██████   █████  ██  ██    ██     █████  ██  ██  ██████   █████  ██  ██"""

# Run with isolated startup and site initialization disabled. Inspect the
# selected environment's normal package directories without importing the runner.
CHECK_RUNNER_PROBE = """
from importlib.machinery import PathFinder
from pathlib import Path
import site
import sys

# The saved check starts in the project and would load a local module first.
runner = sys.argv[1]
names = ("pytest", "_pytest") if runner == "pytest" else ("unittest",)
if any(PathFinder.find_spec(name, [str(Path.cwd())]) for name in names):
    sys.exit(1)
search = sys.path
if runner == "pytest":
    bin_dir = Path(sys.executable).parent
    prefix = next((path for path in (bin_dir, bin_dir.parent) if (path / "pyvenv.cfg").is_file()),
                  Path(sys.prefix))
    search = site.getsitepackages([str(prefix)])
package = PathFinder.find_spec(runner, search)
locations = package.submodule_search_locations if package else None
sys.exit(0 if locations and PathFinder.find_spec(runner + ".__main__", locations) else 1)
"""

PIN = ".flightcheck/distribution.json"
CHECK_DECLARATION = ".flightcheck-check.json"
DEVELOPMENT_DOCS = ("CONTRIBUTING.md", "DEVELOPMENT.md", "docs/development.md", "README.md")
CONTRIBUTOR_PATHS = ("AGENTS.md", "CONTRIBUTING.md", "pyproject.toml", "setup/install.py",
                     "src/flightcheck_cli/cli.py", "workflow/skills/flightcheck/SKILL.md")
ADAPTER_COMPONENTS = (
    "workflow/scripts/project_config.py", "workflow/scripts/status_sync_config.py",
    "workflow/scripts/flight_associations.py", "workflow/scripts/checkout_guard.py", "workflow/scripts/launch_detection.py",
    "workflow/scripts/capture_check.py", "workflow/scripts/handoff.py", "workflow/scripts/proof.py",
    "workflow/scripts/flight_metrics.py",
    "workflow/scripts/behavior.py", "workflow/scripts/recovery.py", "workflow/scripts/governing_evidence.py",
    "workflow/scripts/disposition.py", "workflow/scripts/configuration.py", "workflow/scripts/handoff_schema.py",
    "workflow/scripts/flight_lifecycle.py", "workflow/scripts/runtime_historical.py", "setup/install.py",
    "src/flightcheck_cli/__init__.py", "src/flightcheck_cli/cli.py", "src/flightcheck_cli/transaction.py",
    "src/flightcheck_cli/source.py", "src/flightcheck_cli/settings.py",
    "status-card/appearance.py", "status-card/theme-palettes.json",
    "status-card/settings_opener.py", "status-card/runtime_resources.py", "status-card/connect.py", "status-card/reply.py", "status-card/serve.py", "status-card/settings.html", "status-card/settings.js", "status-card/settings.css", "status-card/card.css", "status-card/shared.css", "status-card/task.html", "status-card/task.js",
    "docs/settings.md", "docs/settings-external-links.json", "docs/flightcheck-wordmark-tm-dark.svg",
)


def target(module, value):
    path = tx.no_links(Path(value).expanduser().absolute())
    return module.repository(path)


def runtime_identity(config, root=None):
    requested = Path(config["python"]).absolute()
    if sys.prefix != sys.base_prefix and Path(sys.prefix) in requested.parents:
        raise ValueError("Select the project's existing Python, not the FlightCheck tool environment")
    resolved = requested.resolve(strict=True)
    observed = json.loads(subprocess.check_output(
        [str(requested), "-B", "-c", "import json,os,sys;print(json.dumps({'platform':os.name,'version_info':list(sys.version_info[:2]),'version':sys.version,'prefix':sys.prefix,'base_prefix':sys.base_prefix,'executable':sys.executable}))"],
        cwd=root, text=True, stderr=subprocess.PIPE, timeout=10))
    if sys.prefix != sys.base_prefix:
        own = Path(sys.prefix).resolve()
        selected_prefix = Path(observed["prefix"]).resolve()
        selected_executable = Path(observed["executable"]).absolute()
        if selected_prefix == own or own in selected_executable.parents:
            raise ValueError("Select the project's existing Python, not a wrapper around the FlightCheck tool environment")
    return {"requested": str(requested), "resolved": str(resolved), "sha256": sha(resolved.read_bytes()),
            "observed": observed}


RUNTIME_RECONCILIATION = ("Read the saved configuration revision with flightcheck inspect, then use "
                          "flightcheck config runtime-preview and approved config apply to reconcile the existing runtime.")


def runtime_structure(config, pin, *, allow_drift=False):
    """Check the recorded executable without executing it, including offline reads."""
    requested = Path(config["python"]).absolute()
    if (not isinstance(pin, dict) or not isinstance(pin.get("resolved"), str)
            or not Path(pin["resolved"]).is_absolute()
            or not isinstance(pin.get("sha256"), str) or not re.fullmatch(r"[a-f0-9]{64}", pin["sha256"])
            or not isinstance(pin.get("observed"), dict)
            or any(not isinstance(pin["observed"].get(key), str) or not pin["observed"][key]
                   for key in ("prefix", "base_prefix", "executable"))):
        raise ValueError("Invalid recorded runtime pin")
    if str(requested) != pin.get("requested"):
        raise ValueError("Recorded project Python path differs from its pin")
    if not isinstance(config.get("observed_python"), dict) or not config["observed_python"]:
        raise ValueError("Invalid recorded project runtime observation")
    if any(pin["observed"].get(k) != v for k, v in config["observed_python"].items()):
        raise ValueError("Recorded runtime observation differs from its pin")
    if not requested.exists():
        return {"status": "unavailable", "reason": "Pinned runtime path is unavailable; saved pin preserved. " + RUNTIME_RECONCILIATION}
    resolved = requested.resolve(strict=True)
    if not resolved.is_file() or str(resolved) != pin["resolved"] or sha(resolved.read_bytes()) != pin["sha256"]:
        reason = "Pinned runtime bytes changed; explicit reconciliation required. " + RUNTIME_RECONCILIATION
        if not allow_drift:
            raise ValueError(reason)
        return {"status": "changed", "reason": reason}
    return {"status": "recorded", "note": "Bytes checked; runtime not executed"}


def verify_runtime(config, pin, root):
    """Refuse a missing or changed executable before running its identity probe."""
    structural = runtime_structure(config, pin)
    if structural["status"] != "recorded":
        raise ValueError(structural["reason"])
    if runtime_identity(config, root) != pin:
        raise ValueError("Pinned project Python changed; no replacement was selected. " + RUNTIME_RECONCILIATION)


def parse_distribution_pin(raw):
    """Parse the complete packaged installation envelope used by runtime and upgrade paths."""
    try:
        pin = json.loads(raw)
    except (TypeError, ValueError) as error:
        raise ValueError("Invalid installed FlightCheck distribution pin") from error
    if (not isinstance(pin, dict) or type(pin.get("schema")) is not int or pin["schema"] != 1
            or pin.get("distribution") != "flightcheck"
            or not isinstance(pin.get("version"), str) or not pin["version"]
            or not isinstance(pin.get("bundle"), str) or not re.fullmatch(r"[a-f0-9]{64}", pin["bundle"])
            or not isinstance(pin.get("source_revision"), str) or not re.fullmatch(r"[a-f0-9]{40}", pin["source_revision"])
            or type(pin.get("development")) is not bool or not isinstance(pin.get("runtime"), dict)):
        raise ValueError("Invalid installed FlightCheck distribution pin")
    return pin


def installed_runtime_pin(module, root, state, *, config_raw=None):
    """Bind the packaged pin to the installed configuration before execution."""
    raw, _ = tx.file_state(module, root, PIN)
    if raw is None:
        raise ValueError("Existing installation differs. Missing packaged FlightCheck distribution pin: " + PIN
                         + ". Preserve the project and restore its recorded pin before running packaged runtime commands. "
                         + "For a genuine direct-source installation, use its installed verifier and source helpers.")
    pin = parse_distribution_pin(raw)
    if pin["source_revision"] != state["source"]["revision"]:
        raise ValueError("Distribution pin and installed source disagree")
    if config_raw is None:
        config_raw = module.safe_path(root, module.CONFIG).read_bytes()
    if sha(config_raw) != state["files"][module.CONFIG]["sha256"]:
        raise ValueError("Modified installed component: " + module.CONFIG)
    verify_runtime(json.loads(config_raw), pin["runtime"], root)
    return pin


def make_plan(module, source, manifest, bundle_id, root, agent, supplied):
    if not isinstance(supplied, dict):
        raise ValueError("Project configuration input must be a JSON object")
    try:
        configuration_input = json.loads(json.dumps(supplied, allow_nan=False))
    except (TypeError, ValueError) as error:
        raise ValueError("Project configuration input must contain only finite JSON values") from error
    if tx.pending(root):
        raise ValueError("An interrupted installation needs flightcheck recover before planning")
    old, _ = tx.file_state(module, root, PIN)
    installed = module.read_state(root)
    if installed:
        installed_runtime_pin(module, root, installed)
    elif old is not None:
        raise ValueError("Preserve and reconcile modified/unmanaged files before applying: " + PIN)
    canonical = module.load_manifest()
    result, config, operations = module.plan_installation(source, root, canonical, agent, configuration_input)
    runtime = runtime_identity(config, root)
    if runtime_structure(config, runtime)["status"] != "recorded":
        raise ValueError("Project runtime changed during setup; preview again")
    pin = {"schema": 1, "distribution": manifest["distribution"], "version": manifest["version"],
           "bundle": bundle_id, "source_revision": manifest["source_revision"],
           "development": manifest["development"], "runtime": runtime}
    after = encoded(pin)
    operations.append({"path": PIN, "before": old, "after": after,
                       "action": "unchanged" if old == after else "update" if old is not None else "create"})
    if installed and any(op["action"] != "unchanged" for op in operations):
        raise ValueError("Existing installation differs. This version supports fresh setup and identical repeats; migrations/upgrades are not supported. Existing files were preserved.")
    repository = module.git(root, "rev-parse", "--git-common-dir")
    repo_path = (root / repository).resolve() if not Path(repository).is_absolute() else Path(repository).resolve()
    document = {"schema": 1, "target": str(root), "repository": str(repo_path), "agent": agent,
                "bundle": bundle_id, "distribution": pin, "source": result["source"], "configuration": config,
                "configuration_input": configuration_input,
                "operations": tx.operation_state(module, root, operations)}
    if result.get("legacy_unmanaged"):
        # Unrecorded files under former skill names are reported, never planned.
        document["legacy_unmanaged"] = result["legacy_unmanaged"]
    return document, operations


def with_digest(document):
    return {**document, "plan_sha256": sha(encoded(document))}


def read_plan(path):
    path = tx.no_links(Path(path).expanduser().absolute())
    value = json.loads(path.read_text())
    digest = value.pop("plan_sha256", None)
    if value.get("schema") != 1 or sha(encoded(value)) != digest:
        raise ValueError("Reviewed plan digest mismatch")
    return value


def terminal_input(prompt):
    return input("\n\n" + prompt)


def ask(label, default=None, *, hint=None):
    prompt = label
    if default is not None:
        prompt += " [" + str(default) + "]"
    if hint:
        prompt += " (" + hint + ")"
    response = terminal_input(prompt + ": ").strip()
    value = response or default
    if not value:
        raise ValueError("A value is required for " + label)
    return value


def is_pytest_fixture(decorator, pytest_modules, fixture_names):
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(target, ast.Name):
        return target.id in fixture_names
    return (isinstance(target, ast.Attribute) and target.attr == "fixture"
            and isinstance(target.value, ast.Name) and target.value.id in pytest_modules)


def test_conventions(path):
    try:
        with path.open("rb") as stream:
            source = stream.read(65_537)
        if len(source) > 65_536:
            return False, False
        module = ast.parse(source)
    except (OSError, SyntaxError, ValueError):
        return False, False
    modules = set()
    cases = set()
    pytest_modules = set()
    fixture_names = set()
    for node in module.body:
        if isinstance(node, ast.Import):
            modules.update(name.asname or name.name for name in node.names if name.name == "unittest")
            pytest_modules.update(name.asname or name.name for name in node.names if name.name == "pytest")
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module == "unittest":
                cases.update(name.asname or name.name for name in node.names if name.name == "TestCase")
            if node.module == "pytest":
                fixture_names.update(name.asname or name.name for name in node.names if name.name == "fixture")
    bindings = set()
    for node in ast.walk(module):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bindings.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bindings.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and node.attr == "__test__":
            bindings.add(node.attr)
        elif isinstance(node, ast.alias):
            bindings.add(node.asname or node.name.split(".", 1)[0])
    # Explicit collection customizations require a manually confirmed check.
    pytest = (
        not bindings.intersection(("__test__", "pytest_plugins", "__getattr__"))
        and any(isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
                and not any(is_pytest_fixture(decorator, pytest_modules, fixture_names)
                            for decorator in node.decorator_list)
                for node in module.body)
    )
    if bindings.intersection(("load_tests", "__getattr__")):
        return False, pytest
    for node in module.body:
        if isinstance(node, ast.ClassDef):
            if not any(isinstance(method, ast.FunctionDef) and method.name.startswith("test")
                       for method in node.body):
                continue
            for base in node.bases:
                if isinstance(base, ast.Name) and base.id in cases:
                    return True, pytest
                if (isinstance(base, ast.Attribute) and base.attr == "TestCase"
                        and isinstance(base.value, ast.Name) and base.value.id in modules):
                    return True, pytest
    return False, pytest


def tracked_regular_files(module, root, *names):
    candidates = set()
    for name in names:
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            continue
        path = root / relative
        if path.is_file() and not any(part.is_symlink() for part in (path, *path.parents) if part != root):
            candidates.add(name)
    if not candidates:
        return set()
    rows = module.git(root, "-c", "core.fsmonitor=false", "--literal-pathspecs",
                      "ls-files", "--stage", "-z", "--", *sorted(candidates))
    files = set()
    for row in filter(None, rows.split("\0")):
        metadata, name = row.split("\t", 1)
        mode, _, stage = metadata.split()
        if name in candidates and mode in ("100644", "100755") and stage == "0":
            files.add(name)
    return files


def discovery_text(path):
    with path.open("rb") as stream:
        raw = stream.read(65_537)
    if len(raw) > 65_536:
        raise ValueError("Discovery input exceeds the inspection limit")
    return raw.decode("utf-8")


def contributor_checkout(module, root):
    if tracked_regular_files(module, root, *CONTRIBUTOR_PATHS) != set(CONTRIBUTOR_PATHS):
        return False
    try:
        project = discovery_text(root / "pyproject.toml")
    except (OSError, ValueError):
        return False
    # Match only the two simple, top-level TOML tables needed for identity.
    # Discovery must also run on Python versions without tomllib.
    sections = re.split(r"(?m)^\s*\[([^\n]+)\][ \t]*(?:#.*)?$", project)
    fields = dict(zip(sections[1::2], sections[2::2]))
    return bool(re.search(r"""(?m)^name\s*=\s*(['"])flightcheck\1\s*(?:#.*)?$""",
                          fields.get("project", ""))
                and re.search(r"""(?m)^flightcheck\s*=\s*(['"])flightcheck_cli\.cli:main\1\s*(?:#.*)?$""",
                              fields.get("project.scripts", "")))


def discovered_argv(module, root, python, argv, *, declared):
    if (not isinstance(argv, list) or not 0 < len(argv) <= 32
            or any(not isinstance(arg, str) or not arg or re.search(r"[\x00-\x1f;&|<>$`*?~{}]", arg)
                   for arg in argv)):
        return None
    if argv == ["git", "diff", "--check"]:
        return argv
    executable, *args = argv
    if executable == "pytest":
        args = ["-m", "pytest", *args]
    elif not re.fullmatch(r"python(?:3(?:\.\d+)?)?", executable):
        if not declared:
            return None
        if executable.startswith("./"):
            name = executable[2:]
            if (name in tracked_regular_files(module, root, name)
                    and os.access(root / name, os.X_OK)):
                return argv
        elif re.fullmatch(r"[a-zA-Z0-9_.-]+", executable) and executable not in {
            "sh", "bash", "dash", "zsh", "fish", "ksh", "env", "sudo",
        } and shutil.which(executable):
            return argv
        return None

    flags = []
    while args and args[0] in ("-B", "-I", "-O", "-u"):
        flags.append(args.pop(0))
    selected_python = str(root / Path(python).expanduser())
    if len(args) >= 2 and args[:2] in (["-m", "unittest"], ["-m", "pytest"]):
        if not declared and not documented_test_args(module, root, args[1], args[2:]):
            return None
        if runner_available(root, selected_python, args[1]):
            return [selected_python, *flags, *args]
    elif args and re.fullmatch(r"(?:[\w.-]+/)*[\w.-]+\.py", args[0]):
        name = args[0].removeprefix("./")
        if ((declared or (len(args) == 1 and re.match(r"^(?:check|test|lint|verify)(?:[_.-]|$)", Path(name).name)))
                and name in tracked_regular_files(module, root, name)):
            return [selected_python, *flags, *args]
    return None


def ordinary_unittest_package(module, root):
    initializer = "tests/__init__.py"
    if not tracked_regular_files(module, root, initializer):
        return False
    try:
        package = ast.parse(discovery_text(root / initializer))
    except (OSError, SyntaxError, ValueError):
        return False
    # Default discovery imports the package before looking for child tests.
    return not package.body or (len(package.body) == 1 and ast.get_docstring(package) is not None)


PYTEST_COMPETING_CONFIGS = (".pytest.ini", "pytest.toml", ".pytest.toml", "tox.ini", "setup.cfg")
PYTEST_CONFIG_FILES = ("pytest.ini", "pyproject.toml", *PYTEST_COMPETING_CONFIGS)


def pytest_collection_supported(root, tracked, paths):
    if any(os.environ.get(name) for name in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONHOME", "PYTHONPATH")):
        return False
    if any(os.path.lexists(root / name) for name in PYTEST_COMPETING_CONFIGS):
        return False
    try:
        evidence, default_paths = pytest_convention(root, tracked, require_readable=True)
        if not evidence and any(os.path.lexists(parent / name) for parent in root.parents
                                for name in (*PYTEST_CONFIG_FILES, "conftest.py")):
            return False
        targets = [root / name for name in paths]
        directories = {parent for target in targets for parent in target.parents if root in parent.parents}
        if paths == ["tests"]:
            directories.add(root / "tests")
        if any(os.path.lexists(directory / name) for directory in directories for name in PYTEST_CONFIG_FILES):
            return False
        if any(os.path.lexists(directory / "conftest.py") for directory in directories | {root}):
            return False
        if paths and paths != ["tests"]:
            return True
        # Directory collection can see hooks below the sampled test files.
        scan = [root / name for name in (paths or default_paths)] or [root]
        remaining = 4096
        while scan:
            directory = scan.pop()
            if directory.is_symlink() or os.path.lexists(directory / "conftest.py"):
                return False
            with os.scandir(directory) as entries:
                for entry in entries:
                    remaining -= 1
                    if remaining < 0:
                        return False
                    if not entry.name.startswith(".") and entry.is_dir():
                        scan.append(Path(entry.path))
    except (OSError, ValueError, AttributeError, configparser.Error):
        return False
    return True


def documented_test_args(module, root, runner, args):
    if runner == "unittest":
        if args not in ([], ["discover", "-s", "tests"]):
            return False
        if not args and not ordinary_unittest_package(module, root):
            return False
        paths = []
    else:
        paths = [arg.removeprefix("./") for arg in args if arg not in ("-q", "-v", "-x", "-qq")]

    tracked = tracked_check_files(module, root)
    if not paths or paths == ["tests"]:
        tests = sorted(name for name in tracked if name.startswith("tests/"))
        if runner == "unittest":
            tests = [name for name in tests if Path(name).stem.isidentifier()]
        candidates = tracked_regular_files(module, root, *tests[:64])
    else:
        if not all(re.fullmatch(r"(?:[\w.-]+/)*test_[\w.-]+\.py", name) for name in paths):
            return False
        candidates = tracked_regular_files(module, root, *paths)
        if candidates != set(paths):
            return False

    if runner == "pytest" and not pytest_collection_supported(root, tracked, paths):
        return False
    convention = 0 if runner == "unittest" else 1
    return any(test_conventions(root / name)[convention] for name in sorted(candidates))


def discover_project_check(module, root, python):
    tracked = tracked_regular_files(module, root, CHECK_DECLARATION, *DEVELOPMENT_DOCS)
    if CHECK_DECLARATION in tracked:
        try:
            value = json.loads(discovery_text(root / CHECK_DECLARATION))
            if (isinstance(value, dict) and value.keys() == {"command", "phase"}
                    and value["phase"] in ("cheap", "authoritative")):
                command = discovered_argv(module, root, python, value["command"], declared=True)
                if command:
                    return command, "tracked " + CHECK_DECLARATION, value["phase"]
        except (OSError, ValueError):
            pass
    # A standalone, single-command shell example is independent of setup
    # statements in the same block. CI jobs may require their own cwd or setup.
    for name in DEVELOPMENT_DOCS:
        if name not in tracked:
            continue
        try:
            content = discovery_text(root / name)
        except (OSError, ValueError):
            continue
        examples = re.finditer(r"(?m)^```(?:sh|bash|shell)[ \t]*\r?\n([^\n]+)\n```[ \t]*$", content)
        for example in islice(examples, 16):
            line = example[1].strip()
            if len(line) > 512 or re.search(r"[\\#()\[\]]", line):
                continue
            try:
                command = discovered_argv(module, root, python, shlex.split(line), declared=False)
            except ValueError:
                continue
            if command:
                return command, "tracked " + name, "authoritative"
    inferred = suggest_project_check(root, python, tracked_check_files(module, root))
    return (*inferred, "authoritative") if inferred else None


def tracked_check_files(module, root):
    try:
        files = module.git(root, "-c", "core.fsmonitor=false", "ls-files", "-z", "--",
                           "pytest.ini", "pyproject.toml", ":(glob)tests/test_*.py")
    except module.SetupError:
        return set()
    return set(files.split("\0")) - {""}


def pytest_convention(root, tracked, *, require_readable=False):
    """Return inference evidence and any explicit default collection roots."""
    config = root / "pytest.ini"
    if "pytest.ini" in tracked or os.path.lexists(config):
        if "pytest.ini" not in tracked or not config.is_file() or config.is_symlink():
            raise ValueError("Pytest configuration is unavailable.")
        with config.open("rb") as stream:
            content = stream.read(65_537)
        if len(content) > 65_536:
            raise ValueError("Pytest configuration exceeds the inspection limit.")
        settings = configparser.ConfigParser(interpolation=None)
        settings.optionxform = str
        settings.read_string(content.decode("utf-8"))
        if not settings.has_section("pytest"):
            raise ValueError("Missing pytest configuration section.")
        options = settings["pytest"]
        if settings.defaults() or set(options) - {"testpaths"}:
            raise ValueError("Custom pytest settings need a manually confirmed check.")
        paths = options["testpaths"].split() if "testpaths" in options else []
        if "testpaths" in options and paths != ["tests"]:
            raise ValueError("Custom pytest settings need a manually confirmed check.")
        return "tracked pytest.ini and tests/test_*.py", paths
    config = root / "pyproject.toml"
    if "pyproject.toml" not in tracked or not config.is_file() or config.is_symlink():
        if require_readable and ("pyproject.toml" in tracked or os.path.lexists(config)):
            raise ValueError("Pytest TOML configuration is unavailable.")
        return None, []
    try:
        import tomllib
    except ImportError:
        if require_readable:
            raise ValueError("Pytest TOML configuration requires tomllib.")
        return None, []
    with config.open("rb") as stream:
        content = stream.read(65_537)
    if len(content) > 65_536:
        raise ValueError("Pytest configuration exceeds the inspection limit.")
    values = tomllib.loads(content.decode())
    pytest = values.get("tool", {}).get("pytest", {})
    options = pytest.get("ini_options", {})
    if require_readable and ("pytest" in values or pytest.keys() - {"ini_options"} or not isinstance(options, dict)):
        raise ValueError("Custom pytest settings need a manually confirmed check.")
    if options == {"testpaths": ["tests"]}:
        return 'tracked pyproject.toml declares pytest testpaths = ["tests"]', options["testpaths"]
    if options:
        raise ValueError("Custom pytest settings need a manually confirmed check.")
    return None, []


def suggest_project_check(root, python, tracked):
    """Recognize bounded tracked Python conventions without executing them."""
    if (root / "tests").is_symlink():
        return None
    competing = (*PYTEST_COMPETING_CONFIGS, "conftest.py", "tests/conftest.py")
    if any(os.path.lexists(root / name) for name in competing):
        return None
    tests = [root / name for name in tracked if name.startswith("tests/")]
    if not 0 < len(tests) <= 32 or any(path.is_symlink() or not path.is_file() for path in tests):
        return None
    try:
        pytest_evidence, _ = pytest_convention(root, tracked)
    except (OSError, ValueError, AttributeError, configparser.Error):
        return None
    unittest_tests, pytest_tests = zip(*(test_conventions(path) for path in tests))
    if pytest_evidence and all(pytest_tests) and not any(unittest_tests):
        if not pytest_collection_supported(root, tracked, []):
            return None
        arguments = ["pytest"]
        evidence = pytest_evidence
    elif not pytest_evidence and all(unittest_tests):
        arguments = ["unittest", "discover", "-s", "tests"]
        evidence = "tracked unittest TestCase files in tests/"
    else:
        return None
    if any(os.environ.get(name) for name in ("PYTHONHOME", "PYTHONPATH")):
        return None
    python = str(root / Path(python).expanduser())
    if runner_available(root, python, arguments[0]):
        return [python, "-B", "-m", *arguments], evidence
    return None


def runner_available(root, python, runner):
    try:
        probe = subprocess.run([python, "-I", "-S", "-B", "-c", CHECK_RUNNER_PROBE, runner], cwd=root,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


def choices(module, root, agent, path, *, interactive):
    if path:
        config = json.loads(tx.no_links(Path(path).expanduser().absolute()).read_text())
        return agent, config
    if module.read_state(root):
        if not agent:
            agent = module.read_state(root)["agent"]
        return agent, json.loads(module.safe_path(root, module.CONFIG).read_text())
    if not interactive:
        raise ValueError("Noninteractive setup requires explicit --agent and --config. Run flightcheck inspect for detected project choices.")
    detected = module.inspect_project(root)
    print(TERMINAL_BANNER)
    print("\n\nThanks for starting FlightCheck configuration! Crew boards first, let's get started:")
    agent = agent or ask("Client (codex, claude, or both)")
    if agent not in ("codex", "claude", "both"):
        raise ValueError("Choose codex, claude, or both")
    existing_python = root / ".venv/bin/python"
    python = str(existing_python) if existing_python.is_file() else str(Path(getattr(sys, "_base_executable", sys.executable)).resolve())
    branch_label = "Actual default branch"
    if detected["default_branch"]:
        branch_label += " (suggested: " + detected["default_branch"] + ")"
    config = {
        "activation": "opt-in",
        "delivery": "No provider writes without owner approval",
        "python": ask("Project Python (existing environment)", python, hint="enter to accept"),
        "default_branch": ask(branch_label, hint="type in the branch name"),
        "evidence_dir": ask("Private evidence directory outside project",
                            str(tx.directory(root, create=False) / "evidence"), hint="enter to accept"),
        "nit_tracker": None,
        "policy_reference": "Existing project instructions and owner-confirmed terminal setup",
        "reviewer_access": "Pending native read-only probe; no automatic grants",
    }
    preview_configuration(agent, config)
    print("Project check: pending. Setup is incomplete.")
    suggested = discover_project_check(module, root, config["python"])
    command = []
    phase = "authoritative"
    if suggested:
        argv, evidence, suggested_phase = suggested
        print("\nDetected project check")
        print("  " + shlex.join(argv))
        print("  Evidence: " + evidence)
        print("  Check phase: " + suggested_phase)
        if terminal_input("Use this project check? [y/N]: ").strip().lower() in ("y", "yes"):
            command, phase = argv, suggested_phase
    if not command:
        command = shlex.split(terminal_input("Existing non-mutating project check command (enter to leave setup pending): "))
        if not command:
            raise ValueError("Setup is pending. To finish setup, rerun flightcheck init with the project's real check, "
                             "use guided flightcheck-init, or pass a private --config file with the check and phase")
        phase = ask("Check phase (cheap or authoritative)", "authoritative", hint="enter to accept")
        if phase not in ("cheap", "authoritative"):
            raise ValueError("Choose cheap or authoritative for the check phase")
    config["checks"] = [{"name": "Project checks", "command": command, "phase": phase}]
    return agent, config


def preview_configuration(agent, config):
    print("Configuration preview (" + agent + ")")
    for label, key in (("Project Python", "python"), ("Default branch", "default_branch"),
                       ("Private evidence directory", "evidence_dir"), ("Activation", "activation"),
                       ("Delivery", "delivery"), ("Project policy", "policy_reference")):
        print("  " + label + ": " + config[key])
    print("  Minor follow-ups: " + (config["nit_tracker"] or "Inherit the main tracker when configured"))
    print("  Reviewer access: " + config.get("reviewer_access", "Pending native read-only probe; no automatic grants"))
    checkout = config.get("checkout_policy", {})
    print("  Checkout: " + checkout.get("mode", "native-choice")
          + (" (Git fallback on)" if checkout.get("git_fallback") else " (Git fallback off)"))
    print("  Status sync: " + config.get("status_sync", {}).get("mode", "disabled"))
    cleanup = config.get("cleanup_policy", {})
    scopes = [label for key, label in (("local_branches", "local branches"), ("remote_branches", "remote branches"),
                                       ("temporary_worktrees", "temporary worktrees")) if cleanup.get(key)]
    print("  Automatic cleanup: " + (", ".join(scopes) if scopes else "Off"))
    for check in config.get("checks", ()):
        print("  " + check["name"] + " (" + check["phase"] + "): " + shlex.join(check["command"]))


def preview(document, operations, json_output):
    if json_output:
        print(json.dumps(with_digest(document), indent=2))
        return
    preview_configuration(document["agent"], document["configuration"])
    print("Plan: " + document["target"] + " (" + document["agent"] + ")")
    for op, row in zip(operations, document["operations"]):
        print("  " + op["action"] + " " + op["path"] + "  " + (row["after"] or row["before"])[:12])
        if op["action"] == "update" and op["path"] in ("AGENTS.md", "CLAUDE.md"):
            print("".join(difflib.unified_diff(op["before"].decode().splitlines(True), op["after"].decode().splitlines(True), fromfile=op["path"], tofile=op["path"])), end="")
    for name in document.get("legacy_unmanaged", ()):
        print("  preserved unmanaged legacy skill file " + name)
    print("Plan SHA-256: " + sha(encoded(document)))


def recover_installation(module, root, *, first_time_only=False):
    with tx.locked(root) as state:
        if tx.pending_migration(state):
            raise ValueError("Interrupted project migration; run flightcheck upgrade recover")
        restored = False
        try:
            record = tx.journal(state)
            if record and record["status"] in ("prepared", "rollback_required"):
                if first_time_only:
                    rows = record.get("files")
                    created = {row["path"] for row in rows or ()
                               if row["before"] is None and row["after"] is not None}
                    if not {module.STATE, PIN} <= created:
                        raise ValueError("Interrupted update; run flightcheck recover before continuing")
                tx.restore(module, root, state, record)
                restored = True
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise ValueError(str(error) + ". Recovery journal and backups retained in " + str(state)) from error
        return restored, {"status": record["status"] if record else "nothing_to_recover",
                          "journal": str(state / "transaction.json")}


def doctor(module, root):
    if tx.pending(root):
        raise ValueError("Interrupted installation; run flightcheck recover before verification")
    state = module.read_state(root)
    if not state:
        raise ValueError("No complete FlightCheck installation found")
    # Verify executable bytes against the recorded installation before importing.
    script = module.safe_path(root, ".flightcheck/install.py")
    expected = state["files"][".flightcheck/install.py"]["sha256"]
    if sha(script.read_bytes()) != expected:
        raise ValueError("Modified installed verifier; refusing execution")
    pin = installed_runtime_pin(module, root, state)
    installed = load_installer(script)
    result = installed.verify(root, installed.load_manifest())
    # Detect a changed observation during the installed smoke check as well.
    if installed_runtime_pin(module, root, state) != pin:
        raise ValueError("Distribution pin changed during verification")
    result["distribution"] = pin
    return result


def execute(root, plan_path, json_output):
    reviewed = read_plan(plan_path)
    if not isinstance(reviewed.get("configuration_input"), dict):
        raise ValueError("Reviewed plan lacks the original configuration input; preview again with this CLI")
    with installer() as (module, source, manifest, identity):
        root = target(module, root)
        if reviewed["target"] != str(root):
            raise ValueError("Reviewed plan targets another project")
        # Recompute under the same lock as the write transaction. No config path
        # is reread: replay the original input so discovered/default provenance
        # is regenerated without trusting caller-supplied normalized metadata.
        with tx.locked(root) as state:
            actual, operations = make_plan(module, source, manifest, identity, root, reviewed["agent"], reviewed["configuration_input"])
            if actual != reviewed:
                raise ValueError("Reviewed plan is stale (source/package, project, configuration, mode or runtime changed); preview again")
            # Keep the same cooperating lock from plan comparison through verify.
            result = tx.apply(module, root, operations, lambda: doctor_during_apply(module, root), state=state)
    result["project"] = str(root)
    result["next"] = ("Start a fresh " + reviewed["agent"] + " session in the project, verify discovery of flightcheck, flightcheck-init, flightcheck-audit and flightcheck-card, and select flightcheck for a flight."
                      " Use flightcheck-init for project setup or installation repair, flightcheck-audit for a read-only audit and flightcheck-card for existing-card recovery; these start no flight. Healthy configured cards still open automatically. Native client/reviewer/browser qualification remains pending.")
    if not json_output:
        print("Setup verified. Open a fresh project session to confirm skill discovery.")
    output(result, json_output)
    return 0


def doctor_during_apply(module, root):
    # The active journal is expected here; never recursively enter doctor/pending.
    state = module.read_state(root)
    pin = installed_runtime_pin(module, root, state)
    result = module.verify(root, module.load_manifest())
    if installed_runtime_pin(module, root, state) != pin:
        raise ValueError("Project runtime changed during installation")
    result["distribution"] = pin
    return result


def output(value, json_output):
    if json_output:
        print(json.dumps(value, indent=2))
    else:
        print(value.get("status", "complete"))
        if "required_components" in value:
            print("Verified components: " + str(value["required_components"]))
        if value.get("next"):
            print(value["next"])
        if value.get("client_qualification"):
            print(value["client_qualification"])


def configuration_integrity(module, root, preimages=None, *, allow_runtime_drift=False):
    """Read-only verification of pinned bytes, retaining the exact validated inputs."""
    observed = {}
    def read(name):
        if name not in observed:
            observed[name] = tx.file_state(module, root, name)
        return observed[name][0]
    state_raw = read(module.STATE)
    if state_raw is None:
        raise ValueError("No complete installation; configure the project before updating it")
    state = json.loads(state_raw)
    if state.get("schema") != 1 or not isinstance(state.get("files"), dict):
        raise ValueError("Unsupported installed state; preserve it and reconcile manually")
    for name, record in state["files"].items():
        raw = read(name)
        if raw is None:
            raise ValueError("Missing installed component: " + name)
        actual = module.block_from(raw) if record["kind"] == "block" else raw
        if sha(actual) != record["sha256"]:
            raise ValueError("Modified installed component: " + name)
    manifest = read(".flightcheck/manifest.json")
    adapter = state.get("configuration_adapter")
    if adapter and (adapter.get("schema") != 1 or not adapter.get("reference") or not adapter.get("source")
                    or adapter.get("workflow_source") != state["source"] or not isinstance(adapter.get("components"), dict)):
        raise ValueError("Invalid explicit configuration-adapter provenance")
    expected_manifest = adapter["manifest_sha256"] if adapter else state["source"]["manifest_sha256"]
    if sha(manifest) != expected_manifest:
        raise ValueError("Installed source manifest identity mismatch")
    installed_manifest = json.loads(manifest)
    required = {row[1] for row in module.selected(installed_manifest, state["agent"])} | {module.CONFIG, ".flightcheck/docs/status.md"}
    if any(row[1] == ".flightcheck/scripts/project_config.py" for row in installed_manifest["files"]):
        required.add(".flightcheck/.gitignore")
    if state["agent"] in ("codex", "both"):
        required.add("AGENTS.md")
    if state["agent"] in ("claude", "both"):
        required.add("CLAUDE.md")
    if set(state["files"]) != required:
        raise ValueError("Installed manifest omits or adds unexpected required components")
    config = json.loads(read(module.CONFIG))
    pin_raw = read(PIN)
    pin = parse_distribution_pin(pin_raw) if pin_raw is not None else None
    if pin is not None:
        runtime_structure(config, pin["runtime"], allow_drift=allow_runtime_drift)
        if pin["source_revision"] != state["source"]["revision"]:
            raise ValueError("Pinned source changed; explicit reconciliation required")
    if preimages is not None:
        preimages.update(observed)
    return state, pin


def configuration_model(module, root, *, allow_runtime_drift=False):
    """Use the verified installed model, including prior supported installations."""
    state, _ = configuration_integrity(module, root, allow_runtime_drift=allow_runtime_drift)
    path = module.safe_path(root, ".flightcheck/scripts/project_config.py")
    if ".flightcheck/scripts/project_config.py" not in state["files"] or not path.is_file():
        raise ValueError("Installed configuration model is unavailable; reconcile explicitly")
    return load_installer(path)


def configuration_adapter_plan(module, root, expected_revision, reference):
    """Explicit, enumerated compatibility update; no workflow/runtime upgrade."""
    validated = {}
    state, pin = configuration_integrity(module, root, preimages=validated)
    helper = ".flightcheck/scripts/project_config.py"
    # Pre-model installations need one explicit adapter migration. The pinned
    # manifest/state must genuinely omit the helper; never execute an extra,
    # undeclared file or treat a missing/tampered declared helper as legacy.
    bootstrap = helper not in state["files"] and not state.get("configuration_adapter")
    if bootstrap:
        if module.safe_path(root, helper).exists():
            raise ValueError("Unrecognized installed configuration model; preserve it and reconcile explicitly")
        revision = sha(validated[module.CONFIG][0])
    else:
        revision = configuration_model(module, root).snapshot(root)["revision"]
    if revision != expected_revision:
        raise ValueError("Stale configuration revision; preview adapter update again")
    module.project_model().text(reference, "explicit adapter-update owner reference")
    source = Path(module.__file__).resolve().parent.parent
    manifest = module.load_manifest()
    identity = module.source_identity(source, manifest)
    selected = {row[0]: row for row in module.selected(manifest, state["agent"])}
    old_manifest = json.loads(validated[".flightcheck/manifest.json"][0])
    merged = {row[1]: row for row in old_manifest["files"]}
    revised = json.loads(encoded(state))
    operations, components = [], {}
    def add(name, data):
        before, mode = tx.file_state(module, root, name)
        if name in validated and (before, mode) != validated[name]:
            raise ValueError("Adapter preimage changed during preview: " + name)
        operations.append({"path": name, "before": before, "after": data,
                           "action": "unchanged" if before == data else "update" if before is not None else "create"})
    for name in ADAPTER_COMPONENTS:
        row = selected[name]; destination = row[1]
        raw = module.safe_path(source, name).read_bytes()
        # These components contain no per-project template substitutions.
        merged[destination] = row
        add(destination, raw)
        components[destination] = sha(raw)
        revised["files"][destination] = {"kind": "file", "sha256": sha(raw), "source": name, "source_sha256": sha(raw)}
    if bootstrap:
        name = ".flightcheck/.gitignore"
        before, _ = tx.file_state(module, root, name)
        raw = before or b""
        if raw and not raw.endswith(b"\n"):
            raw += b"\n"
        raw += b"/project.json\n/docs/status.md\n"
        add(name, raw)
        revised["files"][name] = {"kind": "file", "sha256": sha(raw)}
    updated_manifest = encoded({**old_manifest, "files": list(merged.values())})
    add(".flightcheck/manifest.json", updated_manifest)
    revised["files"][".flightcheck/manifest.json"]["sha256"] = sha(updated_manifest)
    revised["configuration_adapter"] = {"schema": 1, "reference": reference, "source": identity,
                                         "workflow_source": state["source"], "manifest_sha256": sha(updated_manifest), "components": components}
    add(module.STATE, encoded(revised))
    document = {"schema": 1, "kind": "configuration-adapter-v1", "target": str(root), "expected_revision": expected_revision,
                "reference": reference, "adapter_source": identity, "workflow_source": state["source"], "distribution": pin,
                "operations": tx.operation_state(module, root, operations)}
    return document, operations


def configuration_adapter_apply(module, root, reviewed):
    if reviewed.get("kind") != "configuration-adapter-v1" or reviewed.get("target") != str(root):
        raise ValueError("Adapter preview belongs to another operation/project")
    with tx.locked(root) as private:
        actual, operations = configuration_adapter_plan(module, root, reviewed["expected_revision"], reviewed["reference"])
        if actual != reviewed:
            raise ValueError("Adapter preview is stale; preserve concurrent changes and preview again")
        def verify():
            configuration_integrity(module, root)
            if configuration_model(module, root).SETTINGS_SCHEMA != 1:
                raise ValueError("Updated configuration adapter is unavailable")
            return {"status": "configuration_adapter_updated", "revision": reviewed["expected_revision"],
                    "workflow_source": reviewed["workflow_source"], "distribution": reviewed["distribution"]}
        return tx.apply(module, root, operations, verify, state=private)


def configuration_plan(module, root, changes, expected_revision, reference, runtime=None):
    if tx.pending(root):
        raise ValueError("Interrupted update; run flightcheck recover before continuing")
    validated = {}
    state, pin = configuration_integrity(module, root, preimages=validated, allow_runtime_drift=runtime is not None)
    model = configuration_model(module, root, allow_runtime_drift=runtime is not None)
    if getattr(model, "SETTINGS_SCHEMA", None) != 1:
        raise ValueError("Explicit configuration-adapter update required before current configuration writes")
    current = model.snapshot(root)
    if current["revision"] != sha(validated[module.CONFIG][0]):
        raise ValueError("Configuration revision changed after validation; preview again")
    config = model.propose(root, current, changes, expected_revision, reference,
                           **({"runtime_observation": runtime["observed_python"]} if runtime else {}))
    if ("review_policy" in changes and state.get("configuration_adapter")
            and config["review_policy"] != model.normalize_review_policy()):
        # A bounded adapter migration keeps the verified workflow guide and
        # client instructions from their original source. Do not offer a
        # policy those older instructions cannot follow without upgrading them.
        instructions = [".flightcheck/docs/development-workflow.md"]
        if state["agent"] in ("codex", "both"):
            instructions.append(".agents/skills/flightcheck/SKILL.md")
        if state["agent"] in ("claude", "both"):
            instructions.append(".claude/skills/flightcheck/SKILL.md")
        if any(b"handoff.py policy" not in (validated.get(name, (None, None))[0] or b"") for name in instructions):
            raise ValueError("The pinned workflow predates optional review settings. Run an explicit full-project source upgrade before changing the review policy.")
    for name in model.PRIVATE_FILES:
        tracked = module.git(root, "ls-files", "--", name)
        if tracked:
            raise ValueError("Private configuration file is tracked: " + name + "; reconcile publication/index separately before configuration updates")
    after = encoded(config)
    revised_state = json.loads(encoded(state))
    revised_state["files"][module.CONFIG]["sha256"] = sha(after)
    operations = []
    def add(name, data, mode=None):
        before, previous_mode = tx.file_state(module, root, name)
        if name in validated and (before, previous_mode) != validated[name]:
            raise ValueError("Configuration preimage changed after validation: " + name)
        action = "unchanged" if before == data and (mode is None or previous_mode == mode) else "update" if before is not None else "create"
        operations.append({"path": name, "before": before, "after": data, "action": action,
                           **({"after_mode": mode} if mode is not None else {})})
    def managed(name, raw, kind="file", mode=None):
        add(name, raw, mode)
        revised_state["files"][name]["sha256"] = sha(module.block_from(raw) if kind == "block" else raw)
    add(module.CONFIG, after, 0o600)
    status = ".flightcheck/docs/status.md"
    status_raw = validated[status][0]
    if "evidence_dir" in changes:
        old = "FLIGHTCHECK_STATE_DIR=" + shlex.quote(str(Path(current["values"]["evidence_dir"]) / "status-card"))
        new = "FLIGHTCHECK_STATE_DIR=" + shlex.quote(str(Path(config["evidence_dir"]) / "status-card"))
        if status_raw.count(old.encode()) != 1:
            raise ValueError("Private status instructions need explicit reconciliation before changing evidence location")
        status_raw = status_raw.replace(old.encode(), new.encode(), 1)
    if runtime:
        old, new = shlex.quote(current["values"]["python"]).encode(), shlex.quote(config["python"]).encode()
        if status_raw.count(old) != 1:
            raise ValueError("Private status runtime instruction needs explicit reconciliation")
        status_raw = status_raw.replace(old, new, 1)
        revised_pin = json.loads(encoded(pin)) if pin else None
        if revised_pin is None:
            raise ValueError("Runtime reconciliation requires an existing distribution pin")
        revised_pin["runtime"] = runtime["identity"]
        add(PIN, encoded(revised_pin))
    if "nit_tracker" in changes or "resources" in changes:
        paragraph = model.minor_tracker_instructions(config).encode()
        pattern = rb"(?m)^Minor follow-ups use [^\n]*\n?"
        if re.search(pattern, status_raw):
            status_raw = re.sub(pattern, lambda match: paragraph, status_raw)
        else:
            status_raw += b"\n" + paragraph
    managed(status, status_raw, mode=0o600)
    if config["activation"] != current["values"]["activation"]:
        lines = {"opt-in": b"Use FlightCheck when the owner explicitly selects or resumes a bounded flight.",
                 "default-for-coding": b"Use FlightCheck for coding tasks unless the owner explicitly opts out."}
        for name in ("AGENTS.md", "CLAUDE.md"):
            if name not in state["files"]:
                continue
            raw = validated[name][0]
            block = module.block_from(raw)
            old, new = lines[current["values"]["activation"]], lines[config["activation"]]
            if block.count(old) != 1:
                raise ValueError("Managed activation instruction needs explicit reconciliation: " + name)
            managed(name, raw.replace(block, block.replace(old, new, 1), 1), kind="block")
    ignore_path = ".flightcheck/.gitignore"
    before_ignore, ignore_mode = tx.file_state(module, root, ignore_path)
    validated.setdefault(ignore_path, (before_ignore, ignore_mode))
    ignore = before_ignore or b""
    if ignore and not ignore.endswith(b"\n"):
        ignore += b"\n"
    privacy_rules = b"/project.json\n/docs/status.md\n"
    if not ignore.endswith(privacy_rules):
        ignore += privacy_rules
    add(ignore_path, ignore)
    if ignore_path in revised_state["files"]:
        revised_state["files"][ignore_path]["sha256"] = sha(ignore)
    add(module.STATE, encoded(revised_state))
    repository = module.git(root, "rev-parse", "--git-common-dir")
    repository = str((root / repository).resolve())
    plan = {"schema": 1, "kind": "configuration-only-v1", "target": str(root), "repository": repository,
            "expected_revision": expected_revision, "changes": changes, "reference": reference,
            "configuration": config, "source": state["source"], "distribution": pin,
            "operations": tx.operation_state(module, root, operations)}
    if runtime:
        plan["runtime_reconciliation"] = runtime
    for name, expected in validated.items():
        if tx.file_state(module, root, name) != expected:
            raise ValueError("Validated configuration input changed during planning: " + name)
    return plan, operations


def configuration_runtime_plan(module, root, python, expected_revision, reference, *, reviewed=None):
    """Only an explicitly approved terminal operation executes a new runtime."""
    if tx.pending(root):
        raise ValueError("Interrupted update; run flightcheck recover before continuing")
    _, pin = configuration_integrity(module, root, allow_runtime_drift=True)
    if pin is None:
        raise ValueError("Runtime reconciliation requires an existing distribution pin")
    model = configuration_model(module, root, allow_runtime_drift=True)
    if getattr(model, "SETTINGS_SCHEMA", None) != 1:
        raise ValueError("Explicit configuration-adapter update required before runtime reconciliation")
    current = model.snapshot(root)
    if current["revision"] != expected_revision:
        raise ValueError("Stale configuration revision; read current configuration and preview again")
    model.text(reference, "update confirmation reference")
    values = current["values"]
    values["python"] = str(Path(python).expanduser().absolute())
    if reviewed is not None:
        proposed = reviewed["configuration"]
        approved = reviewed["runtime_reconciliation"]
        if (reviewed["distribution"] != pin or proposed["python"] != values["python"]
                or approved["observed_python"] != proposed["observed_python"] or approved["reference"] != reference):
            raise ValueError("Reviewed runtime configuration is stale; preview again")
        # An apply authorizes only the executable identity from the reviewed
        # preview. Detect changed bytes or resolved target before any probe.
        structural = runtime_structure(proposed, approved["identity"], allow_drift=True)
        if structural["status"] != "recorded":
            raise ValueError("Reviewed runtime executable changed; preview again. " + structural["reason"])
    observed = model.normalize(root, values, trusted_metadata=True, probe_runtime=True)
    identity = runtime_identity(observed, root)
    if runtime_structure(observed, identity)["status"] != "recorded":
        raise ValueError("Proposed runtime changed during validation; preview again")
    runtime = {"observed_python": observed["observed_python"], "identity": identity, "reference": reference}
    return configuration_plan(module, root, {"python": observed["python"]}, expected_revision, reference, runtime=runtime)


def configuration_registry(module, root, registry=None):
    """The existing clone-scoped Registry locator, never another defaults store."""
    if registry is not None:
        return tx.no_links(Path(registry).expanduser().absolute())
    common = module.git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    base = Path(os.environ.get("FLIGHTCHECK_STATE_DIR") or (Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "flightcheck"))
    if not base.is_absolute() or root in (base.resolve(), *base.resolve().parents):
        raise ValueError("Keep the project Registry outside the checkout")
    return tx.no_links(base / sha(os.fsencode(Path(common).resolve()))[:24] / "flight-associations")


def configuration_apply(module, root, reviewed, allow_runtime_execution=False, registry=None, *, adoption=True, flight=None, authorize=None):
    if reviewed.get("kind") != "configuration-only-v1" or reviewed.get("target") != str(root):
        raise ValueError("Reviewed configuration plan targets another project or operation")
    with tx.locked(root) as private:
        if authorize is not None:
            authorize()  # Recheck browser policy/session at the serialized commit boundary.
        if reviewed.get("runtime_reconciliation"):
            if not allow_runtime_execution:
                raise ValueError("Runtime reconciliation requires explicit terminal --execute-approved-runtime; unavailable through Settings Save")
            actual, operations = configuration_runtime_plan(module, root, reviewed["changes"]["python"],
                                                            reviewed["expected_revision"], reviewed["reference"], reviewed=reviewed)
        else:
            actual, operations = configuration_plan(module, root, reviewed["changes"], reviewed["expected_revision"], reviewed["reference"])
        if actual != reviewed:
            raise ValueError("Reviewed configuration plan is stale; preview again")
        adoption_result = {"queued": [], "deferred": []}
        if adoption:
            # This is inside the existing project transaction lock, after the
            # exact stale-plan check. A failed Save can leave only an unmatched
            # intent; it cannot publish another configuration or grant rights.
            associations = load_installer(root / ".flightcheck/scripts/flight_associations.py")
            if not hasattr(associations.Registry, "queue_configuration"):
                raise ValueError("Explicit configuration-adapter update required for project settings adoption")
            locator = associations.Registry(configuration_registry(module, root, registry))
            target_revision = sha(module.project_model(root).encoded(reviewed["configuration"]))
            # Appearance is projected immediately; review preferences are for
            # future flights. Carry earlier pending workflow decisions across
            # these revisions without granting a new active-flight adoption.
            future_only = set(reviewed["changes"]) <= {"card_theme", "review_policy"}
            carry = {"carry_from_revision": reviewed["expected_revision"]} if future_only else {}
            adoption_result = locator.queue_configuration(root, target_revision, reviewed["reference"],
                                                           transaction_state=private, flight=flight, **carry)
        def verify_configuration():
            state, pin = configuration_integrity(module, root)
            if reviewed.get("runtime_reconciliation"):
                if pin is None or pin["runtime"] != reviewed["runtime_reconciliation"]["identity"]:
                    raise ValueError("Runtime publication did not match the reviewed pin")
                installed_runtime_pin(module, root, state)
            model = configuration_model(module, root)
            for name in model.PRIVATE_FILES:
                if stat.S_IMODE(module.safe_path(root, name).stat().st_mode) != 0o600:
                    raise ValueError("Private file mode was not applied: " + name)
                if module.git(root, "check-ignore", "--no-index", "--", name) != name:
                    raise ValueError("Private file is not ignored: " + name)
            result = model.snapshot(root)
            if result["values"] != reviewed["configuration"]:
                raise ValueError("Configuration publication did not match reviewed values")
            return {"status": "configuration_updated", **result, "adoption": adoption_result}
        return tx.apply(module, root, operations, verify_configuration, state=private)


def configuration_main(argv, engine=None):
    parser = argparse.ArgumentParser(description="Read or explicitly update project configuration; workflow/runtime remain pinned")
    parser.add_argument("action", choices=("read", "preview", "adapter-preview", "runtime-preview", "apply", "recover"))
    parser.add_argument("target", nargs="?", default=".")
    parser.add_argument("--shared", action="store_true", help="Allowlisted policy projection; omits host values and free-form references")
    parser.add_argument("--changes", help="JSON object of supported configuration changes")
    parser.add_argument("--expected-revision")
    parser.add_argument("--reference", help="Owner configuration-update confirmation reference")
    parser.add_argument("--plan", help="Save private review plan outside project")
    parser.add_argument("--apply", metavar="PLAN")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--python", help="Explicitly approved existing interpreter for runtime-preview only")
    parser.add_argument("--execute-approved-runtime", action="store_true", help="Explicit terminal authority to execute the selected runtime probes")
    args = parser.parse_args(argv)
    try:
        if engine is None:
            with installer() as (module, source, manifest, identity):
                return configuration_main(argv, engine=module)
        root = target(engine, args.target)
        if args.action == "adapter-preview":
            if not all((args.expected_revision, args.reference)) or any((args.shared, args.changes, args.apply, args.python, args.execute_approved_runtime)):
                raise ValueError("adapter-preview requires expected revision and explicit owner reference only")
            document, _ = configuration_adapter_plan(engine, root, args.expected_revision, args.reference)
            path = tx.no_links(Path(args.plan).expanduser().absolute()) if args.plan else tx.directory(root) / ("adapter-" + sha(encoded(document)) + ".json")
            if root == path or root in path.parents:
                raise ValueError("Keep adapter review plans outside the project")
            tx.private_dir(path.parent); tx.atomic(path, encoded(with_digest(document)))
            output({"status": "configuration_adapter_preview", "plan": str(path), **with_digest(document)}, True)
            return 0
        if (args.python or args.execute_approved_runtime) and args.action not in ("runtime-preview", "apply"):
            raise ValueError("Runtime execution is unavailable for configuration read/preview/recover")
        if args.action == "runtime-preview":
            if not all((args.python, args.execute_approved_runtime, args.expected_revision, args.reference)) or any((args.shared, args.changes, args.apply)):
                raise ValueError("runtime-preview requires --python, --execute-approved-runtime, expected revision and explicit owner reference")
            document, _ = configuration_runtime_plan(engine, root, args.python, args.expected_revision, args.reference)
            path = tx.no_links(Path(args.plan).expanduser().absolute()) if args.plan else tx.directory(root) / ("configuration-" + sha(encoded(document)) + ".json")
            if root == path or root in path.parents:
                raise ValueError("Keep runtime review plans outside the project")
            tx.private_dir(path.parent); tx.atomic(path, encoded(with_digest(document)))
            output({"status": "runtime_preview", "plan": str(path), **with_digest(document)}, True)
            return 0
        if args.action == "recover":
            if any((args.shared, args.changes, args.expected_revision, args.reference, args.plan, args.apply)):
                raise ValueError("Recover accepts only target and --json")
            with tx.locked(root) as state:
                record = tx.journal(state)
                if record and record["status"] in ("prepared", "rollback_required"):
                    tx.restore(engine, root, state, record)
                result = {"status": record["status"] if record else "nothing_to_recover"}
            output(result, True)
            return 0
        if args.action == "read":
            if any((args.changes, args.expected_revision, args.reference, args.plan, args.apply)):
                raise ValueError("Read accepts only --shared and --json")
            if tx.pending(root):
                raise ValueError("Interrupted update; run flightcheck recover before reading configuration")
            configuration_integrity(engine, root)
            model = configuration_model(engine, root)
            result = model.snapshot(root)
            result["values"] = model.normalize(root, result["values"], trusted_metadata=True, probe_runtime=False)
            if not args.shared:
                _, pin = configuration_integrity(engine, root)
                result["runtime"] = runtime_structure(result["values"], pin["runtime"]) if pin else {"status": "unconfigured"}
            if args.shared:
                result["values"] = model.shared(result["values"])
            output({"status": "configuration", **result}, True)
            return 0
        if args.shared:
            raise ValueError("--shared applies only to read")
        if args.action == "apply":
            if not args.apply or any((args.changes, args.expected_revision, args.reference, args.plan)):
                raise ValueError("Apply requires only --apply PLAN")
            if args.python:
                raise ValueError("Apply reads its runtime only from the reviewed plan")
            reviewed = read_plan(args.apply)
            if reviewed.get("kind") == "configuration-adapter-v1":
                if args.execute_approved_runtime:
                    raise ValueError("Adapter update cannot grant runtime execution")
                result = configuration_adapter_apply(engine, root, reviewed)
            else:
                result = configuration_apply(engine, root, reviewed, allow_runtime_execution=args.execute_approved_runtime)
            output(result, True)
            return 0
        if args.apply or not all((args.changes, args.expected_revision, args.reference)):
            raise ValueError("Preview requires --changes, --expected-revision and --reference")
        changes = json.loads(tx.no_links(Path(args.changes).expanduser().absolute()).read_bytes())
        document, operations = configuration_plan(engine, root, changes, args.expected_revision, args.reference)
        path = tx.no_links(Path(args.plan).expanduser().absolute()) if args.plan else tx.directory(root) / ("configuration-" + sha(encoded(document)) + ".json")
        if root == path or root in path.parents:
            raise ValueError("Keep configuration review plans outside the project")
        tx.private_dir(path.parent)
        tx.atomic(path, encoded(with_digest(document)))
        output({"status": "configuration_preview", "plan": str(path), **with_digest(document)}, True)
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        output({"status": "incomplete", "error": str(error)}, True)
        return 1


def main(argv=None):
    os.umask(0o077)
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "benchmark":
        from .benchmark_cli import main as benchmark_main
        return benchmark_main(argv[1:])
    if argv and argv[0] == "upgrade":
        from .upgrade import main as upgrade_main
        return upgrade_main(argv[1:])
    if argv and argv[0] == "config":
        return configuration_main(argv[1:])
    if argv and argv[0] == "settings":
        from .settings import main as settings_main
        with installer() as (module, source, manifest, identity):
            return settings_main(argv[1:], engine=module)
    if argv and argv[0] in ("checkout", "lifecycle", "audit", "status-sync"):
        try:
            with installer() as (module, source, manifest, identity):
                operation = getattr(module, argv[0].replace("-", "_") + "_main", None)
                if operation is None:
                    raise ValueError("Operation is unavailable in the selected pinned source")
                return operation(argv[1:])
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            output({"status": "incomplete", "error": str(error)}, True)
            return 1
    if argv and argv[0] == "card":
        from .card import main as card_main
        return card_main(argv[1:])
    parser = argparse.ArgumentParser(description="Run from your normal terminal to configure FlightCheck. No project changes occur when installing the application.")
    parser.add_argument("--version", action="version", version="flightcheck " + metadata.version("flightcheck"))
    parser.add_argument("command", choices=("inspect", "init", "doctor", "recover", "card", "checkout", "lifecycle", "audit", "status-sync"))
    parser.add_argument("target", nargs="?", default=".")
    parser.add_argument("--agent", choices=("codex", "claude", "both"))
    parser.add_argument("--config", help="Reviewed project configuration JSON")
    parser.add_argument("--plan", help="Write a preview plan outside the project")
    parser.add_argument("--apply", metavar="PLAN", help="Apply exactly this reviewed plan; never an implicit upgrade")
    parser.add_argument("--json", action="store_true", help="Structured output")
    args = parser.parse_args(argv)
    if args.command == "card":
        parser.error("Use flightcheck card [prepare|check|connect] followed by card options")
    try:
        if os.name != "posix" or sys.version_info < (3, 9):
            raise ValueError("Use Python 3.9+ on POSIX; native Windows is not supported")
        if args.command != "init" and any((args.agent, args.config, args.plan, args.apply)):
            raise ValueError("Setup options apply only to init")
        if args.apply:
            if any((args.agent, args.config, args.plan)):
                raise ValueError("--apply uses only the saved reviewed plan; do not override it")
            return execute(args.target, args.apply, args.json)
        with installer() as (module, source, manifest, identity):
            root = target(module, args.target)
            if args.command == "inspect":
                result = module.inspect_project(root)
                if args.json:
                    output(result, True)
                else:
                    print(json.dumps(result, indent=2))
                return 0
            if args.command == "doctor":
                output(doctor(module, root), args.json)
                return 0
            if args.command == "recover":
                _, result = recover_installation(module, root)
                output(result, args.json)
                return 0
            if contributor_checkout(module, root):
                raise ValueError("FlightCheck contributor checkout: follow AGENTS.md and CONTRIBUTING.md for contributor setup")
            interactive = sys.stdin.isatty() and not args.json
            if interactive and not args.plan:
                if tx.directory(root, create=False).exists():
                    restored, _ = recover_installation(module, root, first_time_only=True)
                    if restored:
                        print("Rolled back interrupted first-time setup. Review a fresh preview before applying.")
            elif tx.pending(root):
                raise ValueError("Interrupted installation; run flightcheck recover before planning")
            agent, supplied = choices(module, root, args.agent, args.config, interactive=interactive)
            document, operations = make_plan(module, source, manifest, identity, root, agent, supplied)
            if args.plan:
                path = tx.no_links(Path(args.plan).expanduser().absolute())
                if root == path or root in path.parents:
                    raise ValueError("Keep the review plan outside the target project")
                tx.private_dir(path.parent)
            else:
                path = tx.directory(root) / ("plan-" + sha(encoded(document)) + ".json")
            tx.atomic(path, encoded(with_digest(document)))
            preview(document, operations, args.json)
            if not args.json:
                print("Saved plan: " + str(path))
                print("Apply: flightcheck init " + shlex.quote(str(root)) + " --apply " + shlex.quote(str(path)))
            if interactive and not args.plan and terminal_input("Apply this complete installation? [y/N]: ").strip().lower() in ("y", "yes"):
                return execute(root, path, False)
            return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        message = str(error)
        if isinstance(error, PermissionError) or isinstance(error.__cause__, PermissionError):
            message += ". Run the installer in a normal terminal outside the AI command sandbox; do not omit protected adapters or change global sandbox settings."
        if args.json:
            print(json.dumps({"status": "incomplete", "error": message}))
        else:
            print("incomplete: " + message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
