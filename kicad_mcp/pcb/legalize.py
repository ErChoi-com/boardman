"""From where the parts came to rest (settle.py) to places on the grid that keep every rule: first fit, the largest first.

    1. connectors go to the edge they came to rest at, in the order along it; an antenna to the edge it can point out of
    2. every other part, the largest first, goes to the legal place nearest where it came to rest: the grid is searched outwards in
       rings, and a place that keeps the part's limits beats any that doesn't. A chip counts with its capacitors, which are laid
       out as one block (decaps.py) as soon as it is down
    3. what found no place goes to the head of the queue and all is set down again, for as long as fewer are left over each time

First fit by falling size is the usual way to pack (bin packing) and, by distance from an ideal place, how chip placers make a layout
legal (Tetris). It knows no roles and no special parts: size, goal and limits decide. Time grows with parts x places looked at x
neighbours; a place is looked at only as far out as the first legal ones are."""
from __future__ import annotations


def order(pl, parts, first) -> list:
    """The parts by falling size, those in `first` before them. Ties go by pins and place, not by name."""
    size = {p.ref: p.area() + sum(c.area() for c in (pl.blocks.of.get(p.ref, ()) if pl.blocks else ())) for p in parts}
    turn = {ref: k for k, ref in enumerate(first)}
    return sorted(parts, key=lambda p: (turn.get(p.ref, len(turn)), -round(size[p.ref], 3), -len(p.pads), *(round(v, 3) for v in pl.goals.get(p.ref, (0, 0)))))


def set_down(pl, first=(), tied: bool = False) -> list[str]:
    """Places every part of placer pl that isn't fixed; returns the refs that found no place. pl.goals says where each came to rest.
    tied: what a limit holds to a part that is down goes next, the shortest leash first (Prim's order over the graph of limits), before
    bigger parts can take the room it needs."""
    pl.place_connectors([p for p in pl.parts if p.role == "connector" and not p.fixed], [])
    for p in order(pl, [p for p in pl.parts if p.antenna and not p.fixed and not p.placed], first):
        pl._place_antenna(p)
    inside = pl.blocks.refs if pl.blocks else set()
    todo = order(pl, [p for p in pl.parts if not p.fixed and not p.placed and p.ref not in inside], first)
    leash = {}
    for lim in pl.limits if tied else ():
        if lim[5] == "max":
            for a, b in ((lim[1], lim[3]), (lim[3], lim[1])):
                leash.setdefault(a, []).append((lim[6], b))
    late = []       # capacitors whose block didn't fit whole: one by one, after what is bigger
    while todo:
        held = [(min(mm for mm, b in leash[p.ref] if pl.by_ref[b].placed), k) for k, p in enumerate(todo) if any(pl.by_ref[b].placed for _, b in leash.get(p.ref, ()))]
        p = todo.pop(min(held)[1] if held else 0)
        r = pl.search(p) or pl.search_below(p)
        if not r:
            pl.pin_in_place(p)
            continue
        pl.commit(p, *r[:4])
        caps = pl.blocks.of.get(p.ref, ()) if pl.blocks else ()
        if caps and not any(c.placed for c in caps) and not pl.lay_block(p):
            late += caps
    for p in order(pl, late + [p for p in pl.parts if not p.placed and not p.fixed and p not in late], first):
        r = pl.search(p) or pl.search_below(p)
        pl.commit(p, *r[:4]) if r else pl.pin_in_place(p)
    return list(pl.unplaced_refs)


def stay_put(pl) -> list[str]:
    """Every part goes back to where it already stands, the largest first; what isn't legal there goes to the nearest place that is.
    For a layout that is to be worked on, not made anew. Returns the refs that found no place."""
    movable = [p for p in pl.parts if not p.fixed]
    pl.goals = {p.ref: ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2) for p in movable for r in (p.rect(),)}
    pl.goal_sides = {p.ref: p.stood for p in movable if p.stood in p.sides}
    left = []
    for p in order(pl, movable, ()):
        side = p.stood if p.stood in p.sides else p.side
        p.edge = pl.nearest_edge(p) if p.role == "connector" or p.antenna else None
        p.overhang = p.edge if p.edge_hint else None
        if pl.legal(p, p.x, p.y, p.rot, side):
            pl.commit(p, p.x, p.y, p.rot, side)
        else:
            left.append(p)
    for p in left:
        r = pl.search(p) or pl.search_below(p)
        pl.commit(p, *r[:4]) if r else pl.pin_in_place(p)
    return list(pl.unplaced_refs)
