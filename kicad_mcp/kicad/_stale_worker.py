"""The zones of a board whose fill a refill would change, as JSON; the file is left as it is. Run as a child process by
checks.copper_check: a refill changes the board that is loaded."""
import json
import os
import sys

_out = os.dup(1)
os.dup2(2, 1)  # keep pcbnew's C++ chatter off our result line
import wx  # noqa: E402

wx.Log.SetActiveTarget(wx.LogStderr())   # a log message (a missing font) must not become a hidden modal dialog
import pcbnew  # noqa: E402

board = pcbnew.LoadBoard(sys.argv[1])
tolerance = float(sys.argv[2])
poured = [(z, lid) for z in board.Zones() if not z.GetIsRuleArea() for lid in z.GetLayerSet().CuStack()]


def areas() -> list[float]:
    return [z.GetFilledPolysList(lid).Area() / 1e12 if z.HasFilledPolysForLayer(lid) else 0.0 for z, lid in poured]


before = areas()
if poured:
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
stale = [{"net": z.GetNetname(), "zone": z.GetZoneName() or z.m_Uuid.AsString()[:8], "layer": pcbnew.BOARD.GetStandardLayerName(lid),
          "filled_mm2": round(was, 3), "refilled_mm2": round(now, 3)}
         for (z, lid), was, now in zip(poured, before, areas()) if abs(now - was) > tolerance * max(was, now, 1e-9)]
os.write(_out, json.dumps(stale).encode())
