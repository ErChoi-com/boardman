"""The router's last stage: rip-up over the whole board at rising prices, keeping the best board it saw.

The rungs before it keep a change only if it leaves no more open than before, and follow a chain of displacements three deep.
On the FPGA computer (601 connections) they stopped with 45 to 75 open; this stage goes on from there. Same small model of a
channel as test_router_negotiate."""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp._copper.pcb.v2 import repair as R
from kicad_mcp._copper.pcb.v2.types import Budget
from test_router_negotiate import _patched, _State, _world

END = SimpleNamespace(pad="U1.1", cluster=1, layers=(0,))
_State.piece = lambda self, pid: self._pieces[pid]


def _contest(allowed, placed, units=10_000_000, **consts):
    ctx, detail = _world(allowed, placed)
    for c in ctx.conns:
        c.a = c.b = END
    ctx.cfg = SimpleNamespace(effort=1.0)
    with _patched(detail, **consts):
        rep = R.contest(ctx, Budget(units))
    return ctx, rep.data


def test_a_shift_of_a_whole_channel_is_found():
    """Eight in a row, each in the next one's first choice, and only the last has a free place beside it."""
    allowed = {0: [1]} | {k: [k, k + 1] for k in range(1, 8)}
    placed = {k: k for k in range(1, 8)}
    ctx, detail = _world(allowed, placed)
    with _patched(detail):
        assert R.negotiate(ctx, [ctx.conns[0]], Budget(10_000_000))["routed"] == []       # deeper than a chain may go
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
        R.contest(ctx, Budget(1_000))
    assert seen[0] == 0 and seen == sorted(seen) and seen[-1] > 3 * R.CONTEST_HEAT_MM
    assert ctx.history["points"] == [(9.0, 9.0, 0.5, 0.3)]
