"""The candidate-search engine shared by explore_layouts (board) and explore_schematic (schematic sheets).

Generate many candidates, measure each one, score it against the constraints, keep the best. The engine
knows nothing about boards or schematics; each side plugs in three kinds of thing:

  terms       term(side, name, weight, hard, doc, fixed=False): one rule. Hard terms reject a candidate when
              their count is above the limit (params "<name>_max", default 0); every term adds weight x
              count to a penalty (lower is better) and is reported on its own. A fixed term is a hard limit
              no layer of constraints can lift (no soft, no <name>_max, weight above 0): fab minimums, DRC.
  params      param(side, name, default, check=None, what=""): a setting the measurers read; check(value)
              refuses a value of the right type but wrong shape (what says what it must be).
  measurers   @measurer(side, stage, "term", ...): a function (ctx, params) -> {term: count} for the terms it
              names. A stage groups measurers that need the same input ("place": an unrouted board, "routed",
              "sheet"). One function may measure several terms that share work.
  variants    variant(side, kind, name, settings): one way to make a candidate (a router plan, a placer seed,
              a set of schematic spacings). Candidates cycle through a kind's variants in registration order.

Adding a rule is one term() call plus a measurer; adding a way to make candidates of an existing kind is one
variant() call.
Nothing in the engine or the tools changes.

Constraints come in two layers: the registered defaults (the fixed rules), then the designer's own
requirements for this design: the "layout" block of the project's intent.json, then
<project>/boardman_constraints.json, then a tool call's own `constraints` argument. Each layer can set
weights, move terms between hard and soft ("hard": [...], "soft": [...]), and set parameters:

    {"pcb": {"weights": {"vias": 2}, "hard": ["copper_over_text"], "params": {"decap_max_mm": 2.5}},
     "schematic": {"weights": {"wire_crossings": 5}, "soft": ["text_overlap"]}}

Unknown terms, parameters and keys are refused, so a typo can't silently do nothing.
"""
from __future__ import annotations

import copy
import fnmatch
import importlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

FILE = "boardman_constraints.json"
SIDES = ("pcb", "schematic")


@dataclass
class Term:
    name: str
    weight: float
    hard: bool
    doc: str
    fixed: bool = False


@dataclass
class Side:
    terms: dict = field(default_factory=dict)        # name -> Term
    params: dict = field(default_factory=dict)       # name -> default value
    checks: dict = field(default_factory=dict)       # name -> (check(value) -> bool, what it must be)
    measurers: list = field(default_factory=list)    # (stage, fn, names)
    variants: dict = field(default_factory=dict)     # kind -> [(name, settings)]


REGISTRY = {s: Side() for s in SIDES}


def term(side: str, name: str, weight: float, hard: bool, doc: str, fixed: bool = False) -> None:
    REGISTRY[side].terms[name] = Term(name, float(weight), bool(hard or fixed), doc, bool(fixed))


def param(side: str, name: str, default, check=None, what: str = "") -> None:
    REGISTRY[side].params[name] = default
    if check is not None:
        REGISTRY[side].checks[name] = (check, what)


# shapes a container parameter's value may have (param(..., check=...))
def is_names(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def is_groups(v) -> bool:
    return isinstance(v, dict) and all(isinstance(k, str) and is_names(g) for k, g in v.items())


def is_rects(v) -> bool:
    return isinstance(v, list) and all(isinstance(r, list) and len(r) == 4 and all(_num(x) for x in r)
                                       and r[0] < r[2] and r[1] < r[3] for r in v)


def is_amounts(v, positive: bool = False) -> bool:
    return isinstance(v, dict) and all(isinstance(k, str) and _num_ok(x) and (x > 0 or not positive)
                                       for k, x in v.items())


def measurer(side: str, stage: str, *names: str):
    def deco(fn):
        unknown = [n for n in names if n not in REGISTRY[side].terms]
        if unknown:
            raise ValueError(f"measurer {fn.__name__} names unregistered term(s) {unknown}")
        REGISTRY[side].measurers.append((stage, fn, names))
        return fn
    return deco


def variant(side: str, kind: str, name: str, settings: dict) -> None:
    REGISTRY[side].variants.setdefault(kind, []).append((name, dict(settings)))


def variants(side: str, kind: str) -> list:
    return list(REGISTRY[side].variants.get(kind, []))


def measure(side: str, ctx, cons: dict, stages) -> dict:
    """Run every measurer of the given stages; {term: count}. A measurer may leave data for a later one on ctx."""
    out = {}
    for stage, fn, names in REGISTRY[side].measurers:
        if stage in stages:
            got = fn(ctx, cons["params"])
            out.update({k: v for k, v in got.items() if k in names})
    return out


# ----------------------------------------------------------------------------- constraints
def _defaults(side: str) -> dict:
    R = REGISTRY[side]
    return {"weights": {k: t.weight for k, t in R.terms.items()},
            "hard": sorted(k for k, t in R.terms.items() if t.hard),
            "params": copy.deepcopy(R.params)}


def _num(v) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def _num_ok(v) -> bool:
    return _num(v) and v >= 0


def _merge(base: dict, over: dict, side: str, where: str) -> dict:
    R = REGISTRY[side]
    if not isinstance(over, dict):
        raise ValueError(f"{where}: '{side}' must be an object")
    allowed = {"weights", "hard", "soft", "params"}
    bad = sorted(set(over) - allowed)
    if bad:
        raise ValueError(f"{where}.{side}: unknown key(s) {bad}; allowed: {sorted(allowed)}")
    out = copy.deepcopy(base)
    w = over.get("weights", {})
    if not isinstance(w, dict):
        raise ValueError(f"{where}.{side}.weights must be an object")
    for k, v in w.items():
        if k not in R.terms:
            raise ValueError(f"{where}.{side}.weights: unknown term {k!r}; terms: {sorted(R.terms)}")
        if not _num_ok(v):
            raise ValueError(f"{where}.{side}.weights.{k} must be a number >= 0, got {v!r}")
        if R.terms[k].fixed and v <= 0:
            raise ValueError(f"{where}.{side}.weights.{k}: {k} is a fixed hard limit; its weight must stay above 0")
        out["weights"][k] = float(v)
    hard = set(out["hard"])
    for key, add in (("hard", True), ("soft", False)):
        v = over.get(key, [])
        if not isinstance(v, list) or not all(isinstance(t, str) for t in v):
            raise ValueError(f"{where}.{side}.{key} must be a list of term names")
        for t in v:
            if t not in R.terms:
                raise ValueError(f"{where}.{side}.{key}: unknown term {t!r}; terms: {sorted(R.terms)}")
            if not add and R.terms[t].fixed:
                raise ValueError(f"{where}.{side}.soft: {t} is a fixed hard limit and can't be made soft")
            (hard.add if add else hard.discard)(t)
    both = sorted(set(over.get("hard", [])) & set(over.get("soft", [])))
    if both:
        raise ValueError(f"{where}.{side}: {both} named as both hard and soft")
    out["hard"] = sorted(hard)
    p = over.get("params", {})
    if not isinstance(p, dict):
        raise ValueError(f"{where}.{side}.params must be an object")
    for k, v in p.items():
        if k.endswith("_max") and k[:-4] in R.terms:
            if R.terms[k[:-4]].fixed:
                raise ValueError(f"{where}.{side}.params.{k}: {k[:-4]} is a fixed hard limit; its limit is 0")
            want = 0
        elif k in R.params:
            want = R.params[k]
        else:
            raise ValueError(f"{where}.{side}.params: unknown parameter {k!r}; parameters: {sorted(R.params)} "
                             f"and <term>_max")
        if isinstance(want, (int, float)) and not isinstance(want, bool):
            if not _num_ok(v):
                raise ValueError(f"{where}.{side}.params.{k} must be a number >= 0, got {v!r}")
        elif type(want) is not type(v):
            raise ValueError(f"{where}.{side}.params.{k} must be a {type(want).__name__}, got {v!r}")
        check, what = R.checks.get(k, (None, ""))
        if check is not None and not check(v):
            raise ValueError(f"{where}.{side}.params.{k} must be {what}, got {v!r}")
        out["params"][k] = copy.deepcopy(v)
    return out


def load(path: str | None, side: str, override: dict | None = None) -> dict:
    """The constraints in force: registered defaults, then the project's intent.json "layout" block, then
    <project>/boardman_constraints.json, then `override`. -> {"weights", "hard", "params", "sources"}."""
    if side not in SIDES:
        raise ValueError(f"side must be one of {SIDES}")
    out = _defaults(side)
    sources = ["defaults"]
    layers = []
    folder = None
    if path:     # the project's folder (a sheet may sit in a sub-folder), else the file's own
        from ..design.checkpoints import project_dir
        try:
            folder = project_dir(path)
        except FileNotFoundError:
            folder = Path(path).resolve().parent
    if folder is not None:
        intent = folder / "intent.json"
        if intent.exists():
            try:
                it = json.loads(intent.read_text(encoding="utf-8"))
            except ValueError as e:
                raise ValueError(f"{intent} is not valid JSON: {e}") from None
            lay = it.get("layout") if isinstance(it, dict) else None
            if lay is not None and not isinstance(lay, dict):
                raise ValueError(f"{intent}: \"layout\" must be an object")
            if lay:
                layers.append((lay, "intent.json layout"))
        f = folder / FILE
        if f.exists():
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except ValueError as e:
                raise ValueError(f"{f} is not valid JSON: {e}") from None
            if not isinstance(d, dict):
                raise ValueError(f"{f} must hold an object")
            layers.append((d, FILE))
    if override is not None:
        if not isinstance(override, dict):
            raise ValueError("constraints must be an object like {'weights': {...}, 'hard': [...], 'params': {...}}")
        layers.append(({side: override}, "argument"))
    for d, name in layers:
        bad = sorted(set(d) - set(SIDES))
        if bad:
            raise ValueError(f"{name}: unknown top-level key(s) {bad}; use {list(SIDES)}")
        if side in d:
            out = _merge(out, d[side], side, name)
            sources.append(name)
    out["sources"] = sources
    return out


def matches(name: str, patterns) -> bool:
    """Name or glob match; a hierarchical net (/sheet/NAME) also matches on its last part."""
    short = name.lstrip("/").split("/")[-1]
    return any(fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(short, p) for p in patterns or [])


def score(counts: dict, cons: dict, base: dict | None = None) -> dict:
    """{term: count} -> {"total", "rejected", "hard_failures", "worse_than_current", "terms": {term: {count,
    weight, penalty, hard}}}.
    hard_failures: hard terms over their limit (params "<term>_max", default 0), as they are: a candidate with
    any is rejected. Their counts are still scored, so rejected candidates are still ordered among themselves.
    worse_than_current: with base (the counts of the design as it is), the hard terms the candidate makes
    worse than that; only a candidate with none may be written (a design that already breaks a rule can
    still be improved, never made worse). A weight of 0 takes a term out of the penalty only: a hard term
    still rejects (list it in "soft" to drop its limit; a fixed term can't be)."""
    terms, total, fails, worse = {}, 0.0, [], []
    for t, c in counts.items():
        if c is None or t not in cons["weights"]:
            continue
        w = cons["weights"][t]
        hard = t in cons["hard"]
        pen = w * float(c)
        terms[t] = {"count": round(c, 3) if isinstance(c, float) else c, "weight": w, "penalty": round(pen, 3),
                    "hard": hard}
        limit = cons["params"].get(f"{t}_max", 0)
        if hard and c > limit:
            fails.append(t)
            if base is not None and c > (base.get(t) or 0):
                worse.append(t)
        total += pen
    return {"total": round(total, 3), "rejected": bool(fails), "hard_failures": sorted(fails),
            "worse_than_current": sorted(worse), "terms": terms}


def rank_key(s: dict, name: str = "") -> tuple:
    """Candidates no worse than the design on any hard limit first, then fewest hard limits broken, then
    lowest penalty, then name."""
    return (len(s.get("worse_than_current") or []), len(s["hard_failures"]), s["total"], name)


def describe(side: str, cons: dict) -> dict:
    R = REGISTRY[side]
    return {"sources": cons["sources"],
            "terms": {t: {"weight": cons["weights"][t], "hard": t in cons["hard"], "counts": R.terms[t].doc}
                      for t in R.terms},
            "params": cons["params"]}


# ----------------------------------------------------------------------------- running candidates
EXTRA_FILES = (FILE, "intent.json", "kicad_mcp_style.json", "kicad_mcp_layout.json")


def copy_design(path: str, dst: Path) -> Path:
    """Copy the project holding `path` (its design files, as checkpoints keeps them, and the boardman
    settings files) into dst; returns where `path` is in the copy. Sub-folders holding a .kicad_pro of
    their own (other projects, earlier candidate copies) are left out. A file with no project is copied
    with its own folder's design files."""
    from ..design.checkpoints import _tracked, project_dir
    src = Path(path).resolve()
    try:
        pd = project_dir(str(src))
    except FileNotFoundError:
        pd = src.parent
    dst = Path(dst).resolve()

    others = {q.parent.relative_to(pd) for q in pd.glob("*/**/*.kicad_pro")}   # sub-folders that are projects

    def own(r: Path) -> bool:   # not inside a folder that is a project of its own (an earlier copy)
        return not any(q in others for q in r.parents)
    rel = [r for r in _tracked(pd) if own(r)]
    rel += [Path(n) for n in EXTRA_FILES if (pd / n).is_file()]
    for r in rel:
        (dst / r).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pd / r, dst / r)
    return dst / src.relative_to(pd)


def run_all(specs: list[dict], workers: int, work: Path) -> list[dict]:
    """Run each spec in its own Python process, `workers` at a time. A spec names its worker function as
    "module:function" (spec["worker"]); the function gets the spec and returns a JSON-able dict. Separate
    processes because pcbnew and the router keep global state, and so candidates run side by side."""
    from ..kicad import cli
    work.mkdir(parents=True, exist_ok=True)
    root = str(Path(__file__).resolve().parents[1])

    def one(spec):
        f = work / f"spec-{spec['name']}.json"
        f.write_text(json.dumps(spec), encoding="utf-8")
        o = f.with_name(f"result-{spec['name']}.json")
        env = dict(os.environ)
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        t0 = time.time()
        try:
            r = cli.python([str(f), str(o)], env=env, module="kicad_mcp.explore.explore_core",
                           capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=int(spec.get("timeout", 3600)))
            tail = (r.stderr or r.stdout)
            ok = r.returncode == 0
        except subprocess.TimeoutExpired:
            tail, ok = f"timed out after {spec.get('timeout', 3600)} s", False
        if ok and o.exists():           # a failed run never hands back an earlier run's result file
            return json.loads(o.read_text(encoding="utf-8"))
        return {"name": spec["name"], "error": f"worker failed: {tail}", "seconds": round(time.time() - t0, 1)}

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        return list(ex.map(one, specs))


def scored(r: dict, cons: dict, base: dict, **extra) -> dict:
    """One candidate's result row: its score (hard limits no tighter than `base`, the design as it is),
    every term, or its error."""
    if "error" in r:
        return {"name": r["name"], "error": r["error"], "seconds": r.get("seconds")}
    s = score(r["counts"], cons, base)
    return {"name": r["name"], **extra, "score": s["total"], "rejected": s["rejected"],
            "hard_failures": s["hard_failures"], "worse_than_current": s["worse_than_current"], "terms": s["terms"],
            "seconds": r.get("seconds")}


def choose(rows: list[dict], cur: dict, target: Path, file_key: str, apply: bool, after=None) -> dict:
    """Pick the best row: the best-ranked one that may be written (no hard limit worse than the target has
    it now and a penalty below `cur`'s, the target as it is, scored), else the best-ranked one. With apply,
    write its file (row[file_key]) over target after a checkpoint, only if it may be written."""
    def writable(r):
        return not r["worse_than_current"] and r["score"] < cur["total"]
    good = sorted((r for r in rows if "error" not in r),
                  key=lambda r: rank_key({**r, "total": r["score"]}, r["name"]))
    # writable ones first (one with a failure the design already has can rank behind a clean one that
    # scores worse than now)
    good.sort(key=lambda r: not writable(r))
    out = {"current": {"score": cur["total"], "hard_failures": cur["hard_failures"], "terms": cur["terms"]},
           "candidates": [{k: v for k, v in r.items() if k != "terms"} for r in rows],
           "best": good[0] if good else None, "written": False}
    best = out["best"]
    if best is None:
        out["not_written"] = "every candidate failed (see candidates[].error)"
        return out
    out["better_than_current"] = writable(best)
    if not apply:
        return out
    if best["worse_than_current"]:
        out["not_written"] = (f"the best candidate makes hard limit(s) {best['worse_than_current']} worse than "
                              f"now: nothing written")
    elif not out["better_than_current"]:
        out["not_written"] = "no candidate scored better than it is now: nothing written"
    else:
        from ..app import check_not_open
        from ..design.checkpoints import checkpoint
        check_not_open(str(target))          # the run can take long: KiCad may have opened it since
        cp = checkpoint(str(target), "before-explore")
        tmp = target.with_name(target.name + ".tw-tmp")
        shutil.copy2(best[file_key], tmp)
        tmp.replace(target)
        if after:
            after(str(target))
        out.update(written=True, checkpoint=cp.get("id"))
    return out


def _main(spec_file: str, out_file: str) -> None:
    spec = json.loads(Path(spec_file).read_text(encoding="utf-8"))
    mod, fn = spec["worker"].split(":")
    if not mod.startswith("kicad_mcp.explore_") and mod not in ("kicad_mcp.explore.finish", "kicad_mcp.design.netlist_design"):
        raise ValueError(f"not an explore worker: {spec['worker']}")
    t0 = time.time()
    try:
        res = getattr(importlib.import_module(mod), fn)(spec)
    except Exception as e:  # noqa: BLE001
        res = {"name": spec["name"], "error": f"{type(e).__name__}: {e}"}
    res.setdefault("name", spec["name"])
    res["seconds"] = round(time.time() - t0, 1)
    Path(out_file).write_text(json.dumps(res, default=str), encoding="utf-8")


if __name__ == "__main__":
    _main(sys.argv[1], sys.argv[2])
