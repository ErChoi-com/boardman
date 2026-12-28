"""Room between tracks: once everything is down, each connection is laid again with a price on being near other copper.

Two tracks side by side share their fields: what one carries shows up in the other, through the capacitance between them and through the
inductance they have in common. For a track over a plane that share falls with the distance between centres D and the height over the plane H as
1 / (1 + (D / H)^2) (Johnson & Graham, High-Speed Digital Design, ch. 5: long parallel tracks; short ones get less). So the gap to aim for is
not a multiple of the clearance: it is the D where the share is down to COUPLED, and a millimetre of track that is nearer costs what it shares
beyond that. The search weighs this against length: it goes aside where there is room, and stays where there is none. Heat asks for no gap of
this size: in a board without copper it spreads over sqrt(k t / 2h) = 5 mm, over a plane several times that, so what keeps a track cool is
its width.

The same pass straightens what a crowded moment had bent: what stood in the way then has often gone since. And before it, a connection that
is much longer than the way between its ends is laid again for its length alone (``shorter``), with another via where that saves more
than a via costs: this pass may not add one."""
from __future__ import annotations

from . import repair as rp
from .constraints import env_of
from .pieces import is_open
from .types import SUM_NOISE, Budget, Ctx, StageReport

COUPLED = 0.05          # share of a signal its neighbour may see: with one on each side 3.3 V logic gets 0.33 V, inside its 0.4 V of noise margin
STEPS = 4               # the price rises in this many steps towards the neighbour, each at twice the share of the one before
WORTH = 3.0             # mm of detour that are worth one mm of track sharing all of its field: at 1 the tightest tenth stayed tight, 6 gained nothing more
FARTHEST = 4.0          # times repair.lane: no gap beyond this is asked for (a board without a plane would ask for centimetres)
LONGER = 1.1            # a connection may get this many times as long
SWEEPS = 2
SAVES = 0.2             # what laying a connection again for its length has to save (shorter), in vias (repair.via_worth)
FINER = 0.5             # ... on a grid this much finer: a track between two others fits where the usual one has no line
EFFORT = 12.0           # these searches may look at this many times as much as the first ones did: the way is long


def _between(stack, a: int, b: int) -> float:
    """mm from one copper layer's surface to the other's."""
    copper = [i for i, item in enumerate(stack.items) if item[0] == "cu"]
    return sum(item[1] for item in stack.items[copper[min(a, b)] + 1:copper[max(a, b)]])


def gap(ctx: Ctx, layer: int, width: float, share: float = COUPLED) -> float:
    """mm between two tracks of this width where one sees that share of the other, or what the plan says (global.spread, for COUPLED)."""
    said, board = getattr(ctx.x, "spread", None), ctx.board
    if said is not None and not isinstance(said, bool):
        return round(float(said) * COUPLED / share, 3)
    planes = {l for n in board.nets.values() if n.has_pour for l in n.pour_layers}
    far = (FARTHEST * rp.lane(ctx) + width) / (1 / COUPLED - 1) ** 0.5       # the height that asks for FARTHEST; the steps nearer keep their proportion to it
    height = min([far, *(_between(env_of(ctx)["stack"], layer, p) for p in planes if p != layer)])
    return round(max(height * (1 / share - 1) ** 0.5 - width, 0.0), 3)


def aim(ctx: Ctx, width: float) -> tuple:
    """((gap, price), ...) for each board layer: a cell pays the prices of all the gaps it is nearer than, per mm."""
    shares = [COUPLED * 2 ** i for i in range(STEPS)]
    return tuple(tuple((gap(ctx, l, width, s), round(64 * WORTH * (s if s == COUPLED else s / 2)) / 64) for s in shares)    # (whole 64ths: exact)
                 for l in range(ctx.board.L))


def run(ctx: Ctx, budget: Budget) -> StageReport:
    """``data``: {'laid_again', 'tried', 'spread_mm'}. One connection at a time, kept when it is whole, has no more vias, is nowhere thinner, and what
    hung on it still does."""
    state, mem, rep, used0 = ctx.state, rp.memory(ctx), StageReport(name="room"), budget.used
    from .polish import _coupled        # (which asks here for its gap)
    coupled = _coupled(ctx)
    if getattr(ctx.x, "spread", None) is False:
        return rep
    todo = [c.idx for c in sorted(ctx.conns, key=rp._rank) if not is_open(c.b) and c.role != "pair" and c.idx not in coupled
            and not rp._net_protected(ctx, c.net) and not ctx.board.nets[c.net].has_pour]
    before, tried, again = state.score().length_mm, 0, 0
    try:
        for _ in range(SWEEPS):
            for i in todo:
                mine = [p for p in state.pieces(conn=i) if not p.protected]
                if state.status(i) != "routed" or not mine or any(p.stage == "tune" for p in mine) or budget.spent_out():
                    continue
                c = mem.conn(ctx, i)
                mates = [m.idx for m in ctx.conns if m.net == c.net and m.idx != i and rp._still_connected(ctx, m.idx)]
                vias, length = sum(p.kind == "via" for p in mine), sum(p.length for p in mine)
                was, mark = state.score(), state.begin()
                ctx.history["aim"] = aim(ctx, c.width)
                tried += 1
                state.rip_conn(i)
                r = rp._route(ctx, c, budget, record=False, lateral=max(FARTHEST * rp.lane(ctx), 0.5 * (LONGER ** 2 - 1) ** 0.5 * length), via_limit=vias)
                now = state.score()
                if r["ok"] and now.longer_only(was, max(SUM_NOISE, (LONGER - 1) * length)) and all(rp._still_connected(ctx, m) for m in (i, *mates)):
                    state.commit(mark)
                    again += 1
                else:
                    state.rollback(mark)
    finally:
        ctx.history.pop("aim", None)
    rep.routed, rep.score, rep.work = again, state.score(), budget.used - used0
    rep.data = {"laid_again": again, "tried": tried, "spread_mm": max(0.0, rep.score.length_mm - before)}
    return rep


def shorter(ctx: Ctx, budget: Budget) -> StageReport:
    """Each connection that goes a long way round, the longest detour first, laid again where everything else now lies: the way it took was the
    free one, or the cheap one, while others were still being moved. Kept when it is shorter, its vias counted at the plan's price each, is
    whole, nowhere thinner, and what hung on it still is. ``data``: {'laid_again', 'tried', 'saved_mm', 'vias'}."""
    from .polish import _coupled
    state, mem, rep, used0 = ctx.state, rp.memory(ctx), StageReport(name="shorter"), budget.used
    coupled, price, saves = _coupled(ctx), float(getattr(ctx.cfg, "via_cost", 5.0) or 0.0), SAVES * rp.via_worth(ctx)

    def cost(*idxs) -> float:
        return sum(price if p.kind == "via" else p.length for i in idxs for p in state.pieces(conn=i) if not p.protected)

    def detour(c) -> float:
        dx, dy = abs(c.a.x - c.b.x), abs(c.a.y - c.b.y)
        return cost(c.idx) - max(dx, dy) - 0.41421356 * min(dx, dy)

    may = [c.idx for c in ctx.conns if not is_open(c.b) and c.role != "pair" and c.idx not in coupled and state.status(c.idx) == "routed"
           and not rp._net_protected(ctx, c.net) and not ctx.board.nets[c.net].has_pour
           and not any(p.stage == "tune" for p in state.pieces(conn=c.idx))]
    before, tried, again, effort = state.score(), 0, 0, getattr(ctx.cfg, "effort", 1.0)
    ctx.cfg.effort = effort * EFFORT
    try:
        for i in sorted(may, key=lambda i: (-detour(mem.conn(ctx, i)), i)):
            c = mem.conn(ctx, i)
            away = detour(c)
            if away < saves or budget.spent_out() or state.status(i) != "routed":
                continue
            mates = [m.idx for m in ctx.conns if m.net == c.net and m.idx != i and rp._still_connected(ctx, m.idx)]
            was, old, long, mark = state.score(), cost(i, *mates), cost(i), state.begin()
            state.rip_conn(i)
            tried += 1
            lateral = max(FARTHEST * rp.lane(ctx), 0.5 * (long ** 2 - (long - away) ** 2) ** 0.5)       # (the ellipse of that length)
            ok = rp._route(ctx, c, budget, record=False, lateral=lateral, pitch_scale=FINER)["ok"]
            for m in mates if ok else ():           # what hung on the old way goes to the new one, or where it likes
                if not rp._still_connected(ctx, m):
                    state.rip_conn(m)
                    ok = ok and m in may and rp._route(ctx, mem.conn(ctx, m), budget, record=False, lateral=lateral, pitch_scale=FINER)["ok"]
            now = state.score()
            if ok and cost(i, *mates) < old - saves and now.opens <= was.opens and now.necked_mm < was.necked_mm + SUM_NOISE \
                    and all(rp._still_connected(ctx, m) for m in (i, *mates)):
                state.commit(mark)
                again += 1
            else:
                state.rollback(mark)
    finally:
        ctx.cfg.effort = effort
    rep.routed, rep.score, rep.work = again, state.score(), budget.used - used0
    rep.data = {"laid_again": again, "tried": tried, "saved_mm": round(before.length_mm - rep.score.length_mm, 3), "vias": rep.score.vias - before.vias}
    return rep
