"""repair_routing brings an edited, routed board back to a clean DRC, and _trim_stubs shortens a stub
the router leaves hanging past a tee without ever opening a connection.

Filled from tests/TEMPLATE_test.py (quality/properties.py)."""
from __future__ import annotations

import itertools

import kicad_mcp  # noqa: F401
from kicad_mcp.app import forget, load
from kicad_mcp.board import move_footprint, place_footprint, set_board_outline
from kicad_mcp.board_repair import _trim_stubs, repair_routing
from kicad_mcp.guided_route import _drc_json, route_board
from kicad_mcp.project import create_project
from kicad_mcp.routing import add_track, assign_net

R0805 = "Resistor_SMD:R_0805_2012Metric"
_n = itertools.count()


def _pad_xy(board, pad):
    ref, num = pad.split(".")
    fp = next(f for f in load(board).GetFootprints() if f.GetReference() == ref)
    p = next(q for q in fp.Pads() if q.GetNumber() == num).GetPosition()
    return round(p.x / 1e6, 4), round(p.y / 1e6, 4)


def _two(work):
    pr = create_project(str(work / f"b{next(_n)}"), "t")
    b = pr["board"]
    set_board_outline(b, 100, 100, 60, 40)
    place_footprint(b, R0805, "R1", "1k", 115, 115)
    place_footprint(b, R0805, "R2", "1k", 135, 115)
    assign_net(b, "A", ["R1.2", "R2.1"])
    return b


def _state(b):
    forget(b)
    bd = load(b)
    bd.BuildConnectivity()
    return (bd.GetConnectivity().GetUnconnectedCount(False),
            sum(v["type"] == "track_dangling" for v in _drc_json(b).get("violations", [])),
            sorted((round(t.GetStart().x / 1e6, 3), round(t.GetStart().y / 1e6, 3),
                    round(t.GetEnd().x / 1e6, 3), round(t.GetEnd().y / 1e6, 3)) for t in bd.GetTracks()))


def test_trim_stubs_shortens_a_stub_past_a_tee_whichever_way_it_was_drawn(work):
    """A stub out of R2.1 runs 4 mm down; R1.2's track tees onto it 2 mm down. The 2 mm past the
    tee is dead copper: it goes, whether the free end is the track's start or its end, and the
    joint stays. Fails if the wrong end moves, the stub is left whole, or a connection opens."""
    for reverse in (False, True):
        b = _two(work)
        a, c = _pad_xy(b, "R1.2"), _pad_xy(b, "R2.1")
        stub = [list(c), [c[0], c[1] + 4.0]]
        add_track(b, stub[::-1] if reverse else stub, width_mm=0.25, net="A")
        add_track(b, [list(a), [a[0], c[1] + 2.0], [c[0], c[1] + 2.0]], width_mm=0.25, net="A")
        unc, dangling, _ = _state(b)
        assert (unc, dangling) == (0, 1), (reverse, unc, dangling)
        assert _trim_stubs(b) == 1, reverse
        unc, dangling, segs = _state(b)
        assert (unc, dangling) == (0, 0), (reverse, unc, dangling)
        ends = {(s[0], s[1]) for s in segs} | {(s[2], s[3]) for s in segs}
        x = round(c[0], 3)
        assert (x, round(c[1] + 4.0, 3)) not in ends and (x, round(c[1] + 2.0, 3)) in ends, (reverse, segs)


def test_trim_stubs_leaves_what_it_cannot_shorten_safely(work):
    """Nothing dangling: no change. A stub with no joint along it (nothing to shorten back to) and a
    stub whose only joint is its far end: left alone, for remove_dangling to judge. Fails on any
    change to the copper."""
    b = _two(work)
    a, c = _pad_xy(b, "R1.2"), _pad_xy(b, "R2.1")
    add_track(b, [list(a), list(c)], width_mm=0.25, net="A")
    before = _state(b)
    assert _trim_stubs(b) == 0 and _state(b) == before
    add_track(b, [list(c), [c[0], c[1] + 3.0]], width_mm=0.25, net="A")  # dangles, nothing along it
    before = _state(b)
    assert before[1] == 1
    assert _trim_stubs(b) == 0 and _state(b) == before


def test_repair_routing_after_a_part_is_moved_onto_the_copper(work):
    """Route three resistors, then move R3 onto the track between R1 and R2: the copper now shorts.
    repair_routing must end with no DRC violation and nothing unconnected, without ripping up
    the whole board. Fails on any violation or open connection left, or if no track is left."""
    pr = create_project(str(work / "m"), "t")
    b = pr["board"]
    set_board_outline(b, 100, 100, 60, 40)
    for ref, x, y in (("R1", 110, 110), ("R2", 140, 110), ("R3", 125, 130), ("R4", 150, 130)):
        place_footprint(b, R0805, ref, "1k", x, y)
    assign_net(b, "A", ["R1.2", "R2.1"])
    assign_net(b, "B", ["R3.1", "R4.1"])
    assign_net(b, "C", ["R3.2", "R4.2"])
    assert route_board(b)["failed"] == []
    ay = _pad_xy(b, "R1.2")[1]
    move_footprint(b, "R3", 125, ay)
    forget(b)
    r = repair_routing(b)
    assert r["drc"] == {"violations": 0, "unconnected": 0}, r
    assert r["ripped_up"] >= 1 and r["failed"] == [], r
    forget(b)
    left = {t.m_Uuid.AsString() for t in load(b).GetTracks()}
    assert left, "every track was ripped up"


def test_repair_routing_on_a_clean_board_changes_nothing(work):
    """A routed board with a clean DRC: nothing ripped up, nothing routed, copper unchanged.
    Fails if a clean board is touched."""
    b = _two(work)
    assert route_board(b)["failed"] == []
    before = _state(b)
    r = repair_routing(b)
    assert (r["ripped_up"], r["routed"], r["drc"]) == (0, 0, {"violations": 0, "unconnected": 0}), r
    assert _state(b) == before
