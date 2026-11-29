"""Execute the shipped task UI using the existing deterministic browser fixture."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT=Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT",Path(__file__).resolve().parents[1])).resolve()

class CardPresentationTests(unittest.TestCase):
    def exercise(self, mode):
        node=shutil.which("node")
        self.assertIsNotNone(node,"Existing Node runtime is required for the card contract")
        run=subprocess.run([node,str(ROOT/"tests/presentation_dom.cjs"),str(ROOT),mode],capture_output=True,text=True,timeout=20)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
    def test_execution_identity(self):self.exercise("identity")
    def test_work_link_qualification(self):self.exercise("links")
    def test_status_filtering_and_weight(self):self.exercise("status")
    def test_external_destination_details(self):self.exercise("destinations")
    def test_stage_display(self):self.exercise("display")
    def test_freshness_and_selection(self):self.exercise("freshness")
