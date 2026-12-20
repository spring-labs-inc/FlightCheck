"""Native baseline for the historical exact PR merge discrepancy."""
import unittest

from lifecycle_cases import LifecycleCases


class HistoricalMergeTests(LifecycleCases, unittest.TestCase):
    def observe_integration(self, merge):
        delivery = {"repository": "fixture/repo", "merged": True, "source_base": self.base,
                    "head": self.head, "merge_commit": merge, "target": "trunk",
                    "head_ref": "refs/heads/reviewed-topic", "pull_request": 231}
        return self.life.integration_status(
            self.root, self.head, "trunk", delivery=delivery,
            remote_observation={"available": True, "target_tip": merge},
        )

    def historical_merge(self):
        self.prepare_base()
        (self.root / "release-docs.md").write_text("inherited upstream documentation\n")
        self.git(self.root, "add", "release-docs.md")
        self.git(self.root, "commit", "-qm", "Unrelated upstream change before review")
        self.reviewed_base = self.git(self.root, "rev-parse", "HEAD")

        worker = self.area / "reviewed-topic"
        self.git(self.root, "worktree", "add", "-b", "reviewed-topic", str(worker), self.reviewed_base)
        (worker / "issue-owned.txt").write_text("reviewed source\n")
        self.git(worker, "add", "issue-owned.txt")
        self.git(worker, "commit", "-qm", "Issue-only source")
        self.head = self.git(worker, "rev-parse", "HEAD")

        (self.root / "release-docs.md").write_text("independent protected target documentation update\n")
        self.git(self.root, "add", "release-docs.md")
        self.git(self.root, "commit", "-qm", "Unrelated protected target update after review")
        self.first_parent = self.git(self.root, "rev-parse", "HEAD")
        self.git(self.root, "merge", "--no-ff", "--no-edit", "reviewed-topic")
        return self.git(self.root, "rev-parse", "HEAD")

    def test_inherited_change_outside_reviewed_delta(self):
        with self.fixture():
            self.life = self.feature("flight_lifecycle")
            merge = self.historical_merge()
            report = self.observe_integration(merge)
            self.assertEqual(report["source_base"], self.base)
            self.assertTrue(report["verified"], report)
            self.assertEqual(report["reviewed_source_base"], self.reviewed_base)
            self.assertEqual([row["path"] for row in report["changed_paths"]], ["issue-owned.txt"])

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
            self.historical_merge()
            # Before the unrelated target change, the source head is preserved
            # by a real two-parent merge with the reviewed base as first parent.
            tree = self.git(self.root, "rev-parse", self.head + "^{tree}")
            merge = self.git(self.root, "commit-tree", tree, "-p", self.reviewed_base,
                             "-p", self.head, "-m", "Historical merge before independent target change")
            report = self.observe_integration(merge)
            self.assertTrue(report["verified"], report)

    def test_required_paths_changed_deleted_or_replaced(self):
        for mutation in ("bytes", "mode", "delete", "equal-count"):
            with self.subTest(mutation=mutation), self.fixture():
                self.life = self.feature("flight_lifecycle")
                good_merge = self.historical_merge()
                path = self.root / "issue-owned.txt"
                if mutation == "bytes":
                    path.write_text("source replaced\n")
                elif mutation == "mode":
                    path.chmod(0o755)
                else:
                    path.unlink()
                    if mutation == "equal-count":
                        (self.root / "unrelated-substitution.txt").write_text("same count but wrong path\n")
                self.git(self.root, "add", "-A")
                self.git(self.root, "commit", "--amend", "--no-edit")
                bad_merge = self.git(self.root, "rev-parse", "HEAD")
                self.assertNotEqual(good_merge, bad_merge)
                report = self.observe_integration(bad_merge)
                self.assertFalse(report["verified"], report)
                self.assertIn("Source bytes/mode/deletion not preserved at integration: issue-owned.txt", report["blockers"])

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

    def test_ambiguous_merge_base_and_unverified_provenance(self):
        with self.fixture():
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
