"""Work done side by side, each piece in a Python process of its own: candidates of the searches, sheets of a design, seeds of a layout."""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import cli


def run_all(specs: list[dict], workers: int, work: Path) -> list[dict]:
    """Run each spec in its own Python process, `workers` at a time. A spec names its worker function as
    "module:function" (spec["worker"]); the function gets the spec and returns a JSON-able dict. Separate
    processes because pcbnew and the router keep global state, and so candidates run side by side."""
    work.mkdir(parents=True, exist_ok=True)
    root = str(Path(__file__).resolve().parents[2])

    def one(spec):
        f = work / f"spec-{spec['name']}.json"
        f.write_text(json.dumps(spec), encoding="utf-8")
        o = f.with_name(f"result-{spec['name']}.json")
        env = dict(os.environ)
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        t0 = time.time()
        try:
            r = cli.python([str(f), str(o)], env=env, module="kicad_mcp.kicad.workers",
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


def _main(spec_file: str, out_file: str) -> None:
    spec = json.loads(Path(spec_file).read_text(encoding="utf-8"))
    mod, fn = spec["worker"].split(":")
    if mod.split(".")[:2] not in (["kicad_mcp", "explore"], ["kicad_mcp", "design"], ["kicad_mcp", "pcb"]):
        raise ValueError(f"not a worker: {spec['worker']}")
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
