"""Execute the shipped task UI using the existing deterministic browser fixture."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT=Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT",Path(__file__).resolve().parents[1])).resolve()

class CardPresentationTests(unittest.TestCase):
    def exercise(self, mode):
        node=shutil.which("node")
        self.assertIsNotNone(node,"Existing Node runtime is required for the card contract")
        run=subprocess.run([node,str(Path(__file__).with_name("presentation_dom.cjs")),str(ROOT),mode],capture_output=True,text=True,timeout=20)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
    def test_active_marker_prefixes(self):self.exercise("active-markers")
    def test_compact_work_link_groups(self):self.exercise("worklinks")
    def test_identity_section_and_unavailable_data(self):self.exercise("identity-summary")
    def test_copy_feedback_lifecycle(self):self.exercise("copy")
    def test_execution_identity(self):self.exercise("identity")
    def test_work_link_qualification(self):self.exercise("links")
    def test_status_filtering_and_weight(self):self.exercise("status")
    def test_external_destination_details(self):self.exercise("destinations")
    def test_stage_display(self):self.exercise("display")
    def test_freshness_and_selection(self):self.exercise("freshness")
    def test_theme_updates_preserve_selection(self):self.exercise("appearance")

    def producer(self,name):
        run=subprocess.run([sys.executable,'-B',str(ROOT/'tests/presentation_cases.py'),name],capture_output=True,text=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
    def test_recorded_identity_never_substitutes_publisher(self):self.producer('test_review_producer_identity')
    def test_metadata_cannot_restore_pending_work(self):self.producer('test_review_monitor_eligibility_race')
    def test_recorded_work_activity_and_visible_names(self):self.producer('test_review_work_link_order_and_names')
    def test_stale_identity_verdict_and_recovery(self):self.exercise('review-stale')
    def test_ci_selection_clears_previous_destination(self):self.exercise('review-ci')
    def test_heartbeat_and_unavailable_selection_lifecycle(self):self.exercise('review-heartbeat')
    def test_monitored_details_cannot_replace_recorded_identity(self):self.producer('test_monitor_projects_execution_on_every_source_update')
