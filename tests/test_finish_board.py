"""finish_board takes a board straight from its netlist to one with nothing open and no DRC error, in one call, and
never touches what the user has already decided or, when it fails, anything at all.

Why: that took about ten calls (rules, outline, placement, pour, routing, repair, labels, DRC, checks, package), each
with a choice a newcomer can't make, and one placement in two of a 46-part board could not be fully routed. These tests
fail if a set outline, net class, placement or locked part is overruled, if the try kept isn't the best one, if a board
is called ok with something left, or if a run that breaks leaves the project changed.
"""
from __future__ import annotations

import json
from pathlib import Path

import pcbnew

from kicad_mcp import finish as F
from kicad_mcp.app import forget, load, mm
from kicad_mcp.board import set_board_outline
from kicad_mcp.cli_tools import run_drc
from kicad_mcp.netlist_design import design_from_netlist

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


def _new(work, name="b") -> Path:
    design_from_netlist(str(work / name), name, NET)
    return work / name / f"{name}.kicad_pcb"


def _files(pcb: Path) -> dict:
    return {f.name: f.read_bytes() for f in pcb.parent.iterdir() if f.suffix in (".kicad_pcb", ".kicad_pro", ".kicad_sch")}


def test_a_new_board_is_finished_and_its_answer_is_true(work):
    """KiCad's own DRC agrees with ok; both pours are there, the socket's mouth is on the edge with no silk past it, the
    fine pins got a finer class, and the checkpoint holds the board as it was."""
    from kicad_mcp.checkpoints import restore_checkpoint
    from kicad_mcp.edge_check import check_edge_connectors
    pcb = _new(work)
    before = _files(pcb)
    r = F.finish_board(str(pcb), tries=2)
    assert r["ok"] and r["left"] == [] and (r["open"], r["errors"]) == (0, 0), r
    d = run_drc(str(pcb), max_items=None)
    assert d["unconnected"] == 0 and not [v for v in d["details"] if v["severity"] == "error" or "silk" in v["type"]]
    b = load(str(pcb))
    assert {b.GetLayerName(z.GetFirstLayer()) for z in b.Zones()} == {"F.Cu", "B.Cu"} and r["ground_pour"] == "both sides"
    assert check_edge_connectors(str(pcb))["passed"] is not False
    assert r["set"]["net_class"]["clearance_mm"] == 0.15 and len(json.dumps(r)) < 2000
    assert set(r["tries"][0]) >= {"name", "open", "errors", "tracks_mm", "vias"} and r["kept"] in [t["name"] for t in r["tries"]]
    restore_checkpoint(str(pcb), r["checkpoint"])
    assert _files(pcb)["b.kicad_pcb"] == before["b.kicad_pcb"]


def test_what_the_user_set_stays(work):
    """An outline, a net class and a locked part are taken as they are; only the rest is chosen."""
    from kicad_mcp.app import save
    from kicad_mcp.rules import _class_info, _classes, set_net_class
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
    from kicad_mcp.layout import auto_place
    pcb = str(_new(work))
    set_board_outline(pcb, 100, 100, 40, 32)
    assert len(F._to_place(pcb)) == len(load(pcb).GetFootprints())
    auto_place(pcb, seed=3, effort=0.2)
    b = load(pcb)
    b.FindFootprintByReference("R3").SetPosition(b.FindFootprintByReference("R1").GetPosition() + pcbnew.VECTOR2I(0, 1000000))
    save(b, pcb)
    assert F._to_place(pcb) == []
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

            def bad(p, unplaced):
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
    assert loose == []
    F._set_up(pcb, None, "jlcpcb", loose)
    from kicad_mcp.layout import layout_report
    assert layout_report(pcb)["outside_outline"] == []


def test_the_users_own_pour_keeps_its_shape(work, monkeypatch):
    """A board with a pour of its own gets no other, and growing the board leaves that pour alone."""
    from kicad_mcp.routing import add_zone
    base = str(_new(work))
    set_board_outline(base, 100, 100, 40, 30)
    add_zone(base, "VBUS", layer="F.Cu", polygon_mm=[[105, 105], [115, 105], [115, 112], [105, 112]], fill=False)
    did = {**F._set_up(base, None, "jlcpcb"), "picked": True, "board_mm": [40, 30]}
    assert "pour" not in did
    asked = _fake(monkeypatch, [{"open": 1}] * 4)
    F._rounds(base, work / "w", did, True, 4, 999)
    forget()
    z = [z.GetBoundingBox() for z in load(asked[1][0]["pcb"]).Zones()]
    assert len(z) == 1 and round(z[0].GetWidth() / 1e6) == 10


def test_mounting_holes_go_to_the_corners_and_a_part_off_the_board_is_not_ok(work):
    """Four holes, one corner each, inside the edge; a fifth has nowhere to go, and the answer says so."""
    from kicad_mcp.app import save
    from kicad_mcp.layout import layout_report
    pcb = work / "h" / "h.kicad_pcb"
    design_from_netlist(str(work / "h"), "h", NET + "".join(f"H{i} MH hole MH3\n" for i in range(1, 6)))
    set_board_outline(str(pcb), 100, 100, 50, 40)
    b = load(str(pcb))
    for f in b.GetFootprints():
        f.SetPosition(pcbnew.VECTOR2I(200000000, 100000000 + 1000000 * len(f.GetReference())))
    save(b, str(pcb))
    assert F._holes_to_corners(str(pcb)) == {"H1", "H2", "H3", "H4"}
    off = layout_report(str(pcb))["outside_outline"]
    assert not {"H1", "H2", "H3", "H4"} & set(off) and "H5" in off
    out = F._finishing(str(pcb), ["C1"])
    assert "H5 lies off the board or across its edge" in out["left"] or out.get("left_more")
    assert out["left"][0] == "C1 found no place on the board"


def test_a_change_made_meanwhile_is_not_lost(work, monkeypatch):
    """The user saves the board while the tries run: their version stays, and the answer says why nothing was written."""
    pcb = _new(work)
    _fake(monkeypatch, [{}] * 2)

    def meanwhile(p, unplaced):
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
    move = Path.replace

    def held(self, to):
        if str(to).endswith(".kicad_pro"):
            raise PermissionError("in use")
        return move(self, to)
    monkeypatch.setattr(Path, "replace", held)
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
    from kicad_mcp import board as B, routing as R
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
    from kicad_mcp import board as B, cli_tools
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
