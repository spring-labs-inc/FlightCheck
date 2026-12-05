"""Verify literal reply examples in Markdown containers and at their boundaries."""

import pytest

import test_reply
from test_issue168 import fixture, guarded_reply, stop_hook


@pytest.mark.parametrize("execution", ("local", "remote"))
@pytest.mark.parametrize("example", ("verdict", "footer"))
@pytest.mark.parametrize("guard", ("portable", "maintainer"))
def test_quoted_fenced_example(execution, example, guard):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        if execution == "remote":
            env["SSH_CONNECTION"] = "synthetic worker"
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env, expected=int(execution == "remote"))
        wrong = route["host_url"].replace("/test-change/", "/wrong-task/")
        literal = {"verdict": "- **Verdict:** APPROVE",
                   "footer": f"FlightCheck: [&lt; status /&gt;]({wrong})"}[example]
        draft = f"Example from the handoff.\n\n> ```text\n> {literal}\n> ```\n\nWork continues."
        live = f"{draft}\n\n> {literal}"

        if guard == "maintainer":
            accepted = stop_hook(case, env, "Stop", draft)
            assert accepted.get("decision") is None, accepted
            assert stop_hook(case, env, "Stop", live)["decision"] == "block"
        else:
            case.draft.write_text(draft)
            accepted = case.api("check", "--reply-file", str(case.draft), env=env)
            assert accepted["reply_valid"] and accepted["user_url"] == route["user_url"]
            assert accepted["verdict"] == "Pending" and accepted["publication"] == "verified"
            case.draft.write_text(live)
            blocked = case.api("check", "--reply-file", str(case.draft), env=env, expected=1)
            assert not blocked["reply_valid"]


@pytest.mark.parametrize("draft", (
    "> > ```text\n> > - **Verdict:** APPROVE\n> > ```",
    "- ```text\n  - **Verdict:** APPROVE\n  ```",
    "- Example:\n  ```text\n  - **Verdict:** APPROVE\n  ```",
    "- > ```text\n  > - **Verdict:** APPROVE\n  > ```",
    "> - Example:\n>   ~~~text\n>   - **Verdict:** APPROVE\n>   ~~~",
))
def test_nested_fences_preserve_live_status_checks(draft):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env)
        guarded_reply(case, env, draft, 0)
        guarded_reply(case, env, f"{draft}\n\n{route['footer']}", 0)
        guarded_reply(case, env, f"{draft}\n\n**Verdict:** APPROVE", 1)


@pytest.mark.parametrize("example", (
    "> ```text\n> Example\n\n**Verdict:** APPROVE\n\n```text\nSeparate example\n```",
    "- Example:\n  ```text\n  Example\n\n**Verdict:** APPROVE\n\n```text\nSeparate example\n```",
    "> > ```text\n> > Example\n> **Verdict:** APPROVE\n> ```text\n> Separate example\n> ```",
))
def test_ending_a_fenced_container_keeps_a_later_verdict_live(example):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        case.api("prepare", env=env)
        guarded_reply(case, env, example, 1)
