"""What the placer says is weak in a layout: judgement.py, and that it reaches whoever asks for one."""
import json

import numpy as np

from kicad_mcp.pcb import judgement as J
from kicad_mcp.pcb.arrange.data import Body, Problem
from kicad_mcp.pcb.arrange.layout import Layout


def _layout(at, want=0.0):
    """A of four pins to B, C of two to D; every body 4 x 4 mm."""
    def chip(name, nets):
        return Body(name, (-2, -2, 2, 2), [(n, 1.5, -1.5 + k) for k, n in enumerate(nets)])
    pb = Problem((0, 0, 60, 60), [chip("A", ["n0", "n1", "n2", "n3"]), chip("B", ["n0", "n1", "n2", "n3"]), chip("C", ["m0", "m1"]), chip("D", ["m0", "m1"])])
    pb.need = np.zeros((4, 4))
    pb.want = np.full((4, 4), float(want)) - np.eye(4) * want
    return Layout(pb, [at[b.name] for b in pb.bodies])


def test_a_chip_short_of_room_is_named_with_what_stands_there():
    """Catches: a crowded chip that shows only once the router has failed at it."""
    got = J.of(_layout({"A": (10, 10, 0, 0), "B": (14.5, 10, 0, 0), "C": (40, 40, 0, 0), "D": (50, 40, 0, 0)}, want=2.0), ["A", "B", "C", "D"])
    assert {r["part"] for r in got["wants_room"]} == {"A", "B"} and got["wants_room"][0]["short_mm"] == 1.5 and got["wants_room"][0]["beside"] in (["A"], ["B"])


def test_lines_that_cross_and_chips_apart_are_named_by_their_chips():
    at = {"A": (10, 30, 0, 0), "B": (50, 30, 0, 0), "C": (30, 10, 0, 0), "D": (30, 50, 0, 0)}
    got = J.of(_layout(at), ["A", "B", "C", "D"])
    crossed, = [r for r in got["lines_cross"] if len(r["lines_of"]) == 2]
    assert sorted(crossed["lines_of"]) == ["A-B", "C-D"] and crossed["times"] == 8
    assert got["far_apart"] == [{"parts": ["A", "B"], "lines": 4, "apart_mm": 36.0}] and "wants_room" not in got      # C and D share too few to count
    near = {**at, "B": (14.5, 30, 0, 0), "C": (40, 10, 0, 0), "D": (44.5, 10, 0, 0)}
    assert "far_apart" not in J.of(_layout(near), ["A", "B", "C", "D"])


def test_a_layout_only_tried_comes_with_the_placers_judgement(tmp_path):
    """Catches: an agent that is told where parts would go and not what is weak in it, nor what the other seeds came to."""
    from pathlib import Path
    from test_agent_calls import _chip_board
    from kicad_mcp import app
    pcb = _chip_board(tmp_path)
    before = Path(pcb).read_bytes()
    r = app.call_family("place", board={"board_path": pcb, "apply": False, "seeds": 2})
    other, = r["other_layouts"]
    assert Path(pcb).read_bytes() == before and other["seed"] != r["seed"] and other["stands"].keys() == r["stands"].keys() == {"U1"} and "wires_mm" in other
    assert len(json.dumps(r)) < 2000
