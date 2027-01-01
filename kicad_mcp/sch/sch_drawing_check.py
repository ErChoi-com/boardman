"""Is the schematic drawn cleanly? The geometry rules the auto-layout tests hold, as a check any
sheet can be put through (check_board's 'drawing' section):

- diagonal_wire     a wire that is not horizontal or vertical
- wire_through_part a wire whose inside crosses or runs along a part's (or power symbol's) body, or a pin's line
- parts_overlap     two part bodies on top of each other
- power_sideways    a power symbol not upright: ground must point down and supplies up (rotation 0)
- off_grid          a pin end off the 1.27 mm grid
- text_overlap      a Reference / Value / label / power symbol's name / pin number on another text, on a body or a
                    pin's line, or crossed by a wire
- text_tight        such a text closer than the style's text_gap to another, a body, a pin or another net's wire
- text_adrift       a Reference or Value further than text_reach from its own symbol, or nearer to another part's
- wire_detour       wiring longer than max_detour times what its ends need, and wire_reach on top
- wire_bends        wiring with more than max_bends turns for each end it joins
- wires_side_by_side wires of two nets closer than wire_gap along more than twice that
- near_but_named    pins of two parts within wire_reach of one another joined only by a name
- too_close         two part bodies closer than the project's min_clearance (style), not touching
- power_upside_down a cap with its ground side above (or level with) its other side, or fed by a supply symbol
                    that sits below the cap (the rail runs up and back down): power flows down
- wires_cross       more right-angle crossings between different wires than the style's max_crossings
- flow_backwards    fewer than the style's flow_share of output-to-input hops between parts run
                    the style's flow direction (left to right by default)
- power_entry_late  a connector that brings a rail onto the board (no part of the project makes that rail, a switching
                    regulator through its inductor neither) not in the first quarter of the drawing along the
                    style's flow, nor another of that rail's connectors: power enters where the flow starts (on the left by default)
- floating_cap      a capacitor whose non-ground side is not wired (by wire, not by name) to any
                    chip, crystal or connector pin on its net, when the net has one on the sheet:
                    a decap joined to its IC only through power symbols, a load cap only by a label
- cap_far_from_pin  a capacitor with a ground side further than the style's decap_max (across plus down)
                    from the nearest chip, crystal or connector pin on its net: wired, but parked away
- unwired_part      a part none of whose pins is joined to anything or marked not connected

Every kind is a failure of the drawing: these are how schematics are drawn, not taste. MISREAD are those by which a sheet says
something else than its netlist; the others are looks, and say nothing about whether the circuit works. The knobs (clearance,
ground symbol) come from the project style (style.py).
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path

import numpy as np

from . import hierarchy as H
from . import schematic as SC
from ..kicad import sexpr as S
from . import sch_router as R
from . import sch_scene as SS
from . import text_size as T
from .symbol_stretch import origin
from .sch_power import ANCHOR_PREFIXES, CAP_SERVES, _serves, ref_prefix  # noqa: F401

GRID = 1.27
# a wire that seems to join what it only passes, a part hidden under another, a part joined to nothing, a pin that a wire can miss
MISREAD = ("wire_through_part", "parts_overlap", "unwired_part", "off_grid")


def _k(x, y):
    return (round(float(x), 2), round(float(y), 2))


def _overlap(a, b, gap=0.0) -> bool:
    return a[0] < b[2] - gap and b[0] < a[2] - gap and a[1] < b[3] - gap and b[1] < a[3] - gap


def _through(seg, box) -> bool:
    (x1, y1), (x2, y2) = seg
    l, t, r, b = box
    e = 0.01
    if x1 == x2:
        lo, hi = min(y1, y2) + e, max(y1, y2) - e
        return l - e <= x1 <= r + e and lo <= b + e and hi >= t - e and lo < hi
    if y1 == y2:
        lo, hi = min(x1, x2) + e, max(x1, x2) - e
        return t - e <= y1 <= b + e and lo <= r + e and hi >= l - e and lo < hi
    return False  # diagonal: reported on its own


def _seg_in_box(seg, box, e=0.1) -> bool:
    l, t, r, b = box[0] + e, box[1] + e, box[2] - e, box[3] - e
    if l >= r or t >= b:
        return False
    (x1, y1), (x2, y2) = seg
    if max(x1, x2) <= l or min(x1, x2) >= r or max(y1, y2) <= t or min(y1, y2) >= b:
        return False
    n = max(2, int(math.dist(seg[0], seg[1]) / 0.1))
    return any(l < x1 + (x2 - x1) * i / n < r and t < y1 + (y2 - y1) * i / n < b for i in range(n + 1))


def _on_grid(v) -> bool:
    return abs(float(v) / GRID - round(float(v) / GRID)) < 0.01


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def _on_seg(pt, seg, e=0.01) -> bool:
    (x1, y1), (x2, y2) = seg
    x, y = pt
    if abs(x1 - x2) < e:
        return abs(x - x1) < e and min(y1, y2) - e <= y <= max(y1, y2) + e
    if abs(y1 - y2) < e:
        return abs(y - y1) < e and min(x1, x2) - e <= x <= max(x1, x2) + e
    return False


def _met(pts, segs, e=0.01) -> np.ndarray:
    """[i, j]: point i is on segment j (_on_seg for all of them at once)."""
    x, y = np.array(pts, float).reshape(-1, 1, 2).transpose(2, 0, 1)
    (x1, x2), (y1, y2) = np.array(segs, float).reshape(-1, 2, 2).transpose(2, 1, 0)
    upright, level = abs(x1 - x2) < e, abs(y1 - y2) < e
    return np.where(upright, (abs(x - x1) < e) & (np.minimum(y1, y2) - e <= y) & (y <= np.maximum(y1, y2) + e),
                    level & (abs(y - y1) < e) & (np.minimum(x1, x2) - e <= x) & (x <= np.maximum(x1, x2) + e))


def _near(a, b, most: float):
    """(i, j) of the boxes of a and b no more than about `most` mm apart (_gap), in the order of a double loop."""
    a, b = (np.array(q, float).reshape(-1, 4) for q in (a, b))
    a = a[:, None]
    apart = np.maximum(np.maximum(b[:, 0] - a[..., 2], a[..., 0] - b[:, 2]), np.maximum(b[:, 1] - a[..., 3], a[..., 1] - b[:, 3]))
    return np.argwhere(apart <= max(most, 0) + 0.01).tolist()


EARLY = 0.25            # the share of the drawing, along its flow, that power comes in on
_GROUND = ("GND", "VSS", "VEE", "EARTH")


def _connectivity(s, segs, labels):
    """Pins [(ref, pin, point, power value or None, lib, type)], parts {ref: {lib, pins}}, and two
    union-finds: phys (wires and pin ends only) and full (names too: power symbols, labels)."""
    pins = []
    parts: dict = {}
    for _, _, t in s.placed():
        info = SC._sym_summary(t)
        ref, lib = str(info.get("ref", "?")), str(info.get("lib_id", ""))
        pw = str(info.get("value")) if lib.startswith("power:") else None
        for p in SC._pin_positions(s, t):
            pins.append((ref, p["pin"], _k(p["x_mm"], p["y_mm"]), pw, lib, p.get("type", "")))
            parts.setdefault(ref, {"lib": origin(s, lib), "pins": set()})["pins"].add(p["pin"])
    phys, full = _UF(), _UF()
    ends = _met([a for a, _ in segs], segs) | _met([b for _, b in segs], segs)
    for i, j in np.argwhere(np.tril(ends | ends.T, -1)).tolist():
        phys.union(("S", i), ("S", j))
    for n, i in np.argwhere(_met([p[2] for p in pins], segs)).tolist():
        phys.union(("P", pins[n][1]), ("S", i))
    dots = [_k(q[1], q[2]) for q in (S.first(m, "at") for m in S.find(s.tree, "junction"))]
    for met in map(np.flatnonzero, _met(dots, segs)):       # a dot joins wires that cross
        for i in met[1:].tolist():
            phys.union(("S", int(met[0])), ("S", i))
    at: dict = {}
    for ref, pk, pt, pw, _, _ in pins:  # pin ends touching pin ends
        if pt in at:
            phys.union(("P", pk), ("P", at[pt]))
        at[pt] = pk
    full.p = dict(phys.p)
    for ref, pk, pt, pw, _, _ in pins:  # names join only the full nets
        if pw is not None and not pw.upper().endswith("PWR_FLAG"):
            full.union(("P", pk), ("N", "power", pw))
    for (head, text, pt, _), met in zip(labels, _met([q[2] for q in labels], segs)):
        key = ("N", "global" if head != "label" else "local", text)
        for i in np.flatnonzero(met).tolist():
            full.union(key, ("S", i))
        for ref, pk, ppt, _, _, _ in pins:
            if ppt == pt:
                full.union(key, ("P", pk))
    return pins, parts, phys, full


def _rail_caps(conn):
    """(cap ref, its non-ground pin, its ground pin, the non-ground pin's net, {net: power names}) for each
    two-pin capacitor with one side on ground."""
    pins, parts, phys, full = conn
    comp_power: dict = {}
    for ref, pk, pt, pw, _, _ in pins:
        if pw:
            comp_power.setdefault(full.find(("P", pk)), set()).add(pw)

    grounded = {full.find(n) for n in full.p if n[0] == "N" and any(g in str(n[-1]).upper() for g in _GROUND)}

    def is_ground(pk):   # a ground power symbol or a ground label on its net
        r = full.find(("P", pk))
        return r in grounded or any(any(g in v.upper() for g in _GROUND) for v in comp_power.get(r, ()))
    for ref, d in sorted(parts.items()):
        lib = d["lib"]
        if ref.startswith("#") or len(d["pins"]) != 2 or not (lib.startswith("Device:C") or
                                                              (ref[:1] == "C" and ref[1:2].isdigit())):
            continue
        a, b = sorted(d["pins"])
        ga, gb = is_ground(a), is_ground(b)
        if ga != gb:
            sig, gnd = (b, a) if ga else (a, b)
            yield ref, sig, gnd, full.find(("P", sig)), comp_power


def _served(conn, ref, net) -> list[tuple[str, tuple]]:
    """(pin key, point) of the pins on `net` that cap `ref` is there for: chips, crystals and connectors
    (a bulk cap by the connector a rail comes in on is in its place too)."""
    pins, parts, _, full = conn
    return sorted((pk, pt) for r, pk, pt, _, _, _ in pins if r != ref and _serves(parts, r) and full.find(("P", pk)) == net)


def _floating_caps(conn, labels) -> list[tuple[str, str]]:
    """(cap ref, why) for capacitors whose non-ground side is joined to the chip pins on its net only
    by name (power symbols, labels), never by wire."""
    _, _, phys, full = conn
    out = []
    for ref, sig, _, net, comp_power in _rail_caps(conn):
        want = [pk for pk, _ in _served(conn, ref, net)]
        if not want:
            continue
        mine = phys.find(("P", sig))
        if any(phys.find(("P", pk)) == mine for pk in want):
            continue
        name = sorted(comp_power.get(net, ())) or sorted(t for h, t, _, _ in labels if full.find(("N", "global" if h != "label" else "local", t)) == net)
        out.append((ref, f"{ref}: its {name[0] if name else sig} side is not wired to "
                         f"{', '.join(want)} (joined only by name): "
                         f"draw it beside that pin, wired to it"))
    return out


def _caps_far(conn, max_mm: float) -> list[tuple[str, str]]:
    """(cap ref, why) for capacitors with a ground side whose other pin is further than max_mm (across plus
    down) from the nearest pin on its net it is placed for (a chip, crystal or connector pin, as for
    floating_cap): a decap parked away from the pin it serves."""
    at = {pk: pt for _, pk, pt, _, _, _ in conn[0]}
    out = []
    for ref, sig, _, net, _ in _rail_caps(conn):
        gaps = [(abs(pt[0] - at[sig][0]) + abs(pt[1] - at[sig][1]), pk) for pk, pt in _served(conn, ref, net)]
        if gaps and min(gaps)[0] > max_mm + 0.01:
            d, pk = min(gaps)
            out.append((ref, f"{ref} is {d:.1f} mm from {pk}, the nearest pin it serves (most {max_mm} mm): "
                             f"put it beside that pin"))
    return out


def _unwired(conn, marks) -> list[str]:
    """Parts with pins none of which reaches another part's pin, a power symbol or a global / hierarchical
    label (a stub to nowhere or a local label used nowhere else doesn't count), or is marked not
    connected: parts left floating on the sheet."""
    pins, parts, phys, full = conn
    reach: dict = {}    # net -> the parts' pins and global / hierarchical labels on it
    for r, pk, _, _, _, _ in pins:
        reach.setdefault(full.find(("P", pk)), set()).add(r)
    for n in list(full.p):
        if n[0] == "N" and n[1] == "global":
            reach.setdefault(full.find(n), set()).add(n)
    joined = {pk for r, pk, pt, _, _, _ in pins if reach.get(full.find(("P", pk)), set()) - {r} or pt in marks}
    return [ref for ref, d in sorted(parts.items()) if not ref.startswith("#") and not d["pins"] & joined]


def _power_down(conn) -> list[tuple[str, str]]:
    """Power flows down the page: every capacitor with a ground side has it below its other side, and
    on a rail the supply symbol feeding a cap by wire is not below the cap's supply pin (no running
    the rail up to a cap bank and back down)."""
    pins, parts, phys, full = conn
    at = {pk: pt for _, pk, pt, _, _, _ in pins}
    arrows: dict = {}  # physical group -> heights of the supply symbols on it
    for ref, pk, pt, pw, _, _ in pins:
        if pw and not pw.upper().endswith("PWR_FLAG") and not any(g in pw.upper() for g in _GROUND):
            arrows.setdefault(phys.find(("P", pk)), []).append((pt[1], pw))
    out = []
    for ref, s, g, _, _ in _rail_caps(conn):
        if at[s][1] > at[g][1] + 0.01:
            out.append((ref, f"{ref} is drawn ground side up ({g} above {s}): turn it so ground is at the bottom"))
            continue
        if at[s][1] > at[g][1] - 0.01:
            out.append((ref, f"{ref} lies on its side: stand it upright, supply on top and ground below"))
            continue
        ups = arrows.get(phys.find(("P", s)))
        if ups and min(y for y, _ in ups) > at[s][1] + 0.01:
            y, pw = min(ups)
            out.append((ref, f"{ref}: its {pw} symbol (y {y}) sits below the cap's supply pin (y {at[s][1]}): "
                             f"the rail runs up to the cap and back down; put the supply symbol at the top"))
    return out


def _crossings(conn, segs) -> list[tuple[tuple, list[str]]]:
    """Places where wires of different connected pieces cross at right angles (a crossing joins
    nothing in KiCad, but it reads as a joint and tangles the drawing): (point, [a pin on each side])."""
    pins, _, phys, _ = conn
    pin_of: dict = {}
    for ref, pk, pt, pw, _, _ in pins:
        if not ref.startswith("#"):
            pin_of.setdefault(phys.find(("P", pk)), pk)
    out = []
    for i, j in itertools.combinations(range(len(segs)), 2):
        (a, b), (c, d) = segs[i], segs[j]
        h, v = ((a, b), (c, d)) if a[1] == b[1] else ((c, d), (a, b))
        if h[0][1] != h[1][1] or v[0][0] != v[1][0]:
            continue  # both level or both upright: no right-angle crossing
        x, y = v[0][0], h[0][1]
        if not (min(h[0][0], h[1][0]) < x < max(h[0][0], h[1][0]) and min(v[0][1], v[1][1]) < y < max(v[0][1], v[1][1])):
            continue  # meet at an end (a T: joined) or not at all
        gi, gj = phys.find(("S", i)), phys.find(("S", j))
        if gi != gj:
            out.append(((x, y), [pin_of.get(gi, "?"), pin_of.get(gj, "?")]))
    return out


_DRIVES = ("output", "power_out", "tri_state")


def _flow(conn, bodies, flow, share) -> list[str]:
    """Signal flow: for each net, every hop from a part's output pin to another part's input pin
    should run the flow's way (by the parts' body centres). Fails when fewer than `share` of the
    hops do, naming the backward ones. Fewer than 3 hops: nothing to judge."""
    from .style import FLOWS
    d = FLOWS.get(flow)
    if d is None:
        return []
    pins, parts, phys, full = conn
    centre = {}
    for ref, bs in bodies.items():
        if bs and not ref.startswith("#"):
            centre[ref] = ((min(b[0] for b in bs) + max(b[2] for b in bs)) / 2,
                           (min(b[1] for b in bs) + max(b[3] for b in bs)) / 2)
    by_net: dict = {}
    for ref, pk, _, pw, _, typ in pins:
        if pw is None and ref in centre:
            by_net.setdefault(full.find(("P", pk)), []).append((ref, pk, typ))
    hops, back = 0, []
    for members in by_net.values():
        drivers = [(r, pk) for r, pk, t in members if t in _DRIVES]
        loads = [(r, pk) for r, pk, t in members if t == "input"]
        for dr, dp in drivers:
            for lr, lp in loads:
                if lr == dr:
                    continue
                hops += 1
                (x0, y0), (x1, y1) = centre[dr], centre[lr]
                along = (x1 - x0) * d[0] + (y1 - y0) * d[1]
                if along < -0.01:
                    back.append(f"{dp} drives {lp} but {dr} sits against the flow from {lr}")
    if hops < 3 or (hops - len(back)) / hops >= share - 1e-9:
        return []
    return [f"only {hops - len(back)}/{hops} driver-to-input hops run {flow.replace('_', ' ')} "
            f"(want {share:.0%}): " + "; ".join(back)]


def _rails(conn) -> tuple[dict, set]:
    """{net: its power symbol's name} of the rails, and the nets the sheet's parts make: those with a real part's power output, and
    what these reach through an inductor, a bead or a fuse, or through a diode behind an inductor (a boost's)."""
    pins, parts, _, full = conn
    rails: dict = {}
    for ref, pk, pt, pw, _, _ in pins:
        if pw and not pw.upper().endswith("PWR_FLAG") and not any(g in pw.upper() for g in _GROUND):
            rails.setdefault(full.find(("P", pk)), pw)
    switchers = {ref for ref, d in parts.items() if d["lib"].startswith(("Regulator_Switching:", "Converter_DCDC:"))}
    made = {full.find(("P", pk)) for ref, pk, _, pw, _, typ in pins
            if (typ == "power_out" or typ == "output" and ref in switchers) and pw is None and not ref.startswith("#")}
    two = {ref: sorted(d["pins"]) for ref, d in parts.items() if len(d["pins"]) == 2 and not ref.startswith("#")}
    ends = {ref: [full.find(("P", pk)) for pk in pks] for ref, pks in two.items()}
    coils = {ref for ref in two if ref_prefix(ref) == "L"}
    on_coil = {n for ref in coils for n in ends[ref]}
    todo = list(made)
    while todo:
        n = todo.pop()
        for ref, (a, b) in ends.items():        # a KiCad diode's pin 1 is its cathode
            far = b if a == n else a if b == n else None
            if far is None or far in made or not (ref_prefix(ref) in ("L", "FB", "F") or ref_prefix(ref) == "D" and n == b and n in on_coil):
                continue
            made.add(far)
            todo.append(far)
    return rails, made


def _power_entry(conn, bodies, flow, elsewhere=frozenset()) -> list[str]:
    """Power enters where the flow starts: of the connectors on a rail that nothing makes (_rails; elsewhere: the names of
    those made on the project's other sheets) one sits in the first quarter of the part centres along the flow. The rail may
    run on to others anywhere, and one that a regulator makes too (it leaves, not enters)."""
    from .style import FLOWS
    d = FLOWS.get(flow)
    if d is None:
        return []
    pins, parts, phys, full = conn
    rails, made = _rails(conn)
    along = {}
    for ref, bs in bodies.items():
        if bs and not ref.startswith("#"):
            along[ref] = ((min(b[0] for b in bs) + max(b[2] for b in bs)) / 2 * d[0]
                          + (min(b[1] for b in bs) + max(b[3] for b in bs)) / 2 * d[1])
    if len(along) < 2:
        return []
    lo, hi = min(along.values()), max(along.values())
    first: dict = {}        # rail -> the connector on it nearest to where the flow starts
    for ref, d_ in sorted(parts.items(), key=lambda x: (along.get(x[0], 0.0), x[0])):
        if ref not in along or "TestPoint" in d_["lib"] or not (d_["lib"].startswith("Connector") or ref[:1] in ("J", "P") or ref[:2] == "CN"):
            continue
        for r, pk, _, pw, _, _ in pins:
            if r == ref and pw is None and (n := full.find(("P", pk))) in rails and n not in made and rails[n] not in elsewhere:
                first.setdefault(rails[n], ref)
    out = []
    for ref in sorted({r for r in first.values() if along[r] > lo + EARLY * (hi - lo) + 0.01}):
        out.append(f"{ref} brings {', '.join(sorted(n for n, r in first.items() if r == ref))} onto the board but sits "
                   f"{(along[ref] - lo) / (hi - lo):.0%} of the way along the {flow.replace('_', ' ')} flow: "
                   f"draw it first, where the flow starts")
    return out


PITCH = 2.54         # mm between a symbol's neighbouring pins
SLACK = 0.05         # mm two boxes may share before it counts: rounding, not a clash


def _grown(b, d):
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def _seg_box(seg):
    (x1, y1), (x2, y2) = seg
    return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def _ends_on(seg, pt) -> bool:
    return bool(pt) and _on_seg(pt, seg)


def _crowding(scene, segs, conn, st) -> list[tuple[str, str]]:
    """Text on something (text_overlap) or nearer to it than text_gap (text_tight), a wire over a pin's line
    (wire_through_part), and a part's name that stands with another part (text_adrift). What belongs together may be
    near: a part and its own texts and pins, a text and the wires joined to its own part or label, and rows a pin's
    pitch apart (names on neighbouring pins, a name over the next pin's wire)."""
    out = []
    pins, _, phys, _ = conn
    root = [phys.find(("S", n)) for n in range(len(segs))]
    wired: dict = {}            # a part's reference -> the pieces of wire its pins are on
    for ref, pk, _, _, _, _ in pins:
        wired.setdefault(ref, set()).add(phys.find(("P", pk)))
    wires = [_seg_box(sg) for sg in segs]
    at_label = {t: {root[n] for n, sg in enumerate(segs) if _ends_on(sg, t.at)} for t in scene if t.kind == "label"}
    texts = [t for t in scene if t.kind in ("field", "label", "number")]
    gap = st["text_gap"]
    seen = set()

    def tell(a, b, how):
        if (key := (how, *sorted((a, b)))) not in seen:
            seen.add(key)
            out.append((how, f"{a} on {b}" if how == "text_overlap" else f"{a} is under {gap} mm from {b}"))

    def named(o):
        return f"the body of {o.owner}" if o.kind == "part" else o.what

    def rows(a, b_row) -> bool:
        """The label's own row and another level (or upright) line are a pin's pitch or more apart."""
        return b_row is not None and b_row[0] == a.flat and abs(b_row[1] - (a.at[1] if a.flat else a.at[0])) >= PITCH - 0.01

    def row(o):
        if o.kind == "label":
            flat = o.flat
        elif o.kind == "pin":
            flat = o.box[1] == o.box[3]
        else:
            return None
        return flat, (o.at[1] if flat else o.at[0])
    words = [t.box for t in texts]
    for i, j in _near(words, words, gap):
        a, b = texts[i], texts[j]
        if j <= i:
            continue
        if a.owner == b.owner and a.kind != "label":
            if a.kind == b.kind == "field" and _overlap(a.box, b.box, SLACK):
                tell(a.what, b.what, "text_overlap")
        elif _overlap(a.box, b.box, SLACK):
            tell(a.what, b.what, "text_overlap")
        elif _gap(a.box, b.box) < gap - SLACK and not (a.kind == "label" and rows(a, row(b))) and not (
                b.kind == "label" and rows(b, row(a))):
            tell(a.what, b.what, "text_tight")
    solid = [t for t in scene if t.kind in ("part", "pin")]
    for i, j in _near(words, [t.box for t in solid], gap):
        a, b = texts[i], solid[j]
        if a.owner == b.owner:
            if a.kind == "field" and b.kind == "pin" and _overlap(a.box, _grown(b.box, 0.01), SLACK):
                tell(a.what, named(b), "text_overlap")
        elif a.kind == "label" and a.at and a.at == b.at:
            continue
        elif _overlap(a.box, _grown(b.box, 0.01), SLACK):
            tell(a.what, named(b), "text_overlap")
        elif _gap(a.box, b.box) < gap - SLACK and not (a.kind == "label" and rows(a, row(b))):
            tell(a.what, named(b), "text_tight")
    for i, n in _near(words, wires, gap):
        a, sg = texts[i], segs[n]
        wire = f"wire {sg[0]}\u2013{sg[1]}"
        if _seg_in_box(sg, a.box):
            tell(a.what, wire, "text_overlap")
        elif _gap(a.box, wires[n]) < gap - SLACK and root[n] not in (
                at_label[a] if a.kind == "label" else wired.get(a.owner, ())) and not (a.kind == "label" and rows(
                    a, (sg[0][1] == sg[1][1], sg[0][1] if sg[0][1] == sg[1][1] else sg[0][0]))):
            tell(a.what, wire, "text_tight")
    lines = [t for t in solid if t.kind == "pin"]
    for i, n in _near([t.box for t in lines], wires, 0.02):
        t, sg = lines[i], segs[n]
        if _seg_in_box(sg, _grown(t.box, 0.02), 0.0) and not _touch_only(sg, t):
            out.append(("wire_through_part", f"wire {sg[0]}–{sg[1]} runs over {t.what}"))
    boxes: dict = {}
    leads: dict = {}        # a chip's supply unit may be nothing but its pins
    for t in scene:
        if t.kind in ("part", "pin"):
            (boxes if t.kind == "part" else leads).setdefault(t.owner, []).append(t.box)
    for t in texts:
        if t.kind != "field" or t.owner not in boxes:
            continue
        mine = min(_gap(t.box, b) for b in boxes[t.owner] + leads.get(t.owner, []))
        if mine <= min(gap, st["text_reach"]):
            continue
        o = min(((min(_gap(t.box, b) for b in bs), r) for r, bs in boxes.items() if r != t.owner and not r.startswith("#")),
                default=(math.inf, ""))
        if mine > st["text_reach"] + 0.01 or mine > o[0] + 0.01 and mine > gap and o[0] < st["text_reach"]:
            out.append(("text_adrift", f"{t.what} stands {mine:.1f} mm from its own symbol"
                                       + (f" and {o[0]:.1f} mm from {o[1]}" if o[0] < mine else "")))
    return out


def _touch_only(seg, pin) -> bool:
    """The wire meets the pin only at the pin's connection point, or leaves it straight on."""
    b = pin.box
    pts = [p for p in ((b[0], b[1]), (b[2], b[3])) if _k(*p) != _k(*pin.at)]
    level = b[1] == b[3]
    if not _on_seg(_k(*pin.at), seg):
        return False
    inner = pts[0] if pts else pin.at
    along = seg[0][1] == seg[1][1] if level else seg[0][0] == seg[1][0]
    return not (along and any(_on_seg(e, (_k(*pin.at), _k(*inner))) and e != _k(*pin.at) for e in seg))


def _pieces(conn, segs, labels) -> dict:
    """Each drawn piece of wiring: {root: {"segs", "ends" {point: name}, "pins" [(ref, pin, point)], "names"}}."""
    pins, _, phys, _ = conn
    out: dict = {}

    def piece(node):
        return out.setdefault(phys.find(node), {"segs": [], "ends": {}, "pins": [], "names": set()})
    for i, sg in enumerate(segs):
        piece(("S", i))["segs"].append(sg)
    for ref, pk, pt, pw, _, _ in pins:
        q = piece(("P", pk))
        q["ends"][pt] = pk
        if pw is not None or ref.startswith("#"):
            q["names"].add(pw)
        else:
            q["pins"].append((ref, pk, pt))
    for _, text, pt, _ in labels:
        for i, sg in enumerate(segs):
            if _on_seg(pt, sg):
                q = piece(("S", i))
                q["names"].add(text)
                q["ends"].setdefault(pt, text)
                break
    return out


def _tree_length(pts) -> float:
    """The shortest set of level and upright runs, point to point, that joins them (a spanning tree)."""
    pts = list(pts)
    if len(pts) < 2:
        return 0.0
    near = {p: abs(p[0] - pts[0][0]) + abs(p[1] - pts[0][1]) for p in pts[1:]}
    total = 0.0
    while near:
        p = min(near, key=lambda q: (near[q], q))
        total += near.pop(p)
        for q in near:
            near[q] = min(near[q], abs(p[0] - q[0]) + abs(p[1] - q[1]))
    return total


def _corners(segs) -> int:
    """Places where a wire turns with nothing else joined there."""
    at: dict = {}
    for a, b in segs:
        d = "h" if a[1] == b[1] else "v"
        at.setdefault(a, []).append(d)
        at.setdefault(b, []).append(d)
    return sum(1 for ds in at.values() if sorted(ds) == ["h", "v"])


def _wire_shape(conn, segs, labels, st) -> list[tuple[str, str]]:
    """Wires that are hard to follow: far longer than they need be (wire_detour), with too many turns (wire_bends),
    close along another net's (wires_side_by_side); and near pins joined only by name (near_but_named)."""
    out = []
    pieces = _pieces(conn, segs, labels)
    full = conn[3]

    def first(q):
        return min((pk for _, pk, _ in q["pins"]), default=min((str(n) for n in q["names"]), default="?"))
    for q in pieces.values():
        if not q["segs"]:
            continue
        need, have = _tree_length(q["ends"]), sum(math.dist(*sg) for sg in q["segs"])
        room = max(st["wire_reach"], len(q["ends"]) * st["sat_lane"])       # each end's own way out of its pin
        if need and have > st["max_detour"] * need + room:
            out.append(("wire_detour", f"the wire from {first(q)} runs {have:.0f} mm to join pins {need:.0f} mm apart"))
        turns, most = _corners(q["segs"]), st["max_bends"] * max(1, len(q["ends"]) - 1)
        if turns > most:
            out.append(("wire_bends", f"the wire from {first(q)} turns {turns} times (most {most} for its "
                                      f"{len(q['ends'])} ends)"))
    roots = [conn[2].find(("S", i)) for i in range(len(segs))]
    told = set()
    wires = [_seg_box(sg) for sg in segs]
    for i, j in _near(wires, wires, st["wire_gap"]):
        if j <= i or roots[i] == roots[j]:
            continue
        a, b = wires[i], wires[j]
        for lo, hi, x, y in ((0, 2, 1, 3), (1, 3, 0, 2)):
            if a[x] == a[y] and b[x] == b[y]:
                run = min(a[hi], b[hi]) - max(a[lo], b[lo])
                apart = abs(a[x] - b[x])
                if apart < st["wire_gap"] - 0.01 and run > 2 * st["wire_gap"] + 0.01 and (
                        pair := tuple(sorted((first(pieces[roots[i]]), first(pieces[roots[j]]))))) not in told:
                    told.add(pair)
                    out.append(("wires_side_by_side", f"the wires from {pair[0]} and {pair[1]} run {run:.1f} mm side by side, "
                                                      f"{apart:.2f} mm apart"))
    nets: dict = {}
    for q in pieces.values():
        if q["pins"] and not any(n is not None and full.find(("N", "power", n)) == full.find(("P", q["pins"][0][1]))
                                 for n in q["names"]):
            nets.setdefault(full.find(("P", q["pins"][0][1])), []).append(q)
    for qs in nets.values():
        for a, b in itertools.combinations(qs, 2):
            near = min(((abs(p[0] - o[0]) + abs(p[1] - o[1]), pk, ok) for r, pk, p in a["pins"] for n, ok, o in b["pins"]
                        if r != n), default=None)
            if near and near[0] <= st["wire_reach"] + 0.01:
                out.append(("near_but_named", f"{near[1]} and {near[2]} are {near[0]:.1f} mm apart but joined only by name: "
                                              f"draw the wire"))
    return out


def _gap(a, b) -> float:
    return max(0.0, b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3])


def _read(path: Path) -> tuple:
    """A sheet, its wires, its labels, and what these join (_connectivity)."""
    s = SC.Sch(str(path))
    segs, labels = _wires_and_labels(s.tree)
    return s, segs, labels, _connectivity(s, segs, labels)


def _sheet(path: Path, made=frozenset(), read: tuple | None = None, **over) -> list[dict]:
    """The rules on one sheet, by the project's style; `over`: style settings that differ for this call. made:
    the names of the rails that the project's other sheets make. read: what _read gave for it, if it has been."""
    from .style import FIELDS, load
    st = {**load(path), **over}
    if set(st) != set(FIELDS):
        raise TypeError(f"unknown style setting(s): {sorted(set(st) - set(FIELDS))}")
    min_clearance, max_crossings, decap_max = st["min_clearance"], st["max_crossings"], st["decap_max"]
    issues = []
    name = path.name

    def add(kind, what):
        issues.append({"kind": kind, "sheet": name, "what": what})

    s, segs, labels, conn = read or _read(path)
    for _, _, t in s.placed():
        info = SC._sym_summary(t)
        lib = str(info.get("lib_id", ""))
        if lib.startswith("power:") and not lib.endswith("PWR_FLAG"):
            at = S.first(t, "at")
            rot = round(float(at[3]) if len(at) > 3 else 0) % 360
            if rot != 0:
                add("power_sideways", f"{info['value']} ({info['ref']}) at {_k(at[1], at[2])} is turned {rot}°: "
                                      f"ground points down, supplies up; bend a wire stub instead")
        for p in SC._pin_positions(s, t):
            if not (_on_grid(p["x_mm"]) and _on_grid(p["y_mm"])):
                add("off_grid", f"pin {p['pin']} end {_k(p['x_mm'], p['y_mm'])} is off the 1.27 mm grid")
    bodies = R.body_boxes(str(path))
    shapes = _shapes(bodies)
    for seg in segs:
        if seg[0][0] != seg[1][0] and seg[0][1] != seg[1][1]:
            add("diagonal_wire", f"wire {seg[0]}–{seg[1]}")
            continue
        hit = set()
        for ref, b in shapes:
            shrink = 0.7 if ref.startswith("#") else 0.2
            box = (b[0] + shrink, b[1] + shrink, b[2] - shrink, b[3] - shrink)
            if box[0] < box[2] and box[1] < box[3] and _through(seg, box):
                hit.add(ref)
        if hit:
            add("wire_through_part", f"wire {seg[0]}–{seg[1]} runs through {sorted(hit)}")
    refs = sorted(r for r in bodies if not r.startswith("#"))
    for a, b in itertools.combinations(refs, 2):
        if any(_overlap(x, y) for x in bodies[a] for y in bodies[b]):
            add("parts_overlap", f"{a} and {b}")
        elif bodies[a] and bodies[b]:
            g = min(_gap(x, y) for x in bodies[a] for y in bodies[b])
            if g < min_clearance - 0.01:
                add("too_close", f"{a} and {b} are {g:.2f} mm apart (min_clearance {min_clearance} mm)")
    for ref, why in _floating_caps(conn, labels):
        add("floating_cap", why)
    if decap_max > 0:
        for ref, why in _caps_far(conn, decap_max):
            add("cap_far_from_pin", why)
    marks = {_k(m[1], m[2]) for nc in S.find(s.tree, "no_connect") for m in [S.first(nc, "at")]}
    for ref in _unwired(conn, marks):
        add("unwired_part", f"{ref} has nothing wired to any of its pins")
    for ref, why in _power_down(conn):
        add("power_upside_down", why)
    for why in _flow(conn, bodies, st["flow"], st["flow_share"]):
        add("flow_backwards", why)
    for why in _power_entry(conn, bodies, st["flow"], made):
        add("power_entry_late", why)
    cross = _crossings(conn, segs)
    if len(cross) > max_crossings:
        for pt, (a, b) in cross:
            add("wires_cross", f"the wire from {a} crosses the wire from {b} at {pt} "
                               f"({len(cross)} crossings on the sheet, max_crossings {max_crossings})")
    scene = SS.things(s, bodies)
    for kind, why in _crowding(scene, segs, conn, st):
        add(kind, why)
    for kind, why in _wire_shape(conn, segs, labels, st):
        add(kind, why)
    return issues


def _made_on(conn) -> set:
    """The names of the rails that a sheet's parts make."""
    rails, made = _rails(conn)
    return {rails[n] for n in made if n in rails}


def _wires_and_labels(tree) -> tuple[list, list]:
    """The sheet's wire segments ((x, y), (x, y)) and labels (head, text, (x, y), angle)."""
    segs = []
    for w in S.find(tree, "wire"):
        pts = [_k(p[1], p[2]) for p in S.find(S.first(w, "pts"), "xy")]
        segs += [(a, b) for a, b in zip(pts, pts[1:]) if a != b]
    labels = []
    for head in ("label", "global_label", "hierarchical_label"):
        for lb in S.find(tree, head):
            at = S.first(lb, "at")
            labels.append((head, str(lb[1]), _k(at[1], at[2]), round(float(at[3]) if len(at) > 3 else 0) % 360))
    return segs, labels


def _shapes(bodies: dict) -> list:
    return [(ref, (l - 0.2, t - 0.2, r + 0.2, b + 0.2)) for ref, bs in bodies.items() for l, t, r, b in bs]


def label_claimer(s: SC.Sch):
    """For drawing new labels on sheet `s` (as saved): claim(head, text, (x, y), angle) is True,
    and keeps that box for later claims, when the label's text would pass text_overlap here (on no
    other text, pin, label, body or wire)."""
    segs, _ = _wires_and_labels(s.tree)
    taken = [_grown(t.box, 0.2 if t.kind == "part" else 0) for t in SS.things(s, R.body_boxes(str(s.path)))]

    def claim(head: str, text: str, at: tuple, ang: int) -> bool:
        box = T.label_box(head, text, *at, ang)
        if any(_overlap(box, b, SLACK) for b in taken) or any(_seg_in_box(sg, box) for sg in segs):
            return False
        taken.append(box)
        return True
    return claim


def check_drawing(schematic_path: str, clearance_mm: float | None = None) -> dict:
    """Run the drawing rules on every sheet of the project. Returns {passed, issues [{kind, sheet,
    what}]}. clearance_mm: the least gap between part bodies (default: the project style's
    min_clearance)."""
    from .style import load
    if clearance_mm is None:
        clearance_mm = load(schematic_path)["min_clearance"]
    if isinstance(clearance_mm, bool) or not isinstance(clearance_mm, (int, float)) or not math.isfinite(clearance_mm) \
            or clearance_mm < 0:
        raise ValueError(f"clearance_mm must be a number of mm >= 0, got {clearance_mm!r}")
    root = H.project_root(schematic_path)
    files = []
    if Path(root).exists():
        for n in H.tree(root):
            f = Path(n["file"])
            if f.exists() and f not in files:
                files.append(f)
    else:
        files = [Path(schematic_path)]
    read = [_read(f) for f in files]
    made = set().union(*(_made_on(conn) for *_, conn in read)) if len(files) > 1 else set()
    issues = [i for f, r in zip(files, read) for i in _sheet(f, made, r, min_clearance=float(clearance_mm))]
    return {"passed": not issues, "issues": issues}
