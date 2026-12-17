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

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import circuit_props as C

BOARD = Path(__file__).resolve().parent.parent / "examples" / "gamepad-two-stick" / "board"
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
    # Open finding, left failing on purpose until the board changes: plugging into a stiff 5.5 V port
    # through a short cable rings +5V past the XC6206's 7 V absolute maximum (no damping on VBUS).
    assert failed == {"hot_plug_peak"}, {n: rows[n].get("failure") for n in failed}
    assert "U3 v_abs" in rows["hot_plug_peak"]["failure"] and "shrunk to" in rows["hot_plug_peak"]["failure"]
    for n in ("rails_in_range", "inrush_charge", "esd_on_data_lines", "nothing_lost", "deterministic"):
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


def test_catches_a_line_the_clamp_does_not_hold():
    # a 20 ohm fuse between VBUS and the board: the strike's current has nowhere low to go, and the
    # data lines rise past the clamp's own rating (the clamp is fitted, but it isn't what holds them)
    rows, _ = _run(intent=_intent(F1={"r": 20.0}))
    assert rows["esd_on_data_lines"]["passed"] is False
    assert "highest clamping voltage of 17 V" in rows["esd_on_data_lines"]["failure"]


def test_catches_a_dropout_that_leaves_the_rail_low_on_a_weak_port():
    rows, _ = _run(intent=_intent(U3={"vdo": 1.5}))
    assert rows["rails_in_range"]["passed"] is False and "+3V3" in rows["rails_in_range"]["failure"]
    assert "shrunk to" in rows["rails_in_range"]["failure"]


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
    from kicad_mcp.design_check import load_intent
    B = C.Board(str(BOARD / "gamepad.kicad_sch"), load_intent(_intent(), str(BOARD / "gamepad.kicad_sch")))
    with pytest.raises(RuntimeError, match="couldn't converge"):
        C.hot(B, [(("temp", -20.0),)])



def test_one_tool_runs_the_layers_and_names_each_rows_template_and_mistake():
    from kicad_mcp.property_tests import property_tests
    with pytest.raises(ValueError, match="layers"):
        property_tests(str(BOARD), layers=["bench"])
    out = property_tests(str(BOARD), layers=["circuit"], seeds=4)
    assert out["rows"] and all(r["layer"] == "circuit" and r["template"] and r["catches"] for r in out["rows"])
    assert out["by_layer"]["circuit"]["failed"] == 1 and out["passed"] is False   # the open hot-plug finding
    assert any(m.startswith("M1 r") for m in out["missing_data"]) and out["not_simulated"]
    assert out["after_manufacturing"]["built"] is False
