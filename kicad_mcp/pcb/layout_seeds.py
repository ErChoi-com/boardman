"""One layout problem from several seeds at a time, each in a Python process of its own, and the best answer."""
from __future__ import annotations

import os
import pickle
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..kicad import cli
from .arrange import arrange


def side_by_side(pb, seeds, here, effort) -> tuple[dict, list]:
    """(the best answer, what each came to: {seed, rank, wire, crossings, left, off: how many limits it misses, at}) of these seeds. Which one is done first changes nothing."""
    if len(seeds) == 1:
        return {**arrange(pb, seeds[0], here, effort), "seed": seeds[0]}, []
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "problem").write_bytes(pickle.dumps((pb, here, effort)))

        def one(seed):
            r = cli.python([tmp, str(seed)], module=__name__, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            if r.returncode:
                raise RuntimeError(f"seed {seed}: {(r.stderr or r.stdout)[-800:]}")
            return {**pickle.loads((Path(tmp) / str(seed)).read_bytes()), "seed": seed}
        with ThreadPoolExecutor(os.cpu_count()) as pool:
            got = list(pool.map(one, seeds))
    return min(got, key=lambda r: (r["rank"], r["seed"])), [{**{k: r[k] for k in ("seed", "rank", "wire", "crossings", "left", "at")}, "off": len(r["off"])} for r in got]


if __name__ == "__main__":
    work, seed = Path(sys.argv[1]), sys.argv[2]
    pb, here, effort = pickle.loads((work / "problem").read_bytes())
    (work / seed).write_bytes(pickle.dumps(arrange(pb, int(seed), here, effort)))
