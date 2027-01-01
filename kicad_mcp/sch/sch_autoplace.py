"""Automatic schematic layout: which part belongs to which pin, then every part, wire, name and sign at its place.

1. Heads and what hangs on them. Chips, connectors, crystals and anything with more than two ends head a block. Every other
   part hangs on the pin it serves: a part on a signal at that pin, a capacitor between a rail and ground at a supply pin on
   that rail (shared out, one pin after the other), an LED after its resistor on the resistor's pin.
2. Each head is drawn with all that hangs on it (sch_compose.Sheet), every box and wire a set gap from the rest; where the
   pins stand too close for that, on a longer copy of its symbol (symbol_stretch).
3. The blocks are placed where their nets come out shortest and run the flow's way, on the smallest page that holds them
   (sch_compose.Packing), and names that stand near one another become wires (sch_compose.Joiner).
4. The drawing is read back (nets_kept) before it is written: a net that differs from what was asked stops it.

It owns the drawing of the sheet: wires, junctions, local labels, no-connects and power symbols
that were there are removed first, so running it again gives the same sheet.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from types import SimpleNamespace

from . import nets_kept
from . import schematic as SC
from ..kicad import sexpr as S
from ..kicad.files import held_back
from . import sch_router as R
from .symbol_stretch import name_of, origin, stretched
from ..app import mcp
from ..kicad.sexpr import NEAR
from .sch_drawing_check import _DRIVES, _GROUND as _CHECK_GROUND
from .sch_power import ANCHOR_PREFIXES, ref_prefix

G = SC.GRID


class Spacing:
    """Every distance the layout keeps, in mm (defaults give a clean, even look).
    clearance: gap between part outlines; text_clearance: margin round reference/value text;
    pin_lane: free run in front of each IC/connector pin; sat_lane: the same for small parts;
    block_gap: gap between blocks; margin: page border; label_length: a wire longer than this
    becomes a pair of net labels (0: never)."""
    FIELDS = (("clearance", 5.08, 0, 50.8), ("text_clearance", 1.27, 0, 25.4), ("pin_lane", 5.08, 0, 50.8),
              ("sat_lane", 2.54, 0, 50.8), ("block_gap", 12.7, 0, 101.6), ("margin", 25.4, 0, 101.6),
              ("label_length", 63.5, 0, 2000))

    def __init__(self, **kw):
        for name, default, lo, hi in self.FIELDS:
            v = kw.pop(name, None)
            if v is None:
                v = default
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
                raise ValueError(f"{name} must be a number of mm from {lo} to {hi}, got {v!r}")
            setattr(self, name, float(v))
        if kw:
            raise ValueError(f"unknown spacing setting(s): {sorted(kw)}")

    @property
    def clear(self):  # each outline grows by half the gap
        return self.clearance / 2


DEFAULT = Spacing()
_CRYSTALS = frozenset({"Y", "X", "XT", "XTAL"})
_GROUND = re.compile(r"GND|VSS|VEE|0V|COM|RTN", re.I)


def _snap(v: float) -> float:
    return round(round(v / G) * G, 4)


# ----------------------------------------------------------------------------- parts
class _Part:
    def __init__(self, sch, t):
        info = SC._sym_summary(t)
        self.ref, self.unit, self.lib_id = info["ref"], info["unit"], info["lib_id"]
        self.value = info["value"] or ""
        self.rot, self.mirror = info["rotation_deg"], info["mirror"]
        self.uuid = (S.first(t, "uuid") or [None, None])[1]
        self.made_from, self.cuts = origin(sch, self.lib_id), ()
        try:                        # a longer copy goes back to what it was made from
            self.base = SC._resolve_symbol(self.made_from, sch.path.parent) if self.made_from != self.lib_id else None
        except (KeyError, FileNotFoundError):
            self.made_from, self.base = self.lib_id, None
        self.lib = S.parse(self.base) if self.base else sch.lib_symbol_tree(SC._lib_key(t))
        self.text = self.base or sch.lib_symbol_text(SC._lib_key(t))
        self.units = len({m.group(1) for m in re.finditer(r'\(symbol "[^"]*_([1-9]\d*)_\d+"', self.text)})
        self.libpins = SC._lib_pins(self.lib, self.unit)
        self._pins: dict = {}
        self.numbers = [p["number"] for p in self.libpins]
        total = len({p["number"] for u in range(1, 9) for p in SC._lib_pins(self.lib, u)})
        self.anchor = total >= 5 or ref_prefix(self.ref) in ANCHOR_PREFIXES
        self.key = (self.ref, self.unit)
        self.near = SC._prop(t, NEAR) or ""     # "REF.number" of the pin it belongs at, where the user said so

    def stretch(self, cuts) -> None:
        """Draw the part with more room between its pins (symbol_stretch), or as it was for no cuts."""
        self.cuts = tuple(cuts)
        text = stretched(self.text, cuts, name_of(self.made_from, self.ref), self.made_from) if cuts else self.text
        self.lib = S.parse(text)
        self.libpins = SC._lib_pins(self.lib, self.unit)
        self._pins: dict = {}

    def pins(self):
        return [f"{self.ref}.{n}" for n in self.numbers]

    def geom(self, rot, mirror):
        """Pin ends {number: (x, y, out)} relative to the origin."""
        if (rot, mirror) not in self._pins:
            pins = {}
            for p in self.libpins:
                x, y = SC._xform(p["x"], p["y"], 0, 0, rot, mirror)
                a = math.radians(p["angle"] + 180)
                ox, oy = SC._xform(math.cos(a), math.sin(a), 0, 0, rot, mirror)
                pins[p["number"]] = (x, y, (round(ox), round(oy)))
            self._pins[rot, mirror] = pins
        return self._pins[rot, mirror]


# ----------------------------------------------------------------------------- validation
def _rail_symbol(sch, rail: str, own: dict) -> str:
    """The library id of the power symbol to draw for a rail: KiCad's own of that name, else the one the sheet had for it (`own`)."""
    lib_id = rail if ":" in rail else f"power:{rail}"
    try:
        blk = S.parse(SC._resolve_symbol(lib_id, sch.path.parent))
    except Exception as e:
        if rail in own:
            return own[rail]
        raise ValueError(f"{rail!r} is not a power symbol (looked for {lib_id})") from e
    if S.first(blk, "power") is None:
        raise ValueError(f"{lib_id} is not a power symbol")
    return lib_id


def _check(schematic_path, nets, power, no_connect, anchors, seed, own=None):
    path = Path(schematic_path) if isinstance(schematic_path, str) else None
    if path is None:
        raise ValueError("schematic_path must be a path to a .kicad_sch file")
    if not path.exists():
        raise FileNotFoundError(f"No schematic at {schematic_path}")
    if path.is_dir():
        raise IsADirectoryError(f"{schematic_path} is a folder, not a .kicad_sch file")
    sch = SC.Sch(schematic_path)
    if not sch.text.lstrip().startswith("(kicad_sch"):
        raise ValueError(f"{schematic_path} is not a KiCad schematic")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if nets is None:
        raise ValueError("nets is required: {net name: [pin, pin, ...]} (use {} when only power is wired)")
    if not isinstance(nets, dict):
        raise ValueError("nets must be an object {net name: [pin, pin, ...]}")
    if nets:
        R._check_nets(nets, own is not None)
    power = {} if power is None else power
    if not isinstance(power, dict):
        raise ValueError("power must be an object {rail: [pin, ...]}, e.g. {'GND': ['U1.2']}")
    no_connect = [] if no_connect is None else no_connect
    if not isinstance(no_connect, list) or not all(isinstance(p, str) for p in no_connect):
        raise ValueError("no_connect must be a list of pins like ['U1.4']")
    anchors = {} if anchors is None else anchors
    if not isinstance(anchors, dict):
        raise ValueError("anchors must be an object {ref: [x_mm, y_mm]}")
    for ref, xy in anchors.items():
        if not (isinstance(xy, (list, tuple)) and len(xy) == 2 and
                all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in xy)):
            raise ValueError(f"anchors[{ref!r}] must be [x_mm, y_mm] numbers")
        if not 0 <= xy[0] <= 1189 or not 0 <= xy[1] <= 841:
            raise ValueError(f"anchors[{ref!r}] is off the largest sheet")
    for rail, pins in power.items():
        if not isinstance(rail, str) or not R._NAME_OK.fullmatch(rail) or " " in rail and own is None:
            raise ValueError(f"Bad rail name {rail!r}")
        if not isinstance(pins, list) or not pins or not all(isinstance(p, str) and "." in p for p in pins):
            raise ValueError(f"power[{rail!r}] must be a non-empty list of pins")
        _rail_symbol(sch, rail, own or {})
    seen: dict = {}
    for where, groups in (("net", nets), ("rail", power)):
        for name, pins in groups.items():
            for p in pins:
                if p in seen:
                    raise ValueError(f"Pin {p} is in both {seen[p]} and {where} {name}")
                seen[p] = f"{where} {name}"
    for p in no_connect:
        if p in seen:
            raise ValueError(f"Pin {p} is marked no-connect but is in {seen[p]}")
        seen[p] = "no_connect"
    parts = [_Part(sch, t) for _, _, t in sch.placed() if not (SC._prop(t, "Reference") or "").startswith("#")]
    have = {p for part in parts for p in part.pins()}
    for p in seen:
        if p not in have:
            raise KeyError(f"No pin {p!r} on this sheet")
    for part in parts:
        for lp in part.libpins:
            if seen.get(q := f"{part.ref}.{lp['number']}", "no_connect") != "no_connect":
                SC._joinable(q, lp)
    sch.asked = seen
    refs = {part.ref for part in parts}
    for ref in anchors:
        if ref not in refs:
            raise KeyError(f"anchors: no part {ref!r} on this sheet")
    return sch, nets, power, no_connect, anchors, parts


# ----------------------------------------------------------------------------- placement
def _ground_net(hit) -> bool:
    """(net, is a rail) of a pin: a ground, by its symbol or, for one without (GNDPLL0), by what the drawing check goes by."""
    return bool(hit) and bool(_GROUND.search(hit[0]) if hit[1] else any(g in hit[0].upper() for g in _CHECK_GROUND))


def _is_conn(part) -> bool:
    return bool(re.match(r"(J|P|CN)\d", part.ref))


def _facing(part, want):
    """(rot, mirror) for a part whose pins all leave on one side, so they point `want`; else None."""
    for rot, mir in ((0, None), (0, "y"), (180, None), (90, None), (270, None)):
        pins = part.geom(rot, mir)
        outs = {o for _, _, o in pins.values()}
        if outs == {want}:
            return rot, mir
    return None


def _near(s, by_ref, pin_net):
    """Satellite s's attachment to the pin its Near field names, when that is an anchor's and on a net with s."""
    ref, _, num = s.near.partition(".")
    q, hit = by_ref.get((ref, num)), pin_net.get(s.near)
    own = next((n for n in s.numbers if hit and pin_net.get(f"{s.ref}.{n}") == hit), None)
    if q is None or own is None or len(q.numbers) < 2:       # a lone pad is no part to serve
        return None
    rest = [pin_net.get(f"{s.ref}.{m}") for m in s.numbers if m != own]
    shunt = len(rest) == 1 and _ground_net(rest[0]) and not _ground_net(hit)
    return ("decap" if shunt else "series"), q.key, num, own


def _attach(parts, nets, power):
    """Who serves whom: satellite key -> (mode, parent key, parent pin number, own pin number)."""
    pin_net = {}
    for name, pins in nets.items():
        for p in pins:
            pin_net[p] = (name, False)
    for rail, pins in power.items():
        for p in pins:
            pin_net[p] = (rail, True)
    by_key = {p.key: p for p in parts}
    anchors = [p for p in parts if p.anchor]
    if not anchors and parts:
        deg = {p.key: sum(1 for q in p.pins() if q in pin_net) for p in parts}
        best = max(parts, key=lambda p: (deg[p.key], -parts.index(p)))
        best.anchor = True
        anchors = [best]
    on_net: dict = {}
    for p in parts:
        for n in p.numbers:
            hit = pin_net.get(f"{p.ref}.{n}")
            if hit:
                on_net.setdefault(hit, []).append((p.key, n))
    att = {}
    served: dict = {}  # (anchor key, pin) -> satellites hung on it
    sats = [p for p in parts if not p.anchor]
    kinds = {(p.key, lp["number"]): lp["type"] for p in parts for lp in p.libpins}
    by_ref = {(p.ref, n): p for p in anchors for n in p.numbers}
    for s in sats:
        best = _near(s, by_ref, pin_net)
        if best:
            att[s.key] = best
            served[best[1:3]] = served.get(best[1:3], 0) + 1
            continue
        shared: dict = {}
        for n in s.numbers:
            hit = pin_net.get(f"{s.ref}.{n}")
            if hit and not hit[1]:
                for k, an in on_net[hit]:
                    if by_key[k].anchor:
                        shared.setdefault(k, set()).add(hit[0])
        for n in s.numbers:
            hit = pin_net.get(f"{s.ref}.{n}")
            if hit and not hit[1]:
                for k, an in on_net[hit]:
                    if by_key[k].anchor:
                        # most shared nets, then an IC over a connector (feedback and input parts
                        # belong to the chip), then sheet order
                        others = [pin_net.get(f"{s.ref}.{m}") for m in s.numbers if m != n]
                        two = len(s.numbers) == 2 and others[0]
                        # (a part to ground hangs by its other end)
                        c = (bool(two and _ground_net(hit) and not _ground_net(others[0])),
                             ref_prefix(s.ref) == "C" and ref_prefix(k[0]) not in _CRYSTALS, -len(shared[k]),
                             _is_conn(by_key[k]), parts.index(by_key[k]), an)
                        if best is None or c < best[0]:
                            shunt = two and _ground_net(others[0]) and not _ground_net(hit)
                            best = (c, ("decap" if shunt else "series", k, an, n))
        if best is None:
            rails = [(pin_net[f"{s.ref}.{n}"][0], n) for n in s.numbers if pin_net.get(f"{s.ref}.{n}", (0, False))[1]]
            # only what stands between a supply and ground belongs at a chip's supply pin; a lamp on the rail, or a test
            # pad, is a line of its own
            supply = [(r, n) for r, n in rails if not _GROUND.search(r)] if any(_GROUND.search(r) for r, _ in rails) else []
            for r, n in supply:
                for k, an in on_net.get((r, True), []):
                    if by_key[k].anchor:
                        # caps on a rail are shared out over its chips' supply pins: a chip's power input
                        # before a pin only tied to the rail, the one with the fewest caps so far, then sheet order
                        c = (kinds.get((k, an)) != "power_in", served.get((k, an), 0), parts.index(by_key[k]), an)
                        if best is None or c < best[0]:
                            best = (c, ("decap", k, an, n))
        if best:
            att[s.key] = best[1]
            served[(best[1][1], best[1][2])] = served.get((best[1][1], best[1][2]), 0) + 1
    changed = True
    while changed:  # chains: a satellite tied only to other satellites follows them
        changed = False
        for s in sats:
            if s.key in att:
                continue
            for n in s.numbers:
                hit = pin_net.get(f"{s.ref}.{n}")
                if not hit or hit[1]:
                    continue
                for k, an in on_net[hit]:
                    if k != s.key and k in att and not by_key[k].anchor:
                        # by its other end; one that hangs on this net itself is a neighbour, not a parent
                        host = att[k][1:3] if att[k][3] == an else (k, an)
                        att[s.key] = ("series", *host, n)
                        changed = True
                        break
                if s.key in att:
                    break
    return att, pin_net


def _heads(parts, nets, power) -> tuple[dict, list]:
    """Who hangs on whom, and the parts that head a block: every part with more than two ends, the crystals and plugs,
    and of parts that hang on none of these the one with most to say in each group."""
    from .sch_compose import straight
    for p in parts:
        p.anchor = p.anchor or not straight(p) or ref_prefix(p.ref) in _CRYSTALS
    while True:
        att, pin_net = _attach(parts, nets, power)
        loose = [p for p in parts if not p.anchor and p.key not in att]
        joined = [p for p in loose if any(q in pin_net for q in p.pins())]
        if not joined:
            break
        busy = {p.key: sum(len(nets.get(pin_net[q][0], ())) for q in p.pins() if q in pin_net and not pin_net[q][1])
                for p in joined}
        max(joined, key=lambda p: (busy[p.key], -parts.index(p))).anchor = True
    for p in loose:
        p.anchor = True
    return att, [p for p in parts if p.anchor]


def _ties(sheet, heads, anchors):
    """The crystals that can be drawn right at their chip: both its nets go to neighbouring pins on one side of it, which
    carry nothing else. (chip key, (crystal key, {chip pin: crystal pin}))."""
    for c in heads:
        if ref_prefix(c.ref) not in _CRYSTALS or c.ref in anchors:
            continue
        ends = {n: sheet.on[q] for n, q in zip(c.numbers, c.pins()) if q in sheet.on}
        if len(ends) != 2 or len(set(ends.values())) != 2 or any(net in sheet.port for net in ends.values()) or any(
                sheet.role(k, q) != "down" for n in c.numbers for k, q in sheet.hung.get((c.key, n), ())):
            continue
        for chip in heads:
            here = {n: m for n, q in zip(chip.numbers, chip.pins()) for m, net in ends.items() if sheet.on.get(q) == net}
            if chip is c or _is_conn(chip) or len(here) != 2 or len(set(here.values())) != 2 or any(
                    sheet.hung.get((chip.key, n)) for n in here):
                continue
            row = [st["pins"] for st in sheet.stems(sheet.shape(chip, chip.rot, chip.mirror)) if st["out"][1] == 0]
            at = [i for i, ps in enumerate(row) if set(ps) & set(here)]
            outs = {sheet.shape(chip, chip.rot, chip.mirror).pins[n][2] for n in here}
            if len(at) == 2 and at[1] == at[0] + 1 and len(outs) == 1 and all(len(row[i]) == 1 for i in at):
                yield chip.key, (c.key, here)
                break


def _face(sheet, p, want) -> bool:
    """Turn a one-sided part so its pins point `want`; whether that changed it."""
    f = _facing(p, want)
    if f is None or f == (p.rot, p.mirror):
        return False
    p.rot, p.mirror = f
    return True


def _arrange(parts, nets, power, no_connect, ports, names, sp, signs, anchors, st, flags=(), ways_out=()):
    """Every part, wire, label and sign of the sheet at its place: (drawing, paper, how many blocks, {net: all by wire})."""
    from . import sch_compose as C
    from .style import FLOWS
    att, heads = _heads(parts, nets, power)
    by_key = {p.key: p for p in parts}
    for p in heads:
        if p.ref in anchors:
            continue
        p.rot, p.mirror = 0, None           # upright, as drawn in the library
    for ref in anchors:         # a part pinned in place heads its own block, so nothing else can move it
        for p in parts:
            if p.ref == ref and not p.anchor:
                p.anchor = True
                heads.append(p)
                att.pop(p.key, None)
    sheet = C.Sheet(parts, nets, power, no_connect, ports, names, sp, signs, st["wire_gap"], st["decap_max"], st["max_bends"])
    for s in parts:
        if s.key in att and not s.anchor:
            _, parent, num, own = att[s.key]
            sheet.hung.setdefault((parent, num), []).append((s.key, own))
    for chip, tied in _ties(sheet, heads, anchors):
        sheet.ties.setdefault(chip, []).append(tied)
    kept = {tied[0] for v in sheet.ties.values() for tied in v}      # drawn at their chips
    flow = FLOWS.get(st["flow"]) or (1, 0)
    plugs = [p for p in heads if _is_conn(p) and p.ref not in anchors]
    made = {sheet.rail[f"{p.ref}.{lp['number']}"] for p in parts if not _is_conn(p) for lp in p.libpins
            if lp["type"] == "power_out" and f"{p.ref}.{lp['number']}" in sheet.rail}

    def feeds(p):
        return any((r := sheet.rail.get(q)) and not signs[r][2] and r not in made for q in p.pins())
    for p in plugs:             # a plug faces the circuit: the way the signals run, to begin with
        _face(sheet, p, flow if flow[0] else (1, 0))
    drawn = {}
    for p in heads:
        if p.key in kept:
            continue
        drawn[p.key], lost = C.best_block(sheet, p)
        for n, d in enumerate(lost):
            drawn[(*p.key, n)] = d
    alone = [k for k, d in drawn.items() if len(d.parts) == 1 and k in by_key and k[0] not in anchors
             and not any(q in sheet.on for q in by_key[k].pins())]
    if flags:                   # the marks that tell ERC a net is fed: a row of their own, each with its net's sign or name
        drawn[("flags", 0)] = C.row_of([sheet.fed(q) for q in flags], sp.clearance)
    if ways_out:                # and so the further names that nets have for other sheets
        drawn[("ways out", 0)] = C.row_of([sheet.way_out(*w) for w in ways_out], sp.clearance)
    if len(alone) > 1:          # mounting holes and test pads that lead nowhere on this sheet: one tidy row
        rows = C.row_of([drawn.pop(k) for k in alone], sp.clearance)
        drawn[("row", 0)] = rows
    typ = {f"{p.ref}.{lp['number']}": lp["type"] for p in parts for lp in p.libpins}
    hops = [(a, b) for ps in [*nets.values(), *power.values()] for a in ps for b in ps if typ.get(a) in _DRIVES and typ.get(b) == "input"]

    def pack():
        fixed = {}
        for k, d in drawn.items():
            if k[0] in anchors and k in d.parts:
                x, y = anchors[k[0]]
                fixed[k] = (round(_snap(x - d.parts[k][0]), 4), round(_snap(y - d.parts[k][1]), 4))
        entries = {p.key for p in plugs if feeds(p)} | ({("row", 0)} if any(
            feeds(by_key[k]) and by_key[k].made_from.startswith("Connector") for k in alone) else set())
        entries &= set(drawn)
        return C.Packing(drawn, nets, sp, hops, entries, fixed, FLOWS.get(st["flow"])).pack()
    at, paper = pack()
    # any other plug faces where its nets went; the first guess was the flow's way
    where = {q: (x + at[k][0], y + at[k][1]) for k, d in drawn.items() for q, (x, y) in d.pins.items()}
    turned = False
    for p in plugs:
        if feeds(p):        # power comes in by it: it stands where the flow starts, and all the rest is ahead
            continue
        way = [where[o][0] - where[q][0] for q in p.pins() if q in sheet.on for o in sheet.nets[sheet.on[q]]
               if o in where and o not in drawn[p.key].pins]
        if way and _face(sheet, p, (1, 0) if sum(way) > 0 else (-1, 0)):
            drawn[p.key], lost = C.best_block(sheet, p)
            for k in [k for k in drawn if k[:2] == p.key and len(k) > 2]:
                del drawn[k]
            for n, d in enumerate(lost):
                drawn[(*p.key, n)] = d
            turned = True
    if turned:
        at, paper = pack()
    whole = C.Drawing()
    for k, d in drawn.items():
        whole.add(d, *at[k])
    lost = [p.ref for p in parts if p.key not in whole.parts]
    if lost:
        raise RuntimeError(f"the layout left out {', '.join(lost)}")
    C.Joiner(sheet, whole, sp.label_length or 1e9, st["max_detour"], st["max_bends"]).run()
    return whole, paper, len(drawn), _wired(whole, nets)


def _wired(d, nets) -> dict:
    """{net: whether its pins on the sheet are all joined by wire}, for the nets that join two or more."""
    from .sch_compose import joined
    out = {}
    for net, ps in nets.items():
        spots = {d.pins[q] for q in ps}
        if len(ps) > 1:
            got = [d.box[i] for i in joined(d, net, [min(spots)])]
            out[net] = len(spots) == 1 or all(any(l - 0.01 <= x <= r + 0.01 and t - 0.01 <= y <= b + 0.01 for l, t, r, b in got)
                                              for x, y in spots)
    return out


# ----------------------------------------------------------------------------- writing
WIRING = ("wire", "junction", "label", "no_connect", "global_label", "hierarchical_label")   # what a layout draws itself


def strip(text: str, heads) -> tuple[str, int]:
    """The sheet's text without its blocks of these kinds, and how many there were."""
    spans = []
    for h in heads:
        spans += list(S.top_level_blocks(text, h))
    for s, e in sorted(spans, reverse=True):
        ls = text.rfind("\n", 0, s) + 1
        le = e + 1 if text[e:e + 1] == "\n" else e
        if text[ls:s].strip() == "":
            s, e = ls, le
        text = text[:s] + text[e:]
    return text, len(spans)


def _rewrite_symbol(blk: str, it) -> str:
    blk = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)", f"(at {S.fmt(it.x)} {S.fmt(it.y)} {S.fmt(it.rot)})", blk, count=1)
    head_end = blk.find("(property")
    head, tail = blk[:head_end], blk[head_end:]
    head = re.sub(r"\s*\(mirror [xy]\)", "", head)
    if it.mirror in ("x", "y"):
        head = re.sub(r"(\(at [^()]*\))", rf"\1\n\t\t(mirror {it.mirror})", head, count=1)
    blk = head + tail
    props = list(S.top_level_blocks(blk, "property"))
    for s, e in reversed(props):
        pt = blk[s:e]
        name = S.parse(pt)[1]
        if name in it.spots:
            x, y = it.spots[name]
            ang = 90 if round(it.rot) % 180 == 90 else 0
            pt = re.sub(r"\s*\(justify[^()]*\)", "", pt)
        else:
            x, y, ang = it.x, it.y, 0
        pt = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)", f"(at {S.fmt(x)} {S.fmt(y)} {S.fmt(ang)})", pt, count=1)
        blk = blk[:s] + pt + blk[e:]
    return blk


def _whose_label(kind: str, name: str, pins: list, asked: dict) -> str | None:
    """Which of the pins on one point the label belongs to, by what is asked of each ({pin: 'net B', 'rail GND',
    'no_connect'}): one on the net of the label's name, else one that is not on a rail of another name. Still pins of
    different nets: only the user knows."""
    pool = [p for p in pins if asked.get(p) in (f"net {name}", f"rail {name}")] \
        or [p for p in pins if asked.get(p) != "no_connect" and not asked.get(p, "").startswith("rail ")] \
        or [p for p in pins if asked.get(p) != "no_connect"] or pins
    if len({asked.get(p, p) for p in pool}) > 1:
        raise ValueError(f"the {kind} label {name!r} lies where pins of different nets meet: "
                         + ", ".join(f"{p} ({asked.get(p, 'in no net given')})" for p in pool)
                         + ". Move these parts apart (move_schematic_symbol), or take the label off and put it back "
                           "afterwards with label_pin")
    return pool[0] if pool else None


def _port_labels(sch):
    """Global / hierarchical labels touching a pin: (kind, text, shape, pin)."""
    m = R._Model(sch, by_name=False)
    tree = sch.tree
    out = []
    stub_ends: dict = {}
    for w in S.find(tree, "wire"):
        pts = [(R._c(float(q[1])), R._c(float(q[2]))) for q in S.find(S.first(w, "pts"), "xy")]
        if len(pts) == 2:
            stub_ends.setdefault(pts[0], set()).add(pts[1])
            stub_ends.setdefault(pts[1], set()).add(pts[0])
    for kind, head in (("global", "global_label"), ("hierarchical", "hierarchical_label")):
        for lb in S.find(tree, head):
            at = S.first(lb, "at")
            cell = (R._c(float(at[1])), R._c(float(at[2])))
            comp = m.comp(("C", cell))
            # the pin the label was put on: stray wire (or parts piled on one point) may join it to
            # other pins too, so first the pin whose straight stub reaches the label, then the nearest
            # label_pin draws a stub wire from the pin to the label: a pin at the far end of a wire
            # ending at the label is the one it was put on, even when parts piled on one point
            # put other pins on the label itself
            def ray(info):
                if info["cell"] in stub_ends.get(cell, ()):
                    return -1
                (px, py), (ox, oy) = info["cell"], info["out"]
                return next((k for k in range(0, 5) if (px + ox * k, py + oy * k) == cell), 9)
            def aside(info):      # 0: the label lies straight out of the pin, as label_pin puts it
                (px, py), (ox, oy) = info["cell"], info["out"]
                dx, dy = cell[0] - px, cell[1] - py
                return 0 if dx * oy == dy * ox and dx * ox + dy * oy >= 0 else 1
            touching = [((ray(info), abs(info["cell"][0] - cell[0]) + abs(info["cell"][1] - cell[1]), aside(info)), p)
                        for p, info in sorted(m.pins.items()) if m.comp(info["node"]) == comp]
            best = min(touching)[0] if touching else None
            pin = _whose_label(kind, str(lb[1]), [p for k, p in touching if k == best], getattr(sch, "asked", {}))
            shape = S.first(lb, "shape")
            if pin:
                out.append((kind, str(lb[1]), str(shape[1]) if shape else "bidirectional", pin))
    return out


@mcp.tool()
def auto_layout_schematic(schematic_path: str, nets: dict, power: dict | None = None,
                          no_connect: list | None = None, anchors: dict | None = None, seed: int = 0,
                          clearance: float | None = None, text_clearance: float | None = None,
                          pin_lane: float | None = None, sat_lane: float | None = None,
                          block_gap: float | None = None, margin: float | None = None,
                          label_length: float | None = None, ground_symbol: str | None = None) -> dict:
    """Lay out a whole sheet automatically. Add the parts first (add_symbol, anywhere), then give the
    connections: nets {'VOUT': ['U1.5', 'R1.1']}, power {'GND': ['U1.2', 'C1.2'], '+3V3': [...]},
    no_connect ['U1.4'], optionally anchors {'U1': [x_mm, y_mm]} to pin parts in place.
    Every small part goes beside the pin it serves (series parts in line, pull-ups standing, decoupling caps hanging off
    their supply pin, chains continuing), and the blocks are packed where their nets come out shortest. Nothing is drawn on
    anything else, and parts, wires and texts keep the style's gaps (min_clearance, wire_gap, text_gap). A chip whose pins
    stand too close together for that is drawn longer: a copy of its symbol with more room between the pins and nothing else
    changed, kept in the project's library "stretched" (`stretched` lists them). No wire crosses another net's: a net with no
    clear way of at most max_bends turns per end gets a name at each end. Wires, local labels, no-connects and power symbols
    already on the sheet are replaced; global/hierarchical labels stay on their pins. The new sheet's nets are read back
    (KiCad's netlist) before it is written: if one differs from what was asked, nothing is written and the error names the
    pin and both nets. The same when a port label lies where pins of different nets meet, as with parts still piled on one
    point. Same input, same sheet. The looks can't always be held on a crowded sheet: not_ideal lists what the drawing check
    still finds; another spacing, explore_schematic or a move by hand mends it.
    ground_symbol: how GND is drawn: 'earth' (stem and three bars), 'gnd', 'gndref', 'chassis' or a
    power lib_id; the net stays GND. Every spacing and the ground symbol default to the project's
    style (get_schematic_style / set_schematic_style); an argument given here wins for this call.
    Spacing (mm, all adjustable): clearance between part outlines (5.08), text_clearance round
    reference/value text (1.27), pin_lane kept free in front of IC/connector pins (5.08), sat_lane in
    front of small-part pins (2.54), block_gap between blocks (12.7), margin to the page edge (25.4),
    label_length: wires longer than this become net-label pairs (63.5; 0 = always draw the wire)."""
    from .style import load as _style
    st = _style(schematic_path) if isinstance(schematic_path, str) and Path(schematic_path).exists() else _style()
    given = dict(clearance=clearance, text_clearance=text_clearance, pin_lane=pin_lane, sat_lane=sat_lane,
                 block_gap=block_gap, margin=margin, label_length=label_length)
    sp = Spacing(**{k: (st[k] if v is None else v) for k, v in given.items()})
    if ground_symbol is None:
        ground_symbol = st["ground_symbol"]
    with held_back():       # the sheet and the library its longer symbols go to: both or neither
        out = lay_out(schematic_path, nets, power, no_connect, anchors, seed, sp, ground_symbol)
        keep_longer(schematic_path)
        from .sch_drawing_check import check_drawing
        here = Path(schematic_path).name
        left = [f"{i['kind']}: {i['what']}" for i in check_drawing(str(schematic_path))["issues"] if i["sheet"] == here]
    return {**out, **({"not_ideal": left[:20], **({"not_ideal_more": len(left) - 20} if len(left) > 20 else {})} if left else {})}


def keep_longer(schematic_path) -> list[str]:
    """The longer symbols of a design's sheets into its own library, after some of its sheets were laid out."""
    from . import hierarchy as H
    from .symbol_stretch import keep
    root = Path(H.project_root(schematic_path))
    sheets = [f for n in H.tree(root) if (f := Path(n["file"])).exists()] if root.exists() else [Path(schematic_path)]
    return keep(Path(schematic_path).parent, dict.fromkeys(sheets))


def lay_out(schematic_path, nets, power=None, no_connect=None, anchors=None, seed=0, sp=None, ground_symbol=None,
            names=(), lone=None, flags=(), rail_symbols=None, ways_out=()) -> dict:
    """auto_layout_schematic at the spacing `sp` (default: the project's style). names: the nets whose name is drawn even
    where a wire alone joins them; lone: {net: pin} names of nets with one pin; flags: pins whose nets get a PWR_FLAG;
    rail_symbols: {rail: library id} of the sheet's own power symbols, for the rails KiCad's library has none for; ways_out:
    [(net or rail, text, global or hierarchical, shape)] of further labels that take a net to other sheets."""
    from .style import load as _style
    from .sch_power import _is_ground, drawn_symbol
    st = _style(schematic_path) if isinstance(schematic_path, str) and Path(schematic_path).exists() else _style()
    sp = sp or Spacing(**{k: st[k] for k, *_ in Spacing.FIELDS})
    sch, nets, power, no_connect, anchors, parts = _check(schematic_path, nets, power, no_connect, anchors, seed, rail_symbols)
    ports = {pin: (kind, name, shape) for kind, name, shape, pin in _port_labels(sch)}
    for name, pin in (lone or {}).items():
        ports.setdefault(pin, ("local", name, ""))
    some = {name: pin for pin, (_, name, _) in ports.items()} | {n: ps[0] for n, ps in [*nets.items(), *power.items()]}
    ways_out = [(some[net], text, kind, shape) for net, text, kind, shape in ways_out]
    signs = {}
    for rail in power:
        lib_id = _rail_symbol(sch, rail, rail_symbols or {})
        if lib_id == (rail_symbols or {}).get(rail):
            signs[rail] = (sch.lib_symbol_tree(lib_id), rail, _is_ground(lib_id), lib_id)
            continue
        value = SC._prop(S.parse(SC._resolve_symbol(lib_id, sch.path.parent)), "Value") or lib_id.split(":")[1]
        lib_id = drawn_symbol(lib_id, value, ground_symbol, schematic_path)
        sch.ensure_lib_symbol(lib_id)
        signs[rail] = (sch.lib_symbol_tree(lib_id), value, _is_ground(lib_id), lib_id)
    if flags:
        from .sch_compose import FED
        sch.ensure_lib_symbol("power:PWR_FLAG")
        signs[FED] = (sch.lib_symbol_tree("power:PWR_FLAG"), "PWR_FLAG", False, "power:PWR_FLAG")
    d, paper, count, wired = _arrange(parts, nets, power, no_connect, ports, names, sp, signs, anchors, st, flags, ways_out)
    _put(sch, d, paper, parts, signs)
    asked = {**nets, **{name: [pin] for name, pin in (lone or {}).items()}}
    nets_kept.check(sch.path, sch.text, asked, {signs[r][1]: ps for r, ps in power.items()},
                    [(kind, name, shape, pin) for pin, (kind, name, shape) in ports.items() if kind != "local"] + [(kind, text, shape, pin) for pin, text, kind, shape in ways_out])
    sch.save()
    return {"placed": len(parts), "blocks": count, "paper": paper, "anchors": sorted({p.ref for p in parts if p.anchor}),
            "wired": sum(wired.values()), "labelled": len(wired) - sum(wired.values()), "power_symbols": len(d.signs), "port_labels": len(ports),
            **({"stretched": longer} if (longer := sorted(p.ref for p in parts if p.cuts)) else {})}


def _put(sch, d, paper, parts, signs) -> None:
    """The drawing into the sheet's text, in place of the one it held."""
    by_key = {p.key: p for p in parts}
    text, _ = strip(sch.text, WIRING)
    for s, e, t in reversed([(s, e, S.parse(text[s:e])) for s, e in S.top_level_blocks(text, "symbol")]):
        ref = SC._prop(t, "Reference") or ""
        if ref.startswith("#"):
            ls = text.rfind("\n", 0, s) + 1
            le = e + 1 if text[e:e + 1] == "\n" else e
            text = text[:ls] + text[le:] if text[ls:s].strip() == "" else text[:s] + text[e:]
            continue
        k = (ref, SC._sym_summary(t)["unit"])
        if k in d.parts:
            x, y, rot, mirror, spots = d.parts[k]
            part = by_key[k]
            lib_id = name_of(part.made_from, part.ref) if part.cuts else part.made_from
            blk = text[s:e]
            if lib_id != part.lib_id:
                blk = re.sub(r"\s*\(lib_name [^()]*\)", "", blk, count=1)
                blk = re.sub(r'\(lib_id "[^"]*"\)', lambda m: f"(lib_id {S.q(lib_id)})", blk, count=1)
            text = text[:s] + _rewrite_symbol(blk, SimpleNamespace(x=x, y=y, rot=rot, mirror=mirror, spots=spots)) + text[e:]
    text = re.sub(r'\(paper "[^"]*"\)', f'(paper "{paper}")', text, count=1)
    sch.text = text
    for part in parts:
        if part.cuts:
            sch.set_lib_symbol(stretched(part.text, part.cuts, name_of(part.made_from, part.ref), part.made_from))
        elif part.made_from != part.lib_id:
            sch.set_lib_symbol(part.text)
    segs, dots = _runs(d)
    out = [SC._wire(sg) for sg in segs] + [SC._junction_block(p) for p in dots]
    for x, y in d.nc:
        out.append(f"(no_connect\n\t\t(at {S.fmt(x)} {S.fmt(y)})\n\t\t(uuid {S.q(SC._uuid())})\n\t)")
    for kind, name, x, y, ang, shape, _ in d.labels:
        blk = SC._label_block(kind, name, x, y, ang)
        out.append(blk.replace("(shape bidirectional)", f"(shape {shape})") if shape else blk)
    out += SC.power_blocks(sch, [(signs[r][3], signs[r][1], x, y) for r, x, y in d.signs])
    sch.insert("\n\t".join(b.strip() for b in out))


def _runs(d) -> tuple[list, list]:
    """The drawing's wires as straight runs, each drawn once, and the points that need a joint's dot."""
    lines: dict = {}
    for a, b, _ in (sg for sg in d.segs if sg[0] != sg[1]):
        flat = abs(a[1] - b[1]) < 1e-6
        lines.setdefault((flat, a[1] if flat else a[0]), []).append(sorted((a[0], b[0]) if flat else (a[1], b[1])))
    runs = []
    for (flat, c), spans in lines.items():
        spans.sort()
        now = list(spans[0])
        for lo, hi in spans[1:] + [[math.inf, math.inf]]:
            if lo <= now[1] + 1e-6:
                now[1] = max(now[1], hi)
            else:
                runs.append(((now[0], c), (now[1], c)) if flat else ((c, now[0]), (c, now[1])))
                now = [lo, hi]
    meet: dict = {}
    points = {p for a, b, _ in d.segs for p in (a, b)} | set(d.pins.values()) | {(x, y) for _, x, y in d.signs}
    ends = list(d.pins.values()) + [(x, y) for _, x, y in d.signs]
    for a, b in runs:
        for p in points:
            if a[1] == b[1] == p[1] and a[0] <= p[0] <= b[0] or a[0] == b[0] == p[0] and a[1] <= p[1] <= b[1]:
                meet[p] = meet.get(p, 0) + (1 if p in (a, b) else 2)
    for p in set(ends):         # pins on one spot are one end
        meet[p] = meet.get(p, 0) + 1
    return runs, sorted(p for p, n in meet.items() if n > 2)
