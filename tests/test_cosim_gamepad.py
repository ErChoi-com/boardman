"""End-to-end: the two-stick gamepad, circuit and firmware together, from a thumb on the stick to the
HID report and from a rumble request back to the motor and the supply rails.

Each case runs the whole path. ngspice solves the board as drawn (examples/gamepad-two-stick), with
every R, C and L drawn inside its tolerance from the case's seed. A stick's position becomes a
voltage through the pot and the RC on its wiper, and the STM32F072's ADC in Renode reads that voltage.
The firmware debounces, samples and packs its report, and prints it on USART1. A rumble request is
written into the firmware's RAM the way a USB output report would leave it. The TIM3 PWM on PA6 then
goes back into ngspice, where it switches Q1 and the motor, and the motor's current pulls on the
5 V and 3.3 V rails. kicad_mcp/sim/cosim.py says what is modelled and what isn't (NOT_MODELLED).

The cases are generated (tests/quality/properties.py), so a failure names the template, the seed
and the case. COSIM_CASES sets how many seeds each property runs (default 3), and
PROPERTY_SEED_OFFSET moves to seeds no earlier run tried. Every test names the mistake it catches,
and the `catches` tests plant that mistake to show the check fails on it.

The sticks, buttons, motor and rails come from the board (bench.plan_bench and the intent's rails).
The one firmware fact the tests take as given is the report's layout, from main.c:
[buttons 0-7, buttons 8-9, hat, X, 255-Y, Rx, 255-Ry], each axis as its 12-bit reading >> 4.

Needs Renode (RENODE), libngspice, kicad-cli (KICAD_BIN) and arm-none-eabi-gcc to build the firmware.
Slow: a few minutes.
"""
from __future__ import annotations

import atexit
import os
import random
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import cosim as CS
from kicad_mcp.sim.cosim_spice import SpiceError, Stepper

from quality.properties import catches, for_all

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "gamepad-two-stick"
CASES = range(int(os.environ.get("COSIM_CASES", "3")))

# report byte for each stick axis, and whether the firmware flips it (HID Y grows downward)
AXIS_BYTE = {"STICK_X": (3, False), "STICK_Y": (4, True), "STICK2_X": (5, False), "STICK2_Y": (6, True)}
STICK_COUNTS = 4            # 1 count lost to >> 4, 1 to the ADC's own rounding, 2 for the pot's end resistance
STICK_LATENCY_S = 0.003     # 1 ms sampling + one slice handed over + the report's print
DEBOUNCE_S = 0.005          # the firmware's 5 equal samples, 1 ms apart
BUTTON_SLACK_S = 0.003      # sampling phase + one slice
RAIL_3V3 = (3.3 * 0.97, 3.3 * 1.03)     # the STM32's USB needs 3.0-3.6 V; the LDO is specified to +-2-3 %
RAIL_5V_MIN = 4.40          # USB 2.0: the lowest VBUS a device may see at its connector under load

_SIM: dict = {}


def _sim() -> CS.Cosim:
    """One co-simulation for the module (Renode takes seconds to boot); each case restarts the circuit
    with its own seed while the firmware runs on."""
    if "c" in _SIM:
        return _SIM["c"]
    if not shutil.which("arm-none-eabi-gcc"):
        raise AssertionError("arm-none-eabi-gcc is needed to build the gamepad firmware")
    tmp = Path(tempfile.mkdtemp(prefix="cosim_gamepad_"))
    atexit.register(shutil.rmtree, tmp, True)
    shutil.copytree(EXAMPLE / "board", tmp / "board")
    shutil.copytree(EXAMPLE / "firmware", tmp / "firmware", ignore=shutil.ignore_patterns("out"))
    subprocess.run(["sh", str(tmp / "firmware" / "build.sh")], check=True, capture_output=True, timeout=300)
    sch = next((tmp / "board").glob("*.kicad_sch"))
    c = CS.Cosim(str(sch), str(tmp / "firmware" / "out" / "gamepad.elf"), str(tmp / "firmware"))
    atexit.register(c.close)
    _SIM["c"] = c
    return c


def _fresh(seed: int, override: dict | None = None, standins: dict | None = None) -> CS.Cosim:
    """The circuit redrawn from `seed`, everything let go and the rumble off, settled."""
    c = _sim()
    c.rumble(0)
    if c.reports:       # the firmware prints on a change: keep the report standing from before the restart
        _SIM["standing"] = c.reports[-1][1]
    c.restart_circuit(seed=seed, override=override, standins=standins)
    c.run(0.012)                # longer than the debounce: buttons let go of in the last case are released
    return c


def _now(c: CS.Cosim) -> list:
    """The report standing now: the newest printed, or the one standing before the circuit restarted."""
    if c.reports:
        return c.reports[-1][1]
    assert "standing" in _SIM, f"the firmware printed no report; it printed: {c.lines_seen[-3:]}"
    return _SIM["standing"]


def _until(c: CS.Cosim, ok, limit: float):
    """Run a slice at a time until the newest report passes ok(report); seconds taken, or None."""
    t0 = c.t
    while c.t - t0 < limit + 1e-9:
        c.run(c.slice)
        if (c.reports or "standing" in _SIM) and ok(_now(c)):
            return c.t - t0
    return None


# ---------------------------------------------------------------------------- ngspice alone
def test_a_pwm_started_mid_run_is_simulated_edge_for_edge():
    """A PWM switched on between slices, at any duty and frequency, drives an RC with the mean the
    duty says, slice after slice, and a level set later holds.
    Catches: ngspice stepping over the edges of a source changed mid-run (it asks a PULSE source for
    its next corner only once the last corner it was given has passed, so a flat shape with far
    corners, or a PWM whose edges don't start on a breakpoint, leaves the wave sampled once per tmax
    and its mean anywhere), an edge's end lost when a step lands on its start a rounding error early (up to 66 mV of
    3.3 V on ngspice 42), an edge too short for the time steps of a long slice losing one of its ends, slices that drift off the grid, and every node of the circuit kept in memory at
    every time point (`delete all` takes the .save lines along with an old stop)."""
    net = ["* pwm into an RC", "Vp a 0 pulse(0 0 0 1n 1n 250u 500u)", "R1 a b 1k", "C1 b 0 1n",
           *[f"Rm{i} b m{i} 1meg\nRn{i} m{i} 0 1meg" for i in range(20)]]
    net = [x for ln in net for x in ln.split("\n")]

    def case(rng):
        return {"freq": rng.choice([1e3, 20e3, 48e3, 100e3]) * rng.uniform(0.9, 1.1),
                "duty": round(rng.uniform(0.05, 0.95), 3), "start": rng.randrange(1, 4)}

    def check(c, g=5e-4, edge=10e-9, off=0.0005, settled=1):
        with Stepper(net, ["v(a)"], tstop=1e4, tmax=g / 10, grid=g) as s:
            for k in range(1, c["start"] + 1):
                s.step(k * g, pulses={"vp": (0.0, 0.0, 1e3, 1.0, 1e-9)} if k == 1 else None)
            t0 = c["start"] * g + s.gap

            def high(t):                        # seconds the wave has been high by t
                n, part = divmod(max(t - t0, 0.0) * c["freq"], 1.0)
                return (n * c["duty"] + min(part, c["duty"])) / c["freq"]
            assert s.kept == 3, s.kept          # the time, the clock and what was asked for
            for k in range(c["start"] + 1, c["start"] + 5):
                began = s.t
                r = s.step(k * g, pulses={"vp": (0.0, 3.3, c["freq"], c["duty"], edge)} if k == c["start"] + 1 else None)
                # of two breakpoints closer than 5e-5 of the largest step ngspice keeps the first: a slice may end on an edge of the
                # wave just before the grid (30 ns of 5 ms), and says so; the slice after it is on the grid
                assert -6e-5 * g / 10 <= s.t - k * g <= min(0.5 / c["freq"], g / 50), f"slice ended at {s.t}, not on the grid at {k * g}"
                mean, want = r["v(a)"]["mean"], 3.3 * (high(s.t) - high(began)) / (s.t - began)
                assert abs(mean - want) <= off or k < c["start"] + settled, f"slice {k}: mean {mean:.5f} V, the wave's is {want:.5f} V"
            r = s.step((c["start"] + 5) * g, pulses={"vp": (1.2, 1.2, 1e3, 1.0, 1e-9)})
            r = s.step((c["start"] + 6) * g)
            assert abs(r["v(a)"]["min"] - 1.2) < 1e-6 and abs(r["v(a)"]["max"] - 1.2) < 1e-6, r
    for_all(case, check, seeds=range(30), template="pwm_mid_run")
    # half of a 100 Hz tick; the slice the PWM starts in may be off by more
    for_all(case, lambda c: check(c, 5e-3, 20e-9, 0.005, 2), seeds=range(12), template="pwm_mid_run_long_slices")


def test_a_pwm_on_an_external_source_starts_with_its_high_part_when_it_is_set():
    """The other way to give a PWM: worked out at each time point. Its first period begins when it is set: high for duty / f
    from then on, low for the rest, read at slices' ends that lie clear of an edge.
    Catches: a phase counted from the start of the run, duty and its rest swapped."""
    def case(rng):
        t0, f, duty = round(rng.uniform(1e-4, 2e-3), 6), rng.uniform(1e3, 5e3), rng.uniform(0.2, 0.8)
        parts = sorted(k + rng.choice([rng.uniform(0.1, 0.9) * duty, duty + rng.uniform(0.1, 0.9) * (1 - duty)]) for k in range(4))
        return {"t0": t0, "f": f, "duty": duty, "at": parts}

    def check(c):
        with Stepper(["* pwm", "Vd a 0 dc 0 external", "R1 a 0 1k"], ["v(a)"], tstop=1, tmax=5e-6) as s:
            assert abs(s.step(c["t0"])["v(a)"]["last"]) < 1e-9
            for i, periods in enumerate(c["at"]):
                got = s.step(c["t0"] + periods / c["f"], drive={"vd": {"f": c["f"], "duty": c["duty"], "hi": 3.3, "lo": 0.2}} if i == 0 else None)
                want = 3.3 if periods % 1 < c["duty"] else 0.2
                assert abs(got["v(a)"]["last"] - want) < 1e-6, (c, periods, got)
    for_all(case, check, seeds=range(10), template="pwm_external")


# ---------------------------------------------------------------------------- the stick
def _stick_case(rng: random.Random) -> dict:
    return {"seed": rng.randrange(1 << 30), "axis": rng.choice(sorted(AXIS_BYTE)),
            "at": round(rng.uniform(0.05, 0.95), 3)}


def _stick_reaches_report(case: dict, override: dict | None = None):
    c = _fresh(case["seed"], override)
    axis, at = case["axis"], case["at"]
    i, flipped = AXIS_BYTE[axis]
    want = round(255 * at)
    want = 255 - want if flipped else want
    c.stick(axis, at)
    # wait well past the limit, so a slow reading is told apart from a wrong one
    took = _until(c, lambda r: abs(r[i] - want) <= STICK_COUNTS, 0.15)
    got = _now(c)[i]
    assert took is not None, (f"{axis} at {at:.0%}: report byte {i} is {got}, wanted {want} +-{STICK_COUNTS}, "
                              "and it did not get there in 150 ms")
    assert took <= STICK_LATENCY_S, (f"{axis} at {at:.0%}: report byte {i} took {took * 1e3:.1f} ms to reach "
                                     f"{want}, over {STICK_LATENCY_S * 1e3:.0f} ms: the wiper's RC is too slow")
    c.stick(axis, 0.5)


def test_stick_position_reaches_the_report():
    """A stick moved to X % of its travel shows as about X % in its own report byte within 3 ms, with
    the board's parts anywhere in their tolerances.
    Catches: an axis read from the wrong ADC channel or packed into the wrong byte, a Y axis not
    flipped, a pot fed from a rail other than the ADC's reference, and a wiper filter so slow the
    report lags the thumb (see the catches test below)."""
    for_all(_stick_case, _stick_reaches_report, seeds=CASES, template="stick_reaches_report")


def test_stick_check_catches_a_slow_wiper_filter():
    """The stick check fails, naming the lag, when the wiper's 100 nF filter is fitted as 10 uF
    (a 25 ms time constant behind a 10 k pot)."""
    def check(case):
        _stick_reaches_report(case, case.get("override"))

    def slow(case):
        cap = {"STICK_X": "C13", "STICK_Y": "C14", "STICK2_X": "C15", "STICK2_Y": "C16"}[case["axis"]]
        return {**case, "at": 0.9 if case["at"] < 0.5 else 0.1, "override": {cap: "10u"}}
    catches(check, _stick_case, break_it=slow, named=lambda _: ["too slow"], seeds=CASES[:1])


# ---------------------------------------------------------------------------- the buttons
def test_each_button_reaches_its_own_report_bit():
    """Every button on the board, pressed through its real switch and the pin's pull-up, with up to
    3 ms of contact bounce, changes the report within the debounce time, in a way no other button
    does, and letting go puts the report back.
    Catches: two buttons read from one pin or packed into one bit, a button wired to a pin the
    firmware never reads, a missing pull-up (the pin floats and never reads released), a debounce
    that lets bounce through as extra presses, and one that holds on to a press after release."""
    plan = _sim().plan

    def case(rng):
        return {"seed": rng.randrange(1 << 30), "order": rng.sample([b["ref"] for b in plan["buttons"]],
                                                                    len(plan["buttons"])),
                "bounce": [round(rng.uniform(0, 0.003), 4) for _ in plan["buttons"]]}

    def check(case):
        c = _fresh(case["seed"])
        idle = tuple(_now(c)[:3])
        seen: dict = {}
        rng = random.Random(case["seed"])
        for ref, bounce in zip(case["order"], case["bounce"]):
            c.press(ref, True, bounce, rng)
            limit = DEBOUNCE_S + bounce + BUTTON_SLACK_S
            took = _until(c, lambda r: tuple(r[:3]) != idle, limit)
            assert took is not None, f"{ref}: the report did not change within {limit * 1e3:.1f} ms of the press"
            c.run(0.002)                    # bounce that got through would show as a second change here
            pressed = tuple(_now(c)[:3])
            assert pressed != idle, f"{ref}: the report went back while the button was still held"
            other = next((k for k, v in seen.items() if v == pressed), None)
            assert other is None, f"{ref} and {other} give the same report {pressed}: they can't be told apart"
            seen[ref] = pressed
            c.press(ref, False, bounce, rng)
            back = _until(c, lambda r: tuple(r[:3]) == idle, limit)
            assert back is not None, f"{ref}: still {tuple(_now(c)[:3])} {limit * 1e3:.1f} ms after release"
    for_all(case, check, seeds=CASES[:2], template="each_button_own_bit")


# ---------------------------------------------------------------------------- rumble and the rails
def _rumble_case(rng: random.Random) -> dict:
    return {"seed": rng.randrange(1 << 30), "level": rng.choice([0, 1, 64, 128, 200, 255, rng.randrange(256)]),
            "host": round(rng.uniform(4.75, 5.25), 3)}


def _rumble_holds_rails(case: dict, standins: dict | None = None, override: dict | None = None):
    c = _fresh(case["seed"], override, standins)
    c.supply(case["host"])
    c.run(0.003)
    c.rumble(case["level"])
    t0 = c.t
    c.run(0.025)
    v3, v5 = c.rail("+3V3", since=t0), c.rail("+5V", since=t0)
    motor = c.current("M1", since=t0 + 0.005)
    lvl = case["level"]
    assert RAIL_3V3[0] <= v3["min"] and v3["max"] <= RAIL_3V3[1], (
        f"rumble {lvl}: +3V3 went {v3['min']:.3f}-{v3['max']:.3f} V, outside {RAIL_3V3[0]:.3f}-{RAIL_3V3[1]:.3f} V")
    assert v5["min"] >= RAIL_5V_MIN, f"rumble {lvl}: +5V fell to {v5['min']:.3f} V, under {RAIL_5V_MIN} V"
    if lvl == 0:
        assert motor["max"] < 1e-3, f"rumble off: the motor still draws {motor['max'] * 1e3:.1f} mA"
    elif lvl >= 64:
        assert motor["mean"] > 0.01, (f"rumble {lvl}: the motor draws {motor['mean'] * 1e3:.1f} mA on average: "
                                      "the PWM is not reaching it")
    c.rumble(0)


def test_rumble_keeps_the_rails_in_spec():
    """Rumble at any level, from any USB host voltage in 4.75-5.25 V, keeps +3V3 within 3 % of 3.3 V
    and +5V at or above 4.40 V; the motor runs when rumble is on and stops when it is off.
    Catches: too little bulk capacitance or too much series resistance in the 5 V path for the motor's
    current, a motor driven from the 3.3 V rail, a PWM that never reaches Q1's gate (wrong timer
    channel or alternate function, a gate resistor of the wrong value), and a motor left on at
    rumble 0."""
    for_all(_rumble_case, _rumble_holds_rails, seeds=CASES, template="rumble_holds_rails")


def test_rail_check_catches_a_lossy_5v_path():
    """The rail check fails, naming +5V, when the polyfuse on VBUS is a part with 4 ohm of hold
    resistance in place of 0.5 ohm: at full rumble the motor's current drops the 5 V rail under USB's
    4.40 V."""
    def check(case):
        _rumble_holds_rails(case, case.get("standins"))
    catches(check, lambda rng: {"seed": rng.randrange(1 << 30), "level": 255, "host": 4.85},
            break_it=lambda case: {**case, "standins": {"polyfuse_ohms": 4.0}},
            named=lambda _: ["+5V"], seeds=CASES[:1])


def test_rumble_check_catches_a_gate_that_never_turns_on():
    """The motor check fails when Q1's 100 ohm gate resistor is fitted as 1 Mohm: with the 100 k
    pull-down the gate never gets past 0.3 V and the motor never runs."""
    def check(case):
        _rumble_holds_rails(case, override=case.get("override"))
    catches(check, lambda rng: {"seed": rng.randrange(1 << 30), "level": 200, "host": 5.0},
            break_it=lambda case: {**case, "override": {"R6": "1M"}},
            named=lambda _: ["not reaching"], seeds=CASES[:1])


def test_circuits_whose_motor_current_was_lost_in_rounding_start():
    """Three seeds of 400 that ngspice gave up on (1, 353) or crawled through (381) while the motor's ammeter sat on the
    5 V rail's node. At rest the motor carries only its transistor's leakage, and that has to read steadily.
    Catches: an ammeter on a node with microfarads on it."""
    c = _fresh(0)                                   # the rumble off, whatever ran before
    for seed in (1, 353, 381):
        c.restart_circuit(seed)
        c.run(4 * c.slice)
        i = [x["v"]["i(vi_m1)"] for x in c.trace[1:]]
        assert all(0 < v["min"] and v["max"] - v["min"] < 1e-11 for v in i), (seed, i)


def test_a_run_stops_before_its_memory_runs_out():
    """Kept values may take 40 kB here: the run ends with an error that names the time it reached, and the slices before it stand.
    Catches: a long run that takes all of the machine's memory; a limit that never applies."""
    g, bytes_ = 5e-4, 40_000
    with Stepper(["V1 a 0 dc 1", "R1 a 0 1k"], ["v(a)"], tstop=1e4, tmax=g / 100, grid=g) as s:
        assert s.memory > 1e8, s.memory
        s.memory, k = bytes_, 0
        try:
            while k < 100:
                assert abs(s.step((k + 1) * g)["v(a)"]["mean"] - 1) < 1e-9
                k += 1
        except SpiceError as e:
            assert f"stopped at {k * g:g} s" in str(e) and "make the run shorter" in str(e), e
        assert 1 < k < 100 and bytes_ / 2 < s.points * s.kept * 8 <= bytes_, (k, s.points)


def test_ngspice_reserves_no_more_memory_than_a_run_needs():
    """ngspice reserves room for every step up to tstop before the first one. Linux hands that out unseen, Windows refuses it:
    the reserved memory (VmSize) stays small, with the shortest slices too, and the run's end is an error that says so.
    Catches: a tstop chosen as if it cost nothing, 47 GB here with 1e4 s."""
    if not Path("/proc/self/status").exists():
        raise unittest.SkipTest("reads the worker's memory from /proc")
    with Stepper(["V1 a 0 dc 1", "R1 a 0 1k"], ["v(a)"], tstop=1e4, tmax=1e-6, grid=1e-5) as s:
        s.step(1e-5)
        size = int(re.search(r"VmSize:\s+(\d+) kB", Path(f"/proc/{s.p.pid}/status").read_text())[1]) / 1e3
        assert size < 400, f"{size:.0f} MB reserved"
        try:
            s.step(2.0)
            raise AssertionError("ran past its end")
        except SpiceError as e:
            assert "a run ends at 1 s at the latest" in str(e), e
