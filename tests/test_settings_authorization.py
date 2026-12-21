"""Isolated #136 acceptance witnesses through installed common configuration and HTTP."""
import contextlib
import http.client
import json
import threading
import time
import unittest
from unittest.mock import patch
import test_settings
from checkout_guard_cases import CheckoutCases
from test_settings_repairs import SettingsRepairTests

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

class SettingsAuthorizationTests(Fixture, unittest.TestCase):
    def test_direct_entry_without_cli_setup(self):
        self.ui("bootstrap")
        with self.config_fixture(runtime_cleanup=True) as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root)
            with self.listener(service) as (server,origin):
                owner,editor=self.editor(service,origin)
                self.assertEqual(self.request(server,"GET","api/read",credential=(editor["capability"],editor["context"]))[0],200)
            from flightcheck_cli import settings
            import os, signal
            native=area/"native-card"; native.mkdir(mode=0o700)
            (native/"status.json").write_text(json.dumps({"task":"native-entry"}))
            entry="http://127.0.0.1:49001"
            prepared=settings.prepare_card_settings(root,native,"local",entry+"/task/native-entry/")
            endpoint=json.loads((settings.tx.directory(root)/"settings/endpoint.json").read_bytes())
            try:
                self.assertEqual(prepared["status"],"available")
                projection=settings.policy_projection(root,entry)
                self.assertEqual(projection["browser_settings_url"],"http://127.0.0.1:"+str(endpoint["port"])+endpoint["route"])
                self.assertNotIn("#",projection["browser_settings_url"])
                self.assertNotEqual(endpoint["port"],49001)
            finally:
                from card_fixture import verify_runtime_fixture
                verify_runtime_fixture(area)

    def test_anonymous_enable_and_renew_denied(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            with self.listener(self.service(engine,root)) as (server,origin):
                service=server.settings
                for action in ("enable","renew"):
                    self.assertEqual(self.request(server,"POST","api/"+action,{"confirmed":True})[0],403)
                    self.assertEqual(self.request(server,"POST","api/"+action,{"confirmed":True},(service.token,service.context))[0],403)
                self.assertEqual(self.request(server,"POST","api/exchange",{"bootstrap":"public URL"})[0],403)

    def test_reject_wrong_project_and_host(self):
        self.ui("wrong-project")
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root)
            with self.listener(service) as (server,origin):
                owner,editor=self.editor(service,origin); context=dict(editor["context"],project="another-project")
                self.assertEqual(self.request(server,"GET","api/read",credential=(editor["capability"],context))[0],403)
                self.assertEqual(self.request(server,"GET","api/context",headers={"Host":"attacker.invalid"})[0],403)
                self.assertEqual(self.request(server,"GET","api/read",credential=(editor["capability"],editor["context"]),origin="http://localhost:9999")[0],403)

    def test_host_origin_and_session_limits(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            from flightcheck_cli import settings
            service=self.service(engine,root); origin="http://127.0.0.1:49100"
            owner,editor=self.editor(service,origin)
            self.assertLessEqual(editor["expires_at"]-time.time(),1800)
            self.assertLessEqual(owner["expires_at"]-time.time(),28800)
            token,expiry=service.authority.mint("trusted-connection-136",origin)
            self.assertLessEqual(expiry-time.time(),90)
            service.authority.exchange(token,origin)
            with self.assertRaises(ValueError): service.authority.exchange(token,origin)
            with self.assertRaises(ValueError): service.authority.register("wrong-origin-136","https://example.org",None,time.time()+30)
            with self.assertRaises(ValueError): service.authority.register("bad-duration-136",origin,None,time.time()+9*3600)

    def test_capabilities_not_in_public_projection(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root)
            with self.listener(service) as (server,origin):
                owner,editor=self.editor(service,origin)
                status,context=self.request(server,"GET","api/context")
                public=json.dumps(context)+json.dumps(service.read()["shared"] if "shared" in service.read() else {})
                self.assertEqual(status,200)
                for secret in (owner["owner_capability"],editor["capability"],service.token): self.assertNotIn(secret,public)
                stored=service.authority.path.read_text()
                self.assertNotIn(owner["owner_capability"],stored); self.assertNotIn(editor["capability"],stored)

    def test_navigation_fresh_tab_and_restart(self):
        self.ui("navigation")
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root); origin="http://127.0.0.1:49100"
            owner,editor=self.editor(service,origin)
            restarted=self.service(engine,root)
            restarted.authority.validate(owner["owner_capability"],origin,owner["context"],"owner")
            restarted.authority.validate(editor["capability"],origin,editor["context"])

    def test_project_context_between_and_new_flights(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            from flightcheck_cli.settings import Settings
            first=self.service(engine,root); origin="http://127.0.0.1:49100"; owner,editor=self.editor(first,origin)
            later=Settings(engine,root,"later-flight","later-session",reference="Trusted existing project",project_scope=True)
            renewed=later.authority.enable(owner["owner_capability"],origin,owner["context"],True)
            self.assertEqual(renewed["context"],later.context)
            self.assertEqual(later.project,first.project)

    def test_expiry_renewal_preserves_draft(self):
        self.ui("renewal"); self.ui("recovery")
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            from flightcheck_cli import settings
            service=self.service(engine,root); origin="http://127.0.0.1:49100"; owner,editor=self.editor(service,origin)
            with patch.object(settings.time,"time",return_value=time.time()+1801):
                with self.assertRaises(ValueError): service.authority.validate(editor["capability"],origin,editor["context"])
                renewed=service.authority.enable(owner["owner_capability"],origin,owner["context"],True)
                service.authority.validate(renewed["capability"],origin,renewed["context"])

    def test_revocation_requires_trusted_confirmation(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root); origin="http://127.0.0.1:49100"; owner,editor=self.editor(service,origin)
            service.authority.revoke(editor["capability"])
            with self.assertRaises(ValueError): service.authority.validate(editor["capability"],origin,editor["context"])
            with self.assertRaises(ValueError): service.authority.enable(owner["owner_capability"],origin,owner["context"],False)
            service.authority.enable(owner["owner_capability"],origin,owner["context"],True)
            service.authority.revoke(owner["owner_capability"],owner=True)
            with self.assertRaises(ValueError): service.authority.enable(owner["owner_capability"],origin,owner["context"],True)

    def test_local_and_forwarded_route_continuity(self):
        self.ui("recovery"); self.ui("stopped")
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root)
            with self.listener(service) as (server,origin):
                owner,editor=self.editor(service,origin)
                self.assertEqual(self.request(server,"GET","api/read",credential=(editor["capability"],editor["context"]))[0],200)
                service.authority.clear("trusted-connection-136")
                self.assertEqual(self.request(server,"GET","api/read",credential=(editor["capability"],editor["context"]))[0],403)
                self.assertEqual(self.request(server,"POST","api/reconnect",{})[0],503)

    def test_route_change_reconciles_scope(self):
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root); first="http://127.0.0.1:49100"; second="http://127.0.0.1:49101"
            owner,editor=self.editor(service,first)
            with self.assertRaises(ValueError): service.authority.validate(owner["owner_capability"],second,owner["context"],"owner")
            with self.assertRaises(ValueError): service.authority.register("trusted-connection-136",second,second+"/opener",time.time()+100)
            self.assertEqual(service.authority.recovery(second)["state"],"unavailable")

    def test_single_save_and_uncertain_result(self):
        self.ui("uncertain")
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root); before=service.read()
            preview=service.preview({"changes":{"review_client":"Owner saved once"},"expected_revision":before["revision"]})
            result=service.apply({"plan_id":preview["plan_id"]})
            self.assertEqual(service.reconcile({"plan_id":preview["plan_id"]}),{"status":"applied","revision":result["revision"]})
            with self.assertRaises(ValueError): service.apply({"plan_id":preview["plan_id"]})
            self.assertEqual(service.reconcile({"plan_id":"unknown"}),{"status":"unknown"})
            self.assertEqual(service.read()["revision"],result["revision"])

    def test_inline_errors_conflicts_and_cancel(self):
        self.ui("disable")
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root); before=service.read()
            with self.assertRaises(ValueError): service.preview({"changes":{"browser_settings_enabled":"yes"},"expected_revision":before["revision"]})
            with self.assertRaises(ValueError): service.preview({"changes":{"review_client":"x"},"expected_revision":"stale"})
            preview=service.preview({"changes":{"review_client":"cancelled"},"expected_revision":before["revision"]})
            self.assertEqual(service.read()["revision"],before["revision"])


class SettingsPolicyRevisionHTTPTests(Fixture, CheckoutCases, unittest.TestCase):
    installed_flight = SettingsRepairTests.installed_flight

    def test_scoped_active_revision_requires_fresh_confirmed_editing_authority(self):
        with self.installed_flight() as (service, engine):
            with self.listener(service) as (server, origin):
                before = self.registry.get('fixture')
                _, editor = self.editor(service, origin)
                credential = editor['capability'], editor['context']
                status, snapshot = self.request(server, 'GET', 'api/read', credential=credential)
                self.assertEqual(status, 200)
                active, = snapshot['active_review_policies']
                revised = {'code_review': True, 'detailed_evidence': True, 'evidence_review': False}
                request = {'flight': 'fixture', 'expected_revision': active['revision'], 'policy': revised, 'confirmed': True}
                self.assertEqual(self.request(server, 'POST', 'api/review-policy', request)[0], 403)
                self.assertEqual(self.request(server, 'POST', 'api/review-policy', {**request, 'confirmed': False}, credential)[0], 409)
                self.assertEqual(self.request(server, 'POST', 'api/review-policy', {**request, 'expected_revision': 'obsolete'}, credential)[0], 409)
                self.assertEqual(self.registry.get('fixture'), before)
                status, observed = self.request(server, 'POST', 'api/review-policy', request, credential)
                self.assertEqual(status, 200, observed)
                self.assertEqual(observed['policy'], revised)
                self.assertNotEqual(observed['revision'], active['revision'])
                self.assertEqual(self.request(server, 'POST', 'api/review-policy', request, credential)[0], 409)
                after = self.registry.get('fixture')
                self.assertEqual(after['configuration'], before['configuration'])
                self.assertEqual(after['grants'], before['grants'])
                self.assertEqual(len(after['review_policy_revisions']), 1)
                status, snapshot_after = self.request(server, 'GET', 'api/read', credential=credential)
                self.assertEqual(status, 200)
                self.assertEqual(snapshot_after['values']['review_policy'], snapshot['values']['review_policy'])
                self.assertEqual(snapshot_after['active_review_policies'][0]['policy'], revised)
