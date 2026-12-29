"""The limits of a layout, one small unit each.

What holds parts together, from a pad to the pin it serves, is an `upper` unit: a function of the board (Board) that yields
Limit rows, each with the row that explains its number. What keeps two parts apart is a `lower` unit: a function of two parts that gives
the least gap in mm. A unit has a name (rule `without` switches it off by it) and says where its number comes from.
Adding a limit is adding a unit here, its formula in bounds.py and its inputs there; the search (placer.py,
place_anneal.py, decaps.py, settle.py), which gets all of them gathered once, knows none of them by name.

A row is (what, a, pad of a, b, pad of b, kind, mm):
    max     pad a to pad b, at most        ring    a = ((ref, pad), ...): once round them, at most
    gap     courtyards, at least           mst     ... the shortest tree over them, at most"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from . import bounds as B
from . import part as P
from . import part_gaps as SP
from .place_rules import RULES

UPPER: dict = {}        # name -> (function, where its number comes from)
LOWER: dict = {}
BOUND_OF: dict = {}     # what a row says it is -> its unit's name


@dataclass
class Board:
    """What a unit may look at."""
    parts: list
    stages: list
    rules: dict
    tech: dict | None = None
    facts: dict = field(default_factory=dict)

    def __post_init__(self):
        self.formula = self.tech is not None and self.rules["bounds"] == "formula"
        self.by = {p.ref: p for p in self.parts}
        self.done: set = set()          # parts a more particular unit has given a limit

    def least(self, p, q) -> float:
        """The gap between p and what it serves that the assembler and the copper between them ask for."""
        return max(SP.table_gap(self.rules["part_gaps"], SP.kind(p.fpid), SP.kind(q.fpid)) or 0.0, self.rules["min_gap_mm"], B.copper_room(via_beside(p, q, self.rules), self.tech))


    def cool(self, p, source) -> float:
        """The gap at which a wet capacitor is no longer warmed too much by that regulator, where the intent gives its loss."""
        got = B.losses(self.facts).get(source.ref) if SP.WET.search(p.fpid) and "heat" not in self.rules["without"] else None
        return max(0.0, B.cooler_than(self.rules["heat_rise_k"], got[0], self.rules, self.tech) - SP.half(source) - SP.half(p)) if got else 0.0


def via_beside(a, b, rules) -> bool:
    """Whether a via has to fit between the two: beside a chip, so that its other pins get out. What belongs at its pin stands in their
    way only where the pins are close together, and not where the caller asks for capacitors nearer than the makers do."""
    chips = [p for p in (a, b) if len(p.pads) >= B.CHIP_PADS]
    return bool(chips) and (not SP.serves(a, b) or rules["decap_max_mm"] >= RULES["decap_max_mm"][0] and any(p.fine_pitch() for p in chips))


def upper(name: str, source: str, *what: str):
    def keep(f):
        UPPER.setdefault(name, []).append((f, source))
        BOUND_OF.update(dict.fromkeys(what, name))
        return f
    return keep


def lower(name: str, source: str, hard: bool = False, through: bool = False):
    """hard: a board that breaks it can't be built, so it counts GAP_FIRST times where not all limits can be kept. through: it
    holds between two parts on opposite sides of the board too."""
    def keep(f):
        LOWER[name] = f, source, hard, through
        return f
    return keep


def _pad(p, pad):
    return next((i for i, pd in enumerate(p.pads) if pd is pad), None)


def _on_net(p, pad):
    return next((i for i, pd in enumerate(p.pads) if pd.get("net") and pd.get("net") == pad.get("net")), None)


def _side(p) -> float:
    return max(p.lbox[2] - p.lbox[0], p.lbox[3] - p.lbox[1])


def _no_nearer(bd, p, pi, q, pad, got) -> dict:
    """got, but never less than the two pads can stand from each other."""
    others = sum(x is not p and x.role == p.role and x.anchor is not None and x.anchor[1] is pad for x in bd.parts)
    near = B._apart(p, p.pads[pi], q, pad, bd.least(p, q), others, B.PART_GRID)
    return got | {"at_most_mm": round(near, 2), "by": "the pads' own size"} if near > got["at_most_mm"] else got


def _stands(p) -> bool:
    """Nothing to keep p to: it is there for no pin, or it and the part that has it are both locked."""
    return not p.anchor or p.fixed and p.anchor[0].fixed


def ohms(v: str) -> float | None:
    """'10k', '4k7', '330', '330R', '1M' -> ohms."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([RkKMm]?)(\d*)", v or "")
    if not m:
        return None
    return float(m[1] + ("." + m[3] if m[3] else "")) * {"r": 1, "k": 1e3, "m": 1e6, "": 1}[m[2].lower()] if m[2] != "m" else float(m[1]) / 1e3


# ----------------------------------------------------------------------------- upper: what stays together
def _farthest(bd, p, pi, q, qi, advice, name, held=0.0):
    """(mm, the row that explains it): by formula, or the makers' figure alone."""
    if not bd.formula or name in bd.rules["without"]:
        return advice, None
    got = B.farthest(p, p.pads[pi], q, q.pads[qi], advice, bd.rules, bd.tech, bd.facts, bd.least(p, q), held)
    return got["at_most_mm"], got


@upper("inductance", "V = L di/dt of the loop to the pin; no more than decap_max_mm / reservoir_max_mm", "decap")
def capacitors(bd):
    small = bd.rules["decap_max_mm"]
    for p in bd.parts:
        if p.role != "decap" or _stands(p):
            continue
        q, pad = p.anchor
        pi, qi, advice, held = _on_net(p, pad), _pad(q, pad), P.decap_limit(p, bd.rules), 0.0
        if pi is None or qi is None:
            continue
        row = _behind(bd, p, q, pad.get("net")) if advice == small and bd.formula else 0.0
        advice += row
        if advice != small:       # the small ones on its rail hold it up meanwhile
            held = sum(P.cap_farads(c.value) or 0 for c in bd.parts if c.role == "decap" and c is not p and c.anchor and c.anchor[0] is q
                       and c.anchor[1].get("net") == pad.get("net") and P.decap_limit(c, bd.rules) == small)
        mm, why = _farthest(bd, p, pi, q, qi, advice, "inductance", held)
        yield ("decap", p.ref, pi, q.ref, qi, "max", mm), why


def _behind(bd, p, q, net) -> float:
    """How much farther p may stand because its rail has more capacitors at chip q than pins: the biggest go behind the others, one
    capacitor and its gap off for each row."""
    row = sorted((c for c in bd.parts if c.role == "decap" and c.anchor and c.anchor[0] is q and c.anchor[1].get("net") == net
                  and P.decap_limit(c, bd.rules) == bd.rules["decap_max_mm"]), key=lambda c: (P.cap_farads(c.value) or 0, c.ref))
    pins = sum(pd.get("net") == net for pd in q.pads)
    k = next(i for i, c in enumerate(row) if c is p) // pins
    front = max((min(c.solid[2] - c.solid[0], c.solid[3] - c.solid[1]) for c in row), default=0.0)
    return k * (front + B.copper_room(False, bd.tech))


@upper("stray", "pF of track a crystal's load can take; no more than crystal_max_mm / xtal_cap_max_mm", "crystal", "crystal load cap")
def crystals(bd):
    for p in bd.parts:
        if p.role not in ("crystal", "xtal_cap") or _stands(p):
            continue
        q, pad = p.anchor
        if p.role == "xtal_cap":
            pi, qi = _on_net(p, pad), _pad(q, pad)
            if pi is not None and qi is not None:
                mm, why = _farthest(bd, p, pi, q, qi, bd.rules["xtal_cap_max_mm"], "stray")
                yield ("crystal load cap", p.ref, pi, q.ref, qi, "max", mm), why
            continue
        for i, pd in enumerate(p.pads):         # each oscillator pad, not just the one it is anchored by
            net = pd.get("net")
            pin = next((j for j, qd in enumerate(q.pads) if qd.get("net") == net), None) if net and not P.is_ground(net) else None
            if pin is not None:
                mm, why = _farthest(bd, p, i, q, pin, bd.rules["crystal_max_mm"], "stray")
                yield ("crystal", p.ref, i, q.ref, pin, "max", mm), why


@upper("inductance", "a regulator's parts at its pins: stage_ratio x the part's larger side", "power stage", "bulk capacitor", "bootstrap cap")
def power_stage(bd):
    boots = [b for st in bd.stages for b in st["boot"]]
    ring = {id(x) for st in bd.stages for x, _ in st["ring"]}
    for p in bd.parts:
        if p.role != "stage" or _stands(p):
            continue
        q, pad = p.anchor
        pi, qi = _on_net(p, pad), _pad(q, pad)
        if pi is None or qi is None:
            continue
        name, mm = "power stage", round(bd.rules["stage_ratio"] * _side(p), 3)
        if bd.formula and SP.WET.search(p.fpid) and id(p) not in ring:
            name, mm = "bulk capacitor", max(mm, bd.rules["reservoir_max_mm"])     # a ceramic closes the hot loop: heat may move it
        if (p, pad) in boots:
            name, mm = "bootstrap cap", max(mm, bd.rules["decap_max_mm"])
        if bd.formula:          # never nearer than its pads and, for what heat ages, the regulator's warmth let it
            mm = max(mm, round(B._apart(p, p.pads[pi], q, pad, max(bd.least(p, q), bd.cool(p, q)), grid=B.PART_GRID), 2))
        yield (name, p.ref, pi, q.ref, qi, "max", mm), None


@upper("inductance", "the spike V = L di/dt of the hot loop; no more than loop_ratio x its parts' sizes", "hot loop")
def hot_loops(bd):
    for st in bd.stages:
        ring = tuple((q.ref, _pad(q, pd)) for q, pd in st["ring"])
        if any(i is None for _, i in ring) or all(q.fixed for q, _ in st["ring"]):
            continue
        size = _side(st["ring"][0][0]) + math.dist((st["vin_pad"]["lx"], st["vin_pad"]["ly"]), (st["sw_pad"]["lx"], st["sw_pad"]["ly"]))
        size += _side(st["diode"][0]) if st["diode"] else 0.0
        mm, why = round(bd.rules["loop_ratio"] * size, 3), None
        if bd.formula and "inductance" not in bd.rules["without"]:
            widest = min(min(pd.get("w", 1), pd.get("h", 1)) for _, pd in st["ring"])
            why = B.hot_loop(st["regulator"].ref, mm, max(widest, bd.tech["track"]), bd.rules, bd.tech, bd.facts)
            mm = why["at_most_mm"]
        yield ("hot loop", ring, None, None, None, "ring", mm), why


def _closest(bd, pads) -> float:
    """The shortest tree over those pads if every two of them could stand at their least distance at once."""
    far = lambda a, b: 0.0 if a[0] is b[0] else B._apart(*a, *b, max(bd.least(a[0], b[0]), bd.cool(a[0], b[0])), grid=B.PART_GRID)  # noqa: E731
    reach, total = {i: far(pads[0], pads[i]) for i in range(1, len(pads))}, 0.0
    while reach:
        i = min(reach, key=reach.get)
        total += reach.pop(i)
        reach = {j: min(d, far(pads[i], pads[j])) for j, d in reach.items()}
    return total


@upper("inductance", "a switch node's copper: sw_ratio x the coil's larger side, and what its parts need to stand round it", "switch node")
def switch_nodes(bd):
    for st in bd.stages:
        pads = tuple((q.ref, i) for q in bd.parts for i, pd in enumerate(q.pads) if pd.get("net") == st["sw_net"])
        if len(pads) >= 2 and not all(bd.by[r].fixed for r, _ in pads):
            mm = bd.rules["sw_ratio"] * _side(st["inductor"])
            if bd.formula:
                mm = max(mm, bd.rules["crowd_ratio"] * _closest(bd, [(bd.by[r], bd.by[r].pads[i]) for r, i in pads]))
            yield ("switch node", pads, None, None, None, "mst", round(mm, 3)), None


@upper("drop", "V = rho l I / (w t) from the regulator to the chip; the intent's current", "voltage drop")
def voltage_drop(bd):
    for net, source, chip, amps in bd.facts.get("feeds") or () if bd.formula else ():
        s, c = bd.by.get(source), bd.by.get(chip)
        if s is None or c is None or s.fixed and c.fixed:
            continue
        ends = [[i for i, pd in enumerate(q.pads) if (pd.get("net") or "").lstrip("/") == net.lstrip("/")] for q in (s, c)]
        if all(ends):           # else joined through a fuse or a bead: no one track
            why = {"part": chip, "to": source, "what": "voltage drop", **B.fed_from(net, amps, bd.rules, bd.tech, bd.facts)}
            yield ("voltage drop", c.ref, ends[1][0], s.ref, ends[0][0], "max", why["at_most_mm"]), why


@upper("sense", "what a neighbouring track couples into a feedback or filtered input; no more than sense_max_mm", "sensitive pin")
def sensitive_pins(bd):
    """The divider at a regulator's feedback pin, and the capacitor of a filter at an input. Pins are told by their types, which the
    schematic gives a board synced with it."""
    if not bd.formula:
        return
    rules, on = bd.rules, {}
    for p in bd.parts:
        for n in p.nets:
            on.setdefault(n, []).append(p)
    for p in bd.parts:
        if p.role != "attached" or _stands(p) or p.prefix() not in ("R", "C") or len(p.pads) != 2:
            continue
        q, pad = p.anchor
        net = pad.get("net")
        if pad.get("pt") not in P.SIGNAL_PINS or not net or q.role not in ("ic", "mcu", "regulator"):
            continue
        rs = [r for x in on[net] if x.prefix() == "R" and (r := ohms(x.value))]
        if p.prefix() == "C" and any(P.is_ground(n) for n in p.nets) and rs:
            got = B.sensitive(None, P.cap_farads(p.value) or rules["unknown_cap_uf"] * 1e-6, rules["rail_volts"], rules["pin_edge_ns"],
                              rules["sense_max_mm"], rules, bd.tech)
        elif p.prefix() == "R" and q.role == "regulator" and pad["pt"] == "input" and len(rs) > 1:
            buck = (bd.facts.get("bucks") or {}).get(q.ref)
            got = B.sensitive(1 / sum(1 / r for r in rs), None, buck["vin"] if buck else rules["rail_volts"],
                              rules["switch_edge_ns"] if any(st["regulator"] is q for st in bd.stages) else rules["pin_edge_ns"],
                              rules["sense_max_mm"], rules, bd.tech)
        else:
            continue
        pi = _on_net(p, pad)
        why = {"part": p.ref, "to": f"{q.ref}.{pad.get('num')}", "what": "sensitive pin", **_no_nearer(bd, p, pi, q, pad, got)}
        bd.done.add(p.ref)
        yield ("sensitive pin", p.ref, pi, q.ref, _pad(q, pad), "max", why["at_most_mm"]), why


@upper("related", "short beside the signal's edge, or what the track adds to a discharge; no more than related_max_mm", "related part")
def related_parts(bd):
    """What belongs to a pin and has no limit of its own yet: a series or pull resistor, a filter, an LED's resistor and its LED, a plug's
    protection. A part between two groups belongs to the chip it is drawn with, and only pulls at the other."""
    for p in bd.parts if bd.formula else ():
        if p.role not in ("attached", "esd") or _stands(p) or p.ref in bd.done:
            continue
        q, pad = p.anchor
        pi = _on_net(p, pad)
        if pi is not None and P.drawn_on(p) == P.drawn_on(q):
            why = {"part": p.ref, "to": f"{q.ref}.{pad.get('num')}", "what": "related part",
                   **_no_nearer(bd, p, pi, q, pad, B.related(p.role == "esd", bd.rules, bd.tech))}
            yield ("related part", p.ref, pi, q.ref, _pad(q, pad), "max", why["at_most_mm"]), why


@upper("coils", "what a coil induces in a crystal's loop; at least noise_clearance_mm", "noise clearance")
def noise(bd):
    set_mm = bd.rules["noise_clearance_mm"]
    if set_mm <= 0:
        return
    noisy = [st["inductor"] for st in bd.stages] + [st["diode"][0] for st in bd.stages if st["diode"]]
    for a in noisy:
        buck = next((v for v in (bd.facts.get("bucks") or {}).values() if v["coil"] == a.ref), None)
        for b in bd.parts:
            if b.role not in ("crystal", "xtal_cap") or a.fixed and b.fixed:
                continue
            mm = set_mm
            if bd.formula and "coils" not in bd.rules["without"] and buck and P.henries(a.value):
                loop = (b.solid[2] - b.solid[0]) * (b.solid[3] - b.solid[1])
                far = B.coil_to_loop(SP.coils([a], [{"inductor": a}])[a.ref], P.henries(a.value), buck["vin"], loop, bd.rules)
                mm = max(set_mm, round(far - SP.half(a) - SP.half(b), 2))
            yield ("noise clearance", a.ref, None, b.ref, None, "gap", mm), None


SET_TOO = {"inductance", "stray", "coils"}      # units that fall back on set figures when their formula is left out


def hard_limits(parts, stages, rules, tech=None, facts=None, bounds=None) -> list[tuple]:
    """Every upper unit's rows, gathered once before the search. With tech (the board's stackup and net class) the distances are
    bounds.py's, each explained in `bounds`; without, the set figures."""
    bd, out = Board(parts, stages, rules, tech, facts or {}), []
    for name, units in UPPER.items():
        if name in rules["without"] and name not in SET_TOO:
            continue
        for f, _ in units:
            for row, why in f(bd):
                out.append(row)
                if why and bounds is not None:
                    bounds.append(why)
    return out


# ----------------------------------------------------------------------------- lower: what stays apart (spacing.Room asks these for each pair)
@lower("factory", "the assembler's table by kind of part (data/part_gaps.json), or min_gap_mm", hard=True)
def factory(room, a, b) -> float:
    return SP.table_gap(room.rules["part_gaps"], room.kinds[a.ref], room.kinds[b.ref]) or 0.0


@lower("voltage", "IPC-2221 A6 spacing for the volts between the two, which the intent gives", hard=True)
def voltage(room, a, b) -> float:
    if not (room.formula and a.ref in room.volts and b.ref in room.volts):
        return 0.0
    (lo, hi), (lo2, hi2) = room.volts[a.ref], room.volts[b.ref]
    return B.spacing_for_volts(max(hi - lo2, hi2 - lo))


@lower("copper", "one track and its clearances between them; a via's beside a chip, or only beside one with fine pins for what belongs there")
def copper(room, a, b) -> float:
    return min(B.copper_room(via_beside(a, b, room.rules), room.tech), room.even) if room.formula else 0.0


@lower("heat", "where a part's warmth has fallen to heat_rise_k / heat_drift_k in the board's copper", through=True)
def heat(room, a, b) -> float:
    return max((room.cool(s, p) for s, p in ((a, b), (b, a)) if SP.WET.search(p.fpid) or not SP.one_stage(a, b)), default=0.0)


@lower("coils", "where two coils couple by no more than coil_coupling, as magnets do", through=True)
def coils(room, a, b) -> float:
    if a.ref not in room.volume or b.ref not in room.volume:
        return 0.0
    return max(0.0, B.coils_apart(room.volume[a.ref], room.volume[b.ref], room.rules) - SP.half(a) - SP.half(b))


def least_gaps(room, a, b) -> dict[str, float]:
    """{unit: mm it asks for} of two parts."""
    return {name: f(room, a, b) for name, (f, *_) in LOWER.items() if name not in room.off}


# ----------------------------------------------------------------------------- measuring a row
def limit_refs(lim) -> list[str]:
    return sorted({r for r, _ in lim[1]}) if lim[5] in ("mst", "ring") else [lim[1], lim[3]]


def limit_excess(lim, pos, rect, more=0.0) -> float:
    """How far (mm) one limit is broken; pos(ref, i) -> pad xy, rect(ref) -> courtyard."""
    _, a, ai, b, bi, kind, v = lim
    if kind == "ring":
        pts = [pos(r, i) for r, i in a]
        return max(0.0, sum(math.dist(pts[k], pts[k - 1]) for k in range(len(pts))) - v)
    if kind == "mst":
        pts = [pos(r, i) for r, i in a]
        left, tot, best = pts[1:], 0.0, {k: math.dist(pts[0], q) for k, q in enumerate(pts[1:])}
        while best:
            k = min(best, key=best.get)
            tot += best.pop(k)
            for j in best:
                best[j] = min(best[j], math.dist(left[k], left[j]))
        return max(0.0, tot - v)
    if kind == "max":
        (ax, ay), (bx, by) = pos(a, ai), pos(b, bi)
        return max(0.0, math.hypot(ax - bx, ay - by) + more - v)
    ra, rb = rect(a), rect(b)
    dx = max(0.0, max(ra[0], rb[0]) - min(ra[2], rb[2]))
    dy = max(0.0, max(ra[1], rb[1]) - min(ra[3], rb[3]))
    return max(0.0, v - math.hypot(dx, dy))
