"""KiCad's Gerber Viewer, without the GUI: read RS-274X (Gerber X2/X1) and Excellon drill files,
summarise them, render a layer stack to PNG, and check a fabrication set against its .kicad_pcb.

Own parser, no new dependencies. Gerber: %FS% (leading/trailing zero omission, decimal
coordinates too), %MO% / G70 / G71 units (everything is reported in mm), %AD% apertures C, R, O, P
and aperture macros (primitives 1 circle, 4 outline, 5 polygon, 20/21/22 lines, 6 moire and
7 thermal approximated; $n variables and expressions), D01/D02/D03 (modal D01 too), G01/G02/G03
with G74 single- and G75 multi-quadrant arcs, G36/G37 regions, %LP% dark/clear polarity, %SR%
step and repeat, X2 attributes (TF.FileFunction names the layer). Not applied: %LM/%LR/%LS%
(mirror/rotate/scale of later objects) and the deprecated %IR/%MI/%SF/%OF% image transforms.
Excellon: METRIC/INCH with LZ/TZ and integer or decimal coordinates, tools TnC<d>, plating from
X2 comments (TA.AperFunction / TF.FileFunction) or a PTH/NPTH file name, G85 slots, route mode
(G00 + M15 ... M16) slots, M30.

Coordinates are Gerber's own: Y up. A KiCad board at (x, y) appears at (x, -y) unless the files
were plotted with the drill/aux origin.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from ..app import mcp, read_board

MM_PER_INCH = 25.4
ARC_TOL_MM = 0.002            # max distance between an arc and its polyline
ARC_MIN_SEGMENTS = 4
ARC_MAX_SEGMENTS = 720
CIRCLE_SEGMENTS = 64          # polygon used for circular aperture shapes (multiple of 4: exact extents)
DIAM_DECIMALS = 3             # drill diameters are grouped by mm rounded to this
EXT_DECIMALS = 6              # mm in reported extents (Gerber resolves to 1 nm)
DEFAULT_DPI = 600
MIN_DPI = 10.0
MAX_DPI = 10000.0
MAX_RENDER_PIXELS = 60_000_000  # the dpi is lowered to stay under this (reported back)
RENDER_MARGIN_MM = 1.0        # blank border around a render ...
RENDER_MARGIN_FRAC = 0.02     # ... or this fraction of the larger side, whichever is bigger
COMPARE_TOL_MM = 0.01         # outline agreement, absolute ...
COMPARE_TOL_FRAC = 1e-4       # ... plus this fraction of the outline size
EXCELLON_DEFAULT_FORMAT = {"mm": (3, 3), "in": (2, 4)}
GERBER_DEFAULT_FORMAT = (3, 6)

BACKGROUND = (0, 16, 35)
COLOURS = {  # KiCad's default PCB colour theme
    "F.Cu": (200, 52, 52), "B.Cu": (77, 127, 196),
    "F.Mask": (216, 100, 255), "B.Mask": (2, 255, 238),
    "F.Paste": (180, 160, 154), "B.Paste": (0, 194, 194),
    "F.SilkS": (242, 237, 161), "B.SilkS": (232, 178, 167),
    "F.Adhes": (132, 0, 132), "B.Adhes": (0, 0, 132),
    "F.Fab": (175, 175, 175), "B.Fab": (88, 93, 132),
    "F.CrtYd": (255, 38, 226), "B.CrtYd": (38, 233, 255),
    "Edge.Cuts": (208, 210, 205), "Margin": (255, 38, 226),
    "Dwgs.User": (194, 194, 194), "Cmts.User": (89, 148, 220),
    "Eco1.User": (180, 219, 210), "Eco2.User": (216, 200, 82),
    "drill": (227, 183, 46), "other": (180, 180, 180),
}
INNER_COLOURS = [(127, 200, 127), (206, 125, 44), (79, 203, 203), (219, 98, 139),
                 (167, 165, 198), (40, 204, 217), (232, 178, 167), (242, 237, 161)]
LAYER_ALPHA = {"F.Mask": 0.5, "B.Mask": 0.5, "F.Paste": 0.7, "B.Paste": 0.7}
DEFAULT_LAYERS = ("cu", "F.SilkS", "B.SilkS", "Edge.Cuts", "drill")  # 'cu' = every copper layer

_EXT_LAYER = {".gtl": "F.Cu", ".gbl": "B.Cu", ".gts": "F.Mask", ".gbs": "B.Mask", ".gto": "F.SilkS",
              ".gbo": "B.SilkS", ".gtp": "F.Paste", ".gbp": "B.Paste", ".gta": "F.Adhes", ".gba": "B.Adhes",
              ".gm1": "Edge.Cuts", ".gko": "Edge.Cuts", ".gml": "Edge.Cuts", ".gm": "Edge.Cuts",
              ".drl": "drill", ".xln": "drill", ".exc": "drill", ".drd": "drill"}
_NAME_KIND = {"Cu": "Cu", "Mask": "Mask", "Paste": "Paste", "Silkscreen": "SilkS", "SilkS": "SilkS",
              "Fab": "Fab", "Courtyard": "CrtYd", "CrtYd": "CrtYd", "Adhesive": "Adhes", "Adhes": "Adhes"}
_NAME_RE = re.compile(r"(?:^|[-_.])(F|B|In\d+)[_.](Cu|Mask|Paste|Silkscreen|SilkS|Fab|Courtyard|CrtYd|Adhesive|Adhes)$")
_NAME_OTHER = [(re.compile(r"(?:^|[-_.])Edge[_.]Cuts$"), "Edge.Cuts"), (re.compile(r"(?:^|[-_.])Margin$"), "Margin"),
               (re.compile(r"(?:^|[-_.])(?:User[_.]Drawings|Dwgs[_.]User)$"), "Dwgs.User"),
               (re.compile(r"(?:^|[-_.])(?:User[_.]Comments|Cmts[_.]User)$"), "Cmts.User"),
               (re.compile(r"(?:^|[-_.])(?:User[_.]Eco1|Eco1[_.]User)$"), "Eco1.User"),
               (re.compile(r"(?:^|[-_.])(?:User[_.]Eco2|Eco2[_.]User)$"), "Eco2.User")]
# what other programs call them (Eagle, Altium, DipTrace, gerbmerge): "neo.topsilkscreen", "soldermask_top", "Bot_Silk", "x.boardoutline"
_WORD_SIDE = {"top": "F", "front": "F", "bottom": "B", "bot": "B", "back": "B"}
_WORD_KIND = {"silkscreen": "SilkS", "silk": "SilkS", "legend": "SilkS", "soldermask": "Mask", "mask": "Mask", "solderpaste": "Paste", "paste": "Paste",
              "copper": "Cu", "layer": "Cu", "cu": "Cu"}
_WORDS_RE = re.compile(r"(?:^|[^a-z])(?:(?P<s1>{0})[ _.-]?(?P<k1>{1})|(?P<k2>{1})[ _.-]?(?P<s2>{0}))$".format("|".join(_WORD_SIDE), "|".join(_WORD_KIND)))
_OUTLINE_RE = re.compile(r"(?:^|[^a-z])(?:board[ _.-]?)?outline$")
_X2_SIDE = {"Top": "F", "Bot": "B"}
_X2_KIND = {"Soldermask": "Mask", "Legend": "SilkS", "Paste": "Paste", "Glue": "Adhes", "AssemblyDrawing": "Fab"}


# ============================================================================= small geometry
def _circle(cx, cy, r, n=CIRCLE_SEGMENTS):
    return [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def _rot(pts, deg):
    if not deg:
        return pts
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(x * c - y * s, x * s + y * c) for x, y in pts]


def _rect(cx, cy, w, h):
    return [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2), (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)]


def _obround(w, h):
    if abs(w - h) < 1e-12:
        return _circle(0, 0, w / 2)
    r = min(w, h) / 2
    n = CIRCLE_SEGMENTS // 2
    if w > h:
        a, b = (w / 2 - r, 0), (-(w / 2 - r), 0)
        arc1 = [(a[0] + r * math.cos(-math.pi / 2 + math.pi * k / n), r * math.sin(-math.pi / 2 + math.pi * k / n))
                for k in range(n + 1)]
        arc2 = [(b[0] + r * math.cos(math.pi / 2 + math.pi * k / n), r * math.sin(math.pi / 2 + math.pi * k / n))
                for k in range(n + 1)]
    else:
        a, b = (0, h / 2 - r), (0, -(h / 2 - r))
        arc1 = [(r * math.cos(math.pi * k / n), a[1] + r * math.sin(math.pi * k / n)) for k in range(n + 1)]
        arc2 = [(r * math.cos(math.pi + math.pi * k / n), b[1] + r * math.sin(math.pi + math.pi * k / n))
                for k in range(n + 1)]
    return arc1 + arc2


def _hull(pts):
    pts = sorted(set(pts))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, hi = [], []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], p) <= 0:
            hi.pop()
        hi.append(p)
    return lo[:-1] + hi[:-1]


def _arc_points(p0, p1, c, cw):
    """Polyline from p0 to p1 about centre c (full circle when p0 == p1), with every axis extreme
    the arc passes as a vertex so extents are exact."""
    r = math.dist(p0, c)
    if r < 1e-12:
        return [p0, p1]
    a0 = math.atan2(p0[1] - c[1], p0[0] - c[0])
    a1 = math.atan2(p1[1] - c[1], p1[0] - c[0])
    sweep = (a0 - a1) if cw else (a1 - a0)
    sweep %= 2 * math.pi
    if sweep < 1e-9:
        sweep = 2 * math.pi
    step = 2 * math.acos(max(-1.0, 1 - ARC_TOL_MM / r)) if r > ARC_TOL_MM else math.pi / 2
    n = min(ARC_MAX_SEGMENTS, max(ARC_MIN_SEGMENTS, math.ceil(sweep / step)))
    ts = {sweep * k / n for k in range(1, n)}
    sgn = -1 if cw else 1
    for q in range(-8, 9):  # axis angles inside the sweep
        t = sgn * (q * math.pi / 2 - a0)
        if 0 < t < sweep:
            ts.add(t)
    pts = [p0] + [(c[0] + r * math.cos(a0 + sgn * t), c[1] + r * math.sin(a0 + sgn * t)) for t in sorted(ts)] + [p1]
    return pts


# ============================================================================= Gerber
class _Ap:
    """An aperture: dark/clear polygons (mm, about the flash point), and for a plain circle its diameter."""

    def __init__(self, desc, polys, circle=None):
        self.desc, self.polys, self.circle = desc, polys, circle
        xs = [x for p, dark in polys if dark for x, _ in p] or [0.0]
        ys = [y for p, dark in polys if dark for _, y in p] or [0.0]
        self.box = (min(xs), min(ys), max(xs), max(ys))
        self.simple = all(dark for _, dark in polys)


_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*|\.\d+)|\$(\d+)|(.))")


def _eval(expr: str, var: dict) -> float:
    """Aperture-macro arithmetic (Gerber spec 4.5.4.2): numbers, $n, + - x / and parentheses, unary
    minus. A small parser, not eval: a macro is untrusted file content."""
    toks = []
    for num, ref, op in _TOKEN.findall(expr):
        if num:
            toks.append(float(num))
        elif ref:
            toks.append(float(var.get(int(ref), 0.0)))
        elif op.strip():
            if op not in "+-xX*/()":
                raise ValueError(f"bad aperture macro expression {expr!r}")
            toks.append("*" if op in "xX" else op)
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else None

    def take():
        pos[0] += 1
        return toks[pos[0] - 1]

    def atom():
        t = peek()
        if t in ("-", "+"):
            take()
            v = atom()
            return -v if t == "-" else v
        if t == "(":
            take()
            v = add()
            if take() != ")":
                raise ValueError
            return v
        if isinstance(t, float):
            return take()
        raise ValueError

    def mul():
        v = atom()
        while peek() in ("*", "/"):
            v = v * atom() if take() == "*" else v / atom()
        return v

    def add():
        v = mul()
        while peek() in ("+", "-"):
            v = v + mul() if take() == "+" else v - mul()
        return v
    try:
        v = add()
        if pos[0] != len(toks):
            raise ValueError
        return v
    except (ValueError, ZeroDivisionError, IndexError) as ex:
        raise ValueError(f"bad aperture macro expression {expr!r}") from ex


def _macro(body: list[str], params: list[float], k: float) -> list:
    """Evaluate an aperture macro: [(polygon mm, dark)]."""
    var = {i + 1: v for i, v in enumerate(params)}
    out = []
    for st in body:
        st = st.strip()
        if not st or st.startswith("0"):
            if st.startswith("0") and not re.match(r"^0\d", st):
                continue
        m = re.match(r"^\$(\d+)\s*=(.*)$", st)
        if m:
            var[int(m.group(1))] = _eval(m.group(2), var)
            continue
        f = [_eval(a, var) for a in st.split(",")]
        code, a = int(f[0]), f[1:]
        if code == 0:
            continue

        def g(i, d=0.0):
            return a[i] if i < len(a) else d
        if code == 1:
            dark, d, cx, cy, rot = g(0) == 1, g(1) * k, g(2) * k, g(3) * k, g(4)
            (cx, cy), = _rot([(cx, cy)], rot)
            out.append((_circle(cx, cy, d / 2), dark))
        elif code in (2, 20):
            dark, w, x0, y0, x1, y1, rot = g(0) == 1, g(1) * k, g(2) * k, g(3) * k, g(4) * k, g(5) * k, g(6)
            L = math.hypot(x1 - x0, y1 - y0) or 1e-12
            nx, ny = -(y1 - y0) / L * w / 2, (x1 - x0) / L * w / 2
            out.append((_rot([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], rot), dark))
        elif code == 21:
            out.append((_rot(_rect(g(3) * k, g(4) * k, g(1) * k, g(2) * k), g(5)), g(0) == 1))
        elif code == 22:
            w, h = g(1) * k, g(2) * k
            out.append((_rot(_rect(g(3) * k + w / 2, g(4) * k + h / 2, w, h), g(5)), g(0) == 1))
        elif code == 4:
            n = int(g(1))
            pts = [(g(2 + 2 * i) * k, g(3 + 2 * i) * k) for i in range(n + 1)]
            out.append((_rot(pts, g(2 + 2 * (n + 1))), g(0) == 1))
        elif code == 5:
            n, cx, cy, d, rot = int(g(1)), g(2) * k, g(3) * k, g(4) * k, g(5)
            pts = [(cx + d / 2 * math.cos(2 * math.pi * i / n), cy + d / 2 * math.sin(2 * math.pi * i / n))
                   for i in range(max(n, 3))]
            out.append((_rot(pts, rot), g(0) == 1))
        elif code == 6:  # moire: rings and a cross hair
            cx, cy, od, th, gap, nmax, cth, clen, rot = (g(0) * k, g(1) * k, g(2) * k, g(3) * k, g(4) * k,
                                                         int(g(5)), g(6) * k, g(7) * k, g(8))
            d = od
            for _ in range(max(nmax, 0)):
                if d <= 0:
                    break
                out.append((_rot(_circle(cx, cy, d / 2), rot), True))
                if d - 2 * th > 0:
                    out.append((_rot(_circle(cx, cy, d / 2 - th), rot), False))
                d -= 2 * (th + gap)
            out.append((_rot(_rect(cx, cy, clen, cth), rot), True))
            out.append((_rot(_rect(cx, cy, cth, clen), rot), True))
        elif code == 7:  # thermal: ring with four gaps
            cx, cy, od, idia, gap, rot = g(0) * k, g(1) * k, g(2) * k, g(3) * k, g(4) * k, g(5)
            out.append((_rot(_circle(cx, cy, od / 2), rot), True))
            out.append((_rot(_circle(cx, cy, idia / 2), rot), False))
            out.append((_rot(_rect(cx, cy, od, gap), rot), False))
            out.append((_rot(_rect(cx, cy, gap, od), rot), False))
        else:
            raise ValueError(f"unknown aperture macro primitive {code}")
    return out


def _std_aperture(t: str, p: list[float], k: float) -> _Ap:
    def hole(i):
        return [(_circle(0, 0, p[i] * k / 2), False)] if len(p) > i and p[i] > 0 else []
    if t == "C":
        d = p[0] * k
        return _Ap(f"C{d:g}", [(_circle(0, 0, d / 2), True)] + hole(1), circle=d if len(p) < 2 or not p[1] else None)
    if t == "R":
        w, h = p[0] * k, p[1] * k
        return _Ap(f"R{w:g}x{h:g}", [(_rect(0, 0, w, h), True)] + hole(2))
    if t == "O":
        w, h = p[0] * k, p[1] * k
        return _Ap(f"O{w:g}x{h:g}", [(_obround(w, h), True)] + hole(2))
    if t == "P":
        d, n, rot = p[0] * k, int(p[1]), p[2] if len(p) > 2 else 0.0
        pts = [(d / 2 * math.cos(math.radians(rot) + 2 * math.pi * i / n),
                d / 2 * math.sin(math.radians(rot) + 2 * math.pi * i / n)) for i in range(max(n, 3))]
        return _Ap(f"P{d:g}/{n}", [(pts, True)] + hole(3))
    raise ValueError(f"unknown aperture type {t}")


def _statements(text: str):
    """('ext', [statements]) for each %...% block, ('word', str) for each *-terminated word."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \r\n\t":
            i += 1
            continue
        if c == "%":
            j = text.find("%", i + 1)
            if j < 0:
                raise ValueError("unterminated % block")
            yield "ext", [s for s in (re.sub(r"[\r\n]", "", x) for x in text[i + 1:j].split("*")) if s.strip()]
            i = j + 1
        else:
            j = text.find("*", i)
            if j < 0:
                break
            yield "word", re.sub(r"\s", "", text[i:j])
            i = j + 1


def _coordinate(s: str, fmt: tuple[int, int], trailing_omitted: bool, k: float) -> float:
    """A coordinate as written in the file, in mm: with its own point, or digits in the format (whole, decimal places).
    k: mm in the file's unit."""
    if "." in s:
        return float(s) * k
    ii, dd = fmt
    digits = s.lstrip("+-")
    if trailing_omitted:
        digits = digits.ljust(ii + dd, "0")
    v = int(digits or "0") / 10 ** dd
    return (-v if s.startswith("-") else v) * k


class Gerber:
    """A parsed Gerber file. objs: ('F', ap, x, y, dark) / ('D', ap, pts, dark) / ('R', pts, dark)."""

    def __init__(self, text: str, name: str = ""):
        self.name = name
        self.units = None
        self.fmt = None
        self.zeros = "L"
        self.aps: dict[int, _Ap] = {}
        self.macros: dict[str, list[str]] = {}
        self.attrs: dict[str, str] = {}
        self.objs: list = []
        self.flashes = self.draws = self.regions = 0
        self._parse(text)

    # ---- numbers
    def _k(self):
        return MM_PER_INCH if self.units == "in" else 1.0

    def _num(self, s: str) -> float:
        return _coordinate(s, self.fmt or GERBER_DEFAULT_FORMAT, self.zeros == "T", self._k())

    def _parse(self, text: str):
        x = y = 0.0
        interp, quad, ap, dark, op = 1, 75, None, True, None
        region, contour = False, []
        sr = None  # (start index, nx, ny, dx, dy)
        found_fs = False

        def close_contour():
            nonlocal contour
            if len(contour) >= 3:
                self.objs.append(("R", contour, dark))
                self.regions += 1
            contour = []

        def end_sr():
            nonlocal sr
            if sr is None:
                return
            s0, nx, ny, dx, dy = sr
            block = self.objs[s0:]
            for i in range(nx):
                for j in range(ny):
                    if i == 0 and j == 0:
                        continue
                    ox, oy = i * dx, j * dy
                    for o in block:
                        self.objs.append(_shift(o, ox, oy))
                        if o[0] == "F":
                            self.flashes += 1
                        elif o[0] == "D":
                            self.draws += 1
                        else:
                            self.regions += 1
            sr = None

        for kind, st in _statements(text):
            if kind == "ext":
                if st and st[0].startswith("AM"):
                    self.macros[st[0][2:].strip()] = st[1:]
                    continue
                for s in st:
                    if s.startswith("FS"):
                        m = re.match(r"FS([LTD]?)([AI]?)(?:N\d+)?(?:G\d+)?X(\d)(\d)Y(\d)(\d)", s)
                        if not m:
                            raise ValueError(f"bad format statement %{s}%")
                        self.zeros = m.group(1) if m.group(1) in ("L", "T") else "L"
                        self.fmt = (int(m.group(3)), int(m.group(4)))
                        found_fs = True
                    elif s.startswith("MO"):
                        self.units = "in" if s[2:4] == "IN" else "mm"
                    elif s.startswith("AD"):
                        m = re.match(r"ADD(\d+)([^,]+)(?:,(.*))?$", s)
                        if not m:
                            raise ValueError(f"bad aperture definition %{s}%")
                        t = m.group(2)
                        p = [float(v) for v in m.group(3).split("X")] if m.group(3) else []
                        if t in ("C", "R", "O", "P"):
                            a = _std_aperture(t, p, self._k())
                        elif t in self.macros:
                            a = _Ap(t, _macro(self.macros[t], p, self._k()))
                        else:
                            raise ValueError(f"aperture D{m.group(1)} uses undefined macro {t}")
                        self.aps[int(m.group(1))] = a
                    elif s.startswith("LP"):
                        dark = s[2:3] != "C"
                    elif s.startswith("SR"):
                        end_sr()
                        m = re.match(r"SR(?:X(\d+))?(?:Y(\d+))?(?:I([-\d.]+))?(?:J([-\d.]+))?", s)
                        nx, ny = int(m.group(1) or 1), int(m.group(2) or 1)
                        if nx > 1 or ny > 1:
                            sr = (len(self.objs), nx, ny, float(m.group(3) or 0) * self._k(),
                                  float(m.group(4) or 0) * self._k())
                    elif s.startswith("TF."):
                        parts = s[3:].split(",", 1)
                        self.attrs[parts[0]] = parts[1] if len(parts) > 1 else ""
                continue
            w = st
            if not w:
                continue
            if w.startswith("G04") or w.startswith("G4") and not w.startswith("G40"):
                continue
            if w.startswith("M0"):
                break
            m = re.match(r"^G0*(\d+)", w)
            while m:
                g = int(m.group(1))
                w = w[m.end():]
                if g in (1, 2, 3):
                    interp = g
                elif g in (74, 75):
                    quad = g
                elif g == 36:
                    region, contour = True, []
                elif g == 37:
                    close_contour()
                    region = False
                elif g == 70:
                    self.units = "in"
                elif g == 71:
                    self.units = "mm"
                m = re.match(r"^G0*(\d+)", w)
            if not w:
                continue
            coords = dict((c, v) for c, v in re.findall(r"([XYIJ])([+-]?[\d.]+)", w))
            dm = re.search(r"D0*(\d+)$", w)
            d = int(dm.group(1)) if dm else None
            if d is not None and d >= 10:
                if d not in self.aps:
                    raise ValueError(f"aperture D{d} selected but never defined")
                ap = d
                continue
            if d is None and not coords:
                continue
            if d is None:
                d = op
            if d is None:
                continue
            op = d
            if self.units is None:
                self.units = "in" if not found_fs else "mm"
            nx_ = self._num(coords["X"]) if "X" in coords else x
            ny_ = self._num(coords["Y"]) if "Y" in coords else y
            if d == 1:
                if interp == 1:
                    pts = [(x, y), (nx_, ny_)]
                else:
                    i_ = self._num(coords["I"]) if "I" in coords else 0.0
                    j_ = self._num(coords["J"]) if "J" in coords else 0.0
                    pts = self._arc((x, y), (nx_, ny_), i_, j_, interp == 2, quad)
                if region:
                    if not contour:
                        contour = [(x, y)]
                    contour += pts[1:]
                else:
                    if ap is None:
                        raise ValueError("draw before any aperture was selected")
                    self.objs.append(("D", ap, pts, dark))
                    self.draws += 1
            elif d == 2:
                if region:
                    close_contour()
            elif d == 3:
                if ap is None:
                    raise ValueError("flash before any aperture was selected")
                self.objs.append(("F", ap, nx_, ny_, dark))
                self.flashes += 1
            x, y = nx_, ny_
        if region:
            close_contour()
        end_sr()
        if not found_fs and not self.aps and not self.objs:
            raise ValueError(f"{self.name or 'file'} is not a Gerber file (no %FS% format statement)")

    @staticmethod
    def _arc(p0, p1, i, j, cw, quad):
        if quad == 75:
            return _arc_points(p0, p1, (p0[0] + i, p0[1] + j), cw)
        best = None
        for sx in (1, -1):
            for sy in (1, -1):
                c = (p0[0] + sx * abs(i), p0[1] + sy * abs(j))
                a0 = math.atan2(p0[1] - c[1], p0[0] - c[0])
                a1 = math.atan2(p1[1] - c[1], p1[0] - c[0])
                sweep = ((a0 - a1) if cw else (a1 - a0)) % (2 * math.pi)
                if sweep > math.pi / 2 + 1e-6:
                    continue
                err = abs(math.dist(p0, c) - math.dist(p1, c))
                if best is None or err < best[0]:
                    best = (err, c)
        if best is None:
            return [p0, p1]
        pts = _arc_points(p0, p1, best[1], cw)
        if math.dist(p0, p1) < 1e-12:  # single quadrant: start == end is a zero-length arc
            return [p0, p1]
        return pts

    # ---- results
    def path_ext(self):
        xs, ys = [], []
        for o in self.objs:
            if o[0] == "F":
                xs.append(o[2])
                ys.append(o[3])
            else:
                pts = o[2] if o[0] == "D" else o[1]
                xs += [p[0] for p in pts]
                ys += [p[1] for p in pts]
        return [min(xs), min(ys), max(xs), max(ys)] if xs else None

    def ext(self):
        bx = [math.inf, math.inf, -math.inf, -math.inf]

        def grow(x0, y0, x1, y1):
            bx[0], bx[1], bx[2], bx[3] = min(bx[0], x0), min(bx[1], y0), max(bx[2], x1), max(bx[3], y1)
        for o in self.objs:
            if o[0] == "R":
                grow(min(p[0] for p in o[1]), min(p[1] for p in o[1]), max(p[0] for p in o[1]), max(p[1] for p in o[1]))
                continue
            b = self.aps[o[1]].box
            pts = [(o[2], o[3])] if o[0] == "F" else o[2]
            for px, py in pts:
                grow(px + b[0], py + b[1], px + b[2], py + b[3])
        return bx if bx[0] <= bx[2] else None

    def layer(self) -> str:
        return guess_layer(self.name, self.attrs.get("FileFunction"))


def _shift(o, dx, dy):
    if o[0] == "F":
        return ("F", o[1], o[2] + dx, o[3] + dy, o[4])
    if o[0] == "D":
        return ("D", o[1], [(x + dx, y + dy) for x, y in o[2]], o[3])
    return ("R", [(x + dx, y + dy) for x, y in o[1]], o[2])


def guess_layer(filename: str, file_function: str | None) -> str:
    """KiCad layer name from the X2 FileFunction, else the file name, else the Protel extension."""
    if file_function:
        f = [s.strip() for s in file_function.split(",")]
        if f[0] == "Copper" and len(f) >= 3:
            n = int(re.sub(r"\D", "", f[1]) or 0)
            return {"Top": "F.Cu", "Bot": "B.Cu"}.get(f[2], f"In{max(n - 1, 1)}.Cu")
        if f[0] in _X2_KIND and len(f) >= 2 and f[1] in _X2_SIDE:
            return f"{_X2_SIDE[f[1]]}.{_X2_KIND[f[0]]}"
        if f[0] == "Profile":
            return "Edge.Cuts"
        if f[0] in ("Plated", "NonPlated", "MixedPlating"):
            return "drill"
    stem = Path(filename).stem
    m = _NAME_RE.search(stem)
    if m:
        return f"{m.group(1)}.{_NAME_KIND[m.group(2)]}"
    for rx, lay in _NAME_OTHER:
        if rx.search(stem):
            return lay
    m = re.search(r"(?:^|[-_.])User[_.](\d+)$", stem)
    if m:
        return f"User.{m.group(1)}"
    if m := _WORDS_RE.search(stem.lower()):
        return f"{_WORD_SIDE[m['s1'] or m['s2']]}.{_WORD_KIND[m['k1'] or m['k2']]}"
    if _OUTLINE_RE.search(stem.lower()):
        return "Edge.Cuts"
    ext = Path(filename).suffix.lower()
    if ext in _EXT_LAYER:
        return _EXT_LAYER[ext]
    m = re.fullmatch(r"\.g(\d+)", ext)
    if m:
        return f"In{int(m.group(1))}.Cu"
    return "other"


# ============================================================================= Excellon
class Excellon:
    """A parsed Excellon drill file: holes [(x, y, d mm, plated, slot_end or None)]."""

    def __init__(self, text: str, name: str = ""):
        self.name = name
        self.units = "in"
        self.zeros = None
        self.fmt = None
        self.tools: dict[int, tuple[float, bool | None]] = {}
        self.holes: list = []
        self._parse(text)

    def _num(self, s: str) -> float:
        # LZ: leading zeros kept, trailing ones omitted
        return _coordinate(s, self.fmt or EXCELLON_DEFAULT_FORMAT[self.units], self.zeros == "LZ", MM_PER_INCH if self.units == "in" else 1.0)

    def _parse(self, text: str):
        lines = [ln.strip() for ln in text.splitlines()]
        if not any(ln.startswith("M48") for ln in lines[:50]):
            raise ValueError(f"{self.name or 'file'} is not an Excellon drill file (no M48 header)")
        low = Path(self.name).stem.upper()
        file_plated = False if re.search(r"(^|[-_])NPTH", low) else (True if re.search(r"(^|[-_])PTH", low) else None)
        pend_plated = None
        header = True
        tool = None
        x = y = 0.0
        route = False
        route_start = None
        tool_down = False
        for ln in lines:
            if not ln:
                continue
            if ln.startswith(";"):
                m = re.search(r"TF\.FileFunction,(\w+)", ln)
                if m:
                    file_plated = {"Plated": True, "NonPlated": False}.get(m.group(1), file_plated)
                m = re.search(r"TA\.AperFunction,(\w+)", ln)
                if m:
                    pend_plated = {"Plated": True, "NonPlated": False}.get(m.group(1))
                m = re.search(r"FORMAT=\{(\d+):(\d+)", ln)
                if m:
                    self.fmt = (int(m.group(1)), int(m.group(2)))
                continue
            u = ln.upper()
            if u.startswith(("METRIC", "INCH")):
                self.units = "mm" if u.startswith("METRIC") else "in"
                if ",LZ" in u:
                    self.zeros = "LZ"
                elif ",TZ" in u:
                    self.zeros = "TZ"
                m = re.search(r",(0+)\.(0+)", u)
                if m:
                    self.fmt = (len(m.group(1)), len(m.group(2)))
                continue
            if u in ("M71", "M72"):
                self.units = "mm" if u == "M71" else "in"
                continue
            if u == "%" or u == "M95":
                header = False
                continue
            m = re.match(r"^T0*(\d+)(.*)$", u)
            if m:
                tnum, rest = int(m.group(1)), m.group(2)
                cm = re.search(r"C([\d.]+)", rest)
                if cm:
                    d = float(cm.group(1)) * (MM_PER_INCH if self.units == "in" else 1.0)
                    self.tools[tnum] = (d, pend_plated)
                    pend_plated = None
                if not header:
                    tool = tnum
                continue
            if header:
                continue
            if u.startswith("M30") or u.startswith("M00"):
                break
            if u == "M15":
                tool_down = True
                route_start = (x, y)
                continue
            if u == "M16" or u == "M17":
                if tool_down and route_start is not None and (x, y) != route_start:
                    self._hole(tool, route_start[0], route_start[1], file_plated, (x, y))
                tool_down = False
                route_start = None
                continue
            if u.startswith("G05") or u.startswith("G81"):
                route = False
                continue
            gm = re.match(r"^G0*([0-3])(?!\d)", u)
            if gm:
                if gm.group(1) == "0":
                    route = True
                u = u[gm.end():]
                if not u:
                    continue
            if "G85" in u:
                a, b = u.split("G85", 1)
                x, y = self._xy(a, x, y)
                x2, y2 = self._xy(b, x, y)
                self._hole(tool, x, y, file_plated, (x2, y2))
                x, y = x2, y2
                continue
            if re.match(r"^[XY]", u):
                x, y = self._xy(u, x, y)
                if not route:
                    self._hole(tool, x, y, file_plated, None)
                continue
            rm = re.match(r"^R(\d+)(.*)$", u)
            if rm and not route:
                dx, dy = self._xy(rm.group(2), 0.0, 0.0)
                for _ in range(int(rm.group(1))):
                    x, y = x + dx, y + dy
                    self._hole(tool, x, y, file_plated, None)

    def _xy(self, s, x, y):
        mx = re.search(r"X([+-]?[\d.]+)", s)
        my = re.search(r"Y([+-]?[\d.]+)", s)
        return (self._num(mx.group(1)) if mx else x), (self._num(my.group(1)) if my else y)

    def _hole(self, tool, x, y, file_plated, end):
        if tool not in self.tools:
            raise ValueError(f"hole with undefined tool T{tool} in {self.name}")
        d, pl = self.tools[tool]
        plated = pl if pl is not None else (file_plated if file_plated is not None else True)
        self.holes.append((x, y, d, plated, end))

    def summary(self) -> dict:
        by: dict = {}
        for _, _, d, pl, _ in self.holes:
            k = f"{d:.{DIAM_DECIMALS}f}"
            e = by.setdefault(k, {"n": 0, "pth": 0, "npth": 0})
            e["n"] += 1
            e["pth" if pl else "npth"] += 1
        return {"file": Path(self.name).name, "kind": "drill", "layer": "drill", "units": self.units,
                "holes": len(self.holes), "pth": sum(1 for h in self.holes if h[3]),
                "npth": sum(1 for h in self.holes if not h[3]), "slots": sum(1 for h in self.holes if h[4]),
                "by_d": dict(sorted(by.items(), key=lambda kv: float(kv[0])))}


# ============================================================================= loading
_SKIP_SUFFIX = {".gbrjob", ".pdf", ".png", ".svg", ".zip", ".json", ".txt", ".rpt", ".csv", ".pos"}


def _paths(path_or_dir) -> tuple[list[Path], bool]:
    items = path_or_dir if isinstance(path_or_dir, (list, tuple)) else [path_or_dir]
    if not items:
        raise ValueError("no path given")
    out, explicit = [], False
    for it in items:
        if not isinstance(it, str):
            raise TypeError(f"path must be a string, got {type(it).__name__}")
        p = Path(it)
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.is_file())
        elif p.is_file():
            out.append(p)
            explicit = True
        else:
            raise FileNotFoundError(f"no such file or folder: {it}")
    return out, explicit and len(items) == 1 and Path(items[0]).is_file()


def load_files(path_or_dir) -> tuple[list, list[str]]:
    """[(Gerber|Excellon)], skipped file names."""
    files, single = _paths(path_or_dir)
    done, skipped = [], []
    for f in files:
        if f.suffix.lower() in _SKIP_SUFFIX and not single:
            skipped.append(f.name)
            continue
        try:
            text = f.read_text(encoding="ascii", errors="replace")
        except OSError as e:
            raise ValueError(f"cannot read {f}: {e}") from e
        head = text[:4000]
        try:
            if re.search(r"^\s*M48\s*$", head, re.M):
                done.append(Excellon(text, str(f)))
            elif "%FS" in head or "%MO" in head or re.search(r"D0?[123]\*", text):
                done.append(Gerber(text, str(f)))
            else:
                raise ValueError(f"{f.name} is neither a Gerber nor an Excellon file")
        except ValueError:
            if single:
                raise
            skipped.append(f.name)
    if not done:
        raise ValueError(f"no Gerber or Excellon files in {path_or_dir}")
    return done, skipped


def _r(v):
    return [round(c, EXT_DECIMALS) for c in v] if v else None


def _gsum(g: Gerber) -> dict:
    return {"file": Path(g.name).name, "kind": "gerber", "layer": g.layer(), "units": g.units or "mm",
            "ext": _r(g.ext()), "path_ext": _r(g.path_ext()), "flashes": g.flashes, "draws": g.draws,
            "regions": g.regions, "aps": {f"D{k}": a.desc for k, a in sorted(g.aps.items())}}


@mcp.tool()
def gerber_info(path_or_dir: str | list[str]) -> dict:
    """Gerber Viewer, as data: read Gerber (RS-274X/X2) and Excellon drill files (a file, a folder,
    or a list of them) and summarise each. Gerber: layer (from X2 FileFunction, else file name,
    else Protel extension), units, ext (image extents incl. aperture size, mm, Gerber Y-up
    coordinates: KiCad's y is -y here), path_ext (centrelines/flash points), flashes, draws,
    regions, aps (D code -> shape). Drill: holes, pth, npth, slots, by_d {diameter mm: {n, pth, npth}}.
    Unreadable files in a folder are listed in 'skipped'."""
    done, skipped = load_files(path_or_dir)
    files = [_gsum(f) if isinstance(f, Gerber) else f.summary() for f in done]
    return {"files": files, "skipped": skipped}


# ============================================================================= render
def _order(layer: str) -> tuple:
    side = 0 if layer.startswith("B.") else (2 if layer.startswith("F.") else 1)
    kind = layer.split(".", 1)[-1]
    if layer.endswith(".Cu"):
        if layer == "B.Cu":
            return (1, 0, 0)
        if layer == "F.Cu":
            return (1, 2, 0)
        return (1, 1, -int(re.sub(r"\D", "", layer) or 0))
    rank = {"Fab": 0, "CrtYd": 1, "Adhes": 2, "Paste": 3, "Mask": 4, "SilkS": 5}
    if side in (0, 2):
        r = rank.get(kind, 0)
        return (0, 0, r) if side == 0 else (2, 0, r)
    tail = {"drill": 1, "Edge.Cuts": 2}
    return (3, tail.get(layer, 0), 0)


def colour(layer: str) -> tuple:
    if layer in COLOURS:
        return COLOURS[layer]
    m = re.fullmatch(r"In(\d+)\.Cu", layer)
    if m:
        return INNER_COLOURS[(int(m.group(1)) - 1) % len(INNER_COLOURS)]
    return COLOURS["other"]


_LONG_NAMES = {"F.Silkscreen": "F.SilkS", "B.Silkscreen": "B.SilkS"}   # KiCad's own names -> the short ones here


def _wanted(layer: str, fname: str, layers) -> bool:
    if layers is None:
        return layer.endswith(".Cu") or layer in DEFAULT_LAYERS
    if "all" in layers:
        return True
    layers = {_LONG_NAMES.get(x, x) for x in layers}
    return layer in layers or fname in layers or ("cu" in layers and layer.endswith(".Cu"))


@mcp.tool()
def render_gerbers(path_or_dir: str | list[str], out_png: str, layers: list[str] | None = None,
                   dpi: float = DEFAULT_DPI) -> dict:
    """Render Gerber/Excellon files (file, folder or list, e.g. [gerber_dir, drill_dir]) as one
    stacked PNG in KiCad's colours, bottom layers first, holes and outline on top.
    layers: KiCad layer names or file names to include (default: copper, silkscreen, Edge.Cuts,
    drill; 'all' for everything). dpi (default 600) is lowered if the image would exceed
    MAX_RENDER_PIXELS. Returns png, px [w, h], dpi used, layers drawn, ext [x0, y0, x1, y1] (mm,
    Gerber Y up) of the image: pixel (col, row) = ((x - x0), (y1 - y)) * dpi / 25.4."""
    from PIL import Image, ImageDraw
    if isinstance(dpi, bool) or not isinstance(dpi, (int, float)) or not math.isfinite(dpi) \
            or not MIN_DPI <= dpi <= MAX_DPI:
        raise ValueError(f"dpi must be {MIN_DPI:g}..{MAX_DPI:g}, got {dpi!r}")
    if not isinstance(out_png, str) or Path(out_png).suffix.lower() != ".png":
        raise ValueError("out_png must be a .png path")
    if layers is not None:
        if isinstance(layers, str):
            layers = [s.strip() for s in layers.split(",") if s.strip()]
        if not isinstance(layers, (list, tuple)) or not all(isinstance(s, str) for s in layers):
            raise TypeError("layers must be a list of layer or file names")
    done, _ = load_files(path_or_dir)
    items = []
    for f in done:
        lay = f.layer() if isinstance(f, Gerber) else "drill"
        if _wanted(lay, Path(f.name).name, layers):
            items.append((lay, f))
    if not items and layers is None:   # e.g. one file of a layer the default set leaves out
        items = [(f.layer() if isinstance(f, Gerber) else "drill", f) for f in done]
    if not items:
        raise ValueError(f"no file matches layers {layers}")
    items.sort(key=lambda it: _order(it[0]))
    boxes = []
    for _, f in items:
        if isinstance(f, Gerber):
            e = f.ext()
        else:
            hs = f.holes
            e = [min(h[0] - h[2] / 2 for h in hs), min(h[1] - h[2] / 2 for h in hs),
                 max(h[0] + h[2] / 2 for h in hs), max(h[1] + h[2] / 2 for h in hs)] if hs else None
        if e:
            boxes.append(e)
    if not boxes:
        raise ValueError("the selected files draw nothing")
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    margin = max(RENDER_MARGIN_MM, RENDER_MARGIN_FRAC * max(x1 - x0, y1 - y0))
    x0, y0, x1, y1 = x0 - margin, y0 - margin, x1 + margin, y1 + margin
    dpi = float(dpi)
    area_in2 = ((x1 - x0) / MM_PER_INCH) * ((y1 - y0) / MM_PER_INCH)
    if area_in2 * dpi * dpi > MAX_RENDER_PIXELS:
        dpi = math.sqrt(MAX_RENDER_PIXELS / area_in2)
    s = dpi / MM_PER_INCH
    W, H = max(1, round((x1 - x0) * s)), max(1, round((y1 - y0) * s))

    def P(x, y):
        return ((x - x0) * s, (y1 - y) * s)

    img = Image.new("RGB", (W, H), BACKGROUND)
    drawn = []
    for lay, f in items:
        mask = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(mask)
        if isinstance(f, Excellon):
            for hx, hy, dia, _, end in f.holes:
                r = dia / 2 * s
                for cx, cy in [P(hx, hy)] + ([P(*end)] if end else []):
                    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
                if end:
                    d.line([P(hx, hy), P(*end)], fill=255, width=max(1, round(dia * s)))
        else:
            _paint(f, d, mask, P, s)
        a = LAYER_ALPHA.get(lay, 1.0)
        if a < 1.0:
            mask = mask.point(lambda v, a=a: round(v * a))
        img.paste(colour(lay), (0, 0, W, H), mask)
        drawn.append(lay)
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return {"png": str(out), "px": [W, H], "dpi": round(dpi, 3), "layers": drawn,
            "ext": [round(v, EXT_DECIMALS + 2) for v in (x0, y0, x1, y1)]}


def _paint(g: Gerber, d, mask, P, s):
    from PIL import Image, ImageDraw
    stamps: dict = {}
    for o in g.objs:
        if o[0] == "R":
            d.polygon([P(x, y) for x, y in o[1]], fill=255 if o[2] else 0)
            continue
        ap = g.aps[o[1]]
        fill = 255 if o[-1] else 0
        if o[0] == "F":
            fx, fy = o[2], o[3]
            if ap.simple:
                for poly, _ in ap.polys:
                    d.polygon([P(fx + x, fy + y) for x, y in poly], fill=fill)
            else:  # holes / clear primitives are see-through inside the aperture only
                if o[1] not in stamps:
                    b = ap.box
                    sw, sh = max(1, math.ceil((b[2] - b[0]) * s) + 2), max(1, math.ceil((b[3] - b[1]) * s) + 2)
                    st = Image.new("L", (sw, sh), 0)
                    sd = ImageDraw.Draw(st)
                    for poly, dark in ap.polys:
                        sd.polygon([((x - b[0]) * s + 1, (b[3] - y) * s + 1) for x, y in poly], fill=255 if dark else 0)
                    stamps[o[1]] = st
                st = stamps[o[1]]
                b = ap.box
                px, py = P(fx + b[0], fy + b[3])
                mask.paste(fill, (round(px) - 1, round(py) - 1, round(px) - 1 + st.width, round(py) - 1 + st.height), st)
            continue
        pts = [P(x, y) for x, y in o[2]]
        if ap.circle is not None:
            wpx = ap.circle * s
            r = wpx / 2
            if len(pts) >= 2:
                d.line(pts, fill=fill, width=max(1, round(wpx)), joint="curve")
            for cx, cy in (pts[0], pts[-1]):
                d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill)
        else:
            dark_pts = [p for poly, dk in ap.polys if dk for p in poly]
            for (ax, ay), (bx, by) in zip(o[2], o[2][1:]):
                hull = _hull([(ax + x, ay + y) for x, y in dark_pts] + [(bx + x, by + y) for x, y in dark_pts])
                d.polygon([P(x, y) for x, y in hull], fill=fill)


# ============================================================================= compare
def _board_facts(board_path: str) -> dict:
    import pcbnew
    b = read_board(board_path)
    poly = pcbnew.SHAPE_POLY_SET()
    outline = None
    try:
        b.GetBoardPolygonOutlines(poly, False)
        if poly.OutlineCount():
            bb = poly.BBox()
            k = 1e-6
            outline = [bb.GetLeft() * k, -bb.GetBottom() * k, bb.GetRight() * k, -bb.GetTop() * k]
    except Exception:  # noqa: BLE001 - a board without a closed outline
        outline = None
    holes: dict = {}

    def add(d_nm, plated):
        key = (round(d_nm * 1e-6, DIAM_DECIMALS), plated)
        holes[key] = holes.get(key, 0) + 1
    for t in b.GetTracks():
        if t.GetClass() == "PCB_VIA":
            add(t.GetDrillValue(), True)
    for fp in b.GetFootprints():
        for p in fp.Pads():
            ds = p.GetDrillSize()
            if ds.x > 0 and ds.y > 0:
                add(min(ds.x, ds.y), p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH)
    return {"outline": outline, "holes": holes, "cu": b.GetCopperLayerCount()}


@mcp.tool()
def compare_gerbers_to_board(gerber_dir: str, board_path: str, drill_dir: str | None = None,
                             tol_mm: float | None = None) -> dict:
    """Check a fabrication set against its board: Edge.Cuts outline extents (board Y negated, as
    Gerber has it), drill holes by (diameter, plated) from the Excellon files, and copper layer
    count. Drill files are read from drill_dir, else gerber_dir, else a 'drill' folder beside it
    (KiCad's outputs/gerbers + outputs/drill). tol_mm: outline tolerance (default COMPARE_TOL_MM
    plus COMPARE_TOL_FRAC of the size). Returns ok and mismatches [{what, gerber, board, ...}]."""
    if not isinstance(board_path, str) or not isinstance(gerber_dir, str):
        raise TypeError("gerber_dir and board_path must be strings")
    bp = Path(board_path)
    if not bp.is_file() or bp.suffix != ".kicad_pcb":
        raise FileNotFoundError(f"no .kicad_pcb at {board_path}")
    done, _ = load_files(gerber_dir)
    drills = [f for f in done if isinstance(f, Excellon)]
    if drill_dir is not None:
        drills = [f for f in load_files(drill_dir)[0] if isinstance(f, Excellon)]
    elif not drills:
        sib = Path(gerber_dir).parent / "drill"
        if Path(gerber_dir).is_dir() and sib.is_dir():
            try:
                drills = [f for f in load_files(str(sib))[0] if isinstance(f, Excellon)]
            except ValueError:
                drills = []
    gerbers = [f for f in done if isinstance(f, Gerber)]
    board = _board_facts(str(bp))
    mism = []
    edge = [g for g in gerbers if g.layer() == "Edge.Cuts"]
    g_out = _r(edge[0].path_ext()) if edge else None
    b_out = _r(board["outline"])
    if g_out is None or b_out is None:
        if g_out != b_out:
            mism.append({"what": "outline", "gerber": g_out, "board": b_out})
    else:
        size = max(b_out[2] - b_out[0], b_out[3] - b_out[1])
        tol = tol_mm if tol_mm is not None else COMPARE_TOL_MM + COMPARE_TOL_FRAC * size
        if isinstance(tol, bool) or not isinstance(tol, (int, float)) or not math.isfinite(tol) or tol < 0:
            raise ValueError("tol_mm must be a number >= 0")
        if any(abs(a - b) > tol for a, b in zip(g_out, b_out)):
            mism.append({"what": "outline", "gerber": g_out, "board": b_out})
    gh: dict = {}
    for f in drills:
        for _, _, d, pl, _ in f.holes:
            k = (round(d, DIAM_DECIMALS), pl)
            gh[k] = gh.get(k, 0) + 1
    if not drills:
        if board["holes"]:
            mism.append({"what": "drill", "gerber": "no drill files", "board": sum(board["holes"].values())})
    else:
        for k in sorted(set(gh) | set(board["holes"])):
            if gh.get(k, 0) != board["holes"].get(k, 0):
                mism.append({"what": "drill", "d": k[0], "plated": k[1], "gerber": gh.get(k, 0),
                             "board": board["holes"].get(k, 0)})
    cu = sum(1 for g in gerbers if g.layer().endswith(".Cu"))
    if cu != board["cu"]:
        mism.append({"what": "copper_layers", "gerber": cu, "board": board["cu"]})
    return {"ok": not mism, "mismatches": mism,
            "gerber": {"outline": g_out, "holes": sum(gh.values()), "cu": cu, "files": len(done) + (
                len(drills) if drill_dir is not None else 0)},
            "board": {"outline": b_out, "holes": sum(board["holes"].values()), "cu": board["cu"]}}
