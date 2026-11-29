"""Isolated #136 acceptance witnesses through installed common configuration and HTTP."""
import contextlib
import http.client
import json
import threading
import time
import unittest
from unittest.mock import patch
import test_settings

class Fixture:
    config_fixture = test_settings.SettingsTests.config_fixture
    config_module = test_settings.SettingsTests.config_module
    config_git = test_settings.SettingsTests.config_git
    config_cli = test_settings.SettingsTests.config_cli
    service = test_settings.SettingsTests.service
    save = test_settings.SettingsTests.save

    def file_save(self, engine, root, cli, changes):
        current = cli.configuration_model(engine, root).snapshot(root)
        plan, _ = cli.configuration_plan(engine, root, changes, current["revision"], "Owner validated configuration-file administration")
        return cli.configuration_apply(engine, root, plan)

    @contextlib.contextmanager
    def listener(self, service):
        from flightcheck_cli import settings
        server = settings.project_server(service, test_settings.PRODUCT / "status-card")
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try: yield server, "http://127.0.0.1:" + str(server.server_port)
        finally: server.shutdown(); server.server_close(); thread.join(3)

    def request(self, server, method, action, data=None, credential=None, origin=None, headers=None):
        body = json.dumps(data) if data is not None else None
        values = dict(headers or {})
        if origin: values["Origin"] = origin
        if credential:
            token, context = credential
            values.update(Authorization="Bearer " + token)
            values.update({"X-FlightCheck-" + key.title(): val for key,val in context.items()})
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        connection.request(method, server.route + action, body=body, headers=values)
        response = connection.getresponse(); raw = response.read(); connection.close()
        try: result = json.loads(raw)
        except ValueError: result = raw.decode()
        return response.status, result

    def owner(self, service, origin):
        identifier = "trusted-connection-136"
        service.authority.register(identifier, origin, origin + "/fixed-settings-opener", time.time()+8*3600)
        token, expiry = service.authority.mint(identifier, origin)
        return service.authority.exchange(token, origin)

    def editor(self, service, origin):
        owner = self.owner(service, origin)
        editor = service.authority.enable(owner["owner_capability"], origin, owner["context"], True)
        return owner, editor

    def ui(self, case):
        import test_settings_authorization_ui
        test_settings_authorization_ui.SettingsAuthorizationUIEventsTests().run_case(case)

class BrowserSettingsPolicyTests(Fixture, unittest.TestCase):
    def test_missing_policy_defaults_enabled(self):
        with self.config_fixture() as (area, root, engine, installed, cli, supplied):
            service = self.service(engine, root)
            # Compatibility: effective policy is default-on even for a config
            # installed by the frozen original, where this field is absent.
            self.assertIs(service.read()["values"].get("browser_settings_enabled", True), True)

    def test_policy_strict_boolean_shared_model(self):
        with self.config_fixture() as (area, root, engine, installed, cli, supplied):
            service = self.service(engine, root); current = service.read()
            for invalid in (None, 0, 1, "false", [], {}):
                with self.assertRaises(ValueError):
                    service.preview({"changes":{"browser_settings_enabled":invalid}, "expected_revision":current["revision"]})
            self.file_save(engine, root, cli, {"browser_settings_enabled":False})
            snapshot = cli.configuration_model(engine, root).snapshot(root)
            self.assertIs(snapshot["values"]["browser_settings_enabled"], False)
            self.assertEqual(snapshot["values"]["_flightcheck"]["browser_settings_generation"], 1)

    def test_policy_default_control(self):
        # New installation without an explicit preference and compatible
        # canonical input with an absent field both mean explicit true.
        # This is intentionally sensitive on the original product, which has
        # neither this canonical field nor its single browser control.
        with self.config_fixture() as (area, root, engine, installed, cli, supplied):
            model = cli.configuration_model(engine, root)
            current = model.snapshot(root)["values"]
            self.assertNotIn("browser_settings_enabled", supplied)
            self.assertIs(current["browser_settings_enabled"], True)
            missing = dict(current)
            missing.pop("browser_settings_enabled", None)
            for origin in ("supplied", "legacy"):
                implicit = model.normalize(root, missing, origin=origin, trusted_metadata=True, probe_runtime=False)
                explicit = model.normalize(root, dict(missing, browser_settings_enabled=True), origin=origin, trusted_metadata=True, probe_runtime=False)
                self.assertIs(implicit["browser_settings_enabled"], True)
                self.assertEqual(implicit["browser_settings_enabled"], explicit["browser_settings_enabled"])
                self.assertEqual(model.shared(implicit)["browser_settings_enabled"], model.shared(explicit)["browser_settings_enabled"])
                self.assertEqual(implicit["_flightcheck"]["browser_settings_generation"], 0)
            self.file_save(engine, root, cli, {"browser_settings_enabled": True})
            self.assertEqual(self.service(engine, root).require_enabled(), {"enabled":True,"generation":0})
        self.ui("policy-default")

    def test_disable_confirmation_save_cancel(self):
        self.ui("disable")
        self.ui("navigation")
        with self.config_fixture() as (area, root, engine, installed, cli, supplied):
            service = self.service(engine, root); before = service.read()
            preview = service.preview({"changes":{"browser_settings_enabled":False}, "expected_revision":before["revision"]})
            self.assertEqual(service.read()["revision"], before["revision"])
            service.apply({"plan_id":preview["plan_id"]})
            self.assertIs(service.policy()["enabled"], False)

    def test_disabled_denies_every_settings_endpoint(self):
        with self.config_fixture() as (area, root, engine, installed, cli, supplied):
            service = self.service(engine, root)
            with self.listener(service) as (server, origin):
                self.file_save(engine, root, cli, {"browser_settings_enabled":False})
                for method, path, body in [("GET","",None),("HEAD","settings.js",None),("GET","api/context",None),("GET","api/read",None),("GET","api/reconnect",None)]+[("POST","api/"+name,{}) for name in ("exchange","enable","renew","preview","apply","reconcile","recover","browse","board-discover","audit","revoke","reconnect")]+[("PUT","api/read",{})]:
                    status, _ = self.request(server, method, path, body)
                    self.assertEqual(status,403,(method,path))

    def test_disable_invalidates_all_listeners_sessions(self):
        with self.config_fixture() as (area, root, engine, installed, cli, supplied):
            first = self.service(engine, root); second = self.service(engine, root)
            with self.listener(first) as (a, origin), self.listener(second) as (b, other):
                owner, editor = self.editor(first, origin)
                self.file_save(engine, root, cli,{"browser_settings_enabled":False})
                for server in (a,b): self.assertEqual(self.request(server,"GET","api/context")[0],403)
                self.file_save(engine, root, cli,{"browser_settings_enabled":True})
                self.assertEqual(self.request(a,"GET","api/read",credential=(editor["capability"],editor["context"]))[0],403)
                self.assertEqual(self.request(a,"POST","api/renew",{"confirmed":True},(owner["owner_capability"],owner["context"]))[0],403)
            # A disable committed after request authorization must still win at
            # the serialized configuration commit boundary.
            first=self.service(engine,root); before=first.read()
            preview=first.preview({"changes":{"review_client":"must never commit"},"expected_revision":before["revision"]})
            actual_apply=cli.configuration_apply
            def concurrent_disable(module, target, plan, **kwargs):
                snapshot=cli.configuration_model(module,target).snapshot(target)
                disabled,_=cli.configuration_plan(module,target,{"browser_settings_enabled":False},snapshot["revision"],"Concurrent owner file administration")
                actual_apply(module,target,disabled)
                return actual_apply(module,target,plan,**kwargs)
            with patch.object(cli,"configuration_apply",side_effect=concurrent_disable):
                with self.assertRaises(ValueError): first.apply({"plan_id":preview["plan_id"]})
            snapshot=cli.configuration_model(engine,root).snapshot(root)
            self.assertNotEqual(snapshot["values"].get("review_client"),"must never commit")

    def test_hidden_navigation_status_available(self):
        with self.config_fixture() as (area, root, engine, installed, cli, supplied):
            service = self.service(engine,root)
            with self.listener(service) as (server, origin):
                self.file_save(engine,root,cli,{"browser_settings_enabled":False})
                connection=http.client.HTTPConnection("127.0.0.1",server.server_port)
                connection.request("GET",server.status_route); response=connection.getresponse(); body=response.read().decode(); connection.close()
                self.assertEqual(response.status,200); self.assertNotIn("[ SETTINGS ]",body)
                self.assertIn("Project status",body)
            import importlib.util
            from http.server import ThreadingHTTPServer
            import sys
            sys.path.insert(0,str(test_settings.PRODUCT/"status-card"))
            spec=importlib.util.spec_from_file_location("policy_status_listener",test_settings.PRODUCT/"status-card/serve.py")
            listener=importlib.util.module_from_spec(spec); spec.loader.exec_module(listener)
            with ThreadingHTTPServer(("127.0.0.1",0),listener.StatusHandler) as card:
                card.task_route="/task/fixture/"; card.task_file=area/"status.json"
                thread=threading.Thread(target=card.serve_forever,daemon=True); thread.start()
                try:
                    for name in ("", "settings.js", "settings.css", "api/context"):
                        connection=http.client.HTTPConnection("127.0.0.1",card.server_port)
                        connection.request("GET",card.task_route+"settings/"+name)
                        response=connection.getresponse(); response.read(); connection.close()
                        self.assertEqual(response.status,403)
                finally: card.shutdown(); thread.join(3)

    def test_settings_launcher_cannot_bypass_disabled(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            from flightcheck_cli import settings
            self.file_save(engine,root,cli,{"browser_settings_enabled":False})
            for action in ("prepare","register","mint"):
                with self.assertRaises(ValueError): settings.connector_action(engine,root,action)
            with self.assertRaises(ValueError): settings.project_launch(engine,root,"Trusted launch")

    def test_disable_enable_without_listener_observation(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root)
            with self.listener(service) as (server,origin):
                owner,editor=self.editor(service,origin)
                self.file_save(engine,root,cli,{"browser_settings_enabled":False})
                self.file_save(engine,root,cli,{"browser_settings_enabled":True})
                self.assertEqual(self.request(server,"GET","api/read",credential=(editor["capability"],editor["context"]))[0],403)
                service.token="old"; service.legacy_generation=0
                self.assertEqual(self.request(server,"GET","api/read",credential=("old",service.context))[0],403)

    def test_file_administration_reenable_and_integrity(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            self.file_save(engine,root,cli,{"browser_settings_enabled":False})
            model=cli.configuration_model(engine,root)
            before={name:(root/name).read_bytes() for name in (engine.CONFIG,engine.STATE)}
            revision=model.snapshot(root)["revision"]
            for invalid in (None, "true", 0, 1):
                with self.assertRaises(ValueError):
                    cli.configuration_plan(engine,root,{"browser_settings_enabled":invalid},revision,"Invalid policy while off")
                self.assertEqual(before,{name:(root/name).read_bytes() for name in before})
            # Alter the reviewed proposal itself after real file preview. The
            # file CLI must reject the changed payload, with no partial update.
            changes=area/"off-admin-changes.json"
            changes.write_text(json.dumps({"review_client":"Reviewed file edit"}))
            plan=area/"off-admin-plan.json"
            self.config_cli("preview",root,"--changes",changes,"--expected-revision",revision,
                            "--reference","Owner reviewed file administration","--plan",plan)
            altered=json.loads(plan.read_bytes())
            altered["changes"]["review_client"]="Altered after review"
            plan.write_text(json.dumps(altered))
            rejected=self.config_cli("apply",root,"--apply",plan,expected=1)
            self.assertEqual(rejected["status"],"incomplete")
            self.assertEqual(before,{name:(root/name).read_bytes() for name in before})
            self.assertIsNone(cli.tx.pending(root))
            # Equivalent writable callers use the same validated transaction:
            # direct common-model caller, then a separate file-CLI process.
            self.file_save(engine,root,cli,{"review_client":"Writable caller A"})
            off=model.snapshot(root)
            self.assertIs(off["values"]["browser_settings_enabled"],False)
            self.assertEqual(off["values"]["review_client"],"Writable caller A")
            fresh=area/"fresh-off-admin-plan.json"
            changes.write_text(json.dumps({"review_client":"Writable caller B"}))
            self.config_cli("preview",root,"--changes",changes,"--expected-revision",off["revision"],
                            "--reference","Equivalent writable file caller","--plan",fresh)
            self.config_cli("apply",root,"--apply",fresh)
            off=model.snapshot(root)
            self.assertIs(off["values"]["browser_settings_enabled"],False)
            self.assertEqual(off["values"]["review_client"],"Writable caller B")
            cli.configuration_integrity(engine,root)
            with self.assertRaises(ValueError): self.service(engine,root).read()
            self.file_save(engine,root,cli,{"browser_settings_enabled":True})
            cli.configuration_integrity(engine,root)
            self.assertIs(self.service(engine,root).read()["values"]["browser_settings_enabled"],True)
            config=root/engine.CONFIG; config.write_bytes(config.read_bytes()+b" ")
            with self.assertRaises(ValueError): self.service(engine,root).require_enabled()

    def test_configuration_write_permissions_required(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            from flightcheck_cli import settings
            service=self.service(engine,root)
            actual=settings.os.open
            def deny(path,flags,*args,**kwargs):
                if str(path)==str(root/engine.CONFIG) and flags & settings.os.O_WRONLY: raise PermissionError("Actual transaction access denied")
                return actual(path,flags,*args,**kwargs)
            with patch.object(settings.os,"open",side_effect=deny):
                with self.assertRaises(PermissionError): service.write_access()
                with self.assertRaises(PermissionError): settings.connector_action(engine,root,"prepare",observe_only=True)
