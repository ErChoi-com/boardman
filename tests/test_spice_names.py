"""Net names reach ngspice the way kicad-cli spells them, and a part whose Value ngspice reads as a
model it doesn't have is named in the error (simulate) or given a stated generic model (check_voltages).

Why: kicad-cli writes a Device:LED's Value as its model name ('D1 0 Net-_D1-A_ Green'). check_voltages
re-wrote such a diode's line with KiCad's own net names ('Net-(D1-A)'), which ngspice can't parse, so
check_voltages, check_board's voltages / design / worst_case / stress all failed with "circuit not
parsed" and no part named (practice run F14). The same mismatch left every auto-named net
('Net-(R1-Pad2)') out of the answer.
"""
from __future__ import annotations

import pytest

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.checks import check_voltages as CV
from kicad_mcp.sch import schematic as SC
from kicad_mcp.checks import simulate as M
from kicad_mcp.app import cli
from kicad_mcp.design.project import create_project


def _led(work, colour="Green"):
    """+3V3 - R1 (680) - D1 (LED, Value a colour) - GND; R1 to D1 by a wire, so the net is 'Net-(D1-A)'."""
    sch = create_project(str(work / "led"), "led")["schematic"]
    SC.add_symbol(sch, "Device:R", 80, 40, value="680")
    SC.add_symbol(sch, "Device:LED", 80, 70, value=colour, rotation_deg=90)
    SC.connect_pins(sch, "R1.2", "D1.2")
    SC.connect_power(sch, "R1.1", "+3V3")
    SC.connect_power(sch, "D1.1", "GND")
    return sch


def test_led_with_a_colour_value_is_checked(work):
    """check_voltages runs (generic LED, stated), and the auto-named net between R and LED gets a
    voltage an LED at a few mA has: about 1.8 .. 2.2 V."""
    out = CV.check_voltages(_led(work))
    assert "D1" in out.get("assumed_models", {}), out
    v = out["nets"].get("Net-(D1-A)")
    assert v is not None and 1.6 < v < 2.4, out


def test_simulate_names_the_part_and_line(work):
    """simulate doesn't guess a model: its error names D1 and the netlist line ngspice refused."""
    with pytest.raises(RuntimeError) as e:
        M.simulate(_led(work), "op")
    msg = str(e.value)
    assert "D1" in msg and "netlist line" in msg and "exclude_from_sim" in msg, msg


def test_spice_node_matches_kicad_cli(work):
    """_spice_node(KiCad net name) is the name kicad-cli's SPICE netlist uses for that net."""
    chars = ["(", ")", "[", "]", "<", ">", "~", ",", " ", "=", ";", ".", "+", ":", "*", "#", "@", "-", "_"]
    n = [0]

    def f(label):
        n[0] += 1
        sch = create_project(str(work / f"n{n[0]}"), "n")["schematic"]
        SC.add_symbol(sch, "Device:R", 80, 40, value="1k")
        SC.label_pin(sch, "R1.1", label)
        SC.connect_power(sch, "R1.2", "GND")
        out = work / f"n{n[0]}.cir"
        cli("sch", "export", "netlist", "--format", "spice", "-o", str(out), sch)
        line = next(ln for ln in out.read_text(encoding="utf-8").splitlines() if ln.startswith("R1 "))
        return line.split()[1]

    def gen(rng):
        return "a" + "".join(rng.choice(chars + ["b", "{slash}"]) for _ in range(rng.randint(1, 5))) + "z"

    P.matches_reference(f, lambda label: M._spice_node("/" + label), gen, seeds=range(8))
