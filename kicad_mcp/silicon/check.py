"""Runs a chip's own tests: every test_* function of the test.py beside its chip.json, each with a ChipSim fresh out of reset, and that
from several states that its registers can wake up in. Then the tests are tested: planted.py plants small faults that they must notice.

In a process of its own (_child), since the chip's Verilog and its tests can hang or crash. A test that fails is run again with a waveform file, waves/<test>.vcd beside the chip.
"""
from __future__ import annotations

import ast
import inspect
import json
import re
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import replace
from pathlib import Path

from ..checks.verdict import overall, verdict
from ..installed import offers
from .build import Built, build
from .description import Description, load
from . import makers as M
from .fpga import FOLDER as FPGA, clear as clear_fpga, fit
from . import blocks, planted
from .later import whole_chip
from .layout import FOLDER as LAYOUT, clear, lay_out, whole_folder
from .sim import TEST_PREFIX, TESTS, ChipSim, tests_of

WAVES = "waves"
STAGES = ("test", LAYOUT, "chip", FPGA)
SECONDS = 300.0             # wall seconds for all of a chip's tests
TRACE_WAKES, TRACE_S = 20, 20.0     # seeds and seconds tried for a waveform of a failure that hangs on how its registers wake up
WAKES = (1, 2, 3)           # the random states that the registers wake up in, by their seeds: a real chip's are different each time
PIN_TYPES = {"output": "output", "input": "input", "inout": "bidirectional"}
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


def about(must: dict, tests: list[str]) -> dict[str, list[str]]:
    """{the number of each sentence of must: the tests whose names have it}: test_r1_r4_x is about R1 and R4."""
    return {n: [t for t in tests if n.lower() in re.split(r"_+", t.lower())] for n in must}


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
    """[{test, passed, why?, waves?}]. passed is None for one that never looked at an output of the chip: it can't tell anything."""
    built, traced, out = build(desc), None, []
    for name, test in tests_of(desc):
        seed, looked = WAKES[0], False
        try:
            for seed in WAKES:
                with ChipSim(built, seed=seed) as chip:
                    _call(test, chip)
                    looked = looked or chip.looked
            out.append({"test": name, "passed": True if looked else None})
        except Exception as e:
            waves = desc.folder / WAVES / f"{name}.vcd"
            waves.parent.mkdir(exist_ok=True)
            traced = traced or build(desc, trace=True)
            shown = {"waves": str(waves)} if _fails_again(traced, test, waves, seed) else {}
            other = "" if seed == WAKES[0] else "only when its registers wake up with other values, so something needs a reset: "
            out.append({"test": name, "passed": False, "why": other + _why(e), **shown})
    return out


def _fails_again(traced: Built, test, waves: Path, seed: int) -> bool:
    """Whether waves now shows a failure of this test. Built for a waveform, the registers wake up in another order, so a failure that hangs on
    what they hold may take another seed."""
    until = time.monotonic() + TRACE_S
    for s in (seed, *range(WAKES[-1] + 1, TRACE_WAKES)):
        try:
            with ChipSim(traced, trace=waves, seed=s) as chip:
                _call(test, chip)
        except Exception:
            return True
        if time.monotonic() > until:
            break
    waves.unlink(missing_ok=True)
    return False


def symbol_pins(built: Built) -> list[dict]:
    """The chip's pins as create_symbol takes them, numbered in the Verilog's order, with a supply and a ground after them."""
    names = [(p.name.upper().replace("[", "").replace("]", ""), PIN_TYPES[p.way]) for p in built.pins]
    return [{"number": str(i), "name": n, "type": t} for i, (n, t) in
            enumerate([*names, ("VDD", "power_in"), ("GND", "power_in")], 1)]


def _tested(desc: Description, seconds: float, gates: Path | None = None) -> dict:
    """The verdict of the chip's test.py, on its Verilog or on the gates it was laid out or fitted as: {status, passed, why?, tests_passed: how
    many, tests_failed: [{test, why, waves}]}."""
    out = {"tests_passed": 0, "tests_failed": []}
    if not (desc.folder / TESTS).is_file():
        return {**out, **verdict([], f"it compiles, and nothing tested what it does: there is no {TESTS} beside its chip.json")}
    root = str(Path(__file__).resolve().parents[2])
    with tempfile.TemporaryDirectory(prefix="boardman-chip-", ignore_cleanup_errors=True) as tmp:
        results = Path(tmp) / "results.json"
        try:
            r = subprocess.run([sys.executable, "-c", CHILD, root, str(desc.path), str(results), *([str(gates.resolve())] if gates else [])],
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
    failed = [{k: v for k, v in t.items() if k != "passed"} for t in done if t["passed"] is False]
    blind = [t["test"] for t in done if t["passed"] is None]
    why = f"{', '.join(blind)}: never looked at an output of the chip" if blind else None
    return {"tests_passed": sum(t["passed"] is True for t in done), "tests_failed": failed, **({"blind": blind} if blind else {}),
            **verdict(failed, why, partly=len(blind) < len(done))}


def _proven(desc: Description, seconds: float, faults: int) -> dict:
    """_tested on the chip's Verilog, and what the tests are worth: {..., must?: {number: {says, tests}}, planted_faults?}."""
    out = _tested(desc, seconds)
    blind = out.pop("blind", [])
    if out["passed"] is False or not (desc.folder / TESTS).is_file():
        return {**out, **({"must": {n: {"says": t, "tests": []} for n, t in desc.must.items()}} if desc.must else {})}
    names = [n for n in names_of(desc) if n not in blind]
    of = about(desc.must, names)
    gaps = [out["why"]] if "why" in out else []
    if none := [n for n, its in of.items() if not its]:
        gaps.append(f"no test is about {', '.join(none)}")
    if desc.must:
        out["must"] = {n: {"says": t, "tests": of[n]} for n, t in desc.must.items()}
    if names and faults:
        try:
            told = planted.faults(desc, names, of, faults)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
            if offers(str(e)):
                raise
            told = {"why": f"no faults were planted to test the tests: {e}"}
        if idle := told.get("unproven"):
            gaps.append(f"the tests of {', '.join(idle)} noticed none of the planted faults")
        if why := told.pop("why", None):
            gaps.append(why)
        out["planted_faults"] = told
    out.pop("why", None)
    return {**out, **verdict([], "; ".join(gaps) or None, partly=bool(names))}


def names_of(desc: Description, written: bool = False) -> list[str]:
    """The tests' names, read without running the file. written: without those that hold no more than their sentence."""
    tree = ast.parse((desc.folder / TESTS).read_text(encoding="utf-8-sig"))
    return [f.name for f in tree.body if isinstance(f, ast.FunctionDef) and f.name.startswith(TEST_PREFIX)
            and not (written and all(isinstance(s, ast.Pass) or isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) for s in f.body))]


def check(path, stage: str = "test", kit: str | None = None, maker: str | None = None, seconds: float = SECONDS, faults: int = planted.FAULTS) -> dict:
    """Build the chip, run its tests and test them with planted faults: {part, status, passed, why?, tests_passed: how many,
    tests_failed: [{test, why, waves}], must?, planted_faults?, symbol_pins}. stage "layout": a chip whose tests don't fail is then laid out and checked too, under `layout` (see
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
    tests = _proven(desc, seconds, faults)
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
    if desc.blocks and blocks.stale(desc.folder, desc.top, desc.hz, desc.blocks):
        raise ValueError(f"{desc.path}: {desc.top}.v is of other blocks than its chip.json has now. Join them again: "
                         f"create(own_chip={{'directory': {str(desc.folder.parent)!r}, 'part': {desc.part!r}}})")
    return replace(desc, kit=kit, cells=None) if kit and kit != desc.kit else desc


def whole(path, kit: str, maker: str, into: Path | None = None, seconds: float = SECONDS) -> dict:
    """The stage "chip", from start to end. maker: with its size, "wafer.space:0p5x0p5". into: where its files go, if not
    into a folder beside the chip.json."""
    desc = _in(path, kit)
    by, size = M.chosen(maker, desc.kit)
    clear(desc, into or whole_folder(desc, by, size), by.top(desc))
    built = build(desc)
    tests = _proven(desc, seconds, planted.FAULTS)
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
