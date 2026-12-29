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

    def __init__(self, b, code: int, via: int, drill: int, gap_mm: float = OPTIONS["gap_mm"][0]):
        self.b, self.code, self.via, self.drill, self.gap = b, code, via, drill, _iu(gap_mm)
        ds = b.GetDesignSettings()
        self.hole_clear, self.hole_hole = ds.m_HoleClearance, ds.m_HoleToHoleMin
        self.edge = max(ds.m_CopperEdgeClearance, _iu(0.2))
        self.layers = list(b.GetEnabledLayers().CuStack())
        net = b.FindNet(code)
        self.clear = max(ds.m_MinClearance, net.GetNetClassSlow().GetClearance())
        self.items = []         # (bbox, item, other net?, clearance)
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
            try:
                c = max(c, item.GetOwnClearance(item.GetLayer()))
            except Exception:  # noqa: BLE001  (a drawing has none of its own)
                pass
        self.items.append((item.GetBoundingBox(), item, foreign, c))

    def near(self, box):
        """Items whose box, widened by the largest clearance, meets box."""
        m = _iu(1.0)
        x0, y0, x1, y1 = box.GetLeft() - m, box.GetTop() - m, box.GetRight() + m, box.GetBottom() + m
        return [it for it in self.items if it[0].GetLeft() <= x1 and it[0].GetRight() >= x0
                and it[0].GetTop() <= y1 and it[0].GetBottom() >= y0]

    def via_ok(self, at, near, own=None) -> bool:
        """own: the pad the via serves; None for one placed inside it."""
        ring = pcbnew.SHAPE_CIRCLE(at, self.via // 2)
        hole = pcbnew.SHAPE_CIRCLE(at, self.drill // 2)
        if self.has_outline and not self.outline.Contains(at, -1, 0):
            return False
        if any(e.Distance(at) < self.via // 2 + self.edge for e in self.edges):
            return False
        if any(z.GetDoNotAllowVias() and z.Outline().Collide(at, self.via // 2) for z in self.no_via):
            return False
        for _, it, foreign, clear in near:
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

    def track_ok(self, a, c, width: int, lid: int, near) -> bool:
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


def _served(b, pad, lid: int, opt: dict) -> bool:
    """A via or plated hole of the pad's net stands in the pad, or at the end of a short track out of it."""
    net, shape = pad.GetNetCode(), pad.GetEffectiveShape(lid)
    mine = [t for t in b.GetTracks() if t.GetNetCode() == net]
    vias = [t.GetPosition() for t in mine if t.Type() == pcbnew.PCB_VIA_T] + \
           [q.GetPosition() for q in pad.GetParentFootprint().Pads() if q.GetNetCode() == net and q.HasHole()]
    near = [v for v in vias if shape.Collide(v, _iu(1.0))]
    if any(shape.Collide(v, 0) for v in near):
        return True
    ends = [(t.GetStart(), t.GetEnd()) for t in mine if t.Type() != pcbnew.PCB_VIA_T and t.IsOnLayer(lid)]
    centre = [q.GetEffectiveShape(lid) for q in pad.GetParentFootprint().Pads() if q.GetNetCode() == net
              and q.GetPosition() != pad.GetPosition() and q.IsOnLayer(lid) and _centre_pad(q, lid, opt)]
    if any(c.Collide(x, 0) and shape.Collide(y, 0) for c in centre for a, z in ends for x, y in ((a, z), (z, a))):
        return True
    return any((shape.Collide(a, 0) and (c - v).EuclideanNorm() < 2000) or
               (shape.Collide(c, 0) and (a - v).EuclideanNorm() < 2000) for v in near for a, c in ends)


def _centre_pad(pad, lid: int, opt: dict) -> bool:
    """The exposed pad under a chip: large, and with other pads on both sides of it."""
    if pad.GetEffectivePolygon(lid).Area() / 1e12 < opt["centre_pad_mm2"]:
        return False
    at = pad.GetPosition()
    others = [p.GetPosition() - at for p in pad.GetParentFootprint().Pads() if p.GetNumber() != pad.GetNumber()]
    return any(v.x > 0 for v in others) and any(v.x < 0 for v in others) and len(others) >= 6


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


def _neighbours(b, pad, box) -> list:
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
                if lid is not None and not _touched(b, q, lid):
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


def _touched(b, pad, lid: int) -> bool:
    """A track or via of the pad's net already ends in it."""
    shape = pad.GetEffectiveShape(lid)
    return any(shape.Collide(q, 0) for t in b.GetTracks() if t.GetNetCode() == pad.GetNetCode() and t.IsOnLayer(lid)
               for q in ((t.GetPosition(),) if t.Type() == pcbnew.PCB_VIA_T else (t.GetStart(), t.GetEnd())))


def _via_size(b, net: str) -> tuple[int, int]:
    """The net class's via, no smaller than the board's own minimums."""
    from .rules import net_class_widths
    ds, w = b.GetDesignSettings(), net_class_widths(b, net)
    drill = max(w["drill"], ds.m_MinThroughDrill)
    return max(w["via"], ds.m_ViasMinSize, drill + 2 * ds.m_ViasMinAnnularWidth), drill


def add_pad_vias(board_path: str, nets: set, untouched: bool = False, options: dict | None = None) -> dict:
    """The vias (and their stubs) for every pad of nets that lacks one; untouched: only for pads no copper reaches
    yet; options: see OPTIONS. {"uuids", "pads", "no_room": [pads]}."""
    from .rules import net_class_widths
    b, opt = load(board_path), chosen(OPTIONS, options, "pour_vias")
    out = {"uuids": set(), "pads": 0, "no_room": []}
    todo = [(p, lid) for p, lid in _pads(b, nets) if not _served(b, p, lid, opt) and not (untouched and _touched(b, p, lid))]
    spaces: dict = {}
    for pad, lid in todo:
        code = pad.GetNetCode()
        via, drill = _via_size(b, pad.GetNetname())
        if code not in spaces:
            spaces[code] = _Space(b, code, via, drill, opt["gap_mm"])
        sp = spaces[code]
        size = pad.GetSize(lid)
        thin = net_class_widths(b, pad.GetNetname())["track"]
        width = max(thin, min(size.x, size.y, via))
        area = pad.GetEffectivePolygon(lid).Area() / 1e12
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
            for x in spaces.values():
                for i in new[n:]:
                    x._add(i, i.GetNetCode() != x.code)
        box = pad.GetBoundingBox()
        box.Inflate(2 * _iu(opt["reach_mm"]) + via)
        if _centre_pad(pad, lid, opt):
            near = sp.near(box)
            pitch = opt["centre_pitch_mm"]
            nx, ny = (min(int((s / 1e6 - via / 1e6) / pitch) + 1, int(opt["centre_most"])) for s in (size.x, size.y))
            for i in range(nx):
                for j in range(ny):
                    at = _turned(_iu((i - (nx - 1) / 2) * pitch), _iu((j - (ny - 1) / 2) * pitch),
                                 pad.GetOrientation(), pad.ShapePos(lid))
                    if sp.via_ok(at, near):
                        keep(at)
                        near = sp.near(box)
        else:
            beside, ways = _neighbours(b, pad, box), None

            def walls_in(at):
                """A via there would take the last straight way out of a neighbour that still has to be wired."""
                ring = pcbnew.SHAPE_CIRCLE(at, via // 2)
                return any(w and all(t.Collide(ring, sp.clear) for t in w) for w in ways)
            want = 1 + (area > opt["two_from_mm2"]) + (area > opt["three_from_mm2"])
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
        else:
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
    def meets(t, q):
        same = [u for u in b.GetTracks() if u.GetNetCode() == t.GetNetCode() and u.IsOnLayer(t.GetLayer())
                and u.m_Uuid.AsString() != t.m_Uuid.AsString()]
        if any(u.Type() == pcbnew.PCB_VIA_T and u.HitTest(q) for u in same) or any(
                p.HitTest(q) for f in b.GetFootprints() for p in f.Pads()
                if p.GetNetCode() == t.GetNetCode() and p.IsOnLayer(t.GetLayer())):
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


def drop_needless(board_path: str, nets: set, mine: set, keep: set) -> int:
    """Take away the tracks and vias in mine (uuids) on nets that no connection needs, the longest first; keep:
    uuids to leave alone. Returns how many went."""
    b = load(board_path)
    base = _opens(b)
    gone = 0
    todo = [t for t in b.GetTracks() if t.m_Uuid.AsString() in mine - keep and t.GetNetname() in nets]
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


def join_pour_pads(board_path: str, nets: set, mine: set, options: dict | None = None) -> dict:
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
    new = add_pad_vias(board_path, nets, options=options)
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
    joined, gone = Path(board_path).read_bytes(), drop_needless(board_path, nets, mine, new["uuids"])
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
