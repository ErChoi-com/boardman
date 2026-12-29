"""Symbol Editor: edit an existing library symbol in place.

Pins (add / edit / move / delete / renumber, with type, shape, length, orientation, hidden flag,
unit, body style and alternate functions), body graphics (rectangle, polyline, circle, arc, text,
with fill), units (count, names, interchangeable, De Morgan), symbol options (pin-name offset,
show pin names / numbers, power, in BOM, on board, simulation, position files), derived symbols
(extends), and a compact read-out of the whole symbol.

Coordinates are millimetres in the symbol's own frame, Y UP (as in the Symbol Editor). Edits go to
libraries in the project's sym-lib-table (give project) or to a .kicad_sym path; KiCad's installed
libraries are never written. Properties are edited with set_library_symbol_field; new symbols are
made with create_symbol.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import _libedit as LE
from ..sch import schematic as SC
from ..sch import sch_project_more as SPM
from ..kicad import sexpr as S
from ..app import mcp
from ._libedit import QStr, Sym

PIN_TYPES = {"input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified", "power_in",
             "power_out", "open_collector", "open_emitter", "no_connect"}
PIN_SHAPES = {"line", "inverted", "clock", "inverted_clock", "input_low", "clock_low", "output_low",
              "edge_clock_high", "non_logic"}
# KiCad's names for a pin's direction: "right" = the pin runs right from its connection point
# (so it sits on the left of the body). Angles are the file's own values.
ORIENT = {"right": 0.0, "up": 90.0, "left": 180.0, "down": 270.0, 0: 0.0, 90: 90.0, 180: 180.0, 270: 270.0}
FILLS = {"none", "outline", "background"}
POWER = {"global", "local", "none"}
GRAPHICS = ("arc", "bezier", "circle", "polyline", "rectangle", "text", "text_box")

DEFAULT_PIN_LENGTH_MM = 2.54   # 100 mil, KiCad's default pin length
DEFAULT_TEXT_SIZE_MM = 1.27    # 50 mil, KiCad's default text size
DEFAULT_STROKE_MM = 0.254      # 10 mil, the stock library's body outline width
DEFAULT_PIN_NAME_OFFSET_MM = 0.508  # KiCad's default when a symbol has no (pin_names (offset ..))
MAX_COORD_MM = 1000.0
MAX_UNITS = 256
MAX_PIN_LENGTH_MM = 100.0
MAX_TEXT_MM = 50.0
TEXT_ROTATIONS = (0.0, 90.0)   # symbol text is horizontal or vertical
DEFAULT_ALPHA = 1.0            # colour fill opacity

# where a top-level item goes in a symbol block, and an item inside a unit block
TOP_ORDER = {h: i for i, h in enumerate(["extends", "body_styles", "power", "pin_numbers", "pin_names",
                                         "exclude_from_sim", "in_bom", "on_board", "in_pos_files",
                                         "duplicate_pin_numbers_are_jumpers", "property", "symbol",
                                         "embedded_fonts"])}
SUB_ORDER = {"unit_name": 0, **{g: 1 for g in GRAPHICS}, "pin": 2}


# ============================================================================ locating
def _file(library: str, project: str | None, write: bool) -> Path:
    LE.text(library, "library", 1000)
    p = Path(library)
    if p.suffix == ".kicad_sym":
        if not p.is_file():
            raise FileNotFoundError(f"No symbol library {p}")
        path = p
    elif write:
        if not project:
            raise ValueError("Edits go to a project library: give project, or a .kicad_sym path as library")
        _, path = SPM._project_lib(project, "sym", library)
        if not path.is_file():
            raise FileNotFoundError(f"Library file {path} is missing")
    else:
        path = SPM._sym_lib_path(library, project)
    return LE.guard_writable(path) if write else path


def _name_of(text: str, s: int) -> str:
    m = re.match(r'\(symbol\s+"((?:[^"\\]|\\.)*)"', text[s:s + 400])
    return LE.unesc(QStr(m.group(1))) if m else ""


def _sym_span(text: str, name: str) -> tuple[int, int, int]:
    """(start, end, index among the library's children) of symbol `name`."""
    root = text.index("(kicad_symbol_lib")
    for i, (s, e, h) in enumerate(LE.children(text, root)):
        if h == "symbol" and _name_of(text, s) == name:
            return s, e, i
    raise KeyError(f"No symbol {name!r} in the library. Try list_library_symbols.")


def _subs(block: str) -> list[tuple[int, int, int, int]]:
    """(start, end, unit, style) of each unit block (symbol "Name_U_S") inside a symbol block."""
    out = []
    for s, e, h in LE.children(block, 0):
        if h == "symbol":
            m = re.search(r"_(\d+)_(\d+)$", _name_of(block, s))
            if m:
                out.append((s, e, int(m.group(1)), int(m.group(2))))
    return out


def _edit(library: str, symbol: str, project: str | None, fn):
    """Read the library, let fn(block) -> (new_block, result) change one symbol, write it back."""
    LE.text(symbol, "symbol", 200)
    path = _file(library, project, write=True)
    text = LE.read(path)
    s, e, _ = _sym_span(text, symbol)
    new_block, result = fn(text[s:e])
    if new_block != text[s:e]:
        LE.write(path, text[:s] + new_block + text[e:])
        SC._lib_text.cache_clear()
    return result


def _own(block: str):
    tree = LE.parse(block)
    if LE.kid(tree, "extends") is not None:
        raise ValueError(f"{_name_of(block, 0)} is derived from {LE.unesc(LE.kid(tree, 'extends')[1])}: "
                         "edit pins, graphics and units on the parent symbol")
    return tree


def _demorgan(block: str) -> bool:
    tree = LE.parse(block)
    return LE.kid(tree, "body_styles") is not None or any(st == 2 for *_, st in _subs(block))


def _units(block: str) -> int:
    return max([u for *_, u, _st in _subs(block)] + [1])


def _ensure_sub(block: str, unit: int, style: int) -> tuple[str, int]:
    """The unit block (unit, style), created if missing; returns (block, its start)."""
    for s, _e, u, st in _subs(block):
        if (u, st) == (unit, style):
            return block, s
    base = _name_of(block, 0)
    block = LE.insert_child(block, 0, [Sym("symbol"), LE.esc(f"{base}_{unit}_{style}")], TOP_ORDER)
    for s, _e, u, st in _subs(block):
        if (u, st) == (unit, style):
            return block, s
    raise RuntimeError("unit block not created")


# ============================================================================ describing
def _tilde(v: str) -> str:
    """KiCad reads a lone '~' in a pin name / number / field value as empty."""
    return "" if v == "~" else v


def _r(v) -> float:
    return round(LE.fnum(v), 4)


def _hidden(node) -> bool:
    h = LE.kid(node, "hide")
    return (h is not None and (len(h) < 2 or str(h[1]) == "yes")) or any(
        isinstance(c, Sym) and c == "hide" for c in node[1:])


def _pin_desc(node, unit: int, style: int) -> dict:
    at = LE.kid(node, "at")
    ln = LE.kid(node, "length")
    d = {"number": _tilde(LE.unesc((LE.kid(node, "number") or [0, ""])[1])),
         "name": _tilde(LE.unesc((LE.kid(node, "name") or [0, ""])[1])),
         "type": str(node[1]), "shape": str(node[2]) if len(node) > 2 and not isinstance(node[2], list) else "line",
         "unit": unit, "style": style,
         "at": [_r(at[1]), _r(at[2]), _r(at[3]) if len(at) > 3 else 0.0], "length": _r(ln[1]) if ln else 0.0}
    if _hidden(node):
        d["hidden"] = True
    alts = [{"name": LE.unesc(a[1]), "type": str(a[2]), "shape": str(a[3])} for a in LE.kids(node, "alternate")]
    if alts:
        d["alternates"] = alts
    return d


def _fill_desc(node) -> str:
    f = LE.kid(node, "fill")
    if f is None:
        return "none"
    t = LE.kid(f, "type")
    kind = str(t[1]) if t else "none"
    if kind == "color":
        c = LE.kid(f, "color")
        return "#" + "".join(f"{int(LE.fnum(v)):02x}" for v in c[1:4]) if c else "none"
    return kind


def _xy(n) -> list[float]:
    return [_r(n[1]), _r(n[2])]


def _graphic_desc(node, unit: int, style: int, index: int) -> dict:
    k = str(node[0])
    d = {"kind": k, "unit": unit, "style": style, "index": index}
    if k in ("rectangle",):
        d.update(start=_xy(LE.kid(node, "start")), end=_xy(LE.kid(node, "end")))
    elif k in ("polyline", "bezier"):
        d["points"] = [_xy(p) for p in LE.kids(LE.kid(node, "pts") or [], "xy")]
    elif k == "circle":
        d.update(center=_xy(LE.kid(node, "center")), radius=_r(LE.kid(node, "radius")[1]))
    elif k == "arc":
        d.update(start=_xy(LE.kid(node, "start")), mid=_xy(LE.kid(node, "mid")), end=_xy(LE.kid(node, "end")))
    elif k in ("text", "text_box"):
        at = LE.kid(node, "at")
        font = LE.kid(LE.kid(node, "effects") or [], "font") or []
        size = LE.kid(font, "size")
        d.update(text=LE.unesc(node[1]), at=[_r(at[1]), _r(at[2]), _r(at[3]) if len(at) > 3 else 0.0],
                 size=_r(size[1]) if size else DEFAULT_TEXT_SIZE_MM)
    if k != "text":
        st = LE.kid(node, "stroke")
        w = LE.kid(st, "width") if st else None
        d["width"] = _r(w[1]) if w else 0.0
        d["fill"] = _fill_desc(node)
    return d


def _flag(tree, head: str, default: bool) -> bool:
    n = LE.kid(tree, head)
    return default if n is None or len(n) < 2 else str(n[1]) == "yes"


def _describe(text: str, name: str, file: Path) -> dict:
    s, e, _ = _sym_span(text, name)
    block = text[s:e]
    own = LE.parse(block)
    ext = LE.kid(own, "extends")
    body, line = block, [own]       # the symbol, what it extends, what that extends, ...
    if ext is not None:  # pins and graphics come from the root parent
        seen = {name}
        parent = LE.unesc(ext[1])
        while True:
            if parent in seen:
                raise ValueError(f"{name}: circular extends")
            seen.add(parent)
            ps, pe, _ = _sym_span(text, parent)
            body = text[ps:pe]
            line.append(LE.parse(body))
            pext = LE.kid(line[-1], "extends")
            if pext is None:
                break
            parent = LE.unesc(pext[1])
    tree = LE.parse(body)
    props = {}
    for src in reversed(line):
        for p in LE.kids(src, "property"):
            props[LE.unesc(p[1])] = _tilde(LE.unesc(p[2])) if len(p) > 2 and not isinstance(p[2], list) else ""
    flags_src = own if LE.kid(own, "in_bom") is not None else tree
    pn = LE.kid(flags_src, "pin_names")
    pnum = LE.kid(flags_src, "pin_numbers")
    power = LE.kid(flags_src, "power")
    off = LE.kid(pn, "offset") if pn else None
    pins, graphics, names = [], [], {}
    for ss, se, u, st in _subs(body):
        sub = LE.parse(body[ss:se])
        un = LE.kid(sub, "unit_name")
        if un is not None and len(un) > 1:
            names[str(u)] = LE.unesc(un[1])
        gi = 0
        for c in sub[2:]:
            if not isinstance(c, list) or not c:
                continue
            if c[0] == "pin":
                pins.append(_pin_desc(c, u, st))
            elif c[0] in GRAPHICS:
                graphics.append(_graphic_desc(c, u, st, gi))
                gi += 1
    return {"name": name, "file": str(file), "extends": LE.unesc(ext[1]) if ext is not None else None,
            "units": _units(body), "unit_names": names, "demorgan": _demorgan(body),
            "interchangeable": "ki_locked" not in props,
            "options": {"pin_name_offset_mm": _r(off[1]) if off else DEFAULT_PIN_NAME_OFFSET_MM,
                        "show_pin_names": not (pn is not None and _hidden(pn)),
                        "show_pin_numbers": not (pnum is not None and _hidden(pnum)),
                        "power": ("global" if len(power) < 2 else str(power[1])) if power is not None else "none",
                        "in_bom": _flag(flags_src, "in_bom", True), "on_board": _flag(flags_src, "on_board", True),
                        "exclude_from_sim": _flag(flags_src, "exclude_from_sim", False),
                        "in_pos_files": _flag(flags_src, "in_pos_files", True)},
            "properties": {k: v for k, v in props.items() if k != "ki_locked"},
            "pins": pins, "graphics": graphics}


@mcp.tool()
def get_library_symbol(library: str, symbol: str, project: str | None = None) -> dict:
    """One library symbol in full: options (pin-name offset, shown names/numbers, power, in_bom,
    on_board, sim, pos files), units / unit names / De Morgan / interchangeable, properties, pins
    (number, name, type, shape, unit, style, at [x,y,angle], length, hidden, alternates) and
    graphics (kind, unit, style, index, geometry, width, fill). library: nickname or .kicad_sym
    path. Derived symbols show their parent's pins and graphics. mm, Y up."""
    LE.text(symbol, "symbol", 200)
    path = _file(library, project, write=False)
    return _describe(LE.read(path), symbol, path)


# ============================================================================ pins
def _angle(orientation) -> float:
    key = orientation.lower() if isinstance(orientation, str) else orientation
    if isinstance(key, float) and key.is_integer():
        key = int(key)
    if isinstance(key, bool) or key not in ORIENT:
        raise ValueError(f"orientation must be right/up/left/down or 0/90/180/270, got {orientation!r}")
    return ORIENT[key]


def _alternates(alts) -> list:
    if alts is None:
        return []
    if not isinstance(alts, list):
        raise TypeError("alternates must be a list of {name, type, shape}")
    out = []
    for a in alts:
        if isinstance(a, (list, tuple)):
            a = dict(zip(("name", "type", "shape"), a))
        if not isinstance(a, dict):
            raise TypeError(f"alternate {a!r} must be {{name, type, shape}}")
        nm = LE.text(a.get("name"), "alternate name", 100)
        t = LE.choice(a.get("type", "bidirectional"), "alternate type", PIN_TYPES)
        sh = LE.choice(a.get("shape", "line"), "alternate shape", PIN_SHAPES)
        out.append([Sym("alternate"), LE.esc(nm), Sym(t), Sym(sh)])
    return out


def _font(size: float) -> list:
    return [Sym("effects"), [Sym("font"), [Sym("size"), LE.sym(size), LE.sym(size)]]]


def _pin_node(number, name, x, y, angle, type_, shape, length, hidden, alternates) -> list:
    node = [Sym("pin"), Sym(type_), Sym(shape), [Sym("at"), LE.sym(x), LE.sym(y), LE.sym(angle)],
            [Sym("length"), LE.sym(length)]]
    if hidden:
        node.append([Sym("hide"), Sym("yes")])
    node.append([Sym("name"), LE.esc(name), _font(DEFAULT_TEXT_SIZE_MM)])
    node.append([Sym("number"), LE.esc(number), _font(DEFAULT_TEXT_SIZE_MM)])
    node += alternates
    return node


def _pin_spans(block: str, number: str | None = None, unit: int | None = None, style: int | None = None):
    """(start, end, unit, style, node) of matching pins, in file order."""
    out = []
    for ss, _se, u, st in _subs(block):
        if (unit is not None and u != unit) or (style is not None and st != style):
            continue
        for ps, pe, h in LE.children(block, ss):
            if h == "pin":
                node = LE.parse(block[ps:pe])
                if number is None or _tilde(LE.unesc((LE.kid(node, "number") or [0, ""])[1])) == _tilde(number):
                    out.append((ps, pe, u, st, node))
    return out


def _unit_arg(unit, what="unit") -> int:
    if isinstance(unit, bool) or not isinstance(unit, int) or not 0 <= unit <= MAX_UNITS:
        raise ValueError(f"{what} must be an integer 0..{MAX_UNITS} (0 = common to all units), got {unit!r}")
    return unit


def _style_arg(style, allow_none=True):
    if style is None and allow_none:
        return None
    if isinstance(style, bool) or style not in (0, 1, 2):
        raise ValueError(f"style must be 1 (normal), 2 (De Morgan) or 0 (both), got {style!r}")
    return style


@mcp.tool()
def sym_add_pin(library: str, symbol: str, number: str, name: str = "~", x_mm: float = 0.0, y_mm: float = 0.0,
                orientation: str | int = "right", type: str = "passive", shape: str = "line",
                length_mm: float = DEFAULT_PIN_LENGTH_MM, unit: int = 1, style: int | None = None,
                hidden: bool = False, alternates: list | None = None, project: str | None = None) -> dict:
    """Add a pin to a library symbol. (x_mm, y_mm) is the connection point (Y up); orientation
    right/up/left/down (or 0/90/180/270) is the way the pin runs from it toward the body
    ("right" = pin on the body's left). unit 0 = common to all units; style None puts it on every
    body style (both, with De Morgan). alternates: [{"name","type","shape"}]. A number already used
    in that unit/style is refused."""
    num = LE.text(number, "pin number", 64)
    nm = LE.text(name, "pin name", 200)
    x, y = LE.num(x_mm, "x_mm", -MAX_COORD_MM, MAX_COORD_MM), LE.num(y_mm, "y_mm", -MAX_COORD_MM, MAX_COORD_MM)
    ang = _angle(orientation)
    LE.choice(type, "type", PIN_TYPES)
    LE.choice(shape, "shape", PIN_SHAPES)
    ln = LE.num(length_mm, "length_mm", 0, MAX_PIN_LENGTH_MM)
    u = _unit_arg(unit)
    st = _style_arg(style)
    alts = _alternates(alternates)
    if not isinstance(hidden, bool):
        raise TypeError("hidden must be true or false")

    def fn(block):
        _own(block)
        if u > _units(block):
            raise ValueError(f"{symbol} has {_units(block)} unit(s); add units with sym_set_units first")
        styles = [st] if st is not None else ([1, 2] if _demorgan(block) else [1])
        for s_ in styles:
            if _pin_spans(block, num, u, s_):
                raise ValueError(f"pin {num} already exists in unit {u} style {s_} (use sym_edit_pin)")
            block, ss = _ensure_sub(block, u, s_)
            block = LE.insert_child(block, ss, _pin_node(num, nm, x, y, ang, type, shape, ln, hidden, alts), SUB_ORDER)
        return block, {"pin": num, "unit": u, "styles": styles}
    return _edit(library, symbol, project, fn)


@mcp.tool()
def sym_edit_pin(library: str, symbol: str, number: str, unit: int | None = None, style: int | None = None,
                 new_number: str | None = None, name: str | None = None, x_mm: float | None = None,
                 y_mm: float | None = None, orientation: str | int | None = None, type: str | None = None,
                 shape: str | None = None, length_mm: float | None = None, hidden: bool | None = None,
                 alternates: list | None = None, project: str | None = None) -> dict:
    """Edit (move, rename, renumber, retype, reshape, resize, hide/show, set alternates of) every
    pin numbered `number`, optionally only in one unit / style. Unset arguments keep their value;
    alternates=[] removes them all."""
    num = LE.text(number, "pin number", 64)
    u = None if unit is None else _unit_arg(unit)
    st = _style_arg(style)
    nn = None if new_number is None else LE.text(new_number, "new_number", 64)
    nm = None if name is None else LE.text(name, "pin name", 200)
    x = None if x_mm is None else LE.num(x_mm, "x_mm", -MAX_COORD_MM, MAX_COORD_MM)
    y = None if y_mm is None else LE.num(y_mm, "y_mm", -MAX_COORD_MM, MAX_COORD_MM)
    ang = None if orientation is None else _angle(orientation)
    if type is not None:
        LE.choice(type, "type", PIN_TYPES)
    if shape is not None:
        LE.choice(shape, "shape", PIN_SHAPES)
    ln = None if length_mm is None else LE.num(length_mm, "length_mm", 0, MAX_PIN_LENGTH_MM)
    alts = None if alternates is None else _alternates(alternates)
    if hidden is not None and not isinstance(hidden, bool):
        raise TypeError("hidden must be true or false")

    def fn(block):
        _own(block)
        spans = _pin_spans(block, num, u, st)
        if not spans:
            raise KeyError(f"{symbol} has no pin {num!r}" + (f" in unit {u}" if u is not None else ""))
        if nn is not None and nn != num:
            for _s, _e, pu, pst, _n in spans:
                if _pin_spans(block, nn, pu, pst):
                    raise ValueError(f"pin {nn} already exists in unit {pu} style {pst}")
        for ps, pe, _u, _st, node in reversed(spans):
            if type is not None:
                node[1] = Sym(type)
            if shape is not None:
                node[2] = Sym(shape)
            at = LE.kid(node, "at")
            while len(at) < 4:
                at.append(Sym("0"))
            if x is not None:
                at[1] = LE.sym(x)
            if y is not None:
                at[2] = LE.sym(y)
            if ang is not None:
                at[3] = LE.sym(ang)
            if ln is not None:
                LE.tset(node, "length", LE.sym(ln))
            if hidden is not None:
                node[:] = [c for c in node if not (isinstance(c, Sym) and c == "hide")]
                LE.tdel(node, "hide")
                if hidden:
                    node.insert(node.index(LE.kid(node, "length")) + 1, [Sym("hide"), Sym("yes")])
            if nm is not None:
                LE.kid(node, "name")[1] = LE.esc(nm)
            if nn is not None:
                LE.kid(node, "number")[1] = LE.esc(nn)
            if alts is not None:
                LE.tdel(node, "alternate")
                node += alts
            block = LE.replace_span(block, ps, pe, node)
        return block, {"pin": nn or num, "edited": len(spans)}
    return _edit(library, symbol, project, fn)


@mcp.tool()
def sym_delete_pin(library: str, symbol: str, number: str, unit: int | None = None, style: int | None = None,
                   project: str | None = None) -> dict:
    """Delete every pin numbered `number` (optionally only in one unit / style)."""
    num = LE.text(number, "pin number", 64)
    u = None if unit is None else _unit_arg(unit)
    st = _style_arg(style)

    def fn(block):
        _own(block)
        spans = _pin_spans(block, num, u, st)
        if not spans:
            raise KeyError(f"{symbol} has no pin {num!r}")
        for ps, pe, *_ in reversed(spans):
            block = LE.remove_span(block, ps, pe)
        return block, {"deleted": num, "count": len(spans)}
    return _edit(library, symbol, project, fn)


@mcp.tool()
def sym_renumber_pins(library: str, symbol: str, mapping: dict, project: str | None = None) -> dict:
    """Renumber pins all at once: mapping {"old": "new", ...} (swaps allowed, e.g. {"1":"2","2":"1"}).
    Every old number must exist; a result with two pins of one number in a unit/style is refused."""
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("mapping must be a non-empty {old: new} dict")
    mp = {LE.text(str(k), "pin number", 64): LE.text(str(v), "pin number", 64) for k, v in mapping.items()}

    def fn(block):
        _own(block)
        spans = _pin_spans(block)
        have = {LE.unesc(LE.kid(n, "number")[1]) for *_, n in spans}
        missing = sorted(set(mp) - have)
        if missing:
            raise KeyError(f"{symbol} has no pin(s) {missing}")
        seen = {}
        for _s, _e, u, st, n in spans:
            old = LE.unesc(LE.kid(n, "number")[1])
            seen.setdefault((u, st), []).append(mp.get(old, old))
        before = {}
        for _s, _e, u, st, n in spans:
            before.setdefault((u, st), []).append(LE.unesc(LE.kid(n, "number")[1]))
        for k, lst in seen.items():
            dup = {x for x in lst if lst.count(x) > 1} - {x for x in before[k] if before[k].count(x) > 1}
            if dup:
                raise ValueError(f"renumbering would give two pins number {sorted(dup)} in unit {k[0]} style {k[1]}")
        changed = 0
        for ps, pe, _u, _st, node in reversed(spans):
            old = LE.unesc(LE.kid(node, "number")[1])
            if old in mp and mp[old] != old:
                LE.kid(node, "number")[1] = LE.esc(mp[old])
                block = LE.replace_span(block, ps, pe, node)
                changed += 1
        return block, {"renumbered": changed}
    return _edit(library, symbol, project, fn)


# ============================================================================ graphics
def _fill_node(fill) -> list:
    if not isinstance(fill, str):
        raise TypeError(f"fill must be none/outline/background or '#rrggbb', got {fill!r}")
    m = re.fullmatch(r"#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})", fill)
    if m:
        rgb = [int(g, 16) for g in m.groups()]
        return [Sym("fill"), [Sym("type"), Sym("color")],
                [Sym("color"), *(Sym(str(v)) for v in rgb), LE.sym(DEFAULT_ALPHA)]]
    LE.choice(fill, "fill", FILLS | {"#rrggbb"})
    return [Sym("fill"), [Sym("type"), Sym(fill)]]


def _stroke(width) -> list:
    w = LE.num(width, "width_mm", 0, MAX_TEXT_MM)
    return [Sym("stroke"), [Sym("width"), LE.sym(w)], [Sym("type"), Sym("default")]]


def _graphic_node(kind, g: dict) -> list:
    """Build a graphic node from a full spec dict (as _graphic_desc gives, plus arc angles)."""
    pt = lambda v, w: [Sym(w), *(LE.sym(c) for c in LE.pair(v, w, -MAX_COORD_MM, MAX_COORD_MM))]
    if kind == "rectangle":
        node = [Sym("rectangle"), pt(g.get("start"), "start"), pt(g.get("end"), "end")]
    elif kind == "polyline":
        pts = g.get("points")
        if not isinstance(pts, list) or len(pts) < 2:
            raise ValueError("polyline needs points [[x,y],[x,y],...] (at least 2)")
        node = [Sym("polyline"), [Sym("pts"), *(pt(p, "xy") for p in pts)]]
    elif kind == "circle":
        r = LE.num(g.get("radius"), "radius", 0, MAX_COORD_MM)
        if r <= 0:
            raise ValueError("radius must be > 0")
        node = [Sym("circle"), pt(g.get("center"), "center"), [Sym("radius"), LE.sym(r)]]
    elif kind == "arc":
        if g.get("center") is not None:
            cx, cy = LE.pair(g["center"], "center", -MAX_COORD_MM, MAX_COORD_MM)
            r = LE.num(g.get("radius"), "radius", 0, MAX_COORD_MM)
            a0 = LE.num(g.get("start_angle", 0), "start_angle", -720, 720)
            a1 = LE.num(g.get("end_angle", 90), "end_angle", -720, 720)
            if r <= 0 or a0 == a1:
                raise ValueError("arc needs radius > 0 and start_angle != end_angle")
            sx, sy, mx, my, ex, ey = LE.arc_mid(cx, cy, r, a0, a1)
            g = {**g, "start": [round(sx, 4), round(sy, 4)], "mid": [round(mx, 4), round(my, 4)],
                 "end": [round(ex, 4), round(ey, 4)]}
        s_, m_, e_ = (pt(g.get(k), k) for k in ("start", "mid", "end"))
        (sx, sy), (mx, my), (ex, ey) = ((LE.fnum(p[1]), LE.fnum(p[2])) for p in (s_, m_, e_))
        if (mx - sx) * (ey - my) - (my - sy) * (ex - mx) > 0:  # KiCad keeps symbol arcs clockwise (Y up)
            s_, e_ = [Sym("start"), *e_[1:]], [Sym("end"), *s_[1:]]
        node = [Sym("arc"), s_, m_, e_]
    elif kind == "text":
        t = LE.text(g.get("text"), "text", 500)
        x, y = LE.pair(g.get("at", [0, 0])[:2], "at", -MAX_COORD_MM, MAX_COORD_MM)
        rot = LE.num(g.get("rotation", 0), "rotation", 0, 360)
        if rot not in TEXT_ROTATIONS:
            raise ValueError(f"symbol text rotation must be one of {TEXT_ROTATIONS}")
        size = LE.num(g.get("size_mm", g.get("size", DEFAULT_TEXT_SIZE_MM)), "size_mm", 0.01, MAX_TEXT_MM)
        return [Sym("text"), LE.esc(t), [Sym("at"), LE.sym(x), LE.sym(y), LE.sym(rot)], _font(size)]
    else:
        raise ValueError(f"kind must be rectangle, polyline, circle, arc or text, got {kind!r}")
    return node + [_stroke(g.get("width_mm", g.get("width", DEFAULT_STROKE_MM))), _fill_node(g.get("fill", "none"))]


def _graphic_spans(block: str, unit: int, style: int):
    for ss, _se, u, st in _subs(block):
        if (u, st) == (unit, style):
            return [(s, e) for s, e, h in LE.children(block, ss) if h in GRAPHICS]
    return []


@mcp.tool()
def sym_add_graphic(library: str, symbol: str, kind: str, unit: int = 0, style: int = 1,
                    start: list[float] | None = None, end: list[float] | None = None,
                    points: list[list[float]] | None = None, center: list[float] | None = None,
                    radius: float | None = None, mid: list[float] | None = None,
                    start_angle: float | None = None, end_angle: float | None = None,
                    text: str | None = None, at: list[float] | None = None, size_mm: float = DEFAULT_TEXT_SIZE_MM,
                    rotation: float = 0.0, width_mm: float = DEFAULT_STROKE_MM, fill: str = "none",
                    project: str | None = None) -> dict:
    """Draw on a symbol body. kind: rectangle (start, end), polyline (points), circle (center,
    radius), arc (start, mid, end; or center, radius, start_angle, end_angle in degrees CCW),
    text (text, at [x,y], size_mm, rotation 0/90). fill: none / outline / background / '#rrggbb'.
    unit 0 = all units; style 1 normal, 2 De Morgan, 0 both. Returns {unit, style, index} for
    sym_edit_graphic / sym_delete_graphic."""
    u = _unit_arg(unit)
    st = _style_arg(style, allow_none=False)
    g = {"start": start, "end": end, "points": points, "center": center, "radius": radius, "mid": mid,
         "text": text, "at": at or [0, 0], "size_mm": size_mm, "rotation": rotation, "width_mm": width_mm,
         "fill": fill}
    if kind == "arc" and center is not None:
        g.update(start_angle=start_angle if start_angle is not None else 0.0,
                 end_angle=end_angle if end_angle is not None else 90.0)
    elif kind == "arc":
        g["center"] = None
    node = _graphic_node(kind, g)

    def fn(block):
        _own(block)
        if u > _units(block):
            raise ValueError(f"{symbol} has {_units(block)} unit(s); add units with sym_set_units first")
        block, ss = _ensure_sub(block, u, st)
        idx = len(_graphic_spans(block, u, st))
        block = LE.insert_child(block, ss, node, SUB_ORDER)
        return block, {"unit": u, "style": st, "index": idx, "kind": kind}
    return _edit(library, symbol, project, fn)


def _graphic_at(block, unit, style, index):
    spans = _graphic_spans(block, unit, style)
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(spans):
        raise KeyError(f"unit {unit} style {style} has {len(spans)} graphic(s); no index {index!r}")
    return spans[index]


@mcp.tool()
def sym_edit_graphic(library: str, symbol: str, unit: int, style: int, index: int,
                     start: list[float] | None = None, end: list[float] | None = None,
                     points: list[list[float]] | None = None, center: list[float] | None = None,
                     radius: float | None = None, mid: list[float] | None = None, text: str | None = None,
                     at: list[float] | None = None, size_mm: float | None = None, rotation: float | None = None,
                     width_mm: float | None = None, fill: str | None = None, project: str | None = None) -> dict:
    """Change one body graphic (unit, style, index from get_library_symbol / sym_add_graphic).
    Unset arguments keep their value."""
    u = _unit_arg(unit)
    st = _style_arg(style, allow_none=False)
    upd = {k: v for k, v in {"start": start, "end": end, "points": points, "center": center, "radius": radius,
                             "mid": mid, "text": text, "at": at, "size": size_mm, "rotation": rotation,
                             "width": width_mm, "fill": fill}.items() if v is not None}

    def fn(block):
        _own(block)
        s, e = _graphic_at(block, u, st, index)
        old = LE.parse(block[s:e])
        cur = _graphic_desc(old, u, st, index)
        if "at" in cur and "rotation" not in upd:
            cur["rotation"] = cur["at"][2]
        cur.update(upd)
        new = _graphic_node(cur["kind"], cur)
        return LE.replace_span(block, s, e, new), {"unit": u, "style": st, "index": index}
    return _edit(library, symbol, project, fn)


@mcp.tool()
def sym_delete_graphic(library: str, symbol: str, unit: int, style: int, index: int,
                       project: str | None = None) -> dict:
    """Delete one body graphic (unit, style, index). Later graphics in that unit move up one index."""
    u = _unit_arg(unit)
    st = _style_arg(style, allow_none=False)

    def fn(block):
        _own(block)
        s, e = _graphic_at(block, u, st, index)
        return LE.remove_span(block, s, e), {"deleted": index}
    return _edit(library, symbol, project, fn)


# ============================================================================ units
def _prop_node(name: str, value: str, hidden: bool = True) -> list:
    node = [Sym("property"), LE.esc(name), LE.esc(value), [Sym("at"), Sym("0"), Sym("0"), Sym("0")]]
    if hidden:
        node.append([Sym("hide"), Sym("yes")])
    node.append(_font(DEFAULT_TEXT_SIZE_MM))
    return node


def _prop_span(block: str, name: str):
    for s, e, h in LE.children(block, 0):
        if h == "property" and LE.unesc(LE.parse(block[s:e])[1]) == name:
            return s, e
    return None


@mcp.tool()
def sym_set_units(library: str, symbol: str, count: int | None = None, names: dict | None = None,
                  interchangeable: bool | None = None, demorgan: bool | None = None, copy_unit: int | None = None,
                  project: str | None = None) -> dict:
    """Units of a symbol: count (fewer drops the extra units with their pins and graphics; more adds
    units, empty or copied from copy_unit; KiCad forgets a trailing unit that is still empty when it
    saves, so give new units pins), names {"1": "Logic", "2": ""} ("" clears),
    interchangeable (False = units are not swappable), demorgan (True adds body style 2 with a copy
    of each unit's pins; False removes style 2)."""
    n = None if count is None else _unit_arg(count, "count")
    if n == 0:
        raise ValueError("count must be at least 1")
    cu = None if copy_unit is None else _unit_arg(copy_unit, "copy_unit")
    nm = {}
    if names is not None:
        if not isinstance(names, dict):
            raise TypeError("names must be {unit: name}")
        for k, v in names.items():
            try:
                ku = int(k)
            except (TypeError, ValueError):
                raise ValueError(f"names key {k!r} is not a unit number") from None
            nm[_unit_arg(ku)] = LE.text(v, "unit name", 100, empty=True) if v is not None else ""
    for v in (interchangeable, demorgan):
        if v is not None and not isinstance(v, bool):
            raise TypeError("interchangeable / demorgan must be true or false")

    def fn(block):
        _own(block)
        have = _units(block)
        base = _name_of(block, 0)
        if n is not None and n < have:
            for s, e, u, _st in reversed(_subs(block)):
                if u > n:
                    block = LE.remove_span(block, s, e)
        if n is not None and n > have:
            src = None
            if cu is not None:
                if not 1 <= cu <= have:
                    raise ValueError(f"copy_unit {cu} is not a unit of {symbol} (1..{have})")
                src = [(LE.parse(block[s:e]), st) for s, e, u, st in _subs(block) if u == cu]
            for u in range(have + 1, n + 1):
                if src:
                    for node, st in src:
                        c = [Sym("symbol"), LE.esc(f"{base}_{u}_{st}")] + [x for x in node[2:] if not (
                            isinstance(x, list) and x and x[0] == "unit_name")]
                        block = LE.insert_child(block, 0, c, TOP_ORDER)
                else:
                    block, _ = _ensure_sub(block, u, 1)
        total = n if n is not None else have
        for u, name in nm.items():
            if not 1 <= u <= total:
                raise ValueError(f"unit {u} does not exist ({symbol} has {total} unit(s))")
            block, ss = _ensure_sub(block, u, 1)
            spans = [(s, e) for s, e, h in LE.children(block, ss) if h == "unit_name"]
            for s, e in reversed(spans):
                block = LE.remove_span(block, s, e)
            if name:
                block, ss = _ensure_sub(block, u, 1)
                block = LE.insert_child(block, ss, [Sym("unit_name"), LE.esc(name)], SUB_ORDER)
        if interchangeable is not None:
            sp = _prop_span(block, "ki_locked")
            if interchangeable and sp:
                block = LE.remove_span(block, *sp)
            elif not interchangeable and not sp:
                block = LE.insert_child(block, 0, _prop_node("ki_locked", "", hidden=False), TOP_ORDER)
        if demorgan is True and not _demorgan(block):
            block = LE.insert_child(block, 0, [Sym("body_styles"), Sym("demorgan")], TOP_ORDER)
            for s, e, u, st in list(_subs(block)):
                if st != 1:
                    continue
                pins = [LE.parse(block[ps:pe]) for ps, pe, h in LE.children(block, s) if h == "pin"]
                if not pins:
                    continue
                # new style-2 blocks go after every existing unit block, so the spans of the
                # style-1 blocks still to visit stay valid
                block, ss = _ensure_sub(block, u, 2)
                for p in pins:
                    block = LE.insert_child(block, ss, p, SUB_ORDER)
        elif demorgan is False:
            for s, e, _u, st in reversed(_subs(block)):
                if st == 2:
                    block = LE.remove_span(block, s, e)
            for s, e, h in reversed(LE.children(block, 0)):
                if h == "body_styles":
                    block = LE.remove_span(block, s, e)
        out = {"units": _units(block), "demorgan": _demorgan(block)}
        used = {u for s, e, u, _st in _subs(block) if any(h != "unit_name" for *_x, h in LE.children(block, s))}
        empty = [u for u in range(1, out["units"] + 1) if u not in used]
        if empty:
            out["empty_units"] = empty  # KiCad drops trailing empty units when it saves: add pins to them
        return block, out
    return _edit(library, symbol, project, fn)


# ============================================================================ options
@mcp.tool()
def sym_set_options(library: str, symbol: str, pin_name_offset_mm: float | None = None,
                    show_pin_names: bool | None = None, show_pin_numbers: bool | None = None,
                    power: str | None = None, in_bom: bool | None = None, on_board: bool | None = None,
                    exclude_from_sim: bool | None = None, in_pos_files: bool | None = None,
                    project: str | None = None) -> dict:
    """Symbol options: pin-name offset (0 puts names outside, beside the pin), show pin names /
    numbers, power ("global" power symbol, "local", "none"), in BOM, on board, exclude from
    simulation, in position files. Unset arguments keep their value."""
    off = None if pin_name_offset_mm is None else LE.num(pin_name_offset_mm, "pin_name_offset_mm", 0, MAX_TEXT_MM)
    if power is not None:
        LE.choice(power, "power", POWER)
    flags = {"in_bom": in_bom, "on_board": on_board, "exclude_from_sim": exclude_from_sim,
             "in_pos_files": in_pos_files, "show_pin_names": show_pin_names, "show_pin_numbers": show_pin_numbers}
    for k, v in flags.items():
        if v is not None and not isinstance(v, bool):
            raise TypeError(f"{k} must be true or false")

    def set_top(block, node):
        for s, e, h in LE.children(block, 0):
            if h == node[0]:
                return LE.replace_span(block, s, e, node)
        return LE.insert_child(block, 0, node, TOP_ORDER)

    def get_top(block, head):
        for s, e, h in LE.children(block, 0):
            if h == head:
                return s, e, LE.parse(block[s:e])
        return None

    def drop_top(block, head):
        for s, e, h in reversed(LE.children(block, 0)):
            if h == head:
                block = LE.remove_span(block, s, e)
        return block

    def fn(block):
        for k in ("in_bom", "on_board", "exclude_from_sim", "in_pos_files"):
            if flags[k] is not None:
                block = set_top(block, [Sym(k), Sym("yes" if flags[k] else "no")])
        if power is not None:
            block = drop_top(block, "power")
            if power != "none":
                block = set_top(block, [Sym("power"), Sym(power)])
        if off is not None or show_pin_names is not None:
            cur = get_top(block, "pin_names")
            node = cur[2] if cur else [Sym("pin_names")]
            if off is not None:
                LE.tset(node, "offset", LE.sym(off), order=["offset", "hide"])
            if show_pin_names is not None:
                node[:] = [c for c in node if not (isinstance(c, Sym) and c == "hide")]
                LE.tdel(node, "hide")
                if not show_pin_names:
                    node.append([Sym("hide"), Sym("yes")])
            block = set_top(block, node)
        if show_pin_numbers is not None:
            block = drop_top(block, "pin_numbers")
            if not show_pin_numbers:
                block = set_top(block, [Sym("pin_numbers"), [Sym("hide"), Sym("yes")]])
        return block, {"ok": True}
    return _edit(library, symbol, project, fn)


# ============================================================================ derive
@mcp.tool()
def sym_derive(library: str, parent: str, name: str, fields: dict | None = None,
               project: str | None = None) -> dict:
    """Make `name` a derived symbol of `parent` (same library; KiCad's 'Derive from existing
    symbol'): it shares the parent's pins and graphics and has its own fields. fields
    {"Value": .., "Description": .., "Footprint": ..} override the parent's (Value defaults to name)."""
    LE.text(parent, "parent", 200)
    new = SPM._item_name(name, "name")
    fl = {}
    if fields is not None:
        if not isinstance(fields, dict):
            raise TypeError("fields must be {name: value}")
        fl = {LE.text(k, "field name", 100): LE.text(v, f"field {k}", 2000, empty=True) for k, v in fields.items()}
    fl.setdefault("Value", new)
    path = _file(library, project, write=True)
    text = LE.read(path)
    ps, pe, pidx = _sym_span(text, parent)
    try:
        _sym_span(text, new)
        raise FileExistsError(f"{new!r} already exists in the library")
    except KeyError:
        pass
    ptree = LE.parse(text[ps:pe])
    node = [Sym("symbol"), LE.esc(new), [Sym("extends"), LE.esc(parent)]]
    props = [p for p in LE.kids(ptree, "property")]
    seen = set()
    for p in props:
        k = LE.unesc(p[1])
        seen.add(k)
        if k in fl:
            p = list(p)
            p[2] = LE.esc(fl[k])
        node.append(p)
    for k, v in fl.items():
        if k not in seen:
            node.append(_prop_node(k, v))
    node.append([Sym("embedded_fonts"), Sym("no")])
    root = text.index("(kicad_symbol_lib")
    text = LE.insert_child(text, root, node, anchor=pidx + 1)
    LE.write(path, text)
    SC._lib_text.cache_clear()
    return {"symbol": new, "extends": parent}
