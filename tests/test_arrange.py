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
from kicad_mcp.pcb.arrange.data import box_at, moved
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
