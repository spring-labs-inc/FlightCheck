"""Settings-only opener and owned transport boundaries; native opening is separate."""
import argparse
from http.client import HTTPConnection
import importlib.util
import json
import os
import signal
import subprocess
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from foundation_config_cases import ConfigurationCases

CARD = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1])) / "status-card"
sys.path.insert(0, str(CARD))
import settings_opener as opener
spec = importlib.util.spec_from_file_location("settings_connector_under_test", CARD / "connect.py")
connector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(connector)


class SettingsOpenerTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.allowed = True
        self.opened, self.minted = [], []
        self.origin = "http://127.0.0.1:31234"
        self.path = "/project/fixed/settings/"
        def mint():
            self.minted.append(1)
            return self.origin + self.path + "#bootstrap=" + "private-token-" * 4
        self.service = opener.SettingsOpener(self.origin, self.path, mint,
            authorize=lambda: self.allowed, open_browser=lambda url: self.opened.append(url) or True,
            clock=lambda: self.now, monotonic=lambda: self.now, expires_at=2000).start()
        self.addCleanup(self.service.close)

    def request(self, method="POST", body=b"{}", headers=None, path=opener.OPEN_PATH):
        values = {"Origin": self.origin, "Content-Type": "application/json", opener.ACTION_HEADER: "1"}
        values.update(headers or {})
        connection = HTTPConnection("127.0.0.1", self.service.server.server_port, timeout=3)
        try:
            connection.request(method, path, body=body if method=="POST" else None, headers=values)
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def test_private_open_status_only_and_exact_origin_preflight(self):
        code, raw, headers = self.request("OPTIONS", headers={"Access-Control-Request-Method":"POST",
            "Access-Control-Request-Headers":"content-type, x-flightcheck-settings-open"})
        self.assertEqual(code,204)
        self.assertEqual(headers['Access-Control-Allow-Origin'],self.origin)
        code, raw, _ = self.request()
        self.assertEqual((code,json.loads(raw)),(200,{"status":"opening_requested"}))
        self.assertEqual(len(self.opened),1)
        self.assertIn('#bootstrap=',self.opened[0])
        self.assertNotIn(b'private-token',raw)
        self.assertNotIn(b'bootstrap',raw)
        self.assertEqual(self.request("GET")[0],200)

    def test_interrupted_transport_allows_explicit_reconnect_preflight(self):
        def interrupted():
            raise OSError("transport interrupted")
        self.service.authorize=interrupted
        self.assertEqual(self.request("GET")[0],503)
        code,raw,headers=self.request("OPTIONS",headers={"Access-Control-Request-Method":"POST",
            "Access-Control-Request-Headers":"content-type, x-flightcheck-settings-open"})
        self.assertEqual(code,204)
        self.assertEqual(headers["Access-Control-Allow-Origin"],self.origin)
        self.assertEqual(self.request()[0],200)
        self.assertEqual(len(self.opened),1)

    def test_closed_during_mint_does_not_open_late_private_result(self):
        mint=self.service.mint
        def close_and_mint():
            self.service.close()
            return mint()
        self.service.mint=close_and_mint
        code,raw,_=self.request()
        self.assertEqual(code,403)
        self.assertEqual(self.opened,[])

    def test_wrong_origin_host_target_payload_and_headers_do_not_open(self):
        for kwargs in ({"headers":{"Origin":"http://localhost:31234"}},
                       {"headers":{"Host":"evil.invalid"}},
                       {"path":"http://127.0.0.1/settings/open"},
                       {"path":"/settings/other"},
                       {"body":b'{"url":"http://evil.invalid"}'},
                       {"headers":{opener.ACTION_HEADER:"0"}},
                       {"headers":{"Transfer-Encoding":"chunked"}}):
            with self.subTest(kwargs=kwargs):
                self.assertIn(self.request(**kwargs)[0],(400,403))
        self.assertEqual(self.minted,[])
        self.assertEqual(self.opened,[])

    def test_disabled_expired_and_revoked_scope_reject_all_actions(self):
        self.allowed=False
        for method in ('GET','POST','OPTIONS'):
            kwargs={'headers':{'Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'content-type, x-flightcheck-settings-open'}} if method=='OPTIONS' else {}
            self.assertEqual(self.request(method,**kwargs)[0],403)
        self.allowed=True;self.now=2000
        self.assertEqual(self.request()[0],403)
        self.assertEqual(self.opened,[])

    def test_rate_coalescing_and_no_unconfirmed_open_success(self):
        self.assertEqual(self.request()[0],200)
        self.assertEqual(self.request()[0],200)
        self.assertEqual(len(self.opened),1)
        for when in (1031,1062):
            self.now=when;self.assertEqual(self.request()[0],200)
        self.now=1093;self.assertEqual(self.request()[0],429)
        self.assertEqual(len(self.opened),3)
        self.now=1400;self.service.open_browser=lambda url:False
        code,raw,_=self.request();self.assertEqual(code,503)
        self.assertEqual(json.loads(raw)['reason'],'browser_open_unconfirmed')

    def test_fixed_private_destination_and_no_process_start_on_probe(self):
        self.service.mint=lambda:'http://evil.invalid/#bootstrap='+'x'*40
        self.assertEqual(self.request()[0],503)
        self.assertEqual(self.opened,[])
        self.assertEqual(self.request('GET')[0],200)
        self.assertEqual(self.opened,[])
        self.service.close()
        with self.assertRaises(OSError):self.request('GET')


class SettingsConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name);self.root.chmod(0o700)
        self.project='fixed-project';self.identity={'host':'worker','repository':'/worker/repo/.git'}
        self.args=argparse.Namespace(ssh='worker',checkout='/worker/repo',card_dir='status-card',remote_python='python3',remote_state_dir=None,settings_local_port=None,profile_context=self.identity)
        self.actions=[];self.children=[];self.route_up=False
        class Child:
            def __init__(child):child.pid=1234+len(self.children);child.stopped=False
            def poll(child):return 0 if child.stopped else None
            def terminate(child):child.stopped=True;self.route_up=False
            def wait(child,timeout=None):return 0
            def kill(child):child.terminate()
        def start(*args):
            child=Child();self.children.append(child);self.route_up=True;return child
        self.start=start
        def remote(args,action,**values):
            self.actions.append((action,values))
            if action=='prepare':return {'status':'available','project':self.project,'connection_identity':self.identity,'host_url':'http://127.0.0.1:42424/project/fixed/settings/'}
            if action in ('register','clear'):return {'status':'registered','project':self.project}
            if action=='mint':return {'status':'browser_bootstrap','project':self.project,'origin':values['origin'],'private_url':values['origin']+'/project/fixed/settings/#bootstrap='+'private-token-'*4}
            raise AssertionError(action)
        self.remote=remote

    def test_owned_settings_forward_reconnects_only_on_action_and_clears_own_registration(self):
        opened=[]
        with patch.object(connector,'settings_remote',side_effect=self.remote),patch.object(connector,'connection_state',return_value=self.root),patch.object(connector,'start_forward',side_effect=self.start) as forward,patch.object(connector,'settings_probe',side_effect=lambda *a,**k:self.route_up),patch.object(connector,'remember_profile'):
            service=connector.SettingsConnection(self.args,open_browser=lambda url:opened.append(url) or True)
            public=service.start()
            self.assertEqual(forward.call_count,1)
            self.assertNotIn('bootstrap',json.dumps(public))
            self.assertEqual(service.opener.readiness(),'ready')
            self.assertEqual(forward.call_count,1,'GET/probe must not repair transport')
            self.children[0].stopped=True;self.route_up=False
            code,result=service.open()
            self.assertEqual((code,result),(200,{'status':'opening_requested'}))
            self.assertEqual(forward.call_count,2)
            self.assertEqual(len(opened),1)
            record=json.loads((service.directory/'connection.json').read_text())
            self.assertNotIn('bootstrap',json.dumps(record))
            service.close()
            self.assertTrue(self.children[-1].stopped)
            self.assertTrue(any(action=='clear' for action,values in self.actions))

    def test_repeated_native_open_borrows_owner_without_new_forward_or_lease(self):
        opened=[]
        with patch.object(connector,'settings_remote',side_effect=self.remote),patch.object(connector,'connection_state',return_value=self.root),patch.object(connector,'start_forward',side_effect=self.start) as forward,patch.object(connector,'settings_probe',side_effect=lambda *a,**k:self.route_up),patch.object(connector,'remember_profile'):
            owner=connector.SettingsConnection(self.args,open_browser=lambda url:opened.append(url) or True)
            owner.start();self.addCleanup(owner.close)
            expiry=owner.record['expires_at']
            borrowed=connector.SettingsConnection(self.args)
            borrowed.start()
            self.assertFalse(borrowed.owned)
            self.assertEqual(borrowed.record['expires_at'],expiry)
            self.assertEqual(forward.call_count,1)
            self.assertEqual(borrowed.open(),(200,{'status':'opening_requested'}))
            self.assertEqual(len(opened),1)
            borrowed.close()
            self.assertFalse(self.children[0].stopped)
            self.assertFalse(any(action=='clear' for action,values in self.actions))
            owner.close()

    def test_wrong_saved_profile_is_checked_before_mutating_prepare(self):
        def wrong(args,action,**values):
            self.actions.append((action,values))
            return {'connection_identity':{'host':'other','repository':'/other/.git'}}
        with patch.object(connector,'settings_remote',side_effect=wrong):
            with self.assertRaises(ValueError):connector.SettingsConnection(self.args)
        self.assertEqual(len(self.actions),1)
        self.assertEqual(self.actions[0][0],'prepare')
        values=dict(self.actions[0][1]);self.assertGreater(values.pop('_timeout'),0)
        self.assertEqual(values,{'observe_only':True,'identity_only':True})

    def test_ssh_control_payload_is_private_stdin_and_failure_redacts_it(self):
        completed=argparse.Namespace(returncode=0,stdout=json.dumps({'status':'browser_bootstrap','private_url':'SECRET'}),stderr='')
        with patch.object(connector.subprocess,'run',return_value=completed) as run:
            data=connector.settings_remote(self.args,'mint',origin='http://127.0.0.1:3',connection_id='fixed')
            self.assertEqual(data['private_url'],'SECRET')
            self.assertNotIn('SECRET',repr(run.call_args))
            self.assertIn('connection_id',run.call_args.kwargs['input'])
        completed.returncode=1;completed.stderr='SECRET'
        with patch.object(connector.subprocess,'run',return_value=completed):
            with self.assertRaises(ValueError) as caught:connector.settings_remote(self.args,'mint')
        self.assertNotIn('SECRET',str(caught.exception))


class SettingsCLIContractTests(unittest.TestCase):
    config_fixture = ConfigurationCases.config_fixture
    config_module = ConfigurationCases.config_module
    config_git = ConfigurationCases.config_git

    def test_real_internal_cli_stdin_and_project_http_exchange(self):
        # Real source CLI/private backend listener, without pretending that this
        # local subprocess is SSH or a successful native browser observation.
        with self.config_fixture() as (area, root, engine, installed, cli, supplied):
            env=dict(self.config_env, FLIGHTCHECK_STATE_DIR=str(area/'connector-state'))
            command=[sys.executable, '-B', str(CARD.parent/'setup/install.py'), 'settings', str(root), '--connector-action']
            def rpc(action, **values):
                result=subprocess.run([*command,action],input=json.dumps(values),env=env,
                    capture_output=True,text=True,timeout=20)
                self.assertEqual(result.returncode,0,'Internal Settings CLI rejected '+action)
                return json.loads(result.stdout)
            observed=rpc('prepare',observe_only=True,identity_only=True)
            self.assertEqual(observed['status'],'available')
            self.assertIsNone(observed['host_url'])
            prepared=rpc('prepare')
            parsed=urlsplit(prepared['host_url'])
            origin=parsed.scheme+'://'+parsed.netloc
            endpoint_file=area/'state'/cli.sha(str(root).encode())[:24]/'settings/endpoint.json'
            endpoint=json.loads(endpoint_file.read_bytes())
            try:
                connection_id='connector-diagnostic-136'
                expiry=time.time()+300
                registration=dict(origin=origin,recovery_url='http://127.0.0.1:32123/settings/open',
                    connection_id=connection_id,lease_expires=expiry,entry_origin='http://127.0.0.1:32124')
                self.assertEqual(rpc('register',**registration)['status'],'registered')
                registration['entry_origin']='http://127.0.0.1:32125'
                rpc('register',**registration)
                private=rpc('mint',origin=origin,connection_id=connection_id)
                self.assertEqual(private['status'],'browser_bootstrap')
                self.assertEqual(private['project'],prepared['project'])
                self.assertEqual(private['origin'],origin)
                destination=urlsplit(private['private_url'])
                self.assertEqual(destination.path,parsed.path)
                bootstrap=parse_qs(destination.fragment)['bootstrap'][0]
                connection=HTTPConnection(parsed.hostname,parsed.port,timeout=5)
                try:
                    connection.request('POST',parsed.path+'api/exchange',body=json.dumps({'bootstrap':bootstrap}),
                        headers={'Origin':origin,'Content-Type':'application/json'})
                    response=connection.getresponse();exchanged=json.loads(response.read())
                    self.assertEqual(response.status,200)
                    self.assertEqual(exchanged['project'],prepared['project'])
                    self.assertIn('owner_capability',exchanged)
                finally:
                    connection.close()
                self.assertEqual(rpc('prepare',observe_only=True,identity_only=True)['host_url'],prepared['host_url'])
                self.assertEqual(rpc('clear',connection_id=connection_id)['status'],'cleared')
            finally:
                # This exact PID was spawned by this fixture's prepare call;
                # verify its private binding before terminating only that child.
                pid=endpoint['pid']
                process=subprocess.run(['ps','-ww','-p',str(pid),'-o','command='],capture_output=True,text=True,timeout=5)
                expected=str(endpoint_file.with_name('session.json'))
                if process.returncode==0 and '--serve-project-binding '+expected in process.stdout:
                    os.kill(pid,signal.SIGTERM)


if __name__=='__main__':unittest.main()
