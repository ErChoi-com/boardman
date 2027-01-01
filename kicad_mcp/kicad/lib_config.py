"""A KiCad settings folder that names only the libraries one design uses, and in each only the parts it uses.

kicad-cli reads every library in the global tables before a DRC or ERC (about 3 s with KiCad's own, for a report that
needs three or four of them), and of each the whole. Run against a copy of the settings whose tables hold only the nicknames
that occur in the design, each leading to a small copy of that library, it gives the same report in a fraction of the time.
The user's own settings and libraries are read, never written. What the project's own tables list stays as it is."""
from __future__ import annotations

import atexit
import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import paths

_ROW = re.compile(r'^\s*\(lib\s.*\)\s*$', re.M)
_NAME = re.compile(r'\(name\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()]+))\)')
_URI = re.compile(r'\(uri\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()]+))\)')
_PART = re.compile(r'"([^":\\]+):([^"]+)"')        # "Lib:Name", as a footprint, lib_id or Footprint field has it
_SHEET = re.compile(r'\(property\s+"Sheet ?file"\s+"((?:[^"\\]|\\.)+)"')
_MODELS = re.compile(r'\(property\s+"Sim\.Library"\s+"((?:[^"\\]|\\.)+)"')
_SETTING = re.compile(r'"page_layout_descr_file": "([^"]+)"')
_LAST_FOLDER = re.compile(rb'"working_dir": "[^"]*"')   # each KiCad run writes its own; no check reads it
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


def _texts(design: Path) -> dict[Path, str]:
    """The board and the schematic of the design's name, and every sheet those lead to, wherever it lies."""
    todo = [design, design.with_suffix(".kicad_pcb"), design.with_suffix(".kicad_sch")]
    out = {}
    while todo:
        f = todo.pop().resolve()
        if f in out or not f.is_file():
            continue
        out[f] = text = f.read_text(encoding="utf-8", errors="replace")
        if f.suffix == ".kicad_sch":        # a sheet's path starts at the sheet that shows it, or at the project
            todo += [d / s.replace("${KIPRJMOD}/", "") for s in _SHEET.findall(text) for d in (f.parent, design.parent)]
    return out


def used_parts(design: Path) -> dict[str, set[str]]:
    """{library nickname: the names with it} of every "Lib:Name" that occurs in the design (more than needed does no harm)."""
    out = {}
    for text in _texts(design).values():
        for nick, name in set(_PART.findall(text)):
            out.setdefault(nick, set()).add(name)
    return out


def state(design: Path) -> str:
    """A digest of all that a DRC or ERC of the design reads, but for what slim_config_home gives it: the board, its sheets,
    settings and rules, the drawing sheet, the models that parts name, and the project's own libraries."""
    here, texts = design.parent, _texts(design)
    own = [f.read_bytes() if f.is_file() else b"" for f in (
        design.with_suffix(".kicad_pro"), design.with_suffix(".kicad_dru"), *(here / t for t in _TABLES))]
    named = {*_SETTING.findall(own[0].decode("utf-8", "replace")), *(n for t in texts.values() for n in _MODELS.findall(t))}
    beside = [paths.expand_uri(n, here) for n in named]
    for kind in ("fp", "sym"):
        for lib in paths.lib_table(here / f"{kind}-lib-table", here, kind).values():
            beside += [Path(f.path) for f in os.scandir(lib)] if lib.is_dir() else [lib]
    seen = [_stamp(f) for f in sorted({here / f for f in beside if str(f)}) if f.is_file()]
    digests = [(str(f), hashlib.sha256(t.encode()).digest()) for f, t in sorted(texts.items())]
    return hashlib.sha256(repr((digests, own, seen)).encode()).hexdigest()


def _stamp(f: Path) -> tuple:
    st = f.stat()
    return str(f), st.st_mtime_ns, st.st_size


def _files_read(row: str, names: set[str], dirs: dict[str, str]) -> tuple[Path, ...]:
    """The files of a row's library that hold these names; none for a library that is to stay as it is."""
    lib = Path(re.sub(r"\$\{(\w+)\}", lambda m: dirs.get(m[1]) or os.environ.get(m[1], m[0]), _field(_URI, row)))
    if any("\\" in n for n in names):         # a name with a quote in it, written another way in each file
        return ()
    if lib.suffix == ".pretty" and lib.is_dir():        # listed, not asked for: Windows takes another case for the same
        return tuple(sorted(Path(f.path) for f in os.scandir(lib) if f.name.endswith(".kicad_mod") and f.name[:-10] in names))
    return (lib,) if lib.suffix == ".kicad_sym" and lib.is_file() else ()


def _symbols(lib: Path, names: set[str]) -> bytes | None:
    """A symbol library with these symbols alone, and those they are derived from; None when it isn't laid out as KiCad
    writes one."""
    data = lib.read_bytes()
    head = data.find(b'\n\t(symbol "')
    if head < 0 or not data.endswith(b"\n\t)\n)\n"):
        return None
    out, todo = {}, [n.encode() for n in names]
    while todo:
        if (n := todo.pop()) not in out and (at := data.find(b'\n\t(symbol "%b"\n' % n)) >= 0:
            out[n] = data[at:data.index(b"\n\t)\n", at) + 3]
            todo += re.findall(rb'\n\t\t\(extends "([^"]+)"\)\n', out[n])
    return data[:head] + b"".join(out.values()) + b"\n)\n"


def _small(row: str, names: set[str], files: tuple[Path, ...], libs: Path) -> str:
    """The row, leading to a copy under libs of its library with these names alone."""
    if not files:
        return row
    lib = libs / f"{len(list(libs.iterdir()))}{'.pretty' if files[0].suffix == '.kicad_mod' else '.kicad_sym'}"
    if lib.suffix == ".pretty":
        lib.mkdir()
        for f in files:
            shutil.copy2(f, lib / f.name)
    elif (some := _symbols(files[0], names)) is None:
        return row
    else:
        lib.write_bytes(some)
    at = _URI.search(row)
    return f'{row[:at.start()]}(uri "{lib.as_posix()}"){row[at.end():]}'


def slim_config_home(design: Path, config: Path, dirs: dict[str, str]) -> Path | None:
    """The folder to give kicad-cli as KICAD_CONFIG_HOME for design, or None to use the user's own: when a table is
    missing or isn't laid out one library to a line. config: the user's settings folder (.../kicad/10.0)."""
    try:
        used = used_parts(design)
        rows = {}
        for name in _TABLES:
            every = _rows(config / name, dirs)
            if not every:
                return None
            rows[name] = {r: (names, _files_read(r, names, dirs)) for r in every if (names := used.get(_field(_NAME, r)))}
        seen = [(r, sorted(names), [_stamp(f) for f in files])
                for kept in rows.values() for r, (names, files) in kept.items()]
        said = [(f.name, _LAST_FOLDER.sub(b"", f.read_bytes())) for f in sorted(config.glob("*.json"))]
        key = (str(config), hashlib.sha256(repr((seen, said)).encode()).hexdigest())
        home = _made.get(key)
        if home and (home / config.name).is_dir():
            return home
        _made.pop(key, None)
        home = Path(tempfile.mkdtemp(prefix="boardman-kicad-"))
        atexit.register(shutil.rmtree, home, ignore_errors=True)
        out = home / config.name
        out.mkdir()
        (libs := home / "libs").mkdir()
        for f in config.iterdir():
            if f.is_file() and f.suffix == ".json":
                shutil.copy2(f, out / f.name)
        for d in ("colors", "toolbars"):
            if (config / d).is_dir():
                shutil.copytree(config / d, out / d)
        for name, kept in rows.items():
            (out / name).write_text(f"({name.replace('-', '_')}\n\t(version 7)\n" + "".join(
                f"\t{_small(r, names, files, libs)}\n" for r, (names, files) in kept.items())
                                    + ")\n", encoding="utf-8")
        return _made.setdefault(key, home)      # two checks can start at once
    except (OSError, UnicodeDecodeError):
        return None
