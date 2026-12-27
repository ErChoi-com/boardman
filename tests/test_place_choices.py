"""The choices that make a placement easy to route: connectors go to the edge they are wired from, wires that would cross
cost something, a chip with fine pins keeps room round it, and a big reservoir cap doesn't have to hug it.

Why: connectors were dealt out to the four edges in turn and never moved again, and nothing counted crossing wires, so
a 46-part board came out with five nets no router could close. These tests fail if a connector stays on the far side
of its chip, if crossings are miscounted, or if the running cost drifts from what the placement really costs.
"""
from __future__ import annotations

import math
import random

from kicad_mcp.pcb import board as B, routing as R
from kicad_mcp.pcb import placer as PL
from kicad_mcp.app import load, mm
from kicad_mcp.pcb.layout import auto_place
from kicad_mcp.pcb.place_anneal import _crossings, _mst_edges


def _cross_slow(s, t) -> bool:
    """Do two segments cross, by solving for the point (an independent way)?"""
    (ax, ay, bx, by), (cx, cy, dx, dy) = s, t
    den = (bx - ax) * (dy - cy) - (by - ay) * (dx - cx)
    if abs(den) < 1e-12:
        return False
    u = ((cx - ax) * (dy - cy) - (cy - ay) * (dx - cx)) / den
    v = ((cx - ax) * (by - ay) - (cy - ay) * (bx - ax)) / den
    return 1e-9 < u < 1 - 1e-9 and 1e-9 < v < 1 - 1e-9


def test_crossings_are_counted_right():
    """Against a second way of working it out, on 200 random sets; segments sharing an end don't cross."""
    rng = random.Random(4)
    for _ in range(200):
        a, b = ([tuple(rng.uniform(0, 10) for _ in range(4)) for _ in range(rng.randint(1, 8))] for _ in range(2))
        assert _crossings(a, b) == sum(_cross_slow(s, t) for s in a for t in b)
    assert _crossings([(0, 0, 1, 1)], [(1, 1, 2, 0), (0, 0, 0, 5)]) == 0


def test_the_tree_joins_every_pad_at_the_least_length():
    """n points, n - 1 edges, one piece, and as short as the best of all trees found by sorting the edges (Kruskal)."""
    rng = random.Random(9)
    for n in (2, 3, 7, 15):
        pts = [(rng.uniform(0, 50), rng.uniform(0, 50)) for _ in range(n)]
        total, edges = _mst_edges(pts)
        up = {p: p for p in pts}

        def root(p):
            while up[p] != p:
                p = up[p]
            return p
        best = 0.0
        for d, p, q in sorted((math.dist(p, q), p, q) for i, p in enumerate(pts) for q in pts[i + 1:]):
            if root(p) != root(q):
                up[root(p)] = root(q)
                best += d
        assert len(edges) == n - 1 and abs(total - best) < 1e-6
        assert abs(sum(math.dist(e[:2], e[2:]) for e in edges) - total) < 1e-6


def _spread_out(brd, seed):
    """A chip in the middle whose four sides each go to a header of their own."""
    B.place_footprint(brd, "Package_QFP:LQFP-48_7x7mm_P0.5mm", "U1", "x", 125, 120)
    from kicad_mcp.app import save
    b = load(brd)
    b.FindFootprintByReference("U1").SetLocked(True)
    save(b, brd)
    for i in range(4):
        B.place_footprint(brd, "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", f"J{i + 1}", "h", 170 + 5 * i, 100)
        for k in range(4):
            R.assign_net(brd, f"N{i}{k}", [f"U1.{12 * i + 4 + k}", f"J{i + 1}.{k + 1}"])
    auto_place(brd, seed=seed)


def test_connectors_end_on_the_edge_their_wires_leave_the_chip_by(work):
    """Pins 1-12 of the chip face left, 13-24 down, 25-36 right, 37-48 up: so do their headers, on the edge itself (one
    of the twelve may miss: a corner can be as near)."""
    from kicad_mcp.design.project import create_project
    right = 0
    for seed in (1, 2, 3):
        brd = create_project(str(work / str(seed)), "t")["board"]
        B.set_board_outline(brd, 100, 100, 50, 40)
        _spread_out(brd, seed)
        for i, want in enumerate(("left", "down", "right", "up")):
            box = load(brd).FindFootprintByReference(f"J{i + 1}").GetBoundingBox(False, False)
            gap = {"left": mm(box.GetLeft()) - 100, "right": 150 - mm(box.GetRight()), "up": mm(box.GetTop()) - 100,
                   "down": 140 - mm(box.GetBottom())}
            assert min(gap.values()) < 2.0, (f"J{i + 1}", gap)
            right += min(gap, key=gap.get) == want
    assert right >= 11


def test_the_running_cost_is_the_real_cost(board, monkeypatch):
    """Lengths and crossings are updated move by move: at the end of a run they still equal a count from scratch."""
    from kicad_mcp.pcb import place_anneal as A
    step, last, n = A.Annealer.step, [], [0]

    def watched(self, *a, **kw):
        out = step(self, *a, **kw)
        n[0] += 1
        if n[0] % 97 == 0:
            kept = self.rats, self.crossed, dict(self.nl)
            self._measure_nets()
            last.append(self.crossed)
            assert kept[1] == self.crossed and abs(kept[0] - self.rats) < 1e-3, (n[0], kept[:2], self.rats, self.crossed)
            assert all(abs(kept[2][k] - v) < 1e-4 for k, v in self.nl.items())
        return out
    monkeypatch.setattr(A.Annealer, "step", watched)
    _spread_out(board, 2)
    assert len(last) > 20 and max(last) > 0, "no crossing ever stood: the test shows nothing"


def test_a_reservoir_may_stand_back_and_a_decap_may_not():
    """22 uF and up: 15 mm; 100 nF: the decap limit."""
    rules = {"reservoir_uf": 22.0, "reservoir_max_mm": 15.0, "decap_max_mm": 3.0}
    cap = lambda v: type("P", (), {"value": v})()  # noqa: E731
    assert [PL.decap_limit(cap(v), rules) for v in ("22u", "470uF", "10u", "100n", "?")] == [15.0, 15.0, 3.0, 3.0, 3.0]


def _snap(parts, w, h, **more):
    """A snapshot of bare parts: (ref, width, height, nets of its pads), all off the board."""
    return {"outline": {"bbox": [0, 0, w, h], "polygon": None}, "footprints": [
        {"ref": ref, "x": -50, "y": -50, "rot": 0, "side": "top", "lbbox": [-pw / 2, -ph / 2, pw / 2, ph / 2], "pad_list": [
            {"num": str(k), "net": n, "lx": (k - 1.5) * pw / 5, "ly": 0, "w": 0.5, "h": 0.5, "type": "smd"}
            for k, n in enumerate(nets)]} for ref, pw, ph, nets in parts], **more}


def test_a_part_with_no_room_left_chooses_first_the_next_time():
    """Three parts that fit, though not when the last one gets what the others leave it."""
    s = _snap([("P1", 9, 7, ("N2", "N0", "N4", "N2")), ("U2", 10, 6, ("N0", "N0", "N3", "N1")),
               ("R3", 9, 3, ("N2", "N4", "N4", "N3"))], 18, 18)
    assert PL.auto_place(s, rules={"retry_unplaced": 0})["unplaced"] == ["R3"]
    r = PL.auto_place(s)
    assert r["unplaced"] == [] and len(r["moves"]) == 3


def test_parts_keep_off_copper_texts_and_clear_of_each_others_marks():
    """A text in the copper is in the way of a part, and the K printed beside a diode counts as part of it."""
    from kicad_mcp.pcb.place_anneal import place
    parts = [("R1", 4, 2, ("A", "B")), ("R2", 4, 2, ("B", "C"))]
    text = {"bbox": [0, 0, 20, 7], "name": "REV A"}
    s = _snap(parts, 20, 17, copper_texts=[text])
    s["footprints"][0]["room"] = [-2, -3, 2, 1]         # its mark, 2 mm above the courtyard
    r = place(s)
    at = {m["ref"]: m for m in r["moves"]}
    assert r["unplaced"] == [] and all(m["y"] - 1 >= 7 or m["rot"] % 180 for m in at.values()), at
    box = {p.ref: p.rect(at[p.ref]["x"], at[p.ref]["y"], at[p.ref]["rot"]) for p in PL.build_parts(s) if p.ref in at}
    a, b = box["R1"], box["R2"]
    assert a[1] >= 7 and b[1] >= 7 and (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]), box
    small = place(_snap(parts, 20, 8, copper_texts=[text]))         # room for the parts only where the text is
    assert small["unplaced"] == [] and len(small["moves"]) == 2


def test_a_plug_is_a_connector_whatever_its_footprint_is_called():
    p = PL.build_parts(_snap([("P1", 9, 7, ("A", "B")), ("X1", 4, 2, ("A", "B"))], 30, 30))
    PL.classify(p)
    assert [q.role for q in p] == ["connector", "other"]
