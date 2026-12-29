"""Taking tracks up and laying them again: what a rip costs, what hangs on it, and ``contest``, which does it over the whole board at rising prices.

Works on connections between points and the copper laid for them. What else lies on the board and may move (a supply pad's via) is asked of ``ctx.others``."""
from __future__ import annotations

from . import way
from .pieces import is_open
from .types import PROTECT_FACTOR, Budget, ConnV2, Ctx, Piece, StageReport

BASE_RIP_MM = 4.0          # price of ripping one connection of minimum width that runs straight
CONTEST_PRICE = 80.0       # rip-up over the whole board (``contest``): factor on a connection's rip price at first ...
CONTEST_STEP = 1.3         # ... and what it is multiplied by each time the connection had to move
CONTEST_PATIENCE = 6       # ... turns without a better board, per connection still open, before it goes back to the best one
HEAT = 0.02                # ... what a spot costs everybody more each time it was fought over, in vias (``via_worth``): a tenth of a first crossing,
SPOT = 0.5                 # ... and its size, in lanes: at a whole one the price also fell on the way beside it, the one to be taken
CONTEST_EFFORT = 12.0      # ... and how much more a search may look at: at these prices it looks everywhere before it rips


# ── look-ups that stay the same for a board (ctx.history['lookups']) ───────────────────────────────
class Memory:
    """The connections by their number, the pads by their name, and the narrowest width."""

    def __init__(self):
        self._conns = None
        self._map: dict = {}
        self._pads = None
        self._wmin = 0.0

    def conn(self, ctx: Ctx, idx: int):
        if self._conns is not ctx.conns or len(self._map) != len(ctx.conns):
            self._conns = ctx.conns
            self._map = {c.idx: c for c in ctx.conns}
            ws = [c.width for c in ctx.conns if c.width > 0]
            self._wmin = min(ws) if ws else 0.0
        return self._map.get(idx)

    def wmin(self, ctx: Ctx) -> float:
        self.conn(ctx, -1)
        if self._wmin > 0:
            return self._wmin
        rules = getattr(ctx.board, "rules", None) or {}
        return rules.get("track_width") or 0.2

    def pad(self, ctx: Ctx, name):
        if self._pads is None:
            self._pads = {p.name: p for p in getattr(ctx.board, "pads", ())}
        return self._pads.get(name) if name else None


def memory(ctx: Ctx) -> Memory:
    m = ctx.history.get("lookups")
    if not isinstance(m, Memory):
        m = ctx.history["lookups"] = Memory()
    return m


# ── small helpers over the sibling interfaces ───────────────────────────────────────────────────────
def lane(ctx: Ctx) -> float:
    """mm from one track's centre to the next one's where they lie as close as the rules let them: the middle one of the board's nets. What the
    search calls near, or one spot, is counted in these, so a board drawn at half the size is routed the same way."""
    each = sorted(n.width + n.clearance for n in ctx.board.nets.values() if len(n.pads) > 1) or [ctx.board.rules["track_width"] * 2]
    return round(each[len(each) // 2], 3)


def via_worth(ctx: Ctx) -> float:
    """mm of track a via is worth (the plan's ``via_cost``): the measure for how long a way round is worth its while."""
    return max(float(getattr(ctx.cfg, "via_cost", 5.0) or 0.0), lane(ctx))


def rank(c: ConnV2):
    return (c.rank, c.idx)


def save(ctx: Ctx, idxs, into: dict | None = None) -> dict:
    """Status, fail record and terminals of connections about to be touched (rollback() need not restore them)."""
    mem = memory(ctx)
    into = {} if into is None else into
    for i in idxs:
        if i in into:
            continue
        c = mem.conn(ctx, i)
        if c is None:
            continue
        into[i] = (ctx.state.status(i), ctx.state.fail(i), c.a, c.b)
    return into


def restore(ctx: Ctx, saved: dict) -> None:
    mem = memory(ctx)
    for i in sorted(saved):
        st, fail, a, b = saved[i]
        c = mem.conn(ctx, i)
        c.a, c.b = a, b
        if st == "failed":
            ctx.state.set_status(i, "failed", fail)
        elif ctx.state.status(i) != st:
            ctx.state.set_status(i, st)


def route(ctx: Ctx, conn: ConnV2, budget: Budget, **kw) -> dict:
    """way.route_conn, normalised. A hard success marks the connection routed."""
    r = dict(way.route_conn(ctx, conn, budget, **kw) or {})
    r["ok"] = bool(r.get("ok"))
    r["crossed"] = {int(k): v for k, v in (r.get("crossed") or {}).items()}
    r.setdefault("pieces", [])
    if r["ok"] and not r["crossed"]:
        ctx.state.set_status(conn.idx, "routed")
    return r


def rip(ctx: Ctx, idx: int) -> list:
    """Remove the unprotected pieces of a connection."""
    out = []
    for p in sorted(ctx.state.pieces(conn=idx), key=lambda p: p.id):
        if p.protected:
            continue
        ctx.state.remove(p.id)
        out.append(p)
    ctx.state.set_status(idx, "todo")
    return out


def held(ctx: Ctx, net: str) -> bool:
    """Is this net's copper nobody's to move: the plan says so, or it was laid as one object (a coupled pair)?"""
    if ctx.others.holds(ctx, net):
        return True
    x = ctx.x
    if x is None:
        return False
    f = getattr(x, "net", None)
    if callable(f):
        try:
            return bool(getattr(f(net), "protect", False))
        except Exception:  # noqa: BLE001
            return False
    return net in (getattr(x, "protect", None) or ())


def cascade(ctx: Ctx, ripped: list[int], saved: dict) -> list[int]:
    """Routed connections that teed onto copper just ripped are no longer connected: rip them as well."""
    mem = memory(ctx)
    extra: list[int] = []
    nets = {mem.conn(ctx, i).net for i in ripped if mem.conn(ctx, i) is not None}
    changed = True
    while changed:
        changed = False
        for c in sorted(ctx.conns, key=rank):
            if c.net not in nets or c.idx in ripped or c.idx in extra or ctx.state.status(c.idx) != "routed":
                continue
            if not ctx.state.connected(c.idx):
                save(ctx, [c.idx], saved)
                rip(ctx, c.idx)
                extra.append(c.idx)
                changed = True
    return extra


# ── rip price ───────────────────────────────────────────────────────────────────────────────────────
def rip_price(ctx: Ctx, victim: int, piece: Piece | None = None) -> float:
    """mm of detour the failed connection may spend to avoid ripping ``victim``:
    ``4 mm x (w / w_min) x (8 if protected) / max(1, routed_len / est)``.
    ``piece``: price this piece of the victim (its ``protected`` flag counts); needed for reservations
    (``victim < 0``), which have no connection."""
    mem = memory(ctx)
    c = mem.conn(ctx, victim) if victim >= 0 else None
    wmin = mem.wmin(ctx)
    if c is not None:
        w = c.width or wmin
        ratio = 1.0
        if c.est > 0:
            ln = sum(p.length for p in ctx.state.pieces(conn=victim))
            ratio = max(1.0, ln / c.est)
    else:
        w = piece.w if piece is not None and piece.kind == "seg" else wmin
        ratio = 1.0
    price = BASE_RIP_MM * max(1.0, w / wmin)
    if piece is not None and piece.protected:
        price *= PROTECT_FACTOR
    return price / ratio


def soft_table(ctx: Ctx, conn: ConnV2) -> dict:
    """piece id -> rip price for every piece the failed connection may cross. Pieces left out stay hard: its own net, protected nets, and what
    nobody can put elsewhere."""
    prices, table, prot = {}, {}, {}
    for p in ctx.state.pieces():
        if p.net == conn.net:
            continue
        if p.net not in prot:
            prot[p.net] = held(ctx, p.net)
        if prot[p.net] or not (ctx.others.may_move(p) if p.protected else p.conn >= 0):
            continue
        if p.conn < 0:
            table[p.id] = rip_price(ctx, -1, p)
            continue
        if p.conn not in prices:
            prices[p.conn] = rip_price(ctx, p.conn)
        table[p.id] = prices[p.conn] * PROTECT_FACTOR if p.protected else prices[p.conn]
    return table


def pricer(table: dict):
    """The soft_cost way.route_conn takes: callable(Piece) -> mm, None = this piece stays hard."""
    return lambda piece: table.get(piece.id)


def contest(ctx: Ctx, budget: Budget, only=None) -> StageReport:
    """Rip-up and re-route over the whole board (Freerouting's batch pass, PathFinder's rising prices).

    Keeping a change only when it leaves no more open than before gets nowhere where ten connections crowd one channel: each single repair opens
    another. Here the open connections (``only`` these, else all that go from pad to pad) stand in a queue; the next one takes the cheapest way, through other nets' copper where going round is dearer, and what it pushed
    aside is laid again at once or goes to the end of the queue. Moving a connection gets dearer each time it had to
    move, and a spot gets dearer for everybody each time it was fought over, so nets with another way take it and the
    crowd thins out. The number of open connections may rise on the way: the best board seen is
    what stays, so this never ends worse than it began. Fixed copper and pairs are not moved; a supply pad's via is where the pad has another place for one.
    ``data``: {'before', 'after', 'turns', 'moved'}"""
    mem = memory(ctx)
    state = ctx.state
    rep = StageReport(name="contest")
    used0 = budget.used
    out_of_it = {c.idx for c in ctx.conns if state.status(c.idx) != "routed" and (is_open(c.b) if only is None else c.idx not in only)}

    def missing():
        return [c.idx for c in sorted(ctx.conns, key=rank) if state.status(c.idx) != "routed" and c.idx not in out_of_it]

    queue = missing()
    out = rep.data = {"before": len(queue), "after": len(queue), "turns": 0, "moved": 0, "restarts": 0}
    reach, far = {}, max(ctx.board.bbox[2] - ctx.board.bbox[0], ctx.board.bbox[3] - ctx.board.bbox[1])
    how = lambda i: {"lateral": reach.get(i, via_worth(ctx))}       # noqa: E731  (how far to the side of the direct way a search looks)
    spot, dearer = SPOT * lane(ctx), HEAT * via_worth(ctx)
    price: dict = {}                    # connection -> factor on its rip price
    idle = last = 0
    bones = ctx.others.book(ctx)
    best_bones, walls = dict(bones), set()
    best = state.score()
    saved: dict = {}
    tok = state.begin()
    heat, cold = {}, list(ctx.history.get("points") or ())
    effort = getattr(ctx.cfg, "effort", 1.0)
    try:
        ctx.cfg.effort = effort * CONTEST_EFFORT
        while queue and idle <= len(queue) and not budget.spent_out():
            idx = queue.pop(0)
            if state.status(idx) == "routed":
                continue
            c = mem.conn(ctx, idx)
            out["turns"] += 1
            save(ctx, [idx], saved)
            soft = {pid: v * price.get(state.piece(pid).conn, CONTEST_PRICE)
                    for pid, v in soft_table(ctx, c).items() if pid not in walls}
            while not (rs := route(ctx, c, budget, soft_cost=pricer(soft), **how(idx)))["ok"] and not rs["crossed"] \
                    and how(idx)["lateral"] < far and not budget.spent_out():
                reach[idx] = 2 * how(idx)["lateral"]        # nothing to take up either: the way round something fixed is further out
            crossed = sorted(i for i in rs["crossed"] if i >= 0 and mem.conn(ctx, i) is not None)
            if not rs["ok"] and not rs["crossed"]:
                queue.append(idx)
                idle += 1               # as many of these in a row as wait: nobody finds a way, and nothing would change
                continue
            idle = 0
            if rs["crossed"]:           # a plan, nothing was laid yet
                for x, y, layer in sorted({(round(x / spot), round(y / spot), layer) for x, y, layer in rs.get("crossed_at") or ()}):
                    heat[x, y, layer] = heat.get((x, y, layer), 0.0) + dearer
                ctx.history["points"] = [*cold, *((x * spot, y * spot, spot, mm, layer) for (x, y, layer), mm in heat.items())]
                step, before, was = state.begin(), save(ctx, [idx, *crossed]), dict(bones)
                routed = [k for k in ctx.conns if state.status(k.idx) == "routed"]
                pads = ctx.others.lift(ctx, rs.get("crossed_pieces") or ())
                hung = {k.idx for k in routed if k.net in {pad.net for pad, _ in pads or ()}}
                for v in crossed:
                    rip(ctx, v)
                aside = crossed + cascade(ctx, crossed, before)
                laid = pads is not None and route(ctx, c, budget, **how(idx))["ok"] and \
                    all(ctx.others.put(ctx, pad, exclude=sites) for pad, sites in pads) and \
                    all(state.connected(i) for i in hung if state.status(i) == "routed")       # what teed onto a via that moved
                if not laid and (pads is None or pads):         # a supply pad finds no other place for its via: it keeps this one
                    state.rollback(step)
                    restore(ctx, before)
                    bones.clear()
                    bones.update(was)
                    walls.update(p for p in rs.get("crossed_pieces") or () if state.piece(p).protected)
                    queue.append(idx)
                    continue
                state.commit(step)
                for i, old in before.items():
                    saved.setdefault(i, old)
                for v in crossed:
                    price[v] = min(price.get(v, CONTEST_PRICE) * CONTEST_STEP, CONTEST_PRICE * 200)
                out["moved"] += len(aside)
                for v in sorted(aside, key=lambda i: rank(mem.conn(ctx, i))):      # at once, while the room it left is still there
                    route(ctx, mem.conn(ctx, v), budget, **how(v))
                aside = [v for v in aside if state.status(v) != "routed"]
                queue += [v for v in sorted([*aside, *(() if laid else (idx,))], key=lambda i: rank(mem.conn(ctx, i))) if v not in queue]
            now = state.score()
            if now < best:
                best, saved, best_bones, last = now, {}, dict(bones), out["turns"]
                state.commit(tok)
                tok = state.begin()
                out["after"] = len(missing())
            elif out["turns"] - last > CONTEST_PATIENCE * max(10, out["after"]):
                state.rollback(tok)         # it wandered off: from the best board again, at the prices learnt on the way
                restore(ctx, saved)
                bones.clear()
                bones.update(best_bones)
                saved, last = {}, out["turns"]
                tok = state.begin()
                out["restarts"] += 1
                queue = missing()
                turn = out["restarts"] % max(1, len(queue))
                queue = queue[turn:] + queue[:turn]
    finally:
        ctx.cfg.effort = effort
        ctx.history["points"] = cold
        state.rollback(tok)
        restore(ctx, saved)
        bones.clear()
        bones.update(best_bones)
    rep.routed, rep.failed = out["before"] - out["after"], out["after"]
    rep.score, rep.work = state.score(), budget.used - used0
    rep.notes.append(f"rip-up at rising prices: {out['before']} open connection(s) became {out['after']} in "
                     f"{out['turns']} turn(s), {out['moved']} moved")
    return rep
