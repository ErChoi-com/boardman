"""The whole layout as a caller meets it: the rules in words (placement_guide), every part placed by them (place_board), and what is wrong with
a layout as it stands (placement_trouble). All three go by one list of conditions, the one that arrange_board places to."""
from __future__ import annotations

from . import arrange_choices as CH
from . import board_conditions, bounds
from . import placer as P
from ..app import load, mcp
from .layout import _tech, project_rules, snapshot

SHOWN = 8               # limits missed that the answer spells out; the rest are counted


def _standing(b, board_path: str, rules: dict, constraints: dict | None = None) -> tuple[dict, dict]:
    """(the board as the placer sees it, what principles_report says of it as it stands: here for where tracks fill it). constraints: those it was laid out with; what
    they keep free is no room to share out, so the gaps asked are smaller."""
    from . import place_anneal as PA
    snap = snapshot(b, board_path)
    if not snap["outline"]:
        raise ValueError("No board outline. Call set_board_outline (or fit_board_outline) first.")
    snap["tech"], snap["facts"] = _tech(b, board_path), bounds.facts_of(board_path) if rules["bounds"] == "formula" else {}
    two = any(d.get("side") == "bottom" for d in snap["footprints"])
    stay = {d["ref"] for d in snap["footprints"] if d.get("locked")}
    cons = PA.validate(constraints, {d["ref"] for d in snap["footprints"]}, snap["outline"]["bbox"])
    if cons["room"]:
        snap["facts"] = {**snap["facts"], "room": cons["room"]}
    free = [{"bbox": k, "kind": "keepout"} for k in cons["keepouts"]]
    return snap, PA.principles_report(snap, [], rules, two, cons["hot"], free, stay=stay, apart=cons["apart"])


@mcp.tool()
def placement_guide(board_path: str | None = None) -> dict:
    """Read this once, with the board, before you lay it out: the placement rules in short words. What finish_board and auto_place do by themselves, which few big choices are worth
    making (which chip goes where, which plug to which edge, what stays apart), how to go round by round, and every limit it
    keeps (heat, volts, loop inductance, supply capacitors, crystals, bending, the assembler's gaps, vias under ball-grid chips ...) with what
    it asks, why, and what to do when it is missed. With a board: also what each limit comes to there, its size and layers, and its
    chips, plugs and groups, with the nets between them."""
    from . import placement_guide as G
    if board_path is None:
        return {"guide": G.STEER, "limits": [{"limit": k, "asks": a, "why": w, "if_missed": f} for k, (a, w, f) in G.LIMITS.items()]}
    b = load(board_path)
    rules = P.validate_rules(project_rules(board_path))
    snap, rep = _standing(b, board_path, rules)
    held = [{"bound": c.limit, "at_most_mm": c.upper, "at_least_mm": c.lower} for c in board_conditions.of_board(board_conditions.Board(snap, rules))]
    return {"guide": G.STEER, "limits": G.for_board(rules, held), "board": G.board(snap, rules)}


@mcp.tool()
def place_board(board_path: str, constraints: dict | None = None, refs: list[str] | None = None, keep: list[str] | None = None, sides: str = "top",
                rules: dict | None = None, mend: bool = False, seed: int = 0, seeds: int = 4, apply: bool = True) -> dict:
    """Place every part that isn't locked inside the outline, by its circuit: plugs at the edge with their openings outwards, capacitors at the
    pins they serve, a crystal and a converter's parts close, warm parts away from what heat harms, chips where their lines are short, and room for
    tracks between. finish_board does this and routes it too; use this for the placing alone.
    refs: only these (the others stay put); keep: these stay. Holes and locked parts always do. sides="small": resistors, beads and ceramic capacitors may go below; "both": chips too.
    seeds: so many layouts from `seed` on are made side by side, and the best stays; the same call gives the same layout. mend: work on the
    layout as it stands. apply=False only says how it would come out.
    constraints, all optional: the big choices (placement_guide says when each is worth making); mm in board coordinates:
      regions {ref: "left" | "right" | "top" | "bottom" | "center" | "top left" ... or [x0,y0,x1,y1]}  the part of the board it stays in
      edge {ref: "left"|"right"|"top"|"bottom"}  the board edge a plug or header goes to
      rotation {ref: 0|90|180|270}  the angle it stands at, as KiCad shows it
      side {ref: "top"|"bottom"}  its side (with sides="small" or "both")
      at_pin {ref: "U2.5"}  the pin a capacitor or resistor is there for, where the drawing doesn't say it; kept with the part until null
      together [[refs],...], apart [{"refs": [a, b], "min_mm": d}], hot [refs] with hot_spacing_mm (5)
      room {ref: mm}  kept clear round a part whose lines find no way out: `trouble.room` of finish_board and check(layout) has the figures
      keepouts [[x0,y0,x1,y1],...]  no part there; rule areas on the board count always
    rules: the formulas' inputs by name (get them with set(layout_rules)); every limit loosened shows in the answer.
    What is wrong or can't be is refused, and the board stays as it was. ok: every part has a place and every limit is kept. judgement: what the placer
    finds weak in its own layout, wants_room, lines_cross and far_apart; other_layouts: where its other seeds put the big parts, and what that cost."""
    r = CH.placed(board_path, constraints, rules, keep, refs, sides, seed, seeds, mend, apply)
    out = {"ok": r["ok"], "placed": r["placed"], "unplaced": r["unplaced"], "stands": r["stands"], "wires_mm": r["wire_mm"], "crossings": r["crossings"], "seed": r["seed"]}
    if apply:
        told = CH.judged(board_path, constraints, rules)
        missed = told["limits_missed"]
        out |= {"ok": not r["unplaced"] and not missed, "limits_missed": missed[:SHOWN], "not_shown": max(0, len(missed) - SHOWN),
                "judgement": told["judgement"], "other_layouts": r["others"],
                "next": "route(board=...) or finish_board(place=false) routes it; render(board=...) shows it", **CH.loosened(board_path, constraints, rules)}
    else:
        out |= {"applied": False, "limits_missed": [{k: m[k] for k in ("quantity", "of", "upper", "lower", "value") if k in m} for m in r["missed"][:SHOWN]],
                "judgement": r["judgement"], "other_layouts": r["others"]}
    if r["unplaced"]:
        out |= {"no_place": CH.no_place(board_path, r["unplaced"], constraints, rules, keep, sides)}
    return {k: v for k, v in out.items() if k in ("ok", "seed", "crossings") or v not in (None, [], 0, {})}


@mcp.tool()
def placement_trouble(board_path: str, constraints: dict | None = None, rules: dict | None = None) -> dict:
    """What is wrong with the placement as it stands, routed or not, in a form to act on: every connection KiCad's own check finds
    open (which pads, where, what stands closest round the tighter end, how many mm are missing there for a via), every placement limit
    that is missed (what it is for, the mm wanted and reached, what stands between), the areas where more track is wanted than fits, and
    `room`: {part: mm} to pass to auto_place as constraints.room, with rules={"start": "here"} to mend the layout rather than make a
    new one. On a board that isn't routed yet the open connections say nothing and are left out. constraints, rules: those the board was laid out with."""
    from . import trouble
    from .pcb_more import _drc_json
    b = load(board_path)
    told = CH.judged(board_path, constraints, rules)
    missed = told["limits_missed"]
    rules = P.validate_rules({**project_rules(board_path), **{k: v for k, v in (rules or {}).items() if k != "start"}})
    snap, rep = _standing(b, board_path, rules, constraints)
    routed = any(t.GetClass() != "PCB_VIA" for t in b.GetTracks())
    opens = _drc_json(board_path).get("unconnected_items", []) if routed else []
    parts = [P.Part(d) for d in snap["footprints"]]
    for p in parts:
        p.placed = True
    P.classify(parts, [], rules)
    return {"routed": routed, **trouble.report(parts, opens, missed, rep["track_room"], snap["tech"], rules), "judgement": told["judgement"]}
