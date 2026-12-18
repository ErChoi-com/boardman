"""Drawing sheet (.kicad_wks) editing, as in KiCad's Drawing Sheet Editor (pl_editor): create a
sheet from KiCad's stock ones, list / add / edit / remove its items (line, rect, text, polygon,
bitmap), change its setup (margins, default text size, line widths), and assign it to a project so
both the schematic and the board use it.

Items are anchored to a page corner (ltcorner, lbcorner, rbcorner = KiCad's default, rtcorner);
x/y are mm inward from that corner, inside the margins. Text may use KiCad text variables:
${TITLE} ${REVISION} ${ISSUE_DATE} ${COMPANY} ${COMMENT1}..${COMMENT9} ${PAPER} ${FILENAME}
${SHEETPATH} ${SHEETNAME} ${#} (sheet number) ${##} (sheet count) ${KICAD_VERSION} ${LAYER}, plus
any project text variable. repeat/incrx/incry (and incrlabel for text) repeat an item.

Every write re-emits the whole file in one canonical layout (one item per line), so adding an item
and removing it again leaves the file byte for byte as it was.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
from pathlib import Path

from . import sexpr as S
from .app import mcp
from .kicad import paths

TEMPLATE_DIR = paths.KICAD_SHARE / "template"
STOCK_DEFAULT = "pagelayout_default.kicad_wks"
ISO_TEMPLATE = "{paper}_ISO5457-1999_ISO7200-2004_EN.kicad_wks"
ISO_PAPERS = ("A4", "A4-portrait", "A3", "A2")
DEFAULT_ISO_PAPER = "A4"
WKS_VERSION = "20231118"  # kicad_wks file format version written (KiCad 8+ reads it; 10 verified)
GENERATOR = "kicad_mcp"

# KiCad's defaults when a setup entry is missing (drawing_sheet_parser.cpp / ds_data_model.cpp)
SETUP_DEFAULTS = {"text_size": [1.5, 1.5], "line_width": 0.15, "text_line_width": 0.15,
                  "left_margin": 10.0, "right_margin": 10.0, "top_margin": 10.0, "bottom_margin": 10.0}
SETUP_TOKENS = {"text_size": "textsize", "line_width": "linewidth", "text_line_width": "textlinewidth",
                "left_margin": "left_margin", "right_margin": "right_margin", "top_margin": "top_margin",
                "bottom_margin": "bottom_margin"}

CORNERS = ("ltcorner", "lbcorner", "rbcorner", "rtcorner")
DEFAULT_CORNER = "rbcorner"
KINDS = ("line", "rect", "tbtext", "polygon", "bitmap")
KIND_ALIASES = {"text": "tbtext", "rectangle": "rect", "poly": "polygon", "image": "bitmap", "logo": "bitmap"}
JUSTIFY_WORDS = ("left", "center", "right", "top", "bottom")
PAGE_OPTIONS = ("page1only", "notonpage1")
COORD_LIMIT_MM = 10_000.0  # larger than any paper (A0 is 1189 mm)
SIZE_LIMIT_MM = 1_000.0
MAX_REPEAT = 1_000
MIN_POLYGON_POINTS = 3
SCALE_LIMIT = 100.0
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
DECIMALS = 4  # mm written with 0.1 um resolution

COMMON = ("x", "y", "corner", "repeat", "incrx", "incry", "page", "name", "comment")
KIND_PROPS = {
    "line": COMMON + ("x2", "y2", "corner2", "line_width"),
    "rect": COMMON + ("x2", "y2", "corner2", "line_width"),
    "tbtext": COMMON + ("text", "size_mm", "bold", "italic", "justify", "rotate", "line_width", "maxlen",
                        "maxheight", "incrlabel"),
    "polygon": COMMON + ("points", "rotate", "line_width"),
    "bitmap": COMMON + ("scale",),
}
REQUIRED = {"line": ("x", "y", "x2", "y2"), "rect": ("x", "y", "x2", "y2"), "tbtext": ("x", "y", "text"),
            "polygon": ("x", "y", "points"), "bitmap": ("x", "y")}

# KiCad 5 format codes (stock pagelayout_*.kicad_wks still use them) -> KiCad 6+ text variables
LEGACY_CODES = {"D": "${ISSUE_DATE}", "K": "${KICAD_VERSION}", "R": "${REVISION}", "Z": "${PAPER}",
                "S": "${#}", "N": "${##}", "T": "${TITLE}", "F": "${FILENAME}", "P": "${SHEETPATH}",
                "Y": "${COMPANY}", "L": "${LAYER}", "%": "%"}
LEGACY_COMMENT_OFFSET = 1  # %C0 is ${COMMENT1}


def _legacy_to_vars(text: str) -> str:
    def sub(m):
        code = m.group(1)
        if code.startswith("C"):
            return "${COMMENT%d}" % (int(code[1]) + LEGACY_COMMENT_OFFSET)
        return LEGACY_CODES.get(code, m.group(0))
    return re.sub(r"%(C\d|[A-Z%])", sub, text)


# ============================================================================= values
def _num(v, what: str, lo: float = -COORD_LIMIT_MM, hi: float = COORD_LIMIT_MM, lo_open: bool = False) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v) or v < lo or v > hi or (lo_open and v == lo):
        raise ValueError(f"{what} must be in {'(' if lo_open else '['}{lo:g}, {hi:g}], got {v!r}")
    return v


def _int(v, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not lo <= v <= hi:
        raise ValueError(f"{what} must be a whole number in [{lo}, {hi}], got {v!r}")
    return int(v)


def _choice(v, what: str, options) -> str:
    if not isinstance(v, str) or v not in options:
        raise ValueError(f"{what} must be one of {list(options)}, got {v!r}")
    return v


def _validate(kind: str, spec: dict) -> dict:
    """Checked, normalised copy of an item spec; options at their default are dropped."""
    allowed = set(KIND_PROPS[kind])
    out = {"kind": kind}
    for k, v in spec.items():
        if k == "kind" or k.startswith("_"):
            continue
        if k not in allowed:
            raise ValueError(f"{k!r} does not apply to a {kind}; it takes {sorted(allowed)}")
        if v is None or v is False:
            continue
        if k in ("x", "y", "x2", "y2", "incrx", "incry"):
            v = _num(v, k)
        elif k in ("corner", "corner2"):
            v = _choice(v, k, CORNERS)
            if v == DEFAULT_CORNER:
                continue
        elif k in ("line_width",):
            v = _num(v, k, 0, SIZE_LIMIT_MM, lo_open=True)
        elif k in ("maxlen", "maxheight"):
            v = _num(v, k, 0, COORD_LIMIT_MM, lo_open=True)
        elif k == "rotate":
            v = _num(v, k, -360, 360)
        elif k == "scale":
            v = _num(v, k, 0, SCALE_LIMIT, lo_open=True)
        elif k == "repeat":
            v = _int(v, k, 1, MAX_REPEAT)
        elif k == "incrlabel":
            v = _int(v, k, -MAX_REPEAT, MAX_REPEAT)
        elif k == "page":
            v = _choice(v, k, PAGE_OPTIONS)
        elif k in ("name", "comment", "text"):
            if not isinstance(v, str) or (k == "text" and not v):
                raise ValueError(f"{k} must be a{' non-empty' if k == 'text' else ''} string, got {v!r}")
        elif k in ("bold", "italic"):
            if v is not True:
                raise ValueError(f"{k} must be true or false, got {v!r}")
        elif k == "size_mm":
            if not isinstance(v, (list, tuple)) or len(v) != 2:
                raise ValueError(f"size_mm must be [width, height], got {v!r}")
            v = [_num(a, "size_mm", 0, SIZE_LIMIT_MM, lo_open=True) for a in v]
        elif k == "justify":
            words = v.split() if isinstance(v, str) else None
            if not words or any(w not in JUSTIFY_WORDS for w in words):
                raise ValueError(f"justify must be words from {JUSTIFY_WORDS}, got {v!r}")
            v = " ".join(words)
        elif k == "points":
            if not isinstance(v, (list, tuple)) or len(v) < MIN_POLYGON_POINTS:
                raise ValueError(f"points must be a list of at least {MIN_POLYGON_POINTS} [x, y], got {v!r}")
            pts = []
            for p in v:
                if not isinstance(p, (list, tuple)) or len(p) != 2:
                    raise ValueError(f"each point must be [x, y], got {p!r}")
                pts.append([_num(p[0], "point x"), _num(p[1], "point y")])
            v = pts
        out[k] = v
    for k in REQUIRED[kind]:
        if k not in out:
            raise ValueError(f"a {kind} needs {k}")
    for k in ("_extra", "_font_extra", "_data"):
        if spec.get(k):
            out[k] = spec[k]
    return out


# ============================================================================= s-expression I/O
def _f(v: float) -> str:
    s = f"{float(v):.{DECIMALS}f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _emit(node) -> str:
    if isinstance(node, list):
        return "(" + " ".join(_emit(c) for c in node) + ")"
    if isinstance(node, S.Sym):
        return str(node)
    return S.q(node)


def _sym(*parts) -> list:
    return [S.Sym(p) if isinstance(p, str) else S.Sym(_f(p)) for p in parts]


def _point(head: str, x: float, y: float, corner: str | None) -> list:
    return _sym(head, x, y, *([corner] if corner else []))


def _encode(spec: dict) -> list:
    kind = spec["kind"]
    node: list = [S.Sym(kind)]
    if kind == "tbtext":
        node.append(spec["text"])
    if "name" in spec:
        node.append([S.Sym("name"), spec["name"]])
    if kind in ("line", "rect"):
        node.append(_point("start", spec["x"], spec["y"], spec.get("corner")))
        node.append(_point("end", spec["x2"], spec["y2"], spec.get("corner2")))
    else:
        node.append(_point("pos", spec["x"], spec["y"], spec.get("corner")))
    if kind == "tbtext":
        font = [S.Sym("font")] + [S.Sym(w) for w in ("bold", "italic") if spec.get(w)]
        if "size_mm" in spec:
            font.append(_sym("size", *spec["size_mm"]))
        if "line_width" in spec:
            font.append(_sym("linewidth", spec["line_width"]))
        font += spec.get("_font_extra", [])
        if len(font) > 1:
            node.append(font)
        if "justify" in spec:
            node.append(_sym("justify", *spec["justify"].split()))
        for k in ("rotate", "maxlen", "maxheight"):
            if k in spec:
                node.append(_sym(k, spec[k]))
    else:
        if "rotate" in spec:
            node.append(_sym("rotate", spec["rotate"]))
        if "line_width" in spec:
            node.append(_sym("linewidth", spec["line_width"]))
        if "scale" in spec:
            node.append(_sym("scale", spec["scale"]))
    if "repeat" in spec:
        node.append(_sym("repeat", spec["repeat"]))
    for k in ("incrx", "incry"):
        if k in spec:
            node.append(_sym(k, spec[k]))
    if "incrlabel" in spec:
        node.append(_sym("incrlabel", spec["incrlabel"]))
    if "page" in spec:
        node.append(_sym("option", spec["page"]))
    if "comment" in spec:
        node.append([S.Sym("comment"), spec["comment"]])
    node += spec.get("_extra", [])
    if kind == "polygon":
        node.append([S.Sym("pts")] + [_sym("xy", x, y) for x, y in spec["points"]])
    if kind == "bitmap":
        node += spec.get("_data", [])
    return node


def _decode(node: list) -> dict:
    """Parsed item -> spec (unknown sub-expressions kept in _extra so an edit does not lose them)."""
    kind = str(node[0])
    spec: dict = {"kind": kind}
    rest = node[1:]
    if kind == "tbtext":
        spec["text"] = _legacy_to_vars(str(rest[0])) if rest and not isinstance(rest[0], list) else ""
        rest = rest[1:]
    extra, font_extra, data = [], [], []
    for c in rest:
        if not isinstance(c, list) or not c:
            continue
        h, args = str(c[0]), c[1:]
        if h in ("start", "pos", "end"):
            xk, yk, ck = ("x2", "y2", "corner2") if h == "end" else ("x", "y", "corner")
            spec[xk], spec[yk] = float(args[0]), float(args[1])
            if len(args) > 2:
                spec[ck] = str(args[2])
        elif h == "name":
            if args and str(args[0]):
                spec["name"] = str(args[0])
        elif h == "comment":
            spec["comment"] = str(args[0]) if args else ""
        elif h == "option":
            for a in args:
                if str(a) in PAGE_OPTIONS:
                    spec["page"] = str(a)
        elif h == "font" and kind == "tbtext":
            for a in args:
                if isinstance(a, list) and a and a[0] == "size":
                    spec["size_mm"] = [float(a[1]), float(a[2] if len(a) > 2 else a[1])]
                elif isinstance(a, list) and a and a[0] == "linewidth":
                    spec["line_width"] = float(a[1])
                elif str(a) in ("bold", "italic"):
                    spec[str(a)] = True
                else:
                    font_extra.append(a)
        elif h == "justify":
            spec["justify"] = " ".join(str(a) for a in args)
        elif h in ("rotate", "maxlen", "maxheight", "scale", "incrx", "incry"):
            spec[h] = float(args[0])
        elif h == "linewidth":
            spec["line_width"] = float(args[0])
        elif h in ("repeat", "incrlabel"):
            spec[h] = int(float(args[0]))
        elif h == "pts":
            spec["points"] = [[float(p[1]), float(p[2])] for p in args if isinstance(p, list) and p[0] == "xy"]
        elif h in ("data", "pngdata"):
            data.append(c)
        else:
            extra.append(c)
    spec["_extra"], spec["_font_extra"], spec["_data"] = extra, font_extra, data
    for k in REQUIRED.get(kind, ()):
        spec.setdefault(k, 0.0 if k != "text" else "")
    if kind == "polygon":
        spec.setdefault("points", [])
    return spec


def _public(spec: dict) -> dict:
    out = {k: v for k, v in spec.items() if not k.startswith("_")}
    for k in ("corner", "corner2"):
        if out.get(k) == DEFAULT_CORNER:
            del out[k]
    return out


class _Sheet:
    def __init__(self, path: str):
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(f"no drawing sheet at {self.path}")
        try:
            tree = S.parse(self.path.read_text(encoding="utf-8"))
        except (ValueError, IndexError) as exc:
            raise ValueError(f"{self.path} is not a drawing sheet: {exc}") from None
        if not isinstance(tree, list) or not tree or str(tree[0]) not in ("kicad_wks", "page_layout"):
            raise ValueError(f"{self.path} is not a drawing sheet (no kicad_wks/page_layout head)")
        self.setup = dict(SETUP_DEFAULTS)
        self.setup_extra: list = []
        self.items: list = []
        self.other: list = []
        for c in tree[1:]:
            if not isinstance(c, list) or not c:
                continue
            h = str(c[0])
            if h == "setup":
                self._read_setup(c)
            elif h in KINDS:
                self.items.append(c)
            elif h not in ("version", "generator", "generator_version"):
                self.other.append(c)

    def _read_setup(self, node):
        by_token = {t: k for k, t in SETUP_TOKENS.items()}
        for c in node[1:]:
            if not isinstance(c, list) or not c:
                continue
            k = by_token.get(str(c[0]))
            if k == "text_size":
                self.setup[k] = [float(c[1]), float(c[2] if len(c) > 2 else c[1])]
            elif k:
                self.setup[k] = float(c[1])
            else:
                self.setup_extra.append(c)

    def text(self) -> str:
        s = self.setup
        setup = ([S.Sym("setup"), _sym("textsize", *s["text_size"])]
                 + [_sym(SETUP_TOKENS[k], s[k]) for k in SETUP_TOKENS if k != "text_size"] + self.setup_extra)
        lines = [f'(kicad_wks (version {WKS_VERSION}) (generator "{GENERATOR}")', "  " + _emit(setup)]
        lines += ["  " + _emit(n) for n in self.other + self.items]
        return "\n".join(lines) + "\n)\n"

    def save(self):
        with open(self.path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(self.text())

    def index(self, i) -> int:
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(self.items):
            raise ValueError(f"index must be 0..{len(self.items) - 1}, got {i!r}")
        return i


def _canonical(sheet: _Sheet) -> None:
    """Re-encode every item through decode/encode (legacy % codes become ${VARS})."""
    out = []
    for n in sheet.items:
        spec = _decode(n)
        try:
            out.append(_encode(_validate(spec["kind"], spec)))
        except ValueError:
            out.append(n)  # something we do not model: keep it exactly
    sheet.items = out


def _png_data(image_path) -> list:
    if not isinstance(image_path, str) or not image_path:
        raise ValueError("a bitmap needs image_path (a .png file)")
    p = Path(image_path)
    if not p.is_file():
        raise FileNotFoundError(f"no image at {p}")
    raw = p.read_bytes()
    if not raw.startswith(PNG_SIGNATURE):
        raise ValueError(f"{p} is not a PNG file")
    return [[S.Sym("data"), base64.b64encode(raw).decode("ascii")]]


def _base_path(base: str, paper: str | None) -> Path | None:
    if not isinstance(base, str) or not base:
        raise ValueError("base must be 'default', 'empty', 'iso', a stock template name or a .kicad_wks path")
    if base == "empty":
        return None
    if base == "default":
        return TEMPLATE_DIR / STOCK_DEFAULT
    if base == "iso":
        paper = DEFAULT_ISO_PAPER if paper is None else paper
        if paper not in ISO_PAPERS:
            raise ValueError(f"paper for base 'iso' must be one of {ISO_PAPERS}, got {paper!r}")
        return TEMPLATE_DIR / ISO_TEMPLATE.format(paper=paper)
    for cand in (Path(base), TEMPLATE_DIR / base, TEMPLATE_DIR / f"{base}.kicad_wks"):
        if cand.suffix == ".kicad_wks" and cand.is_file():
            return cand
    raise ValueError(f"base {base!r} is not 'default', 'empty', 'iso', a stock template or an existing .kicad_wks")


# ============================================================================= MCP tools
@mcp.tool()
def create_drawing_sheet(path: str, paper: str | None = None, base: str = "default", overwrite: bool = False) -> dict:
    """Create a .kicad_wks drawing sheet. base: 'default' (KiCad's stock title block), 'empty'
    (setup only), 'iso' (ISO 5457/7200 frame for paper A4, A4-portrait, A3, A2; default A4), a stock
    template name from KiCad's template folder (e.g. 'gost_landscape'), or a path to a .kicad_wks
    to copy. Legacy %T-style codes are converted to ${TITLE}-style variables."""
    out = Path(path) if isinstance(path, str) and path else None
    if out is None or out.suffix != ".kicad_wks":
        raise ValueError(f"path must end in .kicad_wks, got {path!r}")
    src = _base_path(base, paper)
    if out.exists() and not overwrite:
        raise FileExistsError(f"{out} exists (pass overwrite=True)")
    out.parent.mkdir(parents=True, exist_ok=True)
    if src is None:
        out.write_text("(kicad_wks)\n", encoding="utf-8")
    else:
        out.write_bytes(src.read_bytes())
    sheet = _Sheet(str(out))
    _canonical(sheet)
    sheet.save()
    return {"path": str(out), "base": base, "items": len(sheet.items)}


@mcp.tool()
def list_drawing_sheet_items(path: str) -> dict:
    """The sheet's setup and items in order. Each item: index, kind, x, y, corner (omitted =
    rbcorner) and the options that are set (x2/y2/corner2, text, size_mm, bold, italic, justify,
    rotate, line_width, points, scale, repeat, incrx, incry, incrlabel, page, name, comment)."""
    sheet = _Sheet(path)
    return {"setup": dict(sheet.setup),
            "items": [{"index": i, **_public(_decode(n))} for i, n in enumerate(sheet.items)]}


@mcp.tool()
def add_drawing_sheet_item(path: str, kind: str, x: float = 0.0, y: float = 0.0, corner: str | None = None,
                           x2: float | None = None, y2: float | None = None, corner2: str | None = None,
                           text: str | None = None, size_mm: list[float] | None = None, bold: bool = False,
                           italic: bool = False, justify: str | None = None, rotate: float | None = None,
                           line_width: float | None = None, points: list[list[float]] | None = None,
                           image_path: str | None = None, scale: float | None = None, repeat: int | None = None,
                           incrx: float | None = None, incry: float | None = None, incrlabel: int | None = None,
                           page: str | None = None, maxlen: float | None = None, maxheight: float | None = None,
                           name: str | None = None, comment: str | None = None) -> dict:
    """Append an item. kind: line / rect (x,y -> x2,y2), text|tbtext (text at x,y; ${TITLE} etc.
    allowed; size_mm [w,h], bold, italic, justify 'left|center|right [top|bottom]', rotate deg,
    maxlen/maxheight mm; justify defaults to the corner's side), polygon (points [[x,y],...] relative to x,y), bitmap (image_path .png,
    scale). corner/corner2: ltcorner lbcorner rbcorner(default) rtcorner; x/y are mm inward from it.
    repeat n with incrx/incry mm steps (incrlabel steps text numbers/letters). page: page1only or
    notonpage1. Returns the new item's index."""
    k = _choice(KIND_ALIASES.get(kind, kind) if isinstance(kind, str) else kind, "kind", KINDS)
    given = dict(x=x, y=y, corner=corner, x2=x2, y2=y2, corner2=corner2, text=text, size_mm=size_mm, bold=bold,
                 italic=italic, justify=justify, rotate=rotate, line_width=line_width, points=points, scale=scale,
                 repeat=repeat, incrx=incrx, incry=incry, incrlabel=incrlabel, page=page, maxlen=maxlen,
                 maxheight=maxheight, name=name, comment=comment)
    if k == "tbtext" and justify is None:   # text grows away from its corner, so it stays on the page
        given["justify"] = "right" if (corner or "rbcorner") in ("rbcorner", "rtcorner") else None
    if k in ("line", "rect"):
        given["x2"] = 0.0 if x2 is None else x2
        given["y2"] = 0.0 if y2 is None else y2
    if k == "bitmap":
        given["_data"] = _png_data(image_path)
    elif image_path is not None:
        raise ValueError("image_path is only for a bitmap")
    spec = {key: v for key, v in given.items() if v is not None and v is not False
            or key in ("x", "y")}
    spec = _validate(k, spec)
    sheet = _Sheet(path)
    sheet.items.append(_encode(spec))
    sheet.save()
    return {"index": len(sheet.items) - 1, "kind": k, "items": len(sheet.items)}


@mcp.tool()
def edit_drawing_sheet_item(path: str, index: int, props: dict) -> dict:
    """Change an item's options: props uses add_drawing_sheet_item's names (x, y, corner, text,
    size_mm, bold, repeat, page, ... ; image_path for a bitmap). A value of null resets that option
    to its default. The kind can not be changed. Returns the item as it now is."""
    if not isinstance(props, dict):
        raise ValueError("props must be an object of option: value")
    sheet = _Sheet(path)
    i = sheet.index(index)
    spec = _decode(sheet.items[i])
    kind = spec["kind"]
    if "kind" in props:
        raise ValueError("the kind of an item can not be changed: remove it and add a new one")
    props = dict(props)
    if "image_path" in props:
        if kind != "bitmap":
            raise ValueError("image_path is only for a bitmap")
        spec["_data"] = _png_data(props.pop("image_path"))
    for key in props:
        if key not in KIND_PROPS[kind]:
            raise ValueError(f"{key!r} does not apply to a {kind}; it takes {sorted(KIND_PROPS[kind])}")
    spec.update(props)
    spec = _validate(kind, spec)
    sheet.items[i] = _encode(spec)
    sheet.save()
    return {"index": i, **_public(spec)}


@mcp.tool()
def remove_drawing_sheet_item(path: str, index: int) -> dict:
    """Delete the item at index (see list_drawing_sheet_items); later items move down by one."""
    sheet = _Sheet(path)
    i = sheet.index(index)
    kind = str(sheet.items[i][0])
    del sheet.items[i]
    sheet.save()
    return {"removed": i, "kind": kind, "items": len(sheet.items)}


@mcp.tool()
def set_drawing_sheet_setup(path: str, left_margin: float | None = None, right_margin: float | None = None,
                            top_margin: float | None = None, bottom_margin: float | None = None,
                            text_size: list[float] | None = None, line_width: float | None = None,
                            text_line_width: float | None = None) -> dict:
    """Page margins (mm; items are placed inside them), default text size [w, h] (mm) and default
    line / text stroke widths (mm). Arguments left out keep their value. Returns the setup."""
    sheet = _Sheet(path)
    new = dict(sheet.setup)
    for k, v in (("left_margin", left_margin), ("right_margin", right_margin), ("top_margin", top_margin),
                 ("bottom_margin", bottom_margin)):
        if v is not None:
            new[k] = _num(v, k, 0, COORD_LIMIT_MM)
    for k, v in (("line_width", line_width), ("text_line_width", text_line_width)):
        if v is not None:
            new[k] = _num(v, k, 0, SIZE_LIMIT_MM, lo_open=True)
    if text_size is not None:
        if not isinstance(text_size, (list, tuple)) or len(text_size) != 2:
            raise ValueError(f"text_size must be [width, height], got {text_size!r}")
        new["text_size"] = [_num(a, "text_size", 0, SIZE_LIMIT_MM, lo_open=True) for a in text_size]
    sheet.setup = new
    sheet.save()
    return dict(new)


def _project_file(target: str) -> Path:
    if not isinstance(target, str) or not target:
        raise ValueError("give a .kicad_pro, .kicad_sch or .kicad_pcb path, or a project folder")
    p = Path(target)
    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if len(pros) != 1:
            raise ValueError(f"{p} holds {len(pros)} projects; name the .kicad_pro")
        return pros[0]
    if p.suffix in (".kicad_sch", ".kicad_pcb"):
        p = p.with_suffix(".kicad_pro")
    if p.suffix != ".kicad_pro":
        raise ValueError(f"{target!r} is not a project, schematic or board")
    if not p.is_file():
        raise FileNotFoundError(f"no project file {p}")
    return p


@mcp.tool()
def assign_drawing_sheet(target: str, wks_path: str, apply_to: str = "both") -> dict:
    """Make a project use a drawing sheet: sets page_layout_descr_file in the .kicad_pro for the
    schematic and/or board (apply_to: both, schematic, pcb). target: the .kicad_pro, its
    .kicad_sch / .kicad_pcb, or the project folder. The path is stored relative to the project when
    the sheet is inside the project folder. Close the project in KiCad first."""
    pro = _project_file(target)
    apps = {"both": ("schematic", "pcbnew"), "schematic": ("schematic",), "pcb": ("pcbnew",)}
    keys = apps[_choice(apply_to, "apply_to", tuple(apps))]
    wks = Path(wks_path) if isinstance(wks_path, str) and wks_path else None
    if wks is None:
        raise ValueError("wks_path is required")
    _Sheet(str(wks))  # must exist and parse
    wks, proj_dir = wks.resolve(), pro.parent.resolve()
    try:
        rel = wks.relative_to(proj_dir).as_posix()
    except ValueError:
        rel = str(wks)
    try:
        data = json.loads(pro.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"{pro} is not valid JSON: {exc}") from None
    for k in keys:
        data.setdefault(k, {})["page_layout_descr_file"] = rel
    tmp = pro.with_suffix(".kicad_pro.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, pro)
    return {"project": str(pro), "drawing_sheet": rel, "apply_to": list(keys)}
