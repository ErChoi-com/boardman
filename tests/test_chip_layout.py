"""The layout of a chip of the user's own: what LibreLane measured is told as it is, and a fault in a layout is found.

A layout check that says "passed" is only worth something if it fails on a broken layout, so a real layout is broken three ways:
two pieces of metal too close, a wire taken out, a gate changed; and a ring of pads with a gap. Each must be told by the check that is for it. Those need
LibreLane and its GF180MCU kit (LIBRELANE and PDK_ROOT, docs/own-chips.md) and run in CI's own job "chip layout". The others
need only Verilator.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.silicon import check as C
from kicad_mcp.silicon import layout as L
from kicad_mcp.silicon import makers as M
from kicad_mcp.silicon.build import _find, build
from kicad_mcp.silicon.description import DEFAULT_KIT, load
from kicad_mcp.checks.verdict import verdict
from quality import properties as P

CHIPS = Path(__file__).resolve().parent.parent / "examples" / "chips"
CLEAN = {**{metric: 0 for metric, _, _ in L.CHECKS.values()}, "timing__clock__fmax": 124.5}
STEPS = [step for _, step, _ in L.CHECKS.values()]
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
        return bool(L._kit(DEFAULT_KIT) and _find("LIBRELANE", ("librelane",)))
    except FileNotFoundError:
        return False


real = pytest.mark.skipif(not _installed(), reason="LibreLane or its chip kit isn't here: CI's job 'chip layout' has them")


def _ran(run: Path, metrics: dict, steps=STEPS) -> None:
    """What LibreLane leaves of a run of these steps that measured this."""
    for i, step in enumerate(steps):
        (run / f"{i}-{step}" / "reports").mkdir(parents=True, exist_ok=True)
        (run / f"{i}-{step}" / "state_out.json").write_text("{}", encoding="utf-8")
    for f in run.glob("*-magic-drc"):
        (f / "reports" / "drc.magic.rpt").write_text("", encoding="utf-8")
    (run / "final" / "gds").mkdir(parents=True)
    (run / "final" / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")


def _told(monkeypatch, work: Path, metrics: dict | None, gates: dict | None = None, error: str = "", code: int = 0, steps=STEPS, settings=None, maker=None) -> dict:
    """What lay_out says when LibreLane ran these steps, measured this (None: it stopped before it had a layout), wrote `error`
    and ended with this code. maker: a whole chip for that one."""
    chip = shutil.copytree(CHIPS / "btn8", work / "btn8", ignore=shutil.ignore_patterns("waves", "layout"), dirs_exist_ok=True)
    if settings:
        f = chip / "chip.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "layout": settings}), encoding="utf-8")

    def flow(folder, *_, **__):
        (folder / L.LOG).write_text(error, encoding="utf-8")
        if metrics is None:
            return code
        run = folder / "runs" / "run"
        _ran(run, metrics, steps)
        (run / "final" / "gds" / f"{'chip_top' if maker else 'btn8'}.gds").write_text("", encoding="utf-8")
        return code

    monkeypatch.setattr(L, "flow", flow)
    monkeypatch.setattr(L, "_find", lambda *_, **__: Path("librelane"))
    monkeypatch.setattr(L, "_kit", lambda _: work)
    monkeypatch.setattr(L, "_gates", lambda *a: maker and a[4].write_text("", encoding="utf-8") and None)
    if maker:
        monkeypatch.setitem(M.MAKERS, maker.name, maker)
        monkeypatch.setattr(L, "_python", lambda _: Path("python3"))
        monkeypatch.setattr(M, "missing", lambda *_: "")
    return L.lay_out(build(load(chip)), lambda _: gates or verdict([]), maker=maker and maker.name)


class _Space(M.WaferSpace):
    """wafer.space without its downloads. Its own run has Magic's design rules; `found` findings, of which `known` are the foundry's pads'."""
    repositories = {}

    def __init__(self, found: int, known: int):
        self.found, self.known = found, known

    def sizes(self, kit):
        return [self.size]

    def banks(self, job):
        return [(self.INPUTS, 4), (self.BOTH, 38)]

    def config(self, job, wrapper):
        return {}

    def check(self, job, run, gds):
        theirs = job.work / "maker" / "runs" / "run"
        _ran(theirs, {**CLEAN, "magic__drc_error__count": self.found})
        return {"passed": ["the maker's own check"], "failed": [], "run": theirs,
                **({"accepted": {"design rules (Magic)": (self.known, "known")}} if self.known else {})}


def test_a_check_that_gave_no_result_is_not_passed(work, monkeypatch):
    """Each check in turn: a fault counted fails the layout, and a number that is missing never reads as passed."""
    assert _told(monkeypatch, work, CLEAN)["passed"] is True
    for name, (metric, step, _) in L.CHECKS.items():
        r = _told(monkeypatch, work, {**CLEAN, metric: 3})
        assert r["passed"] is False and [(f["check"], f["faults"]) for f in r["checks_failed"]] == [(name, 3)], (name, r)
        for gone in ({k: v for k, v in CLEAN.items() if k != metric}, {**CLEAN, metric: None}, {**CLEAN, metric: "Infinity"}):
            r = _told(monkeypatch, work, gone)
            assert r["passed"] is None and name in r["why"] and name not in r["checks_passed"], (name, r)
        # an earlier step's number for it, and the step that has the last word was switched off
        r = _told(monkeypatch, work, CLEAN, steps=[s for s in STEPS if s != step])
        assert ("fastest_clock_mhz" in r) is (step != L.TIMING), (name, r)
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


def test_an_earlier_layout_is_never_this_ones_result(work, monkeypatch):
    """Catches: LibreLane stops before it starts a run, and the last run's numbers and files are taken for this one's."""
    good = _told(monkeypatch, work, CLEAN)
    assert good["passed"] is True and Path(good["files"]["gds"]).is_file(), good
    assert (Path(good["files"]["log"]).parent / L.ENDED).is_file()
    r = _told(monkeypatch, work, None, error="\n".join(f"line {i}" for i in range(500)), code=1)
    assert r["passed"] is None and "checks_passed" not in r and not Path(good["files"]["gds"]).exists(), r
    assert "line 499" in r["why"] and r["why"].count("\n") < 30 and Path(r["files"]["log"]).is_file(), r
    assert not Path(good["files"]["log"]).exists(), "an ended run of 100 MB was left behind"


def test_an_error_that_no_check_counts_is_not_passed(work, monkeypatch):
    r = _told(monkeypatch, work, CLEAN, error="something else went wrong", code=2, settings={"FP_CORE_UTIL": 40, "CLOCK_PERIOD": 0.5})
    assert r["passed"] is None and "something else went wrong" in r["why"] and r["own_settings"] == {"FP_CORE_UTIL": 40}, r


def test_findings_that_do_not_count_hide_no_other_error(work, monkeypatch):
    """Catches: LibreLane ends with an error of its own, only the findings in the foundry's own pads count as faults, and once those are let
    pass the chip is "passed" with the error gone. The rule by hand: a finding too many fails, an error alone leaves it open, else it passes."""
    monkeypatch.setattr(L, "WHOLE", {})

    def told(case):
        found, known, code = case
        r = _told(monkeypatch, work, CLEAN, steps=[s for s in STEPS if s != "magic-drc"], error="wire longer than the threshold - deferred", code=code,
                  maker=_Space(found, known))
        return r["passed"], "wire longer" in r.get("why", ""), "accepted" in r

    def by_hand(case):
        found, known, code = case
        return False if found > known else None if code else True, bool(code) and found == known, known > 0

    def gen(rng):
        found = rng.choice([0, 1, 40])
        return found, rng.choice([0, found, max(0, found - 1)]), rng.choice([0, 2])
    P.matches_reference(told, by_hand, gen, seeds=range(24))


@pytest.mark.skipif(os.name == "nt", reason="LibreLane has no Windows build")
def test_a_layout_that_takes_too_long_is_stopped_with_all_it_started(work, monkeypatch):
    fake = work / "librelane"
    fake.write_text("#!/bin/sh\nsleep 600 & echo $! > child\nwait\n", encoding="utf-8")
    fake.chmod(0o755)
    flow = L.flow
    _told(monkeypatch, work, CLEAN)
    monkeypatch.setattr(L, "flow", flow)
    monkeypatch.setattr(L, "_find", lambda *_, **__: fake)
    r = L.lay_out(build(load(work / "btn8")), None, seconds=2)
    assert r["passed"] is None and "after 2 s" in r["why"], r
    child = Path(r["files"]["log"]).with_name("child").read_text(encoding="utf-8").strip()
    for _ in range(50):
        state = subprocess.run(["ps", "-o", "stat=", "-p", child], capture_output=True, text=True).stdout.strip()
        if not state or state.startswith("Z"):
            return
        time.sleep(0.1)
    raise AssertionError(f"process {child} still runs: {state}")


def test_a_chip_that_fails_its_tests_is_not_laid_out(work, monkeypatch):
    chip = shutil.copytree(CHIPS / "btn8", work / "btn8", ignore=shutil.ignore_patterns("waves", "layout"))
    (chip / "test.py").write_text("def test_no(chip):\n    assert False\n", encoding="utf-8")
    old = chip / L.FOLDER / "btn8.gds"
    old.parent.mkdir()
    old.write_text("", encoding="utf-8")
    monkeypatch.setattr(C, "lay_out", lambda *_: pytest.fail("it was laid out"))
    r = C.check(chip, "layout")
    assert r["passed"] is False and r["layout"]["passed"] is None and "its own tests fail" in r["layout"]["why"], r
    assert not old.exists(), "an earlier layout stands beside Verilog that fails its tests"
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
    """BTN8 laid out for real, once, in a folder with a space in its name: (check()'s result, the folder LibreLane worked in)."""
    chip = shutil.copytree(CHIPS / "btn8", tmp_path_factory.mktemp("chip") / "my chip", ignore=shutil.ignore_patterns("waves", "layout"))
    r = C.check(chip, "layout")
    if "gates" not in r["layout"]["files"]:
        log = Path(r["layout"]["files"]["log"]).read_text(encoding="utf-8", errors="replace").splitlines()
        pytest.fail("\n".join([r["layout"]["why"], "The end of LibreLane's log:", *log[-60:]]))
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
    L.flow(work, load(CHIPS / "btn8"), "--with-initial-state", work / "state.json", "--from", step, "--to", last)
    run = work / "runs" / "run"
    return L.faults((L._metrics(run), run))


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


@real
def test_a_gap_in_the_pads_or_the_seal_is_found(work):
    """A small ring of made-up pads, whole and then broken in each way that would leave a chip without protection."""
    make = """import sys
import klayout.db as db
out, fault = sys.argv[1:]
ly = db.Layout(); edge = ly.layer(0, 0); top = ly.create_cell("chip_top")
def cell(name, w, h):
    c = ly.create_cell(name); c.shapes(edge).insert(db.DBox(0, 0, w, h)); return c
pad, corner, seal = cell("gf180mcu_fd_io__bi_24t", 100, 100), cell("gf180mcu_fd_io__cor", 100, 100), cell("sealring", 500, 500)
at = [(x, y) for x in range(50, 450, 100) for y in range(50, 450, 100) if x in (50, 350) or y in (50, 350)]
for x, y in at:
    c = corner if x in (50, 350) and y in (50, 350) else pad
    if (fault, x, y) not in (("gap", 150, 50), ("corner", 350, 350)):
        top.insert(db.DCellInstArray(c, db.DTrans(float(x), float(y))))
top.shapes(ly.layer(37, 0)).insert(db.DBox(170, 70, 230, 130))
if fault != "seal":
    top.insert(db.DCellInstArray(seal, db.DTrans()))
ly.write(out)
"""
    python = L._python(_find("LIBRELANE", ("librelane",)))
    said = {}
    for fault in ("none", "gap", "corner", "seal"):
        gds = work / f"{fault}.gds"
        subprocess.run([python, "-c", make, gds, fault], check=True)
        r = subprocess.run([python, "-c", M.RING, gds, "chip_top", "gf180mcu_fd_io__", "0", "0", "37"], capture_output=True, text=True, check=True)
        said[fault] = json.loads(r.stdout)
    assert said["none"] == {"pads": 12, "corners": 4, "gaps": [], "bonds_um": [[170, 70, 230, 130]], "sealed": True}, said
    assert said["gap"]["gaps"] == ["south: 150 to 250 um"] and said["corner"]["corners"] == 3 and len(said["corner"]["gaps"]) == 2, said
    assert said["seal"]["sealed"] is False, said


@real
def test_a_tile_is_made_and_passes_the_makers_own_check(work):
    """Through the call that answers "running" until it is done, as a client uses it."""
    chip = shutil.copytree(CHIPS / "servo4", work / "servo4")
    while (r := C.check(chip, "chip", maker="Tiny Tapeout"))["status"] == "running":
        assert r["minutes"] < 14, r
    made = r["chip"]
    assert r["passed"] is True and not made["checks_failed"], r
    assert L.ON_GATES in made["checks_passed"] and any(c.startswith("Tiny Tapeout's own check, all") for c in made["checks_passed"]), made
    assert {"gds", "picture", "gates", "log"} == set(made["files"]) and all(Path(f).is_file() for f in made["files"].values()), made
