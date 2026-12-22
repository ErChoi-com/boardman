"""AVR firmware on a board: run_firmware, the bench and the co-simulation with the ATmega328P and ATtiny85
running in avr8js (kicad_mcp/fwsim.py, data/fwsim/). Every expected value is the datasheet's formula worked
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
import unittest
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import bench as B
from kicad_mcp import cosim as C
from kicad_mcp import firmware as F
from kicad_mcp import fwsim
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project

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
    root = Path(os.environ.get("ARDUINO_AVR") or "/usr/share/arduino/hardware/arduino/avr")
    if not (root / "cores" / "arduino" / "Arduino.h").is_file():
        raise unittest.SkipTest("no Arduino AVR core: apt install arduino-core-avr, or set ARDUINO_AVR to it")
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
        from kicad_mcp.cosim_spice import ngspice_lib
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
    old = os.environ.get(fwsim.TOOLS_ENV)
    os.environ[fwsim.TOOLS_ENV] = str(d)
    try:
        fwsim.fetch_package("avr8js", bad.as_uri())
    except fwsim.SimError as e:
        assert "hash" in str(e)
    else:
        raise AssertionError("a wrong download was installed")
    finally:
        os.environ.pop(fwsim.TOOLS_ENV) if old is None else os.environ.__setitem__(fwsim.TOOLS_ENV, old)
    assert list(d.iterdir()) == [], list(d.iterdir())
    assert len(base64.b64decode(fwsim.PACKAGES["avr8js"][1])) == hashlib.sha512().digest_size


def test_a_simulator_that_dies_is_reported_and_leaves_nothing_behind():
    """Killed in mid-run, the bench says so instead of hanging or going on with old values, and a restart works;
    ARM firmware on an AVR board is refused.
    Catches: a wait without end on a dead process, an orphan node process, the wrong ELF run as noise."""
    b = B.make_bench(_board(), _elf("avr_loop", "atmega328p", 16_000_000))
    try:
        p = b._sim._p
        p.kill()
        try:
            b.run(0.01)
        except fwsim.SimError as e:
            assert "stopped" in str(e)
        else:
            raise AssertionError("a dead simulator went unnoticed")
        assert p.poll() is not None and b._sim is None
        b.restart()
        assert b.run(0.01)["t"] > 0.009
        q = b._sim._p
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
