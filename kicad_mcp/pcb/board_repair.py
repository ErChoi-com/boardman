"""Bring a routed board back to a clean DRC after an edit (a part moved, swapped or put on another net):
the copper that now collides is taken up and those connections are routed again."""
from __future__ import annotations

from ..answer import first
from ..app import load, mcp, save

# DRC errors where copper of two nets meets or comes too close: the tracks and vias in them are ripped up
_COPPER = {"shorting_items", "clearance", "tracks_crossing", "solder_mask_bridge", "hole_clearance",
           "copper_edge_clearance", "track_width", "via_diameter", "annular_width", "hole_to_hole"}


def _trim_stubs(board_path: str) -> int:
    """Shorten each track DRC calls dangling whose free end hangs past the last point where its net
    joins it (a stub left by a tee onto its middle) back to that point. Kept only when no connection
    opens. Returns how many were shortened."""
    import pcbnew
    from .guided_route import _drc_json
    uu = {i["uuid"] for v in _drc_json(board_path).get("violations", []) if v.get("type") == "track_dangling"
          for i in v.get("items", []) if i.get("uuid")}
    if not uu:
        return 0
    b = load(board_path)
    b.BuildConnectivity()
    before = b.GetConnectivity().GetUnconnectedCount(False)
    tracks = list(b.GetTracks())
    pads = [p for fp in b.GetFootprints() for p in fp.Pads()]
    n = 0
    for t in [t for t in tracks if t.Type() == pcbnew.PCB_TRACE_T and t.m_Uuid.AsString() in uu]:
        net, layer = t.GetNetCode(), t.GetLayer()
        mine = [u for u in tracks if u is not t and u.GetNetCode() == net and u.IsOnLayer(layer)]

        def joined(q) -> bool:  # another track end, a via or a pad of the net is at q
            return any((u.GetPosition() - q).EuclideanNorm() <= 1000 if u.Type() == pcbnew.PCB_VIA_T else
                       u.HitTest(q, 1000) if u.Type() == pcbnew.PCB_ARC_T else   # on the curve, not its chord
                       pcbnew.SEG(u.GetStart(), u.GetEnd()).Distance(q) <= 1000 for u in mine) or \
                any(p.GetNetCode() == net and p.IsOnLayer(layer) and p.HitTest(q) for p in pads)
        for free, other, setter in ((t.GetStart(), t.GetEnd(), t.SetStart), (t.GetEnd(), t.GetStart(), t.SetEnd)):
            if joined(free) or not joined(other):
                continue
            seg = pcbnew.SEG(free, other)
            hits = [q for u in mine
                    for q in ((u.GetPosition(),) if u.Type() == pcbnew.PCB_VIA_T else (u.GetStart(), u.GetEnd()))
                    if seg.Distance(q) <= 1000 and (q - other).EuclideanNorm() > 1000]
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
    from ..checks.cli_tools import run_drc
    from .guided_route import remove_dangling, route_board
    from .pcb_more import delete_items, drc_violations
    v = drc_violations(board_path, severity="error", max_items=10000)
    tracks = {t.m_Uuid.AsString() for t in load(board_path).GetTracks()}        # by what it is, not by its name: "Arc" is a line of the outline too
    rip = sorted({it["uuid"] for x in v["violations"] if x["type"] in _COPPER for it in x["items"] if it.get("uuid") in tracks})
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
            "details": first(getattr(d["details"], "whole", d["details"]), 10)}
