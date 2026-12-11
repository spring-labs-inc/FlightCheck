"""Native controls for the contributor qualification gate and its receipts."""

import importlib.util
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
               FLIGHTCHECK_STATE_DIR=str(repo.parent / "fixture-registry"))
    return env


def run_native(repo, command, **options):
    return subprocess.run(command, cwd=repo, env=environment(repo), capture_output=True, text=True,
                          timeout=60, **options)


def git(repo, *args):
    return run_native(repo, ["git", *args], check=True).stdout.strip()


def create_candidate(area, source):
    repo = area / "candidate"
    for directory in ("tools", "tests", "workflow/tests"):
        (repo / directory).mkdir(parents=True, exist_ok=True)
    for name in ("qualify.py", "qualification_worker.py", "qualification_evidence.py",
                 "qualification_timings.json"):
        shutil.copy2(PRODUCT / "tools" / name, repo / "tools" / name)
    shutil.copytree(PRODUCT / "workflow/scripts", repo / "workflow/scripts",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(PRODUCT / "requirements.dev.txt", repo)
    (repo / "tests/test_native.py").write_text(textwrap.dedent(source), encoding="utf-8")
    (repo / "workflow/tests/.gitkeep").touch()
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Qualification Fixture", "-c", "user.email=fixture@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "Qualification fixture")
    return repo, area / "evidence"


def command(evidence):
    return [sys.executable, "-B", "tools/qualify.py", "--evidence-dir", str(evidence)]


def read(path):
    return json.loads(path.read_bytes())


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


def test_inventory_partition(verifier):
    inventory = [
        "tests/test_native.py::test_frozen[outer::inner @ label]",
        "tests/test_native.py::test_frozen[other]",
        "tests/test_native.py::test_new_and_untimed",
        "tests/test_adopter.py::test_relocated[claude]",
        "tests/test_adopter.py::test_relocated[codex]",
        "tests/test_adopter.py::test_other_untimed",
    ]
    timings = dict(zip(inventory, (16, 8, 5, 8)))
    assignments, estimates = verifier.partition(inventory, timings)
    repeated, repeated_estimates = verifier.partition(list(reversed(inventory)), timings)
    assert len(assignments) == 2
    assert not set(assignments[0]) & set(assignments[1])
    assert set(assignments[0]) | set(assignments[1]) == set(inventory)
    assert list(map(set, assignments)) == list(map(set, repeated))
    assert estimates == repeated_estimates
    assert min(estimates) > 0
    assert abs(estimates[0] - estimates[1]) < max(timings.values())
    for assignment in assignments:
        assert assignment == [node for node in inventory if node in assignment]


def test_isolation(tmp_path):
    marker = tmp_path / "rendezvous"
    marker.mkdir()
    repo, evidence = create_candidate(tmp_path, f"""
        import json
        import os
        from pathlib import Path
        import subprocess
        import time

        rendezvous = Path({str(marker)!r})

        def exercise(name, peer):
            worktree_file = Path("same-relative-file")
            tmp_file = Path(os.environ["TMPDIR"]) / "same-temp-file"
            git = ["git", "config", "--local"]
            try:
                assert not worktree_file.exists()
                assert not tmp_file.exists()
                assert subprocess.run(git + ["--get", "fixture.shard"], capture_output=True).returncode == 1
                worktree_file.write_text(name)
                tmp_file.write_text(name)
                subprocess.run(git + ["fixture.shard", name], check=True)
                state = {{key: os.environ[key] for key in ("TMPDIR", "FLIGHTCHECK_STATE_DIR",
                         "FLIGHTCHECK_INSTALLER_STATE_DIR", "GIT_CONFIG_GLOBAL")}}
                state["checkout"] = str(Path.cwd())
                state["git"] = subprocess.check_output(
                    ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True).strip()
                (rendezvous / (name + ".tmp")).write_text(json.dumps(state))
                (rendezvous / (name + ".tmp")).replace(rendezvous / name)
                deadline = time.monotonic() + 15
                while not (rendezvous / peer).exists() and time.monotonic() < deadline:
                    time.sleep(0.025)
                assert (rendezvous / peer).exists(), "workers did not overlap"
                assert worktree_file.read_text() == name
                assert tmp_file.read_text() == name
                assert subprocess.check_output(git + ["--get", "fixture.shard"], text=True).strip() == name
            finally:
                worktree_file.unlink(missing_ok=True)
                tmp_file.unlink(missing_ok=True)
                subprocess.run(git + ["--unset", "fixture.shard"], check=False)

        def test_first():
            exercise("first", "second")

        def test_second():
            exercise("second", "first")
    """)
    result = run_native(repo, command(evidence))
    assert result.returncode == 0, result.stdout + result.stderr
    first, second = read(marker / "first"), read(marker / "second")
    assert first.keys() == second.keys()
    assert all(first[key] != second[key] for key in first)
    assert str(repo) not in {first["checkout"], second["checkout"]}
    assert git(repo, "status", "--porcelain") == ""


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

    witness = next(index for index in (1, 2)
                   if any(node.endswith("::TestNativeSubtest::test_subtest")
                          for node in read(reports / f"shard-{index}-phases.json")["collected"]))
    companion = 3 - witness
    for mutation in ("missing", "duplicated", "unexpected-extra", "stale", "wrong-shard", "damaged-log",
                     "interrupted", "same-count-substitution", "hidden-subtest-failure",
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
            if mutation == "same-count-substitution":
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
            verifier.write_json(phases_path, phases)
            receipt["phases_sha256"] = verifier.sha256(phases_path)
            verifier.write_json(receipt_path, receipt)
        with pytest.raises(ValueError):
            verifier.verify(changed)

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
    with subprocess.Popen(command(evidence), cwd=repo, env=environment(repo), stdout=subprocess.PIPE,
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
    assert handoff_status(repo, evidence, first) in {"failed", "pending"}
    first_digest = verifier.sha256(first / "run.json")
    first_artifacts = {path: verifier.sha256(path) for path in first_reports.iterdir()
                       if path.is_file()}

    result = run_native(repo, command(evidence))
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

    mixed = tmp_path / "mixed"
    shutil.copytree(second_reports, mixed)
    shard = next(row["shard"] for row in interrupted if row["status"] == "finished")
    for suffix in (".json", "-phases.json", ".log"):
        name = f"shard-{shard}{suffix}"
        shutil.copyfile(first_reports / name, mixed / name)
    with pytest.raises(ValueError):
        verifier.verify(mixed)
