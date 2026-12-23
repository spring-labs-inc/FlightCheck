"""Actual Chromium Next renderer fixture, using one disposable browser and local route."""
import copy
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

import test_next_card
from flightcheck_cli import next_card_server as server, next_controller as controller


ROOT = Path(__file__).resolve().parents[1]
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
DOM = """(() => {
    const el = id => document.getElementById(id);
    const card = el('card');
    if (!card) return {state: 'loading', url: location.href};
    return {url: location.href, flight_id: card.dataset.flightId, revision: Number(card.dataset.renderedRevision),
      state_revision: Number(card.dataset.stateRevision), state: card.dataset.cardState,
      stage: el('stage-context').textContent, title: el('title').textContent, issue: el('issue-link').textContent,
      issue_href: el('issue-link').getAttribute('href'), verdict: el('verdict').textContent,
      qualification: el('qualification').textContent, warning: el('attention').textContent,
      history: el('history').textContent, history_open: el('history-panel').open,
      checks_visible: !el('checks-panel').hidden, stages: [...el('stages').children].map(row => ({text: row.textContent, state: row.dataset.state})),
      related: [...el('related').children].map(row => ({flight_id: row.dataset.flight, state: row.dataset.state, text: row.textContent,
        href: row.querySelector('a').getAttribute('href')})),
      focus_id: document.activeElement?.id, visible: document.visibilityState, focused: document.hasFocus(),
      width: innerWidth, scroll_width: document.documentElement.scrollWidth, receipt: el('receipt-status').textContent};
})()"""


class Chromium:
    def __init__(self, executable, profile, headed):
        self.process = subprocess.Popen([shutil.which("node"), str(ROOT / "tests/next_card_chrome.cjs"),
                                        str(executable), str(profile), "headed" if headed else "headless"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       text=True, bufsize=1)
        try:
            self.ready = self.read(20)
            if not self.ready.get("ready"):
                raise RuntimeError(self.ready)
        except BaseException:
            self.close()
            raise

    def read(self, timeout=12):
        if not select.select([self.process.stdout], [], [], timeout)[0]:
            raise TimeoutError("Chromium fixture driver response was not available")
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("Chromium fixture driver ended")
        return json.loads(line)

    def call(self, action, **params):
        self.process.stdin.write(json.dumps({"action": action, **params}) + "\n")
        self.process.stdin.flush()
        result = self.read()
        if not result.get("ok"):
            raise RuntimeError(result)
        return result.get("result")

    def state(self):
        return self.call("eval", expression=DOM)

    def wait(self, condition, description, timeout=9):
        until = time.monotonic() + timeout
        while True:
            state = self.state()
            if condition(state):
                return state
            if time.monotonic() >= until:
                raise AssertionError(f"Renderer did not reach {description}: {state}")
            time.sleep(0.12)

    def close(self):
        if self.process.poll() is None:
            try:
                self.call("close")
                self.process.wait(timeout=8)
            except (OSError, TimeoutError, RuntimeError, subprocess.TimeoutExpired):
                self.process.terminate()
                self.process.wait(timeout=5)
        self.process.stdin.close()
        self.process.stdout.close()


def foreground_helper(directory):
    """Observe only the native foreground PID; never capture another application's screen."""
    if sys.platform != "darwin" or not shutil.which("clang"):
        return None
    source = directory / "foreground.m"
    source.write_text('''#import <AppKit/AppKit.h>
#include <stdio.h>
#include <stdlib.h>
int main(int argc, const char *argv[]) { @autoreleasepool {
    if (argc == 2) {
        NSRunningApplication *app = [NSRunningApplication runningApplicationWithProcessIdentifier:atoi(argv[1])];
        if (app) [app activateWithOptions:NSApplicationActivateIgnoringOtherApps];
    }
    printf("%d\\n", NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier);
} return 0; }
''')
    executable = directory / "foreground"
    compiled = subprocess.run(["clang", "-framework", "AppKit", str(source), "-o", str(executable)],
                              capture_output=True, text=True, timeout=30)
    return executable if compiled.returncode == 0 else None


class NextCardBrowserTests(unittest.TestCase):
    def test_renderer_recovery_and_attribution(self):
        executable = os.environ.get("NEXT_CARD_CHROME") or (str(CHROME) if CHROME.is_file() else shutil.which("chromium") or shutil.which("google-chrome"))
        if not executable or not shutil.which("node"):
            self.skipTest("A local Chromium executable and Node with WebSocket support are required")
        fixture = test_next_card.CardTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        offset = 0.0
        fixture.store.clock = lambda: time.time() + offset
        headed = os.environ.get("NEXT_CARD_HEADED") == "1"
        artifact_dir = Path(os.environ.get("NEXT_CARD_SCREENSHOTS", str(fixture.root / "screenshots")))
        artifact_dir.mkdir(parents=True, exist_ok=True)
        report = {"browser_mode": "headed" if headed else "headless", "observations": [], "events": {}}
        observe_foreground = foreground_helper(fixture.root) if headed else None
        browser = Chromium(executable, fixture.root / "browser-profile", headed)
        self.addCleanup(browser.close)
        report["browser"] = browser.ready["version"]
        browser.call("width", width=440)

        def measure_foreground(state):
            try:
                window = browser.call("window").get("bounds", {}).get("windowState")
            except RuntimeError:
                window = None
            pid = None
            if observe_foreground:
                result = subprocess.run([str(observe_foreground)], capture_output=True, text=True, timeout=3)
                if result.returncode == 0:
                    pid = int(result.stdout.strip())
            observation = {"document_visibility": state["visible"], "document_focused": state["focused"],
                           "window_state": window, "native_frontmost_matches_fixture": pid == browser.ready["pid"] if pid is not None else None}
            observation["foreground_visibility"] = ("observed" if headed and pid == browser.ready["pid"] and state["visible"] == "visible"
                                                   and state["focused"] and window in ("normal", "maximized", "fullscreen") else "unknown")
            return observation

        def capture(name, expected, started=None):
            state = browser.wait(expected, name)
            detected = time.perf_counter()
            self.assertLessEqual(state["scroll_width"], state["width"], name)
            target = artifact_dir / (name + ".png")
            dimensions = browser.call("screenshot", path=str(target))
            screenshot_at = time.perf_counter()
            after = browser.state()
            self.assertEqual((after["flight_id"], after["revision"], after["state"]), (state["flight_id"], state["revision"], state["state"]), name)
            foreground = measure_foreground(after)
            report["observations"].append({"name": name, "flight_id": state["flight_id"], "publication_revision": state["revision"],
                                           "controller_revision": state["state_revision"], "presentation_state": state["state"],
                                           "verdict": state["verdict"], "stage": state["stage"], "issue": state["issue"], "related": state["related"],
                                           "renderer_detected_ms": round((detected - started) * 1000, 2) if started is not None else None,
                                           "screenshot_ms_from_trigger": round((screenshot_at - started) * 1000, 2) if started is not None else None,
                                           "foreground_check_ms_from_trigger": round((time.perf_counter() - started) * 1000, 2) if started is not None else None,
                                           "screenshot": target.name, **dimensions, **foreground})
            return state

        def show_history():
            state = browser.state()
            if not state["history_open"]:
                browser.call("eval", expression="document.getElementById('history-summary').focus(); true")
                browser.call("key", key="Space")
                browser.wait(lambda value: value["history_open"], "keyboard disclosure")

        parent, identity = fixture.flight("Card reliability", {"issue": "https://github.com/example/demo/issues/184"})
        start = time.perf_counter()
        first = fixture.publish(parent, identity)
        report["events"]["initial_publication_ms"] = round((time.perf_counter() - start) * 1000, 2)
        initial_data = fixture.store.view(identity)
        with server.LocalCardHost(fixture.store) as host:
            before = time.perf_counter()
            endpoint = host.ensure(identity)
            report["events"]["initial_endpoint_ms"] = round((time.perf_counter() - before) * 1000, 2)
            opened = []
            def open_browser(url):
                opened.append(url)
                browser.call("open", url=url)
                if observe_foreground:
                    subprocess.run([str(observe_foreground), str(browser.ready["pid"])], capture_output=True, timeout=3)
            before = time.perf_counter()
            opening = host.request_open(identity, open_browser)
            report["events"]["initial_open_request_ms"] = round((time.perf_counter() - before) * 1000, 2)
            self.assertTrue(opening["opening_requested"])
            initial = capture("initial", lambda state: state["revision"] == first["publication_revision"] and state["state"] == "current", start)
            self.assertEqual(initial["flight_id"], identity)
            self.assertIn("Plan", initial["stage"])
            self.assertEqual(initial["issue_href"], "https://github.com/example/demo/issues/184")
            self.assertIn({"text": "—Evidence Review (Disabled)", "state": "skipped"}, initial["stages"])
            self.assertEqual(initial["verdict"], "Pending")
            browser.call("eval", expression="document.getElementById('issue-link').focus(); true")
            self.assertEqual(browser.state()["focus_id"], "issue-link")
            browser.call("key", key="Tab")
            self.assertNotEqual(browser.state()["focus_id"], "issue-link")
            # Parent is still in Plan while a distinct helper advances.
            helper, helper_id = fixture.flight("Publication repair", {"parent_flight_id": identity})
            fixture.progress(helper, "plan"); fixture.mutate(helper, "next")
            fixture.progress(helper, "implemented"); fixture.mutate(helper, "next")
            browser.call("width", width=900)
            start_helper = time.perf_counter(); fixture.publish(helper, helper_id)
            related = capture("parent-helper", lambda state: len(state["related"]) == 1 and state["related"][0]["state"] == "current", start_helper)
            self.assertIn("Plan", related["stage"]); self.assertIn("Cheap Tests", related["related"][0]["text"])
            self.assertEqual(related["related"][0]["href"], f"/card/{helper_id}/")
            # Synthetic clock advance expires only the helper; renewal belongs to the parent producer.
            offset += 31
            start_helper_pause = time.perf_counter(); renewed_parent = fixture.publish(parent, identity)
            related_stale = capture("parent-helper-paused", lambda state: state["revision"] == renewed_parent["publication_revision"] and
                                    state["state"] == "current" and state["related"] and state["related"][0]["state"] == "paused", start_helper_pause)
            self.assertIn("Last recorded", related_stale["related"][0]["text"])
            fixture.publish(helper, helper_id)
            fixture.complete(parent)
            browser.call("width", width=440)
            approved_time = time.perf_counter(); approved = fixture.publish(parent, identity)
            healthy = capture("healthy", lambda state: state["revision"] == approved["publication_revision"] and state["verdict"] == "APPROVE", approved_time)
            self.assertTrue(healthy["checks_visible"])
            original_view = fixture.store.view
            altered_helper = copy.deepcopy(original_view(identity))
            altered_helper["related"][0]["activity_at"] += 1
            with patch.object(fixture.store, "view", side_effect=lambda key, *a, **kw: altered_helper if key == identity else original_view(key, *a, **kw)):
                altered = browser.wait(lambda state: state["related"] and state["related"][0]["state"] == "degraded", "altered same-revision helper")
                self.assertEqual(altered["verdict"], "APPROVE")
                self.assertEqual(altered["state"], "current")
            browser.wait(lambda state: state["related"] and state["related"][0]["state"] == "current", "verified helper recovery")
            # Validate narrow width without horizontally clipping text or keyboard controls.
            browser.call("width", width=320)
            browser.wait(lambda state: state["width"] == 320, "narrow browser")
            self.assertLessEqual(browser.state()["scroll_width"], 320)
            browser.call("width", width=440)
            malformed = copy.deepcopy(fixture.store.view(identity)["current"])
            malformed["checks"][0]["subtests"] = 7
            invalid_time = time.perf_counter()
            with self.assertRaises(controller.Blocked): fixture.publish(parent, identity, proposed=malformed)
            browser.wait(lambda state: state["state"] == "degraded", "malformed update warning")
            show_history()
            degraded = capture("degraded", lambda state: state["state"] == "degraded", invalid_time)
            self.assertEqual(degraded["revision"], approved["publication_revision"])
            self.assertEqual(degraded["verdict"], "Pending"); self.assertIn("Historical verdict: APPROVE", degraded["history"])
            self.assertFalse(degraded["checks_visible"])
            valid = fixture.publish(parent, identity)
            browser.wait(lambda state: state["revision"] == valid["publication_revision"] and state["verdict"] == "APPROVE", "valid update recovery")
            # Delayed, wrong-flight and same-revision altered data are rejected by actual browser code.
            original_view = fixture.store.view
            wrong = copy.deepcopy(original_view(identity)); wrong["flight_id"] = helper_id
            changed = copy.deepcopy(original_view(identity)); changed["current"]["title"] = "Altered at same revision"
            bad_lease = copy.deepcopy(original_view(identity)); bad_lease["producer_expires_at"] += 120
            for label, unsuitable in (("Out-of-order", initial_data), ("wrong-flight", wrong), ("same publication revision", changed), ("invalid lease", bad_lease)):
                with patch.object(fixture.store, "view", side_effect=lambda key, *a, **kw: unsuitable if key == identity else original_view(key, *a, **kw)):
                    rejected = browser.wait(lambda state: state["state"] == "degraded" and state["revision"] == valid["publication_revision"], label)
                    self.assertEqual(rejected["verdict"], "Pending"); self.assertEqual(rejected["title"], healthy["title"])
                browser.wait(lambda state: state["state"] == "current" and state["verdict"] == "APPROVE", "matching observation recovery")
            # Native lease expiry while the endpoint repeats an old, still-current observation.
            expiry = fixture.store.load(identity)["expires_at"]
            remaining = expiry - fixture.store.clock()
            if remaining <= 4:
                valid = fixture.publish(parent, identity)
                browser.wait(lambda state: state["revision"] == valid["publication_revision"] and state["verdict"] == "APPROVE", "renewed expiry fixture")
                expiry = fixture.store.load(identity)["expires_at"]
            offset += max(0, expiry - fixture.store.clock() - 3)
            frozen = fixture.store.view(identity)
            self.assertEqual(frozen["state"], "current")
            with patch.object(fixture.store, "view", side_effect=lambda key, *a, **kw: frozen if key == identity else original_view(key, *a, **kw)):
                pause_trigger = time.perf_counter()
                paused = capture("paused", lambda state: state["state"] == "paused", pause_trigger)
                self.assertEqual(paused["verdict"], "Pending")
                self.assertIn("Producer observation expired", paused["warning"])
            report["events"]["expiry_fixture"] = "browser expired locally while repeated HTTP responses retained the same revision and server time"
            offset += 1
            valid = fixture.publish(parent, identity)
            browser.wait(lambda state: state["revision"] == valid["publication_revision"] and state["verdict"] == "APPROVE", "producer republish")
            # Candidate rollover before a producer publication: no stale current result survives.
            edit = time.perf_counter(); (parent.root / "product.txt").write_text("revised fixture\n")
            updated = capture("updating", lambda state: state["state"] == "updating", edit)
            self.assertEqual(updated["verdict"], "Pending"); self.assertIn("Historical verdict: APPROVE", updated["history"])
            rollover = fixture.publish(parent, identity)
            current = browser.wait(lambda state: state["revision"] == rollover["publication_revision"] and state["state"] == "current", "new work revision")
            self.assertIn("Implement", current["stage"]); self.assertEqual(current["verdict"], "Pending")
            fixture.git(parent.root, "add", "product.txt"); fixture.git(parent.root, "commit", "-qm", "Renewed synthetic candidate")
            fixture.progress(parent, "implemented"); fixture.mutate(parent, "next")
            fixture.counter += 1
            from types import SimpleNamespace
            parent.check(SimpleNamespace(flight=None, expected_revision=parent.status()["revision"], request_id=str(fixture.counter), id="cheap"))
            fixture.mutate(parent, "next"); fixture.mutate(parent, "review", role="CODE", verdict="APPROVE", reference="Synthetic response")
            fixture.mutate(parent, "next")
            before_loss = fixture.publish(parent, identity)
            browser.wait(lambda state: state["revision"] == before_loss["publication_revision"] and state["verdict"] == "APPROVE", "new candidate approval")
            saved = fixture.store.path(identity).read_bytes()
            outage = time.perf_counter(); host.stop_listener()
            lost = capture("disconnected", lambda state: state["state"] == "disconnected", outage)
            self.assertEqual(lost["verdict"], "Pending"); self.assertIn("Issue #184", lost["issue"])
            self.assertIn("Historical verdict: APPROVE", lost["history"])
            stop = threading.Event()
            with ThreadPoolExecutor(max_workers=1) as executor:
                recovery = time.perf_counter()
                monitor = executor.submit(host.maintain, identity, stop, 0.1)
                try:
                    # Observe HTTP separately; the browser independently retries without a new navigation.
                    until = time.monotonic() + 5
                    while True:
                        try: endpoint_recovered = server.probe(host.port, identity, host.route_id, timeout=0.5); break
                        except OSError:
                            if time.monotonic() >= until: raise
                            time.sleep(0.05)
                    report["events"]["restored_endpoint_ms"] = round((time.perf_counter() - recovery) * 1000, 2)
                    browser.call("width", width=900)
                    restored = capture("recovered", lambda state: state["revision"] == before_loss["publication_revision"] and state["state"] == "current" and state["verdict"] == "APPROVE", recovery)
                finally:
                    stop.set(); monitor.result(timeout=5)
            self.assertEqual(restored["url"], endpoint["card_url"])
            self.assertEqual(endpoint_recovered["card_url"], endpoint["card_url"])
            self.assertTrue(host.request_open(identity, open_browser)["already_requested"])
            self.assertEqual(len(opened), 1)
            self.assertEqual(fixture.store.path(identity).read_bytes(), saved)
            report["events"]["opening_requests"] = len(opened)
            report["events"]["same_route_recovery"] = True
            report["events"]["producer_record_unchanged_during_transport"] = True
            report["events"]["old_and_wrong_flight_responses_rejected"] = True
            report["events"]["altered_helper_progress_and_lease_rejected"] = True
            report["events"]["narrow_320_no_horizontal_overflow"] = True
        (artifact_dir / "observations.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps({"renderer_observations": len(report["observations"]), "browser": report["browser"],
                          "foreground_observed": sum(item["foreground_visibility"] == "observed" for item in report["observations"]),
                          "events": report["events"]}, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
