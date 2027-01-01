"""Multi-unit schematic symbols (LM324, 74HC00, ...) and schematic buses.

Multi-unit parts are placed as several (symbol ...) blocks sharing one reference, each with its own
(unit N); kicad-cli's netlist and ERC treat them as one part. The unit-aware pin lookup follows the
approach of mixelpixx/KiCAD-MCP-Server's python/commands/pin_locator.py (MIT): a pin belongs to the
unit named in its lib sub-symbol '<name>_<unit>_<bodystyle>', unit 0 being common to every unit.
Buses are written fresh here: (bus ...) polylines, 45-degree (bus_entry ...) items and bus labels
'D[0..7]', '{SDA SCL}' or 'I2C{SDA SCL}', plus a fan-out that draws a bus spine with N member wires,
entries and net labels.

Coordinates are schematic millimetres, Y down, snapped to the 1.27 mm grid like schematic.py.
"""
from __future__ import annotations

import math
import re

from ..kicad import sexpr as S
from ..app import mcp
from .schematic import (GRID, Sch, _label_block, _lib_key, _lib_pins, _pin_positions, _prop, _resolve_symbol, _snap,
                        _sym_summary, _uuid, _wire, add_symbol)
from .sheets import bus_aliases

MAX_MEMBERS = 256
_SIDES = {"right": (1, 0), "left": (-1, 0), "down": (0, 1), "up": (0, -1)}
_LABEL_ANGLE = {"right": 0, "left": 180, "down": 270, "up": 90}


def _mm(v, what: str) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number, got {v!r}") from None
    if not math.isfinite(f) or abs(f) > 2000:
        raise ValueError(f"{what} {v!r} is out of range")
    return f


def _pt(p, what="point") -> tuple[float, float]:
    if not isinstance(p, (list, tuple)) or len(p) != 2:
        raise ValueError(f"{what} must be [x_mm, y_mm], got {p!r}")
    return _snap(_mm(p[0], f"{what} x")), _snap(_mm(p[1], f"{what} y"))


def _text(v, what: str) -> str:
    if not isinstance(v, str) or not v.strip() or any(c in v for c in "\n\r\t"):
        raise ValueError(f"{what} must be a non-empty one-line string, got {v!r}")
    return v.strip()


# ----------------------------------------------------------------------------- units
def _unit_table(lib_tree) -> dict[int, dict]:
    """unit -> {'name', 'pins'} from a lib symbol tree (body style 1 only; unit 0 = common pins)."""
    units: dict[int, dict] = {}
    for sub in S.find(lib_tree, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", sub[1])
        if not m or int(m.group(1)) == 0:
            continue
        u = int(m.group(1))
        nm = S.first(sub, "unit_name")
        units.setdefault(u, {"name": None, "pins": []})
        if nm and len(nm) > 1:
            units[u]["name"] = nm[1]
    if not units:
        units[1] = {"name": None, "pins": []}
    for u in units:
        units[u]["pins"] = [{"number": p["number"], "name": p["name"], "type": p["type"]}
                            for p in _lib_pins(lib_tree, u)]
    return dict(sorted(units.items()))


def _letter(u: int) -> str:
    s = ""
    while u > 0:
        u, r = divmod(u - 1, 26)
        s = chr(65 + r) + s
    return s


def _placed_units(sch: Sch, ref: str) -> list[tuple[int, int, list]]:
    return [(s, e, t) for s, e, t in sch.placed() if _prop(t, "Reference") == ref]


def _lib_tree_for(lib_id: str, sch: Sch | None, drawing: str | None = None):
    if sch is not None:
        try:
            return sch.lib_symbol_tree(drawing or lib_id)
        except KeyError:
            pass
    return S.parse(_resolve_symbol(lib_id, sch.path.parent if sch else None))


@mcp.tool()
def list_symbol_units(lib_id: str | None = None, schematic_path: str | None = None, ref: str | None = None) -> dict:
    """Units of a multi-unit part: for a library symbol (lib_id='Amplifier_Operational:LM324') or a
    placed one (schematic_path + ref='U1'). Each unit has its number, letter (A, B, ...), pins and
    whether it is a power-only unit; for a placed part also where each unit sits and which units
    are still missing (place them with add_symbol_units or add_symbol(ref=..., unit=N))."""
    sch = drawing = None
    placed: dict[int, dict] = {}
    if ref is not None:
        if schematic_path is None:
            raise ValueError("ref needs schematic_path")
        sch = Sch(schematic_path)
        found = _placed_units(sch, _text(ref, "ref"))
        if not found:
            raise KeyError(f"No symbol {ref!r} in {sch.path.name}. Use list_schematic_symbols.")
        ids = {S.first(t, "lib_id")[1] for _, _, t in found}
        if lib_id is not None and lib_id not in ids:
            raise ValueError(f"{ref} is {sorted(ids)}, not {lib_id}")
        lib_id, drawing = sorted(ids)[0], _lib_key(found[0][2])
        for _, _, t in found:
            i = _sym_summary(t)
            placed[i["unit"]] = {"x_mm": i["x_mm"], "y_mm": i["y_mm"], "rotation_deg": i["rotation_deg"]}
    elif schematic_path is not None:
        sch = Sch(schematic_path)
    if not isinstance(lib_id, str) or ":" not in lib_id:
        raise ValueError(f"lib_id must be 'Library:Name', got {lib_id!r}")
    table = _unit_table(_lib_tree_for(lib_id, sch, drawing))
    units = []
    for u, info in table.items():
        row = {"unit": u, "letter": _letter(u), "name": info["name"], "pins": info["pins"],
               "power_unit": bool(info["pins"]) and all(p["type"] in ("power_in", "power_out") for p in info["pins"])}
        if ref is not None:
            row["placed_at"] = placed.get(u)
        units.append(row)
    out = {"lib_id": lib_id, "unit_count": len(units), "units": units}
    if ref is not None:
        out.update(ref=ref, placed_units=sorted(placed), missing_units=[u for u in table if u not in placed])
    return out


@mcp.tool()
def add_symbol_units(schematic_path: str, lib_id: str, x_mm: float, y_mm: float, ref: str | None = None,
                     units: list[int] | None = None, spacing_mm: float = 25.4, direction: str = "right",
                     value: str | None = None, footprint: str | None = None) -> dict:
    """Place several units of one multi-unit part under one reference, e.g. all five units of
    'Amplifier_Operational:LM324' as U1 (A-D plus the power unit) or the gates of '74xx:74HC00'.
    units defaults to every unit not yet placed; they go in a row from (x_mm, y_mm), spacing_mm
    apart towards direction (right/down). ref defaults to the next free one; pass an existing ref
    to add its missing units. Returns each unit's pins (wire them with label_unit_pin)."""
    if direction not in ("right", "down"):
        raise ValueError("direction must be right or down")
    x0, y0 = _mm(x_mm, "x_mm"), _mm(y_mm, "y_mm")
    step = _mm(spacing_mm, "spacing_mm")
    if step <= 0:
        raise ValueError("spacing_mm must be positive")
    if not isinstance(lib_id, str) or ":" not in lib_id:
        raise ValueError(f"lib_id must be 'Library:Name', got {lib_id!r}")
    sch = Sch(schematic_path)
    table = _unit_table(_lib_tree_for(lib_id, sch))
    have = set()
    if ref is not None:
        ref = _text(ref, "ref")
        for _, _, t in _placed_units(sch, ref):
            if S.first(t, "lib_id")[1] != lib_id:
                raise ValueError(f"{ref} is already a {S.first(t, 'lib_id')[1]}")
            have.add(_sym_summary(t)["unit"])
    if units is None:
        units = [u for u in table if u not in have]
    if not isinstance(units, (list, tuple)) or not units:
        raise ValueError(f"units must be a non-empty list from {list(table)} (placed already: {sorted(have)})")
    bad = [u for u in units if isinstance(u, bool) or not isinstance(u, int) or u not in table]
    if bad or len(set(units)) != len(units):
        raise ValueError(f"units must be distinct numbers from {list(table)}, got {units!r}")
    dup = [u for u in units if u in have]
    if dup:
        raise ValueError(f"{ref} unit(s) {dup} already placed")
    dx, dy = (step, 0) if direction == "right" else (0, step)
    for v in (x0 + dx * (len(units) - 1), y0 + dy * (len(units) - 1)):
        _mm(v, "last unit position")
    placed = []
    for i, u in enumerate(units):
        r = add_symbol(schematic_path, lib_id, x0 + dx * i, y0 + dy * i, value=value, ref=ref,
                       footprint=footprint, unit=u)
        ref = r["ref"]
        placed.append({"unit": u, "letter": _letter(u), "x_mm": r["x_mm"], "y_mm": r["y_mm"], "pins": r["pins"]})
    return {"ref": ref, "lib_id": lib_id, "units": placed,
            "missing_units": [u for u in table if u not in have | set(units)]}


def _unit_pins(sch: Sch, ref: str) -> list[dict]:
    out = []
    for _, _, t in _placed_units(sch, ref):
        u = _sym_summary(t)["unit"]
        out += [{**p, "unit": u} for p in _pin_positions(sch, t)]
    return out


@mcp.tool()
def get_unit_pins(schematic_path: str, ref: str) -> list[dict]:
    """Absolute pin positions of every placed unit of a part ('U1.5' on unit 2, ...), each with its
    unit number and outward direction. get_symbol_pins shows only the first unit found."""
    sch = Sch(schematic_path)
    ref = _text(ref, "ref")
    if not _placed_units(sch, ref):
        raise KeyError(f"No symbol {ref!r} in {sch.path.name}. Use list_schematic_symbols.")
    return _unit_pins(sch, ref)


def _any_pin_xy(sch: Sch, pin_ref: str) -> dict:
    """'U1.7' -> pin dict on whichever unit carries it (or a sheet pin '<sheet>.<pin>')."""
    if not isinstance(pin_ref, str) or "." not in pin_ref:
        raise ValueError(f"Pin must be 'REF.PIN', got {pin_ref!r}")
    ref = pin_ref.rsplit(".", 1)[0]
    if _placed_units(sch, ref):
        pins = _unit_pins(sch, ref)
        for p in pins:
            if p["pin"] == pin_ref:
                return p
        raise KeyError(f"No pin {pin_ref!r} on the placed units of {ref}; pins: {[p['pin'] for p in pins]} "
                       "(place the missing unit with add_symbol_units)")
    from .hierarchy import sheet_pin_xy
    sp = sheet_pin_xy(sch.path, pin_ref)
    if sp:
        return sp
    raise KeyError(f"No symbol {ref!r} in {sch.path.name}. Use list_schematic_symbols.")


@mcp.tool()
def label_unit_pin(schematic_path: str, pin: str, net: str, kind: str = "local", stub_mm: float = 2.54) -> dict:
    """label_pin for multi-unit parts: finds 'U1.7' on whichever unit has it, draws a stub out of
    the pin and puts a net label (local/global/hierarchical) at its end."""
    if kind not in ("local", "global", "hierarchical"):
        raise ValueError("kind must be local, global or hierarchical")
    net = _text(net, "net")
    stub = _mm(stub_mm, "stub_mm")
    if stub <= 0:
        raise ValueError("stub_mm must be positive")
    sch = Sch(schematic_path)
    p = _any_pin_xy(sch, pin)
    _stub_label(sch, p, net, kind, stub)
    sch.save()
    return {"pin": pin, "net": net}


def _stub_label(sch: Sch, p: dict, net: str, kind: str, stub: float):
    ox, oy = p["outward"]
    end = (_snap(p["x_mm"] + ox * stub), _snap(p["y_mm"] + oy * stub))
    if end == (p["x_mm"], p["y_mm"]):
        end = (_snap(p["x_mm"] + ox * GRID), _snap(p["y_mm"] + oy * GRID))
    sch.insert(_wire([(p["x_mm"], p["y_mm"]), end]))
    sch.insert(_label_block(kind, net, end[0], end[1], {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}.get((ox, oy), 0)))


# ----------------------------------------------------------------------------- bus names
_VEC = re.compile(r"^([^\s\[\]]*)\[(\d+)\.\.(\d+)\]([-+PN}]*)$")       # DQS[0..3]+ is DQS0+ ... DQS3+; any other ending is no bus to KiCad
_GRP = re.compile(r"^((?:[^\s\[\]{}]|[~^_]\{[^{}]*\}|\{slash\})*)(?<![~^_])\{(?!slash\})(.*)\}$")


def _parts(body: str) -> list[str]:
    """What a group lists, split at blanks and commas outside of braces: ~{RESET} is one name."""
    out, depth = [""], 0
    for c in body:
        depth += (c == "{") - (c == "}")
        if depth == 0 and (c.isspace() or c == ","):
            out.append("")
        else:
            out[-1] += c
    return [x for x in out if x]


def bus_members(text: str, aliases: dict[str, list[str]] | None = None) -> list[str]:
    """Net names carried by a bus label: 'D[0..7]' -> D0..D7, '{SDA SCL}' -> SDA, SCL,
    'I2C{SDA SCL}' -> I2C.SDA, I2C.SCL, '{D[0..1] CLK}' -> D0, D1, CLK. aliases: the project's names for lists of
    members (sheets.bus_aliases), so that with GPIO -> A, B '{GPIO}' -> A, B. Raises ValueError for what is no bus."""
    t = _text(text, "bus label")
    m = _VEC.match(t)
    if m:
        pre, a, b, post = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        if a == b:  # KiCad does not take a one-member vector as a bus
            raise ValueError(f"{t!r} has one member; a bus vector needs two or more, e.g. {pre}[{a}..{a + 1}]")
        if abs(a - b) + 1 > MAX_MEMBERS:
            raise ValueError(f"{t!r} has more than {MAX_MEMBERS} members")
        rng = range(a, b + 1) if a <= b else range(a, b - 1, -1)
        return [f"{pre}{i}{post}" for i in rng]
    m = _GRP.match(t)
    if m:
        name, out = m.group(1), []

        def take(parts: list[str], above: tuple) -> None:
            for part in parts:
                if _VEC.match(part):
                    out.extend(bus_members(part))
                elif part in (aliases or {}) and part not in above:
                    take(aliases[part], (*above, part))
                elif "[" in part or "]" in part or _GRP.match(part):
                    raise ValueError(f"bad bus member {part!r} in {t!r}")
                else:
                    out.append(part)
        take(_parts(m.group(2)), ())
        if not out:
            raise ValueError(f"bus group {t!r} has no members")
        if len(out) > MAX_MEMBERS or len(set(out)) != len(out):
            raise ValueError(f"bus group {t!r} has duplicate or too many members")
        return [f"{name}.{s}" if name else s for s in out]
    raise ValueError(f"{t!r} is not a bus name: use a vector 'D[0..7]' or a group '{{SDA SCL}}' / 'I2C{{SDA SCL}}'")


# ----------------------------------------------------------------------------- bus items
def _bus_block(a, b) -> str:
    return (f"(bus\n\t\t(pts (xy {S.fmt(a[0])} {S.fmt(a[1])}) (xy {S.fmt(b[0])} {S.fmt(b[1])}))\n"
            f"\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type default)\n\t\t)\n\t\t(uuid {S.q(_uuid())})\n\t)")


def _entry_block(x, y, dx, dy) -> str:
    return (f"(bus_entry\n\t\t(at {S.fmt(x)} {S.fmt(y)})\n\t\t(size {S.fmt(dx)} {S.fmt(dy)})\n"
            f"\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type default)\n\t\t)\n\t\t(uuid {S.q(_uuid())})\n\t)")


@mcp.tool()
def add_bus(schematic_path: str, points_mm: list[list[float]]) -> dict:
    """Draw a bus (the thick line that carries many nets) through [[x,y],[x,y],...], snapped to the
    1.27 mm grid. Name it with add_bus_label; tap members off it with add_bus_entry or add_bus_fanout."""
    if not isinstance(points_mm, (list, tuple)) or len(points_mm) < 2:
        raise ValueError("points_mm needs at least two [x, y] points")
    pts = [_pt(p) for p in points_mm]
    sch = Sch(schematic_path)
    n = 0
    for a, b in zip(pts, pts[1:]):
        if a != b:
            sch.insert(_bus_block(a, b))
            n += 1
    if not n:
        raise ValueError("bus has zero length")
    sch.save()
    return {"segments": n, "points": [list(p) for p in pts]}


@mcp.tool()
def add_bus_entry(schematic_path: str, x_mm: float, y_mm: float, dx_mm: float = 2.54, dy_mm: float = 2.54) -> dict:
    """Add a 45-degree bus entry from (x_mm, y_mm), a point on the bus, to (x+dx, y+dy) where the
    member wire starts (dx, dy = +-2.54 picks the direction). Label that wire with a member name
    (D3 for bus D[0..7]). Returns the wire end."""
    x, y = _snap(_mm(x_mm, "x_mm")), _snap(_mm(y_mm, "y_mm"))
    dx, dy = _snap(_mm(dx_mm, "dx_mm")), _snap(_mm(dy_mm, "dy_mm"))
    if dx == 0 or dy == 0:
        raise ValueError("dx_mm and dy_mm must both be non-zero (an entry is diagonal)")
    _mm(x + dx, "entry end x"), _mm(y + dy, "entry end y")
    sch = Sch(schematic_path)
    sch.insert(_entry_block(x, y, dx, dy))
    sch.save()
    return {"bus_point": [x, y], "wire_point": [_snap(x + dx), _snap(y + dy)]}


@mcp.tool()
def add_bus_label(schematic_path: str, text: str, x_mm: float, y_mm: float, rotation_deg: float = 0,
                  kind: str = "local") -> dict:
    """Name a bus with a label on it: a vector 'D[0..7]' (members D0..D7) or a group '{SDA SCL}' /
    'I2C{SDA SCL}' (members I2C.SDA, I2C.SCL). kind: local, global or hierarchical (a hierarchical
    bus label matches a sheet pin of the same name). Returns the member net names."""
    if kind not in ("local", "global", "hierarchical"):
        raise ValueError("kind must be local, global or hierarchical")
    members = bus_members(text, bus_aliases(schematic_path))
    rot = _mm(rotation_deg, "rotation_deg") % 360
    if rot not in (0, 90, 180, 270):
        raise ValueError("rotation_deg must be 0, 90, 180 or 270")
    sch = Sch(schematic_path)
    sch.insert(_label_block(kind, text.strip(), _snap(_mm(x_mm, "x_mm")), _snap(_mm(y_mm, "y_mm")), rot))
    sch.save()
    return {"label": text.strip(), "kind": kind, "members": members}


@mcp.tool()
def add_bus_fanout(schematic_path: str, bus: str, x_mm: float, y_mm: float, side: str = "right",
                   pitch_mm: float = 2.54, wire_mm: float = 5.08, members: list[str] | None = None,
                   pins: list[str] | None = None, label_bus: bool = True, label_kind: str = "local") -> dict:
    """Fan a bus out into member wires in one call: draws a bus spine starting at (x_mm, y_mm)
    (vertical for side right/left, horizontal for down/up), labels it `bus` ('D[0..7]', '{SDA SCL}',
    ...), and for each member a 45-degree bus entry, a wire of wire_mm towards `side` and a net
    label (D0..D7) at the wire end. members defaults to every member of `bus` (a subset is fine).
    pins ['U1.1', ...] (one per member) also labels those pins with the member names, so they
    connect. Fan out the same bus elsewhere (or on another sheet through a hierarchical/global
    bus label) and the members connect end to end. Returns the spine, each member's wire end and
    the label_bus position."""
    if side not in _SIDES:
        raise ValueError(f"side must be one of {list(_SIDES)}")
    if label_kind not in ("local", "global", "hierarchical"):
        raise ValueError("label_kind must be local, global or hierarchical")
    all_members = bus_members(bus, bus_aliases(schematic_path))
    if members is None:
        members = all_members
    if not isinstance(members, (list, tuple)) or not members or not all(isinstance(m, str) for m in members):
        raise ValueError("members must be a non-empty list of member names")
    missing = [m for m in members if m not in all_members]
    if missing or len(set(members)) != len(members):
        raise ValueError(f"members must be distinct members of {bus!r} ({', '.join(all_members)}), got {missing or members}")
    if pins is not None and (not isinstance(pins, (list, tuple)) or len(pins) != len(members)):
        raise ValueError(f"pins must list one pin per member ({len(members)})")
    pitch = _snap(_mm(pitch_mm, "pitch_mm"))
    wire = _snap(_mm(wire_mm, "wire_mm"))
    if pitch < 2.54 or wire < GRID:
        raise ValueError("pitch_mm must be >= 2.54 and wire_mm >= 1.27")
    x0, y0 = _snap(_mm(x_mm, "x_mm")), _snap(_mm(y_mm, "y_mm"))
    sx, sy = _SIDES[side]
    n = len(members)
    E = 2.54
    if sx:  # vertical spine, members stacked downwards, entries towards side
        along = (0, 1)
        entry = (sx * E, E)
    else:   # horizontal spine, members left to right
        along = (1, 0)
        entry = (E, sy * E)
    start = (x0, y0)
    first = (_snap(x0 + along[0] * E), _snap(y0 + along[1] * E))
    taps = [(_snap(first[0] + along[0] * pitch * i), _snap(first[1] + along[1] * pitch * i)) for i in range(n)]
    end = taps[-1]
    for t in taps:
        for v in (t[0] + entry[0] + sx * wire, t[1] + entry[1] + sy * wire):
            _mm(v, "fan-out extent")
    sch = Sch(schematic_path)
    pin_pts = [_any_pin_xy(sch, p) for p in pins] if pins is not None else None
    sch.insert(_bus_block(start, end))
    if label_bus:
        sch.insert(_label_block(label_kind, bus.strip(), start[0], start[1],
                                90 if sx else 180))
    ends = {}
    for m, t in zip(members, taps):
        w0 = (_snap(t[0] + entry[0]), _snap(t[1] + entry[1]))
        w1 = (_snap(w0[0] + sx * wire), _snap(w0[1] + sy * wire))
        sch.insert(_entry_block(t[0], t[1], entry[0], entry[1]))
        sch.insert(_wire([w0, w1]))
        sch.insert(_label_block("local", m, w1[0], w1[1], _LABEL_ANGLE[side]))
        ends[m] = list(w1)
    if pin_pts is not None:
        for m, p in zip(members, pin_pts):
            _stub_label(sch, p, m, "local", 2.54)
    sch.save()
    return {"bus": bus.strip(), "members": list(members), "spine": [list(start), list(end)],
            "bus_label_at": list(start) if label_bus else None, "wire_ends": ends,
            "pins_labelled": list(pins) if pins is not None else []}


@mcp.tool()
def list_buses(schematic_path: str) -> dict:
    """Bus segments, bus entries and bus labels (with their member nets) in a schematic."""
    tree, aliases = Sch(schematic_path).tree, bus_aliases(schematic_path)
    buses = [[[float(xy[1]), float(xy[2])] for xy in S.find(S.first(b, "pts"), "xy")] for b in S.find(tree, "bus")]
    entries = []
    for e in S.find(tree, "bus_entry"):
        at, sz = S.first(e, "at"), S.first(e, "size")
        x, y = float(at[1]), float(at[2])
        entries.append({"at": [x, y], "to": [round(x + float(sz[1]), 4), round(y + float(sz[2]), 4)]})
    labels = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for l in S.find(tree, kind):
            try:
                mem = bus_members(l[1], aliases)
            except ValueError:
                continue
            at = S.first(l, "at")
            labels.append({"kind": kind, "text": l[1], "x_mm": float(at[1]), "y_mm": float(at[2]), "members": mem})
    return {"buses": buses, "bus_entries": entries, "bus_labels": labels}
