"""Tools for chips of the user's own, written in Verilog (silicon/ does the work; docs/own-chips.md explains it)."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from .app import mcp
from .silicon import check as C
from .silicon.description import PART, load
from .silicon.check import FPGA, LAYOUT

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "chips"
NOT_COPIED = (C.WAVES, LAYOUT, FPGA, "firmware", "__pycache__")


@mcp.tool()
def create_own_chip(directory: str, part: str, like: str = "btn8") -> dict:
    """Start a chip of your own: directory/<part> with a working chip under the new part's name, to change into
    what you want: its Verilog, chip.json (part number, clock, reset and SPI pins) and test.py. like: the
    example to start from, btn8 (eight buttons without bounce, read over SPI) or qdec16 (a rotary encoder
    counter with registers and an interrupt). Then check(own_chip={'path': ...}), create(symbol={...}) with
    the pins it returns, and run_firmware(..., chips=[path]). Returns {path, files}."""
    if not isinstance(part, str) or not PART.fullmatch(part):
        raise ValueError(f"part must be 4 to 32 letters and digits, a letter first, got {part!r}")
    known = sorted(p.parent.name for p in EXAMPLES.glob("*/chip.json"))
    if like not in known:
        raise ValueError(f"like must be one of {', '.join(known)}, got {like!r}")
    dest = Path(directory) / part.lower()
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
    This runs the chip's code and its tests on this computer. Returns {part, status, passed, tests_passed: how
    many, tests_failed: [{test, why, waves}], symbol_pins}: a failed test has a waveform file for GTKWave or
    Surfer; without tests the chip is 'not checked'. An error in the Verilog is raised with its file and line. symbol_pins
    is what create(symbol={...}) takes as pins; give the symbol the part number as its name.
    stage 'layout': after its tests, make it into gates of an open chip kit, place and wire them, and check
    the result: design rules, layout against gates, timing, and the same tests on the gates (LibreLane; some minutes).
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
    Adds fpga: {status, passed, checks_passed, checks_failed, clocks, used, pins, files}. files.chip given to
    run_firmware's chips runs what was fitted with real firmware. It makes files, and loads nothing onto a device."""
    return C.check(path, stage, kit, maker)
