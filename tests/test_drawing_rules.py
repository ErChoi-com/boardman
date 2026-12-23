"""The drawing rules' table: every finding belongs to one rule, every switch really switches, and
what must always hold has no switch."""
from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp import drawing_rules as DR
from kicad_mcp import sch_drawing_check as D
from kicad_mcp import schematic as SC
from kicad_mcp import style
from kicad_mcp.project import create_project
from kicad_mcp.sync import get_netlist

_n = itertools.count()
ALWAYS = {"no_overlap", "connections_shown_true"}


def _fresh(work):
    return create_project(str(work / f"r{next(_n)}"), "t")["schematic"]


def test_every_finding_of_the_check_belongs_to_exactly_one_rule():
    """The kinds the check can add, read from its source, against the table: none without a rule,
    none in two, none in the table that the check never adds."""
    src = Path(D.__file__).read_text(encoding="utf-8")
    added = set(re.findall(r'add\("([a-z_]+)"', src))
    listed = [k for r in DR.RULES for k in r.kinds]
    assert len(listed) == len(set(listed)), sorted(k for k in listed if listed.count(k) > 1)
    assert added == set(listed), (sorted(added - set(listed)), sorted(set(listed) - added))


def test_what_always_holds_has_no_switch_and_the_rest_has_one():
    assert {r.name for r in DR.RULES if not r.switch} == ALWAYS
    for r in DR.RULES:
        if r.switch:
            assert style.FIELDS[r.name][:2] == (True, "switch"), r.name
            for n in r.numbers:
                assert n in style.FIELDS and style.FIELDS[n][1] != "switch", (r.name, n)
        else:
            assert r.name not in style.FIELDS
    # a connection hidden or changed, and any overlap, cannot be given a switch by a typo either
    for name in ALWAYS | {"labels_on_one_point", "text_overlap", "nonsense"}:
        with pytest.raises(ValueError, match="unknown style setting"):
            style._check(name, False)
    with pytest.raises(ValueError, match="true or false"):
        style._check("spacing", "off")


def test_each_switch_takes_its_findings_out_of_the_verdict_and_says_so(work, monkeypatch):
    """One made-up finding of every kind on a sheet. With every rule on all of them fail the sheet.
    Each switch off by itself removes exactly its rule's kinds from the issues and lists the rule
    under "off" with how many findings were not judged; all off leaves exactly the kinds that
    always hold, and the sheet still fails on those."""
    sch = _fresh(work)
    kinds = [k for r in DR.RULES for k in r.kinds]
    monkeypatch.setattr(D, "_sheet", lambda path, *a, **k: [{"kind": kd, "sheet": path.name, "what": "x"} for kd in kinds])

    told = lambda out: {i["kind"] for i in out["issues"] + out["hints"]}      # noqa: E731
    out = D.check_drawing(sch)
    assert told(out) == set(kinds) and out["off"] == [] and not out["passed"]
    # a hint is told but is no failure: it is never among the issues
    assert {i["kind"] for i in out["hints"]} == set(D.HINTS) and not {i["kind"] for i in out["issues"]} & D.HINTS
    for name in DR.SWITCHES:
        style.set_schematic_style(sch, {n: None for n in DR.SWITCHES})
        style.set_schematic_style(sch, {name: False})
        out = D.check_drawing(sch)
        mine = set(DR.BY_NAME[name].kinds)
        assert told(out) == set(kinds) - mine, name
        assert [(o["rule"], o["findings_not_judged"]) for o in out["off"]] == [(name, len(mine))], out["off"]
        assert "off by your settings" in out["off"][0]["why"] and not out["passed"]
    style.set_schematic_style(sch, {n: False for n in DR.SWITCHES})
    out = D.check_drawing(sch)
    assert told(out) == {k for n in ALWAYS for k in DR.BY_NAME[n].kinds} and out["hints"] == []
    assert [o["rule"] for o in out["off"]] == list(DR.SWITCHES) and not out["passed"]
    got = style.get_schematic_style(sch)
    assert got["off"] == list(DR.SWITCHES) and [r["rule"] for r in got["rules"]] == [r.name for r in DR.RULES]


def _bad_sheet(work):
    """A resistor chain with a second resistor parked away on a label (stands alone), a sideways
    ground, and two bodies a hair apart."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:LED", 101.6, 76.2, ref="D1")
    SC.add_symbol(sch, "Device:R", 152.4, 101.6, ref="R1")
    a = next(p for p in SC.get_symbol_pins(sch, "D1") if p["pin"] == "D1.1")
    SC.label_pin(sch, "D1.1", "LED_K")
    SC.label_pin(sch, "R1.1", "LED_K")
    SC.add_symbol(sch, "Device:R", 60.96, 101.6, ref="R2")
    SC.add_symbol(sch, "Device:R", 63.5, 101.6, ref="R3")           # 0.5 mm from R2's body
    SC.add_symbol(sch, "power:GND", 121.92, 127.0, ref="#PWR01", rotation_deg=90)
    assert a
    return sch


def test_real_findings_follow_their_switches_and_the_nets_never_change(work):
    """On a real sheet: stands_alone, too_close and power_sideways are found; each goes when its
    rule is switched off and comes back when it is on again; the netlist is the same throughout."""
    sch = _bad_sheet(work)
    nets = lambda: sorted(sorted(n["pins"]) for n in get_netlist(sch)["nets"])   # noqa: E731
    before = nets()
    kinds = lambda: {i["kind"] for k in ("issues", "hints") for i in D.check_drawing(sch)[k]}   # noqa: E731
    assert {"stands_alone", "too_close", "power_sideways"} <= kinds(), kinds()
    for rule, kind in (("parts_with_their_circuit", "stands_alone"), ("spacing", "too_close"),
                       ("ground_points_down", "power_sideways")):
        style.set_schematic_style(sch, {rule: False})
        assert kind not in kinds(), rule
        style.set_schematic_style(sch, {rule: None})
        assert kind in kinds(), rule
    assert nets() == before


def test_a_part_wired_to_its_circuit_does_not_stand_alone(work):
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:LED", 101.6, 76.2, ref="D1")
    SC.add_symbol(sch, "Device:R", 101.6, 96.52, ref="R1")
    d = {p["pin"]: p for p in SC.get_symbol_pins(sch, "D1")}
    r = {p["pin"]: p for p in SC.get_symbol_pins(sch, "R1")}
    lo = max(d.values(), key=lambda p: p["y_mm"] if abs(p["x_mm"] - 101.6) < 0.01 else p["x_mm"])
    SC.add_wire(sch, [[lo["x_mm"], lo["y_mm"]], [lo["x_mm"], r["R1.1"]["y_mm"]], [r["R1.1"]["x_mm"], r["R1.1"]["y_mm"]]])
    assert D.check_drawing(sch)["hints"] == []


def test_a_part_standing_alone_is_a_hint_and_fails_nothing(work):
    """An LED's resistor parked on a label: told as a hint that names the part it belongs to, and
    the sheet does not fail for it."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:LED", 101.6, 76.2, ref="D1")
    SC.add_symbol(sch, "Device:R", 152.4, 101.6, ref="R1")
    SC.label_pin(sch, "D1.1", "LED_K")
    SC.label_pin(sch, "R1.1", "LED_K")
    out = D.check_drawing(sch)
    alone = [i for i in out["hints"] if i["kind"] == "stands_alone"]
    assert len(alone) == 2 and all(i["what"].startswith("hint:") for i in alone), out["hints"]
    assert "D1" in alone[1]["what"] and not [i for i in out["issues"] if i["kind"] == "stands_alone"]


def test_check_board_says_which_drawing_rules_were_off(work):
    """A rule switched off is not judged, and check_board's drawing section says which: it is then
    partly checked, not a clean pass, and the finding the rule would have made is not a failure."""
    from kicad_mcp.design_check import _SECTIONS, check_board
    sch = _bad_sheet(work)
    others = [n for n in _SECTIONS if n != "drawing"]
    on = check_board(sch, skip=others)["sections"]["drawing"]
    assert any(f.startswith("power_sideways") for f in on["failures"]), on
    assert any(w.startswith("stands_alone: hint") for w in on["warnings"]), on["warnings"]
    style.set_schematic_style(sch, {"ground_points_down": False})
    off = check_board(sch, skip=others)["sections"]["drawing"]
    assert not any(f.startswith("power_sideways") for f in off["failures"]), off
    assert "ground_points_down" in str(off) and "off by your settings" in str(off), off
    style.set_schematic_style(sch, {"spacing": False, "parts_with_their_circuit": False})
    rest = check_board(sch, skip=others)["sections"]["drawing"]
    # what is left fails for what always holds (parts on each other, a part with nothing wired), never for the off rules
    assert not [f for f in rest["failures"] if f.split(":")[0] in ("too_close", "text_too_close", "power_sideways")], rest
    assert rest["status"] != "passed" and str(rest).count("not judged") >= 2 and rest["warnings"] == [], rest
