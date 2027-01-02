"""What simulate() answers with figures: measurements on the curves, the same circuit with other values (every combination of
some, or many boards within the parts' tolerances), and ngspice's analyses that give a few numbers (tf, sens, pz)."""
from __future__ import annotations

import fnmatch
import itertools
import math
import random
import re
import statistics
import tempfile
from pathlib import Path

from . import spice_measure as MEAS
from ..answer import first, near
from .simulate import _netlist, _plot_png, _probe_key, _run_worker, _sig, _spice_value

MOST_RUNS = 1000
ROWS = 30
_VALUE = re.compile(r"(?i)^(?:dc\s*=?\s*)?([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(?:meg|mil|[fpnumkgt])?)[a-z]*$")


_WAVE = re.compile(r"(?i)\b(?:sin|pulse|pwl|exp|sffm|am|trnoise|trrandom)\s*\(")


def values(netlist: list[str], analysis: str = "op") -> dict[str, float]:
    """{'R1': 1000.0}: the resistors, capacitors, inductors and DC sources of a netlist, whose value can be changed. In a
    transient a source with a waveform isn't one: its DC value does nothing there."""
    out = {}
    for ln in netlist[1:]:
        tok = ln.split()
        if len(tok) < 4 or tok[0][0].upper() not in "RCLVI" or analysis == "tran" and tok[0][0].upper() in "VI" and _WAVE.search(ln):
            continue
        v = tok[4] if tok[3].lower() == "dc" and len(tok) > 4 else tok[3]
        if _VALUE.match(v):
            out[tok[0]] = _spice_value(v)
    return out


def _part(have: dict, ref: str) -> str:
    hit = next((r for r in have if r.lower() == str(ref).lower()), None)
    if hit is None:
        raise KeyError(f"no part {ref!r} with a value to change; there are {', '.join(sorted(have)) or 'none'} (R, C, L and sources without a waveform)")
    return hit


def _change(ref: str, value: float) -> str:
    return f"set temp={value!r}" if ref == "temp" else f"alter {ref.lower()}{' dc' if ref[0].upper() in 'VI' else ''} = {value!r}"


def plan(vary: dict, have: dict) -> tuple[list[dict], bool]:
    """([{part or 'temp': value} for each run], at random?). have: values(netlist)."""
    if isinstance(vary, dict):          # {'R1': [...]} is short for {'parts': {'R1': [...]}}
        named = {k: v for k, v in vary.items() if k not in ("parts", "temp", "tolerance", "runs", "seed")
                 and (re.fullmatch(r"[A-Za-z]+\d+", str(k)) or str(k).lower() in {r.lower() for r in have})}
        if named:
            vary = {**{k: v for k, v in vary.items() if k not in named}, "parts": {**named, **(vary.get("parts") or {})}}
    if not isinstance(vary, dict) or not vary or (bad := set(vary) - {"parts", "temp", "tolerance", "runs", "seed"}):
        raise ValueError("vary is {'parts': {'R1': ['1k', '2k']}, 'temp': [-20, 85]} or {'tolerance': {'R*': '1%'}, 'runs': 200, 'seed': 1}"
                         + (f", without {', '.join(sorted(bad))}" if isinstance(vary, dict) and vary else ""))
    axes: dict[str, list[float]] = {}
    for ref, vs in (vary.get("parts") or {}).items():
        part = _part(have, ref)
        axes[part] = [MEAS.number(v, part[0]) for v in (vs if isinstance(vs, list) else [vs])]
    if vary.get("temp") is not None:
        t = vary["temp"]
        axes["temp"] = [float(v) for v in (t if isinstance(t, list) else [t])]
        if any(not -273.15 < v <= 1000 for v in axes["temp"]):
            raise ValueError("temp is in degrees Celsius")
    if any(not v for v in axes.values()):
        raise ValueError("vary: an empty list of values")
    n = vary.get("runs", 100) if vary.get("tolerance") else 1
    if isinstance(n, bool) or not isinstance(n, int) or n < 1 or (n < 2 and vary.get("tolerance")):
        raise ValueError("vary: runs must be a whole number from 2")
    if (many := n * math.prod(len(v) for v in axes.values())) > MOST_RUNS:
        raise ValueError(f"vary: {many} runs; at most {MOST_RUNS}")
    grid = [dict(zip(axes, combo)) for combo in itertools.product(*axes.values())]
    if not vary.get("tolerance"):
        if "runs" in vary or "seed" in vary:
            raise ValueError("vary: runs and seed go with tolerance")
        if not axes:
            raise ValueError("vary: give parts, temp or tolerance")
        runs = grid
    else:
        spread: dict[str, float] = {}
        for pattern, tol in vary["tolerance"].items():
            hits = [r for r in have if fnmatch.fnmatchcase(r.upper(), str(pattern).upper())]
            if not hits:
                raise KeyError(f"tolerance {pattern!r}: no such part; there are {', '.join(sorted(have)) or 'none'}")
            share = float(str(tol).rstrip("%")) / 100 if str(tol).endswith("%") else float(tol)
            if not 0 < share < 1:
                raise ValueError(f"tolerance {tol!r}: a share like '5%'")
            for r in hits:
                spread[r] = share
        rng = random.Random(vary.get("seed", 1))
        runs = [{**g, **{r: g.get(r, have[r]) * (1 + rng.uniform(-s, s)) for r, s in spread.items()}} for g in grid for _ in range(n)]
    return runs, bool(vary.get("tolerance"))


_NODES = {**dict.fromkeys("RCLVIDBFHWT", 2), **dict.fromkeys("QJZ", 3), **dict.fromkeys("MEGS", 4)}      # nodes after a part's name


def _nodes(netlist: list[str]) -> set[str]:
    out = set()
    for ln in netlist[1:]:
        tok = [t for t in ln.split() if "=" not in t]
        if tok and tok[0][0].isalpha():
            out |= set(tok[1:-1] if tok[0][0].upper() not in _NODES else tok[1:1 + _NODES[tok[0][0].upper()]])
    return out


def _vectors(netlist: list[str]) -> dict[str, str]:
    """{as a user writes it, 'out' or 'I(V1)': ngspice's name of it}"""
    nodes = {n.lstrip("/").lower(): n.lower() for n in _nodes(netlist) if n not in ("0", "GND")}
    branches = {f"I({t[0].upper()})": f"{t[0].lower()}#branch" for ln in netlist[1:] if (t := ln.split()) and t[0][0].upper() in "VLEH"}
    return {**nodes, **branches}


def _wanted(names: list[str], have: dict[str, str]) -> dict[str, str]:
    out, missing = {}, []
    for n in names:
        key = _probe_key(n)
        if key in have:
            out[n] = have[key]
        else:
            missing.append(n)
    if missing:
        raise KeyError(f"no node or current {', '.join(missing)}; there are {near(have, missing[0])}")
    return out


def _curves(vecs: dict, analysis: str, names: dict[str, str]) -> tuple[list, dict]:
    """(x, {what the user calls it: its values}) of one run."""
    if "error" in vecs:
        raise RuntimeError(vecs["error"])
    scale = {"tran": "time", "ac": "frequency"}.get(analysis) or next((k for k in vecs if k.endswith("-sweep")), None)
    whole = {}
    for user, ng in names.items():
        v = vecs.get(ng) or vecs.get(ng.lstrip("/"))
        if v is None:
            raise RuntimeError(f"ngspice gave no curve for {user}")
        whole[user] = [complex(a, b) for a, b in zip(v["re"], v["im"])] if "im" in v else v["re"]
    return (vecs[scale]["re"] if scale else [0.0]), whole


def _figure(m: str, analysis: str, x, signals) -> float | str:
    try:
        return _sig(MEAS.measure(m, analysis, x, signals))
    except ValueError as e:
        return str(e).split(": ", 1)[-1]


def _spread(rows: list[dict], figures: list[str], ran: list[dict], grid: bool) -> dict:
    out = {}
    for f in figures:
        good = [(r[f], i) for i, r in enumerate(rows) if not isinstance(r[f], str)]
        row: dict = {"runs": len(good)}
        if good:
            lo, hi, v = min(good), max(good), [g[0] for g in good]
            named = lambda i: {k: _sig(x) for k, x in ran[i].items()}      # noqa: E731
            row |= {"min": lo[0], "mean": _sig(statistics.fmean(v)), "max": hi[0], **({} if grid else {"sd": _sig(statistics.pstdev(v))}),
                    "min_at": named(lo[1]), "max_at": named(hi[1])}
        if len(good) < len(rows):
            row["failed"] = first(sorted({str(r[f]) for r in rows if isinstance(r[f], str)}), 3)
        out[f] = row
    return out


def _few(schematic_path: str, analysis: str, params: dict, timeout: float) -> dict:
    """tf, sens and pz."""
    need = {"tf": {"output", "source"}, "sens": {"output"}, "pz": {"input", "output"}}[analysis]
    if set(params) != need:
        raise ValueError(f"{analysis} takes params {', '.join(sorted(need))}, like {{'output': 'OUT'"
                         + (", 'source': 'V1'}" if "source" in need else ", 'input': 'IN'}" if "input" in need else "}"))
    with tempfile.TemporaryDirectory(prefix="kicad_sim_") as tmp:
        skipped: list[str] = []
        net = _netlist(schematic_path, skipped)
        have = _vectors(net)
        node = {k: _wanted([str(params[k])], have)[str(params[k])] for k in need - {"source"}}
        if analysis == "tf":
            src = _part({ln.split()[0]: 0 for ln in net[1:] if ln[:1].upper() in ("V", "I")}, params["source"])
            cmd = f"tf v({node['output']}) {src.lower()}"
        else:
            cmd = f"sens v({node['output']})" if analysis == "sens" else f"pz {node['input']} 0 {node['output']} 0 vol pz"
        res = _run_worker(net, cmd, Path(tmp), timeout, {"printed": True} if analysis == "pz" else None)
    out = {"analysis": analysis, "command": cmd, "skipped": skipped}
    if analysis == "pz":
        text = "\n".join(res["printed"])
        found = re.findall(r"\b(pole|zero|all)(?:\((\d+)\))?\s*=\s*([-+.\de]+),\s*([-+.\de]+)", text)
        rows = {"pole": [], "zero": []}
        for kind, _, re_, im in found:
            z = complex(float(re_), float(im))
            hz = abs(z) / (2 * math.pi)
            rows["zero" if kind == "zero" else "pole"].append({"hz": _sig(hz), **({"q": _sig(abs(z) / (2 * abs(z.real)))} if z.imag and z.real else {}),
                                                              **({"unstable": True} if kind != "zero" and z.real > 0 else {})})
        if not found:
            raise RuntimeError("ngspice found no pole: " + " | ".join(res["printed"][-6:]))
        return {**out, "poles": rows["pole"], "zeros": rows["zero"]}
    v = {k: x["re"][0] for k, x in res["vectors"].items() if x.get("re")}
    if analysis == "tf":
        got = {("gain" if k.lower() == "transfer_function" else "output_ohm" if k.startswith("output_imp") else "input_ohm"): _sig(x) for k, x in v.items()}
        return {**out, **got}
    parts = values(net)
    low = {r.lower(): r for r in parts}
    rows = [{"part": low[k], "per_unit": _sig(x), "per_1_percent": _sig(x * parts[low[k]] / 100)} for k, x in v.items() if k in low]
    rows.sort(key=lambda r: -abs(r["per_1_percent"]))
    return {**out, "units": "volts of the output for one ohm, farad, volt more, and for 1 % more", "parts": first(rows, ROWS)}


def run(schematic_path: str, analysis: str, params: dict, cmd: str, probes: list | None, measure: list | None, vary: dict | None,
        plot_path: str | None, timeout: float) -> dict:
    if analysis in ("tf", "sens", "pz"):
        if measure or vary is not None or probes or plot_path:
            raise ValueError(f"{analysis} answers with its own figures: no measure, vary, probes or plot_path")
        return _few(schematic_path, analysis, params, timeout)
    if analysis == "noise":
        raise ValueError("noise has its totals: measure and vary are for op, tran, ac and dc")
    if isinstance(measure, str) or not all(isinstance(m, str) for m in measure or []) or len(measure or []) > 30:
        raise ValueError("measure is a list of up to 30 texts like ['rise(OUT)', 'max(OUT)']")
    asked = [n for m in measure or [] for n in MEAS.signals_in(m, analysis)]         # refuses what it can't read before anything runs
    if analysis != "op" and not measure:
        raise ValueError(f"vary of {analysis} needs measure: the figures to compare, like ['{'bandwidth' if analysis == 'ac' else 'max'}(OUT)']")
    with tempfile.TemporaryDirectory(prefix="kicad_sim_") as tmp:
        skipped: list[str] = []
        net = _netlist(schematic_path, skipped)
        have = _vectors(net)
        if analysis == "op":
            asked = [str(p) for p in probes] if probes else [k.upper() if not k.startswith("I(") else k for k in have if not re.search(r"net-_", k)]
        names = _wanted(list(dict.fromkeys([*asked, *(probes or [])])), have)
        runs, at_random = plan(vary, values(net, analysis)) if vary is not None else ([], False)
        keep = [*names.values(), *(n.lstrip("/") for n in names.values()), "time", "frequency", "v-sweep", "i-sweep", "temp-sweep", "res-sweep"]
        res = _run_worker(net, cmd, Path(tmp), timeout, {"keep": keep, "runs": [[_change(*c) for c in r.items()] for r in runs]})
    out = {"analysis": analysis, "command": cmd, "skipped": skipped}
    base = _curves(res["runs"][0], analysis, names)
    if vary is None or analysis != "op":
        figures = list(measure or [])
        out["measure"] = {m: _figure(m, analysis, *base) for m in figures}
        if creeps := list(dict.fromkeys(c for m in figures if not isinstance(out["measure"][m], str) and (c := MEAS.creep(m, analysis, *base)))):
            out["notes"] = creeps
    else:
        figures = list(names)
        out["nodes"] = {n: _sig(base[1][n][0]) for n in figures}
    if plot_path:
        draw = {n: [20 * math.log10(abs(q)) if q else -400.0 for q in v] if analysis == "ac" else v for n, v in base[1].items()}
        _plot_png(Path(plot_path), base[0], {"tran": "time", "ac": "frequency"}.get(analysis, "sweep"), draw, "dB" if analysis == "ac" else "value",
                  analysis == "ac", f"{analysis}: {cmd}")
        out["plot"] = str(plot_path)
    if vary is None:
        return out
    rows = []
    for i, changed in enumerate(runs):
        try:
            c = _curves(res["runs"][i + 1], analysis, names) if i + 1 < len(res["runs"]) else None
            figs = {f: _sig(c[1][f][0]) for f in figures} if c and analysis == "op" else {f: _figure(f, analysis, *c) for f in figures} if c else None
        except RuntimeError as e:
            figs = {f: f"ngspice: {e}" for f in figures}
        rows.append(figs or {f: "ngspice stopped before this run" for f in figures})
    out["spread"] = _spread(rows, figures, runs, not at_random)
    out["runs"] = len(runs)
    if not at_random:
        out["each"] = first([{**{k: _sig(v) for k, v in r.items()}, **f} for r, f in zip(runs, rows)], ROWS)
    return out
