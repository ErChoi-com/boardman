"""A chip's layout: its Verilog as gates of an open chip kit, placed, wired and checked by LibreLane, the open source flow.

The kit is any that LibreLane knows and that is installed. What is particular to one (cells, corners, rules) comes from the kit's
own files and from what LibreLane made of them (resolved.json), so nothing here names a kit.

LibreLane runs Yosys (gates), OpenROAD (placement, wiring, timing), Magic and KLayout (design rules) and Netgen (layout against
gates). What it measured is read from its own metrics file. A check that gave no number is "not checked", never passed.
The gates that were laid out go back into Verilog with what each cell does, so the chip's own test.py runs on them too.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import replace
from fnmatch import fnmatch
from pathlib import Path

from ..checks.verdict import verdict
from . import makers as M
from .build import Built, _find, _run, builds_dir, run_all, shortened
from .description import SPI_PINS, Description
from .fpga import _quoted
from .same import same

KIT_FILE = "libs.tech/librelane/config.tcl"     # what makes a folder a kit for LibreLane
FOLDER, WHOLE_FOLDER = "layout", "chip"     # beside the chip.json
SECONDS = 7200.0
ERROR_LINES = 12
TIMING = "openroad-stapostpnr"
LOG, ENDED = "librelane.log", "ended"
KLAYOUT_MIN = (0, 30)             # what LibreLane 3 itself asks for; 0.28 stops with an error in GF180MCU's rules
HOW_TO_GET = ("Linux and macOS: pip install 'librelane[tools]' in a Python environment of its own, then LIBRELANE=<that environment>/bin. "
              "Windows: only in WSL 2, with boardman in it too")
KLAYOUT_RULES, ON_GATES, SAME = "design rules (KLayout)", "its own tests on the gates", "gates equal the Verilog"
SETUP, HOLD = "setup time", "hold time"
# name: (LibreLane's metric, which counts the faults; the step that counts them, by its folder in the run; the report in there).
# Earlier steps give some of these numbers too, before the layout is finished: without that step's folder a number doesn't count
CHECKS = {
    "design rules (Magic)": ("magic__drc_error__count", "magic-drc", "reports/drc.magic.rpt"),
    KLAYOUT_RULES: ("klayout__drc_error__count", "klayout-drc", "reports/*.lyrdb"),
    "layout against gates": ("design__lvs_error__count", "netgen-lvs", "reports/*.rpt"),
    "wiring rules": ("route__drc_errors", "openroad-detailedrouting", "*.drc"),
    "overlapping cells": ("magic__illegal_overlap__count", "magic-spiceextraction", "feedback.txt"),
    "antenna rules": ("route__antenna_violation__count", "openroad-checkantennas", "reports/antenna_summary.rpt"),
    "unconnected pins": ("design__critical_disconnected_pin__count", "odb-reportdisconnectedpins", "*.log"),
    "power wiring": ("design__power_grid_violation__count", "openroad-generatepdn", "*-errors.rpt"),
    "two layout writers agree": ("design__xor_difference__count", "klayout-xor", "xor.xml"),
    SETUP: ("timing__setup_vio__count", TIMING, "summary.rpt"),
    HOLD: ("timing__hold_vio__count", TIMING, "summary.rpt"),
}
# A whole chip has these too: a tile gets its even metal from the chip around it
WHOLE = {
    "even metal (KLayout)": ("klayout__density_error__count", "klayout-density", "reports/*.lyrdb"),
    "antenna rules (KLayout)": ("klayout__antenna_error__count", "klayout-antenna", "reports/*.lyrdb"),
}
# Above what the kit's settings recommend, which is not a rule of the factory's
ADVICE = {"wires with a higher load": "design__max_cap_violation__count", "wires to more inputs": "design__max_fanout_violation__count",
          "slower edges": "design__max_slew_violation__count"}
EXPOSE = "expose w:*.pad_out w:*.pad_drives"     # what the pads give out, and when, as pins
# LibreLane's constraints and its makers' know one clock. These lines go behind them for a chip whose registers run on SCK too: a register
# without a clock is never timed, and counts as no violation. A chip that only looks at SCK, as at any input, is left as it was.
# MOSI and CS then change after SCK's edge that moves the bits, and the other side takes MISO at the edge that samples
SPI_CLOCK, BETWEEN = "spi_sck", "between_clocks.rpt"
SDC_FILES = ("PNR_SDC_FILE", "SIGNOFF_SDC_FILE")
ANY_SDC = ("FALLBACK_SDC", "FALLBACK_SDC_FILE", "BASE_SDC_FILE", "SDC_FILE")     # LibreLane's names for the one that stands in for both
SCK_CONSTRAINTS = """
proc boardman_name {of} { return [get_property $of full_name] }
set boardman_sck [get_ports {@SCK@}]
set boardman_reached {}
foreach pin [get_fanout -flat -endpoints_only -from $boardman_sck] { dict set boardman_reached [boardman_name $pin] 1 }
set boardman_clocked 0
foreach pin [all_registers -clock_pins] { incr boardman_clocked [dict exists $boardman_reached [boardman_name $pin]] }
if { $boardman_clocked } {
    set boardman_others [all_clocks]
    create_clock -name @CLOCK@ -period @PERIOD@ $boardman_sck
    set boardman_clock [get_clocks @CLOCK@]
    set_clock_uncertainty $::env(CLOCK_UNCERTAINTY_CONSTRAINT) $boardman_clock
    set_clock_transition $::env(CLOCK_TRANSITION_CONSTRAINT) $boardman_clock
    set boardman_delay [expr { @PERIOD@ * $::env(IO_DELAY_CONSTRAINT) / 100.0 }]
    # these take the place of the other clock's
    set_input_delay $boardman_delay -clock $boardman_clock @MOVES@ [get_ports {@MOSI@ @CS@}]
    set_output_delay $boardman_delay -clock $boardman_clock @SAMPLES@ [get_ports {@MISO@}]
    if { @LIST@ } {
        puts "%OL_CREATE_REPORT @BETWEEN@"
        foreach {from to} [list $boardman_others $boardman_clock $boardman_clock $boardman_others] {
            foreach path [find_timing_paths -from $from -to $to -unique_paths_to_endpoint -group_path_count 1000] {
                set start [boardman_name [get_property $path startpoint]]
                if { $start ne "@RESET@" } { puts "$start -> [boardman_name [get_property $path endpoint]]" }
            }
        }
        puts "%OL_END_REPORT"
    }
    set_clock_groups -asynchronous -group $boardman_others -group $boardman_clock
}
# as LibreLane does for constraints that say nothing of it
if { [info exists ::env(OPENLANE_SDC_IDEAL_CLOCKS)] && $::env(OPENLANE_SDC_IDEAL_CLOCKS) } {
    unset_propagated_clock [all_clocks]
} else {
    set_propagated_clock [all_clocks]
}
"""
CHECKED = "check_setup"             # the part of checks.rpt with what nothing timed
UNTIMED = re.compile(r"There (?:is|are) \d+ (unclocked register/latch pin|unconstrained endpoint)s?\.\n((?:  \S.*\n?)*)")
NAMED = 3                           # of the pins that nothing timed; the report has them all
# Verilog of the gates with what each cell does, flattened so that Verilator needs no cell library
TO_VERILOG = """import sys
from pyosys import libyosys as ys
netlist, top, out, pads, *liberties = sys.argv[1:]
design = ys.Design()
if pads:                                        # a chip with pads: their models, and each pad's own output as a port
    ys.run_pass(f'read_verilog "{pads}"', design)
read = [f'read_liberty -overwrite -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch "{x}"' for x in liberties]
for c in (*read, f'read_verilog "{netlist}"'):
    ys.run_pass(c, design)
known = {str(m) for m in design.modules_}
module = next(m for n, m in design.modules_.items() if str(n) == "\\\\" + top)
for cell in list(module.cells_.values()):       # cells without a signal, such as the kit's well ties, are in no liberty file
    if str(cell.type) not in known and not len(cell.connections_):
        module.remove(cell)
for wire in list(module.wires_.values()):
    if wire.port_input and wire.port_output:
        wire.port_output = False
module.fixup_ports()
for c in (f"hierarchy -check -top {top}", "flatten", *(["EXPOSE"] if pads else []), "proc", "opt_clean", "check -assert", f'write_verilog -noattr "{out}"'):
    ys.run_pass(c, design)
""".replace("EXPOSE", EXPOSE)


def _kit(name: str) -> Path:
    """The kit's folder, in PDK_ROOT or where ciel, LibreLane's own downloader, puts it."""
    root = Path(os.environ.get("PDK_ROOT") or Path.home() / ".ciel")
    if (root / name / KIT_FILE).is_file():
        return root / name
    here = sorted(p.parent.parent.parent.name for p in root.glob(f"*/{KIT_FILE}"))
    raise FileNotFoundError(f"no {name} chip kit in {root} (there: {', '.join(here) or 'none'}). LibreLane's own downloader gets it (1 to 3 GB): "
                            f"`librelane --pdk {name} --smoke-test`; with a kit elsewhere, set PDK_ROOT to the folder that holds {name}")


def _liberties(run: Path) -> list[str]:
    """The files that say what the kit's cells do, at the corner LibreLane takes as the usual one."""
    d = json.loads((run / "resolved.json").read_text(encoding="utf-8"))
    corner = d.get("DEFAULT_CORNER") or ""
    return [f for pattern, files in (d.get("CELL_LIBS") or {}).items() if fnmatch(corner, pattern) for f in files]


def _config(built: Built) -> dict:
    d = built.description
    # no lint: build() has had Verilator read this Verilog, and some kits' pad models are more than a distribution's Verilator can read
    return {"RUN_LINTER": False, **d.layout, "DESIGN_NAME": d.top, "VERILOG_FILES": [str(s) for s in d.sources],
            "VERILOG_INCLUDE_DIRS": sorted({str(s.parent) for s in d.sources}),
            "CLOCK_PORT": built.pins[built.number(d.clock)].name, "CLOCK_PERIOD": round(1e9 / d.hz, 3)}


def _clocks(work: Path, config: dict, desc: Description, ports: dict) -> dict:
    """LibreLane's settings that give it the chip's second clock, spi.sck: its constraint files with SCK_CONSTRAINTS behind them.
    ports: {sck, mosi, miso, cs, reset: port of the finished chip}. A constraint file of the chip.json's own stays as it is."""
    if desc.spi is None or any(k in desc.layout for k in ANY_SDC):
        return {}
    rising = desc.spi.mode in (0, 3)        # the edge that samples
    lines = SCK_CONSTRAINTS
    for key, value in {**{k.upper(): ports[k] for k in SPI_PINS}, "RESET": ports.get("reset", ""), "CLOCK": SPI_CLOCK, "BETWEEN": BETWEEN,
                       "PERIOD": str(round(1e9 / desc.spi.hz, 3)), "MOVES": "-clock_fall" if rising else "", "SAMPLES": "" if rising else "-clock_fall"}.items():
        lines = lines.replace(f"@{key}@", value)
    out = {}
    for key in SDC_FILES:
        if key in desc.layout:
            continue
        given = config.get(key) or config.get("FALLBACK_SDC")
        before = Path(given).read_text(encoding="utf-8") if given else "source $::env(SCRIPTS_DIR)/base.sdc\n"
        f = work / f"{key.lower()}.sdc"
        f.write_text(before + lines.replace("@LIST@", str(int(key == SDC_FILES[1]))), encoding="utf-8")
        out[key] = str(f)
    return out


def _untimed(run: Path, outputs: set) -> dict:
    """{name: why} of what LibreLane's timing step left out, by its own reports. outputs: the ports that the chip's outputs are on. A
    maker's chip has more ports, and calls each of them an output."""
    if not (step := _last(run, TIMING)):
        return {}                           # then faults() says so
    reports = sorted(step.glob("*/checks.rpt"))
    said = [r.read_text(encoding="utf-8", errors="replace").rpartition(CHECKED)[1:] for r in reports]
    if not said or not all(found for found, _ in said):
        return dict.fromkeys((SETUP, HOLD), "LibreLane's list of what it didn't time, checks.rpt, isn't there")
    pins: dict = {}
    for _, text in said:
        for what, names in UNTIMED.findall(text):
            pins.setdefault(what, set()).update(n for ln in names.splitlines() if "/" in (n := ln.strip()) or n in outputs)
    left = [f"{len(names)} {what}{'s' * (len(names) > 1)} ({', '.join(sorted(names)[:NAMED])}{', ...' * (len(names) > NAMED)})"
            for what, names in sorted(pins.items()) if names]
    out = dict.fromkeys((SETUP, HOLD), f"nothing timed {' and '.join(left)}: a register is only timed on the clocks chip.json tells, clock.pin and spi.sck. "
                                       f"All of them: {reports[0]}") if left else {}
    between = {ln.strip() for f in step.glob(f"*/{BETWEEN}") for ln in f.read_text(encoding="utf-8", errors="replace").splitlines() if " -> " in ln}
    if between:
        out["signals between the clocks"] = (f"{len(between)} go from a register or pin of one clock to one of the other ({', '.join(sorted(between)[:NAMED])}"
                                             f"{', ...' * (len(between) > NAMED)}), which no timing covers")
    return out


def _last(run: Path, step: str) -> Path | None:
    """The folder of the last time LibreLane ran the step to its end (47-openroad-checkantennas-1), or None."""
    done = [(int(m[1]), p.parent) for p in run.glob(f"*-{step}*/state_out.json") if (m := re.fullmatch(rf"(\d+)-{step}(-\d+)?", p.parent.name))]
    return max(done)[1] if done else None


def _metrics(run: Path) -> dict:
    """LibreLane's numbers of a run that ended, or of its last step."""
    if (f := run / "final" / "metrics.json").is_file():
        return json.loads(f.read_text(encoding="utf-8"))
    steps = sorted(run.glob("*/state_out.json"), key=lambda f: int(m[0]) if (m := re.match(r"\d+", f.parent.name)) else 0)
    return json.loads(steps[-1].read_text(encoding="utf-8")).get("metrics", {}) if steps else {}


def faults(*runs: tuple[dict, Path], checks: dict = CHECKS) -> tuple[list, list, dict]:
    """(names that passed, [{check, faults, report}] that failed, {name: why} of those that gave no number), from the metrics and
    folder of each run on the same layout: a check counts in the first that made it."""
    passed, failed, unknown = [], [], {}
    for name, (metric, step, report) in checks.items():
        metrics, ran = next(((m, at) for m, r in runs if (at := _last(r, step))), ({}, None))
        n = metrics.get(metric)
        if ran is None:
            unknown[name] = "LibreLane didn't run it"
        elif isinstance(n, bool) or not isinstance(n, (int, float)):
            unknown[name] = "LibreLane gave no result"
        elif n == 0:
            passed.append(name)
        else:
            at = next(iter(sorted(ran.glob(report))), None)
            failed.append({"check": name, "faults": int(n), **({"report": str(at)} if at else {})})
    return passed, failed, unknown


def _measured(metrics: dict, run: Path) -> dict:
    """Size, cells, speed and power, as far as they were measured on the finished layout."""
    out = {}
    try:
        x0, y0, x1, y1 = (float(v) for v in str(metrics["design__die__bbox"]).split())
        out["size_um"] = [round(x1 - x0, 1), round(y1 - y0, 1)]
    except (KeyError, ValueError):
        pass
    for key, metric, scale, digits in (("cells", "design__instance__count__stdcell", 1, 0), ("fastest_clock_mhz", "timing__clock__fmax", 1, 1),
                                       ("power_mw", "power__total", 1000, 2)):
        if key != "cells" and not _last(run, TIMING):
            continue                            # an earlier step's estimate
        v = metrics.get(metric)
        if any(k.startswith(metric) and k.endswith(f":{SPI_CLOCK}") for k in metrics):      # v is the slowest of all clocks
            v = min((n for k, n in metrics.items() if re.match(rf"{metric}__corner:.*__clock:(?!{SPI_CLOCK}$)", k)), default=None)
        if isinstance(v, (int, float)):
            out[key] = round(v * scale, digits) if digits else int(v * scale)
    return out


def _supply(run: Path) -> dict:
    """The voltage the chip was made for, from the name of the corner it was timed at (nom_tt_025C_5v00)."""
    m = re.search(r"_(\d+)v(\d+)$", json.loads((run / "resolved.json").read_text(encoding="utf-8")).get("DEFAULT_CORNER") or "") if (run / "resolved.json").is_file() else None
    return {"supply_v": float(f"{m[1]}.{m[2]}")} if m else {}


def _python(exe: Path) -> Path | None:
    """The Python that LibreLane runs in, which has its libraries."""
    return next((p for n in ("python3", "python") if (p := exe.parent / n).exists()), None)


def _gates(exe: Path, run: Path, netlist: Path, top: str, out: Path, pads: Path | None = None) -> str | None:
    """Writes the laid out gates as Verilog that Verilator takes. What went wrong, or None."""
    if (python := _python(exe)) is None:
        return f"no Python beside {exe}"
    r = _run([python, "-c", TO_VERILOG, netlist, top, out, pads or "", *_liberties(run)], out.parent, 600, python)
    if r.returncode or not out.is_file():
        return shortened(r.stderr or r.stdout, f"{top}-gates")
    # Yosys's check has looked for undriven wires that matter
    out.write_text("/* verilator lint_off UNDRIVEN */\n" + out.read_text(encoding="utf-8"), encoding="utf-8")
    return None


def _same(config: dict, gates: Path, pads: Path | None, pins: dict) -> dict:
    """The verdict of same.py on the laid out gates. pins: {clock, reset, active} of the top module."""
    pads = [f"read_verilog {_quoted(pads)}"] if pads else []
    options = [f"-D{d}" for d in config.get("VERILOG_DEFINES") or []] + [f"-I{d}" for d in config.get("VERILOG_INCLUDE_DIRS", []) if " " not in str(d)]
    try:
        return same([*pads, *(f"read_verilog -sv {' '.join(options)} {_quoted(Path(f))}" for f in config["VERILOG_FILES"])], [f"read_verilog {_quoted(gates)}"],
                    config["DESIGN_NAME"], gates.parent, [EXPOSE] if pads else [], **pins)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return verdict([], f"the proof stopped: {str(e)[:500]}")


def _klayout() -> tuple[Path | None, str]:
    """The KLayout program when the kit's rules can run in it, or None and why not."""
    w = shutil.which(os.environ.get("KLAYOUT") or "klayout")
    if not w:
        return None, f"needs KLayout {'.'.join(map(str, KLAYOUT_MIN))} or newer (klayout.org), on PATH or in KLAYOUT"
    r = subprocess.run([w, "-b", "-v"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    said, v = r.stdout, re.search(r"KLayout (\d+)\.(\d+)", r.stdout)
    if not v:
        return None, f"{w} doesn't say its version: {(r.stderr or said).strip()}"
    if tuple(map(int, v.groups())) < KLAYOUT_MIN:
        return None, f"{said.strip()} is too old for the kit's rules, which need {'.'.join(map(str, KLAYOUT_MIN))} or newer"
    return Path(w), ""


def flow(work: Path, desc: Description, *more, seconds: float = SECONDS) -> int:
    """LibreLane with the settings of work/config.json; what it makes is in work/runs/run, what it says in work/librelane.log.
    Returns its exit code: not 0 also when it finished and one of its checks failed."""
    exe, kit, (klayout, _) = _find("LIBRELANE", ("librelane",), how=HOW_TO_GET), _kit(desc.kit), _klayout()
    path = os.pathsep.join(str(p) for p in (exe.parent, klayout and klayout.parent, os.environ.get("PATH")) if p)
    cmd = [exe, "--manual-pdk", "--pdk-root", kit.parent, "--pdk", desc.kit, *(["--scl", desc.cells] if desc.cells else []),
           "--design-dir", work, "--run-tag", "run",
           "--hide-progress-bar", *([] if klayout else ["--skip", "KLayout.DRC"]), *more, work / "config.json"]
    with open(work / LOG, "wb") as log:
        return run_all(cmd, work, {**os.environ, "PATH": path}, log, seconds)


def whole_folder(desc: Description, by: M.Maker, size: str) -> str:
    """Where the whole chip's files go, beside the chip.json: a folder for each kit, maker and size, so that trying one keeps the others."""
    return f"{WHOLE_FOLDER}/{desc.kit}-{re.sub(r'[^a-z0-9]', '', by.name.lower())}-{size}"


def _name(desc: Description, of: str | None = None) -> str:
    return f"{desc.part.lower()}-{hashlib.sha256(repr((str(desc.path), of)).encode()).hexdigest()[:12]}"


def standing(desc: Description, of: str) -> str:
    """The step that the whole chip for the maker `of` is at now, by the program's own name for it."""
    now = [f for w in (builds_dir() / FOLDER).glob(f"{_name(desc, of)}-*") if not (w / ENDED).exists()
           for f in (*w.glob("runs/run/[0-9]*-*"), *w.glob("maker/runs/run/[0-9]*-*"))]
    if not now:
        return "its own tests, or getting the maker's files"
    last = max(now, key=lambda f: f.stat().st_mtime)
    return ("the maker's own check, " if "maker" in last.parts else "") + re.sub(r"^\d+-", "", last.name)


def _work(desc: Description, of: str | None = None) -> Path:
    """A new folder for one run, so that nothing in it is an earlier run's. The chip's finished ones (100 MB each) are deleted."""
    name = _name(desc, of)
    all_runs = builds_dir() / FOLDER
    all_runs.mkdir(parents=True, exist_ok=True)
    for old in all_runs.glob(f"{name}-*"):
        if (old / ENDED).exists():
            shutil.rmtree(old, ignore_errors=True)
    return Path(tempfile.mkdtemp(prefix=f"{name}-", dir=all_runs))


def clear(desc: Description, folder: str | Path = FOLDER, top: str | None = None) -> dict:
    """Where the files of the chip's layout go: {gds, picture, gates}. Those of an earlier one, of other Verilog, are deleted."""
    out = desc.folder / folder
    made = {k: out / f"{top or desc.top}.{end}" for k, end in (("gds", "gds"), ("picture", "png"), ("gates", "gates.v"))}
    for f in (*made.values(), made["gds"].with_suffix(".module.json")):
        f.unlink(missing_ok=True)
    return made


def lay_out(built: Built, tests, seconds: float = SECONDS, maker: str | None = None, into: Path | None = None) -> dict:
    """Lay the chip out and check it. tests(gates.v) runs the chip's own tests on the gates and returns their verdict.
    {status, passed, why?, kit, checks_passed: [names], checks_failed: [{check, faults, report?}], above_the_kits_advice?, own_settings?,
    supply_v, size_um, cells, fastest_clock_mhz, power_mw, files: {log, gds, picture, gates}}
    into: another folder than the chip's own for the files. maker: the whole chip as that maker takes it (see makers.py), with maker, pads: {chip pin: pad}
    and, for a maker whose package is known, solder and files' module added."""
    desc = built.description
    if inouts := sorted({p.port for p in built.pins if p.inout}):
        raise ValueError(f"{desc.part}: port {', '.join(inouts)} is an inout, which can't be laid out here: the kit's cells for it belong to the pads. "
                         "Use an input, an output and one that says when it drives")
    exe = _find("LIBRELANE", ("librelane",), how=HOW_TO_GET)
    kit, by, size = _kit(desc.kit), None, None
    if maker is not None:
        by, size = M.chosen(maker, desc.kit)
        if desc.cells is None:
            built = replace(built, description=(desc := replace(desc, cells=by.cells)))
        elif by.cells_like and not re.search(by.cells_like, desc.cells):
            raise ValueError(f"cells {desc.cells} can't be used for {by.name}: {by.cells_why}")
        if (python := _python(exe)) is None or (lack := M.missing(by, python, _klayout()[1])):
            raise FileNotFoundError(lack if python else f"no Python beside {exe}")
    made = clear(desc) if by is None else clear(desc, into or whole_folder(desc, by, size), by.top(desc))
    work = _work(desc, by and by.name)
    try:
        job = by and M.Job(built, size, kit, work, python, by.files())
        return _laid(built, tests, seconds, exe, made, work, by, job)
    finally:
        (work / ENDED).touch()


def _whole(built: Built, by: M.Maker, job: M.Job) -> tuple[dict, str, dict]:
    """(LibreLane's settings of the whole chip, the shell that gives it the chip's own pins, {chip pin: pad})."""
    wrapper, shell, pads = M.wrap(by, job)
    around = job.work / "around.sv"
    around.write_text(wrapper, encoding="utf-8")
    ours = _config(built)
    theirs = by.config(job, around)
    for key in ("VERILOG_FILES", "VERILOG_INCLUDE_DIRS"):
        theirs[key] = [*theirs.get(key, []), *ours[key]]
    wanted = {k: v for k, v in built.description.layout.items() if not by.holds(k, v)}
    return {**ours, "CLOCK_PORT": by.clock, "DESIGN_NAME": by.top(built.description), **theirs, **wanted, "CLOCK_PERIOD": ours["CLOCK_PERIOD"]}, shell, pads


def _laid(built: Built, tests, seconds: float, exe: Path, made: dict, work: Path, by: M.Maker | None = None, job: M.Job | None = None) -> dict:
    desc = built.description
    config, shell, pads = _whole(built, by, job) if by else (_config(built), "", {})
    ports = {p.name: M.ports(by, pads[p.name], p.output) if by else [p.name] for p in built.pins}      # of the finished chip
    config |= _clocks(work, config, desc, {built.role(p): ports[p.name][0] for p in built.pins if built.role(p)})
    top, checks = config["DESIGN_NAME"], CHECKS if by is None or not by.whole else {**CHECKS, **WHOLE}
    (work / "config.json").write_text(json.dumps(config, indent=1), encoding="utf-8")
    try:
        code = flow(work, desc, *(by.args if by else ()), *(x for step in (by.skip if by else ()) for x in ("--skip", step)), seconds=seconds)
    except subprocess.TimeoutExpired:
        return {**verdict([], f"no layout: it was still being made after {seconds:g} s and was stopped"), "files": {"log": str(work / LOG)}}
    run, files = work / "runs" / "run", {"log": str(work / LOG)}
    final = run / "final"
    said = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in (run / "error.log",) if f.is_file()).strip()
    said = said or (work / LOG).read_text(encoding="utf-8", errors="replace")
    said = "\n".join([ln.rstrip() for ln in said.splitlines() if ln.strip()][-ERROR_LINES:])       # the rest is in files' log
    if not (final / "metrics.json").is_file():
        return {**verdict([], f"no layout: LibreLane stopped before it was finished: {said}"), "files": files}
    metrics = _metrics(run)
    made["gds"].parent.mkdir(parents=True, exist_ok=True)
    for key, at in (("gds", f"gds/{top}.gds"), ("picture", f"render/{top}.png")):
        if (final / at).is_file():
            files[key] = str(shutil.copy2(final / at, made[key]))
    try:
        theirs = by.check(job, run, final / "gds" / f"{top}.gds") if by else {}
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:        # the layout is there: its other results still count
        theirs = {"unknown": {f"{by.name}'s own check": f"{type(e).__name__}: {str(e)[:500]}"}}
    passed, failed, unknown = faults((metrics, run), *([(_metrics(theirs["run"]), theirs["run"])] if "run" in theirs else []), checks=checks)
    accepted = {}
    for name, (n, why) in theirs.get("accepted", {}).items():
        f = next((f for f in failed if f["check"] == name), None)
        if f and n <= f["faults"]:
            accepted[name] = f"{n} findings don't count: {why}"
            f["faults"] -= n
            if not f["faults"]:
                failed.remove(f)
                passed.append(name)
    if code and not failed:             # asked now: findings that don't count explain no error
        unknown["the rest of LibreLane's checks"] = f"it ended with an error: {said}"
    untimed = _untimed(run, {p for pin in built.pins if pin.output for p in ports[pin.name]})
    for name in {SETUP, HOLD} & {*untimed} & {*passed}:
        passed.remove(name)
    unknown.update({n: w for n, w in untimed.items() if n not in {f["check"] for f in failed} and n not in unknown})
    passed += theirs.get("passed", [])
    failed += theirs.get("failed", [])
    unknown.update(theirs.get("unknown", {}))
    models = work / "pads.v" if by and by.models else None
    if models:
        models.write_text(by.models, encoding="utf-8")
    trouble = _gates(exe, run, final / "nl" / f"{top}.nl.v", top, made["gates"], models)
    if trouble or (proof := _same(config, made["gates"], models, by.outer(desc) if by else {"clock": desc.clock, "reset": desc.reset, "active": desc.reset_active}))["passed"] is None:
        unknown[SAME] = f"no Verilog of the gates: {trouble}" if trouble else proof["why"]
    elif proof["passed"]:
        passed.append(SAME)
    else:
        failed.append({"check": SAME, "faults": 1, "why": proof["why"]})
    if shell and not trouble:
        # a pad's level depends on whether the chip drives it: one bit at a time, which Verilator takes for a loop through the bus
        made["gates"].write_text("/* verilator lint_off UNOPTFLAT */\n" + made["gates"].read_text(encoding="utf-8") + shell, encoding="utf-8")
    on_gates = verdict([], f"the gates could not be turned into Verilog: {trouble}") if trouble else tests(made["gates"])
    if not trouble:
        files["gates"] = str(made["gates"])
    if on_gates["passed"]:
        passed.append(ON_GATES)
    elif on_gates["passed"] is None:
        unknown[ON_GATES] = on_gates["why"]
    else:
        lost = on_gates.get("tests_failed", [])
        failed.append({"check": ON_GATES, "faults": len(lost) or 1, "tests_failed": lost, **({"why": on_gates["why"]} if "why" in on_gates else {})})
    if KLAYOUT_RULES in unknown:
        unknown[KLAYOUT_RULES] = _klayout()[1] or unknown[KLAYOUT_RULES]
    why = "Not checked: " + "; ".join(f"{n}: {w}" for n, w in unknown.items()) if unknown else None
    own = {k: v for k, v in desc.layout.items() if config.get(k) == v and (k == "RUN_LINTER" or k not in _config(replace(built, description=replace(desc, layout={}))))}
    kept = [k for k, v in desc.layout.items() if by and by.holds(k, v)]
    own = {k: v for k, v in own.items() if k not in kept}
    above = {what: n for what, m in ADVICE.items() if (n := metrics.get(m))}
    whole = {"maker": f"{by.name}, {job.size}", "pads": pads} if by else {}
    if by and (module := M.module(by, job, pads)):
        at = made["gds"].with_suffix(".module.json")
        at.write_text(json.dumps(module, indent=1), encoding="utf-8")
        files["module"], whole["solder"] = str(at), module["solder"]
    return {**verdict(failed, why, partly=bool(passed)), "kit": desc.kit, **whole, "checks_passed": passed, "checks_failed": failed,
            **({"accepted": accepted} if accepted else {}), **({"above_the_kits_advice": above} if above else {}), **({"own_settings": own} if own else {}),
            **({"settings_the_maker_holds": kept} if kept else {}), **_supply(run),
            **_measured(metrics, run), "files": files}
