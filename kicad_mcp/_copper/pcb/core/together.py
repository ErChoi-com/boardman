"""All connections planned at once (PathFinder, McMullen & Ebeling 1995, on the tracks themselves instead of on tiles).

The search before this one lays a connection only where nothing stands, so whoever comes first keeps the good way and the last find none. Here
a track may be laid across another. Each crossing costs a little at first, and a little more every round, and each spot where two lay across
each other stays dearer for the rest of the run. Round after round only what still lies across something is laid again: what has another way takes
it, and what has none keeps the spot. A supply pad's via takes part as well: it goes where it is in the fewest ways.

Between the rounds the board is not legal; what comes out is. Of every round better than the best one so far a legal version is made, by taking
the fewest tracks off, and the best of those stands at the end. Pairs, locked copper and everything else that is fixed stay hard walls."""
from __future__ import annotations

from . import ripup as rp
from .pieces import is_open
from .types import Budget, Ctx, StageReport

FIRST = 0.2             # what a crossing is worth in the first round, in vias (ripup.via_worth): next to nothing
STARTS = (1.0, 1.5, 2.0)        # ... times this, by the plan's ``start``: another beginning, another end
GROW = (1.3, 1.2, 1.4)  # ... this much more in each round after it. Who ends up where hangs on small things, so a board that isn't finished is tried
                        # again from the start with the next one, and the best stands. (At 1.5 the ways set before they had spread out)
TOP = 12.0              # ... and never more than this many vias, nor than the way round the board: a track that went further to spare one crossing
                        # lay in the way of several others
FEW = 0.03              # of all connections: with more than that open after one try the board lacks the room, and the others end no better
HEAT_GROWS = 0.01       # a spot gets ripup.HEAT dearer for good each time two lay across there, and by this share of a crossing's price
STALL = 5               # rounds without a better board until what still lies across something looks twice as far to the side
EFFORT = 12.0           # these searches may look at this many times as much as the first ones did
ROUNDS = 60
PATIENCE = 20           # rounds without a better board, once a crossing costs the most, until it's over


def _foreign(ctx: Ctx, net: str | None, layer: int, x1, y1, x2, y2, w: float, drill: float, ignore=()) -> list:
    """What the exact checker says against this shape because of routed copper of other nets."""
    orc = ctx.oracle
    nid, clr, raised = orc._args(net, None)
    hits = orc._scan_via(x1, y1, w / 2, drill, nid, clr, raised, ignore, False) if drill else \
        orc._scan_seg(layer, x1, y1, x2, y2, w / 2, nid, clr, raised, ignore, False)
    return [h for h in hits if h[5]]


def _of_piece(ctx: Ctx, p) -> list:
    return _foreign(ctx, p.net, p.layer, p.x1, p.y1, p.x2, p.y2, p.w, p.drill if p.kind == "via" else 0.0, (p.id,))


def _clashes(ctx: Ctx, idxs) -> dict:
    """{connection: {the other one, -1 = a supply via: [(x, y, layer)]}} for what lies too close to another net's copper."""
    out: dict = {}
    for i in idxs:
        for p in ctx.state.pieces(conn=i):
            for h in _of_piece(ctx, p):
                b = ctx.oracle._blocker(h, p.layer, p.x1, p.y1, p.x2, p.y2)
                out.setdefault(i, {}).setdefault(ctx.state.piece(h[4].tag).conn, []).append((b.at[0], b.at[1], b.layer))
    return out


def _too_many(clashes: dict) -> list[int]:
    """The connections to take off so that nothing clashes: what lies on a supply via, then always the one in most clashes."""
    gone = [i for i, others in clashes.items() if -1 in others]
    left: dict = {i: set(others) - set(gone) for i, others in clashes.items() if i not in gone}
    for i, others in list(left.items()):
        for j in others:
            left.setdefault(j, set()).add(i)
    while left:
        i = max(sorted(left), key=lambda k: len(left[k]))
        if not left[i]:
            break
        gone.append(i)
        for j in left.pop(i):
            left.get(j, set()).discard(i)
    return gone


def _place(ctx: Ctx, pad, price: float, warm: dict) -> list:
    """A via for this supply pad where it lies across the fewest tracks and spots fought over, and on no other supply's: its pieces, or []."""
    state, orc, spot = ctx.state, ctx.oracle, rp.SPOT * rp.lane(ctx)
    net, size, drill, layer = ctx.others.via(ctx, pad)

    def across(shapes) -> set:
        blind, orc.blind = orc.blind, False
        try:
            return {state.piece(h[4].tag).conn for s in shapes for h in _foreign(ctx, net, *s)}
        finally:
            orc.blind = blind

    def cost(v, stub) -> float:
        over, cx, cy = across([(0, *v, *v, size, drill), *((layer, *s, 0.0) for s in stub)]), round(v[0] / spot), round(v[1] / spot)
        return (1e9 if -1 in over else price * len(over)) + max(warm.get((cx + i, cy + j), 0) for i in (-1, 0, 1) for j in (-1, 0, 1))

    mark, orc.blind = state.begin(), True
    try:
        got = ctx.others.put(ctx, pad, lanes=False, price=cost) or []
    finally:
        orc.blind = False
    if -1 in across((p.layer, p.x1, p.y1, p.x2, p.y2, p.w, p.drill if p.kind == "via" else 0.0) for p in got):
        state.rollback(mark)            # two supplies' vias: neither would ever give way
        ctx.others.tidy(ctx)
        return []
    state.commit(mark)
    return got


def _cut_off(ctx: Ctx) -> int:
    """How many supply pads have no way to their pour."""
    return sum(is_open(c.b) and ctx.state.status(c.idx) != "routed" for c in ctx.conns)


def _warm(heat: dict) -> dict:
    warm: dict = {}
    for (x, y, _l), mm in heat.items():
        warm[x, y] = warm.get((x, y), 0) + mm
    return warm


def _new_vias(ctx: Ctx, price: float, heat: dict) -> None:
    """A supply pad that found no place for a via while everything stood still, one now: tracks give way to it as they do to each other."""
    state, warm = ctx.state, _warm(heat)
    for c in ctx.conns:
        if is_open(c.b) and state.status(c.idx) != "routed":
            pad = ctx.others.without(ctx, c)
            if pad is not None and _place(ctx, pad, price, warm) and state.connected(c.idx):
                state.set_status(c.idx, "routed")


def _by_track(ctx: Ctx, conn) -> bool:
    """Whether a supply pad can only get to its pour by a track: no via beside it would come down in the pour, even with no other track in the way."""
    state, mark, was = ctx.state, ctx.state.begin(), ctx.others.save(ctx)
    pad = ctx.others.without(ctx, conn)
    near = ctx.others.served(ctx, conn) or pad is not None and bool(_place(ctx, pad, 0.0, {}))
    state.rollback(mark)
    ctx.others.back(ctx, was)
    return not near


def _move_vias(ctx: Ctx, pids, price: float, heat: dict) -> None:
    """The supply vias among these pieces, each to the place where it lies across the fewest tracks and spots fought over."""
    state, warm, done = ctx.state, _warm(heat), set()
    for pid in sorted(pids):
        if state.piece(pid) is None or pid in done:
            continue
        was, mark = ctx.others.save(ctx), state.begin()
        pads, ok = ctx.others.lift(ctx, [pid]) or [], True
        for pad, _sites in pads:
            got = _place(ctx, pad, price, warm)
            ok = ok and bool(got)
            done.update(p.id for p in got)
        nets = {ctx.board.net_by_id[pad.net].name for pad, _ in pads}
        if pads and ok and all(state.connected(c.idx) for c in ctx.conns if c.net in nets and state.status(c.idx) == "routed"):
            state.commit(mark)
        else:
            state.rollback(mark)
            ctx.others.back(ctx, was)


def run(ctx: Ctx, budget: Budget, finish: float = 0.0) -> StageReport:
    """``data``: {'before', 'after', 'tries': [open after the rounds, how many rounds it took, open after finish]}: pad-to-pad connections open.
    finish: work units ``ripup.contest`` may use on the few that are left after each try. Never ends with more open than before."""
    state, rep, used0 = ctx.state, StageReport(name="together"), budget.used
    # a supply pad far from its pour needs a track like any other, and has to find its way among them: after them there was no room left
    conns = [c for c in ctx.conns if not is_open(c.b) or state.status(c.idx) != "routed" and _by_track(ctx, c)]
    signals = [c.idx for c in sorted(conns, key=rp.rank) if not rp.held(ctx, c.net)]

    def left() -> tuple[int, int]:
        return sum(state.status(c.idx) != "routed" for c in conns), _cut_off(ctx)

    start = best = state.snapshot(), ctx.others.save(ctx)
    before = low = left()
    rep.data = {"before": before[0], "tries": []}
    for grow in GROW:
        if not low[0] or budget.spent_out():
            break
        rounds = _rounds(ctx, budget, signals, grow)
        rep.data["tries"].append([left()[0], rounds])
        if left()[0] and finish:
            rp.contest(ctx, budget.sub(0.0, floor=int(finish)))
            rep.data["tries"][-1].append(left()[0])
        if left() < low:
            low, best = left(), (state.snapshot(), ctx.others.save(ctx))
        state.restore(start[0])
        ctx.others.back(ctx, start[1])
        if low[0] > FEW * len(ctx.conns):
            break                       # there is no room for so many, whatever the beginning
    state.restore(best[0])
    ctx.others.back(ctx, best[1])
    rep.data["after"] = low[0]
    rep.routed, rep.failed, rep.score, rep.work = before[0] - low[0], low[0], state.score(), budget.used - used0
    return rep


def _rounds(ctx: Ctx, budget: Budget, signals: list[int], grow: float) -> int:
    """The rounds of one try, how many; the state is then the best legal board they came by."""
    state, mem = ctx.state, rp.memory(ctx)
    may, reach, heat, shut, cold = set(signals), {}, {}, {}, list(ctx.history.get("points") or ())
    x0, y0, x1, y1 = ctx.board.bbox
    spot, near, far, top = rp.SPOT * rp.lane(ctx), rp.via_worth(ctx), max(x1 - x0, y1 - y0), min(x1 - x0 + y1 - y0, TOP * rp.via_worth(ctx))
    # how far a search looks to the side of the direct way: as far as a via is worth, and twice as far each time it finds none, up to the whole board

    reach.update((i, far) for i in signals if is_open(mem.conn(ctx, i).b))      # (their search looks further out by itself)

    def missing() -> list[int]:
        return [i for i in signals if state.status(i) != "routed"]

    def cost(p) -> float | None:                # of crossing this piece; None = it stands
        return price if (p.conn in may and not p.protected) or (p.conn < 0 and ctx.others.may_move(p)) else None

    todo = missing()
    low = len(todo), _cut_off(ctx)
    best, price, effort, since, wider, at = (state.snapshot(), ctx.others.save(ctx)), FIRST * STARTS[getattr(ctx.x, "start", 0)] * near, getattr(ctx.cfg, "effort", 1.0), 0, 0, 0
    ctx.cfg.effort = effort * EFFORT
    try:
        while todo and at < ROUNDS and not budget.spent_out():
            _move_vias(ctx, {h[4].tag for i in signals for p in state.pieces(conn=i) for h in _of_piece(ctx, p) if state.piece(h[4].tag).conn < 0},
                       price, heat)
            _new_vias(ctx, price, heat)
            queue = list(todo)
            while queue and not budget.spent_out():
                i = queue.pop(0)
                if state.status(i) == "routed":
                    if not _clashes(ctx, [i]):
                        continue                # what lay across it has gone somewhere else
                    rp.rip(ctx, i)
                    queue += [j for j in rp.cascade(ctx, [i], {}) if j not in queue]
                own = {p.id for p in state.pieces(net=mem.conn(ctx, i).net)}
                if shut.get(i) == own:
                    continue                    # what shuts it in stands fixed, and its net has nothing new it could reach
                while not (got := rp.route(ctx, mem.conn(ctx, i), budget, soft_cost=cost, lateral=reach.setdefault(i, near), over=True))["ok"] \
                        and reach[i] < far and not budget.spent_out():
                    reach[i] *= 2               # the way round something fixed is further out
                if not got["ok"] and (got.get("fail") or {}).get("code") not in ("limit", "budget"):
                    shut[i] = own
            clashes = _clashes(ctx, signals)
            off = _too_many(clashes)
            still = len(missing()) + len(off), _cut_off(ctx)
            at += 1
            if still < low:
                now = state.snapshot()
                for i in off:
                    rp.rip(ctx, i)
                rp.cascade(ctx, off, {})
                low, since, best = (len(missing()), _cut_off(ctx)), at, (state.snapshot(), ctx.others.save(ctx))
                state.restore(now)
            if not still[0] or (price >= top and at - max(since, wider) > PATIENCE):
                break
            for others in clashes.values():
                for x, y, layer in (s for spots in others.values() for s in spots):
                    k = round(x / spot), round(y / spot), layer
                    heat[k] = heat.get(k, 0) + rp.HEAT * near + HEAT_GROWS * price
            ctx.history["points"] = [*cold, *((x * spot, y * spot, spot, mm, layer) for (x, y, layer), mm in heat.items())]
            if at - max(since, wider) >= STALL:        # no gain: what no way close by is free for looks further out, there may be room there
                more = [i for i in clashes if reach.get(i, near) < far]
                reach.update({i: 2 * reach.get(i, near) for i in more})
                wider = at if more else wider
            price = min(top, price * grow)
            todo = [i for i in signals if i in clashes or state.status(i) != "routed"]
    finally:
        ctx.cfg.effort, ctx.history["points"] = effort, cold
        state.restore(best[0])
        ctx.others.back(ctx, best[1])
    return at
