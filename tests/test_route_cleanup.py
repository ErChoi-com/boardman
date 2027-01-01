"""Clearing dangling copper after routing removes every stub that joins nothing, and only those:
no connection is ever lost, and a "dangling" track that still bridges two pieces of its net stays.

The router leaves short escape stubs behind when DRC rejects the rest of a route. The old cleanup
removed all of them in one go and, when one of them turned out to be a bridge (a track with a
free end whose body still joins two pieces), put every stub back: NodeX-F407 kept all 12.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
"""
from __future__ import annotations

import itertools

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.app import forget, load
from kicad_mcp.pcb.board import place_footprint, set_board_outline
from kicad_mcp.pcb.guided_route import _drc_json, remove_dangling
from kicad_mcp.design.project import create_project
from kicad_mcp.pcb.routing import add_track, assign_net

R0805 = "Resistor_SMD:R_0805_2012Metric"
_n = itertools.count()


def _pad_xy(board, pad):
    ref, num = pad.split(".")
    fp = next(f for f in load(board).GetFootprints() if f.GetReference() == ref)
    p = next(q for q in fp.Pads() if q.GetNumber() == num).GetPosition()
    return round(p.x / 1e6, 4), round(p.y / 1e6, 4)


def _case(work):
    """Two resistors on net A joined by a track. Then, on random nets:
    junk  stubs off a pad, ending in free space (must go);
    bridge  a stub from R2.1 to a free end with R1.2's track T-joined to its middle: DRC calls it
            dangling, yet it is the only joint between R1 and R2 (must stay)."""
    def gen(rng):
        pr = create_project(str(work / f"b{next(_n)}"), "t")
        b = pr["board"]
        set_board_outline(b, 100, 100, 60, 40)
        y = rng.choice([115.0, 120.0])
        place_footprint(b, R0805, "R1", "1k", 115, y)
        place_footprint(b, R0805, "R2", "1k", 135, y)
        place_footprint(b, R0805, "R3", "1k", 125, y + 10)
        assign_net(b, "A", ["R1.2", "R2.1"])
        assign_net(b, "B", ["R1.1", "R3.1"])
        assign_net(b, "C", ["R2.2", "R3.2"])
        a, c = _pad_xy(b, "R1.2"), _pad_xy(b, "R2.1")
        bridge = rng.random() < 0.7
        if bridge:  # a stub down out of R2.1 to a free end, and R1.2's track T-joined to its middle:
            # the stub dangles, yet it is the only joint between the two
            add_track(b, [list(c), [c[0], c[1] + 4.0]], width_mm=0.25, net="A")
            add_track(b, [list(a), [a[0], c[1] + 2.0], [c[0], c[1] + 2.0]], width_mm=0.25, net="A")
        else:
            add_track(b, [list(a), list(c)], width_mm=0.25, net="A")
        junk = []
        for k in range(rng.randint(1, 4)):
            pad = rng.choice(["R1.1", "R3.1", "R3.2", "R2.2"])
            net = {"R1.1": "B", "R3.1": "B", "R3.2": "C", "R2.2": "C"}[pad]
            sx, sy = _pad_xy(b, pad)
            ex, ey = sx, sy + rng.choice([-1, 1]) * rng.uniform(1.5, 3.0)
            add_track(b, [[sx, sy], [ex, ey]], width_mm=0.2, net=net)
            junk.append(pad)
        forget(b)
        return {"board": b, "junk": len(junk), "bridge": bridge}
    return gen


def test_only_stubs_that_join_nothing_are_removed(work):
    """After the cleanup: DRC finds no dangling copper except a bridge that must stay, no connection
    is lost, and exactly the junk stubs are gone. Mistakes: giving up on every stub because one is
    a bridge (the NodeX bug), or deleting the bridge and opening the net."""
    def f(c):
        before = _drc_json(c["board"])
        n = remove_dangling(c["board"])
        forget(c["board"])
        return before, n, _drc_json(c["board"])

    def holds(c, out):
        before, n, after = out
        assert len(after["unconnected_items"]) <= len(before["unconnected_items"]), \
            f"a connection was lost: {[[i['description'] for i in u['items']] for u in after['unconnected_items']]}"
        left = [v["items"][0]["description"] for v in after["violations"] if v["type"] == "track_dangling"]
        assert len(left) == (1 if c["bridge"] else 0), f"dangling copper left: {left}"
        assert n == c["junk"], f"removed {n} stubs, {c['junk']} were junk"
    P.postcondition(f, _case(work), holds=holds, seeds=range(6))


def test_a_pour_filled_just_now_is_not_filled_again_for_the_check(board, monkeypatch):
    """On a board of 590 connections KiCad's check took 14 s, 5 of them for pours it had filled a moment before, and a run asks many times."""
    from pathlib import Path
    from kicad_mcp._copper.pcb import board as checks
    from kicad_mcp.pcb import board as B, routing as R
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 120)
    R.assign_net(board, "GND", ["R1.1"])
    R.add_zone(board, "GND", layer="F.Cu")
    asked, real = [], checks.env.run
    monkeypatch.setattr(checks.env, "run", lambda args, **k: asked.append("--refill-zones" in args) or real(args, **k))
    checks._REPORTS.clear()
    first = checks.report(Path(board))
    checks.filled(Path(board), lambda: R._fill(board))
    assert checks.report(Path(board)) == first and asked == [True]                  # what was said before the filling holds after it
    checks._REPORTS.clear()
    again = checks.report(Path(board))
    assert asked == [True, False] and [v["type"] for v in again["violations"]] == [v["type"] for v in first["violations"]]
    checks.filled(Path(board), lambda: 1 / 0)                                       # known to be filled
