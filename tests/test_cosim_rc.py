"""Time in the co-simulation, on Renode: a PWM of known frequency and duty into an RC filter in ngspice, against
the exact solution; the firmware's ADC reads the filter back. (tests/test_fwsim_avr.py has the same for an AVR.)

Needs Renode, ngspice, kicad-cli and arm-none-eabi-gcc.
"""
from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import cosim as C
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project

HERE = Path(__file__).resolve().parent


def _ideal(duty: float, volts: float, tau: float, period: float) -> tuple:
    """(min, max) of an RC filter's output under a PWM once settled."""
    import math
    a, b = math.exp(-duty * period / tau), math.exp(-(1 - duty) * period / tau)
    top = volts * (1 - a) / (1 - a * b)
    return top * b, top


def unfit(sch: str, ref: str):
    """Mark a part "do not populate"."""
    text = Path(sch).read_text(encoding="utf-8")
    text, n = re.subn(rf'\(dnp no\)((?:(?!\(dnp ).)*?\(property "Reference" "{ref}")', r"(dnp yes)\1", text, count=1, flags=re.S)
    assert n == 1, ref
    Path(sch).write_text(text, encoding="utf-8")


def _board(d: Path) -> str:
    sch = create_project(str(d / "rc"), "rc")["schematic"]
    SC.add_symbol(sch, "MCU_ST_STM32F0:STM32F072C8Tx", 120, 100, ref="U1", value="STM32F072C8T6")
    for p in SC.get_symbol_pins(sch, "U1"):
        name, pin = p["name"], p["pin"]
        if name.startswith("VDD") or name == "VBAT":
            SC.connect_power(sch, pin, "+3V3")
        elif name.startswith("VSS"):
            SC.connect_power(sch, pin, "GND")
        elif name in ("PA6", "PA0"):
            SC.label_pin(sch, pin, {"PA6": "PWM", "PA0": "RC"}[name])
    # what joins two nets, one after the other, then what must not load them
    for i, (ref, lib, value, a, b) in enumerate((
            ("R1", "Device:R", "10k", "PWM", "J1"), ("R2", "Device:R", "0R", "J1", "J2"),
            ("JP1", "Jumper:SolderJumper_2_Bridged", "J", "J2", "J3"), ("NT1", "Device:NetTie_2", "N", "J3", "J4"),
            ("FB1", "Device:FerriteBead", "600R", "J4", "J5"), ("RN1", "Device:R_Pack04", "0R", "J5", "RC"),
            ("C1", "Device:C", "100n", "RC", "GND"),
            ("JP2", "Jumper:SolderJumper_2_Open", "J", "RC", "GND"), ("R3", "Device:R", "1k", "RC", "GND"))):
        SC.add_symbol(sch, lib, 40 + 40 * (i % 5), 180 + 30 * (i // 5), ref=ref, value=value)
        one, two = ("3", "6") if ref == "RN1" else ("1", "2")           # the third of the four
        SC.label_pin(sch, f"{ref}.{one}", a)
        (SC.connect_power if b == "GND" else SC.label_pin)(sch, f"{ref}.{two}", b)
    unfit(sch, "R3")
    return sch


def test_a_known_pwm_through_an_rc_filter_has_the_calculated_voltages():
    """1 kHz, 35 %, 3.3 V into 10k / 100n: mean, lowest and highest voltage, and the ADC's mean of them. The ripple
    depends on the period against RC, so it shows time running faster on one side; the mean shows the duty.
    A circuit without a solution is an error in ngspice's words, and leaves no data.
    Between resistor and capacitor are a 0 ohm resistor, a closed jumper, a net tie, a bead and one of an array; beside the
    capacitor an open jumper and a resistor that isn't fitted. With slices too long for the ripple the result says so, and with short ones it doesn't.
    Catches: one of those left out or taken for the other, a waveform restarted at each slice, the timer's clock wrong, Renode's time drifting from ngspice's."""
    if not shutil.which("arm-none-eabi-gcc"):
        raise unittest.SkipTest("no arm-none-eabi-gcc")
    d = Path(tempfile.mkdtemp(prefix="tracewright-rc-"))
    try:
        elf = d / "rc.elf"
        subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m0", "-mthumb", "-Os", "-Wall", "-nostdlib", "-nostartfiles",
                        "-Wl,--section-start=.vectors=0x08000000", "-Wl,-Ttext=0x08000100",
                        "-Wl,-Tbss=0x20000000", "-Wl,-evectors",
                        str(HERE / "firmware" / "stm32f072_rc.c"), "-o", str(elf)], check=True, capture_output=True)
        (d / "pins.json").write_text(json.dumps({"mcu": "STM32F072C8T6", "sysclk_hz": 8000000, "pins": {
            "PA6": {"function": "TIM3_CH1", "label": "PWM"}, "PA0": {"function": "ADC_IN0", "label": "RC"}}}))
        with C.Cosim(_board(d), str(elf), str(d / "pins.json"), slice_s=1e-4, warm_up_s=0.01) as c:
            def adc():
                return list(struct.unpack("<II", c.bench.peek(c.symbols["adc"][0], 8)))
            c.run(0.012)                                    # 12 RC
            t0, was = c.t, adc()
            c.run(0.03)
            got = c.rail("RC", since=t0)
            words = [b - a for a, b in zip(was, adc())]
            assert abs(c.t - (c.bench.t - c.t_renode0)) < 1e-6, (c.t, c.bench.t - c.t_renode0)
            assert not c.bench.errors, c.bench.errors
            vdd = c.board.values.get("supply")
            assert not [n for n in c.bench.state()["noticed"] if "ripples" in n], c.bench.state()["noticed"]
            c.restart_circuit()
            nets = c.board.netlist()
            c.board.netlist = lambda: [nets[0], "Bnever never 0 V=v(never)>0.5?0:1", *nets[1:]]      # has no solution
            try:
                c.run(0.012)
                raise AssertionError("a circuit without a solution ran")
            except C.SpiceError as e:
                assert "Timestep too small" in str(e) and "never" in str(e), e
            assert c.trace == [] and c.t == 0, (c.trace, c.t)
            c.slice = 5e-4                                  # two slices a period: too few, and the run has to say so
            c.restart_circuit()
            c.run(0.02)
            said = [n for n in c.bench.state()["noticed"] if "ripples" in n]
            assert len(said) == 1 and said[0].startswith("Co-simulation: RC ") and "slice_s about 0.0001." in said[0], said
    finally:
        shutil.rmtree(d, ignore_errors=True)
    assert vdd == 3.3
    lo, hi = _ideal(0.35, vdd, 10e3 * 100e-9, 1e-3)
    assert abs(got["mean"] - 0.35 * vdd) < 0.01, (got, 0.35 * vdd)
    assert abs(got["min"] - lo) < 0.02 and abs(got["max"] - hi) < 0.02, (got, lo, hi)
    assert words[1] > 100 and abs(words[0] / words[1] / 4096 * vdd - 0.35 * vdd) < 0.03, (words, 0.35 * vdd)
