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
