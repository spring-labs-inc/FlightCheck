"""Collect or execute FlightCheck's native pytest inventory in a private clone."""

import argparse
from pathlib import Path
import sys
import time

import pytest

from qualification_evidence import classify, read_json, sha256, write_json
from qualify import NATIVE_ARGS, SOURCES, effective_inputs

SCRIPTS = Path(__file__).resolve().parents[1] / "workflow" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from evidence_inputs import manifest as source_manifest
from pytest_report import Reports


class QualificationReports(Reports):
    def __init__(self, inventory=None, assignment=None):
        super().__init__()
        self.expected_inventory = inventory
        self.assignment = assignment
        self.selected = []
        self.plugins = []
        self.interrupted = False

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_collection_modifyitems(self, config, items):
        result = yield
        if self.assignment is None:
            return result
        if [item.nodeid for item in items] != self.expected_inventory:
            raise pytest.UsageError("Shard discovery differs from the frozen native inventory")
        assigned = set(self.assignment)
        selected = [item for item in items if item.nodeid in assigned]
        if [item.nodeid for item in selected] != self.assignment:
            raise pytest.UsageError("Shard collection differs from the frozen assignment")
        deselected = [item for item in items if item.nodeid not in assigned]
        items[:] = selected
        config.hook.pytest_deselected(items=deselected)
        return result

    @pytest.hookimpl(trylast=True)
    def pytest_collection_finish(self, session):
        super().pytest_collection_finish(session)
        self.selected = [item.nodeid for item in session.items]
        # Pytest uses process object IDs for unnamed plugin instances and
        # absolute paths for project conftest modules.
        plugins = []
        for name, plugin in session.config.pluginmanager.list_name_plugin():
            if plugin is None:
                continue
            if name.isdecimal():
                name = type(plugin).__module__ + "." + type(plugin).__qualname__
            elif Path(name).is_absolute() and Path(name).is_relative_to(session.config.rootpath):
                name = Path(name).relative_to(session.config.rootpath).as_posix()
            plugins.append(name)
        self.plugins = sorted(plugins)

    def pytest_keyboard_interrupt(self, excinfo):
        self.interrupted = type(excinfo.value) is KeyboardInterrupt


def observe(directory, request, shard):
    inputs = effective_inputs(Path.cwd())
    if inputs != request["inputs"]:
        raise ValueError("Native worker candidate, policy or runtime differs from the controller")
    before = source_manifest(Path.cwd(), list(SOURCES))
    write_json(directory / "spec.json", before)
    spec_sha = sha256(directory / "spec.json")
    if shard is None:
        plugin = QualificationReports()
        options = ["--collect-only", *NATIVE_ARGS]
    else:
        plugin = QualificationReports(request["inventory"], request["assignments"][shard - 1])
        options = list(NATIVE_ARGS)

    # Observe the actual native interval in each process. The monotonic
    # clock is common to the workers on this host.
    native_started = time.monotonic()
    code = int(pytest.main(options, plugins=[plugin]))
    native_finished = time.monotonic()
    changes = []
    try:
        if before != source_manifest(Path.cwd(), list(SOURCES)):
            changes.append("test and fixture files")
        current = effective_inputs(Path.cwd())
        changes.extend(sorted(key for key in inputs.keys() | current.keys() if inputs.get(key) != current.get(key)))
    except (OSError, ValueError):
        changes.append("post-run input observation unavailable")
    changed = bool(changes)
    common = dict(schema=1, attempt=request["attempt"], inputs=inputs,
                  pytest_exit_code=code, plugins=plugin.plugins, spec_sha256=spec_sha,
                  spec_changed=changed, input_changes=changes, interrupted=plugin.interrupted,
                  native_started_monotonic=native_started, native_finished_monotonic=native_finished)
    if shard is None:
        write_json(directory / "native.json", dict(common, inventory=plugin.selected))
        return code or (3 if changed else 0)

    _, incomplete = classify(plugin.selected, plugin.events)
    if plugin.selected != plugin.assignment:
        incomplete = sorted(set(incomplete) | (set(plugin.assignment) ^ set(plugin.selected)))
    write_json(directory / "native.json", dict(
        common, manifest_sha256=sha256(directory / "request.json"), shard=shard,
        collected=plugin.selected, events=plugin.events, incomplete=incomplete,
    ))
    return code or (3 if incomplete or changed else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--shard", type=int, choices=(1, 2))
    args = parser.parse_args()
    try:
        return observe(args.directory, read_json(args.directory / "request.json"), args.shard)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Native qualification worker could not run: {error}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
