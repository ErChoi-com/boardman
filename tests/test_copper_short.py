"""A short thin stretch between wide copper is judged by how warm it gets, and each supply's current goes home to it.

Why: IPC-2221 speaks of long tracks. The last millimetre into a 0.45 mm pad cannot be 0.6 mm wide, so a board with a
fine-pitch motor driver could never pass, however wide the rest. The danger is the other way round: a thin track passed
because something wide touches it. So the sum is held against a fine-grained solution of the heat equation, a long track
must come out at its IPC-2221 figure, and heat put in must equal heat given off. And a board with two supplies was left
unchecked until someone named one way back for the ground current of both.
"""
from __future__ import annotations

import numpy as np
from quality import properties as P
from test_copper import _ap, _C, _hdr, _intent, _proj, _R, _t, _worst, TA

from kicad_mcp.calculators import ipc2221_current_a, MIL
from kicad_mcp.copper_check import _Net
from kicad_mcp.copper_heat import K_CU, rises
from kicad_mcp.routing import add_track

RHO, T_MM = 1.9e-8, 0.035


def _chain(parts, amps, rise=10.0):
    """The net and its rises for tracks end to end: parts [(length mm, width mm)]."""
    N = _Net()
    at = N.node()
    for L, w in parts:
        to = N.node()
        N.add(at, to, RHO * L / (w * T_MM) * 1e3, {"check": "track_current", "limit": ipc2221_current_a(w * T_MM / MIL ** 2, rise)})
        at = to
    return N, rises(N, dict.fromkeys(range(len(parts)), amps), RHO, rise)


def _fine(parts, amps, rise=10.0, step=0.02):
    """The same by finite differences: k A T'' = g (T - far) on 0.02 mm cells, nothing through the two ends."""
    A, lim, who = [], [], []
    for i, (L, w) in enumerate(parts):
        n = round(L / step)
        A += [w * T_MM * 1e-6] * n
        lim += [ipc2221_current_a(w * T_MM / MIL ** 2, rise)] * n
        who += [i] * n
    A, lim, dx = np.array(A), np.array(lim), step * 1e-3
    lose = lim ** 2 * RHO * dx / A / rise
    M, q = np.diag(lose), amps ** 2 * RHO * dx / A
    for i in range(len(A) - 1):
        g = K_CU / (dx / 2 / A[i] + dx / 2 / A[i + 1])
        M[i, i] += g
        M[i + 1, i + 1] += g
        M[i, i + 1] -= g
        M[i + 1, i] -= g
    T = np.linalg.solve(M, q)
    return [max(T[j] for j in range(len(T)) if who[j] == i) for i in range(len(parts))]


def test_the_warmth_is_what_the_heat_equation_gives():
    def gen(rng):
        return {"parts": [(rng.choice([0.4, 1, 2, 5, 10]), rng.choice([0.2, 0.4, 0.75, 2.0])) for _ in range(rng.randint(1, 4))],
                "amps": rng.choice([0.5, 1.5, 3.0]), "rise": rng.choice([5.0, 10.0, 30.0])}

    def check(c):
        got = _chain(c["parts"], c["amps"], c["rise"])[1]
        for i, want in enumerate(_fine(c["parts"], c["amps"], c["rise"])):
            assert abs(got[i] - want) <= 0.02 * want + 0.01, (i, got, want)
    P.for_all(gen, check, seeds=range(40))


def test_a_long_track_comes_out_at_its_ipc_figure_and_never_below_it_by_wide_ends():
    lim = ipc2221_current_a(0.4 * T_MM / MIL ** 2, 10)
    assert _ap(_chain([(200, 0.4)], lim)[1][0], 10.0)
    assert _chain([(20, 3.0), (100, 0.4), (20, 3.0)], lim * 1.01)[1][1] > 10.0     # its middle knows nothing of the ends
    short = _chain([(20, 3.0), (1, 0.4), (20, 3.0)], lim * 1.3)[1][1]
    alone = _chain([(1, 0.4)], lim * 1.3)[1][0]
    assert short < 10.0 < alone                                                   # short, but joined to nothing


def _necked(work, neck_mm, amps):
    """J1 to J2 over 30 mm of +5V, 1.5 mm wide but for a 0.4 mm stretch neck_mm long in the middle."""
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (140, 110)})
    a, z = 125 - neck_mm / 2, 125 + neck_mm / 2
    for x0, x1, w in ((110, a, 1.5), (a, z, 0.4), (z, 140, 1.5)):
        add_track(pcb, [[x0, 110], [x1, 110]], width_mm=w, layer="F.Cu", net="+5V")
    add_track(pcb, [[110, 112.54], [140, 112.54]], width_mm=2.0, layer="B.Cu", net="GND")
    res = _C().check_copper(pcb, _intent({"drop_max": 0.05}, {"+5V": {"J2": amps}}, feeds={"+5V": "J1"}))
    return res, _worst(res, "track_current", "+5V")


def test_a_short_neck_passes_and_says_why_a_long_one_fails(work):
    res, f = _necked(work, 1.0, 1.6)
    assert f["value"] > f["limit"] and f["ok"] and res["passed"], f
    assert "short stretch" in f["formula"]
    for neck, amps in ((12.0, 1.6), (1.0, 4.0)):        # too long, or too much current even for a short one
        res, f = _necked(work, neck, amps)
        assert not f["ok"] and not res["passed"] and "short stretch" not in f["formula"], f


def test_each_supplys_current_goes_back_to_its_own_connector(work):
    """J1 (+5V) - J3 its load - J4 the 12 V load - J2 (+12V) along one ground track: the ground between the two loads
    carries nothing, the ends what their own supply gives. Taken home by J1 alone, all of it would carry both."""
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2", "+12V"), _hdr("J3"), _hdr("J4", "+12V")],
                     {"J1": (105, 110), "J3": (120, 110), "J4": (135, 110), "J2": (150, 110)})
    add_track(pcb, [[105, 110], [120, 110]], width_mm=2.0, layer="F.Cu", net="+5V")
    add_track(pcb, [[135, 110], [150, 110]], width_mm=2.0, layer="F.Cu", net="+12V")
    for x in (105, 120, 135):
        add_track(pcb, [[x, 112.54], [x + 15, 112.54]], width_mm=1.0, layer="B.Cu", net="GND")
    it = _intent({"drop_max": 0.05}, {"+5V": {"J3": 1.0}, "+12V": {"J4": 2.0}}, feeds={"+5V": "J1", "+12V": "J2"},
                 rails={"+5V": {"nom": 5, "min": 4.75, "max": 5.25}, "+12V": {"nom": 12, "min": 11, "max": 13}})
    it["sources"] = ["+5V", "+12V"]
    one = _R(15, 1.0, _t(pcb, "B.Cu"), TA + 10)
    for loads in (it["loads"], {"+5V": {"J3": 1.0}, "+12V": 2.0}):      # placed, and left to the check to place
        res = _C().check_copper(sch, {**it, "loads": loads})
        assert res["passed"] and not res["needs"], (res["needs"], res["findings"])
        assert _ap(_worst(res, "track_current", "GND")["value"], 2.0)
        assert _ap(res["drops"]["J3"]["gnd_v"], one)
    # the way home named by hand still stands: both by J1, 3 A in the first stretch
    res = _C().check_copper(sch, {**it, "copper": {"drop_max": 0.05, "feeds": {"+5V": "J1", "+12V": "J2", "GND": "J1"}}})
    assert _ap(_worst(res, "track_current", "GND")["value"], 3.0)


def test_the_solver_for_large_boards_gives_what_solving_directly_gives(monkeypatch):
    """Over 2,500 nodes the network is solved step by step with a coarse copy to help. Copper is uneven: plane cells beside
    thin tracks, parts of the net joined by the feed alone, single nodes. Same volts as numpy's direct solution."""
    from kicad_mcp import copper_check as K

    def gen(rng):
        return {"w": rng.randint(3, 14), "h": rng.randint(3, 14), "tail": rng.randint(0, 60), "seed": rng.randint(0, 9999)}

    def check(c):
        r = np.random.default_rng(c["seed"])
        N, ref = _Net(), None
        ref = N.node()
        for _ in range(2):                          # two sheets that only the feed joins, each with a chain of tracks
            cells = [[N.node() for _ in range(c["w"])] for _ in range(c["h"])]
            for y in range(c["h"]):
                for x in range(c["w"]):
                    if x:
                        N.add(cells[y][x - 1], cells[y][x], 5e-4)
                    if y:
                        N.add(cells[y - 1][x], cells[y][x], 5e-4)
            N.add(ref, cells[0][0], 10 ** r.uniform(-4, 0))
            last = cells[-1][-1]
            for _ in range(c["tail"]):
                n = N.node()
                N.add(last, n, 10 ** r.uniform(-4, 0))
                last = n
        lone = N.node()
        N.add(ref, lone, 0.1)
        cols = [{last: -1.0, lone: 2.0}, {cells[1][1]: 1.0}]
        want = K._solve(N, [ref], cols)[1]
        monkeypatch.setattr(K, "DENSE_MAX", 0)
        got = K._solve(N, [ref], cols)[1]
        monkeypatch.undo()
        assert np.abs(got - want).max() <= 1e-7 * np.abs(want).max(), np.abs(got - want).max()
    P.for_all(gen, check, seeds=range(25))
