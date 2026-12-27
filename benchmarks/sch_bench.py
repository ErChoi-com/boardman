"""Schematic layout benchmark: the NodeX-F407 example's sheets as auto_layout_schematic draws them, scored
against the schematic constraints, then explore_schematic on each sheet with the same connections.

    python benchmarks/sch_bench.py OUT_DIR [--explore] [--candidates N]

Builds the example into OUT_DIR (examples/NodeX-F407/build.py, run from a copy so the repo is untouched),
recording each auto_layout_schematic call. Writes OUT_DIR/sch_results.json and prints a table.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def build(out: Path) -> dict:
    """Run the example's build.py from out/, recording what each sheet was laid out with."""
    from kicad_mcp.sch import sch_autoplace
    src = REPO / "examples" / "NodeX-F407" / "build.py"
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, out / "build.py")
    calls, real = {}, sch_autoplace.auto_layout_schematic

    def rec(path, nets, power=None, no_connect=None, *a, **k):
        name = Path(path).name
        calls[name] = {"args": {"nets": nets, "power": power, "no_connect": no_connect}}
        shutil.copy2(path, out / f"{name}.unlaid")      # the sheet before layout, for explore_schematic
        t0 = time.time()
        try:
            return real(path, nets, power, no_connect, *a, **k)
        except ValueError as e:                          # the build goes on; the sheet is reported as failed
            calls[name]["error"] = str(e)
            return {}
        finally:
            calls[name]["seconds"] = round(time.time() - t0, 1)
            (out / "calls.json").write_text(json.dumps(calls, indent=1), encoding="utf-8")
    sch_autoplace.auto_layout_schematic = rec
    import importlib.util
    spec = importlib.util.spec_from_file_location("nodex_build", out / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.build()
    sch_autoplace.auto_layout_schematic = real
    return calls


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--explore", action="store_true")
    ap.add_argument("--candidates", type=int, default=7)
    a = ap.parse_args()
    from kicad_mcp.explore import explore_core as E, explore_sch as X
    calls = build(a.out)
    proj = a.out / "NodeX-F407"
    res = {}
    for name, call in sorted(calls.items()):
        sheet = proj / name
        cons = E.load(str(sheet), "schematic")
        row = {"layout_seconds": call["seconds"], "layout_error": call.get("error")}
        if not call.get("error"):
            s = E.score(X.measure(str(sheet), cons), cons)
            row["before"] = {"score": s["total"], "hard_failures": s["hard_failures"],
                             "counts": {t: v["count"] for t, v in s["terms"].items()}}
        if a.explore:
            shutil.copy2(a.out / f"{name}.unlaid", sheet)   # every candidate starts from the unlaid sheet
            r = X.explore_schematic(str(sheet), **call["args"], candidates=a.candidates,
                                    out_dir=str(a.out / "explore" / name))
            b = r["best"]
            row["after"] = {"name": b["name"], "score": b["score"], "hard_failures": b["hard_failures"],
                            "counts": {t: v["count"] for t, v in b["terms"].items()}} if b else None
            row["candidates"] = r["candidates"]
        res[name] = row
        (a.out / "sch_results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    keys = ["text_overlap", "wire_through_part", "parts_overlap", "wire_crossings", "too_close", "flow_backwards",
            "power_upside_down", "bends", "labels", "wire_length"]
    print(f"{'sheet':28} {'':7} {'score':>8} " + " ".join(f"{k[:9]:>9}" for k in keys))
    for name, row in res.items():
        if row.get("layout_error"):
            print(f"{name:28} layout failed after {row['layout_seconds']} s: {row['layout_error'][:80]}")
        for when in ("before", "after"):
            if row.get(when):
                c = row[when]["counts"]
                print(f"{name:28} {when:7} {row[when]['score']:8.1f} " + " ".join(f"{c.get(k, 0):>9}" for k in keys))


if __name__ == "__main__":
    main()
