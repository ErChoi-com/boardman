"""What a fresh agent got wrong when it laid out a board with these tools alone: each call here is one it made and that failed, or that
answered something untrue. They have to work, or say what to write instead.

The mistakes worth catching: a tool that wants `path` refusing `board_path`, a batch that knows other names than the tool list, and an
undo that is offered and can't be done."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from kicad_mcp import app
from kicad_mcp.design.batch import pcb_apply
from kicad_mcp.design.checkpoints import list_checkpoints, restore_checkpoint
from kicad_mcp.pcb.board import place_footprint, set_board_outline
from kicad_mcp.pcb.pcb_more import query_tracks as _query
from kicad_mcp.pcb.routing import add_track
from kicad_mcp.design.project import create_project


def query_tracks(board) -> list:
    return _query(board)["items"]


def call(name, **args):
    return json.loads("".join(b.text for b in asyncio.run(app.mcp.call_tool(name, args))))


@pytest.fixture
def board(tmp_path) -> str:
    create_project(str(tmp_path), "b")
    pcb = str(next(tmp_path.rglob("b.kicad_pcb")))
    set_board_outline(pcb, 100, 100, 40, 30)
    place_footprint(pcb, "Resistor_SMD:R_0805_2012Metric", x_mm=110, y_mm=110, ref="R1", value="1k")
    place_footprint(pcb, "Resistor_SMD:R_0805_2012Metric", x_mm=125, y_mm=110, ref="R2", value="1k")
    return pcb


def test_the_file_goes_by_any_of_its_names(board):
    assert call("check", copper={"board_path": board}) is not None          # wants path
    assert "violations" in call("run_drc", path=board)                      # wants board_path
    with pytest.raises(Exception, match="schematic_path"):
        call("run_erc", board_path=board)                                   # a board is no schematic: said, not guessed


def test_a_batch_takes_the_names_of_the_list(board):
    add_track(board, points_mm=[[110, 115], [120, 115]], width_mm=0.25, layer="F.Cu")
    one = query_tracks(board)[0]["uuid"]
    pcb_apply(board, [{"op": "delete", "uuids": [one]}, {"op": "rotate", "ref": "R1", "rotation_deg": 90},
                      {"op": "edit.pad", "pads": ["R2.1"], "zone_connection": "solid"},
                      {"op": "add.via", "x_mm": 130, "y_mm": 120, "diameter_mm": 0.6, "drill_mm": 0.3}])
    now = call("list", footprints={"board_path": board})
    assert "90" in json.dumps(now)
    assert [t["kind"] for t in query_tracks(board)] == ["via"]


@pytest.mark.parametrize("op, said", [({"op": "delete_item", "uuids": ["x"]}, "delete_items"), ({"op": "run_drc"}, "by itself"),
                                      ({"op": "move", "ref": "R1", "x": 3}, "x_mm")])
def test_a_wrong_op_is_told_the_right_one(board, op, said):
    was = Path(board).read_bytes()
    with pytest.raises(Exception, match=said):
        pcb_apply(board, [op])
    assert Path(board).read_bytes() == was


def test_the_undo_that_the_router_offers_can_be_done(board):
    from kicad_mcp._copper.mcp.registry import ours
    from kicad_mcp._copper.project import Project, checkpoint
    cp = checkpoint(Project.from_board(Path(board)), "before-guided-route")
    add_track(board, points_mm=[[110, 115], [120, 115]], width_mm=0.25, layer="F.Cu")
    said = ours(f"checkpoint(action='restore', id='{Path(str(cp)).name}')")
    assert said.startswith("restore_checkpoint(checkpoint_id='")
    got = restore_checkpoint(board, Path(str(cp)).name)
    assert query_tracks(board) == [] and got["changed"] == ["b.kicad_pcb"]
    restore_checkpoint(board, got["undo_id"])           # and the undo itself undone
    assert len(query_tracks(board)) == 1
    assert list_checkpoints(board)


@pytest.fixture(scope="module")
def netlist_board(tmp_path_factory) -> str:
    from kicad_mcp.design.netlist_design import design_from_netlist
    d = tmp_path_factory.mktemp("buck")
    design_from_netlist(str(d), "buck", (Path(__file__).resolve().parents[1] / "benchmarks" / "boards" / "buck.net").read_text(encoding="utf-8"))
    pcb = str(next(d.rglob("buck.kicad_pcb")))
    set_board_outline(pcb, 100, 100, 60, 40)
    return pcb


def _where(pcb) -> dict:
    app.forget(pcb)
    return {f.GetReference(): app.fp_info(f) for f in app.load(pcb).GetFootprints()}


def test_a_plug_goes_to_the_edge_it_was_given_and_a_capacitor_to_its_pin(netlist_board, tmp_path):
    """A region used to be a wall: a socket held in one kept its mouth inside the board, and no plug could reach it."""
    import shutil
    from kicad_mcp.pcb.layout import auto_place
    pcb = str(shutil.copytree(Path(netlist_board).parent, tmp_path / "b") / "buck.kicad_pcb")
    plugs = sorted(r for r in _where(pcb) if r.startswith("J"))
    r = auto_place(pcb, effort=0, constraints={"edge": {plugs[0]: "right"}, "hot": ["U1"]})
    assert r["constraints_report"]["hard_ok"] and _where(pcb)[plugs[0]]["x_mm"] > 130


@pytest.mark.parametrize("cons, said", [({"edge": {"J1": "west"}}, "left, right, top, bottom"), ({"at_pin": {"C1": "U1.99"}}, "no pin"),
                                        ({"edge": {"J1": "left"}, "regions": {"J1": "right"}}, "doesn't reach the left edge")])
def test_a_choice_that_cant_be_is_said_before_the_work(netlist_board, cons, said):
    from kicad_mcp.explore.finish import finish_board
    was = Path(netlist_board).read_bytes()
    with pytest.raises(Exception, match=said):
        finish_board(netlist_board, constraints=cons)
    assert Path(netlist_board).read_bytes() == was


def test_what_went_wrong_leads_to_a_next_choice():
    from kicad_mcp.explore import told as T
    now = {"unplaced": 0, "open": 2, "errors": 0, "limits_missed": 0}
    trouble = {"trouble": {"open": [{"net": "A", "from": "U1.3", "to": "R1.1", "tightest_at": "U1.3", "in_the_way": ["C4"]}] * 2,
                           "open_by_part": {"U1": 2}, "room": {"U1": 2.5}}}
    said = T.next_step(now, trouble, {}, "top", False)
    assert said["verdict"] == "2 connections open" and "'U1': 2.5" in said["next"][0] and "C4" in said["next"][0]
    assert "next" not in T.next_step({**now, "open": 0}, {}, {}, "top", False)
    assert T.rank({**now, "open": 1}) < T.rank(now)


def test_a_long_tool_leaves_the_server_answering_and_says_how_far_it_is(monkeypatch):
    """A client gives up on a server that is silent for a minute; the layout of a board takes several."""
    import time
    told, busy = [], []

    class Ctx:
        async def report_progress(self, done, total=None, message=None):
            told.append((done, message))
    monkeypatch.setattr(app, "TELL_S", 0.02)
    monkeypatch.setattr(app.mcp, "get_context", lambda: Ctx())

    def slow():
        app.progress("routing")
        busy.append(1)
        time.sleep(0.3)
        busy.pop()
        return 7

    async def both():
        long = asyncio.ensure_future(app._aside("auto_place", slow))
        await asyncio.sleep(0.1)
        t = time.time()
        assert len(await app.mcp.list_tools()) > 10 and time.time() - t < 0.15
        quick = asyncio.ensure_future(app._here(lambda: not busy))
        return await long, await quick
    assert asyncio.run(both()) == (7, True)         # and two tools never touch KiCad's boards at once
    assert told and told[-1][1] == "routing" and [d for d, _ in told] == sorted(d for d, _ in told)


def _chip_board(tmp_path):
    """A board with a chip in the middle that has a heat pad, two resistors on its nets, and a ground pour below."""
    import pcbnew
    from kicad_mcp.pcb.routing import add_zone
    create_project(str(tmp_path), "h")
    pcb = str(next(tmp_path.rglob("h.kicad_pcb")))
    set_board_outline(pcb, 100, 100, 40, 30)
    place_footprint(pcb, "Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm", x_mm=120, y_mm=115, ref="U1", value="x")
    place_footprint(pcb, "Resistor_SMD:R_0603_1608Metric", x_mm=130, y_mm=115, ref="R1", value="1k")
    b = app.load(pcb)
    gnd, sig = (pcbnew.NETINFO_ITEM(b, n) for n in ("GND", "SIG"))
    b.Add(gnd), b.Add(sig)
    for p in b.FindFootprintByReference("U1").Pads():
        if p.GetNumber() in ("17", "1"):
            p.SetNet(gnd if p.GetNumber() == "17" else sig)
    r1 = {p.GetNumber(): p for p in b.FindFootprintByReference("R1").Pads()}
    r1["1"].SetNet(sig), r1["2"].SetNet(gnd)
    app.save(b, pcb)
    add_zone(pcb, "GND", layer="B.Cu")
    return pcb


def test_a_chips_heat_pad_gets_its_vias_and_the_check_stays_clean(tmp_path):
    """Catches: a heat pad left with no way down that the answer calls done, and vias set on something else's copper."""
    from kicad_mcp.explore import finish, told
    pcb = _chip_board(tmp_path)
    assert told.bare_heat_pads(app.load(pcb)) == ["U1.17"]
    was = finish._measure(pcb)
    put = finish._vias_under_chips(pcb)["vias_under_chips"]["U1.17"]
    vias = [t for t in query_tracks(pcb) if t["kind"] == "via"]
    assert put == len(vias) >= 1 and all(abs(v["x_mm"] - 120) < 0.85 and abs(v["y_mm"] - 115) < 0.85 and v["net"] == "GND" for v in vias)
    assert finish._measure(pcb)["errors"] <= was["errors"] and not told.bare_heat_pads(app.load(pcb))
    shield = app.load(pcb)          # every pad of a shield has one number: check_layout stopped on HackRF's with "max() iterable argument is empty"
    for p in shield.FindFootprintByReference("U1").Pads():
        p.SetNumber("1")
    assert told.bare_heat_pads(shield) == []


def test_a_track_that_goes_all_round_is_named(tmp_path):
    from kicad_mcp.explore import told
    pcb = _chip_board(tmp_path)
    add_track(pcb, points_mm=[[118.5, 114.2], [102, 114.2], [102, 102], [138, 102], [138, 115], [129.2, 115]], width_mm=0.2, net="SIG")
    assert any(s.startswith("SIG takes 8") for s in told._long_way_round(app.load(pcb)))


def test_a_chip_stands_at_the_angle_asked_for_and_a_capacitor_keeps_its_pin(tmp_path):
    """Catches: rotation or at_pin taken and then forgotten by the next look at the board."""
    from kicad_mcp.pcb.layout import auto_place
    pcb = _chip_board(tmp_path)
    for deg in (180, 270):
        auto_place(pcb, constraints={"rotation": {"U1": deg}, "at_pin": {"R1": "U1.1"}}, effort=0.2)
        u1 = app.load(pcb).FindFootprintByReference("U1")
        assert u1.GetOrientationDegrees() % 360 == deg
    assert app.load(pcb).FindFootprintByReference("R1").GetFieldText("Near") == "U1.1"
    with pytest.raises(ValueError, match="0, 90, 180 or 270"):
        auto_place(pcb, constraints={"rotation": {"U1": 45}})


def test_a_plug_takes_an_edge_and_a_part_of_the_board(tmp_path):
    from kicad_mcp.pcb import choices
    assert choices.both("J1", "left", [0, 0, 5, 30], [0, 0, 20, 15]) == [0, 0, 5, 15]
    with pytest.raises(ValueError, match="doesn't reach the left edge"):
        choices.both("J1", "left", [0, 0, 5, 30], [20, 0, 40, 30])


def test_a_picture_shows_the_parts_and_what_is_still_open(tmp_path):
    """Catches: a picture with nothing on it, or one that leaves out the open connection that the caller wants to see."""
    from PIL import Image
    from kicad_mcp.pcb.picture import TOP, render_board
    pcb = _chip_board(tmp_path)
    said = render_board(pcb, output=str(tmp_path / "p.png"), show=False)
    seen = {c for _, c in Image.open(said["file"]).getcolors(1 << 20)}
    yellow = lambda: sum(c[0] > 200 and c[1] > 200 and c[2] < 90 and c != (236, 214, 92) for c in seen)  # noqa: E731
    assert said["open"] == 2 and TOP in seen and yellow()
    add_track(pcb, points_mm=[[118.5, 114.25], [118.5, 113], [129.2, 113], [129.2, 115]], width_mm=0.2, net="SIG")
    assert render_board(pcb, output=str(tmp_path / "q.png"), show=False)["open"] == 1
    assert len(asyncio.run(app.mcp.call_tool("render", {"board": {"board_path": pcb, "output": str(tmp_path / "r.png")}}))) == 2


@pytest.mark.parametrize("now, worse", [({"tracks_mm": 635, "vias": 72}, None), ({"tracks_mm": 700, "vias": 94}, None), ({"tracks_mm": 900}, "900 mm"),
                                        ({"open": 1, "tracks_mm": 400}, "open 1, 0 before")])
def test_a_layout_that_is_as_good_is_kept_and_a_worse_one_says_what_lost(now, worse):
    """Catches: a layout with less track and fewer vias thrown away because nothing failed before either, without a word why."""
    from kicad_mcp.explore import told as T
    old = {"unplaced": 0, "open": 0, "errors": 0, "limits_missed": 0, "tracks_mm": 675, "vias": 94}
    said = T.why_worse(old, {**old, **now})
    assert said is None if worse is None else worse in said


def test_a_version_that_isnt_written_can_be_restored(board, tmp_path):
    from kicad_mcp.design.checkpoints import keep_copy
    was = Path(board).read_bytes()
    other = tmp_path / "other.kicad_pcb"
    other.write_bytes(was + b"\n")
    cid = keep_copy(board, "not-written", {Path(board).resolve(): other})["id"]
    assert Path(board).read_bytes() == was
    restore_checkpoint(board, cid)
    assert Path(board).read_bytes() == was + b"\n"


def test_parts_that_find_no_place_name_the_regions_that_overlap():
    from kicad_mcp.pcb import choices
    assert "J3 and J4 overlap" in choices.crowded({"J3": [0, 0, 8, 12], "J4": [0, 10, 8, 25], "U1": [20, 0, 40, 30]}, ["J3"])
    assert choices.crowded({"J3": [0, 0, 8, 10], "J4": [0, 10, 8, 25]}, ["J3"]) == ""


def test_the_same_choices_go_to_the_placer_that_takes_conditions(tmp_path):
    """Catches: a big choice that the new placer never hears of, or an entry that its list refuses."""
    from kicad_mcp.pcb import arrange_choices as choices, board_conditions, conditions
    from kicad_mcp.pcb.arrange import arrange
    from kicad_mcp.pcb.layout import snapshot
    pcb = _chip_board(tmp_path)
    snap = snapshot(app.load(pcb), pcb)
    want = {"regions": {"U1": "right"}, "rotation": {"U1": 180}, "apart": [{"refs": ["U1", "R1"], "min_mm": 12}], "hot": ["U1", "R1"]}
    said = choices.as_conditions(want, snap["footprints"], snap["outline"]["bbox"])
    assert [(c.quantity, c.by) for c in conditions.read(said)] == [("area", "agent"), ("gap", "agent"), ("gap", "agent")]
    pb = board_conditions.problem(snap, conditions.read(said))
    choices.narrow(pb, want, snap["outline"]["bbox"])
    x, _, turn, _ = arrange(pb)["at"]["U1"]
    assert x > 120 and turn == 2


def test_edges_regions_and_angles_hold_together(tmp_path):
    """Catches: a plug with a region that stands inside the board instead of at the edge, an edge that is ignored for a part whose footprint
    shows no opening, an angle that brings a plug's body over the border."""
    from kicad_mcp.pcb import arrange_choices, board_conditions, conditions
    from kicad_mcp.pcb.arrange import arrange
    from kicad_mcp.pcb.arrange.data import box_at
    from kicad_mcp.pcb.layout import snapshot
    pcb = _chip_board(tmp_path)
    snap = snapshot(app.load(pcb), pcb)
    whole = snap["outline"]["bbox"]
    for want, side in (({"edge": {"U1": "left"}}, 0), ({"edge": {"U1": "bottom"}, "rotation": {"U1": 90}}, 3), ({"edge": {"U1": "top"}, "regions": {"U1": "right"}}, 1)):
        pb = board_conditions.problem(snap, conditions.read(arrange_choices.as_conditions(want, snap["footprints"], whole)))
        arrange_choices.narrow(pb, arrange_choices.PA.validate(want, {d["ref"] for d in snap["footprints"]}, whole), whole)
        x, y, turn, _ = arrange(pb)["at"]["U1"]
        body = box_at(next(b.box for b in pb.bodies if b.name == "U1"), turn)
        at = (body[0] + x, body[1] + y, body[2] + x, body[3] + y)
        assert abs(at[side] - pb.box[side]) < .01, (want, at, pb.box)
        assert "rotation" not in want or turn == 1
        assert "regions" not in want or at[0] >= (whole[0] + whole[2]) / 2 - .01


def test_no_part_is_set_down_on_words_drawn_in_copper(tmp_path):
    """Catches: pads on a text in the copper layer, which KiCad's check finds as a short after minutes of routing."""
    import pcbnew
    from kicad_mcp.pcb.arrange_choices import placed
    from kicad_mcp.pcb.layout import snapshot
    pcb = _chip_board(tmp_path)
    b = app.load(pcb)
    x0, y0, x1, y1 = snapshot(b, pcb)["outline"]["bbox"]
    t = pcbnew.PCB_TEXT(b)
    t.SetText("REV A")
    t.SetLayer(pcbnew.F_Cu)
    t.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM((x0 + x1) / 2), pcbnew.FromMM((y0 + y1) / 2)))
    t.SetTextSize(pcbnew.VECTOR2I(pcbnew.FromMM(3), pcbnew.FromMM(3)))
    b.Add(t)
    app.save(b, pcb)
    placed(pcb)
    b = app.load(pcb)
    words = next(d for d in b.GetDrawings() if d.GetClass() == "PCB_TEXT").GetBoundingBox()
    assert not [f.GetReference() for f in b.GetFootprints() if any(p.GetBoundingBox().Intersects(words) for p in f.Pads())]


def test_a_part_with_no_place_is_told_apart_before_any_routing(tmp_path):
    """Catches: minutes of routing for a board that lacks its main chip, a region in words that is smaller than the part, and an answer that
    doesn't say which locked part is in the way."""
    from kicad_mcp.explore.finish import finish_board
    from kicad_mcp.pcb import arrange_choices as CH
    from kicad_mcp.pcb.layout import snapshot
    from kicad_mcp.pcb.place_board import place_board
    pcb = _chip_board(tmp_path)
    snap = snapshot(app.load(pcb), pcb)
    x0, y0, x1, y1 = snap["outline"]["bbox"]
    w = max(next(d["lbbox"] for d in snap["footprints"] if d["ref"] == "U1")[2:]) * 2
    named = CH.as_conditions({"regions": {"U1": "center"}}, snap["footprints"], [x0, y0, x0 + w, y0 + w])
    assert named[0]["inside"] == [x0, y0, x0 + w, y0 + w]           # a board no larger than the chip: its middle is all of it
    small = {"regions": {"U1": [x0, y0, x0 + 2, y1]}}        # as long as the board and too narrow for any part
    assert "region is smaller" in place_board(pcb, constraints=small, seeds=1)["no_place"][0]
    r = finish_board(pcb, constraints=small, tries=1)
    assert not r["ok"] and "1 parts with no place" in r["verdict"] and "smaller" in r["next"][0] and not r["tracks_mm"], r
    others = [d for d in snap["footprints"] if d["ref"] != "U1"][0]
    b = app.load(pcb)
    f = next(f for f in b.GetFootprints() if f.GetReference() == others["ref"])
    import pcbnew
    f.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x0 + 6), pcbnew.FromMM(y0 + 6)))
    f.SetLocked(True)
    app.save(b, pcb)
    r = place_board(pcb, constraints={"regions": {"U1": [x0, y0, x0 + w + 2, y0 + w + 2]}}, seeds=1)
    assert "U1" not in r.get("unplaced", []) or others["ref"] in r["no_place"][0], r


def test_a_kind_under_another_verb_is_pointed_to(tmp_path):
    """Catches: a list of fifty kinds for an answer, when the one asked for is there under another verb."""
    with pytest.raises(Exception, match=r"did you mean set\(net_class=...\)"):
        asyncio.run(app.mcp.call_tool("tool_help", {"name": "add.net_class"}))
    with pytest.raises(Exception, match="near it here: .*footprint_properties"):
        asyncio.run(app.mcp.call_tool("get", {"properties": {"board_path": "x"}}))


def test_a_pin_named_for_a_part_can_be_taken_back(tmp_path):
    """Catches: at_pin that stays with a part for good, whatever the caller learns later."""
    from kicad_mcp.pcb.arrange_choices import placed
    from kicad_mcp.pcb.layout import snapshot
    pcb = _chip_board(tmp_path)
    near = lambda: next(d.get("near") for d in snapshot(app.load(pcb), pcb)["footprints"] if d["ref"] == "R1")  # noqa: E731
    placed(pcb, {"at_pin": {"R1": "U1.1"}})
    assert near() == "U1.1"
    placed(pcb)
    assert near() == "U1.1"
    placed(pcb, {"at_pin": {"R1": None}})
    assert near() is None


def test_a_label_keeps_off_a_notch_and_a_locked_plug_over_the_edge_has_its_place(tmp_path):
    """Catches: a label set down in a notch of the board, and a plug its owner locked over the edge told as a part with no place."""
    import pcbnew
    from kicad_mcp.explore.stands import check_layout
    from kicad_mcp.pcb.board_shapes import set_board_shape
    from kicad_mcp.pcb.edge_silk import outline_of
    from kicad_mcp.pcb.layout import snapshot, tidy_silkscreen
    pcb = _chip_board(tmp_path)
    x0, y0, x1, y1 = snapshot(app.load(pcb), pcb)["outline"]["bbox"]
    mid = (x0 + x1) / 2
    set_board_shape(pcb, "polygon", points_mm=[[x0, y0], [mid - 3, y0], [mid - 3, y0 + 8], [mid + 3, y0 + 8], [mid + 3, y0], [x1, y0], [x1, y1], [x0, y1]])
    b = app.load(pcb)
    r, u = (next(f for f in b.GetFootprints() if f.GetReference() == n) for n in ("R1", "U1"))
    r.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(mid), pcbnew.FromMM(y0 + 9.5)))        # right below the notch
    u.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x1), pcbnew.FromMM((y0 + y1) / 2)))
    u.SetLocked(True)
    app.save(b, pcb)
    tidy_silkscreen(pcb)
    b = app.load(pcb)
    box, area = next(f for f in b.GetFootprints() if f.GetReference() == "R1").Reference().GetBoundingBox(), outline_of(b)
    assert all(area.Contains(pcbnew.VECTOR2I(x, y)) for x in (box.GetLeft(), box.GetCenter().x, box.GetRight()) for y in (box.GetTop(), box.GetBottom()))
    assert not check_layout(pcb)["now"].get("off_the_board")


def test_a_piece_cut_off_from_its_pour_is_named_by_its_pads(tmp_path):
    """Catches: an open ground that KiCad names by the zone alone, so that whoever has to join it must trace the islands by hand."""
    import pcbnew
    from kicad_mcp.pcb.cut_off import cut_off, pieces
    from kicad_mcp.pcb.routing import _fill, add_track, add_zone
    pcb = _chip_board(tmp_path)
    b = app.load(pcb)
    x0, y0, x1, y1 = __import__("kicad_mcp.pcb.layout", fromlist=["snapshot"]).snapshot(b, pcb)["outline"]["bbox"]
    net = next(p.GetNetname() for f in b.GetFootprints() if f.GetReference() == "R1" for p in f.Pads() if p.GetNetname())
    mine = [(f.GetReference(), p.GetNumber()) for f in b.GetFootprints() for p in f.Pads() if p.GetNetname() == net]
    step = (x1 - x0) / (len(mine) + 1)
    for k, ref in enumerate(sorted({r for r, _ in mine})):
        next(f for f in b.GetFootprints() if f.GetReference() == ref).SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x0 + step * (k + 1)), pcbnew.FromMM((y0 + y1) / 2)))
    app.save(b, pcb)
    add_zone(pcb, net, layer="F.Cu", fill=False)
    _fill(pcb)
    app.forget(pcb)
    assert cut_off(app.load(pcb), {net}) == [] and len(pieces(app.load(pcb), net)) == 1
    other = next(p.GetNetname() for p in app.load(pcb).GetPads() if p.GetNetname() and p.GetNetname() != net)
    wall = x0 + step * 1.5
    add_track(pcb, [[wall, y0 + 0.01], [wall, y1 - 0.01]], width_mm=0.3, net=other)         # another net's track right through the pour
    _fill(pcb)
    app.forget(pcb)
    cut, = cut_off(app.load(pcb), {net})
    assert cut["net"] == net and cut["pads"] and cut["layers"] == ["F.Cu"] and cut["mm2"] > 1


def test_a_change_that_makes_it_worse_is_taken_back_in_the_same_call(tmp_path):
    """Catches: five calls for each thing tried on a routed board: save a copy, change it, refill, check, go back."""
    pcb = _chip_board(tmp_path)
    line = [[118.5375, 114.25], [118.5375, 111.0], [127.0, 111.0], [129.175, 113.2], [129.175, 115.0]]
    good = pcb_apply(pcb, [{"op": "track", "net": "SIG", "layer": "F.Cu", "points_mm": line, "width_mm": 0.2}], undo_if_worse=True)
    assert good["open"] == [2, 1] and good["errors"] == [0, 0] and "undone" not in good
    before = Path(pcb).read_bytes()
    bad = pcb_apply(pcb, [{"op": "track", "net": "GND", "layer": "F.Cu", "points_mm": [[125.0, 110.0], [125.0, 112.0]]}], undo_if_worse=True)
    assert bad["undone"] and not bad["saved"] and bad["short"][0]["net"] == "GND" and bad["short"][0]["touches"] == "SIG"    # KiCad renames it: its check finds nothing
    joined = pcb_apply(pcb, [{"op": "track", "net": "GND", "layer": "F.Cu", "points_mm": [[130.825, 115.0], [129.175, 115.0]]}], undo_if_worse=True)
    assert joined["undone"] and joined["errors"][1] > 0 and joined["new"][0]["between"]
    assert Path(pcb).read_bytes() == before and _query(pcb, ["GND", "SIG"])["count"] == 4


def test_what_an_agent_guesses_at_is_understood(tmp_path):
    """Catches: twenty refused calls of one agent, all for two reads whose names it had nearly right."""
    pcb = _chip_board(tmp_path)
    assert app.call_family("get", footprint={"board_path": pcb, "ref": "U1"}) == app.call_family("get", footprint_properties={"board_path": pcb, "ref": "U1"})
    assert app.call_family("get", library_footprint={"library": "Resistor_SMD", "name": "R_0603_1608Metric"})["pads"]
    with pytest.raises(ValueError, match="no kind footprint"):
        app.call_family("set", footprint={"board_path": pcb, "ref": "U1"})         # what changes something isn't guessed at
    for x in ([110, 110], [112, 110]), ([110, 125], [135, 125]):
        add_track(pcb, list(x), net="GND")
    pcb_apply(pcb, [{"op": "delete(tracks=...)", "net": ["GND", "SIG"], "rect_mm": [105, 105, 115, 120]}])
    assert [t["start_mm"] for t in _query(pcb, "GND")["items"]] == [[110, 125]]


def test_a_region_as_large_as_its_part_holds_it(tmp_path):
    """Catches: no answer but "cannot unpack NoneType" where a part has but one place to stand."""
    from kicad_mcp.pcb import arrange_choices as CH
    pcb = _chip_board(tmp_path)
    b = CH.read(pcb, {}, None, [], None)[0]
    w, h = next((d["lbbox"][2] - d["lbbox"][0], d["lbbox"][3] - d["lbbox"][1]) for d in b["footprints"] if d["ref"] == "U1")
    r = CH.placed(pcb, {"regions": {"U1": [118 - w / 2 - .1, 114 - h / 2 - .1, 118 + w / 2 + .1, 114 + h / 2 + .1]}}, apply=False)
    assert not r["unplaced"]


def test_two_pictures_in_one_call(tmp_path, monkeypatch):
    """Catches: an answer that is shortened for each picture and then once more for both: "'file'", though the pictures were drawn."""
    pcb = _chip_board(tmp_path)
    made = lambda board_path, output=None, side="top", **_: {"file": side, "width": 1, "height": 1, "missing_3d_models": []}  # noqa: E731
    monkeypatch.setitem(app._ALL, "render_3d", (made, *app._ALL["render_3d"][1:]))
    r = asyncio.run(app.mcp.call_tool("render", {"3d": [{"board_path": pcb}, {"board_path": pcb, "side": "bottom"}]}))
    said = json.loads((r[0] if isinstance(r, tuple) else r)[0].text)
    assert "top" in json.dumps(said) and "bottom" in json.dumps(said)


def test_a_parts_own_label_is_edited_and_one_kind_is_a_kind(tmp_path):
    """Catches: the check names a part's label by its uuid, and edit(text) knows no such item; "track" refused where "tracks" is asked."""
    from kicad_mcp.checks.cli_tools import run_drc
    pcb = _chip_board(tmp_path)
    label = app.load(pcb).FindFootprintByReference("R1").Reference().m_Uuid.AsString()
    assert app.call_family("edit", text={"board_path": pcb, "uuid": label, "mirrored": True})["mirrored"]
    assert app.load(pcb).FindFootprintByReference("R1").Reference().IsMirrored()
    add_track(pcb, [[110, 110], [112, 110]], net="GND")
    app.call_family("set", items_locked={"board_path": pcb, "locked": True, "kinds": ["track"]})
    assert all(t.IsLocked() for t in app.load(pcb).GetTracks())
    assert "parity_details" not in run_drc(pcb, types=["clearance"])


def test_a_ground_that_was_never_routed_says_so(tmp_path):
    """Catches: an analog ground with no pour, which the router leaves alone, told as pads that something stands in the way of."""
    import pcbnew
    from kicad_mcp.explore.stands import check_layout
    from kicad_mcp.pcb.guided_route import route_board
    pcb = _chip_board(tmp_path)
    for k in range(4):
        place_footprint(pcb, "Resistor_SMD:R_0603_1608Metric", x_mm=106 + 4 * k, y_mm=105, ref=f"R{k + 2}", value="1k")
    b = app.load(pcb)
    b.Add(gnda := pcbnew.NETINFO_ITEM(b, "GNDA"))
    for k in range(4):
        for p in b.FindFootprintByReference(f"R{k + 2}").Pads():
            p.SetNet(gnda)
    app.save(b, pcb)
    route_board(pcb)
    got = check_layout(pcb)
    assert got["trouble"]["no_pour"] == [{"net": "GNDA", "pads": 8}] and "GNDA" in got["next"][0] and "pour" in got["next"][0], got
    assert not any(o["net"] == "GNDA" for o in got["trouble"].get("open", ()))


def test_a_plug_that_faces_into_the_board_comes_first(tmp_path):
    """Catches: two serial sockets with their openings over the board, and an answer that speaks of track and capacitors only."""
    from kicad_mcp.explore import finish as F, told as T
    from kicad_mcp.explore.stands import check_layout
    pcb = _chip_board(tmp_path)
    place_footprint(pcb, "Connector_JST:JST_PH_S4B-PH-K_1x04_P2.00mm_Horizontal", x_mm=133, y_mm=106, ref="J1", value="x", rotation_deg=0)
    from kicad_mcp.pcb.edge_check import check_edge_connectors
    faces = check_edge_connectors(pcb)["connectors"][0]["faces"]
    assert faces == "bottom"                                  # 6 mm from the top edge, 24 mm of board before it
    got = check_layout(pcb)
    assert not got["ok"] and got["verdict"].startswith("1 plugs that face into the board") and "constraints.edge {'J1': 'top'}" in got["next"][0], got
    row = lambda name, **kw: {"name": name, "open": 0, "errors": 0, "tracks_mm": 1.0, "vias": 0, **kw}  # noqa: E731
    assert min([row("a", facing_in=1), row("b", open=1)], key=F._rank)["name"] == "b" and not F._clean(row("a", facing_in=1))
    b = app.load(pcb)
    b.FindFootprintByReference("J1").SetLocked(True)
    app.save(b, pcb)
    assert T.facing_in(pcb) == [] and any(s.startswith("J1 faces bottom") for s in T.look_at(pcb)["look_at"])     # its owner's word: said, no fault


def test_a_part_over_the_edge_has_its_place_as_long_as_its_pads_are_on_the_board(tmp_path):
    """Catches: a plug whose body hangs over the edge, as it should, told as a part with no place."""
    from kicad_mcp.explore.stands import check_layout
    pcb = _chip_board(tmp_path)
    place_footprint(pcb, "Connector_JST:JST_PH_S4B-PH-K_1x04_P2.00mm_Horizontal", x_mm=116, y_mm=124, ref="J1", value="x")
    place_footprint(pcb, "Resistor_SMD:R_0603_1608Metric", x_mm=100, y_mm=110, ref="R7", value="1k")
    got = check_layout(pcb)
    assert got["now"]["off_the_board"] == ["R7"] and not got["now"]["facing_in"], got        # one of R7's pads is off it
