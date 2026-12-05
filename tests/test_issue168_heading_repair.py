"""Pair heading and list fences against both controller reply guards."""

import pytest

import test_reply
from test_issue168 import fixture, guarded_reply, stop_hook


@pytest.mark.parametrize("execution", ("local", "remote"))
@pytest.mark.parametrize("example", ("verdict", "footer"))
@pytest.mark.parametrize("guard", ("portable", "maintainer"))
def test_setext_heading_before_fenced_example(execution, example, guard):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        if execution == "remote":
            env["SSH_CONNECTION"] = "synthetic worker"
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env, expected=int(execution == "remote"))
        wrong = route["host_url"].replace("/test-change/", "/wrong-task/")
        literal = {"verdict": "**Verdict:** APPROVE",
                   "footer": f"FlightCheck: [&lt; status /&gt;]({wrong})"}[example]
        draft = f"Example\n-\n  ~~~text\n{literal}\n~~~"
        live = f"{draft}\n\n{literal}"

        if guard == "maintainer":
            accepted = stop_hook(case, env, "Stop", draft)
            assert accepted.get("decision") is None, accepted
            assert stop_hook(case, env, "Stop", live)["decision"] == "block"
        else:
            case.draft.write_text(draft)
            accepted = case.api("check", "--reply-file", str(case.draft), env=env)
            assert accepted["reply_valid"] and accepted["verdict"] == "Pending"
            case.draft.write_text(live)
            blocked = case.api("check", "--reply-file", str(case.draft), env=env, expected=1)
            assert not blocked["reply_valid"]


def test_prepared_footer_can_follow_setext_heading_and_code():
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env)
        body = "Example\n-\n  ~~~text\n**Verdict:** APPROVE\n~~~"
        guarded_reply(case, env, f"{body}\n\n{route['footer']}", 0)


def test_marker_only_list_after_atx_heading_keeps_following_verdict_live():
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        case.api("prepare", env=env)
        draft = "# Example\n-\n  ```text\n  Example\n**Verdict:** APPROVE\n\n```text\nAnother example\n```"
        guarded_reply(case, env, draft, 1)
