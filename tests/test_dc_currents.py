"""kicad_mcp/dc_currents.py against ngspice, on netlists written by hand.

Each circuit is run twice: as written, and with a 0 V source in series with every part whose current is
wanted (an ammeter: ngspice reports the current through a voltage source exactly). The currents worked out
from the first run's node voltages must equal the ammeters' to the solver's tolerance. The Kirchhoff test
must pass on a good result, and fail when a resistor is read at another value than the one that ran.
Needs ngspice (libngspice), not KiCad: simulate.py is loaded on its own."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1] / "kicad_mcp"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_alone", _ROOT / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DC = _load("dc_currents")
SIM = _load("simulate")
if SIM.KICAD_BIN is None:        # loaded alone: KiCad's folder only matters for ngspice.dll on Windows
    try:
        from kicad_mcp.app import KICAD_BIN as _BIN
    except Exception:            # noqa: BLE001 - no KiCad here: Linux and macOS load the system libngspice
        _BIN = Path(sys.executable).parent
    SIM.KICAD_BIN = _BIN
TOL = 1e-6          # relative, plus 1e-9 A: ngspice's own tolerances


def _op(lines):
    """ngspice op on a netlist: {name: {'re': [x]}}."""
    with tempfile.TemporaryDirectory() as d:
        try:
            return SIM._run_worker([".title t"] + lines + [".options rshunt=1e12", ".end"], "op", Path(d), 60)["vectors"]
        except RuntimeError as e:
            raise AssertionError(f"ngspice is needed for these tests (libngspice0 on Debian/Ubuntu): {e}") from e


def _solve(lines):
    volts, branch = DC.from_vectors(_op(lines))
    return DC.solve(DC.elements(lines), volts, branch)


def _ammeters(lines, parts):
    """The same circuit with 'VAM_<part> <its first node> <new node> 0' in series at each part's first
    terminal: {part: A into that terminal}."""
    out, meters = [], []
    for ln in lines:
        t = ln.split()
        if t and t[0] in parts:
            a = f"am_{t[0].lower()}"
            out.append(f"VAM_{t[0]} {t[1]} {a} 0")
            ln = " ".join([t[0], a] + t[2:])
            meters.append(t[0])
        out.append(ln)
    vecs = _op(out)
    return {p: vecs[f"vam_{p.lower()}#branch"]["re"][0] for p in meters}


def _close(a, b):
    return abs(a - b) <= 1e-9 + TOL * max(abs(a), abs(b))


DIODE = ["V1 a 0 DC 12", "R1 a b 1k", "R2 b 0 2k", "D1 b c dmod", "R3 c 0 1k", ".model dmod D(IS=1e-14 N=1)"]
NPN = ["VCC vcc 0 DC 5", "VB in 0 DC 2", "RB in base 10k", "RC vcc col 1k", "RE emit 0 100",
       "Q1 col base emit qmod", ".model qmod NPN(BF=100 IS=1e-15)"]
LEDS = ["V1 a 0 DC 5", "R1 a k 220", "D1 k 0 led", "D2 k 0 led", ".model led D(IS=1e-19 N=2 RS=5)"]


def test_currents_match_ammeters_through_a_diode():
    """D1's current is not given by ngspice; Kirchhoff at node b (R1 in, R2 out) gives it."""
    got = _solve(DIODE)
    ref = _ammeters(DIODE, {"D1", "R1", "R2", "R3"})
    for p in ("D1", "R1", "R2", "R3"):
        assert _close(got["currents"][p], ref[p]), (p, got["currents"][p], ref[p])
    assert got["how"]["D1"] == "kcl" and got["how"]["R1"] == "ohm"
    assert not got["kcl_failed"], got["kcl_failed"]


def test_transistor_terminal_currents_match_ammeters():
    """Q1's three terminal currents (into collector, base, emitter) each come from one node; they sum to 0."""
    got = _solve(NPN)
    q = got["currents"]["Q1"]
    with_meters = [ln.replace("Q1 col base emit", "Q1 qc qb qe") for ln in NPN] + \
        ["VAMC col qc 0", "VAMB base qb 0", "VAME emit qe 0"]
    vecs = _op(with_meters)
    ref = [vecs[f"vam{t}#branch"]["re"][0] for t in "cbe"]
    for a, b in zip(q, ref):
        assert _close(a, b), (q, ref)
    assert abs(sum(q)) <= 1e-9 + TOL * max(map(abs, q)), q
    assert q[0] > 0 and q[1] > 0 and q[2] < 0, q                 # an NPN conducting: in at C and B, out at E


def test_a_resistor_read_at_another_value_fails_kirchhoff():
    """The result is checked, not trusted: R2 read as 2.2k where 2k ran leaves node b not adding up."""
    volts, branch = DC.from_vectors(_op(DIODE))
    good = DC.solve(DC.elements(DIODE), volts, branch)
    assert "b" not in good["kcl"] or not good["kcl_failed"]
    wrong = DC.elements([ln.replace("R2 b 0 2k", "R2 b 0 2.2k") for ln in DIODE] +
                        ["D9 b 0 dmod"])                         # D9 never ran: a part with no model left in
    bad = DC.solve(wrong, volts, branch)
    assert "D9" in bad["unknown"] or bad["how"].get("D9") == "kcl"
    measured_only = DC.elements(["V1 a 0 DC 12", "R1 a b 1k", "R2 b 0 2.2k"])
    v2, b2 = DC.from_vectors(_op(["V1 a 0 DC 12", "R1 a b 1k", "R2 b 0 2k"]))
    res = DC.solve(measured_only, v2, b2)
    assert [f["node"] for f in res["kcl_failed"]] == ["b"], res


def test_two_parallel_unknowns_are_not_guessed():
    """Two LEDs on one node: Kirchhoff gives their sum, not each, so neither gets a current (no split by
    guess); the resistor feeding them is still known by Ohm's law."""
    got = _solve(LEDS)
    assert set(got["unknown"]) == {"D1", "D2"}, got
    ref = _ammeters(LEDS, {"R1"})
    assert _close(got["currents"]["R1"], ref["R1"])


def test_a_current_source_counts_as_measured():
    lines = ["I1 0 a DC 1m", "R1 a 0 4.7k"]
    got = _solve(lines)
    assert _close(got["currents"]["R1"], 1e-3) and not got["kcl_failed"], got


def test_token_values_are_read_as_ngspice_reads_them():
    assert DC.token_value("1Meg") == 1e6 and DC.token_value("1M") == 1e-3 and DC.token_value("4.7k") == 4700
    assert DC.token_value("4k7") is None and DC.token_value("R47") is None
