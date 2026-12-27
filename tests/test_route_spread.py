"""Room between tracks, and the numbers that show it.

The router lays every track at the shortest legal path, so a track that bends round something runs at the
minimum clearance even where the board has room. The polish stage's spread pass slides such a segment
sideways (its neighbours keep their directions: no new bends, no vias, length grows by at most
polish.SPREAD_GROW of the routed length), and only to candidates that are legal at the raised clearance.
route_analyze reports the result as routing.quality (length, vias, gap to foreign copper, detours, track
narrower than its class).

Why: on the practice gamepad 22 % of the track ran at the 0.2 mm minimum with room beside it, and the
answer to "is it spaced out enough?" had no numbers. These tests fail if the pass stops moving a segment
that has room, moves one when the room is already there, adds vias or more than its length allowance, makes
DRC errors, or if quality reports a differential pair at its pair width as too narrow; and if copper the judge
re-lays late (on the gamepad: the pours pass's re-route round a walled-in GND pin) skips the clean-up the first
route got, which there left +5V at neck width over 36 mm and 11 vias more.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from kicad_mcp.pcb import board as B, routing as R
from kicad_mcp.pcb.guided_route import route_analyze, route_board
from kicad_mcp.pcb.rules import set_net_class
from kicad_mcp._copper.pcb.v2 import judge, polish


def _detour(brd: str) -> None:
    """A runs R1.2 to R2.1 on one line and has to bend under R4, which sits on that line (B walls it in from
    above); the routed A comes back as a 3-segment run whose middle segment has room below it."""
    for ref, x, y, rot in (("R1", 110, 128, 0), ("R2", 140, 128, 0), ("R3", 125, 103, 90), ("R4", 125, 128, 0)):
        B.place_footprint(brd, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, y, rotation_deg=rot)
    R.assign_net(brd, "A", ["R1.2", "R2.1"])
    R.assign_net(brd, "B", ["R3.1", "R4.2"])


def _routed(board: str, tag: str, spread) -> tuple[dict, dict]:
    """Route a copy of the board's project folder with global.spread = ``spread``: (route answer, quality)."""
    src = Path(board).parent
    dst = src.with_name(src.name + "_" + tag)
    shutil.copytree(src, dst)
    brd = str(dst / Path(board).name)
    r = route_board(brd, ripup="all", plan={"global": {"time_budget_s": 20, "spread": spread}})
    return r, route_analyze(brd)["routing"]["quality"]


def test_spread_opens_the_gap_without_vias_or_errors(board):
    """A wider target (1 mm) moves A's middle segment away from R4: the length-weighted median gap rises,
    the smallest gap does not fall, vias stay as they were, the length grows within the pass's allowance,
    and DRC has no errors."""
    _detour(board)
    r0, q0 = _routed(board, "off", False)
    r1, q1 = _routed(board, "wide", 1.0)
    for r in (r0, r1):
        assert r["routed"] == r["total"] == 2 and r["drc"]["errors"] == 0, r["drc"]
    assert q1["gap_mm"]["median"] >= q0["gap_mm"]["median"] + 0.15, (q0["gap_mm"], q1["gap_mm"])
    assert q1["gap_mm"]["min"] >= q0["gap_mm"]["min"] - 1e-6
    assert q1["vias"] == q0["vias"]
    assert q0["length_mm"] < q1["length_mm"] <= q0["length_mm"] * (1 + polish.SPREAD_GROW) + 0.1


def test_room_already_there_is_left_alone(board):
    """Here A is laid further from R4 than the default target (2 x its clearance): the default pass spends
    no length on it, so the board is the same as with the pass off."""
    _detour(board)
    _r0, q0 = _routed(board, "off", False)
    _r1, q1 = _routed(board, "default", True)
    assert q0["gap_mm"]["min"] >= polish.SPREAD_TARGET * 0.2 - 1e-6     # the premise: already past the target
    assert (q1["length_mm"], q1["vias"], q1["gap_mm"]) == (q0["length_mm"], q0["vias"], q0["gap_mm"])


def test_spread_values_are_checked(board):
    """global.spread takes true, false or a gap in mm (0.05 - 5); anything else is refused by name."""
    _detour(board)
    for bad in ("wide", 0.01, 9):
        try:
            route_board(board, ripup="all", plan={"global": {"time_budget_s": 5, "spread": bad}}, dry_run=True)
        except Exception as e:  # noqa: BLE001 — the plan error type is the router's own
            assert "spread" in str(e), e
        else:
            raise AssertionError(f"spread={bad!r} was accepted")


def test_quality_numbers(board):
    """quality: totals, track narrower than its class, and a differential pair measured against its pair
    width, not its class's track width; nothing is reported for a board with no copper."""
    for ref, x, y in (("R1", 110, 110), ("R2", 130, 110), ("R3", 110, 120), ("R4", 130, 120),
                      ("R5", 110, 130), ("R6", 130, 130)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, y)
    assert "quality" not in route_analyze(board)["routing"]
    R.assign_net(board, "SIG", ["R1.2", "R2.1"])
    R.assign_net(board, "USB_DP", ["R3.2", "R4.1"])
    R.assign_net(board, "USB_DN", ["R5.2", "R6.1"])
    set_net_class(board, "USB", track_width_mm=0.4, diff_pair_width_mm=0.2, diff_pair_gap_mm=0.2,
                  nets=["USB_DP", "USB_DN"])
    R.add_track(board, [[110.9125, 110], [129.0875, 110]], width_mm=0.15, net="SIG")   # under Default's 0.2
    R.add_track(board, [[110.9125, 120], [129.0875, 120]], width_mm=0.2, net="USB_DP")
    R.add_track(board, [[110.9125, 130], [129.0875, 130]], width_mm=0.2, net="USB_DN")
    q = route_analyze(board)["routing"]["quality"]
    assert q["vias"] == 0 and abs(q["length_mm"] - 3 * 18.175) < 0.2, q
    assert set(q["narrow"]) == {"SIG"} and q["narrow"]["SIG"]["min_w"] == 0.15, q["narrow"]
    assert q["at_min_mm"] == 0 and q["gap_mm"]["min"] > 1.0 and q["detours"] == [], q


def test_copper_relaid_by_the_judge_is_polished(board):
    """When the judge re-routes a connection (here: A, ripped as the judge starts), the new copper goes through
    the via-frugal re-lay and the polish passes on exactly that connection, as the first route's copper did;
    the raw search result needs a clean-up edit there, and the board ends routed with no DRC errors."""
    calls, seen = [], {}
    run0, judge0 = polish.run, judge.run

    def run(ctx, budget, passes=polish.PASSES, only=None):
        r = run0(ctx, budget, passes, only)
        calls.append((None if only is None else sorted(only), (r.data or {}).get("edits_total", 0)))
        return r

    def judge_run(ctx, b, pr, scratch, baseline, reroute, **kw):
        if "i" not in seen:
            i = seen["i"] = next(c.idx for c in ctx.conns if c.net == "A")
            ctx.state.rip_conn(i)
            ctx.state.set_status(i, "todo")
            reroute([i], b)
            seen["status"] = ctx.state.status(i)
        return judge0(ctx, b, pr, scratch, baseline, reroute, **kw)

    polish.run, judge.run = run, judge_run
    try:
        _detour(board)
        r = route_board(board, ripup="all", plan={"global": {"time_budget_s": 20}})
    finally:
        polish.run, judge.run = run0, judge0
    assert seen.get("status") == "routed", seen
    tidy = [n for only, n in calls if only == [seen["i"]]]
    assert tidy and tidy[0] > 0, calls
    assert r["routed"] == r["total"] == 2 and r["drc"]["errors"] == 0, r["drc"]
