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
                                        ({"edge": {"J1": "left"}, "regions": {"J1": "right"}}, "one of them")])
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
    told = []

    class Ctx:
        async def report_progress(self, done, total=None, message=None):
            told.append((done, message))
    monkeypatch.setattr(app, "TELL_S", 0.02)
    monkeypatch.setattr(app.mcp, "get_context", lambda: Ctx())

    def slow():
        app.progress("routing")
        time.sleep(0.3)
        return 7

    async def both():
        long = asyncio.ensure_future(app._aside("auto_place", slow))
        await asyncio.sleep(0.1)
        t = time.time()
        assert len(await app.mcp.list_tools()) > 10 and time.time() - t < 0.15
        quick = asyncio.ensure_future(app._here(lambda: long.done()))
        return await long, await quick
    assert asyncio.run(both()) == (7, True)         # and two tools never touch KiCad's boards at once
    assert told and told[-1][1] == "routing" and [d for d, _ in told] == sorted(d for d, _ in told)
