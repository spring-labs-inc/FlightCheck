"""Native lifecycle and installed guidance witnesses for named issue flights."""

from contextlib import contextmanager
from unittest.mock import patch
import re
import unittest

import pytest

from deferred_disposition_cases import DeferredDispositionCases, PRODUCT
from test_branded_skills import CLIENT_ROOTS, Fixture, body


SKILL = "workflow/skills/flightcheck/SKILL.md"


def guidance():
    return " ".join((PRODUCT / SKILL).read_text().split())


def test_named_issue_resolves_repository_and_resumes():
    text = guidance()
    opening = text.split("Use the small first-flight guide", 1)[0]
    assert opening.index("PM/Overseer") < opening.index("For a named issue")
    assert "exact repository, the live issue and the authoritative project board" in opening
    assert "issue's scope and acceptance criteria" in opening
    assert opening.index("Check the Registry for an active flight") < opening.index("creating a checkout")
    assert "Resume its verified checkout and private evidence" in opening


def test_explicit_request_bounds():
    text = guidance()
    assert "bounded task" in text or "bounded non-issue requests" in text
    assert "Ordinary chat and raw reviewer JSON stay outside this rule" in text
    if "Own the flight" in text:
        assert "explicit Plan-only, read-only and bounded non-issue requests" in text
        assert "Read-only requests stay within inspection" in text
        assert "Plan-only requests stop at the Plan boundary" in text


def test_progression_and_repair_checkpoints():
    text = guidance()
    assert "coordinate implementation workers and separate independent reviewers" in text
    assert "Continue through routine handoffs, checks and in-scope repairs" in text
    assert "A Plan summary and a worker handoff are milestones on a full flight" in text
    assert "Honor opt-in repair checkpoints" in text
    assert "give the exact decision and continue authorized work that can proceed while it is pending" in text
    assert "use the guide's shared `handoff.py resume` summary" in text.lower()


def test_landing_with_verified_authority_and_closeout():
    text = guidance()
    opening = text.split("Use the small first-flight guide", 1)[0]
    assert "In Plan, record the delivery policy, target and actual authority" in opening
    assert "ordinary PR and merge flow under the recorded grant once the final verdict and required approvals permit it" in opening
    assert "issue and authoritative board at actual transitions when authorized" in opening
    assert "Verify integration and accepted closeout before marking the flight complete" in opening


def test_missing_landing_grant_and_card_recovery():
    text = guidance()
    assert "Ask only for missing authority" in text
    assert "ordinary PR and merge flow under the recorded grant" in text
    assert "Use the existing card lifecycle and `flightcheck-card` for recovery" in text
    assert "Operational recovery starts no development flight" in text


@contextmanager
def fixture_instance(fixture_type):
    fixture = fixture_type()
    fixture.setUp()
    try:
        yield fixture
    finally:
        fixture.doCleanups()


class MaintenanceFixture(DeferredDispositionCases, unittest.TestCase):
    def maintenance_inventory(self):
        return [dict(item, retain=True, owned_ignored_prefixes=[]) for item in self.inventory()]

    def install_retention(self, *, grant=False):
        self.delivery["head_ref"] = self.topic
        inventory = self.maintenance_inventory()
        reference = self.deferred["reference"]
        if grant:
            record = self.registry.get("fixture")
            remote = dict(inventory[-1])
            remote.pop("retain")
            reference = self.owner_reference
            record["grant_reference"] = reference
            record["grants"]["cleanup"] = [{"authority": "owner", "inventory": [remote], "reference": reference}]
            self.registry.save(record, expected_revision=self.registry.read()["revision"])
            inventory[-1] = remote
        self.life.register_cleanup(self.root, self.registry, "fixture", inventory=inventory, reference=reference)
        return inventory, reference

    @contextmanager
    def maintenance(self, **options):
        self.deferred = DeferredDispositionCases.policy()
        self.deferred["allowed_reasons"].update(
            retain_for_maintenance={"next_action": "Retain for later maintenance", "responsible": "Fixture owner"},
            unfinished_work={"next_action": "Review newer remote work separately", "responsible": "Fixture owner"},
        )
        with self.world(grant=False, **options):
            yield

    def release(self):
        with patch.object(self.life, "_discover_delivery", return_value=self.life._normalize_delivery(self.delivery)):
            return self.guard.release(self.registry, "fixture", "Verified fixture integration and closeout",
                                      policy=self.policy, control_checkout=self.root, client_state=self.client_state)


def test_retained_local_artifacts_and_release():
    with fixture_instance(MaintenanceFixture) as fixture, fixture.maintenance():
        record = fixture.registry.get("fixture")
        assert record["grants"]["retention"] == fixture.deferred
        assert not record["grants"]["cleanup"]
        fixture.install_retention()
        assert fixture.plan()["complete"] is False
        with pytest.raises(ValueError, match="disposition pending"):
            fixture.release()
        assert fixture.registry.get("fixture")["lifecycle"]["state"] == "active"

        note = fixture.source / ".flightcheck/project.json"
        private_before = note.read_bytes()
        fixture.client_state["handoff"] = fixture.handoff()
        merged = fixture.delivery["merged"]
        fixture.delivery["merged"] = False
        assert fixture.plan()["complete"] is False
        assert fixture.registry.get("fixture")["lifecycle"]["state"] == "active"
        fixture.delivery["merged"] = merged
        plan = fixture.plan()
        assert plan["status"] == "closed_with_retained_artifacts", plan
        assert fixture.row(plan, "worktree")["retained_private_paths"] == [".flightcheck/project.json"]
        assert {row["disposition"] for row in plan["artifacts"]} == {"retained_accepted"}
        assert fixture.apply(plan)["complete"] is True
        closed = fixture.release()["record"]
        assert closed["lifecycle"] == {"state": "closed", "disposition": "closed with retained artifacts"}
        assert closed["cleanup"]["operations"] == []
        assert note.read_bytes() == private_before
        assert fixture.git(fixture.source, "symbolic-ref", "--short", "HEAD") == fixture.topic
        assert fixture.remote_tip() == fixture.head


def test_retention_scope_and_frozen_override():
    with fixture_instance(MaintenanceFixture) as fixture, fixture.maintenance():
        inventory = fixture.maintenance_inventory()
        inventory[-1]["identity"] = "refs/heads/uncovered"
        with pytest.raises(ValueError, match="exact flight-owned branch"):
            fixture.life.register_cleanup(fixture.root, fixture.registry, "fixture", inventory=inventory,
                                          reference=fixture.deferred["reference"])
        inventory, reference = fixture.install_retention(grant=True)
        before = fixture.registry.get("fixture")["cleanup"]
        assert [row["kind"] for row in before["inventory"] if not row.get("retain")] == ["remote_branch"]
        with pytest.raises(ValueError, match="frozen|cannot add or omit"):
            fixture.life.register_cleanup(fixture.root, fixture.registry, "fixture",
                inventory=[dict(row, retain=True) for row in inventory], reference=reference)
        assert fixture.registry.get("fixture")["cleanup"] == before
        fixture.client_state["handoff"] = fixture.handoff()
        assert fixture.row(fixture.plan(), "worktree")["disposition"] == "retained_accepted"
        assert fixture.row(fixture.plan(), "remote_branch")["state"] == "eligible"


def test_remote_retention_and_guarded_deletion():
    for grant, advance, merged in ((False, False, True), (True, True, True),
                                   (True, False, False), (True, False, True)):
        with fixture_instance(MaintenanceFixture) as fixture, fixture.maintenance():
            other = "refs/heads/unrelated"
            fixture.git(fixture.source, "push", "--quiet", "origin", fixture.head + ":" + other)
            fixture.install_retention(grant=grant)
            fixture.client_state["handoff"] = fixture.handoff()
            fixture.delivery["merged"] = merged
            if advance:
                fixture.git(fixture.source, "push", "--quiet", "origin", fixture.merge + ":refs/heads/" + fixture.topic)
            original = fixture.remote_tip()
            if grant and merged and not advance:
                fixture.delivery["head_ref"] = other
                blocked = fixture.plan()
                assert blocked["complete"] is False
                assert fixture.row(blocked, "remote_branch")["verification_blocked"] is True
                fixture.apply(blocked)
                assert fixture.remote_tip() == original
                assert fixture.remote_tip(other) == fixture.head
                fixture.delivery["head_ref"] = fixture.topic
            plan = fixture.plan()
            result = fixture.apply(plan)
            remote = fixture.row(result, "remote_branch")
            assert fixture.remote_tip(other) == fixture.head
            assert fixture.source.is_dir()
            assert fixture.git(fixture.source, "symbolic-ref", "--short", "HEAD") == fixture.topic
            if not merged:
                assert result["complete"] is False
                assert fixture.remote_tip() == original
            elif not grant or advance:
                assert result["complete"] is True, result
                assert remote["observed_oid"] == original == fixture.remote_tip()
                assert remote["disposition"] == "retained_accepted"
                assert remote["reason_code"] == ("unfinished_work" if advance else "retain_for_maintenance")
            else:
                assert result["complete"] is True, result
                assert fixture.remote_tip() is None
                assert remote["last_operation"]["state"] == "removed"
                assert remote["last_operation"]["expected_oid"] == fixture.head


def test_four_step_readme_and_version_examples():
    readme = (PRODUCT / "README.md").read_text().split("## Get started", 1)[1].split("## Guides", 1)[0]
    steps = re.split(r"^\d\. \*\*", readme, flags=re.MULTILINE)[1:]
    assert len(steps) == 4
    install, configure, verify, start = steps
    assert "pip install /path/to/reviewed/FlightCheck" in install
    assert "pip install flightcheck==0.1.0" in install
    assert "`$develop-change`" in install and "`/develop-change`" in install
    assert "flightcheck init ." in configure and "flightcheck-init" in configure
    assert "flightcheck doctor ." in verify and "ready_for_client_probe" in verify
    assert "fresh" in verify and "discovery check" in verify
    examples, table = start.split("**Available skills**", 1)
    for command in ("$flightcheck", "/flightcheck"):
        assert command + " Start acme/widget#42." in examples
        assert command + "-card" in examples
        assert command in table
    for contract in ("independent review", "authorized landing", "open automatically",
                     "worktree", "checked-out", "private or ignored artifacts"):
        assert contract in " ".join(examples.split())


def test_both_installations_detect_stale_guidance():
    with fixture_instance(Fixture) as fixture:
        source = fixture.source(PRODUCT, "reviewed-source")
        canonical = body(source / SKILL)
        assert "act as PM/Overseer" in canonical
        opening = canonical.split("Use the small first-flight guide", 1)[0]
        installed_bodies = {}
        for client, base in CLIENT_ROOTS.items():
            current_project = fixture.project(name=client)
            current = fixture.install(source, current_project, agent=client)
            assert current["status"] == "ready_for_client_probe"
            installed = base + "/flightcheck/SKILL.md"
            assert fixture.state(current_project)["files"][installed]["source"] == SKILL
            installed_bodies[client] = body(current_project / installed)
            assert installed_bodies[client].startswith(opening)
        assert installed_bodies["codex"] == installed_bodies["claude"]
        stale = fixture.source(PRODUCT, "stale-source")
        skill = stale / SKILL
        text = skill.read_text()
        start = text.index("## Own the flight")
        end = text.index("Use the small first-flight guide", start)
        skill.write_text(text[:start] + text[end:])
        fixture.git(stale, "add", SKILL)
        fixture.git(stale, "commit", "-qm", "Older guidance without the new flight ownership section")
        stale_project = fixture.project(name="stale-claude")
        result = fixture.install(stale, stale_project, agent="claude")
        assert result["status"] == "ready_for_client_probe"
        assert not body(stale_project / CLIENT_ROOTS["claude"] / "flightcheck/SKILL.md").startswith(opening)
