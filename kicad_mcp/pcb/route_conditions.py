"""The conditions a board's tracks are laid to: each one a quantity, the nets it is measured on, and a lower or an upper bound, or both.

    {"version": 1, "conditions": [{"quantity": "track width", "of": ["net:+5V"], "lower": 0.8, "why": "heater"}, ...]}

One list for the whole board, kicad_mcp_conditions.json beside it, the same one the layout reads: what is measured on parts and pins is the
layout's and passed over here. Entries only narrow: on the same quantity and nets the highest lower and the lowest upper bound count, together with
the board's own rules and the width a net's current asks for. Entries that leave no range are named with their reasons, and nothing is routed. A wish
("hard": false) is dropped where it leaves no range, and on width a track may still go thinner where the wished one doesn't fit.

This module turns the list into limits for the router (``into``: the plan's ``limits``, laid over all else the plan says) and tells afterwards what
was reached (``reached``)."""
from __future__ import annotations

import difflib
import json
import math
from fnmatch import fnmatchcase
from pathlib import Path

import pcbnew

VERSION, FILE = 1, "kicad_mcp_conditions.json"
MINE = {"track width": 1, "clearance": 1, "via size": 1, "layer": 1, "wire length": 1, "length difference": 2, "area": 1}      # quantity: on how many nets
BOUNDS = ("lower", "upper")


def _bad(at: str, what: str):
    raise ValueError(f"{at}: {what}")


def read(entries) -> list[dict]:
    """The entries that are the router's, checked. ValueError says which entry is wrong and what it wants."""
    if isinstance(entries, dict):
        if entries.get("version") != VERSION:
            raise ValueError(f"version: {VERSION} is known, got {entries.get('version')!r}")
        entries = entries.get("conditions")
    if not isinstance(entries, list):
        raise ValueError('conditions must be a list, as [{"quantity": "track width", "of": ["net:+5V"], "lower": 0.8}]')
    out = []
    for k, e in enumerate(entries):
        at = f"conditions[{k}]"
        if not isinstance(e, dict) or not isinstance(e.get("of"), list):
            _bad(at, 'must be an object with "quantity" and "of", a list')
        if not all(isinstance(o, str) and o.startswith("net:") for o in e["of"]):
            continue                    # on parts or pins: the layout's
        if e.get("quantity") not in MINE:
            _bad(at, f"quantity on nets must be one of {', '.join(MINE)}, got {e.get('quantity')!r}")
        if len(e["of"]) != MINE[e["quantity"]]:
            _bad(at, f"{e['quantity']} is measured on {MINE[e['quantity']]} net(s), got {e['of']}")
        for b in BOUNDS:
            v = e.get(b)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0):
                _bad(at, f"{b} must be a number, 0 or more, got {v!r}")
        box = e.get("outside")
        if e["quantity"] == "area":
            if not isinstance(box, (list, tuple)) or len(box) != 4 or not box[0] < box[2] or not box[1] < box[3]:
                _bad(at, "a net's area needs outside: the box [x0, y0, x1, y1] in mm its tracks stay out of")
        elif all(e.get(b) is None for b in BOUNDS):
            _bad(at, "needs a lower or an upper bound")
        out.append(e)
    return out


def of_project(board_path: str) -> list[dict]:
    f = Path(board_path).parent / FILE
    return read(json.loads(f.read_text(encoding="utf-8"))) if f.exists() else []


def _say(e: dict) -> str:
    rng = " and ".join(f"{w} {e[b]:g}" for b, w in (("lower", "at least"), ("upper", "at most")) if e.get(b) is not None)
    return f"{e['quantity']} of {' and '.join(o[4:] for o in e['of'])} {rng} ({e.get('from') or 'user'}{': ' + e['why'] if e.get('why') else ''})"


def matching(name: str, names) -> list[str]:
    """The nets an entry means, by the plan's rules: a net's own name, a pattern, or its name without the sheet path in front."""
    short = lambda n: n.rsplit("/", 1)[-1]      # noqa: E731
    if name in names:
        return [name]
    if any(c in name for c in "*?["):
        got = sorted(n for n in names if any(fnmatchcase(x, name) for x in (n, n.lstrip("/"), short(n))))
    else:
        got = sorted(n for n in names if short(n) == short(name))
    if not got or len(got) > 1 and not any(c in name for c in "*?["):
        near = got or difflib.get_close_matches(name, [*names, *map(short, names)], 3, 0.5)
        raise ValueError(f"conditions: {'more than one net is' if got else 'no net is'} called {name!r}" + (f"; there is {', '.join(near)}" if near else ""))
    return got


def ranges(entries: list[dict], names, given=(), dropped: set = frozenset()) -> dict:
    """{(quantity, nets): {"lower", "upper", "low", "high"}}, low and high being the entries that set them. ``names``: the board's nets, for patterns.
    ``given``: entries of the board's own rules and of the formulas; they hold only where the list asks for something. ``dropped``:
    (entry's place, key) of the wishes that found no range; one added here is filled in, one given is gone by."""
    got: dict = {}

    def each(e):
        if len(e["of"]) == 1:
            yield from ((e["quantity"], (n,)) for n in matching(e["of"][0][4:], names))
            return
        both = {n for o in e["of"] for n in matching(o[4:], names)}
        if len(both) != 2:
            raise ValueError(f"conditions: {e['quantity']} is between two nets, and {' and '.join(o[4:] for o in e['of'])} are {len(both)}")
        yield e["quantity"], tuple(sorted(both))

    def narrow(r: dict, e: dict) -> dict:
        new = dict(r)
        if e.get("lower") is not None and e["lower"] > new.get("lower", -1.0):
            new.update(lower=e["lower"], low=e)
        if e.get("upper") is not None and e["upper"] < new.get("upper", math.inf):
            new.update(upper=e["upper"], high=e)
        return new

    for k, e in sorted(enumerate(entries), key=lambda ke: ke[1].get("hard", True) is False):       # what must hold first
        for key in each(e):
            if (k, key) in dropped:
                continue
            r = got.get(key) or {}
            for g in () if r else given:
                if key in each(g):
                    r = narrow(r, g)
            new = narrow(r, e)
            if new.get("lower", 0) > new.get("upper", math.inf):
                if e.get("hard", True) is False:
                    dropped |= {(k, key)}
                    continue
                raise ValueError(f"these conditions can't hold together: {_say(new['low'])} and {_say(new['high'])}")
            got[key] = new
    return got


def into(plan: dict | None, entries: list[dict], board, given=()) -> tuple[dict | None, list[dict]]:
    """(the plan with the conditions as its ``limits``, what to report on). ``board``: the pcbnew board. No entries: the plan as it came."""
    if not entries:
        return plan, []
    names = {n for n in (p.GetNetname() for p in board.GetPads()) if n and not n.startswith("unconnected-")}
    rules, settings = board.GetDesignSettings(), board.GetDesignSettings().m_NetSettings
    count = board.GetCopperLayerCount()
    on = [e for e in entries if e["quantity"] != "area"]
    asked = {n for e in on for o in e["of"] for n in matching(o[4:], names)}
    own = []
    for n in sorted(asked):
        cls, of = settings.GetEffectiveNetClass(n), {"of": ["net:" + n], "from": "factory"}
        own += [{"quantity": q, "lower": v / 1e6, "why": "the board's rules", **of} for q, v in (
            ("track width", rules.m_TrackMinWidth), ("clearance", cls.GetClearance()), ("via size", max(cls.GetViaDiameter(), rules.m_ViasMinSize)))]
        own.append({"quantity": "layer", "lower": 1, "upper": count, "why": "the board's layers", **of})
    gone: set = set()
    whole = ranges(on, names, [*(g for g in given if g["of"][0][4:] in asked), *own], gone)          # names what can't hold together
    must, wish = ranges([e for e in on if e.get("hard", True) is not False], names), ranges(on, names, dropped=gone)
    nets, apart = {}, []
    for (q, of), r in sorted(wish.items()):
        lo, hi, hard = r.get("lower"), r.get("upper"), must.get((q, of)) or {}
        if q == "length difference":
            apart += [[*of, max(hi, 0.01)]] if hi is not None else []
            continue
        f = nets.setdefault(of[0], {})
        if q == "track width":
            f[q] = [hard.get("lower"), hi]
            if lo is not None and lo > (hard.get("lower") or 0.0):
                f["track width wanted"] = lo
        elif q == "layer":
            f[q] = [lo, hi]
        elif q == "wire length":
            f[q] = hi
        else:
            f[q] = lo
    areas = [{"quantity": "area", "of": [n], "outside": list(e["outside"]), "set_by": [_say(e)]} for e in entries if e["quantity"] == "area" for n in matching(e["of"][0][4:], names)]
    for a in areas:
        nets.setdefault(a["of"][0], {}).setdefault("area", []).append(a["outside"])
    held = [{"quantity": q, "of": list(of), **{k: r[k] for k in BOUNDS if k in r}, "set_by": sorted({_say(r[k]) for k in ("low", "high") if k in r})}
            for (q, of), r in sorted(whole.items())]
    return {**(plan or {}), "limits": {"nets": nets, "length difference": apart}}, held + areas


def _nearest(mine: list, others: list, asked: float) -> float:
    """mm from a net's tracks and vias to another net's copper on the same layer, ``asked`` where nothing lies nearer than that."""
    best = round(asked * 1e6)
    for t in mine:
        box = t.GetBoundingBox()
        box.Inflate(best)
        for o in others:
            if o.GetNetCode() == t.GetNetCode() or not box.Intersects(o.GetBoundingBox()):
                continue
            for lay in t.GetLayerSet().CuStack():
                if o.IsOnLayer(lay):
                    a, b = t.GetEffectiveShape(lay), o.GetEffectiveShape(lay)
                    low = 0
                    while best - low > 1000 and a.Collide(b, best - 1000):       # to the thousandth of a mm
                        half = (low + best) // 2
                        low, best = (low, half) if a.Collide(b, half) else (half, best)
    return best / 1e6


def reached(board, held: list[dict], unfinished=()) -> list[dict]:
    """What the tracks on the board make of each range: value (the one furthest out), margin, ok, and which entries set it. A track may start thinner
    than its bound at a pin that leaves it no more room, as far as the pads beside it reach; what lies there isn't measured. Clearance is to other
    nets' tracks, vias and pads (a poured area keeps to its own). ``unfinished``: nets with an open connection, whose length isn't known."""
    rows, copper = [], list(board.GetEnabledLayers().CuStack())
    tracks, pads = list(board.GetTracks()), list(board.GetPads())
    of_net = lambda items, n: [i for i in items if i.GetNetname() == n]     # noqa: E731
    is_via = lambda t: t.GetClass() == "PCB_VIA"     # noqa: E731

    def at_a_pin(t, own: list, width: float) -> bool:
        far = lambda e, p: math.hypot(e.x - p.x, e.y - p.y)      # noqa: E731
        for p in own:
            size = p.GetBoundingBox()
            if p.IsOnLayer(t.GetLayer()) and max(far(e, p.GetPosition()) for e in (t.GetStart(), t.GetEnd())) <= 2 * max(size.GetWidth(), size.GetHeight()) + width * 1e6:
                return True
        return False

    for h in held:
        q, of = h["quantity"], h["of"]
        mine = [t for n in of for t in of_net(tracks, n)]
        laid, vias = [t for t in mine if not is_via(t)], [t for t in mine if is_via(t)]
        row, values = {k: round(v, 3) if k in BOUNDS else v for k, v in h.items()}, []
        if q == "track width":
            own = of_net(pads, of[0])
            values = [t.GetWidth() / 1e6 for t in laid if not at_a_pin(t, own, h.get("lower", 0.0))] or ([max(t.GetWidth() for t in laid) / 1e6] if laid else [])
        elif q == "via size":
            values = [v.GetWidth(v.TopLayer()) / 1e6 for v in vias]
        elif q in ("wire length", "length difference"):
            each = [sum(t.GetLength() for t in of_net(laid, n)) / 1e6 for n in of]
            values = [each[0] if len(of) == 1 else abs(each[0] - each[1])] if all(each) else []
        elif q == "layer":
            values = [copper.index(t.GetLayer()) + 1 for t in laid]
        elif q == "clearance":
            values = [_nearest(mine, [*tracks, *pads], h["lower"])] if mine else []
        elif q == "area":
            x0, y0, x1, y1 = (round(v * 1e6) for v in h["outside"])
            box = pcbnew.BOX2I(pcbnew.VECTOR2I(x0, y0), pcbnew.VECTOR2I(x1 - x0, y1 - y0))
            inside = sum(t.HitTest(box, False) for t in mine)
            row.update(inside=inside, ok=not inside)
        if values:
            least, most = h.get("lower", -math.inf), h.get("upper", math.inf)
            v = min(values, key=lambda v: min(v - least, most - v))
            row.update(value=round(v, 3), margin=round(min(v - least, most - v), 3), ok=min(v - least, most - v) > -1e-3)
        elif q != "area":
            row["why"] = "none laid"
        if set(of) & set(unfinished):
            row["unfinished"] = True
            if q in ("wire length", "length difference"):
                row["ok"] = False
        rows.append(row)
    return rows
