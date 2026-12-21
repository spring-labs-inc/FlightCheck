"""Installed task Settings refresh against owned, disposable loopback listeners."""

import contextlib
import fcntl
from http.client import HTTPConnection
import io
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

from card_fixture import complete
from foundation_config_cases import ConfigurationCases


class SettingsListenerRefreshTests(unittest.TestCase):
    config_fixture = ConfigurationCases.config_fixture
    config_module = ConfigurationCases.config_module
    config_git = ConfigurationCases.config_git

    @contextlib.contextmanager
    def stale_listener(self, stale_response, *, verify_stale=True):
        with self.config_fixture(runtime_cleanup=True) as (area, root, _, _, cli, _):
            from flightcheck_cli import settings

            installer = root / ".flightcheck/install.py"
            assets = installer.parent / "status-card"
            engine = cli.load_installer(installer)
            private = area / "settings-card"
            private.mkdir(mode=0o700)
            snapshot = private / "status.json"
            endpoint_path = private / "endpoint.json"
            task, candidate = "settings-flight", "fixture-candidate"
            with patch.object(sys, "path", [str(assets), *sys.path]):
                owner = self.config_module(assets / "maintainer.py", "settings_refresh_fixture_owner")
                owner.write_json(snapshot, owner.normalize({
                    "mode": "flight", "task": task, "title": "Settings refresh", "candidate": candidate,
                    **complete(candidate),
                }))
                owner.write_json(private / "reply-route.json", {"task": task, "checkout": str(root)})
                server = assets / "serve.py"
                original = server.read_bytes()
                needle = b"            adapter = self.settings_request()\n"
                self.assertIn(needle, original)
                # Only the first listener loads the stale behavior. Its
                # replacement loads the unmodified installed Settings handler.
                server.write_bytes(original.replace(needle, stale_response.encode() + needle, 1))
                try:
                    old = owner.start_listener(snapshot, owner.read_json(snapshot), 0)
                finally:
                    server.write_bytes(original)
                try:
                    owner.write_json(endpoint_path, old)
                    self.assertIsNotNone(owner.current_card(task, old["port"], candidate))
                    if verify_stale:
                        with contextlib.closing(HTTPConnection("127.0.0.1", old["port"], timeout=3)) as connection:
                            connection.request("GET", f"/task/{task}/settings/api/read")
                            response = connection.getresponse()
                            body = response.read()
                            if '"service_revision"' in stale_response:
                                self.assertEqual(response.status, 200)
                                self.assertEqual(json.loads(body)["service_revision"], "older-fixture")
                            else:
                                self.assertEqual(response.status, 404)
                    url = owner.card_url(task, old["port"])
                    route = {"task": task, "candidate": candidate, "publication": "verified", "status": "published",
                             "host_url": url, "user_url": url}
                    argv = [str(root), "--task", task, "--session", "settings-session",
                            "--card-status", str(snapshot), "--authorize-local-settings", "Fixture owner"]
                    # The fixture establishes the actual owned route above.
                    # Only its preparation is injected into the normal launcher.
                    with patch.dict(sys.modules, {"maintainer": owner}), patch.object(settings, "prepare_route", return_value=route):
                        yield settings, owner, engine, argv, snapshot, endpoint_path, old
                finally:
                    pids = {old["pid"], owner.read_json(endpoint_path).get("pid")}
                    for pid in pids - {None}:
                        try:
                            if os.waitpid(pid, os.WNOHANG)[0] == 0:
                                try:
                                    os.kill(pid, signal.SIGTERM)
                                except ProcessLookupError:
                                    pass
                                os.waitpid(pid, 0)
                        except ChildProcessError:
                            pass

    def test_task_settings_refresh_replaces_stale_listener_on_same_port(self):
        responses = {
            "missing handler": '            self.reply(404, b"Old listener", "text/plain"); return\n',
            "old revision": '            self.json_status({"service_revision": "older-fixture"}); return\n',
        }
        for name, response in responses.items():
            with self.subTest(name=name), self.stale_listener(response) as fixture:
                settings, owner, engine, argv, _, endpoint_path, old = fixture
                output = io.StringIO()
                with patch.object(owner.os, "kill", wraps=os.kill) as signals, contextlib.redirect_stdout(output):
                    self.assertEqual(settings.main(argv, engine), 0)
                signals.assert_called_once_with(old["pid"], signal.SIGTERM)
                latest = owner.read_json(endpoint_path)
                self.assertNotEqual(latest["pid"], old["pid"])
                self.assertEqual(latest["port"], old["port"])
                launch = urlsplit(output.getvalue().strip())
                self.assertEqual(launch.port, old["port"])
                self.assertEqual(launch.path, "/task/settings-flight/settings/")
                session = dict(parse_qsl(launch.fragment))
                headers = {"Authorization": "Bearer " + session["cap"],
                           **{"X-FlightCheck-" + key.title(): session[key] for key in ("project", "task", "session")}}
                with contextlib.closing(HTTPConnection("127.0.0.1", old["port"], timeout=3)) as connection:
                    connection.request("GET", launch.path + "api/read", headers=headers)
                    current = connection.getresponse()
                    self.assertEqual(current.status, 200)
                    self.assertEqual(json.loads(current.read())["service_revision"], settings.SERVICE_REVISION)

    def test_task_settings_refresh_preserves_listener_when_inspection_is_stale(self):
        stale = '            self.json_status({"service_revision": "older-fixture"}); return\n'
        for change in ("new publication", "restored publication", "changed listener record"):
            with self.subTest(change=change), self.stale_listener(stale) as fixture:
                settings, owner, engine, argv, snapshot, endpoint_path, old = fixture
                original = owner.read_json(snapshot)
                observed = []

                def during_inspection(command, **kwargs):
                    result = subprocess.run(command, **kwargs)
                    if command[:4] == ["ps", "-ww", "-p", str(old["pid"])]:
                        observed.append(result.returncode)
                        with owner.publication_lock(snapshot.parent):
                            if change == "changed listener record":
                                owner.write_json(endpoint_path, {**old, "pid": old["pid"] + 1000000})
                            else:
                                owner.write_json(snapshot, {**original, "title": "Published during process inspection"})
                                if change == "restored publication":
                                    owner.write_json(snapshot, original)
                    return result

                with (patch.object(owner, "subprocess", wraps=subprocess) as commands,
                      patch.object(owner.os, "kill") as signals,
                      patch.object(owner, "start_listener", wraps=owner.start_listener) as startup):
                    commands.run.side_effect = during_inspection
                    with self.assertRaisesRegex(ValueError, "Task listener changed"):
                        settings.main(argv, engine)
                self.assertEqual(observed, [0])
                signals.assert_not_called()
                startup.assert_not_called()
                served = owner.current_card("settings-flight", old["port"], "fixture-candidate")
                self.assertIsNotNone(served)
                self.assertEqual(served["title"], owner.read_json(snapshot)["title"])
                if change != "changed listener record":
                    self.assertEqual(owner.read_json(endpoint_path), old)

    def test_task_settings_refresh_bounds_complete_http_probe(self):
        stale = """            import fcntl, time
            if not getattr(self.server, "fixture_slow_settings", False):
                self.server.fixture_slow_settings = True
                self.reply(404, b"Old listener", "text/plain")
                return
            folder = self.server.task_file.parent
            with (folder / "listener.lock").open("a") as lifecycle:
                try:
                    fcntl.flock(lifecycle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    (folder / "during-probe").write_text("locked")
            body = b'{"service_revision":"older-fixture","padding":"' + b'x' * 70 + b'"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                for offset in range(0, len(body), 3):
                    self.wfile.write(body[offset:offset + 3])
                    self.wfile.flush()
                    time.sleep(0.15)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
"""
        with self.stale_listener(stale, verify_stale=False) as fixture:
            settings, owner, engine, argv, snapshot, endpoint_path, old = fixture
            started = []

            def shorten_deadline():
                now = time.monotonic()
                if not started:
                    started.append(now)
                    return now - 12
                return now

            with (patch.object(settings, "time", wraps=time) as clock,
                  patch.object(owner, "os", wraps=os) as process_os,
                  patch.object(owner, "start_listener", wraps=owner.start_listener) as startup):
                clock.monotonic.side_effect = shorten_deadline
                process_os.kill.side_effect = AssertionError("Tried to signal the serving listener")
                with self.assertRaisesRegex(ValueError, "refresh timed out"):
                    settings.main(argv, engine)
            self.assertLess(time.monotonic() - started[0], 4.5)
            self.assertEqual((snapshot.parent / "during-probe").read_text(), "locked")
            with (snapshot.parent / "listener.lock").open("a") as lifecycle:
                fcntl.flock(lifecycle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            process_os.kill.assert_not_called()
            startup.assert_not_called()
            self.assertEqual(owner.read_json(endpoint_path), old)
            self.assertIsNotNone(owner.current_card("settings-flight", old["port"], "fixture-candidate"))

    def test_task_settings_refresh_rejects_superseded_startup_observation(self):
        stale = '            self.json_status({"service_revision": "older-fixture"}); return\n'
        with self.stale_listener(stale) as fixture:
            settings, owner, engine, argv, snapshot, endpoint_path, old = fixture
            observed = []
            output = io.StringIO()
            read_card = owner.current_card
            start_listener = owner.start_listener
            published_title = "Published while confirming the replacement"

            def advance_after_verification(*args, **kwargs):
                current = read_card(*args, **kwargs)
                observed.append(current["title"])
                with owner.publication_lock(snapshot.parent):
                    owner.write_json(snapshot, {**owner.read_json(snapshot), "title": published_title})
                return current

            def during_start(*args, **kwargs):
                with patch.object(owner, "current_card", side_effect=advance_after_verification):
                    return start_listener(*args, **kwargs)

            with (patch.object(owner, "start_listener", side_effect=during_start) as startup,
                  patch.object(owner, "os", wraps=os) as process_os, contextlib.redirect_stdout(output)):
                process_os.kill.side_effect = os.kill
                with self.assertRaisesRegex(ValueError, "Task listener changed"):
                    settings.main(argv, engine)
            startup.assert_called_once()
            process_os.kill.assert_called_once_with(old["pid"], signal.SIGTERM)
            self.assertEqual(observed, ["Settings refresh"])
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(owner.read_json(snapshot)["title"], published_title)
            self.assertEqual(owner.read_json(endpoint_path), old)
            self.assertIsNone(owner.current_card("settings-flight", old["port"], "fixture-candidate"))
