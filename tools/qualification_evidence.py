"""Partition pytest identities and independently verify a two-shard evidence set."""

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import tempfile


OUTCOMES = ("passed", "skipped", "expected_failures", "failed")
PHASES = {"setup", "call", "teardown"}
NATIVE_OUTCOMES = {"passed", "skipped", "failed"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def regular_file(path):
    require(path.is_file() and not path.is_symlink(), f"Missing or linked evidence file: {path.name}")


def unique_fields(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Evidence JSON contains duplicate fields")
    return result


def read_json(path):
    regular_file(path)
    return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)


def write_json(path, value):
    raw = json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as stream:
        pending = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def sha256(path):
    regular_file(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_json(path, expected_digest):
    regular_file(path)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected_digest, f"Evidence digest differs: {path.name}")
    return json.loads(raw, object_pairs_hook=unique_fields)


def finite_duration(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def identities(value, label):
    require(isinstance(value, list) and all(isinstance(node, str) and node for node in value),
            f"Invalid native IDs in {label}")
    result = set(value)
    require(len(result) == len(value), f"Duplicate native ID in {label}")
    return result


def partition(inventory, timings):
    """Assign slow tests first with stable tie breaking, then restore native order."""
    identities(inventory, "inventory")
    require(len(inventory) >= 2, "Qualification needs at least two native tests")
    weights = {node: timings.get(node, 1.0) for node in inventory}
    require(all(finite_duration(value) for value in weights.values()), "Invalid historical test duration")
    totals = [0.0, 0.0]
    counts = [0, 0]
    destinations = {}
    for node in sorted(inventory, key=lambda node: (-weights[node], node)):
        shard = min((0, 1), key=lambda index: (totals[index], counts[index], index))
        destinations[node] = shard
        totals[shard] += weights[node]
        counts[shard] += 1
    return [[node for node in inventory if destinations[node] == shard] for shard in (0, 1)], totals


def valid_event(event):
    return (
        isinstance(event, dict)
        and isinstance(event.get("when"), str)
        and event["when"] in PHASES
        and isinstance(event.get("outcome"), str)
        and event["outcome"] in NATIVE_OUTCOMES
        and type(event.get("xfail")) is bool
        and type(event.get("subtest")) is bool
        and finite_duration(event.get("duration_seconds"))
        and (isinstance(event.get("context"), str) if event["subtest"] else event.get("context") is None)
    )


def native_outcome(events):
    if not isinstance(events, list) or not events or not all(map(valid_event, events)):
        return None
    ordinary = [event for event in events if not event["subtest"]]
    phases = {event["when"]: event["outcome"] for event in ordinary}
    if len(ordinary) != len(phases) or not {"setup", "teardown"} <= phases.keys():
        return None
    expected = ["setup", "call", "teardown"] if phases["setup"] == "passed" else ["setup", "teardown"]
    if [event["when"] for event in ordinary] != expected:
        return None
    if any(event["outcome"] == "failed" for event in events):
        return "failed"
    skipped = [event for event in ordinary if event["outcome"] == "skipped"]
    if skipped:
        return "expected_failures" if all(event["xfail"] for event in skipped) else "skipped"
    return "passed"


def classify(collected, events):
    """Reconcile ordinary phases and subtests against an explicit native inventory."""
    assigned = identities(collected, "native collection")
    require(isinstance(events, dict), "Invalid native phase events")
    coverage = {outcome: [] for outcome in OUTCOMES}
    incomplete = sorted(events.keys() - assigned)
    for node in sorted(assigned):
        outcome = native_outcome(events.get(node))
        if outcome is None:
            incomplete.append(node)
        else:
            coverage[outcome].append(node)
    return coverage, sorted(incomplete)


def bound(record, label, **fields):
    require(isinstance(record, dict) and type(record.get("schema")) is int and record["schema"] == 1,
            f"Unsupported {label} schema")
    for name, value in fields.items():
        require(name in record and type(record[name]) is type(value) and record[name] == value,
                f"{label} differs from the frozen {name}")


def verify_shard(directory, index, assignment, plugins, inputs, spec_digest, attempt, manifest_digest):
    name = f"shard-{index}"
    receipt = read_json(directory / f"{name}.json")
    bound(receipt, f"{name} receipt", attempt=attempt, shard=index, manifest_sha256=manifest_digest)
    log = directory / f"{name}.log"
    log_digest = sha256(log)
    require(receipt.get("log_sha256") == log_digest, f"{name} native log digest differs")
    require(receipt.get("status") == "finished", f"{name} did not finish: {receipt.get('status')}")
    require(type(receipt.get("exit_code")) is int and receipt["exit_code"] == 0,
            f"{name} native process failed: {receipt.get('exit_code')}")
    started, finished, duration = (receipt.get(key) for key in ("started_at", "finished_at", "duration_seconds"))
    require(all(map(finite_duration, (started, finished, duration))) and duration > 0
            and abs((finished - started) - duration) < 0.001, f"{name} duration is invalid")
    require(type(receipt.get("log_bytes")) is int and receipt["log_bytes"] == log.stat().st_size,
            f"{name} native log size differs")
    state = receipt.get("state_directories")
    require(isinstance(state, dict) and bool(state), f"{name} mutable state paths are missing")
    paths = [receipt.get("worktree"), *state.values()]
    identities(paths, f"{name} mutable state paths")
    home = Path(paths[0]).parent
    require(home.is_absolute() and all(Path(path).parent == home for path in paths),
            f"{name} mutable paths do not share one dedicated root")
    phases = checked_json(directory / f"{name}-phases.json", receipt.get("phases_sha256"))
    bound(phases, f"{name} phase report", attempt=attempt, shard=index, inputs=inputs,
          manifest_sha256=manifest_digest, spec_sha256=spec_digest, collected=assignment, plugins=plugins,
          pytest_exit_code=0, spec_changed=False, interrupted=False)
    native_start = phases.get("native_started_monotonic")
    native_finish = phases.get("native_finished_monotonic")
    require(finite_duration(native_start) and finite_duration(native_finish) and native_start < native_finish,
            f"{name} native execution interval is invalid")
    coverage, incomplete = classify(assignment, phases.get("events"))
    require(not incomplete and phases.get("incomplete") == [],
            f"{name} has incomplete or unexpected native phases")
    require(not coverage["failed"], f"{name} failed native tests or subtests: {len(coverage['failed'])}")
    subtests = Counter(
        "expected_failures" if event["outcome"] == "skipped" and event["xfail"] else event["outcome"]
        for events in phases["events"].values() for event in events if event["subtest"]
    )
    return coverage, subtests, {
        "shard": index,
        "identities": len(assignment),
        "exit_code": receipt["exit_code"],
        "pytest_exit_code": phases["pytest_exit_code"],
        "duration_seconds": receipt["duration_seconds"],
        "started_at": started,
        "finished_at": finished,
        "native_started_monotonic": native_start,
        "native_finished_monotonic": native_finish,
        "execution_root": str(home),
        "log_bytes": log.stat().st_size,
        "log_sha256": log_digest,
    }


def verify_local_runtime_cleanup(report, scratch, seen, host):
    """Verify the original local-ledger snapshots retained before scratch disposal."""
    local = report.get("local_scopes")
    require(isinstance(local, list) and len(local) == 3, "Local fixture runtime scope inventory is missing")
    count = len(seen)

    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def generations(rows):
        return sorted(json.dumps(row.get("resource") or row["intent"], sort_keys=True) for row in rows)

    for name, scope in zip(("c", "1", "2"), local):
        root = scratch / name
        bound(scope, "local fixture runtime cleanup", scope=str(root), clean=True, blockers=[])
        final = scope.get("final_observation", {})
        bound(final, "final local fixture runtime cleanup", scope=str(root), clean=True, blockers=[])
        ledgers, final_ledgers = scope.get("ledgers"), final.get("ledgers")
        require(isinstance(ledgers, list) and isinstance(final_ledgers, list) and len(ledgers) == len(final_ledgers),
                "Local fixture ledger settlement is incomplete")
        paths = set()
        for ledger, last in zip(ledgers, final_ledgers):
            path = Path(ledger["ledger"])
            owner = path.parent
            require(path.is_absolute() and path.name == "runtime-resources" and owner.is_relative_to(root)
                    and path not in paths, "Local runtime ledger is outside the exact original fixture")
            paths.add(path)
            require(set(ledger["identity"]) == {"device", "inode"}
                    and all(type(value) is int for value in ledger["identity"].values()), "Local runtime ledger identity is missing")
            for field in ("ledger", "identity", "binding", "files"):
                require(last.get(field) == ledger.get(field), "Final local runtime ledger observation changed")
            files = ledger.get("files")
            require(isinstance(files, dict), "Original local runtime records are unavailable")
            binding = ledger.get("binding")
            expected = {filename: digest(value) for filename, value in files.items()
                        if Path(filename).suffix in (".json", ".intent")}
            if binding is not None:
                require(binding.get("owner") == str(owner) and binding.get("ledger") == str(path)
                        and binding.get("host") == host and binding.get("ledger_identity") == ledger["identity"]
                        and set(binding.get("owner_identity", {})) == {"device", "inode"}, "Original local runtime binding differs")
                require(binding.get("schema") in (1, 2, 3) and (binding["schema"] == 1 or binding.get("generations") == expected),
                        "Original local runtime generation binding is incomplete")
                if binding["schema"] == 3:
                    ownership = {filename: {key: files[filename].get(key) for key in ("task", "kind", "checkout")}
                                 for filename in expected}
                    require(binding.get("ownership") == ownership, "Original local runtime generation ownership differs")
            rows, last_rows = ledger.get("resources"), last.get("resources")
            require(isinstance(rows, list) and isinstance(last_rows, list)
                    and all(row.get("state") == "absent" and bool(row.get("reason")) for row in last_rows)
                    and generations(rows) == generations(last_rows), "Final local runtime generation settlement is incomplete")
            observed = set()
            for row in rows:
                require(row.get("state") in ("stopped", "absent") and bool(row.get("reason")), "Local runtime disposition remains unresolved")
                record = row.get("resource") or row.get("intent")
                require(isinstance(record, dict) and record.get("owner") == str(owner) and record.get("scope") == str(owner)
                        and record.get("host") == host, "Local runtime generation owner differs")
                identifier = record.get("id")
                require(isinstance(identifier, str) and len(identifier) == 32 and all(char in "0123456789abcdef" for char in identifier)
                        and identifier not in seen, "Unrecognized or duplicate local runtime resource generation")
                seen.add(identifier)
                if binding is not None:
                    require(record.get("owner_identity") == binding["owner_identity"], "Local runtime generation owner identity differs")
                if record.get("local_binding"):
                    require(binding is not None and binding["schema"] in (2, 3)
                            and (record["local_binding"] != "generation-index-v3" or binding["schema"] == 3), "Original indexed local generation binding is missing")
                if row.get("resource") is None:
                    intent = identifier + ".intent"
                    require(files.get(intent) == record and files.get(identifier + ".abandoned") ==
                            {"intent_sha256": digest(record), "state": "not_registered_after_verified_launch_exit"},
                            "Original local launch reservation has no verified exit")
                    observed.add(intent)
                else:
                    filename = identifier + ".json"
                    require(files.get(filename) == record and files.get(identifier + ".outcome") ==
                            {"record_sha256": digest(record), "state": "verified_absent"}, "Local runtime generation has no verified absence receipt")
                    observed.add(filename)
                    if record.get("intent_sha256"):
                        intent = identifier + ".intent"
                        require(intent in files and digest(files[intent]) == record["intent_sha256"], "Original local runtime launch reservation changed")
                        observed.add(intent)
            require(observed == set(expected), "Local runtime disposition omitted or invented an original generation")
    return len(seen) - count


def verify_external_runtime_binding(directory, plan, scope, name):
    """Independently verify the retained external generation index and both observations."""
    ledger = directory / "runtime-resources" / name
    marker = ledger.with_name(ledger.name + ".binding.json")
    binding = read_json(marker)
    expected_ledger = plan["ledgers"][name]
    require(scope.get("scope") == str(Path(plan["scratch"]) / name)
            and scope.get("binding") == binding and scope.get("final_binding") == binding,
            "External runtime index settlement is missing or changed")
    generations = {path.name: hashlib.sha256(json.dumps(read_json(path), sort_keys=True).encode()).hexdigest()
                   for pattern in ("*.json", "*.intent") for path in ledger.glob(pattern)}
    require(binding == {"schema": 1, "ledger": expected_ledger["path"],
                        "ledger_identity": {key: expected_ledger["identity"][key] for key in ("device", "inode")},
                        "scope": scope["scope"], "host": plan["host"], "generations": generations},
            "External runtime index omitted or changed an original generation")
    observed = set()
    for row in scope["resources"]:
        if "intent" in row:
            record = row["intent"]
            observed.add(record["id"] + ".intent")
        else:
            record = row["resource"]
            observed.add(record["id"] + ".json")
            if record.get("intent_sha256"):
                observed.add(record["id"] + ".intent")
    require(observed == set(generations), "External runtime index disposition omitted or invented a generation")


def verify_runtime_cleanup(directory, attempt, candidate, roots, *, strict=False, settled=False, local=False, external=False):
    """Verify the original registered-generation disposition for the shard roots."""
    report_path = directory / "runtime-cleanup.json"
    report = read_json(report_path)
    bound(report, "runtime cleanup", attempt=attempt, clean=True, scratch_disposition="removed")
    scratch = Path(report["scratch"])
    plan = read_json(directory / "runtime-plan.json")
    if strict:
        require(plan.get("schema") == 2 and plan.get("attempt") == attempt
                and plan.get("candidate") == candidate and plan.get("scratch") == str(scratch),
                "Runtime plan identity differs from the verified qualification")
        require(set(plan.get("ledgers", {})) == {"c", "1", "2"} and set(plan.get("scopes", {})) == {"c", "1", "2"}
                and set(plan.get("workers", {})) == {"c", "1", "2"}, "Original runtime scope, ledger or worker plan incomplete")
        require(report.get("blockers") == [] and len(report.get("workers", [])) == 3, "Runtime worker disposition incomplete")
        for name, worker in plan["workers"].items():
            require(worker.get("state") == "terminal" and worker.get("exit_code") == 0
                    and any(row == {"scope": name, "state": "terminal", "record": worker} for row in report["workers"]),
                    "Required native worker has no recorded terminal success")
        for name, ledger in plan["ledgers"].items():
            require(Path(ledger["path"]).parts[-2:] == ("runtime-resources", name)
                    and set(ledger["identity"]) == {"device", "inode", "uid"}, "Original runtime ledger identity missing")
    else:
        bound(plan, "runtime plan", attempt=attempt, candidate=candidate, scratch=str(scratch))
    require(scratch.is_absolute() and roots == [scratch / "1", scratch / "2"],
            "Runtime cleanup does not match the verified shard roots")
    scopes = report.get("scopes")
    require(isinstance(scopes, list) and len(scopes) == 3,
            "Runtime cleanup must account for collection and both shards")
    seen = set()
    for name, scope in zip(("c", "1", "2"), scopes):
        expected_scope = scratch / name
        require(scope.get("scope") == str(expected_scope) and isinstance(scope.get("resources"), list),
                "Runtime disposition scope differs from the recorded worker")
        ledger = directory / "runtime-resources" / name
        require(ledger.is_dir() and not ledger.is_symlink(), "Runtime resource ledger is unavailable")
        expected_files = {path.name for path in ledger.glob("*.json")}
        actual_files = set()
        intents = set()
        for row in scope["resources"]:
            require(row.get("state") in ("stopped", "absent") and bool(row.get("reason")),
                    "Unresolved registered runtime resource")
            if "intent" in row:
                intent = row["intent"]
                identifier = intent["id"]
                require(strict and row["state"] == "absent" and intent.get("scope") == str(expected_scope)
                        and isinstance(identifier, str) and len(identifier) == 32
                        and all(char in "0123456789abcdef" for char in identifier) and identifier not in seen,
                        "Invalid terminal unregistered runtime launch")
                require(read_json(ledger / (identifier + ".intent")) == intent, "Original runtime launch intent changed")
                intent_sha = hashlib.sha256(json.dumps(intent, sort_keys=True).encode()).hexdigest()
                require(read_json(ledger / (identifier + ".abandoned")) ==
                        {"intent_sha256": intent_sha, "state": "not_registered_after_verified_launch_exit"},
                        "Unregistered runtime launch lacks verified terminal startup outcome")
                intents.add(identifier + ".intent")
                seen.add(identifier)
                continue
            record = row.get("resource")
            require(isinstance(record, dict) and record.get("scope") == str(expected_scope)
                    and Path(record["owner"]).is_relative_to(expected_scope), "Runtime resource owner differs")
            identifier = record["id"]
            require(isinstance(identifier, str) and len(identifier) == 32
                    and all(char in "0123456789abcdef" for char in identifier) and identifier not in seen,
                    "Unrecognized or duplicate runtime resource generation")
            seen.add(identifier)
            filename = identifier + ".json"
            actual_files.add(filename)
            require(read_json(ledger / filename) == record, "Original runtime record changed")
            if record.get("intent_sha256"):
                intent_path = ledger / (identifier + ".intent")
                intent = read_json(intent_path)
                require(hashlib.sha256(json.dumps(intent, sort_keys=True).encode()).hexdigest() == record["intent_sha256"],
                        "Original runtime launch reservation changed")
                intents.add(intent_path.name)
            outcome = read_json(ledger / (identifier + ".outcome"))
            record_digest = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
            require(outcome == {"record_sha256": record_digest, "state": "verified_absent"},
                    "Runtime generation has no verified absence receipt")
        require(actual_files == expected_files, "Runtime cleanup omitted or invented registered resources")
        if strict:
            require(intents == {path.name for path in ledger.glob("*.intent")},
                    "Runtime cleanup omitted an original detached launch reservation")
        if external:
            verify_external_runtime_binding(directory, plan, scope, name)
        if settled:
            final = scope.get("final_observation")
            require(isinstance(final, list) and all(row.get("state") == "absent" and bool(row.get("reason"))
                                                    for row in final), "Final runtime settlement is unresolved or unavailable")
            def generations(rows):
                return sorted(json.dumps(row.get("resource") or row["intent"], sort_keys=True) for row in rows)
            require(generations(final) == generations(scope["resources"]),
                    "Final runtime settlement omitted or changed an original generation")
    local_count = verify_local_runtime_cleanup(report, scratch, seen, plan["host"]) if local else 0
    result = {"sha256": sha256(report_path), "plan_sha256": sha256(directory / "runtime-plan.json"), "resources": len(seen)}
    if local:
        result["local_resources"] = local_count
    return result


def verify(directory):
    """Recompute the governing result directly from retained native evidence."""
    directory = Path(directory)
    manifest_path = directory / "manifest.json"
    manifest = read_json(manifest_path)
    bound(manifest, "qualification manifest")
    attempt = manifest.get("attempt")
    inputs = manifest.get("inputs")
    require(isinstance(attempt, str) and bool(attempt), "Missing qualification attempt identity")
    require(isinstance(inputs, dict) and all(inputs.get(key) for key in ("candidate", "runtime", "policy")),
            "Missing candidate, runtime or policy binding")
    inventory = manifest.get("inventory")
    expected = identities(inventory, "independent inventory")
    assignments = manifest.get("assignments")
    require(isinstance(assignments, list) and len(assignments) == 2, "Require exactly two shard assignments")
    first, second = (identities(nodes, f"shard-{i} assignment") for i, nodes in enumerate(assignments, 1))
    require(first and second and not first & second and first | second == expected,
            "Shard assignments are not a disjoint cover of the independent inventory")
    require({path.name for path in directory.glob("shard-*.json")} ==
            {f"shard-{i}{suffix}.json" for i in (1, 2) for suffix in ("", "-phases")},
            "Missing or unexpected shard receipt or phase report")

    spec_digest = sha256(directory / "spec.json")
    collection = checked_json(directory / "collection.json", manifest.get("collection_sha256"))
    bound(collection, "native collection", attempt=attempt, inputs=inputs, spec_sha256=spec_digest,
          inventory=inventory, exit_code=0, pytest_exit_code=0, spec_changed=False, interrupted=False,
          log_sha256=sha256(directory / "collection.log"))
    plugins = collection.get("plugins")
    require(identities(plugins, "pytest plugin identities"), "Native collection has no plugin inventory")

    manifest_digest = sha256(manifest_path)
    totals = {outcome: [] for outcome in OUTCOMES}
    subtest_totals = Counter({outcome: 0 for outcome in OUTCOMES})
    shards = []
    for index, assignment in enumerate(assignments, 1):
        coverage, subtests, shard = verify_shard(
            directory, index, assignment, plugins, inputs, spec_digest, attempt, manifest_digest
        )
        for outcome, nodes in coverage.items():
            totals[outcome].extend(nodes)
        subtest_totals.update(subtests)
        shards.append(shard)
    first_root, second_root = (Path(row["execution_root"]) for row in shards)
    require(first_root != second_root and first_root not in second_root.parents and second_root not in first_root.parents,
            "Shard execution roots overlap")
    require(max(row["native_started_monotonic"] for row in shards) <
            min(row["native_finished_monotonic"] for row in shards), "Native shard execution intervals do not overlap")
    for nodes in totals.values():
        nodes.sort()
    require({node for nodes in totals.values() for node in nodes} == expected,
            "Verified native outcomes do not match independent inventory")
    result = {"coverage": totals, "subtests": dict(subtest_totals), "shards": shards, "identities": len(expected)}
    runtime_policy = inputs["policy"].get("runtime_cleanup")
    if runtime_policy in ("registered-v1", "registered-v2", "registered-v3", "registered-v4", "registered-v5"):
        result["runtime_cleanup"] = verify_runtime_cleanup(directory, attempt, inputs["candidate"], [first_root, second_root],
                                                           strict=runtime_policy != "registered-v1",
                                                           settled=runtime_policy in ("registered-v3", "registered-v4", "registered-v5"),
                                                           local=runtime_policy in ("registered-v4", "registered-v5"),
                                                           external=runtime_policy == "registered-v5")
    return result
