"""The router's core on its own (core/route.py): plain numbers in, plain numbers out, with no KiCad anywhere near."""
from __future__ import annotations

import json
import subprocess
import sys
from math import hypot
from pathlib import Path

from kicad_mcp._copper.pcb.core.route import route

PCB = Path(__file__).parents[1] / "kicad_mcp" / "_copper" / "pcb"


def _pad(name, net, x, y, layers=(0,), half=0.3):
    return {"ref": name, "num": "", "net": net, "x": x, "y": y, "kind": "smd", "layers": list(layers), "shapes": [[list(layers), "box", [x, y, 1, 0, half, half, 0]]]}


def _swap(n: int, layers: int, step: float = 1.0) -> tuple[dict, list]:
    """n nets from the left edge to the right edge in the opposite order: each has to cross every other one."""
    nets = [f"N{k}" for k in range(n)]
    pads = [p for k, net in enumerate(nets) for p in (_pad(f"a{k}", net, 1.0, step * (1 + k)), _pad(f"b{k}", net, 14.0, step * (n - k)))]
    rule = {"width": 0.2, "clearance": 0.2, "via": 0.6, "drill": 0.3}
    board = {"layers": [f"L{k}" for k in range(layers)], "rules": {"clearance": 0.2, "track_width": 0.15, "via": 0.6, "drill": 0.3, "hole_to_hole": 0.25},
             "outline": {"polys": [{"o": [[0, 0], [15, 0], [15, step * (n + 1)], [0, step * (n + 1)]]}]}, "nets": {net: rule for net in nets}, "pads": pads}
    return board, [(f"a{k}", f"b{k}") for k in range(n)]


def _gap(a, b) -> float:
    """Least distance between two tracks' edges, by walking along one of them."""
    (_, _, x1, y1, x2, y2, w), (_, _, u1, v1, u2, v2, w2) = a, b
    best = 1e9
    for k in range(201):
        x, y = x1 + (x2 - x1) * k / 200, y1 + (y2 - y1) * k / 200
        d = (u2 - u1) ** 2 + (v2 - v1) ** 2
        t = max(0.0, min(1.0, ((x - u1) * (u2 - u1) + (y - v1) * (v2 - v1)) / d)) if d else 0.0
        best = min(best, hypot(x - u1 - t * (u2 - u1), y - v1 - t * (v2 - v1)))
    return best - (w + w2) / 2


def test_six_nets_that_all_cross_each_other_are_laid():
    board, pairs = _swap(6, 2)
    got = route(board, pairs, seconds=20)
    assert got["open"] == [] and got["vias"]
    for a in got["tracks"]:
        for b in got["tracks"]:
            assert a[0] == b[0] or a[1] != b[1] or _gap(a, b) > 0.2 - 0.01, (a, b)
    assert route(board, pairs, seconds=20) == got           # and laid the same way again


def test_what_has_no_way_is_named_and_the_rest_is_laid():
    """On one layer only one of three nets that cross each other fits."""
    board, pairs = _swap(3, 1)
    # the pads reach to the edges: no way round the end of another
    board["outline"] = {"polys": [{"o": [[0.65, 0.65], [14.35, 0.65], [14.35, 3.35], [0.65, 3.35]]}]}
    got = route(board, pairs, seconds=2)
    assert len(got["open"]) == 2 and got["tracks"] and not got["vias"]


def test_a_narrower_limit_is_kept():
    """The caller's limits come on top of the board's: a wider gap, a wider track."""
    board, pairs = _swap(2, 2, 2.0)
    got = route(board, pairs, nets={"N0": {"width": 0.5, "clearance": 0.6}, "N1": {"clearance": 0.6}}, seconds=5)
    assert got["open"] == [] and {t[6] for t in got["tracks"] if t[0] == "N0"} == {0.5}
    assert min(_gap(a, b) for a in got["tracks"] for b in got["tracks"] if a[0] != b[0] and a[1] == b[1]) > 0.6 - 0.01


def test_the_core_runs_as_a_package_of_its_own():
    """Loaded from its folder alone, without the rest of boardman and without KiCad: an import of anything outside the folder fails here."""
    board, pairs = _swap(2, 2)
    code = """if True:
        import json, sys
        sys.modules.update(pcbnew=None, kicad_mcp=None)
        from core.route import route
        print(json.dumps(route(*json.load(sys.stdin), seconds=5)))"""
    run = subprocess.run([sys.executable, "-c", code], input=json.dumps([board, pairs]), cwd=PCB, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr[-800:]
    alone = json.loads(run.stdout.splitlines()[-1])
    assert alone["open"] == [] and alone == json.loads(json.dumps(route(board, pairs, seconds=5)))


def test_a_bigger_board_gets_more_work_unless_the_plan_says_how_much(board):
    """The same 90 s of work for every board: one with 580 connections ran out in the middle of its planning and came out with 85 open, 33 with more."""
    from kicad_mcp.pcb import board as B, routing as R
    from kicad_mcp.pcb.guided_route import _pr
    from kicad_mcp._copper.pcb import boardfile
    from kicad_mcp._copper.pcb.core.board import Board
    from kicad_mcp._copper.pcb.guided import plan
    for ref, x in (("R1", 110), ("R2", 140)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, 120)
    R.assign_net(board, "A", ["R1.2", "R2.1"])
    brd = Board(boardfile.extract(_pr(board)))
    assert plan.resolve(brd, None).time_budget == 90
    brd.nets["A"].pads *= 300
    assert plan.resolve(brd, None).time_budget == 599 / 2
    assert plan.resolve(brd, {"global": {"time_budget_s": 20}}).time_budget == 20
