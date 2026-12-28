"""Going on from a routed board: the copper an earlier run laid, back in the state as pieces of its connections, so the
repair stages can move it. Without this a second run sees the first one's tracks as fixed, and what they shut in stays shut in.

``cfg.x.kept``: {'tracks': [...], 'vias': [...]} as the board extract has them (session.route, ripup='move'), of nets whose copper was
taken off the board. A piece the exact checker rejects, and one no connection needs (a loop, a tail), is left out; a connection that
isn't whole then is routed like any other."""
from __future__ import annotations

from collections import deque

from ..core.types import Budget, Ctx, StageReport


def _path(graph, starts: list[int], ends: set[int]) -> list[int]:
    """The piece ids on a shortest way from one of the starts to one of the ends, over other pads of the net only where nothing else leads there."""
    for over_pads in (False, True):
        back, queue = dict.fromkeys(starts), deque(starts)
        while queue:
            n = queue.popleft()
            if n in ends:
                out = []
                while n is not None:
                    out.append(n)
                    n = back[n]
                return [p for p in out if p > 0]
            if n < 0 and back[n] is not None and not over_pads:
                continue
            for m, strict in sorted((graph.adj.get(n) or {}).items()):
                if strict and m not in back:
                    back[m] = n
                    queue.append(m)
    return []


def lay(ctx: Ctx, kept: dict, budget: Budget) -> StageReport:
    """Every kept piece under the connection it serves. ``data``: {'pieces', 'left_out', 'whole'}"""
    state, rep = ctx.state, StageReport(name="kept")
    nets: dict = {}
    for c in ctx.conns:
        nets.setdefault(c.net, []).append(c)
    fields = [dict(net=t[0], kind="seg", layer=t[1], x1=t[2], y1=t[3], x2=t[4], y2=t[5], w=t[6]) for t in kept.get("tracks") or []]
    fields += [dict(net=v[0], kind="via", x1=v[1], y1=v[2], w=v[3], drill=v[4]) for v in kept.get("vias") or []]
    loose: dict = {}                    # net -> {piece id: its fields}, not yet under a connection
    for f in fields:
        if f["net"] in nets:
            p = state.add(conn=-1, stage="detail", **f)
            loose.setdefault(f["net"], {})[p.id] = f
    whole = n = 0
    for net, pieces in sorted(loose.items()):
        for pid in [i for i in pieces if ctx.oracle.piece_ok(state.piece(i))]:
            state.remove(pid)
            del pieces[pid]
        mine: dict = {}                 # piece id -> connection
        graph = state._graph(net)
        for c in sorted(nets[net], key=lambda c: (c.rank, c.idx)):
            for pid in _path(graph, state._nodes(graph, net, c.a, False), set(state._nodes(graph, net, c.b, False))):
                if pid in pieces:           # and not copper this run has laid before
                    mine.setdefault(pid, c.idx)
        for pid in sorted(pieces):
            state.remove(pid)
        for pid in sorted(mine):
            state.add(conn=mine[pid], stage="detail", **pieces[pid])
        n += len(mine)
        for c in nets[net]:
            if state.connected(c.idx):
                state.set_status(c.idx, "routed")
                whole += 1
    rep.data = {"pieces": n, "left_out": len(fields) - n, "whole": whole}
    rep.routed = whole
    rep.score = state.score()
    return rep
