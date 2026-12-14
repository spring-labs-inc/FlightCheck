"""Exercise owner-only cleanup preparation on disposable Git artifacts."""

import copy
import hashlib
from pathlib import Path
import shutil
import stat
import tarfile
import unittest

from deferred_disposition_cases import DeferredDispositionCases
import test_landing_cleanup as landing


class OwnerPreparationTests(DeferredDispositionCases, unittest.TestCase):
    landing_world = landing.LandingCleanupTests.landing_world
    provider_pr = landing.LandingCleanupTests.provider_pr
    integrate = landing.LandingCleanupTests.integrate
    publish_target = landing.LandingCleanupTests.publish_target
    decision = landing.LandingCleanupTests.decision
    validation = landing.LandingCleanupTests.validation
    record_landing = landing.LandingCleanupTests.record_landing
    prepare = landing.LandingCleanupTests.prepare
    finish = landing.LandingCleanupTests.finish
    merged_for_retention = landing.LandingCleanupTests.merged_for_retention
    assert_no_disposition_commands = landing.LandingCleanupTests.assert_no_disposition_commands
    assert_worker_present = landing.LandingCleanupTests.assert_worker_present
    assert_worker_absent = landing.LandingCleanupTests.assert_worker_absent
    local_tip = landing.LandingCleanupTests.local_tip

    def preparation(self):
        original = self.merged_for_retention()
        private_files = [{key: row[key] for key in ("path", "sha256", "mode")} for row in self.saved_assets["files"]]
        identities = {str(path): [path.stat().st_dev, path.stat().st_ino] for path in (self.source, self.admin)}
        decision = {"schema": 1, "authority": "owner", "reference": "Exact owner removal approval",
                    "scope": {"flight": "fixture", "repository": original["repository"],
                              "delivery": original["landing"]["verified_delivery"],
                              "worktree": dict(original["checkout"], git_dir=str(self.admin)),
                              "topic": self.ref, "endpoint": original["landing"]["merged_preparation"]["endpoint"],
                              "directories": identities, "ignored_files": private_files}}
        observation = self.evidence("safe-leave.json", {"worker": str(self.source), "worker_has_processes": False})
        client = dict(self.client_state, reference=observation["reference"])
        bundle = self.area / "owner-source.bundle"
        self.git(self.source, "bundle", "create", str(bundle), self.ref)
        archive = self.area / "owner-worktree.tar"
        files = []
        with tarfile.open(archive, "w") as stream:
            for path in sorted(self.source.rglob("*")):
                if path.is_dir():
                    continue
                name = str(path.relative_to(self.source))
                stream.add(path, arcname=name, recursive=False)
                files.append({"path": name, "mode": stat.S_IMODE(path.stat().st_mode),
                              "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        manifest = self.evidence("complete-owner-manifest.json", {"flight": "fixture", "source_head": self.head,
                                                                 "files": files})
        evidence = {"handoff": self.handoff(), "recovery": {"bundle": self.pointer(bundle),
                    "archive": self.pointer(archive), "manifest": manifest}}
        return original, decision, client, evidence

    def cli_prepare_owner(self, decision, client, evidence, *, expected=0):
        return self.cli_lifecycle("prepare-owner", "--decision", self.cli_input("owner-decision.json", decision),
                                  "--client-state", self.cli_input("left-client.json", client),
                                  "--preservation", self.cli_input("owner-preservation.json", self.saved_assets),
                                  "--result", self.cli_input("owner-preparation-proof.json", evidence), expected=expected)

    def owner_fixture_removal(self, prepared, evidence):
        self.git(self.root, "worktree", "remove", str(self.source))
        self.git(self.root, "update-ref", "-d", self.ref, self.head)
        self.git(self.root, "push", "--quiet", "--force-with-lease=" + self.ref + ":" + self.head,
                 "origin", ":" + self.ref)
        self.assert_worker_absent()
        observation = self.evidence("owner-result-observation.json", {"flight": "fixture", "source_head": self.head,
            "artifacts": prepared["artifacts"], "removed_by_owner": True, "preservation_verified": True,
            "owner_action_reference": "Disposable owner commands executed directly by the test"})
        return {"schema": 1, "flight": "fixture", "amendment": prepared["amendment"], "method": "owner_cli",
                "native_archive_performed": False, "observation": observation, "recovery": evidence["recovery"]}

    def test_prepare_freezes_manual_intent_and_reconciles(self):
        with self.landing_world():
            original, decision, client, evidence = self.preparation()
            before = len(self.git_calls.read_text().splitlines())
            prepared = self.cli_prepare_owner(decision, client, evidence)
            self.assertEqual(prepared["status"], "owner_prepared")
            self.assert_worker_present()
            frozen = self.registry.get("fixture")
            self.assertEqual(frozen["lifecycle"], original["lifecycle"])
            self.assertEqual(frozen["grants"], original["grants"])
            self.assertEqual(frozen["landing"], original["landing"])
            cleanup = frozen["cleanup"]
            self.assertEqual(cleanup["operations"], [])
            self.assertEqual(cleanup["frozen_binding"]["source_head"], self.head)
            intent = cleanup["owner_amendments"][0]["owner_intent"]
            self.assertFalse(intent["removal_attempted"])
            self.assertEqual(intent["recovery"], evidence["recovery"])
            self.assertEqual(len(intent["preservation"]["files"]), len(self.saved_assets["files"]))
            handoff = Path(evidence["handoff"]["card_history"]["reference"])
            contents = handoff.read_bytes()
            try:
                handoff.write_bytes(contents + b"\n")
                blocked = self.cli_prepare_owner(decision, client, evidence, expected=2)
                self.assertIn("External evidence digest differs", " ".join(blocked["blockers"]))
                self.assertEqual(self.registry.get("fixture"), frozen)
                self.assert_worker_present()
            finally:
                handoff.write_bytes(contents)
            retry = self.cli_prepare_owner(decision, client, evidence)
            self.assertEqual(retry["amendment"], prepared["amendment"])
            self.assertTrue(retry["idempotent"])
            self.assertEqual(self.registry.get("fixture"), frozen)
            self.assert_no_disposition_commands(before)
            result = self.owner_fixture_removal(prepared, evidence)
            reconciled = self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], result)
            self.assertEqual(reconciled["method"], "owner_cli")
            self.assertFalse(reconciled["native_archive_success"])
            repeated = self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], result)
            self.assertTrue(repeated["idempotent"])
            released = self.guard.release(self.registry, "fixture", decision["reference"], control_checkout=self.root)
            record = released["record"]
            self.assertEqual(record["lifecycle"]["state"], "closed")
            self.assertEqual(record["grants"], original["grants"])
            self.assertEqual({row["event"] for row in record["cleanup"]["operations"]}, {"owner_manual"})

    def test_prepare_refuses_changed_identities_and_preservation(self):
        with self.landing_world():
            original, decision, client, evidence = self.preparation()
            old = self.area / "retained-original"
            self.source.rename(old)
            shutil.copytree(old, self.source, symlinks=True)
            blocked = self.cli_prepare_owner(decision, client, evidence, expected=2)
            self.assertIn("exact original artifacts", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
            self.assertTrue(old.is_dir())
            self.source.rename(self.area / "preserved-replacement")
            old.rename(self.source)
            copied = Path(self.saved_assets["files"][0]["copy"])
            contents = copied.read_bytes()
            copied.write_bytes(contents + b"\nchanged")
            blocked = self.cli_prepare_owner(decision, client, evidence, expected=2)
            self.assertIn("private source/copy bytes or modes changed", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
            self.assert_worker_present()
            copied.write_bytes(contents)
            self.assertEqual(self.cli_prepare_owner(decision, client, evidence)["status"], "owner_prepared")

    def test_prepare_refuses_actual_origin_advance(self):
        with self.landing_world():
            original, decision, client, evidence = self.preparation()
            advanced = self.git(self.root, "rev-parse", "HEAD")
            self.assertNotEqual(advanced, self.head)
            self.git(self.root, "push", "--quiet", "origin", advanced + ":" + self.ref)
            self.git(self.root, "update-ref", "refs/remotes/origin/" + self.topic, self.head)
            self.assertEqual(self.local_tip(), self.head)
            self.assertEqual(self.remote_tip(), advanced)
            blocked = self.cli_prepare_owner(decision, client, evidence, expected=2)
            self.assertIn("exact merged head", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
            self.git(self.root, "push", "--quiet", "--force-with-lease=" + self.ref + ":" + advanced,
                     "origin", self.head + ":" + self.ref)
            self.assertEqual(self.cli_prepare_owner(decision, client, evidence)["status"], "owner_prepared")

    def test_manual_intent_requires_real_result_and_fresh_absence(self):
        with self.landing_world():
            _, decision, client, evidence = self.preparation()
            prepared = self.cli_prepare_owner(decision, client, evidence)
            before = len(self.git_calls.read_text().splitlines())
            plan = self.life.plan(self.root, self.registry, "fixture")
            with self.assertRaisesRegex(ValueError, "only proceed through the owner manual"):
                self.life.apply(self.root, self.registry, "fixture", plan)
            with self.assertRaisesRegex(ValueError, "Await independently verified owner action"):
                self.guard.release(self.registry, "fixture", decision["reference"], control_checkout=self.root)
            self.assert_no_disposition_commands(before)
            result = self.owner_fixture_removal(prepared, evidence)
            frozen = self.registry.get("fixture")
            history = {"handoff": evidence["handoff"]}
            try:
                preview = self.life.retrospective(self.root, self.registry, "fixture", evidence=history)
            except ValueError as error:
                self.assertIn("requires the original owner manual reconciliation", str(error))
            else:
                self.assertTrue(preview["ready"], preview)
                retrospective = {"schema": 1, "authority": "owner", "reference": "Separate historical acknowledgment",
                                 "scope": preview["decision_scope"], "acknowledge": preview["acknowledgeable_gaps"]}
                accepted = self.life.retrospective(self.root, self.registry, "fixture", evidence=history,
                                                   decision=retrospective)
                self.assertTrue(accepted["disposition_complete"], accepted)
                self.guard.release(self.registry, "fixture", decision["reference"], control_checkout=self.root)
                self.fail("Retrospective disposition released the prepared flight before owner reconciliation")
            with self.assertRaisesRegex(ValueError, "Await independently verified owner action"):
                self.guard.release(self.registry, "fixture", decision["reference"], control_checkout=self.root)
            self.assertEqual(self.registry.get("fixture"), frozen)
            unsupported = dict(result, observation=None)
            with self.assertRaisesRegex(ValueError, "external evidence"):
                self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], unsupported)
            altered = dict(result, recovery=copy.deepcopy(result["recovery"]))
            altered["recovery"]["manifest"]["sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "pre-action owner intent"):
                self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], altered)
            self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], result)
            self.admin.mkdir(parents=True)
            self.addCleanup(lambda: self.admin.rmdir() if self.admin.is_dir() else None)
            with self.assertRaisesRegex(ValueError, "Git administration still exists"):
                self.guard.release(self.registry, "fixture", decision["reference"], control_checkout=self.root)
            self.assertNotEqual(self.registry.get("fixture")["lifecycle"]["state"], "closed")
            self.admin.rmdir()
            self.assertEqual(self.guard.release(self.registry, "fixture", decision["reference"],
                                                control_checkout=self.root)["status"], "released")
