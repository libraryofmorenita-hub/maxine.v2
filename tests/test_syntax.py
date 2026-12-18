"""Every firmware and tool file must at least parse.

The device entry points (main.py) import MicroPython-only modules, so the
other tests never load them. This catches a typo before it reaches the board.
"""
import pathlib
import py_compile

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FILES = sorted(p for d in ("firmware", "tools") for p in (ROOT / d).rglob("*.py"))


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_parses(path):
    py_compile.compile(str(path), doraise=True)
