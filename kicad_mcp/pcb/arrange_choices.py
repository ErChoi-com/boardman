"""The big choices of whoever steers a layout (choices.py) for the placer that takes a list of conditions (arrange_board), and the same list
as the judge of any layout.

    as_conditions   what a region, a side, room, a distance or a warm part comes to in numbers: entries of the one list, in conditions.py's form
    narrow          what only says how a part may stand: its angle, the edge a plug goes to
    placed          a board placed so
    limits_missed   which conditions a board misses as it stands, whoever placed it, in the form that trouble.py and its readers use"""
from __future__ import annotations

import math

import numpy as np

from . import board_conditions, bounds, conditions as C, judgement, place_anneal as PA
from .arrange.data import box_at, gap
from .arrange.layout import Layout
from .choices import TOUCH, pins
from .kept import LIMIT_RULES
from .place_rules import RULES, validate_rules

WORD_ROOM = 1.5         # a region in words is at least this many times as wide and high as the part is long
HEAD_PINS = 4           # a part with so many pins is named in an answer: the chips and plugs, not what belongs to them
ASKED = "asked"         # the name of a limit that somebody gave, not one of the board's own


def as_conditions(constraints: dict, footprints: list[dict], outline: list) -> list[dict]:
    """The big choices as entries of the project's list of conditions (conditions.py), as `from: "agent"`. What that list has no quantity
    for is in narrow()."""
    refs = {d["ref"] for d in footprints}
    cons = PA.validate(constraints, refs, outline)
    out = [{"quantity": "area", "of": ["*"], "outside": list(k), "why": "kept free"} for k in cons["keepouts"]]
    regions = _roomy(constraints, cons["regions"], footprints, outline)
    for ref in sorted({*regions, *cons["side"]}):
        out.append({"quantity": "area", "of": [ref], "inside": list(regions.get(ref, outline)), "side": cons["side"].get(ref),
                    "why": "the part of the board it was given" if ref in regions else "the side it was given"})
    out += [{"quantity": "gap", "of": [a, b], "lower": mm, "hard": False, "why": "kept apart"} for a, b, mm in cons["apart"]]
    out += [{"quantity": "gap", "of": [ref, "*"], "lower": mm, "hard": False, "why": "room for its tracks"} for ref, mm in sorted(cons["room"].items())]
    hot = cons["hot"]
    out += [{"quantity": "gap", "of": [a, b], "lower": cons["hot_spacing"], "hard": False, "why": "both get warm"} for i, a in enumerate(hot) for b in hot[i + 1:]]
    return [{k: v for k, v in {**e, "from": "agent"}.items() if v is not None} for e in out]


def _roomy(constraints, regions: dict, footprints, outline) -> dict:
    """The regions, those given in words ("center") let out to WORD_ROOM times the part where they are smaller: the words say about where, and
    the middle of a small board is narrower than its main chip. A region given in mm stands as it is."""
    long = {d["ref"]: max(d["lbbox"][2] - d["lbbox"][0], d["lbbox"][3] - d["lbbox"][1]) for d in footprints if d.get("lbbox")}
    out = {}
    for ref, box in regions.items():
        if isinstance(((constraints or {}).get("regions") or {}).get(ref), str) and ref in long:
            more = [max(0.0, WORD_ROOM * long[ref] - (box[k + 2] - box[k])) / 2 for k in (0, 1)]
            box = [max(outline[0], box[0] - more[0]), max(outline[1], box[1] - more[1]), min(outline[2], box[2] + more[0]), min(outline[3], box[3] + more[1])]
        out[ref] = box
    return out


def narrow(problem, constraints: dict, whole: list, step: float = 90.0) -> None:
    """The choices that say how a part may stand, not where: an angle, and the edge a plug goes to. Fewer turns and fewer lines for its body.
    whole: the board's outline."""
    axis = {"left": (0, 0), "right": (0, 2), "top": (1, 0), "bottom": (1, 2)}       # which way out, and which corner of a box is out there
    middle = [(problem.box[k] + problem.box[k + 2]) / 2 for k in (0, 1)]
    for b in problem.bodies:
        if b.at is not None:
            continue

        def bodily(on, far):
            """Lines for a part that shows no opening, a button or a header: its body at that edge, whichever way it may stand."""
            return tuple((on, round(problem.box[on + far] - box_at(b.box, t)[on + far], 4), t) for t in b.turns)
        out = lambda w: 2 * (w[1] > middle[w[0]])  # noqa: E731
        if (deg := (constraints.get("rotation") or {}).get(b.name)) is not None:
            b.turns = (int(deg % 360 // step),)
            b.lines = tuple(w for w in b.lines if w[2] in b.turns) or tuple(dict.fromkeys(v for w in b.lines for v in bodily(w[0], out(w))))
        if (edge := (constraints.get("edge") or {}).get(b.name)) is not None:
            on, far = axis[edge]
            if b.inside and abs(b.inside[on + far] - whole[on + far]) > TOUCH:
                raise ValueError(f"{b.name}: its region {[round(v, 2) for v in b.inside]} doesn't reach the {edge} edge that it is to stand on")
            b.lines = tuple(w for w in b.lines if w[0] == on and out(w) == far) or bodily(on, far)


def _figures(board_path: str, rules: dict | None) -> dict:
    """The rules that aren't at their defaults: the project's, then those given."""
    from .layout import project_rules
    given = {**project_rules(board_path), **{k: v for k, v in (rules or {}).items() if k != "start"}}
    full = validate_rules(given)
    return {k: full[k] for k in given if full[k] != RULES[k][0]}


def read(board_path: str, constraints: dict | None = None, rules: dict | None = None, keep: list[str] | None = None, refs: list[str] | None = None,
         sides: str = "top") -> tuple[dict, set, dict]:
    """(the board's snapshot, the parts that stay, arranged()'s arguments) of the big choices, or KeyError / ValueError saying what is wrong
    with them on this board. refs: the parts to place (None: all that aren't locked); keep: parts that stay."""
    from ..app import load
    from .arrange_board import asked
    from .layout import snapshot
    snap = snapshot(load(board_path), board_path)
    if not snap["outline"]:
        raise ValueError("No board outline. Call set_board_outline (or fit_board_outline) first.")
    every, box = {d["ref"] for d in snap["footprints"]}, snap["outline"]["bbox"]
    if wrong := sorted({*(refs or ()), *(keep or ())} - every):
        raise KeyError(f"no footprint {', '.join(wrong)} on the board")
    said = PA.validate(constraints, every, box)
    stay = {*(keep or ()), *(every - set(refs) if refs is not None else ())}
    how = {"conditions": as_conditions(constraints or {}, snap["footprints"], box), "sides": sides, "keep": sorted(stay), "shape": lambda pb: narrow(pb, said, box),
           "together": said["together"], "pins": pins((constraints or {}).get("at_pin") or {}, snap["footprints"]), "figures": _figures(board_path, rules)}
    asked(board_path, **how)
    return snap, stay, how


def placed(board_path: str, constraints: dict | None = None, rules: dict | None = None, keep: list[str] | None = None, refs: list[str] | None = None,
           sides: str = "top", seed: int = 0, seeds: int = 1, mend: bool = False, apply: bool = True) -> dict:
    """arrange_board, steered by the big choices. mend: from the layout as it stands."""
    from .arrange_board import arranged
    snap, stay, how = read(board_path, constraints, rules, keep, refs, sides)
    r = arranged(board_path, seed=seed, seeds=seeds, mend=mend or (rules or {}).get("start") == "here", apply=apply, heads=_heads(snap["footprints"]), **how)
    moved = {d["ref"]: d for d in snap["footprints"] if d["ref"] in r["at"] and d["ref"] not in stay and not d.get("locked")}
    heads = _heads(moved.values())
    where = lambda at: {ref: [at[ref][0], at[ref][1], 90 * at[ref][2], "bottom" if at[ref][3] else "top"] for ref in heads if ref in at}  # noqa: E731
    others = [{"seed": t["seed"], "wires_mm": t["wire"], "crossings": t["crossings"], "limits_missed": t["off"], **({"unplaced": t["left"]} if t["left"] else {}), "stands": where(t["at"])}
              for t in r.get("seeds") or () if t["seed"] != r["seed"]]
    return {**{k: v for k, v in r.items() if k != "seeds"}, "placed": len(moved), "stands": where(r["at"]), "others": others}


def no_place(board_path: str, refs: list[str], constraints: dict | None = None, rules: dict | None = None, keep: list[str] | None = None, sides: str = "top") -> list[str]:
    """Why these parts found no place, a sentence each: what of the board they may stand on, and which locked parts and kept-free areas shut it;
    or that there is room beside those, and the other parts took it."""
    from .arrange_board import asked
    how = read(board_path, constraints, rules, keep, None, sides)[2]
    pb = asked(board_path, **how)[2]
    lay, out = Layout(pb), []
    name = {b.name: k for k, b in enumerate(pb.bodies)}
    stand = [k for k, a in enumerate(lay.at) if a]
    for ref in refs:
        i = name[ref]
        b, w, h = pb.bodies[i], *(pb.bodies[i].box[k + 2] - pb.bodies[i].box[k] for k in (0, 1))
        where = f"in its region {[round(v, 1) for v in b.inside]}" if b.inside else "on the board"
        size = f"{ref} ({w:.1f} x {h:.1f} mm with its courtyard)"
        if lay._free(i, stand):
            out.append(f"{size} would find a place {where} beside the locked parts, but the others took it: a wider region, sides='both' or a larger board")
            continue
        area = b.inside or pb.box
        shut = [pb.bodies[k].name for k in stand if not pb.bodies[k].name.startswith("\0") and any(s in b.sides or b.back for s in lay.boxes(k, lay.at[k])) and gap(lay.around[k], area) <= 0]
        alone = [r for r in shut if lay._free(i, [k for k in stand if k != name[r]])]
        why = f"any one of {', '.join(alone)} out of the way would make room" if alone else f"{', '.join(shut) or 'the board itself'} leave{'s' if len(shut) < 2 else ''} no space as large as that"
        if b.inside and all(min(b.inside[2] - b.inside[0], b.inside[3] - b.inside[1]) < v for v in (w, h)):
            why = "the region is smaller than the part"
        if b.inside:            # the nearest place outside the region it was given
            mid, b.inside = [(area[k] + area[k + 2]) / 2 for k in (0, 1)], None
            free = [(math.dist((x, y), mid), x, y) for _, _, xs, ys, ok in lay._free(i, stand) for m, n in np.argwhere(ok) for x, y in ((float(xs[n]), float(ys[m])),)]
            why += f"; the nearest place for it is round [{min(free)[1]:g}, {min(free)[2]:g}]" if free else "; nor anywhere else on that side"
        side = {(0,): "the top", (1,): "the bottom"}.get(tuple(b.sides), "either side")
        out.append(f"{size} has no place {where} on {side} even with all the others away: {why}")
    return out


def limits_missed(board_path: str, constraints: dict | None = None, rules: dict | None = None) -> list[dict]:
    """[{bound, what, parts, wanted_mm, reached_mm, means}] of every hard condition that the board misses as it stands, and of every gap that is
    smaller than the assembler or the volts between two parts ask for. bound: the limit's name in placement_guide. What only locked parts
    miss is their owner's."""
    return judged(board_path, constraints, rules)["limits_missed"]


def judged(board_path: str, constraints: dict | None = None, rules: dict | None = None) -> dict:
    """{limits_missed, judgement} of the board as it stands: limits_missed(), and what the placer finds weak in it (judgement.py)."""
    from ..app import load
    from .layout import _tech, snapshot
    b = load(board_path)
    snap = snapshot(b, board_path)
    if not snap["outline"]:
        raise ValueError("No board outline. Call set_board_outline (or fit_board_outline) first.")
    lay, missed = _missed(snap, _tech(b, board_path), bounds.facts_of(board_path), C.of_project(board_path), constraints or {}, _figures(board_path, rules))
    return {"limits_missed": missed, "judgement": judgement.of(lay, _heads(snap["footprints"]))}


def _heads(footprints: list[dict]) -> list[str]:
    return [d["ref"] for d in footprints if len({p.get("num") for p in d["pad_list"]}) >= HEAD_PINS]


def _missed(snap, tech, facts, project, constraints, figures) -> tuple[Layout, list[dict]]:
    named = constraints.get("at_pin") or {}
    fps = [{**d, "near": named[d["ref"]]} if d["ref"] in named else d for d in snap["footprints"]]
    snap = {**snap, "tech": tech, "facts": facts, "footprints": fps}
    own, both = {d["ref"] for d in fps if d.get("locked")}, any(d.get("side") == "bottom" for d in fps)
    asked = [c for c in C.read(as_conditions(constraints, fps, snap["outline"]["bbox"])) if c.quantity != "area"]
    pb = board_conditions.problem(snap, [*(c for c in project if c.quantity != "area"), *asked], both=both, figures=figures, keep=[d["ref"] for d in fps])
    lay, out, bd = Layout(pb), [], board_conditions.Board(snap)
    rim, skin = bd.rim, {i.ref: i.skin for i in bd.items}        # skin: from the courtyard in to the part itself
    _alike(lay, {d["ref"]: (d.get("value"), d.get("footprint"), *sorted({p.get("net") or "" for p in d["pad_list"]})) for d in fps})
    for k, (a, i, b, _, rule) in enumerate(lay.rules):
        c, v = rule.tag.first, lay.value(k)
        off = rim if c.quantity == "to edge" else 0.0           # the edge the search sees stands that far outside the board
        parted = lay.apart[k] * (lay.on[a] != lay.on[b])
        if rule.hard and v is not None and lay.missed(k) > .01 and not {pb.bodies[a].name, pb.bodies[b].name} <= own:
            out.append({"bound": c.limit or ASKED, "what": " to ".join([f"{pb.bodies[a].name}.{c.of[0].partition('.')[2]}", c.of[1]] if i is not None and "." in c.of[0] else c.of), "parts": sorted(n for n in {pb.bodies[a].name, pb.bodies[b].name} if n[0] != "\0"),
                        "wanted_mm": round((rule.lower if v < rule.lower else rule.upper) - off, 2), "reached_mm": round(v - off, 2), "means": c.why + "; on the other side of the board, and its tracks may take no via" * bool(parted)})
    for a, one in enumerate(pb.bodies):
        for b, two in enumerate(pb.bodies[:a]):
            if "\0" in one.name + two.name or lay.on[a] != lay.on[b] or pb.need[a, b] <= 0 or {one.name, two.name} <= own:
                continue
            got = float(gap(lay.around[a], lay.around[b]))
            if got < pb.need[a, b] - .01:
                own_mm = skin.get(one.name, 0) + skin.get(two.name, 0)
                out.append({"bound": "factory", "what": "gap", "parts": sorted((one.name, two.name)), "wanted_mm": round(float(pb.need[a, b]) + own_mm, 2), "reached_mm": round(got + own_mm, 2),
                            "means": "nearer than the assembler, or the volts between them, allow"})
    return lay, sorted(out, key=lambda m: (m["bound"], -abs(m["wanted_mm"] - m["reached_mm"]), m["parts"]))


def _alike(lay, kind: dict) -> None:
    """Parts of one value, footprint and pair of nets stand in for each other: which of three equal capacitors serves which of a chip's pins is
    settled by where they stand, not by their names. So two of them change places in their rules as long as less is missed that way."""
    same: dict = {}
    for k, (a, i, b, j, rule) in enumerate(lay.rules):
        if i is not None and j is not None and rule.hard and len(lay.pb.bodies[a].pins) == 2:
            same.setdefault((kind[lay.pb.bodies[a].name], i), []).append(k)
    for ks in same.values():
        better = len(ks) > 1
        while better:
            better = False
            for n, k in enumerate(ks):
                for m in ks[:n]:
                    was, (one, two) = lay.missed(k) + lay.missed(m), (lay.rules[k], lay.rules[m])
                    lay.rules[k], lay.rules[m] = (two[0], *one[1:]), (one[0], *two[1:])
                    if lay.missed(k) + lay.missed(m) < was - 1e-6:
                        better = True
                    else:
                        lay.rules[k], lay.rules[m] = one, two


def loosened(board_path: str, constraints: dict | None = None, rules: dict | None = None) -> dict:
    """{loosened: {...}} when rules that a limit's number comes from aren't at their defaults: each with its default and what is used, and the
    limits that the board misses with the defaults. {} when none is changed."""
    given = _figures(board_path, rules)
    if not (some := [k for k in given if k in LIMIT_RULES]):
        return {}
    now = {(m["bound"], m["what"], *m["parts"]) for m in limits_missed(board_path, constraints, rules)}
    plain = limits_missed(board_path, constraints, {k: RULES[k][0] for k in given})
    return {"loosened": {"rules": [{"rule": k, "default": RULES[k][0], "used": given[k], "means": RULES[k][4]} for k in some],
                         "limits_missed_with_the_defaults": [m for m in plain if (m["bound"], m["what"], *m["parts"]) not in now]}}
