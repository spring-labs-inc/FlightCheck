"""Scoped merged-flight cleanup against disposable worktrees and a bare remote."""

from contextlib import redirect_stdout
import copy
import hashlib
import io
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from lifecycle_cases import LifecycleCases


class MergedFlightCleanupTests(LifecycleCases, unittest.TestCase):
    manual_client = False
    ordinary_git = False
    private_outputs = ()

    def worktree(self, path, branch=None):
        if self.manual_client and path.name == "flight81":
            path = self.area / "home/.codex/worktrees/managed" / path.name
            path.parent.mkdir(parents=True)
        return super().worktree(path, branch)

    def adopt(self, path, record=None, **kwargs):
        if self.manual_client or self.ordinary_git:
            record["checkout"]["management"] = "manual"
            record["configuration"] = self.configure(path, checkout_policy={
                "mode": "native-choice", "git_fallback": True,
                "fallback_reference": "Fixture owner permits manual checkout creation",
            })
            kwargs["client_observation"] = dict(self.observation, selection="manual")
        return super().adopt(path, record, **kwargs)

    def inventory(self, **kwargs):
        inventory = super().inventory(**kwargs)
        for row in inventory:
            if row["kind"] == "worktree":
                row["owned_ignored_prefixes"].extend(self.private_outputs)
                if self.ordinary_git:
                    row["git_managed"] = True
        return inventory

    def target_admin(self):
        return Path(self.git(self.source, "rev-parse", "--path-format=absolute", "--git-dir"))

    def local_tip(self):
        return self.life._local_ref(self.root, "refs/heads/" + self.topic)

    def deletion_commands(self):
        return [args for line in self.git_calls.read_text().splitlines()
                if ("push" in (args := json.loads(line)["args"]) and any(
                    arg.startswith(":refs/heads/") for arg in args))
                or ("update-ref" in args and "-d" in args)]

    def assert_target_retained(self, admin):
        self.assertTrue(self.source.is_dir())
        self.assertTrue(admin.is_dir())
        self.assertEqual(self.git(self.source, "symbolic-ref", "--short", "HEAD"), self.topic)
        self.assertEqual(self.local_tip(), self.head)

    def active_neighbor(self):
        path = self.worktree(self.area / "neighbor", "neighbor")
        marker = path / "owner.txt"
        marker.write_text("Active neighbor's independent work\n")
        record = self.record(path, flight="neighbor")
        record["issues"], record["pull_requests"] = [999], [1999]
        self.registry.save(record, expected_revision=self.registry.read()["revision"])
        admin = Path(self.git(path, "rev-parse", "--path-format=absolute", "--git-dir"))
        return marker, admin

    def test_manual_client_route(self):
        self.manual_client = True
        with self.world(), patch.object(Path, "home", return_value=self.area / "home"):
            marker, neighbor_admin = self.active_neighbor()
            admin = self.target_admin()
            self.assert_target_retained(admin)
            self.assertEqual(self.remote_tip(), self.head)
            self.assertEqual(self.registry.get("fixture")["checkout"]["management"], "manual")
            requests = []

            def supported(request):
                requests.append(request)
                self.assertEqual(Path(request["git_dir"]), admin)
                self.assertEqual(request["expected_oid"], self.head)
                return self.remove_native(request)

            plan = self.plan()
            unsupported = self.apply(plan, native_cleanup=supported)
            self.assertEqual(requests, [])
            self.assert_target_retained(admin)
            self.assertIsNone(self.remote_tip())
            self.assertEqual(self.row(unsupported, "worktree")["state"], "retained")
            self.client_state.update(native_management={
                "flight": "fixture", "client": "codex", "path": str(self.source),
                "git_dir": str(neighbor_admin), "session": self.registry.get("fixture")["client"]["sessions"][0],
                "managed": True,
                "reference": "Fixture native management observation for exact registration",
            })
            self.apply(plan, native_cleanup=supported)
            self.assertEqual(requests, [])
            self.assert_target_retained(admin)

            self.client_state["native_management"]["git_dir"] = str(admin)
            self.client_state.update(available=False, reference="Owning client capability unavailable")
            unavailable = self.apply(plan, native_cleanup=supported)
            self.assertEqual(requests, [])
            self.assert_target_retained(admin)

            self.client_state["available"] = True
            done = self.apply(plan, native_cleanup=supported)
            self.assertFalse(self.source.exists(), done)
            self.assertFalse(admin.exists())
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0]["native_management"], self.client_state["native_management"])
            self.assertIsNone(self.local_tip())
            self.assertIsNone(self.remote_tip())
            self.assertTrue(done["complete"], done)
            self.assertIn("client", self.row(unsupported, "worktree")["next_action"])
            self.assertEqual(self.row(unavailable, "worktree")["reason_code"], "native_unavailable")
            self.assertIn("owner action", self.row(unavailable, "worktree")["next_action"])
            self.assertEqual(marker.read_text(), "Active neighbor's independent work\n")
            self.assertTrue(neighbor_admin.is_dir())

    def test_disputed_native_management_with_ordinary_git_grant(self):
        self.ordinary_git = True
        for defect in ("missing-reference", "foreign-session"):
            with self.subTest(defect=defect), self.world():
                admin = self.target_admin()
                self.assertFalse(self.source.is_relative_to(Path.home() / ".codex/worktrees"))
                self.assert_target_retained(admin)
                self.assertEqual(self.remote_tip(), self.head)
                self.assertEqual(self.row(self.plan(), "worktree")["state"], "eligible")
                record = self.registry.get("fixture")
                claim = {"managed": True, "flight": "fixture", "client": "codex",
                         "path": str(self.source), "git_dir": str(admin),
                         "session": record["client"]["sessions"][0]}
                if defect == "foreign-session":
                    claim.update(session="unrelated-session", reference="Fixture observation by a foreign session")
                self.client_state["native_management"] = claim
                calls = []
                result = self.apply(self.plan(), native_cleanup=calls.append)
                self.assertEqual(calls, [])
                self.assert_target_retained(admin)
                self.assertIsNone(self.remote_tip())
                worktree = self.row(result, "worktree")
                self.assertEqual(worktree["state"], "retained")
                self.assertIn("Disputed native management", " ".join(worktree["blockers"]))
                self.assertIn("Verify exact management", worktree["next_action"])
                self.assertEqual(self.row(result, "local_branch")["reason_code"], "checked_out")
                operations = self.registry.get("fixture")["cleanup"]["operations"]
                self.assertFalse(any(event["artifact_id"] == worktree["id"] for event in operations), operations)
                self.assertIn("--force-with-lease=refs/heads/" + self.topic + ":" + self.head,
                              self.deletion_commands()[0])
                for identity in ("path", "git_dir"):
                    with self.subTest(matching_identity=identity):
                        self.client_state["native_management"] = {
                            "managed": True, identity: claim[identity],
                        }
                        repeated = self.apply(self.plan(), native_cleanup=calls.append)
                        self.assertEqual(calls, [])
                        self.assert_target_retained(admin)
                        self.assertEqual(self.row(repeated, "worktree")["state"], "retained")

    def test_ordinary_git_without_target_native_claim(self):
        self.ordinary_git = True
        for unrelated_claim in (False, True):
            with self.subTest(unrelated_claim=unrelated_claim), self.world():
                admin = self.target_admin()
                self.assertFalse(self.source.is_relative_to(Path.home() / ".codex/worktrees"))
                self.assert_target_retained(admin)
                self.assertEqual(self.remote_tip(), self.head)
                if unrelated_claim:
                    marker, neighbor_admin = self.active_neighbor()
                    self.client_state["native_management"] = {
                        "managed": True, "path": str(marker.parent), "git_dir": str(neighbor_admin),
                    }
                calls = []
                plan = self.plan()
                self.assertEqual(self.row(plan, "worktree")["state"], "eligible")
                result = self.apply(plan, native_cleanup=calls.append)
                self.assertEqual(calls, [])
                self.assertFalse(self.source.exists(), result)
                self.assertFalse(admin.exists())
                self.assertIsNone(self.local_tip())
                self.assertIsNone(self.remote_tip())
                self.assertTrue(result["cleanup_complete"], result)
                if unrelated_claim:
                    self.assertTrue(marker.is_file())
                    self.assertTrue(neighbor_admin.is_dir())

    def test_protected_native_observation_incomplete(self):
        self.manual_client = True
        for reference in (None, ""):
            with self.subTest(reference=reference), self.world(), patch.object(
                    Path, "home", return_value=self.area / "home"):
                admin = self.target_admin()
                self.assert_target_retained(admin)
                self.assertEqual(self.remote_tip(), self.head)
                self.client_state.update(protected=True, native_management={
                    "flight": "fixture", "client": "codex", "path": str(self.source),
                    "git_dir": str(admin), "session": self.registry.get("fixture")["client"]["sessions"][0],
                    "managed": True, "reference": "Fixture independently observes exact native management",
                })
                if reference is not None:
                    self.client_state["reference"] = reference
                calls = []

                def remove(request):
                    calls.append(request)
                    return self.remove_native(request)

                result = self.apply(self.plan(), native_cleanup=remove)
                self.assertEqual(calls, [], "Affirmative protection must preclude dispatch")
                self.assert_target_retained(admin)
                self.assertIsNone(self.remote_tip())
                worktree = self.row(result, "worktree")
                self.assertEqual(worktree["reason_code"], "client_protection")
                self.assertIn("protection", worktree["next_action"])
                self.assertEqual(self.row(result, "local_branch")["reason_code"], "checked_out")
                events = self.registry.get("fixture")["cleanup"]["operations"]
                self.assertFalse(any(event["artifact_id"] == worktree["id"] for event in events), events)

    def test_mismatched_native_ack_retry(self):
        with self.world():
            admin = self.target_admin()
            self.assert_target_retained(admin)
            self.assertEqual(self.remote_tip(), self.head)
            plan = self.plan()
            client, preservation, frozen = [self.area / name for name in ("client.json", "assets.json", "plan.json")]
            for file, value in ((client, self.client_state), (preservation, self.saved_assets), (frozen, plan)):
                file.write_text(json.dumps(value))
            args = ["--checkout", str(self.root), "--registry", str(self.registry.directory),
                    "--flight", "fixture", "--plan", str(frozen)]

            def cli(action, *options, expected=2):
                with redirect_stdout(io.StringIO()) as output:
                    status = self.life.main([action, *args, *options])
                self.assertEqual(status, expected, output.getvalue())
                return json.loads(output.getvalue())

            def apply_cli():
                with patch.object(self.life, "_discover_delivery", return_value=plan["delivery"]), patch.object(
                        self.life, "_current_policy", return_value=self.policy):
                    return cli("apply", "--client-state", str(client), "--preservation", str(preservation))

            pending = apply_cli()
            request = pending["request"]
            self.assert_target_retained(admin)
            self.assertIsNone(self.remote_tip())
            before = self.deletion_commands()

            def events():
                return [event for event in self.registry.get("fixture")["cleanup"]["operations"]
                        if event["artifact_id"] == request["artifact_id"]]

            def ack(result, expected=2):
                result_file = self.area / "result.json"
                result_file.write_text(json.dumps(result))
                return cli("ack-native", "--artifact", request["artifact_id"], "--result", str(result_file),
                           expected=expected)

            self.assertEqual([event["event"] for event in events()], ["intent"])
            self.assertIs(events()[0]["attempted"], False)
            matched = dict(request, success=True)
            for key, wrong in (("operation_id", "wrong-operation"), ("client", "claude"),
                               ("path", str(self.area / "other-worktree"))):
                with self.subTest(mismatch=key):
                    rejected = ack(dict(matched, **{key: wrong}))
                    self.assertFalse(rejected["ready"])
                    self.assert_target_retained(admin)
                    self.assertEqual(apply_cli().get("request"), request,
                                     "A foreign result must leave the original request recoverable")
                    self.assertEqual(self.deletion_commands(), before)
                    self.assertIsNone(self.remote_tip())
                    self.assertFalse(any(event["event"] in ("dispatch", "native_ack", "outcome")
                                         for event in events()), events())
                    self.assertEqual(events()[-1]["event"], "native_ack_rejected")
                    self.assertEqual(events()[-1]["result"][key], wrong)

            self.assertFalse(ack(matched)["ready"], "Existing path and admin must preclude native success")
            temporarily_moved = self.area / "interrupted-native-path"
            self.source.rename(temporarily_moved)
            try:
                self.assertFalse(self.source.exists())
                self.assertTrue(admin.is_dir())
                self.assertFalse(ack(matched)["ready"], "Stale exact admin alone must preclude native success")
                self.assertFalse(any(event.get("state") == "removed" for event in events()))
            finally:
                temporarily_moved.rename(self.source)
            self.remove_native(request)
            self.assertFalse(self.source.exists())
            self.assertFalse(admin.exists())
            self.assertEqual(ack(matched, expected=0)["status"], "acknowledged")
            self.assertEqual(events()[-1]["operation_id"], request["operation_id"])
            self.assertEqual(events()[-1]["state"], "removed")
            self.assertEqual(self.local_tip(), self.head)
            self.assertIsNone(self.remote_tip())
            self.assertEqual(self.deletion_commands(), before)

    def test_independent_remote(self):
        for mode in ("missing", "refused", "unknown"):
            with self.subTest(mode=mode), self.world():
                admin = self.target_admin()
                self.assert_target_retained(admin)
                self.assertEqual(self.remote_tip(), self.head)
                plan = self.plan()
                calls = []

                def callback(request):
                    calls.append(request)
                    if mode == "unknown":
                        raise TimeoutError("Fixture lost the native result after dispatch")
                    return dict(request, success=False, error="Native client refused")

                result = self.apply(plan, native_cleanup=callback if mode != "missing" else None)
                self.assertIsNone(self.remote_tip(), "Read back the actual remote after native " + mode)
                self.assert_target_retained(admin)
                self.assertEqual(self.row(result, "local_branch")["reason_code"], "checked_out")
                self.assertEqual(self.row(result, "remote_branch")["last_operation"]["state"], "removed")
                worktree = self.row(result, "worktree")
                self.assertEqual(worktree["operation_state"],
                                 {"missing": "pending", "refused": "failed", "unknown": "unknown"}[mode])
                if mode == "refused":
                    self.assertEqual(worktree["last_operation"]["result"]["error"], "Native client refused")
                    self.assertEqual(result["artifact_id"], worktree["id"])
                    self.assertTrue(result["native_acknowledgements"][0]["blockers"])
                before = self.deletion_commands()
                operations = copy.deepcopy(self.registry.get("fixture")["cleanup"]["operations"])
                again = self.apply(plan, native_cleanup=callback if mode != "missing" else None)
                self.assertEqual(self.deletion_commands(), before)
                self.assertEqual(self.registry.get("fixture")["cleanup"]["operations"], operations)
                self.assertEqual(len(calls), int(mode != "missing"))
                if mode == "missing":
                    self.assertEqual(again["request"], result["request"])
                    self.assertEqual(result["request"]["git_dir"], str(admin))
                    self.apply(plan, native_cleanup=callback)
                    self.apply(plan, native_cleanup=callback)
                    self.assertEqual(calls, [result["request"]])
                    self.assertEqual(self.deletion_commands(), before)
                self.assert_target_retained(admin)
                self.assertIsNone(self.remote_tip())

    def test_locked_remote(self):
        with self.world():
            admin = self.target_admin()
            self.git(self.root, "worktree", "lock", "--reason", "Other live client", str(self.source))
            lock = admin / "locked"
            original_lock = lock.read_bytes()
            self.assert_target_retained(admin)
            self.assertEqual(self.remote_tip(), self.head)
            calls = []

            def refuse_locked(request):
                calls.append(request)
                return dict(request, success=False, error="Git worktree is locked")

            outcome = self.apply(self.plan(), native_cleanup=refuse_locked)
            self.assertEqual(calls, [])
            self.assertIsNone(self.remote_tip())
            self.assert_target_retained(admin)
            self.assertEqual(lock.read_bytes(), original_lock)
            worktree = self.row(outcome, "worktree")
            self.assertEqual(worktree["reason_code"], "locked")
            self.assertIn("lock", worktree.get("next_action", ""))
            self.assertEqual(self.row(outcome, "local_branch")["reason_code"], "checked_out")

    def test_global_safety(self):
        for mode in ("unmerged", "drift", "protected"):
            with self.subTest(mode=mode), self.world(integrated=mode != "unmerged"):
                if mode == "protected":
                    self.policy["protected_branches"].append(self.topic)
                admin = self.target_admin()
                self.assert_target_retained(admin)
                self.assertEqual(self.remote_tip(), self.head)
                plan = self.plan()
                if mode == "drift":
                    expected_remote = self.advance_remote()
                    options = {"artifact_id": self.row(plan, "remote_branch")["id"]}
                else:
                    expected_remote = self.head
                    options = {}
                before = self.deletion_commands()
                calls = []
                result = self.apply(plan, native_cleanup=calls.append, **options)
                self.assertEqual(calls, [])
                self.assertEqual(self.deletion_commands(), before)
                self.assertEqual(self.remote_tip(), expected_remote)
                self.assert_target_retained(admin)
                if mode == "unmerged":
                    self.assertTrue(result["global_blockers"])
                else:
                    self.assertEqual(self.row(result, "remote_branch")["reason_code"],
                                     "protected" if mode == "protected" else "unfinished_work")

    def test_output_preservation(self):
        self.private_outputs = ("ignored-private/build.bin", "ignored-private/run.log", "ignored-private/sole.json")
        with self.world():
            marker, neighbor_admin = self.active_neighbor()
            cache = marker.parent / "ignored-private/cache.bin"
            cache.parent.mkdir()
            cache.write_bytes(b"shared active cache")
            admin = self.target_admin()
            self.assert_target_retained(admin)
            self.assertEqual(self.remote_tip(), self.head)
            (self.source / "ignored-private").mkdir()
            for name, contents in zip(self.private_outputs, (b"build product", b"duplicate log", b"sole evidence")):
                (self.source / name).write_bytes(contents)
            unowned = self.source / "ignored-private/unowned.bin"
            unowned.write_bytes(b"owner's private data")
            self.saved_assets = self.preservation(extra=(*self.private_outputs, "ignored-private/unowned.bin"))
            worktree_plan = self.plan()
            self.assertEqual(self.row(worktree_plan, "worktree")["reason_code"], "private_preservation")
            calls = []
            self.apply(worktree_plan, artifact_id=self.row(worktree_plan, "worktree")["id"],
                       native_cleanup=calls.append)
            self.assertEqual(calls, [])
            self.assertEqual(unowned.read_bytes(), b"owner's private data")
            unowned.rename(self.area / "owner-private.bin")
            self.saved_assets = self.preservation(extra=self.private_outputs)
            proof = self.saved_assets["producer"]
            manifest = Path(proof["reference"])
            original = json.loads(manifest.read_text())
            original["retained_outputs"] = [str(cache)]
            manifest.write_text(json.dumps(original))
            proof["sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
            copies = {row["path"]: (Path(row["copy"]), row["sha256"]) for row in self.saved_assets["files"]}
            evidence_copy = copies[self.private_outputs[2]][0]
            evidence_copy.write_bytes(b"wrong copy")
            invalid_copy = self.plan()
            self.assertEqual(self.row(invalid_copy, "worktree")["reason_code"], "private_preservation")
            self.apply(invalid_copy, artifact_id=self.row(invalid_copy, "worktree")["id"], native_cleanup=calls.append)
            self.assertEqual(calls, [])
            self.assert_target_retained(admin)
            self.assertEqual(self.remote_tip(), self.head)
            evidence_copy.write_bytes(b"sole evidence")

            def remove(request):
                self.assertFalse(self.registry.directory.is_relative_to(self.source))
                events = self.registry.get("fixture")["cleanup"]["operations"]
                intent = next((event for event in events if event["event"] == "intent"
                               and event["operation_id"] == request["operation_id"]), None)
                self.assertIsNotNone(intent, "Durable intent must exist before native removal")
                self.assertEqual(intent.get("preservation"), request["preservation"],
                                 "Durable intent must bind preservation before native removal")
                for name, (target, digest) in copies.items():
                    self.assertTrue(target.is_file(), "External copy missing before native removal: " + name)
                    self.assertEqual(target.read_bytes(), (self.source / name).read_bytes())
                    self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), digest)
                return self.remove_native(request)

            plan = self.plan()
            result = self.apply(plan, native_cleanup=remove)
            dispatch_error = self.row(result, "worktree").get("last_operation", {}).get("error")
            self.assertIsNone(dispatch_error, dispatch_error)
            self.assertFalse(self.source.exists(), result)
            self.assertFalse(admin.exists())
            self.assertIsNone(self.local_tip())
            self.assertIsNone(self.remote_tip())
            for name, (target, digest) in copies.items():
                self.assertFalse((self.source / name).exists())
                self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), digest)
            self.assertEqual(evidence_copy.read_bytes(), b"sole evidence")
            self.assertEqual((self.area / "owner-private.bin").read_bytes(), b"owner's private data")
            self.assertEqual(cache.read_bytes(), b"shared active cache")
            self.assertTrue(neighbor_admin.is_dir())
            outputs = {row["path"]: row for row in self.row(result, "worktree").get("outputs", [])}
            for name in self.private_outputs:
                self.assertEqual(outputs.get(name, {}).get("state"), "absent")
            self.assertIn("active flight", outputs[str(cache)]["reason"])
            operations = self.registry.get("fixture")["cleanup"]["operations"]
            worktree = self.row(result, "worktree")
            intent = next(event for event in operations if event["event"] == "intent"
                          and event["artifact_id"] == worktree["id"])
            self.assertEqual(intent["preservation"]["retained_outputs"], [str(cache)])
            self.assertEqual(worktree["last_operation"]["state"], "removed")
            self.assertEqual(self.row(self.apply(plan), "worktree")["outputs"], list(outputs.values()))

    def test_interrupted_admin(self):
        with self.world():
            marker, neighbor_admin = self.active_neighbor()
            admin = self.target_admin()
            self.assert_target_retained(admin)
            self.assertEqual(self.remote_tip(), self.head)
            plan = self.plan()
            pending = self.apply(plan, artifact_id=self.row(plan, "worktree")["id"])
            private_file = self.source / ".flightcheck/project.json"
            preserved = pending["request"]["preservation"]["files"][0]
            durable_copy = Path(preserved["copy"])
            self.assertEqual(private_file.read_bytes(), durable_copy.read_bytes())
            shutil.rmtree(self.source)  # Fixture interruption leaves the exact admin entry.
            self.git(self.root, "update-ref", "-d", "refs/heads/" + self.topic, self.head)
            self.git(self.root, "push", "origin", ":refs/heads/" + self.topic)
            self.assertFalse(self.source.exists())
            self.assertTrue(admin.is_dir())
            self.assertIsNone(self.local_tip())
            self.assertIsNone(self.remote_tip())
            before = self.deletion_commands()
            calls = []
            for _ in range(2):
                outcome = self.apply(plan, native_cleanup=calls.append)
                self.assertFalse(self.source.exists())
                self.assertTrue(admin.is_dir())
                self.assertIsNone(self.local_tip())
                self.assertIsNone(self.remote_tip())
                self.assertEqual(self.deletion_commands(), before)
                self.assertEqual(calls, [])
                worktree = self.row(outcome, "worktree")
                self.assertIs(worktree.get("path_exists"), False)
                self.assertIs(worktree.get("git_admin_exists"), True)
                self.assertEqual(worktree["disposition"], "pending")
                self.assertIn("registration", worktree.get("next_action", ""))
                self.assertFalse(private_file.exists())
                self.assertEqual(hashlib.sha256(durable_copy.read_bytes()).hexdigest(), preserved["sha256"])
                self.assertEqual(worktree["outputs"][0]["state"], "absent")
                self.assertEqual(self.row(outcome, "local_branch")["state"], "already_absent")
                self.assertEqual(self.row(outcome, "remote_branch")["state"], "already_absent")
                self.assertTrue(neighbor_admin.is_dir())
                self.assertEqual(marker.read_text(), "Active neighbor's independent work\n")
