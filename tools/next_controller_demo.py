"""Synthetic Phase 1 CLI walkthrough and local latency probe; no legacy helpers."""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time


SOURCE = Path(__file__).resolve().parents[1] / "src"


def native_counters(path):
    """Return only total counters from the explicitly selected Codex session."""
    usage = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue  # The active client can be appending a final partial line.
            payload = entry.get("payload", {})
            if entry.get("type") == "event_msg" and payload.get("type") == "token_count":
                total = (payload.get("info") or {}).get("total_token_usage")
                if isinstance(total, dict):
                    usage = total
    if usage is None:
        return {"available": False}
    keys = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
    counters = {key: usage.get(key) for key in keys}
    if isinstance(counters["input_tokens"], int) and isinstance(counters["cached_input_tokens"], int):
        counters["uncached_input_tokens"] = counters["input_tokens"] - counters["cached_input_tokens"]
    return {"available": True, **counters}


def latency(samples):
    values = sorted(samples)
    return {"n": len(values), "median_ms": round(statistics.median(values), 2),
            "p95_ms": round(values[math.ceil(len(values) * .95) - 1], 2), "max_ms": round(values[-1], 2)}


def demonstrate():
    with tempfile.TemporaryDirectory(prefix="flightcheck-next-demo-") as temporary:
        area = Path(temporary)
        checkout = area / "checkout"
        checkout.mkdir()
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env["PYTHONPATH"] = str(SOURCE)
        def git(*args):
            subprocess.run(["git", "-C", str(checkout), *args], env=env, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        git("init", "-q", "-b", "synthetic-next", "--template=")
        git("config", "user.name", "Synthetic Next fixture")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "core.hooksPath", os.devnull)
        git("remote", "add", "origin", "https://example.invalid/demo.git")
        (checkout / "product.txt").write_text("synthetic\n")
        git("add", "product.txt")
        git("commit", "-qm", "Synthetic initial candidate")
        contract = area / "contract.json"
        contract.write_text(json.dumps({"title": "Synthetic Standard flight", "scope": "Local CLI contract demonstration",
            "acceptance": ["Canonical stages and current disposition"], "owner_reference": "Synthetic owner decision",
            "checkout_branch": "synthetic-next", "material_risk": True, "risk_reason": "Synthetic shared boundary",
            "ui": {"applicable": True, "surface": "synthetic-ui-v1"},
            "checks": [{"id": "cheap", "stage": "CHEAP_TESTS", "command": [sys.executable, "-c", "print('cheap fixture passed')"]},
                       {"id": "gate", "stage": "AUTHORITATIVE_GATES", "command": [sys.executable, "-c", "print('gate fixture passed')"]}]}))
        command = [sys.executable, "-B", "-m", "flightcheck_cli.next_controller", "--checkout", str(checkout),
                   "--state-dir", str(area / "registry")]
        statuses, transitions, native_checks, trace = [], [], [], []
        sequence = 0
        def invoke(*args, expected=0):
            start = time.perf_counter()
            result = subprocess.run(command + list(args), env=env, capture_output=True, text=True)
            duration = (time.perf_counter() - start) * 1000
            if result.returncode != expected:
                raise RuntimeError(f"Unexpected {args[0]} response: {result.stdout} {result.stderr}")
            if args[0] == "status":
                statuses.append(duration)
            elif args[0] == "check" and expected == 0:
                native_checks.append(duration)
            elif args[0] in ("next", "progress", "review") and expected == 0:
                transitions.append(duration)
            return json.loads(result.stdout)
        state = invoke("start", "--contract", str(contract))
        identity = state["flight_id"]
        trace.append({"action": "start", "stage": state["stage"]})
        def mutate(op, *args, expected=0):
            nonlocal state, sequence
            sequence += 1
            response = invoke(op, "--expected-revision", str(state["revision"]), "--request-id", str(sequence), *args, expected=expected)
            if expected:
                trace.append({"action": op, "rejected": response["reason"]})
            else:
                state = response
                if op == "next":
                    trace.append({"action": op, "stage": state["stage"], "result": state["result"]})
            return response
        def progress(kind, *args):
            return mutate("progress", "--kind", kind, "--reference", "Synthetic observation", *args)
        mutate("next", expected=1)
        progress("plan")
        mutate("next")
        mutate("next", expected=1)
        progress("prototype", "--surface", "synthetic-ui-v1")
        progress("ui-approve", "--surface", "synthetic-ui-v1")
        mutate("next")
        progress("implemented")
        mutate("next")
        mutate("check", "--id", "cheap")
        mutate("next")
        mutate("next", expected=1)
        mutate("review", "--role", "CODE", "--verdict", "APPROVE", "--reference", "Synthetic independent early judgment")
        mutate("next")
        mutate("check", "--id", "gate")
        mutate("next")
        mutate("review", "--role", "CODE", "--verdict", "APPROVE", "--reference", "Synthetic independent final judgment")
        mutate("next")
        mutate("next", expected=1)
        for _ in range(20):
            state = invoke("status")
        (checkout / "product.txt").write_text("edited candidate\n")
        stale = invoke("status")
        resumed = invoke("resume")
        assert state["result"] == "APPROVE" and stale["result"] is None
        assert resumed["flight_id"] == identity and resumed["stage"] == "UI_APPROVAL"
        trace.append({"action": "edit and resume", "stable_flight_id": True, "stage": resumed["stage"],
                      "result": resumed["result"], "historical_attempts": resumed["historical_attempts"],
                      "historical_reviews": resumed["historical_reviews"]})
        return {"trace": trace, "status": latency(statuses), "transitions": latency(transitions),
                "native_checks": latency(native_checks)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-log", type=Path, help="Optional current session JSONL path for native cumulative counters")
    parser.add_argument("--counters-only", action="store_true", help="Read the selected native counters without running the demo")
    args = parser.parse_args()
    if args.counters_only and not args.codex_log:
        parser.error("--counters-only needs --codex-log")
    result = {} if args.counters_only else demonstrate()
    if args.codex_log:
        result["native_codex_counters"] = native_counters(args.codex_log)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
