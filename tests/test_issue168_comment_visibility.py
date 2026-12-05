"""Check status validation at the boundaries of completed HTML comments."""

import pytest

import test_reply
from test_issue168 import fixture, guarded_reply, stop_hook


@pytest.mark.parametrize("execution", ("local", "remote"))
@pytest.mark.parametrize("label", ("verdict", "footer"))
@pytest.mark.parametrize("guard", ("portable", "maintainer"))
def test_closed_comment_hides_status_example(execution, label, guard):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        if execution == "remote":
            env["SSH_CONNECTION"] = "synthetic worker"
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env, expected=int(execution == "remote"))
        wrong_url = route["host_url"].replace("/test-change/", "/wrong-task/")
        status = {"verdict": "**Verdict:** APPROVE",
                  "footer": f"FlightCheck: [&lt; status /&gt;]({wrong_url})"}[label]
        comment = f"<!--\n~~~text\n{status}\n~~~\n-->"

        def check(draft, expected):
            if guard == "maintainer":
                actual = stop_hook(case, env, "Stop", draft)
                assert actual.get("decision") == ("block" if expected else None), actual
            else:
                case.draft.write_text(draft)
                actual = case.api("check", "--reply-file", str(case.draft), env=env, expected=expected)
                assert actual["reply_valid"] == (expected == 0), actual

        check(f"{comment}\n\nWork continues.", 0)
        if execution == "local":
            check(f"{comment}\n\n{route['footer']}", 0)
        check(f"{comment}\n{status}\n\nWork continues.", 1)


def test_unfinished_comment_cannot_hide_a_legacy_footer():
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env)
        guarded_reply(case, env, f"<!--\nA comment\n\n{route['footer']}", 1)
