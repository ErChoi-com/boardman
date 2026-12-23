"""Is the schematic drawn cleanly? The geometry rules the auto-layout tests hold, as a check any
sheet can be put through (check_board's 'drawing' section):

- diagonal_wire     a wire that is not horizontal or vertical
- wire_through_part a wire whose inside crosses or runs along a part's (or power symbol's) body
- parts_overlap     two part bodies on top of each other
- power_sideways    a power symbol not upright: ground must point down and supplies up (rotation 0)
- off_grid          a pin end off the 1.27 mm grid
- text_overlap      a Reference / Value / label on another text, on a body, on another part's pin,
                    or crossed by a wire. Text boxes are what KiCad plots (compared in the tests)
- text_too_close    a text closer than the style's text_room to a foreign wire, pin or text
- wires_overlap     two wires lying on one line over a stretch
- wire_on_pin       a wire across or along a pin of a part (a wire meets a pin at its end only)
  (text_overlap also covers pin numbers and names, no-connect marks, notes and sheet boxes, and a
  part's text on its own body; parts_overlap a body on another part's pin or on a sheet box;
  wire_through_part a wire through a sheet box or along a body's outline)
- stands_alone      (a hint, never a failure) a small part wired to no other part, joined to its circuit only by labels or
                    power symbols, when the part it shares a non-supply net with is on the sheet
- in_title_block    a part, wire, label or text inside the page's title block (bottom right corner)
- outside_frame     a part, wire, label or text on or outside the page's frame
- labels_on_one_point  labels of different names on one point: KiCad joins their nets by name
- too_close         two part bodies closer than the project's min_clearance (style), not touching
- power_upside_down a cap with its ground side above (or level with) its other side, or fed by a supply symbol
                    that sits below the cap (the rail runs up and back down): power flows down
- wires_cross       more right-angle crossings between different wires than the style's max_crossings
- flow_backwards    fewer than the style's flow_share of output-to-input hops between parts run
                    the style's flow direction (left to right by default)
- power_entry_late  a connector that brings a rail onto the board (no part on the sheet makes that
                    rail) not in the first quarter of the drawing along the style's flow: power
                    enters where the flow starts (on the left by default)
- floating_cap      a capacitor whose non-ground side is not wired (by wire, not by name) to any
                    chip, crystal or connector pin on its net, when the net has one on the sheet:
                    a decap joined to its IC only through power symbols, a load cap only by a label
- cap_far_from_pin  a capacitor with a ground side further than the style's decap_max (across plus down)
                    from the nearest chip, crystal or connector pin on its net: wired, but parked away
- unwired_part      a part none of whose pins is joined to anything or marked not connected

Each kind belongs to one rule of drawing_rules.py. A rule with a switch can be turned off in the
project style (style.py); its findings are then not judged and the rule is listed under "off".
Overlaps and anything that changes or hides a connection have no switch.
"""
from __future__ import annotations

import itertools
import math
import re
from pathlib import Path

from . import hierarchy as H
from . import schematic as SC
from . import sexpr as S
from . import sch_router as R
from .sch_labels import labels_sharing_a_point, refuse_label_on_label  # noqa: F401  (re-exported)
from .drawing_rules import BY_NAME, notes, switched_off
from .sch_text import descends, page, text_width

GRID = 1.27
HINTS = frozenset({"stands_alone"})   # findings that are told but never fail a sheet
EDGE = 0.05           # two boxes that only share an edge do not overlap: flags on neighbouring 2.54 mm pins are
#                       2.54 mm high and touch, which is how KiCad draws a row of ports
WIRE_ROOM = R.WIRE_ROOM   # a wire running along a body's outline closer than this reads as part of the symbol
TEXT_ROOM = 0.5       # a text closer than this to a foreign wire, pin or text reads as touching it


def _k(x, y):
    return (round(float(x), 2), round(float(y), 2))


def _font(prop) -> float:
    eff = S.first(prop, "effects")
    f = S.first(eff, "font") if eff else None
    size = S.first(f, "size") if f else None
    return float(size[1]) if size else 1.27


def _hidden(prop) -> bool:
    """Is this field not drawn? (hide yes) in the field or its effects, or the bare word hide that
    older files write inside effects."""
    def yes(node):
        if not node:
            return False
        h = S.first(node, "hide")
        return bool(h and (len(h) == 1 or str(h[1]) == "yes")) or any(isinstance(x, str) and x == "hide" for x in node[1:])
    return yes(S.first(prop, "effects")) or yes(prop)


def _field_box(x, y, w, h, local_angle, just, rot, mirror) -> tuple:
    """Where KiCad draws a field of a placed symbol. The field's angle and justification are kept in
    the symbol's own frame and turn and mirror with it, but text is never drawn upside down or
    mirrored: when the symbol's placement points the text's reading direction left or down, KiCad
    draws it readable and swaps left and right justification (and top and bottom when its upward
    side ends below or to the right). Compared with the plotted ink in tests."""
    d = (1.0, 0.0) if local_angle % 180 == 0 else (0.0, 1.0)        # reading direction, library frame (y up)
    u = (-d[1], d[0])                                                # the text's upward side
    dx, dy = SC._xform(d[0], d[1], 0, 0, rot, mirror)
    ux, uy = SC._xform(u[0], u[1], 0, 0, rot, mirror)
    horizontal = abs(dx) > abs(dy)
    flip_h = dx < 0 if horizontal else dy > 0                        # drawn left to right, or bottom to top
    flip_v = uy > 0 if horizontal else ux > 0
    hj = "left" if "left" in just else "right" if "right" in just else "center"
    vj = "top" if "top" in just else "bottom" if "bottom" in just else "center"
    if flip_h:
        hj = {"left": "right", "right": "left"}.get(hj, hj)
    if flip_v:
        vj = {"top": "bottom", "bottom": "top"}.get(vj, vj)
    along = {"left": (0.0, w), "right": (-w, 0.0), "center": (-w / 2, w / 2)}[hj]
    across = {"bottom": (-1.17 * h, 0.0), "top": (0.0, h), "center": (-h / 2, h / 2)}[vj]   # bottom: measured on the plot
    if horizontal:
        return (x + along[0], y + across[0], x + along[1], y + across[1])
    return (x + across[0], y - along[1], x + across[1], y - along[0])   # reads upwards


def _text_boxes(tree) -> list[tuple]:
    out = []
    units: dict = {}
    for lib in S.find(S.first(tree, "lib_symbols") or [], "symbol"):
        n = {int(m.group(1)) for sub in S.find(lib, "symbol") for m in [re.search(r"_(\d+)_\d+$", str(sub[1]))] if m}
        units[str(lib[1])] = len(n - {0})
    for sym in S.find(tree, "symbol"):
        if not S.first(sym, "lib_id"):
            continue
        at = S.first(sym, "at")
        rot = round(float(at[3]) if len(at) > 3 else 0) % 360
        mir = S.first(sym, "mirror")
        mirror = str(mir[1]) if mir else None
        ref = next((str(p[2]) for p in S.find(sym, "property") if p[1] == "Reference"), "?")
        lib_name = S.first(sym, "lib_name")
        many = units.get(str(lib_name[1]) if lib_name else str(S.first(sym, "lib_id")[1]), 1) > 1
        unit = S.first(sym, "unit")
        for p in S.find(sym, "property"):
            if _hidden(p) or not str(p[2]) or str(p[2]) == "~" or not S.first(p, "at"):
                continue                      # every field KiCad draws, not only the reference and the value
            pat = S.first(p, "at")
            x, y = float(pat[1]), float(pat[2])
            size = _font(p)
            if size < 0.6 and p[1] not in ("Reference", "Value"):
                continue          # older files keep the footprint as a 0.25 mm text: drawn, but a speck nobody reads
            text = str(p[2])
            if p[1] == "Reference" and many:      # KiCad draws the unit's letter after the reference
                text += chr(ord("A") + (int(unit[1]) if unit else 1) - 1)
            eff = S.first(p, "effects")
            just = {str(t) for j in (S.find(eff, "justify") if eff else []) for t in j[1:]}
            box = _field_box(x, y, text_width(text, size), size, round(float(pat[3]) if len(pat) > 3 else 0),
                             just, rot, mirror)
            low = descends(text, size)
            if low:     # the ink below the line: downwards for horizontal text, to the right for upright text
                box = (box[0], box[1], box[2], box[3] + low) if box[2] - box[0] >= box[3] - box[1] or len(text) == 1                     else (box[0], box[1], box[2] + low, box[3])
            out.append((ref, p[1], box))
    return out


def _label_boxes(labels) -> list[tuple]:
    """Where KiCad draws each label's text (and, for a global or hierarchical label, its flag): a
    local label's text stands above its line, 0.375 of its size plus the line's width away;
    compared with the plotted ink in tests."""
    out = []
    for head, text, (x, y), ang in labels:
        size = getattr(text, "size", 1.27)
        L = text_width(text, size) + (0.3 if head == "label" else 3.6 * size / 1.27)   # the flag's point and end
        dx, dy = {0: (1, 0), 90: (0, -1), 180: (-1, 0), 270: (0, 1)}.get(ang, (1, 0))
        ex, ey = x + dx * L, y + dy * L
        if head == "label":
            far = 0.375 * size + 0.18 + size
            box = (min(x, ex), y - far, max(x, ex), y - 0.15) if dy == 0 else (x - far, min(y, ey), x - 0.15, max(y, ey))
        else:
            half = 1.27 * size / 1.27     # KiCad draws the flag twice the text's size high
            box = (min(x, ex), y - half, max(x, ex), y + half) if dy == 0 else (x - half, min(y, ey), x + half, max(y, ey))
        out.append((f"{head} {text}", "label", box))
    return out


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
    if x1 == x2:      # upright or level (nearly every wire and pin): exact, no sampling
        return l < x1 < r and min(y1, y2) < b and max(y1, y2) > t
    if y1 == y2:
        return t < y1 < b and min(x1, x2) < r and max(x1, x2) > l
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
            parts.setdefault(ref, {"lib": lib, "pins": set()})["pins"].add(p["pin"])
    phys, full = _UF(), _UF()
    for uf in (phys, full):
        for i, seg in enumerate(segs):
            for j in range(i):
                o = segs[j]
                if any(_on_seg(e, o) for e in seg) or any(_on_seg(e, seg) for e in o):
                    uf.union(("S", i), ("S", j))
        for ref, pk, pt, pw, _, _ in pins:
            for i, seg in enumerate(segs):
                if _on_seg(pt, seg):
                    uf.union(("P", pk), ("S", i))
        at: dict = {}
        for ref, pk, pt, pw, _, _ in pins:  # pin ends touching pin ends
            if pt in at:
                uf.union(("P", pk), ("P", at[pt]))
            at[pt] = pk
    for ref, pk, pt, pw, _, _ in pins:  # names join only the full nets
        if pw is not None and not pw.upper().endswith("PWR_FLAG"):
            full.union(("P", pk), ("N", "power", pw))
    for head, text, pt, _ in labels:
        key = ("N", "global" if head != "label" else "local", text)
        for i, seg in enumerate(segs):
            if _on_seg(pt, seg):
                full.union(key, ("S", i))
        for ref, pk, ppt, _, _, _ in pins:
            if ppt == pt:
                full.union(key, ("P", pk))
    return pins, parts, phys, full


# Parts a capacitor is drawn beside, by reference prefix, besides any part with more than two pins:
# crystals, connectors and two-pin loads (motor, relay, buzzer, speaker, battery, switch). The
# schematic placer anchors its parts on the same list, so what it places a cap beside passes here.
ANCHOR_PREFIXES = frozenset({"U", "IC", "A", "MOD", "J", "P", "CN", "X", "K", "SW", "M", "BT"})
CAP_SERVES = ANCHOR_PREFIXES | {"Y", "XT", "XTAL", "JACK", "PS", "BZ", "LS", "SP"}


def ref_prefix(ref: str) -> str:
    return "".join(itertools.takewhile(str.isalpha, ref)).upper()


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


def _serves(parts, ref) -> bool:
    """What a cap is placed for: chips, crystals, connectors, loads (not solder jumpers)."""
    pre = ref_prefix(ref)
    return not ref.startswith("#") and pre != "JP" and (len(parts[ref]["pins"]) > 2 or pre in CAP_SERVES)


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
                         f"{', '.join(want[:4])}{' ...' if len(want) > 4 else ''} (joined only by name): "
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


def _wires_on_wires(conn, segs) -> list[str]:
    """Two wires lying on one line over a stretch without starting at the same point: the drawing
    shows one line, and whether the two are joined depends on where their ends fall (KiCad joins a
    wire's end to a wire it rests on only at a junction), so the reader cannot tell. A stub drawn
    twice from one end is one wire to KiCad and to the eye, and is not reported."""
    out = []
    for i, j in itertools.combinations(range(len(segs)), 2):
        (a, b), (c, d) = segs[i], segs[j]
        for ax in (0, 1):                       # both level (ax 1 fixed) or both upright (ax 0 fixed)
            if a[1 - ax] == b[1 - ax] == c[1 - ax] == d[1 - ax] and a[ax] != b[ax] and c[ax] != d[ax]:
                lo, hi = max(min(a[ax], b[ax]), min(c[ax], d[ax])), min(max(a[ax], b[ax]), max(c[ax], d[ax]))
                if hi - lo > 0.01 and not {a, b} & {c, d}:   # a stub drawn twice from one end is one wire to KiCad
                    out.append(f"wire {a}–{b} and wire {c}–{d} lie on top of each other for {hi - lo:.2f} mm")
    return out


SMALL = 2   # a part with at most this many pins is a small part: it belongs to a circuit, it is not one


def _alone(conn) -> list[tuple[str, str]]:
    """(ref, why) for small parts drawn off by themselves: none of their pins is wired to a pin of
    another part, while the sheet holds a part they share a net with that is not a supply. Such a
    part is joined to its circuit by labels or power symbols only (an LED's resistor parked beside
    the chip, a thermistor's divider resistor across the page). Which part it belongs to comes from
    the nets alone. Parts that are a circuit's centre are left out: more than two pins, or a
    connector, switch or other anchor by its reference."""
    pins, parts, phys, full = conn
    real = lambda r: not r.startswith("#")  # noqa: E731
    supply = {full.find(("P", pk)) for r, pk, _, pw, _, _ in pins if pw}
    supply |= {full.find(n) for n in full.p if n[0] == "N" and n[1] == "power"}
    on_phys: dict = {}
    on_full: dict = {}
    for r, pk, _, _, _, _ in pins:
        if real(r):
            on_phys.setdefault(phys.find(("P", pk)), set()).add(r)
            on_full.setdefault(full.find(("P", pk)), set()).add(r)
    out = []
    for ref, d in sorted(parts.items()):
        if not real(ref) or len(d["pins"]) > SMALL or ref_prefix(ref) in ANCHOR_PREFIXES | {"H", "MH", "TP", "FID", "JP",
                                                                                           "V", "I", "G"}:   # sources
            continue
        if any(on_phys.get(phys.find(("P", pk)), set()) - {ref} for pk in d["pins"]):
            continue                                  # wired to something
        mates = sorted({o for pk in d["pins"] if full.find(("P", pk)) not in supply
                        for o in on_full.get(full.find(("P", pk)), set()) - {ref}})
        if mates:
            out.append((ref, f"hint: {ref} stands alone: it shares a net with {', '.join(mates[:4])} on this sheet but "
                             "is joined only by labels or power symbols; it reads better beside that part, wired to it"))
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
            f"(want {share:.0%}): " + "; ".join(back[:6])]


def _power_entry(conn, bodies, flow) -> list[str]:
    """Power enters where the flow starts: a connector on a rail that nothing on the sheet makes
    (no power_out pin of a real part on it) sits in the first quarter of the part centres along the
    flow. A rail a regulator makes may run to a connector anywhere (it leaves, not enters)."""
    from .style import FLOWS
    d = FLOWS.get(flow)
    if d is None:
        return []
    pins, parts, phys, full = conn
    rails: dict = {}
    for ref, pk, pt, pw, _, _ in pins:
        if pw and not pw.upper().endswith("PWR_FLAG") and not any(g in pw.upper() for g in _GROUND):
            rails.setdefault(full.find(("P", pk)), pw)
    made = {full.find(("P", pk)) for ref, pk, _, pw, _, typ in pins
            if typ == "power_out" and pw is None and not ref.startswith("#")}
    along = {}
    for ref, bs in bodies.items():
        if bs and not ref.startswith("#"):
            along[ref] = ((min(b[0] for b in bs) + max(b[2] for b in bs)) / 2 * d[0]
                          + (min(b[1] for b in bs) + max(b[3] for b in bs)) / 2 * d[1])
    if len(along) < 2:
        return []
    lo, hi = min(along.values()), max(along.values())
    out = []
    for ref, d_ in sorted(parts.items()):
        if ref not in along or not (d_["lib"].startswith("Connector") or ref[:1] in ("J", "P") or ref[:2] == "CN"):
            continue
        entry = sorted({rails[n] for r, pk, _, pw, _, _ in pins if r == ref and pw is None
                        for n in [full.find(("P", pk))] if n in rails and n not in made})
        if entry and along[ref] > lo + 0.25 * (hi - lo) + 0.01:
            out.append(f"{ref} brings {', '.join(entry)} onto the board but sits "
                       f"{(along[ref] - lo) / (hi - lo):.0%} of the way along the {flow.replace('_', ' ')} flow: "
                       f"draw it first, where the flow starts")
    return out


def _gap(a, b) -> float:
    return max(0.0, b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3])


def _sheet(path: Path, min_clearance: float = 1.27, flow: str = "left_to_right", flow_share: float = 0.75,
           max_crossings: int = 0, decap_max: float = 0.0, text_room: float = TEXT_ROOM) -> list[dict]:
    issues = []
    name = path.name

    def add(kind, what):
        issues.append({"kind": kind, "sheet": name, "what": what})

    s = SC.Sch(str(path))
    tree = s.tree
    segs, labels = _wires_and_labels(tree)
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
    marks_ = sorted(r for r in bodies if r.startswith("#"))
    for a in marks_:       # a power symbol or flag drawn on a part, or on another power symbol
        for b in refs + [m for m in marks_ if m > a]:
            if bodies[a] and bodies[b] and any(_overlap(x, y, 0.05) for x in bodies[a] for y in bodies[b]):
                add("parts_overlap", f"the power symbol {a} and {b}")
    conn = _connectivity(s, segs, labels)
    for ref, why in _floating_caps(conn, labels):
        add("floating_cap", why)
    if decap_max > 0:
        for ref, why in _caps_far(conn, decap_max):
            add("cap_far_from_pin", why)
    marks = {_k(m[1], m[2]) for nc in S.find(tree, "no_connect") for m in [S.first(nc, "at")]}
    for ref in _unwired(conn, marks):
        add("unwired_part", f"{ref} has nothing wired to any of its pins")
    for ref, why in _power_down(conn):
        add("power_upside_down", why)
    for why in _flow(conn, bodies, flow, flow_share):
        add("flow_backwards", why)
    for why in _power_entry(conn, bodies, flow):
        add("power_entry_late", why)
    for why in _wires_on_wires(conn, segs):
        add("wires_overlap", why)
    for ref, why in _alone(conn):
        add("stands_alone", why)
    cross = _crossings(conn, segs)
    if len(cross) > max_crossings:
        for pt, (a, b) in cross:
            add("wires_cross", f"the wire from {a} crosses the wire from {b} at {pt} "
                               f"({len(cross)} crossings on the sheet, max_crossings {max_crossings})")
    by_pt: dict = {}
    for head, text, pt, _ in labels:
        by_pt.setdefault(pt, set()).add(text)
    for pt, names in sorted(by_pt.items()):
        if len(names) > 1:
            add("labels_on_one_point", f"labels {', '.join(sorted(names))} sit on the same point {pt}: their nets are "
                                       "joined by name (a short ERC only warns about); move one to its own net")
    texts = _text_boxes(tree) + _label_boxes(labels)
    anchor = {id(t): pt for t, (_, _, pt, _) in zip(texts[-len(labels):] if labels else [], labels)}
    pin_lines = _pin_lines(s)
    near = lambda box: _reading_room(box, text_room)  # noqa: E731
    for ta, tb in itertools.combinations(texts, 2):
        (ra, fa, ba), (rb, fb, bb) = ta, tb
        if _overlap(ba, bb, EDGE):
            add("text_overlap", f"{ra} {fa} on {rb} {fb}")
        elif _overlap(near(ba), bb, EDGE) and ra != rb:
            add("text_too_close", f"{ra} {fa} less than {text_room} mm from {rb} {fb}: they read as one text")
    for t in texts:
        ref, field, box = t
        hit = sorted({o for o, b in shapes if _overlap(box, b) and o != ref})
        if hit:
            add("text_overlap", f"{ref} {field} on the body of {hit}")
        own = anchor.get(id(t))   # a label sits on its own wire
        wires = [sg for sg in segs if _seg_in_box(sg, box)]
        close = [sg for sg in segs if not wires and _seg_in_box(sg, near(box))
                 and not (own and _on_seg(own, sg, 0.02))]
        if wires:
            add("text_overlap", f"{ref} {field} crossed by wire {wires[0][0]}–{wires[0][1]}")
        elif close:
            add("text_too_close", f"{ref} {field} less than {text_room} mm from wire {close[0][0]}–{close[0][1]}")
        foreign = [(pin, sg) for pin, sg in pin_lines if pin.rpartition(".")[0] != ref
                   and not (own and _on_seg(own, sg, 0.02))]
        pins = sorted({pin for pin, sg in foreign if _seg_in_box(sg, box)})
        beside = sorted({pin for pin, sg in foreign if _seg_in_box(sg, near(box))} - set(pins))
        if pins:
            add("text_overlap", f"{ref} {field} on the pin {', '.join(pins)}")
        if beside:
            add("text_too_close", f"{ref} {field} less than {text_room} mm from the pin {', '.join(beside)}")
    _more_overlaps(s, tree, bodies, shapes, segs, texts, pin_lines, anchor, add)
    _page(s.text, bodies, segs, texts, add)
    return issues


def _cross(seg, other, e=0.02) -> bool:
    """Do two level-or-upright segments share a point that is not an end of BOTH? (a T or an L at
    shared ends is how wires and pins join; anything else lies across or along)."""
    (a, b), (c, d) = seg, other
    lo = lambda p, q, i: min(p[i], q[i])  # noqa: E731
    hi = lambda p, q, i: max(p[i], q[i])  # noqa: E731
    if lo(a, b, 0) > hi(c, d, 0) + e or lo(c, d, 0) > hi(a, b, 0) + e or lo(a, b, 1) > hi(c, d, 1) + e \
            or lo(c, d, 1) > hi(a, b, 1) + e:
        return False
    for i in (0, 1):                     # both run along axis i on one line: more than a shared end point?
        j = 1 - i
        if abs(a[j] - b[j]) < e and abs(c[j] - d[j]) < e and abs(a[j] - c[j]) < e:
            return min(hi(a, b, i), hi(c, d, i)) - max(lo(a, b, i), lo(c, d, i)) > 0.1
    if (abs(a[0] - b[0]) < e) == (abs(c[0] - d[0]) < e):
        return False                     # parallel on different lines, or a diagonal: not judged here
    v, h = (seg, other) if abs(a[0] - b[0]) < e else (other, seg)
    x, y = v[0][0], h[0][1]
    inside_v = lo(*v, 1) + e < y < hi(*v, 1) - e
    inside_h = lo(*h, 0) + e < x < hi(*h, 0) - e
    on_v, on_h = lo(*v, 1) - e <= y <= hi(*v, 1) + e, lo(*h, 0) - e <= x <= hi(*h, 0) + e
    return on_v and on_h and (inside_v or inside_h) and not (not inside_v and not inside_h)


def _more_overlaps(s, tree, bodies, shapes, segs, texts, pin_lines, anchor, add) -> None:
    """The rest of what is drawn and can lie on something: pin numbers and names, a part's text on
    its own body, no-connect crosses, sheet boxes, free text, a body on another part's pin, a wire
    across or along a foreign pin, a wire along a body's outline."""
    real = {r: [b for b in bs if b[2] - b[0] > 0.05 or b[3] - b[1] > 0.05] for r, bs in bodies.items()}
    # a part's own text on its own body (the body as drawn, no margin)
    for ref, field, box in texts:
        # (only a box-shaped body counts: the box round a capacitor's plates or a diode's triangle is
        # mostly empty, and a value drawn in that room is not on anything)
        if field != "label" and any(_overlap(box, b, 0.3) for b in real.get(ref, ())
                                    if b[2] - b[0] >= 5.08 and b[3] - b[1] >= 5.08):
            add("text_overlap", f"{ref} {field} on its own body")
    # pin numbers and names
    for pin, kind, box in _pin_texts(s):
        ref = pin.rpartition(".")[0]
        if kind == "name" and any(b[0] - 0.05 <= box[0] and box[2] <= b[2] + 0.05 and b[1] - 0.05 <= box[1]
                                  and box[3] <= b[3] + 0.05 for b in real.get(ref, ())):
            inside = True                # a name inside its own body: only other things can lie on it
        else:
            inside = False
        what = f"the {kind} of pin {pin}"
        for r2, f2, b2 in texts:
            if _overlap(box, b2, EDGE) and not (r2 == ref and f2 != "label" and inside and False):
                add("text_overlap", f"{r2} {f2} on {what}")
        hit = sorted({o for o, bs in real.items() if o != ref for b in bs if _overlap(box, b, EDGE)})
        if hit:
            add("text_overlap", f"the body of {', '.join(hit)} on {what}")
        if any(_seg_in_box(sg, box) for sg in segs):
            add("text_overlap", f"a wire runs over {what}")
    # no-connect crosses
    for nc in S.find(tree, "no_connect"):
        at = S.first(nc, "at")
        x, y = float(at[1]), float(at[2])
        box = (x - 0.64, y - 0.64, x + 0.64, y + 0.64)
        for r2, f2, b2 in texts:
            if _overlap(box, b2, EDGE):
                add("text_overlap", f"{r2} {f2} on the no-connect mark at {_k(x, y)}")
        if any(_seg_in_box(sg, box) and not any(abs(p[0] - x) < 0.02 and abs(p[1] - y) < 0.02 for p in sg) for sg in segs):
            add("text_overlap", f"a wire runs over the no-connect mark at {_k(x, y)}")
    # free text and sheet boxes
    blocks = []
    for t in S.find(tree, "text"):
        at = S.first(t, "at")
        if not at or not str(t[1]).strip():
            continue
        lines = str(t[1]).replace("\\n", "\n").split("\n")
        size = _font(t)
        w, h = max(text_width(ln, size) for ln in lines), size * 1.62 * len(lines) - 0.62 * size
        x, y = float(at[1]), float(at[2])
        eff = S.first(t, "effects")
        just = {str(v) for j in (S.find(eff, "justify") if eff else []) for v in j[1:]}
        up = round(float(at[3]) if len(at) > 3 else 0) % 180 == 90
        a0 = 0.0 if "left" in just else -w if "right" in just else -w / 2
        c0 = -h if "bottom" in just else 0.0 if "top" in just else -h / 2
        box = (x + c0, y - a0 - w, x + c0 + h, y - a0) if up else (x + a0, y + c0, x + a0 + w, y + c0 + h)
        blocks.append((f"the note {lines[0][:24]!r}", box))
    for b in H.sheet_blocks(s.text):
        x, y, w, h = b["x_mm"], b["y_mm"], b["w_mm"], b["h_mm"]
        blocks.append((f"the sheet box {b['name']!r}", (x, y, x + w, y + h)))
    for (na, ba), (nb, bb) in itertools.combinations(blocks, 2):
        if _overlap(ba, bb, EDGE):
            add("text_overlap", f"{na} on {nb}")
    for name, box in blocks:
        for r2, f2, b2 in texts:
            if _overlap(box, b2, EDGE):
                add("text_overlap", f"{r2} {f2} on {name}")
        hit = sorted({o for o, bs in real.items() for b in bs if _overlap(box, b, EDGE)})
        if hit:
            add("parts_overlap" if name.startswith("the sheet") else "text_overlap", f"{', '.join(hit)} on {name}")
        inner = (box[0] + 0.2, box[1] + 0.2, box[2] - 0.2, box[3] - 0.2)
        if inner[0] < inner[2] and inner[1] < inner[3] and any(_seg_in_box(sg, inner) for sg in segs):
            add("wire_through_part" if name.startswith("the sheet") else "text_overlap", f"a wire runs through {name}")
    # a body on another part's pin; a wire across or along a foreign pin
    for pin, line in pin_lines:
        ref = pin.rpartition(".")[0]
        if abs(line[0][0] - line[1][0]) + abs(line[0][1] - line[1][1]) < 0.1:
            continue
        hit = sorted({o for o, bs in real.items() if o != ref and not (o.startswith("#") and ref.startswith("#"))
                      for b in bs if b[2] - b[0] > 0.3 and b[3] - b[1] > 0.3 and _seg_in_box(line, b, 0.15)})
        if hit:
            add("parts_overlap", f"the body of {', '.join(hit)} lies on the pin {pin}")
        if any(_cross(sg, line) for sg in segs):
            add("wire_on_pin", f"a wire runs across or along the pin {pin}: a wire meets a pin at its end only")
    # a wire running along a body's outline, closer than a pen's width apart reads as part of the symbol
    ends = {}
    for pin, line in pin_lines:
        ends.setdefault(pin.rpartition(".")[0], []).append(line[0])
    for sg in segs:
        if sg[0][0] != sg[1][0] and sg[0][1] != sg[1][1]:
            continue
        along = math.dist(*sg)
        for ref, bs in real.items():
            if ref.startswith("#") or any(abs(p[0] - q[0]) < 0.02 and abs(p[1] - q[1]) < 0.02 for p in sg for q in ends.get(ref, ())):
                continue
            for b in bs:
                if b[2] - b[0] < 0.3 or b[3] - b[1] < 0.3:
                    continue
                near_ = (b[0] - WIRE_ROOM, b[1] - WIRE_ROOM, b[2] + WIRE_ROOM, b[3] + WIRE_ROOM)
                inside = (b[0] + 0.2, b[1] + 0.2, b[2] - 0.2, b[3] - 0.2)
                if _through(sg, near_) and not (inside[0] < inside[2] and inside[1] < inside[3] and _through(sg, inside)):
                    span = (min(max(sg[0][0], sg[1][0]), near_[2]) - max(min(sg[0][0], sg[1][0]), near_[0])
                            if sg[0][1] == sg[1][1] else
                            min(max(sg[0][1], sg[1][1]), near_[3]) - max(min(sg[0][1], sg[1][1]), near_[1]))
                    if span > 1.0 and along > 1.0:
                        add("wire_through_part", f"wire {sg[0]}–{sg[1]} runs along the outline of {ref}, less than "
                                                 f"{WIRE_ROOM} mm from it")
                        break


def _pin_lines(s) -> list[tuple]:
    """(pin, ((x, y) at its end, (x, y) at the body)) of every drawn pin on the sheet."""
    out = []
    for _, _, t in s.placed():
        info = SC._sym_summary(t)
        try:
            lib = s.lib_symbol_tree(info["lib_id"])
            ends = SC._pin_positions(s, t)
        except KeyError:
            continue
        for lp, p in zip(SC._lib_pins(lib, info["unit"]), ends):
            ox, oy = p["outward"]
            out.append((p["pin"], ((p["x_mm"], p["y_mm"]), (p["x_mm"] - ox * lp["length"], p["y_mm"] - oy * lp["length"]))))
    return out


def _pin_texts(s) -> list[tuple]:
    """(pin, "number" | "name", box) of every pin number and pin name KiCad draws on the sheet.
    A number stands at the middle of its pin, above a level pin and to the left of an upright one.
    A name stands inside the body, starting the symbol's pin-name offset past the pin's inner end and
    centred on the pin's line; with an offset of 0 it stands on the pin where the number would, and
    the number goes to the other side. Hidden pins, hidden names or numbers and the name "~" draw
    nothing. Compared with the plotted ink in tests."""
    out = []
    for _, _, t in s.placed():
        info = SC._sym_summary(t)
        try:
            lib = s.lib_symbol_tree(SC._lib_key(t))
            ends = SC._pin_positions(s, t)
        except KeyError:
            continue
        pn, pnum = S.first(lib, "pin_names"), S.first(lib, "pin_numbers")

        def hidden(node):
            h = S.first(node, "hide") if node else None
            return bool(h and (len(h) == 1 or str(h[1]) == "yes")) or bool(node and "hide" in node[1:])
        off = S.first(pn, "offset") if pn else None
        offset = float(off[1]) if off else 0.508
        raw = [p for sub in S.find(lib, "symbol") for p in S.find(sub, "pin")]
        by_num = {}
        for p in raw:
            num = S.first(p, "number")
            if num:
                by_num.setdefault(str(num[1]), p)
        for lp, e in zip(SC._lib_pins(lib, info["unit"]), ends):
            node = by_num.get(str(lp["number"]))
            if node is None or hidden(node) or "hide" in [str(x) for x in node[1:4]]:
                continue
            x, y = e["x_mm"], e["y_mm"]
            ox, oy = e["outward"]
            ln = lp["length"]
            ix, iy = x - ox * ln, y - oy * ln                      # the pin's inner end, at the body
            mx, my = (x + ix) / 2, (y + iy) / 2
            level = oy == 0
            nsize = _font(S.first(node, "number") or [])
            asize = _font(S.first(node, "name") or [])
            name = str(lp["name"])
            show_name = bool(name) and name != "~" and not hidden(pn) and not _hidden(S.first(node, "name") or [])
            show_num = bool(str(lp["number"])) and not hidden(pnum) and not _hidden(S.first(node, "number") or [])

            def on_pin(text, size, far):     # centred on the pin, on its upper / left side or the other
                w = text_width(text, size)
                lo, hi = (0.52, 0.52 + size) if not far else (-0.52 - size, -0.52)
                if level:
                    return (mx - w / 2, y - hi, mx + w / 2, y - lo)
                return (x - hi, my - w / 2, x - lo, my + w / 2)
            if show_num and ln > 0:
                out.append((e["pin"], "number", on_pin(str(lp["number"]), nsize, far=show_name and offset == 0)))
            if show_name:
                if offset == 0:
                    if ln > 0:
                        out.append((e["pin"], "name", on_pin(name, asize, far=False)))
                else:
                    w, g = text_width(name, asize), offset + 0.2
                    a0, a1 = (g, g + w)                              # along the pin's inward direction
                    if level:
                        xs = sorted((ix - ox * a0, ix - ox * a1))
                        out.append((e["pin"], "name", (xs[0], y - asize / 2, xs[1], y + asize / 2)))
                    else:
                        ys = sorted((iy - oy * a0, iy - oy * a1))
                        out.append((e["pin"], "name", (x - asize / 2, ys[0], x + asize / 2, ys[1])))
    return out


def _page(text: str, bodies: dict, segs: list, texts: list, add) -> None:
    """Things inside the title block or on / outside the frame, one finding per part or label."""
    pg = page(text)
    frame, title = pg["frame"], pg["title_block"]
    things: dict = {}
    for ref, bs in bodies.items():
        things.setdefault(ref if not ref.startswith("#") else "a power symbol", []).extend(bs)
    for ref, field, box in texts:
        things.setdefault(ref if field == "label" else (ref if not ref.startswith("#") else "a power symbol"), []).append(box)
    wires = [(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])) for a, b in segs]
    if wires:
        things["wires"] = wires
    inside = sorted(n for n, bs in things.items()
                    if any(b[0] < title[2] and title[0] < b[2] and b[1] < title[3] and title[1] < b[3] for b in bs))
    out = sorted(n for n, bs in things.items()
                 if any(b[0] < frame[0] or b[1] < frame[1] or b[2] > frame[2] or b[3] > frame[3] for b in bs))
    if inside:
        add("in_title_block", f"{', '.join(inside)}: drawn inside the title block of the {pg['paper']} page "
                              f"(x {title[0]:g}-{title[2]:g}, y {title[1]:g}-{title[3]:g} mm); keep that corner clear")
    if out:
        add("outside_frame", f"{', '.join(out)}: on or outside the frame of the {pg['paper']} page "
                             f"({frame[0]:g} mm inside the paper's edge)")


class _Sized(str):
    """A label's text that remembers its font size (1.27 mm unless the label says otherwise)."""
    size = 1.27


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
            text = _Sized(str(lb[1]))
            text.size = _font(lb)
            labels.append((head, text, _k(at[1], at[2]), round(float(at[3]) if len(at) > 3 else 0) % 360))
    return segs, labels


def _shapes(bodies: dict) -> list:
    return [(ref, (l - 0.2, t - 0.2, r + 0.2, b + 0.2)) for ref, bs in bodies.items() for l, t, r, b in bs]


def _reading_room(box, room):
    """The box with `room` added at its two ends, along the way it reads. Across the line a text only
    has to clear what it actually touches: labels on neighbouring 2.54 mm rows are ordinary, while
    a text that runs up to another one, or to a wire's end, reads as one with it."""
    if box[2] - box[0] >= box[3] - box[1]:
        return (box[0] - room, box[1], box[2] + room, box[3])
    return (box[0], box[1] - room, box[2], box[3] + room)


def label_claimer(s: SC.Sch, room: float | None = None):
    """For drawing new labels on sheet `s` (as saved): claim(head, text, (x, y), angle) is True,
    and keeps that box for later claims, when the label's text would pass the drawing check here:
    no other text, label, body, foreign wire or foreign pin in its box, none within the style's
    text_room of its ends, and the page's frame and title block clear."""
    from .style import load
    if room is None:
        room = load(str(s.path))["text_room"]
    tree = s.tree
    segs, labels = _wires_and_labels(tree)
    taken = [b for _, _, b in _text_boxes(tree) + _label_boxes(labels)]
    taken += [b for _, _, b in _pin_texts(s)]                  # pin numbers and names are texts too
    for nc in S.find(tree, "no_connect"):
        at_ = S.first(nc, "at")
        taken.append((float(at_[1]) - 0.64, float(at_[2]) - 0.64, float(at_[1]) + 0.64, float(at_[2]) + 0.64))
    bodies = [b for _, b in _shapes(R.body_boxes(str(s.path)))]
    pins = [sg for _, sg in _pin_lines(s)]
    pg = page(s.text)

    def claim(head: str, text: str, at: tuple, ang: int) -> bool:
        box = _label_boxes([(head, text, at, ang)])[0][2]
        wide = _reading_room(box, room)
        if any(_overlap(wide, b, EDGE) for b in taken) or any(_overlap(box, b) for b in bodies):
            return False
        if any(_seg_in_box(sg, wide) and not _on_seg(at, sg, 0.02) for sg in segs + pins):
            return False
        f, t = pg["frame"], pg["title_block"]
        if box[0] < f[0] or box[1] < f[1] or box[2] > f[2] or box[3] > f[3] or _overlap(box, t):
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
    st = load(schematic_path)
    found = [i for f in files for i in _sheet(f, float(clearance_mm), st["flow"], st["flow_share"], st["max_crossings"],
                                                  st["decap_max"], st["text_room"])]
    off = switched_off(st)
    kinds_off = {k for name in off for k in BY_NAME[name].kinds}
    issues = [i for i in found if i["kind"] not in kinds_off and i["kind"] not in HINTS]
    return {"passed": not issues, "issues": issues,
            # hints: worth a look, never a failure (a pull-up drawn on a label by hand is ordinary)
            "hints": [i for i in found if i["kind"] in HINTS and i["kind"] not in kinds_off],
            # rules the project turned off: not judged, so neither passed nor failed
            "off": [{"rule": name, "why": "off by your settings (kicad_mcp_style.json)",
                     "findings_not_judged": sum(1 for i in found if i["kind"] in BY_NAME[name].kinds)} for name in off],
            "notes": notes(st)}
