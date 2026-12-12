"""Observe session identity at the provider-free runner's request boundary."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
HARNESS_IDS = {"codex-flightcheck", "codex-ordinary", "claude-flightcheck", "claude-ordinary"}


@pytest.fixture
def smoke_module(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_smoke

    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    return benchmark_smoke, revision


def test_smoke_opens_fresh_worker_sessions_and_reuses_reviewer_session(tmp_path, monkeypatch, smoke_module):
    smoke, revision = smoke_module
    responses = []

    class ObservedResponses(smoke.Responses):
        def __call__(self, request):
            answer = super().__call__(request)
            if not self.repair_control:
                workspace = Path(request["workspace"]).resolve(strict=True)
                git_root = subprocess.check_output(
                    ["git", "-C", str(workspace), "rev-parse", "--show-toplevel"], text=True,
                ).strip()
                assert Path(git_root).resolve() == workspace
                responses.append(
                    (request["harness"]["id"], request["phase"], workspace,
                     deepcopy(request["checkpoint"]), answer["session"])
                )
            return answer

    monkeypatch.setattr(smoke, "Responses", ObservedResponses)
    opened_sessions = []
    for name in ("first", "second"):
        responses.clear()
        state = smoke.smoke(tmp_path / name, ROOT, runner_revision=revision)
        assert state["smoke"]["status"] == "passed"
        workers = {row[0]: row for row in responses if row[1] == "worker"}
        assert set(workers) == HARNESS_IDS
        assert sum(row[1] == "worker" for row in responses) == len(HARNESS_IDS)
        assert all(row[3] is None for row in workers.values())
        assert len({row[2] for row in workers.values()}) == len(HARNESS_IDS)
        sessions = {row[4] for row in workers.values()}
        assert len(sessions) == len(HARNESS_IDS)
        opened_sessions.append(sessions)

        for attempt in state["attempts"]:
            worker, = [receipt for receipt in attempt["provider_receipts"] if receipt["phase"] == "worker"]
            path = Path(worker["receipt"])
            assert workers[attempt["harness"]][2] == path.parent / "checkout"
            assert json.loads(path.read_text())["session"] == workers[attempt["harness"]][4]

        first, follow_up = [row for row in responses if row[:2] == ("codex-flightcheck", "reviewer")]
        assert first[3] is None
        assert follow_up[2] == first[2] == workers["codex-flightcheck"][2]
        assert follow_up[3]["continuation"] == first[4]
        assert follow_up[4] == first[4]
        assert [tool["status"] for tool in follow_up[3]["results"]] == ["ran", "denied"]
    assert opened_sessions[0].isdisjoint(opened_sessions[1])


@pytest.mark.parametrize("damage", ["missing", "changed", "dropped-checkpoint"])
def test_smoke_rejects_bad_reviewer_session_checkpoint(tmp_path, monkeypatch, smoke_module, damage):
    smoke, revision = smoke_module
    original = smoke.Responses.__call__
    sabotaged = []

    def corrupt_checkpoint(self, request):
        if (not sabotaged and request["checkpoint"] is not None
                and request["phase"] == "reviewer" and request["harness"]["id"] == "codex-flightcheck"):
            checkpoint = request["checkpoint"].copy()
            if damage == "dropped-checkpoint":
                checkpoint = None
            else:
                checkpoint["continuation"] = None if damage == "missing" else "offline-other-session"
            request = {**request, "checkpoint": checkpoint}
            sabotaged.append(True)
        return original(self, request)

    monkeypatch.setattr(smoke.Responses, "__call__", corrupt_checkpoint)
    with pytest.raises(RuntimeError, match="reviewer continuation does not match the prior session"):
        smoke.smoke(tmp_path / "bad-session", ROOT, runner_revision=revision)
    assert sabotaged == [True]
