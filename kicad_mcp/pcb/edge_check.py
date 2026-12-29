"""Edge connectors: a cable plugs into a USB, barrel, RJ45, audio or edge-mount coax socket from
outside the board, so the socket's mouth must sit on the board edge (flush or past it). The mouth
is the footprint's "PCB Edge" marker where the library gives one, otherwise the body side away from
its pads (the pads sit at the back)."""
from __future__ import annotations

import functools
import re

from ..app import FOOTPRINT_DIR, load, mcp
from .placer import MOUNT_PAD

# footprint libraries whose parts take a cable from outside the board
EDGE_LIBS = ("Connector_USB", "Connector_BarrelJack", "Connector_RJ", "Connector_Audio", "Connector_Coaxial")
PLUG_ROOM_MM = 10.0     # a plug that lies on the board may stand this far from the edge it faces: room for a hand's plug and cable
_TOL = 0.1   # mm the mouth may sit inside the edge (rounding, grid)
_DIRS = {(-1, 0): "left", (1, 0): "right", (0, -1): "top", (0, 1): "bottom"}


def _mm(v) -> float:
    return v / 1e6


def _body(fp):
    """The part's body box on the board, (x0, y0, x1, y1) mm: its F.Fab outline (B.Fab on the
    bottom), else its courtyard, else its bounding box."""
    import pcbnew
    fab, crt = (pcbnew.B_Fab, pcbnew.B_CrtYd) if fp.IsFlipped() else (pcbnew.F_Fab, pcbnew.F_CrtYd)
    for layer in (fab, crt):
        boxes = []
        for g in fp.GraphicalItems():
            if g.GetLayer() == layer and g.GetClass() == "PCB_SHAPE":
                bb = g.GetBoundingBox()
                bb.Inflate(-(g.GetWidth() // 2))   # the drawn line's centre, not its stroke
                boxes.append(bb)
        if boxes:
            return (min(_mm(b.GetLeft()) for b in boxes), min(_mm(b.GetTop()) for b in boxes),
                    max(_mm(b.GetRight()) for b in boxes), max(_mm(b.GetBottom()) for b in boxes))
    b = fp.GetBoundingBox(False)
    return _mm(b.GetLeft()), _mm(b.GetTop()), _mm(b.GetRight()), _mm(b.GetBottom())


def _square(fp) -> bool:
    rot = fp.GetOrientationDegrees() % 90
    return min(rot, 90 - rot) <= 1e-6


def _mouth(fp):
    """(face midpoint (x, y), outward unit direction (dx, dy)) in board mm, or None when the mouth
    can't be told (a vertical socket: its pads all round the body) or the part isn't square to the
    board."""
    import pcbnew
    if not _square(fp):
        return None
    if "vertical" in str(fp.GetFPID().GetLibItemName()).lower() and not is_marked(fp):
        return None   # it takes its plug from above, wherever its pads sit (vertical RJ45, USB, BNC)
    x0, y0, x1, y1 = _body(fp)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    marker = next((g for g in fp.GraphicalItems() if g.GetClass() == "PCB_TEXT" and "pcb edge" in g.GetText().lower()),
                  None)
    pads = [p for p in fp.Pads() if p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH and not MOUNT_PAD.match(p.GetNumber() or "")]
    px = sum(_mm(p.GetPosition().x) for p in pads) / len(pads) if pads else cx
    py = sum(_mm(p.GetPosition().y) for p in pads) / len(pads) if pads else cy
    if marker is not None:   # the library's own mark: it lies on the edge line, away from the pads
        fx, fy = _mm(marker.GetPosition().x), _mm(marker.GetPosition().y)
        mx, my = fx - px, fy - py
        if abs(mx) < 1e-3 and abs(my) < 1e-3:
            return None
        return (fx, fy), ((1 if mx > 0 else -1, 0) if abs(mx) >= abs(my) else (0, 1 if my > 0 else -1))
    if not pads:
        return None
    px, py = px - cx, py - cy
    # the pads must clearly sit at one end: a quarter of the body's length along that axis
    if abs(px) >= abs(py) and abs(px) >= (x1 - x0) / 4:
        d = (-1 if px > 0 else 1, 0)
    elif abs(py) > abs(px) and abs(py) >= (y1 - y0) / 4:
        d = (0, -1 if py > 0 else 1)
    else:
        return None
    return (x0 if d[0] < 0 else x1 if d[0] > 0 else cx, y0 if d[1] < 0 else y1 if d[1] > 0 else cy), d


def _outline_segments(b):
    import pcbnew
    poly = pcbnew.SHAPE_POLY_SET()
    if not b.GetBoardPolygonOutlines(poly, False) or poly.OutlineCount() == 0:
        return []
    segs = []
    for i in range(poly.OutlineCount()):
        ol = poly.Outline(i)
        n = ol.PointCount()
        pts = [(_mm(ol.CPoint(k).x), _mm(ol.CPoint(k).y)) for k in range(n)]
        segs += [(pts[k], pts[(k + 1) % n]) for k in range(n)]
    return segs


def _to_edge(segs, at, d):
    """Signed distance from `at` along d to the board edge it faces: positive when the edge lies
    ahead (the mouth is set back), negative when the mouth is already past it. None if no edge."""
    x, y = at
    best = None
    for (ax, ay), (bx, by) in segs:
        if d[0]:   # a horizontal ray meets the segment where its y = the ray's y
            if (ay - y) * (by - y) > 0 or ay == by:
                continue
            t = ax + (y - ay) * (bx - ax) / (by - ay) - x
            s = t * d[0]
        else:
            if (ax - x) * (bx - x) > 0 or ax == bx:
                continue
            t = ay + (x - ax) * (by - ay) / (bx - ax) - y
            s = t * d[1]
        # the nearest crossing ahead, or (when none is ahead) the one just behind
        if best is None or (s >= -_TOL and (best < -_TOL or s < best)) or (best < -_TOL and s > best):
            best = s
    return best


@functools.lru_cache(maxsize=None)
def _edge_name(name: str) -> bool:
    """Is `name` a footprint of one of the EDGE_LIBS in KiCad's library?"""
    return any((FOOTPRINT_DIR / f"{lib}.pretty" / f"{name}.kicad_mod").is_file() for lib in EDGE_LIBS)


def is_marked(fp) -> bool:
    """The footprint carries the library's "PCB Edge" text where the board edge goes."""
    return any(g.GetClass() == "PCB_TEXT" and "pcb edge" in g.GetText().lower() for g in fp.GraphicalItems())


def is_edge_connector(fp) -> bool:
    """A socket a cable plugs into from outside the board: marked, from an edge library, or a
    project copy of such a footprint (it keeps the library's name)."""
    lib, name = str(fp.GetFPID().GetLibNickname()), str(fp.GetFPID().GetLibItemName())
    return is_marked(fp) or lib in EDGE_LIBS or _edge_name(name)


def _lies_down(fp) -> bool:
    """A plug or header that lies on the board, its cable leaving along it (JST, Molex, a right-angle header): it needs no
    edge right at its mouth, but free space before it."""
    lib, name = str(fp.GetFPID().GetLibNickname()), str(fp.GetFPID().GetLibItemName()).lower()
    return lib.startswith("Connector") and "horizontal" in name and not is_edge_connector(fp)


def _from_above(fp) -> bool:
    """A socket that takes its plug from above, by its footprint's name or the library's description: no edge needed."""
    name = str(fp.GetFPID().GetLibItemName()).lower()
    return "vertical" in name or "horizontal" not in name and bool(re.search(r"\bvert(ical)?\b", fp.GetLibDescription(), re.I))


def _over_the_board(ahead, behind) -> bool:
    """The opening looks over more of the board than a hand and a cable need, with a nearer edge behind it."""
    return ahead is not None and behind is not None and ahead > max(behind, PLUG_ROOM_MM)


def edge_connectors(board) -> list[dict]:
    """Each edge connector on a loaded board: ref, footprint, mouth side, how far its mouth sits
    inside the board edge (mm, negative = past it) and the move that makes it flush."""
    segs = _outline_segments(board)
    out = []
    for fp in board.GetFootprints():
        marked = is_marked(fp)
        if not is_edge_connector(fp):
            continue
        m = _mouth(fp)
        e = {"ref": fp.GetReference(), "footprint": fp.GetFPIDAsString(), "marked": marked}
        if m is None:
            if _from_above(fp):
                e["note"] = "vertical: it takes its plug from above"
            elif not _square(fp):
                e["not_checked"] = "not checked whether its mouth is on the board edge, as it isn't square to the board"
            else:
                e["not_checked"] = ("not checked whether its mouth is on the board edge: which side that is can't be told from the footprint. "
                                    "Look at it, or give it a footprint with a PCB Edge marker (the fit_edge_connector prompt)")
        else:
            at, d = m
            gap = _to_edge(segs, at, d)
            e.update(faces=_DIRS[d], mouth=[round(at[0], 3), round(at[1], 3)])
            if gap is None:
                e["note"] = f"no board edge lies {_DIRS[d]} of its mouth"
            else:
                e["set_back_mm"] = round(gap, 3) + 0.0   # + 0.0: no -0.0
                e["turned_in"] = _over_the_board(gap, _to_edge(segs, at, (-d[0], -d[1])))
                e["move_mm"] = [round(gap * d[0], 3) + 0.0, round(gap * d[1], 3) + 0.0]
        out.append(e)
    for fp in board.GetFootprints():
        if _lies_down(fp) and (m := _mouth(fp)):
            at, d = m
            ahead, behind = _to_edge(segs, at, d), _to_edge(segs, at, (-d[0], -d[1]))
            e = {"ref": fp.GetReference(), "footprint": fp.GetFPIDAsString(), "faces": _DIRS[d], "marked": False}
            e["turned_in"] = _over_the_board(ahead, behind)
            if e["turned_in"]:
                e["inwards"] = (f"its cable side faces {_DIRS[d]}, over {ahead:.0f} mm of board, with an edge {behind:.0f} mm behind it: "
                                "turn it round, or no plug gets in past the parts before it")
            out.append(e)
    return out


@mcp.tool()
def check_edge_connectors(board_path: str) -> dict:
    """Is every edge connector's mouth on the board edge? A socket a cable plugs into (USB, barrel
    jack, RJ45, audio, edge coax, or any footprint with a "PCB Edge" marker) must have its mouth
    flush with the edge or past it, or the plug can't seat. Fails each one whose mouth sits more
    than 0.1 mm inside the edge, or faces no edge, with move_mm, the move (move footprint by) that
    makes it flush. A vertical socket, which takes its plug from above, is only a note. One whose mouth
    can't be told from its footprint, or that isn't square to the board, is listed in not_checked.
    A plug that lies on the board (JST, Molex, a right-angle header) needs no edge at its mouth, but fails when it faces
    inwards, over the board, with an edge behind it.
    A project copy of a library socket (same footprint name) counts as that socket.
    auto_place seats a socket whose mouth it can tell on an edge it fits, marked or not (one that
    fits no edge is placed inside the board like any part, or left in `unplaced`: this check then
    fails it); a mouth it can't tell (most barrel jacks, many RJ45s) is
    placed like any connector. With no "PCB Edge" marker the mouth is taken as the body's end, which
    is flush: most real sockets are meant to overhang by 0.5-1.5 mm, which only the marker tells.
    Such a footprint also keeps its silk past the mouth, so flush on the edge it leaves DRC
    "silkscreen clipped by board edge" (fab_package's silk_edge): the fit_edge_connector prompt makes
    a project copy with the marker and without that silk.
    Returns {passed (null: nothing failed, but not all could be checked), connectors [{ref, footprint,
    faces, set_back_mm, move_mm}], failures, not_checked, notes}."""
    b = load(board_path)
    rows = edge_connectors(b)
    fails, notes, unknown = [], [], []
    for e in rows:
        if "inwards" in e:
            fails.append(f"{e['ref']} ({e['footprint']}): {e['inwards']}")
        elif "set_back_mm" not in e and not {"not_checked", "note"} & set(e):
            continue                # a plug that lies down and faces its edge
        elif "not_checked" in e:
            unknown.append(f"{e['ref']} ({e['footprint']}): {e['not_checked']}")
        elif "note" in e:
            (fails if "no board edge" in e["note"] else notes).append(f"{e['ref']}: {e['note']}")
        elif e["set_back_mm"] > _TOL:
            fails.append(f"{e['ref']} ({e['footprint']}): its mouth faces {e['faces']} but sits {e['set_back_mm']} mm "
                         f"inside the board edge, so a plug may not seat: move it by {e['move_mm']} mm"
                         + ("" if e["marked"] else ", or follow the fit_edge_connector prompt (its footprint has no "
                            "PCB Edge marker)"))
    return {"passed": False if fails else None if unknown else True, "connectors": rows, "failures": fails, "not_checked": unknown,
            "notes": notes}

