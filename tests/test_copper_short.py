"""A via and a short thin stretch of track are judged by how warm the copper at their ends leaves them, a long one by
IPC-2221, and each supply's current goes home to it.

Why: IPC-2221 speaks of long tracks. Measured, a via is about as warm as the tracks it joins, whatever its barrel, and a
maker of motor drivers says the same of the short stretch at a chip's pin (sources in copper_heat.py). The danger is copper
passed because something wide touches it. So the sum is held against a fine-grained solution of the heat equation, a
flat-sheet one, one of the whole board in three dimensions that knows nothing of IPC-2221, and Brooks and Adam's measured
vias; a long track must come out at its IPC-2221 figure, and a stretch too long for its ends to cool must fail. And a board
with two supplies was left unchecked until someone named one way back for the ground current of both.
"""
from __future__ import annotations

import numpy as np
from quality import properties as P
from test_copper import _ap, _C, _hdr, _intent, _proj, _R, _t, _worst, TA

from kicad_mcp.calc import calculators as CA
from kicad_mcp.calc.calculators import MIL, ipc2221_current_a
from kicad_mcp.checks.copper_check import _Net
from kicad_mcp.calc.copper_heat import K_CU, MOST_OVER, rises
from kicad_mcp.checks.power_widths import width_beside_pin
from kicad_mcp.pcb.routing import add_track, add_via

RHO, T_MM = 1.9e-8, 0.035


def _chain(parts, amps, rise=10.0, spread=True):
    """The net and its rises for tracks end to end: parts [(length mm, width mm)]. spread=False: as if the copper of a
    wide track were at one temperature right across from where a thin one meets it."""
    N = _Net()
    at = N.node()
    for L, w in parts:
        to = N.node()
        N.add(at, to, RHO * L / (w * T_MM) * 1e3, {"check": "track_current", **({"w": w, "t": T_MM} if spread else {}),
                                                      "limit": ipc2221_current_a(w * T_MM / MIL ** 2, rise)})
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
        got = _chain(c["parts"], c["amps"], c["rise"], spread=False)[1]
        for i, want in enumerate(_fine(c["parts"], c["amps"], c["rise"])):
            assert abs(got[i] - want) <= 0.02 * want + 0.01, (i, got, want)
        assert max(_chain(c["parts"], c["amps"], c["rise"])[1].values()) >= max(got.values()) - 1e-9
    P.for_all(gen, check, seeds=range(40))


def test_a_long_track_comes_out_at_its_ipc_figure_and_never_below_it_by_wide_ends():
    lim = ipc2221_current_a(0.4 * T_MM / MIL ** 2, 10)
    assert _ap(_chain([(200, 0.4)], lim)[1][0], 10.0)
    assert _chain([(20, 3.0), (100, 0.4), (20, 3.0)], lim * 1.01)[1][1] > 10.0     # its middle knows nothing of the ends
    short = _chain([(20, 3.0), (1, 0.4), (20, 3.0)], lim * 1.3)[1][1]
    alone = _chain([(1, 0.4)], lim * 1.3)[1][0]
    assert short < 10.0 < alone                                                   # short, but joined to nothing


def _sheet(neck, L, wide, amps, p=0.05, far=15.0):
    """The hottest point of a neck L mm long, rim to rim between two wide tracks with round ends, solved in two
    dimensions: current and heat in the copper plane, each losing to the board what IPC-2221 implies. Half, by symmetry."""
    from kicad_mcp.checks.copper_check import _sheet_by_sheet
    gap = wide + L
    x, y = np.meshgrid((np.arange(round((2 * far + gap) / p)) + .5) * p - far, (np.arange(round(wide / 2 / p)) + .5) * p)

    def capsule(a, b, w):
        return np.hypot(x - np.clip(x, a, b), y) <= w / 2
    is_wide = capsule(-far - 9, 0, wide) | capsule(gap, gap + far + 9, wide)
    m = is_wide | capsule(wide / 2, wide / 2 + L, neck)
    ids = np.full(m.shape, -1)
    ids[m] = np.arange(m.sum())
    pairs = [(a[k], b[k]) for a, b in ((ids[:, :-1], ids[:, 1:]), (ids[:-1], ids[1:])) for k in [(a >= 0) & (b >= 0)]]
    ia, ib = np.concatenate([a for a, _ in pairs]), np.concatenate([b for _, b in pairs])
    n = int(m.sum())

    def solve(g, own, rhs):
        d = np.bincount(ia, minlength=n) * g + np.bincount(ib, minlength=n) * g + own
        return _sheet_by_sheet(d, ia, ib, np.full(len(ia), g), rhs[:, None])[:, 0]
    s, k = T_MM * 1e-3 / RHO, K_CU * T_MM * 1e-3
    first, last = ids[:, 0], ids[:, -1]
    out, into = np.zeros(n), np.zeros(n)
    out[last], into[first] = 2 * s, amps / 2 / len(first)
    v = solve(s, out, into)
    heat = np.bincount(ia, (v[ia] - v[ib]) ** 2 * s / 2, n) + np.bincount(ib, (v[ia] - v[ib]) ** 2 * s / 2, n)

    def lose(w):
        return ipc2221_current_a(w * T_MM / MIL ** 2, 10) ** 2 * RHO / (w * T_MM * 1e-6) / 10 / (w * 1e-3) * (p * 1e-3) ** 2
    return solve(k, np.where(is_wide[m], lose(wide), lose(neck)), heat).max()


def test_what_passes_is_not_hotter_in_two_dimensions():
    """Heat from a thin track has to spread across the wide one it enters. At the most current that passes, for necks
    from short in very wide copper to long in copper hardly wider, the flat sheet stays within 3 % of the rise allowed."""
    for neck, L, wide in ((0.2, 0.5, 5.0), (0.4, 0.5, 1.5), (0.4, 1.0, 0.8), (0.4, 2.0, 1.2), (0.2, 1.0, 0.4)):
        lim = ipc2221_current_a(neck * T_MM / MIL ** 2, 10)
        lo, hi = 0.0, MOST_OVER * lim
        for _ in range(30):
            amps = (lo + hi) / 2
            worst = max(_chain([(15, wide), (L, neck), (15, wide)], amps)[1].values())
            lo, hi = (amps, hi) if worst <= 10 else (lo, amps)
        assert lo > 1.2 * lim       # it does let a short one carry more
        assert _sheet(neck, L, wide, lo) <= 10.3, (neck, L, wide, lo)


def _board_3d(neck, L, wide, amps, k_xy=0.8, k_z=0.3, air=10.0):
    """The hottest point of a neck L mm long that ends at a pin with nothing beyond, fed by a wide track, on 1.6 mm FR-4 in
    still air with no other copper: the whole board solved in three dimensions, half by symmetry. k_xy and k_z are FR-4's
    W/(m K) along and through it, air what a face loses to the room in W/(m2 K); IPC-2221 isn't in it."""
    from kicad_mcp.checks.copper_check import _sheet_by_sheet

    def out_to(far, step, most=3.0):
        at = [0.0]
        while at[-1] < far:
            at.append(at[-1] + step)
            step = min(step * 1.3, most)
        return np.array(at)
    fine, n = L / max(8, round(L / 0.12)), max(8, round(L / 0.12))
    X = np.concatenate([-out_to(40, 0.1)[:0:-1], np.arange(n) * fine, L + out_to(25, 0.1)]) * 1e-3
    Y = np.concatenate([np.linspace(0, neck / 2, 4), neck / 2 + np.linspace(0, (wide - neck) / 2, 5)[1:], wide / 2 + out_to(25, 0.1)[1:]]) * 1e-3
    dx, dy, nz = np.diff(X), np.diff(Y), 6
    dz, x, y, t = 1.6e-3 / nz, (X[1:] + X[:-1]) / 2, (Y[1:] + Y[:-1]) / 2, T_MM * 1e-3
    half = np.where(x < 0, wide / 2e3, np.where(x < L * 1e-3, neck / 2e3, 0.0))
    cu = y[None, :] < half[:, None]
    at = np.arange(len(x) * len(y) * nz).reshape(len(x), len(y), nz)
    sheet = np.arange(nz) == 0                  # the copper is on the first layer of cells
    gx = dy[None, :, None] * (k_xy * dz + K_CU * t * sheet * (cu[1:] & cu[:-1])[:, :, None]) / np.diff(x)[:, None, None]
    gy = dx[:, None, None] * (k_xy * dz + K_CU * t * sheet * (cu[:, 1:] & cu[:, :-1])[:, :, None]) / np.diff(y)[None, :, None]
    area = dx[:, None] * dy[None, :]
    gz = np.repeat((k_z * area / dz)[:, :, None], nz - 1, axis=2)
    ia = np.concatenate([at[:-1].ravel(), at[:, :-1].ravel(), at[:, :, :-1].ravel()])
    ib = np.concatenate([at[1:].ravel(), at[:, 1:].ravel(), at[:, :, 1:].ravel()])
    g = np.concatenate([gx.ravel(), gy.ravel(), gz.ravel()])
    d = np.bincount(ia, g, at.size) + np.bincount(ib, g, at.size)
    for face in (0, -1):
        d[at[:, :, face].ravel()] += air * area.ravel()
    q = np.zeros(at.shape)
    q[:, :, 0] = np.where(cu, (amps / 2 / np.where(half > 0, half, 1)[:, None] / t) ** 2 * RHO * t * area, 0.0)
    T = _sheet_by_sheet(d, ia, ib, g, q.reshape(-1, 1)).reshape(at.shape)[:, :, 0]
    return T[(x > 0) & (x < L * 1e-3)].max()


def _neck_at_a_pin(neck, L, wide, amps):
    return max(_chain([(40, wide), (L, neck)], amps)[1].values())


def test_what_passes_at_a_pin_is_cool_enough_on_a_whole_board():
    """The first is benchmarks/boards/rover.net: 2 A by 0.45 mm for 1.45 mm to the only supply pin of a DRV8833, 1.5 times
    what IPC-2221 gives that width, behind as much copper as width_beside_pin asks for. Then the most a stretch may carry
    by the sum, short and long, beside copper hardly wider and much wider."""
    wide = width_beside_pin(2.0, 0.8, 0.45, 1.45, T_MM, 10.0, RHO)
    assert 0.8 < wide < 1.1 and _ap(_neck_at_a_pin(0.45, 1.45, wide, 2.0), 10.0, 0.02)
    assert _board_3d(0.45, 1.45, wide, 2.0) <= 10.0
    for neck, L, wide in ((0.45, 1.45, 0.54), (0.4, 1.0, 1.5), (0.25, 0.6, 1.0), (0.4, 6.0, 1.0)):
        lim = ipc2221_current_a(neck * T_MM / MIL ** 2, 10)
        lo, hi = 0.0, MOST_OVER * lim
        for _ in range(20):
            amps = (lo + hi) / 2
            lo, hi = (amps, hi) if _neck_at_a_pin(neck, L, wide, amps) <= 10 else (lo, amps)
        assert lo > lim and _board_3d(neck, L, wide, lo) <= 10.3, (neck, L, wide, lo, _board_3d(neck, L, wide, lo))
    # and what is too long for its ends to cool is too warm there as well, and refused
    assert _board_3d(0.45, 20.0, 0.82, 2.0) > 12 and _neck_at_a_pin(0.45, 20.0, 0.82, 2.0) > 12


def _necked(work, neck_mm, amps, wide=1.5):
    """J1 to J2 over 30 mm of +5V, 1.5 mm wide but for a 0.4 mm stretch neck_mm long in the middle: the 0.4 mm's result."""
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (140, 110)})
    a, z = 125 - neck_mm / 2, 125 + neck_mm / 2
    for x0, x1, w in ((110, a, wide), (a, z, 0.4), (z, 140, wide)):
        add_track(pcb, [[x0, 110], [x1, 110]], width_mm=w, layer="F.Cu", net="+5V")
    add_track(pcb, [[110, 112.54], [140, 112.54]], width_mm=2.0, layer="B.Cu", net="GND")
    res = _C().check_copper(pcb, _intent({"drop_max": 0.05}, {"+5V": {"J2": amps}}, feeds={"+5V": "J1"}))
    return res, _worst(res, "track_current", "+5V")


def test_a_thin_stretch_passes_while_its_ends_keep_it_cool_and_no_longer(work):
    """0.4 mm in the middle of 1.5 mm takes 1.23 A for a long track. At 1.6 A a stretch of 1 mm stays within the 10 C, one
    of 12 mm doesn't; past twice its own figure even the short one fails, and so it does where the copper at its ends is
    too thin itself."""
    for neck, amps, passes in ((1.0, 1.6, True), (12.0, 1.6, False), (1.0, 2.6, False), (1.0, 1.2, True), (12.0, 1.2, True)):
        res, f = _necked(work, neck, amps)
        assert f["ok"] is passes and res["passed"] is passes, (neck, amps, f)
        assert ("for a long one" in f["formula"]) is (passes and amps > f["limit"]), f
    res, f = _necked(work, 1.0, 1.6, wide=0.5)
    assert not f["ok"] and not res["passed"], f


def test_copper_drawn_over_itself_cools_nothing(work):
    """The wide ends drawn six times more, whole and in part: the same copper, so the same verdict as once."""
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (140, 110)})
    for x0, x1, w in ((110, 121, 0.7), (121, 129, 0.4), (129, 140, 0.7)):
        add_track(pcb, [[x0, 110], [x1, 110]], width_mm=w, layer="F.Cu", net="+5V")
    add_track(pcb, [[110, 112.54], [140, 112.54]], width_mm=2.0, layer="B.Cu", net="GND")
    it = _intent({"drop_max": 0.05}, {"+5V": {"J2": 1.6}}, feeds={"+5V": "J1"})
    once = _worst(_C().check_copper(pcb, it), "track_current", "+5V")
    assert not once["ok"]
    for _ in range(6):
        for x0, x1 in ((110, 121), (129, 140), (110, 115), (118, 121)):
            add_track(pcb, [[x0, 110], [x1, 110]], width_mm=0.7, layer="F.Cu", net="+5V")
    for f in [x for x in _C().check_copper(pcb, it)["findings"] if x["net"] == "+5V" and x["check"] == "track_current"]:
        assert not f["ok"] and _ap(f["value"], 1.6) and _ap(f["limit"], once["limit"]), f


def test_a_via_is_judged_by_its_tracks_as_measured(work):
    """Brooks and Adam (Signal Integrity Journal, Nov 2019): one 10 mil via, 1 oz plated, in a 6 in track of 27 or 200 mil,
    half on each side of a 60 mil board, copper 2.1 and 2.9 mil. The sum must never put the via cooler than they
    measured it, nor much hotter. (Ambient isn't given: 20 to 25 C.)"""
    mil = 0.0254
    for w, amps, track_c, via_c in ((27, 4.75, 66, 64.5), (27, 6.65, 114, 109), (200, 4.75, 30.5, 31.5), (200, 8.55, 40.5, 44.5)):
        for room in (20, 25):
            N, rise = _Net(), track_c - room
            rho = CA.RHO_CU * (1 + CA.ALPHA_CU * (track_c - 20))
            a, b, c, d = (N.node() for _ in range(4))
            for u, v, t in ((a, b, 2.1 * mil), (c, d, 2.9 * mil)):      # each loses what made its measured rise
                N.add(u, v, rho * 76.2 / (w * mil * t) * 1e3, {"check": "track_current", "w": w * mil, "t": t, "limit": amps})
            limit = CA.via_current_a(10 * mil, 0.035, rise)
            N.add(b, c, rho * 60 * mil / CA.via_barrel_area_mm2(10 * mil, 0.035) * 1e3, {"check": "via_current", "limit": limit})
            got = rises(N, dict.fromkeys(range(3), amps), rho, rise)[2]
            assert via_c - room <= got <= (via_c - room) * 1.35, (w, amps, room, got)
            assert amps > 1.2 * limit                       # all of them over what IPC-2221 gives the barrel
    # on a board: 1.8 A through a 0.3 mm hole between wide tracks passes, between tracks too thin themselves it doesn't
    for wide, amps, passes in ((2.0, 1.8, True), (0.6, 1.8, False), (3.0, 3.6, False)):
        sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (140, 110)})
        add_track(pcb, [[110, 110], [125, 110]], width_mm=wide, layer="F.Cu", net="+5V")
        add_via(pcb, 125, 110, net="+5V", size_mm=0.6, drill_mm=0.3)
        add_track(pcb, [[125, 110], [140, 110]], width_mm=wide, layer="B.Cu", net="+5V")
        add_track(pcb, [[110, 114], [140, 114]], width_mm=3.0, layer="F.Cu", net="GND")
        for x in (110, 140):
            add_track(pcb, [[x, 112.54], [x, 114]], width_mm=1.6, layer="F.Cu", net="GND")
        res = _C().check_copper(pcb, _intent({"drop_max": 0.05}, {"+5V": {"J2": amps}}, feeds={"+5V": "J1"}))
        f = _worst(res, "via_current", "+5V")
        assert f["value"] > f["limit"] and f["ok"] is passes, (wide, amps, f)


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


def test_the_solver_gives_what_solving_the_whole_at_once_gives():
    """The network is solved group by group. Copper is uneven: plane cells beside thin tracks, parts of the net joined by the
    feed alone, two tracks between the same two points, single nodes. Same volts as numpy's solution of the whole matrix."""
    from kicad_mcp.checks import copper_check as K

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
        N.add(lone, ref, 0.3)
        N.add(cells[0][0], cells[0][1], 2e-3)
        cols = [{last: -1.0, lone: 2.0}, {cells[1][1]: 1.0}]
        row, got, *_ = K._solve(N, [ref], cols)
        G, amps = np.zeros((len(row) + 1,) * 2), np.zeros((len(row) + 1, len(cols)))       # the last row: the reference
        for u, v, ohm, _ in N.res:
            i, j = row.get(u, -1), row.get(v, -1)
            G[[i, j, i, j], [i, j, j, i]] += np.array([1, 1, -1, -1]) / ohm
        for k, col in enumerate(cols):
            for node, a in col.items():
                amps[row[node], k] = a
        want = np.linalg.solve(G[:-1, :-1], amps[:-1])
        assert np.abs(got - want).max() <= 1e-7 * np.abs(want).max(), np.abs(got - want).max()
    P.for_all(gen, check, seeds=range(25))


def test_an_output_connector_is_not_taken_for_a_second_supply(work):
    """J1 (+5V) feeds a load switch, the switch a net VSW, VSW the connector J2 with 5 A on it. Nobody said where power
    comes in, and J2 is alone on VSW. Taken for a supply, its own load vanished: 0 A in every track and a pass."""
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2", "VSW")], {"J1": (110, 110), "J2": (140, 110)})
    for y, layer, net in ((110, "F.Cu", "+5V"), (112.54, "B.Cu", "GND")):
        add_track(pcb, [[110, y], [140 if net == "GND" else 125, y]], width_mm=0.2, layer=layer, net=net)
    rails = {"+5V": {"nom": 5, "min": 4.75, "max": 5.25}, "VSW": {"nom": 5, "min": 4.7, "max": 5.25}}
    for more, passes in (({}, False), ({"sources": ["+5V", "VSW"]}, False), ({"copper": {"feeds": {"VSW": "J2", "+5V": "J1"}}}, False)):
        it = {"rails": rails, "loads": {"VSW": {"J2": 5.0}}, **more}
        res = _C().check_copper(sch, it)
        assert res["passed"] is passes and any("VSW" in n["net"] or "VSW" in n["why"] for n in res["needs"]), (more, res["needs"])


def test_each_ground_net_goes_back_by_a_connector_that_is_on_it(work):
    """Two supplies whose grounds are two nets: each is solved against its own connector, not both against the first."""
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2", "+12V", "GNDA"), _hdr("J3"), _hdr("J4", "+12V", "GNDA")],
                     {"J1": (105, 110), "J3": (120, 110), "J4": (135, 110), "J2": (150, 110)})
    for x, up, down in ((105, "+5V", "GND"), (135, "+12V", "GNDA")):
        add_track(pcb, [[x, 110], [x + 15, 110]], width_mm=2.0, layer="F.Cu", net=up)
        add_track(pcb, [[x, 112.54], [x + 15, 112.54]], width_mm=2.0, layer="B.Cu", net=down)
    it = _intent({"drop_max": 0.05}, {"+5V": {"J3": 1.0}, "+12V": {"J4": 2.0}}, feeds={"+5V": "J1", "+12V": "J2"},
                 rails={"+5V": {"nom": 5, "min": 4.75, "max": 5.25}, "+12V": {"nom": 12, "min": 11, "max": 13}})
    res = _C().check_copper(sch, it)
    assert res["passed"], (res["needs"], [f for f in res["findings"] if not f["ok"]])
    assert _ap(_worst(res, "track_current", "GND")["value"], 1.0) and _ap(_worst(res, "track_current", "GNDA")["value"], 2.0)
