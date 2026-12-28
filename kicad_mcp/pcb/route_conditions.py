"""The conditions a board's tracks are laid to: each one a quantity, the nets it is measured on, and a lower or an upper bound, or both.

    {"version": 1, "conditions": [{"quantity": "track width", "of": ["net:+5V"], "lower": 0.8, "why": "heater"}, ...]}

One list for the whole board, kicad_mcp_conditions.json beside it, the same one the layout reads: what is measured on parts and pins is the
layout's and passed over here. Entries only narrow: on the same quantity and nets the highest lower and the lowest upper bound count, together with
the board's own rules and the width a net's current asks for. Entries that leave no range are named with their reasons, and nothing is routed.

This module turns the list into the router's plan (``into``) and says afterwards what was reached (``reached``). The router itself never sees it."""
from __future__ import annotations

import json
import math
from fnmatch import fnmatch
from pathlib import Path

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


def ranges(entries: list[dict], names, given=()) -> dict:
    """{(quantity, nets): {"lower", "upper", "low", "high"}}, low and high being the entries that set them. ``names``: the board's nets, for patterns.
    ``given``: entries of the board's own rules and of the formulas; they hold only where the list asks for something. A wish ("hard": false) is
    dropped where it leaves no range."""
    got: dict = {}

    def each(e):
        for n in sorted(n for n in names if fnmatch(n, e["of"][0][4:])) if len(e["of"]) == 1 else [None]:
            yield (e["quantity"], (n,)) if n else (e["quantity"], tuple(sorted(o[4:] for o in e["of"])))

    def narrow(r: dict, e: dict) -> dict:
        new = dict(r)
        if e.get("lower") is not None and e["lower"] > new.get("lower", -1.0):
            new.update(lower=e["lower"], low=e)
        if e.get("upper") is not None and e["upper"] < new.get("upper", math.inf):
            new.update(upper=e["upper"], high=e)
        return new

    for e in sorted((e for e in entries if e["quantity"] != "area"), key=lambda e: e.get("hard", True) is False):       # what must hold first
        for key in each(e):
            r = got.get(key) or {}
            for g in () if r else given:
                if key in each(g):
                    r = narrow(r, g)
            new = narrow(r, e)
            if new.get("lower", 0) > new.get("upper", math.inf):
                if e.get("hard", True) is False:
                    continue
                raise ValueError(f"these conditions can't hold together: {_say(new['low'])} and {_say(new['high'])}")
            got[key] = new
    return got


def into(plan: dict | None, entries: list[dict], board, given=()) -> tuple[dict | None, dict]:
    """(the plan with the conditions in it, their ranges). ``board``: the pcbnew board. No entries: the plan as it came."""
    if not entries:
        return plan, {}
    b, names = board, {n for n in (p.GetNetname() for p in board.GetPads()) if n and not n.startswith("unconnected-")}
    rules, settings = b.GetDesignSettings(), b.GetDesignSettings().m_NetSettings
    copper = [b.GetLayerName(l) for l in b.GetEnabledLayers().CuStack()]
    asked = {n for e in entries for n in names if any(fnmatch(n, o[4:]) for o in e["of"])}
    cls = {n: settings.GetEffectiveNetClass(n) for n in asked}
    own = [{"quantity": q, "of": ["net:" + n], "lower": v / 1e6, "why": "the board's rules", "from": "factory"} for n in sorted(asked)
           for q, v in (("track width", rules.m_TrackMinWidth), ("clearance", cls[n].GetClearance()), ("via size", max(cls[n].GetViaDiameter(), rules.m_ViasMinSize)))]
    own += [{"quantity": "layer", "of": ["net:" + n], "lower": 1, "upper": len(copper), "why": "the board's layers", "from": "factory"} for n in sorted(asked)]
    got = ranges(entries, names, [*given, *own])
    plan = json.loads(json.dumps(plan or {}))
    nets, pairs, groups = plan.setdefault("nets", {}), plan.get("diff_pairs") or [], plan.get("groups") or []
    for (q, of), r in sorted(got.items()):
        lo, hi = r.get("lower"), r.get("upper")
        f = nets.setdefault(of[0], {}) if len(of) == 1 else {}
        if q == "track width":
            was = f.get("width") or cls[of[0]].GetTrackWidth() / 1e6
            f["width"] = min(max(was, lo or 0.0), hi if hi is not None else math.inf)
            if r.get("low") and r["low"].get("from") != "factory":
                f.update(neck=lo, neck_at_pins=True) if lo < f["width"] else f.update(neck=False, neck_at_pins=True)
        elif q == "clearance":
            f["clearance"] = max(f.get("clearance") or 0.0, lo)
        elif q == "via size":
            f["via_size"] = max(f.get("via_size") or 0.0, lo)
        elif q == "wire length" and hi is not None:
            f["max_length"] = min(f.get("max_length") or math.inf, hi)
        elif q == "layer":
            f["layers"] = [l for k, l in enumerate(copper, 1) if (lo or 1) <= k <= (hi or len(copper)) and l in (f.get("layers") or copper)]
            if not f["layers"]:
                raise ValueError(f"no copper layer is left for {of[0]}: {_say(r.get('low') or r['high'])}, and the plan gives it others")
        elif q == "length difference" and hi is not None:
            pair = next((p for p in pairs if {p.get("p"), p.get("n")} == set(of)), None)
            if pair:
                pair["skew"] = min(pair.get("skew") or math.inf, hi)
            else:
                groups.append({"nets": list(of), "tol": hi})
                plan["groups"] = groups
    for e in entries:
        if e["quantity"] == "area":
            for n in sorted(n for n in names if fnmatch(n, e["of"][0][4:])):
                f = nets.setdefault(n, {})
                f["avoid"] = [*(f.get("avoid") or []), list(e["outside"])]
    return plan, got


def reached(board, got: dict) -> list[dict]:
    """What the tracks on the board make of each range: value, margin, ok, and which entries set it. A track may be thinner than its bound where it
    leaves a pad: only what lies away from the net's pads is measured."""
    rows, copper = [], [board.GetLayerName(l) for l in board.GetEnabledLayers().CuStack()]
    by: dict = {}
    for t in board.GetTracks():
        by.setdefault(t.GetNetname(), []).append(t)
    pads: dict = {}
    for p in board.GetPads():
        pads.setdefault(p.GetNetname(), []).append(p)
    is_via = lambda t: t.GetClass() == "PCB_VIA"     # noqa: E731
    for (q, of), r in sorted(got.items()):
        mine = [t for n in of for t in by.get(n, ())]
        tracks, vias = [t for t in mine if not is_via(t)], [t for t in mine if is_via(t)]
        values: list = []
        if q == "track width":
            values = [t.GetWidth() / 1e6 for t in tracks if not any(p.HitTest(e) and p.IsOnLayer(t.GetLayer()) for p in pads.get(of[0], ()) for e in (t.GetStart(), t.GetEnd()))]
            values = values or [max(t.GetWidth() for t in tracks) / 1e6] if tracks else []     # (one straight piece from pad to pad)
        elif q == "via size":
            values = [v.GetWidth(v.TopLayer()) / 1e6 for v in vias]
        elif q == "wire length":
            values = [sum(t.GetLength() for t in tracks) / 1e6] if tracks else []
        elif q == "length difference":
            each = [sum(t.GetLength() for t in by.get(n, ()) if not is_via(t)) / 1e6 for n in of]
            values = [abs(each[0] - each[1])] if all(each) else []
        elif q == "layer":
            values = [copper.index(board.GetLayerName(t.GetLayer())) + 1 for t in tracks]
        row = {"quantity": q, "of": list(of), **{k: round(r[k], 3) for k in BOUNDS if k in r}, "set_by": sorted({_say(r[k]) for k in ("low", "high") if k in r})}
        if q == "clearance":            # held by the search on every track it lays; KiCad's check knows only the net class
            row["held"] = "while laying"
        elif values:
            low, high = min(values), max(values)
            margin = min(low - r.get("lower", -math.inf), r.get("upper", math.inf) - high)
            row.update(value=round(low if "lower" in r else high, 3), margin=round(margin, 3), ok=margin > -1e-3)
        rows.append(row)
    return rows
