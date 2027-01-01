"""Where KiCad is: its programs, libraries and settings folder, its library tables, and whether the GUI
has a file open. Stdlib only."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from functools import lru_cache
from pathlib import Path

# Windows installs keep kicad-cli in ...\KiCad\10.0\bin; elsewhere it is on PATH (/usr/bin on Linux)
_CLI_ON_PATH = shutil.which("kicad-cli") if os.name != "nt" else None
KICAD_BIN = Path(os.environ.get("KICAD_BIN") or (Path(_CLI_ON_PATH).parent if _CLI_ON_PATH
                                                 else r"C:\Program Files\KiCad\10.0\bin"))
KICAD_SHARE = Path(os.environ.get("KICAD_SHARE", KICAD_BIN.parent / "share" / "kicad"))
KICAD_CLI = KICAD_BIN / ("kicad-cli.exe" if os.name == "nt" else "kicad-cli")
FOOTPRINT_DIR = Path(os.environ.get("KICAD_FOOTPRINT_DIR", KICAD_SHARE / "footprints"))
SYMBOL_DIR = Path(os.environ.get("KICAD_SYMBOL_DIR", KICAD_SHARE / "symbols"))


def config_dir(env=os.environ, platform: str = sys.platform) -> Path:
    """KiCad 10's user settings folder (global sym-lib-table / fp-lib-table, kicad_common.json), found
    the way KiCad finds it, so the server and kicad-cli (which inherits our environment) read the same
    one: KICAD_CONFIG_HOME plus the version when set, else the platform's own settings folder."""
    if env.get("KICAD_CONFIG_HOME"):
        base = Path(env["KICAD_CONFIG_HOME"])
    elif platform == "win32":
        base = Path(env.get("APPDATA") or "~") / "kicad"
    elif platform == "darwin":
        base = Path("~/Library/Preferences/kicad")
    else:
        base = Path(env.get("XDG_CONFIG_HOME") or "~/.config") / "kicad"
    return base.expanduser() / "10.0"


KICAD_CONFIG = config_dir()


def kicad_vars(folder: Path | None = None) -> dict:
    """Path variables set in KiCad's Preferences (kicad_common.json environment.vars)."""
    try:
        common = (folder or KICAD_CONFIG) / "kicad_common.json"
        v = json.loads(common.read_text(encoding="utf-8"))["environment"]["vars"]
        return {str(k): str(x) for k, x in v.items()} if isinstance(v, dict) else {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def open_in_gui(path: str | Path) -> bool:
    """KiCad writes ~<name>.<ext>.lck next to a file it has open."""
    p = Path(path)
    return (p.parent / f"~{p.name}.lck").exists()


def check_not_open(path: str | Path):
    if os.environ.get("KICAD_MCP_ALLOW_OPEN") != "1" and open_in_gui(path):
        raise RuntimeError(
            f"{Path(path).name} is open in KiCad, which would overwrite this change when it saves. "
            "Close it in KiCad first, or use the live_* tools for the open board "
            "(set KICAD_MCP_ALLOW_OPEN=1 to override).")


# ----------------------------------------------------------------------------- the project a sheet belongs to
_SHEET_FILE = re.compile(r'\(property\s+"Sheet ?file"\s+"((?:[^"\\]|\\.)+)"')
KICAD5 = ("this is a schematic in the form of KiCad 5 or older, which kicad-cli can't convert. Open the project once in KiCad and save the schematic: "
          "that writes it as .kicad_sch, which is the file to give here")
_ABOVE = 3          # how many folders up a project that keeps its sheets in folders of their own is looked for
_BELOW: dict = {}   # {(sheet file, its time and size): the files of the sheets on it}


def _sheets_on(f: Path) -> list[Path]:
    try:
        st = f.stat()
        key = (f, st.st_mtime_ns, st.st_size)
        if key not in _BELOW:
            if len(_BELOW) > 500:
                _BELOW.clear()
            _BELOW[key] = [Path(os.path.normpath(f.parent / n)) for n in _SHEET_FILE.findall(f.read_text(encoding="utf-8", errors="replace"))]
        return _BELOW[key]
    except OSError:
        return []


def _shows(root: Path, sheet: Path) -> bool:
    """Is sheet somewhere below root, by the files as they are on the disk?"""
    todo, seen = [root], set()
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        below = _sheets_on(f)
        if sheet in below:
            return True
        todo += below
    return False


def project_root(path) -> Path:
    """The root schematic of the project that a sheet belongs to: the one beside a .kicad_pro that shows the sheet, here or in a folder above,
    also where the sheet has a .kicad_pro of its own (KiCad makes one when a sheet is opened by itself). A sheet that no project shows yet: the one
    project in its folder, or the sheet itself."""
    p = Path(path).resolve()
    if p.suffix.lower() == ".sch":
        raise ValueError(f"{p.name}: {KICAD5}")
    here = [r for pro in sorted(p.parent.glob("*.kicad_pro")) if (r := pro.with_suffix(".kicad_sch")).exists()]
    if here == [p] or len(here) == 1 and not _sheets_on(here[0]):
        return here[0]
    for folder in (p.parent, *p.parents[1:_ABOVE + 1]):
        for root in here if folder == p.parent else sorted(q.with_suffix(".kicad_sch") for q in folder.glob("*.kicad_pro")):
            if root != p and root.exists() and _shows(root, p):
                return root
    return p if p in here or not here else here[0]


# ----------------------------------------------------------------------------- library tables
_DIR_VARS = {"fp": "FOOTPRINT", "sym": "SYMBOL"}      # ${KICAD10_FOOTPRINT_DIR}, ${KICAD6_SYMBOL_DIR} ...


def expand_uri(uri: str, project_dir: Path | None = None, kinds=("fp", "sym"), environ: bool = True) -> Path:
    """A library table uri with its ${VARS} filled in: KIPRJMOD, the stock library folders of KiCad 6 to 10
    for these kinds, then (environ) the process environment; an unknown variable stays as written."""
    env = {"KIPRJMOD": str(project_dir or "")}
    for v in ("10", "9", "8", "7", "6"):        # KiCad 10 fills in the older names too
        for k in kinds:
            env[f"KICAD{v}_{_DIR_VARS[k]}_DIR"] = str(FOOTPRINT_DIR if k == "fp" else SYMBOL_DIR)
    return Path(re.sub(r"\$\{(\w+)\}", lambda m: env.get(m.group(1), os.environ.get(m.group(1), m.group(0))
                                                         if environ else m.group(0)), uri))


def lib_table(path: Path, project_dir: Path | None = None, kind: str = "fp", environ: bool = True) -> dict[str, Path]:
    """{nickname: library path} of one fp-lib-table (kind 'fp') or sym-lib-table ('sym'); {} when the file
    is missing. One (lib ...) entry per line, as KiCad writes them."""
    return {name: expand_uri(uri, project_dir, (kind,), environ) for name, uri in _listed(path).items()}


def stamp(f: str | Path) -> tuple:
    """Another one each time the file is written. Its time alone isn't: Windows' clock stands still for 15 ms at a time, but what we
    write is a new file put in the old one's place (files.write_bytes)."""
    st = os.stat(f)
    return st.st_mtime_ns, st.st_size, st.st_ino


def _listed(table: Path) -> dict[str, str]:
    """{nickname: uri as written} of a library table."""
    try:
        return _read_table(table, stamp(table))
    except OSError:
        return {}


@lru_cache(maxsize=32)
def _read_table(table: Path, _stamp: tuple) -> dict[str, str]:
    return dict(re.findall(r'\(lib\s+\(name\s+"([^"]+)"\).*?\(uri\s+"([^"]+)"\)', table.read_text(encoding="utf-8")))


def listed_lib(lib: str, kind: str = "fp", project_dir: Path | None = None, environ: bool = True) -> Path | None:
    """Where the library tables say that lib is (lib_tables for one library)."""
    for folder in (project_dir, KICAD_CONFIG):
        if folder and (uri := _listed(Path(folder) / f"{kind}-lib-table").get(lib)):
            return expand_uri(uri, project_dir, (kind,), environ)
    return None


def lib_tables(kind: str = "fp", project_dir: Path | None = None, environ: bool = True) -> dict[str, Path]:
    """{nickname: library path} of the global table of this kind, then the project's own (it wins)."""
    name = f"{kind}-lib-table"
    tables = lib_table(KICAD_CONFIG / name, project_dir, kind, environ)
    if project_dir:
        tables.update(lib_table(Path(project_dir) / name, project_dir, kind, environ))
    return tables


def resolve_fp_lib(lib: str, project_dir: Path | None = None) -> Path:
    """Footprint library nickname (or a .pretty path) -> folder. Project table wins over global."""
    p = Path(lib)
    if p.suffix == ".pretty" and p.exists():
        return p
    at = listed_lib(lib, "fp", project_dir)
    if at and at.exists():
        return at
    cand = FOOTPRINT_DIR / f"{lib}.pretty"
    if cand.exists():
        return cand
    raise FileNotFoundError(f"Footprint library {lib!r} not found. Use list_footprint_libraries.")
