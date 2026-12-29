"""The big choices that whoever steers the placer may make, in words, turned into what the search keeps.

    edge    {ref: "left"}       the board edge a plug or a header goes to: a strip along it as deep as the part is
    at_pin  {ref: "U2.5"}       the pin a capacitor or a resistor is there for, where the drawing doesn't say it
    rotation {ref: 180}         the angle a part stands at, as KiCad shows it: for a plug whose footprint doesn't say which way it opens, or
            the main chip turned so that its pins face what they go to
    regions a plug whose region reaches the board's edge may hang over that edge as far as its mouth asks: a region is where it goes, not
            a wall that keeps its mouth inside the board

Nothing here knows a board: sizes come from the part and the outline."""
from __future__ import annotations

EDGES = ("left", "right", "top", "bottom")
TOUCH = 1e-3
AT_PIN_MM = 3.0         # as near as the placer asks a capacitor to its pin where no formula has a figure (place_rules: decap_max_mm)


def edges(v, refs, ref_of) -> dict:
    """{ref: edge}, or ValueError / KeyError saying what is wrong."""
    if not isinstance(v, dict):
        raise ValueError(f"edge must be a dict {{ref: 'left' | 'right' | 'top' | 'bottom'}}, got {v!r}")
    for ref, e in v.items():
        if e not in EDGES:
            raise ValueError(f"edge of {ref} must be one of {', '.join(EDGES)}, got {e!r}")
    return {ref_of(r, refs, "edge"): e for r, e in v.items()}


def turns(v, refs, ref_of) -> dict:
    """{ref: 0 | 90 | 180 | 270}, KiCad's own angle, or ValueError / KeyError saying what is wrong."""
    if not isinstance(v, dict):
        raise ValueError(f"rotation must be a dict {{ref: 0 | 90 | 180 | 270}}, got {v!r}")
    for ref, deg in v.items():
        if isinstance(deg, bool) or not isinstance(deg, (int, float)) or deg % 90:
            raise ValueError(f"rotation of {ref} must be 0, 90, 180 or 270, got {deg!r}")
    return {ref_of(r, refs, "rotation"): int(deg % 360) for r, deg in v.items()}


def both(ref: str, edge: str, along: list, region) -> list[float]:
    """The part of the strip along an edge that also lies in the region given for the same part."""
    if region is None:
        return along
    got = [max(along[0], region[0]), max(along[1], region[1]), min(along[2], region[2]), min(along[3], region[3])]
    if got[2] <= got[0] or got[3] <= got[1]:
        raise ValueError(f"{ref}: its region {region} doesn't reach the {edge} edge that it is to stand on")
    return got


def pins(v, footprints: list[dict]) -> dict:
    """{ref: "REF.number"} of parts that are there for one pin; the two have to share a net."""
    if not isinstance(v, dict):
        raise ValueError(f"at_pin must be a dict {{ref: 'U2.5'}}, got {v!r}")
    nets = {d["ref"]: {str(p["num"]): p.get("net") for p in d["pad_list"]} for d in footprints}
    for ref, pin in v.items():
        to, _, num = str(pin).partition(".")
        if ref not in nets or to not in nets:
            raise KeyError(f"at_pin: no footprint {ref if ref not in nets else to!r} on the board")
        if num not in nets[to]:
            raise ValueError(f"at_pin of {ref}: {to} has no pin {num!r}, it has {', '.join(sorted(nets[to])[:40])}")
        if not nets[to][num] or nets[to][num] not in nets[ref].values():
            raise ValueError(f"at_pin of {ref}: it isn't joined to {pin} (that pin is on {nets[to][num] or 'no net'}, {ref} on "
                             f"{', '.join(sorted({n for n in nets[ref].values() if n}))})")
    return dict(v)


def strip(p, edge: str, bbox, rot: int, slack: float) -> list[float]:
    """The part of the board along that edge, as deep as p is when it faces out there with rotation rot, and slack more for what has no
    mouth on the edge itself: how far in the search may set it (edge clearance and grid)."""
    x0, y0, x1, y1 = bbox
    r = p.rect(0, 0, rot)
    deep = r[2] - r[0] if edge in ("left", "right") else r[3] - r[1]
    deep += 0.0 if p.edge_hint else slack
    return {"left": [x0, y0, min(x0 + deep, x1), y1], "right": [max(x1 - deep, x0), y0, x1, y1],
            "top": [x0, y0, x1, min(y0 + deep, y1)], "bottom": [x0, max(y1 - deep, y0), x1, y1]}[edge]


def over_the_edge(p, region, bbox) -> list[float]:
    """The region of a plug whose mouth goes on the board's edge, let out where it reaches that edge by as much as the part is long."""
    if not p.edge_hint:
        return list(region)
    long = max(p.lbox[2] - p.lbox[0], p.lbox[3] - p.lbox[1])
    return [v - long if k < 2 and v <= bbox[k] + TOUCH else v + long if k > 1 and v >= bbox[k] - TOUCH else v for k, v in enumerate(region)]


def crowded(regions: dict, stuck: list[str]) -> str:
    """'; the regions of J3 and J4 overlap ...' for parts that found no place in their regions: what whoever gave them can change."""
    pairs = sorted({tuple(sorted((a, b))) for a in stuck for b in regions if a in regions and a != b
                    and min(regions[a][2], regions[b][2]) - max(regions[a][0], regions[b][0]) > TOUCH
                    and min(regions[a][3], regions[b][3]) - max(regions[a][1], regions[b][1]) > TOUCH})
    if not pairs:
        return ""
    return "; the regions of " + ", ".join(f"{a} and {b}" for a, b in pairs[:5]) + " overlap: give each its own, or larger ones"


# ----------------------------------------------------------------------------- the same choices for the placer that takes a list of conditions
def as_conditions(constraints: dict, footprints: list[dict], outline: list) -> list[dict]:
    """The big choices as entries of the project's list of conditions (conditions.py), as `from: "agent"`: what a region, a side, a keep-out,
    a distance or a warm part comes to in numbers. What that list has no quantity for is in narrow()."""
    from . import place_anneal as PA
    refs = {d["ref"] for d in footprints}
    cons = PA.validate(constraints, refs, outline)
    out = [{"quantity": "area", "of": ["*"], "outside": list(k), "why": "kept free"} for k in cons["keepouts"]]
    for ref in sorted({*cons["regions"], *cons["side"]}):
        out.append({"quantity": "area", "of": [ref], "inside": list(cons["regions"].get(ref, outline)), "side": cons["side"].get(ref),
                    "why": "the part of the board it was given" if ref in cons["regions"] else "the side it was given"})
    out += [{"quantity": "gap", "of": [a, b], "lower": mm, "hard": False, "why": "kept apart"} for a, b, mm in cons["apart"]]
    hot = cons["hot"]
    out += [{"quantity": "gap", "of": [a, b], "lower": cons["hot_spacing"], "hard": False, "why": "both get warm"} for i, a in enumerate(hot) for b in hot[i + 1:]]
    for ref, pin in pins((constraints or {}).get("at_pin") or {}, footprints).items():
        net = next(p.get("net") for d in footprints if d["ref"] == pin.partition(".")[0] for p in d["pad_list"] if str(p["num"]) == pin.partition(".")[2])
        own = next(p["num"] for d in footprints if d["ref"] == ref for p in d["pad_list"] if p.get("net") == net)
        out.append({"quantity": "distance", "of": [f"{ref}.{own}", pin], "upper": AT_PIN_MM, "hard": False, "why": "it is there for that pin"})
    return [{k: v for k, v in {**e, "from": "agent"}.items() if v is not None} for e in out]


def narrow(problem, constraints: dict, step: float = 90.0) -> None:
    """The choices that say how a part may stand, not where: an angle, and the edge a plug goes to. Fewer turns and fewer lines for its body."""
    axis = {"left": (0, 0), "right": (0, 1), "top": (1, 0), "bottom": (1, 1)}       # which way the edge runs, and whether it is the far one
    x0, y0, x1, y1 = problem.box
    for b in problem.bodies:
        if b.at is not None:
            continue
        if (deg := (constraints.get("rotation") or {}).get(b.name)) is not None:
            b.turns = (int(deg % 360 // step),)
        if (edge := (constraints.get("edge") or {}).get(b.name)) is not None:
            on, far = axis[edge]
            mid = ((x0 + x1) / 2, (y0 + y1) / 2)[on]
            b.lines = tuple(w for w in b.lines if w[0] == on and (w[1] > mid) == bool(far)) or b.lines
        if len(b.turns) == 1 and b.lines:
            b.lines = tuple((a, v, b.turns[0]) for a, v, _ in b.lines)
