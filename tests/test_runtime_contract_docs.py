"""Preserve the documented configured-project runtime and ownership boundary."""
import os
from pathlib import Path
import unittest


PRODUCT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1])).resolve()


class RuntimeContractDocsTests(unittest.TestCase):
    def test_runtime_contract_documentation(self):
        guide = (PRODUCT / "docs/settings.md").read_text()
        section = " ".join(guide.split("### Runtime reconciliation", 1)[1].split("### Existing pinned installations", 1)[0].split())
        for term in (".flightcheck/project.json", ".flightcheck/distribution.json", "requested absolute path",
                     "resolved executable path", "SHA-256", "sys.prefix", "sys.base_prefix", "sys.executable",
                     "observed platform", "Python version", "independent of the global FlightCheck tool environment",
                     "Global tool replacement or removal", "does not install project dependencies", "project's PATH",
                     "Structural Settings operations never execute", "Packaged Doctor and local card commands",
                     "before probing or launching", "without selecting another interpreter from PATH",
                     "flightcheck inspect", "flightcheck config runtime-preview", "flightcheck config apply",
                     "--execute-approved-runtime", "checks that revision and owner reference before probing",
                     "full standard library", "environment variables", "PYTHONHOME", "PYTHONPATH",
                     "operating system behavior", "own check configuration and evidence fingerprints",
                     "Direct-source setup", "no packaged distribution executable-hash pin", "#80 shared project configuration",
                     "#226 Claude Code", "#227 Codex", "retain ownership of client discovery, installation and integration"):
            self.assertIn(term, section)
        self.assertIn("does not authenticate the full standard library, dependencies", section)
        self.assertIn("does not maintain its own independent project interpreter selection", section)
