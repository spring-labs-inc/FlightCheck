"""Additional exact #184 witnesses requested by independent CODE review."""

import json
import os
from pathlib import Path
import socket
import time
import unittest

from checkout_guard_cases import CheckoutCases
import test_card_recovery as recovery_fixtures


class CardRecoveryReviewerRequestTests(CheckoutCases, unittest.TestCase):
    # Reuse the established disposable public CLI/SSH fixture without inheriting
    # all its test methods into a second comprehensive collection.
    flight = recovery_fixtures.CardRecoveryTests.flight
    prepare = recovery_fixtures.CardRecoveryTests.prepare
    recover = recovery_fixtures.CardRecoveryTests.recover
    protected_flight_state = recovery_fixtures.CardRecoveryTests.protected_flight_state
    stop_owned_services = recovery_fixtures.CardRecoveryTests.stop_owned_services
    stop_owned_pid = recovery_fixtures.CardRecoveryTests.stop_owned_pid
    browser_fixture = recovery_fixtures.CardRecoveryTests.browser_fixture
    second_live_flight = recovery_fixtures.CardRecoveryTests.second_live_flight
    expire_fixture_producer = recovery_fixtures.CardRecoveryTests.expire_fixture_producer
    wait_endpoint = recovery_fixtures.CardRecoveryTests.wait_endpoint
    ssh_forwards = recovery_fixtures.CardRecoveryTests.ssh_forwards
    stop_connection = recovery_fixtures.CardRecoveryTests.stop_connection

    def retain_observation(self, name, value):
        if directory := os.environ.get("FLIGHTCHECK_REPORT_DIR"):
            (Path(directory) / name).write_text(json.dumps(value, indent=2) + "\n")

    def browser_instrumentation(self, env, source):
        directory = self.area / "reviewer-instrumentation"
        directory.mkdir(mode=0o700)
        (directory / "sitecustomize.py").write_text(source)
        env["PYTHONPATH"] = str(directory) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    def extend_fixture_ssh(self, before, after):
        executable = self.area / "browser-bin" / "ssh"
        source = executable.read_text()
        self.assertEqual(source.count(before), 1)
        executable.write_text(source.replace(before, after))

    def capture_write_boundary(self, env):
        root = Path(env["FLIGHTCHECK_STATE_DIR"])
        log = self.area / "persisted-connection-writes.jsonl"
        env.update(REVIEW_BROWSER_ROOT=str(root), REVIEW_WRITE_LOG=str(log))
        self.browser_instrumentation(env, '''\
import json
import os
from pathlib import Path

replace = os.replace
root = Path(os.environ["REVIEW_BROWSER_ROOT"])
log = Path(os.environ["REVIEW_WRITE_LOG"])

def observed_replace(source, destination, *args, **kwargs):
    replace(source, destination, *args, **kwargs)
    path = Path(destination)
    if path.name != "connection.json" or path.parent.parent != root / "connections":
        return
    # The actual atomic replacement has returned, but its caller cannot yet
    # remove the record or dispatch an opener. Capture every persisted record.
    try:
        value = json.loads(path.read_text())
        event = {"task": value.get("task"), "opening": value.get("opening"), "written": True}
    except (OSError, ValueError) as error:
        event = {"error": str(error), "written": True}
    descriptor = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(descriptor, (json.dumps(event) + "\\n").encode())
    finally:
        os.close(descriptor)

os.replace = observed_replace
''')
        return log

    def test_selected_recovery_preserves_neighbor_at_persisted_write_boundary(self):
        with self.flight("remote"):
            neighbor, original = self.second_live_flight()
            neighbor_directory, = (self.area / "neighbor-state").glob("*/tasks/flight-b")
            self.expire_fixture_producer(neighbor_directory)
            protected = {name: (neighbor_directory / name).read_bytes()
                         for name in ("status.json", "monitor.json", "endpoint.json", "reply-route.json")}
            browser, env = self.browser_fixture()
            log = self.capture_write_boundary(env)
            code, result = self.recover("browser", browser, env,
                                       ("--ssh", "fixture-worker", "--checkout", str(self.checkout),
                                        "--task", self.task))
            self.assertEqual(code, 0, result)
            self.wait_endpoint(result["user_url"], self.task, result["candidate"])
            self.assertEqual(result["discovery"], "active")

            state = Path(env["FLIGHTCHECK_STATE_DIR"])
            deadline = time.monotonic() + 18
            while time.monotonic() < deadline:
                if list(state.glob("connection-profiles/*/discovery.json")):
                    break
                time.sleep(.05)
            else:
                self.fail("The actual discovery watcher did not complete a full poll")
            ads = []
            for line in (self.area / "ssh-results.jsonl").read_text().splitlines():
                call = json.loads(line)
                if call["returncode"] or "recovery-targets" not in call["args"][-1]:
                    continue
                ads.extend(row for row in json.loads(call["stdout"])["targets"] if row["task"] == "flight-b")
            self.assertTrue(any(row["checkout"] == str(neighbor) and row["candidate"] == original["candidate"]
                                and row["producer_state"] == "expired" and not row["resume_eligible"]
                                for row in ads), ads)

            self.assertTrue(log.exists(), "The actual browser connection write was not observed")
            writes = [json.loads(line) for line in log.read_text().splitlines()]
            records = [json.loads(path.read_text()) for path in state.glob("connections/*/connection.json")]
            forwards = self.ssh_forwards()
            requests = (self.area / "browser-requests.jsonl").read_text().splitlines()
            neighbor_state = {name: (neighbor_directory / name).read_bytes() for name in protected}
            self.retain_observation("reviewer-T1.json", {
                "completed_poll": True, "sibling_announcements": ads, "persisted_writes": writes,
                "final_connection_tasks": [row["task"] for row in records], "forward_count": len(forwards),
                "opener_requests": requests, "neighbor_state_unchanged": neighbor_state == protected,
            })
            self.assertTrue(all(row.get("written") and "error" not in row for row in writes), writes)
            self.assertTrue(any(row.get("task") == self.task and row.get("opening") for row in writes), writes)
            self.assertEqual([row for row in writes if row.get("task") != self.task], [],
                             "Unsolicited sibling connection or opening intent was persisted")
            self.assertEqual([row["task"] for row in records], [self.task])
            self.assertEqual(len(forwards), 1)
            self.assertEqual(len(requests), 1)
            self.assertIn("/task/" + self.task + "/", requests[0])
            self.assertEqual(neighbor_state, protected)

    def test_expired_producer_names_worker_not_distinct_browser_machine(self):
        with self.flight("remote"):
            worker_host = self.prepared["context"]["host"]
            self.assertEqual(worker_host, socket.gethostname())
            browser_host = "fixture-browser-machine"
            self.assertNotEqual(worker_host, browser_host)
            self.wait_endpoint(self.prepared["host_url"], self.task, self.prepared["candidate"])
            self.expire_fixture_producer(self.directory)
            before = self.protected_flight_state()
            endpoint = (self.directory / "endpoint.json").read_bytes()
            browser, env = self.browser_fixture()
            env["REVIEW_BROWSER_HOST"] = browser_host
            self.browser_instrumentation(env, '''\
import os
import socket
if os.environ.get("REVIEW_BROWSER_HOST"):
    socket.gethostname = lambda: os.environ["REVIEW_BROWSER_HOST"]
''')
            # Preserve the actual worker hostname in the fixture's SSH command
            # execution. Only the browser-local processes see the test hostname.
            self.extend_fixture_ssh(
                ' run=subprocess.run(args[-1],shell=True,capture_output=True,text=True)',
                ' remote_env=dict(os.environ);remote_env.pop("REVIEW_BROWSER_HOST",None)\n'
                ' run=subprocess.run(args[-1],shell=True,capture_output=True,text=True,env=remote_env)',
            )
            code, result = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
            self.retain_observation("reviewer-T2.json", {
                "worker_host": worker_host, "browser_host": browser_host, "exit": code, "result": result,
                "forward_count": len(self.ssh_forwards()),
                "opener_requested": (self.area / "browser-requests.jsonl").exists(),
                "endpoint_unchanged": (self.directory / "endpoint.json").read_bytes() == endpoint,
                "protected_state_unchanged": self.protected_flight_state() == before,
            })
            self.assertEqual((code, result["status"], result["failed_layer"]),
                             (1, "blocked", "worker-producer"), result)
            self.assertEqual(result["execution_host"], browser_host)
            self.assertEqual(result["next_action"]["context"], "existing worker flight")
            self.assertEqual(result["next_action"]["machine"], worker_host)
            self.assertEqual(self.ssh_forwards(), [])
            self.assertFalse((self.area / "browser-requests.jsonl").exists())
            self.assertEqual((self.directory / "endpoint.json").read_bytes(), endpoint)
            self.assertEqual(self.protected_flight_state(), before)

    def alter_browser_endpoint(self, env):
        log = self.area / "browser-endpoint-responses.jsonl"
        env["REVIEW_RESPONSE_LOG"] = str(log)
        # Alter only the response body of the real forwarded status endpoint.
        # The fixture continues to use the real registered worker preparation,
        # SSH relay, URL, status code and page; no product check is mocked.
        self.extend_fixture_ssh(
            ' def handle(self):\n  if os.environ.get(\'SSH_FORWARD_MODE\')==\'never-ready\':',
            '''\
 def handle(self):
  if os.environ.get('REVIEW_RESPONSE_FIELD'):
   from http.client import HTTPConnection
   self.request.settimeout(2)
   request=b''
   while b'\\r\\n\\r\\n' not in request and len(request)<65536:
    packet=self.request.recv(4096)
    if not packet:return
    request+=packet
   method,path,_=request.split(b'\\r\\n',1)[0].decode().split(' ',2)
   upstream=HTTPConnection('127.0.0.1',int(remote),timeout=2)
   try:
    upstream.request(method,path)
    response=upstream.getresponse();body=response.read()
    if response.status==200 and path.endswith('/status.json'):
     original=json.loads(body);modified=dict(original);field=os.environ['REVIEW_RESPONSE_FIELD']
     modified[field]='other-fixture-task' if field=='task' else 'e'*64
     if modified[field]==original[field]:raise ValueError('The synthetic mismatch must be distinct')
     with Path(os.environ['REVIEW_RESPONSE_LOG']).open('a') as stream:
      stream.write(json.dumps({'status':response.status,'field':field,'before':original,'after':modified})+'\\n')
     body=json.dumps(modified).encode()
    headers=(f'HTTP/1.1 {response.status} {response.reason}\\r\\n'
             f'Content-Type: {response.getheader("Content-Type","application/octet-stream")}\\r\\n'
             f'Content-Length: {len(body)}\\r\\nConnection: close\\r\\n\\r\\n').encode()
    self.request.sendall(headers+body)
   finally:upstream.close()
   return
  if os.environ.get('SSH_FORWARD_MODE')=='never-ready':''',
        )
        return log

    def test_ordinary_saved_profile_rejects_each_mismatched_endpoint_identity(self):
        observations = []
        for field in ("task", "candidate"):
            with self.subTest(field=field), self.flight("remote"):
                expected_task = self.task
                expected_candidate = self.prepared["candidate"]
                self.wait_endpoint(self.prepared["host_url"], expected_task, expected_candidate)
                browser, env = self.browser_fixture()
                log = self.alter_browser_endpoint(env)
                code, first = self.recover("browser", browser, env, ("--ssh", "fixture-worker"))
                self.assertEqual(code, 0, first)
                state = Path(env["FLIGHTCHECK_STATE_DIR"])
                profile, = (state / "connection-profiles").glob("*.json")
                profile_bytes = profile.read_bytes()
                record, = (state / "connections").glob("*/connection.json")
                self.stop_connection(record)
                original = record.read_bytes()
                opening = (self.area / "browser-requests.jsonl").read_bytes()

                # The ordinary browser invocation supplies no profile, alias,
                # checkout, task, URL, state path or port arguments.
                code, blocked = self.recover("browser", browser, dict(env, REVIEW_RESPONSE_FIELD=field))
                responses = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertTrue(responses, "The mismatched forwarded HTTP response must be observed")
                for response in responses:
                    self.assertEqual(response["status"], 200)
                    before, after = response["before"], response["after"]
                    self.assertEqual((before["task"], before["candidate"]), (expected_task, expected_candidate))
                    self.assertEqual({key for key in before if before[key] != after[key]}, {field})
                    self.assertEqual(before.keys(), after.keys())

                observation = {"field": field, "expected_task": expected_task,
                               "expected_candidate": expected_candidate, "response_count": len(responses),
                               "representative_response": responses[0], "exit": code, "result": blocked,
                               "connection_unchanged": record.read_bytes() == original,
                               "profile_unchanged": profile.read_bytes() == profile_bytes,
                               "opener_unchanged": (self.area / "browser-requests.jsonl").read_bytes() == opening}
                observations.append(observation)
                self.retain_observation("reviewer-T3.json", observations)
                self.assertEqual((code, blocked["status"]), (1, "blocked"), blocked)
                self.assertEqual(blocked.get("failed_layer"), "endpoint-readiness", blocked)
                self.assertNotEqual(blocked["browser_reachability"], "verified")
                self.assertNotEqual(blocked.get("browser_rendering"), "verified")
                self.assertNotIn("http", blocked["footer"])
                self.assertEqual(blocked["next_action"]["machine"], socket.gethostname())
                self.assertIn("browser", blocked["next_action"]["context"])
                self.assertFalse(set(blocked["next_action"]) & {"url", "port", "checkout", "path"})
                self.assertEqual(record.read_bytes(), original)
                self.assertEqual(profile.read_bytes(), profile_bytes)
                self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), opening)

                # Return the original correct body through the same ordinary
                # saved-profile invocation. Verify the exact route and pair.
                code, restored = self.recover("browser", browser, env)
                self.assertEqual(code, 0, restored)
                self.assertEqual((restored["task"], restored["candidate"], restored["user_url"]),
                                 (expected_task, expected_candidate, first["user_url"]))
                self.assertEqual(restored["browser_reachability"], "verified")
                self.wait_endpoint(restored["user_url"], expected_task, expected_candidate)
                self.assertEqual(profile.read_bytes(), profile_bytes)
                observation["correct_pair"] = {"exit": code, "result": restored}
                self.retain_observation("reviewer-T3.json", observations)

                forwards = self.ssh_forwards()
                before_requests = (self.area / "browser-requests.jsonl").read_bytes()
                code, denied = self.recover("browser", browser, dict(env, SSH_CONNECTION="fixture remote caller"))
                self.assertEqual((code, denied["status"], denied["failed_layer"]),
                                 (1, "blocked", "browser-machine-execution"))
                self.assertEqual(self.ssh_forwards(), forwards)
                self.assertEqual((self.area / "browser-requests.jsonl").read_bytes(), before_requests)
                self.assertEqual(profile.read_bytes(), profile_bytes)
                observation["alternate_caller"] = {"exit": code, "result": denied,
                                                   "no_new_forward_or_open": True,
                                                   "profile_unchanged": True}
                self.retain_observation("reviewer-T3.json", observations)
