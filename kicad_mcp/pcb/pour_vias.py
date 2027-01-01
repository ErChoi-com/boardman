"""Join surface-mount pads to a pour on another layer: a via of its own beside each pad, then the long tracks the
router strung between those pads taken away. A pad whose ground goes through centimetres of thin track to the next
ground pad has the inductance and resistance of that track; a via beside it has almost none.

The copper is only changed for the better: everything is judged by KiCad's connectivity and DRC, and the board is put
back as it was if that finds a new error or a connection opened."""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from ..kicad.files import write_bytes
from ..app import forget, load, save
from ..calc.choices import chosen

OPTIONS = {
    "gap_mm": (0.1, 0, 5, "between a via's ring and the pad it serves, so solder isn't drawn into the hole: the least "
                          "strip of solder mask between two openings that fabs keep"),
    "reach_mm": (2.0, 0.1, 50, "from the pad's edge to the furthest via tried: each mm of track adds about 1 nH"),
    "step_mm": (0.1, 0.01, 5, "between the places tried"),
    "two_from_mm2": (1.5, 0, 1000, "a pad this large gets two vias beside it: it carries a part's power, not a signal's return"),
    "three_from_mm2": (4.0, 0, 1000, "a pad this large gets three"),
    "centre_pad_mm2": (3.0, 0.1, 1000, "an exposed pad under a chip at least this large gets its vias inside, in a grid"),
    "centre_pitch_mm": (1.2, 0.3, 10, "between the vias of that grid: what chip makers' notes on such pads ask for"),
    "centre_most": (3, 1, 20, "vias along each side of that grid at most"),
}


def _iu(v: float) -> int:
    return int(round(v * 1e6))


class _Space:
    """What a new via or stub of one net has to keep clear of."""

    def __init__(self, b, code: int, via: int, drill: int, limits: dict | None = None, gap_mm: float = OPTIONS["gap_mm"][0]):
        self.b, self.code, self.via, self.drill, self.gap = b, code, via, drill, _iu(gap_mm)
        ds = b.GetDesignSettings()
        self.hole_clear, self.hole_hole = ds.m_HoleClearance, ds.m_HoleToHoleMin
        self.edge = max(ds.m_CopperEdgeClearance, _iu(0.2))
        self.layers = list(b.GetEnabledLayers().CuStack())
        net = b.FindNet(code)
        self.limits = limits or {}          # net -> what the conditions ask of it (pcb/route_conditions.py)
        mine = self.limits.get(net.GetNetname()) or {}
        self.clear = max(ds.m_MinClearance, net.GetNetClassSlow().GetClearance(), _iu(mine.get("clearance") or 0))
        self.outside = [[_iu(v) for v in box] for box in mine.get("area") or ()]
        self.items = []         # ((left, top, right, bottom), item, other net?, clearance)
        for t in b.GetTracks():
            self._add(t, t.GetNetCode() != code)
        for f in b.GetFootprints():
            for p in f.Pads():
                self._add(p, p.GetNetCode() != code or not p.GetNetCode())
            for g in f.GraphicalItems():
                if g.IsOnCopperLayer():
                    self._add(g, True)
        for d in b.GetDrawings():
            if d.IsOnCopperLayer():
                self._add(d, True)
        self.no_via = [z for z in list(b.Zones()) + [z for f in b.GetFootprints() for z in f.Zones()]
                       if z.GetIsRuleArea() and (z.GetDoNotAllowVias() or z.GetDoNotAllowTracks())]
        self.outline = pcbnew.SHAPE_POLY_SET()
        self.has_outline = b.GetBoardPolygonOutlines(self.outline, False) and self.outline.OutlineCount() > 0
        self.edges = []         # the board's edge and its cutouts (a chain's own Distance is 0 anywhere inside it)
        for i in range(self.outline.OutlineCount()):
            for c in [self.outline.COutline(i)] + [self.outline.CHole(i, h) for h in range(self.outline.HoleCount(i))]:
                n = c.PointCount()
                self.edges += [pcbnew.SEG(c.CPoint(k), c.CPoint((k + 1) % n)) for k in range(n)]

    def _add(self, item, foreign: bool):
        c = self.clear
        if foreign:
            if item.IsConnected():
                c = max(c, _iu((self.limits.get(item.GetNetname()) or {}).get("clearance") or 0))
            try:
                c = max(c, item.GetOwnClearance(item.GetLayer()))
            except Exception:  # noqa: BLE001  (a drawing has none of its own)
                pass
        box = item.GetBoundingBox()
        if item.HasHole():
            box.Merge(item.GetEffectiveHoleShape().BBox())
        self.items.append(((box.GetLeft(), box.GetTop(), box.GetRight(), box.GetBottom()), item, foreign, c))

    def near(self, box):
        """Items whose box, widened by the largest clearance, meets box."""
        m = _iu(1.0)
        x0, y0, x1, y1 = box.GetLeft() - m, box.GetTop() - m, box.GetRight() + m, box.GetBottom() + m
        return [it for it in self.items if it[0][0] <= x1 and it[0][2] >= x0 and it[0][1] <= y1 and it[0][3] >= y0]

    def via_ok(self, at, near, own=None) -> bool:
        """own: the pad the via serves; None for one placed inside it."""
        ring = pcbnew.SHAPE_CIRCLE(at, self.via // 2)
        hole = pcbnew.SHAPE_CIRCLE(at, self.drill // 2)
        if self.has_outline and not self.outline.Contains(at, -1, 0) or self._shut(at, at, self.via // 2):
            return False
        if any(e.Distance(at) < self.via // 2 + self.edge for e in self.edges):
            return False
        if any(z.GetDoNotAllowVias() and z.Outline().Collide(at, self.via // 2) for z in self.no_via):
            return False
        x, y, most = at.x, at.y, max(self.via, self.drill) // 2 + max(self.hole_clear, self.hole_hole, self.gap) + 1000
        for (x0, y0, x1, y1), it, foreign, clear in near:
            r = max(most, self.via // 2 + clear + 1000)
            if x0 - r > x or x1 + r < x or y0 - r > y or y1 + r < y:
                continue                    # too far off for any of it
            for lid in self.layers:
                if it.IsOnLayer(lid):
                    shape = it.GetEffectiveShape(lid)
                    if foreign and (shape.Collide(ring, clear) or shape.Collide(hole, self.hole_clear)):
                        return False
                    if own is not None and it.Type() == pcbnew.PCB_PAD_T and shape.Collide(ring, self.gap - 1000):
                        return False        # touching any pad of the net would draw its solder off
            if it.HasHole() and it.GetEffectiveHoleShape().Collide(hole, self.hole_hole):
                return False
            if foreign and it.HasHole() and it.GetEffectiveHoleShape().Collide(ring, self.hole_clear):
                return False
        return True

    def _shut(self, a, c, r: int) -> bool:
        """Whether what lies between a and c, r to each side, comes into an area this net is to stay out of."""
        return any(min(a.x, c.x) - r < x1 and max(a.x, c.x) + r > x0 and min(a.y, c.y) - r < y1 and max(a.y, c.y) + r > y0 for x0, y0, x1, y1 in self.outside)

    def track_ok(self, a, c, width: int, lid: int, near) -> bool:
        if self._shut(a, c, width // 2):
            return False
        seg = pcbnew.SHAPE_SEGMENT(a, c, width)
        if any(z.GetDoNotAllowTracks() and z.IsOnLayer(lid) and z.Outline().Collide(pcbnew.SEG(a, c), width // 2)
               for z in self.no_via):
            return False
        return not any(foreign and ((it.IsOnLayer(lid) and it.GetEffectiveShape(lid).Collide(seg, clear)) or
                                    (it.HasHole() and it.GetEffectiveHoleShape().Collide(seg, self.hole_clear)))
                       for _, it, foreign, clear in near)


def _turned(x: float, y: float, rot, at):
    """The board point of (x, y) in the frame of a part at `at`, turned by rot (KiCad's: anticlockwise, y down)."""
    c, s = rot.Cos(), rot.Sin()
    return pcbnew.VECTOR2I(int(round(at.x + x * c + y * s)), int(round(at.y - x * s + y * c)))


def _sites(pad, lid: int, width: int, via: int, opt: dict):
    """(start on the pad, via centre) pairs, nearest first: straight out of each side of the pad and at 45 degrees
    off its corners, in the pad's own frame."""
    size, at, rot = pad.GetSize(lid), pad.ShapePos(lid), pad.GetOrientation()
    hx, hy = size.x / 2, size.y / 2
    out = []
    first, step = _iu(opt["gap_mm"]) + via / 2, _iu(opt["step_mm"])
    n = int(_iu(opt["reach_mm"]) / step) + 1
    ix, iy = max(hx - width / 2, 0), max(hy - width / 2, 0)
    for k in range(n):
        d = first + k * step
        for f in (0, 0.5, -0.5, 1, -1):
            out += [(d, (sx * ix, f * iy), (sx * (hx + d), f * iy)) for sx in (1, -1)]
            out += [(d, (f * ix, sy * iy), (f * ix, sy * (hy + d))) for sy in (1, -1)]
        s = d * math.sqrt(0.5)
        out += [(d * 1.05, (sx * ix, sy * iy), (sx * (ix + s + (hx - ix)), sy * (iy + s + (hx - ix))))
                for sx in (1, -1) for sy in (1, -1)]
    out.sort(key=lambda x: x[0])
    for _, a, c in out:
        pts = []
        for x, y in (a, c):
            pts.append(_turned(x, y, rot, at))
        yield pts


def _pads(b, nets: set):
    """(pad, layer) of each surface-mount pad on one of nets whose pour lies on another layer and does not reach the
    pad on its own."""
    pours: dict = {}
    for z in b.Zones():
        if not z.GetIsRuleArea() and not z.IsTeardropArea() and z.GetNetname() in nets:
            for lid in z.GetLayerSet().CuStack():
                pours.setdefault(z.GetNetname(), {}).setdefault(lid, []).append(z)
    for f in b.GetFootprints():
        for p in f.Pads():
            on = [x for x in b.GetEnabledLayers().CuStack() if p.IsOnLayer(x)]
            mine = pours.get(p.GetNetname(), {})
            if len(on) == 1 and set(mine) - set(on) and not any(
                    z.GetFilledPolysList(on[0]).Collide(p.GetEffectiveShape(on[0]), 1000) for z in mine.get(on[0], ())):
                yield p, on[0]


def _by_net(b) -> dict[int, list]:
    """{net: its tracks and vias}, as KiCad lists them. Asked of the board pad by pad, this took a minute on one of 745 connections."""
    out: dict[int, list] = {}
    for t in b.GetTracks():
        out.setdefault(t.GetNetCode(), []).append(t)
    return out


def _own(tracks: dict, pad, lid: int, opt: dict) -> tuple[int, list]:
    """(how many ways down to its pour the pad has, the vias and tracks that make them): a via or plated hole of its net
    in it or at the end of a short track out of it, or a track to its part's exposed pad (that is enough: it has its own)."""
    net, shape = pad.GetNetCode(), pad.GetEffectiveShape(lid)
    mine = tracks.get(net, [])
    vias = [(t.GetPosition(), t) for t in mine if t.Type() == pcbnew.PCB_VIA_T] + \
           [(q.GetPosition(), None) for q in pad.GetParentFootprint().Pads() if q.GetNetCode() == net and q.HasHole()]
    if _centre_pad(pad, lid, opt):  # its vias are inside: one at the end of a track out of it carries no heat
        inside = [(v, t) for v, t in vias if shape.Collide(v, 0)]
        return len(inside), [t for _, t in inside if t]
    near = [(v, t) for v, t in vias if shape.Collide(v, _iu(1.0))]
    ends = [(t.GetStart(), t.GetEnd(), t) for t in mine if t.Type() != pcbnew.PCB_VIA_T and t.IsOnLayer(lid)]
    centre = [q.GetEffectiveShape(lid) for q in pad.GetParentFootprint().Pads() if q.GetNetCode() == net
              and q.GetPosition() != pad.GetPosition() and q.IsOnLayer(lid) and _centre_pad(q, lid, opt)]
    for a, z, t in ends:
        if any(c.Collide(x, 0) and shape.Collide(y, 0) for c in centre for x, y in ((a, z), (z, a))):
            return 3, [t]            # as many as any pad beside a pour is to have
    n, parts = 0, []
    for v, via in near:
        stub = [t for a, c, t in ends if shape.Collide(a, 0) and (c - v).EuclideanNorm() < 2000
                or shape.Collide(c, 0) and (a - v).EuclideanNorm() < 2000]
        if stub or shape.Collide(v, 0):
            n += 1
            parts += [*([via] if via else []), *stub]
    return n, parts


def _want(b, pad, lid: int, opt: dict) -> int:
    """How many vias a pad of its size is to have: beside it, or inside it when it is the exposed one under a chip."""
    if _centre_pad(pad, lid, opt):
        return math.prod(_grid(pad, lid, opt))
    area = pad.GetEffectivePolygon(lid).Area() / 1e12
    return 1 if _inward(pad, lid, _passes(b, pad)) else 1 + (area > opt["two_from_mm2"]) + (area > opt["three_from_mm2"])


def _passes(b, pad) -> int:
    """The gap a track of the pad's net needs to go between two pads."""
    from .rules import net_class_widths
    clear = max(b.GetDesignSettings().m_MinClearance, pad.GetNet().GetNetClassSlow().GetClearance())
    return net_class_widths(b, pad.GetNetname())["track"] + 2 * clear


def _grid(pad, lid: int, opt: dict, via: int = 450000) -> tuple[int, int]:
    size, pitch = pad.GetSize(lid), opt["centre_pitch_mm"]
    return tuple(min(int((s - via) / 1e6 / pitch) + 1, int(opt["centre_most"])) for s in (size.x, size.y))


def _inside(sp, pad, lid: int, via: int, box, want: int, have: list, opt: dict):
    """The places for the vias of an exposed pad, one at a time (each is laid before the next is looked for): its grid,
    and for each of those that is taken, by a track on another layer for one, the free place nearest the middle that
    keeps two thirds of the grid's pitch from the vias it has."""
    size, rot, at = pad.GetSize(lid), pad.GetOrientation(), pad.ShapePos(lid)
    (nx, ny), pitch, step = _grid(pad, lid, opt), opt["centre_pitch_mm"], opt["step_mm"]
    grid = [((i - (nx - 1) / 2) * pitch, (j - (ny - 1) / 2) * pitch) for i in range(nx) for j in range(ny)]
    hx, hy = ((s - via) / 2e6 for s in (size.x, size.y))
    mx, my = int(hx / step), int(hy / step)
    rest = sorted(((i * step, j * step) for i in range(-mx, mx + 1) for j in range(-my, my + 1)), key=lambda p: p[0] ** 2 + p[1] ** 2)
    apart = _iu(pitch * 2 / 3)
    for x, y in grid + rest:
        if len(have) >= want:
            return
        p = _turned(_iu(x), _iu(y), rot, at)
        if all((p - v).EuclideanNorm() >= apart for v in have) and sp.via_ok(p, sp.near(box)):
            have.append(p)
            yield p


def _centre_pad(pad, lid: int, opt: dict) -> bool:
    """The exposed pad under a chip: large, and with other pads on both sides of it."""
    if pad.GetEffectivePolygon(lid).Area() / 1e12 < opt["centre_pad_mm2"]:
        return False
    at = pad.GetPosition()
    others = [p.GetPosition() - at for p in pad.GetParentFootprint().Pads() if p.GetNumber() != pad.GetNumber()]
    return any(v.x > 0 for v in others) and any(v.x < 0 for v in others) and len(others) >= 6


def cooling(b, nets: set, options: dict | None = None) -> set:
    """The uuids of the vias in the exposed pads of nets."""
    opt = chosen(OPTIONS, options, "pour_vias")
    tracks = _by_net(b)
    return {t.m_Uuid.AsString() for p, lid in _pads(b, nets) if _centre_pad(p, lid, opt) for t in _own(tracks, p, lid, opt)[1]}


def _inward(pad, lid: int, passes: int):
    """For a pad in a row so fine that no track passes between two of them (passes: the gap one needs), the direction
    from it to the middle of its part: a via on the outer side would wall its neighbours in. None for any other pad."""
    fp, shape = pad.GetParentFootprint(), pad.GetEffectiveShape(lid)
    others = [p for p in fp.Pads() if p.IsOnLayer(lid) and p.GetPosition() != pad.GetPosition()]
    if len(others) < 5 or not any(shape.Collide(p.GetEffectiveShape(lid), passes) for p in others):
        return None
    pts = [p.GetPosition() for p in others]
    mid = pcbnew.VECTOR2I(sum(q.x for q in pts) // len(pts), sum(q.y for q in pts) // len(pts))
    v = mid - pad.GetPosition()
    size = pad.GetBoundingBox()
    long_x = size.GetWidth() > size.GetHeight()         # a pad in a row points along its length
    return (math.copysign(1, v.x), 0) if long_x else (0, math.copysign(1, v.y))


def _to_centre_pad(sp, pad, lid: int, width: int, inward, near, opt: dict):
    """The end of a straight track from the pad to its part's exposed pad on the same net, if one fits."""
    for q in pad.GetParentFootprint().Pads():
        if q.GetNetCode() == pad.GetNetCode() and q.IsOnLayer(lid) and _centre_pad(q, lid, opt):
            a, box = pad.GetPosition(), q.GetBoundingBox()
            end = pcbnew.VECTOR2I(box.GetCenter().x, a.y) if inward[0] else pcbnew.VECTOR2I(a.x, box.GetCenter().y)
            if q.GetEffectiveShape(lid).Collide(end, 0) and sp.track_ok(a, end, width, lid, near):
                edge = q.GetEffectivePolygon(lid).BBox()
                if inward[0]:
                    end.x = edge.GetLeft() + width if inward[0] > 0 else edge.GetRight() - width
                else:
                    end.y = edge.GetTop() + width if inward[1] > 0 else edge.GetBottom() - width
                return end
    return None


def _ways_out(sp, pad, lid: int, width: int, near, reach: int) -> list:
    """The straight tracks that could still leave a pad: off its two ends, off all four sides of a squat one, each
    long enough to be past the furthest via that may be set (reach), or where none is, past one beside the pad."""
    return _ways(sp, pad, lid, width, near, reach + sp.via + sp.clear) or \
        _ways(sp, pad, lid, width, near, sp.via + 2 * sp.clear)


def _ways(sp, pad, lid: int, width: int, near, past: int) -> list:
    size, at, rot = pad.GetSize(lid), pad.ShapePos(lid), pad.GetOrientation()
    hx, hy = size.x / 2, size.y / 2
    ends = [(s * (hx + past), 0) for s in (1, -1) if hx * 1.5 >= hy]
    ends += [(0, s * (hy + past)) for s in (1, -1) if hy * 1.5 >= hx]
    out = []
    for x, y in ends:
        line = pcbnew.SEG(at, _turned(x, y, rot, at))
        track = pcbnew.SHAPE_SEGMENT(line.A, line.B, width)
        if any(e.Distance(line) < width // 2 + sp.edge for e in sp.edges):
            continue
        if not any(it.IsOnLayer(lid) and it.GetNetCode() != pad.GetNetCode() and
                   it.GetEffectiveShape(lid).Collide(track, sp.clear) for _, it, *_ in near if hasattr(it, "GetNetCode")):
            out.append(track)
    return out


def _neighbours(b, pad, box, tracks: dict) -> list:
    """(pad, layer, track width) of each surface-mount pad of another net in box that no copper has reached yet."""
    from .rules import net_class_widths
    out = []
    for f in b.GetFootprints():
        if not f.GetBoundingBox(False).Intersects(box):
            continue
        for q in f.Pads():
            if q.GetNetCode() > 0 and q.GetNetCode() != pad.GetNetCode() and not q.HasHole() and \
                    box.Intersects(q.GetBoundingBox()) and not q.GetNetname().startswith("unconnected-"):
                lid = next((x for x in b.GetEnabledLayers().CuStack() if q.IsOnLayer(x)), None)
                if lid is not None and not _touched(tracks, q, lid):
                    out.append((q, lid, net_class_widths(b, q.GetNetname())["track"]))
    return out


def _opens(b) -> int:
    b.BuildConnectivity()
    return b.GetConnectivity().GetUnconnectedCount(False)


def _add_via(b, at, net, via: int, drill: int):
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(at)
    v.SetWidth(via)
    v.SetDrill(drill)
    v.SetNet(net)
    b.Add(v)
    return v


def _touched(tracks: dict, pad, lid: int) -> bool:
    """A track or via of the pad's net already ends in it."""
    shape = pad.GetEffectiveShape(lid)
    return any(shape.Collide(q, 0) for t in tracks.get(pad.GetNetCode(), ()) if t.IsOnLayer(lid)
               for q in ((t.GetPosition(),) if t.Type() == pcbnew.PCB_VIA_T else (t.GetStart(), t.GetEnd())))


def _via_size(b, net: str) -> tuple[int, int]:
    """The net class's via, no smaller than the board's own minimums."""
    from .rules import net_class_widths
    ds, w = b.GetDesignSettings(), net_class_widths(b, net)
    drill = max(w["drill"], ds.m_MinThroughDrill)
    return max(w["via"], ds.m_ViasMinSize, drill + 2 * ds.m_ViasMinAnnularWidth), drill


def add_pad_vias(board_path: str, nets: set, exposed: bool = False, limits: dict | None = None, options: dict | None = None) -> dict:
    """The vias (and their stubs) for every pad of nets that lacks one; exposed: only those under a chip's exposed pad;
    options: see OPTIONS. {"uuids", "pads", "no_room": [pads]}."""
    from .rules import net_class_widths
    b, opt = load(board_path), chosen(OPTIONS, options, "pour_vias")
    out, tracks = {"uuids": set(), "pads": 0, "no_room": []}, _by_net(b)
    todo = [(p, lid) for p, lid in _pads(b, nets) if (not exposed or _centre_pad(p, lid, opt)) and _own(tracks, p, lid, opt)[0] < _want(b, p, lid, opt)]
    spaces: dict = {}
    for pad, lid in todo:
        code = pad.GetNetCode()
        via, drill = _via_size(b, pad.GetNetname())
        via = max(via, _iu(((limits or {}).get(pad.GetNetname()) or {}).get("via size") or 0))
        if code not in spaces:
            spaces[code] = _Space(b, code, via, drill, limits, opt["gap_mm"])
        sp = spaces[code]
        size = pad.GetSize(lid)
        thin = net_class_widths(b, pad.GetNetname())["track"]
        width = max(thin, min(size.x, size.y, via))
        name = f"{pad.GetParentFootprint().GetReference()}.{pad.GetNumber()}"
        new = []

        def keep(at, start=None, hole=True):
            n = len(new)
            if hole:
                new.append(_add_via(b, at, pad.GetNet(), via, drill))
            if start is not None:
                t = pcbnew.PCB_TRACK(b)
                t.SetStart(start)
                t.SetEnd(at)
                t.SetWidth(width if hole else min(size.x, size.y))
                t.SetLayer(lid)
                t.SetNet(pad.GetNet())
                b.Add(t)
                new.append(t)
            tracks[code] = new[n:][::-1] + tracks.get(code, [])          # (KiCad lists the newest first)
            for x in spaces.values():
                for i in new[n:]:
                    x._add(i, i.GetNetCode() != x.code)
        box = pad.GetBoundingBox()
        box.Inflate(2 * _iu(opt["reach_mm"]) + via)
        have, parts = _own(tracks, pad, lid, opt)
        if _centre_pad(pad, lid, opt):
            for at in _inside(sp, pad, lid, via, box, _want(b, pad, lid, opt), [t.GetPosition() for t in parts], opt):
                keep(at)
        else:
            want = _want(b, pad, lid, opt) - have
            beside, ways = _neighbours(b, pad, box, tracks), None

            def walls_in(at):
                """A via there would take the last straight way out of a neighbour that still has to be wired."""
                ring = pcbnew.SHAPE_CIRCLE(at, via // 2)
                return any(w and all(t.Collide(ring, sp.clear) for t in w) for w in ways)
            near = sp.near(box)
            inward = _inward(pad, lid, thin + 2 * sp.clear)
            end = _to_centre_pad(sp, pad, lid, min(size.x, size.y), inward, near, opt) if inward else None
            if end is not None:
                keep(end, pad.GetPosition(), hole=False)
                want = 0
            for start, at in _sites(pad, lid, width, via, opt):
                if len(new) >= 2 * want:
                    break
                if inward and ((at - start).x * inward[0] + (at - start).y * inward[1] <= 0
                               or abs((at - start).x * inward[1]) + abs((at - start).y * inward[0]) > 1000):
                    continue
                if ways is None:
                    ways = [_ways_out(sp, q, on, w, near, _iu(opt["reach_mm"])) for q, on, w in beside]
                if sp.via_ok(at, near, own=pad) and not walls_in(at) and sp.track_ok(start, at, width, lid, near):
                    keep(at, start)
                    near, ways = sp.near(box), None
        if new:
            out["pads"] += 1
            out["uuids"] |= {x.m_Uuid.AsString() for x in new}
        elif not have:
            out["no_room"].append(name)
    if out["uuids"]:
        save(b, board_path)
    return out


def _remove(board_path: str, uuids: set) -> None:
    b = load(board_path)
    for t in [t for t in b.GetTracks() if t.m_Uuid.AsString() in uuids]:
        b.Delete(t)
    save(b, board_path)


def _whole_ways(b, todo: list) -> list[list]:
    """todo in whole ways, the longest first and vias last: tracks that meet end to end where nothing else does (no pad,
    no via, no third track) are one. To take one of them alone would leave its neighbour's round end grazing a pad or a
    via, which KiCad counts as joined: a supply pin on a sliver of copper. A way that goes on in a track that todo
    doesn't hold is left out."""
    tracks, pads = _by_net(b), {}
    for p in b.GetPads():
        pads.setdefault(p.GetNetCode(), []).append(p)

    def meets(t, q):
        same = [u for u in tracks[t.GetNetCode()] if u.IsOnLayer(t.GetLayer()) and u.m_Uuid.AsString() != t.m_Uuid.AsString()]
        if any(u.Type() == pcbnew.PCB_VIA_T and u.HitTest(q) for u in same) or any(
                p.HitTest(q) for p in pads.get(t.GetNetCode(), ()) if p.IsOnLayer(t.GetLayer())):
            return None
        on = [u for u in same if u.Type() != pcbnew.PCB_VIA_T and pcbnew.SEG(u.GetStart(), u.GetEnd()).Distance(q) <= 1000]
        ends = [u for u in on if min((e - q).EuclideanNorm() for e in (u.GetStart(), u.GetEnd())) <= 1000]
        return ends[0].m_Uuid.AsString() if len(on) == len(ends) == 1 else None

    way = {t.m_Uuid.AsString(): [t] for t in todo}
    stays = set()
    for t in todo:
        for q in (t.GetStart(), t.GetEnd()) if t.Type() != pcbnew.PCB_VIA_T else ():
            mine, other = way[t.m_Uuid.AsString()], meets(t, q)
            if other and other not in way:
                stays.add(t.m_Uuid.AsString())
            elif other and way[other] is not mine:
                mine += way[other]
                way.update({u.m_Uuid.AsString(): mine for u in way[other]})
    whole = {id(w): w for w in way.values()}.values()
    return sorted((w for w in whole if not stays & {t.m_Uuid.AsString() for t in w}),
                  key=lambda w: (w[0].Type() == pcbnew.PCB_VIA_T, -sum(t.GetLength() for t in w)))


def drop_needless(board_path: str, nets: set, mine: set, keep: set, options: dict | None = None) -> int:
    """Take away the tracks and vias in mine (uuids) on nets that no connection needs, the longest first; keep:
    uuids to leave alone, as are the vias a pad is to have. Returns how many went."""
    b, opt = load(board_path), chosen(OPTIONS, options, "pour_vias")
    base = _opens(b)
    gone, tracks = 0, _by_net(b)
    keep = keep | {t.m_Uuid.AsString() for p, lid in _pads(b, nets) for n, parts in [_own(tracks, p, lid, opt)]
                   if n <= _want(b, p, lid, opt) for t in parts}       # a big pad's second via carries its current: not needless
    at = lambda p: (p.x, p.y)  # noqa: E731
    for p, lid in _pads(b, nets):
        if _centre_pad(p, lid, opt):    # with one more than it is to have, those over are needless, not all
            vias = sorted(_own(tracks, p, lid, opt)[1], key=lambda t: (t.m_Uuid.AsString() in mine - keep, at(t.GetPosition())))
            keep = keep | {t.m_Uuid.AsString() for t in vias[:_want(b, p, lid, opt)]}
    todo = [t for t in b.GetTracks() if t.m_Uuid.AsString() in mine - keep and t.GetNetname() in nets]
    # (down to the place: which of two equal vias goes would otherwise hang on the order KiCad happens to list them in)
    todo.sort(key=lambda t: (-t.GetLength() if t.Type() != pcbnew.PCB_VIA_T else 1, t.GetNetname(), t.GetLayer(), at(t.GetStart()), at(t.GetEnd())))
    for way in _whole_ways(b, todo):
        for t in way:       # try without it, then put it back at once: the board must stay its owner
            b.Remove(t)
        needed = _opens(b) > base
        for t in way:
            b.Add(t)
        if not needed:
            for t in way:
                b.Delete(t)
            gone += len(way)
    if gone:
        save(b, board_path)
    return gone


def join_pour_pads(board_path: str, nets: set, mine: set, limits: dict | None = None, options: dict | None = None) -> dict:
    """The whole step after a routing run: nets, the poured nets it routed; mine, the uuids of what it laid. Vias
    beside the pads, KiCad's DRC on them, then the run's tracks that are needless now. The board is unchanged when
    the result would have more DRC errors or open connections than before."""
    from .guided_route import _drc_json
    from .routing import _fill

    def score(d):
        return (len(d.get("unconnected_items", [])),
                sum(1 for v in d.get("violations", []) if v.get("severity") == "error"))
    before = Path(board_path).read_bytes()
    was = score(_drc_json(board_path))
    new = add_pad_vias(board_path, nets, limits=limits, options=options)
    if not new["uuids"]:
        return {"pads_joined": 0, "no_room": new["no_room"]}
    forget(board_path)
    bad = {i["uuid"] for v in _drc_json(board_path).get("violations", []) if v.get("severity") == "error"
           for i in v.get("items", []) if i.get("uuid") in new["uuids"]}
    if bad:
        _remove(board_path, bad)
        forget(board_path)
    _fill(board_path)
    forget(board_path)
    joined, gone = Path(board_path).read_bytes(), drop_needless(board_path, nets, mine, new["uuids"], options)
    forget(board_path)
    now = score(_drc_json(board_path))
    if gone and (now[0] > was[0] or now[1] > was[1]):       # a pad may need the track that went as one of its spokes
        write_bytes(board_path, joined)
        forget(board_path)
        gone, now = 0, score(_drc_json(board_path))
    if now[0] > was[0] or now[1] > was[1]:
        write_bytes(board_path, before)
        forget(board_path)
        return {"pads_joined": 0, "undone": f"open connections {was[0]} -> {now[0]}, DRC errors {was[1]} -> {now[1]}"}
    _fill(board_path)
    forget(board_path)
    vias = sum(1 for t in load(board_path).GetTracks()
               if t.Type() == pcbnew.PCB_VIA_T and t.m_Uuid.AsString() in new["uuids"])
    return {"pads_joined": new["pads"], "vias": vias,
            "tracks_removed": gone, "no_room": new["no_room"]}
