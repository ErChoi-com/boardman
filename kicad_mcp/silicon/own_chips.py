"""Tools for chips of the user's own, written in Verilog (silicon/ does the work; docs/own-chips.md explains it)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from ..app import mcp
from . import blocks as B, check as C
from .build import build
from .description import MAX_HZ, PART, _must, load
from .check import FPGA, LAYOUT

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "chips"
HZ = 12_000_000         # SCK up to 1.5 MHz, and small FPGA boards bring it
NOT_COPIED = (C.WAVES, LAYOUT, FPGA, "firmware", "__pycache__")


@mcp.tool()
def create_own_chip(directory: str, part: str, must: dict | None = None, blocks: dict | None = None, hz: int | None = None, like: str | None = None) -> dict:
    """A chip of your own from what it must do. must: numbered sentences, {"R1": "a press counts once the pin has held for 8 ms", ...}: settle
    them with the person first, they say what is tested. blocks: the ready parts it is made of, each under a name that its pins and registers
    get: {"buttons": {"use": "inputs", "N": 8}, "guard": {"use": "guard", "MS": 500}, "servo": {"use": "servo", "safe": "guard.silent"},
    "queue": {"use": "events"}}. use: inputs, encoder, servo, pwm, events, guard, or the folder of a block of your own; without blocks, returns the list
    of them with their settings. hz: its clock, 12 MHz if not given. Writes directory/<part>: the joined Verilog with registers over SPI, chip.json, a C header
    for the firmware, README.md, and test.py with an empty test for each sentence, which you write. Called again for the same part,
    it joins it anew with what is given now and keeps your tests. like: instead of blocks, copy an example chip in plain Verilog (btn8, qdec16, servo4)
    to rewrite. Then check(own_chip={'path': ...}). Returns {path, files, pins, registers, events, to_write: the tests still empty}."""
    if not isinstance(part, str) or not PART.fullmatch(part):
        raise ValueError(f"part must be 4 to 32 letters and digits, a letter first, got {part!r}")
    dest = Path(directory) / part.lower()
    if like is not None:
        if blocks or must:
            raise ValueError("like copies an example as it is: give it without must and blocks")
        return _copy(dest, part, like)
    had = json.loads((dest / "chip.json").read_text(encoding="utf-8")) if (dest / "chip.json").is_file() else {}
    if dest.exists() and any(dest.iterdir()) and not had.get("blocks"):
        raise FileExistsError(f"{dest} exists already, and is no chip made of blocks")
    if not (blocks or had.get("blocks")):
        return {"blocks": {n: B.about(n) for n in B.known()}, "next": "call again with must and blocks"}
    must = _must(must if must is not None else had.get("must", {}))
    if hz is None:
        hz = had["clock"]["hz"] if had else HZ
    if isinstance(hz, bool) or not isinstance(hz, int) or not 1000 <= hz <= MAX_HZ:
        raise ValueError(f"hz must be a whole number of 1000 to {MAX_HZ}, got {hz!r}")
    files = B.make(dest, part, hz, blocks or had["blocks"], must, {k: v for k, v in had.items() if k in ("layout", "fpga", "kit", "cells", "maker")})
    d = load(dest)
    empty = [n for n, t in C.about(d.must, C.names_of(d, written=True)).items() if not t]
    return {"path": str(d.path), "files": files, "pins": [p["name"] for p in C.symbol_pins(build(d))], "registers": list(d.registers),
            **({"events": len(d.events)} if d.events else {}), "to_write": empty}


def _copy(dest: Path, part: str, like: str) -> dict:
    known = sorted(p.parent.name for p in EXAMPLES.glob("*/chip.json"))
    if like not in known:
        raise ValueError(f"like must be one of {', '.join(known)}, got {like!r}")
    if dest.exists():
        raise FileExistsError(f"{dest} exists already")
    shutil.copytree(EXAMPLES / like, dest, ignore=shutil.ignore_patterns(*NOT_COPIED))
    for f in [p for p in dest.rglob("*") if p.is_file()]:
        text = f.read_text(encoding="utf-8")
        text = re.sub(rf"{like}(?=\b|_)", part.lower(), text.replace(like.upper(), part.upper()))
        f.write_text(text, encoding="utf-8")
        if f.stem == like:
            f.rename(f.with_stem(part.lower()))
    d = load(dest)
    return {"path": str(d.path), "files": sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())}


@mcp.tool()
def check_own_chip(path: str, stage: str = "test", kit: str | None = None, maker: str | None = None) -> dict:
    """Compile a chip of your own (its chip.json or folder) with Verilator and run the tests in the test.py beside it.
    This runs the chip's code and its tests on this computer. Then small faults are planted in the Verilog to test the tests: if they notice
    fewer than 95 %, the chip is 'partly checked', and missed_at has the lines that no test looks at. Returns {part, status, passed, why,
    tests_passed: how many, tests_failed: [{test, why, waves}], must: {number: {says, tests}}, planted_faults: {planted, noticed, change_nothing, missed, share,
    missed_at: [{at, line, fault}]}, symbol_pins}: a failed test has a waveform file for GTKWave or Surfer; without tests the chip is 'not checked'. An error in the Verilog is raised with its file and line. symbol_pins
    is what create(symbol={...}) takes as pins; give the symbol the part number as its name.
    stage 'layout': after its tests, make it into gates of an open chip kit, place and wire them, and check
    the result: design rules, layout against gates, timing, the same tests on the gates, and a proof that the gates equal the Verilog (LibreLane; some minutes).
    Adds layout: {status, passed, checks_passed, checks_failed, size_um, cells, fastest_clock_mhz, power_mw, files}. It
    makes files, and orders nothing. kit: gf180mcuD, sky130A or another that LibreLane has, instead of the chip.json's.
    stage 'chip': the whole chip as a maker takes it, with the maker's own check. maker: 'wafer.space' (the default: a chip of your
    own with pads and seal ring, or with a size after it, 'wafer.space:0p5x1') or 'Tiny Tapeout' (a tile in a shared chip). It
    runs on by itself for up to hours: status is 'running' with the step until the result is there, so call again later. Adds
    chip: what layout has, and pads: {pin: pad}, files.module (for create(symbol={'pins': ...}) and create(footprint={'pads': ...}))
    and solder, the connector that holds the module. Nothing is submitted: that, and paying, is the person's to do.
    stage 'fpga': after its tests, fit it to an FPGA (chip.json's fpga: {device, pins}; docs/own-chips.md lists the
    devices, and so does the error for one it doesn't know) and check that: it fits, its clock is fast enough, and the
    same tests pass on the bitstream read back, or, where why says that it can't be read back, on the wired design.
    Adds fpga: {status, passed, checks_passed, checks_failed, clocks, not_measured, used, pins, files}. files.chip given to
    run_firmware's chips runs what was fitted with real firmware. It makes files, and loads nothing onto a device."""
    return C.check(path, stage, kit, maker)
