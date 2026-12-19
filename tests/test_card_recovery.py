"""Public #140 recovery witnesses in isolated owned projects.

The SSH executable below is an explicit deterministic boundary fixture using
real loopback relay processes. It never qualifies an owner's SSH account,
browser-machine execution, native client or actual two-sided skill journey.
FLIGHTCHECK_PRODUCT_ROOT selects the original or current product unchanged.
"""

from concurrent.futures import ThreadPoolExecutor
import contextlib
import copy
import fcntl
import hashlib
import importlib.util
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest.mock import patch

from checkout_guard_cases import CheckoutCases, PRODUCT


class CardRecoveryTests(CheckoutCases, unittest.TestCase):
    @contextlib.contextmanager
    def flight(self, execution="local", prepare=True, legacy_helper=False, installed_settings=False,
               settings_enabled=True, work_links=True):
        with self.fixture():
            # Every fixture owns its clone index, Registry, state and services.
            # No test reads or changes the contributor's private default index.
            self.env.update(XDG_STATE_HOME=str(self.area / "xdg"))
            with patch_environment(self.env):
                shutil.copytree(PRODUCT / "status-card", self.root / "status-card")
                shutil.copytree(PRODUCT / "workflow/scripts", self.root / "workflow/scripts")
                if installed_settings:
                    for name, _, _ in json.loads((PRODUCT / "setup/manifest.json").read_text())["files"]:
                        destination = self.root / name
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(PRODUCT / name, destination)
                    self.git(self.root, "add", ".")
                self.git(self.root, "add", "status-card", "workflow")
                self.git(self.root, "commit", "-qm", "Pinned product helper fixture")
                self.base = self.git(self.root, "rev-parse", "HEAD")
                self.checkout = self.worktree(self.area / "flight", "topic")
                if legacy_helper:
                    shutil.copytree(self.checkout / "status-card", self.checkout / "legacy-card")
                    fixture = Path(__file__).parent / "fixtures/issue136-reply.py"
                    provenance = json.loads(fixture.with_suffix(".provenance.json").read_text())
                    self.assertEqual(hashlib.sha256(fixture.read_bytes()).hexdigest(), provenance["sha256"])
                    shutil.copyfile(fixture, self.checkout / "legacy-card/reply.py")
                if installed_settings:
                    self.install_settings_fixture(settings_enabled)
                if legacy_helper or installed_settings:
                    # These optional variants create only known fixture-owned
                    # files before adoption. Commit that setup explicitly;
                    # the normal dirty/untracked checkout guard stays enabled.
                    self.git(self.checkout, "add", "-A")
                    self.git(self.checkout, "commit", "-qm", "Known recovery boundary fixture setup")
                self.task = "flight-a"
                record = self.record(self.checkout, self.task)
                record.update(task=self.task, card=self.task)
                if not work_links:
                    record.update(issues=[], pull_requests=[])
                self.adopt(self.checkout, record)
                # Source-development flights retain their confirmed private
                # snapshot in the Registry; they are not copied installations.
                if not installed_settings:
                    (self.checkout / self.config.CONFIG).unlink()
                self.state_root = self.area / "flight-owned-state"
                self.env.update(FLIGHTCHECK_STATE_DIR=str(self.state_root),
                                FLIGHTCHECK_REGISTRY=str(self.registry.directory),
                                FLIGHTCHECK_FLIGHT=self.task, CODEX_THREAD_ID="session-1")
                self.details = self.area / "flight-details.json"
                stages = ("Plan", "Interactive UI Approval", "Implement", "Cheap Tests",
                          "Independent Code Review", "Authoritative Gates", "Skeptical Evidence Review",
                          "Final Verdict", "PR & Merge")
                self.details.write_text(json.dumps({
                    "checkout_binding": {"registry": str(self.registry.directory), "flight": self.task},
                    "stages": {name: "current" if name == "Cheap Tests" else
                               "completed" if name in ("Plan", "Interactive UI Approval", "Implement") else
                               "pending" for name in stages},
                    "check_plan": [], "checks": [], "checks_unavailable": "Isolated operational-recovery fixture.",
                    "links_unavailable": {"issue": "Synthetic project.", "pr": "No delivery."}}))
                self.details.chmod(0o600)
                self.evidence = self.area / "evidence"
                self.evidence.mkdir(mode=0o700, exist_ok=True)
                (self.evidence / "accepted-original.log").write_text("Retain this exact original evidence.\n")
                self.dispatch = self.area / "public-cli.py"
                # Replace only immutable package materialization. The public
                # card parser, shared helper and all recovery decisions run.
                self.dispatch.write_text(
                    "import contextlib,sys\nfrom pathlib import Path\n"
                    "sys.path.insert(0," + repr(str(PRODUCT / "src")) + ")\n"
                    "from flightcheck_cli import card,source\n"
                    "@contextlib.contextmanager\ndef pinned_source():\n"
                    " yield source.load_installer(Path(" + repr(str(PRODUCT / "setup/install.py")) + ")),"
                    "Path(" + repr(str(PRODUCT)) + "),None,None\n"
                    "card.installer=pinned_source\nraise SystemExit(card.main(sys.argv[1:]))\n")

                (self.area / "ssh-admission.lock").write_bytes(b"open\n")
                (self.area / "ssh-probes.lock").touch()
                try:
                    if prepare:
                        self.prepared = self.prepare(execution)
                        self.directory, = self.state_root.glob("*/tasks/" + self.task)
                    yield
                finally:
                    self.stop_owned_services()

    def stop_owned_services(self):
        # Fence new fixture SSH processes before stopping any of their owners.
        with (self.area / "ssh-admission.lock").open("r+b") as admission:
            fcntl.flock(admission, fcntl.LOCK_EX)
            admission.write(b"closed\n")
            admission.truncate()

        # Short-lived SSH processes keep a shared lock until exit, including
        # their final log write. Forwarding relays are stopped separately.
        with (self.area / "ssh-probes.lock").open("rb") as probes:
            fcntl.flock(probes, fcntl.LOCK_EX)

        # Stop supervisors before producers/listeners so no owned watchdog can
        # recreate resources while TemporaryDirectory removes fixture files.
        records = []
        for path in self.area.rglob("connection.json"):
            try:
                records.append(json.loads(path.read_text()))
            except (OSError, ValueError):
                pass
        for row in records:
            self.stop_owned_pid(row.get("supervisor_pid"))
        for path in self.area.rglob("monitor.json"):
            try:
                self.stop_owned_pid(json.loads(path.read_text()).get("pid"))
            except (OSError, ValueError):
                pass
        for row in records:
            self.stop_owned_pid(row.get("pid"))
        if hasattr(self, "ssh_records") and self.ssh_records.exists():
            for line in self.ssh_records.read_text().splitlines():
                row = json.loads(line)
                if "-N" in row["args"]:
                    self.stop_owned_pid(row["pid"])
        for path in self.area.rglob("endpoint.json"):
            try:
                self.stop_owned_pid(json.loads(path.read_text()).get("pid"))
            except (OSError, ValueError):
                pass

    def stop_owned_pid(self, pid):
        if not isinstance(pid, int):
            return
        # Process ownership depends on the fixture path beyond the terminal width.
        observed = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "uid=", "-o", "command="],
                                  capture_output=True, text=True).stdout.strip().split(maxsplit=1)
        if len(observed) != 2 or observed[0] != str(os.geteuid()) or str(self.area) not in observed[1]:
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            state = subprocess.run(["ps", "-p", str(pid), "-o", "stat="],
                                   capture_output=True, text=True).stdout.strip()
            if not state or state.startswith("Z"):
                return
            time.sleep(.03)
        self.fail("Owned fixture process did not finish after SIGTERM: " + str(pid))

    def prepare(self, execution, env=None):
        command = [sys.executable, "-B", str(self.checkout / "status-card/reply.py"),
                   "prepare", "--task", self.task, "--details", str(self.details),
                   "--session", "session-1", "--execution", execution]
        result = subprocess.run(command, cwd=self.checkout, env=env or self.env,
                                capture_output=True, text=True, timeout=25)
        self.assertIn(result.returncode, (0, 1), result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["publication"], "verified", data)
        return data

    def recover(self, machine="worker", project=None, env=None, extra=()):
        command = [sys.executable, "-B", str(self.dispatch), "recover", "--json",
                   "--machine", machine, "--project", str(project or self.checkout), *map(str, extra)]
        result = subprocess.run(command, cwd=project or self.checkout, env=env or self.env,
                                capture_output=True, text=True, timeout=45)
        self.assertIn(result.returncode, (0, 1), result.stdout + result.stderr)
        try:
            data = json.loads(result.stdout)
        except ValueError:
            self.fail("The public CLI did not return structured recovery output: " + result.stdout + result.stderr)
        return result.returncode, data

    def protected_flight_state(self):
        snapshot = json.loads((self.directory / "status.json").read_text())
        return {"stages": snapshot["stages"], "checks": snapshot["checks"],
                "candidate": snapshot["candidate"], "verdict": snapshot["verdict"],
                "details": self.details.read_bytes(), "registry": self.registry.path.read_bytes(),
                "evidence": (self.evidence / "accepted-original.log").read_bytes()}

    def browser_decision(self, value, task="flight-a", candidate="b" * 64, port=43101):
        result = subprocess.run([sys.executable, "-B", str(PRODUCT / "status-card/task_tab.py"),
                                 "--task", task, "--candidate", candidate,
                                 "--publication-port", str(port)], input=json.dumps(value),
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def exact_tab(self, **changes):
        value = {"id": "matching-tab", "url": "http://localhost:43102/task/flight-a/", "visible": False,
                 "endpoint_reached": True, "snapshot": {"snapshot": "live", "task": "flight-a",
                 "candidate": "b" * 64, "publicationPort": 43101, "completeness": {"ready": True}}}
        value.update(changes)
        return value

    def browser_fixture(self):
        """Simulate only the external SSH/opener boundary, with real processes."""
        browser = self.area / "browser-machine-without-source"
        browser.mkdir(exist_ok=True)
        binary = self.area / "browser-bin"
        binary.mkdir(exist_ok=True)
        self.ssh_records = self.area / "ssh-records.jsonl"
        ssh = binary / "ssh"
        ssh.write_text("#!" + sys.executable + "\n" + r'''import fcntl,json,os,socket,socketserver,subprocess,sys,threading
from pathlib import Path
args=sys.argv[1:]
try:
 admission=Path(os.environ['SSH_ADMISSION']).open('r+b')
except FileNotFoundError:
 raise SystemExit(255)
with admission:
 fcntl.flock(admission,fcntl.LOCK_EX)
 if admission.read()!=b'open\n':
  print('Fixture SSH admission closed',file=sys.stderr);raise SystemExit(255)
 if '-N' not in args:
  # Keep this descriptor alive through process exit and all fixture writes.
  active_probe=os.open(os.environ['SSH_PROBES'],os.O_RDONLY)
  fcntl.flock(active_probe,fcntl.LOCK_SH)
 with Path(os.environ['SSH_RECORDS']).open('a') as stream:stream.write(json.dumps({'pid':os.getpid(),'args':args})+'\n')
if '-G' in args:
 print('hostname fixture-worker\nuser fixture-user\nport '+os.environ.get('SSH_EFFECTIVE_PORT','2222'));raise SystemExit(0)
if os.environ.get('SSH_FAILURE')=='auth':
 print('Permission denied (publickey).',file=sys.stderr);raise SystemExit(255)
if os.environ.get('SSH_FAILURE')=='trust':
 print('Host key verification failed.',file=sys.stderr);raise SystemExit(255)
if '-N' not in args:
 print('debug1: Server host key: ssh-ed25519 SHA256:FixtureTrustedHost',file=sys.stderr)
 monitor_exit=os.environ.get('SSH_MONITOR_EXIT')
 monitor_task=os.environ.get('SSH_MONITOR_EXIT_TASK','')
 if monitor_exit and ' observe --task '+monitor_task in args[-1] and Path(monitor_exit).exists():
  try:Path(monitor_exit).unlink()
  except FileNotFoundError:pass
  else:
   print(json.dumps({'error_code':'wrong_task'}));raise SystemExit(0)
 barrier=os.environ.get('SSH_BARRIER')
 arm=os.environ.get('SSH_BARRIER_ARM')
 match=os.environ.get('SSH_BARRIER_MATCH','--connection-confirmation')
 if barrier and (not arm or Path(arm).exists()) and match in args[-1] and (not os.environ.get('SSH_BARRIER_TASK') or '--task '+os.environ['SSH_BARRIER_TASK'] in args[-1]):
  root=Path(barrier)
  try:root.mkdir()
  except FileExistsError:pass
  else:
   (root/'reached.json').write_text(json.dumps({'pid':os.getpid(),'command':args[-1]}))
   import time
   deadline=time.monotonic()+18
   while not (root/'release').exists() and time.monotonic()<deadline:time.sleep(.01)
   if not (root/'release').exists():raise SystemExit('Fixture boundary barrier timed out')
 run=subprocess.run(args[-1],shell=True,capture_output=True,text=True)
 if run.returncode==0 and 'recovery-targets' in args[-1]:
  order=os.environ.get('SSH_TARGET_ORDER')
  suppress=os.environ.get('SSH_SUPPRESS_TARGETS')
  if order or (suppress and Path(suppress).exists()):
   value=json.loads(run.stdout)
   if suppress and Path(suppress).exists():
    value['targets']=[]
   elif order:
    value['targets'].sort(key=lambda row: row['task'], reverse=order=='reverse')
   run.stdout=json.dumps(value)
 if os.environ.get('SSH_RESULTS'):
  with Path(os.environ['SSH_RESULTS']).open('a') as stream:stream.write(json.dumps({'args':args,'returncode':run.returncode,'stderr':run.stderr,'stdout':run.stdout})+'\n')
 if os.environ.get('SSH_FAILURE')=='identity' and run.returncode==0:
  value=json.loads(run.stdout);value['context']['host']='wrong-worker';print(json.dumps(value))
 else:sys.stdout.write(run.stdout)
 sys.stderr.write(run.stderr);raise SystemExit(run.returncode)
_,local,_,remote=args[args.index('-L')+1].split(':')
class Relay(socketserver.BaseRequestHandler):
 def handle(self):
  if os.environ.get('SSH_FORWARD_MODE')=='never-ready':
   self.request.recv(65536);self.request.sendall(b'HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n');return
  try:upstream=socket.create_connection(('127.0.0.1',int(remote)),timeout=2)
  except OSError:return
  def pump(source,target):
   try:
    while True:
     block=source.recv(65536)
     if not block:break
     target.sendall(block)
   except OSError:pass
   finally:
    try:target.shutdown(socket.SHUT_WR)
    except OSError:pass
  thread=threading.Thread(target=pump,args=(self.request,upstream),daemon=True);thread.start()
  pump(upstream,self.request);thread.join(2);upstream.close()
class Server(socketserver.ThreadingTCPServer):
 allow_reuse_address=True
 daemon_threads=True
with Server(('127.0.0.1',int(local)),Relay) as server:server.serve_forever()
''')
        ssh.chmod(0o700)
        opener = binary / "browser"
        opener.write_text("#!" + sys.executable + "\nimport json,os,sys\nfrom pathlib import Path\n"
                          "with Path(os.environ['BROWSER_REQUESTS']).open('a') as stream:"
                          "stream.write(json.dumps(sys.argv[1:])+'\\n')\n")
        opener.chmod(0o700)
        env = dict(self.env, PATH=str(binary) + os.pathsep + self.env["PATH"],
                   SSH_ADMISSION=str(self.area / "ssh-admission.lock"),
                   SSH_PROBES=str(self.area / "ssh-probes.lock"),
                   SSH_RECORDS=str(self.ssh_records), BROWSER_REQUESTS=str(self.area / "browser-requests.jsonl"),
                   SSH_RESULTS=str(self.area / "ssh-results.jsonl"),
                   BROWSER=str(opener), FLIGHTCHECK_STATE_DIR=str(self.area / "browser-state"))
        for key in ("FLIGHTCHECK_REGISTRY", "FLIGHTCHECK_FLIGHT", "CODEX_THREAD_ID",
                    "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "CODESPACES", "REMOTE_CONTAINERS"):
            env.pop(key, None)
        return browser, env

    def connected_browser(self):
        browser, env = self.browser_fixture()
        code, result = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
        self.assertEqual(code, 0, result)
        self.assertIn(result["status"], ("recovered", "already-connected"))
        return browser, env, result

    def connected_browser_without_opening(self, card_dir="status-card"):
        """Use delivered public connect setup before the first recovery open."""
        browser, env = self.browser_fixture()
        command = [sys.executable, "-B", str(self.dispatch), "connect", "--json",
                   "--ssh", "fixture-worker", "--checkout", str(self.checkout),
                   "--card-dir", card_dir, "--remote-python", sys.executable,
                   "--remote-state-dir", str(self.state_root), "--task", self.task]
        run = subprocess.run(command, cwd=browser, env=env,
                             capture_output=True, text=True, timeout=45)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["browser_reachability"], "verified")
        self.assertEqual(result["browser_rendering"], "unobserved")
        requests = self.area / "browser-requests.jsonl"
        self.assertFalse(requests.exists(), "Legacy connect setup must not itself open a browser")
        return browser, env, result

    def wait_endpoint(self, url, task, candidate, timeout=12):
        from urllib.parse import urlsplit
        route = urlsplit(url)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            connection = HTTPConnection("127.0.0.1", route.port, timeout=.5)
            try:
                connection.request("GET", route.path + "status.json")
                response = connection.getresponse()
                data = json.loads(response.read())
                if response.status == 200 and data.get("task") == task and data.get("candidate") == candidate:
                    return data
            except (OSError, ValueError):
                pass
            finally:
                connection.close()
            time.sleep(.05)
        self.fail("Fixture browser endpoint did not serve the exact task/candidate")

    def ssh_forwards(self):
        calls = [json.loads(line) for line in self.ssh_records.read_text().splitlines()]
        return [entry["args"][entry["args"].index("-L") + 1] for entry in calls if "-N" in entry["args"]]

    def wait_discovered_resume(self, requested_at, observations=1, *, after=0):
        results = self.area / "ssh-results.jsonl"
        deadline = time.monotonic() + 16
        while time.monotonic() < deadline:
            matches = 0
            for line in results.read_bytes()[after:].splitlines():
                try:
                    call = json.loads(line)
                    if call["returncode"] or "recovery-targets" not in call["args"][-1]:
                        continue
                    targets = json.loads(call["stdout"])["targets"]
                except ValueError:
                    continue
                matches += (not targets if requested_at is None else
                            any(row["task"] == self.task and row["requested_at"] == requested_at
                                for row in targets))
            if matches >= observations:
                return matches
            time.sleep(.05)
        self.fail("The browser watcher did not observe the exact worker resume request")

    def install_settings_fixture(self, enabled):
        """Install the real #136 backend into this disposable flight only."""
        path = self.root / "setup/install.py"
        spec = importlib.util.spec_from_file_location("recovery_settings_installer", path)
        self.settings_engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.settings_engine)
        values = self.config.snapshot(self.checkout)["values"]
        values.pop("_flightcheck", None)
        values["browser_settings_enabled"] = enabled
        (self.checkout / self.config.CONFIG).unlink()
        self.env["FLIGHTCHECK_INSTALLER_STATE_DIR"] = str(self.area / "installer-state")
        _, _, operations = self.settings_engine.plan_installation(
            self.root, self.checkout, self.settings_engine.load_manifest(), "codex", values)
        self.settings_engine.apply_plan(self.checkout, operations)
        sys.path.insert(0, str(PRODUCT / "src"))
        self.addCleanup(lambda: sys.path.remove(str(PRODUCT / "src")))
        from flightcheck_cli import cli, settings
        self.settings_cli, self.settings_backend = cli, settings

    def second_live_flight(self, browser_state=None):
        """Advertise a real second Registry-bound card, optionally connected."""
        neighbor = self.worktree(self.area / "live-neighbor", "live-neighbor-topic")
        self.configure(neighbor, evidence_dir=str(self.area / "neighbor-evidence"))
        record = self.record(neighbor, "flight-b")
        record.update(task="flight-b", card="flight-b", issues=[999], pull_requests=[])
        self.adopt(neighbor, record)
        (neighbor / self.config.CONFIG).unlink()
        details = self.area / "neighbor-details.json"
        data = json.loads(self.details.read_text())
        data["checkout_binding"] = {"registry": str(self.registry.directory), "flight": "flight-b"}
        details.write_text(json.dumps(data)); details.chmod(0o600)
        state = self.area / "neighbor-state"
        env = dict(self.env, FLIGHTCHECK_FLIGHT="flight-b", FLIGHTCHECK_STATE_DIR=str(state))
        run = subprocess.run([sys.executable, "-B", str(neighbor / "status-card/reply.py"),
                              "prepare", "--task", "flight-b", "--details", str(details),
                              "--session", "session-1", "--execution", "remote"],
                             cwd=neighbor, env=env, capture_output=True, text=True, timeout=25)
        self.assertIn(run.returncode, (0, 1), run.stdout + run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["publication"], "verified", result)
        self.wait_endpoint(result["host_url"], "flight-b", result["candidate"])
        if browser_state:
            deadline = time.monotonic() + 18
            while time.monotonic() < deadline:
                matches = [p for p in Path(browser_state).glob("connections/*/connection.json")
                           if json.loads(p.read_text()).get("task") == "flight-b"]
                if matches:
                    saved = json.loads(matches[0].read_text())
                    # establish writes a provisional record before supervise
                    # records its PID. Freeze only the fully started owner.
                    pids = (saved.get("pid"), saved.get("supervisor_pid"))
                    if all(isinstance(pid, int) and pid > 0 for pid in pids):
                        owned = True
                        for pid in pids:
                            observed = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "uid=", "-o", "command="],
                                                      capture_output=True, text=True).stdout.strip().split(maxsplit=1)
                            owned = owned and len(observed) == 2 and observed[0] == str(os.geteuid()) and str(self.area) in observed[1]
                        if owned:
                            self.wait_endpoint(saved["user_url"], "flight-b", result["candidate"])
                            current = json.loads(matches[0].read_text())
                            if (current.get("pid"), current.get("supervisor_pid")) == pids:
                                for pid in pids:
                                    os.kill(pid, 0)
                                result["connection_path"] = str(matches[0])
                                result["connection"] = current
                                break
                time.sleep(.05)
            else:
                self.fail("The advertised second flight never acquired its separate browser route")
        return neighbor, result

    def stop_connection(self, path):
        from urllib.parse import urlsplit
        record = json.loads(Path(path).read_text())
        self.stop_owned_pid(record["supervisor_pid"])
        self.stop_owned_pid(record["pid"])
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", urlsplit(record["user_url"]).port), timeout=.1):
                    time.sleep(.02)
            except OSError:
                return record
        self.fail("The stopped owned browser fixture did not release its recorded port")

    def wait_browser_monitor_release(self, record):
        deadline = time.monotonic() + 16
        while time.monotonic() < deadline:
            with (record.parent / "monitor.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    pass
            time.sleep(.05)
        self.fail("The old monitor did not release its flight lock")

    def wait_boundary(self, directory, process=None):
        deadline = time.monotonic() + 14
        while time.monotonic() < deadline:
            reached = directory / "reached.json"
            if reached.exists():
                return json.loads(reached.read_text())
            if process is not None and process.poll() is not None:
                out, error = process.communicate()
                self.fail("The public operation exited before reaching its real boundary: " + out + error)
            time.sleep(.01)
        self.fail("The public operation never reached its requested SSH boundary")

    def settings_card_entry(self, browser, env):
        """One cross-version entry adapter for the Settings timing witness.

        #140 MUST use raw public recovery. The frozen #136 baseline has no
        recovery command; its delivered public card connect already starts
        the same real SettingsConnection and protected mint path. Only entry
        arguments differ. Results, authority and assertions are not adapted.
        """
        if (PRODUCT / "status-card/recovery.py").is_file():
            code, result = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
            commands = [json.loads(line)["args"][-1] for line in self.ssh_records.read_text().splitlines()]
            self.assertTrue(any("recovery-targets" in command for command in commands),
                            "The current product must actually use public recovery discovery")
            return code, result
        # A missing helper is not a general fallback or a skip. Accept only
        # the exact delivered baseline parser retained with fixture provenance.
        fixture = Path(__file__).parent / "fixtures/issue136-reply.provenance.json"
        legacy = json.loads(fixture.read_text())
        self.assertEqual(legacy["commit"], "1b28ecdf3decc2181d1a9d78f92b6741fcdf3296")
        self.assertEqual(hashlib.sha256((PRODUCT / "status-card/reply.py").read_bytes()).hexdigest(), legacy["sha256"])
        command = [sys.executable, "-B", str(self.dispatch), "connect", "--json",
                   "--ssh", "fixture-worker", "--checkout", str(self.checkout),
                   "--card-dir", ".flightcheck/status-card", "--remote-python", sys.executable,
                   "--remote-state-dir", str(self.state_root), "--task", self.task]
        run = subprocess.run(command, cwd=browser, env=env, capture_output=True, text=True, timeout=45)
        self.assertIn(run.returncode, (0, 1), run.stdout + run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_one_routine(self):
        with self.flight():
            before = self.protected_flight_state()
            code, recovered = self.recover()
            self.assertEqual(code, 0, recovered)
            self.assertEqual(recovered["status"], "already-connected")
            self.assertEqual(recovered["recovery"]["routine"], self.prepared["recovery"]["routine"])
            self.assertEqual(self.protected_flight_state(), before,
                             "Operational recovery must not start work or change stages, checks, verdict or evidence")

    def test_exact_flight(self):
        with self.flight():
            neighbor = self.worktree(self.area / "neighbor", "neighbor-topic")
            (neighbor / "owner.txt").write_text("Keep this unrelated unfinished work.\n")
            before = self.preserved_state(neighbor)
            code, found = self.recover()
            self.assertEqual(code, 0, found)
            self.assertEqual(found["task"], self.task)
            self.assertEqual(found["candidate"], self.prepared["candidate"])
            code, wrong = self.recover(extra=("--task", "unrelated-task"))
            self.assertEqual((code, wrong["status"]), (1, "blocked"))
            self.assertNotIn("http", wrong["footer"])
            self.assertEqual(self.preserved_state(neighbor), before)
            # A retired caller's state root cannot hide the selected flight's
            # canonical clone locator or replace its checkout with a neighbor.
            stale_env = dict(self.env, FLIGHTCHECK_STATE_DIR=str(self.area / "old-flight-state"))
            code, current = self.recover(env=stale_env)
            self.assertEqual(code, 0, current)
            self.assertEqual((current["task"], current["candidate"]), (self.task, self.prepared["candidate"]))

    def test_capability_layers(self):
        opened = self.browser_decision({"tabs": None, "can_open": True})
        self.assertEqual(opened["action"], "open", opened)
        self.assertEqual(opened["browser_reachability"], "unobserved")
        self.assertEqual(opened["browser_rendering"], "unobserved")
        queued = self.browser_decision({"tabs": None, "can_open": True,
                                        "activation": {"status": "queued", "url": "http://localhost:43102/task/flight-a/",
                                                       "candidate": "b" * 64}})
        self.assertEqual(queued["action"], "requested")
        self.assertIsNone(queued["user_url"])
        self.assertEqual(queued["browser_rendering"], "unobserved")
        denied = self.browser_decision({"tabs": None, "can_open": False})
        self.assertEqual(denied["action"], "fallback")
        self.assertEqual(denied["native_open"], "unavailable")

    def test_browser_handoff(self):
        with self.flight("remote"):
            before = self.protected_flight_state()
            code, blocked = self.recover()
            self.assertEqual((code, blocked["status"]), (1, "blocked"))
            self.assertEqual(blocked["publication"], "verified")
            self.assertEqual(blocked["failed_layer"], "browser-machine-execution")
            self.assertEqual(blocked["next_action"]["codex"], "$flightcheck-card")
            self.assertEqual(blocked["next_action"]["claude"], "/flightcheck-card")
            self.assertEqual(blocked["next_action"]["selection"],
                             {"checkout": str(self.checkout), "task": self.task})
            self.assertEqual(self.protected_flight_state(), before)

    def test_machine_roles(self):
        with self.flight("remote"):
            code, worker = self.recover()
            self.assertEqual((code, worker["layers"]["local_execution"]), (1, "worker"))
            self.assertEqual(worker["layers"]["ssh_profile"], "browser-machine-owned")
            self.assertEqual(worker["browser_rendering"], "unobserved")
            self.assertNotIn("http", worker["footer"])
            guidance = worker["guidance"]
            self.assertIn("SSH-backed", guidance)
            self.assertIn("local session", guidance)
            self.assertIn("machine displaying the browser", guidance)

    def test_connector_startup(self):
        with self.flight("remote"):
            browser, env = self.browser_fixture()
            code, result = self.recover("browser", browser, env)
            self.assertEqual((code, result["status"]), (1, "blocked"))
            self.assertNotIn("http", result["footer"])
            self.assertEqual(result.get("browser_rendering"), "unobserved", result)
            self.assertFalse((browser / ".flightcheck").exists())
            self.assertFalse((browser / ".git").exists())
            code, started = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
            self.assertEqual(code, 0, started)
            self.assertEqual(started["browser_reachability"], "verified")
            self.assertEqual(started["browser_rendering"], "unobserved")
            self.assertEqual(started["ssh_profile"]["hostname"], "fixture-worker")
            self.assertEqual(started["ssh_profile"]["user"], "fixture-user")
            self.assertEqual(int(started["ssh_profile"]["port"]), 2222)
            processes = list((self.area / "browser-state").glob("connections/*/connection.json"))
            self.assertEqual(len(processes), 1)
            saved = json.loads(processes[0].read_text())
            os.kill(saved["pid"], 0)
            self.assertNotEqual(started["user_url"], started["host_url"])

    def test_connector_lifecycle(self):
        with self.flight():
            endpoint = json.loads((self.directory / "endpoint.json").read_text())
            before = self.protected_flight_state()
            self.stop_owned_pid(endpoint["pid"])
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=.1):
                        time.sleep(.03)
                except OSError:
                    break
            else:
                self.fail("Owned fixture listener did not stop")
            code, restored = self.recover()
            self.assertEqual(code, 0, restored)
            after = json.loads((self.directory / "endpoint.json").read_text())
            self.assertNotEqual(after["pid"], endpoint["pid"])
            self.assertEqual(after["port"], endpoint["port"])
            self.assertEqual(restored["candidate"], before["candidate"])
            self.assertEqual(self.protected_flight_state(), before)
            # This is worker-listener timing, not browser connector lifecycle.

    def test_fully_stopped_browser_connector_uses_saved_profile(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            old = json.loads(record_path.read_text())
            profiles = list((self.area / "browser-state/connection-profiles").glob("*.json"))
            self.assertEqual(len(profiles), 1)
            profile = profiles[0].read_bytes()
            # These are real fixture processes. Stop both supervisor and SSH;
            # a surviving watchdog cannot supply a false full-stop witness.
            self.stop_owned_pid(old["supervisor_pid"])
            self.stop_owned_pid(old["pid"])
            from urllib.parse import urlsplit
            port = urlsplit(first["user_url"]).port
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.1):
                        time.sleep(.03)
                except OSError:
                    break
            else:
                self.fail("Fully stopped fixture connector still serves its port")
            # No task, checkout, alias, URL, state path or port is supplied.
            code, resumed = self.recover("browser", browser, env)
            self.assertEqual(code, 0, resumed)
            now = json.loads(record_path.read_text())
            self.assertNotEqual(now["pid"], old["pid"])
            self.assertNotEqual(now["supervisor_pid"], old["supervisor_pid"])
            self.assertEqual(resumed["footer"], first["footer"])
            self.assertEqual(resumed["candidate"], first["candidate"])
            self.assertEqual(resumed["browser_rendering"], "unobserved")
            self.assertEqual(profiles[0].read_bytes(), profile)
            self.wait_endpoint(resumed["user_url"], self.task, first["candidate"])
            code, repeated = self.recover("browser", browser, env)
            self.assertEqual(code, 0, repeated)
            self.assertEqual(json.loads(record_path.read_text())["pid"], now["pid"])
            self.assertEqual(repeated["footer"], first["footer"])

    def test_watcher_restarts_same_flight_after_monitor_release(self):
        for fresh_request in (False, True):
            with self.subTest(fresh_request=fresh_request), self.flight("remote"), contextlib.ExitStack() as cleanup:
                browser, env = self.browser_fixture()
                leave_monitor = self.area / "end-old-monitor"
                suppress = self.area / "suppress-discovery-targets"
                boundary = self.area / "resume-before-confirmation"
                arm_boundary = self.area / "arm-resume-before-confirmation"
                env.update(SSH_MONITOR_EXIT=str(leave_monitor), SSH_SUPPRESS_TARGETS=str(suppress),
                           SSH_BARRIER=str(boundary), SSH_BARRIER_ARM=str(arm_boundary))
                code, first = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
                self.assertEqual((code, first.get("discovery")), (0, "active"), first)
                record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
                profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
                old = json.loads(record_path.read_text())
                cleanup.callback(self.stop_owned_pid, old["supervisor_pid"])
                requests_path = self.area / "browser-requests.jsonl"
                opening = requests_path.read_bytes()
                forward, = self.ssh_forwards()
                monitor_path = self.directory / "monitor.json"

                resumed = self.prepare("remote")
                request = json.loads(monitor_path.read_text())["recovery"]
                self.assertEqual((request["task"], request["candidate"]), (self.task, resumed["candidate"]))
                self.wait_discovered_resume(request["requested_at"])
                with (record_path.parent / "monitor.lock").open("a") as lock:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(json.loads(record_path.read_text())["supervisor_pid"], old["supervisor_pid"])
                self.assertEqual(self.ssh_forwards(), [forward])

                # Retain the observed request across release in the first
                # branch. The second delivers a distinct request after release.
                if fresh_request:
                    suppress.touch()
                    self.wait_discovered_resume(None)
                leave_monitor.touch()
                if fresh_request:
                    self.wait_browser_monitor_release(record_path)
                    resumed = self.prepare("remote")
                    fresh = json.loads(monitor_path.read_text())["recovery"]
                    self.assertGreater(fresh["requested_at"], request["requested_at"])
                    request = fresh
                    arm_boundary.touch()
                    suppress.unlink()
                    try:
                        self.wait_boundary(boundary)
                        with (record_path.parent / "monitor.lock").open("a") as lock:
                            with self.assertRaises(BlockingIOError):
                                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        self.assertEqual(json.loads(record_path.read_text()), old)
                        self.assertEqual(self.ssh_forwards(), [forward, forward])
                        self.assertEqual(json.loads(monitor_path.read_text())["recovery"], request)
                        code, concurrent = self.recover("browser", browser, env, ("--profile", profile.stem, "--resume-once"))
                        self.assertEqual((code, concurrent["status"], concurrent["connections"]), (0, "idle", []), concurrent)
                        self.assertEqual(self.ssh_forwards(), [forward, forward])
                    finally:
                        if boundary.exists():
                            (boundary / "release").touch()

                deadline = time.monotonic() + 18
                while time.monotonic() < deadline:
                    current = json.loads(record_path.read_text())
                    if current["supervisor_pid"] != old["supervisor_pid"]:
                        break
                    time.sleep(.05)
                else:
                    self.fail("The surviving watcher missed the exact request after its old monitor stopped")

                self.assertFalse(leave_monitor.exists())
                os.kill(old["supervisor_pid"], 0)
                self.assertEqual(current["request_at"], request["requested_at"])
                self.assertNotEqual(current["pid"], old["pid"])
                self.assertEqual((current["user_url"], current["candidate"]),
                                 (first["user_url"], resumed["candidate"]))
                self.wait_endpoint(first["user_url"], self.task, resumed["candidate"])
                if fresh_request:
                    code, replay = self.recover("browser", browser, env, ("--profile", profile.stem, "--resume-once"))
                    self.assertEqual((code, replay["status"], replay["connections"]), (0, "idle", []), replay)
                self.wait_discovered_resume(request["requested_at"], observations=3)
                self.assertEqual(self.ssh_forwards(), [forward, forward])
                self.assertEqual(requests_path.read_bytes(), opening)

    def test_watcher_restores_saved_route_after_neighbor_state_denial(self):
        with self.flight("remote"), contextlib.ExitStack() as cleanup:
            browser, env = self.browser_fixture()
            leave_monitor = self.area / "end-correct-monitor"
            env.update(SSH_MONITOR_EXIT=str(leave_monitor), SSH_MONITOR_EXIT_TASK=self.task,
                       SSH_TARGET_ORDER="reverse")
            code, first = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
            self.assertEqual((code, first.get("discovery")), (0, "active"), first)
            record, = (self.area / "browser-state/connections").glob("*/connection.json")
            original = json.loads(record.read_text())
            cleanup.callback(self.stop_owned_pid, original["supervisor_pid"])
            neighbor, second = self.second_live_flight(env["FLIGHTCHECK_STATE_DIR"])
            neighbor_record = Path(second["connection_path"])
            neighbor_bytes = neighbor_record.read_bytes()
            neighbor_route = second["connection"]["user_url"]
            neighbor_record.parent.chmod(0o750)
            cleanup.callback(neighbor_record.parent.chmod, 0o700)

            neighbor_env = dict(self.env, FLIGHTCHECK_FLIGHT="flight-b",
                                FLIGHTCHECK_STATE_DIR=str(self.area / "neighbor-state"))
            moved = subprocess.run(
                [sys.executable, "-B", str(neighbor / "status-card/reply.py"), "prepare",
                 "--task", "flight-b", "--details", str(self.area / "neighbor-details.json"),
                 "--session", "session-1", "--execution", "remote"],
                cwd=neighbor, env=neighbor_env, capture_output=True, text=True, timeout=25,
            )
            self.assertEqual(json.loads(moved.stdout)["publication"], "verified", moved.stdout)
            starts = self.ssh_forwards()
            self.assertEqual(len(starts), 2)
            opening_path = self.area / "browser-requests.jsonl"
            opening = opening_path.read_bytes()
            result = self.prepare("remote")
            request = json.loads((self.directory / "monitor.json").read_text())["recovery"]
            results_path = self.area / "ssh-results.jsonl"
            self.wait_discovered_resume(request["requested_at"])
            observations = (json.loads(line) for line in results_path.read_text().splitlines())
            matching = [
                [target["task"] for target in poll["targets"]]
                for observation in observations
                if "recovery-targets" in observation["args"][-1] and observation["returncode"] == 0
                for poll in (json.loads(observation["stdout"]),)
                if any(target["task"] == self.task and target["requested_at"] == request["requested_at"]
                       for target in poll["targets"])
            ]
            self.assertIn(["flight-b", self.task], matching)
            with (record.parent / "monitor.lock").open("a") as lock:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.ssh_forwards(), starts)
            self.assertEqual(json.loads(record.read_text()), original)

            leave_monitor.touch()
            deadline = time.monotonic() + 18
            while time.monotonic() < deadline:
                replacement = json.loads(record.read_text())
                if replacement["supervisor_pid"] != original["supervisor_pid"]:
                    break
                time.sleep(.05)
            else:
                self.fail("The healthy retained request was starved by the earlier nonprivate neighbor")
            self.assertEqual(replacement["request_at"], request["requested_at"])
            self.wait_endpoint(first["user_url"], self.task, result["candidate"])
            after = results_path.stat().st_size
            self.wait_discovered_resume(request["requested_at"], observations=2, after=after)
            self.assertEqual(self.ssh_forwards(), [*starts, starts[0]])
            self.assertEqual(opening_path.read_bytes(), opening)
            self.assertEqual(neighbor_record.parent.stat().st_mode & 0o777, 0o750)
            self.assertEqual(neighbor_record.read_bytes(), neighbor_bytes)
            self.wait_endpoint(neighbor_route, "flight-b", second["candidate"])

    def test_manual_route_reconciliation_does_not_authorize_later_watcher(self):
        with self.flight("remote"), contextlib.ExitStack() as cleanup:
            browser, env = self.browser_fixture()
            leave_monitor = self.area / "end-old-monitor"
            suppress = self.area / "suppress-discovery-targets"
            env.update(SSH_MONITOR_EXIT=str(leave_monitor), SSH_SUPPRESS_TARGETS=str(suppress))
            code, first = self.recover("browser", browser, env, ("--ssh", "fixture-worker", "--reconcile-route"))
            self.assertEqual((code, first.get("discovery")), (0, "active"), first)
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            saved = json.loads(record_path.read_text())
            cleanup.callback(self.stop_owned_pid, saved["supervisor_pid"])
            requests_path = self.area / "browser-requests.jsonl"
            opening = requests_path.read_bytes()
            forward, = self.ssh_forwards()
            moves = []

            def move_worker_listener(port):
                endpoint = self.directory / "endpoint.json"
                # Model an authorized worker-side move of the listener. The
                # browser retains its owned forward record across this move.
                # Keep the fixture's producer from restarting the old listener
                # or replacing the snapshot while this deliberate move is made.
                program = textwrap.dedent("""
                    import sys
                    from pathlib import Path

                    sys.path.insert(0, "status-card")
                    import maintainer
                    import reply

                    directory = Path(sys.argv[1])
                    port = int(sys.argv[2])
                    snapshot = directory / "status.json"
                    route = directory / "reply-route.json"
                    data = maintainer.read_task(snapshot)
                    endpoint = maintainer.start_listener(snapshot, data, port)
                    previous = maintainer.read_json(route)
                    moved = reply.route_record(previous, data["task"],
                                              maintainer.card_url(data["task"], endpoint["port"]),
                                              "remote", None, previous["context"], reconcile=True)
                    moved["checkout"] = previous["checkout"]
                    moved.pop("route_verification", None)
                    maintainer.write_json(directory / "endpoint.json", endpoint)
                    maintainer.write_json(route, moved)
                """)
                with contextlib.ExitStack() as locks:
                    for name in ("reply.lock", "listener.lock", "card.lock"):
                        lock = locks.enter_context((self.directory / name).open("a"))
                        fcntl.flock(lock, fcntl.LOCK_EX)
                    monitor = json.loads((self.directory / "monitor.json").read_text())
                    self.assertIsInstance(monitor["pid"], int)
                    # This is fixture-only ownership administration. Quiesce
                    # its producer until the real explicit command restarts it.
                    self.stop_owned_pid(monitor["pid"])
                    self.stop_owned_pid(json.loads(endpoint.read_text())["pid"])
                    result = subprocess.run([sys.executable, "-B", "-c", program, str(self.directory), str(port)],
                                            cwd=self.checkout, env=self.env, capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                changed = json.loads(endpoint.read_text())["port"]
                moves.append({"fixture_move": {"port": changed, "stopped_monitor": monitor["pid"]}})
                return changed

            def prepare_after_move():
                prepared = self.prepare("remote")
                monitor = json.loads((self.directory / "monitor.json").read_text())
                self.assertNotEqual(monitor["pid"], moves[-1]["fixture_move"]["stopped_monitor"])
                moves[-1]["single_explicit_prepare"] = prepared
                if report := os.environ.get("FLIGHTCHECK_REPORT_DIR"):
                    (Path(report) / "manual-route-single-invocation.json").write_text(json.dumps(moves, indent=2) + "\n")
                return prepared

            suppress.touch()
            self.wait_discovered_resume(None)
            leave_monitor.touch()
            self.wait_browser_monitor_release(record_path)
            changed = move_worker_listener(0)
            self.assertNotEqual(changed, saved["remote_port"])
            moved = prepare_after_move()
            self.assertEqual(moved["host_url"], f"http://127.0.0.1:{changed}/task/{self.task}/")
            request_path = self.directory / "monitor.json"
            request = json.loads(request_path.read_text())["recovery"]
            suppress.unlink()
            self.wait_discovered_resume(request["requested_at"], observations=2)
            self.assertEqual(self.ssh_forwards(), [forward])
            self.assertEqual(json.loads(record_path.read_text()), saved)

            suppress.touch()
            prior_observations = (self.area / "ssh-results.jsonl").stat().st_size
            self.wait_discovered_resume(None, after=prior_observations)
            move_worker_listener(saved["remote_port"])
            current = prepare_after_move()
            suppress.unlink()
            self.wait_endpoint(first["user_url"], self.task, current["candidate"])
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                replacement = json.loads(record_path.read_text())
                if replacement["supervisor_pid"] != saved["supervisor_pid"] and replacement["remote_port"] == saved["remote_port"]:
                    break
                time.sleep(.05)
            else:
                self.fail("The preserved route never confirmed a new owner under the original worker port. "
                          + (record_path.parent / "monitor.log").read_text()[-1500:])
            self.assertEqual(self.ssh_forwards(), [forward, forward])
            suppress.touch()
            self.stop_connection(record_path)
            changed = move_worker_listener(0)
            self.assertNotEqual(changed, saved["remote_port"])
            current = prepare_after_move()
            manual_env = {key: value for key, value in env.items() if key != "SSH_SUPPRESS_TARGETS"}
            code, reconciled = self.recover("browser", browser, manual_env,
                                            ("--profile", profile.stem, "--reconcile-route"))
            self.assertEqual((code, reconciled["user_url"], reconciled["candidate"]),
                             (0, first["user_url"], current["candidate"]), reconciled)
            self.assertEqual(json.loads(record_path.read_text())["remote_port"], changed)
            changed_forward = f"127.0.0.1:{saved['local_port']}:127.0.0.1:{changed}"
            self.assertEqual(self.ssh_forwards(), [forward, forward, changed_forward])
            self.assertEqual(requests_path.read_bytes(), opening)

    def test_opt_in_cold_resume_with_saved_profile(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            saved_profile = profile.read_bytes()
            requests_path = self.area / "browser-requests.jsonl"
            opening = requests_path.read_bytes()
            self.assertEqual(len(opening.splitlines()), 1)
            self.assertFalse((browser / ".git").exists())
            self.assertFalse((browser / ".flightcheck").exists())
            scheduled = ("--profile", profile.stem, "--resume-once")
            old = self.stop_connection(record_path)
            forward = f"127.0.0.1:{old['local_port']}:127.0.0.1:{old['remote_port']}"

            for cycle in (1, 2):
                if cycle == 2:
                    (self.checkout / "existing.txt").write_text("A new candidate on the same flight.\n")
                prepared = self.prepare("remote")
                self.assertEqual(prepared["candidate"] == first["candidate"], cycle == 1)
                self.assertEqual(self.ssh_forwards(), [forward] * cycle)
                # The scheduler's invocation enters the public card CLI, with
                # the profile only and no browser-side project or flight chat.
                code, resumed = self.recover("browser", browser, env, scheduled)
                self.assertEqual((code, resumed["status"]), (0, "resumed"), resumed)
                self.assertEqual(resumed["connections"], [
                    {"candidate": prepared["candidate"], "task": self.task, "user_url": first["user_url"]}])
                self.assertEqual(resumed["browser_reachability"], "verified")
                self.assertEqual(resumed["browser_rendering"], "unobserved")
                self.wait_endpoint(first["user_url"], self.task, prepared["candidate"])
                current = json.loads(record_path.read_text())
                self.assertNotEqual(current["pid"], old["pid"])
                self.assertNotEqual(current["supervisor_pid"], old["supervisor_pid"])
                self.assertEqual(profile.read_bytes(), saved_profile)
                self.assertEqual(requests_path.read_bytes(), opening)

                old = self.stop_connection(record_path)
                # Remove the new lock holder as well. An idle replay now
                # proves the consumed request is durable across full stops.
                code, idle = self.recover("browser", browser, env, scheduled)
                self.assertEqual((code, idle["status"], idle["connections"]), (0, "idle", []), idle)
                self.assertEqual(self.ssh_forwards(), [forward] * (cycle + 1))
                self.assertEqual(requests_path.read_bytes(), opening)

    def test_automatic_resume_preserves_verified_route_and_browser_intent(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            saved_profile = profile.read_bytes()
            requests_path = self.area / "browser-requests.jsonl"
            opening = requests_path.read_bytes()
            saved = json.loads(record_path.read_text())
            initial_forwards = self.ssh_forwards()

            monitor_path = self.directory / "monitor.json"
            monitor = json.loads(monitor_path.read_text())
            self.assertEqual(monitor["recovery"]["candidate"], first["candidate"])
            monitor["recovery"]["candidate"] = "0" * 64
            monitor_path.write_text(json.dumps(monitor))
            code, stale = self.recover("browser", browser, env, ("--profile", profile.stem))
            self.assertEqual((code, stale["status"]), (1, "blocked"), stale)
            self.assertNotIn("http", stale["footer"])
            self.assertEqual(json.loads(record_path.read_text()), saved)
            self.assertEqual(profile.read_bytes(), saved_profile)
            self.assertEqual(self.ssh_forwards(), initial_forwards)
            self.assertEqual(requests_path.read_bytes(), opening)
            self.wait_endpoint(first["user_url"], self.task, first["candidate"])

            prepared = self.prepare("remote")
            code, current = self.recover("browser", browser, env, ("--profile", profile.stem))
            self.assertEqual((code, current["status"]), (0, "already-connected"), current)
            self.assertEqual((current["user_url"], current["candidate"], current["browser_rendering"]),
                             (first["user_url"], prepared["candidate"], "unobserved"))
            connection = json.loads(record_path.read_text())
            for key in ("pid", "supervisor_pid", "opening"):
                self.assertEqual(connection[key], saved[key])
            self.assertEqual(profile.read_bytes(), saved_profile)
            self.assertEqual(self.ssh_forwards(), initial_forwards)
            self.assertEqual(requests_path.read_bytes(), opening)

    def test_resume_once_retries_request_after_profile_lock_failure(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record, = (self.area / "browser-state").glob("connections/*/connection.json")
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            opening_path = self.area / "browser-requests.jsonl"
            opening = opening_path.read_bytes()
            old = self.stop_connection(record)
            self.prepare("remote")
            request = json.loads((self.directory / "monitor.json").read_text())["recovery"]
            scheduled = ("--profile", profile.stem, "--resume-once")
            with profile.with_name("profiles.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                code, blocked = self.recover("browser", browser, env, scheduled)
                self.assertEqual((code, blocked["status"], blocked["connections"]), (1, "blocked", []), blocked)
                self.assertEqual(blocked["failures"][0]["task"], self.task)
            self.assertEqual(json.loads(record.read_text())["request_at"], old["request_at"])
            code, resumed = self.recover("browser", browser, env, scheduled)
            self.assertEqual((code, resumed["status"]), (0, "resumed"), resumed)
            new = json.loads(record.read_text())
            self.assertEqual(new["request_at"], request["requested_at"])
            self.assertNotEqual(new["supervisor_pid"], old["supervisor_pid"])
            self.wait_endpoint(first["user_url"], self.task, request["candidate"])
            self.assertEqual(opening_path.read_bytes(), opening)
            self.stop_connection(record)
            code, replay = self.recover("browser", browser, env, scheduled)
            self.assertEqual((code, replay["status"]), (0, "idle"), replay)

    def test_resume_once_keeps_healthy_target_when_another_port_is_busy(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record, = (self.area / "browser-state").glob("connections/*/connection.json")
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            neighbor, second = self.second_live_flight(env["FLIGHTCHECK_STATE_DIR"])
            neighbor_path = Path(second["connection_path"])
            original = self.stop_connection(record)
            self.stop_connection(neighbor_path)
            requests = self.area / "browser-requests.jsonl"
            opening = requests.read_bytes()
            with socket.socket() as occupied:
                occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                occupied.bind(("127.0.0.1", original["local_port"]))
                occupied.listen()
                for order in ("forward", "reverse"):
                    with self.subTest(order=order):
                        self.prepare("remote")
                        worker = subprocess.run(
                            [sys.executable, "-B", str(neighbor / "status-card/reply.py"), "prepare",
                             "--task", "flight-b", "--session", "session-1", "--execution", "remote"],
                            cwd=neighbor, env=dict(self.env, FLIGHTCHECK_FLIGHT="flight-b",
                                                   FLIGHTCHECK_STATE_DIR=str(self.area / "neighbor-state")),
                            capture_output=True, text=True, timeout=25)
                        prepared = json.loads(worker.stdout)
                        self.assertEqual(prepared["publication"], "verified", prepared)
                        before = len(self.ssh_forwards())
                        code, result = self.recover("browser", browser, dict(env, SSH_TARGET_ORDER=order),
                                                    ("--profile", profile.stem, "--resume-once"))
                        self.assertEqual((code, result["status"]), (0, "resumed"), result)
                        self.assertEqual(result["connections"], [{"task": "flight-b", "candidate": prepared["candidate"],
                                                                   "user_url": second["connection"]["user_url"]}])
                        self.assertEqual([failure["task"] for failure in result["failures"]], [self.task])
                        self.assertIn("occupied", result["failures"][0]["error"])
                        self.assertEqual(len(self.ssh_forwards()), before + 1)
                        self.assertEqual(json.loads(record.read_text()), original)
                        self.wait_endpoint(second["connection"]["user_url"], "flight-b", prepared["candidate"])
                        self.assertEqual(requests.read_bytes(), opening)
                        self.stop_connection(neighbor_path)

    def test_resume_once_rejects_stale_identity_and_candidate_rollover(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record, = (self.area / "browser-state").glob("connections/*/connection.json")
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            opening = (self.area / "browser-requests.jsonl").read_bytes()
            old = self.stop_connection(record)
            scheduled = ("--profile", profile.stem, "--resume-once")
            self.prepare("remote")
            before = self.ssh_forwards()
            code, blocked = self.recover("browser", browser, dict(env, SSH_FAILURE="identity"), scheduled)
            self.assertEqual((code, blocked["failed_layer"]), (1, "worker-identity"), blocked)

            monitor_path = self.directory / "monitor.json"
            monitor = json.loads(monitor_path.read_text())
            monitor["recovery"]["candidate"] = "0" * 64
            monitor_path.write_text(json.dumps(monitor))
            code, stale = self.recover("browser", browser, env, scheduled)
            self.assertEqual((code, stale["status"], stale["connections"]), (0, "idle", []), stale)
            self.assertEqual(self.ssh_forwards(), before)
            self.assertEqual(json.loads(record.read_text()), old)

            self.prepare("remote")
            barrier = self.area / "resume-before-identify"
            call = [sys.executable, "-B", str(self.dispatch), "recover", "--json", "--machine", "browser", *scheduled]
            with subprocess.Popen(call, cwd=browser, env=dict(env, SSH_BARRIER=str(barrier),
                                                              SSH_BARRIER_MATCH=" identify --task "),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as polling:
                try:
                    self.wait_boundary(barrier, polling)
                    (self.checkout / "existing.txt").write_text("A later candidate before connector preparation.\n")
                    current = self.prepare("remote")
                finally:
                    if barrier.exists():
                        (barrier / "release").touch()
                stdout, stderr = polling.communicate(timeout=35)
                self.assertEqual(polling.returncode, 1, stdout + stderr)
                self.assertEqual(json.loads(stdout)["failed_layer"], "worker-candidate")
            self.assertEqual(self.ssh_forwards(), before)
            self.assertEqual(json.loads(record.read_text()), old)
            code, ready = self.recover("browser", browser, env, scheduled)
            self.assertEqual((code, ready["status"]), (0, "resumed"), ready)
            self.wait_endpoint(first["user_url"], self.task, current["candidate"])
            self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), opening)

    def test_invalid_browser_state_reports_local_recovery_action(self):
        for component in ("state-root", "profiles-directory"):
            with self.subTest(component=component), self.flight("remote", prepare=False):
                browser, env = self.browser_fixture()
                root = Path(env["FLIGHTCHECK_STATE_DIR"])
                root.mkdir(mode=0o700)
                directory = root
                if component == "profiles-directory":
                    directory = root / "connection-profiles"
                    directory.mkdir(mode=0o700)
                directory.chmod(0o755)
                registry = self.registry.path.read_bytes()

                code, result = self.recover("browser", browser, env)

                self.assertEqual((code, result["status"]), (1, "blocked"))
                self.assertFalse(self.ssh_records.exists(), "Invalid local storage must block before SSH")
                self.assertFalse((self.area / "browser-requests.jsonl").exists())
                self.assertEqual(self.registry.path.read_bytes(), registry)
                self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
                self.assertEqual(list(directory.iterdir()), [])
                self.assertEqual(result["failed_layer"], "browser-state-directory", result)
                action = result["next_action"]
                self.assertEqual(action["machine"], socket.gethostname())
                self.assertEqual(action["action"], "make-private-directory", result)
                self.assertEqual(action["path"], str(directory))
                self.assertIn("private", action["instruction"].lower())
                self.assertNotIn("codex", action, "Repeating recovery alone cannot fix file permissions")

    def test_invalid_browser_state_disclosure_respects_local_context(self):
        with self.flight("remote", prepare=False):
            browser, env = self.browser_fixture()
            directory = self.area / "synthetic-local-private-state"
            directory.mkdir(mode=0o755)
            directory.chmod(0o755)
            env.update(FLIGHTCHECK_STATE_DIR=str(directory), SSH_CONNECTION="fixture worker context")
            before = self.registry.path.read_bytes()

            code, result = self.recover("browser", browser, env)

            self.assertEqual((code, result["status"], result["failed_layer"]),
                             (1, "blocked", "browser-machine-execution"))
            self.assertNotIn(str(directory), json.dumps(result))
            self.assertFalse(self.ssh_records.exists())
            self.assertFalse((self.area / "browser-requests.jsonl").exists())
            self.assertEqual(self.registry.path.read_bytes(), before)

    def expire_fixture_producer(self, directory):
        monitor_path = directory / "monitor.json"
        monitor = json.loads(monitor_path.read_text())
        self.stop_owned_pid(monitor.get("pid"))
        snapshot_path = directory / "status.json"
        snapshot = json.loads(snapshot_path.read_text())
        expired = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 5))
        snapshot["freshness"]["owner_expires_at"] = expired
        snapshot_path.write_text(json.dumps(snapshot))

    def test_expired_producer_reports_only_worker_resume_action(self):
        with self.flight("remote"):
            self.expire_fixture_producer(self.directory)
            browser, env = self.browser_fixture()
            before = self.protected_flight_state()

            code, result = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))

            self.assertEqual((code, result["status"], result["failed_layer"]),
                             (1, "blocked", "worker-producer"), result)
            self.assertEqual(result["next_action"]["machine"], socket.gethostname())
            self.assertEqual(result["next_action"]["context"], "existing worker flight")
            self.assertEqual(self.ssh_forwards(), [])
            self.assertFalse((self.area / "browser-requests.jsonl").exists())
            self.assertEqual(self.protected_flight_state(), before)

    def test_selected_recovery_does_not_open_preexisting_unrequested_siblings(self):
        with self.flight("remote"):
            neighbor, prior = self.second_live_flight()
            neighbor_directory, = (self.area / "neighbor-state").glob("*/tasks/flight-b")
            self.expire_fixture_producer(neighbor_directory)
            protected = {name: (neighbor_directory / name).read_bytes()
                         for name in ("status.json", "monitor.json", "endpoint.json", "reply-route.json")}
            browser, env = self.browser_fixture()

            code, selected = self.recover("browser", browser, env,
                                          ("--ssh", "fixture-worker", "--checkout", str(self.checkout),
                                           "--task", self.task))
            self.assertEqual(code, 0, selected)
            self.wait_endpoint(selected["user_url"], self.task, selected["candidate"])
            self.assertEqual(selected["discovery"], "active")

            deadline = time.monotonic() + 18
            results = self.area / "ssh-results.jsonl"
            state = Path(env["FLIGHTCHECK_STATE_DIR"])
            while time.monotonic() < deadline:
                # The watcher atomically records discovery only after a full
                # polling cycle, after processing every returned target.
                if list(state.glob("connection-profiles/*/discovery.json")):
                    break
                time.sleep(.05)
            else:
                self.fail("The owned discovery watcher did not finish a poll")

            announcements = []
            for line in results.read_text().splitlines():
                call = json.loads(line)
                if call["returncode"] or "recovery-targets" not in call["args"][-1]:
                    continue
                announcements.extend(row for row in json.loads(call["stdout"])["targets"]
                                     if row["task"] == "flight-b")
            self.assertTrue(any(row["checkout"] == str(neighbor) and row["candidate"] == prior["candidate"]
                                and row["producer_state"] == "expired" and not row["resume_eligible"]
                                for row in announcements), announcements)
            records = [json.loads(path.read_text()) for path in state.glob("connections/*/connection.json")]
            self.assertEqual([record["task"] for record in records], [self.task], records)
            self.assertEqual(len(self.ssh_forwards()), 1)
            requests = (self.area / "browser-requests.jsonl").read_text().splitlines()
            self.assertEqual(len(requests), 1)
            self.assertIn("/task/" + self.task + "/", requests[0])
            self.assertEqual({name: (neighbor_directory / name).read_bytes() for name in protected}, protected)


    def test_browser_profile_denials_do_not_start_transport(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            profile_path, = (self.area / "browser-state/connection-profiles").glob("*.json")
            original = profile_path.read_bytes()
            count = lambda: sum("-N" in json.loads(line)["args"]
                                for line in self.ssh_records.read_text().splitlines())
            started = count()
            for failure in ("auth", "identity"):
                with self.subTest(failed_boundary=failure):
                    code, denied = self.recover("browser", browser, dict(env, SSH_FAILURE=failure))
                    self.assertEqual((code, denied["status"]), (1, "blocked"))
                    self.assertNotIn("http", denied["footer"])
                    self.assertEqual(denied["browser_rendering"], "unobserved")
                    self.assertEqual(count(), started)
                    self.assertEqual(profile_path.read_bytes(), original)
            self.wait_endpoint(first["user_url"], self.task, first["candidate"])

    def test_cli_browser_role_spellings_preserve_local_execution(self):
        with self.flight("remote"):
            browser, env = self.browser_fixture()
            # A browser-machine command may be invoked from a configured local
            # project. Both supported option spellings must keep that role.
            self.configure(self.checkout)
            for spelling in (("--machine", "browser"), ("--machine=browser",)):
                with self.subTest(spelling=spelling):
                    command = [sys.executable, "-B", str(self.dispatch), "recover", "--json",
                               "--project", str(self.checkout), *spelling]
                    run = subprocess.run(command, cwd=browser, env=env,
                                         capture_output=True, text=True, timeout=15)
                    self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                    result = json.loads(run.stdout)
                    self.assertEqual(result["status"], "blocked")
                    self.assertNotIn("installation", result.get("error", "").lower())
                    self.assertEqual(result["machine"], "browser")
            command = [sys.executable, "-B", str(self.dispatch), "recover", "--json", "--machine"]
            run = subprocess.run(command, cwd=browser, env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            self.assertIn("expected one argument", json.loads(run.stdout)["error"])
            self.assertNotIn("Traceback", run.stderr)

    def test_supplied_wrong_native_inventory_never_opens_duplicate(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            saved = json.loads(record_path.read_text())
            saved.pop("opening", None)
            record_path.write_text(json.dumps(saved))
            request_file = self.area / "browser-requests.jsonl"
            original_requests = request_file.read_bytes() if request_file.exists() else b""
            from urllib.parse import urlsplit
            port = urlsplit(first["host_url"]).port
            actual = self.wait_endpoint(first["user_url"], self.task, first["candidate"])
            observation = self.area / "native-wrong-candidate.json"
            stale = dict(actual, candidate="a" * 64)
            observation.write_text(json.dumps({
                "schema": 1, "context": first["context"], "observed_at": time.time(),
                "tabs": [{"id": "existing-stale-tab", "url": first["user_url"],
                          "visible": True, "endpoint_reached": True, "snapshot": stale}],
                "can_open": True, "can_reveal": True}))
            observation.chmod(0o600)
            code, result = self.recover("browser", browser, env,
                                        ("--browser-observation", observation))
            self.assertEqual(code, 0, result)
            self.assertEqual(result["browser_action"], "fallback")
            self.assertEqual(result["opening"], "unavailable")
            self.assertEqual(result["browser_reachability"], "verified")
            self.assertEqual(result["browser_rendering"], "unobserved")
            self.assertEqual(request_file.read_bytes() if request_file.exists() else b"", original_requests,
                             "A wrong-candidate existing tab must not trigger an extra OS opening")
            self.assertEqual(self.wait_endpoint(first["user_url"], self.task, first["candidate"])
                             ["publicationPort"], port)

    def test_repeated_recovery_preserves_pending_opening_intent(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            original = json.loads(record_path.read_text())
            requests = self.area / "browser-requests.jsonl"
            first_requests = requests.read_bytes()
            self.assertEqual(len(first_requests.splitlines()), 1)
            self.assertIn(original["opening"]["status"], ("requested", "unknown"))
            for _ in range(2):
                code, repeated = self.recover("browser", browser, env)
                self.assertEqual(code, 0, repeated)
                self.assertEqual(repeated["footer"], first["footer"])
                self.assertEqual(repeated["candidate"], first["candidate"])
                self.assertEqual(repeated["browser_rendering"], "unobserved")
                current = json.loads(record_path.read_text())
                self.assertEqual(current["pid"], original["pid"])
                self.assertEqual(current["supervisor_pid"], original["supervisor_pid"])
                self.assertEqual(current.get("opening"), original["opening"],
                                 "Borrowing the same owned route must preserve its pending native request")
                self.assertEqual(requests.read_bytes(), first_requests,
                                 "Repeated recovery must not dispatch a duplicate pending browser opening")

    def test_capability_only_observation_preserves_pending_opening_intent(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            original = json.loads(record_path.read_text())
            self.assertIn(original["opening"]["status"], ("requested", "unknown"))
            requests = self.area / "browser-requests.jsonl"
            first_requests = requests.read_bytes()
            self.assertEqual(len(first_requests.splitlines()), 1)
            observation = self.area / "native-capability-only.json"
            # A capability says native opening is available. It supplies no
            # tab inventory, endpoint or evidence that the earlier request ended.
            observation.write_text(json.dumps({
                "schema": 1, "context": first["context"], "observed_at": time.time(),
                "tabs": None, "can_open": True, "can_reveal": True}, indent=2))
            observation.chmod(0o600)
            original_observation = observation.read_bytes()
            code, resumed = self.recover("browser", browser, env,
                                         ("--browser-observation", observation))
            self.assertEqual(code, 0, resumed)
            self.assertEqual((resumed["task"], resumed["candidate"], resumed["user_url"]),
                             (first["task"], first["candidate"], first["user_url"]))
            self.assertEqual(resumed["footer"], first["footer"])
            self.assertEqual(resumed["browser_reachability"], "verified")
            self.assertEqual(resumed["browser_rendering"], "unobserved")
            self.assertEqual(requests.read_bytes(), first_requests,
                             "Native-open capability alone must not bypass a pending request and open a duplicate tab")
            current = json.loads(record_path.read_text())
            self.assertEqual((current["pid"], current["supervisor_pid"]),
                             (original["pid"], original["supervisor_pid"]))
            self.assertEqual(current.get("opening"), original["opening"])
            self.assertEqual(observation.read_bytes(), original_observation)
            self.wait_endpoint(first["user_url"], self.task, first["candidate"])

    def test_native_open_preserves_observation_and_records_connection_intent(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser_without_opening()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            self.assertNotIn("opening", json.loads(record_path.read_text()))
            snapshot = self.wait_endpoint(first["user_url"], self.task, first["candidate"])
            observation = self.area / "native-ready-to-open.json"
            observation.write_text(json.dumps({
                "schema": 1, "context": first["context"], "observed_at": time.time(),
                "tabs": [], "can_open": True, "can_reveal": True,
                "endpoints": [{"url": first["user_url"], "endpoint_reached": True,
                               "snapshot": snapshot}]}, indent=2))
            observation.chmod(0o600)
            original = observation.read_bytes()
            code, opened = self.recover("browser", browser, env,
                                        ("--browser-observation", observation))
            self.assertEqual(code, 0, opened)
            self.assertEqual(opened["browser_action"], "open")
            self.assertEqual(opened["browser_rendering"], "unobserved")
            self.assertEqual(observation.read_bytes(), original,
                             "A supplied native observation is read-only input, never a connection-state destination")
            intent = json.loads(record_path.read_text()).get("opening")
            self.assertIsInstance(intent, dict, "Persist the opening intent in the owned connection record")
            self.assertEqual((intent["url"], intent["candidate"]),
                             (first["user_url"], first["candidate"]))
            self.assertIn(intent["status"], ("requested", "unknown"))
            requests = self.area / "browser-requests.jsonl"
            self.assertEqual(len(requests.read_text().splitlines()), 1)

    def test_other_verified_native_route_cannot_supply_owned_route_render_proof(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser_without_opening()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            owned = json.loads(record_path.read_text())
            snapshot = self.wait_endpoint(first["user_url"], self.task, first["candidate"])
            server = ThreadingHTTPServer(("127.0.0.1", 0), NativeSnapshotEndpoint)
            server.snapshot = snapshot
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                other_url = "http://127.0.0.1:" + str(server.server_port) + "/task/" + self.task + "/"
                self.assertNotEqual(other_url, first["user_url"])
                other_snapshot = self.wait_endpoint(other_url, self.task, first["candidate"])
                observation = self.area / "native-other-route.json"
                # Only the deterministic native-adapter boundary supplies this
                # rendered marker. No actual browser rendering is claimed.
                observation.write_text(json.dumps({
                    "schema": 1, "context": first["context"], "observed_at": time.time(),
                    "can_open": True, "can_reveal": True,
                    "tabs": [{"id": "other-verified-route", "url": other_url, "visible": True,
                              "endpoint_reached": True, "snapshot": other_snapshot,
                              "rendered_candidate": first["candidate"]}]}, indent=2))
                observation.chmod(0o600)
                original = observation.read_bytes()
                _, result = self.recover("browser", browser, env,
                                          ("--browser-observation", observation))
                self.assertEqual(result["user_url"], first["user_url"])
                self.assertEqual(result["footer"], first["footer"])
                self.assertEqual(result["browser_reachability"], "verified")
                self.assertEqual(result["browser_rendering"], "unobserved",
                                 "A rendered candidate on route B is not rendering proof for returned owned route A")
                self.assertEqual(result["browser_action"], "fallback")
                self.assertEqual(result["opening"], "unavailable")
                self.assertIn("reconcil", result.get("guidance", "").lower())
                self.assertEqual(observation.read_bytes(), original)
                current = json.loads(record_path.read_text())
                self.assertEqual((current["user_url"], current["pid"]),
                                 (owned["user_url"], owned["pid"]))
                self.assertFalse((self.area / "browser-requests.jsonl").exists(),
                                 "Conflicting native-route evidence must not open either route implicitly")
                self.wait_endpoint(first["user_url"], self.task, first["candidate"])
            finally:
                server.shutdown(); server.server_close(); thread.join(2)

    def test_partial_or_corrupt_owned_context_stays_worker_blocked(self):
        with self.flight():
            before = self.protected_flight_state()
            partial = dict(self.env)
            partial.pop("FLIGHTCHECK_FLIGHT")
            code, result = self.recover("auto", env=partial)
            self.assertEqual((code, result["status"]), (1, "blocked"))
            self.assertEqual(result["machine"], "worker")
            self.assertEqual(result["failed_layer"], "recorded-context")
            locator, = (self.area / "xdg/flightcheck").glob("*/active-checkouts/*.json")
            original = locator.read_bytes()
            locator.write_text("not valid recorded context")
            stale = dict(self.env, FLIGHTCHECK_STATE_DIR=str(self.area / "stale-caller-state"))
            stale.pop("FLIGHTCHECK_REGISTRY"); stale.pop("FLIGHTCHECK_FLIGHT")
            try:
                code, result = self.recover("auto", env=stale)
                self.assertEqual((code, result["status"]), (1, "blocked"))
                self.assertEqual(result["machine"], "worker")
                self.assertEqual(result["failed_layer"], "recorded-context")
                self.assertNotIn("http", result["footer"])
            finally:
                locator.write_bytes(original)
            self.assertEqual(self.protected_flight_state(), before)

    def test_healthy_connector_starts_new_isolated_flight_without_skill(self):
        with self.flight("remote"):
            browser, browser_env, first = self.connected_browser()
            original = self.protected_flight_state()
            neighbor = self.worktree(self.area / "second-flight", "second-topic")
            self.configure(neighbor, evidence_dir=str(self.area / "second-evidence"))
            record = self.record(neighbor, "flight-b")
            record.update(task="flight-b", card="flight-b", issues=[999], pull_requests=[])
            self.adopt(neighbor, record)
            (neighbor / self.config.CONFIG).unlink()
            second_details = self.area / "second-details.json"
            data = json.loads(self.details.read_text())
            data["checkout_binding"] = {"registry": str(self.registry.directory), "flight": "flight-b"}
            second_details.write_text(json.dumps(data)); second_details.chmod(0o600)
            second_env = dict(self.env, FLIGHTCHECK_FLIGHT="flight-b",
                              FLIGHTCHECK_STATE_DIR=str(self.area / "second-isolated-state"))
            command = [sys.executable, "-B", str(neighbor / "status-card/reply.py"), "prepare",
                       "--task", "flight-b", "--details", str(second_details),
                       "--session", "session-1", "--execution", "remote"]
            run = subprocess.run(command, cwd=neighbor, env=second_env,
                                 capture_output=True, text=True, timeout=25)
            self.assertIn(run.returncode, (0, 1), run.stdout + run.stderr)
            second = json.loads(run.stdout)
            self.assertEqual(second["publication"], "verified", second)
            # Only ordinary worker activation happened for flight-b. Its live
            # existing connector discovers the new isolated state and starts
            # an owned route; no browser/worker recovery skill is invoked.
            deadline = time.monotonic() + 18
            record_path = None
            while time.monotonic() < deadline:
                for path in (self.area / "browser-state").glob("connections/*/connection.json"):
                    if json.loads(path.read_text()).get("task") == "flight-b":
                        record_path = path
                        break
                if record_path:
                    break
                time.sleep(.1)
            self.assertIsNotNone(record_path, "Healthy existing connector did not automatically launch the new flight")
            saved = json.loads(record_path.read_text())
            self.wait_endpoint(saved["user_url"], "flight-b", second["candidate"])
            self.wait_endpoint(first["user_url"], self.task, first["candidate"])
            self.assertEqual(len(list((self.area / "browser-state/connection-profiles").glob("*.json"))), 1)
            # The Registry legitimately gained only the separately adopted
            # flight; the first flight's evidence/stages remained untouched.
            after = self.protected_flight_state()
            for key in set(original) - {"registry"}:
                self.assertEqual(after[key], original[key], key)

    def test_two_sided_skill(self):
        with self.flight("remote"):
            code, first = self.recover()
            self.assertEqual((code, first["status"]), (1, "blocked"))
            snapshot = json.loads((self.directory / "status.json").read_text())
            request = json.loads((self.directory / "monitor.json").read_text())["recovery"]
            self.assertEqual((request["task"], request["candidate"]), (self.task, snapshot["candidate"]))
            self.assertEqual(request["checkout"], str(self.checkout))
            self.assertEqual(request["checkout_binding"], {"registry": str(self.registry.directory), "flight": self.task})
            code, second = self.recover()
            self.assertEqual(second["next_action"], first["next_action"])
            self.assertEqual(second["host_url"], first["host_url"])
            self.assertEqual(second["candidate"], first["candidate"])
            command = [sys.executable, "-B", str(self.checkout / "status-card/reply.py"), "recovery-targets"]
            result = subprocess.run(command, cwd=self.root,
                                    env=dict(self.env, FLIGHTCHECK_STATE_DIR=str(self.area / "old-state")),
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            targets = json.loads(result.stdout)["targets"]
            self.assertEqual([(x["task"], x["checkout"], x["candidate"]) for x in targets],
                             [(self.task, str(self.checkout), first["candidate"])])

    def test_safe_route(self):
        with self.flight():
            endpoint = json.loads((self.directory / "endpoint.json").read_text())
            self.stop_owned_pid(endpoint["pid"])
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                try:
                    server = ThreadingHTTPServer(("127.0.0.1", endpoint["port"]), UnrelatedEndpoint)
                    break
                except OSError:
                    time.sleep(.03)
            else:
                self.fail("Owned listener port was not released")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                before = self.protected_flight_state()
                code, result = self.recover()
                self.assertEqual((code, result["status"]), (1, "blocked"))
                self.assertNotIn("http", result["footer"])
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                connection.request("GET", "/unrelated")
                response = connection.getresponse()
                self.assertEqual(response.read(), b"Unrelated process remains alive")
                connection.close()
                self.assertEqual(self.protected_flight_state(), before)
            finally:
                server.shutdown(); server.server_close(); thread.join(2)

    def test_minimal_interaction(self):
        with self.flight("remote"):
            code, result = self.recover()
            self.assertEqual((code, result["status"]), (1, "blocked"))
            next_action = result["next_action"]
            self.assertEqual(next_action["context"], "local execution")
            self.assertNotIn("--task", result["guidance"])
            self.assertNotIn("--checkout", result["guidance"])
            self.assertNotIn("--local-port", result["guidance"])
            self.assertNotIn("ssh -", result["guidance"])
            self.assertNotIn(str(self.area), result["guidance"])
            # A separate operational caller does not become an editing
            # controller or gain a Registry session merely by recovering.
            before = self.registry.path.read_bytes()
            code, denied = self.recover(env=dict(self.env, CODEX_THREAD_ID="unregistered-session"))
            self.assertEqual((code, denied["status"]), (1, "blocked"))
            self.assertEqual(denied["failed_layer"], "browser-machine-execution")
            self.assertEqual(self.registry.path.read_bytes(), before)

    def test_truthful_result(self):
        tab = self.exact_tab()
        correct = self.browser_decision({"tabs": [tab], "can_reveal": True, "can_open": True})
        self.assertEqual(correct["action"], "reveal")
        self.assertEqual(correct["tab_id"], "matching-tab")
        self.assertEqual(correct["user_url"], tab["url"])
        self.assertEqual(correct["browser_reachability"], "verified")
        self.assertEqual(correct["browser_rendering"], "unobserved")
        for field, wrong in (("candidate", "a" * 64), ("task", "other"), ("publicationPort", 43103)):
            with self.subTest(wrong_identity=field):
                stale = copy.deepcopy(tab); stale["snapshot"][field] = wrong
                result = self.browser_decision({"tabs": [stale], "can_reveal": True, "can_open": True})
                self.assertEqual(result["action"], "fallback")
                self.assertIsNone(result["user_url"])
                self.assertEqual(result["browser_reachability"], "unobserved")
        rendered = self.browser_decision({"tabs": [dict(tab, rendered_candidate="b" * 64)], "can_reveal": True})
        self.assertEqual(rendered["browser_rendering"], "verified")

    def test_bounded_preservation(self):
        with self.flight():
            private = self.directory / "settings-session.json"
            private.write_text(json.dumps({"fixture": "expired/revoked Settings authority must not be recreated"}))
            private.chmod(0o600)
            before = private.read_bytes()
            state = self.protected_flight_state()
            code, result = self.recover()
            self.assertEqual(code, 0, result)
            self.assertEqual(private.read_bytes(), before)
            self.assertEqual(self.protected_flight_state(), state)
            # Recovery must not mint or expose a private Settings capability.
            serialized = json.dumps(result)
            self.assertNotIn("bootstrap=", serialized)
            self.assertNotIn("private-token", serialized)
            self.assertNotIn("settings-session", serialized)

    def test_distribution_docs(self):
        manifest = json.loads((PRODUCT / "setup/manifest.json").read_text())
        destinations = {row[1] for row in manifest["files"]}
        for client in (".agents", ".claude"):
            self.assertIn(client + "/skills/flightcheck-card/SKILL.md", destinations)
        self.assertIn(".agents/skills/flightcheck-card/agents/openai.yaml", destinations)
        self.assertNotIn(".claude/skills/flightcheck-card/agents/openai.yaml", destinations)
        canonical = PRODUCT / "workflow/skills/flightcheck-card/SKILL.md"
        self.assertTrue(canonical.is_file(), "Recovery must be discoverable as the fourth branded skill")
        text = canonical.read_text()
        self.assertIn("flightcheck-card", text)
        self.assertIn("browser", text.lower())
        self.assertIn("recover", text.lower())
        self.assertIn("flightcheck-card", (PRODUCT / "README.md").read_text())

    def test_authenticated_legacy_worker_discovery(self):
        for boundary in ("legacy-parser", "authentication", "endpoint-readiness"):
            with self.subTest(boundary=boundary), self.flight("remote", legacy_helper=boundary == "legacy-parser"):
                helper = "legacy-card" if boundary == "legacy-parser" else "status-card"
                browser, env, first = self.connected_browser_without_opening(helper)
                profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
                if boundary == "legacy-parser":
                    checked = subprocess.run([sys.executable, "-B", str(self.dispatch), "connect", "--json",
                                              "--profile", profile.stem, "--checkout", str(self.checkout),
                                              "--task", self.task], cwd=browser, env=env,
                                             capture_output=True, text=True, timeout=45)
                    self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
                saved_profile = profile.read_bytes()
                protected = self.protected_flight_state()
                count = lambda: sum("-N" in json.loads(line)["args"]
                                    for line in self.ssh_records.read_text().splitlines())
                forwards = count()
                if boundary == "legacy-parser":
                    # This exact delivered parser genuinely executes identify
                    # and prepare. It has no recovery-targets command.
                    records = [json.loads(line) for line in (self.area / "ssh-results.jsonl").read_text().splitlines()]
                    self.assertTrue(any("identify" in row["args"][-1] and row["returncode"] == 0
                                        for row in records))
                    effective = env
                elif boundary == "authentication":
                    effective = dict(env, SSH_FAILURE="auth")
                else:
                    connection, = (self.area / "browser-state").glob("connections/*/connection.json")
                    self.stop_connection(connection)
                    effective = dict(env, SSH_FORWARD_MODE="never-ready")
                code, blocked = self.recover("browser", browser, effective)
                self.assertEqual((code, blocked["status"]), (1, "blocked"), blocked)
                expected = {"legacy-parser": "worker-helper", "authentication": "ssh-authentication",
                            "endpoint-readiness": "endpoint-readiness"}[boundary]
                self.assertEqual(blocked["failed_layer"], expected, blocked)
                self.assertEqual(blocked["browser_rendering"], "unobserved")
                self.assertNotIn("http", blocked["footer"])
                if boundary == "legacy-parser":
                    rejected = [json.loads(line) for line in (self.area / "ssh-results.jsonl").read_text().splitlines()
                                if "recovery-targets" in json.loads(line)["args"][-1]]
                    self.assertTrue(rejected, "Authenticated SSH must actually execute the retained legacy parser")
                    self.assertEqual(rejected[-1]["returncode"], 2)
                    self.assertIn("invalid choice: 'recovery-targets'", rejected[-1]["stderr"])
                    action = blocked["next_action"]
                    self.assertEqual(action["action"], "reviewed-helper-update")
                    self.assertEqual(action["codex"], "$flightcheck-init")
                    self.assertEqual(action["claude"], "/flightcheck-init")
                    self.assertIn(action["machine"], (first["context"]["host"], "fixture-worker"))
                    self.assertIn("worker", action["context"])
                self.assertEqual(count(), forwards + (boundary == "endpoint-readiness"))
                self.assertFalse((self.area / "browser-requests.jsonl").exists())
                self.assertEqual(profile.read_bytes(), saved_profile)
                self.assertEqual(self.protected_flight_state(), protected)

    def test_public_native_inventory_layers(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            record_path, = (self.area / "browser-state").glob("connections/*/connection.json")
            original = json.loads(record_path.read_text())
            pending = original["opening"]
            self.assertIn(pending["status"], ("requested", "unknown"))
            requests = (self.area / "browser-requests.jsonl").read_bytes()
            snapshot = self.wait_endpoint(first["user_url"], self.task, first["candidate"])
            server = ThreadingHTTPServer(("127.0.0.1", 0), NativeSnapshotEndpoint)
            server.snapshot = snapshot
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            other = "http://127.0.0.1:" + str(server.server_port) + "/task/" + self.task + "/"
            try:
                for variant in ("exact-render", "capability-only", "stale", "other-route"):
                    for machine in ("browser", "worker"):
                        with self.subTest(machine=machine, observation=variant):
                            url = other if variant == "other-route" else first["user_url"]
                            value = {"schema": 1, "context": first["context"], "observed_at": time.time(),
                                     "can_open": True, "can_reveal": True,
                                     "tabs": [{"id": "synthetic-native-tab", "url": url, "visible": True,
                                               "endpoint_reached": True, "snapshot": snapshot,
                                               "rendered_candidate": first["candidate"]}]}
                            if variant == "capability-only":
                                value["tabs"] = None
                            if variant == "stale":
                                value["observed_at"] -= 120
                            observation = self.area / ("public-" + machine + "-" + variant + ".json")
                            observation.write_text(json.dumps(value)); observation.chmod(0o600)
                            input_bytes = observation.read_bytes()
                            code, result = self.recover(machine, browser if machine == "browser" else None,
                                                        env if machine == "browser" else None,
                                                        ("--browser-observation", observation))
                            inspection = "unavailable" if variant == "capability-only" else "rejected" if variant == "stale" else "observed"
                            self.assertEqual(result.get("layers", {}).get("inspection"), inspection, result)
                            rendered = "verified" if variant == "exact-render" else "unobserved"
                            self.assertEqual(result["browser_rendering"], rendered, result)
                            self.assertEqual(result["layers"]["rendering"], rendered)
                            if variant == "exact-render":
                                self.assertEqual(code, 0, result)
                                self.assertEqual(result["user_url"], first["user_url"])
                                self.assertEqual(result["browser_action"], "keep")
                            elif machine == "browser" and variant == "capability-only":
                                self.assertEqual(code, 0, result)
                                self.assertEqual(result["layers"]["native_open"], pending["status"])
                            if variant == "stale":
                                self.assertEqual((code, result["status"]), (1, "blocked"))
                            if variant == "other-route":
                                self.assertNotEqual(result.get("user_url"), other)
                            self.assertEqual(observation.read_bytes(), input_bytes)
                            current = json.loads(record_path.read_text())
                            self.assertEqual(current["opening"], pending)
                            self.assertEqual((current["pid"], current["supervisor_pid"]),
                                             (original["pid"], original["supervisor_pid"]))
                            self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), requests)
                self.wait_endpoint(first["user_url"], self.task, first["candidate"])
            finally:
                server.shutdown(); server.server_close(); thread.join(2)

    def stale_discovery_profile(self):
        browser, env = self.browser_fixture()
        root = Path(env["FLIGHTCHECK_STATE_DIR"])
        root.mkdir(mode=0o700)
        path = root / "connection-profiles" / ("f" * 24 + ".json")
        path.parent.mkdir(mode=0o700)
        checkout = self.area / "deleted-SpringDev"
        discovery = {"checkout": str(checkout), "card_dir": "status-card",
                     "remote_python": str(checkout / "missing-runtime"), "remote_state_dir": None}
        profile = {"schema": 1, "browser_host": socket.gethostname(),
                   "context": {"host": socket.gethostname(), "repository": str(checkout / ".git")},
                   "settings": {"ssh": "fixture-worker", **{k: v for k, v in discovery.items() if k != "checkout"}},
                   "discovery": discovery,
                   "ssh_profile": {"hostname": "fixture-worker", "user": "fixture-user", "port": 2222,
                                   "authentication": "verified", "host_trust": "verified",
                                   "host_key_fingerprint": "SHA256:FixtureTrustedHost"}}
        path.write_text(json.dumps(profile))
        path.chmod(0o600)
        return browser, env, path

    def test_explicit_checkout_recovery_uses_supplied_python_without_default_locator(self):
        with self.flight("remote", installed_settings=True, work_links=False):
            browser, env = self.browser_fixture()
            default_index = self.area / "xdg" / "flightcheck"
            locator, = default_index.glob("*/active-checkouts/*.json")
            locator.rename(locator.with_suffix(".disabled"))
            self.assertEqual(list(default_index.glob("*/active-checkouts/*.json")), [])

            binary = self.area / "browser-bin"
            unavailable = binary / "python3"
            unavailable.write_text("#!/bin/sh\nexit 127\n")
            unavailable.chmod(0o700)
            runtime = binary / "project-python"
            runtime.write_text(
                "#!" + sys.executable + "\nimport os, sys\n"
                "os.environ['FLIGHTCHECK_STATE_DIR'] = " + repr(str(self.state_root)) + "\n"
                "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
            )
            runtime.chmod(0o700)

            code, card = self.recover("browser", browser, env,
                                      ("--ssh", "fixture-worker", "--checkout", self.checkout,
                                       "--task", self.task, "--remote-python", runtime))
            self.assertEqual(code, 0, card)
            self.assertEqual((card["task"], card["candidate"]),
                             (self.task, self.prepared["candidate"]))
            self.wait_endpoint(card["user_url"], self.task, self.prepared["candidate"])
            remote_commands = [json.loads(line)["args"][-1]
                               for line in self.ssh_records.read_text().splitlines()]
            probes = [line for line in remote_commands if "reply.py recovery-targets" in line]
            self.assertTrue(probes, remote_commands)
            self.assertIn(str(self.checkout), probes[0])
            self.assertIn(str(runtime), probes[0])
            self.assertEqual(self.opened_urls(), [card["user_url"]])

    def test_explicit_checkout_without_locator_uses_default_python_for_exact_task(self):
        with self.flight("remote", installed_settings=True, work_links=False):
            browser, env = self.browser_fixture()
            default_index = self.area / "xdg" / "flightcheck"
            locator, = default_index.glob("*/active-checkouts/*.json")
            locator.rename(locator.with_suffix(".disabled"))
            self.assertEqual(list(default_index.glob("*/active-checkouts/*.json")), [])

            runtime = self.area / "browser-bin" / "python3"
            runtime.write_text(
                "#!" + sys.executable + "\nimport os, sys\n"
                "os.environ['FLIGHTCHECK_STATE_DIR'] = " + repr(str(self.state_root)) + "\n"
                "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
            )
            runtime.chmod(0o700)
            direct = ("--ssh", "fixture-worker", "--checkout", self.checkout)
            code, unmatched = self.recover("browser", browser, env, (*direct, "--task", "unmatched"))
            self.assertEqual((code, unmatched["failed_layer"]), (1, "flight-selection"), unmatched)
            self.assertFalse((self.area / "browser-requests.jsonl").exists())

            code, card = self.recover("browser", browser, env, (*direct, "--task", self.task))
            self.assertEqual(code, 0, card)
            self.assertEqual((card["task"], card["candidate"]),
                             (self.task, self.prepared["candidate"]))
            self.wait_endpoint(card["user_url"], self.task, self.prepared["candidate"])
            self.assertEqual(self.opened_urls(), [card["user_url"]])

    def test_explicit_checkout_alias_matches_canonical_worker_path(self):
        for use_default in (True, False):
            with self.subTest(default_python=use_default), self.flight("remote", installed_settings=True, work_links=False):
                browser, env = self.browser_fixture()
                index = self.area / "xdg" / "flightcheck"
                locator, = index.glob("*/active-checkouts/*.json")
                locator.rename(locator.with_suffix(".disabled"))
                alias = self.area / "alias to worker checkout"
                alias.symlink_to(self.checkout, target_is_directory=True)
                runtime = self.area / "browser-bin" / ("python3" if use_default else "project-python")
                runtime.write_text(
                    "#!" + sys.executable + "\nimport os, sys\n"
                    "os.environ['FLIGHTCHECK_STATE_DIR'] = " + repr(str(self.state_root)) + "\n"
                    "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
                )
                runtime.chmod(0o700)
                direct = ("--ssh", "fixture-worker", "--checkout", alias)
                if not use_default:
                    direct += ("--remote-python", runtime)
                code, unmatched = self.recover("browser", browser, env, (*direct, "--task", "unmatched"))
                self.assertEqual((code, unmatched["failed_layer"]), (1, "flight-selection"), unmatched)
                self.assertEqual(unmatched["choices"], [])
                self.assertFalse((self.area / "browser-requests.jsonl").exists())

                code, card = self.recover("browser", browser, env, (*direct, "--task", self.task))
                self.assertEqual(code, 0, card)
                self.assertEqual((card["task"], card["candidate"]),
                                 (self.task, self.prepared["candidate"]))
                self.wait_endpoint(card["user_url"], self.task, self.prepared["candidate"])
                self.assertEqual(self.opened_urls(), [card["user_url"]])

    def test_explicit_runtime_overrides_matching_profile_discovery(self):
        with self.flight("remote", installed_settings=True, work_links=False):
            browser, env, profile = self.stale_discovery_profile()
            value = json.loads(profile.read_text())
            location = {"checkout": str(self.checkout), "card_dir": ".flightcheck/status-card",
                        "remote_state_dir": str(self.state_root)}
            value["context"] = {"host": self.prepared["context"]["host"],
                                "repository": self.prepared["context"]["repository"]}
            value["settings"].update(location, remote_python=sys.executable)
            value["discovery"] = dict(location, remote_python=str(self.area / "missing-python"))
            profile.write_text(json.dumps(value))

            direct = ("--ssh", "fixture-worker", "--checkout", self.checkout,
                      "--remote-python", sys.executable)
            code, unmatched = self.recover("browser", browser, env, (*direct, "--task", "unmatched"))
            self.assertEqual((code, unmatched["failed_layer"]), (1, "flight-selection"), unmatched)
            self.assertEqual(unmatched["choices"], [])
            self.assertFalse((self.area / "browser-requests.jsonl").exists())

            code, card = self.recover("browser", browser, env, (*direct, "--task", self.task))
            self.assertEqual(code, 0, card)
            self.assertEqual((card["task"], card["candidate"]),
                             (self.task, self.prepared["candidate"]))
            self.wait_endpoint(card["user_url"], self.task, self.prepared["candidate"])
            self.assertEqual(self.opened_urls(), [card["user_url"]])

    def test_explicit_checkout_uses_trusted_transport_without_saved_repository(self):
        with self.flight("remote", installed_settings=True, work_links=False):
            browser, env, profile = self.stale_discovery_profile()
            other = self.area / "saved-project"
            self.git(self.area, "init", "-q", str(other))
            index = self.area / "xdg" / "flightcheck"
            locator, = index.glob("*/active-checkouts/*.json")
            locator.rename(locator.with_suffix(".disabled"))
            runtime = self.area / "browser-bin" / "project-python"
            runtime.write_text(
                "#!" + sys.executable + "\nimport os, sys\n"
                "os.environ['FLIGHTCHECK_STATE_DIR'] = " + repr(str(self.state_root)) + "\n"
                "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
            )
            runtime.chmod(0o700)
            value = json.loads(profile.read_text())
            value["context"]["repository"] = str(other / ".git")
            value["settings"]["remote_python"] = str(runtime)
            value["discovery"]["checkout"] = str(other)
            value["discovery"]["remote_python"] = str(runtime)
            profile.write_text(json.dumps(value))
            original = profile.read_bytes()

            direct = ("--ssh", "fixture-worker", "--checkout", self.checkout, "--remote-python", runtime)
            code, unmatched = self.recover("browser", browser, env, (*direct, "--task", "unmatched"))
            self.assertEqual((code, unmatched["failed_layer"]), (1, "flight-selection"), unmatched)
            self.assertEqual(unmatched["choices"], [])
            self.assertFalse((self.area / "browser-requests.jsonl").exists())

            code, card = self.recover("browser", browser, env, (*direct, "--task", self.task))
            self.assertEqual(code, 0, card)
            self.assertEqual((card["task"], card["candidate"]),
                             (self.task, self.prepared["candidate"]))
            self.assertEqual(card["ssh_profile"]["host_key_fingerprint"], "SHA256:FixtureTrustedHost")
            self.wait_endpoint(card["user_url"], self.task, self.prepared["candidate"])
            self.assertEqual(self.opened_urls(), [card["user_url"]])
            self.assertEqual(profile.read_bytes(), original)

    def test_explicit_default_runtime_ignores_stale_locator_interpreter(self):
        with self.flight("remote", installed_settings=True, work_links=False):
            browser, env = self.browser_fixture()
            index = self.area / "xdg" / "flightcheck"
            locator, = index.glob("*/active-checkouts/*.json")
            value = json.loads(locator.read_text())
            value["remote_python"] = str(self.area / "missing-locator-python")
            locator.write_text(json.dumps(value))
            runtime = self.area / "browser-bin" / "python3"
            runtime.write_text(
                "#!" + sys.executable + "\nimport os, sys\n"
                "os.environ['FLIGHTCHECK_STATE_DIR'] = " + repr(str(self.state_root)) + "\n"
                "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
            )
            runtime.chmod(0o700)

            direct = ("--ssh", "fixture-worker", "--checkout", self.checkout)
            code, unmatched = self.recover("browser", browser, env, (*direct, "--task", "unmatched"))
            self.assertEqual((code, unmatched["failed_layer"]), (1, "flight-selection"), unmatched)
            self.assertEqual(unmatched["choices"], [])
            self.assertFalse((self.area / "browser-requests.jsonl").exists())

            code, card = self.recover("browser", browser, env, (*direct, "--task", self.task))
            self.assertEqual(code, 0, card)
            self.assertEqual((card["task"], card["candidate"]),
                             (self.task, self.prepared["candidate"]))
            self.wait_endpoint(card["user_url"], self.task, self.prepared["candidate"])
            self.assertEqual(self.opened_urls(), [card["user_url"]])

    def test_explicit_checkout_recovers_from_locator_after_empty_default_state(self):
        with self.flight("remote", installed_settings=True, work_links=False):
            browser, env = self.browser_fixture()
            index = self.area / "xdg" / "flightcheck"
            locator, = index.glob("*/active-checkouts/*.json")
            alternate = index / "other-worker-namespace" / "active-checkouts"
            alternate.mkdir(mode=0o700, parents=True)
            locator.rename(alternate / locator.name)
            self.assertNotEqual(Path(env["FLIGHTCHECK_STATE_DIR"]), self.state_root)

            direct = ("--ssh", "fixture-worker", "--checkout", self.checkout)
            code, unmatched = self.recover("browser", browser, env, (*direct, "--task", "unmatched"))
            self.assertEqual((code, unmatched["failed_layer"]), (1, "flight-selection"), unmatched)
            self.assertEqual(unmatched["choices"], [])
            self.assertFalse((self.area / "browser-requests.jsonl").exists())

            code, card = self.recover("browser", browser, env, (*direct, "--task", self.task))
            self.assertEqual(code, 0, card)
            self.assertEqual((card["task"], card["candidate"]),
                             (self.task, self.prepared["candidate"]))
            self.wait_endpoint(card["user_url"], self.task, self.prepared["candidate"])
            self.assertEqual(self.opened_urls(), [card["user_url"]])
            rows = [json.loads(line) for line in (self.area / "ssh-results.jsonl").read_text().splitlines()
                    if "recovery-targets" in json.loads(line)["args"][-1]]
            self.assertEqual(json.loads(rows[0]["stdout"])["targets"], [])
            self.assertTrue(any(str(self.state_root) in row["args"][-1] for row in rows))

    def test_stale_discovery_profile_recovers_unique_registered_project(self):
        with self.flight("remote"):
            browser, env, profile = self.stale_discovery_profile()
            original = profile.read_bytes()
            protected = self.protected_flight_state()
            # The stale profile is only a discovery hint. It never owned a route
            # and neither its old helper nor its interpreter exists.
            code, card = self.recover("browser", browser, env)
            self.assertEqual(code, 0, card)
            self.assertEqual((card["task"], card["candidate"]),
                             (self.task, self.prepared["candidate"]))
            self.wait_endpoint(card["user_url"], self.task, self.prepared["candidate"])
            self.assertEqual(profile.read_bytes(), original)
            self.assertEqual(self.protected_flight_state(), protected)
            self.assertEqual(self.opened_urls(), [card["user_url"]])
            # A legacy multiplexed connection may not have logged its key,
            # even though it used the same trusted SSH transport.
            current, = (path for path in profile.parent.glob("*.json") if path != profile)
            recorded = json.loads(current.read_text())
            recorded["ssh_profile"]["host_key_fingerprint"] = "unavailable"
            current.write_text(json.dumps(recorded))
            code, again = self.recover("browser", browser, env)
            self.assertEqual(code, 0, again)
            self.assertEqual((again["task"], again["candidate"], again["user_url"]),
                             (card["task"], card["candidate"], card["user_url"]))
            self.assertEqual(self.opened_urls(), [card["user_url"]])
            self.assertEqual(profile.read_bytes(), original)

    def test_stale_profile_offers_registered_projects_before_opening(self):
        with self.flight("remote"):
            browser, env, profile = self.stale_discovery_profile()
            neighbor, second = self.second_live_flight()
            original = profile.read_bytes()
            code, result = self.recover("browser", browser, env)
            self.assertEqual((code, result["failed_layer"]), (1, "project-selection"), result)
            self.assertEqual({(row["checkout"], row["task"]) for row in result["choices"]},
                             {(str(self.checkout), self.task), (str(neighbor), "flight-b")})
            self.assertEqual(result["next_action"]["action"], "select-registered-project")
            self.assertFalse((self.area / "browser-requests.jsonl").exists())
            self.assertNotIn("http", result["footer"])
            # Selecting the registered project via the same confirmed
            # transport must override the profile's stale discovery context.
            code, selected = self.recover("browser", browser, env,
                                         ("--ssh", result["next_action"]["ssh"], "--checkout", neighbor, "--task", "flight-b"))
            self.assertEqual(code, 0, selected)
            self.assertEqual((selected["task"], selected["candidate"]), ("flight-b", second["candidate"]))
            self.wait_endpoint(selected["user_url"], "flight-b", second["candidate"])
            code, same = self.recover("browser", browser, env,
                                     ("--profile", profile.stem, "--checkout", neighbor, "--task", "flight-b"))
            self.assertEqual(code, 0, same)
            self.assertEqual(same["user_url"], selected["user_url"])
            self.assertEqual(profile.read_bytes(), original)

    def test_stale_discovery_distinguishes_a_locator_prefix_from_the_full_registry(self):
        with self.flight("remote"):
            browser, env, profile = self.stale_discovery_profile()
            neighbor, second = self.second_live_flight()
            original = profile.read_bytes()
            root = Path(env["XDG_STATE_HOME"]) / "flightcheck"
            first, = (path for path in root.glob("*/active-checkouts/*.json")
                      if json.loads(path.read_text()).get("task") == self.task)
            prefix = root / "000-fixture-prefix" / "active-checkouts"
            prefix.mkdir(mode=0o700, parents=True)
            lead = prefix / ("0-" + first.name)
            lead.write_bytes(first.read_bytes())
            lead.chmod(0o600)
            for number in range(32):
                dead = prefix / f"1-{number:02}.json"
                dead.write_text(json.dumps({"checkout": str(self.area / f"missing-{number}"),
                                            "checkout_binding": {"fixture": True}, "task": "missing"}))
                dead.chmod(0o600)

            code, choices = self.recover("browser", browser, env)
            self.assertEqual((code, choices.get("failed_layer")), (1, "project-selection"), choices)
            self.assertEqual({entry["task"] for entry in choices["choices"]}, {self.task, "flight-b"})
            self.assertFalse((self.area / "browser-requests.jsonl").exists())
            self.assertEqual(profile.read_bytes(), original)
            code, exact = self.recover("browser", browser, env,
                                       ("--checkout", neighbor, "--task", "flight-b"))
            self.assertEqual(code, 0, exact)
            self.assertEqual((exact["task"], exact["candidate"]), ("flight-b", second["candidate"]))
            self.wait_endpoint(exact["user_url"], exact["task"], exact["candidate"])
            self.assertEqual(self.opened_urls(), [exact["user_url"]])
            self.assertEqual(profile.read_bytes(), original)

    def opened_urls(self):
        return [json.loads(line)[0] for line in (self.area / "browser-requests.jsonl").read_text().splitlines()]

    def test_unavailable_recorded_flight_with_live_neighbor(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            neighbor, second = self.second_live_flight(self.area / "browser-state")
            second_connection = second["connection"]
            neighbor_files = self.preserved_state(neighbor)
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            profile_bytes = profile.read_bytes()
            protected = self.protected_flight_state()
            # Both Registry-bound advertisements, processes and endpoints are
            # live before the explicit recorded flight is resumed.
            code, resumed = self.recover()
            self.assertEqual(code, 0, resumed)
            self.assertEqual((resumed["task"], resumed["candidate"], resumed["context"]),
                             (self.task, first["candidate"], first["context"]))
            self.wait_endpoint(second_connection["user_url"], "flight-b", second["candidate"])
            old_checkout = self.checkout
            unavailable = self.area / "temporarily-unavailable-recorded-checkout"
            self.stop_owned_pid(json.loads((self.directory / "monitor.json").read_text()).get("pid"))
            old_checkout.rename(unavailable)
            try:
                # The browser profile's recorded discovery checkout is gone;
                # a healthy neighboring advertisement cannot replace it.
                code, blocked = self.recover("browser", browser, env)
                self.assertEqual((code, blocked["status"]), (1, "blocked"), blocked)
                self.assertNotEqual(blocked.get("task"), "flight-b")
                self.assertNotIn("http", blocked["footer"])
                self.assertIsInstance(blocked.get("next_action"), dict)
                self.assertEqual(profile.read_bytes(), profile_bytes)
                self.assertEqual(self.registry.path.read_bytes(), protected["registry"])
                self.assertEqual(self.preserved_state(neighbor), neighbor_files)
                current = json.loads(Path(second["connection_path"]).read_text())
                self.assertEqual((current["pid"], current["supervisor_pid"], current["user_url"]),
                                 (second_connection["pid"], second_connection["supervisor_pid"], second_connection["user_url"]))
                os.kill(current["pid"], 0); os.kill(current["supervisor_pid"], 0)
                self.wait_endpoint(current["user_url"], "flight-b", second["candidate"])

                # Combining two profiles on the authenticated transport must
                # retain the ownership of the unavailable recorded flight.
                stale = json.loads(profile_bytes)
                deleted = self.area / "another-deleted-project"
                stale["context"]["repository"] = str(deleted / ".git")
                stale["discovery"]["checkout"] = str(deleted)
                other_profile = profile.with_name("f" * 24 + ".json")
                other_profile.write_text(json.dumps(stale))
                other_profile.chmod(0o600)
                requests = (self.area / "browser-requests.jsonl").read_bytes()
                code, blocked = self.recover("browser", browser, env)
                self.assertEqual((code, blocked["failed_layer"]), (1, "project-selection"), blocked)
                self.assertEqual(blocked["choices"], [{"checkout": str(neighbor), "task": "flight-b"}])
                self.assertNotIn("http", blocked["footer"])
                self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), requests)
                self.assertEqual(profile.read_bytes(), profile_bytes)
            finally:
                unavailable.rename(old_checkout)
            self.assertEqual(self.protected_flight_state(), protected)

    def test_occupied_browser_route_and_candidate_rollover(self):
        from urllib.parse import urlsplit
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            _, second = self.second_live_flight(self.area / "browser-state")
            second_record = second["connection"]
            target, = [p for p in (self.area / "browser-state").glob("connections/*/connection.json")
                       if json.loads(p.read_text())["task"] == self.task]
            protected = self.protected_flight_state()
            self.stop_connection(target)
            code, free = self.recover("browser", browser, env, ("--task", self.task))
            self.assertEqual(code, 0, free)
            self.assertEqual((free["user_url"], free["candidate"]), (first["user_url"], first["candidate"]))
            self.wait_endpoint(second_record["user_url"], "flight-b", second["candidate"])
            self.stop_connection(target)
            server = ThreadingHTTPServer(("127.0.0.1", urlsplit(first["user_url"]).port), UnrelatedEndpoint)
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                code, occupied = self.recover("browser", browser, env, ("--task", self.task))
                self.assertEqual((code, occupied["status"]), (1, "blocked"), occupied)
                self.assertNotIn("http", occupied["footer"])
                guidance = occupied.get("error", "") + occupied.get("guidance", "")
                self.assertRegex(guidance.lower(), "occupied|preserved|reconcil")
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                try:
                    connection.request("GET", "/unrelated")
                    self.assertEqual(connection.getresponse().read(), b"Unrelated process remains alive")
                finally:
                    connection.close()
                self.wait_endpoint(second_record["user_url"], "flight-b", second["candidate"])
                self.assertEqual(self.protected_flight_state(), protected)
            finally:
                server.shutdown(); server.server_close(); thread.join(2)
            requests = (self.area / "browser-requests.jsonl").read_bytes()
            old_route = json.loads((self.directory / "reply-route.json").read_text())
            old_stamp = old_route.get("route_verification", {})
            boundary = self.area / "rollover-before-confirmation"
            controlled = dict(env, SSH_BARRIER=str(boundary), SSH_BARRIER_TASK=self.task)
            process = subprocess.Popen([sys.executable, "-B", str(self.dispatch), "recover", "--json",
                                        "--machine", "browser", "--project", str(browser), "--task", self.task],
                                       cwd=browser, env=controlled, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                reached = self.wait_boundary(boundary, process)
                self.assertIn("--connection-confirmation", reached["command"])
                self.assertIn(first["candidate"], reached["command"])
                # Observe the exact old endpoint while confirmation is held,
                # then publish the changed candidate before the real worker
                # receives the old confirmation. No timing sleep is an oracle.
                self.wait_endpoint(first["user_url"], self.task, first["candidate"])
                (self.checkout / "existing.txt").write_text("Candidate changed at the controlled confirmation boundary.\n")
                changed = self.prepare("remote")
                self.assertNotEqual(changed["candidate"], first["candidate"])
                self.wait_endpoint(changed["host_url"], self.task, changed["candidate"])
                (boundary / "release").touch()
                stdout, stderr = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 1, stdout + stderr)
                blocked = json.loads(stdout)
                self.assertEqual(blocked["status"], "blocked", blocked)
                self.assertNotIn("http", blocked["footer"])
                self.assertNotEqual(blocked.get("browser_rendering"), "verified")
                current = json.loads((self.directory / "reply-route.json").read_text())
                proof = current.get("route_verification", {})
                self.assertFalse(proof.get("candidate") == first["candidate"]
                                 and proof.get("observed_at", 0) > old_stamp.get("observed_at", 0),
                                 "The rejected old candidate cannot acquire a new verification stamp")
                self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), requests)
                live_second = json.loads(Path(second["connection_path"]).read_text())
                self.assertEqual((live_second["pid"], live_second["supervisor_pid"], live_second["user_url"]),
                                 (second_record["pid"], second_record["supervisor_pid"], second_record["user_url"]))
                os.kill(live_second["pid"], 0); os.kill(live_second["supervisor_pid"], 0)
                self.wait_endpoint(live_second["user_url"], "flight-b", second["candidate"])
                after = self.protected_flight_state()
                for key in set(protected) - {"candidate"}:
                    self.assertEqual(after[key], protected[key], key)
            finally:
                (boundary / "release").touch() if boundary.exists() else None
                if process.poll() is None:
                    process.terminate(); process.communicate(timeout=5)

    def test_settings_transition_during_card_recovery(self):
        from urllib.parse import urlsplit
        for transition in ("initial-disabled", "disabled", "revoked", "expired"):
            with self.subTest(transition=transition), self.flight(
                    "remote", installed_settings=True, settings_enabled=transition != "initial-disabled"):
                browser, env = self.browser_fixture()
                boundary = self.area / "settings-before-protected-mint"
                env.update(SSH_BARRIER=str(boundary), SSH_BARRIER_MATCH="--connector-action mint")
                code, card = self.settings_card_entry(browser, env)
                self.assertEqual(code, 0, card)
                if transition == "initial-disabled":
                    self.assertNotEqual(card.get("settings", {}).get("status"), "available", card)
                    self.assertEqual(list((self.area / "browser-state/project-settings").glob("*/connection.json")), [])
                    self.assertNotIn("bootstrap", json.dumps(card))
                    self.wait_endpoint(card["user_url"], self.task, card["candidate"])
                    continue
                self.assertEqual(card["settings"]["status"], "available", card)
                settings_record_path, = (self.area / "browser-state/project-settings").glob("*/connection.json")
                settings_record = json.loads(settings_record_path.read_text())
                opener_url = settings_record["recovery_url"]
                self.assertEqual(opener_url, card["settings"]["recovery"]["url"])
                protected = self.protected_flight_state()
                request_path = self.area / "browser-requests.jsonl"
                requests = request_path.read_bytes() if request_path.exists() else b""
                with patch_environment(self.env):
                    service = self.settings_backend.Settings(self.settings_engine, self.checkout,
                                                            reference="Isolated #136 transition witness")
                if transition == "disabled":
                    with patch_environment(self.env):
                        current = self.settings_cli.configuration_model(self.settings_engine, self.checkout).snapshot(self.checkout)
                        plan, _ = self.settings_cli.configuration_plan(
                            self.settings_engine, self.checkout, {"browser_settings_enabled": False},
                            current["revision"], "Fixture owner validated configuration-file administration")
                        self.settings_cli.configuration_apply(self.settings_engine, self.checkout, plan, adoption=False)
                    # The explicitly administered policy transition is not an
                    # effect of the protected opener action being tested.
                    protected = self.protected_flight_state()
                outcome, errors = [], []
                def action():
                    parsed = urlsplit(opener_url)
                    connection = HTTPConnection(parsed.hostname, parsed.port, timeout=30)
                    try:
                        connection.request("POST", parsed.path, body=b"{}", headers={
                            "Origin": settings_record["origin"], "Content-Type": "application/json",
                            "X-FlightCheck-Settings-Open": "1"})
                        response = connection.getresponse()
                        outcome.append((response.status, json.loads(response.read())))
                    except BaseException as error:
                        errors.append(error)
                    finally:
                        connection.close()
                worker = threading.Thread(target=action); worker.start()
                try:
                    if transition != "disabled":
                        reached = self.wait_boundary(boundary)
                        self.assertIn("--connector-action mint", reached["command"])
                        # The actual SettingsConnection has resolved context,
                        # checked policy and re-registered. Change REAL #136
                        # authority immediately before its real backend mint.
                        with patch_environment(self.env):
                            if transition == "revoked":
                                self.assertEqual(service.authority.clear(settings_record["connection_id"])["status"], "cleared")
                            else:
                                # Real policy/integrity checks precede the
                                # registration clock read. Allow them to finish,
                                # then observe the real shortened lease expire.
                                expiry = time.time() + 5
                                service.authority.register(settings_record["connection_id"], settings_record["origin"],
                                                           opener_url, expiry)
                                while time.time() <= expiry:
                                    time.sleep(.01)
                    with patch_environment(self.env):
                        authority_path = service.authority.path
                        authority_before = authority_path.read_bytes()
                    if boundary.exists():
                        (boundary / "release").touch()
                    worker.join(30)
                    self.assertFalse(worker.is_alive(), "The protected action must terminate within its bounded deadline")
                    self.assertFalse(errors, repr(errors))
                    status, denied = outcome[0]
                    self.assertIn(status, (403, 503), denied)
                    self.assertIn(denied["status"], ("denied", "expired", "unavailable"))
                    self.assertNotIn("bootstrap", json.dumps(denied))
                    self.assertEqual(authority_path.read_bytes(), authority_before,
                                     "A denied action cannot recreate authority or mint a bootstrap")
                    self.assertEqual(request_path.read_bytes() if request_path.exists() else b"", requests)
                    self.assertEqual(self.protected_flight_state(), protected)
                    self.assertEqual(json.loads(settings_record_path.read_text())["connection_id"],
                                     settings_record["connection_id"])
                    # The same supported fixed Settings opener is retained;
                    # denial never sends capability material through the card.
                    self.assertEqual(card["settings"]["recovery"]["url"], opener_url)
                    self.wait_endpoint(card["user_url"], self.task, card["candidate"])
                finally:
                    if boundary.exists():
                        (boundary / "release").touch()
                    worker.join(30)

    def test_disabled_settings_does_not_block_card_opening(self):
        with self.flight("remote", installed_settings=True, settings_enabled=False):
            browser, env = self.browser_fixture()
            # This additive #140 public behavior is intentionally separate from
            # the cross-version Settings policy compatibility witness above.
            code, card = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
            self.assertEqual(code, 0, card)
            self.assertNotEqual(card.get("settings", {}).get("status"), "available", card)
            self.assertEqual(list((self.area / "browser-state/project-settings").glob("*/connection.json")), [])
            requests = (self.area / "browser-requests.jsonl").read_text().splitlines()
            self.assertEqual(len(requests), 1)
            self.assertEqual(json.loads(requests[0]), [card["user_url"]])
            self.assertNotIn("bootstrap", json.dumps(card))
            self.wait_endpoint(card["user_url"], self.task, card["candidate"])

    def test_public_registered_recovery_rejects_source_less_external_authority(self):
        observations = []
        for mode in ("valid", "recovery-only", "unbound-source", "mismatched-source"):
            with self.subTest(mode=mode), self.flight("remote", installed_settings=True):
                browser, env = self.browser_fixture()
                monitor_path = self.directory / "monitor.json"
                monitor = json.loads(monitor_path.read_text())
                self.stop_owned_pid(monitor["pid"])
                self.assertEqual(monitor["recovery"]["checkout_binding"],
                                 {"registry": str(self.registry.directory), "flight": self.task})
                with patch_environment(self.env):
                    default = self.guard.default_registry(self.checkout)
                    decoy_checkout = self.worktree(self.area / "default-name-collision", "default-topic")
                    decoy = self.record(decoy_checkout, self.task)
                    decoy.update(task=self.task, card=self.task, issues=[999], pull_requests=[299])
                    self.guard.adopt(decoy_checkout, default, decoy, base=self.base,
                                     client_observation=self.observation, policy=self.policy)
                    service = self.settings_backend.Settings(self.settings_engine, self.checkout,
                                                            reference="Isolated retained-owner authority witness")
                    authority = service.authority.path
                external = self.registry.get(self.task)
                decoy = default.get(self.task)
                self.assertEqual((external["flight"], external["task"], external["card"]),
                                 (decoy["flight"], decoy["task"], decoy["card"]))
                self.assertNotEqual(external["checkout"]["path"], decoy["checkout"]["path"])
                self.assertNotEqual(external["issues"], decoy["issues"])
                self.assertNotEqual(external["pull_requests"], decoy["pull_requests"])
                collision = {"external": external, "default": decoy}
                default_before = default.path.read_bytes()
                authority_before = authority.read_bytes() if authority.exists() else None
                if mode == "recovery-only":
                    monitor.pop("details_source")
                    monitor.pop("source_value")
                    monitor_path.write_text(json.dumps(monitor))
                elif mode == "unbound-source":
                    details = json.loads(self.details.read_text())
                    details.pop("checkout_binding")
                    monitor["source_value"] = details
                    monitor_path.write_text(json.dumps(monitor))
                    self.details.write_text(json.dumps(details))
                elif mode == "mismatched-source":
                    details = json.loads(self.details.read_text())
                    details["checkout_binding"]["registry"] = str(default.directory)
                    self.details.write_text(json.dumps(details))
                protected = self.protected_flight_state()
                paths = (self.directory / "status.json", self.directory / "endpoint.json", self.directory / "reply-route.json")
                initial = [path.read_bytes() for path in paths]
                prior = json.loads(initial[0])
                self.assertEqual(prior["execution"]["path"], str(self.checkout))
                self.assertEqual({row["label"] for row in prior["links"]}, {"#82", "#182"})
                code, result = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
                if mode == "valid":
                    from urllib.parse import urlsplit
                    self.assertEqual((code, result["publication"]), (0, "verified"), result)
                    self.assertEqual(result["settings"]["status"], "available", result)
                    self.assertEqual(paths[1].read_bytes(), initial[1])
                    current = json.loads(paths[0].read_bytes())
                    self.assertEqual(current["execution"], prior["execution"])
                    self.assertEqual([(row["kind"], row["url"], row.get("flight")) for row in current["links"]],
                                     [(row["kind"], row["url"], row.get("flight")) for row in prior["links"]])
                    self.assertEqual(json.loads(paths[2].read_bytes())["host_url"], json.loads(initial[2])["host_url"])
                    self.wait_endpoint(result["user_url"], self.task, prior["candidate"])
                    card_forward = f"127.0.0.1:{urlsplit(result['user_url']).port}:127.0.0.1:{urlsplit(result['host_url']).port}"
                    settings_path, = (self.area / "browser-state/project-settings").glob("*/connection.json")
                    settings_record = json.loads(settings_path.read_text())
                    settings_forward = f"127.0.0.1:{settings_record['local_port']}:127.0.0.1:{settings_record['remote_port']}"
                    self.assertEqual(settings_record["settings_url"], result["settings"]["url"])
                    self.assertCountEqual(self.ssh_forwards(), [card_forward, settings_forward])
                    self.assertEqual([json.loads(line) for line in (self.area / "browser-requests.jsonl").read_text().splitlines()],
                                     [[result["user_url"]]])
                else:
                    self.assertEqual((code, result["status"]), (1, "blocked"), result)
                    self.assertRegex(result.get("error", ""), "binding|source")
                    self.assertEqual([path.read_bytes() for path in paths], initial)
                    self.assertEqual(authority.read_bytes() if authority.exists() else None, authority_before)
                    self.assertEqual(self.ssh_forwards(), [])
                    self.assertFalse((self.area / "browser-requests.jsonl").exists())
                self.assertEqual(default.path.read_bytes(), default_before)
                self.assertEqual(self.protected_flight_state(), protected)
                observations.append({"mode": mode, "collision": collision, "result": result})
        if report := os.environ.get("FLIGHTCHECK_REPORT_DIR"):
            (Path(report) / "external-source-authority-recovery.json").write_text(json.dumps(observations, indent=2) + "\n")

    def test_fixture_drains_held_identify_before_removing_checkout(self):
        # The barrier is outside the fixture so it survives even if teardown
        # incorrectly removes the checkout while identify is still running.
        with tempfile.TemporaryDirectory() as witness, ThreadPoolExecutor(max_workers=1) as worker:
            boundary = Path(witness) / "identify"
            identify = None
            draining = threading.Event()
            flock = fcntl.flock

            def observe_drain(lock, operation):
                if lock.name == str(self.area / "ssh-probes.lock") and operation == fcntl.LOCK_EX:
                    try:
                        flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        draining.set()
                    else:
                        self.fail("The identify probe did not retain its lifetime lock")
                    flock(lock, operation)
                    entry = json.loads((self.area / "ssh-results.jsonl").read_text())
                    self.assertEqual(entry["returncode"], 0)
                    return
                flock(lock, operation)

            def release_held_probe():
                try:
                    self.assertTrue(draining.wait(8), "Fixture teardown never waited for the held identify")
                    self.assertTrue(self.checkout.is_dir())
                    self.assertIsNone(identify.poll())
                    before = self.ssh_records.read_bytes()
                    denied = subprocess.run(["ssh", "-G", "fixture-worker"], cwd=self.checkout, env=env,
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(denied.returncode, 255, denied.stdout + denied.stderr)
                    self.assertIn("Fixture SSH admission closed", denied.stderr)
                    self.assertEqual(self.ssh_records.read_bytes(), before)
                    self.assertFalse((self.area / "ssh-results.jsonl").exists())
                    self.assertIsNone(identify.poll())
                finally:
                    (boundary / "release").touch()

            try:
                with patch.object(fcntl, "flock", observe_drain), self.flight("remote", prepare=False):
                    _, env = self.browser_fixture()
                    command = shlex.join([sys.executable, "-B", str(self.checkout / "status-card/reply.py"),
                                          "identify", "--task", self.task])
                    held = dict(env, SSH_BARRIER=str(boundary), SSH_BARRIER_MATCH=" identify ")
                    identify = subprocess.Popen(["ssh", "fixture-worker", command], cwd=self.checkout, env=held,
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    self.assertIn(" identify ", self.wait_boundary(boundary, identify)["command"])
                    released = worker.submit(release_held_probe)
                self.assertTrue(draining.is_set(), "Teardown removed the fixture before draining identify")
                released.result(timeout=10)
                stdout, stderr = identify.communicate(timeout=5)
                self.assertEqual(identify.returncode, 0, stdout + stderr)
                self.assertEqual(json.loads(stdout)["status"], "identified")
                self.assertFalse(self.area.exists())
            finally:
                if boundary.exists():
                    (boundary / "release").touch()
                if identify is not None and identify.poll() is None:
                    identify.communicate(timeout=20)

    def test_explicit_browser_host_reconciliation_preserves_pending_operation(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            record, = (self.area / "browser-state").glob("connections/*/connection.json")
            # Explicit deterministic local-name drift, not actual machine proof.
            old_name = "fixture-browser-before-rename"
            saved = json.loads(profile.read_text()); saved["browser_host"] = old_name
            profile.write_text(json.dumps(saved)); profile.chmod(0o600)
            connection = json.loads(record.read_text())
            connection["opening"]["context"]["host"] = old_name
            record.write_text(json.dumps(connection)); record.chmod(0o600)
            original_profile = profile.read_bytes()
            pending = copy.deepcopy(connection["opening"])
            self.assertIn(pending["status"], ("requested", "unknown"))
            requests = (self.area / "browser-requests.jsonl").read_bytes()
            protected = self.protected_flight_state()
            original_ssh = self.ssh_records.read_bytes()
            code, blocked = self.recover("browser", browser, env)
            self.assertEqual((code, blocked["failed_layer"]), (1, "browser-host-identity"), blocked)
            self.assertEqual(blocked["next_action"]["machine"], socket.gethostname())
            self.assertEqual(profile.read_bytes(), original_profile)
            self.assertEqual(self.ssh_records.read_bytes(), original_ssh,
                             "Default hostname mismatch must block before SSH or mutation")
            # Direct connect does not silently reinterpret its route flag as
            # authority to migrate a local profile. It must fail before SSH.
            direct = [sys.executable, "-B", str(self.dispatch), "connect", "--json",
                      "--profile", profile.stem, "--checkout", str(self.checkout),
                      "--task", self.task, "--reconcile-route"]
            run = subprocess.run(direct, cwd=browser, env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            self.assertEqual(profile.read_bytes(), original_profile)
            self.assertEqual(self.ssh_records.read_bytes(), original_ssh)
            code, resumed = self.recover("browser", browser, env, ("--reconcile-route",))
            self.assertEqual(code, 0, resumed)
            self.assertEqual((resumed["task"], resumed["candidate"], resumed["user_url"]),
                             (first["task"], first["candidate"], first["user_url"]))
            self.assertEqual(resumed["browser_rendering"], "unobserved")
            self.assertEqual(resumed["layers"]["inspection"], "unavailable")
            now = json.loads(profile.read_text())
            history = now.pop("browser_host_reconciliations")
            self.assertEqual(now, dict(saved, browser_host=socket.gethostname()))
            self.assertEqual(len(history), 1)
            self.assertEqual({k: history[0][k] for k in ["profile", "from", "to", "context", "source"]},
                             {"profile": profile.stem, "from": old_name, "to": socket.gethostname(),
                              "context": saved["context"], "source": "explicit --reconcile-route"})
            reconciled_profile = profile.read_bytes()
            # Ordinary recovery and the supported direct same-project entry
            # retain the EXACT old intent, including original context/time.
            for direct_call in (False, True):
                if direct_call:
                    run = subprocess.run([x for x in direct if x != "--reconcile-route"], cwd=browser,
                                         env=env, capture_output=True, text=True, timeout=30)
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                else:
                    code, repeated = self.recover("browser", browser, env)
                    self.assertEqual(code, 0, repeated)
                    self.assertEqual(repeated["browser_rendering"], "unobserved")
                current = json.loads(record.read_text())
                self.assertEqual(current["opening"], pending)
                self.assertEqual((current["pid"], current["supervisor_pid"]),
                                 (connection["pid"], connection["supervisor_pid"]))
                self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), requests)
                self.assertEqual(profile.read_bytes(), reconciled_profile)
            self.assertEqual(self.protected_flight_state(), protected)

            # Model a second local rename in owned fixture metadata, with an
            # intermediate verified name. No actual OS identity is changed:
            # both names are deterministic inputs, not native qualification.
            intermediate = "fixture-intermediate-browser-name"
            second_rename = json.loads(profile.read_text())
            second_rename["browser_host"] = intermediate
            second_rename["browser_host_reconciliations"][-1]["to"] = intermediate
            profile.write_text(json.dumps(second_rename)); profile.chmod(0o600)
            code, again = self.recover("browser", browser, env, ("--reconcile-route",))
            self.assertEqual(code, 0, again)
            self.assertEqual(again["browser_rendering"], "unobserved")
            self.assertEqual(again["layers"]["inspection"], "unavailable")
            self.assertEqual(json.loads(record.read_text())["opening"], pending,
                             "Two verified name edges must retain the original intent context, status and timestamp")
            self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), requests,
                             "A second explicit rename must not open the pending card again")
            history = json.loads(profile.read_text())["browser_host_reconciliations"]
            self.assertEqual([(row["from"], row["to"]) for row in history],
                             [(old_name, intermediate), (intermediate, socket.gethostname())])
            reconciled_profile = profile.read_bytes()

            neighbor, second = self.second_live_flight()
            # No --profile argument: this exercises the explicit ssh/checkout
            # branch after reconciliation, with a legitimate distinct flight.
            direct_second = [sys.executable, "-B", str(self.dispatch), "connect", "--json",
                             "--ssh", "fixture-worker", "--checkout", str(neighbor),
                             "--card-dir", "status-card", "--remote-python", sys.executable,
                             "--remote-state-dir", str(self.area / "neighbor-state"), "--task", "flight-b"]
            run = subprocess.run(direct_second, cwd=browser, env=env,
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            second_result = json.loads(run.stdout)
            self.assertEqual((second_result["task"], second_result["candidate"]), ("flight-b", second["candidate"]))
            self.wait_endpoint(second_result["user_url"], "flight-b", second["candidate"])
            self.assertEqual(list((self.area / "browser-state/connection-profiles").glob("*.json")), [profile])
            self.assertEqual(profile.read_bytes(), reconciled_profile)
            self.assertEqual(json.loads(record.read_text())["opening"], pending)
            after = self.protected_flight_state()
            for key in set(protected) - {"registry"}:
                self.assertEqual(after[key], protected[key], key)

    def test_browser_host_reconciliation_rejects_unverified_bindings(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            record, = (self.area / "browser-state").glob("connections/*/connection.json")
            value = json.loads(profile.read_text()); value["browser_host"] = "fixture-old-browser-name"
            profile.write_text(json.dumps(value)); profile.chmod(0o600)
            original = profile.read_bytes(); connection = record.read_bytes()
            protected = self.protected_flight_state()
            requests = (self.area / "browser-requests.jsonl").read_bytes()
            for boundary, layer in (("auth", "ssh-authentication"), ("trust", "ssh-host-trust"),
                                    ("identity", "worker-identity"), ("destination", "ssh-profile"),
                                    ("ambiguous", "browser-host-identity")):
                with self.subTest(boundary=boundary):
                    effective = dict(env)
                    duplicate = profile.with_name("f" * 24 + ".json")
                    if boundary in ("auth", "trust", "identity"):
                        effective["SSH_FAILURE"] = boundary
                    elif boundary == "destination":
                        effective["SSH_EFFECTIVE_PORT"] = "2223"
                    else:
                        duplicate.write_bytes(original); duplicate.chmod(0o600)
                    try:
                        code, denied = self.recover("browser", browser, effective, ("--reconcile-route",))
                        self.assertEqual((code, denied["failed_layer"]), (1, layer), denied)
                        self.assertEqual(denied["browser_rendering"], "unobserved")
                        self.assertNotIn("http", denied["footer"])
                        self.assertEqual(profile.read_bytes(), original)
                        self.assertEqual(record.read_bytes(), connection)
                        self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), requests)
                        self.assertEqual(self.protected_flight_state(), protected)
                    finally:
                        duplicate.unlink(missing_ok=True)
            self.wait_endpoint(first["user_url"], self.task, first["candidate"])

    def test_browser_host_reconciliation_rejects_concurrent_profile_change(self):
        with self.flight("remote"):
            browser, env, first = self.connected_browser()
            profile, = (self.area / "browser-state/connection-profiles").glob("*.json")
            record, = (self.area / "browser-state").glob("connections/*/connection.json")
            value = json.loads(profile.read_text()); value["browser_host"] = "fixture-old-browser-name"
            profile.write_text(json.dumps(value)); profile.chmod(0o600)
            connection = record.read_bytes(); protected = self.protected_flight_state()
            requests = (self.area / "browser-requests.jsonl").read_bytes()
            boundary = self.area / "host-profile-readonly-discovery"
            effective = dict(env, SSH_BARRIER=str(boundary), SSH_BARRIER_MATCH="recovery-targets")
            process = subprocess.Popen([sys.executable, "-B", str(self.dispatch), "recover", "--json",
                                        "--machine", "browser", "--project", str(browser), "--reconcile-route"],
                                       cwd=browser, env=effective, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                reached = self.wait_boundary(boundary, process)
                self.assertIn("recovery-targets", reached["command"])
                value["fixture_concurrent_revision"] = "preserve this independently written owner value"
                profile.write_text(json.dumps(value)); profile.chmod(0o600)
                raced = profile.read_bytes()
                (boundary / "release").touch()
                stdout, stderr = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 1, stdout + stderr)
                blocked = json.loads(stdout)
                self.assertEqual(blocked["failed_layer"], "browser-host-identity")
                self.assertIn("changed during verification", blocked["error"])
                self.assertEqual(profile.read_bytes(), raced)
                self.assertEqual(record.read_bytes(), connection)
                self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), requests)
                self.assertEqual(self.protected_flight_state(), protected)
                self.wait_endpoint(first["user_url"], self.task, first["candidate"])
            finally:
                if boundary.exists():
                    (boundary / "release").touch()
                if process.poll() is None:
                    process.terminate(); process.communicate(timeout=5)


@contextlib.contextmanager
def patch_environment(value):
    from unittest.mock import patch
    with patch.dict(os.environ, value, clear=True):
        yield


class UnrelatedEndpoint(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"Unrelated process remains alive"
        self.send_response(200); self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def log_message(self, *args):
        pass


class NativeSnapshotEndpoint(BaseHTTPRequestHandler):
    """A second controlled HTTP route, deliberately not connector-owned."""
    def do_GET(self):
        expected = "/task/" + self.server.snapshot["task"] + "/status.json"
        if self.path != expected:
            self.send_error(404)
            return
        body = json.dumps(self.server.snapshot).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    unittest.main()
