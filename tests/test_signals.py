"""check_signals finds what ERC can not see about how the parts talk: two different inputs of one
chip tied together (NodeX's DRV8833 BIN1/BIN2), a chip on a higher supply driving an input that
only tolerates a lower one, a high level too low for the receiver's threshold, and an open-drain
line (I2C, interrupt) with nothing to pull it up.

The ways to get it wrong: a power or ground net taken for tied inputs (every chip has several
GND pins), same-named pins counted as different, the margin or the threshold left out, a waiver
that waives more than it names, a receiver's own rating (5 V tolerant) ignored, a pull-up to a
rail missed or one to another signal counted. Each case is a small schematic with library parts.
"""
from __future__ import annotations

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

ALLOWED = (ValueError, TypeError, KeyError)
MARGIN, VIH = 0.3, 0.7          # signals.CROSS_MARGIN_V, signals.VIH_RATIO, written out
R5 = {"nom": 5.0, "min": 4.75, "max": 5.25}
R33 = {"nom": 3.3, "min": 3.2, "max": 3.4}
_n = [0]


def _S():
    from kicad_mcp.checks import signals
    return signals


def _new(work):
    _n[0] += 1
    return create_project(str(work / f"sig{_n[0]}"), "sig")["schematic"]


def _gates(work, hi_rail="+5V", lo_rail="+3V3"):
    """U1 74AHC1G04 on hi_rail, U2 74LVC1G04 on lo_rail. U1 pin 4 (Y) -> FWD -> U2 pin 2 (A);
    U2 pin 4 (Y) -> BACK -> U1 pin 2 (A)."""
    sch = _new(work)
    SC.add_symbol(sch, "74xGxx:74AHC1G04", 40, 40, ref="U1", value="74AHC1G04", footprint="Package_TO_SOT_SMD:SOT-23-5")
    SC.add_symbol(sch, "74xGxx:74LVC1G04", 120, 40, ref="U2", value="74LVC1G04", footprint="Package_TO_SOT_SMD:SOT-23-5")
    SC.connect_power(sch, "U1.5", hi_rail)
    SC.connect_power(sch, "U1.3", "GND")
    SC.connect_power(sch, "U2.5", lo_rail)
    SC.connect_power(sch, "U2.3", "GND")
    SC.label_pin(sch, "U1.4", "FWD")
    SC.label_pin(sch, "U2.2", "FWD")
    SC.label_pin(sch, "U2.4", "BACK")
    SC.label_pin(sch, "U1.2", "BACK")
    return sch


def _it(rails=("+5V", "+3V3"), **kw):
    return {"rails": {n: {"+5V": R5, "+3V3": R33}[n] for n in rails}, **kw}


def _has(res, check, net=None, part=None, where="findings"):
    return [f for f in res[where] if f["check"] == check and (net is None or f["net"] == net)
            and (part is None or part in (f.get("driver"), f.get("receiver"), f.get("part")))]


def test_a_higher_supply_driving_a_lower_input_fails_unless_it_tolerates_it(work):
    """The driver's supply at its highest against the receiver's at its highest plus the margin, or against vin_max.
    Catches: the driver judged at its supply's nominal or lowest voltage, vin_max left out."""
    sch = _gates(work)

    def gen(rng):
        top = rng.choice([3.5, 3.7, 3.71, 3.75, 5.25])
        low = top * rng.choice([1.0, 0.95, 0.8, 0.65])          # judged at its highest, however low it may fall
        hi = {"nom": (top + low) / 2, "min": low, "max": top}
        vin = rng.choice([None, 3.6, 5.5])
        return {"hi": hi, "vin_max": vin}

    def check(c):
        it = {"rails": {"+5V": c["hi"], "+3V3": R33}}
        if c["vin_max"] is not None:
            it["parts"] = {"U2": {"vin_max": c["vin_max"]}}
        res = _S().check_signals(sch, it)
        limit = c["vin_max"] if c["vin_max"] is not None else R33["max"] + MARGIN
        bad = c["hi"]["max"] > limit + 1e-9
        got = _has(res, "cross_domain", "FWD")
        assert bool(got) == bad, (c, res["findings"])
        if bad:
            f = got[0]
            assert f["driver"] == "U1.4" and f["receiver"] == "U2.2"
            assert abs(f["value"] - c["hi"]["max"]) < 1e-9 and abs(f["limit"] - limit) < 1e-9, f
        assert res["passed"] == (not bad)
    P.for_all(gen, check, seeds=range(20))


def test_a_low_high_level_into_a_higher_threshold_warns(work):
    sch = _gates(work)
    res = _S().check_signals(sch, _it())
    w = _has(res, "logic_level", "BACK", where="warnings")
    assert w and w[0]["driver"] == "U2.4" and w[0]["receiver"] == "U1.2", res["warnings"]
    assert abs(w[0]["value"] - R33["min"]) < 1e-9 and abs(w[0]["limit"] - VIH * R5["max"]) < 1e-9
    # a threshold between the driver's min and max high level: judged at its min, so still a warning
    lo5 = {"nom": 4.65, "min": 4.5, "max": 4.8}                       # 0.7 x 4.8 = 3.36, inside 3.2..3.4
    res = _S().check_signals(sch, {"rails": {"+5V": lo5, "+3V3": R33}})
    w = _has(res, "logic_level", "BACK", where="warnings")
    assert w and abs(w[0]["limit"] - VIH * 4.8) < 1e-9 and abs(w[0]["value"] - R33["min"]) < 1e-9, res["warnings"]
    res = _S().check_signals(sch, _it(parts={"U1": {"vih": 2.0}}))   # an HCT part: TTL threshold
    assert not _has(res, "logic_level", "BACK", where="warnings")
    # same supply both ends: nothing to say either way
    sch = _gates(work, lo_rail="+5V")
    res = _S().check_signals(sch, _it(rails=("+5V",)))
    assert not _has(res, "logic_level", where="warnings") and not _has(res, "cross_domain"), res


def test_a_high_level_is_judged_at_the_drivers_lowest_supply(work):
    """Supplies and thresholds drawn at random. Catches: the level taken at the nominal supply, so a 3.0 to 3.6 V part passes into a 3.15 V threshold."""
    sch = _gates(work)

    def gen(rng):
        nom = rng.choice([3.0, 3.3])
        return {"low": {"nom": nom, "min": round(nom * rng.choice([0.9, 0.95, 1]), 3), "max": round(nom * 1.05, 3)}, "vih": rng.choice([2.0, 2.8, 2.9, 3.0, 3.05, 3.2, 3.5])}

    def warned(c):
        w = _has(_S().check_signals(sch, {"rails": {"+5V": R5, "+3V3": c["low"]}, "parts": {"U1": {"vih": c["vih"]}}}), "logic_level", "BACK", where="warnings")
        return [x["value"] for x in w]
    P.matches_reference(warned, lambda c: [c["low"]["min"]] if c["low"]["min"] < c["vih"] else [], gen, seeds=range(30))


def _drv(work, tie=("9", "10"), extra=None, grounded=()):
    sch = _new(work)
    SC.add_symbol(sch, "Driver_Motor:DRV8833PWP", 60, 60, ref="U1", value="DRV8833",
                  footprint="Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm_Mask2.46x2.31mm_ThermalVias")
    SC.connect_power(sch, "U1.12", "+5V")
    SC.connect_power(sch, "U1.13", "GND")
    SC.connect_power(sch, "U1.17", "GND")
    SC.connect_power(sch, "U1.1", "+5V")        # nSLEEP high: an input on a rail is not 'tied inputs'
    for p in ("15", "16"):
        if p in grounded:
            SC.connect_power(sch, f"U1.{p}", "GND")
        elif p not in (extra or {}):
            SC.label_pin(sch, f"U1.{p}", f"IN_{p}")
    for p in ("9", "10"):
        if p not in (extra or {}):
            SC.label_pin(sch, f"U1.{p}", "BIN" if p in tie else f"IN_{p}")
    for p, n in (extra or {}).items():
        SC.label_pin(sch, f"U1.{p}", n)
    return sch


def test_two_different_inputs_tied_together_warn_unless_allowed(work):
    """A warning, not a failure: on 27 real boards every tie found was deliberate (ganged buffer
    enables, mode straps, an unused op-amp's inputs to a bias). NodeX's BIN1/BIN2 is still listed."""
    sch = _drv(work)
    res = _S().check_signals(sch, _it(rails=("+5V",)))
    f = _has(res, "tied_inputs", "BIN", where="warnings")
    assert f and set(f[0]["pins"]) == {"BIN1", "BIN2"} and f[0]["part"] == "U1", res["warnings"]
    assert res["passed"] and not _has(res, "tied_inputs"), res["findings"]
    assert not _has(res, "tied_inputs", "+5V", where="warnings") and not _has(res, "tied_inputs", "GND", where="warnings")
    ok = _S().check_signals(sch, _it(rails=("+5V",), signals={"allow_tied": {"U1": ["BIN1", "BIN2"]}}))
    assert not _has(ok, "tied_inputs", where="warnings"), ok
    # a waiver names pins: it does not cover a third input tied to the same net
    sch = _drv(work, extra={"16": "BIN"})
    res = _S().check_signals(sch, _it(rails=("+5V",), signals={"allow_tied": {"U1": ["BIN1", "BIN2"]}}))
    assert _has(res, "tied_inputs", "BIN", where="warnings"), res["warnings"]
    # untied, and two unused inputs strapped to ground (a rail, not a signal): nothing
    sch = _drv(work, tie=(), grounded=("15", "16"))
    res = _S().check_signals(sch, _it(rails=("+5V",)))
    assert not _has(res, "tied_inputs", where="warnings"), res["warnings"]


def test_inputs_strapped_to_a_supply_are_not_tied_inputs(work):
    """A supply the intent does not name is still a supply: by its name (P3V3_AUX, FLASH_PWR,
    VCC_IO), or because chips draw power from it (power_in of two parts, or a power_out). One
    part's power_in pin alone does not make a net a supply: symbols mistype pins (DRV8833's VINT
    on the tied net here), and that would hide a real tie."""
    for net in ("P3V3_AUX", "FLASH_PWR", "VCC_IO"):
        sch = _drv(work, tie=(), extra={"9": net, "10": net})
        res = _S().check_signals(sch, _it(rails=("+5V",)))
        assert not _has(res, "tied_inputs", net, where="warnings"), (net, res["warnings"])
    # BIN1, BIN2 and U1's own VINT (power_in) on a plainly named net: still a tie
    sch = _drv(work, extra={"14": "BIN"})
    res = _S().check_signals(sch, _it(rails=("+5V",)))
    assert _has(res, "tied_inputs", "BIN", where="warnings"), res["warnings"]
    # ... unless another chip is powered from it: then it is a supply
    SC.add_symbol(sch, "74xGxx:74LVC1G04", 140, 40, ref="U2", value="74LVC1G04", footprint="Package_TO_SOT_SMD:SOT-23-5")
    SC.label_pin(sch, "U2.5", "BIN")
    SC.connect_power(sch, "U2.3", "GND")
    res = _S().check_signals(sch, _it(rails=("+5V",)))
    assert not _has(res, "tied_inputs", "BIN", where="warnings"), res["warnings"]


def test_a_connectors_inputs_on_one_net_are_not_tied_inputs(work):
    """A connector's pins are typed for the far end; two on one net is wiring, not a chip's
    inputs shorted (ESP32-PoE's magjack RCT/TCT, Jetson's VCC_IN pins)."""
    sch = _new(work)
    SC.add_symbol(sch, "Connector:Micro_SD_Card", 60, 60, ref="J1", value="SD",
                  footprint="Connector_Card:microSD_HC_Hirose_DM3AT-SF-PEJM5")
    SC.label_pin(sch, "J1.3", "SD_X")   # CMD, typed input
    SC.label_pin(sch, "J1.5", "SD_X")   # CLK, typed input
    res = _S().check_signals(sch, _it(rails=()))
    assert not _has(res, "tied_inputs", where="warnings") and not _has(res, "tied_inputs"), res


def test_a_usb_ports_data_lines_do_not_swing_to_its_5_v(work):
    """Mistake caught: a host port's D+ and D- said to drive the 3.3 V USB chip up to VBUS, 5.25 V."""
    import _validation as V
    sch = V.schematic(work / "usb", {"J1": ("Connector:USB_A", "USB_A"), "U1": ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6")}, {
        "+5V": ["J1.1"], "GND": ["J1.4", "U1.8"], "DP": ["J1.3", "U1.33"], "DM": ["J1.2", "U1.32"]})
    it = {"rails": {"+5V": R5}, "parts": {"U1": {"vin_max": 3.6, "vih": 2.0}}}
    res = _S().check_signals(sch, it)
    assert not _has(res, "cross_domain") and not res["warnings"], res
    it["parts"]["U1"]["vin_max"] = 3.3       # a chip that doesn't take what USB allows is still found
    assert _has(_S().check_signals(sch, it), "cross_domain")


def _i2c(work, pull=None):
    sch = _new(work)
    SC.add_symbol(sch, "Sensor_Temperature:LM75B", 60, 60, ref="U1", value="LM75B", footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    SC.connect_power(sch, "U1.8", "+3V3")
    SC.connect_power(sch, "U1.4", "GND")
    for p in ("5", "6", "7"):
        SC.connect_power(sch, f"U1.{p}", "GND")
    SC.label_pin(sch, "U1.1", "SDA")
    SC.label_pin(sch, "U1.2", "SCL")
    SC.label_pin(sch, "U1.3", "ALERT_N")
    for i, (net, to) in enumerate((pull or {}).items()):
        SC.add_symbol(sch, "Device:R", 120 + 20 * i, 60, ref=f"R{i + 1}", value="4k7", footprint="Resistor_SMD:R_0603_1608Metric")
        SC.label_pin(sch, f"R{i + 1}.1", net)
        (SC.connect_power if to.startswith("+") else SC.label_pin)(sch, f"R{i + 1}.2", to)
    return sch


def test_open_drain_lines_need_a_pull_up_to_a_rail(work):
    res = _S().check_signals(_i2c(work), _it(rails=("+3V3",)))
    warned = {w["net"] for w in _has(res, "pull_up", where="warnings")}
    assert warned == {"SDA", "SCL", "ALERT_N"}, res["warnings"]
    res = _S().check_signals(_i2c(work, {"SDA": "+3V3", "SCL": "+3V3", "ALERT_N": "OTHER"}), _it(rails=("+3V3",)))
    warned = {w["net"] for w in _has(res, "pull_up", where="warnings")}
    assert warned == {"ALERT_N"}, ("a resistor to another signal is not a pull-up", res["warnings"])
    res = _S().check_signals(_i2c(work), _it(rails=("+3V3",), signals={"pulled_internally": ["SDA", "SCL", "ALERT_N"]}))
    assert not _has(res, "pull_up", where="warnings")


def _imu(work, cs):
    """A motion sensor whose clock and data pins are called SCL and SDA whichever bus it is on, and a chip that drives it.
    cs: what the sensor's chip select is joined to, a net of the other chip or a rail."""
    from kicad_mcp.design.netlist_design import _symbol_pins
    sch = _new(work)
    SC.add_symbol(sch, "Sensor_Motion:ISM330DHCX", 60, 60, ref="U1", value="ISM330DHCX", footprint="x:y")
    SC.add_symbol(sch, "74xGxx:74LVC1G86", 160, 60, ref="U2", value="74LVC1G86", footprint="x:y")
    name = {k: f"U1.{v[0]}" for k, v in _symbol_pins("Sensor_Motion:ISM330DHCX", None)[0].items()}
    for pin, net in (("SCL", "CK"), ("SDA", "SI")):
        SC.label_pin(sch, name[pin], net)
    for pin in ("VDD", "VDDIO"):
        SC.connect_power(sch, name[pin], "+3V3")
    (SC.connect_power if cs.startswith("+") else SC.label_pin)(sch, name["CS"], cs)
    SC.label_pin(sch, "U2.4", "SEL")
    return sch


def test_a_sensor_wired_for_spi_wants_no_i2c_pull_ups(work):
    """Its select goes to a chip, so SCL and SDA are SPI's clock and data: neither check asks for pull-ups. Its select on
    a rail makes it I2C, and both ask. Mistake caught: four lines of a flight controller's two sensors flagged."""
    from kicad_mcp.checks.design_check import check_design
    for cs, want in (("SEL", set()), ("+3V3", {"CK", "SI"})):
        sch = _imu(work / cs.strip("+"), cs)
        warned = {w["net"] for w in _has(_S().check_signals(sch, _it(rails=("+3V3",))), "pull_up", where="warnings")}
        assert warned == want, (cs, warned)
        needs = check_design(sch, _it(rails=("+3V3",)))["needs"]
        assert {n["part"] for n in needs if n["check"] == "i2c_rise"} == want, (cs, needs)


def test_an_open_drain_line_driving_an_led_to_a_rail_needs_no_pull_up(work):
    """An open-drain pin sinking an LED (charger status, pico-ice's LED_B) is pulled up through
    the LED and its resistor. Only an LED counts, and only one whose other side reaches a rail:
    a TVS diode to ground or a clamp diode to the rail on an I2C line pulls nothing up."""
    def led(sch, anode_to):
        SC.add_symbol(sch, "Device:LED", 160, 60, ref="D1", value="LED", footprint="LED_SMD:LED_0603_1608Metric")
        SC.label_pin(sch, "D1.1", "ALERT_N")        # K
        SC.label_pin(sch, "D1.2", "LED_A")          # A
        SC.add_symbol(sch, "Device:R", 180, 60, ref="R9", value="1k", footprint="Resistor_SMD:R_0603_1608Metric")
        SC.label_pin(sch, "R9.1", "LED_A")
        (SC.connect_power if anode_to.startswith("+") else SC.label_pin)(sch, "R9.2", anode_to)
        return sch
    res = _S().check_signals(led(_i2c(work), "+3V3"), _it(rails=("+3V3",)))
    warned = {w["net"] for w in _has(res, "pull_up", where="warnings")}
    assert warned == {"SDA", "SCL"}, res["warnings"]
    res = _S().check_signals(led(_i2c(work), "NOWHERE"), _it(rails=("+3V3",)))
    assert "ALERT_N" in {w["net"] for w in _has(res, "pull_up", where="warnings")}, res["warnings"]
    sch = _i2c(work)
    SC.add_symbol(sch, "Device:D_TVS", 160, 60, ref="D2", value="TVS", footprint="Diode_SMD:D_SOD-323")
    SC.label_pin(sch, "D2.1", "SDA")
    SC.connect_power(sch, "D2.2", "GND")
    SC.add_symbol(sch, "Device:D", 160, 80, ref="D3", value="BAT54", footprint="Diode_SMD:D_SOD-323")
    SC.label_pin(sch, "D3.2", "SCL")               # A on the line, K on the rail: a clamp, not a pull-up
    SC.connect_power(sch, "D3.1", "+3V3")
    res = _S().check_signals(sch, _it(rails=("+3V3",)))
    assert {"SDA", "SCL"} <= {w["net"] for w in _has(res, "pull_up", where="warnings")}, res["warnings"]


def test_bad_signal_intent_is_refused(work):
    sch = _drv(work)
    bad = [{"signals": "x"}, {"signals": {"bogus": 1}}, {"signals": {"allow_tied": {"U9": ["A"]}}},
           {"signals": {"allow_tied": {"U1": "BIN1"}}}, {"signals": {"allow_tied": {"U1": ["NOPE", "BIN1"]}}},
           {"signals": {"pulled_internally": ["NOPE"]}}, {"signals": {"pulled_internally": "SDA"}},
           {"parts": {"U1": {"vin_max": -1}}}, {"parts": {"U1": {"vih": "x"}}}]
    for extra in bad:
        try:
            _S().check_signals(sch, _it(rails=("+5V",), **extra))
        except ALLOWED:
            continue
        raise AssertionError(f"accepted a bad intent: {extra}")


def test_check_board_has_a_signals_section(work):
    from kicad_mcp.checks.design_check import _SECTIONS, check_board
    assert "signals" in _SECTIONS
    skip = [s for s in _SECTIONS if s != "signals"]
    res = check_board(_gates(work), _it(), skip=skip)            # 5 V U1 drives 3.3 V U2's input
    assert not res["sections"]["signals"]["passed"]
    assert any(f.startswith("signals: cross_domain") for f in res["failures"]), res["failures"]
    res = check_board(_drv(work), _it(rails=("+5V",)), skip=skip)  # a tie: listed, does not fail
    sec = res["sections"]["signals"]
    assert sec["passed"] and any("tied_inputs" in w for w in sec["warnings"]), sec


def test_a_chip_with_a_supply_pin_of_unknown_voltage_is_not_guessed(work):
    """DRV8833: VM is the motor supply, VINT its internal regulator (power_in on a net of no known
    voltage). Its logic threshold has nothing to do with VM: taking 0.7 x VM would warn about every
    3.3 V driver. Unknown, unless parts.vih says."""
    sch = _drv(work, extra={"14": "VINT"})
    SC.add_symbol(sch, "74xGxx:74LVC1G04", 140, 40, ref="U2", value="74LVC1G04", footprint="Package_TO_SOT_SMD:SOT-23-5")
    SC.connect_power(sch, "U2.5", "+3V3")
    SC.connect_power(sch, "U2.3", "GND")
    SC.connect_power(sch, "U2.2", "GND")
    SC.label_pin(sch, "U2.4", "IN_16")
    ok = {"allow_tied": {"U1": ["BIN1", "BIN2"]}}
    res = _S().check_signals(sch, _it(signals=ok))
    assert not _has(res, "logic_level", where="warnings"), res["warnings"]
    assert _has(res, "logic_level", "IN_16", "U1.16", where="unknown"), res["unknown"]
    assert not _has(res, "pull_up", where="warnings"), ("nFAULT is not wired: nothing to pull up", res["warnings"])
    for vih, warn in ((3.5, True), (R33["min"], False), (2.0, False)):
        res = _S().check_signals(sch, _it(signals=ok, parts={"U1": {"vih": vih, "vin_max": 5.5}}))
        w = _has(res, "logic_level", "IN_16", "U1.16", where="warnings")
        assert bool(w) == warn, (vih, res["warnings"])
        if warn:
            assert "U2.4" in w[0]["why"] and abs(w[0]["limit"] - vih) < 1e-9, w
        assert not _has(res, "cross_domain", "IN_16"), res
