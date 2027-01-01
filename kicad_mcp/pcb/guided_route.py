"""Built-in autorouter (no Java, no download): copper's guided / v2 router, vendored in _copper.

The router reads the board through a pcbnew worker subprocess, routes in pure Python, writes the
tracks in one transaction, runs KiCad's DRC and removes any copper DRC rejects. Same plan + same
board gives the same copper.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from collections import Counter
from fnmatch import fnmatch
from pathlib import Path

import pcbnew

from ..kicad.files import write_bytes
from ..app import check_not_open, forget, iu, load, mcp, save
from ..calc.choices import chosen
from .pour_vias import OPTIONS as POUR_VIAS
from .._copper.mcp.registry import ours
from .._copper.pcb import board as boardmod
from .._copper.pcb.core.types import Budget
from .._copper.project import Project
from . import route_conditions
from .track_ends import _drc_json, drop_islands, seat_ends, trim_tails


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
ROOM_S = 60             # time_budget_s at most for laying again what made room at one of them: there are up to PLACES of these searches
PLACES = 16             # thin power tracks beside which signals make room one by one, at most (_room_for_power)
CLOSE = 5               # lanes (_lane): how near an open end a pair, a crystal's net or a supply must stand to be taken up for it
ASIDE = 10              # times the length: what a pair's middle line pays within a via of another net's pad (_delicate_first). At 3 it still went there
MOVES = 4               # of going on with all of this run's copper movable, at most, before any is taken up (_give_way)
GIVE_WAY = (5, 10, 7, 15)       # lanes: how far round what failed copper is taken up again, a round each (_give_way): first
#                                          little, then more, and again with what those rounds left; twice through at most
AFRESH = 2.5            # times the main run: how long one such start with its moves may take, where there is a limit
GIVE_WAY_OF_TIME = 0.5  # of the time that is left, where there is a limit and a plane could still be crossed: on a board of 745 connections that gave
#                          off at 53 open after half an hour, 16 of them went across its supply plane within a second, and were never tried
SMALL_NET = 4           # pads at most on a crystal's net: the chip, the crystal, a capacitor, perhaps a resistor
FINISH = 16             # times KiCad's last check of the board: what is kept back of time_limit_s to clean up and check what the search leaves
_CLOCK: list = []       # of a run with a limit: when half of it is over, and when all is
_LASTED: dict[str, float] = {}      # the last round of each kind of this run, in seconds (_give_way, _back_from_planes)
DETOUR_LIMIT = 2.0      # a net this many times as long as its pads need is named in the answer (_long_ways)
_ADVICE = ("portfolio", "judge", "stages", "passes")


def _pr(board_path: str) -> Project:
    p = Path(board_path)
    if p.suffix != ".kicad_pcb" or not p.exists():
        raise FileNotFoundError(f"{board_path} is not an existing .kicad_pcb")
    return Project.from_board(p)


@mcp.tool()
def route_board(board_path: str, nets: list[str] | None = None, ripup: str = "none", plan: dict | None = None,
                dry_run: bool = False, pour_vias: bool | dict = True, conditions: list | None = None, time_limit_s: float | None = None) -> dict:
    """Autoroute with the built-in router (pure Python, nothing to install). Routes every unrouted
    connection; tracks already on the board are kept. KiCad's DRC checks the result and any copper it
    rejects is removed again, so what's left is clean.
    nets: only these nets (names or globs, e.g. ["SDA","SCL","/USB_D?"]).
    ripup: "none" (keep existing tracks) | "nets" (re-route `nets`) | "all" (start over) | "move" (go on from a routed board: nothing is taken
      off, but what is there may move to let the rest through; pairs, crystals, locked and poured copper stay. Kept only if it gains.)
    plan (optional, mm): {"order":[nets], "global":{"via_cost":..,"layers":[..],
      "time_budget_s": 5..14400 (default: by the board's size, at least 90)}, "nets":{"<net>":{"priority","width","layers","avoid":[[x0,y0,x1,y1]],
      "max_vias","skip"}}, "diff_pairs":[{"p","n","gap","width"}], "regions":[{"rect","cost"|"forbid"}]}.
      route_analyze returns a suggested plan to start from.
    conditions: what the tracks must keep to, as ranges, on top of those in the project's kicad_mcp_conditions.json: [{"quantity":
      "track width", "of": ["net:+5V"], "lower": 0.8, "why": "heater"}]. Quantities on nets ("net:NAME" or a pattern): track width,
      clearance, via size, wire length (mm), length difference (two nets, mm), layer (1 = top), and area with "outside": [x0,y0,x1,y1].
      They only narrow the board's rules and the width a current needs; what leaves no range is refused, both entries named. The answer's
      conditions lists each range, what set it and the value reached.
    Ground/power nets with a zone are left to the pour, so add the zone (add_zone) BEFORE routing. A
    ground net with 6 or more pads and no zone is not routed at all (listed under skipped with the
    reason; plan.nets[net].skip=false routes it as tracks), other nets with no zone are routed as
    tracks, and a zone added afterwards joins only the pads it happens to reach
    (run_drc(refill_zones=True) lists the rest as unconnected). A pad
    the run's own tracks close in from its pour is routed once more together with those nets
    (pour_rescue in the answer); with ripup='none' copper already on the board is never moved.
    Four things happen by themselves. No track goes under a screw's head: the courtyard of a MountingHole footprint is closed
    outside, unless a region of the plan covers the hole. A net whose current the intent's loads give (a rail, what feeds it through a
    fuse, a switch node) is routed as wide as IPC-2221 wants, unless the plan or its net class says a width
    (widths_for_current), and nowhere thinner than that but where it leaves a pin whose neighbours stand too close:
    signals go round it. What finds no way at that width even so is joined thinner, and every track of this run that is
    too thin for the current in it is named (power_too_thin: net, place, amps, width, the width it needs). A dry_run leaves out that last
    step and counts such a connection as failed. On four layers and more these nets go on the outer ones, unless the plan gives them layers. A pad with a
    hole whose thermal relief a wire would leave a spoke short is joined to its pour solidly instead of giving the wire up (solid_pads). And each
    surface-mount pad of a poured net gets a via of its own down to the pour, in place of the tracks this run strung
    between such pads (pour_vias; false leaves them; an object changes how: gap_mm, reach_mm, step_mm, two_from_mm2, three_from_mm2,
    centre_pad_mm2, centre_pitch_mm, centre_most). What stays open is tried again with this run's copper round it
    taken up (gave_way), and only then across a plane, a supply's before ground's: crosses_planes says what runs where.
    time_budget_s is one search's; a full board with something open takes several (up to eight rounds, and as many again).
    time_limit_s: seconds by the clock for all of it. When they are up the best board so far is cleaned up, checked and kept, and the answer says so
      (time_limit) and what is still open. Half of the time left is the most that planning all tracks together may take, and the
      tries before one across a plane;
      a run that needs less is the same with and without a limit. Without one a big, full board can take an hour.
    Returns routed/total, failed connections with the reason, DRC counts and per-net length/vias; while something is
    unrouted, also where the board is too full and what to try. A net whose track goes a long way round is named (long_way_round: net, track_mm,
    direct_mm): with ripup='none' what stands on the board can leave only such a way, and ripup='move' lets it make room.
    A snapshot of the board is kept in <project>/.kicad-mcp/snapshots before writing."""
    from .._copper.pcb.guided import session
    check_not_open(board_path)
    how = chosen(POUR_VIAS, None if isinstance(pour_vias, bool) else pour_vias, "pour_vias")
    plan, held = _with_conditions(board_path, plan, conditions)
    asked = plan
    plan, wide = _with_current_widths(board_path, _clear_of_screws(load(board_path), plan))
    need = _least(plan, wide)
    had = {t.m_Uuid.AsString() for t in load(board_path).GetTracks()}
    was = Path(board_path).read_bytes()
    _labels(was, json.dumps(plan, sort_keys=True, default=str))
    given, whole = plan, _kept_whole(load(board_path), plan) if ripup in ("none", "move") and not dry_run else None
    plan = whole or plan        # the planes stay whole for as long as anything else is a way
    begun_at, cut_short = time.monotonic(), False
    try:
        if time_limit_s:
            _CLOCK[:] = begun_at + time_limit_s / 2, begun_at + time_limit_s
            Budget.stop_at = _CLOCK[1]
            _look(board_path, nets, {})
        clock = _delicate_first(board_path, plan, nets) if ripup == "none" and not dry_run else {}
        cool = _heat_first(board_path, plan, nets, how) if pour_vias is not False and ripup == "none" and not dry_run else {}
        old = {t.GetNetname() for t in load(board_path).GetTracks()} & set(wide.get("widths_for_current") or {})
        n_old = len(_look(board_path, sorted(old), {})[0]) if old and ripup == "none" and not dry_run else 0
        first = _power_first(board_path, plan, wide.get("widths_for_current") or {}, nets) \
            if ripup == "none" and not dry_run else {}
        if ripup == "move":
            nets, begun = _movable(board_path, plan, nets, set()), _look(board_path, nets, {})
            had = {t.m_Uuid.AsString() for t in load(board_path).GetTracks() if t.GetNetname() not in set(nets)}
        way = _moving(board_path, plan, nets, had) if first else {}     # the power tracks had the empty board to themselves; now they are tracks among others
        if way.get("nets"):
            # what moves is counted again by the main run; a net with copper from before this call doesn't move
            first["closed"] = n_old - len(_look(board_path, sorted(old), {})[0]) if old else 0
        bare, t_main = Path(board_path).read_bytes(), time.monotonic()

        def main(start: int = 0) -> dict:
            steer = {**(plan or {}), "global": {**((plan or {}).get("global") or {}), "start": start}} if start else plan
            how = {"ripup": "move", **way} if way.get("nets") else {"ripup": ripup, "nets": nets, "dry_run": dry_run}
            return _clean(session.route(_pr(board_path), plan=steer, **how))

        def afresh(start: int) -> dict:
            write_bytes(board_path, bare)
            forget(board_path)
            return main(start)
        out = main()
        t_main = time.monotonic() - t_main
        if ripup == "move" and out.get("written"):
            opens, bad = _look(board_path, nets, out)
            if len(opens) > len(begun[0]) or bad > begun[1]:
                write_bytes(board_path, was)
                out.update(written=False, routed=0, unrouted_after=len(begun[0]), note="nothing gained: the board is as it was")
        if out.get("written") and not dry_run:
            _make_solid(board_path, plan, out)
        out.update(wide)
        for before in filter(None, (first, cool, clock)):
            out["checkpoint"], out["written"] = before["checkpoint"], True
            out["routed"] += before["closed"]
            out["total"] += before["closed"]
        forget(board_path)
        if out.get("written"):
            # where the limit won't do for both, going on with what the board allows so far leaves time for going across a plane: as much for a supply's,
            # with rounds of its own, and that of one run for ground's
            share = 1.0
            if whole and Budget.stop_at is not None:
                share = GIVE_WAY_OF_TIME
                if all(_plane_layers(load(board_path)).values()):
                    share = max(share, 1 - t_main / max(Budget.stop_at - time.monotonic(), 1.0))
            with Budget.part(share):
                out.update(_give_way(board_path, had, plan, nets, out, wide.get("widths_for_current"), how, afresh if ripup == "none" else None, t_main))
        cut_short = out.pop("cut_short", False)
        if not dry_run and (out.get("failed") or out.get("unrouted_after")) and not Budget.late():
            if late := _thin_at_last(board_path, had, plan, asked, nets, out):
                out.update(late)
                out.pop("note", None)       # (that nothing was gained)
                _recount(board_path, had, out)
        crossed = _across_planes(board_path, had, given, nets, out, wide.get("widths_for_current"), how) \
            if whole and (out.get("failed") or out.get("unrouted_after")) and not Budget.late() else {}
        out.update(crossed)
        again, cut_short = cut_short and not crossed.get("cut_short"), cut_short or bool(out.pop("cut_short", False))
        if crossed:
            for _ in range(3):
                if Budget.late() or not _back_from_planes(board_path, had, plan, given, nets, out):
                    break
        if again and (out.get("failed") or out.get("unrouted_after")) and not Budget.late():      # what went across took less than was kept for it
            more = _give_way(board_path, had, plan, nets, out, wide.get("widths_for_current"), how)
            cut_short = more.pop("cut_short", False)
            out.update(more, gave_way=(out.get("gave_way") or []) + (more.get("gave_way") or []))
        if not dry_run and out.get("failed") and not Budget.late():
            _make_solid(board_path, plan, out)
        if not dry_run and (out.get("failed") or out.get("unrouted_after")) and not Budget.late():
            if late := _flawed_at_last(board_path, given, nets, out):
                out.pop("removed_after_drc", None)
                out.pop("note", None)
                out.update(late)
        if out.get("written"):
            if cut := _crossings(board_path, had):
                out["crosses_planes"] = cut
            if pour_vias is not False:
                out.update(_join_pours(board_path, had, plan, set(out.get("nets") or {}), how))
            clean = lambda: (drop_islands(board_path, had) + trim_tails(board_path, had), remove_dangling(board_path, had))  # noqa: E731
            tails, n = clean()
            grown = _widened(board_path, had, need)
            if not Budget.late() and (room := _room_for_power(board_path, had, plan, nets, out, need, how)):
                grown, tails, n = grown + room, *map(sum, zip((tails, n), clean()))
            if n:
                out["dangling_stubs_removed"] = n
            seated = seat_ends(board_path, had)
            if seated:
                out["ends_seated"] = seated
            _recount(board_path, had, out)
            out.update(_too_thin(board_path, had))
            if long := _long_ways(board_path, had, plan):
                out["long_way_round"] = long
        elif not dry_run and Path(board_path).read_bytes() != was:      # looking fills the pours; nothing routed is nothing written
            write_bytes(board_path, was)
    except BaseException:
        if not dry_run and Path(board_path).read_bytes() != was:    # all or nothing
            write_bytes(board_path, was)
        raise
    finally:
        forget(board_path)
        _labels(os.urandom(16))
        late, Budget.stop_at = Budget.late(), None
        _CLOCK.clear()
        _LASTED.clear()
    if late or cut_short and (out.get("failed") or out.get("unrouted_after")):
        out["time_limit"] = {"seconds": time_limit_s, "took": round(time.monotonic() - begun_at), "note": "the time was up before the search was done: "
                             "this is the best board it had by then. More time, or ripup='move' on this board, goes on from it"}
    if held:            # (a dry run writes nothing: only what is asked)
        out["conditions"] = held if dry_run else route_conditions.reached(load(board_path), held, {f["net"] for f in out.get("failed") or []})
    if out.get("written") and not out.get("failed"):    # how to do better is for a board that isn't finished
        for k in _ADVICE:
            out.pop(k, None)
    return out


def _labels(*of) -> None:
    """KiCad names every new track with a random label, and orders the tracks of a saved board by it: the next step then meets them in another
    order each time. From here on the labels follow from what is given: the same board and plan, the same labels."""
    pcbnew.KIID.SeedGenerator(int.from_bytes(hashlib.sha256(repr(of).encode()).digest()[:4], "big"))


def _lane(b) -> float:
    """mm from one track's centre to the next one's where they lie as close as the rules let them: the middle one of the board's
    nets. How near counts as near is measured in these (as the router does: repair.lane)."""
    ns = b.GetDesignSettings().m_NetSettings
    each = sorted(c.GetTrackWidth() + c.GetClearance() for c in (ns.GetEffectiveNetClass(n) for n in {p.GetNetname() for p in b.GetPads()} if n))
    return each[len(each) // 2] / 1e6 if each else 0.4


def _make_solid(board_path: str, plan: dict | None, out: dict) -> None:
    """The router gives up a wire that leaves a ground pad's thermal relief a spoke short. Where that pad has a hole, it
    is joined to its pour solidly and those nets are routed once more; out is brought up to date, solid_pads names the
    pads. Any other pad keeps its relief: a small one needs it to be soldered evenly."""
    from .._copper.pcb.guided import session
    for _ in range(2):          # a wire that fits now can crowd the next pad
        b, solid = load(board_path), []
        at = [f["where"] for f in out.get("failed") or [] if "starved_thermal" in str(f.get("reason")) and f.get("where")]
        for fp in b.GetFootprints():
            for p in fp.Pads():
                if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH and p.GetLocalZoneConnection() != pcbnew.ZONE_CONNECTION_FULL \
                        and any((p.GetPosition() - pcbnew.VECTOR2I(iu(x), iu(y))).EuclideanNorm() < iu(0.02) for x, y in at):
                    p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
                    solid.append(f"{fp.GetReference()}.{p.GetNumber()}")
        if not solid:
            return
        save(b, board_path)
        forget(board_path)
        nets = sorted({f["net"] for f in out["failed"]})
        more = _clean(session.route(_pr(board_path), plan=plan, ripup="none", nets=nets))
        forget(board_path)
        out["solid_pads"] = sorted({*out.get("solid_pads", ()), *solid})
        out["routed"] = out["total"] - (more["total"] - more["routed"])
        out["failed"] = more["failed"]
        out["nets"] = {**(out.get("nets") or {}), **(more.get("nets") or {})}
        for k in ("unrouted_after", "drc", "revision"):
            if more.get(k) is not None:
                out[k] = more[k]


def _names(pattern: str, net: str) -> bool:
    """A plan's net name or pattern means this net, as the router reads it: with or without the sheet path in front."""
    return any(fnmatch(n, pattern) for n in (net, net.lstrip("/"), net.rsplit("/", 1)[-1]))


def _with_current_widths(board_path: str, plan: dict | None) -> tuple[dict | None, dict]:
    """The plan with a width for each net whose current is known and that it gives none, and what to report. No track of such
    a net may then go thinner where that would fit better (neck), and one whose class or plan is wider than its current
    asks no thinner than what it asks (least_widths): the search finds the full width a way, or none. A net the plan gives
    a width for each layer (widths, z) is left to it."""
    from ..checks.power_widths import least_widths, needed_widths
    try:
        wide, least = needed_widths(board_path), least_widths(board_path)
    except Exception as e:  # noqa: BLE001  (an intent or schematic that can't be read must not stop routing)
        return plan, {"widths_for_current": {"not_known": f"{type(e).__name__}: {e}"}}
    if not (wide or least) or not isinstance(plan or {}, dict) or not isinstance((plan or {}).get("nets") or {}, dict):
        return plan, {}
    mine = dict((plan or {}).get("nets") or {})
    said = {n: {k for pat, f in mine.items() if isinstance(f, dict) and _names(pat, n) for k in f} for n in {**least, **wide}}
    # the wide ones first, while there is still a straight way for them; a thin signal gets round them
    add = {n: {**({} if "priority" in said[n] else {"priority": WIDE_FIRST}), **mine.get(n, {}), "width": w["width_mm"]}
           for n, w in wide.items() if "width" not in said[n]}
    outer = _outer_only(board_path, plan) if add else None
    for n in add:
        if outer and "layers" not in said[n] and "widths" not in said[n]:
            add[n]["layers"] = outer
    held = {n: {**mine.get(n, {}), **add.get(n, {}), "neck": False if n in add else w, "neck_at_pins": True}
            for n, w in least.items() if not said[n] & {"neck", "neck_at_pins", "widths", "z"}}
    return ({**(plan or {}), "nets": {**mine, **add, **held}} if add or held else plan,
            {"widths_for_current": {n: wide[n] for n in add}} if add else {})


def _with_conditions(board_path: str, plan: dict | None, more: list | None) -> tuple[dict | None, list]:
    """The plan with the project's conditions and these in it (route_conditions), and what to report on. None given: the plan as it came."""
    entries = route_conditions.of_project(board_path) + route_conditions.read(more or [])
    if not entries:
        return plan, []
    from ..checks.power_widths import least_widths
    try:
        least = least_widths(board_path)
    except Exception:  # noqa: BLE001  (route_board says so itself: widths_for_current)
        least = {}
    current = [{"quantity": "track width", "of": ["net:" + n], "lower": w, "from": "formula", "why": "IPC-2221, for its current"} for n, w in least.items()]
    return route_conditions.into(plan, entries, load(board_path), current)


def _least(plan: dict | None, wide: dict) -> dict:
    """{net: {"width_mm"}} no track of this run should be thinner than: the widths given for a current, and those held for one."""
    held = {n: {"width_mm": f["neck"]} for n, f in ((plan or {}).get("nets") or {}).items()
            if isinstance(f, dict) and f.get("neck_at_pins") and f.get("neck") and f["neck"] is not True}
    held |= wide.get("widths_for_current") or {}
    for n, lim in _limits(plan).items():
        least = (lim.get("track width") or [None])[0]
        if least and least > (held.get(n) or {}).get("width_mm", 0.0):
            held[n] = {"width_mm": least}
    return held


def _limits(plan: dict | None) -> dict:
    """{net: what the conditions ask of it}"""
    return ((plan or {}).get("limits") or {}).get("nets") or {}


def _thin_at_last(board_path: str, had: set, plan: dict | None, asked: dict | None, nets: list[str] | None, out: dict) -> dict:
    """What a net with a known current has no way for at the width that asks, whatever gave way: joined with a thinner
    track after all, since a warm connection can be put right and the answer names it (power_too_thin), and one left open
    is only another fault. First that net alone, then with the others of its kind movable and as free, but no net with
    copper from before the run. Not a net the caller's own plan says may not go thinner. {} when that closed nothing."""
    from .._copper.pcb.guided import session
    own = [p for p, f in ((asked or {}).get("nets") or {}).items() if isinstance(f, dict) and {"neck", "neck_at_pins"} & set(f)]
    hold = {n for n, f in ((plan or {}).get("nets") or {}).items()
            if isinstance(f, dict) and "neck_at_pins" in f and not any(_names(p, n) for p in own)}
    opens, errors = _look(board_path, nets, out)
    got: dict = {}
    for ripup in ("none", "move"):
        mine = sorted({n for u in opens for n in u["nets"]} & hold)
        if not mine or Budget.late():
            break
        may = [n for n in _movable(board_path, plan, nets, had) if n in hold] if ripup == "move" else []
        if ripup == "move" and not may:
            break
        free = {*mine, *may}
        loose = {n: {k: v for k, v in f.items() if k not in ("neck", "neck_at_pins")} if n in free else f for n, f in plan["nets"].items()}
        was = Path(board_path).read_bytes()
        new = _clean(session.route(_pr(board_path), plan={**plan, "nets": loose}, ripup=ripup, nets=may or mine,
                                   **({"still": sorted(free - set(may))} if may else {})))
        forget(board_path)
        now, bad = _look(board_path, nets, out)
        if len(now) >= len(opens) or bad > errors:
            write_bytes(board_path, was)
            forget(board_path)
            continue
        opens, errors, still = now, bad, {n for u in now for n in u["nets"]}
        got = {"failed": [f for f in out.get("failed") or [] if f.get("net") in still], "unrouted_after": len(now),
               "routed": out["total"] - len(now), "written": True, "checkpoint": out.get("checkpoint") or got.get("checkpoint") or new["checkpoint"]}
    return got


def _flawed_at_last(board_path: str, plan: dict | None, nets: list[str] | None, out: dict) -> dict:
    """What is still open, once more, and now it stays though a ground pad loses a spoke for it or a mask opening is
    bridged (boardfile.FLAWS): KiCad names those, and each is better than an open connection. {} when that closed nothing."""
    from .._copper.pcb.boardfile import FLAWS
    from .._copper.pcb.guided import session
    opens, errors = _look(board_path, nets, out, FLAWS)
    if not opens:
        return {}
    was = Path(board_path).read_bytes()
    new = _clean(session.route(_pr(board_path), plan={**(plan or {}), "global": {**((plan or {}).get("global") or {}), "flaws_stay": True}},
                               ripup="none", nets=nets))
    forget(board_path)
    now, bad = _look(board_path, nets, out, FLAWS)
    if len(now) >= len(opens) or bad > errors:
        write_bytes(board_path, was)
        forget(board_path)
        return {}
    return {"failed": new.get("failed") or [], "unrouted_after": len(now), "routed": out["total"] - len(now), "written": True,
            **{k: new[k] for k in ("removed_after_drc",) if new.get(k)}, "checkpoint": out.get("checkpoint") or new["checkpoint"]}


def _clear_of_screws(b, plan: dict | None) -> dict | None:
    """The plan with what a screw's head covers, the courtyard of a mounting hole, closed on both outsides: a head turned down
    on a track cuts through the solder mask. Not where a region of the plan already says what the place is for; a net with
    a pad in there may pass."""
    if not isinstance(plan or {}, dict) or not isinstance((plan or {}).get("regions") or [], list):
        return plan
    given = [r["rect"] for r in (plan or {}).get("regions") or [] if isinstance(r, dict) and isinstance(r.get("rect"), list) and len(r["rect"]) == 4]
    add = []
    for f in b.GetFootprints():
        if not str(f.GetFPID().GetLibItemName()).startswith("MountingHole"):
            continue
        c, box = f.GetPosition(), f.GetCourtyard(pcbnew.F_CrtYd).BBox()
        x, y, r = c.x / 1e6, c.y / 1e6, min(box.GetWidth(), box.GetHeight()) / 2e6
        if r <= 0 or any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in given):
            continue
        for w, h in ((1, 0.38), (0.92, 0.71), (0.71, 0.92), (0.38, 1)):       # a circle, as the four rectangles in it
            rect = [round(v, 3) for v in (x - w * r, y - h * r, x + w * r, y + h * r)]
            near = pcbnew.BOX2I(pcbnew.VECTOR2I(int(rect[0] * 1e6), int(rect[1] * 1e6)), pcbnew.VECTOR2L(int(2e6 * w * r), int(2e6 * h * r)))
            inside = sorted({p.GetNetname() for p in b.GetPads() if p.GetNetname() and near.Intersects(p.GetBoundingBox())})
            add.append({"rect": rect, "forbid": True, "layers": [b.GetLayerName(pcbnew.F_Cu), b.GetLayerName(pcbnew.B_Cu)],
                        "name": f"screw head of {f.GetReference()}", **({"except": inside} if inside else {})})
    return {**(plan or {}), "regions": [*((plan or {}).get("regions") or []), *add]} if add else plan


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


def _delicate(b, plan: dict | None) -> dict[str, set]:
    """{net: the nets that stand or fall with it} for what has no second way: a crystal's two nets, which are short, stay on
    their layer and may take no via, and the plan's differential pairs, which want one lane wide enough for both. (Pairs
    only the board's rules name don't go first: laid as fixed copper before the crowd they shut in more than they gained, 55 connections
    open against 43 on an FPGA board.) An oscillator's supply is no such net, though its footprint is called one: it has more pads."""
    from .placer import is_ground
    from .placer import is_crystal
    names, pads = [str(n) for n in b.GetNetsByName().keys() if str(n)], Counter(p.GetNetname() for p in b.GetPads())
    out = {}
    for f in b.GetFootprints():
        if is_crystal(f.GetReference(), f.GetFPIDAsString()):
            mine = {n for n in (p.GetNetname() for p in f.Pads()) if n and not is_ground(n) and pads[n] <= SMALL_NET}
            out.update({n: {n} for n in mine - _poured(b)})
    pairs = (plan if isinstance(plan, dict) else {}).get("diff_pairs")
    for d in pairs if isinstance(pairs, list) else ():
        both = [n for n in names for k in "pn" if isinstance(d, dict) and isinstance(d.get(k), str) and _names(d[k], n)]
        out.update({n: set(both) for n in both})
    return out


def _delicate_first(board_path: str, plan: dict | None, nets: list[str] | None, open_ends: list = ()) -> dict:
    """What has no second way goes before anything else (_delicate): a wide track or a ground via laid there first leaves
    it none. It stands from then on, so it leaves the pads of others the room for a via where it can, and more round those that found none
    (``open_ends``). {} when that closed nothing."""
    from .._copper.pcb.guided import session
    b = load(board_path)
    mine = sorted(n for n in _delicate(b, plan) if nets is None or any(_names(p, n) for p in nets))
    if not mine:
        return {}
    of, lane = b.GetDesignSettings().m_NetSettings.GetEffectiveNetClass, _lane(b)
    via = {n: (of(n).GetViaDiameter() + of(n).GetClearance()) / 1e6 for n in {p.GetNetname() for p in b.GetPads()} if n and n not in mine}
    room = [*((p.GetBoundingBox(), via[p.GetNetname()]) for p in b.GetPads() if p.GetNetname() in via),
            *((pcbnew.BOX2I(p, pcbnew.VECTOR2L(0, 0)), CLOSE * lane) for p in open_ends)]
    rects = sorted({tuple(round(v, 3) for v in (o.GetLeft() / 1e6 - mm, o.GetTop() / 1e6 - mm, o.GetRight() / 1e6 + mm, o.GetBottom() / 1e6 + mm))
                    for o, mm in room})
    out = session.route(_pr(board_path), ripup="none", nets=mine, plan={**(plan or {}), "regions": [
        *((plan or {}).get("regions") or []), *({"rect": list(r), "cost": ASIDE, "name": "a way out"} for r in rects)]})
    forget(board_path)
    return {"checkpoint": out["checkpoint"], "closed": out["routed"]} if out.get("written") else {}


def _heat_first(board_path: str, plan: dict | None, nets: list[str] | None, how: dict | None = None) -> dict:
    """The vias under the chips' exposed pads, before a track on another layer takes their places: they carry the chip's heat down to its plane, and
    a track can go round. They stay for the whole run. {} when there is none to add."""
    from .._copper import project as projmod
    from .pour_vias import add_pad_vias
    from .routing import _fill
    want = {n for n in _poured(load(board_path)) if nets is None or any(_names(p, n) for p in nets)}
    was = Path(board_path).read_bytes()

    def opens() -> int:             # with the pours filled: what they reach by themselves isn't counted as closed here
        _fill(board_path)
        forget(board_path)
        b = load(board_path)
        b.BuildConnectivity()
        return b.GetConnectivity().GetUnconnectedCount(False)
    if not want or not add_pad_vias(board_path, want, exposed=True, limits=_limits(plan), options=how)["uuids"]:
        return {}
    done = Path(board_path).read_bytes()
    write_bytes(board_path, was)
    forget(board_path)
    cp, before = projmod.checkpoint(_pr(board_path), "before-guided-route"), opens()
    write_bytes(board_path, done)
    forget(board_path)
    return {"checkpoint": cp, "closed": max(before - opens(), 0)}


def _power_first(board_path: str, plan: dict | None, wide: dict, nets: list[str] | None) -> dict:
    """The nets with a stated current, routed at their full width (but for the stub out of a tight pin) or not at all while the
    board is still empty; what doesn't go is left for the main run. {} when that closed nothing."""
    from .._copper.pcb.guided import session
    mine = [n for n, w in wide.items() if isinstance(w, dict) and (nets is None or any(_names(p, n) for p in nets))]
    if not mine:
        return {}
    full = {n: {**plan["nets"][n], "neck": False} for n in mine}
    out = session.route(_pr(board_path), plan={**plan, "nets": {**plan["nets"], **full}}, ripup="none", nets=mine)
    forget(board_path)
    return {"checkpoint": out["checkpoint"], "closed": out["routed"]} if out.get("written") else {}


def _still_open(d: dict, nets: list[str] | None, skipped: set) -> list[dict]:
    """The unconnected items of a DRC report on the nets this run is to route: the ones named, less those the router leaves
    out on purpose (a ground net with no pour)."""
    out = []
    for u in d.get("unconnected_items", []):
        on = {m for i in u.get("items", []) for m in re.findall(r"\[([^\]]+)\]", i.get("description", ""))}
        if not on & skipped and (nets is None or any(_names(p, n) for p in nets for n in on)):
            out.append({"nets": on, "items": u.get("items", [])})
    return out


def _gaps(b, net: str) -> list:
    """[(point, point)]: where the parts of a net that isn't whole come nearest to each other, as many pairs as it lacks connections. (KiCad's check
    names one of the pairs too, but on a large board another one each time it is asked, and then no two runs are alike.)"""
    joined, groups, seen = b.GetConnectivity(), [], set()
    items = [*(p for p in b.GetPads() if p.GetNetname() == net), *(t for t in b.GetTracks() if t.GetNetname() == net)]
    for first in items:
        todo, at = [first], []
        while todo:
            x = todo.pop()
            if (k := x.m_Uuid.AsString()) in seen:
                continue
            seen.add(k)
            if isinstance(x, pcbnew.PCB_TRACK):
                at += [(p.x, p.y) for p in (x.GetStart(), x.GetEnd())]
            elif isinstance(x, pcbnew.PAD):
                at.append((x.GetPosition().x, x.GetPosition().y))
            todo += joined.GetConnectedItems(x)
        if at:
            groups.append(sorted(set(at)))
    groups.sort()
    out, way = [], {k: min((math.dist(p, q), p, q) for p in groups[0] for q in g) for k, g in enumerate(groups[1:], 1)}
    while way:                  # the nearest group next, and from it on to the others (Prim)
        k = min(way, key=lambda k: way[k])
        out.append(way.pop(k)[1:])
        for m in way:
            way[m] = min(way[m], min((math.dist(p, q), p, q) for p in groups[k] for q in groups[m]))
    return out


def _spots(b, opens: list[dict], failed: list) -> list:
    """Where the connections still open come nearest to what they are to join, and where the search said it got stuck on them."""
    b.BuildConnectivity()
    out = []
    for n in sorted({n for u in opens for n in u["nets"]}):
        here = [u for u in opens if n in u["nets"]]
        at = [p for pair in _gaps(b, n) for p in pair]
        if len(at) < 2 * len(here):         # parts of a pour that don't hang together: only the check knows where
            at += sorted((int(i["pos"]["x"] * 1e6), int(i["pos"]["y"] * 1e6)) for u in here for i in u["items"] if i.get("pos"))
        out += [pcbnew.VECTOR2I(*p) for p in at]
    still = {n for u in opens for n in u["nets"]}
    for f in failed:
        if f.get("net") and f["net"] not in still:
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


def _movable(board_path: str, plan: dict | None, nets: list[str] | None, had: set) -> list[str]:
    """The nets the router may lay again: those chosen, but for a pair's and a crystal's, and those that have copper named in had."""
    from .diff_pairs import _read_pairs
    b = load(board_path)
    still = {*_delicate(b, plan), *(n for d in _read_pairs(board_path) for n in (d["p"], d["n"])),
             *(t.GetNetname() for t in b.GetTracks() if t.m_Uuid.AsString() in had)}
    return sorted({n for n in (p.GetNetname() for p in b.GetPads()) if n and n not in still and (nets is None or any(_names(p, n) for p in nets))})


def _moving(board_path: str, plan: dict | None, nets: list[str] | None, had: set) -> dict:
    """For session.route(ripup='move'): the nets this run may lay again, and the others it is to route around what they have."""
    may = _movable(board_path, plan, nets, had)
    every = {n for n in (p.GetNetname() for p in load(board_path).GetPads()) if n and (nets is None or any(_names(p, n) for p in nets))}
    return {"nets": may, "still": sorted(every - set(may))}


def _look(board_path: str, nets: list[str] | None, out: dict, but: set = frozenset({"solder_mask_bridge"})) -> tuple[list[dict], int]:
    """(what is open now of what this run is to route, DRC errors but these types), the pours filled.
    (The router itself asks whether a bridged mask opening is new, or one that was so before a track came: new_markers.)"""
    from .routing import _fill
    skipped = {s["net"] for s in out.get("skipped") or [] if isinstance(s, dict) and s.get("net")}
    boardmod.filled(Path(board_path), lambda: _fill(board_path))
    forget(board_path)
    d = _drc_json(board_path)
    if _CLOCK and Budget.stop_at is not None:           # (the fuller the board, the longer it takes, and so does the cleaning up)
        Budget.stop_at = min(Budget.stop_at, max(_CLOCK[0], _CLOCK[1] - FINISH * boardmod.LAST_CHECK_S[0]))
    # a line that isn't whole yet is too short beside the rest of its bus: that is the open connection again, not an error of its own
    loose = {n for u in _still_open(d, None, set()) for n in u["nets"]}
    short = lambda v: v.get("type") in ("skew_out_of_range", "length_out_of_range") and loose & {  # noqa: E731
        n for i in v.get("items", []) for n in re.findall(r"\[([^\]]+)\]", i.get("description", ""))}
    return _still_open(d, nets, skipped), sum(v.get("severity") == "error" and v.get("type") not in but and not short(v) for v in d.get("violations", []))


def _give_way(board_path: str, had: set, plan: dict | None, nets: list[str] | None, out: dict, wide: dict | None = None, how: dict | None = None,
              afresh=None, took: float = 0.0) -> dict:
    """What a run lays first (wide power track, the vias of the poured nets) stands fixed for the rest of it, and on a
    crowded board it can take a pad's only way out. So, while something is open, the router first goes on with all that this run laid,
    movable (MOVES, and so after each round below that closed something), the nets with a stated current too: they keep their width. Then: this run's copper round the ends of
    what failed is taken up, and all that is open then is routed again together; kept when that leaves fewer open and no
    more DRC errors. Not taken up: copper that was there before the run (had), the vias in a chip's exposed pad, and in the first round a crystal's or a
    pair's nets, unless one is open itself; later also those that stand right at an open end, and always whole: a pair
    laid first can wall in its own connector's other pads. Of the nets with a stated current (wide) only what stands right
    at an open end goes, and unless the round before gained nothing they are laid again first and at full width: a
    supply taken up with the crowd came back thin. Over when nothing is open, or
    once every distance of GIVE_WAY in turn brought no gain. A board that is a few connections short even so is laid once more from nothing, from
    another start (afresh(1), afresh(2); took: how long the first time took), and the best of them stands."""
    from .._copper.pcb.core import together
    from .._copper.pcb.guided import session
    from .pour_vias import cooling
    if not (out.get("unrouted_after") or out.get("failed")):
        return {}
    got, failed, rounds, idle = {}, out.get("failed") or [], [], 0
    opens, errors = _look(board_path, nets, out)
    cut_short = False

    def no_time(kind: str) -> bool:         # a round that is cut off leaves more open than it found, and ends late: none begins that won't get as long as the last
        nonlocal cut_short
        cut_short = Budget.stop_at is not None and time.monotonic() + _LASTED.get(kind, 0.0) > Budget.stop_at
        return cut_short

    def all_may_move() -> None:             # with prices begun anew: before a round takes any up, and again on the board that a round made better
        nonlocal opens, errors, failed, got
        for _ in range(MOVES):
            may = _movable(board_path, plan, nets, had)
            if not opens or no_time("moved") or not {t.GetNetname() for t in load(board_path).GetTracks()} & set(may):
                return
            was, begun = Path(board_path).read_bytes(), time.monotonic()
            new = _clean(session.route(_pr(board_path), plan=plan, ripup="move", nets=may))
            forget(board_path)
            now, bad = _look(board_path, nets, out)
            _LASTED["moved"] = time.monotonic() - begun
            rounds.append({"moved": True, "open_before": len(opens), "open_after": len(now)})
            if not (new.get("written") and len(now) < len(opens) and bad <= errors):
                write_bytes(board_path, was)
                forget(board_path)
                return
            opens, errors, failed = now, bad, new.get("failed") or []
            got = {**got, "failed": failed, "unrouted_after": len(opens), "routed": out["total"] - len(opens)}
    all_may_move()
    lane = _lane(load(board_path))
    for mm in (n * lane for n in GIVE_WAY * 2):
        if not opens or idle == len(GIVE_WAY) or no_time("taken up"):
            break
        was, b, begun = Path(board_path).read_bytes(), load(board_path), time.monotonic()
        spots, r = _spots(b, opens, failed), int(mm * 1e6)
        still = {n for u in opens for n in u["nets"]}
        delicate = _delicate(b, plan)
        close = int(CLOSE * lane * 1e6)
        if any("taken_up" in r for r in rounds):
            still |= {t.GetNetname() for t in b.GetTracks() if t.GetNetname() in delicate and any(t.HitTest(p, close) for p in spots)}
        whole = {n for n, mates in delicate.items() if mates & still}
        stay = had | cooling(b, _poured(b), how)
        gone = [t for t in b.GetTracks() if t.m_Uuid.AsString() not in stay and (
            t.GetNetname() in whole or t.GetNetname() not in delicate
            and any(t.HitTest(p, min(r, close) if t.GetNetname() in (wide or {}) else r) for p in spots))]
        power = {t.GetNetname() for t in gone} & set(wide or {})
        power |= still & set(wide or {}) if power else set()        # all of them together, or those taken up shut the open one in again
        if not gone:
            continue
        n_gone = len(gone)
        for t in gone:
            b.Delete(t)
        save(b, board_path)
        forget(board_path)
        drop_islands(board_path, had)
        remove_dangling(board_path, had)
        forget(board_path)
        if whole:           # taken up or never laid: a crystal and a pair have one way, so it is theirs before the crowd's
            _delicate_first(board_path, plan, sorted(whole), spots)
        if power and not idle:
            _power_first(board_path, plan, {n: wide[n] for n in power}, nets)
        new = _clean(session.route(_pr(board_path), plan=plan, ripup="none", nets=nets))
        forget(board_path)
        now, bad = _look(board_path, nets, out)
        _LASTED["taken up"] = time.monotonic() - begun
        rounds.append({"within_mm": round(mm, 2), "taken_up": n_gone, "open_before": len(opens), "open_after": len(now)})
        if len(now) < len(opens) and bad <= errors:
            opens, errors, failed, idle = now, bad, new.get("failed") or [], 0
            got = {"failed": failed, "unrouted_after": len(opens), "routed": out["total"] - len(opens),
                   **({"diff_pairs": new["diff_pairs"]} if new.get("diff_pairs") and whole else {})}
            all_may_move()
        else:
            idle += 1
            write_bytes(board_path, was)
            forget(board_path)
    for start in (1, 2) if afresh and len(opens) <= together.FEW * out["total"] else ():
        if not opens or Budget.late() or Budget.stop_at is not None and time.monotonic() + AFRESH * took > Budget.stop_at:
            break
        was, stands = Path(board_path).read_bytes(), (opens, errors, failed, got)
        new = afresh(start)
        opens, errors = _look(board_path, nets, out)
        failed = new.get("failed") or []
        got = {"failed": failed, "unrouted_after": len(opens), "routed": out["total"] - len(opens),
               **({"diff_pairs": new["diff_pairs"]} if new.get("diff_pairs") else {})}
        rounds.append({"start": start, "open_before": len(stands[0]), "open_after": len(opens)})
        if new.get("written") and errors <= stands[1]:
            all_may_move()
        if not new.get("written") or errors > stands[1] or len(opens) >= len(stands[0]):
            write_bytes(board_path, was)
            forget(board_path)
            opens, errors, failed, got = stands
    return {**got, **({"gave_way": rounds} if rounds else {}), **({"cut_short": True} if opens and cut_short else {})}


def _plane_layers(b) -> dict[str, bool]:
    """{inner layer that a pour covers: whether it is ground's}. Not one that the board's setup calls a signal layer, where it calls others power
    layers and one of those has a ground plane (as plan.plane_layers)."""
    from .._copper.pcb.guided.plan import PLANE_SHARE
    from .placer import is_ground
    out: dict[str, bool] = {}
    box, under = b.GetBoardEdgesBoundingBox(), 0.0
    power = {lid for lid in b.GetEnabledLayers().CuStack() if pcbnew.IsInnerCopperLayer(lid) and b.GetLayerType(lid) == pcbnew.LT_POWER}
    for lid in power:
        under = max(under, sum(z.Outline().Area() for z in b.Zones() if not z.GetIsRuleArea() and z.IsOnLayer(lid) and is_ground(z.GetNetname())))
    told = under >= PLANE_SHARE * box.GetWidth() * box.GetHeight() > 0
    for z in b.Zones():
        if not z.GetIsRuleArea() and not z.IsTeardropArea():
            for lid in z.GetLayerSet().CuStack():
                if pcbnew.IsInnerCopperLayer(lid) and not (told and lid not in power):
                    name = b.GetLayerName(lid)
                    out[name] = out.get(name, False) or is_ground(z.GetNetname())
    return out


def _kept_whole(b, plan: dict | None) -> dict | None:
    """The plan with the planes closed to the router's last resort, a track across one. None where there is no plane,
    or the plan says itself what may be done with them: by plane_rescue, or by naming the layers, which are then the layers."""
    if {"plane_rescue", "layers"} & set((plan or {}).get("global") or {}) or not _plane_layers(b):
        return None
    return {**(plan or {}), "global": {**((plan or {}).get("global") or {}), "plane_rescue": False}}


def _across_planes(board_path: str, had: set, plan: dict | None, nets: list[str] | None, out: dict, wide: dict | None = None, how: dict | None = None) -> dict:
    """What found no way on the signal layers may cut a plane after all: a supply's first, and with that layer open the
    copper round what is left gives way again; only then ground's, which carries every signal's return. The answer names
    what crosses which (crosses_planes)."""
    from .._copper.pcb.guided import session
    from .._copper.pcb.v2.engine import PLANE_COST
    b = load(board_path)
    planes, g = _plane_layers(b), dict((plan or {}).get("global") or {})
    signal = g.get("layers") or [b.GetLayerName(x) for x in b.GetEnabledLayers().CuStack() if b.GetLayerName(x) not in planes]
    supply = [n for n, ground in planes.items() if not ground and n not in signal]
    # a supply's plane is for what has no other way, and for as little of it as will do: a board with sixty tracks across it kept five supply pads
    # cut off from what was left of it
    dear = {**dict.fromkeys(supply, PLANE_COST), **(g.get("layer_cost") or {})}
    ways = [{**g, "layers": [*signal, *supply], "layer_cost": dear, "plane_rescue": False}] if supply else []
    opens, errors = _look(board_path, nets, out)
    got, rounds = {}, list(out.get("gave_way") or [])
    for way in [*ways, g]:
        if not opens or Budget.late():
            break
        was = Path(board_path).read_bytes()
        new = _clean(session.route(_pr(board_path), plan={**(plan or {}), "global": way}, ripup="none", nets=nets))
        forget(board_path)
        now, bad = _look(board_path, nets, out)
        if len(now) < len(opens) and bad <= errors:
            opens, errors = now, bad
            got = {"failed": new.get("failed") or [], "unrouted_after": len(opens), "routed": out["total"] - len(opens),
                   "written": True, "checkpoint": out.get("checkpoint") or got.get("checkpoint") or new["checkpoint"]}
        else:
            write_bytes(board_path, was)
            forget(board_path)
        if opens and way is not g:
            before = {**out, **got}
            got.update(_give_way(board_path, had, {**(plan or {}), "global": way}, nets, before, wide, how))
            rounds.extend(got.pop("gave_way", []))
            opens, errors = _look(board_path, nets, out)
    return {**got, **({"gave_way": rounds} if rounds else {})}


def _back_from_planes(board_path: str, had: set, plan: dict | None, given: dict | None, nets: list[str] | None, out: dict) -> bool:
    """With a plane's layer open the search takes it where it is short, not only where nothing else is a way. So at the end
    what this run laid there is taken up and tried on the signal layers alone, now that all the rest is down. Where some
    nets find no way, the others come back and those stay (the next call has them alone); where none does, only what is open
    then goes across again. Kept when less crosses and nothing more is open or
    wrong. Whether it was."""
    from .._copper.pcb.guided import session
    cut = _crossings(board_path, had)
    length = lambda c: sum(sum(x.values()) for x in c.values())  # noqa: E731

    def no_time() -> bool:                  # for laying them once more (as long as it took the last time, or a round of _give_way)
        return Budget.stop_at is not None and time.monotonic() + _LASTED.get("back", _LASTED.get("moved", 0.0)) > Budget.stop_at
    if length(cut) < 1 or no_time():
        return False
    opens, errors = _look(board_path, nets, out)
    b, was = load(board_path), Path(board_path).read_bytes()
    delicate, g = _delicate(b, given), dict((given or {}).get("global") or {})
    signal = g.get("layers") or [n for n in (b.GetLayerName(x) for x in b.GetEnabledLayers().CuStack()) if n not in _plane_layers(b)]
    across = {**(given or {}), "global": {**g, "layers": [*signal, *(n for n in cut if n not in signal)], "plane_rescue": False}}
    crossing = {n for of in cut.values() for n in of} - set(delicate)

    def taken_up(which: set) -> None:
        write_bytes(board_path, was)
        forget(board_path)
        b = load(board_path)
        for t in list(b.GetTracks()):
            if t.Type() != pcbnew.PCB_VIA_T and b.GetLayerName(t.GetLayer()) in cut and t.m_Uuid.AsString() not in had and t.GetNetname() in which:
                b.Delete(t)
        save(b, board_path)
        forget(board_path)
        drop_islands(board_path, had)
        remove_dangling(board_path, had)

    def laid(way: dict | None) -> tuple[list, int]:
        begun = time.monotonic()
        forget(board_path)
        session.route(_pr(board_path), plan=way, ripup="none", nets=nets)
        forget(board_path)
        got = _look(board_path, nets, out)
        _LASTED["back"] = time.monotonic() - begun
        return got

    def good() -> bool:
        return len(now) <= len(opens) and bad <= errors and length(_crossings(board_path, had)) < length(cut) - 1

    taken_up(crossing)
    now, bad = laid(plan)
    stay, partly = set(), False
    while len(now) > len(opens) and (more := {n for u in now for n in u["nets"]} & crossing - stay) and crossing - stay - more and not no_time():
        stay, partly = stay | more, True
        taken_up(crossing - stay)
        now, bad = laid(plan)
        if good():
            return True
    if partly and not no_time():
        taken_up(crossing)
        now, bad = laid(plan)
    if len(now) > len(opens) and not no_time():
        now, bad = laid(across)
    if good():
        return True
    write_bytes(board_path, was)
    forget(board_path)
    return False


def _crossings(board_path: str, had: set) -> dict[str, dict]:
    """{plane layer: {net: mm of this run's track on it}}."""
    b, out = load(board_path), {}
    planes = _plane_layers(b)
    for t in b.GetTracks():
        name = b.GetLayerName(t.GetLayer())
        if t.Type() != pcbnew.PCB_VIA_T and name in planes and t.m_Uuid.AsString() not in had:
            of = out.setdefault(name, {})
            of[t.GetNetname()] = round(of.get(t.GetNetname(), 0) + t.GetLength() / 1e6, 1)
    return out


def _widened(board_path: str, had: set, wide: dict) -> int:
    """The router draws a net at one width and gives the whole of a stretch up to a thin one where part of it doesn't
    fit; here this run's tracks get back what does fit. Undone if DRC then finds an error more. Returns the pieces."""
    from ..checks.power_widths import widen
    need = {n: w["width_mm"] for n, w in wide.items() if isinstance(w, dict)}
    if not need:
        return 0
    mine = {t.m_Uuid.AsString() for t in load(board_path).GetTracks()} - had
    before, was = _drc_json(board_path), Path(board_path).read_bytes()
    n = widen(board_path, need, mine)
    if n:
        errs = lambda d: sum(v.get("severity") == "error" for v in d.get("violations", []))  # noqa: E731
        if errs(_drc_json(board_path)) > errs(before):
            write_bytes(board_path, was)
            forget(board_path)
            return 0
    return n


def _room_for_power(board_path: str, had: set, plan: dict | None, nets: list[str] | None, out: dict, wide: dict, how: dict | None = None) -> int:
    """A signal can go another way, a supply's current can't: where a power track of this run is still thinner than its
    current asks because this run's signals stand beside it, those are taken up, it gets its width, and they are laid
    again. A pour's via to a pad makes room too, with its stub, and the pad gets another. All places at once, then net by net,
    then one by one; each kept only when no connection is open that wasn't and DRC finds no error more. Returns how many
    times that worked."""
    from .._copper.pcb.guided import session
    from .pour_vias import add_pad_vias
    from ..checks.power_widths import beside_thin, widen
    need = {n: w["width_mm"] for n, w in wide.items() if isinstance(w, dict)}
    if not need:
        return 0
    b, made, tried = load(board_path), 0, set()
    delicate = _delicate(b, plan)
    spare, poured = set(need) | set(delicate), _poured(b)
    mine = lambda b: {t.m_Uuid.AsString() for t in b.GetTracks()} - had  # noqa: E731
    lack, by = beside_thin(b, need, mine(b), spare)
    opens, errors = (len(x) if isinstance(x, list) else x for x in _look(board_path, nets, out)) if any(by.values()) else (0, 0)
    ways = [plan]
    if cut := [n for n, ground in _plane_layers(b).items() if not ground and n in (out.get("crosses_planes") or {})]:
        g = (plan or {}).get("global") or {}        # what already goes across the supply's plane may do so again
        ways.append({**(plan or {}), "global": {**g, "layers": [*(g.get("layers") or ["F.Cu", "B.Cu"]), *cut]}})
    for _ in range(PLACES + len(need) + 1):
        b, was = load(board_path), Path(board_path).read_bytes()
        of: dict[str, set] = {}
        for t in b.GetTracks():
            if by.get(t.m_Uuid.AsString()):
                of.setdefault(t.GetNetname(), set()).add(t.m_Uuid.AsString())
        turn = next((g for g in ({u for us in of.values() for u in us}, *(of[n] for n in sorted(of)), *({u} for n in sorted(of) for u in sorted(of[n])))
                     if g and frozenset(g) not in tried), None)
        if turn is None or Budget.late():
            break
        tried.add(frozenset(turn))
        away = set().union(*(by[u] for u in turn))
        gone = [t for t in b.GetTracks() if t.m_Uuid.AsString() in away]
        run, joined = mine(b), b.GetConnectivity()
        stubs = [t for t in b.GetTracks() if t.GetNetname() in poured and t.m_Uuid.AsString() in run]
        ahead = [t for t in gone if t.GetNetname() in poured]
        while ahead:            # a pour's via goes with its stub: half of one would hold the pad's place
            t = ahead.pop()
            more = [o for o in stubs if o.m_Uuid.AsString() not in away and any(o.m_Uuid == x.m_Uuid for x in joined.GetConnectedTracks(t))]
            away |= {o.m_Uuid.AsString() for o in more}
            gone, ahead = gone + more, ahead + more
        piercing = {t.GetNetname() for t in gone} & poured
        for t in gone:
            b.Delete(t)
        save(b, board_path)
        forget(board_path)
        drop_islands(board_path, had)
        widen(board_path, need, mine(load(board_path)))
        forget(board_path)
        if piercing:
            add_pad_vias(board_path, piercing, limits=_limits(plan), options=how)
            forget(board_path)
        may = [n for n in _movable(board_path, plan, nets, had) if n not in spare]       # the other signals may move for them
        for way in ways:
            g = (way or {}).get("global") or {}
            way = {**(way or {}), "global": {**g, "time_budget_s": min(g.get("time_budget_s") or ROOM_S, ROOM_S)}}
            session.route(_pr(board_path), plan=way, ripup="move" if may else "none", nets=may or nets)
            forget(board_path)
            now, bad = _look(board_path, nets, out)
            if len(now) <= opens:
                break
        drop_islands(board_path, had)
        forget(board_path)
        b = load(board_path)
        less, then = beside_thin(b, need, mine(b), spare)
        if len(now) <= opens and bad <= errors and less < lack * 0.95:
            lack, by, made = less, then, made + 1
        else:
            write_bytes(board_path, was)
            forget(board_path)
    return made


def _poured(b) -> set:
    return {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea() and not z.IsTeardropArea()}


def _join_pours(board_path: str, had: set, plan: dict | None, routed: set, how: dict | None = None) -> dict:
    """Vias for the surface-mount pads of the poured nets this run routed (see pour_vias)."""
    from .pour_vias import join_pour_pads
    b = load(board_path)
    poured = _poured(b) & routed
    mine = {t.m_Uuid.AsString() for t in b.GetTracks()} - had
    late = join_pour_pads(board_path, poured, mine, _limits(plan), how) if poured and mine else {"pads_joined": 0}
    return {"pour_vias": late} if "vias" in late or late.get("no_room") else {}


def _too_thin(board_path: str, had: set) -> dict:
    """{"power_too_thin": this run's tracks that are thinner than the current in them asks for} (power_widths.too_thin), or {}."""
    from ..checks.power_widths import too_thin
    try:
        thin = too_thin(board_path, {t.m_Uuid.AsString() for t in load(board_path).GetTracks()} - had)
    except Exception as e:  # noqa: BLE001  (as with the widths: what can't be read must not stop routing, but it is said)
        return {"power_too_thin": {"not_known": f"{type(e).__name__}: {e}"}}
    return {"power_too_thin": thin} if thin else {}


def _long_ways(board_path: str, had: set, plan: dict | None) -> list[dict]:
    """The nets this run laid track on that go a long way round, worst first: net, track_mm (all of the net's), direct_mm (the shortest tree
    over its pads, at 45 degrees). Long is DETOUR_LIMIT times that, and by more than a via is worth.
    Not a poured net, whose way the copper area is."""
    b, g = load(board_path), (plan or {}).get("global") or {}
    worth, poured = float(g.get("via_cost") or 5.0), _poured(b)
    pads, track, mine = {}, {}, set()
    for p in b.GetPads():
        pads.setdefault(p.GetNetname(), []).append((p.GetPosition().x / 1e6, p.GetPosition().y / 1e6))
    for t in b.GetTracks():
        if t.Type() != pcbnew.PCB_VIA_T:
            track[t.GetNetname()] = track.get(t.GetNetname(), 0.0) + t.GetLength() / 1e6
            mine |= {t.GetNetname()} if t.m_Uuid.AsString() not in had else set()
    out = []
    for n in sorted(mine - poured - {""}):
        rest, near = pads.get(n, [])[1:], {}
        last, direct = pads.get(n, [(0, 0)])[0], 0.0
        while rest:             # (Prim: always the pad nearest to what is joined)
            for i, (x, y) in enumerate(rest):
                dx, dy = abs(x - last[0]), abs(y - last[1])
                near[x, y] = min(near.get((x, y), 1e9), max(dx, dy) + (2 ** 0.5 - 1) * min(dx, dy))
            last = min(rest, key=lambda q: (near[q], q))
            rest.remove(last)
            direct += near[last]
        if track[n] > DETOUR_LIMIT * direct and track[n] - direct > worth:
            out.append({"net": n, "track_mm": round(track[n], 1), "direct_mm": round(direct, 1)})
    return sorted(out, key=lambda x: (x["direct_mm"] - x["track_mm"], x["net"]))


def _recount(board_path: str, had: set, out: dict) -> None:
    """The answer's figures for the copper as it stands after the steps that follow the router."""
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
    drc = boardmod.drc(_pr(board_path))
    old = out.get("drc") or {}
    kept = {k: old[k] for k in ("new_errors", "constraint_errors") if k in old}        # its lists were of the board then
    out["drc"] = {**kept, **drc}
    if drc["unconnected"] < (out.get("unrouted_after") or 0):
        out["routed"] = min(out["total"], out["routed"] + out["unrouted_after"] - drc["unconnected"])      # (the rest of the board is counted in both)
        out["unrouted_after"] = drc["unconnected"]
    out["percent"] = round(100 * out["routed"] / out["total"], 1) if out["total"] else 100.0


def remove_dangling(board_path: str, had: set = frozenset(), rounds: int = 4) -> int:
    """Delete the track/via stubs DRC calls dangling that join nothing, but none in had (uuids). Each one is tried on its own
    against the board's connectivity and kept if taking it away opens a connection (a stub with a
    free end whose body still bridges two pieces of its net). Returns how many were removed."""

    def opens(b) -> int:
        b.BuildConnectivity()
        return b.GetConnectivity().GetUnconnectedCount(False)

    original = Path(board_path).read_bytes()
    start = len(_drc_json(board_path).get("unconnected_items", []))
    removed, kept = 0, set(had)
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
        write_bytes(board_path, original)
        forget(board_path)
        return 0
    return removed


@mcp.tool()
def route_analyze(board_path: str, nets: list[str] | None = None, ripup: str = "none",
                  heatmap_png: str | None = None) -> dict:
    """Read-only routing analysis: net table (kind, pads, unrouted, class), pours, keep-outs,
    congestion hot spots, and `suggested_plan` (editable, pass it to route_board(plan=...)) with the
    plan schema. heatmap_png writes a congestion picture there (needs Pillow)."""
    from .._copper.pcb.guided import session
    return _clean(session.analyze(_pr(board_path), ripup=ripup, nets=nets, heatmap_path=heatmap_png))
