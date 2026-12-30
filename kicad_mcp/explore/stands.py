"""check(layout=...): how a board's layout stands, judged as finish_board judges its own."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pcbnew

from . import told as T
from ..app import forget, load, mcp
from .explore_core import copy_design
from ..pcb.edge_silk import outline_of
from .finish import _across_edge, _measure


def _pads_off(b) -> set[str]:
    """Parts with a pad off the board, or a hole across its edge; one with no pads, off it by its middle."""
    edge = outline_of(b)
    return set() if edge is None else _across_edge(b) | {f.GetReference() for f in b.GetFootprints()
                                                         if not all(edge.Contains(p) for p in [q.GetPosition() for q in f.Pads()] or [f.GetPosition()])}


@mcp.tool()
def check_layout(board_path: str, constraints: dict | None = None) -> dict:
    """How a board's layout stands, routed or not, and what to change: finish_board's own judgement of a board as it is, nothing written.
    now: parts that overlap or lie off the board, connections open and rule errors (KiCad's own check, every net), placement limits missed,
    track length and vias, or the length of the shortest wires where nothing is routed. trouble: each open connection (which pads,
    what stands round the tighter end, the mm missing for a via), each limit missed (mm wanted and reached), where more track is wanted than fits, and
    `room`, which constraints.room takes. constraints: those it was laid out with, since what they keep free changes the gaps asked. look_at: what no rule calls an error and an engineer would want to see. next: what would help."""
    from ..pcb.layout import layout_report
    rep = layout_report(board_path)
    b = load(board_path)
    held = {f.GetReference() for f in b.GetFootprints() if f.IsLocked()}      # where a locked part stands is its owner's word
    rep["outside_outline"] = sorted(_pads_off(b) - held)        # a plug or a button may hang its body over the edge
    steer = {"constraints": constraints}
    work = Path(tempfile.mkdtemp(prefix="boardman-check-"))
    try:
        pcb = str(copy_design(board_path, work))        # KiCad's check fills the pours anew and saves them
        routed = any(t.Type() != pcbnew.PCB_VIA_T for t in load(pcb).GetTracks())
        m = _measure(pcb)
        t = T.trouble_of(pcb, steer) if rep["has_outline"] else {}
        facing = T.facing_in(pcb) if rep["has_outline"] else []
        now = {"unplaced": len(rep["outside_outline"]), "facing_in": len(facing), "overlaps": rep["overlaps"], "off_the_board": rep["outside_outline"], "open": m["open"] if routed else 0,
               "errors": m["errors"], "limits_missed": len(t.get("limits_missed") or ()),
               **({"tracks_mm": m["tracks_mm"], "vias": m["vias"]} if routed else {"wires_mm": rep["ratsnest_mm"], "not_routed": rep["unrouted_connections"]})}
        told = T.trouble(pcb, now, steer)
        look = T.look_at(pcb) if rep["has_outline"] else {}
    finally:
        forget()
        shutil.rmtree(work, ignore_errors=True)
    said = T.next_step(now, {**told, "facing_in": facing}, {}, "both" if any(f.IsFlipped() for f in load(board_path).GetFootprints()) else "top", None)
    fails = now["unplaced"] or now["facing_in"] or now["overlaps"] or now["open"] or now["errors"] or now["limits_missed"]
    if not rep["has_outline"]:
        said["next"] = ["the board has no outline yet: finish_board picks one, set(board_shape=...) draws one", *said.get("next", ())]
    return {"ok": bool(routed and not fails), "routed": routed, **said, "now": {k: v for k, v in now.items() if v not in ([], None)}, **told, **look}
