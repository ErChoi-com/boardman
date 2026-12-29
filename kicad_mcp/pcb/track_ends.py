"""Routed track, seated: an end that only brushes the copper it is to join is carried on into it, a pad that a track
only brushes in passing gets a piece of its own, and a tail that joins nothing any more is cut off.

The router works on a grid and stops at the first point whose track touches its own net. Beside a via that can be a
touch of a few thousandths of a millimetre: joined for KiCad, and open on a board whose etching or drilling is a little off.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pcbnew

from ..app import cli, forget, load, save

STEP = 25000    # nm: how finely a pad's edge is looked for


def _drc_json(board_path: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="kmcp-dangle-", ignore_cleanup_errors=True) as tmp:      # a routing asks this hundreds of times
        rep = Path(tmp) / "drc.json"
        cli("pcb", "drc", "--format", "json", "--units", "mm", "--severity-all", "--refill-zones", "-o", str(rep),
            board_path, timeout=600)
        return json.loads(rep.read_text(encoding="utf-8"))


def _errors(board_path: str) -> tuple[int, set]:
    """(DRC errors and open connections, the uuids the errors name)."""
    d = _drc_json(board_path)
    bad = [v for v in d.get("violations", []) if v.get("severity") == "error"]
    return len(bad) + len(d.get("unconnected_items", [])), {i.get("uuid") for v in bad for i in v.get("items", [])}


def _inside(item, end, half: int):
    """The point in item a track that ends at `end` is to be carried on to: a via's middle, the nearest point of a
    track's centre line, half a width within a pad."""
    if isinstance(item, pcbnew.PCB_VIA):
        return item.GetPosition()
    if isinstance(item, pcbnew.PCB_TRACK):
        return pcbnew.SEG(item.GetStart(), item.GetEnd()).NearestPoint(end)
    to = item.GetPosition() - end
    n = max(1, int(to.EuclideanNorm() // STEP))
    at = lambda k: pcbnew.VECTOR2I(end.x + to.x * k // n, end.y + to.y * k // n)  # noqa: E731
    k = next((k for k in range(1, n) if item.HitTest(at(k))), n)
    return at(min(n, k + -(-half // STEP)))


def brushing(b, only=None) -> list[tuple]:
    """[(track, the point on it, the pad / via / track it only touches with its edge)] among the tracks `only` names (all)."""
    nets: dict[int, list] = {}
    for item in [*b.GetTracks(), *b.GetPads()]:
        nets.setdefault(item.GetNetCode(), []).append((item, item.GetBoundingBox()))
    out = []
    for t in b.GetTracks():
        if isinstance(t, pcbnew.PCB_VIA) or not t.GetNetCode() or only is not None and t.m_Uuid.AsString() not in only:
            continue
        layer, half = t.GetLayer(), t.GetWidth() // 2
        for end in (t.GetStart(), t.GetEnd()):
            near = [i for i, box in nets[t.GetNetCode()] if i.m_Uuid != t.m_Uuid and i.IsOnLayer(layer)
                    and box.GetInflated(half).Contains(end)]
            seated = [i for i in near if i.HitTest(end)]
            on = [t, *(s for s in seated if isinstance(s, pcbnew.PCB_TRACK))]
            for i in near:
                if any(i.HitTest(p) for s in on for p in (s.GetStart(), s.GetEnd())):
                    continue        # this track or one that goes on from here ends well in it
                if any(i.m_Uuid == s.m_Uuid for s in seated) or not i.GetEffectiveShape(layer).Collide(end, half):
                    continue
                if seated and isinstance(i, pcbnew.PCB_TRACK) and not isinstance(i, pcbnew.PCB_VIA):
                    continue        # it goes on in another track here: passing one by is no end
                if any(o.m_Uuid == i.m_Uuid and to.m_Uuid == t.m_Uuid for o, _, to in out):
                    continue        # two ends that touch each other want one piece between them
                out.append((t, end, i))
    done = {i.m_Uuid.AsString() for _, _, i in out}
    for i in [*b.GetPads(), *(t for t in b.GetTracks() if isinstance(t, pcbnew.PCB_VIA))]:
        if i.m_Uuid.AsString() not in done and i.GetNetCode():
            out += _passed_by(i, nets[i.GetNetCode()], only)
    poured = {z.GetNetCode() for z in b.Zones()}
    for code, items in nets.items():
        if code and code not in poured:
            out += _apart(items, out, only)
    return out


def _apart(items: list, found: list, only) -> list[tuple]:
    """Where two groups of a net's copper, each well joined in itself, hang together by the edge of a track alone, though
    every pad has a track that ends well in it: [(track, the point on it, what it touches)], one for each such pair."""
    group = {i.m_Uuid.AsString(): i.m_Uuid.AsString() for i, _ in items}

    def top(u):
        while group[u] != u:
            group[u] = u = group[group[u]]
        return u
    for t, _, i in found:
        if t.GetNetCode() == items[0][0].GetNetCode():
            group[top(t.m_Uuid.AsString())] = top(i.m_Uuid.AsString())
    plain = lambda i: isinstance(i, pcbnew.PCB_TRACK) and not isinstance(i, pcbnew.PCB_VIA)  # noqa: E731
    edges = []
    for k, (t, box) in enumerate(items):
        for i, ibox in items[k + 1:]:
            if not box.Intersects(ibox):
                continue
            if not plain(t):
                if plain(i):
                    t_, i_ = i, t
                else:           # a via in a pad, or pads on one another
                    lids = [x for x in t.GetLayerSet().CuStack() if i.IsOnLayer(x)]
                    if any(t.GetEffectiveShape(x).Collide(i.GetEffectiveShape(x), 0) for x in lids):
                        group[top(t.m_Uuid.AsString())] = top(i.m_Uuid.AsString())
                    continue
            else:
                t_, i_ = t, i
            if not i_.IsOnLayer(t_.GetLayer()):
                continue
            line, half = pcbnew.SEG(t_.GetStart(), t_.GetEnd()), t_.GetWidth() // 2
            if plain(i_):
                ends = [(t_, p, i_) for p in (t_.GetStart(), t_.GetEnd())] + [(i_, p, t_) for p in (i_.GetStart(), i_.GetEnd())]
                well = any(o.HitTest(p) for _, p, o in ends)
                gap = lambda e: (_inside(e[2], e[1], 0) - e[1]).EuclideanNorm()  # noqa: E731
                near = min(ends, key=gap)
                touch = gap(near) <= half + i_.GetWidth() // 2
            else:
                shape = i_.GetEffectiveShape(t_.GetLayer())
                well, touch, near = shape.Collide(line, 0), shape.Collide(line, half), (t_, line.NearestPoint(i_.GetPosition()), i_)
            if well:
                group[top(t_.m_Uuid.AsString())] = top(i_.m_Uuid.AsString())
            elif touch:
                edges.append((gap(near) if plain(i_) else 0, t_, i_, near))
    out = []
    for _, t, i, near in sorted(edges, key=lambda e: e[0]):
        a, c = top(t.m_Uuid.AsString()), top(i.m_Uuid.AsString())
        if a != c and (only is None or near[0].m_Uuid.AsString() in only):
            out.append(near)
            group[a] = c
    return out


def _passed_by(i, mates: list, only) -> list[tuple]:
    """A pad or via that is joined only by the edge of a track going past it: [(that track, its nearest point, i)]."""
    box, by = i.GetBoundingBox(), []
    for t, tbox in mates:
        if not isinstance(t, pcbnew.PCB_TRACK) or isinstance(t, pcbnew.PCB_VIA) or not i.IsOnLayer(t.GetLayer()) \
                or not tbox.Intersects(box):
            continue
        line, shape = pcbnew.SEG(t.GetStart(), t.GetEnd()), i.GetEffectiveShape(t.GetLayer())
        if shape.Collide(line, 0):
            return []           # one goes well into it
        if shape.Collide(line, t.GetWidth() // 2) and (only is None or t.m_Uuid.AsString() in only):
            by.append((t, line.NearestPoint(i.GetPosition()), i))
    return by[:1]


def seat_ends(board_path: str, had: set) -> int:
    """Carry the ends of the tracks that were not on the board before (had) on into what they only touch. A piece DRC
    objects to is taken away again, and all of them when that is not enough. Returns how many stayed."""
    b = load(board_path)
    touch = brushing(b, {t.m_Uuid.AsString() for t in b.GetTracks()} - had)
    if not touch:
        return 0
    (before, _), was, new = _errors(board_path), Path(board_path).read_bytes(), set()
    for t, end, item in touch:
        s = pcbnew.PCB_TRACK(b)
        s.SetStart(end), s.SetEnd(_inside(item, end, t.GetWidth() // 2))
        s.SetWidth(t.GetWidth()), s.SetLayer(t.GetLayer()), s.SetNetCode(t.GetNetCode())
        b.Add(s)
        new.add(s.m_Uuid.AsString())
    save(b, board_path)
    forget(board_path)
    after, named = _errors(board_path)
    if after > before:
        bad = new & named
        b = load(board_path)
        for t in [t for t in b.GetTracks() if t.m_Uuid.AsString() in bad]:
            b.Delete(t)
        save(b, board_path)
        forget(board_path)
        new -= bad
        if not bad or _errors(board_path)[0] > before:
            Path(board_path).write_bytes(was)
            forget(board_path)
            return 0
    return len(new)


def trim_tails(board_path: str, had: set) -> int:
    """A track whose end hangs free but whose body joins others (it was the way to a connection since laid another way) is
    cut back to the last thing it joins. Not the tracks in had. Undone when DRC finds more wrong after it. Returns how many."""
    d = _drc_json(board_path)
    loose = {i.get("uuid") for v in d.get("violations", []) if v.get("type") == "track_dangling" for i in v.get("items", [])[:1]} - had
    if not loose:
        return 0
    b, cut = load(board_path), 0
    (before, _), was = _errors(board_path), Path(board_path).read_bytes()
    for t in [t for t in b.GetTracks() if t.m_Uuid.AsString() in loose and t.GetClass() == "PCB_TRACK"]:
        a, z, lid, half = t.GetStart(), t.GetEnd(), t.GetLayer(), t.GetWidth() // 2
        line, long = pcbnew.SEG(a, z), max(t.GetLength(), 1.0)
        mates = [i for i in [*b.GetTracks(), *b.GetPads()] if i.GetNetCode() == t.GetNetCode() and i.m_Uuid != t.m_Uuid and i.IsOnLayer(lid)]
        at = []         # where along it something joins, 0 at its start and 1 at its end
        for i in mates:
            plain = isinstance(i, pcbnew.PCB_TRACK) and not isinstance(i, pcbnew.PCB_VIA)
            for p in (i.GetStart(), i.GetEnd()) if plain else (i.GetPosition(),):
                if t.HitTest(p) or not plain and i.GetEffectiveShape(lid).Collide(line, half):
                    at.append((line.NearestPoint(p) - a).EuclideanNorm() / long)
            if plain:
                at += [k for k, p in ((0.0, a), (1.0, z)) if i.HitTest(p)]
        if len(at) < 2 or max(at) - min(at) > 0.999 or (max(at) - min(at)) * long < 1000:
            continue
        on = lambda k: pcbnew.VECTOR2I(int(a.x + (z.x - a.x) * k), int(a.y + (z.y - a.y) * k))  # noqa: E731
        lo, hi = on(min(at)), on(max(at))
        t.SetStart(lo), t.SetEnd(hi)
        cut += 1
    if not cut:
        return 0
    save(b, board_path)
    forget(board_path)
    if _errors(board_path)[0] > before:
        Path(board_path).write_bytes(was)
        forget(board_path)
        return 0
    return cut


def drop_islands(board_path: str, had: set) -> int:
    """Delete the pieces of this run's copper that reach no pad. Copper taken up leaves such scraps in the middle of an old
    way; KiCad counts each as an open connection, and the next search has them in its way. Left alone: a piece with
    copper from before the run in it (had), and nets with a pour, whose vias join the pour and no track. Returns the pieces."""
    b = load(board_path)
    b.BuildConnectivity()
    joined, poured = b.GetConnectivity(), {z.GetNetname() for z in b.Zones()}
    seen, scrap, n = set(), [], 0
    for t in b.GetTracks():
        if t.m_Uuid.AsString() in seen or t.GetNetname() in poured:
            continue
        piece, todo, keep = [], [t], False
        while todo:
            x = todo.pop()
            uid = x.m_Uuid.AsString()
            if uid in seen:
                continue
            if x.Type() == pcbnew.PCB_PAD_T:
                keep = True
                continue
            seen.add(uid)
            keep |= uid in had
            piece.append(x)
            todo += joined.GetConnectedItems(x)
        if not keep:
            scrap += piece
            n += 1
    for t in scrap:
        b.Delete(t)
    if scrap:
        save(b, board_path)
        forget(board_path)
    return n
