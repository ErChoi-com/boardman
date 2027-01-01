"""Draw a chip or connector with everything that hangs on it, so that nothing lies on anything else.

A sheet is made of blocks: one part with many pins and the small parts that serve it. Each pin's net is drawn as a line
going away from the part: capacitors and pull-downs hang below it, pull-ups stand on it, a series part carries it on,
and it ends in a name, a supply arrow or a ground sign. Such a line, with all its text, is one stiff piece. It goes to
the cheapest place where every box in it keeps its gap from every box already there, and where a wire of at most two
turns reaches it without touching anything; when there is no such place, it moves further out. So the wires, the
texts and the parts are placed together, and a drawing that breaks a gap is never made.

Lengths are mm, positions on the 1.27 mm grid, y pointing down. Used by sch_autoplace.
"""
from __future__ import annotations

import heapq
import math

import numpy as np

from ..kicad import sexpr as S
from . import schematic as SC
from . import text_size as T
from . import sch_router as R
from .sch_drawing_check import _GROUND, EARLY

G = SC.GRID
BODY, LEAD, NUM, TEXT, LABEL, WIRE, SIGN = range(7)    # what a box holds; SIGN: a power symbol or a no-connect cross
UPRIGHT = 8             # added to LEAD, NUM, LABEL and WIRE for one that runs up and down
TURN = 4                # cells of wire a turn costs
TANGLED = 40            # cells of wire and turns past which a pin's parts count as hard to follow back to it
# how much of the room its pins' parts want a part is drawn wider and taller by, in turn until it will do
STRETCH = ((0, 0.35), (1, 0), (1, 0.35), (0, 0.7), (1, 0.7), (0, 1), (1, 1))
ORDERS = 5              # orders a block's lines are put down in, the best kept
REACH = ((44, 34), (90, 80))    # cells to look out from a pin, across and down: near first, then further


def gap_table(sp, wire_gap: float = 2.54) -> np.ndarray:
    """The least gap [kind][kind][across, down] between two boxes, from the layout's spacing settings."""
    g = np.zeros((16, 16, 2))
    turns = (LEAD, NUM, LABEL, WIRE)

    def put(a, b, x, y=None):
        """x: the gap along the way they run, y: across it (as x unless given; it holds where both run the same way)."""
        y = x if y is None else y
        for p in (a, a + UPRIGHT) if a in turns else (a,):
            for q in (b, b + UPRIGHT) if b in turns else (b,):
                way = (p >= UPRIGHT, q >= UPRIGHT)
                g[p, q] = g[q, p] = (max(x, y),) * 2 if way[0] != way[1] else (y, x) if way[0] else (x, y)
    t = sp.text_clearance
    row = 0.1           # neighbouring pins stand 2.54 mm apart, a name on each: their rows may come this near
    put(BODY, BODY, sp.clearance)
    put(BODY, LEAD, 2 * G)
    put(LEAD, LEAD, 2 * G)
    put(BODY, WIRE, G)
    put(LEAD, WIRE, 2 * G)
    put(BODY, SIGN, 2 * G)
    put(LEAD, SIGN, 2 * G)
    put(WIRE, SIGN, G)
    put(SIGN, SIGN, 2 * G)
    for k in (BODY, LEAD, NUM, TEXT, SIGN):
        for m in (NUM, TEXT, LABEL):
            put(k, m, t)
    put(TEXT, WIRE, t)
    put(LABEL, LEAD, t, row)
    put(LABEL, WIRE, t, row)
    put(LABEL, LABEL, t, row)
    put(NUM, LEAD, t, 0.8)
    put(NUM, WIRE, t, 0.8)
    put(WIRE, WIRE, wire_gap)
    return g


def snap(v: float) -> float:
    return round(round(v / G) * G, 4)


def snap_up(v: float) -> float:
    return round(math.ceil(v / G - 1e-6) * G, 4)


FED = "\0fed"           # the sign that tells ERC a net is fed (PWR_FLAG)


class NoRoom(ValueError):
    """A piece that fits nowhere within reach with its gaps kept."""


class Drawing:
    """Parts, wires, labels and power signs at places of their own, and the boxes they take."""

    def __init__(self):
        self.parts: dict = {}       # part key -> (x, y, rot, mirror, {field: (x, y)})
        self.segs: list = []        # ((x, y), (x, y), net)
        self.labels: list = []      # (kind, text, x, y, angle, shape, net)
        self.signs: list = []       # (rail, x, y)
        self.nc: list = []
        self.pins: dict = {}        # "R1.1" -> (x, y)
        self.box: list = []
        self.kind: list = []
        self.net: list = []
        self._np = None

    def arrays(self):
        if self._np is None or len(self._np[0]) != len(self.box):
            ids: dict = {}
            self._np = (np.array(self.box, dtype=float).reshape(-1, 4), np.array(self.kind, dtype=int),
                        np.array([hash(n) if n is not None else 0 for n in self.net], dtype=np.int64))
        return self._np

    def take(self, box, kind, net=None) -> int:
        self.box.append(tuple(box))
        self.kind.append(kind)
        self.net.append(net)
        return len(self.box) - 1

    def drop(self, i: int) -> None:
        """A box that no longer takes any room."""
        self.box[i] = (-1e6, -1e6, -1e6, -1e6)
        self._np = None

    def compact(self) -> None:
        """Leave out the boxes that were dropped."""
        keep = [i for i, b in enumerate(self.box) if b[0] > -1e6]
        self.box, self.kind, self.net = ([x[i] for i in keep] for x in (self.box, self.kind, self.net))
        self._np = None

    def wire(self, a, b, net) -> int:
        self.segs.append((a, b, net))
        return self.take((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])),
                         WIRE if a[1] == b[1] else WIRE + UPRIGHT, net)

    def path(self, pts, net) -> list:
        return [self.wire(a, b, net) for a, b in zip(pts, pts[1:]) if a != b]

    def label(self, kind, text, x, y, ang, shape, net) -> int:
        self.labels.append((kind, text, x, y, ang, shape, net))
        head = "label" if kind == "local" else f"{kind}_label"
        return self.take(T.label_box(head, text, x, y, ang), LABEL if ang % 180 == 0 else LABEL + UPRIGHT, net)

    def add(self, o: "Drawing", dx: float, dy: float) -> int:
        """Everything of `o`, moved. Returns where its boxes start."""
        dx, dy = float(dx), float(dy)
        def m(p):
            return (round(p[0] + dx, 4), round(p[1] + dy, 4))
        for k, (x, y, rot, mir, spots) in o.parts.items():
            self.parts[k] = (*m((x, y)), rot, mir, {n: m(q) for n, q in spots.items()})
        self.segs += [(m(a), m(b), n) for a, b, n in o.segs]
        self.labels += [(k, t, *m((x, y)), a, s, n) for k, t, x, y, a, s, n in o.labels]
        self.signs += [(r, *m((x, y))) for r, x, y in o.signs]
        self.nc += [m(q) for q in o.nc]
        self.pins |= {p: m(q) for p, q in o.pins.items()}
        first = len(self.box)
        self.box += [(l + dx, t + dy, r + dx, b + dy) for l, t, r, b in o.box]
        self.kind += o.kind
        self.net += o.net
        return first

    def copy(self) -> "Drawing":
        o = Drawing()
        o.add(self, 0.0, 0.0)
        return o

    def extent(self) -> tuple:
        b = self.arrays()[0]
        return (float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 2].max()), float(b[:, 3].max()))


class Shape:
    """A part's outline, pins and texts for one turn of it, relative to its origin."""

    def __init__(self, part, rot, mirror, nets=()):
        """nets: {pin number: its net}."""
        self.part, self.rot, self.mirror = part, rot, mirror
        self.off, pins = self.on_grid(part.geom(rot, mirror))       # everything here is measured from a point where the pins fit the grid
        ax, ay = -self.off[0], -self.off[1]
        self.stubs = self.to_grid(pins, nets)       # [(number, corners from the pin's end to where a wire can meet it, net)]
        self.pins = pins | {n: (*way[-1], pins[n][2]) for n, way, _ in self.stubs}        # number -> (x, y, (outward))
        pts = [SC._xform(px, py, ax, ay, rot, mirror) for box in R._shape_boxes(part.lib, part.unit) for px, py in box]
        self.leads, self.numbers = [], []
        for q in part.libpins:
            x, y, o = pins[q["number"]]
            line = T.lead({"x_mm": x, "y_mm": y, "outward": o}, q)
            if line:
                (x1, y1), (x2, y2) = line
                self.leads.append((q["number"], (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))))
                self.numbers += [(q["number"], box) for _, box in T.pin_texts(part.lib, line, q["number"], q["name"])]
        pts = pts or [(x, y) for x, y, _ in pins.values()] or [(0.0, 0.0)]
        l, t, r, b = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
        # its outline between the pins' inner ends, and whatever is drawn past those (an LED's arrows)
        for q in part.libpins:
            x, y, (ox, oy) = pins[q["number"]]
            ix, iy = x - ox * q["length"], y - oy * q["length"]
            l, r = (max(l, ix) if ox < 0 else l), (min(r, ix) if ox > 0 else r)
            t, b = (max(t, iy) if oy < 0 else t), (min(b, iy) if oy > 0 else b)
        self.body = (l, t, max(l, r), max(t, b))
        self.beyond = []
        for box in R._shape_boxes(part.lib, part.unit):
            xy = [SC._xform(px, py, ax, ay, rot, mirror) for px, py in box]
            q = (min(p[0] for p in xy), min(p[1] for p in xy), max(p[0] for p in xy), max(p[1] for p in xy))
            if q[0] < l - 0.01 or q[1] < t - 0.01 or q[2] > r + 0.01 or q[3] > b + 0.01:
                self.beyond.append(q)

    @staticmethod
    def on_grid(pins: dict) -> tuple:
        """((dx, dy) from the symbol's own middle to the nearest point that has most pins on the grid, the pins from there)."""
        count: dict = {}
        for x, y, _ in pins.values():
            k = tuple(round(v - math.floor(v / G + 1e-4) * G, 4) for v in (x, y))
            count[k] = count.get(k, 0) + 1
        dx, dy = max(count, key=lambda k: (count[k], k == (0, 0), k), default=(0, 0))
        return (dx, dy), {n: (round(x - dx, 4), round(y - dy, 4), o) for n, (x, y, o) in pins.items()} if dx or dy else pins

    @staticmethod
    def to_grid(pins: dict, nets) -> list:
        """A symbol of somebody's own may have a pin between the grid lines the others stand on, where no wire gets to: a short
        wire takes it to the next one."""
        taken, out = {(round(x, 3), round(y, 3)) for x, y, _ in pins.values()}, []

        def line(v, way):        # the grid line next to v, the way the pin points
            k = v / G
            return round((round(k) if abs(k - round(k)) < 1e-3 else math.ceil(k) if way > 0 else math.floor(k)) * G, 4)
        for n, (x, y, o) in pins.items():
            if n not in nets or abs(x - line(x, 1)) + abs(y - line(y, 1)) < 1e-3:
                continue
            for side in (1, -1):
                to = (line(x, o[0] or side), line(y, o[1] or side))
                bend = (to[0], y) if o[0] else (x, to[1])
                if (round(to[0], 3), round(to[1], 3)) not in taken:
                    taken.add((round(to[0], 3), round(to[1], 3)))
                    out.append((n, list(dict.fromkeys([(x, y), bend, to])), nets[n]))
                    break
        return out

    def draw(self, d: Drawing, x: float, y: float, spots: dict) -> dict:
        """Put the part at (x, y) with its Reference and Value centred at `spots`; {pin number: [its boxes]}."""
        p = self.part
        d.parts[p.key] = (round(x - self.off[0], 4), round(y - self.off[1], 4), self.rot, self.mirror, spots)
        mv = lambda b: (b[0] + x, b[1] + y, b[2] + x, b[3] + y)  # noqa: E731
        body = d.take(mv(self.body), BODY, p.key)
        mine = [body] + [d.take(mv(q), BODY, p.key) for q in self.beyond]
        own: dict = {n: list(mine) for n in self.pins}
        for n, b in self.leads:
            own.setdefault(n, []).append(d.take(mv(b), LEAD if self.pins[n][2][1] == 0 else LEAD + UPRIGHT, p.key))
        for n, b in self.numbers:
            own.setdefault(n, []).append(d.take(mv(b), NUM if self.pins[n][2][1] == 0 else NUM + UPRIGHT))
        for n, way, net in self.stubs:
            own.setdefault(n, []).extend(d.path([(round(a + x, 4), round(b + y, 4)) for a, b in way], net))
        for name, (sx, sy) in spots.items():
            d.take(T.field_box(p.ref if name == "Reference" else p.value, sx, sy), TEXT)
        for n, (px, py, _) in self.pins.items():
            d.pins[f"{p.ref}.{n}"] = (round(px + x, 4), round(py + y, 4))
        return own


def joined(d: Drawing, net, points) -> set:
    """The boxes of the wires of `net` that these points are joined to, one wire touching the next."""
    e = 0.01
    mine = [i for i, (k, n) in enumerate(zip(d.kind, d.net)) if k % UPRIGHT == WIRE and n == net]

    def meets(a, b):
        return a[0] - e <= b[2] and b[0] - e <= a[2] and a[1] - e <= b[3] and b[1] - e <= a[3]
    got = {i for i in mine if any(meets(d.box[i], (*p, *p)) for p in points)}
    more = set(got)
    while more:
        more = {i for i in mine if i not in got and any(meets(d.box[i], d.box[j]) for j in more)}
        got |= more
    return got


def _half(v: float) -> float:
    return round(round(v / (G / 2)) * (G / 2), 4)


def _is_ground_net(net: str) -> bool:
    """A net that the drawing check takes for a ground, by its name."""
    return any(g in net.upper() for g in _GROUND)


def straight(part) -> bool:
    """A part drawn along one line: two pins facing away from each other, or a single pin."""
    pins = part.geom(0, None)
    spots = {(x, y): o for x, y, o in pins.values()}
    if len(spots) == 1:
        return True
    if len(spots) != 2:
        return False
    ((x1, y1), o1), ((x2, y2), o2) = spots.items()
    return o1 == (-o2[0], -o2[1]) and ((x1 - x2) * o1[1] == 0 and (y1 - y2) * o1[0] == 0)


class Sheet:
    """What is to be drawn: the parts, which net each pin is on, and how each net shows its name."""

    def __init__(self, parts, nets, power, no_connect, ports, names, sp, signs, wire_gap=2.54, decap_max=38.1, bends=2):
        """ports: {pin: (kind, name, shape)} of labels to other sheets; names: the nets whose name must be drawn;
        signs: {rail: (library tree, value, points down)} of each rail's power symbol."""
        self.parts, self.nets, self.power, self.sp, self.signs = parts, nets, power, sp, signs
        self.by_key = {p.key: p for p in parts}
        self.nc = set(no_connect)
        self.names = set(names)
        self.gaps = gap_table(sp, wire_gap)
        self.decap_max, self.bends = decap_max, bends
        self.on: dict = {q: n for n, ps in nets.items() for q in ps}
        self.rail: dict = {q: r for r, ps in power.items() for q in ps}
        self.port: dict = {}        # net -> (kind, name, shape)
        for pin, how in ports.items():
            net = self.on.get(pin)
            if net is None:
                net = f"\0{pin}"            # a lone pin with a label: a net of its own
                self.on[pin] = net
                self.nets = {**self.nets, net: [pin]}
            self.port.setdefault(net, how)
        self.pin_min = max(2, round(sp.pin_lane / (2 * G)))
        self.lane = max(1, round(sp.sat_lane / G))
        self.hung: dict = {}        # (part key, pin number) -> [(satellite key, its pin number)]
        self.ties: dict = {}        # chip key -> [(crystal key, {the chip's pin number: the crystal's})] to be drawn at it
        self._ties: dict = {}
        self._alone: dict = {}
        self._shapes: dict = {}
        self._lines: dict = {}
        self._signs: dict = {}

    # ------------------------------------------------------------------ parts by the way they face
    def shape(self, part, rot, mirror=None) -> Shape:
        k = (part.key, rot, mirror)
        if k not in self._shapes:
            on = {n: net for n in part.geom(rot, mirror) if (net := self.on.get(f"{part.ref}.{n}") or self.rail.get(f"{part.ref}.{n}"))}
            self._shapes[k] = Shape(part, rot, mirror, on)
        return self._shapes[k]

    def forget(self, part) -> None:
        """The part is drawn another way now."""
        self._shapes = {k: v for k, v in self._shapes.items() if k[0] != part.key}

    def wants(self, part) -> list:
        """How much more room each gap between a part's neighbouring pins would need for what they carry to stand right by
        them: [(axis of the symbol's own drawing, from, to, mm)]."""
        sh = self.shape(part, part.rot, part.mirror)
        lib = {p["number"]: p for p in part.libpins}
        out = []
        sides: dict = {}
        for st in self.stems(sh, together=False):
            sides.setdefault(st["out"], []).append(st)
        for o, row in sides.items():
            last = None
            for st in row:
                before, after = self.takes(part, st)
                if last and not (o[0] and last[0]["net"] == st["net"]):
                    a, b = lib[last[0]["pins"][-1]], lib[st["pins"][0]]
                    apart = abs(st["at"][0][1] - last[0]["at"][-1][1]) + abs(st["at"][0][0] - last[0]["at"][-1][0])
                    want = last[1] + before + self.sp.text_clearance - apart
                    axis = "y" if round(a["angle"]) % 180 == 0 else "x"
                    if want > 0:
                        out.append((axis, *sorted((a[axis], b[axis])), want))
                last = (st, after)
        return out

    def takes(self, part, st) -> tuple:
        """The room what a pin carries takes before and after the pin along its side (up and down for a level pin, left and
        right for an upright one)."""
        hung = [x for n in st["pins"] for x in self.hung.get((part.key, n), ())]
        level = st["out"][1] == 0
        if st["net"] is None:
            return 0.7, 0.7
        if not hung and not st["rail"]:
            return 1.2, 1.2
        try:
            d = st["out"][0] or 1
            piece, arrive, *_ = (self.rail_line(st["net"], hung, d) if st["rail"] and hung else self.sign(st["net"])
                                 if st["rail"] else self.line(st["net"], hung, d, True))
        except NoRoom:
            return 12 * G, 12 * G
        l, t, r, b = piece.extent()
        if level:
            up, down = max(1.2, -t), max(1.2, b)
            if not hung:                # a sign hangs from the end of the wire, a cell under it (over it)
                up, down = (up, down + G) if self.signs[st["net"]][2] else (up + G, down)
            return up, down
        if not hung and arrive != st["out"]:    # a ground on top of a part: out, aside and back
            return r, 3 * G + r - l
        return max(0.7, -l), max(0.7, r + G)        # up from the pin, and one cell aside to come to it

    def turned(self, part, pin: str, out: tuple) -> Shape:
        """The part turned so that `pin` faces `out`, standing as in its library where that will do."""
        for rot in (0, 180, 90, 270):
            sh = self.shape(part, rot)
            if sh.pins[pin][2] == out:
                return sh
        raise ValueError(f"{part.ref} can't be turned so that pin {pin} faces {out}")

    def far(self, part, pin: str) -> str | None:
        """The pin at the other end of a two-ended part."""
        x, y, _ = part.geom(0, None)[pin]
        return next((n for n, (a, b, _) in part.geom(0, None).items() if (a, b) != (x, y)), None)

    # ------------------------------------------------------------------ is there room
    def closed(self, base: Drawing, piece: Drawing, frame, skip=()) -> np.ndarray:
        """[j][i] True where `piece`, its root on cell (x0 + i, y0 + j) of the frame (x0, y0, w, h), would come too near
        something of `base` (but for the boxes `skip`)."""
        x0, y0, w, h = frame
        mark = np.zeros((h + 1, w + 1), dtype=np.int32)
        P, K, N = base.arrays()
        keep = np.ones(len(P), dtype=bool)
        keep[list(skip)] = False
        P, K, N = P[keep], K[keep], N[keep]
        if len(P):
            for box, k, net in zip(piece.box, piece.kind, piece.net):
                g = self.gaps[k][K]
                gx, gy = g[:, 0], g[:, 1]
                if k % UPRIGHT == WIRE and net is not None:
                    own = (K % UPRIGHT == WIRE) & (N == hash(net))
                    gx, gy = np.where(own, G, gx), np.where(own, G, gy)
                self.shade(mark, P, gx, gy, box, frame)
        return mark.cumsum(0).cumsum(1)[:h, :w] > 0

    @staticmethod
    def shade(mark, P, gx, gy, box, frame) -> None:
        """Mark the cells where `box`, moved there, would be nearer to one of the boxes P than its gap."""
        x0, y0, w, h = frame
        l, t, r, b = box
        e = 1e-6
        i0 = np.maximum(np.floor((P[:, 0] - gx + e - r) / G).astype(int) + 1 - x0, 0)
        i1 = np.minimum(np.ceil((P[:, 2] + gx - e - l) / G).astype(int) - 1 - x0, w - 1)
        j0 = np.maximum(np.floor((P[:, 1] - gy + e - b) / G).astype(int) + 1 - y0, 0)
        j1 = np.minimum(np.ceil((P[:, 3] + gy - e - t) / G).astype(int) - 1 - y0, h - 1)
        ok = (i0 <= i1) & (j0 <= j1)
        i0, i1, j0, j1 = i0[ok], i1[ok] + 1, j0[ok], j1[ok] + 1
        np.add.at(mark, (j0, i0), 1)
        np.add.at(mark, (j0, i1), -1)
        np.add.at(mark, (j1, i0), -1)
        np.add.at(mark, (j1, i1), 1)

    def walls(self, base: Drawing, net, frame, touch=(), gone=()) -> tuple:
        """([j][i], [j][i]) True where a wire of `net` running level, or upright, may not go: nearer than its gap to
        something of `base`. Of the boxes `touch` (what it starts from) only the cells they lie on are barred, and their
        part's body a little round it."""
        w, h = frame[2:]
        P, K, N = base.arrays()
        out = []
        for run in (WIRE, WIRE + UPRIGHT):
            mark = np.zeros((h + 1, w + 1), dtype=np.int32)
            if len(P):
                g = self.gaps[run][K]
                own = (K % UPRIGHT == WIRE) & (N == hash(net))
                gx, gy = np.where(own, G, g[:, 0]), np.where(own, G, g[:, 1])
                mine = np.zeros(len(P), dtype=bool)
                mine[list(touch)] = True
                near = np.where(K == BODY, G * 0.4, 0.01)
                gx, gy = np.where(mine, near, gx), np.where(mine, near, gy)
                keep = ~(mine & np.isin(K % UPRIGHT, (LABEL, NUM)))
                keep[list(gone)] = False
                self.shade(mark, P[keep], gx[keep], gy[keep], (0.0, 0.0, 0.0, 0.0), frame)
            out.append(mark.cumsum(0).cumsum(1)[:h, :w] > 0)
        return tuple(out)

    def tight(self, base: Drawing, piece: Drawing, at, skip=()) -> bool:
        """`piece` with its root at the point `at` comes too near something of `base`."""
        return bool(self.closed(base, piece, (round(at[0] / G), round(at[1] / G), 1, 1), skip)[0, 0])

    def kept_off(self, base: Drawing, net, skip=()) -> tuple[list, list]:
        """The boxes of `base`, each with its gap round it, that a level wire of `net` may not enter, and those for an upright one."""
        P, K, N = base.arrays()
        if not len(P):
            return [], []
        own = (K % UPRIGHT == WIRE) & (N == hash(net))
        keep = np.ones(len(P), dtype=bool)
        body = np.zeros(len(P), dtype=bool)
        if len(skip):               # its own pin and name may be touched; its own part, not gone over
            keep[list(skip)] = False
            body = (K == BODY) & ~keep
            keep |= body
        out = []
        for kind in (WIRE, WIRE + UPRIGHT):
            g = self.gaps[kind][K]
            gx, gy = (np.where(body, G * 0.4, np.where(own, G, g[:, i])) - 1e-6 for i in (0, 1))
            out.append(np.stack([P[:, 0] - gx, P[:, 1] - gy, P[:, 2] + gx, P[:, 3] + gy], axis=1)[keep].tolist())
        return tuple(out)

    def clear(self, base: Drawing, pts, net, skip=()) -> bool:
        """A wire through these corners keeps its gap from everything of `base` but the boxes `skip`."""
        return self.passes(self.kept_off(base, net, skip), pts)

    @staticmethod
    def passes(off: tuple[list, list], pts) -> bool:
        """A wire through these corners stays out of the boxes of `kept_off`."""
        for a, b in zip(pts, pts[1:]):
            l, r = (a[0], b[0]) if a[0] < b[0] else (b[0], a[0])
            t, o = (a[1], b[1]) if a[1] < b[1] else (b[1], a[1])
            for x0, y0, x1, y1 in off[a[1] != b[1]]:
                if x0 < r and x1 > l and y0 < o and y1 > t:
                    return False
        return True

    # ------------------------------------------------------------------ joining a piece to a point
    def join(self, base: Drawing, starts, net, pieces, reach, least=None, hold=None):
        """The cheapest way to add one of `pieces` [(drawing, arrive, cost, the boxes at its root)] to `base`, wired to one
        of `starts` [(point, outward, boxes it may touch, cost)]: (cost, piece, corner points) or None. The wire leaves a
        start along its outward way for `least` cells, comes to the piece along the piece's `arrive`, and is the shortest
        there is, a turn costing TURN cells. hold(piece, frame): the cells where a piece may
        not have its root for another reason, as `closed`."""
        nx, ny = reach
        least = self.lane if least is None else least
        spots = [(round(p[0] / G), round(p[1] / G)) for p, *_ in starts]
        x0, y0 = min(c[0] for c in spots) - nx, min(c[1] for c in spots) - ny
        frame = (x0, y0, max(c[0] for c in spots) + nx - x0 + 1, max(c[1] for c in spots) + ny - y0 + 1)
        w, h = frame[2:]
        walls = [m.tolist() for m in self.walls(base, net, frame, {i for s in starts for i in s[2]})]
        shut = [self.closed(base, piece, frame) for piece, *_ in pieces]
        if hold:
            shut = [no | hold(piece, frame) for no, (piece, *_) in zip(shut, pieces)]
        if all(no.all() for no in shut):
            return None
        # a piece that not even the last cell of a wire gets to, past its own boxes, is out of reach from everywhere
        off = [self.kept_off(piece, net, root) for piece, _, _, root in pieces]
        shut = [[[True] * w] * h if least and not self.passes(o, [(-a[0] * G, -a[1] * G), (0.0, 0.0)]) else no.tolist()
                for no, o, (_, a, *_) in zip(shut, off, pieces)]
        if all(all(map(all, no)) for no in shut):
            return None
        cheap = min(p[2] for p in pieces)
        heap, bends, best, seen, n = [], {}, None, {}, 0     # bends: state -> (its last corner, that corner's own bends)
        for (p, o, _, c0), (cx, cy) in zip(starts, spots):
            run = [(cx - x0 + o[0] * k, cy - y0 + o[1] * k) for k in range(least + 1)]
            wall = walls[o[0] == 0]
            if all(0 <= i < w and 0 <= j < h and not wall[j][i] for i, j in run[1:]):
                q = (*run[-1], o)
                if c0 + least < seen.get(q, 1e9):
                    seen[q] = c0 + least
                    bends[q] = ((cx - x0, cy - y0), None)
                    heapq.heappush(heap, (c0 + least, n, q))
                    n += 1
        while heap:
            c, _, q = heapq.heappop(heap)
            if best and c + cheap >= best[0]:
                break
            if c > seen[q]:
                continue
            i, j, o = q
            for m, ((piece, arrive, c1, root), no) in enumerate(zip(pieces, shut)):
                if arrive == o and not no[j][i] and (best is None or c + c1 < best[0]):
                    pts = [(round((a + x0) * G, 4), round((b + y0) * G, 4)) for a, b in self.trail(bends[q], (i, j))]
                    if self.passes(off[m], [(u - pts[-1][0], v - pts[-1][1]) for u, v in pts]):
                        best = (c + c1, (piece, arrive, c1, root), pts)
            for t in ((o, 0), ((o[1], o[0]), TURN), ((-o[1], -o[0]), TURN)):
                (dx, dy), extra = t
                a, b = i + dx, j + dy
                wall = walls[dx == 0]
                if 0 <= a < w and 0 <= b < h and not wall[b][a] and not (extra and wall[j][i]):
                    k = (a, b, (dx, dy))
                    if c + 1 + extra < seen.get(k, 1e9):
                        seen[k] = c + 1 + extra
                        bends[k] = ((i, j), bends[q]) if extra else bends[q]
                        heapq.heappush(heap, (c + 1 + extra, n, k))
                        n += 1
        return best

    @staticmethod
    def trail(bend, end) -> list:
        """The corner cells of a way that ended at a cell, from its bends."""
        way = [end]
        while bend:
            at, bend = bend
            if at != way[-1]:
                way.append(at)
        return way[::-1]

    def fasten(self, base: Drawing, starts, net, pieces, reach=REACH, least=None, hold=None):
        """join, then draw it. Returns (cost, new wires' boxes, where the piece's boxes start) or None."""
        for r in reach:
            hit = self.join(base, starts, net, pieces, r, least, hold)
            if hit:
                cost, (piece, *_), pts = hit
                wires = base.path(pts, net)
                return cost, wires, base.add(piece, *pts[-1])
        return None

    # ------------------------------------------------------------------ the pieces
    def sign(self, rail) -> tuple:
        """A rail's power symbol, its pin at the root: (drawing, the way a wire comes to it, 0, boxes at the root)."""
        if rail in self._signs:
            return self._signs[rail]
        lib, value, down = self.signs[rail][:3]
        d = Drawing()
        pts = [SC._xform(px, py, 0, 0, 0, None) for box in R._shape_boxes(lib, 1) for px, py in box]
        d.signs.append((rail, 0.0, 0.0))
        root = []
        if pts:
            root.append(d.take((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts),
                                max(p[1] for p in pts)), SIGN))
        at = next((S.first(p, "at") for p in S.find(lib, "property") if p[1] == "Value" and not T.hidden(p)), None)
        if at is not None:
            d.take(T.field_box(value, *SC._xform(float(at[1]), float(at[2]), 0, 0, 0, None)), TEXT)
        self._signs[rail] = d, (0, 1) if down else (0, -1), 0, root
        return self._signs[rail]

    def fed(self, pin) -> Drawing:
        """A PWR_FLAG for this pin's net, on a wire with the net's own sign or name."""
        d = Drawing()
        rail = self.rail.get(pin)
        net = rail or self.on[pin]
        d.add(self.sign(FED)[0], 0.0, 0.0)
        down = rail and self.signs[rail][2]
        self.fasten(d, [((0.0, 0.0), (0, 1) if down else (1, 0), self.touching(d, (0.0, 0.0)), 0)], net,
                    [self.sign(rail) if rail else self.flag(net, (1, 0))])
        return d

    def way_out(self, pin, text, kind, shape) -> Drawing:
        """A further label that takes this pin's net to other sheets, on a wire with the net's own sign or name."""
        d = Drawing()
        rail = self.rail.get(pin)
        net = rail or self.on[pin]
        d.label(kind, text, 0.0, 0.0, 180, shape, net)
        self.fasten(d, [((0.0, 0.0), (1, 0), self.touching(d, (0.0, 0.0)), 0)], net, [self.sign(rail) if rail else self.flag(net, (1, 0))])
        return d

    def flag(self, net, out) -> tuple:
        """A net's name at the end of its wire, reading along `out`."""
        kind, text, shape = self.port.get(net, ("local", net, ""))
        d = Drawing()
        return d, out, 0, [d.label(kind, text, 0.0, 0.0, SC._DIR_ANGLE[out], shape, net)]

    def lying(self, part, pin, d) -> tuple:
        """A two-ended part drawn along the line, `pin` at the root and the rest away along d (+1 right, -1 left):
        (drawing, far pin's place, boxes at the root, boxes at the far pin)."""
        sh = self.turned(part, pin, (-d, 0))
        x0, y0, _ = sh.pins[pin]
        out = Drawing()
        l, t, r, b = sh.body
        cx, g = (l + r) / 2, self.sp.text_clearance * 0.6 + T.height() / 2
        spots = {n: (_half(cx - x0), v - y0) for n, v in (("Reference", t - g), ("Value", b + g)) if self.text(part, n)}
        own = sh.draw(out, -x0, -y0, spots)
        f = self.far(part, pin)
        x1, y1, _ = sh.pins[f] if f else (x0, y0, None)
        return out, (round(x1 - x0, 4), round(y1 - y0, 4)), own.get(pin, []), own.get(f, [])

    def standing(self, part, pin, down, side) -> tuple:
        """A two-ended (or one-pin) part drawn upright, `pin` at the root, the rest below it (or above); its texts on
        `side`. As `lying`."""
        sh = self.turned(part, pin, (0, -1) if down else (0, 1))
        x0, y0, _ = sh.pins[pin]
        out = Drawing()
        l, t, r, b = sh.body
        names = [n for n in ("Reference", "Value") if self.text(part, n)]
        cy, rows = (t + b) / 2, (-G, G) if len(names) == 2 else (0.0,)
        spots = {}
        for n, dy in zip(names, rows):
            w = T.width(self.text(part, n)) / 2 + self.sp.text_clearance * 0.75
            spots[n] = (round((r + w if side > 0 else l - w) - x0, 4), round(cy + dy - y0, 4))
        own = sh.draw(out, -x0, -y0, spots)
        f = self.far(part, pin)
        x1, y1, _ = sh.pins[f] if f else (x0, y0, None)
        return out, (round(x1 - x0, 4), round(y1 - y0, 4)), own.get(pin, []), own.get(f, [])

    @staticmethod
    def text(part, name) -> str:
        return part.ref if name == "Reference" else part.value

    def role(self, key, pin) -> str:
        """How a satellite hung by `pin` is drawn: 'down' to ground, 'up' to a supply (or a lone pin), else 'along'."""
        part = self.by_key[key]
        f = self.far(part, pin)
        if f is None:
            return "up"
        rail = self.rail.get(f"{part.ref}.{f}")
        if rail is None:            # a ground of its own (a chip's filtered or private one) hangs like any other
            net = self.on.get(f"{part.ref}.{f}")
            return "down" if net and _is_ground_net(net) and not self.hung.get((key, f)) else "along"
        return "down" if self.signs[rail][2] else "up"

    def upright(self, key, pin, role) -> list:
        """The ways to draw a part between its line and a rail: [(drawing, arrive, cost, boxes at the root)]."""
        part = self.by_key[key]
        down = role == "down"
        out = []
        for side in (1, -1):
            d, at, root, end = self.standing(part, pin, down, side)
            f = self.far(part, pin)
            rail = self.rail.get(f"{part.ref}.{f}") if f else None
            net = rail or f and self.on.get(f"{part.ref}.{f}")
            way = (0, 1) if down else (0, -1)
            if net and not self.fasten(d, [(at, way, end, 0)], net, [self.sign(rail) if rail else self.flag(net, way)],
                                       ((0, 12),), 1):
                continue
            out.append((d, (0, 1) if down else (0, -1), 0 if side > 0 else 1, root))
        if not out:
            raise NoRoom(f"no room for the sign of {part.ref}")
        # a part drawn past its own pin's end (an LED's arrows), or with its names too near the line for the gap asked for,
        # stands off it on a short wire
        def near(d, kind):
            return min(((b[1] if down else -b[3]) for b, k in zip(d.box, d.kind) if k == kind), default=1e9)
        for d, way, c, root in list(out):
            short = self.sp.text_clearance - near(d, TEXT)
            past = near(d, BODY) < 0.5
            if short < 1e-6 and not past:
                continue
            o = Drawing()
            k = max(2, math.ceil(short / G - 1e-6)) * (G if down else -G)
            net = self.on.get(f"{part.ref}.{pin}") or self.rail.get(f"{part.ref}.{pin}")
            i = o.wire((0.0, 0.0), (0.0, k), net)
            o.add(d, 0.0, k)
            if short >= 1e-6:
                out.remove((d, way, c, root))
            out.append((o, way, c, [i]))
        return out

    def covers(self, key, pin) -> set:
        """The pins drawn on the far net of the satellite `key` hung by `pin`: its own and those hung on it there."""
        part = self.by_key[key]
        f = self.far(part, pin)
        return {f"{part.ref}.{f}"} | {f"{self.by_key[k].ref}.{n}" for k, n in self.hung.get((key, f), ())}

    def carried(self, key, pin, d) -> tuple:
        """A series part and all that follows it, going away along d: (drawing, arrive, cost, boxes at the root)."""
        part = self.by_key[key]
        out, at, root, end = self.lying(part, pin, d)
        f = self.far(part, pin)
        q = f"{part.ref}.{f}"
        start = [(at, (d, 0), end, 0)]
        if q in self.nc:
            self.cross(out, at)
        elif q in self.rail:        # both ends on rails, or a part hung sideways: its own sign
            if not self.fasten(out, start, self.rail[q], [self.sign(self.rail[q])]):
                raise NoRoom(f"no room for the {self.rail[q]} sign at {q}")
        elif q in self.on:
            net = self.on[q]
            whole = self.covers(key, pin) >= set(self.nets[net])
            piece = self.line(net, self.hung.get((key, f), []), d, not whole)
            if piece and not self.fasten(out, start, net, [piece]):
                raise NoRoom(f"no room for {net} at {q}")
        return out, (d, 0), 0, root

    def between(self, key, pa, pb, d) -> list:
        """A crystal standing between two lines that go away along d, its pin `pa` on the upper one and `pb` on the lower,
        with what hangs on it: [(drawing with the upper line's start at the root, how far below it the lower one starts)],
        the narrowest first. The lower line's parts hang nearer than the upper one's, so that nothing crosses."""
        k = (key, pa, pb, d)
        if k not in self._ties:
            part = self.by_key[key]
            out = []
            for rot in (0, 90, 180, 270):
                for mirror in (None, "y"):
                    sh = self.shape(part, rot, mirror)
                    if sh.pins[pa][2] == (0, -1) and sh.pins[pb][2] == (0, 1) and sh.pins[pa][0] == sh.pins[pb][0]:
                        span = round((sh.pins[pb][1] - sh.pins[pa][1]) / G)
                        for extra in range(0, 25):      # the least room between the lines that will do
                            got = self.stood_between(sh, pa, pb, d, span, extra)
                            if got:
                                l, t, r, b = got.extent()
                                out.append((r - l + b - t, len(out), got, round((span + extra) * G, 4)))
                                break
            self._ties[k] = [x[2:] for x in sorted(out)]
        return self._ties[k]

    def stood_between(self, sh, pa, pb, d, span, extra) -> Drawing | None:
        part = sh.part
        low = (span + extra) * G
        nets = [self.on[f"{part.ref}.{n}"] for n in (pa, pb)]
        core = Drawing()                # the crystal, its legs to both lines and what its other pins carry; root on the upper line
        x0, y0, _ = sh.pins[pa]
        top = extra // 2 * G
        own = sh.draw(core, -x0, top - y0, {n: (round(x - x0, 4), round(y + top - y0, 4)) for n, (x, y) in self.head_texts(sh).items()})
        legs = [core.wire((0.0, 0.0), (0.0, top), nets[0])] if top else own[pa][-2:]
        feet = [core.wire((0.0, round(top + span * G, 4)), (0.0, low), nets[1])] if top + span * G < low - 0.01 else own[pb][-2:]
        try:
            for st in self.stems(sh):
                if set(st["pins"]) & {pa, pb}:
                    continue
                at = [(round(x - x0, 4), round(y + top - y0, 4)) for x, y in st["at"]]
                if st["net"] is None:
                    self.cross(core, at[0])
                    continue
                touch = [i for n in st["pins"] for i in own.get(n, ())]
                if st["rail"]:
                    self.sign_it(core, {**st, "at": at}, at, touch, [])
                else:
                    self.name_it(core, {**st, "at": at}, at, touch)
        except NoRoom:
            return None
        l, t, r, b = core.extent()
        if t < -G or b > low + G:       # it reaches over the lines
            return None
        rows = (0.0, low)
        out = Drawing()
        first = 2                       # a wire comes to a line's start: that keeps clear of the pins further on
        for net, y in zip(nets, rows):
            whole = {q for q in self.nets[net] if S.ref_pin(q)[0] in {part.ref, *(self.by_key[s].ref for (h, _), v in
                                                                                    self.hung.items() if h == part.key for s, _ in v)}}
            if net in self.names or len(self.nets[net]) - len(whole) > 1:
                out.label("local", net, 0.0, y, 0 if d > 0 else 180, "", net)
                first = max(first, math.ceil((T.width(net) + 0.2 + self.sp.text_clearance) / G))
        for c in range(first, first + 12):
            x = round(d * c * G, 4)
            if not self.tight(out, core, (x, 0.0)) and self.clear(core, [(-x, 0.0), (0.0, 0.0)], nets[0], legs) and \
                    self.clear(core, [(-x, low), (0.0, low)], nets[1], feet):
                break
        else:
            return None
        for net, y in zip(nets, rows):
            out.wire((0.0, y), (x, y), net)
        out.add(core, x, 0.0)
        for net, y, n in ((nets[1], low, pb), (nets[0], 0.0, pa)):
            end = c
            for k, q in self.hung.get((part.key, n), ()):
                try:
                    ways = self.upright(k, q, "down")
                except NoRoom:
                    return None
                for u in range(end + (end > c), end + 40):
                    pt, last = (round(d * u * G, 4), y), (round(d * end * G, 4), y)
                    piece = next((w for w, _, _, root in ways if not self.tight(out, w, pt, self.touching(out, pt)) and (
                        u == end or self.clear(out, [last, pt], net, self.touching(out, last, True))) and self.clear(
                            w, [(last[0] - pt[0] - d * G, 0.0), (0.0, 0.0)], net, root)), None)
                    if piece:
                        break
                else:
                    return None
                if u > end:
                    out.wire(last, pt, net)
                out.add(piece, *pt)
                end = u
        if not all(self.clear(out, [(-d * self.lane * G, y), (0.0, y)], net, self.touching(out, (0.0, y))) for net, y in zip(nets, rows)):
            return None
        return out

    def tie(self, d, anchor, tied, ends) -> float | None:
        """Draw a crystal at the two pins of `anchor` it belongs to; ends: {pin: (its place, boxes it may touch)}. The cost,
        or None where it has no room. Both wires go straight out and may step up or down once."""
        key, pins = tied
        a, b = sorted(ends, key=lambda n: ends[n][0][1])
        (pt, ta), (pb, tb) = ends[a], ends[b]
        way = self.shape(anchor, anchor.rot, anchor.mirror).pins[a][2][0]
        nets = [self.on[f"{anchor.ref}.{n}"] for n in (a, b)]
        apart = round((pb[1] - pt[1]) / G)
        best = None
        nx, ny = REACH[0]
        x0, y0 = round(pt[0] / G) - (0 if way > 0 else nx), round(pt[1] / G) - ny
        frame = (x0, y0, nx + 1, 2 * ny + apart + 1)
        rows, cols = [], []             # how many barred cells there are up to each, along the rows and down the columns
        for net, touch in zip(nets, (ta, tb)):
            level, upright = self.walls(d, net, frame, touch)
            rows.append(np.pad(level.cumsum(1), ((0, 0), (1, 0))).tolist())
            cols.append(np.pad(upright.cumsum(0), ((1, 0), (0, 0))).tolist())
        first = 0 if way > 0 else nx    # the pins' column

        def ways(n, j0, j1, i1):
            """The corners of a wire from the pin in row j0 to column i1 of row j1, in cells, the step near the pin first."""
            row, col = rows[n], cols[n]
            for s in range(self.lane, abs(i1 - first)) if j0 != j1 else (0,):
                c = first + way * s
                a, b = sorted((first + way, c)) if s else (0, -1)
                e, f = sorted((c if s else first + way, i1))
                u, v = sorted((j0, j1))
                if (b < a or row[j0][b + 1] == row[j0][a]) and row[j1][f + 1] == row[j1][e] and (
                        not s or col[v + 1][c] == col[u][c]):
                    yield [(first, j0), (c, j0), (c, j1), (i1, j1)] if s else [(first, j0), (i1, j1)]
        for piece, low in self.between(key, pins[a], pins[b], way):
            low = round(low / G)
            if low < apart:             # its lines are nearer to one another than the pins: no way to draw it yet
                continue
            up = low - apart            # rows its upper line may stand over the pin's, as the lower one steps down less
            open_ = ~self.closed(d, piece, (x0, y0 + ny - up, nx + 1, up + 1))
            spots = sorted((abs(i - first) + TURN * ((j != up) + (j != 0)), int(j), int(i)) for j, i in zip(*np.nonzero(open_))
                           if abs(i - first) > self.lane)
            for cost, j, i in spots:
                if best and cost >= best[0]:
                    break
                top = ny - up + j
                x, y = (x0 + i) * G, (y0 + top) * G
                runs = []
                for n, (j0, j1) in enumerate(((ny, top), (ny + apart, top + low))):
                    for way_ in ways(n, j0, j1, i):
                        path = [(round((u + x0) * G, 4), round((v + y0) * G, 4)) for u, v in way_]
                        if self.clear(piece, [(u - x, v - y) for u, v in path], nets[n],
                                      self.touching(piece, (0.0, round((j1 - top) * G, 4)))):
                            runs.append((path, nets[n]))
                            break
                    else:
                        break
                if len(runs) == 2:
                    best = (cost, piece, (round(x, 4), round(y, 4)), runs)
                    break
        if not best:
            return None
        for path, net in best[3]:
            d.path(path, net)
        d.add(best[1], *best[2])
        return best[0]

    def on_its_own(self, key) -> Drawing:
        """A head's block drawn by itself, once."""
        if key not in self._alone:
            self._alone[key] = best_block(self, self.by_key[key])[0]
        return self._alone[key]

    def by_themselves(self, st, hung) -> list:
        """What should hang on a stem, drawn away from it: on a line of the net's own, or each part alone with names at its pins."""
        try:
            return [(self.rail_line(st["net"], hung, 1) if st["rail"] else self.line(st["net"], hung, 1, True))[0]]
        except NoRoom:
            return [self.on_its_own(k) for k, _ in hung]

    @staticmethod
    def cross(d: Drawing, at):
        d.nc.append(at)
        d.take((at[0] - 0.7, at[1] - 0.7, at[0] + 0.7, at[1] + 0.7), SIGN)

    def line(self, net, hung, d, tell, sign=False) -> tuple | None:
        """drawn_line, each drawn once."""
        k = (net, tuple(hung), d, tell, sign)
        if k not in self._lines:
            try:
                self._lines[k] = self.drawn_line(net, hung, d, tell, self.sign(net) if sign else None)
            except NoRoom as e:
                self._lines[k] = e
        if isinstance(self._lines[k], NoRoom):
            raise self._lines[k]
        return self._lines[k]

    def drawn_line(self, net, hung, d, tell, sign=None) -> tuple | None:
        """A net going away along d from its root, with the satellites `hung` [(key, pin)] on it, ending in its name when
        `tell` (it goes on elsewhere; None: the name stands on another line of it, and never here). sign: a power sign
        that stands on it. None when there is nothing to draw."""
        flagged = net in self.port and tell is not None
        named = flagged or net in self.names and tell is not None
        if not hung:
            return self.flag(net, (d, 0)) if tell or named else None
        out = Drawing()
        roles = [(self.role(k, n), k, n) for k, n in hung]
        root: list = []
        end = 0
        first = self.lane
        if not flagged and (tell or named):     # its name stands on the first stretch of the line
            root.append(out.label("local", net, 0.0, 0.0, 0 if d > 0 else 180, "", net))
            first = math.ceil((T.width(net) + 0.2 + self.sp.text_clearance) / G)
        run = None

        def grow(to):
            nonlocal end, run
            if to > end:
                i = out.wire((round(d * end * G, 4), 0.0), (round(d * to * G, 4), 0.0), net)
                if end == 0:
                    root.append(i)
                end = to
        up_down = sorted((x for x in roles if x[0] != "along"), key=lambda x: x[0])
        if sign:
            up_down.insert(0, ("up" if sign[1][1] < 0 else "down", None, None))
        along = [x for x in roles if x[0] == "along"]
        # first those that hang and stand, then the one in line or the name, then those that branch off before all these
        main = None
        if along and not flagged:
            main = max(along, key=lambda x: self.depth(x[1], x[2]))
            along = [x for x in along if x is not main]
        low = {1: first + (3 + len(along) if along else 0), -1: first + (3 + len(along) if along else 0)}
        for role, k, n in up_down:
            s = 1 if role == "down" else -1
            put = None
            for u in range(max(1 if k else 0, low[s]), 200):
                pt = (round(d * u * G, 4), 0.0)
                probe = [((0.0, 0.0), pt)] if u > end else []
                for piece, _, _, rt in self.upright(k, n, role) if k else [sign]:
                    if self.tight(out, piece, pt, [i for i in self.touching(out, pt) if out.kind[i] % UPRIGHT != LABEL]):
                        continue
                    if probe and not self.clear(out, [(round(d * end * G, 4), 0.0), pt], net,
                                                self.touching(out, (round(d * end * G, 4), 0.0), True)):
                        continue
                    if not self.clear(piece, [(-pt[0] , 0.0), (0.0, 0.0)], net, rt):
                        continue
                    put = (u, piece)
                    break
                if put:
                    break
            if not put:
                raise NoRoom(f"no room for {k[0] if k else 'the sign'} on {net}")
            u, piece = put
            grow(u)
            at = out.add(piece, round(d * u * G, 4), 0.0)
            if u == 0:
                root += [at + i for i in range(len(piece.box))]
            low[s] = u + (1 if k else 0)
        if along:
            grow(first + len(along))
        tail = (round(d * end * G, 4), 0.0)
        if main:
            grow(max(end, first - self.lane))
            tail = (round(d * end * G, 4), 0.0)
            got = self.straight_on(out, tail, net, [self.carried(main[1], main[2], d)], d, root if end == 0 else None)
            if not got:
                raise NoRoom(f"no room for {main[1][0]}")
            if end == 0:
                root += got
        if flagged:
            got = self.straight_on(out, tail, net, [self.flag(net, (d, 0))], d, None)
            if not got:
                raise NoRoom(f"no room for the name {net}")
            if end == 0:
                root += got
        for m, (role, k, n) in enumerate(along):     # those that branch off, the furthest first: the next goes round it
            pt = (round(d * (first + len(along) - 1 - m) * G, 4), 0.0)
            touch = self.touching(out, pt, True)
            got = self.fasten(out, [(pt, (0, 1), touch, 0), (pt, (0, -1), touch, 1)], net, [self.carried(k, n, d)])
            if not got:
                raise NoRoom(f"no room for {k[0]} on {net}")
        return out, (d, 0), 0, root

    def straight_on(self, out, tail, net, pieces, d, _root):
        got = self.fasten(out, [(tail, (d, 0), self.touching(out, tail, True), 0)], net, pieces, ((90, 0),))
        return got[1] if got else None

    @staticmethod
    def touching(d: Drawing, pt, bodies: bool = False) -> list:
        """The wires, pins and names of `d` that meet at this point; with `bodies`, the outlines of the pins' parts too (a
        wire that ends on a part's pin may come as near to its body as the pin is long)."""
        e = 0.01
        out = [i for i, (b, k) in enumerate(zip(d.box, d.kind))
               if k % UPRIGHT in (WIRE, LEAD, SIGN) and b[0] - e <= pt[0] <= b[2] + e and b[1] - e <= pt[1] <= b[3] + e] + \
            [i for i, (b, k) in enumerate(zip(d.box, d.kind)) if k % UPRIGHT == LABEL and
             b[0] - 0.4 <= pt[0] <= b[2] + 0.4 and b[1] - e <= pt[1] <= b[3] + 0.4]
        if bodies:
            owners = {d.net[i] for i in out if d.kind[i] % UPRIGHT == LEAD}
            out += [i for i, k in enumerate(d.kind) if k == BODY and d.net[i] in owners]
        return out

    def depth(self, key, pin) -> int:
        f = self.far(self.by_key[key], pin)
        return 1 + max((self.depth(k, n) for k, n in self.hung.get((key, f), ())), default=0)

    # ------------------------------------------------------------------ a block
    def head_texts(self, sh: Shape) -> dict:
        """Where a many-pinned part's Reference and Value go: over and under its body, or at a corner clear of pins."""
        l, t, r, b = sh.body
        side = self.sp.text_clearance * 0.75
        g = side + T.height() / 2
        taken = [q for _, q in sh.leads] + [q for _, q in sh.numbers]
        room, way = self.sp.text_clearance - 1e-6, self.lane * G
        ways = [(min(x, x + o[0] * way) - room, min(y, y + o[1] * way) - room, max(x, x + o[0] * way) + room,
                 max(y, y + o[1] * way) + room) for x, y, o in sh.pins.values()]       # each pin's wire goes out here
        out, done = {}, []
        for name in ("Reference", "Value"):
            text = self.text(sh.part, name)
            if not text:
                continue
            w = T.width(text) / 2
            rows = [t - g, t - g - 2 * G] if name == "Reference" else [b + g, b + g + 2 * G]
            rows += [t - g, t - g - 2 * G, b + g, b + g + 2 * G, b + g + 4 * G, t - g - 4 * G]
            for y in rows:
                hit = None
                for x in (*map(_half, ((l + r) / 2, l + w, r - w, r + w - 2 * G)), round(r + side + w + 0.05, 1),
                          round(l - side - w - 0.05, 1), round(r + room + w + 0.05, 1), round(l - room - w - 0.05, 1)):
                    box = T.field_box(text, x, _half(y))
                    big = (box[0] - side, box[1] - 0.3, box[2] + side, box[3] + 0.3)
                    if not any(big[0] < q[2] and q[0] < big[2] and big[1] < q[3] and q[1] < big[3] for q in taken + done) and \
                            not any(box[0] < q[2] and q[0] < box[2] and box[1] < q[3] and q[1] < box[3] for q in ways):
                        hit = (x, _half(y))
                        done.append(box)
                        break
                if hit:
                    break
            out[name] = hit or (_half(r + g + w), _half(t - g if name == "Reference" else b + g))
        return out

    def stems(self, sh: Shape, together: bool = True) -> list:
        """The part's pins by where a wire leaves them, neighbours on one net `together`: [{"net", "rail", "pins", "at"
        (their ends), "out" (the way they face)}]."""
        spots: dict = {}
        for n, (x, y, o) in sh.pins.items():
            spots.setdefault((x, y, o), []).append(n)
        sides: dict = {}
        for (x, y, o), ns in spots.items():
            sides.setdefault(o, []).append(((y if o[0] else x), (x, y), ns))
        out = []
        for o, row in sorted(sides.items()):
            row.sort()
            last = None
            for _, at, ns in row:
                q = f"{sh.part.ref}.{ns[0]}"
                net = next((self.rail.get(f"{sh.part.ref}.{n}") or self.on.get(f"{sh.part.ref}.{n}") for n in ns
                            if f"{sh.part.ref}.{n}" in self.rail or f"{sh.part.ref}.{n}" in self.on), None)
                if net is None:
                    if any(f"{sh.part.ref}.{n}" in self.nc for n in ns):
                        out.append({"net": None, "at": [at], "pins": ns, "out": o})
                        last = None
                    continue
                rail = q in self.rail or any(f"{sh.part.ref}.{n}" in self.rail for n in ns)
                if together and last and last["net"] == net and last["rail"] == rail and \
                        abs(at[0] - last["at"][-1][0]) + abs(at[1] - last["at"][-1][1]) <= 6 * G + 0.01 and \
                        (at[0] == last["at"][-1][0] or at[1] == last["at"][-1][1]):
                    last["at"].append(at)
                    last["pins"] += ns
                    continue
                last = {"net": net, "rail": rail, "at": [at], "pins": list(ns), "out": o}
                out.append(last)
        return out

    def block(self, anchor, order: int, bunch: int, early: bool = False, bare: bool = False) -> tuple:
        """The anchor with everything hung on it: (score, drawing, [pieces that found no room, drawn on their own]). bare: all
        of them on their own."""
        sh = self.shape(anchor, anchor.rot, anchor.mirror)
        d = Drawing()
        own = sh.draw(d, 0.0, 0.0, self.head_texts(sh))
        easy, hard, lost = [], [], []
        ties = [(tied, {}, {}) for tied in self.ties.get(anchor.key, ()) if not bare]
        if bare:
            lost += [self.on_its_own(tied[0]) for tied in self.ties.get(anchor.key, ())]
        for st in self.stems(sh):
            if st["net"] is None:
                self.cross(d, st["at"][0])
                continue
            hung = [x for n in st["pins"] for x in self.hung.get((anchor.key, n), ())]
            if bare:
                lost += [x for i in range(0, len(hung), bunch) for x in self.by_themselves(st, hung[i:i + bunch])]
                hung = []
            touch = [i for n in st["pins"] for i in own.get(n, ())]
            o, at = st["out"], st["at"]
            if len(at) > 1:             # neighbours on one net: joined a little way out, one wire goes on
                k = self.lane * G
                ends = [(round(x + o[0] * k, 4), round(y + o[1] * k, 4)) for x, y in at]
                for a, b in zip(at, ends):
                    touch.append(d.wire(a, b, st["net"]))
                touch.append(d.wire(ends[0], ends[-1], st["net"]))
                first = ends[0] if not (st["rail"] and self.signs[st["net"]][2]) else ends[-1]
                at = [first, ends[-1] if first == ends[0] else ends[0]]    # (from between them it would be a crossing)
            # the way out of it is kept until its own turn
            k = 2 * self.lane * G
            keep = d.wire(at[0], (at[0][0] + o[0] * k, at[0][1] + o[1] * k), f"\0{st['net']}")
            d.segs.pop()
            tied = next((x for x in ties if set(st["pins"]) & set(x[0][1])), None)
            if tied:
                tied[1][st["pins"][0]] = (at[0], touch)
                tied[2][st["pins"][0]] = (st, touch, at, keep)
            else:
                (hard if hung else easy).append((st, hung, touch, at, keep))
        total, tangled = 0.0, 0
        # names first (each straight out of its pin), then ground and supply signs, then all that carries parts
        easy.sort(key=lambda e: e[0]["rail"])
        names = [e for e in easy if not e[0]["rail"]]
        signs = [e for e in easy if e[0]["rail"]]
        for st, _, touch, at, keep in names:
            d.drop(keep)
            whole = {f"{anchor.ref}.{n}" for n in st["pins"]} >= set(self.nets[st["net"]])
            if whole and st["net"] not in self.names and st["net"] not in self.port:
                continue
            total += self.name_it(d, st, at, touch)
        size = {id(h): sum(self.depth(k, n) for k, n in h[1]) for h in hard}
        hard = [hard, hard[::-1], sorted(hard, key=lambda h: size[id(h)]), sorted(hard, key=lambda h: -size[id(h)]),
                sorted(hard, key=lambda h: (h[0]["rail"], size[id(h)]))][order]
        def put_signs():
            nonlocal total, tangled
            for st, _, touch, at, keep in signs:
                d.drop(keep)
                total += self.sign_it(d, st, at, touch, lost)
                tangled += self.tangled(d, st["net"], at)
        def put_ties():
            nonlocal total
            for tied, ends, stems in ties:
                for st, touch, at, keep in stems.values():
                    d.drop(keep)
                cost = self.tie(d, anchor, tied, ends)
                if cost is None:
                    lost.append(self.on_its_own(tied[0]))
                    cost = sum(self.name_it(d, st, at, touch) for st, touch, at, _ in stems.values())
                total += cost
        if early:
            put_signs()
        if order % 2:
            put_ties()
        for st, hung, touch, at, keep in hard:
            d.drop(keep)
            cost = self.carry(d, anchor, st, hung, touch, at, bunch, lost)
            tangled += self.tangled(d, st["net"], at) or cost > TANGLED
            total += cost
        if not order % 2:
            put_ties()
        if not early:
            put_signs()
        d.compact()
        l, t, r, b = d.extent()
        return (len(lost), self.strays(d), tangled, total + ((r - l) + (b - t)) / G / 4), d, lost

    def tangled(self, d, net, at, names=None) -> bool:
        """The wiring drawn from these points turns more often than the ends it joins excuse (the check's wire_bends).
        names: the labels that count as ends, when not all of the drawing's do."""
        mine = [d.box[i] for i in joined(d, net, at)]
        ends: dict = {}
        for l, t, r, b in mine:
            for p in ((round(l, 3), round(t, 3)), (round(r, 3), round(b, 3))):
                ends.setdefault(p, []).append(t == b)
        turns = sum(sorted(w) == [False, True] for w in ends.values())
        pts = {(round(x, 3), round(y, 3)) for x, y in d.pins.values()} | {(round(x, 3), round(y, 3)) for _, x, y in d.signs} | {
            (round(lb[2], 3), round(lb[3], 3)) for lb in (d.labels if names is None else names)}
        on = sum(any(l - 0.01 <= x <= r + 0.01 and t - 0.01 <= y <= b + 0.01 for l, t, r, b in mine) for x, y in pts)
        return turns > self.bends * max(1, on - 1)

    def starts(self, d, at, o, touch, net) -> list:
        """Where a wire of this net can leave from: its pins' way out, and the corners and ends of the wires drawn from
        them so far."""
        out = [(p, o, touch, 0 if i == 0 else 1) for i, p in enumerate(at)]
        seen = set(at)
        for i in sorted(joined(d, net, at)):
            l, t, r, b = d.box[i]
            for p in ((round(l, 4), round(t, 4)), (round(r, 4), round(b, 4))):
                if p not in seen and all(abs(v - snap(v)) < 1e-3 for v in p):       # (a pin between the grid lines is no start)
                    seen.add(p)
                    meet = self.touching(d, p, True)
                    taken = {w for j in meet if d.kind[j] % UPRIGHT in (WIRE, LEAD) for w in self.sides_of(d.box[j], p)}
                    out += [(p, w, meet, 2) for w in R.DIRS if w not in taken] if len(taken) < 3 else []
        return out

    @staticmethod
    def sides_of(box, p) -> list:
        """The ways a wire's box goes from a point on it."""
        l, t, r, b = box
        return [w for w, on in (((-1, 0), l < p[0] - 0.01), ((1, 0), r > p[0] + 0.01), ((0, -1), t < p[1] - 0.01),
                                ((0, 1), b > p[1] + 0.01)) if on]

    def name_it(self, d, st, at, touch) -> float:
        o, net = st["out"], st["net"]
        starts = [(p, o, touch, i) for i, p in enumerate(at)]
        ways = [(*self.flag(net, w)[:2], 0 if w == o else 4, self.flag(net, w)[3]) for w in (o, (o[1], o[0]), (-o[1], -o[0]))]
        got = self.fasten(d, starts, net, ways, least=min(self.lane, self.pin_min))
        if not got:
            raise NoRoom(f"no room for the name {net} at {self.by_key and st['pins'][0]}")
        return got[0]

    def sign_it(self, d, st, at, touch, lost) -> float:
        got = self.fasten(d, self.starts(d, at, st["out"], touch, st["net"]), st["net"], [self.sign(st["net"])], least=1)
        if not got:
            raise NoRoom(f"no room for the {st['net']} sign at pin {st['pins'][0]}")
        return got[0]

    def carry(self, d, anchor, st, hung, touch, at, bunch, lost) -> float:
        """A pin's net with parts on it. `bunch`: at most this many parts on one line."""
        o, net = st["out"], st["net"]
        ways = [o[0]] if o[0] else [1, -1]
        if not st["rail"]:
            here = {f"{anchor.ref}.{n}" for n in st["pins"]} | {f"{self.by_key[k].ref}.{n}" for k, n in hung}
            tell, total, told = not here >= set(self.nets[net]), 0.0, False
            for i in range(0, len(hung), bunch):
                some = hung[i:i + bunch]
                got = self.fasten_near(d, self.starts(d, at, o, touch, net) if told else [(p, o, touch, i) for i, p in
                                                                                          enumerate(at)],
                                       net, [self.line(net, some, w, None if told else tell) for w in ways], st, some)
                if got:
                    total += got[0]
                    told = True
                else:
                    lost += self.by_themselves(st, some)
            return total if told else total + self.name_it(d, st, at, touch)
        total, signed = 0.0, False
        for i in range(0, len(hung), bunch):
            some = hung[i:i + bunch]
            pieces = [self.rail_line(net, some, w, not signed) for w in ways]
            got = self.fasten_near(d, self.starts(d, at, o, touch, net), net, pieces, st, some)
            if got:
                total += got[0]
                signed = True
            else:
                lost += self.by_themselves(st, some)
        return total if signed else total + self.sign_it(d, st, at, touch, lost)

    def fasten_near(self, d, starts, net, pieces, st, some):
        """fasten, with the capacitors of `some` no further than decap_max from the pins they serve where that can be."""
        caps = [f"{self.by_key[k].ref}.{n}" for k, n in some if self.by_key[k].ref.startswith("C") and self.role(k, n) == "down"]

        def hold(piece, frame):
            x0, y0, w, h = frame
            xs, ys = (np.arange(w) + x0) * G, (np.arange(h) + y0)[:, None] * G
            far = np.zeros((h, w), dtype=bool)
            for c in caps:
                a, b = piece.pins[c]
                far |= np.min([abs(xs + a - u) + abs(ys + b - v) for u, v in st["at"]], axis=0) > self.decap_max + 0.01
            return far
        got = self.fasten(d, starts, net, pieces, REACH[:1], self.pin_min, hold) if caps else None
        return got or self.fasten(d, starts, net, pieces, least=self.pin_min)

    def rail_line(self, net, hung, d, sign=True) -> tuple:
        """Parts on a rail, the rail's sign standing (a ground's: hanging) on the line."""
        return self.line(net, hung, d, False, sign)

    def strays(self, d) -> int:
        """Capacitors further from the pin they serve than decap_max."""
        n = 0
        for (key, num), sats in self.hung.items():
            a = d.pins.get(f"{key[0]}.{num}")
            for k, q in sats:
                b = d.pins.get(f"{k[0]}.{q}")
                if a and b and k[0].startswith("C") and self.role(k, q) == "down":
                    n += abs(a[0] - b[0]) + abs(a[1] - b[1]) > self.decap_max
                    rail = self.rail.get(f"{k[0]}.{q}")
                    if rail is not None:        # its supply comes in from above, never from below
                        mine = joined(d, rail, [b])
                        ys = [y for r, x, y in d.signs if r == rail and any(
                            d.box[i][0] - 0.01 <= x <= d.box[i][2] + 0.01 and d.box[i][1] - 0.01 <= y <= d.box[i][3] + 0.01
                            for i in mine)]
                        n += bool(ys) and min(ys) > b[1] + 0.01
        return n


# ----------------------------------------------------------------------------- blocks on the page
def best_block(sheet: Sheet, anchor) -> tuple:
    """The part's block drawn in several orders, the best kept: the one that leaves nothing out, has no capacitor far from
    its pin and no tangle, then takes least wire and room. Where the part as it is allows no such block, it is drawn
    longer, with room between its pins for what they carry, by as little as will do."""
    anchor.stretch(())
    sheet.forget(anchor)
    best, why = tried(sheet, anchor)
    if best and not any(best[0][:3]) or best and anchor.units > 1:
        return best[1:3]
    wants = sheet.wants(anchor)
    seen = {(): 0}
    for wide, tall in STRETCH if anchor.units == 1 else ():
        cuts = least_cuts(wants, {"x": wide, "y": tall})
        if cuts in seen:
            continue
        seen[cuts] = 0
        anchor.stretch(cuts)
        sheet.forget(anchor)
        got, no = tried(sheet, anchor)
        why = why or no
        if got and (best is None or got[0][:3] < best[0][:3]):
            best = (*got, cuts)
        if best and not any(best[0][:3]):
            break
    for cuts in seen if best is None else ():        # too crowded for its parts: those stand on their own, joined to it by name
        anchor.stretch(cuts)
        sheet.forget(anchor)
        got, _ = tried(sheet, anchor, True)
        if got:
            best = (*got, cuts)
            break
    if best is None:
        raise why
    anchor.stretch(best[3] if len(best) > 3 else ())
    sheet.forget(anchor)
    return best[1:3]


def least_cuts(wants, share) -> tuple:
    """Where to put room into a symbol so that each stretch (axis, from, to, mm) of `wants` grows by its axis's share of what
    it wants, in steps of 2.54 mm, by the least in all: one cut serves the pins on both sides."""
    cuts = []
    for axis, lo, hi, want in sorted(wants, key=lambda w: (w[0], w[2], w[1])):
        need = math.ceil(share[axis] * want / (2 * G) - 1e-6) * 2 * G - sum(
            mm for a, at, mm in cuts if a == axis and lo < at < hi)
        if need > 0.01:
            cuts.append((axis, round(hi - G / 2, 4), round(need, 4)))
    return tuple(cuts)


def tried(sheet: Sheet, anchor, bare: bool = False) -> tuple:
    """((score, drawing, pieces left out) or None, why nothing fitted) of the best order to draw a block in. bare: with nothing
    hung on the part."""
    best, why = None, None
    most = max((sum(len(sheet.hung.get((anchor.key, n), ())) for n in st["pins"])
                for st in sheet.stems(sheet.shape(anchor, anchor.rot, anchor.mirror)) if st["net"]), default=0)
    for bunch in dict.fromkeys((max(most, 1), min(most, 2) or 1, 1)):
        for early in (False, True):
            for order in range(ORDERS):
                try:
                    score, d, lost = sheet.block(anchor, order, bunch, early, bare)
                except NoRoom as e:
                    why = why or e
                    continue
                if best is None or score < best[0]:
                    best = (score, d, lost)
            if best and not any(best[0][:3]):
                return best, why
    return best, why


def row_of(drawings, gap: float) -> Drawing:
    """Small lone drawings set side by side, their parts level."""
    out, x = Drawing(), 0.0
    for d in drawings:
        l, _, r, _ = d.extent()
        y = next((p[1] for p in d.parts.values()), 0.0)
        dx = snap_up(x - l)
        out.add(d, dx, snap(-y))
        x = r + dx + gap
    return out


PAPERS = [("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594), ("A0", 1189, 841)]
WAYS = {v: k for k, v in SC._DIR_ANGLE.items()}
AWAY = 30.0             # mm of wire that two ends looking away from each other count as: they get a name each, not a wire
BACKWARDS = 40.0        # mm of wire that a signal running against the flow, or power coming in late, counts as


def _moved(b, dx, dy):
    return (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)


class Packing:
    """Places blocks beside one another where their nets come out shortest and signals run the flow's way."""

    def __init__(self, drawn: dict, nets, sp, hops, entries, fixed, flow):
        """hops: [(driver pin, driven pin)]; entries: blocks power comes in by; fixed: {block: (dx, dy)} already set;
        flow: the way signals run, as (x, y)."""
        self.drawn, self.sp, self.fixed, self.flow = drawn, sp, fixed, flow
        self.box = {i: d.extent() for i, d in drawn.items()}
        self.side = math.sqrt(sum((r - l) * (b - t) for l, t, r, b in self.box.values()))   # of a square of their size
        pins = {q: i for i, d in drawn.items() for q in d.pins}
        self.links = []
        for net, ps in nets.items():
            link: dict = {}
            for q in ps:
                if q in pins:
                    link.setdefault(pins[q], []).append((*drawn[pins[q]].pins[q], (0, 0)))
            for i in link:          # a wire to another block goes on from the name at the end of the net's piece here
                link[i] = [(lb[2], lb[3], WAYS[round(lb[4]) % 360]) for lb in drawn[i].labels if lb[6] == net] or link[i]
            if len(link) > 1:
                self.links.append(link)
        self.hops = [(pins[a], drawn[pins[a]].pins[a], pins[b], drawn[pins[b]].pins[b]) for a, b in hops
                     if a in pins and b in pins and pins[a] != pins[b]]
        self.entries = entries
        self.known: dict = {}
        self.trees = [(None, [])] * len(self.links)
        self.still = None, 0.0
        self.mid = {i: [(p[0], p[1]) for p in d.parts.values()] for i, d in drawn.items()}

    @staticmethod
    def astray(a, b) -> bool:
        """Two ends (x, y, the way a wire leaves) that no tidy wire joins: one looks away from the other. Ends that look
        the same way can meet round the outside."""
        (ax, ay, o), (bx, by, q) = a, b
        if o == q or (0, 0) in (o, q):
            return False
        return (bx - ax) * o[0] + (by - ay) * o[1] < G or (ax - bx) * q[0] + (ay - by) * q[1] < G

    def far(self, n: int, r, q, u, v) -> float:
        """The shortest wire of link n between block r put at u and block q at v. Kept: while one block looks for its place, the others stand."""
        key = (n, r, q, u, v)
        if (d := self.known.get(key)) is None:
            link = self.links[n]
            here = [(x + v[0], y + v[1], o) for x, y, o in link[q]]
            d = self.known[key] = min(abs(a[0] - b[0]) + abs(a[1] - b[1]) + AWAY * self.astray(a, b)
                                      for a in [(x + u[0], y + u[1], o) for x, y, o in link[r]] for b in here)
        return d

    def tree(self, n: int, blocks: list, at: dict, ties=None) -> list:
        """The wires (length, block, block) that join the blocks of link n where they stand, each the shortest to what is joined
        already. `ties`: the only wires to choose from, {block: [(length, other block)]}."""
        ties = ties or {r: [(self.far(n, r, q, at[r], at[q]), q) for q in blocks if q != r] for r in blocks}
        out, done, near = [], set(), blocks[0]
        open_ = []
        while True:
            done.add(near)
            for d, r in ties[near]:
                if r not in done:
                    heapq.heappush(open_, (d, r, near))
            while open_ and open_[0][1] in done:
                heapq.heappop(open_)
            if not open_:
                return out
            d, near, q = heapq.heappop(open_)
            out.append((d, near, q))

    def span(self, n: int, at: dict, i=None) -> list:
        """tree(), kept while nothing of it moves. With one block `i` on the move the wires between the others stay those of
        their own tree, and only its own are new."""
        blocks = [j for j in self.links[n] if j in at]
        if i not in blocks:
            i = None
        others = [j for j in blocks if j != i]
        if not others:
            return []
        here = (*others, *(at[j] for j in others))
        if self.trees[n][0] != here:
            self.trees[n] = here, self.tree(n, others, at)
        rest = self.trees[n][1]
        if i is None:
            return rest
        ties = {j: [(self.far(n, i, j, at[i], at[j]), i)] for j in others}
        ties[i] = [(ties[j][0][0], j) for j in others]
        for d, r, q in rest:
            ties[r].append((d, q))
            ties[q].append((d, r))
        return self.tree(n, blocks, at, ties)

    def cost(self, at: dict, i=None) -> float:
        """How good the blocks' places are, the less the better. `i`: the block being moved about."""
        if len(self.known) > 2_000_000:
            self.known.clear()
        others = [(j, p) for j, p in at.items() if j != i]
        if self.still[0] != (i, others):        # the wires that block has no part in are reckoned once
            self.still = (i, others), sum(w[0] for n, link in enumerate(self.links) if i not in link for w in self.span(n, at))
        total = self.still[1] + sum(w[0] for n, link in enumerate(self.links) if i in link for w in self.span(n, at, i))
        fx, fy = self.flow or (0, 0)
        for a, p, b, q in self.hops:
            if a in at and b in at and self.flow and (
                    (q[0] + at[b][0] - p[0] - at[a][0]) * fx + (q[1] + at[b][1] - p[1] - at[a][1]) * fy) < 0:
                total += BACKWARDS
        bs = [_moved(self.box[i], *at[i]) for i in at]
        l, t, r, b = (min(q[0] for q in bs), min(q[1] for q in bs), max(q[2] for q in bs), max(q[3] for q in bs))
        if self.flow:
            along, lo, hi = self.progress(at)
            # while blocks are still to come, against the sheet they will make; two plugs alone tell nothing of early and late
            span = max(hi - lo, 1 if len(at) == len(self.drawn) else self.side)
            late = [(along[i][0] - lo) / span for i in self.entries if i in at]
            total += BACKWARDS * sum(4 * v + 10 * (v > EARLY) for v in late)
        return total + 0.35 * ((r - l) + (b - t))

    def progress(self, at) -> tuple:
        """How far along the flow each block's parts are, the first and the last. A block can be a rail's flag alone, with
        no part on it: that one tells nothing."""
        fx, fy = self.flow
        along = {i: [(x + at[i][0]) * fx + (y + at[i][1]) * fy for x, y in self.mid[i]] for i in at}
        every = [v for vs in along.values() for v in vs]
        return along, min(every, default=0.0), max(every, default=0.0)

    def against(self, at) -> int:
        """Plugs that bring power in late, and signals run against the flow beyond the share allowed."""
        if not self.flow:
            return 0
        fx, fy = self.flow
        along, lo, hi = self.progress(at)
        late = sum(along[i][0] > lo + EARLY * (hi - lo) + 0.01 for i in self.entries)
        back = sum((q[0] + at[b][0] - p[0] - at[a][0]) * fx + (q[1] + at[b][1] - p[1] - at[a][1]) * fy < 0
                   for a, p, b, q in self.hops)
        return late + (back if back > 0.25 * len(self.hops) else 0)

    def spots(self, i, at, w, h):
        """Places for block i beside one already down, edges in line, a full gap from all the others. With nothing `fixed`
        the blocks may grow to any side, as long as all of them still go on the page together."""
        m, g = self.sp.margin, self.sp.block_gap
        l, t, r, b = self.box[i]
        bw, bh = r - l, b - t
        down = [_moved(self.box[j], *at[j]) for j in at]
        if not down:
            want = [(m, m)]
        else:
            ys = {m} | {v for f in down for v in (f[1], f[3] - bh, (f[1] + f[3] - bh) / 2, f[3] + g, f[1] - g - bh)}
            xs = {m} | {v for f in down for v in (f[0], f[2] - bw, (f[0] + f[2] - bw) / 2, f[2] + g, f[0] - g - bw)}
            want = [(x, y) for f in down for y in sorted(ys) for x in (f[2] + g, f[0] - g - bw)] + \
                   [(x, y) for f in down for x in sorted(xs) for y in (f[3] + g, f[1] - g - bh)]
        want = np.array(list(dict.fromkeys((round(x, 3), round(y, 3)) for x, y in want)))
        near = np.array([(a, c) for a in (0, 1, -1) for c in (0, 1, -1)]) * G       # the grid places round each
        at_ = np.round((want - (l, t)) / G) * G
        try_ = at_[:, None, :] + near[None]                                         # [place, which grid place, x or y]
        off = np.abs(near).sum(axis=1)
        x0, y0 = try_[..., 0] + l, try_[..., 1] + t
        if self.fixed or not down:
            ok = (x0 >= m - 0.01) & (y0 >= m - 0.01) & (x0 + bw <= w - m) & (y0 + bh <= h - m)
        else:
            (dl, dt), (dr, db) = np.min(down, axis=0)[:2], np.max(down, axis=0)[2:]
            ok = (np.maximum(x0 + bw, dr) - np.minimum(x0, dl) <= w - 2 * m - G) & (
                np.maximum(y0 + bh, db) - np.minimum(y0, dt) <= h - 2 * m - G)
        if down:
            f = np.array(down) + (0.01 - g, 0.01 - g, g - 0.01, g - 0.01)
            x, y = x0[..., None], y0[..., None]
            ok &= ~((x < f[:, 2]) & (x + bw > f[:, 0]) & (y < f[:, 3]) & (y + bh > f[:, 1])).any(axis=2)
        best = np.where(ok, off, np.inf).argmin(axis=1)
        rows = np.flatnonzero(ok.any(axis=1))
        return list(dict.fromkeys((round(float(x), 4), round(float(y), 4)) for x, y in try_[rows, best[rows]]))

    def pack(self) -> tuple:
        """({block: (dx, dy)}, paper) on the smallest page that holds them all."""
        weight = {i: sum(1 for link in self.links if i in link) for i in self.drawn}
        size = {i: (b[2] - b[0]) * (b[3] - b[1]) for i, b in self.box.items()}
        first = sorted(self.drawn, key=lambda i: (i not in self.entries, -size[i], str(i)))
        order, left = [], [i for i in first if i not in self.fixed]
        while left:
            nxt = min(left, key=lambda i: (i not in self.entries, -sum(1 for link in self.links if i in link and any(j in link for j in order)),
                                           -size[i], -weight[i], first.index(i))) if order else max(left, key=lambda i: (i in self.entries, size[i], -first.index(i)))
            order.append(nxt)
            left.remove(nxt)
        orders = [order, sorted(order, key=lambda i: i not in self.entries)]    # else what brings power in first of all
        best, sizes = None, 0
        for name, w, h in PAPERS:
            fits = False
            for some in orders if orders[0] != orders[1] else orders[:1]:
                at = dict(self.fixed)
                for i in some:
                    hit = min(((self.cost({**at, i: s}, i), s[1], s[0]) for s in self.spots(i, at, w, h)), default=None)
                    if hit is None:
                        break
                    at[i] = (hit[2], hit[1])
                if len(at) < len(self.drawn):
                    continue
                fits = True
                self.settle(at, some, w, h)
                if not self.fixed:      # the whole back to the page's corner
                    boxes = [_moved(self.box[i], *at[i]) for i in at]
                    dx, dy = (snap_up(self.sp.margin - min(b[k] for b in boxes)) for k in (0, 1))
                    at = {i: (round(x + dx, 4), round(y + dy, 4)) for i, (x, y) in at.items()}
                wrong = self.against(at)
                if best is None or wrong < best[0]:
                    best = (wrong, at, name)
                if not wrong:
                    return best[1:]
            sizes += fits
            if sizes > 2:       # one or two sizes up, no more, to let the signals run their way
                break
        if best:
            return best[1:]
        y = max((_moved(self.box[i], *at[i])[3] for i in at), default=self.sp.margin) + self.sp.block_gap
        for i in order:             # even the largest page is full: the rest below everything
            if i not in at:
                l, t, r, b = self.box[i]
                at[i] = (snap(self.sp.margin - l), snap_up(y - t))
                y += b - t + self.sp.block_gap
        return at, name

    def settle(self, at, order, w, h) -> None:
        """Lift each block and put it back where the whole sheet comes out best, until none moves."""
        for _ in range(4):
            moved = False
            for i in order:
                if len(at) < 2:
                    return
                now = self.cost(at)
                was = at.pop(i)
                hit = min(((self.cost({**at, i: s}, i), s[1], s[0]) for s in self.spots(i, at, w, h)), default=None)
                at[i] = (hit[2], hit[1]) if hit and hit[0] < now - 0.5 else was
                moved |= at[i] != was
            if not moved:
                break


# ----------------------------------------------------------------------------- names turned into wires
class Joiner:
    """Two ends of a net that stand near one another get a wire where one goes clear of everything, in place of a name
    at each."""

    def __init__(self, sheet: Sheet, d: Drawing, longest: float, detour: float, bends: int):
        self.s, self.d, self.longest, self.detour, self.bends = sheet, d, longest, detour, bends

    def run(self) -> None:
        d = self.d
        by_net: dict = {}
        index = [i for i, k in enumerate(d.kind) if k % UPRIGHT == LABEL]
        assert len(index) == len(d.labels)
        for lb, i in zip(d.labels, index):
            if lb[1] == self.s.port.get(lb[6], ("local", lb[6]))[1]:        # (a further name for other sheets stays)
                by_net.setdefault(lb[6], []).append([lb, i])
        gone: set = set()
        before = -1
        while len(gone) > before:       # a name that went may have been in another wire's way
            before = len(gone)
            for net, ends in sorted(by_net.items(), key=lambda kv: self.span(kv[1])):
                self.join_up(net, ends, gone)
        for lb, i in zip(d.labels, index):
            if i in gone:
                self.trim((lb[2], lb[3]), lb[6])
        keep = [n for n, i in enumerate(index) if i not in gone]
        d.labels = [d.labels[n] for n in keep]
        left = [i for i in range(len(d.box)) if i not in gone]
        d.box, d.kind, d.net = [d.box[i] for i in left], [d.kind[i] for i in left], [d.net[i] for i in left]
        d._np = None

    def join_up(self, net, ends: list, gone: set) -> None:
        """Wires between the ends of one net, the nearest two first; the names no longer needed go to `gone`."""
        d, tried = self.d, set()
        while len(ends) > 1:
            pair = min(((abs(a[0][2] - b[0][2]) + abs(a[0][3] - b[0][3]), x, y) for x, a in enumerate(ends)
                        for y, b in enumerate(ends) if x != y and (a[1], b[1]) not in tried), default=None)
            if pair is None or pair[0] > self.longest:
                break
            a, b = ends[pair[1]], ends[pair[2]]
            tried.add((a[1], b[1]))
            way = self.way(net, a, b, gone)
            if not way:
                continue
            was = len(d.box), len(d.segs)
            d.path(way, net)
            if self.s.tangled(d, net, [(b[0][2], b[0][3])], [e[0] for e in ends if e is not a]):
                self.undo(*was)
                continue
            gone.add(a[1])
            ends.remove(a)
        if len(ends) == 1 and net not in self.s.names and net not in self.s.port:
            gone.add(ends[0][1])

    def trim(self, pt, net) -> None:
        """Where a name went and nothing else ends, the wire goes back to the last thing on it."""
        d = self.d
        while True:
            on = [i for i in self.s.touching(d, pt) if d.kind[i] % UPRIGHT != LABEL and self.s.sides_of(d.box[i], pt)]
            if len(on) != 1 or d.kind[on[0]] % UPRIGHT != WIRE or len(self.s.sides_of(d.box[on[0]], pt)) > 1:
                return
            l, t, r, b = d.box[on[0]]
            far = (r, b) if (abs(l - pt[0]) + abs(t - pt[1])) < 0.01 else (l, t)
            stops = [p for (a, c, n) in d.segs if n == net for p in (a, c)] + list(d.pins.values()) + [
                (x, y) for _, x, y in d.signs] + [(lb[2], lb[3]) for lb in d.labels if lb[6] == net]
            stops = [p for p in stops if l - 0.01 <= p[0] <= r + 0.01 and t - 0.01 <= p[1] <= b + 0.01 and
                     abs(p[0] - pt[0]) + abs(p[1] - pt[1]) > 0.01] + [far]
            to = min(stops, key=lambda p: abs(p[0] - pt[0]) + abs(p[1] - pt[1]))
            n = next(n for n, (a, c, _) in enumerate(d.segs) if abs(min(a[0], c[0]) - l) + abs(min(a[1], c[1]) - t) +
                     abs(max(a[0], c[0]) - r) + abs(max(a[1], c[1]) - b) < 0.01)
            done = abs(to[0] - far[0]) + abs(to[1] - far[1]) < 0.01
            if done:
                d.segs[n] = (far, far, net)
                d.box[on[0]] = (*far, *far)
            else:
                d.segs[n] = (to, far, net)
                d.box[on[0]] = (min(to[0], far[0]), min(to[1], far[1]), max(to[0], far[0]), max(to[1], far[1]))
            d._np = None
            pt = to
            if not done:
                return

    def undo(self, boxes: int, segs: int) -> None:
        d = self.d
        del d.box[boxes:], d.kind[boxes:], d.net[boxes:], d.segs[segs:]
        d._np = None

    @staticmethod
    def span(ends) -> float:
        xs, ys = [e[0][2] for e in ends], [e[0][3] for e in ends]
        return max(xs) - min(xs) + max(ys) - min(ys)

    def way(self, net, a, b, gone):
        """Corner points of a clear wire from the label end `a` (its name goes) to b's end or wiring, or None."""
        d = self.d
        (ax, ay), (bx, by) = (a[0][2], a[0][3]), (b[0][2], b[0][3])
        span = abs(ax - bx) + abs(ay - by)
        limit = min(self.longest, self.detour * span + 8 * G)
        room = int((limit - span) / G / 2) + 2
        x0, x1 = round(min(ax, bx) / G) - room, round(max(ax, bx) / G) + room
        y0, y1 = round(min(ay, by) / G) - room, round(max(ay, by) / G) + room
        w, h = x1 - x0 + 1, y1 - y0 + 1
        group = self.piece(net, (bx, by))
        mine = self.piece(net, (ax, ay))
        skip = set(gone) | {a[1]} | group["wires"]
        if b[0][0] == "local":
            goals = {(bx, by)}
        else:
            goals = set()
        cells = {(round(p[0] / G), round(p[1] / G)) for p in goals}
        on: dict = {}
        for i in group["wires"]:
            l, t, r, o = d.box[i]
            flat = abs(t - o) < 0.01
            for q in range(round((r - l + o - t) / G) + 1):
                on.setdefault((round(l / G) + (q if flat else 0), round(t / G) + (0 if flat else q)), set()).add(flat)
        walls = self.s.walls(d, net, (x0, y0, w, h), mine["touch"] | group["touch"], skip)
        start = (round(ax / G), round(ay / G))
        gx_, gy_ = round(bx / G), round(by / G)
        out = WAYS[round(a[0][4]) % 360]        # the way its stub came
        walls[out[0] == 0][start[1] - y0, start[0] - x0] = False        # going on is free; to turn here needs room
        heap = [(0, 0, start, out, 0)]
        best = {(start, out): 0}
        prev: dict = {}
        most = round(limit / G)
        while heap:
            _, c, at, di, turns = heapq.heappop(heap)
            if best.get((at, di), 1e9) < c:
                continue
            if at != start and (at in cells or at in on and (di[1] == 0) not in on[at]):
                way = [at]
                k = (at, di)
                while k in prev:
                    k = prev[k]
                    way.append(k[0])
                way = R._compress(way[::-1])
                return [(round(x * G, 4), round(y * G, 4)) for x, y in way]
            for dx, dy in R.DIRS:
                if di and (dx, dy) == (-di[0], -di[1]):
                    continue
                q = (at[0] + dx, at[1] + dy)
                if not (x0 <= q[0] <= x1 and y0 <= q[1] <= y1):
                    continue
                wall = walls[dx == 0]
                if wall[q[1] - y0, q[0] - x0] or di and (dx, dy) != di and wall[at[1] - y0, at[0] - x0]:
                    continue
                if at in on and at not in cells and at != start:
                    continue
                t = turns + (di is not None and (dx, dy) != di)
                nc = c + 1 + (TURN if t > turns else 0)
                if t > self.bends or nc - TURN * t > most:
                    continue
                if nc < best.get((q, (dx, dy)), 1e9):
                    best[(q, (dx, dy))] = nc
                    prev[(q, (dx, dy))] = (at, di)
                    heapq.heappush(heap, (nc + abs(q[0] - gx_) + abs(q[1] - gy_), nc, q, (dx, dy), t))
        return None

    def piece(self, net, pt) -> dict:
        """The boxes of the wires of `net` joined to the point, and of the wires and pins these end on."""
        d = self.d
        got = joined(d, net, [pt])
        ends = {pt} | {p for i in got for p in ((d.box[i][0], d.box[i][1]), (d.box[i][2], d.box[i][3]))}
        touch = {i for p in ends for i in self.s.touching(d, p) if d.kind[i] % UPRIGHT != LABEL}
        for i in list(touch):       # the pin's number too
            if d.kind[i] % UPRIGHT == LEAD:
                touch |= {j for j in (i + 1, i - 1, *range(len(d.kind))) if 0 <= j < len(d.kind) and d.kind[j] % UPRIGHT == NUM and
                          abs((d.box[j][0] + d.box[j][2] - d.box[i][0] - d.box[i][2]) / 2) < 2 and
                          abs((d.box[j][1] + d.box[j][3] - d.box[i][1] - d.box[i][3]) / 2) < 2}
        return {"wires": got, "touch": touch}
