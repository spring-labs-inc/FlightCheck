"""Public cleanup recovery witnesses against disposable Git and GitHub fixtures."""

import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tarfile
import unittest
from unittest.mock import patch

from checkout_guard_cases import PRODUCT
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

    @staticmethod
    def owner(scope, reference):
        return {"schema": 1, "authority": "owner", "scope": scope, "reference": reference}

    def capture_remote_readback(self, remote, *, include_target=False, mirror_stdout=None,
                                login=None, home=None, trace=None):
        command = ["/usr/bin/git", "ls-remote", "--refs", remote]
        if include_target:
            command.append("refs/heads/trunk")
        command.append(self.ref)
        summary = ['oid=$(awk -v ref="$ref" \'$2 == ref { print $1 }\' "$out/live-refs.tsv")']
        if include_target:
            summary.extend(('main=$(awk -v ref=refs/heads/trunk \'$2 == ref { print $1 }\' "$out/live-refs.tsv")',
                            'printf \'{"remote":"%s","main":"%s"}\\n\' "$oid" "$main"'))
        else:
            summary.append('printf \'{"remote":"%s"}\\n\' "$oid"')
        redirect = shlex.join(command[:-1]) + ' "$ref" > "$out/live-refs.tsv"'
        readback = [redirect] if mirror_stdout is None else [
            'if false; then', redirect, 'fi',
            '/bin/cp ' + shlex.quote(str(mirror_stdout)) + ' "$out/live-refs.tsv"',
        ]
        script = "\n".join((
            "set -eu",
            f"out=$(mktemp -d {self.area / 'remote-readback.XXXXXXXX'})",
            'printf \'Evidence: %s\\n\' "$out"',
            "root=" + shlex.quote(str(self.root)),
            "ref=" + shlex.quote(self.ref),
            'cd "$root"',
            *readback,
            *summary,
        ))
        if login is None:
            login = os.environ.get("FLIGHTCHECK_FIXTURE_LOGIN_CAPTURE") == "1"
        invocation = ["/bin/bash", "-lc", script] if login else [
            "/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "/bin/bash", "--noprofile", "--norc", "-c", script,
        ]
        # The actual Git command must stay in the disposable fixture. Translate
        # its canonical provider URL to the bare repo selected by fixture Git.
        endpoint = self.git(self.root, "remote", "get-url", "--push", "origin")
        effective = self.git(self.root, "ls-remote", "--get-url", str(self.remote))
        env = dict(self.env, HOME=str(home or self.area))
        if trace is not None:
            self.assertTrue(login)
            env["GIT_TRACE2_EVENT"] = str(trace)
        rewrite_key = "url." + effective + ".insteadOf"
        self.git(self.root, "config", "--add", rewrite_key, endpoint)
        try:
            native = subprocess.run(invocation, cwd=self.root, env=env, check=True, text=True,
                                    capture_output=True, timeout=15)
        finally:
            self.git(self.root, "config", "--fixed-value", "--unset-all", rewrite_key, endpoint)
        output = Path(native.stdout.splitlines()[0].removeprefix("Evidence: ")) / "live-refs.tsv"
        source = self.evidence(f"{output.parent.name}-native-event.json", {"type": "event_msg",
            "payload": {"type": "item_completed", "item": {"type": "CommandExecution", "status": "completed",
                "exit_code": native.returncode, "cwd": self.root.as_uri(),
                "command": invocation, "aggregated_output": native.stdout}}})
        return {"schema": 1, "kind": "git-ls-remote-capture", "argv": command,
                "cwd": str(self.root), "exit_code": 0, "stdout": self.pointer(output), "source": source}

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
        endpoint = self.git(self.root, "remote", "get-url", "--push", "origin")
        captured = self.capture_remote_readback(endpoint)
        observation = captured["stdout"]
        original = self.registry.get("fixture")
        repository = original["repository"]
        binding = self.evidence("recorded-readback-landing.json", {"repository": repository,
            "preparation": original["landing"]["merged_preparation"], "delivery": original["landing"]["verified_delivery"]})
        execution = self.evidence("original-remote-execution.json", captured)
        capture = self.evidence("original-endpoint-capture.json", {"schema": 1, "repository": repository,
            "endpoint": endpoint, "ref": self.ref, "oid": self.head, "exit_code": 0, "cwd": str(self.root),
            "capture_reference": "Disposable Git observation before removal",
            "argv": captured["argv"], "stdout": observation, "command_log": execution, "origin_binding": binding})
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
            self.assertEqual(len(preview["acknowledgeable_gaps"]), 7)
            worker, local, remote = preview["artifacts"]
            self.assertTrue(all(row["state"] == "currently_absent" for row in (worker, local, remote)))
            self.assertNotIn("provider_deletion", local)
            self.assertEqual(remote["provider_deletion"], {"provider": "github", "pull_request": 181,
                "ref": self.ref, "created_at": "2026-12-12T00:00:00Z", "actor": "provider-user"})
            owner = dict(self.owner(preview["decision_scope"], "Owner accepts the seven historical gaps"),
                         acknowledge=preview["acknowledgeable_gaps"])
            incomplete = dict(owner, acknowledge=owner["acknowledge"][:-1])
            blocked = self.retrospective(evidence, incomplete, expected=2)
            self.assertIn("exact acknowledgeable gaps", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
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
            history = self.registry.get("fixture")["checkout_guard"]["history"]
            self.assertEqual([entry["reference"] for entry in history if entry["action"] == "release"], [owner["reference"]])
            self.assert_no_disposition_commands(start)

    def test_release_blocks_origin_ref_reappearing_after_owner_acknowledgment(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            self.remove_outside_lifecycle()
            preview = self.retrospective(evidence)
            owner = dict(self.owner(preview["decision_scope"], "Owner accepts the exact preview"),
                         acknowledge=preview["acknowledgeable_gaps"])
            self.assertTrue(self.retrospective(evidence, owner)["disposition_complete"])
            accepted = self.registry.get("fixture")
            self.git(self.root, "push", "--quiet", "origin", self.head + ":" + self.ref)
            start = len(self.git_calls.read_text().splitlines())
            with self.assertRaisesRegex(ValueError, "requires fresh absence"):
                self.guard.release(self.registry, "fixture", owner["reference"], policy=self.policy,
                                   control_checkout=self.root)
            self.assertEqual(self.remote_tip(), self.head)
            self.assertEqual(self.registry.get("fixture"), accepted)
            self.assert_no_disposition_commands(start)

    def test_absence_at_different_origin_endpoint_is_insufficient(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            endpoint_a = self.git(self.root, "remote", "get-url", "--push", "origin")
            endpoint_b = "https://github.com/fixture/repo"
            mirror = self.area / "alternate-origin.git"
            self.git(self.root, "init", "--bare", str(mirror))
            target = "refs/heads/trunk"
            self.git(self.root, "push", "--quiet", str(mirror), self.merge + ":" + target)
            wrapper = self.area / "tools" / "git"
            script = wrapper.read_text()
            marker = "if op in ('ls-remote','push'):\n"
            alternate = (f"if op=='ls-remote' and ({endpoint_a!r} in a or pinned_endpoint=={endpoint_a!r}): "
                         "print('Fixture original origin unavailable', file=sys.stderr); sys.exit(75)\n"
                         f"if op=='ls-remote': a=[{str(mirror)!r} if x=={endpoint_b!r} else x for x in a]\n")
            self.assertIn(marker, script)
            wrapper.write_text(script.replace(marker, alternate + marker, 1))
            self.git(self.root, "remote", "set-url", "origin", endpoint_b)
            self.assertEqual(self.git(self.root, "ls-remote", "--refs", endpoint_b, self.ref), "")
            self.assertEqual(self.git(self.root, "ls-remote", "--refs", endpoint_b, target), self.merge + "\t" + target)
            start = len(self.git_calls.read_text().splitlines())
            blocked = self.retrospective(evidence, expected=2)
            self.assertIn("actual target endpoint changed", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
            self.assert_no_disposition_commands(start)
            self.git(self.root, "remote", "set-url", "origin", endpoint_a)
            start = len(self.git_calls.read_text().splitlines())
            blocked = self.retrospective(evidence, expected=2)
            self.assertIn("Fixture original origin unavailable", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
            self.assert_no_disposition_commands(start)

    def test_actual_endpoint_survives_a_second_git_url_rewrite(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            self.remove_outside_lifecycle()
            preview = self.retrospective(evidence)
            owner = dict(self.owner(preview["decision_scope"], "Owner accepts the exact absence preview"),
                         acknowledge=preview["acknowledgeable_gaps"])
            self.assertTrue(self.retrospective(evidence, owner)["disposition_complete"])
            accepted = self.registry.get("fixture")
            endpoint = self.git(self.root, "remote", "get-url", "--push", "origin")
            mirror = self.area / "alternate-origin.git"
            self.git(self.root, "clone", "--bare", str(self.remote), str(mirror))
            self.git(self.root, "push", "--quiet", "origin", self.head + ":" + self.ref)
            configured_url = endpoint.removesuffix(".git")
            self.git(self.root, "remote", "set-url", "origin", configured_url)
            self.git(self.root, "config", "url." + endpoint + ".pushInsteadOf", configured_url)
            self.git(self.root, "config", "url." + str(mirror) + ".insteadOf", endpoint)
            # Let the disposable Git read the original canonical argument under
            # the active rewrite. No fixture command accesses the network.
            shim = self.area / "tools" / "git"
            marker = "if op in ('ls-remote','push'):\n"
            body = shim.read_text()
            self.assertIn(marker, body)
            shim.write_text(body.replace(marker, "if op=='ls-remote' and " + repr(endpoint) + " in a:\n"
                                        " os.execv(" + repr(self.real_git) + ",[" + repr(self.real_git) + ",*a])\n" + marker, 1))
            self.assertEqual(self.git(self.root, "remote", "get-url", "--push", "--all", "origin"), endpoint)
            self.assertEqual(self.git(self.root, "ls-remote", "--get-url", endpoint), str(mirror))
            self.assertEqual(self.git(self.root, "ls-remote", "--refs", endpoint, "refs/heads/trunk"),
                             self.merge + "\trefs/heads/trunk")
            self.assertEqual(self.git(self.root, "ls-remote", "--refs", endpoint, self.ref), "")
            self.assertEqual(self.remote_tip(), self.head)
            start = len(self.git_calls.read_text().splitlines())
            with self.subTest(gate="preview"):
                blocked = self.retrospective(evidence, expected=2)
                self.assertIn("requires fresh absence", " ".join(blocked["blockers"]))
                self.assertEqual(self.registry.get("fixture"), accepted)
            with self.subTest(gate="release"):
                with self.assertRaisesRegex(ValueError, "requires fresh absence"):
                    self.guard.release(self.registry, "fixture", owner["reference"], policy=self.policy,
                                       control_checkout=self.root)
                self.assertEqual(self.registry.get("fixture"), accepted)
            self.assertEqual(self.remote_tip(), self.head)
            amendment = self.registry.get("fixture")["cleanup"]["owner_amendments"][-1]
            self.assertIn(str(self.admin), amendment["observations"][0]["reservations"]["paths"])
            self.assertEqual(amendment["observations"][2]["reservations"]["refs"], [self.ref])
            self.assert_no_disposition_commands(start)

            # The recorded endpoint can still provide genuine absence while
            # the default literal Git read continues to resolve to the mirror.
            self.git(self.remote, "update-ref", "-d", self.ref, self.head)
            fresh = self.retrospective(evidence)
            self.assertEqual(fresh["decision_scope"], preview["decision_scope"])
            release = self.guard.release(self.registry, "fixture", owner["reference"], policy=self.policy,
                                         control_checkout=self.root)
            self.assertEqual(release["record"]["lifecycle"]["state"], "closed")
            self.assertEqual(release["record"]["cleanup"]["owner_amendments"], accepted["cleanup"]["owner_amendments"])
            self.assertTrue(self.associations.reservation_conflicts(release["record"], path=str(self.admin)))

    def test_renew_stale_owner_decision_before_release(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            self.remove_outside_lifecycle()
            before = self.registry.get("fixture")
            preview = self.retrospective(evidence)
            owner = dict(self.owner(preview["decision_scope"], "Owner accepts original provider observations"),
                         acknowledge=preview["acknowledgeable_gaps"])
            first = self.retrospective(evidence, owner)
            original_amendment = self.registry.get("fixture")["cleanup"]["owner_amendments"][-1]
            timeline = json.loads(self.deletion_timeline.read_text())
            nodes = timeline["data"]["repository"]["pullRequest"]["timelineItems"]["nodes"]
            nodes.append({"__typename": "HeadRefRestoredEvent", "createdAt": "2026-12-13T00:00:00Z"})
            self.deletion_timeline.write_text(json.dumps(timeline))
            start = len(self.git_calls.read_text().splitlines())

            blocked = self.retrospective(evidence, owner, expected=2)
            self.assertIn("fresh retrospective preview", " ".join(blocked["blockers"]))
            with self.assertRaisesRegex(ValueError, "Owner decision does not match"):
                self.guard.release(self.registry, "fixture", owner["reference"], policy=self.policy,
                                   control_checkout=self.root)

            fresh = self.retrospective(evidence)
            self.assertIsNone(fresh["artifacts"][2]["provider_deletion"])
            renewed = dict(self.owner(fresh["decision_scope"], "Owner accepts current provider observations"),
                           acknowledge=fresh["acknowledgeable_gaps"])
            second = self.retrospective(evidence, renewed)
            self.assertNotEqual(first["amendment"], second["amendment"])
            with self.assertRaisesRegex(ValueError, "recorded post-merge owner decision"):
                self.guard.release(self.registry, "fixture", owner["reference"], policy=self.policy,
                                   control_checkout=self.root)
            released = self.guard.release(self.registry, "fixture", renewed["reference"], policy=self.policy,
                                          control_checkout=self.root)["record"]
            self.assertEqual(released["grants"], before["grants"])
            amendments = released["cleanup"]["owner_amendments"]
            self.assertEqual(amendments[0], original_amendment)
            self.assertEqual(amendments[1]["supersedes"], first["amendment"])
            self.assertTrue(self.associations.reservation_conflicts(released, path=str(self.admin)))
            self.assertTrue(self.guard.release(self.registry, "fixture", renewed["reference"], policy=self.policy,
                                              control_checkout=self.root)["idempotent"])
            history = self.registry.get("fixture")["checkout_guard"]["history"]
            self.assertEqual([entry["reference"] for entry in history if entry["action"] == "release"], [renewed["reference"]])
            self.assert_no_disposition_commands(start)

    def test_historical_remote_provenance_and_event_limits(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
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
            evidence["pre_removal"] = pointer
            endpoint_capture = json.loads(Path(observation["remote_readback"]["reference"]).read_text())
            mirror_readback = self.area / "historical-mirror.tsv"
            mirror_readback.write_text(self.git(self.root, "ls-remote", "--refs", str(mirror), self.ref) + "\n")
            mirror_stdout = self.pointer(mirror_readback)
            self.assertEqual(mirror_stdout["sha256"], endpoint_capture["stdout"]["sha256"])
            self.assertTrue(self.retrospective(evidence)["ready"])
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

    def test_historical_remote_attachment_controls(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            observation = json.loads(Path(evidence["pre_removal"]["reference"]).read_text())
            explicit = json.loads(Path(observation["remote_readback"]["reference"]).read_text())
            explicit_execution = json.loads(Path(explicit["command_log"]["reference"]).read_text())
            named_execution = self.capture_remote_readback("origin")
            named = dict(explicit, argv=named_execution["argv"], stdout=named_execution["stdout"],
                         command_log=self.evidence("named-execution.json", named_execution))

            mirror = self.area / "historical-mirror.git"
            self.git(self.root, "clone", "--bare", str(self.remote), str(mirror))
            mirror_readback = self.area / "historical-mirror.tsv"
            mirror_readback.write_text(self.git(self.root, "ls-remote", "--refs", str(mirror), self.ref) + "\n")
            mirror_stdout = self.pointer(mirror_readback)
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())

            def supply(capture):
                source = self.evidence("attachment-readback.json", capture)
                evidence["pre_removal"] = self.evidence("attachment-observation.json",
                                                        dict(observation, remote_readback=source))

            for name, capture, execution in (("explicit", explicit, explicit_execution), ("named", named, named_execution)):
                self.assertEqual(capture["stdout"]["sha256"], mirror_stdout["sha256"])
                supply(capture)
                preview = self.retrospective(evidence)
                self.assertTrue(preview["ready"])
                owner = dict(self.owner(preview["decision_scope"], "Accept the genuine " + name + " capture"),
                             acknowledge=preview["acknowledgeable_gaps"])
                coordinated = self.evidence(f"{name}-coordinated.json", dict(execution, stdout=mirror_stdout))
                missing_source = self.evidence(f"{name}-missing-source.json",
                                               {key: value for key, value in execution.items() if key != "source"})
                cases = [
                    ("single-stdout-swap", dict(capture, stdout=mirror_stdout), "execution and stdout do not match"),
                    ("coordinated-stdout-swap", dict(capture, stdout=mirror_stdout, command_log=coordinated),
                     "exact stdout attachment"),
                    ("missing-native-event", dict(capture, command_log=missing_source), "exact stdout attachment"),
                ]
                if name == "named":
                    cases.extend([
                        ("missing-command-log", {key: value for key, value in capture.items() if key != "command_log"},
                         "capture binding execution"),
                        ("foreign-command-log", dict(capture, command_log=explicit["command_log"]),
                         "execution and stdout do not match"),
                    ])
                for case, altered, diagnostic in cases:
                    for decision in (None, owner):
                        with self.subTest(remote=name, attachment=case, owner=decision is not None):
                            supply(altered)
                            result = self.retrospective(evidence, decision, expected=2)
                            self.assertIn(diagnostic, " ".join(result["blockers"]))
                            self.assertFalse(result["ready"])
                            self.assertEqual(self.registry.get("fixture"), original)
            self.assert_worker_absent()
            self.assertIsNone(self.local_tip())
            self.assertIsNone(self.remote_tip())
            self.assert_no_disposition_commands(start)

    def test_historical_stdout_binds_all_requested_refs(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            observation = json.loads(Path(evidence["pre_removal"]["reference"]).read_text())
            template = json.loads(Path(observation["remote_readback"]["reference"]).read_text())
            original = self.registry.get("fixture")
            origin_binding = self.evidence("target-observation-landing.json", {"repository": original["repository"],
                "preparation": original["landing"]["merged_preparation"], "delivery": original["landing"]["verified_delivery"]})
            captures = [self.capture_remote_readback(remote, include_target=True)
                        for remote in (observation["endpoint"], "origin")]
            self.remove_outside_lifecycle()
            start = len(self.git_calls.read_text().splitlines())
            for execution in captures:
                remote = execution["argv"][3]
                with self.subTest(remote=remote):
                    stdout = Path(execution["stdout"]["reference"])
                    captured = stdout.read_bytes()
                    target = next(line for line in captured.splitlines() if line.endswith(b"\trefs/heads/trunk"))
                    self.assertNotEqual(target, f"{self.base}\trefs/heads/trunk".encode())
                    source = execution["source"]
                    capture = dict(template, argv=execution["argv"], stdout=execution["stdout"],
                                   command_log=self.evidence("target-execution.json", execution))
                    if remote == "origin":
                        capture["origin_binding"] = origin_binding
                    accepted_capture = self.evidence("target-capture.json", capture)
                    evidence["pre_removal"] = self.evidence("target-observation.json",
                                                            dict(observation, remote_readback=accepted_capture))
                    preview = self.retrospective(evidence)
                    self.assertEqual(preview["status"], "review_required")
                    self.assertEqual(len(preview["acknowledgeable_gaps"]), 7)
                    owner = dict(self.owner(preview["decision_scope"], "Accept the original readback"),
                                 acknowledge=preview["acknowledgeable_gaps"])
                    changed_bytes = captured.replace(target, f"{self.base}\trefs/heads/trunk".encode(), 1)
                    try:
                        stdout.write_bytes(changed_bytes)
                        attached = self.pointer(stdout)
                        changed_log = self.evidence("rewritten-target-execution.json", dict(execution, stdout=attached))
                        self.assertEqual(json.loads(Path(changed_log["reference"]).read_text())["source"], source)
                        changed_capture = self.evidence("rewritten-target-capture.json",
                                                        dict(capture, stdout=attached, command_log=changed_log))
                        evidence["pre_removal"] = self.evidence("rewritten-target-observation.json",
                                                                dict(observation, remote_readback=changed_capture))
                        for decision in (None, owner):
                            result = self.retrospective(evidence, decision, expected=2)
                            self.assertIn("every stdout ref and OID", " ".join(result["blockers"]))
                    finally:
                        stdout.write_bytes(captured)
            self.assertEqual(self.registry.get("fixture"), original)
            self.assert_worker_absent()
            self.assert_no_disposition_commands(start)

    def test_native_redirect_must_have_executed(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            evidence_pointer = evidence["pre_removal"]
            observation = json.loads(Path(evidence_pointer["reference"]).read_text())
            template = json.loads(Path(observation["remote_readback"]["reference"]).read_text())
            mirror = self.area / "readback-mirror.git"
            self.git(self.root, "clone", "--bare", str(self.remote), str(mirror))
            mirror_stdout = self.area / "mirror.tsv"
            result = subprocess.run(["/usr/bin/git", "ls-remote", "--refs", str(mirror), "refs/heads/trunk", self.ref],
                                    cwd=self.root, env=self.env, check=True, capture_output=True, timeout=15)
            mirror_stdout.write_bytes(result.stdout)
            captures = [(self.capture_remote_readback(remote, include_target=True),
                         self.capture_remote_readback(remote, include_target=True, mirror_stdout=mirror_stdout))
                        for remote in ("origin", observation["endpoint"])]
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())

            def supply(execution):
                log = self.evidence("readback-native-execution.json", execution)
                capture = self.evidence("readback-native-capture.json", dict(template, argv=execution["argv"],
                                        stdout=execution["stdout"], command_log=log))
                evidence["pre_removal"] = self.evidence("readback-native-observation.json",
                                                        dict(observation, remote_readback=capture))

            for genuine, bypassed in captures:
                with self.subTest(remote=genuine["argv"][3]):
                    self.assertEqual(genuine["stdout"]["sha256"], bypassed["stdout"]["sha256"])
                    supply(genuine)
                    preview = self.retrospective(evidence)
                    self.assertTrue(preview["ready"])
                    self.assertEqual(len(preview["acknowledgeable_gaps"]), 7)
                    owner = dict(self.owner(preview["decision_scope"], "Accept observed absence"),
                                 acknowledge=preview["acknowledgeable_gaps"])
                    supply(bypassed)
                    for decision in (None, owner):
                        blocked = self.retrospective(evidence, decision, expected=2)
                        self.assertIn("execution provenance", " ".join(blocked["blockers"]))
                        self.assertFalse(blocked["ready"])
                        self.assertEqual(self.registry.get("fixture"), original)
            self.assert_worker_absent()
            self.assertIsNone(self.local_tip())
            self.assertIsNone(self.remote_tip())
            self.assert_no_disposition_commands(start)

    def test_native_readback_ignores_login_startup_evidence(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            observation = json.loads(Path(evidence["pre_removal"]["reference"]).read_text())
            template = json.loads(Path(observation["remote_readback"]["reference"]).read_text())
            home = self.area / "login-home"
            home.mkdir()
            captures = []
            for name, remote in (("named", "origin"), ("explicit", observation["endpoint"])):
                genuine_trace = self.area / f"{name}-git.jsonl"
                login = self.capture_remote_readback(remote, include_target=True, login=True, home=home,
                                                     trace=genuine_trace)
                started = [row["argv"] for row in map(json.loads, genuine_trace.read_text().splitlines())
                           if row.get("event") == "start"]
                self.assertTrue(any(Path(argv[0]).name == "git" and argv[1:] == login["argv"][1:]
                                    for argv in started), started)
                item = json.loads(Path(login["source"]["reference"]).read_text())["payload"]["item"]
                summary = item["aggregated_output"].splitlines()[1]
                startup_witness = self.area / f"{name}-startup-ran"
                profile = home / ".bash_profile"
                profile.write_text("\n".join((
                    'out=$(mktemp -d ' + str(self.area / 'remote-readback.XXXXXXXX') + ')',
                    'printf \'Evidence: %s\\n\' "$out"',
                    '/bin/cp ' + shlex.quote(login["stdout"]["reference"]) + ' "$out/live-refs.tsv"',
                    "printf '%s\\n' " + shlex.quote(summary),
                    "printf '%s\\n' startup > " + shlex.quote(str(startup_witness)),
                    "exit 0",
                )) + "\n")
                try:
                    bypass_trace = self.area / f"{name}-startup-git.jsonl"
                    bypassed = self.capture_remote_readback(remote, include_target=True, login=True, home=home,
                                                            trace=bypass_trace)
                finally:
                    profile.unlink()
                self.assertTrue(startup_witness.is_file())
                self.assertFalse(bypass_trace.exists())
                bypass_item = json.loads(Path(bypassed["source"]["reference"]).read_text())["payload"]["item"]
                self.assertEqual(item["command"], bypass_item["command"])
                genuine = self.capture_remote_readback(remote, include_target=True)
                self.assertEqual(genuine["stdout"]["sha256"], bypassed["stdout"]["sha256"])
                captures.append((name, genuine, bypassed))
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())

            def supply(execution):
                log = self.evidence("startup-execution.json", execution)
                capture = self.evidence("startup-readback.json", dict(template, argv=execution["argv"],
                                        stdout=execution["stdout"], command_log=log))
                evidence["pre_removal"] = self.evidence("startup-observation.json",
                                                        dict(observation, remote_readback=capture))

            for name, genuine, bypassed in captures:
                with self.subTest(remote=name):
                    supply(genuine)
                    preview = self.retrospective(evidence)
                    self.assertTrue(preview["ready"])
                    suffix = ":historical_origin_resolution" if name == "named" else ":historical_explicit_url_resolution"
                    self.assertTrue(any(gap.endswith(suffix) for gap in preview["acknowledgeable_gaps"]))
                    owner = dict(self.owner(preview["decision_scope"], "Accept the genuine startup-free readback"),
                                 acknowledge=preview["acknowledgeable_gaps"])
                    supply(bypassed)
                    for decision in (None, owner):
                        blocked = self.retrospective(evidence, decision, expected=2)
                        self.assertIn("clean startup boundary", " ".join(blocked["blockers"]))
                        self.assertFalse(blocked["ready"])
                        self.assertEqual(self.registry.get("fixture"), original)
            self.assert_worker_absent()
            self.assertIsNone(self.local_tip())
            self.assertIsNone(self.remote_tip())
            self.assert_no_disposition_commands(start)

    def test_literal_historical_url_requires_resolution_acknowledgment(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            observation = json.loads(Path(evidence["pre_removal"]["reference"]).read_text())
            template = json.loads(Path(observation["remote_readback"]["reference"]).read_text())
            endpoint = observation["endpoint"]
            mirror = self.area / "url-rewrite-mirror.git"
            self.git(self.root, "clone", "--bare", str(self.remote), str(mirror))
            self.assertEqual(self.git(self.root, "ls-remote", "--get-url", endpoint), str(self.remote))
            direct = self.capture_remote_readback(endpoint, include_target=True)
            rewrite = "url." + str(mirror) + ".insteadOf"
            self.git(self.root, "config", rewrite, str(self.remote))
            try:
                self.assertEqual(self.git(self.root, "ls-remote", "--get-url", endpoint), str(mirror))
                redirected = self.capture_remote_readback(endpoint, include_target=True)
            finally:
                self.git(self.root, "config", "--unset-all", rewrite)
            self.assertEqual(self.git(self.root, "ls-remote", "--get-url", endpoint), str(self.remote))
            self.assertEqual(direct["stdout"]["sha256"], redirected["stdout"]["sha256"])
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())

            def supply(execution, **overrides):
                log = self.evidence("literal-execution.json", execution)
                capture = self.evidence("literal-readback.json", dict(template, argv=execution["argv"],
                                        stdout=execution["stdout"], cwd=execution["cwd"], command_log=log, **overrides))
                evidence["pre_removal"] = self.evidence("literal-observation.json", dict(observation, remote_readback=capture))

            for execution in (redirected, direct):
                supply(execution)
                preview = self.retrospective(evidence)
                self.assertEqual(preview["status"], "review_required")
                self.assertEqual(preview["evidence"]["historical_remote_readback"]["method"], "explicit_url_unresolved")
                gap, = [gap for gap in preview["acknowledgeable_gaps"] if gap.endswith(":historical_explicit_url_resolution")]
                owner = dict(self.owner(preview["decision_scope"], "Accept the unresolved effective endpoint"),
                             acknowledge=preview["acknowledgeable_gaps"])
                incomplete = dict(owner, acknowledge=[item for item in owner["acknowledge"] if item != gap])
                rejected = self.retrospective(evidence, incomplete, expected=2)
                self.assertIn("exact acknowledgeable gaps", " ".join(rejected["blockers"]))
                self.assertEqual(self.registry.get("fixture"), original)
            bad_binding = self.evidence("other-landing-preparation.json", {"repository": original["repository"]})
            supply(direct, origin_binding=bad_binding)
            rejected = self.retrospective(evidence, expected=2)
            self.assertIn("original same-clone endpoint binding", " ".join(rejected["blockers"]))
            supply(dict(direct, cwd=str(self.area)))
            rejected = self.retrospective(evidence, expected=2)
            self.assertIn("original same-clone endpoint binding", " ".join(rejected["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
            supply(redirected)
            preview = self.retrospective(evidence)
            owner = dict(owner, scope=preview["decision_scope"], acknowledge=preview["acknowledgeable_gaps"])
            accepted = self.retrospective(evidence, owner)
            self.assertTrue(accepted["disposition_complete"])
            final = self.registry.get("fixture")
            self.assertIn(gap, final["cleanup"]["owner_amendments"][-1]["decision"]["input"]["acknowledge"])
            self.assertEqual(final["cleanup"]["operations"], [])
            self.assert_worker_absent()
            self.assert_no_disposition_commands(start)

    def test_recreated_artifacts_block_reconciliation(self):
        with self.landing_world():
            self.merged_for_retention()
            evidence = self.absent_evidence()
            self.remove_outside_lifecycle()
            original = self.registry.get("fixture")
            preview = self.retrospective(evidence)
            owner = dict(self.owner(preview["decision_scope"], "Owner accepts the original observations"),
                         acknowledge=preview["acknowledgeable_gaps"])

            pointer = evidence["pre_removal"]
            evidence["pre_removal"] = dict(pointer, sha256="0" * 64)
            blocked = self.retrospective(evidence, owner, expected=2)
            self.assertIn("digest differs", " ".join(blocked["blockers"]))
            evidence["pre_removal"] = pointer

            self.git(self.root, "update-ref", self.ref, self.head)
            self.assert_recreated_scope_blocks(evidence, owner)
            self.assertEqual(self.local_tip(), self.head)
            self.git(self.root, "update-ref", "-d", self.ref, self.head)

            self.git(self.root, "push", "--quiet", "origin", self.head + ":" + self.ref)
            self.assert_recreated_scope_blocks(evidence, owner)
            self.assertEqual(self.remote_tip(), self.head)
            self.git(self.root, "push", "--quiet", "origin", ":" + self.ref)

            other = self.area / "elsewhere" / self.source.name
            other.parent.mkdir()
            self.git(self.root, "worktree", "add", "--detach", str(other), self.base)
            self.assertEqual(Path(self.git(other, "rev-parse", "--absolute-git-dir")), self.admin)
            self.assert_recreated_scope_blocks(evidence, owner)
            self.assertTrue(other.is_dir())
            self.assertEqual(self.registry.get("fixture"), original)

    def assert_recreated_scope_blocks(self, evidence, owner):
        start = len(self.git_calls.read_text().splitlines())
        blocked = self.retrospective(evidence, owner, expected=2)
        self.assertIn("requires fresh absence", " ".join(blocked["blockers"]))
        self.assert_no_disposition_commands(start)

    def test_absence_only_has_no_new_removal_route(self):
        with self.landing_world():
            self.merged_for_retention()
            original = self.registry.get("fixture")
            start = len(self.git_calls.read_text().splitlines())
            result = subprocess.run([sys.executable, "-B", str(PRODUCT / "setup/install.py"),
                                     "lifecycle", "post-merge-cleanup", "--checkout", str(self.root),
                                     "--registry", str(self.registry.directory), "--flight", "fixture"],
                                    cwd=self.root, env=self.env, capture_output=True, text=True, timeout=50)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("invalid choice: 'post-merge-cleanup'", result.stderr)
            self.provider_remote_deletion()
            timeline = json.loads(self.deletion_timeline.read_text())
            timeline["data"]["repository"]["pullRequest"]["timelineItems"]["nodes"].clear()
            self.deletion_timeline.write_text(json.dumps(timeline))
            blocked = self.retrospective(self.absent_evidence(), expected=2)
            self.assertIn("requires fresh absence", " ".join(blocked["blockers"]))
            self.assertEqual(self.registry.get("fixture"), original)
            self.assert_worker_present()
            self.assertEqual(self.remote_tip(), self.head)
            self.assert_no_disposition_commands(start)
