"""Routed track, seated: an end that only brushes the copper it is to join is carried on into it, and a pad that a track
only brushes in passing gets a piece of its own.

The router works on a grid and stops at the first point whose track touches its own net. Beside a via that can be a
touch of a few thousandths of a millimetre: joined for KiCad, and open on a board whose etching or drilling is a little off.
"""
from __future__ import annotations

from pathlib import Path

import pcbnew

from .app import forget, load, save

STEP = 25000    # nm: how finely a pad's edge is looked for


def _errors(board_path: str) -> tuple[int, set]:
    """(DRC errors and open connections, the uuids the errors name)."""
    from .guided_route import _drc_json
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
                out.append((t, end, i))
    done = {i.m_Uuid.AsString() for _, _, i in out}
    for i in [*b.GetPads(), *(t for t in b.GetTracks() if isinstance(t, pcbnew.PCB_VIA))]:
        if i.m_Uuid.AsString() not in done and i.GetNetCode():
            out += _passed_by(i, nets[i.GetNetCode()], only)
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
