"""The router's compiled search (core/astar.c) is the Python search, only faster: the same path, the same count of visited
cells, the same answer where there is no way. A difference would make a board depend on whether its computer has a C compiler."""
from __future__ import annotations

import random
import time
from array import array
from types import SimpleNamespace

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp._copper.pcb.core import native
from kicad_mcp._copper.pcb.core.grid import Grid
from kicad_mcp._copper.pcb.core import search as S2, window
from kicad_mcp._copper.pcb.core.types import Budget
from kicad_mcp._copper.pcb.core.window import MASKED

pytestmark = pytest.mark.skipif(native.lib() is None, reason="no C compiler here")
TURN = S2.turn_table(0.7)


def _case(rng, layers=3, side=6.0):
    """A window of random obstacles: static ones, routed pieces of other nets with prices, a cost field, a masked corner."""
    g = Grid((0, 0, side, side), 0.1, layers)
    G, W, H = g.G, g.W, g.H
    n_t = G * layers
    cm = SimpleNamespace(S=array("i", [0]) * n_t, SV=array("i", [0]) * G)
    owner, vowner = array("i", [0]) * n_t, array("i", [0]) * G
    for l in range(layers):
        for i in range(G):
            x, y = i % W, i // W
            if x in (0, W - 1) or y in (0, H - 1):
                cm.S[l * G + i] = MASKED if rng.random() < 0.3 else -1
                cm.SV[i] = -1
    cm.occ, cm.vocc = array("i", cm.S), array("i", cm.SV)
    for k in range(70):
        l, x, y = rng.randrange(layers), rng.randrange(1, W - 8), rng.randrange(1, H - 8)
        net = rng.choice((-1, 1, 2, 3, 4, 5))
        for dy in range(rng.randrange(1, 7)):
            for dx in range(rng.randrange(1, 7)):
                i = (y + dy) * W + x + dx
                if net < 0 or k % 7 == 0:
                    cm.S[l * G + i] = net
                    cm.SV[i] = net
                else:
                    owner[l * G + i] = vowner[i] = k + 1
                cm.occ[l * G + i] = net
                cm.vocc[i] = net if cm.vocc[i] in (0, net) else -1
    cmul = array("f", [rng.choice((1.0, 1.0, 1.3, 3.0, -1.0 if rng.random() < 0.05 else 1.0)) for _ in range(n_t)])
    hist = array("f", [rng.choice((0.0, 0.0, 0.8)) for _ in range(n_t)])
    free = [s for s in range(n_t) if cm.S[s] == 0]
    moves = tuple(S2.layer_moves(W, G, l, 1.0, 1.0 + 0.2 * l, 1.1) for l in range(layers))
    win = SimpleNamespace(grid=g, cm=cm, layers=tuple(range(layers)), lidx={l: l for l in range(layers)}, owner=owner, vowner=vowner,
                          stamps=(), vstamps=(), pitch=0.1)
    return win, cmul, hist, free, moves


def _both(monkeypatch, do):
    out = [do()]
    with monkeypatch.context() as m:
        m.setattr(native, "lib", lambda: None)
        out.append(do())
    return out


def test_the_window_search_is_the_same_and_much_faster(monkeypatch):
    rng, ok, times = random.Random(3), 0, [0.0, 0.0]
    for n in range(60):
        win, cmul, hist, free, moves = _case(rng, side=12.0 if n % 6 == 0 else 6.0)
        src = {s: rng.random() for s in rng.sample(free, 3)}
        tgt = set(rng.sample(free, rng.choice((1, 4, 20))))
        soft = (None, 6.0, {k: 0.5 * k for k in range(1, 60)}, {None: 9.0, 3: None, 4: 1.0})[n % 4]
        kw = dict(turn=TURN, via_cost=None if n % 10 == 0 else 7.0, layers_ok=(0, 1, 2), cmul=cmul if n % 2 else None,
                  hist=hist if n % 5 else None, soft_cost=soft, limit=rng.choice((300, 10 ** 6)), moves=moves, wall=0.125 if n % 3 == 1 else 0.0)

        def do():
            h = None if n % 7 == 0 else S2.heuristic(win, tgt, 1.05)
            t0 = time.perf_counter()
            return S2.search(win, 1, src, tgt, h=h, budget=Budget(10 ** 7), **kw), time.perf_counter() - t0
        (a, ta), (b, tb) = _both(monkeypatch, do)
        assert a == b, n
        times = [times[0] + ta, times[1] + tb]
        ok += a[0] is not None
    assert 15 < ok < 55 and times[0] * 5 < times[1], (ok, times)


def test_the_look_ahead_changes_no_price():
    """What the rest of a way costs is asked back from the targets, toward the sources first: the way found is as cheap as without it, for less looking.
    (Bends are free here: a cell keeps one way in, so what they add can hang on the order.)"""
    rng, looked, found = random.Random(11), [0, 0], 0
    for n in range(40):
        win, cmul, hist, free, moves = _case(rng, side=8.0)
        src = {s: 0.0 for s in rng.sample(free, 3)}
        tgt = set(rng.sample(free, rng.choice((1, 4, 20))))
        got = []
        for k, wall in enumerate((0.0, 0.125)):
            path, info = S2.search(win, 1, src, tgt, h=None, budget=Budget(10 ** 7), turn=S2.turn_table(0.0), via_cost=7.0, layers_ok=(0, 1, 2), cmul=cmul if n % 2 else None,
                                   hist=hist if n % 5 else None, soft_cost=(6.0, {p: 0.5 * p for p in range(1, 60)})[n % 2], limit=10 ** 6, moves=moves, wall=wall)
            got.append(path and round(win.grid.gs[path[-1]], 6))
            looked[k] += info["expanded"]
        assert got[0] == got[1], n
        found += got[0] is not None
    assert found > 15 and looked[1] * 5 < looked[0], (found, looked)


def test_the_rows_of_cells_under_a_shape_are_the_same():
    """Tracks at any angle, vias, pads, grown or shrunk, also over the window's edge."""
    rng, g, seen = random.Random(7), Grid((100.03, 50.01, 108, 57), 0.05, 1), 0
    import math
    for n in range(600):
        a = rng.choice((0, 90, 180, 45, rng.uniform(0, 360))) * math.pi / 180
        w, h, r = rng.choice(((0, 0, 0.3), (rng.random(), 0, 0.1), (0, rng.random(), 0.1), (0.5, 0.2, 0), (0.4, 0.3, 0.1)))
        s = SimpleNamespace(kind="box", g=(rng.uniform(99, 109), rng.uniform(49, 58), math.cos(a), math.sin(a), w, h, r))
        grow = rng.choice((0.0, 0.11, 0.3, -0.05, -0.35))
        rows = native.rows(g, s, grow)
        if rows is None:
            continue
        seen += 1
        assert list(zip(rows[::3], rows[1::3], rows[2::3])) == list(g.shape_spans(s, grow)), (s.g, grow)
    assert seen > 400


def test_marking_closes_the_rows_cells_and_names_the_piece():
    cells, owner = array("i", [0]) * 100, array("i", [0]) * 100
    native.mark(cells, 0, 10, array("i", [2, 3, 5, 3, 4, 4]), owner=owner, piece=9)
    assert [i for i, v in enumerate(cells) if v == -1] == [i for i, v in enumerate(owner) if v == 9] == [23, 24, 25, 34]


def test_cells_shared_by_two_pieces_are_the_same():
    """Where copper may be crossed, a cell belongs to the first piece on it, and ``on_cells`` names every one of them."""
    rng, W, G = random.Random(5), 60, 3600
    maps, stamps, on = [(array("i", bytes(4 * G)), array("i", bytes(4 * G))) for _ in range(2)], [], {}
    for piece in range(1, 40):
        y0, x = rng.randrange(50), rng.randrange(40)
        flat = array("i", [v for y in range(y0, y0 + rng.randrange(1, 9)) for v in (y, x, x + rng.randrange(19))])
        rows = [tuple(flat[i:i + 3]) for i in range(0, len(flat), 3)]
        for (occ, owner), spans in zip(maps, (flat, rows)):
            window._stamp_owner(occ, owner, True, 0, W, spans, piece, array("i", [-1]) * W)
        stamps.append((0, flat, piece))
        for y, a, b in rows:
            for i in range(y * W + a, y * W + b + 1):
                on.setdefault(i, []).append(piece)
    assert maps[0] == maps[1] and {i: v[0] for i, v in on.items()} == {i: v for i, v in enumerate(maps[0][1]) if v}
    assert window.on_cells(stamps, W, range(G)) == on and any(len(v) > 2 for v in on.values())


def test_a_route_is_the_same_with_and_without_a_compiler(board, monkeypatch):
    """The whole of route_board, on a small board: every track and via."""
    from pathlib import Path
    from test_ground_vias import PLAN, _parts
    from kicad_mcp.app import forget, load
    from kicad_mcp.pcb.guided_route import route_board
    _parts(board)
    start = Path(board).read_bytes()

    def do():
        Path(board).write_bytes(start)
        forget(board)
        route_board(board, plan=PLAN)
        return sorted((t.GetNetname(), t.GetLayer(), t.GetStart().x, t.GetStart().y, t.GetEnd().x, t.GetEnd().y)
                      for t in load(board).GetTracks())
    a, b = _both(monkeypatch, do)
    assert a == b and len(a) > 20
