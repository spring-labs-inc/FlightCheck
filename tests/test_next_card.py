"""Bounded local fixtures for Next's Phase 2 projection and route boundaries."""
import copy
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from flightcheck_cli import next_card as cards
from flightcheck_cli import next_card_server as server
from flightcheck_cli import next_controller as controller


class CardTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="flightcheck-next-card-")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.registry = self.root / "registry"
        self.registry.mkdir(mode=0o700)
        self.time = 1000.0
        self.store = cards.CardStore(self.registry, clock=lambda: self.time, monotonic=lambda: self.time)
        self.token = b"a" * 32
        self.counter = 0

    def git(self, path, *args):
        return subprocess.check_output(["git", "-C", str(path), *args], stderr=subprocess.STDOUT, text=True).strip()

    def flight(self, name, context=None, origin="https://github.com/example/demo.git", registry=None):
        path = self.root / name
        path.mkdir()
        self.git(path, "init", "-q", "-b", "synthetic-topic", "--template=")
        self.git(path, "config", "user.name", "Synthetic owner")
        self.git(path, "config", "user.email", "fixture@example.invalid")
        self.git(path, "config", "core.hooksPath", os.devnull)
        self.git(path, "remote", "add", "origin", origin)
        (path / "product.txt").write_text("fixture\n")
        self.git(path, "add", "product.txt")
        self.git(path, "commit", "-qm", "Synthetic baseline")
        flight = controller.Controller(path, registry or self.registry)
        contract = {"title": name, "scope": "Synthetic card boundary", "owner_reference": "Fixture authorization",
                    "acceptance": ["Native check passes"], "checkout_branch": "synthetic-topic", "material_risk": False,
                    "risk_reason": "Bounded local scope", "ui": {"applicable": False, "reason": "CLI only"},
                    "checks": [{"id": "cheap", "stage": "CHEAP_TESTS", "command": [sys.executable, "-c", "print('fixture pass')"]}],
                    "authoritative_skip_reason": "Declared check is sufficient for this fixture"}
        if context is not None:
            contract["card_context"] = context
        state = flight.start(contract)
        return flight, state["flight_id"]

    def mutate(self, flight, operation, **payload):
        self.counter += 1
        args = SimpleNamespace(flight=None, expected_revision=flight.status()["revision"], request_id=str(self.counter))
        return flight.mutate(args, operation, payload)

    def progress(self, flight, kind):
        return self.mutate(flight, "progress", kind=kind, reference="Synthetic reference", surface=None)

    def complete(self, flight):
        self.progress(flight, "plan")
        self.mutate(flight, "next")
        self.progress(flight, "implemented")
        self.mutate(flight, "next")
        self.counter += 1
        flight.check(SimpleNamespace(flight=None, expected_revision=flight.status()["revision"], request_id=str(self.counter), id="cheap"))
        self.mutate(flight, "next")
        self.mutate(flight, "review", role="CODE", verdict="APPROVE", reference="Synthetic native response")
        return self.mutate(flight, "next")

    def publish(self, flight, identity, **kwargs):
        return self.store.publish(flight, identity, self.token, **kwargs)

    def test_candidate_rollover_retains_identity_and_history(self):
        flight, identity = self.flight("rollover", {"issue": "https://github.com/example/demo/issues/184"})
        self.complete(flight)
        initial = self.publish(flight, identity)
        current = self.store.view(identity)
        self.assertEqual(current["current"]["result"], "APPROVE")
        self.assertEqual(current["current"]["context"]["issue"]["number"], 184)
        original_record = flight.path.read_bytes()
        (flight.root / "product.txt").write_text("edited fixture\n")
        outdated = self.store.view(identity)
        self.assertEqual(outdated["state"], "updating")
        self.assertIsNone(outdated["current"])
        self.assertEqual(outdated["last_coherent"]["result"], "APPROVE")
        self.assertEqual(outdated["publication_revision"], initial["publication_revision"])
        self.assertEqual(flight.path.read_bytes(), original_record)  # Card readers never reconcile the workflow.
        self.time += 2
        self.publish(flight, identity)
        renewed = self.store.view(identity)
        self.assertEqual(renewed["flight_id"], identity)
        self.assertEqual(renewed["current"]["stage"], "IMPLEMENT")
        self.assertIsNone(renewed["current"]["result"])
        self.assertEqual(renewed["current"]["historical"]["result"], "APPROVE")
        self.assertEqual(renewed["current"]["historical"]["checks"], {"cheap": "PASSED"})
        self.assertEqual(renewed["publication_revision"], initial["publication_revision"] + 1)
        self.assertEqual(renewed["current"]["context"]["issue"]["number"], 184)

    def test_unchanged_observation_is_shared_and_full_verification_is_bounded(self):
        flight, identity = self.flight("observation")
        # An empty, untracked directory does not appear in Git's tracked inventory.
        empty = flight.root / "empty" / "nested"
        empty.mkdir(parents=True)
        self.complete(flight)
        self.publish(flight, identity)
        current = self.store.view(identity)
        self.assertEqual(current["source_observation"], "full")
        card_bytes, state_bytes = self.store.path(identity).read_bytes(), flight.path.read_bytes()
        with patch.object(controller, "git", wraps=controller.git) as native_git, \
             patch.object(controller.Controller, "load", side_effect=AssertionError("Unexpected flight parse")):
            self.time += 1.2
            for _ in range(3):
                cached = self.store.view(identity)
                self.assertEqual(cached["source_observation"], "metadata")
                self.assertEqual(cached["source_verified_at"], current["source_verified_at"])
                self.assertEqual(cached["current"]["result"], "APPROVE")
            native_git.assert_not_called()
        # Concurrent observers of one route coalesce a due full verification.
        self.time += cards.observation.VERIFY_INTERVAL
        verify = controller.Controller.verify
        with patch.object(controller.Controller, "verify", autospec=True, side_effect=verify) as full, \
             ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.store.view(identity), range(4)))
        self.assertEqual(full.call_count, 1)
        self.assertEqual(sum(result["source_observation"] == "full" for result in results), 1)
        # A new file in an existing empty directory must invalidate both
        # intermediate observations before the periodic full check becomes due.
        (empty / "new.txt").write_text("untracked\n")
        for index in range(2):
            self.time += 1.2
            outdated = self.store.view(identity)
            self.assertEqual(outdated["state"], "updating")
            self.assertIsNone(outdated["current"])
            self.assertEqual(outdated["last_coherent"]["result"], "APPROVE")
            self.assertEqual(outdated["source_observation"], "full" if index == 0 else "metadata")
            uncached = cards.CardStore(self.registry, clock=lambda: self.time, monotonic=lambda: self.time)
            self.assertEqual(uncached.view(identity)["state"], outdated["state"])
        self.assertEqual(self.store.path(identity).read_bytes(), card_bytes)
        self.assertEqual(flight.path.read_bytes(), state_bytes)
        invalidated = flight.status()
        self.assertIsNone(invalidated["result"])
        self.assertEqual(invalidated["stage"], "IMPLEMENT")

    def test_ignore_inputs_are_part_of_the_observation_inventory(self):
        flight, identity = self.flight("ignore-inputs")
        rules = self.root / "external ignore"
        rules.write_text("local-scratch.txt\n")
        config = self.root / "included config"
        config.write_text(f"[core]\n\texcludesFile = {rules}\n")
        self.git(flight.root, "config", "include.path", str(config))
        (flight.root / "local-scratch.txt").write_text("ignored fixture\n")
        self.complete(flight)
        self.publish(flight, identity)
        self.assertEqual(self.store.view(identity)["current"]["result"], "APPROVE")
        self.assertEqual(self.store.view(identity)["source_observation"], "metadata")
        rules.write_text("different.txt\n")
        self.time += 1.2
        self.assertEqual(self.store.view(identity)["state"], "updating")
        rules.write_text("local-scratch.txt\n")
        self.assertEqual(self.store.view(identity)["current"]["result"], "APPROVE")
        empty_rules = self.root / "empty-ignore"
        empty_rules.touch()
        config.write_text(f"[core]\n\texcludesFile = {empty_rules}\n")
        self.assertEqual(self.store.view(identity)["state"], "updating")

    def test_observation_cache_invalidates_tracked_edits_and_bounded_overflow(self):
        flight, identity = self.flight("watched")
        self.complete(flight)
        self.publish(flight, identity)
        first = self.store.view(identity)
        self.assertEqual(first["current"]["result"], "APPROVE")
        (flight.root / "product.txt").write_text("dirty fixture\n")
        changed = self.store.view(identity)
        self.assertEqual(changed["state"], "updating")
        self.assertEqual(changed["source_observation"], "full")
        # A too-large or uncertain change inventory cannot authorize a cache hit.
        fresh = cards.CardStore(self.registry, clock=lambda: self.time, monotonic=lambda: self.time)
        with patch.object(cards.observation, "MAX_WATCH_PATHS", 1):
            first = fresh.view(identity)
            second = fresh.view(identity)
        self.assertEqual(first["state"], "updating")
        self.assertEqual(second["source_observation"], "full")

    def test_invalid_projection_and_forged_result_preserve_last_coherent(self):
        flight, identity = self.flight("invalid")
        self.complete(flight)
        self.publish(flight, identity)
        original = self.store.load(identity)
        proposal = copy.deepcopy(original["snapshot"]["data"])
        proposal["checks"][0]["subtests"] = 7
        self.time += 3
        with self.assertRaisesRegex(controller.Blocked, "Unsupported check observation"):
            self.publish(flight, identity, proposed=proposal)
        rejected = self.store.load(identity)
        self.assertEqual(rejected["snapshot"], original["snapshot"])
        self.assertEqual(rejected["expires_at"], original["expires_at"])
        display = self.store.view(identity)
        self.assertEqual(display["state"], "degraded")
        self.assertIsNone(display["current"])
        proposal = copy.deepcopy(original["snapshot"]["data"])
        proposal["title"] = "Other task"
        with self.assertRaisesRegex(controller.Blocked, "differs from verified"):
            self.publish(flight, identity, proposed=proposal)
        self.publish(flight, identity)
        recovered = self.store.view(identity)
        self.assertEqual(recovered["state"], "current")
        self.assertEqual(recovered["current"]["result"], "APPROVE")
        self.assertEqual(recovered["activity_at"], original["snapshot"]["activity_at"])
        self.assertEqual(recovered["publication_revision"], 2)

    def test_interrupted_replace_and_source_failure(self):
        flight, identity = self.flight("interrupted")
        self.publish(flight, identity)
        path = self.store.path(identity)
        original = path.read_bytes()
        self.progress(flight, "plan")
        self.mutate(flight, "next")
        with patch.object(controller.os, "replace", side_effect=OSError("synthetic interrupted write")):
            with self.assertRaises(OSError):
                self.publish(flight, identity)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.store.view(identity)["state"], "updating")
        fresh_store = cards.CardStore(self.registry, clock=lambda: self.time)
        fresh_store.publish(flight, identity, self.token)
        self.assertEqual(fresh_store.view(identity)["publication_revision"], 2)
        self.assertEqual(fresh_store.view(identity)["current"]["stage"], "IMPLEMENT")
        saved = flight.path.read_bytes()
        flight.path.write_text("{malformed")
        degraded = fresh_store.view(identity)
        self.assertEqual(degraded["state"], "degraded")
        self.assertIsNone(degraded["current"])
        self.assertEqual(degraded["last_coherent"]["stage"], "IMPLEMENT")
        flight.path.write_bytes(saved)
        self.assertEqual(fresh_store.view(identity)["state"], "current")

    def test_expiry_polling_and_wrong_authority_do_not_renew(self):
        flight, identity = self.flight("producer")
        self.complete(flight)
        self.publish(flight, identity)
        original = self.store.path(identity).read_bytes()
        self.time += cards.LEASE_SECONDS + 1
        for _ in range(2):
            paused = self.store.view(identity)
            self.assertEqual(paused["state"], "paused")
            self.assertIsNone(paused["current"])
            self.assertEqual(paused["last_coherent"]["result"], "APPROVE")
        with self.assertRaisesRegex(controller.Blocked, "producer authority"):
            self.store.publish(flight, identity, b"b" * 32)
        other, _ = self.flight("other")
        with self.assertRaisesRegex(controller.Blocked, "Wrong checkout"):
            self.store.publish(other, identity, self.token)
        self.assertEqual(self.store.path(identity).read_bytes(), original)
        self.publish(flight, identity)
        self.assertEqual(self.store.view(identity)["state"], "current")

    def test_concurrent_publications_are_serialized(self):
        flight, identity = self.flight("concurrent")
        self.publish(flight, identity)
        self.time += 1
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: self.publish(flight, identity), range(2)))
        self.assertEqual(sorted(result["publication_revision"] for result in results), [2, 3])
        current = self.store.view(identity)
        self.assertEqual(current["publication_revision"], 3)
        self.assertEqual(current["current"]["state_revision"], flight.status()["revision"])
        self.assertEqual(current["activity_at"], 1000.0)

    def test_parent_helper_association_without_cross_flight_progress(self):
        for url in ("https://github.com/example/demo/issues/0184", "https://github.com/example/demo/issues/184/",
                    "https://github.com/example/demo/issues/184?query=1", "http://github.com/example/demo/issues/184"):
            with self.subTest(url=url), self.assertRaisesRegex(controller.Blocked, "canonical credential-free"):
                controller.card_context_from({"issue": url})
        parent, parent_id = self.flight("parent", {"issue": "https://github.com/example/demo/issues/184"})
        self.publish(parent, parent_id)
        helper, helper_id = self.flight("helper", {"parent_flight_id": parent_id})
        helper_empty = helper.root / "empty"
        helper_empty.mkdir()
        self.complete(helper)
        self.publish(helper, helper_id)
        parent_view = self.store.view(parent_id)
        helper_view = self.store.view(helper_id)
        self.assertEqual(parent_view["current"]["stage"], "PLAN")
        evidence = next(stage for stage in parent_view["current"]["stages"] if stage["id"] == "EVIDENCE_REVIEW")
        self.assertEqual(evidence["state"], "skipped")
        self.assertIn("disabled", evidence["reason"])
        self.assertIsNone(parent_view["current"]["result"])
        self.assertEqual(parent_view["related"][0]["flight_id"], helper_id)
        self.assertEqual(parent_view["related"][0]["stage"], "PR_MERGE")
        self.assertEqual(helper_view["current"]["context"]["issue"]["number"], 184)
        self.assertEqual(helper_view["current"]["context"]["parent_flight_id"], parent_id)
        self.assertEqual(helper_view["current"]["result"], "APPROVE")
        (helper_empty / "new.txt").write_text("helper untracked addition\n")
        self.time += 1.2
        parent_view = self.store.view(parent_id)
        self.assertEqual(parent_view["state"], "current")
        self.assertEqual(parent_view["related"][0]["state"], "updating")
        helper_view = self.store.view(helper_id)
        self.assertIsNone(helper_view["current"])
        self.assertEqual(helper_view["last_coherent"]["result"], "APPROVE")
        unrelated, unrelated_id = self.flight("unrelated")
        self.publish(unrelated, unrelated_id)
        self.assertIsNone(self.store.view(unrelated_id)["current"]["context"]["issue"])
        self.assertEqual(len(self.store.view(parent_id)["related"]), 1)
        wrong, wrong_id = self.flight("wrong-repo", {"parent_flight_id": parent_id}, origin="https://github.com/example/other.git")
        with self.assertRaisesRegex(controller.Blocked, "repository identities differ"):
            self.publish(wrong, wrong_id)
        wrong_issue, wrong_issue_id = self.flight("wrong-issue", {"issue": "https://github.com/example/other/issues/1"})
        with self.assertRaisesRegex(controller.Blocked, "Issue association differs"):
            self.publish(wrong_issue, wrong_issue_id)

    def test_loopback_endpoint_recovery_and_open_once(self):
        flight, identity = self.flight("endpoint")
        self.publish(flight, identity)
        original = self.store.path(identity).read_bytes()
        opened = []
        with server.LocalCardHost(self.store) as host:
            first = host.ensure(identity)
            self.assertTrue(first["endpoint_available"])
            self.assertEqual(first["card_state"], "current")
            self.assertTrue(host.request_open(identity, opened.append)["opening_requested"])
            self.assertFalse(host.request_open(identity, opened.append)["opening_requested"])
            host.stop_listener()
            with self.assertRaises(OSError):
                server.probe(host.port, identity, host.route_id, timeout=0.5)
            self.time += cards.LEASE_SECONDS + 1
            stop = threading.Event()
            with ThreadPoolExecutor(max_workers=1) as executor:
                monitor = executor.submit(host.maintain, identity, stop, 0.1)
                try:
                    deadline = time.monotonic() + 4
                    while True:
                        try:
                            recovered = server.probe(host.port, identity, host.route_id, timeout=0.5)
                            break
                        except OSError:
                            if time.monotonic() >= deadline:
                                raise
                            time.sleep(0.05)
                finally:
                    stop.set()
                    monitor.result(timeout=4)
            self.assertEqual(recovered["card_url"], first["card_url"])
            self.assertEqual(recovered["card_state"], "paused")
            self.assertFalse(host.request_open(identity, opened.append)["opening_requested"])
            self.assertEqual(len(opened), 1)
            with self.assertRaises(controller.Blocked):
                server.probe(host.port, str(uuid.uuid4()), host.route_id)
            with self.assertRaises(controller.Blocked):
                server.probe(host.port, identity, "wrong-registry")
            connection = HTTPConnection("127.0.0.1", host.port, timeout=2)
            try:
                connection.request("GET", f"/card/{identity}/status.json", headers={"Host": "unrelated.example.invalid"})
                self.assertEqual(connection.getresponse().status, 403)
            finally:
                connection.close()
            self.assertEqual(self.store.path(identity).read_bytes(), original)

    def test_incompatible_listener_is_never_replaced(self):
        flight, identity = self.flight("original")
        self.publish(flight, identity)
        other_registry = self.root / "other-registry"
        other_registry.mkdir(mode=0o700)
        other_store = cards.CardStore(other_registry, clock=lambda: self.time)
        other, other_id = self.flight("other-flight", registry=other_registry)
        other_store.publish(other, other_id, self.token)
        with server.LocalCardHost(other_store) as other_host:
            existing = other_host.ensure(other_id)
            with server.LocalCardHost(self.store, port=other_host.port) as host:
                with self.assertRaisesRegex(controller.Blocked, "expected card protocol"):
                    host.ensure(identity)
            self.assertEqual(other_host.ensure(other_id)["card_url"], existing["card_url"])


if __name__ == "__main__":
    unittest.main()
