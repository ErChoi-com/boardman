"""Every number check_analog reports is what a hand calculation gives for the parts drawn: an RC's
-3 dB corner is 1/(2*pi*R*C) and its tolerance range is the corners' own, resistor noise is
sqrt(4kTR*B) shaped by the filter, a ferrite and a capacitor attenuate a rail by |Zc/(Zb+Zc)|; and
each check fails for the mistake it exists for (a filter capacitor ten times too small, a TVS that
breaks down above what the converter takes, a reference powered before the converter's supply, two
channels built differently). A part with no SPICE model on the path makes the item unchecked,
never passed.

Why it matters: these checks sign off on what a DC solve can't see. One that reads a corner in
rad/s, integrates noise over the wrong band, forgets the temperature, or quietly drops a TVS from
the circuit passes a board that aliases, is noisier than the converter, or latches up at power-on.

Schematics are drawn with labels and power symbols only (see test_design_check.py); kicad-cli and
ngspice run per case, so seeds stay small. The frequency-response maths is also checked alone,
fast, over many cases.
"""
from __future__ import annotations

import math
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

ALLOWED = (ValueError, TypeError, KeyError, FileNotFoundError)
_RFP = "Resistor_SMD:R_0805_2012Metric"
_CFP = "Capacitor_SMD:C_0805_2012Metric"
_K = 1.380649e-23
_n = [0]


def _A():
    from kicad_mcp.checks import analog_check as A
    return A


def _val(s):
    from kicad_mcp.checks.simulate import _spice_value
    return _spice_value(s)


def _new(work):
    _n[0] += 1
    return create_project(str(work / f"a{_n[0]}"), "a")["schematic"]


def _rel(a, b, tol):
    return abs(a - b) <= tol * max(abs(b), 1e-30)


def _find(out, check, item=None):
    return [f for f in out["findings"] if f["check"] == check and (item is None or f["item"] == item)]


def _one(out, check, item=None):
    got = _find(out, check, item)
    assert len(got) == 1, f"one {check} finding expected, got {got}; needs {out['needs']}"
    return got[0]


def _verdict(out):
    """check_analog's answer as a pass, or an AssertionError naming every failed check and item."""
    bad = [f"{f['check']} {f['item']}: {f['range']} {f['unit']}, want {f['want']}" for f in out["findings"]
           if not f["ok"]] + [f"{n['check']} {n['item']}: {n['why']}" for n in out["needs"]]
    assert out["passed"] and not bad, "; ".join(bad) or "passed is False with nothing failing"


# ----------------------------------------------------------------------------- circuits
def _diff_rc(sch, r, c, tag="", x=60):
    """AIN{tag}P -> R -> ADC{tag}P, AIN{tag}N -> R -> ADC{tag}N, C across ADC{tag}P/N."""
    n = _n[0] * 10 + (int(tag) if tag else 0)
    ra, rb, cc = f"R{n}1", f"R{n}2", f"C{n}1"
    SC.add_symbol(sch, "Device:R", x, 60, ref=ra, value=r, footprint=_RFP)
    SC.add_symbol(sch, "Device:R", x, 100, ref=rb, value=r, footprint=_RFP)
    SC.add_symbol(sch, "Device:C", x + 40, 80, ref=cc, value=c, footprint=_CFP)
    SC.label_pin(sch, f"{ra}.1", f"AIN{tag}P")
    SC.label_pin(sch, f"{ra}.2", f"ADC{tag}P")
    SC.label_pin(sch, f"{rb}.1", f"AIN{tag}N")
    SC.label_pin(sch, f"{rb}.2", f"ADC{tag}N")
    SC.label_pin(sch, f"{cc}.1", f"ADC{tag}P")
    SC.label_pin(sch, f"{cc}.2", f"ADC{tag}N")
    return ra, rb, cc


def _protected(sch, r1="1k", r2="1k", c="10n", ref_r=None):
    """AINP -> R1 -> PROT (TVS D1 to GND) -> R2 -> ADCP (C1 to GND) -> ADS131M04 U1 AIN0P;
    U1 on +3V3 / GND. With ref_r: REF5025 U2 (on +5V) -> VREF (C2 10u) -> R4 ref_r -> ADCP."""
    SC.add_symbol(sch, "Device:R", 40, 60, ref="R1", value=r1, footprint=_RFP)
    SC.add_symbol(sch, "Device:D_TVS", 60, 90, ref="D1", value="SMAJ5.0CA", footprint="Diode_SMD:D_SMA")
    SC.add_symbol(sch, "Device:R", 80, 60, ref="R2", value=r2, footprint=_RFP)
    SC.add_symbol(sch, "Device:C", 100, 90, ref="C1", value=c, footprint=_CFP)
    SC.add_symbol(sch, "Analog_ADC:ADS131M04xPW", 160, 80, ref="U1", value="ADS131M04",
                  footprint="Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm")
    SC.label_pin(sch, "R1.1", "AINP")
    SC.label_pin(sch, "R1.2", "PROT")
    SC.label_pin(sch, "D1.1", "PROT")
    SC.connect_power(sch, "D1.2", "GND")
    SC.label_pin(sch, "R2.1", "PROT")
    SC.label_pin(sch, "R2.2", "ADCP")
    SC.label_pin(sch, "C1.1", "ADCP")
    SC.connect_power(sch, "C1.2", "GND")
    SC.label_pin(sch, "U1.3", "ADCP")  # AIN0P
    SC.connect_power(sch, "U1.4", "GND")  # AIN0N
    for p in ("1", "20"):  # AVDD, DVDD
        SC.connect_power(sch, f"U1.{p}", "+3V3")
    for p in ("2", "19"):  # AGND, DGND
        SC.connect_power(sch, f"U1.{p}", "GND")
    if ref_r:
        SC.add_symbol(sch, "Reference_Voltage:REF5025AD", 160, 160, ref="U2", value="REF5025",
                      footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
        SC.add_symbol(sch, "Device:C", 200, 170, ref="C2", value="10u", footprint=_CFP)
        SC.add_symbol(sch, "Device:R", 120, 130, ref="R4", value=ref_r, footprint=_RFP)
        SC.connect_power(sch, "U2.2", "+5V")
        SC.connect_power(sch, "U2.4", "GND")
        SC.label_pin(sch, "U2.6", "VREF")
        SC.label_pin(sch, "C2.1", "VREF")
        SC.connect_power(sch, "C2.2", "GND")
        SC.label_pin(sch, "R4.1", "VREF")
        SC.label_pin(sch, "R4.2", "ADCP")


_TVS = {"kind": "tvs", "vbr": 6.4, "rs": 1, "cj_pf": 500}
_ADC_CLAMP = {"kind": "clamp", "pins": ["AIN0P", "AIN0N"], "high": "+3V3", "low": "GND"}
_REF = {"kind": "source", "pin": "Vout", "volts": 2.5, "r_out": 0.1}


# ----------------------------------------------------------------------------- the maths alone
def _first_order(fc, fs):
    return [1 / (1 + 1j * f / fc) for f in fs]


def _grid(f0, f1, per_dec=50):
    n = int(per_dec * math.log10(f1 / f0))
    return [f0 * (f1 / f0) ** (i / n) for i in range(n + 1)]


def test_response_corner_and_attenuation_match_the_first_order_formula():
    """For H = 1/(1 + jf/fc): the corner is fc, the attenuation at f is 10*log10(1 + (f/fc)^2), the
    phase at fc is -45 degrees. Catches: a corner read where the gain falls 3 dB below 0 dB instead
    of below the passband, interpolation in linear frequency (corner off by up to a grid step's
    width), attenuation measured from the wrong reference, a phase that wraps."""
    def gen(rng):
        fc = 10 ** rng.uniform(0, 5)
        g = 10 ** rng.uniform(-1, 1)  # a gain in the passband: the corner is 3 dB below it, not below 0 dB
        return {"fc": fc, "g": g, "f": fc * 10 ** rng.uniform(0.5, 2)}

    def f(c):
        fs = _grid(c["fc"] / 1000, c["fc"] * 1000)
        h = [c["g"] * x for x in _first_order(c["fc"], fs)]
        m = _A().response(fs, h, {"passband": c["fc"] / 1000, "atten_db": {c["f"]: 0}, "phase_deg": {c["fc"]: (0, 0)}})
        return m["f3db"], m[f"atten_db@{c['f']:g}"], m[f"phase_deg@{c['fc']:g}"], m["gain_db"]

    def ref(c):
        return (c["fc"] * math.sqrt(10 ** 0.3 - 1),  # exactly where |H| is 3 dB below the passband
                10 * math.log10(1 + (c["f"] / c["fc"]) ** 2), -45.0, 20 * math.log10(c["g"]))

    def close(got, want):
        return (_rel(got[0], want[0], 2e-3) and abs(got[1] - want[1]) < 0.01 and abs(got[2] - want[2]) < 0.05
                and abs(got[3] - want[3]) < 1e-5)

    P.matches_reference(f, ref, gen, eq=close, seeds=range(40))


def test_response_reads_a_high_pass_corner_below_the_passband():
    """For H = (jf/fc)/(1 + jf/fc) with the passband above fc, the -3 dB corner is below it, at
    fc / sqrt(10^0.3 - 1). Catches: a corner searched only upward from the passband (a high-pass
    then reads inf and fails a good filter)."""
    def gen(rng):
        return {"fc": 10 ** rng.uniform(0, 5)}

    def f(c):
        fs = _grid(c["fc"] / 1000, c["fc"] * 1000)
        h = [(1j * x / c["fc"]) / (1 + 1j * x / c["fc"]) for x in fs]
        return _A().response(fs, h, {"passband": c["fc"] * 1000})["f3db"]

    P.matches_reference(f, lambda c: c["fc"] / math.sqrt(10 ** 0.3 - 1), gen, eq=lambda g, w: _rel(g, w, 2e-3),
                        seeds=range(30))


def test_a_passband_at_the_end_of_the_sweep_is_where_the_sweep_ends():
    """The same filter with the last sweep point a hair under, on or over the passband (a sweep's points are rounded).
    Catches: no point at or over it taken for the first one, which made the corner 0 Hz."""
    def gen(rng):
        return {"fc": 10 ** rng.uniform(0, 5), "off": rng.choice([-1e-12, -1e-9, 0, 1e-12])}

    def f(c):
        fs = _grid(c["fc"] / 1000, c["fc"] * 1000)
        fs[-1] = c["fc"] * 1000 * (1 + c["off"])
        h = [(1j * x / c["fc"]) / (1 + 1j * x / c["fc"]) for x in fs]
        return _A().response(fs, h, {"passband": c["fc"] * 1000})["f3db"]

    P.matches_reference(f, lambda c: c["fc"] / math.sqrt(10 ** 0.3 - 1), gen, eq=lambda g, w: _rel(g, w, 2e-3),
                        seeds=range(30))


def test_response_phase_adds_up_over_all_poles_and_zeros():
    """n first-order poles turn the phase by -atan(f / fc) each, n zeros by as much the other way: far past 180 degrees, where
    a complex number alone cannot tell -200 from 160. Catches: a phase not unwrapped downwards or upwards, or by half a turn."""
    def gen(rng):
        return {"fc": [10 ** rng.uniform(2, 4) for _ in range(rng.randint(1, 6))], "way": rng.choice([1, -1]), "f": 10 ** rng.uniform(1, 5)}

    def f(c):
        fs = _grid(1, 1e6)
        h = [math.prod((1 + 1j * x / fc) ** -c["way"] for fc in c["fc"]) for x in fs]
        return _A().response(fs, h, {"passband": 1, "phase_deg": {c["f"]: (0, 0)}})[f"phase_deg@{c['f']:g}"]

    P.matches_reference(f, lambda c: -c["way"] * sum(math.degrees(math.atan(c["f"] / fc)) for fc in c["fc"]), gen,
                        eq=lambda g, w: abs(g - w) < 0.2, seeds=range(40))


def test_a_subcircuit_part_keeps_its_ref():
    """kicad-cli names a part with a subcircuit model X<ref> (XU1): it is still U1, and other names
    are their own. Catches: XU1 read as an unknown part, so a vendor-modelled op-amp counts as
    unmodelled (a false unchecked) and an intent model is added next to its own model."""
    def gen(rng):
        ref = rng.choice(["U1", "u7", "Q3", "R12", "X1", "XTAL1"])
        return {"ref": ref, "name": rng.choice(["X", "x", ""]) + ref, "parts": {ref: {}, "R9": {}}}

    def ref_(c):
        return c["ref"].upper()

    P.matches_reference(lambda c: _A()._ref_of(c["name"], c["parts"]), ref_, gen, seeds=range(40))


def test_response_peak_matches_a_second_order_q():
    """H = 1/(1 - (f/f0)^2 + j f/(f0 Q)) peaks Q/sqrt(1 - 1/(4Q^2)) above its passband (Q > 0.71) and
    not at all below. Catches: the peak measured from 0 dB instead of the passband, or missed when it
    falls between grid points (the 50 points a decade the check uses keep it within 0.5 %)."""
    def gen(rng):
        return {"f0": 10 ** rng.uniform(1, 5), "q": rng.choice([0.5, 0.6, 1.0, 2.0, 5.0, 10.0])}

    def f(c):
        fs = _grid(c["f0"] / 100, c["f0"] * 100)
        h = [1 / (1 - (x / c["f0"]) ** 2 + 1j * x / (c["f0"] * c["q"])) for x in fs]
        return _A().response(fs, h, {"passband": c["f0"] / 100})["peak_db"]

    def ref(c):
        q = c["q"]
        return 20 * math.log10(q / math.sqrt(1 - 1 / (4 * q * q))) if q > 1 / math.sqrt(2) else 0.0

    P.matches_reference(f, ref, gen, eq=lambda g, w: abs(g - w) < 0.05 + 0.005 * abs(w), seeds=range(30))


def test_integrate_is_exact_for_power_laws():
    """integral of A*f^k df over [f0, f1] on a log grid equals A*(f1^(k+1) - f0^(k+1))/(k+1) (A*ln(f1/f0)
    for k = -1): noise densities are power laws (flat thermal noise, 1/f, a filter's f^-2 skirt).
    Catches: plain trapezoids on a log grid (1/f noise off by tens of percent at 50 points a decade),
    the k = -1 case dividing by zero."""
    def gen(rng):
        return {"k": rng.choice([-2.0, -1.0, 0.0, 1.0, -0.5, 2.0]), "a": 10 ** rng.uniform(-20, -10),
                "f0": 10 ** rng.uniform(-1, 1), "dec": rng.uniform(1, 6)}

    def f(c):
        fs = _grid(c["f0"], c["f0"] * 10 ** c["dec"])
        return _A().integrate(fs, [c["a"] * x ** c["k"] for x in fs])

    def ref(c):
        f0, f1, k = c["f0"], c["f0"] * 10 ** c["dec"], c["k"]
        return c["a"] * (math.log(f1 / f0) if k == -1 else (f1 ** (k + 1) - f0 ** (k + 1)) / (k + 1))

    P.matches_reference(f, ref, gen, eq=lambda g, w: _rel(g, w, 1e-6), seeds=range(40))


# ----------------------------------------------------------------------------- on a schematic
def test_rc_corner_range_is_the_tolerance_corners(work):
    """A differential RC (two R's, one C across): corner 1/(2*pi*2R*C), its range from both R's and
    C at their tolerance edges, the Monte Carlo spread inside that range, the gain 0 dB. Catches: one
    of the two resistors left out, a corner in rad/s, tolerance taken the wrong way (range not
    holding the analytic corners), Monte Carlo draws outside the parts' tolerance."""
    def gen(rng):
        return {"r": rng.choice(["470", "1k", "2.2k", "4.7k"]), "c": rng.choice(["10n", "33n", "82n", "100n"]),
                "tr": rng.choice([0.001, 0.01, 0.05]), "tc": rng.choice([0.01, 0.05, 0.1])}

    def f(c):
        sch = _new(work)
        _diff_rc(sch, c["r"], c["c"])
        fc = 1 / (2 * math.pi * 2 * _val(c["r"]) * _val(c["c"]))
        out = _A().check_analog(sch, {"tolerance": {"R": c["tr"], "C": c["tc"]}, "analog": {
            "ac": {"CH": {"in": ["AINP", "AINN"], "out": ["ADCP", "ADCN"], "f3db": f"{fc:.6g}±40%",
                          "gain_db": [-0.01, 0.01], "passband": fc / 100}},
            "monte_carlo": {"runs": 40, "seed": 3}}})
        _verdict(out)
        got = _one(out, "ac_f3db")
        mc = out["monte_carlo"]["items"]["CH"]["f3db"]
        return got["value"], got["range"][0], got["range"][1], mc["min"], mc["max"]

    def ref(c):
        r, cap = _val(c["r"]), _val(c["c"])
        fc = lambda kr, kc: 1 / (2 * math.pi * 2 * r * kr * cap * kc)  # noqa: E731
        return fc(1, 1), fc(1 + c["tr"], 1 + c["tc"]), fc(1 - c["tr"], 1 - c["tc"])

    def close(got, want):
        nom, lo, hi, mlo, mhi = got
        return (_rel(nom, want[0], 0.003) and _rel(lo, want[1], 0.003) and _rel(hi, want[2], 0.003)
                and lo * 0.999 <= mlo <= mhi <= hi * 1.001)

    P.matches_reference(f, ref, gen, eq=close, seeds=range(3))


def test_noise_matches_resistor_thermal_noise(work):
    """Inputs shorted, the noise across the capacitor of a differential RC is the 2R thermal noise
    through the filter: sqrt(4kT*2R*fc*(atan(f2/fc) - atan(f1/fc))) at the hottest temperature, plus
    extra_uv root-sum-square. Catches: the band ignored (whole-spectrum kT/C), the temperature left
    at 27 C, a capitalised node name (ngspice then answers zero noise without an error), extras
    added linearly."""
    def gen(rng):
        return {"r": rng.choice(["100", "1k", "10k"]), "c": rng.choice(["10n", "82n", "1u"]),
                "t": rng.choice([[], [-40], [85], [-40, 125]]), "band": rng.choice([(0.1, 1e3), (1, 1e5)]),
                "extra": rng.choice([0, 1.9])}

    def f(c):
        sch = _new(work)
        _diff_rc(sch, c["r"], c["c"])
        out = _A().check_analog(sch, {"analog": {"temperature": c["t"], "noise": {"CH": {
            "out": ["ADCP", "ADCN"], "in": ["AINP", "AINN"], "band": list(c["band"]), "max_uv": 1e6,
            "extra_uv": {"converter": c["extra"]}}}}})
        _verdict(out)
        return _one(out, "noise")["value"]

    def ref(c):
        r, cap = 2 * _val(c["r"]), _val(c["c"])
        fc = 1 / (2 * math.pi * r * cap)
        t = max([25.0] + c["t"]) + 273.15
        f1, f2 = c["band"]
        v = math.sqrt(4 * _K * t * r * fc * (math.atan(f2 / fc) - math.atan(f1 / fc)))
        return math.hypot(v * 1e6, c["extra"])

    P.matches_reference(f, ref, gen, eq=lambda g, w: _rel(g, w, 0.005), seeds=range(4))


def test_tempco_moves_the_corner_the_right_way(work):
    """R at +1000 ppm/C: at 125 C it is 10 % higher, so the corner is 1/1.1 of its 25 C value; at
    -15 C it is 4 % lower. With no part tolerance the range is exactly those two. Catches: the
    temperature not passed to ngspice, tnom left at 27 C, the tempco applied as a fraction instead of
    ppm, or to the wrong part."""
    sch = _new(work)
    _diff_rc(sch, "1k", "100n")
    fc = 1 / (2 * math.pi * 2000 * 100e-9)
    out = _A().check_analog(sch, {"tolerance": {"R": 0, "C": 0}, "analog": {
        "tempco": {"R": "1000ppm"}, "temperature": [-15, 125],
        "ac": {"CH": {"in": ["AINP", "AINN"], "out": ["ADCP", "ADCN"], "f3db": [fc / 1.2, fc * 1.2],
                      "passband": 10}}}})
    _verdict(out)
    got = _one(out, "ac_f3db")
    assert _rel(got["value"], fc, 0.003), got
    assert _rel(got["range"][0], fc / 1.1, 0.003), got
    assert _rel(got["range"][1], fc / 0.96, 0.003), got


def test_ac_catches_a_filter_capacitor_ten_times_too_small(work):
    """The anti-aliasing corner and the attenuation at the converter's Nyquist frequency pass as
    drawn and fail once the filter capacitor is 10x too small, naming the check and the channel.
    Catches: a check that reads the response at the wrong net, or judges nothing."""
    def gen(rng):
        return {"r": rng.choice(["1k", "2.2k"]), "c": rng.choice(["82n", "100n"]), "bad": False}

    def check(c):
        sch = _new(work)
        cap = f"{_val(c['c']) / (10 if c['bad'] else 1):.6g}"
        _diff_rc(sch, c["r"], cap)
        fc = 1 / (2 * math.pi * 2 * _val(c["r"]) * _val(c["c"]))
        _verdict(_A().check_analog(sch, {"analog": {"ac": {"CH1": {
            "in": ["AINP", "AINN"], "out": ["ADCP", "ADCN"], "f3db": f"{fc:.6g}±30%",
            "atten_db": {f"{fc * 16:.6g}": 20}, "passband": fc / 100}}}}))

    def break_it(c):
        return {**c, "bad": True}

    P.catches(check, gen, break_it=break_it, named=lambda c: ["ac_f3db CH1", "ac_atten CH1"], seeds=range(2))


def test_clamp_catches_a_tvs_too_high_and_a_series_resistor_too_small(work):
    """+-30 V on a channel protected by a 6.4 V TVS behind 1 kohm, then 1 kohm into the converter's
    ESD diodes: the pin is held about a diode drop past AVDD or GND, and the second resistor carries
    the few mA the diodes take, under the converter's 10 mA input limit. Broken: a 33 V TVS (the
    second resistor carries over 20 mA) or the second resistor at 10 ohm (hundreds of mA). Catches: a
    sweep that never reaches the range's ends, currents read in A or through the wrong resistor, a
    clamp model whose diodes go to the wrong rail (the pin would then sit at the TVS voltage)."""
    def gen(rng):
        return {"vbr": 6.4, "r2": "1k", "how": rng.choice(["tvs", "resistor"])}

    def check(c):
        sch = _new(work)
        _protected(sch, r2=c["r2"])
        out = _A().check_analog(sch, {"analog": {
            "models": {"D1": {**_TVS, "vbr": c["vbr"]}, "U1": _ADC_CLAMP},
            "clamp": {"AINP": {"out": "ADCP", "range": [-30, 30], "out_limit": [-1, 4.3],
                               "max_ma": {"R2": 10}}}}})
        _verdict(out)
        lo, hi = _one(out, "clamp_out")["range"]  # a diode drop past +3V3 and past GND, not the TVS voltage
        assert 3.6 < hi < 4.3 and -1 < lo < -0.4, ("clamp_out ADCP held at", lo, hi)

    def break_it(c):
        return {**c, "vbr": 33.0} if c["how"] == "tvs" else {**c, "r2": "10"}

    P.catches(check, gen, break_it=break_it, named=lambda c: ["clamp_current AINP"], seeds=range(2))


def test_clamp_linear_range_and_tvs_leakage_point(work):
    """From 0 to 2 V (inside the converter's supply, so its ESD diodes stay off) the protected pin
    follows the input within 1 mV; with a TVS that breaks down at 1.5 V the same range clips.
    Catches: the linear check measuring from 0 V instead of following the input, or skipping the
    range's ends."""
    for vbr, ok in ((6.4, True), (1.5, False)):
        sch = _new(work)
        _protected(sch)
        out = _A().check_analog(sch, {"analog": {
            "models": {"D1": {**_TVS, "vbr": vbr}, "U1": _ADC_CLAMP},
            "clamp": {"AINP": {"out": "ADCP", "range": [-5, 5], "linear": [0, 2], "linear_err_mv": 1}}}})
        got = _one(out, "clamp_linear")
        assert got["ok"] is ok, (vbr, got)


def test_startup_catches_a_reference_powered_before_the_converter(work):
    """REF5025 drives the converter's input through 10 kohm. With the converter's +3V3 up first the
    input never goes past its supply; with the reference up 2 ms before +3V3 the pin sits above a
    0 V supply (on the converter's ESD diode) and startup_pin fails naming U1. Catches: pins compared
    with the final rail voltage instead of the supply at that moment, ramps ignored."""
    def gen(rng):
        return {"ref_ms": 3.0}

    def check(c):
        sch = _new(work)
        _protected(sch, ref_r="10k")
        _verdict(_A().check_analog(sch, {"analog": {
            "models": {"D1": _TVS, "U1": _ADC_CLAMP, "U2": _REF},
            "startup": {"rails": {"+3V3": {"delay_ms": 1, "rise_ms": 0.5},
                                  "U2": {"delay_ms": c["ref_ms"], "rise_ms": 0.5}},
                        "stop_ms": 8, "margin_v": 0.3, "settle": {"VREF": {"by_ms": 6, "to": "2.5±1%"}}}}}))

    def break_it(c):
        return {**c, "ref_ms": 0.0}

    P.catches(check, gen, break_it=break_it, named=lambda c: ["startup_pin U1."], seeds=range(1))


def test_match_spread_is_the_tolerance_corners(work):
    """Two identical channels can still differ by their parts' tolerances: the largest phase and gain
    difference at f is between one channel at its highest corner frequency and the other at its
    lowest, phase(f) = -atan(f/fc), gain = -10*log10(1 + (f/fc)^2). Catches: mismatch from nominal
    values only (zero for identical channels), or from one tolerance edge instead of both."""
    sch = _new(work)
    _diff_rc(sch, "1k", "82n", tag="1", x=60)
    _diff_rc(sch, "1k", "82n", tag="2", x=150)
    tr, tc, f = 0.001, 0.05, 500.0
    ac = {f"CH{i}": {"in": [f"AIN{i}P", f"AIN{i}N"], "out": [f"ADC{i}P", f"ADC{i}N"]} for i in (1, 2)}
    out = _A().check_analog(sch, {"tolerance": {"R": tr, "C": tc}, "analog": {
        "ac": ac, "match": [{"items": ["CH1", "CH2"], "at": f, "gain_db": 10, "phase_deg": 10}]}})
    _verdict(out)
    fc = lambda k: 1 / (2 * math.pi * 2e3 * (1 + k * tr) * 82e-9 * (1 + k * tc))  # noqa: E731
    ph = lambda x: math.degrees(math.atan(f / x))  # noqa: E731
    g = lambda x: 10 * math.log10(1 + (f / x) ** 2)  # noqa: E731
    assert _rel(_one(out, "match_phase")["range"][1], ph(fc(1)) - ph(fc(-1)), 0.01), out["findings"]
    assert _rel(_one(out, "match_gain")["range"][1], g(fc(1)) - g(fc(-1)), 0.01), out["findings"]
    assert _one(out, "match_phase")["value"] < 1e-6, "identical channels: no nominal difference"


def test_match_catches_one_channel_built_differently(work):
    """Two channels with the same parts match within their tolerance spread at 500 Hz; one with a
    47 nF capacitor where the other has 82 nF does not, and the failure names both channels.
    Catches: the mismatch taken from nominal values only, or between a channel and itself."""
    def gen(rng):
        return {"c2": "82n"}

    def check(c):
        sch = _new(work)
        _diff_rc(sch, "1k", "82n", tag="1", x=60)
        _diff_rc(sch, "1k", c["c2"], tag="2", x=150)
        ac = {f"CH{i}": {"in": [f"AIN{i}P", f"AIN{i}N"], "out": [f"ADC{i}P", f"ADC{i}N"]} for i in (1, 2)}
        _verdict(_A().check_analog(sch, {"tolerance": {"R": "0.1%", "C": "1%"}, "analog": {
            "ac": ac, "match": [{"items": ["CH1", "CH2"], "at": 500, "gain_db": 0.2, "phase_deg": 2}]}}))

    P.catches(check, gen, break_it=lambda c: {"c2": "47n"}, named=lambda c: ["CH1 vs CH2"], seeds=range(1))


def test_ferrite_and_capacitor_attenuate_a_rail_by_the_divider(work):
    """+3V3 -> ferrite bead -> AVDD -> C to GND. The bead is r_dc in series with L || R, its
    impedance at 100 MHz is the datasheet's z (half reactive, half resistive there: wL = R, so
    R = sqrt(2)*z), and the attenuation at f is |Zb + Zc| / |Zc| in dB (negative near the bead and
    cap's resonance: the filter then amplifies), the AC put on the rail's own source. Catches: the
    bead's inductance from z/f instead of z/(2*pi*f), |Z| at at_hz off by sqrt(2) (R = wL = z), the
    rail input given a second source, the capacitor's own tolerance read as the bead's."""
    def gen(rng):
        return {"z": rng.choice([120, 600]), "c": rng.choice(["1u", "10u"]), "f": rng.choice([1e5, 1e6])}

    def f(c):
        sch = _new(work)
        SC.add_symbol(sch, "Device:FerriteBead", 60, 60, ref="FB1", value="BLM18", footprint="Inductor_SMD:L_0603_1608Metric")
        SC.add_symbol(sch, "Device:C", 90, 90, ref="C1", value=c["c"], footprint=_CFP)
        SC.connect_power(sch, "FB1.1", "+3V3")
        SC.label_pin(sch, "FB1.2", "AVDD")
        SC.label_pin(sch, "C1.1", "AVDD")
        SC.connect_power(sch, "C1.2", "GND")
        out = _A().check_analog(sch, {"tolerance": {"C": 0}, "analog": {
            "models": {"FB1": {"kind": "bead", "z_ohm": c["z"], "at_hz": "100meg", "r_dc": 0.1}},
            "ac": {"RAIL": {"in": "+3V3", "out": "AVDD", "passband": 1, "atten_db": {f"{c['f']:g}": 0}}}}})
        assert not out["needs"], out["needs"]
        return _one(out, "ac_atten")["value"]  # may be below 0 dB: bead and cap resonate

    def ref(c):
        w, w0 = 2 * math.pi * c["f"], 2 * math.pi * 100e6
        rp = c["z"] * math.sqrt(2)
        lb = rp / w0
        assert abs(abs(1j * w0 * lb * rp / (1j * w0 * lb + rp)) - c["z"]) < 1e-9 * c["z"]  # |Z(100 MHz)| = z
        zb = 0.1 + (1j * w * lb * rp) / (1j * w * lb + rp)
        zc = 1 / (1j * w * _val(c["c"]))
        return 20 * math.log10(abs(zb + zc) / abs(zc))

    P.matches_reference(f, ref, gen, eq=lambda g, w: abs(g - w) < 0.05, seeds=range(3))


def test_a_part_with_no_model_on_the_path_is_unchecked_not_passed(work):
    """Leave the TVS's model out of the intent (KiCad has none for it): the filter's answer would
    ignore its 500 pF, so the channel is listed as unchecked, names D1, and the result fails. Leave
    the converter's input model out and it names U1.3 (its capacitance and diodes would be
    missing). With both given, it is judged. Catches: a part with no model silently dropped from
    the circuit and the item passed on what is left."""
    def gen(rng):
        return {"model": rng.choice([True, False]), "adc": rng.choice([True, True, False]),
                "what": rng.choice(["ac", "noise"])}

    def f(c):
        sch = _new(work)
        _protected(sch)
        an = {"models": {**({"U1": _ADC_CLAMP} if c["adc"] else {}), **({"D1": _TVS} if c["model"] else {})}}
        if c["what"] == "ac":
            an["ac"] = {"CH": {"in": "AINP", "out": "ADCP", "f3db": [1, 1e9], "passband": 10}}
        else:
            an["noise"] = {"CH": {"out": "ADCP", "in": "AINP", "band": [1, 1000], "max_uv": 1e3}}
        return _A().check_analog(sch, {"analog": an})

    def holds(c, out):
        un = [n for n in out["needs"] if n["why"].startswith("unchecked")]
        if c["model"] and c["adc"]:
            assert out["passed"] and not un and out["findings"], out
        else:
            assert not out["passed"] and un and not out["findings"], out
            assert ("D1" if not c["model"] else "U1.3") in " ".join(n["why"] for n in un), out

    P.postcondition(f, gen, holds, seeds=range(4))


def test_an_mcu_pin_on_the_filter_is_unchecked_until_declared_an_input(work):
    """An ATtiny85's PB3 (a bidirectional pin, KiCad has no model) reads the RC's output. Left
    undeclared, it could be driving the node, so the corner is unchecked and names U1.2; declared
    an input with c_pf, the corner is 1/(2*pi*R*(C + c_pf)) by hand. Catches: a pin that may drive
    the node ignored, and a declared input's capacitance left out of the circuit."""
    def gen(rng):
        return {"r": rng.choice(["1k", "4.7k", "10k"]), "c": rng.choice(["1n", "2.2n", "4.7n"]),
                "cin": rng.choice([None, 300, 1000, 2200, 3300])}

    def f(c):
        sch = _new(work)
        SC.add_symbol(sch, "Device:R", 40, 60, ref="R1", value=c["r"], footprint=_RFP)
        SC.add_symbol(sch, "Device:C", 70, 90, ref="C1", value=c["c"], footprint=_CFP)
        SC.add_symbol(sch, "MCU_Microchip_ATtiny:ATtiny85-20P", 140, 80, ref="U1", value="ATtiny85",
                      footprint="Package_DIP:DIP-8_W7.62mm")
        SC.label_pin(sch, "R1.1", "SIG")
        SC.label_pin(sch, "R1.2", "SENSE")
        SC.label_pin(sch, "C1.1", "SENSE")
        SC.connect_power(sch, "C1.2", "GND")
        SC.label_pin(sch, "U1.2", "SENSE")  # PB3 / ADC3
        SC.connect_power(sch, "U1.8", "+5V")
        SC.connect_power(sch, "U1.4", "GND")
        an = {"ac": {"CH": {"in": "SIG", "out": "SENSE", "f3db": [1, 1e9], "passband": 1}}}
        if c["cin"] is not None:
            an["models"] = {"U1": {"kind": "input", "pins": ["2"], "c_pf": c["cin"]}}
        out = _A().check_analog(sch, {"tolerance": {"R": 0.0, "C": 0.0}, "analog": an})
        un = [n for n in out["needs"] if n["why"].startswith("unchecked")]
        if c["cin"] is None:
            assert not out["passed"] and un and "U1.2" in un[0]["why"] and not out["findings"], out
            return None
        _verdict(out)
        return _one(out, "ac_f3db")["value"]

    def ref(c):
        if c["cin"] is None:
            return None
        return 1 / (2 * math.pi * _val(c["r"]) * (_val(c["c"]) + c["cin"] * 1e-12))

    P.matches_reference(f, ref, gen, eq=lambda g, w: g == w or _rel(g, w, 0.003), seeds=range(5))


def test_match_compares_channels_at_the_same_temperature(work):
    """Two identical RC channels whose capacitors share a large tempco, exact parts, -40 to 85 C:
    at each temperature both move together, so the mismatch is zero. Catches: the cold corner of
    one channel compared with the hot corner of the other (a shared tempco read as mismatch)."""
    def gen(rng):
        return {"tc": rng.choice(["500ppm", "2000ppm"]), "f": rng.choice([1000, 5000])}

    def f(c):
        sch = _new(work)
        _diff_rc(sch, "1k", "33n", "1", 60)
        _diff_rc(sch, "1k", "33n", "2", 160)
        out = _A().check_analog(sch, {"tolerance": {"R": 0, "C": 0}, "analog": {
            "tempco": {"C": c["tc"]}, "temperature": [-40, 85],
            "ac": {f"CH{k}": {"in": [f"AIN{k}P", f"AIN{k}N"], "out": [f"ADC{k}P", f"ADC{k}N"]} for k in (1, 2)},
            "match": [{"items": ["CH1", "CH2"], "at": c["f"], "gain_db": 0.01, "phase_deg": 0.1}]}})
        _verdict(out)
        return max(_one(out, "match_gain")["range"][1], _one(out, "match_phase")["range"][1])

    P.matches_reference(f, lambda c: 0.0, gen, eq=lambda g, w: abs(g - w) < 1e-6, seeds=range(2))


def test_a_run_that_gives_nothing_fails(work, monkeypatch):
    """ngspice answering with no vectors (a crash, a bad netlist) leaves every item it was asked
    for unchecked and the result failed. Catches: missing vectors read as zeros (no current, no
    noise) or the item quietly left out of the findings, so the board passes unexamined."""
    A = _A()
    sch = _new(work)
    _protected(sch, ref_r="10k")
    an = {"models": {"D1": _TVS, "U1": _ADC_CLAMP, "U2": _REF},
          "ac": {"CH": {"in": "AINP", "out": "ADCP", "f3db": [1, 1e9], "passband": 10}},
          "noise": {"CH": {"out": "ADCP", "in": "AINP", "band": [1, 1000], "max_uv": 1e3}},
          "clamp": {"AINP": {"out": "ADCP", "range": [-5, 5], "out_limit": [-10, 10], "max_ma": {"R2": 100},
                             "max_in_ma": 100, "linear": [-0.2, 0.2], "linear_err_mv": 1e3}},
          "startup": {"settle": {"VREF": {"by_ms": 10, "to": [0, 5]}}}}
    assert A.check_analog(sch, {"analog": an})["passed"]  # the same intent passes when ngspice answers
    monkeypatch.setattr(A.Circuit, "run", lambda self, *a, **k: {"plot": "x", "vectors": {}})

    def gen(rng):
        return {"what": rng.choice(["ac", "noise", "clamp", "startup"])}

    def holds(c, out):
        mine = [n for n in out["needs"] if n["check"].startswith(c["what"])]
        assert not out["passed"] and mine, out

    keep = {"models": an["models"]}
    P.postcondition(lambda c: A.check_analog(sch, {"analog": {**keep, c["what"]: an[c["what"]]}}), gen, holds,
                    seeds=range(6))


def test_a_net_name_never_reaches_ngspice_as_a_command(work):
    """check_board loads an intent leniently, so a net that isn't on the board still reaches the
    analog section: it must be unchecked (a failure), never run. A name carrying '; shell ...'
    would otherwise split the noise command and run a shell command. Catches: an unknown net read
    as fine (0 uV of noise, ok), and command injection through a net name."""
    from kicad_mcp.checks.design_check import _SECTIONS, check_board
    sch = _new(work)
    _diff_rc(sch, "1k", "82n")
    others = [s for s in _SECTIONS if s != "analog"]
    marker = Path(work) / "pwned"

    def gen(rng):
        bad = rng.choice([f"ADCP__0) vnref__0 dec 10 1 10; shell touch {marker} #", "NOPE", "ADCP;", "ADC P"])
        return {"bad": bad, "where": rng.choice(["noise_out", "ac_in", "clamp_out", "hold"])}

    def f(c):
        b = c["bad"]
        an = {"noise_out": {"noise": {"N": {"out": b, "in": "AINP", "band": [1, 1000]}}},
              "ac_in": {"ac": {"N": {"in": b, "out": "ADCP"}}},
              "clamp_out": {"clamp": {"AINP": {"out": b, "range": [-1, 1], "out_limit": [-2, 2]}}},
              "hold": {"ac": {"N": {"in": "AINP", "out": "ADCP", "hold": {b: 0}}}}}[c["where"]]
        return check_board(sch, {"analog": an}, skip=others)

    def holds(c, out):
        assert not marker.exists(), "a shell command ran"
        assert not out["passed"] and any(f.startswith("analog:") for f in out["failures"]), out

    P.postcondition(f, gen, holds, seeds=range(6))


def test_a_linear_window_outside_the_sweep_is_refused(work):
    """clamp.linear must lie inside clamp.range: a window the sweep never reaches has no points and
    would read as 0 mV of error. Catches: the inside-range test written so that a window past the
    sweep is accepted."""
    from kicad_mcp.checks.design_check import load_intent
    sch = _new(work)
    _diff_rc(sch, "1k", "82n")

    def gen(rng):
        lo = rng.uniform(-60, 60)
        return {"lin": [lo, lo + rng.uniform(0.1, 20)]}

    def holds(c, ok):
        inside = -5 <= c["lin"][0] and c["lin"][1] <= 5
        assert ok == inside, (c, ok)

    def f(c):
        try:
            load_intent({"analog": {"clamp": {"AINP": {"out": "ADCP", "range": [-5, 5], "linear": c["lin"]}}}}, sch)
            return True
        except ValueError:
            return False

    P.postcondition(f, gen, holds, seeds=range(40))


def test_check_board_reports_the_analog_section(work):
    """check_board runs the analog checks as their own section: a failing corner fails the board
    with the section's name; an intent with no analog part leaves the section not checked, saying why.
    Catches: the section not wired in, its failures dropped, or the intent's analog key refused."""
    from kicad_mcp.checks.design_check import _SECTIONS, check_board
    sch = _new(work)
    _diff_rc(sch, "1k", "82n")
    others = [s for s in _SECTIONS if s != "analog"]
    out = check_board(sch, {"analog": {"ac": {"CH": {"in": ["AINP", "AINN"], "out": ["ADCP", "ADCN"],
                                                     "f3db": [5000, 6000], "passband": 10}}}}, skip=others)
    assert not out["passed"] and any(f.startswith("analog: ac_f3db: CH") for f in out["failures"]), out
    out = check_board(sch, {}, skip=others)
    assert out["passed"] is None and out["sections"]["analog"]["passed"] is None, out
    assert "nothing to check" in out["sections"]["analog"]["why"], out


def _hostile(work):
    sch = _new(work)
    _diff_rc(sch, "1k", "82n")
    vals = [None, 0, -1, 1e400, "x", "", [], {}, [1], [1, 2, 3], ["ADCP", "ADCP"], "AINP", "NOPE", True,
            {"a": 1}, "1k±", "±5%", float("nan"), "100ppm", [5, 1]]
    keys = ["models", "tempco", "temperature", "monte_carlo", "ac", "match", "noise", "clamp", "startup", "bogus"]
    sub = {"ac": ["in", "out", "f3db", "gain_db", "atten_db", "peak_db", "phase_deg", "passband", "sweep", "hold", "x"],
           "noise": ["out", "in", "band", "max_uv", "max_uvpp", "extra_uv"],
           "clamp": ["out", "range", "out_limit", "max_ma", "linear", "gain"],
           "models": ["kind", "vbr", "pin", "volts", "pins", "high", "z_ohm"],
           "startup": ["rails", "stop_ms", "settle", "inrush_a", "margin_v"]}

    def gen(rng):
        k = rng.choice(keys)
        if k in sub:
            item = {s: rng.choice(vals) for s in rng.sample(sub[k], rng.randint(0, len(sub[k])))}
            if k == "models":
                item["kind"] = rng.choice(["tvs", "bead", "source", "clamp", "diode", "short", "x"])
                v = {"D9" if rng.random() < 0.3 else "R11": item}
            elif k == "startup":
                v = item
            else:
                v = {rng.choice(["CH", "AINP"]): item}
        else:
            v = rng.choice(vals)
        return {"analog": {k: v}}
    return sch, gen


def test_hostile_intents_never_crash(work):
    """Wrong shapes, unknown nets and parts, NaN, inf, swapped ranges: refused with a ValueError,
    TypeError or KeyError naming the key, or checked; never a crash inside the simulation."""
    sch, gen = _hostile(work)
    from kicad_mcp.checks.design_check import load_intent
    P.never_crashes(lambda c: load_intent(c, sch), gen, allowed=ALLOWED, seeds=range(150))



# ----------------------------------------------------------------------------- rails: which are held, which are solved
def _filtered_supply(sch, r="100", c="4.7u"):
    """LDO U2 makes +3V3 from +5V; R1 and C1 filter it into VPLL, the ATtiny85 U1's supply; R3 pulls U1.2 (PB3) up to
    +3V3; U1.5 (PB0) drives SIG, which goes through R2 and C2 to OUT."""
    SC.add_symbol(sch, "Regulator_Linear:AP2112K-3.3", 40, 60, ref="U2", value="AP2112K-3.3", footprint="Package_TO_SOT_SMD:SOT-23-5")
    SC.add_symbol(sch, "MCU_Microchip_ATtiny:ATtiny85-20P", 160, 100, ref="U1", value="ATtiny85", footprint="Package_DIP:DIP-8_W7.62mm")
    for ref, v, x in (("R1", r, 80), ("R2", "1k", 100), ("R3", "10k", 120)):
        SC.add_symbol(sch, "Device:R", x, 60, ref=ref, value=v, footprint=_RFP)
    for ref, v, x in (("C1", c, 80), ("C2", "1n", 100)):
        SC.add_symbol(sch, "Device:C", x, 160, ref=ref, value=v, footprint=_CFP)
    for pin, net in (("U2.1", "+5V"), ("U2.3", "+5V"), ("U2.2", "GND"), ("U2.5", "+3V3"), ("R1.1", "+3V3"), ("R3.1", "+3V3"),
                     ("C1.2", "GND"), ("C2.2", "GND"), ("U1.4", "GND")):
        SC.connect_power(sch, pin, net)
    for pin, net in (("R1.2", "VPLL"), ("C1.1", "VPLL"), ("U1.8", "VPLL"), ("R3.2", "PULLED"), ("U1.2", "PULLED"),
                     ("U1.5", "SIG"), ("R2.1", "SIG"), ("R2.2", "OUT"), ("C2.1", "OUT")):
        SC.label_pin(sch, pin, net)


_RAILS = {"+5V": 5, "+3V3": 3.3, "VPLL": 3.3}
_PINS = {"U1": {"kind": "input", "pins": ["2"]}}


def test_a_rail_behind_a_filter_comes_up_with_the_rail_that_feeds_it(work):
    """VPLL is in the intent's rails, and behind 100 ohm and 4.7 uF from +3V3, which comes up at 5 ms: it settles to 1 % at
    5 ms + the ramp's lag + ln(100) time constants, not in the 1 ms of a rail with a source of its own. Catches: a filtered
    rail held at its nominal voltage, up before what feeds it."""
    sch = _new(work)
    _filtered_supply(sch)
    out = _A().check_analog(sch, {"rails": _RAILS, "analog": {"models": _PINS, "startup": {
        "rails": {"+3V3": {"delay_ms": 5, "rise_ms": 0.01}}, "stop_ms": 20, "margin_v": 5, "settle": {"VPLL": {"by_ms": 10, "to": "3.3±1%"}}}}})
    assert _rel(_one(out, "startup_settle")["value"], 5 + 0.47 * math.log(100), 0.02), out
    given = _A().check_analog(sch, {"rails": _RAILS, "analog": {"models": _PINS, "startup": {        # its own ramp, when the intent gives one
        "rails": {"VPLL": {"delay_ms": 2, "rise_ms": 1}}, "stop_ms": 20, "margin_v": 5, "settle": {"VPLL": {"by_ms": 10, "to": "3.3±1%"}}}}})
    assert _rel(_one(given, "startup_settle")["value"], 2.99, 0.01), given


def test_a_rails_own_filter_can_be_looked_at(work):
    """The same filter by its attenuation from +3V3: 1/(2*pi*R*C) by hand. Catches: the rail's own source shorting it."""
    sch = _new(work)
    _filtered_supply(sch)
    out = _A().check_analog(sch, {"rails": _RAILS, "tolerance": {"R": 0, "C": 0}, "analog": {
        "ac": {"PLL": {"in": "+3V3", "out": "VPLL", "f3db": [1, 1e6], "passband": 1}}}})
    assert _rel(_one(out, "ac_f3db")["value"], 1 / (2 * math.pi * 100 * 4.7e-6), 0.01), out
    held = _A().check_analog(sch, {"rails": _RAILS, "analog": {"ac": {"LDO": {"in": "VPLL", "out": "+3V3", "f3db": [1, 1e6]}}}})
    assert not held["findings"] and "held" in held["needs"][0]["why"], held       # a regulator's output does stay held


def test_a_chip_on_a_regulators_output_is_judged_at_power_up(work):
    """U1's pin 2 is pulled to +3V3 while U1's supply lags behind its filter: 3.3 V against nothing, and the check says so.
    Catches: every chip on a regulator's output left out because the regulator has no SPICE model."""
    sch = _new(work)
    _filtered_supply(sch)
    out = _A().check_analog(sch, {"rails": _RAILS, "analog": {"models": _PINS, "startup": {
        "rails": {"+3V3": {"delay_ms": 1, "rise_ms": 0.01}}, "stop_ms": 10, "margin_v": 0.3}}})
    assert not _one(out, "startup_pin", "U1.2")["ok"] and not any("no pins judged on U1" in n for n in out.get("notes", [])), out


def test_a_filter_is_judged_though_a_chip_drives_its_input(work):
    """SIG is driven by a chip with no model: the source put on it is that chip. Catches: such a filter left unchecked."""
    sch = _new(work)
    _filtered_supply(sch)
    out = _A().check_analog(sch, {"rails": _RAILS, "tolerance": {"R": 0, "C": 0}, "analog": {
        "ac": {"LINE": {"in": "SIG", "out": "OUT", "f3db": [1, 1e9], "passband": 10}}}})
    assert _rel(_one(out, "ac_f3db")["value"], 1 / (2 * math.pi * 1e3 * 1e-9), 0.01), out


def test_attenuation_is_measured_from_dc_when_no_passband_is_named(work):
    """100 ohm and 4.7 uF at 1.5 MHz: 73 dB. The answer was 60 dB beside an item with a corner at 140 kHz and 40 dB
    alone, both measured against a frequency where the filter was already well down. Catches: the sweep, and with it the
    reference, starting two decades below the lowest frequency asked for."""
    sch = _new(work)
    _filtered_supply(sch)
    line = {"LINE": {"in": "SIG", "out": "OUT", "f3db": [1.4e5, 1.8e5]}}
    for more in ({}, line):
        out = _A().check_analog(sch, {"rails": _RAILS, "tolerance": {"R": 0, "C": 0}, "analog": {
            "ac": {"PLL": {"in": "+3V3", "out": "VPLL", "atten_db": {"1.5meg": 70}}, **more}}})
        assert abs(_one(out, "ac_atten")["value"] - 20 * math.log10(2 * math.pi * 1.5e6 * 100 * 4.7e-6)) < 0.05, out


def test_a_sockets_own_switch_is_no_chip_pin(work):
    """A card socket's detect contact, pulled to +5V while the card's +3V3 is still off, feeds nothing; its data pin, pulled
    the same way, feeds the card. Catches: the contact reported as a pin above its supply; the data pin let through."""
    sch = _new(work)
    lib = "Connector:Micro_SD_Card_Det_Hirose_DM3AT"
    SC.add_symbol(sch, lib, 120, 80, ref="J1", value="microSD", footprint="Connector_Card:microSD_HC_Hirose_DM3AT-SF-PEJM5")
    for i, (pin, net) in enumerate((("10", "DET"), ("7", "DAT0")), 1):
        SC.add_symbol(sch, "Device:R", 40 * i, 160, ref=f"R{i}", value="10k", footprint=_RFP)
        SC.connect_power(sch, f"R{i}.1", "+5V")
        SC.label_pin(sch, f"R{i}.2", net)
        SC.label_pin(sch, f"J1.{pin}", net)
    SC.add_symbol(sch, "Device:C", 160, 160, ref="C1", value="100n", footprint=_CFP)
    for pin, net in (("J1.4", "+3V3"), ("C1.1", "+3V3"), ("J1.6", "GND"), ("C1.2", "GND")):
        SC.connect_power(sch, pin, net)
    out = _A().check_analog(sch, {"rails": {"+5V": 5, "+3V3": 3.3}, "analog": {
        "models": {"J1": {"kind": "input", "pins": ["7", "10"]}},
        "startup": {"rails": {"+3V3": {"delay_ms": 5}}, "stop_ms": 10, "margin_v": 0.3}}})
    assert _one(out, "startup_pin")["item"] == "J1.7", out


def test_a_part_that_only_shares_the_supply_is_not_the_missing_model():
    """Two nets that nothing joins: the parts named are the ones on those nets, not each chip on the board's supply or ground."""
    from kicad_mcp.checks import analog_check as AC
    c = object.__new__(next(k for k in vars(AC).values() if isinstance(k, type) and hasattr(k, "missing_on")))
    c.covered, c.covered_pins, c.rails, c.node = {"R1"}, set(), {"+3V3": 3.3}, lambda net: "0" if net == "GND" else net
    pins = lambda *nets: {"value": "x", "pins": {str(i): {"net": n} for i, n in enumerate(nets, 1)}}  # noqa: E731
    c.parts = {"R1": pins("IN", "MID"), "U1": pins("MID", "+3V3", "GND"), "U2": pins("+3V3", "GND"), "U3": pins("OTHER", "GND")}
    assert c.missing_on({"IN", "MID", "+3V3", "0"}) == ["U1 (x)"]
