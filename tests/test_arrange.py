"""The small placer: arrange/ (the core, on made-up boxes), conditions.py (the list it is given) and board_conditions.py (a board as that list)."""
from __future__ import annotations

import ast
import math
import random
from pathlib import Path

import numpy as np
import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import board_conditions as BC
from kicad_mcp.pcb import bounds as B
from kicad_mcp.pcb import conditions as C
from kicad_mcp.pcb.arrange import Body, Problem, Rule, arrange
from kicad_mcp.pcb.arrange.data import box_at, gap, moved
from kicad_mcp.pcb.arrange.layout import Layout
from test_place_stages import _board, _two

CORE = Path(kicad_mcp.__file__).parent / "pcb" / "arrange"


def _boxes(n=8, seed=3, **kw):
    """Boxes of different sizes on a chain of nets, and one net that joins three."""
    rng = random.Random(seed)
    size = [(rng.choice((2, 3, 5)), rng.choice((1, 2, 4))) for _ in range(n)]
    pins = [[(f"n{k}", -w / 2, 0), (f"n{k + 1}", w / 2, 0)] + ([("many", 0, 0)] if k % 3 == 0 else []) for k, (w, _) in enumerate(size)]
    bodies = [Body(f"b{k}", (-w / 2, -h / 2, w / 2, h / 2), p) for k, ((w, h), p) in enumerate(zip(size, pins))]
    return Problem((0, 0, 24, 18), bodies, need=np.full((n, n), .5) - .5 * np.eye(n), crossing=2, **kw)


def test_the_core_knows_nothing_of_boards():
    """It imports numpy and the standard library, and names no part, net or unit of a circuit."""
    for f in CORE.glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert {a.name.split(".")[0] for a in node.names} <= {"math", "numpy", "dataclasses", "__future__"}, f.name
            if isinstance(node, ast.ImportFrom):
                assert node.level == 1 or node.module.split(".")[0] in ("math", "numpy", "dataclasses", "__future__"), f"{f.name}: {node.module}"
                assert node.level < 2, f.name


def test_boxes_find_places_inside_that_keep_their_gaps():
    pb = _boxes()
    got = arrange(pb)
    assert got["left"] == [] and len(got["at"]) == 8
    from kicad_mcp.pcb.arrange.data import box_at, gap, moved
    at = {b.name: moved(box_at(b.box, got["at"][b.name][2]), *got["at"][b.name][:2]) for b in pb.bodies}
    for n, r in at.items():
        assert r[0] >= 0 and r[1] >= 0 and r[2] <= 24 and r[3] <= 18
        assert all(gap(r, o) >= .5 - 1e-6 for m, o in at.items() if m != n)


def test_a_rule_holds_two_pins_near_and_two_boxes_apart():
    pb = _boxes(rules=[Rule(("b0", 0), ("b7", 0), upper=4), Rule(("b1", None), ("b2", None), lower=9)])
    assert arrange(pb)["off"] == []


def test_the_same_seed_gives_the_same_layout_and_names_and_order_do_not_matter():
    pb = _boxes()
    got = arrange(pb)["at"]
    assert arrange(_boxes())["at"] == got
    names, turn = {b.name: f"x{97 * k % 31}" for k, b in enumerate(pb.bodies)}, [5, 2, 7, 0, 3, 6, 1, 4]
    other = _boxes()
    other.bodies = [Body(**{**other.bodies[k].__dict__, "name": names[f"b{k}"]}) for k in turn]
    assert {n: arrange(other)["at"][names[n]] for n in got} == got
    assert arrange(pb, seed=1)["at"] == arrange(_boxes(), seed=1)["at"] != got


def test_what_stands_behind_leaves_the_open_points_free():
    """A small body behind a big one, on a net to its middle, goes beside the points that should stay open."""
    def behind(**kw):
        chip = Body("chip", (-5, -5, 5, 5), [("n", 0, 0)], at=(12, 9, 0, 0), open=((-1, 0), (0, 0), (1, 0)), clear=.5)
        x, y, *_ = arrange(Problem((0, 0, 24, 18), [chip, Body("small", (-1, -1, 1, 1), [("n", 0, 0)], sides=(1,))], **kw))["at"]["small"]
        return abs(x - 12), abs(y - 9)
    assert behind() == (0, 0)
    dx, dy = behind(shuts=3)
    assert dy >= 1.5 or dx >= 2.5


def test_nothing_stands_on_what_is_shut_on_either_side():
    """A body that goes through takes room on the other side too."""
    b = Body("through", (-1, -1, 1, 1), [("n", 0, 0)], back=(-1, -1, 1, 1))
    end = Body("end", (-1, -1, 1, 1), [("n", 0, 0)], at=(2, 9, 0, 0))
    for side in (0, 1, None):
        x, *_ = arrange(Problem((0, 0, 24, 18), [b, end], shut=[(side, (0, 0, 12, 18))]))["at"]["through"]
        assert x >= 13, side


def test_copper_text_on_the_board_is_no_place_for_a_part(work):
    import pcbnew
    from kicad_mcp.pcb.layout import _footprint_keepouts
    b = pcbnew.BOARD()
    for layer, at in ((pcbnew.F_Cu, 10), (pcbnew.B_Cu, 30), (pcbnew.F_SilkS, 50)):
        t = pcbnew.PCB_TEXT(b)
        t.SetText("GND")
        t.SetLayer(layer)
        t.SetPosition(pcbnew.VECTOR2I(at * 10 ** 6, 10 ** 7))
        b.Add(t)
    top, bottom = sorted(_footprint_keepouts(b), key=lambda k: k["bbox"])
    assert top["side"] == "top" and top["bbox"][0] < 10 < top["bbox"][2] and bottom["side"] == "bottom" and bottom["bbox"][0] < 30 < bottom["bbox"][2]


def test_what_is_fixed_stays_and_what_has_a_line_stands_on_it():
    pb = _boxes()
    pb.bodies[0].at, pb.bodies[1].lines = (12, 9, 0, 0), ((0, 1.0, 0),)
    at = arrange(pb)["at"]
    assert at["b0"] == (12, 9, 0, 0) and at["b1"][0] == 1.0 and at["b1"][2] == 0


# ---- the list of conditions
def test_ranges_only_narrow_and_name_who_set_them():
    got, = C.overlap(C.read([{"quantity": "gap", "of": ["A", "B"], "lower": 2, "from": "factory"}, {"quantity": "gap", "of": ["B", "A"], "lower": 5, "upper": 9}]))
    assert (got.lower, got.upper, got.low.by) == (5, 9, "user")


def test_conditions_that_cannot_hold_together_are_named():
    with pytest.raises(ValueError, match="can't hold together: gap of A and B at least 5 .*heat.* and gap of B and A at most 3 .*narrow case"):
        C.overlap(C.read([{"quantity": "gap", "of": ["A", "B"], "lower": 5, "why": "heat"}, {"quantity": "gap", "of": ["B", "A"], "upper": 3, "why": "narrow case"}]))


@pytest.mark.parametrize("entry, says", [
    ({"quantity": "gab", "of": ["A", "B"]}, "quantity must be one of distance, gap"),
    ({"quantity": "gap", "of": ["A"], "lower": 1}, 'of must be a list of "REF" and "REF"'),
    ({"quantity": "gap", "of": ["A", "B"]}, "needs a lower or an upper bound, in mm"),
    ({"quantity": "gap", "of": ["A", "B"], "lower": "5"}, "lower must be a number of mm"),
    ({"quantity": "gap", "of": ["A", "B"], "least": 5}, "has no field 'least'"),
    ({"quantity": "area", "of": ["A"], "inside": [5, 0, 1, 4]}, "inside must be"),
])
def test_a_bad_entry_is_refused_with_its_field_and_what_it_wants(entry, says):
    with pytest.raises(ValueError, match=r"conditions\[0\]") as e:
        C.read([entry])
    assert says in str(e.value)


def _snap(fps, facts=None, size=40):
    return {"footprints": fps, "outline": {"bbox": [0, 0, size, size]}, "tech": B.TECH, "facts": facts or {}}


def test_a_new_quantity_is_one_function_and_no_change_in_the_core(monkeypatch):
    """The delay between two pins, in ps: the search never hears of it."""
    monkeypatch.setitem(C.QUANTITIES, "delay", C.Quantity("ps", C.PINS, "distance", **C._per(lambda bd, of: 6.0)))
    snap = _snap(_board(2))
    pb = BC.problem(snap, C.read([{"quantity": "delay", "of": ["C0.2", "C1.2"], "upper": 30}]))
    got = arrange(pb)
    row = next(r.tag.row(BC.Board(snap), v) for r, v in got["values"] if r.tag.first.quantity == "delay")
    assert row["ok"] and row["value"] <= 30 and row["unit"] == "ps"


def test_a_board_becomes_conditions_with_reasons():
    snap = _snap([*_board(4), _two("R1", 5, 5, "S2", "S14", "10k", "Resistor_SMD:R_0603_1608Metric")])
    own = BC.of_board(BC.Board(snap))
    assert sum("supply pin" in c.why for c in own) == 4 and any(c.of[0].startswith("R1.") and "belongs to U1" in c.why for c in own)
    assert all(c.by == "formula" and c.why and (c.upper or c.lower or c.inside) for c in own)
    got = arrange(BC.problem(snap))
    assert got["left"] == [] and got["off"] == []


def test_heat_in_kelvin_becomes_a_gap_in_mm():
    snap = _snap(_board(1), {"watts": {"U1": (1.0, "given")}})
    pb = BC.problem(snap, C.read([{"quantity": "temperature rise", "of": ["U1", "C0"], "upper": 5}]))
    rule = next(r for r in pb.rules if r.tag.first.quantity == "temperature rise")
    row = rule.tag.row(BC.Board(snap), rule.lower)
    assert rule.lower > 0 and math.isclose(row["value"], 5, rel_tol=.02) and row["ok"]
    assert not rule.tag.row(BC.Board(snap), rule.lower / 2)["ok"]


def test_room_asked_for_round_a_part_is_a_wish_against_all_others():
    snap = _snap(_board(4))
    pb = BC.problem(snap, C.read([{"quantity": "gap", "of": ["C0", "*"], "lower": 5, "hard": False}]))
    a = [b.name for b in pb.bodies].index("C0")
    assert pb.want[a].max() == 5 and pb.need[a].max() < 5


def test_a_layout_can_be_worked_on_from_where_it_stands():
    pb = _boxes()
    got = arrange(pb)
    assert arrange(_boxes(), places=got["at"])["at"].keys() == got["at"].keys()


def test_a_ceramic_capacitor_keeps_off_edges_and_screws_where_the_board_bends():
    fps = [_two("C1", 20, 20, "A", "GND"), _two("R1", 10, 10, "A", "B", "10k", fp="Resistor_SMD:R_0603_1608Metric"),
           {**_two("H1", 30, 30, None, None, "", fp="MountingHole:MountingHole_3.2mm_M3"), "pads": [], "locked": True}]
    bd = BC.Board(_snap(fps))
    got = list(BC.bending(bd))
    clear = B.bend_clear(bd.fig, bd.tech)
    edge, gap = (next(c for c in got if c.quantity == q) for q in ("to edge", "gap"))
    assert edge.of == ("C1",) and 0 < edge.lower <= clear and gap.of == ("C1", "H1") and gap.lower == edge.lower
    pb = BC.problem(_snap(fps))
    off = arrange(pb)["values"]
    x0, y0, x1, y1 = bd.outline
    at = arrange(pb)["at"]["C1"]
    box = moved(box_at(bd.by["C1"].box, at[2], at[3]), *at[:2])
    real = min(box[0] - x0, box[1] - y0, x1 - box[2], y1 - box[3])
    rows = [r.tag.row(bd, v) for r, v in off if r.tag.first.quantity == "to edge"]
    assert len(rows) == 4 and math.isclose(min(r["value"] for r in rows), real, abs_tol=.011) and all(r["ok"] for r in rows)      # each edge counts


def test_two_areas_for_one_part_hold_both():
    fps = [_two("C1", 20, 20, "A", "GND"), _two("R1", 10, 10, "A", "B", "10k", fp="Resistor_SMD:R_0603_1608Metric")]
    pb = BC.problem(_snap(fps), C.read([{"quantity": "area", "of": ["C1"], "inside": v} for v in ([0, 5, 40, 40], [3, 0, 30, 50])]))
    assert next(b.inside for b in pb.bodies if b.name == "C1") == (3, 5, 30, 40)


def test_an_area_too_small_for_its_parts_is_named_before_placing():
    pb = _boxes()
    assert BC.too_much(pb) == []
    for b in pb.bodies[:4]:
        b.inside = (0, 0, 4, 4)
    said, = BC.too_much(pb)
    assert "4 parts" in said and "16 mm²" in said and "b0" in said


def test_seeds_side_by_side_give_what_they_give_alone():
    from kicad_mcp.pcb.layout_seeds import side_by_side
    pb = _boxes()
    best, tried = side_by_side(pb, range(0, 3), None, 5)
    alone = [arrange(pb, s, effort=5) for s in range(3)]
    assert [t["rank"] for t in tried] == [a["rank"] for a in alone]
    assert best["at"] == alone[best["seed"]]["at"] and best["rank"] == min(a["rank"] for a in alone)


def test_a_capacitor_is_never_asked_nearer_than_courtyards_let_it():
    """Catches: a limit that no layout can keep, because the pads' clearance is less than what the two courtyards already take."""
    import math
    from kicad_mcp.pcb import board_conditions as BC, bounds as B
    pad = lambda n, x, net, w=2.0: {"num": n, "lx": x, "ly": 0.0, "w": w, "h": 1.5, "net": net}      # noqa: E731
    fps = [{"ref": "U1", "value": "REG", "footprint": "Package_TO_SOT_SMD:SOT-223-3", "lbbox": [-4.5, -3.7, 4.5, 3.7], "lsolids": [[-4.1, -3.3, 4.1, 3.3]],
            "pad_list": [pad("1", -3.1, "GND"), pad("2", 3.1, "+3V3"), pad("3", 0.0, "VBUS")]},
           {"ref": "C1", "value": "10u", "footprint": "Capacitor_SMD:C_0805_2012Metric", "lbbox": [-1.8, -1.1, 1.8, 1.1], "lsolids": [[-1.4, -0.7, 1.4, 0.7]],
            "pad_list": [pad("1", -0.9, "+3V3", 1.0), pad("2", 0.9, "GND", 1.0)]}]
    bd = BC.Board({"footprints": fps, "tech": B.TECH, "facts": {}}, {"decap_max_mm": 0.1, "reservoir_max_mm": 0.1})
    asked = next(c.upper for c in BC.of_board(bd) if c.of[0].startswith("C1"))
    touching = (4.5 - 3.1) + (1.8 - 0.9)            # pad to pad with the two courtyards edge to edge
    assert asked >= touching + B.PART_GRID / math.sqrt(2) - .01


def test_bodies_keep_off_a_border_with_a_notch():
    """Catches: a body whose corners are inside while a notch reaches into it, and one that stands right at a border that is no rectangle."""
    border = [(0, 0), (20, 0), (20, 20), (11, 20), (11, 9), (9, 9), (9, 20), (0, 20)]
    pb = Problem((1, 1, 19, 19), [Body("a", (-4, -3, 4, 3), [("n", 0, 0)]), Body("b", (-2, -2, 2, 2), [("n", 0, 0)])], border=border, inset=1.0)
    at = arrange(pb)["at"]
    assert len(at) == 2
    for b in pb.bodies:
        x, y, t, s = at[b.name]
        x0, y0, x1, y1 = (v + d for v, d in zip(box_at(b.box, t, s), (x, y, x, y)))
        assert x1 <= 8 + 1e-6 or x0 >= 12 - 1e-6 or y1 <= 8 + 1e-6, (b.name, x0, y0, x1, y1)


def _fp(ref, x, y, box, pads, side="top", rot=0, **kw):
    return {"ref": ref, "value": ref, "footprint": "Lib:" + ref, "x": x, "y": y, "rot": rot, "side": side, "lbbox": box, "lsolids": [box], "courtyard": True, "pad_list": pads, **kw}


def test_only_the_pegs_of_a_plug_shut_the_far_side_and_a_logo_shuts_pads_alone():
    """Catches: the whole box round a plug's pegs lost to the other side's parts, and a chip that may not cover a logo with its middle."""
    peg = lambda x, y: {"num": "", "lx": x, "ly": y, "w": 1.0, "h": 1.0, "type": "npth", "net": ""}      # noqa: E731
    pad = lambda n, x, y, net: {"num": n, "lx": x, "ly": y, "w": 0.5, "h": 0.5, "type": "smd", "net": net}      # noqa: E731
    plug = _fp("J1", 10, 10, [-9, -9, 9, 9], [peg(-8, -8), peg(8, 8), pad("1", 0, 8, "A")], locked=True)
    logo = _fp("LOGO1", 10, 10, [-1, -1, 1, 1], [], side="bottom", locked=True, courtyard=False)
    chip = _fp("U1", 60, 0, [-3, -3, 3, 3], [pad("1", -2.7, 0, "A"), pad("2", 2.7, 0, "B"), pad("3", 0, 2.7, "GND")])
    one = _fp("R1", 60, 9, [-1, -.5, 1, .5], [pad("1", -.7, 0, "B"), pad("2", .7, 0, "GND")])
    snap = {"footprints": [plug, logo, chip, one], "outline": {"bbox": [0, 0, 20, 20]}, "tech": B.TECH, "facts": {}}
    pb = BC.problem(snap, both=True, edge=0.5, step=0.5)
    assert "LOGO1" not in [b.name for b in pb.bodies]
    got = arrange(pb)
    assert not got["left"] and got["at"]["U1"][3] == got["at"]["R1"][3] == 1, got["at"]         # the plug's own side is full
    lay = lambda name, at: [box_at(f, at[2], at[3]) for f in next(b for b in pb.bodies if b.name == name).feet]     # noqa: E731
    for name in ("U1", "R1"):
        x, y, t, s = got["at"][name]
        for f in lay(name, got["at"][name]):
            assert f[0] + x >= 11 - 1e-6 or f[2] + x <= 9 + 1e-6 or f[1] + y >= 11 - 1e-6 or f[3] + y <= 9 + 1e-6, (name, "a pad on the logo")
        b = box_at(next(b for b in pb.bodies if b.name == name).box, t, s)
        for px, py in ((2, 2), (18, 18)):
            assert b[0] + x >= px + .5 or b[2] + x <= px - .5 or b[1] + y >= py + .5 or b[3] + y <= py - .5, (name, "over a peg")


def test_a_part_that_stands_askew_on_the_far_side_is_there():
    """Catches: a chip at 45 degrees on the bottom taken for one on the top, so that two parts were set down on one another."""
    pad = {"num": "1", "lx": 1.0, "ly": 0.5, "w": 0.5, "h": 0.5, "type": "smd", "net": "A"}
    snap = {"footprints": [_fp("U1", 10, 10, [-2, -1, 3, 1], [pad], side="bottom", rot=30, locked=True)], "outline": {"bbox": [0, 0, 20, 20]}, "tech": B.TECH, "facts": {}}
    b, = BC.problem(snap, both=True).bodies
    assert b.at == (10, 10, 0, 1)
    x0, y0, x1, y1 = box_at(b.box, 0, 1)
    # the footprint mirrored in y, then turned: its four corners by hand
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    corners = [(x * c + y * s, -x * s + y * c) for x in (-2, 3) for y in (-1, 1)]
    assert (x0, y0, x1, y1) == pytest.approx((min(x for x, _ in corners), min(y for _, y in corners), max(x for x, _ in corners), max(y for _, y in corners)), abs=1e-3)


def test_two_pins_of_one_part_are_never_asked_nearer_than_both_can_come():
    wide = _two("C1", 20, 20, "A", "GND")
    chip = _two("U1", 10, 10, "A", "GND")
    for p, x in zip(wide["pad_list"], (-6, 6)):
        p["lx"] = x
    wide["lbbox"], wide["lsolids"] = [-7, -3, 7, 3], [[-6.75, -2.75, 6.75, 2.75]]
    bd = BC.Board(_snap([wide, chip]))
    asked = [C.Condition("distance", (f"C1#{k}", f"U1#{k}"), upper=2.0) for k in (0, 1)]
    more = BC._beyond(bd, "C1", "U1", asked)
    assert more > 2                 # 12 mm between its own pins, and the chip's are far closer together
    for c in asked:
        c.upper += more
    assert BC._beyond(bd, "C1", "U1", asked) == 0


def test_a_resistor_in_a_line_stands_at_the_pin_that_sends():
    r = _two("R1", 20, 20, "CLK_A", "CLK", "33", fp="Resistor_SMD:R_0402_1005Metric")
    a, b = (_board(0)[0] | {"ref": ref, "x": x} for ref, x in (("U1", 10), ("U2", 30)))
    a, b = ({**u, "pad_list": [{**p, "net": n if k == 4 else None, "pt": pt if k == 4 else "passive"} for k, p in enumerate(u["pad_list"])]} for u, n, pt in ((a, "CLK", "input"), (b, "CLK_A", "output")))
    got, = BC.related(BC.Board(_snap([r, a, b])))
    assert got.of[1].startswith("U2") and got.of[0] == "R1.1"


def test_protection_and_a_port_capacitor_stand_at_the_plug():
    """Catches: a two-pin TVS that is taken for the chip's, and ports whose capacitors all went to the chips."""
    pad = lambda n, x, net, pt="passive": {"num": n, "lx": x, "ly": 0.0, "w": .5, "h": .5, "type": "smd", "net": net, "pt": pt}      # noqa: E731
    two = lambda ref, value, a, b: _fp(ref, 0, 0, [-1, -.5, 1, .5], [pad("1", -.7, a), pad("2", .7, b)], value=value)      # noqa: E731
    chip = _fp("U1", 0, 0, [-3, -3, 3, 3], [pad("1", -2.7, "D+", "bidirectional"), pad("2", 2.7, "+5V", "power_in"), pad("3", 0, "GND", "power_in")])
    plugs = [_fp(f"J{k}", 0, 0, [-3, -3, 3, 3], [pad("1", -2, "+5V"), pad("2", 0, "D+" if k == 1 else f"D{k}"), pad("3", 2, "GND")]) for k in (1, 2)]
    snap = {"footprints": [chip, *plugs, two("D1", "TVS", "GND", "D+"), *(two(f"C{k}", "100n", "+5V", "GND") for k in range(1, 5))],
            "outline": {"bbox": [0, 0, 40, 40]}, "tech": B.TECH, "facts": {}}
    at = {c.of[0].split(".")[0]: c.of[1].split(".")[0] for c in BC.of_board(BC.Board(snap)) if c.quantity == "distance"}
    assert at["D1"] == "J1"
    assert sorted(at[f"C{k}"] for k in range(1, 5)) == ["J1", "J2", "U1", "U1"]
    few = {**snap, "footprints": [f for f in snap["footprints"] if f["ref"] not in ("C3", "C4")]}
    assert {at.of[1].split(".")[0] for at in BC.of_board(BC.Board(few)) if at.of[0][0] == "C" and at.quantity == "distance"} == {"U1"}     # not one for each: the chip keeps them


def test_a_crystal_may_go_to_its_chips_side():
    pad = lambda n, x, net: {"num": n, "lx": x, "ly": 0.0, "w": .5, "h": .5, "type": "smd", "net": net}      # noqa: E731
    y = _fp("Y1", 0, 0, [-2, -2, 2, 2], [pad("1", -1, "XI"), pad("2", 1, "XO")], value="12MHz", lsolids=[[-1.5, -1.5, 1.5, 1.5]])
    y["footprint"] = "Crystal:Crystal_SMD_3225"
    snap = {"footprints": [y], "outline": {"bbox": [0, 0, 20, 20]}, "tech": B.TECH, "facts": {}}
    body, = BC.problem(snap, both=True).bodies
    assert body.sides == (0, 1)


def test_bodies_that_many_wires_cross_get_the_room_that_is_free():
    from kicad_mcp.pcb.arrange.grow import grow
    pb = _boxes()
    at = arrange(pb)["at"]
    here = [at[b.name] for b in pb.bodies]
    pb.wire = 0.4
    more = np.diag(grow(pb, here).want)
    assert more.max() > 0 and (more == 0).any() and (more >= 0).all()       # only where there are more than elsewhere
    pb.wire = 40.0
    lots, w = np.diag(grow(pb, here).want), np.array([b.box[2] - b.box[0] for b in pb.bodies])
    h = np.array([b.box[3] - b.box[1] for b in pb.bodies])
    assert ((w + lots) * (h + lots)).sum() <= (pb.box[2] - pb.box[0]) * (pb.box[3] - pb.box[1]) * 1.001       # and never more than there is


def test_only_small_parts_go_below_when_asked():
    snap = _snap([*_board(3), _two("R1", 9, 9, "S2", "S3", "10k", fp="Resistor_SMD:R_0402_1005Metric"), _two("C9", 9, 15, "S4", "GND", "100u", fp="Capacitor_SMD:CP_Elec_6.3x7.7")])
    sides = {b.name: b.sides for b in BC.problem(snap, both="small").bodies}
    assert sides["U1"] == sides["C9"] == (0,) and sides["R1"] == sides["C0"] == (0, 1)


def test_parts_that_share_a_name_stay_where_they_are():
    snap = _snap([*_board(2), *(_two("STITCH1", x, 30, "GND", "GND") for x in (5, 15, 25))])
    pb = BC.problem(snap)
    assert BC.Board(snap).alike == ["STITCH1"]
    assert sorted(b.at[0] for b in pb.bodies if b.name == "STITCH1") == [5, 15, 25] and next(b for b in pb.bodies if b.name == "U1").at is None
    assert set(arrange(pb)["left"]) == set()


def test_a_rule_missed_by_a_hair_is_made_good_on_a_finer_grid():
    """Catches: a capacitor called too far from its pin for 0.04 mm that only the grid is to blame for."""
    from kicad_mcp.pcb.arrange.layout import Layout
    from kicad_mcp.pcb.arrange.nudge import nudge
    chip = Body("chip", (-3, -3, 3, 3), [("n", 2.7, 0)], at=(10.13, 10, 0, 0))
    cap = Body("cap", (-1, -.5, 1, .5), [("n", -.7, 0), ("m", .7, 0)])
    pb = Problem((0, 0, 20, 20), [chip, cap], [Rule(("chip", 0), ("cap", 0), upper=.7)])
    here = [(10.13, 10, 0, 0), (14.5, 10.0, 0, 0)]
    assert Layout(pb, here).rank()[1] > .2
    there = nudge(pb, here)
    assert Layout(pb, there).rank()[1] == 0 and there[0] == here[0] and math.dist(there[1][:2], here[1][:2]) < 1.5


def test_what_may_not_go_through_the_board_stands_on_one_side():
    """Catches: a drone's crystal on the other side of the board from its chip: its tracks may take no via, and both stayed open in five layouts of six."""
    chip = Body("chip", (-3, -3, 3, 3), [("a", 2.7, 0), ("b", 0, 2.7)], sides=(0, 1))
    wall = Body("wall", (-8, -8, 8, 8), at=(10, 10, 0, 0))
    small = Body("small", (-1, -1, 1, 1), [("a", 0, 0)], sides=(0, 1))
    pb = Problem((0, 0, 20, 20), [wall, chip, small], [Rule(("chip", 0), ("small", 0), upper=5, level=True)])
    got = arrange(pb)
    assert got["at"]["chip"][3] == got["at"]["small"][3] and not got["off"]
    from kicad_mcp.pcb.arrange.layout import Layout
    lay = Layout(pb, [(10, 10, 0, 0), (10, 10, 0, 1), (12.5, 10, 0, 0)])
    assert lay.missed(0) == 5 and lay.value(0) < 5
    small.both = True           # pins through the board are reached from either side
    assert Layout(pb, [(10, 10, 0, 0), (10, 10, 0, 1), (12.5, 10, 0, 0)]).missed(0) == 0


def test_a_crystal_and_its_capacitors_are_asked_to_their_chips_side():
    pad = lambda n, x, net, pt="passive": {"num": n, "lx": x, "ly": 0.0, "w": .5, "h": .5, "type": "smd", "net": net, "pt": pt}      # noqa: E731
    chip = _fp("U1", 10, 10, [-3, -3, 3, 3], [pad("1", -2.7, "XI", "input"), pad("2", 2.7, "XO", "output"), pad("3", 0, "GND")])
    y = _fp("Y1", 0, 0, [-2, -2, 2, 2], [pad("1", -1, "XI"), pad("2", 1, "XO")], footprint="Crystal:Crystal_SMD_3225")
    caps = [_fp(f"C{k}", 0, 0, [-1, -.5, 1, .5], [pad("1", -.7, n), pad("2", .7, "GND")], value="12p") for k, n in ((1, "XI"), (2, "XO"))]
    snap = {"footprints": [chip, y, *caps], "outline": {"bbox": [0, 0, 30, 30]}, "tech": B.TECH, "facts": {}}
    level = [r for r in BC.problem(snap, both=True).rules if r.level]
    assert {frozenset((r.a[0], r.b[0])) for r in level} == {frozenset(x) for x in (("Y1", "U1"), ("C1", "Y1"), ("C2", "Y1"))}


def test_a_plug_at_the_edge_stands_on_the_board_and_not_in_a_notch_of_it():
    """Catches: a USB socket set down on the line of the lower edge where the outline goes round a notch: every pad of it off the board."""
    border = [(0, 0), (40, 0), (40, 20), (26, 20), (26, 12), (14, 12), (14, 20), (0, 20)]
    plug = Body("plug", (-3, -4, 3, 4), [("n", 0, -3)], lines=((1, 16.0, 0),), feet=((-2, -3.5, 2, -2.5),))
    end = Body("end", (-1, -1, 1, 1), [("n", 0, 0)], at=(20, 6, 0, 0))
    x, y, *_ = arrange(Problem((1, 1, 39, 19), [plug, end], border=border, inset=1.0))["at"]["plug"]
    assert y == 16 and (x + 2 <= 14 or x - 2 >= 26)


def test_a_body_larger_than_the_board_between_its_notches_stands_on_its_pins():
    """Catches: a battery holder that hangs over two notches by half a millimetre, called a part with no place: nothing was routed then."""
    pin = lambda n, x: {"num": n, "lx": x, "ly": 0.0, "w": 2.0, "h": 2.0, "type": "tht", "net": f"B{n}"}      # noqa: E731
    holder = _fp("BAT1", 90, 0, [-18, -7, 18, 7], [pin("1", -15), pin("2", 15)])
    small = _fp("R1", 90, 9, [-1, -.5, 1, .5], [{**pin("1", -.7), "w": .5, "h": .5, "type": "smd"}])
    shape = [(0, 0), (15, 0), (15, 3.5), (25, 3.5), (25, 0), (40, 0), (40, 17), (0, 17)]
    snap = {"footprints": [holder, small], "outline": {"bbox": [0, 0, 40, 17], "polygon": shape}, "tech": B.TECH, "facts": {}}
    pb = BC.problem(snap)
    assert {b.name: b.hangs for b in pb.bodies} == {"BAT1": True, "R1": False}
    x, y, t, _ = arrange(pb)["at"]["BAT1"]
    for px in (-15, 15):
        assert 1.5 <= x + px * (1 if t == 0 else -1) <= 38.5 and 1.5 <= y <= 15.5
    assert not any(b.hangs for b in BC.problem({**snap, "outline": {"bbox": [0, 0, 40, 30]}}).bodies)


def test_a_rounded_outline_costs_few_corners_and_stays_where_it_was():
    arc = [(10 + 5 * math.cos(a / 20 * math.pi / 2), 10 + 5 * math.sin(a / 20 * math.pi / 2)) for a in range(21)]
    line = [(0, 0), (7, 0), (15, 0), *arc, (0, 15)]
    few = BC.plain(line, .05)
    assert set(few) <= set(line) and len(few) <= len(line) / 2 and (7, 0) not in few and {(0, 0), (15, 0), (0, 15)} <= set(few)

    def off(p):
        return min(abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / math.dist(a, b) for a, b in zip(few, [*few[1:], few[0]]))
    assert max(off(p) for p in line) <= .05


def test_a_wide_track_draws_harder_than_a_thin_one_and_a_plane_not_at_all():
    """Catches: a motor driver drawn to the controller by six thin lines and away from its plug, where its amps go; and parts pulled together by a supply
    that has a layer of its own."""
    def between(**kw):
        ends = [Body(n, (-1, -1, 1, 1), [(n, 0, 0)], at=(x, 5, 0, 0)) for n, x in (("amps", 2), ("line", 38))]
        return arrange(Problem((0, 0, 40, 10), [*ends, Body("drv", (-1, -1, 1, 1), [("amps", 0, 0), ("line", 0, 0)])], **kw))["at"]["drv"][0]
    assert between(heavy={"amps": 3.0}) < 8 and between(heavy={"line": 3.0}) > 32
    chip, cap = _board(1)[0], _two("C9", 20, 20, "+3V3", "GND")
    chip = {**chip, "pad_list": [{**p, "net": "+3V3" if k == 0 else p["net"]} for k, p in enumerate(chip["pad_list"])]}
    snap = _snap([chip, cap], facts={"widths": {"+5V": 1.0}})
    nets = lambda s: {n for b in BC.problem(s).bodies for n, *_ in b.pins}  # noqa: E731
    assert "+3V3" in nets(snap) and "+3V3" not in nets({**snap, "tech": {**snap["tech"], "planes": {"+3V3"}}})
    t = snap["tech"]
    assert BC.problem(snap).heavy == {"+5V": pytest.approx((1.0 + t["clearance"]) / (t["track"] + t["clearance"]))}


def test_a_capacitor_on_a_signal_is_no_supply_capacitor():
    """Catches: the one at a reset pin held to 3 mm as if the chip drew its current there, in the place of one that does."""
    pad = lambda n, x, net, pt="passive": {"num": n, "lx": x, "ly": 0.0, "w": .5, "h": .5, "type": "smd", "net": net, "pt": pt}      # noqa: E731
    chip = _fp("U1", 0, 0, [-3, -3, 3, 3], [pad("1", -2.7, "NRST", "input"), pad("2", 2.7, "+3V3", "power_in"), pad("3", 0, "GND", "power_in")])
    caps = [_fp(f"C{k}", 0, 0, [-1, -.5, 1, .5], [pad("1", -.7, n), pad("2", .7, "GND")], value="100n") for k, n in ((1, "NRST"), (2, "+3V3"))]
    bd = BC.Board({"footprints": [chip, *caps], "outline": {"bbox": [0, 0, 40, 40]}, "tech": B.TECH, "facts": {}})
    most = {c.of[0].split(".")[0]: (c.upper, c.limit) for c in BC.of_board(bd) if c.quantity == "distance"}
    assert most["C2"][1] == "inductance" and most["C1"][1] == "related" and most["C1"][0] > most["C2"][0]


def test_what_feeds_a_hot_part_is_kept_from_its_heat_as_far_as_that_lets_it():
    """Catches: a regulator's electrolytic asked to stand within 15 mm of its pin and 15 mm off its body: one of the two was always missed."""
    bd = BC.Board(_snap([_two("U1", 10, 10, "A", "GND"), _two("C1", 30, 10, "A", "GND")]))
    near, far = C.Condition("distance", ("C1#0", "U1#0"), upper=8.0), C.Condition("gap", ("U1", "C1"), lower=20.0)
    got = BC._farthest(bd, "U1", "C1", [near])
    assert 0 < got < 8
    BC_sources, BC.SOURCES[:] = list(BC.SOURCES), [lambda bd: iter([near, far])]
    try:
        out = {c.quantity: c for c in BC.of_board(bd)}
    finally:
        BC.SOURCES[:] = BC_sources
    assert not out["gap"].hard and out["gap"].lower == pytest.approx(got, abs=.01) and out["distance"].hard


def test_a_named_part_is_held_as_its_kind_asks():
    """Catches: a clamp or a solder jumper named for a plug's pin and held to a supply capacitor's 3 mm."""
    plug, clamp, cap = _two("J1", 5, 5, "D", "GND"), {**_two("D1", 20, 5, "D", "GND", "ESD9B5"), "near": "J1.1"}, {**_two("C1", 20, 9, "D", "GND", "100n"), "near": "J1.1"}
    bd = BC.Board(_snap([plug, clamp, cap]))
    most = {c.of[0].split(".")[0].split("#")[0]: c.upper for c in BC.named(bd)}
    assert most["C1"] <= bd.fig["decap_max_mm"] + 1 < most["D1"] <= bd.fig["related_max_mm"]


def test_in_the_last_step_no_wire_outweighs_a_limit():
    """Catches: a load capacitor left 0.07 mm too far from its crystal for the wires of the bigger part that stands between."""
    from kicad_mcp.pcb.arrange.layout import Layout
    from kicad_mcp.pcb.arrange.nudge import nudge
    far = [Body(f"far{k}", (-1, -1, 1, 1), [(f"n{k}", 0, 0)], at=(38, 4 + 4 * k, 0, 0)) for k in range(8)]
    chip, cap = Body("chip", (-1, -1, 1, 1), [("a", 0, 0)], at=(5, 18, 0, 0)), Body("cap", (-1, -.5, 1, .5), [("a", 0, 0)], turns=(0,))
    big = Body("big", (-2, -2, 2, 2), [(f"n{k}", 0, 0) for k in range(8)], turns=(0,))
    pb = Problem((0, 0, 40, 36), [chip, cap, big, *far], [Rule(("chip", 0), ("cap", 0), upper=2.0)])
    here = [(5, 18, 0, 0), (7.07, 18, 0, 0), (10.07, 18, 0, 0), *(b.at for b in far)]
    assert 0 < Layout(pb, here).rank()[1] < .1
    assert Layout(pb, nudge(pb, here)).rank()[1] == 0


def test_a_border_out_of_reach_is_left_out_and_changes_nothing():
    """Catches: places near a notch taken for free, or a body in the middle of the board refused, by the short cut that skips the edges it can't reach."""
    from kicad_mcp.pcb.arrange.layout import EPS, Layout, _meets, _within
    border = [(0, 0), (40, 0), (40, 20), (30, 20), (30, 30), (40, 30), (40, 40), (0, 40)]
    for inside in (None, (10, 10, 20, 20), (26, 16, 36, 26), (31, 21, 39, 29)):
        b = Body("b", (-1.5, -1, 1.5, 1), [("n", 0, 0)], turns=(0,), inside=inside)
        lay = Layout(Problem((0, 0, 40, 40), [b], border=border, inset=.5), [None])
        (xs, ys, free), = lay._grid(0, 0, 0)
        want = np.ones(free.shape, bool)
        for cx in (-1.5, 1.5):
            for cy in (-1, 1):
                want &= _within(border, xs + cx, (ys + cy)[:, None])
        for p, q in zip(border, [*border[1:], border[0]]):
            want &= ~_meets(p, q, xs, ys, (-1.5, -1, 1.5, 1), .5 - EPS)
        assert free.size and (free == want).all()


def test_what_is_level_is_never_torn_apart():
    """Catches: a drone's crystal set on the other side from its chip where that side had the nearer place, and never brought back."""
    from kicad_mcp.pcb.arrange.layout import Layout
    chip = Body("chip", (-3, -3, 3, 3), [("a", 0, 0)], at=(10, 10, 0, 1))
    small = Body("small", (-1, -1, 1, 1), [("a", 0, 0)], sides=(0, 1))
    from dataclasses import replace
    shut = [(1, (0, 0, 24, 40))]
    there = lambda level, sides=(0, 1): Layout(Problem((0, 0, 60, 40), [chip, replace(small, sides=sides)], [Rule(("chip", 0), ("small", 0), upper=2, level=level)], shut=shut), [chip.at, None]).best(1, [0])  # noqa: E731
    assert there(False)[3] == 0 and there(True)[3] == 1
    assert there(True, (0,))[3] == 0          # it has no other side: then that one


def test_parts_stand_between_the_headers_of_a_shield():
    """Catches: an Arduino shield whose headers are one part without a courtyard, its box the whole board: 14 parts of 14 found no place."""
    pad = lambda n, x, y: {"num": str(n), "lx": x, "ly": y, "w": 1.7, "h": 1.7, "type": "tht", "net": f"P{n}"}      # noqa: E731
    pins = [pad(n, 2.54 * n, y) for n, y in enumerate([0] * 14 + [36] * 14) for n in (n % 14,)]
    shield = {**_fp("SH1", 3, 2, [-1, -1, 34.1, 37], pins, locked=True), "courtyard": False}
    end = lambda n, x, net: {"num": n, "lx": x, "ly": 0, "w": 1, "h": 1, "type": "smd", "net": net}      # noqa: E731
    small = [_fp(f"R{k}", 60, 5 * k, [-3, -2, 3, 2], [end("1", -2, f"P{k}"), end("2", 2, f"P{k + 1}")]) for k in range(8)]
    pb = BC.problem(_snap([shield, *small], size=39))
    got = arrange(pb)
    assert got["left"] == [] and not got["off"]
    for name, (x, y, turn, side) in got["at"].items():
        body = next(b for b in pb.bodies if b.name == name)
        if name != "SH1":
            box = moved(box_at(body.box, turn, side), x, y)
            assert all(gap(box, (3 + p["lx"] - .85, 2 + p["ly"] - .85, 3 + p["lx"] + .85, 2 + p["ly"] + .85)) > 0 for p in pins), name
    assert BC.frames(BC.Board(_snap([{**shield, "courtyard": True}, *small], size=39)), (0, 0, 39, 39)) == []


def test_pins_that_go_through_keep_off_a_logo_on_the_other_side():
    """Catches: a fuse holder's pins through the bare copper of a logo on the back: three shorts on a shield made by people."""
    from kicad_mcp.pcb.arrange.layout import Layout
    b = Body("fuse", (-4, -2, 4, 2), [("a", -3, 0), ("b", 3, 0)], back=(-3.5, -.5, 3.5, .5), turns=(0,), feet=((-3.5, -.5, -2.5, .5), (2.5, -.5, 3.5, .5)))
    for back, deep, free in ((b.back, (True,), False), (None, (True,), True), (b.back, (), True)):        # a printed logo does a pin no harm
        lay = Layout(Problem((0, 0, 20, 20), [Body("fuse", b.box, b.pins, back=back, turns=(0,), feet=b.feet)], bare=[(1, (11, 8, 15, 12), *deep)]), [None])
        assert bool(lay.best(0, [], goal=(10, 10, 0, 0), known=None)[:2] == (10, 10)) is free


def test_the_solder_mask_between_two_parts_stays_whole():
    """Catches: a capacitor set so near a module's pads that the mask between them, 0.35 mm at the least on that board, would be left out: three shorts waiting for solder."""
    snap = _snap([_two("C1", 5, 5, "A", "GND"), _two("C2", 9, 5, "B", "GND")])
    bd, wide = BC.Board(snap), BC.Board({**snap, "tech": {**snap["tech"], "dam": 1.3}})
    a, b = bd.items[:2]
    assert bd.gap(a, b) < 1.3 and wide.gap(a, b) == 1.3
    assert BC.problem({**snap, "tech": {**snap["tech"], "dam": 1.3}}).need[0, 1] == pytest.approx(1.3 - a.skin - b.skin)


def test_nothing_stands_over_an_opening_in_the_board():
    """Catches: a module set over the two round openings of a plant sensor's board, two of its pads in the air. Only the outline was looked at, not what is cut out inside."""
    window = [(14, 10), (26, 10), (26, 30), (14, 30)]
    snap = _snap(_board(3))
    snap["outline"]["openings"] = [window]
    pb = BC.problem(snap)
    got = arrange(pb)
    assert got["left"] == [] and pb.cuts == [window]
    for b in pb.bodies:
        if b.name[0] != "\0":
            x, y, turn, side = got["at"][b.name]
            assert gap(moved(box_at(b.box, turn, side), x, y), (14, 10, 26, 30)) >= pb.inset - 1e-6, b.name


def test_a_part_is_as_large_as_its_pads_reach():
    """Catches: a barrel jack with a pin 1.3 mm outside the courtyard drawn for it, and a part set on that pin; the screws of a display under a fuse."""
    pad = lambda n, x, y, kind="smd": {"num": n, "lx": x, "ly": y, "w": 2.0, "h": 2.0, "type": kind, "net": "A" if n == "1" else "B"}      # noqa: E731
    jack = _fp("J1", 15, 20, [-4, -4, 4, 4], [pad("1", 4, 0, "tht"), pad("2", -2, 0, "tht"), pad("", 12, 0, "npth")], locked=True)
    assert BC.Item(jack).box == (-4, -4, 5, 4) and [p["lx"] for p in BC.Item(jack).far] == [12]
    pb = BC.problem(_snap([jack, _two("R1", 60, 20, "A", "B")]))
    lay = Layout(pb, [b.at for b in pb.bodies])
    k = next(k for k, b in enumerate(pb.bodies) if b.name == "R1")
    x, y, t, s = lay.best(k, [j for j in range(lay.n) if j != k], goal=(27, 20, 0, 0))
    box = moved(box_at(pb.bodies[k].box, t, s), x, y)
    assert gap(box, (26, 19, 28, 21)) >= B.TECH["clearance"] - 1e-6 and gap(box, (19, 19, 20, 21)) > 0


def test_the_far_screws_of_a_display_go_where_it_goes():
    """Catches: a display that moves, its four screws 22 mm from the plug that is all its courtyard shows, set down with a fuse on one of them."""
    from dataclasses import replace
    here = (20, 20, 0, 0)
    screen = Body("screen", (-5, -1, 5, 1), [("a", 0, 0)], pegs=((-1, 9, 1, 11),))
    fuse = Body("fuse", (-2, -1, 2, 1), [("a", 0, 0)], at=(20, 30, 0, 0), sides=(0, 1))
    pb = Problem((0, 0, 40, 40), [screen, fuse])
    x, y, turn, _ = Layout(pb, [None, fuse.at]).best(0, [1], goal=here)
    assert (x, y, turn) != here[:3] and gap(moved(box_at(screen.pegs[0], turn), x, y), (18, 29, 22, 31)) >= 0
    for side in (0, 1):             # and the other way round, on either side
        pb = Problem((0, 0, 40, 40), [replace(screen, at=here), replace(fuse, at=None, sides=(side,), turns=(0,))])
        x, y, *_ = Layout(pb, [here, None]).best(1, [0], goal=(20, 30, 0, side))
        box = moved((-2, -1, 2, 1), x, y)
        assert box[0] >= 21 - 1e-6 or box[2] <= 19 + 1e-6 or box[1] >= 31 - 1e-6 or box[3] <= 29 + 1e-6
    low = Layout(Problem((0, 0, 40, 30), [screen]), [None]).best(0, [], goal=(20, 29, 0, 0))
    peg = moved(box_at(screen.pegs[0], low[2]), low[0], low[1])
    assert peg[3] <= 30 + 1e-6 and peg[1] >= -1e-6


def test_where_far_holes_find_no_room_among_what_stays_the_rest_still_keeps_off_them():
    """Catches: a module whose screw holes fall on the plugs wherever it goes: with no place at all it was left out, and with its holes forgotten two parts stood on them, unroutable."""
    pad = lambda n, x, y, kind, net: {"num": n, "lx": x, "ly": y, "w": 2.0, "h": 2.0, "type": kind, "net": net}      # noqa: E731
    wall = [_fp(f"J{k}", 20, y, [-19.5, -7, 19.5, 7], [pad("1", 0, 0, "smd", "A"), pad("2", 5, 0, "smd", "B")], locked=True) for k, y in ((1, 8), (2, 32))]
    module = _fp("M1", 60, 20, [-3, -3, 3, 3], [pad("1", 0, 0, "smd", "A"), pad("", 12, 12, "npth", "")])
    pb = BC.problem(_snap([*wall, module, _two("R1", 60, 30, "A", "B")]))
    b = next(b for b in pb.bodies if b.name == "M1")
    assert b.pegs and b.over and arrange(pb)["left"] == []
    roomy = BC.problem(_snap([module, _two("R1", 60, 30, "A", "B")]))
    assert not next(b for b in roomy.bodies if b.name == "M1").over


def test_a_printed_label_is_no_reason_to_leave_a_part_out():
    """Catches: a module carrier's USB socket left without a place, since the only stretch of edge left for it bears its own printed label."""
    label = {**_fp("LBL", 20, 20, [-19, -19, 19, 19], []), "locked": True, "courtyard": False}
    for more, left in (({}, []), ({"bared": True}, ["R1"])):
        pb = BC.problem(_snap([{**label, **more}, _two("R1", 60, 30, "A", "B"), _two("R2", 60, 34, "A", "B")]))
        assert set(left) <= set(arrange(pb)["left"]) and (left or not arrange(pb)["left"])
