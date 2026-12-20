"""Native disposable witness for explicit non-delivery baseline closeout."""
import contextlib
import copy
import hashlib
import json
import os
from pathlib import Path
import stat
import tarfile
import unittest

from deferred_disposition_cases import DeferredDispositionCases


class SyntheticCloseoutTests(DeferredDispositionCases, unittest.TestCase):
    @contextlib.contextmanager
    def synthetic_world(self, *,
                        disposition="Isolated synthetic test baseline only; retain evidence, no cleanup authority",
                        purpose="synthetic-test-only baseline", remote=False):
        with self.fixture():
            self.life = self.feature("flight_lifecycle")
            self.prepare_base()
            self.transport()
            self.topic = "synthetic-baseline"
            self.source = self.area / self.topic
            self.ref = "refs/heads/" + self.topic
            self.configure(self.root, checkout_policy={
                "mode": "worktree-required", "git_fallback": True,
                "fallback_reference": "Owner approves isolated synthetic baseline"},
                cleanup_policy={"local_branches": True, "remote_branches": True,
                                "temporary_worktrees": True, "retained_artifacts": []})
            proposal = self.record(self.root)
            proposal.update(issues=[], pull_requests=[], grants={},
                            lifecycle={"state": "active", "disposition": disposition},
                            checkout={"path": str(self.source), "branch": self.topic, "commit": self.base,
                                      "kind": "disposable-temporary", "management": "manual"})
            client_observation = dict(self.observation, selection="manual",
                                      purpose=purpose)
            receipt = self.guard.launch(self.root, self.registry, proposal, base=self.base,
                                        client_observation=client_observation)
            self.original = self.registry.get("fixture")
            self.head = self.base
            self.admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
            # Normal launch may leave generated private project configuration.
            self.configure(self.source, checkout_policy=proposal["configuration"]["values"]["checkout_policy"],
                           cleanup_policy=proposal["configuration"]["values"]["cleanup_policy"])
            self.saved_assets = self.preservation()
            self.launch_proof = {
                "proposal": self.evidence("launch-proposal.json", proposal),
                "client_observation": self.evidence("launch-client.json", client_observation),
                "receipt": self.evidence("launch-receipt.json", receipt),
            }
            self.commit(self.root, "later-protected-main.txt")
            self.git(self.root, "push", "--quiet", "origin", "refs/heads/trunk:refs/heads/trunk")
            if remote:
                self.git(self.source, "push", "--quiet", "origin", "HEAD:" + self.ref)
            # Separate closed issue is explicitly present and must be preserved.
            sibling = self.record(self.root, flight="closed-main-issue")
            sibling["issues"] = [184]
            sibling["lifecycle"] = {"state": "closed", "disposition": "Accepted historical integration"}
            self.registry.save(sibling, expected_revision=self.registry.read()["revision"])
            self.sibling = self.registry.get("closed-main-issue")
            private_files = [{key: row[key] for key in ("path", "sha256", "mode")} for row in self.saved_assets["files"]]
            self.directories = {str(path): [path.stat().st_dev, path.stat().st_ino] for path in (self.source, self.admin)}
            self.decision = {"schema": 1, "authority": "owner", "reference": "Exact owner synthetic closure approval",
                             "scope": {"purpose": "synthetic-test-only", "flight": "fixture", "repository": self.original["repository"],
                                       "source_base": self.base, "worktree": dict(self.original["checkout"], git_dir=str(self.admin)),
                                       "topic": self.ref, "target": "trunk", "endpoint": "https://github.com/fixture/repo.git",
                                       "directories": self.directories, "ignored_files": private_files,
                                       "original_disposition": proposal["lifecycle"]["disposition"], "launch": self.launch_proof}}
            safe = self.evidence("safe-leave.json", {"worker": str(self.source), "worker_has_processes": False})
            self.client_state = {"client": "codex", "available": True, "safely_left": True, "reference": safe["reference"]}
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
            handoff = self.handoff()
            del handoff["source_acceptance"]
            baseline = self.evidence("baseline-observation.json", {"purpose": "synthetic-test-only",
                        "source_head": self.head, "flight": "fixture", "completed": True})
            handoff["test_baseline"] = self.evidence("test-baseline-retained.json", {"schema": 1, "kind": "test_baseline",
                                "purpose": "synthetic-test-only", "flight": "fixture", "source_head": self.head,
                                "verified": True, "files": [baseline]})
            self.proof = {"handoff": handoff, "recovery": {"bundle": self.pointer(bundle),
                    "archive": self.pointer(archive), "manifest": manifest}}
            yield

    def prepare_synthetic(self, decision=None, client=None, evidence=None, *, expected=0):
        return self.cli_lifecycle("prepare-synthetic", "--decision", self.cli_input("synthetic-decision.json", decision or self.decision),
                    "--client-state", self.cli_input("synthetic-left.json", client or self.client_state),
                    "--preservation", self.cli_input("synthetic-preservation.json", self.saved_assets),
                    "--result", self.cli_input("synthetic-proof.json", evidence or self.proof), expected=expected)

    def local_tip(self):
        return self.life._local_ref(self.root, self.ref)

    def remote_tip(self):
        return self.life._advertised(self.root, "https://github.com/fixture/repo.git", self.ref)

    def manual_result(self, prepared):
        observed = self.evidence("synthetic-owner-result.json", {"flight": "fixture", "source_head": self.head,
            "artifacts": prepared["artifacts"], "removed_by_owner": True, "preservation_verified": True,
            "owner_action_reference": "Actual fixture owner commands and preserved baseline receipts"})
        return {"schema": 1, "flight": "fixture", "amendment": prepared["amendment"], "method": "owner_cli",
                "native_archive_performed": False, "observation": observed, "recovery": self.proof["recovery"]}

    def test_supported_disposition_and_release(self):
        for remote in (False, True):
            with self.subTest(remote=remote), self.synthetic_world(remote=remote):
                status = self.life.closure_status(self.root, self.registry, "fixture")
                self.assertFalse(status["complete"])
                self.assertIn("Concrete cleanup inventory/authorization is pending", status["blockers"])
                remote_before = self.head if remote else None
                self.assertEqual(self.remote_tip(), remote_before)
                target_before = self.git(self.root, "rev-parse", "HEAD")
                before = len(self.git_calls.read_text().splitlines())
                prepared = self.prepare_synthetic()
                at_intent = self.registry.get("fixture")
                self.assertNotIn("landing", at_intent)
                self.assertEqual(at_intent["delivery"], self.original["delivery"])
                self.assertEqual(at_intent["grants"], self.original["grants"])
                self.assertEqual(at_intent["checkout_guard"], self.original["checkout_guard"])
                self.assertEqual([row["kind"] for row in at_intent["cleanup"]["inventory"]], ["worktree", "local_branch"])
                self.assertTrue(self.source.is_dir())
                self.assertEqual(self.local_tip(), self.head)
                with self.assertRaises(ValueError):
                    self.guard.release(self.registry, "fixture", self.decision["reference"], control_checkout=self.root)
                # Revalidate the same frozen intent immediately before owner
                # action; actual removal retains the compare-and-delete lease.
                retry = self.prepare_synthetic()
                self.assertEqual(retry["amendment"], prepared["amendment"])
                self.assertTrue(retry["idempotent"])
                self.git(self.root, "worktree", "remove", str(self.source))
                self.git(self.root, "update-ref", "-d", self.ref, self.head)
                result = self.manual_result(prepared)
                self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], result)
                closed = self.guard.release(self.registry, "fixture", self.decision["reference"], control_checkout=self.root)["record"]
                self.assertEqual(closed["lifecycle"]["state"], "closed")
                self.assertNotIn("landing", closed)
                self.assertEqual(closed["delivery"], self.original["delivery"])
                self.assertEqual(self.registry.get("closed-main-issue"), self.sibling)
                self.assertFalse(self.source.exists())
                self.assertFalse(self.admin.exists())
                self.assertIsNone(self.local_tip())
                self.assertEqual(self.remote_tip(), remote_before)
                self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), target_before)
                for line in self.git_calls.read_text().splitlines()[before:]:
                    self.assertNotIn("push", json.loads(line)["args"])
                closure = self.life.closure_status(self.root, self.registry, "fixture")
                self.assertTrue(closure["complete"], closure)
                self.assertEqual(closure["synthetic_source"].get("remote_topic_oid"), remote_before)
                self.assertFalse(closure["synthetic_source"].get("remote_cleanup_authorized", False))
                self.assertTrue(self.guard.release(self.registry, "fixture", self.decision["reference"],
                                                   control_checkout=self.root)["idempotent"])

    def assert_unprepared(self):
        self.assertEqual(self.registry.get("fixture"), self.original)
        self.assertEqual(self.registry.get("closed-main-issue"), self.sibling)
        self.assertTrue(self.source.is_dir())
        self.assertTrue(self.admin.is_dir())

    def test_refuses_ineligible_or_mismatched_provenance(self):
        with self.synthetic_world():
            for mutation, detail in (
                ("authority", "untrusted"), ("flight", "closed-main-issue"),
                ("purpose", "implementation"), ("source_base", "1" * 40),
                ("launch_digest", "0" * 64), ("directory", [0, 0]),
                ("topic", "refs/heads/other"), ("private_history", None),
            ):
                with self.subTest(mutation=mutation):
                    decision, evidence = copy.deepcopy(self.decision), copy.deepcopy(self.proof)
                    if mutation == "authority":
                        decision["authority"] = detail
                    elif mutation == "launch_digest":
                        decision["scope"]["launch"]["proposal"]["sha256"] = detail
                    elif mutation == "directory":
                        decision["scope"]["directories"][str(self.source)] = detail
                    elif mutation == "private_history":
                        evidence["handoff"]["card_history"] = detail
                    else:
                        decision["scope"][mutation] = detail
                    result = self.prepare_synthetic(decision, evidence=evidence, expected=2)
                    self.assertTrue(result["blockers"], result)
                    self.assert_unprepared()

            # Address the closed main registration itself with the synthetic
            # approval; a scope mismatch on the original caller is insufficient.
            result = self.cli_lifecycle("prepare-synthetic", "--flight", "closed-main-issue",
                "--decision", self.cli_input("wrong-main-decision.json", self.decision),
                "--client-state", self.cli_input("wrong-main-left.json", self.client_state),
                "--preservation", self.cli_input("wrong-main-assets.json", self.saved_assets),
                "--result", self.cli_input("wrong-main-proof.json", self.proof), expected=2)
            self.assertTrue(result["blockers"], result)
            self.assert_unprepared()
            self.assertEqual(self.local_tip(), self.head)
            self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), self.sibling["checkout"]["commit"])

            # A second real worktree checking out the same local topic makes
            # ownership shared despite the original Registry association.
            shared = self.area / "shared-unowned-worktree"
            self.git(self.root, "worktree", "add", "--force", str(shared), self.topic)
            result = self.prepare_synthetic(expected=2)
            self.assertTrue(result["blockers"], result)
            self.assert_unprepared()
            self.assertTrue(shared.is_dir())
            self.assertEqual(self.git(shared, "rev-parse", "HEAD"), self.head)
            self.git(self.root, "worktree", "remove", str(shared))

            real = copy.deepcopy(self.original)
            real["issues"] = [184]
            self.registry.save(real, expected_revision=self.registry.read()["revision"])
            blocked = self.prepare_synthetic(expected=2)
            self.assertTrue(blocked["blockers"], blocked)
            self.assertEqual(self.registry.get("fixture"), real)
            self.assertTrue(self.source.is_dir())
            real["issues"] = []
            self.registry.save(real, expected_revision=self.registry.read()["revision"])
            self.assert_unprepared()

        # Independently registered conflicting launch wording (with the
        # original decision digest, not a post-launch edited receipt).
        for disposition, purpose in (
            ("Implementation flight with synthetic fixtures; baseline only for comparison", "Actual separate synthetic test baseline"),
            ("Isolated synthetic test baseline only; retain evidence, no cleanup authority", "Implementation flight; baseline only for comparison"),
        ):
            with self.subTest(disposition=disposition, purpose=purpose), self.synthetic_world(disposition=disposition, purpose=purpose):
                result = self.prepare_synthetic(expected=2)
                self.assertTrue(result["blockers"], result)
                self.assert_unprepared()
                self.assertEqual(self.local_tip(), self.head)

    def test_refuses_source_or_protected_target_changes(self):
        with self.synthetic_world():
            missing = copy.deepcopy(self.original)
            missing["checkout_guard"]["base"] = {}
            self.registry.save(missing, expected_revision=self.registry.read()["revision"])
            self.assertTrue(self.prepare_synthetic(expected=2)["blockers"])
            self.assertEqual(self.registry.get("fixture"), missing)
            self.assertTrue(self.source.is_dir())
            self.registry.save(self.original, expected_revision=self.registry.read()["revision"])
            self.git(self.source, "commit", "--allow-empty", "-qm", "Distinct OID, identical source tree")
            empty = self.git(self.source, "rev-parse", "HEAD")
            self.assertNotEqual(empty, self.head)
            self.assertEqual(self.git(self.source, "rev-parse", empty + "^{tree}"),
                             self.git(self.source, "rev-parse", self.head + "^{tree}"))
            self.assertTrue(self.prepare_synthetic(expected=2)["blockers"])
            self.assertEqual(self.local_tip(), empty)
            self.assert_unprepared()
            self.git(self.source, "reset", "--hard", self.head)
            path = self.source / "uncommitted.txt"
            path.write_text("unfinished local source")
            self.assertTrue(self.prepare_synthetic(expected=2)["blockers"])
            self.assert_unprepared()
            path.unlink()
            self.commit(self.source, "committed-synthetic-change.txt")
            advanced = self.git(self.source, "rev-parse", "HEAD")
            self.assertNotEqual(advanced, self.head)
            self.assertTrue(self.prepare_synthetic(expected=2)["blockers"])
            self.assertEqual(self.local_tip(), advanced)
            self.assert_unprepared()
            # Even an advanced source ancestor of protected main remains out
            # of this unchanged original-launch-pin cancellation contract.
            self.git(self.root, "merge", "--no-ff", "--no-edit", advanced)
            self.git(self.root, "push", "--quiet", "origin", "refs/heads/trunk:refs/heads/trunk")
            self.assertTrue(self.prepare_synthetic(expected=2)["blockers"])
            self.assert_unprepared()
            self.git(self.source, "reset", "--hard", self.head)
            policy = json.loads(self.provider_control.read_text())
            before = copy.deepcopy(policy)
            policy["branches"] = [{"name": "trunk", "protected": False}, {"name": "release", "protected": True}]
            self.provider_control.write_text(json.dumps(policy))
            self.assertTrue(self.prepare_synthetic(expected=2)["blockers"])
            self.assert_unprepared()
            self.provider_control.write_text(json.dumps(before))

    def test_owner_intent_requires_safe_leave_current_lease_and_actual_absence(self):
        with self.synthetic_world(remote=True):
            before = len(self.git_calls.read_text().splitlines())
            cwd = Path.cwd()

            def occupied_preparation():
                os.chdir(self.source)
                try:
                    with self.assertRaises(ValueError):
                        self.life.prepare_synthetic(self.root, self.registry, "fixture", self.decision,
                                                    client_state=self.client_state, preservation=self.saved_assets,
                                                    evidence=self.proof)
                finally:
                    os.chdir(cwd)

            occupied_preparation()
            self.assert_unprepared()
            self.assertEqual(self.remote_tip(), self.head)
            prepared = self.prepare_synthetic()
            result = self.manual_result(prepared)
            at_intent = self.registry.get("fixture")
            # Actual owner operation boundary: renewed occupancy after intent
            # must prevent a fresh exact preparation before attempting removal.
            occupied_preparation()
            self.assertEqual(self.registry.get("fixture"), at_intent)
            self.assertTrue(self.source.is_dir())
            self.assertFalse(self.life.closure_status(self.root, self.registry, "fixture")["complete"])
            with self.assertRaises(ValueError):
                self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], result)
            self.assertTrue(self.prepare_synthetic()["idempotent"])
            self.git(self.root, "worktree", "remove", str(self.source))
            with self.assertRaises(ValueError):
                self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], result)
            advanced = self.git(self.root, "rev-parse", "HEAD")
            self.git(self.root, "update-ref", self.ref, advanced, self.head)
            # Actual Git compare-and-delete at the frozen lease boundary fails.
            self.run_git(self.root, "update-ref", "-d", self.ref, self.head, expected=1)
            self.assertEqual(self.local_tip(), advanced)
            with self.assertRaises(ValueError):
                self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], result)
            self.assertNotEqual(self.registry.get("fixture")["lifecycle"]["state"], "closed")
            self.git(self.root, "update-ref", self.ref, self.head, advanced)
            self.git(self.root, "update-ref", "-d", self.ref, self.head)
            self.life.reconcile_owner(self.root, self.registry, "fixture", prepared["amendment"], result)
            self.assertEqual(self.remote_tip(), self.head)
            closed = self.guard.release(self.registry, "fixture", self.decision["reference"], control_checkout=self.root)["record"]
            self.assertEqual(closed["lifecycle"]["state"], "closed")
            self.assertEqual(self.remote_tip(), self.head)
            self.assertIsNone(self.local_tip())
            self.assertFalse(self.source.exists())
            for line in self.git_calls.read_text().splitlines()[before:]:
                self.assertNotIn("push", json.loads(line)["args"])

        procedure = (Path(__file__).resolve().parents[1] / "docs/flight-lifecycle.md").read_text()
        section = procedure.split("### Owner closeout of a synthetic test-only baseline", 1)[1].split(
            "For manual removal", 1)[0]
        self.assertIn("immediately before removing the worktree", section)
        self.assertIn("After the worktree has\nbeen removed, use the frozen expected OID", section)
        self.assertNotIn("immediately before either owner action", section)
