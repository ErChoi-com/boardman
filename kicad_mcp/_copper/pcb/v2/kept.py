"""Going on from a routed board: the copper an earlier run laid, back in the state as pieces of its connections, so the
repair stages can move it. Without this a second run sees the first one's tracks as fixed, and what they shut in stays shut in.

``cfg.x.kept``: {'tracks': [...], 'vias': [...]} as the board extract has them (session.route, ripup='move'), of nets whose copper was
taken off the board. A piece the exact checker rejects, and one no connection needs (a loop, a tail), is left out; a connection that
isn't whole then is routed like any other."""
from __future__ import annotations

from collections import deque

from ..core import geom
from ..core.types import Budget, Ctx, StageReport, q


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


def stubs(board, ex: dict, nets: set) -> list[dict]:
    """The supply vias on a routed board that could as well stand elsewhere: {'pad', 'tracks', 'via'} as the board extract has them, of each pad of
    these nets with a stub down to its pour that nothing else of the net hangs on. Left where they are they shut in the pads beside them."""
    from . import power
    out = []
    for net in sorted(nets):
        tracks, vias = [t for t in ex["tracks"] if t[0] == net], [v for v in ex["vias"] if v[0] == net]
        pads = board.nets[net].pads
        for pad in pads:
            if pad.kind != "smd" or len(pad.layers) != 1:
                continue
            end, mine, via = (pad.x, pad.y), [], None
            while via is None and len(mine) < 3:            # (a stub is straight, or has one bend, or narrows once)
                on = [(t, e) for t in tracks if t not in mine and t[1] == pad.layers[0] for e in (((t[4], t[5]),) if _at(t[2:4], end) else
                                                                                                  ((t[2], t[3]),) if _at(t[4:6], end) else ())]
                if len(on) != 1:
                    break
                mine.append(on[0][0])
                end = on[0][1]
                via = next((v for v in vias if _at(v[1:3], end)), None)
            if via is None or via[8] or any(t[8] for t in mine):
                continue
            near = lambda x1, y1, x2, y2, r: any(geom.seg_seg_dist(x1, y1, x2, y2, *t[2:6]) < r + t[6] / 2 for t in mine) \
                or geom.pt_seg_dist(via[1], via[2], x1, y1, x2, y2) < r + via[3] / 2       # noqa: E731, B023
            if not (any(near(*t[2:6], t[6] / 2) for t in tracks if t not in mine) or any(near(v[1], v[2], v[1], v[2], v[3] / 2) for v in vias if v is not via)
                    or any(geom.pt_seg_dist(p.x, p.y, *t[2:6]) < t[6] / 2 for p in pads if p is not pad for t in mine)):
                out.append({"pad": power.pad_key(board, pad), "tracks": mine, "via": via})
    return out


def _at(a, b) -> bool:
    return abs(a[0] - b[0]) < 2e-4 and abs(a[1] - b[1]) < 2e-4


def put(ctx: Ctx, kept: dict) -> int:
    """The supply vias of ``stubs`` back where they stood, as this run's own, so that they give way like those. How many."""
    from . import power
    n = 0
    for s in kept.get("stubs") or ():
        pad, (net, x, y, size, drill, *_), token = power.pad_by_key(ctx.board, s["pad"]), s["via"], ctx.state.begin()
        what = dict(net=net, conn=-1, stage="power", protected=True)
        x, y = q(x), q(y)
        pieces = [ctx.state.add(kind="seg", layer=t[1], x1=q(t[2]), y1=q(t[3]), x2=q(t[4]), y2=q(t[5]), w=t[6], target_w=t[6], **what) for t in s["tracks"]]
        pieces.append(ctx.state.add(kind="via", layer=-1, x1=x, y1=y, x2=x, y2=y, w=size, drill=drill, **what))
        if pad is None or any(ctx.oracle.piece_ok(p) for p in pieces):
            ctx.state.rollback(token)
            continue
        ctx.state.commit(token)
        power._book(ctx)["dogbones"][s["pad"]] = {"site": (x, y), "pieces": [p.id for p in pieces], "net": net, "size": size,
                                                  "spokes": power._via_spokes(ctx, pad, ctx.board.nets[net], (x, y), size)}
        n += 1
    return n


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
