"""Disposable Git witnesses for retrospective owner closeout and retry."""

import contextlib
import copy
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import unittest
from unittest.mock import patch

from checkout_guard_cases import CheckoutCases, PRODUCT
from disposition_cases import DispositionCases


class RetrospectiveCloseoutTests(DispositionCases, unittest.TestCase):
    def inventory(self, **options):
        inventory = super().inventory(**options)
        for item in inventory:
            if item["kind"] == "worktree":
                # The interrupted worktree fixture preserves exact output files
                # under this scoped directory using the ordinary producer receipt.
                item["owned_ignored_prefixes"].append("ignored-private/")
        return inventory

    @staticmethod
    def pointer(path):
        return {"reference": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

    def write_evidence(self, name, value):
        path = self.proof_dir / name
        path.write_text(json.dumps(value) + "\n")
        path.chmod(0o600)
        return self.pointer(path)

    def handoff(self):
        verdict = self.write_evidence("accepted-review.json", {"verdict": "APPROVE", "head": self.head})
        handoff = {"flight": "fixture", "source_head": self.head, "source_acceptance": self.write_evidence(
            "accepted.json", {"accepted": True, "source_head": self.head, "evidence": [verdict],
                              "reference": "Fixture owner accepts original tests and review"})}
        for kind in ("helper_runtime", "card_history", "private_preservation"):
            original = self.write_evidence(kind + "-original.json", {"kind": kind, "head": self.head})
            handoff[kind] = self.write_evidence(kind + ".json", {"schema": 1, "flight": "fixture", "kind": kind,
                                                               "verified": True, "files": [original]})
        return handoff

    def delivery_evidence(self):
        # This deliberately differs from the Registry and the configured
        # preservation directory. It is created after the owner action.
        archive = self.proof_dir / "accepted-source.tar"
        self.git(self.root, "archive", "--format=tar", "--output=" + str(archive), self.head)
        archive.chmod(0o600)
        return {"handoff": self.handoff(), "tracked_source_archive": self.pointer(archive)}

    def capture_original(self):
        item = next(row for row in self.registry.get("fixture")["cleanup"]["inventory"]
                    if row["kind"] == "worktree")
        archive = self.proof_dir / "worktree-before-removal.tar"
        manifest_files = []
        with tarfile.open(archive, "w") as output:
            for path in sorted(self.source.rglob("*")):
                if path.is_file():
                    name = str(path.relative_to(self.source))
                    output.add(path, arcname=name, recursive=False)
                    manifest_files.append({"path": name, "mode": stat.S_IMODE(path.stat().st_mode),
                                           "sha256": self.pointer(path)["sha256"]})
        archive.chmod(0o600)
        manifest = self.write_evidence("original-manifest.json", {"flight": "fixture", "source_head": self.head,
                                                                   "files": manifest_files})
        return self.write_evidence("captured-original.json", {
            "schema": 1, "kind": "original-worktree", "flight": "fixture", "artifact_id": item["id"],
            "source_head": self.head, "path": str(self.source), "git_dir": item["git_dir"],
            "observed_before_removal": True, "capture_reference": "Fixture read the original worktree before removal",
            "archive": self.pointer(archive), "manifest": manifest})

    def initial_plan(self):
        plan = self.plan()
        self.assertFalse(plan["global_blockers"], plan)
        return plan

    def interrupt_ref(self, plan, kind):
        row = self.row(plan, kind)
        run = self.life._git
        operation = "push" if kind == "remote_branch" else "update-ref"

        def interrupted(checkout, *arguments, **options):
            if arguments[0] == operation:
                raise KeyboardInterrupt("Fixture interruption after durable intent")
            return run(checkout, *arguments, **options)

        with patch.object(self.life, "_git", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.apply(plan, artifact_id=row["id"])
        events = [event for event in self.registry.get("fixture")["cleanup"]["operations"]
                  if event["artifact_id"] == row["id"]]
        self.assertEqual([event["event"] for event in events], ["intent"])

    @contextlib.contextmanager
    def history(self, *, worktree="unrecorded", remote="removed", capture_original=False):
        with self.disposition_world(retention=False):
            self.proof_dir = self.area / "different-owner-evidence-location"
            self.proof_dir.mkdir(mode=0o700)
            if worktree != "unrecorded":
                self.output_path = "ignored-private/build.bin"
                output = self.source / self.output_path
                output.parent.mkdir()
                output.write_bytes(b"original flight output\n")
                self.saved_assets = self.preservation(extra=(self.output_path,))
            if capture_original:
                self.original_worktree_proof = self.capture_original()
            planned = self.initial_plan()
            if remote == "removed":
                result = self.apply(planned, artifact_id=self.row(planned, "remote_branch")["id"])
                self.assertEqual(self.row(result, "remote_branch")["last_operation"]["state"], "removed")
            else:
                self.interrupt_ref(planned, "remote_branch")
            if worktree != "unrecorded":
                self.apply(planned, artifact_id=self.row(planned, "worktree")["id"],
                           native_cleanup=self.remove_native if worktree == "removed" else None)
            if worktree != "removed":
                self.git(self.root, "worktree", "remove", str(self.source))
            self.interrupt_ref(planned, "local_branch")
            self.git(self.root, "update-ref", "--no-deref", "-d", "refs/heads/" + self.topic, self.head)
            self.assertFalse(self.source.exists())
            yield self.delivery_evidence()

    def reconcile(self, evidence, decision=None, **options):
        with patch.dict(os.environ, {"FC_AUDIT_READONLY": "1"}):
            return self.life.retrospective(self.root, self.registry, "fixture", evidence=evidence, decision=decision,
                                           policy=self.policy, **options)

    @staticmethod
    def owner_decision(preview, reference="Owner accepts only the observed historical gaps"):
        return {"schema": 1, "authority": "owner", "reference": reference,
                "scope": copy.deepcopy(preview["decision_scope"]),
                "acknowledge": copy.deepcopy(preview["acknowledgeable_gaps"])}

    def cli(self, evidence, decision=None, *, may_block=False):
        arguments = [sys.executable, "-B", str(PRODUCT / "setup/install.py"), "lifecycle", "retrospective",
                     "--checkout", str(self.root), "--registry", str(self.registry.directory), "--flight", "fixture",
                     "--result", self.write_evidence("submission.json", evidence)["reference"]]
        if decision is not None:
            arguments += ["--decision", self.write_evidence("owner-submission.json", decision)["reference"]]
        artifacts = [self.root, self.source, self.remote]
        before = self.snapshot(artifacts)
        offset = len(self.git_calls.read_text().splitlines())
        provider_offset = len(self.provider_log.read_text().splitlines()) if self.provider_log.exists() else 0
        # The shared audit-only shim omits check-ref-format, which the real CLI
        # needs when it discovers provider protection without an injected policy.
        run = subprocess.run(arguments, cwd=self.root, capture_output=True, text=True, timeout=50, env=self.env)
        mutations = {"add", "archive", "checkout", "commit", "fetch", "prune", "push", "remove", "rm", "update-ref"}
        for line in self.git_calls.read_text().splitlines()[offset:]:
            argv = json.loads(line)["args"]
            self.assertFalse(mutations.intersection(argv), argv)
        self.assertEqual(self.snapshot(artifacts), before)
        self.assertIn(run.returncode, (0, 2) if may_block else (0,), run.stdout + run.stderr)
        self.assertTrue(run.stdout.lstrip().startswith("{"), run.stderr)
        report = json.loads(run.stdout)
        if "artifacts" in report:
            calls = [json.loads(line) for line in self.provider_log.read_text().splitlines()[provider_offset:]]
            self.assertTrue(any("graphql" in argv and any("FlightCheckBranchProtection" in arg for arg in argv)
                                for argv in calls), calls)
        return run.returncode, report

    def release(self, reference="Owner accepts verified retrospective disposition"):
        with patch.dict(os.environ, {"FC_AUDIT_READONLY": "1"}):
            return self.guard.release(self.registry, "fixture", reference, policy=self.policy,
                                      control_checkout=self.root)

    def test_binding_and_idempotent_release(self):
        with self.history() as evidence:
            initial = self.registry.get("fixture")
            snapshots = self.snapshot([self.root, self.source, self.remote, self.proof_dir])
            worktree = next(x for x in initial["cleanup"]["inventory"] if x["kind"] == "worktree")
            self.assertFalse(any(x["artifact_id"] == worktree["id"] for x in initial["cleanup"]["operations"]))
            self.assertFalse(Path(worktree["git_dir"]).exists())
            result = self.reconcile(evidence)
            self.assertEqual(self.registry.get("fixture"), initial)
            self.assertEqual(self.artifact_state(result, "local_branch"), "currently_absent")
            self.assertEqual(self.artifact_state(result, "remote_branch"), "removed")
            self.assertEqual(self.artifact_state(result, "worktree"), "currently_absent")
            owner = self.owner_decision(result)
            with self.assertRaises(ValueError):
                self.reconcile(evidence, dict(owner, authority="reviewer"))
            for field, value in (("acknowledge", []), ("scope", dict(owner["scope"], source_head=self.base))):
                with self.subTest(field=field):
                    rejected = self.reconcile(evidence, dict(owner, **{field: value}))
                    self.assertFalse(rejected["complete"], rejected)
                    self.assertTrue(rejected["blockers"], rejected)
                self.assertEqual(self.registry.get("fixture"), initial)
            saved = self.reconcile(evidence, owner)
            self.assertTrue(saved["complete"], saved)
            self.assertFalse(saved["cleanup_complete"], saved)
            recorded = self.registry.get("fixture")
            self.assertEqual(recorded["grants"], initial["grants"])
            self.assertEqual(recorded["checkout_guard"], initial["checkout_guard"])
            for field in ("operations", "frozen_binding", "frozen_delivery", "registration", "inventory"):
                self.assertEqual(recorded["cleanup"][field], initial["cleanup"][field])
            amendments = recorded["cleanup"]["owner_amendments"]
            self.assertEqual(len(amendments), 1)
            self.assertEqual(amendments[0]["decision"]["kind"], "retrospective-closeout")
            self.assertEqual(amendments[0]["decision"]["reference"], owner["reference"])
            self.assertEqual(amendments[0]["decision"]["input"], owner)
            replay = self.reconcile(evidence, owner)
            self.assertTrue(replay["idempotent"], replay)
            self.assertEqual(self.registry.get("fixture"), recorded)
            released = self.release()
            self.assertEqual(released["record"]["lifecycle"]["state"], "closed")
            self.assertEqual(released["record"]["lifecycle"]["disposition"], "closed with retained artifacts")
            self.assertTrue(self.release()["idempotent"])
            self.assertTrue(self.associations.reservation_conflicts(released["record"], path=str(self.source)))
            self.assertTrue(self.associations.reservation_conflicts(released["record"], ref="refs/heads/" + self.topic))
            self.assertEqual(self.snapshot([self.root, self.source, self.remote, self.proof_dir]), snapshots)
            # The same OID is still a reappearance after verification of absence.
            ref = "refs/heads/" + self.topic
            self.git(self.root, "update-ref", ref, self.head)
            current = self.reconcile(evidence)
            self.assertIn(self.artifact_state(current, "local_branch"), ("present", "changed"))
            self.assertFalse(current["complete"], current)
            with self.assertRaises(ValueError):
                self.release()
            self.assertEqual(self.git(self.root, "rev-parse", ref), self.head)
            self.assertEqual(self.registry.get("fixture"), released["record"])

    def test_external_source_archive_and_missing_worktree_proof(self):
        with self.history(capture_original=True) as evidence:
            worktree_id = next(x["id"] for x in self.registry.get("fixture")["cleanup"]["inventory"]
                               if x["kind"] == "worktree")
            missing = self.proof_dir / "original-worktree-preservation.json"
            evidence["worktree_preservation"] = {worktree_id: {"reference": str(missing), "sha256": "0" * 64}}
            report = self.reconcile(evidence)
            tracked = report["evidence"]["tracked_source_archive"]
            self.assertEqual(tracked["state"], "verified", report)
            self.assertEqual(tracked["scope"], "tracked_source")
            self.assertNotEqual(self.row(report, "worktree")["preservation"]["state"], "verified")
            gaps = [gap for gap in report["gaps"] if gap["artifact_id"] == worktree_id]
            self.assertTrue(any("preservation" in gap["fact"].lower() for gap in gaps), gaps)
            self.assertIn(str(missing), json.dumps(report))
            self.assertTrue(set(report["acknowledgeable_gaps"]) & {gap["id"] for gap in gaps})
            with_original = self.reconcile(dict(evidence, worktree_preservation={worktree_id: self.original_worktree_proof}))
            preserved = self.row(with_original, "worktree")
            self.assertEqual(preserved["preservation"]["state"], "verified", preserved)
            self.assertEqual(preserved["preservation"]["scope"], "original_worktree")
            self.assertEqual(preserved["state"], "currently_absent")
            # Keep the original Git archive commit header and member sizes, but
            # change an actual member and supply its new, correct file digest.
            source = Path(evidence["tracked_source_archive"]["reference"])
            tampered = self.proof_dir / "tampered.tar"
            original = source.read_bytes()
            needle = b"first source change\n"
            self.assertEqual(original.count(needle), 1)
            tampered.write_bytes(original.replace(needle, b"forged source bytes\n"))
            self.assertEqual(tampered.stat().st_size, source.stat().st_size)
            wrong = self.reconcile(dict(evidence, tracked_source_archive=self.pointer(tampered)))
            self.assertEqual(wrong["evidence"]["tracked_source_archive"]["state"], "insufficient", wrong)
            self.assertFalse(wrong["complete"], wrong)
            os.unlink(evidence["tracked_source_archive"]["reference"])
            unavailable = self.reconcile(evidence)
            self.assertEqual(unavailable["evidence"]["tracked_source_archive"]["state"], "missing", unavailable)

    def test_reappearance_admin_and_outputs(self):
        with self.history(worktree="removed", remote="present") as evidence:
            first = self.reconcile(evidence)
            original = self.row(first, "worktree")
            self.assertEqual(original["state"], "removed", original)
            self.assertFalse(original["path_exists"])
            self.assertFalse(original["git_admin_exists"])
            output = next(item for item in original["outputs"] if item["path"] == self.output_path)
            self.assertEqual(output["state"], "removed", output)
            self.assertEqual(self.artifact_state(first, "local_branch"), "currently_absent")
            self.assertEqual(self.row(first, "remote_branch")["observed_oid"], self.head)
            replacement = self.worktree(self.source, "replacement-owner")
            replacement_head = self.commit(replacement, "replacement-work.txt")
            output_path = replacement / self.output_path
            output_path.parent.mkdir()
            output_path.write_bytes(b"new owner's output\n")
            before = self.snapshot()
            report = self.reconcile(evidence)
            fresh = self.row(report, "worktree")
            self.assertEqual(fresh["state"], "changed", fresh)
            self.assertTrue(fresh["path_exists"])
            self.assertTrue(fresh["git_admin_exists"])
            self.assertIn(replacement_head, json.dumps(fresh["registrations"]))
            self.assertIn("replacement-owner", json.dumps(fresh["registrations"]))
            self.assertEqual(self.artifact_state(report, "remote_branch"), "present")
            changed = next(item for item in fresh["outputs"] if item["path"] == self.output_path)
            self.assertEqual(changed["state"], "changed", changed)
            self.assertIn(hashlib.sha256(output_path.read_bytes()).hexdigest(), json.dumps(changed))
            self.assertFalse(report["complete"], report)
            self.assertEqual(self.snapshot(), before)
            moved = self.area / "moved-replacement"
            self.git(self.root, "worktree", "move", str(replacement), str(moved))
            moved_report = self.reconcile(evidence)
            moved_worktree = self.row(moved_report, "worktree")
            self.assertFalse(moved_worktree["path_exists"])
            self.assertTrue(moved_worktree["git_admin_exists"])
            self.assertIn(str(moved), json.dumps(moved_worktree["registrations"]))
            self.assertFalse(moved_report["complete"], moved_report)
            self.assertEqual((moved / self.output_path).read_bytes(), b"new owner's output\n")

    def test_acknowledgement_cannot_waive_global_blocker(self):
        with self.history() as evidence:
            preview = self.reconcile(evidence)
            decision = self.owner_decision(preview)
            initial = self.registry.get("fixture")
            wrong = copy.deepcopy(evidence)
            wrong["handoff"]["source_head"] = self.base
            unaccepted = self.reconcile(wrong)
            self.assertEqual(unaccepted["evidence"]["handoff"]["state"], "unverified", unaccepted)
            self.assertTrue(any("handoff" in gap["id"] and not gap["acknowledgeable"] for gap in unaccepted["gaps"]))
            self.assertTrue(unaccepted["blockers"], unaccepted)
            self.assertFalse(unaccepted["complete"], unaccepted)
            self.git(self.root, "push", "--quiet", "--force-with-lease=refs/heads/trunk:" + self.merge,
                     "origin", self.base + ":refs/heads/trunk")
            blocked = self.reconcile(evidence)
            self.assertTrue(blocked["global_blockers"], blocked)
            self.assertFalse(blocked["complete"], blocked)
            attempted = self.reconcile(evidence, decision)
            self.assertFalse(attempted["complete"], attempted)
            self.assertTrue(attempted["global_blockers"], attempted)
            with self.assertRaises(ValueError):
                self.release()
            self.assertEqual(self.registry.get("fixture"), initial)
            self.git(self.root, "push", "--quiet", "origin", "refs/heads/trunk:refs/heads/trunk")
            fresh = self.reconcile(evidence)
            accepted = self.reconcile(evidence, self.owner_decision(fresh))
            self.assertTrue(accepted["complete"], accepted)
            self.assertFalse(accepted["cleanup_complete"], accepted)
            self.assertEqual(self.artifact_state(accepted, "worktree"), "currently_absent")
            self.assertNotIn('"native_archive_success": true', json.dumps(accepted))
            self.assertEqual(self.registry.get("fixture")["cleanup"]["operations"], initial["cleanup"]["operations"])

    def test_cli_blocked_evidence_then_safe_retry(self):
        with self.history(worktree="pending") as evidence:
            saved = next(item for item in self.saved_assets["files"] if item["path"] == self.output_path)
            copy_path = Path(saved["copy"])
            recovered_bytes = copy_path.read_bytes()
            copy_path.unlink()
            before = self.registry.get("fixture")
            exit_code, blocked = self.cli(evidence, may_block=True)
            self.assertEqual(exit_code, 2)
            self.assertFalse(blocked["complete"], blocked)
            self.assertIn("artifacts", blocked, blocked)
            worktree = self.row(blocked, "worktree")
            matching = [gap for gap in blocked["gaps"] if gap["artifact_id"] == worktree["id"]
                        and self.output_path in gap["fact"]]
            self.assertTrue(matching, blocked)
            self.assertTrue(all(gap["next_action"] and not gap["acknowledgeable"] for gap in matching), matching)
            self.assertEqual(self.registry.get("fixture"), before)
            alternative = self.proof_dir / "owner-recovered-build.bin"
            alternative.write_bytes(recovered_bytes)
            alternative.chmod(saved["mode"])
            evidence["output_copies"] = {worktree["id"]: {self.output_path: str(alternative)}}
            _, preview = self.cli(evidence, may_block=True)
            owner = self.owner_decision(preview)
            _, applied = self.cli(evidence, owner)
            self.assertTrue(applied["complete"], applied)
            self.assertFalse(copy_path.exists())
            output = next(row for row in self.row(applied, "worktree")["outputs"] if row["path"] == self.output_path)
            self.assertEqual(output["copy"], str(alternative))
            self.assertEqual(output["preservation"], "verified")
            recorded = self.registry.get("fixture")
            _, retried = self.cli(evidence, owner)
            self.assertTrue(retried["idempotent"], retried)
            self.assertEqual(self.registry.get("fixture"), recorded)

    def test_invalid_manual_removal_receipt_blocks_closeout(self):
        with self.disposition_world(retention=False):
            self.proof_dir = self.area / "manual-recovery-material"
            self.proof_dir.mkdir(mode=0o700)
            bundle = self.proof_dir / "accepted-source.bundle"
            self.git(self.source, "bundle", "create", str(bundle), "HEAD")
            bundle.chmod(0o600)
            capture = self.capture_original()
            original = json.loads(Path(capture["reference"]).read_bytes())
            archive = Path(original["archive"]["reference"])
            plan = self.initial_plan()
            self.apply(plan, artifact_id=self.row(plan, "remote_branch")["id"])
            self.git(self.root, "worktree", "remove", str(self.source))
            local = self.row(plan, "local_branch")
            self.git(self.root, "update-ref", "--no-deref", "-d", local["identity"], self.head)
            evidence = self.delivery_evidence()
            artifact = {"id": local["id"], "identity": local["identity"], "expected_oid": self.head}
            original_decision = {"schema": 1, "authority": "owner", "kind": "manual-removal", "flight": "fixture",
                                 "reference": "Fixture owner removes only the recorded local ref",
                                 "original_binding_sha256": plan["plan_sha256"], "source_head": self.head,
                                 "artifacts": [artifact], "handoff": evidence["handoff"]}
            amendment = self.life.amend_owner(self.root, self.registry, "fixture", original_decision)["amendment"]
            observation = self.write_evidence("manual-observation.json", {
                "flight": "fixture", "source_head": self.head, "artifacts": [artifact], "removed_by_owner": True,
                "preservation_verified": True, "owner_action_reference": "Fixture verified original unforked local ref removal"})
            result = {"schema": 1, "flight": "fixture", "amendment": amendment, "method": "owner_cli",
                      "native_archive_performed": False, "observation": observation,
                      "recovery": {"bundle": self.pointer(bundle), "archive": original["archive"], "manifest": original["manifest"]}}
            self.life.reconcile_owner(self.root, self.registry, "fixture", amendment, result, policy=self.policy)
            ordinary = self.row(self.plan(), "local_branch")
            self.assertEqual(ordinary["method"], "owner_cli", ordinary)
            self.assertEqual(ordinary["disposition"], "cleanup_complete", ordinary)
            # Use the real bundle verification commands, which are not part of
            # the audit-only Git shim used for retrospective-only fixtures.
            def inspect(decision=None):
                return self.life.retrospective(self.root, self.registry, "fixture", evidence=evidence,
                                               decision=decision, policy=self.policy)

            intact = inspect()
            self.assertEqual(self.artifact_state(intact, "local_branch"), "removed", intact)
            self.assertTrue(inspect(self.owner_decision(intact))["complete"])
            untouched = self.registry.read()
            archive.unlink()
            paths = [self.root, self.source, self.remote, self.proof_dir]
            physical = self.snapshot(paths)
            ordinary = self.row(self.plan(), "local_branch")
            self.assertTrue(ordinary["verification_blocked"], ordinary)
            invalid = inspect()
            attempt = inspect(self.owner_decision(invalid, "Owner reviews stale manual recovery evidence"))
            self.assertFalse(attempt["complete"], attempt)
            exact_gaps = [gap for gap in invalid["gaps"] if gap["artifact_id"] == local["id"]
                          and gap["identity"] == local["identity"] and not gap["acknowledgeable"]]
            self.assertTrue(any(str(archive) in gap["fact"] and gap["next_action"] for gap in exact_gaps), exact_gaps)
            with self.assertRaises(ValueError):
                self.guard.release(self.registry, "fixture", "Owner verifies retrospective disposition", policy=self.policy,
                                   control_checkout=self.root)
            self.assertEqual(self.registry.read(), untouched)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "active")
            self.assertEqual(self.snapshot(paths), physical)

    def test_retained_only_producer_receipt_remains_required(self):
        with self.disposition_world(retention=False):
            self.proof_dir = self.area / "retained-only-preservation"
            self.proof_dir.mkdir(mode=0o700)
            (self.source / self.saved_assets["files"][0]["path"]).unlink()
            self.assertEqual(self.life._ignored(self.source), [])
            output = self.proof_dir / "owner-retained-output.bin"
            output.write_bytes(b"retained outside the original worktree\n")
            producer = self.write_evidence("retained-only-producer.json", {
                "schema": 1, "kind": "generated-private-assets", "flight": "fixture", "checkout": str(self.source),
                "source": "Fixture produces only an external owner-retained output",
                "reference": "Fixture owner accounts for its exact retained output", "files": [], "retained_outputs": [str(output)]})
            plan = self.initial_plan()
            worktree_id = self.row(plan, "worktree")["id"]
            # Retain the historical receipt shape, including the exact producer
            # reference with no in-worktree copied files. The current live
            # preservation producer returns early when there are no such files.
            historical = {"event": "intent", "artifact_id": worktree_id, "operation_id": "fixture-retained-only",
                          "state": "started", "expected_oid": self.head, "route": "native", "attempted": False,
                          "preservation": {"verified": True, "files": [], "producer": producer, "retained_outputs": [str(output)]}}
            self.life._persist(self.registry, "fixture", plan["binding"], historical, plan["delivery"],
                               expected_revision=plan["registry_revision"])
            self.apply(plan, artifact_id=self.row(plan, "remote_branch")["id"])
            self.git(self.root, "worktree", "remove", str(self.source))
            local = self.row(plan, "local_branch")
            self.git(self.root, "update-ref", "--no-deref", "-d", local["identity"], self.head)
            evidence = self.delivery_evidence()
            intact = self.reconcile(evidence)
            row = next(row for row in self.row(intact, "worktree")["outputs"] if row["path"] == str(output))
            self.assertEqual(row["state"], "retained", row)
            self.assertTrue(self.reconcile(evidence, self.owner_decision(intact))["complete"])
            untouched = self.registry.read()
            Path(producer["reference"]).unlink()
            paths = [self.root, self.source, self.remote, self.proof_dir]
            physical = self.snapshot(paths)
            invalid = self.reconcile(evidence)
            attempt = self.reconcile(evidence, self.owner_decision(invalid, "Owner reviews lost retained-only producer"))
            self.assertFalse(attempt["complete"], attempt)
            exact_gaps = [gap for gap in invalid["gaps"] if gap["artifact_id"] == worktree_id
                          and gap["identity"] == str(output) and not gap["acknowledgeable"]]
            self.assertTrue(any("producer" in gap["fact"].lower() and gap["next_action"]
                                for gap in exact_gaps), exact_gaps)
            with self.assertRaises(ValueError):
                self.release()
            self.assertEqual(self.registry.read(), untouched)
            self.assertEqual(self.snapshot(paths), physical)
            self.assertEqual(output.read_bytes(), b"retained outside the original worktree\n")

    def test_provider_unknown_and_unrelated_protection(self):
        with self.history(remote="present") as evidence:
            active = self.worktree(self.area / "issue-177-qualification", "issue-177-qualification")
            associated = CheckoutCases.record(self, active, "fixture-issue-177")
            associated.update(issues=[177], pull_requests=[])
            self.adopt(active, associated)
            active_untracked = active / "qualification-in-progress.log"
            active_untracked.write_bytes(b"active output\n")
            unowned = self.worktree(self.area / "unowned-checkout", "unowned-checkout")
            (unowned / "owner-bytes.txt").write_bytes(b"unowned checkout data\n")
            self.git(self.root, "branch", "release", self.merge)
            protected_oid = self.git(self.root, "rev-parse", "refs/heads/release")
            active_oid = self.git(active, "rev-parse", "refs/heads/issue-177-qualification")
            unowned_oid = self.git(unowned, "rev-parse", "refs/heads/unowned-checkout")
            registry = self.registry.read()
            snapshot = self.snapshot([self.root, self.source, self.remote, active, unowned, self.registry.directory])
            with patch.dict(os.environ, {"FC_REMOTE_UNAVAILABLE": "1"}):
                report = self.reconcile(evidence)
                denied = self.reconcile(evidence, self.owner_decision(report, "Owner reviews incomplete provider observation"))
            worktree = self.row(report, "worktree")
            self.assertNotIn("last_intent", worktree)
            self.assertTrue(any(gap["id"] == worktree["id"] + ":missing_intent" and gap["acknowledgeable"]
                                for gap in report["gaps"]), report)
            self.assertFalse(denied["complete"], denied)
            self.assertTrue(denied["blockers"], denied)
            self.assertEqual(self.registry.read(), registry)
            remote = self.row(report, "remote_branch")
            self.assertEqual(remote["state"], "unknown", remote)
            self.assertIsNone(remote.get("observed_oid"), remote)
            self.assertTrue(any(gap["artifact_id"] == remote["id"] and gap["next_action"]
                                for gap in report["gaps"]), report)
            self.assertFalse(report["complete"], report)
            self.assertEqual(self.remote_tip(), self.head)
            self.assertEqual(self.git(self.root, "rev-parse", "refs/heads/release"), protected_oid)
            self.assertEqual(active_untracked.read_bytes(), b"active output\n")
            self.assertEqual(self.git(active, "rev-parse", "refs/heads/issue-177-qualification"), active_oid)
            self.assertEqual(self.git(unowned, "rev-parse", "refs/heads/unowned-checkout"), unowned_oid)
            self.assertEqual(self.snapshot([self.root, self.source, self.remote, active, unowned, self.registry.directory]),
                             snapshot)

    def test_archived_git_pointer_must_be_a_regular_file(self):
        with self.history(capture_original=True) as evidence:
            original = json.loads(Path(self.original_worktree_proof["reference"]).read_bytes())
            worktree_id = original["artifact_id"]
            intact_evidence = dict(evidence, worktree_preservation={worktree_id: self.original_worktree_proof})
            intact = self.reconcile(intact_evidence)
            self.assertEqual(self.row(intact, "worktree")["preservation"]["state"], "verified", intact)

            manifest = json.loads(Path(original["manifest"]["reference"]).read_bytes())
            pointer = next(entry for entry in manifest["files"] if entry["path"] == ".git")
            expected = hashlib.sha256(("gitdir: " + original["git_dir"] + "\n").encode()).hexdigest()
            self.assertEqual(pointer["sha256"], expected)
            alternate = self.proof_dir / "worktree-with-symlink-pointer.tar"
            target = str(self.area / "different-git-administration")
            pointer.update(kind="symlink", target=target)
            with tarfile.open(original["archive"]["reference"], "r") as source, tarfile.open(alternate, "w") as output:
                for member in source:
                    if member.name == ".git":
                        self.assertTrue(member.isfile())
                        member = copy.copy(member)
                        member.type, member.linkname, member.size = tarfile.SYMTYPE, target, 0
                        output.addfile(member)
                    else:
                        output.addfile(member, source.extractfile(member) if member.isfile() else None)
            alternate.chmod(0o600)
            variant = self.write_evidence("symlink-worktree-proof.json", dict(
                original, archive=self.pointer(alternate),
                manifest=self.write_evidence("symlink-manifest.json", manifest)))
            changed = dict(evidence, worktree_preservation={worktree_id: variant})
            before = self.registry.read()
            invalid = self.reconcile(changed)
            gap_id = worktree_id + ":worktree_preservation"
            owner = self.owner_decision(invalid)
            owner["acknowledge"] = [item for item in owner["acknowledge"] if item != gap_id]
            denied = self.reconcile(changed, owner)
            self.assertFalse(denied["complete"], "A symlink is insufficient evidence of an original Git pointer file")
            self.assertEqual(self.registry.read(), before)
            self.assertEqual(invalid["evidence"]["tracked_source_archive"]["state"], "verified", invalid)
            self.assertEqual(self.row(invalid, "worktree")["preservation"]["state"], "insufficient", invalid)
            gap = next(item for item in invalid["gaps"] if item["id"] == gap_id)
            self.assertEqual(gap["identity"], str(self.source))
            self.assertIn(".git", gap["fact"])
            self.assertTrue(gap["next_action"])
            accepted = self.reconcile(intact_evidence, self.owner_decision(intact, "Owner verifies intact original snapshot"))
            self.assertTrue(accepted["complete"], accepted)
            self.assertEqual(self.row(accepted, "worktree")["preservation"]["state"], "verified")

    def test_historical_output_versions_keep_distinct_obligations(self):
        with self.disposition_world(git_managed=True, retention=False):
            self.proof_dir = self.area / "historical-output-evidence"
            self.proof_dir.mkdir(mode=0o700)
            name = "ignored-private/build.bin"
            output = self.source / name
            output.parent.mkdir()
            output.write_bytes(b"first recorded output bytes\n")
            self.saved_assets = self.preservation(extra=(name,))
            old = next(row for row in self.saved_assets["files"] if row["path"] == name)
            plan = self.initial_plan()
            worktree_id = self.row(plan, "worktree")["id"]
            run = self.life._git

            def refuse_first_removal(checkout, *arguments, **options):
                if arguments == ("worktree", "remove", "--", str(self.source)):
                    return subprocess.CompletedProcess(arguments, 1, b"", b"Fixture Git refuses the first removal")
                return run(checkout, *arguments, **options)

            with patch.object(self.life, "_git", side_effect=refuse_first_removal):
                stopped = self.apply(plan, artifact_id=worktree_id)
            self.assertEqual(self.row(stopped, "worktree")["last_operation"]["state"], "failed")
            self.assertTrue(output.is_file())
            output.write_bytes(b"refreshed output after the first attempt\n")
            new_area = self.proof_dir / "retry"
            new_area.mkdir(mode=0o700)
            with patch.object(self, "area", new_area):
                self.saved_assets = self.preservation(extra=(name,))
            new = next(row for row in self.saved_assets["files"] if row["path"] == name)
            self.assertNotEqual(old["sha256"], new["sha256"])
            finished = self.apply(plan)
            self.assertTrue(finished["cleanup_complete"], finished)
            self.assertFalse(self.source.exists())
            intents = [event for event in self.registry.get("fixture")["cleanup"]["operations"]
                       if event["artifact_id"] == worktree_id and event["event"] == "intent"]
            self.assertEqual(len(intents), 2)
            self.assertEqual([event["operation_id"] for event in intents], [intents[0]["operation_id"]] * 2)
            self.assertNotEqual(intents[0]["preservation"]["producer"], intents[1]["preservation"]["producer"])
            self.assertEqual([next(row for row in event["preservation"]["files"] if row["path"] == name)
                              for event in intents], [old, new])

            evidence = self.delivery_evidence()
            intact = self.reconcile(evidence)
            accepted = self.reconcile(evidence, self.owner_decision(intact))
            self.assertTrue(accepted["complete"], accepted)
            registry = self.registry.read()
            old_copy = Path(old["copy"])
            old_bytes = old_copy.read_bytes()
            old_copy.unlink()
            paths = [self.root, self.source, self.remote, self.proof_dir]
            physical = self.snapshot(paths)
            invalid = self.reconcile(evidence)
            denied = self.reconcile(evidence, self.owner_decision(invalid, "Owner reviews a missing historical output"))
            self.assertFalse(denied["complete"], "Newer output evidence cannot replace the missing earlier bytes")
            with self.assertRaises(ValueError):
                self.release()
            self.assertEqual(self.registry.read(), registry)
            self.assertEqual(self.registry.get("fixture")["lifecycle"]["state"], "active")
            self.assertEqual(self.snapshot(paths), physical)
            self.assertEqual(Path(new["copy"]).read_bytes(), b"refreshed output after the first attempt\n")

            versions = {row["sha256"]: row for row in self.row(intact, "worktree")["outputs"] if row["path"] == name}
            self.assertEqual(set(versions), {old["sha256"], new["sha256"]})
            for source in (old, new):
                version = versions[source["sha256"]]
                self.assertEqual(version["copy"], source["copy"])
                self.assertEqual(version["preservation"], "verified")
            self.assertNotEqual(versions[old["sha256"]]["binding_id"], versions[new["sha256"]]["binding_id"])
            old_binding = versions[old["sha256"]]["binding_id"]
            gap = next(item for item in invalid["gaps"] if item.get("output_binding") == old_binding)
            self.assertEqual(gap["artifact_id"], worktree_id)
            self.assertEqual(gap["output"], name)
            self.assertFalse(gap["acknowledgeable"])
            self.assertIn(str(old_copy), gap["fact"])
            self.assertTrue(gap["next_action"])
            old_copy.write_bytes(old_bytes)
            old_copy.chmod(old["mode"])
            self.assertEqual(self.release()["record"]["lifecycle"]["state"], "closed")
