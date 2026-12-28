"""The generated circuit properties bite: each runs on the gamepad's board as drawn, and each fails
once the mistake it exists for is planted in a copy of the board or its intent (catches).

Why: a generated check that passes on every board tests nothing. The mistakes are the ones a
USB-powered board makes: a data-line clamp rated below the strike, a regulator whose dropout
leaves the rail low on a weak port, too much capacitance on VBUS for USB's inrush limit, a motor's
flyback diode marked not fitted. Missing part data must show as missing, never as a pass, and an
ngspice run that stops early must never pass for a finished one.

Needs ngspice and kicad-cli; a missing tool skips the module.
"""
from __future__ import annotations

import atexit
import json
import math
import shutil
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.generated_tests import circuit_props as C
from quality import properties as P

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "gamepad-two-stick"


def _scratch_board() -> Path:
    """The example's board folder copied out of the repository: kicad-cli writes a .kicad_prl beside any
    project it reads."""
    tmp = Path(tempfile.mkdtemp(prefix="circuit_props_"))
    atexit.register(shutil.rmtree, tmp, True)
    return Path(shutil.copytree(EXAMPLE / "board", tmp / "board"))


BOARD = _scratch_board()
SEEDS = range(4)

pytestmark = pytest.mark.skipif(not (shutil.which("ngspice") and shutil.which("kicad-cli")),
                                reason="needs ngspice and kicad-cli")


def _intent(**parts):
    it = json.loads((BOARD / "intent.json").read_text(encoding="utf-8"))
    for ref, d in parts.items():
        it["parts"][ref] = {**it["parts"].get(ref, {}), **d}
    return it


def _copy(work, ref, old, new):
    """The board copied with one edit inside part ref's symbol (the first `old` after its Reference)."""
    shutil.copytree(BOARD, work / "board")
    sch = work / "board" / "gamepad.kicad_sch"
    lines = sch.read_text(encoding="utf-8").split("\n")
    at = next(i for i, ln in enumerate(lines) if f'(property "Reference" "{ref}"' in ln)
    hit = next(j for j in range(at - 12, at + 120) if old in lines[j])
    lines[hit] = lines[hit].replace(old, new)
    sch.write_text("\n".join(lines), encoding="utf-8")
    return str(sch)


def _run(sch=BOARD / "gamepad.kicad_sch", intent=None):
    res, info = C.circuit_layer(str(sch), intent if intent is not None else _intent(), seeds=SEEDS)
    return {r["name"]: r for r in res}, info


def test_the_board_as_drawn():
    rows, info = _run()
    failed = {n for n, r in rows.items() if r["passed"] is False}
    assert not failed, {n: rows[n].get("failure") for n in failed}
    for n in ("hot_plug_peak", "rails_in_range", "inrush_charge", "esd_on_data_lines", "nothing_lost", "deterministic"):
        assert rows[n]["passed"] is True, rows[n]
    # the motor has no datasheet: its properties are listed as missing data, not passed
    assert all(rows[f"M1_{p}"]["passed"] is None and "M1 r" in rows[f"M1_{p}"]["missing"]
               for p in ("start_keeps_rails", "flyback", "on_then_off"))
    assert {m["key"] for m in info["missing_data"] if m["part"] == "M1"} == {"r", "l"}
    assert info["not_modelled"]["M1"].startswith("no winding") and info["not_simulated"]


def test_catches_a_clamp_rated_below_the_strike():
    rows, _ = _run(intent=_intent(U2={"esd_kv": 4}))
    assert rows["esd_on_data_lines"]["passed"] is False
    assert "rated 4 kV, the strike is 8 kV" in rows["esd_on_data_lines"]["failure"]


def test_catches_a_line_the_clamp_does_not_hold(work):
    # the 100 nF at the clamp's VBUS pin left off: behind the fuse and R8 the strike's current has
    # nowhere low to go, and the data lines rise past the clamp's own rating (the clamp is fitted,
    # but it isn't what holds them). The board had exactly this once R8 went in, before C11.
    rows, _ = _run(_copy(work, "C11", "(dnp no)", "(dnp yes)"))
    assert rows["esd_on_data_lines"]["passed"] is False
    assert "highest clamping voltage of 17 V" in rows["esd_on_data_lines"]["failure"]


def test_catches_a_dropout_that_leaves_the_rail_low_on_a_weak_port():
    rows, _ = _run(intent=_intent(U3={"vdo": 1.5}))
    assert rows["rails_in_range"]["passed"] is False and "+3V3" in rows["rails_in_range"]["failure"]
    assert "shrunk to" in rows["rails_in_range"]["failure"]


def test_catches_a_rail_left_undamped_at_plug_in(work, monkeypatch):
    # R8 fitted as a short: plugging into a stiff 5.5 V port through a short cable rings +5V past
    # the XC6206's 7 V absolute maximum. The board as first drawn had this. The four cases drawn from
    # 1000000 on have no such port: the ends of the supply's range must be tried whatever is drawn.
    monkeypatch.setenv("PROPERTY_SEED_OFFSET", "1000000")
    rows, _ = _run(_copy(work, "R8", '"Value" "0.47"', '"Value" "0.001"'))
    assert rows["hot_plug_peak"]["passed"] is False
    assert "U3 v_abs" in rows["hot_plug_peak"]["failure"] and "shrunk to" in rows["hot_plug_peak"]["failure"]


def test_catches_too_much_capacitance_for_usb_inrush(work):
    rows, _ = _run(_copy(work, "C1", '"Value" "4.7u"', '"Value" "47u"'))
    assert rows["inrush_charge"]["passed"] is False and "USB allows 50" in rows["inrush_charge"]["failure"]


def test_catches_a_flyback_diode_marked_not_fitted(work):
    sch = _copy(work, "D3", "(dnp no)", "(dnp yes)")
    rows, info = _run(sch, _intent(M1={"r": 12.0, "l": 1e-4}))   # test figures for a coin motor
    assert info["not_modelled"]["D3"].startswith("marked do-not-populate")
    assert rows["M1_flyback"]["passed"] is False and "rated 30 V" in rows["M1_flyback"]["failure"]
    # with the diode fitted the same motor passes: the failure is the diode, not the test data
    rows, _ = _run(intent=_intent(M1={"r": 12.0, "l": 1e-4}))
    assert all(rows[f"M1_{p}"]["passed"] for p in ("start_keeps_rails", "flyback", "on_then_off"))


def test_the_tvs_model_passes_through_the_datasheets_clamp_points():
    """V(I) = Vbr + N Vt ln(I / Ibr) + Rs I (+ the steering diode's drop, for an array): figures made from a chosen N and Rs give
    those back, and the curve goes through both points. With one point N is 1 and Rs takes the rest.
    Catches: the drop on Rs with its sign turned, the wrong point used, log base 10, the typical breakdown for the highest."""
    vt = 0.02585        # 300 K

    def gen(rng):
        c = {"n": rng.uniform(1, 8), "rs": rng.uniform(0.05, 2), "vbr": rng.uniform(5, 30), "ibr": rng.choice([1e-3, 1e-2]),
             "i": sorted(rng.sample([1.0, 5.0, 16.0, 30.0], 2)), "steer": rng.random() < 0.5, "top": rng.random() < 0.5}
        return c

    def volts(c, i, n, rs):
        return c["vbr"] + n * vt * math.log(i / c["ibr"]) + rs * i + (0.8 + vt * math.log(i / 0.01) if c["steer"] else 0)

    def check(c):
        m = {"vbr": c["vbr"] - (1 if c["top"] else 0), "vbr_i": c["ibr"], "vf": 0.8, "vf_i": 0.01, "steer": c["steer"],
             **({"vbr_max": c["vbr"]} if c["top"] else {})}
        points = [(i, volts(c, i, c["n"], c["rs"])) for i in c["i"]]
        n, rs = C._fit_tvs({**m, "clamp": points[::-1]})
        assert abs(n - c["n"]) < 1e-6 and abs(rs - c["rs"]) < 1e-6, (n, rs)
        i, v = points[1]
        n, rs = C._fit_tvs({**m, "clamp": [(i, v)]})
        assert n == 1 and abs(volts(c, i, 1, rs) - v) < 1e-9, (n, rs)
    P.for_all(gen, check, seeds=range(60))


def test_a_clamp_without_figures_is_left_out_by_name_and_nothing_clamps():
    it = _intent()
    del it["parts"]["U2"]
    rows, info = _run(intent=it)
    assert "nothing clamps" in info["not_modelled"]["U2"]
    assert rows["esd_on_data_lines"]["passed"] is not True


def test_a_simulation_cut_short_is_never_a_result(monkeypatch):
    # rshunt 1e12 leaves the switch's drain (its motor unmodelled) to the junctions alone: cold,
    # ngspice gives up part way. The partial waveform must raise, not be measured.
    monkeypatch.setattr(C, "_MODELS", C._MODELS[:-1] + [".options rshunt=1e12"])
    from kicad_mcp.checks.design_check import load_intent
    B = C.Board(str(BOARD / "gamepad.kicad_sch"), load_intent(_intent(), str(BOARD / "gamepad.kicad_sch")))
    with pytest.raises(RuntimeError, match="couldn't converge"):
        C.hot(B, [(("temp", -20.0),)])



def test_one_tool_runs_the_layers_and_names_each_rows_template_and_mistake():
    from kicad_mcp.generated_tests.property_tests import property_tests
    with pytest.raises(ValueError, match="layers"):
        property_tests(str(BOARD), layers=["bench"])
    out = property_tests(str(BOARD), layers=["circuit"], seeds=4)
    assert out["rows"] and all(r["layer"] == "circuit" and r["template"] and r["catches"] for r in out["rows"])
    assert out["by_layer"]["circuit"]["failed"] == 0 and out["passed"] is not False
    assert any(m.startswith("M1 r") for m in out["missing_data"]) and out["not_simulated"]
    assert out["after_manufacturing"]["built"] is False


WORST_PLUG = (("vbus", 5.5), ("cable_l", 1.5e-6), ("cable_r", 0.1), ("load", 0.1))


def _add(B, ref, lib, pinfn, data, desc=""):
    """A two-pin part placed between two of the board's nets, with its datasheet figures."""
    nets = list(pinfn.values())
    B.parts[ref] = {"lib": lib, "value": "~", "fields": {"Description": desc}, "pinfn": pinfn,
                    "pins": {"1": {"net": nets[0]}, "2": {"net": nets[1]}}}
    if data:
        B.it["parts"][ref] = data
    B._classify(ref, B.parts[ref])


def _clamp_board(**d99):
    """The board with a two-pin clamp D99 from +5V to GND (figures d99) and the damping resistor R8
    shorted: the board as it was before R8, which rang +5V past the regulator's 7 V."""
    from kicad_mcp.checks.design_check import load_intent
    sch = str(BOARD / "gamepad.kicad_sch")
    B = C.Board(sch, load_intent(_intent(), sch))
    _add(B, "D99", "Device:D_Zener", {"K": "/+5V", "A": "GND"}, d99)
    B.models["R8"]["value"] = 1e-3
    return B


def test_a_two_pin_clamp_holds_the_rail_only_when_its_breakdown_is_low_enough():
    """Catches: a zener or TVS across a rail drawn as an open (the spike passes), or modelled at
    its lowest breakdown (a part at the top of its range clamps later, and that is the part a
    board may get). SMF5.0A's datasheet range (6.4 to 7.0 V at 10 mA, 9.2 V at 21.7 A) leaves
    +5V over 7 V at its highest breakdown; that is why the board damps the spike with R8 instead."""
    bare = C.hot(_clamp_board(), [WORST_PLUG])[0]["peak"]["+5V"]
    assert bare > 7.0, bare   # nothing on the rail, R8 shorted: the old finding comes back
    low = C.hot(_clamp_board(vbr=5.6, vbr_max=5.9, vbr_i=0.01, clamp=[[5.0, 6.3]]), [WORST_PLUG])[0]["peak"]["+5V"]
    assert low < 7.0 < bare, (low, bare)
    smf = _clamp_board(vbr=6.4, vbr_max=7.0, vbr_i=0.01, clamp=[[21.74, 9.2]])
    top = C.hot(smf, [WORST_PLUG + (("tol", "D99", 1.0),)])[0]["peak"]["+5V"]
    bottom = C.hot(smf, [WORST_PLUG + (("tol", "D99", -1.0),)])[0]["peak"]["+5V"]
    assert bottom < top and top > 7.0, (bottom, top)


def test_a_two_pin_clamp_without_its_whole_range_or_both_ways_is_left_out_by_name():
    """Catches: a clamp modelled at its lowest breakdown when the datasheet's highest is missing
    (it would clamp earlier than the part a board may get, and pass), and a bidirectional part
    drawn as a one-way zener. Left out errs harsh (nothing clamps), so it never blocks the rows."""
    B = _clamp_board()
    assert "clamps nothing" in B.left_out["D99"] and "D99" not in B.models
    assert {m["key"] for m in B.missing if m["part"] == "D99"} == {"vbr", "vbr_max", "clamp"}
    assert not [m for m in B.missing if m["part"] == "D99" and not m.get("note")]
    B = _clamp_board(vbr=5.6, clamp=[[5.0, 6.3]])
    assert "no vbr_max" in B.left_out["D99"] and "D99" not in B.models
    for ref, lib, pinfn, desc in (("D98", "Device:D_TVS", {"A1": "/+5V", "A2": "GND"}, ""),
                                  ("D97", "Device:D", {"K": "/+5V", "A": "GND"}, "Bi-directional TVS diode")):
        _add(B, ref, lib, pinfn, {"vbr": 6.4, "vbr_max": 7.0, "clamp": [[20.0, 9.2]]}, desc)
        assert "bidirectional" in B.left_out[ref], ref
    _add(B, "D96", "Device:D", {"K": "/+5V", "A": "GND"}, {"vbr": 6.4, "vbr_max": 7.0, "clamp": [[20.0, 9.2]]},
         "unidirectional TVS diode")
    assert B.models["D96"]["kind"] == "tvs" and (B.models["D96"]["vbus"], B.models["D96"]["gnd"]) == ("+5V", "GND")


def test_a_two_pin_clamp_on_a_data_line_counts_for_the_strike(monkeypatch):
    """Catches: a single-line TVS on D+ / D- simulated but not counted, so the strike row says
    nothing clamps the line, or counted without an ESD rating."""
    from kicad_mcp.checks.design_check import load_intent
    sch = str(BOARD / "gamepad.kicad_sch")
    it = _intent()
    B = C.Board(sch, load_intent(it, sch))
    del B.models["U2"]   # the array off; a single-line clamp on each line instead
    for ref, net in (("D95", "/USB_DP"), ("D94", "/USB_DM")):
        _add(B, ref, "Device:D_Zener", {"K": net, "A": "GND"}, {"vbr": 6.0, "vbr_max": 7.0, "clamp": [[10.0, 11.0]]})
    monkeypatch.setattr(C, "Board", lambda *_: B)
    rows = {r["name"]: r for r in C.circuit_layer(sch, it, seeds=range(1))[0]}
    assert "has no ESD rating" in rows["esd_on_data_lines"]["failure"], rows["esd_on_data_lines"]


def test_a_part_added_to_one_check_is_not_on_the_next():
    """Catches: the cached netlist shared between checks, so a part one check adds (as the clamp
    tests do, or a what-if) quietly sits on every board built after it."""
    _clamp_board(vbr=5.6, clamp=[[5.0, 6.3]])
    from kicad_mcp.checks.design_check import load_intent
    sch = str(BOARD / "gamepad.kicad_sch")
    B = C.Board(sch, load_intent(_intent(), sch))
    assert "D99" not in B.parts and "D99" not in B.models
