"""The core on its own: a board, connections and limits as plain values in, tracks and vias out. No file, no KiCad, no idea what a part is.

    route({"layers": ["top", "bottom"], "rules": {"clearance": 0.15, "track_width": 0.15, "via": 0.5, "drill": 0.3},
           "outline": {"polys": [{"o": [[0, 0], [20, 0], [20, 10], [0, 10]]}]},
           "nets": {"A": {"width": 0.2, "clearance": 0.15, "via": 0.5, "drill": 0.3}},
           "pads": [{"ref": "a", "num": "1", "net": "A", "x": 2, "y": 5, "kind": "smd", "layers": [0],
                     "shapes": [[[0], "box", [2, 5, 1, 0, 0.3, 0.3, 0]]]}, ...]},
          [("a.1", "b.1"), ...])

pads, tracks, vias, areas: as board.py reads them. Shapes: ``box`` = centre, direction of the long side, half length, half width, corner radius.

Each connection first gets the cheapest way that is free (way.py). What is left goes to together.py: every track may lie across another at a price,
the prices rise round by round where two clash, what clashes is taken up and laid again; and to ripup.contest for the last few."""
from __future__ import annotations

from . import ripup, together, way
from .board import Board
from .limits import Limits, NetCfg
from .oracle import Oracle
from .pieces import RouteState
from .types import WORK_PER_SECOND, Budget, ConnV2, Ctx, Terminal

FINISH = 0.3            # share of the work ripup.contest may do on what each try of together.run leaves


def limits(board: Board, nets: dict | None = None, **whole) -> Limits:
    """The board's own rules as limits, narrowed by ``nets`` {net: {field of NetCfg: value}} and the fields of Limits in ``whole``."""
    out = Limits()
    for k, v in whole.items():
        setattr(out, k, v)
    for name, net in board.nets.items():
        c = out.nets[name] = NetCfg()
        for k in NetCfg.__slots__:
            setattr(c, k, None)
        c.name, c.width, c.clearance, c.via, c.drill = name, net.width, net.clearance, net.via, net.drill
        c.neck_widths, c.pin_neck, c.layers_ok, c.via_cost, c.max_vias, c.avoid = (), 0.0, tuple(range(board.L)), out.via_cost, None, ()
        c.pin_via = board.rules["least_via"]
        for k, v in ((nets or {}).get(name) or {}).items():
            setattr(c, k, v)
    return out


def route(board: dict, connections, nets: dict | None = None, seconds: float = 60.0, others=None, **whole) -> dict:
    """``connections``: (pad, pad) by name. ``seconds``: of work, counted in steps and not by the clock, so the same input gives the same tracks.
    -> {'tracks': [(net, layer, x1, y1, x2, y2, width)], 'vias': [(net, x, y, size, drill)], 'open': [(pad, pad)]}"""
    b = Board({**board, "pads": [{"c": k + 1, **p} for k, p in enumerate(board["pads"])]})
    lim, orc, pads = limits(b, nets, **whole), Oracle(b), {p.name: p for p in b.pads}
    conns = []
    for i, (one, two) in enumerate(connections):
        p, r = pads[one], pads[two]
        c, dx, dy = lim.net(b.net_by_id[p.net].name), abs(p.x - r.x), abs(p.y - r.y)
        ends = [Terminal(e.x, e.y, tuple(e.layers), pad=e.name, cluster=e.cluster) for e in (p, r)]
        est = max(dx, dy) + 0.41421356 * min(dx, dy)
        conns.append(ConnV2(idx=i, net=c.name, a=ends[0], b=ends[1], est=est, width=c.width, neck=(c.neck_widths or (c.width,))[0], pin_neck=c.pin_neck,
                            clearance=c.clearance, via=(c.via, c.drill), pin_via=c.pin_via, rank=(round(est, 3), i)))
    ctx = Ctx(board=b, cfg=lim, x=lim.x, oracle=orc, state=RouteState(orc, conns), conns=conns, **({"others": others} if others else {}))
    way.fit_vias(ctx)
    work = Budget(int(seconds * WORK_PER_SECOND))
    for c in sorted(conns, key=ripup.rank):
        if not ripup.route(ctx, c, work)["ok"]:
            ctx.state.set_status(c.idx, "failed")
    if any(ctx.state.status(c.idx) != "routed" for c in conns):
        together.run(ctx, work, FINISH * work.total)
    laid = sorted(ctx.state.pieces(), key=lambda p: p.id)
    return {"tracks": [(p.net, p.layer, p.x1, p.y1, p.x2, p.y2, p.w) for p in laid if p.kind == "seg"],
            "vias": [(p.net, p.x1, p.y1, p.w, p.drill) for p in laid if p.kind == "via"],
            "open": [(c.a.pad, c.b.pad) for c in conns if ctx.state.status(c.idx) != "routed"]}
