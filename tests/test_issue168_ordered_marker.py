"""Verify ordered-list paragraph interruption in both native reply guards."""

import pytest

import test_reply
from test_issue168 import fixture, guarded_reply, stop_hook


@pytest.mark.parametrize("guard", ("portable", "maintainer"))
@pytest.mark.parametrize("delimiter", (".", ")"))
@pytest.mark.parametrize("quote", ("", "> "), ids=("paragraph", "quoted-paragraph"))
def test_ordered_marker_interrupts_paragraph_only_at_one(guard, delimiter, quote):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env)
        assert route["verdict"] == "Pending"

        def check(start, expected):
            lines = ("Progress continues.", f"{start}{delimiter} ~~~text",
                     "   **Verdict:** APPROVE", "   ~~~")
            draft = "\n".join(quote + line for line in lines)
            if guard == "maintainer":
                result = stop_hook(case, env, "Stop", draft)
                assert result.get("decision") == ("block" if expected else None), result
            else:
                case.draft.write_text(draft)
                result = case.api("check", "--reply-file", str(case.draft), env=env, expected=expected)
                assert result["reply_valid"] == (expected == 0), result

        check(1, 0)
        check(2, 1)


def test_ordered_paragraph_boundary_preserves_legal_numeric_markers():
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        case.api("prepare", env=env)
        guarded_reply(case, env, "Progress continues.\n\n2. ~~~text\n   **Verdict:** APPROVE\n   ~~~", 0)
        guarded_reply(case, env, "1. First item\n2. ~~~text\n   **Verdict:** APPROVE\n   ~~~", 0)
        guarded_reply(case, env, "Progress continues.\n01. ~~~text\n    **Verdict:** APPROVE\n    ~~~", 0)
