"""export_board_checks writes a test file that runs check_board on a board: it passes while the
board meets its intent.json and fails, naming the section, when an edit breaks the intent. It
records no values, so an intended edit that stays within the intent still passes.

Mistakes these catch: a file that passes on a broken board (a resistor edited out of range, a feed
rewired onto the sensed net), a file that fails a deliberate in-range edit (a snapshot creeping
back in), an export that writes a bad intent.

Each case builds a board, exports, runs the file in a child process (kicad-cli and ngspice): few seeds.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.generated_tests import circuit_tests as M
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

_n = [0]
_RAIL_V = {"+3V3": 3.3, "+5V": 5.0, "+12V": 12.0}
FP = "Resistor_SMD:R_0603_1608Metric"


def _board(work, c):
    """A divider from a rail into SENSE and an LED indicator, each rail and GND flagged as driven."""
    _n[0] += 1
    sch = create_project(str(work / f"b{_n[0]}"), "brd")["schematic"]
    SC.add_symbol(sch, "Device:R", 60.96, 60.96, ref="R1", value=c["r1"], footprint=FP)
    SC.add_symbol(sch, "Device:R", 60.96, 101.6, ref="R2", value=c["r2"], footprint=FP)
    SC.connect_power(sch, "R1.1", c["rail"])
    SC.label_pin(sch, "R1.2", "SENSE")
    SC.label_pin(sch, "R2.1", "SENSE")
    SC.connect_power(sch, "R2.2", "GND")
    SC.add_symbol(sch, "Device:R", 121.92, 60.96, ref="R3", value=c["r3"], footprint=FP)
    SC.add_symbol(sch, "Device:LED", 121.92, 101.6, ref="D1", value="RED")
    SC.connect_power(sch, "R3.1", c["rail"])
    SC.label_pin(sch, "R3.2", "LED_A")
    SC.label_pin(sch, "D1.2", "LED_A")
    SC.connect_power(sch, "D1.1", "GND")
    SC.add_power_flag(sch, "R1.1")
    SC.add_power_flag(sch, "R2.2")
    return sch


def _sense(c):
    from kicad_mcp.checks.simulate import _spice_value as v
    return _RAIL_V[c["rail"]] * v(c["r2"]) / (v(c["r1"]) + v(c["r2"]))


def _gen(rng):
    c = {"rail": rng.choice(list(_RAIL_V)), "r1": rng.choice(["10k", "22k", "47k"]),
         "r2": rng.choice(["10k", "22k", "47k"])}
    c["r3"] = {"+3V3": "100", "+5V": "330", "+12V": "2.2k"}[c["rail"]]      # 1k would burn 0.1 W in a 0603
    return c


def _intent(c):
    s = _sense(c)
    return {"nets": {"SENSE": [round(s * 0.9, 4), round(s * 1.1, 4)]}}


def _run(path):
    r = subprocess.run([sys.executable, "-I", str(path)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900,
                       cwd=str(Path(path).parent))
    return r.returncode, r.stdout + r.stderr


def test_exported_file_passes_on_its_board_and_names_the_section_that_breaks(work):
    """Mistake caught: a file that stays green after R2 is changed so SENSE leaves its range."""
    def f(c):
        sch = _board(work, c)
        out = M.export_board_checks(sch, intent=_intent(c), skip=["drawing"])
        first = _run(out["path"])
        SC.set_symbol_field(sch, "R2", "Value", "330")  # someone edits the divider
        return out, first, _run(out["path"])

    def holds(c, res):
        out, (code1, log1), (code2, log2) = res
        assert out["passed_now"] is None and not out["failures_now"], out     # no board yet, drawing skipped
        assert code1 == 0, f"the exported file fails on its own good board:\n{log1[-2500:]}"
        assert log1.strip().splitlines()[-1] == out["why_now"] and "Not checked: " in out["why_now"], log1[-1500:]
        assert code2 != 0, f"R2 changed to 330 and the file still passes:\n{log2[-1500:]}"
        assert "FAIL voltages" in log2 and "SENSE" in log2, log2[-1500:]

    P.postcondition(f, _gen, holds, seeds=range(2))


def test_an_edit_inside_the_intent_still_passes(work):
    """Mistake caught: recorded values creeping back in, so any edit fails. R1 and R2 both scaled
    by the same factor keep SENSE where it was: the file must stay green."""
    def f(c):
        sch = _board(work, c)
        out = M.export_board_checks(sch, intent=_intent(c), skip=["drawing"])
        from kicad_mcp.checks.simulate import _spice_value as v
        SC.set_symbol_field(sch, "R1", "Value", f"{v(c['r1']) * 2:g}")
        SC.set_symbol_field(sch, "R2", "Value", f"{v(c['r2']) * 2:g}")
        return _run(out["path"])

    def holds(c, res):
        code, log = res
        assert code == 0, f"an in-range edit failed the file:\n{log[-2000:]}"

    P.postcondition(f, _gen, holds, seeds=range(1))


def test_rewired_feed_fails_the_voltage_rule(work):
    """Mistake caught: the LED feed shorted onto the sensed net goes unnoticed."""
    c = {"rail": "+5V", "r1": "10k", "r2": "10k", "r3": "330"}
    sch = _board(work, c)
    out = M.export_board_checks(sch, intent=_intent(c), skip=["drawing"])
    assert _run(out["path"])[0] == 0
    SC.label_pin(sch, "R3.2", "SENSE")
    code, log = _run(out["path"])
    assert code != 0 and "FAIL voltages" in log, log[-1500:]


def test_export_refuses_a_bad_intent_before_writing(work):
    """Mistake caught: a typo in the intent written to disk and only found at CI time."""
    c = {"rail": "+5V", "r1": "10k", "r2": "10k", "r3": "330"}
    sch = _board(work, c)
    proj = Path(sch).parent

    def f(bad):
        return M.export_board_checks(sch, intent=bad)

    def gen(rng):
        return rng.choice([{"nets": {"NOPE": [1, 2]}}, {"nets": {"SENSE": "abc"}}, {"bogus": 1},
                           {"tolerance": {"R": "-5%"}}, {"rails": {"SENSE": {"min": 3, "max": 1}}}])

    P.never_crashes(f, gen, allowed=(ValueError, KeyError, TypeError), seeds=range(5))
    assert not (proj / "intent.json").exists(), "a refused intent was written"
    assert not (proj / "tests").exists() or not list((proj / "tests").glob("*.py")), "a file was written"


def test_exported_file_has_one_test_per_section_and_reads_intent_json(work):
    c = {"rail": "+12V", "r1": "47k", "r2": "10k", "r3": "1k"}
    sch = _board(work, c)
    out = M.export_board_checks(sch, intent=_intent(c))
    text = Path(out["path"]).read_text(encoding="utf-8")
    compile(text, out["path"], "exec")
    from kicad_mcp.checks.design_check import _SECTIONS as every_section  # the export must not drift from check_board
    assert out["tests"] == [f"test_{s}" for s in every_section]
    assert json.loads(Path(out["intent_path"]).read_text(encoding="utf-8")) == _intent(c)
    assert "RECORDED" not in text and "SENSE" not in text, "values must live in intent.json, not the file"
