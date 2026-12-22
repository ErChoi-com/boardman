"""The PCB calculators agree with published values (IPC-2221 chart points, Pozar's microstrip and
stripline design examples, copper's 0.5 mohm/square), move the right way (more current needs a
wider trace, a wider trace has lower impedance, a wider gap raises Zdiff), invert exactly (width ->
impedance -> width), stay physical (1 <= er_eff <= er, Zdiff < 2 Z0) and refuse hostile input with a
ValueError.

Pure functions, so many seeds.
"""
from __future__ import annotations

import math

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import calculators as C

ALLOWED = (ValueError, KeyError, FileNotFoundError, TypeError)
KINDS = ["microstrip", "stripline", "diff_microstrip", "diff_stripline"]


def _rel(a, b, tol):
    return abs(a - b) <= tol * abs(b)


# ----------------------------------------------------------------------------- published values
REFERENCE = [
    # (name, function, expected, relative tolerance)
    ("IPC-2221 1 A, 10 C, 1 oz outer = 11.8 mil",
     lambda: C.trace_width_mm(1, 10, 1, "external") / C.MIL, 11.8, 0.02),
    ("IPC-2221 1 A, 10 C, 1 oz inner = 30.8 mil",
     lambda: C.trace_width_mm(1, 10, 1, "internal") / C.MIL, 30.8, 0.02),
    ("IPC-2221: an inner layer carries half an outer one (k 0.024 vs 0.048): 2 A outer = 1 A inner",
     lambda: C.trace_width_mm(2, 10, 1, "external") / C.MIL, 30.8, 0.02),
    ("1 oz copper is 0.5 mohm per square",
     lambda: C.resistance_ohm(10, 10, C.OZ_MM, 20) * 1e3, 0.497, 0.02),
    ("Pozar ex. 3.7: er 2.2, w/h 3.081 microstrip = 50 ohm",
     lambda: C.microstrip(1.5405, 0.5, 2.2, 0)["z0_ohm"], 50.0, 0.02),
    ("Pozar ex. 3.7: its effective er = 1.87",
     lambda: C.microstrip(1.5405, 0.5, 2.2, 0)["er_eff"], 1.87, 0.02),
    ("Pozar ex. 3.5: stripline b 3.2 mm, er 2.2, w 2.66 mm = 50 ohm",
     lambda: C.stripline(2.66, 3.2, 2.2, 0)["z0_ohm"], 50.0, 0.02),
    ("IPC-2141 microstrip formula by hand",
     lambda: C.microstrip(0.3, 0.2, 4.5, 0.035, "ipc2141")["z0_ohm"],
     87 / math.sqrt(5.91) * math.log(5.98 * 0.2 / (0.8 * 0.3 + 0.035)), 1e-9),
    ("IPC-2141 stripline formula by hand",
     lambda: C.stripline(0.2, 0.5, 4.2, 0.035, "ipc2141")["z0_ohm"],
     60 / math.sqrt(4.2) * math.log(4 * 0.5 / (0.67 * math.pi * (0.8 * 0.2 + 0.035))), 1e-9),
    ("Wide strip tends to the parallel-plate limit 377 h / (w sqrt(er))",
     lambda: C.microstrip(200, 0.1, 1.0, 0)["z0_ohm"], 376.73 * 0.1 / 200, 0.03),
]


def test_matches_published_values():
    def gen(rng):
        return rng.randrange(len(REFERENCE))

    def got(i):
        return REFERENCE[i][1]()

    def want(i):
        return REFERENCE[i][2]

    def eq(a, b):
        return _rel(a, b, 0.05)  # coarse here; exact tolerance checked below with the name

    P.matches_reference(got, want, gen, eq=eq, seeds=range(60))
    for name, fn, exp, tol in REFERENCE:
        v = fn()
        assert _rel(v, exp, tol), f"{name}: got {v:.4g}, expected {exp:.4g} (+-{tol:.0%})"


# ----------------------------------------------------------------------------- monotonic
def _gen_geom(rng, kind=None):
    kind = kind or rng.choice(KINDS)
    return {"kind": kind, "height_mm": rng.uniform(0.05, 2.0), "er": rng.uniform(1.0, 12.0),
            "thickness_mm": rng.choice([0, 0.0175, 0.035, 0.07]), "spacing_mm": rng.uniform(0.05, 1.0),
            "method": "wadell"}


def test_more_current_needs_wider_trace():
    def pairs(rng):
        a, b = sorted((rng.uniform(0.01, 50), rng.uniform(0.01, 50)))
        base = {"temp_rise_c": rng.uniform(1, 100), "copper_oz": rng.choice([0.5, 1, 2, 3]),
                "layer": rng.choice(["external", "internal"])}
        return ({**base, "current_a": a}, {**base, "current_a": b})

    P.monotonic(lambda c: C.trace_width_mm(**c), pairs, seeds=range(300))


def test_wider_trace_lower_impedance():
    def pairs(rng):
        g = _gen_geom(rng)
        if g["kind"].endswith("stripline"):
            g["height_mm"] = max(g["height_mm"], 2.5 * g["thickness_mm"] + 0.05)
        a, b = sorted((rng.uniform(0.02, 5), rng.uniform(0.02, 5)))
        return ({**g, "width_mm": a}, {**g, "width_mm": b})

    P.monotonic(lambda c: -C.impedance(**c), pairs, seeds=range(300))


def test_wider_gap_higher_zdiff():
    def pairs(rng):
        g = _gen_geom(rng, rng.choice(KINDS[2:]))
        g["height_mm"] = max(g["height_mm"], 2.5 * g["thickness_mm"] + 0.05)
        a, b = sorted((rng.uniform(0.02, 3), rng.uniform(0.02, 3)))
        g["width_mm"] = rng.uniform(0.05, 1)
        return ({**g, "spacing_mm": a}, {**g, "spacing_mm": b})

    P.monotonic(lambda c: C.impedance(**c), pairs, seeds=range(200))


def test_bigger_via_carries_more():
    def pairs(rng):
        a, b = sorted((rng.uniform(0.1, 2), rng.uniform(0.1, 2)))
        return (a, b)

    P.monotonic(lambda d: C.via_current_a(d, 0.025, 10), pairs, seeds=range(100))
    P.monotonic(lambda d: -C.via_resistance_ohm(d, 1.6, 0.025), pairs, seeds=range(100))


# ----------------------------------------------------------------------------- round trips
def test_width_impedance_round_trip():
    def gen(rng):
        g = _gen_geom(rng)
        if g["kind"].endswith("stripline"):
            g["height_mm"] = max(g["height_mm"], 2.5 * g["thickness_mm"] + 0.05)
        g["width_mm"] = rng.uniform(0.05, 3) * g["height_mm"]
        g["width_mm"] = min(max(g["width_mm"], 0.02), 25 * g["height_mm"])
        return g

    def enc(g):
        z = C.impedance(**g)
        return {k: v for k, v in g.items() if k != "width_mm"} | {"target_ohm": z}

    def dec(t):
        return C.width_for_impedance(**t)

    P.round_trip(enc, lambda t: {**{k: v for k, v in t.items() if k != "target_ohm"}, "width_mm": dec(t)}, gen,
                 eq=lambda a, b: _rel(a["width_mm"], b["width_mm"], 1e-3), seeds=range(200))


def test_width_current_round_trip():
    def gen(rng):
        return {"current_a": rng.uniform(0.01, 30), "temp_rise_c": rng.uniform(1, 80),
                "copper_oz": rng.choice([0.5, 1, 2]), "layer": rng.choice(["external", "internal"])}

    P.round_trip(lambda c: (C.trace_width_mm(**c), c), lambda wc: {**wc[1], "current_a": C.trace_current_a(
        wc[0], wc[1]["temp_rise_c"], wc[1]["copper_oz"], wc[1]["layer"])}, gen,
        eq=lambda a, b: _rel(a["current_a"], b["current_a"], 1e-9), seeds=range(100))


# ----------------------------------------------------------------------------- physical bounds
def test_effective_er_bounded():
    def gen(rng):
        return {"width_mm": rng.uniform(0.01, 10), "height_mm": rng.uniform(0.02, 3), "er": rng.uniform(1, 15),
                "thickness_mm": rng.choice([0, 0.035, 0.07])}

    P.bounded(lambda c: C.microstrip(**c)["er_eff"], gen, lo=lambda c: 1.0, hi=lambda c: c["er"] + 1e-9,
              seeds=range(300))


def test_coupling_lowers_zdiff():
    def gen(rng):
        g = _gen_geom(rng, rng.choice(KINDS[2:]))
        g["height_mm"] = max(g["height_mm"], 2.5 * g["thickness_mm"] + 0.05)
        g["width_mm"] = rng.uniform(0.05, 2)
        return g

    def two_z0(g):
        se = {k: v for k, v in g.items() if k != "spacing_mm"} | {"kind": g["kind"][5:]}
        return 2 * C.impedance(**se)

    P.bounded(lambda g: C.impedance(**g), gen, lo=lambda g: 0.0, hi=two_z0, seeds=range(200))


def test_resistance_delay_and_vias_by_hand():
    """Catches: copper's temperature coefficient off or applied from the wrong temperature, a via barrel counted
    as a solid rod, a delay not in ps/mm, power as I R, too few vias in parallel."""
    assert _rel(C.resistance_ohm(10, 10, C.OZ_MM, 120) / C.resistance_ohm(10, 10, C.OZ_MM, 20), 1.393, 1e-6)
    barrel = math.pi * 0.275 * 0.025                         # mean circumference x plating: 0.3 mm hole, 25 um
    assert _rel(C.via_barrel_area_mm2(0.3, 0.025), barrel, 1e-9)
    assert _rel(C.via_resistance_ohm(0.3, 1.6, 0.025), 1.724e-8 * 1.6e-3 / (barrel * 1e-6), 1e-9)  # 1.28 mohm
    assert _rel(C.via_resistance_ohm(0.3, 1.6, 0.025, 120) / C.via_resistance_ohm(0.3, 1.6, 0.025), 1.393, 1e-6)
    assert _rel(C.via_current_a(0.3, 0.025, 10), C.trace_current_a(barrel / C.OZ_MM, 10, 1, "external"), 1e-9)

    air = 1e3 / 299.792458                                   # ps/mm at the speed of light: 3.336
    assert _rel(C.stripline(0.2, 0.5, 4.0)["delay_ps_per_mm"], 2 * air, 1e-9)
    assert _rel(C.microstrip(0.3, 0.2, 1.0, 0)["delay_ps_per_mm"], air, 1e-9)
    m = C.microstrip(0.3, 0.2, 4.5, 0.035, "ipc2141")
    assert _rel(m["er_eff"], 0.475 * 4.5 + 0.67, 1e-9) and _rel(m["delay_ps_per_mm"], air * math.sqrt(2.8075), 1e-9)

    r = C.calc_trace_resistance(0.25, 100, current_a=2)      # 400 squares of 0.497 mohm, 5 K above 20 C
    ohm = 400 * 1.724e-8 / 34.7e-6 * (1 + 0.00393 * 5)
    assert _rel(r["resistance_ohm"], ohm, 1e-3) and _rel(r["voltage_drop_v"], 2 * ohm, 1e-3), r
    assert _rel(r["power_w"], 4 * ohm, 1e-3) and _rel(r["max_current_a"], C.trace_current_a(0.25), 1e-3), r
    w = C.calc_trace_width(2, length_mm=100)                 # at 25 C ambient + 10 K rise
    ohm = 1.724e-8 * (1 + 0.00393 * 15) * 0.1 / (w["width_mm"] * 1e-3 * 34.7e-6)
    assert _rel(w["resistance_ohm"], ohm, 1e-3) and _rel(w["power_w"], 4 * ohm, 1e-3), w
    assert _rel(w["voltage_drop_v"], 2 * ohm, 1e-3) and "resistance_ohm" not in C.calc_trace_width(2), w

    one = C.via_current_a(0.3)
    for amps, n in ((0, 1), (one * 0.99, 1), (one * 1.01, 2), (one * 2.5, 3)):
        v = C.calc_via(current_a=amps)
        assert v["vias_needed"] == n and _rel(v["voltage_drop_v"], amps * C.via_resistance_ohm(0.3), 1e-3), (amps, v)


def test_copper_thickness_lowers_z0_as_other_formulas_say():
    """Against formulas the code doesn't use: Cohn's (1954) stripline with fringing, good for wide strips, and
    Bahl and Garg's widening of a microstrip, dw = 1.25 t / pi (1 + ln(2 h / t)), for a strip in air. Catches: a thickness
    correction with a wrong sign or term, which every zero-thickness reference above lets through."""
    def cohn(w, b, er, t):
        m = 1 / (1 - t / b)
        fringe = (2 * m * math.log(m + 1) - (m - 1) * math.log(m * m - 1)) / math.pi
        return 94.15 / math.sqrt(er) / (m * w / b + fringe)

    def widened(w, h, er, t):
        return C.microstrip(w + 1.25 * t / math.pi * (1 + math.log(2 * h / t)), h, er, 0)["z0_ohm"]

    for er in (1.0, 2.2, 4.5):
        for t in (0.0175, 0.035, 0.07):
            for w in (0.4, 0.8, 2.0):
                z, flat = C.stripline(w, 0.5, er, t)["z0_ohm"], C.stripline(w, 0.5, er, 0)["z0_ohm"]
                assert z < flat and _rel(z, cohn(w, 0.5, er, t), 0.015), ("stripline", w, er, t, z, cohn(w, 0.5, er, t))
                # the sides of a thick strip are in air, so a dielectric makes it widen less than the formula for air
                z, flat, wide = C.microstrip(w, 0.2, er, t)["z0_ohm"], C.microstrip(w, 0.2, er, 0)["z0_ohm"], widened(w, 0.2, er, t)
                assert _rel(z, wide, 0.005) if er == 1 else (wide + 0.05 * (flat - wide) < z < flat), \
                    ("microstrip", w, er, t, z, wide, flat)


def test_pair_coupling_by_hand():
    """The rough method by its own published formula, Zdiff = 2 Z0 (1 - k exp(-d gap / h)), and the default one for
    strips without thickness by Cohn's exact odd mode (1955): 60 pi / sqrt(er) K(k') / K(k), k = tanh(pi w / 2b) /
    tanh(pi (w + gap) / 2b), with K from the arithmetic-geometric mean. Catches: the gap measured against the wrong
    length, a coupling factor or decay off, Zodd not half of Zdiff, one track's impedance doubled for a pair's."""
    def agm(a, b):
        for _ in range(40):
            a, b = (a + b) / 2, math.sqrt(a * b)
        return a

    for kind, h, k, d in (("microstrip", 0.2, 0.48, 0.96), ("stripline", 0.5, 0.347, 2.9)):
        for gap in (0.25, 0.5):
            r = C.calc_impedance(0.2, f"diff_{kind}", h, 4.2, 0.035, gap, method="ipc2141")
            assert _rel(r["zdiff_ohm"], 2 * r["z0_ohm"] * (1 - k * math.exp(-d * gap / h)), 1e-3), (kind, gap, r)
            assert _rel(r["zodd_ohm"], r["zdiff_ohm"] / 2, 1e-3) and r["spacing_mm"] == gap, r
    for w, gap, b, er in ((0.2, 0.05, 0.5, 4.2), (0.2, 0.2, 0.5, 4.2), (0.4, 0.1, 0.5, 2.2), (0.1, 0.5, 0.5, 4.5)):
        kc = math.tanh(math.pi * w / 2 / b) / math.tanh(math.pi * (w + gap) / 2 / b)
        exact = 60 * math.pi / math.sqrt(er) * agm(1, math.sqrt(1 - kc * kc)) / agm(1, kc)      # K(k) = pi / 2 agm(1, k')
        r = C.calc_impedance(w, "diff_stripline", b, er, 0, gap)
        assert _rel(r["zdiff_ohm"], exact, 0.015) and _rel(r["zodd_ohm"], r["zdiff_ohm"] / 2, 1e-3), (w, gap, r, exact)


def test_layer_geometry_from_a_stackup_worked_by_hand(work):
    """A 4-layer stack with a different height, er and copper on every layer. An inner track is two capacitors
    side by side, one to each plane, so er is weighted by 1 / height. Catches: the outer layers measured to the
    wrong side, an inner layer's own copper left out, er averaged without the heights, the farther plane taken for
    the nearer, solder mask counted."""
    b = work / "stack.kicad_pcb"
    b.write_text('''(kicad_pcb (setup (stackup
        (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01) (epsilon_r 3.3))
        (layer "F.Cu" (type "copper") (thickness 0.05))
        (layer "dielectric 1" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 4.0) (loss_tangent 0.02))
        (layer "In1.Cu" (type "copper") (thickness 0.02))
        (layer "dielectric 2" (type "core") (thickness 1.2) (material "FR4") (epsilon_r 4.6))
        (layer "In2.Cu" (type "copper") (thickness 0.03))
        (layer "dielectric 3" (type "prepreg") (thickness 0.3) (epsilon_r 3.5))
        (layer "B.Cu" (type "copper") (thickness 0.07)))))''', encoding="utf-8")
    want = {"F.Cu": ("microstrip", 0.1, 4.0, 0.05), "B.Cu": ("microstrip", 0.3, 3.5, 0.07),
            "in1.cu": ("stripline", 0.1 + 0.02 + 1.2, (4.0 / 0.1 + 4.6 / 1.2) / (1 / 0.1 + 1 / 1.2), 0.02),
            "In2.Cu": ("stripline", 1.2 + 0.03 + 0.3, (4.6 / 1.2 + 3.5 / 0.3) / (1 / 1.2 + 1 / 0.3), 0.03)}
    nearer = {"in1.cu": 0.1, "In2.Cu": 0.3}      # the plane next to each inner layer
    for layer, (kind, h, er, t) in want.items():
        g = C.layer_geometry(str(b), layer)
        assert g["kind"] == kind and all(_rel(g[k], v, 1e-9) for k, v in
                                         (("height_mm", h), ("er", er), ("thickness_mm", t))), (layer, g)
        r = C.calc_impedance(0.2, board_path=str(b), layer=layer)
        off = {"to_plane_mm": nearer[layer]} if layer in nearer else {}
        assert _rel(r["z0_ohm"], getattr(C, kind)(0.2, h, er, t, **off)["z0_ohm"], 1e-3), (layer, r)
    assert C.calc_impedance(0.2, board_path=str(b), er=2.0)["er"] == 2.0, "an er given by hand is used"


def test_impedance_from_board_stackup(board):
    """A default 1.6 mm two-layer board: F.Cu is microstrip over 1.53 mm of er 4.5."""
    r = C.calc_impedance(0.3, board_path=board, layer="F.Cu")
    assert r["kind"] == "microstrip" and _rel(r["height_mm"], 1.53, 0.01) and r["er"] == 4.5, r
    w = C.calc_width_for_impedance(50, board_path=board, layer="B.Cu")
    assert _rel(w["impedance_ohm"], 50, 1e-3) and 2.5 < w["width_mm"] < 3.5, w
    d = C.calc_impedance(0.2, kind="diff_microstrip", spacing_mm=0.2, board_path=board, layer="F.Cu")
    assert d["kind"] == "diff_microstrip" and d["zdiff_ohm"] < 2 * d["z0_ohm"], d


# ----------------------------------------------------------------------------- hostile input
_BAD = [0, -1, float("nan"), float("inf"), -float("inf"), 1e300, True, None, "1", [], 1e-300]


def _gen_hostile(rng):
    tool = rng.choice(["width", "res", "via", "imp", "inv"])
    v = lambda: rng.choice(_BAD + [rng.uniform(0.01, 5)] * 4)  # noqa: E731
    if tool == "width":
        return (C.calc_trace_width, dict(current_a=v(), temp_rise_c=v(), copper_oz=v(),
                                         layer=rng.choice(["external", "internal", "x", None, 3]),
                                         length_mm=rng.choice([None, v()])))
    if tool == "res":
        return (C.calc_trace_resistance, dict(width_mm=v(), length_mm=v(), copper_oz=v(), current_a=v(),
                                              temp_c=v()))
    if tool == "via":
        return (C.calc_via, dict(drill_mm=v(), length_mm=v(), plating_mm=v(), temp_rise_c=v(), current_a=v()))
    kw = dict(kind=rng.choice(KINDS + ["coax", "", None]), height_mm=v(), er=v(), thickness_mm=v(),
              spacing_mm=rng.choice([None, v()]), method=rng.choice(["wadell", "ipc2141", "x"]),
              board_path=rng.choice([None, None, "nope.kicad_pcb"]), layer=rng.choice([None, "F.Cu", "In9.Cu"]))
    if tool == "imp":
        return (C.calc_impedance, dict(width_mm=v(), **kw))
    return (C.calc_width_for_impedance, dict(target_ohm=v(), **kw))


def test_hostile_input_never_crashes():
    def f(case):
        fn, kw = case
        out = fn(**kw)
        for k, val in out.items():  # an answer, when there is one, is finite
            assert not isinstance(val, float) or math.isfinite(val), f"{k} = {val}"
        return out

    P.never_crashes(f, _gen_hostile, allowed=ALLOWED, seeds=range(600))
