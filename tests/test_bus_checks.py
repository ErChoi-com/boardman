"""The bus formulas check_design works out: I2C pull-ups (UM10204) and USB terminations (Type-C Rd,
the USB 2.0 full-speed pull-up), each against the textbook formula worked out here by hand, over
random E-series parts, with ok exactly when the worst case over the resistor tolerance (1 %) lies
inside the spec; and each case the maths can't be done in is a need, never a silent skip.
"""
from __future__ import annotations

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import schematic as SC
from test_design_check import _D, _find, _new, _one, _rel, _val

_RFP = "Resistor_SMD:R_0805_2012Metric"
_RP = ["1k", "1.5k", "2.2k", "3.3k", "4.7k", "6.8k", "10k"]
_MODES = {"standard": (1000, 3, 400), "fast": (300, 3, 400), "fast_plus": (120, 20, 550)}  # ns, mA, pF


def _r(sch, ref, a, b, value, x):
    """A resistor from net a to net b; a power net when it starts with + or is GND."""
    SC.add_symbol(sch, "Device:R", x, 60, ref=ref, value=value, footprint=_RFP)
    for pin, n in (("1", a), ("2", b)):
        (SC.connect_power if n.startswith("+") or n == "GND" else SC.label_pin)(sch, f"{ref}.{pin}", n)


def _usb_c(sch):
    SC.add_symbol(sch, "Connector:USB_C_Receptacle_USB2.0_16P", 30, 80, ref="J1", value="USB-C",
                  footprint="Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12")


def _between(rng_, lim):
    return lim[0] <= rng_[0] and rng_[1] <= lim[1]


def test_i2c_rise_sink_and_capacitance_match_um10204(work):
    """For each line: rise 0.8473 · Rp · Cb in ns with Rp the pull-ups in parallel, sink current
    (3.3 V − 0.4 V) / Rp in mA, Cb as given, each against the mode's limit. Catches: ln(0.7/0.3)
    replaced by RC or 2.2 RC, two pull-ups summed in series, VOL left out of the sink current, the
    mode's limits swapped."""
    def gen(rng):
        c = {"rp": [rng.choice(_RP) for _ in range(rng.choice([1, 1, 2]))], "mode": rng.choice(list(_MODES)),
             "cb": rng.choice([20, 50, 100, 200, 450])}
        rp = 1 / sum(1 / _val(r) for r in c["rp"])
        tr, iol, cbm = _MODES[c["mode"]]
        near = [(0.8473 * rp * c["cb"] * 1e-3, tr), (2.9 / rp * 1e3, iol)]
        return P.SKIP if any(abs(a - b) < 0.03 * b for a, b in near) else c

    def f(c):
        sch = _new(work)
        for i, r in enumerate(c["rp"]):
            _r(sch, f"R{i + 1}", "+3V3", "I2C_SCL", r, 40 + 30 * i)
        return _D().check_design(sch, {"i2c": {"I2C_SCL": {"mode": c["mode"], "cb_pf": c["cb"]}}})

    def holds(c, out):
        rp = 1 / sum(1 / _val(r) for r in c["rp"])
        tr, iol, cbm = _MODES[c["mode"]]
        for check, v, lim in (("i2c_rise", 0.8473 * rp * c["cb"] * 1e-3, tr), ("i2c_sink", 2.9 / rp * 1e3, iol),
                              ("i2c_bus_capacitance", c["cb"], cbm)):
            fnd = _one(out, check, "I2C_SCL")
            assert _rel(fnd["value"], v, 1e-3) and fnd["want"][1] == lim, (check, fnd, v, lim)
            lo, hi = (v, v) if check == "i2c_bus_capacitance" else (v * 0.99, v * 1.01) if check == "i2c_rise" \
                else (v / 1.01, v / 0.99)
            assert _rel(fnd["range"][0], lo, 2e-3) and _rel(fnd["range"][1], hi, 2e-3), (check, fnd, lo, hi)
            assert fnd["ok"] is (hi <= lim), (check, fnd)
        assert out["needs"] == [], out["needs"]

    P.postcondition(f, gen, holds, seeds=range(6), min_cases=4)


def test_i2c_line_without_its_capacitance_or_pullup_is_a_need(work):
    """A pulled-up SDA with no intent, and an intent naming SCL that has no pull-up: each is in
    needs, with no i2c finding and the design still passing. Catches: a default Cb invented, an
    intent line with nothing on it dropped silently."""
    sch = _new(work)
    _r(sch, "R1", "+3V3", "I2C_SDA", "4.7k", 40)
    _r(sch, "R2", "I2C_SCL", "GND", "100k", 80)
    out = _D().check_design(sch, {"i2c": {"I2C_SCL": {"mode": "fast", "cb_pf": 50}}})
    assert {(n["check"], n["part"]) for n in out["needs"]} == {("i2c_rise", "I2C_SDA"), ("i2c_rise", "I2C_SCL")}, out
    assert not [f for f in out["findings"] if f["check"].startswith("i2c")] and out["passed"], out
    try:
        _D().check_design(sch, {"i2c": {"I2C_SCL": {"mode": "fast", "cb_pf": 0}}})
    except ValueError as e:
        assert "cb_pf must be above 0" in str(e), e
    else:
        raise AssertionError("a bus of 0 pF passed")


def test_i2c_pullup_rail_voltage_and_its_tolerance(work):
    """A pull-up to a power net of unknown voltage (+VDC) is a need naming the rail to give, with no
    finding; given as a rail of 3.0 to 3.6 V, the sink current's range runs over the rail's corners
    as well as the resistor's: (3.0 − 0.4) / (Rp · 1.01) to (3.6 − 0.4) / (Rp · 0.99). Catches: the
    line skipped silently, the rail taken at its nominal voltage only."""
    sch = _new(work)
    _r(sch, "R1", "+VDC", "I2C_SDA", "2.2k", 40)
    spec = {"i2c": {"I2C_SDA": {"mode": "fast", "cb_pf": 50}}}
    out = _D().check_design(sch, spec)
    assert [(n["check"], n["part"]) for n in out["needs"]] == [("i2c_rise", "I2C_SDA")], out["needs"]
    assert "rails.+VDC" in out["needs"][0]["why"], out["needs"]
    assert not [f for f in out["findings"] if f["check"].startswith("i2c")], out["findings"]
    out = _D().check_design(sch, {**spec, "rails": {"+VDC": {"nom": 3.3, "min": 3.0, "max": 3.6}}})
    assert out["needs"] == [], out["needs"]
    fnd = _one(out, "i2c_sink", "I2C_SDA")
    assert _rel(fnd["value"], 2.9 / 2.2, 1e-3), fnd
    assert _rel(fnd["range"][0], 2.6 / (2.2 * 1.01), 2e-3) and _rel(fnd["range"][1], 3.2 / (2.2 * 0.99), 2e-3), fnd


def test_usb_c_rd_is_5k1_within_the_sink_tolerance(work):
    """The resistor from CC1 to ground against 5.1 kΩ ± 20 % (± rd_tol from the intent), worst case
    over its 1 %. Catches: the tolerance from the intent ignored, a 10k Rd (a USB-C mistake that
    leaves some chargers off) passing, a CC pulled up treated as a sink."""
    def gen(rng):
        c = {"rd": rng.choice(["3.9k", "4.3k", "4.7k", "5.1k", "5.6k", "6.2k", "10k"]),
             "tol": rng.choice([None, 0.10, 0.20])}
        t, r = c["tol"] or 0.20, _val(c["rd"])
        return P.SKIP if any(abs(r * s - 5100 * (1 + k * t)) < 30 for s in (0.99, 1.01) for k in (-1, 1)) else c

    def f(c):
        sch = _new(work)
        _usb_c(sch)
        SC.label_pin(sch, "J1.A5", "CC1")
        _r(sch, "R1", "CC1", "GND", c["rd"], 60)
        return _D().check_design(sch, {"usb": {"rd_tol": c["tol"]}} if c["tol"] else {})

    def holds(c, out):
        t, r = c["tol"] or 0.20, _val(c["rd"])
        fnd = _one(out, "usb_cc_rd", "CC1")
        assert _rel(fnd["want"][0], 5100 * (1 - t), 1e-6) and _rel(fnd["want"][1], 5100 * (1 + t), 1e-6), fnd
        assert _rel(fnd["range"][0], r * 0.99, 1e-6) and _rel(fnd["range"][1], r * 1.01, 1e-6), fnd
        assert fnd["ok"] is _between((r * 0.99, r * 1.01), (5100 * (1 - t), 5100 * (1 + t))), fnd

    P.postcondition(f, gen, holds, seeds=range(5), min_cases=4)

    sch = _new(work)
    _usb_c(sch)
    SC.label_pin(sch, "J1.A5", "CC1")
    _r(sch, "R1", "+5V", "CC1", "56k", 60)
    out = _D().check_design(sch, {})
    assert [(n["check"], n["part"]) for n in out["needs"]] == [("usb_cc_rd", "CC1")] and not _find(out, "usb_cc_rd"), out


def test_usb_full_speed_pullup_is_1k5_to_a_3v3_rail_even_behind_a_series_resistor(work):
    """D+ through a 22 Ω series resistor, then a pull-up to a rail: the pull-up against 1.5 kΩ ± 5 %
    and its rail against 3.0–3.6 V. No pull-up on either line is a need. Catches: the pull-up not
    found behind the series resistor, the series resistor taken for the pull-up, a pull-up to 5 V
    passing, a rail whose tolerance reaches below 3.0 V passing on its nominal voltage."""
    for rp, rail, rng in (("1.5k", "+3V3", None), ("1.8k", "+3V3", None), ("1.5k", "+5V", None),
                          ("1.5k", "+3V3", (2.9, 3.4))):
        sch = _new(work)
        _usb_c(sch)
        SC.label_pin(sch, "J1.A6", "DP")
        _r(sch, "R1", "DP", "USB_DP", "22", 60)
        _r(sch, "R2", rail, "USB_DP", rp, 90)
        rails = {rail: {"nom": 3.3, "min": rng[0], "max": rng[1]}} if rng else {}
        out = _D().check_design(sch, {"rails": rails})
        up, rv = _one(out, "usb_pullup", "USB_DP"), _one(out, "usb_pullup_rail", rail)
        assert up["parts"] == ["R2"] and _rel(up["value"], _val(rp), 1e-9), up
        assert list(up["want"]) == [1425, 1575] and list(rv["want"]) == [3.0, 3.6], (up, rv)
        assert up["ok"] is (rp == "1.5k") and rv["ok"] is (rail == "+3V3" and not rng), (up, rv)
        assert tuple(rv["range"]) == (rng or (rv["value"],) * 2), rv
        assert rv["value"] == (5.0 if rail == "+5V" else 3.3), rv
        assert out["needs"] == [], out["needs"]
    sch = _new(work)
    _usb_c(sch)
    SC.label_pin(sch, "J1.A6", "DP")
    _r(sch, "R1", "DP", "USB_DP", "22", 60)
    out = _D().check_design(sch, {})
    assert [(n["check"], n["part"]) for n in out["needs"]] == [("usb_pullup", "J1")] and not _find(out, "usb_pullup"), out
