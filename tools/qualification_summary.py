"""Summarize an individual recorder attempt without replaying its native log."""

import argparse
import hashlib
import json
import time
from pathlib import Path


OUTCOMES = ("passed", "skipped", "expected_failures", "failed")
PHASES = {"setup", "call", "teardown"}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def retained_report(run, receipt, name):
    expected = receipt.get("artifacts", {}).get(name)
    if expected is None:
        return None
    index = receipt["request"]["artifacts"].index(name)
    path = run / f"artifact-{index}"
    if sha256(path) != expected:
        raise ValueError(f"Retained {name} digest does not match")
    return json.loads(path.read_bytes())


def read_run(run):
    receipt = json.loads((run / "run.json").read_bytes())
    if receipt["run_id"] != run.name:
        raise ValueError("Run identity does not match the receipt")
    output = receipt["output"]
    if output["path"] != "output.log":
        raise ValueError("Unexpected native log path")
    log = run / output["path"]
    if output.get("sha256") and sha256(log) != output["sha256"]:
        raise ValueError("Native log digest does not match")
    coverage = retained_report(run, receipt, "coverage.json")
    phases = retained_report(run, receipt, "phases.json")
    return receipt, log, coverage, phases


def bounded(value, limit=180):
    value = "".join(char if char.isprintable() else ascii(char)[1:-1] for char in str(value))
    raw = value.encode("utf-8", "backslashreplace")
    if len(raw) <= limit:
        return value
    return raw[:limit - 3].decode("utf-8", "ignore") + "..."


def durations(phases):
    if phases is None:
        return {}
    return {
        node: sum(event["duration_seconds"] for event in events
                  if not event["subtest"] and event["when"] in PHASES)
        for node, events in phases["events"].items()
    }


def display(run, recorder_exit):
    receipt, log, coverage, phases = read_run(run)
    status = receipt["status"]
    if recorder_exit == 0 and (status != "finished" or receipt["exit_code"] != 0):
        raise ValueError("Zero recorder exit contradicts the retained attempt")
    result = [f"Recorder exit {recorder_exit}, native exit {receipt['exit_code']}, status {bounded(status)}."]
    elapsed = (receipt.get("finished_at") or time.time()) - receipt["started_at"]
    result.append(f"Wall time {elapsed:.2f}s.")
    if coverage is not None:
        result.append(", ".join(f"{len(coverage[key])} {key.replace('_', ' ')}" for key in OUTCOMES)
                      + f", {len(phases['incomplete']) if phases else 0} incomplete.")
        failures = coverage["failed"]
        for node in failures[:6]:
            result.append(f"Failed: {bounded(node)}")
            events = phases["events"].get(node, []) if phases else []
            failure = next((event for event in events
                            if event["subtest"] and event["outcome"] == "failed"), None)
            if failure is not None:
                result.append(f"  Subtest: {bounded(failure['context'])}")
        if len(failures) > 6:
            result.append(f"{len(failures) - 6} further failures in retained coverage.")
    elif receipt["coverage"]["reported"]:
        result.append(f"Native totals: {bounded(receipt['coverage']['reported'])}.")
    else:
        result.append("Native counts unavailable.")
    timings = sorted(durations(phases).items(), key=lambda pair: (-pair[1], pair[0]))[:5]
    for node, total in timings:
        result.append(f"{total:.2f}s {bounded(node)}")
    count = log.stat().st_size if log.exists() else 0
    result.append(f"Original output ({count} bytes): {log}")
    return "\n".join(result) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--recorder-exit", required=True, type=int)
    args = parser.parse_args()
    try:
        print(display(args.run, args.recorder_exit), end="")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"Cannot summarize {args.run}: {bounded(error)}\n")
    return args.recorder_exit


if __name__ == "__main__":
    raise SystemExit(main())
