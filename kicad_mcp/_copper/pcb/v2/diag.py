"""The answer's record of a connection that stays open: which pads, why, where, and what stands in the way."""
from __future__ import annotations

from ..core.types import Blocker, ConnV2, Ctx


def _blocker_names(ctx, items, own) -> list[str]:
    """What a stage recorded as blockers (net names, Blockers, piece ids, or (one of those, count)) as names, the most often met first."""
    score = {}
    for it in items or []:
        count = 1.0
        if isinstance(it, (tuple, list)) and len(it) == 2 and isinstance(it[1], (int, float)):
            it, count = it[0], float(it[1])
        if isinstance(it, Blocker):
            it = it.net or (it.tag if isinstance(it.tag, str) else None)
        elif isinstance(it, int):
            piece = ctx.state.piece(it)
            it = piece.net if piece is not None else None
        if it and it != own:
            score[it] = score.get(it, 0.0) + count
    return sorted(score, key=lambda n: -score[n])


def failure(ctx: Ctx, conn: ConnV2, fail: dict) -> dict:
    """The failed[] entry of one connection. blocked_by: names in the way; mincut_nets: routed nets that would have to move;
    static_share: how much of what is in the way can't move; tried: the searches made; cut: the gap that is too small, if one was found."""
    a, b = conn.a, conn.b
    where = fail.get("where") or (a.x, a.y)
    cut = fail.get("cut")
    return {"net": conn.net, "conn": conn.idx,
            "from": a.pad or f"({round(a.x, 2)}, {round(a.y, 2)})",
            "to": b.pad or ("pour" if conn.role == "plane" else f"({round(b.x, 2)}, {round(b.y, 2)})"),
            "_a": (a.x, a.y), "_b": (b.x, b.y),
            "reason": str(fail.get("reason") or "not routed"), "where": [round(where[0], 2), round(where[1], 2)],
            "blocked_by": _blocker_names(ctx, fail.get("blocked_by"), conn.net)[:6],
            "mincut_nets": [n for n in dict.fromkeys(fail.get("mincut_nets") or []) if n != conn.net][:8],
            "static_share": round(float(fail.get("static_share") or 0.0), 2),
            "tried": [str(t) for t in fail.get("tried") or []],
            "cut": vars(cut) if hasattr(cut, "capacity_mm") else cut}
