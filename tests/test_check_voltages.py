"""check_voltages computes every net's DC voltage with KiCad's ngspice and flags the ones that can
not be right: a net outside the range the designer expects, an IC pin pulled above its own supply
or below its ground, a capacitor past its voltage rating, a resistor past its package's power, a
chip whose supply pin sits at 0 V. A net it can not compute (driven only by a part with no SPICE
model, or with no DC path at all) is reported unknown, never as 0 V and never as a violation.

Rails come from the power symbols' names (+3V3, +5V, +12V, -5V, +1V8, +3.3V) or rails={...}, so a
plain schematic with no simulation sources can be checked. ngspice runs in a child process per
check plus a kicad-cli export: few seeds.
"""
from __future__ import annotations

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import schematic as SC
from kicad_mcp import check_voltages as M
from kicad_mcp.project import create_project

ALLOWED = (ValueError, KeyError, FileNotFoundError, TypeError)
_R = ["1k", "2.2k", "4.7k", "10k", "22k", "47k", "100k"]
_RAILS = {"+3V3": 3.3, "+5V": 5.0, "+12V": 12.0, "+1V8": 1.8, "+3.3V": 3.3, "+24V": 24.0}
_n = [0]


def _val(s):
    from kicad_mcp.simulate import _spice_value
    return _spice_value(s)


def _new(work):
    _n[0] += 1
    return create_project(str(work / f"v{_n[0]}"), "v")["schematic"]


def _divider(sch, rail, r1, r2, net="MID", fp="Resistor_SMD:R_0805_2012Metric"):
    """rail -> R1 -> net -> R2 -> GND, drawn only with power symbols (no simulation source)."""
    SC.add_symbol(sch, "Device:R", 60, 60, ref="R1", value=r1, footprint=fp)
    SC.add_symbol(sch, "Device:R", 60, 100, ref="R2", value=r2, footprint=fp)
    SC.connect_power(sch, "R1.1", rail)
    SC.label_pin(sch, "R1.2", net)
    SC.label_pin(sch, "R2.1", net)
    SC.connect_power(sch, "R2.2", "GND")


def _gen_divider(rng):
    return {"rail": rng.choice(list(_RAILS)), "r1": rng.choice(_R), "r2": rng.choice(_R)}


def test_divider_on_power_symbols_matches_theory(work):
    """No source drawn: the rail's own name gives its voltage."""
    def f(c):
        sch = _new(work)
        _divider(sch, c["rail"], c["r1"], c["r2"])
        return M.check_voltages(sch)

    def ref(c):
        return _RAILS[c["rail"]] * _val(c["r2"]) / (_val(c["r1"]) + _val(c["r2"]))

    def close(got, want):
        return abs(got["nets"]["MID"] - want) <= 0.01 * want and got["passed"]

    P.matches_reference(f, ref, _gen_divider, eq=close, seeds=range(4))


def test_expectations_pass_when_met_and_fail_when_not(work):
    def gen(rng):
        c = _gen_divider(rng)
        v = _RAILS[c["rail"]] * _val(c["r2"]) / (_val(c["r1"]) + _val(c["r2"]))
        c["right"] = rng.random() < 0.5
        c["expect"] = (f"{v:.4g}±2%" if rng.random() < 0.5 else [v * 0.98, v * 1.02]) if c["right"] \
            else [v * 1.2 + 0.1, v * 1.5 + 0.2]
        return c

    def f(c):
        sch = _new(work)
        _divider(sch, c["rail"], c["r1"], c["r2"])
        return M.check_voltages(sch, expect={"MID": c["expect"]})

    def holds(c, out):
        bad = [v for v in out["violations"] if v["net"] == "MID"]
        if c["right"]:
            assert out["passed"] and not bad, out["violations"]
        else:
            assert not out["passed"] and bad and bad[0]["check"] == "expected", out["violations"]

    P.postcondition(f, gen, holds, seeds=range(4))


def test_ic_input_above_its_supply_is_flagged(work):
    """An LM358 on +3V3 with its + input on a divider from a higher rail: flagged exactly when the
    divider puts the pin more than 0.3 V above the chip's supply."""
    def gen(rng):
        return {"rail": rng.choice(["+5V", "+12V", "+24V"]), "r1": rng.choice(_R), "r2": rng.choice(_R)}

    def f(c):
        sch = _new(work)
        _divider(sch, c["rail"], c["r1"], c["r2"])
        SC.add_symbol(sch, "Amplifier_Operational:LM358", 120, 60, ref="U1")
        SC.add_symbol(sch, "Amplifier_Operational:LM358", 120, 110, ref="U1", unit=3)
        SC.label_pin(sch, "U1.3", "MID")
        SC.connect_power(sch, "U1.8", "+3V3")
        SC.connect_power(sch, "U1.4", "GND")
        SC.label_pin(sch, "U1.2", "FB")
        SC.label_pin(sch, "U1.1", "FB")
        return M.check_voltages(sch)

    def holds(c, out):
        v = _RAILS[c["rail"]] * _val(c["r2"]) / (_val(c["r1"]) + _val(c["r2"]))
        hit = [x for x in out["violations"] if x["check"] == "above_supply" and x.get("pin") == "U1.3"]
        if v > 3.3 + 0.3 + 0.05:
            assert hit, f"MID = {v:.2f} V on a 3.3 V chip, not flagged: {out['violations']}"
        elif v < 3.3 + 0.3 - 0.05:
            assert not hit, f"MID = {v:.2f} V is fine on a 3.3 V chip: {hit}"
        # the op-amp's output drives FB and has no model: FB is unknown, not 0 V, not a violation
        assert "FB" in out["unknown"] and "FB" not in out["nets"], (out["unknown"], out["nets"])
        assert not [x for x in out["violations"] if x.get("net") == "FB"]

    P.postcondition(f, gen, holds, seeds=range(4))


def test_capacitor_rating(work):
    """A cap across a rail: over its rating is a violation, above 80 % a warning, else nothing."""
    def gen(rng):
        return {"rail": rng.choice(["+5V", "+12V", "+24V"]), "rating": rng.choice(["6.3V", "10V", "16V", "25V", "50V"]),
                "where": rng.choice(["value", "field"])}

    def f(c):
        sch = _new(work)
        val = f"100n {c['rating']}" if c["where"] == "value" else "100n"
        SC.add_symbol(sch, "Device:C", 60, 60, ref="C1", value=val)
        if c["where"] == "field":
            SC.set_symbol_field(sch, "C1", "Voltage", c["rating"])
        SC.connect_power(sch, "C1.1", c["rail"])
        SC.connect_power(sch, "C1.2", "GND")
        SC.add_symbol(sch, "Device:R", 90, 60, ref="R1", value="10k")
        SC.connect_power(sch, "R1.1", c["rail"])
        SC.connect_power(sch, "R1.2", "GND")
        return M.check_voltages(sch)

    def holds(c, out):
        v, r = _RAILS[c["rail"]], _val(c["rating"][:-1])
        bad = [x for x in out["violations"] if x["check"] == "cap_voltage" and x["part"] == "C1"]
        warn = [x for x in out["warnings"] if x["check"] == "cap_voltage" and x["part"] == "C1"]
        if v > r:
            assert bad, (c, out["violations"])
        elif v > 0.8 * r:
            assert warn and not bad, (c, out["warnings"], out["violations"])
        else:
            assert not bad and not warn, (c, bad, warn)

    P.postcondition(f, gen, holds, seeds=range(5))


def test_resistor_power_against_its_package(work):
    """P = V^2 / R against the footprint's rating (0402 1/16 W ... 2512 1 W)."""
    def gen(rng):
        return {"rail": rng.choice(["+3V3", "+5V", "+12V"]), "r": rng.choice(["10", "100", "1k", "10k"]),
                "fp": rng.choice(["R_0402_1005Metric", "R_0603_1608Metric", "R_0805_2012Metric", "R_1206_3216Metric",
                                  "R_2512_6332Metric"])}

    def f(c):
        sch = _new(work)
        SC.add_symbol(sch, "Device:R", 60, 60, ref="R1", value=c["r"], footprint=f"Resistor_SMD:{c['fp']}")
        SC.connect_power(sch, "R1.1", c["rail"])
        SC.connect_power(sch, "R1.2", "GND")
        return M.check_voltages(sch)

    def holds(c, out):
        p = _RAILS[c["rail"]] ** 2 / _val(c["r"])
        rating = {"0402": 1 / 16, "0603": 0.1, "0805": 0.125, "1206": 0.25, "2512": 1.0}[c["fp"][2:6]]
        bad = [x for x in out["violations"] if x["check"] == "resistor_power" and x["part"] == "R1"]
        assert bool(bad) == (p > rating), (c, p, rating, bad)

    P.postcondition(f, gen, holds, seeds=range(5))


def test_pins_and_parts_between_rails(work):
    """An op-amp on 3.3 V with one input at its supply and one at -5 V, a level shifter with a supply that sits at
    0 V, and capacitors from +5 V to -5 V. Catches: the margin taken off the supply instead of added, a pin
    below ground or a dead supply not said (or said of a live one), the voltage across a part added up from
    its two ends instead of their difference."""
    sch = _new(work)
    for ref, x, val, a, b in (("R1", 40, "10k", "+3V3", "HIGH"), ("R2", 60, "10k", "-5V", "LOW"), ("R3", 80, "10k", "VSUP", "GND"),
                              ("R4", 100, "1k", "+5V", "-5V")):
        SC.add_symbol(sch, "Device:R", x, 60, ref=ref, value=val, footprint="Resistor_SMD:R_0603_1608Metric")
        _join(sch, ref, a, b)
    for ref, x, val in (("C1", 120, "1u 6.3V"), ("C2", 140, "1u 16V"), ("C3", 160, "1u 12V")):
        SC.add_symbol(sch, "Device:C", x, 60, ref=ref, value=val)
        _join(sch, ref, "+5V", "-5V")
    SC.add_symbol(sch, "Amplifier_Operational:LM358", 60, 120, ref="U1")
    SC.add_symbol(sch, "Amplifier_Operational:LM358", 60, 150, ref="U1", unit=3)
    for pin, net in (("3", "HIGH"), ("2", "LOW"), ("8", "+3V3"), ("4", "GND")):
        _to(sch, f"U1.{pin}", net)
    SC.add_symbol(sch, "Logic_LevelTranslator:TXB0104D", 140, 130, ref="U2")
    for pin, net in (("1", "+3V3"), ("14", "VSUP"), ("7", "GND"), ("2", "GND")):
        _to(sch, f"U2.{pin}", net)
    out = M.check_voltages(sch)
    got = sorted((v["check"], v.get("pin") or v["part"]) for v in out["violations"])
    assert got == [("below_ground", "U1.2"), ("cap_voltage", "C1"), ("no_supply", "U2.14")], (got, out["nets"])
    assert [(w["check"], w["part"]) for w in out["warnings"]] == [("cap_voltage", "C3"), ("resistor_power", "R4")], out["warnings"]
    assert {v["part"]: v["volts"] for v in out["violations"]}["C1"] == 10, out["violations"]
    assert out["warnings"][1]["watts"] == 0.1 and abs(out["nets"]["HIGH"] - 3.3) < 1e-3, out


def _to(sch, pin, net):
    (SC.connect_power if net[0] in "+-" or net == "GND" else SC.label_pin)(sch, pin, net)


def _join(sch, ref, a, b):
    _to(sch, f"{ref}.1", a)
    _to(sch, f"{ref}.2", b)


def test_ratings_ranges_and_rail_names_by_hand():
    """What every check above starts from. Catches: one package's rating off (the random cases may miss it), a
    bare number or '3.3' without its 1 %, a percentage taken as volts, a negative rail read as positive or its
    range given upside down, +1V8 as 18 V, a name that isn't a voltage read as one."""
    assert M._R_PKG_W == {"0201": 1 / 20, "0402": 1 / 16, "0603": 1 / 10, "0805": 1 / 8, "1206": 1 / 4,
                          "1210": 1 / 2, "2010": 3 / 4, "2512": 1}               # thick film chips at 70 C
    for spec, lo, hi in ((3.3, 3.267, 3.333), (-12, -12.12, -11.88), (0, 0, 0), ([3, 3.6], 3, 3.6), ((-5, 5), -5, 5),
                         ("3.3", 3.267, 3.333), ("3.3±5%", 3.135, 3.465), ("3.3 +/- 0.1 V", 3.2, 3.4),
                         ("-5+-10%", -5.5, -4.5), ("1.8±0.05", 1.75, 1.85)):
        got = M._range(spec, "N")
        assert abs(got[0] - lo) < 1e-9 and abs(got[1] - hi) < 1e-9, (spec, got)
    for name, v in (("+3V3", 3.3), ("+1V8", 1.8), ("/+5V", 5), ("-12V", -12), ("+3.3V", 3.3), ("24V", 24), ("-1V25", -1.25),
                    ("VCC", None), ("+5VA", None), ("5", None), ("V5", None)):
        assert M._rail_volts(name) == v, (name, M._rail_volts(name))


def test_nets_without_a_dc_path_are_unknown(work):
    """Between two caps nothing sets the DC voltage: unknown, not 0 V."""
    sch = _new(work)
    SC.add_symbol(sch, "Device:C", 60, 60, ref="C1", value="100n")
    SC.add_symbol(sch, "Device:C", 60, 100, ref="C2", value="100n")
    SC.connect_power(sch, "C1.1", "+5V")
    SC.label_pin(sch, "C1.2", "MIDCAP")
    SC.label_pin(sch, "C2.1", "MIDCAP")
    SC.connect_power(sch, "C2.2", "GND")
    out = M.check_voltages(sch)
    assert "MIDCAP" in out["unknown"] and "MIDCAP" not in out["nets"], out
    assert out["nets"]["+5V"] == 5.0


def test_a_net_on_a_connector_pin_is_driven_from_off_the_board(work):
    """A net that reaches a connector pin is set by whatever is plugged in: unknown, with the pin
    named, and so is what it reaches through parts (an LED's cathode on a header pin would
    otherwise take a meaningless leakage voltage). A rail on the connector stays the rail. A net
    named in expect keeps its value with nothing plugged in and is checked against its range.
    Catches: the divider's no-load value reported for a net something else can drive, an expected
    range on a header net turned into a warning that can't fail."""
    sch = _new(work)
    _divider(sch, "+5V", "10k", "10k")
    SC.add_symbol(sch, "Connector_Generic:Conn_01x02", 100, 60, ref="J1", value="IN",
                  footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical")
    SC.label_pin(sch, "J1.1", "MID")
    SC.connect_power(sch, "J1.2", "+5V")
    out = M.check_voltages(sch)
    assert "J1.1" in out["unknown"].get("MID", "") and "MID" not in out["nets"], out
    assert out["nets"]["+5V"] == 5.0 and "+5V" not in out["unknown"], out
    for rng, ok in (([2.4, 2.6], True), ([3.0, 4.0], False)):   # named in expect: checked with nothing plugged in
        out = M.check_voltages(sch, expect={"MID": rng})
        assert abs(out["nets"]["MID"] - 2.5) < 0.01 and out["passed"] is ok, out
        assert [v["net"] for v in out["violations"] if v["check"] == "expected"] == ([] if ok else ["MID"]), out


def test_unnamed_rail_needs_rails_argument(work):
    sch = _new(work)
    _divider(sch, "VBUS", "10k", "10k")
    out = M.check_voltages(sch)
    assert "VBUS" in out["rails_unknown"] and "MID" in out["unknown"], out
    out = M.check_voltages(sch, rails={"VBUS": 48})
    assert abs(out["nets"]["MID"] - 24.0) < 0.01, out["nets"]


def test_hostile_arguments_are_refused(work):
    sch = _new(work)
    _divider(sch, "+5V", "10k", "10k")

    def gen(rng):
        return rng.choice([
            {"expect": {"MID": "abc"}}, {"expect": {"MID": [3, 1]}}, {"expect": {"NOPE": 1.0}},
            {"expect": "MID=1"}, {"rails": {"+5V": "5; .control"}}, {"rails": {"+5V": float("nan")}},
            {"expect": {"MID": [1, 2, 3]}}, {"rails": ["+5V"]}, {"margin_v": -1}, {"expect": {"MID": "2.5±"}},
        ])

    P.never_crashes(lambda c: M.check_voltages(sch, **c), gen, allowed=ALLOWED, seeds=range(12))


def test_led_with_a_label_for_a_value_gets_a_stated_generic_model(work):
    """Device:LED valued 'PWR' (a label, not a model): simulated as a generic LED, and said so."""
    sch = _new(work)
    SC.add_symbol(sch, "Device:R", 60, 60, ref="R1", value="1k")
    SC.add_symbol(sch, "Device:LED", 60, 100, ref="D1", value="PWR")
    SC.connect_power(sch, "R1.1", "+5V")
    SC.label_pin(sch, "R1.2", "LED_A")
    SC.label_pin(sch, "D1.2", "LED_A")
    SC.connect_power(sch, "D1.1", "GND")
    out = M.check_voltages(sch)
    assert "D1" in out.get("assumed_models", {}), out
    assert 1.6 < out["nets"]["LED_A"] < 2.4, out["nets"]


def test_chip_with_an_unknown_supply_is_not_judged_against_its_grounds(work):
    """Catches: a TPS5430 whose VIN is a plain labelled net with no known voltage (its two ground pins
    are known, 0 V): its 1.23 V feedback pin was flagged 'above_supply ... a chip powered at 0 V',
    because the highest *known* supply pin was taken as the chip's supply. Its VIN is unknown, so the
    pins can't be judged: a warning says so (and names rails=), not a violation. Given the rail, the
    same pin is judged and passes."""
    sch = _new(work)
    _divider(sch, "+5V", "12k", "3.9k", net="VSENSE")
    SC.add_symbol(sch, "Regulator_Switching:TPS5430DDA", 120, 60, ref="U1")
    SC.add_symbol(sch, "Device:C", 150, 60, ref="C1", value="10u 50V")
    SC.label_pin(sch, "U1.4", "VSENSE")
    SC.label_pin(sch, "U1.7", "VIN")
    SC.label_pin(sch, "C1.1", "VIN")
    for p in ("U1.6", "U1.9", "C1.2"):
        SC.connect_power(sch, p, "GND")
    out = M.check_voltages(sch)
    assert abs(out["nets"]["VSENSE"] - 5 * 3.9 / 15.9) < 0.01, out["nets"]
    assert not [x for x in out["violations"] if x.get("part") == "U1"], out["violations"]
    assert [w for w in out["warnings"] if w.get("part") == "U1" and "VIN" in w.get("why", "")], out["warnings"]
    out = M.check_voltages(sch, rails={"VIN": 12})
    assert not [x for x in out["violations"] if x.get("part") == "U1"], out["violations"]
    assert not [w for w in out["warnings"] if w.get("part") == "U1"], out["warnings"]
