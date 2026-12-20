"""Native controls for the contributor qualification gate and its receipts."""

import importlib.util
from collections import defaultdict
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import textwrap
import time

import pytest


PRODUCT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).parents[1])).resolve()
QUALIFY = [sys.executable, "-B", "tools/qualify.py"]
GATE = "contributor-suite"
SCOPE = "Comprehensive standalone exact-inventory two-shard qualification"
ARTIFACTS = [
    "coverage.json", "spec.json", "manifest.json", "collection.json", "collection.log",
    "shard-1.json", "shard-1-phases.json", "shard-1.log",
    "shard-2.json", "shard-2-phases.json", "shard-2.log", "aggregate.json", "runtime-cleanup.json", "runtime-plan.json",
]


@pytest.fixture
def verifier():
    spec = importlib.util.spec_from_file_location(
        "qualification_evidence", PRODUCT / "tools/qualification_evidence.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def environment(repo):
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("FLIGHTCHECK_", "GIT_", "PYTEST_"))
    }
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               FLIGHTCHECK_STATE_DIR=str(repo.parent / "fixture-registry"),
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def run_native(repo, command, **options):
    return subprocess.run(command, cwd=repo, env=environment(repo), capture_output=True, text=True,
                          timeout=60, **options)


def git(repo, *args):
    return run_native(repo, ["git", *args], check=True).stdout.strip()


def create_candidate(area, source, files=None, *, transform_runner=None):
    repo = area / "candidate"
    for directory in ("tools", "tests", "workflow/tests"):
        (repo / directory).mkdir(parents=True, exist_ok=True)
    for name in ("qualify.py", "qualification_worker.py", "qualification_evidence.py",
                 "qualification_timings.json"):
        shutil.copy2(PRODUCT / "tools" / name, repo / "tools" / name)
    (repo / "status-card").mkdir()
    shutil.copy2(PRODUCT / "status-card/runtime_resources.py", repo / "status-card/runtime_resources.py")
    shutil.copytree(PRODUCT / "workflow/scripts", repo / "workflow/scripts",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(PRODUCT / "requirements.dev.txt", repo)
    (repo / "tests/test_native.py").write_text(textwrap.dedent(source), encoding="utf-8")
    (repo / "workflow/tests/.gitkeep").touch()
    for name, content in (files or {}).items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    if transform_runner is not None:
        runner = repo / "tools/qualify.py"
        runner.write_text(transform_runner(runner.read_text()), encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Qualification Fixture", "-c", "user.email=fixture@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "Qualification fixture")
    return repo, area / "evidence"


def command(evidence, job=None):
    args = [*QUALIFY, "--evidence-dir", str(evidence)]
    return args if job is None else [*args, "--job", job]


def read(path):
    return json.loads(path.read_bytes())


def test_installed_runtime_fingerprint_survives_setuptools_import(tmp_path):
    repo, _ = create_candidate(tmp_path, "def test_fixture(): pass\n")
    script = """
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, 'tools')
from qualify import effective_inputs, sysconfig

initial = effective_inputs(Path.cwd())
import setuptools
assert effective_inputs(Path.cwd()) == initial

site = Path(sys.argv[1])
package = site / 'pytest-9.2.0.dist-info'
package.mkdir(parents=True)
(package / 'METADATA').write_text('Name: pytest\\nVersion: 9.2.0\\n')
package = site / 'sample-1.dist-info'
package.mkdir()
metadata = package / 'METADATA'
metadata.write_text('Name: sample\\nVersion: 1\\n')
with patch.object(sysconfig, 'get_path', return_value=str(site)):
    installed_before = effective_inputs(Path.cwd())['runtime']['packages']
    metadata.write_text('Name: sample\\nVersion: 2\\n')
    installed_after = effective_inputs(Path.cwd())['runtime']['packages']
assert installed_before == {'pytest': '9.2.0', 'sample': '1'}
assert installed_after == {'pytest': '9.2.0', 'sample': '2'}
"""
    run_native(repo, [sys.executable, '-B', '-c', script, str(tmp_path / 'site')], check=True)


def latest(evidence):
    return evidence / read(evidence / "gate-contributor-suite.json")


def handoff_status(repo, evidence, run):
    script = """
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / 'workflow/scripts'))
from handoff import gate_status

root, receipt_path = map(Path, sys.argv[1:])
receipt = json.loads(receipt_path.read_bytes())
gate = {'id': 'contributor-suite', 'owner': 'controller', 'request': receipt['request']}
print(json.dumps(gate_status(root, gate, receipt['candidate'], True)))
"""
    result = run_native(repo, [sys.executable, "-B", "-c", script, str(evidence),
                               str(run / "run.json")], check=True)
    return json.loads(result.stdout)["status"]


def handoff(repo, evidence, mode, *options, expected=0):
    result = run_native(repo, [sys.executable, "-B", "workflow/scripts/handoff.py", mode,
                               "--task", str(evidence / "task.json"), "--evidence-dir",
                               str(evidence), *options])
    assert result.returncode == expected, result.stdout + result.stderr
    return json.loads(result.stdout)


def governed_task(repo, evidence, *, native_command=None, fingerprint=None):
    evidence.mkdir(mode=0o700)
    candidate = git(repo, "rev-parse", "HEAD")
    request = {
        "command": native_command or QUALIFY, "scope": SCOPE, "summary": None,
        "fingerprint_command": fingerprint or [*QUALIFY, "--fingerprint"],
        "artifacts": ARTIFACTS, "isolated_reports": True,
    }
    task = {
        "scope": "Retain the native standalone qualification of a private fixture",
        "candidate": candidate, "saved_candidate": candidate, "governing_evidence": True,
        "plan": {"complete": True}, "preview": {"applicable": False, "reason": "No UI change"},
        "delivery": "Private fixture only", "diff": "candidate.diff",
        "resume_state": {"phase": "awaiting_final_review", "pending_work": False,
                         "pending_decisions": False, "active_processes": False},
        "gates": [{"id": GATE, "owner": "controller", "phase": "authoritative", "request": request}],
        "acceptance": [{"id": "suite", "kind": "policy", "description": "Exact native aggregate",
                        "proofs": [{"kind": "check", "gate": GATE, "assertion": "Both shards reconcile"}]}],
    }
    (evidence / "task.json").write_text(json.dumps(task), encoding="utf-8")
    (evidence / "candidate.diff").write_text("Private qualification fixture.\n", encoding="utf-8")
    handoff(repo, evidence, "preflight")
    return candidate, request


def register(repo, evidence, job):
    handoff(repo, evidence, "evidence-register", "--job", job, "--gate", GATE, "--owner", "controller")


def collect(repo, evidence, job, run):
    return handoff(repo, evidence, "evidence-collect", "--job", job, "--receipt", str(run / "run.json"))


def test_inventory_partition(tmp_path, verifier):
    prefix = "tests/test_native.py::"
    known = {prefix + "test_frozen[outer::inner @ label]": 16,
             prefix + "test_frozen[other]": 8, prefix + "test_relocated[claude]": 8}
    repo, evidence = create_candidate(tmp_path, """
        from pathlib import Path
        import runpy
        import shutil
        import tempfile

        import pytest

        relocated = tempfile.TemporaryDirectory()
        bundle = Path(relocated.name) / ".flightcheck/tests"
        bundle.mkdir(parents=True)
        contract = bundle / "adopter_contract.py"
        shutil.copyfile("workflow/tests/adopter_contract.py", contract)
        test_relocated = runpy.run_path(str(contract))["test_relocated"]

        @pytest.mark.parametrize("arg", [1, 2], ids=["outer::inner @ label", "other"])
        def test_frozen(arg):
            assert arg

        def test_new_and_untimed():
            pass

        def test_other_untimed():
            pass
    """, files={
        "workflow/tests/adopter_contract.py": """
            from pathlib import Path

            import pytest

            @pytest.mark.parametrize("client", ["claude", "codex"])
            def test_relocated(client):
                assert ".flightcheck" in Path(__file__).parts
                assert client
        """,
        "tools/qualification_timings.json": json.dumps(
            {"modules": {}, "nodes": known, "default_seconds": 1.0}),
    })
    inventory_path = tmp_path / "independent-inventory.json"
    direct = """
import json, sys
from pathlib import Path
import pytest

class Capture:
    def pytest_collection_finish(self, session):
        Path(sys.argv[1]).write_text(json.dumps([item.nodeid for item in session.items]))

raise SystemExit(pytest.main(["--collect-only", "-q", "-p", "no:cacheprovider", "tests"], plugins=[Capture()]))
"""
    run_native(repo, [sys.executable, "-B", "-c", direct, str(inventory_path)], check=True)
    inventory = read(inventory_path)
    assert set(inventory) == set(known) | {
        prefix + "test_relocated[codex]", prefix + "test_new_and_untimed", prefix + "test_other_untimed",
    }

    assignments, estimates = verifier.partition(inventory, known)
    repeated, repeated_estimates = verifier.partition(list(reversed(inventory)), known)
    assert len(assignments) == 2
    assert not set(assignments[0]) & set(assignments[1])
    assert set(assignments[0]) | set(assignments[1]) == set(inventory)
    assert list(map(set, assignments)) == list(map(set, repeated))
    assert estimates == repeated_estimates == [18, 17]
    assert set(assignments[0]) == {
        prefix + "test_frozen[outer::inner @ label]", prefix + "test_relocated[codex]",
        prefix + "test_new_and_untimed",
    }
    for assignment in assignments:
        assert assignment == [node for node in inventory if node in assignment]

    result = run_native(repo, command(evidence))
    assert result.returncode == 0, result.stdout + result.stderr
    reports = latest(evidence) / "reports"
    manifest = read(reports / "manifest.json")
    assert manifest["inventory"] == inventory
    assert manifest["assignments"] == assignments
    assert manifest["estimates_seconds"] == estimates
    assert set(verifier.verify(reports)["coverage"]["passed"]) == set(inventory)
    manifest["assignments"][0][0] = prefix + "test_uncollected_substitution"
    verifier.write_json(reports / "manifest.json", manifest)
    with pytest.raises(ValueError, match="disjoint cover"):
        verifier.verify(reports)


def test_isolation(tmp_path):
    marker = tmp_path / "rendezvous"
    marker.mkdir()
    repo, evidence = create_candidate(tmp_path, f"""
        import json
        import os
        from pathlib import Path
        import subprocess
        import time

        import pytest

        rendezvous = Path({str(marker)!r})

        @pytest.mark.parametrize("index", range(4))
        def test_items(index):
            started = time.monotonic()
            tmp = Path(os.environ["TMPDIR"])
            home = Path.home()
            assert home.parent == tmp.parent, "Path.home() must resolve inside each worker's private root"
            identities = (Path("same-relative-file"), tmp / "same-temp-file", home / "same-home-file")
            git = ["git", "config", "--local"]
            state = {{key: os.environ[key] for key in (
                "HOME", "TMPDIR", "FLIGHTCHECK_STATE_DIR", "FLIGHTCHECK_INSTALLER_STATE_DIR",
                "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                "PIP_CACHE_DIR", "PIPX_HOME", "PIPX_BIN_DIR", "GH_CONFIG_DIR",
                "GIT_CONFIG_GLOBAL", "FLIGHTCHECK_REPORT_DIR",
            )}}
            state["checkout"] = str(Path.cwd())
            state["git"] = subprocess.check_output(
                ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True).strip()
            try:
                for path in identities:
                    with path.open("x") as stream:
                        stream.write(str(index))
                assert subprocess.run(git + ["--get", "fixture.shard"], capture_output=True).returncode == 1
                subprocess.run(git + ["fixture.shard", str(index)], check=True)
                if index < 2:
                    (rendezvous / f"ready-{{index}}").touch()
                    peer = rendezvous / f"ready-{{1-index}}"
                    deadline = time.monotonic() + 15
                    while not peer.exists() and time.monotonic() < deadline:
                        time.sleep(0.025)
                    assert peer.exists(), "workers did not overlap"
                assert all(path.read_text() == str(index) for path in identities)
                assert subprocess.check_output(git + ["--get", "fixture.shard"], text=True).strip() == str(index)
            finally:
                for path in identities:
                    path.unlink(missing_ok=True)
                subprocess.run(git + ["--unset", "fixture.shard"], check=False)
            finished = time.monotonic()
            (rendezvous / f"item-{{index}}.json").write_text(json.dumps(
                dict(state=state, started=started, finished=finished)))
    """)
    result = run_native(repo, command(evidence))
    if result.returncode:
        reports = latest(evidence) / "reports"
        native = "\n".join(path.read_text() for path in sorted(reports.glob("shard-*.log")))
        pytest.fail(result.stdout + result.stderr + native)
    first, second, *others = [read(marker / f"item-{index}.json") for index in range(4)]
    by_checkout = defaultdict(list)
    for item in (first, second, *others):
        by_checkout[item["state"]["checkout"]].append(item)
    assert len(by_checkout) == 2
    for items in by_checkout.values():
        earlier, later = sorted(items, key=lambda item: item["started"])
        assert earlier["finished"] <= later["started"]
        assert earlier["state"] == later["state"]
    assert max(first["started"], second["started"]) < min(first["finished"], second["finished"])
    assert first["state"].keys() == second["state"].keys()
    assert all(first["state"][key] != second["state"][key] for key in first["state"])
    assert str(repo) not in by_checkout
    assert git(repo, "status", "--porcelain") == ""


BOUNDARY_PRODUCER = """
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0, "tools")
from qualification_evidence import verify, write_json

selected = Path(sys.argv[1]).read_text()
output = Path(os.environ["FLIGHTCHECK_REPORT_DIR"])
shutil.copytree(selected, output, dirs_exist_ok=True)
try:
    result = verify(output)
except (OSError, ValueError) as error:
    write_json(output / "aggregate.json", {"passed": False, "error": str(error)})
    print(f"Fixture producer rejected the native pair: {error}", file=sys.stderr)
    raise SystemExit(1)
write_json(output / "coverage.json", result["coverage"])
write_json(output / "aggregate.json", {"passed": True, "result": result})
"""


def create_boundary(repo, evidence, selector):
    fingerprint = """
import hashlib, json, subprocess, sys
from pathlib import Path

selected = Path(Path(sys.argv[1]).read_text())
inputs = {str(file.relative_to(selected)): hashlib.sha256(file.read_bytes()).hexdigest()
          for file in sorted(selected.rglob("*")) if file.is_file()}
print(json.dumps({"candidate": subprocess.check_output(["git", "rev-parse", "HEAD"],
      text=True).strip(), "selected_pair": str(selected), "inputs": inputs}, sort_keys=True))
"""
    return governed_task(repo, evidence, native_command=[sys.executable, "-B", "-c", BOUNDARY_PRODUCER, str(selector)],
                         fingerprint=[sys.executable, "-B", "-c", fingerprint, str(selector)])


def record_boundary(repo, evidence, job, candidate, request):
    register(repo, evidence, job)
    invocation = [sys.executable, "-B", "workflow/scripts/capture_check.py",
                  "--evidence-dir", str(evidence), "--candidate", candidate,
                  "--scope", SCOPE, "--gate", GATE, "--owner", "controller",
                  "--job", job, "--refresh", "--isolated-reports", "--fingerprint-command",
                  json.dumps(request["fingerprint_command"])]
    for artifact in ARTIFACTS:
        invocation.extend(("--artifact", artifact))
    return run_native(repo, [*invocation, "--", *request["command"]])


def write_phases(verifier, reports, shard, phases):
    path = reports / f"shard-{shard}-phases.json"
    verifier.write_json(path, phases)
    receipt_path = reports / f"shard-{shard}.json"
    receipt = read(receipt_path)
    receipt["phases_sha256"] = verifier.sha256(path)
    verifier.write_json(receipt_path, receipt)


FAST_PAIR = """
    import time

    def test_first():
        time.sleep(0.15)

    def test_second():
        time.sleep(0.15)
"""


def test_native_interruption_flag_rejected(tmp_path, verifier):
    repo, evidence = create_candidate(tmp_path, FAST_PAIR)
    run_native(repo, command(evidence), check=True)
    reports = latest(evidence) / "reports"
    assert verifier.verify(reports)["identities"] == 2
    phases = read(reports / "shard-1-phases.json")
    assert phases["interrupted"] is False
    phases["interrupted"] = True
    write_phases(verifier, reports, 1, phases)
    assert read(reports / "shard-1.json")["status"] == "finished"
    with pytest.raises(ValueError, match="interrupted"):
        verifier.verify(reports)


def test_native_nonoverlap_rejected(tmp_path, verifier):
    repo, evidence = create_candidate(tmp_path, FAST_PAIR)
    run_native(repo, command(evidence), check=True)
    reports = latest(evidence) / "reports"
    assert verifier.verify(reports)["identities"] == 2
    for index, (start, finish) in enumerate(((10.0, 11.0), (12.0, 13.0)), 1):
        phases = read(reports / f"shard-{index}-phases.json")
        phases.update(native_started_monotonic=start, native_finished_monotonic=finish)
        write_phases(verifier, reports, index, phases)
    with pytest.raises(ValueError, match="do not overlap"):
        verifier.verify(reports)

    def serial_schedule(source):
        overlap = (
            "                jobs = [(scratch, children.start(*invocation)) for scratch, invocation in plans]\n"
            "                children.wait([job for _, job in jobs])"
        )
        sequential = (
            "                jobs = []\n"
            "                for scratch, invocation in plans:\n"
            "                    job = children.start(*invocation)\n"
            "                    children.wait([job])\n"
            "                    jobs.append((scratch, job))"
        )
        assert source.count(overlap) == 1
        return source.replace(overlap, sequential)

    repo, evidence = create_candidate(tmp_path / "serialized", FAST_PAIR, transform_runner=serial_schedule)
    governed_task(repo, evidence)
    register(repo, evidence, "serialized")
    failure = run_native(repo, command(evidence, "serialized"))
    assert failure.returncode == 1, failure.stdout + failure.stderr
    run = latest(evidence)
    reports = run / "reports"
    first = read(reports / "shard-1-phases.json")
    second = read(reports / "shard-2-phases.json")
    assert first["native_finished_monotonic"] <= second["native_started_monotonic"]
    aggregate = read(reports / "aggregate.json")
    assert not aggregate["passed"] and "do not overlap" in aggregate["error"]
    assert collect(repo, evidence, "serialized", run)["collection"]["outcome"] == "failed"
    handoff(repo, evidence, "evidence-confirm")
    packet = handoff(repo, evidence, "review", expected=1)
    assert packet["checks"][0]["status"] == "failed"
    assert packet["final_readiness"]["route"] == "repair"


def test_rejects_invalid_receipts(tmp_path, verifier):
    repo, evidence = create_candidate(tmp_path, """
        import unittest
        import pytest

        @pytest.mark.parametrize("example", [1, 2], ids=["outer::inner @ [v2]", "other"])
        def test_parameterized(example):
            assert example

        @pytest.mark.skip(reason="intentional skip")
        def test_skip():
            raise AssertionError("unreachable")

        @pytest.mark.xfail(strict=True, reason="intentional expected failure")
        def test_expected_failure():
            assert False

        class TestNativeSubtest(unittest.TestCase):
            def test_subtest(self):
                with self.subTest(example="native"):
                    self.assertTrue(True)
    """)
    result = run_native(repo, command(evidence))
    assert result.returncode == 0, result.stdout + result.stderr
    run = latest(evidence)
    reports = run / "reports"
    expected = verifier.verify(reports)
    assert len(expected["coverage"]["passed"]) == 3
    assert len(expected["coverage"]["skipped"]) == 1
    assert len(expected["coverage"]["expected_failures"]) == 1
    assert any("[outer::inner @ [v2]]" in node for node in read(reports / "manifest.json")["inventory"])

    boundary = tmp_path / "producer-boundary"
    selector = tmp_path / "selected-native-pair"
    selector.write_text(str(reports), encoding="utf-8")
    candidate, request = create_boundary(repo, boundary, selector)
    assert record_boundary(repo, boundary, "verified-original", candidate, request).returncode == 0
    original = latest(boundary)
    assert collect(repo, boundary, "verified-original", original)["collection"]["outcome"] == "passed"

    witness = next(index for index in (1, 2)
                   if any(node.endswith("::TestNativeSubtest::test_subtest")
                          for node in read(reports / f"shard-{index}-phases.json")["collected"]))
    companion = 3 - witness
    for mutation in ("missing", "duplicated", "unexpected-extra", "stale", "wrong-shard", "damaged-log",
                     "interrupted", "phase-interrupted", "same-count-substitution", "hidden-subtest-failure",
                     "wrong-candidate", "wrong-runtime", "wrong-policy"):
        changed = tmp_path / mutation
        shutil.copytree(reports, changed)
        receipt_path = changed / f"shard-{witness}.json"
        phases_path = changed / f"shard-{witness}-phases.json"
        receipt = read(receipt_path)
        phases = read(phases_path)
        if mutation == "missing":
            receipt_path.unlink()
        elif mutation == "duplicated":
            shutil.copyfile(receipt_path, changed / f"shard-{companion}.json")
        elif mutation == "unexpected-extra":
            shutil.copyfile(receipt_path, changed / "shard-3.json")
        elif mutation == "damaged-log":
            with (changed / f"shard-{witness}.log").open("ab") as log:
                log.write(b"damaged native bytes")
        elif mutation in {"stale", "wrong-shard", "interrupted"}:
            key, value = {
                "stale": ("attempt", "previous-qualification-attempt"),
                "wrong-shard": ("shard", companion),
                "interrupted": ("status", "interrupted"),
            }[mutation]
            receipt[key] = value
            verifier.write_json(receipt_path, receipt)
        else:
            node = phases["collected"][0]
            if mutation == "phase-interrupted":
                phases["interrupted"] = True
            elif mutation == "same-count-substitution":
                replacement = "tests/test_native.py::test_uncollected_replacement"
                phases["collected"][0] = replacement
                phases["events"][replacement] = phases["events"].pop(node)
            elif mutation == "hidden-subtest-failure":
                node = next(name for name in phases["events"] if name.endswith("::TestNativeSubtest::test_subtest"))
                events = phases["events"][node]
                assert any(event["when"] == "call" and event["outcome"] == "passed"
                           and not event["subtest"] for event in events)
                next(event for event in events if event["subtest"])["outcome"] = "failed"
            else:
                phases["inputs"][mutation.removeprefix("wrong-")] = "different input"
            write_phases(verifier, changed, witness, phases)
        with pytest.raises(ValueError):
            verifier.verify(changed)
        selector.write_text(str(changed), encoding="utf-8")
        failure = record_boundary(repo, boundary, mutation, candidate, request)
        assert failure.returncode == 1, (mutation, failure.stdout, failure.stderr)
        rejected = latest(boundary)
        aggregate = read(rejected / "reports/aggregate.json")
        assert aggregate["passed"] is False and aggregate["error"], mutation
        disposition = collect(repo, boundary, mutation, rejected)
        assert disposition["collection"]["outcome"] == "failed", mutation
        handoff(repo, boundary, "evidence-confirm")
        packet = handoff(repo, boundary, "review", expected=1)
        assert packet["checks"][0]["status"] == "failed", mutation
        assert packet["final_readiness"]["route"] == "repair", mutation

    selector.write_text(str(reports), encoding="utf-8")
    assert record_boundary(repo, boundary, "verified-retry", candidate, request).returncode == 0
    retry = latest(boundary)
    assert collect(repo, boundary, "verified-retry", retry)["collection"]["outcome"] == "passed"
    assert handoff_status(repo, boundary, retry) == "passed"
    jobs = read(boundary / "governing-evidence.json")["jobs"]
    assert len(jobs) == 15
    assert all(row["collection"]["outcome"] == "failed"
               for name, row in jobs.items() if not name.startswith("verified-"))

    assert handoff_status(repo, evidence, run) == "passed"
    outer_receipt = read(run / "run.json")
    artifact = outer_receipt["request"]["artifacts"].index("shard-1.json")
    with (run / f"artifact-{artifact}").open("ab") as retained:
        retained.write(b"\n")
    assert handoff_status(repo, evidence, run) == "unverified"


def test_native_setup_teardown_and_subtest_failures(tmp_path, verifier):
    repo, evidence = create_candidate(tmp_path, """
        import unittest
        import pytest

        @pytest.fixture
        def setup_error():
            raise RuntimeError("native setup error")

        @pytest.fixture
        def teardown_error():
            yield
            raise RuntimeError("native teardown error")

        def test_setup(setup_error):
            pass

        def test_teardown(teardown_error):
            pass

        class TestNativeSubtest(unittest.TestCase):
            def test_subtest(self):
                with self.subTest(example="native failure"):
                    self.assertTrue(False)
    """)
    result = run_native(repo, command(evidence))
    assert result.returncode != 0
    run = latest(evidence)
    reports = run / "reports"
    observed = {}
    for shard in (1, 2):
        receipt = read(reports / f"shard-{shard}.json")
        phases = read(reports / f"shard-{shard}-phases.json")
        assert receipt["status"] == "finished"
        assert receipt["exit_code"] == phases["pytest_exit_code"] == 1
        coverage, incomplete = verifier.classify(phases["collected"], phases["events"])
        assert not incomplete
        assert set(coverage["failed"]) == set(phases["collected"])
        for node, events in phases["events"].items():
            observed[node.split("::")[-1]] = events
    assert any(event["when"] == "setup" and event["outcome"] == "failed"
               for event in observed["test_setup"])
    assert any(event["when"] == "teardown" and event["outcome"] == "failed"
               for event in observed["test_teardown"])
    assert any(event["subtest"] and event["outcome"] == "failed"
               for event in observed["test_subtest"])
    assert any(not event["subtest"] and event["when"] == "call" and event["outcome"] == "passed"
               for event in observed["test_subtest"])
    with pytest.raises(ValueError):
        verifier.verify(reports)
    assert handoff_status(repo, evidence, run) == "failed"


def test_standalone_retry(tmp_path, verifier):
    marker = tmp_path / "native-ready"
    repo, evidence = create_candidate(tmp_path, f"""
        import os
        from pathlib import Path
        import time

        def test_interrupt_once():
            marker = Path({str(marker)!r})
            if not marker.exists():
                pending = marker.with_suffix(".tmp")
                pending.write_text(str(os.getpid()))
                pending.replace(marker)
                time.sleep(30)

        def test_companion():
            assert True
    """)
    assert not evidence.exists()
    governed_task(repo, evidence)
    assert run_native(repo, command(evidence)).returncode != 0
    assert not list(evidence.glob("check-*"))
    register(repo, evidence, "interrupted-native")
    pending = handoff(repo, evidence, "review", expected=1)
    assert pending["final_readiness"]["route"] == "collect_evidence"
    with subprocess.Popen(command(evidence, "interrupted-native"), cwd=repo, env=environment(repo), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as attempt:
        try:
            deadline = time.monotonic() + 25
            while not marker.exists() and attempt.poll() is None and time.monotonic() < deadline:
                time.sleep(0.025)
            assert marker.exists(), "native shard never reported readiness"
            os.kill(int(marker.read_text()), signal.SIGINT)
            stdout, stderr = attempt.communicate(timeout=30)
            assert attempt.returncode != 0, stdout + stderr
        finally:
            if attempt.poll() is None:
                attempt.terminate()
                attempt.communicate(timeout=30)

    first = latest(evidence)
    first_reports = first / "reports"
    interrupted = [read(first_reports / f"shard-{index}.json") for index in (1, 2)]
    assert sorted(row["status"] for row in interrupted) == ["finished", "interrupted"]
    assert read(first / "run.json")["governing_job"] == "interrupted-native"
    assert handoff_status(repo, evidence, first) in {"failed", "pending"}
    refused = collect(repo, evidence, "interrupted-native", first)
    assert refused["collection"]["outcome"] == "failed"
    handoff(repo, evidence, "evidence-confirm")
    packet = handoff(repo, evidence, "review", expected=1)
    assert packet["final_readiness"]["route"] == "repair"
    first_digest = verifier.sha256(first / "run.json")
    first_artifacts = {path: verifier.sha256(path) for path in first_reports.iterdir()
                       if path.is_file()}

    register(repo, evidence, "retry-native")
    result = run_native(repo, command(evidence, "retry-native"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(result.stdout.encode()) + len(result.stderr.encode()) < 8192
    second = latest(evidence)
    second_reports = second / "reports"
    assert second != first
    assert read(first / "run.json")["candidate"] == read(second / "run.json")["candidate"]
    assert verifier.sha256(first / "run.json") == first_digest
    assert {path: verifier.sha256(path) for path in first_artifacts} == first_artifacts
    assert len(verifier.verify(second_reports)["coverage"]["passed"]) == 2
    assert handoff_status(repo, evidence, second) == "passed"
    assert read(second / "run.json")["governing_job"] == "retry-native"
    assert collect(repo, evidence, "retry-native", second)["collection"]["outcome"] == "passed"
    handoff(repo, evidence, "evidence-confirm")
    packet = handoff(repo, evidence, "review", "--prepare")
    assert packet["evidence_collection"]["confirmed"]
    assert not packet["evidence_collection"]["outstanding"]
    assert packet["checks"][0]["status"] == "passed"
    assert [(row["id"], row["collection"]["outcome"]) for row in packet["governing_jobs"]] == [
        ("interrupted-native", "failed"), ("retry-native", "passed"),
    ]
    assert len(list(evidence.glob("check-*"))) == 2

    mixed = tmp_path / "mixed"
    shutil.copytree(second_reports, mixed)
    shard = next(row["shard"] for row in interrupted if row["status"] == "finished")
    for suffix in (".json", "-phases.json", ".log"):
        name = f"shard-{shard}{suffix}"
        shutil.copyfile(first_reports / name, mixed / name)
    with pytest.raises(ValueError):
        verifier.verify(mixed)
