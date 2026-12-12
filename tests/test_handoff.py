"""Upstream collection entry point for the relocated runtime contracts."""

from pathlib import Path
from portable_contracts import portable_module


globals().update(portable_module(Path(__file__).name, __name__))
