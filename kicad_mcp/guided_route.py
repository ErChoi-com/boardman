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
    connection; tracks already on the board are kept. KiCad's DRC checks the result and copper it
    rejects is removed again where that clears the error. `clean` says whether the board is finished
    (no connection open anywhere on it, skipped nets included, and no DRC error); when it is not, `warnings` says what is left and
    repair_routing is the next step.
    nets: only these nets (names or globs, e.g. ["SDA","SCL","/USB_D?"]).
    ripup: "none" (keep existing tracks) | "nets" (re-route `nets`) | "all" (start over).
    plan (optional, mm): {"order":[nets], "global":{"grid":0.1,"via_cost":..,"layers":[..],
      "time_budget_s": 5..600 (default 90; a work budget, the same result on any machine: about that
      many seconds on an idle 4-core machine, up to 5 x that + 60 s on a busy one; `seconds` is the time taken)}, "nets":{"<net>":{"priority","width","layers","avoid":[[x0,y0,x1,y1]],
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
    return _verdict(out, plan, board_path, dry_run)


def _verdict(out: dict, plan: dict | None, board_path: str | None = None, dry_run: bool = False) -> dict:
    """Say in the answer itself whether the board is finished: `clean` is True only with no connection
    open anywhere on the board (unrouted_after, which also counts nets the router skipped or was not
    asked to route) and no DRC error, and what stands in the way is a sentence in `warnings` (it used
    to be only numbers further down, under a docstring that promised a clean result). When the router
    ran no DRC (nothing to route) the board is checked here; `clean` is None only if that can't be done."""
    drc = out.get("drc") or {}
    errors, left = drc.get("errors"), out.get("unrouted_after")
    if errors is None and board_path and (not dry_run or out.get("nothing_to_route")):   # the board as it is on disk
        try:
            d = _drc_json(board_path)
            errors = sum(1 for v in d.get("violations", []) if v.get("severity") == "error")
            left = len(d.get("unconnected_items", []))
            out["drc"] = {**drc, "errors": errors, "unconnected": left}
        except Exception:   # noqa: BLE001  (kicad-cli missing or failing: said below, not hidden)
            pass
    if left is None:
        left = out.get("total", 0) - out.get("routed", 0)
    out["clean"] = None if errors is None else (errors == 0 and left == 0)
    notes = out.setdefault("warnings", [])
    would, still = ("would be ", "would still be open") if dry_run else ("are ", "are still open")
    if errors:
        notes.append(f"{errors} DRC error(s) {would}left on the board after routing ({out.get('routed')}/"
                     f"{out.get('total')} connections routed): it is not finished. repair_routing takes up the "
                     "copper DRC rejects and routes it again; run_drc lists each error")
    elif errors is None:
        notes.append("DRC did not run on the result, so `clean` is unknown: run run_drc before relying on it")
    if left:
        skipped = [f"{x.get('net')} ({x.get('reason')})" for x in out.get("skipped") or []]
        notes.append(f"{left} connection(s) {still} on the board"
                     + (f"; not routed on purpose: {', '.join(skipped)}" if skipped else "")
                     + ": see failed and skipped for each, with the reason")
    budget = ((plan or {}).get("global") or {}).get("time_budget_s", 90)
    secs = out.get("seconds")
    if isinstance(secs, (int, float)) and isinstance(budget, (int, float)) and secs > 1.5 * budget + 20:
        notes.append(f"took {secs} s against time_budget_s {budget}: the budget counts router work, not seconds "
                     "(a busy or slow machine takes longer, up to 5 x the budget + 60 s; the DRC runs come on top)")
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
