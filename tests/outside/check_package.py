#!/usr/bin/env python3
"""Is this fab package really the board in this KiCad project? An outside check.

    python check_package.py PACKAGE PROJECT

PACKAGE is the folder or zip that goes to the fab; PROJECT is the .kicad_pcb, .kicad_pro or project folder.
This script shares nothing with the tools that write packages: it reads the Gerbers and drill files with
gerbonara, does the geometry with shapely, and takes the truth from KiCad's own exports (kicad-cli), made
from a copy of the project. It never writes to the project or the package.

Every check ends as passed, failed or not checked, with the reason. Exit code: 0 all passed, 1 something
failed, 2 nothing failed but something was not checked, 3 the check could not start.
Positions in messages are in KiCad's board coordinates (mm, y down), as the board editor shows them.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import warnings
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

try:
    import shapely
    from gerbonara import ExcellonFile, GerberFile
    from gerbonara import graphic_objects as go
    from gerbonara import graphic_primitives as gp
    from gerbonara.apertures import CircleAperture
    from gerbonara.utils import MM
    from shapely import affinity
    from shapely.geometry import LineString, Point, Polygon, box
    from shapely.ops import nearest_points, unary_union
except ImportError as e:
    if __name__ != "__main__":
        raise
    sys.exit(f"check_package needs gerbonara and shapely (pip install gerbonara shapely): {e}")

PASSED, FAILED, UNCHECKED = "passed", "failed", "not checked"

POS_TOL = 0.01          # mm: a hole, pad or outline this far off is in another place
SIZE_TOL = 0.006        # mm: drill size (an inch file rounds to 0.0001 in)
PLACE_TOL = 0.02        # mm: a part's position in the position file
TOUCH = 0.003           # mm: a hole's wall touches copper this near (circles are drawn as polygons)
NECK = 0.02             # mm: copper joined only by a neck thinner than twice this counts as cut
SLIVER = 0.012          # mm: differences from a fresh export thinner than twice this are rounding
MAX_SHOWN = 8           # places named in one message list
MAX_UNZIPPED = 1 << 30  # bytes

SIDES = {"F": "top", "B": "bottom"}


class Unreadable(Exception):
    """A file that can't be read completely: never guess what it holds."""


# ---------------------------------------------------------------- results

@dataclass
class Check:
    id: str
    title: str
    status: str = PASSED
    problems: list = field(default_factory=list)   # why it failed
    unchecked: list = field(default_factory=list)  # what could not be checked, and why
    notes: list = field(default_factory=list)      # for a person to look at

    def fail(self, msg):
        self.problems.append(msg)
        self.status = FAILED

    def skip(self, why):
        self.unchecked.append(why)
        if self.status != FAILED:
            self.status = UNCHECKED

    def fail_many(self, msgs, what="more"):
        msgs = list(msgs)
        for m in msgs[:MAX_SHOWN]:
            self.fail(m)
        if len(msgs) > MAX_SHOWN:
            self.fail(f"... and {len(msgs) - MAX_SHOWN} {what}")


def xy(x, y):
    return f"({x:.2f}, {-y:.2f})"


def places(points):
    """Pads by name, then vias by place."""
    return sorted({p.name for p in points if p.ref != "VIA"}) + sorted({f"via {xy(p.x, p.y)}" for p in points if p.ref == "VIA"})


def some(items, n=6):
    items = [str(i) for i in items]
    return ", ".join(items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")


# ---------------------------------------------------------------- geometry

def _arc_points(p1, p2, c, clockwise):
    """Points along a Gerber arc from p1 to p2 around c (equal ends: a full circle)."""
    r = math.dist(p1, c)
    if r < 1e-9:
        return [p1, p2]
    a1, a2 = math.atan2(p1[1] - c[1], p1[0] - c[0]), math.atan2(p2[1] - c[1], p2[0] - c[0])
    if math.dist(p1, p2) < 1e-6:
        sweep = -math.tau if clockwise else math.tau
    else:
        sweep = (a2 - a1) % math.tau
        if clockwise:
            sweep -= math.tau
    n = max(2, math.ceil(abs(sweep) / (2 * math.acos(max(0.0, 1 - min(1.0, 0.0008 / r))))))
    return [p1] + [(c[0] + r * math.cos(a1 + sweep * i / n), c[1] + r * math.sin(a1 + sweep * i / n))
                   for i in range(1, n)] + [p2]


def _segs(r):
    return max(12, min(90, math.ceil(math.pi / 4 / math.acos(max(0.0, 1 - min(1.0, 0.0008 / max(r, 1e-6)))))))


def _disc(x, y, r):
    return Point(x, y).buffer(r, quad_segs=_segs(r))


def _stroke(points, width):
    pts = [p for i, p in enumerate(points) if i == 0 or math.dist(p, points[i - 1]) > 1e-9]
    r = width / 2
    return _disc(*pts[0], r) if len(pts) == 1 else LineString(pts).buffer(r, quad_segs=_segs(r))


def _ring_shape(pts):
    """The area inside a closed Gerber contour. A contour may touch itself (a cut-in to a hole): the area
    must then equal the signed area of the walk, or the contour overlaps itself and is ambiguous."""
    pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
    if len(pts) < 3 or (len(pts) == 3 and pts[0] == pts[-1]):
        return Polygon()
    poly = Polygon(pts)
    if poly.is_valid:
        return poly
    want = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))) / 2
    best = None
    for how in ({"method": "structure", "keep_collapsed": False}, {"method": "linework"}):
        s = _polys_of(shapely.make_valid(poly, **how))
        s = unary_union(s) if s else Polygon()
        if best is None or abs(s.area - want) < abs(best.area - want):
            best = s
        if abs(best.area - want) <= 1e-4 * want + 1e-6:
            return best
    if abs(best.area - want) > 0.01 * want + 0.001:
        x, y = pts[0]
        raise Unreadable(f"a filled area starting at {xy(x, y)} crosses itself, so what it covers is not defined")
    return best


def _polys_of(g):
    if g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [p for part in getattr(g, "geoms", ()) for p in _polys_of(part)]


def _prim_shape(p):
    if isinstance(p, gp.Circle):
        return _disc(p.x, p.y, p.r)
    if isinstance(p, gp.Line):
        return _stroke([(p.x1, p.y1), (p.x2, p.y2)], p.width)
    if isinstance(p, gp.Arc):
        return _stroke(_arc_points((p.x1, p.y1), (p.x2, p.y2), (p.cx, p.cy), p.clockwise), p.width)
    if isinstance(p, gp.Rectangle):   # rotation is counter-clockwise, in radians
        r = box(p.x - p.w / 2, p.y - p.h / 2, p.x + p.w / 2, p.y + p.h / 2)
        return affinity.rotate(r, p.rotation, origin=(p.x, p.y), use_radians=True)
    if isinstance(p, gp.ArcPoly):
        pts = []
        for a, b, (cw, c) in p.segments:
            pts += [a, b] if cw is None else _arc_points(a, b, c, cw)
        return _ring_shape([tuple(map(float, q)) for q in pts])
    raise Unreadable(f"unknown shape {type(p).__name__}")


def _compose(pairs):
    """(dark, shape) in drawing order -> the area left dark; clear shapes erase what is under them."""
    out, run, dark = Polygon(), [], True
    for d, s in [*pairs, (None, None)]:
        if run and d != dark:
            u = unary_union(run)
            out = (unary_union([out, u]) if dark else out.difference(u))
            run = []
        if d is None:
            break
        dark = d
        if not s.is_empty:
            run.append(s)
    return out


@dataclass
class Layer:
    """One Gerber file, drawn."""
    name: str
    shape: object                 # everything dark, as one shapely geometry
    flashes: list                 # (x, y, shape, attributes)
    paths: list                   # centre lines of strokes: lists of points
    empty: bool
    notes: list


# commands gerbonara 1.6 reads wrongly or skips, so a file with one is not read at all
_CANT = [(r"SRX(?!1Y1I)", "a repeated block (SR)"), (r"AB", "an aperture block (AB)"),
         (r"LM[^N]", "mirrored apertures (LM)"), (r"LR(?!0*\.?0*\*?$)", "rotated apertures (LR)"),
         (r"LS(?!1\.?0*\*?$)", "scaled apertures (LS)"), (r"IF", "an included file (IF)"),
         (r"IPNEG", "a negative image (IP)"), (r"MI(?!A0B0|A0\*?$|B0\*?$)", "a mirrored image (MI)"),
         (r"IR(?!0+\*?$)", "a rotated image (IR)"), (r"SF(?!A1\.?0*B1\.?0*\*?$)", "a scaled image (SF)"),
         (r"OF(?!A0\.?0*B0\.?0*\*?$)", "an image offset (OF)"), (r"AS(?!AXBY)", "swapped axes (AS)")]


def read_gerber(name, data: bytes) -> Layer:
    text = data.decode("utf-8", "replace")
    if not text.strip():
        raise Unreadable("the file is empty")
    bare = re.sub(r"G04[^*]*\*", "", text)
    if not re.search(r"M0?2\*", bare):
        raise Unreadable("the file is cut off: it has no end mark (M02)")
    for cmd in re.findall(r"%([^%]*)%", bare):
        for rx, what in _CANT:
            if re.match(rx, cmd.strip()):
                raise Unreadable(f"it uses {what}, which this checker can't read")
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        try:
            g = GerberFile.from_string(text, filename=name)
        except Exception as e:  # noqa: BLE001  (gerbonara raises many kinds)
            raise Unreadable(f"not a Gerber file gerbonara can read: {e}") from e
    msgs = sorted({str(w.message) for w in seen})
    for m in msgs:
        if "Unknown statement" in m or "truncated" in m:
            raise Unreadable(m)
    pairs, flashes, paths, cache = [], [], [], {}
    try:
        for o in g.objects:
            dark = o.polarity_dark
            if isinstance(o, go.Flash):
                key = id(o.aperture)
                if key not in cache:
                    cache[key] = _compose([(p.polarity_dark, _prim_shape(p)) for p in o.aperture.flash(0, 0, MM, True)])
                x, y = MM(o.x, o.unit), MM(o.y, o.unit)
                s = affinity.translate(cache[key], x, y)
                flashes.append((x, y, s, o.attrs))
            elif isinstance(o, go.Region):
                s = unary_union([_prim_shape(p) for p in o.to_primitives(MM)])
            else:
                c = o.converted(MM)
                pts = [c.p1, c.p2] if isinstance(o, go.Line) else _arc_points(c.p1, c.p2, c.center, c.clockwise)
                paths.append(pts)
                if isinstance(o.aperture, CircleAperture):
                    s = _stroke(pts, o.aperture.equivalent_width(MM))
                else:   # any other pen: the area its (convex) outline sweeps
                    pen = unary_union([_prim_shape(p) for p in o.aperture.flash(0, 0, MM, True)]).convex_hull
                    s = unary_union([unary_union([affinity.translate(pen, *a), affinity.translate(pen, *b)]).convex_hull
                                     for a, b in zip(pts, pts[1:])])
            pairs.append((dark, s))
        shape = _compose(pairs)
    except Unreadable:
        raise
    except Exception as e:  # noqa: BLE001
        raise Unreadable(f"its shapes can't be drawn: {type(e).__name__}: {e}") from e
    return Layer(name, shape, flashes, paths, not pairs, msgs)


def pieces(shape):
    return _polys_of(shape)


# ---------------------------------------------------------------- drill files

@dataclass
class Hole:
    x: float
    y: float
    d: float
    length: float      # end to end, equal to d for a round hole
    angle: float       # of a slot, 0..180
    plated: object     # True, False or None (the file does not say)
    span: tuple        # first and last copper layer
    shape: object
    file: str

    def what(self):
        size = f"{self.d:.2f} mm" if self.length - self.d < SIZE_TOL else f"{self.length:.2f} x {self.d:.2f} mm slot,"
        return f"{size} {'plated' if self.plated else 'plain' if self.plated is False else 'plated-or-not-said'} hole"


def file_function(text):
    """The X2 FileFunction, whether written as a command or inside a comment, as a list; [] if absent."""
    m = re.search(r"TF\.FileFunction,([^*%\r\n]+)", text)
    return [p.strip() for p in m[1].split(",")] if m else []


def plating_by_name(name):
    n = name.lower()
    if re.search(r"npth|non[-_ ]?plated|unplated", n):
        return False
    return True if re.search(r"pth|plated", n) else None


def read_drill(name, data: bytes, layers: int):
    """Holes of one Excellon file and what is wrong with its header. gerbonara reads the holes, but it drops
    KiCad's plating marks (they are '; #@! TF' and '; #@! TA' comments, and its open(plated=...) argument is
    never used), so they are read here and handed to it in the one form it knows, ';TYPE=PLATED'."""
    text = data.decode("utf-8", "replace")
    if not text.strip():
        raise Unreadable("the file is empty")
    if not re.search(r"^\s*M(30|00)\s*$", text, re.M):
        raise Unreadable("the file is cut off: it has no end mark (M30)")
    problems = []
    ff = file_function(text)
    said = {"Plated": True, "NonPlated": False}.get(ff[0]) if ff else None
    named = None if ff and ff[0] == "MixedPlating" else plating_by_name(name)
    if said is not None and named is not None and said != named:
        problems.append(f"{name}: its name says {'plated' if named else 'not plated'} but inside it says "
                        f"{'plated' if said else 'not plated'}")
    default = said if said is not None else named
    span = (int(ff[1]), int(ff[2])) if len(ff) > 2 and ff[1].isdigit() and ff[2].isdigit() else (1, layers)
    unit_note = re.search(r"FORMAT=\{[^}]*?/\s*(inch|metric)\s*/", text)
    unit = re.search(r"^\s*(METRIC|INCH|M71|M72)\b", text, re.M)
    if not unit:
        raise Unreadable("it does not say whether it is in mm or inches")
    if unit_note and (unit_note[1] == "metric") != (unit[1] in ("METRIC", "M71")):
        problems.append(f"{name}: inch and mm are mixed up: its comment says {unit_note[1]}, its header says {unit[1]}")
    out, tool = [], None
    for line in text.splitlines():
        m = re.search(r"TA\.AperFunction,(NonPlated|Plated)", line)
        if m:
            tool = m[1] == "Plated"
        m = re.match(r"\s*;\s*TYPE=(NON_PLATED|PLATED)", line)
        if m:
            tool = m[1] == "PLATED"
        if re.match(r"\s*T\d+.*C[\d.]", line):
            p = default if tool is None else tool
            if tool is not None and said is not None and tool != said:
                problems.append(f"{name}: tool {line.split('C')[0].strip()} says {'plated' if tool else 'not plated'}, "
                                f"the file says {'plated' if said else 'not plated'}")
            if p is not None:
                out.append(";TYPE=PLATED" if p else ";TYPE=NON_PLATED")
            tool = None
        slot = re.fullmatch(r"\s*(X[-+\d.]+Y[-+\d.]+)G85(X[-+\d.]+Y[-+\d.]+)\s*", line)
        if slot:   # KiCad's slot, written as the same rout: gerbonara before 1.6 (Python 3.11) knows no G85
            out += [f"G00{slot[1]}", "M15", f"G01{slot[2]}", "M16", "G05"]
            continue
        out.append(line)
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        try:
            f = ExcellonFile.from_string("\n".join(out), filename=name)
        except Exception as e:  # noqa: BLE001
            raise Unreadable(f"not a drill file gerbonara can read: {e}") from e
    holes = []
    for o in f.objects:
        d = MM(o.tool.diameter, o.tool.unit)
        if isinstance(o, go.Flash):
            x, y = MM(o.x, o.unit), MM(o.y, o.unit)
            holes.append(Hole(x, y, d, d, 0.0, o.plated, span, _disc(x, y, d / 2), name))
            continue
        c = o.converted(MM)
        pts = [c.p1, c.p2] if isinstance(o, go.Line) else _arc_points(c.p1, c.p2, c.center, c.clockwise)
        (x1, y1), (x2, y2) = c.p1, c.p2
        holes.append(Hole((x1 + x2) / 2, (y1 + y2) / 2, d, d + LineString(pts).length,
                          math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180, o.plated, span, _stroke(pts, d), name))
    # holes lost one by one show when they are compared with the board's
    if not holes and re.search(r"^\s*(G85|G01)?X[-+\d.]+Y[-+\d.]+", text, re.M):
        raise Unreadable("it lists coordinates but gerbonara found no hole")
    return holes, problems, sorted({str(w.message) for w in seen})


# ---------------------------------------------------------------- the KiCad side

def _sexpr(text):
    stack, cur = [], []
    for m in re.finditer(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)', text):
        if m[2] == "(":
            stack.append(cur)
            cur = []
        elif m[2] == ")":
            done, cur = cur, stack.pop()
            cur.append(done)
        else:
            cur.append(re.sub(r"\\(.)", r"\1", m[1]) if m[1] is not None else m[3])
    return cur[0] if cur else []


def _kids(node, name):
    return [n for n in node if isinstance(n, list) and n and n[0] == name]


def _kid(node, name):
    k = _kids(node, name)
    return k[0] if k else None


@dataclass
class BoardPad:
    ref: str
    pin: str
    x: float           # Gerber coordinates (y up); of a pad with a hole, the hole
    y: float
    kind: str          # smd, thru_hole, np_thru_hole, connect
    layers: tuple
    fp: int
    cx: float          # the middle of its copper, which can lie beside the hole
    cy: float
    net: str

    def on(self, layer):
        return layer in self.layers or f"*.{layer[2:]}" in self.layers or \
            (layer.endswith(".Cu") and "F&B.Cu" in self.layers and layer in ("F.Cu", "B.Cu"))

    @property
    def name(self):
        return f"{self.ref or 'a part with no reference'}-{self.pin or '(no number)'}"


@dataclass
class Footprint:
    ref: str
    name: str
    side: str
    attrs: tuple
    ties: list         # groups of pad numbers joined on purpose
    copper: set        # copper layers it draws on besides its pads
    fields: dict
    x: float           # Gerber coordinates
    y: float
    rot: float         # degrees


class Board:
    """What the .kicad_pcb says that no export carries: layer names, which pads want paste, net ties."""

    def __init__(self, path: Path):
        root = _sexpr(path.read_text(encoding="utf-8"))
        if not root or root[0] != "kicad_pcb":
            raise Unreadable(f"{path.name} is not a KiCad board")
        rows = [r for r in _kid(root, "layers") if isinstance(r, list) and len(r) > 1]
        names = [r[1] for r in rows if r[1].endswith(".Cu")]
        inner = sorted((n for n in names if n.startswith("In")), key=lambda n: int(n[2:-3]))
        self.copper = ["F.Cu", *inner, "B.Cu"]
        self.called = {r[3]: r[1] for r in rows if len(r) > 3 and isinstance(r[3], str)}   # names the user gave layers
        aux = _kid(_kid(root, "setup") or [], "aux_axis_origin")
        self.aux = (float(aux[1]), -float(aux[2])) if aux else (0.0, 0.0)
        self.numbered = {n[1]: n[2] for n in _kids(root, "net") if len(n) > 2}   # older files give a via's net by number
        self.footprints, self.pads = [], []
        for i, f in enumerate(_kids(root, "footprint")):
            props = {p[1]: p[2] for p in _kids(f, "property") if len(p) > 2 and isinstance(p[2], str)}
            at = [float(v) for v in _kid(f, "at")[1:4] if re.match(r"^-?[\d.]+$", v)]
            fx, fy, rot = at[0], at[1], math.radians(at[2]) if len(at) > 2 else 0.0
            attrs = tuple(a for a in (_kid(f, "attr") or [])[1:] if isinstance(a, str))
            ties = [[p.strip() for p in g.split(",")] for g in (_kid(f, "net_tie_pad_groups") or [])[1:]]
            drawn = {(_kid(g, "layer") or ["", ""])[1] for g in f if isinstance(g, list) and g[0].startswith("fp_")}
            self.footprints.append(Footprint(props.get("Reference", ""), f[1], (_kid(f, "layer") or ["", ""])[1][:1],
                                             attrs, ties, drawn, props, fx, -fy, math.degrees(rot)))
            for p in _kids(f, "pad"):
                a = _kid(p, "at")
                px, py = float(a[1]), float(a[2])
                hx, hy = fx + px * math.cos(rot) + py * math.sin(rot), fy - px * math.sin(rot) + py * math.cos(rot)
                off = _kid(_kid(p, "drill") or [], "offset")   # turned by the pad's own angle, which holds the part's
                ox, oy = (float(off[1]), float(off[2])) if off else (0.0, 0.0)
                pa = math.radians(float(a[3])) if len(a) > 3 and re.match(r"^-?[\d.]+$", str(a[3])) else 0.0
                self.pads.append(BoardPad(props.get("Reference", ""), p[1],
                                          hx, -hy, p[2], tuple((_kid(p, "layers") or [])[1:]), i,
                                          hx + ox * math.cos(pa) + oy * math.sin(pa),
                                          -(hy - ox * math.sin(pa) + oy * math.cos(pa)), self._net(p)))
        self.vias = [(float(v[1]), -float(v[2]), self._net(n)) for n in _kids(root, "via") for v in (_kid(n, "at"),)]

    def _net(self, node):
        net = _kid(node, "net") or []
        return net[2] if len(net) > 2 else self.numbered.get(net[1], net[1]) if len(net) > 1 else ""


@dataclass
class NetPoint:
    net: str
    ref: str
    pin: str
    x: float
    y: float
    kind: str          # 317 through, 327 surface, 367 plain hole, 307/357.. blind
    access: int        # 0 both sides, else the copper layer
    drill: float       # mm, 0 for none
    plated: bool
    mask: int          # bit 0: top covered by solder mask, bit 1: bottom covered
    w: float = 0.0
    h: float = 0.0

    @property
    def name(self):
        return "via" if self.ref == "VIA" else f"{self.ref}-{self.pin or '(no number)'}"


def read_ipc356(text, shift):
    """KiCad's IPC-D-356 net list: one point per pad side and via, in 0.0001 inch from the drill origin."""
    if not re.search(r"^P\s+UNITS CUST 0", text, re.M):
        raise Unreadable("the IPC-D-356 file is not in the units KiCad writes")
    # a name over 14 letters is written as a short one, with 'P  NNAME<short> <name>' at the top
    alias = {m[1]: m[2].strip() for m in re.finditer(r"^P  NNAME(\w+)\s+(.*)$", text, re.M)}
    rx = re.compile(r"^(3\d7)(.{14}).{3}(.{6})[- ](.{4})[M ](?:D(\d{4})([PU])|.{6})\s*A(\d\d)"
                    r"X([+-]\d{6})Y([+-]\d{6})X(\d{4})Y(\d{4})(?:R\d{3})?\s*(?:S(\d))?")
    out, unit = [], 0.00254
    for line in text.splitlines():
        if not re.match(r"3\d7", line):
            continue
        m = rx.match(line)
        if not m:
            raise Unreadable(f"an IPC-D-356 line this checker can't read: {line!r}")
        net = m[2].strip()
        out.append(NetPoint(alias.get(net, net), m[3].strip(), m[4].strip(), int(m[8]) * unit + shift[0],
                            int(m[9]) * unit + shift[1], m[1], int(m[7]), int(m[5] or 0) * unit, m[6] != "U",
                            int(m[12] or 0), int(m[10]) * unit, int(m[11]) * unit))
    if not out:
        raise Unreadable("the IPC-D-356 file lists no pads")
    return out


class Spots:
    """Things looked up by place and name; the IPC-D-356 file rounds places to 0.0025 mm."""

    def __init__(self):
        self.grid = defaultdict(list)

    def add(self, x, y, name, what):
        self.grid[round(x), round(y)].append((x, y, name, what))

    def get(self, x, y, name, reach=0.006):
        near = [(math.dist((x, y), (q[0], q[1])), q[3]) for i in (-1, 0, 1) for j in (-1, 0, 1)
                for q in self.grid[round(x) + i, round(y) + j] if q[2] == name]
        d, what = min(near, key=lambda t: t[0], default=(99, None))
        return what if d <= reach else None


def _x2(s):
    return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m[1], 16)), s)


@dataclass
class Part:
    ref: str
    value: str
    footprint: str
    fields: dict
    dnp: bool
    no_bom: bool
    no_board: bool
    no_pos: bool


class Reference:
    """KiCad's own exports of a copy of the project. Each is made when first needed; one that fails raises
    with kicad-cli's words, and the check that needed it says 'not checked'."""

    def __init__(self, project: Path, cli: str, variant=None):
        self.pcb_path, self.sch_path = self._find(project)
        self.cli, self.variant = cli, variant
        self.tmp = Path(tempfile.mkdtemp(prefix="check_package_"))
        self.dir = self.tmp / "p"
        self.seconds, self._memo = 0.0, {}
        self._copy(self.pcb_path.parent)
        self.pcb = self.dir / self.pcb_path.name
        self.sch = self.dir / self.sch_path.name if self.sch_path else None
        self.board = Board(self.pcb)

    @staticmethod
    def _find(p: Path):
        if p.is_dir():
            found = sorted(p.glob("*.kicad_pcb"))
            pros = {q.stem for q in p.glob("*.kicad_pro")}
            if len(found) > 1:
                found = [q for q in found if q.stem in pros] or found
            if len(found) != 1:
                raise Unreadable(f"{p} holds {len(found)} boards; name the .kicad_pcb")
            p = found[0]
        pcb = p.with_suffix(".kicad_pcb")
        if not pcb.is_file():
            raise Unreadable(f"no board at {pcb}")
        sch = p.with_suffix(".kicad_sch")
        return pcb, sch if sch.is_file() else None

    def _copy(self, src: Path):
        for root, dirs, files in os.walk(src):
            rel = Path(root).relative_to(src)
            dirs[:] = [d for d in dirs if not d.startswith(".") and not d.endswith("-backups")]
            if len(rel.parts) > 6:
                dirs[:] = []
            for f in files:
                if re.search(r"\.kicad_(pcb|sch|pro|dru|sym|mod|wks)$|^(fp|sym)-lib-table$", f):
                    (self.dir / rel).mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(Path(root) / f, self.dir / rel / f)

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, *args, variant=False):
        t = time.monotonic()
        cmd = [self.cli, *map(str, args)]
        if variant and self.variant:
            cmd[-1:-1] = ["--variant", self.variant]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, cwd=self.dir, errors="replace")
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Unreadable(f"kicad-cli {' '.join(args[:3])} did not run: {e}") from e
        finally:
            self.seconds += time.monotonic() - t
        if r.returncode:
            raise Unreadable(f"kicad-cli {' '.join(map(str, args[:3]))} failed: {(r.stderr or r.stdout).strip()[-300:]}")

    def _once(self, key, make):
        if key not in self._memo:
            try:
                self._memo[key] = make()
            except Unreadable as e:
                self._memo[key] = e
        if isinstance(self._memo[key], Unreadable):
            raise self._memo[key]
        return self._memo[key]

    def gerbers(self, kind="fresh"):
        """{layer key: (file name, bytes)}. 'fresh' refills the copper areas, 'saved' plots them as saved,
        'cut' also trims the silkscreen to the solder mask."""
        def make():
            out = self.tmp / kind
            out.mkdir()
            opts = {"fresh": ["--check-zones"], "saved": [], "cut": ["--check-zones", "--subtract-soldermask"]}[kind]
            wanted = [*self.board.copper, "F.Mask", "B.Mask", "F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "Edge.Cuts"]
            self._run("pcb", "export", "gerbers", *opts, "-l", ",".join(wanted), "-o", f"{out}/", self.pcb, variant=True)
            got = {}
            for f in sorted(out.iterdir()):
                if f.suffix == ".gbrjob":
                    continue
                data = f.read_bytes()
                got[key_of_function(file_function(data.decode("utf-8", "replace")))] = (f.name, data)
            return got
        return self._once(("gerbers", kind), make)

    def layer(self, key, kind="fresh") -> Layer:
        def make():
            files = self.gerbers(kind)
            if key not in files:
                raise Unreadable(f"KiCad's export has no {label(key)}")
            return read_gerber(*files[key])
        return self._once(("layer", kind, key), make)

    def tree(self, i):
        """The board's copper pieces on layer i, for looking up places."""
        return self._once(("tree", i), lambda: shapely.STRtree(pieces(self.layer(("Cu", i)).shape)))

    @property
    def holes(self):
        def make():
            out = self.tmp / "drill"
            out.mkdir()
            self._run("pcb", "export", "drill", "--excellon-separate-th", "-o", f"{out}/", self.pcb)
            holes = []
            for f in sorted(out.glob("*.drl")):
                holes += read_drill(f.name, f.read_bytes(), len(self.board.copper))[0]
            return holes
        return self._once("holes", make)

    @property
    def points(self):
        def make():
            f = self.tmp / "nets.d356"
            self._run("pcb", "export", "ipcd356", "-o", f, self.pcb)
            pts = read_ipc356(f.read_text(encoding="utf-8", errors="replace"), self.board.aux)
            # the format cuts names short (6 letters of the reference, 4 of the pin): take them from the board
            spots = Spots()
            for p in self.board.pads:
                spots.add(p.x, p.y, (p.ref[:6].strip().upper(), p.pin[:4].strip().upper()), p)
            for x, y, net in self.board.vias:
                spots.add(x, y, "VIA", net)
            full = {}
            for i, q in enumerate(pts):
                if q.ref == "VIA":
                    full[i] = spots.get(q.x, q.y, "VIA")
                    continue
                pad = spots.get(q.x, q.y, (q.ref.upper(), q.pin.upper()))
                if pad:
                    q.ref, q.pin, full[i] = pad.ref, pad.pin, pad.net
            self._full_names(pts, full)
            return pts
        return self._once("points", make)

    def _full_names(self, pts, full):
        """IPC-D-356 writes net names in capitals, so two nets may share a name there. The board file has the full
        name of every pad and via, found by place (full: {number of the point: name}). One it does not have takes the
        full name its capitals stand for; when they stand for two nets the point is left out, and that is said."""
        means = defaultdict(set)
        for i, q in enumerate(pts):
            if q.net != "N/C" and full.get(i):
                means[q.net].add(full[i])
        self.unclear = set()
        for i, q in enumerate(pts):
            if q.net == "N/C":
                continue
            names = {full[i]} if full.get(i) else means.get(q.net, set())
            if len(names) == 1:
                q.net = next(iter(names))
            elif names:
                self.unclear.add(q.net)

    @property
    def stats(self):
        def make():
            f = self.tmp / "stats.json"
            self._run("pcb", "export", "stats", "--format", "json", "-o", f, self.pcb)
            return json.loads(f.read_text(encoding="utf-8"))
        return self._once("stats", make)

    @property
    def positions(self):
        def make():
            f = self.tmp / "pos.csv"
            self._run("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both", "--exclude-dnp",
                      "-o", f, self.pcb, variant=True)
            return {r["Ref"]: r for r in csv.DictReader(io.StringIO(f.read_text(encoding="utf-8"))) if r["Ref"]}
        return self._once("positions", make)

    @property
    def schematic(self):
        """(parts by reference, {(reference, pin): net})"""
        def make():
            if not self.sch:
                raise Unreadable(f"the project has no {self.pcb_path.stem}.kicad_sch")
            f = self.tmp / "net.xml"
            self._run("sch", "export", "netlist", "--format", "kicadxml", "-o", f, self.sch, variant=True)
            root = ET.fromstring(f.read_text(encoding="utf-8"))
            parts, nets = {}, {}
            for c in root.iter("comp"):
                flags = {p.get("name", "").lower() for p in c.findall("property")}
                parts[c.get("ref")] = Part(
                    c.get("ref"), (c.findtext("value") or "").strip(), (c.findtext("footprint") or "").strip(),
                    {x.get("name"): (x.text or "").strip() for x in c.iter("field")},
                    "dnp" in flags, "exclude_from_bom" in flags, "exclude_from_board" in flags,
                    "exclude_from_pos_files" in flags)
            for n in root.iter("net"):
                for x in n.findall("node"):
                    nets[x.get("ref"), x.get("pin")] = n.get("name")
            if not parts:
                raise Unreadable("the schematic has no parts")
            return parts, nets
        return self._once("schematic", make)

    def pad_shapes(self, side):
        """The copper pads KiCad draws on the top ('F') or bottom ('B'), with their names and nets."""
        def make():
            key = ("Cu", 1 if side == "F" else len(self.board.copper))
            out = []
            for x, y, s, a in self.layer(key).flashes:
                if ".P" in a:
                    p, n = [_x2(v) for v in a[".P"]], _x2(",".join(a.get(".N", ("",))))
                    out.append((p[0], p[1] if len(p) > 1 else "", "" if n == "N/C" else n, x, y, s))
            return out
        return self._once(("pads", side), make)


# ---------------------------------------------------------------- the package

def key_of_function(ff):
    """X2 FileFunction -> layer key."""
    if not ff:
        return None
    if ff[0] == "Copper" and len(ff) > 1:
        return ("Cu", int(ff[1][1:]))
    kind = {"Soldermask": "Mask", "SolderPaste": "Paste", "Paste": "Paste", "Legend": "SilkS"}.get(ff[0])
    if kind and len(ff) > 1:
        return ("F." if ff[1] == "Top" else "B.") + kind
    return "Edge.Cuts" if ff[0] == "Profile" else ("other", ",".join(ff))


def key_of_name(name, copper):
    """The layer a file name's Protel ending stands for, the convention fabs go by; None if it has none."""
    ext = Path(name).suffix.lower().lstrip(".")
    n = len(copper)
    fixed = {"gtl": ("Cu", 1), "gbl": ("Cu", n), "gts": "F.Mask", "gbs": "B.Mask", "gto": "F.SilkS",
             "gbo": "B.SilkS", "gtp": "F.Paste", "gbp": "B.Paste", "gm1": "Edge.Cuts", "gko": "Edge.Cuts",
             "gml": "Edge.Cuts"}
    if ext in fixed:
        return fixed[ext]
    m = re.fullmatch(r"g(\d+)", ext)
    if m:
        return ("Cu", int(m[1]) + 1)
    m = re.fullmatch(r"g(\d+)l", ext)
    return ("Cu", int(m[1])) if m else None


def label(key):
    if isinstance(key, tuple):
        return f"copper layer {key[1]}" if key[0] == "Cu" else f"layer ({key[1]})"
    side, _, kind = key.partition(".")
    if key == "Edge.Cuts":
        return "board outline"
    return f"{SIDES[side]} " + {"Mask": "solder mask", "Paste": "solder paste", "SilkS": "silkscreen"}[kind]


GERBER_EXT = re.compile(r"\.(g[tb][lsopa]|gbr|ger|gm\d*|gko|gml|g\d+l?|pho|art)$", re.I)
DRILL_EXT = re.compile(r"\.(drl|xln|exc|nc|drd)$", re.I)


class Package:
    """The files as the fab gets them: from the zip when there is one, else from the folder."""

    def __init__(self, path: Path, bom=None, positions=None):
        self.path = path
        if path.is_dir():
            here = [path] + [d for d in sorted(path.iterdir()) if d.is_dir()]
            zips = [z for z in sorted(path.glob("*.zip"))]
            zips = [z for z in zips if any(GERBER_EXT.search(n) for n in self._names(z))]
            if len(zips) > 1:
                raise Unreadable(f"{path} holds {len(zips)} zips with Gerbers ({some(z.name for z in zips)}): name one")
            self.zip = zips[0] if zips else None
        elif zipfile.is_zipfile(path):
            self.zip = path
            here = [path.parent] + [d for d in sorted(path.parent.iterdir()) if d.is_dir()]
        else:
            raise Unreadable(f"{path} is neither a folder nor a zip")
        self.folder = {}
        for d in here:
            got = {f.name: f.read_bytes() for f in sorted(d.iterdir())
                   if f.is_file() and (GERBER_EXT.search(f.name) or DRILL_EXT.search(f.name) or f.suffix == ".gbrjob")}
            if got:
                self.folder, self.folder_path = got, d
                break
        self.problems = []
        self.files = self._unzip(self.zip) if self.zip else dict(self.folder)
        tables = [(n, self.files.pop(n)) for n in list(self.files) if n.lower().endswith(".csv")]
        base = self.zip.parent if self.zip else path
        tables += [(f.name, f.read_bytes()) for f in sorted(base.glob("*.csv"))]
        self.bom, self.positions = None, []
        self.odd_tables = [f.name for f in base.iterdir() if f.suffix.lower() in (".xls", ".xlsx", ".ods")]
        if bom:
            self.bom = (Path(bom).name, table(Path(bom).read_bytes()))
        given = [positions] if isinstance(positions, (str, Path)) else list(positions or ())
        for f in given:
            self._add_positions(Path(f).name, table(Path(f).read_bytes()))
        for name, data in tables:
            rows = table(data)
            cols = columns(rows)
            if {"ref", "x", "y"} <= cols.keys():
                if not given:
                    self._add_positions(name, rows)
            elif "ref" in cols and not bom:
                if self.bom is None:
                    self.bom = (name, rows)
                elif self.bom[1] != rows:
                    self.problems.append(f"two different parts lists: {self.bom[0]} and {name}")

    def _add_positions(self, name, rows):
        """Several files are one list when each covers another side of the board, as KiCad writes them on request."""
        for old, had in self.positions:
            if had == rows:
                return
            both = self._sides(had) & self._sides(rows)
            if both:
                self.problems.append(f"two different position files for the {' and '.join(sorted(both))}: {old} and {name}")
                return
        self.positions.append((name, rows))

    @staticmethod
    def _sides(rows):
        """The sides a position file covers; a file that does not say may cover both."""
        i = columns(rows).get("side", (None,))[0]
        if i is None:
            return {"top", "bottom"}
        return {side_of(r[i]) if i < len(r) else "" for r in rows[1:]}

    @staticmethod
    def _names(z):
        try:
            with zipfile.ZipFile(z) as f:
                return f.namelist()
        except zipfile.BadZipFile as e:
            raise Unreadable(f"{z.name} is not a readable zip: {e}") from e

    def _unzip(self, z):
        out = {}
        with zipfile.ZipFile(z) as f:
            if sum(i.file_size for i in f.infolist()) > MAX_UNZIPPED:
                raise Unreadable(f"{z.name} unpacks to more than 1 GB")
            for i in f.infolist():
                if i.is_dir() or "__MACOSX" in i.filename:
                    continue
                name = i.filename.rsplit("/", 1)[-1]
                if name in out:
                    self.problems.append(f"the zip holds {name} twice")
                try:
                    out[name] = f.read(i)
                except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as e:
                    raise Unreadable(f"{name} in {z.name} can't be unpacked: {e}") from e
        return out


COLUMNS = {
    "ref": r"designators?|references?|refs?|ref ?des|reference designators?|part references?",
    "value": r"comments?|values?|val",
    "footprint": r"footprints?|packages?",
    "part": r"(lcsc|jlcpcb|jlc)( part)?( ?#| ?no\.?| number)?|mpn|manufacturer part (number|no\.?|#)|part ?(number|no\.?|#)"
            r"|order (number|code)|mfr\.? ?(part )?(number|no\.?|#)|supplier part( number| #)?",
    "qty": r"qty|quantity|quantities", "dnp": r"dnp|do not populate|do not place",
    "x": r"(mid|pos|center|centre)[ -]?x( \(?mm\)?)?|x", "y": r"(mid|pos|center|centre)[ -]?y( \(?mm\)?)?|y",
    "side": r"layer|side|board side", "rot": r"rotation|rot|angle",
}


def table(data: bytes):
    text = data.decode("utf-8-sig", "replace")
    head = text.split("\n", 1)[0]
    sep = max(",;\t", key=head.count)
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=sep) if any(c.strip() for c in r)]


def _plain(name):
    return re.sub(r"\s+", " ", name.strip().lower().replace("_", " "))


def all_columns(rows):
    """{kind: [(column number, header)]}: every column of each kind, since a second one can say something else."""
    out = defaultdict(list)
    for i, h in enumerate(rows[0] if rows else ()):
        for kind, rx in COLUMNS.items():
            if re.fullmatch(rx, _plain(h)):
                out[kind].append((i, h))
                break
    return out


def columns(rows):
    """{kind: (column number, header)}: the first column of each kind."""
    return {k: v[0] for k, v in all_columns(rows).items()}


def order_kind(name):
    """Whose number a column or field of this name holds: 'fab' (LCSC, JLC), 'maker', 'other', or None for no number."""
    n = _plain(name)
    if not re.fullmatch(COLUMNS["part"], n):
        return None
    return "fab" if re.match(r"lcsc|jlc", n) else "maker" if re.match(r"mpn|manufacturer|mfr", n) else "other"


# a header that may hold order numbers in words this checker does not know
MAYBE_NUMBER = re.compile(r"\b(p/?n|sku|part|order|stock|mpn|mfr|mfg|lcsc|jlc\w*|mouser|digi-?key|farnell|newark|arrow|tme|rs)\b")


def side_of(cell):
    return {"t": "top", "f": "top", "b": "bottom"}.get(cell.strip().lower()[:1], cell.strip())


# ---------------------------------------------------------------- joined copper

class Joined:
    """Union-find."""

    def __init__(self):
        self.up = {}

    def find(self, a):
        self.up.setdefault(a, a)
        while self.up[a] != a:
            self.up[a] = self.up[self.up[a]]
            a = self.up[a]
        return a

    def join(self, a, b):
        self.up[self.find(a)] = self.find(b)


class Copper:
    """The copper as made: each layer cut by every hole, its pieces joined by the walls of plated holes."""

    def __init__(self, layers: dict, holes, ties=(), shrink=0.0):
        self.layers, self.holes = layers, holes
        self.n = max(layers)
        cut = unary_union([h.shape for h in holes]) if holes else Polygon()
        self.pieces, self.trees = {}, {}
        self.uf = Joined()
        for i, shape in layers.items():
            for layer, area in ties:
                if layer == i:
                    shape = shape.difference(area)
            s = shape.difference(cut)
            self.pieces[i] = pieces(s.buffer(-shrink) if shrink else s)
            self.trees[i] = shapely.STRtree(self.pieces[i])
        reach = shrink + TOUCH
        self.plated = [k for k, h in enumerate(holes) if h.plated]
        self.hole_tree = shapely.STRtree([holes[k].shape for k in self.plated])
        for k in self.plated:
            h, wall = holes[k], holes[k].shape.buffer(reach)
            for i in range(h.span[0], h.span[1] + 1):
                if i in self.trees:
                    for j in self.trees[i].query(wall, predicate="intersects"):
                        self.uf.join(("hole", k), (i, int(j)))
        # holes that run into each other share a wall
        for a, k in enumerate(self.plated):
            for b in self.hole_tree.query(holes[k].shape, predicate="intersects"):
                if b != a and self._spans_meet(holes[k], holes[self.plated[b]]):
                    self.uf.join(("hole", k), ("hole", self.plated[b]))
        self.shrink = shrink

    @staticmethod
    def _spans_meet(a, b):
        return a.span[0] <= b.span[1] and b.span[0] <= a.span[1]

    def at(self, p: NetPoint, pad=None):
        """The joined piece a net point sits on, or None."""
        layer = 1 if p.access == 0 else min(p.access, self.n)
        dot = Point(p.x, p.y).buffer(0.01)
        if p.drill or p.access == 0:
            hits = [self.plated[b] for b in self.hole_tree.query(dot, predicate="intersects")]
            hits = [k for k in hits if p.access == 0 or self.holes[k].span[0] <= layer <= self.holes[k].span[1]] or hits
            if hits:
                return self.uf.find(("hole", hits[0]))
        layers = [layer] if p.access else [1, self.n]
        for i in layers:
            if i not in self.trees:
                continue
            for what in (dot, pad):
                if what is None:
                    continue
                got = self.trees[i].query(what.buffer(self.shrink) if self.shrink else what, predicate="intersects")
                if len(got):
                    best = max(got, key=lambda j: self.pieces[i][int(j)].intersection(what).area)
                    return self.uf.find((i, int(best)))
            # a via in the pad's middle takes the copper under the point
            hits = [self.plated[b] for b in self.hole_tree.query(dot, predicate="intersects")]
            if hits:
                return self.uf.find(("hole", hits[0]))
        return None

    def group(self, root):
        return [(i, g) for i, ps in self.pieces.items() for j, g in enumerate(ps) if self.uf.find((i, j)) == root]


def net_of(p: NetPoint):
    """A pad with no net counts as a net of its own, per part."""
    return p.net if p.net and p.net != "N/C" else f"no net ({p.ref})"


def survey(copper: Copper, points, pads, unclear=()):
    """Where each net's points are: ({net: {piece: [points]}}, [points with no copper])."""
    nets, bare = defaultdict(lambda: defaultdict(list)), []
    for p in points:
        if p.kind[1] == "6" or (p.drill and not p.plated) or p.net in unclear:   # a plain hole carries no net
            continue
        root = copper.at(p, pads.get(p.x, p.y, (p.ref, p.pin, "F" if p.access < 2 else "B")))
        (bare.append(p) if root is None else nets[net_of(p)][root].append(p))
    return nets, bare


# ---------------------------------------------------------------- the checks

class Checker:
    def __init__(self, package: Package, ref: Reference, fab="jlcpcb", turns=None, bottom=None):
        self.pkg, self.ref, self.fab, self.turns, self.bottom = package, ref, fab, turns, bottom
        self.n = len(ref.board.copper)
        self.checks = []
        self.layers, self.unread, self.holes, self.drill_problems = {}, {}, None, []
        self.names = {}
        self.timing, self.seen_turns = {}, {}

    def run(self):
        for cid, title, fn in (
                ("files", "Files", self.files),
                ("nets", "Copper joins the right pads and no others", self.nets),
                ("schematic", "Board nets and parts are the schematic's", self.board_nets),
                ("holes", "Holes", self.check_holes),
                ("outline", "Board outline", self.outline),
                ("mask", "Solder mask opens every pad that needs it", self.mask),
                ("paste", "Solder paste on every pad that needs it", self.paste),
                ("bridges", "No mask opening bares two nets", self.bridges),
                ("fresh", "Same as a fresh export from the board", self.fresh),
                ("bom", "Parts list", self.bom),
                ("positions", "Part positions", self.positions),
                ("turns", "Part turns changed by the package", self.part_turns)):
            c = Check(cid, title)
            t = time.monotonic()
            try:
                fn(c)
            except Unreadable as e:
                c.skip(str(e))
            except Exception as e:  # noqa: BLE001  (a fault in the checker must never read as a pass)
                c.skip(f"the checker itself failed here: {type(e).__name__}: {e}")
                if os.environ.get("CHECK_PACKAGE_DEBUG"):
                    raise
            self.timing[cid] = time.monotonic() - t
            self.checks.append(c)
        return self.checks

    # -- reading

    def need(self, *keys):
        for k in keys:
            if k in self.unread:
                raise Unreadable(f"{label(k)} ({self.names[k]}) can't be read: {self.unread[k]}")
            if k not in self.layers:
                raise Unreadable(f"the package has no {label(k)}")
        return [self.layers[k] for k in keys]

    def need_holes(self):
        if self.holes is None:
            raise Unreadable("the drill files can't be read")
        return self.holes

    def near(self, x, y, layer=None):
        """'near U1-5' for a place, from the net list; a via by its net."""
        try:
            pts = [p for p in self.ref.points if layer is None or p.access in (0, layer)]
        except Unreadable:
            pts = []
        via = next((p for p in pts if p.ref == "VIA" and math.dist((p.x, p.y), (x, y)) < 0.02), None)
        if via:
            return f"{xy(x, y)}, a via of net {via.net}"
        pts = [p for p in pts if p.ref != "VIA"]
        if not pts:
            return xy(x, y)
        p = min(pts, key=lambda q: math.dist((q.x, q.y), (x, y)))
        return f"{xy(x, y)}, near {p.name}"

    # -- 1

    def files(self, c):
        pkg, board = self.pkg, self.ref.board
        for p in pkg.problems:
            c.fail(p)
        if pkg.zip and pkg.folder:
            a, b, ends = pkg.files, pkg.folder, []
            for n in sorted(a.keys() ^ b.keys()):
                c.fail(f"{n} is only in the {'zip' if n in a else 'folder'}")
            for n in sorted(a.keys() & b.keys()):
                if a[n] != b[n]:
                    if a[n].replace(b"\r\n", b"\n") == b[n].replace(b"\r\n", b"\n"):
                        ends.append(n)
                    else:
                        c.fail(f"{n} differs between the zip and the folder")
            if ends:
                c.notes.append(f"{len(ends)} files differ between zip and folder in their line ends only")
        else:
            c.notes.append("zip and folder not compared: only the " + ("zip" if pkg.zip else "folder") + " is there")
        drills = [n for n in pkg.files if DRILL_EXT.search(n)]
        taken = defaultdict(list)
        for n, data in sorted(pkg.files.items()):
            if DRILL_EXT.search(n) or n.lower().endswith(".gbrjob"):
                if not data.strip():
                    c.fail(f"{n} is empty")
                continue
            if not GERBER_EXT.search(n):
                c.notes.append(f"{n} is not a Gerber or drill file")
                continue
            head = data.decode("utf-8", "replace")
            inside, named = key_of_function(file_function(head)), key_of_name(n, board.copper)
            stem = self._layer_in_name(n)
            keys = [k for k in (inside, named, stem) if k is not None]
            if inside and named and inside != named or named and stem and named != stem or inside and stem and inside != stem:
                c.fail(f"{n}: the name says {label(named or stem)}" + (f" and {label(stem)}" if stem and named and named != stem else "")
                       + (f", inside it says {label(inside)}" if inside else ""))
            if not keys:
                if self.fab == "generic":
                    c.notes.append(f"{n}: neither its name nor its content says which layer it is")
                else:
                    c.fail(f"{n}: neither its name nor its content says which layer it is")
                continue
            if named is None and self.fab == "jlcpcb" and not isinstance(keys[0], tuple):
                c.fail(f"{n}: the fab goes by Protel endings (.gtl, .gbs, ...); this one says nothing to it")
            elif named is None and self.fab == "jlcpcb" and keys[0][0] == "Cu":
                c.fail(f"{n}: the fab goes by Protel endings (.gtl, .g1, .gbl, ...); this one says nothing to it")
            taken[keys[0]].append(n)
        for key, names in taken.items():
            if isinstance(key, tuple) and key[0] == "other":
                c.notes.append(f"{some(names)}: not a layer the fab makes")
                continue
            if len(names) > 1:
                c.fail(f"{len(names)} files for the {label(key)}: {some(names)}")
            if isinstance(key, tuple) and not 1 <= key[1] <= self.n:
                c.fail(f"{names[0]} is {label(key)}, but the board has {self.n}")
                continue
            self.names[key] = names[0]
            try:
                self.layers[key] = read_gerber(names[0], pkg.files[names[0]])
                for m in self.layers[key].notes:
                    c.notes.append(m)
            except Unreadable as e:
                self.unread[key] = str(e)
                c.fail(f"{names[0]}: {e}")
        try:
            fresh = self.ref.gerbers()
        except Unreadable as e:
            fresh = {}
            c.skip(f"which layers may be empty: {e}")
        for key in [("Cu", i + 1) for i in range(self.n)] + ["F.Mask", "B.Mask", "Edge.Cuts", "F.SilkS", "B.SilkS",
                                                             "F.Paste", "B.Paste"]:
            blank = fresh and self.ref.layer(key).empty
            if key not in self.names:
                if blank and str(key)[2:] in ("SilkS", "Paste"):
                    c.notes.append(f"no {label(key)}; the board has nothing on it")
                else:
                    c.fail(f"missing: {label(key)}" + (f" ({board.copper[key[1] - 1]})" if key[0] == "Cu" else ""))
            elif key in self.layers and self.layers[key].empty and not blank and fresh:
                c.fail(f"{self.names[key]}: the {label(key)} is empty, but the board has something on it")
        # drill files
        holes, ok = [], True
        for n in drills:
            try:
                h, bad, msgs = read_drill(n, pkg.files[n], self.n)
            except Unreadable as e:
                ok = False
                c.fail(f"{n}: {e}")
                continue
            holes += h
            self.drill_problems += bad
            c.notes += [m for m in msgs if '"G90"' not in m]   # KiCad always writes G90 there
        self.holes = holes if ok and drills else None
        want = {h.plated for h in self.ref.holes}
        if want and not drills:
            c.fail("missing: drill file (the board has holes)")
        elif drills and ok:
            for plated in (True, False):
                if plated in want and not any(h.plated is plated for h in holes) and \
                        not any(h.plated is None for h in holes):
                    c.fail(f"missing: drill file for the {'plated' if plated else 'plain (NPTH)'} holes")
        if not c.problems:
            c.notes.insert(0, f"{len(self.layers)} Gerber layers and {len(drills)} drill files for a {self.n}-layer board")

    def _layer_in_name(self, name):
        """The KiCad layer named in a file name (board-In1_Cu.g1), if any."""
        stem = Path(name).stem
        table = {n.replace(".", "_"): ("Cu", i + 1) for i, n in enumerate(self.ref.board.copper)}
        table |= {"F_Mask": "F.Mask", "B_Mask": "B.Mask", "F_Paste": "F.Paste", "B_Paste": "B.Paste",
                  "F_Silkscreen": "F.SilkS", "B_Silkscreen": "B.SilkS", "F_SilkS": "F.SilkS", "B_SilkS": "B.SilkS",
                  "Edge_Cuts": "Edge.Cuts"}
        own = {given.replace(".", "_").replace(" ", "_"): table.get(real.replace(".", "_"))
               for given, real in self.ref.board.called.items()}
        table |= {k: v for k, v in own.items() if v}
        for n, k in table.items():
            if stem == n or stem.endswith("-" + n):
                return k
        return None

    # -- 2

    def _ties(self):
        """Copper drawn on purpose between two nets (net ties): the area between the tied pads, per layer."""
        out, names = [], []
        for i, f in enumerate(self.ref.board.footprints):
            for grp in f.ties:
                for side, layer in (("F", 1), ("B", self.n)):
                    if f"{side}.Cu" not in f.copper:
                        continue
                    by_pin = defaultdict(list)
                    for p in self.ref.board.pads:
                        if p.fp == i and p.pin in grp:
                            s = self._pad_index().get(p.x, p.y, (p.ref, p.pin, side))
                            if s is not None:
                                by_pin[p.pin].append(s)
                    if len(by_pin) > 1:
                        whole = unary_union([s for g in by_pin.values() for s in g]).convex_hull
                        keep = unary_union([unary_union(g).convex_hull for g in by_pin.values()])
                        out.append((layer, whole.difference(keep).buffer(0.001)))
                        names.append(f.ref)
        return out, sorted(set(names))

    def _pad_index(self):
        if not hasattr(self, "_pidx"):
            # the net list and the board place a pad by its hole, a Gerber by the middle of its copper
            self._pidx, at = Spots(), Spots()
            for p in self.ref.board.pads:
                at.add(p.cx, p.cy, (p.ref, p.pin), p)
            for side in "FB":
                for r, pin, _, x, y, s in self.ref.pad_shapes(side):
                    p = at.get(x, y, (r, pin))
                    self._pidx.add(p.x if p else x, p.y if p else y, (r, pin, side), s)
        return self._pidx

    def nets(self, c):
        layers = self.need(*[("Cu", i + 1) for i in range(self.n)])
        holes = self.need_holes()
        if any(h.plated is None for h in holes):
            raise Unreadable("the drill files don't say which holes are plated, so what joins the layers is unknown")
        points, ties = self.ref.points, self._ties()
        shapes = {i + 1: la.shape for i, la in enumerate(layers)}
        self.copper = Copper(shapes, holes, ties[0])
        found, bare = survey(self.copper, points, self._pad_index(), self.ref.unclear)
        self.found = found
        faults, strays = self._judge(c, self.copper, found, bare), self.strays
        if strays:
            try:
                shapes_b = {i + 1: self.ref.layer(("Cu", i + 1)).shape for i in range(self.n)}
                cu = Copper(shapes_b, self.ref.holes, ties[0])
                self._judge(Check("x", "x"), cu, *survey(cu, points, self._pad_index(), self.ref.unclear))
                c.fail_many([s for s in strays if s not in self.strays])
                strays = [s for s in strays if s in self.strays]
            except Unreadable as e:
                c.skip(f"pads with no net: {e}")
            c.notes += [f"{s}, on the board too" for s in strays[:3]]
        if self.ref.unclear:
            c.skip(f"pads or vias of nets whose names differ only in capitals: {some(self.ref.unclear)}")
        if not faults and not c.problems:
            thin = Copper(shapes, holes, ties[0], shrink=NECK)
            f2, b2 = survey(thin, points, self._pad_index(), self.ref.unclear)
            for net, groups in f2.items():
                if len(groups) > 1 and not net.startswith("no net ("):
                    lone = min(groups.values(), key=len)
                    c.fail(f"net {net}: {some(places(lone))} "
                           f"{'hangs' if len(lone) == 1 else 'hang'} on by copper thinner than {2 * NECK:.2f} mm")
        if faults or c.problems:
            self._same_on_board(c, points, ties)
        real = [n for n in found if not n.startswith("no net (")]
        c.notes.append(f"{len(points)} pads and vias, {len(real)} nets, {len(holes)} holes")
        if ties[1]:
            c.notes.append(f"joined on purpose by net ties: {some(ties[1])}")
        loose = sum(1 for i, ps in self.copper.pieces.items() for j in range(len(ps))
                    if self.copper.uf.find((i, j)) not in {r for g in found.values() for r in g})
        if loose:
            c.notes.append(f"{loose} pieces of copper belong to no pad or via (text, logos, islands)")

    def _judge(self, c, copper, found, bare):
        opens, shorts, self.strays = [], [], []
        for p in bare[:]:
            opens.append(f"no copper at {p.name} {xy(p.x, p.y)} (net {net_of(p)})")
        for net, groups in sorted(found.items()):
            if len(groups) > 1 and not net.startswith("no net ("):
                ranked = sorted(groups.items(), key=lambda kv: -len(kv[1]))
                for root, pts in ranked[1:]:
                    names = places(pts)
                    opens.append(f"net {net} is open: {some(names)} {'is' if len(names) == 1 else 'are'} cut off from "
                                 f"its other {sum(len(g) for _, g in ranked) - len(pts)} points"
                                 + self._gap(copper, root, ranked[0][0]))
        owners = defaultdict(dict)
        for net, groups in found.items():
            for root, pts in groups.items():
                owners[root][net] = pts
        for root, nets in owners.items():
            named = [n for n in nets if not n.startswith("no net (")]
            if len(nets) < 2 or not named:   # pads without a net, joined to each other, carry nothing
                continue
            if len(named) == 1:   # a pad with no net on a net's copper: only a fault if the board has it otherwise
                self.strays += [f"{p.name}, which has no net, touches net {named[0]}" for n, g in nets.items()
                                if n != named[0] for p in g]
                continue
            shorts.append(f"nets {' and '.join(sorted(nets)[:4])}{' and more' if len(nets) > 4 else ''} are shorted"
                          + self._where_short(copper, root, nets))
        c.fail_many(shorts, "more shorts")
        c.fail_many(opens, "more opens")
        return len(shorts) + len(opens)

    def _gap(self, copper, a, b):
        ga, gb = copper.group(a), copper.group(b)
        best = None
        for i, s in ga:
            for j, t in gb:
                if i == j:
                    d = s.distance(t)
                    if best is None or d < best[0]:
                        best = (d, i, s, t)
        if not best:
            return ""
        p, q = nearest_points(best[2], best[3])
        return f"; the gap is {best[0]:.2f} mm wide at {xy((p.x + q.x) / 2, (p.y + q.y) / 2)} on copper layer {best[1]}"

    def _where_short(self, copper, root, nets):
        """The place: copper the board does not have that touches two of the board's separate pieces."""
        try:
            for i, g in copper.group(root):
                tree = self.ref.tree(i)
                near = [tree.geometries[j] for j in tree.query(g, predicate="intersects")]
                for extra in sorted(pieces(g.difference(unary_union(near).buffer(0.002))), key=lambda e: -e.area):
                    if len(tree.query(extra.buffer(0.004), predicate="intersects")) > 1:
                        m = extra.representative_point()
                        return f" at {self.near(m.x, m.y, i)}, on copper layer {i}"
        except Unreadable:
            pass
        names = list(nets)
        a, b = min(((p, q) for p in nets[names[0]] for q in nets[names[1]]),
                   key=lambda pq: math.dist((pq[0].x, pq[0].y), (pq[1].x, pq[1].y)))
        return f": {a.name} {xy(a.x, a.y)} and {b.name} {xy(b.x, b.y)} are the nearest pads on one piece"

    def _same_on_board(self, c, points, ties):
        """After a failure: does KiCad's own fresh export have the same faults? Then the board is at fault."""
        try:
            shapes = {i + 1: self.ref.layer(("Cu", i + 1)).shape for i in range(self.n)}
            probe = Check("x", "x")
            cu = Copper(shapes, self.ref.holes, ties[0])
            n = self._judge(probe, cu, *survey(cu, points, self._pad_index(), self.ref.unclear))
        except Unreadable as e:
            c.notes.append(f"whether the board itself has this fault: {e}")
            return
        same = set(c.problems) & set(probe.problems)
        if not n:
            c.notes.append("a fresh export of the board has no such fault: the package is at fault, not the board")
        elif same == set(c.problems):
            c.notes.append("the board itself has the same faults: route it, or fill its copper areas, and export again")
        else:
            c.notes.append(f"the board itself has {n} faults of this kind too: {probe.problems[0]}")

    def board_nets(self, c):
        _, want = self.ref.schematic
        have = {}
        for p in sorted(self.ref.board.pads, key=lambda p: p.kind == "np_thru_hole"):   # copper pads first
            have.setdefault((p.ref, p.pin), p.net)
        parts, _ = self.ref.schematic
        off = {r for r, p in parts.items() if p.no_board}
        refs = {r for r, _ in have} | {f.ref for f in self.ref.board.footprints}
        gone = sorted({r for r, _ in want} - refs - off)
        if gone:
            c.fail(f"in the schematic but not on the board: {some(gone)}")
        real = lambda n: "" if n is None or n == "N/C" or n.startswith("unconnected-(") else n.replace("{slash}", "/")  # noqa: E731
        by_net_s, by_net_b = defaultdict(set), defaultdict(set)
        for k, n in want.items():
            by_net_s[n].add(k)
        for k, n in have.items():
            by_net_b[n].add(k)
        bad = []
        for k, n in sorted(want.items()):
            if k[0] in gone or k[0] in off:
                continue
            if k not in have:
                bad.append(f"{k[0]}-{k[1]} (net {n}): the board has no such pad")
            elif real(n) != real(have[k]) and by_net_s[n] != by_net_b[have[k]]:
                bad.append(f"{k[0]}-{k[1]} is on {have[k] or 'no net'} on the board, on {n} in the schematic")
        bad += [f"{r}-{p} is on {n} on the board, on no net in the schematic" for (r, p), n in sorted(have.items())
                if real(n) and (r, p) not in want and r in parts and p]
        c.fail_many(bad)
        c.fail_many(self._parts_differ(c, parts), "more parts that differ")
        c.notes.append(f"{len(want)} pins compared")

    def _parts_differ(self, c, parts):
        """What the schematic and the board say differently about a part. The parts list follows one and the soldering
        the other, so a package can agree with either and still be wrong."""
        bad, libs = [], []
        if self.ref.variant:
            c.skip(f"values and do-not-populate marks: the board file is not read for the variant {self.ref.variant}")
        for f in self.ref.board.footprints:
            p = parts.get(f.ref)
            if p is None or p.no_board:
                continue
            a, b = p.footprint, f.name
            if a and a.split(":")[-1] != b.split(":")[-1]:
                bad.append(f"{p.ref}: the schematic wants footprint {a}, the board has {b}")
            elif a and a != b:
                libs.append(p.ref)
            if self.ref.variant:
                continue
            value = f.fields.get("Value", "")
            if value != p.value and "${" not in value + p.value:
                bad.append(f"{p.ref}: value {p.value!r} in the schematic, {value!r} on the board")
            if p.dnp != ("dnp" in f.attrs):
                bad.append(f"{p.ref}: the schematic {'marks it do-not-populate, the board fits it' if p.dnp else 'fits it, the board marks it do-not-populate'}")
            mine = {_plain(k): v.strip() for k, v in f.fields.items()}
            for k, v in p.fields.items():
                got = mine.get(_plain(k), "")
                if order_kind(k) and v and got and v != got and "${" not in v + got:
                    bad.append(f"{p.ref}: {k} {v} in the schematic, {got} on the board")
        if libs:
            c.notes.append(f"the same footprint name from another library: {some(libs)}")
        return bad

    def _numbers(self, ref):
        """Order numbers of a part, in the schematic or on the board: {field: number}."""
        try:
            p = self.ref.schematic[0].get(ref)
        except Unreadable:
            p = None
        f = next((f for f in self.ref.board.footprints if f.ref == ref), None)
        both = {**(f.fields if f else {}), **(p.fields if p else {})}
        return {k: v.strip() for k, v in both.items() if v.strip() and order_kind(k)}

    def _only_copper(self, ref):
        """Nothing to solder on: at most one pin (mounting hole, test point, logo), or no pad with a plated hole or paste
        (solder jumper, net tie, fiducial). One with an order number is a part all the same."""
        pads = [p for p in self.ref.board.pads if p.ref == ref]
        if self._numbers(ref) or not any(f.ref == ref for f in self.ref.board.footprints):
            return False
        return len({p.pin for p in pads} - {""}) < 2 or not any(
            p.kind == "thru_hole" or p.on("F.Paste") or p.on("B.Paste") for p in pads)

    # -- 3

    def check_holes(self, c):
        holes, want = self.need_holes(), self.ref.holes
        c.fail_many(self.drill_problems)
        unsaid = sorted({h.file for h in holes if h.plated is None})
        if unsaid:
            c.fail(f"{some(unsaid)}: neither its name nor its content says whether its holes are plated")
        c.notes.append(f"{sum(h.plated is True for h in holes)} plated and {sum(h.plated is False for h in holes)} plain "
                       f"holes, the board has {sum(h.plated for h in want)} and {sum(not h.plated for h in want)}")
        off = {}   # a whole file in the wrong place: say so once
        for name in sorted({h.file for h in holes}):
            mine = [h for h in holes if h.file == name]
            kinds = {(h.plated, h.span) for h in mine}
            theirs = [w for w in want if (w.plated, w.span) in kinds]
            told = self._shift(mine, theirs) if theirs else None
            if told:
                off[name] = kinds
                c.fail(f"{name}: {told}")
        moved = {k for kinds in off.values() for k in kinds}
        if len(off) < len({h.file for h in holes}):
            free = defaultdict(list)
            for h in holes:
                if h.file not in off:
                    free[round(h.x), round(h.y)].append(h)
            lost, wrong = [], []
            for w in want:
                if (w.plated, w.span) in moved:
                    continue
                near = [h for i in (-1, 0, 1) for j in (-1, 0, 1) for h in free[round(w.x) + i, round(w.y) + j]
                        if math.dist((h.x, h.y), (w.x, w.y)) <= POS_TOL]
                if not near:
                    lost.append(w)
                    continue
                h = min(near, key=lambda h: (abs(h.d - w.d) + abs(h.length - w.length), h.plated != w.plated, h.span != w.span))
                free[round(h.x), round(h.y)].remove(h)
                at = f"at {self.near(w.x, w.y)}"
                turn = abs((h.angle - w.angle + 90) % 180 - 90)
                if abs(h.d - w.d) > SIZE_TOL or abs(h.length - w.length) > 2 * SIZE_TOL or \
                        (w.length - w.d > 0.05 and turn > 0.5):
                    wrong.append(f"{h.what()} {at}, the board has a {w.what()}")
                elif h.plated is not None and h.plated != w.plated:
                    wrong.append(f"hole {at} is {'plated' if h.plated else 'not plated'}, on the board it is "
                                 f"{'plated' if w.plated else 'not plated'}")
                elif h.span != w.span:
                    wrong.append(f"hole {at} runs through layers {h.span}, on the board {w.span}")
            extra = [h for g in free.values() for h in g]
            c.fail_many(wrong)
            for w in lost[:MAX_SHOWN]:
                close = min(extra, key=lambda h: math.dist((h.x, h.y), (w.x, w.y)), default=None)
                far = math.dist((close.x, close.y), (w.x, w.y)) if close else 99
                c.fail(f"no {w.what()} at {self.near(w.x, w.y)}"
                       + (f"; the nearest spare one is {far:.2f} mm away" if far < 5 else ""))
            if len(lost) > MAX_SHOWN:
                c.fail(f"... {len(lost)} holes missing in all")
            c.fail_many([f"{h.what()} at {self.near(h.x, h.y)} is not on the board" for h in extra], "holes too many")
        self._net_list_holes(c, holes)
        self._in_pads(c, holes)

    @staticmethod
    def _shift(got, want, what="holes"):
        """All of them off by the same amount, or by inch for mm: say so once."""
        if len(got) < 2 or len(want) < 2:
            return None
        a, b = [(h.x, h.y) for h in got], [(h.x, h.y) for h in want]
        ext = lambda p: max(max(q[0] for q in p) - min(q[0] for q in p), max(q[1] for q in p) - min(q[1] for q in p))  # noqa: E731
        if ext(a) > 0 and ext(b) > 0:
            k = ext(a) / ext(b)
            for f, words in ((25.4, "read in inches but written in mm"), (1 / 25.4, "read in mm but written in inches")):
                if abs(k / f - 1) < 0.3:   # nothing else puts places 25 times too far apart
                    return f"inch and mm are mixed up: the {what} are {words}, {k:.3g} times too {'far' if k > 1 else 'near'}"
        if len(a) != len(b):
            return None
        mx = lambda p, i: sum(q[i] for q in p) / len(p)  # noqa: E731
        dx, dy = mx(a, 0) - mx(b, 0), mx(a, 1) - mx(b, 1)
        if math.hypot(dx, dy) <= POS_TOL:
            return None
        spots = {(round(x, 1), round(y, 1)) for x, y in b}
        hit = sum(any((round(x - dx + i, 1), round(y - dy + j, 1)) in spots for i in (-.05, 0, .05) for j in (-.05, 0, .05))
                  for x, y in a)
        if hit < 0.95 * len(a):
            return None
        return f"all {len(a)} {what} are shifted by ({dx:+.2f}, {-dy:+.2f}) mm from where the board has them"

    def _net_list_holes(self, c, holes):
        """A second witness: the drilled pads in the IPC-D-356 net list."""
        tree = shapely.STRtree([Point(h.x, h.y) for h in holes])
        bad = []
        for p in self.ref.points:
            if not p.drill:
                continue
            near = [holes[int(i)] for i in tree.query(Point(p.x, p.y).buffer(POS_TOL))]
            if not any(h.plated == p.plated or h.plated is None for h in near):
                bad.append(f"{p.name}: the net list has a {'plated' if p.plated else 'plain'} {p.drill:.2f} mm hole at "
                           f"{xy(p.x, p.y)}, the package has {'one that is ' + ('plated' if near[0].plated else 'plain') if near else 'none'}")
        c.fail_many([b for b in bad if not c.problems or len(bad) < 4], "more pads without their hole")

    def _in_pads(self, c, holes):
        try:
            layers = self.need(*[("Cu", i + 1) for i in range(self.n)])
        except Unreadable as e:
            c.skip(f"holes against pads: {e}")
            return
        parts = {i + 1: shapely.STRtree(pieces(la.shape)) for i, la in enumerate(layers)}
        bad, board_too = [], []
        for h in holes:
            if not h.plated:
                continue
            rim, hollow = h.shape.buffer(0.02).difference(h.shape), {}
            for i in range(h.span[0], h.span[1] + 1):
                cov = _covered(parts[i], rim)
                if cov < 0.97 and (cov > 0.001 or i in (h.span[0], h.span[1])):
                    hollow[i] = cov
            if not hollow:
                continue
            ref = {i: _covered(self.ref.tree(i), rim) for i in hollow}
            worse = [i for i in hollow if hollow[i] < ref[i] - 0.05]
            if worse:
                bad.append(f"{h.what()} at {self.near(h.x, h.y)} is not inside its pad on copper layer "
                           f"{some(worse)} ({hollow[worse[0]]:.0%} of its rim has copper)")
            else:
                board_too.append(self.near(h.x, h.y))
        c.fail_many(bad, "more holes outside their pad")
        if board_too:
            c.notes.append(f"{len(board_too)} plated holes have no full copper rim on the board either: {some(board_too, 3)}")

    # -- 4

    def outline(self, c):
        edge, = self.need("Edge.Cuts")
        loops, ends = closed_loops(edge.paths)
        for a, b in ends[:MAX_SHOWN]:
            c.fail(f"the outline is open: it ends at {xy(*a)}" + (f" and {xy(*b)}, {math.dist(a, b):.2f} mm apart" if b else ""))
        if not loops:
            if not ends:
                c.fail("the outline layer has no line in it")
            return
        area = _compose_loops(loops)
        x0, y0, x1, y1 = area.bounds
        w, h = x1 - x0, y1 - y0
        st = self.ref.stats["board"]
        if st.get("has_outline"):
            sw, sh = float(st["width"].split()[0]), float(st["height"].split()[0])
            if abs(w - sw) > 0.02 or abs(h - sh) > 0.02:
                c.fail(f"the board is {w:.2f} x {h:.2f} mm, KiCad says {sw:.2f} x {sh:.2f} mm")
        else:
            c.fail("KiCad finds no closed outline on the board")
        ref_loops, _ = closed_loops(self.ref.layer("Edge.Cuts").paths)
        ref_area = _compose_loops(ref_loops)
        diff = _thick(area.symmetric_difference(ref_area), POS_TOL)
        if diff:
            m = diff[0].representative_point()
            c.fail(f"the outline is not the board's: it differs in {len(diff)} places, the largest at {xy(m.x, m.y)}")
        cutouts = sum(len(p.interiors) for p in _polys_of(area))
        c.notes.append(f"{w:.2f} x {h:.2f} mm, closed" + (f", {cutouts} cutouts" if cutouts else ""))
        inside, over = area.buffer(0.005), []
        for i in range(1, self.n + 1):
            if ("Cu", i) not in self.layers:
                c.skip(f"copper layer {i} inside the outline: the layer can't be read")
                continue
            for p in _thick(self.layers["Cu", i].shape.difference(inside), 0.002):
                m = p.representative_point()
                on_board = self.ref.layer(("Cu", i)).shape.intersection(p).area > 0.9 * p.area
                (over.append((m, i)) if on_board else c.fail(f"copper outside the board at {self.near(m.x, m.y, i)} on layer {i}"))
        for h in self.holes or []:
            if not area.covers(h.shape) and h.shape.difference(inside).area > 1e-4:
                same = any(math.dist((h.x, h.y), (r.x, r.y)) < POS_TOL for r in self.ref.holes)
                if same and area.buffer(0.005).intersects(Point(h.x, h.y)):
                    over.append((Point(h.x, h.y), 0))
                else:
                    c.fail(f"{h.what()} outside the board at {self.near(h.x, h.y)}")
        if self.holes is None:
            c.skip("holes inside the outline: the drill files can't be read")
        if over:
            c.notes.append(f"copper or holes run over the edge in {len(over)} places, on the board too: "
                           f"{some((self.near(m.x, m.y) for m, _ in over), 3)}")

    # -- 5

    def _exposed(self, side):
        """The pads the net list says are free of solder mask on this side: (point, pad shape or None)."""
        bit, layer = (1, 1) if side == "F" else (2, self.n)
        idx = self._pad_index()
        for p in self.ref.points:
            if p.access in (0, layer) and not p.mask & bit:
                yield p, idx.get(p.x, p.y, (p.ref, p.pin, side))

    def mask(self, c):
        for side in "FB":
            key, done = f"{side}.Mask", 0
            try:
                layer, = self.need(key)
            except Unreadable as e:
                c.skip(str(e))
                continue
            opening, fresh = layer.shape, self.ref.layer(key).shape
            shapely.prepare(opening)
            bad = []
            for p, pad in self._exposed(side):
                done += 1
                spot = pad if pad is not None else Point(p.x, p.y).buffer(0.05)
                got = opening.intersection(spot).area / spot.area
                if got < 0.98:
                    want = fresh.intersection(spot).area / spot.area
                    if got < want - 0.02 or got < 0.02:
                        bad.append(f"{p.name} {xy(p.x, p.y)}: solder mask covers {1 - got:.0%} of the pad on the {SIDES[side]}")
                    else:
                        c.notes.append(f"{p.name}: the mask opening bares only {got:.0%} of the pad, as on the board")
            c.fail_many(bad, "more covered pads")
            c.notes.append(f"{done} pads open on the {SIDES[side]}")
        c.notes = c.notes[-2:] + c.notes[:-2][:4]

    def paste(self, c):
        for side in "FB":
            key, done, none, thin = f"{side}.Paste", 0, [], []
            pads = self._pad_index()
            want = [p for p in self.ref.board.pads if p.kind in ("smd", "connect") and p.on(key) and p.on(f"{side}.Cu")]
            if not want and key not in self.layers:
                continue
            try:
                layer, = self.need(key)
            except Unreadable as e:
                c.skip(str(e))
                continue
            fresh = self.ref.layer(key).shape
            for p in want:
                spot = pads.get(p.x, p.y, (p.ref, p.pin, side))
                spot = spot if spot is not None else Point(p.x, p.y).buffer(0.05)
                got = layer.shape.intersection(spot).area / spot.area
                ref = fresh.intersection(spot).area / spot.area
                done += 1
                if got < 0.01 and ref < 0.01:
                    none.append(p.name)
                elif got < ref - 0.05:
                    thin.append(f"{p.name} {xy(p.x, p.y)}: solder paste on {got:.0%} of the pad, the board has {ref:.0%}")
            c.fail_many(thin, "more pads short of paste")
            if none:
                c.notes.append(f"no paste on {some(none)}, as on the board")
            c.notes.append(f"{done} pads want paste on the {SIDES[side]}")

    def bridges(self, c):
        self.need(*[("Cu", i) for i in (1, self.n)], "F.Mask", "B.Mask")
        if not hasattr(self, "found"):
            raise Unreadable("which copper is on which net is not known (the copper check did not run)")
        names = defaultdict(set)
        for net, groups in self.found.items():
            for root in groups:
                if not net.startswith("no net ("):
                    names[root].add(net)
        ok_fps = {i for i, f in enumerate(self.ref.board.footprints) if "allow_soldermask_bridges" in f.attrs or f.ties}
        free = shapely.MultiPoint([(p.x, p.y) for p in self.ref.board.pads if p.fp in ok_fps])
        bad, allowed = [], []
        for side, i in (("F", 1), ("B", self.n)):
            cu, fresh = self.copper, pieces(self.ref.layer(f"{side}.Mask").shape)
            tree = shapely.STRtree(fresh)
            for o in pieces(self.layers[f"{side}.Mask"].shape):
                nets, where = {}, []   # joined copper -> its net; a short is the copper check's to report
                for j in cu.trees[i].query(o, predicate="intersects"):
                    piece = cu.pieces[i][int(j)]
                    if piece.intersection(o).area > 5e-4:
                        root = cu.uf.find((i, int(j)))
                        if names.get(root) and root not in nets:
                            nets[root] = min(names[root])
                            where.append(piece)
                if len(set(nets.values())) < 2:
                    continue
                nets = set(nets.values())
                m = o.representative_point()
                if len(where) > 1:
                    a, b = nearest_points(where[0].intersection(o), where[1].intersection(o))
                    m = Point((a.x + b.x) / 2, (a.y + b.y) / 2)
                text = f"one opening on the {SIDES[side]} bares nets {' and '.join(sorted(nets)[:4])} at {self.near(m.x, m.y, i)}"
                if o.buffer(0.01).intersects(free):
                    allowed.append(text)
                    continue
                same = any(fresh[int(k)].intersection(o).area > 0.98 * o.area for k in tree.query(o, predicate="intersects"))
                bad.append(text + (" (the board has the same opening, and no part there allows it)" if same else
                                   " (the board has no such opening)"))
        c.fail_many(bad, "more bridges")
        if allowed:
            c.notes.append(f"{len(allowed)} openings over two nets where the part allows it: {allowed[0]}")

    # -- 6

    def fresh(self, c):
        """Every layer against what KiCad draws from the board now: an old package, or one from another board."""
        same = 0
        for key in [("Cu", i + 1) for i in range(self.n)] + ["F.Mask", "B.Mask", "F.Paste", "B.Paste", "F.SilkS",
                                                             "B.SilkS", "Edge.Cuts"]:
            if key not in self.layers:
                if not self.ref.layer(key).empty:
                    c.skip(f"{label(key)}: " + (self.unread.get(key) or "not in the package"))
                continue
            mine = self.layers[key].shape
            diff = _thick(mine.symmetric_difference(self.ref.layer(key).shape), SLIVER)
            if diff and str(key).endswith("SilkS"):
                cut = _thick(mine.symmetric_difference(self.ref.layer(key, "cut").shape), SLIVER)
                diff = min(diff, cut, key=lambda d: sum(p.area for p in d))
            if not diff:
                same += 1
                continue
            m = diff[0].representative_point()
            extra = mine.intersection(diff[0]).area > 0.5 * diff[0].area
            text = (f"{label(key)}: differs from the board in {len(diff)} places; the largest "
                    f"({diff[0].area:.2f} mm2 {'too much' if extra else 'missing'}) at "
                    f"{self.near(m.x, m.y, key[1] if key[0] == 'Cu' else None)}")
            if key[0] == "Cu" and not _thick(mine.symmetric_difference(self.ref.layer(key, "saved").shape), SLIVER):
                text += "; the package has the copper areas as last saved, not filled for the board as it is now"
            c.fail(text)
        c.notes.append(f"{same} layers the same")

    # -- 7

    def _refs(self, cell):
        known = self.ref.schematic[0].keys() | {f.ref for f in self.ref.board.footprints}
        out = []
        for t in re.split(r"[,;\s]+", cell):
            m = re.fullmatch(r"([A-Za-z_]+)(\d+)-(?:([A-Za-z_]+))?(\d+)", t)
            if t and t not in known and m and (m[3] or m[1]) == m[1] and int(m[2]) < int(m[4]):
                out += [f"{m[1]}{k}" for k in range(int(m[2]), int(m[4]) + 1)]
            elif t:
                out.append(t)
        return out

    def bom(self, c):
        if not self.pkg.bom:
            raise Unreadable("there is no parts list (BOM) beside the Gerbers" + (
                f"; {some(self.pkg.odd_tables)} is not a CSV" if self.pkg.odd_tables else ""))
        name, rows = self.pkg.bom
        cols = columns(rows)
        if "ref" not in cols:
            raise Unreadable(f"{name}: no column of references among {rows[0] if rows else []}")
        parts, _ = self.ref.schematic
        every = all_columns(rows)
        at = lambda r, i: r[i] if i < len(r) else ""  # noqa: E731
        cells = lambda r, k: [at(r, i) for i, _ in every.get(k, ())]  # noqa: E731
        cell = lambda r, k: next(iter(cells(r, k)), "")  # noqa: E731
        numbers = every.get("part", []) + self._more_numbers(c, name, rows, parts)
        on_board = {f.ref: f for f in self.ref.board.footprints}
        seen, bad, other = Counter(), [], []
        for r in rows[1:]:
            refs = self._refs(cell(r, "ref"))
            if any(set(self._refs(x)) != set(refs) for x in cells(r, "ref")):
                bad.append(f"{some(refs)}: another column of references names other parts: {', '.join(cells(r, 'ref')[1:])}")
            if any(x and x.lower() not in ("0", "no", "false") for x in cells(r, "dnp")):
                c.notes.append(f"listed as not fitted: {some(refs)}")
                continue
            bad += [f"{some(refs)}: quantity {q!r}, {len(refs)} parts named" for q in cells(r, "qty") if q != str(len(refs))]
            for ref in refs:
                seen[ref] += 1
                p = parts.get(ref)
                if p is None:
                    bad.append(f"{ref} is in the parts list but not in the schematic")
                    continue
                if p.dnp:
                    bad.append(f"{ref} is marked do-not-populate but is in the parts list")
                elif p.no_bom:
                    bad.append(f"{ref} is left out of the parts list in the schematic but is in this one")
                bad += [f"{ref}: value {v!r}, the schematic says {p.value!r}" for v in cells(r, "value") if v != p.value]
                for fp in cells(r, "footprint"):
                    if fp not in (p.footprint, p.footprint.split(":")[-1]):
                        bad.append(f"{ref}: footprint {fp!r}, the schematic says {p.footprint!r}")
                    if ref in on_board and fp.split(":")[-1] != on_board[ref].name.split(":")[-1]:
                        bad.append(f"{ref}: footprint {fp!r}, the board has {on_board[ref].name!r}")
                told = [self._number_wrong(c, p, h, at(r, i)) for i, h in numbers]
                bad += [t for t in told if t]
                have = self._order_numbers(p)
                if numbers and have and not any(told) and not any(at(r, i) for i, _ in numbers):
                    k, v = next(iter(have.items()))
                    other.append(f"{ref} ({k} {v})")
        fitted = [p for p in parts.values() if not p.dnp and not p.no_bom and not p.no_board and not p.ref.startswith("#")]
        gone, bare_copper, board_off = [], [], []
        for p in fitted:
            if seen[p.ref]:
                continue
            if self._only_copper(p.ref):
                bare_copper.append(p.ref)
            elif p.ref in on_board and "exclude_from_bom" in on_board[p.ref].attrs:
                board_off.append(p.ref)
            else:
                gone.append(f"{p.ref} ({p.value}) is not in the parts list")
        if bare_copper:
            c.notes.append(f"not listed, only copper or a hole and no order number (mounting holes, test points, solder jumpers): "
                           f"{some(bare_copper, 12)}")
        if board_off:
            c.skip(f"{some(board_off)}: the schematic wants them fitted, the board leaves them out of the parts list")
        twice = [f"{r} is in the parts list {n} times" for r, n in seen.items() if n > 1]
        c.fail_many(gone, "parts missing")
        c.fail_many(twice)
        c.fail_many(bad)
        if not numbers:
            c.skip(f"order numbers: {name} has no column for them")
        else:
            bare = [p.ref for p in fitted if seen[p.ref] and not self._order_numbers(p)]
            if other:
                c.notes.append(f"no {' or '.join(h for _, h in numbers)}, only another number in the schematic: {some(other)}")
            if bare:
                c.notes.append(f"no order number in the schematic or the list, so the fab can't fit them: {some(bare, 12)}")
        if "value" not in cols:
            c.skip(f"values: {name} has no column for them")
        c.notes.append(f"{len(fitted)} parts to fit, {sum(seen.values())} listed; {sum(p.dnp for p in parts.values())} do-not-populate")

    def _more_numbers(self, c, name, rows, parts):
        """Columns that may hold order numbers under names this checker does not know: compared when the schematic has a
        field of that name, else said."""
        out, fields = [], {_plain(k) for p in parts.values() for k in p.fields}
        for i, h in enumerate(rows[0]):
            if any(re.fullmatch(rx, _plain(h)) for rx in COLUMNS.values()) or not MAYBE_NUMBER.search(_plain(h)):
                continue
            if _plain(h) in fields:
                out.append((i, h))
            elif any(i < len(r) and r[i] for r in rows[1:]):
                c.skip(f"column {h!r} of {name}: it may hold order numbers, but the schematic has no field of that name")
        return out

    def _number_wrong(self, c, p, header, num):
        """What is wrong with one cell of one order-number column, or None. It is held to the schematic's field of that
        name, else to its fields of that kind, else to any number the schematic has."""
        kind, have = order_kind(header), self._order_numbers(p)
        want = {k: v for k, v in p.fields.items() if v and _plain(k) == _plain(header)} or \
               {k: v for k, v in have.items() if order_kind(k) == kind}
        if not num:
            return f"{p.ref}: nothing under {header}, the schematic has {' '.join(next(iter(want.items())))}" if want else None
        if num not in (want or have).values():
            return f"{p.ref}: order number {num} under {header}, the schematic says {some((want or have).values()) or 'none'}"
        if len(set(want.values())) > 1:
            c.skip(f"{p.ref}: the schematic itself gives different numbers for {header}: "
                   + some(f"{k} {v}" for k, v in want.items()))
        return None

    @staticmethod
    def _order_numbers(p):
        return {k: v for k, v in p.fields.items() if v and order_kind(k)}

    def _placed(self):
        """Rows of the position file: {ref: (x, y, side, rotation)}, and those listed twice."""
        if not self.pkg.positions:
            raise Unreadable("there is no position file beside the Gerbers" + (
                f"; {some(self.pkg.odd_tables)} is not a CSV" if self.pkg.odd_tables else ""))
        out, twice, broken = {}, [], []
        for name, rows in self.pkg.positions:
            cols = all_columns(rows)
            lack = [k for k in ("ref", "x", "y", "side", "rot") if k not in cols]
            if lack:
                raise Unreadable(f"{name} has no column for {some(lack)}")
            for r in rows[1:]:
                try:
                    v = {k: [r[i] for i, _ in cols[k]] for k in ("ref", "x", "y", "side", "rot")}
                    for k in ("x", "y", "rot"):
                        v[k] = [float(re.sub(r"\s*(mm|deg)$", "", t)) for t in v[k]]
                except (IndexError, ValueError):
                    broken.append(",".join(r))
                    continue
                v["side"] = [side_of(t) for t in v["side"]]
                clash = [k for k in v if len(set(v[k])) > 1]
                if clash:
                    broken.append(f"{v['ref'][0]}: two columns disagree about its {some(clash)}: {','.join(r)}")
                ref, x, y, side, rot = (v[k][0] for k in ("ref", "x", "y", "side", "rot"))
                if not ref:
                    broken.append(f"a part with no reference at {x:g}, {y:g}")
                    continue
                if ref in out:
                    twice.append(ref)
                out[ref] = (x, y, side, rot)
        return " and ".join(n for n, _ in self.pkg.positions), out, twice, broken

    def _centres(self):
        """Each part's middle: the middle of the box round its copper pads (some fabs want that, not the origin).
        The box is drawn with the part turned straight, and also along the board for a part at an odd angle."""
        shapes, out = defaultdict(list), {}
        for side in "FB":
            for r, *_, s in self.ref.pad_shapes(side):
                shapes[r].append(s)
        placed = {f.ref: f for f in self.ref.board.footprints}
        for r, ss in shapes.items():
            f, whole = placed.get(r), unary_union(ss)
            for turn in {0.0, f.rot % 90 if f else 0.0}:
                b = affinity.rotate(whole, -turn, origin=(0, 0)).bounds
                m = affinity.rotate(Point((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), turn, origin=(0, 0))
                out.setdefault(r, []).append((m.x, m.y))
        pos = defaultdict(list)
        for p in self.ref.board.pads:
            if p.kind != "np_thru_hole":
                pos[p.ref].append((p.x, p.y))
        for r, ps in pos.items():
            xs, ys = zip(*ps)
            out.setdefault(r, []).append(((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2))
        return out

    def positions(self, c):
        name, got, twice, broken = self._placed()
        want = {r: (float(v["PosX"]), float(v["PosY"]), v["Side"], float(v["Rot"])) for r, v in self.ref.positions.items()}
        try:
            parts, _ = self.ref.schematic
        except Unreadable as e:
            parts = {}
            c.skip(f"do-not-populate and missing parts against the schematic: {e}")
        c.fail_many([f"{name}: a line that does not give one part and one place: {b}" for b in broken])
        c.fail_many([f"{r} is in the position file twice" for r in twice])
        off = {r for r, p in parts.items() if p.dnp or p.no_board}
        c.fail_many([f"{r} is marked do-not-populate but is in the position file" for r in got if r in off])
        c.fail_many([f"{r} is in the position file, but KiCad does not place it" for r in got if r not in want and r not in off])
        c.fail_many([f"{r} ({want[r][2]}, {xy(*want[r][:2])}) is not in the position file" for r in want
                     if r not in got and r not in off], "parts missing")
        self._unplaced(c, parts, [r for r in parts if r not in got and r not in want])
        both = [r for r in got if r in want]
        as_pts = lambda d: [Point(*d[r][:2]) for r in both]  # noqa: E731
        shift = self._shift(as_pts(got), as_pts(want), "positions") if len(both) > 2 else None
        if shift:
            c.fail(shift + ("; that is the drill origin, which the Gerbers don't use" if "shifted" in shift else ""))
        centres, moved, centred = self._centres(), [], []
        for r in both:
            g, w = got[r], want[r]
            if g[2] != w[2]:
                c.fail(f"{r} is on the {g[2]} in the position file, on the {w[2]} of the board")
            if shift or math.dist(g[:2], w[:2]) <= PLACE_TOL:
                continue
            if any(math.dist(g[:2], m) <= PLACE_TOL for m in centres.get(r, ())):
                centred.append(r)
                continue
            other = [q for q in both if q != r and math.dist(g[:2], want[q][:2]) <= PLACE_TOL]
            moved.append((r, other[0] if other else None))
        swapped = {frozenset((r, o)) for r, o in moved if o and (o, r) in moved}
        for pair in sorted(map(sorted, swapped)):
            c.fail(f"{pair[0]} and {pair[1]} are swapped: each has the other's position")
        c.fail_many([f"{r} is at {xy(*got[r][:2])}, on the board at {xy(*want[r][:2])} "
                     f"({math.dist(got[r][:2], want[r][:2]):.2f} mm off" + (
                         f"; {min(math.dist(got[r][:2], m) for m in centres[r]):.2f} mm from the middle of its pads)"
                         if centres.get(r) else ")") + (f", which is {o}'s place" if o else "")
                     for r, o in moved if frozenset((r, o)) not in swapped], "more parts out of place")
        c.notes.append(f"{len(got)} parts placed, {len(want)} on the board")
        if centred:
            c.notes.append(f"given by the middle of their pads instead of KiCad's origin: {some(centred)}")

    def _unplaced(self, c, parts, refs):
        """Parts the schematic fits that neither the package nor KiCad's own position export places: each must have a
        reason the schematic and the board agree on."""
        on_board, bad, agreed, copper = {f.ref: f for f in self.ref.board.footprints}, [], [], []
        for r in refs:
            p, f = parts[r], on_board.get(r)
            if p.dnp or p.no_bom or p.no_board or r.startswith("#"):
                continue
            if self._only_copper(r):
                copper.append(r)
            elif p.no_pos and f and "dnp" not in f.attrs:
                agreed.append(r)
            else:
                why = "it is not on the board" if not f else "the board marks it do-not-populate" if "dnp" in f.attrs else \
                    "the board leaves it out of position files" if "exclude_from_pos_files" in f.attrs else \
                    "KiCad does not place it"
                bad.append(f"{r} ({p.value}) is not in the position file: the schematic fits it, but {why}")
        c.fail_many(bad, "more parts without a position")
        if agreed:
            c.notes.append(f"fitted, but left out of position files by the schematic too, so to be soldered by hand: {some(agreed, 12)}")
        if copper:
            c.notes.append(f"no position, only copper or a hole: {some(copper, 12)}")

    def part_turns(self, c):
        """A turn the package adds may be the fab's zero angle for that part or a mistake: only the datasheet
        and the fab's part picture can tell. So: report it; fail only what contradicts itself or a person's list."""
        _, got, _, _ = self._placed()
        want = self.ref.positions
        name_of = {f.ref: f.name.split(":")[-1] for f in self.ref.board.footprints}
        both = sorted(got.keys() & want.keys())
        # fabs differ on how to give turns on the bottom: as KiCad does, or as seen from below (180 - KiCad's). The file
        # does not say which, and a part turned round reads as right in the wrong one: so a person says it
        kicad = {r: _turn(got[r][3] - float(want[r]["Rot"])) for r in both}
        below = {r: _turn(got[r][3] - 180 + float(want[r]["Rot"])) if got[r][2] == "bottom" else kicad[r] for r in both}
        turn = below if self.bottom == "below" else kicad
        unsure = set() if self.bottom else {r for r in both if kicad[r] != below[r]}
        wrong = self._turned_wrong(turn, name_of, got)
        if unsure:   # only what is wrong in both readings is wrong
            too = {r for refs, _ in self._turned_wrong(below, name_of, got) for r in refs}
            wrong = [(refs, m) for refs, m in wrong if not refs & unsure or refs & too]
        c.fail_many([m for _, m in wrong], "more turned parts")
        failed = {r for refs, _ in wrong for r in refs}
        listed, groups = self.turns or {}, defaultdict(list)
        for r in both:
            if turn[r] and r not in failed | unsure and r not in listed and name_of.get(r) not in listed:
                groups[name_of.get(r, "?"), turn[r]].append(r)
        for (fp, t), refs in sorted(groups.items()):
            others = sorted(q for q in both if name_of.get(q) == name_of.get(refs[0]) and turn[q] != t and q not in unsure)
            c.skip(f"{some(refs)} ({fp}): changed by {t:g} degrees from the board; "
                   "compare pin 1 with the datasheet and the fab's picture of the part"
                   + (f" ({some(others, 3)}, other parts with this footprint, are changed otherwise)" if others else ""))
        if unsure:
            n = [sum(not d[r] for r in both if got[r][2] == "bottom") for d in (kicad, below)]
            c.skip(f"{some(sorted(unsure))} on the bottom: the file does not say how it gives turns there. Read as KiCad's, "
                   f"{n[0]} of {sum(got[r][2] == 'bottom' for r in both)} parts are unchanged; read as seen from below "
                   f"(180 - KiCad's), {n[1]}. Say which the fab uses with --bottom-turns kicad or below")
        elif self.bottom == "below":
            c.notes.append("turns on the bottom are read as seen from below (180 - KiCad's), as told")
        turn = {r: t for r, t in turn.items() if r not in unsure}
        same = defaultdict(set)
        for r, t in turn.items():
            same[name_of.get(r)].add(t)
        self.seen_turns = {name_of[r] if name_of.get(r) and len(same[name_of[r]]) == 1 else r: t for r, t in turn.items()}
        c.notes.append(f"{sum(not t for t in turn.values())} parts turned as on the board, {sum(bool(t) for t in turn.values())} changed")


    def _turned_wrong(self, turn, name_of, got):
        """[(parts, what is wrong)]: against the accepted list, and between copies of one part on one side. Other
        parts with the same footprint may have another zero angle at the fab, so they are not held to each other."""
        out, listed, groups = [], self.turns or {}, defaultdict(lambda: defaultdict(list))
        for r, t in turn.items():
            told = next((listed[k] for k in (r, name_of.get(r)) if k in listed), None)
            if told is not None:
                if abs((t - told + 180) % 360 - 180) > 0.05:
                    out.append(({r}, f"{r} ({name_of[r]}) is changed by {t:g} degrees; the list of accepted turns says {told:g}"))
            f = next((f for f in self.ref.board.footprints if f.ref == r), None)
            numbers = tuple(sorted(set(self._numbers(r).values())))
            groups[name_of.get(r, "?"), got[r][2], numbers or (f.fields.get("Value", "") if f else "")][t].append(r)
        for (fp, *_), by in sorted(groups.items(), key=str):
            common = max(by, key=lambda t: len(by[t]))
            for t, refs in by.items():
                if t == common or all(r in listed or fp in listed for r in refs + by[common]):
                    continue
                out.append((set(refs), f"{some(refs)} ({fp}) changed by {t:g} degrees, but {some(by[common])}, the same part, "
                                       f"by {common:g}: one of them is turned round"))
        return out


def _turn(d):
    """Degrees from -180 (not included) to 180."""
    d = round(d % 360, 2) % 360
    return d - 360 if d > 180 else d


def _covered(tree, area):
    """The share of a small area that has copper."""
    return sum(tree.geometries[j].intersection(area).area for j in tree.query(area, predicate="intersects")) / area.area


def _thick(g, half):
    """The parts of an area thicker than twice half, largest first."""
    g = g.buffer(-half)
    return sorted((p.buffer(half) for p in _polys_of(g)), key=lambda p: -p.area)


def closed_loops(paths, tol=0.01):
    """Chain strokes end to end: (closed rings, [(loose end, nearest other loose end or None)])."""
    rings, open_ = [], []
    for p in paths:
        if math.dist(p[0], p[-1]) < 1e-6:
            if len(p) > 3:
                rings.append(p)
        else:
            open_.append(list(p))
    loose = []
    while open_:
        chain = open_.pop()
        grew = True
        while grew and math.dist(chain[0], chain[-1]) > tol:
            grew = False
            for i, q in enumerate(open_):
                for a in (q, q[::-1]):
                    if math.dist(chain[-1], a[0]) <= tol:
                        chain += a[1:]
                        grew = True
                    elif math.dist(chain[0], a[-1]) <= tol:
                        chain = a[:-1] + chain
                        grew = True
                    if grew:
                        break
                if grew:
                    open_.pop(i)
                    break
        if math.dist(chain[0], chain[-1]) <= tol and len(chain) > 3:
            rings.append(chain)
        else:
            loose += [chain[0], chain[-1]]
    ends, left = [], loose[:]
    while left:
        a = left.pop(0)
        b = min(left, key=lambda q: math.dist(a, q), default=None)
        if b:
            left.remove(b)
        ends.append((a, b))
    return rings, ends


def _compose_loops(rings):
    """Rings inside rings are cutouts: even-odd."""
    out = Polygon()
    for r in sorted((Polygon(r).buffer(0) for r in rings), key=lambda p: -p.area):
        out = out.symmetric_difference(r)
    return out


# ---------------------------------------------------------------- command line

def find_cli(given=None):
    for c in (given, os.environ.get("KICAD_CLI"), shutil.which("kicad-cli")):
        if c:
            return c
    raise Unreadable("kicad-cli is not on PATH (or give --kicad-cli)")


def check(package, project, *, cli=None, bom=None, positions=None, turns=None, fab="jlcpcb", variant=None,
          bottom_turns=None):
    """Run every check; returns {"verdict", "checks", "seconds", ...}. project may be a Reference, to check
    several packages against one board without exporting it again."""
    if bottom_turns not in (None, "kicad", "below"):
        raise ValueError(f"bottom_turns must be 'kicad' or 'below', not {bottom_turns!r}")
    t = time.monotonic()
    pkg = Package(Path(package), bom, positions)
    if isinstance(turns, (str, Path)):
        turns = json.loads(Path(turns).read_text(encoding="utf-8"))
    ref = project if isinstance(project, Reference) else Reference(Path(project), find_cli(cli), variant)
    try:
        ck = Checker(pkg, ref, fab, turns, bottom_turns)
        checks = ck.run()
    finally:
        if ref is not project:
            ref.close()
    states = {c.status for c in checks}
    return {"verdict": FAILED if FAILED in states else UNCHECKED if UNCHECKED in states else PASSED,
            "package": str(package), "read_from": str(pkg.zip or pkg.path), "board": str(ref.pcb_path),
            "seconds": round(time.monotonic() - t, 1), "kicad_seconds": round(ref.seconds, 1),
            "check_seconds": {k: round(v, 1) for k, v in ck.timing.items()},
            "turns": ck.seen_turns,
            "checks": [{"id": c.id, "title": c.title, "status": c.status, "problems": c.problems,
                        "not_checked": c.unchecked, "notes": c.notes} for c in checks]}


def report(r):
    mark = {PASSED: "passed     ", FAILED: "FAILED     ", UNCHECKED: "not checked"}
    lines = [f"{r['read_from']}", f"against {r['board']}", ""]
    for c in r["checks"]:
        lines.append(f"{mark[c['status']]}  {c['title']}")
        lines += [f"               - {p}" for p in c["problems"]]
        lines += [f"               ? not checked: {p}" for p in c["not_checked"]]
        lines += [f"                 {p}" for p in c["notes"][:12]]
    n = Counter(c["status"] for c in r["checks"])
    lines += ["", f"{r['verdict'].upper()}: {n[PASSED]} passed, {n[FAILED]} failed, {n[UNCHECKED]} not checked "
                  f"({r['seconds']} s, {r['kicad_seconds']} s of it KiCad)"]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0], epilog="Exit code: 0 passed, 1 failed, "
                                 "2 something not checked, 3 could not start.")
    ap.add_argument("package", help="folder or zip that goes to the fab")
    ap.add_argument("project", help=".kicad_pcb, .kicad_pro or project folder")
    ap.add_argument("--bom", help="parts list, when it is not beside the Gerbers")
    ap.add_argument("--positions", action="append", help="position file, when it is not beside the Gerbers; twice for one "
                                                          "file per side")
    ap.add_argument("--turns", help="JSON of turns a person has accepted: {footprint name or reference: degrees}")
    ap.add_argument("--bottom-turns", choices=("kicad", "below"), help="how the position file gives turns on the bottom: as "
                    "KiCad does, or as seen from below (180 - KiCad's); without it they are not checked")
    ap.add_argument("--fab", choices=("jlcpcb", "generic"), default="jlcpcb", help="whose file names to expect")
    ap.add_argument("--variant", help="KiCad design variant the package is for")
    ap.add_argument("--kicad-cli", dest="cli", help="path of kicad-cli")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    a = ap.parse_args(argv)
    try:
        r = check(a.package, a.project, cli=a.cli, bom=a.bom, positions=a.positions, turns=a.turns, fab=a.fab,
                  variant=a.variant, bottom_turns=a.bottom_turns)
    except (Unreadable, OSError, ValueError) as e:
        print(f"could not start: {e}", file=sys.stderr)
        return 3
    print(json.dumps(r, indent=1, ensure_ascii=False) if a.json else report(r))
    return {PASSED: 0, FAILED: 1, UNCHECKED: 2}[r["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
