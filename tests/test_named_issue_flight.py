"""Native lifecycle and installed guidance witnesses for named issue flights."""

from contextlib import contextmanager
from unittest.mock import patch
import copy
from pathlib import Path
import re
import subprocess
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
    assert (
        "When work actually starts, run status-sync for the linked issue "
        "using the project’s mapped in_progress status and the existing tracker-status grant."
    ) in opening
    assert "Update the linked GitHub issue when authorized." in opening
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
    def record(self, path, **kwargs):
        record = super().record(path, **kwargs)
        if self.scoped:
            policy = copy.deepcopy(self.deferred)
            policy["inventory"] = self.maintenance_inventory()
            record["grants"]["retention"] = policy
        if self.owned_child:
            child = self.worktree(self.area / "owned-child", "separate-child")
            record["children"].append({"path": str(child), "kind": "disposable-temporary",
                "management": "native", "branch": "separate-child", "commit": self.git(child, "rev-parse", "HEAD")})
        return record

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
    def maintenance(self, *, scoped=False, owned_child=False, **options):
        self.scoped = scoped
        self.owned_child = owned_child
        self.deferred = DeferredDispositionCases.policy()
        self.deferred["include_remote_topic"] = True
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

    def set_remote_target(self, oid):
        self.git(self.root, "push", "--quiet", "--force", "origin", oid + ":refs/heads/trunk")

    def add_ignored_files(self):
        ignore = Path(self.git(self.source, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"))
        ignore.parent.mkdir(exist_ok=True)
        paths = ("build-output.txt", "private-maintenance-note.txt")
        with ignore.open("a") as exclusions:
            exclusions.write("\n" + "\n".join(paths) + "\n")
        for path in paths:
            (self.source / path).write_text("Retained fixture " + path + "\n")
        return {path: (self.source / path).read_bytes() for path in paths}


def test_retained_local_artifacts_and_release():
    with fixture_instance(MaintenanceFixture) as fixture, fixture.maintenance():
        record = fixture.registry.get("fixture")
        assert record["grants"]["retention"] == fixture.deferred
        assert not record["grants"]["cleanup"]
        ignored = fixture.add_ignored_files()
        fixture.install_retention()
        assert fixture.plan()["complete"] is False
        with pytest.raises(ValueError, match="disposition pending"):
            fixture.release()
        assert fixture.registry.get("fixture")["lifecycle"]["state"] == "active"

        note = fixture.source / ".flightcheck/project.json"
        private_before = note.read_bytes()
        handoff = fixture.handoff()
        fixture.client_state["handoff"] = {key: value for key, value in handoff.items() if key != "private_preservation"}
        with pytest.raises(ValueError, match="disposition pending"):
            fixture.release()
        assert fixture.registry.get("fixture")["lifecycle"]["state"] == "active"
        fixture.client_state["handoff"] = handoff
        fixture.set_remote_target(fixture.base)
        assert fixture.plan()["complete"] is False
        with pytest.raises(ValueError, match="disposition pending"):
            fixture.release()
        assert fixture.registry.get("fixture")["lifecycle"]["state"] == "active"
        assert all((fixture.source / path).read_bytes() == contents for path, contents in ignored.items())
        fixture.set_remote_target(fixture.merge)
        plan = fixture.plan()
        assert plan["status"] == "closed_with_retained_artifacts", plan
        assert set(fixture.row(plan, "worktree")["retained_private_paths"]) == {".flightcheck/project.json", *ignored}
        assert {row["disposition"] for row in plan["artifacts"]} == {"retained_accepted"}
        assert fixture.apply(plan)["complete"] is True
        closed = fixture.release()["record"]
        assert closed["lifecycle"] == {"state": "closed", "disposition": "closed with retained artifacts"}
        assert closed["cleanup"]["operations"] == []
        assert note.read_bytes() == private_before
        assert all((fixture.source / path).read_bytes() == contents for path, contents in ignored.items())
        assert fixture.git(fixture.source, "symbolic-ref", "--short", "HEAD") == fixture.topic
        assert fixture.remote_tip() == fixture.head


def test_retention_scope_and_frozen_override():
    with fixture_instance(MaintenanceFixture) as fixture, fixture.maintenance(scoped=True, owned_child=True):
        inventory = fixture.maintenance_inventory()
        child = fixture.registry.get("fixture")["children"][0]
        cases = [inventory[:-1], inventory + [{"kind": "worktree", "identity": child["path"], "retain": True}]]
        for requested in cases:
            with pytest.raises(ValueError, match="owner maintenance scope"):
                fixture.life.register_cleanup(fixture.root, fixture.registry, "fixture", inventory=requested,
                                              reference=fixture.deferred["reference"])
            assert fixture.registry.get("fixture")["cleanup"]["inventory"] == []
            with pytest.raises(ValueError, match="disposition pending"):
                fixture.release()
            assert fixture.registry.get("fixture")["lifecycle"]["state"] == "active"
            assert fixture.remote_tip() == fixture.head
    with fixture_instance(MaintenanceFixture) as fixture, fixture.maintenance():
        inventory = fixture.maintenance_inventory()
        inventory[-1]["identity"] = "refs/heads/uncovered"
        with pytest.raises(ValueError, match="flight-owned branch|owner maintenance scope"):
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
        planned = fixture.plan()
        remote = fixture.row(planned, "remote_branch")
        original_git = fixture.life._git

        def refuse_push(root, *args, **kwargs):
            if args[0] == "push":
                return subprocess.CompletedProcess(args, 1, b"", b"Fixture provider refusal")
            return original_git(root, *args, **kwargs)

        with patch.object(fixture.life, "_git", side_effect=refuse_push):
            planned = fixture.apply(planned)
        assert planned["complete"] is False
        frozen = fixture.registry.get("fixture")["cleanup"]
        fixture.git(fixture.source, "push", "--quiet", "origin", fixture.merge + ":refs/heads/" + fixture.topic)
        retention = {"schema": 1, "authority": "owner", "reference": "Exact fallback for the advanced topic",
                     "allowed_reasons": {"unfinished_work": {"next_action": "Keep the new work", "responsible": "Fixture owner"}}}
        decision = {"schema": 1, "authority": "owner", "kind": "deferred-disposition", "flight": "fixture",
                    "reference": retention["reference"], "original_binding_sha256": planned["plan_sha256"],
                    "source_head": fixture.head, "retention": retention, "handoff": fixture.client_state["handoff"],
                    "artifacts": [{k: remote[k] for k in ("id", "identity", "endpoint", "expected_oid")}]}
        fixture.life.amend_owner(fixture.root, fixture.registry, "fixture", decision)
        after = fixture.plan()
        assert after["complete"] is True, after
        assert fixture.row(after, "remote_branch")["policy_reference"] == retention["reference"]
        assert fixture.row(after, "worktree")["policy_reference"] == fixture.deferred["reference"]
        current = fixture.registry.get("fixture")["cleanup"]
        for key in ("inventory", "registration", "grant_sha256", "frozen_binding", "operations"):
            assert current[key] == frozen[key]


def test_remote_retention_and_guarded_deletion():
    for grant, advance, merged in ((False, False, True), (True, True, True),
                                   (True, False, False), (True, False, True)):
        with fixture_instance(MaintenanceFixture) as fixture, fixture.maintenance():
            other = "refs/heads/unrelated"
            fixture.git(fixture.source, "push", "--quiet", "origin", fixture.head + ":" + other)
            fixture.install_retention(grant=grant)
            fixture.client_state["handoff"] = fixture.handoff()
            if not merged:
                fixture.set_remote_target(fixture.base)
            if advance:
                fixture.git(fixture.source, "push", "--quiet", "origin", fixture.merge + ":refs/heads/" + fixture.topic)
            original = fixture.remote_tip()
            if grant and merged and not advance:
                actual = fixture.delivery
                normalized_missing = {key: value for key, value in actual.items() if key != "head_ref"}
                provider_missing = dict(normalized_missing, base={"ref": "trunk", "repo": {"full_name": "fixture/repo"}},
                    head={"sha": fixture.head, "repo": {"full_name": "fixture/repo"}})
                for missing in (normalized_missing, provider_missing):
                    fixture.delivery = missing
                    missing_plan = fixture.plan()
                    assert fixture.row(missing_plan, "remote_branch").get("verification_blocked") is True
                    assert not fixture.apply(missing_plan)["complete"]
                    assert fixture.remote_tip() == original
                fixture.delivery = actual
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
    with fixture_instance(MaintenanceFixture) as fixture, fixture.maintenance():
        fixture.install_retention(grant=True)
        fixture.client_state["handoff"] = fixture.handoff()
        old = fixture.registry.get("fixture")
        old["cleanup"]["registration"].pop("require_remote_head_ref", None)
        saved_registry = type(fixture.registry)(fixture.area / "imported-legacy-registry")
        saved_registry.save(old, expected_revision=saved_registry.read()["revision"])
        fixture.registry = saved_registry
        fixture.delivery.pop("head_ref")
        legacy = fixture.plan()
        remote = fixture.row(legacy, "remote_branch")
        assert remote["state"] == "eligible"
        operation = "cleanup-" + fixture.life._hash({"plan": legacy["plan_sha256"], "artifact": remote["id"]})[:24]
        intent = {"event": "intent", "artifact_id": remote["id"], "operation_id": operation,
                  "expected_oid": fixture.head, "state": "started"}
        fixture.life._persist(saved_registry, "fixture", legacy["binding"], intent, legacy["delivery"])
        frozen = fixture.registry.get("fixture")["cleanup"]
        assert "head_ref" not in frozen["frozen_delivery"]
        assert "head_ref" not in frozen["frozen_binding"]["delivery"]
        assert frozen["operations"] == [intent]
        with patch.object(fixture.life, "_discover_delivery", side_effect=AssertionError("Reuse frozen delivery")):
            default = fixture.life.plan(fixture.root, saved_registry, "fixture", policy=fixture.policy,
                                        client_state=fixture.client_state)
        assert default["binding"] == frozen["frozen_binding"]
        fixture.delivery["head_ref"] = fixture.topic
        refreshed = fixture.plan()
        assert refreshed["binding"] == frozen["frozen_binding"]
        assert not refreshed["global_blockers"], refreshed
        assert fixture.row(refreshed, "remote_branch")["reason_code"] == "operation_unknown"
        assert fixture.apply(refreshed)["complete"] is False
        fixture.delivery["head_ref"] = "unrelated"
        conflicting = fixture.plan()
        assert fixture.row(conflicting, "remote_branch")["verification_blocked"] is True
        assert fixture.apply(conflicting)["complete"] is False
        assert fixture.remote_tip() == fixture.head
        assert fixture.registry.get("fixture")["cleanup"] == frozen


def test_readme_setup_and_named_issue_examples():
    readme = (PRODUCT / "README.md").read_text()
    get_started = readme.split("## Get started", 1)[1].split("## Guides", 1)[0]
    quickstart, skills = get_started.split("**Available skills**", 1)
    install_at = quickstart.index("pip install --index-url https://pypi.org/simple flightcheck")
    init_at = quickstart.index("flightcheck init .", install_at)
    verified = re.compile(r"`Setup verified\.?`").search(quickstart, init_at)
    assert verified is not None
    doctor_at = quickstart.index("flightcheck doctor .", verified.end())
    ready_at = quickstart.index("`ready_for_client_probe`", doctor_at)
    discovery = re.compile(r"check that `flightcheck` appears").search(quickstart, ready_at)
    assert discovery is not None
    assert "approve" in quickstart[init_at:verified.start()]
    assert "fresh" in quickstart[ready_at:discovery.start()].lower()
    assert "setup/README.md#troubleshooting" in skills
    for prefix in ("$", "/"):
        init_skill_at = quickstart.index(f"`{prefix}flightcheck-init`", ready_at)
        assert init_skill_at < discovery.start()
        issue_example = re.escape(f"`{prefix}flightcheck") + r" start #\d+`"
        assert re.search(issue_example, quickstart[discovery.end():], re.IGNORECASE)
        assert prefix + "flightcheck-card" in skills


def test_both_installations_detect_stale_guidance():
    with fixture_instance(Fixture) as fixture:
        source = fixture.source(PRODUCT, "reviewed-source")
        canonical = body(source / SKILL)
        assert "act as PM/Overseer" in canonical
        # Installation relocates documentation links while retaining the
        # entire PM ownership section, including its landing instructions.
        def opening(markdown):
            section = markdown.split("## Plan and implement", 1)[0]
            return re.sub(r"\[([^]\n]+)\]\([^)\n]+\)", r"[\1]", section)

        canonical_opening = opening(canonical)
        assert "## Own the flight" in canonical_opening
        assert "`lifecycle finish-landing`" in canonical_opening
        installed_bodies = {}
        for client, base in CLIENT_ROOTS.items():
            current_project = fixture.project(name=client)
            current = fixture.install(source, current_project, agent=client)
            assert current["status"] == "ready_for_client_probe"
            installed = base + "/flightcheck/SKILL.md"
            assert fixture.state(current_project)["files"][installed]["source"] == SKILL
            installed_path = current_project / installed
            installed_bodies[client] = body(installed_path)
            assert opening(installed_bodies[client]) == canonical_opening
            landing = re.search(r"\[landing continuation\]\(([^)]+)\)", installed_bodies[client])
            assert landing is not None
            local_guide = (installed_path.parent / landing[1]).resolve()
            assert local_guide == current_project / ".flightcheck/docs/flight-lifecycle.md"
            assert local_guide.is_file()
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
        stale_body = body(stale_project / CLIENT_ROOTS["claude"] / "flightcheck/SKILL.md")
        assert "## Own the flight" not in stale_body
        assert opening(stale_body) != canonical_opening
