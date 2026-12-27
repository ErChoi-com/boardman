"""The layout of a chip of the user's own: what LibreLane measured is told as it is, and a fault in a layout is found.

A layout check that says "passed" is only worth something if it fails on a broken layout, so a real layout is broken three ways:
two pieces of metal too close, a wire taken out, a gate changed. Each must be told by the check that is for it. Those need
LibreLane and its GF180MCU kit (LIBRELANE and PDK_ROOT, docs/own-chips.md) and run in CI's own job "chip layout". The others
need only Verilator.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.silicon import check as C
from kicad_mcp.silicon import layout as L
from kicad_mcp.silicon.build import _find, build
from kicad_mcp.silicon.description import load
from kicad_mcp.verdict import verdict

CHIPS = Path(__file__).resolve().parent.parent / "examples" / "chips"
CLEAN = {metric: 0 for metric, _ in L.CHECKS.values()}
PLANT = """import json, sys
import klayout.db as db
state, out = json.load(open(sys.argv[1])), sys.argv[2]
ly = db.Layout(); ly.read(state["gds"])
top, metal2, b = ly.top_cell(), ly.layer(36, 0), ly.top_cell().bbox()
um = lambda v: int(round(v / ly.dbu))
for i in range(2):          # two squares of metal 2, 0.1 um apart where the kit wants 0.28
    x, y = b.right - um(8 - 1.1 * i), b.top - um(3)
    top.shapes(metal2).insert(db.Box(x, y, x + um(1), y + um(1)))
ly.write(out)
"""


def _installed() -> bool:
    try:
        return bool(L._kit() and _find("LIBRELANE", ("librelane",)))
    except FileNotFoundError:
        return False


real = pytest.mark.skipif(not _installed(), reason="LibreLane or its chip kit isn't here: CI's job 'chip layout' has them")


def _told(monkeypatch, work: Path, metrics: dict | None, gates: dict | None = None, error: str = "") -> dict:
    """What lay_out says when LibreLane measured this (None: it stopped with `error` before it had a layout)."""
    chip = shutil.copytree(CHIPS / "btn8", work / "btn8", ignore=shutil.ignore_patterns("waves", "layout"), dirs_exist_ok=True)

    def flow(folder, *_, **__):
        run = folder / "runs" / "run"
        shutil.rmtree(run, ignore_errors=True)
        (run / "final").mkdir(parents=True)
        (run / "error.log").write_text(error, encoding="utf-8")
        (run / "65-magic-drc" / "reports").mkdir(parents=True)
        (run / "65-magic-drc" / "reports" / "drc.magic.rpt").write_text("", encoding="utf-8")
        if metrics is not None:
            (run / "final" / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(L, "flow", flow)
    monkeypatch.setattr(L, "_find", lambda *_, **__: Path("librelane"))
    monkeypatch.setattr(L, "_kit", lambda: work)
    monkeypatch.setattr(L, "_gates", lambda *_: None)
    return L.lay_out(build(load(chip)), lambda _: gates or verdict([]))


def test_a_check_that_gave_no_result_is_not_passed(work, monkeypatch):
    """Each check in turn: a fault counted fails the layout, and a number that is missing never reads as passed."""
    assert _told(monkeypatch, work, CLEAN)["passed"] is True
    for name, (metric, _) in L.CHECKS.items():
        r = _told(monkeypatch, work, {**CLEAN, metric: 3})
        assert r["passed"] is False and [(f["check"], f["faults"]) for f in r["checks_failed"]] == [(name, 3)], (name, r)
        for gone in ({k: v for k, v in CLEAN.items() if k != metric}, {**CLEAN, metric: None}, {**CLEAN, metric: "Infinity"}):
            r = _told(monkeypatch, work, gone)
            assert r["passed"] is None and name in r["why"] and name not in r["checks_passed"], (name, r)
    r = _told(monkeypatch, work, {})
    assert r["passed"] is None and len(r["why"].split("; ")) == len(L.CHECKS), r
    assert _told(monkeypatch, work, {**CLEAN, "magic__drc_error__count": 1})["checks_failed"][0]["report"].endswith("drc.magic.rpt")


def test_the_gates_are_judged_by_the_chips_own_tests(work, monkeypatch):
    lost = {"tests_passed": 6, "tests_failed": [{"test": "test_x", "why": "test.py:9"}], **verdict(True)}
    r = _told(monkeypatch, work, CLEAN, gates=lost)
    assert r["passed"] is False and r["checks_failed"] == [{"check": L.ON_GATES, "faults": 1, "tests_failed": lost["tests_failed"]}], r
    r = _told(monkeypatch, work, CLEAN, gates=verdict([], "there is no test.py"))
    assert r["passed"] is None and "there is no test.py" in r["why"], r


def test_a_layout_that_was_not_finished_says_where_it_stopped(work, monkeypatch):
    r = _told(monkeypatch, work, None, error="\n".join(f"line {i}" for i in range(500)))
    assert r["passed"] is False and "line 0" in r["why"] and r["why"].count("\n") < 30, r
    assert re.search(r"all of them: (.*)\]", r["why"]) and "log" in r["files"], r


def test_a_chip_that_fails_its_tests_is_not_laid_out(work, monkeypatch):
    chip = shutil.copytree(CHIPS / "btn8", work / "btn8", ignore=shutil.ignore_patterns("waves", "layout"))
    (chip / "test.py").write_text("def test_no(chip):\n    assert False\n", encoding="utf-8")
    monkeypatch.setattr(C, "lay_out", lambda *_: pytest.fail("it was laid out"))
    r = C.check(chip, "layout")
    assert r["passed"] is False and r["layout"]["passed"] is None and "its own tests fail" in r["layout"]["why"], r
    with pytest.raises(ValueError, match="stage must be one of test, layout"):
        C.check(chip, "gates")


def test_an_old_or_missing_klayout_is_named(work, monkeypatch):
    monkeypatch.setenv("KLAYOUT", str(work / "nowhere"))
    assert L._klayout()[0] is None and "klayout.org" in L._klayout()[1]
    monkeypatch.setattr(L.shutil, "which", lambda _: "klayout")
    for said, fits in (("KLayout 0.28.16", False), ("KLayout 0.30.14", True), ("KLayout 1.0", True), ("", False)):
        monkeypatch.setattr(L.subprocess, "run", lambda *_, said=said, **__: subprocess.CompletedProcess([], 0, said, ""))
        assert bool(L._klayout()[0]) is fits, said


@pytest.fixture(scope="module")
def laid(tmp_path_factory):
    """BTN8 laid out for real, once: (check()'s result, the folder LibreLane worked in)."""
    chip = shutil.copytree(CHIPS / "btn8", tmp_path_factory.mktemp("chip") / "btn8", ignore=shutil.ignore_patterns("waves", "layout"))
    r = C.check(chip, "layout")
    return r, Path(r["layout"]["files"]["log"]).parent


@real
def test_an_example_chip_is_laid_out_and_passes(laid):
    r = laid[0]["layout"]
    assert not r["checks_failed"], r
    assert set(r["checks_passed"]) >= {*L.CHECKS, L.ON_GATES} - {L.KLAYOUT_RULES}, r
    if L._klayout()[0]:
        assert laid[0]["passed"] is True, r
    else:
        assert laid[0]["passed"] is None and L.KLAYOUT_RULES in r["why"], r
    assert all(Path(f).is_file() for f in r["files"].values()) and {"gds", "picture", "gates", "log"} == set(r["files"]), r
    assert all(50 < side < 500 for side in r["size_um"]) and r["fastest_clock_mhz"] > load(CHIPS / "btn8").hz / 1e6, r


def _again(laid, work: Path, step: str, last: str, view: str, change) -> tuple:
    """LibreLane's checks from `step` to `last` once more, on the finished layout with one view of it changed."""
    before = next((laid[1] / "runs" / "run").glob(f"*-{step.lower().replace('.', '-')}")) / "state_in.json"
    state = json.loads(before.read_text(encoding="utf-8"))
    bad = work / Path(state[view]).name
    change(before, Path(state[view]), bad)
    (work / "state.json").write_text(json.dumps({**state, view: str(bad)}), encoding="utf-8")
    shutil.copy2(laid[1] / "config.json", work)
    L.flow(work, "--with-initial-state", work / "state.json", "--from", step, "--to", last)
    run = work / "runs" / "run"
    return L.faults(json.loads((run / "final" / "metrics.json").read_text(encoding="utf-8")), run)


@real
def test_metal_too_close_is_found(laid, work):
    def plant(state, _, bad):
        python = _find("LIBRELANE", ("librelane",)).parent / "python3"
        subprocess.run([python, "-c", PLANT, state, bad], check=True)
    _, failed, _ = _again(laid, work, "Magic.DRC", "Checker.MagicDRC", "gds", plant)
    found = {f["check"]: f for f in failed}
    assert set(found) == {"design rules (Magic)", *([L.KLAYOUT_RULES] if L._klayout()[0] else [])}, failed
    assert "Metal2 spacing" in Path(found["design rules (Magic)"]["report"]).read_text(encoding="utf-8")


@real
def test_a_missing_wire_is_found(laid, work):
    def plant(_, good, bad):
        text = good.read_text(encoding="utf-8")
        at = text.index("\nNETS ")
        wire = next(m for m in re.finditer(r"\+ ROUTED [^;]*", text[at:]) if m[0].count("NEW") > 3)
        bad.write_text(text[:at] + text[at:].replace(wire[0], "", 1), encoding="utf-8")
    _, failed, _ = _again(laid, work, "Magic.SpiceExtraction", "Checker.LVS", "def", plant)
    assert [f["check"] for f in failed] == ["layout against gates"], failed


@real
def test_a_changed_gate_is_found(laid, work):
    gates = Path(laid[0]["layout"]["files"]["gates"])
    good = gates.read_text(encoding="utf-8")
    ands = [m.start() for m in re.finditer(r" & ", good)]
    lost = 0
    for at in ands[::max(1, len(ands) // 6)][:6]:
        gates.write_text(good[:at] + " | " + good[at + 3:], encoding="utf-8")
        lost += C._tested(load(gates.parent.parent), 300, gates)["passed"] is False
    gates.write_text(good, encoding="utf-8")
    assert C._tested(load(gates.parent.parent), 300, gates)["passed"] is True
    assert lost >= 4, f"only {lost} of 6 changed gates were noticed by the chip's tests"
