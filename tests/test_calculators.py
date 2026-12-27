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
from kicad_mcp.calc import calculators as C
from kicad_mcp.calc import line_field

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

    P.bounded(lambda g: C.impedance(**g), gen, lo=lambda g: 0.0, hi=lambda g: two_z0(g) * (1 + 1e-9), seeds=range(200))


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


# ----------------------------------------------------------------------------- where a formula ends

def test_a_strip_with_next_to_no_thickness_is_a_flat_one():
    """Found by the random cases above at seed 5374. Catches: a thickness so small that its square is 0 ending in a division by it."""
    for kind in KINDS:
        g = {"kind": kind, "width_mm": 0.2, "height_mm": 0.3, "er": 4.5, **({"spacing_mm": 0.2} if kind.startswith("diff") else {})}
        for t in (1e-300, 1e-160, 1e-12):
            assert _rel(C.impedance(thickness_mm=t, **g), C.impedance(thickness_mm=0, **g), 1e-9), (kind, t)


def test_an_impedance_is_near_the_field_solution_or_says_that_it_is_out_of_range():
    """Random tracks from far too narrow to far too wide, both methods, against line_field.py's solution of the field. Catches: ipc2141
    given at w/h 3 (30 ohm for 36) without a word; and a warning for shapes the formula gets right."""
    def gen(rng):
        h, t = 10 ** rng.uniform(-1.3, 0), rng.choice([0.0, 0.0175, 0.035, 0.07])
        return {"kind": rng.choice(["microstrip", "stripline"]), "width_mm": max(h * 10 ** rng.uniform(-1.5, 1.3), 0.01), "height_mm": h + 2 * t,
                "er": rng.choice([1.0, 3.5, 4.5, 6.0]), "thickness_mm": t, "method": rng.choice(["wadell", "ipc2141"])}

    def holds(g, got):
        if got is None or "out_of_range" in got:
            return
        w, h, er, t = g["width_mm"], g["height_mm"], g["er"], g["thickness_mm"]
        near = (h - t) / 2
        field = line_field.impedance(w, h, er, t) if g["kind"] == "microstrip" else line_field.impedance(w, near, er, t, near)
        assert _rel(got["z0_ohm"], field, 0.015 if g["method"] == "wadell" else 0.2), (got["z0_ohm"], field)

    def f(g):
        try:
            return C.calc_impedance(**g)
        except ValueError as e:         # ipc2141 where its logarithm ends
            assert g["method"] == "ipc2141", e
            return None
    P.postcondition(f, gen, holds, seeds=range(60))
    assert "0.1 to 2" in C.calc_impedance(0.6, height_mm=0.2, method="ipc2141")["out_of_range"]
    assert "thicker" in C.calc_impedance(0.02, height_mm=0.2, thickness_mm=0.035)["out_of_range"]
    assert "out_of_range" not in C.calc_impedance(0.3, height_mm=0.2) and "out_of_range" not in C.calc_width_for_impedance(50, height_mm=0.2)
