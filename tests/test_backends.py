"""What every firmware simulator behind the bench has to do, asked of each through backend.Backend alone.

tests/firmware/contract.c does the same things on an ATmega328P, an RP2040 and an STM32F072; each test runs on all three.
A backend that can't do something says so in `cannot`, which the bench puts in not_simulated: then the test checks that
it is said, and that it is still true.
"""
import json
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
import test_fwsim_rp2040 as P
from kicad_mcp import bench as B
from kicad_mcp import firmware as F
from kicad_mcp import fwsim
from kicad_mcp import schematic as SC
from kicad_mcp.backend import BackendError
from kicad_mcp.cosim import elf_symbols
from kicad_mcp.project import create_project

from needs import lacks


SOURCE = Path(__file__).resolve().parent / "firmware" / "contract.c"
_DIR = Path(tempfile.mkdtemp(prefix="tracewright-backends-"))
_MADE: dict = {}
# chip: (symbol, value, {pin name: net}, serial port, ADC steps a volt, a conversion in us, supply)
CHIPS = {
    "atmega328p": ("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU",
                   {"PB0": "LED", "PD5": "PWM", "PD2": "IN", "PD3": "OD", "PC0": "AIN", "PD0": "RXD", "PD1": "TXD", "PC1": "AIN2",
                    "PD4": "BTN", "PD7": "IN2", "PB1": "LED2"},
                   "usart0", 1024 / 5.0, 104.0, "+5V"),
    "rp2040": ("MCU_RaspberryPi:RP2040", "RP2040",
               {"GPIO25": "LED", "GPIO16": "PWM", "GPIO3": "IN", "GPIO4": "OD", "GPIO26": "AIN", "GPIO0": "TXD", "GPIO1": "RXD",
                "GPIO27": "AIN2", "GPIO5": "BTN", "GPIO6": "IN2", "GPIO7": "LED2"},
               "uart0", 4096 / 3.3, 2.0, "+3V3"),
    "stm32f072": ("MCU_ST_STM32F0:STM32F072C8Tx", "STM32F072C8T6",
                  {"PB0": "LED", "PA6": "PWM", "PA4": "IN", "PB5": "OD", "PA0": "AIN", "PA9": "TXD", "PA10": "RXD", "PA1": "AIN2",
                   "PB6": "BTN", "PB7": "IN2", "PB1": "LED2"},
                  "usart1", 4095 / 3.3, 18.0, "+3V3"),
}
# a register the firmware's `u` or `v` writes, in a peripheral the simulator hasn't got
LACKS = {"atmega328p": 0x4C, "stm32f072": 0x40007800}         # the RP2040's backend reads RAM and flash only
each = pytest.mark.parametrize("chip", CHIPS)


def _elf(chip: str) -> str:
    if ("elf", chip) in _MADE:
        return _MADE["elf", chip]
    if ("no elf", chip) in _MADE:
        raise _MADE["no elf", chip]
    try:
        _MADE["elf", chip] = _build(chip)
    except unittest.SkipTest as e:                             # a tool is missing: a skip each time
        _MADE["no elf", chip] = unittest.SkipTest(str(e))
        raise
    except Exception as e:
        _MADE["no elf", chip] = AssertionError(f"contract.c doesn't build: {e}")
        raise
    return _MADE["elf", chip]


def _build(chip: str) -> str:
    out = str(_DIR / f"{chip}.elf")
    if chip == "rp2040":
        cm = (P.FW / "rp2040_board.cmake").read_text(encoding="utf-8").replace("rp2040_board.c", "contract.c").replace("hardware_pwm", "hardware_pwm hardware_spi")
        out = P._build("contract", {"CMakeLists.txt": cm, "contract.c": SOURCE})
    else:
        cc, flags = {"atmega328p": ("avr-gcc", ["-mmcu=atmega328p", "-Os"]),
                     "stm32f072": ("arm-none-eabi-gcc", ["-mcpu=cortex-m0", "-mthumb", "-O1", "-nostdlib", "-ffreestanding", "-static",
                                                         "-Wl,--section-start=.vectors=0x08000000", "-Wl,-Ttext=0x08000100",
                                                         "-Wl,-Tbss=0x20000000", "-Wl,-evectors"])}[chip]
        if not shutil.which(cc):
            lacks(f"no {cc}")
        subprocess.run([cc, *flags, str(SOURCE), "-o", out, *(["-lgcc"] if chip == "stm32f072" else [])], check=True, capture_output=True)
    if chip != "stm32f072":
        try:
            fwsim.node_exe()
            fwsim.find_package({"atmega328p": "avr8js", "rp2040": "rp2040js"}[chip])
        except FileNotFoundError as e:
            lacks(str(e))
    return out


def _board(chip: str) -> tuple[str, str]:
    """(schematic, pin file)"""
    if ("sch", chip) not in _MADE:
        lib, value, nets, _, _, _, vcc = CHIPS[chip]
        sch = create_project(str(_DIR / f"b_{chip}"), "b")["schematic"]
        SC.add_symbol(sch, lib, 120, 100, ref="U1", value=value)
        done = set()
        for p in SC.get_symbol_pins(sch, "U1"):
            name = re.split(r"[/_]", p["name"])[0]
            if p["name"] in ("VCC", "AVCC", "IOVDD", "ADC_AVDD", "USB_VDD", "VREG_VIN", "VBAT") or p["name"].startswith("VDD"):
                SC.connect_power(sch, p["pin"], vcc)
            elif p["name"] in ("GND", "AGND", "TESTEN") or p["name"].startswith("VSS"):
                SC.connect_power(sch, p["pin"], "GND")
            elif name in nets and name not in done:
                done.add(name)
                SC.label_pin(sch, p["pin"], nets[name])
        assert done == set(nets), (chip, set(nets) - done)
        for ref, lib, value, x, wires in (
                ("J1", "Connector_Generic:Conn_01x08", "header", 40, ("RXD", "TXD", "IN", "OD", "PWM", "AIN", "AIN2", "IN2")),
                ("R2", "Device:R", "1k", 160, ("LED2", "LED2K")), ("D2", "Device:LED", "green LED", 180, ("LED2K", vcc)),
                ("R3", "Device:R", "10k", 200, ("IN2", vcc)), ("SW1", "Switch:SW_Push", "button", 220, ("BTN", "GND")),
                ("R1", "Device:R", "1k", 60, ("LED", "LEDA")), ("D1", "Device:LED", "red LED", 80, ("GND", "LEDA"))):
            SC.add_symbol(sch, lib, x, 40 if ref != "J1" else 100, ref=ref, value=value)
            for i, net in enumerate(wires, 1):
                (SC.connect_power if net in ("GND", vcc) else SC.label_pin)(sch, f"{ref}.{i}", net)
        pins = _DIR / f"{chip}.json"
        fn = {"PA6": "TIM3_CH1", "PA0": "ADC_IN0", "PB0": "GPIO_Output", "PA4": "GPIO_Input", "PB5": "GPIO_Output",
              "PA1": "ADC_IN1", "PB6": "GPIO_Input", "PB7": "GPIO_Input", "PB1": "GPIO_Output",
              "PA9": "USART1_TX", "PA10": "USART1_RX"} if chip == "stm32f072" else {}
        hz = {"atmega328p": 16_000_000, "rp2040": 125_000_000, "stm32f072": 8_000_000}[chip]
        pins.write_text(json.dumps({"mcu": CHIPS[chip][1], "sysclk_hz": hz, "pins": {
            p: {"function": f, "label": CHIPS[chip][2][p]} for p, f in fn.items()}}))
        _MADE["sch", chip] = sch, str(pins)
    return _MADE["sch", chip]


class Rig:
    """A started backend, its inputs, and what its serial port said."""

    def __init__(self, chip: str, elf: str | None = None):
        self.chip = chip
        self.uart = CHIPS[chip][3]
        self.net = {net: pin for pin, net in CHIPS[chip][2].items()}
        sch, pins = _board(chip)
        self.dir = Path(tempfile.mkdtemp(dir=_DIR))
        self.plan, self.b = B.backend_for(sch, elf or _elf(chip), pins, None, self.dir, 48)
        self.pins = {d["pin"]: None for d in self.plan["digital"] + self.plan["analog"] + self.plan["buttons"]}
        self.volts = {a["pin"]: 0.0 for a in self.plan["analog"]}
        self.text, self.notes, self.errors, self.events = "", [], [], []
        try:
            self.b.start()
            self.inputs()
        except BaseException:
            self.b.stop()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.b.stop()

    def inputs(self, volts=None, volts2=None, **pins):
        self.pins.update({self.net[n]: v for n, v in pins.items()})
        if volts is not None:
            self.volts[self.net["AIN"]] = volts
        if volts2 is not None:
            self.volts[self.net["AIN2"]] = volts2
        assert self.b.set_inputs(self.pins, self.volts, frozenset([self.net["AIN"]] if volts is not None else [])) == []

    def run(self, seconds: float):
        s = self.b.advance(seconds)
        self.text += s.uart.get(self.uart, "")
        self.notes += s.notes
        self.errors += s.errors
        self.events += s.led_events
        return s

    def ask(self, c: str) -> str:
        """The answer to a command byte, without the letter it starts with."""
        n = len(self.text)
        self.b.uart_write(self.uart, [ord(c)])
        for _ in range(40):
            self.run(0.002)
            if "\n" in self.text[n:]:
                got = self.text[n:].split("\n")[0]
                assert got[0] == c, got
                return got[1:]
        raise AssertionError(f"no answer to {c!r}: {self.text[n:]!r} {self.errors}")


@each
def test_time_moves_by_exactly_what_was_asked(chip):
    """Uneven steps, then one long one; a pin's changes carry their own times, 10 ms apart whatever the steps.
    Catches: a step rounded or run over, events stamped with the step's end, interrupts missed."""
    with Rig(chip) as r:
        t = r.b.snapshot().t
        assert t == 0.0, t
        for dt in (0.001, 0.000_037, 0.0123, 0.05, 0.000_5, 0.2):
            t += dt
            assert abs(r.run(dt).t - t) < 2e-6, (dt, t)
        times = [e["t"] for e in r.events if e["led"] == "D1"]
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert len(gaps) >= 20 and all(abs(g - 0.01) < 2e-5 for g in gaps), gaps
        assert [e["on"] for e in r.events if e["led"] == "D1"][:4] == [True, False, True, False]
        for _ in range(50):
            t += 2.4e-6
            s = r.run(2.4e-6)
        assert abs(s.t - t) < 2e-6, (s.t, t)
        assert abs(int(r.ask("n")) - r.b.snapshot().t * 1000) <= 3


@each
def test_pins_pulls_and_open_drain(chip):
    """An input follows its pull until the board drives it; an open-drain pin is low when the chip pulls it down, high
    on its pull, and low when only the board pulls it down.
    Each change is an interrupt, also when the pull makes it. A pin with a pull of the board's own reads as that.
    Catches: a pull not simulated or reported, a level that stays after it is let go, wired-AND missing, an interrupt
    that never comes for a held pin, or comes with no change."""
    with Rig(chip) as r:
        r.run(0.005)
        edges = int(r.ask("e"))
        assert edges in (0, 1), edges                   # at most the pull coming on
        for drive, level in ((None, 1), (1, 1), (None, 1), (0, 0), (1, 1), (0, 0), (None, 1)):
            r.inputs(IN=drive)
            s = r.run(0.002)
            q, od = s.pins[r.net["IN"]], s.pins[r.net["OD"]]
            assert (q["mode"], q["level"], q["pull"]) == ("in", level, "up"), (drive, q)
            assert od["level"] == level and r.ask("i")[0] == str(level), (drive, od)
        assert int(r.ask("e")) - edges == 202, "two falling edges, then two rising ones"
        for drive, level in ((None, 1), (0, 0), (1, 1), (0, 0), (None, 1)):
            r.inputs(IN2=drive)
            r.run(0.002)
            assert r.ask("i")[3] == str(level), drive
        r.inputs(OD=0)
        s = r.run(0.002)
        if "open_drain" in r.b.cannot:
            assert s.pins[r.net["OD"]]["level"] == 1, "open drain works now: take it out of `cannot`"
        else:
            assert s.pins[r.net["OD"]]["level"] == 0 and r.ask("i") == "1011", s.pins[r.net["OD"]]


@each
def test_a_button_and_leds(chip):
    """A button to ground reads low while pressed. A lit LED is on, whichever level lights it, now and in its last event.
    Catches: buttons ignored, an LED shown the wrong way round."""
    with Rig(chip) as r:
        r.run(0.005)
        for pressed in (False, True, False):
            r.inputs(BTN=0 if pressed else None)
            r.run(0.002)
            assert r.ask("i")[2] == str(int(not pressed)), pressed
        seen = set()
        for _ in range(8):
            s = r.run(0.005)
            assert s.leds["D2"]["on"] is True and s.leds["D1"]["on"] == [e["on"] for e in r.events if e["led"] == "D1"][-1], s.leds
            seen.add(s.leds["D1"]["on"])
        assert seen == {True, False}


@each
def test_memory_reads_and_writes(chip):
    """A variable of the firmware's, both ways, and its neighbours left alone; looking at a peripheral the simulator hasn't
    got isn't the firmware using it. Catches: bytes shifted or dropped, a write that does nothing."""
    with Rig(chip) as r:
        r.run(0.01)
        at = elf_symbols(_elf(chip))["cell"][0]
        assert r.b.read_memory(at, 1) == b"A" == r.ask("m").encode()
        around = r.b.read_memory(at - 2, 6)
        r.b.write_memory(at, b"Z")
        assert r.b.read_memory(at - 2, 6) == around[:2] + b"Z" + around[3:] and r.ask("m") == "Z"
        r.b.write_memory(at - 2, around)
        assert r.b.read_memory(at - 2, 6) == around and r.ask("m") == "A"
        if chip in LACKS:
            r.b.read_memory(LACKS[chip], 1)
        r.run(0.002)
        assert r.notes == [] and r.errors == [], (r.notes, r.errors)


@each
def test_firmware_that_crashes_is_an_error(chip):
    """A jump to where there is nothing. Catches: a chip gone quiet without a word."""
    with Rig(chip) as r:
        r.run(0.01)
        r.b.uart_write(r.uart, [ord("x")])
        try:
            r.run(0.02)
        except BackendError as e:
            r.errors.append(str(e))
        assert r.errors, r.notes


@each
def test_firmware_that_stops_overflows_or_keeps_resetting_is_said(chip):
    """What a user has to hear of, with the pins and the serial port just gone quiet. Healthy firmware, and one reset, are no error.
    Catches: a hang, a stack that ran into something else, or a reset loop that passes for a run without errors."""
    def said(command, seconds=0.05, times=1):
        with Rig(chip) as r:
            r.run(0.01)
            for _ in range(times):
                r.b.uart_write(r.uart, [ord(command)])
                r.run(seconds)
            return " ".join(r.errors), " ".join(r.notes)
    assert said("n")[0] == ""
    errors, notes = said("h")
    assert not errors and "endless loop with interrupts off" in notes, (errors, notes)
    errors, _ = said("o")
    assert ("HardFault" if chip == "stm32f072" else "stack has") in errors, errors
    errors, notes = said("r")
    assert not errors and "reset the chip" in notes, (errors, notes)
    assert "keeps resetting the chip" in said("r", times=3)[0]


@each
def test_a_file_that_is_no_firmware_for_the_chip_is_refused(chip, tmp_path):
    """Cut short anywhere, empty, the HEX or raw file, a program for a computer, no code, and (STM32) code that has no vector table
    or is for a chip with more flash or RAM. On the bench and in run_firmware.
    Catches: a simulator that runs nothing, or half of it, and calls the run clean."""
    good = Path(_elf(chip)).read_bytes()
    phoff, shoff = struct.unpack_from("<2I", good, 0x1C)
    size, count = struct.unpack_from("<2H", good, 0x2A)
    heads = [(at, struct.unpack_from("<8I", good, at)) for at in range(phoff, phoff + size * count, size)]
    end = max(h[1] + h[4] for _, h in heads if h[0] == 1)

    def edited(field, value):
        b = bytearray(good)
        for at, h in heads:
            struct.pack_into("<I", b, at + 4 * field, value(h[field]))
        return bytes(b)
    bad = {"empty": b"", "short": good[:-1], "sections": good[:shoff], "code": good[:end - 1], "header": good[:30],
           "HEX": b":100000000C9434000C94FF000C9451000C945100B1\n", "ELF": good[end - 64:end], "computer": b"\x7fELF\2\1\1" + bytes(80)}
    for name, data in bad.items():
        f = tmp_path / f"{name}.elf"
        f.write_bytes(data)
        with pytest.raises(ValueError, match={"computer": "computer", "HEX": "HEX", "ELF": "ELF", "empty": "empty"}.get(name, "cut short")):
            with Rig(chip, str(f)):
                pass
    f.write_bytes(good[:end - 1])
    sch, pins = _board(chip)
    with pytest.raises(ValueError, match="cut short"):
        F.run_firmware(sch, str(f), pins, seconds=0.01, out_dir=str(tmp_path / "o"))
    f.write_bytes(edited(4, lambda _: 0))                       # segments that hold nothing
    try:
        with Rig(chip, str(f)) as r:
            r.run(0.01)
            assert "empty flash" in " ".join(r.errors), r.errors
    except (ValueError, BackendError) as e:
        assert re.search("boot loader|nothing for the flash", str(e)), e
    if chip != "stm32f072":
        return
    vectors = good.index(struct.pack("<I", 0x20001000))
    for at, value, why in ((0, 0x20008000, "more RAM"), (0, 0, "vector table"), (4, 0x0800_0200, "vector table"), (4, 0x0900_0001, "vector table")):
        b = bytearray(good)
        struct.pack_into("<I", b, vectors + at, value)
        f.write_bytes(b)
        with pytest.raises(ValueError, match=why):
            with Rig(chip, str(f)):
                pass
    b = bytearray(good)
    at, h = next(x for x in heads if x[1][0] == 1 and x[1][3] != 0x08000000 and x[1][3] >> 24 == 8)
    struct.pack_into("<I", b, at + 12, 0x08010000)
    f.write_bytes(b)
    with pytest.raises(ValueError, match="bytes of flash|vector table"):
        with Rig(chip, str(f)):
            pass


@each
def test_inputs_outlast_the_firmwares_own_reset(chip):
    """The firmware resets the chip: it starts again, and what is held, let go, pressed or pulled is as it was.
    Catches: a simulator that drops the board's levels with the chip's registers."""
    with Rig(chip) as r:
        r.inputs(volts=1.5, IN=1, IN2=1, BTN=0)
        r.run(0.01)
        for held in (1, None):
            r.inputs(IN2=held)
            r.run(0.002)
            before = r.ask("i"), int(r.ask("a"))
            assert before[0] == "1101", before
            boots = r.text.count("boot\n")
            r.b.uart_write(r.uart, [ord("r")])
            r.run(0.05)
            assert r.text.count("boot\n") == boots + 1, r.text[-40:]
            assert (r.ask("i"), abs(int(r.ask("a")) - before[1]) <= 1) == (before[0], True), (held, r.text[-40:])


@each
def test_the_chips_speed(chip):
    """`mips` where the simulator has it: a fixed loop takes four times as long at a quarter of it. Elsewhere it is refused."""
    with Rig(chip) as r:
        r.run(0.01)
        if chip != "stm32f072":
            with pytest.raises(ValueError, match="own clock"):
                r.b.set_speed(12)
            return
        fast = int(r.ask("l"))
        r.b.set_speed(12)
        assert 3.7 < int(r.ask("l")) / fast < 4.3, fast


@each
def test_pwm_frequency_and_duty(chip):
    """1 kHz, a quarter high (63 of 250 on the AVR), as its registers or its edges give it.
    Catches: a wrong clock, the duty taken from the wrong channel or inverted."""
    with Rig(chip) as r:
        s = r.run(0.03)
        q = s.pins[r.net["PWM"]]
        assert abs(q["duty"] - 0.25) < 0.0025 and q["mode"] == "af", q
        if "hz" in q:
            hz = q["hz"]
        else:
            regs = s.regs[q["timer"].split()[0]]
            hz = 8e6 / (regs["PSC"] + 1) / (regs["ARR"] + 1)
        assert abs(hz - 1000) < 0.5, (q, hz)


@each
def test_adc_readings_and_how_long_one_takes(chip):
    """Readings within 2 steps of volts x steps a volt; a conversion takes 13 ADC clocks on the AVR (104 us), 96 on the
    RP2040 (2 us), 252 on the STM32 (18 us).
    Catches: the wrong reference or channel, volts that lag a step behind, a conversion in no time without a word."""
    _, _, _, _, per_volt, us, _ = CHIPS[chip]
    with Rig(chip) as r:
        r.run(0.005)
        for v in (0.0, 0.5, 1.65, 3.0):
            r.inputs(volts=v)
            assert abs(int(r.ask("a")) - v * per_volt) <= 2, (v, r.text[-20:])
        r.inputs(volts=0.5, volts2=2.5)
        assert abs(int(r.ask("a")) - 0.5 * per_volt) <= 2 and abs(int(r.ask("b")) - 2.5 * per_volt) <= 2, r.text[-20:]
        took = int(r.ask("c")) / 10
        if "adc_time" in r.b.cannot:
            assert took < 0.8 * us, f"{took} us: conversions take their time now: take it out of `cannot`"
        else:
            assert abs(took - us) < 0.1 * us + 1.5, took
        r.inputs(volts=3.0)
        high = r.ask("d")
        r.inputs(volts=0.0)
        if "analog_levels" in r.b.cannot:
            assert high == r.ask("d"), "a digital read sees the volts now: take it out of `cannot`"
        else:
            assert (high, r.ask("d")) == ("1", "0")
            r.inputs(AIN=1)                             # held at the supply, not at the 0 V it was given
            assert int(r.ask("a")) >= 1020, r.text[-20:]
            r.inputs(AIN=None)
        r.inputs(volts=1.5)
        if "supply" in r.b.cannot:
            with pytest.raises(ValueError):
                r.b.set_supply(3.0)
        else:
            vcc = 5.0 if chip == "atmega328p" else 3.3
            r.b.set_supply(0.9 * vcc)
            assert abs(int(r.ask("a")) - 1.5 * per_volt / 0.9) <= 2, r.text[-20:]


@each
def test_serial_port_both_ways(chip):
    """200 bytes in one go, in short steps; a carriage return is dropped; 100 characters take their time on the line.
    Catches: a byte lost at a step's end or when typed faster than the line, text sent in no time without a word."""
    with Rig(chip) as r:
        r.run(0.01)
        assert r.text == "boot\n", r.text
        sent = "0123456789" * 20
        r.b.uart_write(r.uart, [ord(c) for c in sent])
        for _ in range(200):
            r.run(0.00037)
        assert r.text == "boot\n" + "".join(chr(ord(c) + 1) for c in sent), r.text
        r.b.uart_write(r.uart, [12, ord("p"), 0xC2, 0xA8])      # comes back as CR, q, and the two bytes of an e with an accent
        for _ in range(200):
            r.run(0.000_01)
        assert r.text.endswith("9:q\u00e9"[1:]), r.text[-6:]
        took = int(r.ask("s").strip("."))
        if "uart_time" in r.b.cannot:
            assert took <= 1, f"{took} ms: sending takes its time now: take it out of `cannot`"
        else:
            assert 5 <= took <= 9, took                 # 8.7 ms, less what fits in a FIFO


@each
def test_a_peripheral_the_simulator_lacks_is_reported(chip):
    """Nothing before it is used, then one note, and another for another one. Catches: a stub that swallows the
    firmware's writes without a word, only the first of them told."""
    with Rig(chip) as r:
        r.run(0.02)
        assert r.notes == [] and r.errors == [], (r.notes, r.errors)
        r.ask("u")
        r.run(0.01)
        assert len(r.notes) == 1 and "isn't simulated" in r.notes[0], r.notes
        assert {"atmega328p": "SPI", "rp2040": "I2C0", "stm32f072": "peripheral TSC"}[chip] in r.notes[0], r.notes
        r.ask("v")
        r.run(0.01)
        assert len(set(r.notes)) == len(r.notes) == 2 and "isn't simulated" in r.notes[1], r.notes


@each
def test_firmware_for_another_chip_is_refused(chip):
    """Catches: an ELF of the wrong kind loaded and run as garbage."""
    other = "stm32f072" if chip == "atmega328p" else "atmega328p"
    with pytest.raises(ValueError, match="firmware|built for"):
        Rig(chip, _elf(other))


@each
def test_a_dead_or_hung_simulator_is_an_error_and_a_restart_is_clean(chip):
    """The process killed, then stopped in mid-run: an error within the limit both times, no pretending afterwards, and
    start() gives a chip at time 0 that boots again and forgot its inputs.
    Catches: waiting for ever, results from a dead simulator, a pin still held from before."""
    with Rig(chip) as r:
        limit = r.b.wall_s
        for how in ("kill", "stop"):
            r.inputs(IN=0)
            r.run(0.02)
            assert r.text.startswith("boot\n") and r.ask("i")[0] == "0"
            if how == "stop" and not hasattr(signal, "SIGSTOP"):
                break
            p = r.b.process
            if how == "kill":
                p.kill()
                p.wait(10)
            else:
                r.b.wall_s = 2.0
                p.send_signal(signal.SIGSTOP)
            t0 = time.monotonic()
            with pytest.raises(BackendError):
                r.run(0.02)
            assert time.monotonic() - t0 < 20
            with pytest.raises(BackendError):
                r.run(0.02)
            if how == "stop" and p.poll() is None:
                p.kill()
            r.b.wall_s = limit
            r.b.start()
            r.text, r.pins = "", dict.fromkeys(r.pins)
            r.inputs()
            s = r.run(0.02)
            assert abs(s.t - 0.02) < 2e-6 and r.text == "boot\n" and s.pins[r.net["IN"]]["level"] == 1, (how, s.t, r.text)
        junk = r.dir / "junk.elf"
        junk.write_bytes(b"no ELF at all")
        r.b.elf = str(junk)
        with pytest.raises(ValueError):
            r.b.start()
        assert r.b.process is None
        for do in (lambda: r.run(0.01), lambda: r.inputs(IN=0), r.b.snapshot, lambda: r.b.read_memory(0x100, 1),
                   lambda: r.b.write_memory(0x100, b"a"), lambda: r.b.uart_write(r.uart, [65])):
            with pytest.raises(BackendError):
                do()


@each
def test_what_a_backend_cannot_do_reaches_the_user(chip):
    """Also the chip file's figures nobody checked against a datasheet. Catches: a limit known to the code and told to nobody."""
    sch, pins = _board(chip)
    b = B.make_bench(sch, _elf(chip), pins)
    try:
        assert set(b.backend.cannot.values()) <= set(b.plan["not_simulated"]), b.plan["not_simulated"]
        figures = [n for n in b.plan["not_simulated"] if n.startswith("Not checked against the")]
        assert len(figures) == (chip != "stm32f072"), figures
        b.run(0.02)
        b.uart_write(CHIPS[chip][3], "u")
        assert any("isn't simulated" in n for n in b.run(0.02)["noticed"]), b.state()["noticed"]
        b.set("AIN2", 2.0)
        b.uart_write(CHIPS[chip][3], "b")
        b.run(0.02)
        got = int(b.uart_since({})[0][CHIPS[chip][3]].rstrip().rsplit("b", 1)[1])
        assert abs(got - 2.0 * CHIPS[chip][4]) <= 2, got
        b.uart_write(CHIPS[chip][3], "x")
        try:
            b.run(0.02)
        except BackendError:
            pass
        assert b.state()["errors"], b.state()
    finally:
        b.close()


def test_an_stm32f1s_pulls_reach_its_interrupts():
    """The F1's pulls sit in other registers than every later STM32's. Holding and letting go each pin, both ways round.
    Catches: a held pin that never interrupts, the wrong half of BSRR, an output that forgets the level set before it was one."""
    if not shutil.which("arm-none-eabi-gcc"):
        lacks("no arm-none-eabi-gcc")
    elf = _DIR / "f1.elf"
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m3", "-mthumb", "-O1", "-nostdlib", "-ffreestanding", "-static",
                    "-Wl,--section-start=.vectors=0x08000000", "-Wl,-Ttext=0x08000100", "-Wl,-Tbss=0x20000000", "-Wl,-evectors",
                    str(SOURCE.parent / "f1_pull.c"), "-o", str(elf)], check=True, capture_output=True)
    sch = create_project(str(_DIR / "b_f1"), "b")["schematic"]
    SC.add_symbol(sch, "MCU_ST_STM32F1:STM32F103C8Tx", 120, 100, ref="U1", value="STM32F103C8T6")
    for p in SC.get_symbol_pins(sch, "U1"):
        if p["name"].startswith(("VDD", "VBAT", "VSS")):
            SC.connect_power(sch, p["pin"], "GND" if p["name"].startswith("VSS") else "+3V3")
        elif p["name"] in ("PA2", "PA3", "PA4", "PA0"):
            SC.label_pin(sch, p["pin"], {"PA3": "DOWN", "PA4": "UP", "PA0": "AIN", "PA2": "EXT"}[p["name"]])
    SC.add_symbol(sch, "Connector_Generic:Conn_01x03", 40, 100, ref="J1", value="header")
    SC.add_symbol(sch, "Device:R", 60, 160, ref="R1", value="10k")
    SC.label_pin(sch, "R1.1", "EXT")
    SC.connect_power(sch, "R1.2", "+3V3")
    for i, net in enumerate(("DOWN", "UP", "AIN"), 1):
        SC.label_pin(sch, f"J1.{i}", net)
    pins = _DIR / "f1.json"
    pins.write_text(json.dumps({"mcu": "STM32F103C8T6", "sysclk_hz": 8_000_000, "pins": {
        "PA3": {"function": "GPIO_Input", "label": "DOWN"}, "PA4": {"function": "GPIO_Input", "label": "UP"},
        "PA0": {"function": "GPIO_Input", "label": "AIN"}, "PA2": {"function": "GPIO_Input", "label": "EXT"}}}))
    plan, b = B.backend_for(sch, str(elf), str(pins), None, Path(tempfile.mkdtemp(dir=_DIR)), 48)
    at = elf_symbols(str(elf))

    def read(name):
        return int.from_bytes(b.read_memory(at[name][0], 4), "little")
    try:
        b.start()
        held = dict.fromkeys(d["pin"] for d in plan["digital"])
        assert set(held) == {"PA0", "PA2", "PA3", "PA4"}
        b.set_inputs(held, {})
        b.advance(0.001)
        assert read("fresh") == 0x44444445, hex(read("fresh"))
        got = [(read("level"), read("falls"), read("rises"))]
        for pin, level in (("PA4", 1), ("PA4", 0), ("PA4", None), ("PA3", 0), ("PA3", 1), ("PA3", None)):
            held[pin] = level
            assert b.set_inputs(held, {}) == []
            s = b.advance(0.001)
            assert s.errors == [], s.errors
            got.append((read("level"), read("falls"), read("rises")))
        assert got == [(45, 0, 0), (45, 0, 0), (44, 1, 0), (45, 1, 1), (45, 1, 1), (47, 1, 2), (45, 2, 2)], got
    finally:
        b.stop()


@each
def test_run_firmware_goes_on_after_a_reset(chip):
    """The same reset in a run_firmware run: inputs given before it hold after it. Catches: a Cortex-M that comes back with
    stack and start address 0, and pins, buttons or volts that the reset takes away."""
    sch, pins = _board(chip)
    uart, pin = CHIPS[chip][3], {net: p for p, net in CHIPS[chip][2].items()}
    out = F.run_firmware(sch, _elf(chip), pins, seconds=0.1, out_dir=str(_DIR / f"run_{chip}"),
                         inputs=[{"at": 0.01, "pin": pin["IN"], "level": 0}, {"at": 0.01, "press": "SW1"},
                                 {"at": 0.01, "adc": pin["AIN"], "volts": 1.5}, {"at": 0.012, "uart": uart, "text": "i"},
                                 {"at": 0.015, "uart": uart, "text": "a"}, {"at": 0.02, "uart": uart, "text": "r"},
                                 {"at": 0.07, "uart": uart, "text": "i"}, {"at": 0.075, "uart": uart, "text": "a"},
                                 {"at": 0.08, "uart": uart, "text": "A"}])
    text = "".join(out["uart"].values())
    assert text.count("boot") == 2 and text.rstrip().endswith("B") and out["errors"] == [], (text, out["errors"])
    said = [ln for ln in text.replace("boot", "").split() if ln]
    assert said[0] == said[2] == "i0001", text                  # IN, OD that follows it, BTN, IN2
    volts = [int(said[k][1:]) for k in (1, 3)]
    assert all(abs(v - 1.5 * CHIPS[chip][4]) <= 2 for v in volts), text


def test_an_error_renode_logs_reaches_the_bench():
    """Catches: Renode's own errors read and dropped."""
    with Rig("stm32f072") as r:
        r.b.renode.cmd("log \"it broke\" 3")
        r.run(0.001)
        assert r.errors == ["Renode: Script: it broke"], r.errors
        assert r.run(0.001).errors == []


def test_each_renode_keeps_its_own_history():
    """Two at once write their commands to a file each, and it is gone when they are closed.
    Catches: the one history file of the user, which stops the second Renode on Windows and fills with our commands."""
    from kicad_mcp.backend_renode import Renode
    from kicad_mcp.firmware import renode_exe
    try:
        renode_exe()
    except Exception as e:
        lacks(str(e))
    a, b = Renode(), Renode()
    try:
        for r, word in ((a, "one"), (b, "two")):
            r.cmd(f'python "print(\'{word}\')"')
        seen = [(r._home / "history").read_text(encoding="utf-8") for r in (a, b)]
        assert "one" in seen[0] and "two" not in seen[0] and "two" in seen[1] and "one" not in seen[1], seen
    finally:
        a.close()
        b.close()
    assert not a._home.exists() and not b._home.exists()
