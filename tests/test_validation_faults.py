"""A board with nothing wrong passes check_board and fab_package, and each fault planted in a copy of it is
reported by name: a missing track, a ground pin cut off, copper on the board edge, a label over pads."""
from __future__ import annotations

import shutil

import pcbnew

import _validation as V

from kicad_mcp.checks.design_check import check_board
from kicad_mcp.output.fab import fab_package

OTHERS = ["erc", "voltages", "design", "worst_case", "stress", "signals", "analog", "drawing", "copper"]


def _unrouted(b):
    b.Delete(max((t for t in b.GetTracks() if t.GetNetname() == "/SIG"), key=lambda t: t.GetLength()))


def _ground_cut(b):
    y = b.FindFootprintByReference("C2").GetPosition().y
    for t in [t for t in b.GetTracks() if t.GetNetname() == "GND" and abs(t.GetStart().y - y) < 10]:
        b.Delete(t)


def _edge(b):
    V.track(b, "", pcbnew.F_Cu, (100.15, 60), (100.15, 62), 0.2)


def _silk(b):
    t = pcbnew.PCB_TEXT(b)
    t.SetText("REV A")
    t.SetLayer(pcbnew.F_SilkS)
    t.SetPosition(b.FindFootprintByReference("C1").GetPosition())
    b.Add(t)


FAULTS = [(_unrouted, "unrouted", "unrouted"), (_ground_cut, "unrouted", "unrouted"),
          (_edge, "copper_edge_clearance", "drc"), (_silk, "silk_over_copper", "silk_labels")]


def _judge(pcb):
    s = check_board(str(pcb.parent), skip=OTHERS)["sections"]["pcb"]
    order = fab_package(str(pcb))
    return s, " ".join(s["failures"] + s["warnings"]), [x["code"] for x in order.get("blocked_by", [])]


def test_planted_board_faults_are_reported(work):
    """Catches a check that stopped looking (a fault passes) or that fails a good board (a false alarm):
    the good board is clean, then each fault must be named by check_board and stop the order package."""
    good = V.good_board(work / "good")
    s, said, codes = _judge(good)
    assert s["passed"] and not said and not codes, f"the unchanged board: {said} {codes}"
    for fault, name, code in FAULTS:
        d = work / fault.__name__
        shutil.copytree(good.parent, d, ignore=shutil.ignore_patterns("fab"))
        pcb = d / good.name
        b = pcbnew.LoadBoard(str(pcb))
        fault(b)
        pcbnew.SaveBoard(str(pcb), b)
        _, said, codes = _judge(pcb)
        assert name in said and code in codes, f"{fault.__name__}: check_board says {said!r}, fab_package {codes}"
