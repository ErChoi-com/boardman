"""Which drawn parts the firmware simulators take for a wire, and which for nothing at all (kicad_mcp/conductors.py): what the
bench offers on a pin behind a jumper or an array, and where the co-simulation's supply goes in. tests/test_cosim_rc.py has
the same parts in ngspice. Needs kicad-cli."""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import bench as B
from kicad_mcp import cosim as C
from kicad_mcp import schematic as SC
from kicad_mcp.conductors import conductors, fitted
from kicad_mcp.firmware import _Sch, check_firmware_pins
from kicad_mcp.project import create_project
from kicad_mcp.renode_parts import _level

from test_cosim_rc import unfit

SUPPLY = ("GND", "+3V3", "+5V")


def _board(d: Path, parts, vdd: str = "+3V3", gone=()) -> str:
    """An STM32F072 and parts: (ref, symbol, value, {pin: net}). An MCU pin's net is its own name."""
    sch = create_project(str(d / "b"), "b")["schematic"]

    def wire(at, net):
        (SC.connect_power if net in SUPPLY else SC.label_pin)(sch, at, net)
    SC.add_symbol(sch, "MCU_ST_STM32F0:STM32F072C8Tx", 120, 100, ref="U1", value="STM32F072C8T6")
    nets = {n for *_, pins in parts for n in pins.values()}
    for p in SC.get_symbol_pins(sch, "U1"):
        name = p["name"]
        if name.startswith("VDD") or name == "VBAT":
            wire(p["pin"], vdd)
        elif name.startswith("VSS"):
            wire(p["pin"], "GND")
        elif name in nets:
            wire(p["pin"], name)
    for i, (ref, lib, value, pins) in enumerate(parts):
        SC.add_symbol(sch, lib, 40 + 40 * (i % 6), 190 + 35 * (i // 6), ref=ref, value=value)
        for pin, net in pins.items():
            wire(f"{ref}.{pin}", net)
    for ref in gone:
        unfit(sch, ref)
    return sch


def _in_folder(check):
    d = Path(tempfile.mkdtemp(prefix="tracewright-conductors-"))
    try:
        return check(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_each_symbol_joins_the_pins_it_draws_joined():
    """KiCad's own pin names and numbers. Catches: an open jumper closed, the wrong pair of an array, a potentiometer or a divider
    taken for a resistor."""
    def joins(lib, value, *pins):
        got = conductors("X1", {"lib": lib, "value": value, "pins": {str(i): {"name": n, "net": f"/n{i}"} for i, n in enumerate(pins, 1)}})
        return got if got is None else [(a, b, ohms) for _, a, b, ohms in got]
    assert joins("Device:R", "4k7", "", "") == [("n1", "n2", 4700.0)] and joins("Device:R_US", "0", "", "") == [("n1", "n2", 1e-3)]
    assert joins("Device:R", "see note", "", "") == [("n1", "n2", None)]
    pack = joins("Device:R_Pack04", "22R", "R1.1", "R2.1", "R3.1", "R4.1", "R4.2", "R3.2", "R2.2", "R1.2")
    assert sorted(pack) == [("n1", "n8", 22.0), ("n2", "n7", 22.0), ("n3", "n6", 22.0), ("n4", "n5", 22.0)]
    assert joins("Device:R_Network03", "10k", "common", "R1", "R2", "R3") == [("n1", f"n{i}", 1e4) for i in (2, 3, 4)]
    assert joins("Jumper:SolderJumper_3_Open", "", "A", "C", "B") == [] == joins("Jumper:Jumper_2_Open", "", "A", "B")
    assert joins("Jumper:SolderJumper_3_Bridged12", "", "A", "C", "B") == [("n1", "n2", 1e-3)]
    assert joins("Jumper:SolderJumper_3_Bridged123", "", "A", "C", "B") == [("n1", "n2", 1e-3), ("n2", "n3", 1e-3)]
    assert joins("Jumper:Jumper_2_Bridged", "", "A", "B") == [("n1", "n2", 1e-3)] == joins("Device:NetTie_2", "", "1", "2")
    assert joins("Device:FerriteBead", "600R", "", "") == [("n1", "n2", 0.1)]
    assert joins("Device:Polyfuse", "500mA", "", "") == [("n1", "n2", 0.5)]
    assert joins("Device:R_Shunt", "R010", "", "", "", "") == [("n1", "n2", 1e-3), ("n2", "n3", 0.01), ("n3", "n4", 1e-3)]
    for lib in ("Device:R_Potentiometer", "Device:R_Potentiometer_Trim", "Device:R_Network_Dividers_x02_SIP", "Device:C", "Device:LED"):
        assert joins(lib, "10k", "1", "2", "3") is None and joins(lib, "10k", "1", "2") is None, lib

    # a symbol made for one part is named after it: its reference tells
    def named(ref, lib):
        return conductors(ref, {"lib": lib, "value": "10k", "pins": {"1": {"name": "", "net": "a"}, "2": {"name": "", "net": "b"}}})
    assert named("R7", "easyeda2kicad:0603WAF1002T5E") == [("R7", "a", "b", 10e3)] and named("U7", "easyeda2kicad:0603WAF1002T5E") is None
    assert named("R7", "Device:Thermistor_NTC") is None
    assert named("JP1", "mine:SJ_Bridged") == [("JP1.1", "a", "b", 1e-3)] and named("U1", "mine:Bridged_Amp") is None


def test_dnp_as_a_value_counts_as_the_mark():
    """Catches: a pull-up whose Value is DNP, for want of KiCad's mark, taken as fitted; a real value taken for one."""
    parts, _, out = fitted({r: {"value": v} for r, v in (("R1", "DNP"), ("R2", " nc "), ("R3", "10k"), ("C1", "10nF"), ("U1", "DNP10"))}, {})
    assert out == ["R1", "R2"] and sorted(parts) == ["C1", "R3", "U1"]


def test_an_address_strap_is_read_over_a_jumper():
    """The level of a part's address pin: 10k to ground with an open jumper to the supply, a closed jumper to ground, a 0 ohm
    resistor to the supply, one with the MCU on it, one with two resistors against each other.
    Catches: a strap called unknown for the jumper on it, or taken for tied while a chip can drive it."""
    def check(d):
        sch = _board(d, [
            ("U5", "Interface_Expansion:PCF8574P", "PCF8574", {"1": "SA", "2": "SB", "3": "PB0", "4": "SD", "5": "SE"}),
            ("R1", "Device:R", "10k", {"1": "SA", "2": "GND"}), ("JP1", "Jumper:SolderJumper_2_Open", "J", {"1": "SA", "2": "+3V3"}),
            ("JP2", "Jumper:SolderJumper_2_Bridged", "J", {"1": "SB", "2": "GND"}), ("R2", "Device:R", "10k", {"1": "PB0", "2": "GND"}),
            ("R3", "Device:R", "0R", {"1": "SD", "2": "+3V3"}),
            ("R4", "Device:R", "10k", {"1": "SE", "2": "+3V3"}), ("R5", "Device:R", "10k", {"1": "SE", "2": "GND"})])
        S = _Sch(sch, "U1")
        assert [_level(S, "U5", n, {}) for n in ("SA", "SB", "PB0", "SD", "SE")] == ["GND", "GND", None, "VCC", None]
    _in_folder(check)


def test_the_bench_sees_through_jumpers_and_arrays_and_not_unfitted_parts():
    """A button behind a closed jumper, one behind an open one, a LED behind one of an array, a pull-up behind a net tie; and a
    pull-up, a button and a LED that are drawn but not fitted.
    Catches: a button of the board missing on the bench, an input held high by a resistor nobody soldered."""
    def check(d):
        sch = _board(d, [
            ("SW1", "Switch:SW_Push", "A", {"1": "KEY", "2": "GND"}), ("JP1", "Jumper:SolderJumper_2_Bridged", "J", {"1": "PB0", "2": "KEY"}),
            ("SW2", "Switch:SW_Push", "B", {"1": "KEY2", "2": "GND"}), ("JP2", "Jumper:SolderJumper_2_Open", "J", {"1": "PB1", "2": "KEY2"}),
            ("RN1", "Device:R_Pack04", "330", {"2": "PB2", "7": "LA"}), ("D1", "Device:LED", "red", {"2": "LA", "1": "GND"}),
            ("NT1", "Device:NetTie_2", "N", {"1": "PB10", "2": "UP"}), ("R1", "Device:R", "10k", {"1": "UP", "2": "+3V3"}),
            ("R2", "Device:R", "10k", {"1": "PB11", "2": "+3V3"}), ("SW3", "Switch:SW_Push", "C", {"1": "PB12", "2": "GND"}),
            ("D2", "Device:LED", "red", {"2": "PB13", "1": "GND"})], gone=("R2", "SW3", "D2"))
        plan = B.plan_bench(sch, str(d / "out"))
        assert [(b["ref"], b["pin"], b["pressed_level"]) for b in plan["buttons"]] == [("SW1", "PB0", "low")], plan["buttons"]
        assert [(x["ref"], x["pin"], x["active"]) for x in plan["leds"]] == [("D1", "PB2", "high")], plan["leds"]
        assert {p: plan["pins"][p]["pull_external"] for p in ("PB10", "PB11")} == {"PB10": "up", "PB11": None}
        pins = d / "pins.json"
        pins.write_text(json.dumps({"mcu": "STM32F072C8T6", "pins": {p: {"function": "GPIO_Input"} for p in ("PB10", "PB11")}}))
        got = check_firmware_pins(sch, str(pins))
        assert [w["pin"] for w in got["warnings"] if w["check"] == "floating"] == ["PB11"] and not got["findings"], got
    _in_folder(check)


def test_the_supply_goes_in_before_the_regulator_and_not_behind_the_jumper():
    """A regulator, a closed jumper, then the MCU. Catches: a second source on the MCU's side of the jumper, which hides what
    the regulator does; a second one for a regulator whose input is one with the first's; a rail whose volts come from the net's name on one side only."""
    def check(d):
        def board(jumper, symbol=None):
            sch = _board(d / jumper, [
                ("U2", "Regulator_Linear:XC6206PxxxMR", "XC6206P332MR", {"1": "GND", "2": "REG", "3": "+5V"}),
                ("JP1", symbol or f"Jumper:SolderJumper_2_{jumper}", "10uH", {"1": "REG", "2": "VMCU"}),
                ("R1", "Device:R", "0R", {"1": "+5V", "2": "VIN2"}), ("R2", "Device:R", "see note", {"1": "AUX", "2": "GND"}),
                ("U3", "Regulator_Linear:XC6206PxxxMR", "XC6206P182MR", {"1": "GND", "2": "AUX", "3": "VIN2"})], vdd="VMCU")
            return C.Board(sch, B.plan_bench(sch, str(d / jumper / "out")))
        closed, cut = board("Bridged"), board("Open")
        for symbol in ("Fuse", "L"):
            assert [s for s in board(symbol, f"Device:{symbol}").sources if "supply" in s] == ["vsupply"], symbol
        assert [s for s in closed.sources if "supply" in s] == ["vsupply"] and closed.values["supply"] == 5.0, closed.values
        assert [x for x in closed.skipped if x[0] == "R2" and "not understood" in x[1]], closed.skipped
        assert not [x for x in closed.skipped if x[0] == "JP1"] and [x for x in cut.skipped if x[0] == "JP1"], cut.skipped
    _in_folder(check)
