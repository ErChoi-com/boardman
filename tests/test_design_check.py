"""Every number design_check reports is the textbook formula applied to the parts actually drawn,
its worst-case range holds every corner of the part tolerances, and it passes exactly when that
range lies inside what the designer wants.

A design review tool that gets a formula wrong (a regulator's Rtop and Rbot swapped, an LED's
forward drop forgotten, a crystal's load caps added instead of put in series, a corner frequency
off by 2*pi) is worse than none: it signs off on a board that will not work. So each check is
compared against the formula worked out here by hand, over random E-series parts, and against a
case that must fail. worst_case is compared against the exact analytic corners of a divider.

Schematics are drawn with power symbols and labels only (see test_check_voltages.py); ngspice and
kicad-cli run per case, so seeds stay small.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

ALLOWED = (ValueError, TypeError, KeyError, FileNotFoundError)
_RFP = "Resistor_SMD:R_0805_2012Metric"
_CFP = "Capacitor_SMD:C_0805_2012Metric"
_E24 = ["100", "120", "150", "180", "220", "240", "270", "330", "390", "470", "560", "680", "820",
        "1k", "1.2k", "1.5k", "2k", "2.2k", "2.7k", "3k", "3.3k", "3.9k", "4.7k", "5.6k", "6.2k", "6.8k",
        "8.2k", "10k", "15k", "22k", "33k", "47k", "100k"]
_CAPS_PF = ["8.2p", "10p", "12p", "15p", "18p", "22p", "27p", "33p", "39p"]
_RAILS = {"+3V3": 3.3, "+5V": 5.0, "+12V": 12.0}
_n = [0]


def _D():
    from kicad_mcp.checks import design_check as D  # imported late: the module is written in parallel
    return D


def _val(s):
    from kicad_mcp.checks.simulate import _spice_value
    return _spice_value(s)


def _new(work):
    _n[0] += 1
    return create_project(str(work / f"d{_n[0]}"), "d")["schematic"]


def _rel(a, b, tol):
    return abs(a - b) <= tol * max(abs(b), 1e-30)


def _find(out, check, ref=None):
    """The findings of one check, about `ref` when given (as `part` or in `parts`)."""
    return [f for f in out["findings"] if f["check"] == check
            and (ref is None or f.get("part") == ref or ref in f.get("parts", []))]


def _one(out, check, ref=None):
    got = _find(out, check, ref)
    assert len(got) == 1, f"wanted one {check} finding for {ref}, got {got}; all: {out['findings']}"
    return got[0]


def _inside(rng_, want):
    return want[0] <= rng_[0] and rng_[1] <= want[1]


# ----------------------------------------------------------------------------- circuits

def _regulator(sch, out_rail, rtop, rbot, vin="+24V", value="LM317", x=80):
    """LM317 (1=ADJ, 2=VO, 3=VI): VI on vin, VO on out_rail, Rtop out_rail -> ADJ, Rbot ADJ -> GND."""
    SC.add_symbol(sch, "Regulator_Linear:LM317_TO-220", x, 60, ref="U1", value=value,
                  footprint="Package_TO_SOT_THT:TO-220-3_Vertical")
    SC.add_symbol(sch, "Device:R", x + 40, 70, ref="R1", value=rtop, footprint=_RFP)
    SC.add_symbol(sch, "Device:R", x + 40, 110, ref="R2", value=rbot, footprint=_RFP)
    SC.connect_power(sch, "U1.3", vin)
    SC.connect_power(sch, "U1.2", out_rail)
    SC.connect_power(sch, "R1.1", out_rail)
    SC.label_pin(sch, "R1.2", "ADJ")
    SC.label_pin(sch, "U1.1", "ADJ")
    SC.label_pin(sch, "R2.1", "ADJ")
    SC.connect_power(sch, "R2.2", "GND")


def _led(sch, rail, r, value="LED", rref="R3", dref="D1", x=60):
    """rail -> R -> LED_A -> LED (2=A, 1=K) -> GND."""
    SC.add_symbol(sch, "Device:R", x, 60, ref=rref, value=r, footprint=_RFP)
    SC.add_symbol(sch, "Device:LED", x, 100, ref=dref, value=value, footprint="LED_SMD:LED_0805_2012Metric")
    SC.connect_power(sch, f"{rref}.1", rail)
    SC.label_pin(sch, f"{rref}.2", f"{dref}_A")
    SC.label_pin(sch, f"{dref}.2", f"{dref}_A")
    SC.connect_power(sch, f"{dref}.1", "GND")


def _crystal(sch, c1, c2, value="16MHz", x=80):
    """Y1 between XIN and XOUT, C1 XIN -> GND, C2 XOUT -> GND."""
    SC.add_symbol(sch, "Device:Crystal", x, 60, ref="Y1", value=value, footprint="Crystal:Crystal_HC49-U_Vertical")
    SC.add_symbol(sch, "Device:C", x - 20, 95, ref="C1", value=c1, footprint=_CFP)
    SC.add_symbol(sch, "Device:C", x + 20, 95, ref="C2", value=c2, footprint=_CFP)
    SC.label_pin(sch, "Y1.1", "XIN")
    SC.label_pin(sch, "Y1.2", "XOUT")
    SC.label_pin(sch, "C1.1", "XIN")
    SC.label_pin(sch, "C2.1", "XOUT")
    SC.connect_power(sch, "C1.2", "GND")
    SC.connect_power(sch, "C2.2", "GND")


def _rc(sch, net, r, c, rref, cref, x):
    """+5V -> R -> net -> C -> GND."""
    SC.add_symbol(sch, "Device:R", x, 60, ref=rref, value=r, footprint=_RFP)
    SC.add_symbol(sch, "Device:C", x, 100, ref=cref, value=c, footprint=_CFP)
    SC.connect_power(sch, f"{rref}.1", "+5V")
    SC.label_pin(sch, f"{rref}.2", net)
    SC.label_pin(sch, f"{cref}.1", net)
    SC.connect_power(sch, f"{cref}.2", "GND")


def _divider(sch, rail, r1, r2, net="MID"):
    """rail -> R1 -> net -> R2 -> GND."""
    SC.add_symbol(sch, "Device:R", 60, 60, ref="R1", value=r1, footprint=_RFP)
    SC.add_symbol(sch, "Device:R", 60, 100, ref="R2", value=r2, footprint=_RFP)
    SC.connect_power(sch, "R1.1", rail)
    SC.label_pin(sch, "R1.2", net)
    SC.label_pin(sch, "R2.1", net)
    SC.connect_power(sch, "R2.2", "GND")


def _divider_corners(vmin, vnom, vmax, r1, r2, t1, t2):
    """Exact worst case of rail -> R1 -> out -> R2 -> GND: (min, nominal, max)."""
    lo = vmin * r2 * (1 - t2) / (r1 * (1 + t1) + r2 * (1 - t2))
    hi = vmax * r2 * (1 + t2) / (r1 * (1 - t1) + r2 * (1 + t2))
    return lo, vnom * r2 / (r1 + r2), hi


_IADJ = 50e-6  # LM317 ADJ pin current


def _adj_out(vref, rt, rb):
    """LM317-style ADJ regulator: Vref across Rtop (OUT -> ADJ), Iadj through Rbot (ADJ -> GND)."""
    return vref * (1 + rb / rt) + _IADJ * rb


def _reg_corners(vref, vtol, rt, rb, t):
    """_adj_out at its lowest and highest over vref +-vtol and both resistors +-t (Rtop high with
    Rbot low, and the reverse)."""
    return (_adj_out(vref * (1 - vtol), rt * (1 + t), rb * (1 - t)),
            _adj_out(vref * (1 + vtol), rt * (1 - t), rb * (1 + t)))


# ----------------------------------------------------------------------------- regulator_output

def test_regulator_output_matches_the_feedback_formula(work):
    """An ADJ pin (LM317): value = Vref*(1+Rbot/Rtop) + 50 uA*Rbot, Rtop from OUT to ADJ, over
    random E24 pairs; Vref from the intent when given, else the LM317 table entry (1.25 V).
    Catches: the FB formula (Vref*(1+Rtop/Rbot)) used on an ADJ pin, Rtop/Rbot swapped, the ADJ
    current left out, the intent's vref ignored in favour of the table, the table value wrong."""
    def gen(rng):
        return {"rtop": rng.choice(_E24[:16]), "rbot": rng.choice(_E24[5:28]),
                "vref": rng.choice([None, 1.20, 1.25, 1.30])}

    def f(c):
        sch = _new(work)
        _regulator(sch, "+12V", c["rtop"], c["rbot"])
        intent = {"regulators": {"U1": {"vref": c["vref"]}}} if c["vref"] else {}
        return _one(_D().check_design(sch, intent), "regulator_output", "U1")

    def ref(c):
        return _adj_out(c["vref"] or 1.25, _val(c["rtop"]), _val(c["rbot"]))

    def close(got, want):
        assert got["unit"] == "V", got
        assert got["range"][0] <= got["value"] <= got["range"][1], got
        return _rel(got["value"], want, 0.002)

    P.matches_reference(f, ref, gen, eq=close, seeds=range(5))


def test_regulator_off_target_fails(work):
    """ok is True exactly when the worst-case output range lies inside the wanted range. Cases are
    built far from the edge: a right one (want = nominal +-10 %) and a wrong one (want 20-40 % above).
    Catches: ok judged on something else than the range, a wrong output reported as passing,
    passed not following the findings."""
    def gen(rng):
        c = {"rtop": rng.choice(_E24[:12]), "rbot": rng.choice(_E24[10:28]), "right": rng.random() < 0.5}
        nom = _adj_out(1.25, _val(c["rtop"]), _val(c["rbot"]))
        c["want"] = [nom * 0.9, nom * 1.1] if c["right"] else [nom * 1.2, nom * 1.4]
        return c

    def f(c):
        sch = _new(work)
        _regulator(sch, "+12V", c["rtop"], c["rbot"])
        return _D().check_design(sch, {"regulators": {"U1": {"vref": 1.25, "vref_tol": "1%", "want": c["want"]}}})

    def holds(c, out):
        fnd = _one(out, "regulator_output", "U1")
        lo, hi = _reg_corners(1.25, 0.01, _val(c["rtop"]), _val(c["rbot"]), 0.01)
        assert _rel(fnd["range"][0], lo, 0.005) and _rel(fnd["range"][1], hi, 0.005), (fnd, lo, hi)
        assert _rel(fnd["want"][0], c["want"][0], 1e-4) and _rel(fnd["want"][1], c["want"][1], 1e-4), fnd
        assert fnd["ok"] is c["right"], fnd
        assert out["passed"] is c["right"], out

    P.postcondition(f, gen, holds, seeds=range(4))


def test_regulator_want_defaults_to_the_output_rail(work):
    """With no `want`, the target is the output rail's own voltage +-5 %: Rtop 270 / Rbot 820 on an
    LM317 makes 5.09 V (worst case 4.96-5.22), right on +5V and wrong on +12V; 240 / 2k makes
    11.77 V (11.44-12.10), right on +12V, wrong on +5V. Catches: the default target taken from the
    input rail (+24V), or no default (always passing)."""
    cases = [("+5V", "270", "820", True), ("+12V", "270", "820", False),
             ("+12V", "240", "2k", True), ("+5V", "240", "2k", False)]

    def f(c):
        sch = _new(work)
        _regulator(sch, c[0], c[1], c[2])
        return _D().check_design(sch, {"regulators": {"U1": {"vref": 1.25, "vref_tol": "1%"}}})

    def holds(c, out):
        fnd = _one(out, "regulator_output", "U1")
        v = _RAILS[c[0]]
        assert _rel(fnd["want"][0], v * 0.95, 1e-3) and _rel(fnd["want"][1], v * 1.05, 1e-3), fnd
        assert fnd["ok"] is c[3], fnd

    P.postcondition(f, lambda rng: cases[rng.randrange(len(cases))], holds, seeds=range(4))


def test_regulator_range_widens_with_resistor_tolerance(work):
    """Going from 1 % to 5 % resistors must widen the worst-case range on both sides, and both
    ranges must hold the nominal value. Catches: tolerances ignored (range = [v, v]), the class
    tolerance from the intent not applied, corners taken on the same side for Rtop and Rbot (which
    cancel and give a range too narrow)."""
    def gen(rng):
        return {"rtop": rng.choice(_E24[:12]), "rbot": rng.choice(_E24[10:28]), "tol": "1%"}

    def f(c):
        sch = _new(work)
        _regulator(sch, "+12V", c["rtop"], c["rbot"])
        return _one(_D().check_design(sch, {"regulators": {"U1": {"vref": 1.25, "vref_tol": "1%"}},
                                            "tolerance": {"R": c["tol"]}}), "regulator_output", "U1")

    def expect(a, b):
        for x in (a, b):
            assert x["range"][0] <= x["value"] <= x["range"][1], x
        assert _rel(a["value"], b["value"], 1e-6), (a, b)
        return b["range"][0] < a["range"][0] and b["range"][1] > a["range"][1]

    P.metamorphic(f, gen, change=lambda c: {**c, "tol": "5%"}, expect=expect, seeds=range(3))


def test_regulator_with_unknown_vref_is_a_need_not_a_failure(work):
    """An adjustable regulator the table does not know and the intent does not describe can not be
    computed: it goes in `needs`, never in a failing finding. Catches: a made-up Vref, or an unknown
    part failing the board."""
    sch = _new(work)
    _regulator(sch, "+12V", "2k", "240", value="XYZ9000")
    out = _D().check_design(sch, {})
    assert not _find(out, "regulator_output", "U1"), out
    assert any(n["check"] == "regulator_output" and n["part"] == "U1" and n.get("why") for n in out["needs"]), out
    assert out["passed"] is None and out["why"], out     # not computed: neither


# ----------------------------------------------------------------------------- led_current

_VF = {"LED": 2.0, "red": 2.0, "green": 2.2, "blue": 3.0, "white": 3.0}


def test_led_current_matches_ohms_law(work):
    """I = (Vrail - Vf) / R in mA, Vf by colour in the Value (red 2.0, green 2.2, blue/white 3.0,
    else 2.0) or from intent leds.<ref>.vf. Catches: Vf left out (I = V/R), amps instead of mA,
    colour ignored, intent vf ignored."""
    def gen(rng):
        c = {"rail": rng.choice(list(_RAILS)), "r": rng.choice(_E24[4:27]), "value": rng.choice(list(_VF)),
             "vf": rng.choice([None, None, 1.8, 2.6, 3.1])}
        if _RAILS[c["rail"]] - (c["vf"] or _VF[c["value"]]) < 0.25:
            return P.SKIP
        return c

    def f(c):
        sch = _new(work)
        _led(sch, c["rail"], c["r"], value=c["value"])
        intent = {"leds": {"D1": {"vf": c["vf"]}}} if c["vf"] else {}
        return _one(_D().check_design(sch, intent), "led_current", "D1")

    def ref(c):
        return (_RAILS[c["rail"]] - (c["vf"] or _VF[c["value"]])) / _val(c["r"]) * 1000

    def close(got, want):
        assert got["unit"] == "mA", got
        assert "R3" in got["parts"] and "D1" in got["parts"], got
        return _rel(got["value"], want, 0.005)

    P.matches_reference(f, ref, gen, eq=close, seeds=range(6), min_cases=3)


def test_an_led_voltage_nobody_gave_is_told_as_a_guess(work):
    """The gamepad's green LED passed at a guessed 2.2 V; the part ordered needs 3.3 V typically and would have been nearly
    dark on 3.3 V. Catches: a guess that reads as this part's figure, and the note staying once the intent gives one."""
    sch = _new(work)
    _led(sch, "+3V3", "680", value="green")
    f = _one(_D().check_design(sch, {}), "led_current", "D1")
    assert f["ok"] is True and "leds.D1.vf" in f["guessed"], f
    warned = _D().check_board(sch, {})["sections"]["design"]["warnings"]
    assert any("D1" in w and "guess" in w for w in warned), warned
    f = _one(_D().check_design(sch, {"leds": {"D1": {"vf": 3.3}}}), "led_current", "D1")
    assert f["ok"] is False and "guessed" not in f, f


def test_a_dim_led_is_told_and_a_dark_one_fails(work):
    """Makers run modern LEDs at 0.4 mA (OtterPill) and at 1.2 mA with 0.99 at the worst corner (Driverino): both failed a least of
    1 mA that nobody had set. Catches: that failure back, a dark LED that passes, a stated least that is not held."""
    for r, least, ok, told in (("3k3", None, True, True), ("47k", None, False, False), ("3k3", 1, False, False), ("330", None, True, False)):
        sch = _new(work)
        _led(sch, "+3V3", r)
        intent = {"leds": {"D1": {"vf": 2.0, **({} if least is None else {"min_ma": least})}}}
        f = _one(_D().check_design(sch, intent), "led_current", "D1")
        assert (f["ok"], "dim" in f) == (ok, told), (r, least, f)
        sec = _D().check_board(sch, intent, skip=["erc", "drawing", "pcb", "copper"])["sections"]["design"]
        assert any("dim" in w for w in sec["warnings"]) is told and any("D1" in x for x in sec["failures"]) is not ok, sec


def test_led_past_max_current_fails(work):
    """With vf 2.0 +-0.1 and want 1-20 mA (intent leds.default), ok is True exactly when the worst
    case [(V-2.1)/(R*1.01), (V-1.9)/(R*0.99)] lies inside [1, 20]; cases near the edge are skipped.
    Catches: an LED run at 30+ mA passing, the max_ma/min_ma from the intent ignored, a starved LED
    (< 1 mA) passing."""
    leds = {"default": {"vf": 2.0, "vf_tol": 0.1, "min_ma": 1, "max_ma": 20}}

    def corners(c):
        v, r = _RAILS[c["rail"]], _val(c["r"])
        return (v - 2.1) / (r * 1.01) * 1000, (v - 1.9) / (r * 0.99) * 1000

    def gen(rng):
        c = {"rail": rng.choice(list(_RAILS)), "r": rng.choice(_E24[:30])}
        lo, hi = corners(c)
        if any(abs(a - b) < 0.04 * b for a in (lo, hi) for b in (1, 20)):
            return P.SKIP
        return c

    def f(c):
        sch = _new(work)
        _led(sch, c["rail"], c["r"])
        return _D().check_design(sch, {"leds": leds})

    def holds(c, out):
        fnd = _one(out, "led_current", "D1")
        lo, hi = corners(c)
        assert fnd["want"] == [1, 20] or (_rel(fnd["want"][0], 1, 1e-9) and _rel(fnd["want"][1], 20, 1e-9)), fnd
        assert _rel(fnd["range"][0], lo, 0.01) and _rel(fnd["range"][1], hi, 0.01), (fnd, lo, hi)
        ok = 1 <= lo and hi <= 20
        assert fnd["ok"] is ok and out["passed"] is ok, (fnd, lo, hi)

    P.postcondition(f, gen, holds, seeds=range(6), min_cases=3)


# ----------------------------------------------------------------------------- crystal_load

def test_crystal_load_matches_series_caps_plus_stray(work):
    """CL = C1*C2/(C1+C2) + stray (default 3 pF), load_pf from the intent or '18pF' in the Value,
    want = load_pf +-15 %. Catches: caps added in parallel (C1+C2), stray forgotten, the load in the
    Value not read."""
    def gen(rng):
        return {"c1": rng.choice(_CAPS_PF), "c2": rng.choice(_CAPS_PF), "load": rng.choice([8, 12.5, 18, 20]),
                "where": rng.choice(["intent", "value"]), "stray": rng.choice([None, 2.0, 5.0])}

    def f(c):
        sch = _new(work)
        value = f"16MHz {c['load']:g}pF" if c["where"] == "value" else "16MHz"
        _crystal(sch, c["c1"], c["c2"], value=value)
        y = {}
        if c["where"] == "intent":
            y["load_pf"] = c["load"]
        if c["stray"] is not None:
            y["stray_pf"] = c["stray"]
        return _one(_D().check_design(sch, {"crystals": {"Y1": y}} if y else {}), "crystal_load", "Y1")

    def ref(c):
        a, b = _val(c["c1"]) * 1e12, _val(c["c2"]) * 1e12
        return a * b / (a + b) + (3.0 if c["stray"] is None else c["stray"]), c["load"]

    def close(got, want):
        cl, load = want
        assert got["unit"] == "pF", got
        assert _rel(got["want"][0], load * 0.85, 1e-3) and _rel(got["want"][1], load * 1.15, 1e-3), got
        return _rel(got["value"], cl, 0.002)

    P.matches_reference(f, ref, gen, eq=close, seeds=range(5))


def test_crystal_without_load_is_a_need(work):
    """No load_pf anywhere: the crystal goes in `needs` and the design neither fails nor passes. Catches: a
    default load_pf invented, or a crystal failing the board for missing data."""
    def gen(rng):
        return {"c1": rng.choice(_CAPS_PF), "c2": rng.choice(_CAPS_PF)}

    def f(c):
        sch = _new(work)
        _crystal(sch, c["c1"], c["c2"], value="16MHz")
        return _D().check_design(sch, None)

    def holds(c, out):
        assert any(n["check"] == "crystal_load" and n["part"] == "Y1" for n in out["needs"]), out
        assert not [x for x in _find(out, "crystal_load", "Y1") if not x["ok"]], out
        assert out["passed"] is None and out["why"], out

    P.postcondition(f, gen, holds, seeds=range(2))


# ----------------------------------------------------------------------------- filter_corner

def test_filter_corner_matches_one_over_two_pi_rc(work):
    """f = 1/(2*pi*R*C) at the net named in intent filters, and nothing for an RC on a net that is
    not named. Catches: the 2*pi forgotten (rad/s), R or C read in the wrong unit, every RC in the
    schematic reported."""
    def gen(rng):
        return {"r": rng.choice(_E24[10:]), "c": rng.choice(["1n", "2.2n", "10n", "47n", "100n", "1u"])}

    def f(c):
        sch = _new(work)
        _rc(sch, "FILT", c["r"], c["c"], "R1", "C1", 60)
        _rc(sch, "OTHER", "10k", "100n", "R2", "C2", 110)
        fc = 1 / (2 * math.pi * _val(c["r"]) * _val(c["c"]))
        out = _D().check_design(sch, {"filters": {"FILT": f"{fc:.6g}±50%"}})
        got = _find(out, "filter_corner")
        assert len(got) == 1, f"one filter is listed in the intent, got {got}"
        return got[0]

    def ref(c):
        return 1 / (2 * math.pi * _val(c["r"]) * _val(c["c"]))

    def close(got, want):
        assert got["unit"] == "Hz", got
        assert "R1" in got["parts"] and "C1" in got["parts"], got
        assert got["ok"] is True, got
        return _rel(got["value"], want, 0.002)

    P.matches_reference(f, ref, gen, eq=close, seeds=range(4))


def test_filter_corner_counts_every_resistor_the_capacitor_sees(work):
    """A divider with a capacitor, or a line with a pull-up and one: the capacitor sees the resistors in parallel, f = 1/(2 pi (R1||R2) C).
    Catches: the resistor to ground left out (15.9 Hz passed for 74.9), or one to a supply refused."""
    def gen(rng):
        return {"r1": rng.choice(_E24[20:]), "r2": rng.choice(_E24[20:]), "c": rng.choice(["1n", "10n", "100n"]), "to": rng.choice(["GND", "+3V3"]),
                "from": rng.choice(["+12V", "IN"])}

    def f(c):
        sch = _new(work)
        SC.add_symbol(sch, "Device:R", 60, 60, ref="R1", value=c["r1"], footprint=_RFP)
        SC.add_symbol(sch, "Device:R", 100, 60, ref="R2", value=c["r2"], footprint=_RFP)
        SC.add_symbol(sch, "Device:C", 60, 100, ref="C1", value=c["c"], footprint=_CFP)
        (SC.connect_power if c["from"] == "+12V" else SC.label_pin)(sch, "R1.1", c["from"])
        for pin in ("R1.2", "R2.1", "C1.1"):
            SC.label_pin(sch, pin, "FILT")
        SC.connect_power(sch, "R2.2", c["to"])
        SC.connect_power(sch, "C1.2", "GND")
        return _one(_D().check_design(sch, {"filters": {"FILT": [0, 1e9]}}), "filter_corner")

    def ref(c):
        a, b, cap = _val(c["r1"]), _val(c["r2"]), _val(c["c"])
        return [(1 / a + 1 / b) / (2 * math.pi * cap), (1 / a + 1 / b) / 1.01 / (2 * math.pi * cap * 1.1 if cap > 1e-9 else 2 * math.pi * cap * 1.05)]

    def close(got, want):
        assert {"R1", "R2", "C1"} == set(got["parts"]), got
        return _rel(got["value"], want[0], 1e-4) and _rel(got["range"][0], want[1], 1e-4)
    P.matches_reference(f, ref, gen, eq=close, seeds=range(4))


# ----------------------------------------------------------------------------- worst_case

def test_worst_case_divider_matches_analytic_corners(work):
    """min = Vmin*R2(1-t2)/(R1(1+t1)+R2(1-t2)), max = Vmax*R2(1+t2)/(R1(1-t1)+R2(1+t2)) from
    ngspice corners, nominal between them. Catches: rails held at nominal, both resistors moved the
    same way (the corners cancel), per-ref tolerance ignored, nominal outside its own range."""
    def gen(rng):
        vnom = rng.choice([5.0, 12.0, 24.0])
        return {"r1": rng.choice(_E24[12:]), "r2": rng.choice(_E24[12:]), "vnom": vnom,
                "vmin": vnom * rng.choice([0.9, 0.95, 1.0]), "vmax": vnom * rng.choice([1.0, 1.05, 1.1]),
                "t": rng.choice(["1%", "2%", "5%"]), "t2": rng.choice([None, "0.5%", "10%"])}

    def f(c):
        sch = _new(work)
        _divider(sch, "VBUS", c["r1"], c["r2"])  # power:VBUS has no voltage in its name
        tol = {"R": c["t"]}
        if c["t2"]:
            tol["R2"] = c["t2"]
        intent = {"rails": {"VBUS": {"nom": c["vnom"], "min": c["vmin"], "max": c["vmax"]}},
                  "nets": {"MID": [0, c["vmax"]]}, "tolerance": tol}
        return _D().worst_case(sch, intent)

    def ref(c):
        t1 = float(c["t"][:-1]) / 100
        t2 = float((c["t2"] or c["t"])[:-1]) / 100
        return _divider_corners(c["vmin"], c["vnom"], c["vmax"], _val(c["r1"]), _val(c["r2"]), t1, t2), t1, t2

    def close(got, want):
        (lo, nom, hi), t1, t2 = want
        m = got["nets"]["MID"]
        assert _rel(got["tolerances"]["R1"], t1, 1e-6) and _rel(got["tolerances"]["R2"], t2, 1e-6), got["tolerances"]
        assert m["min"] <= m["nominal"] <= m["max"], m
        assert _rel(m["nominal"], nom, 0.005), (m, nom)
        assert m["ok"] is True and got["passed"] is True, got
        return _rel(m["min"], lo, 0.002) and _rel(m["max"], hi, 0.002)

    P.matches_reference(f, ref, gen, eq=close, seeds=range(4))


def test_tolerance_comes_from_the_right_place(work):
    """R1's tolerance from: the default (1 %), intent tolerance.R, intent tolerance.R1, a Value
    like '10k 5%', or a Tolerance field; R2 stays at the class default. Catches: a per-ref or
    per-part tolerance ignored, a per-ref entry leaking onto the whole class."""
    def gen(rng):
        return rng.choice([("default", 0.01, 0.01), ("class", 0.02, 0.02), ("ref", 0.05, 0.01),
                           ("value", 0.05, 0.01), ("field", 0.005, 0.01)])

    def f(c):
        sch = _new(work)
        _divider(sch, "+5V", "10k", "10k")
        intent = {"nets": {"MID": [0, 5]}}
        if c[0] == "class":
            intent["tolerance"] = {"R": "2%"}
        elif c[0] == "ref":
            intent["tolerance"] = {"R1": "5%"}
        elif c[0] == "value":
            SC.set_symbol_field(sch, "R1", "Value", "10k 5%")
        elif c[0] == "field":
            SC.set_symbol_field(sch, "R1", "Tolerance", "0.5%")
        return _D().worst_case(sch, intent)["tolerances"]

    def holds(c, tols):
        assert _rel(tols["R1"], c[1], 1e-6), (c, tols)
        assert _rel(tols["R2"], c[2], 1e-6), (c, tols)

    P.postcondition(f, gen, holds, seeds=range(5))


def test_adc_headroom_against_the_worst_case_max(work):
    """VBUS 36-60 V (48 nominal) divided into SENSE for a 3.3 V ADC: ok exactly when the analytic
    worst-case max (60 V, R1 low, R2 high) is <= 3.3. Cases near 3.3 are skipped. Catches: headroom
    judged at the nominal 48 V, tolerances left out, a failing ADC not failing the run."""
    def gen(rng):
        c = {"r1": rng.choice(["100k", "120k", "150k", "180k", "220k"]),
             "r2": rng.choice(["4.7k", "5.6k", "6.8k", "8.2k", "10k"])}
        hi = _divider_corners(36, 48, 60, _val(c["r1"]), _val(c["r2"]), 0.01, 0.01)[2]
        if abs(hi - 3.3) < 0.03:
            return P.SKIP
        return c

    def f(c):
        sch = _new(work)
        _divider(sch, "VBUS", c["r1"], c["r2"], net="SENSE")
        return _D().worst_case(sch, {"rails": {"VBUS": {"nom": 48, "min": 36, "max": 60}},
                                     "adc": {"SENSE": {"full_scale": 3.3}}})

    def holds(c, out):
        hi = _divider_corners(36, 48, 60, _val(c["r1"]), _val(c["r2"]), 0.01, 0.01)[2]
        a = out["adc"]["SENSE"]
        assert _rel(a["max"], hi, 0.003) and a["full_scale"] == 3.3, (a, hi)
        assert a["ok"] is (hi <= 3.3), (a, hi)
        assert out["passed"] is (hi <= 3.3), out

    P.postcondition(f, gen, holds, seeds=range(5), min_cases=3)


def test_adc_input_below_ground_fails(work):
    """A sensor that swings from vmin to 3 V, divided into an ADC: a converter reads 0 V to its full scale, and a pin more than
    a little below ground draws current through its clamp. ok only when the lowest the pin gets, vmin times the largest share
    of the divider, is not under 0. Catches: only the top of the range judged, the lowest not given."""
    def gen(rng):
        return {"vmin": rng.choice([-5.0, -0.5, -0.1, 0.0, 0.4]), "r1": rng.choice(["10k", "47k"]), "r2": rng.choice(["10k", "22k"])}

    def check(c):
        sch = _new(work)
        _divider(sch, "VBUS", c["r1"], c["r2"], net="SENSE")
        out = _D().worst_case(sch, {"rails": {"VBUS": {"nom": 1.0, "min": c["vmin"], "max": 3.0}}, "adc": {"SENSE": {"full_scale": 3.3}}})
        r1, r2, a = 1e3 * float(c["r1"][:-1]), 1e3 * float(c["r2"][:-1]), out["adc"]["SENSE"]
        shares = [r2 * (1 + t) / (r1 * (1 - t) + r2 * (1 + t)) for t in (0.01, -0.01)]
        low = min(c["vmin"] * s for s in shares)
        assert abs(a["min"] - low) < 0.003 * abs(low) + 1e-4, (a, low)
        assert a["ok"] is out["passed"] is (c["vmin"] >= 0), (c, a)
    P.for_all(gen, check, seeds=range(8))


def test_a_part_between_two_rails_is_judged_at_its_true_corners(work):
    """VBUS -> R1 -> MID -> R2 -> +5V: whichever rail is the higher decides which way a resistor's tolerance hurts, and with rails
    that overlap that changes between the lowest and the highest corner. Against every combination of the four edges.
    Catches: the bad edge of each part taken at the nominal voltages only (up to a few per cent short of the worst)."""
    import itertools

    def gen(rng):
        return {"v": sorted(rng.uniform(1, 9) for _ in range(3)), "w": sorted(rng.uniform(3, 7) for _ in range(3)),
                "r1": rng.choice([10e3, 47e3]), "r2": rng.choice([10e3, 22e3]), "t": rng.choice([0.01, 0.05, 0.1])}

    def check(c):
        sch = _new(work)
        SC.add_symbol(sch, "Device:R", 60, 60, ref="R1", value=f"{c['r1'] / 1e3:g}k", footprint=_RFP)
        SC.add_symbol(sch, "Device:R", 60, 100, ref="R2", value=f"{c['r2'] / 1e3:g}k", footprint=_RFP)
        SC.connect_power(sch, "R1.1", "VBUS")
        SC.connect_power(sch, "R2.2", "+5V")
        SC.label_pin(sch, "R1.2", "MID")
        SC.label_pin(sch, "R2.1", "MID")
        rail = lambda v: {"min": v[0], "nom": v[1], "max": v[2]}       # noqa: E731
        got = _D().worst_case(sch, {"rails": {"VBUS": rail(c["v"]), "+5V": rail(c["w"])}, "tolerance": {"R": c["t"]},
                                    "nets": {"MID": [0, 10]}})["nets"]["MID"]
        t = c["t"]
        all_ = [(a * r2 + b * r1) / (r1 + r2) for a, b, r1, r2 in itertools.product(
            (c["v"][0], c["v"][2]), (c["w"][0], c["w"][2]), (c["r1"] * (1 - t), c["r1"] * (1 + t)), (c["r2"] * (1 - t), c["r2"] * (1 + t)))]
        assert _rel(got["min"], min(all_), 1e-4) and _rel(got["max"], max(all_), 1e-4), (got, min(all_), max(all_))
    P.for_all(gen, check, seeds=range(12))


# ----------------------------------------------------------------------------- hostile intents

def _hostile(work):
    garbage = work / "garbage.json"
    garbage.write_text("{rails: [1, 2,,", encoding="utf-8")
    wrong_top = work / "list.json"
    wrong_top.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    nan = float("nan")
    return [
        "not a dict", 42, [("rails", 1)], {"rails": "+5V"}, {"rails": {"+5V": "five"}},
        {"rails": {"+5V": nan}}, {"rails": {"+5V": {"nom": 5, "min": 6, "max": 4}}},
        {"rails": {"+5V": {"nom": 5}}}, {"rails": {"NOPE": 3.3}}, {"nets": {"MID": "abc"}},
        {"nets": {"MID": [3, 1]}}, {"nets": {"NOPE": 1.0}}, {"nets": {"MID": [1, 2, 3]}},
        {"regulators": {"U9": {"vref": 1.25}}}, {"regulators": {"R1": "x"}},
        {"regulators": {"R1": {"vref": -1}}}, {"leds": {"D9": {"vf": 2}}}, {"leds": {"default": {"vf": nan}}},
        {"crystals": {"Y9": {"load_pf": 18}}}, {"filters": {"NOPE": "1k±10%"}}, {"filters": {"MID": "abc"}},
        {"adc": {"MID": {"full_scale": -3.3}}}, {"adc": {"MID": 3.3}}, {"tolerance": {"R": "-1%"}},
        {"tolerance": {"R": "abc%"}}, {"tolerance": {"R": nan}}, {"tolerance": {"R9": "1%"}},
        {"tolerance": {"R": "150%"}}, {"unknown_key": 1}, {"nets": {f"N{i}": 1.0 for i in range(5000)}},
        {"rails": {"+5V": 1e308}}, {"nets": {"MID": "2.5±"}},
        str(work / "missing.json"), str(garbage), str(wrong_top), {"rails": None}, {"tolerance": []},
    ]


def test_hostile_intents_never_crash(work):
    """load_intent, check_design and worst_case raise only ValueError, TypeError, KeyError or
    FileNotFoundError on hostile intents. Catches: an AttributeError on a str where a dict was
    expected, NaN reaching ngspice, a JSONDecodeError escaping as something else, a crash deep in
    the simulator on a 5000-net dict."""
    sch = _new(work)
    _divider(sch, "+5V", "10k", "10k")
    cases = _hostile(work)
    fns = [lambda i: _D().load_intent(i, sch), lambda i: _D().check_design(sch, i), lambda i: _D().worst_case(sch, i)]

    def gen(rng):
        return rng.randrange(len(fns)), cases[rng.randrange(len(cases))]

    P.never_crashes(lambda c: fns[c[0]](c[1]), gen, allowed=ALLOWED, seeds=range(30))


def test_load_intent_refuses_bad_shapes(work):
    """Every clearly wrong intent is refused, not quietly accepted: wrong types, NaN, negative or
    unparsable tolerances, unknown nets and refs, a missing or garbage file. Catches: a typo in a
    net name silently checking nothing, a negative tolerance shrinking the worst case."""
    sch = _new(work)
    _divider(sch, "+5V", "10k", "10k")
    maybe_fine = ({"rails": {"+5V": {"nom": 5}}}, {"tolerance": {"R": "150%"}}, {"rails": {"+5V": 1e308}},
                  {"adc": {"MID": 3.3}}, {"rails": None})
    bad = [c for c in _hostile(work) if c not in maybe_fine]

    def check(c):
        try:
            _D().load_intent(c, sch)
        except ALLOWED:
            return
        raise AssertionError(f"accepted {str(c)[:120]}")

    P.for_all(lambda rng: bad[rng.randrange(len(bad))], check, seeds=range(40))


def test_good_intent_loads_from_dict_and_file(work):
    """A well-formed intent loads the same from a dict and from a JSON file path, and None reads
    intent.json beside the schematic. Catches: the file path treated as a net name, None not
    looking for intent.json."""
    sch = _new(work)
    _divider(sch, "+5V", "10k", "10k")
    intent = {"rails": {"+5V": {"nom": 5, "min": 4.75, "max": 5.25}}, "nets": {"MID": "2.5±5%"},
              "tolerance": {"R": "1%", "R2": "5%"}}

    def gen(rng):
        return rng.choice(["dict", "file", "none"])

    def f(c):
        if c == "dict":
            return _D().load_intent(intent, sch)
        p = (work / "x.json") if c == "file" else (Path(sch).parent / "intent.json")
        p.write_text(json.dumps(intent), encoding="utf-8")
        try:
            return _D().load_intent(str(p) if c == "file" else None, sch)
        finally:
            p.unlink()

    P.matches_reference(f, lambda c: _D().load_intent(intent, sch), gen, seeds=range(4))


# ----------------------------------------------------------------------------- determinism

def test_check_design_is_deterministic(work):
    """Twice on the same board gives the same dict, findings in the same order. Catches: findings
    ordered by set or dict iteration of something unstable, a temp path leaking into the output."""
    sch = _new(work)
    _regulator(sch, "+12V", "240", "2k", x=60)
    _led(sch, "+5V", "330", value="green", rref="R4", dref="D1", x=160)
    SC.add_symbol(sch, "Device:Crystal", 210, 60, ref="Y1", value="16MHz 18pF", footprint="Crystal:Crystal_HC49-U_Vertical")
    SC.add_symbol(sch, "Device:C", 200, 100, ref="C1", value="27p", footprint=_CFP)
    SC.add_symbol(sch, "Device:C", 225, 100, ref="C2", value="27p", footprint=_CFP)
    SC.label_pin(sch, "Y1.1", "XIN")
    SC.label_pin(sch, "Y1.2", "XOUT")
    SC.label_pin(sch, "C1.1", "XIN")
    SC.label_pin(sch, "C2.1", "XOUT")
    SC.connect_power(sch, "C1.2", "GND")
    SC.connect_power(sch, "C2.2", "GND")

    def gen(rng):
        return rng.choice([None, {"regulators": {"U1": {"vref": 1.25}}, "tolerance": {"R": "5%"}}])

    P.deterministic(lambda i: _D().check_design(sch, i), gen, seeds=range(2))


# ----------------------------------------------------------------------------- driven LED, oscillator start-up

def test_led_with_a_driven_end_uses_its_output_level(work):
    """An LED's cathode on a pin that sinks it (leds.D1.cathode_v, the pin's VOL range) or anode on a
    pin that drives it (anode_v): I = (Va − Vf − Vk) / R, the worst case over those ranges, Vf ± vf_tol
    and R ± 1 %. Without either level on a net with no known voltage, the LED is a need naming the
    key to give. Catches: the given level ignored (cathode taken as 0 V), its range not widening
    the worst case, a need that doesn't say what to give."""
    for end, lv, ref_k in (("cathode_v", [0.0, 0.4], None), ("anode_v", [2.9, 3.3], None)):
        sch = _new(work)
        SC.add_symbol(sch, "Device:R", 60, 60, ref="R3", value="470", footprint=_RFP)
        SC.add_symbol(sch, "Device:LED", 60, 100, ref="D1", value="LED", footprint="LED_SMD:LED_0805_2012Metric")
        SC.add_symbol(sch, "Connector_Generic:Conn_01x01", 100, 100, ref="J1", value="PIN",
                      footprint="Connector_PinHeader_2.54mm:PinHeader_1x01_P2.54mm_Vertical")
        if end == "cathode_v":      # +3V3 -> R3 -> D1 A, D1 K on the pin
            SC.connect_power(sch, "R3.1", "+3V3")
            SC.label_pin(sch, "R3.2", "LED_A")
            SC.label_pin(sch, "D1.2", "LED_A")
            SC.label_pin(sch, "D1.1", "PIN")
        else:                       # the pin -> R3 -> D1 A, D1 K to GND
            SC.label_pin(sch, "R3.1", "PIN")
            SC.label_pin(sch, "R3.2", "LED_A")
            SC.label_pin(sch, "D1.2", "LED_A")
            SC.connect_power(sch, "D1.1", "GND")
        SC.label_pin(sch, "J1.1", "PIN")
        need = _D().check_design(sch, {"leds": {"D1": {"vf": 2.0, "vf_tol": 0.1}}})
        assert [(n["check"], n["part"]) for n in need["needs"]] == [("led_current", "D1")], need
        assert end in need["needs"][0]["why"] and not _find(need, "led_current"), need
        out = _D().check_design(sch, {"leds": {"D1": {"vf": 2.0, "vf_tol": 0.1, end: lv}}})
        va, vk = ((3.3, 3.3, 3.3), (0.2, 0.0, 0.4)) if end == "cathode_v" else ((3.1, 2.9, 3.3), (0, 0, 0))
        f = _one(out, "led_current", "D1")
        assert _rel(f["value"], (va[0] - 2.0 - vk[0]) / 470 * 1e3, 1e-4), f
        assert _rel(f["range"][0], (va[1] - 2.1 - vk[2]) / (470 * 1.01) * 1e3, 1e-4), f
        assert _rel(f["range"][1], (va[2] - 1.9 - vk[1]) / (470 * 0.99) * 1e3, 1e-4), f


def test_crystal_start_up_margin_follows_an2867(work):
    """gm / gm_crit with gm_crit = 4 · ESR · (2π f)² · (C0 + CL)², f from freq_mhz or the Value,
    CL = series load caps + stray, want ≥ 5 (or min_margin); the worst case over CL's corners.
    Any of ESR, C0, gm missing is a need naming it. Catches: (2π f) not squared, C0 left out, the
    margin compared the wrong way, a default ESR invented."""
    def gen(rng):
        return {"c": rng.choice(_CAPS_PF), "esr": rng.choice([30, 60, 100, 150]), "c0": rng.choice([3, 5, 7]),
                "gm": rng.choice([5, 10, 25]), "mhz": rng.choice([8, 16, 25]), "where": rng.choice(["value", "intent"])}

    def f(c):
        sch = _new(work)
        _crystal(sch, c["c"], c["c"], value=f"{c['mhz']}MHz" if c["where"] == "value" else "XTAL")
        y = {"load_pf": 20, "esr_ohm": c["esr"], "c0_pf": c["c0"], "gm_ma_v": c["gm"]}
        if c["where"] == "intent":
            y["freq_mhz"] = c["mhz"]
        return _D().check_design(sch, {"crystals": {"Y1": y}})

    def holds(c, out):
        cap = _val(c["c"]) * 1e12
        m = lambda cl: c["gm"] * 1e-3 / (4 * c["esr"] * (2 * math.pi * c["mhz"] * 1e6) ** 2 * ((c["c0"] + cl) * 1e-12) ** 2)  # noqa: E731
        cl, cl_lo, cl_hi = cap / 2 + 3, cap * 0.95 / 2 + 3, cap * 1.05 / 2 + 3      # small caps: 5 %
        fnd = _one(out, "osc_margin", "Y1")
        assert _rel(fnd["value"], m(cl), 1e-3), (fnd, m(cl))
        assert _rel(fnd["range"][0], m(cl_hi), 1e-3) and _rel(fnd["range"][1], m(cl_lo), 1e-3), fnd
        assert fnd["want"][0] == 5 and fnd["ok"] is (m(cl_hi) >= 5), fnd

    P.postcondition(f, gen, holds, seeds=range(6), min_cases=5)
    sch = _new(work)
    _crystal(sch, "22p", "22p", value="XTAL")
    out = _D().check_design(sch, {"crystals": {"Y1": {"load_pf": 12, "esr_ohm": 60, "c0_pf": 5}}})
    why = [n["why"] for n in out["needs"] if n["check"] == "osc_margin"]
    assert len(why) == 1 and "gm_ma_v" in why[0] and "freq_mhz" in why[0] and "esr" not in why[0], out
    assert not _find(out, "osc_margin"), out
    out = _D().check_design(sch, {"crystals": {"Y1": {"load_pf": 12, "c0_pf": 5, "gm_ma_v": 10, "freq_mhz": 8}}})
    why = [n["why"] for n in out["needs"] if n["check"] == "osc_margin"]
    assert len(why) == 1 and "esr_ohm" in why[0] and not _find(out, "osc_margin"), out


def test_check_board_passes_every_intent_key_on_unchanged(work):
    """check_board loads the intent once, then hands it back in intent form to check_design,
    worst_case and check_stress: load_intent(raw_intent(it)) must give the same intent, for every
    intent key (rail ranges, LED levels, I2C capacitance, tolerances, stress loads; cb_pf 23, which
    pF -> F -> pF doesn't give back exactly). Each key carries a value here, so one handed back
    empty fails. Catches: a key left out or emptied (its checks silently become needs), a loaded
    value handed back that load_intent can't read again (the section can't run)."""
    D = _D()
    sch = _new(work)
    _crystal(sch, "22p", "22p", value="8MHz", x=140)
    SC.add_symbol(sch, "Device:R", 60, 60, ref="R3", value="470", footprint=_RFP)
    SC.add_symbol(sch, "Device:LED", 60, 100, ref="D1", value="LED", footprint="LED_SMD:LED_0805_2012Metric")
    SC.connect_power(sch, "R3.1", "+3V3")
    SC.label_pin(sch, "R3.2", "LED_A")
    SC.label_pin(sch, "D1.2", "LED_A")
    SC.label_pin(sch, "D1.1", "PIN")
    raw = {"rails": {"+3V3": {"nom": 3.3, "min": 3.2, "max": 3.4}}, "nets": {"LED_A": [1.5, 3.3]},
           "regulators": {"R3": {"vref": 1.25, "vref_tol": "1%", "want": "3.3±5%"}},
           "leds": {"default": {"vf": 2.0, "vf_tol": 0.2}, "D1": {"vf": 1.9, "cathode_v": [0, 0.4]}},
           "crystals": {"Y1": {"load_pf": 12, "stray_pf": 3, "want": "±15%", "esr_ohm": 60, "c0_pf": 5,
                               "gm_ma_v": 10}},
           "i2c": {"PIN": {"mode": "fast", "cb_pf": 23}}, "usb": {"rd_tol": "10%"},
           "filters": {"LED_A": "1k±10%"}, "adc": {"LED_A": {"full_scale": 3.3}},
           "tolerance": {"R": "1%", "R3": "5%"}, "loads": {"LED_A": 0.002}, "sources": ["LED_A"],
           "parts": {"R3": {"p_max": 0.125}}, "derating": {"cap_voltage_ceramic": 0.8},
           "ambient_c_max": 60, "copper": {"temp_rise_c": 20, "drop_max": 0.05, "feeds": {"+3V3": "R3"}},
           "signals": {"allow_tied": {"Y1": ["1", "2"]}, "pulled_internally": ["PIN"]}}
    it = D.load_intent(raw, sch)
    assert all(it[k] not in ({}, [], None) for k in raw), [k for k in raw if it[k] in ({}, [], None)]
    back = D.raw_intent(it)
    assert set(back) >= {k for k in raw}, sorted(set(raw) - set(back))
    again = D.load_intent(back, sch)
    assert {k: again[k] for k in raw if again[k] != it[k]} == {}, (again, it)
    assert again == it, (again, it)


def test_worst_case_checks_a_range_on_a_net_brought_out_to_a_header(work):
    """A divider's midpoint that also goes to a header pin, with a range in intent nets: worst_case
    still works it out (with nothing plugged in) over the resistors' tolerance, so a corner outside
    the range fails though the nominal is inside. Catches: the header net taken as driven from off
    the board and its range left unchecked."""
    D = _D()
    sch = _new(work)
    for i, (ref, a, b) in enumerate((("R1", "+5V", "MID"), ("R2", "MID", "GND"))):
        SC.add_symbol(sch, "Device:R", 60 + 30 * i, 60, ref=ref, value="10k", footprint=_RFP)
        for pin, n in (("1", a), ("2", b)):
            (SC.connect_power if n.startswith("+") or n == "GND" else SC.label_pin)(sch, f"{ref}.{pin}", n)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x02", 120, 60, ref="J1", value="IN",
                  footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical")
    SC.label_pin(sch, "J1.1", "MID")
    SC.connect_power(sch, "J1.2", "GND")
    for want, ok in (([2.4, 2.6], True), ([2.49, 2.6], False)):
        out = D.worst_case(sch, {"nets": {"MID": want}, "tolerance": {"R": "1%"}})
        m = out["nets"]["MID"]
        assert _rel(m["nominal"], 2.5, 1e-3) and _rel(m["min"], 2.475, 1e-3), m
        assert m["ok"] is ok and out["passed"] is ok, out


def test_buck_with_a_vsense_pin_and_an_rc_network_on_it_is_checked(work):
    """Catches: a TPS5430's output divider never checked. Its feedback pin is named VSENSE (TI's name),
    not FB, so the regulator was skipped with no finding and no need, although the Vref table knows
    the part; and the compensation network on that pin (470 ohm in series with a cap to ground, no DC
    current) must not count as a third divider resistor. Vout = 1.221 * (1 + 12k / 3.9k) = 4.978 V."""
    sch = _new(work)
    SC.add_symbol(sch, "Regulator_Switching:TPS5430DDA", 80, 60, ref="U1", value="TPS5430DDAR",
                  footprint="Package_SO:TI_SO-PowerPAD-8_ThermalVias")
    for ref, val, x, y in (("R1", "12k", 120, 50), ("R2", "3.9k", 120, 90), ("R3", "470", 150, 90)):
        SC.add_symbol(sch, "Device:R", x, y, ref=ref, value=val, footprint=_RFP)
    SC.add_symbol(sch, "Device:C", 150, 130, ref="C1", value="100n", footprint=_CFP)
    SC.connect_power(sch, "U1.7", "+12V")
    SC.connect_power(sch, "R1.1", "+5V")
    for p in ("U1.4", "R1.2", "R2.1", "R3.1"):
        SC.label_pin(sch, p, "VSENSE")
    SC.label_pin(sch, "R3.2", "COMP_RC")
    SC.label_pin(sch, "C1.1", "COMP_RC")
    for p in ("R2.2", "C1.2", "U1.6"):
        SC.connect_power(sch, p, "GND")
    got = _one(_D().check_design(sch, {}), "regulator_output", "U1")
    assert abs(got["value"] - 1.221 * (1 + 12 / 3.9)) < 0.002 and got["ok"], got


def test_discrete_regulator_named_by_its_fb_net(work):
    """A discrete regulator (comparator loop, TL431 reference) has no FB pin, so its divider was never
    found and the output set point went unchecked without a word. regulators.<ref>.fb names the net:
    the finding is Vref*(1+Rtop/Rbot) over every tolerance corner, for the part the intent names.
    Catches: the fb key refused or ignored, the divider read the wrong way round, a net that is not
    in the schematic accepted silently. Found on the discrete buck converter."""
    from kicad_mcp.design import netlist_design as ND
    for i, (rt, rb) in enumerate((("10.2k", "10k"), ("15k", "4.7k"))):
        t = ("U1 Comparator:LM393 LM393 SOIC8\nU2 Reference_Voltage:TL432DBZ CJ431 SOT23\n"
             f"R1 R 2.7k 0603\nR2 R {rt} 0603\nR3 R {rb} 0603\nC1-C2 C 10n 0603\n"
             "VIN: U1.V+ R1.1\nGND: U1.V- U2.A R3.2 C1.2\nREF: R1.2 U2.REF U2.K U1.3 U1.5\n"
             "FB: U1.2 U1.6 R2.2 R3.1 C1.1\n+5V~GND: C2\n+5V: R2.1\nNC: U1.1 U1.7\n")
        sch = ND.design_from_netlist(str(work / f"disc{i}"), "d", t, pcb=False)["sch"]
        assert not _find(_D().check_design(sch, {}), "regulator_output"), "no FB pin: nothing to find"
        out = _D().check_design(sch, {"rails": {"+5V": 5},
                                      "regulators": {"U1": {"fb": "FB", "vref": 2.495, "vref_tol": "0.5%"}}})
        fnd = _one(out, "regulator_output", "U1")
        Rt, Rb = _val(rt), _val(rb)
        assert _rel(fnd["value"], 2.495 * (1 + Rt / Rb), 0.002), fnd
        lo = 2.495 * 0.995 * (1 + Rt * 0.99 / (Rb * 1.01))     # FB form: Vref across the bottom resistor
        hi = 2.495 * 1.005 * (1 + Rt * 1.01 / (Rb * 0.99))
        assert _rel(fnd["range"][0], lo, 0.005) and _rel(fnd["range"][1], hi, 0.005), (fnd, lo, hi)
        assert set(fnd["parts"]) == {"U1", "R2", "R3"}, fnd
    try:
        _D().check_design(sch, {"regulators": {"U1": {"fb": "NOPE", "vref": 2.495}}})
    except KeyError as e:
        assert "NOPE" in str(e)
    else:
        raise AssertionError("an fb net that is not in the schematic must be refused")


def test_intent_text_is_read_as_people_write_it(work):
    """Through every reader that load_intent hands _num to. Catches: '1M' or '8MHz' read by SPICE's rule as milli, so
    a wrong goal looks met, and a prefix lost on a key that is named after its unit."""
    sch = _new(work)
    _divider(sch, "+5V", "10k", "10k")
    SC.add_symbol(sch, "Device:Crystal", 200, 60, ref="Y1", value="8MHz")
    it = _D().load_intent({
        "rails": {"+5V": "5 V"}, "nets": {"MID": "2500mV±100mV"}, "filters": {"MID": "1M±10%"},
        "regulators": {"R1": {"vref": "800m"}}, "adc": {"MID": {"full_scale": "3.3V"}},
        "leds": {"default": {"vf": "2.1V", "min_ma": "500uA", "max_ma": "20mA"}},
        "crystals": {"Y1": {"load_pf": "18pF", "freq_mhz": "8MHz", "esr_ohm": "0.1k", "gm_ma_v": "25 mA/V", "c0_pf": 7}},
        "loads": {"+5V": "250mA"}, "parts": {"R1": {"v_abs": "4 V"}}, "ambient_c_max": "50 °C",
        "copper": {"temp_rise_c": "10", "drop_max": "50m"}, "i2c": {"MID": {"cb_pf": "50p"}},
        "environment": {"temp_c": ["-20", "70"], "esd_kv": "8kV"}}, sch)

    def near(got, want):
        assert abs(got - want) <= 1e-9 * abs(want), (got, want)
    near(it["rails"]["+5V"][0], 5)
    for got, want in zip(it["nets"]["MID"] + it["filters"]["MID"], (2.4, 2.6, 0.9e6, 1.1e6)):
        near(got, want)
    y, led = it["crystals"]["Y1"], it["leds"]["default"]
    for got, want in ((it["regulators"]["R1"]["vref"], 0.8), (led["min_ma"], 0.5), (led["max_ma"], 20), (y["load_pf"], 18),
                      (y["freq_mhz"], 8), (y["esr_ohm"], 100), (y["gm_ma_v"], 25), (y["c0_pf"], 7),
                      (it["copper"]["drop_max"], 0.05), (it["i2c"]["MID"]["cb_pf"], 50), (it["environment"]["esd_kv"], 8)):
        near(got, want)
    for key, text, want in (
            ("analog.startup.stop_ms", "20ms", 20), ("analog.startup.settle['OUT'].by_ms", "5 ms", 5), ("analog.noise['N'].max_uv", "50uV", 50),
            ("analog.noise['N'].extra_uv['OUT']", "5uV", 5), ("analog.clamp['C'].linear_err_mv", "1mV", 1),
            ("analog.noise['N'].max_uvpp", "0.3mV", 300), ("analog.clamp['C'].max_ma['R1']", "5mA", 5),
            ("analog.startup.rails['+5V'].rise_ms", "1ms", 1), ("copper.drop_max", "3%", 0.03), ("parts['U1'].eff", "90%", 0.9),
            ("parts['U1'].fsw", "1.4MHz", 1.4e6), ("parts['U1'].theta_ja", "50 °C/W", 50), ("parts['U1'].tj_max", "125 degC", 125),
            ("rails['+3V3']", "3V3", 3.3), ("parts['R1'].r", "0R1", 0.1), ("parts['R1'].r", "80R", 80), ("parts['R1'].r", "10M", 1e7),
            ("crystals['Y1'].gm_ma_v", "25 mS", 25),
            ("analog.models['U1'].noise_nv", "120nV", 120), ("analog.models['U1'].noise_nv", "0.12uV", 120),
            ("derating['theta_ja_scale']", "120%", 1.2), ("derating['cap_ripple']", "80%", 0.8), ("derating['tj_margin_c']", "25 °C", 25),
            ("nets['A']", "-3V3", -3.3), ("parts['U1'].i_max", "1A5", 1.5), ("parts['D1'].esd_kv", "2000V", 2), ("parts['D1'].esd_kv", "±8kV", 8),
            ("parts['D1'].esd_kv", 30, 30), ("parts['U1'].vout_tc", "100ppm/°C", 1e-4), ("parts['U1'].vout_tc", "-50 ppm", -5e-5),
            ("parts['U1'].vout_tc", "0.01%", 1e-4), ("parts['Q1'].vgs_max", "±12V", 12), ("parts['U1'].tj_max", "150 ℃", 150),
            ("parts['Q1'].vgs_max", "+/-20V", 20), ("parts['Q1'].vgs_max", "+-20V", 20), ("parts['U1'].vout_tc", "100 PPM/°C", 1e-4),
            ("parts['U1'].vout_tc", "100 ppm/degC", 1e-4), ("analog.models['U1'].noise_nv", "5nV/rt(Hz)", 5),
            ("analog.models['U1'].noise_nv", "4.5nV/√(Hz)", 4.5), ("parts['D1'].vrrm", "15kV", 15e3), ("parts['Q1'].rds_on", "85m", 0.085), ("analog.models['U1'].noise_nv", "120 nV/√Hz", 120),
            ("analog.models['U1'].r_out", "10 mohm", 0.01), ("analog.models['D1'].is", "5nA", 5e-9), ("analog.noise['N'].band", "10kHz", 1e4),
            ("analog.ac['C'].atten_db frequency", "1MHz", 1e6), ("analog.ac['C'].hold['IN']", "1V8", 1.8), ("analog.temperature", "-40°C", -40), ("environment.temp_c", "−20", -20), ("rails['+5V']", "5 VDC", 5),
            ("crystals['Y1'].freq_mhz", "32.768kHz", 0.032768), ("crystals['Y1'].want", "18pF", 18), ("nets['A']", "-50 mV", -0.05)):
        near(_D()._num(text, key), want)
    near(_D()._num("1meg", "x"), 1e6)
    near(_D()._num("1MEG", "x"), 1e6)
    near(_D()._num("4k7", "x"), 4700)
    near(_D()._num("1m", "x"), 1e-3)
    an = _D().load_intent({"analog": {"ac": {"CH": {"in": "+5V", "out": "MID", "f3db": "1.5MHz±10%"}}}}, sch)
    near(an["analog"]["ac"]["CH"]["f3db"][0], 1.35e6)


def test_an_intent_that_cannot_be_meant_is_refused_with_its_text(work):
    """Catches: a 3 MV rail (or, read as milli, a 3 mV one) taken as the goal, and unreadable text half read."""
    sch = _new(work)
    _divider(sch, "+5V", "10k", "10k")
    for text, intent in (("3M", {"rails": {"+5V": "3M"}}), ("3m", {"rails": {"+5V": {"nom": "3m"}}}),
                         ("3 MV", {"nets": {"MID": "3 MV±5%"}}), ("5 volts or so", {"rails": {"+5V": "5 volts or so"}}),
                         ("2.5x", {"nets": {"MID": "2.5x±5%"}}), ("1k2k", {"filters": {"MID": "1k2k"}}),
                         ("2MA", {"loads": {"+5V": "2MA"}}), ("8 MHZ!", {"filters": {"MID": "8 MHZ!"}}),
                         ("5W", {"loads": {"+5V": "5W"}}), ("500MA", {"parts": {"R1": {"i_max": "500MA"}}}),
                         ("500M", {"parts": {"R1": {"i_max": "500M"}}}), ("250MW", {"parts": {"R1": {"p_max": "250MW"}}}),
                         ("1.5 mhz", {"filters": {"MID": "1.5 mhz"}}), ("5%", {"rails": {"+5V": "5%"}})):
        try:
            _D().load_intent(intent, sch)
        except ValueError as e:
            assert repr(text) in str(e), (text, str(e))
        else:
            raise AssertionError(f"accepted {intent}")
    for key, text in (("crystals['Y1'].gm_ma_v", "0.05 MA/V"), ("crystals['Y1'].gm_ma_v", "50M"), ("crystals['Y1'].freq_mhz", "8mhz"),
                      ("derating['tj_margin_c']", "25%"), ("derating['cap_reverse_v']", "10%"), ("derating['tj_margin_c']", "25V"),
                      ("parts['U1'].tj_max", "150K"), ("ambient_c_max", "323K"), ("environment.temp_c", "70K"), ("parts['U1'].i_max", "5W"),
                      ("parts['U1'].v_max", "30A"), ("parts['U1'].vout_tol", "50mV"), ("parts['U1'].i_max", "0.1MA"),
                      ("parts['U1'].i_max", "0.5M"), ("parts['U1'].p_max", "0.1MW"), ("rails['+5V']", "V5"), ("ambient_c_max", "122F"), ("parts['D1'].esd_kv", 2000), ("environment.esd_kv", 8000),
                      ("parts['D1'].clamp amps", "12V"), ("parts['D1'].clamp volts", "1A"), ("parts['U1'].vout_tc", "5V"),
                      ("parts['U1'].vout_tc", "0.3mV"), ("parts['Q1'].rds_on", "85M"), ("analog.models['D1'].is", "5W"),
                      ("analog.models['D1'].rs", "5V"), ("analog.models['D1'].bv", "75A"), ("analog.models['D1'].ibv", "5uV"),
                      ("analog.models['L1'].r_dc", "150mV"), ("analog.models['U1'].volts", "2A5"), ("analog.temperature", "85V"),
                      ("analog.noise['N'].band", "10V"), ("analog.ac['C'].passband", "10V")):
        try:
            _D()._num(text, key)
        except ValueError as e:
            assert repr(text) in str(e)
        else:
            raise AssertionError(f"accepted {key} {text}")


def test_a_clamp_curve_with_its_units_swapped_is_refused(work):
    """[[amps, volts]]: catches '12V' read as 12 A, and a frequency key refused for being no dB."""
    sch = _new(work)
    _divider(sch, "+5V", "10k", "10k")
    it = _D().load_intent({"parts": {"R1": {"clamp": [["1A", "12V"], [16, "18 V"]]}},
                           "analog": {"ac": {"C": {"in": "+5V", "out": "MID", "atten_db": {"1MHz": "20dB"}, "phase_deg": {"10k": [-90, 0]}}}}}, sch)
    assert it["parts"]["R1"]["clamp"] == [[1, 12], [16, 18]] and list(it["analog"]["ac"]["C"]["atten_db"].items()) == [(1e6, 20)]
    for clamp in ([["12V", "1A"]], [[1, "12W"]]):
        try:
            _D().load_intent({"parts": {"R1": {"clamp": clamp}}}, sch)
        except ValueError as e:
            assert "clamp" in str(e)
        else:
            raise AssertionError(clamp)


def test_vref_is_the_parts_own_or_none():
    """Mistake caught: the table matched anywhere in the Value, so a neighbour's or a fixed version's part got its Vref
    (LMR16006 0.8 V for 0.765, TPS563200 0.768 for 0.765, TPS62133 'adjustable'). Typical values of each part's datasheet."""
    v = lambda value, lib="": (_D()._table_vref({"value": value, "lib": lib}) or (None,))[0]  # noqa: E731
    for want, names in ((0.765, "LMR16006 LMR16006Y LMR16006YQ LMR16006XDDCR TPS563200 TPS562200DDCR"), (0.75, "LMR16010 LMR16020 LMR16030SDDAR LMR14020 lmr14030"),
                        (0.8, "TPS62130 TPS62130ARGTR MP1584 MP1584EN MP1584EN-LF-Z"), (1.23, "LM2596 LM2596S-ADJ LM2596S-ADJ/NOPB LM2576HVT-ADJ LM2576T-ADJ"),
                        (1.221, "TPS5430 TPS5430DDAR TPS5431DDA TPS5450-Q1"), (1.225, "LM5017MR/NOPB LM5018"), (0.596, "TPS54302DDCR TPS54202"),
                        (1.25, "LM317 LM317T LM317_TO-220 AMS1117 AMS1117-ADJ LM1117MP-ADJ LD1117V TLV1117-ADJ XL4015E1 XL4016")):
        for n in names.split():
            assert v(n) == want, (n, v(n))
    assert v("LM317 SOT-223") == 1.25 and v("AMS1117 (SOT-223)") == 1.25
    for n in ("LMR16006YQ3", "LMR16006YQ5", "LMR16050", "LMR160061", "TPS62131", "TPS62133", "TPS62140", "TPS563201", "TPS563208", "TPS54308",
              "TPS54331", "LM2596S-5.0", "LM2596S-3.3", "LM2576T-12", "AMS1117-3.3", "LD1117V33", "LD1117S33TR", "TLV1117-33", "LM1117MP-3.3",
              "XLM317", "LM3170", "LM337", "MP1584X", "not an LM317", "LM2596 5V", "XYZ9000", ""):
        assert v(n) is None, (n, v(n))
    assert v("LM2596", "Regulator_Switching:LM2596S-5") is None and v("LM2596", "Regulator_Switching:LM2596S-ADJ") == 1.23
    assert v("LM317", "Regulator_Linear:LM317_SOT-89") == 1.25


def test_a_reference_has_its_own_datasheets_spread(work):
    """The range of an output runs over the reference's limits from its datasheet, and the answer says which they are. Limits of LM317
    1.2 to 1.3 V (TI SLVS044), LM1117 1.225 to 1.27 V (SNOS412), AMS1117 1.225 to 1.27 V. Catches: 1 % taken for every part, so that an
    LM317 at 3.3 V passed with 3.228..3.375 V; a spread nobody knows taken without saying so; a spread the intent gives left unused."""
    limits = {"LM317": (1.2, 1.3, 50e-6), "LM1117-ADJ": (1.225, 1.27, 60e-6), "AMS1117-ADJ": (1.225, 1.27, 55e-6), "XYZ9000": (1.25 * 0.99, 1.25 * 1.01, 0)}

    def f(c):
        sch = _new(work)
        _regulator(sch, "+3V3", "240", "390", vin="+5V", value=c["part"])
        rails = {"+3V3": {"nom": 3.3, "min": c["want"][0], "max": c["want"][1]}, "+5V": 5}
        regs = {"U1": {**({"vref": 1.25} if c["part"] == "XYZ9000" else {}), **({"vref_tol": c["tol"]} if c["tol"] else {})}}
        return _one(_D().check_design(sch, {"rails": rails, "regulators": regs}), "regulator_output")

    def holds(c, got):
        lo, hi, iadj = limits[c["part"]]
        if c["tol"]:
            lo, hi = 1.25 * (1 - float(c["tol"][:-1]) / 100), 1.25 * (1 + float(c["tol"][:-1]) / 100)
        out = [v * (1 + 390 * (1 + s * 0.01) / (240 * (1 - s * 0.01))) + iadj * 390 * (1 + s * 0.01) for v, s in ((lo, -1), (hi, 1))]
        assert _rel(got["range"][0], out[0], 1e-4) and _rel(got["range"][1], out[1], 1e-4), (got, out)
        assert got["ok"] is (c["want"][0] <= out[0] and out[1] <= c["want"][1]), got
        said = f"±{c['tol'][:-1]} %" if c["tol"] else "1 % taken" if c["part"] == "XYZ9000" else f"{lo:g} to {hi:g} V"
        assert said in got["formula"], got["formula"]
    P.postcondition(f, lambda rng: {"part": rng.choice(sorted(limits)), "tol": rng.choice([None, None, "2%"]), "want": rng.choice([(3.135, 3.465), (3.0, 3.6)])},
                    holds, seeds=range(6))


def test_a_spread_past_a_target_nobody_gave_is_asked_about_not_failed(work):
    """An LM317 at 3.3 V: right by its divider, 3.13 to 3.47 V by its reference, and +3V3 with no limits. Catches: a failure on the ±5 % this
    check takes by itself; and a pass that leaves the spread out. A wrong divider still fails."""
    sch = _new(work)
    _regulator(sch, "+3V3", "240", "390", vin="+5V")
    out = _D().check_design(sch, {})
    assert out["passed"] is None and any(n["check"] == "regulator_output" and "3.13" in n["why"] and "rails.+3V3" in n["why"] for n in out["needs"]), out
    sch = _new(work)
    _regulator(sch, "+3V3", "240", "470", vin="+5V")
    assert _D().check_design(sch, {})["passed"] is False


def test_a_regulator_with_next_to_no_load_is_named(work):
    """An LM317 regulates from about 3.5 mA on. Catches: 100 k and 150 k around it passed without a word though only 12 uA flow; asked again
    when the intent gives a load that is enough."""
    sch = _new(work)
    _regulator(sch, "+3V3", "100k", "150k", vin="+5V")
    it = {"regulators": {"U1": {"want": [0, 20]}}}
    assert "needs 3.5 mA of load" in _one(_D().check_design(sch, it), "regulator_output")["formula"]
    (need,) = _D().check_design(sch, {**it, "loads": {"+3V3": 0.001}})["needs"]
    assert (need["check"], need["part"]) == ("min_load", "U1") and "3.5 mA" in need["why"], need
    assert not _D().check_design(sch, {**it, "loads": {"+3V3": 0.05}})["needs"]


def test_the_voltage_of_a_fixed_regulator_is_read_from_its_name():
    """Catches: a version's voltage read from the wrong place: the input rating, the current, a neighbour's, the symbol's where the Value names
    another. Descriptions as KiCad 10's libraries have them."""
    ld, sw = "Regulator_Linear:", "Regulator_Switching:"
    for value, lib, said, want in (
            ("AMS1117-3.3", ld + "AMS1117-3.3", "1A Low Dropout regulator, positive, 3.3V fixed output, SOT-223", 3.3),
            ("AMS1117-1.8", ld + "AMS1117-3.3", "1A Low Dropout regulator, positive, 3.3V fixed output, SOT-223", 1.8),
            ("LM7805", ld + "LM7805_TO220", "Positive 1A 35V Linear Regulator, Fixed Output 5V, TO-220", 5),
            ("7805", ld + "LM7805_TO220", "Positive 1A 35V Linear Regulator, Fixed Output 5V, TO-220", 5),
            ("AP2112K-3.3TRG1", ld + "AP2112K-3.3", "600mA low dropout linear regulator, with enable pin, 3.8V-6V input voltage range, 3.3V fixed positive output", 3.3),
            ("LM2596S-5", sw + "LM2596S-5", "5V 3A Step-Down Voltage Regulator, TO-263", 5),
            ("MCP1700T-3302E/TT", ld + "MCP1700x-330xxTT", "250mA Low Quiscent Current LDO, 3.3V output, SOT-23", 3.3),
            ("TPS73018DBV", ld + "TPS73018DBV", "Low Noise, High PSRR, 200mA Low Drop 1.8V Regulator, SOT-23-5", 1.8),
            ("LM7912", ld + "LM7912_TO220", "Negative 1A 35V Linear Regulator, Fixed Output -12V, TO-220", -12),
            ("XC6206P332MR", ld + "XC6206PxxxMR", "Positive 60-250mA Low Dropout Regulator, Fixed Output, SOT-23", 3.3),
            ("LM2596S-ADJ", sw + "LM2596S-ADJ", "Adjustable 3A Step-Down Voltage Regulator, TO-263", None),
            ("HT7550-1", ld + "HT75xx-1-SOT89", "100mA Low Dropout Voltage Regulator, Fixed Output, SOT89", 5),
            ("ABC1233", ld + "AMS1117-3.3", "1A Low Dropout regulator, positive, 3.3V fixed output, SOT-223", None),
            ("TPS54302", sw + "TPS54302", "3A, 4.5 to 28V Input, EMI Friendly integrated switch synchronous step-down regulator, pulse-skipping", None),
            ("L79L08_SO8", ld + "L79L08_SO8", "Negative 100mA -30V Linear Regulator, Fixed Output -5V, SO-8", -8),      # the library's own slip
            ("LT8610", sw + "LT8610", "42V, 2.5A Synchronous Step-Down Regulator with 2.5uA Quiescent Current, MSOP-16", None),
            ("MAX38912ATA+", ld + "MAX38912ATA+", "500mA LDO Linear Regulator, 1.7V-5.5Vin, 0.6V-5Vout, TDFN-8", None),
            ("LM27313XMF", sw + "LM27313XMF", "1A, 28Vout Boost Voltage Regulator, 1.6MHz Frequency, SOT-23-5", None),
            ("BD70GA5", ld + "LDO", "40V LDO", None), ("", "", "", None)):
        assert _D()._fixed_volts({"value": value, "lib": lib, "description": said}) == want, value


def test_every_reference_lies_inside_its_own_limits():
    """Catches: a slip of the pen in the table (limits of another row, min and max swapped)."""
    for p, typ, lo, hi, *_ in _D()._VREF:
        assert (lo is None and hi is None) or 0.9 * typ < lo < typ < hi < 1.1 * typ, p.pattern


def test_a_net_behind_a_divider_is_told_at_the_rails_nominal_voltage(work):
    """A rail given as 9 V, 5 to 12 V: the net behind two like resistors is at 4.5 V, and not at the 2.5 V of its lowest."""
    sch = _new(work)
    for ref, x in (("R1", 60), ("R2", 100)):
        SC.add_symbol(sch, "Device:R", x, 60, ref=ref, value="10k", footprint=_RFP)
    SC.connect_power(sch, "R1.1", "+9V")
    SC.connect_power(sch, "R2.2", "GND")
    for pin in ("R1.2", "R2.1"):
        SC.label_pin(sch, pin, "HALF")
    b = _D()._Board(sch, _D().load_intent({"rails": {"+9V": {"nom": 9, "min": 5, "max": 12}}}, sch))
    assert b.volts("+9V") == (9, 5, 12) and all(abs(v - 4.5) < 0.01 for v in b.volts("HALF")), b.volts("HALF")


def test_an_led_whose_feed_is_not_fitted_is_off_not_overdriven(work):
    """A fuse marked do-not-populate in front of R1 and a red LED, straight or behind a ferrite. Catches: "led_current -6.06 mA", a fault of a current that isn't
    there; the same said of an LED drawn the wrong way round, which is one."""
    import _validation as V
    from kicad_mcp.sch.sch_project_more import set_symbol_flags
    plug = ("Connector_Generic:Conn_01x02", "IN", "")
    parts = {"J1": plug, "F1": "1A", "FB1": "600R", "R1": "330", "D1": "red"}
    nets = {"+5V": ["J1.1", "F1.1"], "GND": ["J1.2", "D1.1"], "FUSED": ["F1.2", "FB1.1"], "CLEAN": ["FB1.2", "R1.1"], "A": ["R1.2", "D1.2"]}
    sch = V.schematic(work / "a", parts, nets)
    led = lambda s, **more: [(f["ok"], f["value"]) for f in _D().check_design(s, more)["findings"] if f["check"] == "led_current"]  # noqa: E731
    (ok, ma), = led(sch)
    assert ok and 8 < ma < 10
    set_symbol_flags(sch, "F1", dnp=True)
    got = _D().check_design(sch, {})
    assert not got["findings"] and got["passed"] is None and "off: F1 is not fitted" in got["needs"][0]["why"], got
    assert led(sch, leds={"D1": {"anode_v": 5}})[0][0] is True          # fed otherwise, as the intent says
    wrong = V.schematic(work / "b", {"J1": plug, "R1": "330", "D1": "red"}, {"+5V": ["J1.1", "D1.1"], "GND": ["J1.2", "R1.2"], "A": ["R1.1", "D1.2"]})
    assert led(wrong)[0][0] is False


def test_a_test_point_at_an_led_hides_nothing(work):
    """30 mA through a red LED with a test point on its anode. Catches: "no single series resistor", so not checked. A connector there can feed it: still not judged."""
    import _validation as V
    plug = ("Connector_Generic:Conn_01x02", "IN", "")
    for more, judged in ((("Connector:TestPoint", "A", ""), True), (("Connector_Generic:Conn_01x01", "A", ""), False)):
        ref = "TP1" if judged else "J2"
        sch = V.schematic(work / ref, {"J1": plug, "R1": "100", "D1": "red", ref: more},
                          {"+5V": ["J1.1", "R1.1"], "GND": ["J1.2", "D1.1"], "A": ["R1.2", "D1.2", f"{ref}.1"]})
        got = _D().check_design(sch, {})
        assert [f["ok"] for f in got["findings"]] == ([False] if judged else []) and bool(got["needs"]) is not judged, got
