"""AVR firmware on a board: run_firmware, the bench and the co-simulation with the ATmega328P and ATtiny85
running in avr8js (kicad_mcp/sim/fwsim.py, data/fwsim/). Every expected value is the datasheet's formula worked
out here (clock / prescaler / TOP, volts x 1024 / reference), not a number the simulator gave.

Needs avr-gcc, Node.js and the avr8js package (python -m kicad_mcp.fwsim); skipped, saying so, without them.
The co-simulation tests need ngspice as well.
"""
from __future__ import annotations

import base64
import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import bench as B
from kicad_mcp.sim import cosim as C
from kicad_mcp.sim import firmware as F
from kicad_mcp import installed
from kicad_mcp.sim import fw_tools, fwsim
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

FW = Path(__file__).parent / "firmware"
_DIR = Path(tempfile.mkdtemp(prefix="boardman-avr-test-"))
_MADE: dict = {}
LINE = re.compile(r"pot (\d+) rc (\d+) sw (\d)(\d)")


def _once(key, make):
    if key not in _MADE:
        _MADE[key] = make()
    return _MADE[key]


def _ready():
    if not shutil.which("avr-gcc"):
        raise unittest.SkipTest("avr-gcc is needed to build the test firmware")
    try:
        fwsim.node_exe()
        fwsim.find_package("avr8js")
    except FileNotFoundError as e:
        raise unittest.SkipTest(str(e)) from None


def _elf(name: str, mcu: str, hz: int) -> str:
    def build():
        out = _DIR / f"{name}.elf"
        subprocess.run(["avr-gcc", f"-mmcu={mcu}", f"-DF_CPU={hz}UL", "-Os", "-Wall", str(FW / f"{name}.c"), "-o", str(out)],
                       check=True, capture_output=True)
        return str(out)
    _ready()
    return _once(name, build)


def _place(sch, lib, x, y, ref, value, nets: dict):
    SC.add_symbol(sch, lib, x, y, ref=ref, value=value)
    for pin, net in nets.items():
        if net in ("GND", "+5V"):
            SC.connect_power(sch, f"{ref}.{pin}", net)
        else:
            SC.label_pin(sch, f"{ref}.{pin}", net)


def _board() -> str:
    """ATmega328P with a 16 MHz crystal at 5 V: a pot on PC0, PD6 through 10k / 100n to PC1, an LED on PB5,
    SW1 (to ground, no resistor) on PD2, SW2 (to +5V, 10k pull-down) on PD4, a motor on PB1 through a MOSFET,
    a reset button on PC6."""
    def build():
        sch = create_project(str(_DIR / "uno"), "uno")["schematic"]
        _place(sch, "MCU_Microchip_ATmega:ATmega328P-A", 120, 100, "U1", "ATmega328P-AU", {
            "4": "+5V", "6": "+5V", "18": "+5V", "3": "GND", "5": "GND", "21": "GND", "7": "XT1", "8": "XT2",
            "17": "LED", "32": "BTN", "2": "SEL", "23": "POT", "24": "RC", "10": "PWM", "13": "MOTOR", "29": "RST",
            "30": "RXD", "31": "TXD"})
        _place(sch, "Device:Crystal", 40, 40, "Y1", "16MHz", {"1": "XT1", "2": "XT2"})
        _place(sch, "Device:R", 60, 40, "R1", "1k", {"1": "LED", "2": "LEDA"})
        _place(sch, "Device:LED", 80, 40, "D1", "red LED", {"2": "LEDA", "1": "GND"})
        _place(sch, "Switch:SW_Push", 200, 40, "SW1", "A", {"1": "BTN", "2": "GND"})
        _place(sch, "Switch:SW_Push", 200, 60, "SW2", "B", {"1": "SEL", "2": "+5V"})
        _place(sch, "Switch:SW_Push", 200, 80, "SW3", "RESET", {"1": "RST", "2": "GND"})
        _place(sch, "Device:R", 220, 60, "R2", "10k", {"1": "SEL", "2": "GND"})
        _place(sch, "Device:R_Potentiometer", 200, 110, "RV1", "10k", {"1": "+5V", "2": "POT", "3": "GND"})
        _place(sch, "Device:R", 60, 160, "R3", "10k", {"1": "PWM", "2": "RC"})
        _place(sch, "Device:C", 80, 160, "C1", "100n", {"1": "RC", "2": "GND"})
        _place(sch, "Transistor_FET:2N7002", 200, 160, "Q1", "2N7002", {"1": "MOTOR", "2": "GND", "3": "MDRAIN"})
        _place(sch, "Motor:Motor_DC", 220, 150, "M1", "motor", {"1": "+5V", "2": "MDRAIN"})
        _place(sch, "Connector_Generic:Conn_01x03", 40, 100, "J1", "serial", {"1": "RXD", "2": "TXD", "3": "GND"})
        return sch
    return _once("board", build)


def _worker(name, mcu, hz, pins, **kw):
    return fwsim.Worker(mcu, _elf(name, mcu, hz), osc_hz=hz, ckdiv8=False, avcc=5.0, aref=None, pins=pins, pulls={}, **kw)


# ----------------------------------------------------------------------------- the chip alone
def test_what_is_added_to_avr8js_behaves_as_the_datasheet_says():
    """Pull-ups and PUD, a flag register that keeps the flags not cleared, a 13-clock conversion, free running,
    power-down stopping timer 0 while the watchdog wakes it, idle not stopping it, INT0 / pin change counts,
    typed serial input, and a watchdog reset that clears the peripherals but not .noinit RAM or EEPROM.
    Catches: any of those left to avr8js, which does none of them."""
    w = _worker("avr_selftest", "atmega328p", 16_000_000, ["PB0", "PB1", "PD2", "PD6", "PD7"])
    text, edges = b"", []

    def go(seconds):
        nonlocal text
        s = w.run(seconds)
        text += bytes(s["uart"].get("usart0", []))
        edges.extend(s["edges"])
        return s
    try:
        w.call({"op": "set", "volts": {"PC0": 1.25}, "pins": {"PD2": 1, "PB0": 0}})
        while b"ready" not in text and edges[-1:] is not None:
            assert go(0.01)["t"] < 1.0, text
        for _ in range(3):
            for v in (0, 1):
                w.call({"op": "set", "pins": {"PD2": v}})
                go(0.001)
        for v in (1, 0, 1):
            w.call({"op": "set", "pins": {"PB0": v}})
            go(0.001)
        w.call({"op": "uart", "name": "usart0", "bytes": [ord("Z")]})
        go(0.08)
    finally:
        w.close()
    got = text.decode()
    for line in ("boot 1 por 1 wdr 0", "pull 0 1 0", f"flags {1 | 2} 1", "sleep 0 1", "int0 3 pcint 3 got Z",
                 "boot 2 por 0 wdr 1", "tccr1b 0 eeprom a5"):
        assert line in got.split("\n"), (line, got)
    code, cycles = map(int, re.search(r"adc (\d+) cycles (\d+)", got).groups())
    assert code == 1.25 * 1024 / 5 and 13 * 128 <= cycles <= 13 * 128 + 40, (code, cycles)
    assert abs(int(re.search(r"free (\d+)", got).group(1)) - 0.010 * 16e6 / 1664) <= 3, got
    at = {(p, v): t for p, t, v in edges if p in ("PD6", "PD7")}
    assert abs(at["PD7", 0] - at["PD7", 1] - 16384 / 128e3) < 1e-3, at      # a 16K watchdog period
    assert abs(at["PD6", 0] - at["PD6", 1] - 25 * 256 * 256 / 16e6) < 5e-3, at


def test_attiny85_timers_and_adc():
    """Timer 0 fast PWM (OCR+1 counts of 256), timer 1 PWM from the 64 MHz PLL and from the CPU clock, its duty
    set from the ADC, and the switch made by INT0.
    Catches: timer 1 counting up and down (half the frequency), the PLL clock ignored, ADC3 not PB3."""
    w = _worker("tiny85_pwm", "attiny85", 8_000_000, [f"PB{i}" for i in range(5)])
    try:
        w.call({"op": "set", "volts": {"PB3": 1.5}})
        s = w.run(0.01)["pins"]
        assert abs(s["PB0"]["hz"] / (8e6 / 8 / 256) - 1) < 1e-3 and abs(s["PB0"]["duty"] - 200 / 256) < 1e-3, s
        ocr = int(1.5 * 1024 / 5) * 250 // 1024
        assert abs(s["PB4"]["hz"] / (64e6 / 250) - 1) < 1e-3 and abs(s["PB4"]["duty"] - ocr / 250) < 1e-3, s
        w.call({"op": "set", "volts": {"PB3": 4.0}, "pins": {"PB2": 0}})
        s = w.run(0.01)["pins"]
        ocr = int(4.0 * 1024 / 5) * 250 // 1024
        assert abs(s["PB4"]["hz"] / (8e6 / 4 / 250) - 1) < 1e-3 and abs(s["PB4"]["duty"] - ocr / 250) < 1e-3, s
        w.call({"op": "set", "volts": {"PB3": 0}})
        s = w.run(0.01)["pins"]
        assert "hz" not in s["PB4"] and s["PB4"]["level"] == 0, s       # OCR1B = 0 holds the pin low
    finally:
        w.close()


def _arduino() -> str:
    """The sketch built with the Arduino AVR core as installed (its own flags, minus link-time optimization)."""
    _ready()
    root = next((c.parents[2] for d in fw_tools._roots()["arduino"] for c in d.glob("packages/arduino/hardware/avr/*/cores/arduino/Arduino.h")), None)
    if not root:
        raise unittest.SkipTest("no Arduino AVR core: install.py arduino-cli brings it")
    d = Path(tempfile.mkdtemp(dir=_DIR))
    core, libs = root / "cores" / "arduino", [root / "libraries" / n / "src" for n in ("SoftwareSerial", "EEPROM")]
    flags = ["-mmcu=atmega328p", "-DF_CPU=16000000L", "-DARDUINO=10819", "-DARDUINO_AVR_UNO", "-DARDUINO_ARCH_AVR", "-Os",
             "-w", "-ffunction-sections", "-fdata-sections", f"-I{core}", f"-I{root / 'variants' / 'standard'}",
             *[f"-I{x}" for x in libs]]

    def run(*cmd):
        subprocess.run([str(c) for c in cmd], cwd=d, check=True, capture_output=True, timeout=120)
    run("avr-gcc", *flags, "-c", *core.glob("*.c"))
    run("avr-gcc", *flags, "-x", "assembler-with-cpp", "-c", *core.glob("*.S"))
    run("avr-g++", *flags, "-std=gnu++11", "-fpermissive", "-fno-exceptions", "-fno-threadsafe-statics", "-c",
        FW / "arduino_uno.cpp", *libs[0].glob("*.cpp"), *core.glob("*.cpp"))
    run("avr-gcc", "-mmcu=atmega328p", "-Os", "-Wl,--gc-sections", *sorted(d.glob("*.o")), "-o", "sketch.elf", "-lm")
    return str(d / "sketch.elf")


def test_an_arduino_sketch_on_its_unmodified_core():
    """Six analogWrite outputs, micros(), analogRead, an interrupt, Serial, EEPROM, and SoftwareSerial read back
    from its pin's edges. analogWrite(v) is v/255 on the phase-correct timers 1 and 2, (v+1)/256 on timer 0's fast PWM.
    Catches: a driver written for the chip, not for this simulator, finding something missing; fast bit-banged
    edges taken for a waveform."""
    w = fwsim.Worker("atmega328p", _arduino(), osc_hz=16e6, ckdiv8=False, avcc=5.0, aref=None, pulls={},
                     pins=["PD2", "PD3", "PD5", "PD6", "PD7", "PB0", "PB1", "PB2", "PB3", "PB5"])
    text, edges, notes = b"", [], []
    try:
        w.call({"op": "set", "volts": {"PC0": 3.0}, "pins": {"PD2": 1, "PD7": 1}})
        for i in range(60):
            if i in (30, 31, 32, 33):
                w.call({"op": "set", "pins": {"PD2": i % 2}})
            if i == 40:
                w.call({"op": "uart", "name": "usart0", "bytes": [ord("q")]})
            s = w.run(0.005)
            text += bytes(s["uart"].get("usart0", []))
            edges += s["edges"]
            notes += s["notes"]
    finally:
        w.close()
    first, *lines = text.decode().split("\r\n")[:-1]
    rows = [x.split(" ") for x in lines]
    assert first == "42" and notes == [], (first, notes)
    assert {r[1] for r in rows} == {str(int(3.0 * 1024 / 5))} and rows[0][2] == "0" and rows[-1][2] == "2", rows
    assert "q" in [r[3] for r in rows], rows
    for pin, hz, duty in (("PD3", 16e6 / 64 / 510, 1 / 255), ("PD5", 16e6 / 64 / 256, 65 / 256),
                          ("PD6", 16e6 / 64 / 256, 129 / 256), ("PB1", 16e6 / 64 / 510, 191 / 255),
                          ("PB2", 16e6 / 64 / 510, 254 / 255), ("PB3", 16e6 / 64 / 510, 30 / 255)):
        got = s["pins"][pin]
        assert abs(got["hz"] / hz - 1) < 1e-3 and abs(got["duty"] - duty) < 2e-4, (pin, got, hz, duty)
    led = [t for p, t, v in edges if p == "PB5" and v is not None][1:]
    assert all(abs(b - a - 0.020) < 1e-3 for a, b in zip(led[::2], led[1::2])), led      # delay(20)
    line = [(t, v) for p, t, v in edges if p == "PB0" and v is not None]

    def level(t):
        return next((v for at, v in reversed(line) if at <= t), 1)
    heard, free = "", 0.0
    for t, v in line:
        if v == 0 and t >= free:
            heard += chr(sum(level(t + (1.5 + k) / 9600) << k for k in range(8)))
            free = t + 9.5 / 9600
    assert len(heard) >= 8 and heard == ("Uz" * len(heard))[:len(heard)], repr(heard)


# ----------------------------------------------------------------------------- what the chip is told, and says
HEAD = """#include <avr/io.h>
#include <avr/eeprom.h>
#include <avr/interrupt.h>
#include <avr/sleep.h>
#include <util/delay.h>
"""
UART = "static void put(char c){ while(!(UCSR0A & _BV(UDRE0))); UDR0 = c; }\n"


def _code(name: str, body: str, mcu: str = "atmega328p", hz: int = 16_000_000) -> str:
    """The ELF of a few lines of C."""
    def build():
        src = _DIR / f"{name}.c"
        src.write_text(HEAD + (UART if mcu == "atmega328p" else "") + body)
        out = _DIR / f"{name}.elf"
        subprocess.run(["avr-gcc", f"-mmcu={mcu}", f"-DF_CPU={hz}UL", "-Os", "-w", str(src), "-o", str(out)],
                       check=True, capture_output=True)
        return str(out)
    _ready()
    return _once(name, build)


def _run_code(name, body, seconds=0.02, mcu="atmega328p", hz=16_000_000, volts=None, load=None, pins=("PB0", "PB1")):
    """(UART text, notes, faults, the last snapshot, RAM / registers from 0x20) of a few lines of C."""
    kw = {"osc_hz": hz, "ckdiv8": False, "avcc": 5.0, "aref": None, "pins": list(pins), "pulls": {}, **(load or {})}
    w = fwsim.Worker(mcu, _code(name, body, mcu), **kw)
    try:
        w.call({"op": "set", "pins": {}, "volts": volts or {}})
        s = w.run(seconds)
        regs = w.call({"op": "read", "addr": 0, "n": 0x60})["bytes"]
        return bytes(s["uart"].get("usart0", [])).decode("latin1"), s["notes"], s["faults"], s, regs
    finally:
        w.close()


def test_the_clock_comes_from_the_pin_file_the_fuses_or_the_crystal():
    """In that order; the values are the fuse table's (CKSEL 0010 is the 8 MHz RC, CKDIV8 programmed is 0).
    Catches: one of the three ignored, CKDIV8 inverted, a crystal's part number read as its frequency."""
    from kicad_mcp.sim import bench_worker as W
    for value, hz in (("16MHz", 16e6), ("16.000MHz", 16e6), ("ABM3-16.000MHZ-B2-T", 16e6), ("HC49 16MHz", 16e6), ("16M", 16e6),
                      ("16", 16e6), ("8,000MHz", 8e6), ("32.768kHz", 32768), ("Crystal", None), ("ABM3", None), ("900MHz", None)):
        assert W._frequency(value) == hz, (value, W._frequency(value))
    chip = fwsim.CHIPS["atmega328p"]
    for fw, crystal, fuse, want in (({"sysclk_hz": 12e6}, 16e6, b"\x62", (12e6, False)), ({}, 16e6, b"\x62", (8e6, True)),
                                    ({}, 16e6, b"\xe2", (8e6, False)), ({}, 16e6, b"\xff", (16e6, False)),
                                    ({}, 16e6, b"\x7f", (16e6, True)), ({}, 16e6, None, (16e6, False)), ({}, None, None, (8e6, True))):
        assert W._avr_clock(chip, fw, crystal, fuse)[:2] == want, (fw, crystal, fuse)
    elf = _code("fuses", "FUSES = {.low = 0x62, .high = 0xD9, .extended = 0xFF};\nint main(void){ DDRB = 1; for(;;) PINB = 1; }")
    clock, said = W._clock("atmega328p", chip, {}, 16e6, elf)
    assert clock == {"osc_hz": 8e6, "ckdiv8": True} and "fuses" in said, (clock, said)
    clock, said = W._clock("atmega328p", chip, {}, None, _code("plain", "int main(void){ for(;;); }"), "Y1")
    assert clock["osc_hz"] == 8e6 and "Y1" in said, said


def test_the_clock_prescaler_changes_time():
    """CKDIV8 at reset, then CLKPR to 1: a loop of _delay_ms(1) for 8 MHz takes 8 ms before and 1 ms after.
    Catches: the prescaler ignored at reset, or time not rescaled when it changes."""
    w = fwsim.Worker("atmega328p", _code("clkpr", "int main(void){ DDRB = 1; PINB = 1; _delay_ms(1); PINB = 1; CLKPR = 0x80; CLKPR = 0;"
                                         " _delay_ms(1); PINB = 1; for(;;); }", hz=8_000_000),
                     osc_hz=8e6, ckdiv8=True, avcc=5.0, aref=None, pins=["PB0"], pulls={})
    try:
        t = [e[1] for e in w.run(0.02)["edges"] if e[2] is not None]
    finally:
        w.close()
    steps = [b - a for a, b in zip(t, t[1:])][-2:]
    assert abs(steps[0] - 0.008) < 2e-5 and abs(steps[1] - 0.001) < 1e-5, (t, steps)


def test_the_uart_whatever_the_order_of_its_registers():
    """UCSR0A written after the transmitter is on, TXC cleared by hand around each byte, a byte kept while another
    flag is cleared or UCSR0B changes, and seven data bits.
    Catches: a write to UCSR0A clearing UDRE or RXC, which stops the next byte for ever."""
    for name, init in (("ua", "UCSR0A |= _BV(U2X0);"), ("ub", "UBRR0L = 103; UCSR0A &= ~_BV(U2X0);")):
        got = _run_code(name, "int main(void){ UBRR0L = 16; UCSR0B = 0x18; UCSR0C = 6; %s put('h'); put('i'); for(;;); }" % init)
        assert got[0] == "hi", (name, got[:3])
    got = _run_code("rs485", "int main(void){ DDRB = 1; UBRR0L = 16; UCSR0A = 2; UCSR0B = 8; for (char c = 'a'; c < 'd'; c++) {"
                    " PORTB |= 1; UCSR0A |= _BV(TXC0); put(c); while(!(UCSR0A & _BV(TXC0))); PORTB &= ~1; } for(;;); }")
    assert got[0] == "abc" and got[3]["pins"]["PB0"]["level"] == 0, got[:3]
    assert _run_code("seven", "int main(void){ UBRR0L = 16; UCSR0A = 2; UCSR0C = 0x24; UCSR0B = 8; put(0xC1); for(;;); }")[0] == "A"
    w = fwsim.Worker(
        "atmega328p", _code("keep", "int main(void){ UBRR0L = 16; UCSR0A = 2; UCSR0B = 0x18; _delay_ms(5); UCSR0A |= _BV(TXC0);"
                            " UCSR0B |= _BV(TXCIE0); UCSR0B &= ~_BV(TXCIE0); if (UCSR0A & _BV(RXC0)) put(UDR0); else put('-'); for(;;); }"),
        osc_hz=16e6, ckdiv8=False, avcc=5.0, aref=None, pins=["PB0"], pulls={})
    try:
        w.run(0.001)
        w.call({"op": "uart", "name": "usart0", "bytes": [ord("k")]})
        assert w.run(0.02)["uart"]["usart0"] == [ord("k")]
    finally:
        w.close()


def test_adc_references_and_differential_inputs():
    """Each reference and gain against volts x 1024 / reference.
    Catches: a reference's volts or a gain wrong, AREF not used, the ATtiny85's REFS2..0 decoded wrong."""
    body = ("int main(void){ ADCSRA = 0x87; ADMUX = %s; %s ADCSRA |= 64; while (ADCSRA & 64); ADCSRA |= 64; while (ADCSRA & 64);"
            " GPIOR0 = ADCL; GPIOR1 = ADCH; for(;;); }")
    for name, mux, volts, load, want in (("r0", "0", {"PC0": 1.0}, {"aref": 2.5}, 1.0 / 2.5), ("r1", "0x40", {"PC0": 1.0}, {}, 1.0 / 5),
                                         ("r2", "0xC0", {"PC0": 0.5}, {}, 0.5 / 1.1), ("r3", "0x4E", {}, {}, 1.1 / 5)):
        regs = _run_code(name, body % (mux, ""), volts=volts, load=load)[4]
        assert regs[0x3E] | regs[0x4A] << 8 == int(want * 1024), (name, regs[0x3E] | regs[0x4A] << 8, want * 1024)
    for name, mux, volts, load, want in (("t0", "0x03", {"PB3": 1.0}, {}, 1.0 / 5), ("t1", "0x43", {"PB3": 1.0}, {"aref": 2.0}, 1.0 / 2),
                                         ("t2", "0x53", {"PB3": 1.0}, {"aref": 2.0}, 1.0 / 2), ("t3", "0x83", {"PB3": 0.5}, {}, 0.5 / 1.1),
                                         ("t4", "0x93", {"PB3": 1.0}, {}, 1.0 / 2.56), ("t5", "0x06", {"PB4": 3.0, "PB3": 1.0}, {}, 2.0 / 5),
                                         ("t6", "0x07", {"PB4": 1.1, "PB3": 1.0}, {}, 20 * 0.1 / 5)):
        regs = _run_code(name, body % (mux, ""), mcu="attiny85", volts=volts, load=load, pins=["PB0"])[4]
        got = regs[0x31] | regs[0x32] << 8
        assert abs(got - want * 1024) < 1.01, (name, got, want * 1024)


def test_each_compare_output_is_the_pin_the_datasheet_names():
    """One COMnx bit at a time: OC0A is PD6, OC0B PD5, OC1A PB1, OC1B PB2, OC2A PB3, OC2B PD3 (ATmega328P, pin configurations), and
    only that pin belongs to a timer. Catches: two outputs of a timer swapped, a pin taken by the neighbour's bits."""
    pins = ("PB1", "PB2", "PB3", "PD3", "PD5", "PD6")
    for bit, reg, pin, name in (("COM0A1", "TCCR0A", "PD6", "timer0 A"), ("COM0B1", "TCCR0A", "PD5", "timer0 B"),
                                ("COM1A1", "TCCR1A", "PB1", "timer1 A"), ("COM1B1", "TCCR1A", "PB2", "timer1 B"),
                                ("COM2A1", "TCCR2A", "PB3", "timer2 A"), ("COM2B1", "TCCR2A", "PD3", "timer2 B")):
        s = _run_code(f"oc{bit}", f"int main(void){{ DDRB = DDRD = 255; {reg} = _BV({bit}); for(;;); }}", pins=pins, seconds=1e-3)[3]
        assert {p: q["af"] for p, q in s["pins"].items() if q.get("af")} == {pin: name}, (bit, s["pins"])


def test_every_sleep_mode_is_told_from_the_others():
    """SM2..0 of the ATmega328P (table 14-2) and SM1..0 of the ATtiny85 (table 7-2), asleep with the interrupts off.
    Catches: a mode read from too few bits (standby taken for power-down), SE taken along, the bits of the other chip."""
    body = "int main(void){ SMCR = %s | _BV(SE); __asm__ __volatile__(\"sleep\"); GPIOR0 = 1; for(;;); }"
    for mode, bits in ((0, "0"), (1, "_BV(SM0)"), (2, "_BV(SM1)"), (3, "_BV(SM1)|_BV(SM0)"), (6, "_BV(SM2)|_BV(SM1)"), (7, "_BV(SM2)|_BV(SM1)|_BV(SM0)")):
        s = _run_code(f"sm{mode}", body % f"({bits})", seconds=1e-3)[3]
        assert s.get("asleep") == mode, (mode, s.get("asleep"))
    for mode, bits in ((0, "0"), (1, "_BV(SM0)"), (2, "_BV(SM1)")):
        s = _run_code(f"tsm{mode}", body.replace("SMCR", "MCUCR") % f"({bits})", seconds=1e-3, mcu="attiny85", hz=8_000_000)[3]
        assert s.get("asleep") == mode, (mode, s.get("asleep"))
    s = _run_code("awake", (body % "0").replace(" | _BV(SE)", ""), seconds=1e-3)
    assert "asleep" not in s[3] and s[4][0x3E] == 1, "SLEEP without SE does nothing"


def test_attiny85_timer_outputs():
    """Timer 1's inverted (COM 3) and complementary (COM 1) outputs, the PLL's low-speed 32 MHz, timer 0's B output.
    Catches: an output not inverted, /OC1B missing, LSM ignored, OCR0B taken for OCR0A."""
    pll = "PLLCSR = _BV(PLLE)%s; _delay_us(200); PLLCSR |= _BV(PCKE); GTCCR = _BV(PWM1B) | %s; OCR1C = 249; OCR1B = 50; TCCR1 = 1; DDRB = 0x1A; for(;;);"
    for name, code, pin, hz, duty in (
            ("inv", pll % ("", "_BV(COM1B1)|_BV(COM1B0)"), "PB4", 64e6 / 250, 200 / 250),
            ("cmp", pll % ("", "_BV(COM1B0)"), "PB3", 64e6 / 250, 200 / 250),
            ("lsm", pll % ("|_BV(LSM)", "_BV(COM1B1)"), "PB4", 32e6 / 250, 50 / 250),
            ("t0b", "OCR0A = 200; OCR0B = 63; TCCR0A = _BV(COM0B1) | 3; TCCR0B = 2; DDRB = 2; for(;;);", "PB1", 8e6 / 8 / 256, 64 / 256)):
        s = _run_code(name, "int main(void){ " + code + " }", mcu="attiny85", hz=8_000_000, pins=["PB1", "PB3", "PB4"])[3]["pins"][pin]
        assert abs(s["hz"] / hz - 1) < 2e-3 and abs(s["duty"] - duty) < 0.005, (name, s, hz, duty)


def test_attiny85_timer0_interrupts_reach_their_own_vectors():
    """The datasheet's vectors 10 and 11 (compare A, B) and 5 (overflow), each counted by avr-libc's name for it.
    Catches: an interrupt sent to its neighbour's vector."""
    regs = _run_code("vec", "ISR(TIMER0_COMPA_vect){ GPIOR0++; }\nISR(TIMER0_COMPB_vect){ GPIOR1 += 2; }\nISR(TIMER0_OVF_vect){ GPIOR2 += 3; }\n"
                     "int main(void){ OCR0A = 50; OCR0B = 100; TIMSK = _BV(OCIE0A)|_BV(OCIE0B)|_BV(TOIE0); TCCR0B = 3; sei(); for(;;); }",
                     seconds=0.0205, mcu="attiny85", hz=8_000_000)[4]
    assert regs[0x31:0x34] == [10, 20, 30], regs[0x31:0x34]          # 20.5 ms / (256 * 64 / 8 MHz) = 10.01


def test_a_simulator_that_stops_answering_is_given_up():
    """The worker process is stopped by the system in mid-run: the call ends with an error in its time limit.
    Catches: a bench that waits for ever on a dead simulator."""
    import signal
    if not hasattr(signal, "SIGSTOP"):
        raise unittest.SkipTest("no SIGSTOP here")
    w = fwsim.Worker("atmega328p", _code("plain", "int main(void){ for(;;); }"), osc_hz=16e6, ckdiv8=False, avcc=5.0, aref=None,
                     pins=[], pulls={})
    got = []

    def ask():
        try:
            w.call({"op": "read", "addr": 0x3E, "n": 1}, 2.0)
        except fwsim.SimError as e:
            got.append(str(e))
    try:
        w._p.send_signal(signal.SIGSTOP)
        t = threading.Thread(target=ask, daemon=True)
        t.start()
        t.join(20)
        assert got, "still waiting after 20 s"
    finally:
        w._p.kill()
        w.close()


def test_what_is_missing_is_said_when_the_firmware_uses_it():
    """One line of C for each gap, and none of these notes for a program that uses nothing.
    Catches: a note lost, or one that comes without cause."""
    for i, (code, word) in enumerate((
            ("ACSR = 0;", "comparator"), ("OSCCAL = 90;", "OSCCAL"), ("TIMSK1 = _BV(ICIE1);", "capture"), ("ASSR = _BV(AS2);", "AS2"),
            ("TWCR = _BV(TWEN);", "I2C"), ("SPCR = _BV(SPE)|_BV(MSTR);", "SPI"), ("UCSR0C = 0xC0;", "UMSEL"), ("PRR = 0x20;", "PRR"),
            ("GTCCR = 1;", "GTCCR"), ("ADCSRB = 4; ADCSRA = 0xA0;", "ADTS"), ("ADMUX = 0xC8; ADCSRA = 0xC7;", "temperature"),
            ("ADMUX = 0; ADCSRA = 0xC7;", "AREF"), ("UBRR0L = 45; UCSR0B = 8; UDR0 = 1;", "baud"),
            ("UBRR0L = 16; UCSR0A = 2; UCSR0B = 12; UDR0 = 1;", "9-bit"),
            ("DDRB = 1; for (unsigned i = 0; i < 60000; i++) PINB = 1;", "more pin changes"))):
        notes = _run_code(f"gap{i}", "int main(void){ %s for(;;) _delay_ms(1); }" % code, seconds=0.05)[1]
        assert any(word in n for n in notes), (code, word, notes)
    clean = _run_code("nogap", "int main(void){ sei(); for(;;) _delay_ms(1); }")
    assert clean[1] == [] and clean[2] == [], clean[:3]


def test_eeprom_writes_take_the_same_time_at_any_clock_and_start_with_the_elfs_contents():
    """3.4 ms at 16 MHz and at 1 MHz, and an .eeprom section read back.
    Catches: a write timed in cycles (58 ms at 1 MHz), the section dropped."""
    code = ("uint8_t EEMEM first = 0x5A;\nint main(void){ GPIOR0 = eeprom_read_byte(&first); DDRB = 1; PORTB = 1; eeprom_write_byte((void*)9, 1);"
            " eeprom_busy_wait(); PORTB = 0; for(;;); }")
    for hz in (16_000_000, 1_000_000):
        w = fwsim.Worker("atmega328p", _code(f"ee{hz}", code, hz=hz), osc_hz=hz, ckdiv8=False, avcc=5.0, aref=None, pins=["PB0"], pulls={})
        try:
            t = {v: at for _, at, v in w.run(0.02)["edges"]}
            assert w.call({"op": "read", "addr": 0x3E, "n": 1})["bytes"] == [0x5A]
        finally:
            w.close()
        assert abs(t[0] - t[1] - 0.0034) < 3e-4, (hz, t)


def test_firmware_gone_wrong_is_an_error_and_wrong_firmware_is_refused():
    """A jump into empty flash and a watchdog loop are errors; an ELF for another AVR isn't run; text in UTF-8 comes
    through in one piece; a register is read as the CPU would.
    Catches: a crash told only among the notes, an ATmega2560's program run on an ATmega328P."""
    out = F.run_firmware(_board(), _code("crash", "int main(void){ ((void(*)(void))0x3000)(); }"), seconds=0.02, out_dir=str(_DIR / "run"))
    assert len(out["errors"]) == 1 and "0x6000" in out["errors"][0], out["errors"]
    out = F.run_firmware(_board(), _code("dog", "#include <avr/wdt.h>\nint main(void){ wdt_enable(WDTO_15MS); for(;;); }"),
                         seconds=0.1, out_dir=str(_DIR / "run"))
    assert len(out["errors"]) == 1 and "watchdog" in out["errors"][0], out["errors"]
    for name, mcu in (("other", "atmega2560"), ("tiny", "attiny85")):
        try:
            fwsim.Worker("atmega328p", _code(f"x{name}", "int main(void){ for(;;); }", mcu=mcu), osc_hz=16e6, ckdiv8=False, avcc=5,
                         aref=None, pins=[], pulls={}).close()
        except ValueError as e:
            assert mcu in str(e), e
        else:
            raise AssertionError(f"{mcu} firmware was loaded into an ATmega328P")
    text = F.run_firmware(_board(), _code("utf", "int main(void){ UBRR0L = 16; UCSR0A = 2; UCSR0B = 8; for(;;){ put(0xC2); put(0xB0); } }"),
                          seconds=0.1, out_dir=str(_DIR / "run"))["uart"]["usart0"]
    assert set(text) == {"\u00b0"} and len(text) > 500, text[:40]


def _header_board() -> str:
    """PC0 on a header with nothing on it, and a supply net that doesn't say its volts."""
    def build():
        sch = create_project(str(_DIR / "hdr"), "hdr")["schematic"]
        _place(sch, "MCU_Microchip_ATmega:ATmega328P-A", 120, 100, "U1", "ATmega328P-AU", {
            "4": "SUPPLY", "6": "SUPPLY", "18": "SUPPLY", "3": "GND", "5": "GND", "21": "GND", "23": "ENC", "17": "LED"})
        _place(sch, "Connector_Generic:Conn_01x02", 200, 40, "J2", "encoder", {"1": "ENC", "2": "GND"})
        _place(sch, "Device:R", 60, 40, "R1", "1k", {"1": "LED", "2": "LEDC"})
        _place(sch, "Device:LED", 80, 40, "D1", "red LED", {"1": "LEDC", "2": "SUPPLY"})
        return sch
    return _once("header", build)


def test_an_analog_pin_used_as_a_digital_input():
    """A pulled-up PC0 with nothing on it reads 1, held low it reads 0, and given volts it keeps its last level between
    the thresholds. The LED is lit by a low level, so a PWM's duty is the other way round; what the firmware uses
    while the bench runs is in its state.
    Catches: a pin held at the middle of the supply taken for a low input, the notes left out of the bench's answer."""
    elf = _code("dig", "int main(void){ PORTC = 1; DDRB = 0x20; DDRD = 0x40; OCR0A = 63; TCCR0A = 0x83; TCCR0B = 3; _delay_ms(20);"
                " OSCCAL = 90; for(;;) { if (PINC & 1) PORTB |= 0x20; else PORTB &= ~0x20; } }", hz=1_000_000)
    b = B.make_bench(_header_board(), elf)
    try:
        assert b.plan["vcc"] == 5.0 and any("SUPPLY" in n for n in b.plan["not_simulated"]), b.plan["not_simulated"]
        assert b.run(0.01)["noticed"] == []
        s = b.run(0.05)
        assert s["pins"]["PC0"]["level"] == 1 and s["leds"]["D1"]["on"] is False, s["pins"]["PC0"]
        assert any("OSCCAL" in n for n in s["noticed"]), s["noticed"]
        for value, level in (("low", 0), ("auto", 1), (0.5, 0), (2.5, 0), (4.0, 1), (2.5, 1)):
            b.set("ENC", value)
            s = b.run(0.01)
            assert s["pins"]["PC0"]["level"] == level and s["leds"]["D1"]["on"] is (level == 0), (value, s["pins"]["PC0"])
    finally:
        b.close()
    dim = _code("dim", "int main(void){ DDRB = 0x20; for(;;) { PORTB &= ~0x20; _delay_us(100); PORTB |= 0x20; _delay_us(300); } }", hz=1_000_000)
    b = B.make_bench(_header_board(), dim)
    try:
        led = b.run(0.05)["leds"]["D1"]
        assert led["on"] is True and abs(led["duty"] - 0.25) < 0.03, led
    finally:
        b.close()


def test_a_board_fed_through_a_regulator_from_a_header():
    """9 V would come in on a header: the 5 V regulator makes the rail, the ADC reads the pot against it, and a button
    with only the chip's pull-up reads 1. With the supply at 4 V the ADC, which measures against it, reads the same.
    Catches: a board whose supply isn't USB run at 0 V without a word, the chip's pull-ups missing from the circuit,
    the ADC's reference not following the supply."""
    try:
        from kicad_mcp.sim.cosim_spice import ngspice_lib
        ngspice_lib()
    except (FileNotFoundError, OSError) as e:
        raise unittest.SkipTest(f"ngspice: {e}") from None

    def build():
        sch = create_project(str(_DIR / "reg"), "reg")["schematic"]
        _place(sch, "MCU_Microchip_ATmega:ATmega328P-A", 120, 100, "U1", "ATmega328P-AU", {
            "4": "+5V", "6": "+5V", "18": "+5V", "3": "GND", "5": "GND", "21": "GND", "23": "POT", "32": "BTN"})
        _place(sch, "Regulator_Linear:AMS1117-5.0", 150, 30, "U2", "AMS1117-5.0", {"1": "GND", "2": "+5V", "3": "VIN"})
        _place(sch, "Connector_Generic:Conn_01x02", 200, 30, "J5", "DC in", {"1": "VIN", "2": "GND"})
        _place(sch, "Switch:SW_Push", 200, 60, "SW1", "B", {"1": "BTN", "2": "GND"})
        _place(sch, "Device:R_Potentiometer", 200, 110, "RV1", "10k", {"1": "+5V", "2": "POT", "3": "GND"})
        return sch
    elf = _code("reg", "int main(void){ PORTD = 4; ADMUX = 0x40; ADCSRA = 0x87; for(;;){ ADCSRA |= 64; while (ADCSRA & 64);"
                " GPIOR0 = ADCL; GPIOR1 = ADCH; GPIOR2 = PIND & 4; } }")
    with C.Cosim(_once("reg_board", build), elf, warm_up_s=0.01) as c:
        c.stick("POT", 0.7)

        def read():
            lo, hi, btn = c.bench.peek(0x3E)[0], c.bench.peek(0x4A)[0], c.bench.peek(0x4B)[0]
            return lo | hi << 8, btn
        c.run(0.02)
        first, rail = read(), c.rail("+5V")["last"]
        assert abs(rail - 5.0) < 0.05 and abs(first[0] - 0.7 * 1024) < 10 and first[1] == 4, (rail, first)
        c.supply(4.0)
        c.run(0.02)
        second, rail = read(), c.rail("+5V")["last"]
        assert 3.0 < rail < 4.0 and abs(second[0] - first[0]) <= 2, (rail, first, second)


def _regulators(name: str, *regs, rail: str = "+5V") -> str:
    """The MCU on `rail`, a header with VIN and that rail, and regulators (ref, volts, input, output)."""
    def build():
        sch = create_project(str(_DIR / name), name)["schematic"]
        _place(sch, "MCU_Microchip_ATmega:ATmega328P-A", 120, 100, "U1", "ATmega328P-AU", {
            "4": rail, "6": rail, "18": rail, "3": "GND", "5": "GND", "21": "GND"})
        _place(sch, "Connector_Generic:Conn_01x03", 200, 30, "J5", "power", {"1": "VIN", "2": "GND", "3": rail})
        for i, (ref, volts, vi, vo) in enumerate(regs):
            _place(sch, f"Regulator_Linear:AMS1117-{volts}", 150, 30 + 30 * i, ref, f"AMS1117-{volts}", {"1": "GND", "2": vo, "3": vi})
        return sch
    return _once(name, build)


def test_every_board_gets_its_supply_where_its_power_comes_in():
    """The MCU's rail straight from a header beside a regulator for something else; two regulators on one input, which
    then needs the higher one's 6.7 V; a rail whose name gives no volts, from a 1.8 V regulator; and a rail nothing
    supplies, which is an error.
    Catches: the source given to the other regulator only (the rail floats at -92 V), the last regulator's input volts
    taken for a shared input, a dead rail without a word, a good 1.8 V rail called dead against the chip's usual 5 V."""
    try:
        from kicad_mcp.sim.cosim_spice import ngspice_lib
        ngspice_lib()
    except (FileNotFoundError, OSError) as e:
        raise unittest.SkipTest(f"ngspice: {e}") from None
    elf = _code("idle", "int main(void){ for(;;); }")
    for name, regs, want in (("beside", [("U3", "3.3", "VIN", "+3V3")], {"+5V": 5.0, "VIN": 5.0}),
                             ("shared", [("U2", "5.0", "VIN", "+5V"), ("U3", "3.3", "VIN", "+3V3")], {"+5V": 5.0, "VIN": 6.7}),
                             ("chain", [("U2", "5.0", "VIN", "+5V"), ("U3", "3.3", "+5V", "+3V3")], {"+5V": 5.0, "VIN": 6.7})):
        with C.Cosim(_regulators(name, *regs), elf, warm_up_s=0.01) as c:
            feeds = c.board._feeds(5.0)
            c.run(0.003)
            assert abs(c.rail("+5V")["last"] - 5.0) < 0.03 and c.bench.errors == [], (name, c.rail("+5V"), c.bench.errors)
            assert {n: feeds[n] for n in feeds} == {n: v for n, v in want.items() if name == "beside" or n == "VIN"}, (name, feeds)
    with C.Cosim(_regulators("low", ("U2", "1.8", "VIN", "VCC"), rail="VCC"), elf, warm_up_s=0.01) as c:
        c.run(0.003)
        assert abs(c.rail("VCC")["last"] - 1.8) < 0.03 and c.bench.errors == [], (c.rail("VCC"), c.bench.errors)
    with C.Cosim(_regulators("named", rail="+1V8"), elf, warm_up_s=0.01) as c:
        assert c.board.nominal(None) == c.board.nominal(5.0) == 1.8     # None: a Renode board's plan has no volts
        assert c.board._feeds(None) == {"+1V8": 1.8}
    was = C.Board._feeds
    C.Board._feeds = lambda self, vcc: {"VIN": 5.0}
    try:
        with C.Cosim(_regulators("beside", ("U3", "3.3", "VIN", "+3V3")), elf, warm_up_s=0.01) as c:
            c.run(0.003)
            assert any("+5V" in e and "supplies" in e for e in c.bench.errors), c.bench.errors
    finally:
        C.Board._feeds = was


def test_looking_at_the_uarts_data_register_leaves_the_byte_to_the_firmware():
    """Catches: a memory read from the bench that runs the register's own side effect."""
    w = fwsim.Worker("atmega328p", _code("late", "int main(void){ UBRR0L = 16; UCSR0A = 2; UCSR0B = 0x18; _delay_ms(8);"
                                         " put(UCSR0A & _BV(RXC0) ? UDR0 : '-'); for(;;); }"),
                     osc_hz=16e6, ckdiv8=False, avcc=5.0, aref=None, pins=["PB0"], pulls={})
    try:
        w.run(0.001)
        w.call({"op": "uart", "name": "usart0", "bytes": [ord("A")]})
        w.run(0.003)
        assert w.call({"op": "read", "addr": 0xC6, "n": 1})["bytes"] == [ord("A")]
        assert w.run(0.01)["uart"]["usart0"] == [ord("A")]
    finally:
        w.close()


# ----------------------------------------------------------------------------- the board
def test_run_firmware_on_an_avr_board():
    """The same call and result keys as on Renode; the clock comes from the crystal; SW1 has only the chip's own
    pull-up and SW2 only the board's pull-down; the reset button is not offered as an input.
    Catches: an AVR refused or sent to Renode, pulls left out, volts misscaled, LED times off."""
    out = F.run_firmware(_board(), _elf("avr_loop", "atmega328p", 16_000_000), seconds=0.5, out_dir=str(_DIR / "run"),
                         inputs=[{"at": 0.05, "adc": "PC0", "volts": 3.2}, {"at": 0.1, "press": "SW1"},
                                 {"at": 0.2, "release": "SW1"}, {"at": 0.3, "press": "SW2"},
                                 {"at": 0.4, "uart": "usart0", "text": "k"}])
    assert out["errors"] == [], out
    last = [LINE.findall(e["uart"].get("usart0", ""))[-1] for e in out["inputs"]]
    assert [x[2:] for x in last] == [("0", "0"), ("1", "0"), ("0", "0"), ("0", "1"), ("0", "1")], last
    assert int(last[0][0]) == int(3.2 * 1024 / 5), last
    assert "got k" in out["inputs"][-1]["uart"]["usart0"] and out["inputs"][-1]["into"] == "usart0", out["inputs"][-1]
    on, off = [e for e in out["leds"] if e["led"] == "D1"]
    assert on["on"] and not off["on"] and 0 < on["t"] - 0.1 < 0.02 and 0 < off["t"] - 0.2 < 0.02, out["leds"]
    assert any("16 MHz" in m and "crystal" in m for m in out["not_modelled"]), out["not_modelled"]
    try:
        F.run_firmware(_board(), _elf("avr_loop", "atmega328p", 16_000_000), seconds=0.1, out_dir=str(_DIR / "run"),
                       inputs=[{"at": 0, "press": "SW3"}])
    except ValueError as e:
        assert "SW3" in str(e)
    else:
        raise AssertionError("the reset button was taken as an input")


def test_bench_on_an_avr_board():
    """The bench's controls and state on an AVR: buttons, volts, PWM measured on the pins, the motor's drive,
    a variable written by its symbol, restart.
    Catches: a write through the ELF's 0x800000 address missing RAM, duty 100 % or 0 % shown as none."""
    elf = _elf("avr_loop", "atmega328p", 16_000_000)
    b = B.make_bench(_board(), elf)
    try:
        assert {x["id"] for x in b.plan["buttons"]} == {"SW1", "SW2"}, b.plan["buttons"]
        assert {a["net"] for a in b.plan["analog"]} >= {"POT", "RC"}, b.plan["analog"]
        b.set("POT", 1.0)
        b.run(0.01)                     # past the C start-up, which clears the variable
        b.write_memory(C.elf_symbols(elf)["remote"][0], bytes([102]))
        s = b.run(0.1)
        ocr = int(1.0 * 1024 / 5) >> 2
        assert abs(s["pins"]["PD6"]["duty"] - (ocr + 1) / 256) < 1e-3 and abs(s["pins"]["PD6"]["hz"] - 976.5625) < 1, s["pins"]["PD6"]
        assert abs(s["pins"]["PB1"]["hz"] - 16e6 / 64 / 510) < 0.5, s["pins"]["PB1"]
        assert abs(s["loads"]["M1"]["drive"] - 102 / 255) < 1e-3, s["loads"]
        b.write_memory(C.elf_symbols(elf)["remote"][0], bytes([255]))
        assert b.run(0.1)["loads"]["M1"]["drive"] == 1.0
        b.press("SW1")
        assert b.run(0.05)["leds"]["D1"]["on"] is True
        b.restart()
        s = b.run(0.05)
        assert s["leds"]["D1"]["on"] is True and s["loads"]["M1"]["drive"] == 0.0 and s["t"] < 0.06, s
        try:
            b.set_mips(20)
        except ValueError as e:
            assert "clock" in str(e)
        else:
            raise AssertionError("mips was accepted where it does nothing")
    finally:
        b.close()


def _rc(duty: float, volts: float, tau: float, period: float) -> tuple:
    """(min, max) of the voltage on an RC filter's capacitor under a PWM, once it has settled."""
    a, b = math.exp(-duty * period / tau), math.exp(-(1 - duty) * period / tau)
    top = volts * (1 - a) / (1 - a * b)
    return top * b, top


def test_pwm_through_a_real_rc_filter_and_back():
    """The firmware's PWM drives R3 / C1 in ngspice, whose voltage the firmware's ADC reads back: the capacitor's
    average, lowest and highest voltage against the exact solution for a PWM into an RC, and the firmware's own
    reading against that average. The pot turns through a real divider.
    Catches: time running at different speeds on the two sides, a waveform started afresh at each slice, the
    wrong duty or frequency, volts not reaching the ADC."""
    try:
        C.Stepper
        from kicad_mcp.sim.cosim_spice import ngspice_lib
        ngspice_lib()
    except (FileNotFoundError, OSError) as e:
        raise unittest.SkipTest(f"ngspice: {e}") from None
    with C.Cosim(_board(), _elf("avr_loop", "atmega328p", 16_000_000), warm_up_s=0.01, slice_s=2e-4) as c:
        c.stick("POT", 0.7)
        c.run(0.03)
        t0 = c.t
        c.run(0.04)
        ocr = c.bench.peek(0x47)[0]             # OCR0A
        got = c.rail("RC", since=t0)
        assert abs(c.t - (c.bench.t - c.t_renode0)) < 1e-6, (c.t, c.bench.t - c.t_renode0)
        texts = LINE.findall(c.bench.uart_text["usart0"])
        assert not c.bench.errors, c.bench.errors
    duty = (ocr + 1) / 256
    vcc = 5.0
    lo, hi = _rc(duty, vcc, (10e3 + 25) * 100e-9, 256 * 64 / 16e6)
    assert abs(got["mean"] - duty * vcc) < 0.005, (got, duty * vcc)
    assert abs(got["min"] - lo) < 0.03 and abs(got["max"] - hi) < 0.03, (got, lo, hi)
    assert abs(int(texts[-1][1]) / 1024 * 5 - duty * vcc) < 0.03, (texts[-3:], duty * vcc)


# ----------------------------------------------------------------------------- setup and failures
def test_a_package_that_does_not_match_its_hash_is_not_installed():
    """Catches: the pinned hash not checked, or a half-installed folder left behind."""
    d = _DIR / "tools"
    d.mkdir(exist_ok=True)
    bad = _DIR / "bad.tgz"
    bad.write_bytes(b"not the package")
    old = os.environ.get(installed.TOOLS_ENV)
    os.environ[installed.TOOLS_ENV] = str(d)
    try:
        fwsim.fetch_package("avr8js", bad.as_uri())
    except fwsim.SimError as e:
        assert "hash" in str(e)
    else:
        raise AssertionError("a wrong download was installed")
    finally:
        os.environ.pop(installed.TOOLS_ENV) if old is None else os.environ.__setitem__(installed.TOOLS_ENV, old)
    assert list(d.iterdir()) == [], list(d.iterdir())
    assert len(base64.b64decode(fwsim.PACKAGES["avr8js"][1])) == hashlib.sha512().digest_size


def test_a_simulator_that_dies_is_reported_and_leaves_nothing_behind():
    """Killed in mid-run, the bench says so instead of hanging or going on with old values, and a restart works;
    ARM firmware on an AVR board is refused.
    Catches: a wait without end on a dead process, an orphan node process, the wrong ELF run as noise."""
    b = B.make_bench(_board(), _elf("avr_loop", "atmega328p", 16_000_000))
    try:
        p = b.backend.sim._p
        p.kill()
        try:
            b.run(0.01)
        except fwsim.SimError as e:
            assert "stopped" in str(e)
        else:
            raise AssertionError("a dead simulator went unnoticed")
        assert p.poll() is not None and b.backend.sim is None
        b.restart()
        assert b.run(0.01)["t"] > 0.009
        q = b.backend.sim._p
    finally:
        b.close()
    assert q.poll() is not None
    arm = _DIR / "arm.elf"
    data = bytearray(Path(_elf("avr_loop", "atmega328p", 16_000_000)).read_bytes())
    data[0x12] = 40                             # e_machine: EM_ARM
    arm.write_bytes(bytes(data))
    try:
        B.make_bench(_board(), str(arm)).close()
    except ValueError as e:
        assert "not AVR" in str(e)
    else:
        raise AssertionError("ARM firmware was loaded into an AVR")


def test_a_restart_takes_the_clock_of_the_new_programs_fuses(tmp_path):
    """Catches: a rebuilt program with other fuses run at the old one's clock, with the old line about it."""
    elf = tmp_path / "fw.elf"
    shutil.copy(_code("plain", "int main(void){ for(;;); }"), elf)
    b = B.make_bench(_board(), str(elf))
    try:
        assert b.plan["clock"] == {"osc_hz": 16e6, "ckdiv8": False}
        shutil.copy(_code("fuses", "FUSES = {.low = 0x62, .high = 0xD9, .extended = 0xFF};\nint main(void){ DDRB = 1; for(;;) PINB = 1; }"), elf)
        b.restart()
        assert b.plan["clock"] == {"osc_hz": 8e6, "ckdiv8": True} and [n for n in b.plan["not_simulated"] if n.startswith("Clock: 1 MHz") and "fuses" in n], b.plan["not_simulated"]
    finally:
        b.close()


# the AVR Instruction Set Manual (DS40002198): cycles on an AVRe core such as the ATmega328P's
CYCLES = {"nop": 1, "add r16,r17": 1, "adiw r30,1": 2, "mul r16,r17": 2, "fmulsu r16,r17": 2, "sbi 0x1e,3": 2, "cbi 0x1e,3": 2, "in r16,0x1e": 1, "out 0x1e,r16": 1,
          "sbic 0x1e,3\n nop": 2, "push r16\n pop r16": 4, "ld r16,X": 2, "ld r16,X+": 2, "ld r16,-X": 2, "st X,r16": 2, "ldd r16,Y+5": 2, "std Y+5,r16": 2, "lds r16,0x200": 2, "sts 0x200,r16": 2,
          "lpm r16,Z": 3, "rjmp 1f\n 1:": 2, "jmp 1f\n 1:": 3, "call 2f\n rjmp 1f\n 2: ret\n 1:": 4 + 4 + 2, "rcall 2f\n rjmp 1f\n 2: ret\n 1:": 3 + 4 + 2, "clz\n brne 1f\n 1:": 3, "sez\n brne 1f\n 1:": 2,
          "ldi r16,5\n sbrc r16,1\n jmp 0": 1 + 1 + 2}
# instruction: (r16, r17 before), flags of SREG after (H 20, S 10, V 8, N 4, Z 2, C 1), from the manual's formulas
FLAGS = {"add r16,r17": [(0x08, 0x08, 0x20), (0x01, 0x01, 0x00), (0x7f, 0x01, 0x2c), (0xff, 0x01, 0x23)],
         "sub r16,r17": [(0x10, 0x01, 0x20), (0x11, 0x01, 0x00), (0x80, 0x01, 0x38), (0x00, 0x01, 0x35)],
         "cpi r16,1": [(0x10, 0, 0x20), (0x11, 0, 0x00)], "neg r16": [(0x80, 0, 0x0d), (0x00, 0, 0x02), (0x01, 0, 0x35), (0x10, 0, 0x15)],
         "fmulsu r16,r17": [(0x40, 0x40, 0x00), (0x00, 0x40, 0x02), (0xc0, 0x40, 0x01)], "sbiw r24,1": [(0, 0, 0x00)], "seh\n sbiw r24,1": [(0, 0, 0x20)]}


def test_every_kind_of_instruction_takes_its_cycles_and_sets_its_flags():
    """Catches: CBI in one cycle (avr8js 0.21.1: a pin pulled low in a loop came 62 ns early each time), the half carry of bit 0, NEG of -128 without its
    overflow, FMULSU's zero flag the wrong way round, SBIW changing H."""
    flags = [(i, a, b, want) for i, rows in FLAGS.items() for a, b, want in rows]
    timed = "".join(f'asm volatile("ldi r26,0\\nldi r27,3\\nmovw r28,r26\\nmovw r30,r26\\nlds r24,0x84\\n{i}\\nlds r25,0x84\\nsub r25,r24\\nsts {0x120 + n},r25" ::: "r0","r1","r16","r17","r24","r25","r26","r27","r30","r31");'
                    .replace("\n", "\\n") for n, i in enumerate(CYCLES))
    flagged = "".join(f'asm volatile("ldi r16,{a}\\nldi r17,{b}\\nldi r24,9\\nldi r25,0\\nout 0x3f,r25\\n{i}\\nin r18,0x3f\\nsts {0x180 + n},r18" ::: "r0","r1","r16","r17","r18","r24","r25");'
                      .replace("\n", "\\n") for n, (i, a, b, _) in enumerate(flags))
    # the Y register is the compiler's frame pointer: saved around the lot
    body = f'int main(void) {{ cli(); TCCR1B = 1; asm volatile("push r28\\npush r29"); {timed} asm volatile("pop r29\\npop r28\\nclr r1"); {flagged} asm volatile("clr r1"); for (;;); }}'
    w = fwsim.Worker("atmega328p", _code("instructions", body), osc_hz=16e6, ckdiv8=False, avcc=5.0, aref=None, pulls={}, pins=["PB0"])
    try:
        w.run(0.001)
        took = w.call({"op": "read", "addr": 0x120, "n": len(CYCLES)})["bytes"]
        got = w.call({"op": "read", "addr": 0x180, "n": len(flags)})["bytes"]
    finally:
        w.close()
    assert {i: t - 2 for i, t in zip(CYCLES, took)} == CYCLES
    assert [(i, a, b, hex(g)) for (i, a, b, _), g in zip(flags, got)] == [(i, a, b, hex(w)) for i, a, b, w in flags]


def test_a_timer_whose_top_is_within_one_instruction_still_matches():
    """OCR1A = 0 in CTC mode matches at each count (ATmega328P datasheet 16.9.2), and grbl starts its stepper timer that way: its first interrupt sets the real
    period. Catches: avr8js's compare of the counts before and after, which are the same here: no interrupt ever came, and grbl never stepped."""
    body = """
volatile uint16_t n;
ISR(TIMER1_COMPA_vect) { OCR1A = 999; if (++n == 100) TIMSK1 = 0; PINB = 1; }
int main(void) { DDRB = 1; TCCR1B = 1 << WGM12; OCR1A = 0; TCNT1 = 0; TIMSK1 = 1 << OCIE1A; TCCR1B |= 1; sei(); for (;;); }"""
    text, notes, faults, s, regs = _run_code("top0", body, seconds=0.01)
    at = [t for p, t, v in s["edges"] if p == "PB0" and v is not None]
    gaps = [b - a for a, b in zip(at[3:], at[4:])]
    assert len(at) in (100, 101) and all(abs(g - 1000 / 16e6) < 1e-6 for g in gaps), (len(at), gaps[:5])
