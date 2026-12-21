"""Exercise production Settings client events; native browser/SSH proof is separate."""
import json
import os
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import unittest

PRODUCT = Path(__file__).resolve().parents[1]


class SettingsAuthorizationUIEventsTests(unittest.TestCase):
    def node(self):
        node = os.environ.get("FLIGHTCHECK_NODE") or shutil.which("node")
        if not node:
            self.skipTest("Node is required for the shipped Settings browser contract")
        return node

    def run_case(self, case):
        class Surface(HTMLParser):
            def __init__(self):
                super().__init__()
                self.elements = {}
            def handle_starttag(self, tag, attrs):
                values = dict(attrs)
                if "id" in values:
                    self.elements[values["id"]] = {"tag": tag, "attrs": values}
        surface = Surface()
        surface.feed((PRODUCT / "status-card/settings.html").read_text())
        result = subprocess.run([self.node(), str(PRODUCT / "tests/settings_authorization_dom.cjs")], input=json.dumps({"case": case, "elements": surface.elements, "script": str(PRODUCT / "status-card/settings.js")}), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["passed"])

    def test_status_uses_live_policy_and_registered_browser_origin(self):
        result = subprocess.run([self.node(), str(PRODUCT / "tests/settings_navigation_dom.cjs"), str(PRODUCT / "status-card/task.js"), str(PRODUCT / "status-card/task.html")], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["passed"])

    def test_active_policy_scopes_and_owner_confirmation(self): self.run_case("active-review-policy")
    def test_policy_default_has_one_enabled_checkbox(self): self.run_case("policy-default")
    def test_private_bootstrap_requires_confirmation(self): self.run_case("bootstrap")
    def test_renewal_preserves_original_form_and_policy_draft(self): self.run_case("renewal")
    def test_storage_exchange_resumes_original_draft(self): self.run_case("recovery")
    def test_stopped_opener_reports_start_capability_blocker(self): self.run_case("stopped")
    def test_interrupted_settings_connection_reconnects_in_page(self): self.run_case("interrupted")
    def test_navigation_fresh_tab_and_restart(self): self.run_case("navigation")
    def test_concurrent_save_results_preserve_new_pending_plan(self): self.run_case("concurrent-save-results")
    def test_not_applied_disable_after_renewal_keeps_draft(self): self.run_case("lost-disable-not-applied")
    def test_not_applied_disable_with_current_editor_keeps_draft(self): self.run_case("lost-disable-not-applied-direct")
    def test_lost_disable_apply_response_reconciles_on_status(self): self.run_case("lost-disable")
    def test_unverified_status_does_not_confirm_disable_save(self): self.run_case("lost-disable-mismatch")
    def test_disable_confirmation_and_cancel(self): self.run_case("disable")
    def test_uncertain_save_never_resubmits_apply(self): self.run_case("uncertain")
    def test_another_project_storage_cannot_enable_draft(self): self.run_case("wrong-project")


if __name__ == "__main__": unittest.main()
