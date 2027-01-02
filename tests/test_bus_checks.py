"""The bus formulas check_design works out: I2C pull-ups (UM10204) and USB terminations (Type-C Rd,
the USB 2.0 full-speed pull-up), each against the textbook formula worked out here by hand, over
random E-series parts, with ok exactly when the worst case over the resistor tolerance (1 %) lies
inside the spec; and each case the maths can't be done in is a need, never a silent skip.
"""
from __future__ import annotations

import pytest
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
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
    needs, with no i2c finding, and the design neither fails nor passes. Catches: a default Cb invented, an
    intent line with nothing on it dropped silently."""
    sch = _new(work)
    _r(sch, "R1", "+3V3", "I2C_SDA", "4.7k", 40)
    _r(sch, "R2", "I2C_SCL", "GND", "100k", 80)
    out = _D().check_design(sch, {"i2c": {"I2C_SCL": {"mode": "fast", "cb_pf": 50}}})
    assert {(n["check"], n["part"]) for n in out["needs"]} == {("i2c_rise", "I2C_SDA"), ("i2c_rise", "I2C_SCL")}, out
    assert not [f for f in out["findings"] if f["check"].startswith("i2c")], out
    assert out["passed"] is None and out["why"], out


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


def _chip(sch):
    """The microcontroller the lines go to: with no chip there is no port to check."""
    SC.add_symbol(sch, _MCU[0], 200, 100, ref="U1", value=_MCU[1])
    SC.label_pin(sch, "U1.33", "USB_DP")


def test_usb_full_speed_pullup_is_1k5_to_a_3v3_rail_even_behind_a_series_resistor(work):
    """D+ through a 22 Ω series resistor, then a pull-up to a rail: the pull-up against 1.5 kΩ ± 5 %
    and its rail against 3.0–3.6 V. No pull-up on either line is a need. Catches: the pull-up not
    found behind the series resistor, the series resistor taken for the pull-up, a pull-up to 5 V
    passing, a rail whose tolerance reaches below 3.0 V passing on its nominal voltage."""
    for rp, rail, rng in (("1.5k", "+3V3", None), ("1.8k", "+3V3", None), ("1.5k", "+5V", None),
                          ("1.5k", "+3V3", (2.9, 3.4))):
        sch = _new(work)
        _usb_c(sch)
        _chip(sch)
        SC.label_pin(sch, "J1.A6", "DP")
        _r(sch, "R1", "DP", "USB_DP", "22", 60)
        _r(sch, "R2", rail, "USB_DP", rp, 90)
        rails = {rail: {"nom": 3.3, "min": rng[0], "max": rng[1]}} if rng else {}
        out = _D().check_design(sch, {"rails": rails})
        up, rv = _one(out, "usb_pullup", "USB_DP"), _one(out, "usb_pullup_rail", rail)
        assert up["parts"] == ["R2"] and _rel(up["value"], _val(rp), 1e-9), up
        assert up["ok"] is (rp == "1.5k") and rv["ok"] is (rail == "+3V3" and not rng), (up, rv)
        assert tuple(rv["range"]) == (rng or (rv["value"],) * 2), rv
        assert out["needs"] == [], out["needs"]
    sch = _new(work)
    _usb_c(sch)
    _chip(sch)
    SC.label_pin(sch, "J1.A6", "DP")
    _r(sch, "R1", "DP", "USB_DP", "22", 60)
    out = _D().check_design(sch, {})
    assert [(n["check"], n["part"]) for n in out["needs"]] == [("usb_pullup", "J1")] and not _find(out, "usb_pullup"), out


# ----------------------------------------------------------------------------- nothing passed over in silence
_C16 = ("Connector:USB_C_Receptacle_USB2.0_16P", "USB-C")
_MCU = ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6")       # pin 32 PA11: USB_DM, 33 PA12: USB_DP
_PORT = {"GND": ["J1.A1", "R1.2", "R2.2", "U1.8"], "+5V": ["J1.A4"], "CC1": ["J1.A5", "R1.1"], "CC2": ["J1.B5", "R2.1"],
         "DP": ["J1.A6", "J1.B6", "R3.1"], "DN": ["J1.A7", "J1.B7", "R4.1"], "MDP": ["R3.2", "U1.33"], "MDN": ["R4.2", "U1.32"]}
_PARTS = {"J1": _C16, "U1": _MCU, "R1": "5.1k", "R2": "5.1k", "R3": "22", "R4": "22"}


def _port(work, change=None, parts=None, intent=None):
    """The good port with some nets rewired ({net: pins, or None}); check_design's answer."""
    import _validation as V
    nets = {n: p for n, p in {**_PORT, **(change or {})}.items() if p}
    used = {p.split(".")[0] for ps in nets.values() for p in ps}
    sch = V.schematic(work / f"p{len(list(work.iterdir()))}", {r: v for r, v in {**_PARTS, **(parts or {})}.items() if r in used}, nets)
    return _D().check_design(sch, intent or {})


def _bad(out):
    return {(f["check"], f["part"]) for f in out["findings"] if not f["ok"]}


def _need(out, check):
    return {n["part"]: n["why"] for n in out["needs"] if n["check"] == check}


def test_a_usb_c_port_with_a_cc_fault_fails_and_a_good_one_does_not(work):
    """Mistake caught: CC pins looked for from the nets, so a pin with nothing on it is never seen and removing
    both resistors reads better than having them; one resistor shared by both pins; a source's pull-ups, or CC
    pins that go to a chip, failed as if they were a sink's."""
    good = _port(work, intent={"usb": {"pullup": "internal"}})
    assert good["passed"] and not _bad(good) and not _need(good, "usb_cc_rd"), good
    both = {("usb_cc_open", "J1 CC1"), ("usb_cc_open", "J1 CC2")}
    assert _bad(_port(work, {"CC1": None, "CC2": None, "GND": ["J1.A1", "U1.8"]})) == both
    assert _bad(_port(work, {"CC2": None, "GND": ["J1.A1", "U1.8", "R1.2"]})) == {("usb_cc_open", "J1 CC2")}
    assert _bad(_port(work, {"CC2": ["J1.B5", "C1.1"], "GND": ["J1.A1", "U1.8", "R1.2", "C1.2"]}, {"C1": "1n"})) \
        == {("usb_cc_open", "CC2")}         # a capacitor sets no role
    shared = _port(work, {"CC1": ["J1.A5", "J1.B5", "R1.1"], "CC2": None, "GND": ["J1.A1", "U1.8", "R1.2"]})
    assert _bad(shared) == {("usb_cc_shared", "CC1")} and not _find(shared, "usb_cc_rd"), shared
    assert _bad(_port(work, {"CC1": None, "GND": ["J1.A1", "J1.A5", "U1.8", "R2.2"]})) == {("usb_cc_rd", "GND")}
    source = _port(work, {"CC1": ["J1.A5", "R1.1"], "CC2": ["J1.B5", "R2.1"], "GND": ["J1.A1", "U1.8"],
                          "+5V": ["J1.A4", "R1.2", "R2.2"]}, {"R1": "56k", "R2": "56k"})
    assert not _bad(source) and set(_need(source, "usb_cc_rd")) == {"CC1", "CC2"}, source
    chip = _port(work, {"CC1": ["J1.A5", "U1.10"], "CC2": ["J1.B5", "U1.11"], "GND": ["J1.A1", "U1.8"]})
    assert not _bad(chip) and "U1" in _need(chip, "usb_cc_rd")["CC1"], chip


def test_usb_data_lines_are_followed_to_the_chip(work):
    """Mistake caught: D+ and D− swapped between the connector and the chip, or shorted, passing in silence; a
    side guessed for a pin that doesn't state one; an open data pin not said."""
    good = _port(work)
    assert {f["part"] for f in _find(good, "usb_data_order")} == {"DP", "DN"} and not _need(good, "usb_data_order"), good
    swapped = {("usb_data_order", "DP"), ("usb_data_order", "DN")}
    assert _bad(_port(work, {"MDP": ["R3.2", "U1.32"], "MDN": ["R4.2", "U1.33"]})) == swapped       # at the chip
    assert _bad(_port(work, {"DP": ["J1.A7", "J1.B7", "R3.1"], "DN": ["J1.A6", "J1.B6", "R4.1"]})) == swapped
    short = _port(work, {"DP": ["J1.A6", "J1.B6", "J1.A7", "J1.B7", "R3.1"], "DN": None, "MDN": None})
    assert _bad(short) == {("usb_data_order", "DP")}, short
    dumb = _port(work, {"MDP": ["R3.2", "U1.10"], "MDN": ["R4.2", "U1.11"]})        # PA0, PA1: no USB function
    assert not _bad(dumb) and set(_need(dumb, "usb_data_order")) == {"DP", "DN"}, dumb
    half = _port(work, {"DP": ["J1.A6", "R3.1"]})
    assert _bad(half) == {("usb_data_lines", "J1")} and "B6" in _find(half, "usb_data_lines")[0]["formula"], half
    power = _port(work, {"DP": None, "DN": None, "MDP": None, "MDN": None, "GND": ["J1.A1", "R1.2", "R2.2"]})
    assert not _bad(power) and "power-only" in _find(power, "usb_data_lines")[0]["formula"], power


def test_a_data_line_is_followed_through_a_protection_part(work):
    """Mistake caught: D+ and D− swapped behind a USBLC6 that the lines run through (in on 1 and 3, out on 6 and 4) not
    seen, as the line stopped there; a wrong pull-up behind it excused by usb.pullup."""
    def port(dp, dn, **parts):
        return _port(work, {"GND": [*_PORT["GND"], "U2.2"], "+5V": ["J1.A4", "U2.5"], "+3V3": ["R5.1"] if parts else None,
                            "DP": ["J1.A6", "J1.B6", "U2.1"], "DN": ["J1.A7", "J1.B7", "U2.3"], "MDP": ["U2.6", *dp],
                            "MDN": ["U2.4", *dn]}, {"U2": ("Power_Protection:USBLC6-2SC6", "USBLC6-2SC6"), **parts},
                     {"usb": {"pullup": "internal"}})
    good = port(["U1.33"], ["U1.32"])
    assert good["passed"] is True and {f["part"] for f in _find(good, "usb_data_order")} == {"DP", "DN"}, good
    assert _bad(port(["U1.32"], ["U1.33"])) == {("usb_data_order", "DP"), ("usb_data_order", "DN")}
    assert ("usb_pullup", "MDP") in _bad(port(["U1.33", "R5.2"], ["U1.32"], R5="15k"))


def test_pull_ups_that_can_not_be_judged_are_said(work):
    """Mistake caught: an I2C line with no pull-up on the board, or a USB pull-up to a power net of unknown
    voltage, left out of the answer. Neither fails: the pull-up may be in a chip or on another board."""
    sch = _new(work)
    _r(sch, "R1", "SENSOR_SDA", "OTHER", "22", 40)
    out = _D().check_design(sch, {})
    assert set(_need(out, "i2c_rise")) == {"SENSOR_SDA"} and not _bad(out) and not out["passed"], out
    out = _port(work, {"+VDC": ["R5.1"], "MDP": ["R3.2", "U1.33", "R5.2"]}, {"R5": "1.5k"})
    assert "rails.+VDC" in _need(out, "usb_pullup")["MDP"] and not _bad(out), out


def test_the_side_of_a_usb_pin_is_read_from_its_name():
    from kicad_mcp.checks.bus_checks import usb_side
    for name, side in (("D+", "D+"), ("DP1", "D+"), ("USB_OTG_FS_DP", "D+"), ("GPIO19/USB_D-", "D−"), ("UD-", "D−"),
                       ("USBDM", "D−"), ("USB_DN", "D−"), ("USB_DP/USB_DM", None), ("PA12", None), ("SDP", None),
                       ("ADDN", None), ("USB_OTG_FS_ID", None), ("DM3", "D−"), ("VDD", None), ("CMD", None)):
        assert usb_side(name) == side, (name, usb_side(name), side)


def test_a_pull_up_the_board_can_not_show_is_settled_by_the_intent_and_said_so(work):
    """Mistake caught: a board whose chip has the USB pull-up inside never getting past 'partly checked'; the user's
    word shown as something the check found; a wrong pull-up on the board excused by it."""
    port = _port(work)
    assert "usb.pullup" in _need(port, "usb_pullup")["J1"], port
    for word in ("internal", "host"):
        out = _port(work, intent={"usb": {"pullup": word}})
        f, = _find(out, "usb_pullup")
        assert not out["needs"] and out["passed"] and f["stated"] and "not checked" in f["formula"], out
    out = _port(work, intent={"usb": {"pullup": {"J1": "host"}}})      # a board may have a device port and a host port
    assert not out["needs"] and "host" in _find(out, "usb_pullup")[0]["formula"], out
    with pytest.raises(KeyError, match="J9"):
        _port(work, intent={"usb": {"pullup": {"J9": "host"}}})
    out = _port(work, {"+3V3": ["R5.1"], "MDP": ["R3.2", "U1.33", "R5.2"]}, {"R5": "15k"}, {"usb": {"pullup": "internal"}})
    assert ("usb_pullup", "MDP") in _bad(out), out
    with pytest.raises(ValueError, match="usb.pullup"):
        _port(work, intent={"usb": {"pullup": "yes"}})
    sch = _new(work)
    _r(sch, "R1", "SENSOR_SDA", "OTHER", "22", 40)
    out = _D().check_design(sch, {"signals": {"pulled_internally": ["SENSOR_SDA"]}})
    assert not out["needs"] and _find(out, "i2c_rise")[0]["stated"], out


def test_what_could_not_be_checked_keeps_the_rest_from_passing(work):
    """Mistake caught: a CC resistor 'TBD' only listed in needs while check_design passes; worst_case passed with one
    of its nets not computed."""
    said = {"usb": {"pullup": "internal"}}
    assert _port(work, intent=said)["passed"] is True
    out = _port(work, parts={"R1": "TBD"}, intent=said)
    assert out["status"] == "partly checked" and out["passed"] is None and "TBD" in out["why"], out
    import _validation as V
    from kicad_mcp.checks.design_check import worst_case
    sch = V.schematic(work / "wc", {"R1": "10k", "R2": "10k", "R3": "10k", "SW1": ("Switch:SW_SPST", "SW")},
                      {"+5V": ["R1.1", "R3.1"], "MID": ["R1.2", "R2.1"], "GND": ["R2.2", "SW1.2"], "SEL": ["R3.2", "SW1.1"]})
    out = worst_case(sch, {"rails": {"+5V": 5}, "nets": {"MID": "2.5±5%", "SEL": [0, 5]}})
    assert out["nets"]["MID"]["ok"] and out["status"] == "partly checked" and "SEL" in out["why"], out
    assert worst_case(sch, {"rails": {"+5V": 5}, "nets": {"MID": "2.5±5%"}})["passed"] is True


def test_a_port_that_reaches_no_chip_is_not_checked(work):
    """Mistake caught: a USB-A charging port (D+ and D− joined and biased, or held by dividers: USB Battery Charging 1.2,
    and the maker's own dividers) failed as data lines shorted or pulled up wrongly."""
    import _validation as V
    a = ("Connector:USB_A", "USB_A")
    r = {"J1": a, "R1": "43k", "R2": "51k", "R3": "43k", "R4": "51k"}
    ports = ({"J1": a}, {"+5V": ["J1.1"], "GND": ["J1.4"], "DCP": ["J1.2", "J1.3"]}), \
        ({k: r[k] for k in ("J1", "R1", "R2")}, {"+5V": ["J1.1", "R1.1"], "GND": ["J1.4", "R2.2"], "DCP": ["J1.2", "J1.3", "R1.2", "R2.1"]}), \
        (r, {"+5V": ["J1.1", "R1.1", "R3.1"], "GND": ["J1.4", "R2.2", "R4.2"], "DP": ["J1.3", "R1.2", "R2.1"], "DN": ["J1.2", "R3.2", "R4.1"]})
    for i, (parts, nets) in enumerate(ports):
        out = _D().check_design(V.schematic(work / f"dcp{i}", parts, nets), {"rails": {"+5V": 5}})
        assert not _bad(out) and out["passed"] is None and "no chip" in _need(out, "usb_data_order")["J1"], out
        assert ("both on DCP" in out["why"]) is (i < 2) and '"charger"' in out["why"], out
        said = _D().check_design(V.schematic(work / f"said{i}", parts, nets), {"rails": {"+5V": 5}, "usb": {"pullup": "charger"}})
        assert said["passed"] is True and [f["stated"] for f in _find(said, "usb_data_order")] == [True], said
    for value, ok in (("1.5k", True), ("15k", False)):      # a pull-up on the line, the chip not on this sheet
        out = _D().check_design(V.schematic(work / f"dev{value}", {"J1": a, "R1": value, "R2": "22", "R3": "22"}, {
            "+5V": ["J1.1"], "GND": ["J1.4"], "+3V3": ["R1.1"], "DP": ["J1.3", "R1.2", "R2.1"], "DN": ["J1.2", "R3.1"]}),
            {"rails": {"+5V": 5, "+3V3": 3.3}, "usb": {"pullup": "device"}})
        assert _one(out, "usb_pullup", "DP")["ok"] is ok and _one(out, "usb_pullup_rail", "+3V3")["ok"], out
        assert "no chip" in _need(out, "usb_data_order")["J1"] and out["passed"] is not True, out
    mcu = ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6")
    out = _D().check_design(V.schematic(work / "two", {"J1": a, "J2": a, "U1": mcu}, {        # it excuses only the charging port
        "+5V": ["J1.1", "J2.1"], "GND": ["J1.4", "J2.4", "U1.8"], "DP": ["J1.3", "U1.33"], "DN": ["J1.2", "U1.32"],
        "DCP": ["J2.2", "J2.3"]}), {"rails": {"+5V": 5}, "usb": {"pullup": "charger"}})
    assert out["status"] == "partly checked" and set(_need(out, "usb_pullup")) == {"J1"}, out
    # joined at a chip: still a fault
    out = _D().check_design(V.schematic(work / "joined", {"J1": a, "U1": mcu}, {
        "+5V": ["J1.1"], "GND": ["J1.4", "U1.8"], "D": ["J1.2", "J1.3", "U1.33"]}), {})
    assert ("usb_data_order", "D") in _bad(out), out


def test_hub_ports_stacked_sockets_and_numbered_i2c_lines_are_seen(work):
    """Mistake caught: USBDP_DN1 (D+ of a hub's port 1) read as D−; a stacked socket's D1+ and D1−, and SCL1 / SDA1,
    skipped without a word."""
    import _validation as V
    from kicad_mcp.checks.bus_checks import usb_side
    for name, side in (("USBDP_DN1/PRT_DIS_P1", "D+"), ("USBDM_DN1/PRT_DIS_M1", "D−"), ("USBDP_UP", "D+"), ("USBDM_UP", "D−"),
                       ("D1+", "D+"), ("D2-", "D−"), ("D+", "D+"), ("DN1", "D−"), ("USB_OTG_FS_DM", "D−"), ("DP2", "D+")):
        assert usb_side(name) == side, name
    mcu = ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6")
    out = _D().check_design(V.schematic(work / "stack", {"J1": ("Connector:USB_A_Stacked", "USB2xA"), "U1": mcu}, {
        "+5V": ["J1.1"], "GND": ["J1.4", "U1.8"], "P1": ["J1.3", "U1.32"], "N1": ["J1.2", "U1.33"]}), {"usb": {"pullup": "host"}})
    assert {("usb_data_order", "P1"), ("usb_data_order", "N1"), ("usb_data_lines", "J1")} <= _bad(out), out
    out = _D().check_design(V.schematic(work / "i2c", {"U1": mcu, "J2": V.HEADER2}, {
        "SDA1": ["U1.43", "J2.1"], "SCL1": ["U1.42", "J2.2"], "GND": ["U1.8"]}), {})
    assert {"SDA1", "SCL1"} <= set(_need(out, "i2c_rise")), out


_BME = ("Sensor:BME280", "BME280")               # 3 SDI, 4 SCK, 5 SDO, 2 CSB, 6 VDDIO, 8 VDD, 1 and 7 GND
_EE = ("Memory_EEPROM:24LC02", "24LC02")          # 5 SDA, 6 SCL
_BUS = {"+3V3": ["R1.1", "R2.1"], "GND": ["U1.4"]}
_PULL = {"R1": "4.7k", "R2": "4.7k"}


def _order(work, parts, nets):
    import _validation as V
    out = _D().check_design(V.schematic(work / f"o{len(list(work.iterdir()))}", parts, nets), {})
    return {(f["part"], *f["parts"]): f["ok"] for f in _find(out, "i2c_order")}, _need(out, "i2c_order")


def test_swapped_i2c_lines_fail(work):
    """Mistake caught: a chip's SDA on the clock line and SCL on the data line said by nobody: against the net's name,
    against the other chips where the net has a neutral name, behind a series resistor, and at pins named SDI and SCK."""
    for clock, data, more in (("U1.5", "U1.6", {}), ("R3.1", "R4.1", {"Net3": ["R3.2", "U1.5"], "Net4": ["R4.2", "U1.6"]})):
        got, need = _order(work, {"U1": _EE, **_PULL, **({"R3": "33", "R4": "33"} if more else {})},
                           {**_BUS, "SENS_SCL": ["R1.2", clock], "SENS_SDA": ["R2.2", data], **more})
        assert got == {("SENS_SCL", "U1"): False, ("SENS_SDA", "U1"): False} and not need, got
    got, _ = _order(work, {"U1": _EE, "U2": _EE, **_PULL}, {**_BUS, "GND": ["U1.4", "U2.4"], "BUS_A": ["R1.2", "U1.6", "U2.5"],
                                                           "BUS_B": ["R2.2", "U1.5", "U2.6"]})
    assert got == {("BUS_A", "U1", "U2"): False, ("BUS_B", "U1", "U2"): False}, got
    got, _ = _order(work, {"U1": _EE, "U2": _BME, **_PULL}, {**_BUS, "BUS_A": ["R1.2", "U1.6", "U2.3"], "BUS_B": ["R2.2", "U1.5", "U2.4"]})
    assert got == {("BUS_A", "U2"): False, ("BUS_B", "U2"): False}, got


def test_swapped_i2c_lines_fail_behind_links_and_under_other_names(work):
    """Mistake caught: the line lost behind a 0 ohm link (0 is not 'no value'), a bead or a jumper drawn bridged; nets called I2C_CLK
    and I2C_DAT, or SENSOR_SCLK and SENSOR_SDATA, not taken for a bus; and KiCad's own Jetson demo: an EEPROM's SDA on
    the net where the other chips have their SCL."""
    jp, bead = ("Jumper:SolderJumper_2_Bridged", "JP"), ("Device:FerriteBead_Small", "600R@100MHz")
    for link in ("0", "0R", "0R0", jp, bead):
        a, z = ("JP1", "JP2") if link is jp else ("FB1", "FB2") if link is bead else ("R3", "R4")
        got, need = _order(work, {"U1": _EE, **_PULL, a: link, z: link}, {
            **_BUS, "SENS_SCL": ["R1.2", a + ".1"], "SENS_SDA": ["R2.2", z + ".1"], "N3": [a + ".2", "U1.5"], "N4": [z + ".2", "U1.6"]})
        assert got == {("SENS_SCL", "U1"): False, ("SENS_SDA", "U1"): False} and not need, (link, got)
    for clock, data in (("I2C_CLK", "I2C_DAT"), ("SENSOR_SCLK", "SENSOR_SDATA"), ("SMB_CLK", "SMB_DATA")):
        for c, d, ok in (("U1.5", "U1.6", False), ("U1.6", "U1.5", True)):
            got, _ = _order(work, {"U1": _EE, **_PULL}, {**_BUS, clock: ["R1.2", c], data: ["R2.2", d]})
            assert (False in got.values()) is not ok and (ok or got == {(clock, "U1"): False, (data, "U1"): False}), (clock, ok, got)
    ina = ("Sensor_Energy:INA219AxDCN", "INA219")                 # 5 SCL, 6 SDA
    got, _ = _order(work, {"U1": _EE, "U2": ina, "U3": ina, **_PULL}, {**_BUS, "I2C_{SYS}.SCL": ["R1.2", "U1.5", "U2.5", "U3.5"],
                                                                      "I2C_{SYS}.SDA": ["R2.2", "U1.6", "U2.6", "U3.6"]})
    assert {k for k, ok in got.items() if not ok} == {("I2C_{SYS}.SCL", "U1"), ("I2C_{SYS}.SDA", "U1")} and len(got) == 6, got


def test_i2c_lines_that_are_right_do_not_fail(work):
    """The boards the check above must leave alone."""
    good = {**_BUS, "I2C_SCL": ["R1.2", "U1.6"], "I2C_SDA": ["R2.2", "U1.5"]}
    got, need = _order(work, {"U1": _EE, **_PULL}, good)
    assert got == {("I2C_SCL", "U1"): True, ("I2C_SDA", "U1"): True} and not need, got
    names = (("SDA/SDI", "SCL/SCK"), ("SDI/SDA", "SCL/SPC"), ("SDA2", "SCL2"), ("SDAB", "SCLB"), ("I2C1_SDA", "I2C1_SCL"), ("SMBDAT", "SMBCLK"))
    from kicad_mcp.checks.bus_checks import _i2c_role
    for d, c in names:
        assert (_i2c_role(d)[0], _i2c_role(c)[0]) == ("SDA", "SCL"), (d, c)
    for n in ("PB6", "~{SCLR}", "SYSCLK", "SDO", "MISO", "PA9/SDA/SCL", "GND", ""):
        assert _i2c_role(n)[0] is None, n
    # a level shifter with neutral names, two buses of a mux, a sensor used with SPI on neutral or SPI names
    shift = ("Logic_LevelTranslator:TXS0102DCU", "TXS0102")
    got, need = _order(work, {"U1": _EE, "U2": shift, **_PULL}, {**good, "I2C_SCL": ["R1.2", "U1.6", "U2.5"], "I2C_SDA": ["R2.2", "U1.5", "U2.4"]})
    assert all(got.values()) and not need, got
    mux = ("Interface_Expansion:TCA9548APWR", "TCA9548A")      # 22 SCL, 23 SDA, 4 SD0, 5 SC0
    got, need = _order(work, {"U1": _EE, "U2": mux, **_PULL}, {**good, "I2C_SCL": ["R1.2", "U2.22"], "I2C_SDA": ["R2.2", "U2.23"],
                                                              "CH0_SDA": ["U2.4", "U1.5"], "CH0_SCL": ["U2.5", "U1.6"]})
    assert len(got) == 4 and all(got.values()) and not need, got
    for a, z in (("SPI_MOSI", "SPI_SCK"), ("N1", "N2"), ("SPI_SDATA", "SPI_SCLK"), ("SPI_SCLK", "SPI_DATA")):
        got, need = _order(work, {"U1": _EE, "U2": _BME, **_PULL}, {**good, a: ["U2.3"], z: ["U2.4"]})
        assert set(got) == {("I2C_SCL", "U1"), ("I2C_SDA", "U1")} and all(got.values()) and not need, got
    got, need = _order(work, {"U1": _EE, "U2": _BME, **_PULL}, {**good, "I2C_SCL": ["R1.2", "U1.6", "U2.4"], "I2C_SDA": ["R2.2", "U1.5", "U2.3"]})
    assert all(got.values()) and not need, got
    pic = ("MCU_Microchip_PIC16:PIC16F1454-IML", "PIC16F1454")     # 9 SCK/SCL/RC0, 8 SDI/SDA/RC1: could be plain port pins here
    got, need = _order(work, {"U1": _EE, "U2": pic, **_PULL}, {**good, "I2C_SCL": ["R1.2", "U1.6", "U2.8"], "I2C_SDA": ["R2.2", "U1.5", "U2.9"]})
    assert all(got.values()) and set(need) == {"I2C_SCL", "I2C_SDA"}, (got, need)


_STRAPS = ("GND", "+3V3", "open", "R 10k GND", "R 10k +3V3", "R 24k9 GND", "R 16k2 GND", "C 100n GND", "MCU")


def _two_chips(c):
    """Two like chips on one bus, each pin held as c says (nets of their own have a name of their own), as the check's own view of a netlist."""
    from kicad_mcp.checks import design_check as D
    parts, nets = {}, {"SCL": [("U1", "1"), ("U2", "1")], "SDA": [("U1", "2"), ("U2", "2")], "GND": [], "+3V3": []}

    def add(ref, value, ends, lib="Device:X"):
        parts[ref] = {"lib": lib, "value": value, "pins": {str(k): {"name": n, "net": net, "type": t} for k, (n, net, t) in enumerate(ends, 1)}}
        for k, (_, net, _) in enumerate(ends, 1):
            if not net.startswith("unconnected-") and (ref, str(k)) not in nets.setdefault(net, []):
                nets[net].append((ref, str(k)))
    small = 0
    for u in (1, 2):
        ends = [("SCL", "SCL", "input"), ("SDA", "SDA", "bidirectional")]
        for i, (name, kind, straps) in enumerate(c["pins"]):
            how = straps[u - 1]
            net = f"unconnected-(U{u}-{name})" if how == "open" else how if how in ("GND", "+3V3") else f"U{u}_{i}"
            ends.append((name, net, kind))
            if " " in how:
                letter, value, to = how.split()
                small += 1
                add(f"{letter}{small}", value, [("~", net, "passive"), ("~", to, "passive")])
            elif how == "MCU":
                nets.setdefault(net, []).append(("U9", f"{u}{i}"))
        add(f"U{u}", "SENSOR", ends, "Sensor:SENSOR")
    parts["U9"] = {"lib": "MCU_ST:X", "value": "X", "pins": {}}
    b = object.__new__(D._Board)
    b.parts, b.nets, b.it = parts, nets, {"rails": {}}
    b.pins = {r: {} for r in parts}
    for n, at in nets.items():
        for r, p in at:
            b.pins[r][p] = n
    return b


def test_two_like_chips_fail_only_when_every_pin_is_held_alike():
    """Random pins under makers' names, each chip's held at random. Catches: two LTC3886 whose ASEL0 resistors differ (24k9, 16k2) failed as one address;
    a difference that is dropped without a word; an address set by equal resistors not seen; two ADS1115 with ADDR on ground let
    through because their signals differ; a chip's INT output or its bypass capacitor taken for a strap."""
    from kicad_mcp.checks import bus_checks as BC

    def gen(rng):
        pins = []
        for name in rng.sample(["ASEL0", "ADCIN1", "GSA1", "CONFIG", "MODE", "A0", "ADDR", "INT", "VCAP", "XIN"], rng.randint(0, 4)):
            one = rng.choice(_STRAPS)
            pins.append((name, "open_collector" if name == "INT" else "input", (one, one if rng.random() < 0.7 else rng.choice(_STRAPS))))
        return {"pins": pins}

    def run(c):
        findings, needs = [], []
        BC.i2c_addresses(_two_chips(c), findings, needs, None, lambda *a: a)
        return findings, needs

    def holds(c, out):
        findings, needs = out
        differ = {n for n, kind, (a, b) in c["pins"] if kind == "input" and (a != b or a == "MCU")}     # a pin of the processor each: held as it likes
        if any(n in ("A0", "ADDR") for n, *_ in c["pins"]) and not differ & {"A0", "ADDR"}:     # they say the address: signals differ as they may, only a strap to a rail counts
            differ = {n for n, kind, (a, b) in c["pins"] if kind == "input" and a != b and {a, b} & {"GND", "+3V3"}}
        if differ & {"A0", "ADDR"}:
            assert not findings and not needs, out
        elif differ:
            assert not findings and len(needs) == 1 and all(n in needs[0]["why"] for n in differ) and "not checked" in needs[0]["why"], (differ, out)
        else:
            assert len(findings) == 1 and findings[0][2] == ["U1", "U2"] and not needs, out
    P.postcondition(run, gen, holds, seeds=range(300))


def test_a_resistors_value_is_read_out_of_its_makers_name():
    """Catches: 44 messages on KiCad's Jetson demo that R0402_4K7_1% says no resistance; the case size or the tolerance taken for it; a guess where two could be."""
    from kicad_mcp.checks import bus_checks as BC
    for text, want in (("R0402_4K7_1%", 4700), ("R_0R_0402", 0), ("R_22R_0402", 22), ("RES 4.7K 0402", 4700), ("4k7", 4700), ("10K0", 10000), ("0", 0), ("R0402", None),
                       ("R", None), ("", None), ("DNP", None), ("R_10R_22R", None), ("R_0402_1%", None)):
        assert BC._ohms(text) == want, text


def test_straps_are_compared_by_what_they_are_not_by_how_they_are_written():
    """Catches: two chips held by 10k and 10K0, or by a wire and 0 ohm, not seen to share an address; two whose strap resistors were both left at "R" called alike."""
    from kicad_mcp.checks import bus_checks as BC

    def said(a, b):
        findings, needs = [], []
        BC.i2c_addresses(_two_chips({"pins": [("ADCIN1", "input", (a, b))]}), findings, needs, None, lambda *x: x)
        return len(findings), len(needs)
    for a, b, alike in (("R 10k GND", "R 10K0 GND", True), ("R 0R GND", "GND", True), ("R 0 GND", "R 0R0 GND", True), ("R 10k GND", "R 10k +3V3", False),
                        ("R R GND", "R R GND", False), ("R 0R GND", "+3V3", False)):
        assert said(a, b) == ((1, 0) if alike else (0, 1)), (a, b, said(a, b))
