"""Owner decisions at actual registered checkout and recorder boundaries."""
import copy
import http.client
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer

from checkout_guard_cases import CheckoutCases, PRODUCT


LIGHT = {"code_review": True, "detailed_evidence": False, "evidence_review": False}
FULL = {"code_review": True, "detailed_evidence": True, "evidence_review": True}


class ReviewPolicyRevisionTests(CheckoutCases, unittest.TestCase):
    def request(self, path, expected, policy, ref, **kwargs):
        return self.guard.request_review_policy(path, self.registry, "fixture", expected, policy, ref, **kwargs)

    def policy_dependency_gate_witness(self, path, first, declarations, *, legacy=False):
        """Real recorder/status reuse with native inputs unchanged across policy revision."""
        evidence = self.area / "policy-dependent-receipts"
        evidence.mkdir(mode=0o700)
        candidate = "fixture-candidate"
        probe = [sys.executable, "-B", "-c", "print('constant native inputs')"]
        native = [sys.executable, "-B", "-c", "print('required native gate')"]
        gates = [{"id": name, "phase": "cheap", "request": {"scope": "required native gate",
                  "command": native, "fingerprint_command": probe, "summary": None,
                  "artifacts": [], "configuration_dependencies": paths}}
                 for name, paths in declarations.items()]
        task = {"candidate": candidate, "checkout_binding": first["checkout_binding"],
                "review_policy": first["original_review_policy"], "gates": gates}

        def capture(gate, root=evidence):
            command = [sys.executable, "-B", str(PRODUCT / "workflow/scripts/capture_check.py"),
                       "--evidence-dir", str(root), "--candidate", candidate, "--scope", gate["request"]["scope"],
                       "--gate", gate["id"], "--fingerprint-command", json.dumps(probe),
                       "--configuration-dependencies", json.dumps(gate["request"]["configuration_dependencies"]),
                       "--checkout-binding", json.dumps(first["checkout_binding"]), "--", *native]
            result = subprocess.run(command, cwd=path, env=self.env, text=True, capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        def status(selected_task, root=evidence):
            result = self.handoff_checks(path, root, selected_task)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return {row["id"]: row["status"] for row in json.loads(result.stdout)["checks"]}

        def receipt(gate, root=evidence):
            run = json.loads((root / ("gate-" + gate["id"] + ".json")).read_text())
            return root / run / "run.json"

        original = {}
        for gate in gates:
            self.assertNotIn("Check reused", capture(gate))
            run = receipt(gate)
            original[gate["id"]] = (run, run.read_bytes())
        self.assertEqual(status(task), {gate["id"]: "passed" for gate in gates})

        result = self.request(path, first["review_policy_revision"], LIGHT,
                              "Owner changes effective detailed collection and EVIDENCE")
        self.assertEqual(result["policy"], LIGHT)
        self.assertEqual(self.guard.verify(path, self.registry, "fixture")["checkout"]["commit"],
                         first["checkout"]["commit"])
        after = status(task)
        for gate in gates:
            name = gate["id"]
            dependencies = gate["request"]["configuration_dependencies"]
            affected = any(dep in ("review_policy", "review_policy.detailed_evidence", "review_policy.evidence_review")
                           for dep in dependencies)
            with self.subTest(dependency=name, observation="status"):
                self.assertEqual(after[name], "stale" if affected else "passed")
            with self.subTest(dependency=name, observation="recorder"):
                output = capture(gate)
                self.assertEqual("Check reused" in output, not affected, output)
                previous, previous_bytes = original[name]
                self.assertEqual(receipt(gate) == previous, not affected)
                self.assertEqual(previous.read_bytes(), previous_bytes)
                if affected:
                    renewed = json.loads(receipt(gate).read_bytes())
                    self.assertEqual(renewed["checkout_context"]["review_policy"], LIGHT)
        if legacy:
            gate = next(row for row in gates if row["id"] == "unchanged-code")
            previous, previous_bytes = original[gate["id"]]
            old_root = self.area / "legacy-policy-receipts"
            old_root.mkdir(mode=0o700)
            shutil.copytree(previous.parent, old_root / previous.parent.name)
            (old_root / ("gate-" + gate["id"] + ".json")).write_text(json.dumps(previous.parent.name))
            copied = old_root / previous.parent.name / "run.json"
            old_packet = json.loads(copied.read_bytes())
            for context in (old_packet["checkout_context"], old_packet["checkout_context_after"]):
                for key in ("review_policy", "original_review_policy", "review_policy_revision",
                            "review_policy_revisions", "pending_review_policy"):
                    context.pop(key, None)
            copied.write_text(json.dumps(old_packet))
            saved = copied.read_bytes()
            with self.subTest(dependency="legacy-missing-policy", observation="status"):
                self.assertEqual(status({**task, "gates": [gate]}, old_root)[gate["id"]], "stale")
            with self.subTest(dependency="legacy-missing-policy", observation="recorder"):
                self.assertNotIn("Check reused", capture(gate, old_root))
                self.assertNotEqual(receipt(gate, old_root), copied)
                self.assertEqual(copied.read_bytes(), saved)
                self.assertEqual(previous.read_bytes(), previous_bytes)

    def test_policy_dependent_gate_reuse_tracks_effective_policy(self):
        with self.fixture():
            path = self.worktree(self.area / "policy-gates", "policy-gates")
            self.configure(path, review_policy=FULL)
            first = self.adopt(path)
            self.policy_dependency_gate_witness(path, first, {
                "whole-policy": ["review_policy"],
                "changed-detail": ["review_policy.detailed_evidence"],
                "unchanged-code": ["review_policy.code_review"],
                "unrelated": ["resources"],
            }, legacy=True)

    def test_recorded_policy_waits_for_required_native_check_and_preserves_receipt(self):
        with self.fixture():
            path = self.worktree(self.area / "selected", "topic")
            self.configure(path, review_policy=FULL)
            first = self.adopt(path)
            record = self.registry.get("fixture")
            binding = first["checkout_binding"]
            evidence = self.area / "evidence"
            evidence.mkdir(mode=0o700)
            started, finish = self.area / "started", self.area / "finish"
            native = ("import time; from pathlib import Path\n"
                      f"Path({str(started)!r}).write_text('started')\n"
                      f"while not Path({str(finish)!r}).exists(): time.sleep(.02)\n")
            probe = [sys.executable, "-c", "print('same')"]
            native_command = [sys.executable, "-B", "-c", native]
            command = [sys.executable, "-B", str(PRODUCT / "workflow/scripts/capture_check.py"),
                       "--evidence-dir", str(evidence), "--candidate", "current", "--scope", "required gate",
                       "--gate", "required", "--fingerprint-command", json.dumps(probe),
                       "--checkout-binding", json.dumps(binding)]
            governing = self.module("governing_evidence")
            (evidence / "acceptance-contract.json").write_text(json.dumps({"review_policy": FULL, "governing_evidence": True}))
            task = {"candidate": "current", "_checkout_context": first,
                    "gates": [{"id": "required", "request": {"command": native_command, "scope": "required gate",
                               "summary": None, "fingerprint_command": probe, "artifacts": []}}]}
            governing.register(evidence, task, "initial-gate", "required", None, "controller")
            governing.register(evidence, task, "optional-old", None, "Optional detail awaiting dispatch", "controller")
            controlled = command + ["--job", "initial-gate", "--", *native_command]
            process = subprocess.Popen(controlled, cwd=path, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 30
                while not started.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(started.exists(), "Registered native gate did not start")
                initial = first["review_policy_revision"]
                with self.assertRaises(PermissionError):
                    def denied():
                        raise PermissionError("owner editing session expired")
                    self.request(path, initial, LIGHT, "expired owner", authorize=denied)
                self.assertEqual(self.registry.get("fixture"), record)
                result = self.request(path, initial, LIGHT, "Owner confirms lighter active flight")
                self.assertEqual(result["policy"], FULL)
                self.assertEqual(result["pending"]["policy"], LIGHT)
                self.assertFalse(result["editable"])
                with self.assertRaisesRegex(ValueError, "Stale or conflicting"):
                    self.request(path, initial, {**LIGHT, "code_review": False}, "Another simultaneous controller")
                self.assertEqual(self.verify(path)["review_policy"], FULL)
                finish.touch()
                output, errors = process.communicate(timeout=45)
                self.assertEqual(process.returncode, 0, output + errors)
            finally:
                finish.touch(exist_ok=True)
                if process.poll() is None:
                    process.terminate()
                    process.communicate(timeout=15)
            receipt_path, = evidence.glob("check-*/run.json")
            receipt_bytes = receipt_path.read_bytes()
            receipt = json.loads(receipt_bytes)
            self.assertEqual(receipt["checkout_context"]["review_policy"], FULL)
            self.assertEqual(receipt["checkout_context_after"]["review_policy"], FULL)
            revised = self.verify(path)
            self.assertEqual(revised["review_policy"], LIGHT)
            self.assertEqual(revised["original_review_policy"], FULL)
            self.assertEqual(revised["binding_digest"], first["binding_digest"])
            self.assertEqual(revised["head_binding"], first["head_binding"])
            self.assertEqual(self.registry.get("fixture")["configuration"], record["configuration"])
            self.assertEqual(self.registry.get("fixture")["grants"], record["grants"])
            self.assertEqual(self.registry.get("fixture")["checkout_guard"], record["checkout_guard"])
            self.assertEqual(len(revised["review_policy_revisions"]), 1)
            task["_checkout_context"] = revised
            retained = governing.snapshot(evidence, task)
            self.assertFalse(retained["required"])
            self.assertEqual({row["job"] for row in retained["outstanding"]}, {"initial-gate", "optional-old"})
            governing.collect(evidence, "initial-gate", str(receipt_path.relative_to(evidence)), None)
            governing.collect(evidence, "optional-old", None, "Owner-confirmed revision disabled optional detail before dispatch")
            self.assertFalse(governing.snapshot(evidence, task)["outstanding"])
            reused = subprocess.run(command + ["--", *native_command], cwd=path, env=self.env, text=True, capture_output=True, timeout=40)
            self.assertEqual(reused.returncode, 0, reused.stdout + reused.stderr)
            self.assertIn("Check reused", reused.stdout)
            self.assertEqual(receipt_path.read_bytes(), receipt_bytes)

    def test_revision_chain_validation_and_running_review_recovery(self):
        with self.fixture():
            path = self.worktree(self.area / "selected", "topic")
            self.adopt(path)
            before = self.registry.get("fixture")
            evidence = self.area / "evidence" / "this-flight"
            evidence.parent.mkdir(mode=0o700)
            evidence.mkdir(mode=0o700)
            self.guard.bind_review_evidence_root({"_checkout_context": self.verify(path)}, evidence)
            marker = evidence / "review-admission.json"
            marker.write_text(json.dumps({"state": "running"})); marker.chmod(0o600)
            initial = self.guard.review_policy_state(self.registry, "fixture")
            waiting = self.request(path, initial["revision"], FULL, "Owner enables optional review while CODE runs")
            self.assertEqual(waiting["revision"], initial["revision"])
            self.assertEqual(waiting["pending"]["policy"], FULL)
            task = {"checkout_binding": {"registry": str(self.registry.directory), "flight": "fixture"}}
            self.assertEqual(self.guard.activate_review_policy(path, task)["review_policy"], LIGHT)
            marker.write_text(json.dumps({"state": "completed"}))
            active = self.guard.activate_review_policy(path, task)
            self.assertEqual(active["review_policy"], FULL)
            self.assertEqual(active["original_review_policy"], LIGHT)
            token = active["review_policy_revision"]
            with self.assertRaisesRegex(ValueError, "EVIDENCE review requires"):
                self.request(path, token, {**LIGHT, "evidence_review": True}, "Invalid dependency")
            # Exercise every distinct legal policy without restarting the flight.
            for code, detailed, evidence_review in [(False, True, True), (False, True, False),
                                                      (True, True, False), (False, False, False), (True, False, False)]:
                policy = dict(code_review=code, detailed_evidence=detailed, evidence_review=evidence_review)
                result = self.request(path, token, policy, "Owner confirms " + str(policy))
                self.assertEqual(result["policy"], policy)
                self.assertNotEqual(result["revision"], token)
                token = result["revision"]
            self.assertNotEqual(token, initial["revision"], "Returning to the same setting is a new decision")
            current = self.registry.get("fixture")
            self.assertEqual(current["grants"], before["grants"])
            self.assertEqual(current["configuration"], before["configuration"])
            self.assertEqual(current["checkout_guard"], before["checkout_guard"])
            forged = copy.deepcopy(current)
            forged["review_policy_revisions"] = []
            with self.assertRaisesRegex(ValueError, "append-only"):
                self.registry.save(forged, expected_revision=self.registry.read()["revision"])

    def test_review_admission_rejects_stale_reconciliation_while_replacement_runs(self):
        # Two independent real registered flights exercise each delayed action
        # against a replacement dispatch with identical candidate, policy and proof.
        for delayed in ("interrupt", "response"):
            with self.subTest(delayed=delayed), self.fixture():
                path = self.worktree(self.area / "selected", "topic")
                self.configure(path, review_policy=LIGHT)
                verified = self.adopt(path)
                evidence = self.area / "review-evidence"
                evidence.mkdir(mode=0o700)
                candidate = verified["checkout"]["commit"]
                task_file = evidence / "task.json"
                native = [sys.executable, "-c", "print('required native proof')"]
                fingerprint = [sys.executable, "-c", "print('unchanged proof input')"]
                request = {"command": native, "scope": "Required review proof", "summary": None,
                           "fingerprint_command": fingerprint, "artifacts": []}
                task = {"candidate": candidate, "saved_candidate": candidate,
                        "checkout_binding": verified["checkout_binding"], "review_policy": LIGHT,
                        "plan": {"complete": True}, "preview": {"applicable": False, "reason": "Fixture"},
                        "gates": [{"id": "required", "phase": "cheap", "owner": "controller", "request": request}],
                        "acceptance": [{"id": "fixture", "description": "Required gate passes", "proofs": [
                            {"kind": "check", "gate": "required", "assertion": "Native proof passes"}]}],
                        "early_code_decision": {"candidate": candidate, "required": False, "reason": "Fixture"},
                        "resume_state": {"phase": "awaiting_final_review", "pending_work": False,
                                         "pending_decisions": False, "active_processes": False},
                        "diff": "candidate.diff", "delivery": "Local fixture only"}
                (evidence / "candidate.diff").write_text("Fixture diff")
                task_file.write_text(json.dumps(task))

                def ctl(mode, *args, expected=0):
                    result = subprocess.run([sys.executable, "-B", str(PRODUCT / "workflow/scripts/handoff.py"),
                        mode, "--task", str(task_file), "--evidence-dir", str(evidence), *args], cwd=path,
                        env=self.env, capture_output=True, text=True, timeout=60)
                    if expected is not None:
                        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                    return result

                ctl("preflight")
                recorded = subprocess.run([sys.executable, "-B", str(PRODUCT / "workflow/scripts/capture_check.py"),
                    "--evidence-dir", str(evidence), "--candidate", candidate, "--scope", request["scope"],
                    "--gate", "required", "--owner", "controller", "--fingerprint-command", json.dumps(fingerprint),
                    "--checkout-binding", json.dumps(verified["checkout_binding"]), "--", *native], cwd=path,
                    env=self.env, capture_output=True, text=True, timeout=60)
                self.assertEqual(recorded.returncode, 0, recorded.stdout + recorded.stderr)
                packet = json.loads(ctl("final-code-review", "--prepare").stdout)["code_evidence"]
                task["reviewer_access"] = {"session": "fixture-reviewer", "boundary": {"read_only": True, "write_rejected": True}}
                report = dict(task["reviewer_access"], manifest_sha256=packet["access_manifest_sha256"],
                              files=[{**row, "readable": True} for row in packet["access_manifest"]["files"]])
                (evidence / packet["access_report"]).write_text(json.dumps(report))
                task_file.write_text(json.dumps(task))
                first = json.loads(ctl("review-admit", "--target", "final").stdout)

                # The legacy controller supplied no dispatch identity. This
                # compatibility branch exercises the original unsafe operation
                # rather than failing the before witness merely on CLI syntax.
                def interruption(admission):
                    identity = admission.get("admission_id")
                    return ["--interrupted", "Fixture A was interrupted", *(["--admission-id", identity] if identity else [])]

                def native_response(admission, filename):
                    response = {"candidate": candidate, "role": "CODE", "phase": "final", "verdict": "APPROVE",
                                "decision_basis_sha256": admission["decision_basis_sha256"],
                                "criteria": [{"id": "fixture", "sufficient": True, "reason": "Inspected native proof"}],
                                "case_assessments": [], "coverage": "Fixture proof", "challenge": "Independent fixture challenge",
                                "findings": [], "test_requests": []}
                    if admission.get("admission_id"):
                        response["admission_id"] = admission["admission_id"]
                    result = evidence / filename
                    result.write_text(json.dumps(response))
                    return result

                delayed_response = native_response(first, "native-a.json")
                ctl("review-interrupt", *interruption(first))
                second = json.loads(ctl("review-admit", "--target", "final").stdout)
                self.assertEqual(first["decision_basis_sha256"], second["decision_basis_sha256"])
                waiting = self.request(path, verified["review_policy_revision"], FULL, "Owner revises while B executes")
                self.assertEqual(waiting["pending"]["policy"], FULL)
                if delayed == "interrupt":
                    rejected = ctl("review-interrupt", *interruption(first), expected=None)
                else:
                    rejected = ctl("verdict", "--review", str(delayed_response), expected=None)
                marker = json.loads((evidence / "review-admission.json").read_text())
                current = self.guard.review_policy_state(self.registry, "fixture")
                self.assertNotEqual(rejected.returncode, 0, "Delayed A operation must not reconcile replacement B")
                self.assertEqual(marker, second)
                self.assertEqual(current["policy"], LIGHT)
                self.assertEqual(current["pending"]["policy"], FULL)
                self.assertTrue(first.get("admission_id"), "Dispatched review needs an attempt-specific identity")
                self.assertNotEqual(first["admission_id"], second["admission_id"])
                completed = ctl("verdict", "--review", str(native_response(second, "native-b.json")))
                self.assertTrue(json.loads(completed.stdout)["ready_for_approval"])
                self.assertEqual(self.verify(path)["review_policy"], FULL)
                history = [json.loads(file.read_text()) for file in (evidence / "review-admissions").glob("*.json")]
                self.assertEqual({row["admission_id"]: row["state"] for row in history},
                                 {first["admission_id"]: "interrupted", second["admission_id"]: "completed"})

    def test_new_source_launch_captures_contributor_preferences_for_both_clients(self):
        explicit = {"code_review": False, "detailed_evidence": True, "evidence_review": False}
        for client, preferred, override in [("codex", LIGHT, None), ("claude", FULL, None), ("claude", FULL, explicit)]:
            with self.subTest(client=client, override=override), self.fixture():
                # The real Git launch helpers act on a source fixture with a remote
                # whose provider observations are isolated and read-only.
                config = self.config.snapshot(self.root)
                (self.root / self.config.CONFIG).unlink()
                (self.root / ".flightcheck").rmdir()
                markers = ["AGENTS.md", "CONTRIBUTING.md", "pyproject.toml", "setup/install.py",
                           "src/flightcheck_cli/cli.py", "workflow/skills/flightcheck/SKILL.md"]
                if client == "codex":
                    markers += ["setup/manifest.json"]
                    for directory in ("workflow/scripts", "src/flightcheck_cli"):
                        markers += [str(item.relative_to(PRODUCT)) for item in (PRODUCT / directory).glob("*.py")]
                for name in markers:
                    target = self.root / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes((PRODUCT / name).read_bytes())
                self.git(self.root, "add", ".")
                self.git(self.root, "commit", "-qm", "source fixture")
                self.base = self.git(self.root, "rev-parse", "HEAD")
                self.git(self.root, "remote", "set-url", "origin", "https://github.com/spring-labs-inc/FlightCheck.git")
                stub = self.area / "tools/gh"
                stub.write_text(stub.read_text().replace("fixture/repo", "spring-labs-inc/FlightCheck")
                                .replace("owner=fixture", "owner=spring-labs-inc").replace("name=repo", "name=FlightCheck"))
                self.registry = self.guard.default_registry(self.root)
                prefs = self.config.contributor_policy_state(self.root)
                self.assertEqual(prefs["policy"], LIGHT)
                if preferred != LIGHT:
                    chosen = self.config.set_contributor_policy(self.root, prefs["revision"], preferred, "Owner preference")
                    self.assertEqual(chosen["policy"], preferred)
                    with self.assertRaisesRegex(ValueError, "Stale contributor"):
                        self.config.set_contributor_policy(self.root, prefs["revision"], LIGHT, "Stale owner")
                values = copy.deepcopy(config["values"])
                values.pop("review_policy")
                values[self.config.META]["fields"].pop("review_policy")
                values["checkout_policy"] = {"mode": "worktree-required", "git_fallback": True, "fallback_reference": "Owner source launch"}
                if override is not None:
                    values["review_policy"] = override
                config_values = self.config.normalize(self.root, values, origin="setup")
                if client == "codex":
                    # An old controller leaves the policy entirely unstated.
                    config_values.pop("review_policy")
                    config_values[self.config.META]["fields"].pop("review_policy")
                elif override is None:
                    # A normalized no-override proposal has generated defaults.
                    self.assertEqual(config_values["review_policy"], LIGHT)
                    self.assertFalse(config_values[self.config.META]["fields"]["review_policy"]["confirmed"])
                snapshot = {"values": config_values, "revision": self.config.revision(self.config.encoded(config_values))}
                path = self.area / "worker"
                record = {"schema": 1, "flight": "fixture", "task": "fixture", "card": "fixture",
                          "repository": self.associations.repository_identity(self.root, "spring-labs-inc/FlightCheck"),
                          "issues": [244], "pull_requests": [], "client": {"name": client, "sessions": ["session-1"]},
                          "checkout": {"path": str(path), "kind": "disposable-temporary", "management": "manual",
                                       "branch": "topic", "commit": self.base}, "children": [], "configuration": snapshot,
                          "grants": {"delivery": [], "cleanup": []}, "delivery": {"target": "trunk"},
                          "lifecycle": {"state": "active", "disposition": "pending"}}
                observation = {"client": client, "session": "session-1", "selection": "manual"}
                result = self.guard.launch(self.root, self.registry, record, base=self.base, client_observation=observation)
                expected = override if override is not None else preferred
                self.assertEqual(result["review_policy"], expected)
                self.assertEqual(result["original_review_policy"], expected)
                self.assertTrue({"review_policy", *("review_policy." + flag for flag in expected)}
                                <= set(result["configuration_dependency_paths"]))
                self.assertFalse((path / ".flightcheck").exists())
                self.assertFalse((self.root / ".flightcheck").exists())
                state = self.config.contributor_policy_state(self.root)
                self.config.set_contributor_policy(self.root, state["revision"], {**LIGHT, "code_review": False}, "New future defaults")
                self.assertEqual(self.guard.verify(path, self.registry, "fixture")["review_policy"], expected)
                self.assertEqual(self.guard.launch(self.root, self.registry, record, base=self.base, client_observation=observation)["review_policy"], expected)
                if client == "codex":
                    self.source_settings_witness(path, expected)
                elif override is None:
                    # The configured generated default is LIGHT, while the
                    # captured contributor preference is FULL. Gate reuse
                    # follows the effective capture and later owner revision.
                    self.policy_dependency_gate_witness(path, result,
                        {"source-effective-detail": ["review_policy.detailed_evidence"]})

    def source_settings_witness(self, path, expected):
        """Normal publisher binding, browser editing grant, and active confirmation."""
        sys.path.insert(0, str(PRODUCT / "src"))
        sys.path.insert(0, str(PRODUCT / "status-card"))
        self.addCleanup(lambda: sys.path.remove(str(PRODUCT / "src")))
        self.addCleanup(lambda: sys.path.remove(str(PRODUCT / "status-card")))
        from flightcheck_cli import settings
        spec = importlib.util.spec_from_file_location("source_policy_listener", PRODUCT / "status-card/serve.py")
        listener = importlib.util.module_from_spec(spec); spec.loader.exec_module(listener)
        with patch.dict(os.environ, {"FLIGHTCHECK_INSTALLER_STATE_DIR": str(self.area / "installer-state")}):
            card_dir = self.area / "card"; card_dir.mkdir(mode=0o700)
            status = card_dir / "status.json"
            status.write_text(json.dumps({"task": "fixture"})); status.chmod(0o600)
            with ThreadingHTTPServer(("127.0.0.1", 0), listener.StatusHandler) as card:
                card.task_route = "/task/fixture/"; card.task_file = status
                route = card.task_route + "settings/"
                origin = "http://127.0.0.1:" + str(card.server_port)
                private_route = card_dir / "reply-route.json"
                private_route.write_text(json.dumps({"task": "fixture", "checkout": str(path),
                    "host_url": origin + card.task_route, "execution": "local"}))
                private_route.chmod(0o600)
                thread = threading.Thread(target=card.serve_forever, daemon=True); thread.start()
                def request(method, target, data=None, editor=None):
                    headers = {"Origin": origin}
                    if editor:
                        headers["Authorization"] = "Bearer " + editor["capability"]
                        headers.update({"X-FlightCheck-" + key.title(): value for key, value in editor["context"].items()})
                    with_connection = http.client.HTTPConnection("127.0.0.1", card.server_port, timeout=20)
                    try:
                        with_connection.request(method, target, body=json.dumps(data) if data is not None else None, headers=headers)
                        response = with_connection.getresponse()
                        raw = response.read()
                        return response.status, raw
                    finally:
                        with_connection.close()
                try:
                    self.assertFalse(settings.policy_projection(path, origin, status)["browser_settings_enabled"])
                    denied, guidance = request("GET", route)
                    self.assertEqual(denied, 403)
                    self.assertIn(b"Settings unavailable", guidance)
                    with patch.object(settings, "__file__", str(path / "src/flightcheck_cli/settings.py")):
                        prepared = settings.prepare_card_settings(path, card_dir, "local", origin + card.task_route)
                    self.assertEqual(prepared["status"], "available")
                    self.assertEqual(settings.policy_projection(path, origin, status)["browser_settings_url"], origin + route)
                    self.assertEqual(request("GET", route)[0], 200)
                    self.assertEqual(request("GET", route + "api/context")[0], 200)
                    _, service = settings.card_service(status, "fixture")
                    identifier, existing = service.authority.connection(origin)
                    self.assertIsNotNone(existing)
                    bootstrap, _ = service.authority.mint(identifier, origin)
                    owner = service.authority.exchange(bootstrap, origin)
                    editor = service.authority.enable(owner["owner_capability"], origin, owner["context"], True)
                    result, raw = request("GET", route + "api/read", editor=editor)
                    self.assertEqual(result, 200, raw)
                    data = json.loads(raw)
                    self.assertEqual(data["authorization_scope"], "contributor")
                    active, = data["active_review_policies"]
                    self.assertEqual(active["policy"], expected)
                    code, raw = request("POST", route + "api/preview", {"changes": {"review_policy": FULL},
                        "expected_revision": data["revision"]}, editor)
                    self.assertEqual(code, 200, raw)
                    preview = json.loads(raw)
                    code, raw = request("POST", route + "api/apply", {"plan_id": preview["plan_id"]}, editor)
                    self.assertEqual(code, 200, raw)
                    code, raw = request("GET", route + "api/read", editor=editor)
                    self.assertEqual(code, 200, raw)
                    saved = json.loads(raw)
                    self.assertEqual(saved["values"]["review_policy"], FULL)
                    self.assertEqual(saved["active_review_policies"], data["active_review_policies"])
                    confirm = {"flight": active["flight"], "expected_revision": active["revision"], "policy": FULL, "confirmed": True}
                    self.assertEqual(request("POST", route + "api/review-policy", confirm)[0], 403)
                    code, raw = request("POST", route + "api/review-policy", {**confirm, "confirmed": False}, editor)
                    self.assertNotEqual(code, 200)
                    code, raw = request("POST", route + "api/review-policy", confirm, editor)
                    self.assertEqual(code, 200, raw)
                    self.assertEqual(json.loads(raw)["policy"], FULL)
                    self.assertEqual(self.guard.verify(path, self.registry, "fixture")["original_review_policy"], expected)
                    self.assertFalse((path / ".flightcheck").exists())
                    self.assertFalse((self.root / ".flightcheck").exists())
                finally:
                    card.shutdown(); thread.join(3)
