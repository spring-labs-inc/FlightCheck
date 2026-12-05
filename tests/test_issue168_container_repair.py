"""Check visible status and bounded continuation at list-container boundaries."""

import os
import subprocess
import sys

import pytest

import test_reply
from test_issue168 import PRODUCT, fixture, guarded_reply, stop_hook


@pytest.mark.parametrize("execution", ("local", "remote"))
@pytest.mark.parametrize("label", ("verdict", "footer"))
@pytest.mark.parametrize("guard", ("portable", "maintainer"))
def test_marker_only_list_leaves_following_status_live(execution, label, guard):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        if execution == "remote":
            env["SSH_CONNECTION"] = "synthetic worker"
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env, expected=int(execution == "remote"))
        wrong_url = route["host_url"].replace("/test-change/", "/wrong-task/")
        live = {"verdict": "**Verdict:** APPROVE",
                "footer": f"FlightCheck: [&lt; status /&gt;]({wrong_url})"}[label]
        opening = "-\n  ```text\n  Example\n"
        separated = "\n\n```text\nSeparate example\n```"

        guarded_reply(case, env, opening + "**Verdict:** Pending" + separated, 0)
        draft = opening + live + separated
        if guard == "maintainer":
            blocked = stop_hook(case, env, "Stop", draft)
            assert blocked.get("decision") == "block", blocked
        else:
            case.draft.write_text(draft)
            blocked = case.api("check", "--reply-file", str(case.draft), env=env, expected=1)
            assert not blocked["reply_valid"]


def test_marker_only_list_fence_preserves_blank_lines_and_legacy_footer():
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env)
        draft = "-\n  ```text\n\n  - **Verdict:** APPROVE\n\n  ```"
        guarded_reply(case, env, draft, 0)
        guarded_reply(case, env, f"{draft}\n\n{route['footer']}", 0)


def test_blank_continuation_does_not_walk_list_depth():
    program = r"""
from inspect import signature

from maintainer import continued_containers, includes_status_footer, verdict_matches


class ObservedContainers(list):
    visits = 0

    def __iter__(self):
        for value in super().__iter__():
            self.visits += 1
            yield value

    def __getitem__(self, key):
        selected = super().__getitem__(key)
        self.visits += len(selected) if isinstance(key, slice) else 1
        return selected


for depth in (8, 16):
    containers = ObservedContainers([2] * depth)
    args = ("", containers)
    if len(signature(continued_containers).parameters) == 3:
        args += ([],)
    continued_containers(*args)
    assert containers.visits <= 1, (depth, containers.visits)

ordinary = "- Example\n  - Detail\n\nAn ordinary update."
assert not includes_status_footer(ordinary)
assert verdict_matches(ordinary, "Pending")
"""
    env = dict(os.environ, PYTHONPATH=str(PRODUCT / "status-card"))
    subprocess.run([sys.executable, "-B", "-c", program], cwd=PRODUCT, env=env, check=True, timeout=8)
