"""Runs a chip's own tests: every test_* function of the test.py beside its chip.json, each with a ChipSim fresh out of reset.

In a process of its own (_child), since the chip's Verilog and its tests can hang or crash. A test that fails is run again with a waveform file, waves/<test>.vcd beside the chip.
"""
from __future__ import annotations

import importlib.util
import inspect
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
from dataclasses import replace
from pathlib import Path

from ..checks.verdict import overall, verdict
from .build import Built, build
from .description import Description, load
from . import makers as M
from .fpga import FOLDER as FPGA, clear as clear_fpga, fit
from .later import whole_chip
from .layout import FOLDER as LAYOUT, clear, lay_out, whole_folder
from .sim import ChipSim

TESTS, WAVES = "test.py", "waves"
TEST_PREFIX = "test_"
STAGES = ("test", LAYOUT, "chip", FPGA)
SECONDS = 300.0             # wall seconds for all of a chip's tests
PIN_TYPES = {True: "output", False: "input"}
MAX_TEXT = 2000
# KiCad's Python for Windows ignores PYTHONPATH. The chip's folder comes last, so that a file in it can't take the place of a module
CHILD = """import sys
sys.path[0] = sys.argv[1]
sys.path.append("")
from kicad_mcp.silicon.check import _child
_child(*sys.argv[2:])
"""


def _why(e: BaseException) -> str:
    """The failed line of test.py and what it raised."""
    at = [f for f in traceback.extract_tb(e.__traceback__) if Path(f.filename).name == TESTS]
    line = f"{TESTS}:{at[-1].lineno}: {at[-1].line}: " if at else ""
    return f"{line}{type(e).__name__}{f': {e}' if str(e) else ''}"


def _call(test, chip) -> None:
    """Runs one test. A test tells by an exception; one that gives something back told nothing, so it hasn't passed."""
    said = test(chip)
    if said is None:
        return
    if inspect.isgenerator(said) or inspect.iscoroutine(said) or inspect.isasyncgen(said):
        if not inspect.isasyncgen(said):
            said.close()
        raise AssertionError("nothing in it ran, since it has a yield or is an async def: write it as a plain function")
    raise AssertionError(f"it returned {said!r:.100}, which says nothing here: write what must hold as an assert")


def run_tests(desc: Description) -> list[dict]:
    """[{test, passed, why?, waves?}] of the chip's test.py, in the order they stand in it."""
    spec = importlib.util.spec_from_file_location("chip_test", desc.folder / TESTS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    built, traced, out = build(desc), None, []
    for name, test in [(n, f) for n, f in vars(module).items() if n.startswith(TEST_PREFIX) and callable(f)]:
        try:
            with ChipSim(built) as chip:
                _call(test, chip)
            out.append({"test": name, "passed": True})
        except Exception as e:
            waves = desc.folder / WAVES / f"{name}.vcd"
            waves.parent.mkdir(exist_ok=True)
            traced = traced or build(desc, trace=True)
            try:
                with ChipSim(traced, trace=waves) as chip:
                    _call(test, chip)
            except Exception:
                pass                        # the same failure again: this run is for the file
            out.append({"test": name, "passed": False, "why": _why(e), "waves": str(waves)})
    return out


def symbol_pins(built: Built) -> list[dict]:
    """The chip's pins as create_symbol takes them, numbered in the Verilog's order, with a supply and a ground after them."""
    names = [(p.name.upper().replace("[", "").replace("]", ""), PIN_TYPES[p.output]) for p in built.pins]
    return [{"number": str(i), "name": n, "type": t} for i, (n, t) in
            enumerate([*names, ("VDD", "power_in"), ("GND", "power_in")], 1)]


def _tested(desc: Description, seconds: float, gates: Path | None = None) -> dict:
    """The verdict of the chip's test.py, on its Verilog or on the gates it was laid out or fitted as: {status, passed, why?, tests_passed: how
    many, tests_failed: [{test, why, waves}]}."""
    out = {"tests_passed": 0, "tests_failed": []}
    if not (desc.folder / TESTS).is_file():
        return {**out, **verdict([], f"it compiles, and nothing tested what it does: there is no {TESTS} beside its chip.json")}
    if gates and not (gates := gates.resolve()).is_relative_to(desc.folder):    # a chip's sources lie in its folder
        gates = Path(shutil.copy2(gates, desc.folder))
    root = str(Path(__file__).resolve().parents[2])
    with tempfile.TemporaryDirectory(prefix="boardman-chip-", ignore_cleanup_errors=True) as tmp:
        results = Path(tmp) / "results.json"
        try:
            r = subprocess.run([sys.executable, "-c", CHILD, root, str(desc.path), str(results), *([str(gates)] if gates else [])],
                               cwd=desc.folder, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds,
                               stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return {**out, **verdict(True, f"its tests were still running after {seconds:g} s: stopped")}
        if not results.is_file():
            said = r.stderr.strip()
            return {**out, **verdict(True, f"its tests stopped before they ended (exit code {r.returncode}); the end of what it wrote: {said[-MAX_TEXT:]}"),
                    **({"wrote": said} if len(said) > MAX_TEXT else {})}
        done = json.loads(results.read_text(encoding="utf-8"))
    if not done:
        return {**out, **verdict([], f"{TESTS} has no function whose name starts with {TEST_PREFIX}")}
    failed = [{k: v for k, v in t.items() if k != "passed"} for t in done if not t["passed"]]
    return {"tests_passed": len(done) - len(failed), "tests_failed": failed, **verdict(failed)}


def check(path, stage: str = "test", kit: str | None = None, maker: str | None = None, seconds: float = SECONDS) -> dict:
    """Build the chip and run its tests: {part, status, passed, why?, tests_passed: how many, tests_failed: [{test, why, waves}],
    symbol_pins}. stage "layout": a chip whose tests don't fail is then laid out and checked too, under `layout` (see
    layout.lay_out). kit: another chip kit than the chip.json's, to try the same design in.
    stage "fpga": it is fitted to an FPGA and checked there, under `fpga` (see fpga.fit). status and passed are of both.
    stage "chip": the same for the whole chip as a maker takes it (see makers.py), under `chip`. It takes long: see later.py."""
    if stage not in STAGES:
        raise ValueError(f"stage must be one of {', '.join(STAGES)}, got {stage!r}")
    if kit and stage not in (LAYOUT, "chip"):
        raise ValueError(f"kit is for the stages '{LAYOUT}' and 'chip'")
    desc = _in(path, kit)
    if maker and stage != "chip":
        raise ValueError("maker is for the stage 'chip'")
    if stage == "chip":
        by, size = M.chosen(maker or desc.maker, desc.kit)
        return whole_chip(desc, by, size)
    if stage != "test":                 # before anything can go wrong: what is there is of an earlier state
        (clear if stage == LAYOUT else clear_fpga)(desc)
    built = build(desc)
    tests = _tested(desc, seconds)
    out = {"part": desc.part, **tests, "symbol_pins": symbol_pins(built)}
    if stage == "test":
        return out
    if tests["passed"] is False:
        return {**out, stage: verdict([], f"not {'laid out' if stage == LAYOUT else 'fitted'}: its own tests fail")}
    made = (lay_out if stage == LAYOUT else fit)(built, lambda gates: _tested(desc, seconds, gates))
    out.pop("why", None)
    return {**out, stage: made, **overall({"its own tests": tests, stage: made})}


def _in(path, kit: str | None) -> Description:
    desc = load(path)
    return replace(desc, kit=kit, cells=None) if kit and kit != desc.kit else desc


def whole(path, kit: str, maker: str, into: Path | None = None, seconds: float = SECONDS) -> dict:
    """The stage "chip", from start to end. maker: with its size, "wafer.space:0p5x0p5". into: where its files go, if not
    into a folder beside the chip.json."""
    desc = _in(path, kit)
    by, size = M.chosen(maker, desc.kit)
    clear(desc, into or whole_folder(desc, by, size), by.top(desc))
    built = build(desc)
    tests = _tested(desc, seconds)
    out = {"part": desc.part, **tests}
    if tests["passed"] is False:
        return {**out, "chip": verdict([], "not laid out: its own tests fail")}
    made = lay_out(built, lambda gates: _tested(desc, seconds, gates), maker=maker, into=into)
    out.pop("why", None)
    return {**out, "chip": made, **overall({"its own tests": tests, "the whole chip": made})}


def _child(path: str, results: str, gates: str | None = None) -> None:
    """The process that check starts: the chip's tests, their results as JSON."""
    chip = load(path)
    if gates:
        chip = replace(chip, sources=(Path(gates),))
    Path(results).write_text(json.dumps(run_tests(chip)), encoding="utf-8")
