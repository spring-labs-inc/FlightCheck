"""Construct and verify immutable benchmark selections shared by both entry points."""

import hashlib
import json
import math
import os
import re
import shutil
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit


SCHEMA = "flightcheck.benchmark-plan/1"
HARNESS = {
    "codex-flightcheck": ("codex", "flightcheck"),
    "codex-ordinary": ("codex", "ordinary"),
    "claude-flightcheck": ("claude", "flightcheck"),
    "claude-ordinary": ("claude", "ordinary"),
}
DEFAULT_MODELS = {"codex": "GPT 6.2 Sol", "claude": "Opus 5"}
ROLE_NAMES = ("worker", "reviewer", "audit")
CLIENT_SETTINGS = ("model", "effort", "executable", "native_observation", "model_id")
DEFAULT_LIMITS = {
    "attempt_seconds": 150 * 60, "campaign_seconds": 8 * 60 * 60,
    "max_tool_dispatches": None, "max_repairs": None,
    "quota_points_per_attempt": None,
}
FIXTURE_INPUTS = (
    "checkout", "brief", "allowed_paths", "checks", "grader", "reference",
)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def verified_plan(value):
    if not isinstance(value, dict) or value.get("schema") != SCHEMA:
        raise ValueError("Expected a FlightCheck benchmark plan")
    checksum = digest({key: item for key, item in value.items() if key != "sha256"})
    if value.get("sha256") != checksum:
        raise ValueError("Benchmark plan digest mismatch")
    harnesses = value["harnesses"]
    if any("roles" in harness for harness in harnesses) and harnesses_for({"harnesses": harnesses}) != harnesses:
        raise ValueError("Frozen role assignments do not match the harness settings")
    return value


def text(value, label):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"Supply {label}")
    return value


def commit(value, label):
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", text(value, label)):
        raise ValueError(f"{label} must be a full Git commit")
    return value


def identifier(value, label):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", text(value, label)):
        raise ValueError(f"{label} must be a short lowercase identifier")
    return value


def argv(value, label):
    if not isinstance(value, list) or not value:
        raise ValueError(f"Supply {label} as an argument array")
    return [text(item, label) for item in value]


def allowed_paths(value):
    if not isinstance(value, list) or not value:
        raise ValueError("Supply the fixture's allowed edit paths")
    for name in value:
        path = PurePosixPath(text(name, "an allowed edit path"))
        if not path.parts or path.is_absolute() or any(part in (".git", ".flightcheck", ".codex", ".agents", ".claude", "..") for part in path.parts) or str(path) != name:
            raise ValueError(f"Invalid allowed edit path {name!r}")
    return value


def owner_manifest(path):
    path = Path(path).expanduser().absolute()
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        raise ValueError("Replay manifest must be an owner-only regular JSON file")
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Replay manifest must be a JSON object")
    return value, str(path), hashlib.sha256(raw).hexdigest()


def frozen_command_files(fixture):
    """Bind local command producers before approval; relative project inputs bind the Git pin."""
    root = Path(fixture["checkout"]) if fixture.get("checkout") else None
    commands = [*(fixture.get("checks") or []), *([fixture["grader"]] if fixture.get("grader") else [])]
    files, missing = {}, []
    for argv in commands:
        program = argv[0]
        executable = shutil.which(program) if "/" not in program else program
        paths = [Path(executable)] if executable else []
        if not executable:
            missing.append(program)
        paths.extend(Path(arg) for arg in argv[1:] if Path(arg).is_absolute())
        for path in paths:
            if not path.is_absolute() or (root and root in path.parents):
                continue
            if not path.is_file():
                missing.append(str(path))
                continue
            checksum = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    checksum.update(chunk)
            files[str(path)] = {"resolved": str(path.resolve()), "sha256": checksum.hexdigest()}
    return {"files": files, "unavailable": sorted(set(missing))}


def fixture(row, *, complete=False, bind_commands=False):
    result = {
        "id": identifier(row.get("id"), "fixture ID"),
        "repository": text(row.get("repository"), "source repository"),
        "revision": commit(row.get("revision"), "source revision"),
    }
    validators = {
        "checkout": lambda item: str(Path(text(item, "a local Git source store")).expanduser().absolute()),
        "brief": lambda item: text(item, "a task brief"),
        "allowed_paths": allowed_paths,
        "checks": lambda items: [argv(item, "a native check") for item in items] if isinstance(items, list) and items else None,
        "grader": lambda item: argv(item, "a common grader"),
        "reference": lambda item: commit(item, "known-correct reference revision"),
    }
    for key in FIXTURE_INPUTS:
        value = row.get(key)
        result[key] = validators[key](value) if value is not None else None
    for key in ("source_archive", "manifest", "manifest_sha256"):
        if key in row:
            result[key] = row[key]
    paths = row.get("input_files", [])
    if not isinstance(paths, list):
        raise ValueError("Expected a list of controller input files")
    inputs = {}
    for item in paths:
        path = Path(text(item, "an input file")).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"Required input is not a file: {path}")
        inputs[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    if inputs:
        result["input_files"] = inputs
    if complete and any(result[key] is None for key in FIXTURE_INPUTS):
        raise ValueError("A recent-issue replay needs checkout, brief, allowed paths, checks, grader, and known-correct reference")
    if bind_commands:
        result["command_inputs"] = frozen_command_files(result)
    return result


def fixtures_for(selections, source, profile):
    if profile == "synthetic":
        rows = selections.get("fixtures")
        if not isinstance(rows, list) or not rows:
            raise ValueError("Synthetic run requires a local fixture")
        return [fixture(row) for row in rows]
    if profile == "replay" or (profile == "qualification" and "manifest" in selections):
        if profile == "qualification" and ("qualification_fixture" in selections or "fixtures" in selections):
            raise ValueError("Choose one private manifest or one built-in qualification fixture")
        value, path, checksum = owner_manifest(text(selections.get("manifest"), "a private replay manifest"))
        return [fixture({**value, "manifest": path, "manifest_sha256": checksum}, complete=True, bind_commands=True)]
    pins = json.loads((source / "docs/benchmark-pins.json").read_bytes())
    if pins.get("schema") != "flightcheck.benchmark-pins/1" or len(pins.get("targets", ())) != 4:
        raise ValueError("Built-in benchmark profile must contain exactly four source pins")
    rows = pins["targets"]
    catalog = selections.get("fixtures", {})
    if not isinstance(catalog, dict) or set(catalog) - {row["id"] for row in rows}:
        raise ValueError("Supply local fixture inputs keyed by the built-in fixture IDs")
    if profile == "qualification":
        rows = [row for row in rows if row["id"] == selections.get("qualification_fixture")]
        if len(rows) != 1:
            raise ValueError("Select one pinned source fixture for live qualification")
    return [fixture({**catalog.get(row["id"], {}), **dict(row, revision=row["commit"])}, bind_commands=True) for row in rows]


def harnesses_for(selections, *, include_roles=True):
    rows = selections.get("harnesses", list(HARNESS))
    if not isinstance(rows, list) or not rows:
        raise ValueError("Select one or more benchmark harnesses")
    chosen, supplied_roles = {}, {}
    for choice in rows:
        item = {"id": choice} if isinstance(choice, str) else choice
        if not isinstance(item, dict):
            raise ValueError("Each harness entry must be a name or settings object")
        name = item.get("id")
        if name not in HARNESS or name in chosen:
            raise ValueError("Choose distinct Codex or Claude harnesses")
        provider, workflow = HARNESS[name]
        model = text(item.get("model", DEFAULT_MODELS[provider]), "a model name")
        effort = text(item.get("effort", "high"), "an effort level").lower()
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,23}", effort):
            raise ValueError("Unrecognized effort name")
        settings = {"id": name, "provider": provider, "workflow": workflow, "model": model, "effort": effort}
        for key in CLIENT_SETTINGS[2:]:
            if key in item:
                settings[key] = item[key]
        for other in chosen.values():
            if other["provider"] == provider and any(
                other.get(key) != settings.get(key) for key in CLIENT_SETTINGS
            ):
                raise ValueError(f"Match model, effort, and client settings across {provider} workflows")
        chosen[name] = settings
        if "roles" in item:
            supplied_roles[name] = item["roles"]

    harnesses = [chosen[name] for name in HARNESS if name in chosen]
    if include_roles:
        codex = next((role_identity(harness) for harness in harnesses if harness["provider"] == "codex"),
                     {"provider": "codex", "model": DEFAULT_MODELS["codex"], "effort": "high"})
        for harness in harnesses:
            roles = {"worker": role_identity(harness), "audit": codex,
                     "reviewer": codex if harness["workflow"] == "flightcheck" else None}
            if harness["id"] in supplied_roles and supplied_roles[harness["id"]] != roles:
                raise ValueError("Frozen role assignments do not match the harness settings")
            harness["roles"] = roles
    return harnesses


def role_identity(settings):
    return {key: settings[key] for key in ("provider", *CLIENT_SETTINGS) if key in settings}


def role_harness(harness, phase):
    """Return request settings for a frozen role, retaining the original harness ID."""
    if phase == "reviewer" and harness["workflow"] == "ordinary":
        return None
    identity = harness["roles"][phase] if "roles" in harness else role_identity(harness)
    return {**identity, "id": harness["id"], "workflow": "ordinary" if phase == "audit" else harness["workflow"]}


def providers_for(plan):
    return {settings["provider"] for harness in plan["harnesses"] for phase in ROLE_NAMES
            if (settings := role_harness(harness, phase)) is not None}


def limits_for(selections):
    supplied = selections.get("limits", {})
    if not isinstance(supplied, dict) or set(supplied) - set(DEFAULT_LIMITS):
        raise ValueError("Unknown benchmark limit")
    limits = {**DEFAULT_LIMITS, **supplied}
    points = limits["quota_points_per_attempt"]
    if points is not None and (not isinstance(points, dict) or not points
            or set(points) - set(DEFAULT_MODELS)
            or any(type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 100
                   for value in points.values())):
        raise ValueError("Quota headroom per attempt must be provider percentage points in (0, 100]")
    for key, value in limits.items():
        if key == "quota_points_per_attempt":
            continue
        optional = key.startswith("max_")
        if optional and value is None:
            continue
        if type(value) is not int or value < (0 if optional else 1):
            raise ValueError(f"Invalid {key}")
    return limits


def price_basis(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"as_of", "tier", "rates"}:
        raise ValueError("Price basis needs an as-of date, tier, and rates")
    when = text(value["as_of"], "a price date")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", when):
        raise ValueError("Price date must use YYYY-MM-DD")
    parsed = {}
    valid_categories = {"input", "cache_read", "cache_write", "output"}
    if not isinstance(value["rates"], dict) or not value["rates"]:
        raise ValueError("Supply provider rate tables")
    for provider, entry in value["rates"].items():
        if provider not in ("Codex", "Claude") or not isinstance(entry, dict) or set(entry) != {"url", "per_million_usd"}:
            raise ValueError("Supply a source URL and the selected provider's rates")
        address = urlsplit(text(entry["url"], "a price source URL"))
        allowed = {"developers.openai.com", "platform.openai.com"} if provider == "Codex" else {"platform.claude.com", "docs.anthropic.com"}
        if address.scheme != "https" or address.netloc not in allowed or address.query:
            raise ValueError("Use the provider's public pricing source")
        buckets = entry["per_million_usd"]
        if not isinstance(buckets, dict) or not buckets or not set(buckets) <= valid_categories or any(
            not re.fullmatch(r"\d{1,6}(\.\d{1,6})?", str(rate)) for rate in buckets.values()
        ):
            raise ValueError("Supply nonnegative USD rates by billable token category")
        parsed[provider] = {"url": entry["url"], "per_million_usd": {key: str(rate) for key, rate in buckets.items()}}
    return {"as_of": when, "tier": text(value["tier"], "a price tier"), "rates": parsed}


def freeze(selections, source, runner_revision):
    if not isinstance(selections, dict):
        raise ValueError("Benchmark selections must be a JSON object")
    profile = selections.get("profile", "builtin")
    mode = selections.get("mode", "live")
    if profile not in ("builtin", "replay", "qualification", "synthetic") or mode != ("synthetic" if profile == "synthetic" else "live"):
        raise ValueError("Choose a built-in profile, recent issue replay, or the smoke entry point")
    repetitions = selections.get("repetitions", 1)
    if type(repetitions) is not int or repetitions not in (1, 3):
        raise ValueError("Choose one or three repetitions")
    fixtures = fixtures_for(selections, Path(source), profile)
    if len({row["id"] for row in fixtures}) != len(fixtures):
        raise ValueError("Fixture IDs must be unique")
    harnesses = harnesses_for(selections)
    if profile == "qualification" and (len(harnesses) != 4 or repetitions != 1):
        raise ValueError("Live qualification is one source block across all four harnesses")
    billing = text(selections.get("billing", "user-managed"), "a billing description")
    native_dispatch = {"codex": "codex-supervisor-subagent", "claude": "claude-native-agent"}
    dispatch = {provider: "synthetic-transport" if mode == "synthetic" else native_dispatch[provider]
                for provider in sorted(providers_for({"harnesses": harnesses}))}
    schedule = []
    for rep in range(1, repetitions + 1):
        offset = (rep - 1) % len(fixtures)
        for index, item in enumerate(fixtures[offset:] + fixtures[:offset]):
            arms = harnesses if (index + rep) % 2 else reversed(harnesses)
            for arm in arms:
                schedule.append({"id": f'{item["id"]}-r{rep}-{arm["id"]}', "fixture": item["id"],
                                 "harness": arm["id"], "repetition": rep})
    value = {
        "schema": SCHEMA, "profile": profile, "mode": mode, "fixtures": fixtures, "harnesses": harnesses,
        "workflow_revision": text(selections.get("workflow_revision", runner_revision), "workflow revision"),
        "runner_revision": text(runner_revision, "runner revision"), "schedule": schedule, "repetitions": repetitions,
        "limits": limits_for(selections), "billing": billing, "agent_dispatch": dispatch,
        "api_price_basis": price_basis(selections.get("api_price_basis")),
        "readiness": [{"fixture": row["id"], "missing": [key for key in FIXTURE_INPUTS if row[key] is None],
                       "unavailable_commands": row.get("command_inputs", {}).get("unavailable", [])}
                      for row in fixtures],
    }
    return {**value, "sha256": digest(value)}
