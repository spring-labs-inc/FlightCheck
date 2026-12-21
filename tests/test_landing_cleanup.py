"""Exercise the normal landing continuation with disposable Git and a bounded PR fixture."""

import contextlib
import copy
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from deferred_disposition_cases import DeferredDispositionCases
from lifecycle_cases import PRODUCT
import test_governing_evidence as governing_witness


OBSERVE_REGISTRATION_LOCK = """
import fcntl
import os
from pathlib import Path
import runpy
import sys

lock, observation, *argv = sys.argv[1:]
original = fcntl.flock

def report(state):
    pending = Path(observation + '.pending')
    pending.write_text(state)
    pending.replace(observation)

def observe(file, operation):
    descriptor = file if isinstance(file, int) else file.fileno()
    if operation != fcntl.LOCK_EX or not os.path.samestat(os.stat(lock), os.fstat(descriptor)):
        return original(file, operation)
    try:
        original(file, operation | fcntl.LOCK_NB)
    except BlockingIOError:
        report('blocked')
        return original(file, operation)
    report('acquired')

fcntl.flock = observe
sys.argv = argv
sys.path.insert(0, str(Path(argv[0]).parent))
runpy.run_path(argv[0], run_name='__main__')
"""


class LandingCleanupTests(DeferredDispositionCases, unittest.TestCase):
    @contextlib.contextmanager
    def landing_world(self, *, retention=False, legacy_merge=False, native=False, dependent=False, code_only=False):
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
            # These landing and cleanup witnesses exercise the independently reviewed route.
            config = {"checkout_policy": self.checkout_policy, "cleanup_policy": cleanup,
                      "review_policy": {"code_review": True, "detailed_evidence": not code_only,
                                        "evidence_review": not code_only}}
            self.configure(self.root, **config)
            pin = self.base
            dependency = None
            if dependent:
                self.original = self.area / "original-topic"
                original = self.record(self.root, flight="original")
                original["checkout"] = {"path": str(self.original), "branch": "original-topic", "commit": self.base,
                                        "kind": "disposable-temporary", "management": "manual"}
                original["pull_requests"] = []
                self.guard.launch(self.root, self.registry, original, base=self.base,
                                  client_observation=dict(self.observation, selection="manual"))
                pin = self.commit(self.original, "inherited-predecessor.txt")
                self.original_head = self.commit(self.original, "superseded-only.txt")
                previous = self.registry.read()
                original = self.registry.get("original")
                original["lifecycle"]["state"] = "paused"
                self.registry.save(original, expected_revision=previous["revision"])
                dependency = {"reference": "Fixture owner explicitly selects the dependent successor",
                              "dependent_flight": True, "depends_on": "original"}
            record = self.record(self.root)
            record["checkout"] = {"path": str(self.source), "branch": self.topic, "commit": pin,
                                  "kind": "disposable-temporary", "management": "native" if native else "manual"}
            record["pull_requests"] = [181]
            if legacy_merge:
                record["grants"]["delivery"] = [{"authority": "owner", "reference": "Original merge-only grant",
                                                 "target": "trunk", "scope": "merge"}]
            if native:
                self.worktree(self.source, self.topic)
                self.configure(self.source, **config)
                self.adopt(self.source, record)
            else:
                self.guard.launch(self.root, self.registry, record, base=pin,
                                  client_observation=dict(self.observation, selection="manual"), decision=dependency)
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

    def test_owner_runtime_reconciliation_restores_registered_inventory(self):
        with self.landing_world():
            record = self.registry.get("fixture")
            owner = self.registry.directory.parent / "tasks" / record["card"]
            owner.mkdir(mode=0o700, parents=True)
            runtime = self.life._runtime_module()
            external = (runtime.SCOPE, runtime.LEDGER, runtime.LEDGER_IDENTITY,
                        runtime.EXTERNAL_BINDING_REQUIRED, runtime.GENERATION)
            local_env = {key: value for key, value in os.environ.items() if key not in external}
            with patch.dict(os.environ, local_env, clear=True):
                launch = runtime.Launch("monitor", record["card"], owner)
                launch.abandoned(None)
            binding_path = owner / runtime.LOCAL_LEDGER_BINDING
            original = runtime.read_record(binding_path)
            for key in ("owner_identity", "ledger_identity"):
                original[key]["device"] += 1
            runtime.write_record(binding_path, original)
            decision = {"schema": 1, "authority": "owner", "flight": "fixture", "repository": record["repository"],
                        "reference": "Fixture owner explicitly reconciles this rebooted ledger", "candidate": self.head,
                        "owner": str(owner), "original_binding_sha256": runtime.digest(original),
                        "observed_identity": runtime.local_ledger_identity(owner, owner / "runtime-resources")}
            before = self.registry.get("fixture")
            inventory = self.life.runtime_inventory(self.root, self.registry, "fixture")["resources"]
            self.assertTrue(any(row["state"] == "unresolved" for row in inventory))
            for invalid in (dict(decision, candidate=self.base), dict(decision, owner=str(self.area / "other")),
                            dict(decision, authority="controller")):
                with self.assertRaises(ValueError):
                    self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", invalid, policy=self.policy)
                self.assertEqual(runtime.read_record(binding_path), original)
                self.assertEqual(self.registry.get("fixture"), before)
            result = self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision, policy=self.policy)
            self.assertEqual(result["status"], "reconciled")
            self.assertEqual(self.registry.get("fixture"), before)
            inventory = self.life.runtime_inventory(self.root, self.registry, "fixture")["resources"]
            self.assertEqual([row["state"] for row in inventory], ["absent"])
            self.assertEqual(self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision,
                                                                 policy=self.policy)["status"], "already_reconciled")

    def test_owner_runtime_reconciliation_after_verified_land(self):
        with self.landing_world():
            record = self.merged_for_retention()
            owner = self.registry.directory.parent / "tasks" / record["card"]
            owner.mkdir(mode=0o700, parents=True)
            runtime = self.life._runtime_module()
            external = (runtime.SCOPE, runtime.LEDGER, runtime.LEDGER_IDENTITY,
                        runtime.EXTERNAL_BINDING_REQUIRED, runtime.GENERATION)
            with patch.dict(os.environ, {key: value for key, value in os.environ.items() if key not in external}, clear=True):
                launch = runtime.Launch("monitor", record["card"], owner)
                launch.abandoned(None)
            path = owner / runtime.LOCAL_LEDGER_BINDING
            original = runtime.read_record(path)
            for key in ("owner_identity", "ledger_identity"):
                original[key]["device"] += 1
            runtime.write_record(path, original)
            decision = {"schema": 1, "authority": "owner", "flight": "fixture", "repository": record["repository"],
                        "reference": "Fixture owner reconciles the merged flight's idle ledger", "candidate": self.head,
                        "owner": str(owner), "original_binding_sha256": runtime.digest(original),
                        "observed_identity": runtime.local_ledger_identity(owner, owner / "runtime-resources")}
            self.assertEqual(record["lifecycle"]["state"], "merged")
            with self.assertRaises(ValueError):
                self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", dict(decision, candidate=self.base),
                                                   policy=self.policy)
            self.provider_pr(merged=True, head=self.base)
            try:
                with self.assertRaises(ValueError):
                    self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision, policy=self.policy)
            finally:
                self.provider_pr(merged=True)
            self.assertEqual(runtime.read_record(path), original)
            self.assertFalse(list(owner.glob("runtime-resources.reconciliation-*.json")))
            self.assertEqual(self.registry.get("fixture"), record)
            self.assertEqual(self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision,
                                                                 policy=self.policy)["status"], "reconciled")
            self.assertEqual(self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision,
                                                                 policy=self.policy)["status"], "already_reconciled")
            self.assertEqual(self.registry.get("fixture"), record)
            resources = self.life.runtime_inventory(self.root, self.registry, "fixture")["resources"]
            self.assertEqual([row["state"] for row in resources], ["absent"])
            self.assertEqual(resources[0]["intent"]["id"], launch.generation)
            with self.assertRaisesRegex(ValueError, "paused or completed"):
                self.verify(self.source, phase="implementation")
            self.assertEqual(self.registry.get("fixture"), record)

    def test_owner_runtime_reconciliation_rejects_checkout_change_under_lock(self):
        with self.landing_world():
            record = self.registry.get("fixture")
            owner = self.registry.directory.parent / "tasks" / record["card"]
            owner.mkdir(mode=0o700, parents=True)
            runtime = self.life._runtime_module()
            external = (runtime.SCOPE, runtime.LEDGER, runtime.LEDGER_IDENTITY,
                        runtime.EXTERNAL_BINDING_REQUIRED, runtime.GENERATION)
            with patch.dict(os.environ, {key: value for key, value in os.environ.items() if key not in external}, clear=True):
                runtime.Launch("monitor", record["card"], owner).abandoned(None)
            path = owner / runtime.LOCAL_LEDGER_BINDING
            original = runtime.read_record(path)
            for key in ("owner_identity", "ledger_identity"):
                original[key]["device"] += 1
            runtime.write_record(path, original)
            decision = {"schema": 1, "authority": "owner", "flight": "fixture", "repository": record["repository"],
                        "reference": "Fixture owner explicitly reconciles this rebooted ledger", "candidate": self.head,
                        "owner": str(owner), "original_binding_sha256": runtime.digest(original),
                        "observed_identity": runtime.local_ledger_identity(owner, owner / "runtime-resources")}
            before = self.registry.get("fixture")
            original_admission = runtime.runtime_admission
            untracked = self.source / "changed-during-ledger-lock.txt"

            @contextlib.contextmanager
            def changed_checkout(*args, **kwargs):
                with original_admission(*args, **kwargs) as actual:
                    untracked.write_text("Unfinished work introduced after the initial verification")
                    try:
                        yield actual
                    finally:
                        untracked.unlink()

            with patch.object(self.life, "_runtime_module", return_value=runtime):
                with patch.object(runtime, "runtime_admission", changed_checkout):
                    with self.assertRaisesRegex(ValueError, "candidate or association changed"):
                        self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision, policy=self.policy)
                self.assertEqual(runtime.read_record(path), original)
                self.assertFalse(list(owner.glob("runtime-resources.reconciliation-*.json")))
                self.assertEqual(self.registry.get("fixture"), before)
                with self.life._landing_execution(self.registry, "fixture"):
                    with self.assertRaisesRegex(ValueError, "Another landing continuation"):
                        self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision, policy=self.policy)
                self.assertEqual(runtime.read_record(path), original)
                self.assertEqual(self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision,
                                                                     policy=self.policy)["status"], "reconciled")
                self.assertEqual(self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture", decision,
                                                                     policy=self.policy)["status"], "already_reconciled")
                self.assertEqual(len(list(owner.glob("runtime-resources.reconciliation-*.json"))), 1)
                with self.assertRaisesRegex(ValueError, "different recorded decision"):
                    self.life.reconcile_runtime_ledger(self.root, self.registry, "fixture",
                                                       dict(decision, reference="Conflicting owner decision"), policy=self.policy)
                self.assertEqual(self.registry.get("fixture"), before)

    def provider_pr(self, *, merged, head=None):
        state = json.loads(self.provider_control.read_text())
        state["pull"] = {
            "number": 181, "state": "closed" if merged else "open", "merged": merged,
            "merge_commit_sha": self.merge or None, "head": {
                "sha": head or self.head, "ref": self.topic, "repo": {"full_name": "fixture/repo"},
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

    def integrate(self, *, publish_target=True, head=None):
        self.commit(self.root, "unrelated-target.txt")
        self.git(self.root, "merge", "--no-ff", "--no-edit", head or self.topic)
        self.merge = self.git(self.root, "rev-parse", "HEAD")
        self.provider_pr(merged=True, head=head)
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
            if record["checkout"]["management"] == "manual":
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

    def final_code_validation(self, *, reuse_early=False):
        """Actual recorder, read-only fixture probe and terminal CODE handoff in this flight."""
        fixture = governing_witness.GoverningEvidenceTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.checkout = self.source
        record = self.registry.get("fixture")
        fixture.evidence = Path(record["configuration"]["values"]["evidence_dir"])
        fixture.evidence.mkdir(mode=0o700, exist_ok=True)
        fixture.task_path = fixture.evidence / "task.json"
        (fixture.evidence / "candidate.diff").write_text(self.git(self.source, "diff", self.base, self.head))
        fixture.env = dict(self.env, FLIGHTCHECK_REGISTRY=str(self.registry.directory), FLIGHTCHECK_FLIGHT="fixture")
        fixture.gates.pop("b")
        gate = fixture.gates["a"]
        gate["owner"] = "controller"
        gate["request"].update(command=["git", "rev-parse", "HEAD"],
                               fingerprint_command=["git", "rev-parse", "HEAD"])
        fixture.task.update(candidate=self.head, saved_candidate=self.head, governing_evidence=False,
                            gates=[gate], acceptance=fixture.task["acceptance"][:1],
                            review_policy={"code_review": True, "detailed_evidence": False, "evidence_review": False},
                            early_code_decision={"candidate": self.head, "required": reuse_early,
                                                 "reason": "Fixture requires complete CODE assessment."},
                            checkout_binding={"registry": str(self.registry.directory), "flight": "fixture"})
        fixture.handoff("preflight")
        receipt = fixture.run_gate("a")
        mode, target, phase = ("code-review", "code", "code") if reuse_early else ("final-code-review", "final", "final")
        _, pending = fixture.handoff(mode, expected=1)
        code = pending["code_evidence"]
        paths = [row["path"] for row in code["access_manifest"]["files"]]
        observed = subprocess.run([sys.executable, "-B", "-c", governing_witness.READ_ONLY_PROBE,
                                   str(self.source), ""], input=json.dumps(paths), capture_output=True,
                                  text=True, check=True, timeout=15)
        reads = json.loads(observed.stdout)
        self.assertEqual(reads, [dict(row, readable=True) for row in code["access_manifest"]["files"]])
        access = {"manifest_sha256": code["access_manifest_sha256"], "session": "fixture-final-code",
                  "boundary": governing_witness.BOUNDARY, "files": reads}
        (fixture.evidence / code["access_report"]).write_text(json.dumps(access))
        fixture.task["reviewer_access"] = {"session": access["session"], "boundary": access["boundary"]}
        _, ready = fixture.handoff(mode)
        if reuse_early:
            self.assertNotEqual(ready["action"], "blocked")
        else:
            self.assertTrue(ready["ready_for_review"])
        _, admitted = fixture.handoff("review-admit", "--target", target)
        native = fixture.evidence / "final-code-native.json"
        native.write_text(json.dumps({"candidate": self.head, "role": "CODE", "phase": phase,
            "admission_id": admitted["admission_id"], "decision_basis_sha256": ready["code_evidence"]["decision_basis_sha256"],
            "verdict": "APPROVE", "coverage": "Inspected the actual native gate.",
            "challenge": "Considered stale checkout and changed gate input.",
            "criteria": [{"id": "a", "sufficient": True, "reason": "Observed the native gate."}],
            "case_assessments": [], "findings": [], "test_requests": [], "withdrawals": []}))
        if reuse_early:
            fixture.handoff("requests", "--review", str(native))
            _, terminal = fixture.handoff("final-code-review")
            self.assertTrue(terminal["reusable_early_code"])
        _, validation = fixture.handoff("verdict", "--review", str(native))
        self.assertTrue(validation["ready_for_approval"], validation)
        return fixture, receipt, validation

    def test_final_code_landing_grant_preserves_native_proof(self):
        for cleanup in (False, True):
            with self.subTest(cleanup=cleanup), self.landing_world(code_only=True):
                fixture, receipt, validation = self.final_code_validation()
                original = receipt.read_bytes()
                decision = self.decision(cleanup=cleanup)
                self.record_landing(decision, validation=validation)
                _, ready = fixture.handoff("final-code-review", expected=None)
                self.assertTrue(ready["ready_for_review"], ready["blockers"])
                self.assertEqual(ready["checks"][0]["status"], "passed")
                self.assertEqual(ready["code_evidence"]["decision_basis_sha256"],
                                 validation["final_code_binding"]["basis_sha256"])
                self.assertEqual(receipt.read_bytes(), original)
                self.assertTrue(self.record_landing(decision, validation=validation)["idempotent"])
                self.assertEqual(self.prepare(validation)["status"], "prepared")

    def test_reconcile_legacy_final_code_land_grant_preserves_exact_pr(self):
        with self.landing_world(code_only=True):
            fixture, receipt, validation = self.final_code_validation()
            original = receipt.read_bytes()
            decision = self.decision(cleanup=False)
            self.record_landing(decision, validation=validation)
            state = self.registry.read()
            legacy = self.registry.get("fixture")
            # Reproduce the actual pre-fix record shape, without changing its genuine grant.
            legacy["landing"].pop("evidence_grant_projection", None)
            self.registry.save(legacy, expected_revision=state["revision"])
            _, stale = fixture.handoff("final-code-review", expected=1)
            self.assertEqual(stale["checks"][0]["reason"], "receipt checkout execution identity changed")
            with self.assertRaisesRegex(ValueError, "Final CODE verdict changed"):
                self.prepare(validation)
            before = self.registry.get("fixture")

            def reconcile(owner=decision, proof=validation, pr=181, policy=None):
                return self.life.reconcile_landing_projection(self.root, self.registry, "fixture",
                                                              owner, proof, pull_request=pr, policy=policy)

            for owner, proof, pr in ((dict(decision, reference="Unrecorded owner decision"), validation, 181),
                                     (decision, dict(validation, ready_for_approval=False), 181),
                                     (decision, validation, 182)):
                with self.assertRaises(ValueError):
                    reconcile(owner, proof, pr)
                self.assertEqual(self.registry.get("fixture"), before)
            # The accepted native handoff observed the fixture's actual provider.
            # A synthetic policy with different provenance must not restore its identity.
            with self.assertRaisesRegex(ValueError, "No unique projection"):
                reconcile(policy=self.policy)
            self.assertEqual(self.registry.get("fixture"), before)
            native = fixture.evidence / validation["final_code_binding"]["review"]
            saved = native.read_bytes()
            native.write_bytes(saved + b"\n")
            try:
                with self.assertRaises(ValueError):
                    reconcile()
                self.assertEqual(self.registry.get("fixture"), before)
            finally:
                native.write_bytes(saved)
            self.assertEqual(reconcile()["status"], "reconciled")
            after = self.registry.get("fixture")
            self.assertEqual(after["landing"]["decisions"], before["landing"]["decisions"])
            self.assertEqual(after["grants"], before["grants"])
            self.assertEqual(after["pull_requests"], [181])
            self.assertEqual(reconcile()["status"], "already_reconciled")
            self.assertEqual(self.registry.get("fixture"), after)
            _, ready = fixture.handoff("final-code-review")
            self.assertEqual(ready["code_evidence"]["decision_basis_sha256"],
                             validation["final_code_binding"]["basis_sha256"])
            self.assertEqual(receipt.read_bytes(), original)
            self.assertEqual(self.prepare(validation)["status"], "prepared")

    def test_reconcile_legacy_final_code_rejects_incomplete_inventory(self):
        with self.landing_world(code_only=True):
            fixture, receipt, validation = self.final_code_validation()
            decision = self.decision(cleanup=False)
            self.record_landing(decision, validation=validation)
            state = self.registry.read()
            legacy = self.registry.get("fixture")
            legacy["landing"].pop("evidence_grant_projection")
            self.registry.save(legacy, expected_revision=state["revision"])
            before = self.registry.get("fixture")
            report_path = fixture.evidence / "reviewer-code-final-access.json"
            output = receipt.parent / "output.log"
            original_report, original_output = report_path.read_bytes(), output.read_bytes()
            report = json.loads(original_report)
            relative = str(output)
            self.assertIn(relative, [row["path"] for row in report["files"]])
            report["files"] = [row for row in report["files"] if row["path"] != relative]
            manifest = {"candidate": validation["candidate"], "target": "final",
                        "decision_basis_sha256": validation["final_code_binding"]["basis_sha256"],
                        "files": [{"path": row["path"], "sha256": row["sha256"]} for row in report["files"]]}
            report["manifest_sha256"] = self.feature("proof").content_hash(manifest)
            report_path.write_text(json.dumps(report))
            output.write_bytes(original_output + b"changed omitted output\n")
            try:
                with self.assertRaises(ValueError):
                    self.life.reconcile_landing_projection(self.root, self.registry, "fixture", decision,
                                                          validation, pull_request=181)
                self.assertEqual(self.registry.get("fixture"), before)
            finally:
                report_path.write_bytes(original_report)
                output.write_bytes(original_output)
            self.assertEqual(self.life.reconcile_landing_projection(self.root, self.registry, "fixture", decision,
                                                                   validation, pull_request=181)["status"], "reconciled")
            self.assertEqual(self.prepare(validation)["status"], "prepared")

    def test_reconcile_legacy_complete_early_code_reuse(self):
        with self.landing_world(code_only=True):
            fixture, receipt, validation = self.final_code_validation(reuse_early=True)
            decision = self.decision(cleanup=False)
            self.record_landing(decision, validation=validation)
            state = self.registry.read()
            legacy = self.registry.get("fixture")
            legacy["landing"].pop("evidence_grant_projection")
            self.registry.save(legacy, expected_revision=state["revision"])
            before = self.registry.get("fixture")
            def reconcile():
                return self.life.reconcile_landing_projection(self.root, self.registry, "fixture", decision,
                                                              validation, pull_request=181)
            output = receipt.parent / "output.log"
            original = output.read_bytes()
            output.write_bytes(original + b"changed output\n")
            try:
                with self.assertRaises(ValueError):
                    reconcile()
                self.assertEqual(self.registry.get("fixture"), before)
            finally:
                output.write_bytes(original)
            self.assertEqual(reconcile()["status"], "reconciled")
            after = self.registry.get("fixture")
            self.assertEqual(after["landing"]["decisions"], before["landing"]["decisions"])
            self.assertEqual(after["grants"], before["grants"])
            self.assertEqual(reconcile()["status"], "already_reconciled")
            self.assertEqual(self.prepare(validation)["status"], "prepared")

    def test_review_policy_revision_invalidates_same_boolean_policy_verdict(self):
        with self.landing_world():
            original = self.registry.get("fixture")
            validation = self.validation()
            model = self.feature("project_config")
            state = model.review_policy_state(original)
            record = copy.deepcopy(original)
            record["review_policy_revisions"] = []
            prior = state
            for policy in (dict(state["policy"], code_review=False), state["policy"]):
                reference = "Fixture owner explicitly revises review policy"
                token = model.review_revision_token(prior["revision"], policy, reference)
                record["review_policy_revisions"].append({"from_revision": prior["revision"],
                    "revision": token, "before": prior["policy"], "policy": policy, "reference": reference})
                prior = {"revision": token, "policy": policy}
            self.assertEqual(model.captured_review_policy(record), state["policy"])
            self.assertNotEqual(prior["revision"], state["revision"])
            validation["review_policy"] = state["policy"]
            with self.assertRaisesRegex(self.life.LifecycleError, "current review policy revision"):
                self.life._landing_validation(self.registry, record, validation)

    def prepare(self, validation=None):
        return self.life.prepare_landing(self.root, self.registry, "fixture", pull_request=181,
                                         validation=validation or self.validation(), policy=self.policy)

    def finish(self):
        return self.life.finish_landing(self.root, self.registry, "fixture", policy=self.policy,
                                        client_state=self.client_state, preservation=self.saved_assets)

    def merged_for_retention(self):
        self.record_landing(self.decision(cleanup=False))
        self.prepare()
        self.integrate()
        pending = self.finish()
        self.assertEqual(pending["status"], "merged with cleanup pending", pending)
        return self.registry.get("fixture")

    def retention_decision(self, record):
        landing = record["landing"]["verified_delivery"]
        return {
            "schema": 1, "authority": "owner", "kind": "post-merge-retention",
            "reference": "Fixture owner approves retaining the merged worker, refs, and evidence",
            "flight": record["flight"], "repository": record["repository"],
            "pull_request": landing["pull_request"], "target": landing["target"],
            "source_head": landing["head"], "merge_commit": landing["merge_commit"],
            "responsible": "Fixture owner", "next_action": "Keep the approved artifacts available for maintenance",
            "inventory": [dict({key: value for key, value in row.items() if key != "owned_ignored_prefixes"}, retain=True)
                          for row in self.inventory()],
        }

    def finish_retained(self, decision, *, handoff=None, expected=0):
        options = []
        if decision is not None:
            options += ["--decision", self.cli_input("retention-decision.json", decision)]
        if handoff is not None:
            client_state = dict(self.client_state, handoff=handoff)
            options += ["--client-state", self.cli_input("retention-client-state.json", client_state)]
        return self.cli_lifecycle("finish-landing", *options, expected=expected)

    def assert_no_disposition_commands(self, start):
        commands = [json.loads(line)["args"] for line in self.git_calls.read_text().splitlines()[start:]]
        self.assertFalse(any("push" in args or "update-ref" in args or "remove" in args for args in commands))

    def assert_retained_closeout(self, result, before, command_count):
        self.assertEqual(result["status"], "closed with retained artifacts", result)
        self.assertTrue(result["disposition_complete"], result)
        self.assertFalse(result["cleanup_complete"], result)
        record = self.registry.get("fixture")
        self.assertEqual(record["lifecycle"]["state"], "closed")
        self.assertEqual(record["landing"], before["landing"])
        self.assertEqual(record["grants"]["delivery"], before["grants"]["delivery"])
        self.assertEqual(record["cleanup"]["operations"], [])
        self.assertEqual({(row["kind"], row["identity"]) for row in result["retained_artifacts"]},
                         {("worktree", str(self.source)), ("local_branch", self.ref), ("remote_branch", self.ref)})
        self.assertTrue(self.associations.reservation_conflicts(record, path=str(self.source)))
        self.assertTrue(self.associations.reservation_conflicts(record, ref=self.ref))
        self.assert_worker_present()
        self.assertEqual(self.git(self.source, "rev-parse", "HEAD"), self.head)
        self.assertEqual(self.remote_tip(), self.head)
        for row in result["retained_artifacts"]:
            reservation = "paths" if row["kind"] == "worktree" else "refs"
            self.assertIn(row["identity"], row["reservations"][reservation])
        self.assert_no_disposition_commands(command_count)

    def test_post_merge_retention_closes_exact_artifacts(self):
        with self.landing_world():
            before = self.merged_for_retention()
            start = len(self.git_calls.read_text().splitlines())
            result = self.finish_retained(self.retention_decision(before), handoff=self.handoff())
            self.assert_retained_closeout(result, before, start)

    def test_post_merge_retention_rejects_wrong_scope(self):
        with self.landing_world():
            self.merged_for_retention()
            original = self.registry.read()
            approved = self.retention_decision(self.registry.get("fixture"))
            handoff = self.handoff()
            start = len(self.git_calls.read_text().splitlines())
            missing = self.finish_retained(None, handoff=handoff, expected=2)
            self.assertIn("merge only", " ".join(missing["blockers"]))
            self.assertEqual(self.registry.read(), original)
            invalid_inventory = [dict(row, identity=str(self.area / "other-worker") if row["kind"] == "worktree"
                                      else "refs/heads/other-topic") for row in approved["inventory"]]
            wrong_identity = (
                (dict(inventory=[*approved["inventory"][:i], row, *approved["inventory"][i + 1:]]),
                 "exact retained inventory")
                for i, row in enumerate(invalid_inventory)
            )
            for change, blocker in (
                (dict(merge_commit=self.base), "exact verified merge"),
                (dict(source_head=self.base), "exact verified merge"),
                (dict(repository={"id": "foreign/repo"}), "exact verified merge"),
                (dict(inventory=approved["inventory"][:-1]), "exact retained inventory"),
                (dict(inventory=[dict(approved["inventory"][0], retain=False), *approved["inventory"][1:]]),
                 "exact retained inventory"),
                *wrong_identity,
            ):
                with self.subTest(change=change):
                    result = self.finish_retained(dict(approved, **change), handoff=handoff, expected=2)
                    self.assertFalse(result["complete"])
                    self.assertIn(blocker, " ".join(result["blockers"]))
                    self.assertEqual(self.registry.read(), original)
            self.assert_worker_present()
            self.assertEqual(self.remote_tip(), self.head)
            self.assert_no_disposition_commands(start)

    def test_prior_land_disposition_is_preserved(self):
        with self.landing_world():
            self.record_landing(self.decision(cleanup=False))
            reference = "Owner's earlier registered disposition"
            rows = self.decision()["inventory"]
            record = self.registry.get("fixture")
            record["grants"]["cleanup"] = [{"schema": 1, "authority": "owner", "reference": reference,
                                             "inventory": rows}]
            record["grant_reference"] = reference
            self.registry.save(record, expected_revision=self.registry.read()["revision"])
            self.life.register_cleanup(self.root, self.registry, "fixture", inventory=rows, reference=reference)
            self.prepare()
            self.integrate()
            original = self.finish()
            self.assertFalse(original["complete"], original)
            before = self.registry.read()
            start = len(self.git_calls.read_text().splitlines())
            changed = self.finish_retained(self.retention_decision(self.registry.get("fixture")),
                                           handoff=self.handoff(), expected=2)
            self.assertFalse(changed["complete"], changed)
            self.assertEqual(self.finish(), original)
            self.assertEqual(self.registry.read(), before)
            self.assert_worker_present()
            self.assertEqual(self.remote_tip(), self.head)
            self.assert_no_disposition_commands(start)

    def test_post_merge_retention_retries_without_replacing_approval(self):
        with self.landing_world():
            before = self.merged_for_retention()
            decision = self.retention_decision(before)
            handoff = self.handoff()
            evidence = self.area / "private-handoff"
            evidence_files = sorted(evidence.glob("*.json"))
            initial_digests = [self.pointer(path) for path in evidence_files]
            result = self.finish_retained(decision, expected=2)
            self.assertFalse(result["complete"])
            self.assertIn("Accountable handoff", " ".join(result["blockers"]))
            recorded_state = self.registry.read()
            recorded = self.registry.get("fixture")
            self.assertEqual(recorded["lifecycle"]["state"], "merged")
            self.assertEqual(recorded["landing"], before["landing"])
            self.assertEqual(recorded["grants"]["retention"]["reference"], decision["reference"])
            self.assertEqual(recorded["cleanup"]["registration"]["post_merge_retention"], decision)
            self.assertEqual(len(recorded["cleanup"]["inventory"]), 3)
            start = len(self.git_calls.read_text().splitlines())
            conflict = self.finish_retained(dict(decision, responsible="Changed owner"), handoff=handoff, expected=2)
            self.assertIn("already registered", " ".join(conflict["blockers"]))
            self.assertEqual(self.registry.read(), recorded_state)
            wrong_release = subprocess.run([
                sys.executable, "-B", str(PRODUCT / "setup/install.py"), "checkout", "release",
                "--checkout", str(self.root), "--registry", str(self.registry.directory), "--flight", "fixture",
                "--control-checkout", str(self.root), "--reference", "Unrelated owner decision",
                "--client-state", self.cli_input("checkout-release-state.json", dict(self.client_state, handoff=handoff)),
            ], cwd=self.root, env=self.env, capture_output=True, text=True, timeout=50)
            self.assertEqual(wrong_release.returncode, 2, wrong_release.stdout + wrong_release.stderr)
            self.assertIn("recorded post-merge retention reference", json.loads(wrong_release.stdout)["reason"])
            self.assertEqual(self.registry.read(), recorded_state)
            bad_handoff = dict(handoff, helper_runtime=dict(handoff["helper_runtime"], sha256="0" * 64))
            blocked = self.finish_retained(decision, handoff=bad_handoff, expected=2)
            self.assertIn("External evidence digest differs", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.read(), recorded_state)
            self.assert_no_disposition_commands(start)

            def assert_blocked_without_mutation():
                start = len(self.git_calls.read_text().splitlines())
                blocked = self.finish_retained(decision, handoff=handoff, expected=2)
                self.assertFalse(blocked["complete"], blocked)
                self.assertIn("observe all approved retained artifacts", " ".join(blocked["blockers"]))
                self.assertEqual(self.registry.read(), recorded_state)
                self.assert_no_disposition_commands(start)

            with self.subTest("worker boundary changes while both refs stay exact"):
                self.git(self.source, "switch", "--detach", self.head)
                self.assertEqual((self.local_tip(), self.remote_tip()), (self.head, self.head))
                assert_blocked_without_mutation()
                self.git(self.source, "switch", self.topic)
            with self.subTest("worker path disappears while both refs stay exact"):
                moved = self.source.with_name("worker-unavailable")
                self.source.rename(moved)
                try:
                    self.assertEqual((self.local_tip(), self.remote_tip()), (self.head, self.head))
                    assert_blocked_without_mutation()
                finally:
                    moved.rename(self.source)
            with self.subTest("retained local ref drifts while the remote ref stays exact"):
                self.git(self.root, "update-ref", self.ref, self.base, self.head)
                self.assertEqual((self.local_tip(), self.remote_tip()), (self.base, self.head))
                assert_blocked_without_mutation()
                self.git(self.root, "update-ref", self.ref, self.head, self.base)
            with self.subTest("retained local ref disappears while the remote ref stays exact"):
                self.git(self.root, "update-ref", "-d", self.ref, self.head)
                self.assertIsNone(self.local_tip())
                self.assertEqual(self.remote_tip(), self.head)
                assert_blocked_without_mutation()
                self.git(self.root, "update-ref", self.ref, self.head)
            with self.subTest("retained remote ref drifts while local identity stays exact"):
                self.git(self.root, "push", "--quiet", "--force", "origin", self.base + ":" + self.ref)
                self.assertEqual((self.local_tip(), self.remote_tip()), (self.head, self.base))
                assert_blocked_without_mutation()
                self.git(self.source, "push", "--quiet", "origin", "HEAD:" + self.ref)
            with self.subTest("retained remote ref disappears while local identity stays exact"):
                self.git(self.root, "push", "--quiet", "origin", ":" + self.ref)
                self.assertIsNone(self.remote_tip())
                self.assert_worker_present()
                assert_blocked_without_mutation()
                self.git(self.source, "push", "--quiet", "origin", "HEAD:" + self.ref)

            start = len(self.git_calls.read_text().splitlines())
            closed = self.finish_retained(decision, handoff=handoff)
            self.assert_retained_closeout(closed, before, start)
            after = self.registry.get("fixture")
            for key in ("registration", "inventory", "reference", "grant_sha256", "operations"):
                self.assertEqual(after["cleanup"][key], recorded["cleanup"][key])
            self.assertEqual(after["grants"], recorded["grants"])
            history = after["checkout_guard"]["history"]
            self.assertEqual(history[:-1], recorded["checkout_guard"]["history"])
            self.assertEqual((history[-1]["action"], history[-1]["reference"]), ("release", decision["reference"]))
            self.assertEqual([self.pointer(path) for path in evidence_files], initial_digests)
            saved = self.registry.read()
            self.assertEqual(self.finish_retained(decision, handoff=handoff)["status"], closed["status"])
            self.assertEqual(self.registry.read(), saved)
            self.assertEqual([self.pointer(path) for path in evidence_files], initial_digests)
            self.assert_no_disposition_commands(start)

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

    def test_governing_registration_cannot_overtake_landing_preparation(self):
        with self.landing_world():
            self.record_landing(self.decision(cleanup=False))
            fixture = governing_witness.GoverningEvidenceTests()
            self.addCleanup(fixture.doCleanups)
            fixture.setUp()
            fixture.checkout = self.source
            fixture.evidence = Path(self.registry.get("fixture")["configuration"]["values"]["evidence_dir"])
            fixture.evidence.mkdir(mode=0o700, exist_ok=True)
            fixture.task_path = fixture.evidence / "task.json"
            (fixture.evidence / "candidate.diff").write_text(self.git(self.source, "diff", self.base, self.head))
            fixture.env = dict(self.env, FLIGHTCHECK_REGISTRY=str(self.registry.directory), FLIGHTCHECK_FLIGHT="fixture")
            fixture.gates.pop("b")
            gate = fixture.gates["a"]
            gate["request"].update(command=["git", "rev-parse", "HEAD"],
                                   fingerprint_command=["git", "rev-parse", "HEAD"])
            fixture.task.update(candidate=self.head, saved_candidate=self.head, governing_evidence=True,
                                gates=[gate], acceptance=fixture.task["acceptance"][:1],
                                checkout_binding={"registry": str(self.registry.directory), "flight": "fixture"})

            def run_in_selected_checkout(command, *, timeout, **kwargs):
                if Path(command[2]).name in ("handoff.py", "capture_check.py"):
                    # Selected commands repeatedly verify the disposable provider and checkout.
                    timeout = 120
                return subprocess.run(command, timeout=timeout, **kwargs)

            with patch.object(governing_witness, "subprocess", SimpleNamespace(run=run_in_selected_checkout)):
                fixture.handoff("preflight")
                fixture.collect("initial-a", fixture.run_gate("a", "initial-a"))
                fixture.handoff("evidence-confirm")
                fixture.probe(fixture.handoff("review", "--prepare")[1])
                approval = fixture.review_file(fixture.handoff("review")[1])
                _, validation = fixture.handoff("verdict", "--review", str(approval))
            self.assertTrue(validation["ready_for_approval"], validation)

            # Pause at the actual publication boundary, after the initial
            # landing validation and disposable provider checks have passed.
            save = self.registry.save
            marker = self.area / "registration-lock.txt"
            process = None

            def race_registration(record, **kwargs):
                nonlocal process
                process = subprocess.Popen([
                    sys.executable, "-B", "-c", OBSERVE_REGISTRATION_LOCK,
                    str(fixture.evidence / "governing-evidence.lock"), str(marker),
                    str(governing_witness.SCRIPTS / "handoff.py"), "evidence-register",
                    "--task", str(fixture.task_path), "--evidence-dir", str(fixture.evidence),
                    "--job", "racing-a", "--gate", "a", "--owner", "worker",
                ], cwd=self.source, env=fixture.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                deadline = time.monotonic() + 120
                while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(marker.exists(), "Registration did not reach the actual governing lock")
                if marker.read_text() == "acquired":
                    stdout, stderr = process.communicate(timeout=120)
                    self.assertEqual(process.returncode, 0, stdout + stderr)
                    self.assertIn("racing-a", json.loads((fixture.evidence / "governing-evidence.json").read_text())["jobs"])
                return save(record, **kwargs)

            try:
                with patch.object(self.registry, "save", side_effect=race_registration):
                    prepared = self.prepare(validation)
                self.assertIsNotNone(process, "Preparation did not reach the registry publication boundary")
                stdout, stderr = process.communicate(timeout=120)
                self.assertEqual(process.returncode, 0, stdout + stderr)
            finally:
                if process and process.poll() is None:
                    process.kill()
                    process.communicate(timeout=10)

            self.assertEqual(prepared["status"], "prepared")
            self.assertEqual(self.registry.get("fixture")["landing"]["prepared"]["head"], self.head)
            with self.assertRaisesRegex(ValueError, "Governing evidence changed since the verdict"):
                self.prepare(validation)
            self.assertEqual(marker.read_text(), "blocked", "Preparation persisted stale authorization after A registered")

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

    def test_dependent_pin_integration(self):
        with self.landing_world(dependent=True):
            self.record_landing(self.decision())
            self.prepare()
            self.integrate(publish_target=False)

            def integration():
                delivery = self.life._discover_delivery(self.root, self.registry.get("fixture"), self.head)
                return self.life.integration_status(self.root, self.head, "refs/heads/trunk", delivery=delivery)

            proof = integration()
            self.assertTrue(proof["verified"], proof)
            self.assertEqual(proof["reviewed_source_base"], self.base)
            self.assertIn("inherited-predecessor.txt", {row["path"] for row in proof["changed_paths"]})
            (self.root / "inherited-predecessor.txt").write_text("Inherited source was lost\n")
            self.git(self.root, "add", "inherited-predecessor.txt")
            self.git(self.root, "commit", "--amend", "--no-edit")
            self.merge = self.git(self.root, "rev-parse", "HEAD")
            self.provider_pr(merged=True)
            rejected = integration()
            self.assertFalse(rejected["verified"], rejected)
            self.assertIn("inherited-predecessor.txt", "\n".join(rejected["blockers"]))

    def test_superseded_flight_closeout(self):
        import select

        with self.landing_world(dependent=True):
            original = self.registry.get("original")
            topic = "refs/heads/original-topic"
            history = self.evidence("original-qualification.json", {"head": self.original_head, "accepted": True})
            history_path = Path(history["reference"])
            history_bytes = history_path.read_bytes()
            admin = Path(self.git(self.original, "rev-parse", "--absolute-git-dir"))
            bundle = self.area / "original.bundle"
            self.git(self.root, "bundle", "create", str(bundle), topic)
            owner = self.registry.directory.parent / "tasks" / original["card"]
            owner.mkdir(parents=True, mode=0o700)
            runtime = self.life._runtime_module()
            local_env = dict(self.env)
            for key in (runtime.SCOPE, runtime.LEDGER, runtime.LEDGER_IDENTITY,
                        runtime.EXTERNAL_BINDING_REQUIRED, runtime.GENERATION):
                local_env.pop(key, None)
            child_code = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from runtime_resources import Runtime
resource = Runtime('monitor', sys.argv[2], Path(sys.argv[3]), checkout=sys.argv[4])
print(resource.path, flush=True)
while not resource.stop_requested():
    time.sleep(.02)
"""
            child = subprocess.Popen([sys.executable, "-B", "-c", child_code, str(PRODUCT / "status-card"),
                                      original["card"], str(owner), str(self.original)], env=local_env,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertTrue(select.select([child.stdout], [], [], 10)[0], "Runtime did not register")
                resource_path = Path(child.stdout.readline().strip())
                resource, = self.life.runtime_inventory(self.root, self.registry, "original")["resources"]
                self.assertEqual(resource["state"], "running")
                decision = {"schema": 1, "authority": "owner", "reference": "Fixture exact supersession",
                            "flight": "original", "repository": original["repository"],
                            "source_head": self.original_head, "successor": "fixture", "successor_head": self.head,
                            "bundle": self.pointer(bundle), "inventory": [
                                {"kind": "worktree", "identity": str(self.original), "git_managed": True},
                                {"kind": "local_branch", "identity": topic}, resource["artifact"]]}

                def finish(value=decision):
                    return self.life.finish_superseded(self.root, self.registry, "original", value,
                                                       client_state=self.client_state, policy=self.policy)

                with self.assertRaisesRegex(ValueError, "verified closed successor"):
                    finish()
                self.assertEqual(self.registry.get("original"), original)
                self.record_landing(self.decision())
                self.prepare()
                self.integrate()
                self.assertTrue(self.finish()["complete"])
                for bad in (dict(decision, source_head=self.head),
                            dict(decision, bundle=dict(decision["bundle"], sha256="f" * 64)),
                            dict(decision, inventory=[*decision["inventory"], {"kind": "local_branch", "identity": "refs/heads/other"}])):
                    with self.assertRaises(ValueError):
                        finish(bad)
                    self.assertEqual(self.registry.get("original"), original)
                    self.assertTrue(self.original.exists())
                with self.assertRaisesRegex(ValueError, "runtime resources require exact cleanup"):
                    finish(dict(decision, inventory=decision["inventory"][:-1]))
                self.assertEqual(self.registry.get("original"), original)
                self.assertIsNone(child.poll())
                private_admin = admin / "private-recovery"
                private_admin.mkdir(mode=0o700)
                admin_bundle = private_admin / "original.bundle"
                shutil.copyfile(bundle, admin_bundle)
                with self.assertRaisesRegex(ValueError, "outside disposable worktrees"):
                    finish(dict(decision, bundle=self.pointer(admin_bundle)))
                self.assertTrue(admin_bundle.is_file())
                self.assertEqual(self.registry.get("original"), original)
                self.assertTrue(self.original.exists())
                self.assertEqual(self.life._local_ref(self.root, topic), self.original_head)
                self.assertIsNone(child.poll())
                self.git(self.root, "push", "--quiet", "origin", topic + ":" + topic)
                with self.assertRaisesRegex(ValueError, "remote topic must remain absent"):
                    finish()
                self.git(self.root, "push", "--quiet", "origin", ":" + topic)
                with patch.object(self.life, "apply", return_value={"disposition_complete": False,
                                                                   "blockers": ["Fixture interruption before apply"]}):
                    self.assertEqual(finish()["status"], "superseded cleanup pending")
                registered = self.registry.get("original")
                self.assertEqual(registered["lifecycle"]["state"], "paused")
                self.assertEqual(registered["cleanup"]["operations"], [])
                with self.assertRaisesRegex(ValueError, "original exact superseded cleanup decision"):
                    finish(dict(decision, reference="Different authority"))
                self.git(self.root, "push", "--quiet", "origin", topic + ":" + topic)
                pending = finish()
                self.assertEqual(pending["status"], "superseded cleanup pending")
                self.assertIn("remote topic must remain absent", "\n".join(pending["blockers"]))
                self.assertEqual(self.registry.get("original")["cleanup"]["operations"], [])
                self.assertIsNone(child.poll())
                self.git(self.root, "push", "--quiet", "origin", ":" + topic)
                ignored = self.original / ".env"
                ignored.write_text("retained private fixture\n")
                pending = finish()
                self.assertEqual(pending["status"], "superseded cleanup pending", pending)
                self.assertEqual(self.registry.get("original")["cleanup"]["operations"], [])
                self.assertIsNone(child.poll())
                self.assertTrue(ignored.is_file())
                ignored.unlink()

                persist = self.life._persist
                worktree = next(row for row in registered["cleanup"]["inventory"] if row["kind"] == "worktree")

                def interrupt_after_removal(*args, **kwargs):
                    saved = persist(*args, **kwargs)
                    event = args[3]
                    if (event.get("event"), event.get("artifact_id"), event.get("state")) == (
                            "outcome", worktree["id"], "removed"):
                        raise RuntimeError("Fixture interruption after persisted Git removal")
                    return saved

                with patch.object(self.life, "_persist", side_effect=interrupt_after_removal):
                    with self.assertRaisesRegex(RuntimeError, "after persisted Git removal"):
                        finish()
                interrupted = self.registry.get("original")
                self.assertEqual(interrupted["lifecycle"]["state"], "paused")
                self.assertFalse(self.original.exists())
                self.assertFalse(admin.exists())
                self.assertEqual(self.life._local_ref(self.root, topic), self.original_head)
                child.wait(timeout=10)
                operations = interrupted["cleanup"]["operations"]
                self.assertIn("removed", [event["state"] for event in operations if event["event"] == "outcome"])
                with self.assertRaisesRegex(ValueError, "original exact superseded cleanup decision"):
                    finish(dict(decision, reference="Different authority after removal"))
                self.assertEqual(self.registry.get("original"), interrupted)
                result = finish()
                self.assertEqual(result["status"], "superseded cleanup complete", result)
                child.wait(timeout=10)
                closed = self.registry.get("original")
                self.assertEqual(closed["lifecycle"], {"state": "closed", "disposition": "superseded cleanup complete"})
                self.assertNotIn("landing", closed)
                self.assertIsNone(closed["cleanup"]["frozen_delivery"])
                self.assertEqual(closed["cleanup"]["operations"][:len(operations)], operations)
                for key in original.keys() - {"lifecycle", "cleanup", "grants", "grant_reference", "checkout_guard"}:
                    self.assertEqual(closed[key], original[key], key)
                prior_guard = original["checkout_guard"]
                final_guard = closed["checkout_guard"]
                self.assertEqual(final_guard["history"][:-1], prior_guard["history"])
                self.assertEqual(final_guard["history"][-1]["action"], "release")
                self.assertEqual(final_guard["generation"], prior_guard["generation"] + 1)
                self.assertEqual({key: value for key, value in final_guard.items() if key not in ("history", "generation")},
                                 {key: value for key, value in prior_guard.items() if key not in ("history", "generation")})
                self.assertEqual(closed["grants"]["delivery"], original["grants"]["delivery"])
                self.assertEqual(closed["grants"]["cleanup"][:-1], original["grants"]["cleanup"])
                self.assertEqual(history_path.read_bytes(), history_bytes)
                self.assertFalse(self.original.exists())
                self.assertIsNone(self.life._local_ref(self.root, topic))
                self.assertTrue(resource_path.is_file())
                self.assertTrue(bundle.is_file())
                self.assertEqual(finish()["status"], "superseded cleanup complete")
                self.assertEqual(self.registry.get("original")["cleanup"]["operations"], closed["cleanup"]["operations"])
            finally:
                if child.poll() is None:
                    child.terminate()
                child.communicate(timeout=10)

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

    def test_verify_exact_topic_boundary_for_remote_absence(self):
        with self.landing_world():
            extra = self.ref + "-missing"
            self.assertIsNone(self.remote_tip(extra))
            before = self.registry.read()
            decision = self.decision()
            decision["inventory"].append({"kind": "remote_branch", "identity": extra, "remote": "origin"})
            command_count = len(self.git_calls.read_text().splitlines())
            with self.assertRaisesRegex(ValueError, "exact.*PR topic"):
                self.record_landing(decision)
            self.assertEqual(self.registry.read(), before)
            commands = [json.loads(line)["args"] for line in self.git_calls.read_text().splitlines()[command_count:]]
            self.assertFalse(any("push" in args or "remove" in args or "update-ref" in args for args in commands))
            self.assert_worker_present()
            self.assertEqual(self.remote_tip(), self.head)
            self.assertIsNone(self.remote_tip(extra))

            self.record_landing(self.decision())
            self.prepare()
            self.integrate()
            self.git(self.root, "push", "--quiet", "origin", ":" + self.ref)
            before_finish = self.delete_requests()
            result = self.finish()
            self.assertEqual(result["status"], "cleanup complete", result)
            topic = self.row(result, "remote_branch")
            self.assertEqual(topic["identity"], self.ref)
            self.assertEqual(topic["state"], "already_absent")
            self.assertEqual(self.delete_requests(), before_finish)
            self.assertFalse(any(row["identity"] == extra for row in result["artifacts"]))

    def test_original_merged_pr_identifies_only_its_topic(self):
        with self.world(grant=False):
            topic = "refs/heads/" + self.topic
            extra = topic + "-missing"
            self.assertEqual(self.remote_tip(topic), self.head)
            self.assertIsNone(self.remote_tip(extra))
            rows = [
                {"kind": "remote_branch", "id": "actual-pr-topic", "identity": topic, "remote": "origin"},
                {"kind": "remote_branch", "id": "separate-missing-ref", "identity": extra, "remote": "origin"},
            ]
            record = self.registry.get("fixture")
            record["grants"]["cleanup"] = [{"authority": "owner", "reference": self.owner_reference,
                                            "inventory": copy.deepcopy(rows)}]
            record["grant_reference"] = self.owner_reference
            self.registry.save(record, expected_revision=self.registry.read()["revision"])
            self.life.register_cleanup(self.root, self.registry, "fixture", inventory=rows,
                                       reference=self.owner_reference)
            self.provider_pr(merged=True)
            before = self.registry.read()
            command_count = len(self.git_calls.read_text().splitlines())
            result = self.life.plan(self.root, self.registry, "fixture", policy=self.policy)

            self.assertTrue(result["integration"]["verified"], result)
            self.assertEqual(result["delivery"]["head_ref"], topic)
            disposition = {row["identity"]: row for row in result["artifacts"]}
            self.assertEqual(disposition[topic]["state"], "eligible")
            self.assertEqual(disposition[extra]["state"], "retained")
            self.assertTrue(disposition[extra]["verification_blocked"])
            self.assertIn("Actual merged PR does not identify this remote topic ref",
                          disposition[extra]["blockers"])
            self.assertEqual(self.registry.read(), before)
            commands = [json.loads(line)["args"] for line in self.git_calls.read_text().splitlines()[command_count:]]
            self.assertTrue(any("ls-remote" in args and extra in args for args in commands))
            self.assertFalse(any("push" in args or "update-ref" in args for args in commands))
            self.assertEqual(self.remote_tip(topic), self.head)
            self.assertIsNone(self.remote_tip(extra))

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

    def test_preserve_current_manifest_retained_output_with_blocked_worker(self):
        with self.landing_world():
            (retained, ordinary), outputs = self.outputs("retain-by-manifest.zip", "ordinary-disposable.zip")
            retained_bytes = retained.read_bytes()
            manifest = Path(self.saved_assets["producer"]["reference"])
            provenance = json.loads(manifest.read_text())
            provenance["retained_outputs"] = [str(retained)]
            manifest.write_text(json.dumps(provenance))
            self.saved_assets["producer"] = self.pointer(manifest)

            self.record_landing(self.decision(outputs=outputs))
            self.prepare()
            self.integrate()
            self.git(self.root, "worktree", "lock", str(self.source))
            result = self.finish()
            self.assertEqual(result["status"], "merged with cleanup pending", result)
            self.assertTrue(retained.is_file(), "The current manifest protects this output before any worktree intent")
            self.assertEqual(retained.read_bytes(), retained_bytes)
            self.assertFalse(ordinary.exists())
            self.assertIsNone(self.remote_tip())
            self.assert_worker_present()
            worker = self.row(result, "worktree")
            self.assertEqual(worker["reason_code"], "locked", worker)
            rows = {row["identity"]: row for row in result["artifacts"] if row["kind"] == "external_output"}
            self.assertEqual(rows[str(ordinary)]["disposition"], "cleanup_complete")
            conflict = rows[str(retained)]
            self.assertEqual(conflict["disposition"], "pending", conflict)
            self.assertRegex(" ".join(conflict["blockers"]), r"retain|preserv")
            saved = self.registry.get("fixture")
            self.assertNotEqual(saved["lifecycle"]["state"], "closed")
            operations = saved["cleanup"]["operations"]
            self.assertFalse(any(event["event"] == "intent" and event["artifact_id"] in (worker["id"], conflict["id"])
                                 for event in operations))

            self.registry = type(self.registry)(self.registry.directory)
            self.saved_assets = None
            resumed = self.finish()
            self.assertEqual(resumed["status"], "merged with cleanup pending", resumed)
            self.assertEqual(retained.read_bytes(), retained_bytes)
            self.assertFalse(ordinary.exists())
            self.assert_worker_present()
            retained_row = next(row for row in resumed["artifacts"] if row["identity"] == str(retained))
            self.assertRegex(" ".join(retained_row["blockers"]), r"retain|preserv")
            self.assertEqual(self.registry.get("fixture")["cleanup"]["operations"], operations)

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

    def test_same_head_candidate_authority(self):
        with self.subTest("Candidate-bound owner decision"), self.landing_world():
            first = self.validation(observations=True, candidate="review-A")
            decision = self.decision()
            self.record_landing(decision, validation=first)
            saved = self.registry.get("fixture")
            second = dict(first, candidate="review-B", observations_sha256="f" * 64)
            self.assertEqual(first["checkout_context"]["checkout"]["commit"], self.head)
            self.assertEqual(self.remote_tip(), self.head)
            with self.assertRaises(ValueError):
                self.prepare(second)
            self.assertEqual(self.registry.get("fixture"), saved)
            self.assert_worker_present()

            binding = {"candidate": "review-A", "head": self.head,
                       "observations_sha256": first["observations_sha256"]}
            for grant in (saved["grants"]["delivery"][-1], saved["grants"]["cleanup"][-1]):
                self.assertEqual(grant["candidate_binding"], binding)

            reaffirmed = dict(decision, reference="Fixture owner explicitly authorizes review B")
            self.record_landing(reaffirmed, validation=second)
            self.assertEqual(self.prepare(second)["head"], self.head)
            self.assertEqual(self.registry.get("fixture")["landing"]["prepared"]["candidate"], "review-B")

        with self.subTest("Plan-time owner decision"), self.landing_world():
            decision = self.decision()
            self.record_landing(decision)
            saved = self.registry.get("fixture")
            with self.assertRaises(ValueError):
                self.finish()
            with self.assertRaises(ValueError):
                self.prepare(self.validation(observations=True, approved=False))
            self.assertEqual(self.registry.get("fixture"), saved)
            self.assertEqual(self.delete_requests(), [])
            current = self.validation(observations=True)
            self.assertEqual(self.prepare(current)["head"], self.head)
            preparation = self.registry.get("fixture")["landing"]["prepared"]
            self.assertEqual(preparation["reference"], decision["reference"])
            self.assertEqual(preparation["candidate"], current["candidate"])

    def test_reprepare_still_open_pr(self):
        for already_merged in (False, True):
            with self.subTest(already_merged=already_merged), self.landing_world():
                decision = self.decision()
                approved_a = self.validation(candidate="review-A")
                self.record_landing(decision, validation=approved_a)
                self.prepare(approved_a)
                before = self.registry.get("fixture")
                original = before["landing"]["prepared"]
                if already_merged:
                    self.integrate()
                    renewed_a = dict(decision, reference="Fixture owner tries to renew after the merge")
                    with self.assertRaisesRegex(ValueError, "not open and unmerged"):
                        self.record_landing(renewed_a, validation=approved_a)
                else:
                    self.assertEqual(self.finish()["status"], "landing pending")
                self.head = self.commit(self.source, "reviewed-correction.txt")
                self.git(self.source, "push", "--quiet", "origin", "HEAD:" + self.ref)
                approved_b = self.validation(candidate="review-B")
                if not already_merged:
                    self.provider_pr(merged=False)
                with self.assertRaises(ValueError):
                    self.prepare(approved_b)
                reaffirmed = dict(decision, reference="Fixture owner authorizes the reviewed correction")
                if already_merged:
                    with self.assertRaises(ValueError):
                        self.record_landing(reaffirmed, validation=approved_b)
                        self.prepare(approved_b)
                    self.assertEqual(self.registry.get("fixture")["landing"]["prepared"], original)
                else:
                    self.record_landing(reaffirmed, validation=approved_b)
                    self.assertEqual(self.prepare(approved_b)["head"], self.head)
                    landing = self.registry.get("fixture")["landing"]
                    self.assertEqual(landing["prepared"]["candidate"], "review-B")
                    self.assertEqual(landing["prepared"]["pull_request"], original["pull_request"])
                    self.assertIn(original, landing["preparation_history"])
                cleanup = self.registry.get("fixture")["cleanup"]
                self.assertEqual(cleanup["operations"], [])
                self.assertEqual(cleanup["registration"], before["cleanup"]["registration"])
                self.assertEqual(cleanup["inventory"], before["cleanup"]["inventory"])
                self.assertEqual(self.delete_requests(), [])
                self.assert_worker_present()
                self.assertEqual(self.remote_tip(), self.head)
                if not already_merged:
                    self.integrate()
                    report = self.finish()
                    self.assertEqual(report["status"], "cleanup complete", report)
                    self.assert_worker_absent()
                    self.assertIsNone(self.remote_tip())
                    command, = self.delete_requests()
                    self.assertIn("--force-with-lease=" + self.ref + ":" + self.head, command)
                    final = self.registry.get("fixture")
                    self.assertEqual(final["cleanup"]["frozen_binding"]["source_head"], self.head)
                    self.assertIn(original, final["landing"]["preparation_history"])

    def test_reconcile_merge_during_renewal(self):
        scenarios = ("same-head decision before preparation", "archived exact head", "unapproved head")
        for scenario in scenarios:
            with self.subTest(scenario=scenario), self.landing_world():
                (output,), outputs = self.outputs("landing-output.zip")
                decision = self.decision(outputs=outputs)
                approved_a = self.validation(candidate="review-A")
                self.record_landing(decision, validation=approved_a)
                self.prepare(approved_a)
                initial = self.registry.get("fixture")["landing"]["prepared"]
                head_a = self.head

                if scenario != "same-head decision before preparation":
                    self.head = self.commit(self.source, "reviewed-renewal.txt")
                    self.git(self.source, "push", "--quiet", "origin", "HEAD:" + self.ref)
                    self.provider_pr(merged=False)
                new_decision = dict(decision, reference="Fixture owner records renewed landing authority")
                approved_b = self.validation(candidate="review-B")
                self.record_landing(new_decision, validation=approved_b)
                if scenario != "same-head decision before preparation":
                    self.prepare(approved_b)
                recorded = self.registry.get("fixture")["landing"]
                self.assertEqual(recorded["decisions"][-1]["reference"], new_decision["reference"])
                if scenario == "same-head decision before preparation":
                    self.assertEqual(recorded["prepared"], initial)
                else:
                    self.assertEqual(recorded["prepared"]["head"], self.head)
                    self.assertIn(initial, recorded["preparation_history"])

                if scenario == "unapproved head":
                    self.head = self.commit(self.source, "unapproved-delivery.txt")
                    self.git(self.source, "push", "--quiet", "origin", "HEAD:" + self.ref)
                    self.assertNotIn(self.head, (head_a, recorded["prepared"]["head"]))
                    self.integrate()
                else:
                    self.integrate(head=head_a)
                self.assertEqual(self.remote_tip("refs/heads/trunk"), self.merge)
                self.registry = type(self.registry)(self.registry.directory)
                report = self.finish()
                retained = self.registry.get("fixture")

                if scenario == "same-head decision before preparation":
                    self.assertEqual(report["status"], "cleanup complete", report)
                    self.assert_worker_absent()
                    self.assertIsNone(self.remote_tip())
                    self.assertFalse(output.exists())
                    request, = self.delete_requests()
                    self.assertIn("--force-with-lease=" + self.ref + ":" + head_a, request)
                    self.assertEqual(retained["landing"]["merged_preparation"], initial)
                    self.assertEqual(retained["lifecycle"]["state"], "closed")
                    releases = [item for item in retained["checkout_guard"]["history"] if item["action"] == "release"]
                    release, = releases
                    self.assertEqual(release["reference"], decision["reference"])
                    self.assertEqual(self.finish()["status"], "cleanup complete")
                    self.assertEqual(self.registry.get("fixture"), retained)
                else:
                    self.assertEqual(report["status"], "merged with cleanup pending", report)
                    self.assertNotEqual(retained["lifecycle"]["state"], "closed")
                    self.assert_worker_present()
                    self.assertEqual(self.remote_tip(), self.head)
                    self.assertEqual(self.delete_requests(), [])
                    if scenario == "archived exact head":
                        self.assertEqual(retained["landing"]["merged_preparation"], initial)
                        self.assertEqual(self.row(report, "remote_branch")["expected_oid"], head_a)
                        self.assertFalse(output.exists())
                        self.assertEqual(retained["cleanup"]["frozen_binding"]["source_head"], head_a)
                    else:
                        self.assertNotIn("merged_preparation", retained["landing"])
                        self.assertNotIn("verified_delivery", retained["landing"])
                        self.assertEqual(retained["cleanup"]["operations"], [])
                        self.assertTrue(output.exists())

    def test_protect_sibling_producer_receipt(self):
        with self.subTest("Cross-output producer proof"), self.landing_world():
            (ordinary,), outputs = self.outputs("ordinary.zip")
            original_receipt = Path(outputs[0]["producer"]["reference"])
            original_bytes = original_receipt.read_bytes()
            second_receipt = self.evidence("misclassified-proof-receipt.json", {
                "schema": 1, "flight": "fixture", "repository": self.registry.get("fixture")["repository"],
                "files": [{"path": str(original_receipt), "sha256": self.pointer(original_receipt)["sha256"],
                           "mode": stat.S_IMODE(original_receipt.stat().st_mode), "disposable": True}],
            })
            collision = {"kind": "external_output", "id": "producer-proof", "identity": str(original_receipt),
                         "producer": second_receipt}
            before = self.registry.get("fixture")
            try:
                self.record_landing(self.decision(outputs=[*outputs, collision]))
            except ValueError as error:
                self.assertRegex(str(error), r"proof|produc")
                self.assertEqual(self.registry.get("fixture"), before)
                self.assertTrue(ordinary.is_file())
            else:
                self.prepare()
                self.integrate()
                result = self.finish()
                matches = [row for row in result["artifacts"] if row["identity"] == str(original_receipt)]
                retained, = matches
                self.assertNotEqual(retained["disposition"], "cleanup_complete")
                self.assertTrue(retained["blockers"])
            self.assertEqual(original_receipt.read_bytes(), original_bytes)

        with self.subTest("Ordinary output control"), self.landing_world():
            (ordinary,), outputs = self.outputs("ordinary.zip")
            self.record_landing(self.decision(outputs=outputs))
            self.prepare()
            self.integrate()
            report = self.finish()
            self.assertEqual(report["status"], "cleanup complete", report)
            self.assertFalse(ordinary.exists())
            producer = Path(outputs[0]["producer"]["reference"])
            self.assertEqual(self.pointer(producer), outputs[0]["producer"])

    @contextlib.contextmanager
    def replaced_producer_reads(self, path, replacement):
        read_bytes = Path.read_bytes
        original = read_bytes(path)
        mode = stat.S_IMODE(path.stat().st_mode)
        staged = path.with_name(path.name + ".publication")
        replacements = []

        def publish(content):
            staged.write_bytes(content)
            staged.chmod(mode)
            staged.replace(path)

        def read(target):
            if target != path:
                return read_bytes(target)
            # Publish at the JSON read and restore before the next plan so a
            # separate digest read would still see the admitted original bytes.
            publish(replacement)
            try:
                content = read_bytes(target)
                replacements.append(content)
                return content
            finally:
                publish(original)

        with patch.object(Path, "read_bytes", read):
            yield replacements

    def test_bind_producer_digest_to_consumed_bytes(self):
        with self.subTest("Ownership cannot come from another publication"), self.landing_world():
            (output,), outputs = self.outputs("ordinary.zip")
            path = Path(outputs[0]["producer"]["reference"])
            authorized_bytes = path.read_bytes()
            declined = json.loads(authorized_bytes)
            declined["files"][0]["disposable"] = False
            path.write_text(json.dumps(declined))
            outputs[0]["producer"] = self.pointer(path)

            before = self.registry.read()
            with self.assertRaisesRegex(ValueError, "exact disposable output"):
                self.record_landing(self.decision(outputs=outputs))
            with self.replaced_producer_reads(path, authorized_bytes) as replacements:
                with self.assertRaisesRegex(ValueError, "digest|exact disposable output"):
                    self.record_landing(self.decision(outputs=outputs))
            self.assertTrue(replacements)
            self.assertEqual(self.registry.read(), before)
            self.assertTrue(output.is_file())

            path.write_bytes(authorized_bytes)
            outputs[0]["producer"] = self.pointer(path)
            self.record_landing(self.decision(outputs=outputs))
            self.prepare()
            self.integrate()
            complete = self.finish()
            self.assertEqual(complete["status"], "cleanup complete", complete)
            self.assertFalse(output.exists())

        with self.subTest("An unverified manifest cannot drop retention"), self.landing_world():
            (retained, ordinary), outputs = self.outputs("retained.zip", "ordinary.zip")
            path = Path(self.saved_assets["producer"]["reference"])
            missing_retention = path.read_bytes()
            original = json.loads(missing_retention)
            original["retained_outputs"] = [str(retained)]
            path.write_text(json.dumps(original))
            self.saved_assets["producer"] = self.pointer(path)
            retained_bytes = retained.read_bytes()

            self.record_landing(self.decision(outputs=outputs))
            self.prepare()
            self.integrate()
            self.git(self.root, "worktree", "lock", str(self.source))
            with self.replaced_producer_reads(path, missing_retention) as replacements:
                pending = self.finish()
            self.assertTrue(replacements)
            self.assertEqual(pending["status"], "merged with cleanup pending", pending)
            self.assertTrue(retained.is_file(), "An unverified publication must not remove a retained output")
            self.assertEqual(retained.read_bytes(), retained_bytes)
            self.assert_worker_present()
            self.assertIsNone(self.remote_tip())
            operations = self.registry.get("fixture")["cleanup"]["operations"]
            self.assertFalse(any(event["event"] == "intent" and event.get("artifact_id") == retained.stem
                                 for event in operations))

            resumed = self.finish()
            self.assertEqual(resumed["status"], "merged with cleanup pending", resumed)
            self.assertFalse(ordinary.exists())
            self.assertEqual(retained.read_bytes(), retained_bytes)
            self.assert_worker_present()

    def test_native_ack_and_historical_closeout(self):
        with self.subTest("Bound native acknowledgment"), self.landing_world(native=True):
            decision = self.decision()
            self.record_landing(decision)
            self.prepare()
            self.integrate()
            pending = self.finish()
            self.assertEqual(pending["status"], "merged with cleanup pending", pending)
            request, = pending["requests"]
            self.assertEqual(request["path"], str(self.source))
            self.assertEqual(request["git_dir"], str(self.admin))
            self.assertEqual(request["expected_oid"], self.head)
            self.assertTrue(self.admin.is_dir())
            self.assertIsNone(self.remote_tip(), "Independently eligible remote topic must be removed")
            self.assertEqual(self.local_tip(), self.head)
            acknowledgement = dict(request, success=True)
            held_path = self.area / "native-path-moved-with-admin-retained"
            self.source.rename(held_path)
            try:
                self.assertFalse(self.source.exists())
                self.assertTrue(self.admin.is_dir())
                rejected = self.life.acknowledge_native(self.root, self.registry, "fixture", pending,
                                                        request["artifact_id"], acknowledgement)
            finally:
                held_path.rename(self.source)
            self.assertFalse(rejected["ready"], rejected)
            self.assertIn("path/admin", " ".join(rejected["blockers"]))
            self.assertNotEqual(self.registry.get("fixture")["lifecycle"]["state"], "closed")
            self.assertEqual(self.local_tip(), self.head)

            native_result = self.remove_native(request)
            self.assertFalse(self.source.exists())
            self.assertFalse(self.admin.exists())
            self.assertEqual(self.finish()["status"], "merged with cleanup pending")
            accepted = self.life.acknowledge_native(self.root, self.registry, "fixture", pending,
                                                    request["artifact_id"], native_result)
            self.assertTrue(accepted["ready"], accepted)
            self.assertEqual(self.finish()["status"], "cleanup complete")
            closed = self.registry.get("fixture")
            self.assertEqual(closed["lifecycle"]["state"], "closed")
            outcomes = [event for event in closed["cleanup"]["operations"]
                        if event.get("operation_id") == request["operation_id"] and event["event"] == "native_ack"]
            self.assertEqual([event["state"] for event in outcomes], ["failed", "removed"])
            self.assertEqual(self.finish()["status"], "cleanup complete")
            self.assertEqual(self.registry.get("fixture"), closed)

        with self.subTest("Historical markerless route"), self.fixture():
            self.life = self.feature("flight_lifecycle")
            self.source = self.worktree(self.area / "legacy-worker", "legacy-topic")
            record = self.record(self.source)
            record["lifecycle"]["disposition"] = "historical owner record"
            self.retained_legacy(self.source, record)
            before = self.registry.read()
            files = self.snapshot([self.source])
            result = self.cli_lifecycle("retrospective", expected=2)
            self.assertEqual(result["status"], "blocked", result)
            self.assertIn("flight:registered_scope", {gap["id"] for gap in result["gaps"]})
            self.assertEqual(self.registry.read(), before)
            self.assertEqual(self.snapshot([self.source]), files)
            self.assertNotIn("landing", self.registry.get("fixture"))
            self.assertNotIn("cleanup", self.registry.get("fixture"))
