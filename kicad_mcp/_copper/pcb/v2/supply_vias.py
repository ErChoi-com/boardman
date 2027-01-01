"""The vias that take supply pads down to their planes (power.py), as the core may move them."""
from __future__ import annotations

import math

from ..core.ripup import memory
from ..core.types import Ctx, Others, Piece, q


def _piece_map(ctx: Ctx) -> dict:
    return {p.id: p for p in ctx.state.pieces()}


def _dogbone_group(pmap: dict, p: Piece) -> list:
    """The protected power pieces that form one dog-bone with ``p`` (stub + via, joined end to end)."""
    pool = [x for x in pmap.values() if x.conn < 0 and x.protected and x.stage == "power" and x.net == p.net]
    group = {p.id: p}
    grew = True
    while grew:
        grew = False
        for x in pool:
            if x.id in group:
                continue
            for g in list(group.values()):
                ends_g = ((g.x1, g.y1), (g.x2, g.y2))
                ends_x = ((x.x1, x.y1), (x.x2, x.y2))
                if any(abs(a[0] - b[0]) < 2e-6 and abs(a[1] - b[1]) < 2e-6 for a in ends_g for b in ends_x):
                    group[x.id] = x
                    grew = True
                    break
    return [group[i] for i in sorted(group)]


def _dogbone_of(ctx: Ctx, pmap: dict, p: Piece):
    """(pad, pieces) of the dog-bone ``p`` belongs to: from power's book (``ctx.history['power']['dogbones']``)
    when it lists the piece, else from the geometry."""
    book = (ctx.history.get("power") or {}).get("dogbones") if isinstance(ctx.history.get("power"), dict) else None
    for name in sorted(book or ()):
        rec = book[name]
        ids = (rec.get("pieces") or ()) if isinstance(rec, dict) else ()
        if p.id in ids:
            pad = memory(ctx).pad(ctx, name)
            group = [pmap[i] for i in sorted(ids) if i in pmap]
            if pad is not None and group:
                return pad, group
    group = _dogbone_group(pmap, p)
    return _dogbone_pad(ctx, group), group


def _dogbone_pad(ctx: Ctx, group: list):
    """The pad a dog-bone serves: the pad of its net an end of its stub sits on (else the nearest within 3 mm)."""
    nid = ctx.oracle.net_id(group[0].net)
    pts = [(g.x1, g.y1) for g in group] + [(g.x2, g.y2) for g in group]
    best = None
    for pad in getattr(ctx.board, "pads", ()):
        if pad.net != nid:
            continue
        d = min(math.hypot(pad.x - x, pad.y - y) for x, y in pts)
        key = (round(d, 6), pad.name)
        if best is None or key < best[0]:
            best = (key, pad)
    return best[1] if best is not None and best[0][0] <= 3.0 else None


def _lift_dogbones(ctx: Ctx, pids) -> list | None:
    """Take out the dog-bones (a supply pad's stub and via) among these crossed pieces -> [(pad, where its vias stood)], or
    None when one belongs to no pad that could get another."""
    pmap, out, seen = _piece_map(ctx), [], set()
    for p in (pmap[i] for i in sorted(pids) if i in pmap):
        if not p.protected or p.id in seen:
            continue
        pad, group = _dogbone_of(ctx, pmap, p) if p.stage == "power" else (None, ())
        if pad is None:
            return None
        seen.update(g.id for g in group)
        out.append((pad, frozenset((q(g.x1), q(g.y1)) for g in group if g.kind == "via")))
        for g in group:
            ctx.state.remove(g.id)
    return out


class SupplyVias(Others):
    def holds(self, ctx: Ctx, net: str) -> bool:
        from . import pairs
        return bool(ctx.history.get("pairs")) and net in pairs.coupled_nets(ctx)

    def may_move(self, piece: Piece) -> bool:
        return piece.stage == "power" and piece.conn < 0

    def book(self, ctx: Ctx) -> dict:
        return (ctx.history.get("power") or {}).get("dogbones", {})

    def save(self, ctx: Ctx) -> dict:
        """{supply pad: (its record, whose via it hangs on)}."""
        return {key: (rec, rec.get("shares")) for key, rec in self.book(ctx).items()}

    def back(self, ctx: Ctx, saved: dict) -> None:
        """The ways kept free round a via that isn't there any more go, those round the ones that are back return."""
        from . import power
        now = self.book(ctx)
        for key, rec in now.items():
            if key not in saved or saved[key][0] is not rec:
                power._drop_spokes(ctx, rec)
        now.clear()
        for key, (rec, shares) in saved.items():
            now[key] = rec
            if shares:
                rec["shares"] = shares
        if now:
            power._gc(ctx)

    def lift(self, ctx: Ctx, pids) -> list | None:
        return _lift_dogbones(ctx, pids)

    def via(self, ctx: Ctx, pad) -> tuple:
        from . import power
        net = ctx.board.net_by_id[pad.net].name
        return (net, *power.via_of(ctx, pad), power._layer_of(pad))

    def put(self, ctx: Ctx, pad, **how):
        from . import power
        return power.place_dogbone(ctx, pad, **how)

    def tidy(self, ctx: Ctx) -> None:
        from . import power
        power._gc(ctx)

    def _pad(self, ctx: Ctx, conn):
        return next((p for p in ctx.board.pads if p.name == conn.a.pad and abs(p.x - conn.a.x) + abs(p.y - conn.a.y) < 1e-3), None)

    def served(self, ctx: Ctx, conn) -> bool:
        from . import power
        pad = self._pad(ctx, conn)
        return pad is not None and power.pad_key(ctx.board, pad) in self.book(ctx)

    def without(self, ctx: Ctx, conn):
        from . import power
        pad = self._pad(ctx, conn)
        return pad if pad is not None and power.needs_dogbone(ctx.board, pad) and power.pad_key(ctx.board, pad) not in self.book(ctx) else None
