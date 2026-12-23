"""One foreground native qualification attempt; inherited lease survives controller loss."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from .next_controller import atomic_write
from .next_qualification import (COVERAGE_ENV, artifact_paths, binding, candidate_observation, check_by_id,
                                 execution_environment, file_digest, report_coverage, require)


def interrupt_child(child):
    if child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            return child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    return child.wait()


def run(state_file, identity, lease_fd):
    """Write only this attempt's private native artifacts, never workflow state."""
    with state_file.open(encoding="utf-8") as stream:
        state = json.load(stream)
    attempt = next(item for item in state["attempts"] if item["id"] == identity)
    require(attempt["outcome"] == "RUNNING" and attempt["execution"] == "native", "Attempt is not admitted")
    check = check_by_id(state, attempt["check_id"])
    root = Path(state["checkout"]["root"])
    paths = artifact_paths(state_file.parent, identity)
    env = execution_environment(check)
    started = time.monotonic()
    receipt = {"schema": 1, "attempt_id": identity, "binding": attempt["binding"], "before": None, "after": None,
               "checkout_before": None, "checkout_after": None, "exit_code": None, "outcome": "UNAVAILABLE",
               "coverage": [], "reason": None, "report_digest": None}
    with os.fdopen(os.open(paths["log"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
        try:
            receipt["checkout_before"] = candidate_observation(root)
            receipt["before"] = binding(check, root, env=env)
            expected = {"commit": attempt["candidate"]["commit"], "clean": True}
            require(receipt["checkout_before"] == expected and receipt["before"] == attempt["binding"],
                    "Candidate or effective inputs changed before native execution")
            child_env = dict(env)
            if check["proof"]["report"] == "json":
                child_env[COVERAGE_ENV] = str(paths["report"])
            child = subprocess.Popen([receipt["before"]["executable"], *check["command"][1:]], cwd=root,
                                     stdout=output, stderr=subprocess.STDOUT, env=child_env,
                                     pass_fds=(lease_fd,), start_new_session=True)
            try:
                receipt["exit_code"] = child.wait(timeout=check["timeout_seconds"])
                receipt["outcome"] = "PASSED" if receipt["exit_code"] == 0 else "INTERRUPTED" if receipt["exit_code"] < 0 else "FAILED"
                if receipt["exit_code"] < 0:
                    receipt["reason"] = "Native command terminated by signal " + str(-receipt["exit_code"])
                elif receipt["exit_code"]:
                    receipt["reason"] = "Native command exited with status " + str(receipt["exit_code"])
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                receipt["exit_code"] = interrupt_child(child)
                receipt["outcome"] = "INTERRUPTED"
                receipt["reason"] = "Native check timed out or was interrupted"
            receipt["checkout_after"] = candidate_observation(root)
            receipt["after"] = binding(check, root, env=env)
            if receipt["outcome"] == "PASSED":
                require(receipt["checkout_after"] == expected and receipt["after"] == receipt["before"],
                        "Candidate or effective inputs changed during native execution")
                if check["proof"]["report"] == "json":
                    receipt["coverage"], receipt["report_digest"] = report_coverage(paths["report"], check["proof"])
                else:
                    receipt["coverage"] = check["proof"]["identities"]
        except (ValueError, OSError, TypeError, KeyError, subprocess.TimeoutExpired) as error:
            # A native zero exit without verified inputs/coverage never establishes a pass.
            if receipt["outcome"] == "PASSED":
                receipt["outcome"] = "FAILED"
            receipt["reason"] = str(error)[:300]
            output.write(("\nQualification: " + receipt["reason"] + "\n").encode("utf-8", errors="replace"))
        output.flush()
        os.fsync(output.fileno())
    if paths["report"].exists():
        try:
            # Synchronize the actual native report before committing its receipt.
            report_hash = file_digest(paths["report"])
            with os.fdopen(os.open(paths["report"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                os.fsync(stream.fileno())
            if receipt["report_digest"] is not None:
                require(receipt["report_digest"] == report_hash, "Native report changed before receipt publication")
            receipt["report_digest"] = report_hash
        except (OSError, ValueError):
            if receipt["outcome"] == "PASSED":
                receipt["outcome"] = "FAILED"
                receipt["reason"] = "Native coverage artifact is not a regular intact file"
    receipt["log_digest"] = file_digest(paths["log"])
    receipt["elapsed_seconds"] = time.monotonic() - started
    atomic_write(paths["receipt"], receipt)


def main():
    state_file, identity, lease = sys.argv[1:]
    run(Path(state_file), identity, int(lease))


if __name__ == "__main__":
    main()
