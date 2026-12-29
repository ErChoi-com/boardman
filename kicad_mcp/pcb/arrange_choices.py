"""The big choices of whoever steers a layout (choices.py) for the placer that takes a list of conditions (arrange_board): what a region, a
side, room, a distance or a warm part comes to in numbers, and what only says how a part may stand. One list, one form: conditions.py's."""
from __future__ import annotations

from . import place_anneal as PA
from .choices import pins

AT_PIN_MM = 3.0         # as near as the placer asks a capacitor to its pin where no formula has a figure (place_rules: decap_max_mm)


def as_conditions(constraints: dict, footprints: list[dict], outline: list) -> list[dict]:
    """The big choices as entries of the project's list of conditions (conditions.py), as `from: "agent"`: what a region, a side, a keep-out,
    a distance or a warm part comes to in numbers. What that list has no quantity for is in narrow()."""
    refs = {d["ref"] for d in footprints}
    cons = PA.validate(constraints, refs, outline)
    out = [{"quantity": "area", "of": ["*"], "outside": list(k), "why": "kept free"} for k in cons["keepouts"]]
    for ref in sorted({*cons["regions"], *cons["side"]}):
        out.append({"quantity": "area", "of": [ref], "inside": list(cons["regions"].get(ref, outline)), "side": cons["side"].get(ref),
                    "why": "the part of the board it was given" if ref in cons["regions"] else "the side it was given"})
    out += [{"quantity": "gap", "of": [a, b], "lower": mm, "hard": False, "why": "kept apart"} for a, b, mm in cons["apart"]]
    out += [{"quantity": "gap", "of": [ref, "*"], "lower": mm, "hard": False, "why": "room for its tracks"} for ref, mm in sorted(cons["room"].items())]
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


def placed(board_path: str, constraints: dict | None = None, sides: str = "top", refs: list[str] | None = None, keep: list[str] | None = None, seed: int = 0,
           mend: bool = False) -> dict:
    """arrange_board, steered by the big choices. refs: the parts to place (None: all that aren't locked); keep: parts that stay; mend: from the layout as it stands."""
    from ..app import load
    from .arrange_board import arranged
    from .layout import snapshot
    snap = snapshot(load(board_path), board_path)
    every, box = {d["ref"] for d in snap["footprints"]}, snap["outline"]["bbox"]
    said = PA.validate(constraints, every, box)
    stay = {*(keep or ()), *(every - set(refs) if refs is not None else ())}
    return arranged(board_path, as_conditions(constraints or {}, snap["footprints"], box), sides, sorted(stay), seed, mend=mend,
                    shape=lambda pb: narrow(pb, said), together=said["together"])
