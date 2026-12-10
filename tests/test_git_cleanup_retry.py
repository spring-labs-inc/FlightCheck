"""Ordinary Git retry witnesses with a disposable worker and remote."""

import copy
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from disposition_cases import DispositionCases


class GitCleanupRetryTests(DispositionCases, unittest.TestCase):
    changed_output = "ignored-private/build.bin"
    added_output = "ignored-private/retry.log"
    removed_output = "ignored-private/first-attempt.tmp"

    def inventory(self, **kwargs):
        items = super().inventory(**kwargs)
        for item in items:
            if item["kind"] == "worktree":
                item["owned_ignored_prefixes"].extend((self.changed_output, self.added_output, self.removed_output))
        return items

    def test_git_retry_binds_refreshed_preservation_before_removal(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                self._exercise_verified_retry(legacy)
        for git_managed in (False, True):
            with self.subTest(blocked="ambiguous" if git_managed else "native"):
                self._exercise_blocked_retry(git_managed)

    def _persist_legacy_intent(self, *, attempted):
        persist = self.life._persist

        def save(registry, flight, binding, event, delivery, **options):
            if event is not None and event["event"] == "intent" and "route" in event:
                event = dict(event, attempted=attempted)
                del event["route"]
            return persist(registry, flight, binding, event, delivery, **options)

        return patch.object(self.life, "_persist", side_effect=save)

    def _exercise_verified_retry(self, legacy):
        with self.disposition_world(git_managed=True, retention=False):
            changed = self.source / self.changed_output
            added = self.source / self.added_output
            removed_early = self.source / self.removed_output
            changed.parent.mkdir()
            changed.write_bytes(b"original generated output")
            removed_early.write_bytes(b"output disposed in the first attempt")
            retained = self.area / "retained-cache"
            retained.write_bytes(b"outside the owner inventory")
            self.saved_assets = self.preservation(extra=(self.changed_output, self.removed_output))
            manifest = Path(self.saved_assets["producer"]["reference"])
            provenance = json.loads(manifest.read_bytes())
            provenance["retained_outputs"] = [str(retained)]
            manifest.write_text(json.dumps(provenance))
            self.saved_assets["producer"]["sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
            original_receipt = copy.deepcopy(self.saved_assets)
            admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
            ref = "refs/heads/" + self.topic
            original_git = self.life._git
            frozen = self.plan()
            worker_id = self.row(frozen, "worktree")["id"]
            remote_id = self.row(frozen, "remote_branch")["id"]
            dispatched = []
            remote_deletions = []

            def observe_dispatch(root, *arguments, **options):
                if arguments == ("worktree", "remove", "--", str(self.source)):
                    record = self.registry.get("fixture")
                    dispatched.append((record, self.source.is_dir(), changed.read_bytes()))
                    if len(dispatched) == 1:
                        removed_early.unlink()
                        return subprocess.CompletedProcess(arguments, 1, b"", b"fixture Git refused first removal")
                if arguments[0] == "push" and arguments[-1] == ":" + ref:
                    remote_deletions.append(arguments)
                return original_git(root, *arguments, **options)

            with patch.object(self.life, "_git", side_effect=observe_dispatch):
                with self._persist_legacy_intent(attempted=True) if legacy else nullcontext():
                    first = self.apply(frozen)
                self.assertFalse(first["cleanup_complete"], first)
                self.assertTrue(admin.is_dir())
                self.assertFalse(removed_early.exists())
                self.assertEqual(self.git(self.root, "rev-parse", ref), self.head)
                self.assertIsNone(self.remote_tip())
                self.assertEqual(self.row(first, "worktree")["last_operation"]["state"], "failed")
                self.assertEqual(len(remote_deletions), 1)
                first_cleanup = self.registry.get("fixture")["cleanup"]
                first_events = first_cleanup["operations"]
                self.assertEqual(first_cleanup["frozen_binding"], frozen["binding"])
                self.assertEqual(first_events[0].get("route"), None if legacy else "git")
                self.assertIs(first_events[0]["attempted"], True)

                refreshed_contents = {self.changed_output: b"new bytes after first refusal",
                                      self.added_output: b"new scoped retry log"}
                changed.write_bytes(refreshed_contents[self.changed_output])
                added.write_bytes(refreshed_contents[self.added_output])
                new_evidence = self.area / "retry-evidence"
                new_evidence.mkdir(mode=0o700)
                with patch.object(self, "area", new_evidence):
                    self.saved_assets = self.preservation(extra=tuple(refreshed_contents))
                refreshed_copies = {entry["path"]: entry for entry in self.saved_assets["files"]}

                finished = self.apply(frozen)
                self.assertEqual(len(dispatched), 2)
                self.assertFalse(self.source.exists())
                self.assertFalse(admin.exists())
                self.run_git(self.root, "show-ref", "--verify", "--quiet", ref, expected=1)
                self.assertIsNone(self.remote_tip())
                saved_before_second, checkout_present, source_bytes = dispatched[1]
                self.assertTrue(checkout_present)
                self.assertEqual(source_bytes, refreshed_contents[self.changed_output])
                second_cleanup = saved_before_second["cleanup"]
                self.assertEqual(second_cleanup["frozen_binding"], frozen["binding"])
                self.assertEqual(second_cleanup["operations"][:len(first_events)], first_events)
                intents = [event for event in second_cleanup["operations"]
                           if event["artifact_id"] == worker_id and event["event"] == "intent"]
                self.assertEqual(len(intents), 2, "Refreshed preservation must be durable before Git removes the worker")
                self.assertEqual(intents[0]["operation_id"], intents[1]["operation_id"])
                self.assertEqual({event["expected_oid"] for event in intents}, {self.head})
                self.assertEqual(intents[1]["preservation"]["files"], list(refreshed_copies.values()))

                self.assertTrue(finished["cleanup_complete"], finished)
                outputs = {entry["path"]: entry for entry in self.row(finished, "worktree")["outputs"]}
                for name, contents in refreshed_contents.items():
                    row = outputs[name]
                    self.assertEqual(row["state"], "absent")
                    self.assertEqual(row["copy"], refreshed_copies[name]["copy"])
                    self.assertEqual(Path(row["copy"]).read_bytes(), contents)
                    self.assertEqual(row["sha256"], hashlib.sha256(contents).hexdigest())
                old_copy = next(row["copy"] for row in original_receipt["files"] if row["path"] == self.changed_output)
                self.assertEqual(Path(old_copy).read_bytes(), b"original generated output")
                self.assertEqual(outputs[self.removed_output]["state"], "absent")
                self.assertEqual(Path(outputs[self.removed_output]["copy"]).read_bytes(),
                                 b"output disposed in the first attempt")
                self.assertEqual(outputs[str(retained)]["state"], "outside_scope")
                self.assertEqual(retained.read_bytes(), b"outside the owner inventory")
                release = self.guard.release(self.registry, "fixture", "Accept refreshed fixture cleanup",
                                             policy=self.policy, control_checkout=self.root)
                self.assertEqual(release["status"], "released")
                closed = self.registry.get("fixture")
                self.assertTrue(closed["cleanup"]["closure"]["cleanup_complete"])
                self.assertEqual(self.row(closed["cleanup"]["closure"], "worktree")["outputs"], list(outputs.values()))
                self.saved_assets = None
                self.assertTrue(self.apply(frozen)["cleanup_complete"])
                self.assertEqual(self.registry.get("fixture"), closed)
                self.assertEqual([event for event in closed["cleanup"]["operations"] if event["artifact_id"] == remote_id],
                                 [event for event in first_events if event["artifact_id"] == remote_id])
                self.assertEqual(len(dispatched), 2)
                self.assertEqual(len(remote_deletions), 1)

    def _exercise_blocked_retry(self, git_managed):
        with self.disposition_world(git_managed=git_managed, retention=False):
            output = self.source / self.changed_output
            output.parent.mkdir()
            output.write_bytes(b"original private output")
            self.saved_assets = self.preservation(extra=(self.changed_output,))
            admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
            ref = "refs/heads/" + self.topic
            frozen = self.plan()
            artifact_id = self.row(frozen, "worktree")["id"]
            original_git = self.life._git

            def refuse_git(root, *arguments, **options):
                if arguments == ("worktree", "remove", "--", str(self.source)):
                    return subprocess.CompletedProcess(arguments, 1, b"", b"fixture Git refused the first attempt")
                return original_git(root, *arguments, **options)

            def refuse_native(request):
                return dict(request, success=False, error="fixture native removal refused")

            with self._persist_legacy_intent(attempted=not git_managed), patch.object(self.life, "_git", side_effect=refuse_git):
                self.apply(frozen, artifact_id=artifact_id, native_cleanup=refuse_native)
            original = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertNotIn("route", original[0])
            self.assertIs(original[0]["attempted"], not git_managed)
            self.assertEqual(self.remote_tip(), self.head)

            output.write_bytes(b"changed private output")
            evidence = self.area / "retry-evidence"
            evidence.mkdir(mode=0o700)
            with patch.object(self, "area", evidence):
                self.saved_assets = self.preservation(extra=(self.changed_output,))
            native_requests = []
            result = self.apply(frozen, native_cleanup=native_requests.append)
            self.assertEqual(native_requests, [])
            self.assertTrue(self.source.is_dir())
            self.assertTrue(admin.is_dir())
            self.assertEqual(output.read_bytes(), b"changed private output")
            self.assertEqual(self.git(self.root, "rev-parse", ref), self.head)
            self.assertIsNone(self.remote_tip())
            self.assertFalse(result["cleanup_complete"], result)
            self.assertEqual(self.row(result, "worktree")["state"], "retained")
            self.assertEqual(self.row(result, "local_branch")["reason_code"], "checked_out")
            operations = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertEqual([event for event in operations if event["artifact_id"] == artifact_id], original)
