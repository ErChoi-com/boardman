"""No write of a schematic adds a point with two label names, whichever tool does it; a pair that is
there already stays editable.

KiCad joins the two nets and ERC only warns. The NodeX example was saved with 13 such pairs. Guards in
the tools missed the ones that drag a label along or write two sheets, so the write itself compares.
"""
from __future__ import annotations

from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import hierarchy as HY, sch_project_more as PM, sch_units_buses as SB, schematic as SC, storage
from kicad_mcp.sch_labels import labels_sharing_a_point


def _pairs(sch) -> list:
    return labels_sharing_a_point(Path(sch).read_text(encoding="utf-8"))


def _put(sch, *labels, kind="local"):
    """Labels as another program would have saved them: not checked."""
    s = SC.Sch(sch)
    for name, x, y in labels:
        s.insert(SC._label_block(kind, name, x, y, 0))
    Path(sch).write_text(s.text, encoding="utf-8")


def _refused(call, folder, *names):
    before = {p: p.read_bytes() for p in Path(folder).rglob("*.kicad_*")}
    try:
        out = call()
    except ValueError as e:
        assert all(repr(n) in str(e) for n in names), e
    else:
        raise AssertionError(f"two names on one point were written: {out}")
    assert {p: p.read_bytes() for p in Path(folder).rglob("*.kicad_*")} == before


def test_every_way_to_a_new_pair_is_refused(project, work):
    """Fails if a tool writes a second name onto a label's point, does not name both, or changes a file."""
    sch = project["schematic"]
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1", value="1k", footprint="x")
    at = SC.label_pin(sch, "R1.1", "A")["label_at"]
    _put(sch, ("B", at[0] + 12.7, at[1]), ("C", 101.6, 101.6), ("D", 101.9, 101.6))
    _refused(lambda: SC.move_schematic_symbol(sch, "R1", 12.7, 0, relative=True), work, "A", "B")
    _refused(lambda: PM.move_label(sch, "B", *at), work, "A", "B")
    _refused(lambda: PM.snap_schematic_to_grid(sch), work, "C", "D")
    _refused(lambda: SC.add_label(sch, "E", 101.6, 101.6), work, "C", "E")
    SB.add_bus_fanout(sch, "Q[0..3]", 152.4, 50.8)
    q = next(l for l in PM._blocks(Path(sch).read_text(encoding="utf-8"), ("label",)) if l[3][1] == "Q2")
    x, y = (float(v) for v in SC.S.first(q[3], "at")[1:3])
    HY.add_sheet(sch, "Sub", file="sub.kicad_sch")
    sub = str(work / "sub.kicad_sch")
    _put(sub, ("OTHER", x, y))
    _refused(lambda: SB.add_bus_fanout(sub, "Q[0..3]", 152.4, 50.8), work, "Q2", "OTHER")


def test_renaming_a_net_renames_every_sheet_or_none(project, work):
    """The sub-sheet has a global and a local X on one point: renaming the global one makes two names.
    Fails if the first sheet keeps the new name when the second is refused."""
    sch = project["schematic"]
    HY.add_sheet(sch, "Sub", file="sub.kicad_sch")
    _put(sch, ("X", 50.8, 50.8), kind="global")
    _put(work / "sub.kicad_sch", ("X", 50.8, 50.8), kind="global")
    _put(work / "sub.kicad_sch", ("X", 50.8, 50.8))
    _refused(lambda: PM.rename_net(sch, "X", "Y"), work, "X", "Y")


def test_a_sheet_pin_and_its_label_are_one_step(project, work, monkeypatch):
    """Fails if a sheet pin's label goes onto something in the sub-sheet, or if the parent keeps the pin when
    the label is refused."""
    sch = project["schematic"]
    HY.add_sheet(sch, "Sub", file="sub.kicad_sch")
    sub = work / "sub.kicad_sch"
    _put(sub, ("LOW", 25.4, 30.48), kind="hierarchical")        # one label, not at the first place
    _put(sub, ("NET", 25.4, 40.64))
    SC.add_wire(str(sub), [[25.4, 35.56], [50.8, 35.56]])
    at = [HY.add_sheet_pin(sch, "Sub", n)["child_label_at"] for n in ("P1", "P2", "P3")]
    assert at == [[25.4, 25.4], [25.4, 45.72], [25.4, 50.8]], at
    where = {t[1]: [float(v) for v in SC.S.first(t, "at")[1:3]]
             for _, _, _, t in PM._blocks(sub.read_text(encoding="utf-8"), ("hierarchical_label",))}
    assert [where[n] for n in ("P1", "P2", "P3")] == at and _pairs(sub) == []

    def onto_net(s, *a, **kw):
        return 25.4, 40.64, []
    monkeypatch.setattr(SC, "_label_spot", onto_net)
    monkeypatch.setattr(HY.itertools, "count", lambda: [3])
    _refused(lambda: HY.add_sheet_pin(sch, "Sub", "P4"), work, "NET", "P4")


def test_only_the_final_state_counts(project, work):
    """Fails if swapping two labels in one transaction is refused for the step in between, or if a pair
    made inside one gets through at its end, or in a dry run."""
    sch = project["schematic"]
    _put(sch, ("A", 50.8, 50.8), ("B", 50.8, 63.5))
    with storage.transaction():
        PM.move_label(sch, "A", 50.8, 63.5)
        assert len(_pairs(sch)) == 1
        PM.move_label(sch, "B", 50.8, 50.8)
    assert _pairs(sch) == []

    def pair(dry_run=False):
        with storage.transaction(dry_run=dry_run):
            with storage.transaction():
                PM.move_label(sch, "A", 50.8, 50.8)
            SC.add_junction(sch, 101.6, 101.6)
    _refused(pair, work, "A", "B")
    _refused(lambda: pair(True), work, "A", "B")


def test_a_pair_that_is_there_stays_editable(project):
    """Fails if any edit of a sheet with a pair is refused because of it, the repair included, or if a third
    name may join it."""
    sch = project["schematic"]
    _put(sch, ("A", 50.8, 50.8), ("B", 50.8, 50.8), ("C", 50.8, 63.5))
    SC.add_symbol(sch, "Device:R", 101.6, 50.8, ref="R1", value="1k", footprint="x")
    PM.rename_net(sch, "A", "A2")
    assert _pairs(sch) == [((50.8, 50.8), ["A2", "B"])]
    _refused(lambda: PM.move_label(sch, "C", 50.8, 50.8), Path(sch).parent, "A2", "B", "C")
    PM.move_label(sch, "B", 50.8, 76.2)
    assert _pairs(sch) == []
