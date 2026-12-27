"""A routed track goes well into what it joins: an end that only brushes a via or a pad with its edge is carried on.

Why: the router stops at the first grid point whose track touches its net. On a flight controller the microcontroller's
supply pin hung on a via by an overlap of three thousandths of a millimetre, and a motion sensor's ground pin on the edge of a
track that went past it: joined for KiCad's DRC, open in the copper check and on a board etched a little thin.
"""
from __future__ import annotations

import pcbnew
import pytest

from kicad_mcp.pcb import board as B
from kicad_mcp.pcb import routing as R
from kicad_mcp.app import forget, load, pt, save
from kicad_mcp.pcb.track_ends import brushing, drop_islands, seat_ends, trim_tails


def _lay(board, items):
    """items: (net, start, end, width) tracks and (net, at) vias; returns the uuids in order."""
    b, out = load(board), []
    for net, *rest in items:
        if len(rest) == 1:
            i = pcbnew.PCB_VIA(b)
            i.SetPosition(pt(*rest[0])), i.SetWidth(600000), i.SetDrill(300000)
        else:
            i = pcbnew.PCB_TRACK(b)
            i.SetStart(pt(*rest[0])), i.SetEnd(pt(*rest[1])), i.SetWidth(int(rest[2] * 1e6)), i.SetLayer(pcbnew.F_Cu)
        i.SetNet(b.FindNet(net))
        b.Add(i)
        out.append(i.m_Uuid.AsString())
    save(b, board)
    forget(board)
    return out


@pytest.fixture
def two(board):
    """R1.2 at (120.825, 120), 0.8 mm wide and 0.95 high, and R2.1 at (129.175, 120)."""
    for ref, x in (("R1", 120), ("R2", 130)):
        B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", ref, "1k", x, 120)
    R.assign_net(board, "S", ["R1.2", "R2.1"])
    R.assign_net(board, "T", ["R1.1"])
    return board


def _well_in(board):
    """No track of S that reaches a pad or via does so with its edge alone."""
    return brushing(load(board)) == []


def test_an_end_beside_a_via_goes_on_to_its_middle(two):
    _lay(two, [("S", (125, 120)), ("S", (120.825, 120), (124.603, 120), 0.2), ("S", (125, 120), (129.175, 120), 0.2)])
    assert len(brushing(load(two))) == 1
    assert seat_ends(two, set()) == 1 and _well_in(two)
    new = [t for t in load(two).GetTracks() if t.GetStart() == pt(124.603, 120)]
    assert [t.GetEnd() for t in new] == [pt(125, 120)] and new[0].GetWidth() == 200000


def test_an_end_at_a_pads_edge_goes_into_the_pad(two):
    _lay(two, [("S", (121.31, 120), (129.175, 120), 0.2)])      # the pad ends at 121.225
    assert seat_ends(two, set()) == 1 and _well_in(two)


def test_a_pad_a_track_only_goes_past_gets_a_piece_of_its_own(two):
    _lay(two, [("S", (121.31, 118), (121.31, 122), 0.2), ("S", (121.31, 122), (129.175, 120), 0.2)])
    assert seat_ends(two, set()) == 1 and _well_in(two)


def test_what_joins_well_or_was_there_before_is_left_alone(two):
    good = [("S", (120.825, 120), (125, 120), 0.2), ("S", (125, 120), (129.175, 120), 0.2), ("S", (125, 120))]
    _lay(two, good)
    assert seat_ends(two, set()) == 0
    old = _lay(two, [("S", (121.31, 121), (125, 121), 0.2), ("S", (125, 121), (125, 120), 0.2), ("S", (127, 120.19), (127, 122), 0.2)])
    n = len(list(load(two).GetTracks()))
    assert seat_ends(two, {t.m_Uuid.AsString() for t in load(two).GetTracks()}) == 0
    assert len(list(load(two).GetTracks())) == n and old


def test_only_the_piece_that_breaks_a_rule_is_taken_back(two, monkeypatch):
    """Two ends to seat; the piece of one would come within 0.1 mm of net T. The other one stays. When the count is up
    and no piece is named, all go."""
    from kicad_mcp.pcb import track_ends as T
    _lay(two, [("S", (125, 120)), ("S", (121.31, 120), (124.603, 120), 0.2), ("T", (125.2, 122), (125.2, 120.5), 0.2),
               ("S", (125, 120), (129.175, 120), 0.2)])
    b = load(two)
    keep = {t.m_Uuid.AsString() for t in b.GetTracks()}
    real = T._errors
    seen = []

    def one_bad(p):
        n, named = real(p)
        new = [t for t in load(p).GetTracks() if t.m_Uuid.AsString() not in keep]
        seen.append(len(new))
        return (1, {new[0].m_Uuid.AsString()}) if len(new) == 2 else (0, set())
    monkeypatch.setattr(T, "_errors", one_bad)
    assert seat_ends(two, set()) == 1 and seen == [0, 2, 1]
    with open(two, "rb") as f:
        was = f.read()
    counts = iter(((0, set()), (1, set())))
    monkeypatch.setattr(T, "_errors", lambda p: next(counts))
    assert seat_ends(two, set()) == 0
    with open(two, "rb") as f:
        assert f.read() == was


def test_a_tail_past_the_last_thing_a_track_joins_is_cut_off(two):
    """The way was laid to somewhere it no longer goes: 5 mm of track past the branch to R2 hung in the air."""
    _lay(two, [("S", (120.825, 120), (120.825, 125), 0.2), ("S", (120.825, 125), (134, 125), 0.2),
               ("S", (129.175, 125), (129.175, 120), 0.2)])
    old = {t.m_Uuid.AsString() for t in load(two).GetTracks()}
    assert trim_tails(two, old) == 0                    # not when it was there before the run
    assert trim_tails(two, set()) == 1 and trim_tails(two, set()) == 0
    ends = sorted((round(p.x / 1e6, 2), round(p.y / 1e6, 2)) for t in load(two).GetTracks() for p in (t.GetStart(), t.GetEnd()))
    assert ends == [(120.83, 120.0), (120.83, 125.0), (120.83, 125.0), (129.18, 120.0), (129.18, 125.0), (129.18, 125.0)], ends


def test_a_piece_that_reaches_no_pad_goes_and_nobody_elses_does(two):
    """Taking copper up left a via with a bit of track either side in the middle of an old way: one open connection more for
    KiCad, and the router went on for rounds with 384 of 386 where all were in. The user's own piece stays, and so does a pour's via."""
    way = _lay(two, [("S", (120.825, 120), (129.175, 120), 0.2)])
    scrap = _lay(two, [("S", (124, 125)), ("S", (124, 125), (126, 125), 0.2), ("S", (126, 125), (126, 126), 0.2)])
    mine = _lay(two, [("S", (124, 130), (126, 130), 0.2), ("S", (126, 130), (126, 131), 0.2)])
    R.add_zone(two, "T", layer="B.Cu", fill=False)
    ties = _lay(two, [("T", (110, 110))])
    assert drop_islands(two, {mine[0]}) == 1
    left = {t.m_Uuid.AsString() for t in load(two).GetTracks()}
    assert left == {*way, *mine, *ties} and not left & set(scrap)
    assert drop_islands(two, {mine[0]}) == 0


def test_two_groups_that_hang_together_by_an_edge_are_joined_well(two):
    """A capacitor's pad had a track ending well in it, and the track to the load went past its corner: 0.12 mm of overlap was
    all that carried a supply on. Looked at pad by pad nothing was wrong."""
    _lay(two, [("S", (120.825, 120), (123, 118), 0.2),                              # well into R1.2, and on to nowhere
               ("S", (120.6, 119.45), (124, 119.45), 0.2), ("S", (124, 119.45), (129.175, 120), 0.2)])   # past the pad's top edge at 119.525
    b = load(two)
    (track, at, pad), = brushing(b)
    assert pad.GetNumber() == "2" and track.GetStart() == pt(120.6, 119.45)
    assert seat_ends(two, set()) == 1 and _well_in(two)


def test_tracks_side_by_side_that_only_overlap_get_a_piece_between(two):
    _lay(two, [("S", (120.825, 120), (125, 120), 0.2), ("S", (125.15, 120.02), (129.175, 120), 0.2)])
    assert len(brushing(load(two))) == 1
    assert seat_ends(two, set()) == 1 and _well_in(two)
