"""A via is added exactly when its type and span can be built on the board's stackup (and is
refused with a ValueError otherwise); arcs and rounded corners keep every track end connected;
teardrops turned on for vias and pads really exist in the saved file and pass DRC, and turning
them off removes them; hostile input never crashes a tool.

Blind/buried/micro vias are easy to get subtly wrong (a "blind" via that reaches both surfaces, a
microvia spanning two layer pairs), and rounding a corner that silently disconnects a track
breaks the board without anyone noticing until DRC - so both are checked against an independent
model of what is legal, and by reloading the saved file.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
"""
from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import pcb_vias_arcs as M
from kicad_mcp.app import forget, load
from kicad_mcp.pcb.board import place_footprint
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.routing import add_track, delete_tracks, set_copper_layers

ALLOWED = (ValueError, KeyError)


def _stack_names(n):
    return ["F.Cu"] + [f"In{i}.Cu" for i in range(1, n - 1)] + ["B.Cu"]


def _legal(n, t, a, z):
    """Independent model: may a via of type t span copper layers a..z on an n-layer board?"""
    names = _stack_names(n)
    if a not in names or z not in names or a == z:
        return False
    i, j = sorted((names.index(a), names.index(z)))
    outer = (i == 0) + (j == n - 1)
    return {"through": (i, j) == (0, n - 1),
            "blind": n >= 4 and outer == 1,
            "buried": n >= 4 and outer == 0,
            "microvia": n >= 4 and j - i == 1 and outer == 1}[t]


# ----------------------------------------------------------------------------- vias
def _gen_via(rng):
    n = rng.choice([2, 4, 6])
    names = _stack_names(n) + ["In7.Cu", "F.SilkS"]  # a missing inner layer and a non-copper one
    return {"n": n, "type": rng.choice(list(M.VIA_TYPES)), "a": rng.choice(names), "z": rng.choice(names),
            "x": rng.uniform(105, 145), "y": rng.uniform(105, 135)}


def test_via_added_iff_legal_and_survives_reload(board):
    layers = {"n": 2}

    def f(c):
        if c["n"] != layers["n"]:
            set_copper_layers(board, c["n"])
            layers["n"] = c["n"]
        try:
            return M.add_via_advanced(board, c["x"], c["y"], c["type"], c["a"], c["z"], net="V")
        except ValueError as e:
            return {"refused": str(e)}

    def holds(c, out):
        legal = _legal(c["n"], c["type"], c["a"], c["z"])
        assert ("refused" in out) != legal, f"legal={legal} but got {out}"
        if not legal:
            return True
        assert out["type"] == c["type"]
        assert {out["start_layer"], out["end_layer"]} == {c["a"], c["z"]}
        forget(board)
        b = load(board)
        here = [v for v in b.GetTracks() if isinstance(v, pcbnew.PCB_VIA)
                and abs(v.GetPosition().x - pcbnew.FromMM(out["x_mm"])) < 100
                and abs(v.GetPosition().y - pcbnew.FromMM(out["y_mm"])) < 100]
        assert here, "via missing after reload"
        r = M.via_info(b, here[-1])
        assert r == out, f"reloaded {r} != added {out}"
        return True

    P.postcondition(f, _gen_via, holds, seeds=range(40))


def test_default_spans_are_legal(board):
    set_copper_layers(board, 4)

    def gen(rng):
        return {"type": rng.choice(list(M.VIA_TYPES)), "one": rng.choice([None, "F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])}

    def f(c):
        try:
            return M.add_via_advanced(board, 120, 120, c["type"], c["one"], None)
        except ValueError as e:
            return {"refused": str(e)}

    def holds(c, out):
        if "refused" in out:  # only a combination that has no legal partner may be refused
            assert c["one"] is not None and not any(
                _legal(4, c["type"], c["one"], z) for z in _stack_names(4)), out
            return True
        assert _legal(4, c["type"], out["start_layer"], out["end_layer"]), out
        if c["one"]:
            assert c["one"] in (out["start_layer"], out["end_layer"])
        return True

    P.postcondition(f, gen, holds, seeds=range(25))


def test_vias_pass_drc(board):
    set_copper_layers(board, 6)
    for i, (t, a, z) in enumerate([("through", None, None), ("blind", "F.Cu", "In2.Cu"), ("buried", "In1.Cu", "In4.Cu"),
                                   ("microvia", "B.Cu", None), ("microvia", "F.Cu", "In1.Cu")]):
        v = M.add_via_advanced(board, 110 + 6 * i, 115, t, a, z, net="V")
        # a stub on each end layer so the via is connected on two layers
        add_track(board, [[v["x_mm"], 115], [v["x_mm"], 125]], layer=v["start_layer"], net="V")
        add_track(board, [[v["x_mm"], 115], [v["x_mm"] + 2, 115]], layer=v["end_layer"], net="V")
    drc = run_drc(board)
    bad = [d for d in drc["details"] if d["type"] not in ("track_dangling",)]
    assert not bad, bad
    assert M.list_vias_by_type(board)["counts"] == {"through": 1, "blind": 1, "buried": 1, "microvia": 2}


# ----------------------------------------------------------------------------- arcs
def _gen_arc(rng):
    cx, cy, r = rng.uniform(115, 135), rng.uniform(110, 130), rng.uniform(0.5, 8)
    a0 = rng.uniform(0, 2 * math.pi)
    sweep = rng.choice([1, -1]) * rng.uniform(0.2, 1.9 * math.pi)
    p = [(cx + r * math.cos(a0 + sweep * k / 2), cy + r * math.sin(a0 + sweep * k / 2)) for k in range(3)]
    return {"pts": [[round(x, 4), round(y, 4)] for x, y in p], "r": r, "c": (cx, cy),
            "layer": rng.choice(["F.Cu", "B.Cu"]), "w": rng.uniform(0.1, 1)}


def test_arc_track_matches_its_circle_after_reload(board):
    def f(c):
        a = M.add_arc_track(board, *c["pts"], layer=c["layer"], width_mm=c["w"], net="ARC")
        forget(board)
        arcs = [M._arc_info(t) for t in load(board).GetTracks() if isinstance(t, pcbnew.PCB_ARC)]
        return a, next((x for x in arcs if x["start"] == a["start"] and x["mid"] == a["mid"]), None)

    def holds(c, out):
        a, again = out
        assert a == again, f"changed on reload: {a} vs {again}"
        assert abs(a["radius_mm"] - c["r"]) < 0.01, f"radius {a['radius_mm']} != {c['r']}"
        assert math.dist(a["center"], c["c"]) < 0.01
        assert a["start"] == c["pts"][0] and a["end"] == c["pts"][2], "ends moved"
        assert a["layer"] == c["layer"] and a["net"] == "ARC"
        return True

    P.postcondition(f, _gen_arc, holds, seeds=range(25))


def _gen_polyline(rng):
    pts = [[110.0, 110.0]]
    for _ in range(rng.randint(2, 6)):
        ang = rng.choice([0, 45, 90, 135, 180, 225, 270, 315, rng.uniform(0, 360)])
        ln = rng.choice([0.5, 1, 3, 6, 10])
        x, y = pts[-1]
        nxt = [round(x + ln * math.cos(math.radians(ang)), 3), round(y + ln * math.sin(math.radians(ang)), 3)]
        if nxt != pts[-1] and (len(pts) < 2 or nxt != pts[-2]):
            pts.append(nxt)
    if len(pts) < 3:
        return P.SKIP
    return {"pts": pts, "r": rng.choice([0.2, 1, 2, 5, 50]), "layer": rng.choice(["F.Cu", "B.Cu"])}


def _ends(b, net):
    out = Counter()
    for t in b.GetTracks():
        if t.GetNetname() == net and not isinstance(t, pcbnew.PCB_VIA):
            out[(t.GetStart().x, t.GetStart().y)] += 1
            out[(t.GetEnd().x, t.GetEnd().y)] += 1
    return out


def test_round_corners_keeps_tracks_connected(project):
    from kicad_mcp.pcb.board import set_board_outline
    board = project["board"]
    set_board_outline(board, 50, 50, 120, 120)
    k = {"i": 0}

    def f(c):
        k["i"] += 1
        net = f"R{k['i']}"
        delete_tracks(board)  # cases must not touch: KiCad gives touching pad-less tracks one net
        add_track(board, c["pts"], width_mm=0.2, layer=c["layer"], net=net)
        before = _ends(load(board), net)
        r = M.round_track_corners(board, c["r"], net=net)
        forget(board)
        b = load(board)
        arcs = [t for t in b.GetTracks() if isinstance(t, pcbnew.PCB_ARC) and t.GetNetname() == net]
        return before, _ends(b, net), r, [(t.GetRadius(), t.GetLength()) for t in arcs]

    def holds(c, out):
        before, after, r, arcs = out
        loose_before = {p for p, n in before.items() if n == 1}
        loose_after = {p for p, n in after.items() if n == 1}
        assert loose_after == loose_before, f"track ends changed: {loose_before} -> {loose_after}"
        assert all(n in (1, 2) for n in after.values()), f"a joint grew (zero-length segment?): {after}"
        assert len(arcs) == r["rounded"], "reported a different number of arcs than were saved"
        for rad, ln in arcs:
            # the arc's ends and middle are whole nm: where it hardly bows out, that alone moves its radius
            bow = rad * (1 - math.cos(ln / rad / 2))
            assert rad <= pcbnew.FromMM(c["r"]) * (1 + 2 / bow) + 1000 and ln > 0, f"arc radius {rad} > {c['r']} mm"
        return True

    P.postcondition(f, _gen_polyline, holds, seeds=range(30), min_cases=15)


def test_a_rounded_corner_is_tangent_and_stays_on_its_tracks(board):
    """One corner of two tracks of any length, often one very short, against plane geometry: each track keeps its far end
    and lies on the old one, losing at most half; the arc runs from cut to cut, square to the radius at both, and its
    middle lies inside the corner, r (1 / sin(phi / 2) - 1) from the old point. The radius is the one asked for where
    both tracks have the room (r / tan(phi / 2) well under half of each).
    Catches: an arc longer than the shorter track, one that bulges outwards or across the corner, the angle outside taken
    for the one inside, a radius shrunk without need."""
    def gen(rng):
        a, phi = rng.uniform(0, 2 * math.pi), math.radians(rng.uniform(25, 160))
        return {"a": a, "phi": phi * rng.choice([1, -1]), "len": rng.sample([rng.uniform(0.5, 2.5), rng.uniform(4, 15)], 2),
                "r": rng.choice([0.3, 1.0, 4.0])}

    def check(c):
        delete_tracks(board)
        C, half = (125.0, 120.0), abs(c["phi"]) / 2
        far = [(C[0] + ln * math.cos(t), C[1] + ln * math.sin(t)) for ln, t in zip(c["len"], (c["a"], c["a"] + c["phi"]))]
        add_track(board, [far[0], C, far[1]], width_mm=0.2, layer="F.Cu", net="N")
        assert M.round_track_corners(board, c["r"])["rounded"] == 1
        forget(board)
        xy = lambda p: (p.x / 1e6, p.y / 1e6)      # noqa: E731
        tracks = list(load(board).GetTracks())
        arc, = (t for t in tracks if isinstance(t, pcbnew.PCB_ARC))
        lines = [(xy(t.GetStart()), xy(t.GetEnd())) for t in tracks if t is not arc and not isinstance(t, pcbnew.PCB_ARC)]
        assert len(lines) == 2
        cuts = []
        for f, ln in zip(far, c["len"]):
            line, = (ab for ab in lines if min(math.dist(p, f) for p in ab) < 1e-5)
            cut = max(line, key=lambda p: math.dist(p, f))
            left = math.dist(cut, f)
            assert abs(left + math.dist(cut, C) - ln) < 1e-5, f"the track no longer lies on the old one: {line}"
            assert math.dist(cut, C) <= ln / 2 + 1e-5, f"the corner takes {math.dist(cut, C)} of {ln} mm"
            cuts.append(cut)
        ends = [xy(arc.GetStart()), xy(arc.GetEnd())]
        assert min(sum(map(math.dist, cuts, e)) for e in (ends, ends[::-1])) < 1e-5
        t = math.dist(cuts[0], C)
        r = t * math.tan(half)
        assert abs(math.dist(cuts[1], C) - t) < 1e-5
        assert abs(arc.GetRadius() / 1e6 - r) < 1e-3 * r + 1e-4, (arc.GetRadius() / 1e6, r)
        m = xy(arc.GetMid())
        to = [math.cos(c["a"] + c["phi"] / 2), math.sin(c["a"] + c["phi"] / 2)]        # from the corner inwards
        want = r * (1 / math.sin(half) - 1)
        assert math.dist(m, (C[0] + to[0] * want, C[1] + to[1] * want)) < 1e-4, f"the arc's middle is at {m}"
        need = c["r"] / math.tan(half)
        assert r <= c["r"] + 1e-5 and (need > 0.4 * min(c["len"]) or abs(r - c["r"]) < 1e-5), f"radius {r}, asked {c['r']}"

    P.for_all(gen, check, seeds=range(60))


def test_rounded_corners_pass_drc(board):
    add_track(board, [[110, 110], [130, 110], [130, 130], [140, 120]], width_mm=0.25, net="S")
    r = M.round_track_corners(board, 3)
    assert r["rounded"] == 2, r
    drc = run_drc(board)
    dangling = [d for d in drc["details"] if d["type"] == "track_dangling"]
    other = [d for d in drc["details"] if d["type"] != "track_dangling"]
    assert not other, other
    assert len(dangling) == 2, f"only the two free ends may dangle: {dangling}"  # first and last segment


# ----------------------------------------------------------------------------- teardrops
def _teardrop_board(board, rng):
    place_footprint(board, "Resistor_SMD:R_1206_3216Metric", "R1", "1k", 120, 120)
    place_footprint(board, "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "J1", "C", 135, 115)
    from kicad_mcp.pcb.routing import route_pads
    route_pads(board, "R1.2", "J1.1", width_mm=0.2, style="straight")
    vx, vy = rng.uniform(108, 112), rng.uniform(125, 132)
    M.add_via_advanced(board, vx, vy, net="TV", diameter_mm=0.8, drill_mm=0.4)
    add_track(board, [[vx, vy], [vx + 6, vy]], width_mm=0.2, layer="F.Cu", net="TV")
    add_track(board, [[vx, vy], [vx, vy - 5]], width_mm=0.2, layer="B.Cu", net="TV")


def test_teardrops_generated_and_removed(board):
    import random

    def f(seed):
        rng = random.Random(seed)
        forget(board)
        _teardrop_board(board, rng)
        on = M.set_teardrops(board, curved=rng.choice([True, False]), length_ratio=rng.uniform(0.3, 1),
                             width_ratio=rng.uniform(0.5, 1))
        text = Path(board).read_text(encoding="utf-8")
        drc = run_drc(board)
        off = M.set_teardrops(board, enabled=False)
        return on, text, drc, off

    def holds(seed, out):
        on, text, drc, off = out
        g = on["generated"]
        # via: one teardrop per layer with a track; R1.2 and J1.1: one each on F.Cu
        assert g["teardrops"] >= 4, f"expected >= 4 teardrops, got {g}"
        assert g["outline_area_mm2"] > 0, f"teardrops reported with no area: {g}"
        assert "TV F.Cu" in g["per_net_layer"] and "TV B.Cu" in g["per_net_layer"], g
        assert text.count("(teardrop") >= 4 and "(type padvia)" in text, "teardrop zones not in saved file"
        bad = [d for d in drc["details"] if d["severity"] == "error"]
        assert not bad, f"teardrops broke DRC: {bad}"
        assert off["generated"]["teardrops"] == 0, f"teardrops left after disabling: {off}"
        return True

    P.postcondition(f, lambda rng: rng.randint(0, 10**6), holds, seeds=range(1))


# ----------------------------------------------------------------------------- hostile input
_HOSTILE = [None, "", " ", "F.SilkS", "In99.Cu", "B.Cu", "F.Cu", "In1.Cu", 0, -1, 1e9, float("nan"),
            float("inf"), "x" * 300, "ünïcødé", [1], [], [1, 2, 3], [1e9, 0], ["a", "b"]]


def _gen_hostile(rng):
    h = lambda: rng.choice(_HOSTILE)  # noqa: E731
    num = lambda: rng.choice([h(), rng.uniform(-5, 200), 0.0, -0.1, 1e-9, 2500.0])  # noqa: E731
    pt_ = lambda: rng.choice([h(), [rng.uniform(100, 150), rng.uniform(100, 140)], [120, 120]])  # noqa: E731
    tool = rng.choice(["via", "arc", "round", "tear", "list"])
    if tool == "via":
        return tool, dict(x_mm=num(), y_mm=num(), via_type=rng.choice([h(), "through", "blind", "buried",
                                                                       "microvia", "BLIND", "laser"]),
                          start_layer=h(), end_layer=h(), net=rng.choice([None, "N", ""]),
                          diameter_mm=rng.choice([None, num()]), drill_mm=rng.choice([None, num()]))
    if tool == "arc":
        return tool, dict(start_mm=pt_(), mid_mm=pt_(), end_mm=pt_(), layer=h() or "F.Cu",
                          width_mm=rng.choice([None, num()]), net=rng.choice([None, "A"]))
    if tool == "round":
        return tool, dict(radius_mm=num(), net=rng.choice([None, "nope", "A"]), layer=rng.choice([None, h()]))
    if tool == "tear":
        return tool, dict(enabled=rng.choice([True, False]), nets=rng.choice([None, [], ["nope"], "A", ["A"]]),
                          refs=rng.choice([None, ["R9"], ["R1.9"], "R1", []]),
                          max_length_mm=rng.choice([None, num()]), width_ratio=rng.choice([None, num()]),
                          length_ratio=rng.choice([None, num()]), max_track_width_ratio=rng.choice([None, num()]),
                          generate=False)
    return tool, dict(via_type=rng.choice([None, "blind", "bogus"]))


def test_hostile_inputs_never_crash(board):
    set_copper_layers(board, 4)
    M.add_arc_track(board, [110, 110], [112, 108], [114, 110], net="A")
    fns = {"via": M.add_via_advanced, "arc": M.add_arc_track, "round": M.round_track_corners,
           "tear": M.set_teardrops, "list": M.list_vias_by_type}

    def f(case):
        tool, kw = case
        try:
            fns[tool](board, **kw)
        except TypeError as e:  # a wrong-typed argument must be a ValueError, not a TypeError
            raise AssertionError(f"TypeError: {e}") from e
        forget(board)
        load(board)  # and the file must still load

    P.never_crashes(f, _gen_hostile, allowed=ALLOWED, seeds=range(150))


def test_stitching_vias_keep_clear_of_the_nets_own_vias(board):
    """Mistake caught: a stitching via 0.10 mm from the hole of a ground via that was there already, because copper of the
    same net was no obstacle (examples/NodeX-F407, one of its layouts)."""
    from kicad_mcp.pcb.pcb_extra import add_stitching_vias
    from kicad_mcp.pcb.routing import add_via, add_zone
    for layer in ("F.Cu", "B.Cu"):
        add_zone(board, "GND", layer=layer, fill=False)
    first = add_stitching_vias(board, "GND", pitch_mm=5)["vias_added"]

    def holes():
        return [(t.GetPosition(), t.GetDrillValue()) for t in load(board).GetTracks() if t.Type() == pcbnew.PCB_VIA_T]

    at = holes()[0][0]
    delete_tracks(board, net="GND")
    add_via(board, at.x / 1e6 + 0.05, at.y / 1e6 + 0.4, net="GND")
    second = add_stitching_vias(board, "GND", pitch_mm=5)["vias_added"]
    assert first > 5 and second == first - 1, (first, second)
    rule, h = load(board).GetDesignSettings().m_HoleToHoleMin, holes()
    assert min((p - q).EuclideanNorm() - (d + e) / 2 for i, (p, d) in enumerate(h) for q, e in h[i + 1:]) >= rule
