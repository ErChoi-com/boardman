"""The co-simulation with its circuit baked (engine="live") against the same one in ngspice: the same board, firmware and inputs.
On an ATmega328P (avr8js) always, on an STM32 (Renode) where Renode is; the models go into a folder of the test's own."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import kicad_mcp  # noqa: F401
import test_cosim_rc as RC
import test_fwsim_avr as AVR
from kicad_mcp.sim import backend_renode as R
from kicad_mcp.sim import cosim as C
from kicad_mcp.sim import cosim_live as L


@pytest.fixture
def saved(tmp_path, monkeypatch):
    from kicad_mcp.sim.cosim_spice import ngspice_lib
    try:
        ngspice_lib()
    except (FileNotFoundError, OSError) as e:
        pytest.skip(f"ngspice: {e}")
    AVR._ready()
    monkeypatch.setenv(L.SAVED_ENV, str(tmp_path / "baked"))
    return tmp_path / "baked"


def _avr(engine, **k):
    kind = {"live": L.LiveCosim, "exact": C.Cosim}[engine]
    return kind(AVR._board(), AVR._elf("avr_loop", "atmega328p", 16_000_000), warm_up_s=0.01, **k)


def _play(c):
    c.stick("POT", 0.7)
    c.press("SW1", bounce_s=2e-3)
    c.run(0.03)
    t0 = c.t
    c.run(0.02)
    return {n: c.rail(n, since=t0)["mean"] for n in ("POT", "RC", "+5V", "BTN")}, c.lines_seen[-1][1]


def test_live_and_exact_give_the_firmware_the_same_board(saved):
    """A pot, a filtered PWM and a bouncing button on both engines: the same volts within 10 mV, the same pot reading and
    buttons on the serial line; the comparison with ngspice finishes and is kept with the model.
    Catches: inputs or pins that don't reach the baked circuit, levels that don't reach the chip, an error that isn't measured."""
    with _avr("live") as c:
        live, line = _play(c)
        assert c.engine == "live" and c.live and len(c.trace) == round(c.t / c.slice), c.why_exact
        c.live.checked.wait(60)
        info = c.live_info()
        assert info["error"]["against"] == "ngspice" and info["error"]["volts"] < 0.02 and info["outside"] == [], info["error"]
    with _avr("exact") as c:
        exact, was = _play(c)
    assert all(abs(live[n] - exact[n]) < 0.01 for n in live), (live, exact)
    assert [w for i, w in enumerate(line.split()) if i != 3] == [w for i, w in enumerate(was.split()) if i != 3], (line, was)


def test_a_model_belongs_to_its_circuit_and_is_used_again(saved):
    """The second start loads the file; another resistor or seed is another circuit and is baked anew, and shows in the volts.
    Catches: a baked model used for a circuit it wasn't made from, one baked again each time."""
    seen = {}
    for name, how in (("first", {}), ("again", {}), ("100k", {"override": {"R3": "100k"}}), ("seed", {"seed": 7})):
        with _avr("live", **how) as c:
            c.run(0.06)
            seen[name] = (c.live_info()["from_file"], c.live.file.name, c.rail("RC", since=0.03))
    assert [seen[n][0] for n in seen] == [False, True, False, False] and len({v[1] for v in seen.values()}) == 3, seen
    swing = {n: v[2]["max"] - v[2]["min"] for n, v in seen.items()}
    assert swing["100k"] < swing["first"] / 3, swing


def test_a_part_without_an_equation_runs_in_ngspice_and_is_named(saved, monkeypatch):
    """Catches: a circuit that can't be baked run without that part, or run in ngspice without a word."""
    was = C.Board.netlist
    monkeypatch.setattr(C.Board, "netlist", lambda self: [*was(self), "Gleak n_rc 0 n_rc 0 1n"])
    with _avr("live") as c:
        c.run(2e-3)
        assert c.engine == "exact" and c.live is None and "Gleak" in c.why_exact[0], (c.engine, c.why_exact)
        assert c.live_info()["engine"] == "exact" and any("can't run live" in n and "Gleak" in n for n in c.bench.state()["noticed"])


def test_what_the_comparison_did_not_cover_is_said(saved):
    """The supply far below what was tried. Catches: a live value outside its checked range shown as if it were in it."""
    with _avr("live") as c:
        c.run(0.01)
        assert not [n for n in c.bench.state()["noticed"] if "outside" in n]
        c.supply(3.0)
        c.run(0.01)
        c.run(0.01)
        assert c.live_info()["outside"] and [n for n in c.bench.state()["noticed"] if "outside" in n and "3" in n]


def test_a_bouncing_switch_is_the_same_on_both_engines(saved):
    """Set before the first run, it bounces and settles; released while it still bounces, it is released. Catches: a bounce that is
    over before the circuit starts, contacts still to come of a press that was taken back."""
    low = {}
    for engine in ("live", "exact"):
        with _avr(engine) as c:
            c.press("SW1", bounce_s=0.02)
            c.run(0.03)
            first = [r["v"]["v(n_btn)"]["max"] > 4 for r in c.trace][:50]
            c.press("SW1", False)
            c.run(0.01)
            c.press("SW1", bounce_s=0.01)
            c.run(0.002)
            c.press("SW1", False)
            c.run(0.03)
            low[engine] = (sum(first), first[-1], c.trace[-1]["v"]["v(n_btn)"]["last"])
    assert abs(low["live"][0] - low["exact"][0]) <= 2 and low["live"][0] > 5, low
    assert not low["live"][1] and min(low["live"][2], low["exact"][2]) > 4, low


def test_the_tool_runs_live_and_says_so(saved):
    """cosimulate(engine='live'), watched nets included. Catches: the engine asked for dropped on the way, no word of what ran."""
    from test_cosim_tools import ask
    r = ask(path=AVR._board(), elf=AVR._elf("avr_loop", "atmega328p", 16_000_000), engine="live", watch=["RC", "POT"], set={"POT": 0.7}, run_s=0.1)
    try:
        assert r["circuit"]["engine"] == "live" and "RC" in r["volts"] and abs(r["volts"]["POT"]["last"] - 3.48) < 0.02, r
        json.dumps(ask(id=r["id"], run_s=0.05))
        r2 = ask(id=r["id"], circuit={"override": {"R3": "100k"}}, run_s=0.05)
        assert r2["circuit"]["engine"] == "live" and r2["t"] < 0.06, r2
    finally:
        ask(id=r["id"], close=True)


def test_an_stm32_reads_a_filtered_pwm(tmp_path, monkeypatch):
    """test_cosim_rc's board live: the ADC's mean and every slice's end against the exact solution, over a chip reset too.
    Catches: LiveCircuit.cs reading the timer or the pin's mode otherwise than decode_pin and timer_duty, the ADC not fed."""
    if not shutil.which("arm-none-eabi-gcc"):
        pytest.skip("no arm-none-eabi-gcc")
    try:
        R.renode_exe()
    except (FileNotFoundError, OSError) as e:
        pytest.skip(str(e))
    monkeypatch.setenv(L.SAVED_ENV, str(tmp_path / "baked"))
    elf = tmp_path / "rc.elf"
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m0", "-mthumb", "-Os", "-nostdlib", "-nostartfiles", "-Wl,--section-start=.vectors=0x08000000",
                    "-Wl,-Ttext=0x08000100", "-Wl,-Tbss=0x20000000", "-Wl,-evectors", str(Path(RC.HERE) / "firmware" / "stm32f072_rc.c"),
                    "-o", str(elf)], check=True, capture_output=True)
    (tmp_path / "pins.json").write_text(json.dumps({"mcu": "STM32F072C8T6", "sysclk_hz": 8000000, "pins": {
        "PA6": {"function": "TIM3_CH1", "label": "PWM"}, "PA0": {"function": "ADC_IN0", "label": "RC"}}}))
    with L.LiveCosim(RC._board(tmp_path), str(elf), str(tmp_path / "pins.json"), slice_s=1e-4, warm_up_s=0.01) as c:
        def adc():
            raw = c.bench.peek(c.symbols["adc"][0], 8)
            return int.from_bytes(raw[:4], "little"), int.from_bytes(raw[4:], "little")
        c.run(0.02)
        assert c.engine == "live", c.why_exact
        was, t0 = adc(), c.t
        c.run(0.1)
        now, got = adc(), c.rail("RC", since=t0)
        ends = c.trace.all()[200:, c.live.watch.index("v(n_rc)"), 0].reshape(-1, 10)
        c.restart_circuit(override={"R1": "20k"})           # in the same Renode, which has the first circuit's object
        c.run(0.05)
        slow = c.rail("RC", since=0.04)
        assert c.engine == "live" and abs(slow["max"] - slow["min"] - (got["max"] - got["min"]) / 2) < 0.04, (c.why_exact, slow, got)
    lo, hi = RC._ideal(0.35, 3.3, 1e-3, 1e-3)
    assert abs(got["mean"] - 0.35 * 3.3) < 0.01 and abs(got["min"] - lo) < 0.02 and abs(got["max"] - hi) < 0.02, (got, lo, hi)
    assert np.ptp(ends, axis=0).max() < 0.01, np.ptp(ends, axis=0)
    assert abs((now[0] - was[0]) / (now[1] - was[1]) / 4096 * 3.3 - 0.35 * 3.3) < 0.03, (was, now)


# of the run below, on the code before the live engine
WAS_MEANS = [[3.48, 3.1025, 0.1526], [3.4799, 3.4958, 0.0], [3.4801, 3.4894, 4.9992]]
WAS_READ = [[512, 476, 10], [712, 656, 10], [712, 725, 10], [712, 713, 10], [712, 705, 10], [712, 736, 10], [712, 690, 0], [712, 735, 0], [712, 708, 0]]


def test_an_exact_run_is_what_it_was_without_any_of_this(saved):
    """cosim.Cosim in a process of its own: the volts, serial lines and chip speed that it had before there was a live engine (recorded
    at 221ea64), and nothing of the baking is loaded. Catches: a change for the live engine that reaches the exact one."""
    code = f"""
import json, sys
sys.path[:0] = {[str(Path(kicad_mcp.__file__).parents[1]), str(Path(__file__).parent)]!r}
import kicad_mcp, test_fwsim_avr as AVR
from kicad_mcp.sim import cosim as C
with C.Cosim(AVR._board(), AVR._elf("avr_loop", "atmega328p", 16_000_000), warm_up_s=0.01) as c:
    c.stick("POT", 0.7); c.press("SW1", bounce_s=2e-3); c.run(0.05); c.press("SW1", False); c.run(0.03)
    means = [[sum(r["v"][n]["mean"] for r in c.trace[a:z]) / (z - a) for n in ("v(n_pot)", "v(n_rc)", "v(n_btn)")] for a, z in ((0, 60), (60, 100), (120, 160))]
    print(json.dumps([means, [x for _, x in c.lines_seen], c.bench.mips, [m for m in sys.modules if m.startswith(("kicad_mcp.bake", "kicad_mcp.sim.cosim_live"))]]))
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    means, lines, mips, loaded = json.loads(out.stdout.splitlines()[-1])
    assert loaded == [] and mips == 48
    assert np.allclose(means, WAS_MEANS, atol=2e-3), means
    assert np.allclose([[int(x) for x in ln.split()[1::2]] for ln in lines], WAS_READ, atol=4), lines    # pot, filter, switches
