"""Controller witnesses requested by the independent final reviewer."""

import pytest

import test_card_recovery
import test_reply
from test_issue168 import fixture, guarded_reply, stop_hook


@pytest.mark.parametrize("execution", ("local", "remote"))
@pytest.mark.parametrize("example", ("verdict", "footer"))
@pytest.mark.parametrize("guard", ("portable", "maintainer"))
def test_literal_fenced_example(execution, example, guard):
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        if execution == "remote":
            env["SSH_CONNECTION"] = "synthetic worker"
        stop_hook(case, env, "UserPromptSubmit")
        route = case.api("prepare", env=env, expected=int(execution == "remote"))
        wrong_url = route["host_url"].replace("/test-change/", "/wrong-task/")
        literal = {
            "verdict": "- **Verdict:** APPROVE",
            "footer": f"FlightCheck: [&lt; status /&gt;]({wrong_url})",
        }[example]
        opener, incidental, closer = {
            "verdict": ("````markdown", "```", "`````"),
            "footer": ("~~~markdown", "```", "~~~"),
        }[example]

        draft = f"Example reply text.\n\n{opener}\n{incidental}\n{literal}\n{closer}\n\nWork continues."
        live = f"{draft}\n\n{literal}"
        if guard == "maintainer":
            accepted = stop_hook(case, env, "Stop", draft)
            assert accepted.get("decision") is None, accepted
            blocked = stop_hook(case, env, "Stop", live)
            assert blocked["decision"] == "block"
            accepted = route
        else:
            case.draft.write_text(draft)
            accepted = case.api("check", "--reply-file", str(case.draft), env=env)
            assert accepted["reply_valid"]
            case.draft.write_text(live)
            blocked = case.api("check", "--reply-file", str(case.draft), env=env, expected=1)
            assert not blocked["reply_valid"]
        assert accepted["publication"] == "verified"
        assert accepted["verdict"] == "Pending"
        assert accepted["status"] == ("published" if execution == "local" else "unavailable")
        assert accepted["user_url"] == route["user_url"]


def test_publication_precedes_genuine_verdict():
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        assert not list(case.state.glob("*/tasks/test-change/status.json"))

        prepared = case.api("prepare", env=env)
        pending = guarded_reply(case, env, "Work is underway.", 0)
        assert pending["publication"] == "verified"
        assert pending["verdict"] == "Pending"
        assert case.snapshot()["candidate"] == prepared["candidate"]
        assert case.snapshot()["verdict"] == "Pending"

        case.api("prepare", "--verdict", "APPROVE", "--verdict-candidate", prepared["candidate"], env=env)
        approved = guarded_reply(case, env, "**Verdict:** APPROVE", 0)
        assert approved["publication"] == "verified"
        assert approved["verdict"] == "APPROVE"
        assert approved["user_url"] == pending["user_url"]
        assert case.snapshot()["candidate"] == prepared["candidate"]


@pytest.mark.parametrize("execution", ("local", "remote"))
def test_explicit_recovery_preserves_flight_and_route(execution):
    with fixture(test_card_recovery.CardRecoveryTests) as case, case.flight(execution):
        before = case.protected_flight_state()
        code, recovered = case.recover()
        assert recovered["task"] == case.task
        assert recovered["candidate"] == before["candidate"]
        assert recovered["publication"] == "verified"
        if execution == "local":
            assert code == 0
            assert recovered["user_url"] == case.prepared["user_url"]
            case.wait_endpoint(recovered["user_url"], case.task, before["candidate"])
        else:
            assert code == 1
            assert recovered["user_url"] is None
            assert recovered["failed_layer"] == "browser-machine-execution"
            assert recovered["next_action"] == {
                "machine": "machine displaying the browser",
                "context": "local execution",
                "codex": "$flightcheck-card",
                "claude": "/flightcheck-card",
                "selection": {"checkout": str(case.checkout.resolve()), "task": case.task},
            }
        assert case.protected_flight_state() == before
