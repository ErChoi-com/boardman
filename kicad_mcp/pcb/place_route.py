"""Place, route, see where the router got stuck, make room there, place again: the loop that joins the placer and the router.

    1  place (layout.auto_place) and route (guided_route.route_board) a copy of the board
    2  KiCad's own check counts what is open, every net, and what breaks a rule
    3  placement_trouble turns each open connection into room that its parts lack (trouble.py), measured on the board that was just routed:
       what a part has there, and a lane more for each connection that found none. A part keeps the most it was ever short of
    4  the best layout so far is mended from where it stands with that room, by the same seed, and routed anew
    5  over when nothing is open, or when as many rounds as `patience` in a row brought nothing better

Better: fewer open connections, then fewer rule errors, then fewer limits missed. Time: rounds x (one routing + a short placement)."""
from __future__ import annotations

from pathlib import Path

from ..app import forget, mcp
from ..kicad.files import write_bytes


def judge(board_path: str) -> dict:
    """{open, errors} by KiCad's own check of the saved board: all nets, zones filled anew."""
    from .pcb_more import _drc_json
    d = _drc_json(board_path, refill=True)
    forget(board_path)
    return {"open": len(d.get("unconnected_items", [])), "errors": sum(v.get("severity") == "error" for v in d.get("violations", []))}


@mcp.tool()
def place_and_route(board_path: str, constraints: dict | None = None, rules: dict | None = None, sides: str = "top", seed: int = 0, effort: float = 1.0,
                    keep_placement: bool = False, patience: int = 2, rounds: int | None = None, route: dict | None = None) -> dict:
    """Place a board and route it, and where the router gets stuck make room and place again, round by round, until nothing is open or
    `patience` rounds in a row bring nothing better (rounds: at most so many). Before it: outline, zones for planes and pours, net classes; tracks that are there go.
    constraints, rules, sides, seed, effort: as auto_place takes them. keep_placement: start from the layout as it stands.
    route: arguments for route_board (plan, nets ...). The board is left as its best round made it.
    Answers {open, errors, limits_missed, rounds: [{open, errors, limits_missed, room}]}; open is KiCad's own count over all nets."""
    from ..app import load, save
    from .guided_route import route_board
    from .layout import auto_place
    from .place_board import placement_trouble
    f = Path(board_path)
    b = load(board_path)
    for t in list(b.GetTracks()):
        b.Delete(t)
    save(b, board_path)
    best, done, room, idle = None, [], dict((constraints or {}).get("room") or {}), 0
    placed = f.read_bytes()
    while True:
        k = len(done)
        write_bytes(f, placed)
        forget(board_path)
        if k or not keep_placement:
            cons = {**(constraints or {}), **({"room": room} if room else {})}
            auto_place(board_path, constraints=cons or None, rules={**(rules or {}), **({"start": "here"} if k else {})}, sides=sides, seed=seed,
                       effort=effort)
        now = f.read_bytes()
        route_board(board_path, **(route or {}))
        got = judge(board_path)
        trouble = placement_trouble(board_path)
        rank = got["open"], got["errors"], len(trouble["limits_missed"])
        done.append({**got, "limits_missed": rank[2], "room": dict(room)})
        if best is None or rank < best[0]:
            best, placed, idle = (rank, f.read_bytes(), trouble), now, 0
        else:
            idle += 1
        if not best[0][0] or idle >= patience or len(done) == rounds:
            break
        was = dict(room)
        for ref, mm in trouble["room"].items():
            room[ref] = max(room.get(ref, 0.0), mm)
        if room == was:         # nothing new to go by: the same seed would only do the same again
            break
    write_bytes(f, best[1])
    forget(board_path)
    return {"open": best[0][0], "errors": best[0][1], "limits_missed": best[2]["limits_missed"], "still_open": best[2]["open"], "rounds": done,
            "best_round": min(range(len(done)), key=lambda i: (done[i]["open"], done[i]["errors"], done[i]["limits_missed"]))}
