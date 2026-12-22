"""Project-level tools."""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pcbnew

from .app import mcp, save
from .kicad.paths import gui_exe

_OPENED: list[subprocess.Popen] = []       # KiCad programs started here and still open


@mcp.tool()
def create_project(directory: str, name: str) -> dict:
    """Create a new, empty KiCad project (<name>.kicad_pro, .kicad_pcb, .kicad_sch) in directory."""
    import re
    if (not name or not name.strip() or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.rstrip() != name
            or name.endswith(".") or len(name) > 100
            or name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)),
                                               *(f"LPT{i}" for i in range(10))}):
        raise ValueError(f"Bad project name {name!r}: use letters, digits, '-' and '_' (no path separators, "
                         "none of : * ? \" < > |, at most 100 characters)")
    if not directory or not str(directory).strip():
        raise ValueError("directory is required")
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    pro, pcb, sch = (d / f"{name}{ext}" for ext in (".kicad_pro", ".kicad_pcb", ".kicad_sch"))
    for f in (pro, pcb, sch):
        if f.exists():
            raise FileExistsError(f"{f} already exists")
    pro.write_text(json.dumps({"meta": {"filename": pro.name, "version": 3}}, indent=2), encoding="utf-8")
    board = pcbnew.NewBoard(str(pcb)) if hasattr(pcbnew, "NewBoard") else pcbnew.BOARD()
    save(board, str(pcb))
    sch.write_text(
        f'(kicad_sch\n\t(version 20250114)\n\t(generator "kicad_mcp")\n\t(uuid "{uuid.uuid4()}")\n'
        f'\t(paper "A4")\n\t(lib_symbols)\n\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n)\n',
        encoding="utf-8",
    )
    return {"project": str(pro), "board": str(pcb), "schematic": str(sch)}


@mcp.tool()
def list_projects(directory: str) -> list[str]:
    """Find KiCad projects (*.kicad_pro) under directory (recursive)."""
    return sorted(glob.glob(str(Path(directory) / "**" / "*.kicad_pro"), recursive=True))


@mcp.tool()
def open_in_kicad(path: str) -> str:
    """Open a project, board or schematic in the KiCad GUI."""
    exe = gui_exe(path)
    if sys.platform not in ("win32", "darwin") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise RuntimeError(f"can't open {exe.name}: this server has no display (neither DISPLAY nor WAYLAND_DISPLAY "
                           "is set); start it from a desktop session, or open the file in KiCad yourself")
    _OPENED[:] = [q for q in _OPENED if q.poll() is None]
    # nothing shared with the server: over stdio its own input and output carry the protocol
    _OPENED.append(subprocess.Popen([str(exe), str(Path(path))], close_fds=True, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    return f"Launched {exe.name} {Path(path)}"
