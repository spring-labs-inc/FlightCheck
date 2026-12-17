"""An actual failed appearance transaction before the next workflow boundary."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

PRODUCT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path.cwd())).resolve()
sys.path.insert(0, str(PRODUCT / "tests"))


class SettingsAppearanceRollbackTests(unittest.TestCase):
    def test_failed_appearance_save_does_not_strand_prior_workflow_intent(self):
        from test_project_settings import ProjectSettingsTests

        for frozen in (False, True):
            with self.subTest(frozen=frozen):
                fixture = ProjectSettingsTests()
                self.addCleanup(fixture.doCleanups)
                checks = lambda area: [{"name": "alpha", "command": fixture.command("old"), "phase": "cheap"}]
                with fixture.installed_flight(checks) as (owner, _):
                    original = fixture.registry.get("fixture")
                    replacement = [{"name": "alpha", "command": fixture.command("new"), "phase": "authoritative"}]
                    saved = fixture.save(owner, {"checks": replacement})
                    current = fixture.registry.get("fixture")
                    accepted_intent = current["pending_configuration"]
                    self.assertEqual(accepted_intent["revision"], saved["revision"])
                    if frozen:
                        current["cleanup"]["frozen_binding"] = {"reservation": "preserve"}
                        fixture.registry.save(current, expected_revision=fixture.registry.read()["revision"])

                    # The real transaction takes its journal, pre-arms the
                    # appearance revision, and restores the canonical preimage.
                    original_apply = owner.engine.apply_plan
                    def fail_after_write(*args, **kwargs):
                        original_apply(*args, **kwargs)
                        raise OSError("fixture failed after valid appearance bytes were written")
                    with patch.object(owner.engine, "apply_plan", side_effect=fail_after_write):
                        with self.assertRaisesRegex(ValueError, "original project restored"):
                            fixture.save(owner, {"card_theme": "catppuccin-latte"})
                    after = fixture.registry.get("fixture")
                    self.assertEqual(owner.read()["revision"], saved["revision"])
                    self.assertEqual(owner.read()["values"]["card_theme"], "system")
                    self.assertNotEqual(after["pending_configuration"]["revision"], saved["revision"])
                    self.assertIn({"intent": accepted_intent, "outcome": "superseded"}, after["configuration_intents"])

                    # No subsequent Save: advance the genuine existing safe
                    # adoption operation immediately after the failed Save.
                    with patch.dict(os.environ, CODEX_THREAD_ID="session-1"):
                        outcome = fixture.guard.consume_project_settings(fixture.root, fixture.registry, "fixture")
                    if frozen:
                        self.assertEqual(outcome["configuration_adoption"], "deferred: existing delivery lease")
                        self.assertEqual(fixture.registry.get("fixture"), after)
                    else:
                        self.assertEqual(outcome["configuration_revision"], saved["revision"])
                        adopted = fixture.registry.get("fixture")
                        self.assertEqual(adopted["configuration"]["values"]["checks"], replacement)
                        self.assertEqual(adopted["configuration"]["values"]["card_theme"], "system")
                        self.assertEqual(adopted["grants"], original["grants"])
                        self.assertEqual(adopted["reconfiguration"]["reference"], accepted_intent["reference"])
                        self.assertIn({"intent": accepted_intent, "outcome": "adopted"}, adopted["configuration_intents"])
