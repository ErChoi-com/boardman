"""S4 detail: each connection its own way (core/way.py), in ``rank`` order, the most constrained corridor first within equal plan rank; the two nets of
a coupled pair as one object (pairs.py)."""
from __future__ import annotations

from ..core import window as wnd
from ..core.pieces import is_open
from ..core.types import CHARGE_PATTERN, Budget, Ctx, StageReport
from ..core.way import _fail, _stats, emit, layer_width, pattern, route_conn  # noqa: F401 — the others go on by this module's name

PAIR_CAP = 300_000            # work units one coupled-pair attempt may use (its own allowance, 1.5 s of budget)


def _pair_jobs(ctx: Ctx) -> dict:
    """{connection index: pairs.PairJob} of the coupled differential pairs; {} without constraints (every board
    that names no pair, ``global.constraints: off | report``) and when ``pairs.py`` is not in the build."""
    global _pairs
    cons = getattr(ctx.x, "cons", None)
    if cons is None or not cons.coupled_pairs():
        return {}
    if _pairs is None:
        try:
            from . import pairs as _p
        except Exception:  # noqa: BLE001
            return {}
        _pairs = _p
    try:
        return _pairs.job_map(ctx)
    except Exception:  # noqa: BLE001 — a pair that cannot be set up is two nets, as before
        return {}


_pairs = None


def order(ctx: Ctx, only=None) -> list:
    """Connections in detail order: plan rank, then most corridor overflow first, then ``rank``."""
    pick = None if only is None else set(only)
    cs = [c for c in ctx.conns if pick is None or c.idx in pick]
    cor = ctx.corridors or {}

    def key(c):
        ov = cor[c.idx].overflow if c.idx in cor else 0.0
        return (c.rank[:1] if c.rank else (), -ov, c.rank, c.idx)
    return sorted(cs, key=key)


def run(ctx: Ctx, budget: Budget, only: list[int] | None = None, max_failed: int | None = None) -> StageReport:
    """Route every connection between two pads that is not routed yet (``only``: these connection indexes). A pad's way to its pour comes after
    them (engine.join_pads).
    ``max_failed``: stop (``data['aborted']``) once more pad-to-pad connections than this have failed for a
    reason other than budget — the engine's via-frugal trial gives up early on a board that is not easy."""
    st = _stats(ctx)
    state = ctx.state
    snap = {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v) for k, v in st.items()}
    used0 = budget.used
    b0, h0 = wnd.STATS["builds"], wnd.STATS["hits"]
    rep = StageReport(name="detail")
    todo = [c for c in order(ctx, only) if state.status(c.idx) != "routed" and not is_open(c.b)]
    how = {"pattern": 0, "window": 0, "already": 0}
    codes = {}
    failed = []
    hard = 0
    aborted = False
    pairs_n = [0, 0]
    pairs_work = 0
    pairs_tried = set()
    pair_jobs = _pair_jobs(ctx)
    for k, conn in enumerate(todo):
        if budget.left() < CHARGE_PATTERN:
            r = {"ok": False, "fail": _fail(ctx, conn, {"reason": "budget"}, [], budget)}
        else:
            job = pair_jobs.get(conn.idx)
            if job is not None and state.status(conn.idx) != "routed" and (job.p, job.n) not in pairs_tried:
                pairs_tried.add((job.p, job.n))
                # a coupled differential pair: both nets as one object (design §14.8). When that is refused
                # nothing was added, and this connection and its partner are routed one by one as before
                # the attempt has its own allowance: a pair that cannot be coupled must not cost the other
                # connections their search budget (measured on cm5_minima: interface notes, step C)
                pb = Budget(PAIR_CAP)
                pr = _pairs.route_pair(ctx, job, pb)
                pairs_work += pb.used
                pairs_n[0 if pr["ok"] else 1] += 1
            r = route_conn(ctx, conn, budget)
        if r["ok"]:
            rep.routed += 1
            how[r["how"]] = how.get(r["how"], 0) + 1
        else:
            rep.failed += 1
            codes[r["fail"]["code"]] = codes.get(r["fail"]["code"], 0) + 1
            state.set_status(conn.idx, "failed", r["fail"])
            f = r["fail"]
            if f["code"] not in ("budget", "layer_pad", "outside"):
                hard += 1
            failed.append({"conn": conn.idx, "net": conn.net, "from": conn.a.pad, "to": conn.b.pad,
                           "reason": f["reason"], "code": f["code"], "where": f["where"],
                           "blocked_by": f["blocked_by"], "static_share": f["static_share"], "tried": f["tried"],
                           "probe": f["probe"]})
            if max_failed is not None and hard > max_failed:
                aborted = True
                break
        if ctx.progress is not None:
            try:
                ctx.progress((k + 1) / len(todo), f"detail {k + 1}/{len(todo)}: {conn.net}")
            except Exception:  # noqa: BLE001  (a progress callback must never break routing)
                pass
    rep.work = budget.used - used0
    try:
        rep.score = state.score()
    except Exception:  # noqa: BLE001
        pass
    d = {k: (st[k] - snap[k]) for k in st if isinstance(st[k], (int, float))}
    sizes = sorted(st["search_sizes"][len(snap["search_sizes"]):])
    d["median_expansions"] = sizes[len(sizes) // 2] if sizes else 0
    d["window_builds"] = wnd.STATS["builds"] - b0
    d["window_cache_hits"] = wnd.STATS["hits"] - h0
    tot = d["build_s"] + d["search_s"] + d["emit_s"] + d["pattern_s"]
    d["build_share"] = round(d["build_s"] / tot, 3) if tot > 0 else 0.0
    for k in ("build_s", "search_s", "emit_s", "pattern_s"):
        d[k] = round(d[k], 3)
    d["joins"] = {k: v - snap["joins"].get(k, 0) for k, v in sorted(st["joins"].items())}
    d["failed"] = failed
    d["hard_failed"] = hard
    if aborted:
        d["aborted"] = True
    d["how"] = how
    d["fail_codes"] = dict(sorted(codes.items()))
    rep.data = d
    rep.notes.append(f"{how['pattern']} by pattern, {how['window']} by window search, {rep.failed} failed; "
                     f"{d['windows']} windows, {d['searches']} searches, median {d['median_expansions']} expansions")
    if pairs_n[0] or pairs_n[1]:
        d["pairs"] = {"coupled": pairs_n[0], "sequential": pairs_n[1]}
        if pairs_work:
            d["pairs"]["work"] = pairs_work
        rep.notes.append(f"{pairs_n[0]} differential pair connection(s) laid as coupled lanes"
                         + (f", {pairs_n[1]} routed as two nets (the constraints block says why)" if pairs_n[1] else ""))
    if codes.get("budget"):
        rep.notes.append(f"{codes['budget']} connection(s) not finished for lack of budget")
    if d["necked"]:
        rep.notes.append(f"{d['necked']} connection(s) routed at neck width (target_w keeps the full width)")
    if budget.spent_out():
        rep.notes.append("detail budget used up")
    return rep
