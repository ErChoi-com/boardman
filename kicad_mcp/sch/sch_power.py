"""Power wiring that reads like a hand-drawn schematic.

- connect_power joins a pin to a same-rail wire or pin close by with a real wire, instead of
  stacking another power symbol next to the last one ("+3V3+3V3+3V3").
- wire_power wires every group of nearby pins on one rail together and gives each group one power
  symbol.
- decouple places a capacitor beside an IC supply pin and wires it in parallel: one side to the
  supply pin, the other to the IC's ground pin (or a ground symbol right at the cap).
"""
from __future__ import annotations

import contextlib
import itertools
import math
import re
from pathlib import Path

from . import schematic as SC
from ..kicad import sexpr as S
from ..app import mcp
from . import sch_router as R
from . import text_size as T

G = SC.GRID

# Parts a capacitor is drawn beside, by reference prefix, besides any part with more than two pins:
# crystals, connectors and two-pin loads (motor, relay, buzzer, speaker, battery, switch). The
# schematic placer anchors its parts on the same list, so what it places a cap beside passes here.
ANCHOR_PREFIXES = frozenset({"U", "IC", "A", "MOD", "J", "P", "CN", "X", "K", "SW", "M", "BT"})
CAP_SERVES = ANCHOR_PREFIXES | {"Y", "XT", "XTAL", "JACK", "PS", "BZ", "LS", "SP"}


def ref_prefix(ref: str) -> str:
    return "".join(itertools.takewhile(str.isalpha, ref)).upper()


def _serves(parts, ref) -> bool:
    """What a cap is placed for: chips, crystals, connectors, loads (not solder jumpers)."""
    pre = ref_prefix(ref)
    return not ref.startswith("#") and pre != "JP" and (len(parts[ref]["pins"]) > 2 or pre in CAP_SERVES)


def _text_boxes(sch: SC.Sch) -> list:
    return R.text_boxes(sch)


def _overlap(a, b, gap=0.1) -> bool:
    return a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap


def _commit(m, sch, cells, src_node, blocks, new_ends):
    pts = R._compress(cells)
    for a, c in zip(pts, pts[1:]):
        node = m._add_wire(a, c)
        for cell in (a, c):
            m.uf.union(node, ("C", cell))
        m.uf.union(node, src_node)
        blocks.append(SC._wire([(R._mm(a[0]), R._mm(a[1])), (R._mm(c[0]), R._mm(c[1]))]))
        new_ends |= {a, c}
    m.meets(pts[0], src_node)
    for _, n, _ in m.occ.get(pts[-1], []):
        m.uf.union(n, ("C", pts[-1]))


def _junctions(m, new_ends, blocks):
    have = {c for c, items in m.occ.items() if any(k == "junc" for k, _, _ in items)}
    for cell in sorted(new_ends - have):
        items = m.occ.get(cell, [])
        deg = sum(1 for k, _, _ in items if k in ("wend", "pin")) + 2 * sum(1 for k, _, _ in items if k == "wint")
        if deg >= 3:
            blocks.append(f"(junction\n\t\t(at {S.fmt(R._mm(cell[0]))} {S.fmt(R._mm(cell[1]))})\n\t\t(diameter 0)\n"
                          f"\t\t(color 0 0 0 0)\n\t\t(uuid {S.q(SC._uuid())})\n\t)")


def _rail_value(lib_id: str, project_dir) -> str:
    blk = S.parse(SC._resolve_symbol(lib_id, project_dir))
    return SC._prop(blk, "Value") or lib_id.split(":")[1]


def rail_symbol(schematic_path: str, rail: str) -> tuple[str, str]:
    """(library id, net) of the power symbol for a rail: the library's of that name, else the one the design itself draws it with (a
    maker's own, or KiCad's VCC with another name on it), brought onto this sheet."""
    from .sheets import tree
    lib_id, here = rail if ":" in rail else f"power:{rail}", Path(schematic_path)
    try:
        return lib_id, _rail_value(lib_id, here.parent)
    except (KeyError, ValueError, FileNotFoundError):
        sheets = dict.fromkeys([here.resolve(), *(Path(n["file"]).resolve() for n in tree(start=here))])
        for f in sheets:
            sch = SC.Sch(str(f)) if f.exists() else None
            for _, _, t in sch.placed() if sch else ():
                if SC._prop(t, "Value") == rail and ":" in SC._lib_key(t) and SC._is_power(sch, t):
                    lib_id = SC._lib_key(t)
                    if f != here.resolve():
                        mine = SC.Sch(schematic_path)
                        mine.set_lib_symbol(sch.lib_symbol_text(lib_id))
                        mine.save()
                    return lib_id, rail
        raise


def join_rail(schematic_path: str, pin: str, rail: str, reach_cells: int = 6) -> dict | None:
    """Wire the pin to the nearest wire, pin or power symbol already on `rail` within reach, without
    crossing anything. Returns {'segments'} or None when there is nothing close enough."""
    sch = SC.Sch(schematic_path)
    m = R._Model(sch)
    if pin not in m.pins:
        return None
    src = m.pins[pin]
    if ("PWR", rail) not in m.uf.p:
        return None
    rc = m.comp(("PWR", rail))
    sc = m.comp(src["node"])
    if sc == rc:
        return {"segments": [], "already": True}
    sx, sy = src["cell"]
    goals = {c for c, items in m.occ.items()
             if abs(c[0] - sx) + abs(c[1] - sy) <= reach_cells and any(m.comp(n) == rc for _, n, _ in items)}
    if not goals:
        return None
    gx, gy = [c[0] for c in goals], [c[1] for c in goals]
    lim = (sx - reach_cells - 2, sy - reach_cells - 2, sx + reach_cells + 2, sy + reach_cells + 2)
    cells = R._astar(m, src, {rc, sc}, rc, goals, (min(gx), min(gy), max(gx), max(gy)), lim)
    if not cells or len(cells) < 2 or len(cells) - 1 > reach_cells + 4:
        return None
    for c in cells[1:-1]:  # never cross another net for a power join
        if any(m.comp(n) not in (rc, sc) for _, n, _ in m.occ.get(c, [])):
            return None
    if len(R._compress(cells)) > 4:  # at most two bends
        return None
    blocks, ends = [], set()
    _commit(m, sch, cells, src["node"], blocks, ends)
    _junctions(m, ends, blocks)
    was = sch.text
    for b in blocks + m.to_things():
        sch.insert(b)
    R.checked(m, was, sch, [{pin, ("G", rail)}])
    sch.save()
    return {"segments": [[list(map(R._mm, a)), list(map(R._mm, b))] for a, b in zip(R._compress(cells), R._compress(cells)[1:])]}


def _clusters(cells: dict, reach: int) -> list:
    pins = list(cells)
    groups, seen = [], set()
    for p in pins:
        if p in seen:
            continue
        stack, g = [p], []
        seen.add(p)
        while stack:
            q = stack.pop()
            g.append(q)
            for o in pins:
                if o not in seen and abs(cells[o][0] - cells[q][0]) + abs(cells[o][1] - cells[q][1]) <= reach:
                    seen.add(o)
                    stack.append(o)
        groups.append(g)
    return groups


_CAP = re.compile(r"C\d+\.\d+")


def _merge_caps(groups: list, cells: dict, served=frozenset()) -> list:
    """A group of nothing but capacitor pins (a decoupling bank) is never left on its own: it joins
    the nearest group with a real load, so every decap is wired in parallel with what it decouples.
    served: the pins a capacitor is there for (the drawing check's); a group with a capacitor and none of them,
    such as a bank with a pull-up beside it, joins the nearest that has one."""
    def gap(a, b):
        return min(abs(cells[p][0] - cells[q][0]) + abs(cells[p][1] - cells[q][1]) for p in a for q in b)
    groups = [list(g) for g in groups]
    has = served & set(cells)
    while True:
        loads = [g for g in groups if (has & set(g) if has else not all(_CAP.fullmatch(p) for p in g))]
        lone = next((g for g in groups if g not in loads and any(_CAP.fullmatch(p) for p in g)), None)
        if lone is None or not loads:
            return groups
        target = min(loads, key=lambda g: gap(lone, g))
        target.extend(lone)
        groups.remove(lone)


_RESERVED: dict = {}  # schematic path -> cells power symbols keep off while they can (see reserve)


@contextlib.contextmanager
def reserve(schematic_path: str, cells):
    """While open, power_spot keeps symbols off these grid cells of that schematic (a stub may still
    run through them; a pin with no other spot at all takes one, as it does another pin's lane). auto_layout_schematic holds the room in front of pins that will carry a
    net label, so a ground symbol stepping aside from the pin above doesn't take it."""
    key = str(Path(schematic_path).resolve())
    old = _RESERVED.get(key)
    _RESERVED[key] = frozenset(cells) | (old or frozenset())
    try:
        yield
    finally:
        if old is None:
            _RESERVED.pop(key, None)
        else:
            _RESERVED[key] = old


@mcp.tool()
def wire_power(schematic_path: str, rail: str, pins: list[str], reach_mm: float = 15.24,
               ground_symbol: str | None = None) -> dict:
    """Put pins on a power rail the way a person draws it: pins within reach_mm of each other are
    wired together, and each such group gets one power symbol (power:GND, power:+3V3, ... by name).
    Pins already wired to the rail are left alone. ground_symbol: how GND is drawn ('earth' default,
    'gnd', 'gndref', 'chassis' or a lib_id); the net is GND either way."""
    return _wire_power(schematic_path, rail, pins, reach_mm, ground_symbol)


def _wire_power(schematic_path, rail, pins, reach_mm=15.24, ground_symbol=None, crossings=True) -> dict:
    """wire_power. crossings=False: a rail wire is never drawn across another net's wire; the pins it
    would have joined get their own symbols."""
    if not isinstance(pins, list) or not pins or not all(isinstance(p, str) and "." in p for p in pins):
        raise ValueError("pins must be a list like ['U1.1', 'C3.1']")
    if len(set(pins)) != len(pins):
        raise ValueError("a pin is listed twice")
    sch = SC.Sch(schematic_path)
    m = R._Model(sch)
    for p in pins:
        if p not in m.pins:
            SC._pin_xy(sch, p)
            raise KeyError(f"No pin {p!r}")
    lib_id, value = rail_symbol(schematic_path, rail)
    sch = SC.Sch(schematic_path)
    reach = max(1, int(round(reach_mm / G)))
    groups = _clusters({p: m.pins[p]["cell"] for p in pins}, reach)
    parts: dict = {}
    for p in m.pins:
        parts.setdefault(S.ref_pin(p)[0], {"pins": set()})["pins"].add(p)
    served = frozenset(p for p in pins if _serves(parts, S.ref_pin(p)[0]))
    groups = _merge_caps(groups, {p: m.pins[p]["cell"] for p in pins}, frozenset() if _is_ground(value) else served)
    out = {"rail": value, "groups": [], "symbols": []}
    for i, g in enumerate(groups):
        if len(g) > 1:
            # a capacitor on a supply is wired to a pin it is there for, across a wire if need be, as on a signal net
            caps = [] if _is_ground(value) else [p for p in g if _CAP.fullmatch(p)]
            R.route_schematic(schematic_path, {f"{value}_w{i}".replace("+", "P"): g}, fallback="none",
                              physical=True, max_detour=2.0, max_length=max(2.5 * reach_mm, 25.4) if caps else max(2 * reach_mm, 25.4),
                              crossings=crossings, hop=0, must_wire=caps, served_by=served & set(g))
        out["groups"].append(sorted(g))
        # one symbol per piece of wire that is not on the rail yet: what actually got joined decides
        for _ in range(len(g)):
            sch = SC.Sch(schematic_path)
            m = R._Model(sch)
            on = m.comp(("PWR", value)) if ("PWR", value) in m.uf.p else None
            left = [p for p in g if on is None or m.comp(m.pins[p]["node"]) != on]
            if not left:
                break
            piece = [p for p in left if m.comp(m.pins[p]["node"]) == m.comp(m.pins[left[0]]["node"])]
            natural = (0, 1) if _is_ground(value) else (0, -1)
            # the symbol at the group's top (a supply) or bottom (ground), so power only flows down
            # the page; among pins level with that, one already facing the symbol's way
            best = max(piece, key=lambda p: (m.pins[p]["cell"][1] * natural[1], tuple(m.pins[p]["out"]) == natural))
            res = SC.connect_power(schematic_path, best, rail, ground_symbol=ground_symbol)
            out["symbols"].append(res.get("symbol"))
    return out


def _free_spot(sch: SC.Sch, lib_id: str, anchor, prefer, rot: float, right: float, below: float) -> tuple | None:
    """A grid point near `anchor` (mm) where the symbol (body, pins) touches nothing, with this much room on its right for
    its name and value and below it for what hangs there."""
    m = R._Model(sch)
    lib = sch.lib_symbol_tree(lib_id)
    texts = _text_boxes(sch)
    bodies = [b for bs in R.body_boxes(str(sch.path)).values() for b in bs]
    shapes = R._shape_boxes(lib, 1)
    pins = SC._lib_pins(lib, 1)
    ax, ay = R._c(anchor[0]), R._c(anchor[1])
    cands = []
    for dx in range(-8, 9):
        for dy in range(-8, 9):
            cx, cy = ax + dx, ay + dy
            along = dx * prefer[0] + dy * prefer[1]
            cands.append((abs(dx) + abs(dy) + (6 if along < 2 else 0), cx, cy))
    for _, cx, cy in sorted(cands):
        x, y = R._mm(cx), R._mm(cy)
        pts = [SC._xform(px, py, x, y, rot, None) for box in shapes for px, py in box]
        pins_xy = []
        for p in pins:
            a = math.radians(p["angle"])
            pins_xy.append(SC._xform(p["x"], p["y"], x, y, rot, None))
            pts.append(SC._xform(p["x"] + p["length"] * math.cos(a), p["y"] + p["length"] * math.sin(a), x, y, rot, None))
        pts += pins_xy
        box = (min(q[0] for q in pts) - 1.27, min(q[1] for q in pts) - 1.27,
               max(q[0] for q in pts) + right, max(q[1] for q in pts) + below)
        if any(_overlap(box, b) for b in bodies + texts):
            continue
        l, t, r, b = (R._c(v) for v in box)
        if any((i, j) in m.geo or (i, j) in m.occ for i in range(l, r + 1) for j in range(t, b + 1)):
            continue
        return x, y
    return None


@mcp.tool()
def decouple(schematic_path: str, power_pin: str, ground_pin: str | None = None, value: str = "100n",
             footprint: str | None = None, rail: str | None = None) -> dict:
    """Decoupling capacitor in parallel with an IC's supply: placed in free space beside power_pin,
    wired to power_pin on one side and to ground_pin (the IC's GND/VSS pin) on the other. Without
    ground_pin the cap's ground side gets a GND symbol (joined to a GND wire close by if there is one).
    rail names the supply (e.g. '+3V3') when the pin is not on one yet."""
    sch = SC.Sch(schematic_path)
    p = SC._pin_xy(sch, power_pin)
    if ground_pin:
        SC._pin_xy(sch, ground_pin)
    ox, oy = p["outward"]
    rot = 0  # power flows down the page: the cap stands upright, supply on top, ground below
    sch.ensure_lib_symbol("Device:C")
    sch.save()
    # one shape for every pin: the cap upright beside the end of the pin's stub, its top pin level with
    # that end, so the rail runs arrow -> across -> pin and the cap hangs straight down to ground
    sx, sy = p["x_mm"] + ox * 7.62, p["y_mm"] + oy * 7.62
    anchor, prefer = (sx + (0 if ox else 7.62), sy + 3.81), ((ox, 0) if ox else (1, 0))
    spot = _free_spot(SC.Sch(schematic_path), "Device:C", anchor, prefer, rot,
                      right=G + max(T.width(value), T.width("C000")), below=G if ground_pin else 6 * G)  # a ground symbol
    if spot is None:
        raise ValueError(f"No free room beside {power_pin} for a capacitor; move parts apart first")
    c = SC.add_symbol(schematic_path, "Device:C", spot[0], spot[1], value=value, footprint=footprint,
                      rotation_deg=rot)
    ref = c["ref"]
    pins = {q["pin"]: q for q in c["pins"]}
    sup, gnd = sorted(pins.values(), key=lambda q: q["y_mm"])  # upper pin: supply side
    out = {"cap": ref, "at": list(spot), "supply": SC.connect_pins(schematic_path, power_pin, sup["pin"])}
    if rail:  # the arrow on the cap's top: the highest point of the rail, so power only flows down
        SC.connect_power(schematic_path, sup["pin"] if "." in sup["pin"] else f"{ref}.{sup['pin']}", rail)
    if ground_pin:
        out["ground"] = SC.connect_pins(schematic_path, gnd["pin"], ground_pin)
    else:
        out["ground"] = SC.connect_power(schematic_path, gnd["pin"], "GND")
    return out


_GROUNDS = ("GND", "VSS", "VEE", "EARTH")

# How ground rails are drawn. The net is always the rail's own name (a power symbol's Value is its
# net), only the graphic changes: "earth" = power:Earth (stem and three bars), "gnd" = power:GND
# (flat bar / triangle), or any power lib_id. Adjustable per call (ground_symbol=) or here.
GROUND_SYMBOL = "earth"
_GROUND_IDS = {"earth": "power:Earth", "gnd": "power:GND", "gndref": "power:GNDREF",
               "chassis": "power:GNDPWR"}


def _is_ground(name: str) -> bool:
    u = name.upper()
    return any(g in u for g in _GROUNDS)


def drawn_symbol(lib_id: str, rail: str, ground_symbol: str | None = None, schematic_path=None) -> str:
    """The lib_id to draw for `rail`: ground rails (GND, GNDA, ...) get the chosen ground graphic:
    ground_symbol if given, else the project's style (kicad_mcp_style.json), else GROUND_SYMBOL."""
    if lib_id.endswith("PWR_FLAG") or not rail.upper().startswith("GND"):
        return lib_id
    if ground_symbol is None and schematic_path is not None:
        from .style import load
        ground_symbol = load(schematic_path)["ground_symbol"]
    g = GROUND_SYMBOL if ground_symbol is None else ground_symbol
    g = _GROUND_IDS.get(g.lower(), g)
    return g if ":" in g else f"power:{g}"


def _rot_for(lib_id: str, d) -> int:
    if _is_ground(lib_id):
        return {(0, 1): 0, (1, 0): 90, (0, -1): 180, (-1, 0): 270}[tuple(d)]
    return {(0, -1): 0, (-1, 0): 90, (0, 1): 180, (1, 0): 270}[tuple(d)]


def _natural(lib_id: str):
    return (0, 1) if _is_ground(lib_id) else (0, -1)


def _stub_search(m, src, shapes_for, place, bodies, texts, keep=frozenset(), cells_of=None, labels=(),
                 block=frozenset(), level=None, clean=False):
    """Cheapest stub out of pin `src` (or out of a wire already on its net, close by) whose end item
    touches nothing. shapes_for(d) -> [(cost, steps)]; place(end_cell, last_step) -> (rot, boxes).
    `keep`: cells the item (not the stub: it may run along them) must leave free; `block`: cells the stub
    may not cross either; `level`: the item's way (0, 1) or (0, -1), when it may not end behind the pin seen
    that way; clean: no stub that passes near a text or across another pin's way out. Returns (corner cells, rot,
    junction)."""
    pc = m.comp(src["node"])
    starts = [(src["cell"], tuple(src["out"]), 0)]
    sx, sy = src["cell"]
    for c, items in sorted(m.occ.items()):
        if c != src["cell"] and abs(c[0] - sx) + abs(c[1] - sy) <= 8 and                 any(m.comp(n) == pc and k in ("wend", "wint") for k, n, _ in items):
            for d in R.DIRS:
                starts.append((c, d, 3 + abs(c[0] - sx) + abs(c[1] - sy)))
    best = None
    for start, d, base in starts:
        for scost, steps in shapes_for(d):
            cost = base + scost + (0 if d == tuple(src["out"]) or base else 2)
            if best and cost >= best[0]:
                continue
            cells, prev, ok = [start], start, True
            for st in steps:
                c = (prev[0] + st[0], prev[1] + st[1])
                if c in m.geo or c in m.occ or c in block or (min(prev, c), max(prev, c)) in m.geo_edges:
                    ok = False
                    break
                cells.append(c)
                prev = c
            if not ok:
                continue
            end = cells[-1]
            if level and (end[1] - sy) * level[1] < 0:
                continue
            if end in keep:  # the item itself would sit in a lane kept free
                continue
            rot, boxes = place(end, steps[-1])
            if any(_overlap(q, b, 1.0) for q in boxes for b in bodies + texts):  # clean gap
                continue
            if any(_overlap(q, b, 0.2) for q in boxes for b in labels):  # labels may stack 2.54 apart
                continue
            if any(c in m.occ or c in m.geo or c in keep or c in cells[:-1]
                   for box in boxes for c in (cells_of or R._box_cells)(box) if c != end):  # thin text too
                continue
            run = [(R._mm(min(a[0], b[0])), R._mm(min(a[1], b[1])), R._mm(max(a[0], b[0])), R._mm(max(a[1], b[1])))
                   for a, b in zip(cells, cells[1:])]
            # only where nothing else is left: near a text, or across the way out of another pin
            poor = any(_overlap(q, b, R.TEXT_GAP - 0.01) for q in boxes + run for b in texts) + any(c in keep for c in cells[1:])
            cost += 12 * poor
            if poor and clean or best and cost >= best[0]:
                continue
            junction = base > 0 and (any(kk == "wint" for kk, _, _ in m.occ.get(start, [])) or
                                     sum(1 for kk, _, _ in m.occ.get(start, []) if kk in ("wend", "pin")) >= 2)
            best = (cost, R._compress(cells), rot, junction)
    return best[1:] if best else None


def _dogleg_shapes(d, stub_cells):
    """Straight stubs, then dog-legs (out, sideways and perhaps out again) that step aside."""
    out = [(abs(k - stub_cells), [d] * k) for k in range(1, 7)]
    perp = [(d[1], d[0]), (-d[1], -d[0])]
    for k1 in (1, 2):
        for p in perp:
            for j in range(1, 9):
                for k2 in (0, 1, 2):        # 0: the item stands aside and is read that way
                    out.append((3 + k1 + j + (k2 or 3), [d] * k1 + [p] * j + [d] * k2))
    return out


def power_spot(schematic_path: str, pin: str, lib_id: str, stub_cells: int = 2):
    """Where a power symbol (or PWR_FLAG) for `pin` goes: a straight stub out of the pin, or out of
    a wire already on the pin's net, ending where the symbol and its text touch nothing.
    Returns (path corner cells from the start to the symbol, rotation, needs_junction) or None."""
    sch = SC.Sch(schematic_path)
    sch.ensure_lib_symbol(lib_id)
    m = R._Model(sch, by_name=False)
    if pin not in m.pins:
        return None
    lib = sch.lib_symbol_tree(lib_id)
    shapes = R._shape_boxes(lib, 1)
    val = SC._prop(lib, "Value") or ""
    vat = next((S.first(p, "at") for p in S.find(lib, "property") if p[1] == "Value"), None)
    bodies = [b for bs in R.body_boxes(schematic_path).values() for b in bs]
    texts, labels = R.text_boxes(sch), R.label_boxes(sch)
    nat = _natural(lib_id)

    def shapes_for(d):
        out = _dogleg_shapes(d, stub_cells)
        perp = [(d[1], d[0]), (-d[1], -d[0])]
        if d != nat:  # a pin that does not face the symbol's way: step out, then turn into it
            for k1 in (1, 2, 3):
                for k2 in (1, 2, 3):
                    if d != (-nat[0], -nat[1]):
                        out.append((1 + k1 + k2, [d] * k1 + [nat] * k2))
                    else:
                        for p in perp:
                            for j in (2, 3, 4):
                                out.append((2 + k1 + j + k2, [d] * k1 + [p] * j + [nat] * k2))
        # ground always points down and a supply always up: only shapes that end that way
        return sorted((t for t in out if t[1][-1] == nat), key=lambda t: t[0])

    def place(end, last):
        x, y = R._mm(end[0]), R._mm(end[1])
        rot = _rot_for(lib_id, last)
        pts = [SC._xform(px, py, x, y, rot, None) for box in shapes for px, py in box]
        boxes = [(min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts))] if pts else []
        if vat is not None and val:
            vx, vy = SC._xform(float(vat[1]), float(vat[2]), x, y, rot, None)
            boxes.append(T.field_box(val, vx, vy))
        return rot, boxes

    # the way out of every other pin stays free, so its own wire or symbol still has room
    lanes = frozenset((q["cell"][0] + q["out"][0] * i, q["cell"][1] + q["out"][1] * i)
                      for name, q in m.pins.items() if name != pin for i in (1, 2, 3))
    held = _RESERVED.get(str(Path(schematic_path).resolve()), frozenset())
    lanes |= held
    # the rows further out too, for the wires and labels still to come: kept off while there is another way
    rows = lanes | {(q["cell"][0] + q["out"][0] * i, q["cell"][1] + q["out"][1] * i) for name, q in m.pins.items()
                    if name != pin and not any(k in ("wend", "nc") for k, _, _ in m.occ.get(q["cell"], ())) for i in range(4, 9)}

    def wider(d):  # crowded pins: longer stubs and longer side-steps, still ending the symbol's way
        perp = [(d[1], d[0]), (-d[1], -d[0])] if d[0] or d[1] else []
        out = [(k, [d] * k) for k in range(1, 11) if d == nat]
        for k1 in range(1, 15):         # far enough to step past a long name
            for p in perp:
                for j in range(1, 9):
                    if p == nat:  # out, then straight on the symbol's way
                        out.append((k1 + j + 4, [d] * k1 + [p] * j))
                    elif p != (-nat[0], -nat[1]):  # out, aside, then the symbol's way
                        for k2 in (1, 2, 3):
                            out.append((k1 + j + k2 + 4, [d] * k1 + [p] * j + [nat] * k2))
                    else:                           # out, over what stands there, then the symbol's way
                        out += [(k1 + j + k3 + 10, [d] * k1 + [p] * j + [d] * k3 + [nat]) for k3 in range(2, 9) if k1 < 4]
        return sorted((t for t in out if t[1][-1] == nat), key=lambda t: t[0])

    # least given up first: the symbol on its own side of the pin, everything off the rows of the others and the stub near no
    # text; then off the start of them; a stub across one, which shuts that pin in; a symbol there
    for keep, block, level, clean in ((rows, rows, nat, True), (lanes, lanes, nat, True), (rows, rows, nat, False), (lanes, lanes, nat, False),
                                      (lanes, (), nat, False), (lanes, (), None, False), ((), (), None, False)):
        for shapes_of in (shapes_for, wider):
            found = _stub_search(m, m.pins[pin], shapes_of, place, bodies, texts, keep=keep, labels=labels, block=block, level=level,
                                 clean=clean)
            if found:
                return found
    return None


def label_spot(schematic_path: str, pin: str, kind: str, text: str, stub_cells: int = 2, peers=(),
               strict: bool = True):
    """Where a net / global / hierarchical label for `pin` goes: straight out of the pin when its
    text clears everything, else a dog-leg aside. The straight run toward a pin of the same net
    lined up in front (peers: pin names on this net, wired or not yet) is left free, so that wire
    can still be drawn; with strict, so are the two cells out of every other pin (the stub may not
    cross them).
    Returns (corner cells, angle, needs_junction) or None."""
    sch = SC.Sch(schematic_path)
    m = R._Model(sch, by_name=False)
    if pin not in m.pins:
        return None
    head = {"local": "label", "global": "global_label"}.get(kind, "hierarchical_label")
    bodies = [b for bs in R.body_boxes(schematic_path).values() for b in bs]
    texts = R.text_boxes(sch)
    src = m.pins[pin]
    keep = set()
    ox, oy = src["out"]
    sx, sy = src["cell"]
    for name, q in m.pins.items():  # the in-line way to a facing pin of this net
        if q is src or (name not in peers and m.comp(q["node"]) != m.comp(src["node"])):
            continue
        qx, qy = q["cell"]
        k = (qx - sx) * ox + (qy - sy) * oy
        if k > 0 and (qx - sx) * oy == 0 and (qy - sy) * ox == 0 and tuple(q["out"]) == (-ox, -oy):
            keep |= {(sx + ox * i, sy + oy * i) for i in range(2, k)}  # the first cell is shared
    # the run straight out of every other pin stays free for that pin's own wire or label: a dog-leg
    # parked there would take the spot (and a label landing on another's spot shorts the two nets); with
    # strict, no stub crosses its first two cells either (one across boxes the pin in)
    fronts = set()
    for name, q in m.pins.items():
        if q is not src:
            run = [(q["cell"][0] + q["out"][0] * i, q["cell"][1] + q["out"][1] * i) for i in (1, 2, 3)]
            keep |= set(run)
            fronts |= set(run[:2])

    def place(end, last):
        ang = SC._DIR_ANGLE[tuple(last)]
        return ang, [R._label_box(head, text, R._mm(end[0]), R._mm(end[1]), ang)]

    def turned(d):      # out and round the corner: the text stands across the pin's direction, off what is in front of it
        return sorted((k1 + j, [d] * k1 + [p] * j) for k1 in (1, 2) for p in ((d[1], d[0]), (-d[1], -d[0])) for j in range(2, 7))
    # and off the rows of the other pins, for the labels still to come there
    rows = {(q["cell"][0] + q["out"][0] * i, q["cell"][1] + q["out"][1] * i) for q in m.pins.values() if q is not src
            and not any(k in ("wend", "nc") for k, _, _ in m.occ.get(q["cell"], ())) for i in range(4, 13)}
    rest = dict(cells_of=R._label_cells, labels=R.label_boxes(sch), block=frozenset(fronts) if strict else frozenset())
    return (_stub_search(m, src, lambda d: sorted(_dogleg_shapes(d, stub_cells)), place, bodies, texts, frozenset(keep), **rest)
            or _stub_search(m, src, turned, place, bodies, texts, frozenset(keep | rows if strict else keep), **rest))
