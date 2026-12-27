"""An intent is checked where it is written: design_from_netlist refuses a key that check_board
would refuse, before it writes anything, naming the allowed keys; and check_board's own help lists
every key an intent may hold.

Why: the builder gave design_from_netlist {"expect": ...} (check_voltages' argument name), which was
saved to intent.json unchecked; check_board then refused the whole file ("unknown key(s)
['expect']") long after the design was built, and the intent format was documented only in a
module docstring no client can read (practice run F13).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.checks import design_check as D
from kicad_mcp.design import netlist_design as ND

NET = """J1 Connector:Conn_01x02_Pin Conn_01x02 Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical
R1-R3 R 10k 0603
+5V: J1.1 R1.1
MID: R1.2 R2.1 R3.1
GND: J1.2 R2.2 R3.2
"""


def test_unknown_intent_key_refused_before_anything_is_written(work):
    """catches: an intent check_board can't read saved to intent.json (or a project built) anyway."""
    for check_only in (True, False):
        _build(Path(work) / f"k{int(check_only)}", check_only)


def _build(out, check_only):
    with pytest.raises(ValueError, match=r"unknown key\(s\) \['expect'\].*'nets'"):
        ND.design_from_netlist(str(out), "k", NET + 'intent {"expect": {"MID": "1.67±5%"}}', pcb=False,
                               check_only=check_only)
    assert not out.exists() or not any(out.iterdir()), sorted(out.iterdir())
    good = ND.design_from_netlist(str(out), "k", NET + 'intent {"rails": {"+5V": 5}, "nets": {"MID": "1.67±5%"}}',
                                  pcb=False, check_only=check_only)
    assert good["ok"] == 1, good
    if not check_only:     # written as given, for check_board to read
        assert json.loads((out / "intent.json").read_text(encoding="utf-8")) == {"rails": {"+5V": 5},
                                                                                 "nets": {"MID": "1.67±5%"}}


def test_check_board_help_lists_every_intent_key():
    """A key added to the intent without a line in check_board's doc (what tool_help shows) fails."""
    from kicad_mcp.tool_profiles import tool_help
    doc = tool_help("check.board")["doc"]
    listed = set(re.findall(r"^\s+(\w+) [\[{\d]", doc.split("intent (", 1)[1], re.M)) | \
        set(re.findall(r"\s{2,}(\w+) [\[{\d]", doc.split("intent (", 1)[1]))
    missing = sorted(set(D._KEYS) - listed)
    assert not missing, f"intent keys check_board's help doesn't list: {missing}"
