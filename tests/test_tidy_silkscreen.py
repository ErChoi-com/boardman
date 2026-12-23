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

MAX_HIDDEN_SHARE = 0.05     # of the visible references, at most this share may be hidden, also on the boards
                            # of _gen, packed 30-40 % tighter than the placer wants. No visible label may be
                            # nearer another part than its own (up to 10 % used to be allowed): one with no
                            # such spot is left out and named, and the test looks for a spot itself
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


def _own_spot_exists(b, fp, labels, step=0.1, offset=0.03):
    """Brute force on a finer grid than tidy's last scan and shifted against it (tidy's own gaps and
    outline, not its candidate list): is there any place within NEAR_RATIO
    label heights of the part where its reference (upright or turned) is on the board, clear of every
    pad, every other part and every shown label by tidy's own gaps, and nearer its own part than any
    other by tidy's margin? Returns the first such box, or None."""
    fps = list(b.GetFootprints())
    ol = M._outline(b)["bbox"]
    own = courtyard_bbox_mm(fp)[0]
    others = [courtyard_bbox_mm(f)[0] for f in fps if f is not fp]
    same = [courtyard_bbox_mm(f)[0] for f in fps if f is not fp and f.GetLayer() == fp.GetLayer()]
    their_pads = [_box(p) for f in fps if f is not fp for p in f.Pads()]
    my_pads = [_box(p) for p in fp.Pads()]
    t = fp.Reference()
    r0 = _box(t)
    w0, h0 = sorted((r0[2] - r0[0], r0[3] - r0[1]), reverse=True)
    reach = NEAR_RATIO * h0

    def grown(r, g):
        return (r[0] - g, r[1] - g, r[2] + g, r[3] + g)
    for w, h in ((w0, h0), (h0, w0)):
        x = own[0] - reach - w + offset
        while x <= own[2] + reach:
            y = own[1] - reach - h + offset
            while y <= own[3] + reach:
                r = (x, y, x + w, y + h)
                y += step
                if _gap(r, own) > reach:
                    continue
                e = M.SILK_EDGE_MM
                if r[0] < ol[0] + e or r[1] < ol[1] + e or r[2] > ol[2] - e or r[3] > ol[3] - e:
                    continue
                if any(_overlap(grown(r, M.SILK_OBSTACLE_GAP_MM), o) for o in others + their_pads):
                    continue
                if any(_overlap(grown(r, M.SILK_OWN_PAD_GAP_MM), o) for o in my_pads):
                    continue
                if any(_overlap(grown(r, M.SILK_LABEL_GAP_MM), o) for o in labels):
                    continue
                if any(_gap(r, o) < _gap(r, own) + M.SILK_OWN_MARGIN_MM - 1e-9 for o in same):
                    continue
                return r
            x += step
    return None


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
        # every label left out is named, and the part is still on the assembly drawing (fab layer)
        gone = sorted(fp.GetReference() for fp in b.GetFootprints() if not fp.Reference().IsVisible()
                      and not fp.IsExcludedFromBOM())
        assert gone == sorted(t["hidden"]), (gone, t["hidden"])
        shown = [_box(fp.Reference()) for fp in b.GetFootprints() if fp.Reference().IsVisible()]
        for ref in gone:
            assert M._fab_reference(b.FindFootprintByReference(ref)), f"{ref}: hidden and not on the fab layer"
            spot = _own_spot_exists(b, b.FindFootprintByReference(ref), shown)
            assert spot is None, f"{ref} was left out although its label fits at {[round(v, 2) for v in spot]}"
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
            if any(_gap(r, cb) < _gap(r, own) + M.SILK_OWN_MARGIN_MM - 1e-6 for who, cb in cys if who != ref):
                unclear.append(ref)
            for who, lb in labels:
                assert not _overlap(r, lb), f"{ref} label on {who}'s label"
            labels.append((ref, r))
        assert not unclear, f"labels nearer another part than their own: {unclear}"
        # `unclear`: recomputed here from the board. A shown label with another part almost as near
        # (within SILK_UNCLEAR_BARE_MM) that has no label of its own must be named with that part;
        # every entry names a shown label and a part that is hidden or whose own label is further off
        shown_box = {fp.GetReference(): _box(fp.Reference()) for fp in fps if fp.Reference().IsVisible()}
        cy = dict(cys)
        named = {(u["label"], u["could_be_read_as"]) for u in t["unclear"]}
        for ref, r in shown_box.items():
            for who, cb in cys:
                if who == ref:
                    continue
                if who not in shown_box and _gap(r, cb) - _gap(r, cy[ref]) < M.SILK_UNCLEAR_BARE_MM - 1e-6:
                    assert (ref, who) in named, f"{ref} could be read as unlabelled {who}: not in unclear"
                # ... and one whose own label lies further from it than this label does, within the wider reach
                if who in shown_box and _gap(r, cb) - _gap(r, cy[ref]) < M.SILK_UNCLEAR_MM - 1e-6 \
                        and _gap(shown_box[who], cb) > _gap(r, cb) + 1e-6:
                    assert (ref, who) in named, f"{ref} is nearer {who} than {who}'s own label: not in unclear"
        pad_of = {}
        for who, pb in pads:
            pad_of.setdefault(who, []).append(pb)
        for ref, r in shown_box.items():   # ... and one nearer another part's pads than its own part's
            mine = min((_gap(r, pb) for pb in pad_of.get(ref, [])), default=None)
            for who in pad_of:
                if who == ref or mine is None or (ref, who) in named:
                    continue
                theirs = min(_gap(r, pb) for pb in pad_of[who])
                if theirs < mine - M.SILK_UNCLEAR_PAD_MM - 1e-6 and theirs < M.SILK_UNCLEAR_PAD_REACH_MM - 1e-6:
                    raise AssertionError(f"{ref} is nearer {who}'s pads ({theirs:.2f}) than its own ({mine:.2f}): not in unclear")
        for u in t["unclear"]:
            r, a_, b_ = shown_box[u["label"]], u["label"], u["could_be_read_as"]
            assert u["own_mm"] == round(_gap(r, cy[a_]), 2) and u["other_mm"] == round(_gap(r, cy[b_]), 2), u
            if "no label" in u["why"]:
                assert b_ not in shown_box, u
            elif "further" in u["why"]:
                assert b_ in shown_box and _gap(shown_box[b_], cy[b_]) > _gap(r, cy[b_]), u
            else:
                assert "pads" in u["why"] and u["other_pad_mm"] < u["own_pad_mm"] - M.SILK_UNCLEAR_PAD_MM + 0.01, u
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
    b = load(pcb)
    vis = [fp.GetReference() for fp in b.GetFootprints() if fp.Reference().IsVisible()]
    # labels that now print on top of each other are exactly the pairs named in printed_over, and
    # each has a label that was left in place
    boxes = {fp.GetReference(): _box(fp.Reference()) for fp in b.GetFootprints()}
    over = sorted(sorted([p, q]) for p in boxes for q in boxes if p < q and _overlap(boxes[p], boxes[q]))
    forget()
    assert len(vis) == len(case["parts"]), vis
    assert over == sorted(sorted(p) for p in t["printed_over"]), (over, t["printed_over"])
    assert all(set(p) & set(t["left_in_place"]) for p in t["printed_over"]), t
    # with no spot allowed at all every label stays where the placer's footprints put it: whatever
    # then overlaps is reported, none silently
    old = M.TIDY_SCAN_REACH, M.TIDY_FAR_STEPS, M.TIDY_NEAR_STEPS
    M.TIDY_SCAN_REACH, M.TIDY_FAR_STEPS, M.TIDY_NEAR_STEPS = -1, 0, 0
    try:
        t = M.tidy_silkscreen(pcb, hide_if_no_room=False)
    finally:
        M.TIDY_SCAN_REACH, M.TIDY_FAR_STEPS, M.TIDY_NEAR_STEPS = old
    forget()
    b = load(pcb)
    boxes = {fp.GetReference(): _box(fp.Reference()) for fp in b.GetFootprints()}
    over = sorted(sorted([p, q]) for p in boxes for q in boxes if p < q and _overlap(boxes[p], boxes[q]))
    forget()
    assert sorted(t["left_in_place"] + t["moved"]) == sorted(boxes) and t["hidden"] == [], t
    assert len(t["left_in_place"]) > len(boxes) // 2, t   # (a few big parts take their label on the body)
    assert over == sorted(sorted(p) for p in t["printed_over"]), (over, t["printed_over"])


def test_with_room_no_more_than_a_twentieth_of_the_labels_are_left_out(work):
    """On a board with the room the placer wants, the 5 % bound on hidden labels still holds, and
    none is beside a wrong part. Catches: the own-part rule hiding labels wholesale."""
    for seed in range(3):
        case = gen_board(random.Random(seed))
        pcb = build(work, case, f"roomy{seed}")
        _place(pcb, seed=0)
        forget()
        before = sum(1 for fp in load(pcb).GetFootprints() if fp.Reference().IsVisible())
        forget()
        t = M.tidy_silkscreen(pcb)
        forget()
        assert len(t["hidden"]) <= MAX_HIDDEN_SHARE * before, (seed, t["hidden"], before)


def test_a_part_with_no_fab_reference_gets_one_when_its_label_is_left_out(work):
    """A hidden label's part must still be found on the assembly drawing. Catches: a footprint with
    no fab-layer reference (a hand-made one) vanishing from both silkscreen and drawing."""
    case = gen_board(random.Random(3), size=(90, 70))
    pcb = build(work, case, "nofab")
    _place(pcb, seed=0)
    forget()
    b = load(pcb)
    fp = sorted(b.GetFootprints(), key=lambda f: f.GetReference())[0]
    ref = fp.GetReference()
    for g in list(fp.GraphicalItems()):   # strip its fab reference, then box its label in: no free spot
        if g.GetClass() == "PCB_TEXT" and g.GetLayer() in (pcbnew.F_Fab, pcbnew.B_Fab):
            fp.Remove(g)
    assert not M._fab_reference(fp)
    b.Save(pcb)
    forget()
    old = M.TIDY_SCAN_REACH, M.TIDY_FAR_STEPS, M.TIDY_NEAR_STEPS
    M.TIDY_SCAN_REACH, M.TIDY_FAR_STEPS, M.TIDY_NEAR_STEPS = -1, 0, 0   # no spot at all: every label is left out
    try:
        t = M.tidy_silkscreen(pcb)
    finally:
        M.TIDY_SCAN_REACH, M.TIDY_FAR_STEPS, M.TIDY_NEAR_STEPS = old
    forget()
    assert ref in t["hidden"] and ref in t["fab_reference_added"], t
    b = load(pcb)
    assert all(M._fab_reference(f) for f in b.GetFootprints() if not f.Reference().IsVisible())
    forget()


def test_the_labels_a_person_needs_most_are_placed_first():
    """Connectors, ICs, polarised parts, test points, switches and crystals before everything else,
    plain resistors, capacitors, inductors and beads last. Catches: a connector's label lost to a
    resistor's on a crowded board."""
    first = [M.label_priority(r) for r in ("J1", "P2", "U3", "IC1", "D4", "LED1", "Q2", "TP9", "SW1", "Y1")]
    last = [M.label_priority(r) for r in ("R1", "C22", "L3", "FB1")]
    assert set(first) == {0} and set(last) == {2}, (first, last)
    assert M.label_priority("H1") == 1 and M.label_priority("C4", "CP_Radial_D10.0mm_P5.00mm") == 0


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
