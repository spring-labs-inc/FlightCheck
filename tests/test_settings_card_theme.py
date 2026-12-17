"""Appearance preferences through the existing project Settings transaction."""

import unittest
from unittest.mock import patch

from test_settings import SettingsTests
from test_settings_authorization import Fixture


class SettingsCardThemeTests(Fixture, unittest.TestCase):
    def test_closed_values_and_legacy_default(self):
        with self.config_fixture() as (_, root, engine, _, _, supplied):
            model = engine.project_model(root)
            self.assertEqual(model.normalize(root, {**supplied, "default_branch": "trunk"})["card_theme"], "system")
            choices = dict(model.CARD_THEME_CHOICES)
            self.assertEqual(len(choices), 25)
            self.assertEqual(list(choices.items())[:2], [("system", "System default"), ("default", "Default")])
            self.assertEqual(choices["catppuccin-latte"], "Catppuccin Latte")
            for invalid in ("System default", "invented-palette", "../secret", "#123456", True, [], {}, None):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "card_theme"):
                    model.normalize(root, {**supplied, "default_branch": "trunk", "card_theme": invalid})

    def test_theme_dropdown_save_cancel_and_reload(self):
        with self.config_fixture() as (_, root, engine, _, _, _):
            service = self.service(engine, root)
            with self.listener(service) as (server, origin):
                _, editor = self.editor(service, origin)
                credential = (editor["capability"], editor["context"])
                code, values = self.request(server, "GET", "api/read", credential=credential)
                self.assertEqual(code, 200)
                self.assertEqual(values["values"]["card_theme"], "system")
                self.assertEqual(len(values["card_theme_choices"]), 25)
                code, asset = self.request(server, "GET", "settings.js")
                self.assertEqual(code, 200)
                self.assertIn('simple(section("Appearance"), "card_theme", "Theme"', asset)
                code, _ = self.request(server, "POST", "api/preview",
                    {"changes": {"card_theme": "nord"}, "expected_revision": values["revision"]}, credential=credential, origin=origin)
                self.assertEqual(code, 200)
                self.assertEqual(self.service(engine, root).read()["values"]["card_theme"], "system")
                self.save(service, {"card_theme": "catppuccin-latte"})
                self.assertEqual(self.service(engine, root).read()["values"]["card_theme"], "catppuccin-latte")

    def test_editor_save_reject_and_pending_publication(self):
        with self.config_fixture() as (_, root, engine, _, _, _):
            from flightcheck_cli import settings
            service = self.service(engine, root)
            with self.listener(service) as (server, origin):
                before = service.read()
                _, editor = self.editor(service, origin)
                credential = (editor["capability"], editor["context"])
                draft = {"changes": {"card_theme": "catppuccin-latte"}, "expected_revision": before["revision"]}
                code, _ = self.request(server, "POST", "api/preview", draft, origin=origin)
                self.assertEqual(code, 403)
                code, preview = self.request(server, "POST", "api/preview", draft, credential=credential, origin=origin)
                self.assertEqual(code, 200)
                code, _ = self.request(server, "POST", "api/apply", {"plan_id": preview["plan_id"]},
                                       credential=credential, origin=origin)
                self.assertEqual(code, 200)
                self.assertEqual(settings.configuration_status(service)["card_theme"], "catppuccin-latte")
                draft["changes"]["card_theme"] = "nord"
                code, _ = self.request(server, "POST", "api/preview", draft, credential=credential, origin=origin)
                self.assertEqual(code, 409)
                self.assertEqual(settings.configuration_status(service)["card_theme"], "catppuccin-latte")
                with patch.object(settings.tx, "pending", return_value=True), patch.object(service, "policy", return_value={"enabled": True}):
                    pending = settings.configuration_status(service)
                    self.assertTrue(pending["configuration_pending"])
                    self.assertNotIn("card_theme", pending)
                self.file_save(engine, root, settings.cli, {"browser_settings_enabled": False})
                locked = settings.configuration_status(service)
                self.assertFalse(locked["browser_settings_enabled"])
                self.assertEqual(locked["card_theme"], "catppuccin-latte")

    def test_appearance_save_preserves_registered_flight(self):
        fixtures = SettingsTests()
        self.addCleanup(fixtures.doCleanups)
        with self.config_fixture() as (area, root, engine, _, cli, _):
            self.config_git(root, "remote", "add", "origin", "https://github.com/fixture-owner/fixture-repo.git")
            registry, _ = fixtures.registry(area, root, engine)
            service = self.service(engine, root, registry.directory)
            before_record = registry.read()
            before = service.read()
            pin = (root / cli.PIN).read_bytes()
            result = self.save(service, {"card_theme": "nord"})
            self.assertEqual(result["adoption"], {"queued": [], "deferred": []})
            self.assertEqual(registry.read(), before_record)
            self.assertEqual((root / cli.PIN).read_bytes(), pin)
            after = service.read()
            self.assertEqual(after["values"]["card_theme"], "nord")
            self.assertEqual({name: value for name, value in after["values"].items() if name not in ("card_theme", "_flightcheck")},
                             {name: value for name, value in before["values"].items() if name not in ("card_theme", "_flightcheck")})
            mixed = self.save(service, {"card_theme": "default", "preview": "Prove the scoped UI."})
            self.assertEqual(mixed["adoption"]["deferred"], [{"flight": "settings-flight", "reason": "Work needs a verified checkout on this host"}])
            self.assertEqual(registry.get("settings-flight")["grants"], before_record["records"][0]["grants"])


    def test_appearance_preserves_outstanding_workflow_intents(self):
        from test_project_settings import ProjectSettingsTests

        fixture = ProjectSettingsTests()
        self.addCleanup(fixture.doCleanups)
        checks = lambda area: [{"name": "alpha", "command": fixture.command("before"), "phase": "cheap"}]
        with fixture.installed_flight(checks) as (owner, _):
            original = fixture.registry.get("fixture")
            no_intent = fixture.save(owner, {"card_theme": "nord"})
            self.assertEqual(no_intent["adoption"]["queued"], [])
            self.assertEqual(fixture.registry.get("fixture"), original)

            replacement = [{"name": "alpha", "command": fixture.command("after"), "phase": "authoritative"}]
            workflow = fixture.save(owner, {"checks": replacement})
            approved = fixture.registry.get("fixture")["pending_configuration"]
            self.assertEqual(approved["revision"], workflow["revision"])

            # A later failed workflow Save retains the prior actual canonical
            # intent in history, while its own unmatched target stays pending.
            with patch.object(owner.engine, "apply_plan", side_effect=OSError("fixture rejected later workflow")):
                with self.assertRaisesRegex(ValueError, "original project restored"):
                    fixture.save(owner, {"checks": [{"name": "other", "command": fixture.command("rejected"), "phase": "cheap"}]})
            rejected = fixture.registry.get("fixture")["pending_configuration"]
            self.assertNotEqual(rejected["revision"], workflow["revision"])
            self.assertEqual(owner.read()["revision"], workflow["revision"])

            with patch.object(owner.engine, "apply_plan", side_effect=OSError("fixture rejected appearance")):
                with self.assertRaisesRegex(ValueError, "original project restored"):
                    fixture.save(owner, {"card_theme": "catppuccin-latte"})
            self.assertEqual(owner.read()["revision"], workflow["revision"])
            self.assertEqual(owner.read()["values"]["card_theme"], "nord")

            saved = fixture.save(owner, {"card_theme": "default"})
            current = fixture.registry.get("fixture")
            self.assertEqual(current["pending_configuration"]["revision"], saved["revision"])
            self.assertEqual(current["pending_configuration"]["reference"], approved["reference"])
            self.assertIn({"intent": approved, "outcome": "superseded"}, current["configuration_intents"])
            self.assertIn({"intent": rejected, "outcome": "superseded"}, current["configuration_intents"])
            self.assertEqual(current["configuration"], original["configuration"])
            self.assertEqual(current["checkout_guard"], original["checkout_guard"])
            self.assertEqual(current["grants"], original["grants"])

            with patch.dict("os.environ", {"CODEX_THREAD_ID": "session-1"}):
                result = fixture.guard.consume_project_settings(fixture.root, fixture.registry, "fixture")
            self.assertEqual(result["configuration_revision"], saved["revision"])
            adopted = fixture.registry.get("fixture")
            self.assertEqual(adopted["configuration"]["values"]["checks"], replacement)
            self.assertEqual(adopted["configuration"]["values"]["card_theme"], "default")
            self.assertEqual(adopted["grants"], original["grants"])

            with patch.object(owner.engine, "apply_plan", side_effect=OSError("fixture rejected another workflow")):
                with self.assertRaisesRegex(ValueError, "original project restored"):
                    fixture.save(owner, {"preview": "Rejected future policy."})
            active_with_failed_intent = fixture.registry.get("fixture")
            display_only = fixture.save(owner, {"card_theme": "tokyo-night"})
            self.assertEqual(display_only["adoption"]["queued"], [])
            self.assertEqual(fixture.registry.get("fixture"), active_with_failed_intent)

        # A separate guard fixture retains its immutable lease and still carries
        # the earlier workflow intent. No lease is removed to advance a test.
        leased = ProjectSettingsTests()
        self.addCleanup(leased.doCleanups)
        with leased.installed_flight() as (owner, _):
            workflow = leased.save(owner, {"preview": "Existing approved review guidance."})
            frozen = leased.registry.get("fixture")
            self.assertEqual(frozen["pending_configuration"]["revision"], workflow["revision"])
            frozen["cleanup"]["frozen_binding"] = {"reservation": "preserve"}
            leased.registry.save(frozen, expected_revision=leased.registry.read()["revision"])
            appearance = leased.save(owner, {"card_theme": "default"})
            after = leased.registry.get("fixture")
            self.assertEqual(after["pending_configuration"]["revision"], appearance["revision"])
            self.assertEqual(after["pending_configuration"]["reference"], frozen["pending_configuration"]["reference"])
            self.assertEqual(after["cleanup"], frozen["cleanup"])
            self.assertEqual(after["configuration"], frozen["configuration"])
            with patch.dict("os.environ", {"CODEX_THREAD_ID": "session-1"}):
                blocked = leased.guard.consume_project_settings(leased.root, leased.registry, "fixture")
            self.assertEqual(blocked["configuration_adoption"], "deferred: existing delivery lease")
            self.assertEqual(leased.registry.get("fixture"), after)
