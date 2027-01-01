"""Schematic (.kicad_sch) editing without the GUI.

Coordinates are schematic millimetres, Y pointing down, like KiCad shows them. Keep things on the
1.27 mm grid (multiples of 1.27; 2.54 is a common spacing) so pins and wires actually connect.
"""
from __future__ import annotations

import math
import re
import uuid
from functools import lru_cache
from pathlib import Path

from ..kicad import sexpr as S
from . import text_size
from ..kicad.files import read_text, write_text
from ..calc.plane import on_segment
from ..kicad.paths import lib_tables
from ..answer import first
from ..app import SYMBOL_DIR, check_not_open, mcp

GRID = 1.27


def _snap(v: float) -> float:
    return round(round(v / GRID) * GRID, 4)


def _uuid() -> str:
    return str(uuid.uuid4())


# ----------------------------------------------------------------------------- symbol libraries
def _lib_file(lib: str, project_dir: Path | None) -> Path:
    tables = lib_tables("sym", project_dir, environ=False)
    if lib in tables and tables[lib].exists():
        return tables[lib]
    p = SYMBOL_DIR / f"{lib}.kicad_sym"
    if p.exists():
        return p
    raise FileNotFoundError(f"Symbol library {lib!r} not found (see list_symbol_libraries)")


@lru_cache(maxsize=32)
def _lib_text(path: str) -> str:
    return read_text(Path(path))


@lru_cache(maxsize=32)
def _lib_index(lib_text: str) -> dict[str, tuple[int, int]]:
    """Where each symbol of a library stands: {its name as written, quotes included: (start, end)}."""
    out: dict[str, tuple[int, int]] = {}
    for s, e in S.top_level_blocks(lib_text, "symbol"):
        if m := re.compile(r'\(symbol ("(?:[^"\\]|\\.)*")').match(lib_text, s):
            out.setdefault(m.group(1), (s, e))
    return out


def _lib_block(lib_text: str, name: str) -> str:
    at = _lib_index(lib_text).get(S.q(name))
    if at is None:
        raise KeyError(name)
    return lib_text[at[0]:at[1]]


def _prop_name(prop: str) -> str:
    m = re.match(r'\(property\s+"((?:[^"\\]|\\.)*)"', prop)
    return m.group(1) if m else ""


def _merge_derived_props(parent: str, child: str) -> tuple[str, list[str]]:
    """The properties of a derived symbol as KiCad flattens it: the parent's, in the parent's order,
    each replaced by the child's property of the same name, then the child's own new ones. A parent
    property the child does not name stays (Sim.Device / Sim.Pins of Q_NPN_BEC under MMBT3904,
    ki_locked of LM2903 under LM393): dropping it made ERC report lib_symbol_mismatch and left the
    part without its SPICE model. Returns (parent with its properties cut out, merged properties)."""
    child_props = [child[s:e] for s, e in S.top_level_blocks(child, "property")]
    by_name = {_prop_name(p): p for p in child_props}
    spans = list(S.top_level_blocks(parent, "property"))
    merged, seen = [], set()
    for s, e in spans:
        n = _prop_name(parent[s:e])
        merged.append(by_name.get(n, parent[s:e]))
        seen.add(n)
    merged += [p for p in child_props if _prop_name(p) not in seen]
    body = parent
    for s, e in reversed(spans):
        body = body[:s] + body[e:]
    return body, merged


_EXTENDS = re.compile(r'\(extends\s+"(?:[^"\\]|\\.)*"\)')


def _resolve_symbol(lib_id: str, project_dir: Path | None) -> str:
    """Return the symbol's text block ready to embed in lib_symbols (named 'Lib:Name')."""
    lib, name = lib_id.split(":", 1)
    text = _lib_text(str(_lib_file(lib, project_dir)))
    try:
        block = flat_block(text, name)
    except KeyError as e:
        if e.args[0] != name:
            raise KeyError(f"{lib_id} is derived from {e.args[0]!r}, which library {lib!r} doesn't have") from None
        near = near_symbols(name, lib)
        raise KeyError(f"No symbol {name!r} in library {lib!r}"
                       + (f"; near: {', '.join(near)}" if near else ". Try search_symbols.")) from None
    return block.replace(f"(symbol {S.q(name)}", f"(symbol {S.q(lib_id)}", 1)


def flat_block(lib_text: str, name: str, below: tuple = ()) -> str:
    """The symbol as KiCad places it: a derived one with the drawing of the symbol at the root of its line and the
    properties of all of them, the nearest one's winning (Interface_UART:MAX485E extends MAX481E extends LTC2850xS8)."""
    if name in below:
        raise ValueError(f"{name} is derived from itself: {' extends '.join([*below, name])}")
    block = _lib_block(lib_text, name)
    ext = _EXTENDS.search(block)
    if not ext:
        return block
    parent = S.parse(ext[0])[1]
    flat = flat_block(lib_text, parent, (*below, name))
    body, props = _merge_derived_props(flat, block)
    spans = list(S.top_level_blocks(flat, "property"))
    at = spans[0][0] if spans else body.index("\n") + 1
    body = body[:at] + "\n\t\t".join(props) + body[at:]
    old, new = S.q(parent)[:-1], S.q(name)[:-1]
    return body.replace(f"(symbol {old}_", f"(symbol {new}_").replace(f'(symbol {old}"', f'(symbol {new}"', 1)


def _lib_pins(block_tree, unit: int) -> list[dict]:
    pins = []
    for sub in S.find(block_tree, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", sub[1])
        u = int(m.group(1)) if m else 0
        if u not in (0, unit) or (m and int(m.group(2)) > 1):  # body style 2 = De Morgan alternate
            continue
        for p in S.find(sub, "pin"):
            at = S.first(p, "at")
            num = S.first(p, "number")
            nm = S.first(p, "name")
            pins.append({"number": num[1] if num else "", "name": nm[1] if nm else "",
                         "type": str(p[1]), "x": float(at[1]), "y": float(at[2]),
                         "angle": float(at[3]) if len(at) > 3 else 0.0,
                         "hidden": any(c == "hide" or isinstance(c, list) and c[:2] == ["hide", "yes"] for c in p[3:]),
                         "length": float(S.first(p, "length")[1]) if S.first(p, "length") else 0.0})
    return pins


def _xform(lx: float, ly: float, sx: float, sy: float, rot: float, mirror: str | None):
    """Library point (Y up) -> schematic point (Y down) for a symbol at (sx, sy, rot).
    Rotation is applied first, then the mirror, in screen space (mirror before rotation only
    agrees with KiCad at 0/180 degrees)."""
    r = math.radians(rot)
    x = lx * math.cos(r) - ly * math.sin(r)
    y = -(lx * math.sin(r) + ly * math.cos(r))  # to screen, Y down
    if mirror == "x":
        y = -y
    elif mirror == "y":
        x = -x
    return round(sx + x, 4), round(sy + y, 4)


# ----------------------------------------------------------------------------- schematic file
class Sch:
    def __init__(self, path: str):
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(f"No schematic at {self.path}")
        self.text = read_text(self.path)

    @property
    def tree(self):
        return S.parse_again(self.text)

    def root_uuid(self) -> str:
        return S.first(self.tree, "uuid")[1]

    def save(self):
        check_not_open(self.path)
        write_text(self.path, self.text)

    def insert(self, block: str):
        """Insert a top-level item before (sheet_instances ...) or the final ')'."""
        m = re.search(r"\n\t\(sheet_instances", self.text)
        i = m.start() + 1 if m else self.text.rstrip().rfind(")")
        self.text = self.text[:i] + "\t" + block.strip() + "\n" + self.text[i:]

    def ensure_lib_symbol(self, lib_id: str):
        if re.search(r"\(lib_symbols\b[\s\S]*?\(symbol " + re.escape(S.q(lib_id)), self.text[:self._lib_end()]):
            return
        block = _resolve_symbol(lib_id, self.path.parent)
        m = re.search(r"\(lib_symbols\s*\)", self.text)
        if m:
            self.text = self.text[:m.start()] + "(lib_symbols\n\t\t" + block + "\n\t)" + self.text[m.end():]
        else:
            s = self.text.index("(lib_symbols")
            e = S.block_end(self.text, s)
            self.text = self.text[:e - 1] + "\t" + block + "\n\t" + self.text[e - 1:]

    def set_lib_symbol(self, block: str):
        """This symbol's drawing in the sheet's own lib_symbols: put in, or in place of the one of that name."""
        name = S.parse(block)[1]
        at = self.text.index("(lib_symbols") if "(lib_symbols" in self.text else -1
        for s, e in S.top_level_blocks(self.text, "symbol", at) if at >= 0 else ():
            if S.parse(self.text[s:e])[1] == name:
                self.text = self.text[:s] + block + self.text[e:]
                return
        e = S.block_end(self.text, at)
        self.text = self.text[:e - 1].rstrip() + "\n\t\t" + block + "\n\t" + self.text[e - 1:]

    def lib_symbol_text(self, name: str) -> str:
        """The text of a symbol in the sheet's own lib_symbols."""
        at = self.text.index("(lib_symbols")
        for s, e in S.top_level_blocks(self.text, "symbol", at):
            if S.parse_again(self.text[s:e])[1] == name:
                return self.text[s:e]
        raise KeyError(f"No symbol {name!r} in {self.path.name}'s own symbols")

    def _lib_end(self) -> int:
        s = self.text.find("(lib_symbols")
        return S.block_end(self.text, s) if s >= 0 else 0

    def lib_symbol_tree(self, lib_id: str):
        # Parsing the whole sheet for every symbol made a big sheet's layout quadratic (97% of
        # auto_layout_schematic's time on a 100-pin sheet). The lib_symbols block is parsed once per
        # version of the text; callers get a copy, so nothing they change leaks into the cache.
        if getattr(self, "_libs_of", None) is not self.text:
            s = self.text.find("(lib_symbols")
            ls = S.parse_again(self.text[s:S.block_end(self.text, s)]) if s >= 0 else []
            self._libs = {}
            for sym in S.find(ls, "symbol"):
                self._libs.setdefault(str(sym[1]), sym)
            self._libs_of = self.text
        if lib_id not in self._libs:
            raise KeyError(lib_id)
        return S.copy_tree(self._libs[lib_id])

    def placed(self):
        """(start, end, tree) for each placed symbol."""
        for s, e in S.top_level_blocks(self.text, "symbol"):
            yield s, e, S.parse_again(self.text[s:e])

    def find_symbol(self, ref: str):
        for s, e, t in self.placed():
            if _prop(t, "Reference") == ref:
                return s, e, t
        raise KeyError(f"No symbol {ref!r} in {self.path.name}. Use list_schematic_symbols.")

    def find_units(self, ref: str) -> list:
        """Every placed symbol with this reference: one per placed unit of a multi-unit part."""
        out = [x for x in self.placed() if _prop(x[2], "Reference") == ref]
        if not out:
            raise KeyError(f"No symbol {ref!r} in {self.path.name}. Use list_schematic_symbols.")
        return out


def _prop(tree, name: str):
    for p in S.find(tree, "property"):
        if p[1] == name:
            return p[2]
    return None


def _lib_key(t) -> str:
    """The name a placed symbol's drawing has in the sheet's own lib_symbols: its lib_name, which KiCad writes when the
    drawing is not the library's (the pins of a simulation model, an older version), else its lib_id."""
    return str((S.first(t, "lib_name") or S.first(t, "lib_id"))[1])


def _sym_summary(t) -> dict:
    at = S.first(t, "at")
    mir = S.first(t, "mirror")
    return {"ref": _prop(t, "Reference"), "value": _prop(t, "Value"), "lib_id": S.first(t, "lib_id")[1],
            "footprint": _prop(t, "Footprint") or None, "x_mm": float(at[1]), "y_mm": float(at[2]),
            "rotation_deg": float(at[3]) if len(at) > 3 else 0.0,
            "mirror": str(mir[1]) if mir else None,
            "unit": int(S.first(t, "unit")[1]) if S.first(t, "unit") else 1}


def _is_power(sch: Sch, t) -> bool:
    """Whether a placed symbol is a power symbol: by its drawing, as KiCad asks it, and not by the library it came from. A project that was brought
    forward from KiCad 5 has them in <project>-rescue."""
    try:
        return S.first(sch.lib_symbol_tree(_lib_key(t)), "power") is not None
    except (KeyError, TypeError):
        return (_prop(t, "Reference") or "").startswith("#")


def _pin_positions(sch: Sch, t) -> list[dict]:
    info = _sym_summary(t)
    lib = sch.lib_symbol_tree(_lib_key(t))
    out = []
    for p in _lib_pins(lib, info["unit"]):
        x, y = _xform(p["x"], p["y"], info["x_mm"], info["y_mm"], info["rotation_deg"], info["mirror"])
        # direction pointing away from the body (pin angle points toward the body)
        a = math.radians(p["angle"] + 180)
        ox, oy = _xform(math.cos(a), math.sin(a), 0, 0, info["rotation_deg"], info["mirror"])
        out.append({"pin": f"{info['ref']}.{p['number']}", "name": p["name"], "type": p["type"],
                    "x_mm": x, "y_mm": y, "outward": [round(ox), round(oy)]})
    return out


def _field_spots(lib, unit: int, x: float, y: float, rot: float, mirror, ref: str, value: str) -> dict:
    """Where Reference and Value go so they sit clear of the body and the pins, like Eeschema's
    autoplace: a side with no pins (above/below, else right, else left), else outside the pins."""
    from .sch_router import _shape_boxes
    pts = [_xform(px, py, x, y, rot, mirror) for box in _shape_boxes(lib, unit) for px, py in box]
    pins = []
    for p in _lib_pins(lib, unit):
        a = math.radians(p["angle"])
        ex, ey = _xform(p["x"], p["y"], x, y, rot, mirror)
        rx, ry = _xform(p["x"] + p["length"] * math.cos(a), p["y"] + p["length"] * math.sin(a), x, y, rot, mirror)
        pins.append(((ex, ey), (rx, ry)))
    if not pts:
        pts = [q for seg in pins for q in seg] or [(x, y)]
    l, t = min(p[0] for p in pts), min(p[1] for p in pts)
    r, b = max(p[0] for p in pts), max(p[1] for p in pts)
    allp = pts + [q for seg in pins for q in seg]
    fl, ft = min(p[0] for p in allp), min(p[1] for p in allp)
    fr, fb = max(p[0] for p in allp), max(p[1] for p in allp)
    sides = set()
    for (ex, ey), (rx, ry) in pins:
        dx, dy = ex - rx, ey - ry
        if abs(dx) >= abs(dy) and abs(dx) > 1e-6:
            sides.add("right" if dx > 0 else "left")
        elif abs(dy) > 1e-6:
            sides.add("bottom" if dy > 0 else "top")
    h, gap = 1.27, 0.762
    wr, wv = text_size.width(ref), text_size.width(value)
    cx, cy = (l + r) / 2, (t + b) / 2
    if not {"top", "bottom"} & sides:
        out = {"Reference": (cx, t - gap - h / 2), "Value": (cx, b + gap + h / 2)}
    elif "right" not in sides:
        out = {"Reference": (r + gap + wr / 2, cy - h / 2 - 0.2), "Value": (r + gap + wv / 2, cy + h / 2 + 0.2)}
    elif "left" not in sides:
        out = {"Reference": (l - gap - wr / 2, cy - h / 2 - 0.2), "Value": (l - gap - wv / 2, cy + h / 2 + 0.2)}
    else:  # pins on every side: the free corners right of the body, where no pin or its wire lane goes
        rows = [ey for (ex, ey), (rx, ry) in pins if ex > rx + 1e-6]        # the wires that leave to the right
        room = text_size.height() / 2 + GRID
        out = {"Reference": (r + gap + wr / 2, min([t - gap - h / 2] + [v - room for v in rows])),
               "Value": (r + gap + wv / 2, max([b + gap + h / 2] + [v + room for v in rows]))}
    return {k: (round(px, 4), round(py, 4)) for k, (px, py) in out.items()}


def _next_ref(sch: Sch, prefix: str) -> str:
    """Next free number for prefix across the whole project (every sheet and sheet instance)."""
    from .hierarchy import used_refs
    used = set()
    for r in used_refs(sch.path, sch.text) | {_prop(t, "Reference") or "" for _, _, t in sch.placed()}:
        m = re.fullmatch(re.escape(prefix) + r"(\d+)", r)
        if m:
            used.add(int(m.group(1)))
    n = 1
    while n in used:
        n += 1
    return f"{prefix}{n}"


def installed_libs(folder: Path, pattern: str, kind: str) -> list[Path]:
    """KiCad's installed libraries of one kind ('*.kicad_sym' / '*.pretty' in folder). None at all is
    an error naming where it looked: an empty answer would read as 'nothing matches'."""
    libs = sorted(Path(folder).glob(pattern))
    if not libs:
        raise FileNotFoundError(f"No {kind} libraries loaded: nothing matching {pattern} in {folder} "
                                f"(KiCad's {kind} library folder; is KiCad installed there?)")
    return libs


# ----------------------------------------------------------------------------- tools
@mcp.tool()
def search_symbols(query: str, library: str | None = None, limit: int = 40) -> list[dict]:
    """Search KiCad's symbol libraries. All words must appear in 'Lib:Name' or the description.
    Returns lib_id (for add_symbol), description and default footprint."""
    words = query.lower().split()
    files = [_lib_file(library, None)] if library else installed_libs(SYMBOL_DIR, "*.kicad_sym", "symbol")
    hits = []
    for f in files:
        text = _lib_text(str(f))
        for m in _SYMBOL_NAME.finditer(text):
            name = m.group(1)
            head = text[m.start(): m.start() + 4000]
            desc = re.search(r'\(property "Description" "([^"]*)"', head)
            fp = re.search(r'\(property "Footprint" "([^"]*)"', head)
            hay = f"{f.stem}:{name} {desc.group(1) if desc else ''}".lower()
            if all(w in hay for w in words):
                hits.append({"lib_id": f"{f.stem}:{name}", "description": desc.group(1) if desc else "",
                             "footprint": fp.group(1) if fp else ""})
    if not hits and words:
        near = near_symbols(query.split(":", 1)[-1].replace(" ", ""), library)
        raise ValueError(f"no symbol matches {query!r}"
                         + (f"; nearest names: {', '.join(near)}" if near else
                            "; try fewer words, or make one with create_symbol"))
    return first(sorted(hits, key=lambda h: _rank(h["lib_id"], words)), limit)


def _rank(lib_id: str, words: list[str]) -> tuple:
    """Exact name first, then name prefix, then words in the name, then description-only matches;
    common libraries (Device, power, Connector) win ties; shorter names before longer."""
    lib, name = lib_id.lower().split(":", 1)
    q = " ".join(words)
    tier = (0 if name == q or name.replace("_", " ") == q else 1 if name.startswith(q) else
            2 if all(w in name for w in words) else 3)
    common = 0 if lib in ("device", "power", "connector", "connector_generic") else 1
    return tier, common, len(name), lib_id


def near_names(name: str, names, limit: int = 4) -> list[str]:
    """The names most like name, best first: the longest shared start (part numbers differ at the end), then
    the closest spelling. Case and punctuation don't count."""
    import os
    from difflib import SequenceMatcher
    plain = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
    want = plain(name)
    scored = []
    for n in names:
        have = plain(n)
        shared = len(os.path.commonprefix([want, have]))
        if shared < min(4, len(want)) and want not in have:
            m = SequenceMatcher(None, want, have)
            if m.real_quick_ratio() < 0.75 or m.quick_ratio() < 0.75 or m.ratio() < 0.75:
                continue
        scored.append((-shared, abs(len(have) - len(want)), n))
    return [n for *_, n in sorted(scored)[:limit]]


_SYMBOL_NAME = re.compile(r'^\t\(symbol "([^"]+)"', re.M)


def near_symbols(name: str, library: str | None = None, limit: int = 4) -> list[str]:
    """'Lib:Name' of the installed symbols whose names are most like name, those in library first."""
    ids = [f"{f.stem}:{n}" for f in installed_libs(SYMBOL_DIR, "*.kicad_sym", "symbol")
           for n in _SYMBOL_NAME.findall(_lib_text(str(f)))]
    by_name = {}
    for i in ids:
        by_name.setdefault(i.split(":", 1)[1], []).append(i)
    near = [i for n in near_names(name, by_name, 4 * limit) for i in by_name[n]]
    return sorted(near, key=lambda i: not i.startswith(f"{library}:"))[:limit]


@mcp.tool()
def list_symbol_libraries() -> list[str]:
    """Installed symbol library names."""
    return [p.stem for p in installed_libs(SYMBOL_DIR, "*.kicad_sym", "symbol")]


@mcp.tool()
def list_schematic_symbols(schematic_path: str) -> list[dict]:
    """Placed symbols: reference, value, lib_id, footprint, position (mm), rotation, mirror, unit."""
    sch = Sch(schematic_path)
    return [_sym_summary(t) for _, _, t in sch.placed()]


def _symbol_block(sch: Sch, lib_id: str, x: float, y: float, ref: str, value: str, footprint, rotation_deg: float,
                  mirror, unit: int, project: str, path: str, sym_uuid: str) -> str:
    """The sheet's text for a library symbol placed at (x, y)."""
    lib = sch.lib_symbol_tree(lib_id)
    is_power = S.first(lib, "power") is not None
    lib_block = _resolve_symbol(lib_id, sch.path.parent)
    spots = None if is_power else _field_spots(lib, unit, x, y, rotation_deg, mirror, ref, value)
    props = []
    for s, e in S.top_level_blocks(lib_block, "property"):
        ptext = lib_block[s:e]
        pt = S.parse(ptext)
        name = pt[1]
        if name.startswith("ki_"):
            continue
        val = {"Reference": ref, "Value": value}.get(name, pt[2])
        if name == "Footprint" and footprint is not None:
            val = footprint
        at = S.first(pt, "at")
        px, py = _xform(float(at[1]), float(at[2]), x, y, rotation_deg, mirror)
        pa = (float(at[3]) if len(at) > 3 else 0) + rotation_deg
        pa = pa % 180
        if spots and name in spots:  # readable spot beside the body, horizontal, centred
            px, py = spots[name]
            pa = 90 if round(rotation_deg) % 180 == 90 else 0  # KiCad turns field text with the symbol
            ptext = re.sub(r"\s*\(justify[^()]*\)", "", ptext)
        ptext = re.sub(r'^\(property\s+"(?:[^"\\]|\\.)*"\s+"(?:[^"\\]|\\.)*"',
                       f"(property {S.q(name)} {S.q(val)}", ptext, count=1)
        ptext = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)",
                       f"(at {S.fmt(px)} {S.fmt(py)} {S.fmt(pa)})", ptext, count=1)
        props.append(ptext)

    pins = _lib_pins(lib, unit)
    mirror_txt = f"\n\t\t(mirror {mirror})" if mirror in ("x", "y") else ""
    pin_txt = "".join(f"\n\t\t(pin {S.q(p['number'])}\n\t\t\t(uuid {S.q(_uuid())})\n\t\t)" for p in pins)
    return (
        f"(symbol\n\t\t(lib_id {S.q(lib_id)})\n\t\t(at {S.fmt(x)} {S.fmt(y)} {S.fmt(rotation_deg)}){mirror_txt}\n"
        f"\t\t(unit {unit})\n\t\t(exclude_from_sim no)\n\t\t(in_bom {'no' if is_power else 'yes'})\n"
        f"\t\t(on_board {'no' if is_power else 'yes'})\n\t\t(dnp no)\n\t\t(uuid {S.q(sym_uuid)})\n\t\t"
        + "\n\t\t".join(props) + pin_txt +
        f"\n\t\t(instances\n\t\t\t(project {S.q(project)}\n\t\t\t\t(path {S.q(path)}\n"
        f"\t\t\t\t\t(reference {S.q(ref)})\n\t\t\t\t\t(unit {unit})\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)"
    )


def power_blocks(sch: Sch, signs: list) -> list[str]:
    """The sheet's text for power symbols [(library id, value, x, y)], numbered on from those the design has."""
    from .hierarchy import instance_paths
    project, paths = instance_paths(sch.path)
    n = int(_next_ref(sch, "#PWR0").removeprefix("#PWR0"))
    return [_symbol_block(sch, lib_id, x, y, f"#PWR0{n + i}", value, None, 0, None, 1, project, paths[0], _uuid())
            for i, (lib_id, value, x, y) in enumerate(signs)]


@mcp.tool()
def add_symbol(schematic_path: str, lib_id: str, x_mm: float, y_mm: float, value: str | None = None,
               ref: str | None = None, footprint: str | None = None, rotation_deg: float = 0,
               mirror: str | None = None, unit: int = 1) -> dict:
    """Place a library symbol, e.g. lib_id='Device:R', 'Device:C', 'Device:LED', 'power:GND'.
    ref defaults to the next free number for the symbol's prefix (R1, R2, ...; #PWR01 for power).
    footprint like 'Resistor_SMD:R_0805_2012Metric' is needed later by sync_pcb_from_schematic.
    Position snaps to the 1.27 mm grid. Returns the symbol and its absolute pin positions.
    Multi-unit parts (LM324, 74HC00, ...): unit picks the unit (1 = A, 2 = B, ...); pass the same ref
    with another unit to place the next unit of that part (value/footprint default to the part's)."""
    sch = Sch(schematic_path)
    sch.ensure_lib_symbol(lib_id)
    lib = sch.lib_symbol_tree(lib_id)
    x, y = _snap(x_mm), _snap(y_mm)
    is_power = S.first(lib, "power") is not None
    prefix = _prop(lib, "Reference") or "U"
    units = max([int(m.group(1)) for sub in S.find(lib, "symbol")
                 if (m := re.search(r"_(\d+)_(\d+)$", sub[1]))] + [1])
    if isinstance(unit, bool) or not isinstance(unit, (int, float)) or unit not in range(1, units + 1):
        raise ValueError(f"{lib_id} has unit(s) 1..{units}; got unit={unit!r}")
    unit = int(unit)
    if ref is None or ref.endswith("?"):
        ref = _next_ref(sch, "#PWR0" if is_power else prefix.rstrip("?"))
    else:
        from .hierarchy import used_refs
        same = [t for _, _, t in sch.placed() if _prop(t, "Reference") == ref]
        if same and units > 1 and all(S.first(t, "lib_id")[1] == lib_id for t in same):
            if unit in {_sym_summary(t)["unit"] for t in same}:  # another unit of the same part is fine
                raise ValueError(f"{ref} unit {unit} is already placed")
            value = _prop(same[0], "Value") if value is None else value
            footprint = _prop(same[0], "Footprint") if footprint is None else footprint
        elif ref in used_refs(sch.path) | {_prop(t, "Reference") for t in same}:
            raise ValueError(f"Reference {ref} already used in this project")
    if value is None:
        value = _prop(lib, "Value") or lib_id.split(":")[1]

    from .hierarchy import fix_instances, instance_paths
    project, paths = instance_paths(sch.path)
    sym_uuid = _uuid()
    block = _symbol_block(sch, lib_id, x, y, ref, value, footprint, rotation_deg, mirror, unit, project, paths[0], sym_uuid)
    sch.insert(block)
    sch.save()
    if len(paths) > 1:  # reused sheet: one reference per copy
        fix_instances(sch.path)
    sch = Sch(schematic_path)
    t = next((t for _, _, t in sch.placed() if (S.first(t, "uuid") or [None, None])[1] == sym_uuid), None)
    if t is None:
        _, _, t = sch.find_symbol(ref)
    return {**_sym_summary(t), "pins": _pin_positions(sch, t)}


@mcp.tool()
def get_symbol_pins(schematic_path: str, ref: str) -> list[dict]:
    """Absolute pin positions of a placed symbol ('R1.1', x_mm, y_mm), with the pin's outward direction.
    For a multi-unit part, the pins of every placed unit."""
    sch = Sch(schematic_path)
    return [p for _, _, t in sch.find_units(ref) for p in _pin_positions(sch, t)]


def _pin_xy(sch: Sch, pin_ref: str):
    ref = pin_ref.rsplit(".", 1)[0]
    try:
        units = sch.find_units(ref)
    except KeyError:
        from .hierarchy import sheet_pin_xy
        sp = sheet_pin_xy(sch.path, pin_ref)
        if sp:
            return sp
        raise
    pins = [p for _, _, t in units for p in _pin_positions(sch, t)]  # every placed unit of the part
    for p in pins:
        if p["pin"] == pin_ref:
            return p
    raise KeyError(f"No pin {pin_ref!r}; pins: {[p['pin'] for p in pins]}")


def _junction_block(at) -> str:
    return (f"(junction\n\t\t(at {S.fmt(at[0])} {S.fmt(at[1])})\n\t\t(diameter 0)\n"
            f"\t\t(color 0 0 0 0)\n\t\t(uuid {S.q(_uuid())})\n\t)")


def _wire(points) -> str:
    pts = " ".join(f"(xy {S.fmt(x)} {S.fmt(y)})" for x, y in points)
    return (f"(wire\n\t\t(pts {pts})\n\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type default)\n\t\t)\n"
            f"\t\t(uuid {S.q(_uuid())})\n\t)")


@mcp.tool()
def add_wire(schematic_path: str, points_mm: list[list[float]]) -> str:
    """Draw wire segments through [[x,y],[x,y],...] (snapped to the 1.27 mm grid)."""
    sch = Sch(schematic_path)
    pts = [(_snap(x), _snap(y)) for x, y in points_mm]
    for a, b in zip(pts, pts[1:]):
        if a != b:
            sch.insert(_wire([a, b]))
    sch.save()
    return f"Added {len(pts) - 1} wire segment(s)"


@mcp.tool()
def connect_pins(schematic_path: str, from_pin: str, to_pin: str, vertical_first: bool = False) -> dict:
    """Wire two pins together ('R1.2' -> 'C1.1'). The wire is routed around symbol bodies on the grid
    and never touches another net (see route_schematic_nets); if no path exists both pins get a
    matching net label instead. Already-connected pins are left alone. vertical_first is ignored
    (kept for old callers)."""
    from .sch_router import route_schematic
    if from_pin == to_pin:
        raise ValueError("from_pin and to_pin are the same pin")
    name = re.sub(r"[^\w+\-./]", "_", f"{from_pin}_{to_pin}")
    r = route_schematic(schematic_path, {name: [from_pin, to_pin]}, physical=True)
    pts = [r["segments"][0][0]] + [s[1] for s in r["segments"]] if r["segments"] else []
    return {"from": from_pin, "to": to_pin, "points": pts, "wired": bool(r["wired"]),
            "labelled": bool(r["labelled"]), "already_connected": bool(r["skipped_already_connected"]),
            "segments": r["segments"]}


def _label_block(kind: str, text: str, x: float, y: float, angle: float) -> str:
    just = "right" if angle in (180, 270) else "left"
    eff = f"(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n\t\t\t(justify {just} bottom)\n\t\t)"
    if kind == "local":
        return f"(label {S.q(text)}\n\t\t(at {S.fmt(x)} {S.fmt(y)} {S.fmt(angle)})\n\t\t{eff}\n\t\t(uuid {S.q(_uuid())})\n\t)"
    shape = "bidirectional"
    head = "global_label" if kind == "global" else "hierarchical_label"
    extra = (f"\n\t\t(property \"Intersheetrefs\" \"${{INTERSHEET_REFS}}\"\n\t\t\t(at {S.fmt(x)} {S.fmt(y)} 0)"
             f"\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t\t(hide yes)\n\t\t\t)\n\t\t)"
             if kind == "global" else "")
    eff = eff.replace(" bottom)", ")")
    return (f"({head} {S.q(text)}\n\t\t(shape {shape})\n\t\t(at {S.fmt(x)} {S.fmt(y)} {S.fmt(angle)})\n\t\t{eff}"
            f"\n\t\t(uuid {S.q(_uuid())}){extra}\n\t)")


@mcp.tool()
def add_label(schematic_path: str, text: str, x_mm: float, y_mm: float, rotation_deg: float = 0,
              kind: str = "local") -> str:
    """Add a net label at a point. kind: 'local' (this sheet), 'global' (all sheets) or 'hierarchical'.
    A label touching a wire end or pin names that net."""
    if kind not in ("local", "global", "hierarchical"):
        raise ValueError("kind must be local, global or hierarchical")
    sch = Sch(schematic_path)
    sch.insert(_label_block(kind, text, _snap(x_mm), _snap(y_mm), rotation_deg))
    sch.save()
    return f"Added {kind} label {text!r}"


_DIR_ANGLE = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}


def _clear_stub_end(sch: "Sch", pin: str, p: dict, net: str, stub_mm: float) -> tuple:
    """Where a label stub out of `pin` can end: the usual stub length, made longer while a cell on it
    holds another net's wire, pin, label or junction (crossing the middle of a wire at right angles
    joins nothing, so that is allowed). A stub ending on (or passing an end of) another
    net's wire joins the two nets in KiCad, so a neighbour's power stub that runs across this pin's
    usual stub end would short them. With no clear stub the label sits on the pin end itself."""
    from . import sch_router as _R
    ox, oy = (round(v) for v in p["outward"])
    stub = max(1, int(round(stub_mm / GRID)))
    plain = (_snap(p["x_mm"] + ox * stub_mm), _snap(p["y_mm"] + oy * stub_mm))
    if (ox, oy) == (0, 0) or p.get("sheet"):
        return plain
    m = _R._Model(sch, by_name=True)
    c0 = (round(p["x_mm"] / GRID), round(p["y_mm"] / GRID))
    own = {m.comp(n) for kind, n, _ in m.occ.get(c0, []) if kind == "pin"}
    own |= {m.comp((k, net)) for k in ("L", "G", "H", "PWR") if (k, net) in m.uf.p}

    along = "H" if oy == 0 else "V"

    def foreign(cell, end):
        # crossing the middle of another wire at right angles joins nothing; anything else there does
        return any(m.comp(n) not in own and (end or kind != "wint" or orient == along)
                   for kind, n, orient in m.occ.get(cell, []))

    for k in range(stub, stub + 9):
        if not any(foreign((c0[0] + ox * i, c0[1] + oy * i), i == k) for i in range(1, k + 1)):
            return (_snap(p["x_mm"] + ox * k * GRID), _snap(p["y_mm"] + oy * k * GRID))
    return (p["x_mm"], p["y_mm"])  # no clear stub: the label sits on the pin's end itself


@mcp.tool()
def label_pin(schematic_path: str, pin: str, net: str, kind: str = "local", stub_mm: float = 2.54) -> dict:
    """Attach a pin to a named net: draws a short wire stub out of the pin and puts a net label on it
    (a longer stub when the usual one would touch another net's wire, pin, label or junction; on the
    pin itself, with no stub, when no stub up to 8 grid steps longer is clear).
    Every pin labelled with the same net name is connected. Simplest way to wire a schematic."""
    sch = Sch(schematic_path)
    p = _pin_xy(sch, pin)
    ox, oy = p["outward"]
    end = _clear_stub_end(sch, pin, p, net, stub_mm)
    if end != (p["x_mm"], p["y_mm"]):
        sch.insert(_wire([(p["x_mm"], p["y_mm"]), end]))
    sch.insert(_label_block(kind, net, end[0], end[1], _DIR_ANGLE.get((ox, oy), 0)))
    sch.save()
    return {"pin": pin, "net": net, "label_at": end, "stub": end != (p["x_mm"], p["y_mm"])}


@mcp.tool()
def connect_power(schematic_path: str, pin: str, power: str = "GND", stub_mm: float = 2.54,
                  ground_symbol: str | None = None) -> dict:
    """Connect a pin to a power net (power:GND, power:+3V3, power:VCC, ...). When a wire, pin or symbol
    already on that rail is a few grid steps away the pin is wired to it; otherwise a power symbol
    goes at the end of a short stub, upright (ground points down, supplies up). A note in the answer says so when there
    was no clear room for it.
    ground_symbol: how a GND rail is drawn: 'earth' (stem and three bars), 'gnd', 'gndref',
    'chassis' or a power lib_id; default: the project's style (set_schematic_style). The net stays
    the rail's name whichever is drawn."""
    lib_id = power if ":" in power else f"power:{power}"
    rail_value = None
    pinfo = _pin_xy(Sch(schematic_path), pin)
    if pinfo.get("type") == "no_connect":
        raise ValueError(f"{pin} ({pinfo.get('name')}) is a no-connect pin: KiCad never connects it to a net")
    if not lib_id.endswith("PWR_FLAG"):
        from .sch_power import _rail_value, join_rail, drawn_symbol
        rail_value = _rail_value(lib_id, Path(schematic_path).parent)
        j = join_rail(schematic_path, pin, rail_value)
        if j:
            return {"pin": pin, "power": lib_id, "symbol": None, "joined": True, "segments": j["segments"]}
        lib_id = drawn_symbol(lib_id, rail_value, ground_symbol, schematic_path)
    from .sch_power import power_spot
    from .sch_router import _mm
    sch = Sch(schematic_path)
    p = _pin_xy(sch, pin)
    stub = max(1, int(round(stub_mm / GRID)))
    spot = None if p.get("sheet") else power_spot(schematic_path, pin, lib_id, stub)
    sch = Sch(schematic_path)
    if spot:
        cells, rot, junction = spot
        pts = [(_mm(c[0]), _mm(c[1])) for c in cells]
        for u, v in zip(pts, pts[1:]):
            sch.insert(_wire([u, v]))
        a, end = pts[0], pts[-1]
        if junction:
            sch.insert(_junction_block(a))
    else:  # no clear spot: a plain stub out of the pin, the symbol still upright (ground down, supply up)
        from .sch_power import _rot_for, _natural
        from . import sch_router as _R
        ox, oy = (round(v) for v in p["outward"])
        nat = _natural(lib_id)
        c0 = (round(p["x_mm"] / GRID), round(p["y_mm"] / GRID))
        if (ox, oy) == (-nat[0], -nat[1]):  # facing away from it: out, then aside, so it hangs clear
            # far enough out that the symbol and its text, hanging back toward the part, clear its body
            steps = [(ox, oy)] * (stub + 3) + [(1, 0)] * 2
        else:
            steps = [(ox, oy)] * stub
        path, c = [], c0
        for st in steps:
            c = (c[0] + st[0], c[1] + st[1])
            path.append(c)
        m = _R._Model(sch, by_name=False)
        if any(c in m.occ for c in path):  # the stub would land on someone else's wire or pin: no stub
            end = (p["x_mm"], p["y_mm"])
        else:
            pts = [c0] + [path[i] for i in range(len(path)) if i == len(path) - 1 or steps[i] != steps[i + 1]]
            pts = [(_snap(q[0] * GRID), _snap(q[1] * GRID)) for q in pts]
            pts[0] = (p["x_mm"], p["y_mm"])
            for u, v in zip(pts, pts[1:]):
                sch.insert(_wire([u, v]))
            end = pts[-1]
        rot = _rot_for(lib_id, nat)
    sch.save()
    sym = add_symbol(schematic_path, lib_id, end[0], end[1], value=rail_value, rotation_deg=rot)
    return {"pin": pin, "power": lib_id, "net": rail_value, "symbol": sym["ref"], "at": list(end),
            **({} if spot else {"note": f"no clear room round {pin}: the symbol may lie on the part or on its neighbours"})}


@mcp.tool()
def add_power_flag(schematic_path: str, pin: str, stub_mm: float = 2.54) -> dict:
    """Mark the net at a pin as driven by a power source (power:PWR_FLAG). Use on nets fed from a
    connector or battery to clear ERC's 'Input Power pin not driven' error."""
    return connect_power(schematic_path, pin, "power:PWR_FLAG", stub_mm)


@mcp.tool()
def add_no_connect(schematic_path: str, pin: str) -> str:
    """Mark a pin as intentionally unconnected (silences ERC)."""
    sch = Sch(schematic_path)
    p = _pin_xy(sch, pin)
    sch.insert(f"(no_connect\n\t\t(at {S.fmt(p['x_mm'])} {S.fmt(p['y_mm'])})\n\t\t(uuid {S.q(_uuid())})\n\t)")
    sch.save()
    return f"No-connect on {pin}"


@mcp.tool()
def add_junction(schematic_path: str, x_mm: float, y_mm: float) -> str:
    """Add a junction dot where wires cross and should connect."""
    sch = Sch(schematic_path)
    sch.insert(f"(junction\n\t\t(at {S.fmt(_snap(x_mm))} {S.fmt(_snap(y_mm))})\n\t\t(diameter 0)\n"
               f"\t\t(color 0 0 0 0)\n\t\t(uuid {S.q(_uuid())})\n\t)")
    sch.save()
    return "Added junction"


def _delete_marks(schematic_path: str, head: str, x_mm: float, y_mm: float, tolerance_mm: float) -> list:
    """Remove the top-level `head` blocks (junction, no_connect) within tolerance of a point."""
    x, y, tol = (float(v) for v in (x_mm, y_mm, tolerance_mm))
    if not all(map(math.isfinite, (x, y, tol))) or not 0 <= tol <= 5:
        raise ValueError("x_mm, y_mm must be numbers and tolerance_mm 0..5")
    sch = Sch(schematic_path)
    hits = []
    for s, e in S.top_level_blocks(sch.text, head):
        at = S.first(S.parse(sch.text[s:e]), "at")
        if math.hypot(float(at[1]) - x, float(at[2]) - y) <= tol:
            hits.append((s, e, [float(at[1]), float(at[2])]))
    if not hits:
        raise KeyError(f"No {head} at ({x:g}, {y:g}); see list_schematic_items")
    for s, e, _ in reversed(hits):  # each block with its own line, as the add tool wrote it
        line_start = sch.text.rfind("\n", 0, s) + 1
        sch.text = sch.text[:line_start] + sch.text[e:].lstrip(" \t").removeprefix("\n")
    sch.save()
    return [at for _, _, at in hits]


@mcp.tool()
def delete_junction(schematic_path: str, x_mm: float, y_mm: float, tolerance_mm: float = 0.1) -> dict:
    """Delete the junction dot(s) within tolerance_mm of (x_mm, y_mm) (list_schematic_items gives
    them). Wires stay. KeyError when no junction is there."""
    at = _delete_marks(schematic_path, "junction", x_mm, y_mm, tolerance_mm)
    return {"deleted": len(at), "junctions": at}


@mcp.tool()
def delete_no_connect(schematic_path: str, pin: str) -> str:
    """Remove the no-connect flag from a pin ('U1.20'), so the pin can be wired or
    labelled. KeyError when the pin has no flag."""
    p = _pin_xy(Sch(schematic_path), pin)
    _delete_marks(schematic_path, "no_connect", p["x_mm"], p["y_mm"], 0.01)
    return f"No-connect removed from {pin}"


@mcp.tool()
def set_symbol_field(schematic_path: str, ref: str, field: str, value: str) -> dict:
    """Set a symbol field: 'Value', 'Footprint', 'Reference', 'Datasheet' or a custom field
    (custom fields are added hidden if missing)."""
    sch = Sch(schematic_path)
    s, e, t = sch.find_symbol(ref)
    block = sch.text[s:e]
    pat = re.compile(r'(\(property\s+' + re.escape(S.q(field)) + r'\s+)"(?:[^"\\]|\\.)*"')
    if pat.search(block):
        block = pat.sub(lambda m: m.group(1) + S.q(value), block, count=1)
    else:
        at = S.first(t, "at")
        new = (f"(property {S.q(field)} {S.q(value)}\n\t\t\t(at {at[1]} {at[2]} 0)\n\t\t\t(effects\n\t\t\t\t(font\n"
               f"\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t\t(hide yes)\n\t\t\t)\n\t\t)\n\t\t")
        i = block.index("(pin ") if "(pin " in block else block.index("(instances")
        block = block[:i] + new + block[i:]
    if field == "Reference":
        block = re.sub(r'(\(reference\s+)"[^"]*"', lambda m: m.group(1) + S.q(value), block)
    sch.text = sch.text[:s] + block + sch.text[e:]
    sch.save()
    return _sym_summary(S.parse(block))


_AT_RE = re.compile(r"\(at\s+(-?[\d.]+)\s+(-?[\d.]+)(?:\s+(-?[\d.]+))?\s*\)")


def _shift_block(block: str, dx: float, dy: float, rotation: float | None = None) -> str:
    """Shift every (at x y [r]) in an item by (dx, dy); optionally set the first rotation."""
    first = [True]

    def shift(m):
        x, y, r = float(m.group(1)) + dx, float(m.group(2)) + dy, m.group(3)
        if first[0] and rotation is not None:
            r = str(rotation)
        first[0] = False
        return f"(at {S.fmt(x)} {S.fmt(y)}" + (f" {S.fmt(float(r))}" if r is not None else "") + ")"

    return _AT_RE.sub(shift, block)


def _pk(x, y):
    """A point as KiCad compares it, in its own unit of 0.0001 mm: rounded to 0.01, a pin at 169.545 and the symbol on it came out as .54 and .55."""
    return (round(float(x), 4), round(float(y), 4))


@mcp.tool()
def move_schematic_symbol(schematic_path: str, ref: str, x_mm: float, y_mm: float,
                          relative: bool = False, rotation_deg: float | None = None, drag_wires: bool = True) -> dict:
    """Move a symbol (and its field labels) to (x_mm, y_mm), or by that offset when relative=True;
    rotation_deg turns it too. With drag_wires (default) the connections follow like a drag in
    Eeschema: a short stub that ends at a label, no-connect or power symbol moves rigidly with it
    (taking those along), any other wire is re-drawn to the new pin with a bend or two, a pin that touched
    another part's pin gets a wire to it, and labels, junctions, no-connect flags and power symbols
    sitting on its pins move too. Where no such drawing keeps every net as it was (the symbol or a wire
    would land on something else), nothing is written and the answer names the pins. A pin that had no
    connection and now touches one is in now_connected. drag_wires=False moves the symbol alone."""
    sch = Sch(schematic_path)
    s, e, t = sch.find_symbol(ref)
    info = _sym_summary(t)
    dx = _snap(x_mm if relative else x_mm - info["x_mm"])
    dy = _snap(y_mm if relative else y_mm - info["y_mm"])
    was = sch.text
    block = _shift_block(was[s:e], dx, dy, rotation_deg)
    counts, now = {}, {}
    if drag_wires and (dx or dy or rotation_deg is not None):
        from .nets_kept import joins, unlike
        before, trouble = joins(sch), ""
        for way in range(4):
            sch.text = was[:s] + block + was[e:]
            counts = _drag(sch, t, ref, rotation_deg is None or float(rotation_deg) == info["rotation_deg"], way)
            said, now = unlike(before, joins(sch))
            if not said:
                break
            trouble = trouble or said
        else:
            raise ValueError(f"moving {ref} there would {trouble}; nothing was written. Choose another place, or "
                             "drag_wires=False to move the symbol alone and wire it after")
    else:
        sch.text = was[:s] + block + was[e:]
    sch.save()
    out = _sym_summary(sch.find_symbol(ref)[2])
    if drag_wires:
        out.update(wires_moved=counts.get("moved", 0), wires_rerouted=counts.get("rerouted", 0))
    now = {q: on for q, on in now.items() if q.startswith(f"{ref}.")} or now
    return out | ({"now_connected": now} if now else {})


def _bent(o, newp, flat: bool, way: int) -> list:
    """The points of a wire from o to newp. way 0: one bend, flat at the pin or upright there; 1: the other one; 2 and 3: two bends,
    halfway across or halfway up (beside the line, when it is straight)."""
    if way > 1:
        i = way - 2
        half = _snap((o[i] + newp[i]) / 2) if abs(o[i] - newp[i]) > 2 * GRID - 1e-6 else o[i] + 2 * GRID
        pts = [list(o), list(o), list(newp), list(newp)]
        pts[1][i] = pts[2][i] = round(half, 4)
        return [p for p, before in zip(pts, [None, *pts]) if p != before]
    if abs(o[0] - newp[0]) < 1e-6 or abs(o[1] - newp[1]) < 1e-6:
        return [list(o), list(newp)]
    return [list(o), [o[0], newp[1]] if flat != (way == 1) else [newp[0], o[1]], list(newp)]


def _drag(sch, before, ref: str, rigid_ok: bool, way: int) -> dict:
    """What hung on a symbol's pins follows it, in sch.text, where the symbol already stands at its new place. before: the
    symbol's tree at the old one. way: how each wire that is drawn anew bends (_bent)."""
    old_pins = {p["pin"]: (p["x_mm"], p["y_mm"]) for p in _pin_positions(sch, before)}
    me, _, t2 = sch.find_symbol(ref)
    new_pins = {p["pin"]: (p["x_mm"], p["y_mm"]) for p in _pin_positions(sch, t2)}
    delta = {_pk(*old_pins[k]): (new_pins[k][0] - old_pins[k][0], new_pins[k][1] - old_pins[k][1], new_pins[k])
             for k in old_pins if k in new_pins}
    text = sch.text
    items = []  # (start, end, head, tree)
    for head in ("wire", "label", "global_label", "hierarchical_label", "no_connect", "junction", "symbol", "sheet"):
        for bs, be in S.top_level_blocks(text, head):
            items.append((bs, be, head, S.parse(text[bs:be])))
    wires = [(bs, be, [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(tr, "pts"), "xy")])
             for bs, be, h, tr in items if h == "wire"]
    wires = [w for w in wires if len(w[2]) == 2]
    at_pt: dict = {}         # what sits at each point, apart from wires
    sym_pins: dict = {}      # (start, end, is a power symbol) of the symbols with a pin there; a sheet's pin counts as a part's
    for bs, be, h, tr in items:
        if h in ("label", "global_label", "hierarchical_label", "no_connect", "junction"):
            a = S.first(tr, "at")
            at_pt.setdefault(_pk(a[1], a[2]), []).append((bs, be, h))
        elif h == "sheet":
            for pin in S.find(tr, "pin"):
                a = S.first(pin, "at")
                sym_pins.setdefault(_pk(a[1], a[2]), []).append((bs, be, False))
        elif h == "symbol" and bs != me and S.first(tr, "lib_id"):
            try:
                pins = _pin_positions(sch, tr)
            except KeyError:
                continue
            power = len(pins) == 1 and (_prop(tr, "Reference") or "").startswith("#")
            for p in pins:
                sym_pins.setdefault(_pk(p["x_mm"], p["y_mm"]), []).append((bs, be, power))
    ends: dict = {}
    for _, _, (a, b) in wires:
        ends[_pk(*a)] = ends.get(_pk(*a), 0) + 1
        ends[_pk(*b)] = ends.get(_pk(*b), 0) + 1
    edits = {}  # (start, end) -> new text
    drawn: list[str] = []
    moved_wires = rerouted = 0

    def shift_item(bs, be, ddx, ddy):
        edits[(bs, be)] = _shift_block(text[bs:be], ddx, ddy)

    def lines(pts):
        return [_wire([a, b]) for a, b in zip(pts, pts[1:])]

    for bs, be, (a, b) in wires:
        flat = abs(a[1] - b[1]) < 1e-6      # was horizontal: keep the pin end horizontal
        ka, kb = _pk(*a), _pk(*b)
        if ka in delta and kb in delta:      # from one of its pins to another: both ends go
            if ka != kb:
                edits[(bs, be)] = "\n\t".join(lines(_bent(delta[ka][2], delta[kb][2], flat, way)))
                moved_wires += 1
            continue
        for pin_end, other in ((a, b), (b, a)):
            k = _pk(*pin_end)
            if k not in delta:
                continue
            ddx, ddy, newp = delta[k]
            # a wire that others join along its middle (a dot, a label) stays as far as the joint nearest to the pin
            mid = [q for q, on in at_pt.items() if q not in (ka, kb) and any(h != "no_connect" for *_, h in on) and on_segment(q, a, b, 1e-4)]
            if mid:
                j = min(mid, key=lambda q: abs(q[0] - k[0]) + abs(q[1] - k[1]))  # noqa: B023
                edits[(bs, be)] = "\n\t".join(lines([list(other), list(j)]) + lines(_bent(j, newp, flat, way)))
                rerouted += 1
                continue
            ko = _pk(*other)
            others = sym_pins.get(ko, [])
            free = (ends.get(ko, 0) == 1 and all(pw for _, _, pw in others)
                    and not any(h == "junction" for _, _, h in at_pt.get(ko, [])))
            if rigid_ok and free:
                edits[(bs, be)] = _wire([[a[0] + ddx, a[1] + ddy], [b[0] + ddx, b[1] + ddy]])
                for ls, le, _ in at_pt.get(ko, []):
                    shift_item(ls, le, ddx, ddy)
                for ps, pe, _ in others:
                    shift_item(ps, pe, ddx, ddy)
                moved_wires += 1
            else:
                edits[(bs, be)] = "\n\t".join(lines(_bent(other, newp, flat, way)))
                rerouted += 1
    for k, (ddx, ddy, newp) in delta.items():
        for ls, le, _ in at_pt.get(k, []):       # labels / flags / junctions sitting right on a pin
            if (ls, le) not in edits:
                shift_item(ls, le, ddx, ddy)
        touching = sym_pins.get(k, [])
        for ps, pe, power in touching:           # so does a power symbol; another part's pin stays, and gets a wire
            if power and (ps, pe) not in edits:
                shift_item(ps, pe, ddx, ddy)
        if any(not power for *_, power in touching) and (ddx or ddy):
            drawn += lines(_bent(k, newp, False, way))
            rerouted += 1
    for (bs, be), new in sorted(edits.items(), reverse=True):
        text = text[:bs] + new + text[be:]
    sch.text = text
    for wire in drawn:
        sch.insert(wire)
    return {"moved": moved_wires, "rerouted": rerouted}


@mcp.tool()
def delete_symbol(schematic_path: str, ref: str) -> str:
    """Remove a placed symbol (wires and labels around it stay)."""
    sch = Sch(schematic_path)
    s, e, _ = sch.find_symbol(ref)
    line_start = sch.text.rfind("\n", 0, s) + 1
    sch.text = sch.text[:line_start] + sch.text[e:].lstrip(" \t").removeprefix("\n")
    sch.save()
    return f"Deleted {ref}"


@mcp.tool()
def list_schematic_items(schematic_path: str, region_mm: list[float] | None = None) -> dict:
    """Wires, labels, junctions and no-connects in the schematic. region_mm [x0, y0, x1, y1]: only what is in that
    rectangle or reaches into it, and the symbols there too."""
    if region_mm is not None:
        from .sch_project_more import schematic_items_in_region
        if len(region_mm) != 4:
            raise ValueError("region_mm must be [x0, y0, x1, y1]")
        return schematic_items_in_region(schematic_path, *region_mm)
    tree = Sch(schematic_path).tree
    wires = [[[float(xy[1]), float(xy[2])] for xy in S.find(S.first(w, "pts"), "xy")] for w in S.find(tree, "wire")]
    labels = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for l in S.find(tree, kind):
            at = S.first(l, "at")
            labels.append({"kind": kind, "text": l[1], "x_mm": float(at[1]), "y_mm": float(at[2])})
    pts = lambda h: [[float(S.first(j, "at")[1]), float(S.first(j, "at")[2])] for j in S.find(tree, h)]
    return {"wires": wires, "labels": labels, "junctions": pts("junction"), "no_connects": pts("no_connect")}
