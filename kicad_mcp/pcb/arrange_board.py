"""arrange_board: a board placed by the small core (arrange/) to a list of conditions (conditions.py), and that list's own tool."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pcbnew

from ..app import flip, iu, load, mcp, save
from ..kicad.files import write_text
from ..kicad.sexpr import NEAR
from . import board_conditions, bounds, conditions as C, judgement
from .arrange.layout import Layout
from .layout_seeds import side_by_side


@mcp.tool()
def arrange_board(board_path: str, conditions: list | None = None, sides: str = "top", keep: list | None = None, seed: int = 0, grid_mm: float = 0.5,
                  edge_clearance_mm: float = 0.5, apply: bool = True, mend: bool = False, effort: int = 50, seeds: int = 1) -> dict:
    """Place every part that isn't locked, to a list of conditions: the board's own, worked out by formula from its circuit, those saved with
    the project (layout_conditions), and `conditions`, in the same form: {"quantity": "gap", "of": ["Y1", "L1"], "lower": 10, "why": "..."}.
    Each is a quantity with a lower or an upper bound or both; several on the same things hold together, and those that leave no range are
    refused by name, as is a board or an area too small for the parts it has to hold. sides "top", "both", or "small": resistors and ceramic capacitors on both, chips on top. keep: parts that stay. The same board, conditions and seed give the same layout; another seed
    starts from other places. mend: work on the layout as it stands. effort: how many tries each part gets; twice as many take twice as long. seeds: so
    many from `seed` on are tried side by side, and the best layout stays. Answers {ok, unplaced, missed: [...], conditions: each with its range, who set it, the value reached and the
    margin, wire_mm, crossings}. ok: every part has a place and every hard condition holds."""
    got = arranged(board_path, conditions, sides, keep, seed, grid_mm, edge_clearance_mm, apply, mend, effort, seeds)
    return {**{k: v for k, v in got.items() if k != "at"}, **({"seeds": [{"seed": t["seed"], "rank": t["rank"]} for t in got["seeds"]]} if got.get("seeds") else {})}


def arranged(board_path, conditions=None, sides="top", keep=None, seed=0, grid_mm=.5, edge_clearance_mm=.5, apply=True, mend=False, effort=50, seeds=1,
             pins=None, heads=(), **how) -> dict:
    """arrange_board's work. pins: {ref: "U2.5"}, what a part is there for, kept with it; heads: the parts the placer's judgement is to speak of
    (judgement.py); how: as asked()."""
    b, snap, pb = asked(board_path, conditions, sides, keep, grid_mm, edge_clearance_mm, pins, **how)
    here = {d["ref"]: (d["x"], d["y"], round(d.get("rot", 0) / 90) % 4, int(d.get("side") == "bottom")) for d in snap["footprints"]} if mend else None
    got, tried = side_by_side(pb, range(seed, seed + max(seeds, 1)), here, effort)
    if apply:
        by = {f.GetReference(): f for f in b.GetFootprints()}
        still = {i.name for i in pb.bodies if i.at}
        for ref, (x, y, turn, side) in got["at"].items():
            if ref in still:
                continue
            f = by[ref]
            if f.IsFlipped() != bool(side):
                flip(f)
            f.SetPosition(pcbnew.VECTOR2I(iu(x), iu(y)))
            f.SetOrientationDegrees(90 * turn)
        for ref, pin in (pins or {}).items():       # later judgements and layouts go by it too
            by[ref].SetField(NEAR, pin or "")
            by[ref].GetField(NEAR).SetVisible(False)
        save(b, board_path)
    bd = board_conditions.Board(snap)
    rows = {}
    alike = {"same_name_left_alone": bd.alike} if bd.alike else {}
    for r, v in got["values"]:          # one condition may stand for several rules: to the nearest of the edges
        if v is not None:
            rows[id(r.tag)] = min(rows.get(id(r.tag)), r.tag.row(bd, v), key=lambda x: x["margin"] if x else math.inf)
    rows = list(rows.values())
    missed = [r for r in rows if not r["ok"] and r["hard"]]
    return {"ok": not got["left"] and not missed, "unplaced": got["left"], "missed": missed, "conditions": rows, "at": got["at"], "wire_mm": got["wire"], "crossings": got["crossings"], "seed": got["seed"], **alike,
            **({"judgement": judgement.of(Layout(pb, [got["at"].get(i.name) for i in pb.bodies]), heads)} if heads else {}), **({"seeds": tried} if tried else {})}


def asked(board_path, conditions=None, sides="top", keep=None, grid_mm=.5, edge_clearance_mm=.5, pins=None, shape=None, together=(), figures=None) -> tuple:
    """(the board, its snapshot, the problem as arrange() takes it), or ValueError saying what of it can't be. shape(problem): the last word on
    how its bodies may stand; together: groups of parts to be drawn to each other; figures: the formulas' inputs that aren't at their defaults."""
    if sides not in ("top", "small", "both"):
        raise ValueError(f"sides must be 'top', 'small' or 'both', got {sides!r}")
    from .layout import _tech, snapshot
    b = load(board_path)
    snap = snapshot(b, board_path)
    if not snap["outline"]:
        raise ValueError("No board outline. Call set_board_outline first.")
    snap["tech"], snap["facts"] = _tech(b, board_path), bounds.facts_of(board_path)
    snap["footprints"] = [{**d, "near": pins[d["ref"]]} if d["ref"] in (pins or {}) else d for d in snap["footprints"]]
    pb = board_conditions.problem(snap, [*C.of_project(board_path), *C.read(conditions or [])], both={"top": False, "both": True}.get(sides, sides), edge=edge_clearance_mm, step=grid_mm, figures=figures, together=together, keep=keep or ())
    if shape:
        shape(pb)
    if full := board_conditions.too_much(pb):
        raise ValueError("More area is asked for than there is: " + "; ".join(full))
    return b, snap, pb


@mcp.tool()
def layout_conditions(board_path: str, set_to: list | None = None) -> dict:
    """The conditions saved with a project for arrange_board, beside those it works out itself. set_to replaces the list; each entry is
    checked, and one that is wrong is refused with its field and what that wants. Answers the list and every quantity with its unit."""
    f = Path(board_path).parent / C.FILE
    if set_to is not None:
        write_text(f, json.dumps(C.write(C.read(set_to)), indent=1))
    return {"file": str(f), **C.write(C.of_project(board_path)), "quantities": {k: {"unit": q.unit, "of": list(q.ends), "held_by": "layout" if q.on != "router" else "router"} for k, q in C.QUANTITIES.items()}}
