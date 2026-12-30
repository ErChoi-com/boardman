"""pcbnew keeps a project's settings in memory for as long as it runs. A change made to the .kicad_pro by anything else
(finish_board's own workers, a checkpoint restored, the user in KiCad) used to be put back by the next edit."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.pcb import board as B
from kicad_mcp.app import forget, load, save
from kicad_mcp.pcb.pcb_more import set_net_color
from kicad_mcp.pcb.routing import assign_net
from kicad_mcp.pcb.rules import _class_info, _classes, set_net_class


def _track(board) -> float:
    return json.loads(Path(board).with_suffix(".kicad_pro").read_text(encoding="utf-8"))["net_settings"]["classes"][0]["track_width"]


def _change(board, width: float) -> None:
    pro = Path(board).with_suffix(".kicad_pro")
    d = json.loads(pro.read_text(encoding="utf-8"))
    d["net_settings"]["classes"][0]["track_width"] = width
    pro.write_text(json.dumps(d), encoding="utf-8")


def test_a_change_from_outside_is_seen_and_outlives_the_next_edit(board):
    set_net_class(board, "Default", track_width_mm=0.4)
    for width, drop in ((0.31, False), (0.17, True)):
        load(board)
        _change(board, width)
        if drop:
            forget()
        assert _class_info(_classes(load(board))["Default"])["track_width_mm"] == width
        B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", f"R{drop:d}", "1k", 110 + 10 * drop, 110)
        assert _track(board) == width


@pytest.mark.parametrize("bad", [{"op": "move_footprint", "ref": "NOPE", "x_mm": 1, "y_mm": 1},
                                 {"op": "move_footprint", "reference": "NOPE", "x_mm": 1, "y_mm": 1}], ids=["no such part", "no such argument"])
def test_a_failed_batch_leaves_no_net_class_behind(board, bad):
    """It said "Nothing was saved", but the class stayed in memory and the next edit wrote it to the disk."""
    from kicad_mcp.design.batch import pcb_apply
    set_net_class(board, "Default", track_width_mm=0.3)
    with pytest.raises((RuntimeError, ValueError), match="Nothing was saved"):
        pcb_apply(board, [{"op": "set_net_class", "name": "Default", "track_width_mm": 0.7}, bad])
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    assert _track(board) == 0.3


def test_what_a_tool_writes_into_the_project_stays(board):
    """A net's colour goes straight into the project file: the next edit used to lose it."""
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    assign_net(board, "GND", ["R1.1"])
    set_net_color(board, "GND", "#FF7D00")
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R2", "1k", 120, 110)
    kept = json.loads(Path(board).with_suffix(".kicad_pro").read_text(encoding="utf-8"))["net_settings"]["net_colors"]
    assert list(kept) == ["GND"]


def test_a_board_held_over_such_a_change_is_not_saved(board):
    """Its settings are gone from memory, and saving it ended the whole program."""
    old = load(board)
    _change(board, 0.29)
    load(board)
    with pytest.raises(RuntimeError, match="changed on disk while this edit was made"):
        save(old, board)
    assert _track(board) == 0.29


def test_a_board_reached_by_another_path_or_read_by_another_tool_first(board, work):
    """pcbnew keeps a project for each spelling of its path, and some tools read a board by themselves."""
    import os
    import pcbnew
    pcbnew.LoadBoard(board)             # as export_board_plot does
    _change(board, 0.77)
    assert _class_info(_classes(load(board))["Default"])["track_width_mm"] == 0.77
    link = work / "link"
    try:
        os.symlink(Path(board).parent, link, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not make links")
    set_net_class(str(link / Path(board).name), "Default", track_width_mm=0.3)
    forget()
    _change(board, 0.24)
    load(board)
    B.place_footprint(str(link / Path(board).name), "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    assert _track(board) == 0.24
    for path, width in ((board, 0.31), (str(link / Path(board).name), 0.32), (board, 0.33)):
        set_net_class(path, "Default", track_width_mm=width)        # what each way of writing it saves, the other reads
        forget()
        for other in (board, str(link / Path(board).name)):
            assert _class_info(_classes(load(other))["Default"])["track_width_mm"] == width
            forget()


def test_a_tool_that_reads_a_board_by_itself_sees_the_change_too(board):
    from kicad_mcp.app import read_board
    read_board(board)
    _change(board, 0.41)
    b = read_board(board)
    assert _class_info(_classes(b)["Default"])["track_width_mm"] == 0.41 and b is not load(board)


def test_every_board_still_held_is_refused(board):
    first = load(board)
    forget()
    load(board)
    _change(board, 0.21)
    load(board)
    with pytest.raises(RuntimeError, match="changed on disk"):
        save(first, board)


def test_an_assertion_in_kicad_opens_no_dialog(board):
    """A via's width without a layer is one. On Windows its dialog held the whole server; here the answer comes back."""
    import pcbnew
    from kicad_mcp.pcb.routing import add_via
    add_via(board, 110, 110, size_mm=0.8, drill_mm=0.4)
    via = next(t for t in load(board).GetTracks() if t.Type() == pcbnew.PCB_VIA_T)
    assert via.GetWidth() == 800000
