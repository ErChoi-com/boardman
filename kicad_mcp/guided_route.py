"""Built-in autorouter (no Java, no download): copper's guided / v2 router, vendored in _copper.

The router reads the board through a pcbnew worker subprocess, routes in pure Python, writes the
tracks in one transaction, runs KiCad's DRC and removes any copper DRC rejects. Same plan + same
board gives the same copper.
"""
from __future__ import annotations

from fnmatch import fnmatch
from pathlib import Path

import pcbnew

from .app import check_not_open, forget, load, mcp, save
from ._copper.mcp.registry import ours
from ._copper.project import Project
from .track_ends import seat_ends


def _clean(d):
    """The router's answer minus private keys, its hints naming this server's tools."""
    if isinstance(d, str):
        return ours(d)
    if isinstance(d, dict):
        return {k: _clean(v) for k, v in d.items() if not str(k).startswith("_")}
    if isinstance(d, list):
        return [_clean(v) for v in d]
    if isinstance(d, (set, tuple)):
        return [_clean(v) for v in d]
    return d


WIDE_FIRST = 55         # route_board's priority (0..100) for a net that carries a stated current
GIVE_WAY_MM = (1.0, 2.0, 1.5, 3.0)       # how far round what failed copper is taken up again, a round each (_give_way)
_ADVICE = ("congestion", "cuts", "critique", "suggest", "portfolio", "judge", "stages", "passes")


def _pr(board_path: str) -> Project:
    p = Path(board_path)
    if p.suffix != ".kicad_pcb" or not p.exists():
        raise FileNotFoundError(f"{board_path} is not an existing .kicad_pcb")
    return Project.from_board(p)


@mcp.tool()
def route_board(board_path: str, nets: list[str] | None = None, ripup: str = "none", plan: dict | None = None,
                dry_run: bool = False, pour_vias: bool = True) -> dict:
    """Autoroute with the built-in router (pure Python, nothing to install). Routes every unrouted
    connection; tracks already on the board are kept. KiCad's DRC checks the result and any copper it
    rejects is removed again, so what's left is clean.
    nets: only these nets (names or globs, e.g. ["SDA","SCL","/USB_D?"]).
    ripup: "none" (keep existing tracks) | "nets" (re-route `nets`) | "all" (start over).
    plan (optional, mm): {"order":[nets], "global":{"grid":0.1,"via_cost":..,"layers":[..],
      "time_budget_s": 5..600 (default 90)}, "nets":{"<net>":{"priority","width","layers","avoid":[[x0,y0,x1,y1]],
      "max_vias","skip"}}, "diff_pairs":[{"p","n","gap","width"}], "regions":[{"rect","cost"|"forbid"}]}.
      route_analyze returns a suggested plan to start from.
    Ground/power nets with a zone are left to the pour, so add the zone (add_zone) BEFORE routing. A
    ground net with 6 or more pads and no zone is not routed at all (listed under skipped with the
    reason; plan.nets[net].skip=false routes it as tracks), other nets with no zone are routed as
    tracks, and a zone added afterwards joins only the pads it happens to reach
    (run_drc(refill_zones=True) lists the rest as unconnected). A pad
    the run's own tracks close in from its pour is routed once more together with those nets
    (pour_rescue in the answer); with ripup='none' copper already on the board is never moved.
    Two things happen by themselves. A net whose current the intent's loads give (a rail, what feeds it through a
    fuse, a switch node) is routed as wide as IPC-2221 wants, unless the plan or its net class says a width
    (widths_for_current); on four layers and more on the outer ones, unless the plan gives it layers. And each surface-mount pad of a poured net gets a via of its own down to the pour, in
    place of the tracks this run strung between such pads (pour_vias; false leaves them).
    Returns routed/total, failed connections with the reason, DRC counts and per-net length/vias; while something is
    unrouted, also where the board is too full and what to try.
    A snapshot of the board is kept in <project>/.kicad-mcp/snapshots before writing."""
    from ._copper.pcb.guided import session
    check_not_open(board_path)
    plan, wide = _with_current_widths(board_path, plan)
    had = {t.m_Uuid.AsString() for t in load(board_path).GetTracks()}
    was = Path(board_path).read_bytes()
    try:
        clock = _delicate_first(board_path, plan, nets) if ripup == "none" and not dry_run else {}
        first = _power_first(board_path, plan, wide.get("widths_for_current") or {}, nets) \
            if ripup == "none" and not dry_run else {}
        early = _vias_first(board_path, nets) if pour_vias and ripup == "none" and not dry_run else {}
        out = _clean(session.route(_pr(board_path), plan=plan, ripup=ripup, nets=nets, dry_run=dry_run))
        out.update(wide)
        for before in filter(None, (early, first, clock)):
            out["checkpoint"], out["written"] = before["checkpoint"], True
            out["routed"] += before["closed"]
            out["total"] += before["closed"]
        if out.get("written"):
            forget(board_path)
            out.update(_give_way(board_path, had, plan, nets, out))
            if pour_vias:
                out.update(_join_pours(board_path, had, set(out.get("nets") or {}), early.get("pads", 0)))
            n = remove_dangling(board_path)
            if n:
                out["dangling_stubs_removed"] = n
            seated = seat_ends(board_path, had)
            if seated:
                out["ends_seated"] = seated
            grown = _widened(board_path, had, wide.get("widths_for_current") or {})
            if n or grown or seated or "pour_vias" in out:
                _recount(board_path, had, out)
    except BaseException:
        if not dry_run and Path(board_path).read_bytes() != was:    # all or nothing
            Path(board_path).write_bytes(was)
        raise
    finally:
        forget(board_path)
    if out.get("written") and not out.get("failed"):    # how to do better is for a board that isn't finished
        for k in _ADVICE:
            out.pop(k, None)
    return out


def _names(pattern: str, net: str) -> bool:
    """A plan's net name or pattern means this net, as the router reads it: with or without the sheet path in front."""
    return any(fnmatch(n, pattern) for n in (net, net.lstrip("/"), net.rsplit("/", 1)[-1]))


def _with_current_widths(board_path: str, plan: dict | None) -> tuple[dict | None, dict]:
    """The plan with a width for each net whose current is known and that it gives none, and what to report."""
    from .power_widths import needed_widths
    try:
        wide = needed_widths(board_path)
    except Exception as e:  # noqa: BLE001  (an intent or schematic that can't be read must not stop routing)
        return plan, {"widths_for_current": {"not_known": f"{type(e).__name__}: {str(e)[:200]}"}}
    if not wide or not isinstance(plan or {}, dict) or not isinstance((plan or {}).get("nets") or {}, dict):
        return plan, {}
    mine = dict((plan or {}).get("nets") or {})
    said = {n: {k for pat, f in mine.items() if isinstance(f, dict) and _names(pat, n) for k in f} for n in wide}
    # the wide ones first, while there is still a straight way for them; a thin signal gets round them
    add = {n: {**({} if "priority" in said[n] else {"priority": WIDE_FIRST}), **mine.get(n, {}), "width": w["width_mm"]}
           for n, w in wide.items() if "width" not in said[n]}
    if not add:
        return plan, {}
    outer = _outer_only(board_path, plan)
    for n in add:
        if outer and "layers" not in said[n] and "widths" not in said[n]:
            add[n]["layers"] = outer
    return {**(plan or {}), "nets": {**mine, **add}}, {"widths_for_current": {n: wide[n] for n in add}}


def _outer_only(board_path: str, plan: dict | None) -> list[str] | None:
    """The outer layers, where the widths for a current are worked out, for a board that may also route inside: an inner
    track cools worse and is usually of thinner copper, so the same current would want 2.6 times the width or more.
    None when there is no choice to make: two layers, or a plan that names its layers and leaves an outer one out."""
    b = load(board_path)
    outer = [b.GetLayerName(pcbnew.F_Cu), b.GetLayerName(pcbnew.B_Cu)]
    may = ((plan or {}).get("global") or {}).get("layers")
    if b.GetCopperLayerCount() < 4 or may and not set(outer) <= set(may):
        return None
    return outer


def _delicate_first(board_path: str, plan: dict | None, nets: list[str] | None) -> dict:
    """What has no second way goes before anything else: a crystal's nets, which are short, stay on their layer and may
    take no via, and a differential pair, which wants one lane wide enough for both. A wide track or a ground via laid
    there first leaves them none. {} when that closed nothing."""
    from ._copper.pcb.guided import session
    from .netlist_design import GROUND
    from .placer import is_crystal
    b = load(board_path)
    mine = sorted({p.GetNetname() for f in b.GetFootprints() if is_crystal(f.GetReference(), f.GetFPIDAsString()) for p in f.Pads()
                   if p.GetNetname() and not GROUND.match(p.GetNetname())})
    pairs = [d.get(k) for d in (plan or {}).get("diff_pairs") or [] if isinstance(d, dict) for k in "pn"]
    mine += [n for n in map(str, b.GetNetsByName().keys()) if n and any(x and _names(x, n) for x in pairs)]
    mine = [n for n in mine if nets is None or any(_names(p, n) for p in nets)]
    if not mine:
        return {}
    out = session.route(_pr(board_path), plan=plan, ripup="none", nets=mine)
    forget(board_path)
    return {"checkpoint": out["checkpoint"], "closed": out["routed"]} if out.get("written") else {}


def _power_first(board_path: str, plan: dict | None, wide: dict, nets: list[str] | None) -> dict:
    """The nets with a stated current, routed at their full width or not at all while the board is still empty; what
    doesn't go is left for the main run, which may use thinner track. {} when that closed nothing."""
    from ._copper.pcb.guided import session
    mine = [n for n, w in wide.items() if isinstance(w, dict) and (nets is None or any(_names(p, n) for p in nets))]
    if not mine:
        return {}
    full = {n: {**plan["nets"][n], "neck": False} for n in mine}
    out = session.route(_pr(board_path), plan={**plan, "nets": {**plan["nets"], **full}}, ripup="none", nets=mine)
    forget(board_path)
    return {"checkpoint": out["checkpoint"], "closed": out["routed"]} if out.get("written") else {}


def _spots(board_path: str, b, failed: list) -> list:
    """Where the connections that failed begin and end, where the search said it got stuck, and what KiCad finds open."""
    ends = [i for u in _drc_json(board_path).get("unconnected_items", []) for i in u.get("items", []) if i.get("pos")]
    out = [pcbnew.VECTOR2I(int(i["pos"]["x"] * 1e6), int(i["pos"]["y"] * 1e6)) for i in ends]
    still = " ".join(i.get("description", "") for i in ends)
    for f in failed:
        if f.get("net") and f"[{f['net']}]" not in still:
            continue        # joined since
        for end in (f.get("from"), f.get("to")):
            ref, _, num = str(end or "").rpartition(".")
            fp = b.FindFootprintByReference(ref) if ref else None
            pad = fp.FindPadByNumber(num) if fp else None
            if pad:
                out.append(pad.GetPosition())
        if f.get("where"):
            out.append(pcbnew.VECTOR2I(*(int(v * 1e6) for v in f["where"][:2])))
    return out


def _give_way(board_path: str, had: set, plan: dict | None, nets: list[str] | None, out: dict) -> dict:
    """What a run lays first (wide power track, the vias of the poured nets) stands fixed for the rest of it, and on a
    crowded board it can take a pad's only way out. So, while something is open: this run's copper round the ends of
    what failed is taken up, whatever its net, and all that is open then is routed again together; kept when that leaves
    fewer open. Copper that was there before the run (had) is not touched."""
    from ._copper.pcb.guided import session
    from .routing import _fill
    got, failed, rounds = {}, out.get("failed") or [], []
    for mm in GIVE_WAY_MM if out.get("unrouted_after") or failed else ():
        _fill(board_path)
        forget(board_path)
        was, open0, b, r = Path(board_path).read_bytes(), _open(board_path), load(board_path), int(mm * 1e6)
        spots = _spots(board_path, b, failed)
        gone = [t for t in b.GetTracks() if t.m_Uuid.AsString() not in had and any(t.HitTest(p, r) for p in spots)]
        if not open0:
            break
        if not gone:
            continue
        for t in gone:
            b.Delete(t)
        save(b, board_path)
        forget(board_path)
        remove_dangling(board_path)
        forget(board_path)
        new = _clean(session.route(_pr(board_path), plan=plan, ripup="none", nets=nets))
        forget(board_path)
        _fill(board_path)
        forget(board_path)
        left = _open(board_path)
        rounds.append({"within_mm": mm, "taken_up": len(gone), "open_before": open0, "open_after": left})
        if new.get("written") and left < open0:
            failed = new.get("failed") or []
            got = {"failed": failed, "unrouted_after": left, "routed": out["total"] - left}
            if not left:
                break
        else:
            Path(board_path).write_bytes(was)
            forget(board_path)
    return {**got, **({"gave_way": rounds} if rounds else {})}


def _widened(board_path: str, had: set, wide: dict) -> int:
    """The router draws a net at one width and gives the whole of a stretch up to a thin one where part of it doesn't
    fit; here this run's tracks get back what does fit. Undone if DRC then finds an error more. Returns the pieces."""
    from .power_widths import widen
    need = {n: w["width_mm"] for n, w in wide.items() if isinstance(w, dict)}
    if not need:
        return 0
    mine = {t.m_Uuid.AsString() for t in load(board_path).GetTracks()} - had
    before, was = _drc_json(board_path), Path(board_path).read_bytes()
    n = widen(board_path, need, mine)
    if n:
        errs = lambda d: sum(v.get("severity") == "error" for v in d.get("violations", []))  # noqa: E731
        if errs(_drc_json(board_path)) > errs(before):
            Path(board_path).write_bytes(was)
            forget(board_path)
            return 0
    return n


def _poured(b) -> set:
    return {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea() and not z.IsTeardropArea()}


def _vias_first(board_path: str, nets: list[str] | None) -> dict:
    """Before anything is routed: a via to its pour for each surface-mount pad that no copper reaches yet, while there
    is room for it. {} when there is none to add."""
    from ._copper import project as projmod
    from .pour_vias import add_pad_vias
    from .routing import _fill
    b = load(board_path)
    want = {n for n in _poured(b) if nets is None or any(fnmatch(n, p) for p in nets)}
    b.BuildConnectivity()
    if not want or not b.GetConnectivity().GetUnconnectedCount(False):
        return {}
    was, cp = Path(board_path).read_bytes(), projmod.checkpoint(_pr(board_path), "before-guided-route")
    _fill(board_path)           # so that what the pours reach by themselves isn't counted as closed here
    forget(board_path)
    open0 = _open(board_path)
    new = add_pad_vias(board_path, want, untouched=True)
    forget(board_path)
    if not new["uuids"]:
        Path(board_path).write_bytes(was)       # not even its fill has changed
        return {}
    _fill(board_path)
    forget(board_path)
    return {"checkpoint": cp, "pads": new["pads"], "closed": max(open0 - _open(board_path), 0)}


def _open(board_path: str) -> int:
    b = load(board_path)
    b.BuildConnectivity()
    return b.GetConnectivity().GetUnconnectedCount(False)


def _join_pours(board_path: str, had: set, routed: set, early: int = 0) -> dict:
    """Vias for the surface-mount pads of the poured nets this run routed (see pour_vias). early: pads given one
    before the run."""
    from .pour_vias import join_pour_pads
    b = load(board_path)
    poured = _poured(b) & routed
    mine = {t.m_Uuid.AsString() for t in b.GetTracks()} - had
    late = join_pour_pads(board_path, poured, mine) if poured and mine else {"pads_joined": 0}
    if not early and "vias" not in late and not late.get("no_room"):
        return {}
    return {"pour_vias": {**late, "pads_joined": late["pads_joined"] + early}}


def _recount(board_path: str, had: set, out: dict) -> None:
    """The answer's figures for the copper as it stands after the steps that follow the router."""
    import pcbnew
    from ._copper.pcb import board as boardmod
    forget(board_path)
    now = [t for t in load(board_path).GetTracks()]
    new = [t for t in now if t.m_Uuid.AsString() not in had]
    is_via = [t.Type() == pcbnew.PCB_VIA_T for t in new]
    out["added"] = {"tracks": is_via.count(False), "vias": is_via.count(True),
                    "length_mm": round(sum(t.GetLength() for t, v in zip(new, is_via) if not v) / 1e6, 1)}
    stats = {n: [0.0, 0] for n in set(out.get("nets") or {}) | {t.GetNetname() for t in new}}
    for t in now:
        if t.GetNetname() in stats:
            k = t.Type() == pcbnew.PCB_VIA_T
            stats[t.GetNetname()][k] += 1 if k else t.GetLength() / 1e6
    out["nets"] = {n: [round(v[0], 2), v[1]] for n, v in sorted(stats.items())}
    drc = boardmod.drc(_pr(board_path), parity=True, refill=True)
    out["drc"] = {**(out.get("drc") or {}), **drc}
    if drc["unconnected"] < (out.get("unrouted_after") or 0):
        out["routed"] = out["routed"] + out["unrouted_after"] - drc["unconnected"]
        out["unrouted_after"] = drc["unconnected"]


def _drc_json(board_path: str) -> dict:
    import json
    import tempfile
    from .app import cli
    rep = Path(tempfile.mkdtemp(prefix="kmcp-dangle-")) / "drc.json"
    cli("pcb", "drc", "--format", "json", "--units", "mm", "--severity-all", "--refill-zones", "-o", str(rep),
        board_path, timeout=600)
    return json.loads(rep.read_text(encoding="utf-8"))


def remove_dangling(board_path: str, rounds: int = 4) -> int:
    """Delete the track/via stubs DRC calls dangling that join nothing. Each one is tried on its own
    against the board's connectivity and kept if taking it away opens a connection (a stub with a
    free end whose body still bridges two pieces of its net). Returns how many were removed."""

    def opens(b) -> int:
        b.BuildConnectivity()
        return b.GetConnectivity().GetUnconnectedCount(False)

    original = Path(board_path).read_bytes()
    start = len(_drc_json(board_path).get("unconnected_items", []))
    removed, kept = 0, set()
    for _ in range(rounds):
        d = _drc_json(board_path)
        uu = {i["uuid"] for v in d.get("violations", []) if v.get("type") in ("track_dangling", "via_dangling")
              for i in v.get("items", [])[:1] if i.get("uuid")} - kept
        if not uu:
            break
        b = load(board_path)
        base = opens(b)
        junk = []
        for t in [t for t in b.GetTracks() if t.m_Uuid.AsString() in uu]:
            b.Remove(t)  # try without it, then always put it back: the board keeps owning it
            bridge = opens(b) > base
            b.Add(t)
            if bridge:
                kept.add(t.m_Uuid.AsString())
            else:
                junk.append(t)
        for t in junk:
            b.Delete(t)
        gone = len(junk)
        if not gone:
            break
        save(b, board_path)
        forget(board_path)
        removed += gone
    if removed and len(_drc_json(board_path).get("unconnected_items", [])) > start:  # never lose a connection
        Path(board_path).write_bytes(original)
        forget(board_path)
        return 0
    return removed


@mcp.tool()
def route_analyze(board_path: str, nets: list[str] | None = None, ripup: str = "none",
                  heatmap_png: str | None = None) -> dict:
    """Read-only routing analysis: net table (kind, pads, unrouted, class), pours, keep-outs,
    congestion hot spots, and `suggested_plan` (editable, pass it to route_board(plan=...)) with the
    plan schema. heatmap_png writes a congestion picture there (needs Pillow)."""
    from ._copper.pcb.guided import session
    return _clean(session.analyze(_pr(board_path), ripup=ripup, nets=nets, heatmap_path=heatmap_png))
