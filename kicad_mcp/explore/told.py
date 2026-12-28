"""What finish_board tells whoever steers it: how the board stands, what failed and what stood in the way, whether it is better than before,
and what to change next. Short: the figures first, then the few rows that a next choice can be made from.

The trouble itself is pcb/trouble.py's report, the same that the placer's own loop reads; here it is only cut to what a choice needs."""
from __future__ import annotations

from collections import Counter

import pcbnew

from ..app import forget, load

SHOWN = 8               # rows of one kind of trouble: enough to see where it clusters, and by_part counts them all


def trouble_of(pcb: str) -> dict:
    """placement_trouble's report, or {} where the board can't be judged (it has no outline)."""
    from ..pcb.layout import placement_trouble
    forget(pcb)
    try:
        return placement_trouble(pcb)
    except ValueError:
        return {}


def standing(pcb: str, measure) -> dict | None:
    """How a board that was routed before stands: {unplaced, open, errors, limits_missed, tracks_mm, vias}; None for one that wasn't."""
    if not any(t.Type() != pcbnew.PCB_VIA_T for t in load(pcb).GetTracks()):
        return None
    m = measure(pcb)
    return {"unplaced": 0, **{k: m[k] for k in ("open", "errors")}, "limits_missed": len(trouble_of(pcb).get("limits_missed") or ()),
            **{k: m[k] for k in ("tracks_mm", "vias")}}


def judged(best: dict, out: dict) -> dict:
    return {"unplaced": len(best.get("unplaced") or ()), "open": out["open"], "errors": out["errors"],
            "limits_missed": best.get("limits_missed") or 0, "tracks_mm": out.get("tracks_mm"), "vias": out.get("vias")}


def rank(j: dict) -> tuple:
    """Whether a board is better: by what fails, in the order in which it matters. Track length decides nothing: a change that was made
    for a reason is kept where nothing fails either way."""
    return j["unplaced"], j["open"], j["errors"], j["limits_missed"]


def try_out(pcb: str, steer: dict, sides: str) -> None:
    """The steering read once before the work begins: a wrong reference or a region that can't be is said now, not after minutes."""
    from ..pcb.layout import auto_place
    auto_place(pcb, apply=False, effort=0, sides=sides, **{**steer, "rules": {**(steer.get("rules") or {}), "start": "grown"}})


def trouble(pcb: str, now: dict) -> dict:
    """{trouble: {...}} of a board that isn't done; {} of one that is."""
    if not (now["open"] or now["limits_missed"]):
        return {}
    t = trouble_of(pcb)
    opens, limits = t.get("open") or [], t.get("limits_missed") or []
    at = Counter(o.get("tightest_at", o["from"]).rpartition(".")[0] for o in opens)
    keys = ("net", "from", "to", "tightest_at", "missing_mm", "in_the_way", "under_it", "why")
    out = {"open": [{k: o[k] for k in keys if o.get(k)} for o in opens[:SHOWN]], "open_by_part": dict(at.most_common(SHOWN)),
           "limits_missed": [{k: m[k] for k in ("bound", "what", "parts", "wanted_mm", "reached_mm", "means", "between") if m.get(k)} for m in limits[:SHOWN]],
           "too_full": [{"parts": a["parts"], "full": a["full"]} for a in (t.get("over_full") or []) if a["full"] > 1][:3],
           "room": t.get("room") or {}}
    more = {k: len(v) - SHOWN for k, v in (("open", opens), ("limits_missed", limits)) if len(v) > SHOWN}
    return {"trouble": {**{k: v for k, v in out.items() if v}, **({"not_shown": more} if more else {})}}


def next_step(now: dict, told: dict, steer: dict, sides: str, worse) -> dict:
    """{verdict, next}: one sentence on where it stands, and what is worth changing, made from this board's own trouble."""
    bad = [f"{n} {w}" for n, w in ((now["unplaced"], "parts with no place"), (now["open"], "connections open"), (now["errors"], "rule errors"),
                                   (now["limits_missed"], "placement limits missed")) if n]
    verdict = ", ".join(bad) or "every part placed, every connection routed, every limit kept"
    if worse:
        verdict += "; not better than the board that was there, which was left as it is"
    t, say = told.get("trouble") or {}, []
    if now["unplaced"]:
        say.append("no room for every part: a larger size_mm" + (", sides='both'" if sides != "both" else "") + " or wider regions")
    if by := t.get("open_by_part"):
        ref = next(iter(by))
        who = Counter(x for o in t["open"] for x in (*o.get("in_the_way", ()), *o.get("under_it", ())) if o.get("tightest_at", "").startswith(ref + "."))
        say.append(f"most open ends are at {ref}: give it constraints.room {{{ref!r}: {t.get('room', {}).get(ref, 1.0)}}}"
                   + (f", or move what stands closest ({', '.join(r for r, _ in who.most_common(3))}) to another region" if who else
                      ", or put it nearer to what it talks to"))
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
    said = [f"{c['ref']}'s opening is {c['set_back_mm']} mm inside the board's edge: constraints.edge puts it there"
            for c in check_edge_connectors(pcb)["connectors"] if (c.get("set_back_mm") or 0) > 0.1]
    b = load(pcb)
    said += _no_vias_under(b) + _thinner_than_asked(b)
    return {"look_at": said} if said else {}


def _no_vias_under(b) -> list[str]:
    """Chips whose heat pad has no hole down to the copper below: the pad in the middle, larger than all the pins together."""
    vias = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    out = []
    for f in sorted(b.GetFootprints(), key=lambda f: f.GetReference()):
        pads = [p for p in f.Pads() if p.IsOnCopperLayer() and p.GetNumber()]
        if len(pads) < 5:
            continue
        area = lambda p: p.GetSize().x * p.GetSize().y  # noqa: E731
        big = max(pads, key=area)
        if big.GetAttribute() == pcbnew.PAD_ATTRIB_PTH or area(big) < sum(map(area, pads)) / 2:
            continue
        holes = [p for p in f.Pads() if p.HasHole() and p.GetNetCode() == big.GetNetCode() and big.HitTest(p.GetPosition())]
        if not holes and not any(v.GetNetCode() == big.GetNetCode() and big.HitTest(v.GetPosition()) for v in vias):
            out.append(f"{f.GetReference()}'s heat pad ({f.GetReference()}.{big.GetNumber()}, {big.GetNetname()}) has no via under it: its heat stays on one side")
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
