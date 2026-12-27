"""A chip's Verilog fitted to an FPGA, a chip that can be loaded with a design: Lattice's iCE40 family, with open source tools.

Yosys makes the FPGA's logic cells of it, nextpnr places and wires them and measures the speed, and IceStorm writes the bitstream, the
file the FPGA is loaded with. What is simulated then is that file: IceStorm reads it back into Verilog, and the chip's own test.py and
run_firmware run on that. Nothing here writes to a device.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..verdict import verdict
from .build import Built, _find, _run, ports, shortened, width
from .description import Description

RAM = Path(__file__).parents[1] / "data" / "silicon" / "ice40_ram.v"
CHIP = "chip.json"
FOLDER = "fpga"                     # beside the chip.json
TOOLS_ENV = "FPGA_TOOLS"
HOW_TO_GET = ("Ubuntu: apt install yosys nextpnr-ice40 fpga-icestorm. Windows: in MSYS2, pacman -S mingw-w64-ucrt-x86_64-yosys "
              f"mingw-w64-ucrt-x86_64-nextpnr mingw-w64-ucrt-x86_64-icestorm, then {TOOLS_ENV}=C:\\msys64\\ucrt64\\bin")
SECONDS = 900                       # for each program
MADE = "boardman_pins"              # the module around the chip with a port for each pin, p0, p1...: their names suit every program
READ_BACK = "boardman_bitstream"
FITS, SPEED, TESTS = "fits the FPGA", "clock speed", "its own tests on the bitstream"
CELLS = {"ICESTORM_LC": "logic cells", "ICESTORM_RAM": "RAM blocks"}
READ_BACK_CELLS = re.compile(r"SB_(LUT4|CARRY|DFF\w*|RAM40_4K\w*|IO)")   # what of an FPGA the bitstream is read back with: no PLL or multiplier
CLOCK_PORTS = ("C", "RCLK", "WCLK", "RCLKN", "WCLKN", "INPUT_CLK", "OUTPUT_CLK")      # of those cells
IO_STANDARDS = ("SB_LVCMOS", "SB_LVTTL")    # what a pin's cell can be set to and read back: neither a pull-up nor a differential input is in the Verilog
SIMULATION_ONLY = "What only a simulation needs, like $stop and assert, goes between `ifndef SYNTHESIS and `endif"
LATCH = "That can be a latch, a register without a clock, which this FPGA doesn't have"
WATCHERS = ("assert", "assume", "cover", "check", "print")      # Yosys's cells for assertions and $display: no logic of the chip's
ENDINGS = ("bin", "v", "timing.json", "log")        # of the files made, <top>.fitted.<ending>; no others are deleted
# icebox_vlog up to at least December 2026 takes the 5k die's RAM tiles for the 1k die's, which have the bits of the two clock edges the
# other way round (IceStorm's own docs/source/ram_tile.rst, and nextpnr's bitstream.cc). A version without these lines is taken for mended
EDGES_FAULT = 'if ic.device == "8k":\n        negclk_rd ='
RAM_START = ("a real iCE40's RAM blocks were seen to read as 0 for about 3 us after loading, whatever they start with: hold the chip in reset "
             "longer than that")
NO_FAULTS = ("WIDTH", "UNOPTFLAT", "LATCH")      # how Yosys writes some gates, and the latch in a pin's cell, which Verilator would refuse


@dataclass(frozen=True)
class Device:
    """A pin is its number, or in a ball package its name (K9). arch, package: nextpnr's names; back: IceStorm's name of the package. clock: the
    pin a clock goes to unless told otherwise, on a global line, which carries max_mhz at most. cells, rams: how many the part is sold with.
    loads_ms: from power to working, from its flash at the slowest rate, which is the default. free: the pins that have no other job;
    other: {pin: the job it has too}, never chosen by boardman."""
    arch: str
    package: str
    back: str
    clock: int | str
    max_mhz: float
    cells: int
    rams: int
    loads_ms: int
    free: tuple
    other: dict


# Sizes, max_mhz and loads_ms: Lattice's data sheets FPGA-DS-02008 (2.4, tables 4.21, 4.23) and FPGA-DS-02029 (4.1, tables 2.1, 4.26, 4.28). nextpnr would use all 7680 cells of the HX4K's die
FLASH = "is also a pin of the flash memory the FPGA loads itself from"
# Pin numbers from IceStorm's tables, their jobs from Lattice's data sheets and pinouts; tests/test_fpga.py compares them with KiCad's symbols
DEVICES = {
    "ICE40UP5K-SG48": Device(
        "up5k", "sg48", "sg48", 35, 185, 5280, 30, 140, (2, 3, 4, 6, *range(9, 14), 18, 19, 20, 21, 23, 25, 26, 27, 28, 31, 32, *range(34, 39), *range(42, 49)),
        {**dict.fromkeys(range(14, 18), FLASH), **dict.fromkeys((39, 40, 41), "can only pull low (open drain, for an LED)")}),
    "ICE40HX4K-TQ144": Device(
        "hx4k", "tq144", "tq144:4k", 21, 275, 3520, 20, 230,
        (*range(1, 5), *range(7, 13), *range(15, 27), 28, 29, *range(31, 35), 37, 38, 39, *range(41, 46), 47, 48, 49, 52, 55, 56, 60, 61, 62,
         *range(73, 77), *range(78, 86), 87, 88, 90, 91, *range(93, 100), 101, 102, *range(104, 108), 110, *range(112, 123), 124, 125, 128, 129,
         130, *range(134, 140), *range(141, 145)),
        {**dict.fromkeys((67, 68, 70, 71), FLASH), **dict.fromkeys((63, 64), "also chooses the design to load, on a board that uses that")}),
    "ICE40HX8K-BG121": Device(          # the HX4K's die, sold whole
        "hx8k", "bg121", "bg121", "G1", 275, 7680, 32, 230,
        (*"A1 A2 A3 A4 A5 A6 A7 A8 A9 A10 A11 B1 B2 B3 B4 B5 B6 B7 B8 B9 B11 C1 C2 C3 C4 C7 C8 C9 C11 D1 D2 D3 D5 D7 D9 D10 D11 E1 E2 E3 E8 E9 "
          "E10 E11 F1 F2 F3 F4 F9 F10 F11 G1 G2 G3 G8 G9 G10 G11 H1 H2 H3 H7 H10 H11 J1 J2 J3 J4 J5 J7 J8 J10 J11 K1 K2 K3 K4 K5 K6 K7 K11 "
          "L1 L2 L3 L4 L5 L7".split(),),
        {**dict.fromkeys(("J9", "K9", "K10", "L10"), FLASH), **dict.fromkeys(("H9", "L8"), "also chooses the design to load, on a board that uses that")}),
}
DEFAULT = "ICE40UP5K-SG48"


class Refused(ValueError):
    """The FPGA or its tools can't take this design; the text says why."""


def _tools() -> dict:
    """{yosys, nextpnr, icepack, vlog: icebox_vlog, which is Python}. On Windows also from the folder Verilator is in."""
    folder = os.environ.get(TOOLS_ENV)
    if folder and not Path(folder).is_dir():
        raise FileNotFoundError(f"{TOOLS_ENV}={folder}: no such folder; it must hold yosys, nextpnr-ice40 and icepack. {HOW_TO_GET}")
    verilator = os.environ.get("VERILATOR", "")
    beside = Path(verilator) if Path(verilator).is_dir() and verilator else None
    out = {k: _find(TOOLS_ENV, (n,), beside, HOW_TO_GET) for k, n in (("yosys", "yosys"), ("nextpnr", "nextpnr-ice40"), ("icepack", "icepack"))}
    bin_ = out["icepack"].parent
    # OSS CAD Suite's own icebox_vlog in bin is a shell script around the one in libexec
    for f in (bin_.parent / "libexec" / "icebox_vlog", bin_ / "icebox_vlog.py", bin_ / "icebox_vlog"):
        if f.is_file():
            return {**out, "vlog": f}
    raise FileNotFoundError(f"no icebox_vlog beside {out['icepack']}: it comes with IceStorm. {HOW_TO_GET}")


# ----------------------------------------------------------------------------- pins
def device(desc: Description) -> tuple[str, Device]:
    name = desc.fpga.get("device", DEFAULT)
    if name not in DEVICES:
        raise ValueError(f"{desc.path}: fpga.device must be one of {', '.join(DEVICES)}, got {name!r}")
    return name, DEVICES[name]


def place(built: Built) -> tuple[dict, list]:
    """({chip pin: package pin} of every pin, [those the chip.json placed]): what the chip.json says, then the clock's pin and the free ones in
    their order, so that the same chip always gets the same pins."""
    name, dev = device(built.description)
    given = {}
    for pin, number in built.description.fpga.get("pins", {}).items():
        try:
            pin = built.pins[built.number(pin)].name
        except KeyError as e:
            raise ValueError(f"{built.description.path}: fpga.pins: {e.args[0]}") from None
        if number not in dev.free and number not in dev.other:
            raise ValueError(f"{built.description.path}: fpga.pins: pin {number} of {name} can't be used by a design")
        if number in given.values():
            raise ValueError(f"{built.description.path}: fpga.pins: pin {number} is given twice")
        given[pin] = number
    chosen = [p.name for p in built.pins if p.name not in given]
    left = [n for n in dev.free if n not in given.values()]
    if len(chosen) > len(left):
        raise Refused(f"it has {len(built.pins)} pins, and {name} has {len(left)} free for the {len(chosen)} that fpga.pins doesn't place "
                      f"(and {len(dev.other)} with another job too, which only fpga.pins can give out)")
    clock = built.pins[built.number(built.description.clock)].name
    if clock in chosen and dev.clock in left:
        given[clock] = left.pop(left.index(dev.clock))
    for pin in chosen:
        if pin not in given:
            given[pin] = left.pop(0)
    return {p.name: given[p.name] for p in built.pins}, [p.name for p in built.pins if p.name not in chosen]


def notes(desc: Description, pins: dict) -> list[str]:
    """What to know of the pins that have another job too."""
    dev = device(desc)[1]
    return [f"pin {n} ({p}) {dev.other[n]}" for p, n in pins.items() if n in dev.other]


def around(built: Built) -> str:
    """Verilog: the chip with a port of one bit for each pin."""
    heads = ", ".join(f"{p.way} wire p{i}" for i, p in enumerate(built.pins))
    joined = ", ".join(f".{port}({{{', '.join(f'p{i}' for i in on)}}})" for port, on in ports(built.pins).items())
    return f"module {MADE} ({heads});\n {built.description.top} chip ({joined});\nendmodule\n"


def as_before(built: Built, bitstream: str) -> str:
    """Verilog: a module with the chip's name and ports around what was read back from the bitstream."""
    header = re.search(rf"^module {READ_BACK} \((.*?)\);", bitstream, re.S | re.M)
    there = set(re.findall(r"\bp\d+\b", header[1])) if header else set()
    if lost := [p.name for i, p in enumerate(built.pins) if p.output and f"p{i}" not in there]:
        raise Refused(f"the bitstream has no output {', '.join(lost)}")
    heads = [f"{built.pins[on[0]].way} wire {width(built.pins, on)}{port}" for port, on in ports(built.pins).items()]
    joined = [f".p{i}({p.name})" for i, p in enumerate(built.pins) if f"p{i}" in there]
    return f"module {built.description.top} ({', '.join(heads)});\n {READ_BACK} {READ_BACK}_ ({', '.join(joined)});\nendmodule\n"


def _ram_edges(bitstream: str, swapped: bool) -> str:
    """The Verilog that was read back, with one module for every RAM block: one that works on a falling edge gets that clock inverted.
    swapped: the reading and the writing clock's edges stand the wrong way round (EDGES_FAULT)."""
    def block(m):
        falling = {"R": bool(m[1]), "W": bool(m[2])}
        if swapped:
            falling = {"R": falling["W"], "W": falling["R"]}
        return "SB_RAM40_4K" + re.sub(r"\.([RW])CLKN?\((.*?)\)", lambda c: f".{c[1]}CLK({'~' * falling[c[1]]}{c[2]})", m[3])
    return re.sub(r"\bSB_RAM40_4K(NR)?(NW)?\b( #\(.*?\n\);)", block, bitstream, flags=re.S)


# ----------------------------------------------------------------------------- the programs
def _step(cmd: list, cwd: Path, log: Path, refuses: bool = False) -> str:
    """Runs a program and returns what it printed; log gets it too. refuses: an error of its own (ERROR: ...) is about the design."""
    r = _run(cmd, cwd, SECONDS, Path(cmd[0]))
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"$ {' '.join(map(str, cmd))}\n{r.stdout}{r.stderr}\n")
    if r.returncode:
        said = (r.stdout + r.stderr).splitlines()
        errors = [ln for ln in said if "ERROR" in ln]
        if any("check -assert" in ln for ln in errors):         # what it found is in its warnings
            errors += [ln for ln in said[max(i for i, ln in enumerate(said) if "Executing CHECK pass" in ln):] if "Warning" in ln]
        text = shortened("\n".join(errors) or r.stderr or r.stdout, f"{cwd.name}-{Path(cmd[0]).stem}")
        raise (Refused if refuses and errors else RuntimeError)(f"{Path(cmd[0]).stem}: {text}")
    return r.stdout + r.stderr


def _quoted(p: Path) -> str:
    return f'"{p.as_posix()}"'


def _reads(desc: Description) -> list[str]:
    """Yosys's lines that read the chip's sources, from its folder. As SystemVerilog, which is what Verilator takes any of them for."""
    names = [s.relative_to(desc.folder) for s in desc.sources]
    folders = " ".join(f"-I{d}" for d in sorted({n.parent.as_posix() for n in names}) if " " not in d)     # Yosys takes no space there
    return [f"read_verilog -sv {folders} {_quoted(n)}" for n in names]


def _script(work: Path, name: str, lines: list[str]) -> Path:
    f = work / name
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f


def _use(said: str, name: str) -> dict:
    """{logic cells, RAM blocks: "n of how many"} from nextpnr's list. A design that needs more is refused."""
    need = {cell: (int(n), int(have)) for cell, n, have in re.findall(r"(\w+):\s*(\d+)/\s*(\d+)\s+\d+%", said)}
    dev = DEVICES[name]
    sold = {"ICESTORM_LC": dev.cells, "ICESTORM_RAM": dev.rams}
    use = {cell: f"{need[cell][0]} {CELLS[cell]} of {have}" for cell, have in sold.items() if cell in need}
    if over := [text for cell, text in use.items() if need[cell][0] > sold[cell]]:
        raise Refused(f"it needs {' and '.join(over)} that {name} has")
    return {CELLS[cell]: f"{need[cell][0]} of {have}" for cell, have in sold.items() if cell in need and need[cell][0]}


def _cells(gates: dict, built: Built) -> tuple[set, int]:
    """({the chip's inputs that clock something}, how many other nets do) in Yosys's gates. A cell that can't be read back is refused;
    a $scopeinfo is Yosys's own note."""
    module = gates["modules"][MADE]
    if other := sorted({c["type"] for c in module["cells"].values() if not READ_BACK_CELLS.fullmatch(c["type"]) and c["type"][0] != "$"}):
        raise Refused(f"it uses the FPGA's own {', '.join(other)}, which can't be read back from the bitstream, so not be tested here")
    for c in [c["parameters"] for c in module["cells"].values() if c["type"] == "SB_IO"]:
        if "1" in c.get("PULLUP", "0") or c.get("IO_STANDARD", IO_STANDARDS[0]) not in IO_STANDARDS:
            raise Refused("it uses an SB_IO with a pull-up or a differential input, which can't be read back from the bitstream, so not be tested here")
    clocks = {c["connections"][p][0] for c in module["cells"].values() for p in CLOCK_PORTS if c["connections"].get(p)}
    clocks = {bit for bit in clocks if isinstance(bit, int)}            # the others are constants
    inputs = {module["ports"][f"p{i}"]["bits"][0]: p.name for i, p in enumerate(built.pins) if not p.output}
    return {inputs[b] for b in clocks if b in inputs}, len([b for b in clocks if b not in inputs])


def _speed(report: dict, built: Built, wanted: dict, max_mhz: float, clocked: tuple[set, int]) -> tuple[dict, list, str | None]:
    """({clock: {needs_mhz, reaches_mhz}}, [the clocks that are too fast], what the measured speeds don't cover or None). clocked: what
    _cells says: a clock without a path from register to register isn't in the report."""
    def name(net: str) -> str:
        net = re.sub(r"(\$SB_IO_IN)?(_\$glb_clk)?$", "", net)
        if net.startswith("chip."):
            return net.removeprefix("chip.")
        m = re.match(r"p(\d+)(?=$|_)", net)
        return built.pins[int(m[1])].name + net[m.end():] if m and int(m[1]) < len(built.pins) else net
    clocks, slow, inside, missing = {}, [], 0, []
    inputs = {p.name for p in built.pins if not p.output}
    for net, f in report.get("fmax", {}).items():               # a clock made inside the chip is taken for as fast as the chip's
        clock = name(net) if name(net) not in clocks else net
        needs, reaches = wanted.get(clock, built.description.hz / 1e6), min(f["achieved"], max_mhz)
        clocks[clock] = {"needs_mhz": needs, "reaches_mhz": math.floor(reaches * 100) / 100}
        slow += [clock] * (reaches < needs)
        inside += clock not in inputs
    for clock in sorted(clocked[0] - set(clocks)):
        needs = wanted.get(clock, built.description.hz / 1e6)
        if needs > max_mhz:
            clocks[clock] = {"needs_mhz": needs, "reaches_mhz": max_mhz}
            slow.append(clock)
        else:
            missing.append(clock)
    if clocked[1] > inside:
        missing.append(f"{clocked[1] - inside} of the clocks made inside the chip")
    ends = {tuple(re.sub(r"^(posedge|negedge) ", "", p[k]) for k in ("from", "to")) for p in report.get("critical_paths", [])}
    between = sorted({" and ".join(sorted((name(a), name(b)))) for a, b in ends if a != b and "<async>" not in (a, b)})
    left = [f"no path from register to register on {', '.join(missing)}, so no speed was measured there"] if missing else []
    left += [f"signals that go between the clocks {'; '.join(between)}"] if between else []
    if not clocks and not left:
        left = ["nothing in it is clocked"]
    return clocks, slow, "; ".join(left) or None


# ----------------------------------------------------------------------------- the stage
def _files_read(deps: Path, folder: Path, not_in: tuple) -> list[str]:
    """The user's files that Yosys read, by its own list, relative to the chip's folder."""
    named = [n.replace("\\ ", " ") for n in re.split(r"(?<!\\)\s+", deps.read_text(encoding="utf-8").partition(": ")[2]) if n]
    there = {f for n in named if (f := (folder / n).resolve()).is_file() and not any(f.is_relative_to(d) for d in not_in)}
    return sorted(Path(os.path.relpath(f, folder)).as_posix() for f in there)


def mark(folder: Path, files: list[str]) -> str:
    """A mark of the files a fitted design is made from. One that is gone changes it too."""
    h = hashlib.sha256()
    for f in files:
        h.update(f.encode() + b"\0" + ((folder / f).read_bytes() if (folder / f).is_file() else b"gone") + b"\0")
    return h.hexdigest()[:16]


def fresh(desc: Description) -> None:
    """Raises when desc is a fitted design and a file it was made from has been changed since. One that was copied away from them is taken."""
    made, source = desc.fpga.get("made_from"), desc.folder.parent
    if made and any((source / f).is_file() for f in made["files"]) and mark(source, made["files"]) != made["mark"]:
        raise ValueError(f"{desc.path} is of an earlier state of {source}: fit it again with check(own_chip={{'path': ..., 'stage': '{FOLDER}'}})")


def clear(desc: Description) -> Path:
    """The folder for the fitted design. An earlier one's files are deleted, and nothing else that is in there."""
    out = desc.folder / FOLDER
    chip = out / CHIP
    if chip.is_file() and "made_from" not in chip.read_text(encoding="utf-8", errors="replace"):
        raise FileExistsError(f"{chip} is not one that boardman made, and the fitted design's goes there: move it")
    for f in (chip, *(f for end in ENDINGS for f in out.glob(f"*.fitted.{end}"))):       # also of a chip.json with another top
        f.unlink(missing_ok=True)
    return out


def fit(built: Built, tests) -> dict:
    """Fit the chip and check it. tests(verilog) runs the chip's own tests on what was read back from the bitstream.
    {status, passed, why?, device, checks_passed: [names], checks_failed: [{check, why | too_fast_for_it | tests_failed}],
    clocks: {name: {needs_mhz, reaches_mhz}}, used,
    pins: {chip pin: package pin}, pins_from_chip_json: [those it placed; boardman chose the rest], notes?, files: {bitstream, chip, verilog, timing, log}}"""
    tools, desc = _tools(), built.description
    name = device(desc)[0]
    out = clear(desc)
    head = {"device": name}
    try:
        pins, placed = place(built)
    except Refused as e:
        return {**verdict(True), **head, "checks_passed": [], "checks_failed": [{"check": FITS, "why": str(e)}]}
    out.mkdir(exist_ok=True)
    head |= {"pins": pins, "pins_from_chip_json": placed}
    if known := notes(desc, pins):
        head["notes"] = known
    files = {"log": str(out / f"{desc.top}.fitted.log")}
    with tempfile.TemporaryDirectory(prefix="boardman-fpga-", ignore_cleanup_errors=True) as tmp:
        try:
            return _fitted(built, tests, tools, head, files, out, Path(tmp))
        except Refused as e:
            return {**verdict(True), **head, "checks_passed": [], "checks_failed": [{"check": FITS, "why": str(e)}], "files": files}
        except subprocess.TimeoutExpired as e:
            return {**verdict([], f"{Path(e.cmd[0]).stem} was still running after {SECONDS} s and was stopped"), **head, "files": files}


def _fitted(built: Built, tests, tools: dict, head: dict, files: dict, out: Path, work: Path) -> dict:
    desc, log, name = built.description, Path(files["log"]), head["device"]
    dev, pins = DEVICES[name], head["pins"]
    (work / "around.v").write_text(around(built), encoding="utf-8")
    script = _script(work, "gates.ys", [*_reads(desc), f"read_verilog {_quoted(work / 'around.v')}",
                                        f"hierarchy -top {MADE}", "proc", f"delete {' '.join(f't:${c}' for c in WATCHERS)}", "opt_clean",
                                        f"synth_ice40 -top {MADE} -json {_quoted(work / 'gates.json')}"])
    try:
        _step([tools["yosys"], "-Q", "-T", "-E", work / "read", "-s", script], desc.folder, log, refuses=True)      # in the chip's folder: $readmemh
    except Refused as e:
        hint = SIMULATION_ONLY if re.search(r"\$stop|\$finish|assert|outside initial|syntax error", str(e)) else ""
        raise Refused(f"{e} {hint}".strip()) from None
    files_read = [desc.path.name, *_files_read(work / "read", desc.folder, (work.resolve(), tools["yosys"].resolve().parent.parent / "share"))]
    made_from = {"files": files_read, "mark": mark(desc.folder, files_read)}
    clocked = _cells(json.loads((work / "gates.json").read_text(encoding="utf-8")), built)

    clocks = {desc.clock: desc.hz, **({desc.spi.sck: desc.spi.hz} if desc.spi else {})}
    mhz = {built.pins[i].name: hz / 1e6 for n, hz in clocks.items() for i in [built.number(n)]}
    pcf = work / "pins.pcf"
    pcf.write_text("".join([f"set_io p{i} {pins[p.name]}\n" for i, p in enumerate(built.pins)]
                           + [f"set_frequency p{i} {mhz[p.name]:.6f}\n" for i, p in enumerate(built.pins) if p.name in mhz]), encoding="utf-8")
    asc, bitstream = work / "chip.asc", work / "chip.bin"
    verilog, timing = (out / f"{desc.top}.fitted.{end}" for end in ("v", "timing.json"))
    try:
        said = _step([tools["nextpnr"], f"--{dev.arch}", "--package", dev.package, "--json", work / "gates.json", "--pcf", pcf, "--asc", asc,
                      "--report", timing, "--freq", f"{desc.hz / 1e6:.6f}", "--timing-allow-fail"], work, log, refuses=True)
    except Refused as e:
        _use(log.read_text(encoding="utf-8"), name)     # it says more than nextpnr does
        raise Refused(f"{e} {LATCH if 'combinatorial loop' in str(e) else ''}".strip()) from None
    used = _use(said, name)
    report = json.loads(timing.read_text(encoding="utf-8"))
    _step([tools["icepack"], asc, bitstream], work, log)

    # what is simulated from here on comes from the bitstream alone
    back, chip = work / "back.asc", work / "back.v"
    _step([tools["icepack"], "-u", bitstream, back], work, log)
    text = _step([sys.executable, "-W", "ignore", tools["vlog"], "-s", "-n", READ_BACK, "-d", dev.back, "-p", pcf, back], work, log)
    text = _ram_edges(text, dev.arch == "up5k" and EDGES_FAULT in tools["vlog"].read_text(encoding="utf-8"))
    chip.write_text(text, encoding="utf-8")
    (work / "as_before.v").write_text(as_before(built, text), encoding="utf-8")
    ram = [f"read_verilog {_quoted(RAM)}"] if "SB_RAM40_4K" in text else []
    script = _script(work, "back.ys", [*ram, f"read_verilog {_quoted(chip)}", f"read_verilog {_quoted(work / 'as_before.v')}", f"hierarchy -check -top {desc.top}",
                                       "proc", "flatten", "opt_clean", "check -assert", f"write_verilog -noattr {_quoted(verilog)}"])
    try:
        _step([tools["yosys"], "-Q", "-T", "-s", script], work, log, refuses=True)
    except Refused as e:
        raise Refused(f"what it uses of the FPGA can't be read back from the bitstream, so not be tested: {e}") from None
    verilog.write_text(f"/* verilator lint_off {' */ /* verilator lint_off '.join(NO_FAULTS)} */\n" + verilog.read_text(encoding="utf-8"), encoding="utf-8")

    speeds, slow, unmeasured = _speed(report, built, mhz, dev.max_mhz, clocked)
    done, passed, failed, unknown = tests(verilog), [FITS], [], {}
    if slow:
        failed.append({"check": SPEED, "too_fast_for_it": slow})
    elif unmeasured:
        unknown[SPEED] = unmeasured
    else:
        passed.append(SPEED)
    if done["passed"]:
        passed.append(TESTS)
    elif done["passed"] is None:
        unknown[TESTS] = done["why"]
    else:
        failed.append({"check": TESTS, "tests_failed": done.get("tests_failed", []), **({"why": done["why"]} if "why" in done else {})})
    files |= {"verilog": str(verilog), "timing": str(timing)}
    if mark(desc.folder, files_read) != made_from["mark"]:
        raise ValueError(f"a file of {desc.folder} was changed while it was being fitted: fit it again")
    if not failed:                      # nothing to load or to run firmware against that is known to be wrong
        fitted = {k: v for k, v in json.loads(desc.path.read_text(encoding="utf-8-sig")).items() if k != "layout"}
        fitted |= {"sources": [verilog.name], "fpga": {"device": name, "pins": pins, "made_from": made_from}}
        (out / CHIP).write_text(json.dumps(fitted, indent=1), encoding="utf-8")
        files |= {"bitstream": str(shutil.copy2(bitstream, out / f"{desc.top}.fitted.bin")), "chip": str(out / CHIP)}
    if "RAM blocks" in used:
        head["notes"] = [*head.get("notes", []), RAM_START]
    why = "Not checked: " + "; ".join(f"{n}: {w}" for n, w in unknown.items()) if unknown else None
    return {**verdict(failed, why, partly=True), **head, "checks_passed": passed, "checks_failed": failed,
            "clocks": speeds, "used": used, "files": files}
