"""The remaining pcb_calculator panels (regulator divider, RF attenuators, E-series, colour code,
IPC-2221B electrical spacing, fusing current, cable size, wavelength, galvanic corrosion, IPC-6012
board classes) agree with published values, invert exactly, move the way physics says, and refuse
hostile input with a ValueError.

Pure functions, so many seeds. Every reference value below comes from a textbook, a datasheet or
a published table row, not from the module itself.
"""
from __future__ import annotations

import math

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import calculators_more as M


def _rel(a, b, tol):
    return abs(a - b) <= tol * abs(b)


# ----------------------------------------------------------------------------- published values
E96_PUBLISHED = [  # IEC 60063 E96, as printed in every resistor catalogue
    100, 102, 105, 107, 110, 113, 115, 118, 121, 124, 127, 130, 133, 137, 140, 143, 147, 150, 154, 158,
    162, 165, 169, 174, 178, 182, 187, 191, 196, 200, 205, 210, 215, 221, 226, 232, 237, 243, 249, 255,
    261, 267, 274, 280, 287, 294, 301, 309, 316, 324, 332, 340, 348, 357, 365, 374, 383, 392, 402, 412,
    422, 432, 442, 453, 464, 475, 487, 499, 511, 523, 536, 549, 562, 576, 590, 604, 619, 634, 649, 665,
    681, 698, 715, 732, 750, 768, 787, 806, 825, 845, 866, 887, 909, 931, 953, 976]
E24_PUBLISHED = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1,
                 5.6, 6.2, 6.8, 7.5, 8.2, 9.1]
E12_PUBLISHED = [1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2]

REFERENCE = [
    # (name, function, expected, relative tolerance)
    ("LM317 datasheet: Vout = 1.25 (1 + R2/R1); R1 240, R2 720 -> 5.0 V (Iadj ignored)",
     lambda: M.regulator(1.25, r1=240, r2=720, iadj=0)["vout"], 5.0, 1e-9),
    ("LM317 with Iadj 50 uA adds Iadj*R2: 5.0 + 50e-6*720",
     lambda: M.regulator(1.25, r1=240, r2=720, iadj=50e-6)["vout"], 5.036, 1e-9),
    ("LDO FB 0.8 V, R1 (FB-GND) 10k, Vout 3.3 V needs R2 31.25k",
     lambda: M.regulator(0.8, r1=10e3, vout=3.3)["r2"], 31250, 1e-9),
    ("Pi pad 10 dB 50 ohm shunt = 96.25 ohm (RF Cafe / Vizmuller table)",
     lambda: M.attenuator("pi", 10, 50)["r_shunt_in"], 96.25, 2e-3),
    ("Pi pad 10 dB 50 ohm series = 71.15 ohm",
     lambda: M.attenuator("pi", 10, 50)["r_series"], 71.15, 2e-3),
    ("Tee pad 10 dB 50 ohm series arm = 25.97 ohm",
     lambda: M.attenuator("tee", 10, 50)["r_series_in"], 25.97, 2e-3),
    ("Tee pad 10 dB 50 ohm shunt = 35.14 ohm",
     lambda: M.attenuator("tee", 10, 50)["r_shunt"], 35.14, 2e-3),
    ("Bridged tee 10 dB 50 ohm bridge = 108.11 ohm",
     lambda: M.attenuator("bridged_tee", 10, 50)["r_bridge"], 108.11, 2e-3),
    ("Bridged tee 10 dB 50 ohm shunt = 23.12 ohm",
     lambda: M.attenuator("bridged_tee", 10, 50)["r_shunt"], 23.12, 2e-3),
    ("Resistive splitter 50 ohm: each arm Z0/3 = 16.67 ohm",
     lambda: M.attenuator("splitter", 6, 50)["r_arm"], 50 / 3, 1e-9),
    ("IPC-2221B Table 6-1: B2 at 100 V = 0.6 mm", lambda: M.electrical_spacing_mm(100, "B2"), 0.6, 1e-9),
    ("IPC-2221B: B1 at 15 V = 0.05 mm", lambda: M.electrical_spacing_mm(15, "B1"), 0.05, 1e-9),
    ("IPC-2221B: B2 at 151 V jumps to 1.25 mm", lambda: M.electrical_spacing_mm(151, "B2"), 1.25, 1e-9),
    ("IPC-2221B: B3 at 300 V = 12.5 mm", lambda: M.electrical_spacing_mm(300, "B3"), 12.5, 1e-9),
    ("IPC-2221B: A6 at 50 V = 0.4 mm", lambda: M.electrical_spacing_mm(50, "A6"), 0.4, 1e-9),
    ("IPC-2221B: B4 at 500 V = 0.8 mm", lambda: M.electrical_spacing_mm(500, "B4"), 0.8, 1e-9),
    ("IPC-2221B >500 V: B2 at 600 V = 2.5 + 100 * 0.005 = 3.0 mm",
     lambda: M.electrical_spacing_mm(600, "B2"), 3.0, 1e-9),
    ("Preece: AWG 10 copper fuses at 333 A (Wikipedia AWG table)",
     lambda: M.preece_current_a(M.awg_diameter_mm(10), "copper"), 333, 0.02),
    ("Onderdonk: AWG 10 copper, 1 s, fuses at ~1.5 kA (Wikipedia AWG table)",
     lambda: M.onderdonk_current_a(M.awg_area_mm2(10), 1.0, 25), 1500, 0.04),
    ("AWG 10 diameter 2.588 mm (ASTM B258)", lambda: M.awg_diameter_mm(10), 2.588, 1e-3),
    ("AWG 36 diameter is 0.005 in = 0.127 mm by definition", lambda: M.awg_diameter_mm(36), 0.127, 1e-9),
    ("AWG 0000 diameter is 0.46 in = 11.684 mm by definition", lambda: M.awg_diameter_mm("0000"), 11.684, 1e-6),
    ("AWG 10 copper 3.277 mohm/m at 20 C",
     lambda: M.wire_resistance_ohm_per_m(M.awg_area_mm2(10), 20, "copper") * 1e3, 3.277, 3e-3),
    ("AWG 24 copper 84.22 mohm/m at 20 C",
     lambda: M.wire_resistance_ohm_per_m(M.awg_area_mm2(24), 20, "copper") * 1e3, 84.22, 3e-3),
    ("1 GHz in vacuum: 299.79 mm", lambda: M.wavelength(1e9)["wavelength_m"] * 1e3, 299.792458, 1e-9),
    ("1 GHz in er 4: half the vacuum wavelength", lambda: M.wavelength(1e9, er=4)["wavelength_m"] * 1e3,
     149.896229, 1e-9),
    ("Speed in er 2.25 (PTFE-ish): c / 1.5", lambda: M.wavelength(1e6, er=2.25)["speed_m_s"], 299792458 / 1.5, 1e-9),
    ("MIL-STD-889 anodic index: gold vs aluminium (non-2000) = 0.90 V",
     lambda: M.galvanic("gold", "aluminium")["difference_v"], 0.90, 1e-9),
    ("Anodic index copper vs tin-lead solder = 0.30 V",
     lambda: M.galvanic("copper", "tin_lead_solder")["difference_v"], 0.30, 1e-9),
    ("IPC-6012 class 3 through-hole plating average 25 um",
     lambda: M.BOARD_CLASSES["hole_plating_avg_um"][3], 25, 0),
    ("IPC-6012 class 2 through-hole plating average 20 um",
     lambda: M.BOARD_CLASSES["hole_plating_avg_um"][2], 20, 0),
    ("IPC-6012 class 3 external annular ring 50 um",
     lambda: M.BOARD_CLASSES["external_annular_ring_min_um"][3], 50, 0),
]


def test_matches_published_values():
    """Catches a wrong formula, a swapped R1/R2, a mis-typed table cell, a wrong AWG exponent or a
    wrong unit (circular mils vs mm^2) against the published number."""
    def gen(rng):
        return rng.randrange(len(REFERENCE))

    def within(got, i):
        name, _, want, tol = REFERENCE[i]
        assert abs(got - want) <= tol * abs(want) + 1e-12, f"{name}: got {got}, want {want}"
        return True

    P.matches_reference(lambda i: REFERENCE[i][1](), lambda i: i, gen, eq=within, seeds=range(200))


# ----------------------------------------------------------------------------- E-series
def test_e_series_tables_match_iec60063():
    """Catches a computed series that misses IEC 60063's hand-picked exceptions (E24 2.7/3.0/.../8.2,
    E192 9.20) or a wrong length."""
    assert M.e_series("E12") == E12_PUBLISHED
    assert M.e_series("E24") == E24_PUBLISHED
    assert M.e_series("E3") == [1.0, 2.2, 4.7]
    assert M.e_series("E6") == [1.0, 1.5, 2.2, 3.3, 4.7, 6.8]
    assert [round(v * 100) for v in M.e_series("E96")] == E96_PUBLISHED
    assert [round(v * 100) for v in M.e_series("E48")] == E96_PUBLISHED[::2]
    e192 = M.e_series("E192")
    assert len(e192) == 192 and e192[::2] == M.e_series("E96") and 9.20 in e192 and 9.19 not in e192
    for name in ("E3", "E6", "E12", "E24", "E48", "E96", "E192"):
        assert len(M.e_series(name)) == int(name[1:])


def _gen_target(rng):
    return {"target": 10 ** rng.uniform(0.3, 6.5), "series": rng.choice(["E3", "E6", "E12", "E24", "E48", "E96", "E192"])}


def test_nearest_is_really_nearest():
    """Catches a nearest-value search that rounds the wrong way at a decade edge (9.6k -> 10k) or
    returns a value not in the series."""
    def holds(case, out):
        vals = M.e_values(case["series"], 0.1, 1e8)
        assert any(_rel(out["value"], v, 1e-9) for v in vals), "not a member of the series"
        best = min(vals, key=lambda v: abs(math.log(v / case["target"])))
        assert _rel(out["value"], best, 1e-9), f"{best} is closer"

    P.postcondition(lambda c: M.nearest_e(c["target"], c["series"]), _gen_target, holds, seeds=range(150))


def test_pairs_match_brute_force():
    """Catches a combo whose reported value is not a+b (series) or a*b/(a+b) (parallel), a member
    outside the series, or a bisection search that misses the best pair an exhaustive search
    over every pair in the same range finds."""
    def gen(rng):
        t = 10 ** rng.uniform(0.5, 6)
        return {"target": t, "series": rng.choice(["E3", "E6", "E12", "E24"]), "mode": rng.choice(["series", "parallel"]),
                "lo": t / 100, "hi": t * 100}

    def brute(c):
        vals = M.e_values(c["series"], c["lo"], c["hi"])
        combos = [a + b if c["mode"] == "series" else a * b / (a + b) for a in vals for b in vals]
        return min(abs(v - c["target"]) for v in combos)

    def f(c):
        r = M.best_pair(c["target"], c["series"], c["mode"], c["lo"], c["hi"])
        vals = M.e_values(c["series"], c["lo"], c["hi"])
        a, b = r["r1"], r["r2"]
        assert any(_rel(a, v, 1e-9) for v in vals) and any(_rel(b, v, 1e-9) for v in vals), "not series members"
        got = a + b if c["mode"] == "series" else a * b / (a + b)
        assert _rel(r["value"], got, 1e-9), "reported value is not the combination"
        return abs(r["value"] - c["target"])

    P.matches_reference(f, brute, gen, eq=lambda a, b: a <= b * (1 + 1e-9) + 1e-12, seeds=range(80))


def test_known_exact_pairs():
    """Catches a pair search that misses an exact answer: 4.7k + 300 = 5k, 10k || 10k = 5k (E24)."""
    s = M.best_pair(5000, "E24", "series")
    p = M.best_pair(5000, "E24", "parallel")
    assert abs(s["value"] - 5000) < 1e-6 and abs(p["value"] - 5000) < 1e-6, (s, p)


# ----------------------------------------------------------------------------- colour code
COLOUR_REF = [
    (["brown", "black", "red", "gold"], 1000, 5, None),
    (["yellow", "violet", "orange", "silver"], 47000, 10, None),
    (["yellow", "violet", "gold", "gold"], 4.7, 5, None),
    (["brown", "black", "black", "brown", "brown"], 1000, 1, None),
    (["orange", "orange", "black", "black", "brown", "brown"], 330, 1, 100),
    (["red", "red", "black"], 22, 20, None),  # 3-band: no tolerance band = 20 %
]


def test_colour_code_published_examples():
    """Catches a digit/multiplier table off by one colour, gold/silver as digits, or a tolerance
    swapped between brown and red."""
    for bands, value, tol, tc in COLOUR_REF:
        r = M.color_to_value(bands)
        assert _rel(r["value_ohm"], value, 1e-12) and r["tolerance_pct"] == tol and r.get("tempco_ppm") == tc, (bands, r)


def _gen_colour(rng):
    n = rng.choice([4, 5, 6])
    digits = 2 if n == 4 else 3
    mant = rng.randrange(10 ** (digits - 1), 10 ** digits)
    exp = rng.randrange(-2, 7)
    tol = rng.choice([1, 2, 0.5, 0.25, 0.1, 5, 10] if n > 4 else [1, 2, 5, 10, 0.5])
    return {"value": mant * 10.0 ** exp, "n": n, "tol": tol, "tc": rng.choice([100, 50, 15, 25]) if n == 6 else None}


def test_colour_code_round_trip():
    """Catches value_to_colors and color_to_value disagreeing (exponent off by one for 5-band, a
    float mantissa 4.699999 printed as 4.6)."""
    P.round_trip(lambda c: M.value_to_colors(c["value"], c["n"], c["tol"], c["tc"]),
                 lambda bands: M.color_to_value(bands), _gen_colour,
                 eq=lambda back, c: _rel(back["value_ohm"], c["value"], 1e-9) and back["tolerance_pct"] == c["tol"]
                 and back.get("tempco_ppm") == c["tc"], seeds=range(200))


# ----------------------------------------------------------------------------- round trips
def test_regulator_inverse_round_trip():
    """Catches a solve-for-R2 or solve-for-R1 algebra slip (forgetting Iadj*R2 on one side)."""
    def gen(rng):
        return {"vref": rng.choice([0.6, 0.8, 1.21, 1.25, 2.495]), "r1": 10 ** rng.uniform(2, 5),
                "r2": 10 ** rng.uniform(2, 5.5), "iadj": rng.choice([0, 2e-6, 50e-6, 100e-6])}

    def check(c):
        v = M.regulator(c["vref"], r1=c["r1"], r2=c["r2"], iadj=c["iadj"])["vout"]
        r2 = M.regulator(c["vref"], r1=c["r1"], vout=v, iadj=c["iadj"])["r2"]
        r1 = M.regulator(c["vref"], r2=c["r2"], vout=v, iadj=c["iadj"])["r1"]
        assert _rel(r2, c["r2"], 1e-9) and _rel(r1, c["r1"], 1e-9), (r1, r2)

    P.for_all(gen, check, seeds=range(150))


def test_regulator_tool_e_series_error_is_honest():
    """Catches the tool reporting an E-series pick whose recomputed Vout or error % does not match
    the formula, or a pick outside the series."""
    def gen(rng):
        return {"vout": rng.uniform(1.5, 30), "series": rng.choice(["E12", "E24", "E96"])}

    def holds(c, out):
        r2e = out["r2_e"]
        assert any(_rel(r2e, v, 1e-9) for v in M.e_values(c["series"], 0.1, 1e8))
        v = 1.25 * (1 + r2e / out["r1"]) + 50e-6 * r2e
        assert _rel(out["vout_e"], v, 1e-3) and abs(out["error_pct"] - (v - c["vout"]) / c["vout"] * 100) < 0.01

    P.postcondition(lambda c: M.calc_regulator(vout=c["vout"], regulator="lm317", series=c["series"]), gen, holds,
                    seeds=range(60))


def test_awg_round_trip():
    """Catches diameter_to_awg not inverting awg_diameter_mm (wrong log base, 0000 as -3 lost)."""
    def gen(rng):
        return rng.randrange(-3, 41)
    P.round_trip(M.awg_diameter_mm, lambda d: M.diameter_to_awg(d), gen,
                 eq=lambda back, n: abs(back - n) < 1e-9, seeds=range(100))


def test_wavelength_round_trip():
    """Catches frequency_for_wavelength forgetting the sqrt(er*mur) the forward path applies."""
    def gen(rng):
        return {"f": 10 ** rng.uniform(3, 11), "er": rng.uniform(1, 12), "mur": rng.uniform(1, 4)}
    P.round_trip(lambda c: M.wavelength(c["f"], c["er"], c["mur"])["wavelength_m"],
                 lambda lam: lam, gen,
                 eq=lambda lam, c: _rel(M.frequency_for_wavelength(lam, c["er"], c["mur"]), c["f"], 1e-9),
                 seeds=range(100))


# ----------------------------------------------------------------------------- attenuator physics
def _network(kind, r, zin, zout):
    """Input impedance and power loss (dB) of the pad terminated in zout, by circuit analysis."""
    if kind == "pi":
        zl = 1 / (1 / r["r_shunt_out"] + 1 / zout)
        z = 1 / (1 / r["r_shunt_in"] + 1 / (r["r_series"] + zl))
        vo = zl / (r["r_series"] + zl)
    elif kind == "tee":
        zr = r["r_series_out"] + zout
        zp = 1 / (1 / r["r_shunt"] + 1 / zr)
        z = r["r_series_in"] + zp
        vo = zp / z * zout / zr
    elif kind == "bridged_tee":
        a, rb, rs = zin, r["r_bridge"], r["r_shunt"]
        # KCL at mid (m) and out (o), vin = 1
        # m(2/a + 1/rs) - o/a = 1/a ;  -m/a + o(1/rb + 2/a) = 1/rb
        a11, a12, b1 = 2 / a + 1 / rs, -1 / a, 1 / a
        a21, a22, b2 = -1 / a, 1 / rb + 2 / a, 1 / rb
        det = a11 * a22 - a12 * a21
        m, vo = (b1 * a22 - a12 * b2) / det, (a11 * b2 - a21 * b1) / det
        z = 1 / ((1 - m) / a + (1 - vo) / rb)
    else:  # splitter: star of three arms, two outputs loaded
        R = r["r_arm"]
        zb = (R + zout) / 2
        z = R + zb
        vo = zb / z * zout / (R + zout)
    loss = 10 * math.log10((1 / z) / (vo ** 2 / zout))
    return z, loss


def test_attenuator_matches_circuit_analysis():
    """Catches a pad that does not present Zin when loaded with Zout, or whose real loss is not the
    asked dB (e.g. power vs voltage ratio mixed up, R1/R3 swapped for unequal impedances)."""
    def gen(rng):
        kind = rng.choice(["pi", "tee", "bridged_tee", "splitter"])
        z0 = rng.choice([50, 75, 600, 100])
        zin = zout = z0
        if kind in ("pi", "tee") and rng.random() < 0.4:
            zout = z0 * rng.uniform(0.5, 2)
        db = rng.uniform(3, 40) if kind != "splitter" else 6
        L = 10 ** (db / 10)
        r = max(zin, zout) / min(zin, zout)
        if L < (2 * r - 1 + 2 * math.sqrt(r * (r - 1))) * 1.01:  # at or below the minimum-loss pad
            return P.SKIP
        return {"kind": kind, "db": db, "zin": zin, "zout": zout}

    def check(c):
        r = M.attenuator(c["kind"], c["db"], c["zin"], zout=c["zout"])
        assert all(v > 0 for k, v in r.items() if k.startswith("r_")), r
        z, loss = _network(c["kind"], r, c["zin"], c["zout"])
        want = 20 * math.log10(2) if c["kind"] == "splitter" else c["db"]
        assert _rel(z, c["zin"], 1e-9), f"Zin {z}"
        assert abs(loss - want) < 1e-6, f"loss {loss}"

    P.for_all(check=check, cases=gen, seeds=range(200), min_cases=100)


def test_attenuator_below_minimum_loss_refused():
    """Catches negative resistors returned for a mismatched pad asked for less than its minimum
    loss (50 -> 100 ohm cannot be matched with 3 dB)."""
    try:
        M.attenuator("pi", 3, 50, zout=100)
    except ValueError:
        return
    raise AssertionError("3 dB 50->100 ohm pi pad accepted")


def test_minimum_loss_pad_and_splitter_published_values():
    """The 75 to 50 ohm minimum-loss pad: 5.72 dB, 43.3 ohm in series and 86.6 ohm across; a resistive splitter
    loses 6.02 dB. Catches: a limit off by a few tenths of a dB, either way round."""
    for zin, zout in ((75, 50), (50, 75)):
        for kind in ("pi", "tee"):
            try:
                M.attenuator(kind, 5.71, zin, zout)
            except ValueError as e:
                assert "5.719 dB" in str(e), e
            else:
                raise AssertionError(f"5.71 dB {zin}->{zout} ohm {kind} pad accepted")
    pad = M.attenuator("tee", 5.7195, 75, 50)
    assert abs(pad["r_series_in"] - 43.3) < 0.05 and abs(pad["r_shunt"] - 86.6) < 0.05 and 0 <= pad["r_series_out"] < 0.05, pad
    split = M.attenuator("splitter", 0, 50)
    assert abs(split["r_arm"] - 16.667) < 1e-3 and abs(split["attenuation_db"] - 6.0206) < 1e-4, split


# ----------------------------------------------------------------------------- monotonic physics
CONDITIONS = ["B1", "B2", "B3", "B4", "A5", "A6", "A7"]


def test_spacing_never_shrinks_with_voltage():
    """Catches a bracket lookup that picks the wrong row (15.5 V given the 0-15 V value after a
    larger one), or a >500 V rule that jumps down at 500 V."""
    def gen(rng):
        a = rng.uniform(0, 2000) if rng.random() < .7 else rng.choice([15, 30, 50, 100, 150, 170, 250, 300, 500])
        return (a, a + rng.choice([0, 1e-6, 0.5, rng.uniform(0, 500)])), rng.choice(CONDITIONS)

    def check(case):
        (a, b), cond = case
        assert M.electrical_spacing_mm(a, cond) <= M.electrical_spacing_mm(b, cond), case

    P.for_all(gen, check, seeds=range(300))


def test_fusing_current_monotonic():
    """Catches Onderdonk with time in the numerator (longer pulse fusing at more current) or area
    inverted; and Preece with the exponent sign wrong."""
    def gen(rng):
        return {"area": 10 ** rng.uniform(-3, 2), "t": 10 ** rng.uniform(-3, 2), "k": rng.uniform(1.01, 10),
                "ta": rng.uniform(-40, 100)}

    def check(c):
        i = M.onderdonk_current_a(c["area"], c["t"], c["ta"])
        assert M.onderdonk_current_a(c["area"] * c["k"], c["t"], c["ta"]) > i
        assert M.onderdonk_current_a(c["area"], c["t"] * c["k"], c["ta"]) < i
        assert M.onderdonk_current_a(c["area"], c["t"], c["ta"] + 10) < i, "hotter ambient must fuse sooner"
        d = math.sqrt(4 * c["area"] / math.pi)
        assert M.preece_current_a(d * c["k"]) > M.preece_current_a(d)

    P.for_all(gen, check, seeds=range(150))


def test_fusing_current_and_wire_materials_by_hand():
    """Catches: a constant or a metal's row off, which the order tests above can't see; a temperature
    coefficient taken from another metal or from 0 C."""
    # 1 mm^2 = 1973.5 circular mils; 25 C: log10(1 + 1059.62 / 259) = 0.7068, / 33 = 0.02142, root 0.14635
    assert abs(M.onderdonk_current_a(1, 1) - 1973.5 * 0.14635) < 0.1
    assert abs(M.onderdonk_current_a(1, 4) - 1973.5 * 0.14635 / 2) < 0.1
    # Preece's constants as published for d in mm
    for metal, k in (("copper", 80.0), ("aluminium", 59.2), ("platinum", 40.4), ("german_silver", 40.8),
                     ("platinum_iridium", 40.8), ("iron", 24.6), ("tin", 12.8), ("lead", 10.8)):
        assert abs(M.preece_current_a(1, metal) - k) <= 0.06, (metal, M.preece_current_a(1, metal))
        assert abs(M.preece_current_a(4, metal) / M.preece_current_a(1, metal) - 8) < 1e-9
    # mohm per metre of 1 mm^2 at 20 C, and the rise at 120 C
    for metal, r, per_100k in (("copper", 17.24, 0.393), ("aluminium", 28.26, 0.403), ("silver", 15.9, 0.38), ("gold", 24.4, 0.34)):
        cold, hot = (M.wire_resistance_ohm_per_m(1, t, metal) * 1e3 for t in (20, 120))
        assert abs(cold - r) < 0.005 and abs(hot / cold - 1 - per_100k) < 1e-9, (metal, cold, hot)


def test_cable_resistance_and_ampacity_monotonic():
    """Catches resistance growing with gauge size (AWG direction flipped) or ampacity falling."""
    def gen(rng):
        a = rng.randrange(-3, 40)
        return a, min(40, a + rng.randrange(1, 5))

    def check(pair):
        big, small = pair  # lower AWG number = thicker wire
        rb, rs = M.calc_cable(awg=big), M.calc_cable(awg=small)
        assert rb["resistance_ohm_per_m"] < rs["resistance_ohm_per_m"] and rb["max_current_a"] > rs["max_current_a"]

    P.for_all(gen, check, seeds=range(80))


def test_galvanic_symmetric_and_thresholds():
    """Catches a difference that depends on argument order, an anode picked as the nobler metal, or
    a compatibility limit applied in the wrong direction between harsh and controlled."""
    metals = sorted(M.ANODIC_INDEX_V)

    def gen(rng):
        return rng.choice(metals), rng.choice(metals)

    def check(pair):
        a, b = pair
        x, y = M.galvanic(a, b), M.galvanic(b, a)
        assert x["difference_v"] == y["difference_v"] and x["anode"] == y["anode"]
        assert M.ANODIC_INDEX_V[x["anode"]] >= M.ANODIC_INDEX_V[x["cathode"]]
        ok = [M.galvanic(a, b, env)["compatible"] for env in ("harsh", "normal", "controlled")]
        assert ok == sorted(ok), f"compatible in a harsher environment but not a milder one: {ok}"

    P.for_all(gen, check, seeds=range(150))
    assert not M.galvanic("copper", "tin_lead_solder", "normal")["compatible"]
    assert M.galvanic("copper", "tin_lead_solder", "controlled")["compatible"]
    assert M.galvanic("copper", "tin_lead_solder")["anode"] == "tin_lead_solder"


def test_board_classes_get_stricter():
    """Catches a class column swapped (class 1 demanding more plating than class 3)."""
    t = M.BOARD_CLASSES
    for row in ("hole_plating_avg_um", "hole_plating_min_um", "external_annular_ring_min_um",
                "internal_annular_ring_min_um"):
        assert t[row][1] <= t[row][2] <= t[row][3], row
    for row in ("conductor_width_reduction_max_pct", "spacing_reduction_max_pct", "annular_breakout_max_deg"):
        assert t[row][1] >= t[row][2] >= t[row][3], row
    out = M.calc_board_class(3)
    assert out["class"] == 3 and out["hole_plating_avg_um"] == 25


# ----------------------------------------------------------------------------- hostile input
BAD = [float("nan"), float("inf"), -1.0, 0.0, "abc", None, True, [], 1e300, -1e-9]


def test_hostile_inputs_raise_value_error():
    """Catches a NaN or a negative slipping through to a math domain error, a TypeError leaking
    from a string, or a bogus name (condition 'B9', metal 'kryptonite') answered silently."""
    calls = [
        lambda x: M.calc_regulator(vout=x, regulator="lm317"),
        lambda x: M.calc_regulator(r1_ohm=x, r2_ohm=1000, regulator="lm317"),
        lambda x: M.calc_attenuator("pi", x, 50),
        lambda x: M.calc_attenuator("pi", 10, x),
        lambda x: M.calc_attenuator(x, 10, 50),
        lambda x: M.calc_e_series(x, "E24"),
        lambda x: M.calc_e_series(1000, x),
        lambda x: M.calc_color_code(bands=[x, "black", "red"]),
        lambda x: M.calc_color_code(value_ohm=x),
        lambda x: M.calc_electrical_spacing(x, "B2"),
        lambda x: M.calc_electrical_spacing(100, x),
        lambda x: M.calc_fusing_current(area_mm2=x, time_s=1),
        lambda x: M.calc_fusing_current(area_mm2=0.1, time_s=x),
        lambda x: M.calc_fusing_current(diameter_mm=x, method="preece"),
        lambda x: M.calc_cable(awg=x),
        lambda x: M.calc_cable(diameter_mm=x),
        lambda x: M.calc_cable(area_mm2=1, length_m=x),
        lambda x: M.calc_wavelength(freq_hz=x),
        lambda x: M.calc_wavelength(freq_hz=1e9, er=x),
        lambda x: M.calc_galvanic(x, "gold"),
        lambda x: M.calc_board_class(x),
    ]
    extra_bad = ["B9", "kryptonite", "E7", 99, 4.5, "4/5", "-"]

    def gen(rng):
        return rng.randrange(len(calls)), rng.choice(BAD + extra_bad)

    def f(case):
        i, x = case
        calls[i](x)

    P.never_crashes(f, gen, allowed=(ValueError,), seeds=range(400))
    # those that must refuse, not answer
    for i, x in [(0, float("nan")), (2, -3), (9, "B2"), (10, "B9"), (14, 41), (19, "kryptonite"), (20, 4),
                 (5, 0.0), (6, "E7"), (17, float("inf")), (8, 1.23456)]:
        try:
            calls[i](x)
        except ValueError:
            continue
        raise AssertionError(f"call {i} accepted {x!r}")


def test_tools_answer_terse_dicts():
    """Catches a tool returning a non-dict or a bloated answer (the server is read by agents)."""
    outs = [M.calc_regulator(vout=5), M.calc_attenuator("tee", 6, 75), M.calc_e_series(4990, "E24"),
            M.calc_color_code(value_ohm=4700), M.calc_electrical_spacing(230), M.calc_fusing_current(area_mm2=0.035),
            M.calc_cable(awg=22, length_m=2, current_a=1), M.calc_wavelength(freq_hz=2.4e9, er=4.3),
            M.calc_galvanic("copper", "aluminium"), M.calc_board_class()]
    for o in outs:
        assert isinstance(o, dict) and len(repr(o)) < 1500, o
