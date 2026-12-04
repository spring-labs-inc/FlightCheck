"""Check reply guards at the Markdown comment and list boundary."""

import pytest

import test_reply
from test_issue168 import fixture, guarded_reply, stop_hook


@pytest.mark.parametrize("execution", ("local", "remote"))
@pytest.mark.parametrize("label", ("verdict", "footer"))
@pytest.mark.parametrize("guard", ("portable", "maintainer"))
def test_completed_comment_before_marker_only_list(execution, label, guard):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        if execution == "remote":
            env["SSH_CONNECTION"] = "synthetic worker"
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env, expected=int(execution == "remote"))
        wrong = route["host_url"].replace("/test-change/", "/wrong-task/")
        live = {"verdict": "**Verdict:** APPROVE",
                "footer": f"FlightCheck: [&lt; status /&gt;]({wrong})"}[label]
        beginning = "<!-- Example -->\n-\n  ```text\n  Example\n"
        end = "\n\n```text\nAnother example\n```"
        guarded_reply(case, env, beginning + "**Verdict:** Pending" + end, 0)
        draft = beginning + live + end
        if guard == "maintainer":
            blocked = stop_hook(case, env, "Stop", draft)
            assert blocked.get("decision") == "block", blocked
        else:
            case.draft.write_text(draft)
            blocked = case.api("check", "--reply-file", str(case.draft), env=env, expected=1)
            assert not blocked["reply_valid"]


@pytest.mark.parametrize("comment", ("<!-- Example -->", "<!--\nAn example\n-->"))
def test_completed_comment_and_closed_list_allow_prepared_footer(comment):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env)
        body = f"{comment}\n-\n  ```text\n  **Verdict:** APPROVE\n  ```"
        guarded_reply(case, env, f"{body}\n\n{route['footer']}", 0)


def test_inline_comment_keeps_setext_heading_text():
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        case.api("prepare", env=env)
        body = "Example <!-- reference -->\n-\n  ~~~text\n**Verdict:** APPROVE\n~~~"
        guarded_reply(case, env, body, 0)
