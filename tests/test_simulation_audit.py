"""Faults an audit of the simulation code found: each let a simulation pass, or give a number, that the board would not.

Most need no simulator: a board is written as a netlist, and what the co-simulation makes of it is read. The last ones
run Renode, KiCad and arm-none-eabi-gcc.
"""
from __future__ import annotations

import ctypes
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import backend_renode as BR
from kicad_mcp.sim import bench as B
from kicad_mcp.sim import cosim as C
from kicad_mcp.sch import netlist as NL
from kicad_mcp.sim import firmware as F
from kicad_mcp.generated_tests import fw_props as FP
from kicad_mcp.sim import renode_parts as RP
from kicad_mcp.datasheets import renode_stub as RS
from kicad_mcp.checks import simulate as SIM

FIRMWARE = Path(__file__).resolve().parent / "firmware"
MCU = "MCU_ST_STM32F0:STM32F072C8Tx"


def part(lib, value, pins, description="", dnp=False):
    """A netlist part; pins {number: (name, net)}."""
    return {"lib": lib, "value": value, "footprint": "", "fields": {"Description": description}, "dnp": dnp,
            "pins": {n: {"name": a, "type": "passive", "net": net} for n, (a, net) in pins.items()}}


def two(lib, value, a, b, names=("", ""), **more):
    return part(lib, value, {"1": (names[0], a), "2": (names[1], b)}, **more)


def fet(value, gate, drain, source, **more):
    return part(f"Transistor_FET:{value}", value, {"1": ("G", gate), "2": ("S", source), "3": ("D", drain)}, **more)


def use(monkeypatch, parts):
    nets = {}
    for ref, p in parts.items():
        for n, d in p["pins"].items():
            nets.setdefault(d["net"], []).append((ref, n, d["type"]))
    for module in (NL, C):
        monkeypatch.setattr(module, "parts_and_nets", lambda _: (parts, nets))


def plan(pins=None, **more):
    """A bench plan; pins {pin: (net, function)}."""
    return {"mcu": "U1", "vref": 3.3, "analog": [], "digital": [], "buttons": [], "usb": None, "not_simulated": [],
            "pins": {p: {"pin": p, "net": n, "function": f} for p, (n, f) in (pins or {}).items()}, **more}


def circuit(monkeypatch, parts, pins=None, **more):
    use(monkeypatch, parts)
    return C.Board("x.kicad_sch", plan(pins, **more), {})


def element(board, name):
    return next(ln for ln in board.lines if ln.split()[0].lower() == name.lower()).split()


def mcu(**pins):
    return part(MCU, "STM32F072C8T6", {"1": ("VDD", "+3V3"), "2": ("VSS", "GND"),
                                       **{str(i): (pin, net) for i, (pin, net) in enumerate(pins.items(), 10)}})


# ------------------------------------------------------------------ the circuit
def test_nets_with_like_names_stay_apart(monkeypatch):
    """Catches: SENSE+ and SENSE- (a shunt), +5V and -5V, or Vin and VIN joined into one node, so what is between them is shorted."""
    b = circuit(monkeypatch, {"R1": two("Device:R", "0R1", "SENSE+", "SENSE-"), "R2": two("Device:R", "10k", "+5V", "-5V"),
                              "R3": two("Device:R", "1k", "Vin", "VIN"), "R4": two("Device:R", "1k", "/amp/OUT", "amp_OUT")})
    for r in ("RR1", "RR2", "RR3", "RR4"):
        _, a, z, _ = element(b, r)
        assert a.lower() != z.lower(), (r, a)
    assert C._node("/OUT") == C._node("OUT") == "n_out" and C._node("GND") == "0"


@pytest.mark.parametrize("value, said, p", [
    ("BSS84", "-0.13A Id, -50V Vds, P-Channel MOSFET, SOT-23", True), ("IRLML6402", "P-Channel MOSFET", True),
    ("2N7002", "0.115A Id, 60V Vds, N-Channel MOSFET, SOT-23", False), ("Q_PMOS_GSD", "", True), ("Q_NMOS_GSD", "", False)])
def test_a_fets_channel_is_read_from_its_symbol(monkeypatch, value, said, p):
    """Catches: a P-channel FET simulated as an N-channel one because its name isn't on a list."""
    b = circuit(monkeypatch, {"Q1": fet(value, "GATE", "OUT", "VIN", description=said)})
    assert (" pmos(" in " ".join(b.models.values())) is p and not b.unsure, b.models


def test_a_fets_channel_from_its_library_symbol(monkeypatch):
    """A schematic from an older KiCad: no Description of its own, only the library symbol's."""
    q = {**fet("AO3401A", "GATE", "OUT", "VIN"), "description": "-4.0A Id, -30V Vds, P-Channel MOSFET, SOT-23"}
    assert "QP" in circuit(monkeypatch, {"Q1": q}).models


def test_a_fet_of_unknown_channel_is_said(monkeypatch):
    b = circuit(monkeypatch, {"Q1": fet("XYZ123", "GATE", "OUT", "VIN")})
    assert [r for r, _ in b.unsure] == ["Q1"]


def test_links_beads_zeners_and_unfitted_parts(monkeypatch):
    """Catches: a 0 ohm link or a ferrite bead drawn as an open circuit (what it feeds reads 0 V), a Zener that never clamps,
    a part that isn't on the board taking part."""
    d = {"names": ("K", "A")}
    b = circuit(monkeypatch, {
        "R1": two("Device:R", "0R", "A", "B"), "FB1": two("Device:FerriteBead", "600R", "+3V3", "VDDA"),
        "D1": two("Device:D_Zener", "BZT52C3V3", "AIN", "GND", **d), "D2": two("Diode:BZX84Cxx", "5.1V", "AIN", "GND", description="Zener diode", **d),
        "D3": two("Device:D_Zener", "Zener", "AIN", "GND", **d), "D4": two("Device:D", "1N4148", "AIN", "GND", **d),
        "R9": two("Device:R", "10k", "A", "GND", dnp=True)})
    assert float(element(b, "RR1")[3]) == C.LINK_OHMS and 0 < float(element(b, "RFB1")[3]) < 1
    assert "BV=3.3 " in b.models["DZ_D1"] and "BV=5.1 " in b.models["DZ_D2"] and element(b, "DD4")[3] == "DSI"
    assert [r for r, _ in b.skipped] == ["R9"] and [r for r, _ in b.unsure] == ["D3"] and element(b, "DD3")[3] == "DSI"
    b = circuit(monkeypatch, {"D1": part("Diode:BAT54S", "BAT54S", {"1": ("A", "GND"), "2": ("K", "VDD"), "3": ("COM", "AIN")}),
                              "D2": two("Diode:B340", "B340", "OUT", "GND", description="40V 3A Schottky Barrier Rectifier Diode", **d)})
    assert [r for r, _ in b.skipped] == ["D1"] and element(b, "DD2")[3] == "DSCH"


def test_a_seed_goes_on_meaning_the_same_board(monkeypatch):
    """Catches: a stand-in figure added to the list moving every value drawn after it."""
    import random
    b = circuit(monkeypatch, {"R1": two("Device:R", "1k", "A", "GND")}) and C.Board("x", plan(), {}, seed=7)
    rng = random.Random(7)
    for k, (_, lo, hi, _) in C.STANDINS.items():
        assert k in C.LATER_STANDINS or b.standins[k] == rng.uniform(lo, hi), k
    assert b.values["R1"] == 1000 * (1 + rng.uniform(-0.01, 0.01)) and b.standins["ferrite_ohms"] != C.STANDINS["ferrite_ohms"][0]


# ------------------------------------------------------------------ the chip's pins
class Fake:
    """A bench whose chip shows the pins it is given and keeps what it is told."""

    def __init__(self, the_plan, pins):
        self.plan, self.last, self.regs, self.sets, self.t = the_plan, {"pins": pins}, {}, {}, 0.0
        self.supply, self.asked, self.text, self.notes = None, [], {}, []

    def set(self, name, value): self.sets[name] = value
    def set_supply(self, *v): self.supply = v
    def add_note(self, text): self.notes.append(text)
    add_error = add_note
    def uart_since(self, _): out, self.text = self.text, {}; return out, {}          # noqa: E704
    def run(self, s): self.asked.append(s); self.t += s                                # noqa: E702


def lockstep(board, bench, late=0.0):
    """A Cosim over a faked chip and circuit; each slice of the circuit ends `late` seconds after its end."""
    c = object.__new__(C.Cosim)
    c.plan, c.bench, c.board, c.slice, c.t = board.plan, bench, board, 5e-4, 0.0
    c._want, c._sent, c._levels, c._ripple, c._partial = {}, {}, {}, {}, {}
    c.trace, c.reports, c.lines_seen, c._cursor, c._usb_cursor = [None], [], [], {}, 0
    c.report_uart, c.over_usb, c.timer_clock, c._supply_told = None, False, 8e6, ""
    c.report_re = re.compile(C.Cosim.__init__.__kwdefaults__["report"])
    bench.usb_total, bench.usb_events = 0, []

    class Spice:
        t, vec = 0.0, {}

        def step(self, until, **_):
            self.t = until + late
            return self.vec
    c.spice = Spice()
    return c


def test_pins_without_a_pin_file_and_cubemx_pins_are_in_the_circuit(monkeypatch):
    """Catches: pins left out of the circuit without a word: all of them when there is no pin file, and CubeMX's PWM
    and interrupt pins, whose signals have names of their own."""
    nets = {"PA6": "PWM", "PA0": "AIN", "PC13": "KEY", "PA9": "TXD"}
    board = {"U1": mcu(**nets)}
    assert set(circuit(monkeypatch, board, {p: (n, None) for p, n in nets.items()}).pins) == set(nets)
    fw = F._read_ioc("PA6.Signal=S_TIM3_CH1\nSH.S_TIM3_CH1.0=TIM3_CH1,PWM Generation1 CH1\nPA0.Signal=ADCx_IN0\n"
                     "SH.ADCx_IN0.0=ADC1_IN0,IN0\nPC13.Signal=GPXTI13\nPC13.GPIO_PuPd=GPIO_PULLUP\nPA9.Signal=USART1_TX\n")
    assert {p: d["function"] for p, d in fw["pins"].items()} == {
        "PA6": "TIM3_CH1", "PA0": "ADC1_IN0", "PC13": "GPIO_EXTI13", "PA9": "USART1_TX"}
    assert fw["pins"]["PC13"]["dir"] == "in" and F._read_ioc("PA6.Signal=S_TIM3_CH1")["pins"]["PA6"]["function"] == "TIM3_CH1"
    b = circuit(monkeypatch, board, {p: (n, fw["pins"][p]["function"]) for p, n in nets.items()})
    assert set(b.pins) == {"PA6", "PA0", "PC13"} and [p for p, _ in b.unconnected] == ["PA9"], b.unconnected


def test_a_timer_pin_that_is_an_input_is_not_driven(monkeypatch):
    """An encoder on TIM3_CH1. Catches: the circuit holding it at ground through the pin, its pull-up ignored, its level never
    reaching the firmware."""
    b = circuit(monkeypatch, {"U1": mcu(PA6="ENC", PA8="PWM")}, {"PA6": ("ENC", "TIM3_CH1"), "PA8": ("PWM", "TIM1_CH1")},
                digital=[{"pin": "PA6", "net": "ENC"}, {"pin": "PA8", "net": "PWM"}])
    c = lockstep(b, Fake(b.plan, {"PA6": {"mode": "af", "pull": "up", "level": 0, "duty": None},
                                  "PA8": {"mode": "af", "pull": None, "level": 0, "duty": 0.25, "timer": "timer1 ch1"}}))
    c.spice.vec = {f"v({b.vdd})": {"last": 3.3, "min": 3.3, "max": 3.3}, "v(n_enc)": {"last": 3.3}, "v(n_pwm)": {"last": 3.3}}
    c.run(1e-9)
    on, off = c._level_shape(1.0), c._level_shape(0.0)
    assert (c._want["voe_pa6"], c._want["vpu_pa6"], c._want["voe_pa8"]) == (off, on, on), c._want
    assert c.bench.sets == {"PA6": "high"}


def test_an_analog_pin_follows_a_supply_above_nominal(monkeypatch):
    """A pot at its top on a 5 V chip fed 5.25 V. Catches: the pin capped at the nominal supply while the ADC's reference isn't:
    975 counts for 1023."""
    b = circuit(monkeypatch, {"U1": mcu(PA0="AIN")}, {"PA0": ("AIN", "")}, vref=5.0, simulator="avr8js",
                io={"vil": [0.3, 0], "vih": [0.6, 0]}, analog=[{"pin": "PA0", "net": "AIN"}])
    c = lockstep(b, Fake(b.plan, {"PA0": {"mode": "in", "oe": False}}))
    c.spice.vec = {f"v({b.vdd})": {"last": 5.25, "min": 5.25, "max": 5.25}, "v(n_ain)": {"last": 5.25, "min": 5.25, "max": 5.25}}
    c.run(1e-9)
    assert c.bench.supply == (5.25, 5.25) and c.bench.sets == {"PA0": 5.25}
    c.spice.vec = {k: {"last": 5.24867, "min": 5.24867, "max": 5.24867} for k in c.spice.vec}      # rounds up, over the supply
    c.run(1e-9)
    assert c.bench.sets["PA0"] <= 5.24867


def test_a_charger_without_a_model_still_powers_the_board(monkeypatch):
    """USB and a cell go into a charger that has no model; its output feeds the 3.3 V regulator. Catches: the whole board at 0 V because of one
    missing part, rails given as {nom, min, max} not read, a regulator's V_{OUT} not known for an output."""
    charger = part("Battery_Management:BQ24075RGT", "BQ24075", {"1": ("IN", "VBUS"), "2": ("OUT", "VSYS"), "3": ("BAT", "CELL+"), "4": ("VSS", "GND")})
    charger["pins"]["2"]["type"] = "power_out"
    use(monkeypatch, {"U1": mcu(), "U2": charger, "J1": part("Connector:USB_C_Receptacle", "usb", {"1": ("VBUS", "VBUS"), "2": ("GND", "GND")}),
                      "U3": part("Regulator_Linear:ME6211C33M5", "ME6211C33", {"1": ("V_{IN}", "VSYS"), "2": ("V_{SS}", "GND"), "5": ("V_{OUT}", "+3V3")})})
    intent = {"rails": {"VSYS": {"nom": 4.4, "min": 3.3, "max": 5.25}, "CELL+": {"nom": 3.7}, "+3V3": 3.3}, "sources": ["VBUS", "CELL+"]}
    b = C.Board("x.kicad_sch", plan(), intent)
    assert b.values[f"supply_{C._node('VSYS')}"] == 4.4 and b.values[f"supply_{C._node('CELL+')}"] == 3.7 and b.ldos["+3V3"][2] == 3.3, b.values
    assert f"supply_{C._node('VBUS')}" not in b.values and b.assumed == ["VSYS is held at 4.4 V, as U2, which makes it, has no model"]


def test_the_two_clocks_do_not_drift(monkeypatch):
    """Slices of the circuit that end 1.3 us late, for a second. Catches: the time a slice overran taken from the firmware and never
    given back, 2.6 ms after a second."""
    b = circuit(monkeypatch, {"U1": mcu(PA0="AIN")})
    c = lockstep(b, Fake(b.plan, {}), late=1.3e-6)
    c.run(1.0)
    assert abs(c.t - c.bench.t) < 1e-9 and abs(c.t - 1.0) < 2e-6, (c.t, c.bench.t)


def test_reports_are_read_from_each_port_apart(monkeypatch):
    """Catches: a report's last byte lost at the line's end, two ports' text run together into a report nobody sent."""
    c = lockstep(circuit(monkeypatch, {"U1": mcu()}), Fake(plan(), {}))
    for text in ({"usart1": "HID 01 02 03 04\nHID 05 ", "usart2": "log "}, {"usart2": "AA BB\r\n", "usart1": "06 \r\n"}):
        c.bench.text = text
        c._read_uart()
    assert [r for _, r in c.reports] == [[1, 2, 3, 4], [5, 6]] and "log AA BB" in [ln for _, ln in c.lines_seen]


# ------------------------------------------------------------------ the bench
@pytest.mark.parametrize("said, on", [("P-Channel MOSFET", "low"), ("N-Channel MOSFET", "high")])
def test_a_load_is_on_when_its_transistor_is(monkeypatch, said, on):
    """Catches: a motor behind a P-channel high-side switch shown running while it is off, and off while it runs."""
    use(monkeypatch, {"U1": mcu(PA6="GATE", PA0="N1", PA1="N2", PA2="N3"), "Q1": fet("Q", "GATE", "MOT", "VIN", description=said),
                      "M1": two("Motor:Motor_DC", "motor", "MOT", "GND", ("+", "-"))})
    S = F._Sch("x", "U1")
    loads = B._as_loads(S, B._switched_loads(S, "PA6", "GATE"))
    assert [(ld["ref"], ld["on"]) for ld in loads] == [("M1", on)]
    b = object.__new__(B.Bench)
    b.plan, b.t, b.pressed, b.volts, b._planned = {**plan(), "leds": [], "rail_leds": [], "loads": loads}, 0.0, {}, {}, 0
    drive = {level: b._board_state({"PA6": q}, {})["loads"]["M1"]["drive"]
             for level, q in (("high", {"mode": "out", "level": 1}), ("low", {"mode": "out", "level": 0}), ("none", {"mode": "in"}))}
    assert drive == {"high": float(on == "high"), "low": float(on == "low"), "none": 0.0}


def state_of(loads, pins) -> dict:
    """{load: (drive, runs backwards)} that the bench shows with these levels or duties on the chip's pins."""
    b = object.__new__(B.Bench)
    b.plan, b.t, b.pressed, b.volts, b._planned = {**plan(), "leds": [], "rail_leds": [], "loads": loads}, 0.0, {}, {}, 0
    now = b._board_state({p: {"mode": "af", "duty": v} if isinstance(v, float) else {"mode": "out", "level": v} for p, v in pins.items()}, {})
    return {ref: (ld["drive"], ld.get("reversed", False)) for ref, ld in now["loads"].items()}


def test_a_button_is_found_by_a_label_only_it_has_and_set_by_any_word():
    """Catches: of two switches with the same value the first pressed without a word, and a button set to "high" or "closed" left released."""
    rows = [{"id": "SW1", "net": "A", "pin": "PA0", "label": "TS-1187", "pressed_level": "low"},
            {"id": "SW2", "net": "B", "pin": "PA1", "label": "TS-1187", "pressed_level": "high"}, {"id": "SW3", "net": "SW1_N", "pin": "PA2", "label": "sw2", "pressed_level": "low"}]
    def find(name):
        return (B.by_name(rows, name, "button", "id", "net", "pin", label="label") or {}).get("id")
    assert [find(n) for n in ("SW2", "B", "PA2", "sw2", "SW9")] == ["SW2", "SW2", "SW3", "SW3", None]
    with pytest.raises(KeyError, match="SW1, SW2"):
        find("ts-1187")
    words = {"pressed": (1, 1), "closed": (1, 1), True: (1, 1), 1: (1, 1), "released": (0, 0), "Open": (0, 0), False: (0, 0), 0: (0, 0), None: (0, 0), "low": (1, 0), "high": (0, 1)}
    assert {w: tuple(int(B.is_pressed(b, w)) for b in rows[:2]) for w in words} == words
    with pytest.raises(ValueError, match="SW1"):
        B.is_pressed(rows[0], "halfway")


@pytest.mark.parametrize("top", ["P-Channel MOSFET", "N-Channel MOSFET"])
def test_an_h_bridges_motor_runs_when_current_can_flow(monkeypatch, top):
    """All 16 settings of a bridge's four transistors, against the circuit: current needs one end of the motor at the supply and the other at ground.
    Catches: only the last transistor asked (a motor shown running with one transistor on, or both ends at ground), and the direction lost."""
    def high(ref, gate, out):           # an NMOS has its drain at the supply, a PMOS its source
        return {ref: fet("Q", gate, *(("VIN", out) if top[0] == "N" else (out, "VIN")), description=top)}
    use(monkeypatch, {"U1": mcu(PA0="G1", PA1="G2", PA2="G3", PA3="G4"), **high("Q1", "G1", "OA"), "Q2": fet("Q", "G2", "OA", "GND", description="N-Channel"),
                      **high("Q3", "G3", "OB"), "Q4": fet("Q", "G4", "OB", "GND", description="N-Channel"), "M1": two("Motor:Motor_DC", "motor", "OA", "OB", ("+", "-"))})
    S = F._Sch("x", "U1")
    loads = B._as_loads(S, [d for i in range(4) for d in B._switched_loads(S, f"PA{i}", f"G{i + 1}")])
    assert [ld["ref"] for ld in loads] == ["M1"] and len(loads[0]["by"]) == 4
    for k in range(16):
        on = [bool(k >> i & 1) for i in range(4)]
        a, b = ({(1, 0): 1, (0, 1): 0}.get(pair) for pair in (tuple(map(int, on[:2])), tuple(map(int, on[2:]))))
        if all(on[:2]) or all(on[2:]):
            continue                    # a short across the supply: no motor's business
        want = (float(None not in (a, b) and a != b), (a, b) == (0, 1))
        assert state_of(loads, {f"PA{i}": int(v != (top[0] == "P" and i in (0, 2))) for i, v in enumerate(on)})["M1"] == want, on
    upper = {"PA0": 1 if top[0] == "N" else 0, "PA2": 0 if top[0] == "N" else 1}
    assert state_of(loads, {**upper, "PA1": 0, "PA3": 0.3})["M1"] == (0.3, False)


def test_a_connectors_pins_are_loads_of_their_own(monkeypatch):
    """Two strips on one plug, each behind its transistor. Catches: the plug shown with the last transistor's drive alone."""
    use(monkeypatch, {"U1": mcu(PA0="G1", PA1="G2"), "Q1": fet("Q", "G1", "RED", "GND", description="N-Channel"), "Q2": fet("Q", "G2", "BLUE", "GND", description="N-Channel"),
                      "J1": part("Connector:Conn_01x03", "strip", {"1": ("Pin_1", "VIN"), "2": ("Pin_2", "RED"), "3": ("Pin_3", "BLUE")})})
    S = F._Sch("x", "U1")
    loads = B._as_loads(S, [d for i in range(2) for d in B._switched_loads(S, f"PA{i}", f"G{i + 1}")])
    assert state_of(loads, {"PA0": 0.25, "PA1": 1}) == {"J1 RED": (0.25, False), "J1 BLUE": (1.0, False)}


def test_an_unfitted_part_is_not_on_the_simulated_board(monkeypatch):
    use(monkeypatch, {"U1": mcu(PA5="LED", PA0="N1", PA1="N2", PA2="N3"),
                      "D1": two("Device:LED", "red", "LED", "GND", ("A", "K"), dnp=True), "R1": two("Device:R", "1k", "N1", "GND"),
                      "J1": two("Connector:Conn_01x02", "SWD", "N2", "N3", dnp=True)})
    assert "J1" in F._Sch("x", None, fitted=True).parts          # its pads are there
    assert "D1" in F._leds_buttons(F._Sch("x", None))[0] and F._leds_buttons(F._Sch("x", None, fitted=True))[0] == {}


def test_an_advanced_timer_drives_nothing_without_its_main_output():
    """STM32's output control table (RM0091, "Output control bits for complementary OCx and OCxN channels").
    Catches: PWM reported on a pin the chip leaves off, CHxN given CHx's duty."""
    r = {"CR1": 1, "CCMR1": 6 << 4, "CCMR2": 0, "ARR": 999, "CCR1": 250, "CCR2": 0, "CCR3": 0, "CCR4": 0}
    both, only_n, only, active_low = 0b0101, 0b0100, 0b0001, 0b1101
    on, off = {"BDTR": 1 << 15}, {"BDTR": 0}
    for ccer, moe, n, want in ((only, {}, False, 0.25), (both, on, False, 0.25), (both, on, True, 0.75), (only_n, on, True, 0.25),
                               (only_n, on, False, None), (active_low, on, True, 0.25), (both, off, False, None), (both, off, True, None)):
        assert BR.timer_duty({**r, "CCER": ccer, **moe}, 0, n) == want, (bin(ccer), moe, n)
    for capture_filter in range(16):            # CC1S = 1: an input, with a filter where an output has its mode
        assert BR.timer_duty({**r, "CCMR1": 1 | capture_filter << 4, "CCER": only}, 0) is None, capture_filter


# ------------------------------------------------------------------ parts, runs, builds
def test_part_numbers_give_the_right_part_and_size():
    """Catches: 01G read as 1 Mbit, a LIS3DHH (another accelerometer, another ID) taken for a LIS3DH, an MT25QL answering
    with the 1.8 V part's ID without a word."""
    for name, tok, mbit in (("MT25QL01GBBB8E12", "MT25Q", 1024), ("MT25QU02GCBB", "MT25Q", 2048), ("S25HL01GT", "S25H", 1024),
                            ("MT25QL128ABA1ESE", "MT25Q", 128), ("S25HL512T", "S25H", 512), ("MX25R3235F", "MX25R", 32)):
        assert RP._mbit_in_name(name, tok) == mbit, name
    tables = RP.load_register_tables()
    for name, there in (("LIS3DHTR", True), ("LIS3DH", True), ("LIS3DHH", False), ("LIS3DHHTR", False)):
        assert bool(RP.match_table({"value": name}, tables)[0]) is there, name
    assert RP.match_name("LSM6DSOXTR") is None and RP.match_name("LSM6DSOTR") == "LSM6DSO"


def test_a_registers_reset_bit_and_a_values_constant_bits(tmp_path):
    """An INA219 driver writes RST, then waits for CNVR. Catches: RST staying set and nothing being reset, CNVR never coming."""
    t = RS.load(str(RP.TABLES_DIR / "ina219.json"))

    class Request:
        IsInit = IsRead = IsWrite = False
        Offset = Value = 0
    code, space = compile(RS.gen_mmio({**t, "hooks": []}), "ina219", "exec"), {}

    def do(kind, offset=0, value=0):
        space["request"] = q = Request()
        setattr(q, "Is" + kind, True)
        q.Offset, q.Value = offset, value
        exec(code, space)
        return q.Value
    do("Init")
    do("Write", 5, 0x1000)
    assert do("Read", 5) == 0x1000
    do("Write", 0, 0x8000)
    assert (do("Read", 0), do("Read", 5)) == (0x399F, 0)
    assert "ResetBits = 0x8000" in RS.gen_cs(t, RS.class_name(t))
    bus = {"kind": "value_source", "property": "Bus", "register": "BUS_VOLTAGE", "counts_per_unit": 250, "shift": 3, "default": 0.0, "constant": 2}
    (tmp_path / "t.json").write_text(json.dumps({**json.loads((RP.TABLES_DIR / "ina219.json").read_text("utf-8")), "properties": {}, "terms": {}, "hooks": [bus]}))
    plain = RS.load(str(tmp_path / "t.json"))
    assert "<< 3) & 0xFFFFUL | 0x2UL;" in RS.gen_cs(plain, RS.class_name(t))


def test_a_transient_that_stops_early_is_an_error():
    """Catches: the first 20 us of a 5 ms run returned as the run."""
    SIM._whole_run("tran 10u 5m", {"vectors": {"time": {"re": [0.0, 5e-3]}}})
    SIM._whole_run("op", {"vectors": {}})
    for vectors in ({"time": {"re": [0.0, 1e-5, 2e-5]}}, {}):
        with pytest.raises(RuntimeError, match="couldn't converge.*too small"):
            SIM._whole_run("tran 10u 5m", {"vectors": vectors, "log": ["stderr doAnalyses: TRAN:  Timestep too small"]})


def test_a_changed_source_is_built_again(tmp_path):
    """Sources in a folder, a header beside the project. Catches: the last build tested again after an edit."""
    if not any(shutil.which(c) for c in ("cc", "gcc", "clang")):
        raise unittest.SkipTest("no C compiler")
    (tmp_path / "fw" / "src").mkdir(parents=True)
    (tmp_path / "common").mkdir()
    header, source = tmp_path / "common" / "it.h", tmp_path / "fw" / "src" / "logic.c"
    source.write_text('#include <stdint.h>\n#include "../../common/it.h"\nvoid tw_setup(void){} void tw_reset(void){} '
                      "void tw_output(const uint8_t *b, int n){}\nint tw_tick(uint16_t *a, uint8_t *r){ r[0] = IT; return 1; }\n")
    got = []
    for it in (1, 99):
        header.write_text(f"#define IT {it}\n")
        try:
            lib = FP.host_build({"dir": tmp_path / "fw", "fw": {"host_sources": ["src/logic.c"]}})
        except RuntimeError as e:
            if "won't load" in str(e):
                raise unittest.SkipTest(str(e)) from None
            raise
        r = (ctypes.c_uint8 * 64)()
        lib.tw_tick((ctypes.c_uint16 * 32)(), r)
        got.append(r[0])
    assert got == [1, 99]


# ------------------------------------------------------------------ with KiCad and Renode
def test_kicads_own_transistors_say_their_channel(work):
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.design.project import create_project
    sch = create_project(str(work / "q"), "q")["schematic"]
    want = {"Q1": ("Transistor_FET:BSS84", True), "Q2": ("Transistor_FET:AO3401A", True), "Q3": ("Transistor_FET:2N7002", False),
            "Q4": ("Transistor_BJT:MMBT3906", True), "Q5": ("Transistor_BJT:MMBT3904", False)}
    for i, (ref, (lib, _)) in enumerate(want.items()):
        SC.add_symbol(sch, lib, 60 + 30 * i, 100, ref=ref, value=lib.split(":")[1])
    parts, _ = NL.parts_and_nets(sch)
    assert {r: F.p_channel(parts[r]) for r in want} == {r: p for r, (_, p) in want.items()}, {r: parts[r]["fields"] for r in want}


def test_main_output_enable_on_the_simulated_chip(work):
    """TIM1 in Renode, which keeps nothing written to BDTR: no pin has a duty until the firmware sets MOE, the complementary
    outputs have theirs, and the firmware reads back what it wrote."""
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.design.project import create_project
    if not shutil.which("arm-none-eabi-gcc"):
        raise unittest.SkipTest("no arm-none-eabi-gcc")
    elf = str(work / "moe.elf")
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m0", "-mthumb", "-Os", "-Wall", "-nostdlib", "-nostartfiles",
                    "-Wl,--section-start=.vectors=0x08000000", "-Wl,-Ttext=0x08000100", "-Wl,-Tbss=0x20000000", "-Wl,-evectors",
                    str(FIRMWARE / "stm32f072_moe.c"), "-o", elf], check=True, capture_output=True)
    sch = create_project(str(work / "moe"), "moe")["schematic"]
    SC.add_symbol(sch, MCU, 120, 100, ref="U1", value="STM32F072C8T6")
    nets = {"PA8": "HIGH", "PA7": "LOW", "PB0": "LONE"}
    for p in SC.get_symbol_pins(sch, "U1"):
        if p["name"].startswith("VDD") or p["name"] == "VBAT":
            SC.connect_power(sch, p["pin"], "+3V3")
        elif p["name"].startswith("VSS"):
            SC.connect_power(sch, p["pin"], "GND")
        elif p["name"] in nets:
            SC.label_pin(sch, p["pin"], nets[p["name"]])
    SC.add_symbol(sch, "Connector_Generic:Conn_01x03", 60, 100, ref="J1", value="out")
    for i, net in enumerate(nets.values(), 1):
        SC.label_pin(sch, f"J1.{i}", net)
    said = work / "pins.json"
    said.write_text(json.dumps({"mcu": "STM32F072C8T6", "sysclk_hz": 8000000, "pins": {
        "PA8": {"function": "TIM1_CH1"}, "PA7": {"function": "TIM1_CH1N"}, "PB0": {"function": "TIM1_CH2N"}}}), encoding="utf-8")
    at = C.elf_symbols(elf)
    for firmware in (str(said), None):              # which output a pin is, from the pin file and from its alternate function
        b = B.Bench(sch, elf, firmware, mips=48)
        try:
            pins = b.run(0.01)["pins"]
            assert [pins[p].get("duty") for p in nets] == [None] * 3 and all("MOE" in pins[p]["off"] for p in nets), pins
            b.write_memory(at["go"][0], b"\x01")
            pins = b.run(0.01)["pins"]
            assert [pins[p]["duty"] for p in nets] == [0.25, 0.75, 0.25] and not any("off" in pins[p] for p in nets), pins
            assert int.from_bytes(b.peek(at["seen"][0], 4), "little") == 1 << 15 | 10
            assert not b.errors, b.errors
        finally:
            b.close()
