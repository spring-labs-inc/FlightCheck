"""Native baseline for the historical exact PR merge discrepancy."""
import unittest

from lifecycle_cases import LifecycleCases


class HistoricalMergeTests(LifecycleCases, unittest.TestCase):
    def observe_integration(self, merge, target=None):
        delivery = {"repository": "fixture/repo", "merged": True, "source_base": self.base,
                    "head": self.head, "merge_commit": merge, "target": "trunk",
                    "head_ref": "refs/heads/reviewed-topic", "pull_request": 231}
        return self.life.integration_status(
            self.root, self.head, "trunk", delivery=delivery,
            remote_observation={"available": True, "target_tip": target or merge},
        )

    def historical_merge(self, inherited_conflict=True):
        self.prepare_base()
        if inherited_conflict:
            (self.root / "release-docs.md").write_text("inherited upstream documentation\n")
            self.git(self.root, "add", "release-docs.md")
            self.git(self.root, "commit", "-qm", "Unrelated upstream change before review")
        self.reviewed_base = self.git(self.root, "rev-parse", "HEAD")
        worker = self.area / "reviewed-topic"
        self.git(self.root, "worktree", "add", "-b", "reviewed-topic", str(worker), self.reviewed_base)
        (worker / "issue-owned.txt").write_text("reviewed source\n")
        (worker / "obsolete.txt").unlink()
        self.git(worker, "add", "-A")
        self.git(worker, "commit", "-qm", "Issue-only source and reviewed deletion")
        self.head = self.git(worker, "rev-parse", "HEAD")
        if inherited_conflict:
            (self.root / "release-docs.md").write_text("independent protected target documentation update\n")
            self.git(self.root, "add", "release-docs.md")
            self.git(self.root, "commit", "-qm", "Unrelated protected target update after review")
        else:
            self.commit(self.root, "unrelated-target.txt")
        self.first_parent = self.git(self.root, "rev-parse", "HEAD")
        self.git(self.root, "merge", "--no-ff", "--no-edit", "reviewed-topic")
        return self.git(self.root, "rev-parse", "HEAD")

    def test_inherited_change_outside_reviewed_delta(self):
        with self.fixture():
            self.life = self.feature("flight_lifecycle")
            merge = self.historical_merge()
            self.commit(self.root, "later-unrelated-target.txt")
            descendant = self.git(self.root, "rev-parse", "HEAD")
            for target in (merge, descendant):
                with self.subTest(target=target):
                    report = self.observe_integration(merge, target)
                    self.assertEqual(report["source_base"], self.base)
                    self.assertTrue(report["verified"], report)
                    self.assertEqual(report["reviewed_source_base"], self.reviewed_base)
                    self.assertEqual([row["path"] for row in report["changed_paths"]], ["issue-owned.txt", "obsolete.txt"])
                    self.assertEqual(report["merge_commit"], merge)

    def test_issue_owned_bytes_changed_at_exact_merge(self):
        with self.fixture():
            self.life = self.feature("flight_lifecycle")
            merge = self.historical_merge()
            (self.root / "issue-owned.txt").write_text("changed source bytes\n")
            self.git(self.root, "add", "issue-owned.txt")
            self.git(self.root, "commit", "--amend", "--no-edit")
            bad_merge = self.git(self.root, "rev-parse", "HEAD")
            self.assertNotEqual(merge, bad_merge)
            report = self.observe_integration(bad_merge)
            self.assertFalse(report["verified"], report)
            self.assertIn("Source bytes/mode/deletion not preserved at integration: issue-owned.txt", report["blockers"])

    def test_historical_delta_before_independent_target_change(self):
        with self.fixture():
            self.life = self.feature("flight_lifecycle")
            merge = self.historical_merge(inherited_conflict=False)
            before = self.observe_integration(merge)
            self.assertTrue(before["verified"], before)
            (self.root / "issue-owned.txt").write_text("legitimate later target edit\n")
            self.git(self.root, "add", "issue-owned.txt")
            self.git(self.root, "commit", "-qm", "Later approved source change")
            descendant = self.git(self.root, "rev-parse", "HEAD")
            after = self.observe_integration(merge, descendant)
            self.assertTrue(after["verified"], after)
            self.assertEqual(before["changed_paths"], after["changed_paths"])
            self.assertEqual(after["merge_commit"], merge)

        from test_landing_cleanup import LandingCleanupTests
        for conflict in (False, True):
            with self.subTest(ordinary_conflict=conflict):
                fixture = LandingCleanupTests(methodName="test_integration")
                self.addCleanup(fixture.doCleanups)
                with fixture.landing_world():
                    fixture.record_landing(fixture.decision(cleanup=False))
                    fixture.prepare()
                    fixture.integrate(publish_target=not conflict)
                    if conflict:
                        (fixture.root / "descendant.txt").write_text("incorrect bytes at merge\n")
                        fixture.git(fixture.root, "add", "descendant.txt")
                        fixture.git(fixture.root, "commit", "--amend", "--no-edit")
                        fixture.merge = fixture.git(fixture.root, "rev-parse", "HEAD")
                        fixture.provider_pr(merged=True)
                        fixture.publish_target()
                        blocked = fixture.finish()
                        self.assertFalse(blocked["complete"], blocked)
                        self.assertIn("Source bytes/mode/deletion not preserved at integration: descendant.txt", blocked["blockers"])
                        record = fixture.registry.get("fixture")
                        self.assertNotIn("verified_delivery", record["landing"])
                        self.assertEqual(record["cleanup"]["operations"], [])
                        self.assertTrue(fixture.source.is_dir())
                    else:
                        pending = fixture.finish()
                        self.assertTrue(pending["integration"]["verified"], pending)
                        frozen = fixture.registry.get("fixture")["landing"]["verified_delivery"]
                        (fixture.root / "descendant.txt").write_text("legitimate later approved edit\n")
                        fixture.git(fixture.root, "add", "descendant.txt")
                        fixture.git(fixture.root, "commit", "-qm", "Legitimate later protected target change")
                        fixture.publish_target()
                        pending = fixture.finish()
                        self.assertTrue(pending["integration"]["verified"], pending)
                        self.assertEqual(fixture.registry.get("fixture")["landing"]["verified_delivery"], frozen)
                        self.assertTrue(fixture.source.is_dir())

    def test_required_paths_changed_deleted_or_replaced(self):
        for mutation in ("bytes", "mode", "delete", "equal-count", "retained-deletion"):
            with self.subTest(mutation=mutation), self.fixture():
                self.life = self.feature("flight_lifecycle")
                good_merge = self.historical_merge(inherited_conflict=False)
                intact = self.observe_integration(good_merge)
                self.assertTrue(intact["verified"], intact)
                path = self.root / "issue-owned.txt"
                affected = "issue-owned.txt"
                if mutation == "bytes":
                    path.write_text("source replaced\n")
                elif mutation == "mode":
                    path.chmod(0o755)
                elif mutation == "retained-deletion":
                    affected = "obsolete.txt"
                    self.git(self.root, "checkout", self.base, "--", affected)
                else:
                    path.unlink()
                    if mutation == "equal-count":
                        (self.root / "unrelated-substitution.txt").write_text("same count but wrong path\n")
                self.git(self.root, "add", "-A")
                self.git(self.root, "commit", "--amend", "--no-edit")
                bad_merge = self.git(self.root, "rev-parse", "HEAD")
                self.assertNotEqual(good_merge, bad_merge)
                self.git(self.root, "checkout", good_merge, "--", "issue-owned.txt")
                if (self.root / "obsolete.txt").exists():
                    (self.root / "obsolete.txt").unlink()
                if (self.root / "unrelated-substitution.txt").exists():
                    (self.root / "unrelated-substitution.txt").unlink()
                self.git(self.root, "add", "-A")
                self.git(self.root, "commit", "-qm", "Later target edit restores correct tree")
                restored = self.git(self.root, "rev-parse", "HEAD")
                self.assertEqual(self.git(self.root, "rev-parse", good_merge + "^{tree}"),
                                 self.git(self.root, "rev-parse", restored + "^{tree}"))
                for target in (bad_merge, restored):
                    report = self.observe_integration(bad_merge, target)
                    self.assertFalse(report["verified"], report)
                    self.assertEqual(report["blockers"], ["Source bytes/mode/deletion not preserved at integration: " + affected])
                    self.assertEqual(report["merge_commit"], bad_merge)

    def test_valid_historical_merge_survives_later_target_work(self):
        with self.fixture():
            self.life = self.feature("flight_lifecycle")
            merge = self.historical_merge()
            (self.root / "issue-owned.txt").write_text("legitimate later target change\n")
            self.git(self.root, "add", "issue-owned.txt")
            self.git(self.root, "commit", "-qm", "Later approved source change")
            current = self.git(self.root, "rev-parse", "HEAD")
            delivery = {"repository": "fixture/repo", "merged": True, "source_base": self.base,
                        "head": self.head, "merge_commit": merge, "target": "trunk", "pull_request": 231}
            report = self.life.integration_status(
                self.root, self.head, "trunk", delivery=delivery,
                remote_observation={"available": True, "target_tip": current},
            )
            self.assertTrue(report["verified"], report)
            self.assertEqual(report["target_tip"], current)
            self.assertEqual(report["merge_commit"], merge)

        # Faithful ordinary Land-only closeout with an inherited upstream
        # documentation change, and two interrupted verification boundaries.
        from test_owner_preparation import OwnerPreparationTests
        fixture = OwnerPreparationTests(methodName="test_prepare_freezes_manual_intent_and_reconciles")
        self.addCleanup(fixture.doCleanups)
        with fixture.landing_world():
            inherited = fixture.commit(fixture.root, "inherited-release-docs.txt")
            fixture.git(fixture.source, "merge", "--no-ff", "--no-edit", inherited)
            fixture.head = fixture.git(fixture.source, "rev-parse", "HEAD")
            fixture.git(fixture.source, "push", "--quiet", "origin", "HEAD:" + fixture.ref)
            fixture.provider_pr(merged=False)
            (fixture.root / "inherited-release-docs.txt").write_text("independent target update\n")
            fixture.git(fixture.root, "add", "inherited-release-docs.txt")
            fixture.git(fixture.root, "commit", "-qm", "Independent protected target update")
            fixture.record_landing(fixture.decision(cleanup=False))
            fixture.prepare()
            fixture.integrate(publish_target=False)
            interrupted = fixture.finish()
            self.assertFalse(interrupted["complete"], interrupted)
            before = fixture.registry.get("fixture")
            self.assertNotIn("verified_delivery", before["landing"])
            self.assertEqual(before["cleanup"]["operations"], [])
            self.assertTrue(fixture.source.is_dir())
            self.assertFalse(fixture.life.closure_status(fixture.root, fixture.registry, "fixture")["complete"])
            fixture.publish_target()
            pending = fixture.finish()
            self.assertTrue(pending["integration"]["verified"], pending)
            self.assertFalse(pending["complete"])
            accepted = fixture.registry.get("fixture")
            fixture.merged_for_retention = lambda: accepted
            _, decision, client, evidence = fixture.preparation()
            prepared = fixture.cli_prepare_owner(decision, client, evidence)
            fixture.git(fixture.root, "worktree", "remove", str(fixture.source))
            observation = fixture.evidence("partial-owner-observation.json", {"flight": "fixture",
                "source_head": fixture.head, "artifacts": prepared["artifacts"], "removed_by_owner": True,
                "preservation_verified": True, "owner_action_reference": "Fixture interrupted after worktree removal"})
            result = {"schema": 1, "flight": "fixture", "amendment": prepared["amendment"], "method": "owner_cli",
                "native_archive_performed": False, "observation": observation, "recovery": evidence["recovery"]}
            with self.assertRaises(ValueError):
                fixture.life.reconcile_owner(fixture.root, fixture.registry, "fixture", prepared["amendment"], result)
            with self.assertRaises(ValueError):
                fixture.guard.release(fixture.registry, "fixture", decision["reference"], control_checkout=fixture.root)
            self.assertFalse(fixture.life.closure_status(fixture.root, fixture.registry, "fixture")["complete"])
            self.assertEqual(fixture.local_tip(), fixture.head)
            self.assertEqual(fixture.remote_tip(), fixture.head)
            self.assertNotEqual(fixture.registry.get("fixture")["lifecycle"]["state"], "closed")
            fixture.git(fixture.root, "update-ref", "-d", fixture.ref, fixture.head)
            fixture.git(fixture.root, "push", "--quiet", "--force-with-lease=" + fixture.ref + ":" + fixture.head,
                        "origin", ":" + fixture.ref)
            observation = fixture.evidence("complete-owner-observation.json", {"flight": "fixture",
                "source_head": fixture.head, "artifacts": prepared["artifacts"], "removed_by_owner": True,
                "preservation_verified": True, "owner_action_reference": "Fixture exact owner worktree and ref removals completed"})
            result["observation"] = observation
            fixture.life.reconcile_owner(fixture.root, fixture.registry, "fixture", prepared["amendment"], result)
            closed = fixture.guard.release(fixture.registry, "fixture", decision["reference"], control_checkout=fixture.root)["record"]
            self.assertEqual(closed["lifecycle"]["state"], "closed")
            self.assertEqual(closed["landing"], accepted["landing"])

    def test_ambiguous_merge_base_and_unverified_provenance(self):
        with self.subTest(case="ambiguous-base"), self.fixture():
            self.life = self.feature("flight_lifecycle")
            self.prepare_base()
            tree = self.git(self.root, "rev-parse", self.base + "^{tree}")
            left = self.git(self.root, "commit-tree", tree, "-p", self.base, "-m", "Left")
            right = self.git(self.root, "commit-tree", tree, "-p", self.base, "-m", "Right")
            self.head = self.git(self.root, "commit-tree", tree, "-p", left, "-p", right, "-m", "Left merge")
            first = self.git(self.root, "commit-tree", tree, "-p", right, "-p", left, "-m", "Right merge")
            merge = self.git(self.root, "commit-tree", tree, "-p", first, "-p", self.head, "-m", "Criss-cross merge")
            self.assertEqual(set(self.git(self.root, "merge-base", "--all", first, self.head).splitlines()), {left, right})
            report = self.observe_integration(merge)
            self.assertFalse(report["verified"], report)
            self.assertIn("merge base", " ".join(report["blockers"]).lower())

        with self.fixture():
            self.life = self.feature("flight_lifecycle")
            merge = self.historical_merge()
            delivery = {"repository": "fixture/repo", "merged": True, "source_base": self.base,
                        "head": self.head, "merge_commit": merge, "target": "trunk", "pull_request": 231}
            for change, target in (({"merged": False}, merge), ({"head": self.first_parent}, merge),
                                   ({"source_base": self.first_parent}, merge), ({}, self.first_parent)):
                with self.subTest(change=change, target=target):
                    report = self.life.integration_status(
                        self.root, self.head, "trunk", delivery=dict(delivery, **change),
                        remote_observation={"available": True, "target_tip": target},
                    )
                    self.assertFalse(report["verified"], report)

        # The ordinary caller must require the exact frozen provider merge
        # to be an ancestor of the advertised target even when trees match.
        from test_landing_cleanup import LandingCleanupTests
        fixture = LandingCleanupTests(methodName="test_integration")
        self.addCleanup(fixture.doCleanups)
        with fixture.landing_world():
            fixture.record_landing(fixture.decision(cleanup=False))
            fixture.prepare()
            fixture.integrate(publish_target=False)
            before = fixture.registry.get("fixture")
            exact_merge = fixture.merge
            tree = fixture.git(fixture.root, "rev-parse", exact_merge + "^{tree}")
            parent = fixture.git(fixture.root, "rev-parse", exact_merge + "^1")
            unrelated = fixture.git(fixture.root, "commit-tree", tree, "-p", parent,
                                    "-m", "Matching tree without confirmed merge ancestry")
            self.assertEqual(fixture.git(fixture.root, "rev-parse", unrelated + "^{tree}"), tree)
            fixture.run_git(fixture.root, "merge-base", "--is-ancestor", exact_merge, unrelated, expected=1)
            fixture.git(fixture.root, "push", "--quiet", "origin", unrelated + ":refs/heads/trunk")
            blocked = fixture.finish()
            self.assertFalse(blocked["complete"], blocked)
            self.assertIn("Actual target no longer contains the pinned integration commit", blocked["blockers"])
            self.assertEqual(fixture.registry.get("fixture"), before)
            self.assertEqual(before["cleanup"]["operations"], [])
            self.assertTrue(fixture.source.is_dir())

            # A same-tree descendant of both commits can advance the actual
            # remote by fast-forward, preserving the fixed provider merge.
            descendant = fixture.git(fixture.root, "commit-tree", tree, "-p", exact_merge, "-p", unrelated,
                                     "-m", "Same tree with confirmed merge ancestry")
            fixture.run_git(fixture.root, "merge-base", "--is-ancestor", exact_merge, descendant)
            self.assertEqual(fixture.git(fixture.root, "rev-parse", descendant + "^{tree}"), tree)
            fixture.git(fixture.root, "push", "--quiet", "origin", descendant + ":refs/heads/trunk")
            accepted = fixture.finish()
            self.assertTrue(accepted["integration"]["verified"], accepted)
            original = fixture.registry.get("fixture")
            frozen = original["landing"]["verified_delivery"]
            self.assertEqual(frozen["merge_commit"], exact_merge)
            self.assertEqual(frozen["head"], before["landing"]["prepared"]["head"])
            self.assertEqual(frozen["source_base"], before["landing"]["prepared"]["source_base"])

            # Independently substituting a same-tree descendant as the PR
            # integration must not replace the previously verified delivery.
            fixture.merge = descendant
            fixture.provider_pr(merged=True)
            changed_provider = fixture.finish()
            self.assertFalse(changed_provider["complete"], changed_provider)
            self.assertIn("Verified delivery differs from the already recorded merge", changed_provider["blockers"])
            self.assertEqual(fixture.registry.get("fixture"), original)
            self.assertTrue(fixture.source.is_dir())
