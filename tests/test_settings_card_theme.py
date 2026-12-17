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
