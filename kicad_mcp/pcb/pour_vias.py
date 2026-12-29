"""Join surface-mount pads to a pour on another layer: a via of its own beside each pad, then the long tracks the
router strung between those pads taken away. A pad whose ground goes through centimetres of thin track to the next
ground pad has the inductance and resistance of that track; a via beside it has almost none.

The copper is only changed for the better: everything is judged by KiCad's connectivity and DRC, and the board is put
back as it was if that finds a new error or a connection opened."""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from ..app import forget, load, save

GAP = 0.1               # mm between a via's ring and the pad it serves, so solder isn't drawn into the hole
REACH = 2.0             # mm from the pad's edge to the furthest via tried
STEP = 0.1
BIG_PADS = ((1.5, 1), (4.0, 2), (float("inf"), 3))   # pad area up to (mm2) -> vias beside it
CENTRE_PAD = 3.0        # mm2: an exposed pad under a chip gets its vias inside, in a grid
CENTRE_PITCH, CENTRE_MAX = 1.2, 3
FINE_GAP = 0.45         # mm between neighbouring pads: below it a via on the outer side walls the neighbours in


def _iu(v: float) -> int:
    return int(round(v * 1e6))


class _Space:
    """What a new via or stub of one net has to keep clear of."""

    def __init__(self, b, code: int, via: int, drill: int, limits: dict | None = None):
        self.b, self.code, self.via, self.drill = b, code, via, drill
        ds = b.GetDesignSettings()
        self.hole_clear, self.hole_hole = ds.m_HoleClearance, ds.m_HoleToHoleMin
        self.edge = max(ds.m_CopperEdgeClearance, _iu(0.2))
        self.layers = list(b.GetEnabledLayers().CuStack())
        net = b.FindNet(code)
        self.limits = limits or {}          # net -> what the conditions ask of it (pcb/route_conditions.py)
        mine = self.limits.get(net.GetNetname()) or {}
        self.clear = max(ds.m_MinClearance, net.GetNetClassSlow().GetClearance(), _iu(mine.get("clearance") or 0))
        self.outside = [[_iu(v) for v in box] for box in mine.get("area") or ()]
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
            if item.IsConnected():
                c = max(c, _iu((self.limits.get(item.GetNetname()) or {}).get("clearance") or 0))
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
        if self.has_outline and not self.outline.Contains(at, -1, 0) or self._shut(at, at, self.via // 2):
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
                    if own is not None and it.Type() == pcbnew.PCB_PAD_T and shape.Collide(ring, _iu(GAP) - 1000):
                        return False        # touching any pad of the net would draw its solder off
            if it.HasHole() and it.GetEffectiveHoleShape().Collide(hole, self.hole_hole):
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


def _sites(pad, lid: int, width: int, via: int):
    """(start on the pad, via centre) pairs, nearest first: straight out of each side of the pad and at 45 degrees
    off its corners, in the pad's own frame."""
    size, at, rot = pad.GetSize(lid), pad.ShapePos(lid), pad.GetOrientation()
    hx, hy = size.x / 2, size.y / 2
    out = []
    first = _iu(GAP) + via / 2
    n = int(_iu(REACH) / _iu(STEP)) + 1
    ix, iy = max(hx - width / 2, 0), max(hy - width / 2, 0)
    for k in range(n):
        d = first + k * _iu(STEP)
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


def _own(b, pad, lid: int) -> tuple[int, list]:
    """(how many ways down to its pour the pad has, the vias and tracks that make them): a via or plated hole of its net
    in it or at the end of a short track out of it, or a track to its part's exposed pad (that is enough: it has its own)."""
    net, shape = pad.GetNetCode(), pad.GetEffectiveShape(lid)
    mine = [t for t in b.GetTracks() if t.GetNetCode() == net]
    vias = [(t.GetPosition(), t) for t in mine if t.Type() == pcbnew.PCB_VIA_T] + \
           [(q.GetPosition(), None) for q in pad.GetParentFootprint().Pads() if q.GetNetCode() == net and q.HasHole()]
    if _centre_pad(pad, lid):       # its vias are inside: one at the end of a track out of it carries no heat
        inside = [(v, t) for v, t in vias if shape.Collide(v, 0)]
        return len(inside), [t for _, t in inside if t]
    near = [(v, t) for v, t in vias if shape.Collide(v, _iu(1.0))]
    ends = [(t.GetStart(), t.GetEnd(), t) for t in mine if t.Type() != pcbnew.PCB_VIA_T and t.IsOnLayer(lid)]
    centre = [q.GetEffectiveShape(lid) for q in pad.GetParentFootprint().Pads() if q.GetNetCode() == net
              and q.GetPosition() != pad.GetPosition() and q.IsOnLayer(lid) and _centre_pad(q, lid)]
    for a, z, t in ends:
        if any(c.Collide(x, 0) and shape.Collide(y, 0) for c in centre for x, y in ((a, z), (z, a))):
            return BIG_PADS[-1][1], [t]
    n, parts = 0, []
    for v, via in near:
        stub = [t for a, c, t in ends if shape.Collide(a, 0) and (c - v).EuclideanNorm() < 2000
                or shape.Collide(c, 0) and (a - v).EuclideanNorm() < 2000]
        if stub or shape.Collide(v, 0):
            n += 1
            parts += [*([via] if via else []), *stub]
    return n, parts


def _want(pad, lid: int) -> int:
    """How many vias a pad of its size is to have: beside it, or inside it when it is the exposed one under a chip."""
    if _centre_pad(pad, lid):
        return math.prod(_grid(pad, lid))
    area = pad.GetEffectivePolygon(lid).Area() / 1e12
    return 1 if _inward(pad, lid) else next(n for a, n in BIG_PADS if area <= a)


def _grid(pad, lid: int, via: int = 450000) -> tuple[int, int]:
    size = pad.GetSize(lid)
    return tuple(min(int((s - via) / 1e6 / CENTRE_PITCH) + 1, CENTRE_MAX) for s in (size.x, size.y))


def _inside(sp, pad, lid: int, via: int, box, want: int, have: list):
    """The places for the vias of an exposed pad, one at a time (each is laid before the next is looked for): its grid,
    and for each of those that is taken, by a track on another layer for one, the free place nearest the middle that
    keeps two thirds of the grid's pitch from the vias it has."""
    size, rot, at = pad.GetSize(lid), pad.GetOrientation(), pad.ShapePos(lid)
    nx, ny = _grid(pad, lid)
    grid = [((i - (nx - 1) / 2) * CENTRE_PITCH, (j - (ny - 1) / 2) * CENTRE_PITCH) for i in range(nx) for j in range(ny)]
    hx, hy = ((s - via) / 2e6 for s in (size.x, size.y))
    mx, my = int(hx / STEP), int(hy / STEP)
    rest = sorted(((i * STEP, j * STEP) for i in range(-mx, mx + 1) for j in range(-my, my + 1)), key=lambda p: p[0] ** 2 + p[1] ** 2)
    apart = _iu(CENTRE_PITCH * 2 / 3)
    for x, y in grid + rest:
        if len(have) >= want:
            return
        p = _turned(_iu(x), _iu(y), rot, at)
        if all((p - v).EuclideanNorm() >= apart for v in have) and sp.via_ok(p, sp.near(box)):
            have.append(p)
            yield p


def _centre_pad(pad, lid: int) -> bool:
    """The exposed pad under a chip: large, and with other pads on both sides of it."""
    if pad.GetEffectivePolygon(lid).Area() / 1e12 < CENTRE_PAD:
        return False
    at = pad.GetPosition()
    others = [p.GetPosition() - at for p in pad.GetParentFootprint().Pads() if p.GetNumber() != pad.GetNumber()]
    return any(v.x > 0 for v in others) and any(v.x < 0 for v in others) and len(others) >= 6


def cooling(b, nets: set) -> set:
    """The uuids of the vias in the exposed pads of nets."""
    return {t.m_Uuid.AsString() for p, lid in _pads(b, nets) if _centre_pad(p, lid) for t in _own(b, p, lid)[1]}


def _inward(pad, lid: int):
    """For a pad in a fine-pitch row, the direction from it to the middle of its part; None for any other pad."""
    fp, shape = pad.GetParentFootprint(), pad.GetEffectiveShape(lid)
    others = [p for p in fp.Pads() if p.IsOnLayer(lid) and p.GetPosition() != pad.GetPosition()]
    if len(others) < 5 or not any(shape.Collide(p.GetEffectiveShape(lid), _iu(FINE_GAP)) for p in others):
        return None
    pts = [p.GetPosition() for p in others]
    mid = pcbnew.VECTOR2I(sum(q.x for q in pts) // len(pts), sum(q.y for q in pts) // len(pts))
    v = mid - pad.GetPosition()
    size = pad.GetBoundingBox()
    long_x = size.GetWidth() > size.GetHeight()         # a pad in a row points along its length
    return (math.copysign(1, v.x), 0) if long_x else (0, math.copysign(1, v.y))


def _to_centre_pad(sp, pad, lid: int, width: int, inward, near):
    """The end of a straight track from the pad to its part's exposed pad on the same net, if one fits."""
    for q in pad.GetParentFootprint().Pads():
        if q.GetNetCode() == pad.GetNetCode() and q.IsOnLayer(lid) and _centre_pad(q, lid):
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


def _via_size(b, net: str) -> tuple[int, int]:
    """The net class's via, no smaller than the board's own minimums."""
    from .rules import net_class_widths
    ds, w = b.GetDesignSettings(), net_class_widths(b, net)
    drill = max(w["drill"], ds.m_MinThroughDrill)
    return max(w["via"], ds.m_ViasMinSize, drill + 2 * ds.m_ViasMinAnnularWidth), drill


def add_pad_vias(board_path: str, nets: set, exposed: bool = False, limits: dict | None = None) -> dict:
    """The vias (and their stubs) for every pad of nets that lacks one; exposed: only those under a chip's exposed pad.
    {"uuids", "pads", "no_room": [pads]}."""
    from .rules import net_class_widths
    b = load(board_path)
    out = {"uuids": set(), "pads": 0, "no_room": []}
    todo = [(p, lid) for p, lid in _pads(b, nets) if (not exposed or _centre_pad(p, lid)) and _own(b, p, lid)[0] < _want(p, lid)]
    spaces: dict = {}
    for pad, lid in todo:
        code = pad.GetNetCode()
        via, drill = _via_size(b, pad.GetNetname())
        via = max(via, _iu(((limits or {}).get(pad.GetNetname()) or {}).get("via size") or 0))
        if code not in spaces:
            spaces[code] = _Space(b, code, via, drill, limits)
        sp = spaces[code]
        size = pad.GetSize(lid)
        width = max(net_class_widths(b, pad.GetNetname())["track"], min(size.x, size.y, via))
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
        box.Inflate(_iu(REACH) + via)
        if _centre_pad(pad, lid):
            have = [t.GetPosition() for t in _own(b, pad, lid)[1]]
            had = len(have)
            for at in _inside(sp, pad, lid, via, box, _want(pad, lid), have):
                keep(at)
            have = had
        else:
            have = _own(b, pad, lid)[0]
            want = _want(pad, lid) - have
            near = sp.near(box)
            inward = _inward(pad, lid)
            end = _to_centre_pad(sp, pad, lid, min(size.x, size.y), inward, near) if inward else None
            if end is not None:
                keep(end, pad.GetPosition(), hole=False)
                want = 0
            for start, at in _sites(pad, lid, width, via):
                if len(new) >= 2 * want:
                    break
                if inward and ((at - start).x * inward[0] + (at - start).y * inward[1] <= 0
                               or abs((at - start).x * inward[1]) + abs((at - start).y * inward[0]) > 1000):
                    continue
                if sp.via_ok(at, near, own=pad) and sp.track_ok(start, at, width, lid, near):
                    keep(at, start)
                    near = sp.near(box)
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


def drop_needless(board_path: str, nets: set, mine: set, keep: set) -> int:
    """Take away the tracks and vias in mine (uuids) on nets that no connection needs, the longest first; keep:
    uuids to leave alone, as are the vias a pad is to have. Returns how many went."""
    b = load(board_path)
    base = _opens(b)
    gone = 0
    keep = keep | {t.m_Uuid.AsString() for p, lid in _pads(b, nets) for n, parts in [_own(b, p, lid)]
                   if n <= _want(p, lid) for t in parts}       # a big pad's second via carries its current: not needless
    at = lambda p: (p.x, p.y)  # noqa: E731
    for p, lid in _pads(b, nets):
        if _centre_pad(p, lid):         # with one more than it is to have, those over are needless, not all
            vias = sorted(_own(b, p, lid)[1], key=lambda t: (t.m_Uuid.AsString() in mine - keep, at(t.GetPosition())))
            keep = keep | {t.m_Uuid.AsString() for t in vias[:_want(p, lid)]}
    todo = [t for t in b.GetTracks() if t.m_Uuid.AsString() in mine - keep and t.GetNetname() in nets]
    # (down to the place: which of two equal vias goes would otherwise hang on the order KiCad happens to list them in)
    for t in sorted(todo, key=lambda t: (-t.GetLength() if t.Type() != pcbnew.PCB_VIA_T else 1, t.GetNetname(), t.GetLayer(), at(t.GetStart()), at(t.GetEnd()))):
        b.Remove(t)         # try without it, then put it back at once: the board must stay its owner
        needed = _opens(b) > base
        b.Add(t)
        if not needed:
            b.Delete(t)
            gone += 1
    if gone:
        save(b, board_path)
    return gone


def join_pour_pads(board_path: str, nets: set, mine: set, limits: dict | None = None) -> dict:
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
    new = add_pad_vias(board_path, nets, limits=limits)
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
    gone = drop_needless(board_path, nets, mine, new["uuids"])
    forget(board_path)
    now = score(_drc_json(board_path))
    if now[0] > was[0] or now[1] > was[1]:
        Path(board_path).write_bytes(before)
        forget(board_path)
        return {"pads_joined": 0, "undone": f"open connections {was[0]} -> {now[0]}, DRC errors {was[1]} -> {now[1]}"}
    _fill(board_path)
    forget(board_path)
    vias = sum(1 for t in load(board_path).GetTracks()
               if t.Type() == pcbnew.PCB_VIA_T and t.m_Uuid.AsString() in new["uuids"])
    return {"pads_joined": new["pads"], "vias": vias,
            "tracks_removed": gone, "no_room": new["no_room"]}
