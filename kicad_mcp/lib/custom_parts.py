"""Make parts that the stock libraries lack: a box symbol from a pin list, and a footprint from pads
or a pattern (row, dual-row, quad). Both go into project libraries registered in the project's
sym-lib-table / fp-lib-table, so add_symbol / place_footprint / sync find them as 'Lib:Name'.
After the custom-part tools of mixelpixx/KiCAD-MCP-Server (MIT); written fresh here."""
from __future__ import annotations

import json
import math
import re
import uuid
from pathlib import Path

import pcbnew

from ..kicad import sexpr as S
from ..kicad.files import write_text
from ..app import load_footprint, mcp

_PIN_TYPES = {"input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified", "power_in",
              "power_out", "open_collector", "open_emitter", "no_connect"}
_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-+]{0,63}$")
P = 2.54


def _check_name(kind: str, v: str):
    if not _NAME_RE.match(v or ""):
        raise ValueError(f"Bad {kind} {v!r}: letters, digits, _ . - + only (max 64, no spaces or ':')")


def _project_dir(project: str) -> Path:
    p = Path(project)
    if p.suffix in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        p = p.parent
    if not p.is_dir() or not list(p.glob("*.kicad_pro")):
        raise FileNotFoundError(f"No KiCad project in {p} (give the project folder or any of its files)")
    return p


def _register(table: Path, kind: str, lib: str, uri: str):
    """Add (lib (name lib) ...) to a project sym-lib-table / fp-lib-table if not there."""
    head = "sym_lib_table" if kind == "sym" else "fp_lib_table"
    text = table.read_text(encoding="utf-8") if table.exists() else f"({head}\n\t(version 7)\n)\n"
    if re.search(r'\(name\s+"' + re.escape(lib) + r'"\)', text):
        return False
    entry = f'\t(lib (name "{lib}") (type "KiCad") (uri "{uri}") (options "") (descr "Project library"))\n'
    i = text.rstrip().rfind(")")
    write_text(table, text[:i] + entry + text[i:])
    return True


def _eff(size=1.27, hide=False, justify=None):
    j = f" (justify {justify})" if justify else ""
    h = " (hide yes)" if hide else ""
    return f"(effects (font (size {size} {size})){j}{h})"


def _auto_side(p: dict) -> str:
    n, t = p.get("name", "").upper(), p.get("type", "passive")
    if t in ("power_in", "power_out") and re.match(r"^(GND|VSS|AGND|DGND|PGND|GNDA|GNDD|EP|PAD)", n):
        return "bottom"
    if t in ("power_in", "power_out") or re.match(r"^(VCC|VDD|V\+|VIN|VBAT|AVDD|DVDD|VDDA|VDDIO)", n):
        return "top"
    if re.match(r"^(GND|VSS)", n):
        return "bottom"
    if t in ("output", "tri_state", "open_collector", "open_emitter", "power_out"):
        return "right"
    return "left"


def _from_file(v, key: str, default=()):
    """v itself, or when it is the path of a JSON file, what the file has under key."""
    if not isinstance(v, str):
        return v
    d = json.loads(Path(v).read_text(encoding="utf-8"))
    if not isinstance(d, dict):
        raise ValueError(f"{v} must hold an object with {key}")
    return d.get(key, default)


# ----------------------------------------------------------------------------- symbols
@mcp.tool()
def create_symbol(project: str, name: str, pins: list[dict] | str, library: str | None = None, ref_prefix: str = "U",
                  footprint: str = "", description: str = "", datasheet: str = "", keywords: str = "",
                  overwrite: bool = False) -> dict:
    """Make a rectangular schematic symbol in a project library (default '<project>_lib').
    pins: [{"number":"1","name":"VCC","type":"power_in","side":"top"}, ...]; type is one of input,
    output, bidirectional, tri_state, passive, power_in, power_out, open_collector, open_emitter,
    no_connect, unspecified, free (default passive); side left/right/top/bottom (default: power to
    top, ground to bottom, outputs right, the rest left). Pins are spaced 2.54 mm in list order. Or
    the path of a JSON file with them, such as files.module of check(own_chip=...).
    footprint ('Lib:Name') is stored on the symbol so sync places the right part.
    Returns lib_id for add_symbol."""
    pd = _project_dir(project)
    library = library or f"{next(pd.glob('*.kicad_pro')).stem}_lib"
    _check_name("library", library)
    _check_name("symbol name", name)
    pins = _from_file(pins, "pins")
    if not pins:
        raise ValueError("pins is empty")
    if len(pins) > 400:
        raise ValueError("At most 400 pins")
    sides = {"left": [], "right": [], "top": [], "bottom": []}
    nums = set()
    for p in pins:
        num = str(p.get("number", "")).strip()
        if not num:
            raise ValueError(f"Pin without number: {p}")
        if num in nums:
            raise ValueError(f"Pin number {num} used twice")
        nums.add(num)
        t = p.get("type", "passive")
        if t not in _PIN_TYPES:
            raise ValueError(f"Pin {num}: type {t!r} not in {sorted(_PIN_TYPES)}")
        side = p.get("side") or _auto_side(p)
        if side not in sides:
            raise ValueError(f"Pin {num}: side must be left/right/top/bottom")
        sides[side].append({"number": num, "name": str(p.get("name", "") or "~"), "type": t})
    ch = 1.27 * 0.75  # rough glyph width at 1.27 mm
    longest = lambda lst: max((len(p["name"]) for p in lst), default=0)
    first = lambda n: (n - 1) // 2 * P  # first pin offset so every pin lands on the 2.54 grid
    w_text = (longest(sides["left"]) + longest(sides["right"])) * ch + 2 * P
    tb = max(len(sides["top"]), len(sides["bottom"]))
    w_pins = 2 * (max(first(tb), (tb - 1) * P - first(tb)) + P) if tb else 0
    half_w = math.ceil(max(w_text, w_pins, 4 * P) / 2 / P) * P
    lr = max(len(sides["left"]), len(sides["right"]))
    extent = max(first(lr), (lr - 1) * P - first(lr)) + P if lr else P
    # names of top/bottom pins print inside the box: leave room for them
    pad_tb = 2 * P if sides["top"] or sides["bottom"] else 0
    half_h = max(extent, 2 * P) + (pad_tb if lr else 0)
    half_h = math.ceil(half_h / P) * P
    L = P  # pin length
    pin_txt = []

    def pin(p, x, y, ang):
        pin_txt.append(f'\t\t\t(pin {p["type"]} line (at {S.fmt(x)} {S.fmt(y)} {ang}) (length {L})\n'
                       f'\t\t\t\t(name {S.q(p["name"])} {_eff()})\n\t\t\t\t(number {S.q(p["number"])} {_eff()})\n\t\t\t)')

    for side, lst in sides.items():
        f0 = first(len(lst))
        for i, p in enumerate(lst):
            if side in ("left", "right"):  # top to bottom (library Y is up)
                y = f0 - i * P
                pin(p, -half_w - L if side == "left" else half_w + L, y, 0 if side == "left" else 180)
            else:  # left to right
                x = -f0 + i * P
                pin(p, x, half_h + L if side == "top" else -half_h - L, 270 if side == "top" else 90)
    q = S.q
    block = (f'\t(symbol {q(name)}\n\t\t(pin_names (offset 1.016))\n\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n'
             f'\t\t(on_board yes)\n'
             f'\t\t(property "Reference" {q(ref_prefix)} (at {S.fmt(-half_w)} {S.fmt(half_h + 1.27)} 0) {_eff(justify="left bottom")})\n'
             f'\t\t(property "Value" {q(name)} (at {S.fmt(half_w)} {S.fmt(half_h + 1.27)} 0) {_eff(justify="right bottom")})\n'
             f'\t\t(property "Footprint" {q(footprint)} (at 0 {S.fmt(-half_h - 5.08)} 0) {_eff(hide=True)})\n'
             f'\t\t(property "Datasheet" {q(datasheet or "~")} (at 0 0 0) {_eff(hide=True)})\n'
             f'\t\t(property "Description" {q(description)} (at 0 0 0) {_eff(hide=True)})\n'
             + (f'\t\t(property "ki_keywords" {q(keywords)} (at 0 0 0) {_eff(hide=True)})\n' if keywords else "")
             + f'\t\t(symbol {q(name + "_0_1")}\n\t\t\t(rectangle (start {S.fmt(-half_w)} {S.fmt(half_h)}) '
             f'(end {S.fmt(half_w)} {S.fmt(-half_h)})\n\t\t\t\t(stroke (width 0.254) (type default)) (fill (type background))\n\t\t\t)\n\t\t)\n'
             f'\t\t(symbol {q(name + "_1_1")}\n' + "\n".join(pin_txt) + '\n\t\t)\n\t\t(embedded_fonts no)\n\t)')
    lib_file = pd / f"{library}.kicad_sym"
    text = lib_file.read_text(encoding="utf-8") if lib_file.exists() else \
        '(kicad_symbol_lib\n\t(version 20241209)\n\t(generator "kicad_mcp")\n\t(generator_version "10.0")\n)\n'
    for s, e in S.top_level_blocks(text, "symbol"):
        if text.startswith(f"(symbol {q(name)}", s):
            if not overwrite:
                raise FileExistsError(f"{library}:{name} exists; pass overwrite=True to replace it")
            text = text[:s].rstrip("\t") + text[e:].lstrip("\n")
            break
    i = text.rstrip().rfind(")")
    text = text[:i].rstrip("\n") + "\n" + block + "\n" + text[i:]
    write_text(lib_file, text)
    registered = _register(pd / "sym-lib-table", "sym", library, f"${{KIPRJMOD}}/{library}.kicad_sym")
    from ..sch import schematic as sc
    sc._lib_text.cache_clear()
    sc._resolve_symbol(f"{library}:{name}", pd)  # parses back, or raises
    return {"lib_id": f"{library}:{name}", "file": str(lib_file), "pins": len(pins),
            "size_mm": [2 * half_w, 2 * half_h], "registered_table": registered,
            "pins_by_side": {k: [p["number"] for p in v] for k, v in sides.items() if v}}


# ----------------------------------------------------------------------------- footprints
def _pattern_pads(pat: dict) -> list[dict]:
    kind = pat.get("kind", "row")
    n = int(pat.get("pins", 0))
    pitch = float(pat.get("pitch_mm", 2.54))
    pw, ph = (pat.get("pad_mm") or [1.7, 1.7])[:2]
    drill = pat.get("drill_mm")
    typ = "tht" if drill else "smd"
    if n < 1 or n > 1000:
        raise ValueError("pattern pins must be 1..1000")
    pads = []
    if kind == "row":
        for i in range(n):
            pads.append({"number": str(i + 1), "x_mm": 0, "y_mm": i * pitch})
    elif kind == "dual":
        if n % 2:
            raise ValueError("dual pattern needs an even pin count")
        span = float(pat.get("span_mm", 7.62))
        h = n // 2
        for i in range(h):
            pads.append({"number": str(i + 1), "x_mm": -span / 2, "y_mm": i * pitch})
        for i in range(h):
            pads.append({"number": str(h + i + 1), "x_mm": span / 2, "y_mm": (h - 1 - i) * pitch})
    elif kind == "quad":
        if n % 4:
            raise ValueError("quad pattern needs a pin count divisible by 4")
        span = float(pat.get("span_mm", 7.0))
        q = n // 4
        c = (q - 1) * pitch / 2
        for i in range(q):  # left side, top to bottom, then bottom, right (bottom to top), top
            pads.append({"number": str(i + 1), "x_mm": -span / 2, "y_mm": -c + i * pitch, "rot": 0})
        for i in range(q):
            pads.append({"number": str(q + i + 1), "x_mm": -c + i * pitch, "y_mm": span / 2, "rot": 90})
        for i in range(q):
            pads.append({"number": str(2 * q + i + 1), "x_mm": span / 2, "y_mm": c - i * pitch, "rot": 0})
        for i in range(q):
            pads.append({"number": str(3 * q + i + 1), "x_mm": c - i * pitch, "y_mm": -span / 2, "rot": 90})
    else:
        raise ValueError("pattern kind must be row, dual or quad")
    if kind != "quad":  # centre the pattern on the origin
        cy = (max(p["y_mm"] for p in pads) + min(p["y_mm"] for p in pads)) / 2
        for p in pads:
            p["y_mm"] -= cy
    for p in pads:
        p.update(w_mm=pw, h_mm=ph, type=typ)
        if drill:
            p["drill_mm"] = drill
    if pat.get("thermal_pad_mm"):
        tw, th = pat["thermal_pad_mm"][:2]
        pads.append({"number": str(n + 1), "x_mm": 0, "y_mm": 0, "w_mm": tw, "h_mm": th, "type": "smd", "shape": "rect"})
    return pads


@mcp.tool()
def create_footprint(project: str, name: str, pads: list[dict] | str | None = None, pattern: dict | None = None,
                     library: str | None = None, body_mm: list[float] | None = None, courtyard_margin_mm: float = 0.25,
                     description: str = "", keywords: str = "", datasheet: str = "", overwrite: bool = False) -> dict:
    """Make a footprint in a project library (default '<project>_lib.pretty').
    datasheet: the drawing the pad positions were taken from (a link or document name); fab_package
    and check_board refuse a project footprint that names none, so a guessed footprint never ships.
    Either pads (or the path of a JSON file with them, such as files.module of check(own_chip=...)): [{"number":"1","x_mm":0,"y_mm":0,"w_mm":1.5,"h_mm":1.0,"type":"smd"|"tht"|"npth",
    "shape":"roundrect"|"rect"|"circle"|"oval","drill_mm":0.8,"rot":0}, ...]
    or pattern: {"kind":"row"|"dual"|"quad","pins":8,"pitch_mm":1.27,"span_mm":5.4,"pad_mm":[1.5,0.6],
    "drill_mm":null,"thermal_pad_mm":[3,3]} (row = header/connector, dual = SOIC/DIP style numbered
    down then up, quad = QFP/QFN style counter-clockwise). Pad 1 of a through-hole part is square.
    Adds a courtyard, a fab outline (body_mm [w,h] or the pad extent) and a silkscreen outline clear
    of the pads. Returns the 'Lib:Name' to use as a symbol's Footprint."""
    pd = _project_dir(project)
    library = library or f"{next(pd.glob('*.kicad_pro')).stem}_lib"
    _check_name("library", library)
    _check_name("footprint name", name)
    if pattern:
        pads = _pattern_pads(pattern)
    if isinstance(pads, str):
        body_mm = body_mm or _from_file(pads, "body_mm", None)
        datasheet = datasheet or _from_file(pads, "datasheet", "")
    pads = _from_file(pads, "pads")
    if not pads:
        raise ValueError("Give pads or pattern")
    lines, nums = [], []
    xs, ys = [], []
    any_tht = False
    for i, p in enumerate(pads):
        num = str(p.get("number", ""))
        t = p.get("type", "smd")
        if t not in ("smd", "tht", "npth"):
            raise ValueError(f"pad {num}: type must be smd, tht or npth")
        w, h = float(p.get("w_mm", 1.0)), float(p.get("h_mm", p.get("w_mm", 1.0)))
        if not (0.05 <= w <= 100 and 0.05 <= h <= 100):
            raise ValueError(f"pad {num}: size out of range")
        x, y, rot = float(p.get("x_mm", 0)), float(p.get("y_mm", 0)), float(p.get("rot", 0))
        shape = p.get("shape") or ("rect" if t == "tht" and num == "1" else
                                   "circle" if t != "smd" and abs(w - h) < 1e-6 else
                                   "oval" if t != "smd" else "roundrect")
        if shape not in ("rect", "roundrect", "circle", "oval"):
            raise ValueError(f"pad {num}: shape must be rect, roundrect, circle or oval")
        r = math.radians(rot)
        ex = abs(w / 2 * math.cos(r)) + abs(h / 2 * math.sin(r))
        ey = abs(w / 2 * math.sin(r)) + abs(h / 2 * math.cos(r))
        xs += [x - ex, x + ex]
        ys += [y - ey, y + ey]
        at = f"(at {S.fmt(x)} {S.fmt(y)}{' ' + S.fmt(rot) if rot else ''})"
        if t == "smd":
            body = f'smd {shape} {at} (size {S.fmt(w)} {S.fmt(h)}) (layers "F.Cu" "F.Mask" "F.Paste")'
        else:
            d = float(p.get("drill_mm") or 0)
            if d <= 0 or d >= min(w, h) + (0.001 if t == "npth" else -0.15):
                raise ValueError(f"pad {num}: drill_mm must be > 0 and leave copper around it (pad {w}x{h})")
            any_tht = any_tht or t == "tht"
            kind = "thru_hole" if t == "tht" else "np_thru_hole"
            body = (f'{kind} {shape} {at} (size {S.fmt(w)} {S.fmt(h)}) (drill {S.fmt(d)}) '
                    f'(layers "*.Cu" "*.Mask")')
            if t == "npth":
                num = ""
        rr = " (roundrect_rratio 0.25)" if shape == "roundrect" else ""
        lines.append(f'\t(pad {S.q(num)} {body}{rr} (uuid "{uuid.uuid4()}"))')
        nums.append(num)
    boxes = [(nums[i], xs[2 * i], ys[2 * i], xs[2 * i + 1], ys[2 * i + 1]) for i in range(len(nums))]
    for i, (n1, l1, t1, r1, b1) in enumerate(boxes):  # shorted pins would go straight to the fab
        for n2, l2, t2, r2, b2 in boxes[i + 1:]:
            if n1 != n2 and not (r1 <= l2 or r2 <= l1 or b1 <= t2 or b2 <= t1):
                raise ValueError(f"pads {n1 or 'NPTH'} and {n2 or 'NPTH'} overlap: use smaller pads or a "
                                 "larger pitch/span")
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if body_mm:
        bw, bh = body_mm[:2]
        bx0, bx1, by0, by1 = -bw / 2, bw / 2, -bh / 2, bh / 2
    else:
        bx0, bx1, by0, by1 = x0, x1, y0, y1
    m = courtyard_margin_mm
    cx0, cx1 = round(min(x0, bx0) - m, 2), round(max(x1, bx1) + m, 2)
    cy0, cy1 = round(min(y0, by0) - m, 2), round(max(y1, by1) + m, 2)

    def rect(a, b, c, d, layer, width):
        return (f'\t(fp_rect (start {S.fmt(a)} {S.fmt(b)}) (end {S.fmt(c)} {S.fmt(d)}) '
                f'(stroke (width {width}) (type solid)) (fill no) (layer "{layer}") (uuid "{uuid.uuid4()}"))')

    # silkscreen: body outline if it clears the pads by 0.2 mm, else an outline just outside the pads
    sw, gap = 0.12, 0.2 + 0.06
    if body_mm and (bx0 < x0 - gap and bx1 > x1 + gap and by0 < y0 - gap and by1 > y1 + gap):
        sx0, sy0, sx1, sy1 = bx0, by0, bx1, by1
    else:
        sx0, sy0, sx1, sy1 = x0 - gap, y0 - gap, x1 + gap, y1 + gap
        cx0, cy0 = min(cx0, round(sx0 - 0.1, 2)), min(cy0, round(sy0 - 0.1, 2))
        cx1, cy1 = max(cx1, round(sx1 + 0.1, 2)), max(cy1, round(sy1 + 0.1, 2))
    p1 = next((p for p in pads if str(p.get("number")) == "1"), None)
    marker = ""
    if p1 is not None:  # pin-1 dot outside the silk outline, nearest pad 1's corner
        mx = sx0 - 0.5 if float(p1.get("x_mm", 0)) <= (x0 + x1) / 2 else sx1 + 0.5
        my = sy0 - 0.5 if float(p1.get("y_mm", 0)) <= (y0 + y1) / 2 else sy1 + 0.5
        px, py = float(p1.get("x_mm", 0)), float(p1.get("y_mm", 0))
        if any(math.dist((mx, my), (float(p.get("x_mm", 0)), float(p.get("y_mm", 0)))) < math.dist((mx, my), (px, py)) - 0.001 for p in pads):
            # pad 1 in the middle of a side (a PLCC): at the corner the dot would mark the pad there, so it goes straight out from pad 1
            mx, my = (mx, py) if min(px - sx0, sx1 - px) <= min(py - sy0, sy1 - py) else (px, my)
        marker = (f'\t(fp_circle (center {S.fmt(mx)} {S.fmt(my)}) (end {S.fmt(mx + 0.15)} {S.fmt(my)}) '
                  f'(stroke (width 0.12) (type solid)) (fill yes) (layer "F.SilkS") (uuid "{uuid.uuid4()}"))')
        cx0, cy0 = min(cx0, round(mx - 0.4, 2)), min(cy0, round(my - 0.4, 2))
        cx1, cy1 = max(cx1, round(mx + 0.4, 2)), max(cy1, round(my + 0.4, 2))
    q = S.q
    txt = (f'(footprint {q(name)}\n\t(version 20241229)\n\t(generator "kicad_mcp")\n\t(generator_version "10.0")\n'
           f'\t(layer "F.Cu")\n\t(descr {q(description)})\n\t(tags {q(keywords)})\n'
           f'\t(property "Reference" "REF**" (at 0 {S.fmt(cy0 - 1)} 0) (layer "F.SilkS") (uuid "{uuid.uuid4()}") '
           f'(effects (font (size 1 1) (thickness 0.15))))\n'
           f'\t(property "Value" {q(name)} (at 0 {S.fmt(cy1 + 1)} 0) (layer "F.Fab") (uuid "{uuid.uuid4()}") '
           f'(effects (font (size 1 1) (thickness 0.15))))\n'
           f'\t(property "Datasheet" {q(datasheet.strip())} (at 0 0 0) (layer "F.Fab") (hide yes) '
           f'(uuid "{uuid.uuid4()}") (effects (font (size 1.27 1.27) (thickness 0.15))))\n'
           f'\t(attr {"through_hole" if any_tht else "smd"})\n'
           + rect(cx0, cy0, cx1, cy1, "F.CrtYd", 0.05) + "\n"
           + rect(bx0, by0, bx1, by1, "F.Fab", 0.1) + "\n"
           + rect(sx0, sy0, sx1, sy1, "F.SilkS", sw) + "\n"
           + (marker + "\n" if marker else "")
           + "\n".join(lines) + "\n\t(embedded_fonts no)\n)\n")
    lib_dir = pd / f"{library}.pretty"
    lib_dir.mkdir(exist_ok=True)
    f = lib_dir / f"{name}.kicad_mod"
    if f.exists() and not overwrite:
        raise FileExistsError(f"{library}:{name} exists; pass overwrite=True to replace it")
    write_text(f, txt)
    registered = _register(pd / "fp-lib-table", "fp", library, f"${{KIPRJMOD}}/{library}.pretty")
    try:
        fp = load_footprint(f"{library}:{name}", pd)
    except Exception as e:
        f.unlink()
        raise RuntimeError(f"KiCad could not read the generated footprint: {e}") from e
    return {"footprint": f"{library}:{name}", "file": str(f), "pads": len(fp.Pads()),
            "courtyard_mm": [round(cx1 - cx0, 2), round(cy1 - cy0, 2)], "registered_table": registered}
