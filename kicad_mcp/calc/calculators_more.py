"""The rest of KiCad's PCB Calculator (calculators.py has trace width/resistance, via and impedance):
regulator resistor divider, RF attenuators, E-series values and two-resistor combinations, resistor
colour code, IPC-2221B electrical spacing, fusing current, cable/wire size, wavelength, galvanic
corrosion and IPC-6012 board classes. Pure functions first, MCP tools (calc_*) at the bottom.

Every table and constant is named module data with its source next to it; tool defaults are
documented parameters.
"""
from __future__ import annotations

import bisect
import math

from ..app import mcp

# ============================================================================= shared
C0_M_S = 299_792_458.0  # speed of light in vacuum, m/s (exact, SI)
MU0 = 4e-7 * math.pi  # vacuum permeability, H/m (classical value; CODATA differs by 1e-10)
MIL_MM = 0.0254
CMIL_MM2 = math.pi / 4 * MIL_MM ** 2  # one circular mil in mm^2 (area of a 1 mil diameter circle)
SIG_DIGITS = 5  # significant digits in tool answers


def _num(v, what: str, lo: float | None = 0.0, hi: float = 1e12, lo_inclusive: bool = False) -> float:
    """A finite real number in [lo, hi] (lo exclusive unless lo_inclusive); ValueError otherwise."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v):
        raise ValueError(f"{what} must be finite, got {v!r}")
    if lo is not None and (v < lo or (v == lo and not lo_inclusive)):
        raise ValueError(f"{what} must be {'>=' if lo_inclusive else '>'} {lo:g}, got {v!r}")
    if v > hi:
        raise ValueError(f"{what} must be <= {hi:g}, got {v!r}")
    return v


def _name(v, what: str, table, aliases: dict | None = None) -> str:
    if not isinstance(v, str):
        raise ValueError(f"{what} must be one of {sorted(table)}, got {v!r}")
    k = v.strip().lower().replace(" ", "_").replace("-", "_")
    k = (aliases or {}).get(k, k)
    if k not in table:
        raise ValueError(f"{what} must be one of {sorted(table)}, got {v!r}")
    return k


def _r(v: float, sig: int = SIG_DIGITS) -> float:
    if v == 0 or not math.isfinite(v):
        return v
    return round(v, sig - 1 - int(math.floor(math.log10(abs(v)))))


# ============================================================================= regulator divider
# Vout = Vref * (1 + R2/R1) + Iadj * R2, with R1 the resistor Vref appears across (LM317: OUT-ADJ;
# an LDO's feedback divider: FB-GND) and R2 the other one. One formula covers both layouts.
REGULATORS = {
    # name: reference voltage (V), current out of the ADJ/FB pin into R2 (A), default R1 (ohm), source, and the least load (A, typical and
    # worst) below which the output rises
    "lm317": {"vref": 1.25, "iadj": 50e-6, "r1_default": 240.0, "min_load": (3.5e-3, 10e-3),
              "source": "TI LM317 datasheet (SLVS044): Vref 1.25 V, Iadj 50 uA typ, R1 240 ohm, minimum load 3.5 mA typ, 10 mA max"},
    "lm1117": {"vref": 1.25, "iadj": 60e-6, "r1_default": 120.0, "min_load": (1.7e-3, 5e-3),
               "source": "TI LM1117 datasheet (SNOS412): Vref 1.25 V, Iadj 60 uA typ, minimum load 1.7 mA typ, 5 mA max"},
    "tl431": {"vref": 2.495, "iadj": 2e-6, "r1_default": 10e3,
              "source": "TI TL431 datasheet (SLVS543): Vref 2.495 V, Iref 2 uA typ"},
    "generic": {"vref": None, "iadj": 0.0, "r1_default": 10e3,
                "source": "any adjustable regulator/LDO: give vref from its datasheet"},
}
R_MAX_OHM = 1e9  # largest resistor value accepted anywhere here


def regulator(vref: float, r1: float | None = None, r2: float | None = None, vout: float | None = None,
              iadj: float = 0.0) -> dict:
    """Solve Vout = Vref (1 + R2/R1) + Iadj R2 for whichever of r1, r2, vout is None (exactly one)."""
    vref = _num(vref, "vref", hi=1e4)
    iadj = _num(iadj, "iadj", lo=0, hi=1e-2, lo_inclusive=True)
    if sum(x is None for x in (r1, r2, vout)) != 1:
        raise ValueError("give exactly two of r1, r2, vout")
    if vout is None:
        r1, r2 = _num(r1, "r1", hi=R_MAX_OHM), _num(r2, "r2", hi=R_MAX_OHM)
        return {"r1": r1, "r2": r2, "vout": vref * (1 + r2 / r1) + iadj * r2}
    vout = _num(vout, "vout", hi=1e5)
    if vout <= vref:
        raise ValueError(f"vout must exceed vref {vref:g} V, got {vout:g}")
    if r2 is None:
        r1 = _num(r1, "r1", hi=R_MAX_OHM)
        return {"r1": r1, "r2": (vout - vref) / (vref / r1 + iadj), "vout": vout}
    r2 = _num(r2, "r2", hi=R_MAX_OHM)
    rest = vout - vref - iadj * r2
    if rest <= 0:
        raise ValueError("Iadj*R2 alone already gives more than vout - vref; use a smaller r2")
    return {"r1": vref * r2 / rest, "r2": r2, "vout": vout}


_solve_regulator = regulator  # calc_regulator's `regulator` argument shadows the name


# ============================================================================= attenuators
# Matched resistive pads. L = 10^(dB/10), the power ratio. Pi and tee allow Zin != Zout (minimum
# loss pad, L > Lmin = 2r - 1 + 2 sqrt(r (r - 1)), r = Zbig/Zsmall); formulas as in KiCad's
# pcb_calculator attenuator_classes.cpp and Vizmuller, "RF Design Guide" (1995) sec. 2.
# Bridged tee: arms Z0, bridge Z0 (K - 1), shunt Z0 / (K - 1), K = 10^(dB/20).
# Splitter: three Z0/3 arms in a star; 6.02 dB from the input to each output.
ATTENUATOR_KINDS = ("pi", "tee", "bridged_tee", "splitter")
ATTENUATION_MAX_DB = 200.0
Z_MAX_OHM = 1e6


def attenuator(kind: str, db: float, z0: float = 50.0, zout: float | None = None) -> dict:
    """Resistor values (ohm) for a matched pad of `db` between z0 (input) and zout (default z0)."""
    kind = _name(kind, "kind", ATTENUATOR_KINDS, {"t": "tee", "bridged_t": "bridged_tee", "bridgedtee": "bridged_tee"})
    zin = _num(z0, "z0", hi=Z_MAX_OHM)
    zout = zin if zout is None else _num(zout, "zout", hi=Z_MAX_OHM)
    if kind == "splitter":
        if zout != zin:
            raise ValueError("a resistive splitter has one impedance: leave zout out")
        return {"r_arm": zin / 3, "attenuation_db": 20 * math.log10(2)}
    db = _num(db, "attenuation_db", hi=ATTENUATION_MAX_DB)
    L = 10 ** (db / 10)
    if kind == "bridged_tee":
        if zout != zin:
            raise ValueError("a bridged tee has one impedance: leave zout out")
        K = 10 ** (db / 20)
        return {"r_series": zin, "r_bridge": zin * (K - 1), "r_shunt": zin / (K - 1)}
    r = max(zin, zout) / min(zin, zout)
    lmin = 2 * r - 1 + 2 * math.sqrt(r * (r - 1))
    if L <= lmin:
        raise ValueError(f"{zin:g} -> {zout:g} ohm needs more than {10 * math.log10(lmin):.3f} dB "
                         f"(the minimum-loss pad), got {db:g}")
    if kind == "pi":
        r2 = (L - 1) / 2 * math.sqrt(zin * zout / L)
        r1 = 1 / ((L + 1) / (zin * (L - 1)) - 1 / r2)
        r3 = 1 / ((L + 1) / (zout * (L - 1)) - 1 / r2)
        return {"r_shunt_in": r1, "r_series": r2, "r_shunt_out": r3}
    r2 = 2 * math.sqrt(L * zin * zout) / (L - 1)
    return {"r_series_in": zin * (L + 1) / (L - 1) - r2, "r_shunt": r2, "r_series_out": zout * (L + 1) / (L - 1) - r2}


# ============================================================================= E-series
# IEC 60063:2015. E3..E24 are hand-rounded (not 10^(i/n) exactly), so they are tables; E48/E96/E192
# are round(10^(i/192), 2) with E192's one exception (9.19 -> 9.20), E96 = every 2nd, E48 = every 4th.
E_SERIES_TABLE = {
    "E3": [1.0, 2.2, 4.7],
    "E6": [1.0, 1.5, 2.2, 3.3, 4.7, 6.8],
    "E12": [1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2],
    "E24": [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1,
            5.6, 6.2, 6.8, 7.5, 8.2, 9.1],
}
E192_STEPS = 192
E192_EXCEPTIONS = {9.19: 9.20}  # IEC 60063 keeps 9.20
E_SERIES_STEP = {"E48": 4, "E96": 2, "E192": 1}  # stride through E192
E_SERIES_NAMES = ("E3", "E6", "E12", "E24", "E48", "E96", "E192")
PAIR_RANGE_OHM = (1.0, 10e6)  # resistors considered for two-part combinations (KiCad's panel uses 10..1M)


def _e192() -> list[float]:
    vals = [round(10 ** (i / E192_STEPS), 2) for i in range(E192_STEPS)]
    return [E192_EXCEPTIONS.get(v, v) for v in vals]


def e_series(name: str) -> list[float]:
    """The mantissas (1 <= m < 10) of an E-series."""
    name = _name(name, "series", E_SERIES_NAMES, {n.lower(): n for n in E_SERIES_NAMES})
    name = name.upper()
    if name in E_SERIES_TABLE:
        return list(E_SERIES_TABLE[name])
    return _e192()[::E_SERIES_STEP[name]]


def _scale(m: float, k: int) -> float:
    return round(m * 10 ** k, 10) if k >= 0 else round(m / 10 ** (-k), 12)


def e_values(series: str, lo: float, hi: float) -> list[float]:
    """Every value of the series in [lo, hi], ascending."""
    ms = e_series(series)
    lo, hi = _num(lo, "lo", hi=1e15), _num(hi, "hi", hi=1e15)
    out = []
    for k in range(math.floor(math.log10(lo)) - 1, math.floor(math.log10(hi)) + 1):
        out += [v for v in (_scale(m, k) for m in ms) if lo * (1 - 1e-12) <= v <= hi * (1 + 1e-12)]
    return sorted(out)


def nearest_e(value: float, series: str = "E24") -> dict:
    """The series value closest to `value` (by ratio), with the neighbours below and above."""
    v = _num(value, "value", hi=1e15)
    k = math.floor(math.log10(v))
    cands = e_values(series, 10 ** (k - 1), 10 ** (k + 2))
    best = min(cands, key=lambda c: abs(math.log(c / v)))
    below = max([c for c in cands if c <= v * (1 + 1e-12)], default=None)
    above = min([c for c in cands if c >= v * (1 - 1e-12)], default=None)
    return {"value": best, "error_pct": (best - v) / v * 100, "below": below, "above": above}


def best_pair(target: float, series: str = "E24", mode: str = "series", lo: float | None = None,
              hi: float | None = None) -> dict:
    """Two series values whose series sum (mode='series') or parallel combination (mode='parallel')
    is closest to target, both within [lo, hi] (default PAIR_RANGE_OHM)."""
    t = _num(target, "target", hi=1e15)
    mode = _name(mode, "mode", ("series", "parallel"))
    vals = e_values(series, PAIR_RANGE_OHM[0] if lo is None else lo, PAIR_RANGE_OHM[1] if hi is None else hi)
    best = None
    for a in vals:
        if mode == "series":
            if a >= t:
                break
            ideal = t - a
        else:
            if a <= t:
                continue
            ideal = 1 / (1 / t - 1 / a)
        j = bisect.bisect_left(vals, ideal)
        for b in vals[max(0, j - 1): j + 1]:
            got = a + b if mode == "series" else a * b / (a + b)
            if best is None or abs(got - t) < abs(best[2] - t):
                best = (min(a, b), max(a, b), got)
    if best is None:
        raise ValueError(f"no {mode} pair in range for {t:g}")
    return {"r1": best[0], "r2": best[1], "value": best[2], "error_pct": (best[2] - t) / t * 100}


# ============================================================================= colour code
# IEC 60062:2016 (as tabulated in Wikipedia "Electronic color code").
DIGIT_COLOURS = ["black", "brown", "red", "orange", "yellow", "green", "blue", "violet", "grey", "white"]
MULTIPLIER_EXP = {**{c: i for i, c in enumerate(DIGIT_COLOURS)}, "gold": -1, "silver": -2, "pink": -3}
TOLERANCE_PCT = {"brown": 1, "red": 2, "orange": 0.05, "yellow": 0.02, "green": 0.5, "blue": 0.25,
                 "violet": 0.1, "grey": 0.01, "gold": 5, "silver": 10}
NO_BAND_TOLERANCE_PCT = 20  # 3-band resistor: no tolerance band
TEMPCO_PPM = {"black": 250, "brown": 100, "red": 50, "orange": 15, "yellow": 25, "green": 20, "blue": 10,
              "violet": 5, "grey": 1}
COLOUR_ALIASES = {"gray": "grey", "purple": "violet"}
BAND_COUNTS = (3, 4, 5, 6)


def _colour(c, what) -> str:
    return _name(c, what, set(MULTIPLIER_EXP) | set(TOLERANCE_PCT), COLOUR_ALIASES)


def color_to_value(bands: list) -> dict:
    """Bands (first band first) -> {'value_ohm', 'tolerance_pct', 'tempco_ppm' (6 bands)}."""
    if not isinstance(bands, (list, tuple)) or len(bands) not in BAND_COUNTS:
        raise ValueError(f"bands must be a list of {BAND_COUNTS} colours, got {bands!r}")
    cs = [_colour(c, f"band {i + 1}") for i, c in enumerate(bands)]
    nd = 2 if len(cs) <= 4 else 3
    digits = cs[:nd]
    for i, c in enumerate(digits):
        if c not in DIGIT_COLOURS:
            raise ValueError(f"band {i + 1} is a digit; {c} is not a digit colour")
    if digits[0] == "black":
        raise ValueError("the first band can not be black")
    mant = int("".join(str(DIGIT_COLOURS.index(c)) for c in digits))
    exp = MULTIPLIER_EXP[cs[nd]]
    if len(cs) == 3:
        tol = NO_BAND_TOLERANCE_PCT
    elif cs[nd + 1] not in TOLERANCE_PCT:
        raise ValueError(f"{cs[nd + 1]} is not a tolerance colour")
    else:
        tol = TOLERANCE_PCT[cs[nd + 1]]
    out = {"value_ohm": _scale(mant, exp), "tolerance_pct": tol}
    if len(cs) == 6:
        if cs[5] not in TEMPCO_PPM:
            raise ValueError(f"{cs[5]} is not a temperature-coefficient colour")
        out["tempco_ppm"] = TEMPCO_PPM[cs[5]]
    return out


def value_to_colors(value: float, n_bands: int = 4, tolerance_pct: float = 5, tempco_ppm: int | None = None) -> list[str]:
    """Value (ohm) -> colour bands. Needs a value with at most 2 (3-4 bands) or 3 (5-6 bands)
    significant digits."""
    if n_bands not in BAND_COUNTS or isinstance(n_bands, bool):
        raise ValueError(f"n_bands must be one of {BAND_COUNTS}")
    v = _num(value, "value_ohm", hi=1e12)
    nd = 2 if n_bands <= 4 else 3
    exp = math.floor(math.log10(v)) - (nd - 1)
    mant = round(v / 10 ** exp) if exp >= 0 else round(v * 10 ** (-exp))
    if mant >= 10 ** nd:
        mant, exp = mant // 10, exp + 1
    if abs(_scale(mant, exp) - v) > 1e-9 * v:
        raise ValueError(f"{v:g} ohm needs more than {nd} significant digits for {n_bands} bands")
    mult = [c for c, e in MULTIPLIER_EXP.items() if e == exp]
    if not mult:
        raise ValueError(f"{v:g} ohm is outside the multiplier range of the colour code")
    bands = [DIGIT_COLOURS[int(d)] for d in str(mant)] + mult
    if n_bands == 3:
        if tolerance_pct != NO_BAND_TOLERANCE_PCT:
            raise ValueError(f"3 bands means {NO_BAND_TOLERANCE_PCT}% tolerance")
    else:
        tol = [c for c, t in TOLERANCE_PCT.items() if t == tolerance_pct]
        if not tol:
            raise ValueError(f"tolerance_pct must be one of {sorted(set(TOLERANCE_PCT.values()))}")
        bands.append(tol[0])
    if n_bands == 6:
        tc = [c for c, t in TEMPCO_PPM.items() if t == tempco_ppm]
        if not tc:
            raise ValueError(f"6 bands need tempco_ppm, one of {sorted(TEMPCO_PPM.values())}")
        bands.append(tc[0])
    return bands


# ============================================================================= electrical spacing
# IPC-2221B (2012) Table 6-1, minimum conductor spacing (mm), by voltage between conductors (DC or
# AC peak). Up to 500 V the table is a step function of the voltage band; above 500 V add the
# per-volt figure for every volt over 500 (as KiCad's calculator and Saturn PCB Toolkit do).
SPACING_BAND_TOP_V = (15, 30, 50, 100, 150, 170, 250, 300, 500)
IPC2221B_SPACING_MM = {
    "B1": (0.05, 0.05, 0.1, 0.1, 0.2, 0.2, 0.2, 0.2, 0.25),
    "B2": (0.1, 0.1, 0.6, 0.6, 0.6, 1.25, 1.25, 1.25, 2.5),
    "B3": (0.1, 0.1, 0.6, 1.5, 3.2, 3.2, 6.4, 12.5, 12.5),
    "B4": (0.05, 0.05, 0.13, 0.13, 0.4, 0.4, 0.4, 0.4, 0.8),
    "A5": (0.13, 0.13, 0.13, 0.13, 0.4, 0.4, 0.4, 0.4, 0.8),
    "A6": (0.13, 0.25, 0.4, 0.5, 0.8, 0.8, 0.8, 0.8, 1.5),
    "A7": (0.13, 0.13, 0.13, 0.13, 0.4, 0.4, 0.4, 0.8, 0.8),
}
IPC2221B_SPACING_MM_PER_V_ABOVE_500 = {"B1": 0.0025, "B2": 0.005, "B3": 0.025, "B4": 0.00305,
                                      "A5": 0.00305, "A6": 0.00305, "A7": 0.00305}
SPACING_CONDITIONS = {
    "B1": "internal conductors",
    "B2": "external, uncoated, sea level to 3050 m",
    "B3": "external, uncoated, above 3050 m",
    "B4": "external, permanent polymer coating",
    "A5": "external, conformal coating over assembly",
    "A6": "external component lead/termination, uncoated, sea level to 3050 m",
    "A7": "external component lead/termination, conformal coating",
}
SPACING_MAX_V = 1e6


def electrical_spacing_mm(voltage: float, condition: str = "B2") -> float:
    """Minimum conductor spacing (mm) from IPC-2221B Table 6-1."""
    v = _num(voltage, "voltage", lo=0, hi=SPACING_MAX_V, lo_inclusive=True)
    c = _name(condition, "condition", IPC2221B_SPACING_MM, {k.lower(): k for k in IPC2221B_SPACING_MM})
    c = c.upper()
    row = IPC2221B_SPACING_MM[c]
    for top, mm in zip(SPACING_BAND_TOP_V, row):
        if v <= top:
            return mm
    return row[-1] + (v - SPACING_BAND_TOP_V[-1]) * IPC2221B_SPACING_MM_PER_V_ABOVE_500[c]


# ============================================================================= fusing current
# Onderdonk (copper): I = A_cmil * sqrt( log10(1 + (Tm - Ta) / (234 + Ta)) / (33 t) ), A in circular
# mils, t in s; 234 C is copper's inferred zero-resistance temperature. (Stauffacher, "Short-time
# current carrying capacity of copper wire", General Electric Review 31 (1928).)
# Preece (1884): I = k d^1.5, constants published for d in inches.
COPPER_MELT_C = 1084.62
ONDERDONK_T0_C = 234.0
ONDERDONK_K = 33.0
ONDERDONK_MAX_S = 10.0      # it takes no heat to be lost: KiCad's calculator too warns above this time that the current reads too low
PREECE_K_INCH = {"copper": 10244, "aluminium": 7585, "platinum": 5172, "german_silver": 5230,
                 "platinum_iridium": 5230, "iron": 3148, "tin": 1642, "lead": 1379}
INCH_MM = 25.4
PREECE_K_MM = {m: k / INCH_MM ** 1.5 for m, k in PREECE_K_INCH.items()}  # d in mm
METAL_ALIASES = {"aluminum": "aluminium", "cu": "copper", "al": "aluminium"}


def onderdonk_current_a(area_mm2: float, time_s: float, ambient_c: float = 25.0,
                        melt_c: float = COPPER_MELT_C) -> float:
    """Current (A) that melts a copper conductor of area_mm2 in time_s (Onderdonk)."""
    a = _num(area_mm2, "area_mm2", hi=1e6)
    t = _num(time_s, "time_s", hi=1e6)
    ta = _num(ambient_c, "ambient_c", lo=-ONDERDONK_T0_C, hi=1e4)
    tm = _num(melt_c, "melt_c", lo=ta, hi=1e4)
    return a / CMIL_MM2 * math.sqrt(math.log10(1 + (tm - ta) / (ONDERDONK_T0_C + ta)) / (ONDERDONK_K * t))


def preece_current_a(diameter_mm: float, metal: str = "copper") -> float:
    """Current (A) that fuses a round wire of diameter_mm in free air (Preece)."""
    d = _num(diameter_mm, "diameter_mm", hi=1e4)
    return PREECE_K_MM[_name(metal, "metal", PREECE_K_MM, METAL_ALIASES)] * d ** 1.5


# ============================================================================= cable size
# AWG: d = 0.005 in * 92^((36 - n) / 39) (ASTM B258); 0000 = -3 ... 0 = 0.
AWG_D36_MM = 0.127
AWG_RATIO = 92.0
AWG_STEPS = 39.0
AWG_MIN, AWG_MAX = -3, 40
AWG_NAMES = {"0000": -3, "4/0": -3, "000": -2, "3/0": -2, "00": -1, "2/0": -1, "0": 0, "1/0": 0}
# resistivity at 20 C (ohm m) and its temperature coefficient (1/K): copper = IACS annealed
# standard (same as calculators.RHO_CU); aluminium = EC grade 1350, 61 % IACS; silver, gold: CRC Handbook.
RESISTIVITY_20C = {"copper": 1.724e-8, "aluminium": 1.724e-8 / 0.61, "silver": 1.59e-8, "gold": 2.44e-8}
RESISTIVITY_TEMPCO = {"copper": 0.00393, "aluminium": 0.00403, "silver": 0.0038, "gold": 0.0034}
REFERENCE_TEMP_C = 20.0
# ampacity estimate: the conservative 700 circular mils per amp rule (Wikipedia "American wire
# gauge"; chassis wiring tolerates far more). Pass current_density_a_mm2 for your own figure.
CMIL_PER_AMP = 700.0
DEFAULT_CURRENT_DENSITY_A_MM2 = 1 / (CMIL_PER_AMP * CMIL_MM2)
IEC60228_MM2 = (0.5, 0.75, 1, 1.5, 2.5, 4, 6, 10, 16, 25, 35, 50, 70, 95, 120, 150, 185, 240, 300, 400, 500, 630)


def _awg(n) -> int:
    if isinstance(n, str):
        s = n.strip()
        if s in AWG_NAMES:
            return AWG_NAMES[s]
        try:
            n = int(s)
        except ValueError:
            raise ValueError(f"awg must be {AWG_MIN}..{AWG_MAX} or one of {sorted(AWG_NAMES)}, got {n!r}") from None
    v = _num(n, "awg", lo=AWG_MIN, hi=AWG_MAX, lo_inclusive=True)
    if v != int(v):
        raise ValueError(f"awg must be a whole gauge, got {n!r}")
    return int(v)


def awg_diameter_mm(awg) -> float:
    return AWG_D36_MM * AWG_RATIO ** ((36 - _awg(awg)) / AWG_STEPS)


def awg_area_mm2(awg) -> float:
    return math.pi / 4 * awg_diameter_mm(awg) ** 2


def diameter_to_awg(diameter_mm: float) -> float:
    """Fractional AWG of a diameter (inverse of awg_diameter_mm)."""
    d = _num(diameter_mm, "diameter_mm", hi=1e4)
    return 36 - AWG_STEPS * math.log(d / AWG_D36_MM) / math.log(AWG_RATIO)


def wire_resistance_ohm_per_m(area_mm2: float, temp_c: float = REFERENCE_TEMP_C, material: str = "copper") -> float:
    a = _num(area_mm2, "area_mm2", hi=1e6)
    t = _num(temp_c, "temp_c", lo=-273.15, hi=1e4)
    m = _name(material, "material", RESISTIVITY_20C, METAL_ALIASES)
    return RESISTIVITY_20C[m] * (1 + RESISTIVITY_TEMPCO[m] * (t - REFERENCE_TEMP_C)) / (a * 1e-6)


# ============================================================================= wavelength
FREQ_MAX_HZ = 1e18
ER_MAX = 1e4


def wavelength(freq_hz: float, er: float = 1.0, mur: float = 1.0) -> dict:
    """Wavelength in a medium: lambda = c / (f sqrt(er mur))."""
    f = _num(freq_hz, "freq_hz", hi=FREQ_MAX_HZ)
    n = math.sqrt(_num(er, "er", lo=1, hi=ER_MAX, lo_inclusive=True) * _num(mur, "mur", lo=1, hi=ER_MAX, lo_inclusive=True))
    v = C0_M_S / n
    return {"wavelength_m": v / f, "vacuum_wavelength_m": C0_M_S / f, "speed_m_s": v, "velocity_factor": 1 / n,
            "period_s": 1 / f}


def frequency_for_wavelength(wavelength_m: float, er: float = 1.0, mur: float = 1.0) -> float:
    lam = _num(wavelength_m, "wavelength_m", hi=1e12)
    n = math.sqrt(_num(er, "er", lo=1, hi=ER_MAX, lo_inclusive=True) * _num(mur, "mur", lo=1, hi=ER_MAX, lo_inclusive=True))
    return C0_M_S / n / lam


# ============================================================================= galvanic corrosion
# Anodic index (V), MIL-STD-889 as tabulated by the Engineering ToolBox ("Galvanic series /
# anodic index"). The metal with the higher index is the anode and corrodes.
ANODIC_INDEX_V = {
    "gold": 0.00, "platinum": 0.00, "rhodium": 0.05, "silver": 0.15,
    "nickel": 0.30, "titanium": 0.30, "monel": 0.30,
    "copper": 0.35, "silver_solder": 0.35, "nickel_chromium": 0.35,
    "brass": 0.40, "bronze": 0.40, "high_brass": 0.45,
    "stainless_steel_18cr": 0.50,
    "chromium_plated": 0.60, "tin_plated": 0.60, "stainless_steel_12cr": 0.60,
    "tin": 0.65, "tin_lead_solder": 0.65,
    "lead": 0.70, "aluminium_2000": 0.75, "steel": 0.85, "iron": 0.85,
    "aluminium": 0.90, "aluminium_cast": 0.95, "cadmium": 0.95,
    "galvanized_steel": 1.20, "zinc": 1.25, "magnesium": 1.75, "beryllium": 1.85,
}
GALVANIC_LIMITS_V = {"harsh": 0.15, "normal": 0.25, "controlled": 0.50}  # same source: max difference
GALVANIC_ALIASES = {"aluminum": "aluminium", "solder": "tin_lead_solder", "stainless": "stainless_steel_18cr",
                    "galvanised_steel": "galvanized_steel", "aluminum_2000": "aluminium_2000"}


def galvanic(metal_a: str, metal_b: str, environment: str = "normal") -> dict:
    a = _name(metal_a, "metal_a", ANODIC_INDEX_V, GALVANIC_ALIASES)
    b = _name(metal_b, "metal_b", ANODIC_INDEX_V, GALVANIC_ALIASES)
    env = _name(environment, "environment", GALVANIC_LIMITS_V)
    anode, cathode = sorted((a, b), key=lambda m: (ANODIC_INDEX_V[m], m), reverse=True)
    diff = round(ANODIC_INDEX_V[anode] - ANODIC_INDEX_V[cathode], 6)
    return {"difference_v": diff, "anode": anode, "cathode": cathode, "limit_v": GALVANIC_LIMITS_V[env],
            "compatible": diff <= GALVANIC_LIMITS_V[env]}


# ============================================================================= board classes
# IPC-6012E (2020) performance classes 1 (general), 2 (dedicated service), 3 (high reliability):
# Table 3-4 hole plating (through holes and microvias), 3.4.x annular ring and breakout,
# 3.5.4 conductor width / spacing reduction by defects, 3.6.2 dielectric spacing, 3.4.1 bow/twist.
# Minimum acceptability for fabricated boards; check your copy of the standard for amendments.
BOARD_CLASSES = {
    "hole_plating_avg_um": {1: 20, 2: 20, 3: 25},
    "hole_plating_min_um": {1: 18, 2: 18, 3: 20},
    "microvia_plating_avg_um": {1: 12, 2: 12, 3: 12},
    "microvia_plating_min_um": {1: 10, 2: 10, 3: 10},
    "external_annular_ring_min_um": {1: 0, 2: 0, 3: 50},
    "internal_annular_ring_min_um": {1: 0, 2: 0, 3: 25},
    "annular_breakout_max_deg": {1: 180, 2: 90, 3: 0},
    "conductor_width_reduction_max_pct": {1: 30, 2: 20, 3: 20},
    "spacing_reduction_max_pct": {1: 30, 2: 20, 3: 20},
    "dielectric_spacing_min_um": {1: 90, 2: 90, 3: 90},
    "bow_twist_smt_max_pct": {1: 0.75, 2: 0.75, 3: 0.75},
    "bow_twist_other_max_pct": {1: 1.5, 2: 1.5, 3: 1.5},
}
IPC_CLASSES = (1, 2, 3)


# ============================================================================= MCP tools
@mcp.tool()
def calc_regulator(vout: float | None = None, r1_ohm: float | None = None, r2_ohm: float | None = None,
                   regulator: str = "lm317", vref: float | None = None, iadj_a: float | None = None,
                   series: str = "E96") -> dict:
    """Adjustable regulator divider: Vout = Vref (1 + R2/R1) + Iadj R2 (TI LM317 datasheet form).
    R1 = the resistor Vref sits across (LM317: OUT-ADJ; LDO: FB-GND), R2 = the other. Give two of
    vout/r1_ohm/r2_ohm (vout alone uses the preset's R1). regulator: lm317, lm1117, tl431, generic
    (needs vref); vref/iadj_a override the preset. The solved resistor is also rounded to the
    nearest `series` value, with the Vout that gives and its error vs the asked vout. needs_load: the divider draws less than
    the regulator needs to hold its output."""
    preset = REGULATORS[_name(regulator, "regulator", REGULATORS)]
    vr = preset["vref"] if vref is None else vref
    if vr is None:
        raise ValueError("regulator 'generic' needs vref")
    ia = preset["iadj"] if iadj_a is None else iadj_a
    if vout is not None and r1_ohm is None and r2_ohm is None:
        r1_ohm = preset["r1_default"]
    r = _solve_regulator(vr, r1_ohm, r2_ohm, vout, ia)
    solved = "vout" if vout is None else ("r2" if r2_ohm is None else "r1")
    out = {"solved": solved, "vref": vr, "iadj_a": ia, "r1": _r(r["r1"]), "r2": _r(r["r2"]), "vout": _r(r["vout"])}
    if solved != "vout":
        e = nearest_e(r[solved], series)["value"]
        r1e, r2e = (r["r1"], e) if solved == "r2" else (e, r["r2"])
        ve = vr * (1 + r2e / r1e) + ia * r2e
        out.update({f"{solved}_e": e, "vout_e": _r(ve), "error_pct": _r((ve - vout) / vout * 100, 3)})
    typical, worst = preset.get("min_load", (0, 0))
    if (own := vr / r["r1"]) < typical:
        out["needs_load"] = (f"an {regulator.upper()} holds its output only with {1e3 * typical:g} mA of load ({1e3 * worst:g} mA at worst); this divider "
                             f"draws {1e3 * own:.3g} mA, so the rest must always come from the load, or take a smaller r1")
    return out


@mcp.tool()
def calc_attenuator(kind: str = "pi", attenuation_db: float = 10.0, z0_ohm: float = 50.0,
                    zout_ohm: float | None = None) -> dict:
    """Resistive attenuator pad values. kind: pi, tee, bridged_tee, splitter (3-port, fixed 6.02 dB,
    arms Z0/3). Pi/tee may match z0_ohm (input) to a different zout_ohm if the loss exceeds the
    minimum-loss pad. Formulas: KiCad pcb_calculator / Vizmuller, RF Design Guide."""
    r = attenuator(kind, attenuation_db, z0_ohm, zout_ohm)
    return {"kind": kind, **{k: _r(v) for k, v in r.items()}}


@mcp.tool()
def calc_e_series(target_ohm: float, series: str = "E24", lo_ohm: float = PAIR_RANGE_OHM[0],
                  hi_ohm: float = PAIR_RANGE_OHM[1]) -> dict:
    """Nearest IEC 60063 value (E3, E6, E12, E24, E48, E96, E192) to target_ohm, and the best
    two-resistor series and parallel pairs from that series (parts within lo_ohm..hi_ohm)."""
    n = nearest_e(target_ohm, series)
    out = {"nearest": n["value"], "error_pct": _r(n["error_pct"], 3), "below": n["below"], "above": n["above"]}
    for mode in ("series", "parallel"):
        try:
            p = best_pair(target_ohm, series, mode, lo_ohm, hi_ohm)
            out[mode] = [p["r1"], p["r2"], _r(p["value"]), _r(p["error_pct"], 3)]
        except ValueError:
            out[mode] = None
    return out


@mcp.tool()
def calc_color_code(bands: list[str] | None = None, value_ohm: float | None = None, n_bands: int = 4,
                    tolerance_pct: float = 5, tempco_ppm: int | None = None) -> dict:
    """Resistor colour code (IEC 60062): bands -> value, or value_ohm -> bands. 3 bands = 2 digits +
    multiplier (20 %); 4 = + tolerance; 5 = 3 digits + multiplier + tolerance; 6 = + tempco (ppm/K).
    Colours: black brown red orange yellow green blue violet grey white gold silver pink."""
    if (bands is None) == (value_ohm is None):
        raise ValueError("give bands or value_ohm")
    if bands is not None:
        return {"bands": list(bands), **color_to_value(bands)}
    return {"value_ohm": value_ohm, "bands": value_to_colors(value_ohm, n_bands, tolerance_pct, tempco_ppm)}


@mcp.tool()
def calc_electrical_spacing(voltage: float, condition: str | None = None) -> dict:
    """Minimum conductor spacing (mm) for a voltage (DC or AC peak) from IPC-2221B Table 6-1.
    condition: B1 internal; B2 external uncoated <3050 m; B3 external uncoated >3050 m; B4 external
    polymer coated; A5 external conformal coated assembly; A6 component lead uncoated; A7 component
    lead coated. None = all. Above 500 V: the 500 V value plus the per-volt figure per volt over."""
    if condition is not None:
        return {"voltage": voltage, "condition": condition, "spacing_mm": _r(electrical_spacing_mm(voltage, condition))}
    return {"voltage": voltage, "spacing_mm": {c: _r(electrical_spacing_mm(voltage, c)) for c in IPC2221B_SPACING_MM}}


@mcp.tool()
def calc_fusing_current(area_mm2: float | None = None, time_s: float = 1.0, ambient_c: float = 25.0,
                        width_mm: float | None = None, thickness_mm: float | None = None,
                        diameter_mm: float | None = None, method: str = "onderdonk", metal: str = "copper",
                        melt_c: float = COPPER_MELT_C) -> dict:
    """Current that fuses a conductor. method 'onderdonk' (copper, pulse of time_s from ambient_c:
    I = A_cmil sqrt(log10(1 + (Tm-Ta)/(234+Ta)) / (33 t))) or 'preece' (steady state in air,
    I = k d^1.5, Preece 1884 constants for copper, aluminium, platinum, german_silver, iron, tin,
    lead). onderdonk past 10 s reads too low, and out_of_range says so. Conductor: area_mm2, or width_mm x thickness_mm (a trace), or diameter_mm (a wire)."""
    method = _name(method, "method", ("onderdonk", "preece"))
    given = [x is not None for x in (area_mm2, diameter_mm, width_mm or thickness_mm)]
    if sum(given) != 1:
        raise ValueError("give one of area_mm2, diameter_mm, or width_mm + thickness_mm")
    if diameter_mm is not None:
        d = _num(diameter_mm, "diameter_mm", hi=1e4)
        a = math.pi / 4 * d * d
    elif area_mm2 is not None:
        a = _num(area_mm2, "area_mm2", hi=1e6)
        d = math.sqrt(4 * a / math.pi)
    else:
        a = _num(width_mm, "width_mm", hi=1e4) * _num(thickness_mm, "thickness_mm", hi=1e3)
        d = math.sqrt(4 * a / math.pi)
    if method == "preece":
        return {"method": method, "metal": metal, "diameter_mm": _r(d), "fusing_current_a": _r(preece_current_a(d, metal))}
    if _name(metal, "metal", PREECE_K_MM, METAL_ALIASES) != "copper":
        raise ValueError("onderdonk is for copper; use method='preece' for other metals")
    out = {"method": method, "area_mm2": _r(a), "time_s": time_s,
           "fusing_current_a": _r(onderdonk_current_a(a, time_s, ambient_c, melt_c))}
    if time_s > ONDERDONK_MAX_S:
        out["out_of_range"] = (f"onderdonk counts no heat lost to the surroundings, which holds up to about {ONDERDONK_MAX_S:g} s: over {time_s:g} s the "
                               f"conductor carries more than this before it melts; for a steady current use calc_trace_width, or 'preece' for a wire in air")
    return out


@mcp.tool()
def calc_cable(awg: int | str | None = None, diameter_mm: float | None = None, area_mm2: float | None = None,
               length_m: float = 1.0, current_a: float = 0.0, material: str = "copper", temp_c: float = 20.0,
               current_density_a_mm2: float = DEFAULT_CURRENT_DENSITY_A_MM2, round_trip: bool = False) -> dict:
    """Wire size: give one of awg (-3..40, or '0000'/'4/0'...), diameter_mm, area_mm2. Returns gauge,
    diameter, area, nearest IEC 60228 size, resistance (per m and for length_m, x2 if round_trip)
    at temp_c, voltage drop and power at current_a, max current at current_density_a_mm2 (default
    700 circular mils per amp = 2.82 A/mm^2, conservative), and the frequency at which the skin
    depth equals the radius. AWG: ASTM B258; resistivity: IACS copper, 61 % IACS aluminium."""
    if sum(x is not None for x in (awg, diameter_mm, area_mm2)) != 1:
        raise ValueError("give one of awg, diameter_mm, area_mm2")
    if awg is not None:
        d = awg_diameter_mm(awg)
    elif diameter_mm is not None:
        d = _num(diameter_mm, "diameter_mm", hi=1e3)
    else:
        d = math.sqrt(4 * _num(area_mm2, "area_mm2", hi=1e6) / math.pi)
    a = math.pi / 4 * d * d
    L = _num(length_m, "length_m", hi=1e7) * (2 if round_trip else 1)
    I = _num(current_a, "current_a", lo=0, hi=1e6, lo_inclusive=True)
    J = _num(current_density_a_mm2, "current_density_a_mm2", hi=1e4)
    m = _name(material, "material", RESISTIVITY_20C, METAL_ALIASES)
    rpm = wire_resistance_ohm_per_m(a, temp_c, m)
    rho = rpm * a * 1e-6
    radius_m = d / 2 * 1e-3
    g = diameter_to_awg(d)
    return {"awg": _r(g, 4), "nearest_awg": round(g) if AWG_MIN <= round(g) <= AWG_MAX else None,
            "diameter_mm": _r(d), "area_mm2": _r(a),
            "nearest_iec60228_mm2": min(IEC60228_MM2, key=lambda s: abs(math.log(s / a))),
            "resistance_ohm_per_m": _r(rpm), "resistance_ohm": _r(rpm * L), "voltage_drop_v": _r(rpm * L * I),
            "power_w": _r(rpm * L * I * I), "max_current_a": _r(a * J),
            "skin_depth_eq_radius_hz": _r(rho / (math.pi * MU0 * radius_m ** 2))}


@mcp.tool()
def calc_wavelength(freq_hz: float | None = None, wavelength_m: float | None = None, er: float = 1.0,
                    mur: float = 1.0) -> dict:
    """Wavelength <-> frequency in a medium of relative permittivity er and permeability mur:
    lambda = c / (f sqrt(er mur)); also speed, velocity factor, period and vacuum wavelength."""
    if (freq_hz is None) == (wavelength_m is None):
        raise ValueError("give freq_hz or wavelength_m")
    f = freq_hz if freq_hz is not None else frequency_for_wavelength(wavelength_m, er, mur)
    w = wavelength(f, er, mur)
    return {"freq_hz": _r(f), **{k: _r(v) for k, v in w.items()}}


@mcp.tool()
def calc_galvanic(metal_a: str | None = None, metal_b: str | None = None, environment: str = "normal") -> dict:
    """Galvanic corrosion risk between two metals from their anodic index (MIL-STD-889, Engineering
    ToolBox table). environment: harsh (<=0.15 V allowed), normal (<=0.25 V), controlled (<=0.50 V).
    The anode (higher index) corrodes. No metals: returns the index table."""
    if metal_a is None and metal_b is None:
        return {"anodic_index_v": dict(ANODIC_INDEX_V), "limits_v": dict(GALVANIC_LIMITS_V)}
    return galvanic(metal_a, metal_b, environment)


@mcp.tool()
def calc_board_class(ipc_class: int | None = None) -> dict:
    """IPC-6012E minimums for performance class 1, 2 or 3 (plating, annular ring/breakout, allowed
    width/spacing reduction, dielectric spacing, bow and twist). None = all three as [c1, c2, c3]."""
    if ipc_class is None:
        return {row: [v[c] for c in IPC_CLASSES] for row, v in BOARD_CLASSES.items()}
    c = _num(ipc_class, "ipc_class", lo=1, hi=3, lo_inclusive=True)
    if c != int(c):
        raise ValueError(f"ipc_class must be 1, 2 or 3, got {ipc_class!r}")
    return {"class": int(c), **{row: v[int(c)] for row, v in BOARD_CLASSES.items()}}
