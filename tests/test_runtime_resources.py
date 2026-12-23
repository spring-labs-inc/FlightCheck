"""Native ownership and safe retry witnesses for card runtime generations."""

import json
import os
import shutil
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


@pytest.fixture
def rebooted_local_card(tmp_path, monkeypatch):
    for key in (runtime.SCOPE, runtime.LEDGER, runtime.LEDGER_IDENTITY, runtime.EXTERNAL_BINDING_REQUIRED, runtime.GENERATION):
        monkeypatch.delenv(key, raising=False)
    owner = tmp_path / "card"
    owner.mkdir(mode=0o700)
    code = """
import pathlib, sys
sys.path.insert(0, sys.argv[1])
from runtime_resources import Runtime
Runtime('monitor', 'flight', pathlib.Path(sys.argv[2]), checkout=sys.argv[3])
"""
    checkout = str(tmp_path / "worker")
    subprocess.run([sys.executable, "-B", "-c", code, str(PRODUCT / "status-card"), str(owner), checkout],
                   check=True, capture_output=True)
    launch = runtime.Launch("listener", "flight", owner)
    launch.abandoned(None)
    binding_path = owner / runtime.LOCAL_LEDGER_BINDING
    current = runtime.read_record(binding_path)
    original = json.loads(json.dumps(current))
    for key in ("owner_identity", "ledger_identity"):
        original[key]["device"] += 1
    runtime.write_record(binding_path, original)
    decision = {"reference": "Owner authorizes exact fixture reboot recovery",
                "original_binding_sha256": runtime.digest(original),
                "observed_identity": runtime.local_ledger_identity(owner, owner / "runtime-resources")}
    try:
        yield owner, checkout, decision, original
    finally:
        shutil.rmtree(owner)  # Isolated test directory; the only native process already exited.


def test_idle_runtime_ledger_reconciliation_preserves_generations_and_retries(rebooted_local_card, monkeypatch):
    owner, checkout, decision, original = rebooted_local_card
    ledger = owner / "runtime-resources"
    binding_path = owner / runtime.LOCAL_LEDGER_BINDING
    records = runtime.ledger_generation_records(ledger)
    with pytest.raises(ValueError, match="identity or generation binding changed"):
        runtime.verify_local_ledger(owner)
    write_record = runtime.write_record

    def reconcile(value=decision):
        return runtime.reconcile_local_ledger(owner, value, task="flight", checkouts={checkout})

    def interrupt(path, value, **kwargs):
        if path == binding_path:
            raise OSError("fixture interruption before binding replacement")
        return write_record(path, value, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(runtime, "write_record", interrupt)
        with pytest.raises(OSError, match="fixture interruption"):
            reconcile()
    assert runtime.read_record(binding_path) == original
    history, = owner.glob("runtime-resources.reconciliation-*.json")
    saved = history.read_bytes()
    assert runtime.read_record(history)["original_binding"] == original
    result = reconcile()
    assert result["status"] == "reconciled"
    assert result["registered_absent"] == 1
    assert result["reservations_absent"] == 1
    assert runtime.verify_local_ledger(owner) == ledger
    assert runtime.ledger_generation_records(ledger) == records
    assert reconcile()["status"] == "already_reconciled"
    assert history.read_bytes() == saved
    with pytest.raises(ValueError, match="different recorded decision"):
        reconcile(dict(decision, reference="different owner decision"))
    assert runtime.ledger_generation_records(ledger) == records


@pytest.mark.parametrize("altered", ["observations", "reservations", "state", "identifier"])
def test_runtime_ledger_reconciliation_refuses_changed_receipt(rebooted_local_card, monkeypatch, altered):
    owner, checkout, decision, original = rebooted_local_card
    binding_path = owner / runtime.LOCAL_LEDGER_BINDING
    write_record = runtime.write_record

    def interrupt(path, value, **kwargs):
        if path == binding_path:
            raise OSError("fixture interruption before binding replacement")
        return write_record(path, value, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(runtime, "write_record", interrupt)
        with pytest.raises(OSError, match="fixture interruption"):
            runtime.reconcile_local_ledger(owner, decision, task="flight", checkouts={checkout})
    history, = owner.glob("runtime-resources.reconciliation-*.json")
    receipt = runtime.read_record(history)
    if altered in ("observations", "reservations"):
        del receipt[altered]
    elif altered == "state":
        receipt["observations"][0]["state"] = "running"
    else:
        receipt["observations"][0]["id"] = "f" * 32
    runtime.write_record(history, receipt)
    saved = history.read_bytes()
    with pytest.raises(ValueError, match="recorded runtime absence evidence"):
        runtime.reconcile_local_ledger(owner, decision, task="flight", checkouts={checkout})
    assert runtime.read_record(binding_path) == original
    assert history.read_bytes() == saved


@pytest.mark.parametrize("occupy_during", [1, 2, None], ids=["first", "second", "unchanged"])
def test_runtime_ledger_reconciliation_refreshes_absence_after_authority(rebooted_local_card, monkeypatch, occupy_during):
    owner, checkout, decision, original = rebooted_local_card
    ledger = owner / "runtime-resources"
    binding_path = owner / runtime.LOCAL_LEDGER_BINDING
    record_path, = ledger.glob("*.json")
    record = runtime.read_record(record_path)
    record["port"] = 12345
    runtime.write_record(record_path, record)
    records = runtime.ledger_generation_records(ledger)
    original["generations"] = runtime.generation_bindings(records)
    original["ownership"] = runtime.binding_ownership(records)
    runtime.write_record(binding_path, original)
    decision["original_binding_sha256"] = runtime.digest(original)
    runtime.write_record(record_path.with_suffix(".outcome"), {"record_sha256": runtime.digest(record), "state": "verified_absent"})
    occupied = False
    callbacks = 0
    monkeypatch.setattr(runtime, "endpoint_open", lambda port: occupied)

    def authority():
        nonlocal occupied, callbacks
        callbacks += 1
        if callbacks == occupy_during:
            occupied = True

    if occupy_during is None:
        result = runtime.reconcile_local_ledger(owner, decision, task="flight", checkouts={checkout}, validate_current=authority)
        assert result["status"] == "reconciled"
        assert callbacks == 2
    else:
        with pytest.raises(ValueError, match="endpoint is occupied"):
            runtime.reconcile_local_ledger(owner, decision, task="flight", checkouts={checkout}, validate_current=authority)
        assert runtime.read_record(binding_path) == original
        history = list(owner.glob("runtime-resources.reconciliation-*.json"))
        assert len(history) == (1 if occupy_during == 2 else 0)
        saved = history[0].read_bytes() if history else None
        occupied = False
        assert runtime.reconcile_local_ledger(owner, decision, task="flight", checkouts={checkout},
                                              validate_current=lambda: None)["status"] == "reconciled"
        if saved is not None:
            assert history[0].read_bytes() == saved
    assert runtime.ledger_generation_records(ledger) == records
    assert runtime.reconcile_local_ledger(owner, decision, task="flight", checkouts={checkout})["status"] == "already_reconciled"


@pytest.mark.parametrize(("changed", "reason"), [
    ("generation", "generation evidence or ownership changed"),
    ("ownership", "generation evidence or ownership changed"),
    ("owner-inode", "unchanged directory inodes"),
    ("ledger-inode", "unchanged directory inodes"),
    ("single-device", "same filesystem"),
    ("observation", "identity changed since the owner decision"),
    ("foreign-task", "does not belong to the selected card"),
    ("foreign-host", "does not belong to the selected card"),
    ("foreign-scope", "does not belong to the selected card"),
    ("foreign-checkout", "does not belong to the selected card"),
    ("live", "not independently absent"),
    ("endpoint", "endpoint is occupied"),
    ("child", "child is not independently absent"),
    ("reservation", "launch reservation is unresolved"),
], ids=["generation", "ownership", "owner-inode", "ledger-inode", "single-device", "observation",
        "foreign-task", "foreign-host", "foreign-scope", "foreign-checkout", "live", "endpoint", "child", "reservation"])
def test_runtime_ledger_reconciliation_rejects_unverified_identity(rebooted_local_card, monkeypatch, changed, reason):
    owner, checkout, decision, original = rebooted_local_card
    ledger = owner / "runtime-resources"
    binding_path = owner / runtime.LOCAL_LEDGER_BINDING
    record_path, = ledger.glob("*.json")
    record = runtime.read_record(record_path)

    def reindex():
        records = runtime.ledger_generation_records(ledger)
        original["generations"] = runtime.generation_bindings(records)
        original["ownership"] = runtime.binding_ownership(records)
        runtime.write_record(binding_path, original)
        decision["original_binding_sha256"] = runtime.digest(original)
        assert original["generations"] == runtime.generation_bindings(runtime.ledger_generation_records(ledger))
        assert original["ownership"] == runtime.binding_ownership(runtime.ledger_generation_records(ledger))

    if changed == "generation":
        runtime.write_record(record_path, dict(record, task="changed"))
    elif changed == "ownership":
        original["ownership"][record_path.name]["task"] = "other"
        runtime.write_record(binding_path, original)
        decision["original_binding_sha256"] = runtime.digest(original)
    elif changed in ("owner-inode", "ledger-inode", "single-device"):
        key = "ledger_identity" if changed.startswith("ledger") or changed == "single-device" else "owner_identity"
        original[key]["device" if changed == "single-device" else "inode"] += 1
        runtime.write_record(binding_path, original)
        decision["original_binding_sha256"] = runtime.digest(original)
    elif changed == "observation":
        decision["observed_identity"]["host"] = "different-host"
    elif changed.startswith("foreign-"):
        key = changed.removeprefix("foreign-")
        record[key] = "foreign-value"
        runtime.write_record(record_path, record)
        reindex()
    elif changed == "live":
        monkeypatch.setattr(runtime, "process_identity", lambda pid: record["process"])
    elif changed == "endpoint":
        record["port"] = 12345
        runtime.write_record(record_path, record)
        reindex()
        runtime.write_record(record_path.with_suffix(".outcome"), {"record_sha256": runtime.digest(record), "state": "verified_absent"})
        monkeypatch.setattr(runtime, "endpoint_open", lambda port: True)
    elif changed == "child":
        child = runtime.process_identity(os.getpid())
        assert child and child["pid"] != record["process"]["pid"]
        record["child_process"] = child
        runtime.write_record(record_path, record)
        reindex()
        runtime.write_record(record_path.with_suffix(".outcome"), {"record_sha256": runtime.digest(record), "state": "verified_absent"})
    elif changed == "reservation":
        marker, = ledger.glob("*.abandoned")
        marker.unlink()
        reindex()  # Reservation remains a complete, matching original generation.
    before = runtime.read_record(binding_path)
    with pytest.raises(ValueError, match=reason):
        runtime.reconcile_local_ledger(owner, decision, task="flight", checkouts={checkout})
    assert runtime.read_record(binding_path) == before
    assert not list(owner.glob("runtime-resources.reconciliation-*.json"))
    assert not list(ledger.glob("*.stop"))


def test_ledger_observers_validate_existing_directories_without_creating_them(tmp_path, monkeypatch):
    scope = tmp_path / "scratch"
    scope.mkdir(mode=0o700)
    ledger = tmp_path / "records"
    ledger.mkdir(mode=0o700)
    index = runtime.external_generation_index(ledger, scope, initialize=True)
    monkeypatch.setenv(runtime.SCOPE, str(scope))
    monkeypatch.setenv(runtime.LEDGER_IDENTITY, json.dumps(runtime.owner_identity(ledger)))
    monkeypatch.setenv(runtime.EXTERNAL_BINDING_REQUIRED, str(ledger))

    # A metadata observation must not attempt mkdir, even if the directory
    # currently exists. The existing private ledger remains byte-identical.
    original = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    def attempted_creation(*args, **kwargs):
        pytest.fail("Read-only runtime observation attempted directory creation")
    monkeypatch.setattr(Path, "mkdir", attempted_creation)
    assert runtime.entries(ledger) == []
    assert runtime.verify_external_ledger(ledger) == ledger
    assert runtime.external_generation_index(ledger, scope, required=True) == index
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == original

    # Loss of the original directory must be an explicit observation failure,
    # without recreating it or changing its retained generation binding.
    ledger.rmdir()
    assert runtime.entries(ledger) == []
    with pytest.raises(ValueError, match="ledger is unavailable"):
        runtime.verify_external_ledger(ledger)
    with pytest.raises(ValueError, match="ledger is unavailable"):
        runtime.external_generation_index(ledger, scope, required=True)
    assert not ledger.exists()
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == original
