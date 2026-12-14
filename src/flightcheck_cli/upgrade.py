"""Explicit migration of a configured project's pinned installation."""

import argparse
import difflib
import hmac
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit

from . import cli, migration_guard, transaction as tx
from .source import encoded, installer, load_installer, sha

RECEIPT = "committed-upgrade.json"


def registry_binding(module, root, source, declared):
    common = Path(module.git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve(strict=True)
    paths = {cli.configuration_registry(module, root)}
    selected = os.environ.get("FLIGHTCHECK_REGISTRY")
    if selected:
        declared = [*declared, selected]
    for value in declared:
        paths.add(cli.configuration_registry(module, root, value))
    associations = load_installer(source / "workflow/scripts/flight_associations.py")
    registries = tuple(associations.Registry(path) for path in sorted(paths))
    return common, registries, associations.reservation_conflicts


def stored_pin(module, root):
    raw, _ = tx.file_state(module, root, cli.PIN)
    if raw is None:
        raise ValueError("No distribution pin; configure a supported packaged installation first")
    pin = json.loads(raw)
    if (pin.get("schema") != 1 or pin.get("distribution") != "flightcheck"
            or not isinstance(pin.get("version"), str) or not pin["version"]
            or not re.fullmatch(r"[a-f0-9]{64}", pin.get("bundle", ""))
            or not re.fullmatch(r"[a-f0-9]{40}", pin.get("source_revision", ""))
            or type(pin.get("development")) is not bool or not isinstance(pin.get("runtime"), dict)):
        raise ValueError("Invalid installed FlightCheck distribution pin")
    return pin, raw


def candidate_pin(manifest, bundle, installed):
    return {"schema": 1, "distribution": manifest["distribution"], "version": manifest["version"],
            "bundle": bundle, "source_revision": manifest["source_revision"],
            "development": manifest["development"], "runtime": installed["runtime"]}


def installation_conflicts(module, root, previous):
    conflicts = []
    for name, record in sorted(previous["files"].items()):
        try:
            raw, _ = tx.file_state(module, root, name)
            actual = module.block_from(raw) if raw is not None and record["kind"] == "block" else raw
            if actual is None or sha(actual) != record["sha256"]:
                conflicts.append(name + ": missing or modified managed content")
        except (OSError, ValueError) as error:
            conflicts.append(name + ": " + str(error))
    return conflicts


def operation(name, before, after, *, after_mode=None):
    action = "unchanged"
    if before != after:
        action = "remove" if after is None else "create" if before is None else "update"
    result = {"path": name, "before": before, "after": after, "action": action}
    if after_mode is not None:
        result["after_mode"] = after_mode
    return result


def resource_conflicts(root, config, operations):
    conflicts = []
    changes = {root / row["path"] for row in operations if row["action"] != "unchanged"}
    for name, value in sorted(config.get("resources", {}).items()):
        if not isinstance(value, str):
            continue
        if "://" in value:
            uri = urlsplit(value)
            if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
                continue
            value = unquote(uri.path)
        pointer = (root / Path(value).expanduser()).resolve()
        if any(path == pointer or pointer in path.parents for path in changes):
            conflicts.append("resources." + name + ": configured resource includes a migration path")
    return conflicts


def describe(module, root, operations):
    rows = tx.operation_state(module, root, operations)
    for op, row in zip(operations, rows):
        try:
            before = (op["before"] or b"").decode("utf-8")
            after = (op["after"] or b"").decode("utf-8")
        except UnicodeDecodeError:
            row["diff"] = None
            continue
        row["diff"] = None if "\0" in before or "\0" in after else "".join(difflib.unified_diff(
            before.splitlines(keepends=True), after.splitlines(keepends=True),
            fromfile="/dev/null" if op["before"] is None else "a/" + row["path"],
            tofile="/dev/null" if op["after"] is None else "b/" + row["path"]))
    return rows


def planned_installation(module, source, root, previous, raw_pin, target_pin, config, raw_config, conflicts):
    manifest = module.load_manifest()
    agent = previous["agent"]
    desired, sources = module.desired_files(source, manifest, agent, config, root)
    desired[module.CONFIG] = ("file", raw_config)
    new_state = module.installation_state(module.source_identity(source, manifest), agent, desired, sources)
    operations = []
    # Resolve destinations independently so a conflict can coexist with a
    # preview of paths that are safe to plan.
    for name, item in sorted(desired.items()):
        try:
            before, mode = tx.file_state(module, root, name)
            if before is not None and name not in previous["files"]:
                conflicts.append(name + ": unmanaged destination already exists")
            elif name in (module.CONFIG, ".flightcheck/docs/status.md") and mode != 0o600:
                conflicts.append(name + ": private managed file needs mode 0600")
            else:
                operations.extend(module.prepare(root, {name: item}, previous))
        except (OSError, ValueError) as error:
            conflicts.append(name + ": " + str(error))
    for name in sorted(previous["files"].keys() - desired.keys()):
        try:
            recorded = previous["files"][name]
            before, _ = tx.file_state(module, root, name)
            if recorded["kind"] != "file" or before is None or sha(before) != recorded["sha256"]:
                conflicts.append(name + ": cannot retire a missing, modified or owner-managed path")
            else:
                operations.append(operation(name, before, None))
        except (OSError, ValueError) as error:
            conflicts.append(name + ": " + str(error))
    old_state, _ = tx.file_state(module, root, module.STATE)
    operations.extend((operation(module.STATE, old_state, encoded(new_state)),
                       operation(cli.PIN, raw_pin, encoded(target_pin))))
    return operations


def rollback_operations(module, root, state, receipt, conflicts):
    operations = []
    for row in receipt["files"]:
        name = row["path"]
        before, mode = tx.file_state(module, root, name)
        if (sha(before) if before is not None else None, mode) != (row["after"], row["after_mode"]):
            conflicts.append(name + ": bytes or mode differ from the verified upgrade")
            continue
        after = tx.recovery_backup(state, row) if row["before"] is not None else None
        op = operation(name, before, after, after_mode=row["before_mode"])
        if op["action"] == "unchanged" and mode != row["before_mode"]:
            op["action"] = "update"
        if row["before"] is None:
            ancestors = {str(parent) for parent in Path(name).parents}
            op["prune"] = [created for created in receipt["created_directories"] if created in ancestors]
        operations.append(op)
    operations.sort(key=lambda row: (row["path"] in (module.STATE, cli.PIN), row["path"] == cli.PIN))
    return operations


def committed_receipt(state):
    pointer = tx.no_links(state / RECEIPT)
    if not pointer.is_file():
        raise ValueError("No verified upgrade receipt available for this project")
    link = json.loads(pointer.read_bytes())
    if (not isinstance(link, dict) or set(link) != {"schema", "sha256"} or link["schema"] != 1
            or not isinstance(link["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", link["sha256"])):
        raise ValueError("Invalid committed upgrade receipt reference")
    retained = tx.no_links(state / ("committed-upgrade-" + link["sha256"] + ".json"))
    raw = retained.read_bytes()
    if sha(raw) != link["sha256"]:
        raise ValueError("Retained upgrade receipt hash mismatch")
    return json.loads(raw), link["sha256"]


def plan(engine, root, direction, state, binding):
    module, source, manifest, bundle = engine
    common, registries, reservations = binding
    if tx.pending(root) or tx.pending_migration(state):
        raise ValueError("An interrupted migration needs flightcheck upgrade recover")
    previous = module.read_state(root)
    if previous is None:
        raise ValueError("No complete installation; configure the project before upgrading")
    pin, raw_pin = stored_pin(module, root)
    if previous["source"]["revision"] != pin["source_revision"]:
        raise ValueError("Installed distribution and source pins differ")
    conflicts = installation_conflicts(module, root, previous)
    if not conflicts:
        cli.configuration_integrity(module, root)
    raw_config, _ = tx.file_state(module, root, module.CONFIG)
    config = json.loads(raw_config) if raw_config is not None else None
    conflicts.extend(migration_guard.conflicts(root, common, registries, reservations=reservations))
    receipt_digest = None
    if direction == "upgrade":
        target_pin = candidate_pin(manifest, bundle, pin)
        if config is None:
            operations = []
        else:
            module.project_model().normalize(root, config, trusted_metadata=True, probe_runtime=False)
            operations = planned_installation(module, source, root, previous, raw_pin, target_pin,
                                               config, raw_config, conflicts)
        if pin == target_pin:
            conflicts.append("The project is already on this exact target pin")
    else:
        receipt, receipt_digest = committed_receipt(state)
        record = receipt["migration"]
        if (receipt["status"], receipt["target"], record["direction"], record["target"], record["repository"]) != (
                "committed", str(root), "upgrade", pin, str(common)):
            raise ValueError("The current installation does not match the retained upgrade receipt")
        target_pin = record["installed"]
        operations = rollback_operations(module, root, state, receipt, conflicts)
    changes = [row for row in operations if row["action"] != "unchanged"]
    if config is not None:
        conflicts.extend(resource_conflicts(root, config, changes))
    document = {"schema": 1, "kind": "project-migration-v1", "direction": direction,
                "target": str(root), "repository": str(common), "registries": [str(registry.directory) for registry in registries],
                "installed": pin, "expected_pin_sha256": sha(raw_pin), "target_pin": target_pin,
                "tool_bundle": bundle, "rollback_receipt_sha256": receipt_digest,
                "operations": describe(module, root, changes), "conflicts": sorted(set(conflicts))}
    return document, changes


def verify(module, root, pin, expected=(), *, restored=False):
    _, observed = cli.configuration_integrity(module, root)
    if observed != pin:
        raise ValueError("Verified installation does not match the authorized distribution pin")
    for row in expected:
        data, mode = tx.file_state(module, root, row["path"])
        wanted_mode = row.get("before_mode", row.get("mode")) if restored else row["after_mode"]
        wanted = (row["before"] if restored else row["after"], wanted_mode)
        if (sha(data) if data is not None else None, mode) != wanted:
            raise ValueError("Installed bytes or mode differ from the reviewed transaction: " + row["path"])


def matching_record(record, guard):
    return record and record.get("migration", {}).get("fence") == guard.token


def finish(module, root, state, guard, record):
    if not matching_record(record, guard):
        # No project write may occur before preparing the matching journal.
        verify(module, root, stored_pin(module, root)[0])
    elif record["status"] == "committed":
        migration = record["migration"]
        verify(module, root, migration["target"], record["files"])
        if migration["direction"] == "upgrade":
            raw = encoded(record)
            retained = tx.no_links(state / ("committed-upgrade-" + sha(raw) + ".json"))
            if not retained.exists():
                tx.atomic(retained, raw)
            elif retained.read_bytes() != raw:
                raise ValueError("Retained upgrade receipt has changed")
            tx.atomic(state / RECEIPT, encoded({"schema": 1, "sha256": sha(raw)}))
    elif record["status"] == "rolled_back":
        verify(module, root, record["migration"]["installed"], record["files"], restored=True)
    else:
        raise ValueError("Project journal is still pending; retain the activation fence")
    guard.complete()


def execute(engine, root, direction, args, state, binding):
    module = engine[0]
    common, registries, reservations = binding
    reviewed = cli.read_plan(args.apply)
    expected_digest = sha(encoded(reviewed))
    if not hmac.compare_digest(args.confirm, expected_digest):
        raise ValueError("Owner confirmation must equal the reviewed plan SHA-256")
    actual, operations = plan(engine, root, direction, state, binding)
    if actual["conflicts"]:
        raise ValueError("Resolve migration conflicts before applying: " + "; ".join(actual["conflicts"]))
    if actual != reviewed:
        raise ValueError("Reviewed plan is stale; preview again before confirming")
    with migration_guard.migration(root, common, registries, state, reservations=reservations) as guard:
        migration = {"direction": direction, "repository": str(common), "registries": [str(registry.directory) for registry in registries],
                     "installed": actual["installed"], "target": actual["target_pin"],
                     "confirmation": expected_digest, "fence": guard.token}
        try:
            if tx.operation_state(module, root, operations) != [
                    {key: value for key, value in row.items() if key != "diff"} for row in actual["operations"]]:
                raise ValueError("The project changed at the migration boundary; preview again")
            verify(module, root, actual["installed"])
            tx.apply(module, root, operations,
                     lambda: verify(module, root, actual["target_pin"], actual["operations"]),
                     state=state, migration=migration)
        except (OSError, ValueError):
            if not tx.pending(root):
                finish(module, root, state, guard, tx.journal(state))
            raise
        finish(module, root, state, guard, tx.journal(state))
    return {"status": "upgraded" if direction == "upgrade" else "rolled_back",
            "project": str(root), "distribution": actual["target_pin"], "plan_sha256": expected_digest}


def recover(engine, root, state, binding):
    module = engine[0]
    common, registries, reservations = binding
    record = tx.journal(state)
    if not tx.pending_migration(state):
        if tx.pending(root):
            raise ValueError("This interrupted transaction needs flightcheck recover")
        return {"status": "nothing_to_recover", "project": str(root)}
    with migration_guard.migration(root, common, registries, state, recovering=True, reservations=reservations) as guard:
        if record and record["status"] in ("prepared", "rollback_required"):
            if not matching_record(record, guard):
                raise ValueError("Unrelated pending transaction requires owner reconciliation")
            tx.restore(module, root, state, record)
        finish(module, root, state, guard, tx.journal(state))
    return {"status": "recovered", "project": str(root), "distribution": stored_pin(module, root)[0]}


def show(value, json_output):
    if json_output:
        cli.output(value, True)
        return
    print(value["status"])
    if "plan" not in value:
        if value.get("distribution"):
            print(json.dumps(value["distribution"], indent=2))
        return
    print("Installed pin " + json.dumps(value["installed"], sort_keys=True))
    print("Target pin " + json.dumps(value["target_pin"], sort_keys=True))
    for path in value["registries"]:
        print("Activation Registry " + path)
    for row in value["operations"]:
        print(f'{row["action"]} {row["path"]} {row["before"]} → {row["after"]} '
              f'(modes {row["mode"]} → {row["after_mode"]})')
        if row["diff"]:
            print(row["diff"], end="" if row["diff"].endswith("\n") else "\n")
    for conflict in value["conflicts"]:
        print("Conflict: " + conflict)
    print("Saved plan " + value["plan"])
    print("Plan SHA-256 " + value["plan_sha256"])


def publish_preview(root, state, binding, document, destination):
    data = encoded(document)
    if destination:
        common, registries, _ = binding
        path = tx.no_links(Path(destination).expanduser().absolute())
        reserved = (root, common, state.parent, *(registry.directory for registry in registries))
        if any(base == ancestor or (base.exists() and ancestor.exists() and base.samefile(ancestor))
               for base in reserved for ancestor in (path, *path.parents)):
            raise ValueError("Choose a new private preview path outside the project, Registry and installer state")
        tx.private_dir(path.parent)
    else:
        state = tx.directory(root)
        path = state / ("migration-" + document["plan_sha256"] + ".json")
    try:
        tx.atomic(path, data, replace=False)
    except FileExistsError:
        if destination or tx.private_file_bytes(path) != data:
            raise ValueError("Preview path already exists; choose a new private plan file")
    return path


def main(argv):
    parser = argparse.ArgumentParser(description="Explicitly migrate a configured project's pinned installation")
    parser.add_argument("action", choices=("preview", "apply", "recover", "rollback-preview", "rollback"))
    parser.add_argument("project", nargs="?", default=".")
    parser.add_argument("--registry", action="append", default=[], help="Additional Registry used for this clone (repeat for each)")
    parser.add_argument("--plan", help="Save the preview to a private file outside the project")
    parser.add_argument("--apply", metavar="PLAN", help="Reviewed plan file")
    parser.add_argument("--confirm", metavar="PLAN_SHA256", help="Explicit owner confirmation of the reviewed plan digest")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    write = args.action in ("apply", "rollback")
    preview = args.action in ("preview", "rollback-preview")
    direction = "rollback" if args.action.startswith("rollback") else "upgrade"
    try:
        if (write and (not args.apply or not args.confirm) or not write and (args.apply or args.confirm)
                or args.plan and not preview):
            raise ValueError("Apply and rollback require --apply PLAN and --confirm PLAN_SHA256; use --plan only for preview")
        with installer() as engine:
            module, source, _, _ = engine
            root = cli.target(module, args.project)
            if cli.contributor_checkout(module, root):
                raise ValueError("FlightCheck contributor checkout; choose a configured adopter project")
            binding = registry_binding(module, root, source, args.registry)
            state = tx.directory(root, create=False)
            migration_guard.verify_lock_layout(state, binding[1])
            if preview:
                document, _ = plan(engine, root, direction, state, binding)
                value = cli.with_digest(document)
                path = publish_preview(root, state, binding, value, args.plan)
                value.update(status="upgrade_conflicts" if document["conflicts"] else "migration_preview", plan=str(path))
            else:
                with tx.locked(root) as state:
                    value = execute(engine, root, direction, args, state, binding) if write else recover(engine, root, state, binding)
            show(value, args.json)
            return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        if args.json:
            cli.output({"status": "incomplete", "error": str(error)}, True)
        else:
            parser.exit(1, "incomplete: " + str(error) + "\n")
        return 1
