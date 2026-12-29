"""How far apart two parts stand, and what an assembler's table asks for between the two kinds they are (data/part_gaps.json).

Gaps are from the outlines of pads and body, whichever come closer. A part's kind is told by its footprint's name."""
from __future__ import annotations

import functools
import json
import math
import re
from pathlib import Path

DATA = Path(__file__).parents[1] / "data" / "part_gaps.json"
CERAMIC = re.compile(r"(^|[_:])C_\d{4}_|CAPC\d")
SCREW = re.compile(r"MountingHole|Mounting_Hole", re.I)
DRIFTS = re.compile(r"^(TH|RT|NTC)\d")                                   # a thermistor, by its reference
WET = re.compile(r"(^|[_:])CP_(Radial|Elec|Axial)|CAPPR|CAPAE|CAPRAD", re.I)       # electrolyte that dries out with heat


@functools.cache
def _data() -> tuple[dict, dict]:
    d = json.loads(DATA.read_text(encoding="utf-8"))
    return {k: re.compile(v, re.I) for k, v in d["kinds"].items()}, d["assemblers"]


KINDS = tuple(_data()[0])


def assemblers() -> list[str]:
    return sorted(_data()[1])


def kind(fpid: str) -> str | None:
    """The kind of part the tables know a footprint as, by its name; None when they don't."""
    name = fpid.split(":")[-1]
    return next((k for k, rx in _data()[0].items() if rx.search(name)), None)


@functools.cache
def table_gap(who: str, a: str | None, b: str | None) -> float | None:
    """The least gap that assembler asks for between two kinds of part, None where its table has no figure."""
    if who == "none":
        return None
    t = _data()[1][who]["gap_mm"]
    got = [t[x][y] for x, y in ((a, b), (b, a), (a, "*"), (b, "*")) if x in t and y in t[x]]
    return max(got) if got else None


def rect_gap(a, b) -> float:
    dx, dy = max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy) if dx and dy else dx or dy


def exact_gap(a: list, b: list) -> float:
    """Between two parts, each given as the boxes of its pads and body: a part may stand in the notch beside another's leads."""
    if len(a) > len(b):
        a, b = b, a
    best = math.inf
    for x0, y0, x1, y1 in a:
        for u0, v0, u1, v1 in b:
            dx = x0 - u1 if x0 > u1 else u0 - x1
            dy = y0 - v1 if y0 > v1 else v0 - y1
            if dx < best and dy < best:
                g = math.hypot(dx, dy) if dx > 0 and dy > 0 else max(dx, dy, 0.0)
                if g < best:
                    best = g
    return best


def one_stage(a, b) -> bool:
    return bool(a.stage and a.stage in (b.stage, b.ref) or b.stage and b.stage == a.ref)


def serves(a, b) -> bool:
    """One of the two is there for the other, or both for one power stage: close is right."""
    return bool(a.anchor and a.anchor[0] is b or b.anchor and b.anchor[0] is a) or one_stage(a, b)


def coils(parts, stages) -> dict:
    """{ref: its volume in mm3}: each stage's inductor, as high as its name says (H8mm), else half its shorter side."""
    out = {}
    for p in [st["inductor"] for st in stages]:
        w, h = p.solid[2] - p.solid[0], p.solid[3] - p.solid[1]
        m = re.search(r"_H(\d+(?:\.\d+)?)mm", p.fpid)
        out[p.ref] = math.pi / 4 * w * h * (float(m[1]) if m else min(w, h) / 2)
    return out


def half(p) -> float:
    """From a part's middle to its edge, on the average."""
    return math.sqrt((p.solid[2] - p.solid[0]) * (p.solid[3] - p.solid[1]) / math.pi)
