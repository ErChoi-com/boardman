"""Shim for copper's project module: the bits the guided router uses."""
from __future__ import annotations

import hashlib
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from .mcp.registry import ToolError


@dataclass
class Project:
    dir: Path
    name: str

    def __post_init__(self):
        self.dir = Path(self.dir)

    @classmethod
    def from_board(cls, board_path) -> "Project":
        p = Path(board_path).resolve()
        return cls(p.parent, p.stem)

    @property
    def pro(self) -> Path:
        return self.dir / f"{self.name}.kicad_pro"

    @property
    def sch(self) -> Path:
        return self.dir / f"{self.name}.kicad_sch"

    @property
    def pcb(self) -> Path:
        return self.dir / f"{self.name}.kicad_pcb"

    def sheets(self) -> list[Path]:
        out, todo, seen = [], [self.sch], set()
        import re
        while todo:
            f = todo.pop(0)
            if not f.exists() or str(f).lower() in seen:
                continue
            seen.add(str(f).lower())
            out.append(f)
            for m in re.finditer(r'\(property "Sheet ?file" "([^"]+)"', f.read_text(encoding="utf-8", errors="replace")):
                todo.append(f.parent / m.group(1))
        return out


def revision(path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def guard_writable(path, while_open: str = "refuse", **_):
    from ..app import check_not_open
    try:
        check_not_open(str(path))
    except Exception as e:
        raise ToolError(str(e), code="OPEN_IN_KICAD") from e


def checkpoint(pr: Project, label: str = "", dedupe: bool = True) -> str:
    """Copy the board/project files to <project>/.kicad-mcp/snapshots/<ts>-<label>; keep the newest 20."""
    root = pr.dir / ".kicad-mcp" / "snapshots"
    dest = root / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}"[:80]
    n, base = 1, dest
    while dest.exists():
        n += 1
        dest = Path(f"{base}-{n}")
    dest.mkdir(parents=True)
    for f in pr.dir.iterdir():
        if f.is_file() and f.suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
            shutil.copy2(f, dest / f.name)
    for old in sorted(root.iterdir())[:-20]:
        shutil.rmtree(old, ignore_errors=True)
    return dest.name
