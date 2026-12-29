"""Whether a layout keeps all its limits; and when it doesn't, which it misses, for which parts, by how much, what that means
and what would make room.

The least gaps and the farthest distances of bounds.py are limits, not wishes. On the way the search may pass through a layout that
misses one, and what comes out may still miss one, where the board leaves no way to keep them all: then it is the closest that was
found, and the answer's ok is false. A layout with ok true keeps every one of them and has every part placed.

Before that the placer looks for a way round: it moves, turns and swaps parts, moves whole groups, uses the other side where
it may, and starts again with the biggest parts first. Closest means the fewest mm missed, all together; the
assembler's gap and the one for the volts count GAP_FIRST times (spacing.py), as a board that breaks those can't be built. Courtyards
never overlap, and what the caller fixed (locked parts, regions, keep-outs, sides) stays. Two locked parts are the caller's own: what
stands between them is not looked at."""
from __future__ import annotations

import math

from . import bounds as B
from . import place_limits as L
from . import spacing as SP

# the rules that a limit's number comes from: changing one moves a limit
LIMIT_RULES = {"decap_max_mm", "crystal_max_mm", "xtal_cap_max_mm", "noise_clearance_mm", "stage_ratio", "crowd_ratio", "sw_ratio", "loop_ratio", "sense_max_mm",
               "related_max_mm", "reservoir_uf", "reservoir_max_mm", "heat_gap_mm", "part_gaps", "min_gap_mm", "bounds", "without", *B.INPUTS}
SPARE = 1.25            # a board of the size named has this much more than the least the sums ask for


def _means(lim: dict, off: float, reached: float, rules: dict, tech: dict, facts: dict) -> str:
    """What the mm past a limit come to, by the limit's own formula."""
    nh, pf = B.per_mm(tech["track"], tech)
    bound = L.BOUND_OF[lim["rule"]]
    if lim["rule"] in ("decap", "bulk capacitor"):
        return f"{off * nh:.1f} nH more in its loop: {off * nh * rules['pin_step_ma'] / 1e3 / rules['pin_edge_ns'] * 1e3:.0f} mV more dip for " \
               f"a step of {rules['pin_step_ma']:g} mA in {rules['pin_edge_ns']:g} ns"
    if bound == "inductance":
        return f"about {off * nh:.1f} nH more"
    if bound == "stray":
        return f"{reached * pf / 2:.2f} pF on the crystal's load"
    b = lim.get("bound") or {}
    if bound in ("drop", "sense") and b.get("formula_mm"):
        full = b["inputs"].get("drop_mv") or rules["sense_mv"]
        return f"{full * reached / b['formula_mm']:.0f} mV {'lost on the way' if bound == 'drop' else 'may be picked up'}"
    return ""


def _gap_means(name: str, room: SP.Room, a, b, g: float) -> str:
    """What two parts that stand g apart miss, by the unit that asks for more."""
    tech = room.tech
    if name == "copper":
        n = max(0, int((g - tech["clearance"]) / (tech["track"] + tech["clearance"]) + 1e-6))
        return f"{n or 'no'} track{'' if n == 1 else 's'} between them, and no via"
    if name == "heat":
        return room.heats(a, b, g)
    return {"factory": f"{room.rules['part_gaps']} asks for more to place them by machine", "voltage": "less than IPC-2221 asks for the volts between them",
            "coils": "they couple more than coil_coupling", "min_gap_mm": "less than the rule asks"}.get(name, "")


def missed(lims: list[dict], room: SP.Room, rules: dict, tech: dict, facts: dict) -> list[dict]:
    """[{bound, what, parts, wanted_mm, reached_mm, means}] of every limit that is missed, the worst of each bound first.
    lims: those between pads and pins that are missed, as principles_report names them."""
    out = []

    def add(bound, what, parts, wanted, reached, means):
        out.append({"bound": bound, "what": what, "parts": sorted(parts), "wanted_mm": round(wanted, 2), "reached_mm": round(reached, 2), "means": means})
    for lim in lims:
        reached = lim["limit_mm"] + (-1 if lim["kind"] == "at least" else 1) * lim["off_by_mm"]
        add(L.BOUND_OF[lim["rule"]], lim["rule"], lim["parts"], lim["limit_mm"], reached, _means(lim, lim["off_by_mm"], reached, rules, tech, facts))
    for g, a, b, _, asks in room.gaps():
        for name, mm in {**asks, "min_gap_mm": rules["min_gap_mm"] if a.side == b.side else 0.0}.items():
            if g < mm - 0.005:
                add(name, "gap", (a.ref, b.ref), mm, g, _gap_means(name, room, a, b, g))
    for p, g, need in room.bending():
        add("bending", "to an edge or a screw", [p.ref], need, g, f"{rules['edge_strain_ue'] * math.exp(-max(g, 0) / tech['thick']):.0f} microstrain; "
            f"its bend test is {B.BEND_TEST * tech['thick'] * 1e6:.0f}")
    return sorted(out, key=lambda d: (d["bound"], -abs(d["wanted_mm"] - d["reached_mm"]), d["parts"]))


def would_help(room: SP.Room, unplaced: list[str], outline: dict, area: float, two: bool, fill_most: float) -> dict:
    """For a layout that misses limits or leaves parts out: {unplaced, needs_mm2, has_mm2, ways}."""
    x0, y0, x1, y1 = outline["bbox"]
    need = room.least_area() / fill_most * SPARE
    ways = []
    if need > area:
        k = math.sqrt(need / area)
        ways.append(f"a board of about {math.ceil((x1 - x0) * k)} x {math.ceil((y1 - y0) * k)} mm")
    else:
        ways.append("more effort or another seed: the parts take less room than the board has")
    if not two:
        ways.append("sides='both'")
    ways += ["smaller packages, or fewer parts locked, kept or held in regions", "a limit's own inputs, where its number is one of our defaults (bounds: assumed)"]
    return {"unplaced": unplaced, "needs_mm2": round(need), "has_mm2": round(area), "ways": ways}
