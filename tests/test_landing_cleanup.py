"""Exercise the normal landing continuation with disposable Git and a bounded PR fixture."""

import contextlib
import copy
import fcntl
import json
from pathlib import Path
import stat
import unittest
from unittest.mock import patch

from deferred_disposition_cases import DeferredDispositionCases


class LandingCleanupTests(DeferredDispositionCases, unittest.TestCase):
    @contextlib.contextmanager
    def landing_world(self, *, retention=False, legacy_merge=False):
        with self.fixture():
            self.life = self.feature("flight_lifecycle")
            self.prepare_base()
            self.transport()
            self.topic = "landing-fixture"
            self.source = self.area / self.topic
            self.ref = "refs/heads/" + self.topic
            self.checkout_policy = {"mode": "worktree-required", "git_fallback": True,
                                    "fallback_reference": "Fixture owner selects the dedicated Git worker"}
            cleanup = {"local_branches": True, "remote_branches": True, "temporary_worktrees": True,
                       "retained_artifacts": []}
            if retention:
                cleanup["deferred_disposition"] = {
                    "authority": "owner", "schema": 1, "reference": "Fixture owner retains dirty execution",
                    "allowed_reasons": {
                        reason: {"next_action": "Inspect retained work with the fixture owner",
                                 "responsible": "Fixture owner"}
                        for reason in ("unfinished_work", "checked_out")
                    },
                }
            config = {"checkout_policy": self.checkout_policy, "cleanup_policy": cleanup}
            self.configure(self.root, **config)
            record = self.record(self.root)
            record["checkout"] = {"path": str(self.source), "branch": self.topic, "commit": self.base,
                                  "kind": "disposable-temporary", "management": "manual"}
            record["pull_requests"] = [181]
            if legacy_merge:
                record["grants"]["delivery"] = [{"authority": "owner", "reference": "Original merge-only grant",
                                                 "target": "trunk", "scope": "merge"}]
            self.guard.launch(self.root, self.registry, record, base=self.base,
                              client_observation=dict(self.observation, selection="manual"))
            self.configure(self.source, **config)
            self.admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
            self.saved_assets = self.preservation()
            self.client_state = {"client": "codex", "available": True, "safely_left": True}
            self.head = self.commit(self.source)
            self.git(self.source, "push", "--quiet", "origin", "HEAD:" + self.ref)
            self.git(self.root, "update-ref", "refs/remotes/origin/" + self.topic, self.head)
            self.merge = ""
            self.provider_pr(merged=False)
            yield

    def provider_pr(self, *, merged):
        state = json.loads(self.provider_control.read_text())
        state["pull"] = {
            "number": 181, "state": "closed" if merged else "open", "merged": merged,
            "merge_commit_sha": self.merge or None, "head": {
                "sha": self.head, "ref": self.topic, "repo": {"full_name": "fixture/repo"},
            }, "base": {
                "sha": self.base, "ref": "trunk", "repo": {"full_name": "fixture/repo"},
            },
        }
        self.provider_control.write_text(json.dumps(state))
        gh = self.area / "tools" / "gh"
        script = gh.read_text()
        if "pulls/181" not in script:
            gh.write_text(script.replace(" else:raise SystemExit('Unexpected provider request: '+e)",
                                         " elif e=='repos/fixture/repo/pulls/181':v=c['pull']\n"
                                         " else:raise SystemExit('Unexpected provider request: '+e)"))

    def integrate(self, *, publish_target=True):
        self.commit(self.root, "unrelated-target.txt")
        self.git(self.root, "merge", "--no-ff", "--no-edit", self.topic)
        self.merge = self.git(self.root, "rev-parse", "HEAD")
        self.provider_pr(merged=True)
        if publish_target:
            self.publish_target()

    def publish_target(self):
        self.git(self.root, "push", "--quiet", "origin", "refs/heads/trunk:refs/heads/trunk")

    def decision(self, *, cleanup=True, outputs=()):
        record = self.registry.get("fixture")
        value = {"schema": 1, "authority": "owner", "choice": "Land and clean up" if cleanup else "Land",
                 "reference": "Fixture owner chooses the exact landing scope",
                 "flight": "fixture", "repository": record["repository"], "target": "refs/heads/trunk"}
        if cleanup:
            rows = self.inventory()
            rows[0]["git_managed"] = True
            value["inventory"] = [*rows, *outputs]
        return value

    def validation(self, *, observations=False, approved=True, candidate="current-review"):
        value = {"candidate": candidate, "verdict": "APPROVE_WITH_OBSERVATIONS" if observations else "APPROVE",
                 "ready_for_approval": approved,
                 "blockers": [] if approved else ["Candidate-specific owner approval is missing"],
                 "owner_approval_required": observations,
                 "checkout_context": self.verify(self.source, phase="review")}
        if observations:
            value["observations_sha256"] = "e" * 64
        return value

    def record_landing(self, decision, **kwargs):
        return self.life.record_landing(self.root, self.registry, "fixture", decision, **kwargs)

    def prepare(self, validation=None):
        return self.life.prepare_landing(self.root, self.registry, "fixture", pull_request=181,
                                         validation=validation or self.validation(), policy=self.policy)

    def finish(self):
        return self.life.finish_landing(self.root, self.registry, "fixture", policy=self.policy,
                                        client_state=self.client_state, preservation=self.saved_assets)

    def outputs(self, *names):
        directory = self.area / "scoped-outputs"
        directory.mkdir(mode=0o700)
        files = [directory / name for name in names]
        for path in files:
            path.write_bytes(("disposable fixture file " + path.name).encode())
            path.chmod(0o600)
        receipt = self.evidence("external-output-producer.json", {
            "schema": 1, "flight": "fixture", "repository": self.registry.get("fixture")["repository"],
            "files": [{"path": str(path), "sha256": self.pointer(path)["sha256"],
                       "mode": stat.S_IMODE(path.stat().st_mode), "disposable": True} for path in files],
        })
        return files, [{"kind": "external_output", "identity": str(path), "producer": receipt, "id": path.stem}
                       for path in files]

    def local_tip(self):
        return self.life._local_ref(self.root, self.ref)

    def assert_worker_present(self):
        self.assertTrue(self.source.is_dir())
        self.assertTrue(self.admin.is_dir())
        self.assertEqual(self.local_tip(), self.head)

    def assert_worker_absent(self):
        self.assertFalse(self.source.exists())
        self.assertFalse(self.admin.exists())
        self.assertNotIn(str(self.source), self.git(self.root, "worktree", "list", "--porcelain"))
        self.assertIsNone(self.local_tip())

    def delete_requests(self):
        return [row["args"] for row in map(json.loads, self.git_calls.read_text().splitlines())
                if "push" in row["args"] and ":" + self.ref in row["args"]]

    def test_authority(self):
        with self.subTest("Candidate approval cannot be borrowed"), self.landing_world(legacy_merge=True):
            old_grants = copy.deepcopy(self.registry.get("fixture")["grants"])
            previous = self.validation(observations=True, candidate="predecessor-review")
            self.head = self.commit(self.source, "current-candidate.txt")
            self.git(self.source, "push", "--quiet", "origin", "HEAD:" + self.ref)
            self.provider_pr(merged=False)
            current = self.validation(observations=True, approved=False)
            self.assertNotEqual(previous["candidate"], current["candidate"])
            with self.assertRaises(ValueError):
                self.record_landing(self.decision(), validation=current)
            with self.assertRaisesRegex(ValueError, "worker changed since review"):
                self.record_landing(self.decision(), validation=previous)
            self.assertEqual(self.registry.get("fixture")["grants"], old_grants)
            self.assert_worker_present()

            decision = self.decision()
            for name, value in (("flight", "other-flight"), ("repository", {"id": "fixture/different"}),
                                ("target", "refs/heads/release")):
                with self.subTest(mismatched=name), self.assertRaises(ValueError):
                    self.record_landing(dict(decision, **{name: value}))
            self.assertEqual(self.registry.get("fixture")["grants"], old_grants)
            approval = self.validation(observations=True)
            self.record_landing(decision, validation=approval)
            current_grants = self.registry.get("fixture")["grants"]
            self.assertIn(old_grants["delivery"][0], current_grants["delivery"])
            delivery = next(grant for grant in current_grants["delivery"] if grant["reference"] == decision["reference"])
            cleanup, = current_grants["cleanup"]
            for grant in (delivery, cleanup):
                for key in ("flight", "repository", "reference"):
                    self.assertEqual(grant[key], decision[key])
                self.assertEqual(grant["target"], "trunk")
            self.assertNotIn("inventory", delivery)
            self.assertEqual({row["identity"] for row in cleanup["inventory"]},
                             {row["identity"] for row in decision["inventory"]})
            with self.assertRaises(ValueError):
                self.prepare(previous)
            self.prepare(self.validation(observations=True))

        with self.subTest("Merge only has no disposal scope"), self.landing_world(legacy_merge=True):
            legacy, = self.registry.get("fixture")["grants"]["delivery"]
            self.record_landing(self.decision(cleanup=False))
            self.prepare()
            self.integrate()
            report = self.finish()
            self.assertEqual(report["status"], "merged with cleanup pending", report)
            record = self.registry.get("fixture")
            self.assertEqual(record["grants"]["cleanup"], [])
            self.assertIn(legacy, record["grants"]["delivery"])
            self.assertEqual(record["cleanup"]["operations"], [])
            self.assertNotEqual(record["lifecycle"]["state"], "closed")
            self.assert_worker_present()
            self.assertEqual(self.remote_tip(), self.head)
            self.assertEqual(self.delete_requests(), [])

    def test_integration(self):
        with self.subTest("Remote target and exact lease"), self.landing_world():
            self.record_landing(self.decision())
            self.prepare()
            self.assertFalse(self.finish()["complete"])
            self.assert_worker_present()
            self.integrate(publish_target=False)
            self.assertNotEqual(self.remote_tip("refs/heads/trunk"), self.merge)
            pending = self.finish()
            self.assertEqual(pending["status"], "merged with cleanup pending", pending)
            self.assertTrue(pending["blockers"], pending)
            self.assertEqual(self.registry.get("fixture")["cleanup"]["operations"], [])
            self.assert_worker_present()
            self.assertEqual(self.remote_tip(), self.head)
            self.publish_target()
            actual_git = self.life._git
            advanced = []

            def change_before_delete(root, *args, **kwargs):
                if args[0] == "push" and args[-1] == ":" + self.ref and not advanced:
                    advanced.append(self.advance_remote())
                return actual_git(root, *args, **kwargs)

            with patch.object(self.life, "_git", side_effect=change_before_delete):
                pending = self.finish()
            self.assertEqual(pending["status"], "merged with cleanup pending", pending)
            self.assert_worker_absent()
            changed, = advanced
            self.assertEqual(self.remote_tip(), changed)
            self.assertEqual(self.git(self.root, "rev-parse", "refs/remotes/origin/" + self.topic), self.head)
            self.assertEqual(self.row(pending, "remote_branch")["expected_oid"], self.head)
            request, = self.delete_requests()
            self.assertIn("--force-with-lease=" + self.ref + ":" + self.head, request)

        with self.subTest("Provider removed remote topic"), self.landing_world():
            self.record_landing(self.decision())
            self.prepare()
            self.integrate()
            self.git(self.root, "push", "--quiet", "origin", ":" + self.ref)
            before = self.delete_requests()
            self.assertIsNone(self.remote_tip())
            report = self.finish()
            self.assertEqual(report["status"], "cleanup complete", report)
            self.assertEqual(self.row(report, "remote_branch")["state"], "already_absent")
            self.assertEqual(self.delete_requests(), before)
            self.assert_worker_absent()

    def test_outputs(self):
        with self.landing_world():
            (disposable, changed, active), outputs = self.outputs("disposable.zip", "changed.zip", "active.zip")
            outside = disposable.with_name("unlisted.zip")
            outside.write_bytes(b"unrelated output")
            evidence = self.area / "evidence"
            evidence.mkdir(mode=0o700)
            review = evidence / "review.json"
            review.write_bytes(b"private review evidence")
            history = Path(self.evidence("card-history.json", {"content": "private history"})["reference"])
            preserved_copy = Path(self.saved_assets["files"][0]["copy"])
            retained = {path: path.read_bytes() for path in (outside, review, history, preserved_copy, active)}

            false_receipt = self.evidence("incorrect-private-output.json", {
                "schema": 1, "flight": "fixture", "repository": self.registry.get("fixture")["repository"],
                "files": [{"path": str(review), "sha256": self.pointer(review)["sha256"],
                           "mode": stat.S_IMODE(review.stat().st_mode), "disposable": True}],
            })
            with self.assertRaisesRegex(ValueError, "overlaps.*private evidence"):
                self.record_landing(self.decision(outputs=[{"kind": "external_output", "identity": str(review),
                                                            "producer": false_receipt}]))
            self.assertEqual(self.registry.get("fixture")["grants"]["cleanup"], [])
            self.record_landing(self.decision(outputs=outputs))
            self.prepare()
            self.integrate()
            changed.unlink()
            changed.write_bytes(b"replacement output")
            retained[changed] = changed.read_bytes()

            with active.open("rb") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                report = self.finish()

            self.assertEqual(report["status"], "merged with cleanup pending", report)
            self.assertFalse(disposable.exists())
            self.assertEqual({path: path.read_bytes() for path in retained}, retained)
            rows = {row["identity"]: row for row in report["artifacts"] if row["kind"] == "external_output"}
            self.assertEqual(set(rows), {str(disposable), str(changed), str(active)})
            self.assertEqual(rows[str(disposable)]["disposition"], "cleanup_complete")
            for path in (changed, active):
                self.assertEqual(rows[str(path)]["disposition"], "pending")
                self.assertTrue(rows[str(path)]["blockers"])

    def test_resume(self):
        with self.landing_world():
            (first, second), outputs = self.outputs("first.zip", "second.zip")
            self.record_landing(self.decision(outputs=outputs))
            self.prepare()
            self.integrate()
            self.git(self.root, "worktree", "lock", str(self.source))
            persist = self.life._persist

            def interrupt_after_verified_output(registry, flight, binding, event=None, delivery=None, **kwargs):
                saved = persist(registry, flight, binding, event, delivery, **kwargs)
                if event and event["event"] == "outcome" and event["artifact_id"] == "first":
                    self.assertEqual(event["state"], "removed")
                    raise KeyboardInterrupt("fixture stops after durable output verification")
                return saved

            with patch.object(self.life, "_persist", side_effect=interrupt_after_verified_output):
                with self.assertRaises(KeyboardInterrupt):
                    self.finish()
            interrupted = self.registry.get("fixture")
            frozen = copy.deepcopy(interrupted["cleanup"]["frozen_binding"])
            operations = interrupted["cleanup"]["operations"]
            self.assertEqual([event["event"] for event in operations if event["artifact_id"] == "first"],
                             ["intent", "outcome"])
            self.assertFalse(first.exists())
            self.assertTrue(second.exists())
            self.git(self.root, "worktree", "unlock", str(self.source))
            dirty = self.source / "existing.txt"
            dirty.write_bytes(b"unfinished work after interruption")
            first.write_bytes(b"unrelated replacement after interruption")
            changed_tip = self.advance_remote()
            resumed = self.finish()

            self.assertEqual(resumed["status"], "merged with cleanup pending", resumed)
            self.assert_worker_present()
            self.assertEqual(dirty.read_bytes(), b"unfinished work after interruption")
            self.assertEqual(first.read_bytes(), b"unrelated replacement after interruption")
            self.assertFalse(second.exists())
            self.assertEqual(self.remote_tip(), changed_tip)
            self.assertEqual(self.row(resumed, "remote_branch")["expected_oid"], self.head)
            cleanup = self.registry.get("fixture")["cleanup"]
            self.assertEqual(cleanup["frozen_binding"], frozen)
            self.assertEqual(cleanup["operations"][:len(operations)], operations)
            self.assertEqual(sum(event["artifact_id"] == "first" for event in cleanup["operations"]), 2)
            worker = self.row(resumed, "worktree")
            self.assertEqual(worker["reason_code"], "unfinished_work")
            self.assertTrue(worker["blockers"])

    def test_closure(self):
        with self.subTest("Complete through the source CLI"), self.landing_world():
            decision = self.cli_input("landing-decision.json", self.decision())
            self.cli_lifecycle("record-landing", "--decision", decision)
            validation = self.cli_input("landing-validation.json", self.validation())
            self.cli_lifecycle("prepare-landing", "--pr", 181, "--validation", validation)
            self.integrate()
            report = self.cli_lifecycle(
                "finish-landing", "--client-state", self.cli_input("client-state.json", self.client_state),
                "--preservation", self.cli_input("preservation.json", self.saved_assets),
            )
            self.assertEqual(report["status"], "cleanup complete", report)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "closed")
            self.assert_worker_absent()
            self.assertIsNone(self.remote_tip())
            operations = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertEqual(self.finish()["status"], "cleanup complete")
            self.assertEqual(self.registry.get("fixture")["cleanup"]["operations"], operations)

        with self.subTest("Accepted retention"), self.landing_world(retention=True):
            self.record_landing(self.decision())
            self.prepare()
            self.integrate()
            self.client_state["handoff"] = self.handoff()
            (self.source / "existing.txt").write_bytes(b"dirty work accepted for retention")
            report = self.finish()
            self.assertEqual(report["status"], "closed with retained artifacts", report)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "closed")
            retained = self.row(report, "worktree")
            self.assertEqual(retained["disposition"], "retained_accepted")
            self.assertTrue(retained["next_action"])
            self.assert_worker_present()
            self.assertIsNone(self.remote_tip())

        with self.subTest("Git administration query unavailable"), self.landing_world():
            self.record_landing(self.decision())
            self.prepare()
            self.integrate()
            exists = self.life._lexists

            def fail_admin_readback(path):
                if Path(path) == self.admin and not self.source.exists():
                    raise OSError("fixture administration query temporarily unavailable")
                return exists(path)

            with patch.object(self.life, "_lexists", side_effect=fail_admin_readback):
                pending = self.finish()
            self.assertEqual(pending["status"], "merged with cleanup pending", pending)
            self.assertNotEqual(self.registry.get("fixture")["lifecycle"]["state"], "closed")
            self.assertIn("administration query temporarily unavailable", str(pending["blockers"]))
            self.assert_worker_absent()
            self.assertIsNone(self.remote_tip())
            report = self.finish()
            self.assertEqual(report["status"], "cleanup complete", report)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "closed")
