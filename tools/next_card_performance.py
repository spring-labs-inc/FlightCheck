"""Disposable local card observation measurements; no legacy flights, provider or persistent services."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import copy
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from flightcheck_cli import next_card, next_card_server, next_controller, next_qualification


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True, timeout=10)


def step(controller, operation, **payload):
    state = controller.status()
    args = SimpleNamespace(flight=state["flight_id"], expected_revision=state["revision"],
                           request_id=str(uuid.uuid4()), **payload)
    if operation == "check":
        return controller.check(args)
    return controller.mutate(args, operation, payload)


def finish(controller, initial=False):
    if initial:
        step(controller, "progress", kind="plan", reference="Synthetic plan", surface=None)
        step(controller, "next")
    step(controller, "progress", kind="implemented", reference="Synthetic work", surface=None)
    step(controller, "next")
    step(controller, "check", id="cheap")
    step(controller, "next")
    step(controller, "check", id="gate")
    step(controller, "next")
    step(controller, "review", role="CODE", verdict="APPROVE", reference="Synthetic review")
    return step(controller, "next")


def fixture(area, registry, name, parent=None):
    root = area / name
    root.mkdir()
    git(root, "init", "-q", "-b", "synthetic-topic", "--template=")
    git(root, "config", "user.name", "Synthetic owner")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "core.hooksPath", os.devnull)
    git(root, "remote", "add", "origin", "https://github.com/example/demo.git")
    (root / "product.txt").write_text("fixture\n")
    (root / "dep.txt").write_bytes(b"dependency\n" * 2048)
    (root / "test.py").write_text("from pathlib import Path\nassert Path('product.txt').read_text()\nprint('synthetic pass')\n")
    (root / "empty" / "nested").mkdir(parents=True)
    runtime = area / (name + ".runtime")
    runtime.write_bytes(b"runtime\n" * 2048)
    git(root, "add", ".")
    git(root, "commit", "-qm", "Synthetic baseline")
    controller = next_controller.Controller(root, registry)
    checks = []
    for identity, stage in (("cheap", "CHEAP_TESTS"), ("gate", "AUTHORITATIVE_GATES")):
        checks.append({"id": identity, "stage": stage, "command": [sys.executable, "-B", "test.py"],
                       "proof": {"identities": [{"test": identity, "assertion": "pass"}], "report": "exit",
                                 "inputs": ["product.txt", "dep.txt", "test.py"],
                                 "runtime_inputs": [str(runtime)], "environment": [], "isolation": "checkout-readonly",
                                 "arrangement": "Synthetic fixture", "reuse": False, "reuse_reason": "Measure native receipts"}})
    context = {"issue": "https://github.com/example/demo/issues/900"}
    if parent:
        context = {"parent_flight_id": parent}
    controller.start({"title": name, "scope": "Synthetic measurement", "owner_reference": "Fixture authorization",
                      "acceptance": ["Native checks pass"], "checkout_branch": "synthetic-topic", "material_risk": False,
                      "risk_reason": "Synthetic", "ui": {"applicable": False, "reason": "CLI"}, "checks": checks,
                      "qualification": {"impact": "broad", "reason": "Synthetic inventory", "affected": ["cheap"], "mandatory": ["gate"]},
                      "card_context": context})
    result = finish(controller, initial=True)
    assert result["result"] == "APPROVE", result
    return controller, result["flight_id"]


def usage():
    own = resource.getrusage(resource.RUSAGE_SELF)
    child = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {"self_cpu_s": own.ru_utime + own.ru_stime, "child_cpu_s": child.ru_utime + child.ru_stime,
            "block_reads": own.ru_inblock + child.ru_inblock, "block_writes": own.ru_oublock + child.ru_oublock,
            "peak_rss_bytes": own.ru_maxrss * (1 if sys.platform == "darwin" else 1024)}


def percentile(values, percent):
    return sorted(values)[min(len(values) - 1, max(0, int(len(values) * percent + 0.999999) - 1))]


def measure(port, identities, waves, interval):
    counts = Counter()
    lock = threading.Lock()
    original = {"popen": subprocess.Popen, "stat": os.stat, "lstat": os.lstat, "fd_open": os.open,
                "io_open": io.open, "digest": next_qualification.file_digest}

    def wrapper(name):
        def run(*args, **kwargs):
            with lock:
                counts[name] += 1
                if name == "popen":
                    command = args[0] if args else kwargs.get("args", [])
                    if isinstance(command, (tuple, list)) and command and Path(command[0]).name == "git":
                        counts["git"] += 1
                elif name == "digest":
                    try:
                        counts["digest_bytes"] += original["stat"](args[0]).st_size
                    except OSError:
                        pass
            return original[name](*args, **kwargs)
        return run

    def request(identity):
        started = time.perf_counter()
        connection = HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            connection.request("GET", f"/card/{identity}/status.json")
            response = connection.getresponse()
            result = json.loads(response.read())
            assert response.status == 200 and result["flight_id"] == identity, result
            return (time.perf_counter() - started) * 1000, result["state"]
        finally:
            connection.close()

    before = usage()
    start = time.perf_counter()
    latencies = []
    states = Counter()
    with patch.object(subprocess, "Popen", wrapper("popen")), patch.object(os, "stat", wrapper("stat")), \
         patch.object(os, "lstat", wrapper("lstat")), patch.object(os, "open", wrapper("fd_open")), \
         patch.object(io, "open", wrapper("io_open")), patch.object(next_qualification, "file_digest", wrapper("digest")), \
         ThreadPoolExecutor(max_workers=max(1, len(identities))) as pool:
        for wave in range(waves):
            for latency, state in pool.map(request, identities):
                latencies.append(latency)
                states[state] += 1
            if wave + 1 < waves:
                time.sleep(max(0, start + (wave + 1) * interval - time.perf_counter()))
    elapsed = time.perf_counter() - start
    after = usage()
    return {"requests": len(latencies), "p50_ms": round(statistics.median(latencies), 2),
            "p95_ms": round(percentile(latencies, .95), 2), "elapsed_s": round(elapsed, 3),
            "cpu_self_s": round(after["self_cpu_s"] - before["self_cpu_s"], 4),
            "cpu_children_s": round(after["child_cpu_s"] - before["child_cpu_s"], 4),
            "block_reads": after["block_reads"] - before["block_reads"],
            "block_writes": after["block_writes"] - before["block_writes"],
            "peak_rss_bytes": after["peak_rss_bytes"], "counts": dict(counts), "states": dict(states)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--waves", type=int, default=6)
    parser.add_argument("--interval", type=float, default=1.2)
    parser.add_argument("--historical-attempts", type=int, default=300)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="next-card-perf-") as tmp:
        area = Path(tmp)
        registry = area / "registry"
        registry.mkdir(mode=0o700)
        producer = next_card.CardStore(registry)
        token = b"p" * 32
        first, identity = fixture(area, registry, "parent")
        producer.publish(first, identity, token)
        # Separate reader instance models the independently running local listener.
        store = next_card.CardStore(registry)
        listener = next_card_server.CardServer(store, 0)
        thread = threading.Thread(target=listener.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
        thread.start()
        port = listener.server_address[1]
        try:
            result = {}
            before = usage()
            time.sleep(2)
            after = usage()
            result["listener_no_requests"] = {"elapsed_s": 2, "cpu_self_s": round(after["self_cpu_s"] - before["self_cpu_s"], 4),
                                              "cpu_children_s": round(after["child_cpu_s"] - before["child_cpu_s"], 4),
                                              "peak_rss_bytes": after["peak_rss_bytes"]}
            result["single_cold"] = measure(port, [identity], 1, args.interval)
            result["single_unchanged"] = measure(port, [identity], args.waves, args.interval)
            # Establish a fresh observation, then dirty an existing empty directory
            # between full verification windows without changing a tracked file.
            producer.publish(first, identity, token)
            measure(port, [identity], 1, args.interval)
            untracked = first.root / "empty" / "nested" / "new.txt"
            untracked.write_text("synthetic untracked addition\n")
            time.sleep(args.interval)
            result["empty_directory_intermediate"] = measure(port, [identity], 2, args.interval)
            untracked.unlink()
            producer.publish(first, identity, token)
            # Actual candidate change, last-coherent observation, then native requalification.
            (first.root / "product.txt").write_text("changed fixture\n")
            git(first.root, "add", "product.txt")
            git(first.root, "commit", "-qm", "Synthetic rollover")
            result["rollover_before_publication"] = measure(port, [identity], 1, args.interval)
            producer.publish(first, identity, token)
            assert finish(first)["result"] == "APPROVE"
            producer.publish(first, identity, token)
            result["rollover_requalified"] = measure(port, [identity], 1, args.interval)

            # Amplify only obsolete historical attempt records from a genuine prior
            # candidate. Current attempts and all current receipts remain untouched.
            state = first.load()
            obsolete = next(item for item in state["attempts"] if item["candidate"] != state["candidate"])
            generated = []
            for _ in range(args.historical_attempts):
                attempt = copy.deepcopy(obsolete)
                attempt["id"] = str(uuid.uuid4())
                generated.append(attempt)
            state["attempts"] = generated + state["attempts"]
            next_controller.event(state, "note", reference="Synthetic historical load fixture")
            next_controller.atomic_write(first.path, state)
            producer.publish(first, identity, token)
            result["history_state_bytes"] = first.path.stat().st_size
            result["history_cold"] = measure(port, [identity], 1, args.interval)
            result["history_unchanged"] = measure(port, [identity], args.waves, args.interval)
            identities = [identity]
            for name, parent in (("helper", identity), ("separate-one", None), ("separate-two", None)):
                other, other_id = fixture(area, registry, name, parent)
                producer.publish(other, other_id, token)
                identities.append(other_id)
            # Renew the originally measured card's lease after fixture setup.
            producer.publish(first, identity, token)
            result["four_cards_cold"] = measure(port, identities, 1, args.interval)
            result["four_cards_unchanged"] = measure(port, identities, args.waves, args.interval)
            result["same_route_four_observers"] = measure(port, [identity] * 4, args.waves, args.interval)
            print(json.dumps(result, indent=2, sort_keys=True))
        finally:
            listener.shutdown()
            thread.join(timeout=3)
            listener.server_close()


if __name__ == "__main__":
    main()
