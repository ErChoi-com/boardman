"""No tool puts two different label names on one point.

KiCad joins nets by label name, so two names on the same point short the two nets; ERC only warns
(multiple_net_names) and the drawing shows what looks like one label. The NodeX example was saved
with 13 such pairs (EXP_PE4 on EXP_PE6, USB_DM_MCU on USB_DP_MCU, ...), from a layout version that
re-attached two port labels at the end of the same dog-leg. Every tool that draws a label refuses
with both names, or finds another point; the drawing check fails a sheet that has such a pair.
"""
from __future__ import annotations

import itertools
import random
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import schematic as SC
from kicad_mcp import sch_units_buses as SB
from kicad_mcp.project import create_project
from kicad_mcp.sch_drawing_check import check_drawing
from kicad_mcp.sch_labels import labels_sharing_a_point, refuse_label_on_label
from kicad_mcp.sync import get_netlist

_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"l{next(_n)}"), "t")["schematic"]


def _pairs(sch) -> list:
    return labels_sharing_a_point(Path(sch).read_text(encoding="utf-8"))


def test_the_detector_and_the_drawing_check_see_two_names_on_one_point(work):
    """Two labels of different names written on one point by hand (what the old layout did): the
    detector names the point and both, the drawing check fails with labels_on_one_point, and the
    netlist really has the two pins on one net. The same name twice on a point is not a clash."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1")
    SC.add_symbol(sch, "Device:R", 76.2, 50.8, ref="R2")
    s = SC.Sch(sch)
    for name, (a, b) in (("A", ((50.8, 46.99), (63.5, 46.99))), ("B", ((76.2, 46.99), (63.5, 46.99)))):
        s.insert(SC._wire([a, b]))
        s.insert(SC._label_block("global", name, 63.5, 46.99, 0))
    s.insert(SC._label_block("global", "A", 63.5, 46.99, 180))   # the same name again: no clash by itself
    s.save()
    assert _pairs(sch) == [((63.5, 46.99), ["A", "B"])]
    bad = [i["what"] for i in check_drawing(sch)["issues"] if i["kind"] == "labels_on_one_point"]
    assert len(bad) == 1 and "A, B" in bad[0], bad
    assert any({"R1.1", "R2.1"} <= set(n["pins"]) for n in get_netlist(sch)["nets"])   # the short is real


def test_refuse_names_both_labels():
    text = SC._label_block("local", "SDA", 10.16, 20.32, 0)
    refuse_label_on_label(text, "SDA", 10.16, 20.32)          # its own name: fine
    refuse_label_on_label(text, "SCL", 10.16, 22.86)          # another point: fine
    try:
        refuse_label_on_label(text, "SCL", 10.16, 20.32)
    except ValueError as e:
        assert "'SCL'" in str(e) and "'SDA'" in str(e) and "join" in str(e), e
    else:
        raise AssertionError("two names on one point were accepted")


def _gen(rng):
    """Two 8-pin headers whose pins face each other a few grid steps apart, so stubs out of facing
    pins meet when the gap is twice the stub; random pins carry global labels."""
    return {"gap": rng.choice([5.08, 7.62, 10.16]), "pins": rng.sample(range(1, 9), rng.randint(3, 6)),
            "stub": rng.choice([2.54, 5.08]), "seed": rng.random()}


def _facing(work, c):
    sch = _fresh(work)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x08", 101.6, 101.6, ref="J1")
    x1 = min(p["x_mm"] for p in SC.get_symbol_pins(sch, "J1"))                 # J1's pins leave to the left
    SC.add_symbol(sch, "Connector_Generic:Conn_01x08", 50.8, 101.6, ref="J2", rotation_deg=180)
    x2 = max(p["x_mm"] for p in SC.get_symbol_pins(sch, "J2"))                 # J2's, turned, to the right
    SC.move_schematic_symbol(sch, "J2", x1 - c["gap"] - x2, 0, relative=True)
    return sch


def test_label_tools_never_leave_two_names_on_one_point(work):
    """Over random sheets with two headers facing each other: a label on every chosen pin of both
    (label_pin, whose stubs meet in the middle when the gap is twice the stub), then add_label on a
    point picked from the labels already there, then a whole auto-layout with those labels as ports.
    Each call succeeds or refuses with a ValueError naming both labels; afterwards no point of the
    sheet carries two names and no two differently named pins share a net."""
    from kicad_mcp.sch_autoplace import auto_layout_schematic

    def run(c):
        sch = _facing(work, c)
        rng = random.Random(c["seed"])
        said = []
        for pin in c["pins"]:
            for ref in ("J1", "J2"):
                try:
                    SC.label_pin(sch, f"{ref}.{pin}", f"N_{ref}_{pin}", kind="global", stub_mm=c["stub"])
                except ValueError as e:
                    said.append(str(e))
        mid = _pairs(sch)
        text = Path(sch).read_text(encoding="utf-8")
        from kicad_mcp.sch_labels import _LABEL_AT
        found = [(m.group(2), float(m.group(3)), float(m.group(4))) for m in _LABEL_AT.finditer(text)]
        if found:
            name, x, y = rng.choice(found)
            try:
                SC.add_label(sch, "INTRUDER", x, y)
            except ValueError as e:
                said.append(str(e))
                assert "'INTRUDER'" in str(e) and repr(name) in str(e), e
            else:
                raise AssertionError(f"add_label put INTRUDER on {name} at {(x, y)}")
        try:
            auto_layout_schematic(sch, {})
        except ValueError as e:
            said.append(str(e))
        return sch, mid, said

    def holds(c, out):
        sch, mid, said = out
        assert mid == [], f"label_pin left two names on one point: {mid}"
        assert _pairs(sch) == [], _pairs(sch)
        groups = [set(n["pins"]) for n in get_netlist(sch)["nets"]]
        labelled = [f"{r}.{p}" for p in c["pins"] for r in ("J1", "J2")]
        for a, b in itertools.combinations(labelled, 2):
            assert not any({a, b} <= g for g in groups), (a, b, c, said)
        return True

    P.postcondition(run, _gen, holds, seeds=range(12))


def test_add_label_and_the_bus_label_tool_refuse_a_second_name(work):
    sch = _fresh(work)
    SC.add_label(sch, "A", 60.96, 50.8)
    for tool in (lambda: SC.add_label(sch, "B", 60.96, 50.8), lambda: SB.add_bus_label(sch, "D[0..7]", 60.96, 50.8)):
        try:
            tool()
        except ValueError as e:
            assert "'A'" in str(e) and ("'B'" in str(e) or "D[0..7]" in str(e)), e
        else:
            raise AssertionError(f"a second name on the point was accepted: {_pairs(sch)}")


def _refused(call, *names):
    try:
        call()
    except ValueError as e:
        assert all(repr(n) in str(e) for n in names) and "Nothing was written" in str(e), e
        return
    raise AssertionError("two names on one point were accepted")


def test_moving_snapping_renaming_and_fanning_out_refuse_a_new_pair(work):
    """The tools that change labels without drawing one: each refuses the edit that would make a
    point carry two names, names both, and leaves the file as it was."""
    from kicad_mcp import sch_project_more as PM

    sch = _fresh(work)
    SC.add_label(sch, "A", 60.96, 50.8)
    SC.add_label(sch, "B", 60.96, 55.88)
    before = Path(sch).read_text(encoding="utf-8")
    _refused(lambda: PM.move_label(sch, "B", 60.96, 50.8), "A", "B")
    assert Path(sch).read_text(encoding="utf-8") == before

    # two labels a hair apart, off the grid: snapping would put both on 60.96, 50.8
    sch = _fresh(work)
    s = SC.Sch(sch)
    s.insert(SC._label_block("local", "A", 60.9, 50.8, 0))
    s.insert(SC._label_block("local", "B", 61.0, 50.9, 0))
    s.save()
    before = Path(sch).read_text(encoding="utf-8")
    _refused(lambda: PM.snap_schematic_to_grid(sch), "A", "B")
    assert Path(sch).read_text(encoding="utf-8") == before

    # a fan-out whose member labels land on a label that is already there
    sch = _fresh(work)
    out = SB.add_bus_fanout(sch, "D[0..3]", 101.6, 50.8)
    assert _pairs(sch) == []
    text = Path(sch).read_text(encoding="utf-8")
    from kicad_mcp.sch_labels import _LABEL_AT
    name, x, y = next((m.group(2), float(m.group(3)), float(m.group(4))) for m in _LABEL_AT.finditer(text)
                      if m.group(2).startswith("D") and "[" not in m.group(2))
    sch2 = _fresh(work)
    SC.add_label(sch2, "OTHER", x, y)
    before = Path(sch2).read_text(encoding="utf-8")
    _refused(lambda: SB.add_bus_fanout(sch2, "D[0..3]", 101.6, 50.8), "OTHER", name)
    assert Path(sch2).read_text(encoding="utf-8") == before, out


def test_a_pair_already_on_the_sheet_can_still_be_taken_apart(work):
    """A sheet saved with two names on one point (the old NodeX sheets) stays editable: moving one
    of the two away is the repair, and it is not refused because of the pair it removes."""
    from kicad_mcp import sch_project_more as PM

    sch = _fresh(work)
    s = SC.Sch(sch)
    s.insert(SC._label_block("local", "A", 60.96, 50.8, 0))
    s.insert(SC._label_block("local", "B", 60.96, 50.8, 0))
    s.save()
    assert len(_pairs(sch)) == 1
    PM.move_label(sch, "B", 60.96, 55.88)
    assert _pairs(sch) == []


def test_label_pin_refuses_a_second_name_on_the_same_pin(work):
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1")
    SC.label_pin(sch, "R1.1", "A")
    before = Path(sch).read_text(encoding="utf-8")
    try:
        SC.label_pin(sch, "R1.1", "B")
    except ValueError as e:
        assert "'A'" in str(e) and "'B'" in str(e), e
    else:
        assert _pairs(sch) == [], "label_pin put a second name on the first one's point"
        return                                   # it found another point: also fine
    assert Path(sch).read_text(encoding="utf-8") == before


def test_renaming_on_a_sheet_that_has_a_pair_is_not_refused_for_it(work):
    """rename_net cannot make a new point with two names, so a pair that is already there must not
    stop it; a third name moved onto that point is still refused."""
    from kicad_mcp import sch_project_more as PM

    sch = _fresh(work)
    s = SC.Sch(sch)
    for n in ("A", "B"):
        s.insert(SC._label_block("local", n, 60.96, 50.8, 0))
    s.insert(SC._label_block("local", "C", 60.96, 55.88, 0))
    s.save()
    PM.rename_net(sch, "A", "A2")
    assert _pairs(sch) == [((60.96, 50.8), ["A2", "B"])]
    _refused(lambda: PM.move_label(sch, "C", 60.96, 50.8), "C")


def test_snapping_a_sheet_whose_pair_is_off_the_grid_is_not_refused(work):
    """Two names already on one point a hair off the grid snap together to the grid point: no new
    pair, so the snap goes through (the pair stays, and stays reported)."""
    from kicad_mcp import sch_project_more as PM

    sch = _fresh(work)
    s = SC.Sch(sch)
    for n in ("A", "B"):
        s.insert(SC._label_block("local", n, 60.9, 50.8, 0))
    s.save()
    PM.snap_schematic_to_grid(sch)
    assert _pairs(sch) == [((60.96, 50.8), ["A", "B"])]


def test_new_pairs_lets_a_pair_move_or_shrink_and_nothing_else():
    from kicad_mcp.sch_labels import new_pairs

    def sheet(*labels):
        return "".join(SC._label_block("local", n, x, y, 0) for n, x, y in labels)

    three = sheet(("A", 10.16, 10.16), ("B", 10.16, 10.16), ("C", 10.16, 10.16))
    assert new_pairs(three, sheet(("A", 20.32, 10.16), ("B", 20.32, 10.16), ("C", 30.48, 10.16))) == []   # C left
    assert new_pairs(three, sheet(("A", 20.32, 10.16), ("B", 20.32, 10.16), ("C", 20.32, 10.16))) == []   # moved
    got = new_pairs(sheet(("A", 10.16, 10.16), ("B", 10.16, 10.16), ("C", 30.48, 10.16)),
                    sheet(("A", 10.16, 10.16), ("B", 20.32, 10.16), ("C", 20.32, 10.16)))                 # B to C
    assert got == [((20.32, 10.16), ["B", "C"])], got
    one = sheet(("A", 10.16, 10.16), ("B", 10.16, 10.16))
    assert len(new_pairs(one, one + sheet(("A", 40.64, 10.16), ("B", 40.64, 10.16)))) == 1                # a second copy


def test_two_sets_changing_places_are_not_new_and_a_rename_never_leaves_a_new_pair(work):
    from kicad_mcp import sch_project_more as PM
    from kicad_mcp.sch_labels import new_pairs

    def sheet(*labels):
        return "".join(SC._label_block("local", n, x, y, 0) for n, x, y in labels)

    p, q = (10.16, 10.16), (20.32, 10.16)
    before = sheet(*[(n, *p) for n in "ABC"], *[(n, *q) for n in "AB"])
    after = sheet(*[(n, *q) for n in "ABC"], *[(n, *p) for n in "AB"])
    assert new_pairs(before, after) == []

    # a local and a global label of one text on one point are one name; renamed, either both follow
    # or the rename is refused: it must not leave A2 and A on the point without a word
    sch = _fresh(work)
    s = SC.Sch(sch)
    s.insert(SC._label_block("local", "A", 60.96, 50.8, 0))
    s.insert(SC._label_block("global", "A", 60.96, 50.8, 0))
    s.save()
    assert _pairs(sch) == []
    before = Path(sch).read_text(encoding="utf-8")
    try:
        PM.rename_net(sch, "A", "A2")
    except ValueError as e:
        assert "'A'" in str(e) and "'A2'" in str(e) and Path(sch).read_text(encoding="utf-8") == before, e
    else:
        assert _pairs(sch) == [], _pairs(sch)
