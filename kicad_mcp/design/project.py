"""Project-level tools."""
from __future__ import annotations

import glob
import json
import os
import subprocess
import uuid
from pathlib import Path

import pcbnew

from ..app import KICAD_BIN, mcp, save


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


OPENS_WITH = {".kicad_pcb": "pcbnew", ".kicad_sch": "eeschema", ".kicad_pro": "kicad"}
_opened: list = []      # the editors started here: they run on by themselves, and one that has ended is let go of at the next call


@mcp.tool()
def open_in_kicad(path: str) -> str:
    """Open a project, board or schematic in the KiCad GUI."""
    p = Path(path)
    if p.suffix not in OPENS_WITH:
        raise ValueError(f"{path!r} is no KiCad project, board or schematic ({', '.join(OPENS_WITH)})")
    if not p.is_file():
        raise FileNotFoundError(f"No file at {p}")
    exe = OPENS_WITH[p.suffix] + (".exe" if os.name == "nt" else "")
    # not our stdin and stdout: they carry the server's messages
    _opened[:] = [q for q in _opened if q.poll() is None]
    _opened.append(subprocess.Popen([str(KICAD_BIN / exe), str(p.resolve())], close_fds=True, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    return f"Launched {exe} {p}"
