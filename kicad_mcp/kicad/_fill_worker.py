"""Fill every zone on a board and save it. Run as a child process by routing._fill."""
import os
import sys

_out = os.dup(1)
os.dup2(2, 1)  # keep pcbnew's C++ chatter off our result line
import wx  # noqa: E402

wx.Log.SetActiveTarget(wx.LogStderr())   # a log message (a missing font) must not become a hidden modal dialog
import pcbnew  # noqa: E402

board_path = sys.argv[1]
b = pcbnew.LoadBoard(board_path)
zones = b.Zones()
pcbnew.ZONE_FILLER(b).Fill(zones)
if not pcbnew.SaveBoard(board_path, b):
    sys.exit(f"KiCad could not save {board_path} (disk full, or the file open or read-only?)")
os.write(_out, f"FILLED {len(list(zones))}\n".encode())
