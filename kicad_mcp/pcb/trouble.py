"""What is wrong with a board as it stands, said so that the next try can do better: one report for the placer's own loop and for
whoever steers it.

    open     every connection KiCad's own check still finds open (all nets, zones filled): its two ends, what stands closest round the
             end that is worse off, and how many mm are missing there for one more via with its clearances
    limits   every limit of the placement that is missed (kept.py), and what stands in the way of mending it
    full     where more track is wanted than there is room for (track_room.py)
    room     {part: mm}: what to give auto_place as constraints.room so that the next layout leaves that room

How much is missing at an end: the widest free gap round its pad, to the bodies and pads of other parts on its side and to the
through pads of all, against what one via with a clearance on both sides takes. Where that is there already, tracks took it, so a via's room
more is asked for all the same. Time grows with open ends x parts."""
from __future__ import annotations

import math
import re

from . import bounds as B
from . import part as P
from . import via_room as V
from .part_gaps import rect_gap, serves

CHIP = 8                # a part with so many pads has sides that its pins leave through
ROUND = 3               # as many of the parts closest to an end are named, at most


def _ends(items, by) -> list[dict]:
    """The two sides of an open connection: {pad, ref, net, at}. A track's or a zone's end belongs to the nearest pad of its net."""
    out = []
    for i in items:
        text, at = i.get("description", ""), i.get("pos") or {}
        net = (re.search(r"\[([^\]]*)\]", text) or [None, ""])[1]
        x, y = at.get("x", 0.0), at.get("y", 0.0)
        got = re.search(r"[Pp]ad (\S+) .*? of (\S+)", text)
        if got and got[2] in by:
            out.append({"pad": f"{got[2]}.{got[1]}", "ref": got[2], "net": net, "at": [round(x, 2), round(y, 2)]})
            continue
        near = min(((math.hypot(px - x, py - y), p.ref, str(pd.get("num"))) for p in by.values() for pd in p.pads if pd.get("net") == net
                    for px, py in (p.pad_pos(pd),)), default=None)
        if near:
            out.append({"pad": f"{near[1]}.{near[2]}", "ref": near[1], "net": net, "at": [round(x, 2), round(y, 2)]})
    return out


def _side(p, pd, x, y, by, tech) -> tuple[float, list[str], int]:
    """A chip's pad gets away through the strip in front of its side: (mm that strip is too shallow, the parts that stand in it, which side)."""
    s = p.solid_rect()
    k = min(range(4), key=lambda i: (x - s[0], y - s[1], s[2] - x, s[3] - y)[i])
    axis, edge = k % 2, s[k]
    at = [p.pad_pos(o) for o in p.pads if o.get("net") and not o["net"].startswith("unconnected-") and not P.is_ground(o["net"])]
    row = [a for a in at if abs(a[axis] - (x, y)[axis]) < 0.3]
    long = s[3 - axis] - s[1 - axis]
    deep = B.fan_out(len(row), long, tech)
    strip = [s[0], s[1], s[2], s[3]]
    strip[k], strip[(k + 2) % 4] = (edge - deep, edge) if k < 2 else (edge + deep, edge)
    hit = []
    for q in by.values():
        if q is p or not q.pads or not (q.side == p.side or q.through()):
            continue
        o = q.solid_rect()
        if o[0] < strip[2] and o[2] > strip[0] and o[1] < strip[3] and o[3] > strip[1]:
            hit.append((round(max(edge - o[k + 2] if k < 2 else o[k - 2] - edge, 0.0), 3), q.ref))
    hit.sort()
    return (deep - hit[0][0] if hit else 0.0), [ref for _, ref in hit], k


def _round(end, by, need: float, tech: dict) -> tuple[float, list[str], int]:
    """(mm missing for a via beside that pad, the parts that stand closest to it, the side of a chip it is on)."""
    p = by[end["ref"]]
    pd = next((q for q in p.pads if str(q.get("num")) == end["pad"].rpartition(".")[2] and q.get("net") == end["net"]), None)
    if pd is None:
        return need, [], 0
    x, y = p.pad_pos(pd)
    w, h = pd.get("w", 0) / 2, pd.get("h", 0) / 2
    if p.rot % 180 == 90:
        w, h = h, w
    r = x - w, y - h, x + w, y + h
    if len(p.pads) >= CHIP:
        return _side(p, pd, x, y, by, tech)
    near = sorted((round(rect_gap(r, q.solid_rect()), 3), q.ref) for q in by.values() if q is not p and q.pads and (q.side == p.side or q.through() or p.through()))
    close = [(g, ref) for g, ref in near if g < 2 * need][:ROUND]
    # the way out: the free gap to the nearest thing in each of the four directions, the widest of them
    free = []
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        lane = (r[2], r[1], r[2] + need, r[3]) if dx > 0 else (r[0] - need, r[1], r[0], r[3]) if dx < 0 else (r[0], r[3], r[2], r[3] + need) if dy > 0 else (r[0], r[1] - need, r[2], r[1])
        hit = [max((o[0] - r[2]) * (dx > 0), (r[0] - o[2]) * (dx < 0), (o[1] - r[3]) * (dy > 0), (r[1] - o[3]) * (dy < 0), 0.0) for q in by.values()
               if q is not p and q.pads and (q.side == p.side or q.through()) for o in (q.solid_rect(),) if o[0] < lane[2] and o[2] > lane[0] and o[1] < lane[3] and o[3] > lane[1]]
        free.append(min(hit, default=need))
    return max(0.0, need - max(free)), [ref for _, ref in close], 0


def report(parts, opens: list[dict], limits: list[dict], tiles: dict, tech: dict, rules: dict) -> dict:
    """parts: as placer.Part, all placed; opens: KiCad's unconnected items; limits: principles_report's limits_missed; tiles: its track_room."""
    by, need = {p.ref: p for p in parts if not p.ref.startswith("#")}, B.copper_room(True, tech)
    room: dict = {}
    stuck: dict = {}        # part -> on which of its sides open connections end -> what each is short of

    def ask(ref, mm):
        if ref in by and mm > 0:
            room[ref] = max(room.get(ref, 0.0), mm)
    out, vias = [], V.ViaRoom(parts, rules, tech)
    for o in opens:
        ends = _ends(o.get("items", []), by)
        if not ends:
            continue
        row = {"net": ends[0]["net"], "from": ends[0]["pad"], "to": ends[-1]["pad"], "at": ends[0]["at"]}
        seen = [(*_round(e, by, need, tech), e) for e in ends]
        miss, who, _, end = max(seen, key=lambda t: t[0])
        row.update(tightest_at=end["pad"], missing_mm=round(miss, 2), in_the_way=who)
        chip = vias.chips.get(end["ref"])
        if chip and any(str(num) == end["pad"].rpartition(".")[2] for _, _, num in chip.want):
            under = sorted(r for r, s in vias.shut[end["ref"]].items() if s)
            if under:
                row["under_it"] = under
        row["why"] = "too little room for its via and those of its neighbors" if miss > 0.05 else "there is room beside its pads, so tracks took the way"
        for m, _, k, e in seen:
            stuck.setdefault(e["ref"], {}).setdefault(k, []).append(m)
        out.append(row)
    for ref, sides in stuck.items():         # what it has now, and a lane more for each connection that found none
        p, lane = by[ref], tech["track"] + tech["clearance"]
        has = min((rect_gap(p.solid_rect(), q.solid_rect()) for q in by.values() if q is not p and q.pads and q.side == p.side and not serves(p, q)
                   and not (q.anchor and q.anchor[0] is p) and not (p.anchor and p.anchor[0] is q)), default=0.0)
        ask(ref, max(need, has + max(max(m) + lane * len(m) for m in sides.values())))
    for t in tiles.get("over_full", ()):
        if t["full"] > 1:       # more track than copper has room for, by estimate
            for ref in t["parts"]:
                if ref in room:
                    ask(ref, need * min(t["full"], 2.0))
    lims = []
    for m in limits:
        row = dict(m)
        mid = [by[r] for r in m["parts"] if r in by]
        if mid and m["wanted_mm"] < m["reached_mm"]:       # too far apart: what stands between
            rs = [p.solid_rect() for p in mid]
            box = min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs)
            row["between"] = sorted(q.ref for q in by.values() if q.ref not in m["parts"] and q.pads and q.side in {p.side for p in mid}
                                    for o in (q.solid_rect(),) if o[0] < box[2] and o[2] > box[0] and o[1] < box[3] and o[3] > box[1])
        lims.append(row)
    return {"ok": not out and not lims, "open": out, "limits_missed": lims, "over_full": tiles.get("over_full", []),
            "room": {k: round(v, 2) for k, v in sorted(room.items())}}
