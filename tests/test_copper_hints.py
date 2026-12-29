"""The built-in router's hints and errors name tools this server has (route_analyze, add.zone, ...),
never copper's own (pcb_route_plan, pcb_pour, ...), and route_board's doc gives time_budget_s's range.

Why: route_board refused time_budget_s 900 with "fix: pcb_route_plan() returns the schema", a tool
this server doesn't have (practice run F25). The vendored copper code stays unchanged; the shim's
ToolError and route_board's answer translate.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp._copper.pcb.v2.planx import TIME_BUDGET_MAX_S
from kicad_mcp import app
from kicad_mcp._copper.mcp.registry import ours
from kicad_mcp.pcb.board import place_footprint
from kicad_mcp.pcb.guided_route import route_board

COPPER = Path(kicad_mcp.__file__).parent / "_copper"
_CALL = re.compile(r"\bpcb_\w+\([^)\"']*(?:'[^']*'[^)\"']*)*\)")


def _named_tool(text: str) -> list[str]:
    return re.findall(r"\b([a-z_0-9]+(?:\.[a-z_0-9]+)?)\(", text)


def test_every_copper_tool_hint_names_one_of_ours(work):
    """catches: a hint in the vendored code (now or after an update) that `ours` leaves naming a copper
    tool, or turns into a name this server doesn't have."""
    calls = sorted({m.group(0) for p in COPPER.rglob("*.py") for m in _CALL.finditer(p.read_text(encoding="utf-8"))})
    assert len(calls) >= 5, f"the scan found too few hints: {calls}"
    known = set(app._ALL) | {f"{f}.{k}" for f, kinds in app.FAMILIES.items() for k in kinds}
    bad = []
    for c in calls:
        t = ours(c)
        names = _named_tool(t)
        if re.search(r"\bpcb_\w+\(", t) or not names or names[0] not in known:
            bad.append(f"{c!r} -> {t!r}")
    assert not bad, "hints naming tools this server lacks:\n" + "\n".join(bad)


def test_time_budget_range_error_names_route_analyze(board):
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R1", "10k", 110, 110)
    with pytest.raises(Exception) as e:
        route_board(board, plan={"global": {"time_budget_s": TIME_BUDGET_MAX_S + 1}})
    msg = str(e.value)
    assert str(TIME_BUDGET_MAX_S) in msg, msg
    assert "route_analyze" in msg and "pcb_route_plan" not in msg, msg
    assert f"5..{TIME_BUDGET_MAX_S}" in app._ALL["route_board"][0].__doc__
