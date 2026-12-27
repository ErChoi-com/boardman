"""A board whose text uses a font this machine lacks opens, fills and checks like any other.

KiCad substitutes a missing font and says so through wx's log. In a process with no window (the
MCP server, the zone-fill worker) that message became a modal dialog nobody could see, and
pcbnew.LoadBoard waited on it forever: every tool on such a board hung. Found on four of 27
real boards (lumenpnp xy-limit and blade13, KiCad's RoyalBlue54L-Feather and tinytapeout demos).
Each case runs in a child process with a time limit, so a hang fails the test instead of the run.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from kicad_mcp.pcb.routing import add_zone

TIMEOUT_S = 120          # a 50 x 40 mm board opens in seconds; a hang never returns
FONT = "No Such Font For KiCad Tests"


def _with_font(board):
    """Add a text in a font that is not installed, written into the board file as KiCad saves it."""
    text = (f'\t(gr_text "font test" (at 10 10 0) (layer "F.SilkS")\n'
            f'\t\t(effects (font (face "{FONT}") (size 1.5 1.5) (thickness 0.2)))\n\t)\n')
    s = Path(board).read_text(encoding="utf-8").rstrip()
    assert s.endswith(")")
    Path(board).write_text(s[:-1] + text + ")\n", encoding="utf-8")


def _run(code, *args):
    root = str(Path(__file__).resolve().parents[1])        # the child imports kicad_mcp from this checkout
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    code = f"import sys; sys.path.insert(0, {root!r})\n" + code   # KiCad's Windows python ignores PYTHONPATH
    try:
        r = subprocess.run([sys.executable, "-c", code, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=TIMEOUT_S, env=env)
    except subprocess.TimeoutExpired:
        raise AssertionError(f"hung for {TIMEOUT_S} s on a board with a missing font") from None
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
    return r.stdout


def test_a_board_with_a_missing_font_opens_through_the_server(board):
    _with_font(board)
    out = _run("import sys, kicad_mcp\nfrom kicad_mcp.pcb.board import board_info\n"
               "print('INFO', sorted(board_info(sys.argv[1])))", board)
    assert "INFO" in out, out


def test_a_board_with_a_missing_font_fills_its_zones(board):
    add_zone(board, "", layer="F.Cu", polygon_mm=[[5, 5], [45, 5], [45, 35], [5, 35]], fill=False)
    _with_font(board)
    out = _run("import sys, kicad_mcp\nfrom kicad_mcp.pcb.routing import fill_zones\nprint('FILL', fill_zones(sys.argv[1]))",
               board)
    assert "FILL" in out, out
