"""Place, route, and go on until the board is whole: the loop round arrange_board and the router. Two ways out when something stays open:

    room    where the router got stuck, the parts there get a condition that keeps more room round them, and the same layout is worked on
            from where it stands (placement_trouble says which parts and how much)
    seed    when a round of that brings nothing better, the next seed, from the first one on in order

Better is: fewer open connections, then fewer errors, by KiCad's own check of the saved board, then fewer conditions missed. A seed is
dropped as soon as making room no longer makes it better. What fails on every seed is told apart: it is the design's fault, not the
layout's. The same board, conditions and seeds go the same way every time."""
from __future__ import annotations

from pathlib import Path

from ..app import forget, load, mcp, save
from ..kicad.files import write_bytes
from .place_route import judge


@mcp.tool()
def arrange_and_route(board_path: str, conditions: list | None = None, sides: str = "top", keep: list | None = None, seed: int = 0, seeds: int = 4, rounds: int = 3,
                      keep_learned: bool = False, grid_mm: float = 0.5, effort: int = 50, route: dict | None = None) -> dict:
    """Place a board to its conditions (as arrange_board does), route it, and where the router gets stuck make room and try again; when that no
    longer helps, go on to the next seed, until nothing is open or `seeds` seeds are used up. rounds: tries for each seed at most.
    keep_learned: the next seed starts with the room that the last one was found to need. effort: as arrange_board's. route: arguments for route_board.
    Before it: outline, zones for planes and pours, net classes; tracks that are there go. The board is left as its best try made it.
    Answers {open, errors, missed, best: {seed, round}, tries: [...], open_on_every_seed: nets that no seed could join}."""
    from .arrange_board import arrange_board
    from .guided_route import route_board
    from .place_board import placement_trouble
    f = Path(board_path)
    b = load(board_path)
    for t in list(b.GetTracks()):
        b.Delete(t)
    save(b, board_path)
    bare, tries, best, always, room = f.read_bytes(), [], None, None, {}
    for s in range(seed, seed + seeds):
        here, placed = None, bare
        room = room if keep_learned else {}
        for k in range(rounds):
            write_bytes(f, placed)
            forget(board_path)
            more = [{"quantity": "gap", "of": [ref, "*"], "lower": round(mm, 2), "hard": False, "why": "the router found no way out there", "from": "formula"} for ref, mm in sorted(room.items())]
            got = arrange_board(board_path, [*(conditions or []), *more], sides, keep, s, grid_mm, mend=k > 0, effort=effort)
            now = f.read_bytes()
            route_board(board_path, **(route or {}))
            seen, trouble = judge(board_path), placement_trouble(board_path)
            rank = seen["open"], seen["errors"], len(got["missed"]) + len(got["unplaced"])
            tries.append({"seed": s, "round": k, "open": rank[0], "errors": rank[1], "missed": rank[2], "room": dict(room), "nets_open": sorted({o["net"] for o in trouble["open"]})})
            if best is None or rank < best[0]:
                best = rank, len(tries) - 1, f.read_bytes()
            if rank[0] == 0 or here is not None and rank >= here:
                break
            here, placed = rank, now
            room = {ref: max(room.get(ref, 0.0), trouble["room"].get(ref, 0.0)) for ref in {*room, *trouble["room"]}}
        nets = set.intersection(*(set(t["nets_open"]) for t in tries if t["seed"] == s))
        always = nets if always is None else always & nets
        if best[0][0] == 0:
            break
    write_bytes(f, best[2])
    forget(board_path)
    win = tries[best[1]]
    return {"open": best[0][0], "errors": best[0][1], "missed": best[0][2], "best": {"seed": win["seed"], "round": win["round"]}, "seeds_tried": len({t["seed"] for t in tries}), "tries": tries,
            "open_on_every_seed": sorted(always)}
