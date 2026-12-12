"""Admission and accounting for provider quota windows."""

import math
import subprocess

from .benchmark_plan import ROLE_NAMES, role_harness


# An account read is a point-in-time observation. Do not reuse a stale snapshot
# to admit new work or display a previously available block as currently ready.
SNAPSHOT_MAX_AGE_SECONDS = 60
SNAPSHOT_KEYS = ("provider", "bucket", "window_id", "reset_at", "observed_at", "used_percent", "source")


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def reset_epoch(value):
    # Last whole UTC second representable by datetime (year 9999).
    return value if type(value) in (int, float) and 0 <= value <= 253402300799 else None


def windows(value, provider, now):
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list) or not value:
        return []
    normalized = []
    buckets = set()
    for raw in value:
        if not isinstance(raw, dict) or raw.get("provider") != provider or any(
            not isinstance(raw.get(key), str) or not raw[key].strip()
            for key in ("bucket", "window_id", "source")
        ):
            return []
        bucket = raw["bucket"]
        used, observed = raw.get("used_percent"), raw.get("observed_at")
        reset = reset_epoch(raw.get("reset_at"))
        if (bucket in buckets or not all(finite(item) for item in (used, observed, reset))
                or not 0 <= used <= 100 or not now - SNAPSHOT_MAX_AGE_SECONDS <= observed <= now
                or not observed <= now < reset):
            return []
        buckets.add(bucket)
        normalized.append({key: raw[key] for key in SNAPSHOT_KEYS})
    return normalized


def observe(client, harness, mode, clock):
    try:
        snapshot = client.quota_snapshot(harness, mode=mode)
    except (AttributeError, ValueError, OSError, subprocess.SubprocessError):
        return []
    return windows(snapshot, harness["provider"], clock())


def _requirements(plan, slots):
    harnesses = {row["id"]: row for row in plan["harnesses"]}
    per_attempt = plan["limits"].get("quota_points_per_attempt") or {}
    required = {}
    for slot in slots:
        harness = harnesses[slot["harness"]]
        providers = {}
        for phase in ROLE_NAMES:
            role = role_harness(harness, phase)
            if role is not None:
                providers.setdefault(role["provider"], role)
        for provider, role in providers.items():
            entry = required.setdefault(provider, {"harness": role, "count": 0})
            entry["count"] += 1
            points = per_attempt.get(provider)
            entry["required_points"] = points * entry["count"] if points is not None else None
    return required


def assess(providers, now):
    for provider, entry in providers.items():
        points = entry["required_points"]
        if points is None:
            continue
        observed = entry["windows"]
        if not windows(observed, provider, now):
            return f"Current quota windows are unavailable for {provider}"
        for window in observed:
            if 100 - window["used_percent"] < points:
                return f"Insufficient {provider} quota for the matched block"
    return None


def readiness(plan, slots, clients, clock):
    providers = {}
    for provider, entry in _requirements(plan, slots).items():
        points = entry["required_points"]
        providers[provider] = {
            "required_points": points,
            "windows": observe(clients.get(provider), entry["harness"], plan["mode"], clock),
        }
    now = clock()
    reason = assess(providers, now)
    return {"ready": reason is None, "observed_at": now, "providers": providers, "reason": reason}


def dispatch_deadline(quota, latest_campaign_start):
    deadlines = [
        min(window["reset_at"],
            window["observed_at"] + SNAPSHOT_MAX_AGE_SECONDS)
        for reservation in quota["providers"].values()
        if reservation["required_points"] is not None
        for window in reservation["windows"]
    ]
    return min(latest_campaign_start, min(deadlines, default=latest_campaign_start))


def accounting(before, after):
    return {
        "before_windows": before,
        "after_windows": after,
        # Account-level counters can include unrelated work. Keep raw windows
        # without attributing a delta to this attempt absent exclusive evidence.
        "attributable": False,
        "reason": "Account window usage is not isolated to this attempt",
    }
