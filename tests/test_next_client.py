"""Synthetic, independently signed local Phase 4 client and review scenarios."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

import test_next_qualification
from flightcheck_cli import next_client, next_controller, next_review, next_qualification
from flightcheck_cli.next_card import CardStore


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
            body.write_text(json.dumps(decision))
            reply = self.run(self.command + ["reply", "--brief", str(brief_path), "--decision", str(body), "--key", str(key),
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


if __name__ == "__main__":
    unittest.main()
