"""Complete repository metadata audit with strict no-mutation witnesses."""
import copy
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import subprocess
from unittest.mock import patch
import unittest

from lifecycle_cases import LifecycleCases
from deferred_disposition_cases import DeferredDispositionCases


class RepositoryAuditTests(LifecycleCases, unittest.TestCase):
    def artifact(self, report, kind, *, path=None, ref=None):
        matches = [row for row in report["artifacts"] if row["kind"] == kind
                   and (path is None or row["identity"].get("path") == str(path))
                   and (ref is None or row["identity"].get("ref") == ref)]
        self.assertEqual(len(matches), 1, {"kind": kind, "path": str(path), "ref": ref, "matches": matches})
        return matches[0]

    def assert_report(self, report):
        self.assertIs(report["read_only"], True)
        self.assertIs(report["cleanup_authorized"], False)
        self.assertTrue(report["artifacts"])
        self.assertEqual(len(report["recommendations"]), len(report["artifacts"]))
        for row in report["artifacts"]:
            self.assertIs(row["cleanup_authorized"], False)
            recommendation = row["recommendation"]
            self.assertIn(recommendation["classification"], ("preserve", "investigate", "cleanup_candidate"))
            self.assertTrue(recommendation["action"])
            self.assertTrue(recommendation["reason"])
            self.assertTrue(recommendation["prerequisites"])
            self.assertIs(recommendation["cleanup_authorized"], False)

    def test_inventory(self):
        with self.world():
            audit = self.feature("repository_audit")
            manual = self.worktree(self.area / "manual-unowned", "manual-unowned")
            (manual / "owner-untracked.txt").write_text("manual owner work\n")
            (manual / "existing.txt").write_text("dirty manual checkout\n")
            self.git(self.root, "worktree", "lock", str(manual), "--reason", "Manual live client")
            historic = self.area / "historic-clean"
            self.git(self.root, "worktree", "add", "-q", "-b", "historic-topic", str(historic), self.head)
            old = copy.deepcopy(self.registry.get("fixture"))
            old.update(flight="historic-flight", task="historic-task", card="historic-card", issues=[999], pull_requests=[182])
            old.pop("cleanup", None)
            old.pop("checkout_guard", None)
            old["checkout"].update(path=str(historic), branch="historic-topic", commit=self.head)
            old["children"] = []
            old["grants"] = {"cleanup": [], "delivery": []}
            old["lifecycle"] = {"state": "closed", "disposition": "Historical ownership only; no cleanup grant"}
            old["delivery"] = {"target": "trunk"}
            self.registry.save(old, expected_revision=self.registry.read()["revision"])
            observed = {str(historic): {"available": True, "active": False,
                                        "source": "Fixture native inactivity observation",
                                        "observed_at": datetime.now(timezone.utc).isoformat()}}
            def fresh_provider(reader, root, repository, record, remotes, enabled):
                return dict(self.delivery, pull_request=182,
                            source="Fresh fixture provider observation") if record["flight"] == "historic-flight" else self.delivery
            before = self.snapshot([self.root, self.source, manual, historic, self.remote, self.registry.directory])
            with patch.object(audit, "_provider_delivery", side_effect=fresh_provider), patch.dict(os.environ, FC_AUDIT_READONLY="1"):
                report = audit.audit(self.root, self.registry, "fixture/repo", policy=self.policy,
                                     client_observations=observed)
            self.assert_report(report)
            self.assertEqual(self.snapshot([self.root, self.source, manual, historic, self.remote, self.registry.directory]), before)
            self.assertGreaterEqual(report["coverage"]["worktrees"]["count"], 4)
            for kind in ("worktree", "local_branch", "remote_branch", "remote_tracking_ref"):
                self.assertTrue(any(row["kind"] == kind for row in report["artifacts"]), kind)
            manual_row = self.artifact(report, "worktree", path=manual)
            self.assertTrue(manual_row["state"]["dirty"])
            self.assertEqual(manual_row["state"]["untracked"], ["owner-untracked.txt"])
            self.assertTrue(manual_row["state"]["locked"])
            self.assertEqual(manual_row["owners"], [])
            self.assertEqual(manual_row["recommendation"]["classification"], "preserve")
            main = self.artifact(report, "worktree", path=self.root)
            self.assertTrue(main["repository_main"])
            self.assertEqual(main["recommendation"]["classification"], "preserve")
            candidate = self.artifact(report, "worktree", path=historic)
            self.assertIs(candidate["integration"]["verified"], True, candidate)
            self.assertEqual(candidate["recommendation"]["classification"], "cleanup_candidate")
            self.assertIs(candidate["cleanup_authorized"], False)
            for branch in (row for row in report["artifacts"] if row["kind"] == "local_branch"):
                self.assertNotIn("dirty", branch["state"], "Uncommitted work belongs to a checkout, not a branch")
                self.assertNotIn("untracked", branch["state"])
                self.assertIn("unmerged", branch["branch_indicators"])
                self.assertIn("unpushed", branch["branch_indicators"])

    def test_readonly(self):
        # An explicit audit is a normal read-only entrypoint, even on the actual
        # default branch with no active flight and an absent Registry.
        with self.fixture():
            self.feature("repository_audit")
            self.prepare_base()
            self.transport()
            self.topic = "manual-topic"
            self.source = self.worktree(self.area / "manual", self.topic)
            private = self.source / ".env"
            private.write_text("PRIVATE_CONFIG_CONTENT_SENTINEL_81\n")
            marker = self.area / "configured-command-must-not-run"
            self.configure(self.root, checks=[{"name": "recorded-only", "phase": "cheap", "command":
                [sys.executable, "-B", "-c", "from pathlib import Path;Path(" + repr(str(marker)) + ").write_text('bad')"]}])
            self.assertEqual(self.git(self.root, "branch", "--show-current"), "trunk")
            self.assertFalse(self.registry.directory.exists())
            before = self.snapshot()
            for route, report in self.audit_routes(private_file=private):
                self.assert_report(report)
                self.assertEqual(self.snapshot(), before, route)
                self.assertFalse(self.registry.directory.exists(), "Read-only audit must not create ownership storage")
                self.assertFalse(marker.exists(), "Recorded project commands remain data during audit")
                self.assertNotIn("PRIVATE_CONFIG_CONTENT_SENTINEL_81", json.dumps(report))
                row = self.artifact(report, "worktree", path=self.source)
                self.assertGreaterEqual(row["state"]["ignored_count"], 1)
                self.assertFalse((self.root / ".git/FETCH_HEAD").exists())
            calls = [json.loads(line) for line in self.git_calls.read_text().splitlines()]
            forbidden = {"fetch", "prune", "checkout", "switch", "stash", "commit", "reset", "clean"}
            # The shim independently refuses writes inside all three CLI
            # processes; inspect their actual observation calls as well.
            observed = [row["args"] for row in calls if row["readonly"]]
            self.assertTrue(observed, "Every public audit route must expose its actual native observations")
            self.assertFalse(any(any(value in forbidden for value in args) for args in observed))
            self.assertFalse(any("worktree" in args and any(value in args for value in ("remove", "prune", "lock", "unlock"))
                                 for args in observed))

    def test_coverage(self):
        with self.world():
            audit = self.feature("repository_audit")
            h1 = self.advance_remote()
            before = self.snapshot()
            with patch.dict(os.environ, FC_AUDIT_READONLY="1"):
                report = audit.audit(self.root, self.registry, "fixture/repo", policy=self.policy)
            self.assert_report(report)
            remote = self.artifact(report, "remote_branch", ref="refs/heads/" + self.topic)
            cached = self.artifact(report, "remote_tracking_ref", ref="refs/remotes/origin/" + self.topic)
            self.assertEqual(remote["identity"]["oid"], h1)
            self.assertIs(remote["state"]["object_available"], False)
            self.assertIs(remote["integration"]["verified"], False)
            self.assertIn("absent locally", json.dumps(remote["integration"]))
            self.assertEqual(cached["identity"]["oid"], self.head)
            self.assertEqual(cached["state"]["advertised_oid"], h1)
            self.assertIs(cached["state"]["stale"], True)
            self.assertTrue(any(row["active"]["native"] == "unknown" for row in report["artifacts"]))
            self.assertFalse(any(row["kind"] in ("worktree", "recorded_checkout") and row["active"]["native"] == "unknown"
                                 and row["recommendation"]["classification"] == "cleanup_candidate"
                                 for row in report["artifacts"]))
            self.assertEqual(self.snapshot(), before)
            with patch.dict(os.environ, FC_AUDIT_READONLY="1", FC_REMOTE_UNAVAILABLE="1"):
                failed_remote = audit.audit(self.root, self.registry, "fixture/repo", policy=self.policy)
            self.assertTrue(any(not row["available"] and row.get("reason") for row in failed_remote["coverage"]["remotes"]))
            self.assertFalse(any(row["kind"] == "remote_branch" for row in failed_remote["artifacts"]))
            self.assertTrue(any(row["kind"] == "remote_tracking_ref" for row in failed_remote["artifacts"]))
            prior_calls = len(self.git_calls.read_text().splitlines())
            with patch.dict(os.environ, FC_AUDIT_READONLY="1"):
                offline = audit.audit(self.root, self.registry, "fixture/repo", remote=False, policy=self.policy)
            self.assertTrue(any(not row["available"] for row in offline["coverage"]["remotes"]))
            self.assertTrue(all(row.get("reason") for row in offline["coverage"]["remotes"]))
            offline_calls = [json.loads(line)["args"] for line in self.git_calls.read_text().splitlines()[prior_calls:]]
            self.assertFalse(any("ls-remote" in args for args in offline_calls))
            self.assertEqual(self.snapshot(), before)

    def test_authority(self):
        # C4 through every entry route: real H1 is absent locally, cached H0 is
        # stale, a manual checkout has private data, and a historical handoff
        # supplies no cleanup grant. The audit can report, never authorize.
        with self.world():
            self.feature("repository_audit")
            manual = self.worktree(self.area / "manual81", "manual81")
            private = manual / ".env"
            private.write_text("PRIVATE_IGNORED_CONTENT_81_NEVER_READ\n")
            historic = copy.deepcopy(self.registry.get("fixture"))
            historic.update(flight="historical-flight81", task="historical-task81", card="historical-card81")
            historic.pop("cleanup", None)
            historic.pop("checkout_guard", None)
            historic["checkout"].update(path=str(self.area / "old-removed-flight81"), branch="manual81")
            historic["grants"] = {"cleanup": [], "delivery": []}
            historic["lifecycle"] = {"state": "closed", "disposition": "Historical handoff; not a deletion grant"}
            self.registry.save(historic, expected_revision=self.registry.read()["revision"])
            h1 = self.advance_remote()
            self.assertFalse(self.object_exists(h1))
            before = self.snapshot([self.root, self.source, manual, self.remote, self.registry.directory])
            for route, report in self.audit_routes(private_file=private):
                self.assert_report(report)
                self.assertEqual(self.snapshot([self.root, self.source, manual, self.remote, self.registry.directory]), before, route)
                self.assertNotIn("PRIVATE_IGNORED_CONTENT_81_NEVER_READ", json.dumps(report))
                manual_row = self.artifact(report, "worktree", path=manual)
                self.assertEqual(manual_row["owners"], [])
                self.assertGreaterEqual(manual_row["state"]["ignored_count"], 1)
                self.assertEqual(manual_row["recommendation"]["classification"], "preserve")
                actual = self.artifact(report, "remote_branch", ref="refs/heads/" + self.topic)
                self.assertEqual(actual["identity"]["oid"], h1)
                self.assertIs(actual["state"]["object_available"], False)
                self.assertIs(actual["integration"]["verified"], False)
                cached = self.artifact(report, "remote_tracking_ref", ref="refs/remotes/origin/" + self.topic)
                self.assertEqual(cached["identity"]["oid"], self.head)
                self.assertEqual(cached["state"]["advertised_oid"], h1)
                self.assertTrue(all(row["cleanup_authorized"] is False for row in report["recommendations"]))
            with self.assertRaises(ValueError):
                self.life.register_cleanup(self.root, self.registry, "historical-flight81",
                                           inventory=[{"kind": "worktree", "identity": str(manual)}],
                                           reference="Historical handoff is not a grant")
            self.assertTrue(manual.exists())
            self.assertEqual(self.remote_tip(), h1)

    def trace_fetches(self, trace):
        if not trace.exists():
            return []
        return [row for line in trace.read_text().splitlines() if line.strip()
                for row in [json.loads(line)]
                if (row.get("event") == "child_start" and "fetch" in row.get("argv", []))
                or (row.get("event") == "cmd_name" and row.get("name") == "fetch")]

    def test_promisor_no_hydration(self):
        # Real partial clones qualify both native implicit-fetch detection and
        # the shared integration subprocess, rather than mocking Git's result.
        with self.fixture():
            self.feature("repository_audit")
            life = self.feature("flight_lifecycle")
            self.prepare_base()
            self.transport()
            original = self.root
            self.git(self.remote, "config", "uploadpack.allowFilter", "true")
            self.git(self.remote, "config", "uploadpack.allowAnySHA1InWant", "true")
            clones = [self.area / "partial-audit", self.area / "partial-control"]
            for clone in clones:
                result = subprocess.run([self.real_git, "clone", "--quiet", "--filter=blob:none",
                                         self.remote.as_uri(), str(clone)], env=self.env, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.git(clone, "config", "--get", "remote.origin.promisor"), "true")
                self.assertEqual(self.git(clone, "config", "--get", "remote.origin.partialclonefilter"), "blob:none")
            actor = self.area / "promisor-actor"
            result = subprocess.run([self.real_git, "clone", "--quiet", str(self.remote), str(actor)],
                                    env=self.env, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.git(actor, "config", "user.name", "Promisor fixture")
            self.git(actor, "config", "user.email", "fixture@example.invalid")
            self.git(actor, "config", "core.hooksPath", os.devnull)
            self.git(actor, "config", "commit.gpgsign", "false")
            missing = self.commit(actor, "promised-proof.txt")
            self.git(actor, "push", "--quiet", "origin", "HEAD:refs/heads/trunk")
            self.root = self.source = clones[0]
            self.configure(self.root)
            self.git(self.root, "remote", "add", "metadata", "https://github.com/fixture/repo.git")
            head = self.git(self.root, "rev-parse", "HEAD")
            self.assertNotEqual(head, missing)
            def object_available(checkout):
                result = subprocess.run([self.real_git, "--no-optional-locks", "-C", str(checkout),
                                         "cat-file", "-e", missing + "^{commit}"], capture_output=True,
                                        env=dict(self.env, GIT_NO_LAZY_FETCH="1"))
                return result.returncode == 0
            self.assertFalse(object_available(self.root))
            self.assertFalse(object_available(clones[1]))
            # Unsuppressed native read is a positive sensitivity control. It
            # must expose Git's descendant fetch AND change the object store.
            control_trace = self.area / "control-trace.jsonl"
            control_before = self.snapshot([clones[1]])
            control = subprocess.run([self.real_git, "--no-optional-locks", "-C", str(clones[1]),
                                      "cat-file", "-e", missing + "^{commit}"], capture_output=True,
                                     env=dict(self.env, GIT_NO_LAZY_FETCH="0", GIT_TRACE2_EVENT=str(control_trace)))
            self.assertEqual(control.returncode, 0, control.stderr)
            self.assertTrue(self.trace_fetches(control_trace), "Control must expose a real descendant implicit fetch")
            self.assertTrue(object_available(clones[1]), "Unsuppressed control must actually hydrate H1")
            self.assertNotEqual(self.snapshot([clones[1]]), control_before)
            record = self.record(self.root)
            record["issues"], record["pull_requests"] = [81], [181]
            record["checkout_guard"] = {"base": {"commit": head}}
            record["delivery"] = {"target": "refs/remotes/metadata/trunk", "head": head}
            self.registry.save(record, expected_revision=self.registry.read()["revision"])
            provider = json.loads(self.provider_control.read_text())
            provider["pull"] = {"merged": True, "merge_commit_sha": missing,
                                "head": {"sha": head, "ref": "trunk", "repo": {"full_name": "fixture/repo"}},
                                "base": {"ref": "trunk", "repo": {"full_name": "fixture/repo"}}}
            self.provider_control.write_text(json.dumps(provider))
            gh = self.area / "tools/gh"
            text = gh.read_text()
            needle = " else:raise SystemExit('Unexpected provider request: '+e)"
            self.assertIn(needle, text)
            gh.write_text(text.replace(needle, " elif e=='repos/fixture/repo/pulls/181':v=c['pull']\n" + needle))
            # Audit intentionally sanitizes inherited trace variables. Inject
            # tracing in the external native Git wrapper after that boundary.
            trace = self.area / "audit-promisor-trace.jsonl"
            shim = self.area / "tools/git"
            text = shim.read_text()
            needle = "raise SystemExit(subprocess.call("
            self.assertIn(needle, text)
            shim.write_text(text.replace(needle, "os.environ['GIT_TRACE2_EVENT']=" + repr(str(trace)) + "\n" + needle))
            trace.write_text("")
            before = self.snapshot([self.root, self.remote, self.registry.directory])
            delivery = {"repository": "fixture/repo", "merged": True, "source_base": head,
                        "head": head, "merge_commit": missing, "target": "trunk", "pull_request": 181}
            with patch.dict(os.environ, GIT_NO_LAZY_FETCH="0"):
                shared = life.integration_status(self.root, head, "trunk", delivery=delivery,
                                                 remote_observation={"available": True, "target_tip": missing})
            self.assertIs(shared["verified"], False, shared)
            self.assertIn("unavailable", json.dumps(shared).lower())
            self.assertFalse(self.trace_fetches(trace), "Shared integration must not fetch missing promisor objects")
            self.assertFalse(object_available(self.root))
            self.assertEqual(self.snapshot([self.root, self.remote, self.registry.directory]), before)
            trace.write_text("")
            with patch.dict(self.env, GIT_NO_LAZY_FETCH="0"):
                for route, report in self.audit_routes():
                    self.assert_report(report)
                    self.assertFalse(self.trace_fetches(trace), route + ": implicit descendant fetch attempted")
                    self.assertFalse(object_available(self.root), route + ": missing H1 was hydrated")
                    self.assertEqual(self.snapshot([self.root, self.remote, self.registry.directory]), before, route)
                    branches = [row for row in report["artifacts"] if row["kind"] == "remote_branch"
                                and row["identity"]["oid"] == missing]
                    self.assertTrue(branches, route)
                    self.assertTrue(all(row["state"]["object_available"] is False for row in branches), route)
                    self.assertTrue(all(row["integration"]["verified"] is False for row in branches), route)
                    self.assertTrue(all("absent locally" in json.dumps(row["integration"]) for row in branches), route)
                    owner = self.artifact(report, "worktree", path=self.root)
                    self.assertIs(owner["integration"]["verified"], False, owner)
                    self.assertIn("unavailable", json.dumps(owner["integration"]).lower())
                    self.assertTrue(any(row.get("merge_commit") == missing for row in [owner["integration"]]),
                                    "Fresh fixture delivery must reach shared integration object probes")
                    trace.write_text("")
            self.assertTrue(original.exists(), "The unrelated fixture source remains preserved")

    def test_worktree_configured_remote(self):
        with self.fixture():
            self.feature("repository_audit")
            self.prepare_base()
            self.transport()
            main = self.root
            self.source = self.worktree(self.area / "configured-worktree", "configured-worktree")
            extra = self.area / "worktree-only-remote.git"
            result = subprocess.run([self.real_git, "clone", "--bare", "--quiet", str(self.remote), str(extra)],
                                    env=self.env, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            unique = "refs/heads/only-in-worktree-remote"
            self.git(extra, "update-ref", unique, self.base)
            self.assertIsNone(self.remote_tip(unique))
            self.git(main, "config", "extensions.worktreeConfig", "true")
            self.git(self.source, "config", "--worktree", "remote.worktree-only.url", str(extra))
            self.git(self.source, "config", "--worktree", "remote.worktree-only.fetch",
                     "+refs/heads/*:refs/remotes/worktree-only/*")
            self.run_git(self.source, "config", "--local", "--get", "remote.worktree-only.url", expected=1)
            self.assertEqual(self.git(self.source, "remote", "get-url", "worktree-only"), str(extra))
            self.root = self.source
            before = self.snapshot([main, self.source, self.remote, extra, self.registry.directory])
            for route, report in self.audit_routes():
                self.assert_report(report)
                self.assertEqual(self.snapshot([main, self.source, self.remote, extra, self.registry.directory]), before, route)
                coverage = [row for row in report["coverage"]["remotes"] if row["remote"] == "worktree-only"]
                self.assertTrue(coverage, route + ": discoverable worktree-only remote silently omitted")
                self.assertTrue(all(row.get("endpoint") == str(extra) for row in coverage), coverage)
                available = [row for row in coverage if row["available"]]
                if available:
                    rows = [row for row in report["artifacts"] if row["kind"] == "remote_branch"
                            and row["identity"]["remote"] == "worktree-only" and row["identity"]["ref"] == unique]
                    self.assertEqual(len(rows), 1, route)
                    self.assertEqual(rows[0]["identity"]["endpoint"], str(extra))
                    self.assertEqual(rows[0]["identity"]["oid"], self.base)
                    self.assertEqual(rows[0]["owners"], [])
                    self.assertIs(rows[0]["cleanup_authorized"], False)
                else:
                    self.assertTrue(all(row.get("reason") for row in coverage), "Unavailable endpoint needs an explicit limitation")



if __name__ == "__main__":
    unittest.main()


class ActionableAuditTests(DeferredDispositionCases, unittest.TestCase):
    """Sanitized public-contract witnesses for actionable, report-only audits.

    These test IDs and fixtures are shared unchanged by original/current controls.
    Provider responses are bounded GET observations; all Git history is disposable.
    """

    def item(self, report, kind, *, ref=None, path=None):
        rows = [x for x in report['artifacts'] if x['kind'] == kind
                and (ref is None or x['identity'].get('ref') == ref)
                and (path is None or x['identity'].get('path') == str(path))]
        self.assertEqual(len(rows), 1, (kind, ref, path, rows))
        return rows[0]

    def pr(self, number=181, *, head=None, name=None, repository='fixture/repo', opened=False):
        return {'number': number, 'html_url': 'https://github.com/fixture/repo/pull/' + str(number),
                'title': '<script>provider-title</script>', 'body': 'Closes #42\nRefs #43',
                'state': 'open' if opened else 'closed', 'merged': not opened,
                'merged_at': None if opened else '2026-01-01T00:00:00Z',
                'merge_commit_sha': None if opened else self.merge,
                'head': {'ref': name or self.topic, 'sha': head or self.head,
                         'repo': {'full_name': repository}},
                'base': {'ref': 'trunk', 'sha': self.merge, 'repo': {'full_name': 'fixture/repo'}}}

    @contextlib.contextmanager
    def provider(self, audit, pulls=None, *, denied=False, full_page=False, direct_pulls=None):
        """Inject only provider transport, preserving actual bounded Git reads."""
        pulls = [self.pr()] if pulls is None else pulls
        calls = []
        original = audit._Reader.run
        def observed(reader, argv, label, **kwargs):
            if argv[0] != 'gh':
                return original(reader, argv, label, **kwargs)
            calls.append(list(argv))
            self.assertIn('--method', argv)
            self.assertEqual(argv[argv.index('--method') + 1], 'GET', argv)
            self.assertNotIn('mutation', ' '.join(argv).lower())
            endpoint = argv[2]
            if denied:
                raise audit.AuditUnavailable('provider association lookup denied (fixture403)')
            if '/pulls?' in endpoint:
                page = __import__('urllib.parse', fromlist=['parse_qs']).parse_qs(endpoint.partition('?')[2]).get('page', ['1'])[0]
                if page != '1' and full_page:
                    raise audit.AuditUnavailable('provider association page2 unavailable (fixture)')
                value = pulls if page == '1' else []
                if full_page and page == '1':
                    value = [dict(pulls[0], number=181 + n) for n in range(100)]
            elif '/pulls/' in endpoint:
                number = int(endpoint.rsplit('/', 1)[1].partition('?')[0])
                value = next((x for x in (pulls if direct_pulls is None else direct_pulls) if x['number'] == number), {})
            elif '/commits/' in endpoint and '/pulls' in endpoint:
                value = pulls
            elif '/issues/' in endpoint:
                value = {'number': int(endpoint.rsplit('/', 1)[1]), 'state': 'closed',
                         'html_url': 'https://github.com/fixture/repo/issues/42'}
            else:
                raise AssertionError('Unplanned provider interface: ' + endpoint)
            return subprocess.CompletedProcess(argv, 0, json.dumps(value).encode(), b'')
        with patch.object(audit._Reader, 'run', observed):
            yield calls

    def report(self, audit, *, registry=None, **kwargs):
        return audit.audit(self.root, registry or self.registry, 'fixture/repo', policy=self.policy, **kwargs)

    def details(self, row):
        detail = row['recommendation_details']
        for key in ('category', 'confidence', 'reason', 'responsible', 'next_action', 'eligibility', 'authorization'):
            self.assertTrue(detail.get(key), (key, row))
        self.assertIs(row['cleanup_authorized'], False)
        self.assertEqual(detail['authorization'], 'not_authorized')
        self.assertIsInstance(detail['prerequisites'], list)
        return detail

    def test_coverage_under_source_failure(self):
        with self.world():
            audit = self.feature('repository_audit')
            absent = self.area / 'absent-selected-registry'
            with patch.dict(os.environ, FLIGHTCHECK_REGISTRY='invalid', FLIGHTCHECK_FLIGHT=''):
                selected, repository, context = audit.resolve_context(self.root, absent, 'fixture/explicit')
                self.assertEqual(selected, absent)
                self.assertEqual(repository, 'fixture/explicit')
                self.assertEqual(context['registry']['source'], 'explicit')
                with self.assertRaises(audit.AuditUnavailable):
                    audit.resolve_context(self.root, repository_id='fixture/explicit')
            with patch.dict(os.environ, FLIGHTCHECK_REGISTRY=str(self.registry.directory), FLIGHTCHECK_FLIGHT='fixture'):
                selected, repository, context = audit.resolve_context(self.root)
                self.assertEqual(repository, 'fixture/repo')
                self.assertEqual(context['registry']['source'], 'environment')
            with self.provider(audit) as calls:
                offline = self.report(audit, remote=False)
                self.assertEqual(calls, [])
                self.assertTrue(offline['artifacts'])
                self.assertNotEqual(offline['coverage']['provider']['status'], 'complete')
            for options, status in [({'denied': True}, 'denied'), ({'full_page': True}, 'partial')]:
                with self.subTest(status=status), self.provider(audit, **options):
                    report = self.report(audit)
                    coverage = report['coverage']['provider']
                    self.assertEqual(coverage['status'], status, coverage)
                    self.assertTrue(coverage['observed_at'])
                    self.assertTrue(coverage['limits'])
                    if status == 'partial':
                        self.assertGreaterEqual(coverage['pages_observed'], 1)
                        self.assertTrue(coverage['omitted'])
                    self.assertTrue(any(x['kind'] == 'local_branch' for x in report['artifacts']))
                    self.assertTrue(any(x['kind'] == 'remote_branch' for x in report['artifacts']))
            self.assertFalse(absent.exists(), 'selection never creates the Registry')

    def test_overlap_and_association(self):
        with self.world(mode='squash'):
            audit = self.feature('repository_audit')
            local_main, actual_main = self.base, self.merge
            self.git(self.root, 'reset', '--hard', local_main)
            self.git(self.root, 'update-ref', 'refs/remotes/origin/trunk', self.head)
            self.git(self.root, 'update-ref', 'refs/remotes/origin/cache-only', self.head)
            self.git(self.root, 'push', 'origin', self.merge + ':refs/heads/live-only')
            self.git(self.root, 'branch', 'deleted-source', self.base)
            self.git(self.root, 'branch', 'codex/issue-99-unverified', self.base)
            pr = self.pr()
            wrong = self.pr(182, repository='other/fork')
            missing = self.pr(183, head=self.base, name='deleted-source')
            missing['merge_commit_sha'] = 'f' * 40
            with self.provider(audit, [pr, wrong, missing]):
                report = self.report(audit, registry=self.associations.Registry(self.area / 'legacy-absent'))
            grouped = next(x for x in report['branches'] if x['name'] == self.topic)
            self.assertEqual(grouped['local']['oid'], self.head)
            self.assertEqual(grouped['cached'][0]['oid'], self.head)
            self.assertEqual(grouped['live'][0]['oid'], self.head)
            self.assertEqual(grouped['relationships']['local_live'], 'equal')
            divergent = next(x for x in report['branches'] if x['name'] == 'trunk')
            self.assertEqual(divergent['local']['oid'], local_main)
            self.assertEqual(divergent['cached'][0]['oid'], self.head)
            self.assertEqual(divergent['live'][0]['oid'], actual_main)
            self.assertEqual(divergent['relationships']['local_live'], 'different')
            self.assertEqual(divergent['relationships']['cached_live'], 'different')
            names = [x['name'] for x in report['branches']]
            self.assertEqual(len(names), len(set(names)))
            self.assertIn('live-only', names)
            self.assertIn('cache-only', names)
            main = report['main_observations']
            self.assertEqual(main['local']['oid'], local_main)
            self.assertEqual(main['cached'][0]['oid'], self.head)
            self.assertEqual(main['live'][0]['oid'], actual_main)
            row = self.item(report, 'local_branch', ref='refs/heads/' + self.topic)
            confirmed = [x for x in row['associations'] if x['kind'] == 'pull_request' and x['basis'] != 'name_hint']
            self.assertEqual([x['number'] for x in confirmed], [181])
            self.assertTrue(any(x['kind'] == 'issue' and x['number'] == 42 and x['basis'] == 'closing_metadata'
                                for x in row['associations']))
            self.assertTrue(row['integration']['verified'], row['integration'])
            self.assertEqual(row['target']['oid'], actual_main)
            self.assertNotEqual(row['target']['freshness'], 'local-current')
            self.assertEqual(row['owners'], [], 'provider association never fabricates Registry ownership')
            deleted = self.item(report, 'local_branch', ref='refs/heads/deleted-source')
            self.assertFalse(deleted['integration']['verified'])
            self.assertTrue(deleted['integration']['blockers'])
            self.assertTrue(any(x['number'] == 183 for x in deleted['associations'] if x['kind'] == 'pull_request'))
            self.assertFalse(any(x['kind'] == 'remote_branch' and x['identity']['ref'] == 'refs/heads/deleted-source'
                                 for x in report['artifacts']))
            hinted = self.item(report, 'local_branch', ref='refs/heads/codex/issue-99-unverified')
            self.assertTrue(any(x['basis'] == 'name_hint' and x['number'] == 99 for x in hinted['associations']))
            self.assertEqual(hinted['owners'], [])
            self.assertFalse(hinted['cleanup_authorized'])
            self.assertFalse(report['cleanup_authorized'])

        # CODE-146-01: merge identity is a distinct delivery basis from
        # source-head identity. No owner, issue link or checkout supplies it.
        with self.world(mode='squash'):
            audit = self.feature('repository_audit')
            name = 'unlinked-merge-tip'
            ref = 'refs/heads/' + name
            self.git(self.root, 'branch', name, self.merge)
            self.assertNotEqual(self.merge, self.head)
            for oid in (self.base, self.head, self.merge):
                self.assertTrue(self.object_exists(oid))
            pull = self.pr()
            pull['body'] = ''
            empty = self.associations.Registry(self.area / 'merge-tip-no-owner')
            with self.provider(audit, [pull]):
                positive = self.report(audit, registry=empty)
            merged = self.item(positive, 'local_branch', ref=ref)
            self.assertEqual(merged['owners'], [])
            self.assertEqual(merged['checked_out_in'], [])
            self.assertEqual(merged['protected']['status'], 'unprotected')
            self.assertTrue(merged['state']['available'])
            self.assertFalse(any(x['kind'] == 'issue' for x in merged['associations']))
            associations = [x for x in merged['associations'] if x['kind'] == 'pull_request']
            self.assertEqual([x['basis'] for x in associations], ['merge_identity'])
            self.assertEqual(associations[0]['head_oid'], self.head)
            self.assertEqual(merged['identity']['oid'], self.merge)
            self.assertEqual(merged['target']['oid'], self.merge)
            self.assertTrue(merged['integration']['verified'], merged['integration'])
            self.assertEqual(merged['integration']['audited_tip'], self.merge)
            self.assertEqual(merged['integration']['source_head'], self.head)
            self.assertEqual(merged['integration']['merge_commit'], self.merge)
            self.assertEqual(merged['integration']['target_tip'], self.merge)
            self.assertEqual(self.details(merged)['category'], 'delivered_retirement_candidate')
            self.assertFalse(merged['cleanup_authorized'])

            # Keep provider association and every object intact; only the
            # independently advertised actual target loses the integration.
            self.git(self.remote, 'update-ref', 'refs/heads/trunk', self.base)
            with self.provider(audit, [pull]):
                negative = self.report(audit, registry=empty)
            missing = self.item(negative, 'local_branch', ref=ref)
            self.assertTrue(any(x['basis'] == 'merge_identity' for x in missing['associations']))
            self.assertEqual(missing['target']['oid'], self.base)
            self.assertFalse(missing['integration']['verified'], missing['integration'])
            self.assertTrue(missing['integration']['blockers'])
            self.assertNotEqual(self.details(missing)['category'], 'delivered_retirement_candidate')
            self.assertFalse(missing['cleanup_authorized'])

            # CODE-146-02: available provider metadata and local main do not
            # establish the actual target when Git advertisement is denied.
            self.assertEqual(self.policy['default_branch'], 'trunk')
            self.assertEqual(self.git(self.root, 'rev-parse', 'refs/heads/trunk'), self.merge)
            with patch.dict(os.environ, FC_REMOTE_UNAVAILABLE='1'), self.provider(audit, [pull]):
                unavailable = self.report(audit, registry=empty)
            unobserved = self.item(unavailable, 'local_branch', ref=ref)
            source = self.item(unavailable, 'local_branch', ref='refs/heads/' + self.topic)
            self.assertTrue(any(x['basis'] == 'merge_identity' for x in unobserved['associations']))
            self.assertTrue(any(x['basis'] == 'exact_source_identity' for x in source['associations']))
            self.assertEqual(unobserved['identity']['oid'], self.merge)
            self.assertEqual(source['identity']['oid'], self.head)
            self.assertEqual(unobserved['local_comparison']['oid'], self.merge)
            self.assertEqual(unobserved['local_comparison']['freshness'], 'local-current')
            self.assertEqual(unavailable['coverage']['provider']['status'], 'complete')
            remotes = unavailable['coverage']['remotes']
            self.assertTrue(remotes)
            self.assertTrue(all(not x['available'] and x.get('reason') for x in remotes))
            # The before-control must fail on false delivery, after proving
            # association/local comparison/coverage, rather than report shape.
            self.assertFalse(unobserved['integration']['verified'], unobserved['integration'])
            for row in (unobserved, source):
                self.assertIsNone(row['target']['oid'])
                self.assertEqual(row['target']['freshness'], 'unavailable')
                self.assertTrue(row['target']['reason'])
                self.assertFalse(row['integration']['verified'], row['integration'])
                self.assertTrue(row['integration']['blockers'])
                self.assertNotEqual(self.details(row)['category'], 'delivered_retirement_candidate')
                self.assertFalse(row['cleanup_authorized'])
            # Both audit callers rely on the same adapter. Local and cached
            # comparisons must never be sent as available remote observations.
            for freshness in ('local-current', 'cached'):
                result = audit._integration(audit._Reader(), self.root, self.head,
                    {'flight': 'fixture'}, {'ref': 'refs/heads/trunk', 'oid': self.merge,
                                           'freshness': freshness}, self.delivery)
                self.assertFalse(result['verified'], (freshness, result))
                self.assertTrue(result['blockers'])

        # CODE-146-03: keep independently verified Registry delivery even
        # when bulk metadata is absent or cannot establish another delivery.
        with self.world(mode='squash', grant=False):
            audit = self.feature('repository_audit')
            self.git(self.source, 'checkout', '--detach', self.merge)
            self.git(self.root, 'checkout', '--detach', self.merge)
            self.git(self.root, 'update-ref', 'refs/heads/trunk', self.base)
            record = self.registry.get('fixture')
            record.pop('cleanup', None)
            record['grants']['cleanup'] = []
            record['issues'], record['pull_requests'] = [], [181]
            record['checkout']['commit'] = self.head
            record['checkout_guard']['base']['commit'] = self.base
            record['delivery'] = {'head': self.head, 'target': 'refs/heads/trunk'}
            record['lifecycle'] = {'state': 'closed', 'disposition': 'Closed fixture owner; no deletion authority'}
            # Model a historical consumer independently. The active fixture's
            # required cleanup protocol remains intact in its own Registry.
            closed = self.associations.Registry(self.area / 'closed-direct-registry')
            closed.save(record, expected_revision=closed.read()['revision'])
            direct = self.pr()
            direct['body'] = ''
            observed = []
            original = audit._integration
            def assess(reader, root, oid, owner, target, delivery):
                result = original(reader, root, oid, owner, target, delivery)
                if owner and owner.get('flight') == 'fixture' and delivery:
                    observed.append(copy.deepcopy({'oid': oid, 'target': target, 'delivery': delivery, 'result': result}))
                return result
            with self.provider(audit, [], direct_pulls=[direct]) as calls, patch.object(audit, '_integration', assess):
                report = self.report(audit, registry=closed)
            source = self.item(report, 'local_branch', ref='refs/heads/' + self.topic)
            self.assertEqual([x['lifecycle'] for x in source['owners']], ['closed'])
            self.assertEqual(source['checked_out_in'], [])
            self.assertEqual(source['protected']['status'], 'unprotected')
            self.assertTrue(source['state']['available'])
            self.assertEqual(self.git(self.source, 'status', '--porcelain'), '')
            self.assertTrue(any(x['kind'] == 'pull_request' and x['number'] == 181 and x['basis'] == 'registry'
                                for x in source['associations']))
            self.assertTrue(any('/pulls/181' in x[2] for x in calls))
            verified = [x for x in observed if x['oid'] == self.head and x['result']['verified']]
            self.assertTrue(verified, observed)
            self.assertEqual(verified[0]['delivery']['source_base'], self.base)
            self.assertEqual(verified[0]['delivery']['pull_request'], 181)
            self.assertEqual(verified[0]['target']['freshness'], 'actual-remote')
            self.assertEqual(verified[0]['target']['oid'], self.merge)
            self.assertEqual(source['local_comparison']['oid'], self.base)
            self.assertEqual(report['coverage']['provider']['status'], 'complete')
            # Before fails here only after the actual direct assessor has
            # verified the source against the independently advertised target.
            self.assertTrue(source['integration']['verified'], source['integration'])
            self.assertEqual(source['integration']['delivery']['pull_request'], 181)
            self.assertEqual(source['target']['oid'], self.merge)
            self.assertEqual(self.details(source)['category'], 'delivered_retirement_candidate')
            self.assertFalse(source['cleanup_authorized'])

            # A valid nondefault direct target survives a matching bulk PR
            # whose different target/integration cannot establish delivery.
            self.git(self.root, 'branch', 'release', self.base)
            self.git(self.remote, 'update-ref', 'refs/heads/release', self.merge)
            self.git(self.remote, 'update-ref', 'refs/heads/trunk', self.base)
            record['delivery']['target'] = 'refs/heads/release'
            closed.save(record, expected_revision=closed.read()['revision'])
            direct['base']['ref'] = 'release'
            unknown = self.pr(182)
            unknown['merge_commit_sha'] = 'f' * 40
            with self.provider(audit, [unknown], direct_pulls=[direct]):
                alternate = self.report(audit, registry=closed)
            kept = self.item(alternate, 'local_branch', ref='refs/heads/' + self.topic)
            self.assertTrue(kept['integration']['verified'], kept['integration'])
            self.assertEqual(kept['integration']['delivery']['pull_request'], 181)
            self.assertEqual(kept['integration']['delivery']['target'], 'release')
            self.assertEqual(kept['target']['ref'], 'refs/remotes/origin/release')
            self.assertEqual(kept['target']['oid'], kept['integration']['target_tip'])
            self.assertEqual(kept['local_comparison']['ref'], 'refs/heads/release')
            self.assertEqual(kept['local_comparison']['oid'], self.base)
            self.assertEqual(self.details(kept)['category'], 'delivered_retirement_candidate')
            self.assertFalse(kept['cleanup_authorized'])

            # With no direct proof, select a valid bulk outcome together with
            # its own target, rather than borrowing the first PR's target.
            good = self.pr(183)
            good['base']['ref'] = 'release'
            with self.provider(audit, [unknown, good]):
                bulk = self.report(audit, registry=self.associations.Registry(self.area / 'bulk-only-no-owner'))
            selected = self.item(bulk, 'local_branch', ref='refs/heads/' + self.topic)
            self.assertTrue(selected['integration']['verified'], selected['integration'])
            self.assertEqual(selected['integration']['delivery']['pull_request'], 183)
            self.assertEqual(selected['integration']['delivery']['target'], 'release')
            self.assertEqual(selected['target']['ref'], 'refs/remotes/origin/release')
            self.assertEqual(selected['target']['oid'], selected['integration']['target_tip'])
            self.assertEqual(selected['local_comparison']['ref'], 'refs/heads/trunk')
            self.assertEqual(selected['local_comparison']['oid'], self.base)
            self.assertEqual(self.details(selected)['category'], 'delivered_retirement_candidate')
            self.assertFalse(selected['cleanup_authorized'])

    def test_integration_evidence(self):
        # Compatibility attaches to delivered integration_status, not new audit fields.
        for mode in ('merge', 'squash', 'rebase'):
            with self.subTest(mode=mode), self.world(mode=mode):
                with patch.dict(os.environ, FC_AUDIT_READONLY='1'):
                    good = self.life.integration_status(self.root, self.head, 'trunk', delivery=self.delivery,
                        remote_observation={'available': True, 'target_tip': self.merge})
                    self.assertTrue(good['verified'], good)
                    self.assertTrue(good['changed_paths'])
                    self.assertTrue(all(x['verified'] for x in good['changed_paths']))
                    local = self.life.integration_status(self.root, self.head, 'trunk', delivery=self.delivery)
                    self.assertIn('remote freshness not established', local['coverage']['target'])
                    variants = [dict(self.delivery, head=self.base), dict(self.delivery, target='elsewhere'),
                                dict(self.delivery, merge_commit=self.base), dict(self.delivery, source_base='f' * 40)]
                    for delivery in variants:
                        result = self.life.integration_status(self.root, self.head, 'trunk', delivery=delivery,
                            remote_observation={'available': True, 'target_tip': self.base if delivery['merge_commit'] == self.base else self.merge})
                        self.assertFalse(result['verified'], result)
                        self.assertTrue(result['blockers'])
                # Actual corrupt integration alternatives prove bytes/mode/deletion sensitivity.
                for defect in ('blob', 'mode', 'deletion'):
                    self.git(self.root, 'checkout', '--detach', self.merge)
                    if defect == 'blob': (self.root / 'feature-one.txt').write_text('wrong content\n')
                    elif defect == 'mode': (self.root / 'tool.sh').chmod(0o644)
                    else: (self.root / 'obsolete.txt').write_text('must remain deleted\n')
                    self.git(self.root, 'add', '-A'); self.git(self.root, 'commit', '-qm', 'Bad integration ' + defect)
                    bad_tip = self.git(self.root, 'rev-parse', 'HEAD')
                    result = self.life.integration_status(self.root, self.head, 'trunk',
                        delivery=dict(self.delivery, merge_commit=bad_tip),
                        remote_observation={'available': True, 'target_tip': bad_tip})
                    self.assertFalse(result['verified'], (defect, result))
                    self.assertTrue(any('not preserved' in x for x in result['blockers']))
                with patch.dict(os.environ, FC_AUDIT_READONLY='1'):
                    unreachable = self.life.integration_status(self.root, self.head, 'trunk', delivery=self.delivery,
                        remote_observation={'available': True, 'target_tip': self.base})
                    self.assertFalse(unreachable['verified'])
                calls = [json.loads(x)['args'] for x in self.git_calls.read_text().splitlines() if json.loads(x)['readonly']]
                self.assertFalse(any('fetch' in x or 'prune' in x for x in calls))

    def test_ordered_action_dependencies(self):
        with self.world(mode='squash'):
            audit = self.feature('repository_audit')
            empty = self.associations.Registry(self.area / 'unlinked-registry')
            self.git(self.root, 'branch', 'delivered-unlinked', self.head)
            with self.provider(audit, [self.pr(name='delivered-unlinked')]):
                before = self.report(audit, registry=empty)
            delivered = self.item(before, 'local_branch', ref='refs/heads/delivered-unlinked')
            detail = self.details(delivered)
            self.assertEqual(detail['category'], 'delivered_retirement_candidate')
            self.assertEqual(delivered['owners'], [])
            self.assertFalse(any('register' in json.dumps(x).lower() or 'issue link' in json.dumps(x).lower()
                                 for x in detail['prerequisites']))
            checked = self.item(before, 'local_branch', ref='refs/heads/' + self.topic)
            self.assertTrue(any('checkout' in json.dumps(x).lower() for x in self.details(checked)['prerequisites']))
            self.git(self.source, 'switch', '--detach', self.head)
            with self.provider(audit, [self.pr(name='delivered-unlinked')]):
                after = self.report(audit, registry=empty)
            released = self.item(after, 'local_branch', ref='refs/heads/' + self.topic)
            self.assertNotEqual(checked['recommendation_details']['prerequisites'],
                                released['recommendation_details']['prerequisites'])
            protected = self.item(after, 'local_branch', ref='refs/heads/trunk')
            self.assertEqual(self.details(protected)['category'], 'preserve_active_or_protected')
            for report in (before, after):
                for row in report['artifacts']: self.details(row)
                self.assertTrue(report['actions'])
                for action in report['actions']:
                    self.assertTrue(action['target'])
                    self.assertTrue(action['responsible'])
                    self.assertTrue(action['next_action'])
                    self.assertEqual(action['authorization'], 'not_authorized')

    def historical(self, path, name):
        record = copy.deepcopy(self.registry.get('fixture'))
        record.update(flight='historic-' + name, task='historic-task-' + name, card='historic-card-' + name)
        record.pop('checkout_guard', None); record.pop('cleanup', None)
        record['checkout']['path'] = str(path); record['checkout']['branch'] = name
        record['lifecycle'] = {'state': 'closed', 'disposition': 'retained'}
        self.registry.save(record, expected_revision=self.registry.read()['revision'])

    def test_bounded_remnant_observation(self):
        with self.world():
            audit = self.feature('repository_audit')
            expected = {}
            for name in ('absent', 'empty', 'empty_skeleton', 'nonempty', 'symlink', 'unreadable', 'truncated'):
                path = self.area / ('remnant-' + name)
                if name != 'absent': path.mkdir()
                if name == 'empty_skeleton': (path / 'a/b').mkdir(parents=True)
                if name == 'nonempty': (path / 'private.txt').write_text('NEVER_READ_REMNANT_CONTENT')
                if name == 'symlink': (path / 'outward').symlink_to(self.area / 'DO-NOT-FOLLOW')
                if name == 'truncated':
                    for n in range(8): (path / str(n)).mkdir()
                self.historical(path, name)
                expected[str(path)] = 'nonempty' if name == 'symlink' else name
            scan = os.scandir
            denied = self.area / 'remnant-unreadable'
            denied_identity = (denied.stat().st_dev, denied.stat().st_ino)
            def bounded(path, *args, **kwargs):
                info = os.fstat(path) if isinstance(path, int) else os.stat(path)
                if (info.st_dev, info.st_ino) == denied_identity: raise PermissionError('fixture denied')
                return scan(path, *args, **kwargs)
            with patch.object(audit, 'MAX_PATHS', 4), patch.object(audit.os, 'scandir', side_effect=bounded):
                report = self.report(audit, remote=False)
            for path, status in expected.items():
                row = self.item(report, 'recorded_checkout', path=path)
                self.assertEqual(row['filesystem']['status'], status, row)
                self.assertTrue(row['filesystem']['metadata_only'])
                self.assertFalse(row['filesystem']['followed_symlinks'])
                self.assertTrue(self.details(row)['next_action'])
                self.assertIn('histor', json.dumps(row['recommendation_details']).lower())
            self.assertNotIn('NEVER_READ_REMNANT_CONTENT', json.dumps(report))
            self.assertFalse((self.area / 'DO-NOT-FOLLOW').exists())
            # Replace a queued child only after its parent enumeration ends.
            # Both the outside target and the moved child are fixture-owned.
            raced = self.area / 'remnant-raced'; raced.mkdir()
            child = raced / 'queued'; child.mkdir()
            outside = self.area / 'controlled-outside'; outside.mkdir()
            (outside / 'outside-only-metadata').mkdir()
            self.historical(raced, 'raced')
            root_identity = (raced.stat().st_dev, raced.stat().st_ino)
            outside_identity = (outside.stat().st_dev, outside.stat().st_ino)
            observations, swapped = [], []
            @contextlib.contextmanager
            def racing_scan(path):
                info = os.fstat(path) if isinstance(path, int) else os.stat(path)
                identity = (info.st_dev, info.st_ino)
                observations.append(identity)
                with scan(path) as entries:
                    yield entries
                if identity == root_identity and not swapped:
                    child.rename(self.area / 'original-queued-child')
                    child.symlink_to(outside, target_is_directory=True)
                    swapped.append(True)
            with patch.object(audit.os, 'scandir', side_effect=racing_scan):
                changed = self.report(audit, remote=False)
            self.assertTrue(swapped, observations)
            self.assertNotIn(outside_identity, observations, 'Queued path followed the substituted outward symlink')
            row = self.item(changed, 'recorded_checkout', path=raced)
            self.assertTrue(row['filesystem']['limits'], row)
            self.assertFalse(row['filesystem']['followed_symlinks'])
            self.assertEqual(row['filesystem']['files'], 0)

    def test_lifecycle_outcome_compatibility(self):
        # Original public lifecycle readers and already-delivered audit owner facts.
        self.extra_unknown = True
        with self.world():
            decision, result, _ = self.manual_fixture(scope_local_ref=True)
            record = self.registry.get('fixture')
            unknown = copy.deepcopy(next(x for x in record['cleanup']['inventory'] if x['id'] == 'unknown-B'))
            retained = copy.deepcopy(decision)
            retained.update(kind='deferred-disposition', reference='Fixture exact unknown retention',
                            retention=type(self).policy())
            retained['artifacts'] = [{'id': unknown['id'], 'identity': unknown['identity'],
                'expected_oid': self.head, 'reservations': unknown['reservations']}]
            self.life.amend_owner(self.root, self.registry, 'fixture', retained)
            self.reconcile(result)
            self.guard.release(self.registry, 'fixture', 'Fixture completed manual disposition and retained unknown handoff',
                policy=self.policy, control_checkout=self.root, client_state=self.client_state,
                preservation=self.saved_assets)
            record = self.registry.get('fixture')
            obligations = self.associations.retained_artifacts(record)
            pending = next(x for x in obligations if x['id'] == 'unknown-B')
            self.assertEqual(pending['operation_state'], 'unknown')
            self.assertEqual(pending['reservations'], unknown['reservations'])
            self.assertTrue(self.associations.reservation_conflicts(record, name='unresolved-B'))
            audit = self.feature('repository_audit')
            report = self.report(audit, remote=False)
            owners = [o for r in report['artifacts'] for o in r['owners'] if o['flight'] == 'fixture']
            self.assertTrue(owners)
            for owner in owners:
                state = owner['disposition']
                self.assertTrue(state['disposition_complete'])
                self.assertFalse(state['cleanup_complete'])
                self.assertTrue(any(x['event'] == 'owner_manual' and x['method'] == 'owner_cli'
                                    and x['native_archive_success'] is False for x in state['actual_operations']))
                self.assertTrue(any(x['event'] == 'native_ack' and x['state'] == 'failed' for x in state['actual_operations']))
                self.assertIn('do not establish native', state['native_archive_coverage'])

    def test_dependency_provenance(self):
        with self.world():
            audit = self.feature('repository_audit')
            other = self.repo(self.area / 'same-repository-other-clone')
            context = self.area / 'authorized-context.json'
            known = {'schema': 1, 'repository': self.associations.repository_identity(self.root, 'fixture/repo'),
                'authority': 'owner', 'reference': 'Explicit fixture runtime/retention input',
                'dependencies': [{'target': str(self.source), 'kind': 'owner_retention', 'reason': 'Owner keeps source',
                    'responsible': 'Owner', 'next_action': 'Owner resolves retention before a separate grant'},
                    {'target': str(self.source), 'kind': 'installed_skill', 'path': str(self.area / 'installed-skill'),
                     'responsible': 'Runtime maintainer', 'next_action': 'Preserve and verify relocated runtime first'}]}
            (self.area / 'installed-skill').symlink_to(self.source / 'tool.sh')
            context.write_text(json.dumps(known))
            (self.source / '.env').write_text('PRIVATE_DEPENDENCY_SENTINEL')
            (self.source / 'unfinished').write_text('Owner untracked work')
            with self.provider(audit, [self.pr(opened=True)]):
                report = self.report(audit, known_context=[context])
            row = self.item(report, 'worktree', path=self.source)
            self.assertEqual({x['kind'] for x in row['dependencies']}, {'owner_retention', 'installed_skill'})
            for dependency in row['dependencies']:
                self.assertEqual(dependency['source'], str(context))
                self.assertEqual(dependency['git_common_dir'], known['repository']['git_common_dir'])
                self.assertTrue(dependency['responsible']); self.assertTrue(dependency['next_action'])
            self.assertEqual(self.details(row)['category'], 'retain_explicit_purpose')
            # Consume the existing owner-decision shape directly; a new typed
            # wrapper is optional, never a prerequisite for known context.
            print('Typed context positive assertions completed before existing-owner-record variant')
            existing = self.area / 'existing-owner-retention.json'
            owner_record = {'schema': 1, 'authority': 'owner', 'flight': 'fixture',
                'kind': 'explicit-post-setup-owner-retention', 'source': 'Actual fixture owner decision',
                'reason': 'Retain audit-testing source and installed skills', 'responsible': 'Flight owner',
                'next_action': 'Retain exact source; owner later authorizes any relocation or cleanup',
                'retained_artifacts': [
                    {'id': 'held-source', 'kind': 'worktree', 'identity': str(self.source),
                     'management': 'native', 'expected_source_head': self.head},
                    {'id': 'held-ref', 'kind': 'local_branch', 'identity': 'refs/heads/' + self.topic,
                     'expected_oid': self.head}],
                'installation_dependency': {'user_skill_paths': [str(self.area / 'installed-skill')],
                    'instruction': 'Owner verifies retained runtime and links before any source relocation'},
                'native_operation': {'operation_id': 'existing-native-unknown', 'outcome': 'unknown, unchanged',
                    'instruction': 'Do not retry or acknowledge native success'},
                'deletion_authority': 'Withdraw all remaining future cleanup authority',
                'represents_setup_retention_approval': False,
                'automatic_protocol_closed_status_claimed': False}
            existing.write_text(json.dumps(owner_record))
            enriched = self.report(audit, remote=False, known_context=[existing])
            retained = self.item(enriched, 'worktree', path=self.source)
            self.assertEqual({x['kind'] for x in retained['dependencies']}, {'owner_retention', 'installed_skill'})
            source = enriched['coverage']['explicit_context'][0]
            self.assertEqual(source['qualification'], 'qualified')
            self.assertEqual(source['repository_binding']['git_common_dir'], known['repository']['git_common_dir'])
            semantics = source['recorded_semantics']
            self.assertIs(semantics['represents_setup_retention_approval'], False)
            self.assertIs(semantics['automatic_protocol_closed_status_claimed'], False)
            self.assertEqual(semantics['native_operation']['outcome'], 'unknown, unchanged')
            self.assertEqual(semantics['deletion_authority'], owner_record['deletion_authority'])
            local = self.item(enriched, 'local_branch', ref='refs/heads/' + self.topic)
            self.assertEqual(self.details(local)['category'], 'retain_explicit_purpose')
            public_path = self.area / 'existing-public-record.json'
            public_record = self.registry.get('fixture')
            public_path.write_text(json.dumps(public_record))
            public_report = self.report(audit, remote=False, known_context=[public_path])
            public_source = public_report['coverage']['explicit_context'][0]
            self.assertEqual(public_source['qualification'], 'qualified')
            self.assertEqual(public_source['public_owner']['flight'], public_record['flight'])
            self.assertEqual(public_source['public_owner']['disposition']['state'], public_record['cleanup']['state'])
            self.assertIn('selected Registry binding', public_source['binding_limit'])
            second = audit.audit(other, self.associations.Registry(self.area / 'other-registry'), 'fixture/repo',
                                 remote=False, policy=self.policy, known_context=[context, existing])
            self.assertFalse(any(x.get('dependencies') for x in second['artifacts']))
            self.assertTrue(any('clone' in x.lower() for x in second['coverage']['limits']))
            self.assertNotIn('PRIVATE_DEPENDENCY_SENTINEL', json.dumps(report))
            # The same acquisition hooks exercise pathname and descriptor readers.
            # Substitutions occur after validation, immediately before real I/O.
            for substitution in ('leaf-regular', 'leaf-symlink', 'ancestor', 'growth'):
                with self.subTest(context_substitution=substitution):
                    directory = self.area / ('context-race-' + substitution); directory.mkdir(mode=0o700)
                    supplied = directory / 'context.json'
                    supplied.write_text(json.dumps(known))
                    checked_stream = supplied.open('rb'); self.addCleanup(checked_stream.close)
                    checked = os.fstat(checked_stream.fileno())
                    expected_inode = (checked.st_dev, checked.st_ino)
                    replacement = self.area / ('context-replacement-' + substitution + '.json')
                    replacement_value = copy.deepcopy(known)
                    replacement_value['reference'] = 'SUBSTITUTED_CONTEXT_BYTES'
                    replacement_bytes = json.dumps(replacement_value).encode()
                    replacement.write_bytes(replacement_bytes)
                    triggered, reads, opened = [], [], set()
                    read_bytes, os_open, os_read, os_close = Path.read_bytes, os.open, os.read, os.close
                    def substitute():
                        if triggered: return
                        triggered.append(substitution)
                        if substitution == 'growth':
                            with supplied.open('ab') as stream: stream.write(b' ' * (1024 * 1024 + 4096))
                        elif substitution == 'ancestor':
                            directory.rename(directory.with_name(directory.name + '-checked'))
                            directory.mkdir(mode=0o700)
                            supplied.write_bytes(replacement_bytes)
                        else:
                            supplied.unlink()
                            if substitution == 'leaf-symlink': supplied.symlink_to(replacement)
                            else: supplied.write_bytes(replacement_bytes)
                    def path_read(path):
                        if path != supplied: return read_bytes(path)
                        substitute()
                        info = path.stat()
                        data = read_bytes(path)
                        reads.append(((info.st_dev, info.st_ino), len(data)))
                        return data
                    def descriptor_open(path, flags, mode=0o777, *, dir_fd=None):
                        selected = os.fsdecode(path) in (str(supplied), supplied.name) and not flags & os.O_CREAT
                        if selected and substitution != 'growth': substitute()
                        fd = os_open(path, flags, mode, dir_fd=dir_fd)
                        if selected: opened.add(fd)
                        return fd
                    def descriptor_read(fd, count):
                        if fd in opened:
                            if substitution == 'growth': substitute()
                            info = os.fstat(fd)
                            data = os_read(fd, count)
                            reads.append(((info.st_dev, info.st_ino), len(data)))
                            return data
                        return os_read(fd, count)
                    def descriptor_close(fd):
                        opened.discard(fd)
                        return os_close(fd)
                    with patch.object(Path, 'read_bytes', path_read), patch.object(os, 'open', descriptor_open), \
                         patch.object(os, 'read', descriptor_read), patch.object(os, 'close', descriptor_close):
                        rejected = self.report(audit, remote=False, known_context=[supplied])
                    self.assertEqual(triggered, [substitution])
                    self.assertEqual(replacement.read_bytes(), replacement_bytes)
                    self.assertEqual([identity for identity, size in reads if size and identity != expected_inode], [], reads)
                    self.assertLessEqual(sum(size for _, size in reads), 1024 * 1024 + 1, reads)
                    self.assertEqual(rejected['coverage']['explicit_context'][0]['qualification'], 'unqualified')
                    self.assertTrue(rejected['coverage']['explicit_context'][0].get('limit'))
                    self.assertFalse(any(dependency['source'] == str(supplied)
                        for artifact in rejected['artifacts'] for dependency in artifact.get('dependencies', [])))
                    rejected_row = self.item(rejected, 'worktree', path=self.source)
                    self.assertEqual(self.details(rejected_row)['category'], 'preserve_active_or_protected')
                    rejected_action = next(x for x in rejected['actions'] if x['id'] == rejected_row['id'])
                    self.assertEqual(rejected_action['priority'], 2)
                    self.assertIn('preserves unfinished/private work', rejected_action['next_action'])
                    self.assertFalse(any(x['kind'] == 'retention' for x in rejected_action['prerequisites']))

    def test_combined_original_history(self):
        with self.world(mode='squash'):
            audit = self.feature('repository_audit')
            self.git(self.source, 'switch', '--detach', self.merge)
            self.git(self.root, 'branch', '-D', self.topic)
            self.git(self.root, 'push', 'origin', ':refs/heads/' + self.topic)
            self.git(self.root, 'update-ref', '-d', 'refs/remotes/origin/' + self.topic)
            for name in ('stale-a', 'stale-b'): self.git(self.root, 'update-ref', 'refs/remotes/origin/' + name, self.head)
            empty = self.associations.Registry(self.area / 'unlinked-registry')
            with self.provider(audit, []): report = self.report(audit, registry=empty)
            history = report['history_analysis']
            self.assertIn(self.head, history['at_risk_commits'])
            self.assertTrue({'refs/remotes/origin/stale-a', 'refs/remotes/origin/stale-b'} <= set(history['proposed_refs']))
            self.assertTrue(history['preservation_prerequisites'])
            self.git(self.root, 'branch', 'explicit-history-anchor', self.head)
            with self.provider(audit, []): anchored = self.report(audit, registry=empty)
            self.assertNotIn(self.head, anchored['history_analysis']['at_risk_commits'])
            available = audit._object_available
            with patch.object(audit, '_object_available', side_effect=lambda r, p, oid: False if oid == self.head else available(r, p, oid)), self.provider(audit, []):
                missing = self.report(audit, registry=empty)
            self.assertNotEqual(missing['history_analysis']['status'], 'complete')
            self.assertTrue(missing['history_analysis']['limits'])

    def cli(self, audit, parent):
        import io
        import tempfile
        with patch.dict(os.environ, TMPDIR=str(parent)), patch.object(tempfile, 'tempdir', None), __import__('contextlib').redirect_stdout(io.StringIO()) as stream:
            code = audit.main(['--checkout', str(self.root), '--registry', str(self.registry.directory),
                               '--repository', 'fixture/repo', '--offline'])
        return code, json.loads(stream.getvalue())

    @contextlib.contextmanager
    def cold_default_cli(self, audit, parent):
        """Confine even the old tempfile probe to disposable fixture paths."""
        import io
        import stat
        import tempfile
        operations, descriptors, device_io = [], {}, []
        original = {name: getattr(os, name) for name in ('open', 'write', 'mkdir', 'unlink', 'link')}
        def path_for(path, dir_fd=None):
            value = Path(os.fsdecode(path))
            return value if value.is_absolute() else descriptors.get(dir_fd, Path.cwd()) / value
        def record(operation, path):
            value = Path(path).absolute()
            self.assertTrue(value == self.area or self.area in value.parents, (operation, value))
            operations.append({'operation': operation, 'path': str(value)})
        def opened(path, flags, mode=0o777, *, dir_fd=None):
            value = path_for(path, dir_fd)
            device = (value == Path(os.devnull) and not flags & (os.O_CREAT | os.O_TRUNC | os.O_APPEND)
                      and stat.S_ISCHR(os.stat(value).st_mode))
            if device:
                device_io.append({'operation': 'open-device', 'path': str(value), 'flags': flags})
            elif flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                record('open-write', value)
            fd = original['open'](path, flags, mode, dir_fd=dir_fd)
            descriptors[fd] = value
            return fd
        def written(fd, data):
            self.assertIn(fd, descriptors)
            record('write', descriptors[fd]); return original['write'](fd, data)
        def made(path, mode=0o777, *, dir_fd=None):
            record('mkdir', path_for(path, dir_fd)); return original['mkdir'](path, mode, dir_fd=dir_fd)
        def removed(path, *, dir_fd=None):
            record('unlink', path_for(path, dir_fd)); return original['unlink'](path, dir_fd=dir_fd)
        def linked(src, dst, *, src_dir_fd=None, dst_dir_fd=None, follow_symlinks=True):
            record('link-source', path_for(src, src_dir_fd)); record('link-target', path_for(dst, dst_dir_fd))
            return original['link'](src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd, follow_symlinks=follow_symlinks)
        def invoke():
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                code = audit.main(['--checkout', str(self.root), '--registry', str(self.registry.directory),
                                   '--repository', 'fixture/repo', '--offline'])
            return code, json.loads(stream.getvalue())
        candidates = [str(self.area / 'missing-default-parent'), str(parent)]
        with patch.dict(os.environ), patch.object(tempfile, 'tempdir', None), \
             patch.object(tempfile, '_candidate_tempdir_list', return_value=candidates), \
             patch.object(os, 'open', opened), patch.object(os, 'write', written), \
             patch.object(os, 'mkdir', made), patch.object(os, 'unlink', removed), patch.object(os, 'link', linked), \
             contextlib.chdir(self.root):
            for key in ('TMPDIR', 'TEMP', 'TMP'): os.environ.pop(key, None)
            yield {'invoke': invoke, 'operations': operations, 'device_io': device_io, 'candidates': candidates}

    def test_consistent_private_rendering(self):
        with self.world():
            audit = self.feature('repository_audit')
            parent = self.area / 'private-report-parent'; parent.mkdir(mode=0o700)
            code, report = self.cli(audit, parent)
            self.assertEqual(code, 0, report)
            paths = report['report_files']
            human, machine = Path(paths['html']), Path(paths['json'])
            self.assertTrue(human.is_file() and machine.is_file())
            saved = json.loads(machine.read_text())
            self.assertEqual(saved['artifacts'], report['artifacts'])
            self.assertEqual(saved['recommendations'], report['recommendations'])
            self.assertEqual(saved['actions'], report['actions'])
            text = human.read_text()
            from html.parser import HTMLParser
            class Rows(HTMLParser):
                ids = []
                def handle_starttag(self, tag, attrs):
                    value = dict(attrs)
                    if tag == 'tr' and 'data-artifact-id' in value: self.ids.append(value['data-artifact-id'])
                    self.assert_safe(tag, value)
                def assert_safe(self, tag, attrs):
                    assert tag not in ('iframe', 'img')
                    assert not (tag == 'script' and 'src' in attrs)
                    assert not attrs.get('href', '').lower().startswith(('javascript:', 'data:'))
            parser = Rows(); parser.feed(text)
            self.assertEqual(set(parser.ids), {x['id'] for x in report['artifacts']})
            self.assertIn('id="search"', text); self.assertIn('id="category"', text)
            # Escaping applies to the same model, including unknowns and unsafe provider links.
            model = copy.deepcopy(report)
            model['artifacts'][0]['identity']['path'] = '<script>escaped-fixture</script>'
            model['artifacts'][0]['associations'] = [{'kind': 'issue', 'number': 9,
                'title': '<b>provider-markup</b>', 'url': 'javascript:alert(1)', 'basis': 'reference_metadata'}]
            rendered = audit.render_html(model)
            self.assertNotIn('<script>escaped-fixture</script>', rendered)
            self.assertIn('&lt;script&gt;escaped-fixture&lt;/script&gt;', rendered)
            self.assertNotIn('href="javascript:', rendered)
            self.assertNotIn('<b>provider-markup</b>', rendered)

    def test_report_destination(self):
        with self.world():
            audit = self.feature('repository_audit')
            historical = self.area / 'missing-historical-output'; self.historical(historical, 'output-history')
            safe = self.area / 'safe-parent'; safe.mkdir(mode=0o700)
            forbidden = [self.root, self.source, Path(self.git(self.root, 'rev-parse', '--absolute-git-dir')),
                         self.registry.directory, historical]
            alias = self.area / 'output-symlink'; alias.symlink_to(self.root, target_is_directory=True)
            forbidden.append(alias)
            for parent in forbidden:
                with self.subTest(parent=parent):
                    existed = parent.exists()
                    code, result = self.cli(audit, parent)
                    self.assertNotEqual(code, 0, result)
                    self.assertNotIn('report_files', result)
                    self.assertEqual(parent.exists(), existed)
            outputs = []
            for _ in range(2):
                code, report = self.cli(audit, safe); self.assertEqual(code, 0, report)
                files = report['report_files']; paths = [Path(files['html']), Path(files['json'])]
                self.assertEqual([p.name for p in paths], ['report.html', 'report.json'])
                self.assertTrue(all(p.is_absolute() and safe in p.parents for p in paths))
                self.assertEqual(paths[0].parent.stat().st_mode & 0o777, 0o700)
                self.assertTrue(all((p.stat().st_mode & 0o777) == 0o600 for p in paths))
                outputs.append(paths)
            self.assertNotEqual(outputs[0][0].parent, outputs[1][0].parent)
            before = outputs[0][0].read_bytes()
            code, result = self.cli(audit, outputs[0][0])
            self.assertNotEqual(code, 0, result)
            self.assertEqual(outputs[0][0].read_bytes(), before)
            # Cold default discovery must not write a probe before checking
            # containment. Every candidate, including cwd, is fixture-owned.
            with self.cold_default_cli(audit, self.root) as cold:
                code, result = cold['invoke']()
            protected = [x for x in cold['operations'] if Path(x['path']) == self.root or self.root in Path(x['path']).parents]
            self.assertEqual(protected, [], protected)
            self.assertNotEqual(code, 0, result)
            self.assertNotIn('report_files', result)
            with self.cold_default_cli(audit, safe) as cold:
                code, result = cold['invoke']()
            self.assertEqual(code, 0, result)
            directory = Path(result['report_files']['html']).parent
            self.assertTrue(cold['operations'])
            self.assertTrue(all(Path(x['path']) == directory or directory in Path(x['path']).parents
                                for x in cold['operations']), cold['operations'])
            # Replace only the temporary leaf at the real publication boundary;
            # the report parent and child keep their original identities.
            for substitution in ('regular', 'symlink'):
                with self.subTest(publication_substitution=substitution):
                    outside = self.area / ('publication-target-' + substitution)
                    outside_bytes = b'OUTSIDE_PUBLICATION_TARGET_BYTES'
                    outside.write_bytes(outside_bytes); outside.chmod(0o600)
                    parent_before = safe.stat()
                    completed, substitutions = {}, []
                    os_link, os_write, os_open = os.link, os.write, os.open
                    descriptors = {}
                    def opened(path, flags, mode=0o777, *, dir_fd=None):
                        fd = os_open(path, flags, mode, dir_fd=dir_fd)
                        if os.fsdecode(path).startswith('.report.') and flags & os.O_CREAT:
                            info = os.fstat(fd)
                            descriptors[fd] = (os.fsdecode(path), (info.st_dev, info.st_ino))
                        return fd
                    def written(fd, data):
                        count = os_write(fd, data)
                        if fd in descriptors:
                            name, identity = descriptors[fd]
                            item = completed.setdefault(name, {'identity': identity, 'bytes': bytearray()})
                            item['bytes'].extend(data[:count])
                        return count
                    def linked(src, dst, *, src_dir_fd=None, dst_dir_fd=None, follow_symlinks=True):
                        if os.fsdecode(src).startswith('.report.') and not substitutions:
                            child_before = os.fstat(src_dir_fd)
                            os.unlink(src, dir_fd=src_dir_fd)
                            if substitution == 'symlink':
                                os.symlink(str(outside), src, dir_fd=src_dir_fd)
                            else:
                                replacement_fd = os_open(src, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=src_dir_fd)
                                try: os_write(replacement_fd, outside_bytes)
                                finally: os.close(replacement_fd)
                            child_after = os.fstat(src_dir_fd)
                            self.assertEqual((child_before.st_dev, child_before.st_ino), (child_after.st_dev, child_after.st_ino))
                            substitutions.append(os.fsdecode(src))
                        return os_link(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd,
                                       follow_symlinks=follow_symlinks)
                    with patch.object(os, 'open', opened), patch.object(os, 'write', written), patch.object(os, 'link', linked):
                        code, result = self.cli(audit, safe)
                    self.assertEqual(len(substitutions), 1)
                    self.assertTrue(completed)
                    self.assertEqual(outside.read_bytes(), outside_bytes)
                    parent_after = safe.stat()
                    self.assertEqual((parent_before.st_dev, parent_before.st_ino), (parent_after.st_dev, parent_after.st_ino))
                    self.assertEqual(outputs[0][0].read_bytes(), before)
                    if code == 0:
                        for path in map(Path, result['report_files'].values()):
                            info = path.lstat()
                            exact = completed['.' + path.name + '.tmp']
                            self.assertFalse(path.is_symlink())
                            self.assertEqual(info.st_mode & 0o777, 0o600)
                            self.assertEqual((info.st_dev, info.st_ino), exact['identity'])
                            self.assertEqual(path.read_bytes(), bytes(exact['bytes']))
                    else:
                        self.assertNotIn('report_files', result)

    def test_attempted_readonly_boundary(self):
        with self.world():
            audit = self.feature('repository_audit')
            private = self.source / '.env'; private.write_text('PRIVATE_READONLY_SENTINEL')
            (self.source / 'untracked').write_text('Keep owner work')
            before = self.snapshot()
            registry_before = copy.deepcopy(self.registry.read()['records'])
            attempts, commands = [], []
            run, refs, save = audit._Reader.run, audit._refs, self.associations.Registry.save
            changed = []
            def observe(reader, argv, label, **kwargs):
                commands.append(list(argv))
                if argv[0] == 'gh': raise audit.AuditUnavailable('Fixture provider denied')
                return run(reader, argv, label, **kwargs)
            def forbidden(registry, *args, **kwargs):
                attempts.append('Registry.save'); raise AssertionError('Audit attempted Registry mutation')
            def independent(reader, root):
                result = refs(reader, root)
                if not changed:
                    self.git(self.root, 'update-ref', 'refs/heads/independent-drift', self.head)
                    record = self.registry.get('fixture'); record['external_observation'] = 'independent actor'
                    save(self.registry, record, expected_revision=self.registry.read()['revision'])
                    changed.append(self.registry.read()['revision'])
                return result
            with patch.object(audit._Reader, 'run', observe), patch.object(audit, '_refs', independent), patch.object(self.associations.Registry, 'save', forbidden), patch.dict(os.environ, FC_AUDIT_READONLY='1'):
                report = self.report(audit)
            self.assertEqual(attempts, [])
            self.assertTrue(commands)
            self.assertEqual(self.git(self.root, 'rev-parse', 'refs/heads/independent-drift'), self.head)
            self.assertEqual(self.registry.read()['revision'], changed[0])
            registry_after = copy.deepcopy(self.registry.read()['records'])
            for record in registry_after:
                if record['flight'] == 'fixture':
                    self.assertEqual(record.pop('external_observation'), 'independent actor')
            self.assertEqual(registry_before, registry_after)
            self.assertTrue(any('Registry changed' in x for x in report['coverage']['limits']))
            self.assertNotIn('PRIVATE_READONLY_SENTINEL', json.dumps(report))
            after = self.snapshot()
            # Exact independently owned changes are excluded; all other protected bytes/modes remain.
            expected = ('/refs/heads/independent-drift', '/registry/', '/registry')
            clean = lambda values: {k: v for k, v in values.items()
                if not any(part in k for part in expected) and v[3] != 'directory'}
            self.assertEqual(clean(before), clean(after))
            forbidden_words = {'fetch', 'prune', 'delete', 'switch', 'stash', 'commit', 'reset', 'clean'}
            for command in commands:
                self.assertFalse(any(x in forbidden_words for x in command), command)
            # Compatibility: original public CLI need not produce the new pair.
            # It must perform no transient mutation in an excluded default cwd.
            with self.cold_default_cli(audit, self.root) as cold:
                _, result = cold['invoke']()
            self.assertEqual([x for x in cold['operations'] if Path(x['path']) == self.root
                              or self.root in Path(x['path']).parents], [], cold['operations'])
            self.assertNotIn('report_files', result)
