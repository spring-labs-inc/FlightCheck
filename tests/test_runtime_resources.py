"""Native ownership and safe retry witnesses for card runtime generations."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


PRODUCT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(PRODUCT / "status-card"))
import runtime_resources as runtime


@pytest.fixture
def processes(tmp_path):
    scope = tmp_path / "scratch"
    scope.mkdir()
    ledger = tmp_path / "records"
    ledger.mkdir(mode=0o700)
    children = []

    def start(name, port=0):
        owner = scope / name
        owner.mkdir()
        env = dict(os.environ, **{runtime.SCOPE: str(scope.resolve()), runtime.LEDGER: str(ledger.resolve()),
                                 runtime.LEDGER_IDENTITY: json.dumps(runtime.owner_identity(ledger))})
        code = """
import pathlib, socket, sys, time
sys.path.insert(0, sys.argv[1])
from runtime_resources import Runtime
with socket.socket() as listener:
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(('127.0.0.1', int(sys.argv[4])))
    listener.listen()
    resource = Runtime('listener', sys.argv[2], pathlib.Path(sys.argv[3]), port=listener.getsockname()[1])
    print(resource.path, flush=True)
    while not resource.stop_requested():
        time.sleep(.02)
"""
        child = subprocess.Popen([sys.executable, "-B", "-c", code, str(PRODUCT / "status-card"), name, str(owner), str(port)],
                                 env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        children.append(child)
        import select
        assert select.select([child.stdout], [], [], 5)[0], "runtime did not register"
        path = Path(child.stdout.readline().strip())
        assert path.is_file(), child.stderr.read()
        return child, path

    try:
        yield scope, ledger, start
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=5)
            child.stdout.close()
            child.stderr.close()


def test_registered_runtime_teardown_is_exact_and_retryable(processes):
    scope, ledger, start = processes
    child, record_path = start("own")
    neighbor, neighbor_path = start("other")
    record = runtime.read_record(record_path)
    before = runtime.reconcile(record_path, scope=scope)
    assert before["state"] == "running"
    assert not record_path.with_suffix(".stop").exists()
    results = runtime.reconcile_scope(ledger, scope=scope, stop=True, owner_root=scope / "own")
    assert [row["state"] for row in results] == ["stopped"]
    child.wait(timeout=5)
    assert not runtime.endpoint_open(record["port"])
    assert runtime.reconcile(record_path, scope=scope, stop=True)["state"] == "absent"
    assert neighbor.poll() is None
    assert runtime.reconcile(neighbor_path, scope=scope)["state"] == "running"
    assert not neighbor_path.with_suffix(".stop").exists()
    assert runtime.read_record(record_path) == record


def test_identity_and_endpoint_reuse_preserves_neighbor(processes, monkeypatch):
    scope, _, start = processes
    child, path = start("owned")
    neighbor, other_path = start("neighbor")
    own = runtime.read_record(path)
    other = runtime.read_record(other_path)
    actual = runtime.process_identity
    replaced = dict(other["process"], pid=own["process"]["pid"])
    assert replaced != own["process"] and replaced["pid"] == own["process"]["pid"]
    with monkeypatch.context() as generation:
        generation.setattr(runtime, "process_identity", lambda pid: replaced if pid == own["process"]["pid"] else actual(pid))
        result = runtime.reconcile(path, scope=scope, stop=True)
        assert result["state"] == "unresolved"
        assert "identity changed" in result["reason"]
        assert not path.with_suffix(".stop").exists()
        assert neighbor.poll() is None and child.poll() is None
        assert not other_path.with_suffix(".stop").exists()

    child.terminate()
    child.wait(timeout=5)
    assert actual(own["process"]["pid"]) is None
    assert not runtime.endpoint_open(own["port"])
    replacement, replacement_path = start("endpoint-replacement", own["port"])
    assert replacement.poll() is None and runtime.endpoint_open(own["port"])
    result = runtime.reconcile(path, scope=scope, stop=True)
    assert result["state"] == "unresolved"
    assert "endpoint is occupied" in result["reason"]
    assert not path.with_suffix(".stop").exists()
    assert not replacement_path.with_suffix(".stop").exists()
    assert runtime.reconcile(replacement_path, scope=scope)["state"] == "running"
    assert neighbor.poll() is None and replacement.poll() is None
    assert runtime.endpoint_open(own["port"])
