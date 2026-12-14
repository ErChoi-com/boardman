"""Bring a routed board back to a clean DRC after an edit (a part moved, swapped or put on another net):
the copper that now collides is taken up and those connections are routed again."""
from __future__ import annotations

from .app import load, mcp, save

# DRC errors where copper of two nets meets or comes too close: the tracks and vias in them are ripped up
_COPPER = {"shorting_items", "clearance", "tracks_crossing", "solder_mask_bridge", "hole_clearance",
           "copper_edge_clearance", "track_width", "via_diameter", "annular_width", "hole_to_hole"}


def _trim_stubs(board_path: str) -> int:
    """Shorten each track whose free end hangs past the last point where its net joins it (a stub
    left by a tee onto its middle) back to that point. Returns how many were shortened."""
    import pcbnew
    from .guided_route import _drc_json
    ends = [(v["items"][0]["pos"]["x"], v["items"][0]["pos"]["y"]) for v in _drc_json(board_path).get("violations", [])
            if v.get("type") == "track_dangling" and v.get("items") and "pos" in v["items"][0]]
    if not ends:
        return 0
    b = load(board_path)
    b.BuildConnectivity()
    before = b.GetConnectivity().GetUnconnectedCount(False)
    nm = lambda p: (p.x / 1e6, p.y / 1e6)
    n = 0
    for t in [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]:
        for free, other, setter in ((t.GetStart(), t.GetEnd(), t.SetStart), (t.GetEnd(), t.GetStart(), t.SetEnd)):
            if not any(abs(nm(free)[0] - x) < 1e-3 and abs(nm(free)[1] - y) < 1e-3 for x, y in ends):
                continue
            seg = pcbnew.SEG(free, other)
            # points on this track where something else of its net connects, nearest the free end first
            hits = [q for u in b.GetTracks() if u is not t and u.GetNetCode() == t.GetNetCode()
                    and u.IsOnLayer(t.GetLayer())
                    for q in ((u.GetPosition(),) if u.Type() == pcbnew.PCB_VIA_T else (u.GetStart(), u.GetEnd()))
                    if seg.Distance(q) <= 1000 and q != free]
            if hits:
                setter(min(hits, key=lambda q: (q - free).EuclideanNorm()))
                n += 1
            break
    b.BuildConnectivity()
    if n and b.GetConnectivity().GetUnconnectedCount(False) == before:
        save(b, board_path)
        return n
    return 0


@mcp.tool()
def repair_routing(board_path: str) -> dict:
    """After editing a routed board (move_footprint, replace_footprint, a pin put on another net and
    synced): rips up the tracks and vias in copper DRC errors (shorts, clearance, crossings),
    removes dangling stubs, routes every connection left open (route_board), trims stubs the router
    leaves past a tee and re-places reference labels when silkscreen now overlaps. Tracks that are
    fine stay where they are. Returns what was done and the DRC counts afterwards (zones refilled)."""
    from .cli_tools import run_drc
    from .guided_route import remove_dangling, route_board
    from .pcb_more import delete_items, drc_violations
    v = drc_violations(board_path, severity="error", max_items=10000)
    rip = sorted({it["uuid"] for x in v["violations"] if x["type"] in _COPPER for it in x["items"]
                  if it.get("uuid") and it["description"].startswith(("Track", "Via", "Arc"))})
    if rip:
        delete_items(board_path, rip)
    stubs = remove_dangling(board_path)
    r = route_board(board_path)
    stubs += remove_dangling(board_path)
    trimmed = _trim_stubs(board_path)
    silk = drc_violations(board_path, types=["silk_overlap", "silk_over_copper", "silk_edge_clearance"])
    tidied = False
    if silk["count"]:
        from .layout import tidy_silkscreen
        tidy_silkscreen(board_path)
        tidied = True
    d = run_drc(board_path, refill_zones=True)
    return {"ripped_up": len(rip), "stubs_removed": stubs, "stubs_trimmed": trimmed,
            "routed": r.get("routed"), "total": r.get("total"), "failed": r.get("failed"),
            "silkscreen_tidied": tidied, "drc": {"violations": d["violations"], "unconnected": d["unconnected"]},
            "details": d.get("details", [])[:10]}
