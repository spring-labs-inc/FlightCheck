"""Synthetic, independently signed local Phase 4 client and review scenarios."""
import copy
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_next_qualification
from flightcheck_cli import next_client, next_controller, next_review, next_qualification
from flightcheck_cli.next_card import CardStore, LEASE_SECONDS
from flightcheck_cli.next_card_server import LocalCardHost, probe_page


ROOT = Path(__file__).resolve().parents[1]


def judgment(verdict="APPROVE", findings=(), resolve=(), carry=()):
    return {"verdict": verdict, "summary": "Synthetic independent assessment of the admitted candidate",
            "findings": list(findings), "resolve": list(resolve), "carry": list(carry)}


def finding(identity, severity, path):
    return {"id": identity, "severity": severity, "summary": "Synthetic finding " + identity, "paths": [path]}


class Scenario:
    def __init__(self, case, *, client="codex", policy="standard", code=None, detailed=False, evidence=False,
                 risk=True, ui=False, cli=False, slow=False):
        self.base = test_next_qualification.QualificationTests()
        self.base.setUp()
        case.addCleanup(self.base.doCleanups)
        self.controller = self.base.controller
        self.root, self.registry = self.base.root, self.base.registry
        self.area = self.base.fixture.area
        self.client = client
        self.session = "synthetic-engineering-" + client
        self.controller.engineer = {"client": client, "session": self.session}
        self.cli = cli
        self.keys = {}
        principals = {}
        key_dir = self.area / "synthetic-independent-keys"
        key_dir.mkdir(mode=0o700)
        for role in ("OWNER", "CODE", "EVIDENCE"):
            key = key_dir / (role.lower() + ".pem")
            subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(key)],
                           check=True, capture_output=True, timeout=10)
            key.chmod(0o600)
            public = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout"], text=True, timeout=10)
            self.keys[role] = key
            principals[role] = {"id": "synthetic-" + role.lower(), "public_key": public}
        enabled = code if code is not None else policy != "essential"
        check = self.base.unit("cheap", name="slow" if slow else "cheap")
        gate = self.base.unit("authoritative", "AUTHORITATIVE_GATES", name="gate")
        raw = self.base.contract([check, gate], impact="broad", policy=policy, risk=risk)
        if policy == "standard":
            raw.pop("policy")  # Verify the actual Standard default.
        if code is not None:
            raw["independent_code"] = code
        if detailed:
            raw["detailed_evidence"] = True
        if evidence:
            raw["evidence_review"] = True
        if ui:
            raw["ui"] = {"applicable": True, "surface": "Synthetic UI surface"}
        roles = (["CODE"] if enabled else []) + (["EVIDENCE"] if evidence else [])
        raw["authority"] = {"engineer": {"client": client, "session": self.session}, "owner": principals["OWNER"],
                            "reviewers": {role: principals[role] for role in roles}}
        self.raw = raw
        self.calls = []
        self.owner_actions = 1  # Initial explicit owner scope and policy authorization.
        self.reviewer_actions = 0
        self.env = {key: value for key, value in os.environ.items() if key not in ("CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID", "FLIGHTCHECK_NEXT_SESSION_ID")}
        self.env["PYTHONPATH"] = str(ROOT / "src")
        self.engineer_env = {**self.env, next_client.CLIENTS[client]: self.session}
        self.command = [sys.executable, "-B", "-m", "flightcheck_cli.next_client"]
        self.client_command = self.command + ["--client", client, "--checkout", str(self.root), "--state-dir", str(self.registry)]
        self.contract_file = self.area / "signed-contract.json"
        if cli:
            proposed = self.area / "proposed.json"
            proposed.write_text(json.dumps(raw))
            self.run(self.command + ["authorize", "--contract", str(proposed), "--key", str(self.keys["OWNER"]), "--output", str(self.contract_file)], self.env)
            self.signed = json.loads(self.contract_file.read_text())
        else:
            self.signed = next_review.authorize_contract(raw, self.keys["OWNER"])
            self.contract_file.write_text(json.dumps(self.signed))

    def run(self, command, env):
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=35)
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            raise AssertionError(result.stdout + result.stderr) from None
        if result.returncode and data.get("ok") is not False:
            raise AssertionError(data)
        return data

    def engineer(self, command, *args):
        if self.cli:
            result = self.run(self.client_command + [command, *args], self.engineer_env)
        else:
            adapter = next_client.Adapter(self.controller, self.client, self.session)
            if command == "start":
                result = adapter.start(self.signed, "Synthetic reviewed Plan")
            elif command == "progress":
                options = dict(zip(args[::2], args[1::2]))
                result = adapter.progress(options["--kind"], options["--reference"], options.get("--surface"))
            elif command == "wait":
                result = adapter.wait(int(args[1]))
            else:
                result = adapter.resume("--retry" in args)
        self.calls.append({"command": command, "operations": result.get("native_operation_count", 0), "stage": result.get("state", {}).get("stage")})
        return result

    def start(self):
        return self.engineer("start", "--contract", str(self.contract_file), "--plan-reference", "Synthetic reviewed Plan")

    def progress(self, kind, surface=None):
        args = ["--kind", kind, "--reference", "Synthetic engineering activity"]
        if surface:
            args += ["--surface", surface]
        return self.engineer("progress", *args)

    def reply(self, result, role, decision, *, key_role=None, session=None):
        brief_path = Path(result["decision_request"]["brief"])
        brief = json.loads(brief_path.read_text())
        if brief["role"] != role:
            raise AssertionError(f"Unexpected role {brief['role']} != {role}")
        key = self.keys[key_role or role]
        identity = session or "synthetic-signer-" + role.lower()
        if self.cli:
            body = self.area / "native-decision.json"
            if role == "OWNER":
                arguments = ["--action", decision["action"], "--reference", decision["reference"]]
            else:
                body.write_text(json.dumps(decision))
                arguments = ["--decision", str(body)]
            reply = self.run(self.command + ["reply", "--brief", str(brief_path), *arguments, "--key", str(key),
                                            "--session", identity], self.env)
            if not reply.get("ok"):
                raise AssertionError(reply)
            path = Path(reply["response"])
        else:
            path = next_review.sign_response(brief_path, decision, key, identity)
        if role == "OWNER": self.owner_actions += 1
        else: self.reviewer_actions += 1
        return path

    def metrics(self, label):
        return {"scenario": label, "client": self.client, "engineering_adapter_calls": len(self.calls),
                "native_operations": sum(call["operations"] for call in self.calls), "owner_signing_actions": self.owner_actions,
                "reviewer_signing_actions": self.reviewer_actions, "manual_flight_candidate_admission_id_transfers": 0,
                "completed_cli_invocations": len(self.calls) + self.owner_actions + self.reviewer_actions if self.cli else None}

    def replacement(self, previous, session, client="codex", key="OWNER"):
        return self.run(self.command + ["--checkout", str(self.root), "--state-dir", str(self.registry),
                                        "replace-session", "--from-session", previous, "--new-client", client,
                                        "--new-session", session, "--reason", "Synthetic unavailable session",
                                        "--key", str(self.keys[key])], self.env)

    def select_replacement(self, client, session):
        self.client, self.session = client, session
        self.controller.engineer = {"client": client, "session": session}
        self.client_command = self.command + ["--client", client, "--checkout", str(self.root), "--state-dir", str(self.registry)]
        self.engineer_env = {**self.env, next_client.CLIENTS[client]: session}


class ClientTests(unittest.TestCase):
    def assert_stage(self, result, expected):
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"]["stage"], expected)

    def normal(self, scenario, ui_action=None):
        result = scenario.start()
        if ui_action:
            self.assert_stage(result, "UI_APPROVAL")
            result = scenario.progress("prototype", "Synthetic UI surface")
            self.assertEqual(result["decision_request"]["role"], "OWNER")
            scenario.reply(result, "OWNER", {"action": ui_action, "reference": "Synthetic actual owner decision"})
            result = scenario.engineer("resume")
        self.assert_stage(result, "IMPLEMENT")
        result = scenario.progress("implemented")
        pending_roles = []
        while result["decision_request"]:
            role = result["decision_request"]["role"]
            pending_roles.append(role)
            scenario.reply(result, role, judgment())
            result = scenario.engineer("resume")
        self.assert_stage(result, "PR_MERGE")
        self.assertIsNone(result["state"]["next_action"]["command"])
        return result, pending_roles

    def test_both_client_adapters_normal_ui_approval_and_waiver(self):
        for client, action in (("codex", "ui-approve"), ("claude", "ui-waive")):
            with self.subTest(client=client):
                fixture = Scenario(self, client=client, ui=True, cli=True)
                result, roles = self.normal(fixture, action)
                self.assertEqual(roles, ["CODE", "CODE"])
                self.assertEqual(result["state"]["policy"], "standard")
                self.assertEqual(result["state"]["result"], "APPROVE")
                self.assertEqual(result["state"]["review_provenance"]["final"]["signer"], "synthetic-code")
                with self.assertRaisesRegex(next_controller.Blocked, "Delivery/cleanup"):
                    fixture.controller.mutate(fixture.base.fixture.request(), "next", {})
                state = fixture.controller.load()
                self.assertEqual(state["ui_decision"]["kind"], action)
                self.assertTrue(state["ui_decision"]["provenance"]["receipt_digest"])
                self.assertEqual(len([item for item in state["decision_admissions"] if item["status"] == "consumed"]), 3)
                card = CardStore(fixture.registry).view(state["flight_id"])
                self.assertEqual(card["current"]["result"], "APPROVE")
                print(json.dumps(fixture.metrics("routine signed UI and CODE"), sort_keys=True))

    def test_default_routine_non_ui_without_early_review(self):
        fixture = Scenario(self, risk=False, cli=True)
        result, roles = self.normal(fixture)
        self.assertEqual(roles, ["CODE"])
        self.assertEqual(result["state"]["policy"], "standard")
        self.assertEqual(result["state"]["result"], "APPROVE")
        self.assertEqual(result["state"]["qualification_plan"]["native_attempts"], 2)
        self.assertEqual(len(fixture.calls), 3)
        print(json.dumps(fixture.metrics("routine Standard non-UI"), sort_keys=True))

    def test_policy_combinations_and_evidence_collection(self):
        for policy, code, detailed, evidence, expected in (
                ("essential", False, False, False, []), ("essential", True, False, False, ["CODE", "CODE"]),
                ("high-assurance", None, False, False, ["CODE", "CODE"]),
                ("high-assurance", None, True, False, ["CODE", "CODE"]),
                ("high-assurance", None, True, True, ["CODE", "EVIDENCE"])):
            with self.subTest(policy=policy, code=code, detailed=detailed, evidence=evidence):
                fixture = Scenario(self, policy=policy, code=code, detailed=detailed, evidence=evidence)
                result, roles = self.normal(fixture)
                self.assertEqual(roles, expected)
                self.assertEqual(result["state"]["result"], "APPROVE" if expected else "CHECKS_PASSED")
                files = list(fixture.registry.glob("decision-*.evidence.json"))
                self.assertEqual(len(files), len(expected) if detailed else 0)
                if evidence:
                    self.assertEqual(result["state"]["review_provenance"]["final"]["role"], "EVIDENCE")
                    admission = result["state"]["review_provenance"]["final"]["admission_id"]
                    manifest = fixture.registry / ("decision-" + admission + ".evidence.json")
                    manifest.write_text("{}")
                    self.assertIsNone(fixture.controller.status()["result"])
        invalid = Scenario(self, policy="high-assurance", evidence=True)
        with self.assertRaisesRegex(next_controller.Blocked, "requires detailed collection"):
            invalid.start()
        standard = Scenario(self)
        raw = copy.deepcopy(standard.raw); raw["detailed_evidence"] = True
        with self.assertRaisesRegex(next_controller.Blocked, "High Assurance options"):
            standard.controller.start(next_review.authorize_contract(raw, standard.keys["OWNER"]))

    def test_incremental_findings_repair_and_reaffirm_unaffected(self):
        fixture = Scenario(self, cli=True)
        fixture.start(); result = fixture.progress("implemented")
        fixture.reply(result, "CODE", judgment("REVISE", [finding("F-1", "blocking", "product.txt"), finding("F-2", "blocking", "dep.txt")]))
        result = fixture.engineer("resume")
        self.assert_stage(result, "IMPLEMENT")
        self.assertEqual(result["state"]["open_findings"], 2)
        fixture.base.commit("product.txt", "repaired product\n")
        result = fixture.progress("implemented")
        brief = json.loads(Path(result["decision_request"]["brief"]).read_text())
        self.assertEqual({item["id"] for item in brief["findings"]}, {"F-1", "F-2"})
        fixture.reply(result, "CODE", judgment(resolve=["F-1", "F-2"]))
        result = fixture.engineer("resume")
        self.assertEqual(json.loads(Path(result["decision_request"]["brief"]).read_text())["phase"], "final")
        fixture.reply(result, "CODE", judgment("REVISE", [finding("F-3", "blocking", "product.txt")]))
        self.assert_stage(fixture.engineer("resume"), "IMPLEMENT")
        fixture.base.commit("product.txt", "second repaired product\n")
        result = fixture.progress("implemented")
        brief = json.loads(Path(result["decision_request"]["brief"]).read_text())
        classifications = {item["id"]: item["assessment"] for item in brief["findings"]}
        self.assertEqual(classifications, {"F-1": "reopen", "F-2": "carry", "F-3": "open"})
        fixture.reply(result, "CODE", judgment(resolve=["F-1"], carry=["F-2"]))
        result = fixture.engineer("resume")
        final = json.loads(Path(result["decision_request"]["brief"]).read_text())
        self.assertEqual(final["phase"], "final")
        fixture.reply(result, "CODE", judgment(resolve=["F-3"]))
        result = fixture.engineer("resume")
        self.assert_stage(result, "PR_MERGE")
        self.assertEqual(result["state"]["open_findings"], 0)
        self.assertEqual(result["state"]["result"], "APPROVE")
        print(json.dumps(fixture.metrics("CODE repair and incremental findings"), sort_keys=True))

    def test_owner_observation_and_unsigned_bypass(self):
        fixture = Scenario(self, ui=True, risk=False)
        fixture.start(); result = fixture.progress("prototype", "Synthetic UI surface")
        with self.assertRaisesRegex(next_controller.Blocked, "signed current owner"):
            fixture.controller.mutate(fixture.base.fixture.request(), "progress", {"kind": "ui-approve", "reference": "unauthorized", "surface": "Synthetic UI surface"})
        fixture.reply(result, "OWNER", {"action": "ui-approve", "reference": "Synthetic UI authority"})
        fixture.engineer("resume")
        result = fixture.progress("implemented")
        with self.assertRaisesRegex(next_controller.Blocked, "signed current independent"):
            fixture.base.fixture.review()
        fixture.reply(result, "CODE", judgment("APPROVE_WITH_OBSERVATIONS", [finding("O-1", "observation", "product.txt")]))
        result = fixture.engineer("resume")
        self.assertEqual(result["decision_request"]["role"], "OWNER")
        with self.assertRaisesRegex(next_controller.Blocked, "signed current owner"):
            fixture.base.fixture.progress("accept-observations")
        fixture.reply(result, "OWNER", {"action": "accept-observations", "reference": "Synthetic current owner acceptance"})
        result = fixture.engineer("resume")
        self.assert_stage(result, "PR_MERGE")
        self.assertEqual(result["state"]["result"], "APPROVE_WITH_OBSERVATIONS")
        self.assertTrue(fixture.controller.load()["reviews"][-1]["owner_provenance"])

    def test_signature_session_and_stale_candidate_rejections(self):
        fixture = Scenario(self, risk=False)
        with self.assertRaisesRegex(next_controller.Blocked, "captured owner-authorized"):
            next_client.Adapter(fixture.controller, fixture.client, "other-session").start(fixture.signed)
        raw = copy.deepcopy(fixture.signed); raw["scope"] = "Unsigned changed scope"
        with self.assertRaisesRegex(ValueError, "verification failed"):
            fixture.controller.start(raw)
        fixture.start(); result = fixture.progress("implemented")
        other = Scenario(self, risk=False)
        other.start(); other_pending = other.progress("implemented")
        unrelated = other.reply(other_pending, "CODE", judgment())
        Path(result["decision_request"]["response"]).write_bytes(unrelated.read_bytes())
        rejected = fixture.engineer("resume")
        self.assertFalse(rejected["ok"]); self.assertIn("identity or exact brief mismatch", rejected["decision_error"])
        result = fixture.engineer("resume")
        fixture.reply(result, "CODE", judgment(), key_role="EVIDENCE")
        rejected = fixture.engineer("resume")
        self.assertFalse(rejected["ok"]); self.assertIn("verification failed", rejected["decision_error"])
        result = fixture.engineer("resume")
        fixture.reply(result, "CODE", judgment(), session=fixture.session)
        rejected = fixture.engineer("resume")
        self.assertFalse(rejected["ok"]); self.assertIn("separate authorized session", rejected["decision_error"])
        result = fixture.engineer("resume")
        path = fixture.reply(result, "CODE", judgment())
        altered = json.loads(path.read_text()); altered["body"]["decision"]["summary"] = "Changed after signature"
        path.write_text(json.dumps(altered))
        rejected = fixture.engineer("resume")
        self.assertFalse(rejected["ok"]); self.assertIn("verification failed", rejected["decision_error"])
        result = fixture.engineer("resume")
        path = fixture.reply(result, "CODE", judgment())
        fixture.base.commit("product.txt", "changed while review was pending\n")
        with self.assertRaisesRegex(ValueError, "stale candidate"):
            next_review.submit(fixture.controller, path)
        self.assertIsNone(fixture.controller.status()["result"])
        result = fixture.progress("implemented")
        path = fixture.reply(result, "CODE", judgment())
        self.assert_stage(fixture.engineer("resume"), "PR_MERGE")
        replayed = next_review.submit(fixture.controller, path)
        self.assertTrue(replayed["replayed"])
        path.write_text("{}")
        self.assertIsNone(fixture.controller.status()["result"])

    def test_native_interruption_resumes_without_duplicate_or_idle_polling(self):
        fixture = Scenario(self, cli=True, risk=False, slow=True)
        fixture.start()
        command = fixture.client_command + ["progress", "--kind", "implemented", "--reference", "Synthetic candidate"]
        process = subprocess.Popen(command, env=fixture.engineer_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 8
            while True:
                attempts = fixture.controller.load()["attempts"]
                if attempts:
                    log = next_qualification.artifact_paths(fixture.registry, attempts[0]["id"])["log"]
                    if log.exists() and b"Native unit slow" in log.read_bytes(): break
                self.assertLess(time.monotonic(), deadline, "Native check did not start")
                time.sleep(0.05)
            process.terminate(); process.wait(timeout=3)
            result = fixture.engineer("wait", "--seconds", "10")
            self.assert_stage(result, "FINAL_VERDICT")
            self.assertEqual(len(fixture.controller.load()["attempts"]), 2)
            self.assertEqual(result["decision_request"]["role"], "CODE")
            card_path = CardStore(fixture.registry).path(result["state"]["flight_id"])
            before = card_path.read_bytes()
            same = fixture.engineer("wait", "--seconds", "1")
            self.assertEqual(same["decision_request"]["brief"], result["decision_request"]["brief"])
            self.assertIn("decision.wait", same["native_operations"])
            self.assertEqual(card_path.read_bytes(), before)  # Waiting reviewer lookup is not producer activity.
            fixture.reply(result, "CODE", judgment())
            self.assert_stage(fixture.engineer("resume"), "PR_MERGE")
            print(json.dumps({**fixture.metrics("interrupted native execution"), "interrupted_engineering_call": 1,
                              "native_attempts": 2, "native_wait_invocations": 2}, sort_keys=True))
        finally:
            if process.poll() is None:
                process.terminate(); process.wait(timeout=3)

    def test_expired_publication_resumes_only_with_authorized_producer(self):
        for cli in (False, True):
            with self.subTest(context="adopter source CLI" if cli else "contributor source adapter"):
                fixture = Scenario(self, cli=cli, risk=False)
                if cli:
                    # Select a private source copy like the configured-adopter fixture.
                    package = fixture.area / "adopter-source" / "flightcheck_cli"
                    package.mkdir(parents=True)
                    for source in (ROOT / "src" / "flightcheck_cli").glob("next_*.py"):
                        shutil.copy2(source, package / source.name)
                    shutil.copy2(ROOT / "src" / "flightcheck_cli" / "__init__.py", package / "__init__.py")
                    fixture.env["PYTHONPATH"] = str(package.parent)
                    fixture.engineer_env["PYTHONPATH"] = str(package.parent)

                fixture.start()
                pending = fixture.progress("implemented")
                self.assert_stage(pending, "FINAL_VERDICT")
                identity = pending["state"]["flight_id"]
                store = CardStore(fixture.registry)
                path = store.path(identity)

                def expire():
                    # Backdate the exact fixture snapshot to model natural lease expiry.
                    record = store.load(identity)
                    snapshot = record["snapshot"]
                    age = LEASE_SECONDS + 1
                    snapshot["published_at"] -= age
                    snapshot["activity_at"] -= age
                    record["expires_at"] = snapshot["published_at"] + LEASE_SECONDS
                    next_controller.atomic_write(path, record)
                    return store.load(identity)

                with LocalCardHost(store) as host:
                    route = host.ensure(identity)["card_url"]
                    expire()
                    idle = path.read_bytes()
                    waited = fixture.engineer("wait", "--seconds", "1")
                    self.assertEqual(waited["decision_request"], pending["decision_request"])
                    self.assertEqual(path.read_bytes(), idle)
                    fixture.reply(pending, "CODE", judgment())
                    checked = fixture.engineer("resume")
                    self.assert_stage(checked, "PR_MERGE")
                    self.assertEqual(checked["state"]["result"], "APPROVE")

                    previous = expire()
                    previous_bytes = path.read_bytes()
                    state_bytes = fixture.controller.path.read_bytes()
                    paused = store.view(identity)
                    self.assertEqual(paused["state"], "paused")
                    self.assertIsNone(paused["current"])
                    self.assertEqual(paused["last_coherent"]["result"], "APPROVE")
                    self.assertTrue(probe_page(host.port, identity, host.route_id))
                    self.assertEqual(host.ensure(identity)["card_state"], "paused")
                    if cli:
                        fixture.run(fixture.client_command + ["status"], fixture.engineer_env)
                    else:
                        next_client.Adapter(fixture.controller, fixture.client, fixture.session).status()
                    waited = fixture.engineer("wait", "--seconds", "1")
                    self.assertTrue(waited["card"]["observation_only"])
                    self.assertEqual(path.read_bytes(), previous_bytes)

                    resumed = fixture.engineer("resume")
                    self.assert_stage(resumed, "PR_MERGE")
                    renewed = store.load(identity)
                    self.assertFalse(resumed["card"].get("observation_only", False))
                    self.assertEqual(renewed["snapshot"]["publication_revision"], previous["snapshot"]["publication_revision"] + 1)
                    self.assertGreater(renewed["expires_at"], time.time())
                    self.assertEqual(renewed["snapshot"]["activity_at"], previous["snapshot"]["activity_at"])
                    self.assertEqual(renewed["snapshot"]["data"], previous["snapshot"]["data"])
                    self.assertEqual(renewed["producer_digest"], previous["producer_digest"])
                    self.assertEqual(fixture.controller.path.read_bytes(), state_bytes)
                    self.assertEqual(store.view(identity)["current"]["result"], "APPROVE")
                    self.assertEqual(host.ensure(identity)["card_url"], route)
                    fresh_bytes = path.read_bytes()
                    repeat = fixture.engineer("resume")
                    self.assertTrue(repeat["card"]["observation_only"])
                    self.assertEqual(path.read_bytes(), fresh_bytes)

                    expire()
                    expired_bytes = path.read_bytes()
                    original = fixture.session
                    expired_revision = store.load(identity)["snapshot"]["publication_revision"]
                    wrong_key = fixture.area / "wrong-producer.key"
                    wrong_key.write_bytes(b"x" * 32)
                    wrong_key.chmod(0o600)
                    wrong = next_client.Adapter(fixture.controller, fixture.client, original, wrong_key).resume()
                    self.assertIn("producer authority", wrong["card"]["warning"])
                    self.assertEqual(path.read_bytes(), expired_bytes)
                    self.assertTrue(fixture.replacement(original, "replacement-after-expiry")["ok"])
                    with self.assertRaises(next_controller.EngineeringSessionBlocked):
                        next_client.Adapter(fixture.controller, fixture.client, original).resume()
                    self.assertEqual(path.read_bytes(), expired_bytes)
                    fixture.select_replacement("codex", "replacement-after-expiry")
                    replacement = fixture.engineer("resume")
                    self.assertEqual(replacement["state"]["candidate"], checked["state"]["candidate"])
                    self.assertEqual(store.load(identity)["snapshot"]["publication_revision"], expired_revision + 1)
                    self.assertEqual(host.ensure(identity)["card_url"], route)
                    self.assertEqual(store.view(identity)["current"]["result"], "APPROVE")

    def test_expired_pending_decision_explicit_resume_preserves_admission(self):
        fixture = Scenario(self, risk=False)
        fixture.start()
        pending = fixture.progress("implemented")
        identity = pending["state"]["flight_id"]
        store = CardStore(fixture.registry)
        record = store.load(identity)
        snapshot = record["snapshot"]
        snapshot["published_at"] -= LEASE_SECONDS + 1
        snapshot["activity_at"] -= LEASE_SECONDS + 1
        record["expires_at"] = snapshot["published_at"] + LEASE_SECONDS
        next_controller.atomic_write(store.path(identity), record)
        before = fixture.controller.path.read_bytes()
        self.assertEqual(store.view(identity)["state"], "paused")
        resumed = fixture.engineer("resume")
        self.assertEqual(resumed["decision_request"], pending["decision_request"])
        self.assertEqual(fixture.controller.path.read_bytes(), before)
        renewed = store.load(identity)
        self.assertEqual(renewed["snapshot"]["publication_revision"], snapshot["publication_revision"] + 1)
        self.assertEqual(renewed["snapshot"]["activity_at"], snapshot["activity_at"])
        self.assertEqual(renewed["snapshot"]["data"], snapshot["data"])
        self.assertGreater(renewed["expires_at"], time.time())
        self.assertEqual(store.view(identity)["state"], "current")

    def test_replacement_preserves_current_qualification_and_decisions(self):
        fixture = Scenario(self, ui=True, cli=True)
        original = fixture.session
        fixture.start()
        ui = fixture.progress("prototype", "Synthetic UI surface")
        fixture.reply(ui, "OWNER", {"action": "ui-approve", "reference": "Synthetic owner approval"})
        self.assert_stage(fixture.engineer("resume"), "IMPLEMENT")
        early = fixture.progress("implemented")
        fixture.reply(early, "CODE", judgment())
        final = fixture.engineer("resume")
        self.assert_stage(final, "FINAL_VERDICT")
        self.assertEqual(final["state"]["early_judgment"], "APPROVE")
        self.assertEqual(final["state"]["qualification"], "CHECKS_PASSED")
        pending = fixture.reply(final, "CODE", judgment())
        before = fixture.controller.load()
        card = CardStore(fixture.registry)
        card_path = card.path(before["flight_id"])
        card_bytes = card_path.read_bytes()
        state_bytes = fixture.controller.path.read_bytes()
        assignment = fixture.run(fixture.command + ["--checkout", str(fixture.root), "--state-dir",
                                                    str(fixture.registry), "assignment"], fixture.env)
        self.assertEqual(assignment["engineering_session"], {"client": "codex", "session": original})
        self.assertEqual(assignment["generation"], 0)
        self.assertEqual(fixture.controller.path.read_bytes(), state_bytes)
        old = next_client.Adapter(fixture.controller, "codex", original)
        prospective = next_client.Adapter(fixture.controller, "claude", "replacement")
        with self.assertRaisesRegex(next_controller.Blocked, "current owner-authorized"):
            prospective.resume()
        self.assertFalse(fixture.replacement(original, "replacement", "claude", key="CODE")["ok"])
        self.assertFalse(fixture.replacement(original, "synthetic-signer-code")["ok"])
        self.assertEqual(fixture.controller.path.read_bytes(), state_bytes)
        transfer = fixture.replacement(original, "replacement", "claude")
        self.assertTrue(transfer["ok"], transfer)
        self.assertEqual(transfer["flight_id"], before["flight_id"])
        after = fixture.controller.load()
        self.assertEqual(next_review.assignment(fixture.controller)["generation"], 1)
        changed = {key for key in before if before[key] != after[key]}
        self.assertEqual(changed, {"revision", "history"})
        proof = after["session_replacements"][-1]
        next_review.verify(proof["body"], proof["signature"], before["contract"]["authority"]["owner"]["public_key"])
        self.assertEqual(proof["body"]["from"]["session"], original)
        self.assertEqual(proof["body"]["to"], {"client": "claude", "session": "replacement"})
        state_bytes = fixture.controller.path.read_bytes()
        self.assertFalse(fixture.engineer("resume")["ok"])
        with self.assertRaisesRegex(next_controller.Blocked, "current owner-authorized"):
            old.controller.mutate(old.request(after), "progress", {"kind": "note", "reference": "stale", "surface": None})
        with self.assertRaisesRegex(next_controller.Blocked, "current owner-authorized"):
            old.controller.check(old.request(after, id="gate", rerun=True))
        with self.assertRaisesRegex(next_controller.Blocked, "current owner-authorized"):
            next_review.submit(old.controller, pending)
        with self.assertRaisesRegex(next_controller.Blocked, "current owner-authorized"):
            next_review.prepare(old.controller)
        key_path = fixture.registry / ("adapter-" + before["flight_id"] + ".producer-key")
        with self.assertRaisesRegex(next_controller.Blocked, "current owner-authorized"):
            card.publish(old.controller, before["flight_id"], key_path.read_bytes())
        bare = next_controller.Controller(fixture.root, fixture.registry)
        with self.assertRaisesRegex(next_controller.Blocked, "current owner-authorized"):
            bare.status(resume=True)
        self.assertEqual(fixture.controller.path.read_bytes(), state_bytes)
        self.assertEqual(card_path.read_bytes(), card_bytes)
        unpublished = card.view(before["flight_id"])
        self.assertEqual(unpublished["flight_id"], before["flight_id"])
        self.assertEqual(unpublished["state"], "updating")
        self.assertEqual(unpublished["last_coherent"]["candidate"], before["candidate"])
        self.assertEqual(unpublished["last_coherent"]["early_judgment"], "APPROVE")
        self.assertEqual(card_path.read_bytes(), card_bytes)

        fixture.select_replacement("claude", "replacement")
        result = fixture.engineer("resume")
        self.assert_stage(result, "PR_MERGE")
        self.assertEqual(result["state"]["flight_id"], before["flight_id"])
        self.assertEqual(result["state"]["candidate"], before["candidate"])
        self.assertEqual(result["state"]["work_revision"], before["work_revision"])
        self.assertEqual(result["state"]["review_provenance"]["early"], final["state"]["review_provenance"]["early"])
        self.assertEqual(fixture.controller.load()["attempts"], before["attempts"])
        self.assertEqual(fixture.controller.load()["ui_decision"], before["ui_decision"])
        self.assertEqual(card.view(before["flight_id"])["current"]["result"], "APPROVE")
        self.assertEqual(result["state"]["result"], "APPROVE")

        # A later owner-authorized handover retains the already-consumed final judgment, too.
        approved = fixture.controller.load()
        self.assertTrue(fixture.replacement("replacement", "third-session")["ok"])
        fixture.select_replacement("codex", "third-session")
        current = fixture.engineer("resume")
        self.assert_stage(current, "PR_MERGE")
        self.assertEqual(current["state"]["review_provenance"], result["state"]["review_provenance"])
        self.assertEqual(fixture.controller.load()["reviews"], approved["reviews"])
        self.assertEqual(fixture.controller.load()["attempts"], approved["attempts"])
        self.assertEqual(card_path, card.path(current["state"]["flight_id"]))
        fixture.base.commit("product.txt", "materially changed after handover\n")
        changed = fixture.engineer("resume")
        self.assert_stage(changed, "UI_APPROVAL")
        self.assertIsNone(changed["state"]["result"])

    def test_competing_replacements_and_retired_session_cannot_review(self):
        fixture = Scenario(self, risk=False, cli=True)
        original = fixture.session
        fixture.start()
        final = fixture.progress("implemented")
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(fixture.replacement, original, "first-replacement")
            second = executor.submit(fixture.replacement, original, "second-replacement")
            results = [first.result(), second.result()]
        self.assertEqual(sum(result["ok"] for result in results), 1)
        current = next(result["engineering_session"]["session"] for result in results if result["ok"])
        self.assertEqual(len(fixture.controller.load()["session_replacements"]), 1)
        self.assertFalse(fixture.replacement(current, original)["ok"])
        fixture.select_replacement("codex", current)
        fixture.reply(final, "CODE", judgment(), session=original)
        rejected = fixture.engineer("resume")
        self.assertFalse(rejected["ok"])
        self.assertIn("separate authorized session", rejected["decision_error"])
        final = fixture.engineer("resume")
        fixture.reply(final, "CODE", judgment())
        self.assert_stage(fixture.engineer("resume"), "PR_MERGE")

    def test_replacement_while_native_lease_is_running(self):
        fixture = Scenario(self, cli=True, risk=False, slow=True)
        original = fixture.session
        fixture.start()
        process = subprocess.Popen(fixture.client_command + ["progress", "--kind", "implemented", "--reference", "Synthetic candidate"],
                                   env=fixture.engineer_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 8
            while True:
                attempts = fixture.controller.load()["attempts"]
                if attempts and attempts[0]["outcome"] == "RUNNING":
                    log = next_qualification.artifact_paths(fixture.registry, attempts[0]["id"])["log"]
                    if log.exists() and b"Native unit slow" in log.read_bytes():
                        break
                self.assertLess(time.monotonic(), deadline, "Native check did not start")
                time.sleep(0.05)
            attempt_id = attempts[0]["id"]
            transfer = fixture.replacement(original, "replacement-with-native-lease")
            self.assertTrue(transfer["ok"], transfer)
            fixture.select_replacement("codex", "replacement-with-native-lease")
            result = fixture.engineer("wait", "--seconds", "10")
            self.assert_stage(result, "FINAL_VERDICT")
            output, error = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 1, error)
            self.assertIn("current owner-authorized", json.loads(output)["reason"])
            attempts = fixture.controller.load()["attempts"]
            self.assertEqual(len(attempts), 2)
            self.assertEqual(attempts[0]["id"], attempt_id)
            self.assertTrue(all(item["outcome"] == "PASSED" for item in attempts))
            fixture.reply(result, "CODE", judgment())
            self.assert_stage(fixture.engineer("resume"), "PR_MERGE")
        finally:
            if process.poll() is None:
                process.terminate(); process.wait(timeout=3)

    def test_signed_card_reader_drift_expiry_and_ordinary_resume(self):
        fixture = Scenario(self, risk=False)
        fixture.start()
        pending = fixture.progress("implemented")
        signed = fixture.reply(pending, "CODE", judgment())
        result = fixture.engineer("resume")
        identity = result["state"]["flight_id"]
        reader = CardStore(fixture.registry)
        record = reader.load(identity)
        controller_bytes = fixture.controller.path.read_bytes()
        original = signed.read_bytes()
        with patch.dict(os.environ, {"PATH": os.environ["PATH"] + os.pathsep + "/usr/bin"}):
            self.assertEqual(reader.view(identity)["current"]["result"], "APPROVE")
            signed.unlink()
            self.assertIsNone(reader.view(identity)["current"])
            signed.write_bytes(b"{}")
            self.assertIsNone(reader.view(identity)["current"])
            signed.write_bytes(original)
            self.assertEqual(reader.view(identity)["current"]["result"], "APPROVE")
            with patch.object(reader, "clock", return_value=record["expires_at"]):
                self.assertEqual(reader.view(identity)["state"], "paused")
            self.assertEqual(reader.load(identity), record)
            self.assertEqual(fixture.controller.path.read_bytes(), controller_bytes)
        # Simulate lease passage on this disposable record for the ordinary adapter.
        snapshot = record["snapshot"]
        snapshot["published_at"] -= LEASE_SECONDS + 1
        snapshot["activity_at"] -= LEASE_SECONDS + 1
        record["expires_at"] = snapshot["published_at"] + LEASE_SECONDS
        next_controller.atomic_write(reader.path(identity), record)
        self.assertEqual(reader.view(identity)["state"], "paused")
        self.assertEqual(fixture.engineer("resume")["state"]["result"], "APPROVE")
        with patch.dict(os.environ, {"PATH": os.environ["PATH"] + os.pathsep + "/usr/bin"}):
            resumed = reader.view(identity)
            self.assertEqual(resumed["current"]["result"], "APPROVE")
            self.assertEqual(resumed["publication_revision"], snapshot["publication_revision"] + 1)
            self.assertEqual(resumed["activity_at"], snapshot["activity_at"])
            self.assertEqual(fixture.controller.path.read_bytes(), controller_bytes)

    def test_changed_engineering_environment_still_blocks_signed_review_and_publication(self):
        fixture = Scenario(self, risk=False)
        fixture.start()
        pending = fixture.progress("implemented")
        response = fixture.reply(pending, "CODE", judgment())
        with patch.dict(os.environ, {"PATH": os.environ["PATH"] + os.pathsep + "/usr/bin"}):
            with self.assertRaisesRegex((ValueError, next_controller.Blocked), "stale"):
                next_review.submit(fixture.controller, response)
            self.assertIsNone(fixture.controller.load()["candidate"])
        other = Scenario(self, risk=False)
        other.start()
        pending = other.progress("implemented")
        other.reply(pending, "CODE", judgment())
        identity = other.engineer("resume")["state"]["flight_id"]
        with patch.dict(os.environ, {"PATH": os.environ["PATH"] + os.pathsep + "/usr/bin"}):
            self.assertEqual(CardStore(other.registry).view(identity)["current"]["result"], "APPROVE")
            next_client.Adapter(other.controller, other.client, other.session).publish()
            self.assertIsNone(other.controller.load()["candidate"])
            self.assertIsNone(CardStore(other.registry).view(identity)["current"]["result"])

    def test_card_metadata_observation_detects_current_runtime_and_receipt_changes(self):
        fixture = Scenario(self, risk=False)
        fixture.start()
        pending = fixture.progress("implemented")
        signed = fixture.reply(pending, "CODE", judgment())
        result = fixture.engineer("resume")
        self.assert_stage(result, "PR_MERGE")
        identity = result["state"]["flight_id"]
        reader = CardStore(fixture.registry)
        state_bytes = fixture.controller.path.read_bytes()
        self.assertEqual(reader.view(identity)["current"]["result"], "APPROVE")
        with patch.object(next_qualification, "file_digest", wraps=next_qualification.file_digest) as hashes:
            cached = reader.view(identity)
            self.assertEqual(cached["source_observation"], "metadata")
            hashes.assert_not_called()
        runtime = fixture.base.runtime
        native_log = next_qualification.artifact_paths(fixture.registry, fixture.controller.load()["attempts"][0]["id"])["log"]
        for path in (runtime, signed, native_log):
            original = path.read_bytes()
            original_stat = path.stat()
            path.write_bytes(b"x" * len(original))
            os.utime(path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
            changed = reader.view(identity)
            self.assertEqual(changed["state"], "updating", path)
            self.assertIsNone(changed["current"])
            self.assertEqual(changed["last_coherent"]["result"], "APPROVE")
            path.write_bytes(original)
            restored = reader.view(identity)
            self.assertEqual(restored["current"]["result"], "APPROVE")
        self.assertEqual(fixture.controller.path.read_bytes(), state_bytes)


if __name__ == "__main__":
    unittest.main()
