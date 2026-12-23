"""route_board and a custom rule's track width: a width a .kicad_dru rule asks for some nets (as
define_diff_pair writes for a pair) is used for those nets, not for the whole board.

Why: on a USB-C sensor board the pair's rule (0.25 mm for USB_D+ / USB_D-) was read as the board's
minimum, so all 157 segments came out at 0.25 mm although the Default class says 0.2 mm.
"""
from __future__ import annotations

from pathlib import Path

import pcbnew

from kicad_mcp import board as B, routing as R
from kicad_mcp.app import forget, load
from kicad_mcp.guided_route import route_board
from kicad_mcp.rules import set_net_class
from kicad_mcp._copper.pcb.guided import model


def _widths(brd: str) -> dict:
    forget()
    out: dict = {}
    for t in load(brd).GetTracks():
        if t.GetClass() == "PCB_TRACK":
            out.setdefault(t.GetNetname(), set()).add(round(pcbnew.ToMM(t.GetWidth()), 3))
    forget()
    return out


def _two_nets(board, rule: str, classes: dict | None = None) -> dict:
    """R1-R2 on net SIG_A and R3-R4 on net B, Default class 0.2 mm, one custom rule; route_board's answer."""
    for ref, x, y in (("R1", 110, 110), ("R2", 130, 110), ("R3", 110, 125), ("R4", 130, 125)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, y)
    R.assign_net(board, "SIG_A", ["R1.2", "R2.1"])
    R.assign_net(board, "B", ["R3.2", "R4.1"])
    set_net_class(board, "Default", track_width_mm=0.2)
    for name, nets in (classes or {}).items():
        set_net_class(board, name, track_width_mm=0.2, nets=nets)
    Path(board).with_suffix(".kicad_dru").write_text(f"(version 1)\n{rule}\n", encoding="utf-8")
    forget()
    return route_board(board, ripup="all", plan={"global": {"time_budget_s": 20}})


def test_a_conditional_width_is_kept_apart_from_the_board_minimum(work):
    """dru_minimums: an unconditional track_width is the board's minimum; one with a condition is
    returned with its condition for Board to resolve; a conditional clearance stays board-wide
    (obeying it everywhere is legal). Catches: every (min ...) taken as a floor whatever its condition."""
    p = work / "t.kicad_dru"
    pair = "A.NetName == 'USB_D+' || A.NetName == 'USB_D-'"
    p.write_text('(version 1)\n'
                 f'(rule "pair" (condition "{pair}")\n'
                 '  (constraint track_width (min 0.25mm) (opt 0.25mm)))\n'   # define_diff_pair's own form
                 '(rule "all" (constraint track_width (min 0.15mm)))\n'
                 '(rule "hv" (condition "A.NetClass == \'HV\'") (constraint clearance (min 0.5mm)))\n',
                 encoding="utf-8")
    assert model.dru_minimums(p) == {"width_rules": [(pair, 0.25)], "track_width": 0.15, "clearance": 0.5}


def test_route_board_keeps_the_class_width_on_nets_the_rule_does_not_select(board):
    """Default class 0.2 mm and a rule asking 0.3 mm for one net by its exact name: that net is routed
    at 0.3, the other at 0.2, everything routed and DRC clean. Before, both came out at 0.3."""
    r = _two_nets(board, '(rule "a wide" (condition "A.NetName == \'SIG_A\'") (constraint track_width (min 0.3mm)))')
    assert r["routed"] == r["total"] == 2 and r["drc"]["errors"] == 0 and r["clean"] is True, r
    assert _widths(board) == {"SIG_A": {0.3}, "B": {0.2}}


def test_a_rule_that_selects_by_wildcard_or_class_is_obeyed_and_nothing_is_left_open(board):
    """The condition forms KiCad accepts beyond an exact name: a wildcard and another letter case
    select the same net; a net class selects its nets; a condition that can't be read (!=) makes the
    width the board's minimum. In each case everything is routed, DRC clean, and the selected net is
    0.3 mm wide. Catches: only exact names read, so the router laid 0.2 mm, DRC rejected it and the
    net was left unrouted."""
    import shutil
    src = Path(board).parent
    cases = {
        "wild": ('(condition "A.NetName == \'SIG_*\'")', None, {"SIG_A": {0.3}, "B": {0.2}}),
        "case": ('(condition "A.NetName == \'sig_a\'")', None, {"SIG_A": {0.3}, "B": {0.2}}),
        "class": ('(condition "A.NetClass == \'WIDE\'")', {"WIDE": ["SIG_A"]}, {"SIG_A": {0.3}, "B": {0.2}}),
        "has": ('(condition "A.hasNetclass(\'WIDE\')")', {"WIDE": ["SIG_A"]}, {"SIG_A": {0.3}, "B": {0.2}}),
        "unread": ('(condition "A.NetName != \'B\'")', None, {"SIG_A": {0.3}, "B": {0.3}}),
    }
    for tag, (cond, classes, want) in cases.items():
        dst = src.with_name(f"{src.name}_{tag}")
        shutil.copytree(src, dst)
        brd = str(dst / Path(board).name)
        r = _two_nets(brd, f'(rule "w" {cond} (constraint track_width (min 0.3mm)))', classes)
        assert r["routed"] == r["total"] == 2 and r["drc"]["errors"] == 0 and r["clean"] is True, (tag, r)
        assert _widths(brd) == want, tag


def test_a_plan_width_below_the_nets_own_rule_is_refused(board):
    """A plan asking 0.2 mm for a net whose custom rule asks 0.3 mm is refused with the reason, before
    any routing. Catches: accepted, 71 s spent, and the net left unrouted."""
    import pytest
    for ref, x, y in (("R1", 110, 110), ("R2", 130, 110)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, y)
    R.assign_net(board, "SIG_A", ["R1.2", "R2.1"])
    set_net_class(board, "Default", track_width_mm=0.2)
    Path(board).with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "w" (condition "A.NetName == \'SIG_A\'") (constraint track_width (min 0.3mm)))\n',
        encoding="utf-8")
    forget()
    with pytest.raises(Exception, match="custom rule"):
        route_board(board, ripup="all", plan={"global": {"time_budget_s": 10}, "nets": {"SIG_A": {"width": 0.2}}})


def test_clean_is_about_the_whole_board(board):
    """route_board's `clean`: False when a net is left open that the router was not asked to route
    (nets=) or skipped on purpose (a ground net with 6+ pads and no zone), with a sentence naming it;
    True when the board is fully routed, also on a second run that finds nothing to route (it used to
    say False and "DRC did not run")."""
    import shutil
    src = Path(board).parent
    for ref, x, y in (("R1", 110, 110), ("R2", 130, 110), ("R3", 110, 125), ("R4", 130, 125)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, y)
    R.assign_net(board, "A", ["R1.2", "R2.1"])
    R.assign_net(board, "B", ["R3.2", "R4.1"])
    forget()
    one = src.with_name(src.name + "_one")
    shutil.copytree(src, one)
    brd = str(one / Path(board).name)
    r = route_board(brd, nets=["A"], plan={"global": {"time_budget_s": 10}})
    assert r["clean"] is False and any("1 connection(s) are still open" in w for w in r["warnings"]), r["warnings"]
    r = route_board(board, plan={"global": {"time_budget_s": 10}})
    assert r["clean"] is True and r["routed"] == r["total"] == 2, r
    r = route_board(board, plan={"global": {"time_budget_s": 10}})
    assert r["clean"] is True and not any("DRC did not run" in w for w in r["warnings"]), r
    gnd = src.with_name(src.name + "_gnd")
    shutil.copytree(src, gnd)
    brd = str(gnd / Path(board).name)
    for i in range(4):
        B.place_footprint(brd, "Resistor_SMD:R_0805_2012Metric", f"R{10 + i}", "1k", 105 + 10 * i, 135)
    R.assign_net(brd, "GND", ["R1.1", "R3.1", "R10.1", "R11.1", "R12.1", "R13.1", "R4.2"])
    forget()
    r = route_board(brd, plan={"global": {"time_budget_s": 10}})
    assert r["clean"] is False, r
    assert any("still open" in w and "GND" in w for w in r["warnings"]), r["warnings"]


def test_the_answer_says_what_is_left():
    """_verdict's sentences on the keys the router really returns (unrouted_after, skipped, seconds)."""
    from kicad_mcp.guided_route import _verdict
    bad = _verdict({"routed": 48, "total": 48, "unrouted_after": 0, "drc": {"errors": 10}, "seconds": 307.0,
                    "warnings": []}, None)
    assert bad["clean"] is False
    assert any(w.startswith("10 DRC error(s) are left") and "repair_routing" in w for w in bad["warnings"]), bad["warnings"]
    assert any(w.startswith("took 307.0 s against time_budget_s 90") for w in bad["warnings"]), bad["warnings"]
    dry = _verdict({"routed": 2, "total": 2, "unrouted_after": 0, "drc": {"errors": 1}, "seconds": 1.0}, None, dry_run=True)
    assert any("would be left" in w for w in dry["warnings"]), dry["warnings"]
    unknown = _verdict({"routed": 2, "total": 2, "seconds": 1.0}, None)
    assert unknown["clean"] is None and "`clean` is unknown" in unknown["warnings"][0]


def test_a_net_with_a_width_rule_is_never_necked_below_it():
    """classify.widths: for a net a custom rule gives 0.3 mm, both the width and the neck (the
    narrowest a segment may fall back to at a tight pad) are 0.3; a net with no rule keeps the class
    width and may neck to it. Catches: the neck left at the Default 0.2 mm, so a track is laid, DRC
    rejects it and the net ends unrouted without a reason."""
    from kicad_mcp._copper.pcb.v2 import classify

    class _Net:
        def __init__(self, width):
            self.width, self.pads = width, []

    class _Board:
        rules = {"track_width": 0.15, "default": {"width": 0.2}}
        nets = {"RULED": _Net(0.3), "PLAIN": _Net(0.2), "WIDE_CLASS": _Net(0.5), "PWR": _Net(0.3)}
        rule_width = {"RULED": 0.3, "PWR": 0.3}
    w = classify.widths(_Board(), None, {}, {"RULED": "signal", "PLAIN": "signal", "WIDE_CLASS": "signal",
                                                "PWR": "power"})
    assert w["PWR"][0] >= 0.3 and w["PWR"][1] == 0.3, w   # a power net keeps its wider width, the neck its rule
    assert w["RULED"] == (0.3, 0.3), w
    assert w["PLAIN"] == (0.2, 0.2), w
    assert w["WIDE_CLASS"] == (0.5, 0.2), w   # a class width may still neck to the Default at a tight pad
