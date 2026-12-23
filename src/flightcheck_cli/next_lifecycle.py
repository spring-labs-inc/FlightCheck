"""Candidate-bound landing and exact, separately granted cleanup reconciliation.

Provider and resource operations must be supplied by a trusted native host.
The local source prototype has no provider writer or global discovery path.
"""
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath

from . import next_review as decisions
from .next_card import CardStore, flight_id, status_projection
from .next_controller import Blocked, atomic_write, event, locked, require

PROTOCOL = "flightcheck-next-lifecycle-v1"


def record_path(store, identity):
    card = store.load(identity)
    return store.registry / (hashlib.sha256(os.fsencode(card["checkout_root"])).hexdigest() + ".json")


def read_state(path, identity):
    state = json.loads(path.read_text(encoding="utf-8"))
    require(state.get("flight_id") == flight_id(identity), "Lifecycle record belongs to another flight")
    return state


def owner(state):
    authority = state["contract"].get("authority")
    require(authority, "Lifecycle requires the captured signed owner authority")
    return authority["owner"]


def signed(state, body, key):
    body = {"protocol": PROTOCOL, "flight_id": state["flight_id"], "checkout": state["checkout"],
            "contract_digest": decisions.digest(state["contract"]), "owner": owner(state)["id"], **body}
    signature = decisions.sign(body, key)
    decisions.verify(body, signature, owner(state)["public_key"])
    return {"body": body, "signature": signature}


def verify_grant(state, grant, kind):
    body = grant["body"]
    require(body["protocol"] == PROTOCOL and body["kind"] == kind and body["flight_id"] == state["flight_id"]
            and body["checkout"] == state["checkout"] and body["contract_digest"] == decisions.digest(state["contract"])
            and body["owner"] == owner(state)["id"], "Lifecycle grant association differs")
    decisions.verify(body, grant["signature"], owner(state)["public_key"])
    return body


def prove_owner(state, body, key):
    decisions.verify(body, decisions.sign(body, key), owner(state)["public_key"])


def confirmed_delivery(state, lifecycle):
    body = verify_grant(state, lifecycle["confirmation"], "delivery-observed")
    require(body["landing"] == decisions.digest(lifecycle["landing"]), "Delivery observation differs from preparation")
    return body["receipt"]


def retained_state(store, record):
    """Verify that the existing immutable card snapshot is the landing basis."""
    path = store.registry / (hashlib.sha256(os.fsencode(record["checkout_root"])).hexdigest() + ".json")
    state = read_state(path, record["flight_id"])
    lifecycle = state.get("lifecycle")
    require(lifecycle, "No retained landing basis")
    body = verify_grant(state, lifecycle["landing"], "land")
    require(body["publication"] == decisions.digest(record["snapshot"]) and
            body["candidate"] == record["snapshot"]["data"]["candidate"], "Retained history differs from landing basis")
    if lifecycle["confirmation"] is not None:
        confirmed_delivery(state, lifecycle)
    return state, path


def prepare_landing(controller, identity, target, key):
    """Record the exact authorized candidate and retained publication before any delivery."""
    require(isinstance(target, str) and target.strip() and len(target) <= 512, "Select the exact authorized delivery target")
    store = CardStore(controller.directory)
    with locked(store.path(identity).with_suffix(".lock")), locked(controller.lock):
        state = controller.load()
        observed = controller.verify(state, identity)
        previous = state.get("lifecycle")
        if previous:
            body = verify_grant(state, previous["landing"], "land")
            require(body["target"] == target, "Existing landing targets different work")
            # Even replay requires the captured owner key.
            prove_owner(state, body, key)
            return copy.deepcopy(previous)
        require(state["stage"] == "PR_MERGE" and state["result"] is not None and
                state["candidate"] is not None and observed["clean"] and not controller.candidate_problem(state, observed),
                "Landing requires the exact current qualified candidate and applicable decisions")
        summary = controller.summary(state, observed)
        require(summary["qualification"] == "CHECKS_PASSED" and not summary.get("open_findings"),
                "Landing requires all current checks and no unresolved findings")
        snapshot = store.load(identity)["snapshot"]
        require(snapshot["data"] == status_projection(controller, state, observed, store.context(state)),
                "Publish the current verified final card before preparing landing")
        grant = signed(state, {"kind": "land", "target": target, "candidate": state["candidate"],
                               "result": state["result"], "revision": state["revision"],
                               "publication": decisions.digest(snapshot)}, key)
        state["lifecycle"] = {"landing": grant, "confirmation": None, "cleanup": None, "resources": {}}
        event(state, "landing_prepared", grant=decisions.digest(grant))
        atomic_write(controller.path, state)
        return copy.deepcopy(state["lifecycle"])


def verify_delivery_basis(controller, identity):
    """Fresh local verification immediately before a trusted host admits delivery.

    Provider target policy and actual provider head must also be verified by
    that host. This function neither delivers nor writes to the provider.
    """
    store = CardStore(controller.directory)
    with locked(store.path(identity).with_suffix(".lock")), locked(controller.lock):
        state = controller.load()
        observed = controller.verify(state, identity)
        lifecycle = state.get("lifecycle")
        require(lifecycle and lifecycle["confirmation"] is None, "No pending landing authorization")
        body = verify_grant(state, lifecycle["landing"], "land")
        require(state["revision"] == body["revision"] + 1 and state["candidate"] == body["candidate"] and
                state["result"] == body["result"] and not controller.candidate_problem(state, observed) and
                decisions.digest(store.load(identity)["snapshot"]) == body["publication"],
                "Landing basis changed; re-establish current qualification and owner authority")
        return copy.deepcopy(body)


def reconcile_landing(store, identity, observe, key):
    """Reconcile an independently observed delivery. No provider write is issued."""
    path = record_path(store, identity)
    with locked(store.path(identity).with_suffix(".lock")), locked(path.with_suffix(".lock")):
        state = read_state(path, identity)
        lifecycle = state.get("lifecycle")
        require(lifecycle, "No authorized landing preparation")
        body = verify_grant(state, lifecycle["landing"], "land")
        require(decisions.digest(store.load(identity)["snapshot"]) == body["publication"], "Retained final publication changed")
        if lifecycle["confirmation"] is not None:
            confirmed_delivery(state, lifecycle)
            return copy.deepcopy(lifecycle)
        prove_owner(state, body, key)
        require(state["candidate"] == body["candidate"] and state["result"] == body["result"] and
                state["revision"] == body["revision"] + 1, "Landing preparation is stale")
        # The host must directly observe the actual provider target and merged
        # head, including repository policy; an engineering JSON claim is not
        # a trusted observer. None means unavailable or not yet delivered.
        receipt = observe(copy.deepcopy(body))
        if receipt is None:
            return copy.deepcopy(lifecycle)
        require(isinstance(receipt, dict) and set(receipt) == {"flight_id", "target", "candidate", "reference", "delivered"}
                and receipt["flight_id"] == identity and receipt["target"] == body["target"]
                and receipt["candidate"] == body["candidate"] and receipt["delivered"] is True
                and decisions.text(receipt["reference"], 512), "Delivery observation does not match the authorized candidate")
        lifecycle["confirmation"] = signed(state, {"kind": "delivery-observed",
                                                      "landing": decisions.digest(lifecycle["landing"]),
                                                      "receipt": receipt}, key)
        event(state, "landing_confirmed", reference=receipt["reference"])
        atomic_write(path, state)
        return copy.deepcopy(lifecycle)


def cancel_preparation(store, identity, observe, key):
    """Resume engineering only after an owner grant and confirmed non-delivery."""
    path = record_path(store, identity)
    with locked(store.path(identity).with_suffix(".lock")), locked(path.with_suffix(".lock")):
        state = read_state(path, identity)
        lifecycle = state.get("lifecycle")
        require(lifecycle and lifecycle["confirmation"] is None, "No unresolved landing preparation")
        body = verify_grant(state, lifecycle["landing"], "land")
        prove_owner(state, body, key)
        receipt = observe(copy.deepcopy(body))
        require(isinstance(receipt, dict) and receipt.get("flight_id") == identity and
                receipt.get("target") == body["target"] and receipt.get("candidate") == body["candidate"] and
                receipt.get("delivered") is False and decisions.text(receipt.get("reference"), 512),
                "Resume requires independently confirmed non-delivery")
        grant = signed(state, {"kind": "cancel-landing", "landing": decisions.digest(lifecycle["landing"]),
                               "observation": receipt}, key)
        lifecycle["cancellation"] = grant
        state.setdefault("prior_landings", []).append(lifecycle)
        del state["lifecycle"]
        event(state, "landing_cancelled", grant=decisions.digest(grant))
        atomic_write(path, state)


def inventory_from(identity, inventory):
    require(isinstance(inventory, list) and inventory, "Cleanup requires an explicit nonempty inventory")
    result = {}
    for item in inventory:
        require(isinstance(item, dict) and set(item) == {"flight_id", "kind", "machine", "generation", "locator", "disposable"}
                and item["flight_id"] == identity and item["disposable"] is True
                and item["kind"] in ("checkout", "ref", "listener", "forward", "scratch")
                and all(decisions.text(item[key], 1024) for key in ("machine", "generation", "locator")),
                "Cleanup inventory requires exact flight-owned disposable resources")
        resource = decisions.digest(item)
        require(resource not in result, "Duplicate cleanup resource")
        require(not any((old["machine"], old["kind"], old["locator"]) == (item["machine"], item["kind"], item["locator"])
                        for old in result.values()), "Conflicting cleanup resource generations")
        result[resource] = copy.deepcopy(item)
    return result


def preserve_registry(store, state, inventory):
    registry = PurePosixPath(store.registry)
    for item in inventory.values():
        if item["kind"] in ("checkout", "scratch"):
            path = PurePosixPath(item["locator"])
            require(path.is_absolute() and ".." not in path.parts, "Cleanup file resource requires an exact absolute path")
            # The local Registry is canonical; reject aliases to it as well.
            for candidate in (path, PurePosixPath(Path(path).resolve())):
                require(candidate != registry and registry not in candidate.parents and candidate not in registry.parents,
                        "Cleanup cannot include the retained Registry or its enclosing directory")
        if item["kind"] == "checkout":
            require(item["locator"] == state["checkout"]["root"], "Cleanup checkout differs from captured ownership")


def authorize_cleanup(store, identity, inventory, key):
    path = record_path(store, identity)
    resources = inventory_from(identity, inventory)
    with locked(path.with_suffix(".lock")):
        state = read_state(path, identity)
        lifecycle = state.get("lifecycle")
        require(lifecycle and lifecycle["confirmation"], "Cleanup requires confirmed landing")
        verify_grant(state, lifecycle["landing"], "land")
        confirmed_delivery(state, lifecycle)
        preserve_registry(store, state, resources)
        if lifecycle["cleanup"]:
            body = verify_grant(state, lifecycle["cleanup"], "cleanup")
            require(body["inventory"] == resources, "Cleanup inventory differs from the existing grant")
            prove_owner(state, body, key)
            return copy.deepcopy(lifecycle)
        grant = signed(state, {"kind": "cleanup", "landing": decisions.digest(lifecycle["landing"]),
                               "confirmation": decisions.digest(lifecycle["confirmation"]), "inventory": resources}, key)
        lifecycle["cleanup"] = grant
        lifecycle["resources"] = {resource: {"state": "unresolved", "observation": "not-observed"} for resource in resources}
        event(state, "cleanup_authorized", grant=decisions.digest(grant))
        atomic_write(path, state)
        return copy.deepcopy(lifecycle)


def cleanup(store, identity, runtime, key):
    """The trusted runtime reconciles only exact admitted generations.

    inspect(item) returns owned, absent, foreign, or unknown. release(item)
    must independently recheck ownership at the actual operation boundary.
    No broad discovery, PID guessing or deletion based on pathname is used.
    """
    path = record_path(store, identity)
    with locked(path.with_suffix(".lock")):
        state = read_state(path, identity)
        lifecycle = state.get("lifecycle")
        require(lifecycle and lifecycle["confirmation"] and lifecycle["cleanup"], "Separate cleanup grant required")
        body = verify_grant(state, lifecycle["cleanup"], "cleanup")
        confirmed_delivery(state, lifecycle)
        prove_owner(state, body, key)
        require(body["landing"] == decisions.digest(lifecycle["landing"]) and
                body["confirmation"] == decisions.digest(lifecycle["confirmation"]), "Cleanup grant no longer matches landing")
        inventory = body["inventory"]
        require(inventory_from(identity, list(inventory.values())) == inventory, "Invalid cleanup inventory")
        preserve_registry(store, state, inventory)
        for resource, item in inventory.items():
            if lifecycle["resources"][resource]["state"] == "released":
                continue  # A later resource at the same location is outside this grant.
            observed = runtime.inspect(copy.deepcopy(item))
            if observed == "owned":
                # Preserve the exact attempted generation before calling the host.
                lifecycle["resources"][resource] = {"state": "unresolved", "observation": "release-requested"}
                proof = signed(state, {"kind": "cleanup-release-requested", "cleanup": decisions.digest(lifecycle["cleanup"]),
                                       "resource": resource}, key)
                event(state, "cleanup_release_requested", resource=resource, proof=proof)
                atomic_write(path, state)
                runtime.release(copy.deepcopy(item))
                observed = runtime.inspect(copy.deepcopy(item))
            require(observed in ("owned", "absent", "foreign", "unknown"), "Invalid runtime observation")
            disposition = {"state": "released" if observed == "absent" else "unresolved", "observation": observed}
            if disposition != lifecycle["resources"][resource]:
                lifecycle["resources"][resource] = disposition
                proof = signed(state, {"kind": "cleanup-observed", "cleanup": decisions.digest(lifecycle["cleanup"]),
                                       "resource": resource, "disposition": disposition}, key)
                event(state, "cleanup_observed", resource=resource, disposition=disposition, proof=proof)
                atomic_write(path, state)
        return copy.deepcopy(lifecycle)


def status(store, identity):
    state = read_state(record_path(store, identity), identity)
    lifecycle = state.get("lifecycle")
    if lifecycle is None:
        return {"flight_id": identity, "landing": "not-prepared", "cleanup": "not-authorized"}
    return {"flight_id": identity, "landing": "confirmed" if lifecycle["confirmation"] else "prepared",
            "cleanup": ("not-authorized" if lifecycle["cleanup"] is None else
                        "complete" if all(value["state"] == "released" for value in lifecycle["resources"].values()) else "unresolved"),
            "resources": copy.deepcopy(lifecycle["resources"]),
            "inventory": copy.deepcopy(lifecycle["cleanup"]["body"]["inventory"]) if lifecycle["cleanup"] else {}}


def main(argv=None):
    import argparse
    from .next_controller import Controller
    parser = argparse.ArgumentParser(description="Next local lifecycle and retained-status administration")
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--flight", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Read landing and cleanup disposition")
    prepare = commands.add_parser("prepare", help="Record exact signed landing authorization; does not deliver")
    prepare.add_argument("--checkout", type=Path, required=True)
    prepare.add_argument("--target", required=True)
    prepare.add_argument("--key", type=Path, required=True)
    grant = commands.add_parser("authorize-cleanup", help="Record a separate signed exact inventory; does not remove resources")
    grant.add_argument("--inventory", type=Path, required=True)
    grant.add_argument("--key", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        store = CardStore(args.state_dir)
        identity = flight_id(args.flight)
        if args.command == "prepare":
            prepare_landing(Controller(args.checkout, store.registry), identity, args.target, args.key)
        elif args.command == "authorize-cleanup":
            authorize_cleanup(store, identity, json.loads(args.inventory.read_text(encoding="utf-8")), args.key)
        print(json.dumps(status(store, identity), sort_keys=True))
        return 0
    except (Blocked, OSError, ValueError, TypeError, KeyError) as error:
        print(json.dumps({"ok": False, "reason": str(error)[:180]}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
