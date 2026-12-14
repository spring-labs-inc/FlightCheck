"""Public cleanup recovery witnesses against disposable Git and GitHub fixtures."""

import hashlib
import io
import json
from pathlib import Path
import stat
import subprocess
import tarfile
import unittest
from unittest.mock import patch

from deferred_disposition_cases import DeferredDispositionCases
import test_landing_cleanup as landing


class PostMergeCleanupTests(DeferredDispositionCases, unittest.TestCase):
    landing_world = landing.LandingCleanupTests.landing_world
    provider_pr = landing.LandingCleanupTests.provider_pr
    publish_target = landing.LandingCleanupTests.publish_target
    integrate = landing.LandingCleanupTests.integrate
    decision = landing.LandingCleanupTests.decision
    validation = landing.LandingCleanupTests.validation
    record_landing = landing.LandingCleanupTests.record_landing
    prepare = landing.LandingCleanupTests.prepare
    finish = landing.LandingCleanupTests.finish
    merged_for_retention = landing.LandingCleanupTests.merged_for_retention
    local_tip = landing.LandingCleanupTests.local_tip
    assert_worker_present = landing.LandingCleanupTests.assert_worker_present
    assert_worker_absent = landing.LandingCleanupTests.assert_worker_absent
    assert_no_disposition_commands = landing.LandingCleanupTests.assert_no_disposition_commands

    def present_preview(self):
        return self.cli_lifecycle("post-merge-cleanup")

    @staticmethod
    def owner(scope, reference):
        return {"schema": 1, "authority": "owner", "scope": scope, "reference": reference}

    def test_present_preview_and_cleanup(self):
        with self.landing_world():
            self.merged_for_retention()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())
            preview = self.present_preview()
            scope = preview["decision_scope"]
            self.assertEqual(preview["status"], "review_required")
            self.assertEqual(scope["worktree"]["git_dir"], str(self.admin))
            self.assertEqual(scope["topic"], self.ref)
            self.assertEqual(scope["delivery"]["head"], self.head)
            self.assertEqual(scope["endpoint"], "https://github.com/fixture/repo.git")
            self.assertEqual(self.registry.get("fixture"), original)
            owner = self.owner(scope, "Owner grants only this exact merged cleanup")
            path = self.cli_input("owner-cleanup.json", owner)
            registered = self.cli_lifecycle("post-merge-cleanup", "--decision", path)
            self.assertEqual(registered["status"], "registered")
            self.assertTrue(self.cli_lifecycle("post-merge-cleanup", "--decision", path)["idempotent"])
            self.assert_no_disposition_commands(start)
            self.assert_worker_present()
            self.assertEqual(self.remote_tip(), self.head)
            recorded = self.registry.get("fixture")
            self.assertEqual(recorded["grants"]["delivery"], original["grants"]["delivery"])
            self.assertEqual(recorded["landing"], original["landing"])
            self.assertEqual(recorded["cleanup"]["operations"], [])

            git = self.life._git
            remove = getattr(self.life, "_post_merge_remove", None)
            mutations = []

            def verify_intent(kind):
                cleanup = self.registry.get("fixture")["cleanup"]
                events = cleanup["operations"]
                dispatch = events[-1]
                self.assertEqual(dispatch["event"], "dispatch_ready", events)
                self.assertFalse(dispatch["attempted"])
                intent = next(event for event in events[:-1] if event["event"] == "intent"
                              and event["operation_id"] == dispatch["operation_id"])
                self.assertEqual(intent["expected_oid"], self.head)
                binding = cleanup["frozen_binding"]
                self.assertEqual(binding["source_head"], self.head)
                self.assertEqual(binding["grant_sha256"], cleanup["grant_sha256"])
                self.assertEqual(binding["inventory"], cleanup["inventory"])
                self.assertIn(intent["artifact_id"], {item["id"] for item in binding["inventory"]})
                mutations.append(kind)

            def verify_git(root, *args, **kwargs):
                if args[:2] in (("worktree", "remove"), ("update-ref", "--no-deref")) or args[0] == "push":
                    verify_intent(args[0])
                return git(root, *args, **kwargs)

            def verify_remove(*args):
                verify_intent("worktree")
                return remove(*args)

            with (patch.object(self.life, "_git", side_effect=verify_git),
                  patch.object(self.life, "_post_merge_remove", side_effect=verify_remove, create=True)):
                result = self.finish()
            self.assertEqual(set(mutations), {"worktree", "update-ref", "push"}, result)
            self.assertEqual(result["status"], "cleanup complete", result)
            self.assertEqual(result["release"], "verified")
            self.assert_worker_absent()
            self.assertIsNone(self.remote_tip())
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "closed")
            operations = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertEqual(sum(event["event"] == "dispatch" and event["attempted"] for event in operations), 3)
            self.assertEqual(self.finish()["status"], "cleanup complete")

    def absent_evidence(self):
        archive = self.area / "original-worktree.tar"
        files = []
        with tarfile.open(archive, "w") as stream:
            for path in sorted(self.source.rglob("*")):
                if path.is_file():
                    name = str(path.relative_to(self.source))
                    stream.add(path, arcname=name, recursive=False)
                    files.append({"path": name, "mode": stat.S_IMODE(path.stat().st_mode),
                                  "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        manifest = self.evidence("original-manifest.json", {"flight": "fixture", "source_head": self.head,
                                                            "files": files})
        backup = self.evidence("original-backup.json", {"schema": 1, "kind": "original-worktree", "flight": "fixture",
            "source_head": self.head, "path": str(self.source), "git_dir": str(self.admin),
            "observed_before_removal": True, "capture_reference": "Fixture Git and filesystem readback",
            "archive": {"reference": str(archive), "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()},
            "manifest": manifest})
        readback = self.area / "original-remote-readback.tsv"
        endpoint = self.git(self.root, "remote", "get-url", "--push", "origin")
        readback.write_text(self.git(self.root, "ls-remote", "--refs", endpoint, self.ref) + "\n")
        observation = {"reference": str(readback), "sha256": hashlib.sha256(readback.read_bytes()).hexdigest()}
        repository = self.registry.get("fixture")["repository"]
        capture = self.evidence("original-endpoint-capture.json", {"schema": 1, "repository": repository,
            "endpoint": endpoint, "ref": self.ref, "oid": self.head, "exit_code": 0, "cwd": str(self.root),
            "capture_reference": "Disposable Git observation before removal",
            "argv": ["git", "ls-remote", "--refs", endpoint, self.ref], "stdout": observation})
        observed = self.evidence("original-observation.json", {"flight": "fixture", "remote_name": "origin",
            "repository": repository, "remote_ref": self.ref, "endpoint": endpoint,
            "head": self.head, "local": self.local_tip(),
            "remote": self.remote_tip(), "merge": self.merge, "worktree": str(self.source), "git_admin": str(self.admin),
            "remote_readback": capture, "observations": [observation]})
        return {"pre_removal": observed, "handoff": self.handoff(), "original_worktree": backup}

    def provider_remote_deletion(self):
        gh = self.area / "tools" / "gh"
        pull = {"headRefOid": self.head, "mergeCommit": {"oid": self.merge}, "mergedAt": "2026-12-11T00:00:00Z",
                "timelineItems": {"pageInfo": {"hasNextPage": False}, "nodes": [
                    {"__typename": "HeadRefDeletedEvent", "createdAt": "2026-12-12T00:00:00Z",
                     "actor": {"login": "provider-user"}, "headRefName": self.topic}]}}
        answer = {"data": {"repository": {"nameWithOwner": "fixture/repo", "pullRequest": pull}}}
        self.deletion_timeline = self.area / "history.json"
        self.deletion_timeline.write_text(json.dumps(answer))
        content = gh.read_text()
        marker = "if 'graphql' in a:"
        inserted = ("if any(x.startswith('query=query FlightCheckRemoteDeletion(') for x in a):\n"
                    " assert 'owner=fixture' in a and 'repo=repo' in a and 'number=181' in a,a\n"
                    f" print(Path({str(self.deletion_timeline)!r}).read_text());sys.exit(0)\n")
        gh.write_text(content.replace(marker, inserted + marker, 1))

    def remove_outside_lifecycle(self):
        self.git(self.root, "worktree", "remove", str(self.source))
        self.git(self.root, "update-ref", "-d", self.ref, self.head)
        self.git(self.root, "push", "--quiet", "origin", ":" + self.ref)
        self.provider_remote_deletion()

    def retrospective(self, evidence, decision=None, expected=0):
        options = ["--result", self.cli_input("historical-proof.json", evidence)]
        if decision is not None:
            options += ["--decision", self.cli_input("historical-decision.json", decision)]
        return self.cli_lifecycle("retrospective", *options, expected=expected)

    def test_absent_reconciliation_and_release(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())
            preview = self.retrospective(evidence)
            self.assertEqual(self.registry.get("fixture"), original)
            self.assertEqual(preview["status"], "review_required")
            self.assertEqual(len(preview["acknowledgeable_gaps"]), 6)
            worker, local, remote = preview["artifacts"]
            self.assertTrue(all(row["state"] == "currently_absent" for row in (worker, local, remote)))
            self.assertNotIn("provider_deletion", local)
            self.assertEqual(remote["provider_deletion"], {"provider": "github", "pull_request": 181,
                "ref": self.ref, "created_at": "2026-12-12T00:00:00Z", "actor": "provider-user"})
            owner = dict(self.owner(preview["decision_scope"], "Owner accepts the six historical gaps"),
                         acknowledge=preview["acknowledgeable_gaps"])
            result = self.retrospective(evidence, owner)
            self.assertTrue(result["disposition_complete"], result)
            self.assertFalse(result["cleanup_complete"])
            self.assertTrue(self.retrospective(evidence, owner)["idempotent"])
            self.assert_no_disposition_commands(start)
            with self.assertRaisesRegex(ValueError, "recorded post-merge owner decision"):
                self.guard.release(self.registry, "fixture", "wrong", policy=self.policy, control_checkout=self.root)
            released = self.guard.release(self.registry, "fixture", owner["reference"], policy=self.policy,
                                          control_checkout=self.root)
            record = released["record"]
            self.assertEqual(record["grants"], original["grants"])
            self.assertEqual(record["landing"], original["landing"])
            self.assertEqual(record["checkout"], original["checkout"])
            self.assertFalse(record["cleanup"]["inventory"])
            self.assertFalse(record["cleanup"]["operations"])
            self.assertTrue(self.associations.reservation_conflicts(record, path=str(self.admin)))
            self.assertEqual(record["lifecycle"]["state"], "closed")
            self.assertTrue(self.guard.release(self.registry, "fixture", owner["reference"], policy=self.policy,
                                              control_checkout=self.root)["idempotent"])
            self.assert_no_disposition_commands(start)

    def test_changed_identity_or_evidence_blocks(self):
        with self.landing_world():
            self.merged_for_retention()
            scope = self.present_preview()["decision_scope"]
            self.git(self.root, "update-ref", self.ref, self.merge, self.head)
            blocked = self.cli_lifecycle("post-merge-cleanup", "--decision",
                self.cli_input("stale-owner.json", self.owner(scope, "Owner grants original scope")), expected=2)
            self.assertIn("match the merged head", " ".join(blocked["blockers"]))
            self.git(self.root, "update-ref", self.ref, self.head, self.merge)
            evidence = self.absent_evidence()
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())
            pointer = evidence["pre_removal"]
            evidence["pre_removal"] = dict(pointer, sha256="0" * 64)
            blocked = self.retrospective(evidence, expected=2)
            self.assertIn("digest differs", " ".join(blocked["blockers"]))
            evidence["pre_removal"] = pointer
            self.assert_no_disposition_commands(start)
            # Git reused this administrative pathname for some other checkout.
            other = self.area / "elsewhere" / self.source.name
            other.parent.mkdir()
            self.git(self.root, "worktree", "add", "--detach", str(other), self.base)
            self.assertEqual(Path(self.git(other, "rev-parse", "--absolute-git-dir")), self.admin)
            start = len(self.git_calls.read_text().splitlines())
            blocked = self.retrospective(evidence, expected=2)
            self.assertIn("requires fresh absence", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
            self.assert_no_disposition_commands(start)

    def register_exact(self):
        scope = self.present_preview()["decision_scope"]
        owner = self.owner(scope, "Owner grants only the original merged artifacts")
        path = self.cli_input("registered-owner.json", owner)
        self.cli_lifecycle("post-merge-cleanup", "--decision", path)
        return path

    def test_dispatch_rechecks_identity_after_persisting_intent(self):
        with self.landing_world():
            self.merged_for_retention()
            decision = self.register_exact()
            worktree_id = self.registry.get("fixture")["cleanup"]["inventory"][0]["id"]
            persist = self.life._persist
            git_start = None
            displaced = self.area / "displaced-original"

            def replace_after_intent(registry, flight, binding, event=None, *args, **kwargs):
                nonlocal git_start
                result = persist(registry, flight, binding, event, *args, **kwargs)
                if event and event["event"] == "intent" and event["artifact_id"] == worktree_id:
                    self.git(self.root, "worktree", "move", str(self.source), str(displaced))
                    self.git(displaced, "switch", "--detach", self.head)
                    self.git(self.root, "worktree", "add", str(self.source), self.topic)
                    git_start = len(self.git_calls.read_text().splitlines())
                return result

            with patch.object(self.life, "_persist", side_effect=replace_after_intent):
                result = self.finish()
            self.assertIsNotNone(git_start, result)
            self.assertTrue(self.source.is_dir())
            self.assertTrue(displaced.is_dir())
            self.assert_no_disposition_commands(git_start)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "merged")
            outcomes = [row for row in self.registry.get("fixture")["cleanup"]["operations"] if row["event"] == "outcome"]
            self.assertEqual([row["state"] for row in outcomes], ["unknown"])
            self.assertFalse(outcomes[0]["attempted"])
            replay = self.cli_lifecycle("post-merge-cleanup", "--decision", decision, expected=2)
            self.assertEqual(replay["status"], "blocked")
            self.git(self.root, "worktree", "remove", str(self.source))
            self.git(self.root, "worktree", "remove", str(displaced))
            self.git(self.root, "update-ref", "-d", self.ref, self.head)
            self.git(self.root, "push", "--quiet", "origin", ":" + self.ref)
            result = self.finish()
            self.assertEqual(result["status"], "merged with cleanup pending", result)
            self.assertIn("without recorded dispatch", " ".join(result["blockers"]))
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "merged")

    def test_staging_preserves_replacement_after_last_original_path_check(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            git = self.life._git
            displaced = self.area / "original-after-swap"
            replacement_admin = None
            removed_paths = []

            def replace_before_native_move(root, *args, **kwargs):
                nonlocal replacement_admin
                touches_original = ((args[:2] == ("worktree", "move") and args[-2] == str(self.source))
                                    or (args[:2] == ("worktree", "remove") and args[-1] == str(self.source)))
                if touches_original and replacement_admin is None:
                    self.git(self.root, "worktree", "move", str(self.source), str(displaced))
                    self.git(displaced, "switch", "--detach", self.head)
                    self.git(self.root, "worktree", "add", str(self.source), self.topic)
                    replacement_admin = self.git(self.source, "rev-parse", "--absolute-git-dir")
                if args[:2] == ("worktree", "remove"):
                    removed_paths.append(args[-1])
                return git(root, *args, **kwargs)

            with patch.object(self.life, "_git", side_effect=replace_before_native_move):
                result = self.finish()
            self.assertEqual(result["status"], "merged with cleanup pending", result)
            self.assertIsNotNone(replacement_admin)
            self.assertFalse(removed_paths)
            self.assertTrue(displaced.is_dir())
            self.assertEqual(self.git(self.source, "rev-parse", "--absolute-git-dir"), replacement_admin)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "merged")

    def test_unavailable_dispatch_readback_requires_verified_retry(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            git = self.life._git
            remove = getattr(self.life, "_post_merge_remove", None)
            worktrees = self.life.launch_detection._worktrees
            unavailable = False

            def remove_without_response(root, *arguments, **options):
                nonlocal unavailable
                result = git(root, *arguments, **options)
                if arguments[:2] == ("worktree", "remove"):
                    unavailable = True
                    raise self.life.LifecycleError("Fixture loses the native command response")
                return result

            def observe(root):
                if unavailable:
                    raise self.life.LifecycleError("Fixture cannot observe Git registrations")
                return worktrees(root)

            def remove_without_readback(*args):
                nonlocal unavailable
                remove(*args)
                unavailable = True
                raise self.life.LifecycleError("Fixture loses the removal response")

            with (patch.object(self.life, "_git", side_effect=remove_without_response),
                  patch.object(self.life, "_post_merge_remove", side_effect=remove_without_readback, create=True),
                  patch.object(self.life.launch_detection, "_worktrees", side_effect=observe)):
                result = self.finish()
            self.assertEqual(result["status"], "merged with cleanup pending", result)
            outcomes = [row for row in self.registry.get("fixture")["cleanup"]["operations"] if row["event"] == "outcome"]
            self.assertEqual([row["state"] for row in outcomes], ["unknown"])
            self.assertTrue(outcomes[0]["attempted"])
            retry = self.finish()
            self.assertEqual(retry["status"], "cleanup complete", retry)
            outcomes = [row for row in self.registry.get("fixture")["cleanup"]["operations"] if row["event"] == "outcome"]
            self.assertEqual([row["state"] for row in outcomes if row["artifact_id"] == outcomes[0]["artifact_id"]],
                             ["unknown", "already_absent"])

    def test_retry_restores_verified_staging_after_interruption(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            persist = self.life._persist

            def interrupt_before_dispatch(registry, flight, binding, event=None, *args, **kwargs):
                if event and event["event"] in ("dispatch_ready", "dispatch") and event.get("stage"):
                    raise KeyboardInterrupt("Fixture stops after staging and before recording dispatch")
                return persist(registry, flight, binding, event, *args, **kwargs)

            with patch.object(self.life, "_persist", side_effect=interrupt_before_dispatch), self.assertRaises(KeyboardInterrupt):
                self.finish()
            events = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertEqual([event["event"] for event in events], ["intent"])
            stage = Path(events[0]["stage"]["path"])
            self.assertTrue(stage.is_dir())
            self.assertFalse(self.source.exists())
            self.assertEqual(Path(self.git(stage, "rev-parse", "--absolute-git-dir")), self.admin)
            result = self.finish()
            self.assertEqual(result["status"], "cleanup complete", result)
            self.assert_worker_absent()
            self.assertFalse(stage.parent.exists())

    def test_ready_marker_guards_the_staged_path_against_a_replacement(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            git = self.life._git
            remove = getattr(self.life, "_post_merge_remove", None)
            spare = self.area / "replacement"
            displaced = self.area / "displaced-original"
            self.git(self.root, "worktree", "add", "--detach", str(spare), self.head)
            spare_admin = Path(self.git(spare, "rev-parse", "--absolute-git-dir"))
            attempts = []

            def try_swap_after_ready(stage):
                ready = self.registry.get("fixture")["cleanup"]["operations"][-1]
                self.assertEqual(ready["event"], "dispatch_ready")
                self.assertFalse(ready["attempted"])
                for intervention in (("move", str(stage), str(displaced)),
                                     ("add", "--detach", str(stage), self.head)):
                    result = subprocess.run(["git", "-C", str(self.root), "worktree", *intervention],
                                            env=self.env, capture_output=True, text=True, check=False)
                    attempts.append(result.returncode)
                self.assertEqual(self.git(stage, "rev-parse", "--absolute-git-dir"), str(self.admin))

            def compete_with_git(root, *args, **kwargs):
                if args[:2] == ("worktree", "remove"):
                    try_swap_after_ready(Path(args[-1]))
                return git(root, *args, **kwargs)

            def compete_with_remove(record, item, stage, *args):
                try_swap_after_ready(Path(stage["path"]))
                return remove(record, item, stage, *args)

            with (patch.object(self.life, "_git", side_effect=compete_with_git),
                  patch.object(self.life, "_post_merge_remove", side_effect=compete_with_remove, create=True)):
                result = self.finish()
            self.assertEqual(len(attempts), 2)
            self.assertTrue(all(attempts))
            self.assertEqual(result["status"], "cleanup complete", result)
            self.assertTrue(spare_admin.is_dir())
            self.assertEqual(self.git(spare, "rev-parse", "HEAD"), self.head)
            self.assertFalse(displaced.exists())

    def test_interruption_after_ready_marker_cannot_claim_external_removal(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            persist = self.life._persist

            def stop_after_ready(registry, flight, binding, event=None, *args, **kwargs):
                result = persist(registry, flight, binding, event, *args, **kwargs)
                if event and event["event"] in ("dispatch_ready", "dispatch") and event.get("stage"):
                    raise KeyboardInterrupt("Fixture stops after durable readiness before process launch")
                return result

            with patch.object(self.life, "_persist", side_effect=stop_after_ready), self.assertRaises(KeyboardInterrupt):
                self.finish()
            events = self.registry.get("fixture")["cleanup"]["operations"]
            self.git(self.root, "worktree", "remove", events[-1]["stage"]["path"])
            result = self.finish()
            self.assertEqual(result["status"], "merged with cleanup pending", result)
            self.assertIn("without recorded dispatch", " ".join(result["blockers"]))
            self.assertEqual([event["event"] for event in events], ["intent", "dispatch_ready"])
            self.assertFalse(events[-1]["attempted"])
            self.assertEqual(self.local_tip(), self.head)
            self.assertEqual(self.remote_tip(), self.head)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "merged")

    def test_recreated_staging_path_after_ready_marker_is_preserved(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            persist = self.life._persist
            replacement = None
            detached = self.area / "moved-staging"

            def replace_stage_parent(registry, flight, binding, event=None, *args, **kwargs):
                nonlocal replacement
                result = persist(registry, flight, binding, event, *args, **kwargs)
                if event and event["event"] in ("dispatch_ready", "dispatch") and event.get("stage"):
                    stage = Path(event["stage"]["path"])
                    stage.parent.rename(detached)
                    stage.parent.mkdir(mode=0o700)
                    self.git(self.root, "worktree", "repair", str(detached / stage.name))
                    self.git(self.root, "worktree", "add", "--detach", str(stage), self.head)
                    replacement = stage
                return result

            with patch.object(self.life, "_persist", side_effect=replace_stage_parent):
                result = self.finish()
            self.assertIsNotNone(replacement, result)
            self.assertTrue(replacement.is_dir())
            self.assertNotEqual(Path(self.git(replacement, "rev-parse", "--absolute-git-dir")), self.admin)
            self.assertEqual(Path(self.git(detached / replacement.name, "rev-parse", "--absolute-git-dir")), self.admin)
            self.assertEqual(result["status"], "merged with cleanup pending", result)
            events = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertEqual([event["event"] for event in events], ["intent", "dispatch_ready", "outcome"])
            self.assertFalse(events[-1]["attempted"])
            self.assertEqual(self.remote_tip(), self.head)

    def test_invalid_or_protected_direct_apply_cannot_restore_staged_worker(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            persist = self.life._persist

            def stop_before_ready(registry, flight, binding, event=None, *args, **kwargs):
                if event and event["event"] in ("dispatch_ready", "dispatch") and event.get("stage"):
                    raise KeyboardInterrupt("Fixture leaves the verified worker staged")
                return persist(registry, flight, binding, event, *args, **kwargs)

            with patch.object(self.life, "_persist", side_effect=stop_before_ready), self.assertRaises(KeyboardInterrupt):
                self.finish()
            events = self.registry.get("fixture")["cleanup"]["operations"]
            stage = Path(events[0]["stage"]["path"])
            arguments = {"client_state": self.client_state, "preservation": self.saved_assets}
            plan = self.life.plan(self.root, self.registry, "fixture", policy=self.policy, **arguments)
            with self.assertRaisesRegex(ValueError, "plan identities changed"):
                self.life.apply(self.root, self.registry, "fixture", dict(plan, plan_sha256="0" * 64),
                                policy=self.policy, **arguments)
            policy = dict(self.policy, protected_branches=[*self.policy["protected_branches"], self.topic])
            result = self.life.apply(self.root, self.registry, "fixture", plan, policy=policy, **arguments)
            self.assertIn("protected", " ".join(result["blockers"]))
            self.assertFalse(self.source.exists())
            self.assertEqual(self.git(stage, "rev-parse", "--absolute-git-dir"), str(self.admin))
            self.assertEqual(self.registry.get("fixture")["cleanup"]["operations"], events)
            self.assertEqual(self.finish()["status"], "cleanup complete")

    def test_staging_parent_swap_at_native_entry_preserves_replacement(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            native_git = self.life._git
            remove = getattr(self.life, "_post_merge_remove", None)
            replacement = None
            moved = self.area / "native-entry-staging-swap"

            def swap(path):
                nonlocal replacement
                ready = self.registry.get("fixture")["cleanup"]["operations"][-1]
                self.assertEqual(ready["event"], "dispatch_ready")
                path.parent.rename(moved)
                path.parent.mkdir(mode=0o700)
                self.git(self.root, "worktree", "repair", str(moved / path.name))
                self.git(self.root, "worktree", "add", "--detach", str(path), self.head)
                replacement = (path, Path(self.git(path, "rev-parse", "--absolute-git-dir")))

            def replace_at_old_git_entry(root, *args, **kwargs):
                if args[:2] == ("worktree", "remove"):
                    swap(Path(args[-1]))
                return native_git(root, *args, **kwargs)

            def replace_at_remove_entry(record, item, stage, *args):
                swap(Path(stage["path"]))
                return remove(record, item, stage, *args)

            with (patch.object(self.life, "_git", side_effect=replace_at_old_git_entry),
                  patch.object(self.life, "_post_merge_remove", side_effect=replace_at_remove_entry, create=True)):
                result = self.finish()
            self.assertIsNotNone(replacement, result)
            path, admin = replacement
            self.assertTrue(path.is_dir(), "The replacement checkout must survive native entry")
            self.assertTrue(admin.is_dir(), "The replacement registration must survive native entry")
            self.assertEqual(self.git(path, "rev-parse", "HEAD"), self.head)
            self.assertEqual(self.git(moved / path.name, "rev-parse", "--absolute-git-dir"), str(self.admin))
            self.assertEqual(self.local_tip(), self.head)
            self.assertEqual(self.remote_tip(), self.head)
            self.assertEqual(result["status"], "merged with cleanup pending", result)
            events = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertFalse(any(event["event"] == "dispatch" for event in events))
            self.assertFalse(events[-1]["attempted"])
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "merged")

    def test_opened_removal_parent_cannot_redirect_cleanup(self):
        with self.landing_world():
            self.merged_for_retention()
            self.register_exact()
            remove = getattr(self.life, "_remove_bound_directory", None)
            replacement = None
            moved = self.area / "swapped-after-open"

            def replace_after_open(parent, name, fd, attempted):
                nonlocal replacement
                if name == "worker" and replacement is None:
                    ready = self.registry.get("fixture")["cleanup"]["operations"][-1]
                    stage = Path(ready["stage"]["path"])
                    stage.parent.rename(moved)
                    stage.parent.mkdir(mode=0o700)
                    self.git(self.root, "worktree", "repair", str(moved / name))
                    self.git(self.root, "worktree", "add", "--detach", str(stage), self.head)
                    replacement = (stage, Path(self.git(stage, "rev-parse", "--absolute-git-dir")))
                return remove(parent, name, fd, attempted)

            with patch.object(self.life, "_remove_bound_directory", side_effect=replace_after_open, create=True):
                result = self.finish()
            self.assertIsNotNone(replacement, result)
            stage, admin = replacement
            self.assertEqual(self.git(stage, "rev-parse", "HEAD"), self.head)
            self.assertTrue(admin.is_dir())
            self.assertFalse((moved / stage.name).exists())
            self.assertFalse(self.admin.exists())
            self.assertEqual(result["status"], "merged with cleanup pending", result)
            self.assertEqual(self.local_tip(), self.head)
            self.assertEqual(self.remote_tip(), self.head)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "merged")

    def test_registered_replay_rejects_recreated_ref(self):
        with self.landing_world():
            self.merged_for_retention()
            decision = self.register_exact()
            self.assertEqual(self.finish()["status"], "cleanup complete")
            self.git(self.root, "push", "--quiet", "origin", self.head + ":" + self.ref)
            start = len(self.git_calls.read_text().splitlines())
            replay = self.cli_lifecycle("post-merge-cleanup", "--decision", decision, expected=2)
            self.assertIn("reappeared", " ".join(replay["blockers"]))
            self.assertEqual(self.finish()["status"], "merged with cleanup pending")
            self.assertEqual(self.remote_tip(), self.head)
            self.assert_no_disposition_commands(start)

    def test_registered_replay_reports_unknown_or_missing_remote_ref(self):
        with self.landing_world():
            self.merged_for_retention()
            decision = self.register_exact()
            self.assertTrue(self.cli_lifecycle("post-merge-cleanup", "--decision", decision)["idempotent"])
            advertised = self.life._advertised

            def unavailable(root, endpoint, reference):
                if reference == self.ref:
                    raise self.life.LifecycleError("Fixture remote topic is unavailable")
                return advertised(root, endpoint, reference)

            with patch.object(self.life, "_advertised", side_effect=unavailable):
                result = self.life.post_merge_cleanup(self.root, self.registry, "fixture")
            self.assertEqual(result["status"], "blocked", result)
            self.assertIn("remote topic is unavailable", " ".join(result["blockers"]))
            self.git(self.root, "push", "--quiet", "origin", ":" + self.ref)
            start = len(self.git_calls.read_text().splitlines())
            result = self.cli_lifecycle("post-merge-cleanup", "--decision", decision, expected=2)
            self.assertIn("without recorded dispatch", " ".join(result["blockers"]))
            self.assertFalse(self.registry.get("fixture")["cleanup"]["operations"])
            self.assert_no_disposition_commands(start)

    def test_historical_remote_provenance_and_event_limits(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            named_readback = self.area / "named-origin.tsv"
            named_readback.write_text(self.git(self.root, "ls-remote", "--refs", "origin", self.ref) + "\n")
            mirror = self.area / "historical-mirror.git"
            self.git(self.root, "init", "--bare", str(mirror))
            self.git(self.root, "push", str(mirror), self.head + ":" + self.ref)
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())
            pointer = evidence["pre_removal"]
            observation = json.loads(Path(pointer["reference"]).read_text())
            for update in ({"endpoint": "https://github.com/mirror/repo.git"}, {"remote_ref": "refs/heads/same-oid"}):
                with self.subTest(update=update):
                    evidence["pre_removal"] = self.evidence("wrong-remote.json", dict(observation, **update))
                    result = self.retrospective(evidence, expected=2)
                    self.assertIn("exact remote endpoint/ref", " ".join(result["blockers"]))
            endpoint_capture = json.loads(Path(observation["remote_readback"]["reference"]).read_text())
            mirror_readback = self.area / "historical-mirror.tsv"
            mirror_readback.write_text(self.git(self.root, "ls-remote", "--refs", str(mirror), self.ref) + "\n")
            self.assertEqual(self.pointer(mirror_readback)["sha256"], endpoint_capture["stdout"]["sha256"])
            mirror_capture = self.evidence("mirror-capture.json", dict(endpoint_capture, stdout=self.pointer(mirror_readback),
                argv=["git", "ls-remote", "--refs", str(mirror), self.ref]))
            evidence["pre_removal"] = self.evidence("mirror-observation.json", dict(observation, remote_readback=mirror_capture,
                                                  observations=[self.pointer(mirror_readback)]))
            self.assertIn("different remote endpoint", " ".join(self.retrospective(evidence, expected=2)["blockers"]))
            without_observations = {key: value for key, value in observation.items()
                                    if key not in ("remote_readback", "observations")}
            for missing in (without_observations, dict(observation, remote_readback=None, observations=[])):
                with self.subTest(missing=list(missing)):
                    evidence["pre_removal"] = self.evidence("without-remote-readback.json", missing)
                    result = self.retrospective(evidence, expected=2)
                    self.assertIn("original remote ref readback", " ".join(result["blockers"]))
            origin_binding = self.evidence("original-landing-binding.json", {"repository": original["repository"],
                "preparation": original["landing"]["merged_preparation"], "delivery": original["landing"]["verified_delivery"]})
            named = dict(endpoint_capture, argv=["git", "ls-remote", "--refs", "origin", self.ref],
                         stdout=self.pointer(named_readback), origin_binding=origin_binding)
            named_capture = self.evidence("named-origin-capture.json", named)
            evidence["pre_removal"] = self.evidence("named-origin-observation.json", dict(observation, remote_readback=named_capture))
            named_preview = self.retrospective(evidence)
            self.assertEqual(named_preview["evidence"]["historical_remote_readback"]["method"], "recorded_origin")
            self.assertEqual(len(named_preview["acknowledgeable_gaps"]), 7)
            self.assertTrue(any(gap.endswith(":historical_origin_resolution") for gap in named_preview["acknowledgeable_gaps"]))
            evidence["pre_removal"] = pointer
            backup_pointer = evidence["original_worktree"]
            backup = json.loads(Path(backup_pointer["reference"]).read_text())
            wrong_git = b"gitdir: /different/worktree\n"
            archive = self.area / "wrong-worktree.tar"
            entry = tarfile.TarInfo(".git")
            entry.size = len(wrong_git)
            with tarfile.open(archive, "w") as stream:
                stream.addfile(entry, io.BytesIO(wrong_git))
            manifest = self.evidence("wrong-git-manifest.json", {"flight": "fixture", "source_head": self.head,
                "files": [{"path": ".git", "mode": entry.mode, "sha256": hashlib.sha256(wrong_git).hexdigest()}]})
            wrong_backup = dict(backup, manifest=manifest, archive={"reference": str(archive),
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()})
            evidence["original_worktree"] = self.evidence("wrong-worktree.json", wrong_backup)
            self.assertIn("captured .git pointer", " ".join(self.retrospective(evidence, expected=2)["blockers"]))
            evidence["original_worktree"] = backup_pointer
            timeline = json.loads(self.deletion_timeline.read_text())
            items = timeline["data"]["repository"]["pullRequest"]["timelineItems"]
            items["pageInfo"]["hasNextPage"] = True
            self.deletion_timeline.write_text(json.dumps(timeline))
            self.assertIn("remote deletion history is unavailable", " ".join(self.retrospective(evidence, expected=2)["blockers"]))
            items["pageInfo"]["hasNextPage"] = False
            self.deletion_timeline.write_text(json.dumps(timeline))
            self.assertEqual(self.retrospective(evidence)["artifacts"][2]["provider_deletion"]["actor"], "provider-user")
            items["nodes"].append({"__typename": "HeadRefRestoredEvent", "createdAt": "2026-12-13T00:00:00Z"})
            self.deletion_timeline.write_text(json.dumps(timeline))
            self.assertIsNone(self.retrospective(evidence)["artifacts"][2]["provider_deletion"])
            self.assertEqual(self.registry.get("fixture"), original)
            self.assert_no_disposition_commands(start)
