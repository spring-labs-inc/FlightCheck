"""Record comprehensive FlightCheck qualification with two isolated pytest shards."""

import argparse
import contextlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import stat
import subprocess
import sys
import sysconfig
import tempfile
import time
import uuid

from qualification_evidence import partition, read_json, sha256, verify, verify_external_runtime_binding, verify_local_runtime_cleanup, write_json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "status-card"))
import runtime_resources

NATIVE_ARGS = ("-v", "-p", "no:cacheprovider", "--durations=0", "tests")
SOURCES = ("tests", "workflow/tests")
GATE = "contributor-suite"
SCOPE = "Comprehensive standalone exact-inventory two-shard qualification"
ARTIFACTS = (
    "coverage.json", "spec.json", "manifest.json", "collection.json", "collection.log",
    "shard-1.json", "shard-1-phases.json", "shard-1.log",
    "shard-2.json", "shard-2-phases.json", "shard-2.log", "aggregate.json", "runtime-cleanup.json", "runtime-plan.json",
)
INHERITED = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
STATE_DIRS = {
    "HOME": "home", "TMPDIR": "tmp", "XDG_STATE_HOME": "state", "XDG_CONFIG_HOME": "config",
    "XDG_CACHE_HOME": "cache", "XDG_DATA_HOME": "data", "FLIGHTCHECK_STATE_DIR": "registry",
    "FLIGHTCHECK_INSTALLER_STATE_DIR": "installer", "PIP_CACHE_DIR": "pip-cache",
    "PIPX_HOME": "pipx", "PIPX_BIN_DIR": "pipx-bin", "GH_CONFIG_DIR": "gh",
}
POLICY = {"scope": list(NATIVE_ARGS), "shards": 2, "plugins_auto_loaded": False,
          "serial_workers": True, "git": "independent-clones", "umask": "022",
          "runtime_cleanup": "registered-v5"}


def ambient():
    return {key: os.environ[key] for key in INHERITED if key in os.environ}


def git(root, *args):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(root), *args],
        stdin=subprocess.DEVNULL, capture_output=True, env=dict(ambient(), **GIT_ENV),
    )
    if result.returncode:
        raise ValueError(f"Git {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode().strip()


def effective_inputs(root):
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root.resolve():
        raise ValueError("Run qualification from the root of the FlightCheck checkout")
    if git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("Comprehensive qualification requires a clean, committed candidate")
    # Tests can extend sys.path in the worker, including setuptools' vendored
    # imports. Reobserve the same interpreter installation before and after pytest.
    package_roots = list(dict.fromkeys(sysconfig.get_path(key) for key in ("purelib", "platlib")))
    python_packages = {}
    for distribution in importlib.metadata.distributions(path=package_roots):
        name = distribution.metadata["Name"]
        if name:
            python_packages.setdefault(name, distribution.version)
    if python_packages.get("pytest") != "9.2.0":
        raise ValueError("Use the pinned contributor tools in requirements.dev.txt")
    commands = {}
    for name in ("git", "node", "pipx"):
        path = shutil.which(name)
        if path:
            resolved = Path(path).resolve()
            commands[name] = {"path": str(resolved), "sha256": sha256(resolved)}
    runtime = {"python": sys.version, "interpreter": sys.executable,
               "interpreter_sha256": sha256(Path(sys.executable).resolve()),
               "platform": platform.platform(), "package_roots": package_roots,
               "packages": python_packages, "commands": commands}
    return {"candidate": git(root, "rev-parse", "HEAD"),
            "tree": git(root, "rev-parse", "HEAD^{tree}"),
            "runtime": runtime, "policy": POLICY, "environment": ambient(),
            "timings_sha256": sha256(root / "tools" / "qualification_timings.json")}


def isolated_clone(source, scratch, candidate):
    scratch.mkdir(mode=0o700)
    env = dict(ambient(), **GIT_ENV, PYTHONDONTWRITEBYTECODE="1",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONNOUSERSITE="1", PIP_CONFIG_FILE=os.devnull)
    for name, basename in STATE_DIRS.items():
        directory = scratch / basename
        directory.mkdir(mode=0o700)
        env[name] = str(directory)
    global_config = scratch / "git-config"
    global_config.touch(mode=0o600)
    env["GIT_CONFIG_GLOBAL"] = str(global_config)
    # Local upload-pack copies object data. Remove the source remote before
    # fixtures get a writable repository and run their own Git operations.
    worktree = scratch / "source"
    git(source, "clone", "--quiet", "--no-local", "--no-checkout", "--template=",
        "--config", f"core.hooksPath={os.devnull}", "--", str(source), str(worktree))
    git(worktree, "checkout", "--quiet", "--detach", candidate)
    git(worktree, "remote", "remove", "origin")
    env["FLIGHTCHECK_REPORT_DIR"] = str(scratch)
    return worktree, env


def directory_identity(path):
    path = Path(path)
    metadata = path.lstat()
    if (path != path.resolve() or not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) & 0o077):
        raise ValueError("Runtime scratch/ledger is not the exact private directory: " + str(path))
    return {"device": metadata.st_dev, "inode": metadata.st_ino, "uid": metadata.st_uid}


class RuntimePlan:
    """Retain original disposable directory and native worker lifetimes."""

    def __init__(self, root, output, scratch, attempt, inputs, controller):
        self.path = output / "runtime-plan.json"
        self.data = {"schema": 2, "attempt": attempt, "candidate": inputs["candidate"],
                     "scratch": str(scratch), "scratch_identity": directory_identity(scratch),
                     "host": platform.node(), "uid": os.geteuid(), "checkout": str(root),
                     "common_dir": git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"),
                     "runtime_policy": inputs["policy"]["runtime_cleanup"],
                     "controller": controller, "ledgers": {}, "scopes": {}, "workers": {}}
        self.save()
        for name in ("c", "1", "2"):
            ledger = runtime_resources.private_directory(output / "runtime-resources" / name)
            runtime_resources.external_generation_index(ledger, scratch / name, initialize=True)
            self.data["ledgers"][name] = {"path": str(ledger), "identity": directory_identity(ledger)}
            self.save()

    def save(self):
        write_json(self.path, self.data)

    def prepared(self, scratch):
        self.data["scopes"][scratch.name] = directory_identity(scratch)
        self.save()

    def starting(self, name):
        self.data["workers"][name] = {"state": "starting"}
        self.save()

    def started(self, name, process):
        identity = runtime_resources.process_identity(process.pid)
        if identity is None:
            code = process.poll()
            if code is None:
                raise ValueError("Native worker identity could not be established")
            self.terminal(name, code)
        else:
            self.data["workers"][name] = {"state": "running", "process": identity}
            self.save()

    def terminal(self, name, code):
        self.data["workers"][name].update(state="terminal", exit_code=code)
        self.save()


def verified_prior_removal(plan, output):
    """An absent pathname is completion only with a retained verified removal."""
    reports = [output / "runtime-cleanup.json", *sorted(output.glob("runtime-recovery-*.json"))]
    for path in reports:
        try:
            report = read_json(path)
            if (report.get("schema") != 1 or report.get("attempt") != plan["attempt"]
                    or report.get("scratch") != plan["scratch"] or report.get("clean") is not True
                    or report.get("blockers") != [] or report.get("scratch_disposition") != "removed"):
                continue
            if plan.get("runtime_policy") in ("registered-v4", "registered-v5") or "local_scopes" in report:
                verify_local_runtime_cleanup(report, Path(plan["scratch"]), set(), plan["host"])
            if plan.get("runtime_policy") == "registered-v5":
                if len(report.get("scopes", [])) != 3:
                    continue
                for name, scope in zip(("c", "1", "2"), report["scopes"]):
                    verify_external_runtime_binding(output, plan, scope, name)
            return True
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return False


def plan_observation(plan, output, scratch):
    """Return concrete blockers before any cooperative stop or scratch removal."""
    blockers = []
    workers = []
    try:
        scratch_identity = directory_identity(scratch)
        if scratch_identity != plan["scratch_identity"]:
            blockers.append("Original scratch directory identity changed")
    except FileNotFoundError:
        if not verified_prior_removal(plan, output):
            blockers.append("Original runtime scratch is absent without a verified prior removal")
    except (OSError, ValueError, KeyError) as error:
        blockers.append("Original scratch identity unavailable: " + str(error))
    for name in ("c", "1", "2"):
        scope = scratch / name
        ledger = output / "runtime-resources" / name
        try:
            saved = plan["ledgers"][name]
            if saved != {"path": str(ledger), "identity": directory_identity(ledger)}:
                blockers.append("Original runtime ledger identity changed: " + name)
            runtime_resources.external_generation_index(ledger, scope, required=plan.get("runtime_policy") == "registered-v5")
        except (OSError, ValueError, KeyError, TypeError) as error:
            blockers.append("Required runtime ledger unavailable: " + name + ": " + str(error))
        try:
            scope_identity = directory_identity(scope)
            if plan["scopes"].get(name) != scope_identity:
                blockers.append("Native shard scratch identity changed or was never recorded: " + name)
        except FileNotFoundError:
            if scratch.exists() and name in plan.get("scopes", {}):
                blockers.append("Recorded native shard scratch is missing: " + name)
        except (OSError, ValueError, KeyError) as error:
            blockers.append("Native shard scratch identity unavailable: " + str(error))
        worker = plan.get("workers", {}).get(name)
        if worker is None:
            continue
        state = worker.get("state")
        if state == "terminal" and type(worker.get("exit_code")) is int:
            workers.append({"scope": name, "state": "terminal", "record": worker})
            continue
        if state == "running" and isinstance(worker.get("process"), dict):
            original = worker["process"]
            try:
                current = runtime_resources.process_identity(original["pid"])
                if current is None:
                    workers.append({"scope": name, "state": "observed_absent", "record": worker})
                    continue
                if current == original:
                    blockers.append("Native worker remains live: " + name)
                else:
                    blockers.append("Native worker process identity changed: " + name)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                blockers.append("Native worker identity unavailable: " + str(error))
        else:
            blockers.append("Native worker launch was not reconciled: " + name)
        workers.append({"scope": name, "state": "unresolved", "record": worker})
    return blockers, workers


class Children:
    """Track process-group exits and forward controller interrupts."""

    def __init__(self, plan=None):
        self.plan = plan
        self.jobs = []
        self.interrupt = None
        self.interrupted_at = None

    def __enter__(self):
        self.previous = {sig: signal.signal(sig, self.stop) for sig in (signal.SIGINT, signal.SIGTERM)}
        return self

    @staticmethod
    def signal(job, value):
        if job["process"] is not None:
            try:
                os.killpg(job["process"].pid, value)
            except ProcessLookupError:
                pass

    def stop(self, sig, _frame):
        if self.interrupt is None:
            self.interrupt = sig
            self.interrupted_at = time.monotonic()
            for job in self.jobs:
                if job["exit_code"] is None:
                    self.signal(job, signal.SIGINT)

    def start(self, command, cwd, env, log):
        job = {"process": None, "exit_code": None, "began": time.monotonic(),
               "started_at": time.time(), "duration_seconds": None}
        self.jobs.append(job)
        if self.plan:
            job["scope"] = Path(cwd).parent.name
            self.plan.starting(job["scope"])
        with log.open("xb") as stream:
            try:
                if self.interrupt is not None:
                    raise InterruptedError("Controller was interrupted before starting this worker")
                job["process"] = subprocess.Popen(
                    command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=stream,
                    stderr=subprocess.STDOUT, start_new_session=True, umask=0o022,
                )
                if self.plan:
                    self.plan.started(job["scope"], job["process"])
                if self.interrupt is not None:
                    self.signal(job, signal.SIGINT)
            except OSError as error:
                if job["process"] is not None:
                    raise  # Keep the live Popen handle for Children.__exit__.
                stream.write((str(error) + "\n").encode())
                job["exit_code"] = 127
                job["duration_seconds"] = time.monotonic() - job["began"]
                if self.plan and job["process"] is None:
                    self.plan.terminal(job["scope"], 127)
        return job

    def wait(self, jobs):
        pending = [job for job in jobs if job["process"] is not None and job["exit_code"] is None]
        while pending:
            survivors = []
            for job in pending:
                code = job["process"].poll()
                if code is None:
                    if self.interrupted_at is not None and time.monotonic() - self.interrupted_at > 10:
                        self.signal(job, signal.SIGKILL)
                    survivors.append(job)
                else:
                    job["exit_code"] = code
                    job["duration_seconds"] = time.monotonic() - job["began"]
                    if self.plan:
                        self.plan.terminal(job["scope"], code)
            pending = survivors
            if pending:
                time.sleep(0.05)

    def __exit__(self, *_):
        try:
            for job in self.jobs:
                if job["exit_code"] is None:
                    self.signal(job, signal.SIGKILL)
            self.wait(self.jobs)
        finally:
            for sig, handler in self.previous.items():
                signal.signal(sig, handler)


def prepare_worker(root, scratch, log, request, shard=None, plan=None):
    cwd, env = isolated_clone(root, scratch, request["inputs"]["candidate"])
    ledger = runtime_resources.private_directory(log.parent / "runtime-resources" / scratch.name)
    if plan:
        plan.prepared(scratch)
    env.update({runtime_resources.SCOPE: str(scratch.resolve()), runtime_resources.LEDGER: str(ledger),
                runtime_resources.LEDGER_IDENTITY: json.dumps(runtime_resources.owner_identity(ledger)),
                runtime_resources.EXTERNAL_BINDING_REQUIRED: str(ledger)})
    target = scratch / "request.json"
    write_json(target, request)
    target.chmod(0o400)
    command = [sys.executable, "-B", "-s", "tools/qualification_worker.py", str(scratch)]
    if shard is not None:
        command.extend(("--shard", str(shard)))
    return command, cwd, env, log


def native_report(scratch):
    path = scratch / "native.json"
    if not path.is_file():
        return {}
    return read_json(path)


def collect(root, output, scratch, attempt, inputs, children):
    log = output / "collection.log"
    job = children.start(*prepare_worker(root, scratch, log, {"attempt": attempt, "inputs": inputs}, plan=children.plan))
    children.wait([job])
    data = native_report(scratch)
    spec = scratch / "spec.json"
    if spec.is_file():
        shutil.copyfile(spec, output / "spec.json")
    packet = dict(data, exit_code=job["exit_code"], log_sha256=sha256(log),
                  log_bytes=log.stat().st_size, duration_seconds=job["duration_seconds"])
    write_json(output / "collection.json", packet)
    if (job["exit_code"] != 0 or data.get("pytest_exit_code") != 0
            or data.get("spec_changed") is not False or children.interrupt
            or data.get("inputs") != inputs or data.get("attempt") != attempt
            or not isinstance(data.get("plugins"), list) or not data["plugins"]
            or data.get("spec_sha256") != sha256(output / "spec.json")):
        raise ValueError("Native inventory did not collect successfully")
    inventory = data["inventory"]
    timing_data = read_json(root / "tools" / "qualification_timings.json")
    timings = {node: timing_data["nodes"].get(node, timing_data["modules"].get(
        node.split("::", 1)[0], timing_data["default_seconds"])) for node in inventory}
    assignments, estimates = partition(inventory, timings)
    manifest = {"schema": 1, "attempt": attempt, "inputs": inputs, "inventory": inventory,
                "assignments": assignments, "estimates_seconds": estimates,
                "collection_sha256": sha256(output / "collection.json")}
    write_json(output / "manifest.json", manifest)
    return manifest


def shard_receipt(output, scratch, attempt, number, request_sha, job, controller_interrupt):
    stem = f"shard-{number}"
    log = output / (stem + ".log")
    phases = output / (stem + "-phases.json")
    native = scratch / "native.json"
    if native.is_file():
        shutil.copyfile(native, phases)
    data = native_report(scratch)
    code = job["exit_code"]
    if controller_interrupt or code < 0 or code in (130, 143) or data.get("interrupted"):
        status = "interrupted"
    elif job["process"] is None:
        status = "unavailable"
    else:
        status = "finished"
    write_json(output / (stem + ".json"), {
        "schema": 1, "attempt": attempt, "shard": number, "manifest_sha256": request_sha,
        "status": status, "exit_code": code, "phases_sha256": sha256(phases) if phases.is_file() else None,
        "log_sha256": sha256(log), "log_bytes": log.stat().st_size,
        "started_at": job["started_at"], "finished_at": job["started_at"] + job["duration_seconds"],
        "duration_seconds": job["duration_seconds"], "worktree": str(scratch / "source"),
        "state_directories": {key: str(scratch / name) for key, name in STATE_DIRS.items()},
    })


def brief_error(error):
    return " ".join(str(error).split())[:300]


def local_scope_observations(scratch, *, stop=False):
    return [runtime_resources.reconcile_local_scope(scratch / name, stop=stop) for name in ("c", "1", "2")]


def cleanup_runtime_root(output, scratch, attempt, *, report_name="runtime-cleanup.json"):
    """Verify the original scope and complete ledger before any disposal."""
    plan = read_json(output / "runtime-plan.json")
    if plan.get("schema") != 2 or plan.get("attempt") != attempt or plan.get("scratch") != str(scratch):
        raise ValueError("Exact current qualification runtime plan is required")
    blockers, workers = plan_observation(plan, output, scratch)
    ledger = output / "runtime-resources"
    scopes = []
    for name in ("c", "1", "2"):
        scope = scratch / name
        try:
            expected = plan["ledgers"][name]
            if expected != {"path": str(ledger / name), "identity": directory_identity(ledger / name)}:
                raise ValueError("Original runtime ledger identity changed")
            binding = runtime_resources.external_generation_index(ledger / name, scope, required=plan.get("runtime_policy") == "registered-v5")
            results = runtime_resources.reconcile_scope(ledger / name, scope=scope, stop=not blockers)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            binding = None
            results = [{"state": "unresolved", "reason": str(error)}]
        row = {"scope": str(scope), "resources": results}
        if binding is not None:
            row["binding"] = binding
        scopes.append(row)
    local_scopes = local_scope_observations(scratch, stop=not blockers)
    for local in local_scopes:
        if not local["clean"]:
            blockers.append("Local fixture runtime teardown unresolved: " + local["scope"])
            blockers.extend(local["blockers"])
    clean = not blockers and all(row["state"] in ("stopped", "absent") for scope in scopes for row in scope["resources"])
    report = {"schema": 1, "attempt": attempt, "scratch": str(scratch), "scopes": scopes,
              "local_scopes": local_scopes, "workers": workers, "blockers": blockers, "clean": clean,
              "scratch_disposition": "pending" if clean else "retained"}
    report_path = output / report_name
    write_json(report_path, report)
    # Only close admission after the preliminary disposition is clean. A
    # pending launch remains recoverable and can register before a later retry.
    with contextlib.ExitStack() as admission:
        if clean and scratch.exists():
            try:
                admission.enter_context(runtime_resources.runtime_admission(
                    scratch, dispose=True, expected_identity=plan["scratch_identity"]))
            except (OSError, ValueError, KeyError) as error:
                blockers.append(str(error))
                clean = False
                report.update(clean=False, scratch_disposition="retained")
                write_json(report_path, report)
        if clean:
            # All selected producers have been stopped. Recheck the original
            # retained ledgers before disposal, including their complete generation
            # inventory, so a late registration cannot inherit another receipt.
            for name, scope in zip(("c", "1", "2"), scopes):
                try:
                    final = runtime_resources.reconcile_scope(ledger / name, scope=Path(scope["scope"]))
                    scope["final_observation"] = final
                    binding = runtime_resources.external_generation_index(ledger / name, scope["scope"], required=plan.get("runtime_policy") == "registered-v5")
                    if binding is not None:
                        scope["final_binding"] = binding
                    if scope.get("binding") != binding:
                        blockers.append("External runtime generation binding changed before scratch disposal: " + name)
                    if (any(row["state"] != "absent" for row in final)
                            or sorted(runtime_resources.digest(row.get("resource") or row["intent"]) for row in final)
                            != sorted(runtime_resources.digest(row.get("resource") or row["intent"]) for row in scope["resources"])):
                        blockers.append("Runtime generation inventory changed before scratch disposal: " + name)
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                    blockers.append("Runtime settlement could not be verified: " + name + ": " + str(error))
            for local, final in zip(local_scopes, local_scope_observations(scratch)):
                local["final_observation"] = final
                if not final["clean"] or runtime_resources.local_scope_generation_proof(local) != runtime_resources.local_scope_generation_proof(final):
                    blockers.append("Local fixture runtime inventory changed before scratch disposal: " + local["scope"])
                    blockers.extend(final["blockers"])
            # Publication of the pending receipt is itself an interruption point.
            # Reobserve every prepared original scope at the disposal boundary.
            fresh_blockers, _ = plan_observation(plan, output, scratch)
            blockers.extend(fresh_blockers)
            if not blockers and plan.get("runtime_policy") == "registered-v5":
                for name, scope in zip(("c", "1", "2"), scopes):
                    try:
                        verify_external_runtime_binding(output, plan, scope, name)
                    except (OSError, ValueError, KeyError, TypeError) as error:
                        blockers.append("External runtime binding settlement could not be verified: " + name + ": " + str(error))
            if not scratch.exists() and not verified_prior_removal(plan, output):
                blockers.append("Original runtime scratch disappeared before verified disposal")
            clean = not blockers
            if not clean:
                report.update(clean=False, scratch_disposition="retained")
                write_json(report_path, report)
        if clean:
            if scratch.exists():
                if directory_identity(scratch) != plan["scratch_identity"]:
                    report.update(clean=False, scratch_disposition="retained")
                    report["blockers"].append("Original scratch changed immediately before disposal")
                    write_json(report_path, report)
                    raise ValueError(report["blockers"][-1])
                shutil.rmtree(scratch)
                report["scratch_disposition"] = "removed"
            elif verified_prior_removal(plan, output):
                report["scratch_disposition"] = "already_absent"
            else:
                report.update(clean=False, scratch_disposition="retained")
                report["blockers"].append("Original runtime scratch disappeared before verified disposal")
                write_json(report_path, report)
                raise ValueError(report["blockers"][-1])
            write_json(report_path, report)
        else:
            raise ValueError("Runtime teardown unresolved; scratch retained at " + str(scratch) + ": " + "; ".join(blockers))
        return report


def runtime_recovery(root, output, *, resume=False, expected_plan=None):
    """Preview/retry the original disposable scope without rewriting gate evidence."""
    plan_path = output / "runtime-plan.json"
    plan = read_json(plan_path)
    scratch = Path(plan["scratch"])
    if (plan.get("schema") != 2 or not scratch.is_absolute() or scratch != scratch.resolve()
            or not scratch.name.startswith("fc-q-") or plan.get("host") != platform.node()
            or plan.get("uid") != os.geteuid()
            or plan.get("common_dir") != git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")):
        raise ValueError("Qualification runtime plan has invalid scope or host identity")
    if scratch.exists() and (scratch.stat().st_uid != os.geteuid() or stat.S_IMODE(scratch.stat().st_mode) & 0o077):
        raise ValueError("Qualification scratch identity is no longer private")
    controller = plan["controller"]
    if runtime_resources.process_identity(controller["pid"]) == controller:
        raise ValueError("Original qualification controller remains active; preserve its runtime")
    if resume:
        recorder = output.parent / "run.json"
        if recorder.exists():
            receipt = read_json(recorder)
            if receipt.get("candidate") != plan["candidate"] or receipt.get("cwd") != plan["checkout"]:
                raise ValueError("Original recorder identity differs from the runtime cleanup plan")
        if expected_plan != sha256(plan_path):
            raise ValueError("Retry must name the exact approved original runtime plan digest")
        # Keep the original recorder/aggregate and previous recovery attempts.
        return cleanup_runtime_root(output, scratch, plan["attempt"], report_name="runtime-recovery-" + uuid.uuid4().hex + ".json")
    blockers, workers = plan_observation(plan, output, scratch)
    scopes = []
    for name in ("c", "1", "2"):
        ledger = output / "runtime-resources" / name
        try:
            if plan["ledgers"][name] != {"path": str(ledger), "identity": directory_identity(ledger)}:
                raise ValueError("Original runtime ledger identity changed")
            resources = runtime_resources.reconcile_scope(ledger, scope=scratch / name)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            resources = [{"state": "unresolved", "reason": str(error)}]
        scopes.append({"scope": str(scratch / name), "resources": resources})
    local_scopes = local_scope_observations(scratch)
    for local in local_scopes:
        blockers.extend(local["blockers"])
    return {"attempt": plan["attempt"], "scratch": str(scratch), "plan_sha256": sha256(plan_path),
            "scopes": scopes, "local_scopes": local_scopes, "workers": workers, "blockers": blockers,
            "authority": "read-only preview; retry requires the exact approved original plan"}


def qualify(root, output, collect_only=False):
    attempt = uuid.uuid4().hex
    began = time.monotonic()
    inputs = effective_inputs(root)
    temp_parent = Path(tempfile.gettempdir()).resolve()
    if temp_parent.is_relative_to(root.resolve()):
        raise ValueError("Native temporary state must be outside the checkout")
    controller = runtime_resources.process_identity(os.getpid())
    if controller is None:
        raise ValueError("Qualification controller identity unavailable")
    path = Path(tempfile.mkdtemp(prefix="fc-q-", dir=temp_parent))
    plan = RuntimePlan(root, output, path, attempt, inputs, controller)
    children = Children(plan)
    failure = None
    try:
        with children:
            manifest = collect(root, output, path / "c", attempt, inputs, children)
            if not collect_only:
                request_sha = sha256(output / "manifest.json")
                plans = []
                for number in (1, 2):
                    scratch = path / str(number)
                    plans.append((scratch, prepare_worker(root, scratch, output / f"shard-{number}.log",
                                                          manifest, number, plan=children.plan)))
                jobs = [(scratch, children.start(*invocation)) for scratch, invocation in plans]
                children.wait([job for _, job in jobs])
                for number, (scratch, job) in enumerate(jobs, start=1):
                    shard_receipt(output, scratch, attempt, number, request_sha, job, children.interrupt)
                if children.interrupt:
                    raise ValueError("Controller was interrupted")
    except (OSError, ValueError, KeyError, TypeError) as error:
        failure = error
    finally:
        # The Children context has reaped all known workers before disposable
        # resources are examined. The evidence ledger is outside scratch.
        try:
            cleanup_runtime_root(output, path, attempt)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            failure = ValueError(str(failure) + "; " + str(error)) if failure else error
    try:
        if failure:
            raise failure
        if collect_only:
            print(f"Collected {len(manifest['inventory'])} unique native identities. Evidence: {output}")
            return 0
        if effective_inputs(root) != inputs:
            raise ValueError("The controller candidate or effective inputs changed during qualification")
        result = verify(output)
        write_json(output / "coverage.json", result["coverage"])
        duration = time.monotonic() - began
        write_json(output / "aggregate.json", {"schema": 1, "attempt": attempt, "passed": True,
                                               "collection_to_aggregate_seconds": duration,
                                               "result": result})
        subtests = sum(result["subtests"].values())
        print(f"Verified {len(manifest['inventory'])} native identities and {subtests} subtests "
              f"in two isolated shards ({duration:.2f}s). Evidence: {output}")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        if not collect_only:
            write_json(output / "aggregate.json", {"schema": 1, "attempt": attempt, "passed": False,
                                                   "collection_to_aggregate_seconds": time.monotonic() - began,
                                                   "error": brief_error(error)})
        print(f"Qualification blocked. {brief_error(error)}. Evidence: {output}", file=sys.stderr)
        return 128 + children.interrupt if children.interrupt else 1


def private_directory(path, root, create=False):
    if path.is_symlink():
        raise ValueError("Evidence directory cannot be a symlink")
    path = path.resolve()
    if path.is_relative_to(root.resolve()):
        raise ValueError("Keep evidence outside the checkout")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    status = path.stat()
    if not path.is_dir() or status.st_uid != os.geteuid() or stat.S_IMODE(status.st_mode) & 0o077:
        raise ValueError("Evidence directory must be owner-only")
    return path


def record(root, evidence, job=None):
    command = [sys.executable, "-B", "tools/qualify.py"]
    candidate = effective_inputs(root)["candidate"]
    recorder = [sys.executable, "-B", "workflow/scripts/capture_check.py",
                "--evidence-dir", str(evidence), "--candidate", candidate,
                "--scope", SCOPE, "--gate", GATE, "--owner", "controller", "--refresh",
                "--isolated-reports", "--fingerprint-command", json.dumps([*command, "--fingerprint"])]
    if job is not None:
        recorder.extend(("--job", job))
    for name in ARTIFACTS:
        recorder.extend(("--artifact", name))
    recorder.extend(("--", *command))
    # The recorder replays just the group summary. Native logs remain private
    # even when an interrupted run can only retain the bytes written so far.
    with subprocess.Popen(recorder, start_new_session=True) as child:
        def forward(sig, _frame):
            try:
                os.killpg(child.pid, sig)
            except ProcessLookupError:
                pass
        previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            code = child.wait()
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
    return 128 - code if code < 0 else code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, help="Private evidence parent outside the checkout")
    parser.add_argument("--job", help="Controller-registered governing evidence job")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--collect-only", action="store_true", help="Freeze the same inventory without executing tests")
    mode.add_argument("--fingerprint", action="store_true", help="Report candidate and effective inputs to the recorder")
    mode.add_argument("--verify", type=Path, metavar="REPORTS", help="Independently verify an original reports directory")
    mode.add_argument("--runtime-preview", type=Path, metavar="REPORTS", help="Read-only interrupted runtime cleanup preview")
    mode.add_argument("--resume-runtime-cleanup", type=Path, metavar="REPORTS", help="Retry an explicitly approved original disposable runtime scope")
    parser.add_argument("--runtime-plan-sha256", help="Exact approved original runtime plan digest for cleanup retry")
    args = parser.parse_args()
    if args.runtime_plan_sha256 is not None and args.resume_runtime_cleanup is None:
        parser.error("--runtime-plan-sha256 requires --resume-runtime-cleanup")
    if args.job is not None and (args.evidence_dir is None or args.collect_only
                                 or args.verify is not None or args.fingerprint or args.runtime_preview is not None
                                 or args.resume_runtime_cleanup is not None):
        parser.error("--job requires a full qualification with --evidence-dir")
    root = Path.cwd()
    try:
        if args.runtime_preview is not None or args.resume_runtime_cleanup is not None:
            output = private_directory(args.runtime_preview or args.resume_runtime_cleanup, root)
            print(json.dumps(runtime_recovery(root, output, resume=args.resume_runtime_cleanup is not None,
                                              expected_plan=args.runtime_plan_sha256), indent=2))
            return 0
        if args.verify is not None:
            result = verify(args.verify)
            aggregate = read_json(args.verify / "aggregate.json")
            manifest = read_json(args.verify / "manifest.json")
            if (aggregate["passed"] is not True or aggregate["attempt"] != manifest["attempt"]
                    or aggregate["result"] != result
                    or read_json(args.verify / "coverage.json") != result["coverage"]):
                raise ValueError("Retained aggregate or coverage does not match the original evidence")
            print(f"Verified aggregate for {manifest['inputs']['candidate']}: {len(manifest['inventory'])} identities.")
            return 0
        if args.fingerprint:
            print(json.dumps(effective_inputs(root), sort_keys=True))
            return 0
        if args.evidence_dir is not None:
            evidence = private_directory(args.evidence_dir, root, create=True)
            if args.collect_only:
                output = Path(tempfile.mkdtemp(prefix="collect-", dir=evidence))
                return qualify(root, output, collect_only=True)
            return record(root, evidence, args.job)
        if not args.collect_only and os.environ.get("FLIGHTCHECK_REPORT_DIR"):
            output = private_directory(Path(os.environ["FLIGHTCHECK_REPORT_DIR"]), root)
            if any(output.iterdir()):
                raise ValueError("Recorder report directory is not empty")
            return qualify(root, output)
        parser.error("supply --evidence-dir outside the checkout")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"Cannot qualify FlightCheck. {brief_error(error)}\n")


if __name__ == "__main__":
    raise SystemExit(main())
