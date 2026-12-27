"""simulate()'s figures against circuit theory: an RC low-pass, a divider, a pulse and an RLC, drawn with the tools, run by ngspice."""
from __future__ import annotations

import asyncio
import json
import math

import numpy as np
import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.checks import spice_measure as MEAS
from kicad_mcp.checks import spice_study as S
from kicad_mcp.app import mcp
from kicad_mcp.design.project import create_project
from plain_answer import plain


def simulate(sch: str, analysis: str, params: dict | None = None, **more) -> dict:
    got = asyncio.run(mcp.call_tool("simulate", {"schematic_path": sch, "analysis": analysis, "params": params or {}, **more}))
    return plain(json.loads("".join(b.text for b in got)))


def refused(*a, **k) -> str:
    with pytest.raises(Exception) as e:
        simulate(*a, **k)
    return str(e.value)


def two_parts(work, source: str, vin: str, second: str, r1: str, x: str) -> str:
    """V1 - R1 - OUT - second part - GND"""
    ref = {"Device:R": "R2", "Device:C": "C1", "Device:D": "D1"}[second]
    sch = create_project(str(work / "p"), "sim")["schematic"]
    SC.add_symbol(sch, source, 50, 50, value=vin)
    SC.add_symbol(sch, "Device:R", 80, 40, value=r1)
    SC.add_symbol(sch, second, 80, 70, value=x)
    a, b = ("2", "1") if ref == "D1" else ("1", "2")        # a diode's pin 1 is its cathode
    for pin, net in (("V1.1", "IN"), ("R1.1", "IN"), ("R1.2", "OUT"), (f"{ref}.{a}", "OUT")):
        SC.label_pin(sch, pin, net)
    for pin in ("V1.2", f"{ref}.{b}"):
        SC.connect_power(sch, pin, "GND")
    return sch


def test_ac_figures_of_a_low_pass(work):
    sch = two_parts(work, "Simulation_SPICE:VSIN", "1", "Device:C", "1k", "1u")
    f0 = 1 / (2 * math.pi * 1e3 * 1e-6)
    r = simulate(sch, "ac", {"fstart": 1, "fstop": "100k", "points": 50},
                 measure=["bandwidth(OUT)", f"gain(OUT, {f0})", f"phase(OUT, {f0})", "peak(IN-OUT)", "low_cut(IN-OUT)"])
    m = r["measure"]
    assert m["bandwidth(OUT)"] == pytest.approx(f0, rel=1e-3)
    assert m[f"gain(OUT, {f0})"] == pytest.approx(-10 * math.log10(2), abs=0.01) and m[f"phase(OUT, {f0})"] == pytest.approx(-45, abs=0.05)
    assert m["peak(IN-OUT)"] == pytest.approx(0, abs=0.01) and m["low_cut(IN-OUT)"] == pytest.approx(f0, rel=1e-3)    # the high-pass across R1
    assert "vectors" not in r and "netlist" not in r                    # figures are asked for instead of curves


def test_values_are_varied_in_every_combination(work):
    sch = two_parts(work, "Simulation_SPICE:VSIN", "1", "Device:C", "1k", "1u")
    r = simulate(sch, "ac", {"fstart": 0.1, "fstop": "100k", "points": 50}, measure=["bandwidth(OUT)"],
                 vary={"parts": {"R1": ["1k", "2k"], "c1": ["1u", "4u"]}})
    assert r["runs"] == 4
    for row in r["each"]:
        assert row["bandwidth(OUT)"] == pytest.approx(1 / (2 * math.pi * row["R1"] * row["C1"]), rel=1e-3)
    s = r["spread"]["bandwidth(OUT)"]
    assert s["min_at"] == {"R1": 2000, "C1": 4e-6} and s["max_at"] == {"R1": 1000, "C1": 1e-6}
    assert "no part 'R9'" in refused(sch, "op", vary={"parts": {"R9": ["1k"]}})
    assert "needs measure" in refused(sch, "tran", {"step": "10u", "stop": "1m"}, vary={"temp": [0]})


def test_tolerances_spread_a_divider_as_theory_says(work):
    """Two equal resistors, each anywhere within 5 %. Catches: normal instead of uniform values, both parts given the same one."""
    sch = two_parts(work, "Simulation_SPICE:VDC", "5", "Device:R", "10k", "10k")
    r = simulate(sch, "op", probes=["OUT"], vary={"tolerance": {"R*": "5%"}, "runs": 400, "seed": 3})
    s = r["spread"]["OUT"]
    assert r["nodes"]["OUT"] == pytest.approx(2.5) and s["runs"] == 400 and "each" not in r
    low, high = 5 * 0.95 / 2.0, 5 * 1.05 / 2.0
    assert low <= s["min"] < 2.43 and 2.57 < s["max"] <= high
    one = 5 / 4 * 0.05 / math.sqrt(3)               # each resistor moves it by V/4 of its own share
    assert s["sd"] == pytest.approx(one * math.sqrt(2), rel=0.1)
    at = s["min_at"]
    assert 5 * at["R2"] / (at["R1"] + at["R2"]) == pytest.approx(s["min"], rel=1e-4)
    again = simulate(sch, "op", probes=["OUT"], vary={"tolerance": {"R*": "5%"}, "runs": 400, "seed": 3})
    assert again["spread"] == r["spread"]


def test_temperature_reaches_the_diode(work):
    """About -2 mV per degree at the junction; catches a temperature that only the first run takes."""
    sch = two_parts(work, "Simulation_SPICE:VDC", "5", "Device:D", "10k", "D")
    r = simulate(sch, "op", probes=["OUT"], vary={"temp": [0, 50, 100]})
    v = [row["OUT"] for row in r["each"]]
    assert 0 < v[0] < 1 and all(-0.0035 < (b - a) / 50 < -0.001 for a, b in zip(v, v[1:])), v


def test_transfer_sensitivity_and_poles(work):
    div = two_parts(work, "Simulation_SPICE:VDC", "5", "Device:R", "10k", "30k")
    t = simulate(div, "tf", {"output": "OUT", "source": "V1"})
    assert (t["gain"], t["output_ohm"], t["input_ohm"]) == pytest.approx((0.75, 7500, 40000))
    rows = {p["part"]: p for p in simulate(div, "sens", {"output": "OUT"})["parts"]}
    assert rows["V1"]["per_1_percent"] == pytest.approx(0.0375) and rows["R1"]["per_unit"] == pytest.approx(-5 * 30e3 / 40e3 ** 2, rel=1e-3)
    assert "no node" in refused(div, "tf", {"output": "OUTT", "source": "V1"})
    assert "takes params" in refused(div, "pz", {"output": "OUT"})


def test_the_pole_of_a_low_pass(work):
    sch = two_parts(work, "Simulation_SPICE:VSIN", "1", "Device:C", "1k", "1u")
    r = simulate(sch, "pz", {"input": "IN", "output": "OUT"})
    assert [p["hz"] for p in r["poles"]] == [pytest.approx(159.155, rel=1e-4)] and r["zeros"] == []


def test_time_figures_of_a_sine_through_the_low_pass(work):
    sch = two_parts(work, "Simulation_SPICE:VSIN", "1", "Device:C", "1k", "100n")
    r = simulate(sch, "tran", {"step": "2u", "stop": "10m"},
                 measure=["freq(IN)", "rms(IN, from=1m, to=9m)", "pp(OUT)", "thd(OUT, 1k)", "duty(IN)", "cross(IN, 5)"])["measure"]
    assert r["freq(IN)"] == pytest.approx(1000, rel=1e-3) and r["duty(IN)"] == pytest.approx(50, abs=0.2)
    assert r["rms(IN, from=1m, to=9m)"] == pytest.approx(1 / math.sqrt(2), rel=2e-3)
    assert r["pp(OUT)"] == pytest.approx(2 / math.hypot(1, 2 * math.pi * 0.1), rel=0.06)       # and the start's transient
    assert r["thd(OUT, 1k)"] < 0.3
    assert r["cross(IN, 5)"] == "it never passes 5"                         # a figure that isn't there is said, the others stay


# ------------------------------------------------------------------------------------- the figures alone
T = np.linspace(0, 10e-3, 20001)


def fig(text: str, y, analysis="tran", x=T) -> float:
    return MEAS.measure(text, analysis, x, {"X": np.asarray(y)})


def test_a_run_that_stops_early_gives_no_figures():
    """One set of values makes ngspice give up at 20 us of 5 ms. Catches: figures of what it got to, among those of whole runs."""
    from kicad_mcp.checks.simulate import _whole_run
    whole, cut = {"time": {"re": [0.0, 5e-3]}}, {"time": {"re": [0.0, 2e-5]}}
    said = ["stderr doAnalyses: TRAN:  Timestep too small"]
    res = {"runs": [whole, cut, {"error": "no plot"}, whole], "logs": [[], said, said, said]}
    _whole_run("tran 10u 5m", res)
    assert res["runs"][0] == res["runs"][3] == whole and res["runs"][2] == {"error": "no plot"}
    assert "stopped at 2e-05 s of 0.005 s" in res["runs"][1]["error"] and "too small" in res["runs"][1]["error"]
    with pytest.raises(RuntimeError, match="couldn't converge"):    # the values as drawn
        _whole_run("tran 10u 5m", {"runs": [cut, whole], "logs": [said, []]})


def test_figures_of_a_step_response():
    y = 1 - np.exp(-T / 1e-3)
    assert fig("rise(X)", y) == pytest.approx(1e-3 * math.log(9), rel=1e-3)
    assert fig("settle(X)", y) == pytest.approx(1e-3 * math.log(100), rel=2e-3)
    assert fig("fall(X)", 1 - y) == pytest.approx(1e-3 * math.log(9), rel=1e-3)
    assert fig("cross(X, 0.5)", y) == pytest.approx(1e-3 * math.log(2), rel=1e-4)
    assert fig("overshoot(X)", y) == 0
    z, w = 0.3, 2 * math.pi * 1e3                   # a second-order step: overshoot exp(-pi z / sqrt(1 - z^2))
    d = math.sqrt(1 - z * z)
    ring = 1 - np.exp(-z * w * T) * (np.cos(w * d * T) + z / d * np.sin(w * d * T))
    late = np.flatnonzero(ring >= 0.9)[0], np.flatnonzero(ring >= 0.1)[0]
    assert fig("rise(X)", ring) == pytest.approx(T[late[0]] - T[late[1]], abs=1e-6)         # to the final value, not to the peak
    assert fig("overshoot(X)", ring) == pytest.approx(100 * math.exp(-math.pi * z / d), rel=1e-3)
    assert fig("overshoot(X)", 5 - ring) == pytest.approx(100 * math.exp(-math.pi * z / d), rel=1e-3)      # downwards too


def test_distortion_and_duty():
    s = 2 * math.pi * 1e3 * T
    assert fig("thd(X)", np.sin(s) + 0.1 * np.sin(3 * s)) == pytest.approx(10, rel=1e-3)
    assert fig("thd(X, 1k)", 2 + np.sin(s) + 0.03 * np.sin(2 * s) + 0.04 * np.sin(5 * s)) == pytest.approx(5, rel=1e-3)
    assert fig("duty(X)", (T * 1e3 % 1 < 0.2) * 3.3) == pytest.approx(20, abs=0.6)
    with pytest.raises(ValueError, match="less than one period"):
        fig("thd(X, 10)", np.sin(s))


def test_margins_of_a_loop():
    f = np.logspace(0, 7, 1401)
    g = 1e3 / ((1 + 1j * f / 10) * (1 + 1j * f / 1e4) * (1 + 1j * f / 1e5))
    unity = fig("unity(X)", g, "ac", f)
    assert abs(1e3 / ((1 + 1j * unity / 10) * (1 + 1j * unity / 1e4) * (1 + 1j * unity / 1e5))) == pytest.approx(1, rel=1e-3)
    pm = 180 - math.degrees(math.atan(unity / 10) + math.atan(unity / 1e4) + math.atan(unity / 1e5))
    assert fig("phase_margin(X)", g, "ac", f) == pytest.approx(pm, abs=0.05)
    assert fig("gain_margin(X)", g, "ac", f) == pytest.approx(-20 * math.log10(1e3 / ((1e4 + 1e5 + 10) * (1 / 10 + 1 / 1e4 + 1 / 1e5) - 1)), abs=0.1)


@pytest.mark.parametrize("text", ["rise", "rise()", "rise(X, Y, Z)", "gain(X)", "nonsense(X)", "rise(X); quit", "at(X)"])
def test_what_is_no_measurement_is_refused_with_the_list(text):
    with pytest.raises(ValueError, match="measure"):
        MEAS.parse(text, "tran" if "gain" not in text else "ac")


def test_values_are_read_as_a_schematic_writes_them(work):
    """1M is a million ohms on the drawing and in vary. Catches: SPICE's own rule (M is milli) for one of the two, a value cut at
    the first character it doesn't know ('4,7k' as 4)."""
    have = {"R1": 1e3, "C1": 1e-6}
    said = {"1M": 1e6, "1MΩ": 1e6, "10 k": 1e4, "4,7k": 4700, "4k7": 4700, "1meg": 1e6}
    assert [r["R1"] for r in S.plan({"R1": list(said)}, have)[0]] == list(said.values())
    assert [r["C1"] for r in S.plan({"C1": ["100 n", "1µ", 2.2e-6]}, have)[0]] == pytest.approx([1e-7, 1e-6, 2.2e-6])
    for bad in ("abc", "", "1,2,3k", None, float("nan"), True):
        with pytest.raises(ValueError):
            S.plan({"R1": [bad]}, have)
    f = np.logspace(0, 9, 901)
    h = 1 / (1 + 1j * f / 1e6)
    for text in ("gain(X, 1M)", "gain(X, 1 MHz)", "gain(X, 1000k)", "gain(X, 1e6)"):
        assert fig(text, h, "ac", f) == pytest.approx(-3.01, abs=0.01), text
    assert fig("cross(X, -0.5)", np.linspace(0, -1, 20001)) == pytest.approx(5e-3)
    for text in ("gain(X, 1mhz)", "gain(X, much)"):         # milli or mega?
        with pytest.raises(ValueError, match="is not a number"):
            MEAS.parse(text, "ac")
    assert [MEAS.number(t) for t in ("1ms", "10us", "10 µs", "2s", "0.5 s", "1khz", "2.2kHz")] == pytest.approx([1e-3, 1e-5, 1e-5, 2, 0.5, 1e3, 2.2e3])
    assert MEAS.parse("avg(X, from=1ms, to=2 ms)", "tran")[2] == {"from": 1e-3, "to": 2e-3}
    assert S.plan({"R_S1": ["1k"]}, {"R_S1": 5.0})[0] == [{"R_S1": 1000}]
    sch = two_parts(work, "Simulation_SPICE:VDC", "5", "Device:R", "1M", "1M")
    r = simulate(sch, "op", probes=["OUT"], vary={"parts": {"R1": ["1M", "3M"]}})
    assert [row["OUT"] for row in r["each"]] == pytest.approx([2.5, 1.25], rel=1e-3) and r["nodes"]["OUT"] == pytest.approx(2.5, rel=1e-3)


def test_a_source_with_a_waveform_has_no_value_to_vary_in_a_transient(work):
    sch = two_parts(work, "Simulation_SPICE:VSIN", "1", "Device:C", "1k", "1u")
    assert "sources without a waveform" in refused(sch, "tran", {"step": "10u", "stop": "1m"}, measure=["max(OUT)"], vary={"V1": [1, 2]})


def test_a_plan_has_limits():
    have = {"R1": 1e3, "R2": 2e3, "V1": 5.0}
    assert S.plan({"parts": {"r1": ["1k", "2k"]}, "temp": [0, 50, 100]}, have)[0][5] == {"R1": 2000, "temp": 100}
    for bad in ({}, {"part": {}}, {"parts": {"R1": []}}, {"temp": [-400]}, {"tolerance": {"R*": "200%"}}, {"temp": [1], "runs": 5},
                {"tolerance": {"R*": "1%"}, "runs": 10 ** 9}, {"tolerance": {"R*": "1%"}, "runs": 1.5}):
        with pytest.raises(ValueError):
            S.plan(bad, have)
    assert S._change("V1", 3.0) == "alter v1 dc = 3.0" and S._change("temp", 85.0) == "set temp=85.0"


def test_the_short_forms_mean_the_same():
    have = {"R1": 1e3, "R2": 2e3}
    assert S.plan({"r1": ["1k", "2k"], "temp": [0]}, have) == S.plan({"parts": {"R1": ["1k", "2k"]}, "temp": [0]}, have)
    from kicad_mcp.checks.simulate import _analysis_cmd
    assert _analysis_cmd("ac", {"start": 10, "stop": "1meg"}) == _analysis_cmd("ac", {"fstart": 10, "fstop": "1meg"})
