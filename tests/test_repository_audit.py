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
                self.assertEqual(report["runtime"]["flights"], [])
                self.assertIn("registry", json.dumps(report["runtime"]["evidence_gaps"]).lower())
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
            trace = self.area / "audit-promisor-trace.jsonl"
            self.transport(trace2_event=trace)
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
            trace.write_text("")
            before = self.snapshot([self.root, self.remote, self.registry.directory])
            delivery = {"repository": "fixture/repo", "merged": True, "source_base": head,
                        "head": head, "merge_commit": missing, "target": "trunk", "pull_request": 181}
            with patch.dict(os.environ, GIT_NO_LAZY_FETCH="0"):
                shared = life.integration_status(self.root, head, "trunk", delivery=delivery,
                                                 remote_observation={"available": True, "target_tip": missing})
            self.assertIs(shared["verified"], False, shared)
            self.assertIn("unavailable", json.dumps(shared).lower())
            self.assertTrue(trace.read_bytes(), "Shared integration must reach traced native Git")
            self.assertFalse(self.trace_fetches(trace), "Shared integration must not fetch missing promisor objects")
            self.assertFalse(object_available(self.root))
            self.assertEqual(self.snapshot([self.root, self.remote, self.registry.directory]), before)
            trace.write_text("")
            with patch.dict(self.env, GIT_NO_LAZY_FETCH="0"):
                for route, report in self.audit_routes():
                    self.assert_report(report)
                    self.assertTrue(trace.read_bytes(), route + ": audit must reach traced native Git")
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
            # Use the real subprocess inventory and renderer with a bound
            # historical generation that requires no process or port probe.
            runtime = self.life._runtime_module()
            task = self.registry.get('fixture')['card']
            owner = self.registry.directory.parent / 'tasks' / task
            owner.mkdir(mode=0o700, parents=True)
            external = (runtime.SCOPE, runtime.LEDGER, runtime.LEDGER_IDENTITY,
                        runtime.EXTERNAL_BINDING_REQUIRED, runtime.GENERATION)
            with patch.dict(os.environ, {key: value for key, value in os.environ.items() if key not in external}, clear=True):
                abandoned = runtime.Launch('monitor', task, owner)
                abandoned.abandoned(None)
            before = self.snapshot([owner, self.registry.directory])
            code, report = self.cli(audit, parent)
            self.assertEqual(self.snapshot([owner, self.registry.directory]), before)
            self.assertEqual(code, 0, report)
            paths = report['report_files']
            human, machine = Path(paths['html']), Path(paths['json'])
            self.assertTrue(human.is_file() and machine.is_file())
            saved = json.loads(machine.read_text())
            self.assertEqual(saved['artifacts'], report['artifacts'])
            self.assertEqual(saved['recommendations'], report['recommendations'])
            self.assertEqual(saved['actions'], report['actions'])
            self.assertEqual(saved['runtime'], report['runtime'])
            flight, = [row for row in saved['runtime']['flights'] if row['flight'] == 'fixture']
            generation, = [row for row in flight['resources'] if row.get('generation') == abandoned.generation]
            self.assertEqual(generation['state'], 'absent')
            self.assertIs(generation['cleanup_authorized'], False)
            text = human.read_text()
            self.assertIn(abandoned.generation, text)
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


class RuntimeAuditTests(LifecycleCases, unittest.TestCase):
    """Exercise the actual inventory and preview with isolated generation records.

    Native process and endpoint observations are synthetic. These fixtures do
    not start listeners, inspect host processes, dispatch cleanup or change a
    live Registry or card.
    """

    def identity(self, pid, *, command='fixture runtime PRIVATE_PROCESS_COMMAND_250'):
        return {'pid': pid, 'uid': os.geteuid(), 'started': 'Mon Jan  1 00:00:00 2024',
                'command': command}

    @contextlib.contextmanager
    def runtime_fixture(self, audit):
        runtime = self.life._runtime_module()
        external = (runtime.SCOPE, runtime.LEDGER, runtime.LEDGER_IDENTITY,
                    runtime.EXTERNAL_BINDING_REQUIRED, runtime.GENERATION)
        environment = {key: value for key, value in os.environ.items() if key not in external}
        with patch.dict(os.environ, environment, clear=True), \
             patch.object(self.life, '_runtime_module', return_value=runtime), \
             patch.object(audit, '_runtime_inventory', side_effect=lambda reader, root, registry, flight:
                          self.life.runtime_inventory(root, self.registry, flight)):
            yield runtime

    def runtime_generation(self, runtime, owner, kind, task, pid, *, checkout=None, port=None):
        owner.mkdir(mode=0o700, parents=True, exist_ok=True)
        with patch.object(runtime, 'process_identity', return_value=self.identity(pid)):
            return runtime.Runtime(kind, task, owner, checkout=checkout, port=port)

    def runtime_flight(self, report, flight='fixture'):
        rows = [row for row in report['runtime']['flights'] if row['flight'] == flight]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def assert_runtime_readonly(self, audit, runtime, paths, observations, endpoint, *, registry=None, known_context=None):
        before = self.snapshot(paths)
        with patch.object(runtime, 'process_identity', side_effect=observations), \
             patch.object(runtime, 'endpoint_open', side_effect=endpoint), \
             patch.object(runtime, 'write_record', side_effect=AssertionError('audit attempted a runtime write')), \
             patch.object(Path, 'mkdir', side_effect=AssertionError('audit attempted to create a directory')), \
             patch.object(os, 'kill', side_effect=AssertionError('audit attempted a process signal')), \
             patch.object(self.associations.Registry, 'save', side_effect=AssertionError('audit attempted Registry write')), \
             patch.dict(os.environ, FC_AUDIT_READONLY='1'):
            report = audit.audit(self.root, registry or self.registry, 'fixture/repo', policy=self.policy, remote=False,
                                 known_context=known_context)
        self.assertEqual(self.snapshot(paths), before)
        self.assertIs(report['cleanup_authorized'], False)
        self.assertIs(report['runtime']['cleanup_authorized'], False)
        self.assertNotIn('PRIVATE_PROCESS_COMMAND_250', json.dumps(report))
        return report

    def test_invalid_recorded_card_cannot_select_runtime_or_history_paths(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            record = self.registry.get('fixture')
            record['card'] = '../../outside-card'
            self.registry.save(record, expected_revision=self.registry.read()['revision'])
            with patch.object(audit, '_runtime_inventory', side_effect=AssertionError('invalid card selected runtime inventory')), \
                 patch.object(audit, '_card_history', side_effect=AssertionError('invalid card selected history')):
                report = audit.audit(self.root, self.registry, 'fixture/repo', policy=self.policy, remote=False)
            flight = self.runtime_flight(report)
            self.assertEqual(flight['resources'], [])
            self.assertEqual(flight['card_history'], [])
            self.assertTrue(any('card path identity unavailable or invalid' in gap for gap in flight['evidence_gaps']))
            self.assertIs(flight['cleanup_authorized'], False)

    def test_runtime_generations_history_and_unverified_candidates(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime:
                flight = self.registry.get('fixture')
                task = flight['card']
                owner = self.registry.directory.parent / 'tasks' / task
                running = self.runtime_generation(runtime, owner, 'listener', task, 19001,
                                                  checkout=self.source, port=59001)
                absent = self.runtime_generation(runtime, owner, 'monitor', task, 19002, checkout=self.source)
                historical = self.runtime_generation(runtime, owner, 'monitor', task, 19003, checkout=self.source)
                runtime.write_record(historical.path.with_suffix('.outcome'),
                                     {'record_sha256': runtime.digest(historical.record), 'state': 'verified_absent'})
                conflict = self.runtime_generation(runtime, owner, 'monitor', task, 19004, checkout=self.source)
                unavailable = self.runtime_generation(runtime, owner, 'monitor', task, 19005, checkout=self.source)
                runtime.write_record(owner / 'endpoint.json', {'pid': 19006, 'port': 59006})
                runtime.write_record(owner / 'monitor.json', {'pid': 19010})
                runtime.write_record(owner / 'status.json', {'task': task, 'candidate': self.head,
                                     'freshness': {'published_at': '2026-01-01T00:00:00Z', 'revision': 7},
                                     'history': [{'summary': 'PRIVATE_CARD_HISTORY_250'}]})
                connector = Path(os.environ['FLIGHTCHECK_STATE_DIR']) / 'connections' / 'fixture-connection'
                supervisor = self.runtime_generation(runtime, connector, 'supervisor', task, 19007, checkout=self.source)
                forward = self.runtime_generation(runtime, connector, 'forward', task, 19008,
                                                  checkout=self.source, port=59008)
                runtime.write_record(connector / 'connection.json', {'task': task, 'supervisor_pid': 19007,
                    'pid': 19008, 'local_port': 59008,
                    'confirmation': {'context': {'repository': flight['repository']['git_common_dir'],
                                                 'host': flight['checkout']['execution_host']}}})

                neighbor_path = self.worktree(self.area / 'neighbor', 'neighbor-runtime')
                neighbor = self.record(neighbor_path, flight='neighbor')
                neighbor.update(issues=[82], pull_requests=[])
                self.registry.save(neighbor, expected_revision=self.registry.read()['revision'])
                neighbor_owner = self.registry.directory.parent / 'tasks' / neighbor['card']
                neighbor_resource = self.runtime_generation(runtime, neighbor_owner, 'monitor', neighbor['card'],
                                                            19009, checkout=neighbor_path)

                # Retain a genuine fixture #253 reconciliation receipt for a
                # closed flight whose prior checkout no longer exists.
                retired = self.record(self.source, flight='retired-history')
                retired.update(issues=[83], pull_requests=[], lifecycle={'state': 'closed', 'disposition': 'Retained fixture history'})
                retired['checkout'].update(path=str(self.area / 'old-checkout'), branch='retired-topic', commit=self.head)
                self.registry.save(retired, expected_revision=self.registry.read()['revision'])
                retired_owner = self.registry.directory.parent / 'tasks' / retired['card']
                retired_owner.mkdir(mode=0o700, parents=True)
                launch = runtime.Launch('monitor', retired['card'], retired_owner)
                launch.abandoned(None)
                retired_binding_path = retired_owner / runtime.LOCAL_LEDGER_BINDING
                previous_binding = runtime.read_record(retired_binding_path)
                previous_binding['owner_identity']['device'] += 1
                previous_binding['ledger_identity']['device'] += 1
                runtime.write_record(retired_binding_path, previous_binding)
                decision = {'schema': 1, 'authority': 'owner', 'reference': 'Fixture historical reconciliation approval',
                            'flight': retired['flight'], 'repository': retired['repository'], 'candidate': self.head,
                            'owner': str(retired_owner), 'original_binding_sha256': runtime.digest(previous_binding),
                            'observed_identity': runtime.local_ledger_identity(retired_owner, retired_owner / 'runtime-resources')}
                reconciliation = runtime.reconcile_local_ledger(retired_owner, decision, task=retired['card'],
                                                                checkouts={retired['checkout']['path']})
                retired_stages = {'Plan': 'completed', 'Interactive UI Approval': 'skipped', 'Implement': 'completed',
                                  'Cheap Tests': 'completed', 'Independent Code Review': 'skipped',
                                  'Authoritative Gates': 'completed', 'Skeptical Evidence Review': 'skipped',
                                  'Final Verdict': 'completed', 'PR & Merge': 'completed'}
                retired_policy = {'code_review': True, 'detailed_evidence': False, 'evidence_review': False}
                runtime.write_record(retired_owner / 'status.json', {'task': retired['card'], 'candidate': self.head,
                    'freshness': {'published_at': '2026-01-01T00:00:00Z', 'revision': 7}, 'history': [],
                    'workflow_version': 'ui-after-plan-v1', 'stages': retired_stages, 'review_policy': retired_policy,
                    'verdict': 'APPROVE', 'verdict_candidate': self.head})

                observations = {19001: running.record['process'], 19002: None,
                                19003: self.identity(19003, command='replacement fixture'),
                                19004: self.identity(19004, command='different fixture process'),
                                19006: self.identity(19006), 19007: supervisor.record['process'],
                                19008: forward.record['process'], 19009: neighbor_resource.record['process']}
                calls = []
                def observe(pid):
                    calls.append(pid)
                    if pid in (19005, 19010):
                        raise OSError('fixture process observation unavailable')
                    self.assertIn(pid, observations, 'audit queried a process outside the fixture inventory')
                    return observations[pid]

                paths = [self.root, self.source, neighbor_path, self.remote, self.registry.directory,
                         owner, neighbor_owner, retired_owner, connector, self.area / 'evidence']
                report = self.assert_runtime_readonly(audit, runtime, paths, observe, lambda port: port == 59006)
                selected = self.runtime_flight(report)
                rows = {row['record']: row for row in selected['resources'] if row.get('record')}
                for item, expected in ((running, 'running'), (absent, 'absent'), (historical, 'absent'),
                                       (conflict, 'unresolved'), (unavailable, 'unresolved'),
                                       (supervisor, 'running'), (forward, 'running')):
                    with self.subTest(generation=item.record['id'], expected=expected):
                        row = rows[str(item.path)]
                        self.assertEqual(row['state'], expected, row)
                        self.assertIs(row['cleanup_authorized'], False)
                        self.assertTrue(row['cleanup_eligibility'])
                        self.assertTrue(row['next_action'])
                        if expected in ('running', 'absent'):
                            self.assertEqual(row['kind'], item.record['kind'])
                            self.assertEqual(row['host'], item.record['host'])
                            self.assertEqual(row['generation'], item.record['id'])
                            self.assertEqual(row['generation_sha256'], runtime.digest(item.record))
                            self.assertEqual(row['ownership'], 'verified')
                self.assertIn('recorded generation previously verified absent',
                              rows[str(historical.path)]['reason'].lower())
                self.assertEqual(rows[str(historical.path)]['observation'], 'historical')
                self.assertEqual(rows[str(historical.path)]['observed_existence'], 'unknown')
                self.assertEqual(rows[str(absent.path)]['observed_existence'], 'absent')
                self.assertNotIn(19003, calls, 'historical absence must remain prior evidence, not a new process observation')
                legacy, = [row for row in selected['resources'] if row.get('record') == str(owner / 'endpoint.json')]
                self.assertTrue(legacy['orphan_candidate'], legacy)
                self.assertEqual(legacy['ownership'], 'unverified')
                self.assertIs(legacy['cleanup_authorized'], False)
                unknown, = [row for row in selected['resources'] if row.get('record') == str(owner / 'monitor.json')]
                self.assertEqual(unknown['ownership'], 'unverified')
                self.assertFalse(unknown['orphan_candidate'], unknown)
                self.assertEqual(unknown['observed_existence'], 'unknown')
                self.assertIn('unavailable', unknown['reason'].lower())
                neighbor_rows = self.runtime_flight(report, 'neighbor')['resources']
                self.assertIn(neighbor_resource.record['id'], [row.get('generation') for row in neighbor_rows])
                self.assertNotIn(str(neighbor_resource.path), rows)
                historical_flight = self.runtime_flight(report, retired['flight'])
                receipt, = [item for history in historical_flight['card_history']
                            for item in history.get('reconciliation_history', [])
                            if item.get('path') == reconciliation['history']]
                self.assertEqual(receipt['state'], 'recorded')
                self.assertEqual(receipt['observation'], 'historical')
                self.assertEqual(receipt['original_binding_sha256'], reconciliation['original_binding_sha256'])
                saved_card, = [row for row in historical_flight['card_history'] if row.get('candidate') == self.head]
                self.assertIn('retained', saved_card['observation'])
                self.assertEqual(saved_card['recorded_verdict'], 'APPROVE')
                self.assertEqual(saved_card['verdict_candidate'], self.head)
                self.assertEqual(saved_card['workflow_version'], 'ui-after-plan-v1')
                self.assertEqual(saved_card['stages'], retired_stages)
                self.assertEqual(saved_card['review_policy'], retired_policy)
                retained_launch, = [row for row in historical_flight['resources'] if row.get('generation') == launch.generation]
                self.assertEqual(retained_launch['state'], 'absent')
                self.assertIs(retained_launch['cleanup_authorized'], False)
                history = [row for row in selected['card_history'] if row.get('candidate') == self.head]
                self.assertEqual(len(history), 1, selected['card_history'])
                self.assertIn('2026-01-01T00:00:00Z', json.dumps(history[0]))
                self.assertNotIn('PRIVATE_CARD_HISTORY_250', json.dumps(report))
                self.assertIn('browser', json.dumps(report['runtime']['evidence_gaps']).lower())
                self.assertIn(str(running.path), audit.render_html(report))

                # The original indexed directory survives a reboot-like device
                # discrepancy. Audit must surface the unresolved lease, never
                # renew it, report an exact active generation, or stop a PID.
                binding_path = owner / runtime.LOCAL_LEDGER_BINDING
                old = runtime.read_record(binding_path)
                old['owner_identity']['device'] += 1
                old['ledger_identity']['device'] += 1
                runtime.write_record(binding_path, old)
                report = self.assert_runtime_readonly(audit, runtime, paths, observe, lambda port: port == 59006)
                selected = self.runtime_flight(report)
                ledger = next(row for row in selected['resources'] if row.get('record') == str(binding_path))
                self.assertEqual(ledger['state'], 'unresolved')
                self.assertIn('identity', ledger['reason'].lower())
                reboot, = [row['ledger_binding'] for row in selected['card_history']
                           if row.get('path') == str(owner)]
                self.assertTrue(reboot['device_only_change_observed'], reboot)
                self.assertNotIn(running.record['id'], [row.get('generation') for row in selected['resources']
                    if row['state'] == 'running'])
                self.assertEqual(runtime.read_record(binding_path), old)

    def test_runtime_qualification_preview_preserves_interrupted_attempts(self):
        import importlib.util
        from lifecycle_cases import PRODUCT

        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime, patch.object(sys, 'path', [str(PRODUCT / 'tools'), *sys.path]):
                spec = importlib.util.spec_from_file_location('audit_fixture_qualify', PRODUCT / 'tools/qualify.py')
                qualification = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(qualification)
                qualification.runtime_resources = runtime
                evidence = Path(self.registry.get('fixture')['configuration']['values']['evidence_dir'])
                evidence.mkdir(mode=0o700, exist_ok=True)
                inputs = {'candidate': self.head, 'policy': qualification.POLICY}
                controller = self.identity(19100)
                interrupted = self.identity(19101)

                def prepare(attempt):
                    scratch = self.area / ('fc-q-' + attempt)
                    scratch.mkdir(mode=0o700)
                    output = evidence / ('check-' + attempt) / 'reports'
                    output.mkdir(mode=0o700, parents=True)
                    plan = qualification.RuntimePlan(self.source, output, scratch, attempt, inputs, controller)
                    for name in ('c', '1', '2'):
                        scope = scratch / name
                        scope.mkdir(mode=0o700)
                        plan.prepared(scope)
                    return scratch, output, plan

                scratch, output, plan = prepare('interrupted')
                plan.data['workers']['1'] = {'state': 'running', 'process': interrupted}
                plan.save()
                ledger = output / 'runtime-resources' / '1'
                env = {runtime.SCOPE: str(scratch / '1'), runtime.LEDGER: str(ledger),
                       runtime.LEDGER_IDENTITY: json.dumps(runtime.owner_identity(ledger)),
                       runtime.EXTERNAL_BINDING_REQUIRED: str(ledger)}
                with patch.dict(os.environ, env):
                    stopped = self.runtime_generation(runtime, scratch / '1' / 'card-owner', 'monitor',
                                                      'qualification-fixture', 19102, checkout=self.source)
                runtime.write_record(stopped.path.with_suffix('.outcome'),
                                     {'record_sha256': runtime.digest(stopped.record), 'state': 'verified_absent'})
                qualification.write_json(output / 'runtime-cleanup.json', {'schema': 1, 'attempt': 'interrupted',
                    'scratch': str(scratch), 'scopes': [{'scope': str(scratch / '1'), 'resources': [
                        {'resource': stopped.record, 'state': 'stopped', 'reason': 'Verified fixture stop'}]}],
                    'local_scopes': [], 'workers': [], 'clean': False,
                    'blockers': ['Native worker identity unavailable: 1'], 'scratch_disposition': 'retained'})
                missing, missing_reports, _ = prepare('missing')
                import shutil
                shutil.rmtree(missing)
                # The original private ledger is missing independently of its
                # recorded plan. A failed preview cannot invent a clean retry.
                shutil.rmtree(missing_reports / 'runtime-resources' / '1')
                foreign, foreign_reports, foreign_plan = prepare('foreign-host')
                foreign_plan.data['host'] = 'unobserved-browser-machine-250'
                foreign_plan.save()
                unowned, unowned_reports, unowned_plan = prepare('unowned-checkout')
                unowned_plan.data['checkout'] = str(self.root)
                unowned_plan.save()
                paths = [self.root, self.source, self.remote, self.registry.directory, evidence, scratch, missing, foreign, unowned]

                def observe(pid):
                    self.assertIn(pid, (19100, 19101), 'preview queried a process outside the fixture inventory')
                    return interrupted if pid == 19101 else None

                previews = []
                def preview(reader, root, reports, *identity):
                    previews.append(Path(reports))
                    return qualification.runtime_recovery(root, Path(reports))

                with patch.object(audit, '_qualification_preview', side_effect=preview):
                    report = self.assert_runtime_readonly(audit, runtime, paths, observe, lambda port: False)
                selected = self.runtime_flight(report)
                attempts = {row.get('attempt'): row for row in selected['qualification']}
                retained = attempts['interrupted']
                self.assertEqual(retained['scratch'], str(scratch))
                self.assertIs(retained['cleanup_authorized'], False)
                self.assertTrue(retained['cleanup_eligibility'])
                self.assertIn('Native worker remains live', json.dumps(retained))
                self.assertIn('Native worker identity unavailable', json.dumps(retained['cleanup_history']))
                self.assertIn('stopped', json.dumps(retained['cleanup_history']).lower())
                self.assertIn(stopped.record['id'], json.dumps(retained))
                self.assertTrue(retained['next_action'])
                missing_row = attempts['missing']
                self.assertIn('absent', json.dumps(missing_row).lower())
                self.assertIn('ledger', json.dumps(missing_row).lower())
                self.assertIs(missing_row['cleanup_authorized'], False)
                foreign_row = attempts['foreign-host']
                self.assertIn('unavailable', json.dumps(foreign_row).lower())
                self.assertIs(foreign_row['cleanup_authorized'], False)
                self.assertEqual(foreign_row['scratch_state'], 'unknown')
                orphan = attempts['unowned-checkout']
                self.assertIn('unverified', json.dumps(orphan).lower())
                self.assertIn('checkout', json.dumps(orphan).lower())
                self.assertIs(orphan['cleanup_authorized'], False)
                self.assertEqual(orphan['ownership'], 'unverified')
                self.assertTrue(orphan['orphan_candidate'])
                self.assertNotIn(unowned_reports, previews)
                self.assertIn(str(scratch), report['excluded_output_roots'])
                before = self.snapshot(paths)
                with patch.dict(os.environ, TMPDIR=str(scratch)):
                    with self.assertRaises(audit.AuditUnavailable):
                        audit.save_reports(report)
                self.assertEqual(self.snapshot(paths), before)

                # An installed/copy route may lack the trusted native preview.
                # Preserve the retained plan and cleanup history as evidence,
                # without reporting verified current disposition.
                with patch.object(audit, '_qualification_preview',
                                  side_effect=audit.AuditUnavailable('Trusted qualification preview unavailable')):
                    offline = self.assert_runtime_readonly(audit, runtime, paths, observe, lambda port: False)
                retained, = [row for row in self.runtime_flight(offline)['qualification']
                             if row.get('attempt') == 'interrupted']
                self.assertIn('unavailable', json.dumps(retained).lower())
                self.assertIn('Native worker identity unavailable', json.dumps(retained['cleanup_history']))
                self.assertIs(retained['cleanup_authorized'], False)

                # Explicit native metadata remains reportable when the Registry
                # does not exist. It supplies no owner or proof of safe disposal.
                receipt_scratch = self.area / 'fc-q-receipt-only'
                receipt_scratch.mkdir(mode=0o700)
                receipt_dir = self.area / 'retained-receipt'
                receipt_dir.mkdir(mode=0o700)
                receipt_path = receipt_dir / 'runtime-cleanup.json'
                qualification.write_json(receipt_path, {'schema': 1, 'attempt': 'receipt-only',
                    'scratch': str(receipt_scratch), 'scopes': [], 'local_scopes': [], 'workers': [],
                    'clean': False, 'blockers': ['Required runtime ledger unavailable: 1'],
                    'scratch_disposition': 'retained'})
                absent_registry = self.associations.Registry(self.area / 'missing-runtime-registry')
                explicit_inputs = [unowned_reports / 'runtime-plan.json', receipt_path]
                with patch.object(audit, '_qualification_preview', side_effect=AssertionError('unowned preview dispatched')):
                    explicit = self.assert_runtime_readonly(audit, runtime,
                        [*paths, receipt_scratch, receipt_dir, absent_registry.directory], observe, lambda port: False,
                        registry=absent_registry, known_context=explicit_inputs)
                self.assertEqual(explicit['runtime']['flights'], [])
                candidates = explicit['runtime']['explicit_qualification']
                self.assertEqual(len(candidates), 2, candidates)
                for row in candidates:
                    self.assertEqual(row['ownership'], 'unverified')
                    self.assertIs(row['cleanup_authorized'], False)
                plan_row = next(row for row in candidates if row.get('attempt') == 'unowned-checkout')
                self.assertTrue(plan_row['orphan_candidate'], plan_row)
                receipt_row = next(row for row in candidates if row.get('scratch') == str(receipt_scratch))
                self.assertIn(str(receipt_path), json.dumps(receipt_row['cleanup_history']))
                self.assertIn(str(receipt_scratch), explicit['excluded_output_roots'])
                self.assertFalse(absent_registry.directory.exists())

    @contextlib.contextmanager
    def qualification_fixture(self, runtime):
        import importlib.util
        from lifecycle_cases import PRODUCT
        with patch.object(sys, 'path', [str(PRODUCT / 'tools'), *sys.path]):
            spec = importlib.util.spec_from_file_location('audit_repair_qualify', PRODUCT / 'tools/qualify.py')
            qualification = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(qualification)
            qualification.runtime_resources = runtime
            yield qualification

    def prepare_runtime_plan(self, qualification, attempt, *, output=None):
        scratch = self.area / ('fc-q-' + attempt)
        scratch.mkdir(mode=0o700)
        if output is None:
            evidence = Path(self.registry.get('fixture')['configuration']['values']['evidence_dir'])
            output = evidence / ('check-' + attempt) / 'reports'
        output.mkdir(mode=0o700, parents=True)
        plan = qualification.RuntimePlan(self.source, output, scratch, attempt,
            {'candidate': self.head, 'policy': qualification.POLICY}, self.identity(19200))
        for name in ('c', '1', '2'):
            scope = scratch / name
            scope.mkdir(mode=0o700)
            plan.prepared(scope)
        return scratch, output, plan

    def qualification_receipt(self, attempt, scratch, *, resources=(), workers=()):
        return {'schema': 1, 'attempt': attempt, 'scratch': str(scratch),
                'scopes': [{'scope': str(scratch / '1'), 'resources': list(resources)}],
                'local_scopes': [], 'workers': list(workers), 'clean': False,
                'blockers': ['Required runtime ledger unavailable: 1'], 'scratch_disposition': 'retained'}

    @contextlib.contextmanager
    def metadata_open_observations(self):
        """Track actual descriptor-relative opens through the existing loaders."""
        original = os.open
        opened, descriptors = [], {}
        def observe(path, flags, mode=0o777, *, dir_fd=None):
            exact = Path(os.fsdecode(path))
            if not exact.is_absolute() and dir_fd in descriptors:
                exact = descriptors[dir_fd] / exact
            opened.append(exact)
            fd = original(path, flags, mode, dir_fd=dir_fd)
            descriptors[fd] = exact
            return fd
        with patch.object(os, 'open', side_effect=observe):
            yield opened

    def test_malformed_card_receipt_preserves_independent_qualification(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime, self.qualification_fixture(runtime) as qualification:
                flight = self.registry.get('fixture')
                owner = self.registry.directory.parent / 'tasks' / flight['card']
                owner.mkdir(mode=0o700, parents=True)
                launch = runtime.Launch('monitor', flight['card'], owner)
                launch.abandoned(None)
                binding_path = owner / runtime.LOCAL_LEDGER_BINDING
                original = runtime.read_record(binding_path)
                original['owner_identity']['device'] += 1
                original['ledger_identity']['device'] += 1
                runtime.write_record(binding_path, original)
                decision = {'schema': 1, 'authority': 'owner', 'reference': 'Fixture original reconciliation',
                            'flight': flight['flight'], 'repository': flight['repository'], 'candidate': self.head,
                            'owner': str(owner), 'original_binding_sha256': runtime.digest(original),
                            'observed_identity': runtime.local_ledger_identity(owner, owner / 'runtime-resources')}
                receipt = runtime.reconcile_local_ledger(owner, decision, task=flight['card'], checkouts={str(self.source)})
                damaged = Path(receipt['history'])
                retained = runtime.read_record(damaged)
                retained['decision'] = None
                runtime.write_record(damaged, retained)
                runtime.write_record(owner / 'status.json', {'task': flight['card'], 'candidate': self.head,
                    'freshness': {'published_at': '2026-01-01T00:00:00Z'}, 'verdict': 'Pending'})
                scratch, reports, plan = self.prepare_runtime_plan(qualification, 'card-partial')
                (scratch / 'retained-fixture-data').write_text('Preserve independent qualification scratch')
                saved = reports / 'runtime-cleanup.json'
                qualification.write_json(saved, self.qualification_receipt('card-partial', scratch))
                paths = [self.root, self.source, self.remote, self.registry.directory, owner, reports, scratch]
                def observe(pid):
                    self.assertEqual(pid, 19200, 'Unexpected process outside the recorded qualification plan')
                    return None
                with patch.object(audit, '_qualification_preview', side_effect=lambda reader, root, path, *identity:
                                  qualification.runtime_recovery(root, Path(path))):
                    report = self.assert_runtime_readonly(audit, runtime, paths, observe, lambda port: False)
                before = self.snapshot(paths)
                attempted = []
                original_open = os.open
                def deny_directory(path, *args, **kwargs):
                    attempted.append(('mkdir', path))
                    self.fail('Audit attempted report directory creation inside retained scratch')
                def guard_open(path, flags, mode=0o777, *, dir_fd=None):
                    if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                        attempted.append(('write-open', path))
                        self.fail('Audit attempted report file creation inside retained scratch')
                    return original_open(path, flags, mode, dir_fd=dir_fd)
                with patch.dict(os.environ, TMPDIR=str(scratch)), \
                     patch.object(os, 'mkdir', side_effect=deny_directory), \
                     patch.object(os, 'open', side_effect=guard_open):
                    with self.assertRaises(audit.AuditUnavailable):
                        audit.save_reports(report)
                self.assertEqual(attempted, [])
                self.assertEqual(self.snapshot(paths), before)
                self.assertIn(str(scratch), report['excluded_output_roots'])
                selected = self.runtime_flight(report)
                saved_card, = [row for row in selected['card_history'] if row.get('path') == str(owner)]
                self.assertEqual(saved_card['state'], 'recorded')
                self.assertEqual(saved_card['candidate'], self.head)
                history, = [row for row in saved_card['reconciliation_history'] if row.get('path') == str(damaged)]
                self.assertEqual(history['state'], 'unresolved')
                self.assertTrue(history['reason'])
                self.assertIn(str(damaged), json.dumps(selected['evidence_gaps']))
                attempt, = [row for row in selected['qualification'] if row.get('plan') == str(plan.path)]
                self.assertEqual(attempt['scratch_state'], 'present')
                self.assertIs(attempt['scratch_identity_match'], True)
                self.assertEqual(attempt['preview']['state'], 'observed')
                self.assertTrue(attempt['next_action'])
                self.assertIs(attempt['cleanup_authorized'], False)
                cleanup, = [row for row in attempt['cleanup_history'] if row.get('path') == str(saved)]
                self.assertIs(cleanup['recorded_clean'], False)

    def test_automatic_cleanup_history_requires_complete_outcome(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime, self.qualification_fixture(runtime) as qualification:
                scratch, reports, _ = self.prepare_runtime_plan(qualification, 'automatic-outcome')
                valid = reports / 'runtime-cleanup.json'
                incomplete = reports / 'runtime-recovery-incomplete.json'
                malformed = reports / 'runtime-recovery-malformed.json'
                missing_collection = reports / 'runtime-recovery-missing-workers.json'
                original = self.qualification_receipt('automatic-outcome', scratch,
                    workers=[{'scope': '1', 'state': 'terminal', 'record': {'exit_code': 17}}])
                qualification.write_json(valid, original)
                qualification.write_json(incomplete, {'schema': 1, 'attempt': 'automatic-outcome', 'scratch': str(scratch)})
                qualification.write_json(malformed, dict(original, clean='false'))
                partial = dict(original)
                partial.pop('workers')
                qualification.write_json(missing_collection, partial)
                def observe(pid):
                    self.assertEqual(pid, 19200, 'Unexpected process outside the recorded qualification plan')
                    return None
                with patch.object(audit, '_qualification_preview', side_effect=lambda reader, root, path, *identity:
                                  qualification.runtime_recovery(root, Path(path))):
                    report = self.assert_runtime_readonly(audit, runtime,
                        [self.root, self.source, self.remote, self.registry.directory, reports, scratch], observe, lambda port: False)
                selected = self.runtime_flight(report)
                attempt, = [row for row in selected['qualification'] if row.get('attempt') == 'automatic-outcome']
                self.assertEqual(attempt['preview']['state'], 'observed')
                self.assertEqual(attempt['scratch_state'], 'present')
                self.assertTrue(attempt['next_action'])
                self.assertIs(attempt['cleanup_authorized'], False)
                history = {row['path']: row for row in attempt['cleanup_history']}
                self.assertEqual(set(history), {str(valid), str(incomplete), str(malformed), str(missing_collection)})
                actual = history[str(valid)]
                self.assertEqual(actual['state'], 'recorded')
                self.assertIs(actual['recorded_clean'], False)
                self.assertTrue(actual['blockers'])
                self.assertEqual(actual['workers'][0]['recorded_exit_code'], 17)
                for path in (incomplete, malformed, missing_collection):
                    with self.subTest(receipt=path.name):
                        row = history[str(path)]
                        self.assertEqual(row['state'], 'unresolved')
                        self.assertNotIn('recorded_clean', row)
                        self.assertTrue(row['reason'])
                        self.assertIn(str(path), json.dumps(selected['evidence_gaps']))

    def test_historical_receipt_never_reads_replacement(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime, self.qualification_fixture(runtime) as qualification:
                replacement = self.runtime_generation(runtime, self.area / 'unrelated-current-owner',
                    'monitor', 'unrelated-current-card', 19201, checkout=self.source)
                outcome = replacement.path.with_suffix('.outcome')
                runtime.write_record(outcome, {'record_sha256': runtime.digest(replacement.record), 'state': 'verified_absent'})
                connection = replacement.path.parent / 'connection.json'
                runtime.write_record(connection, {'supervisor_pid': 19202, 'pid': 19203})
                embedded = self.runtime_generation(runtime, self.area / 'retained-embedded-owner',
                    'monitor', 'historic-card', 19204, checkout=self.source)
                reason = 'Runtime registration changed during inventory'
                resources = [
                    {'record': str(replacement.path), 'state': 'unresolved', 'reason': reason},
                    {'artifact': {'identity': str(replacement.path), 'runtime_sha256': runtime.digest(replacement.record),
                                  'runtime_kind': 'monitor'}, 'state': 'unresolved', 'reason': reason},
                    {'record': str(connection), 'pid': 19202, 'state': 'unresolved',
                     'reason': 'Legacy runtime has no verified creation-time generation; reconcile exact owner and scope'},
                    {'record': str(embedded.path), 'resource': embedded.record, 'state': 'unresolved', 'reason': reason}]
                scratch, reports, _ = self.prepare_runtime_plan(qualification, 'retained-current-replacement')
                automatic = reports / 'runtime-cleanup.json'
                qualification.write_json(automatic, self.qualification_receipt('retained-current-replacement', scratch, resources=resources))
                outside = self.area / 'explicit-retained-receipt'; outside.mkdir(mode=0o700)
                explicit = outside / 'runtime-cleanup.json'
                qualification.write_json(explicit, self.qualification_receipt('retained-explicit', scratch, resources=resources))
                paths = [self.root, self.source, self.remote, self.registry.directory, reports, scratch,
                         replacement.path.parent.parent, embedded.path.parent.parent, outside]
                calls = []
                def observe(pid):
                    calls.append(pid)
                    self.assertEqual(pid, 19200, 'historical evidence caused a fresh unrelated process observation')
                    return None
                with self.metadata_open_observations() as opened, \
                     patch.object(audit, '_qualification_preview', side_effect=lambda reader, root, path, *identity:
                                  qualification.runtime_recovery(root, Path(path))):
                    report = self.assert_runtime_readonly(audit, runtime, paths, observe, lambda port: False,
                                                        known_context=[explicit])
                self.assertEqual(calls, [19200], calls)
                reads = set(opened)
                self.assertIn(automatic, reads)
                self.assertIn(explicit, reads)
                self.assertFalse(reads & {replacement.path, outcome, connection, embedded.path}, reads)
                observations = [self.runtime_flight(report)['qualification'], report['runtime']['explicit_qualification']]
                for rows, receipt_path in zip(observations, (automatic, explicit)):
                    with self.subTest(receipt=str(receipt_path)):
                        history, = [entry for row in rows for entry in row.get('cleanup_history', [])
                                    if entry.get('path') == str(receipt_path)]
                        retained = history['scopes'][0]['resources']
                        self.assertEqual(len(retained), 4)
                        self.assertTrue(all(row['state'] == 'unresolved' and row['observation'] == 'historical'
                                            and row['observed_existence'] == 'unknown' for row in retained))
                        for row in retained[:3]:
                            self.assertIsNone(row.get('generation'))
                            self.assertNotIn('retained_outcome', row)
                        self.assertIsNone(retained[0].get('generation_sha256'))
                        self.assertIsNone(retained[0].get('pid'))
                        self.assertEqual(retained[3]['generation'], embedded.record['id'])
                        self.assertEqual(retained[3]['generation_sha256'], runtime.digest(embedded.record))

    def test_qualification_preview_rejects_replaced_scopes(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime, self.qualification_fixture(runtime) as qualification:
                valid, valid_reports, _ = self.prepare_runtime_plan(qualification, 'valid-scope')
                missing, missing_reports, _ = self.prepare_runtime_plan(qualification, 'missing-original')
                import shutil
                shutil.rmtree(missing)
                replacement, replacement_reports, _ = self.prepare_runtime_plan(qualification, 'replaced-scratch')
                original_scratch = self.area / 'original-retained-scratch'
                replacement.rename(original_scratch)
                replacement.mkdir(mode=0o700)
                replacement_resource = self.runtime_generation(runtime, replacement / '1' / 'other-owner',
                    'monitor', 'replacement-scratch-card', 19211, checkout=self.source)
                linked, linked_reports, _ = self.prepare_runtime_plan(qualification, 'linked-shard')
                original_shard = self.area / 'original-retained-shard'
                (linked / '1').rename(original_shard)
                unrelated = self.area / 'unrelated-shard'
                linked_resource = self.runtime_generation(runtime, unrelated / 'other-owner',
                    'monitor', 'unrelated-symlink-card', 19212, checkout=self.source)
                (linked / '1').symlink_to(unrelated, target_is_directory=True)
                identities = {19200: None, 19211: replacement_resource.record['process'],
                              19212: linked_resource.record['process']}
                observations, dispatches = [], []
                def observe(pid):
                    observations.append(pid)
                    return identities[pid]
                def preview(reader, root, reports, *identity):
                    dispatches.append(Path(reports))
                    return qualification.runtime_recovery(root, Path(reports))
                paths = [self.root, self.source, self.remote, self.registry.directory, valid, valid_reports,
                         missing_reports, replacement, replacement_reports, original_scratch,
                         linked, linked_reports, original_shard, unrelated]
                with patch.object(runtime, 'read_record', wraps=runtime.read_record) as opened, \
                     patch.object(audit, '_qualification_preview', side_effect=preview):
                    report = self.assert_runtime_readonly(audit, runtime, paths, observe, lambda port: False)
                self.assertEqual(set(dispatches), {valid_reports, missing_reports}, dispatches)
                self.assertTrue(observations and set(observations) == {19200}, observations)
                reads = {Path(call.args[0]) for call in opened.call_args_list}
                self.assertFalse(reads & {replacement_resource.path, linked_resource.path}, reads)
                attempts = {row['attempt']: row for row in self.runtime_flight(report)['qualification']}
                self.assertEqual(attempts['valid-scope']['preview']['state'], 'observed')
                self.assertEqual(attempts['missing-original']['scratch_state'], 'absent')
                for name in ('replaced-scratch', 'linked-shard'):
                    with self.subTest(attempt=name):
                        row = attempts[name]
                        self.assertEqual(row['ownership'], 'unverified')
                        self.assertEqual(row['state'], 'unresolved')
                        self.assertEqual(row['preview']['state'], 'unavailable')
                        self.assertIs(row['cleanup_authorized'], False)

    def test_runtime_named_owner_context_compatibility(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime:
                owner = {'schema': 1, 'authority': 'owner', 'flight': 'fixture',
                         'kind': 'explicit-post-setup-owner-retention', 'source': 'Fixture owner decision',
                         'reason': 'Retain exact source and ref', 'responsible': 'Flight owner',
                         'next_action': 'Owner later verifies separate disposal authority',
                         'retained_artifacts': [
                             {'id': 'held-source', 'kind': 'worktree', 'identity': str(self.source),
                              'management': 'native', 'expected_source_head': self.head},
                             {'id': 'held-ref', 'kind': 'local_branch', 'identity': 'refs/heads/' + self.topic,
                              'expected_oid': self.head}],
                         'deletion_authority': 'Withdraw remaining future cleanup authority',
                         'represents_setup_retention_approval': False,
                         'automatic_protocol_closed_status_claimed': False}
                context_dir = self.area / 'owner-context'; context_dir.mkdir(mode=0o700)
                native_dir = self.area / 'native-context'; native_dir.mkdir(mode=0o700)
                scratch = self.area / 'fc-q-native-context'
                receipt = native_dir / 'runtime-cleanup.json'
                runtime.write_record(receipt, self.qualification_receipt('native-context', scratch))
                projections = []
                for name in ('owner-decision.json', 'runtime-recovery-owner.json', 'runtime-cleanup.json'):
                    with self.subTest(filename=name):
                        decision = context_dir / name
                        runtime.write_record(decision, owner)
                        self.assertEqual(decision.read_bytes(), (context_dir / 'owner-decision.json').read_bytes())
                        report = self.assert_runtime_readonly(audit, runtime,
                            [self.root, self.source, self.remote, self.registry.directory, context_dir, native_dir],
                            {}, lambda port: False, known_context=[decision, receipt])
                        selected, = [item for item in report['coverage']['explicit_context'] if item.get('path') == str(decision)]
                        self.assertEqual(selected['qualification'], 'qualified')
                        self.assertEqual(selected['recorded_semantics']['deletion_authority'], owner['deletion_authority'])
                        native, = report['runtime']['explicit_qualification']
                        self.assertEqual(native['ownership'], 'unverified')
                        self.assertIs(native['cleanup_authorized'], False)
                        self.assertIn(str(receipt), json.dumps(native['cleanup_history']))
                        targets = [item for item in report['artifacts'] if
                                   item['kind'] == 'worktree' and item['identity'].get('path') == str(self.source) or
                                   item['kind'] == 'local_branch' and item['identity'].get('ref') == 'refs/heads/' + self.topic]
                        self.assertEqual(len(targets), 2)
                        projection = []
                        for target in targets:
                            self.assertEqual(target['recommendation_details']['category'], 'retain_explicit_purpose')
                            self.assertEqual({item['kind'] for item in target['dependencies']}, {'owner_retention'})
                            projection.append((target['kind'], target['recommendation_details']['category'],
                                [{key: value for key, value in item.items() if key != 'source'} for item in target['dependencies']]))
                        projections.append(projection)
                self.assertEqual(projections[0], projections[1])
                self.assertEqual(projections[0], projections[2])

    def test_explicit_qualification_receipt_scope(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime, self.qualification_fixture(runtime) as qualification:
                scratch, reports, plan = self.prepare_runtime_plan(qualification, 'siblings', output=self.area / 'explicit-sibling-reports')
                selected = reports / 'runtime-cleanup.json'
                unrelated = reports / 'runtime-recovery-other.json'
                missing = reports / 'runtime-recovery-missing.json'
                qualification.write_json(selected, self.qualification_receipt('siblings', scratch,
                    workers=[{'scope': '1', 'state': 'terminal', 'record': {'exit_code': 31}}]))
                qualification.write_json(unrelated, self.qualification_receipt('siblings', scratch,
                    workers=[{'scope': '2', 'state': 'terminal', 'record': {'exit_code': 73}}]))
                empty = self.associations.Registry(self.area / 'unavailable-registry')
                paths = [self.root, self.source, self.remote, empty.directory, scratch, reports]
                for supplied in (selected, missing):
                    with self.subTest(receipt=str(supplied)), \
                         self.metadata_open_observations() as opened, \
                         patch.object(audit, '_qualification_preview', side_effect=AssertionError('Unowned preview dispatched')):
                        report = self.assert_runtime_readonly(audit, runtime, paths, {}, lambda port: False,
                                                             registry=empty, known_context=[supplied])
                        reads = set(opened)
                        self.assertFalse(reads & {plan.path, unrelated}, reads)
                        text = json.dumps(report)
                        self.assertNotIn(str(unrelated), text)
                        if supplied == selected:
                            rows = report['runtime']['explicit_qualification']
                            self.assertEqual(len(rows), 1)
                            history, = rows[0]['cleanup_history']
                            self.assertEqual(history['path'], str(selected))
                            worker, = history['workers']
                            self.assertEqual(worker['recorded_exit_code'], 31)
                            self.assertIs(rows[0]['cleanup_authorized'], False)
                        else:
                            self.assertNotIn(selected, reads)
                            self.assertNotIn(str(selected), text)
                            self.assertIn(str(missing), text)
                            uncertainty = json.dumps({'runtime': report['runtime']['evidence_gaps'],
                                                      'coverage': report['coverage']['explicit_context']}).lower()
                            self.assertTrue('missing' in uncertainty or 'unavailable' in uncertainty, uncertainty)
                self.assertFalse(empty.directory.exists())

    def test_reused_card_snapshot_is_ambiguous(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime:
                active = self.registry.get('fixture')
                retired = self.record(self.source, flight='retired-same-card')
                retired.update(card=active['card'], issues=[83], pull_requests=[],
                               lifecycle={'state': 'closed', 'disposition': 'Fixture closed original'})
                retired['checkout'].update(path=str(self.area / 'original-gone'), branch='old-original', commit=self.base)
                self.registry.save(retired, expected_revision=self.registry.read()['revision'])
                owner = self.registry.directory.parent / 'tasks' / active['card']
                owner.mkdir(mode=0o700, parents=True)
                launch = runtime.Launch('monitor', active['card'], owner)
                launch.abandoned(None)
                binding_path = owner / runtime.LOCAL_LEDGER_BINDING
                original = runtime.read_record(binding_path)
                original['owner_identity']['device'] += 1
                original['ledger_identity']['device'] += 1
                runtime.write_record(binding_path, original)
                decision = {'schema': 1, 'authority': 'owner', 'reference': 'Fixture original historical reconciliation',
                            'flight': retired['flight'], 'repository': retired['repository'], 'candidate': self.base,
                            'owner': str(owner), 'original_binding_sha256': runtime.digest(original),
                            'observed_identity': runtime.local_ledger_identity(owner, owner / 'runtime-resources')}
                receipt = runtime.reconcile_local_ledger(owner, decision, task=active['card'], checkouts={retired['checkout']['path']})
                runtime.write_record(owner / 'status.json', {'task': active['card'], 'candidate': self.head,
                    'freshness': {'published_at': '2026-01-01T00:00:00Z'}, 'stages': {'Final Verdict': 'completed'},
                    'verdict': 'APPROVE', 'verdict_candidate': self.head})
                self.assertNotEqual(self.base, self.head)
                report = self.assert_runtime_readonly(audit, runtime,
                    [self.root, self.source, self.remote, self.registry.directory, owner], {}, lambda port: False)
                closed = self.runtime_flight(report, retired['flight'])
                snapshot, = [row for row in closed['card_history'] if row.get('path') == str(owner)]
                self.assertEqual(snapshot['ownership'], 'unverified')
                self.assertNotEqual(snapshot.get('candidate'), self.head)
                self.assertNotEqual(snapshot.get('recorded_verdict'), 'APPROVE')
                self.assertNotEqual(snapshot.get('verdict_candidate'), self.head)
                self.assertIn('ambig', json.dumps(closed).lower())
                retained, = [row for row in snapshot['reconciliation_history'] if row.get('path') == receipt['history']]
                self.assertEqual(retained['state'], 'recorded')
                self.assertEqual(retained['candidate'], self.base)
                self.assertEqual(retained['original_binding_sha256'], receipt['original_binding_sha256'])

    def test_card_snapshot_ambiguous_across_explicit_registry_clones(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime:
                active = self.registry.get('fixture')
                other = self.record(self.source, flight='foreign-card')
                other.update(card=active['card'], issues=[84], pull_requests=[],
                             repository={'id': 'other/repo', 'git_common_dir': str(self.area / 'other-clone' / '.git')},
                             lifecycle={'state': 'closed', 'disposition': 'Fixture foreign history'})
                other['checkout'].update(path=str(self.area / 'other-clone'), branch='other-topic')
                self.registry.save(other, expected_revision=self.registry.read()['revision'])
                owner = self.registry.directory.parent / 'tasks' / active['card']
                ambiguous = self.runtime_generation(runtime, owner, 'monitor', active['card'], 19250)
                runtime.write_record(owner / 'status.json', {'task': active['card'], 'candidate': self.head,
                    'verdict': 'APPROVE', 'verdict_candidate': self.head})
                report = self.assert_runtime_readonly(audit, runtime,
                    [self.root, self.source, self.remote, self.registry.directory, owner],
                    lambda pid: ambiguous.record['process'] if pid == 19250 else None, lambda port: False)
                selected = self.runtime_flight(report)
                snapshot, = [row for row in selected['card_history'] if row.get('path') == str(owner)]
                self.assertEqual(snapshot['ownership'], 'unverified')
                self.assertIsNone(snapshot.get('candidate'))
                self.assertIsNone(snapshot.get('recorded_verdict'))
                resource, = [row for row in selected['resources'] if row.get('generation') == ambiguous.record['id']]
                self.assertEqual(resource['ownership'], 'unverified')
                self.assertEqual(resource['state'], 'running')
                self.assertEqual(resource['observed_existence'], 'present')
                self.assertIs(resource['cleanup_authorized'], False)

    def test_explicit_qualification_partial_batch(self):
        import hashlib
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime:
                reports = self.area / 'mixed-explicit-receipts'
                reports.mkdir(mode=0o700)
                scratch = self.area / 'fc-q-mixed-explicit'
                scratch.mkdir(mode=0o700)
                current = self.runtime_generation(runtime, self.area / 'unrelated-mixed-owner',
                    'monitor', 'unrelated-mixed-card', 19300, checkout=self.source)
                resource = {'record': str(current.path), 'state': 'unresolved',
                            'reason': 'Runtime registration changed during inventory'}
                first = reports / 'runtime-recovery-first.json'
                malformed = reports / 'runtime-recovery-malformed.json'
                last = reports / 'runtime-recovery-last.json'
                sibling = reports / 'runtime-recovery-unprovided.json'
                for path, attempt, workers in (
                    (first, 'first-retained', [{'scope': '1', 'state': 'terminal', 'record': {'exit_code': 31}}]),
                    (malformed, 'malformed-retained', [None]),
                    (last, 'last-retained', [{'scope': '2', 'state': 'terminal', 'record': {'exit_code': 73}}]),
                    (sibling, 'unprovided-retained', [{'scope': 'c', 'state': 'terminal', 'record': {'exit_code': 99}}]),
                ):
                    runtime.write_record(path, self.qualification_receipt(attempt, scratch, resources=[resource], workers=workers))
                expected = {str(path): (hashlib.sha256(path.read_bytes()).hexdigest(), code)
                            for path, code in ((first, 31), (last, 73))}
                empty = self.associations.Registry(self.area / 'absent-mixed-registry')
                def observe(pid):
                    self.fail('Explicit historical batch attempted a current process observation: ' + str(pid))
                with self.metadata_open_observations() as opened, \
                     patch.object(audit, '_qualification_preview', side_effect=AssertionError('Unowned preview dispatched')):
                    report = self.assert_runtime_readonly(audit, runtime,
                        [self.root, self.source, self.remote, empty.directory, reports, scratch, current.path.parent.parent],
                        observe, lambda port: self.fail('Unexpected current endpoint observation'), registry=empty,
                        known_context=[first, malformed, last])
                self.assertTrue({first, malformed, last} <= set(opened))
                self.assertFalse(set(opened) & {sibling, current.path})
                self.assertNotIn(str(sibling), json.dumps(report))
                self.assertFalse(empty.directory.exists())
                rows = report['runtime']['explicit_qualification']
                history = {entry['path']: entry for row in rows for entry in row.get('cleanup_history', [])
                           if entry.get('state') == 'recorded'}
                self.assertEqual(set(history), set(expected), rows)
                for path, (digest, code) in expected.items():
                    with self.subTest(receipt=path):
                        self.assertEqual(history[path]['receipt_sha256'], digest)
                        worker, = history[path]['workers']
                        self.assertEqual(worker['recorded_exit_code'], code)
                        self.assertEqual(worker['observation'], 'historical')
                sources = {entry['path']: entry for entry in report['coverage']['explicit_context']}
                self.assertEqual(sources[str(first)]['qualification'], 'qualified')
                self.assertEqual(sources[str(last)]['qualification'], 'qualified')
                self.assertEqual(sources[str(malformed)]['qualification'], 'unqualified')
                self.assertTrue(sources[str(malformed)].get('limit'))
                self.assertTrue(any(str(malformed) in gap for gap in report['runtime']['evidence_gaps']))
                self.assertTrue(all(row['cleanup_authorized'] is False for row in rows))

    def test_automatic_scratch_exclusion_without_observations(self):
        import tempfile
        # Match comprehensive qualification's nested disposable source clone;
        # its enclosing scratch name alone cannot establish a subject resource.
        with tempfile.TemporaryDirectory(prefix='fc-q-enclosing-audit-fixture-') as enclosing, \
             patch.object(tempfile, 'tempdir', enclosing), self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime, self.qualification_fixture(runtime) as qualification:
                scratch, reports, plan = self.prepare_runtime_plan(qualification, 'automatic-protected-scratch')
                (scratch / 'retained-fixture-data').write_text('Preserve original scratch data')
                safe = self.area / 'safe-report-parent'
                safe.mkdir(mode=0o700)
                paths = [self.root, self.source, self.remote, self.registry.directory, reports, scratch]
                def observe(pid):
                    self.fail('Metadata-only qualification attempted a process observation: ' + str(pid))
                for mode in ('helper-unavailable', 'runtime-budget-exhausted', 'metadata-budget-exhausted'):
                    with self.subTest(mode=mode), contextlib.ExitStack() as stack:
                        if mode == 'helper-unavailable':
                            stack.enter_context(patch.object(self.life, '_runtime_module', side_effect=ImportError('fixture helper unavailable')))
                        else:
                            stack.enter_context(patch.object(audit, 'RUNTIME_AUDIT_SECONDS', 0))
                        if mode == 'metadata-budget-exhausted':
                            stack.enter_context(patch.object(audit, 'QUALIFICATION_METADATA_SECONDS', 0, create=True))
                        stack.enter_context(patch.object(audit, '_runtime_inventory', side_effect=AssertionError('Unverified inventory dispatched')))
                        stack.enter_context(patch.object(audit, '_qualification_preview', side_effect=AssertionError('Unverified preview dispatched')))
                        report = self.assert_runtime_readonly(audit, runtime, paths, observe,
                            lambda port: self.fail('Unexpected endpoint observation'))
                        before = self.snapshot(paths)
                        attempted = []
                        original_open = os.open
                        def deny_directory(path, *args, **kwargs):
                            attempted.append(('mkdir', path))
                            self.fail('Audit attempted report directory creation inside retained scratch')
                        def guard_open(path, flags, mode=0o777, *, dir_fd=None):
                            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                                attempted.append(('write-open', path))
                                self.fail('Audit attempted report file creation inside retained scratch')
                            return original_open(path, flags, mode, dir_fd=dir_fd)
                        with patch.dict(os.environ, TMPDIR=str(scratch / '1')), \
                             patch.object(os, 'mkdir', side_effect=deny_directory), \
                             patch.object(os, 'open', side_effect=guard_open):
                            with self.assertRaises(audit.AuditUnavailable):
                                audit.save_reports(report)
                        self.assertEqual(attempted, [])
                        self.assertEqual(self.snapshot(paths), before)
                        selected = self.runtime_flight(report)
                        gaps = json.dumps(report['runtime']).lower()
                        if mode == 'metadata-budget-exhausted':
                            self.assertIn('qualification metadata deadline exhausted', gaps)
                            self.assertEqual(report['runtime']['qualification_metadata']['state'], 'partial')
                        else:
                            self.assertIn(str(scratch), report['excluded_output_roots'])
                            attempt, = [row for row in selected['qualification'] if row.get('plan') == str(plan.path)]
                            self.assertEqual(attempt['scratch_state'], 'present')
                            self.assertIs(attempt['scratch_identity_match'], True)
                            self.assertEqual(attempt['preview']['state'], 'unavailable')
                            self.assertIs(attempt['cleanup_authorized'], False)
                            self.assertTrue(attempt['next_action'])
                            self.assertIn('helper unavailable' if mode == 'helper-unavailable' else 'deadline exhausted', gaps)
                        with patch.dict(os.environ, TMPDIR=str(safe)):
                            audit.save_reports(report)
                        for name in ('html', 'json'):
                            self.assertTrue(Path(report['report_files'][name]).is_file())
                        self.assertEqual(self.snapshot(paths), before)

    def test_explicit_scratch_exclusion_without_observations(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime:
                reports = self.area / 'explicit-protected-receipt'
                reports.mkdir(mode=0o700)
                scratch = self.area / 'fc-q-explicit-protected-scratch'
                scratch.mkdir(mode=0o700)
                (scratch / 'retained-fixture-data').write_text('Preserve original scratch data')
                receipt = reports / 'runtime-cleanup.json'
                runtime.write_record(receipt, self.qualification_receipt('protected-scratch', scratch))
                empty = self.associations.Registry(self.area / 'absent-scratch-registry')
                paths = [self.root, self.source, self.remote, empty.directory, reports, scratch]
                def observe(pid):
                    self.fail('Explicit scope metadata attempted a current process observation: ' + str(pid))
                for mode in ('helper-unavailable', 'budget-exhausted'):
                    with self.subTest(mode=mode):
                        unavailable = (patch.object(self.life, '_runtime_module', side_effect=ImportError('fixture helper unavailable'))
                                       if mode == 'helper-unavailable' else patch.object(audit, 'RUNTIME_AUDIT_SECONDS', 0))
                        with unavailable, patch.object(audit, '_qualification_preview', side_effect=AssertionError('Unowned preview dispatched')):
                            report = self.assert_runtime_readonly(audit, runtime, paths, observe,
                                lambda port: self.fail('Unexpected current endpoint observation'), registry=empty,
                                known_context=[receipt])
                        before = self.snapshot(paths)
                        attempts = []
                        original_open = os.open
                        def deny_directory(path, *args, **kwargs):
                            attempts.append(('mkdir', path))
                            self.fail('Audit attempted private output directory creation inside retained scratch')
                        def guard_open(path, flags, mode=0o777, *, dir_fd=None):
                            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                                attempts.append(('write-open', path))
                                self.fail('Audit attempted private output file creation inside retained scratch')
                            return original_open(path, flags, mode, dir_fd=dir_fd)
                        with patch.dict(os.environ, TMPDIR=str(scratch)), \
                             patch.object(os, 'mkdir', side_effect=deny_directory), \
                             patch.object(os, 'open', side_effect=guard_open):
                            with self.assertRaises(audit.AuditUnavailable):
                                audit.save_reports(report)
                        self.assertEqual(attempts, [])
                        self.assertEqual(self.snapshot(paths), before)
                        self.assertIn(str(scratch), report['excluded_output_roots'])
                        self.assertFalse(empty.directory.exists())
                        gaps = json.dumps(report['runtime']['evidence_gaps']).lower()
                        self.assertIn('helper unavailable' if mode == 'helper-unavailable' else 'deadline exhausted', gaps)

    def test_explicit_incomplete_scratch_exclusion(self):
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime:
                reports = self.area / 'independent-explicit-receipts'
                reports.mkdir(mode=0o700)
                scratch = self.area / 'fc-q-explicit-incomplete'
                scratch.mkdir(mode=0o700)
                child = scratch / 'retained-child'
                child.mkdir(mode=0o700)
                (child / 'data').write_text('Preserve original scratch data')
                safe = self.area / 'safe-explicit-report-parent'
                safe.mkdir(mode=0o700)
                valid_scratch = self.area / 'fc-q-explicit-valid'
                valid_scratch.mkdir(mode=0o700)
                valid = reports / 'valid-cleanup.json'
                runtime.write_record(valid, self.qualification_receipt('valid-retained', valid_scratch))
                missing_workers = reports / 'missing-workers.json'
                data = self.qualification_receipt('missing-workers', scratch)
                del data['workers']
                runtime.write_record(missing_workers, data)
                invalid_clean = reports / 'invalid-clean.json'
                data = self.qualification_receipt('invalid-clean', scratch)
                data['clean'] = 'unknown'
                runtime.write_record(invalid_clean, data)
                oversized = reports / 'oversized-cleanup.json'
                data = self.qualification_receipt('oversized', scratch)
                data['blockers'] = ['x' * (1024 * 1024)]
                runtime.write_record(oversized, data)
                unavailable = reports / 'unavailable-cleanup.json'
                paths = [self.root, self.source, self.remote, self.registry.directory, reports, scratch, valid_scratch]

                def observe(pid):
                    self.fail('Explicit historical evidence attempted a current process observation: ' + str(pid))

                def audit_inputs(inputs):
                    with patch.object(audit, '_qualification_preview', side_effect=AssertionError('Unowned preview dispatched')):
                        return self.assert_runtime_readonly(audit, runtime, paths, observe,
                            lambda port: self.fail('Unexpected current endpoint observation'), known_context=inputs)

                control = audit_inputs([valid])
                self.assertEqual(control['runtime']['qualification_metadata']['state'], 'observed')
                self.assertNotIn(str(scratch), control['excluded_output_roots'])
                for receipt in (missing_workers, invalid_clean, oversized, unavailable):
                    with self.subTest(receipt=receipt.name):
                        report = audit_inputs([receipt, valid])
                        before = self.snapshot(paths)
                        attempts = []
                        original_open = os.open

                        def deny_directory(path, *args, **kwargs):
                            attempts.append(('mkdir', path))
                            self.fail('Audit attempted output directory creation inside retained scratch')

                        def guard_open(path, flags, mode=0o777, *, dir_fd=None):
                            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                                attempts.append(('write-open', path))
                                self.fail('Audit attempted output file creation inside retained scratch')
                            return original_open(path, flags, mode, dir_fd=dir_fd)

                        with patch.dict(os.environ, TMPDIR=str(child)), \
                             patch.object(os, 'mkdir', side_effect=deny_directory), \
                             patch.object(os, 'open', side_effect=guard_open):
                            with self.assertRaises(audit.AuditUnavailable):
                                audit.save_reports(report)
                        self.assertEqual(attempts, [])
                        sources = {entry['path']: entry for entry in report['coverage']['explicit_context']}
                        self.assertEqual(sources[str(receipt)]['qualification'], 'unqualified')
                        self.assertTrue(sources[str(receipt)].get('limit'))
                        history = {entry['path'] for row in report['runtime']['explicit_qualification']
                                   for entry in row.get('cleanup_history', []) if entry.get('state') == 'recorded'}
                        self.assertEqual(history, {str(valid)})
                        self.assertEqual(report['runtime']['qualification_metadata']['state'], 'partial')
                        self.assertTrue(any(str(receipt) in gap for gap in report['runtime']['evidence_gaps']))
                        with patch.dict(os.environ, TMPDIR=str(safe)):
                            audit.save_reports(report)
                        for name in ('html', 'json'):
                            self.assertTrue(Path(report['report_files'][name]).is_file())
                        self.assertEqual(self.snapshot(paths), before)

    def test_explicit_invalid_scratch_keeps_private_reports_available(self):
        import hashlib
        import stat
        with self.world(grant=False):
            audit = self.feature('repository_audit')
            with self.runtime_fixture(audit) as runtime:
                receipts = self.area / 'explicit-invalid-scratch-receipts'
                receipts.mkdir(mode=0o700)
                safe_parent = self.area / 'private-report-output'
                safe_parent.mkdir(mode=0o700)
                scratch = self.area / 'fc-q-valid-retained-scratch'
                scratch.mkdir(mode=0o700)
                (scratch / 'retained-data').write_text('Keep the fixture scratch private and unchanged')
                invalid = receipts / 'runtime-recovery-invalid.json'
                valid = receipts / 'runtime-recovery-valid.json'
                damaged = self.qualification_receipt('invalid-scratch', scratch)
                damaged['scratch'] = str(self.area / 'fc-q-invalid-scratch') + '\x00suffix'
                runtime.write_record(invalid, damaged)
                runtime.write_record(valid, self.qualification_receipt('valid-scratch', scratch,
                    workers=[{'scope': '1', 'state': 'terminal', 'record': {'exit_code': 41}}]))
                self.assertIn('\x00', json.loads(invalid.read_text())['scratch'])
                digest = hashlib.sha256(valid.read_bytes()).hexdigest()
                empty = self.associations.Registry(self.area / 'absent-invalid-scratch-registry')
                paths = [self.root, self.source, self.remote, empty.directory, receipts, scratch]
                with patch.object(audit, '_qualification_preview', side_effect=AssertionError('Unowned preview dispatched')):
                    report = self.assert_runtime_readonly(audit, runtime, paths,
                        lambda pid: self.fail('Unexpected current process observation'),
                        lambda port: self.fail('Unexpected current endpoint observation'), registry=empty,
                        known_context=[invalid, valid])
                before = self.snapshot(paths)
                # Exercise the real publication consumer before asserting the
                # model's invalid-path diagnostic; an invalid exclusion root
                # must not prevent either independently useful report format.
                with patch.dict(os.environ, TMPDIR=str(safe_parent)):
                    audit.save_reports(report)
                outputs = {kind: Path(path) for kind, path in report['report_files'].items()}
                self.assertEqual(set(outputs), {'html', 'json'})
                for path in outputs.values():
                    self.assertEqual(path.parent.parent, safe_parent)
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                    self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                saved = json.loads(outputs['json'].read_text())
                self.assertEqual(saved['runtime'], report['runtime'])
                history, = [entry for row in saved['runtime']['explicit_qualification']
                            for entry in row.get('cleanup_history', []) if entry.get('state') == 'recorded']
                self.assertEqual(history['path'], str(valid))
                self.assertEqual(history['receipt_sha256'], digest)
                worker, = history['workers']
                self.assertEqual(worker['recorded_exit_code'], 41)
                self.assertEqual(worker['observation'], 'historical')
                html = outputs['html'].read_text()
                self.assertIn(str(valid), html)
                self.assertIn(digest, html)
                sources = {entry['path']: entry for entry in saved['coverage']['explicit_context']}
                self.assertEqual(sources[str(valid)]['qualification'], 'qualified')
                self.assertEqual(sources[str(invalid)]['qualification'], 'unqualified')
                limitation = sources[str(invalid)].get('limit', '').lower()
                self.assertIn('path', limitation)
                self.assertIn('invalid', limitation)
                self.assertTrue(any(str(invalid) in gap for gap in saved['runtime']['evidence_gaps']))
                self.assertFalse(any('\x00' in root for root in saved['excluded_output_roots']))
                self.assertIn(str(scratch), saved['excluded_output_roots'])
                original_open = os.open
                def guard_open(path, flags, mode=0o777, *, dir_fd=None):
                    if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                        self.fail('Audit attempted an output write inside the valid retained scratch')
                    return original_open(path, flags, mode, dir_fd=dir_fd)
                with patch.dict(os.environ, TMPDIR=str(scratch)), \
                     patch.object(os, 'mkdir', side_effect=AssertionError('Audit attempted output directory creation')), \
                     patch.object(os, 'open', side_effect=guard_open):
                    with self.assertRaises(audit.AuditUnavailable):
                        audit.save_reports(report)
                self.assertEqual(self.snapshot(paths), before)
                self.assertFalse(empty.directory.exists())
