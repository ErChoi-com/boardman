"""Schematic side of the candidate search: each term counts what it names, and explore_schematic only
writes a layout that keeps every hard limit and scores better than the sheet as it is.

Why: a term blind to its rule lets the search keep a messy sheet while reporting it as checked, and a
search that writes a worse sheet undoes the user's own drawing. The schematic side is kept light (clean
labels, spacing, no crossings), so the tests cover what makes a sheet readable.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py), reusing
test_drawing_conventions' sheets and the planted mistakes it already checks by hand.
"""
from __future__ import annotations

import re
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
import test_drawing_conventions as TD
from kicad_mcp.explore import explore_core as E
from kicad_mcp.explore import explore_sch as XS
from kicad_mcp.sch import sch_drawing_check as DR
from kicad_mcp.sch import schematic as SC
from kicad_mcp.kicad import sexpr as S

ALLOWED = (ValueError, TypeError, FileNotFoundError)


def _counts(sch, cons=None):
    return XS.measure(str(sch), cons or E.load(str(sch), "schematic"))


def _hand_length(sch):
    total = 0.0
    for w in S.find(SC.Sch(sch).tree, "wire"):
        pts = [(float(p[1]), float(p[2])) for p in S.find(S.first(w, "pts"), "xy")]
        total += sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in zip(pts, pts[1:]))
    return round(total, 1)


def test_a_crossing_and_an_overlap_are_counted_once_each(work):
    """Mistake caught: a crossing or a text on text the search doesn't see (it would keep the messy sheet),
    or the count not matching check_drawing's own (the search would chase something else)."""
    gen = TD._cross_case(work)

    def check(x):
        before = _counts(x["sch"])
        assert before["wire_crossings"] == 0 and before["text_overlap"] == 0, before
        assert before["wire_length"] == _hand_length(x["sch"]) and before["bends"] == 0, before
        TD._cross_it(x)
        after = _counts(x["sch"])
        assert after["wire_crossings"] == 1, after
        assert after["wire_length"] == _hand_length(x["sch"]), after
        TD._move_field_onto(x["sch"], "R3", "Value", "R4", "Reference")
        assert _counts(x["sch"])["text_overlap"] == len(TD._kinds(x["sch"], "text_overlap")) > 0

    P.for_all(gen, check, seeds=range(2))


def test_a_zero_length_wire_adds_no_length_or_bend(work):
    """Mistake caught: a stray zero-length wire (KiCad leaves them after drags) counted as a bend or as
    length, so a sheet scores worse than it looks."""
    x = TD._cross_case(work)(__import__("random").Random(5))
    before = _counts(x["sch"])
    s = SC.Sch(x["sch"])
    p = SC._pin_xy(s, x["left"])
    s.insert(SC._wire([(p["x_mm"], p["y_mm"]), (p["x_mm"], p["y_mm"])]))
    s.save()
    after = _counts(x["sch"])
    assert (after["wire_length"], after["bends"]) == (before["wire_length"], before["bends"]), (before, after)


def test_each_local_label_counts_one(work):
    """Mistake caught: labels not counted (or global labels counted as local), so a layout that swaps wires
    for label jumps looks free."""
    x = TD._cross_case(work)(__import__("random").Random(6))
    before = _counts(x["sch"])["labels"]
    p = SC._pin_xy(SC.Sch(x["sch"]), x["left"])
    SC.add_label(x["sch"], "MID", p["x_mm"], p["y_mm"])
    SC.add_label(x["sch"], "MID", p["x_mm"] + 2.54, p["y_mm"])
    assert _counts(x["sch"])["labels"] == before + 2


def test_groups_spread_follows_the_parameter(work):
    """Mistake caught: params.groups ignored (a function block spread over the sheet scores the same)."""
    x = TD._cross_case(work)(__import__("random").Random(0))
    s = SC.Sch(x["sch"])
    pos = {SC._prop(t, "Reference"): (float(S.first(t, "at")[1]), float(S.first(t, "at")[2]))
           for _, _, t in s.placed()}
    xs, ys = [pos[r][0] for r in ("R1", "R2")], [pos[r][1] for r in ("R1", "R2")]
    cons = E.load(x["sch"], "schematic", {"params": {"groups": {"pair": ["R1", "R2"]}}})
    assert _counts(x["sch"], cons)["group_spread"] == round(max(xs) - min(xs) + max(ys) - min(ys), 1)
    assert _counts(x["sch"])["group_spread"] == 0


def test_decap_distance_follows_the_parameter(work):
    """Mistake caught: params.decap_max_mm ignored (a project that wants caps hugging the pin can't ask)."""
    c = TD._gen(__import__("random").Random(0))
    sch = TD._sheet(work, c)
    assert _counts(sch)["cap_far_from_pin"] == 0
    tight = E.load(sch, "schematic", {"params": {"decap_max_mm": 1.0}})
    assert _counts(sch, tight)["cap_far_from_pin"] == 1


def test_every_drawing_rule_is_a_term(work):
    """Mistake caught: a rule added to the drawing check that the search doesn't know. power_entry_late was one: a
    sheet that broke it couldn't be scored at all (KeyError, seen on examples/NodeX-F407)."""
    rules = set(re.findall(r"^- (\w+) ", DR.__doc__, re.M))
    assert rules >= set(re.findall(r'\badd\("(\w+)"', Path(DR.__file__).read_text(encoding="utf-8")))
    assert "wires_cross" in rules and rules == set(XS.CHECK_KINDS)
    late = TD._entry_case(work, 203.2, 50.8)
    assert _counts(late)["power_entry_late"] == 1
    assert _counts(TD._entry_case(work, 50.8, 203.2))["power_entry_late"] == 0


def test_explore_writes_only_a_cleaner_sheet(work):
    """Mistake caught: a candidate written that breaks a hard limit or is no better, the file changed without
    apply, no checkpoint before writing, or a cleaner candidate found but not written."""
    x = TD._cross_case(work)(__import__("random").Random(1))
    TD._cross_it(x)
    TD._move_field_onto(x["sch"], "R3", "Value", "R4", "Reference")
    sch = Path(x["sch"])
    text = sch.read_text(encoding="utf-8")
    cur = E.score(_counts(sch), E.load(str(sch), "schematic"))["total"]
    dry = XS.explore_schematic(str(sch), candidates=2, out_dir=str(work / "dry"))
    assert sch.read_text(encoding="utf-8") == text and dry["written"] is False
    assert [c["name"] for c in dry["candidates"]] and len(dry["candidates"]) == 2
    assert dry["current"]["score"] == cur and dry["better_than_current"], dry   # tidy clears the overlap
    assert "netlist_changed" in E.load(str(sch), "schematic")["hard"]
    for c in dry["candidates"]:   # tidying only moves things: every net stays as it was
        assert "error" in c or "netlist_changed" not in c["hard_failures"], c
    r = XS.explore_schematic(str(sch), candidates=2, apply=True, out_dir=str(work / "wet"))
    assert r["written"] and r["checkpoint"] and not r["best"]["hard_failures"], r
    assert r["best"]["score"] == dry["best"]["score"] < cur
    assert E.score(_counts(sch), E.load(str(sch), "schematic"))["total"] == r["best"]["score"]
    after = sch.read_text(encoding="utf-8")
    again = XS.explore_schematic(str(sch), candidates=2, apply=True, out_dir=str(work / "again"))
    assert not again["written"] and sch.read_text(encoding="utf-8") == after, again   # nothing better left


def test_netlist_changed_counts_split_and_joined_nets(work):
    """Mistake caught: a layout that cuts a net in two, or wires two nets together, scored as clean (it
    would be written over a sheet that worked)."""
    x = TD._cross_case(work)(__import__("random").Random(4))
    TD._cross_it(x)
    sch = x["sch"]
    nets = XS.connectivity(sch)
    assert len(nets) == 2 and XS.netlist_changed(sch, nets) == 0, nets
    alone = [p for p in ("R1.1", "R1.2", "R3.1", "R3.2") if not any(p in n for n in nets)]
    assert XS.netlist_changed(sch, nets + [alone[:2]]) == 1          # two unwired pins expected together
    assert XS.netlist_changed(sch, [nets[0] + [alone[0]], nets[1]]) == 1   # a pin left off a net
    a = TD.SC._pin_xy(TD.SC.Sch(sch), x["left"])
    b = TD.SC._pin_xy(TD.SC.Sch(sch), x["bad"])
    TD.SC.add_wire(sch, [[a["x_mm"], a["y_mm"]], [a["x_mm"], b["y_mm"]], [b["x_mm"], b["y_mm"]]])
    assert len(XS.connectivity(sch)) == 1 and XS.netlist_changed(sch, nets) == 1   # the two nets joined
    c = TD.SC._pin_xy(TD.SC.Sch(sch), alone[0])
    TD.SC.add_wire(sch, [[a["x_mm"], a["y_mm"]], [c["x_mm"], a["y_mm"]], [c["x_mm"], c["y_mm"]]])
    joined = XS.connectivity(sch)[0]
    assert alone[0] in joined and XS.netlist_changed(sch, [joined]) == 0
    assert XS.netlist_changed(sch, [[p for p in joined if p != alone[0]]]) == 1   # joined to a free pin
    assert XS.netlist_changed(sch, [joined, ["R9.1", "R9.2"]]) == 1   # an expected net whose pins aren't there
    assert XS.netlist_changed(sch, []) == 1      # pins no net expects, wired to each other


def test_explore_with_nets_lays_the_sheet_out(work):
    """Mistake caught: the auto-layout generator not run, its candidates not scored, or a layout that
    doesn't make the nets asked for not caught."""
    x = TD._cross_case(work)(__import__("random").Random(2))
    r = XS.explore_schematic(x["sch"], nets={"MID": ["R1.2", "R2.1"], "UPDN": ["R3.1", "R4.2"]}, candidates=2,
                             out_dir=str(work / "al"))
    assert r["generator"] == "auto_layout" and len(r["candidates"]) == 2, r
    ok = [c for c in r["candidates"] if "error" not in c]
    assert ok and all("netlist_changed" not in c["hard_failures"] for c in ok), r["candidates"]
    assert r["current"]["terms"]["netlist_changed"]["count"] > 0   # the sheet as it is lacks UPDN


def test_nets_drawn_on_the_sheet_but_not_named_are_kept(work):
    """Mistake caught (auditor): auto-layout given only some of the nets, so nets already drawn on the sheet
    but not named in the call are dropped and the result written; or, when the call also asks for a net the
    sheet lacks (so the sheet as it is already scores a netlist change), a candidate that makes the new net
    but drops a drawn one counted as no worse and written. With every net named, a candidate that keeps them
    all (and makes the new one) is written."""
    new = {"NEW": ["R1.1", "R2.2"]}
    for i, (with_other, extra) in enumerate(((False, {}), (True, {}), (False, new), (True, new))):
        x = TD._cross_case(work)(__import__("random").Random(7))
        TD._cross_it(x)
        drawn = XS.connectivity(x["sch"])
        assert len(drawn) == 2
        mid = next(n for n in drawn if "R1.2" in n or "R1.1" in n)
        other = next(n for n in drawn if n is not mid)
        nets = {"MID": mid, **({"OTHER": other} if with_other else {}), **extra}
        r = XS.explore_schematic(x["sch"], nets=nets, candidates=3, apply=True, out_dir=str(work / f"kept{i}"))
        ok = [c for c in r["candidates"] if "error" not in c]
        assert ok, r["candidates"]
        kept = []
        for c in ok:
            got = XS.connectivity(c["sch"])
            keeps = all(any(set(n) <= set(g) for g in got) for n in [mid, other, *extra.values()])
            kept.append(keeps)
            assert ("netlist_changed" in c["worse_than_current"]) == (not keeps), (c["name"], got)
        assert any(kept) == with_other, (i, kept)
        after = XS.connectivity(x["sch"])
        assert any(set(other) <= set(g) for g in after), after          # never written without it
        assert r["written"] == any(not c["worse_than_current"] and c["score"] < r["current"]["score"] for c in ok)
        assert r["written"] == with_other, (i, r["current"], [(c["name"], c["score"]) for c in ok])


def test_a_rail_named_here_is_the_same_rail_on_other_sheets(work):
    """Mistake caught (benchmark): a rail given to auto-layout was expected to stay a net of this sheet's pins
    alone, so tying them to the rail, which joins the rail's pins on every other sheet, read as a netlist
    change and every candidate on a real multi-sheet board was rejected."""
    from kicad_mcp.sch import hierarchy as H
    x = TD._cross_case(work)(__import__("random").Random(5))
    sch = x["sch"]
    sub = H.add_sheet(sch, "sub", x_mm=30.48, y_mm=30.48, file="sub.kicad_sch")
    sub = str(Path(sch).parent / "sub.kicad_sch")
    SC.add_symbol(sub, "Device:R", 101.6, 101.6, ref="R9", value="1k")
    SC.connect_power(sub, "R9.2", "GND")
    drawn = XS.connectivity(sch)
    nets = {f"N{k}": n for k, n in enumerate(drawn)}
    r = XS.explore_schematic(sch, nets=nets, power={"GND": ["R3.1", "R4.2"]}, candidates=2,
                             out_dir=str(work / "rail"))
    ok = [c for c in r["candidates"] if "error" not in c]
    assert ok and r["current"]["terms"]["netlist_changed"]["count"] > 0, r["current"]   # the sheet lacks the rail
    for c in ok:
        gnd = next(g for g in XS.connectivity(c["sch"]) if "R9.2" in g)
        assert {"R3.1", "R4.2"} <= set(gnd), gnd
        assert "netlist_changed" not in c["hard_failures"] + c["worse_than_current"], c
    H.add_sheet(sch, "sub2", x_mm=76.2, y_mm=30.48, file="sub.kicad_sch")   # the same sheet twice: refused
    try:
        XS.explore_schematic(sub, nets={}, out_dir=str(work / "twice"))
    except ValueError as e:
        assert "more than once" in str(e)
    else:
        raise AssertionError("auto-layout of a sheet placed twice was accepted")
    assert XS.explore_schematic(sub, candidates=1, out_dir=str(work / "tidy"))["candidates"]   # tidy still runs


def test_the_netlist_cache_follows_the_sheets_in_use(work):
    """Mistake caught (review): the project netlist was cached on every .kicad_sch under the folder, so the
    search's own candidate copies kept throwing it away, while a sheet in a sub-folder is part of the key."""
    import os
    from kicad_mcp.sch import netlist as NL
    from kicad_mcp.sch import hierarchy as H
    sch = TD._cross_case(work)(__import__("random").Random(5))["sch"]
    (Path(sch).parent / "parts").mkdir()
    H.add_sheet(sch, "sub", x_mm=30.48, y_mm=30.48, file="parts/sub.kicad_sch")
    sub = str(Path(sch).parent / "parts" / "sub.kicad_sch")
    SC.add_symbol(sub, "Device:R", 101.6, 101.6, ref="R9", value="1k")
    first = NL.parts_and_nets(sch)
    key = NL._CACHE["_by_name"]
    stray = Path(sch).parent / "explore" / "c1.kicad_sch"
    stray.parent.mkdir()
    stray.write_text(Path(sub).read_text(encoding="utf-8"), encoding="utf-8")
    again = NL.parts_and_nets(sch)                               # a copy outside the hierarchy changes nothing:
    assert NL._CACHE["_by_name"] is key and again == first   # the same cached netlist, handed out as a copy
    SC.connect_power(sub, "R9.2", "GND")
    st = os.stat(sub)
    os.utime(sub, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    nets = NL.parts_and_nets(sch)[1]
    assert nets is not first[1] and any(r == "R9" and q == "2" for r, q, _ in nets["GND"]), nets.get("GND")


def test_hostile_arguments_are_refused(work):
    sch = TD._cross_case(work)(__import__("random").Random(3))["sch"]
    assert {"floating_cap", "unwired_part", "netlist_changed"} <= set(E.load(sch, "schematic")["hard"])
    n_tidy, n_auto = len(E.variants("schematic", "tidy")), len(E.variants("schematic", "auto_layout"))
    assert (n_tidy, n_auto) == (2, 7)
    for kw in ({"candidates": 0}, {"candidates": n_tidy + 1}, {"candidates": True},
               {"candidates": n_auto + 1, "nets": {"MID": ["R1.2", "R2.1"]}}, {"workers": -1}, {"apply": "yes"},
               {"nets": ["R1.1"]}, {"constraints": {"weights": {"nope": 1}}}):
        try:
            XS.explore_schematic(sch, **kw)
        except ALLOWED:
            continue
        raise AssertionError(f"accepted {kw}")
    assert len(XS.explore_schematic(sch, out_dir=str(work / "dflt"))["candidates"]) == n_tidy   # the default: all
    for bad in (str(Path(sch).with_suffix(".kicad_pcb")), str(work / "none.kicad_sch")):
        try:
            XS.explore_schematic(bad)
        except ALLOWED:
            continue
        raise AssertionError(f"accepted {bad}")
