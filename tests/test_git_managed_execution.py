"""One disposable FlightCheck worker from normal Git launch through closeout."""

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from checkout_guard_cases import PRODUCT
from lifecycle_cases import LifecycleCases


class GitManagedExecutionTests(LifecycleCases, unittest.TestCase):
    outputs = {
        "ignored-private/build.bin": b"generated build product",
        "ignored-private/run.log": b"disposable duplicate log",
        "ignored-private/acceptance.json": b'{"result": "verified"}\n',
    }

    def worktree(self, path, branch=None):
        if branch != self.topic:
            return super().worktree(path, branch)
        configuration = self.configure(self.root, checkout_policy={
            "mode": "worktree-required",
            "git_fallback": True,
            "fallback_reference": "Fixture owner selects a dedicated ordinary Git worker",
        })
        record = self.record(self.root)
        record.update(issues=[81], pull_requests=[181], configuration=configuration,
                      checkout={"path": str(path), "branch": branch, "commit": self.base,
                                "management": "manual", "kind": "disposable-temporary"})
        proposal = self.area / "launch-association.json"
        observation = self.area / "observed-client.json"
        observation.write_text(json.dumps(dict(self.observation, capabilities={"native_worktree_creation": True})))
        proposal.touch(mode=0o600)
        observation.chmod(0o600)
        command = [sys.executable, "-B", str(PRODUCT / "setup/install.py"), "checkout", "launch",
                   "--checkout", str(self.root), "--registry", str(self.registry.directory),
                   "--base", self.base, "--record", str(proposal), "--client-observation", str(observation)]

        def launch(proposed, expected=0):
            proposal.write_text(json.dumps(proposed))
            completed = subprocess.run(command, cwd=self.root, env=self.env, capture_output=True, text=True, timeout=90)
            self.assertEqual(completed.returncode, expected, completed.stdout + completed.stderr)
            return completed.stdout

        occupied = self.area / "owner-occupied"
        occupied.mkdir()
        marker = occupied / "owner.txt"
        marker.write_bytes(b"unrelated owner bytes")
        conflict = dict(record, checkout=dict(record["checkout"], path=str(occupied)))
        blocked = json.loads(launch(conflict, expected=2))
        self.assertIn("destination", blocked["reason"])
        self.assertEqual(marker.read_bytes(), b"unrelated owner bytes")
        self.run_git(self.root, "show-ref", "--verify", "--quiet", "refs/heads/" + branch, expected=1)
        self.assertEqual(self.registry.read()["records"], [])

        protected_branch = branch + "-protected"
        policy_input = self.provider_control.read_bytes()
        self.provider_control.write_text(json.dumps({"classic_patterns": [protected_branch]}))
        try:
            protected_record = dict(record, checkout=dict(record["checkout"], branch=protected_branch))
            rejected = json.loads(launch(protected_record, expected=2))
        finally:
            self.provider_control.write_bytes(policy_input)
        self.assertIn("protected branch", rejected["reason"])
        self.assertFalse(path.exists())
        self.run_git(self.root, "show-ref", "--verify", "--quiet", "refs/heads/" + protected_branch, expected=1)

        control = (self.git(self.root, "symbolic-ref", "--short", "HEAD"), self.git(self.root, "rev-parse", "HEAD"))
        self.assertFalse(path.exists())
        launch(record)  # Simulate a controller missing the first success response.
        self.assertTrue(path.is_dir())
        registration = self.registry.get("fixture")
        guard = registration["checkout_guard"]
        self.assertEqual(registration["checkout"]["management"], "manual")
        self.assertEqual(guard["client_observation"]["selection"], "manual")
        self.assertIs(guard["client_observation"]["capabilities"]["native_worktree_creation"], True)
        self.assertEqual(guard["base"]["commit"], self.base)
        admin = self.git(path, "rev-parse", "--absolute-git-dir")
        self.assertEqual(guard["anchors"][str(path)]["git_dir"], admin)
        self.assertEqual(self.git(path, "rev-parse", "HEAD"), self.base)
        self.assertEqual(self.git(self.root, "rev-parse", "refs/heads/" + branch), self.base)
        recorded = self.registry.read()
        retried = json.loads(launch(record))
        self.assertEqual(retried["launch"], {"route": "git", "created": False, "control_checkout": str(self.root)})
        self.assertEqual(retried["checkout"]["git_dir"], admin)
        self.assertEqual(self.registry.read(), recorded)
        self.assertEqual(self.git(self.root, "worktree", "list", "--porcelain").splitlines().count("worktree " + str(path)), 1)
        creations = [row for row in self.git_commands() if "worktree" in row and "add" in row]
        self.assertEqual(len(creations), 1, creations)
        self.assertEqual(creations[0][creations[0].index("-C") + 1], str(self.root))
        self.assertEqual(creations[0][-5:], ["-b", branch, "--", str(path), self.base])
        self.assertEqual((self.git(self.root, "symbolic-ref", "--short", "HEAD"), self.git(self.root, "rev-parse", "HEAD")),
                         control)

        # A real Git hook can leave untracked work even though creation succeeds.
        # Adoption must leave that worktree, registration and head intact.
        unbound = self.area / "unbound-worker"
        unbound_branch = branch + "-unbound"
        unbound_record = dict(record, flight="unbound", task="task-unbound", card="card-unbound",
                              issues=[], pull_requests=[], checkout=dict(record["checkout"], path=str(unbound),
                                                                        branch=unbound_branch))
        hooks = self.area / "fixture-hooks"
        hooks.mkdir()
        hook = hooks / "post-checkout"
        hook.write_text("#!/bin/sh\nprintf 'generated during checkout\\n' > fixture-generated.txt\n")
        hook.chmod(0o700)
        self.git(self.root, "config", "core.hooksPath", str(hooks))
        try:
            incomplete = json.loads(launch(unbound_record, expected=2))
        finally:
            self.git(self.root, "config", "--unset", "core.hooksPath")
        self.assertIn("adoption failed", incomplete["reason"])
        self.assertIn("checkout adopt", incomplete["reason"])
        self.assertIn(str(unbound), incomplete["reason"])
        self.assertEqual((unbound / "fixture-generated.txt").read_bytes(), b"generated during checkout\n")
        self.assertTrue(Path(self.git(unbound, "rev-parse", "--absolute-git-dir")).is_dir())
        self.assertEqual(self.git(self.root, "rev-parse", "refs/heads/" + unbound_branch), self.base)
        self.assertEqual(self.registry.read(), recorded)
        self.assertIn("destination exists", json.loads(launch(unbound_record, expected=2))["reason"])
        self.assertEqual(len([row for row in self.git_commands() if "worktree" in row and "add" in row]), 2)
        self.configure(path, checkout_policy=configuration["values"]["checkout_policy"])
        return path

    def adopt(self, path, record=None, **kwargs):
        # The launcher owns the fixture's first adoption. LifecycleCases.world
        # proceeds through its normal setup with the verified binding.
        return self.guard.verify(path, self.registry, record["flight"], policy=self.policy)

    def inventory(self, **kwargs):
        inventory = super().inventory(**kwargs)
        for row in inventory:
            if row["kind"] == "worktree":
                row["git_managed"] = True
                row["owned_ignored_prefixes"].extend(self.outputs)
        return inventory

    def git_commands(self):
        return [json.loads(line)["args"] for line in self.git_calls.read_text().splitlines()]

    def cleanup_commands(self):
        return [args for args in self.git_commands() if ("worktree" in args and "remove" in args)
                or ("update-ref" in args and "-d" in args)
                or ("push" in args and any(arg.startswith(":refs/heads/") for arg in args))]

    def test_git_worker_full_closeout(self):
        with self.world(grant=False):
            ref = "refs/heads/" + self.topic
            admin = Path(self.git(self.source, "rev-parse", "--absolute-git-dir"))
            common = self.git(self.root, "rev-parse", "--absolute-git-dir")
            verified = self.guard.verify(self.source, self.registry, "fixture", policy=self.policy)
            record = self.registry.get("fixture")
            self.assertTrue(verified["checkout"]["isolated"])
            self.assertEqual(verified["checkout"]["git_common_dir"], common)
            self.assertEqual(verified["checkout"]["git_dir"], str(admin))
            self.assertEqual(record["checkout"]["management"], "manual")
            self.assertEqual(record["configuration"]["values"]["checkout_policy"]["mode"], "worktree-required")
            self.assertEqual(record["checkout_guard"]["base"]["commit"], self.base)
            self.assertFalse(self.source.is_relative_to(Path.home() / ".codex/worktrees"))
            self.assertFalse(self.registry.directory.is_relative_to(self.source))
            self.git(self.root, "merge-base", "--is-ancestor", self.head, self.merge)
            self.assertEqual(self.git(self.root, "ls-remote", "--refs", str(self.remote), "refs/heads/trunk"),
                             self.merge + "\trefs/heads/trunk")
            self.assertEqual(self.git(self.root, "ls-remote", "--refs", str(self.remote), ref),
                             self.head + "\t" + ref)
            self.assertEqual(self.git(self.root, "rev-parse", ref), self.head)
            self.assertTrue(admin.is_dir())
            self.assertIn("worktree " + str(self.source), self.git(self.root, "worktree", "list", "--porcelain"))

            inventory = self.inventory()
            with self.assertRaisesRegex(self.life.LifecycleError, "owner"):
                self.life.register_cleanup(self.root, self.registry, "fixture", inventory=inventory,
                                           reference=self.owner_reference)
            self.assertEqual(self.cleanup_commands(), [])

            neighbor = self.worktree(self.area / "active-neighbor", "active-neighbor")
            neighbor_ref = "refs/heads/active-neighbor"
            neighbor_head = self.git(neighbor, "rev-parse", "HEAD")
            self.git(neighbor, "push", "--quiet", "origin", "HEAD:" + neighbor_ref)
            self.registry.save(self.record(neighbor, flight="active-neighbor"),
                               expected_revision=self.registry.read()["revision"])
            cache = neighbor / "ignored-private/shared.cache"
            cache.parent.mkdir()
            cache.write_bytes(b"another flight's cache")

            record["grants"]["cleanup"] = [{"authority": "owner", "reference": self.owner_reference,
                                            "inventory": copy.deepcopy(inventory)}]
            record["grant_reference"] = self.owner_reference
            self.registry.save(record, expected_revision=self.registry.read()["revision"])
            self.life.register_cleanup(self.root, self.registry, "fixture", inventory=inventory,
                                       reference=self.owner_reference)
            for name, contents in self.outputs.items():
                path = self.source / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(contents)
            self.saved_assets = self.preservation(extra=self.outputs)
            manifest = Path(self.saved_assets["producer"]["reference"])
            producer = json.loads(manifest.read_bytes())
            producer["retained_outputs"] = [str(cache)]
            manifest.write_text(json.dumps(producer))
            self.saved_assets["producer"]["sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
            self.client_state.update(available=False, reference="No native removal capability in this fixture")

            plan = self.plan()
            self.assertTrue(plan["integration"]["verified"], plan)
            self.assertEqual({(row["kind"], row["identity"]) for row in plan["artifacts"]},
                             {("worktree", str(self.source)), ("local_branch", ref), ("remote_branch", ref)})
            self.assertEqual(self.row(plan, "worktree")["removal_route"], "git")
            self.assertEqual(self.row(plan, "local_branch")["requires"], [str(self.source)])

            requests = []
            result = self.apply(plan, native_cleanup=requests.append)
            self.assertTrue(result["cleanup_complete"], result)
            self.assertTrue(result["disposition_complete"], result)
            self.assertEqual(requests, [])
            commands = self.cleanup_commands()
            self.assertEqual(len(commands), 3, commands)
            worktree_remove = next(args for args in commands if "worktree" in args)
            local_remove = next(args for args in commands if "update-ref" in args)
            remote_remove = next(args for args in commands if "push" in args)
            self.assertEqual(worktree_remove[-4:], ["worktree", "remove", "--", str(self.source)])
            self.assertEqual(local_remove[-5:], ["update-ref", "--no-deref", "-d", ref, self.head])
            self.assertLess(commands.index(worktree_remove), commands.index(local_remove))
            self.assertEqual(remote_remove[-4:], ["push", "--force-with-lease=" + ref + ":" + self.head,
                                                  self.row(plan, "remote_branch")["endpoint"], ":" + ref])
            self.assertFalse(self.source.exists())
            self.assertFalse(admin.exists())
            remaining = self.git(self.root, "worktree", "list", "--porcelain")
            self.assertNotIn("worktree " + str(self.source), remaining)
            self.assertIn("worktree " + str(neighbor), remaining)
            self.run_git(self.root, "show-ref", "--verify", "--quiet", ref, expected=1)
            self.run_git(self.root, "ls-remote", "--exit-code", "--refs", str(self.remote), ref, expected=2)
            self.assertEqual(self.git(self.root, "rev-parse", neighbor_ref), neighbor_head)
            self.assertEqual(self.git(self.root, "ls-remote", "--refs", str(self.remote), neighbor_ref),
                             neighbor_head + "\t" + neighbor_ref)
            self.assertEqual(self.git(self.root, "symbolic-ref", "--short", "HEAD"), "trunk")
            self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), self.merge)
            self.assertEqual(cache.read_bytes(), b"another flight's cache")

            worktree = self.row(result, "worktree")
            for key in ("path_exists", "git_admin_exists", "git_worktree_registered"):
                self.assertIs(worktree[key], False)
            outputs = {row["path"]: row for row in worktree["outputs"]}
            for name in self.outputs:
                self.assertFalse((self.source / name).exists())
                self.assertEqual(outputs[name]["state"], "absent")
            self.assertEqual(outputs[str(cache)]["state"], "outside_scope")
            self.assertIn("active flight", outputs[str(cache)]["reason"])
            evidence = outputs["ignored-private/acceptance.json"]
            durable_copy = Path(evidence["copy"])
            self.assertFalse(durable_copy.is_relative_to(self.source))
            contents = durable_copy.read_bytes()
            self.assertEqual(contents, self.outputs["ignored-private/acceptance.json"])
            self.assertEqual(hashlib.sha256(contents).hexdigest(), evidence["sha256"])

            release = self.guard.release(self.registry, "fixture", self.owner_reference,
                                         policy=self.policy, control_checkout=self.root)
            self.assertEqual(release["status"], "released")
            closed = self.registry.get("fixture")
            self.assertEqual(closed["lifecycle"]["state"], "closed")
            self.assertTrue(closed["cleanup"]["closure"]["cleanup_complete"])
            self.assertEqual(self.row(closed["cleanup"]["closure"], "worktree")["outputs"], worktree["outputs"])
            self.assertTrue(self.apply(plan)["cleanup_complete"])
            repeated = self.guard.release(self.registry, "fixture", self.owner_reference,
                                          policy=self.policy, control_checkout=self.root)
            self.assertTrue(repeated["idempotent"])
            self.assertEqual(self.registry.get("fixture"), closed)
            self.assertEqual(self.cleanup_commands(), commands)
