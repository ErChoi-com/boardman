"""Time in the co-simulation, on Renode: a PWM of known frequency and duty into an RC filter in ngspice, against
the exact solution; the firmware's ADC reads the filter back. (tests/test_fwsim_avr.py has the same for an AVR.)

Needs Renode, ngspice, kicad-cli and arm-none-eabi-gcc.
"""
from __future__ import annotations

import json
import math
import random
import struct
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import cosim as C
from kicad_mcp.sim.cosim_spice import Stepper
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

HERE = Path(__file__).resolve().parent


def _ideal(duty: float, volts: float, tau: float, period: float) -> tuple:
    """(min, max) of an RC filter's output under a PWM once settled."""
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


def _filtered(tau: float, v: float, t0: float, t1: float, shape: tuple) -> tuple[float, float]:
    """(the output at t1, its mean since t0) of an RC filter behind a PULSE source, each edge a step in its middle: the exact solution."""
    lo, hi, delay, rise, fall, high, period = shape
    first = max(0, math.floor((t0 - delay) / period) - 1)
    steps = [e for k in range(first, math.floor((t1 - delay) / period) + 1) for b in (delay + k * period,) for e in ((b + rise / 2, hi), (b + rise + high + fall / 2, lo))]
    level, area, t = next((x for at, x in reversed(steps) if at <= t0), lo), 0.0, t0
    for at, then in [e for e in steps if t0 < e[0] < t1] + [(t1, None)]:
        k = math.exp(-(at - t) / tau)
        area += level * (at - t) + (v - level) * tau * (1 - k)
        v, t, level = level + (v - level) * k, at, level if then is None else then
    return v, area / (t1 - t0)


@pytest.mark.parametrize("near", [False, True])
def test_a_pwm_that_changes_while_it_runs_is_simulated_exactly(near):
    """An RC filter behind a pin whose frequency (50 Hz to 100 kHz) and duty change in most slices, against the exact solution; near: edges that fall within
    some ns of a slice's end. Catches: the new shape's edges passed over until the old one's next corner (means 290 mV off), and a slice that ends late."""
    rng, slice_s, tau = random.Random(7), 1e-3, 1e-4
    with Stepper(["V1 a 0 pulse(0 0 0 1u 1u 1 2)", "R1 a b 1k", "C1 b 0 100n", "RL b 0 1e12"], ["v(b)"], tstop=1, tmax=slice_s / 200, grid=slice_s) as st:
        shape, v = None, 0.0
        for i in range(150):
            new = {}
            if shape is None or rng.random() < 0.6:
                hz = rng.choice((200, 250, 500)) if near else math.exp(rng.uniform(math.log(50), math.log(100e3)))
                duty = min(0.99, (rng.choice((1, 2, 3)) * slice_s + rng.uniform(-4, 4) * st.gap) * hz) if near else rng.uniform(0.05, 0.95)
                new = {"V1": (0, 3.3, hz, duty, 1e-8)}
                edge = min(max(1e-8, st.gap), 1 / hz / 20)
                shape = (0, 3.3, st.edge_start, edge, edge, duty / hz - edge, 1 / hz)
            before, got = st.t, st.step((i + 1) * slice_s, pulses=new)["v(b)"]
            end, mean = _filtered(tau, v, before, st.t, shape)
            assert abs(st.t - (i + 1) * slice_s) < 1e-9 and abs(got["mean"] - mean) < 1e-3 and abs(got["last"] - end) < 2e-3, (i, shape, got, end, mean, st.t)
            v = got["last"]


def test_a_known_pwm_through_an_rc_filter_has_the_calculated_voltages():
    """1 kHz, 35 %, 3.3 V into 10k / 100n: mean, lowest and highest voltage, and the ADC's mean of them. The ripple
    depends on the period against RC, so it shows time running faster on one side; the mean shows the duty.
    A circuit without a solution is an error in ngspice's words, and leaves no data.
    With slices too long for the ripple the result says so, and with short ones it doesn't.
    Catches: a waveform restarted at each slice, the timer's clock wrong, Renode's time drifting from ngspice's."""
    if not shutil.which("arm-none-eabi-gcc"):
        raise unittest.SkipTest("no arm-none-eabi-gcc")
    d = Path(tempfile.mkdtemp(prefix="boardman-rc-"))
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
