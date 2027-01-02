"""finish_board takes a board straight from its netlist to one with nothing open and no DRC error, in one call, and
never touches what the user has already decided or, when it fails, anything at all.

Why: that took about ten calls (rules, outline, placement, pour, routing, repair, labels, DRC, checks, package), each
with a choice a newcomer can't make, and one placement in two of a 46-part board could not be fully routed. These tests
fail if a set outline, net class, placement or locked part is overruled, if the try kept isn't the best one, if a board
is called ok with something left, or if a run that breaks leaves the project changed.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pcbnew

import pytest

from kicad_mcp.explore import finish as F
from kicad_mcp.app import forget, load, mm
from kicad_mcp.pcb.board import set_board_outline
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.design.netlist_design import design_from_netlist
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sch.sch_project_more import set_symbol_flags

NET = """U1 Regulator_Linear:AMS1117-3.3 AMS1117-3.3
J1 Connector_USB:PLACEHOLDER USB-C Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12
C1-C2 C 10u 0805
R1-R2 R 5.1k 0603
R3 R 1k 0603
D1 LED red 0603
VBUS: J1.VBUS U1.VI C1.1
+3V3: U1.VO C2.1 R3.1
LED: R3.2 D1.A
GND: J1.GND J1.SHIELD U1.GND C1.2 C2.2 R1.2 R2.2 D1.K
CC1: J1.CC1 R1.1
CC2: J1.CC2 R2.1
NC: J1.*
""".replace("Connector_USB:PLACEHOLDER", "Connector:USB_C_Receptacle_USB2.0_16P")

OPT = F._options(None)


def _new(work, name="b") -> Path:
    design_from_netlist(str(work / name), name, NET)
    return work / name / f"{name}.kicad_pcb"


def _files(pcb: Path) -> dict:
    return {f.name: f.read_bytes() for f in pcb.parent.iterdir() if f.suffix in (".kicad_pcb", ".kicad_pro", ".kicad_sch")}


def test_a_new_board_is_finished_and_its_answer_is_true(work):
    """KiCad's own DRC agrees with ok; both pours are there, the socket's mouth is on the edge with no silk past it, the
    socket's pins 0.5 mm apart got a class of 3/8 of that, and the checkpoint holds the board as it was."""
    from kicad_mcp.design.checkpoints import restore_checkpoint
    from kicad_mcp.pcb.edge_check import check_edge_connectors
    pcb = _new(work)
    before = _files(pcb)
    r = F.finish_board(str(pcb), tries=2)
    assert r["ok"] and r["left"] == [] and (r["open"], r["errors"]) == (0, 0), r
    d = run_drc(str(pcb), max_items=None)
    assert d["unconnected"] == 0 and not [v for v in d["details"] if v["severity"] == "error" or "silk" in v["type"]]
    b = load(str(pcb))
    assert {b.GetLayerName(z.GetFirstLayer()) for z in b.Zones()} == {"F.Cu", "B.Cu"} and r["ground_pour"] == "both sides"
    assert check_edge_connectors(str(pcb))["passed"] is not False
    assert r["set"]["net_class"]["clearance_mm"] == 0.18 and len(json.dumps(r)) < 2000
    assert set(r["tries"][0]) >= {"name", "open", "errors", "tracks_mm", "vias"} and r["kept"] in [t["name"] for t in r["tries"]]
    restore_checkpoint(str(pcb), r["checkpoint"])
    assert _files(pcb)["b.kicad_pcb"] == before["b.kicad_pcb"]


def test_what_the_user_set_stays(work):
    """An outline, a net class and a locked part are taken as they are; only the rest is chosen."""
    from kicad_mcp.app import save
    from kicad_mcp.pcb.rules import _class_info, _classes, set_net_class
    pcb = str(_new(work))
    set_board_outline(pcb, 50, 60, 45, 35)
    set_net_class(pcb, "Default", track_width_mm=0.18, clearance_mm=0.16)
    b = load(pcb)
    d1 = b.FindFootprintByReference("D1")
    d1.SetPosition(pcbnew.VECTOR2I(60000000, 70000000))
    d1.SetLocked(True)
    save(b, pcb)
    r = F.finish_board(pcb, tries=1)
    forget()
    b = load(pcb)
    bb, at = b.GetBoardEdgesBoundingBox(), b.FindFootprintByReference("D1").GetPosition()
    assert (at.x, at.y) == (60000000, 70000000) and abs(mm(bb.GetWidth()) - 45) < 0.2 and abs(mm(bb.GetX()) - 50) < 0.2
    assert _class_info(_classes(b)["Default"])["track_width_mm"] == 0.18 and "net_class" not in r["set"]


def test_a_board_someone_has_placed_is_routed_where_it_stands(work):
    """Not one part is moved, though two of them overlap; the overlap is what is left to fix."""
    from kicad_mcp.app import save
    from kicad_mcp.pcb.layout import auto_place
    pcb = str(_new(work))
    set_board_outline(pcb, 100, 100, 40, 32)
    assert len(F._to_place(pcb)) == len(load(pcb).GetFootprints())
    auto_place(pcb, seed=3, effort=0.2)
    b = load(pcb)
    b.FindFootprintByReference("R3").SetPosition(b.FindFootprintByReference("R1").GetPosition() + pcbnew.VECTOR2I(0, 1000000))
    save(b, pcb)
    assert F._to_place(pcb) == set()
    where = lambda: {f.GetReference(): (f.GetPosition().x, f.GetPosition().y) for f in load(pcb).GetFootprints()}  # noqa: E731
    was = where()
    r = F.finish_board(pcb, tries=1)
    forget()
    assert where() == was and r["kept"].startswith("routing") and "nothing" in r["placed"]
    assert not r["ok"] and any("ourtyard" in s for s in r["left"]), r["left"]


def _fake(monkeypatch, results):
    """explore_core.run_all answering with the given rows, round by round; returns the specs it was given."""
    asked, left = [], list(results)

    def run_all(specs, workers, work):
        asked.append(specs)
        return [{"name": s["name"], "tracks_mm": 100, "vias": 0, "open": 0, "errors": 0, **left.pop(0)} for s in specs]
    monkeypatch.setattr(F.E, "run_all", run_all)
    monkeypatch.setattr(F.os, "cpu_count", lambda: 3)       # two at once
    return asked


def test_rounds_stop_at_a_clean_board_and_a_board_it_sized_grows(work, monkeypatch):
    """Nothing clean in the first round: the outline picked here grows and its pour with it; clean in the second: stop."""
    base = str(_new(work))
    did = F._set_up(base, None, "jlcpcb")
    asked = _fake(monkeypatch, [{"open": 1}, {"error": "x"}, {"open": 0}, {"open": 2}, {}, {}])
    rows = F._rounds(base, work / "w", did, True, 6, 999)
    assert [len(s) for s in asked] == [2, 2] and [r["name"] for r in rows] == [f"placement-{i}" for i in (1, 2, 3, 4)]
    assert len({s["seed"] for r in asked for s in r}) == 4
    forget()
    size = lambda p: load(p).GetBoardEdgesBoundingBox().GetWidth() / 1e6  # noqa: E731
    first, second = size(asked[0][0]["pcb"]), size(asked[1][0]["pcb"])
    assert second > first * 1.08
    z = [z for z in load(asked[1][0]["pcb"]).Zones()][0].GetBoundingBox().GetWidth() / 1e6
    assert abs(z - second) < 0.3


def test_the_smallest_clean_size_is_kept_and_only_a_size_picked_here_is_tried_smaller(work, monkeypatch):
    """Two sizes side by side, the pour as large as the board in each; the smaller is best unless something is open."""
    base = str(_new(work))
    did = F._set_up(base, None, "jlcpcb")
    asked = _fake(monkeypatch, [{}, {"tracks_mm": 130}, {}, {"open": 1}])
    rows = F._rounds(base, work / "w", did, True, 6, 999)
    forget()
    full, small = (list(F._size_for(load(base), OPT, k)) for k in (1, OPT["smaller"]))
    assert [r["board_mm"] for r in rows] == [full, small] and full == list(did["board_mm"]) and small[0] < full[0]
    for s in asked[0]:
        b = load(s["pcb"])
        assert [round(v / 1e6) for v in (b.Zones()[0].GetBoundingBox().GetWidth(), b.Zones()[0].GetBoundingBox().GetHeight())] \
            == s["board_mm"]
    assert min(rows, key=F._rank)["board_mm"] == small
    rows = F._rounds(base, work / "w2", did, True, 6, 999)
    assert min(rows, key=F._rank)["board_mm"] == full
    # parts that stay put are routed on the board as it is
    _fake(monkeypatch, [{}, {}])
    assert not any("board_mm" in r for r in F._rounds(base, work / "w3", did, False, 6, 999))


def test_an_outline_the_user_drew_never_grows(work, monkeypatch):
    base = str(_new(work))
    set_board_outline(base, 100, 100, 40, 30)
    did = F._set_up(base, None, "jlcpcb")
    asked = _fake(monkeypatch, [{"open": 1}] * 4)
    F._rounds(base, work / "w", did, True, 4, 999)
    forget()
    assert {round(load(s["pcb"]).GetBoardEdgesBoundingBox().GetWidth() / 1e6) for r in asked for s in r} == {40}


def test_the_best_try_is_the_one_with_least_left_over():
    """Parts off the board, then open nets, then errors, then copper; a via costs as much as 2 mm of track."""
    row = lambda name, **kw: {"name": name, "open": 0, "errors": 0, "tracks_mm": 100.0, "vias": 10, **kw}  # noqa: E731
    rows = [row("off", unplaced=["C1"], tracks_mm=1), row("open", open=1, tracks_mm=1), row("err", errors=1, tracks_mm=1),
            row("vias", vias=16, tracks_mm=90), row("best"), row("long", tracks_mm=105)]
    assert [r["name"] for r in sorted(rows, key=F._rank)] == ["best", "vias", "long", "err", "open", "off"]
    assert [r["name"] for r in rows if F._clean(r)] == ["vias", "best", "long"]


def test_a_run_that_breaks_changes_nothing(work, monkeypatch):
    """No try works, or the last steps fail: the project's files are byte for byte what they were."""
    pcb = _new(work)
    before = _files(pcb)
    _fake(monkeypatch, [{"error": "no room"}] * 2)
    for broken in ("no room", "the labels"):
        if broken == "the labels":
            _fake(monkeypatch, [{}] * 2)

            def bad(*_):
                raise RuntimeError(broken)
            monkeypatch.setattr(F, "_finishing", bad)
        try:
            F.finish_board(str(pcb), tries=2)
        except RuntimeError as e:
            assert broken in str(e)
        else:
            raise AssertionError("no error")
        assert _files(pcb) == before


def test_nonsense_is_refused(work, board):
    """A board with no parts, an unknown fab, a size that is no size: refused in words, before any work."""
    for kw, say in (({}, "no parts"), ({"fab": "acme"}, "unknown fab"), ({"size_mm": [40]}, "size_mm"),
                    ({"size_mm": [40, 0]}, "size_mm"), ({"tries": 0}, "tries")):
        try:
            F.finish_board(board, **kw)
        except ValueError as e:
            assert say in str(e), e
        else:
            raise AssertionError(kw)


def test_a_size_that_was_asked_for_never_grows(work, monkeypatch):
    base = str(_new(work))
    did = F._set_up(base, [30, 22], "jlcpcb")
    asked = _fake(monkeypatch, [{"open": 1}] * 4)
    F._rounds(base, work / "w", did, True, 4, 999)
    forget()
    assert {round(load(s["pcb"]).GetBoardEdgesBoundingBox().GetWidth() / 1e6) for r in asked for s in r} == {30}


def test_parts_placed_without_an_outline_get_one_round_them(work):
    """Nobody drew the board yet, but the parts have their places: the outline goes round them, nothing moves."""
    from kicad_mcp.app import save
    pcb = str(_new(work))
    b = load(pcb)
    for i, f in enumerate(sorted(b.GetFootprints(), key=lambda f: f.GetReference())):
        f.SetPosition(pcbnew.VECTOR2I(int((61.3 + 12 * (i % 4)) * 1e6), int((50.7 + 12 * (i // 4)) * 1e6)))
    save(b, pcb)
    loose = F._to_place(pcb)
    assert loose == set()
    was = {f.GetReference(): (f.GetPosition().x, f.GetPosition().y) for f in b.GetFootprints()}
    r = F.finish_board(pcb, tries=1)
    forget()
    from kicad_mcp.pcb.layout import layout_report
    assert layout_report(pcb)["outside_outline"] == [] and "nothing" in r["placed"]
    assert {f.GetReference(): (f.GetPosition().x, f.GetPosition().y) for f in load(pcb).GetFootprints()} == was


def test_the_users_own_pour_keeps_its_shape(work, monkeypatch):
    """A board with pours of its own gets no other; when it grows, one drawn to a shape keeps it and one over the whole
    board still covers the whole."""
    from kicad_mcp.pcb.routing import add_zone
    base = str(_new(work))
    set_board_outline(base, 100, 100, 40, 30)
    add_zone(base, "VBUS", layer="F.Cu", polygon_mm=[[105, 105], [115, 105], [115, 112], [105, 112]], fill=False)
    add_zone(base, "GND", layer="B.Cu", fill=False)
    did = {**F._set_up(base, None, "jlcpcb"), "picked": True, "board_mm": [40, 30]}
    assert "pour" not in did
    asked = _fake(monkeypatch, [{"open": 1}] * 4)
    F._rounds(base, work / "w", did, True, 4, 999)
    forget()
    assert sorted(round(z.GetBoundingBox().GetWidth() / 1e6) for z in load(asked[1][0]["pcb"]).Zones()) == \
        [10, F._size_for(load(base), OPT, OPT["grow"])[0]]


def _drop(b, ref, x, y, rot=0):
    f = b.FindFootprintByReference(ref)
    f.SetPosition(pcbnew.VECTOR2I(int(x * 1e6), int(y * 1e6)))
    f.SetOrientationDegrees(rot)


def test_mounting_holes_from_the_netlist_go_to_the_corners(work):
    """The whole way: four holes in the netlist, one call, a hole in each corner, nothing left to fix."""
    pcb = str(work / "h" / "h.kicad_pcb")
    design_from_netlist(str(work / "h"), "h", NET + "".join(f"H{i} MH hole MH3\n" for i in range(1, 5)))
    r = F.finish_board(pcb, tries=2)
    assert r["ok"] and r["placed"] == "every part", r
    forget()
    b, (x0, y0, x1, y1) = load(pcb), F._board_box(load(pcb))
    at = [b.FindFootprintByReference(f"H{i}").GetPosition() for i in range(1, 5)]
    where = {(round((p.x / 1e6 - x0) / (x1 - x0)), round((p.y / 1e6 - y0) / (y1 - y0))) for p in at}
    assert where == {(0, 0), (1, 1), (1, 0), (0, 1)}
    assert all(min(p.x / 1e6 - x0, x1 - p.x / 1e6, p.y / 1e6 - y0, y1 - p.y / 1e6) < 5 for p in at)
    # a second call: the same board, not one part or edge moved
    was = {f.GetReference(): (f.GetPosition().x, f.GetPosition().y) for f in b.GetFootprints()}
    F.finish_board(pcb, tries=1, size_mm=[round(x1 - x0, 1), round(y1 - y0, 1)])
    forget()
    b = load(pcb)
    assert F._board_box(b) == [x0, y0, x1, y1]
    assert {f.GetReference(): (f.GetPosition().x, f.GetPosition().y) for f in b.GetFootprints()} == was


def test_a_hole_keeps_off_a_part_that_stands_in_the_corner(work):
    """R1 stays where the user put it, so the first hole takes another corner; a ninth hole finds no place."""
    from kicad_mcp.app import save
    pcb = str(work / "h" / "h.kicad_pcb")
    design_from_netlist(str(work / "h"), "h", NET + "".join(f"H{i} MH hole MH3\n" for i in range(1, 10)))
    set_board_outline(pcb, 100, 100, 50, 40)
    b = load(pcb)
    for f in b.GetFootprints():
        _drop(b, f.GetReference(), 200, 100)
    _drop(b, "R1", 104, 104, 90)
    save(b, pcb)
    rest = {f.GetReference() for f in b.GetFootprints()} - {"R1"}
    assert F._holes_to_corners(pcb, rest) == {f"H{i}" for i in range(1, 8)}
    b = load(pcb)
    assert (b.FindFootprintByReference("H1").GetPosition().x > 140e6) and F._off_board(b) >= {"H8", "H9"}


def test_what_is_off_the_board_or_drilled_over_its_edge_is_left_to_fix(work):
    """Each named, with what is wrong; an antenna's keep-clear zone past the edge is no fault."""
    from kicad_mcp.app import save
    pcb = str(_new(work))
    set_board_outline(pcb, 100, 100, 60, 50)
    b = load(pcb)
    for i, f in enumerate(sorted(b.GetFootprints(), key=lambda f: f.GetReference())):
        _drop(b, f.GetReference(), 106 + 12 * (i % 4), 112 + 12 * (i // 4))
    _drop(b, "R1", 300, 300)
    save(b, pcb)
    from kicad_mcp.pcb.board import place_footprint
    place_footprint(pcb, "MountingHole:MountingHole_3.2mm_M3", "H1", "hole", 130, 101)
    left = F._finishing(pcb, ["C1"])["left"]
    assert left[:3] == ["C1 found no place on the board", "H1 has a hole that runs over the board edge", "R1 lies off the board"]


def test_a_board_made_for_one_fab_is_held_to_the_next_ones_limits(work):
    """Finished for JLCPCB, then asked for OSH Park: it said ok with the first fab's 0.5 mm vias, which the second refuses.
    Now they are drawn to the second one's rules, as it lies or laid out again, and the order goes out. What no rule of
    the project covers, here a part's own ring, is told, and the answer isn't ok. A rule of the user's own stays."""
    from kicad_mcp.output.fab import below_fab_limits, fab_package
    from kicad_mcp.pcb.rules import set_design_rules
    pcb = str(_new(work))
    assert F.finish_board(pcb, tries=1)["ok"]
    for how in ({}, {"place": True, "tries": 3}):
        r = F.finish_board(pcb, **{"tries": 1, "fab": "oshpark", **how})
        assert r["ok"] and "below_fab" not in r and not below_fab_limits(pcb, "oshpark"), r
        assert how or ("jlcpcb" in r["set"]["rules"] and r["set"]["net_class"]["via_diameter_mm"] >= 0.508), r["set"]
    order = fab_package(pcb, fab="oshpark")
    assert order["ok"] and order["board"]["size_mm"] == r["board_mm"], order
    ring = {"ring": {"preset": {"min_track_width_mm": 0.15}, "limits": [{"layers": 2, "oz": 1, "part_ring_mm": 2.0}]}}
    (Path(pcb).parent / "boardman_fabs.json").write_text(json.dumps(ring), encoding="utf-8")
    r = F.finish_board(pcb, tries=1, fab="ring")
    assert not r["ok"] and r["left"] == [] and "ring can't make" in r["below_fab"] and "J1" in r["below_fab"], r
    set_design_rules(pcb, min_clearance_mm=0.16)
    assert "rules" not in F._set_up(pcb, None, "jlcpcb")


def test_a_board_that_stands_is_judged_by_the_new_fabs_rules_and_stays_ok_where_it_is_the_better_one(work, monkeypatch):
    """With no longer layout let through (LONGER = 0), the next fab's was refused in favour of the board that fab can't make. And
    where nothing fails on either, the board that stays is as good as asked: that was called not ok."""
    from kicad_mcp.output.fab import below_fab_limits
    monkeypatch.setattr(F.T, "LONGER", 0)
    pcb = str(_new(work))
    assert F.finish_board(pcb, tries=1)["ok"] and below_fab_limits(pcb, "oshpark")
    r = F.finish_board(pcb, tries=1, fab="oshpark", place=True)
    assert r["ok"] and r["compared"]["written"] and r["compared"]["before"]["errors"] and not below_fab_limits(pcb, "oshpark"), r
    was = Path(pcb).read_bytes()
    r = F.finish_board(pcb, tries=1, fab="oshpark", place=True)
    assert r["ok"] and not r["compared"]["written"] and "not written over" in r["verdict"] and Path(pcb).read_bytes() == was, r


def test_layers_already_there_are_not_taken_away_unasked(work):
    pcb = str(_new(work))
    F._set_up(pcb, None, "jlcpcb", None, 4)
    with pytest.raises(ValueError, match="4 copper layers"):
        F.finish_board(pcb, layers=2)


def test_which_parts_count_as_not_placed_yet(work):
    """Those off the board and those as sync set them down; not a part over the edge, nor a grid of the user's own."""
    from kicad_mcp.app import save
    pcb = str(_new(work))
    b = load(pcb)
    refs = sorted(f.GetReference() for f in b.GetFootprints())
    assert F._to_place(pcb) == set(refs)                    # nothing drawn, nothing moved
    set_board_outline(pcb, 100, 100, 60, 50)
    assert F._to_place(pcb) == set(refs)                    # an outline drawn over them places nobody
    b = load(pcb)
    for i, r_ in enumerate(refs):
        _drop(b, r_, 106 + 12 * (i % 4), 112 + 12 * (i // 4))
    save(b, pcb)
    assert F._to_place(pcb) == set()                        # on a 12 mm grid of their own
    b = load(pcb)
    _drop(b, "J1", 100.5, 125, 90)                          # hangs over the left edge
    _drop(b, "R2", 170, 100)                                # parked
    save(b, pcb)
    assert F._to_place(pcb) == {"R2"}


def test_only_the_new_parts_are_placed(work):
    """Two parts parked beside a board that is laid out: those two find a place, the others stay."""
    from kicad_mcp.app import save
    from kicad_mcp.pcb.layout import auto_place
    pcb = str(_new(work))
    set_board_outline(pcb, 100, 100, 40, 32)
    auto_place(pcb, seed=3, effort=0.2)
    b = load(pcb)
    _drop(b, "R3", 170, 100)
    _drop(b, "D1", 180, 100)
    save(b, pcb)
    where = lambda: {f.GetReference(): (f.GetPosition().x, f.GetPosition().y) for f in load(pcb).GetFootprints()  # noqa: E731
                     if f.GetReference() not in ("R3", "D1")}
    was = where()
    r = F.finish_board(pcb, tries=1)
    forget()
    assert r["placed"] == ["D1", "R3"] and where() == was and not F._off_board(load(pcb)), r


def test_a_change_made_meanwhile_is_not_lost(work, monkeypatch):
    """The user saves the board while the tries run: their version stays, and the answer says why nothing was written."""
    pcb = _new(work)
    _fake(monkeypatch, [{}] * 2)

    def meanwhile(p, unplaced, *more):
        set_board_outline(str(pcb), 0, 0, 77, 33)
        return {"left": [], "open": 0, "errors": 0}
    monkeypatch.setattr(F, "_finishing", meanwhile)
    try:
        F.finish_board(str(pcb), tries=1)
    except RuntimeError as e:
        assert "changed while" in str(e)
    else:
        raise AssertionError("it was overwritten")
    forget()
    assert round(load(str(pcb)).GetBoardEdgesBoundingBox().GetWidth() / 1e6) == 77


def test_board_and_settings_are_written_together_or_not_at_all(work, monkeypatch):
    """The second file can't be replaced (KiCad holds it open on Windows): the first is put back, nothing lies about."""
    for d in ("a", "b"):
        (work / d).mkdir()
        for ext in (".kicad_pcb", ".kicad_pro"):
            (work / d / f"x{ext}").write_text(d + ext, encoding="utf-8")
    from kicad_mcp.kicad import files
    move = files.os.replace

    def held(new, to):
        if str(to).endswith(".kicad_pro"):
            raise PermissionError("in use")
        return move(new, to)
    monkeypatch.setattr(files, "_OPEN_REFUSES", True)      # as on Windows
    monkeypatch.setattr(files.os, "replace", held)
    try:
        F._write(work / "a" / "x.kicad_pcb", work / "b" / "x.kicad_pcb")
    except PermissionError:
        pass
    else:
        raise AssertionError("no error")
    assert {p.name: p.read_text(encoding="utf-8") for p in (work / "b").iterdir()} == {
        "x.kicad_pcb": "b.kicad_pcb", "x.kicad_pro": "b.kicad_pro"}


def test_a_pad_with_no_room_for_spokes_does_not_cost_the_top_pour(board):
    """A plated hole hard at the edge is joined solidly and a boxed-in surface pad left to its own via; without that,
    DRC's starved-thermal error took the whole pour off again."""
    from kicad_mcp.pcb import board as B, routing as R
    B.place_footprint(board, "Connector_PinHeader_2.54mm:PinHeader_1x01_P2.54mm_Vertical", "J1", "gnd", 125, 120)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 120)
    R.assign_net(board, "GND", ["J1.1", "R1.1"])
    R.add_zone(board, "GND", layer="B.Cu", fill=False)
    at = load(board).FindFootprintByReference("R1").Pads()[0].GetPosition().x / 1e6
    R.add_track(board, [[at, 120], [at, 122]], net="GND")
    R.add_via(board, at, 122, net="GND")
    R.add_track(board, [[123.65, 121.9], [123.65, 118.65], [126.35, 118.65], [126.35, 121.9]], width_mm=0.2, net="X")
    before = F._measure(board)
    got = F._top_pour(board)
    after = F._measure(board)
    assert got["ground_pour"] == "both sides" and got["solid_pads"] == ["J1.1"], got
    assert (after["open"], after["errors"]) <= (before["open"], before["errors"])


def test_which_pads_are_joined_solidly_and_which_left_out(board, monkeypatch):
    """By KiCad's own words for them: a hole is made solid, a surface pad (it has a via of its own) is left out."""
    from kicad_mcp.pcb import board as B
    from kicad_mcp.checks import cli_tools
    B.place_footprint(board, "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "J1", "x", 125, 120)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 120)
    said = [{"type": "starved_thermal", "items": ["Zone [GND] on F.Cu, priority 0", i]}
            for i in ("PTH pad 1 [GND] of J1", "Pad 2 [GND] of R1 on F.Cu")]
    monkeypatch.setattr(cli_tools, "run_drc", lambda *a, **kw: {"details": said})
    assert F._starved(board) == ["J1.1"]
    forget()
    how = {(f.GetReference(), p.GetNumber()): p.GetLocalZoneConnection() for f in load(board).GetFootprints() for p in f.Pads()}
    assert how["J1", "1"] == pcbnew.ZONE_CONNECTION_FULL and how["R1", "2"] == pcbnew.ZONE_CONNECTION_NONE
    assert how["J1", "2"] == how["R1", "1"] == pcbnew.ZONE_CONNECTION_INHERITED


def test_four_layers_give_ground_and_the_busiest_supply_a_layer_each(work):
    """Asked for four layers: ground whole on the first inside, the supply with the most pads on the second, no signal
    on either, nothing open; a board with pours of its own gets no others; never fewer layers than it has."""
    pcb = str(_new(work))
    did = F._set_up(pcb, None, "jlcpcb", None, 4)
    forget()
    assert did["copper_layers"] == 4 and load(pcb).GetCopperLayerCount() == 4
    b = load(pcb)
    pads = Counter(p.GetNetname() for f in b.GetFootprints() for p in f.Pads())
    busiest = max(("+3V3", "VBUS"), key=lambda n: pads[n])
    assert {b.GetLayerName(z.GetFirstLayer()): z.GetNetname() for z in b.Zones()} == {"In1.Cu": "GND", "In2.Cu": busiest}
    assert "pour" not in F._set_up(pcb, None, "jlcpcb", None, 2)
    forget()
    assert load(pcb).GetCopperLayerCount() == 4 and len(load(pcb).Zones()) == 2
    r = F.finish_board(pcb, tries=2)
    forget()
    assert r["ok"], r["left"]
    assert not [t for t in load(pcb).GetTracks() if t.Type() != pcbnew.PCB_VIA_T and t.GetLayerName().startswith("In")]


def test_from_six_layers_on_ground_lies_under_both_outer_ones(work):
    """Every track on the bottom has ground beside it too, not only those on the top; the supply lies between. Mistake
    caught: six layers got one ground, and the bottom's nearest neighbour was a layer of signals."""
    for n, want in ((6, {"In1.Cu": "GND", "In3.Cu": "+3V3", "In4.Cu": "GND"}), (8, {"In1.Cu": "GND", "In5.Cu": "+3V3", "In6.Cu": "GND"})):
        pcb = str(_new(work / str(n)))
        F._set_up(pcb, None, "jlcpcb", None, n)
        forget()
        b = load(pcb)
        pads = Counter(p.GetNetname() for f in b.GetFootprints() for p in f.Pads())
        busiest = max(("+3V3", "VBUS"), key=lambda k: pads[k])
        assert {b.GetLayerName(z.GetFirstLayer()): z.GetNetname() for z in b.Zones()} == {k: v.replace("+3V3", busiest) for k, v in want.items()}


def test_no_size_tried_is_too_short_for_the_longest_part(work, monkeypatch):
    """A 61 mm header on a board of few parts: a tenth less each way left it off the board. With one try, or one at a
    time, the picked size itself goes first."""
    pcb = str(work / "l" / "l.kicad_pcb")
    design_from_netlist(str(work / "l"), "l", "J1 Connector_Generic:Conn_01x24 LONG Connector_PinHeader_2.54mm:PinHeader_1x24_P2.54mm_Vertical\n"
                        "R1 R 1k 0603\nA: J1.1 R1.1\nB: J1.2 R1.2\nNC: J1.*\n")
    did = F._set_up(pcb, None, "jlcpcb")
    for k in (1, 0.9, 0.5):
        assert F._size_for(load(pcb), OPT, k)[0] >= 61 + 4
    asked = _fake(monkeypatch, [{}, {}])
    assert F._rounds(pcb, work / "w", did, True, 1, 99)[0]["board_mm"] == list(did["board_mm"]) and len(asked[0]) == 1


def test_four_layers_asked_for_on_a_finished_two_layer_board(work):
    """The usual way there: two layers didn't hold it. The pours outside stay, ground and the supply come inside."""
    from kicad_mcp.pcb.routing import add_zone
    pcb = str(_new(work))
    F._set_up(pcb, None, "jlcpcb")
    add_zone(pcb, "GND", layer="F.Cu", fill=False)
    assert "In1.Cu" in F._set_up(pcb, None, "jlcpcb", None, 4)["pour"]
    forget()
    b = load(pcb)
    assert sorted(b.GetLayerName(z.GetFirstLayer()) for z in b.Zones()) == ["B.Cu", "F.Cu", "In1.Cu", "In2.Cu"]
    assert "pour" not in F._set_up(pcb, None, "jlcpcb", None, 4)      # a second time: nothing more


def test_a_clean_board_with_power_copper_too_thin_is_tried_again_and_told(work, monkeypatch):
    """1.5 A through a 0.2 mm track: clean for DRC, no use as a board. Another round of the same size; the one whose power
    is wide enough wins although its copper is longer. And the finder names the track, and only with loads to go by."""
    from kicad_mcp.pcb.routing import add_track
    base = str(_new(work))
    did = F._set_up(base, None, "jlcpcb")
    thin = {"done": {"left": [], "power_too_thin": ["VBUS: track 1"]}}
    asked = _fake(monkeypatch, [thin, thin, {"tracks_mm": 500}, {"open": 1}])
    rows = F._rounds(base, work / "w", did, True, 6, 999)
    assert len(asked) == 2 and min(rows, key=F._rank)["name"] == "placement-3"
    assert asked[1][0]["board_mm"] == list(F._size_for(load(base), OPT))       # not grown
    # as wide as the pin's own pad: another layout can't do better, so no other round
    asked = _fake(monkeypatch, [{"done": {"left": [], "power_too_thin": [f"VM: track 1{F.PIN_WIDE} U1.2: ..."]}}] * 2)
    F._rounds(base, work / "w2", did, True, 6, 999)
    assert len(asked) == 1
    monkeypatch.undo()
    b = load(base)
    a, z = (next(p.GetPosition() for p in b.FindFootprintByReference(r).Pads() if p.GetNetname() == "VBUS") for r in ("J1", "U1"))
    add_track(base, [[a.x / 1e6, a.y / 1e6], [z.x / 1e6, z.y / 1e6]], width_mm=0.2, net="VBUS")
    intent = Path(base).parent / "intent.json"
    it = {"rails": {"VBUS": {"nom": 5, "min": 4.75, "max": 5.25}, "+3V3": {"nom": 3.3, "min": 3.2, "max": 3.4}}}
    intent.write_text(json.dumps(it), encoding="utf-8")
    assert F._power_copper(base) == ([], [])
    intent.write_text(json.dumps({**it, "loads": {"+3V3": 1.5}}), encoding="utf-8")
    told, unknown = F._power_copper(base)
    assert told and all(t.startswith("VBUS: track") for t in told) and "allowed" in told[0], told
    assert unknown == ["1.5 A on +3V3 and no part on it to draw it: name it in loads"]
    sch = str(Path(base).with_suffix(".kicad_sch"))
    SC.add_symbol(sch, "Timer:NE555D", 250, 150, ref="U9", footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    SC.connect_power(sch, "U9.8", "+3V3")
    set_symbol_flags(sch, "U9", dnp=True)
    assert "U9 on it is not fitted" in F._power_copper(base)[1][0] and "{'U9': 1.5}" in F._power_copper(base)[1][0]
    for loads, says in (({"+3V": 1.5}, "no net '+3V'"), ({"+3V3": "much"}, "loads")):         # why not, instead of a silence that reads as fine
        intent.write_text(json.dumps({**it, "loads": loads}), encoding="utf-8")
        told, unknown = F._power_copper(base)
        assert not told and says in " ".join(unknown), (loads, unknown)


def test_labels_with_no_room_count_before_the_size():
    row = lambda name, mm, **done: {"name": name, "open": 0, "errors": 0, "tracks_mm": 100.0, "vias": 1, "board_mm": mm,  # noqa: E731
                                    "done": {"left": [], **done}}
    rows = [row("small", [20, 20], labels_with_no_room=["R1"]), row("middle", [22, 22]), row("large", [25, 25]),
            row("silk", [18, 18], left=["Silkscreen overlap"])]
    assert [r["name"] for r in sorted(rows, key=F._rank)] == ["middle", "large", "small", "silk"]


def test_a_try_that_runs_out_of_time_keeps_what_it_had_routed(work, monkeypatch):
    """Catches: half an hour of routing on a hard board, and "no try finished: timed out" for all of it."""
    base = str(_new(work))

    def slow(specs, at_once, runs):
        for s in specs[1:]:
            F._so_far(s["pcb"]).write_text('{"unplaced": [], "limits_missed": 1}')
        return [{"name": s["name"], "error": "worker failed: timed out after 1800 s"} for s in specs]
    monkeypatch.setattr(F.E, "run_all", slow)
    monkeypatch.setattr(F, "_measure", lambda pcb: {"open": 2, "errors": 0, "tracks_mm": 5.0, "vias": 1})
    monkeypatch.setattr(F.os, "cpu_count", lambda: 3)
    first, second = F._rounds(base, work / "w", {}, True, 2, 999)
    assert first["error"]                                  # nothing was placed yet: there is nothing to keep
    assert "error" not in second and second["open"] == 2 and second["limits_missed"] == 1 and second["stopped"] == "timed out after 1800 s"


def test_a_second_ground_gets_an_area_of_its_own(work):
    """Catches: a power stage's own ground left wholly open: the router leaves a ground with many pads to a pour that nobody made."""
    import pcbnew
    from kicad_mcp.app import save
    from kicad_mcp.pcb.board import place_footprint, set_board_outline
    from kicad_mcp.pcb.routing import add_zone
    pcb = str(_new(work))
    set_board_outline(pcb, 100, 100, 60, 60)
    for k in range(8):
        place_footprint(pcb, "Resistor_SMD:R_0603_1608Metric", x_mm=110 + 5 * (k % 4), y_mm=110 + 6 * (k // 4), ref=f"R{90 + k}", value="1k")
    b = load(pcb)
    nets = {n: pcbnew.NETINFO_ITEM(b, n) for n in ("PGND", "GND")}
    for n in nets.values():
        b.Add(n)
    for k in range(8):
        p1, p2 = b.FindFootprintByReference(f"R{90 + k}").Pads()
        p1.SetNet(nets["PGND"]), p2.SetNet(nets["GND"] if k < 3 else b.FindNet(""))
    save(b, pcb)
    assert F._other_grounds(pcb) == []                              # no pour at all: somebody's choice
    add_zone(pcb, "GND", layer="B.Cu", fill=False)
    assert F._other_grounds(pcb) == ["PGND"] and F._other_grounds(pcb) == []
    zones = [z for z in load(pcb).Zones() if z.GetNetname() == "PGND"]
    assert {z.GetFirstLayer() for z in zones} == {pcbnew.F_Cu, pcbnew.B_Cu} and all(z.GetAssignedPriority() > 0 for z in zones)
    for f in load(pcb).GetFootprints():
        for p in f.Pads():
            assert p.GetNetname() != "PGND" or all(z.Outline().Contains(p.GetPosition()) for z in zones)
    F._bare(pcb)
    assert not [z for z in load(pcb).Zones() if z.GetNetname() == "PGND"]           # placed anew: the area follows


def test_every_value_it_decides_by_can_be_changed(work, monkeypatch):
    """options reach the size, the placer and the router, the answer tells them, and a slip is refused by name."""
    for bad, say in (({"fil": 1}, "options wants an object"), ({"fill": 2}, "options.fill wants a number"),
                     ({"fill": True}, "options.fill"), ({"route": 3}, "options.route wants an object"), ([], "options wants")):
        try:
            F._options(bad)
        except ValueError as e:
            assert say in str(e), (bad, e)
        else:
            raise AssertionError(bad)
    pcb = _new(work)
    size = lambda **o: F._size_for(load(str(pcb)), F._options(o))  # noqa: E731
    (w, h), (w2, h2) = size(), size(fill=0.1, aspect=1)
    assert w * h * 3 < w2 * h2 and abs(w2 - h2) <= 1 and w > h
    asked = _fake(monkeypatch, [{}])
    monkeypatch.setattr(F, "_finishing", lambda *a: {"left": [], "open": 0, "errors": 0})
    r = F.finish_board(str(pcb), tries=1, options={"fill": 0.2, "route_s": 7, "route": {"via_cost": 3},
                                                   "placement": {"decap_max_mm": 2}})
    spec = asked[0][0]
    assert (spec["route_s"], spec["route"]["via_cost"], spec["placement"]) == (7, 3, {"decap_max_mm": 2}), spec
    assert spec["board_mm"] == list(size(fill=0.2)) and r["decided"]["fill"] == 0.2 and r["decided"]["grow"] == OPT["grow"]


def test_the_class_for_fine_pins_comes_from_their_pitch_and_the_fab():
    """3/8 of the pitch each for track and gap; the fab's least where that is wider; the board's own where it does."""
    from kicad_mcp.pcb.fabs import fab
    for name in ("jlcpcb", "oshpark"):
        least = next(x for x in fab(name)["limits"] if (x["layers"], x["oz"]) == (2, 1))
        c = F._fine_class(0.4, F.KICAD_CLASS, least, OPT["fine_share"])
        assert c["track_width_mm"] == c["clearance_mm"] == max(0.15, least["min_track_width_mm"]), name
        assert c["via_diameter_mm"] - c["via_drill_mm"] >= 2 * least["min_via_annular_width_mm"]
        assert F._fine_class(0.8, F.KICAD_CLASS, least, OPT["fine_share"]) == {}


def test_errors_in_the_print_dont_choose_the_layout():
    """The labels are tidied after the choice: a board with many crossed ones and less copper still wins, one with a
    copper error doesn't."""
    row = lambda name, **kw: {"name": name, "open": 0, "errors": 0, "label_errors": 0, "tracks_mm": 100.0, "vias": 0, **kw}  # noqa: E731
    rows = [row("print", errors=9, label_errors=9, tracks_mm=80.0), row("copper", errors=1, tracks_mm=1.0), row("plain")]
    assert [r["name"] for r in sorted(rows, key=F._rank)] == ["print", "plain", "copper"]
    assert [F._clean(r) for r in rows] == [True, False, True]


def test_what_can_change_is_told_when_connections_stay_open(work, monkeypatch):
    """The next call's words are in the answer: a class half as wide, never below the fab or the board, given as numbers,
    so that the same call twice gives the same board. A class under those limits is refused."""
    from kicad_mcp.pcb.rules import _class_info, _classes, set_design_rules, set_net_class
    pcb = _new(work)
    set_design_rules(str(pcb), preset="jlcpcb", min_track_width_mm=0.15)
    set_net_class(str(pcb), "Default", track_width_mm=0.4, clearance_mm=0.25, via_diameter_mm=1.4, via_drill_mm=0.6)
    _fake(monkeypatch, [{"open": 2}] * 4)
    monkeypatch.setattr(F, "_finishing", lambda *a: {"left": ["x"], "open": 2, "errors": 0})
    now = lambda: _class_info(_classes(load(str(pcb)))["Default"])  # noqa: E731
    r = F.finish_board(str(pcb), tries=1)
    half = {"track_width_mm": 0.2, "clearance_mm": 0.127, "via_drill_mm": 0.3, "via_diameter_mm": 0.7}
    assert r["try"][0].startswith(f"options={{'net_class': {half}}}") and "layers=4" in r["try"][1], r
    assert now()["track_width_mm"] == 0.4                # the user's own class stays
    for _ in range(2):
        r = F.finish_board(str(pcb), tries=1, options={"net_class": half})
        assert {k: now()[k] for k in half} == half and r["set"]["net_class"]["track_width_mm"] == 0.2
    assert "'track_width_mm': 0.15" in r["try"][0]
    for bad, say in (({"track_width_mm": 0.1}, "from 0.15 .the least"), ({"width": 1}, "wants some of")):
        with pytest.raises(ValueError, match=say):
            F.finish_board(str(pcb), tries=1, options={"net_class": bad})
