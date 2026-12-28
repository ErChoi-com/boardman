"""The big choices that whoever steers the placer may make, in words, turned into what the search keeps.

    edge    {ref: "left"}       the board edge a plug or a header goes to: a strip along it as deep as the part is
    at_pin  {ref: "U2.5"}       the pin a capacitor or a resistor is there for, where the drawing doesn't say it
    regions a plug whose region reaches the board's edge may hang over that edge as far as its mouth asks: a region is where it goes, not
            a wall that keeps its mouth inside the board

Nothing here knows a board: sizes come from the part and the outline."""
from __future__ import annotations

EDGES = ("left", "right", "top", "bottom")
TOUCH = 1e-3


def edges(v, refs, ref_of) -> dict:
    """{ref: edge}, or ValueError / KeyError saying what is wrong."""
    if not isinstance(v, dict):
        raise ValueError(f"edge must be a dict {{ref: 'left' | 'right' | 'top' | 'bottom'}}, got {v!r}")
    for ref, e in v.items():
        if e not in EDGES:
            raise ValueError(f"edge of {ref} must be one of {', '.join(EDGES)}, got {e!r}")
    return {ref_of(r, refs, "edge"): e for r, e in v.items()}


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
