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

import re
from pathlib import Path

import pytest

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.checks import check_voltages as M
from kicad_mcp.design.project import create_project

ALLOWED = (ValueError, KeyError, FileNotFoundError, TypeError)
_R = ["1k", "2.2k", "4.7k", "10k", "22k", "47k", "100k"]
_RAILS = {"+3V3": 3.3, "+5V": 5.0, "+12V": 12.0, "+1V8": 1.8, "+3.3V": 3.3, "+24V": 24.0}
_n = [0]


def _val(s):
    from kicad_mcp.checks.simulate import _spice_value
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


def test_an_expected_voltage_is_read_as_it_is_written():
    """The range each way of writing stands for, worked out here: a tolerance in per cent is a share of the voltage's size, one
    without a sign is in volts, none is 1 %. Catches: volts read as per cent, the ends swapped below 0 V, half the tolerance."""
    def gen(rng):
        v, t = rng.choice([3.3, 5, 0.8, -12, 48, 0]), rng.choice([0.1, 0.25, 1, 5])
        way = rng.choice(["percent", "volts", "none", "number", "pair"])
        pm, sp, unit = rng.choice(["±", "+-", "+/-"]), rng.choice(["", " "]), rng.choice(["", "V", " V"])
        size = abs(v)
        return {"percent": (f"{v}{sp}{pm}{sp}{t}%", size * t / 100), "volts": (f"{v}{sp}{pm}{sp}{t}{unit}", t),
                "none": (f"{v}{unit}", size / 100), "number": (v, size / 100), "pair": ([v - t, v + t], t)}[way], v

    def check(c):
        (spec, half), v = c
        lo, hi = M._range(spec, "N")
        assert abs(lo - (v - half)) < 1e-9 and abs(hi - (v + half)) < 1e-9, (spec, lo, hi)
    P.for_all(gen, check, seeds=range(150))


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


def test_a_chip_that_may_take_more_than_its_supply_says_so_in_the_intent(work):
    """A battery's current monitor runs on 3.3 V and stands at the battery's 24 V, as its datasheet allows (85 V): parts.vin_max
    settles that for check(board) as it did for the signal checks; above that figure it still fails."""
    from kicad_mcp.checks.design_check import check_board
    sch = _new(work)
    _divider(sch, "+24V", "1k", "9k")
    SC.add_symbol(sch, "Amplifier_Operational:LM358", 120, 60, ref="U1")
    SC.add_symbol(sch, "Amplifier_Operational:LM358", 120, 110, ref="U1", unit=3)
    for pin, net in (("3", "MID"), ("2", "FB"), ("1", "FB")):
        SC.label_pin(sch, f"U1.{pin}", net)
    SC.connect_power(sch, "U1.8", "+3V3")
    SC.connect_power(sch, "U1.4", "GND")
    skip = ["erc", "design", "worst_case", "stress", "signals", "analog", "drawing", "pcb", "copper"]
    for parts, fails in (({}, True), ({"U1": {"vin_max": 85}}, False), ({"U1": {"vin_max": 20}}, True)):
        got = check_board(sch, {"rails": {"+24V": 24, "+3V3": 3.3}, "parts": parts}, skip=skip)["sections"]["voltages"]
        assert any("above_supply" in str(f) for f in got["failures"]) is fails, (parts, got)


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


def _board(work, parts, nets):
    import _validation as V
    _n[0] += 1
    return V.schematic(work / f"b{_n[0]}", parts, nets)


def test_a_net_a_part_with_no_model_could_set_is_unknown_and_an_expect_on_it_is_not_checked(work):
    """Mistake caught: the divider's voltage reported for a net a zener, a Schottky, a switch or a pot holds
    elsewhere, and an expect of that wrong voltage passing; the unknown not reaching what hangs off the net."""
    for ref, p in (("D1", ("Device:D_Zener", "5V1")), ("D1", ("Device:D_Zener", "BZT52C5V1")),
                   ("D1", ("Device:D_Schottky", "SS34")), ("SW1", ("Switch:SW_SPST", "SW")),
                   ("SW1", ("Switch:SW_Push_Open", "SW"))):       # push-to-open: closed at rest
        sch = _board(work, {"R1": "1k", "R2": "10k", "R3": "10k", "C1": "100n", ref: p},
                     {"+12V": ["R1.1"], "OUT": ["R1.2", "R2.1", "R3.1", f"{ref}.1"], "FAR": ["R3.2", "C1.1"],
                      "GND": ["R2.2", f"{ref}.2", "C1.2"]})
        out = M.check_voltages(sch, expect={"OUT": [10, 12]})
        assert {"OUT", "FAR"} <= set(out["unknown"]) and ref in out["unknown"]["OUT"], (p, out)
        assert out["passed"] is None and "OUT" in out["why"], (p, out)      # R1 and R2 are held to the range given


def test_a_fuse_or_a_bead_is_a_closed_one(work):
    """Mistake caught: the far side of a fuse left at 0 V or unknown; its drop taken as nothing to say."""
    sch = _board(work, {"F1": "500mA", "FB1": "600R", "R1": "10k", "R2": "10k"},
                 {"+5V": ["F1.1"], "A": ["F1.2", "FB1.1"], "B": ["FB1.2", "R1.1"], "MID": ["R1.2", "R2.1"], "GND": ["R2.2"]})
    out = M.check_voltages(sch, expect={"MID": "2.5±1%", "B": "5±1%"})
    assert out["passed"] is True and set(out["assumed_models"]) == {"F1", "FB1"}, out


def test_a_button_nobody_presses_is_open(work):
    """Mistake caught: a reset line unknown for its button, so a board with one can never pass; the assumption not said."""
    sch = _board(work, {"R1": "10k", "SW1": ("Switch:SW_Push", "RESET"), "C1": "100n"},
                 {"+3V3": ["R1.1"], "NRST": ["R1.2", "SW1.1", "C1.1"], "GND": ["SW1.2", "C1.2"]})
    out = M.check_voltages(sch, expect={"NRST": "3.3±1%"})
    assert out["passed"] is True and "not pressed" in out["assumed_models"]["SW1"], out


def test_the_simulation_uses_the_values_the_schematic_states(work):
    """Mistake caught: '1M 5%' (KiCad passes it on as written) taken by SPICE as a milliohm, '4k02' as 4k; a
    value that is no number guessed; a part marked do-not-populate still in the circuit."""
    import re
    from pathlib import Path
    for top, bottom, mid in (("1M 5%", "1M", 2.5), ("4k02 1%", "1k", 5 / 5.02), ("2,2 MΩ", "1Meg", 5 / 3.2)):
        out = M.check_voltages(_board(work, {"R1": top, "R2": bottom},
                                      {"+5V": ["R1.1"], "MID": ["R1.2", "R2.1"], "GND": ["R2.2"]}))
        assert abs(out["nets"]["MID"] - mid) < 1e-3 * mid, (top, bottom, out["nets"])
    nets = {"+5V": ["R1.1", "R3.1"], "MID": ["R1.2", "R2.1", "R3.2"], "GND": ["R2.2"]}
    out = M.check_voltages(_board(work, {"R1": "10k", "R2": "10k", "R3": "TBD"}, nets), expect={"MID": 2.5})
    assert out["passed"] is None and "TBD" in out["unknown"]["MID"], out
    sch = _board(work, {"R1": "10k", "R2": "10k", "R3": "10k"}, nets)
    assert abs(M.check_voltages(sch)["nets"]["MID"] - 10 / 3) < 1e-3
    text = Path(sch).read_text(encoding="utf-8")
    fitted = re.sub(r'\(dnp no\)((?:(?!\(dnp ).)*?\(property "Reference" "R3")', r'(dnp yes)\1', text, flags=re.S)
    assert fitted.count("(dnp yes)") == 1
    Path(sch).write_text(fitted, encoding="utf-8")
    assert abs(M.check_voltages(sch)["nets"]["MID"] - 2.5) < 1e-3


def test_values_are_read_as_drawn_not_as_spice_tokens(work):
    """A '1M' pull-up is a megohm on a schematic (SPICE's own 'M' is milli): its power is V^2 / 1 MΩ, far
    under any package's rating, and its current is V / 1 MΩ. The resistor ngspice ran has the value drawn.
    Catches: '1M' read as 1 mΩ, so a 0402 pull-up on +12 V 'dissipates' 144 kW and fails."""
    for value, ohms in (("1M", 1e6), ("4k7", 4.7e3), ("2.2M", 2.2e6)):
        sch = _new(work)
        SC.add_symbol(sch, "Device:R", 60, 60, ref="R1", value=value, footprint="Resistor_SMD:R_0402_1005Metric")
        SC.connect_power(sch, "R1.1", "+12V")
        SC.connect_power(sch, "R1.2", "GND")
        out = M.check_voltages(sch)
        assert not [x for x in out["violations"] if x["check"] == "resistor_power"], (value, out["violations"])
        assert abs(abs(out["currents"]["R1"]) - 12.0 / ohms) <= 0.01 * 12.0 / ohms, (value, out["currents"])
        assert not [x for x in out["violations"] if x["check"] == "sim_value_mismatch"], (value, out["violations"])


def test_a_resistor_simulated_at_another_value_is_flagged():
    """value_mismatches compares each resistor's drawn Value with the token ngspice was given: equal values in
    other spellings pass, a different value is a violation (why ''), and one the part's own Sim.* fields set is
    only explained. Catches: voltages reported for a circuit other than the one drawn."""
    parts = {"R1": {"value": "4k7", "fields": {}}, "R2": {"value": "1M", "fields": {}},
             "R3": {"value": "10k", "fields": {}}, "R4": {"value": "10k", "fields": {"Sim.Params": "r=22k"}},
             "R5": {"value": "R", "fields": {}}, "R6": {"value": "R47", "fields": {}},
             "C1": {"value": "100n", "fields": {}}}
    sim = {"R1": "4.7k", "R2": "1Meg", "R3": "1k", "R4": "22k", "R5": "1k", "R6": "R47", "C1": "1u"}
    got = {ref: why for ref, _, why in M.value_mismatches(parts, sim)}
    assert set(got) == {"R3", "R4", "R6"}, got        # R6: ngspice reads no number in 'R47'
    assert got["R6"] == "", got
    assert got["R3"] == "" and "Sim.Params" in got["R4"], got
    assert [r for r, _, _ in M.value_mismatches(parts, {"R2": "1M"})] == ["R2"]   # SPICE '1M' is 1 mΩ: flagged


def test_a_mosfet_line_has_four_nodes_or_three():
    """'M1 d g s b MODEL' against ngspice's VDMOS 'M1 d g s MODEL'. Mistake caught: the VDMOS's model name taken as
    a node, which joins every FET of that model in the DC-path graph and leaves the model's name empty."""
    models = [".model PMOS1 VDMOS(pchan Vto=-1)", ".model NCH nmos level=1"]
    for line, nodes, model in (("M1 d g s b NCH", ["d", "g", "s", "b"], "NCH"),
                               ("M1 d g s s NCH W=1u L=1u", ["d", "g", "s", "s"], "NCH"),
                               ("M1 d g s PMOS1", ["d", "g", "s"], "PMOS1"),
                               ("M1 d g s pmos1 m=2", ["d", "g", "s"], "pmos1"),
                               ("M1 d g s PMOS1 temp = 30 off", ["d", "g", "s"], "PMOS1"),
                               ("M1 d g s nowhere", ["d", "g", "s"], "nowhere"),       # no .model line has it
                               ("M1 d g s b nowhere m=2", ["d", "g", "s", "b"], "nowhere")):
        assert M._elements([*models, line]) == [("M1", "M", nodes, model)], line


def _mark(sch, ref, old, new):
    """Set a flag of one symbol in the schematic's file."""
    from pathlib import Path
    text = Path(sch).read_text(encoding="utf-8")
    i = text.rindex(old, 0, text.index(f'(property "Reference" "{ref}"'))
    Path(sch).write_text(text[:i] + new + text[i + len(old):], encoding="utf-8")


def _three(sch, intent=None):
    """check_voltages, check_stress and check_board's two sections on one schematic."""
    from kicad_mcp.checks.design_check import check_board
    from kicad_mcp.checks.stress import check_stress
    b = check_board(sch, intent=intent, skip=["erc", "design", "worst_case", "signals", "analog", "drawing", "pcb", "copper"])
    return M.check_voltages(sch, rails=(intent or {}).get("rails")), check_stress(sch, intent), b["sections"]["voltages"], b["sections"]["stress"]


def test_a_rated_part_on_a_net_it_could_not_work_out_is_named(work):
    """Mistake caught: a 2 V capacitor on a 3.3 V regulator's output (no model, so no voltage) passed in silence; one
    that is not fitted failed for its rating; the user not told which intent key settles it."""
    parts = {"U1": ("Regulator_Linear:AMS1117-3.3", "AMS1117-3.3"), "C1": "100n 2V", "C2": "100n 16V"}
    nets = {"+5V": ["U1.3", "C2.1"], "GND": ["U1.1", "C1.2", "C2.2"], "VREG": ["U1.2", "C1.1"]}
    sch = _board(work, parts, nets)
    out, *others = _three(sch, {"rails": {"+5V": 5}, "loads": {"VREG": 0.1, "+5V": 0}})
    for got in (out, *others):
        assert got["passed"] is not True and "C1" in got["why"] and "rails.VREG, its output voltage" in got["why"], got
    assert out["status"] == "partly checked" and "C2" in out["judged"] and "C2" not in out["why"], out
    assert M.check_voltages(sch, rails={"VREG": 3.3})["passed"] is False      # settled: 3.3 V on a 2 V part
    assert M.check_voltages(_board(work, {**parts, "C1": "100n"}, nets))["passed"] is True     # no rating to hold it to
    sch = _board(work, {"C2": "100n 4V", "R1": "1k"}, {"+5V": ["C2.1", "R1.1"], "GND": ["C2.2", "R1.2"]})
    assert M.check_voltages(sch)["passed"] is False
    _mark(sch, "C2", "(dnp no)", "(dnp yes)")
    assert not M.check_voltages(sch)["violations"]


def test_a_capacitor_on_a_connectors_net_is_not_passed(work):
    """Mistake caught: a 4 V capacitor on a net that only comes from a connector passed in all three checks; 'exclude from
    simulation' on that connector making its net known."""
    import _validation as V
    sch = _board(work, {"J1": V.HEADER2, "C1": "100n 4V", "R1": "10k", "C2": "100n 16V"},
                 {"SENSE": ["J1.1", "C1.1", "R1.1"], "GND": ["J1.2", "C1.2", "R1.2", "C2.2"], "+3V3": ["C2.1"]})
    it = {"rails": {"+3V3": 3.3}, "loads": {"+3V3": 0}}
    for flag in (None, ("J1", "(exclude_from_sim no)", "(exclude_from_sim yes)")):
        if flag:
            _mark(sch, *flag)
        for got in _three(sch, it):
            assert got["passed"] is None and "C1" in got["why"] and "rails.SENSE" in got["why"], (flag, got)
    for volts, ok in ((1.5, True), (5, False)):          # what the message asks for settles it
        for got in _three(sch, {"rails": {**it["rails"], "SENSE": volts}, "loads": {"+3V3": 0, "SENSE": 0}}):
            assert got["passed"] is not False if ok else got["passed"] is not True, (volts, got)
    got = M.check_voltages(sch, expect={"SENSE": [0, 5]})
    assert got["passed"] is False and got["violations"][0]["part"] == "C1", got    # the range given, not 0 V unplugged
    _, st, volts, stress = _three(sch, {**it, "nets": {"SENSE": [0, 5]}})
    assert st["passed"] is False and False in (volts["passed"], stress["passed"]), (st, volts, stress)


def test_a_connector_left_out_of_the_simulation_still_makes_its_net_unknown(work):
    """Mistake caught: the flag deciding whether what is plugged in counts; a four-legged button taken as open between two
    joined legs."""
    import _validation as V
    sch = _board(work, {"R1": "10k", "R2": "10k", "J1": V.HEADER2}, {"+5V": ["R1.1"], "OUT": ["R1.2", "R2.1", "J1.1"], "GND": ["R2.2", "J1.2"]})
    before = M.check_voltages(sch)
    _mark(sch, "J1", "(exclude_from_sim no)", "(exclude_from_sim yes)")
    for out in (before, M.check_voltages(sch)):
        assert "J1.1" in out["unknown"]["OUT"] and out["passed"] is None, out
    out = M.check_voltages(_board(work, {"R1": "10k", "R2": "10k", "SW1": ("Switch:SW_Push_Dual", "SW")},
                                  {"+5V": ["R1.1"], "OUT": ["R1.2", "SW1.1"], "LOW": ["SW1.2", "R2.1"], "GND": ["R2.2"]}),
                           expect={"OUT": [4.9, 5.1]})
    assert out["passed"] is None and "OUT" in out["unknown"], out


_R06 = "Resistor_SMD:R_0603_1608Metric"
_MCU = ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6")
_MCU_POWER = {"+3V3": ["U1.1", "U1.9", "U1.24", "U1.36", "U1.48"], "GND": ["U1.8", "U1.23", "U1.35", "U1.47"]}
_3V3 = {"rails": {"+3V3": 3.3}, "loads": {"+3V3": 0.05}}


def _mcu(**more):
    """The microcontroller's supply nets with more pins on them, and other nets."""
    more = {k.replace("P3V3", "+3V3"): v for k, v in more.items()}
    return {**{n: p + more.pop(n, []) for n, p in _MCU_POWER.items()}, **more}


def test_a_range_given_for_a_net_counts_for_every_part_on_it_and_behind_it(work):
    """Mistake caught: a 100 ohm 0603 on a connector net given as [0, 12] V passed at the 0 V it has with nothing plugged
    in (1.4 W really), and a 4 V capacitor behind a fuse or 1 k from it too."""
    import _validation as V
    it = {"nets": {"IN": [0, 12]}}
    gnd = ["J1.2", "C1.2", "R1.2"]
    for i, (parts, nets, part) in enumerate((
            ({"R1": ("Device:R", "100", _R06)}, {"IN": ["J1.1", "R1.1"], "GND": ["J1.2", "R1.2"]}, "R1"),
            ({"F1": ("Device:Fuse", "1A"), "C1": "100n 4V", "R1": "10k"}, {"IN": ["J1.1", "F1.1"], "S": ["F1.2", "C1.1", "R1.1"], "GND": gnd}, "C1"),
            ({"R3": "1k", "C1": "100n 4V", "R1": "10k"}, {"IN": ["J1.1", "R3.1"], "S": ["R3.2", "C1.1", "R1.1"], "GND": gnd}, "C1"))):
        sch = _board(work, {"J1": V.HEADER2, **parts}, nets)
        out = M.check_voltages(sch, expect=it["nets"])
        assert [v["part"] for v in out["violations"]] == [part], (i, out)
        _, st, volts, stress = _three(sch, it)
        assert st["passed"] is not True and part in (st.get("why") or "") + str([f["part"] for f in st["findings"] if not f["ok"]]), st
        assert volts["passed"] is False or stress["passed"] is False, (volts, stress)
    out = M.check_voltages(sch, expect={"IN": [0, 4]})
    assert out["passed"] is True and "C1" in out["judged"], out


def test_a_net_that_switching_lifts_is_not_judged_at_its_dc_value(work):
    """Mistake caught: a 10 V capacitor on a boost's output passed at the 3 V it has at rest, and a 4 V one on a voltage
    doubler fed by a chip's pin (about 5.4 V) at 2 V."""
    d = ("Device:D", "1N4148")
    boost = _board(work, {"U1": _MCU, "L1": ("Device:L", "10u"), "Q1": ("Transistor_FET:2N7002", "2N7002"), "D1": d, "C2": "1u 10V"},
                   _mcu(P3V3=["L1.1"], G=["U1.10", "Q1.1"], SWX=["L1.2", "Q1.3", "D1.2"], HV=["D1.1", "C2.1"], GND=["Q1.2", "C2.2"]))
    pump = _board(work, {"U1": _MCU, "C1": "100n 16V", "C2": "1u 4V", "D1": d, "D2": d},
                  _mcu(P3V3=["D1.2"], P=["U1.10", "C1.1"], A=["C1.2", "D1.1", "D2.2"], VDBL=["D2.1", "C2.1"], GND=["C2.2"]))
    for sch in (boost, pump):
        cv, st, *_ = _three(sch, _3V3)
        for got in (cv, st):
            assert got["passed"] is not True and "C2: " in got["why"], got
        assert "C2" not in {f["part"] for f in st["findings"]} and "C2" not in cv["judged"], st


def test_a_header_from_ones_own_library_can_drive_its_nets(work):
    """Mistake caught: a part taken as passive by its reference (H1, X1, S1) though its symbol is unknown."""
    from pathlib import Path
    import _validation as V
    for ref in ("H1", "X1", "S1"):
        sch = _board(work, {ref: V.HEADER2, "C1": "100n 4V", "R1": "10k"}, {"SENSE": [ref + ".1", "C1.1", "R1.1"], "GND": ["R1.2", "C1.2"]})
        text = Path(sch).read_text(encoding="utf-8")
        Path(sch).write_text(text.replace(V.HEADER2[0], "MyParts:HDR2").replace('"Conn_01x02_', '"HDR2_'), encoding="utf-8")
        out = M.check_voltages(sch)
        assert out["passed"] is None and "SENSE" in out["unknown"] and "C1: " in out["why"], (ref, out)


def test_a_part_only_chips_reach_is_named_and_does_not_block_the_board(work):
    """Mistake caught: a capacitor on a chip's pin judged by a guess at what the pin can be (a charge pump makes more than
    the supply: MAX3232, DRV8833, LTC4365's gate; a bypass pin less); a gate resistor, one to a buzzer or beside an
    ESD part holding up check_board; the number in 'R-78E5.0-0.5' given as its voltage."""
    from kicad_mcp.checks.design_check import check_board
    skip = ["erc", "design", "worst_case", "signals", "analog", "drawing", "pcb", "copper"]
    r = ("Device:R", "22", _R06)
    good = {"C9": "100n 16V"}
    for i, (parts, nets, named, it) in enumerate((
            ({"U1": _MCU, **good, "Y1": ("Device:Crystal", "8MHz"), "C1": "20p 10V", "C2": "20p 10V"},
             _mcu(P3V3=["C9.1"], OSC_IN=["U1.5", "C1.1", "Y1.1"], OSC_OUT=["U1.6", "C2.1", "Y1.2"], GND=["C1.2", "C2.2", "C9.2"]), ("C1", "C2"), _3V3),
            ({"U1": ("Interface_UART:MAX3232", "MAX3232"), **good, **{f"C{k}": "100n 6.3V" for k in range(1, 5)}},
             {"+3V3": ["U1.16", "C9.1"], "GND": ["U1.15", "C3.2", "C4.2", "C9.2"], "A": ["U1.1", "C1.1"], "B": ["U1.3", "C1.2"], "C": ["U1.4", "C2.1"],
              "D": ["U1.5", "C2.2"], "VP": ["U1.2", "C3.1"], "VN": ["U1.6", "C4.1"]}, ("C1", "C2", "C3", "C4"), _3V3),
            ({"U1": ("Driver_Motor:DRV8833PW", "DRV8833PW"), **good, "C1": "10n 6.3V", "C3": "2.2u 6.3V"},
             {"+3V3": ["U1.12", "C1.2", "C9.1"], "GND": ["U1.13", "C9.2", "C3.2"], "VINT": ["U1.14", "C3.1"], "PUMP": ["U1.11", "C1.1"]}, ("C1",), _3V3),
            ({"U1": _MCU, **good, "R1": r, "Q1": ("Transistor_FET:2N7002", "2N7002"), "M1": ("Motor:Motor_DC", "3V"), "R2": r, "BZ1": ("Device:Buzzer", "BZ")},
             _mcu(P3V3=["C9.1", "M1.1"], G=["U1.10", "R1.1"], GG=["R1.2", "Q1.1"], DR=["Q1.3", "M1.2"], B=["U1.11", "R2.1"], BA=["R2.2", "BZ1.1"],
                  GND=["Q1.2", "BZ1.2", "C9.2"]), ("R1", "R2"), _3V3))):
        sch = _board(work, parts, nets)
        cv, st, volts, stress = _three(sch, it)
        for got in (cv, st):
            assert got["status"] == "partly checked" and all(f"{n}: " in got["why"] for n in named), (i, got)
        assert volts["passed"] is not False and stress["passed"] is True, (i, volts, stress)
        said = next(n for n in check_board(sch, intent=it, skip=skip)["not_looked_at"] if n.startswith("resistor power"))
        assert all(n in said for n in named), (i, said)
    sch = _board(work, {"U1": ("Converter_DCDC:R-78E5.0-0.5", "R-78E5.0-0.5"), "C1": "100n 2V"},
                 {"+12V": ["U1.1"], "GND": ["U1.2", "C1.2"], "VREG": ["U1.3", "C1.1"]})
    why = M.check_voltages(sch)["why"]
    assert "rails.VREG, its output voltage" in why and "0.5" not in why, why


def test_two_nets_given_a_range_are_not_held_to_the_full_difference(work):
    """Mistake caught: 100 ohm from a plug to an ADC pin, both given as [0, 3.3], failed at 0.11 W though the two move
    together; the same for a capacitor between two such nets, and for one end only behind a plug."""
    from kicad_mcp.checks.design_check import check_board
    import _validation as V
    it = {**_3V3, "nets": {"SENS": [0, 3.3], "ADC": [0, 3.3]}}
    skip = ["erc", "design", "worst_case", "signals", "analog", "drawing", "pcb", "copper"]
    mcu = lambda **n: _mcu(P3V3=["C9.1"], ADC=["U1.10", "C1.1", *n.pop("ADC")], **n)  # noqa: E731
    base = {"U1": _MCU, "J1": V.HEADER2, "C1": "100n 16V", "C9": "100n 16V"}
    for part, value in (("R1", ("Device:R", "100", _R06)), ("C2", "100n 2V")):
        sch = _board(work, {**base, part: value}, mcu(SENS=["J1.1", part + ".1"], ADC=[part + ".2"], GND=["J1.2", "C1.2", "C9.2"]))
        assert M.check_voltages(sch, rails={"+3V3": 3.3}, expect=it["nets"])["violations"] == []
        _, st, volts, stress = _three(sch, it)
        assert st["status"] == "partly checked" and f"{part}: " in st["why"] and "both move" in st["why"], st
        assert not [f for f in st["findings"] if not f["ok"]] and volts["passed"] is not False, (volts, st)
        # a filter's own resistor holds its two ends together; a capacitor may see the whole difference
        assert stress["passed"] is (True if part == "R1" else None), stress
        if part == "C2":
            assert "C2: " in stress["why"], stress
            continue
        assert part in next(n for n in check_board(sch, intent=it, skip=skip)["not_looked_at"] if n.startswith("resistor power"))
    # against ground it is still held to the end of the range, and two plugs that both push one net up do add
    sch = _board(work, {"J1": V.HEADER2, "J2": V.HEADER2, "R1": "1k", "R2": "1k", "C1": "100n 10V"},
                 {"A": ["J1.1", "R1.1"], "B": ["J2.1", "R2.1"], "M": ["R1.2", "R2.2", "C1.1"], "GND": ["J1.2", "J2.2", "C1.2"]})
    both = {"A": [0, 12], "B": [0, 12]}
    assert [v["part"] for v in M.check_voltages(sch, expect=both)["violations"]] == ["C1"]
    _, st, *_ = _three(sch, {"nets": both})
    assert "C1" in [f["part"] for f in st["findings"] if not f["ok"]], st


def test_a_capacitor_behind_a_fuse_is_held_to_its_derated_limit(work):
    """Mistake caught: 10u 16V behind a fuse or a bead from a net given as [0, 12] passed (8 V is its limit), though
    right on that net it failed: the stress check didn't solve what a fuse feeds."""
    import _validation as V
    for lib in ("Device:Fuse", "Device:FerriteBead"):
        sch = _board(work, {"J1": V.HEADER2, "F1": (lib, "1A"), "C1": "10u 16V", "R1": "10k"},
                     {"IN": ["J1.1", "F1.1"], "S": ["F1.2", "C1.1", "R1.1"], "GND": ["J1.2", "C1.2", "R1.2"]})
        _, st, volts, stress = _three(sch, {"nets": {"IN": [0, 12]}})
        f, = [f for f in st["findings"] if f["check"] == "cap_voltage"]
        assert f["part"] == "C1" and f["ok"] is False and abs(f["value"] - 12) < 0.01 and f["limit"] == 8 and stress["passed"] is False, (lib, st)
        _, st, _, stress = _three(sch, {"nets": {"IN": [0, 5]}})
        assert stress["passed"] is True and all(f["ok"] for f in st["findings"]), st


def test_a_switching_regulators_output_is_the_net_behind_its_inductor(work):
    """Mistake caught: the message asking for rails.SW, the switch node, as the output voltage."""
    sch = _board(work, {"U1": ("Regulator_Switching:LM2596S-5", "LM2596S-5"), "L1": ("Device:L", "33u"), "C1": "220u 10V",
                        "D1": ("Device:D_Schottky", "SS34")},
                 {"+12V": ["U1.1"], "GND": ["U1.3", "U1.5", "C1.2", "D1.2"], "SW": ["U1.2", "L1.1", "D1.1"], "VO": ["L1.2", "C1.1", "U1.4"]})
    why = M.check_voltages(sch)["why"]
    assert "rails.VO, its output voltage" in why and "rails.SW" not in why, why


def _opened(work, nets, nc=(), part=("Sensor:BME280", "BME280"), edit=None, ref="U1"):
    from pathlib import Path
    import _validation as V
    sch = V.schematic(work / f"os{len(list(work.iterdir()))}", {ref: part}, nets, nc=list(nc))
    if edit:
        Path(sch).write_text(edit(Path(sch).read_text(encoding="utf-8")), encoding="utf-8")
    out = M.check_voltages(sch)
    return [[x["pin"] for x in out[k] if x["check"] == "open_supply"] for k in ("violations", "warnings")]


def test_a_supply_or_ground_pin_wired_to_nothing_fails(work):
    """Mistake caught: a chip's VDD or second GND left open, or on a label nothing else has, said by nobody (ERC is quiet about
    one marked no-connect)."""
    rest = {"SDA": ["U1.3"], "SCL": ["U1.4"], "CS": ["U1.2"], "AD": ["U1.5"]}
    ok = {"+3V3": ["U1.6", "U1.8"], "GND": ["U1.1", "U1.7"], **rest}
    assert _opened(work, ok) == [[], []]
    for nc in ((), ("U1.8", "U1.7")):
        assert _opened(work, {"+3V3": ["U1.6"], "GND": ["U1.1"], **rest}, nc) == [["U1.7", "U1.8"], []], nc
    assert _opened(work, {**ok, "+3V3": ["U1.6"], "SENS_PWR": ["U1.8"]}) == [["U1.8"], []]


def test_supply_pins_left_open_on_purpose_do_not_fail(work):
    """The boards the check above must leave alone: a part not fitted, a no-connect pin, a spare supply marked no-connect,
    a unit that is not used, pins the symbol joins, a module's spare grounds."""
    half = {"+3V3": ["U1.6"], "GND": ["U1.1"]}
    assert _opened(work, half, ("U1.8", "U1.7"), edit=lambda t: t.replace("(dnp no)", "(dnp yes)")) == [[], []]
    join = lambda t: t.replace('(symbol "Sensor:BME280"', '(symbol "Sensor:BME280" (jumper_pin_groups ("1" "7") ("6" "8"))', 1)  # noqa: E731
    assert _opened(work, half, ("U1.8", "U1.7"), edit=join) == [[], []]
    vbat = lambda t: t.replace('(name "VDD"', '(name "VBAT"')  # noqa: E731
    assert _opened(work, {**half, "GND": ["U1.1", "U1.7"]}, ("U1.8",), edit=vbat) == [[], ["U1.8"]]
    assert _opened(work, {**half, "GND": ["U1.1", "U1.7"]}, edit=vbat) == [["U1.8"], []]          # not marked: forgotten
    for name in ("VDD/NC", "VDD_USB", "VDD-COIN-3V", "VDD_TCXO", "VDD_FLASH", "VDD_Unused", "GND_SHIELD"):       # DRV2605L pin 6 may float
        assert not M._MAIN_SUPPLY.fullmatch(name.upper()), name
    for name in ("VDD", "GND_1", "AVDD_3V3", "VSS2", "VCC_1V8", "AGND", "VDDIO", "GNDA", "VDDA_2"):
        assert M._MAIN_SUPPLY.fullmatch(name), name
    drv = ("Driver:DRV2605LDGS", "DRV2605L")
    drive = {"+3V3": ["U1.10"], "GND": ["U1.8"], "REG": ["U1.1"]}
    assert _opened(work, drive, ("U1.6",), part=drv) == [[], ["U1.6"]]
    assert _opened(work, {**drive, "GND": []}, ("U1.6", "U1.8"), part=drv)[0] == ["U1.8"]
    module = lambda t: t.replace("Sensor:BME280", "MCU_Module:BME280")  # noqa: E731
    assert _opened(work, {"+3V3": ["U1.6", "U1.8"], "GND": ["U1.1"]}, ("U1.7",), edit=module) == [[], ["U1.7"]]
    amp = ("Amplifier_Operational:LM358", "LM358")
    assert _opened(work, {"A": ["U1.1", "U1.2"], "B": ["U1.3"]}, part=amp) == [[], []]


def test_a_range_given_for_what_a_plug_brings_settles_the_board(work):
    """Mistake caught: connector, 1k, 50 V capacitor to ground could never pass: with nets.SENSE given, as asked, voltages and
    worst_case still said SENSE has no DC path. The same with a microcontroller's pin behind the resistor. A net the board
    itself makes is not settled by saying what is wanted there."""
    from kicad_mcp.checks.design_check import check_board, worst_case
    import _validation as V
    skip = ["erc", "design", "signals", "analog", "drawing", "pcb", "copper"]
    base = {"J1": V.HEADER2, "R1": ("Device:R", "1k", _R06), "C1": "100n 50V"}
    nets = {"SENSE": ["J1.1", "R1.1"], "M": ["R1.2", "C1.1"], "GND": ["J1.2", "C1.2"]}
    clamp = {**base, "U1": _MCU, "C9": "100n 16V", "D1": ("Device:D_TVS", "SMAJ15A")}
    more = _mcu(P3V3=["C9.1"], SENSE=["J1.1", "R1.1", "D1.1"], M=["R1.2", "C1.1", "U1.10"], GND=["J1.2", "C1.2", "C9.2", "D1.2"])
    for sch, it in ((_board(work, base, nets), {}), (_board(work, clamp, more), {**_3V3, "adc": {"M": {"full_scale": 3.3}}})):
        for want, passed in (([0, 3.3], True), (None, None)):
            out = check_board(sch, intent={**it, **({"nets": {"SENSE": want}} if want else {})}, skip=skip)
            got = {k: out["sections"][k]["status"] for k in ("voltages", "worst_case", "stress")}
            if passed:
                assert got["voltages"] == got["stress"] == "passed" and got["worst_case"] == ("passed" if it else "doesn't apply"), (got, out["sections"])
                assert sum("range taken as what the plug brings" in w for s in out["sections"].values() for w in s["warnings"]) == 1, out
            else:
                assert "partly checked" in got.values() or "not checked" in got.values(), got
    out = check_board(_board(work, base, nets), intent={"nets": {"SENSE": [0, 40]}}, skip=skip)
    assert out["passed"] is False and any("C1" in f for f in out["failures"]), out
    sch = _board(work, base, nets)
    r = worst_case(sch, {"nets": {"SENSE": [0, 5]}, "adc": {"SENSE": {"full_scale": 3.3}}})
    assert r["passed"] is False and r["adc"]["SENSE"]["max"] == 5, r
    assert worst_case(sch, {"nets": {"SENSE": [0, 5]}})["passed"] is None
    # what the board makes and sends out: a regulator, a divider from a rail
    sch = _board(work, {"U1": ("Regulator_Linear:AMS1117-3.3", "AMS1117-3.3"), "J1": V.HEADER2},
                 {"+5V": ["U1.3"], "GND": ["U1.1", "J1.2"], "VREG": ["U1.2", "J1.1"]})
    assert M.check_voltages(sch, expect={"VREG": [3.2, 3.4]})["given"] == []
    sch = _board(work, {"R1": "10k", "R2": "10k", "J1": V.HEADER2}, {"+5V": ["R1.1"], "MID": ["R1.2", "R2.1", "J1.1"], "GND": ["R2.2", "J1.2"]})
    assert M.check_voltages(sch, expect={"MID": [1, 2]})["passed"] is False


def test_what_comes_in_is_solved_at_both_ends_for_all_behind_it(work):
    """Mistake caught: VIN given as [0, 12] with 10k / 10k to an ADC of 3.3 V full scale passed at the 0 V it has with nothing
    plugged in (6 V really); a wanted range behind a plug judged the same way; a fuse in the way leaving worst_case unchecked."""
    from kicad_mcp.checks.design_check import check_board, worst_case
    import _validation as V
    skip = ["erc", "design", "signals", "analog", "drawing", "pcb", "copper"]
    parts = {"J1": V.HEADER2, "R1": "10k", "R2": "10k", "F1": ("Device:Fuse", "1A")}
    sch = _board(work, parts, {"VIN": ["J1.1", "F1.1"], "VF": ["F1.2", "R1.1"], "VSENSE": ["R1.2", "R2.1"], "GND": ["J1.2", "R2.2"]})
    for hi, ok in ((12, False), (6, True)):
        wc = worst_case(sch, {"nets": {"VIN": [0, hi]}, "adc": {"VSENSE": {"full_scale": 3.3}}})
        assert wc["passed"] is ok and abs(wc["adc"]["VSENSE"]["max"] - hi / 2) < 0.04 * hi and abs(wc["adc"]["VSENSE"]["min"]) < 1e-3, wc
        cv = M.check_voltages(sch, expect={"VIN": [0, hi], "VSENSE": [0, 3.3]})
        assert cv["passed"] is ok and cv["given"] == ["VIN"] and [v["net"] for v in cv["violations"]] == ([] if ok else ["VSENSE"]), cv
        out = check_board(sch, intent={"nets": {"VIN": [0, hi], "VSENSE": [0, 3.3]}}, skip=skip)
        assert (out["passed"] is not False) is ok and out["sections"]["worst_case"]["status"] == ("passed" if ok else "failed"), out["sections"]
    assert M.check_voltages(sch, expect={"VIN": [4, 6], "VSENSE": [2.5, 3.3]})["violations"][0]["volts"] < 2.1         # the low end too
    # VBUS through a fuse into a regulator
    ldo = _board(work, {"J1": V.HEADER2, "F1": ("Device:Fuse", "1A"), "C1": "1u 25V", "U1": ("Regulator_Linear:AMS1117-3.3", "AMS1117-3.3"), "C2": "1u 16V"},
                 {"VBUS": ["J1.1", "F1.1"], "V5": ["F1.2", "C1.1", "U1.3"], "GND": ["J1.2", "C1.2", "U1.1", "C2.2"], "+3V3": ["U1.2", "C2.1"]})
    out = check_board(ldo, intent={**_3V3, "nets": {"VBUS": [4.75, 5.25], "V5": [4.7, 5.3]}}, skip=skip)
    assert {k: out["sections"][k]["status"] for k in ("voltages", "worst_case")} == {"voltages": "passed", "worst_case": "passed"}, out["sections"]


def test_a_range_is_not_taken_from_the_plug_where_the_board_feeds_the_net(work):
    """Mistake caught: +5V through a Schottky to a connector net wanted at [3.0, 3.4] passed (about 4.6 V), the diode taken for a
    clamp, and behind a regulator too; a chip's pin through 1k to a net wanted at [4.5, 5.5]. A diode to ground, or up to a
    rail, feeds nothing."""
    import _validation as V
    sk = ("Device:D_Schottky", "SS34")
    j = {"J1": V.HEADER2}
    r = ("Device:R", "1k", _R06)
    ams = ("Regulator_Linear:AMS1117-3.3", "AMS1117-3.3")
    fed = (({**j, "D1": sk}, {"+5V": ["D1.2"], "VOUT": ["D1.1", "J1.1"], "GND": ["J1.2"]}),
           ({**j, "D1": sk, "U1": ams}, {"+5V": ["U1.3"], "VREG": ["U1.2", "D1.2"], "VOUT": ["D1.1", "J1.1"], "GND": ["J1.2", "U1.1"]}),
           ({**j, "D1": ("Diode:BAT54S", "BAT54S")}, {"+5V": ["D1.1"], "VOUT": ["D1.3", "J1.1"], "GND": ["J1.2"]}),
           ({**j, "U1": _MCU, "R1": r}, _mcu(PIN=["U1.10", "R1.1"], VOUT=["R1.2", "J1.1"], GND=["J1.2"])),
           ({**j, "Q1": ("Transistor_FET:2N7002", "2N7002")}, {"+5V": ["Q1.3"], "G": ["Q1.1"], "VOUT": ["Q1.2", "J1.1"], "GND": ["J1.2"]}))
    for i, (parts, nets) in enumerate(fed):
        out = M.check_voltages(_board(work, parts, nets), expect={"VOUT": [3.0, 3.4]})
        assert out["given"] == [] and out["passed"] is None and "VOUT" in out["why"], (i, out)
        assert ("intent's adc" in out["why"]) is (i == 3), (i, out)
    free = (({"D1": sk}, {"GND": ["J1.2", "D1.2", "C1.2"], "VOUT": ["D1.1", "J1.1", "C1.1"]}),
            ({"D1": sk}, {"+5V": ["D1.1"], "VOUT": ["D1.2", "J1.1", "C1.1"], "GND": ["J1.2", "C1.2"]}),
            ({"D1": ("Device:D_Zener", "5V6")}, {"VOUT": ["D1.1", "J1.1", "C1.1"], "GND": ["J1.2", "D1.2", "C1.2"]}),
            ({"Q1": ("Transistor_FET:2N7002", "2N7002")}, {"VOUT": ["Q1.3", "J1.1", "C1.1"], "G": ["Q1.1"], "GND": ["J1.2", "Q1.2", "C1.2"]}))
    for i, (parts, nets) in enumerate(free):
        out = M.check_voltages(_board(work, {**j, **parts, "C1": "100n 16V"}, nets), expect={"VOUT": [3.0, 3.4]})
        assert out["given"] == ["VOUT"] and out["passed"] is True, (i, out)


def test_a_chips_ground_is_found_by_its_name_when_its_symbol_calls_it_passive(work):
    """A maker's LM1949 symbol has SUPPLY as its power pins and SUPPLY_GND passive: the 5 V supply was taken for the
    chip's ground, and every pin on 0 V failed as 'below the chip's ground 5 V'. A pin that is below it still fails."""
    for rail, fails in (("GND", False), ("-5V", True)):
        sch = _new(work)
        SC.add_symbol(sch, "Logic_LevelTranslator:TXB0104D", 120, 60, ref="U1")
        text = Path(sch).read_text()
        start = text.index('(symbol "Logic_LevelTranslator:TXB0104D"')
        at = text.rindex("(pin power_in", start, text.index('(name "GND"', start))
        Path(sch).write_text(text[:at] + "(pin passive" + text[at + len("(pin power_in"):])
        for pin, net in (("1", "+3V3"), ("14", "+5V"), ("7", "GND")):
            SC.connect_power(sch, f"U1.{pin}", net)
        _divider(sch, rail, "1k", "1k")
        SC.label_pin(sch, "U1.8", "MID")
        out = M.check_voltages(sch, rails={"-5V": -5.0} if fails else None)
        assert [v["pin"] for v in out["violations"] if v["check"] == "below_ground"] == ["U1.8"] * fails, out["violations"]


def test_a_connector_is_not_judged_as_a_chip(work):
    """A fan plug with two supply pins drawn as power inputs (jetson's J12) failed as "0 V below the chip's ground 3.3 V": a plug has
    no supply of its own. The same pins on a chip still fail."""
    for ref, fails in (("J1", False), ("U1", True)):
        sch = _new(work)
        SC.add_symbol(sch, "Logic_LevelTranslator:TXB0104D", 120, 60, ref=ref)
        for pin, net in (("1", "+3V3"), ("14", "+5V"), ("7", "GND")):
            SC.connect_power(sch, f"{ref}.{pin}", net)
        _divider(sch, "-5V", "1k", "1k")
        SC.label_pin(sch, f"{ref}.8", "MID")
        out = M.check_voltages(sch, rails={"-5V": -5.0})
        assert [v["pin"] for v in out["violations"]] == [f"{ref}.8"] * fails, out["violations"]


def test_a_rail_drawn_on_a_sheet_below_is_a_rail(work):
    """Supply symbols that stand on the sub-sheets alone name their nets for the whole project."""
    from kicad_mcp.sch.hierarchy import add_sheet
    sch = _new(work)
    child = add_sheet(sch, "Sub", x_mm=152.4, y_mm=50.8)["file"]
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1", value="1k")
    SC.add_symbol(child, "Device:R", 50.8, 50.8, ref="R2", value="1k")
    SC.connect_power(sch, "R1.1", "+5V")
    SC.connect_power(child, "R2.1", "+3V3")
    SC.connect_power(child, "R2.2", "GND")
    assert M._power_names(sch) == M._power_names(child) == {"+5V", "+3V3", "GND"}


def test_parts_with_no_number_yet_are_named(work):
    """Two resistors still called R? ended in ngspice's "circuit not parsed"."""
    sch = create_project(str(work / "q"), "q")["schematic"]
    for ref, x in (("R1", 50.8), ("R2", 101.6)):
        SC.add_symbol(sch, "Device:R", x, 76.2, ref=ref, value="1k")
        SC.connect_power(sch, f"{ref}.1", "+5V"), SC.connect_power(sch, f"{ref}.2", "GND")
    Path(sch).write_text(re.sub(r'"R[12]"(?=[\s)])', '"R?"', Path(sch).read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(ValueError, match=r"no number yet \(R\?\).*annotate"):
        M.check_voltages(sch)


def test_a_supply_pin_its_symbol_calls_passive_is_one(work):
    """KiCad draws the supplies of some chips as passive pins (the 6N138's, the CY8CMBR3108's). Catches: VDD marked no-connect and nobody saying so; a spare
    ground pad, or the second pin of a supply that is wired by its first, failing the board."""
    passive = lambda *names: lambda t: re.sub(rf'\(pin power_in line(?=(?:(?!\(pin ).)*?\(name "(?:{"|".join(names)})")', "(pin passive line", t, flags=re.S)  # noqa: E731
    both = passive("GND", "VDD", "VDDIO")
    rest = {"SDA": ["U1.3"], "SCL": ["U1.4"], "CS": ["U1.2"], "AD": ["U1.5"]}
    assert _opened(work, {"+3V3": ["U1.6", "U1.8"], "GND": ["U1.1", "U1.7"], **rest}, edit=both) == [[], []]
    assert _opened(work, {"+3V3": ["U1.6"], "GND": ["U1.1", "U1.7"], **rest}, ("U1.8",), edit=both) == [["U1.8"], []]       # VDD; U1.6 is VDDIO
    assert _opened(work, {"+3V3": ["U1.6", "U1.8"], "GND": ["U1.1"], **rest}, ("U1.7",), edit=both) == [[], ["U1.7"]]       # the other GND is wired
    assert _opened(work, {"+3V3": ["U1.6", "U1.8"], **rest}, ("U1.1", "U1.7"), edit=both) == [["U1.1", "U1.7"], []]
    assert _opened(work, {"+3V3": ["U1.6"], "GND": ["U1.1", "U1.7"], "LOOSE": ["U1.8"], **rest}, edit=both) == [["U1.8"], []]


def _two_named_out(work):
    """5 V through 1k to OUT and 3k to ground on the root sheet, a local label: 3.75 V. 5 V through 3k to OUT and 1k to ground on another sheet, a global one:
    1.25 V. KiCad has two nets, /OUT and OUT."""
    from pathlib import Path
    import _validation as V
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.sch.hierarchy import add_sheet
    plug = ("Connector_Generic:Conn_01x02", "IN", "")
    sch = V.schematic(work / "two", {"J1": plug, "R1": "1k", "R2": "3k"}, {"+5V": ["J1.1", "R1.1"], "GND": ["J1.2", "R2.2"], "OUT": ["R1.2", "R2.1"]})
    add_sheet(sch, "sub")
    sub = str(Path(sch).with_name("sub.kicad_sch"))
    for i, (ref, value) in enumerate((("R3", "3k"), ("R4", "1k"))):
        SC.add_symbol(sub, "Device:R", 60 + 40 * i, 60, ref=ref, value=value, footprint="Resistor_SMD:R_0603_1608Metric")
    SC.connect_power(sub, "R3.1", "+5V")
    SC.connect_power(sub, "R4.2", "GND")
    for pin in ("R3.2", "R4.1"):
        SC.label_pin(sub, pin, "OUT", kind="global")
    return sch


def test_two_nets_that_differ_by_their_slash_are_two_to_every_check(work):
    """Catches: both given one voltage, a wanted range held against the other's, and a board view in which one has the parts of one sheet only. The root sheet's
    is root/OUT in the answers; an intent may say /OUT, as simulate does."""
    from kicad_mcp.checks import design_check as D, stress as ST
    from kicad_mcp.generated_tests import circuit_props as CP
    sch = _two_named_out(work)
    got = M.check_voltages(sch, expect={"/OUT": [3.7, 3.8], "OUT": [1.2, 1.3]})
    assert got["passed"] is True and abs(got["nets"]["root/OUT"] - 3.75) < 1e-3 and abs(got["nets"]["OUT"] - 1.25) < 1e-3, got
    assert {v["net"] for v in M.check_voltages(sch, expect={"/OUT": [1.2, 1.3], "OUT": [1.2, 1.3]})["violations"]} == {"root/OUT"}
    intent = {"nets": {"/OUT": [3.6, 3.9], "OUT": [1.1, 1.4]}}
    worst = D.worst_case(sch, intent)
    assert worst["passed"] is True and {n: round(r["nominal"], 2) for n, r in worst["nets"].items()} == {"root/OUT": 3.75, "OUT": 1.25}, worst
    b = D._Board(sch, D.load_intent(intent, sch))
    assert {r for r, _ in b.nets["root/OUT"]} == {"R1", "R2"} and {r for r, _ in b.nets["OUT"]} == {"R3", "R4"}
    assert set(b.two_pin("R1")) == {"+5V", "root/OUT"} and set(b.two_pin("R4")) == {"OUT", "GND"}
    power = {f["part"]: f["value"] for f in ST.check_stress(sch, intent)["findings"] if f["check"] == "resistor_power"}
    assert abs(power["R1"] / power["R4"] - 1) < 0.01 and abs(power["R2"] / power["R1"] - 3) < 0.05, power        # 1.25 V on 1k each, 3.75 V on 3k
    assert {"OUT", "root/OUT"} <= CP.Board(sch, D.load_intent(intent, sch)).nets


def test_the_boards_name_of_a_net_is_found_from_the_checks(work):
    """The board calls the two nets /OUT and OUT. Catches: the copper of one held against the current of the other."""
    from kicad_mcp.app import find_net, load
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    from kicad_mcp.sch.netlist import called, nets_apart, parts_and_nets
    sch = _two_named_out(work)
    b = load(sync_pcb_from_schematic(sch)["board"])
    names = {n.lstrip("/") for n in nets_apart(*parts_and_nets(sch))[1]}
    assert {str(n): called(str(n), names) for n in b.GetNetsByName() if str(n)} == {"/OUT": "root/OUT", "OUT": "OUT", "+5V": "+5V", "GND": "GND"}
    assert find_net(b, "root/OUT").GetNetname() == "/OUT" and find_net(b, "OUT").GetNetname() == "OUT"
