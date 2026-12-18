"""Public card publication tests with real Git checkouts and read-only tracker fixtures."""
import copy
from contextlib import contextmanager
import fcntl
import hashlib
import importlib
import json
import os
import shutil
import signal
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import threading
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
        self.provider.rows[f"repos/{REPOSITORY}/pulls/153"] = self.tracker_row(153, route="pull")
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

    def adopt(self, issue, name=None, child=None, roadmap=True, card=CARD, repository=REPOSITORY, checkout_name=None):
        name = name or f"execution-{issue}"
        path = self.worktree(checkout_name or name)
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
        details = self.details([self.link(STARTED), queued, self.link(153, "pr")])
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
        both = self.publish(details)
        self.assertEqual(self.visible(both), {**subtask, **active_a, **active_b})
        delivery, remote = self.integrate(a)
        delivery_pr = {self.link(151, "pr")["url"]: "completed"}
        merged_only = self.publish(details)
        self.assertEqual(self.visible(merged_only), {**subtask, **delivery_pr, **active_a, **active_b})
        self.release_fixture(a, delivery)

        actual = self.provider.rows[f"repos/{REPOSITORY}/pulls/151"]
        actual["merge_commit_sha"] = delivery["head"]
        rejected = self.accept_delivered(STARTED, a, remote)
        self.assertEqual(rejected.get("work_observation"), "unverified")
        self.assertNotEqual(self.registry.get(a)["status_sync"]["card_work"][str(STARTED)]["state"], "accepted")
        invalid_delivery = self.publish(details)
        self.assertNotEqual(self.visible(invalid_delivery).get(self.link(STARTED)["url"]), "completed")

        actual["merge_commit_sha"] = delivery["merge_commit"]
        result = self.accept_delivered(STARTED, a, remote)
        self.assertEqual(result["state"], "disabled")
        self.assertNotIn("work_observation", result)
        expected = {**subtask, **delivery_pr, **active_b, self.link(STARTED)["url"]: "completed"}
        accepted_open = self.publish(details)
        self.assertEqual(self.visible(accepted_open), expected)
        self.assertEqual(self.item(accepted_open, STARTED)["metadata"]["provider_state"], "open")
        unmerged = next(row for row in accepted_open["links"] if row["url"] == self.link(153, "pr")["url"])
        self.assertTrue(unmerged["metadata"]["ready"])
        self.assertEqual(unmerged["metadata"]["provider_state"], "open")
        self.assertEqual(unmerged["work_status"]["state"], "pending")

        self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}"].update(state="closed", state_reason="completed")
        self.provider.save()
        self.age_metadata(self.root, STARTED)
        accepted_closed = self.publish(details)
        self.assertEqual(self.visible(accepted_closed), expected)
        self.assertEqual(self.item(accepted_closed, STARTED)["metadata"]["provider_state"], "closed")
        self.retain_observations("work-links-completion-transitions.json", {
            "both_started": both, "merged_only": merged_only, "invalid_delivery": invalid_delivery,
            "invalid_delivery_event": rejected, "accepted_before_tracker_closure": accepted_open,
            "accepted_after_tracker_closure": accepted_closed,
        })

    def integrate(self, flight):
        worker = self.workers[flight][0]
        (worker / "accepted.txt").write_text("integrated fixture delivery\n")
        self.git(worker, "add", "accepted.txt")
        self.git(worker, "commit", "-qm", "Accepted fixture delivery")
        head = self.git(worker, "rev-parse", "HEAD")
        self.git(self.project, "merge", "--no-ff", "-qm", "Integrated fixture delivery", flight)
        merge = self.git(self.project, "rev-parse", "HEAD")
        remote = self.root / "delivery-fixture.git"
        self.git(self.project, "init", "-q", "--bare", str(remote))
        self.git(self.project, "push", "-q", str(remote), "refs/heads/main:refs/heads/main")
        repository = {"full_name": REPOSITORY}
        self.provider.rows[f"repos/{REPOSITORY}/pulls/151"].update(
            merged=True, state="closed", merge_commit_sha=merge,
            base={"ref": "main", "repo": repository}, head={"sha": head, "repo": repository})
        self.provider.save()
        self.update_record(flight, lambda record: record.update(pull_requests=[151]))
        delivery = {"repository": REPOSITORY, "source_base": self.base, "head": head,
                    "merge_commit": merge, "merged": True, "target": "main", "pull_request": 151}
        return delivery, remote

    def release_fixture(self, flight, delivery):
        def released(record):
            record["pull_requests"] = [151]
            record["lifecycle"] = {"state": "closed", "disposition": "closed—cleanup complete"}
            record["cleanup"] = {"protocol": "required-v1", "inventory": [], "operations": [], "state": "closed",
                                 "frozen_binding": {"source_head": delivery["head"]}, "frozen_delivery": delivery,
                                 "closure": {"complete": True, "cleanup_complete": True, "blockers": [], "artifacts": []}}
        self.update_record(flight, released)
        worker = self.workers[flight][0]
        self.git(self.project, "worktree", "remove", str(worker))
        self.assertFalse(worker.exists())

    def accept_delivered(self, issue, flight, remote):
        event = {"kind": "accepted_completion", "issues": [issue],
                 "reference": "Fixture independently accepted scope and disposition",
                 "completion": {"accepted": True, "full_scope": True, "reference": "Fixture accepted full issue"}}
        lifecycle = importlib.import_module("flight_lifecycle")
        advertised = lifecycle._advertised

        def fixture_provider_read(route, *args, **kwargs):
            self.assertIn(route, (f"repos/{REPOSITORY}/pulls/151", f"repos/{REPOSITORY}/issues/{issue}"))
            return self.provider.rows[route]

        def fixture_target(checkout, endpoint, ref):
            self.assertEqual(endpoint, f"https://github.com/{REPOSITORY}.git")
            return advertised(checkout, str(remote), ref)

        with patch.object(self.guard, "_gh", side_effect=fixture_provider_read), \
                patch.object(lifecycle, "_advertised", side_effect=fixture_target):
            return self.sync.synchronize(self.registry, flight, event, checkout=self.project)

    def finish(self, issue, flight):
        delivery, remote = self.integrate(flight)
        self.release_fixture(flight, delivery)
        self.provider.rows[f"repos/{REPOSITORY}/issues/{issue}"].update(state="closed", state_reason="completed")
        self.provider.save()
        return self.accept_delivered(issue, flight, remote)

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

    @contextmanager
    def publications(self, directory):
        publish = self.progress.publish_locked
        observed = []

        def record(*args, **kwargs):
            publish(*args, **kwargs)
            observed.append(self.progress.snapshot(directory, CARD))

        with patch.object(self.progress, "publish_locked", side_effect=record), \
                patch.object(self.maintainer, "publish_locked", side_effect=record):
            yield observed

    @staticmethod
    def retain_observations(name, observations):
        directory = os.environ.get("FLIGHTCHECK_REPORT_DIR")
        if directory:
            (Path(directory) / name).write_text(json.dumps(observations, indent=2) + "\n")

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
        with self.publications(directory) as outage:
            for _ in range(4):
                latest = self.heartbeat(directory, token, metadata)
        self.assertTrue(outage)
        for observation in outage:
            self.assertEqual(self.visible(observation), active_a)
            self.assertEqual(self.item(observation, STARTED)["description"], "Tracker details 150.")
            self.assertEqual(self.item(observation, QUEUED)["description"], "Tracker details 146.")
        self.assertEqual(self.item(latest, QUEUED)["metadata"]["state"], "stale")
        self.provider.rows[f"repos/{REPOSITORY}/issues/{QUEUED}"] = self.tracker_row(
            QUEUED, body="Recovered current details.", updated_at="2026-02-01T00:00:00Z")
        self.provider.save()
        self.start(QUEUED)
        with self.publications(directory) as recovery:
            for _ in range(6):
                latest = self.heartbeat(directory, token, metadata)
        self.assertEqual(self.source.read_bytes(), source)
        self.assertTrue(recovery)
        for publication in recovery:
            visible = self.visible(publication)
            self.assertEqual(visible.get(self.link(STARTED)["url"]), "active")
            self.assertEqual(self.item(publication, STARTED)["description"], "Tracker details 150.")
            has_recovered_details = self.item(publication, QUEUED).get("description") == "Recovered current details."
            has_active_issue = visible.get(self.link(QUEUED)["url"]) == "active"
            self.assertEqual(has_recovered_details, has_active_issue)
        self.assertEqual(self.visible(latest), {**active_a, **active_b})
        self.assertTrue(self.item(latest, QUEUED)["metadata"]["ready"])
        self.retain_observations("work-links-outage-publications.json", {
            "initial": initial, "outage": outage, "recovery": recovery,
        })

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
        delivery, remote = self.integrate(a)
        self.release_fixture(a, delivery)
        result = self.accept_delivered(STARTED, a, remote)
        self.assertNotIn("work_observation", result)
        delivery_pr = self.link(151, "pr")["url"]
        expected = {self.link(STARTED)["url"]: "completed", delivery_pr: "completed"}
        preclosure = self.publish(details, candidate="before-tracker-closure")
        self.assertEqual(self.visible(preclosure), expected)
        self.assertEqual(self.item(preclosure, STARTED)["metadata"]["provider_state"], "open")
        self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}"].update(state="closed", state_reason="completed")
        self.provider.rows[f"repos/{REPOSITORY}/issues/{QUEUED}"].update(state="closed", state_reason="completed")
        self.provider.save()
        self.age_metadata(self.root, STARTED)
        self.age_metadata(self.root, QUEUED)
        after = self.publish(details, candidate="after-tracker-closure")
        self.assertEqual(self.visible(after), expected)
        self.assertEqual(self.item(after, STARTED)["metadata"]["provider_state"], "closed")
        self.assertEqual(self.item(after, QUEUED)["metadata"]["provider_state"], "closed")
        self.assertFalse(any(row[4] != "GET" for row in self.provider.calls()))
        self.retain_observations("work-links-late-tracker-closure.json", {"before": preclosure, "after": after})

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

    def test_controller_drift_mid_validation(self):
        from link_metadata import prepare_publication
        import work_links
        flight = self.adopt(STARTED, roadmap=False)
        self.adopt(QUEUED, roadmap=False)
        self.start(STARTED)
        head = self.maintainer.candidate(self.workers[flight][0])
        details = self.details([self.link(STARTED), self.link(QUEUED)])
        details["tracked_flights"] = {
            flight: {"candidate": head, "stage_candidate": head, "stage": "Implement"},
        }
        directory, token, metadata = self.monitor_fixture(details)
        prior = self.progress.snapshot(directory, CARD)
        controller_file = self.project / "product.txt"
        controller_file.write_text("controller candidate two\n")
        held_candidate = self.maintainer.candidate(self.project)
        held = prepare_publication(directory / "status.json",
                {"mode": "flight", "task": CARD, "candidate": held_candidate}, details, self.project, before=prior)
        real_revalidate = work_links.checkouts_current
        registry = self.registry.read()["revision"]
        source = self.source.read_bytes()

        class Held:
            key = "prepared-before-controller-change"
            def poll(self, *args, **kwargs):
                return held

        def advance_controller(observations):
            controller_file.write_text("controller candidate three\n")
            return real_revalidate(observations)

        with self.publications(directory) as emitted:
            with patch.object(work_links, "checkouts_current", side_effect=advance_controller) as changed:
                during_drift = self.heartbeat(directory, token, Held())
            changed.assert_called_once()
            self.assertEqual(during_drift["candidate"], prior["candidate"])
            current = self.maintainer.candidate(self.project)
            for _ in range(5):
                self.heartbeat(directory, token, metadata)
        self.assertEqual(self.registry.read()["revision"], registry)
        self.assertEqual(self.source.read_bytes(), source)
        self.assertFalse(any(row["candidate"] == held_candidate for row in emitted))
        current_publications = [row for row in emitted if row["candidate"] == current]
        self.assertTrue(current_publications)
        first = current_publications[0]
        self.assertEqual(self.visible(first), {self.link(STARTED)["url"]: "active"})
        self.assertEqual(first["tracked_flights"][flight], details["tracked_flights"][flight])
        self.assertTrue(self.item(first, STARTED)["metadata"]["ready"])
        self.assertTrue(self.item(first, QUEUED)["metadata"]["ready"])

    def independent_owner_scan(self):
        early = self.adopt(STARTED, name="a-owner", child="adopted-child", roadmap=False)
        later = self.adopt(QUEUED, name="b-owner", roadmap=False)
        self.start(STARTED, early)
        self.start(QUEUED, later)
        head = self.maintainer.candidate(self.workers[early][0])
        details = self.details([self.link(STARTED), self.link(QUEUED)])
        details["tracked_flights"] = {
            early: {"candidate": head, "stage_candidate": head, "stage": "Implement"},
        }
        return early, later, details

    @contextmanager
    def switch_earlier_child_during_scan(self, early, later, *, later_observation):
        real_observe = self.guard.observe
        child, = self.workers[early][1]
        later_checkout = self.workers[later][0]
        order = []

        def observe_and_switch(path, *args, **kwargs):
            checkout = Path(path)
            if checkout == later_checkout and order.count(later_checkout) == later_observation - 1:
                self.assertIn(child, order)
                self.git(child, "switch", "-qc", "unadopted-child-branch")
            order.append(checkout)
            return real_observe(path, *args, **kwargs)

        with patch.object(self.guard, "observe", side_effect=observe_and_switch):
            yield
        self.assertEqual(self.git(child, "branch", "--show-current"), "unadopted-child-branch")

    def assert_reconciled_owner_scan(self, publication, early, later):
        self.assertEqual(self.visible(publication), {self.link(QUEUED)["url"]: "active"})
        self.assertNotIn(early, publication["tracked_flights"])
        self.assertIn(later, publication["tracked_flights"])
        self.assertIn("association unavailable", publication["work_links_notice"])

    def test_owner_drift_heartbeat_after_own_validation(self):
        from link_metadata import prepare_publication
        early, later, details = self.independent_owner_scan()
        directory, token, metadata = self.monitor_fixture(details)
        prior = self.progress.snapshot(directory, CARD)
        self.assertEqual(self.visible(prior), {self.link(STARTED)["url"]: "active", self.link(QUEUED)["url"]: "active"})
        (self.project / "product.txt").write_text("new controller candidate during owner observation fixture\n")
        candidate = self.maintainer.candidate(self.project)
        held = prepare_publication(directory / "status.json",
                {"mode": "flight", "task": CARD, "candidate": candidate}, details, self.project, before=prior)
        registry = self.registry.read()["revision"]
        source = self.source.read_bytes()

        class Held:
            key = "batch-before-early-checkout-drift"
            def poll(self, *args, **kwargs):
                return held

        with self.publications(directory) as emitted:
            with self.switch_earlier_child_during_scan(early, later, later_observation=1):
                held_result = self.heartbeat(directory, token, Held())
            self.assertEqual(held_result["candidate"], prior["candidate"])
            for _ in range(5):
                self.heartbeat(directory, token, metadata)
        current = [publication for publication in emitted if publication["candidate"] == candidate]
        self.assertTrue(current)
        for publication in current:
            self.assert_reconciled_owner_scan(publication, early, later)
        self.assertEqual(self.registry.read()["revision"], registry)
        self.assertEqual(self.source.read_bytes(), source)
        self.retain_observations("work-links-owner-scan-heartbeat.json", {"prior": prior, "emitted": emitted})

    def test_owner_drift_direct_after_own_validation(self):
        early, later, details = self.independent_owner_scan()
        directory, _, _ = self.monitor_fixture(details, via_reply=True)
        prior = self.progress.snapshot(directory, CARD)
        self.assertEqual(prior["tracked_flights"][early]["stage"], "Implement")
        details["tracked_flights"][early]["stage"] = "Independent Code Review"
        self.maintainer.write_json(self.source, details)
        source = self.source.read_bytes()
        registry = self.registry.read()["revision"]
        state = self.maintainer.state_dir(self.project)
        args = SimpleNamespace(task=CARD, title=None, summary=None, details=self.source, session=None,
                               verdict=None, verdict_candidate=None)
        with patch.object(self.maintainer, "task_dir", return_value=directory), patch.object(self.progress, "start_monitor"):
            with self.switch_earlier_child_during_scan(early, later, later_observation=2):
                with self.assertRaisesRegex(ValueError, "associations changed"):
                    self.maintainer.show_card(self.project, state, args)
            self.assertEqual(self.progress.snapshot(directory, CARD), prior)
            self.maintainer.show_card(self.project, state, args)
        current = self.progress.snapshot(directory, CARD)
        self.assert_reconciled_owner_scan(current, early, later)
        self.assertEqual(self.registry.read()["revision"], registry)
        self.assertEqual(self.source.read_bytes(), source)
        self.retain_observations("work-links-owner-scan-direct.json", {"prior": prior, "retried": current})

    def test_heartbeat_during_slow_owner_revalidation(self):
        from link_metadata import prepare_publication
        early, _, details = self.independent_owner_scan()
        directory, token, _ = self.monitor_fixture(details, via_reply=True)
        prior = self.progress.snapshot(directory, CARD)
        (self.project / "product.txt").write_text("controller update held during slow checkout validation\n")
        candidate = self.maintainer.candidate(self.project)
        prepared = prepare_publication(directory / "status.json",
                {"mode": "flight", "task": CARD, "candidate": candidate}, details, self.project, before=prior)
        first_checkout = self.workers[early][0]
        real_observe = self.guard.observe
        outstanding, release = threading.Event(), threading.Event()
        visits = 0

        def slow_reverse_read(path, *args, **kwargs):
            nonlocal visits
            if Path(path) == first_checkout:
                visits += 1
                if visits == 2:
                    outstanding.set()
                    release.wait(2 * self.progress.HEARTBEAT_SECONDS)
            return real_observe(path, *args, **kwargs)

        def wait_for(predicate, timeout):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                match = next((row for row in emitted if predicate(row)), None)
                if match:
                    return match
                time.sleep(.05)
            return None

        arguments = ["progress.py", "monitor", "--directory", str(directory), "--token", token]
        with self.publications(directory) as emitted, patch.object(sys, "argv", arguments), \
                patch.object(self.progress.LinkPreparation, "poll", return_value=prepared), \
                patch.object(self.guard, "observe", side_effect=slow_reverse_read):
            thread = threading.Thread(target=self.progress.main, daemon=True)
            thread.start()
            try:
                self.assertTrue(outstanding.wait(5), "Expected the slow reverse pass after a healthy forward pass")
                anchored = self.progress.snapshot(directory, CARD)["freshness"]["publisher_heartbeat_at"]
                heartbeat = wait_for(lambda row: row["freshness"]["publisher_heartbeat_at"] > anchored,
                                     self.progress.HEARTBEAT_SECONDS + .25)
                self.assertIsNotNone(heartbeat, "Publisher heartbeat did not advance while checkout validation was held")
                self.assertEqual(heartbeat["candidate"], prior["candidate"])
                self.assertEqual(self.visible(heartbeat), self.visible(prior))
                self.assertFalse(any(row["candidate"] == candidate for row in emitted))
                release.set()
                updated = wait_for(lambda row: row["candidate"] == candidate, 8)
                self.assertIsNotNone(updated, "Validated candidate did not publish after releasing the held checkout")
                self.assertEqual(self.visible(updated), self.visible(prior))
            finally:
                release.set()
                with self.progress.locked(directory):
                    config = self.maintainer.read_json(directory / "monitor.json")
                    config["token"] = "retired-test-monitor"
                    self.maintainer.write_json(directory / "monitor.json", config)
                thread.join(8)
        self.assertFalse(thread.is_alive())
        self.retain_observations("work-links-slow-checkout-heartbeat.json", {"prior": prior, "emitted": emitted})

    def hold_publication_lock(self, directory, publish, change_checkout):
        reached_lock = threading.Event()
        real_flock = fcntl.flock
        errors = []

        def observe_attempt(lock, operation):
            if operation & fcntl.LOCK_EX and threading.current_thread() is writer:
                if operation & fcntl.LOCK_NB:
                    try:
                        return real_flock(lock, operation)
                    finally:
                        reached_lock.set()
                reached_lock.set()
            return real_flock(lock, operation)

        def run_writer():
            try:
                publish()
            except Exception as error:
                errors.append(error)

        writer = threading.Thread(target=run_writer, daemon=True)
        with patch.object(fcntl, "flock", side_effect=observe_attempt):
            with self.progress.locked(directory):
                writer.start()
                self.assertTrue(reached_lock.wait(10), "Writer did not reach commit after checkout validation")
                change_checkout()
            writer.join(10)
        self.assertFalse(writer.is_alive())
        return errors

    def registered_resume_fixture(self, *, external=False, public=False):
        default = self.registry
        if external:
            decoy = self.adopt(QUEUED, name="registered-owner", checkout_name="default-owner", roadmap=False)
            self.start(QUEUED, decoy)
            self.registry = self.associations.Registry(self.root / "external-registry")
        flight = self.adopt(STARTED, name="registered-owner", roadmap=False)
        self.start(STARTED, flight)
        checkout = self.workers[flight][0]
        if external:
            self.assert_retained_name_collision(default, flight)
        details = self.details([self.link(STARTED)])
        details["checkout_binding"] = {"registry": str(self.registry.directory), "flight": flight}
        if public:
            self.enable_public_registry_helpers(checkout)
            directory = self.maintainer.task_dir(self.maintainer.state_dir(checkout), CARD)
            self.maintainer.write_json(self.source, details)
            initial = self.public_prepare(checkout, self.source)
            self.assertEqual(initial["publication"], "verified", initial)
            self.addCleanup(self.stop_listener, self.maintainer.read_json(directory / "endpoint.json")["pid"])
        else:
            directory, _, _ = self.monitor_fixture(details, checkout=checkout, via_reply=True)
        prior = self.progress.snapshot(directory, CARD)
        self.assertEqual(prior["execution"]["state"], "verified")
        self.assertEqual(self.item(prior, STARTED)["flight"], flight)
        if external:
            self.assertNotIn(f"#{QUEUED}", {row["label"] for row in prior["links"]})
        return directory, checkout, details, default, prior

    def assert_retained_name_collision(self, default, flight):
        external_record = self.registry.get(flight)
        default_record = default.get(flight)
        self.assertEqual((external_record["flight"], external_record["task"], external_record["card"]),
                         (default_record["flight"], default_record["task"], default_record["card"]))
        self.assertNotEqual(external_record["checkout"]["path"], default_record["checkout"]["path"])
        self.assertEqual(external_record["issues"], [STARTED])
        self.assertEqual(default_record["issues"], [QUEUED])
        return {"external": external_record, "default": default_record}

    def enable_public_registry_helpers(self, checkout):
        # A real registered worker exposes the same workflow helpers that the
        # public recovery owner resolver uses. The minimal fixtures start with
        # only their synthetic product, so install these actual source helpers.
        shutil.copytree(ROOT / "workflow/scripts", checkout / "workflow/scripts")
        self.git(checkout, "add", "workflow/scripts")
        self.git(checkout, "commit", "-qm", "Fixture recovery helpers")

    def public_prepare(self, checkout, details=None, *, adapter=False):
        from reply import prepare
        args = SimpleNamespace(task=CARD, title=None, summary=None, details=details,
                               session="controller-session", verdict=None, verdict_candidate=None,
                               execution="remote", user_url=None, connection_adapter=adapter)
        with patch.object(self.progress, "start_monitor"):
            return prepare(checkout, self.maintainer.state_dir(checkout), args)

    @contextmanager
    def isolated_publication_case(self):
        case = type(self)(self._testMethodName)
        try:
            case.setUp()
            yield case
        finally:
            case.doCleanups()

    def resume_registered(self, directory, checkout, details=None):
        args = SimpleNamespace(task=CARD, title=None, summary=None, details=details,
                               session=None, verdict=None, verdict_candidate=None)
        with patch.object(self.maintainer, "task_dir", return_value=directory), patch.object(self.progress, "start_monitor"):
            return self.maintainer.show_card(checkout, self.maintainer.state_dir(checkout), args)

    def assert_preserved_resume(self, directory, before, endpoint, route):
        current = self.progress.snapshot(directory, CARD)
        for key in ("task", "candidate", "execution", "stages", "checks", "verdict"):
            self.assertEqual(current.get(key), before.get(key), key)
        self.assertEqual((directory / "endpoint.json").read_bytes(), endpoint)
        self.assertEqual((directory / "reply-route.json").read_bytes(), route)
        live = self.maintainer.current_card(CARD, json.loads(endpoint)["port"], before["candidate"])
        self.assertTrue(self.maintainer.card_matches(live, current))
        return current

    def test_registered_resume_preserves_retained_binding_and_projection(self):
        observations = []
        for adapter in (False, True):
            with self.subTest(adapter=adapter), self.isolated_publication_case() as case:
                directory, checkout, details, default, prior = case.registered_resume_fixture(external=True, public=True)
                source = case.source.read_bytes()
                registry = case.registry.path.read_bytes()
                default_bytes = default.path.read_bytes()
                endpoint = (directory / "endpoint.json").read_bytes()
                route = (directory / "reply-route.json").read_bytes()
                collision = case.assert_retained_name_collision(default, details["checkout_binding"]["flight"])
                result = case.public_prepare(checkout, adapter=adapter)
                self.assertEqual(result["publication"], "verified", result)
                current = case.assert_preserved_resume(directory, prior, endpoint, route)
                self.assertEqual(current["links"], prior["links"])
                self.assertEqual(current["tracked_flights"], prior["tracked_flights"])
                self.assertEqual(current["work_links_notice"], prior["work_links_notice"])
                self.assertEqual(case.source.read_bytes(), source)
                self.assertEqual(case.registry.path.read_bytes(), registry)
                self.assertEqual(default.path.read_bytes(), default_bytes)
                observations.append({"adapter": adapter, "collision": collision, "prior": prior, "current": current})
        self.retain_observations("registered-resume-binding.json", observations)

    def test_public_registered_source_less_default_resume(self):
        flight = self.adopt(STARTED, name="source-less-owner", roadmap=False)
        self.start(STARTED, flight)
        checkout = self.workers[flight][0]
        self.enable_public_registry_helpers(checkout)
        directory = self.maintainer.task_dir(self.maintainer.state_dir(checkout), CARD)
        self.snap = directory / "status.json"
        self.publish(self.details([self.link(STARTED)]), candidate=self.maintainer.candidate(checkout), checkout=checkout)
        seeded = self.public_prepare(checkout)
        self.assertEqual(seeded["publication"], "verified", seeded)
        self.addCleanup(self.stop_listener, self.maintainer.read_json(directory / "endpoint.json")["pid"])
        registered = self.maintainer.read_json(directory / "monitor.json")
        self.assertNotIn("details_source", registered)
        self.assertEqual(registered["recovery"]["source"], "worker")
        self.assertEqual(registered["recovery"]["checkout_binding"], {"registry": str(self.registry.directory), "flight": flight})
        prior = self.progress.snapshot(directory, CARD)
        self.assertEqual(prior["execution"]["state"], "verified")
        endpoint = (directory / "endpoint.json").read_bytes()
        route = (directory / "reply-route.json").read_bytes()
        registry = self.registry.path.read_bytes()
        for adapter in (False, True):
            result = self.public_prepare(checkout, adapter=adapter)
            self.assertEqual(result["publication"], "verified", result)
        current = self.assert_preserved_resume(directory, prior, endpoint, route)
        self.assertEqual(current["links"], prior["links"])
        # The monitor legitimately advances the candidate independently of the
        # last worker request. Its recorded binding must remain usable.
        (checkout / "product.txt").write_text("Source-less registered candidate advanced.\n")
        candidate = self.maintainer.candidate(checkout)
        token = registered["token"]
        metadata = self.progress.LinkPreparation()
        publications = [self.heartbeat(directory, token, metadata) for _ in range(5)]
        advanced = publications[-1]
        self.assertEqual(advanced["candidate"], candidate)
        self.assertEqual(advanced["execution"]["state"], "verified")
        self.assertEqual(self.maintainer.read_json(directory / "monitor.json")["recovery"]["candidate"], prior["candidate"])
        result = self.public_prepare(checkout)
        self.assertEqual(result["publication"], "verified", result)
        self.assertEqual(self.maintainer.read_json(directory / "monitor.json")["recovery"]["candidate"], candidate)
        refreshed = self.assert_preserved_resume(directory, advanced, endpoint, route)
        # An explicitly registered details file may omit a binding when its
        # source is the exact default Registry obtained by the worker.
        result = self.public_prepare(checkout, self.source)
        self.assertEqual(result["publication"], "verified", result)
        with_source = self.maintainer.read_json(directory / "monitor.json")
        self.assertEqual(with_source["details_source"], str(self.source))
        self.assertNotIn("checkout_binding", with_source["source_value"])
        for adapter in (False, True):
            self.assertEqual(self.public_prepare(checkout, adapter=adapter)["publication"], "verified")
        self.assert_preserved_resume(directory, refreshed, endpoint, route)
        self.assertEqual(self.registry.path.read_bytes(), registry)
        self.retain_observations("registered-source-less-default.json", {"registration": registered, "prior": prior, "current": current, "advanced": refreshed, "default_source": with_source})

    def test_public_registered_recovery_rejects_source_less_external_authority(self):
        observations = []
        for adapter in (False, True):
            for mode in ("recovery-only", "unbound-source", "mismatched-source"):
                with self.subTest(adapter=adapter, mode=mode), self.isolated_publication_case() as case:
                    directory, checkout, details, default, prior = case.registered_resume_fixture(external=True, public=True)
                    collision = case.assert_retained_name_collision(default, details["checkout_binding"]["flight"])
                    monitor_path = directory / "monitor.json"
                    monitor = case.maintainer.read_json(monitor_path)
                    self.assertEqual(monitor["recovery"]["checkout_binding"], details["checkout_binding"])
                    if mode == "recovery-only":
                        monitor.pop("details_source")
                        monitor.pop("source_value")
                        case.maintainer.write_json(monitor_path, monitor)
                    elif mode == "unbound-source":
                        altered = copy.deepcopy(details)
                        altered.pop("checkout_binding")
                        monitor["source_value"] = altered
                        case.maintainer.write_json(monitor_path, monitor)
                        case.maintainer.write_json(case.source, altered)
                    else:
                        altered = copy.deepcopy(details)
                        altered["checkout_binding"] = {"registry": str(default.directory), "flight": details["checkout_binding"]["flight"]}
                        case.maintainer.write_json(case.source, altered)
                    before = {path: path.read_bytes() for path in (directory / "status.json", directory / "endpoint.json",
                                                                   directory / "reply-route.json", case.source, case.registry.path, default.path)}
                    result = case.public_prepare(checkout, adapter=adapter)
                    self.assertEqual(result["publication"], "unavailable", result)
                    self.assertRegex(result.get("error", ""), "binding|source")
                    for path, content in before.items():
                        self.assertEqual(path.read_bytes(), content, str(path))
                    observations.append({"adapter": adapter, "mode": mode, "collision": collision, "prior": prior, "result": result})
        self.retain_observations("registered-public-source-authority.json", observations)

    def test_registered_resume_rejects_missing_or_mismatched_retained_authority(self):
        directory, checkout, details, default, prior = self.registered_resume_fixture(external=True)
        monitor_path = directory / "monitor.json"
        monitor = self.maintainer.read_json(monitor_path)
        registry = self.registry.path.read_bytes()
        default_bytes = default.path.read_bytes()
        endpoint = (directory / "endpoint.json").read_bytes()
        route = (directory / "reply-route.json").read_bytes()
        decoy = {"registry": str(default.directory), "flight": details["checkout_binding"]["flight"]}
        for mode in ("missing", "missing-monitor", "missing-source-path", "source-mismatch", "wrong-owner"):
            with self.subTest(mode=mode):
                changed_source = copy.deepcopy(details)
                changed_monitor = copy.deepcopy(monitor)
                if mode in ("missing", "missing-monitor"):
                    changed_source.pop("checkout_binding")
                    changed_monitor["source_value"].pop("checkout_binding")
                    changed_monitor.get("recovery", {}).pop("checkout_binding", None)
                elif mode == "missing-source-path":
                    changed_monitor.pop("details_source")
                else:
                    changed_source["checkout_binding"] = decoy
                    if mode == "wrong-owner":
                        changed_monitor["source_value"]["checkout_binding"] = decoy
                        changed_monitor.get("recovery", {}).pop("checkout_binding", None)
                self.maintainer.write_json(self.source, changed_source)
                self.maintainer.write_json(monitor_path, changed_monitor)
                if mode == "missing-monitor":
                    monitor_path.unlink()
                with self.publications(directory) as emitted:
                    with self.assertRaisesRegex(ValueError, "binding"):
                        self.resume_registered(directory, checkout)
                self.assertEqual(emitted, [])
                self.assertEqual(self.progress.snapshot(directory, CARD), prior)
                self.assertEqual((directory / "endpoint.json").read_bytes(), endpoint)
                self.assertEqual((directory / "reply-route.json").read_bytes(), route)
                self.assertEqual(self.maintainer.read_json(self.source), changed_source)
                if mode == "missing-monitor":
                    self.assertFalse(monitor_path.exists())
                else:
                    self.assertEqual(self.maintainer.read_json(monitor_path), changed_monitor)
                self.assertEqual(self.registry.path.read_bytes(), registry)
                self.assertEqual(default.path.read_bytes(), default_bytes)

    @contextmanager
    def resume_lock_conflict(self, directory, *, release=None, before_acquire=None, limit=3):
        import task_status
        original = task_status.publication_lock
        attempts = []
        with (directory / "card.lock").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)

            @contextmanager
            def observe(path, *, immediate=False):
                self.assertEqual(path, directory)
                self.assertTrue(immediate)
                if before_acquire:
                    before_acquire(len(attempts) + 1, original)
                with original(path, immediate=immediate) as acquired:
                    attempts.append(acquired)
                    self.assertLessEqual(len(attempts), limit)
                    if len(attempts) == 1 and release is not None:
                        self.assertFalse(acquired)
                        release()
                        fcntl.flock(held, fcntl.LOCK_UN)
                    yield acquired

            with patch.object(task_status, "publication_lock", side_effect=observe):
                yield attempts

    def test_registered_resume_reobserves_after_publication_contention(self):
        import link_metadata
        directory, checkout, _, _, prior = self.registered_resume_fixture()
        endpoint = (directory / "endpoint.json").read_bytes()
        route = (directory / "reply-route.json").read_bytes()
        preparations = []
        prepare = link_metadata.prepare_publication

        def observe(*args, **kwargs):
            preparations.append(copy.deepcopy(kwargs["before"]))
            return prepare(*args, **kwargs)

        with self.publications(directory) as emitted, patch.object(link_metadata, "prepare_publication", side_effect=observe):
            with self.resume_lock_conflict(directory, release=lambda: self.assertEqual(emitted, [])) as attempts:
                self.resume_registered(directory, checkout)
        self.assertEqual(attempts, [False, True])
        self.assertEqual(len(preparations), 2)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(self.assert_preserved_resume(directory, prior, endpoint, route)["links"], prior["links"])
        self.retain_observations("registered-resume-lock.json", {"attempts": attempts, "preparations": preparations, "emitted": emitted})

    def test_registered_resume_rejects_candidate_rollover_at_retry_acquisition(self):
        directory, checkout, _, default, prior = self.registered_resume_fixture(external=True)
        # Retain an isolated existing Settings authority record at its actual
        # native storage location. This fixture creates no live connection.
        src = str(ROOT / "src")
        sys.path.insert(0, src)
        self.addCleanup(lambda: sys.path.remove(src))
        from flightcheck_cli.settings import BrowserAuthority
        from flightcheck_cli.source import encoded, sha
        state = patch.dict(os.environ, FLIGHTCHECK_INSTALLER_STATE_DIR=str(self.root / "installer-state"))
        state.start()
        self.addCleanup(state.stop)
        repository = str(self.maintainer.git_path(checkout, "--path-format=absolute", "--git-common-dir"))
        project = sha(encoded({"root": str(checkout), "repository": repository}))
        authority = BrowserAuthority(SimpleNamespace(root=checkout, project=project))
        now = time.time()
        with authority.locked() as record:
            record["connections"]["fixture-retained-settings"] = {
                "origin": "http://127.0.0.1:43101", "recovery_url": "http://127.0.0.1:43102/settings/open",
                "expires_at": now + 120, "local": False, "entry_origins": [], "created_at": now}

        protected = {path: path.read_bytes() for path in (directory / "status.json", directory / "endpoint.json",
                directory / "reply-route.json", directory / "monitor.json", self.source,
                self.registry.path, default.path, authority.path)}
        product = checkout / "product.txt"
        initial_product = product.read_bytes()
        intervening = b"Candidate rolled over immediately before the successful retry lock.\n"
        rollovers = []

        def change_at_acquisition(attempt, _lock):
            if attempt == 2:
                self.assertEqual(self.maintainer.candidate(checkout), prior["candidate"])
                self.assertEqual(product.read_bytes(), initial_product)
                self.assertEqual({path: path.read_bytes() for path in protected}, protected)
                product.write_bytes(intervening)
                rollovers.append(self.maintainer.candidate(checkout))

        denial = None
        with self.publications(directory) as emitted, self.resume_lock_conflict(
                directory, release=lambda: self.assertEqual(emitted, []), before_acquire=change_at_acquisition) as attempts:
            try:
                self.resume_registered(directory, checkout)
            except ValueError as error:
                denial = str(error)
        current = self.progress.snapshot(directory, CARD)
        actual_candidate = self.maintainer.candidate(checkout)
        preserved = {str(path): {"before": hashlib.sha256(content).hexdigest(),
                                  "after": hashlib.sha256(path.read_bytes()).hexdigest()} for path, content in protected.items()}
        self.retain_observations("registered-resume-retry-commit-candidate.json", {
            "attempts": attempts, "before_candidate": prior["candidate"], "rollovers": rollovers,
            "actual_candidate": actual_candidate, "denial": denial, "emitted": emitted,
            "snapshot_after": current, "protected_file_hashes": preserved,
            "intervening_checkout_sha256": hashlib.sha256(product.read_bytes()).hexdigest()})
        self.assertEqual(attempts, [False, True])
        self.assertEqual(len(rollovers), 1)
        self.assertNotEqual(rollovers[0], prior["candidate"])
        self.assertEqual(actual_candidate, rollovers[0])
        self.assertEqual(product.read_bytes(), intervening)
        self.assertEqual(emitted, [], "A stale candidate must not publish after successful retry acquisition")
        self.assertRegex(denial or "", "Checkout changed during card preparation")
        self.assertEqual(current, prior)
        for path, content in protected.items():
            self.assertEqual(path.read_bytes(), content, str(path))

    def test_registered_resume_persistent_contention_preserves_snapshot(self):
        directory, checkout, _, _, prior = self.registered_resume_fixture()
        route = (directory / "reply-route.json").read_bytes()
        with self.publications(directory) as emitted, self.resume_lock_conflict(directory) as attempts:
            with self.assertRaisesRegex(ValueError, "Card publication is busy"):
                self.resume_registered(directory, checkout)
        self.assertEqual(attempts, [False, False, False])
        self.assertEqual(emitted, [])
        self.assertEqual(self.progress.snapshot(directory, CARD), prior)
        self.assertEqual((directory / "reply-route.json").read_bytes(), route)
        self.retain_observations("registered-resume-exhaustion.json", {"attempts": attempts, "prior": prior})

    def test_explicit_publication_contention_is_single_attempt(self):
        directory, checkout, _, _, prior = self.registered_resume_fixture()
        with self.publications(directory) as emitted, self.resume_lock_conflict(directory, limit=1) as attempts:
            with self.assertRaisesRegex(ValueError, "Card publication is busy"):
                self.resume_registered(directory, checkout, self.source)
        self.assertEqual(attempts, [False])
        self.assertEqual(emitted, [])
        self.assertEqual(self.progress.snapshot(directory, CARD), prior)

    def publish_competing_projection(self, directory, checkout, details, lock):
        from link_metadata import prepare_publication, check_publication_base
        path = directory / "status.json"
        before = self.progress.snapshot(directory, CARD)
        data = copy.deepcopy(before)
        prepared = prepare_publication(path, data, details, checkout, before=before)
        prepared.pop("checkout_binding", None)
        with lock(directory, immediate=True) as acquired:
            self.assertTrue(acquired)
            check_publication_base(before, self.progress.snapshot(directory, CARD), data, prepared)
            self.progress.publish_locked(path, data, prepared)
        return self.progress.snapshot(directory, CARD)

    def test_registered_resume_reprepares_after_link_preimage_conflict(self):
        import task_status
        from link_metadata import association_key
        directory, checkout, details, _, prior = self.registered_resume_fixture()
        endpoint = (directory / "endpoint.json").read_bytes()
        route = (directory / "reply-route.json").read_bytes()
        attempts = []
        competing = []
        original = task_status.publication_lock

        @contextmanager
        def observe(path, *, immediate=False):
            self.assertTrue(immediate)
            if not attempts:
                self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}/parent"] = self.tracker_row(PARENT)
                self.provider.save()
                for cached in (directory / "link-metadata").glob("parent-*.json"):
                    entry = self.maintainer.read_json(cached)
                    entry["observed_at"] = 1
                    self.maintainer.write_json(cached, entry)
                competing.append(self.publish_competing_projection(directory, checkout, details, original))
                self.assertNotEqual(association_key(competing[0]["links"]), association_key(prior["links"]))
            with original(path, immediate=immediate) as acquired:
                attempts.append(acquired)
                yield acquired

        with self.publications(directory) as emitted, patch.object(task_status, "publication_lock", side_effect=observe):
            self.resume_registered(directory, checkout)
        self.assertEqual(attempts, [True, True])
        self.assertEqual(len(emitted), 2)
        current = self.assert_preserved_resume(directory, prior, endpoint, route)
        self.assertEqual(current["links"], competing[0]["links"])
        self.retain_observations("registered-resume-link-preimage.json", {"attempts": attempts, "prior": prior, "emitted": emitted})

    def test_registered_resume_rejects_backoff_owner_transfer(self):
        directory, checkout, details, _, _ = self.registered_resume_fixture(external=True)
        successor = self.adopt(QUEUED, name="successor", roadmap=False)
        self.start(QUEUED, successor)
        self.resume_registered(directory, checkout)
        prior = self.progress.snapshot(directory, CARD)
        preserved = {path: path.read_bytes() for path in (directory / "status.json", directory / "endpoint.json",
                                                          directory / "reply-route.json", self.source, checkout / "product.txt")}
        original_registry = self.registry.path.read_bytes()
        transferred = []

        def transfer(_seconds):
            self.assertEqual(self.registry.path.read_bytes(), original_registry)
            owner = self.registry.get("registered-owner")
            scope = owner["status_sync"]["work"][0]
            started = owner["status_sync"]["card_work"][str(STARTED)]
            owner["issues"] = []
            owner["status_sync"]["work"] = []
            owner["status_sync"]["card_work"] = {}
            self.registry.save(owner, expected_revision=self.registry.read()["revision"])
            next_owner = self.registry.get(successor)
            next_owner["issues"].append(STARTED)
            next_owner["status_sync"]["work"].append(scope)
            next_owner["status_sync"]["card_work"][str(STARTED)] = started
            self.registry.save(next_owner, expected_revision=self.registry.read()["revision"])
            transferred.append(self.registry.path.read_bytes())

        with self.publications(directory) as emitted, self.resume_lock_conflict(directory, release=lambda: None) as attempts:
            with patch.object(self.maintainer, "time", wraps=time) as clock:
                clock.sleep.side_effect = transfer
                with self.assertRaisesRegex(ValueError, "changed"):
                    self.resume_registered(directory, checkout)
        self.assertEqual(attempts, [False])
        self.assertEqual(emitted, [])
        self.assertEqual(len(transferred), 1)
        self.assertEqual(self.registry.path.read_bytes(), transferred[0])
        self.assertIn(STARTED, self.registry.get(successor)["issues"])
        self.assertNotIn(STARTED, self.registry.get("registered-owner")["issues"])
        for path, content in preserved.items():
            self.assertEqual(path.read_bytes(), content, str(path))
        self.retain_observations("registered-resume-backoff-transfer.json", {"prior": prior, "registry": json.loads(transferred[0]), "attempts": attempts})

    def test_registered_resume_rejects_equal_time_metadata_conflict(self):
        import link_metadata
        import task_status
        observations = []
        for distinct in (True, False):
            with self.subTest(distinct=distinct), self.isolated_publication_case() as case:
                directory, checkout, details, _, prior = case.registered_resume_fixture()
                endpoint = (directory / "endpoint.json").read_bytes()
                route = (directory / "reply-route.json").read_bytes()
                item = f"repos/{REPOSITORY}/issues/{STARTED}"
                case.provider.rows[item].update(title="First authoritative tracker title", updated_at="2026-01-03T00:00:00Z")
                case.provider.save()
                case.age_metadata(directory, STARTED)
                original_lock = task_status.publication_lock
                original_prepare = link_metadata.prepare_publication
                prepared_rows = []
                competing = []

                def prepare(*args, **kwargs):
                    prepared = original_prepare(*args, **kwargs)
                    prepared_rows.append(copy.deepcopy(prepared["links"]))
                    return prepared

                @contextmanager
                def commit(path, *, immediate=False):
                    if distinct:
                        case.provider.rows[item].update(title="Competing authoritative tracker title", updated_at="2026-01-04T00:00:00Z")
                        case.provider.save()
                    case.age_metadata(directory, STARTED)
                    competing.append(case.publish_competing_projection(directory, checkout, details, original_lock))
                    with original_lock(path, immediate=immediate) as acquired:
                        yield acquired

                with case.publications(directory) as emitted, patch.object(task_status, "publication_lock", side_effect=commit), \
                        patch.object(link_metadata, "prepare_publication", side_effect=prepare), \
                        patch.object(link_metadata, "time", wraps=time) as clock:
                    clock.time.return_value = time.time() + 1
                    if distinct:
                        with self.assertRaisesRegex(ValueError, "metadata changed during preparation"):
                            case.resume_registered(directory, checkout)
                    else:
                        case.resume_registered(directory, checkout)
                incoming = case.item({"links": prepared_rows[0]}, STARTED)
                latest = case.item(competing[0], STARTED)
                self.assertEqual(latest["metadata"]["observed_at"], incoming["metadata"]["observed_at"])
                self.assertEqual(latest["metadata"] == incoming["metadata"], not distinct)
                self.assertEqual(len(emitted), 1 if distinct else 2)
                current = case.assert_preserved_resume(directory, prior, endpoint, route)
                self.assertEqual(current["links"], competing[0]["links"])
                observations.append({"distinct": distinct, "prepared": prepared_rows[0], "competing": competing[0], "emitted": emitted})
        self.retain_observations("registered-resume-equal-time.json", observations)

    def assert_registered_resume_drift_rejected(self, mode):
        directory, checkout, details, _, prior = self.registered_resume_fixture(external=True)
        monitor_path = directory / "monitor.json"
        endpoint = (directory / "endpoint.json").read_bytes()
        route = (directory / "reply-route.json").read_bytes()
        product = checkout / "product.txt"
        paths = (product, self.source, monitor_path, self.registry.path)
        initial = {path: path.read_bytes() for path in paths}
        intervening = {}

        def change():
            if mode == "candidate":
                product.write_text("A later checkout candidate.\n")
            elif mode == "source":
                modified = copy.deepcopy(details)
                modified["checks_unavailable"] = "A newer scoped check plan."
                self.maintainer.write_json(self.source, modified)
            elif mode == "registry":
                self.update_record("registered-owner", lambda record: record.update(pull_requests=[151]))
            else:
                modified_monitor = json.loads(initial[monitor_path])
                if mode == "task":
                    modified_monitor["task"] = "another-task"
                elif mode == "checkout":
                    modified_monitor["checkout"] = str(self.project)
                elif mode == "wrong-registry":
                    modified = copy.deepcopy(details)
                    modified["checkout_binding"]["registry"] = str(self.root / "unrelated-registry")
                    modified_monitor["source_value"] = modified
                    modified_monitor.get("recovery", {}).pop("checkout_binding", None)
                    self.maintainer.write_json(self.source, modified)
                self.maintainer.write_json(monitor_path, modified_monitor)
            intervening.update({path: path.read_bytes() for path in paths})

        with self.publications(directory) as emitted, self.resume_lock_conflict(directory, release=change) as attempts:
            with self.assertRaisesRegex(ValueError, "changed|another task or checkout|binding") as denied:
                self.resume_registered(directory, checkout)
        self.assertEqual(attempts, [False])
        self.assertEqual(emitted, [])
        self.assertEqual(self.progress.snapshot(directory, CARD), prior)
        self.assertEqual((directory / "endpoint.json").read_bytes(), endpoint)
        self.assertEqual((directory / "reply-route.json").read_bytes(), route)
        self.assertNotEqual(intervening, initial)
        for path, content in intervening.items():
            self.assertEqual(path.read_bytes(), content, str(path))
        return {"mode": mode, "attempts": attempts, "error": str(denied.exception),
                "intervening": {path.name: hashlib.sha256(content).hexdigest() for path, content in intervening.items()}}

    def test_registered_resume_rejects_candidate_source_and_registry_drift(self):
        observations = []
        for mode in ("candidate", "source", "registry", "task", "checkout", "wrong-registry"):
            with self.subTest(mode=mode), self.isolated_publication_case() as case:
                observations.append(case.assert_registered_resume_drift_rejected(mode))

        directory, checkout, details, _, prior = self.registered_resume_fixture(external=True)
        endpoint = (directory / "endpoint.json").read_bytes()
        route = (directory / "reply-route.json").read_bytes()
        competing = []

        def advance_metadata(attempt, lock):
            if attempt == 2:
                self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}"]["title"] = "Later authoritative tracker title"
                self.provider.rows[f"repos/{REPOSITORY}/issues/{STARTED}"]["updated_at"] = "2026-01-03T00:00:00Z"
                self.provider.save()
                self.age_metadata(directory, STARTED)
                competing.append(self.publish_competing_projection(directory, checkout, details, lock))

        with self.publications(directory) as emitted, self.resume_lock_conflict(
                directory, release=lambda: None, before_acquire=advance_metadata) as attempts:
            with self.assertRaisesRegex(ValueError, "metadata changed during preparation"):
                self.resume_registered(directory, checkout)
        self.assertEqual(attempts, [False, True])
        self.assertEqual(emitted, competing)
        self.assertEqual(self.item(competing[0], STARTED)["title"], "Later authoritative tracker title")
        self.assertEqual(self.assert_preserved_resume(directory, prior, endpoint, route), competing[0])
        self.retain_observations("registered-resume-stale-boundary.json", {"denials": observations, "metadata": competing[0]})

    def test_monitor_discards_checkout_observation_when_commit_lock_is_held(self):
        from link_metadata import prepare_publication
        early, _, details = self.independent_owner_scan()
        directory, token, metadata = self.monitor_fixture(details)
        prior = self.progress.snapshot(directory, CARD)
        controller_file = self.project / "product.txt"
        controller_file.write_text("controller candidate two\n")
        superseded = self.maintainer.candidate(self.project)
        held = prepare_publication(directory / "status.json",
                {"mode": "flight", "task": CARD, "candidate": superseded}, details, self.project, before=prior)
        source = self.source.read_bytes()
        registry = self.registry.read()["revision"]

        class Held:
            key = "candidate-before-publication-lock"
            def poll(self, *args, **kwargs):
                return held

        with self.publications(directory) as emitted:
            errors = self.hold_publication_lock(
                directory, lambda: self.heartbeat(directory, token, Held()),
                lambda: controller_file.write_text("controller candidate three\n"))
            self.assertEqual(errors, [])
            self.assertEqual(self.progress.snapshot(directory, CARD)["candidate"], prior["candidate"])
            current = self.maintainer.candidate(self.project)
            for _ in range(5):
                self.heartbeat(directory, token, metadata)
        self.assertEqual(self.source.read_bytes(), source)
        self.assertEqual(self.registry.read()["revision"], registry)
        self.assertFalse(any(row["candidate"] == superseded for row in emitted))
        new_rows = [row for row in emitted if row["candidate"] == current]
        self.assertTrue(new_rows)
        self.assertEqual(self.visible(new_rows[0]), self.visible(prior))
        self.assertEqual(new_rows[0]["tracked_flights"][early], prior["tracked_flights"][early])
        self.retain_observations("work-links-lock-handoff-monitor.json", {"prior": prior, "emitted": emitted})

    def test_direct_publisher_retries_after_checkout_drift_during_lock_wait(self):
        early, later, details = self.independent_owner_scan()
        directory, _, _ = self.monitor_fixture(details, via_reply=True)
        prior = self.progress.snapshot(directory, CARD)
        details["tracked_flights"][early]["stage"] = "Independent Code Review"
        self.maintainer.write_json(self.source, details)
        source = self.source.read_bytes()
        registry = self.registry.read()["revision"]
        child, = self.workers[early][1]
        state = self.maintainer.state_dir(self.project)
        args = SimpleNamespace(task=CARD, title=None, summary=None, details=self.source, session=None,
                               verdict=None, verdict_candidate=None)

        def publish():
            self.maintainer.show_card(self.project, state, args)

        with self.publications(directory) as emitted, \
                patch.object(self.maintainer, "task_dir", return_value=directory), \
                patch.object(self.progress, "start_monitor"):
            errors = self.hold_publication_lock(
                directory, publish, lambda: self.git(child, "switch", "-qc", "invalid-after-lock-wait"))
            self.assertEqual(emitted, [], "A direct publication used checkout evidence that waited for the lock")
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], ValueError)
            self.assertIn("publication is busy", str(errors[0]))
            self.assertEqual(self.progress.snapshot(directory, CARD), prior)
            publish()
        self.assertEqual(self.source.read_bytes(), source)
        self.assertEqual(self.registry.read()["revision"], registry)
        self.assertTrue(emitted)
        self.assert_reconciled_owner_scan(emitted[0], early, later)
        self.retain_observations("work-links-lock-handoff-direct.json", {"prior": prior, "emitted": emitted})

    def unbound_publication_fixture(self, *, via_reply=False):
        controller = self.project / "product.txt"
        original = controller.read_text()
        controller.write_text("third legacy controller candidate\n")
        current = self.maintainer.candidate(self.project)
        controller.write_text(original)
        details = self.details([self.link(STARTED)])
        details["check_plan"] = ["legacy check"]
        details.pop("checks_unavailable")
        details["checks"] = [{"name": "legacy check", "candidate": self.maintainer.candidate(self.project),
                              "state": "passed", "observed_at": self.progress.utc_time()}]
        directory, token, metadata = self.monitor_fixture(details, via_reply=via_reply)
        prior = self.progress.snapshot(directory, CARD)
        self.assertTrue(prior["completeness"]["ready"])
        self.assertTrue(self.item(prior, STARTED)["metadata"]["ready"])
        self.assertNotIn("work_links_notice", prior)
        self.assertNotIn("checkout_binding", details)
        self.assertEqual(self.registry.read()["records"], [])
        details["stages"].update({"Implement": "completed", "Cheap Tests": "current"})
        details["checks"][0].update(candidate=current, observed_at=self.progress.utc_time())
        self.maintainer.write_json(self.source, details)
        controller.write_text("second legacy controller candidate\n")
        superseded = self.maintainer.candidate(self.project)
        return directory, token, metadata, controller, prior, superseded, current, details

    def assert_unbound_publication_uses_current_candidate(self, prior, during, superseded, current, emitted):
        self.assertEqual(during, prior, "Keep the ready legacy card during a contended commit")
        self.assertFalse(any(row["candidate"] == superseded for row in emitted),
                         "The candidate observed before waiting for the lock was superseded")
        new = next(row for row in emitted if row["candidate"] != prior["candidate"])
        self.assertEqual(new["candidate"], current)
        self.assertTrue(new["completeness"]["ready"])
        self.assertNotIn("work_links_notice", new)
        self.assertEqual(new["stages"]["Cheap Tests"], "current")
        self.assertEqual([(row["candidate"], row["state"]) for row in new["checks"] if not row["stale"]],
                         [(current, "passed")])
        self.assertEqual(self.item(new, STARTED)["metadata"]["candidate"], current)
        self.assertTrue(self.item(new, STARTED)["metadata"]["ready"])

    def test_unbound_monitor_retries_after_controller_drift_during_lock_wait(self):
        directory, token, metadata, controller, prior, superseded, current, details = self.unbound_publication_fixture()
        source = self.source.read_bytes()

        def prepare_legacy_links(candidate):
            metadata.poll(directory, str(self.project), CARD, candidate, details["links"],
                          fetch=False, source=details, before=self.progress.snapshot(directory, CARD))
            metadata.thread.join(8)
            self.assertIsInstance(metadata.result, list, "Exercise the legacy monitor result, without automatic Work Links")

        prepare_legacy_links(superseded)
        with self.publications(directory) as emitted:
            errors = self.hold_publication_lock(
                directory, lambda: self.heartbeat(directory, token, metadata),
                lambda: controller.write_text("third legacy controller candidate\n"))
            during = self.progress.snapshot(directory, CARD)
            prepare_legacy_links(current)
            self.heartbeat(directory, token, metadata)
        self.retain_observations("work-links-unbound-lock-monitor.json", {"prior": prior, "during": during, "emitted": emitted})
        self.assertEqual(errors, [])
        self.assertEqual(self.source.read_bytes(), source)
        self.assert_unbound_publication_uses_current_candidate(prior, during, superseded, current, emitted)

    def test_unbound_direct_retries_after_controller_drift_during_lock_wait(self):
        directory, _, _, controller, prior, superseded, current, _ = self.unbound_publication_fixture(via_reply=True)
        state = self.maintainer.state_dir(self.project)
        source = self.source.read_bytes()
        args = SimpleNamespace(task=CARD, title=None, summary=None, details=self.source, session=None,
                               verdict=None, verdict_candidate=None)

        def publish():
            self.maintainer.show_card(self.project, state, args)

        with self.publications(directory) as emitted, \
                patch.object(self.maintainer, "task_dir", return_value=directory), \
                patch.object(self.progress, "start_monitor"):
            errors = self.hold_publication_lock(
                directory, publish, lambda: controller.write_text("third legacy controller candidate\n"))
            during = self.progress.snapshot(directory, CARD)
            publish()
        self.retain_observations("work-links-unbound-lock-direct.json", {"prior": prior, "during": during, "emitted": emitted})
        self.assertEqual(self.source.read_bytes(), source)
        self.assert_unbound_publication_uses_current_candidate(prior, during, superseded, current, emitted)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ValueError)
        self.assertIn("publication is busy", str(errors[0]))

    def test_unbound_monitor_reuses_same_key_metadata_after_lock_miss(self):
        details = self.details([self.link(STARTED)])
        directory, token, metadata = self.monitor_fixture(details)
        prior = self.progress.snapshot(directory, CARD)
        candidate = prior["candidate"]
        self.assertTrue(prior["completeness"]["ready"])
        self.assertNotIn("work_links_notice", prior)
        details["links"].append(self.link(QUEUED))
        self.maintainer.write_json(self.source, details)
        source = self.source.read_bytes()
        registry = self.registry.read()["revision"]
        corrected_title = "Prepared details from the same legacy input"
        self.provider.rows[f"repos/{REPOSITORY}/issues/{QUEUED}"]["title"] = corrected_title
        self.provider.save()
        metadata.poll(directory, str(self.project), CARD, candidate, details["links"],
                      fetch=True, source=details, before=prior)
        metadata.thread.join(8)
        self.assertIsInstance(metadata.result, list)
        self.assertEqual(self.item({"links": metadata.result}, QUEUED)["title"], corrected_title)
        key = metadata.key
        provider_calls = self.provider.calls()
        with self.publications(directory) as emitted:
            errors = self.hold_publication_lock(
                directory, lambda: self.heartbeat(directory, token, metadata), lambda: None)
            during = self.progress.snapshot(directory, CARD)
            for _ in range(4):
                after = self.heartbeat(directory, token, metadata)
        self.retain_observations("work-links-unbound-same-key-retry.json",
                                 {"prior": prior, "during": during, "emitted": emitted, "after": after})
        self.assertEqual(errors, [])
        self.assertEqual(during, prior)
        self.assertEqual(metadata.key, key)
        self.assertEqual(self.maintainer.candidate(self.project), candidate)
        self.assertEqual(self.source.read_bytes(), source)
        self.assertEqual(self.registry.read()["revision"], registry)
        self.assertEqual(self.provider.calls(), provider_calls)
        self.assertTrue(emitted)
        ready = self.item(emitted[0], QUEUED)
        self.assertEqual(ready["title"], corrected_title)
        self.assertEqual(ready["metadata"]["candidate"], candidate)
        self.assertTrue(ready["metadata"]["ready"])
        self.assertIsNone(metadata.result)
