"""A chip's Verilog fitted to an FPGA, a chip that can be loaded with a design, with open source tools. fpga_families.py has the FPGAs.

Yosys makes the FPGA's logic cells of it, nextpnr places and wires them and measures the speed, and the family's own program writes the
bitstream, the file the FPGA is loaded with. What is simulated then is that file read back into Verilog, or the placed and wired design where
no packaged program can read all of it: the chip's own test.py and run_firmware run on that. Nothing here writes to a device.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..checks.verdict import verdict
from .build import Built, Pin, _run, shortened
from .description import Description
from .fpga_families import DEFAULT, DEVICES, FITTED, Device, Family, Refused

CHIP = "chip.json"
FOLDER = "fpga"                     # beside the chip.json
SECONDS = 900                       # for each program
MADE = "boardman_pins"              # the module around the chip with a port for each pin, p0, p1...: their names suit every program
NOT_MEASURED = "hold times; the time to and from the pins (its paths are in files.timing)"
FITS, SPEED, TESTS = "fits the FPGA", "clock speed", "its own tests on "    # the last goes on with what they ran on
SIMULATION_ONLY = "What only a simulation needs, like $stop and assert, goes between `ifndef SYNTHESIS and `endif"
LATCH = "That can be a latch, a register without a clock, which these programs don't make for this FPGA"
WATCHERS = ("assert", "assume", "cover", "check", "print")      # Yosys's cells for assertions and $display: no logic of the chip's
ENDINGS = (*sorted({d.family.ending for d in DEVICES.values()}), "v", "timing.json", "log")   # of the files made, <top>.fitted.<ending>; no others are deleted
# How Yosys writes some gates, and a RAM written from two clocks, which Verilator would refuse. Its own check has looked for undriven wires
NO_FAULTS = ("WIDTH", "UNOPTFLAT", "MULTIDRIVEN", "UNDRIVEN")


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
    given, usable = {}, {str(n).upper(): n for n in (*dev.free, *dev.other)}
    for pin, number in built.description.fpga.get("pins", {}).items():
        try:
            pin = built.pins[built.number(pin)].name
        except KeyError as e:
            raise ValueError(f"{built.description.path}: fpga.pins: {e.args[0]}") from None
        if str(number).upper() not in usable:
            raise ValueError(f"{built.description.path}: fpga.pins: pin {number} of {name} can't be used by a design")
        number = usable[str(number).upper()]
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


def _ports(pins: tuple[Pin, ...]) -> dict:
    """{port: [the numbers of its pins, highest bit first]}."""
    out: dict = {}
    for i, p in enumerate(pins):
        out.setdefault(p.port, []).append(i)
    return out


def around(built: Built) -> str:
    """Verilog: the chip with a port of one bit for each pin."""
    ports = ", ".join(f"{'output' if p.output else 'input'} wire p{i}" for i, p in enumerate(built.pins))
    joined = ", ".join(f".{port}({{{', '.join(f'p{i}' for i in on)}}})" for port, on in _ports(built.pins).items())
    return f"module {MADE} ({ports});\n {built.description.top} chip ({joined});\nendmodule\n"


def as_before(built: Built, there: set) -> str:
    """Verilog: a module with the chip's name and ports around what was fitted, which has the ports there."""
    if lost := [p.name for i, p in enumerate(built.pins) if p.output and f"p{i}" not in there]:
        raise Refused(f"what was fitted has no output {', '.join(lost)}")
    ports = []
    for port, on in _ports(built.pins).items():
        ends = [re.search(r"\[(\d+)\]$", built.pins[i].name) for i in (on[0], on[-1])]
        ports.append(f"{'output' if built.pins[on[0]].output else 'input'} wire {f'[{ends[0][1]}:{ends[1][1]}] ' if ends[0] else ''}{port}")
    joined = [f".p{i}({p.name})" for i, p in enumerate(built.pins) if f"p{i}" in there]
    return f"module {built.description.top} ({', '.join(ports)});\n {FITTED} {FITTED}_ ({', '.join(joined)});\nendmodule\n"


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
    dev = DEVICES[name]
    sold, words = dev.has, dev.family.words
    need = {cell: (int(n), int(have)) for cell, n, have in re.findall(r"(\w+):\s*(\d+)/\s*(\d+)\s+\d+%", said)}
    use = {cell: f"{need[cell][0]} {words[cell]} of {have}" for cell, have in sold.items() if cell in need}
    if over := [text for cell, text in use.items() if need[cell][0] > sold[cell]]:
        raise Refused(f"it needs {' and '.join(over)} that {name} has")
    return {words[cell]: f"{need[cell][0]} of {have}" for cell, have in sold.items() if cell in need and need[cell][0]}


def _cells(gates: dict, built: Built, family: Family) -> tuple[set, int]:
    """({the chip's inputs that clock something}, how many other nets do) in Yosys's gates. A cell that can't be simulated is refused;
    a $scopeinfo is Yosys's own note."""
    module = gates["modules"][MADE]
    if other := sorted({c["type"] for c in module["cells"].values() if not family.cells.fullmatch(c["type"]) and c["type"][0] != "$"}):
        raise Refused(f"it uses the FPGA's own {', '.join(other)}, which can't be simulated here, so not be tested")
    clocks = {c["connections"][p][0] for c in module["cells"].values() for p in family.clock_ports if c["connections"].get(p)}
    clocks = {bit for bit in clocks if isinstance(bit, int)}            # the others are constants
    inputs = {module["ports"][f"p{i}"]["bits"][0]: p.name for i, p in enumerate(built.pins) if not p.output}
    return {inputs[b] for b in clocks if b in inputs}, len([b for b in clocks if b not in inputs])


def _speed(report: dict, built: Built, wanted: dict, dev: Device, clocked: tuple[set, int]) -> tuple[dict, list, str | None]:
    """({clock: {needs_mhz, reaches_mhz}}, [the clocks that are too fast], what the measured speeds don't cover or None). clocked: what
    _cells says: a clock without a path from register to register isn't in the report."""
    def name(net: str) -> str:
        net = dev.family.net.sub("", net)
        if net.startswith("chip."):
            return net.removeprefix("chip.")
        m = re.match(r"p(\d+)(?=$|_)", net)
        return built.pins[int(m[1])].name + net[m.end():] if m and int(m[1]) < len(built.pins) else net
    clocks, slow, inside, missing = {}, [], 0, []
    inputs = {p.name for p in built.pins if not p.output}
    for net, f in report.get("fmax", {}).items():               # a clock made inside the chip is taken for as fast as the chip's
        clock = name(net) if name(net) not in clocks else net
        needs, reaches = wanted.get(clock, built.description.hz / 1e6), min(f["achieved"], dev.max_mhz)
        clocks[clock] = {"needs_mhz": needs, "reaches_mhz": math.floor(reaches * 100) / 100}
        slow += [clock] * (reaches < needs)
        inside += clock not in inputs
    for clock in sorted(clocked[0] - set(clocks)):
        needs = wanted.get(clock, built.description.hz / 1e6)
        if needs > dev.max_mhz:
            clocks[clock] = {"needs_mhz": needs, "reaches_mhz": dev.max_mhz}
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
    """Raises when desc is a fitted design and a file it was made from, or one that was made, has been changed since. One that was copied away
    from the first is taken."""
    made, source = desc.fpga.get("made_from"), desc.folder.parent
    for name, was in (made or {}).get("wrote", {}).items():         # what is simulated and what is loaded must be of one fit
        if (desc.folder / name).is_file() and mark(desc.folder, [name]) != was:
            raise ValueError(f"{desc.folder / name} was changed or damaged since it was fitted: fit it again with check(own_chip={{'path': ..., 'stage': '{FOLDER}'}})")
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
    """Fit the chip and check it. tests(verilog) runs the chip's own tests on what was fitted, as Verilog.
    {status, passed, why?, device, checks_passed: [names], checks_failed: [{check, why | too_fast_for_it | tests_failed}],
    clocks: {name: {needs_mhz, reaches_mhz}}, not_measured, used,
    pins: {chip pin: package pin}, pins_from_chip_json: [those it placed; boardman chose the rest], notes?, files: {bitstream, chip, verilog, timing, log}}"""
    desc = built.description
    name, dev = device(desc)
    tools = dev.family.tools()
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
    family = dev.family
    (work / "around.v").write_text(around(built), encoding="utf-8")
    script = _script(work, "gates.ys", [*_reads(desc), f"read_verilog {_quoted(work / 'around.v')}",
                                        f"hierarchy -top {MADE}", "proc", f"delete {' '.join(f't:${c}' for c in WATCHERS)}", "opt_clean",
                                        f"{family.gates} -top {MADE} -json {_quoted(work / 'gates.json')}"])
    try:
        said = _step([tools["yosys"], "-Q", "-T", "-E", work / "read", "-s", script], desc.folder, log, refuses=True)      # in the chip's folder: $readmemh
    except Refused as e:
        hint = SIMULATION_ONLY if re.search(r"\$stop|\$finish|assert|outside initial|syntax error", str(e)) else ""
        raise Refused(f"{e} {hint}".strip()) from None
    # newer versions make a constant of it and go on. Before the step for 1'bz they also say it of a bus with several drivers, which is fine
    if double := re.findall(r"multiple conflicting drivers for (\S+?):?\s", said.partition("Executing TRIBUF")[2]):
        raise Refused(f"two places in the Verilog drive {', '.join(sorted({d.split('.')[-1].strip(chr(92)) for d in double}))}")
    files_read = [desc.path.name, *_files_read(work / "read", desc.folder, (work.resolve(), tools["yosys"].resolve().parent.parent / "share"))]
    made_from = {"files": files_read, "mark": mark(desc.folder, files_read)}
    clocked = _cells(json.loads((work / "gates.json").read_text(encoding="utf-8")), built, family)

    clocks = {desc.clock: desc.hz, **({desc.spi.sck: desc.spi.hz} if desc.spi else {})}
    mhz = {built.pins[i].name: hz / 1e6 for n, hz in clocks.items() for i in [built.number(n)]}
    made = {"constraints": work / "pins.txt", "fitted": work / "chip.txt", "bitstream": work / f"chip.{family.ending}"}
    made["constraints"].write_text(family.constraints({f"p{i}": pins[p.name] for i, p in enumerate(built.pins)},
                                                      {f"p{i}": mhz[p.name] for i, p in enumerate(built.pins) if p.name in mhz}), encoding="utf-8")
    verilog, timing = (out / f"{desc.top}.fitted.{end}" for end in ("v", "timing.json"))
    try:
        said = _step([tools["nextpnr"], *family.fit(dev.options, made), "--json", work / "gates.json", "--report", timing,
                      "--freq", f"{desc.hz / 1e6:.6f}", "--timing-allow-fail"], work, log, refuses=True)
    except Refused as e:
        _use(log.read_text(encoding="utf-8"), name)     # it says more than nextpnr does
        raise Refused(f"{e} {LATCH if ' loop' in str(e) else ''}".strip()) from None
    used = _use(said, name)
    report = json.loads(timing.read_text(encoding="utf-8"))
    there, reads = family.pack(lambda cmd: _step(cmd, work, log), tools, dev, made)
    (work / "as_before.v").write_text(as_before(built, there), encoding="utf-8")
    script = _script(work, "back.ys", [*reads, f"read_verilog {_quoted(work / 'as_before.v')}", f"hierarchy -check -top {desc.top}",
                                       "proc", "flatten", "opt_clean -purge", "check -assert", f"write_verilog -noattr {_quoted(verilog)}"])
    try:
        _step([tools["yosys"], "-Q", "-T", "-s", script], work, log, refuses=True)
    except Refused as e:
        raise Refused(f"what was fitted can't be simulated, so not be tested: {e} {LATCH if 'loop' in str(e) else ''}".strip()) from None
    verilog.write_text(f"/* verilator lint_off {' */ /* verilator lint_off '.join(NO_FAULTS)} */\n" + verilog.read_text(encoding="utf-8"), encoding="utf-8")

    speeds, slow, unmeasured = _speed(report, built, mhz, dev, clocked)
    done, on, passed, failed, unknown = tests(verilog), TESTS + family.tested, [FITS], [], {}
    if slow:
        failed.append({"check": SPEED, "too_fast_for_it": slow})
    elif unmeasured:
        unknown[SPEED] = unmeasured
    else:
        passed.append(SPEED)
    if done["passed"]:
        passed.append(on)
    elif done["passed"] is None:
        unknown[on] = done["why"]
    else:
        failed.append({"check": on, "tests_failed": done.get("tests_failed", []), **({"why": done["why"]} if "why" in done else {})})
    if family.untested:
        unknown[f"{TESTS}the bitstream"] = family.untested
    files |= {"verilog": str(verilog), "timing": str(timing)}
    if mark(desc.folder, files_read) != made_from["mark"]:
        raise ValueError(f"a file of {desc.folder} was changed while it was being fitted: fit it again")
    if not failed:                      # nothing to load or to run firmware against that is known to be wrong
        fitted = {k: v for k, v in json.loads(desc.path.read_text(encoding="utf-8-sig")).items() if k not in ("layout", "kit", "cells", "maker")}
        bitstream = Path(shutil.copy2(made["bitstream"], out / f"{desc.top}.fitted.{family.ending}"))
        made_from["wrote"] = {f.name: mark(out, [f.name]) for f in (verilog, bitstream)}
        fitted |= {"sources": [verilog.name], "fpga": {"device": name, "pins": pins, "made_from": made_from}}
        (out / CHIP).write_text(json.dumps(fitted, indent=1), encoding="utf-8")
        files |= {"bitstream": str(bitstream), "chip": str(out / CHIP)}
    if family.ram_note and "RAM blocks" in used:
        head["notes"] = [*head.get("notes", []), family.ram_note]
    why = "Not checked: " + "; ".join(f"{n}: {w}" for n, w in unknown.items()) if unknown else None
    return {**verdict(failed, why, partly=True), **head, "checks_passed": passed, "checks_failed": failed,
            "clocks": speeds, "not_measured": NOT_MEASURED, "used": used, "files": files}
