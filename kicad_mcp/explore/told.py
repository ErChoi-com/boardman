"""What finish_board tells whoever steers it: how the board stands, what failed and what stood in the way, whether it is better than before,
and what to change next. Short: the figures first, then the few rows that a next choice can be made from.

The trouble itself is pcb/trouble.py's report, the same that the placer's own loop reads; here it is only cut to what a choice needs."""
from __future__ import annotations

import math
from collections import Counter

import pcbnew

from ..app import forget, load

LEFT_FROM = 6           # pads from which on the router leaves a ground net to a pour (route_board's own rule)
SHOWN = 8               # rows of one kind of trouble: enough to see where it clusters, and by_part counts them all


def trouble_of(pcb: str, steer: dict | None = None) -> dict:
    """placement_trouble's report, or {} where the board can't be judged (it has no outline)."""
    from ..pcb.place_board import placement_trouble
    forget(pcb)
    try:
        return placement_trouble(pcb, **{k: v for k, v in (steer or {}).items() if k in ("constraints", "rules")})
    except ValueError:
        return {}


def standing(pcb: str, measure) -> dict | None:
    """How a board that was routed before stands: {unplaced, open, errors, limits_missed, tracks_mm, vias}; None for one that wasn't."""
    if not any(t.Type() != pcbnew.PCB_VIA_T for t in load(pcb).GetTracks()):
        return None
    m = measure(pcb)
    return {"unplaced": 0, "facing_in": len(facing_in(pcb)), **{k: m[k] for k in ("open", "errors")}, "limits_missed": len(trouble_of(pcb).get("limits_missed") or ()),
            **{k: m[k] for k in ("tracks_mm", "vias")}}


def judged(best: dict, out: dict) -> dict:
    return {"unplaced": len(best.get("unplaced") or ()), "facing_in": len(facing_in(best["pcb"])), "open": out["open"], "errors": out["errors"],
            "limits_missed": best.get("limits_missed") or 0, "tracks_mm": out.get("tracks_mm"), "vias": out.get("vias")}


FAILS = ("unplaced", "facing_in", "open", "errors", "limits_missed")       # what fails, in the order in which it matters


def rank(j: dict) -> tuple:
    """Whether a board is better: by what fails."""
    return tuple(j.get(k) or 0 for k in FAILS)


LONGER = 1.1            # so much more copper is allowed for a change that somebody had a reason for, where nothing fails either way


def why_worse(old: dict, now: dict) -> str | None:
    """Why a new board isn't written over the one that was there: the figure that lost, or None when it is as good or better."""
    if rank(now) != rank(old):
        lost, is_, was = next((k, a, b) for k, a, b in zip(FAILS, rank(now), rank(old)) if a != b)
        return f"{lost.replace('_', ' ')} {is_}, {was} before" if rank(now) > rank(old) else None
    cost = lambda j: (j["tracks_mm"] or 0) + 2 * (j["vias"] or 0)  # noqa: E731 - a via as 2 mm of track, as finish_board counts it
    if any(rank(now)) and cost(now) >= cost(old):
        return "as much still fails, with no less track and vias"
    return f"nothing fails either way, and it takes {now['tracks_mm']:g} mm of track and {now['vias']} vias, {old['tracks_mm']:g} and {old['vias']} before" if cost(now) > LONGER * cost(old) else None


def try_out(pcb: str, steer: dict, sides: str) -> None:
    """The steering read once before the work begins: a wrong reference or a region that can't be is said now, not after minutes."""
    from ..pcb.arrange_choices import read
    read(pcb, sides=sides, **steer)


def trouble(pcb: str, now: dict, steer: dict | None = None) -> dict:
    """{trouble: {...}} of a board that isn't done; {} of one that is."""
    if not (now["open"] or now["limits_missed"]):
        return {}
    t = trouble_of(pcb, steer)
    opens, limits = t.get("open") or [], t.get("limits_missed") or []
    loose = _loose(pcb, {o["net"] for o in opens})          # of a poured net KiCad names the zone at the board's corner: the pads are what one needs
    poured = {p["net"] for p in loose}
    bare = _left_to_a_pour(pcb, {o["net"] for o in opens})      # what stands round these pads isn't why they are open: nobody tried
    opens = [o for o in opens if o["net"] not in poured and o["net"] not in {n["net"] for n in bare}]
    at = Counter(o.get("tightest_at", o["from"]).rpartition(".")[0] for o in opens)
    keys = ("net", "from", "to", "tightest_at", "missing_mm", "in_the_way", "under_it", "why")
    at.update(p.partition(".")[0] for c in loose for p in c["pads"])
    out = {"no_pour": bare, "cut_off_from_the_pour": loose[:SHOWN], "open": [{k: o[k] for k in keys if o.get(k)} for o in opens[:SHOWN]], "open_by_part": dict(at.most_common(SHOWN)),
           "limits_missed": [{k: m[k] for k in ("bound", "what", "parts", "wanted_mm", "reached_mm", "means", "between") if m.get(k)} for m in limits[:SHOWN]],
           "too_full": [{"parts": a["parts"], "full": a["full"]} for a in (t.get("over_full") or []) if a["full"] > 1][:3],
           "room": t.get("room") or {}, "judgement": {k: v[:3] for k, v in (t.get("judgement") or {}).items()}}
    more = {k: len(v) - SHOWN for k, v in (("cut_off_from_the_pour", loose), ("open", opens), ("limits_missed", limits)) if len(v) > SHOWN}
    return {"trouble": {**{k: v for k, v in out.items() if v}, **({"not_shown": more} if more else {})}}


def _loose(pcb: str, nets: set) -> list[dict]:
    from ..pcb.cut_off import cut_off
    b = load(pcb)
    return cut_off(b, nets & {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea()})


def _left_to_a_pour(pcb: str, nets: set) -> list[dict]:
    """[{net, pads}] of the open grounds that no zone carries and that the router therefore left alone."""
    from ..design.netlist_design import GROUND
    b = load(pcb)
    poured = {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea()}
    pads = Counter(p.GetNetname() for p in b.GetPads())
    return [{"net": n, "pads": pads[n]} for n in sorted(nets - poured) if pads[n] >= LEFT_FROM and GROUND.match(n.rpartition("/")[2])]


FEW = 6                 # open connections that are less work to lay by hand than to lay the whole board out again for


def next_step(now: dict, told: dict, steer: dict, sides: str, worse) -> dict:
    """{verdict, next}: one sentence on where it stands, and what is worth changing, made from this board's own trouble."""
    bad = [f"{n} {w}" for n, w in ((now["unplaced"], "parts with no place"), (now.get("facing_in"), "plugs that face into the board"), (now["open"], "connections open"), (now["errors"], "rule errors"),
                                   (now["limits_missed"], "placement limits missed")) if n]
    verdict = ", ".join(bad) or f"every part placed, {'nothing routed yet' if now.get('not_routed') else 'every connection routed'}, every limit kept"
    if worse:
        verdict += f"; not written over the board that was there ({worse}): it is kept as a checkpoint, compared.kept_as_checkpoint"
    t, say = told.get("trouble") or {}, list(told.get("facing_in") or ())
    if now["unplaced"]:
        say += t.get("no_place") or ["no room for every part: a larger size_mm" + (", sides='both'" if sides != "both" else "") + " or wider regions"]
    for n in t.get("no_pour", ()):
        say.append(f"{n['net']} ({n['pads']} pads) is open because the router leaves a ground of {LEFT_FROM} pads or more to a pour, and it has none: "
                   f"finish_board(place=false) pours one round its pads and routes again; add(zone={{'net': {n['net']!r}, 'layer': ...}}) draws one by hand")
    if by := t.get("open_by_part"):
        ref = next(iter(by))
        who = Counter(x for o in t.get("open", ()) for x in (*o.get("in_the_way", ()), *o.get("under_it", ())) if o.get("tightest_at", "").startswith(ref + "."))
        say.append(f"most open ends are at {ref}: give it constraints.room {{{ref!r}: {t.get('room', {}).get(ref, 1.0)}}}"
                   + (f", or move what stands closest ({', '.join(r for r, _ in who.most_common(3))}) to another region" if who else
                      ", or put it nearer to what it talks to"))
    if loose := t.get("cut_off_from_the_pour"):
        say.append(f"{loose[0]['net']} at {', '.join(loose[0]['pads'])} has no way to the rest of its pour: a via beside it (add(via=...)) where the other side's pour runs, "
                   "or a short track to a pad that has one; where nothing fits, move the track or part next to it")
    if 0 < now["open"] <= FEW and not now["unplaced"]:
        say.append("so few can be laid by hand: list(tracks={'net': [...], 'rect_mm': [x0, y0, x1, y1]}) shows the copper there; a part moved by 0.2 to 1 mm or a supply track led round is often enough: "
                   "pcb_apply(ops=[{'op': 'delete.tracks', 'net': [...], 'rect_mm': [...]}, {'op': 'move', ...}, {'op': 'track', ...}], "
                   "undo_if_worse=True) tries a change, says what KiCad's check makes of it, and puts the board back if it's worse")
    if lim := t.get("limits_missed"):
        say.append(f"{lim[0]['what']} of {', '.join(lim[0]['parts'])}: placement_guide says under '{lim[0]['bound']}' what helps")
    if now["errors"] and not (now["open"] or now["unplaced"]):
        say.append("the errors are in `left`; route(repair=...) lays those tracks again")
    if say and worse:
        say.append("or go back to the last choices")
    return {"verdict": verdict, **({"next": say} if say else {})}


def look_at(pcb: str) -> dict:
    """{look_at: [...]}: what no rule check calls an error and an engineer would still want to see."""
    from ..pcb.edge_check import check_edge_connectors
    forget(pcb)
    turned = facing_in(pcb, locked=None)
    said = facing_in(pcb, locked=True)      # where its owner locked it: said, and no fault of the layout
    said += [f"{c['ref']}'s opening is {c['set_back_mm']} mm inside the board's edge: constraints.edge puts it there"
             for c in check_edge_connectors(pcb)["connectors"] if (c.get("set_back_mm") or 0) > 0.1 and not any(s.startswith(f"{c['ref']} faces") for s in turned)]
    b = load(pcb)
    if any(t.Type() != pcbnew.PCB_VIA_T for t in b.GetTracks()):
        said += [f"{r.partition('.')[0]}'s heat pad ({r}) has no via under it: its heat stays on one side" for r in bare_heat_pads(b)]
        said += _long_way_round(b) + _pairs_apart(pcb) + _thinner_than_asked(b)
    return {"look_at": said} if said else {}


def facing_in(pcb: str, locked: bool | None = False) -> list[str]:
    """The plugs and sockets that open into the board, over its parts, where no cable gets in, each with the choice that turns it.
    locked: those that aren't locked (False), those that are (True), all (None)."""
    from ..pcb.edge_check import check_edge_connectors
    behind = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
    held = {f.GetReference() for f in load(pcb).GetFootprints() if f.IsLocked()}
    return [f"{c['ref']} faces {c['faces']}, into the board, so no plug gets in: constraints.edge {{{c['ref']!r}: {behind[c['faces']]!r}}} puts it at an edge with its opening outwards"
            for c in check_edge_connectors(pcb)["connectors"]
            if c.get("turned_in") and (locked is None or (c["ref"] in held) == locked)]


DETOUR, DETOUR_MM = 2.0, 15.0   # a net drawn this many times as long as its pads are apart, and this much longer, goes round something


def _long_way_round(b) -> list[str]:
    """Nets whose track is much longer than the shortest tree over their pads: a loop round the board that no rule calls an error."""
    from ..pcb.part import mst_length
    long: dict = {}
    for t in b.GetTracks():
        if t.Type() != pcbnew.PCB_VIA_T and t.GetNetname():
            long[t.GetNetname()] = long.get(t.GetNetname(), 0.0) + t.GetLength() / 1e6
    poured = {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea()}
    at: dict = {}
    for p in b.GetPads():
        at.setdefault(p.GetNetname(), []).append((p.GetPosition().x / 1e6, p.GetPosition().y / 1e6))
    out = []
    for n, mm in sorted(long.items(), key=lambda kv: -kv[1]):
        least = mst_length(at.get(n) or [])
        if n not in poured and mm > DETOUR * least and mm > least + DETOUR_MM:
            out.append(f"{n} takes {mm:.0f} mm of track between pads {least:.0f} mm apart: something is in its way")
    return out[:SHOWN]


def _pairs_apart(pcb: str) -> list[str]:
    """Pairs whose two halves differ in length by more than a tenth of the longer and more than 5 mm (30 ps, a hundredth of what the fastest edge of a 12 Mbit/s pair takes)."""
    from ..pcb.highspeed import net_lengths
    got = net_lengths(pcb)
    rows = got["nets"]
    return [f"{p['p']} and {p['n']} are a pair and differ by {p['skew_mm']:.1f} mm of {max(rows[p['p']]['length_mm'], rows[p['n']]['length_mm']):.1f}"
            for p in got["pairs"] if p["skew_mm"] > max(5.0, 0.1 * max(rows[p["p"]]["length_mm"], rows[p["n"]]["length_mm"]))]


def via_spots(b, pad) -> list[tuple[int, int, int, int]]:
    """(x, y, size, drill) of vias on a grid inside a heat pad, clear of every other net's copper and hole on any layer."""
    c = pad.GetNet().GetNetClassSlow()
    size, drill, gap = c.GetViaDiameter(), c.GetViaDrill(), c.GetClearance()
    step, w, h, mid = size + drill, pad.GetSize().x, pad.GetSize().y, pad.GetPosition()
    others = [t for t in b.GetTracks() if t.GetNetCode() != pad.GetNetCode()] + [p for p in b.GetPads() if p.IsOnCopperLayer() and p.GetNetCode() != pad.GetNetCode()]
    holes = [p for p in b.GetPads() if p.HasHole()] + [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    a = pad.GetOrientation().AsRadians()
    cos, sin, out = math.cos(a), math.sin(a), []
    nx, ny = max(int((w - size) // step) + 1, 0), max(int((h - size) // step) + 1, 0)
    for i in range(nx):
        for j in range(ny):
            x, y = (i - (nx - 1) / 2) * step, (j - (ny - 1) / 2) * step
            v = pcbnew.VECTOR2I(round(mid.x + x * cos + y * sin), round(mid.y - x * sin + y * cos))
            near = pcbnew.SHAPE_CIRCLE(v, size // 2 + gap)
            if any(o.GetEffectiveShape(pcbnew.F_Cu if o.IsOnLayer(pcbnew.F_Cu) else pcbnew.B_Cu).Collide(near) for o in others) or any((o.GetPosition() - v).EuclideanNorm() < step for o in holes):
                continue
            out.append((v.x, v.y, size, drill))
    return out


def bare_heat_pads(b) -> list[str]:
    """Chips' heat pads ("U2.9") with no hole down to the copper below: a pad three times the size of any other."""
    vias = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    out = []
    for f in sorted(b.GetFootprints(), key=lambda f: f.GetReference()):
        pads = [p for p in f.Pads() if p.IsOnCopperLayer() and p.GetNumber()]
        if len(pads) < 5:
            continue
        area = lambda p: p.GetSize().x * p.GetSize().y  # noqa: E731
        big = max(pads, key=area)
        others = [area(p) for p in pads if p.GetNumber() != big.GetNumber()]       # none on a shield or a clip: every pad has the one number
        if big.GetAttribute() == pcbnew.PAD_ATTRIB_PTH or not others or area(big) < 3 * max(others):
            continue
        holes = [p for p in f.Pads() if p.HasHole() and p.GetNetCode() == big.GetNetCode() and big.HitTest(p.GetPosition())]
        if not holes and not any(v.GetNetCode() == big.GetNetCode() and big.HitTest(v.GetPosition()) for v in vias):
            out.append(f"{f.GetReference()}.{big.GetNumber()}")
    return out


def _thinner_than_asked(b) -> list[str]:
    """Nets of a class of their own with track thinner than that class says, by how much of their length."""
    thin: dict = {}
    for t in b.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T or not t.GetNetname():
            continue
        c = t.GetNet().GetNetClassSlow()
        if c.GetName() != "Default" and c.HasTrackWidth() and t.GetWidth() < c.GetTrackWidth() - 1000:
            mm, least, want = thin.get(t.GetNetname(), (0.0, 1e9, 0))
            thin[t.GetNetname()] = mm + t.GetLength() / 1e6, min(least, t.GetWidth()), c.GetTrackWidth()
    return [f"{n}: {mm:.1f} mm of its track is down to {least / 1e6:g} mm, its class asks for {want / 1e6:g}" for n, (mm, least, want) in sorted(thin.items()) if mm > want / 1e6]
