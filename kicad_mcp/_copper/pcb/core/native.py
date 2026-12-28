"""The router's two path searches, and the drawing of copper into a search's window, compiled: astar.c, built once with the C compiler found on this computer (cc, gcc or
clang) and kept in the user's cache folder. The path and the count of visited cells are those of the Python functions,
bit for bit, so a route is the same with and without it; it only takes a fraction of the time.

Without a compiler, or with COPPER_NATIVE=0, ``lib()`` is None and the Python functions do the work."""
from __future__ import annotations

import ctypes as C
import hashlib
import math
import os
import shutil
import subprocess
import sys
import tempfile
from array import array
from functools import lru_cache
from pathlib import Path

SOURCE = Path(__file__).with_name("astar.c")
FLAGS = ("-O2", "-std=c99", "-shared", "-fPIC", "-ffp-contract=off")
_i32, _f64, _ptr = C.c_int32, C.c_double, C.c_void_p


class Job(C.Structure):
    """``job`` of astar.c, field by field."""
    _fields_ = ([(n, _i32) for n in ("G", "W", "net", "n_layers", "n_ok", "n_src", "n_tgt")] + [("sid", C.c_uint32)]
                + [(n, _ptr) for n in ("gs", "st", "par", "pd", "occ", "vocc", "S", "SV", "owner", "vowner", "cmul", "hist",
                                       "src", "src_g", "tgt", "turn", "delta", "cost", "layers_ok")]
                + [(n, _i32) for n in ("vias", "soft", "masked")] + [("via_cost", _f64), ("soft_cost", _f64)]
                + [("price_key", _ptr), ("price", _ptr), ("n_price", _i32), ("hweight", _f64), ("tx", _i32), ("ty", _i32)]
                + [("hc", _ptr), ("samples", _ptr), ("n_samples", _i32), ("col", _ptr), ("row", _ptr), ("tile", _ptr),
                   ("n_col", _i32), ("slack", _f64), ("pitch", _f64), ("wall", _ptr), ("wall_unit", _f64), ("cap", C.c_int64)]
                + [("expanded", C.c_int64)] + [(n, _i32) for n in ("goal", "best", "touched", "n_front")] + [("front", _i32 * 8)])


class Drawn(C.Structure):
    """``copper`` of astar.c, field by field."""
    _fields_ = ([("n", _i32)] + [(n, _ptr) for n in ("id", "net", "layer", "shape")] + [(n, _i32) for n in ("nid", "ally", "partner", "raised")]
                + [(n, _f64) for n in ("clr", "partner_gap", "hole_clr", "hole_to_hole", "x0", "y0", "step")] + [("W", _i32), ("H", _i32)]
                + [("n_layers", _i32), ("layers", _ptr), ("all_layers", _i32)] + [(n, _f64) for n in ("hw", "tol", "guard", "vr", "vdrill")]
                + [("vias", _i32), ("soft", _i32)] + [(n, _ptr) for n in ("occ", "owner", "vocc", "vowner", "rows", "cells")]
                + [("n_cells", _i32), ("via_cells", _i32), ("out", _ptr), ("room", _i32)])


def _cache() -> Path:
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME")
    return Path(base or Path.home() / ".cache") / "boardman"


@lru_cache(None)
def lib():
    """The compiled search, or None. Built when it isn't there yet for this source, compiler and computer."""
    if os.environ.get("COPPER_NATIVE") == "0":
        return None
    cc = next(filter(None, map(shutil.which, ("cc", "gcc", "clang"))), None)
    if cc is None:
        return None
    import platform
    tag = hashlib.sha256("\0".join([SOURCE.read_text(encoding="utf-8"), cc, *FLAGS, platform.machine(), sys.platform,
                                    str(C.sizeof(_ptr))]).encode()).hexdigest()[:16]
    ext = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
    try:
        made = _cache() / f"astar-{tag}{ext}"
        if not made.exists():
            made.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=made.parent) as tmp:       # whole or not at all: another process may look
                out = Path(tmp) / made.name
                subprocess.run([cc, *FLAGS, "-o", str(out), str(SOURCE), "-lm"], check=True, capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=60)
                os.replace(out, made)
        so = C.CDLL(str(made))
    except (OSError, subprocess.SubprocessError):       # no working compiler, or nowhere to keep the result
        return None
    so.route_search.argtypes, so.route_search.restype = [C.POINTER(Job)], C.c_int
    so.route_walls.argtypes, so.route_walls.restype = [C.POINTER(Job), _ptr], C.c_int
    so.route_capsule.argtypes, so.route_capsule.restype = [_f64] * 6 + [_i32, _i32, _ptr], _i32
    so.route_box.argtypes, so.route_box.restype = [_f64] * 5 + [_i32, _i32, _ptr], _i32
    so.route_mark.argtypes, so.route_mark.restype = [_ptr, _ptr, _i32, _i32, _ptr, _i32, _i32, _i32], None
    so.route_share.argtypes, so.route_share.restype = [_ptr, _ptr, _i32, _i32, _ptr, _i32, _i32], None
    so.route_draw.argtypes, so.route_draw.restype = [C.POINTER(Drawn)], _i32
    so.route_on.argtypes, so.route_on.restype = [C.POINTER(Drawn)], _i32
    so.route_near.argtypes, so.route_near.restype = [C.POINTER(Drawn), _ptr, _ptr, _i32, _ptr], C.c_int
    so.route_heat.argtypes, so.route_heat.restype = [_ptr, _i32, _f64, _f64, _f64, _i32, _i32, _i32, _ptr], C.c_int
    so.route_prices.argtypes = [_ptr, _ptr, _ptr, _i32, _i32, _f64, _f64, _f64, _i32, _i32, _ptr, _i32, _f64, _ptr]
    so.route_prices.restype = C.c_int
    return so


def straight(shape) -> bool:
    """A round, a track at any angle or a rectangle along the axes: what ``rows`` can draw."""
    if shape.kind != "box":
        return False
    _x, _y, ux, uy, w, h, _r = shape.g
    return w == 0 or h == 0 or abs(abs(ux) - 1) < 1e-6 or abs(abs(uy) - 1) < 1e-6


class Copper:
    """The routed copper, or the soft shapes, as flat numbers, kept by the oracle beside its shapes: a window's map is drawn from it in one call."""
    def __init__(self, numbers: int):
        self.numbers = numbers                  # per piece in shape: the box, then for copper its clearance and its hole's radius, for a soft shape its price
        self.id, self.net, self.layer, self.shape = array("i"), array("i"), array("i"), array("d")
        self.at: dict[int, int] = {}            # piece id -> its place

    def add(self, pid: int, net: int, layer: int, *numbers) -> None:
        self.at[pid] = len(self.id)
        self.id.append(pid)
        self.net.append(net)
        self.layer.append(layer)
        self.shape.extend(numbers)

    def remove(self, pid: int) -> None:
        k, last = self.at.pop(pid), len(self.id) - 1
        if k != last:                           # the last one takes its place
            self.at[self.id[last]] = k
            for a in (self.id, self.net, self.layer):
                a[k] = a[last]
            self.shape[self.numbers * k:self.numbers * (k + 1)] = self.shape[self.numbers * last:]
        for a in (self.id, self.net, self.layer):
            a.pop()
        del self.shape[self.numbers * last:]

    def asked(self, grid, layers, **what) -> tuple:
        """-> (the question for ``draw`` and ``on``, what must stay alive while it is asked)."""
        keep = array("i", layers), array("i", bytes(12 * grid.H))
        return Drawn(n=len(self.id), id=_at(self.id), net=_at(self.net), layer=_at(self.layer), shape=_at(self.shape), x0=grid.x0, y0=grid.y0,
                     step=grid.step, W=grid.W, H=grid.H, n_layers=len(layers), layers=_at(keep[0]), rows=_at(keep[1]), **what), keep


def prices(table: Copper, grid, layers, net: int, grow: float, out: array) -> None:
    """Raises the cells inside other nets' soft shapes to that shape's price."""
    if lib().route_prices(_at(table.net), _at(table.layer), _at(table.shape), len(table.id), net, grid.x0, grid.y0, grid.step, grid.W, grid.H,
                          _at(lays := array("i", layers)), len(lays), grow, _at(out)):
        raise MemoryError("drawing the prices ran out of memory")


def draw(job: Drawn, occ: array, owner: array, vocc: array, vowner: array) -> int:
    """All routed copper into a window's maps; how many shapes that were."""
    job.occ, job.owner, job.vocc, job.vowner = map(_at, (occ, owner, vocc, vowner))
    n = lib().route_draw(C.byref(job))
    if n < 0:
        raise MemoryError("drawing the routed copper ran out of memory")
    return n


def on(job: Drawn, cells, via: bool) -> dict:
    """{cell: the pieces that stand on it} for a path's cells."""
    cells, room = array("i", sorted(set(cells))), 256
    while True:
        out = array("i", bytes(8 * room))
        job.cells, job.n_cells, job.via_cells, job.out, job.room = _at(cells), len(cells), via, _at(out), room
        n = lib().route_on(C.byref(job))
        if n <= room:
            break
        room = n
    got: dict = {}
    for k in range(0, 2 * n, 2):
        at = got.setdefault(out[k], [])
        if out[k + 1] not in at:
            at.append(out[k + 1])
    return {c: sorted(at) for c, at in got.items()}


def near(job: Drawn, levels, out: array) -> None:
    """Adds a price to the cells nearer to routed copper than a gap, for each (gap, price) of levels: as many for each layer of the window."""
    gaps, costs = array("d", [g for of in levels for g, _ in of]), array("f", [c for of in levels for _, c in of])
    if lib().route_near(C.byref(job), _at(gaps), _at(costs), len(levels[0]), _at(out)):
        raise MemoryError("drawing the prices ran out of memory")


def heat(points: array, grid, n_layers: int, out: array) -> None:
    """Adds each point's price (x, y, reach, cost per cell, layer or -1) to the cells within its reach."""
    if lib().route_heat(_at(points), len(points) // 5, grid.x0, grid.y0, grid.step, grid.W, grid.H, n_layers, _at(out)):
        raise MemoryError("drawing the prices ran out of memory")


def rows(grid, shape, grow: float):
    """``list(grid.shape_spans(shape, grow))`` for a track, a round or a straight rectangular shape, as one flat array of
    y, first x, last x; None for the others, and without the library."""
    so = lib()
    if so is None or shape.kind != "box":
        return None
    cx, cy, ux, uy, ihw, ihh, r = shape.g
    s, x0, y0, R = grid.step, grid.x0, grid.y0, r + grow
    out = array("i", bytes(12 * grid.H))
    if R > 0 and (ihh == 0 or ihw == 0):
        x1, y1, x2, y2 = (cx - ux * ihw, cy - uy * ihw, cx + ux * ihw, cy + uy * ihw) if ihh == 0 else \
            (cx + uy * ihh, cy - ux * ihh, cx - uy * ihh, cy + ux * ihh)
        ax, ay, bx, by = (x1 - x0) / s, (y1 - y0) / s, (x2 - x0) / s, (y2 - y0) / s
        n = so.route_capsule(ax, ay, bx, by, R / s, math.hypot(bx - ax, by - ay), grid.W, grid.H, _at(out))
    elif abs(abs(ux) - 1) < 1e-6 or abs(abs(uy) - 1) < 1e-6:
        ex, ey = (ihw, ihh) if abs(ux) > 0.5 else (ihh, ihw)
        if R < 0:
            ex, ey, R = ex + R, ey + R, 0.0
            if ex < 0 or ey < 0:
                return out[:0]
        n = so.route_box((cx - x0) / s, (cy - y0) / s, ex / s, ey / s, R / s, grid.W, grid.H, _at(out))
    else:
        return None
    return out[:3 * n]


def mark(cells: array, base: int, width: int, spans: array, value: int = -1, owner: array | None = None, piece: int = 0) -> None:
    """Set the cells of ``rows`` to value, and in ``owner`` to the piece they belong to."""
    lib().route_mark(_at(cells), _at(owner), base, width, _at(spans), len(spans) // 3, value, piece)


def share(cells: array, base: int, width: int, spans: array, owner: array, piece: int) -> None:
    """``mark`` where copper may be crossed: a cell keeps the first piece that stands on it."""
    lib().route_share(_at(cells), _at(owner), base, width, _at(spans), len(spans) // 3, piece)


def _at(a):
    """The address of an array's cells (None for none)."""
    return None if a is None else a.buffer_info()[0]


def run(grid, cm, net, sources: dict, targets, *, moves, turn, vias, via_cost, layers_ok, cmul, hist, soft, soft_cost, cap,
        owner=None, vowner=None, prices=None, masked=-(2 ** 31), hweight=1.0, tx=0, ty=0, estimate=None, wall_unit=0.0):
    """One search by astar.c, on the grid's own scratch arrays (par holds the way back). None when this search is not one it
    can do; else the job, with goal (-1 = none), best, expanded, touched and front. estimate: v2's ``Estimate``."""
    so = lib()
    if so is None or any(a is not None and not isinstance(a, array) for a in (cm.occ, cm.vocc, cmul, hist)):
        return None
    if any(m is not None and [x[3] for x in m] != list(range(8)) for m in moves):
        return None
    grid.sid += 1
    none = ((0, 0, 0, 0, 0.0),) * 8
    flat = [x for m in moves for x in (m or none)]
    keep = {                                            # held here while the C code reads them
        "src": array("i", sources), "src_g": array("d", sources.values()), "tgt": array("i", targets),
        "turn": array("d", [x for row in turn for x in row]), "delta": array("i", [x[0] for x in flat]),
        "cost": array("d", [x[4] for x in flat]), "layers_ok": array("i", layers_ok)}
    if prices:
        keep["price_key"] = array("i", prices)
        keep["price"] = array("d", [-1.0 if v is None else v for v in prices.values()])
    pd = (C.c_ubyte * len(grid.pd)).from_buffer(grid.pd)
    j = Job(G=grid.G, W=grid.W, net=net, n_layers=len(moves), n_ok=len(keep["layers_ok"]), n_src=len(sources),
            n_tgt=len(keep["tgt"]), sid=grid.sid, gs=_at(grid.gs), st=_at(grid.st), par=_at(grid.par), pd=C.addressof(pd),
            occ=_at(cm.occ), vocc=_at(cm.vocc), S=_at(cm.S), SV=_at(cm.SV), owner=_at(owner), vowner=_at(vowner),
            cmul=_at(cmul), hist=_at(hist), vias=bool(vias), soft=bool(soft), masked=masked, via_cost=via_cost or 0.0,
            soft_cost=-1.0 if soft_cost is None else soft_cost, n_price=len(prices or ()), wall_unit=wall_unit, hweight=hweight, tx=tx, ty=ty,
            cap=cap, **{k: _at(a) for k, a in keep.items()})
    if estimate is not None:
        estimate.into(j)
    if wall_unit:               # the least that crossing copper will cost from each state on is part of the estimate
        wall = array("i", bytes(4 * grid.N))
        if so.route_walls(C.byref(j), _at(wall)):
            raise MemoryError("the path search ran out of memory")
        j.wall, j.wall_unit = _at(wall), wall_unit
    if so.route_search(C.byref(j)):
        raise MemoryError("the path search ran out of memory")
    return j


def path(grid, goal: int) -> list[int]:
    """The states from a source to the goal, by the way back the search left in the grid."""
    out, par = [goal], grid.par
    while par[out[-1]] >= 0:
        out.append(par[out[-1]])
    out.reverse()
    return out


class Estimate:
    """v2's estimate of the way left, one number per cell, worked out by astar.c where a search asks for it. Kept with the
    ``Heur`` it stands for, because several searches of one window share it."""
    def __init__(self, cells: int, samples, hweight: float, tiles=None):
        self.hc = array("d", [-1.0]) * cells
        self.samples = array("i", [x for p in samples for x in p])
        self.hweight, self.tiles = hweight, tiles

    @classmethod
    def given(cls, values):
        e = cls.__new__(cls)
        e.hc, e.samples, e.hweight, e.tiles = array("d", values), None, 1.0, None
        return e

    def into(self, j: Job) -> None:
        j.hc, j.hweight = _at(self.hc), self.hweight
        if self.samples is not None:
            j.samples, j.n_samples = _at(self.samples), len(self.samples) // 2
        if self.tiles is not None:
            col, row, tile, n_col, slack, pitch = self.tiles
            j.col, j.row, j.tile, j.n_col, j.slack, j.pitch = _at(col), _at(row), _at(tile), n_col, slack, pitch


def tile_table(col, row, dist: dict, slack: float, pitch: float):
    """{(tile x, tile y): mm} as a table over the window's columns and rows of tiles, -1 where the dict has none."""
    xs, ys = sorted(set(col)), sorted(set(row))
    ix, iy = {v: k for k, v in enumerate(xs)}, {v: k for k, v in enumerate(ys)}
    tile = array("d", [-1.0 if (d := dist.get((x, y))) is None else d for y in ys for x in xs])
    return array("i", [ix[c] for c in col]), array("i", [iy[r] for r in row]), tile, len(xs), slack, pitch
