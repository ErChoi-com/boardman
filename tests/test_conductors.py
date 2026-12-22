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
from kicad_mcp.conductors import conductors
from kicad_mcp.firmware import check_firmware_pins
from kicad_mcp.project import create_project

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
    for lib in ("Device:R_Potentiometer", "Device:R_Network_Dividers_x02_SIP", "Device:C", "Device:LED"):
        assert joins(lib, "10k", "1", "2", "3") is None, lib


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
        def board(jumper):
            sch = _board(d / jumper, [
                ("U2", "Regulator_Linear:XC6206PxxxMR", "XC6206P332MR", {"1": "GND", "2": "REG", "3": "+5V"}),
                ("JP1", f"Jumper:SolderJumper_2_{jumper}", "J", {"1": "REG", "2": "VMCU"}),
                ("R1", "Device:R", "0R", {"1": "+5V", "2": "VIN2"}), ("R2", "Device:R", "see note", {"1": "AUX", "2": "GND"}),
                ("U3", "Regulator_Linear:XC6206PxxxMR", "XC6206P182MR", {"1": "GND", "2": "AUX", "3": "VIN2"})], vdd="VMCU")
            return C.Board(sch, B.plan_bench(sch, str(d / jumper / "out")))
        closed, cut = board("Bridged"), board("Open")
        assert [s for s in closed.sources if "supply" in s] == ["vsupply"] and closed.values["supply"] == 5.0, closed.values
        assert [x for x in closed.skipped if x[0] == "R2" and "not understood" in x[1]], closed.skipped
        assert not [x for x in closed.skipped if x[0] == "JP1"] and [x for x in cut.skipped if x[0] == "JP1"], cut.skipped
    _in_folder(check)
