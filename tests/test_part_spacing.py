"""auto_place keeps a least gap between parts and spreads them over the room the board has, without letting go of the
parts that belong at a pin.

Seen on NodeX-F407: capacitors crowded round the main chip with half the board empty beside them, and a big
electrolytic 0.65 mm from a coil. The placer scored wiring alone. Everything here is measured on the saved board
with pcbnew, from pads and body, not taken from the tool's answer."""
from __future__ import annotations

import json
import math
import random
import re
import statistics

import pcbnew
import pytest

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp.app import forget
from kicad_mcp.design.netlist_design import design_from_netlist
from kicad_mcp.pcb import bounds as B, placer as P, spacing as SP
from kicad_mcp.pcb import part_gaps as PG
from kicad_mcp.pcb.layout import auto_place, snapshot
from test_layout_rules import _limits_hold, build, gen_board, measure

JLC = {("0603", "0603"): .18, ("0603", "1206"): .25, ("1206", "1206"): .35, ("0603", "qfp"): .5, ("1206", "qfp"): .5,
       ("0603", "sot"): .2, ("1206", "sot"): .2, ("qfp", "sot"): 1.0}      # from its page, by hand


def _boxes(pcb: str) -> dict:
    """{ref: (side, footprint, [the box of each pad, and of the body])}, read from the file again."""
    forget(pcb)
    out = {}
    for f in pcbnew.LoadBoard(pcb).GetFootprints():
        fab = pcbnew.B_Fab if f.IsFlipped() else pcbnew.F_Fab
        bb = [[v / 1e6 for v in (b.GetLeft(), b.GetTop(), b.GetRight(), b.GetBottom())] for b in (
            *(p.GetBoundingBox() for p in f.Pads()),
            *(g.GetBoundingBox() for g in f.GraphicalItems() if g.GetLayer() == fab and g.GetClass() == "PCB_SHAPE"))]
        n = len(list(f.Pads()))
        if n and not f.GetReference().startswith("H"):
            body = [[f_(b[i] for b in bb[n:]) for i, f_ in enumerate((min, min, max, max))]] if bb[n:] else []
            out[f.GetReference()] = f.IsFlipped(), f.GetFPIDAsString(), bb[:n] + body
    return out


def _gaps(pcb: str) -> list:
    b = _boxes(pcb)
    return [(min(math.hypot(max(0, p[0] - q[2], q[0] - p[2]), max(0, p[1] - q[3], q[1] - p[3])) for p in ps for q in qs), a, c)
            for i, (a, (s, _, ps)) in enumerate(b.items()) for c, (t, _, qs) in list(b.items())[:i] if s == t]


def _kind(fpid: str) -> str:
    return next((k for k, r in (("0603", "_0603_"), ("1206", "_1206_"), ("qfp", "LQFP"), ("sot", "SOT-")) if r in fpid), "")


def _middle(pcb: str) -> float:
    """The middle part's gap to its nearest neighbour."""
    near: dict = {}
    for g, a, c in _gaps(pcb):
        near[a], near[c] = min(near.get(a, 99), g), min(near.get(c, 99), g)
    return statistics.median(near.values())


@pytest.mark.parametrize("sides, size", [("top", (80, 60)), ("both", (46, 36))])
def test_no_pair_is_closer_than_the_assemblers_table(work, sides, size):
    pcb = build(work, gen_board(random.Random(1), bucks=1, holes=True, size=size), "least")
    res = auto_place(pcb, effort=0.3, sides=sides)
    assert res["unplaced"] == []
    kinds = {r: _kind(f) for r, (_, f, _) in _boxes(pcb).items()}
    close = [(round(g, 3), a, c) for g, a, c in _gaps(pcb)
             if g < JLC.get(tuple(sorted((kinds[a], kinds[c]))), 0) - 0.01]
    room = res["principles_report"]["room"]
    assert close == [] and room["too_close"] == [], (close, room)
    assert room["least_from"] == "jlcpcb"
    assert abs(room["closest_mm"] - min(g for g, *_ in _gaps(pcb))) < 0.02
    assert {"L1", "D1"} <= set(room["no_figure_for"]) and not {"U1", "R1"} & set(room["no_figure_for"])


def test_the_callers_own_least_gap_holds(work):
    """min_gap_mm 1.3 is kept by every pair; the same board without it has closer ones, so the rule did it."""
    case = gen_board(random.Random(2), bucks=1, holes=False, size=(90, 70))
    got = {}
    for least in (0.0, 1.3):
        pcb = build(work, case, f"own{least}")
        auto_place(pcb, effort=0.3, rules={"min_gap_mm": least})
        got[least] = min(_gaps(pcb))[0]
    assert got[0.0] < 1.2 and got[1.3] >= 1.29, got


@pytest.mark.parametrize("seed", [1, 4])
def test_a_layout_called_ok_keeps_every_limit(work, seed):
    """What the answer says is measured again on the saved file: the pads' distances it names, and every part placed."""
    case = gen_board(random.Random(seed), bucks=1, size=(100, 80))
    pcb = build(work, case, f"ok{seed}")
    res = auto_place(pcb, seed=seed)
    rep = res["principles_report"]
    assert res["ok"] and rep["limits_missed"] == [] and rep["would_help"] is None, rep["limits_missed"]
    forget(pcb)
    board = pcbnew.LoadBoard(pcb)       # a tab repeats its pin's number: every pad counts
    pads = [(f.GetReference(), p.GetNumber(), p.GetNetname(), p.GetPosition()) for f in board.GetFootprints() for p in f.Pads()]
    seen = 0
    for b in rep["bounds"]:
        if "." in b["to"] and b.get("what", "") != "voltage drop":
            ref, num = b["to"].split(".")
            mm_ = min(math.hypot(q.x - p.x, q.y - p.y) / 1e6 for r, n, net, q in pads if (r, n) == (ref, num) for s, _, on, p in pads if (s, on) == (b["part"], net))
            assert mm_ <= b["at_most_mm"] + 0.02, b
            seen += 1
    assert seen >= 5


def test_a_board_too_small_says_what_it_misses_and_what_would_help(work):
    """A board that can't hold its parts: not ok, each limit missed with its figures, and a size that does hold them."""
    case = gen_board(random.Random(1), bucks=1, holes=False, size=(44, 32))
    res = auto_place(build(work, case, "small"), effort=0.2)
    rep = res["principles_report"]
    assert not res["ok"] and (res["unplaced"] or rep["limits_missed"])
    for m in rep["limits_missed"]:
        assert m["bound"] in B.NAMES + ("min_gap_mm",) and m["parts"] and abs(m["wanted_mm"] - m["reached_mm"]) >= 0.01
    help_ = rep["would_help"]
    assert help_["unplaced"] == res["unplaced"] and "sides='both'" in help_["ways"]
    size = re.search(r"about (\d+) x (\d+) mm", " ".join(help_["ways"]))
    if size:
        assert int(size[1]) * int(size[2]) > 44 * 32


def test_two_limits_that_cannot_both_hold_are_named(work):
    """Every part 6 mm from the next, and a capacitor within 3 mm of its pin: one can't be kept, and the answer says which."""
    case = gen_board(random.Random(1), bucks=1, holes=False, size=(100, 80))
    res = auto_place(build(work, case, "clash"), effort=0.2, rules={"min_gap_mm": 6, "bounds": "fixed"})
    missed = res["principles_report"]["limits_missed"]
    assert not res["ok"] and {m["bound"] for m in missed} & {"inductance", "min_gap_mm", "stray"}, missed


def test_spare_room_goes_between_the_groups_and_the_limits_still_hold(work):
    """Over three boards the gaps between groups grow and are wider than those inside one, and no layout limit is given up."""
    got: dict = {0: [], 1: []}
    for seed in range(3):
        case = gen_board(random.Random(seed), size=(100, 80))
        for on in (0, 1):
            pcb = build(work, case, f"room{seed}{on}")
            res = auto_place(pcb, seed=seed, effort=0.5, rules={} if on else {"room_weight": 0, "first_weight": 0, "even_weight": 0})
            assert _limits_hold(measure(pcb, case)) == []
            got[on].append(res["principles_report"]["room"]["came_out"])
    mean = lambda on, k: statistics.mean(r[k] for r in got[on])  # noqa: E731
    assert mean(1, "between") >= 1.25 * mean(0, "between") and mean(1, "between") > 1.3 * mean(1, "inside"), got


def test_an_electrolytic_keeps_off_what_gets_warm(work):
    """No name given: the regulator, coil and diode are found from the netlist."""
    case = gen_board(random.Random(3), bucks=1, holes=False, size=(95, 75))
    for seed in (1, 2):
        pcb = build(work, case, f"heat{seed}")
        auto_place(pcb, seed=seed, rules={"heat_gap_mm": 4.0})
        near = min((round(g, 2), a, c) for g, a, c in _gaps(pcb) if {a, c} & {"C20", "C22"} and {a, c} & {"U10", "U3", "L1", "D1"})
        assert _limits_hold(measure(pcb, case)) == [] and near[0] >= 3.98, near


def _part(ref, w, h):
    return P.Part({"ref": ref, "x": 0, "y": 0, "lbbox": [0, 0, w, h], "pad_list": []})


def test_the_fair_gap_comes_from_the_board():
    parts = [_part(f"R{i}", 2, 1) for i in range(50)]
    big, mid, full = (SP.fair_gap(parts, a, 0.8, 3.0) for a in (10000, 500, 110))
    groups = SP.share_out(parts, 500, P.validate_rules(None), 1.0)
    assert groups[1] == 1.0 < groups[0] < 1.5               # nothing belongs together: every gap is one between groups
    assert big == 3.0 and 0 < mid < 3.0 and full == 0.0
    assert abs(50 * (2 + mid) * (1 + mid) - 0.8 * 500) < 1
    assert SP.free_area({"bbox": [0, 0, 10, 10]}, [{"bbox": [5, 5, 20, 20]}]) == 75
    assert SP.free_area({"bbox": [0, 0, 10, 10], "polygon": [[0, 0], [10, 0], [0, 10]]}, two=True) == 100


@pytest.mark.parametrize("name, kind", [
    ("Resistor_SMD:R_0402_1005Metric", "0402"), ("R_0201_0603Metric", "0201"), ("RESC1608X55N", "0603"), ("C_1210_3225Metric", "1206"),
    ("LED_0603_1608Metric", "0603"), ("QFN-48-1EP_7x7mm_P0.5mm", "qfn"), ("WSON-6-1EP_2x2mm_P0.65mm", "qfn"), ("Texas_TQFP-64-1EP", "qfp"),
    ("SOIC-8_3.9x4.9mm_P1.27mm", "sop"), ("TSSOP-10_3x3mm", "sop"), ("SOT-23-5", "sot"), ("SOT-353_SC-70-5", "sot"),
    ("CP_Radial_D10.0mm_P5.00mm", "tall"), ("L_12x12mm_H8mm", "tall"), ("L_0805_2012Metric", "0805"), ("Lattice_caBGA-121_9x9mm", "bga"),
    ("D_SMA", None), ("PinHeader_1x02_P2.54mm_Vertical", None), ("Crystal_SMD_3225-4Pin_3.2x2.5mm", None)])
def test_kinds_are_told_by_the_footprints_name(name, kind):
    assert SP.kind(name) == kind


def test_the_tables_differ_and_are_whole():
    kinds, tables = set(PG._data()[0]) | {"*"}, PG._data()[1]
    for t in tables.values():
        assert t["source"].startswith("https://") and all({a, *row} <= kinds for a, row in t["gap_mm"].items())
    assert SP.table_gap("jlcpcb", "qfn", "0402") == SP.table_gap("jlcpcb", "0402", "qfn") == 1.0
    assert (SP.table_gap("jlcpcb", "0603", "0603"), SP.table_gap("nextpcb", "0603", "0603")) == (0.18, 0.25)
    assert SP.table_gap("nextpcb", "tall", None) == 1.0 and SP.table_gap("jlcpcb", "tall", None) is None
    assert SP.table_gap("none", "qfn", "qfn") is None
    assert json.loads(PG.DATA.read_text(encoding="utf-8"))["assemblers"].keys() == tables.keys()
    with pytest.raises(ValueError, match="part_gaps must be one of .*nextpcb"):
        P.validate_rules({"part_gaps": "nobody"})


NET = """U1 Amplifier_Operational:MCP6002-xSN MCP6002 Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
C1 C 100n 0603
C2 C 100n 0603
R1 R 10k 0603
J1 Connector_Generic:Conn_01x03 IN Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical
+3V3: U1.8 C1.1 J1.1
GND: U1.4 C1.2 C2.2 J1.2 U1.3
SENSE: J1.3 R1.1
IN_A: R1.2 C2.1 U1.5
FB: U1.6 U1.7
FA: U1.1 U1.2
"""


def test_a_filter_at_an_input_is_not_taken_for_a_supply_capacitor(work):
    """Its pins' kinds travel from the schematic to the board, so the supply's capacitor gets the place at the pin."""
    design_from_netlist(str(work / "two"), "two", NET)
    pcb = str(work / "two" / "two.kicad_pcb")
    b = pcbnew.LoadBoard(pcb)
    pads = {p.GetNumber(): p for p in b.FindFootprintByReference("U1").Pads()}
    assert (pads["8"].GetPinType(), pads["5"].GetPinType()) == ("power_in", "input")
    parts = [P.Part(d) for d in snapshot(b, pcb)["footprints"]]
    P.classify(parts)
    got = {p.ref: (p.role, p.anchor and f"{p.anchor[0].ref}.{p.anchor[1]['num']}") for p in parts}
    assert got["C1"] == ("decap", "U1.8") and got["C2"] == ("attached", "U1.5"), got
