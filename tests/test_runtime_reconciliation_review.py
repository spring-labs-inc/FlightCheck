"""Independent installed-wheel witnesses for the runtime reconciliation review."""
import hashlib
import json
import shutil
import unittest

import test_terminal_installer as terminal


class RuntimeReconciliationReviewTests(unittest.TestCase):
    # Reuse the native installer fixture and helpers without inheriting tests.
    setUpClass = classmethod(terminal.TerminalInstallerTests.setUpClass.__func__)
    install_tool = classmethod(terminal.TerminalInstallerTests.install_tool.__func__)
    setUp = terminal.TerminalInstallerTests.setUp
    git = terminal.TerminalInstallerTests.git
    save_config = terminal.TerminalInstallerTests.save_config
    files = terminal.TerminalInstallerTests.files
    cli = terminal.TerminalInstallerTests.cli
    plan = terminal.TerminalInstallerTests.plan
    apply = terminal.TerminalInstallerTests.apply
    runtime_environment = terminal.TerminalInstallerTests.runtime_environment
    runtime_wrapper = terminal.TerminalInstallerTests.runtime_wrapper
    select_runtime_fixture = terminal.TerminalInstallerTests.select_runtime_fixture
    runtime_revision = terminal.TerminalInstallerTests.runtime_revision
    runtime_preview = terminal.TerminalInstallerTests.runtime_preview
    runtime_apply = terminal.TerminalInstallerTests.runtime_apply
    ordinary_config_preview = terminal.TerminalInstallerTests.ordinary_config_preview
    assert_runtime_reconciliation = terminal.TerminalInstallerTests.assert_runtime_reconciliation

    def test_apply_refuses_replaced_preview_interpreter(self):
        for scenario in ("bytes", "resolved target", "unchanged"):
            with self.subTest(scenario=scenario):
                if scenario != "bytes":
                    self.setUp()  # Independent project, runtime and transaction state.
                _, old_marker, alternative, alternative_marker = self.select_runtime_fixture()
                requested = alternative
                if scenario == "resolved target":
                    requested = self.root / "proposed-python"
                    requested.symlink_to(alternative)
                revision = self.runtime_revision()
                preview = self.runtime_preview(requested, revision)
                identity = preview["runtime_reconciliation"]["identity"]
                self.assertEqual(identity["requested"], str(requested))
                self.assertTrue(alternative_marker.exists())
                alternative_marker.unlink()
                replacement_marker = alternative_marker
                if scenario == "bytes":
                    _, replacement_marker = self.runtime_wrapper("replacement", self.root / "alternative-venv/bin/python",
                                                                  launcher=alternative)
                    self.assertNotEqual(hashlib.sha256(alternative.read_bytes()).hexdigest(), identity["sha256"])
                elif scenario == "resolved target":
                    copy = self.root / "identical-python"
                    shutil.copy2(alternative, copy)
                    requested.unlink()
                    requested.symlink_to(copy)
                    self.assertEqual(hashlib.sha256(requested.read_bytes()).hexdigest(), identity["sha256"])
                    self.assertNotEqual(str(requested.resolve()), identity["resolved"])
                self.assertEqual(self.runtime_revision(), revision)
                before = self.files()
                if scenario == "unchanged":
                    applied = self.runtime_apply()
                    self.assertEqual(applied["status"], "configuration_updated")
                    self.assertEqual(applied["values"]["python"], str(requested))
                    self.assertTrue(alternative_marker.exists())
                    pin = json.loads((self.project / ".flightcheck/distribution.json").read_text())
                    self.assertEqual(pin["runtime"], identity)
                else:
                    rejected = self.runtime_apply(expected=1)
                    self.assertFalse(replacement_marker.exists(), "Apply started a changed, unapproved runtime")
                    self.assertFalse(alternative_marker.exists())
                    self.assertFalse(old_marker.exists())
                    self.assertEqual(self.files(), before)
                    self.assertEqual(self.runtime_revision(), revision)
                    self.assertIn("preview again", rejected["error"])

    def test_reconciliation_rejects_invalid_distribution_envelope(self):
        cases = [(stage, mutation) for stage in ("preview", "apply")
                 for mutation in ("schema", "missing bundle", "malformed bundle")]
        for index, (stage, mutation) in enumerate(cases):
            with self.subTest(stage=stage, mutation=mutation):
                if index:
                    self.setUp()  # Preserve each malformed pin in its own configured project.
                _, old_marker, alternative, alternative_marker = self.select_runtime_fixture()
                revision = self.runtime_revision()
                pin_path = self.project / ".flightcheck/distribution.json"
                original = json.loads(pin_path.read_bytes())
                if stage == "apply":
                    self.runtime_preview(alternative, revision)
                    self.assertTrue(alternative_marker.exists())
                    alternative_marker.unlink()
                invalid = dict(original)
                if mutation == "schema":
                    invalid["schema"] = 17
                elif mutation == "missing bundle":
                    del invalid["bundle"]
                else:
                    invalid["bundle"] = "invalid bundle"
                self.assertEqual(invalid["runtime"], original["runtime"])
                self.assertEqual(invalid["source_revision"], original["source_revision"])
                corrupt = json.dumps(invalid, sort_keys=True).encode()
                pin_path.write_bytes(corrupt)
                before = self.files()
                self.assertEqual(self.runtime_revision(), revision)
                if stage == "preview":
                    rejected = self.runtime_preview(alternative, revision, expected=1)
                else:
                    rejected = self.runtime_apply(expected=1)
                self.assertFalse(alternative_marker.exists(), "Malformed distribution pin allowed a runtime probe")
                self.assertFalse(old_marker.exists())
                self.assertEqual(pin_path.read_bytes(), corrupt)
                self.assertEqual(self.files(), before)
                self.assertEqual(self.runtime_revision(), revision)
                self.assertIn("Invalid installed FlightCheck distribution pin", rejected["error"])
        with self.subTest(valid="packaged drift recovery"):
            self.setUp()
            self.assert_runtime_reconciliation(missing=False)
