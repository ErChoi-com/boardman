"""Specctra exchange with an external autorouter: export_dsn writes the board as DSN, import_ses reads a
routed session (.ses) back in, keeping the tracks already drawn and never moving a part.

boardman routes with its built-in router (route_board). These tools are for a user who routes in
another program. The SES locking and placement stripping are adapted from mixelpixx/KiCAD-MCP-Server
(its python/commands/freerouting.py, MIT, Copyright (c) 2024 mixelpixx).
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

import pcbnew

from ..app import load, mcp, save


# ----------------------------------------------------------------------------- s-expr helpers
def _sexpr_end(text: str, start: int) -> int:
    """Index just past the parenthesised expression opening at text[start]; quotes respected."""
    depth, in_str = 0, False
    for i in range(start, len(text)):
        ch = text[i]
        if ch == '"':
            in_str = not in_str
        elif in_str:
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


_PLACEMENT_RE = re.compile(r"\(placement(?=[\s)])")


def _strip_ses_placement(ses: str) -> str:
    """Drop the SES (placement ...) block: ImportSpecctraSES aborts the whole import when a placed
    reference isn't unique on the board, and routing a board never moves its parts."""
    m = _PLACEMENT_RE.search(ses)
    if not m:
        return ses
    end = _sexpr_end(ses, m.start())
    return ses if end < 0 else ses[:m.start()] + ses[end:]


def _api_ok(result) -> bool:
    return result is True or (type(result) is int and result == 0)


# ----------------------------------------------------------------------------- tools
@mcp.tool()
def export_dsn(board_path: str, dsn_path: str | None = None) -> str:
    """Export the board as a Specctra DSN file, for an external autorouter.
    Net classes from the .kicad_pro become DSN classes with their widths and clearances."""
    b = load(board_path)
    out = Path(dsn_path) if dsn_path else Path(board_path).with_suffix(".dsn")
    if not _api_ok(pcbnew.ExportSpecctraDSN(b, str(out))):
        raise RuntimeError("ExportSpecctraDSN failed (does the board have an Edge.Cuts outline?)")
    return str(out)


def _import(board_path: str, ses_path: Path, keep_routed_nets: bool) -> dict:
    b = load(board_path)
    before = sum(1 for _ in b.GetTracks())
    ses = _strip_ses_placement(ses_path.read_text(encoding="utf-8", errors="replace"))
    tmp = Path(tempfile.mkdtemp(prefix="kicad_ses_")) / ses_path.name
    tmp.write_text(ses, encoding="utf-8")
    # ImportSpecctraSES deletes every unlocked track before adding the session's wires. Lock what's
    # there so existing routing survives, then put the lock flags back.
    was = []
    if keep_routed_nets:
        for t in b.GetTracks():
            was.append((t, bool(t.IsLocked())))
            t.SetLocked(True)
    ok = pcbnew.ImportSpecctraSES(b, str(tmp))
    for t, l in was:
        t.SetLocked(l)
    if not _api_ok(ok):
        raise RuntimeError(f"ImportSpecctraSES failed for {ses_path}")
    save(b, board_path)
    tracks = [t for t in b.GetTracks()]
    return {"tracks_before": before, "tracks_after": len(tracks),
            "vias": sum(isinstance(t, pcbnew.PCB_VIA) for t in tracks)}


@mcp.tool()
def import_ses(board_path: str, ses_path: str, keep_existing_tracks: bool = True) -> dict:
    """Import a Specctra session (.ses) from an autorouter into the board. With
    keep_existing_tracks (default) the tracks already on the board stay; otherwise KiCad replaces
    all unlocked tracks with the session's."""
    return _import(board_path, Path(ses_path), keep_existing_tracks)
