"""A KiCad settings folder that names only the libraries one design uses.

kicad-cli reads every library in the global tables before a DRC or ERC (about 3 s with KiCad's own, for a report that
needs three or four of them). Run against a copy of the settings whose tables hold only the nicknames that occur in
the design it gives the same report in a fifth of the time. The user's own settings are read, never written."""
from __future__ import annotations

import atexit
import hashlib
import re
import shutil
import tempfile
from pathlib import Path

_ROW = re.compile(r'^\s*\(lib\s.*\)\s*$', re.M)
_NAME = re.compile(r'\(name\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()]+))\)')
_URI = re.compile(r'\(uri\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()]+))\)')
_NICK = re.compile(r'"([^":\\]+):[^"]')          # "Lib:Name", as a footprint, lib_id or Footprint field has it
_SHEET = re.compile(r'\(property\s+"Sheet ?file"\s+"((?:[^"\\]|\\.)+)"')
_TABLES = ("fp-lib-table", "sym-lib-table")
_made: dict[tuple, Path] = {}


def _field(rx, row: str) -> str:
    m = rx.search(row)
    return (m.group(1) if m.group(1) is not None else m.group(2)) if m else ""


def _rows(table: Path, dirs: dict[str, str], depth: int = 0) -> list[str]:
    """The table's rows, those of a table it refers to (KiCad's own, on a new installation) in its place."""
    out = []
    for row in _ROW.findall(table.read_text(encoding="utf-8")):
        row = row.strip()
        if re.search(r'\(type\s+"?Table"?\)', row) and depth < 4:
            uri = re.sub(r"\$\{(\w+)\}", lambda m: dirs.get(m.group(1), m.group(0)), _field(_URI, row))
            if "${" in uri or not Path(uri).is_file():
                return []           # a table we can't follow: leave this design to the full settings
            sub = _rows(Path(uri), dirs, depth + 1)
            if not sub:
                return []
            out += sub
        else:
            out.append(row)
    return out


def used_nicknames(design: Path) -> set[str]:
    """Every library nickname that occurs in the design: the board and the schematic of its name, and every sheet those
    lead to, wherever it lies (more than needed does no harm)."""
    todo = [design, design.with_suffix(".kicad_pcb"), design.with_suffix(".kicad_sch")]
    out, seen = set(), set()
    while todo:
        f = todo.pop().resolve()
        if f in seen or not f.is_file():
            continue
        seen.add(f)
        text = f.read_text(encoding="utf-8", errors="replace")
        out.update(_NICK.findall(text))
        if f.suffix == ".kicad_sch":        # a sheet's path starts at the sheet that shows it, or at the project
            todo += [d / s.replace("${KIPRJMOD}/", "") for s in _SHEET.findall(text) for d in (f.parent, design.parent)]
    return out


def slim_config_home(design: Path, config: Path, dirs: dict[str, str]) -> Path | None:
    """The folder to give kicad-cli as KICAD_CONFIG_HOME for design, or None to use the user's own: when a table is
    missing or isn't laid out one library to a line. config: the user's settings folder (.../kicad/10.0)."""
    try:
        used = used_nicknames(design)
        rows = {}
        for name in _TABLES:
            every = _rows(config / name, dirs)
            if not every:
                return None
            rows[name] = [r for r in every if _field(_NAME, r) in used]
        key = (str(config), hashlib.sha256(repr((sorted(rows.items()), [
            (f.name, f.stat().st_mtime_ns) for f in sorted(config.glob("*.json"))])).encode()).hexdigest())
        home = _made.get(key)
        if home and (home / config.name).is_dir():
            return home
        home = Path(tempfile.mkdtemp(prefix="boardman-kicad-"))
        atexit.register(shutil.rmtree, home, ignore_errors=True)
        out = home / config.name
        out.mkdir()
        for f in config.iterdir():
            if f.is_file() and f.suffix == ".json":
                shutil.copy2(f, out / f.name)
        for d in ("colors", "toolbars"):
            if (config / d).is_dir():
                shutil.copytree(config / d, out / d)
        for name, kept in rows.items():
            (out / name).write_text(f"({name.replace('-', '_')}\n\t(version 7)\n" + "".join(f"\t{r}\n" for r in kept)
                                    + ")\n", encoding="utf-8")
        _made[key] = home
        return home
    except (OSError, UnicodeDecodeError):
        return None
