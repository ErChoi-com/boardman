"""Built-in autorouter (no Java, no download): copper's guided / v2 router, vendored in _copper.

The router reads the board through a pcbnew worker subprocess, routes in pure Python, writes the
tracks in one transaction, runs KiCad's DRC and removes any copper DRC rejects. Same plan + same
board gives the same copper.
"""
from __future__ import annotations

from pathlib import Path

from .app import check_not_open, forget, mcp
from ._copper.mcp.registry import ours
from ._copper.project import Project


def _clean(d):
    """The router's answer minus private keys, its hints naming this server's tools."""
    if isinstance(d, str):
        return ours(d)
    if isinstance(d, dict):
        return {k: _clean(v) for k, v in d.items() if not str(k).startswith("_")}
    if isinstance(d, list):
        return [_clean(v) for v in d]
    if isinstance(d, (set, tuple)):
        return [_clean(v) for v in d]
    return d


def _pr(board_path: str) -> Project:
    p = Path(board_path)
    if p.suffix != ".kicad_pcb" or not p.exists():
        raise FileNotFoundError(f"{board_path} is not an existing .kicad_pcb")
    return Project.from_board(p)


@mcp.tool()
def route_board(board_path: str, nets: list[str] | None = None, ripup: str = "none", plan: dict | None = None,
                dry_run: bool = False) -> dict:
    """Autoroute with the built-in router (pure Python, nothing to install). Routes every unrouted
    connection; tracks already on the board are kept. KiCad's DRC checks the result and any copper it
    rejects is removed again, so what's left is clean.
    nets: only these nets (names or globs, e.g. ["SDA","SCL","/USB_D?"]).
    ripup: "none" (keep existing tracks) | "nets" (re-route `nets`) | "all" (start over).
    plan (optional, mm): {"order":[nets], "global":{"grid":0.1,"via_cost":..,"layers":[..],
      "time_budget_s": 5..600 (default 90)}, "nets":{"<net>":{"priority","width","layers","avoid":[[x0,y0,x1,y1]],
      "max_vias","skip"}}, "diff_pairs":[{"p","n","gap","width"}], "regions":[{"rect","cost"|"forbid"}]}.
      route_analyze returns a suggested plan to start from.
    Ground/power nets with a zone are left to the pour, so add the zone (add_zone) BEFORE routing. A
    ground net with 6 or more pads and no zone is not routed at all (listed under skipped with the
    reason; plan.nets[net].skip=false routes it as tracks), other nets with no zone are routed as
    tracks, and a zone added afterwards joins only the pads it happens to reach
    (run_drc(refill_zones=True) lists the rest as unconnected). A pad
    the run's own tracks close in from its pour is routed once more together with those nets
    (pour_rescue in the answer); with ripup='none' copper already on the board is never moved.
    Returns routed/total, failed connections with the reason, DRC counts and per-net length/vias.
    A snapshot of the board is kept in <project>/.kicad-mcp/snapshots before writing."""
    from ._copper.pcb.guided import session
    check_not_open(board_path)
    try:
        out = _clean(session.route(_pr(board_path), plan=plan, ripup=ripup, nets=nets, dry_run=dry_run))
        if out.get("written"):
            n = remove_dangling(board_path)
            if n:
                out["dangling_stubs_removed"] = n
    finally:
        forget(board_path)
    return out


def _drc_json(board_path: str) -> dict:
    import json
    import tempfile
    from .app import cli
    rep = Path(tempfile.mkdtemp(prefix="kmcp-dangle-")) / "drc.json"
    cli("pcb", "drc", "--format", "json", "--units", "mm", "--severity-all", "--refill-zones", "-o", str(rep),
        board_path, timeout=600)
    return json.loads(rep.read_text(encoding="utf-8"))


def remove_dangling(board_path: str, rounds: int = 4) -> int:
    """Delete the track/via stubs DRC calls dangling that join nothing. Each one is tried on its own
    against the board's connectivity and kept if taking it away opens a connection (a stub with a
    free end whose body still bridges two pieces of its net). Returns how many were removed."""
    from .app import load, save

    def opens(b) -> int:
        b.BuildConnectivity()
        return b.GetConnectivity().GetUnconnectedCount(False)

    original = Path(board_path).read_bytes()
    start = len(_drc_json(board_path).get("unconnected_items", []))
    removed, kept = 0, set()
    for _ in range(rounds):
        d = _drc_json(board_path)
        uu = {i["uuid"] for v in d.get("violations", []) if v.get("type") in ("track_dangling", "via_dangling")
              for i in v.get("items", [])[:1] if i.get("uuid")} - kept
        if not uu:
            break
        b = load(board_path)
        base = opens(b)
        junk = []
        for t in [t for t in b.GetTracks() if t.m_Uuid.AsString() in uu]:
            b.Remove(t)  # try without it, then always put it back: the board keeps owning it
            bridge = opens(b) > base
            b.Add(t)
            if bridge:
                kept.add(t.m_Uuid.AsString())
            else:
                junk.append(t)
        for t in junk:
            b.Delete(t)
        gone = len(junk)
        if not gone:
            break
        save(b, board_path)
        forget(board_path)
        removed += gone
    if removed and len(_drc_json(board_path).get("unconnected_items", [])) > start:  # never lose a connection
        Path(board_path).write_bytes(original)
        forget(board_path)
        return 0
    return removed


@mcp.tool()
def route_analyze(board_path: str, nets: list[str] | None = None, ripup: str = "none",
                  heatmap_png: str | None = None) -> dict:
    """Read-only routing analysis: net table (kind, pads, unrouted, class), pours, keep-outs,
    congestion hot spots, and `suggested_plan` (editable, pass it to route_board(plan=...)) with the
    plan schema. heatmap_png writes a congestion picture there (needs Pillow)."""
    from ._copper.pcb.guided import session
    return _clean(session.analyze(_pr(board_path), ripup=ripup, nets=nets, heatmap_path=heatmap_png))
