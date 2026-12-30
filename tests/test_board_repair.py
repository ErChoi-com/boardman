"""repair_routing brings an edited, routed board back to a clean DRC, and _trim_stubs shortens a stub
the router leaves hanging past a tee without ever opening a connection.

Filled from tests/TEMPLATE_test.py (quality/properties.py)."""
from __future__ import annotations

import itertools

import kicad_mcp  # noqa: F401
from kicad_mcp.app import forget, load
from kicad_mcp.pcb.board import move_footprint, place_footprint, set_board_outline
from kicad_mcp.pcb.board_repair import _trim_stubs, repair_routing
from kicad_mcp.pcb.guided_route import _drc_json, route_board
from kicad_mcp.design.project import create_project
from kicad_mcp.pcb.routing import add_track, assign_net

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


def test_trim_stubs_puts_nothing_back_when_a_trim_would_open_a_connection(work):
    """The last guard: R3's track ends inside a copper pour of its net (a joint the trimmer's own
    joint test doesn't look for) and a short spur leaves it half way. Told this track dangles,
    _trim_stubs would cut it back to the spur and cut R3 off; the connectivity check after the
    trim sees that and nothing is saved. Fails on a saved trim or an opened connection."""
    import kicad_mcp.pcb.guided_route as G
    from kicad_mcp.pcb.routing import add_zone
    b = _two(work)
    place_footprint(b, R0805, "R3", "1k", 125, 135)
    assign_net(b, "A", ["R1.2", "R2.1", "R3.1"])
    a, c, r3 = _pad_xy(b, "R1.2"), _pad_xy(b, "R2.1"), _pad_xy(b, "R3.1")
    add_track(b, [list(a), list(c)], width_mm=0.25, net="A")
    x = r3[0]
    add_zone(b, "A", layer="F.Cu", polygon_mm=[[x - 2, a[1] - 1], [x + 2, a[1] - 1], [x + 2, a[1] + 4], [x - 2, a[1] + 4]])
    end = [x, a[1] + 3]            # inside the pour, on no track
    add_track(b, [list(r3), end], width_mm=0.25, net="A")
    half = [x, (r3[1] + a[1] + 4) / 2]   # below the pour
    add_track(b, [half, [x + 3.0, half[1]]], width_mm=0.25, net="A")
    forget(b)
    bd = load(b)
    up = next(t for t in bd.GetTracks() if abs(t.GetStart().x / 1e6 - x) < 1e-3 and abs(t.GetEnd().x / 1e6 - x) < 1e-3)
    before = _state(b)
    assert before[0] == 0, before
    real = G._drc_json
    G._drc_json = lambda path: {"violations": [{"type": "track_dangling", "items": [{"uuid": up.m_Uuid.AsString()}]}]}
    try:
        assert _trim_stubs(b) == 0
    finally:
        G._drc_json = real
    assert _state(b) == before


def test_trim_stubs_sees_a_joint_on_an_arc_track(work):
    """A track that ends on the middle of an arc track of its net is joined there, though the arc's
    middle is off the straight line between its ends: told it dangles, _trim_stubs leaves it. R3 is
    also wired to R1 another way, so the connectivity guard would not notice a wrong cut. Fails if
    the track is cut back to the spur."""
    import kicad_mcp.pcb.guided_route as G
    from kicad_mcp.pcb.pcb_vias_arcs import add_arc_track
    b = _two(work)
    place_footprint(b, R0805, "R3", "1k", 125, 135)
    assign_net(b, "A", ["R1.2", "R2.1", "R3.1"])
    a, c, r3 = _pad_xy(b, "R1.2"), _pad_xy(b, "R2.1"), _pad_xy(b, "R3.1")
    top = [r3[0], a[1] + 6.0]   # the arc's middle, 6 mm off the chord between the two pads
    add_arc_track(b, list(a), top, list(c), width_mm=0.25, net="A")
    add_track(b, [list(r3), top], width_mm=0.25, net="A")
    half = [r3[0], (r3[1] + top[1]) / 2]
    add_track(b, [half, [half[0] + 2.0, half[1]]], width_mm=0.25, net="A")
    add_track(b, [list(r3), [a[0], r3[1]], list(a)], width_mm=0.25, net="A")   # R3 also wired to R1 another way
    forget(b)
    bd = load(b)
    up = next(t for t in bd.GetTracks() if t.GetClass() == "PCB_TRACK" and t.GetLength() > 1e6
              and abs(t.GetStart().x / 1e6 - r3[0]) < 1e-3 and abs(t.GetEnd().x / 1e6 - r3[0]) < 1e-3)
    before = _state(b)
    real = G._drc_json
    G._drc_json = lambda path: {"violations": [{"type": "track_dangling", "items": [{"uuid": up.m_Uuid.AsString()}]}]}
    try:
        assert _trim_stubs(b) == 0
    finally:
        G._drc_json = real
    assert _state(b) == before


def test_repair_routing_leaves_the_outline_alone(work):
    """Catches: a rounded corner of the board taken for a track, because KiCad calls both an arc: the outline was no longer closed."""
    from kicad_mcp.pcb.board_shapes import set_board_shape
    from kicad_mcp.pcb.routing import add_track
    b = _two(work)
    set_board_shape(b, "rect", x_mm=100, y_mm=100, width_mm=60, height_mm=40, corner_radius_mm=8)
    drawn = lambda: sorted(d.m_Uuid.AsString() for d in load(b).GetDrawings())  # noqa: E731
    before = drawn()
    add_track(b, [[101.5, 104], [104, 101.5]], width_mm=0.3, net="A")          # across the rounded corner
    forget(b)
    repair_routing(b)
    forget(b)
    assert drawn() == before
