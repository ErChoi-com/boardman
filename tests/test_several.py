"""One call of a family with several things in it: they run in turn, each answers, and where files change it is all or nothing.

The mistakes worth catching: half of a list written when a later item fails, an answer that says which item failed wrongly, an item given
another file's name than the caller meant, and a reading call that loses the good answers with the bad one."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from kicad_mcp import app, several
from kicad_mcp.design.project import create_project
from kicad_mcp.pcb.board import board_info, list_footprints, place_footprint, set_board_outline


def call(name, **args):
    return json.loads("".join(b.text for b in asyncio.run(app.mcp.call_tool(name, args))))


@pytest.fixture
def board(tmp_path) -> str:
    create_project(str(tmp_path), "b")
    pcb = str(next(tmp_path.rglob("b.kicad_pcb")))
    set_board_outline(pcb, 100, 100, 40, 30)
    for ref, x in (("R1", 110), ("R2", 125)):
        place_footprint(pcb, "Resistor_SMD:R_0805_2012Metric", x_mm=x, y_mm=110, ref=ref, value="1k")
    return pcb


def at(pcb) -> dict:
    return {f["ref"]: (f["x_mm"], f["y_mm"], f["rotation_deg"] % 360, f["side"]) for f in list_footprints(pcb)}


def test_a_list_and_two_kinds_run_in_turn_and_answer_one_by_one(board):
    got = call("move", footprint=[{"board_path": board, "ref": "R1", "x_mm": 112}, {"ref": "R2", "turn_deg": 90, "side": "bottom"}],
               align={"refs": ["R1", "R2"], "axis": "y"})
    assert [next(iter(g)) for g in got] == ["footprint", "footprint", "align"]
    now = at(board)
    assert now["R1"][:2] == (112, 110) and now["R2"][3] == "bottom"


@pytest.mark.parametrize("bad, said", [({"ref": "R9", "x_mm": 1}, "2 of 2.*No footprint 'R9'.*Nothing was changed"),
                                       ({"ref": "R2", "x": 1}, "2 of 2.*takes no 'x'.*Nothing was run")])
def test_all_or_nothing_where_files_change(board, bad, said):
    was = Path(board).read_bytes()
    with pytest.raises(Exception, match=said):
        call("move", footprint=[{"board_path": board, "ref": "R1", "x_mm": 112}, bad])
    assert Path(board).read_bytes() == was and at(board)["R1"][0] == 110


def test_a_look_answers_what_it_can(board):
    got = call("get", pads=[{"board_path": board, "ref": "R9"}, {"ref": "R1"}])
    assert "R9" in got[0]["pads"]["error"] and len(got[1]["pads"]) == 2


def test_the_file_left_out_is_the_one_before_it_and_only_of_its_own_kind(board):
    assert len(call("list", footprints=[{"board_path": board, "ref": "R1"}, {"ref": "R2"}])) == 2
    with pytest.raises(Exception, match="schematic_path"):          # a board is no schematic
        call("list", footprints={"board_path": board}, sheets={})


def test_a_list_may_come_as_text(board):
    assert several.jobs_of({"pads": json.dumps([{"ref": "R1"}, {"ref": "R2"}])}) == [("pads", {"ref": "R1"}), ("pads", {"ref": "R2"})]


def test_what_a_merged_kind_took_over_still_answers(board):
    """Catches: a kind taken off the list whose name, args or result went with it."""
    call("move", footprints={"board_path": board, "moves": [{"ref": "R1", "x_mm": 111, "y_mm": 111}]})
    call("move", rotate={"board_path": board, "ref": "R1", "degrees": 90})
    call("set", footprint_side={"board_path": board, "ref": "R1", "side": "bottom"})
    assert at(board)["R1"][:2] == (111, 111) and at(board)["R1"][3] == "bottom"
    assert "overlaps" in call("get", layout_report={"board_path": board})
    assert call("get", board_extents={"board_path": board})["outline_mm"] == board_info(board)["extents"]["outline_mm"]


@pytest.mark.parametrize("args, want", [({"rotation_deg": 90}, (110, 110, 90, "top")), ({"x_mm": 2, "relative": True}, (112, 110, 0, "top")),
                                        ({"turn_deg": 270, "y_mm": 105}, (110, 105, 270, "top")), ({"side": "top"}, (110, 110, 0, "top"))])
def test_where_a_part_stands_keeps_what_isnt_said(board, args, want):
    call("move", footprint={"board_path": board, "ref": "R1", **args})
    assert at(board)["R1"] == want


def test_tracks_are_changed_by_what_they_are(board):
    from kicad_mcp.pcb.pcb_more import query_tracks
    call("add", track=[{"board_path": board, "points_mm": [[110, 115], [120, 115]], "width_mm": 0.2},
                       {"points_mm": [[110, 118], [120, 118]], "width_mm": 0.6}])
    assert call("edit", tracks={"board_path": board, "thinner_than_mm": 0.5, "width_mm": 0.4}) == {"changed": 1}
    assert sorted(t["width_mm"] for t in query_tracks(board)["items"]) == [0.4, 0.6]
    with pytest.raises(Exception, match="not both"):
        call("edit", tracks={"board_path": board, "uuids": ["x"], "of_net": "GND", "width_mm": 1})


def test_how_a_layout_stands_in_one_answer_and_nothing_written(board):
    was = Path(board).read_bytes()
    call("move", footprint={"board_path": board, "ref": "R1", "x_mm": 124})
    was = Path(board).read_bytes()
    got = call("check", layout={"board_path": board})
    assert not got["ok"] and got["now"]["overlaps"] == [["R1", "R2"]] and not got["routed"]
    assert Path(board).read_bytes() == was
