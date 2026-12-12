"""Calibrate a measured fixture against a pinned reference and a known partial patch."""

from hashlib import sha256
from pathlib import Path
import tempfile

from .benchmark_plan import frozen_command_files
from .benchmark_run import _apply, _candidate, _json, _program, _record_check, _setup
from .transaction import no_links


def verify_fixture(plan, fixture_id, partial_patch, output, source):
    fixture = next((item for item in plan["fixtures"] if item["id"] == fixture_id), None)
    if fixture is None:
        raise ValueError("Select a fixture from the frozen plan")
    if not all(fixture.get(key) for key in ("brief", "allowed_paths", "revision", "reference", "checkout", "checks", "grader")):
        raise ValueError("Freeze a behavioral brief, baseline, reference, public checks and private grader")
    if fixture["revision"] == fixture["reference"]:
        raise ValueError("Fixture calibration requires separate baseline and reference pins")
    if not fixture.get("command_inputs") or fixture["command_inputs"] != frozen_command_files(fixture):
        raise ValueError("Fixture calibration requires the frozen command inputs")
    if fixture["command_inputs"]["unavailable"]:
        raise ValueError("Fixture public check or grader input is unavailable")
    for path, digest in fixture.get("input_files", {}).items():
        if sha256(no_links(Path(path)).read_bytes()).hexdigest() != digest:
            raise ValueError("Fixture calibration input changed: " + str(path))
    checkout = Path(fixture["checkout"]).resolve(strict=True)
    _program(fixture["grader"], checkout, grader=True, revision=fixture["revision"])
    patch = no_links(Path(partial_patch).absolute()).read_bytes()
    directory = Path(tempfile.mkdtemp(prefix="fixture-proof-", dir=output))
    records = {}
    limit = plan["limits"]["attempt_seconds"]
    for kind in ("baseline", "reference", "known_partial"):
        folder = directory / kind
        folder.mkdir(mode=0o700)
        revision = fixture["reference"] if kind == "reference" else fixture["revision"]
        checkout = _setup(folder, fixture, revision)
        if kind == "known_partial":
            _apply(checkout, patch.decode(), fixture, lambda: limit)
        candidate = _candidate(checkout)
        commands = [("private-grader", fixture["grader"])]
        if kind != "baseline":
            commands.extend((f"public-check-{index}", command) for index, command in enumerate(fixture["checks"], 1))
        checks = {}
        for label, command in commands:
            record = _record_check(source, checkout, folder / label, command, f"{kind} fixture {label}", limit)
            if _candidate(checkout) != candidate:
                raise ValueError("Fixture calibration command changed the candidate")
            checks[label] = {key: record[key] for key in ("status", "exit_code", "receipt", "receipt_sha256")}
        records[kind] = {"revision": revision, "candidate": candidate, "checks": checks}
    if fixture["command_inputs"] != frozen_command_files(fixture):
        raise ValueError("Fixture calibration commands changed during evidence collection")

    def exits(kind, label, expected):
        result = records[kind]["checks"][label]
        return result["status"] == "finished" and result["exit_code"] == expected and result["receipt"] is not None

    calibrated = (len({row["candidate"] for row in records.values()}) == 3
                  and exits("baseline", "private-grader", 1)
                  and exits("reference", "private-grader", 0)
                  and exits("known_partial", "private-grader", 1)
                  and all(exits(kind, label, 0) for kind in ("reference", "known_partial")
                          for label in records[kind]["checks"] if label.startswith("public-check-")))
    data = {"schema": "flightcheck.benchmark-fixture-proof/1", "plan_sha256": plan["sha256"],
            "fixture": fixture["id"], "brief": fixture["brief"], "partial_patch_sha256": sha256(patch).hexdigest(),
            "records": records, "calibrated": calibrated}
    report = directory / "proof.json"
    _json(report, data)
    if not calibrated:
        raise ValueError("Fixture proof rejected the reference or did not distinguish the partial patch: " + str(report))
    return {"calibrated": True, "proof": str(report)}
