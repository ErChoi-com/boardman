"""A chip's layout: its Verilog as gates of an open chip kit, placed, wired and checked by LibreLane, the open source flow.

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
from pathlib import Path

from ..verdict import verdict
from .build import Built, _find, _run, builds_dir, shortened

KIT = "gf180mcuD"
CELLS = "gf180mcu_fd_sc_mcu7t5v0"
LIBERTY = f"libs.ref/{CELLS}/lib/{CELLS}__tt_025C_5v00.lib"
FOLDER = "layout"                   # beside the chip.json
SECONDS = 7200.0
LOG = "librelane.log"
KLAYOUT_MIN = (0, 30)             # 0.28 stops with an error in this kit's rules
HOW_TO_GET = ("Linux and macOS: pip install librelane in a Python environment of its own, then LIBRELANE=<that environment>/bin. "
              "Windows: only in WSL 2, with boardman in it too")
# name: (LibreLane's metric, which counts the faults; the report that lists them, in the run's folder)
KLAYOUT_RULES, ON_GATES = "design rules (KLayout)", "its own tests on the gates"
CHECKS = {
    "design rules (Magic)": ("magic__drc_error__count", "*-magic-drc/reports/drc.magic.rpt"),
    KLAYOUT_RULES: ("klayout__drc_error__count", "*-klayout-drc/reports/*.lyrdb"),
    "layout against gates": ("design__lvs_error__count", "*-netgen-lvs/reports/*.rpt"),
    "wiring rules": ("route__drc_errors", "*-openroad-detailedrouting/*.drc"),
    "overlapping cells": ("magic__illegal_overlap__count", "*-magic-spiceextraction/*.log"),
    "antenna rules": ("route__antenna_violation__count", "*-openroad-checkantennas*/reports/*.rpt"),
    "unconnected pins": ("design__critical_disconnected_pin__count", "*-odb-reportdisconnectedpins/*.log"),
    "power wiring": ("design__power_grid_violation__count", "*-openroad-generatepdn/*.log"),
    "two layout writers agree": ("design__xor_difference__count", "*-klayout-xor/xor.xml"),
    "setup time": ("timing__setup_vio__count", "*-openroad-stapostpnr/summary.rpt"),
    "hold time": ("timing__hold_vio__count", "*-openroad-stapostpnr/summary.rpt"),
}
# Above what the kit's settings recommend, which is not a rule of the factory's
ADVICE = {"wires with a higher load": "design__max_cap_violation__count", "wires to more inputs": "design__max_fanout_violation__count",
          "slower edges": "design__max_slew_violation__count"}
# Verilog of the gates with what each cell does, flattened so that Verilator needs no cell library
TO_VERILOG = """import sys
from pyosys import libyosys as ys
liberty, netlist, top, out = sys.argv[1:]
design = ys.Design()
for c in (f"read_liberty -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch {liberty}", f"read_verilog {netlist}",
          f"hierarchy -check -top {top}", "flatten", "proc", "opt_clean", "check -assert", f"write_verilog -noattr {out}"):
    ys.run_pass(c, design)
"""


def _kit() -> Path:
    """The kit's folder, in PDK_ROOT or where ciel, LibreLane's own downloader, puts it."""
    roots = [Path(os.environ["PDK_ROOT"])] if os.environ.get("PDK_ROOT") else [Path.home() / ".ciel"]
    for r in roots:
        if (r / KIT / LIBERTY).is_file():
            return r / KIT
    raise FileNotFoundError(f"no {KIT} chip kit in {roots[0]}. LibreLane's own downloader gets it (about 2 GB): `librelane --pdk {KIT} "
                            f"--smoke-test`; with a kit elsewhere, set PDK_ROOT to the folder that holds {KIT}")


def _config(built: Built) -> dict:
    d = built.description
    return {**d.layout, "DESIGN_NAME": d.top, "VERILOG_FILES": [str(s) for s in d.sources],
            "VERILOG_INCLUDE_DIRS": sorted({str(s.parent) for s in d.sources}),
            "CLOCK_PORT": built.pins[built.number(d.clock)].name, "CLOCK_PERIOD": round(1e9 / d.hz, 3)}


def faults(metrics: dict, run: Path) -> tuple[list, list, dict]:
    """(names that passed, [{check, faults, report}] that failed, {name: why} of those that gave no number)."""
    passed, failed, unknown = [], [], {}
    for name, (metric, report) in CHECKS.items():
        n = metrics.get(metric)
        if isinstance(n, bool) or not isinstance(n, (int, float)):
            unknown[name] = "LibreLane gave no result"
        elif n == 0:
            passed.append(name)
        else:
            at = next(iter(sorted(run.glob(report))), None)
            failed.append({"check": name, "faults": int(n), **({"report": str(at)} if at else {})})
    return passed, failed, unknown


def _measured(metrics: dict) -> dict:
    """Size, cells, speed and power, as far as they were measured."""
    out = {}
    try:
        x0, y0, x1, y1 = (float(v) for v in str(metrics["design__die__bbox"]).split())
        out["size_um"] = [round(x1 - x0, 1), round(y1 - y0, 1)]
    except (KeyError, ValueError):
        pass
    for key, metric, scale, digits in (("cells", "design__instance__count__stdcell", 1, 0), ("fastest_clock_mhz", "timing__clock__fmax", 1, 1),
                                       ("power_mw", "power__total", 1000, 2)):
        if isinstance(v := metrics.get(metric), (int, float)):
            out[key] = round(v * scale, digits) if digits else int(v * scale)
    return out


def _gates(exe: Path, kit: Path, netlist: Path, top: str, out: Path) -> str | None:
    """Writes the laid out gates as Verilog that Verilator takes. What went wrong, or None."""
    python = next((p for n in ("python3", "python") if (p := exe.parent / n).exists()), None)
    if python is None:
        return f"no Python beside {exe}"
    r = _run([python, "-c", TO_VERILOG, kit / LIBERTY, netlist, top, out], out.parent, 600, python)
    return shortened(r.stderr or r.stdout, f"{top}-gates") if r.returncode or not out.is_file() else None


def _klayout() -> tuple[Path | None, str]:
    """The KLayout program when the kit's rules can run in it, or None and why not."""
    w = shutil.which(os.environ.get("KLAYOUT") or "klayout")
    if not w:
        return None, f"needs KLayout {'.'.join(map(str, KLAYOUT_MIN))} or newer (klayout.org), on PATH or in KLAYOUT"
    said = subprocess.run([w, "-b", "-v"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL).stdout
    v = re.search(r"(\d+)\.(\d+)", said)
    if not v or tuple(map(int, v.groups())) < KLAYOUT_MIN:
        return None, f"{said.strip() or w} is too old for the kit's rules, which need {'.'.join(map(str, KLAYOUT_MIN))} or newer"
    return Path(w), ""


def flow(work: Path, *more, seconds: float = SECONDS) -> subprocess.CompletedProcess:
    """LibreLane with the settings of work/config.json; what it makes is in work/runs/run, what it says in work/librelane.log."""
    exe, kit = _find("LIBRELANE", ("librelane",), how=HOW_TO_GET), _kit()
    klayout, _ = _klayout()
    path = os.pathsep.join([*([str(klayout.parent)] if klayout else []), os.environ.get("PATH", "")])
    r = _run([exe, "--manual-pdk", "--pdk-root", kit.parent, "--pdk", KIT, "--scl", CELLS, "--design-dir", work, "--run-tag", "run",
              "--overwrite", "--hide-progress-bar", *([] if klayout else ["--skip", "KLayout.DRC"]), *more, work / "config.json"],
             work, seconds, exe, {"PATH": path})
    (work / LOG).write_text(r.stdout + r.stderr, encoding="utf-8")
    return r


def lay_out(built: Built, tests, seconds: float = SECONDS) -> dict:
    """Lay the chip out and check it. tests(gates.v) runs the chip's own tests on the gates and returns their verdict.
    {status, passed, why?, checks_passed: [names], checks_failed: [{check, faults, report?}], above_the_kits_advice?, size_um, cells,
    fastest_clock_mhz, power_mw, files: {log, gds, picture, gates}}"""
    desc = built.description
    exe, kit = _find("LIBRELANE", ("librelane",), how=HOW_TO_GET), _kit()
    out = desc.folder / FOLDER
    out.mkdir(exist_ok=True)
    work = builds_dir() / FOLDER / f"{desc.part.lower()}-{hashlib.sha256(str(desc.path).encode()).hexdigest()[:12]}"
    work.mkdir(parents=True, exist_ok=True)
    (work / "config.json").write_text(json.dumps(_config(built), indent=1), encoding="utf-8")
    try:
        r = flow(work, seconds=seconds)
    except subprocess.TimeoutExpired:
        return verdict([], f"the layout was still being made after {seconds:g} s: stopped")
    run, files = work / "runs" / "run", {"log": str(work / LOG)}
    final = run / "final"
    if not (final / "metrics.json").is_file():
        said = run / "error.log"
        why = said.read_text(encoding="utf-8", errors="replace") if said.is_file() else r.stderr or r.stdout[-4000:]
        return {**verdict(True, f"LibreLane stopped before the layout was finished: {shortened(why, f'{desc.part}-layout')}"), "files": files}
    metrics = json.loads((final / "metrics.json").read_text(encoding="utf-8"))
    passed, failed, unknown = faults(metrics, run)
    for key, at in (("gds", f"gds/{desc.top}.gds"), ("picture", f"render/{desc.top}.png")):
        if (final / at).is_file():
            files[key] = str(shutil.copy2(final / at, out))
    gates = out / f"{desc.top}.gates.v"
    gates.unlink(missing_ok=True)
    trouble = _gates(exe, kit, final / "nl" / f"{desc.top}.nl.v", desc.top, gates)
    on_gates = verdict([], f"the gates could not be turned into Verilog: {trouble}") if trouble else tests(gates)
    if not trouble:
        files["gates"] = str(gates)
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
    above = {what: n for what, m in ADVICE.items() if (n := metrics.get(m))}
    return {**verdict(failed, why, partly=bool(passed)), "checks_passed": passed, "checks_failed": failed,
            **({"above_the_kits_advice": above} if above else {}), **_measured(metrics), "files": files}
