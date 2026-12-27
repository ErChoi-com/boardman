"""Every board term counts the mistake it names: on a clean little board each term is 0, and after one
mistake is put in (a decap moved away, a crystal moved off, a connector pulled in from the edge, two parts
overlapping, a part off the board, a track across another net, too thin, too close, over a reference, round
a sharp corner, by a mounting hole, a diff pair of unequal lengths, a fast track with no ground under it, a
short) exactly that term goes up. explore_layouts then routes candidates of that board, never writes one
that breaks a hard limit or doesn't beat the board, and writes the best one after a checkpoint.

Why: a scorer term that never fires makes the search ignore a rule while reporting it as checked; one that
fires on clean boards pushes every candidate the wrong way. Each mistake here is planted by hand at a known
place, so the expected count is known without trusting the measurer.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py). KiCad
calls are slow, so few seeds; positions are drawn from rng within ranges that keep the case unambiguous.
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp.explore import explore_core as E
from kicad_mcp.explore import explore_pcb as X
from kicad_mcp.app import find_pad, forget, get_or_create_net, load, load_footprint, pt, save
from kicad_mcp.pcb.board import set_board_outline
from kicad_mcp.design.project import create_project

X0, Y0, W, H = 100.0, 100.0, 40.0, 30.0
PARTS = [  # ref, footprint, x, y
    ("U1", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", 120.0, 112.0),
    ("C1", "Capacitor_SMD:C_0603_1608Metric", 124.5, 108.0),
    ("Y1", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", 113.0, 112.0),
    ("J1", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", 101.8, 120.0),
    ("H1", "MountingHole:MountingHole_3.2mm_M3", 135.0, 125.0),
]
NETS = {"+3V3": ["U1.8", "C1.1", "J1.3"], "GND": ["U1.4", "C1.2", "J1.2", "Y1.2", "Y1.4"],
        "XI": ["U1.2", "Y1.1"], "XO": ["U1.3", "Y1.3"], "SIG": ["U1.1", "J1.1"], "USB_D+": ["U1.6"],
        "USB_D-": ["U1.7"]}


def _board(work: Path, tag: str = "b") -> str:
    pcb = create_project(str(work / tag), "t")["board"]
    set_board_outline(pcb, X0, Y0, W, H)
    b = load(pcb)
    for ref, lib, x, y in PARTS:
        fp = load_footprint(lib, Path(pcb).parent)
        fp.SetReference(ref)
        b.Add(fp)
        fp.SetPosition(pt(x, y))
    for net, pads in NETS.items():
        n = get_or_create_net(b, net)
        for p in pads:
            find_pad(b, p).SetNet(n)
    save(b, pcb)
    forget()
    return pcb


def _edit(pcb: str, fn) -> str:
    b = pcbnew.LoadBoard(pcb)
    fn(b)
    b.Save(pcb)
    forget()
    return pcb


def _track(b, net, layer, pts, w=0.25):
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pt(x1, y1))
        t.SetEnd(pt(x2, y2))
        t.SetWidth(pcbnew.FromMM(w))
        t.SetLayer(layer)
        t.SetNet(get_or_create_net(b, net))
        b.Add(t)


def _via(b, net, x, y, d=0.6, drill=0.3):
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(pt(x, y))
    v.SetWidth(pcbnew.FromMM(d))
    v.SetDrill(pcbnew.FromMM(drill))
    v.SetNet(get_or_create_net(b, net))
    b.Add(v)


def _move(ref, x, y):
    return lambda b: b.FindFootprintByReference(ref).SetPosition(pt(x, y))


def _counts(pcb, cons=None, routed=True):
    return X.measure(pcb, cons or E.load(pcb, "pcb"), routed=routed)


# ----------------------------------------------------------------------------- placement terms
def test_clean_board_is_clean(work):
    """Mistake caught: a term that fires on a board with nothing wrong (every candidate then pays for it)."""
    c = _counts(_board(work), routed=False)
    for t in ("decap_distance", "crystal", "connector_edge", "part_spacing", "courtyard_overlap", "off_board",
              "zone_separation", "hot_spacing"):
        assert c[t] == 0, (t, c[t])


PLACE_FAULTS = {
    # term: (how to break the clean board, rng) ; each moves one part to a place that breaks only that rule
    "decap_distance": lambda rng: _move("C1", 104.0 + rng.uniform(0, 4), 104.0),
    "crystal": lambda rng: _move("Y1", 133.0, 104.0 + rng.uniform(0, 3)),
    "connector_edge": lambda rng: _move("J1", 106.0 + rng.uniform(0, 2), 103.0),
    "courtyard_overlap": lambda rng: _move("C1", 120.5 + rng.uniform(-0.3, 0.3), 112.0),
    "off_board": lambda rng: _move("C1", 150.0 + rng.uniform(0, 5), 112.0),
}


def test_each_placement_term_catches_its_mistake(work):
    """Mistake caught: a placement term blind to its own rule (a decap 15 mm from its chip, a crystal on the
    far side, a connector in the middle, two parts on top of each other, a part off the board)."""
    pcb = _board(work)

    def gen(rng):
        return {"term": rng.choice(sorted(PLACE_FAULTS)), "seed": rng.randint(0, 10 ** 6), "i": rng.random()}

    def check(c):
        got = _counts(c["pcb"], routed=False)[c["term"]]
        assert got == 0, f"{c['term']} = {got}"

    def break_it(c):
        import random
        d = work / f"f{c['i']}"
        d.mkdir()
        src = d / "t.kicad_pcb"
        shutil.copy2(c["pcb"], src)
        _edit(str(src), PLACE_FAULTS[c["term"]](random.Random(c["seed"])))
        return {**c, "pcb": str(src)}

    P.catches(check, lambda rng: {**gen(rng), "pcb": pcb}, break_it=break_it, seeds=range(10))


RATSNEST = {"ratsnest_mm", "airwire_crossings"}   # moving any part moves its airwires
MOVES_C1 = {"decap_distance"}                     # moving the decap also moves it from its chip


def test_each_placement_mistake_moves_only_its_own_term(work):
    """Mistake caught: one misplaced part charged under a term it doesn't break (a connector pulled in also
    counted as overlapping, a part off the board also counted as overlapping), so the search would trade
    the wrong rules against each other."""
    import random
    base = _board(work)
    clean = _counts(base, routed=False)
    for term, fault in sorted(PLACE_FAULTS.items()):
        d = work / f"m{term}"
        d.mkdir()
        src = str(d / "t.kicad_pcb")
        shutil.copy2(base, src)
        _edit(src, fault(random.Random(7)))
        got = _counts(src, routed=False)
        assert got[term] > clean[term], (term, got[term])
        extra = RATSNEST | (MOVES_C1 if term in ("courtyard_overlap", "off_board") else set())
        moved = {k for k in got if got[k] != clean[k]} - {term} - extra
        assert not moved, (term, {k: (clean[k], got[k]) for k in moved})


def test_unrouted_and_overloaded_copper_are_hard_limits(work):
    """Mistake caught: an unfinished route or a track too thin for its current only costing points, so a
    candidate with them can still win."""
    cons = E.load(_board(work), "pcb")
    for t in ("drc_errors", "fab_minimums", "keepout_copper", "courtyard_overlap", "off_board", "unrouted",
              "copper_overload"):
        assert t in cons["hard"], t
    s = E.score({"unrouted": 1}, cons)
    assert s["rejected"] and s["hard_failures"] == ["unrouted"], s


def test_groups_from_sheet_names_reach_the_placer(work):
    """Mistake caught: switching / analog groups not read from the parts' sheet names when the
    constraints name none, a board with only one kind of sheet grouped anyway, or the groups never given
    to auto_place (so it places a buck converter next to the ADC)."""
    pcb = _board(work)

    def sheets(names):
        def fn(b):
            for ref, sheet in names.items():
                b.FindFootprintByReference(ref).SetSheetname(sheet)
        return fn
    _edit(pcb, sheets({"U1": "Power Supply", "C1": "buck", "Y1": "Analog", "J1": "ADC input"}))
    cons = E.load(pcb, "pcb", {"params": {"group_gap_mm": 40.0}})
    assert X._groups(X.Board(pcb), cons["params"]) == {"switching": ["C1", "U1"], "analog": ["J1", "Y1"]}
    assert _counts(pcb, cons, routed=False)["zone_separation"] > 0
    pc, _ = X._placer_inputs(Path(pcb), cons["params"])
    assert pc["together"] == [["J1", "Y1"], ["C1", "U1"]], pc
    B_ = X.Board(pcb)

    def half(r):
        x0, y0, x1, y1 = B_.courtyard(r)
        return math.hypot(x1 - x0, y1 - y0) / 2
    # each part held clear of the other group's biggest part (J1, U1), the gap plus both half-diagonals
    assert [(a["refs"], a["min_mm"]) for a in pc["apart"]] == [
        (list(k), round(40.0 + half(k[0]) + half(k[1]), 3)) for k in (("C1", "J1"), ("J1", "U1"), ("U1", "Y1"))], pc
    ko = E.load(pcb, "pcb", {"params": {"keepouts": [[104, 102, 110, 106]]}})
    assert X._placer_inputs(Path(pcb), ko["params"])[0]["keepouts"] == [[104.0, 102.0, 110.0, 106.0]]
    _edit(pcb, sheets({"Y1": "mcu", "J1": "mcu"}))   # only switching left: nothing to keep apart
    assert X._groups(X.Board(pcb), cons["params"]) == {}
    assert not {"together", "apart"} & set(X._placer_inputs(Path(pcb), cons["params"])[0])


def test_overlap_counts_even_when_the_project_ignores_it(work):
    """Mistake caught: courtyard_overlap read from KiCad's DRC, so a project that rates the rule as ignore
    (or excludes the marker) lets parts on top of each other through a fixed hard limit."""
    pcb = _board(work)
    _edit(pcb, PLACE_FAULTS["courtyard_overlap"](__import__("random").Random(0)))
    pro = Path(pcb).with_suffix(".kicad_pro")
    d = json.loads(pro.read_text(encoding="utf-8"))
    d.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rule_severities", {})[
        "courtyards_overlap"] = "ignore"
    pro.write_text(json.dumps(d), encoding="utf-8")
    forget()
    bd = X.Board(pcb)
    assert not [v for v in bd.drc.get("violations", []) if v.get("type") == "courtyards_overlap"]
    assert _counts(pcb, routed=False)["courtyard_overlap"] == 1


def test_part_spacing_counts_close_pairs_not_touching_or_far(work):
    """Mistake caught: part_spacing counting overlapping parts again (they are courtyard_overlap's), or
    missing a pair just under params.part_gap_mm, or counting one above it."""
    pcb = _board(work)
    bd = X.Board(pcb)
    u, c1 = bd.courtyard("U1"), bd.courtyard("C1")
    off = bd.by_ref["C1"].GetPosition().x / 1e6 - (c1[0] + c1[2]) / 2   # courtyard centre to position
    _edit(pcb, _move("C1", u[2] + 0.1 + (c1[2] - c1[0]) / 2 + off, 112.0))   # 0.1 mm right of U1
    c = _counts(pcb, routed=False)
    assert c["part_spacing"] == 1 and c["courtyard_overlap"] == 0, c
    small = E.load(pcb, "pcb", {"params": {"part_gap_mm": 0.05}})
    assert _counts(pcb, small, routed=False)["part_spacing"] == 0


def test_groups_and_heat_sources_follow_params(work):
    """Mistake caught: params.groups / params.hot ignored, or measured backwards (closer = better)."""
    pcb = _board(work)
    far = E.load(pcb, "pcb", {"params": {"groups": {"a": ["U1"], "b": ["J1"]}, "group_gap_mm": 2.0,
                                         "hot": ["U1", "Y1"], "hot_gap_mm": 2.0}})
    near = E.load(pcb, "pcb", {"params": {"groups": {"a": ["U1"], "b": ["J1"]}, "group_gap_mm": 40.0,
                                          "hot": ["U1", "Y1"], "hot_gap_mm": 40.0}})
    cf, cn = _counts(pcb, far, routed=False), _counts(pcb, near, routed=False)
    assert cf["zone_separation"] == 0 and cf["hot_spacing"] == 0, cf
    assert cn["zone_separation"] > 0 and abs(cn["hot_spacing"] - (40.0 - 7.0)) < 0.01, cn
    bd = X.Board(pcb)
    for gap in (3.0, 12.0):        # every pair of parts in different groups, one by one, against the measure
        mid = E.load(pcb, "pcb", {"params": {"groups": {"a": ["U1", "C*"], "b": ["J1", "Y1", "U*"]},
                                             "group_gap_mm": gap}})
        member = X._members(bd, mid["params"])
        assert member["U1"] == "a", member      # matched by both: the first group by name
        refs = sorted(member)
        want = sum(max(0.0, gap - X._box_gap(bd.courtyard(p), bd.courtyard(q)))
                   for i, p in enumerate(refs) for q in refs[i + 1:] if member[p] != member[q])
        assert abs(_counts(pcb, mid, routed=False)["zone_separation"] - round(want, 2)) < 0.011, (gap, want)
        pc = X._placer_inputs(Path(pcb), mid["params"])[0]
        assert not any("U1" in g for g in pc["together"] if "J1" in g), pc["together"]
        assert all(member[a] != member[b] for a, b in (d["refs"] for d in pc["apart"])), pc["apart"]


def test_ratsnest_proxies_grow_when_parts_spread(work):
    """Mistake caught: the routability proxies not moving with the placement (they would rank every
    placement the same), or a crossing counted between lines of one net."""
    pcb = _board(work)
    a = _counts(pcb, routed=False)
    _edit(pcb, _move("Y1", 136.0, 104.0))   # the crystal 23 mm further from its chip: two nets longer
    b = _counts(pcb, routed=False)
    assert b["ratsnest_mm"] > a["ratsnest_mm"] + 30, (a["ratsnest_mm"], b["ratsnest_mm"])


def _airwire_oracle(B) -> int:
    """Crossings of the airwires counted the slow way: Kruskal per signal net (ground left to its pour),
    every pair of lines of two different nets tested for a proper crossing."""
    lines = []
    for net, pts in B.pads_by_net().items():
        if len(pts) < 2 or X.is_ground(net):
            continue
        xy = [(p[1], p[2]) for p in pts]
        root = list(range(len(xy)))

        def top(i):
            while root[i] != i:
                i = root[i]
            return i
        for d, i, j in sorted((math.dist(xy[i], xy[j]), i, j) for i in range(len(xy)) for j in range(i + 1, len(xy))):
            if top(i) != top(j):
                root[top(i)] = top(j)
                lines.append((net, xy[i], xy[j]))

    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def cross(p, q):
        return side(p[0], p[1], q[0]) * side(p[0], p[1], q[1]) < 0 and side(q[0], q[1], p[0]) * side(q[0], q[1], p[1]) < 0
    return sum(1 for i, (na, *a) in enumerate(lines) for nb, *b in lines[i + 1:] if na != nb and cross(a, b))


def test_airwire_crossings_match_a_slow_count(work):
    """Mistake caught: crossings missed when two airwires lie in different grid cells, counted twice, or
    counted between airwires of one net. Placements are drawn at random; the slow count is the reference."""
    pcb = _board(work)

    def gen(rng):
        return {"moves": [(ref, round(102 + rng.uniform(0, 34), 1), round(102 + rng.uniform(0, 24), 1))
                          for ref in ("U1", "Y1", "C1", "J1")], "i": rng.random()}

    def f(c):
        d = work / f"a{c['i']}"
        d.mkdir()
        src = str(d / "t.kicad_pcb")
        shutil.copy2(pcb, src)
        _edit(src, lambda b: [_move(*m)(b) for m in c["moves"]])
        return _counts(src, routed=False)["airwire_crossings"], _airwire_oracle(X.Board(src))

    seen = []
    P.postcondition(f, gen, lambda c, out: seen.append(out[1]) or out[0] == out[1], seeds=range(8))
    assert _airwire_oracle(X.Board(pcb)) == 3 and max(seen) > 0, seen   # the reference itself sees crossings


# ----------------------------------------------------------------------------- copper terms
F, B = pcbnew.F_Cu, pcbnew.B_Cu


def _copper_fault(rng):
    """One planted copper mistake in open board space (y 102-106 is clear of every part), with the count
    it must add to its term."""
    x = 104.0 + rng.uniform(0, 6)
    kind = rng.choice(["crossing", "tight", "thin", "gap", "via_drill", "acute", "right", "keepout", "text",
                       "via_count"])
    return {"kind": kind, "x": round(x, 2)}


PLANT = {
    "crossing": ("crossings", lambda b, x: (_track(b, "SIG", F, [(x, 102), (x, 106)]),
                                            _track(b, "AUX", B, [(x - 2, 104), (x + 2, 104)]))),
    "tight": ("tight_spacing", lambda b, x: (_track(b, "SIG", F, [(x, 103), (x + 4, 103)]),
                                             _track(b, "AUX", F, [(x, 103.45), (x + 4, 103.45)]))),
    "thin": ("fab_minimums", lambda b, x: _track(b, "SIG", F, [(x, 103), (x + 4, 103)], w=0.1)),
    "gap": ("fab_minimums", lambda b, x: (_track(b, "SIG", F, [(x, 103), (x + 4, 103)]),
                                          _track(b, "AUX", F, [(x, 103.33), (x + 4, 103.33)]))),
    "via_drill": ("fab_minimums", lambda b, x: _via(b, "SIG", x, 104, d=0.45, drill=0.2)),
    "acute": ("acute_angles", lambda b, x: _track(b, "SIG", F, [(x, 102), (x + 4, 104), (x, 106)])),
    "right": ("right_angles", lambda b, x: _track(b, "SIG", F, [(x, 102), (x + 4, 102), (x + 4, 106)])),
    "keepout": ("keepout_copper", lambda b, x: _track(b, "SIG", F, [(133.0, 125.0), (137.0, 125.0)])),
    "text": ("copper_over_text", None),
    "via_count": ("vias", lambda b, x: _via(b, "SIG", x, 104)),
}


def test_each_copper_term_catches_its_mistake(work):
    """Mistake caught: a copper term blind to its rule: tracks of two nets crossing on two layers, legal but
    tight spacing, a track under JLCPCB's 0.127 mm, a gap under it, a 0.2 mm via drill, an acute or a right
    corner, a track through a mounting hole's keep-out, a track under a reference, a via."""
    base = _board(work)
    clean = _counts(base)

    def gen(rng):
        c = _copper_fault(rng)
        c["i"] = rng.random()
        return c

    def check(c):
        got = _counts(c["pcb"])
        term = PLANT[c["kind"]][0]
        assert got[term] == clean[term], f"{term}: {got[term]} vs clean {clean[term]}"

    def break_it(c):
        d = work / f"c{c['i']}"
        d.mkdir()
        src = d / "t.kicad_pcb"
        shutil.copy2(base, src)
        term, fn = PLANT[c["kind"]]
        if fn is None:  # under U1's reference text, on its side
            tb = X._bb(pcbnew.LoadBoard(str(src)).FindFootprintByReference("U1").Reference())
            ym = (tb[1] + tb[3]) / 2
            fn = lambda b, x: _track(b, "SIG", F, [(tb[0] - 1, ym), (tb[2] + 1, ym)])  # noqa: E731
        _edit(str(src), lambda b: fn(b, c["x"]))
        return {**c, "pcb": str(src)}

    P.catches(check, lambda rng: {**gen(rng), "pcb": base}, break_it=break_it, seeds=range(14))


# what else a planted copper mistake may move: its own length, via and dangling ends, and KiCad's DRC
SIDE_EFFECTS = {"length", "vias", "unrouted", "drc_errors"}
EXTRA = {"keepout": {"fab_minimums"}}   # the keep-out track also runs over the hole itself


def test_each_copper_mistake_moves_only_its_own_term_by_one(work):
    """Mistake caught: a planted mistake counted twice, or leaking into a term it doesn't break (every
    candidate with that mistake would then pay twice)."""
    base = _board(work)
    clean = _counts(base)
    for kind, (term, fn) in sorted(PLANT.items()):
        d = work / f"x{kind}"
        d.mkdir()
        src = str(d / "t.kicad_pcb")
        shutil.copy2(base, src)
        if fn is None:
            tb = X._bb(pcbnew.LoadBoard(src).FindFootprintByReference("U1").Reference())
            fn = lambda b, x, tb=tb: _track(b, "SIG", F, [(tb[0] - 1, (tb[1] + tb[3]) / 2),  # noqa: E731
                                                          (tb[2] + 1, (tb[1] + tb[3]) / 2)])
        _edit(src, lambda b: fn(b, 106.0))
        got = _counts(src)
        assert got[term] == clean[term] + 1, (kind, term, got[term])
        moved = {k for k in got if got[k] != clean[k]} - {term} - SIDE_EFFECTS - EXTRA.get(kind, set())
        assert not moved, (kind, {k: (clean[k], got[k]) for k in moved})


HOLE = (135.0, 125.0, 1.6)    # H1's hole: centre, radius
COPPER_CASES = {
    # name: ({term: what it adds}, how to plant it[, constraints]); every case is checked on fab_minimums,
    # tight_spacing and keepout_copper. The grid case straddles a 5 mm cell edge at y=105
    "close across a grid edge": ({"tight_spacing": 1}, lambda b, j: (
        _track(b, "SIG", F, [(104, 104.75), (108, 104.75)]), _track(b, "AUX", F, [(104, 105.2), (108, 105.2)]))),
    "via close to a track, same layer": ({"fab_minimums": 1}, lambda b, j: (
        _track(b, "SIG", F, [(104, 104), (108, 104)]), _via(b, "AUX", 106, 104.55))),
    "via close to a track, back layer": ({"fab_minimums": 1}, lambda b, j: (
        _track(b, "SIG", B, [(104, 104), (108, 104)]), _via(b, "AUX", 106, 104.55))),
    "track closer to a pad than the fab gap": ({"fab_minimums": 1}, lambda b, j: _track(
        b, "AUX", F, [(j[0] + 0.85 + 0.125 + 0.08, j[1] - 0.5), (j[0] + 0.85 + 0.125 + 0.08, j[1] + 0.5)])),
    "via closer to a pad than the fab gap": ({"fab_minimums": 1}, lambda b, j: _via(
        b, "AUX", j[0] + 0.85 + 0.3 + 0.08, j[1])),
    # J1.4 is round: a diagonal track 0.32 mm from its rim lies inside its bounding box's corner
    "track past a round pad's corner": ({}, lambda b, j: _track(b, "AUX", F, [
        (j[0] + (0.85 + 0.32 + 0.125) * math.sqrt(2) - 1.5, j[1] + 1.5),
        (j[0] + (0.85 + 0.32 + 0.125) * math.sqrt(2) + 1.5, j[1] - 1.5)])),
    "track at the preferred gap from a pad": ({}, lambda b, j: _track(
        b, "AUX", F, [(j[0] + 0.85 + 0.125 + 0.3, j[1] - 0.5), (j[0] + 0.85 + 0.125 + 0.3, j[1] + 0.5)])),
    # a preferred gap set below the fab's: a pad 0.1 mm off is still under the fab's 0.127
    "pad under the fab gap when preferred is smaller": ({"fab_minimums": 1}, lambda b, j: _track(
        b, "AUX", F, [(j[0] + 0.85 + 0.125 + 0.1, j[1] - 0.5), (j[0] + 0.85 + 0.125 + 0.1, j[1] + 0.5)]),
        {"params": {"preferred_gap_mm": 0.05}}),
    # the hole is round: a via 0.4 mm off its rim counts, one 0.9 mm off it along the diagonal (inside the
    # pad's bounding box grown by the keep-out) doesn't
    "via by a hole's rim": ({"keepout_copper": 1}, lambda b, j: _via(b, "SIG", HOLE[0] + HOLE[2] + 0.3 + 0.4, HOLE[1])),
    "via off a hole's corner": ({}, lambda b, j: _via(b, "SIG", HOLE[0] + (HOLE[2] + 0.3 + 0.9) / math.sqrt(2),
                                                     HOLE[1] + (HOLE[2] + 0.3 + 0.9) / math.sqrt(2))),
}
GAP_TERMS = ("fab_minimums", "tight_spacing", "keepout_copper")


def test_copper_gaps_across_cells_vias_and_pads(work):
    """Mistake caught: two close tracks missed when they sit in neighbouring grid cells, a via's gap to a
    track on either layer not checked, a track closer to a pad than JLCPCB allows not counted (or one at
    a legal gap counted, or one past a round pad's corner measured to its box), a pad under the fab gap
    skipped because the preferred gap is smaller, a mounting hole's keep-out measured to its pad's box."""
    base = _board(work)
    j = find_pad(load(base), "J1.4").GetPosition()
    j = (j.x / 1e6, j.y / 1e6)   # a 1.7 mm round pad: its rim 0.85 mm from the centre
    for name, (want, fn, *over) in COPPER_CASES.items():
        d = work / name.replace(" ", "_").replace(",", "").replace("'", "")
        d.mkdir()
        src = str(d / "t.kicad_pcb")
        shutil.copy2(base, src)
        cons = E.load(src, "pcb", over[0] if over else None)
        before = _counts(src, cons)
        _edit(src, lambda b: fn(b, j))
        got = _counts(src, cons)
        assert {t: got[t] - before[t] for t in GAP_TERMS} == {t: want.get(t, 0) for t in GAP_TERMS}, (name, got)


def test_length_and_vias_match_the_planted_copper(work):
    """Mistake caught: length summed wrong (arcs or doubled segments), vias miscounted."""
    pcb = _board(work)

    def gen(rng):
        segs = [(104 + rng.uniform(0, 20), 102 + rng.uniform(0, 3)) for _ in range(rng.randint(2, 5))]
        return {"pts": [(round(x, 2), round(y, 2)) for x, y in segs], "vias": rng.randint(0, 3), "i": rng.random()}

    def f(c):
        d = work / f"l{c['i']}"
        d.mkdir()
        src = str(d / "t.kicad_pcb")
        shutil.copy2(pcb, src)

        def plant(b):
            _track(b, "SIG", F, c["pts"])
            for k in range(c["vias"]):
                _via(b, "SIG", 105 + 3 * k, 107.5)
        _edit(src, plant)
        return _counts(src)

    def ref(c):
        return round(sum(math.dist(a, b) for a, b in zip(c["pts"], c["pts"][1:])), 1), c["vias"]

    P.postcondition(f, gen, lambda c, out: abs(out["length"] - ref(c)[0]) <= 0.11 and out["vias"] == ref(c)[1],
                    seeds=range(6))


def test_diff_pair_skew_and_crystal_mismatch(work):
    """Mistake caught: skew taken from the wrong nets (not the _P/_N or +/- complement), via difference
    ignored, or the crystal's two nets' length mismatch never added."""
    pcb = _board(work)

    def plant(b):
        _track(b, "USB_D+", F, [(104, 102), (114, 102)])
        _track(b, "USB_D-", F, [(104, 103), (117, 103)])
        _via(b, "USB_D-", 117, 103)
        _track(b, "XI", B, [(104, 106), (106, 106)])
        _track(b, "XO", B, [(104, 107), (111, 107)])
    _edit(pcb, plant)
    c = _counts(pcb)
    assert abs(c["diff_pair_skew"] - (3.0 + 1)) < 0.01, c["diff_pair_skew"]
    assert abs(c["crystal"] - 5.0) < 0.01, c["crystal"]


def test_return_path_needs_ground_under_fast_tracks(work):
    """Mistake caught: a fast track with no ground pour under it not counted, or counted although a
    filled ground zone lies on the next layer under it."""
    pcb = _board(work)
    _edit(pcb, lambda b: _track(b, "USB_D+", F, [(104, 103), (114, 103)]))
    assert abs(_counts(pcb)["return_path"] - 10.0) < 0.3

    def pour(b):
        z = pcbnew.ZONE(b)
        z.SetLayer(B)
        z.SetNet(get_or_create_net(b, "GND"))
        o = z.Outline()
        o.NewOutline()
        for x, y in ((X0, Y0), (X0 + W, Y0), (X0 + W, Y0 + H), (X0, Y0 + H)):
            o.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
        b.Add(z)
        pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    _edit(pcb, pour)
    assert _counts(pcb)["return_path"] < 0.5


def test_keepouts_param_and_drc_short(work):
    """Mistake caught: params.keepouts ignored, or a short between two nets not reaching drc_errors (KiCad
    reports it; the term must count it), unrouted not following KiCad's open connections."""
    pcb = _board(work)
    cons = E.load(pcb, "pcb", {"params": {"keepouts": [[104, 102, 110, 106]]}})
    open_before = _counts(pcb)["unrouted"]
    _edit(pcb, lambda b: _track(b, "SIG", F, [(105, 104), (109, 104)]))
    assert _counts(pcb, cons)["keepout_copper"] == 1 and _counts(pcb)["keepout_copper"] == 0
    y1 = find_pad(load(pcb), "Y1.1").GetPosition()
    yx, yy = y1.x / 1e6, y1.y / 1e6   # an XI track from its pad across the SIG track: a short
    _edit(pcb, lambda b: _track(b, "XI", F, [(yx, yy), (yx, 104), (107, 104), (107, 103)]))
    c = _counts(pcb)
    assert c["drc_errors"] >= 1, c
    assert open_before == 9   # +3V3 3 pads, GND 5, XI, XO, SIG 2 each: 2 + 4 + 1 + 1 + 1 connections
    assert c["unrouted"] == len(X.Board(pcb).drc["unconnected_items"])


def _zone(b, net, layer, rect, rule_area=False):
    z = pcbnew.ZONE(b)
    z.SetLayer(layer)
    if rule_area:
        z.SetIsRuleArea(True)
        z.SetDoNotAllowTracks(True)
    else:
        z.SetNet(get_or_create_net(b, net))
    o = z.Outline()
    o.NewOutline()
    for x, y in ((rect[0], rect[1]), (rect[2], rect[1]), (rect[2], rect[3]), (rect[0], rect[3])):
        o.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
    b.Add(z)
    return z


def _teardrop(pcb, net, rect):
    """Add a small zone on F.Cu and mark it a teardrop (Python can't set the type: the file is edited)."""
    import re
    _edit(pcb, lambda b: _zone(b, net, F, rect))
    text = Path(pcb).read_text(encoding="utf-8")
    at = [m.start() for m in re.finditer(r"\(zone\b", text) if f'"{net}"' in text[m.start():m.start() + 200]][-1]
    Path(pcb).write_text(text[:at] + "(zone (attr (teardrop (type padvia)))" + text[at + len("(zone"):],
                         encoding="utf-8")


def test_a_pour_into_a_keepout_counts_once_per_layer(work):
    """Mistake caught: a ground pour filling a keep-out (an antenna area) not counted because it has no
    tracks, a rule area (itself a keep-out) counted as copper, or a pour that stops short counted."""
    pcb = _board(work)
    cons = E.load(pcb, "pcb", {"params": {"keepouts": [[104, 102, 110, 106]]}})

    def pours(b):
        _zone(b, "GND", B, (X0, Y0, X0 + W, Y0 + H))                     # over the keep-out: counts
        _zone(b, "GND", F, (X0 + 12, Y0, X0 + W, Y0 + 8))                # stops 2 mm right of it: doesn't
        _zone(b, "", F, (103, 101, 111, 107), rule_area=True)            # a rule area: not copper
        pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    _edit(pcb, pours)
    assert _counts(pcb, cons)["keepout_copper"] == 1 and _counts(pcb)["keepout_copper"] == 0


def test_board_silkscreen_text_and_vias_under_it(work):
    """Mistake caught: text drawn on the board (not a part's reference) left out, or a via under a text
    not counted (only tracks were)."""
    pcb = _board(work)

    def text(b):
        t = pcbnew.PCB_TEXT(b)
        t.SetText("REV A")
        t.SetLayer(pcbnew.F_SilkS)
        t.SetPosition(pt(106, 104))
        b.Add(t)
    _edit(pcb, text)
    box = [bx for lay, bx in X.silk_texts(X.Board(pcb)) if lay == pcbnew.F_SilkS and bx[0] < 110 and bx[1] < 106]
    assert len(box) == 1, X.silk_texts(X.Board(pcb))
    _edit(pcb, lambda b: _via(b, "SIG", 106, 104))
    assert _counts(pcb)["copper_over_text"] == 1
    _edit(pcb, lambda b: _via(b, "SIG", 106, 109.5))                    # a via in the clear adds nothing
    assert _counts(pcb)["copper_over_text"] == 1


def test_a_via_just_past_a_text_in_the_next_grid_cell_counts(work):
    """Mistake caught: a via looked up by its centre only, so one whose rim reaches a text from across a grid
    cell edge (5 mm cells, an edge at x=110) is missed."""
    pcb = _board(work)

    def text(b):
        t = pcbnew.PCB_TEXT(b)
        t.SetText("REV A")
        t.SetLayer(pcbnew.F_SilkS)
        t.SetPosition(pt(106, 104))
        b.Add(t)
        t.Move(pcbnew.VECTOR2I(pcbnew.FromMM(109.95 - X._bb(t)[2]), 0))   # its right edge just short of x=110
    _edit(pcb, text)
    before = _counts(pcb)["copper_over_text"]
    _edit(pcb, lambda b: _via(b, "SIG", 110.2, 104))      # centre past the edge, rim (0.3 mm) over the text
    assert _counts(pcb)["copper_over_text"] == before + 1


def test_only_power_caps_by_a_chip_are_decaps_and_bare_parts_have_a_box(work):
    """Mistake caught: a filter cap on a signal net, or a cap on a rail with no chip on it, charged as a
    decap far from its chip; a part with no courtyard crashing the placement terms."""
    pcb = _board(work)
    _edit(pcb, _move("C1", 136.0, 104.0))
    assert _counts(pcb, routed=False)["decap_distance"] > 0
    _edit(pcb, lambda b: find_pad(b, "C1.1").SetNet(get_or_create_net(b, "SIG")))     # GND to a signal
    assert _counts(pcb, routed=False)["decap_distance"] == 0
    _edit(pcb, lambda b: (find_pad(b, "C1.1").SetNet(get_or_create_net(b, "+5V")),     # a rail with no chip
                          find_pad(b, "J1.4").SetNet(get_or_create_net(b, "+5V"))))
    assert _counts(pcb, routed=False)["decap_distance"] == 0

    def bare(b):
        f = pcbnew.FOOTPRINT(b)
        f.SetReference("TP1")
        pad = pcbnew.PAD(f)
        pad.SetSize(pcbnew.VECTOR2I(pcbnew.FromMM(1), pcbnew.FromMM(1)))
        pad.SetLayerSet(pad.SMDMask())
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        f.Add(pad)
        b.Add(f)
        f.SetPosition(pt(130, 104))
    _edit(pcb, bare)
    B_ = X.Board(pcb)
    c = B_.courtyard("TP1")       # no courtyard: the pad's own 1 mm square stands in
    assert all(abs(a - b) < 0.01 for a, b in zip(c, (129.5, 103.5, 130.5, 104.5))), c
    assert _counts(pcb, routed=False)["off_board"] == 0


def test_a_crystal_with_no_chip_on_its_nets_is_left_alone(work):
    """Mistake caught: a crystal that serves no chip (its nets reach no part of 5 pins or more) charged
    for its distance anyway, or crashing the crystal term."""
    pcb = _board(work)
    _edit(pcb, lambda b: (find_pad(b, "U1.2").SetNet(get_or_create_net(b, "SIG")),
                          find_pad(b, "U1.3").SetNet(get_or_create_net(b, "SIG"))))
    _edit(pcb, _move("Y1", 136.0, 104.0))
    assert _counts(pcb, routed=False)["crystal"] == 0


def test_strip_tracks_keeps_locked_copper_and_pours(work):
    """Mistake caught: a candidate routed on top of the old tracks (both kept), a track the user locked
    deleted, a pour deleted, or a teardrop left behind on a pad its track no longer reaches."""
    pcb = _board(work)

    def copper(b):
        _track(b, "SIG", F, [(104, 103), (108, 103)])
        _via(b, "SIG", 107.95, 103)                # the track's end is in the next 1 mm cell over
        _track(b, "AUX", F, [(104, 105), (108, 105)])
        _via(b, "GND", 115, 104)                    # a stitching via: no track ends on it
        for t in b.GetTracks():
            t.SetLocked(t.GetNetname() == "AUX")
        _zone(b, "GND", B, (X0, Y0, X0 + W, Y0 + H))
    _edit(pcb, copper)
    _teardrop(pcb, "SIG", (107.5, 102.5, 108.5, 103.5))
    assert sum(z.IsTeardropArea() for z in pcbnew.LoadBoard(pcb).Zones()) == 1
    assert X.strip_tracks(pcb) == 2
    b = pcbnew.LoadBoard(pcb)
    left = sorted((t.GetNetname(), t.Type() == pcbnew.PCB_VIA_T, t.IsLocked()) for t in b.GetTracks())
    assert left == [("AUX", False, True), ("GND", True, False)], left
    assert [(z.GetNetname(), z.IsTeardropArea()) for z in b.Zones()] == [("GND", False)]


def test_skew_works_out_the_crystal_itself_when_asked_alone(work):
    """Mistake caught: the pair/crystal measurer depending on the crystal measurer having run first (a
    routed-only measure would crash or drop the crystal mismatch)."""
    pcb = _board(work)
    _edit(pcb, lambda b: (_track(b, "XI", B, [(104, 106), (106, 106)]), _track(b, "XO", B, [(104, 107), (111, 107)])))
    B_ = X.Board(pcb)
    got = X.m_lengths(B_, E.load(pcb, "pcb")["params"])
    assert abs(got["crystal"] - 5.0) < 0.01, got


# ----------------------------------------------------------------------------- the search
def test_router_regions_follow_constraints(work):
    """Mistake caught: keep-outs or mounting-hole clearance not passed to the router (so candidates route
    straight through them), or silkscreen text regions added without avoid_text."""
    pcb = _board(work)
    P_ = E.load(pcb, "pcb", {"params": {"keepouts": [[104, 102, 110, 106]]}})["params"]
    r = X.router_regions(pcb, P_, False)
    k = X._reach(pcb)       # the default net class's 0.6 mm via: its centre kept 0.3 mm further out
    assert k == 0.3 and X._reach(str(work / "none.kicad_pcb")) == 0.3
    assert any(x["forbid"] and x["rect"] == [104.0 - k, 102.0 - k, 110.0 + k, 106.0 + k] for x in r), r
    assert any(x["name"] == "hole H1" and "except" not in x for x in r)   # an unplated hole: nothing may pass
    assert not any(x["name"] == "silkscreen text" for x in r)
    t = X.router_regions(pcb, P_, True)
    assert sum(x["name"] == "silkscreen text" for x in t) >= len(PARTS) - 1
    _edit(pcb, lambda b: [p.SetNet(get_or_create_net(b, "GND")) for p in b.FindFootprintByReference("H1").Pads()])
    h = [x for x in X.router_regions(pcb, P_, False) if x["name"] == "hole H1"]
    assert h and all(x["except"] == ["GND"] for x in h), h   # its own net may still reach a grounded hole
    hk = P_["hole_keepout_mm"]
    assert sorted(x["rect"] for x in h) == sorted(list(X._grow(X._bb(p), hk + k))
                                                  for p in pcbnew.LoadBoard(pcb).FindFootprintByReference("H1").Pads())
    pro = Path(pcb).with_suffix(".kicad_pro")      # a wider via class: the keep-outs grow with it
    d = json.loads(pro.read_text(encoding="utf-8"))
    d["net_settings"]["classes"].append({"name": "Power", "via_diameter": 0.8, "track_width": 0.5})
    pro.write_text(json.dumps(d), encoding="utf-8")
    assert X._reach(pcb) == 0.4
    assert any(x["rect"] == [103.6, 101.6, 110.4, 106.4] for x in X.router_regions(pcb, P_, False))


LOW = {"track_width": 0.1, "diff_pair_width": 0.1, "clearance": 0.1, "diff_pair_gap": 0.1, "via_diameter": 0.4,
       "via_drill": 0.2}
LOW_RULES = {"min_track_width": 0.1, "min_clearance": 0.1, "min_via_diameter": 0.3, "min_via_annular_width": 0.05}


def _low_rules(pcb, **cls):
    """The project file's net classes and board minimums set below JLCPCB's (edited last: pcbnew writes its
    own copy of the project back on every board save in this process)."""
    pro = Path(pcb).with_suffix(".kicad_pro")
    d = json.loads(pro.read_text(encoding="utf-8"))
    for c in d["net_settings"]["classes"]:
        c.update(LOW, **cls)
    d["board"]["design_settings"]["rules"].update(LOW_RULES)
    pro.write_text(json.dumps(d), encoding="utf-8")
    return pro, d


def test_fab_minimums_reach_the_router(work):
    """Mistake caught: the project's own net classes and board minimums (here 0.1 mm tracks and gaps, a
    0.4 / 0.2 mm via) handed to the router as they are, a via left with a ring under the fab's 0.075 mm, or a
    diff pair left thinner than a track may be; so every candidate the router draws breaks the fab's minimums."""
    pcb = _board(work)
    pro, d = _low_rules(pcb)
    fab = X.FABS["jlcpcb"]
    assert X.fab_rules(pcb, fab) == 6 * len(d["net_settings"]["classes"]) + 4
    got = json.loads(pro.read_text(encoding="utf-8"))
    c = got["net_settings"]["classes"][0]
    assert [c[k] for k in LOW] == [fab["track"], fab["track"], fab["gap"], fab["gap"], fab["via_pad"], fab["via_drill"]]
    assert [got["board"]["design_settings"]["rules"][k] for k in LOW_RULES] == \
        [fab["track"], fab["gap"], fab["via_pad"], fab["annular"]]
    assert X.fab_rules(pcb, fab) == 0                       # already at the minimums: left as it is
    assert X.fab_rules(str(work / "none.kicad_pcb"), fab) == 0
    _low_rules(pcb, via_drill=0.5, via_diameter=0.6)          # a drill above the minimum: the ring sets the pad
    X.fab_rules(pcb, fab)
    assert json.loads(pro.read_text(encoding="utf-8"))["net_settings"]["classes"][0]["via_diameter"] == 0.65
    d = json.loads(pro.read_text(encoding="utf-8"))      # a class with no drill of its own drills Default's 0.5:
    assert d["net_settings"]["classes"][0]["name"] == "Default"    # its pad is raised to that drill's ring
    d["net_settings"]["classes"] += [{"name": "Thin", "via_diameter": 0.3}, {"name": "Mid", "via_diameter": 0.6}]
    pro.write_text(json.dumps(d), encoding="utf-8")
    assert X.fab_rules(pcb, fab) == 2
    assert [c["via_diameter"] for c in json.loads(pro.read_text(encoding="utf-8"))["net_settings"]["classes"][-2:]] \
        == [0.65, 0.65]


def test_the_board_as_it_is_is_checked_under_the_candidates_rules(work):
    """Mistake caught (checker): the fab's minimums raised in each candidate's project but not in the copy of
    the board as it is, so copper the search keeps (a locked track thinner than the fab allows) is a DRC error
    in every candidate and not in the current board: every candidate then reads as worse and none is written."""
    pcb = _board(work)

    def thin(b):
        _track(b, "AUX", F, [(104, 105), (108, 105)], w=0.1)
        for t in b.GetTracks():
            t.SetLocked(True)
    _edit(pcb, thin)
    _low_rules(pcb)
    r = X.explore_layouts(pcb, candidates=1, budget_s=30, workers=1, out_dir=str(work / "run"))
    assert "drc_errors" in r["current"]["hard_failures"], r["current"]       # held to the fab's rules here too
    c = r["candidates"][0]
    assert "error" not in c and "drc_errors" not in c["worse_than_current"], c


def test_a_candidate_is_routed_with_the_fab_rules_and_round_the_keepouts(work):
    """Mistake caught: the router given net classes and board minimums below the fab's, not given the
    keep-outs, or teardrops not rebuilt on the new tracks (all set in the worker; a candidate routed without
    them breaks a hard limit every time). Run in its own process, as explore_layouts runs it."""
    pcb = _board(work)
    _edit(pcb, lambda b: [p.SetTeardropsEnabled(True) for p in b.GetPads()])
    _teardrop(pcb, "SIG", (101.0, 119.0, 102.6, 121.0))       # the board has teardrops: the candidate gets its own
    forget()
    _low_rules(pcb)
    cons = E.load(pcb, "pcb", {"params": {"keepouts": [[115.0, 106.0, 116.2, 118.0]]}})   # between Y1 and U1
    r = E.run_all([{"worker": "kicad_mcp.explore.explore_pcb:route_worker", "name": "c", "pcb": pcb, "cons": cons,
                    "settings": {}, "budget_s": 30}], 1, work / "runs")[0]
    assert r.get("router", {}).get("failed") == 0, r
    assert (r["counts"]["fab_minimums"], r["counts"]["keepout_copper"], r["counts"]["unrouted"]) == (0, 0, 0), r
    assert sum(z.IsTeardropArea() for z in pcbnew.LoadBoard(pcb).Zones()) >= 2, "no teardrops on the new tracks"


def test_explore_layouts_routes_and_writes_only_a_better_board(work):
    """Mistake caught: the best candidate not written although it passes and beats the unrouted board,
    written without a checkpoint, or the board written when apply=False; a hostile argument accepted."""
    pcb = _board(work)
    before = Path(pcb).read_bytes()
    r = X.explore_layouts(pcb, candidates=2, budget_s=60, workers=2, out_dir=str(work / "run1"))
    assert Path(pcb).read_bytes() == before and not r["written"]
    assert len(r["candidates"]) == 2 and r["best"] and not r["best"]["rejected"], r
    assert r["better_than_current"] and r["best"]["score"] < r["current"]["score"]
    w = X.explore_layouts(pcb, candidates=1, budget_s=60, apply=True, out_dir=str(work / "run2"))
    assert w["written"] and w["checkpoint"]
    assert (Path(pcb).parent / ".checkpoints" / w["checkpoint"]).is_dir()
    after = _counts(pcb)
    assert after["unrouted"] == 0 and after["drc_errors"] == 0, after
    again = X.explore_layouts(pcb, candidates=1, budget_s=60, apply=True, out_dir=str(work / "run3"))
    assert not again["written"] and again["not_written"]
    for bad in ({"candidates": 0}, {"candidates": True}, {"budget_s": 4}, {"keep": 9}, {"apply": "yes"},
                {"constraints": {"weights": {"nope": 1}}}, {"workers": -1},
                {"constraints": {"params": {"proxy_weights": {"nope": 1}}}},
                {"constraints": {"params": {"proxy_weights": {"vias": True}}}}):
        try:
            X.explore_layouts(pcb, **bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad} accepted")
    for path in (str(work / "missing.kicad_pcb"), str(Path(pcb).with_suffix(".kicad_sch"))):
        try:
            X.explore_layouts(path)
        except FileNotFoundError:
            continue
        raise AssertionError(f"{path} accepted")


def test_the_board_and_its_candidates_are_scored_with_pours_filled(work):
    """Mistake caught: a board whose pour was saved unfilled scored as if the pour were empty (here, missing
    the pour that fills a keep-out), or a candidate measured before its pour is refilled."""
    pcb = _board(work)
    ko = {"params": {"keepouts": [[104, 102, 110, 106]]}}
    _edit(pcb, lambda b: _zone(b, "GND", B, (X0, Y0, X0 + W, Y0 + H)))   # saved without a fill
    assert _counts(pcb, E.load(pcb, "pcb", ko))["keepout_copper"] == 0
    r = X.explore_layouts(pcb, candidates=1, budget_s=60, constraints=ko, out_dir=str(work / "z"))
    assert r["current"]["terms"]["keepout_copper"]["count"] == 1, r["current"]
    assert r["best"]["terms"]["keepout_copper"]["count"] == 1, r["best"]


def test_explore_layouts_with_placement_keeps_hard_limits(work):
    """Mistake caught: a placement that leaves parts overlapping or off the board kept for routing ahead
    of one that doesn't, or the placement stage's report missing the current placement."""
    pcb = _board(work)
    r = X.explore_layouts(pcb, candidates=3, place=True, placements=2, keep=1, budget_s=30, workers=2,
                          out_dir=str(work / "run"))
    names = [p["name"] for p in r["placements"]]
    assert names[0] == "p0-current" and len(names) == 3, names
    ok = [p for p in r["placements"] if "place_score" in p]
    for p in ok:   # the hard limits a placement can break are checked before any routing
        hard = {t for t in ("courtyard_overlap", "off_board") if p["counts"][t] > 0}
        assert set(p["place_score"]["hard_failures"]) == hard, p
    kept = min(ok, key=lambda p: (len(p["place_score"]["worse_than_current"]), len(p["place_score"]["hard_failures"]),
                                  p["place_score"]["total"], p["name"]))
    assert not kept["place_score"]["hard_failures"], kept   # the clean current placement is always there
    cands = [c["name"] for c in r["candidates"]]
    assert len(cands) == 3 and len(set(cands)) == 3 and all(c.startswith(kept["name"]) for c in cands), cands


def test_get_layout_constraints_both_sides(work):
    """Mistake caught: the tool showing one side's terms for the other, or not the project's own file."""
    pcb = _board(work)
    (Path(pcb).parent / E.FILE).write_text('{"pcb": {"weights": {"vias": 9}}, "schematic": {"hard": '
                                           '["wire_crossings"]}}', encoding="utf-8")
    d = X.get_layout_constraints(pcb)
    s = X.get_layout_constraints(pcb, side="schematic")
    assert d["terms"]["vias"]["weight"] == 9 and "wire_crossings" not in d["terms"]
    assert s["terms"]["wire_crossings"]["hard"] and E.FILE in s["sources"]
