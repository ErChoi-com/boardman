"""A chip's Verilog fitted to an FPGA, a chip that can be loaded with a design: Lattice's iCE40 family, with open source tools.

Yosys makes the FPGA's logic cells of it, nextpnr places and wires them and measures the speed, and IceStorm writes the bitstream, the
file the FPGA is loaded with. What is simulated then is that file: IceStorm reads it back into Verilog, and the chip's own test.py and
run_firmware run on that. Nothing here writes to a device.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..verdict import verdict
from .build import Built, Pin, _find, _run, shortened
from .description import Description, pin_key

RAM = Path(__file__).parents[1] / "data" / "silicon" / "ice40_ram.v"
FOLDER = "fpga"                     # beside the chip.json
TOOLS_ENV = "FPGA_TOOLS"
HOW_TO_GET = ("Ubuntu: apt install yosys nextpnr-ice40 fpga-icestorm. Windows: in MSYS2, pacman -S mingw-w64-ucrt-x86_64-yosys "
              f"mingw-w64-ucrt-x86_64-nextpnr mingw-w64-ucrt-x86_64-icestorm, then {TOOLS_ENV}=C:\\msys64\\ucrt64\\bin")
SECONDS = 900                       # for each program
MADE = "boardman_pins"              # the module around the chip with a port for each pin, p0, p1...: their names suit every program
READ_BACK = "boardman_bitstream"
FITS, SPEED, TESTS = "fits the FPGA", "clock speed", "its own tests on the bitstream"
CELLS = {"ICESTORM_LC": "logic cells", "ICESTORM_RAM": "RAM blocks"}
READ_BY_VERILOG = {".v", ".sv", ".vh", ".svh", ".hex", ".mem", ".json"}
# icebox_vlog up to at least December 2026 takes the 5k die's RAM tiles for the 1k die's, which have the bits of the two clock edges the
# other way round (IceStorm's own docs/source/ram_tile.rst, and nextpnr's bitstream.cc). A version without these lines is taken for mended
EDGES_FAULT = 'if ic.device == "8k":\n        negclk_rd ='
NO_FAULTS = ("WIDTH", "UNOPTFLAT")  # how Yosys writes some gates, which Verilator would refuse
MADE_HERE = {FOLDER, "layout", "waves", "firmware"}


@dataclass(frozen=True)
class Device:
    """arch, package: nextpnr's names; back: IceStorm's name of the package. clock: the pin a clock goes to unless told otherwise, on a global
    line. free: the pins that have no other job; other: {pin: the job it has too}, never chosen by boardman."""
    arch: str
    package: str
    back: str
    clock: int
    free: tuple
    other: dict


FLASH = "is also a pin of the flash memory the FPGA loads itself from"
# Pin numbers from IceStorm's tables, their jobs from Lattice's data sheets and pinouts; tests/test_fpga.py compares them with KiCad's symbols
DEVICES = {
    "ICE40UP5K-SG48": Device(
        "up5k", "sg48", "sg48", 35, (2, 3, 4, 6, *range(9, 14), 18, 19, 20, 21, 23, 25, 26, 27, 28, 31, 32, *range(34, 39), *range(42, 49)),
        {**dict.fromkeys(range(14, 18), FLASH), **dict.fromkeys((39, 40, 41), "can only pull low (open drain, for an LED)")}),
    "ICE40HX4K-TQ144": Device(
        "hx4k", "tq144", "tq144:4k", 21,
        (*range(1, 5), *range(7, 13), *range(15, 27), 28, 29, *range(31, 35), 37, 38, 39, *range(41, 46), 47, 48, 49, 52, 55, 56, 60, 61, 62,
         *range(73, 77), *range(78, 86), 87, 88, 90, 91, *range(93, 100), 101, 102, *range(104, 108), 110, *range(112, 123), 124, 125, 128, 129,
         130, *range(134, 140), *range(141, 145)),
        {**dict.fromkeys((67, 68, 70, 71), FLASH), **dict.fromkeys((63, 64), "also chooses the design to load, on a board that uses that")}),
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


def _ports(pins: tuple[Pin, ...]) -> dict:
    """{port: [the numbers of its pins, highest bit first]}."""
    out: dict = {}
    for i, p in enumerate(pins):
        out.setdefault(p.port, []).append(i)
    return out


def _joined(pins: tuple[Pin, ...], module: str) -> str:
    """An instance of the module with the chip's ports, each on its pins' wires p0, p1..."""
    ports = [f".{port}({{{', '.join(f'p{i}' for i in on)}}})" for port, on in _ports(pins).items()]
    return f"{module} chip ({', '.join(ports)});"


def around(built: Built) -> str:
    """Verilog: the chip with a port of one bit for each pin."""
    ports = ", ".join(f"{'output' if p.output else 'input'} wire p{i}" for i, p in enumerate(built.pins))
    return f"module {MADE} ({ports});\n {_joined(built.pins, built.description.top)}\nendmodule\n"


def as_before(built: Built, bitstream: str) -> str:
    """Verilog: a module with the chip's name and ports around what was read back from the bitstream."""
    header = re.search(rf"^module {READ_BACK} \((.*?)\);", bitstream, re.S | re.M)
    there = set(re.findall(r"\bp\d+\b", header[1])) if header else set()
    if lost := [p.name for i, p in enumerate(built.pins) if p.output and f"p{i}" not in there]:
        raise Refused(f"the bitstream has no output {', '.join(lost)}")
    ports, wires = [], []
    for port, on in _ports(built.pins).items():
        ends = [re.search(r"\[(\d+)\]$", built.pins[i].name) for i in (on[0], on[-1])]
        out = built.pins[on[0]].output
        ports.append(f"{'output' if out else 'input'} wire {f'[{ends[0][1]}:{ends[1][1]}] ' if ends[0] else ''}{port}")
        wires += [f" assign {built.pins[i].name} = p{i};" if out else f" assign p{i} = {built.pins[i].name};" for i in on]
    return "\n".join([f"module {built.description.top} ({', '.join(ports)});", f" wire {', '.join(f'p{i}' for i in range(len(built.pins)))};", *wires,
                      f" {READ_BACK} chip ({', '.join(f'.{p}({p})' for p in sorted(there))});", "endmodule", ""])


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
        errors = [ln for ln in (r.stdout + r.stderr).splitlines() if "ERROR" in ln]
        text = shortened("\n".join(errors) or r.stderr or r.stdout, f"{cwd.name}-{Path(cmd[0]).stem}")
        raise (Refused if refuses and errors else RuntimeError)(f"{Path(cmd[0]).stem}: {text}")
    return r.stdout + r.stderr


def _quoted(p: Path) -> str:
    return f'"{p.as_posix()}"'


def _reads(desc: Description) -> list[str]:
    """Yosys's lines that read the chip's sources, from its folder. It takes no space in an option, so a folder of that sort is left out:
    files that are included from beside the file that names them are found all the same."""
    names = [s.relative_to(desc.folder) for s in desc.sources]
    folders = " ".join(f"-I{d}" for d in sorted({n.parent.as_posix() for n in names}) if " " not in d)
    return [f"read_verilog {'-sv ' if n.suffix == '.sv' else ''}{folders} {_quoted(n)}" for n in names]


def _script(work: Path, name: str, lines: list[str]) -> Path:
    f = work / name
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f


def _full(said: str, name: str) -> str | None:
    """What a design needs more of than the FPGA has, from nextpnr's list."""
    over = [f"{n} {CELLS.get(cell, cell)} of {have}" for cell, n, have in re.findall(r"(\w+):\s*(\d+)/\s*(\d+)\s+\d+%", said) if int(n) > int(have)]
    return f"it needs {' and '.join(dict.fromkeys(over))} that {name} has" if over else None


def _speed(report: dict, built: Built, wanted: dict) -> tuple[dict, str | None]:
    """({clock: {needs_mhz, reaches_mhz}}, what the measured speeds don't cover or None)."""
    def name(net: str) -> str:
        m = re.match(r"p(\d+)(?![\w.])", net)
        return built.pins[int(m[1])].name if m and int(m[1]) < len(built.pins) else re.sub(r"\$.*", "", net).removeprefix("chip.")
    clocks = {}
    for net, f in report.get("fmax", {}).items():               # a clock made inside the chip is taken for as fast as the chip's
        clocks[name(net)] = {"needs_mhz": wanted.get(name(net), built.description.hz / 1e6), "reaches_mhz": round(f["achieved"], 1)}
    ends = {tuple(re.sub(r"^(posedge|negedge) ", "", p[k]) for k in ("from", "to")) for p in report.get("critical_paths", [])}
    between = sorted({" and ".join(sorted((name(a), name(b)))) for a, b in ends if a != b and "<async>" not in (a, b)})
    if not clocks:
        return clocks, "the tools found no path from register to register, so no speed was measured"
    return clocks, f"signals that go between the clocks {'; '.join(between)}" if between else None


# ----------------------------------------------------------------------------- the stage
def of(desc: Description) -> str:
    """A mark of what a fitted design is made from: its chip.json and every file beside or below it that Verilog may read."""
    h = hashlib.sha256()
    for f in sorted(p for p in desc.folder.rglob("*") if p.is_file() and p.suffix in READ_BY_VERILOG):
        if f.relative_to(desc.folder).parts[0] not in MADE_HERE:
            h.update(f.relative_to(desc.folder).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def fresh(desc: Description) -> None:
    """Raises when desc is a fitted design whose Verilog has been changed since."""
    source = desc.folder.parent / "chip.json"
    if (mark := desc.fpga.get("made_from")) and source.is_file():
        from .description import load
        if of(load(source)) != mark:
            raise ValueError(f"{desc.path} is of an earlier {source}: fit it again with check(own_chip={{'path': ..., 'stage': '{FOLDER}'}})")


def clear(desc: Description) -> Path:
    """The folder for the fitted design, without an earlier one's."""
    out = desc.folder / FOLDER
    shutil.rmtree(out, ignore_errors=True)
    if out.exists():
        raise OSError(f"{out} can't be deleted: a file in it is still open")
    return out


def fit(built: Built, tests) -> dict:
    """Fit the chip and check it. tests(verilog) runs the chip's own tests on what was read back from the bitstream.
    {status, passed, why?, device, checks_passed: [names], checks_failed: [{check, why | too_fast_for_it | tests_failed}],
    clocks: {name: {needs_mhz, reaches_mhz}}, used,
    pins: {chip pin: package pin}, pins_from_chip_json: [those it placed; boardman chose the rest], notes?, files: {bitstream, chip, verilog, timing, log}}"""
    tools, desc = _tools(), built.description
    name, dev = device(desc)
    out = clear(desc)
    head = {"device": name}
    try:
        pins, placed = place(built)
    except Refused as e:
        return {**verdict(True), **head, "checks_passed": [], "checks_failed": [{"check": FITS, "why": str(e)}]}
    out.mkdir()
    head |= {"pins": pins, "pins_from_chip_json": placed}
    if notes := [f"pin {n} ({p}) {dev.other[n]}" for p, n in pins.items() if n in dev.other]:
        head["notes"] = notes
    files = {"log": str(out / f"{desc.top}.log")}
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
                                        f"synth_ice40 -top {MADE} -json {_quoted(work / 'gates.json')}"])
    _step([tools["yosys"], "-Q", "-T", "-s", script], desc.folder, log, refuses=True)      # in the chip's folder: $readmemh

    clocks = {desc.clock: desc.hz, **({desc.spi.sck: desc.spi.hz} if desc.spi else {})}
    mhz = {built.pins[i].name: hz / 1e6 for n, hz in clocks.items() for i in [built.number(n)]}
    pcf = work / "pins.pcf"
    pcf.write_text("".join([f"set_io p{i} {pins[p.name]}\n" for i, p in enumerate(built.pins)]
                           + [f"set_frequency p{i} {mhz[p.name]:.6f}\n" for i, p in enumerate(built.pins) if p.name in mhz]), encoding="utf-8")
    asc, bitstream, timing = work / "chip.asc", out / f"{desc.top}.bin", out / f"{desc.top}.timing.json"
    try:
        said = _step([tools["nextpnr"], f"--{dev.arch}", "--package", dev.package, "--json", work / "gates.json", "--pcf", pcf, "--asc", asc,
                      "--report", timing, "--freq", f"{desc.hz / 1e6:.6f}", "--timing-allow-fail"], work, log, refuses=True)
    except Refused as e:
        raise Refused(_full(log.read_text(encoding="utf-8"), name) or str(e)) from None
    report = json.loads(timing.read_text(encoding="utf-8"))
    _step([tools["icepack"], asc, bitstream], work, log)

    # what is simulated from here on comes from the bitstream alone
    back, chip = work / "back.asc", work / "back.v"
    _step([tools["icepack"], "-u", bitstream, back], work, log)
    text = _step([sys.executable, "-W", "ignore", tools["vlog"], "-s", "-n", READ_BACK, "-d", dev.back, "-p", pcf, back], work, log)
    text = _ram_edges(text, dev.arch == "up5k" and EDGES_FAULT in tools["vlog"].read_text(encoding="utf-8"))
    chip.write_text(text, encoding="utf-8")
    (work / "as_before.v").write_text(as_before(built, text), encoding="utf-8")
    verilog = out / f"{desc.top}.v"
    ram = [f"read_verilog {_quoted(RAM)}"] if "SB_RAM40_4K" in text else []
    script = _script(work, "back.ys", [*ram, f"read_verilog {_quoted(chip)}", f"read_verilog {_quoted(work / 'as_before.v')}", f"hierarchy -check -top {desc.top}",
                                       "proc", "flatten", "opt_clean", "check -assert", f"write_verilog -noattr {_quoted(verilog)}"])
    _step([tools["yosys"], "-Q", "-T", "-s", script], work, log)
    verilog.write_text(f"/* verilator lint_off {' */ /* verilator lint_off '.join(NO_FAULTS)} */\n" + verilog.read_text(encoding="utf-8"), encoding="utf-8")

    fitted = {k: v for k, v in json.loads(desc.path.read_text(encoding="utf-8-sig")).items() if k != "layout"}
    fitted |= {"sources": [verilog.name], "fpga": {"device": name, "pins": pins, "made_from": of(desc)}}
    (out / "chip.json").write_text(json.dumps(fitted, indent=1), encoding="utf-8")

    speeds, unmeasured = _speed(report, built, mhz)
    done, passed, failed, unknown = tests(verilog), [FITS], [], {}
    if slow := [c for c, s in speeds.items() if s["reaches_mhz"] < s["needs_mhz"]]:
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
    if failed:
        bitstream.unlink()              # nothing to load that is known to be wrong
    else:
        files["bitstream"] = str(bitstream)
    files |= {"chip": str(out / "chip.json"), "verilog": str(verilog), "timing": str(timing)}
    why = "Not checked: " + "; ".join(f"{n}: {w}" for n, w in unknown.items()) if unknown else None
    used = {CELLS[c]: f"{u['used']} of {u['available']}" for c, u in report["utilization"].items() if c in CELLS and u["used"]}
    return {**verdict(failed, why, partly=True), **head, "checks_passed": passed, "checks_failed": failed,
            "clocks": speeds, "used": used, "files": files}
