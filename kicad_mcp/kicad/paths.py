"""Where KiCad is: its programs, libraries and settings folder, its library tables, and whether the GUI
has a file open. Stdlib only."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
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


def gui_exe(path: str | Path, platform: str = sys.platform) -> Path:
    """The KiCad program that opens this file: the PCB editor, the schematic editor, else the project
    manager. It is beside kicad-cli or on PATH; on macOS each editor is an app of its own in KiCad.app."""
    name = {".kicad_pcb": "pcbnew", ".kicad_sch": "eeschema"}.get(Path(path).suffix, "kicad")
    places = [KICAD_BIN / (f"{name}.exe" if platform == "win32" else name)]
    if platform == "darwin":
        for d in (KICAD_BIN, KICAD_CLI.resolve().parent, Path("/Applications/KiCad/KiCad.app/Contents/MacOS")):
            places += [d / name, d.parent / "Applications" / f"{name}.app" / "Contents" / "MacOS" / name]
    found = next((p for p in places if p.is_file()), None) or shutil.which(name)
    if not found:
        raise FileNotFoundError(f"KiCad's {name} not found in {KICAD_BIN} or on PATH: install KiCad 10 with its "
                                "editors (README, Setup) or set KICAD_BIN to its bin folder")
    return Path(found)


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


# ----------------------------------------------------------------------------- library tables
_DIR_VARS = {"fp": "FOOTPRINT", "sym": "SYMBOL"}      # ${KICAD10_FOOTPRINT_DIR}, ${KICAD9_SYMBOL_DIR} ...


def expand_uri(uri: str, project_dir: Path | None = None, kinds=("fp", "sym"), environ: bool = True) -> Path:
    """A library table uri with its ${VARS} filled in: KIPRJMOD, the stock library folders of KiCad 8 to 10
    for these kinds, then (environ) the process environment; an unknown variable stays as written."""
    env = {"KIPRJMOD": str(project_dir or "")}
    for v in ("10", "9", "8"):
        for k in kinds:
            env[f"KICAD{v}_{_DIR_VARS[k]}_DIR"] = str(FOOTPRINT_DIR if k == "fp" else SYMBOL_DIR)
    return Path(re.sub(r"\$\{(\w+)\}", lambda m: env.get(m.group(1), os.environ.get(m.group(1), m.group(0))
                                                         if environ else m.group(0)), uri))


def lib_table(path: Path, project_dir: Path | None = None, kind: str = "fp", environ: bool = True) -> dict[str, Path]:
    """{nickname: library path} of one fp-lib-table (kind 'fp') or sym-lib-table ('sym'); {} when the file
    is missing. One (lib ...) entry per line, as KiCad writes them."""
    if not path.exists():
        return {}
    return {name: expand_uri(uri, project_dir, (kind,), environ) for name, uri in
            re.findall(r'\(lib\s+\(name\s+"([^"]+)"\).*?\(uri\s+"([^"]+)"\)', path.read_text(encoding="utf-8"))}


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
    tables = lib_tables("fp", project_dir)
    if lib in tables and tables[lib].exists():
        return tables[lib]
    cand = FOOTPRINT_DIR / f"{lib}.pretty"
    if cand.exists():
        return cand
    raise FileNotFoundError(f"Footprint library {lib!r} not found. Use list_footprint_libraries.")
