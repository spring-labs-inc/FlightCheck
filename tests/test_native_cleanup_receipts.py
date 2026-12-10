"""Native cleanup accounting against disposable Git worktrees and a bare remote."""

import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from lifecycle_cases import LifecycleCases


class NativeCleanupReceiptTests(LifecycleCases, unittest.TestCase):
    outputs = ("ignored-private/build.bin", "ignored-private/run.log")

    def inventory(self, **kwargs):
        items = super().inventory(**kwargs)
        for item in items:
            if item["kind"] == "worktree":
                item["owned_ignored_prefixes"].extend(self.outputs)
        return items

    def cleanup_commands(self):
        commands = (json.loads(line)["args"] for line in self.git_calls.read_text().splitlines())
        return [args for args in commands if ("worktree" in args and "remove" in args)
                or ("update-ref" in args and "-d" in args)
                or ("push" in args and any(arg.startswith(":refs/heads/") for arg in args))]

    def test_partial_native_removal_retains_output_accounting(self):
        for remove_all in (False, True):
            with self.subTest(remove_all=remove_all), self.world():
                neighbor = self.worktree(self.area / "active-neighbor", "active-neighbor")
                self.registry.save(self.record(neighbor, flight="active-neighbor"),
                                   expected_revision=self.registry.read()["revision"])
                retained = neighbor / "ignored-private/retained-cache.bin"
                retained.parent.mkdir()
                retained.write_bytes(b"external cache outside the owner's grant")
                for name in self.outputs:
                    path = self.source / name
                    path.parent.mkdir(exist_ok=True)
                    path.write_bytes(name.encode())
                self.saved_assets = self.preservation(extra=self.outputs)
                manifest = Path(self.saved_assets["producer"]["reference"])
                producer = json.loads(manifest.read_bytes())
                producer["retained_outputs"] = [str(retained)]
                manifest.write_text(json.dumps(producer))
                self.saved_assets["producer"]["sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
                copies = {row["path"]: row for row in self.saved_assets["files"]}
                removed = set(copies) if remove_all else {self.outputs[0]}
                admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
                frozen = self.plan()
                invocations = []

                def partial(request):
                    invocations.append(request)
                    for name in removed:
                        (self.source / name).unlink()
                    return dict(request, success=False, error="Fixture native removal stopped partway")

                result = self.apply(frozen, native_cleanup=partial)
                operations = self.registry.get("fixture")["cleanup"]["operations"]
                commands = self.cleanup_commands()
                self.saved_assets = None  # Only the bound pre-action receipt remains.
                retry = self.apply(frozen, native_cleanup=partial)
                self.assertEqual(self.registry.get("fixture")["cleanup"]["operations"], operations)
                self.assertEqual(self.cleanup_commands(), commands)
                self.assertEqual(len(invocations), 1)
                self.assertTrue(self.source.is_dir())
                self.assertTrue(admin.is_dir())
                self.assertEqual(self.git(self.root, "rev-parse", "refs/heads/" + self.topic), self.head)
                self.assertIsNone(self.remote_tip())
                for observed in (result, retry):
                    worktree = self.row(observed, "worktree")
                    self.assertFalse(observed["cleanup_complete"])
                    self.assertEqual(worktree["state"], "retained")
                    outputs = {row["path"]: row for row in worktree.get("outputs", [])}
                    self.assertEqual(set(outputs), set(copies) | {str(retained)})
                    for name, original in copies.items():
                        self.assertEqual(outputs[name]["state"], "absent" if name in removed else "retained")
                        self.assertEqual(outputs[name]["sha256"], original["sha256"])
                        self.assertEqual(hashlib.sha256(Path(original["copy"]).read_bytes()).hexdigest(),
                                         original["sha256"])
                        self.assertEqual((self.source / name).exists(), name not in removed)
                    self.assertEqual(outputs[str(retained)]["state"], "outside_scope")
                    self.assertIn("active flight", outputs[str(retained)]["reason"])
                self.assertEqual(retained.read_bytes(), b"external cache outside the owner's grant")
                if remove_all:
                    unsafe_parent = self.source / "ignored-private"
                    unsafe_parent.rmdir()
                    unsafe_parent.symlink_to(retained.parent, target_is_directory=True)
                    linked = self.apply(frozen, native_cleanup=partial)
                    outputs = {row["path"]: row for row in self.row(linked, "worktree")["outputs"]}
                    for name in self.outputs:
                        self.assertEqual(outputs[name]["state"], "unknown")
                    self.assertTrue(unsafe_parent.is_symlink())
                    self.assertEqual(self.cleanup_commands(), commands)

    def test_conflicting_ack_after_verified_native_success(self):
        with self.subTest(interleaving="conflicting receipt after success"):
            self._exercise_conflicting_acknowledgements()
        with self.subTest(interleaving="callback timeout after release"):
            self._exercise_timeout_after_release()
        for response in ("timeout", "refusal", "success"):
            with self.subTest(interleaving="retained release before native " + response):
                self._exercise_native_response_after_retained_release(response)

    def _exercise_conflicting_acknowledgements(self):
        with self.world():
            admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
            plan = self.plan()
            pending = self.apply(plan)
            request = pending["request"]
            artifact = request["artifact_id"]
            self.assertTrue(admin.is_dir())

            def acknowledge(receipt):
                return self.life.acknowledge_native(self.root, self.registry, "fixture", plan, artifact, receipt)

            def outcomes():
                return [row for row in self.registry.get("fixture")["cleanup"]["operations"]
                        if row.get("artifact_id") == artifact and row["event"] == "native_ack"]

            failure = dict(request, success=False, error="Initial native attempt refused")
            self.assertFalse(acknowledge(failure)["ready"])
            self.assertEqual(outcomes()[-1]["operation_state"], "failed")
            successful = self.remove_native(request)
            self.assertTrue(acknowledge(successful)["ready"])
            self.assertFalse(self.source.exists())
            self.assertFalse(admin.exists())
            before_conflict = outcomes()
            self.assertEqual(before_conflict[-1]["state"], "removed")
            done = self.apply(plan)
            self.assertTrue(done["cleanup_complete"], done)
            commands = self.cleanup_commands()

            for conflicting in (failure, dict(successful, operation_id="other-request"),
                                dict(successful, success=None)):
                with self.subTest(conflicting=conflicting):
                    rejected = acknowledge(conflicting)
                    self.assertFalse(rejected["ready"])
                    self.assertEqual(outcomes(), before_conflict, "A conflicting receipt superseded verified success")
                    self.assertEqual(rejected["artifacts"][0]["state"], "removed")
                    events = self.registry.get("fixture")["cleanup"]["operations"]
                    self.assertEqual(events[-1]["event"], "native_ack_rejected")
                    unchanged = self.apply(plan)
                    self.assertTrue(unchanged["cleanup_complete"], unchanged)
                    self.assertEqual(self.row(unchanged, "worktree")["last_operation"], before_conflict[-1])
                    self.assertEqual(self.cleanup_commands(), commands)
            events = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertTrue(acknowledge(successful)["ready"])
            self.assertEqual(self.registry.get("fixture")["cleanup"]["operations"], events)

            self.git(self.root, "worktree", "add", "-q", "-b", self.topic, str(self.source), self.head)
            reappeared = acknowledge(successful)
            self.assertFalse(reappeared["ready"])
            self.assertEqual(reappeared["artifacts"][0]["state"], "retained")
            self.assertEqual(outcomes(), before_conflict)
            self.assertTrue(self.source.is_dir())
            self.assertEqual(self.git(self.root, "rev-parse", "refs/heads/" + self.topic), self.head)
            self.assertIsNone(self.remote_tip())

    def _exercise_timeout_after_release(self):
        with self.world():
            admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
            plan = self.plan()
            reference = "Fixture release during the outstanding native call"
            timeout = "Fixture native callback timed out after verified release"
            accepted = []

            def remove_and_lose_response(request):
                success = self.remove_native(request)
                self.assertFalse(self.source.exists())
                self.assertFalse(admin.exists())
                ack = self.life.acknowledge_native(self.root, self.registry, "fixture", plan,
                                                   request["artifact_id"], success)
                self.assertTrue(ack["ready"], ack)
                self.assertTrue(self.apply(plan)["cleanup_complete"])
                release = self.guard.release(self.registry, "fixture", reference,
                                             policy=self.policy, control_checkout=self.root)
                self.assertEqual(release["status"], "released")
                record = self.registry.get("fixture")
                self.assertEqual(record["lifecycle"]["state"], "closed")
                self.assertEqual(record["cleanup"]["state"], "complete")
                accepted.append((request, record, self.cleanup_commands()))
                raise TimeoutError(timeout)

            result = self.apply(plan, native_cleanup=remove_and_lose_response)
            self.assertEqual(len(accepted), 1, result)
            self.assertTrue(result["cleanup_complete"], result)
            request, before_timeout, commands = accepted[0]
            after_timeout = self.registry.get("fixture")
            self.assertEqual(after_timeout["lifecycle"], before_timeout["lifecycle"])
            self.assertEqual(after_timeout["cleanup"]["state"], "complete")
            self.assertEqual(after_timeout["cleanup"]["closure"], before_timeout["cleanup"]["closure"])
            original_events = before_timeout["cleanup"]["operations"]
            events = after_timeout["cleanup"]["operations"]
            self.assertEqual(events[:-1], original_events)
            self.assertEqual(events[-1]["operation_id"], request["operation_id"])
            self.assertEqual(events[-1]["operation_state"], "unknown")
            self.assertEqual(events[-1]["error"], timeout)
            self.assertEqual(self.row(result, "worktree")["last_operation"],
                             next(event for event in original_events if event["event"] == "native_ack"))
            self.assertFalse(self.source.exists())
            self.assertFalse(admin.exists())
            self.run_git(self.root, "show-ref", "--verify", "--quiet", "refs/heads/" + self.topic, expected=1)
            self.assertIsNone(self.remote_tip())
            retry = self.apply(plan, native_cleanup=remove_and_lose_response)
            self.assertTrue(retry["cleanup_complete"], retry)
            release = self.guard.release(self.registry, "fixture", reference,
                                         policy=self.policy, control_checkout=self.root)
            self.assertTrue(release["idempotent"])
            self.assertEqual(self.registry.get("fixture"), after_timeout)
            self.assertEqual(self.cleanup_commands(), commands)

    def _exercise_native_response_after_retained_release(self, response):
        original_record = self.record
        remediation = {
            "native_unknown": "Reconcile the outstanding native request",
            "native_failed": "Review the native refusal before retry",
            "checked_out": "Preserve the branch until the retained worktree leaves",
        }
        retention = {"schema": 1, "authority": "owner", "reference": "Approved fixture retention",
                     "allowed_reasons": {reason: {"next_action": action, "responsible": "Fixture owner"}
                                         for reason, action in remediation.items()}}

        def record_with_retention(*args, **kwargs):
            record = original_record(*args, **kwargs)
            record["grants"]["retention"] = retention
            return record

        with patch.object(self, "record", side_effect=record_with_retention), self.world():
            admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
            ref = "refs/heads/" + self.topic
            plan = self.plan()
            worktree_id = self.row(plan, "worktree")["id"]
            reference = "Fixture owner accepts retention while native callback is outstanding"
            timeout = "Fixture native timeout after accepted retention"
            accepted = []

            def release_with_outstanding_native_request(request):
                retained = self.apply(plan)
                self.assertIsNone(self.remote_tip())
                self.assertTrue(self.source.is_dir())
                self.assertTrue(admin.is_dir())
                self.assertEqual(self.git(self.source, "symbolic-ref", "--short", "HEAD"), self.topic)
                self.assertEqual(self.row(retained, "worktree")["reason_code"], "native_unknown")
                self.assertEqual(self.row(retained, "local_branch")["reason_code"], "checked_out")
                release = self.guard.release(self.registry, "fixture", reference,
                                             policy=self.policy, control_checkout=self.root,
                                             client_state=self.client_state, preservation=self.saved_assets)
                self.assertEqual(release["status"], "released")
                snapshot = self.registry.get("fixture")
                self.assertEqual(snapshot["lifecycle"]["state"], "closed")
                self.assertEqual(snapshot["cleanup"]["state"], "closed_with_retained_artifacts")
                accepted.append((request, snapshot, self.cleanup_commands()))
                if response == "timeout":
                    raise TimeoutError(timeout)
                if response == "success":
                    return self.remove_native(request)
                return dict(request, success=False, error="Fixture native action refused after accepted retention")

            result = self.apply(plan, artifact_id=worktree_id, native_cleanup=release_with_outstanding_native_request)
            self.assertEqual(len(accepted), 1, result)
            request, before, original_commands = accepted[0]
            after = self.registry.get("fixture")
            self.assertEqual(after["lifecycle"], before["lifecycle"])
            self.assertEqual(after["cleanup"]["state"], "closed_with_retained_artifacts")
            self.assertEqual(after["cleanup"]["closure"], before["cleanup"]["closure"])
            events = after["cleanup"]["operations"]
            self.assertEqual(events[:-1], before["cleanup"]["operations"])
            self.assertEqual(events[-1]["operation_id"], request["operation_id"])
            self.assertEqual(self.git(self.root, "rev-parse", ref), self.head)
            self.assertIsNone(self.remote_tip())
            self.assertTrue(self.associations.reservation_conflicts(after, ref=ref))
            worktree = self.row(result, "worktree")
            if response == "success":
                self.assertEqual(events[-1]["operation_state"], "removed")
                self.assertFalse(self.source.exists())
                self.assertFalse(admin.exists())
                self.assertFalse(self.associations.reservation_conflicts(after, path=str(self.source)))
                self.assertEqual(worktree["disposition"], "cleanup_complete")
                self.assertEqual(self.cleanup_commands()[:-1], original_commands)
                self.assertEqual(self.cleanup_commands()[-1][-3:], ["worktree", "remove", str(self.source)])
            else:
                outcome = "unknown" if response == "timeout" else "failed"
                self.assertEqual(events[-1]["operation_state"], outcome)
                if response == "timeout":
                    self.assertEqual(events[-1]["error"], timeout)
                self.assertTrue(self.source.is_dir())
                self.assertTrue(admin.is_dir())
                self.assertEqual(self.git(self.source, "symbolic-ref", "--short", "HEAD"), self.topic)
                self.assertTrue(self.associations.reservation_conflicts(after, path=str(self.source)))
                self.assertEqual(worktree["disposition"], "retained_accepted")
                self.assertEqual(worktree["reason_code"], "native_" + outcome)
                self.assertEqual(self.cleanup_commands(), original_commands)
                self.assertTrue(self.guard.release(self.registry, "fixture", reference,
                                                  policy=self.policy, control_checkout=self.root,
                                                  client_state=self.client_state, preservation=self.saved_assets)["idempotent"])
            commands = self.cleanup_commands()
            retry = self.apply(plan, artifact_id=worktree_id, native_cleanup=release_with_outstanding_native_request)
            self.assertEqual(self.row(retry, "worktree")["disposition"], worktree["disposition"])
            self.assertEqual(len(accepted), 1)
            self.assertEqual(self.registry.get("fixture"), after)
            self.assertEqual(self.cleanup_commands(), commands)
