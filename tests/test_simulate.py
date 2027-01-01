"""A schematic simulated with KiCad's ngspice gives the voltages circuit theory says: a resistor
divider's output is Vin * R2 / (R1 + R2) within 1%, an RC low-pass is 3 dB down at 1/(2 pi R C), and
hostile analysis parameters are refused with an error, never run.

ngspice runs in a child process (it can be initialised only once per process), so each case pays a
process start plus a kicad-cli netlist export: few seeds.
"""
from __future__ import annotations

import math

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.checks import simulate as M
from kicad_mcp.design.project import create_project

ALLOWED = (ValueError, KeyError, FileNotFoundError, TypeError)
_R = ["100", "470", "1k", "2.2k", "4.7k", "10k", "33k", "100k"]


def _val(s):
    return M._spice_value(s)


def _divider(work, n, vin, r1, r2, source="Simulation_SPICE:VDC", second="Device:R"):
    sch = create_project(str(work / f"d{n}"), "sim")["schematic"]
    SC.add_symbol(sch, source, 50, 50, value=vin)
    SC.add_symbol(sch, "Device:R", 80, 40, value=r1)
    SC.add_symbol(sch, second, 80, 70, value=r2)
    SC.label_pin(sch, "V1.1", "IN")
    SC.label_pin(sch, "R1.1", "IN")
    SC.label_pin(sch, "R1.2", "OUT")
    SC.label_pin(sch, f"{'R2' if second == 'Device:R' else 'C1'}.1", "OUT")
    SC.connect_power(sch, "V1.2", "GND")
    SC.connect_power(sch, f"{'R2' if second == 'Device:R' else 'C1'}.2", "GND")
    return sch


def _gen_divider(rng):
    return {"vin": rng.choice(["1", "3.3", "5", "12", "24", "0.5"]), "r1": rng.choice(_R), "r2": rng.choice(_R)}


def test_divider_matches_theory(work):
    n = [0]

    def f(c):
        n[0] += 1
        sch = _divider(work, n[0], c["vin"], c["r1"], c["r2"])
        return M.simulate(sch, "op", probes=["OUT", "/IN", "I(V1)"])

    def ref(c):
        return _val(c["vin"]) * _val(c["r2"]) / (_val(c["r1"]) + _val(c["r2"]))

    def close(got, want):
        return abs(got["nodes"]["OUT"] - want) <= 0.01 * abs(want)

    P.matches_reference(f, ref, _gen_divider, eq=close, seeds=range(4))


def test_two_nets_that_differ_by_their_slash_are_two(monkeypatch):
    """A local label OUT of the root sheet at 5 V x 3/4 beside a global OUT of another sheet at 5 V x 1/4: KiCad's nets /OUT and OUT. Catches: one given
    for both, and a probe that takes the other."""
    lines = [".title two", "V1 /IN 0 DC 5", "R1 /IN /OUT 1k", "R2 /OUT 0 3k", "R3 /IN OUT 3k", "R4 OUT 0 1k", ".end"]
    monkeypatch.setattr(M, "_netlist", lambda *a, **k: list(lines))
    sch = __file__
    got = M.simulate(sch, "op")["nodes"]
    assert abs(got["/OUT"] - 3.75) < 0.01 and abs(got["OUT"] - 1.25) < 0.01 and abs(got["IN"] - 5) < 0.01, got
    got = M.simulate(sch, "op", probes=["/OUT", "out", "/in"])["nodes"]
    assert abs(got["/OUT"] - 3.75) < 0.01 and abs(got["out"] - 1.25) < 0.01 and abs(got["/in"] - 5) < 0.01, got
    names = M.node_names(["t", "R1 /A A 1k", "R2 /B 0 1k"])
    assert names == {"/a": "/A", "a": "A", "b": "/B", "0": "0", "1k": "1k"}


def test_dc_sweep_monotonic(work):
    """Sweeping the source up never lowers the divider output, and ends at the op value."""
    sch = _divider(work, 0, "10", "1k", "3k")


    out = M.simulate(sch, "dc", {"source": "V1", "start": -5, "stop": 5, "step": 0.5}, probes=["OUT"],
                     plot_path=str(work / "dc.png"))
    ys, xs = out["vectors"]["OUT"], out["x"]["values"]
    assert len(xs) == 21 and (work / "dc.png").stat().st_size > 1000

    def at(v):
        i = min(range(len(xs)), key=lambda k: abs(xs[k] - v))
        return ys[i]

    P.monotonic(at, lambda rng: tuple(sorted((rng.uniform(-5, 5), rng.uniform(-5, 5)))), seeds=range(50))
    assert abs(ys[-1] - 3.75) < 0.01


def test_rc_lowpass_3db(work):
    """VSIN (ac=1) into 1k + 1u: |H| = -3.01 dB at fc = 159 Hz, and tran samples are downsampled."""
    sch = _divider(work, 0, "VSIN", "1k", "1u", source="Simulation_SPICE:VSIN", second="Device:C")
    fc = 1 / (2 * math.pi * 1e3 * 1e-6)
    out = M.simulate(sch, "ac", {"variation": "lin", "points": 3, "fstart": fc / 2, "fstop": fc * 1.5},
                     probes=["OUT"], plot_path=str(work / "ac.png"))
    mid = out["vectors"]["OUT"][1]
    assert abs(out["x"]["values"][1] - fc) < 0.5 and abs(mid + 3.0103) < 0.05, out
    assert abs(out["phase_deg"]["OUT"][1] + 45) < 0.5, out["phase_deg"]
    tr = M.simulate(sch, "tran", {"step": "10u", "stop": "5m"}, probes=["OUT"], max_points=50)
    assert len(tr["x"]["values"]) <= 50 and tr["total_points"] > 50
    assert f"max_points={tr['total_points']} gives them all" in tr["thinned"]
    assert max(abs(v) for v in tr["vectors"]["OUT"]) <= 1.0 + 1e-6  # low-pass never gains


def test_noise_total_matches_resistor_thermal_noise(work):
    """noise of R into C from a source with an AC value: the total output noise over the sweep is
    sqrt(4kTR*fc*(atan(f2/fc) - atan(f1/fc))) at 27 C, the spectrum flat below fc at sqrt(4kTR).
    Catches: only the spectrum plot read (no totals), the output node passed in capitals (libngspice
    then answers zero noise with no error), the source's name mangled."""
    sch = _divider(work, 0, "VSIN", "10k", "10n", source="Simulation_SPICE:VSIN", second="Device:C")
    out = M.simulate(sch, "noise", {"output": "/OUT", "source": "V1", "fstart": 1, "fstop": "100k", "points": 50})
    fc = 1 / (2 * math.pi * 10e3 * 10e-9)
    k, t = 1.380649e-23, 300.15
    want = math.sqrt(4 * k * t * 10e3 * fc * (math.atan(1e5 / fc) - math.atan(1 / fc)))
    assert abs(out["totals"]["onoise_total"] - want) <= 0.005 * want, (out["totals"], want)
    assert abs(out["vectors"]["onoise_spectrum"][0] - math.sqrt(4 * k * t * 10e3)) <= 0.005 * math.sqrt(4 * k * t * 10e3)


def _gen_hostile(rng):
    bad = rng.choice([
        {"analysis": "shell"}, {"analysis": "tran", "params": {"step": "1u; shell del *", "stop": "1m"}},
        {"analysis": "tran", "params": {"step": 0, "stop": "1m"}}, {"analysis": "tran", "params": {}},
        {"analysis": "tran", "params": {"step": "1p", "stop": "10"}},
        {"analysis": "ac", "params": {"fstart": "1meg", "fstop": "1"}},
        {"analysis": "ac", "params": {"points": True}}, {"analysis": "ac", "params": {"variation": "log"}},
        {"analysis": "dc", "params": {"source": "V1\nshell", "start": 0, "stop": 1, "step": 1}},
        {"analysis": "dc", "params": {"source": "V1", "start": 0, "stop": 1, "step": 0}},
        {"analysis": "op", "probes": "OUT"}, {"analysis": "op", "probes": ["NOPE"]},
        {"analysis": "op", "max_points": 1}, {"analysis": "op", "plot_path": "x.exe"},
        {"analysis": "op", "params": {"step": float("nan")}}, {"analysis": None},
        {"analysis": "op", "schematic": "missing.kicad_sch"}, {"analysis": "op", "timeout_s": -1},
        {"analysis": "tran", "params": {"step": float("inf"), "stop": 1}},
        {"analysis": "noise", "params": {"output": "OUT"}}, {"analysis": "noise", "params": {"source": "V1"}},
        {"analysis": "noise", "params": {"output": "OUT", "source": "V1; shell"}},
        {"analysis": "noise", "params": {"output": ["OUT", "IN", "X"], "source": "V1"}},
        {"analysis": "noise", "params": {"output": "NOPE", "source": "V1"}},
        {"analysis": "noise", "params": {"output": "OUT", "source": "R1"}},
    ])
    return bad


def test_values_written_with_the_letter_as_the_decimal_point(work):
    """Part values as they are printed on parts and BOMs (4k7, 0R47) read as the number they mean.
    Catches: 0R47 read as 0 (a sense resistor taken for a jumper), 4k7 read as 4k, R47 refused."""
    for text, want in (("4k7", 4700), ("0R47", 0.47), ("R47", 0.47), ("1M5", 1.5e6), ("4m7", 4.7e-3),
                       ("1n5", 1.5e-9), ("2u2", 2.2e-6), ("10k", 1e4), ("1M", 1e-3), ("0.47", 0.47)):
        assert math.isclose(_val(text), want, rel_tol=1e-9), (text, _val(text))


def test_hostile_input_never_crashes(work):
    sch = _divider(work, 0, "5", "1k", "1k")

    def f(c):
        c = dict(c)
        path = c.pop("schematic", sch)
        return M.simulate(path, **c)

    P.never_crashes(f, _gen_hostile, allowed=ALLOWED, seeds=range(30))


def test_parts_without_a_model_are_skipped_not_fatal(work):
    """metamorphic: a connector, test point or mounting hole on the circuit (parts with no SPICE
    model) doesn't change the divider's answer; simulate leaves them out and names them."""
    n = [0]
    extras = ["Connector_Generic:Conn_01x02", "Connector:TestPoint", "Mechanical:MountingHole",
              "Connector_Generic:Conn_01x03"]

    def gen(rng):
        c = _gen_divider(rng)
        c["extras"] = rng.sample(extras, rng.randint(1, 3))
        return c

    def run(c):
        n[0] += 1
        sch = _divider(work, f"x{n[0]}", c["vin"], c["r1"], c["r2"])
        refs = []
        for i, lib in enumerate(c["extras"]):
            r = SC.add_symbol(sch, lib, 120 + 15 * i, 60)
            refs.append(r["ref"])
            pins = [p["pin"] for p in SC.get_symbol_pins(sch, r["ref"])]
            for pin, net in zip(pins, ["OUT", "GND", "IN"]):
                if net == "GND":
                    SC.connect_power(sch, pin, "GND")
                else:
                    SC.label_pin(sch, pin, net)
        return M.simulate(sch, "op", probes=["OUT"]), refs

    def holds(c, out):
        r, refs = out
        want = _val(c["vin"]) * _val(c["r2"]) / (_val(c["r1"]) + _val(c["r2"]))
        assert abs(r["nodes"]["OUT"] - want) <= 0.01 * abs(want), (r["nodes"], want)
        skipped = set(r.get("skipped", []))
        assert set(refs) <= skipped, f"model-less parts {refs} not reported as skipped: {r.get('skipped')}"
        return True

    P.postcondition(run, gen, holds, seeds=range(4))


def test_cosim_finds_ngspice_beside_kicad_without_kicad_bin_set(work, monkeypatch):
    """Catches: co-simulation looking for KiCad's ngspice only when the KICAD_BIN environment variable is
    set. A plain Windows install sets none, so ngspice.dll beside kicad-cli was never found."""
    import os
    from kicad_mcp import app
    from kicad_mcp.sim import cosim_spice
    lib = work / ("ngspice.dll" if os.name == "nt" else "libngspice.so")
    lib.write_bytes(b"")
    monkeypatch.delenv("KICAD_BIN", raising=False)
    monkeypatch.delenv("NGSPICE_LIB", raising=False)
    monkeypatch.setattr(app, "KICAD_BIN", work)
    assert cosim_spice.ngspice_lib() == str(lib)


def test_ngspice_found_when_not_beside_kicad_cli(work, monkeypatch):
    """Catches: on Linux, KiCad's ngspice is the system's libngspice0 (/usr/lib/...), not a file beside
    kicad-cli in KICAD_BIN; looking only there failed every simulation with 'cannot load ngspice'."""
    import os

    import pytest
    if os.name == "nt":
        pytest.skip("Windows ships ngspice.dll beside kicad-cli")
    empty = work / "no_ngspice_here"
    empty.mkdir()
    monkeypatch.setattr(M, "KICAD_BIN", empty)
    sch = _divider(work, 99, "10", "1k", "1k")
    res = M.simulate(sch, "op", probes=["OUT"])
    assert abs(res["nodes"]["OUT"] - 5.0) < 0.05, res


def test_an_expression_names_a_net_as_probes_do(tmp_path):
    """V(CTRL) in a behavioural source is the net CTRL, which KiCad's netlist calls /CTRL; ngspice took it for a node of its
    own and the run ended in a singular matrix. A rail (+5V, without a slash) and a difference are read as well."""
    from kicad_mcp.design.netlist_design import design_from_netlist
    from kicad_mcp.checks.simulate import simulate
    text = """V1 Simulation_SPICE:VDC 2 R_0402
V2 Simulation_SPICE:VDC 5 R_0402
R1 R 1k 0402
B1 Simulation_SPICE:BSOURCE x R_0402 "Sim.Params=type=\\"B\\" model=\\"V = 3*V(CTRL) + V(+5V, ctrl)\\" lib=\\"\\""
CTRL: V1.1 R1.1
+5V: V2.1 R2.1
R2 R 1k 0402
OUT: B1.1 R3.1
R3 R 1k 0402
GND: V1.2 V2.2 R1.2 R2.2 R3.2 B1.2""".replace("R_0402", "Resistor_SMD:R_0402_1005Metric")
    d = design_from_netlist(str(tmp_path / "d"), "d", text, pcb=False)
    assert abs(simulate(d["sch"], "op")["nodes"]["OUT"] - 9) < 1e-6
