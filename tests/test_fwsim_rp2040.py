"""RP2040 firmware on a board: run_firmware, the bench and the co-simulation with the chip running in rp2040js
(kicad_mcp/data/fwsim/rp2040.mjs). The firmware is built on the unmodified Pico SDK, and one of the SDK's own
example programs runs as it is. Expected values are worked out here from the clock, the volts and the registers.

Needs arm-none-eabi-gcc, CMake, Ninja, Node.js, PICO_SDK_PATH, and the packages of `python -m kicad_mcp.fwsim`;
skipped, saying so, without them. The example needs PICO_EXAMPLES_PATH, the co-simulation ngspice.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from fractions import Fraction
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import bench as B
from kicad_mcp.sim import cosim as C
from kicad_mcp.sim import firmware as F
from kicad_mcp.sim import fwsim
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

FW = Path(__file__).parent / "firmware"
_DIR = Path(tempfile.mkdtemp(prefix="boardman-rp2040-test-"))
_MADE: dict = {}
CLK = 125_000_000                       # clk_sys as the SDK sets it
LINE = re.compile(r"pot (\d+) rc (\d+) irqs (\d+) ticks (\d+) loop (\d+) gate (\d+) sw (\d)[\r\n]")


def lacks(why: str):
    """A tool or download that isn't here: a skip. But the Linux CI job installs them all, so there it is a failure."""
    assert not (os.environ.get("CI") and sys.platform == "linux"), why
    raise unittest.SkipTest(why)


def _once(key, make):
    if key not in _MADE:
        _MADE[key] = make()
    return _MADE[key]


def _build(name: str, files: dict) -> str:
    """The ELF of a CMake project made of these files, built on the Pico SDK."""
    def build():
        for tool in ("arm-none-eabi-gcc", "cmake", "ninja"):
            if not shutil.which(tool):
                lacks(f"{tool} is needed to build the test firmware")
        if not (Path(os.environ.get("PICO_SDK_PATH") or "/nowhere") / "pico_sdk_init.cmake").is_file():
            lacks("PICO_SDK_PATH doesn't name a Pico SDK")
        try:
            fwsim.node_exe()
            fwsim.find_package("rp2040js")
        except FileNotFoundError as e:
            lacks(str(e))
        d = _DIR / name
        d.mkdir()
        for to, src in files.items():
            (d / to).write_bytes(src.read_bytes() if isinstance(src, Path) else src.encode())
        for cmd in (["cmake", "-S", d, "-B", d / "b", "-G", "Ninja", "-DPICO_BOARD=pico", "-DPICO_NO_PICOTOOL=1"],
                    ["ninja", "-C", d / "b"]):
            r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=300)
            assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
        return str(d / "b" / "board.elf")
    return _once(name, build)


def _elf() -> str:
    return _build("board", {"CMakeLists.txt": FW / "rp2040_board.cmake", "rp2040_board.c": FW / "rp2040_board.c"})


def _place(sch, lib, x, y, ref, value, nets: dict):
    SC.add_symbol(sch, lib, x, y, ref=ref, value=value)
    for pin, net in nets.items():
        (SC.connect_power if net in ("GND", "+3V3") else SC.label_pin)(sch, f"{ref}.{pin}", net)


def _board(lib: str = "MCU_RaspberryPi:RP2040", value: str = "RP2040") -> str:
    """An RP2040, or a Pico, at 3.3 V: a pot on GPIO26, GPIO16 through 10k / 100n to GPIO27, an LED on GPIO25 (the
    bare chip only), SW1 from GPIO15 to ground with no resistor."""
    def build():
        name = re.sub(r"\W", "", value).lower()
        sch = create_project(str(_DIR / f"sch_{name}"), name)["schematic"]
        SC.add_symbol(sch, lib, 120, 100, ref="U1", value=value)
        nets = {"GPIO0": "TXD", "GPIO1": "RXD", "GPIO5": "GATE", "GPIO15": "BTN", "GPIO16": "PWM", "GPIO18": "PWMPC",
                "GPIO25": "LED", "GPIO26": "POT", "GPIO27": "RC", "XIN": "XIN", "XOUT": "XOUT", "VBUS": "VBUS", "VSYS": "VSYS"}
        for p in SC.get_symbol_pins(sch, "U1"):
            base = re.split(r"[/_]", p["name"])[0]
            if p["name"] in ("IOVDD", "ADC_AVDD", "USB_VDD", "VREG_VIN", "3V3"):
                SC.connect_power(sch, p["pin"], "+3V3")
            elif p["name"] in ("GND", "AGND", "TESTEN"):
                SC.connect_power(sch, p["pin"], "GND")
            elif p["name"] in ("DVDD", "VREG_VOUT"):
                SC.label_pin(sch, p["pin"], "DVDD")
            elif base in nets:
                SC.label_pin(sch, p["pin"], nets[base])
        if value == "RP2040":
            _place(sch, "Device:Crystal", 40, 40, "Y1", "12MHz", {"1": "XIN", "2": "XOUT"})
            _place(sch, "Device:R", 60, 40, "R1", "330", {"1": "LED", "2": "LEDA"})
            _place(sch, "Device:LED", 80, 40, "D1", "red LED", {"2": "LEDA", "1": "GND"})
        else:                           # something on the module's VBUS and VSYS
            _place(sch, "Device:R", 60, 40, "R4", "10k", {"1": "VBUS", "2": "GND"})
            _place(sch, "Device:R", 80, 40, "R5", "10k", {"1": "VSYS", "2": "GND"})
        _place(sch, "Switch:SW_Push", 220, 40, "SW1", "A", {"1": "BTN", "2": "GND"})
        _place(sch, "Device:R_Potentiometer", 220, 110, "RV1", "10k", {"1": "+3V3", "2": "POT", "3": "GND"})
        _place(sch, "Device:R", 60, 200, "R3", "10k", {"1": "PWM", "2": "RC"})
        _place(sch, "Device:C", 80, 200, "C1", "100n", {"1": "RC", "2": "GND"})
        _place(sch, "Connector_Generic:Conn_01x05", 40, 100, "J1", "header", {
            "1": "RXD", "2": "TXD", "3": "GND", "4": "GATE", "5": "PWMPC"})
        return sch
    return _once(value, build)


# ----------------------------------------------------------------------------- the chip alone
def test_the_chips_peripherals_as_the_sdk_drives_them():
    """Clock, pulls, an output read back, the ADC's codes, its 96-clock conversions at 48 MHz and its round robin,
    PWM both ways, PIO with a divider, a gated counter, edge interrupts, a 1 ms timer, the flash erased and
    programmed, a watchdog reset that keeps RAM and flash, and I2C with nobody there.
    Catches: anything of that left to rp2040js, which has the phase-correct PWM low for ever, PIO on wall time, no
    pulls, no flash writes, no counter gate and no watchdog reset; a fast pin's edges pushing the LED's out."""
    w = fwsim.Worker("rp2040", _elf(), avcc=3.3, aref=None, pulls={},
                     pins=[f"GPIO{i}" for i in (0, 5, 14, 15, 16, 18, 20, 25)])
    text, edges, notes = b"", [], []

    def go(seconds):
        nonlocal text
        s = w.run(seconds)
        text += bytes(s["uart"].get("uart0", []))
        edges.extend(s["edges"])
        notes.extend(s["notes"])
        return s
    try:
        w.call({"op": "set", "volts": {"GPIO26": 1.0, "GPIO27": 2.5}})
        while b"ready" not in text:
            assert go(0.005)["t"] < 0.5, text
        s = go(0.05)["pins"]
        for v in (0, 1, 0, 1):
            w.call({"op": "set", "pins": {"GPIO15": v}})
            go(0.001)
        w.call({"op": "set", "pins": {"GPIO5": 1}})
        go(0.004)
        w.call({"op": "set", "pins": {"GPIO5": 0}})
        go(0.03)
        w.call({"op": "uart", "name": "uart0", "bytes": [ord("q")]})
        go(0.03)
        w.call({"op": "uart", "name": "uart0", "bytes": [ord("W")]})
        go(0.06)
    finally:
        w.close()
    got = text.decode()
    a, b = int(1.0 / 3.3 * 4096), int(2.5 / 3.3 * 4096)
    for line in (f"boot 1 clk {CLK}", "flash 1 1 ff", "pull 1 0 out 1", f"rr {a} {b} {a} {b}", "i2c -1", "got q",
                 f"boot 2 clk {CLK}", "kept a5 0a"):
        assert line in got.split("\r\n"), (line, got)
    m = re.search(r"adc (\d+) (\d+) us (\d+)", got)
    assert (int(m[1]), int(m[2])) == (a, b) and 100 * 96 / 48 <= int(m[3]) < 100 * 96 / 48 * 1.15, m[0]
    rows = [[int(x) for x in r] for r in LINE.findall(got.split("boot 2")[0])]
    assert rows[-1][2] == 2 and abs(rows[-1][5] - 4000) <= 1, rows           # 4 ms of 1 MHz
    for pin, hz, duty in (("GPIO16", CLK / 5000, (a * 5000 // 4096) / 5000), ("GPIO18", CLK / 2.5 / 2000, 0.3),
                          ("GPIO20", CLK / 25 / 4, 0.5)):
        assert abs(s[pin]["hz"] / hz - 1) < 1e-6 and abs(s[pin]["duty"] - duty) < 1e-6, (pin, s[pin], hz, duty)
    led = [(t, v) for p, t, v in edges if p == "GPIO25" and v is not None][1:]
    ons = [b[0] - a[0] for a, b in zip(led, led[1:]) if a[1] == 1]
    assert len(ons) > 5 and all(abs(x - 0.005) < 2e-5 for x in ons), ons          # sleep_ms(5)
    start = [t for t, v in led if v == 1][:len(rows)]                             # each line's loop starts with the LED
    assert abs((rows[-1][3] - rows[0][3]) - (start[-1] - start[0]) * 1000) <= 1, (rows, start)      # the 1 ms timer
    assert any("I2C0" in n for n in notes) and any("watchdog" in n for n in notes) and len(notes) == 2, notes


def test_the_boot_rom_stand_in_gives_the_right_numbers():
    """The SDK's float and double functions, which run in the boot ROM, bit for bit against Python's IEEE arithmetic
    (rounded once to a float by struct); sine and the like within 2 units in the last place; then bit and memory
    functions, the flash's ID and a software reset.
    Catches: a table entry at the wrong place, a result rounded twice, a conversion rounding the wrong way."""
    cm = (FW / "rp2040_board.cmake").read_text(encoding="utf-8").replace("rp2040_board.c", "rom.c").replace(
        "hardware_flash)", "hardware_flash pico_unique_id)")
    w = fwsim.Worker("rp2040", _build("rom", {"CMakeLists.txt": cm, "rom.c": FW / "rp2040_rom.c"}), avcc=3.3, aref=None,
                     pulls={}, pins=["GPIO0"])
    text, faults = b"", []
    try:
        for _ in range(200):
            s = w.run(0.02)
            text += bytes(s["uart"].get("uart0", []))
            faults += s["faults"]
            if b"again" in text:
                break
    finally:
        w.close()
    lines = [x.split(" ") for x in text.decode().split("\r\n")]
    got = {}
    for x in lines:
        got.setdefault(x[0], []).append(x[1:])
    assert faults == [] and "again" in got, (faults, text[-300:])

    def flt(x):                                 # to the nearest float; what is too large is infinite, a denormal 0
        try:
            u = struct.pack(">f", x)
        except OverflowError:
            u = struct.pack(">f", math.copysign(math.inf, x))
        return (u if u[0] & 0x7F or u[1] & 0x80 else bytes([u[0] & 0x80, 0, 0, 0])).hex()

    def dbl(x):
        return struct.pack(">d", x).hex()

    def exact(q, bits):                         # a fraction to `bits` of mantissa, ties to even
        if q == 0:
            return 0.0
        e = 0
        while abs(q) >= 2 ** bits:
            q, e = q / 2, e + 1
        while abs(q) < 2 ** (bits - 1):
            q, e = q * 2, e - 1
        return math.ldexp(round(q), e)
    fs = [struct.unpack(">f", struct.pack(">f", x))[0] for x in (1, 3, -2.75, 0.1, 1e10, -7.3e-12, 16777217, 123.456)]
    ds = [1.0, 3.0, -2.75, 0.1, 1e100, -7.3e-120, 9007199254740993.0, 123.456]
    for vals, k, bits, enc in ((fs, "f", 24, flt), (ds, "d", 53, dbl)):
        for i, a in enumerate(vals):
            for j, b in enumerate(vals):
                A, B_ = Fraction(a), Fraction(b)
                for op, q in (("add", A + B_), ("sub", A - B_), ("mul", A * B_), ("div", A / B_)):
                    assert got[f"{i}{j}{k}{op}"] == [[enc(exact(q, bits))]], (k, a, op, b, got[f"{i}{j}{k}{op}"], enc(exact(q, bits)))
                assert int(got[f"{i}{j}cmp"][0]["fd".index(k)]) == (a < b) | (a <= b) << 1 | (a == b) << 2, (a, b)
    for name, v in (("i", -1234567891), ("u", 4000000001), ("l", -1234567890123456789), ("q", 0xFEDCBA9876543211)):
        assert got[f"{name}2f"] == [[flt(exact(Fraction(v), 24))]] and got[f"{name}2d"] == [[dbl(exact(Fraction(v), 53))]], name
    assert got["f2i"] == [["-1234", "1234", "-1234", "1234"]] and got["floor"] == [["-1235", "-98766"]], (got["f2i"], got["floor"])
    assert got["d2i"] == [["-98765", "98765", "-98765432100", "98765432100"]], got["d2i"]
    assert got["fix"] == [[str(-1234.75 * 16)[:-2], str(math.floor(-98765.4321 * 256)), str(2 ** 31 - 1)]], got["fix"]
    y, z = struct.unpack(">f", struct.pack(">f", 0.7))[0], 0.7
    assert got["fix2f"] == [[flt(-12345 / 64)]] and got["fix2d"] == [[dbl(-12345 / 64)]] and got["f2d"] == [[dbl(y)]]
    assert got["d2f"] == [[flt(z)]]
    assert got["edge"] == [[str(int(struct.unpack(">f", struct.pack(">f", 1.5e19))[0])), "1"]] and got["tiny"] == [["00000000"]], got["edge"]
    for name, f in (("sqrt", math.sqrt), ("sin", math.sin), ("cos", math.cos), ("tan", math.tan), ("exp", math.exp),
                    ("ln", math.log), ("atan2", lambda x: math.atan2(x, -1.0))):
        for k, x, enc in (("f", y, flt), ("d", z, dbl)):
            for (h,) in got[f"~{k}{name}"]:
                assert abs(int(h, 16) - int(enc(f(x)), 16)) <= 2, (k, name, h, enc(f(x)))
        assert len(got[f"~f{name}"]) == len(got[f"~d{name}"]) == (2 if name in ("sin", "cos") else 1)
    b = 0x00F01200
    assert got["bits"] == [["8", "9", str(bin(b).count("1")), f"{int(f'{b:032b}'[::-1], 2):08x}"]], got["bits"]
    m, total = bytearray(b"\xa5" * 33 + bytes(31)), 0
    m[3:24] = bytes(range(1, 22))
    for v in m:
        total = (total * 31 + v) & 0xFFFFFFFF
    assert got["mem"] == [[f"{total:08x}"]] and got["id"] == [["B0B1B2B3B4B5B6B7", "rom", "3"]], (got["mem"], got["id"])


def test_an_sdk_example_sends_serial_from_pio():
    """pio_uart_tx from pico-examples, unchanged: its characters decoded from the pin's edges at 115200 baud.
    Catches: PIO time not following the state machine's divider and delays, bits lost between steps."""
    ex = Path(os.environ.get("PICO_EXAMPLES_PATH") or "/nowhere") / "pio" / "uart_tx"
    if not ex.is_dir():
        lacks("PICO_EXAMPLES_PATH doesn't name pico-examples")
    # pioasm would have to be built for the host: this is uart_tx.pio assembled (pull side 1 [7]; set x, 7 side 0
    # [7]; out pins, 1; jmp x-- [6]) with the init function's c-sdk part taken from the file
    pio = (ex / "uart_tx.pio").read_text(encoding="utf-8")
    sdk = pio.split("% c-sdk {", 1)[1].rsplit("%}", 1)[0]
    head = ('#pragma once\n#include "hardware/pio.h"\nstatic const uint16_t uart_tx_program_instructions[] = '
            "{0x9fa0, 0xf727, 0x6001, 0x0642};\nstatic const struct pio_program uart_tx_program = {.instructions = "
            "uart_tx_program_instructions, .length = 4, .origin = -1};\n"
            "static inline pio_sm_config uart_tx_program_get_default_config(uint offset) {\n"
            "  pio_sm_config c = pio_get_default_sm_config();\n  sm_config_set_wrap(&c, offset, offset + 3);\n"
            "  sm_config_set_sideset(&c, 2, true, false);\n  return c;\n}\n")
    cm = (FW / "rp2040_board.cmake").read_text(encoding="utf-8").replace("rp2040_board.c", "uart_tx.c")
    elf = _build("uart_tx", {"CMakeLists.txt": cm, "uart_tx.c": ex / "uart_tx.c", "uart_tx.pio.h": head + sdk})
    w = fwsim.Worker("rp2040", elf, avcc=3.3, aref=None, pulls={}, pins=["GPIO0"])
    edges = []
    try:
        for _ in range(25):
            edges += w.run(0.001)["edges"]
    finally:
        w.close()
    line = [(t, v) for _, t, v in edges if v is not None]

    def level(t):
        return next((v for at, v in reversed(line) if at <= t), 1)
    heard, free = "", 0.0
    for t, v in line:
        if v == 0 and t >= free and t < 0.024:
            heard += chr(sum(level(t + (1.5 + k) / 115200) << k for k in range(8)))
            free = t + 9.5 / 115200
    assert heard == "Hello, world! (from PIO!)\r\n", repr(heard)


# ----------------------------------------------------------------------------- the board
def test_run_firmware_on_rp2040_boards():
    """The bare chip and the Pico module, with the same call and result keys as on Renode: SW1 has only the pull-up
    the firmware switches on; volts are read against 3.3 V.
    Catches: the Pico's GPIO26_ADC0 taken for no pin, a 5 V default supply, the pull lost."""
    for lib, value in (("MCU_RaspberryPi:RP2040", "RP2040"), ("MCU_Module:RaspberryPi_Pico", "RaspberryPi_Pico")):
        out = F.run_firmware(_board(lib, value), _elf(), seconds=0.22, out_dir=str(_DIR / "run"),
                             inputs=[{"at": 0.08, "adc": "GPIO26", "volts": 1.65}, {"at": 0.12, "press": "SW1"},
                                     {"at": 0.16, "release": "SW1"}, {"at": 0.19, "uart": "uart0", "text": "k"}])
        assert out["errors"] == [], out
        last = [LINE.findall(e["uart"].get("uart0", ""))[-1] for e in out["inputs"]]
        assert [x[6] for x in last] == ["0", "1", "0", "0"], (value, last)
        assert [x[0] for x in last] == ["2048"] * 4, (value, last)
        assert "got k" in out["inputs"][-1]["uart"]["uart0"], out["inputs"][-1]
        assert [e["on"] for e in out["leds"][:4]] == ([True, False, True, False] if value == "RP2040" else []), out["leds"]
        assert any("I2C0" in n for n in out["not_modelled"]), out["not_modelled"]


def test_only_the_rp2040_is_taken_for_one():
    """Catches: a Pico 2 (RP2350, another chip) run as an RP2040."""
    for part, chip in (("RP2040", "rp2040"), ("RaspberryPi_Pico", "rp2040"), ("RaspberryPi_Pico_W", "rp2040"),
                       ("RaspberryPi_Pico_Extensive", "rp2040"), ("RaspberryPi_Pico_2", None), ("RP2350A", None),
                       ("RaspberryPi_Pico2_W", None), ("PicoBlade", None)):
        assert fwsim.chip_for(part) == chip, (part, fwsim.chip_for(part))


def test_bench_restart_and_memory():
    """A variable written by its symbol sets the PWM, a restart starts from the flash as programmed at first.
    Catches: RAM addresses mangled as an AVR's are, a restart that keeps the last run's state."""
    b = B.make_bench(_board(), _elf())
    try:
        b.run(0.06)                     # past the flash test's 45 ms erase
        b.write_memory(C.elf_symbols(_elf())["remote"][0], (4000).to_bytes(4, "little"))
        s = b.run(0.05)
        assert abs(s["pins"]["GPIO16"]["duty"] - 0.8) < 1e-6, s["pins"]["GPIO16"]
        b.restart()
        assert b.run(0.02)["t"] < 0.021 and b.uart_text["uart0"].startswith("boot 1"), b.uart_text
    finally:
        b.close()


def test_pwm_through_a_real_rc_filter_and_back():
    """GPIO16's 25 kHz PWM, set from the pot, drives 10k / 100n in ngspice and the firmware averages the filter with its
    ADC: mean and ripple against the exact solution, and the firmware's reading against the mean.
    Catches: time running at different speeds on the two sides, a waveform started afresh at each slice."""
    try:
        from kicad_mcp.sim.cosim_spice import ngspice_lib
        ngspice_lib()
    except (FileNotFoundError, OSError) as e:
        raise unittest.SkipTest(f"ngspice: {e}") from None
    with C.Cosim(_board(), _elf(), warm_up_s=0.06, slice_s=1e-4) as c:
        c.stick("POT", 0.7)
        c.run(0.03)
        t0 = c.t
        c.run(0.03)
        got = c.rail("RC", since=t0)
        pot, rc = (int(x) for x in LINE.findall(c.bench.uart_text["uart0"])[-1][:2])
        assert abs(c.t - (c.bench.t - c.t_renode0)) < 1e-6 and not c.bench.errors, (c.t, c.bench.t, c.bench.errors)
        vdd = c.board.values["supply"]
    duty, tau, period = (pot * 5000 // 4096) / 5000, (10e3 + 40) * 100e-9, 5000 / CLK
    a, b = math.exp(-duty * period / tau), math.exp(-(1 - duty) * period / tau)
    hi = vdd * (1 - a) / (1 - a * b)
    assert vdd == 3.3 and abs(got["mean"] - duty * vdd) < 0.01, (got, duty * vdd, pot)
    assert abs((got["max"] - got["min"]) - hi * (1 - b)) < 0.004, (got, hi * b, hi)
    assert abs(rc / 4096 * vdd - duty * vdd) < 0.02, (rc, duty * vdd)


def test_a_pico_module_is_in_the_circuit_with_its_own_supplies():
    """The same board with a Pico: its 3V3 comes from the module (nothing else on the board makes it), the pot's volts
    reach the ADC, and its PWM reaches the filter. VBUS gives 5 V and VSYS a Schottky drop less; its ADC reference is
    3V3 through the module's 200 ohm.
    Catches: the module left out as an MCU without a supply pin, with an ADC that reads half scale for ever."""
    try:
        from kicad_mcp.sim.cosim_spice import ngspice_lib
        ngspice_lib()
    except (FileNotFoundError, OSError) as e:
        raise unittest.SkipTest(f"ngspice: {e}") from None
    with C.Cosim(_board("MCU_Module:RaspberryPi_Pico", "RaspberryPi_Pico"), _elf(), warm_up_s=0.06, slice_s=1e-4) as c:
        c.stick("POT", 0.3)
        c.run(0.03)
        t0 = c.t
        c.run(0.03)
        pot, rc = (int(x) for x in LINE.findall(c.bench.uart_text["uart0"])[-1][:2])
        mean, vbus, vsys = c.rail("RC", since=t0)["mean"], c.rail("VBUS")["last"], c.rail("VSYS")["last"]
        errors = c.bench.errors
    want = (0.3 + 0.01) / 1.02 * 4096                   # the track has 1 % more at each end that the wiper can't reach
    assert errors == [] and abs(pot - want) < 3 and abs(mean - pot / 4096 * 3.3) < 0.01, (errors, pot, mean)
    assert abs(rc - mean / 3.3 * 4096) < 25 and abs(vbus - 5) < 0.01 and 4.6 < vsys < 4.95, (rc, vbus, vsys)


def test_dma_moves_its_data_when_the_request_comes():
    """64 transfers at a 10 kHz PWM's wraps take 6.3 to 6.4 ms, at a 1 MHz pacing timer 64 us, 2000 words unpaced
    16 us at 125 MHz; 100 bytes to the serial port none of which is lost; four bytes arrive by DMA from the serial port; a channel without an end leaves the core running.
    Catches: rp2040js's own pacing (a wrap's request never dropped, the timers' fraction upside down, no time at all
    for unpaced ones, which then never let go), no request from a received byte."""
    text, faults, notes = "", [], []
    w = _dma_worker()
    try:
        def ask(c, more=b""):
            nonlocal text
            n = len(text)
            w.call({"op": "uart", "name": "uart0", "bytes": [ord(c)]})
            for i in range(12):
                s = w.run(0.002)
                if i == 1 and more:
                    w.call({"op": "uart", "name": "uart0", "bytes": list(more)})
                text += bytes(s["uart"].get("uart0", [])).decode()
                faults.extend(s["faults"])
                notes.extend(s["notes"])
            return text[n:].split()
        text += bytes(w.run(0.02)["uart"].get("uart0", [])).decode()
        got = {c: ask(c) for c in "wtme"}
        sent = ask("s")
        assert sent[0] == "".join(chr(48 + i % 75) for i in range(100)) and sent[1] == "s", sent
        assert abs(int(sent[2]) - 67 * 1e7 / 115200) < 100, sent            # 33 of them are still on their way
        paused = ask("p")
        assert paused[1] == "0" and 130 <= int(paused[2]) <= 137, paused   # 32 us of transfers, 100 us of pause
        assert ask("r", b"DMA!") == ["r", "DMA!"], text
        assert notes == [] and ask("i") == ["i", "1"], (notes, text)
        assert ask("d") == ["d", "on"] and len(faults) == 1 and "DMA channel 0" in faults[0] and "bus error" in faults[0], (text, faults)
    finally:
        w.close()
    assert 6300 <= int(got["w"][1]) <= 6402, got
    assert 63 <= int(got["t"][1]) <= 67 and got["t"][2] == "0", got
    assert 16 <= int(got["m"][1]) <= 18 and got["m"][2] == "0", got
    assert got["e"] == ["e", "1", "1"], got
    assert len(notes) == 1 and "DMA channel 0 waits for request 32" in notes[0], notes


def test_the_core_stops_where_the_chip_takes_a_hardfault():
    """A jump to where nothing is and one into RAM without code, a load from an odd address, an undefined instruction: one error saying what and where,
    within seconds, and nothing the firmware would have done after it. A write to address 0 is reported and changes nothing.
    Catches: garbage run on and on (a note for every word of it, until the worker's answer is too long to send)."""
    for c, said in (("x", "jumped to an address with no code, at 0x20050000"), ("y", "HardFault"), ("o", "at the odd address 0x2"), ("u", "no instruction"),
                    ("z", "wrote to the boot ROM")):
        w = _dma_worker()
        try:
            w.run(0.02)
            w.call({"op": "uart", "name": "uart0", "bytes": [ord(c)]})
            t0 = time.monotonic()
            runs = [w.run(0.05) for _ in range(3)]
            assert time.monotonic() - t0 < 30, c
        finally:
            w.close()
        text = b"".join(bytes(s["uart"].get("uart0", [])) for s in runs).decode()
        faults, notes = [f for s in runs for f in s["faults"]], [n for s in runs for n in s["notes"]]
        assert len(faults) == 1 and said in faults[0] and notes == [], (c, faults, notes)
        assert ("on" in text) == (c == "z"), (c, text)


def _dma_worker() -> fwsim.Worker:
    cm = (FW / "rp2040_board.cmake").read_text(encoding="utf-8").replace("rp2040_board.c", "rp2040_dma.c").replace(
        "hardware_flash)", "hardware_flash hardware_dma)")
    return fwsim.Worker("rp2040", _build("dma", {"CMakeLists.txt": cm, "rp2040_dma.c": FW / "rp2040_dma.c"}), avcc=3.3,
                        aref=None, pulls={}, pins=["GPIO0"])


def test_peripherals_against_calculated_values():
    """tests/firmware/rp2040_more.c, on the unmodified SDK. Serial: 40 bytes of 12 bits at 9600 baud take 50 ms, and 7 of
    them wait for room in the FIFO. PWM: centre-aligned, inverted, with a fractional divider; rising and falling edges
    counted; a new level at the next wrap; an interrupt a wrap. ADC: 0.706 V from the temperature sensor, 50 or 51
    samples in 5 ms at 10 kHz. PIO: a divider of 2.5, a stalled and a stopped machine. SPI: 100 bytes at 1 MHz. A
    48 MHz clk_sys. What isn't there (SPI parts, a USB host, the second core) is said.
    Catches: parity and stop bits left out of a byte's time, a FIFO of the wrong depth, a level that counts at once, the
    fraction of a divider dropped, a clock change that reaches only one side."""
    cm = (FW / "rp2040_board.cmake").read_text(encoding="utf-8").replace("rp2040_board.c", "rp2040_more.c").replace(
        "hardware_flash)", "hardware_flash hardware_spi pico_multicore)")
    w = fwsim.Worker("rp2040", _build("more", {"CMakeLists.txt": cm, "rp2040_more.c": FW / "rp2040_more.c"}), avcc=3.3,
                     aref=None, pulls={}, pins=[f"GPIO{i}" for i in (2, 3, 5, 7, 8, 10, 12, 14, 16, 17, 20, 21)])
    text, sent, notes, faults, pins = "", b"", [], [], {}

    def go(seconds):
        nonlocal text, sent
        s = w.run(seconds)
        text += bytes(s["uart"].get("uart0", [])).decode()
        sent += bytes(s["uart"].get("uart1", []))
        notes.extend(s["notes"])
        faults.extend(s["faults"])
        return s["pins"]
    try:
        for word in ("count\r\n", "spi ", "core1\r\n"):
            while word not in text:
                pins[word] = go(0.001)
                assert len(text) < 2000 and w.run(0)["t"] < 1.0, text
            if word == "count\r\n":
                w.call({"op": "uart", "name": "uart1", "bytes": list(b"hello")})
                for i in range(10):
                    for v in (1, 0):
                        w.call({"op": "set", "pins": {"GPIO5": v, "GPIO7": v if i < 9 else 1}})
                        go(0.0001)
        go(0.01)
    finally:
        w.close()
    got = {ln.split()[0]: ln.split()[1:] for ln in text.split("\r\n") if ln}
    assert got["pulls"] == ["0", "1", "keep", "1", "0"], got
    wait, all_ = (int(x) for x in got["uart"])
    byte = 12e6 / 9600
    assert abs(all_ - 40 * byte) < 40 and abs(wait - 7 * byte) < 40, (got["uart"], byte)
    assert sent == bytes(ord("A") + i % 26 for i in range(40)), sent
    assert got["latch"] == ["0", "1", "wraps", "10"], got
    assert got["temp"][0] == str(int(0.706 / 3.3 * 4096)) and int(got["temp"][2]) in (50, 51), got
    assert got["pio"] == ["1", "0", "0"] and got["counted"] == ["10", "4", "heard", "hello"], got       # 9 falling edges, by 2
    assert 800 <= int(got["spi"][0]) < 860 and got["spi"][1] == "0", got
    assert got["clk"][0] == "48000000" and abs(int(got["clk"][2]) - 5000) < 15 and "never" not in got, got
    for when, clk in (("count\r\n", CLK), ("core1\r\n", 48e6)):
        for pin, hz, duty in (("GPIO16", clk / 2000, 0.25), ("GPIO17", clk / 2000, 0.9), ("GPIO12", clk / (85 / 16) / 2500, 0.4),
                              ("GPIO10", clk / 256 / 100, 0.25),
                              ("GPIO20", clk / 2.5 / 16, 0.5)):
            q = pins[when][pin]
            assert abs(q["hz"] / hz - 1) < 1e-4 and abs(q["duty"] - duty) < 1e-4, (when, pin, q, hz, duty)
    assert pins["count\r\n"]["GPIO3"]["pull"] == "down" and pins["count\r\n"]["GPIO3"]["level"] == 0, pins
    assert pins["count\r\n"]["GPIO8"]["level"] == 1 and pins["count\r\n"]["GPIO8"]["af"] == "uart1 TX", pins
    assert faults == [] and [n.split(":")[0] for n in notes] == ["the temperature sensor", "SPI0", "USB", "the second core"], (notes, faults)


def test_what_a_simulator_easily_leaves_out():
    """tests/firmware/rp2040_blocks.c: pads as they are after a reset, the board's own pull, BOOTSEL let go, a serial port
    without a pin, 7 bits, loopback; ADC inputs the chip itself drives, an external reference, a 12 MHz clk_adc; joined
    PIO FIFOs; PWM inverted, advanced and reset with its block; SysTick on the 1 us tick; flash that only clears bits;
    the watchdog's scratch registers. What isn't there is said once.
    Catches: rp2040js's defaults for each of these, and any of them without a word."""
    cm = (FW / "rp2040_board.cmake").read_text(encoding="utf-8").replace("rp2040_board.c", "rp2040_blocks.c")
    w = fwsim.Worker("rp2040", _build("blocks", {"CMakeLists.txt": cm, "rp2040_blocks.c": FW / "rp2040_blocks.c"}), avcc=3.3,
                     aref=3.0, pulls={"GPIO22": "down", "GPIO21": "up"}, pins=["GPIO16"])
    text, other, notes, faults, duty = "", b"", [], [], None
    try:
        w.call({"op": "set", "volts": {"GPIO26": 1.0}})
        for _ in range(400):
            s = w.run(0.004)
            new = bytes(s["uart"].get("uart0", [])).decode()
            text += new
            other += bytes(s["uart"].get("uart1", []))
            notes += s["notes"]
            faults += s["faults"]
            if "hz" in s["pins"]["GPIO16"] and duty is None:
                duty = s["pins"]["GPIO16"]["duty"]
            if "type\r\n" in new:
                w.call({"op": "uart", "name": "uart0", "bytes": [65] * 60})
            if "again" in text and text.endswith("\n"):
                break
        notes += w.run(0.01)["notes"]
    finally:
        w.close()
    got = {ln.split()[0]: ln.split()[1:] for ln in text.split("\r\n") if ln}
    assert got["pads"] == ["56", "1", "0", "1"] and got["bootsel"] == ["1"], got
    assert got["reset"] == ["5", "0"] and got["systick"] == ["0", "3", "rosc", "0"] and "by the reset" not in text, got
    assert got["still"] == ["0", "0", "10", "1", "0"], got
    assert "A<seven" in text and got["loop"] == ["L"] and other == b"odd", (text, other)
    assert abs(int(got["adc"][0]) - 4096 / 3.0) <= 1 and got["adc"][1:3] == ["4095", "4095"], got
    assert 800 <= int(got["adc"][4]) < 840 and got["fifo"] == ["8", "8", "c0000"], got
    assert got["pwm"] == ["101", "reset", "0", "0", "ffff"] and abs(duty - 0.8) < 1e-6, (got, duty)
    assert 99 <= int(got["tick"][0]) <= 101 and 16 <= int(got["tick"][2]) <= 48, got
    assert 140 <= int(got["flash"][0]) <= 160 and got["flash"][1:] == ["a", "store", "ff"], got
    assert got["typed"] == ["32"] and got["awake"] == [] and got["again"] == ["beef"] and "past" not in got, got
    assert len(faults) == 1 and "flash's address 0x10100100" in faults[0], faults
    said = ("uart1 sends, but no pin", "uart1 at 69", "a clock put out on GPIO21", "uart0: bytes typed faster",
            "more pin changes", "the dormant state", "the watchdog reset", "the firmware stopped at a breakpoint")
    assert len(notes) == len(said) and all(n.startswith(x) for n, x in zip(notes, said)), "\n".join(notes)


def test_the_crystal_the_board_shows():
    """Another frequency is refused, no crystal is said, and so is one without a frequency; a Pico has its own.
    Catches: XIN and XOUT looked for among the GPIO pins, where they never are."""
    elf = _elf()

    def clock(sch):
        b = B.make_bench(sch, elf)
        b.close()
        return next(n for n in b.plan["not_simulated"] if n.startswith("Clock"))
    assert clock(_board()).startswith("Clock: Y1, a 12 MHz crystal"), clock(_board())
    assert "module's own" in clock(_board("MCU_Module:RaspberryPi_Pico", "RaspberryPi_Pico"))
    for value, said in (("8MHz", None), ("crystal", "gives no frequency"), (None, "shows no crystal")):
        sch = str(Path(shutil.copytree(Path(_board()).parent, _DIR / f"y{value}")) / Path(_board()).name)
        if value:
            SC.set_symbol_field(sch, "Y1", "Value", value)
        else:
            SC.delete_symbol(sch, "Y1")
        if said:
            assert said in clock(sch), (value, clock(sch))
        else:
            with pytest.raises(ValueError, match="crystal is 8 MHz"):
                clock(sch)


def test_a_flash_without_its_boot_loader_is_refused():
    """Catches: firmware the chip would never start running here."""
    bad = Path(_elf()).with_name("bad.elf")
    data = bytearray(Path(_elf()).read_bytes())
    seg = next(s for s in fwsim.elf_image(_elf())["segments"] if s["addr"] == 0x10000000)
    raw = seg["data"] if isinstance(seg["data"], (bytes, bytearray)) else bytes(seg["data"])
    at = bytes(data).index(raw[:256])
    data[at + 20] ^= 1
    bad.write_bytes(data)
    with pytest.raises(Exception, match="second-stage boot loader"):
        fwsim.Worker("rp2040", str(bad), avcc=3.3, aref=None, pulls={}, pins=["GPIO0"])


def test_the_frequency_counter_and_a_countdown_in_pio():
    """Against the SDK's clocks and the program's own cycles. Catches: a measurement of a clock that never ends (hello_48MHz of pico-examples hung); a PIO countdown
    that is passed in one go ending at another time, holding another count when it is stopped on the way, or not going on from it."""
    cm = (FW / "rp2040_board.cmake").read_text(encoding="utf-8").replace("rp2040_board.c", "rp2040_counts.c")
    w = fwsim.Worker("rp2040", _build("counts", {"CMakeLists.txt": cm, "rp2040_counts.c": FW / "rp2040_counts.c"}), avcc=3.3, aref=None, pulls={}, pins=["GPIO2"])
    try:
        s = w.run(0.05)
    finally:
        w.close()
    text = bytes(s["uart"]["uart0"]).decode()
    assert text.startswith("sys 125000 peri 125000 rtc 46\r\nsys 48000 usb 48000\r\nleft "), text
    first, later = map(int, text.split("left ")[1].split())
    at = [t for _, t, v in s["edges"] if v is not None]
    highs = [b - a for a, b in zip(at, at[1:])][::2] if s["edges"][0][2] else [b - a for a, b in zip(at[1:], at[2:])][::2]
    assert abs(highs[0] - 40001 / 24e6) < 1e-7, highs
    assert first == later and abs((2999 - first) - 250e-6 * 24e6 / 4) < 20, text
    stopped = highs[1] - 12001 / 24e6           # the second one stood still for the time between the two reads, and the print
    assert 0.001 < stopped < 0.003, highs
