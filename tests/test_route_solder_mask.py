"""What a board's own setup asks of a track, no more and no less: its gap to the openings in the solder mask, and its least width.

Why: measured with KiCad's own check, copper of another net has to keep the mask's margin from a pad, and what the project adds to it. The router added
half of the least web of mask as well, which KiCad asks for between two openings only."""
from __future__ import annotations

from kicad_mcp._copper.pcb.core.board import Board
from kicad_mcp._copper.pcb.core.oracle import Oracle
from kicad_mcp._copper.pcb.guided.model import local_overrides_from_file

RULE = {"width": 0.15, "clearance": 0.15, "via": 0.6, "drill": 0.3}


def _pad(name, net, x, y, half):
    return {"ref": name, "num": "", "net": net, "x": x, "y": y, "kind": "smd", "layers": [0], "shapes": [[[0], "box", [x, y, 1, 0, half, half, 0]]]}


def test_a_pins_track_gets_out_where_the_solder_mask_between_the_pins_is_thinner_than_the_board_asks(tmp_path):
    """KiCad asks for the least web of solder mask between two openings. The router asked half of it of copper beside an opening too: 0.225 mm where
    KiCad asks 0.1. A 0.254 mm track out of a pad of a chip with pins 0.5 mm apart has 0.223 mm, and 15 of a board's 83 connections stayed open."""
    board = Board({"layers": ["T", "B"], "rules": {"clearance": 0.1, "track_width": 0.1}, "nets": {n: RULE for n in "ABC"},
                   "outline": {"polys": [{"o": [[0, 0], [9, 0], [9, 9], [0, 9]]}]},
                   "pads": [_pad(n, n, 4, 4 + 0.5 * k, 0.15) for k, n in enumerate("ABC")]})
    path = tmp_path / "b.kicad_pcb"
    path.write_text('(kicad_pcb (setup (pad_to_mask_clearance 0.1) (solder_mask_min_width 0.25)))', encoding="utf-8")
    shut = lambda: Oracle(board, overrides=local_overrides_from_file(path)).seg_ok(0, 4, 4.5, 7, 4.5, 0.254, "B", clearance=0.2)  # noqa: E731
    assert not shut()
    path.with_suffix(".kicad_pro").write_text('{"board": {"design_settings": {"rules": {"solder_mask_to_copper_clearance": 0.13}}}}', encoding="utf-8")
    assert shut()                                           # this one KiCad does ask of copper


def test_a_pairs_width_is_never_below_the_boards_least():
    """KiCad gives every net class a pair width of 0.2 mm. On a board that allows no track under 0.254 mm the router refused to start, for that one line
    of its setup: all 999 connections stayed open."""
    from kicad_mcp._copper.pcb.guided import plan
    pair = {"USB_P": {**RULE, "dp_width": 0.2, "dp_gap": 0.2}, "USB_N": {**RULE, "dp_width": 0.2, "dp_gap": 0.2}}
    board = Board({"layers": ["T", "B"], "rules": {"clearance": 0.1, "track_width": 0.254}, "nets": pair,
                   "outline": {"polys": [{"o": [[0, 0], [9, 0], [9, 9], [0, 9]]}]},
                   "pads": [_pad(f"{r}{n[-1]}", n, x, 4 + k, 0.2) for k, n in enumerate(pair) for r, x in (("A", 1), ("B", 8))]})
    got = plan.resolve(board, {"diff_pairs": [{"p": "USB_P", "n": "USB_N"}]})
    assert {got.nets[n].width for n in pair} == {0.254}
