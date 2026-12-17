"""After tidy_silkscreen every reference that can be shown is shown: on a placed board with room to
spare, almost no label is hidden, and each visible label sits next to its own part, clear of every
pad, every other part's courtyard, every other label and the board edge (KiCad's DRC agrees).

A board agent found tidy hiding 28 of 68 references (U1, U2, J1 among them) on a board with 58 %
free area: assembly and debugging need those labels, and a hidden one is silently lost.
"""
from __future__ import annotations

import math
import random

import pcbnew
from quality import properties as P
from test_layout_rules import _place, build, gen_board

from kicad_mcp import layout as M
from kicad_mcp.app import forget, load
from kicad_mcp.cli_tools import run_drc
from kicad_mcp.courtyard import courtyard_bbox_mm

MAX_HIDDEN_SHARE = 0.05     # of the visible references, at most this share may be hidden
MAX_UNCLEAR_SHARE = 0.1     # ... or sit nearer another part's courtyard than their own (these boards are packed
                            # 30-40 % tighter than the placer wants, so a few labels have no spot of their own)
NEAR_RATIO = 2.5            # a label's box to its own courtyard: at most this x the label height
SILK_DRC = {"silk_overlap", "silk_over_copper", "silk_edge_clearance"}


def _box(item):
    b = item.GetBoundingBox()
    return (b.GetLeft() / 1e6, b.GetTop() / 1e6, b.GetRight() / 1e6, b.GetBottom() / 1e6)


def _gap(a, b):
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _gen(rng):
    """A busy board: the layout generator's parts on a board 30-40 % smaller than it uses."""
    return gen_board(rng, size=(round(rng.uniform(62, 72), 1), round(rng.uniform(48, 56), 1)))


def test_tidy_shows_labels_clear_and_close(work):
    """Catches: hiding a label while a free spot exists beside its part (only four candidate
    spots tried), a label put on a pad / another part / the edge, a label drifting away from its
    part, labels on top of each other."""
    n = [0]

    def f(case):
        n[0] += 1
        pcb = build(work, case, f"tidy{n[0]}")
        res = _place(pcb, seed=0)
        assert not res["unplaced"], res["unplaced"]
        before = sum(1 for fp in load(pcb).GetFootprints() if fp.Reference().IsVisible())
        forget()
        t = M.tidy_silkscreen(pcb)
        forget()
        return pcb, before, t

    def holds(case, out):
        pcb, before, t = out
        assert len(t["hidden"]) <= MAX_HIDDEN_SHARE * before, \
            f"hid {len(t['hidden'])}/{before}: {t['hidden']}"
        b = load(pcb)
        fps = list(b.GetFootprints())
        ol = M._outline(b)["bbox"]
        pads = [(fp.GetReference(), _box(p)) for fp in fps for p in fp.Pads()]
        cys = [(fp.GetReference(), courtyard_bbox_mm(fp)[0]) for fp in fps]
        labels, unclear = [], []
        for fp in fps:
            t_ = fp.Reference()
            if not t_.IsVisible():
                continue
            r, ref = _box(t_), fp.GetReference()
            h = min(r[2] - r[0], r[3] - r[1])
            assert ol[0] <= r[0] and ol[1] <= r[1] and r[2] <= ol[2] and r[3] <= ol[3], f"{ref} label off the board"
            for who, pb in pads:
                assert not _overlap(r, pb), f"{ref} label on pad of {who}"
            for who, cb in cys:
                if who != ref:
                    assert not _overlap(r, cb), f"{ref} label on {who}'s courtyard"
            own = dict(cys)[ref]
            assert _gap(r, own) <= NEAR_RATIO * h, f"{ref} label {_gap(r, own):.2f} mm from its part"
            if any(_gap(r, cb) < _gap(r, own) for who, cb in cys if who != ref):
                unclear.append(ref)
            for who, lb in labels:
                assert not _overlap(r, lb), f"{ref} label on {who}'s label"
            labels.append((ref, r))
        assert len(unclear) <= MAX_UNCLEAR_SHARE * before, f"labels nearer another part than their own: {unclear}"
        forget()
        drc = run_drc(pcb, max_items=500)
        bad = [v for v in drc["details"] if v.get("type") in SILK_DRC
               and any("Reference" in (i or "") for i in v.get("items", []))]
        assert not bad, f"DRC silk on references: {bad[:3]}"

    P.postcondition(f, _gen, holds, seeds=range(4))


def test_hide_if_no_room_false_hides_nothing(work):
    """With hide_if_no_room=False every reference stays visible, even where no free spot exists.
    Catches: the flag ignored (labels silently hidden against the caller's wish)."""
    case = gen_board(random.Random(3), size=(90, 70))
    pcb = build(work, case, "boxed")
    _place(pcb, seed=0)
    forget()
    t = M.tidy_silkscreen(pcb, hide_if_no_room=False)
    assert t["hidden"] == [], t
    forget()
    vis = [fp.GetReference() for fp in load(pcb).GetFootprints() if fp.Reference().IsVisible()]
    forget()
    assert len(vis) == len(case["parts"]), vis


def test_a_label_hidden_for_want_of_room_comes_back_once_there_is_room(work):
    """Catches: a hidden label skipped by every later tidy, so a part that got room after a move
    stays unlabelled for good (the gamepad's C9 went to the fab with no label)."""
    case = gen_board(random.Random(3), size=(90, 70))
    pcb = build(work, case, "back")
    _place(pcb, seed=0)
    forget()
    b = load(pcb)
    ref = sorted(fp.GetReference() for fp in b.GetFootprints())[0]
    b.FindFootprintByReference(ref).Reference().SetVisible(False)
    b.Save(pcb)
    forget()
    t = M.tidy_silkscreen(pcb)
    forget()
    assert ref in t["shown_again"] and ref not in t["hidden"], t
    assert load(pcb).FindFootprintByReference(ref).Reference().IsVisible()
    forget()
