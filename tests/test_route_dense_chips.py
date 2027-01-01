"""Ways out of a chip whose pads stand close, and the layers a board has for its signals.

Why: 62 of 745 connections of one FPGA board began at a ball with four others round it. The net class's via, 0.6 mm, has no room between balls 0.8 mm
apart, so no search could ever lay them, however long it ran; the board's own rules allow 0.4 mm, and its maker had used that there. On another board
the router kept off two of six layers because ground is poured on them, though the board's setup calls them signal layers and two others power
layers: 51 connections stayed open, its maker had half of all tracks there."""
from __future__ import annotations

from kicad_mcp._copper.pcb.core import together
from kicad_mcp._copper.pcb.core.board import Board
from kicad_mcp._copper.pcb.core.oracle import Oracle
from kicad_mcp._copper.pcb.core.pieces import RouteState
from kicad_mcp._copper.pcb.core.route import limits, route
from kicad_mcp._copper.pcb.core.types import Ctx
from kicad_mcp._copper.pcb.guided.plan import plane_layers
from kicad_mcp._copper.pcb.v2.polish import _full_vias

RULE = {"width": 0.15, "clearance": 0.15, "via": 0.6, "drill": 0.3}


def _pad(name, net, x, y, half=0.2):
    return {"ref": name, "num": "", "net": net, "x": x, "y": y, "kind": "smd", "layers": [0], "shapes": [[[0], "box", [x, y, 1, 0, half, half, half]]]}


def _array(n: int, via: float, drill: float) -> tuple[dict, list]:
    """A chip with n x n round pads 0.8 mm apart, each joined to a pad of its own further out."""
    pads, pairs, nets = [], [], {}
    for k in range(n * n):
        i, j = k % n, k // n
        nets[f"N{k}"] = RULE
        pads += [_pad(f"U{k}", f"N{k}", 8 + 0.8 * i, 8 + 0.8 * j), _pad(f"R{k}", f"N{k}", 1 + 1.0 * (k % 16), 1 + 17 * (j >= n / 2) + 0.9 * (k // 16 % 2))]
        pairs.append((f"U{k}", f"R{k}"))
    return {"layers": ["T", "B"], "rules": {"clearance": 0.1, "track_width": 0.1, "via": via, "drill": drill, "annular": 0.05, "hole_to_hole": 0.2},
            "outline": {"polys": [{"o": [[0, 0], [19, 0], [19, 21], [0, 21]]}]}, "nets": nets, "pads": pads}, pairs


def test_the_balls_in_the_middle_get_out_by_the_least_via_the_board_allows():
    board, pairs = _array(4, 0.4, 0.2)
    got = route(board, pairs, seconds=20)
    assert got["open"] == []
    small = {v[0] for v in got["vias"] if v[3] == 0.4}
    assert {"N5", "N6", "N9", "N10"} <= small                # the four in the middle
    assert not small & {"N0", "N3", "N12", "N15"}            # at a corner there is room for the net's own


def test_no_via_is_smaller_than_the_board_allows():
    """A board whose least via is its nets' own: the four stay open, and are named."""
    board, pairs = _array(4, 0.6, 0.3)
    got = route(board, pairs, seconds=3)
    assert {a for a, _ in got["open"]} == {"U5", "U6", "U9", "U10"} and all(v[3] == 0.6 for v in got["vias"])


def test_no_crossing_costs_more_than_a_dozen_vias(monkeypatch):
    """The price of a crossing went up to the way round the whole board. On a board of 586 connections tracks then went that far round to spare one,
    and lay in the way of others: 55 were still in each other's way where it is 45 with this limit."""
    one = lambda *ends: [_pad(n, n[0], x, y) for n, x, y in ends]  # noqa: E731
    board = {"layers": ["T"], "rules": {"clearance": 0.1, "track_width": 0.1}, "nets": {"A": RULE, "B": RULE},
             "outline": {"polys": [{"o": [[0, 0], [20, 0], [20, 20], [0, 20]]}]},
             "pads": one(("A1", 0.5, 10), ("A2", 19.5, 10), ("B1", 10, 0.5), ("B2", 10, 19.5))}         # one of the two always lies across the other
    pairs = [("A1", "A2"), ("B1", "B2")]
    asked, lay = [], together.rp.route

    def watched(ctx, conn, budget, **how):
        asked.extend(filter(None, (how["soft_cost"](p) for p in ctx.state.pieces() if p.net != conn.net)) if how.get("over") else ())
        return lay(ctx, conn, budget, **how)
    monkeypatch.setattr(together.rp, "route", watched)
    route(board, pairs, seconds=20, via_cost=2.0)
    assert asked and max(asked) == together.TOP * 2.0


def test_a_small_via_goes_back_to_its_nets_size_where_there_is_room():
    """Only the via among the balls has to be small. The same connection's other one, out in the open, is its net's own again."""
    board, _ = _array(4, 0.4, 0.2)
    b = Board({**board, "pads": [{"c": k + 1, **p} for k, p in enumerate(board["pads"])]})
    oracle = Oracle(b)
    ctx = Ctx(board=b, cfg=limits(b), oracle=oracle, state=RouteState(oracle, []), conns=[])
    for x, y in ((9.2, 9.2), (15.0, 15.0)):
        ctx.state.add(net="N5", conn=0, kind="via", layer=-1, x1=x, y1=y, x2=x, y2=y, w=0.4, drill=0.2, stage="detail")
    assert _full_vias(ctx) == 1
    assert sorted((p.x1, p.w, p.drill) for p in ctx.state.pieces()) == [(9.2, 0.4, 0.2), (15.0, 0.6, 0.3)]


def _stack(power: list, ground_on: list):
    names = ["T", "I1", "I2", "I3", "I4", "B"]
    pour = lambda net, layer: {"net": net, "layers": [names.index(layer)], "polys": [{"o": [[0, 0], [10, 0], [10, 10], [0, 10]]}]}  # noqa: E731
    return Board({"layers": names, "called_power": power, "rules": {}, "nets": {"GND": {}, "+5V": {}}, "pads": [],
                  "outline": {"polys": [{"o": [[0, 0], [10, 0], [10, 10], [0, 10]]}]}, "zones": [*(pour("GND", x) for x in ground_on), pour("+5V", "I3")]})


def test_a_layer_the_setup_calls_a_signal_layer_is_one_though_ground_fills_it():
    names = lambda b: [b.layers[x] for x in plane_layers(b)]  # noqa: E731
    assert names(_stack(["I2", "I3"], ["I1", "I2", "I4"])) == ["I2", "I3"]
    assert names(_stack([], ["I1", "I2", "I4"])) == ["I1", "I2", "I3", "I4"]            # nothing said: what is poured is a plane
    assert names(_stack(["I3"], ["I1", "I2", "I4"])) == ["I1", "I2", "I3", "I4"]        # no ground plane would be left: the setup was forgotten there


def test_a_crystal_on_the_other_side_of_the_board_is_joined(board):
    """A crystal's nets stay on their side of the board by default, but not at the price of staying open: six of one board's began under its chip."""
    from kicad_mcp.app import load
    from kicad_mcp.pcb import board as B, routing as R
    from kicad_mcp.pcb.guided_route import route_board
    for ref, x, side in (("R1", 110, "top"), ("R2", 116, "bottom"), ("R3", 110, "top"), ("R4", 116, "top")):
        B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", ref, "1k", x, 120 if ref < "R3" else 130, side=side)
    R.assign_net(board, "XTAL_IN", ["R1.2", "R2.1"])
    R.assign_net(board, "XTAL_OUT", ["R3.2", "R4.1"])
    R.add_track(board, [[113, 129], [113, 131]], width_mm=0.3, net="WALL", layer="F.Cu")
    out = route_board(board, plan={"global": {"time_budget_s": 5}})
    vias = [t.GetNetname() for t in load(board).GetTracks() if t.GetClass() == "PCB_VIA"]
    assert not out["failed"] and vias == ["XTAL_IN"], (out["failed"], vias)         # round the wall, not under it


def _electrodes(**more) -> tuple[dict, list]:
    """Nine pads of 1.9 mm with 0.3 mm between them: no track passes, and the one in the middle has pads all round."""
    pads = [_pad(f"E{k}", f"N{k}", 4 + 2.2 * (k % 3), 4 + 2.2 * (k // 3), 0.95) | {"shapes": [[[0], "box", [4 + 2.2 * (k % 3), 4 + 2.2 * (k // 3), 1, 0, 0.95, 0.95, 0]]],
            **more} for k in range(9)]
    return {"layers": ["T", "B"], "rules": {"clearance": 0.15, "track_width": 0.15, "via": 0.6, "drill": 0.3}, "nets": {f"N{k}": RULE for k in range(9)},
            "outline": {"polys": [{"o": [[0, 0], [14, 0], [14, 12], [0, 12]]}]}, "pads": [*pads, _pad("R", "N4", 12, 6.2)]}, [("E4", "R")]


def test_a_via_stands_in_a_big_pad_that_gets_no_solder():
    """Of 120 bare electrodes the 60 in the middle can only be left downwards. Vias kept out of every pad, for the solder they draw off: all 60 stayed open."""
    board, pairs = _electrodes(bare=True)
    got = route(board, pairs, seconds=10)
    assert got["open"] == [] and [v[3] for v in got["vias"]] == [0.6] * len(got["vias"]) != []
    board, pairs = _electrodes()
    assert route(board, pairs, seconds=3)["open"] == pairs


def test_the_pads_without_solder_are_known_from_the_board(tmp_path):
    """No paste of its own and none drawn over it by its part, as on the land under a chip; gold fingers are no such pads, and small ones aren't big enough."""
    import pcbnew
    from kicad_mcp._copper.pcb.workers import guided_board
    b, fp = pcbnew.BOARD(), None
    at = pcbnew.VECTOR2I_MM
    for ref, x, layers, size, kind in (("E", 5, (pcbnew.F_Cu, pcbnew.F_Mask), 1.9, pcbnew.PAD_ATTRIB_SMD), ("S", 10, (pcbnew.F_Cu, pcbnew.F_Mask, pcbnew.F_Paste), 1.9, pcbnew.PAD_ATTRIB_SMD),
                                       ("U", 15, (pcbnew.F_Cu, pcbnew.F_Mask), 1.9, pcbnew.PAD_ATTRIB_SMD), ("U", 15, (pcbnew.F_Paste,), 0.8, pcbnew.PAD_ATTRIB_SMD),
                                       ("G", 20, (pcbnew.F_Cu, pcbnew.F_Mask), 1.9, pcbnew.PAD_ATTRIB_CONN)):
        if fp is None or fp.GetReference() != ref:
            fp = pcbnew.FOOTPRINT(b)
            fp.SetReference(ref)
            b.Add(fp)
        pad = pcbnew.PAD(fp)
        pad.SetAttribute(kind)
        pad.SetSize(at(size, size))
        pad.SetPosition(at(x, 5))
        pad.SetLayerSet(pcbnew.LSET())
        ls = pcbnew.LSET()
        for l in layers:
            ls.AddLayer(l)
        pad.SetLayerSet(ls)
        pad.SetNumber("1" if pcbnew.F_Cu in layers else "")
        fp.Add(pad)
    path = tmp_path / "b.kicad_pcb"
    b.Save(str(path))
    got = {p["ref"]: p.get("bare", False) for p in guided_board.op_extract(pcbnew.LoadBoard(str(path)), {}, {})["pads"] if p["layers"]}
    assert got == {"E": True, "S": False, "U": False, "G": False}
