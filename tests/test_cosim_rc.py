"""Time in the co-simulation, on Renode: a PWM of known frequency and duty into an RC filter in ngspice, against
the exact solution; the firmware's ADC reads the filter back. (tests/test_fwsim_avr.py has the same for an AVR.)

Needs Renode, ngspice, kicad-cli and arm-none-eabi-gcc.
"""
from __future__ import annotations

import json
import os
import struct
import shutil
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
    for ref, lib, value, a, b in (("R1", "Device:R", "10k", "PWM", "RC"), ("C1", "Device:C", "100n", "RC", "GND")):
        SC.add_symbol(sch, lib, 60, 160 if ref == "R1" else 180, ref=ref, value=value)
        SC.label_pin(sch, f"{ref}.1", a)
        (SC.connect_power if b == "GND" else SC.label_pin)(sch, f"{ref}.2", b)
    return sch


def test_a_known_pwm_through_an_rc_filter_has_the_calculated_voltages():
    """1 kHz, 35 %, 3.3 V into 10k / 100n: mean, lowest and highest voltage, and the ADC's mean of them. The ripple
    depends on the period against RC, so it shows time running faster on one side; the mean shows the duty.
    A circuit without a solution is an error in ngspice's words, and leaves no data.
    With slices too long for the ripple the result says so, and with short ones it doesn't.
    Catches: a waveform restarted at each slice, the timer's clock wrong, Renode's time drifting from ngspice's."""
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


def test_free_memory_is_what_the_system_says(monkeypatch):
    """Catches: kB taken for bytes, the unused memory (MemFree) taken for what can be had (MemAvailable), an error
    where the system doesn't say (macOS, an old kernel)."""
    import types
    from kicad_mcp import cosim_spice as CS
    if os.name == "nt":
        assert 1 << 27 < CS.free_memory() < 1 << 50
        return
    if Path("/proc/meminfo").exists():
        total = int(Path("/proc/meminfo").read_text().split()[1]) * 1024
        assert 0 < CS.free_memory() <= total

    def says(text):
        def read_text():
            if text is None:
                raise FileNotFoundError("/proc/meminfo")
            return text
        monkeypatch.setattr(CS, "Path", lambda p: types.SimpleNamespace(read_text=read_text))
        return CS.free_memory()

    assert says("MemTotal: 900 kB\nMemFree: 5 kB\nMemAvailable:    300 kB\n") == 300 * 1024
    assert says("MemTotal: 900 kB\nMemFree: 5 kB\n") == says(None) == 4 << 30
