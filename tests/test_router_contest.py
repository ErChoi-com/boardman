"""The rip-up over the whole board at rising prices (core/ripup.py, contest), which keeps the best board it saw.

What it replaced kept a change only if it left no more open than before, and followed a chain of displacements three deep: on the FPGA computer
(601 connections) that stopped with 45 to 75 open. Here on a small model of a channel, slots a connection can take, so the rule is checked
apart from the geometry."""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from kicad_mcp._copper.pcb.core import ripup, way
from kicad_mcp._copper.pcb.core.types import Budget, Others

END = SimpleNamespace(pad="U1.1", cluster=1, layers=(0,))


class _State:
    """A RouteState with what the rip-up uses: pieces, status, nested transactions, a score."""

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

    def fail(self, idx):
        return None

    def connected(self, idx, loose=False):
        return any(p.conn == idx for p in self._pieces.values())

    def begin(self):
        self._stack.append((dict(self._pieces), dict(self._status), self._next))
        return len(self._stack)

    def piece(self, pid):
        return self._pieces[pid]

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


def _world(allowed: dict, placed: dict, *, cost: int = 10):
    """allowed: conn -> the ways it may run, best first, each a slot or a tuple of slots it needs at once;
    placed: conn -> the way it holds at the start; cost: work units one search charges."""
    ways = {c: [w if isinstance(w, tuple) else (w,) for w in ws] for c, ws in allowed.items()}
    state = _State(len(allowed))
    conns = [SimpleNamespace(idx=i, rank=0, width=0.2, net=f"N{i}", a=None, b=None) for i in sorted(allowed)]
    for c, w in placed.items():
        for slot in (w if isinstance(w, tuple) else (w,)):
            state.add(c, f"N{c}", slot)
    ctx = SimpleNamespace(conns=conns, history={}, state=state, x=None, others=Others(),
                          board=SimpleNamespace(bbox=(0, 0, 0, 0)))

    def route_conn(ctx, conn, budget, soft_cost=None, **kw):
        budget.charge(cost)
        held = {p.slot: p for p in state.pieces()}
        options = ways[conn.idx]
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
    def soft_table(ctx, conn):
        return {p.id: 1.0 for p in ctx.state.pieces() if p.net != conn.net}

    new = [(way, "route_conn", lambda *a, **k: detail.route_conn(*a, **k)), (ripup, "soft_table", soft_table),
           *((ripup, k, v) for k, v in consts.items())]
    saved = [(where, k, getattr(where, k)) for where, k, _ in new]
    for where, k, v in new:
        setattr(where, k, v)
    try:
        yield
    finally:
        for where, k, v in saved:
            setattr(where, k, v)


def _contest(allowed, placed, units=10_000_000, **consts):
    ctx, detail = _world(allowed, placed)
    for c in ctx.conns:
        c.a = c.b = END
    ctx.cfg = SimpleNamespace(effort=1.0)
    with _patched(detail, **consts):
        rep = ripup.contest(ctx, Budget(units))
    return ctx, rep.data


@pytest.fixture(autouse=True)
def _rules(monkeypatch):
    """These boards have no copper rules to take the size of a spot from."""
    monkeypatch.setattr(ripup, "lane", lambda ctx: 0.5)


def test_a_shift_of_a_whole_channel_is_found():
    """Eight in a row, each in the next one's first choice, and only the last has a free place beside it."""
    allowed = {0: [1]} | {k: [k, k + 1] for k in range(1, 8)}
    placed = {k: k for k in range(1, 8)}
    ctx, out = _contest(allowed, placed)
    assert (out["before"], out["after"]) == (1, 0) and ctx.state.score() == (0,)


def test_who_has_another_way_ends_up_taking_it():
    """0 and 1 both want slot 1 most. 1 can also run in 9, which is dearer: it goes there once moving 0 has become dear."""
    ctx, out = _contest({0: [1], 1: [1, 9], 2: [9, 10]}, {1: 1, 2: 9})
    assert out["after"] == 0 and ctx.state.layout() == [(0, 1), (1, 9), (2, 10)]


def test_what_cannot_be_solved_ends_no_worse_and_in_time():
    """Three for two places: the board stays one short, whole again after every try, and the stage stops at its budget."""
    ctx, out = _contest({0: [1, 2], 1: [1, 2], 2: [1, 2]}, {1: 1, 2: 2}, units=3_000)
    assert (out["before"], out["after"]) == (1, 1) and out["restarts"] and ctx.state.score() == (1,)
    assert len(ctx.state.layout()) == 2 and ctx.cfg.effort == 1.0


def test_a_spot_gets_dearer_for_everybody_while_it_is_fought_over():
    """Three for two places, each place a spot 1 mm further: its price, which every search sees, rises with each turn that ran through it, and
    the stages after this one get the prices they had before. (An FPGA board: 12 open after 1200 turns without this, 5 with it.)"""
    ctx, detail = _world({0: [1, 2], 1: [1, 2], 2: [1, 2]}, {1: 1, 2: 2})
    ctx.cfg, ctx.history["points"] = SimpleNamespace(effort=1.0), [(9.0, 9.0, 0.5, 0.3)]
    for c in ctx.conns:
        c.a = c.b = END
    plain, seen = detail.route_conn, []

    def route_conn(ctx, conn, budget, **kw):
        seen.append(sum(p[3] for p in ctx.history["points"] if p[:2] == (1.0, 0.0)))
        r = plain(ctx, conn, budget, **kw)
        return {**r, "crossed_at": [(p.slot * 1.0, 0.02, 0) for p in ctx.state.pieces() if p.conn in r["crossed"]]}

    detail.route_conn = route_conn
    with _patched(detail):
        ripup.contest(ctx, Budget(1_000))
    assert seen[0] == 0 and seen == sorted(seen) and seen[-1] > 3 * ripup.HEAT
    assert ctx.history["points"] == [(9.0, 9.0, 0.5, 0.3)]


def test_a_supply_via_stays_where_another_pad_hangs_on_it():
    """0 wants the place of a supply pad's via. The via would find another, but the pad of 1 is joined through it: it stays, 0 stays open, and
    nothing counts as routed that isn't."""
    ctx, detail = _world({0: [1], 1: [8]}, {1: 8})
    ctx.cfg = SimpleNamespace(effort=1.0)
    for c in ctx.conns:
        c.a = c.b = END
    state, pad = ctx.state, SimpleNamespace(net="N1")
    state.add(-1, "N1", 1)
    via = next(p for p in state.pieces() if p.conn == -1)
    via.protected, via.stage, via.kind, via.x1, via.y1 = True, "power", "via", 0.0, 0.0
    del state._status[-1]
    joined = state.connected
    state.connected = lambda idx, loose=False: joined(idx) and (idx != 1 or any(p.slot == 1 and p.conn == -1 for p in state.pieces()))
    plain = detail.route_conn

    def route_conn(ctx, conn, budget, **kw):
        r = plain(ctx, conn, budget, **kw)
        return {**r, "crossed_pieces": {p.id: 1 for p in state.pieces() if p.conn in r["crossed"]}}

    detail.route_conn = route_conn

    class Vias(Others):
        def may_move(self, piece):
            return True

        def lift(self, ctx, pids):
            here = [p for p in state.pieces() if p.id in pids and p.stage == "power"]
            for p in here:
                state.remove(p.id)
            return [(pad, frozenset()) for _ in here]

        def put(self, ctx, pad, **how):
            return True

    ctx.others = Vias()
    with _patched(detail):
        ripup.contest(ctx, Budget(1_000))
    assert state.connected(1) and state.status(0) != "routed" and via in state.pieces()


def test_a_supply_pads_way_moves_a_track_when_it_is_asked_for():
    """0 is a supply pad that its copper area doesn't reach, and a signal lies in its one way there. Named in ``only``, the pad gets the way and the
    signal its second choice; not named, neither is touched. (A USB hub: 4 such pads open for want of this, 1 with it.)"""
    for only, layout in (({0}, [(0, 1), (1, 2)]), (None, [(1, 1)]), ({1}, [(1, 1)])):
        ctx, detail = _world({0: [1], 1: [1, 2]}, {1: 1})
        ctx.cfg = SimpleNamespace(effort=1.0)
        for c in ctx.conns:
            c.a = c.b = END
        ctx.conns[0].b = SimpleNamespace(pad=None, cluster=0, layers=())
        with _patched(detail):
            ripup.contest(ctx, Budget(1_000), only)
        assert ctx.state.layout() == layout
