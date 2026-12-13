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

    def test_lost_disable_apply_response_reconciles_via_status(self):
        from flightcheck_cli import settings
        import socket
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root)
            with self.listener(service) as (server,origin):
                owner,editor=self.editor(service,origin)
                credential=(editor["capability"],editor["context"])
                before=service.read()
                code,preview=self.request(server,"POST","api/preview",{"changes":{"browser_settings_enabled":False,"review_client":"Lost response saved once"},"expected_revision":before["revision"]},credential)
                self.assertEqual(code,200)
                target=settings.sha(settings.encoded(service.plans[preview["plan_id"]]["configuration"]))
                sends=settings.Handler.send; applies=[]; actual_apply=service.apply
                def counted_apply(*args,**kwargs):
                    applies.append(1); return actual_apply(*args,**kwargs)
                def lose_response(handler,status,value,content_type="application/json; charset=utf-8"):
                    if handler.command=="POST" and handler.path.endswith("/api/apply"):
                        handler.close_connection=True
                        handler.connection.shutdown(socket.SHUT_RDWR)
                        handler.connection.close()
                        return
                    return sends(handler,status,value,content_type)
                with patch.object(service,"apply",side_effect=counted_apply), patch.object(settings.Handler,"send",new=lose_response):
                    with self.assertRaises(http.client.RemoteDisconnected):
                        self.request(server,"POST","api/apply",{"plan_id":preview["plan_id"]},credential)
                committed=cli.configuration_model(engine,root).snapshot(root)
                self.assertEqual(committed["revision"],target,"The real common transaction committed before its HTTP response was lost")
                self.assertIs(committed["values"]["browser_settings_enabled"],False)
                self.assertEqual(committed["values"]["review_client"],"Lost response saved once")
                self.assertEqual(len(applies),1)
                for method,path,data in (("GET","api/context",None),("POST","api/reconcile",{"plan_id":preview["plan_id"]}),("POST","api/apply",{"plan_id":preview["plan_id"]}),("POST","api/recover",{})):
                    self.assertEqual(self.request(server,method,path,data,credential)[0],403)
                # The client assertion follows the actual committed/lost HTTP
                # response, before checking any newly introduced Status field.
                self.ui("lost-disable")
                self.ui("lost-disable-mismatch")
                connection=http.client.HTTPConnection("127.0.0.1",server.server_port)
                connection.request("GET",server.status_route+"status.json"); response=connection.getresponse(); raw=response.read(); connection.close()
                self.assertEqual(response.status,200,"A committed disable with a lost response must remain observable through ordinary Status")
                status=json.loads(raw)
                self.assertEqual(status["project"],service.project)
                self.assertEqual(status["configuration_revision"],target)
                self.assertIs(status["browser_settings_enabled"],False)
                self.assertIs(status["configuration_pending"],False)
                self.assertEqual(preview.get("target_revision"),target)
                for private in (preview["plan_id"],owner["owner_capability"],editor["capability"],str(root)):
                    self.assertNotIn(private,raw.decode())
                # The same canonical bytes with an unfinished transaction must
                # not be reported as a verified committed outcome.
                plan,operations=cli.configuration_plan(engine,root,{"review_client":"Pending ordinary edit"},target,"Pending file transaction")
                with cli.tx.locked(root) as private:
                    journal=cli.tx.snapshot(engine,root,private,operations)
                try:
                    connection=http.client.HTTPConnection("127.0.0.1",server.server_port)
                    connection.request("GET",server.status_route+"status.json"); response=connection.getresponse(); pending=json.loads(response.read()); connection.close()
                    self.assertEqual(response.status,200)
                    self.assertIs(pending["configuration_pending"],True)
                    self.assertIsNone(pending["configuration_revision"])
                finally:
                    with cli.tx.locked(root) as private: cli.tx.restore(engine,root,private,journal)
                self.assertEqual(cli.configuration_model(engine,root).snapshot(root)["revision"],target)
                self.assertEqual(len(applies),1)

        # A separate failed disable attempt must recover its durable
        # not_applied outcome through normal editing authority while still on.
        # A public Status mismatch alone neither proves failure nor permits it.
        import os
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root)
            with self.listener(service) as (server,origin):
                owner,editor=self.editor(service,origin)
                credential=(editor["capability"],editor["context"])
                before=service.read()
                code,preview=self.request(server,"POST","api/preview",{"changes":{"browser_settings_enabled":False,"review_client":"Uncommitted disable draft"},"expected_revision":before["revision"]},credential)
                self.assertEqual(code,200)
                original={name:(root/name).read_bytes() for name in (engine.CONFIG,engine.STATE)}
                directory=root/".flightcheck";mode=directory.stat().st_mode&0o777;directory.chmod(0o500)
                applies=[];actual_apply=service.apply
                try:
                    if os.access(directory,os.W_OK):self.skipTest("This filesystem/account cannot produce actual transaction write denial")
                    with patch.object(service,"apply",side_effect=counted_apply),patch.object(settings.Handler,"send",new=lose_response):
                        with self.assertRaises(http.client.RemoteDisconnected):
                            self.request(server,"POST","api/apply",{"plan_id":preview["plan_id"]},credential)
                finally:directory.chmod(mode)
                self.assertEqual(len(applies),1)
                self.assertEqual(original,{name:(root/name).read_bytes() for name in original})
                self.assertIsNone(cli.tx.pending(root))
                current=cli.configuration_model(engine,root).snapshot(root)
                self.assertEqual(current["revision"],before["revision"])
                self.assertIs(current["values"]["browser_settings_enabled"],True)
                connection=http.client.HTTPConnection("127.0.0.1",server.server_port)
                connection.request("GET",server.status_route+"status.json");response=connection.getresponse();status=json.loads(response.read());connection.close()
                self.assertEqual(response.status,200)
                self.assertEqual(status["project"],service.project)
                self.assertEqual(status["configuration_revision"],before["revision"])
                self.assertNotEqual(status["configuration_revision"],preview["target_revision"])
                self.assertIs(status["browser_settings_enabled"],True)
                self.assertIs(status["configuration_pending"],False)
                code,outcome=self.request(server,"POST","api/reconcile",{"plan_id":preview["plan_id"]},credential)
                self.assertEqual(code,200)
                self.assertEqual(outcome["status"],"not_applied")
                self.assertEqual(len(applies),1)
                self.ui("lost-disable-not-applied")
                self.ui("lost-disable-not-applied-direct")

    def test_stale_plan_bound_card_and_old_handoffs_denied(self):
        from flightcheck_cli import settings
        import sys, importlib.util
        from http.server import ThreadingHTTPServer
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            first=self.service(engine,root)
            peer=settings.Settings(engine,root,"bound-card","peer-session",reference="Trusted second listener",project_scope=True)
            with self.listener(first) as (a,origin_a), self.listener(peer) as (b,origin_b):
                credentials=[]
                for service,origin,identifier in ((first,origin_a,"first-listener-136"),(peer,origin_b,"peer-listener-136")):
                    service.authority.register(identifier,origin,origin+"/fixed-settings-opener",time.time()+3600)
                    token,_=service.authority.mint(identifier,origin)
                    owner=service.authority.exchange(token,origin)
                    editor=service.authority.enable(owner["owner_capability"],origin,owner["context"],True)
                    credentials.append((editor["capability"],editor["context"]))
                revision=first.read()["revision"]
                code,stale=self.request(b,"POST","api/preview",{"changes":{"review_client":"Must never commit from stale peer"},"expected_revision":revision},credentials[1]); self.assertEqual(code,200)
                card_dir=area/"bound-card"; card_dir.mkdir(mode=0o700)
                snapshot={"task":"bound-card","title":"Bound flight remains available","mode":"minimal","candidate":"accepted-fixture","checks":[{"name":"Retained evidence","state":"passed","candidate":"accepted-fixture","observed_at":"2026-11-29T00:00:00+00:00","counts":{"passed":1}}]}
                status_file=card_dir/"status.json"; status_file.write_text(json.dumps(snapshot))
                evidence=area/"accepted-evidence.txt"; evidence.write_text("Retained accepted evidence bytes\n")
                (card_dir/"reply-route.json").write_text(json.dumps({"task":"bound-card","checkout":str(root),"execution":"local"}))
                cli.tx.atomic(card_dir/"settings-session.json",settings.encoded({"schema":1,"scope":"project","root":str(root),"task":peer.task,"session":peer.session,"reference":peer.reference,"registry":str(peer.registry),"engine":str(root/".flightcheck/install.py"),"token":peer.token,"generation":peer.policy()["generation"],"expires_at":peer.legacy_expires_at}))
                sys.path.insert(0,str(test_settings.PRODUCT/"status-card"))
                spec=importlib.util.spec_from_file_location("bound_policy_status_listener",test_settings.PRODUCT/"status-card/serve.py")
                listener=importlib.util.module_from_spec(spec);spec.loader.exec_module(listener)
                with ThreadingHTTPServer(("127.0.0.1",0),listener.StatusHandler) as card:
                    card.task_route="/task/bound-card/";card.task_file=status_file;card.snapshot=snapshot
                    thread=threading.Thread(target=card.serve_forever,daemon=True);thread.start()
                    def card_get(path,headers=None):
                        connection=http.client.HTTPConnection("127.0.0.1",card.server_port)
                        connection.request("GET",card.task_route+path,headers=headers or {})
                        response=connection.getresponse();raw=response.read();connection.close();return response.status,raw
                    try:
                        headers={"Authorization":"Bearer "+peer.token,**{"X-FlightCheck-"+k.title():v for k,v in peer.context.items()}}
                        self.assertEqual(card_get("settings/api/read",headers)[0],200,"Exercise a genuinely bound card before disabling")
                        code,disable=self.request(a,"POST","api/preview",{"changes":{"browser_settings_enabled":False},"expected_revision":revision},credentials[0]);self.assertEqual(code,200)
                        self.assertEqual(self.request(a,"POST","api/apply",{"plan_id":disable["plan_id"]},credentials[0])[0],200)
                        committed={name:(root/name).read_bytes() for name in (engine.CONFIG,engine.STATE)}
                        self.assertEqual(self.request(b,"POST","api/apply",{"plan_id":stale["plan_id"]},credentials[1])[0],403)
                        for path in ("settings/","settings/settings.js","settings/api/read","settings/api/context"):
                            self.assertEqual(card_get(path,headers)[0],403)
                        self.assertEqual(committed,{name:(root/name).read_bytes() for name in committed})
                        self.assertEqual(card_get("")[0],200)
                        code,raw=card_get("status.json");self.assertEqual(code,200)
                        flight=json.loads(raw);self.assertEqual(flight["task"],"bound-card");self.assertFalse(flight["browser_settings_enabled"])
                        self.assertEqual(flight["checks"][0]["state"],"passed")
                        self.assertEqual(flight["checks"][0]["counts"]["passed"],1)
                        self.assertEqual(json.loads(status_file.read_text()),snapshot)
                        self.assertEqual(evidence.read_text(),"Retained accepted evidence bytes\n")
                    finally: card.shutdown();thread.join(3)
        # Exercise every old credential class across an unattended transition.
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            service=self.service(engine,root)
            with self.listener(service) as (server,origin):
                owner,editor=self.editor(service,origin)
                unused,_=service.authority.mint("trusted-connection-136",origin)
                self.file_save(engine,root,cli,{"browser_settings_enabled":False})
                self.file_save(engine,root,cli,{"browser_settings_enabled":True})
                self.assertEqual(self.request(server,"POST","api/exchange",{"bootstrap":unused})[0],403)
                self.assertEqual(self.request(server,"POST","api/renew",{"confirmed":True},(owner["owner_capability"],owner["context"]))[0],403)
                self.assertEqual(self.request(server,"GET","api/read",credential=(editor["capability"],editor["context"]))[0],403)
                fresh,_=service.authority.mint("trusted-connection-136",origin)
                code,new_owner=self.request(server,"POST","api/exchange",{"bootstrap":fresh});self.assertEqual(code,200)
                code,new_editor=self.request(server,"POST","api/enable",{"confirmed":True},(new_owner["owner_capability"],new_owner["context"]));self.assertEqual(code,200)
                self.assertEqual(self.request(server,"GET","api/read",credential=(new_editor["capability"],new_editor["context"]))[0],200)

    def test_denied_common_file_apply_preserves_transaction(self):
        import os
        with self.config_fixture() as (area,root,engine,installed,cli,supplied):
            self.file_save(engine,root,cli,{"browser_settings_enabled":False})
            revision=cli.configuration_model(engine,root).snapshot(root)["revision"]
            changes=area/"denied-changes.json";changes.write_text(json.dumps({"review_client":"Must not be written"}))
            plan=area/"denied-plan.json"
            self.config_cli("preview",root,"--changes",changes,"--expected-revision",revision,"--reference","Reviewed denied file apply","--plan",plan)
            before={name:(root/name).read_bytes() for name in (engine.CONFIG,engine.STATE)}
            directory=root/".flightcheck";mode=directory.stat().st_mode&0o777;directory.chmod(0o500)
            try:
                if os.access(directory,os.W_OK):self.skipTest("This filesystem/account cannot produce actual transaction write denial")
                result=self.config_cli("apply",root,"--apply",plan,expected=1)
                self.assertEqual(result["status"],"incomplete")
                self.assertEqual(before,{name:(root/name).read_bytes() for name in before})
                self.assertIsNone(cli.tx.pending(root))
                self.assertIs(cli.configuration_model(engine,root).snapshot(root)["values"]["browser_settings_enabled"],False)
            finally:directory.chmod(mode)
            cli.configuration_integrity(engine,root)

    def test_concurrent_save_results_preserve_new_pending_plan(self):
        # Exercise production event handlers with deferred transport replies:
        # an old not_applied response must never release a newer unknown Save.
        self.ui("concurrent-save-results")

    def test_source_upgrade_preserves_policy_generation(self):
        # The #135 supported source-upgrade path and #136 browser policy share
        # one monotonic generation, even for choices without trusted metadata.
        import copy, subprocess, sys
        with self.config_fixture(distribution_pin=False) as (area,root,engine,installed,cli,supplied):
            self.assertFalse((root / cli.PIN).exists())
            service=self.service(engine,root);origin="http://127.0.0.1:49100"
            owner,editor=self.editor(service,origin)
            unused,_=service.authority.mint("trusted-connection-136",origin)
            for enabled in (False,True):
                self.file_save(engine,root,cli,{"browser_settings_enabled":enabled})
            model=cli.configuration_model(engine,root)
            before=model.snapshot(root)["values"]
            generation=before["_flightcheck"]["browser_settings_generation"]
            self.assertEqual(generation,2)
            source=installed.__file__
            from pathlib import Path
            source=Path(source).resolve().parent.parent
            def source_apply(values,label):
                choices=area/(label+"-choices.json");choices.write_text(json.dumps(values))
                result=subprocess.run([sys.executable,"-B",str(source/"setup/install.py"),"apply","--target",str(root),"--agent","codex","--config",str(choices)],env=self.config_env,capture_output=True,text=True,timeout=90)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"],"ready_for_client_probe")
                cli.configuration_integrity(engine,root)
                return model.snapshot(root)["values"]
            choices=copy.deepcopy(before);choices.pop("_flightcheck")
            choices["review_client"]="Reviewed ordinary source-upgrade edit"
            after=source_apply(choices,"ordinary")
            self.assertEqual(after["_flightcheck"]["browser_settings_generation"],generation,
                             "Source upgrade must not reset browser Settings invalidation generation")
            self.assertEqual(after["review_client"],"Reviewed ordinary source-upgrade edit")
            self.assertEqual(after["activation"],before["activation"])
            for skill in ("flightcheck","flightcheck-init","flightcheck-audit"):
                self.assertTrue((root/".agents/skills"/skill/"SKILL.md").is_file())
            self.assertIn("$flightcheck",(root/"AGENTS.md").read_text())
            for token,context,kind in ((owner["owner_capability"],owner["context"],"owner"),(editor["capability"],editor["context"],"editor")):
                with self.assertRaises(ValueError):service.authority.validate(token,origin,context,kind)
            with self.assertRaises(ValueError):service.authority.exchange(unused,origin)
            fresh,_=service.authority.mint("trusted-connection-136",origin)
            current=service.authority.exchange(fresh,origin)
            service.authority.enable(current["owner_capability"],origin,current["context"],True)
            # A source-admin transition advances only the verified previous
            # generation; caller metadata can neither rewind nor jump it.
            for enabled,forged in ((False,0),(True,999999)):
                choices=copy.deepcopy(after);choices["browser_settings_enabled"]=enabled
                choices["_flightcheck"]["browser_settings_generation"]=forged
                after=source_apply(choices,"transition-"+str(enabled))
                generation+=1
                self.assertEqual(after["_flightcheck"]["browser_settings_generation"],generation)
                self.assertIs(after["browser_settings_enabled"],enabled)
            with self.assertRaises(ValueError):service.authority.validate(current["owner_capability"],origin,current["context"],"owner")
            invalid=copy.deepcopy(after);invalid["browser_settings_enabled"]="false"
            with self.assertRaises(ValueError):engine.configuration(root,invalid)
            config=root/engine.CONFIG;config.write_bytes(config.read_bytes()+b" ")
            with self.assertRaises(ValueError):engine.configuration(root,after)
