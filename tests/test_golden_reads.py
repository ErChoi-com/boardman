"""The read-only board tools answer exactly as recorded in tests/golden/ (see tests/golden/record.py for
the tools, the boards and how outputs are normalised). Moving KiCad access behind kicad_mcp/kicad/
must not change a single output; re-record only when an output is meant to change."""
from __future__ import annotations

import difflib
import importlib.util
import json
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent / "golden"
_spec = importlib.util.spec_from_file_location("golden_record", GOLDEN / "record.py")
record = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(record)


def _check(name: str):
    want = json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))
    got = record.outputs(name)
    assert sorted(got) == sorted(want), f"{name}: tools differ from the recording: {sorted(set(got) ^ set(want))}"
    for tool in sorted(want):
        if got[tool] != want[tool]:
            a, b = (json.dumps(v, indent=1, sort_keys=True).splitlines() for v in (want[tool], got[tool]))
            diff = "\n".join(list(difflib.unified_diff(a, b, "recorded", "now", lineterm="", n=2))[:60])
            raise AssertionError(f"{name}: {tool} answers differently from tests/golden/{name}.json:\n{diff}")


def test_testdata_gamepad():
    """catches: a read tool answering differently on the test gamepad board."""
    _check("testdata_gamepad")


def test_gamepad_two_stick():
    """catches: a read tool answering differently on the two-stick gamepad example."""
    _check("gamepad_two_stick")


def test_nodex_f407():
    """catches: a read tool answering differently on the NodeX-F407 example (six sheets, four layers)."""
    _check("nodex_f407")
