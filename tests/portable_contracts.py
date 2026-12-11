"""Collect the portable suite once from a private adopter layout."""

import os
from pathlib import Path
import runpy
import shutil
import tempfile
from unittest.mock import patch

from checkout_guard_cases import PRODUCT


TEST_SOURCE = Path(__file__).resolve().parents[1] / "workflow/tests"


def _copy_layout():
    scratch = tempfile.TemporaryDirectory(prefix="flightcheck-portable-")
    project = Path(scratch.name).resolve()
    if project.is_relative_to(PRODUCT) or project.is_relative_to(TEST_SOURCE.parents[1]):
        scratch.cleanup()
        raise RuntimeError("Portable contracts require a temporary directory outside the producer")
    shutil.copytree(PRODUCT / "workflow/scripts", project / ".flightcheck/scripts")
    shutil.copytree(TEST_SOURCE, project / ".flightcheck/tests")
    return scratch


_layout = None


def portable_module(filename, module_name):
    global _layout
    if _layout is None:
        _layout = _copy_layout()
    bundle = Path(_layout.name).resolve() / ".flightcheck"
    scripts = bundle / "scripts"
    if any(path.resolve().parent != scripts for path in scripts.glob("*.py")):
        raise RuntimeError("A portable helper resolves outside the adopter script directory")
    with patch.dict(os.environ, {"FLIGHTCHECK_SCRIPTS_ROOT": str(scripts)}):
        values = runpy.run_path(str(bundle / "tests" / filename), run_name=module_name)
    if values["SCRIPTS"] != scripts:
        raise RuntimeError(f"{filename} resolved scripts to {values['SCRIPTS']}, expected {scripts}")
    return {key: value for key, value in values.items() if not key.startswith("__")}
