"""The built-in router's repair stage finds a fix that needs a chain of moves (A displaces B, B displaces C),
and a chain it cannot finish leaves the board exactly as it was.

Before the chained rip-up, the only rip-up rung was one level deep and all-or-nothing: a rip was kept only if
every victim found a free way at once. On dense boards the victims mostly had none (NodeX-F407: most rips rolled
back with "victim cannot be re-routed: exhausted"), so connections stayed open that a second move would have
freed. These tests run the repair code on a small model of a channel (slots a connection can take), so the
rule is checked apart from the geometry: on main they fail, because there is no chained rip-up there.
"""
from __future__ import annotations

from contextlib import contextmanager
from unittest import mock
from dataclasses import dataclass
from types import SimpleNamespace

from kicad_mcp._copper.pcb.v2 import repair as R
from kicad_mcp._copper.pcb.core import ripup, way
from kicad_mcp._copper.pcb.core.types import Budget, Others


class _State:
    """A RouteState with what the repair code uses: pieces, status, nested transactions, a score."""

    def __init__(self, n):
        self._pieces = {}          # id -> piece
        self._status = {i: "todo" for i in range(n)}
        self._stack = []
        self._next = 1

    def add(self, conn, net, slot):
        p = SimpleNamespace(id=self._next, conn=conn, net=net, slot=slot, protected=False, stage="detail")
        self._pieces[p.id] = p
        self._next += 1
        self._status[conn] = "routed"

    def pieces(self, conn=None):
        return [p for p in self._pieces.values() if conn is None or p.conn == conn]

    def remove(self, pid):
        self._pieces.pop(pid)

    def status(self, idx):
        return self._status[idx]

    def set_status(self, idx, st, fail=None):
        self._status[idx] = st

    def connected(self, idx, loose=False):
        return any(p.conn == idx for p in self._pieces.values())

    def begin(self):
        self._stack.append((dict(self._pieces), dict(self._status), self._next))
        return len(self._stack)

    def commit(self, tok):
        del self._stack[tok - 1:]

    def rollback(self, tok):
        self._pieces, self._status, self._next = self._stack[tok - 1]
        self._pieces, self._status = dict(self._pieces), dict(self._status)
        del self._stack[tok - 1:]

    def score(self):
        return (sum(1 for s in self._status.values() if s != "routed"),)

    def layout(self):
        return sorted((p.conn, p.slot) for p in self._pieces.values())


@dataclass(frozen=True)
class _Corridor:
    layers: tuple = ()
    layer_seq: tuple = ()


def _world(allowed: dict, placed: dict, *, lifted: dict | None = None, cost: int = 10):
    """allowed: conn -> the ways it may run, best first, each a slot or a tuple of slots it needs at once;
    placed: conn -> the way it holds at the start; lifted: conn -> more ways once its layer assignment is lifted
    (those connections get a corridor with layers); cost: work units one search charges."""
    ways = {c: [w if isinstance(w, tuple) else (w,) for w in ws] for c, ws in allowed.items()}
    more = {c: [w if isinstance(w, tuple) else (w,) for w in ws] for c, ws in (lifted or {}).items()}
    state = _State(len(allowed))
    conns = [SimpleNamespace(idx=i, rank=0, width=0.2, net=f"N{i}", a=None, b=None) for i in sorted(allowed)]
    for c, w in placed.items():
        for slot in (w if isinstance(w, tuple) else (w,)):
            state.add(c, f"N{c}", slot)
    corridors = {c: _Corridor(layers=("F.Cu",)) for c in more}
    ctx = SimpleNamespace(conns=conns, history={}, state=state, corridors=corridors, x=None, others=Others(),
                          board=SimpleNamespace())

    def route_conn(ctx, conn, budget, soft_cost=None, **kw):
        budget.charge(cost)
        held = {p.slot: p for p in state.pieces()}
        cor = ctx.corridors.get(conn.idx)
        options = ways[conn.idx] + (more.get(conn.idx, []) if cor is not None and not cor.layers else [])
        for w in options:
            if not any(s in held for s in w):
                for s in w:
                    state.add(conn.idx, conn.net, s)
                return {"ok": True, "pieces": [], "crossed": {}}
        if soft_cost is not None:          # a soft search adds nothing and names what it would cross
            hits = [[held[s] for s in w if s in held] for w in options]
            hits = [h for h in hits if all(soft_cost(p) is not None for p in h)]
            if hits:                       # the cheapest, the first of several as cheap
                return {"ok": True, "pieces": [], "crossed": {p.conn: 1 for p in min(hits, key=lambda h: sum(map(soft_cost, h)))}}
        return {"ok": False, "pieces": [], "crossed": {}, "fail": {"reason": "exhausted"}}

    return ctx, SimpleNamespace(route_conn=route_conn, STUB=False)


@contextmanager
def _patched(detail, **consts):
    """The core's search replaced by the model, and every routed piece rippable."""
    def soft_table(ctx, conn, protected_ok, hard=frozenset()):
        return {p.id: 1.0 for p in ctx.state.pieces() if p.net != conn.net and p.conn not in hard}

    new = [(way, "route_conn", lambda *a, **k: detail.route_conn(*a, **k)), (ripup, "soft_table", soft_table), (R, "_soft_table", soft_table),
           (R, "_dep", lambda name: detail if name == "detail" else None), (R, "_bump", lambda *a, **k: None),
           *((R if hasattr(R, k) else ripup, k, v) for k, v in consts.items())]
    saved = [(where, k, getattr(where, k)) for where, k, _ in new]
    for where, k, v in new:
        setattr(where, k, v)
    try:
        yield
    finally:
        for where, k, v in saved:
            setattr(where, k, v)


def test_a_fix_two_moves_deep_is_found():
    """Mistake caught: rip-up that lets only the stuck connection rip (one level), so B, displaced by A, cannot
    displace C and A stays open, though slot 3 is free."""
    ctx, detail = _world({0: [1], 1: [1, 2], 2: [2, 3]}, {1: 1, 2: 2})
    with _patched(detail):
        out = R.negotiate(ctx, [ctx.conns[0]], Budget(10_000_000))
    assert out["routed"] == [0], out
    assert ctx.state.layout() == [(0, 1), (1, 2), (2, 3)]
    assert ctx.state.score() == (0,)


def test_one_level_of_rip_up_cannot_free_that_channel():
    """The same channel with the chain cut to one level (the old rung's limit) stays as it was: this is the
    failure the chained rip-up removes, and it shows the model is not solvable by a single rip."""
    ctx, detail = _world({0: [1], 1: [1, 2], 2: [2, 3]}, {1: 1, 2: 2})
    before = ctx.state.layout()
    with _patched(detail, NEG_DEPTH=1):
        out = R.negotiate(ctx, [ctx.conns[0]], Budget(10_000_000))
    assert out["routed"] == [] and out["accepted"] == 0, out
    assert ctx.state.layout() == before


def test_a_chain_that_cannot_finish_leaves_the_board_unchanged():
    """Mistake caught: keeping a half-done chain (A routed, B ripped and left open), which trades one open
    connection for another, or losing B's copper on rollback."""
    ctx, detail = _world({0: [1], 1: [1]}, {1: 1})
    before = ctx.state.layout()
    with _patched(detail):
        out = R.negotiate(ctx, [ctx.conns[0]], Budget(10_000_000))
    assert out["routed"] == [], out
    assert ctx.state.layout() == before
    assert ctx.state.status(1) == "routed" and ctx.state.status(0) != "routed"


def test_a_displaced_connection_never_moves_the_one_being_repaired():
    """Mistake caught: B, displaced by A, rips A back out of slot 1 (both could use either slot) instead of moving
    C to its free slot."""
    ctx, detail = _world({0: [1, 2], 1: [1, 2], 2: [2, 3]}, {1: 1, 2: 2})
    seen = []
    real = detail.route_conn

    def spy(ctx_, conn, budget, soft_cost=None, **kw):
        r = real(ctx_, conn, budget, soft_cost=soft_cost, **kw)
        if soft_cost is not None:
            seen.append((conn.idx, sorted(r["crossed"])))
        return r

    detail.route_conn = spy
    with _patched(detail):
        out = R.negotiate(ctx, [ctx.conns[0]], Budget(10_000_000))
    assert out["routed"] == [0], out
    assert all(0 not in crossed for who, crossed in seen if who != 0), seen
    assert ctx.state.score() == (0,)


def test_a_chain_that_fails_late_puts_back_what_it_moved_early():
    """Mistake caught: a rolled-back chain that leaves an earlier victim's lifted layer assignment (or its new
    place) behind. B gets out of the way only with its layers lifted; X then has nowhere to go, so the chain is
    undone, and B must be back in its slot with the same corridor it had."""
    ctx, detail = _world({0: [(1, 2)], 1: [1], 2: [2]}, {1: 1, 2: 2}, lifted={1: [4]})
    before, cor = ctx.state.layout(), ctx.corridors[1]
    with _patched(detail):
        out = R.negotiate(ctx, [ctx.conns[0]], Budget(10_000_000))
        log = R.memory(ctx).log
    assert out["routed"] == [] and out["tried"] >= 1, out
    assert any(e["step"] == "negotiate" and e.get("moved") == [1, 2] for e in log), log
    assert ctx.state.layout() == before
    assert ctx.corridors[1] is cor
    assert [ctx.state.status(i) for i in range(3)] == ["todo", "routed", "routed"]


def test_the_time_budget_bounds_the_work():
    """Mistake caught: a chain that runs on past its share of the budget, or that is kept half done when the
    budget runs out. Each search costs 150 000 units here and the share is 400 000: the chain needs more."""
    ctx, detail = _world({0: [1], 1: [1, 2], 2: [2, 3]}, {1: 1, 2: 2}, cost=150_000)
    before = ctx.state.layout()
    budget = Budget(R.NEG_TRY_MIN)
    with _patched(detail):
        out = R.negotiate(ctx, [ctx.conns[0]], budget)
        mem = R.memory(ctx)
    assert out["routed"] == [] and out["tried"] == 1, out
    assert ctx.state.layout() == before
    assert budget.used <= budget.total + 150_000
    assert 0 in mem.starved                     # reported as cut short by the budget, not as impossible


def test_too_little_budget_tries_nothing():
    """Mistake caught: a chain started with less than one connection's minimum share (its soft search would be
    starved and find nothing, at the cost of the work spent)."""
    ctx, detail = _world({0: [1], 1: [1, 2], 2: [2, 3]}, {1: 1, 2: 2})
    with _patched(detail):
        out = R.negotiate(ctx, [ctx.conns[0]], Budget(R.NEG_TRY_MIN - 1))
    assert out["tried"] == 0 and out["routed"] == []


def test_the_min_cut_rung_keeps_a_rip_whose_victim_moves_one_more():
    """Mistake caught: the min-cut rung undoing a rip because its victim B finds no free slot, when B could move
    C to a free one. Before, that rung only ran B's own search; the chained rip-up got just what the rungs left
    of the budget, which at the default 2 minutes is nothing, so the fix never ran."""
    ctx, detail = _world({0: [1], 1: [1, 2], 2: [2, 3]}, {1: 1, 2: 2})
    with _patched(detail):
        ok = R.mincut_rip(ctx, ctx.conns[0], Budget(10_000_000), set())
    assert ok
    assert ctx.state.layout() == [(0, 1), (1, 2), (2, 3)]


def test_without_chained_victims_the_min_cut_rung_gives_that_rip_up():
    """The same channel with victims kept to their own search (``CHAIN_VICTIMS`` off, the rung as it
    was): the rip is undone and the board is as it was."""
    ctx, detail = _world({0: [1], 1: [1, 2], 2: [2, 3]}, {1: 1, 2: 2})
    before = ctx.state.layout()
    with _patched(detail, CHAIN_VICTIMS=False):
        ok = R.mincut_rip(ctx, ctx.conns[0], Budget(10_000_000), set())
    assert not ok
    assert ctx.state.layout() == before


def test_a_victim_that_needed_a_chain_is_the_wall_for_the_next_cut():
    """Mistake caught: after a cut fails, blaming the victim that failed last instead of the first one that found
    no free way. A can use slots 1+2, 1+3 or 5. B (slot 1) gets out of the way only by moving E; C (slot 2) cannot
    move at all. B is what makes the 1+2 and 1+3 cuts costly, so the next cut must avoid B and take slot 5, whose
    holder F just moves. Blaming C sent the rung to 1+3, chaining B again: on the openair board at a 90-100 s
    budget that spent what the right cut needed and left a connection open that main routes."""
    ctx, detail = _world({0: [(1, 2), (1, 3), 5], 1: [1, 4], 2: [2], 3: [3, 7], 4: [4, 6], 5: [5, 8]},
                         {1: 1, 2: 2, 3: 3, 4: 4, 5: 5})
    with _patched(detail):
        ok = R.mincut_rip(ctx, ctx.conns[0], Budget(10_000_000), set())
    assert ok
    assert ctx.state.layout() == [(0, 5), (1, 1), (2, 2), (3, 3), (4, 4), (5, 8)]


def test_a_victim_never_moves_another_victim_of_the_same_rip():
    """Mistake caught: one victim ripping another victim of the same cut that was already put back. A needs
    slots 1 and 2, held by B and X. X is put back first, in slot 5. B's cheapest way is then through X (slot 5),
    the next through D (slot 4), and D can move to slot 6: B must move D, not X."""
    ctx, detail = _world({0: [(1, 2)], 1: [2, 5], 2: [1, 5, 4], 3: [4, 6]}, {1: 2, 2: 1, 3: 4})
    seen, chaining = [], [False]
    real, real_displace = detail.route_conn, R._displace

    def spy(ctx_, conn, budget, soft_cost=None, **kw):
        r = real(ctx_, conn, budget, soft_cost=soft_cost, **kw)
        if soft_cost is not None and chaining[0]:
            seen.append((conn.idx, sorted(r["crossed"])))
        return r

    def displace(*a, **kw):                     # the searches of a victim's chain (not the plain pass's diagnosis)
        chaining[0] = True
        try:
            return real_displace(*a, **kw)
        finally:
            chaining[0] = False

    detail.route_conn = spy
    with _patched(detail), mock.patch.object(R, "_displace", displace):
        ok = R.mincut_rip(ctx, ctx.conns[0], Budget(10_000_000), set())
    assert ok
    assert (2, [3]) in seen and (2, [1]) not in seen, seen
    assert ctx.state.layout() == [(0, 1), (0, 2), (1, 5), (2, 4), (3, 6)]


def test_a_victim_chain_that_fails_leaves_the_board_and_its_findings_as_they_were():
    """Mistake caught: a min-cut rip whose victim chain fails half way (B moved C, then C had nowhere to go)
    leaving C ripped, B in C's slot or B's corridor lifted, or recording the channel B fights from that
    half-done board (C would be missing from the connections B contests, which the permutation rung uses)."""
    ctx, detail = _world({0: [1], 1: [1, 2], 2: [2], 3: [5]}, {1: 1, 2: 2, 3: 5}, lifted={1: [5]})
    before, cor = ctx.state.layout(), ctx.corridors[1]
    with _patched(detail):
        ok = R.mincut_rip(ctx, ctx.conns[0], Budget(10_000_000), set())
        mem = R.memory(ctx)
    assert not ok
    assert ctx.state.layout() == before
    assert ctx.corridors[1] is cor
    assert [ctx.state.status(i) for i in range(4)] == ["todo", "routed", "routed", "routed"]
    assert mem.contested.get(0) == [1, 2], mem.contested
    assert mem.chain == {"rips": set(), "ripped": {}}
