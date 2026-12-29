"""The stages of auto_place on their own, each given plain input: the capacitor block (decaps.py), the settling (settle.py), the
track room (track_room.py), the units of limits (place_limits.py)."""
from __future__ import annotations

import itertools
import math
import random

import numpy as np

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import bounds as B, decaps as D, place_anneal as PA, place_limits as L, placer as P, settle as S, spacing as SP, track_room as TR

NO_CONS = {"regions": {}, "keepouts": [], "together": [], "apart": [], "hot": [], "hot_spacing": 0, "side": {}}


def _two(ref, x, y, a, b, value="100n", fp="Capacitor_SMD:C_0603_1608Metric", size=(1.6, 0.8)):
    w, h = size
    return {"ref": ref, "x": x, "y": y, "rot": 0, "value": value, "footprint": fp, "lbbox": [-w / 2 - .25, -h / 2 - .25, w / 2 + .25, h / 2 + .25],
            "lsolids": [[-w / 2, -h / 2, w / 2, h / 2]],
            "pad_list": [{"num": n, "net": net, "lx": s * w * .48, "ly": 0, "w": .8, "h": .9, "type": "smd"} for n, net, s in (("1", a, -1), ("2", b, 1))]}


def _chip(nets, ref="U1", x=20, y=20, half=3.5, pitch=0.8):
    """A square chip, its pins round it, a quarter of the nets on each side."""
    n, pads = len(nets) // 4, []
    for k, net in enumerate(nets):
        side, i = divmod(k, n)
        s = (i - (n - 1) / 2) * pitch
        lx, ly = ((-half - .5, s), (s, half + .5), (half + .5, -s), (-s, -half - .5))[side]
        pads.append({"num": str(k + 1), "net": net, "lx": lx, "ly": ly, "w": 1.0 if side % 2 == 0 else .4, "h": .4 if side % 2 == 0 else 1.0, "type": "smd"})
    b = half + 1.0
    return {"ref": ref, "x": x, "y": y, "rot": 0, "value": "MCU", "footprint": "Package_QFP:LQFP-32_7x7mm_P0.8mm", "pad_list": pads,
            "lbbox": [-b - .25, -b - .25, b + .25, b + .25], "lsolids": [[-b, -b, b, b]]}


def _placer(fps, size=(40, 40), rules=None):
    pl = PA.ConstrainedPlacer([P.Part(d) for d in fps], {"bbox": [0, 0, *size]}, tech=B.TECH, facts={}, rules=rules)
    return pl


def test_the_pairing_is_the_least_of_all():
    """Against every way to pair them up, on 60 random tables."""
    rng = random.Random(0)
    for _ in range(60):
        n, m = rng.randint(1, 5), 6
        cost = [[rng.choice((rng.random() * 9, rng.randint(0, 3))) for _ in range(m)] for _ in range(n)]
        got = D.match(cost)
        assert len(set(got)) == n
        best = min(sum(cost[i][j] for i, j in enumerate(js)) for js in itertools.permutations(range(m), n))
        assert math.isclose(sum(cost[i][j] for i, j in enumerate(got)), best, abs_tol=1e-9)


def _board(caps=4):
    nets = ["+3V3" if k in (0, 7, 12, 21) else "GND" if k in (1, 8, 13, 22) else f"S{k}" for k in range(32)]
    return [_chip(nets), *(_two(f"C{i}", 2 + 3 * i, 2, "+3V3", "GND") for i in range(caps))]


def test_each_supply_pin_gets_its_own_capacitor_and_none_overlap():
    pl = _placer(_board())
    u = pl.by_ref["U1"]
    pl.commit(u, 20, 20, 0)
    got = pl.blocks.solve(u, 2)
    assert pl.blocks.exact and sorted(pd["num"] for *_, pd in got) == ["1", "13", "22", "8"]
    boxes = [c.rect(x, y, rot, side) for c, x, y, rot, side, _ in got] + [u.rect()]
    assert not any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3] for a, b in itertools.combinations(boxes, 2))
    for c, x, y, rot, side, pd in got:
        assert math.dist(c.pad_pos(D.supply_pad(c, "+3V3"), x, y, rot, side), u.pad_pos(pd)) <= pl.most[c.ref] + 1e-6


def test_the_block_is_the_least_of_every_choice():
    """Three capacitors and a few places each, against trying all of them; a neighbour stands in the way of the best ones."""
    pl = _placer([*_board(3), _two("R9", 14, 17, "X", "Y", "1k", "Resistor_SMD:R_1206_3216Metric", (3.2, 1.6))])
    u = pl.by_ref["U1"]
    pl.commit(u, 20, 20, 0)
    pl.commit(pl.by_ref["R9"], 13, 17, 90)
    b = pl.blocks
    kept, D.PLACES, D.FARTHER = (D.PLACES, D.FARTHER), 3, 2
    try:
        caps = b.of["U1"]
        got = b.solve(u, 2)
        opts = b._choices(u, caps[0], "top")
        hit = b._clashes([(caps, opts)], pl.room.first)
    finally:
        D.PLACES, D.FARTHER = kept
    best = math.inf
    for js in itertools.combinations(range(len(opts)), 3):
        if not any(hit[i] >> j & 1 for i, j in itertools.combinations(js, 2)):
            pins = [opts[j][1] for j in js]
            best = min(best, sum(opts[j][0] for j in js) + D.SHARED * (3 - len(set(pins))))
    cost = {(o[2], o[3], o[4]): o[0] for o in reversed(opts)}
    mine = sum(cost[x, y, rot] for _, x, y, rot, _, _ in got) + D.SHARED * (3 - len({pd["num"] for *_, pd in got}))
    assert b.exact and math.isclose(mine, best, abs_tol=1e-6), (mine, best)


def test_capacitors_share_the_only_free_pin():
    """Three of the four supply pins walled in: all four capacitors go to the fourth, each in a place of its own."""
    pl = _placer(_board(4), rules={"decap_max_mm": 8.0})
    u = pl.by_ref["U1"]
    pl.commit(u, 20, 20, 0)
    own = pl.blocks._choices
    pl.blocks._choices = lambda q, c, side: [o for o in own(q, c, side) if q.pads[o[1]]["num"] == "1"]
    got = pl.blocks.solve(u, 2)
    assert got and {pd["num"] for *_, pd in got} == {"1"} and len({(x, y) for _, x, y, *_ in got}) == 4


def test_a_block_that_does_not_fit_says_so():
    pl = _placer(_board(4), size=(12, 12))
    u = pl.by_ref["U1"]
    pl.commit(u, 6, 6, 0)
    assert pl.blocks.solve(u) is None


def test_what_settles_stands_clear_and_near_what_it_is_wired_to():
    """Eight two-pin parts in a ring, a locked one among them: no start of the best three leaves much overlap, the wire is a fraction
    of what it is where they are thrown at first, the locked part has not moved, and the same seed gives the same rest."""
    fps = [_two(f"R{i}", 5 + i, 5, f"N{i}", f"N{(i + 1) % 8}", "1k", "Resistor_SMD:R_0603_1608Metric") for i in range(8)]
    fps[0] |= {"locked": True, "x": 30.0, "y": 30.0}
    pl = _placer(fps)
    got = S.settle(pl, NO_CONS, 1)
    assert got == S.settle(_placer(fps), NO_CONS, 1)
    assert "R0" not in got[0]["at"] and len(got[0]["at"]) == 7
    field = S.Field(pl, NO_CONS)
    thrown = np.random.default_rng(0).random((20, 8, 2)) * 38 + 1
    wire = field.pull(np.where(field.free[None, :, None], thrown, field.fixed_at), np.zeros((20, 8), int), 0.1)[0].mean()
    assert got[0]["wire"] < 0.4 * wire and got[0]["overlap"] < 2
    x0 = [math.dist(at, (30, 30)) for at in got[0]["at"].values()]
    assert min(x0) < 8          # drawn to the locked one


def test_a_tile_counts_the_track_through_it_and_the_room_pads_leave():
    t = TR.Tiles({"bbox": [0, 0, 60, 60]}, {**B.TECH, "track": .2, "clearance": .2, "layers": 2}, {"track_fill": 0.5})
    assert (t.nx, t.ny, t.w) == (12, 12, 5.0)
    t.measure([], [(2.5, 2.5, 22.5, 2.5)])
    assert math.isclose(t.asked.sum(), 20) and math.isclose(t.asked[1, 0], 5)
    assert math.isclose(t.there[3, 3], 2 * 25 / 0.4)
    bent = t.measure([], [(2.5, 2.5, 12.5, 12.5)]).asked
    assert math.isclose(bent.sum(), 20) and math.isclose(bent[1, 0], 2.5) and bent[1, 1] == 0      # half along each bend
    full = P.Part(_chip(["A"] * 32, x=22.5, y=22.5))
    full.placed = True
    assert t.measure([full], []).there[4, 5] < 2 * 25 / 0.4


def test_every_limit_is_a_unit_that_can_be_left_out():
    """Each name of rule `without` is a unit's (or the bending, which spacing.Room keeps), says where its number comes from, and takes
    its own rows away and no others'."""
    assert set(B.NAMES) == set(L.UPPER) | set(L.LOWER) | {"bending"}
    assert all(len(src) > 15 for us in L.UPPER.values() for _, src in us) and all(len(u[1]) > 15 for u in L.LOWER.values())
    fps = [*_board(4), _two("R1", 5, 5, "S3", "+3V3", "10k", "Resistor_SMD:R_0603_1608Metric"), _two("C9", 9, 9, "S5", "GND", "1n")]
    rows = {off: {r[0] for r in _placer(fps, rules={"without": [off] if off else []}).limits} for off in (None, "related", "sense")}
    assert "related part" in rows[None] and rows["related"] == rows[None] - {"related part"}


def test_a_rail_with_more_capacitors_than_pins_puts_the_biggest_in_a_second_row():
    """Five on a rail of four pins: the four smallest keep decap_max_mm at most, the 10 uF may stand one capacitor and its gap farther."""
    fps = [*_board(4), _two("C8", 9, 9, "+3V3", "GND", "10u")]
    pl = _placer(fps)
    assert max(pl.most[f"C{i}"] for i in range(4)) <= 3.0 < pl.most["C8"] < 6.0


def test_a_pin_left_without_its_capacitor_counts_as_a_limit_missed():
    pl = _placer(_board())
    caps = pl.blocks.of["U1"]
    pins = [pd for pd in pl.by_ref["U1"].pads if pd["net"] == "+3V3"]
    for c, pd in zip(caps, pins):
        c.anchor = pl.by_ref["U1"], pd
    assert pl.blocks.unserved() == 0
    caps[3].anchor = pl.by_ref["U1"], pins[0]
    assert pl.blocks.unserved() == 1


def test_wires_through_a_box_are_counted_to_the_mm():
    box = (10, 10, 20, 14)
    assert math.isclose(PA._inside_mm([(0, 12, 30, 12)], box), 10) and math.isclose(PA._inside_mm([(12, 12, 12, 40)], box), 2)
    assert PA._inside_mm([(0, 0, 30, 9), (21, 10, 30, 14), (10, 10, 20, 10)], box) == 0
    rng = random.Random(3)
    for _ in range(50):         # against walking along the wire
        a, b, c, d = (rng.uniform(0, 30) for _ in range(4))
        n, long = 4000, math.dist((a, b), (c, d))
        walked = sum(10 < a + (c - a) * (k + .5) / n < 20 and 10 < b + (d - b) * (k + .5) / n < 14 for k in range(n)) * long / n
        assert math.isclose(PA._inside_mm([(a, b, c, d)], box), walked, abs_tol=0.03)


def test_crowding_costs_and_a_moves_cost_is_what_measuring_again_gives():
    parts = [P.Part(_two(f"R{i}", 5 + 3 * (i % 4), 5 + 3 * (i // 4), "A", "B", "1k")) for i in range(12)]
    for p in parts:
        p.placed = True
    rules = P.validate_rules({"even_weight": 20})
    even = SP.Even({"bbox": [0, 0, 60, 40]}, parts, rules)
    assert (even.nx, even.ny) == (3, 2) and even.cost > 0
    p, was = parts[0], even.cost
    old = [(p, p.x, p.y, p.rot, p.side)]
    p.x, p.y = 50, 30
    d, now = even.by(old, [p])
    even.keep(now, d)
    assert d < 0 and math.isclose(even.cost, was + d) and math.isclose(even.cost, SP.Even({"bbox": [0, 0, 60, 40]}, parts, rules).cost, abs_tol=1e-9)


def _hot(side_b="top", **extra):
    """A chip of 1.5 W and an electrolytic 1 mm beside it, both locked but for the electrolytic."""
    cap = _two("C1", 32, 20, "A", "GND", "100u", "Capacitor_THT:CP_Radial_D6.3mm_P2.50mm", (6.3, 6.3)) | {"side": side_b}
    return {"footprints": [_chip(["A", *(f"S{k}" for k in range(31))]) | {"locked": True}, cap | extra], "outline": {"bbox": [0, 0, 60, 40]}, "tech": B.TECH,
            "facts": {"watts": {"U1": (1.5, "given")}}}


def test_heat_goes_through_the_board():
    """The same two parts on one side or on both: too near is a limit missed either way."""
    rules = P.validate_rules(None)
    for side in ("top", "bottom"):
        rep = PA.principles_report(_hot(side), [], rules, two=True)
        assert ["C1", "U1"] in [m["parts"] for m in rep["limits_missed"] if m["bound"] == "heat"], side


def test_a_locked_part_is_still_held_to_a_chip_that_moves():
    """A locked crystal 25 mm from its chip's pins is named, once for each pin; with the chip locked too it is the caller's own."""
    fps = [*_board(0), _two("Y1", 45, 20, "S3", "S4", "8MHz", "Crystal:Crystal_SMD_3225-2Pin_3.2x2.5mm", (3.2, 2.5)) | {"locked": True}]
    snap = {"footprints": fps, "outline": {"bbox": [0, 0, 60, 40]}, "tech": B.TECH, "facts": {}}
    missed = lambda **kw: [m["parts"] for m in PA.principles_report(snap, [], P.validate_rules(None), **kw)["limits_missed"]]  # noqa: E731
    assert missed() == [["U1", "Y1"]] * 2 and missed(stay={"U1"}) == []


def test_volts_count_as_far_as_they_are_known():
    fps = [_two("R1", 10, 10, "HV", "MID", "1M", "Resistor_SMD:R_1206_3216Metric", (3.2, 1.6)), _two("R2", 10, 12, "+3V3", "S1", "1k", "Resistor_SMD:R_0603_1608Metric")]
    snap = {"footprints": fps, "outline": {"bbox": [0, 0, 60, 40]}, "tech": B.TECH, "facts": {"volts": {"HV": 400.0, "+3V3": 3.3}}}
    rep = PA.principles_report(snap, [], P.validate_rules(None))
    assert [m["parts"] for m in rep["limits_missed"] if m["bound"] == "voltage"] == [["R1", "R2"]] and rep["room"]["volts_not_known"] == ["MID", "S1"]


def test_only_capacitors_to_place():
    """refs= names a chip's capacitors alone: they are laid out round it and nothing else moves."""
    snap = {"footprints": _board(3), "outline": {"bbox": [0, 0, 40, 40]}, "tech": B.TECH, "facts": {}}
    got = PA.place(snap, refs=["C0", "C1", "C2"], effort=0.2)
    assert not got["unplaced"] and {m["ref"] for m in got["moves"]} == {"C0", "C1", "C2"} and got["principles_report"]["limits_missed"] == []


def test_a_switch_nodes_limit_leaves_room_for_all_its_parts():
    """Four pads round a small coil: never under crowd_ratio x the shortest tree if every two stood at their least distance."""
    parts = [P.Part(_two(r, 9 * i, 5, "SW", "X", size=(4, 2))) for i, r in enumerate(("U1", "D1", "L1", "C4"))]
    stage = {"regulator": parts[0], "inductor": parts[2], "sw_net": "SW"}
    of = {k: L.Board(parts, [stage], P.validate_rules({"sw_ratio": 0.1, "crowd_ratio": k}), B.TECH) for k in (1, 1.3)}
    got = {k: next(L.switch_nodes(bd))[0][-1] for k, bd in of.items()}
    p, q = parts[:2]
    two = B._apart(p, p.pads[0], q, q.pads[0], of[1].least(p, q), grid=B.PART_GRID)
    assert math.isclose(got[1], 3 * two, abs_tol=2e-3) and math.isclose(got[1.3], 1.3 * 3 * two, abs_tol=2e-3)


def test_capacitors_asked_for_nearer_than_the_makers_do_win_over_room_for_a_via():
    chip, cap = P.Part(_chip([f"N{k}" for k in range(32)], pitch=0.5)), P.Part(_two("C1", 5, 5, "N0", "GND"))
    cap.anchor = chip, chip.pads[0]
    assert [L.via_beside(chip, cap, P.validate_rules(r)) for r in (None, {"decap_max_mm": 2.0})] == [True, False]
