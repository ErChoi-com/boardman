"""The board checks the layout search steers by: impedance, part heat and copper current.

check_impedance must find exactly the track that is off its target: a pair held to the differential
impedance at the gap actually drawn, a pair too far apart treated as two single lines, a net with no target
left alone, and the off-target length equal to the length planted. check_part_heat must give each part's
dissipation by the hand formula and call it hot exactly at hot_w. In the search, impedance_mismatch and
copper_overload must count what the checks find, and the hot parts must reach the placer's heat rule.

Why: a check that misreads the gap, the stackup or the pair passes boards that will not meet their
impedance; a heat check with the wrong power keeps the wrong parts apart; a search term that never fires
makes the search ignore the rule while reporting it as checked.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401
import test_copper as TC
import test_explore_pcb as TB
import test_stress as TS
from kicad_mcp.explore import explore_core as E
from kicad_mcp.explore import explore_pcb as X
from kicad_mcp.explore import layout_checks as L
from kicad_mcp.app import get_or_create_net, pt
from kicad_mcp.calc.calculators import differential, impedance, layer_geometry
from kicad_mcp.design.sync import sync_pcb_from_schematic

ALLOWED = (ValueError, TypeError, FileNotFoundError)


def _refused(f, cases):
    for x in cases:
        try:
            f(x)
        except ALLOWED:
            continue
        raise AssertionError(f"accepted {x!r}")


def _plane(b, layer, net="GND", box=(100.5, 100.5, 139.5, 129.5)):
    """A filled pour: what an impedance is measured against."""
    z = pcbnew.ZONE(b)
    z.SetLayer(layer)
    z.SetNet(get_or_create_net(b, net))
    o = z.Outline()
    o.NewOutline()
    x0, y0, x1, y1 = box
    for q in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        o.Append(pt(*q))
    b.Add(z)
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())


def _pair_board(work, tag, w, gap, length=10.0, y=103.0):
    """USB_D+ and USB_D- side by side on F.Cu, centre to centre w + gap apart, plus a SIG track, over a plane."""
    pcb = TB._board(work, tag)

    def plant(b):
        TB._track(b, "USB_D+", pcbnew.F_Cu, [(104.0, y), (104.0 + length, y)], w)
        TB._track(b, "USB_D-", pcbnew.F_Cu, [(104.0, y + w + gap), (104.0 + length, y + w + gap)], w)
        TB._track(b, "SIG", pcbnew.F_Cu, [(104.0, 127.0), (110.0, 127.0)], 0.25)
        _plane(b, pcbnew.B_Cu)
    return TB._edit(pcb, plant)


def _geo(pcb):
    g = layer_geometry(pcb, "F.Cu")
    return g["kind"], g["height_mm"], g["er"], g["thickness_mm"]


# ----------------------------------------------------------------------------- impedance
def test_a_pair_is_held_to_its_differential_impedance_at_the_gap_drawn(work):
    """Mistake caught: the gap misread (centre distance for edge gap, the wrong neighbour), a pair checked as
    single lines, the off-target length not the length drawn, a widened tolerance failing more track."""
    n = [0]

    def gen(rng):
        return {"w": rng.choice([0.15, 0.2, 0.3]), "gap": rng.choice([0.15, 0.2, 0.3, 0.5]),
                "L": rng.choice([6.0, 10.0, 14.0]), "off": rng.choice([0.0, 0.5])}

    def check(c):
        n[0] += 1
        pcb = _pair_board(work, f"z{n[0]}", c["w"], c["gap"], c["L"])
        kind, h, er, t = _geo(pcb)
        z = differential(kind, c["w"], h, c["gap"], er, t)["zdiff_ohm"]
        target = z * (1 + c["off"])
        r = L.check_impedance(pcb, {"USB_D*": target}, 10)
        assert {f["net"] for f in r["findings"]} == {"USB_D+", "USB_D-"}, r
        for f in r["findings"]:
            assert f["kind"] == "diff" and abs(f["gap_mm"] - c["gap"]) < 1e-6, f
            assert abs(f["z_ohm"] - z) <= 0.5 and abs(f["length_mm"] - c["L"]) < 1e-6, (f, z)
        assert r["off_target_mm"] == (0.0 if c["off"] == 0 else round(2 * c["L"], 2)), (r, c)
        assert r["passed"] == (c["off"] == 0)
        offs = [L.check_impedance(pcb, {"USB_D*": target}, tol)["off_target_mm"] for tol in (5, 20, 40, 80)]
        assert offs == sorted(offs, reverse=True), offs     # a wider tolerance never fails more track

    P.for_all(gen, check, seeds=range(4))


def test_an_uncoupled_pair_is_two_single_lines_and_other_nets_are_their_own(work):
    """Mistake caught: halves 10 mm apart still treated as coupled; a single net given the pair formula; a net
    with no target checked anyway."""
    pcb = _pair_board(work, "far", 0.2, 10.0)
    kind, h, er, t = _geo(pcb)
    r = L.check_impedance(pcb, {"USB_D*": 100, "SIG": 50}, 10)
    z0 = impedance(kind, 0.2, h, er, t)
    for f in r["findings"]:
        if f["net"].startswith("USB"):
            assert f["gap_mm"] is None and abs(f["z_ohm"] - 2 * z0) <= 0.5, f
        else:
            assert f["kind"] == "single" and abs(f["z_ohm"] - impedance(kind, 0.25, h, er, t)) <= 0.5, f
    assert {f["net"] for f in r["findings"]} == {"USB_D+", "USB_D-", "SIG"}
    assert {f["net"] for f in L.check_impedance(pcb, {"SIG": 50}, 10)["findings"]} == {"SIG"}
    assert L.check_impedance(pcb, {}, 10) == {
        "status": "not checked", "passed": None, "why": "no impedance target given", "off_target_mm": 0.0,
        "findings": [], "not_checked": []}


def test_targets_come_from_the_layout_constraints_and_steer_the_search(work):
    """Mistake caught: the project's constraints file ignored by the check, or the search term not counting
    what the check finds (the search would ignore the rule)."""
    pcb = _pair_board(work, "cons", 0.2, 0.2)
    kind, h, er, t = _geo(pcb)
    z = differential(kind, 0.2, h, 0.2, er, t)["zdiff_ohm"]
    (Path(pcb).parent / E.FILE).write_text(json.dumps({"pcb": {"params": {
        "impedance": {"USB_D*": z * 2}, "impedance_tolerance_pct": 5}}}))
    r = L.check_impedance(pcb)
    assert r["off_target_mm"] == 20.0, r
    assert TB._counts(pcb)["impedance_mismatch"] == 20.0
    assert TB._counts(pcb, E.load(pcb, "pcb", {"params": {"impedance": {}}}))["impedance_mismatch"] == 0


def test_bad_impedance_arguments_are_refused(work):
    pcb = TB._board(work, "bad")
    bad = [({"USB*": -1}, 10), ({"USB*": True}, 10), (["USB*"], 10), ({"USB*": 90}, 0), ({"USB*": 90}, 100),
           ({"USB*": 90}, True), ({"USB*": 90}, "10"), ({3: 90}, 10)]
    _refused(lambda a: L.check_impedance(pcb, *a), bad)
    _refused(lambda p: L.check_impedance(p, {"x": 1}, 10), [str(Path(pcb).with_suffix(".kicad_sch")),
                                                           str(work / "none.kicad_pcb")])


def test_the_most_specific_target_wins_whatever_the_order(work):
    """Mistake caught: a catch-all pattern overriding a net's own target because it was written first (USB
    held to 50 ohms single-ended), or an exact name losing to a pattern."""
    pcb = _pair_board(work, "prec", 0.2, 0.2)
    for targets in ({"*": 50, "USB*": 90, "USB_D+": 95}, {"USB_D+": 95, "USB*": 90, "*": 50}):
        got = {f["net"]: f["target_ohm"] for f in L.check_impedance(pcb, targets, 10)["findings"]}
        assert got == {"USB_D+": 95.0, "USB_D-": 90.0, "SIG": 50.0}, (targets, got)


def test_tracks_it_cannot_work_out_are_listed_not_passed(work):
    """Mistake caught: a track on a layer the stackup doesn't have, or one the formula can't take, silently
    skipped (the board would read as on target) or crashing the whole check."""
    pcb = TB._board(work, "nc")
    for lay, w, why in ((pcbnew.In1_Cu, 0.2, "In1.Cu"), (pcbnew.F_Cu, 0.0, "width_mm")):
        r = L.impedance_findings(pcb, [("SIG", lay, (104, 103, 110, 103), w)], {"SIG": 50}, 10)
        assert not r["passed"] and r["findings"] == [] and len(r["not_checked"]) == 1, r
        assert why in r["not_checked"][0]["why"], r


def test_the_planes_are_the_copper_that_is_there(work):
    """Mistake caught: the next layer taken for the plane when its copper stops short, belongs to the track
    itself, or is two layers down; an inner track with a plane on one side given a figure as if on both; the
    opening a plane has round a via's hole read as a missing plane."""
    from kicad_mcp.pcb.pcb_models_stackup import set_stackup
    x0, x1, y = 104.0, 124.0, 103.0

    def run(tag, layer, plant, target=50):
        pcb = TB._board(work, tag)
        b = pcbnew.LoadBoard(pcb)
        b.SetCopperLayerCount(4)
        TB._track(b, "SIG", layer, [(x0, y), (x1, y)], 0.2)
        plant(b)
        b.Save(pcb)
        TB.forget()
        set_stackup(pcb, copper_layers=4, dielectrics=[{"index": i, "thickness_mm": h, "epsilon_r": 4.5}
                                                       for i, h in ((1, 0.2), (2, 1.1), (3, 0.2))])
        return L.check_impedance(pcb, {"SIG": target}, 10), pcb

    full, pcb = run("near", pcbnew.F_Cu, lambda b: _plane(b, pcbnew.In1_Cu))
    near = round(impedance("microstrip", 0.2, 0.2, 4.5, layer_geometry(pcb, "F.Cu")["thickness_mm"]))
    assert full["not_checked"] == [] and [f["z_ohm"] for f in full["findings"]] == [near], full
    deep, _ = run("deep", pcbnew.F_Cu, lambda b: _plane(b, pcbnew.In2_Cu))
    assert deep["not_checked"] == [] and deep["findings"][0]["z_ohm"] > 1.5 * near and deep["passed"] is False, deep
    half, _ = run("half", pcbnew.F_Cu, lambda b: _plane(b, pcbnew.In1_Cu, box=(100.5, 100.5, 114.0, 129.5)))
    assert abs(half["not_checked"][0]["length_mm"] - 10) <= 0.5 and not half["passed"], half
    assert sorted((f["ok"] is None, round(f["length_mm"])) for f in half["findings"]) == [(False, 10), (True, 10)], half
    own, _ = run("own", pcbnew.F_Cu, lambda b: _plane(b, pcbnew.In1_Cu, "SIG"))
    assert own["passed"] is None and own["not_checked"], own
    one, _ = run("one", pcbnew.In1_Cu, lambda b: _plane(b, pcbnew.In2_Cu))
    assert one["passed"] is None and one["findings"][0]["ok"] is None, one
    both, _ = run("both", pcbnew.In1_Cu, lambda b: (_plane(b, pcbnew.F_Cu), _plane(b, pcbnew.In2_Cu)))
    assert both["not_checked"] == [] and both["findings"][0]["ok"] is not None, both
    hole, _ = run("hole", pcbnew.F_Cu, lambda b: (TB._via(b, "SIG", 110.0, y), TB._via(b, "+5V", 116.0, y + 0.6),
                                                  _plane(b, pcbnew.In1_Cu)), near)
    assert hole["passed"] is True and hole["findings"][0]["length_mm"] == x1 - x0, hole


def test_only_a_parallel_neighbour_alongside_sets_the_gap():
    """Mistake caught: the gap taken to a track crossing at an angle, or to one in line but past the end
    (both would read as a tight pair and give a wrong differential impedance)."""
    s, w = (0.0, 0.0, 10.0, 0.0), 0.2
    side = (0.0, 0.5, 10.0, 0.5)                      # alongside: edge gap 0.5 - 0.2 = 0.3
    assert abs(L._gap(s, w, [(side, 0.2)]) - 0.3) < 1e-9
    tilt = lambda deg: (0.0, 0.5, 10 * math.cos(math.radians(deg)), 0.5 + 10 * math.sin(math.radians(deg)))  # noqa: E731
    assert L._gap(s, w, [(tilt(5), 0.2)]) is not None   # within 10 degrees: still alongside
    for other in ((5.0, -1.0, 5.0, 1.0), tilt(15), (20.0, 0.5, 30.0, 0.5), (3.0, 0.5, 3.0, 0.5)):
        assert L._gap(s, w, [(other, 0.2)]) is None, other   # across, too steep, past the end, a dot
    assert L._gap((1.0, 1.0, 1.0, 1.0), w, [(side, 0.2)]) is None
    assert abs(L._gap(s, w, [((0.0, 2.0, 10.0, 2.0), 0.2), (side, 0.2)]) - 0.3) < 1e-9   # the nearest one


def test_the_gap_beside_a_track_is_the_narrowest_along_their_common_stretch():
    """Two straight tracks that draw together: what counts is the copper to copper distance where they are nearest, only
    where they run side by side. The reference walks both lines in small steps, whatever way each is drawn.
    Catches: the gap taken at its widest, in the middle or past the shared stretch, half a width forgotten."""
    def gen(rng):
        a, off, tilt = rng.uniform(0, 2 * math.pi), rng.uniform(0.5, 1.5) * rng.choice([1, -1]), math.radians(rng.uniform(-3, 3))
        t0, ln = rng.uniform(-3, 6), rng.uniform(4, 12)
        at = lambda t, u: (3 + t * math.cos(a) - u * math.sin(a), 5 + t * math.sin(a) + u * math.cos(a))    # noqa: E731
        s, o = [at(0, 0), at(10, 0)], [at(t0, off), at(t0 + ln, off + ln * math.tan(tilt))]
        if off * (off + ln * math.tan(tilt)) <= 0 or min(10, t0 + ln) - max(0, t0) < 1.2:       # they cross, or hardly meet
            return P.SKIP
        rng.shuffle(s), rng.shuffle(o)
        return {"s": (*s[0], *s[1]), "o": (*o[0], *o[1]), "w": rng.choice([0.2, 0.6]), "wo": rng.choice([0.2, 1.0])}

    def check(c):
        s, o, n = c["s"], c["o"], 20000
        L = math.hypot(s[2] - s[0], s[3] - s[1])
        ux, uy = (s[2] - s[0]) / L, (s[3] - s[1]) / L
        best = math.inf
        for k in range(n + 1):
            x, y = o[0] + (o[2] - o[0]) * k / n - s[0], o[1] + (o[3] - o[1]) * k / n - s[1]
            if 0 <= x * ux + y * uy <= L:
                best = min(best, abs(y * ux - x * uy))
        got = L_alongside(s, c["w"], o, c["wo"])
        assert got is not None and abs(got - (best - (c["w"] + c["wo"]) / 2)) < 1e-3, (got, best)
    L_alongside = L._alongside
    P.for_all(gen, check, seeds=range(60), min_cases=30)


# ----------------------------------------------------------------------------- part heat
def test_part_heat_is_the_hand_formula_and_hot_is_cut_at_hot_w(work):
    """Mistake caught: the wrong power (input current for output, no quiescent term), the junction temperature
    not ambient + P · θja, a part called hot below hot_w or missed at it."""
    chain = TS._chain(work)
    board = str(Path(chain).with_suffix(".kicad_pcb"))

    def gen(rng):
        return {**TS._gen(rng), "hot_w": rng.choice([0.0, 0.05, 0.3, 2.0])}

    def check(c):
        it = TS._intent(c)
        r = L.check_part_heat(chain, it, c["hot_w"])
        v5, v3 = TS.RAILS["+5V"], TS.RAILS["+3V3"]
        p = (v5["max"] - v3["min"]) * c["i3"] + v5["max"] * c["iq"]
        u2 = next(q for q in r["parts"] if q["part"] == "U2")
        assert abs(u2["power_w"] - p) <= 1e-5 * max(p, 1), (u2, p)
        assert abs(u2["tj_c"] - (TS.TA + p * c["th"])) <= 1e-4 * u2["tj_c"], u2
        assert ("U2" in r["hot"]) == (p >= c["hot_w"]), (r["hot"], p)
        assert r["passed"] == all(q["ok"] for q in r["parts"])
        assert L.check_part_heat(board, it, c["hot_w"]) == r

    P.for_all(gen, check, seeds=range(4))
    _refused(lambda w: L.check_part_heat(chain, TS._intent(TS._gen(random.Random(0))), w), [-1, True, "1"])


def test_hot_parts_reach_the_search(work):
    """Mistake caught: hot parts found but never passed on, so the placer and hot_spacing leave them alone."""
    chain = TS._chain(work)
    c = {**TS._gen(random.Random(1)), "i3": 0.4, "iq": 0.005}
    (Path(chain).parent / "intent.json").write_text(json.dumps({**TS._intent(c), "layout": {"pcb": {"params": {"hot_w": 0.1}}}}))
    board = str(Path(chain).with_suffix(".kicad_pcb"))
    cons, heat = X.with_part_heat(board, E.load(board, "pcb"))
    assert "U2" in heat["hot"] and "U2" in cons["params"]["hot"], heat
    sync_pcb_from_schematic(chain)
    assert "U2" in X._placer_inputs(Path(board), cons["params"])[0]["hot"]   # and on to the placer
    r = X.explore_layouts(board, candidates=1, budget_s=5, out_dir=str(work / "heat"))   # the search itself
    assert "U2" in r["part_heat"]["hot"], r["part_heat"]
    bare = TB._board(work, "bare")
    Path(bare).with_suffix(".kicad_sch").unlink()
    assert X.with_part_heat(bare, E.load(bare, "pcb"))[1] is None
    (Path(chain).parent / "intent.json").write_text("{not json")   # the heat check can't run: said, not hidden
    kept, err = X.with_part_heat(board, cons)
    assert kept is cons and "error" in err, err


# ----------------------------------------------------------------------------- copper current
def test_copper_overload_counts_what_check_copper_fails(work):
    """Mistake caught: the copper check never run in the search, or its failures not counted (a thin power
    track would pass), or a passing board charged."""
    for w5, amps in ((0.1, 3.0), (3.0, 0.1)):
        sch, pcb = TC._pair(work, w5=w5, wg=3.0)
        (Path(sch).parent / "intent.json").write_text(json.dumps(
            TC._intent({}, {"+5V": {"J2": amps}}, feeds={"+5V": "J1"})))
        direct = sum(1 for f in TC._C().check_copper(sch)["findings"] if f["check"] in X.COPPER_CHECKS and not f["ok"])
        n = TB._counts(pcb)["copper_overload"]
        assert n == direct and (n > 0) == (w5 == 0.1), (w5, n, direct)
    assert E.load(pcb, "pcb")["hard"].count("copper_overload") == 1


def _over_ground(work, tag, w, beside=None, net="GND", tracks=(), h=1.53):
    """SIG, w wide, 25 mm along F.Cu of a 2-layer board with GND under it; beside: a pour of net that far from it."""
    from kicad_mcp.pcb.pcb_models_stackup import set_stackup
    pcb = TB._board(work, tag)

    def plant(b):
        TB._track(b, "SIG", pcbnew.F_Cu, [(106.0, 121.5), (131.0, 121.5)], w)
        for name, dy, wide, x0, x1 in tracks:
            TB._track(b, name, pcbnew.F_Cu, [(x0, 121.5 + dy), (x1, 121.5 + dy)], wide)
        _plane(b, pcbnew.B_Cu)
        for side in (-1, 1) if beside else ():
            y = sorted((121.5 + side * (w / 2 + beside), 121.5 + side * 7))
            _plane(b, pcbnew.F_Cu, net, (104.5, y[0], 132.5, y[1]))
            TB._via(b, net, 105.5, 121.5 + side * 6)
        for z in b.Zones():
            z.SetLocalClearance(10000)
        pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    set_stackup(pcb, dielectrics=[{"index": 1, "thickness_mm": h, "epsilon_r": 4.5}])
    return TB._edit(pcb, plant)


def test_a_pour_beside_the_track_counts(work):
    """Mistake caught: a 2.9 mm track with GND 0.5 mm beside it passed as 49 ohm (41 with the pour, 34 at 0.2 mm), and
    a 1.2 mm one that is right with GND at 0.2 mm failed as 78. Reference: the closed form for grounded coplanar
    lines, within the 4 % that copper thickness takes off."""
    from test_line_field import _grounded_coplanar
    for i, (w, g, ok) in enumerate(((2.9, None, True), (2.9, 0.5, False), (2.9, 0.2, False), (1.2, None, False), (1.2, 0.2, True))):
        f, = L.check_impedance(_over_ground(work, f"cp{i}", w, g), {"SIG": 50}, 10)["findings"]
        assert f["ok"] is ok, (w, g, f)
        if g:
            assert 0.92 < f["z_ohm"] / _grounded_coplanar(w, g, 1.53, 4.5) < 1.01 and abs(f["pour_gap_mm"] - g) < 0.03, (w, g, f)


def test_a_pour_of_the_tracks_own_net_or_a_track_beside_it_is_not_passed_over(work):
    """Mistake caught: a track inside its own net's pour judged by its own width; a neighbouring track that decides
    whether the impedance is in tolerance not said, wherever along the track it runs."""
    r = L.check_impedance(_over_ground(work, "own", 2.9, 0.01, "SIG"), {"SIG": 50}, 10)
    assert r["passed"] is None and "own net" in r["why"], r
    r = L.check_impedance(_over_ground(work, "nb", 2.9, tracks=[("OTHER", 1.45 + 0.2 + 0.5, 1.0, 109.0, 117.0),
                                                              ("OTHER", -1.45 - 0.2 - 0.5, 1.0, 109.0, 117.0)]), {"SIG": 50}, 10)
    assert r["passed"] is None and "OTHER" in r["why"] and r["findings"][0]["ok"] is None, r
    r = L.check_impedance(_over_ground(work, "far", 2.9, tracks=[("OTHER", 5.5, 0.2, 109.0, 117.0)]), {"SIG": 50}, 10)
    assert r["passed"] is True, r


def _pads_free(work, tag, plant, h=1.53):
    from kicad_mcp.pcb.pcb_models_stackup import set_stackup
    pcb = TB._board(work, tag)
    set_stackup(pcb, dielectrics=[{"index": 1, "thickness_mm": h, "epsilon_r": 4.5}])

    def all_(b):
        _plane(b, pcbnew.B_Cu)
        plant(b)
        for z in b.Zones():
            z.SetLocalClearance(10000)
            z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER)
        pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    return TB._edit(pcb, all_)


def _area(b, net, corners):
    z = pcbnew.ZONE(b)
    z.SetLayer(pcbnew.F_Cu)
    if net:
        z.SetNet(get_or_create_net(b, net))
    z.Outline().NewOutline()
    for q in corners:
        z.Outline().Append(pt(*q))
    b.Add(z)


def _strip(b, net, y0, y1, x0=104.5, x1=132.5, via=True):
    if via:
        TB._via(b, net, x0 + 0.5, (y0 + y1) / 2)
    _area(b, net, ((x0, min(y0, y1)), (x1, min(y0, y1)), (x1, max(y0, y1)), (x0, max(y0, y1))))


def test_copper_that_is_not_two_even_pours_is_never_a_silent_pass(work):
    """Mistake caught: the pour between the halves of a pair left out (77 ohm said, about 71 right by a finite-difference
    solution); a pair with a pour on one side judged as if it had two; the longest gap of a tapering pour taken for all
    of it; a pour with no net, or a loose piece, taken as ground."""
    Y = 121.5

    def pair(w, gap):
        def tracks(b):
            for net, s in (("USB_D+", -1), ("USB_D-", 1)):
                TB._track(b, net, pcbnew.F_Cu, [(106.0, Y + s * (w + gap) / 2), (131.0, Y + s * (w + gap) / 2)], w)
        return tracks

    def between(b):
        pair(2.0, 3.0)(b)
        _strip(b, "GND", Y - 1.3, Y + 1.3)

    def one_side(b):
        pair(0.8, 0.15)(b)
        _strip(b, "GND", Y + 0.95 + 0.2, Y + 7)

    def two_sides(b):
        one_side(b)
        _strip(b, "GND", Y - 0.95 - 0.2, Y - 7)

    def taper(b):
        TB._track(b, "SIG", pcbnew.F_Cu, [(106.0, Y), (131.0, Y)], 2.9)
        for s in (-1, 1):
            _area(b, "GND", ((104.5, Y + s * 1.55), (132.5, Y + s * 4.5), (132.5, Y + s * 7), (104.5, Y + s * 7)))
            TB._via(b, "GND", 105.5, Y + s * 6)

    def loose(net):
        def plant(b):
            TB._track(b, "SIG", pcbnew.F_Cu, [(106.0, Y), (131.0, Y)], 2.9)
            for s in (-1, 1):
                _strip(b, net, Y + s * 1.65, Y + s * 2.65, via=False)
        return plant
    both = L.check_impedance(_pads_free(work, "two", two_sides), {"USB_*": 90}, 10)["findings"][0]["z_ohm"]
    none = L.check_impedance(_pads_free(work, "no", pair(0.8, 0.15)), {"USB_*": 90}, 10)["findings"][0]["z_ohm"]
    assert both < 0.97 * none, (both, none)
    def even(b):          # 0.5 mm from both halves
        pair(0.8, 0.15)(b)
        for s in (-1, 1):
            _strip(b, "GND", Y + s * (0.875 + 0.5), Y + s * 7)
    r = L.check_impedance(_pads_free(work, "even", even), {"USB_*": 90}, 10)
    assert r["passed"] is False and {round(f["z_ohm"]) for f in r["findings"]} == {80}, r      # 81 is the least that passes
    mid = (both + none) / 2
    edge = 100 * (none / mid - 1) * 0.6          # a tolerance only one of the two is in
    for tag, plant, targets, tol, why in (
            ("btw", between, {"USB_*": 80}, 10, "between the two halves"), ("one", one_side, {"USB_*": none}, edge, "one half"),
            ("tap", taper, {"SIG": 50}, 10, "changes along it"), ("nonet", loose(None), {"SIG": 50}, 10, "tied to nothing"),
            ("loose", loose("GND"), {"SIG": 50}, 10, "tied to nothing")):
        r = L.check_impedance(_pads_free(work, tag, plant), targets, tol)
        assert r["passed"] is None and why in r["why"], (tag, r)
    assert L.check_impedance(_pads_free(work, "far", one_side), {"USB_*": 60}, 10)["passed"] is False     # wrong either way


def test_a_target_that_names_no_track_is_said(work):
    """Mistake caught: a misspelt net in the targets reads as checked."""
    r = L.check_impedance(_over_ground(work, "sp", 2.9), {"SIG": 50, "SGI": 50}, 10)
    assert r["status"] == "partly checked" and "SGI" in r["why"], r
