"""Taking tracks up and laying them again: what a rip costs, what hangs on it, and ``contest``, which does it over the whole board at rising prices.

Works on connections between points and the copper laid for them. What else lies on the board and may move (a supply pad's via, a way out of a
fine-pitch part) is asked of ``ctx.others``."""
from __future__ import annotations

from . import way
from .pieces import is_open
from .types import PROTECT_FACTOR, Budget, ConnV2, Ctx, Piece, StageReport

BASE_RIP_MM = 4.0          # price of ripping one connection of minimum width that runs straight
LOG_MAX = 400
CONTEST_PRICE = 80.0       # rip-up over the whole board (``contest``): factor on a connection's rip price at first ...
CONTEST_STEP = 1.3         # ... and what it is multiplied by each time the connection had to move
CONTEST_PATIENCE = 6       # ... turns without a better board, per connection still open, before it goes back to the best one
HEAT = 0.02                # ... what a spot costs everybody more each time it was fought over, in vias (``via_worth``): a tenth of a first crossing,
SPOT = 0.5                 # ... and its size, in lanes: at a whole one the price also fell on the way beside it, the one to be taken
CONTEST_EFFORT = 12.0      # ... and how much more a search may look at: at these prices it looks everywhere before it rips


# ── memory that survives between calls on one board (ctx.history['repair']) ──────────────────────────
class Memory:
    """Tabu list, rip history and what each ladder found. One per Ctx, kept in ``ctx.history['repair']``."""

    def __init__(self):
        self.tabu: set = set()            # (conn, frozenset(victims)) and ('perm', frozenset(cluster))
        self.blame: dict = {}             # tabu key -> victims that could not be re-routed
        self.rip_hist: dict = {}          # victim conn (or ('res', net)) -> mm
        self.ripped: dict = {}            # conn -> times ripped as a victim
        self.mincut: dict = {}            # conn -> [victim conn, ...] in discovery order
        self.contested: dict = {}         # conn -> [conn, ...] second-level blockers (what the victims fight)
        self.spots: dict = {}             # conn -> [(x, y, layer), ...] where it crossed its victims
        self.tried: dict = {}             # conn -> [ladder step, ...]
        self.probe: dict = {}             # conn -> probe()
        self.channel: dict = {}           # conn -> {'conns': [...], 'nets': [...]} exhausted permutation
        self.static_cut: set = set()      # conns with no path even through every rippable piece
        self.starved: set = set()         # conns whose ladder was cut short by the budget
        self.fails: dict = {}             # conn -> last hard-search fail record (when the state keeps none)
        self.chain = {"rips": set(), "ripped": {}}   # kept chains this run: (ripper, ripped) pairs, conn -> moves
        self.feedback_loops = 0
        self.piece_info = None            # does detail report crossed piece ids? None = not known yet
        self.stats = {"route_calls": 0, "soft_searches": 0, "rips": 0, "accepted": 0, "rollbacks": 0,
                      "tabu_hits": 0, "perm_orders": 0, "perm_solved": 0, "rescued": 0, "feedback_gain": 0}
        self.log: list = []               # what each rung did, newest last (bounded; StageReport.data['log'])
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

    def event(self, kind: str, conn: int, **kw) -> None:
        if len(self.log) < LOG_MAX:
            e = {"step": kind, "conn": conn}
            e.update(kw)
            self.log.append(e)

    def note(self, idx: int, step: str) -> None:
        t = self.tried.setdefault(idx, [])
        if step not in t:
            t.append(step)

    def push(self, table: dict, idx: int, items) -> None:
        lst = table.setdefault(idx, [])
        for it in items:
            if it not in lst:
                lst.append(it)


def memory(ctx: Ctx) -> Memory:
    m = ctx.history.get("repair")
    if not isinstance(m, Memory):
        m = ctx.history["repair"] = Memory()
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


def fail_of(ctx: Ctx, idx: int):
    """The fail record of a connection: RouteState has no getter in design §9, so every likely spelling is tried."""
    st = ctx.state
    f = getattr(st, "fail", None)
    if callable(f):
        try:
            r = f(idx)
            if r:
                return r
        except Exception:  # noqa: BLE001
            pass
    for name in ("fails", "fail_info", "failed"):
        d = getattr(st, name, None)
        if isinstance(d, dict) and d.get(idx):
            return d[idx]
    return memory(ctx).fails.get(idx)


def set_failed(ctx: Ctx, idx: int, fail: dict | None) -> None:
    ctx.state.set_status(idx, "failed", fail)
    if fail is not None:
        memory(ctx).fails[idx] = fail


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
        into[i] = (ctx.state.status(i), fail_of(ctx, i), c.a, c.b, ctx.corridors.get(i))
    return into


def restore(ctx: Ctx, saved: dict) -> None:
    mem = memory(ctx)
    for i in sorted(saved):
        st, fail, a, b, cor = saved[i]
        c = mem.conn(ctx, i)
        c.a, c.b = a, b
        if cor is None:
            ctx.corridors.pop(i, None)
        elif ctx.corridors.get(i) is not cor:
            ctx.corridors[i] = cor
        if st == "failed":
            set_failed(ctx, i, fail)
        elif ctx.state.status(i) != st:
            ctx.state.set_status(i, st)


def route(ctx: Ctx, conn: ConnV2, budget: Budget, *, record: bool = True, **kw) -> dict:
    """way.route_conn, normalised. A hard success marks the connection routed."""
    mem = memory(ctx)
    mem.stats["route_calls"] += 1
    r = dict(way.route_conn(ctx, conn, budget, **kw) or {})
    r["ok"] = bool(r.get("ok"))
    r["crossed"] = {int(k): v for k, v in (r.get("crossed") or {}).items()}
    r.setdefault("pieces", [])
    if r["ok"] and not r["crossed"]:
        ctx.state.set_status(conn.idx, "routed")
    elif record and not kw.get("soft_cost") and r.get("fail"):
        mem.fails[conn.idx] = r["fail"]
    return r


def rip(ctx: Ctx, idx: int, also=frozenset()) -> list:
    """Remove the unprotected pieces of a connection (escape stubs stay unless named in ``also``)."""
    out = []
    for p in sorted(ctx.state.pieces(conn=idx), key=lambda p: p.id):
        if p.protected and p.id not in also:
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


def loose_trees(ctx: Ctx) -> bool:
    """Does this run work on trees the v1 search laid (``x.v1_trees``: the engine's second opinion)? There a
    connection's copper joins clusters, not the two pads it names, and the two rules below apply. On trees the
    window search laid they do not pay (measured: 2 connections lost on one 6-layer board, 1 on two others)."""
    return bool(getattr(ctx.x, "v1_trees", False))


def still_connected(ctx: Ctx, idx: int) -> bool:
    """Is a routed connection still joined after a rip? By the strict rule, or by KiCad's (an end inside the other
    piece's copper): copper laid by the v1 search joins that way, and a connection that never touched the ripped
    copper must not be dragged along."""
    if ctx.state.connected(idx):
        return True
    if not loose_trees(ctx):
        return False
    try:
        return bool(ctx.state.connected(idx, loose=True))
    except TypeError:                                    # a state without the loose rule
        return False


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
            if not still_connected(ctx, c.idx):
                save(ctx, [c.idx], saved)
                rip(ctx, c.idx)
                extra.append(c.idx)
                changed = True
    return extra


# ── rip price ───────────────────────────────────────────────────────────────────────────────────────
def rip_price(ctx: Ctx, victim: int, piece: Piece | None = None) -> float:
    """mm of detour the failed connection may spend to avoid ripping ``victim`` (design §4.9 step 1):
    ``4 mm x (w / w_min) x (8 if protected) / max(1, routed_len / est) + history``.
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
        hist = mem.rip_hist.get(victim, 0.0)
    else:
        w = piece.w if piece is not None and piece.kind == "seg" else wmin
        ratio = 1.0
        hist = mem.rip_hist.get(("res", piece.net if piece is not None else ""), 0.0)
    price = BASE_RIP_MM * max(1.0, w / wmin)
    if piece is not None and piece.protected:
        price *= PROTECT_FACTOR
    return price / ratio + hist


def soft_table(ctx: Ctx, conn: ConnV2, protected_ok: bool, hard: frozenset = frozenset()) -> dict:
    """piece id -> rip price for every piece the failed connection may cross. Pieces left out stay hard:
    its own net, plan-protected nets, reservations nobody can re-place, and the connections in ``hard``."""
    prices: dict = {}
    table: dict = {}
    prot: dict = {}
    for p in ctx.state.pieces():
        if p.net == conn.net or p.conn in hard:
            continue
        if p.net not in prot:
            prot[p.net] = held(ctx, p.net)
        if prot[p.net]:
            continue
        if p.protected:
            if not protected_ok or not ctx.others.may_move(p):
                continue
        elif p.conn < 0:
            continue
        if p.conn < 0:
            table[p.id] = rip_price(ctx, -1, p)
            continue
        base = prices.get(p.conn)
        if base is None:
            base = prices[p.conn] = rip_price(ctx, p.conn)
        table[p.id] = base * PROTECT_FACTOR if p.protected else base
    return table


def pricer(table: dict):
    """The soft_cost way.route_conn takes: callable(Piece) -> mm, None = this piece stays hard."""
    return lambda piece: table.get(piece.id)


def contest(ctx: Ctx, budget: Budget) -> StageReport:
    """Rip-up and re-route over the whole board (Freerouting's batch pass, PathFinder's rising prices).

    Every rung above keeps a change only when it leaves no more open than before, so a board where ten connections
    crowd one channel stays as it is: each single repair opens another. Here the open connections stand in a queue;
    the next one takes the cheapest way, through other nets' copper where going round is dearer, and what it pushed
    aside is laid again at once or goes to the end of the queue. Moving a connection gets dearer each time it had to
    move, and a spot gets dearer for everybody each time it was fought over, so nets with another way take it and the
    crowd thins out. The number of open connections may rise on the way: the best board seen is
    what stays, so this never ends worse than it began. Fixed copper and pairs are not moved; the escapes
    of fine-pitch parts are (``Others.free``), and a supply pad's via is where the pad has another place for one.
    ``data``: {'before', 'after', 'turns', 'moved'}"""
    mem = memory(ctx)
    state = ctx.state
    rep = StageReport(name="contest")
    used0 = budget.used
    signals = [c for c in ctx.conns if not is_open(c.b)]
    pours = frozenset(c.idx for c in ctx.conns if is_open(c.b))     # a pad's way into its plane: no search lays it again

    def missing():
        return [c.idx for c in sorted(signals, key=rank) if state.status(c.idx) != "routed"]

    queue = missing()
    out = rep.data = {"before": len(queue), "after": len(queue), "turns": 0, "moved": 0, "restarts": 0}
    how = {"lateral": via_worth(ctx), "record": False}
    spot, dearer = SPOT * lane(ctx), HEAT * via_worth(ctx)
    price: dict = {}                    # connection -> factor on its rip price
    idle = last = 0
    ctx.others.free(ctx)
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
                    for pid, v in soft_table(ctx, c, True, pours).items() if pid not in walls}
            rs = route(ctx, c, budget, soft_cost=pricer(soft), **how)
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
                laid = pads is not None and route(ctx, c, budget, **how)["ok"] and \
                    all(ctx.others.put(ctx, pad, exclude=sites) for pad, sites in pads) and \
                    all(still_connected(ctx, i) for i in hung if state.status(i) == "routed")       # what teed onto a via that moved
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
                    route(ctx, mem.conn(ctx, v), budget, **how)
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
