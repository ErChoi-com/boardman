"""One layout problem from several seeds at a time, and the best answer."""
from __future__ import annotations

import os
import pickle
import tempfile
from pathlib import Path

from ..kicad.workers import run_all
from ..pcb.arrange import arrange


def side_by_side(pb, seeds, here, effort) -> tuple[dict, list]:
    """(the best answer, [{"seed", "rank"}]) of these seeds, each in a process of its own. Which one is done first changes nothing."""
    if len(seeds) == 1:
        return {**arrange(pb, seeds[0], here, effort), "seed": seeds[0]}, []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "problem").write_bytes(pickle.dumps((pb, here, effort)))
        said = run_all([{"name": str(s), "worker": f"{__name__}:_one", "work": tmp, "seed": s} for s in seeds], os.cpu_count() or 1, work)
        if bad := [r["error"] for r in said if "error" in r]:
            raise RuntimeError(bad[0])
        got = [{**pickle.loads((work / str(s)).read_bytes()), "seed": s} for s in seeds]
    return min(got, key=lambda r: (r["rank"], r["seed"])), [{"seed": r["seed"], "rank": r["rank"]} for r in got]


def _one(spec) -> dict:
    work = Path(spec["work"])
    pb, here, effort = pickle.loads((work / "problem").read_bytes())
    (work / str(spec["seed"])).write_bytes(pickle.dumps(arrange(pb, spec["seed"], here, effort)))
    return {}
