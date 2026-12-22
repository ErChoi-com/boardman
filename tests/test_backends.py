"""What every firmware simulator behind the bench has to do, asked of each through backend.Backend alone.

tests/firmware/contract.c does the same things on an ATmega328P, an RP2040 and an STM32F072; each test runs on all three.
A backend that can't do something says so in `cannot`, which the bench puts in not_simulated: then the test checks that
it is said, and that it is still true.
"""
import json
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
import test_fwsim_rp2040 as P
from kicad_mcp import bench as B
from kicad_mcp import fwsim
from kicad_mcp import schematic as SC
from kicad_mcp.backend import BackendError
from kicad_mcp.project import create_project

SOURCE = Path(__file__).resolve().parent / "firmware" / "contract.c"
_DIR = Path(tempfile.mkdtemp(prefix="tracewright-backends-"))
_MADE: dict = {}
# chip: (symbol, value, {pin name: net}, serial port, ADC steps a volt, a conversion in us, supply)
CHIPS = {
    "atmega328p": ("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU",
                   {"PB0": "LED", "PD5": "PWM", "PD2": "IN", "PD3": "OD", "PC0": "AIN", "PD0": "RXD", "PD1": "TXD"},
                   "usart0", 1024 / 5.0, 104.0, "+5V"),
    "rp2040": ("MCU_RaspberryPi:RP2040", "RP2040",
               {"GPIO25": "LED", "GPIO16": "PWM", "GPIO3": "IN", "GPIO4": "OD", "GPIO26": "AIN", "GPIO0": "TXD", "GPIO1": "RXD"},
               "uart0", 4096 / 3.3, 2.0, "+3V3"),
    "stm32f072": ("MCU_ST_STM32F0:STM32F072C8Tx", "STM32F072C8T6",
                  {"PB0": "LED", "PA6": "PWM", "PB4": "IN", "PB5": "OD", "PA0": "AIN", "PA9": "TXD", "PA10": "RXD"},
                  "usart1", 4095 / 3.3, 18.0, "+3V3"),
}
each = pytest.mark.parametrize("chip", CHIPS)


def _elf(chip: str) -> str:
    if ("elf", chip) in _MADE:
        return _MADE["elf", chip]
    out = str(_DIR / f"{chip}.elf")
    if chip == "rp2040":
        cm = (P.FW / "rp2040_board.cmake").read_text(encoding="utf-8").replace("rp2040_board.c", "contract.c")
        out = P._build("contract", {"CMakeLists.txt": cm, "contract.c": SOURCE})
    else:
        cc, flags = {"atmega328p": ("avr-gcc", ["-mmcu=atmega328p", "-Os"]),
                     "stm32f072": ("arm-none-eabi-gcc", ["-mcpu=cortex-m0", "-mthumb", "-O1", "-nostdlib", "-ffreestanding", "-static",
                                                         "-Wl,--section-start=.vectors=0x08000000", "-Wl,-Ttext=0x08000100",
                                                         "-Wl,-Tbss=0x20000000", "-Wl,-evectors"])}[chip]
        if not shutil.which(cc):
            raise unittest.SkipTest(f"no {cc}")
        subprocess.run([cc, *flags, str(SOURCE), "-o", out, *(["-lgcc"] if chip == "stm32f072" else [])], check=True, capture_output=True)
    if chip != "stm32f072":
        try:
            fwsim.node_exe()
            fwsim.find_package({"atmega328p": "avr8js", "rp2040": "rp2040js"}[chip])
        except FileNotFoundError as e:
            raise unittest.SkipTest(str(e)) from None
    _MADE["elf", chip] = out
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
                ("J1", "Connector_Generic:Conn_01x06", "header", 40, ("RXD", "TXD", "IN", "OD", "PWM", "AIN")),
                ("R1", "Device:R", "1k", 60, ("LED", "LEDA")), ("D1", "Device:LED", "red LED", 80, ("GND", "LEDA"))):
            SC.add_symbol(sch, lib, x, 40 if ref != "J1" else 100, ref=ref, value=value)
            for i, net in enumerate(wires, 1):
                (SC.connect_power if net == "GND" else SC.label_pin)(sch, f"{ref}.{i}", net)
        pins = _DIR / f"{chip}.json"
        fn = {"PA6": "TIM3_CH1", "PA0": "ADC_IN0", "PB0": "GPIO_Output", "PB4": "GPIO_Input", "PB5": "GPIO_Output",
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
        self.pins = {d["pin"]: None for d in self.plan["digital"] + self.plan["analog"]}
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

    def inputs(self, volts=None, **pins):
        self.pins.update({self.net[n]: v for n, v in pins.items()})
        if volts is not None:
            self.volts[self.net["AIN"]] = volts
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
        times = [e["t"] for e in r.events]
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert len(gaps) >= 20 and all(abs(g - 0.01) < 2e-5 for g in gaps), gaps
        assert [e["on"] for e in r.events[:4]] == [True, False, True, False] and {e["led"] for e in r.events} == {"D1"}
        assert abs(int(r.ask("n")) - r.b.snapshot().t * 1000) <= 3


@each
def test_pins_pulls_and_open_drain(chip):
    """An input follows its pull until the board drives it; an open-drain pin is low when the chip pulls it down, high
    on its pull, and low when only the board pulls it down.
    Catches: a pull not simulated or reported, a level that stays after it is let go, wired-AND missing."""
    with Rig(chip) as r:
        r.run(0.005)
        for drive, level in ((None, 1), (0, 0), (1, 1), (0, 0), (None, 1)):
            r.inputs(IN=drive)
            s = r.run(0.002)
            q, od = s.pins[r.net["IN"]], s.pins[r.net["OD"]]
            assert (q["mode"], q["level"], q["pull"]) == ("in", level, "up"), (drive, q)
            assert od["level"] == level and r.ask("i")[0] == str(level), (drive, od)
        r.inputs(OD=0)
        s = r.run(0.002)
        if "open_drain" in r.b.cannot:
            assert s.pins[r.net["OD"]]["level"] == 1, "open drain works now: take it out of `cannot`"
        else:
            assert s.pins[r.net["OD"]]["level"] == 0 and r.ask("i") == "10", s.pins[r.net["OD"]]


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
        took = int(r.ask("c")) / 10
        if "adc_time" in r.b.cannot:
            assert took < 0.8 * us, f"{took} us: conversions take their time now: take it out of `cannot`"
        else:
            assert abs(took - us) < 0.1 * us + 1.5, took


@each
def test_serial_port_both_ways(chip):
    """200 bytes in one go, in short steps. Catches: a byte lost at a step's end or when typed faster than the line."""
    with Rig(chip) as r:
        r.run(0.01)
        assert r.text == "boot\n", r.text
        sent = "0123456789" * 20
        r.b.uart_write(r.uart, [ord(c) for c in sent])
        for _ in range(200):
            r.run(0.00037)
        assert r.text == "boot\n" + "".join(chr(ord(c) + 1) for c in sent), r.text


@each
def test_a_peripheral_the_simulator_lacks_is_reported(chip):
    """Nothing before it is used, then one note. Catches: a stub that swallows the firmware's writes without a word."""
    with Rig(chip) as r:
        r.run(0.02)
        assert r.notes == [] and r.errors == [], (r.notes, r.errors)
        r.ask("u")
        r.run(0.01)
        assert len(r.notes) == 1 and "isn't simulated" in r.notes[0], r.notes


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
    finally:
        b.close()
