"""Public card publication tests with real Git checkouts and read-only tracker fixtures."""
import copy
import importlib
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_link_metadata as metadata_fixtures

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "example/project"
CARD = "combined-pm"
STARTED = 150
QUEUED = 146
ROADMAP = 110
PARENT = 84


class WorkLinkPublicationTests(unittest.TestCase):
    def setUp(self):
        self.provider = metadata_fixtures.MetadataTests("test_publication")
        self.provider.setUp()
        self.addCleanup(self.provider.doCleanups)
        self.root = self.provider.root.resolve()
        self.project = self.provider.project.resolve()
        self.git(self.project, "branch", "-M", "main")
        (self.project / "product.txt").write_text("base\n")
        self.git(self.project, "add", ".")
        self.git(self.project, "commit", "-qm", "Original fixture product")
        self.base = self.git(self.project, "rev-parse", "HEAD")
        paths = [str(ROOT / "status-card"), str(ROOT / "workflow/scripts")]
        sys.path[:0] = paths
        self.addCleanup(lambda: [sys.path.remove(path) for path in paths])
        self.guard = importlib.import_module("checkout_guard")
        self.associations = importlib.import_module("flight_associations")
        self.config = importlib.import_module("project_config")
        self.sync = importlib.import_module("status_sync")
        self.maintainer = importlib.import_module("maintainer")
        self.progress = importlib.import_module("progress")
        state_dir = self.root / "private-state"
        state_dir.mkdir(mode=0o700)
        state = patch.dict(os.environ, FLIGHTCHECK_STATE_DIR=str(state_dir))
        state.start()
        self.addCleanup(state.stop)
        self.maintainer.state_dir(self.project)
        self.registry = self.guard.default_registry(self.project)
        self.policy = {"repository": REPOSITORY, "default_branch": "main", "protected_branches": ["main"],
                       "source": "isolated provider policy"}
        self.snap = self.root / "status.json"
        self.source = self.root / "card-details.json"
        self.workers = {}
        for issue in (STARTED, QUEUED, ROADMAP, PARENT, 99):
            self.provider.rows[f"repos/{REPOSITORY}/issues/{issue}"] = self.tracker_row(issue)
            self.provider.rows[f"repos/{REPOSITORY}/issues/{issue}/parent"] = {"error": "No parent issue found (HTTP 404)"}
        for pull in (151, 152):
            self.provider.rows[f"repos/{REPOSITORY}/pulls/{pull}"] = self.tracker_row(
                pull, route="pull", merged_at="2026-01-02T00:00:00Z")
        self.provider.save()

    def tracker_row(self, number, route="issues", **changes):
        return {"number": number, "html_url": f"https://github.com/{REPOSITORY}/{route}/{number}",
                "title": f"Tracker title {number}", "body": f"Tracker details {number}.", "state": "open",
                "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-02T00:00:00Z", **changes}

    def git(self, checkout, *args):
        return subprocess.run(["git", "-C", str(checkout), "-c", "user.name=Fixture",
                               "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null",
                               "-c", "commit.gpgsign=false", *args], check=True, capture_output=True,
                              text=True, timeout=15).stdout.strip()

    def worktree(self, branch):
        path = self.root / branch
        self.git(self.project, "worktree", "add", "--quiet", "-b", branch, str(path), self.base)
        return path

    def adopt(self, issue, name=None, child=None, roadmap=True, card=CARD, repository=REPOSITORY):
        name = name or f"execution-{issue}"
        path = self.worktree(name)
        children = [self.worktree(child)] if child else []
        settings = self.config.normalize(path, {
            "python": sys.executable, "evidence_dir": str(self.root / "evidence"),
            "policy_reference": "Confirmed fixture scope", "default_branch": "main",
            "checks": [{"name": "fixture", "command": ["true"], "phase": "cheap"}],
            "resources": {"roadmap_epic": self.link(ROADMAP)["url"]} if roadmap else {},
            "status_sync": {"mode": "disabled"},
        }, origin="setup")
        configuration = {"revision": self.config.revision(self.config.encoded(settings)), "values": settings}

        def row(checkout):
            return {"path": str(checkout), "branch": checkout.name, "commit": self.base,
                    "kind": "disposable-temporary", "management": "native"}

        record = {
            "schema": 1, "flight": name, "task": name, "card": card, "issues": [issue], "pull_requests": [],
            "repository": self.associations.repository_identity(path, repository),
            "client": {"name": "codex", "sessions": ["controller-session"]}, "configuration": configuration,
            "checkout": row(path), "children": [row(value) for value in children], "delivery": {"target": "main"},
            "lifecycle": {"state": "active", "disposition": "pending"}, "grants": {},
            "status_sync": {"work": [{"issue": issue, "role": "implementation", "scope": "full", "reference": "Fixture implementation scope"}]},
        }
        self.guard.adopt(path, self.registry, record, base=self.base, policy={**self.policy, "repository": repository},
                         client_observation={"client": "codex", "session": "controller-session", "available": True,
                                             "selection": "native", "capabilities": {}},
                         decision={"accepted": True, "authority": "owner", "reference": "Verified fixture scope",
                                   "dependent_flight": True})
        self.workers[name] = (path, children)
        return name

    def start(self, issue, name=None, *, checkout=None, kind="start"):
        name = name or f"execution-{issue}"
        return self.sync.synchronize(
            self.registry, name, {"kind": kind, "issues": [issue], "reference": "Actual scoped fixture work"},
            checkout=checkout or self.workers[name][0],
            verifier=lambda where, registry, record, event: self.guard.verify(
                where, registry, record["flight"], phase="check",
                policy={**self.policy, "repository": record["repository"]["id"]}),
        )

    def update_record(self, name, change):
        record = self.registry.get(name)
        change(record)
        self.registry.save(record, expected_revision=self.registry.read()["revision"])

    def link(self, number, kind="issue"):
        return {"kind": kind, "label": f"#{number}",
                "url": f"https://github.com/{REPOSITORY}/{'pull' if kind == 'pr' else 'issues'}/{number}"}

    def details(self, links=None):
        stages = {stage: "current" if stage == "Implement" else "pending" for stage in metadata_fixtures.STAGES}
        result = {"stages": stages, "check_plan": [], "checks_unavailable": "Isolated publication fixture.",
                  "links_unavailable": {"pr": "Fixture has no recorded delivery."}}
        if links is not None:
            result["links"] = links
        else:
            result["links_unavailable"]["issue"] = "Awaiting automatic Work Links."
        return result

    def publish(self, details, *, candidate="controller-head", checkout=None, card=CARD):
        self.source.write_text(json.dumps(details))
        result = subprocess.run([sys.executable, "-B", str(ROOT / "status-card/task_status.py"),
                                 "--file", str(self.snap), "--mode", "flight", "--task", card,
                                 "--title", "Fixture combined card", "--candidate", candidate,
                                 "--details", str(self.source)], cwd=checkout or self.project,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(self.snap.read_text())

    def layout(self, data):
        program = r"""
const fs = require('node:fs');
const {harness,snapshot} = require(process.argv[1]);
(async () => {
  const input = JSON.parse(fs.readFileSync(process.argv[4],'utf8'));
  const h = await harness(fs.readFileSync(process.argv[2],'utf8'),fs.readFileSync(process.argv[3],'utf8'), {task:input.task});
  await h.start(snapshot(input));
  function children(node) { return [node,...node.children.filter(n => typeof n !== 'string').flatMap(children)]; }
  const visible = children(h.byId('links')).filter(n => n.tagName === 'button').map(button => {
    button.dispatch('click');
    return {text:button.textContent,state:button.attributes['aria-label'].split(', ').pop(),
      details:h.byId('work-link-description').textContent,
      destination:h.byId('work-link-destination').children[0]?.href};
  });
  console.log(JSON.stringify({hidden:h.byId('links-panel').hidden, visible,
    notice:h.byId('receipt-status').textContent}));
})().catch(error => { console.error(error); process.exitCode=1; });
"""
        observed = self.root / "render-input.json"
        observed.write_text(json.dumps(data))
        result = subprocess.run(["node", "-e", program, str(ROOT / "tests/progress_dom.cjs"),
                                 str(ROOT / "status-card/task.js"), str(ROOT / "status-card/task.html"), str(observed)],
                                check=True, capture_output=True, text=True, timeout=15)
        return json.loads(result.stdout)

    def visible(self, data):
        return {row["destination"]: row["state"] for row in self.layout(data)["visible"]}

    def test_combined_first_publication(self):
        flight = self.adopt(STARTED)
        self.adopt(QUEUED)
        self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}/parent"] = self.tracker_row(PARENT)
        self.provider.save()
        self.start(STARTED)
        result = self.publish(self.details([self.link(STARTED), self.link(QUEUED)]))
        self.assertTrue(result["completeness"]["ready"])
        self.assertNotEqual(result["task"], flight)
        by_url = {row["url"]: row for row in result["links"]}
        for issue in (STARTED, QUEUED):
            self.assertTrue(by_url[self.link(issue)["url"]]["metadata"]["ready"])
            self.assertEqual(by_url[self.link(issue)["url"]]["description"], f"Tracker details {issue}.")
        self.assertEqual(self.visible(result), {self.link(STARTED)["url"]: "active", self.link(PARENT)["url"]: "active",
                                                self.link(ROADMAP)["url"]: "active"})
        self.assertEqual(by_url[self.link(STARTED)["url"]]["flight"], flight)
        self.assertFalse(any(row[4] != "GET" for row in self.provider.calls()))

    def test_single_issue_automatic_start(self):
        flight = self.adopt(STARTED, roadmap=False, card="single-flight")
        self.start(STARTED)
        data = self.publish(self.details(), card="single-flight", checkout=self.workers[flight][0])
        self.assertTrue(data["completeness"]["ready"])
        self.assertEqual(self.visible(data), {self.link(STARTED)["url"]: "active"})
        self.assertEqual(data["links"][0]["flight"], flight)

    def test_resume_candidate_and_child_checkout(self):
        flight = self.adopt(STARTED, child="editing-child", roadmap=False)
        self.adopt(QUEUED, roadmap=False)
        main, (child,) = self.workers[flight]
        self.start(STARTED, checkout=child)
        details = self.details([self.link(STARTED), self.link(QUEUED)])
        before = self.publish(details)
        (child / "product.txt").write_text("edited by child\n")
        self.start(STARTED, checkout=child, kind="resume")
        stale = copy.deepcopy(details)
        stale["links"][1].update(flight=flight, work_status={"state": "active", "basis": "started",
                                "candidate": before["candidate"], "observed_at": "2026-01-01T00:00:00Z"})
        stale["links"].append({**self.link(STARTED), "url": "https://github.com/other/project/issues/150",
                               "flight": flight})
        after = self.publish(stale, candidate="controller-head-two", checkout=child)
        self.assertEqual(after["candidate"], "controller-head-two")
        self.assertEqual(self.visible(before), {self.link(STARTED)["url"]: "active"})
        self.assertEqual(self.visible(after), self.visible(before))
        self.assertEqual(after["tracked_flights"][flight]["candidate"], self.maintainer.candidate(main))
        moved = self.root / "moved-execution"
        self.git(self.project, "worktree", "move", str(main), str(moved))
        self.guard.reconcile(self.registry, flight, moved, "Verified move and controller handoff",
                             previous_path=main, session="resumed-controller", policy=self.policy)
        (moved / "product.txt").write_text("different main candidate\n")
        latest = self.publish(stale, candidate="controller-head-three", checkout=moved)
        self.assertEqual(self.visible(latest), self.visible(before))
        self.assertNotEqual(latest["tracked_flights"][flight]["candidate"], after["tracked_flights"][flight]["candidate"])
        self.assertEqual(latest["tracked_flights"][flight]["candidate"], self.maintainer.candidate(moved))
        self.assertFalse(latest.get("work_links_notice"))

    def test_qualification_transitions(self):
        a = self.adopt(STARTED, roadmap=False)
        b = self.adopt(QUEUED, roadmap=False)
        self.provider.rows[f"repos/{REPOSITORY}/issues/{QUEUED}"]["state"] = "closed"
        self.provider.save()
        queued = {**self.link(QUEUED), "flight": b}
        details = self.details([self.link(STARTED), queued])
        queued_head = self.maintainer.candidate(self.workers[b][0])
        details["tracked_flights"] = {b: {"candidate": queued_head, "stage_candidate": queued_head, "stage": "Implement"}}
        self.assertTrue(self.layout(self.publish(details))["hidden"])
        self.update_record(b, lambda record: record["pull_requests"].append(152))
        subtask = {self.link(152, "pr")["url"]: "completed"}
        self.assertEqual(self.visible(self.publish(details)), subtask)
        self.start(STARTED)
        active_a = {self.link(STARTED)["url"]: "active"}
        active_b = {self.link(QUEUED)["url"]: "active"}
        self.assertEqual(self.visible(self.publish(details)), {**subtask, **active_a})
        self.start(QUEUED)
        self.assertEqual(self.visible(self.publish(details)), {**subtask, **active_a, **active_b})
        self.provider.rows[f"repos/{REPOSITORY}/pulls/151"].pop("merged_at")
        self.provider.save()
        self.finish(STARTED, a)
        self.assertEqual(self.visible(self.publish(details)), {**subtask, **active_b, self.link(STARTED)["url"]: "completed"})

    def finish(self, issue, flight, *, tracker_open=False):
        def integrated(record):
            record["pull_requests"] = [151]
            record["lifecycle"] = {"state": "closed", "disposition": "closed—cleanup complete"}
        self.update_record(flight, integrated)
        event = {"kind": "accepted_completion", "issues": [issue],
                 "reference": "Fixture independently accepted scope and disposition",
                 "completion": {"accepted": True, "full_scope": True, "reference": "Fixture accepted full issue"}}
        endpoint = f"repos/{REPOSITORY}/issues/{issue}"
        self.provider.rows[endpoint].update(state="open" if tracker_open else "closed",
                                            state_reason=None if tracker_open else "completed")
        self.provider.save()
        def read_issue(route, *args, **kwargs):
            self.assertEqual(route, endpoint)
            return self.provider.rows[route]
        with patch.object(self.guard, "_gh", side_effect=read_issue):
            self.sync.synchronize(self.registry, flight, event, checkout=self.project,
                                  verifier=lambda *args: {"status": "verified", "closed": True})

    def test_verified_epic_roles(self):
        flight = self.adopt(STARTED)
        self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}/parent"] = self.tracker_row(PARENT)
        self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}"]["body"] = "Unconfirmed cross-reference #99."
        self.provider.save()
        self.start(STARTED)
        details = self.details([self.link(STARTED), self.link(99, "epic")])
        first = self.publish(details)
        self.assertEqual(self.visible(first), {self.link(STARTED)["url"]: "active", self.link(PARENT)["url"]: "active",
                                               self.link(ROADMAP)["url"]: "active"})
        roles = {row["label"]: row["epic_role"] for row in first["links"] if row.get("epic_role")}
        self.assertEqual(roles["#84"], "implementation_parent")
        self.assertEqual(roles["#110"], "roadmap_context")
        self.finish(STARTED, flight)
        last = self.publish(details)
        self.assertEqual(self.visible(last), {self.link(STARTED)["url"]: "completed", self.link(151, "pr")["url"]: "completed",
                                              self.link(PARENT)["url"]: "active", self.link(ROADMAP)["url"]: "active"})
        self.assertEqual({row["label"]: row["epic_role"] for row in last["links"] if row.get("epic_role")}, roles)
        self.assertEqual(self.registry.get(flight)["issues"], [STARTED])
        self.assertFalse(any(row[4] != "GET" for row in self.provider.calls()))

    def monitor_fixture(self, details, *, checkout=None, via_reply=False, seed=None):
        checkout = checkout or self.project
        directory = self.root / "maintainer-card"
        directory.mkdir(mode=0o700)
        state = self.maintainer.state_dir(checkout)
        if seed is not None:
            self.snap = directory / "status.json"
            self.publish(seed, candidate=self.maintainer.candidate(checkout), checkout=checkout)
        if details is not None:
            self.source.write_text(json.dumps(details))
        args = SimpleNamespace(task=CARD, title="Combined PM", summary="Fixture progress",
                               details=self.source if details is not None else None,
                               verdict=None, verdict_candidate=None, session=None)
        with patch.object(self.maintainer, "task_dir", return_value=directory), patch.object(self.progress, "start_monitor"):
            if via_reply:
                # Codex and Claude use the same portable reply prepare entry.
                from reply import prepare
                args.execution = "local"
                args.user_url = None
                result = prepare(checkout, state, args)
                endpoint = self.maintainer.read_json(directory / "endpoint.json")
                if endpoint.get("pid"):
                    self.addCleanup(self.stop_listener, endpoint["pid"])
                self.assertEqual(result["publication"], "verified")
            else:
                with patch.object(self.maintainer, "start_listener", return_value={"port": 31337}), \
                     patch.object(self.maintainer, "prepared_card_url", return_value=None):
                    self.maintainer.show_card(checkout, state, args)
        config = self.maintainer.read_json(directory / "monitor.json")
        return directory, config["token"], self.progress.LinkPreparation()

    @staticmethod
    def stop_listener(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    def heartbeat(self, directory, token, metadata):
        self.assertTrue(self.progress.monitor_step(directory, token, now=time.time(), probe=False, metadata=metadata))
        if getattr(metadata, "thread", None) is not None:
            metadata.thread.join(timeout=10)
        return self.progress.snapshot(directory, CARD)

    @staticmethod
    def item(data, number):
        return next(row for row in data["links"] if row["kind"] == "issue" and row["label"] == f"#{number}")

    def age_metadata(self, directory, number):
        for path in (directory / "link-metadata").glob("item-*.json"):
            entry = json.loads(path.read_text())
            if entry.get("identity", {}).get("number") == number:
                entry["observed_at"] = 1
                path.write_text(json.dumps(entry))

    def test_transport_loss_and_recovery(self):
        self.adopt(STARTED, roadmap=False)
        self.adopt(QUEUED, roadmap=False)
        self.start(STARTED)
        self.start(QUEUED)
        # Warm the negative parent observation before the combined card after
        # its resume. The actual test starts from both details loaded with B queued.
        details = self.details([self.link(STARTED), self.link(QUEUED)])
        directory, token, metadata = self.monitor_fixture(details)
        self.update_record(f"execution-{QUEUED}", lambda record: record["status_sync"].get("card_work", {}).pop(str(QUEUED), None))
        initial = [self.heartbeat(directory, token, metadata) for _ in range(3)][-1]
        active_a = {self.link(STARTED)["url"]: "active"}
        active_b = {self.link(QUEUED)["url"]: "active"}
        self.assertEqual(self.visible(initial), active_a)
        self.assertTrue(self.item(initial, QUEUED)["metadata"]["ready"])
        self.assertTrue(any("parent" in path.name for path in (directory / "link-metadata").glob("parent-*.json")))
        source = self.source.read_bytes()
        self.provider.rows[f"repos/{REPOSITORY}/issues/{QUEUED}"] = {"error": "HTTP 503"}
        self.provider.save()
        self.age_metadata(directory, QUEUED)
        outage = [self.heartbeat(directory, token, metadata) for _ in range(4)][-1]
        self.assertEqual(self.visible(outage), active_a)
        self.assertEqual(self.item(outage, QUEUED)["metadata"]["state"], "stale")
        self.assertEqual(self.item(outage, QUEUED)["description"], "Tracker details 146.")
        self.provider.rows[f"repos/{REPOSITORY}/issues/{QUEUED}"] = self.tracker_row(
            QUEUED, body="Recovered current details.", updated_at="2026-02-01T00:00:00Z")
        self.provider.save()
        self.start(QUEUED)
        observations = [self.heartbeat(directory, token, metadata) for _ in range(6)]
        self.assertEqual(self.source.read_bytes(), source)
        for publication in observations:
            has_recovered_details = self.item(publication, QUEUED).get("description") == "Recovered current details."
            has_active_issue = self.visible(publication) == {**active_a, **active_b}
            self.assertEqual(has_recovered_details, has_active_issue)
        latest = observations[-1]
        self.assertEqual(self.visible(latest), {**active_a, **active_b})
        self.assertTrue(self.item(latest, QUEUED)["metadata"]["ready"])

    def test_late_independent_checkout_result(self):
        from link_metadata import prepare_publication
        flight = self.adopt(STARTED, child="editing-child", roadmap=False)
        self.adopt(STARTED, name="other-execution", card="different-card", roadmap=False)
        foreign = self.adopt(STARTED, name="foreign-execution", roadmap=False, repository="other/project")
        self.start(STARTED)
        self.start(STARTED, "other-execution")
        self.start(STARTED, foreign)
        main, (child,) = self.workers[flight]
        raw = self.details([self.link(STARTED)])
        directory, token, metadata = self.monitor_fixture(raw)
        first = self.progress.snapshot(directory, CARD)
        candidate = first["candidate"]

        def prepare():
            return prepare_publication(directory / "status.json",
                                       {"mode": "flight", "task": CARD, "candidate": candidate}, raw, self.project,
                                       before=self.progress.snapshot(directory, CARD))

        class Delayed:
            key = "fixture-held"
            def __init__(self, batch):
                self.batch = batch
            def poll(self, *args, **kwargs):
                return self.batch

        held = prepare()
        (main / "product.txt").write_text("current execution changes independently\n")
        current = [self.heartbeat(directory, token, metadata) for _ in range(3)][-1]
        self.assertEqual(current["candidate"], candidate)
        new_head = self.maintainer.candidate(main)
        self.assertEqual(current["tracked_flights"][flight]["candidate"], new_head)
        self.assertEqual(self.item(current, STARTED)["flight"], flight)
        delayed = self.heartbeat(directory, token, Delayed(held))
        self.assertEqual(delayed["tracked_flights"][flight]["candidate"], new_head)
        current_batch = prepare()
        self.git(child, "checkout", "-qb", "unrecorded-child")
        rejected = self.heartbeat(directory, token, Delayed(current_batch))
        self.assertEqual(rejected["tracked_flights"][flight]["candidate"], new_head)
        current = [self.heartbeat(directory, token, metadata) for _ in range(4)][-1]
        self.assertTrue(self.layout(current)["hidden"])
        self.assertIn("association", self.layout(current)["notice"].lower())

    def test_legacy_and_unresolved_association(self):
        details = self.details([self.link(STARTED)])
        self.assertTrue(self.layout(self.publish(details))["hidden"])
        flight = self.adopt(STARTED, roadmap=False)
        other = self.adopt(STARTED, name="another-owner", roadmap=False)
        self.start(STARTED, flight)
        self.start(STARTED, other)
        scoped = self.details([self.link(STARTED)])
        full_checkout = self.workers[flight][0]
        scoped["checkout_binding"] = {"registry": str(self.registry.directory), "flight": flight}
        directory, token, metadata = self.monitor_fixture(scoped, checkout=full_checkout, via_reply=True)
        ambiguous = self.progress.snapshot(directory, CARD)
        rendered = self.layout(ambiguous)
        self.assertTrue(rendered["hidden"])
        self.assertIn("association", rendered["notice"].lower())
        self.update_record(other, lambda record: record.update(card="different-card"))
        observed = [self.heartbeat(directory, token, metadata) for _ in range(3)]
        expected = {self.link(STARTED)["url"]: "active"}
        for publication in observed:
            if self.visible(publication):
                self.assertEqual(self.visible(publication), expected)
                self.assertNotIn("association", self.layout(publication)["notice"].lower())
        self.assertEqual(self.visible(observed[-1]), expected)
        self.assertFalse(observed[-1].get("work_links_notice"))

    def test_acceptance_event_survives_late_tracker_closure(self):
        a = self.adopt(STARTED, roadmap=False)
        self.adopt(QUEUED, roadmap=False)
        self.start(STARTED)
        details = self.details([self.link(STARTED), self.link(QUEUED)])
        previously_active = self.publish(details)
        self.assertEqual(self.visible(previously_active), {self.link(STARTED)["url"]: "active"})
        self.provider.rows[f"repos/{REPOSITORY}/pulls/151"].pop("merged_at")
        self.provider.save()
        self.finish(STARTED, a, tracker_open=True)
        self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}"].update(state="closed", state_reason="completed")
        self.provider.rows[f"repos/{REPOSITORY}/issues/{QUEUED}"].update(state="closed", state_reason="completed")
        self.provider.save()
        self.age_metadata(self.root, STARTED)
        self.age_metadata(self.root, QUEUED)
        after = self.publish(details, candidate="after-tracker-closure")
        self.assertEqual(self.visible(after), {self.link(STARTED)["url"]: "completed"})
        self.assertEqual(self.item(after, STARTED)["metadata"]["provider_state"], "closed")
        self.assertEqual(self.item(after, QUEUED)["metadata"]["provider_state"], "closed")
        self.assertFalse(any(row[4] != "GET" for row in self.provider.calls()))

    def test_registry_write_during_validation_rejects_publication(self):
        from link_metadata import prepare_publication
        from task_status import publish
        import work_links
        a = self.adopt(STARTED, roadmap=False)
        self.start(STARTED)
        details = self.details([self.link(STARTED)])
        directory, token, metadata = self.monitor_fixture(details)
        snapshot = self.progress.snapshot(directory, CARD)
        data = {"mode": "flight", "task": CARD, "candidate": snapshot["candidate"], "title": "Fixture"}
        path = directory / "status.json"
        revalidate = work_links.checkouts_current

        def reassign(observations):
            self.update_record(a, lambda record: record.update(card="reassigned-card"))
            return revalidate(observations)

        with patch.object(work_links, "checkouts_current", side_effect=reassign):
            with self.assertRaisesRegex(ValueError, "associations changed"):
                publish(path, data, details, project=self.project)
        self.assertEqual(self.progress.snapshot(directory, CARD), snapshot)
        self.update_record(a, lambda record: record.update(card=CARD))
        held = prepare_publication(path, data, details, self.project, before=snapshot)

        class Held:
            key = "before-registry-write"
            def poll(self, *args, **kwargs):
                return held

        with patch.object(work_links, "checkouts_current", side_effect=reassign):
            updated = self.heartbeat(directory, token, Held())
        self.assertEqual(updated["tracked_flights"], snapshot["tracked_flights"])
        observations = [self.heartbeat(directory, token, metadata) for _ in range(4)]
        self.assertTrue(self.layout(observations[-1])["hidden"])
        self.assertNotIn(a, observations[-1]["tracked_flights"])

    def test_candidate_waits_for_matching_details_source(self):
        from link_metadata import prepare_publication
        a = self.adopt(STARTED, roadmap=False)
        self.start(STARTED)
        source_one = self.details([self.link(STARTED)])
        directory, token, metadata = self.monitor_fixture(source_one)
        old = self.progress.snapshot(directory, CARD)
        (self.project / "product.txt").write_text("changed controller candidate\n")
        candidate = self.maintainer.candidate(self.project)
        held = prepare_publication(directory / "status.json",
                {"mode": "flight", "task": CARD, "candidate": candidate}, source_one, self.project, before=old)
        source_two = self.details([self.link(STARTED), self.link(99)])

        class ReplacedSource:
            key = "prepared-before-source-change"
            def poll(_, *args, **kwargs):
                self.source.write_text(json.dumps(source_two))
                return held

        mixed = self.heartbeat(directory, token, ReplacedSource())
        self.assertEqual(mixed["candidate"], old["candidate"])
        self.assertEqual(self.visible(mixed), {self.link(STARTED)["url"]: "active"})
        observations = [self.heartbeat(directory, token, metadata) for _ in range(5)]
        current = [data for data in observations if data["candidate"] == candidate]
        self.assertTrue(current)
        for publication in current:
            self.assertEqual(self.item(publication, 99)["description"], "Tracker details 99.")
            self.assertEqual(self.visible(publication), {self.link(STARTED)["url"]: "active"})
            self.assertIn(a, publication["tracked_flights"])

    def test_source_replacement_during_checkout_revalidation(self):
        from link_metadata import prepare_publication
        import work_links
        flight = self.adopt(STARTED, roadmap=False)
        self.start(STARTED)
        execution_candidate = self.maintainer.candidate(self.workers[flight][0])
        source_one = self.details([self.link(STARTED)])
        source_one["tracked_flights"] = {
            flight: {"candidate": execution_candidate, "stage_candidate": execution_candidate, "stage": "Implement"},
        }
        directory, token, metadata = self.monitor_fixture(source_one)
        prior = self.progress.snapshot(directory, CARD)
        (self.project / "product.txt").write_text("new controller candidate\n")
        candidate = self.maintainer.candidate(self.project)
        held = prepare_publication(directory / "status.json",
                {"mode": "flight", "task": CARD, "candidate": candidate}, source_one, self.project, before=prior)
        source_two = copy.deepcopy(source_one)
        source_two["links"].append(self.link(99))
        source_two["tracked_flights"][flight]["stage"] = "Authoritative Gates"
        revalidate = work_links.checkouts_current
        publish = self.progress.publish_locked
        publications = []

        class Held:
            key = "prepared-before-checkout-revalidation"
            def poll(self, *args, **kwargs):
                return held

        def replace_source(observations):
            self.maintainer.write_json(self.source, source_two)
            return revalidate(observations)

        def observe_publication(*args, **kwargs):
            publish(*args, **kwargs)
            publications.append(self.progress.snapshot(directory, CARD))

        with patch.object(self.progress, "publish_locked", side_effect=observe_publication):
            with patch.object(work_links, "checkouts_current", side_effect=replace_source) as replaced:
                observed = self.heartbeat(directory, token, Held())
            replaced.assert_called_once()
            self.assertEqual(observed["candidate"], prior["candidate"])
            self.assertEqual(observed["tracked_flights"][flight]["stage"], "Implement")
            for _ in range(5):
                self.heartbeat(directory, token, metadata)
        current = [data for data in publications if data["candidate"] == candidate]
        self.assertTrue(current)
        for publication in current:
            self.assertEqual(self.item(publication, 99)["description"], "Tracker details 99.")
            self.assertEqual(publication["tracked_flights"][flight]["stage"], "Authoritative Gates")
            self.assertEqual(self.visible(publication), {self.link(STARTED)["url"]: "active"})

    def test_maintainer_rejects_stale_association_source(self):
        import work_links
        flight = self.adopt(STARTED, roadmap=False)
        self.start(STARTED)
        candidate = self.maintainer.candidate(self.workers[flight][0])
        first = self.details([self.link(STARTED), self.link(QUEUED)])
        first["tracked_flights"] = {
            flight: {"candidate": candidate, "stage_candidate": candidate, "stage": "Implement"},
        }
        directory, token, metadata = self.monitor_fixture(first, via_reply=True)
        before = self.progress.snapshot(directory, CARD)
        self.assertEqual(before["tracked_flights"][flight]["stage"], "Implement")
        replacement = copy.deepcopy(first)
        replacement["tracked_flights"][flight]["stage"] = "Independent Code Review"
        args = SimpleNamespace(task=CARD, title=None, summary=None, details=self.source, session=None,
                               verdict=None, verdict_candidate=None)
        state = self.maintainer.state_dir(self.project)
        revalidate = work_links.checkouts_current
        recover = self.progress.recover_listener
        later = copy.deepcopy(replacement)
        later["stages"].update({"Implement": "completed", "Cheap Tests": "current"})

        def replace_source(observations):
            self.maintainer.write_json(self.source, replacement)
            return revalidate(observations)

        def replace_after_publication(*args, **kwargs):
            self.maintainer.write_json(self.source, later)
            return recover(*args, **kwargs)

        with patch.object(self.maintainer, "task_dir", return_value=directory), patch.object(self.progress, "start_monitor"):
            with patch.object(work_links, "checkouts_current", side_effect=replace_source) as replaced:
                with self.assertRaisesRegex(ValueError, "source changed"):
                    self.maintainer.show_card(self.project, state, args)
            replaced.assert_called_once()
            self.assertEqual(self.progress.snapshot(directory, CARD), before)
            with patch.object(self.progress, "recover_listener", side_effect=replace_after_publication):
                self.maintainer.show_card(self.project, state, args)
        after = self.progress.snapshot(directory, CARD)
        self.assertEqual(after["tracked_flights"][flight]["stage"], "Independent Code Review")
        self.assertEqual(self.visible(after), {self.link(STARTED)["url"]: "active"})
        observed = self.heartbeat(directory, token, metadata)
        self.assertEqual(observed["stages"]["Cheap Tests"], "current")

    def test_registry_backed_heartbeat_without_details_source(self):
        started = self.adopt(STARTED, roadmap=False)
        queued = self.adopt(QUEUED, roadmap=False)
        self.start(STARTED)
        seed = self.details([self.link(STARTED), self.link(QUEUED)])
        directory, token, metadata = self.monitor_fixture(None, via_reply=True, seed=seed)
        registration = self.maintainer.read_json(directory / "monitor.json")
        self.assertNotIn("details_source", registration)
        before = self.progress.snapshot(directory, CARD)
        self.assertTrue(before["completeness"]["ready"])
        self.assertEqual(self.visible(before), {self.link(STARTED)["url"]: "active"})
        self.assertEqual(self.item(before, QUEUED)["description"], "Tracker details 146.")
        (self.project / "product.txt").write_text("controller changes candidate without a details source\n")
        candidate = self.maintainer.candidate(self.project)
        self.start(QUEUED)
        publications = [self.heartbeat(directory, token, metadata) for _ in range(5)]
        current = [data for data in publications if data["candidate"] == candidate]
        self.assertTrue(current, "Heartbeat must advance the candidate without a details file")
        expected = {self.link(STARTED)["url"]: "active", self.link(QUEUED)["url"]: "active"}
        for publication in current:
            self.assertTrue(publication["completeness"]["ready"])
            self.assertEqual(set(publication["tracked_flights"]), {started, queued})
            self.assertEqual(self.visible(publication), expected)
