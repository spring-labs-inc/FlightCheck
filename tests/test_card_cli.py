"""Exercise the real installed wheel's card commands and retained project helpers."""

import json
import os
from pathlib import Path
import signal
import subprocess
import time
import unittest
from urllib.parse import urljoin
from urllib.request import urlopen

import test_card_startup as startup
import test_terminal_installer as terminal


class CardCliTests(unittest.TestCase):
    setUpClass = classmethod(terminal.TerminalInstallerTests.setUpClass.__func__)
    install_tool = classmethod(terminal.TerminalInstallerTests.install_tool.__func__)
    git = terminal.TerminalInstallerTests.git
    save_config = terminal.TerminalInstallerTests.save_config
    files = terminal.TerminalInstallerTests.files
    cli = terminal.TerminalInstallerTests.cli
    plan = terminal.TerminalInstallerTests.plan
    apply = terminal.TerminalInstallerTests.apply
    fake_ssh = startup.StartupTests.fake_ssh
    stop_forwarders = startup.StartupTests.stop_forwarders
    runtime_environment = terminal.TerminalInstallerTests.runtime_environment
    runtime_wrapper = terminal.TerminalInstallerTests.runtime_wrapper
    select_runtime_fixture = terminal.TerminalInstallerTests.select_runtime_fixture

    def setUp(self):
        terminal.TerminalInstallerTests.setUp(self)
        self.addCleanup(self.stop_cards)

    def stop_cards(self):
        for path in Path(self.values['evidence_dir']).glob('status-card/*/tasks/*/endpoint.json'):
            try:
                os.kill(json.loads(path.read_text())['pid'], signal.SIGTERM)
            except ProcessLookupError:
                pass

    def details(self):
        code="import sys;from pathlib import Path;sys.path.insert(0,'.flightcheck/status-card');import maintainer;print(maintainer.candidate(Path('.')))"
        candidate=subprocess.check_output([terminal.BASE_PYTHON,'-B','-c',code],cwd=self.project,env=self.environ,text=True).strip()
        stages=('Plan','Implement','Cheap Tests','Interactive UI Approval','Independent Code Review',
                'Authoritative Gates','Skeptical Evidence Review','Final Verdict','PR & Merge')
        data={'stages':{n:'current' if n=='Plan' else 'pending' for n in stages},'check_plan':['Native check'],
              'checks':[{'name':'Native check','candidate':candidate,'state':'pending','counts':{},'observed_at':'2026-11-16T00:00:00Z'}],
              'links_unavailable':{'issue':'Disposable artifact fixture.','pr':'No PR exists.'}}
        path=self.root/'details.json';path.write_text(json.dumps(data));return path

    def test_installed_local_cli_verifies_before_link_and_rejects_tampering(self):
        self.plan();self.apply()
        installed=self.files()
        prepared=self.cli('card','--project',self.project,'--task','test-change','--title','Installed wheel card',
                          '--details',self.details(),'--execution','local')
        self.assertEqual(prepared['publication'],'verified')
        self.assertIn(prepared['user_url'],prepared['footer'])
        asset_url = urljoin(prepared['user_url'], '/flightcheck-wordmark.svg')
        with urlopen(asset_url, timeout=5) as asset:
            self.assertEqual(asset.headers.get_content_type(), 'image/svg+xml')
            approved = terminal.PRODUCT / 'docs/flightcheck-wordmark-tm-dark.svg'
            self.assertEqual(asset.read(), approved.read_bytes())
        self.assertEqual(self.files(),installed)
        draft=self.root/'reply.txt';draft.write_text('Artifact check.\n\n'+prepared['footer'])
        checked=self.cli('card','check','--project',self.project,'--task','test-change','--execution','local','--reply-file',draft)
        self.assertEqual(checked['status'],'published')
        self.environ['SSH_CONNECTION']='controlled SSH worker context'
        unavailable=self.cli('card','--project',self.project,'--task','test-change',expected=1)
        self.assertEqual(unavailable['publication'],'verified')
        self.assertNotIn('http',unavailable['footer'])
        installed_logo = self.project / '.flightcheck/docs/flightcheck-wordmark-tm-dark.svg'
        installed_logo.write_bytes(b'<svg/>')
        rejected_logo = self.cli('card', '--project', self.project, '--task', 'test-change', expected=1)
        self.assertIn('Modified required status-card component', rejected_logo['error'])
        self.assertIn(installed_logo.name, rejected_logo['error'])
        installed_logo.write_bytes(approved.read_bytes())
        helper=self.project/'.flightcheck/status-card/reply.py'
        helper.write_text(helper.read_text()+"\nraise RuntimeError('must not execute modified helper')\n")
        rejected=self.cli('card','--project',self.project,'--task','test-change',expected=1)
        self.assertIn('Modified required status-card component',rejected['error'])
        self.assertNotIn('http',rejected['footer'])

    def test_configured_runtime_selection_ignores_path(self):
        selected, selected_marker, alternative, alternative_marker = self.select_runtime_fixture()
        pin = json.loads((self.project / ".flightcheck/distribution.json").read_text())
        config = json.loads((self.project / ".flightcheck/project.json").read_text())
        self.assertEqual(pin["runtime"]["requested"], str(selected))
        self.assertEqual(config["python"], str(selected))
        self.assertEqual(Path(self.environ["PATH"].split(os.pathsep)[0]), alternative.parent)
        self.assertNotEqual(Path(pin["runtime"]["observed"]["prefix"]), self.tool)
        installed = self.files()
        self.assertTrue(all(row["action"] == "unchanged" for row in self.plan()["operations"]))
        self.assertTrue(selected_marker.exists(), "Configured repeat must execute the selected runtime")
        selected_marker.unlink()
        result = self.cli("doctor", self.project)
        self.assertEqual(result["status"], "ready_for_client_probe")
        self.assertEqual(result["distribution"]["runtime"], pin["runtime"])
        self.assertTrue(selected_marker.exists(), "Doctor must execute the selected runtime")
        selected_marker.unlink()
        prepared = self.cli("card", "--project", self.project, "--task", "runtime-selection", "--title", "Runtime selection",
                            "--details", self.details(), "--execution", "local")
        self.assertEqual(prepared["publication"], "verified")
        self.assertIn(".flightcheck/status-card/reply.py", selected_marker.read_text())
        self.assertFalse(alternative_marker.exists())
        self.assertEqual(self.files(), installed)

    def test_configured_runtime_drift_refused_before_execution(self):
        for action in ("doctor", "card", "init"):
            with self.subTest(action=action):
                if action != "doctor":
                    self.setUp()  # Each surface uses an independent configured project.
                selected, selected_marker, alternative, alternative_marker = self.select_runtime_fixture()
                _, drift_marker = self.runtime_wrapper("drift", alternative, launcher=selected)
                before = self.files()
                if action == "card":
                    result = self.cli("card", "--project", self.project, "--task", "drifted-runtime",
                                      "--details", self.details(), "--execution", "local", expected=1)
                    self.assertEqual(result["status"], "unavailable")
                    self.assertNotIn("http", result["footer"])
                elif action == "doctor":
                    result = self.cli("doctor", self.project, expected=1)
                else:
                    result = self.cli("init", self.project, "--agent", "both", "--config", self.config,
                                      "--plan", self.plan_path, expected=1)
                self.assertFalse(any(marker.exists() for marker in (selected_marker, drift_marker, alternative_marker)),
                                 "Refused drift must not start an interpreter, even for a probe")
                self.assertIn("Pinned runtime bytes changed", result["error"])
                self.assertEqual(self.files(), before)

    def test_configured_runtime_missing_pin_refused_before_execution(self):
        for action in ("doctor", "init", "card"):
            with self.subTest(action=action):
                if action != "doctor":
                    self.setUp()  # Independent runtime and installed project for each entry point.
                selected, old_marker, alternative, alternative_marker = self.select_runtime_fixture()
                _, drift_marker = self.runtime_wrapper("drift", alternative, launcher=selected)
                pin_path = self.project / ".flightcheck/distribution.json"
                self.assertTrue(pin_path.is_file())
                pin_path.unlink()
                # Preserve the actual old private transaction records elsewhere;
                # no accessible installer journal may rescue the missing identity.
                private_state = Path(self.environ["FLIGHTCHECK_INSTALLER_STATE_DIR"])
                self.assertTrue(private_state.is_dir())
                private_state.rename(self.root / "retained-private-installer-state")
                self.assertFalse(private_state.exists())
                before = self.files()
                if action == "card":
                    arguments = ["card", "--project", self.project, "--task", "missing-runtime-pin",
                                 "--details", self.details(), "--execution", "local"]
                elif action == "doctor":
                    arguments = ["doctor", self.project]
                else:
                    arguments = ["init", self.project, "--agent", "both", "--config", self.config,
                                 "--plan", self.plan_path]
                run = subprocess.run([str(self.tool / "bin/flightcheck"), *map(str, arguments), "--json"],
                                     cwd=self.project, env=self.environ, capture_output=True, text=True, timeout=60)
                result = json.loads(run.stdout)
                self.assertFalse(any(marker.exists() for marker in (old_marker, drift_marker, alternative_marker)),
                                 "An installed project with missing integrity evidence must never start its runtime")
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn("Missing packaged FlightCheck distribution pin", result["error"])
                self.assertIn(".flightcheck/distribution.json", result["error"])
                if action == "card":
                    self.assertEqual(result["status"], "unavailable")
                    self.assertNotIn("http", result["footer"])
                self.assertEqual(self.files(), before)
                self.assertFalse(pin_path.exists())

    def test_installed_connect_needs_no_local_project_and_survives_cli_removal(self):
        self.plan();self.apply()
        details=self.details()
        self.fake_ssh()
        state=Path(self.values['evidence_dir'])/'status-card'
        self.environ.update(PATH=self.connector_env['PATH'],SSH_RECORDS=str(self.records),
                            FLIGHTCHECK_STATE_DIR=str(self.root/'connector-state'))
        removable=self.root/'removable-cli';self.install_tool(removable,self.wheel)
        import socket
        with socket.socket() as free:
            free.bind(('127.0.0.1',0));local_port=free.getsockname()[1]
        # The command runs in a directory without any local installation. Only
        # the remote project path is passed to the packaged SSH connector.
        command=[str(removable/'bin/flightcheck'),'card','connect','--ssh','worker-fixture',
                 '--checkout',str(self.project),'--task','test-change','--remote-python',terminal.BASE_PYTHON,
                 '--remote-state-dir',str(state),'--details',str(details),'--local-port',str(local_port),'--json']
        run=subprocess.run(command,cwd=self.root,env=self.environ,capture_output=True,text=True,timeout=60)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        connected=json.loads(run.stdout)
        self.assertEqual(connected['browser_reachability'],'verified')
        self.assertEqual(connected['browser_rendering'],'unobserved')
        subprocess.run([str(removable/'bin/python'),'-B','-m','pip','uninstall','-y','flightcheck'],
                       env=self.environ,check=True,capture_output=True)
        self.assertFalse((removable/'bin/flightcheck').exists())
        record_path = next((self.root/'connector-state').glob('connections/*/connection.json'))
        record = json.loads(record_path.read_text())
        helpers = Path(record['helper_directory'])
        self.assertTrue((helpers/'connect.py').is_file())
        # The packaged temporary source and CLI package are gone. The default
        # supervisor must still execute its bounded probes and own recovery.
        os.kill(record['pid'], signal.SIGTERM)
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            recovered = json.loads(record_path.read_text())
            if recovered['pid'] != record['pid']:
                break
            time.sleep(.1)
        self.assertNotEqual(recovered['pid'], record['pid'])
        self.assertEqual(recovered['user_url'], connected['user_url'])
        os.kill(recovered['pid'], 0)
        env=dict(self.environ,FLIGHTCHECK_STATE_DIR=str(state))
        run=subprocess.run([terminal.BASE_PYTHON,'-B',str(self.project/'.flightcheck/status-card/reply.py'),
                            'prepare','--task','test-change','--execution','remote'],
                           cwd=self.project,env=env,capture_output=True,text=True,timeout=20)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertEqual(json.loads(run.stdout)['footer'],connected['footer'])
        self.assertTrue((self.project/'.flightcheck/status-card/connect.py').is_file())


if __name__=='__main__':
    unittest.main()
