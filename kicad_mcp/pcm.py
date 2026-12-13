"""Plugin and Content Manager: what KiCad's PCM installed, installing a package from a local .zip
(the PCM package format: metadata.json + plugins/ footprints/ symbols/ 3dmodels/ resources/ colors/
templates/), uninstalling, and the configured repositories. Installing does what KiCad's PCM does:
extract into <3rdparty>/<kind>/<identifier with . -> _>, add each library to the global table as
PCM_<name> (when kicad.json pcm.lib_auto_add is on), record it in installed_packages.json.
Searching a repository needs the network and is refused unless allow_network=True.
Paths: KICAD_MCP_PCM_SETTINGS / KICAD_MCP_PCM_3RDPARTY override KiCad's settings folder and
3rd-party folder (tests use them; nothing else should)."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import zipfile
from pathlib import Path

from .app import mcp

KICAD_VERSION = (10, 0)
VERSION_DIR = "10.0"
THIRD_PARTY_VAR = "KICAD10_3RD_PARTY"
LIB_PREFIX_DEFAULT = "PCM_"
ID_RE = re.compile(r"^[a-zA-Z][-a-zA-Z0-9._]{0,98}[a-zA-Z0-9]$")   # PCM schema "identifier"
TYPES = ("plugin", "library", "colortheme", "fonts")
# zip folder -> 3rd-party subfolder (KiCad's PCM_TASK_MANAGER::extractPackage)
FOLDERS = {"plugins": "plugins", "footprints": "footprints", "symbols": "symbols", "3dmodels": "3dmodels",
           "resources": "resources", "colors": "colors", "templates": "template", "fonts": "fonts"}
MAX_UNPACKED_BYTES = 2 * 1024 ** 3     # refuse zip bombs
REQUIRED = ("name", "description", "identifier", "type", "author", "license", "versions")


def _documents() -> Path:
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:   # CSIDL_PERSONAL
            return Path(buf.value)
    return Path.home() / "Documents"


def paths() -> dict:
    """KiCad's settings folder and 3rd-party folder (env overrides first)."""
    s = os.environ.get("KICAD_MCP_PCM_SETTINGS")
    settings = Path(s) if s else Path(os.environ.get("APPDATA", Path.home() / ".config")) / "kicad" / VERSION_DIR
    t = os.environ.get("KICAD_MCP_PCM_3RDPARTY") or os.environ.get(THIRD_PARTY_VAR)
    if not t:
        try:
            t = json.loads((settings / "kicad_common.json").read_text(encoding="utf-8"))["environment"]["vars"].get(
                THIRD_PARTY_VAR)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            t = None
    third = Path(t) if t else _documents() / "KiCad" / VERSION_DIR / "3rdparty"
    return {"settings": settings, "third_party": third}


def _pcm_settings(settings: Path) -> dict:
    try:
        return json.loads((settings / "kicad.json").read_text(encoding="utf-8")).get("pcm") or {}
    except (OSError, ValueError):
        return {}


def _installed_file(settings: Path) -> Path:
    return settings / "installed_packages.json"


def _installed(settings: Path) -> list:
    f = _installed_file(settings)
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("packages", [])
    except ValueError as e:
        raise ValueError(f"{f} is not valid JSON: {e}") from None


def _write_installed(settings: Path, pkgs: list) -> None:
    settings.mkdir(parents=True, exist_ok=True)
    _installed_file(settings).write_text(json.dumps({"packages": pkgs}, indent=2), encoding="utf-8")


def _clean(identifier: str) -> str:
    return identifier.replace(".", "_")


def _ver(s: str) -> tuple:
    if not isinstance(s, str) or not re.fullmatch(r"\d+(\.\d+){0,2}", s):
        raise ValueError(f"bad version {s!r}")
    return tuple(int(x) for x in s.split("."))


def _check_metadata(m) -> dict:
    """The PCM schema's required fields; returns the newest version entry this KiCad can use."""
    if not isinstance(m, dict):
        raise ValueError("metadata.json must be an object")
    miss = [k for k in REQUIRED if k not in m]
    if miss:
        raise ValueError(f"metadata.json lacks {miss}")
    if not isinstance(m["identifier"], str) or not ID_RE.match(m["identifier"]):
        raise ValueError(f"bad identifier {m['identifier']!r}")
    if m["type"] not in TYPES:
        raise ValueError(f"type must be one of {TYPES}, got {m['type']!r}")
    if not isinstance(m["versions"], list) or not m["versions"]:
        raise ValueError("versions must be a non-empty list")
    ok = []
    for v in m["versions"]:
        if not isinstance(v, dict) or "version" not in v or "kicad_version" not in v:
            raise ValueError("each version needs version and kicad_version")
        lo = _ver(v["kicad_version"])
        hi = _ver(v["kicad_version_max"]) if v.get("kicad_version_max") else None
        if lo[:2] <= KICAD_VERSION and (hi is None or KICAD_VERSION <= hi[:2]):
            ok.append(v)
    if not ok:
        raise ValueError(f"no version of {m['identifier']} supports KiCad {'.'.join(map(str, KICAD_VERSION))}")
    return max(ok, key=lambda v: _ver(v["version"]))


def _table_add(table: Path, kind: str, entries: list[tuple[str, str]], descr: str) -> None:
    head = "fp_lib_table" if kind == "fp" else "sym_lib_table"
    text = table.read_text(encoding="utf-8") if table.exists() else f"({head}\n\t(version 7)\n)\n"
    taken = set(re.findall(r'\(lib \(name "([^"]+)"\)', text))
    lines = "".join(f'\t(lib (name "{n}") (type "KiCad") (uri "{u}") (options "") (descr {json.dumps(descr)}))\n'
                    for n, u in entries if n not in taken)
    i = text.rstrip().rfind(")")
    table.write_text(text[:i].rstrip("\n") + "\n" + lines + ")\n", encoding="utf-8")


def _table_remove(table: Path, uri_part: str) -> list[str]:
    if not table.exists():
        return []
    gone, keep = [], []
    for ln in table.read_text(encoding="utf-8").splitlines(keepends=True):
        m = re.match(r'\s*\(lib \(name "([^"]+)"\).*\(uri "([^"]*)"\)', ln)
        if m and uri_part in m.group(2).replace("\\", "/"):
            gone.append(m.group(1))
        else:
            keep.append(ln)
    if gone:
        table.write_text("".join(keep), encoding="utf-8")
    return gone


@mcp.tool()
def pcm_list_installed() -> list[dict]:
    """Plugin and Content Manager: installed packages: identifier, name, type, version, pinned."""
    p = paths()
    return [{"id": e["package"]["identifier"], "name": e["package"].get("name"), "type": e["package"].get("type"),
             "version": e.get("current_version"), "pinned": e.get("pinned", False)} for e in _installed(p["settings"])]


@mcp.tool()
def pcm_repositories() -> list[dict]:
    """Plugin and Content Manager: the repositories KiCad is configured to use (name, url)."""
    return list(_pcm_settings(paths()["settings"]).get("repositories") or [])


@mcp.tool()
def pcm_install_from_zip(zip_path: str) -> dict:
    """Plugin and Content Manager: install a package .zip (metadata.json at its root) the way KiCad's
    'Install from File' does. Refuses a bad metadata.json, a package for another KiCad version, one
    already installed, and any zip entry that would land outside its folder - before writing."""
    zp = Path(zip_path)
    if not zp.is_file():
        raise FileNotFoundError(f"No file {zp}")
    p = paths()
    settings, third = p["settings"], p["third_party"]
    with zipfile.ZipFile(zp) as z:
        names = z.namelist()
        if "metadata.json" not in names:
            raise ValueError("no metadata.json at the zip's root")
        try:
            meta = json.loads(z.read("metadata.json").decode("utf-8"))
        except ValueError as e:
            raise ValueError(f"metadata.json is not valid JSON: {e}") from None
        ver = _check_metadata(meta)
        ident = meta["identifier"]
        if any(e["package"]["identifier"] == ident for e in _installed(settings)):
            raise ValueError(f"{ident} is already installed; pcm_uninstall it first")
        plan = []
        total = 0
        for info in z.infolist():
            n = info.filename.replace("\\", "/")
            if n == "metadata.json" or n.endswith("/"):
                continue
            top, _, rest = n.partition("/")
            if top not in FOLDERS or not rest:
                continue           # KiCad ignores anything else
            parts = Path(rest).parts
            if Path(rest).is_absolute() or ".." in parts or ":" in rest:
                raise ValueError(f"zip entry {n!r} would land outside the package folder")
            total += info.file_size
            plan.append((info, third / FOLDERS[top] / _clean(ident) / rest))
        if total > MAX_UNPACKED_BYTES:
            raise ValueError(f"package unpacks to {total} bytes, more than {MAX_UNPACKED_BYTES}")
        for info, dest in plan:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
    libs = {"fp": [], "sym": []}
    pcm = _pcm_settings(settings)
    if meta["type"] == "library" and pcm.get("lib_auto_add", True):
        pre = pcm.get("lib_prefix", LIB_PREFIX_DEFAULT)
        base = f"${{{THIRD_PARTY_VAR}}}"
        fpd = third / "footprints" / _clean(ident)
        for d in sorted(fpd.glob("*.pretty")) if fpd.exists() else []:
            libs["fp"].append((pre + d.stem, f"{base}/footprints/{_clean(ident)}/{d.name}"))
        syd = third / "symbols" / _clean(ident)
        for f in sorted(syd.glob("*.kicad_sym")) if syd.exists() else []:
            libs["sym"].append((pre + f.stem, f"{base}/symbols/{_clean(ident)}/{f.name}"))
        for kind, table in (("fp", "fp-lib-table"), ("sym", "sym-lib-table")):
            if libs[kind]:
                _table_add(settings / table, kind, libs[kind], meta.get("description", ""))
    pkgs = _installed(settings)
    pkgs.append({"package": meta, "current_version": ver["version"], "install_timestamp": int(time.time()),
                 "pinned": False})
    _write_installed(settings, pkgs)
    return {"id": ident, "version": ver["version"], "files": len(plan),
            "libs": [n for k in libs for n, _ in libs[k]]}


@mcp.tool()
def pcm_uninstall(identifier: str) -> dict:
    """Plugin and Content Manager: remove an installed package: its folders under 3rdparty, its
    PCM_ libraries from the global tables, its installed_packages.json entry."""
    p = paths()
    settings, third = p["settings"], p["third_party"]
    pkgs = _installed(settings)
    hit = [e for e in pkgs if e["package"]["identifier"] == identifier]
    if not hit:
        raise KeyError(f"{identifier!r} is not installed; installed: {[e['package']['identifier'] for e in pkgs]}")
    c = _clean(identifier)
    removed = []
    for sub in set(FOLDERS.values()):
        d = third / sub / c
        if d.is_dir() and d.resolve().is_relative_to(third.resolve()):
            shutil.rmtree(d)
            removed.append(sub)
    libs = []
    for kind in ("footprints", "symbols"):
        libs += _table_remove(settings / ("fp-lib-table" if kind == "footprints" else "sym-lib-table"), f"/{kind}/{c}/")
    _write_installed(settings, [e for e in pkgs if e not in hit])
    return {"id": identifier, "removed": sorted(removed), "libs": libs}


@mcp.tool()
def pcm_search(query: str, allow_network: bool = False) -> list[dict]:
    """Plugin and Content Manager: search the configured repositories' package lists by name /
    description / tags. Downloads the repository index, so it needs allow_network=True."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if allow_network is not True:
        raise PermissionError("pcm_search downloads the repository index; call it with allow_network=True "
                              "if the user agreed to network access")
    import urllib.request
    q = query.lower()
    out = []
    for repo in pcm_repositories():
        with urllib.request.urlopen(repo["url"], timeout=30) as r:
            idx = json.loads(r.read().decode("utf-8"))
        url = (idx.get("packages") or {}).get("url")
        if not url:
            continue
        with urllib.request.urlopen(url, timeout=60) as r:
            pk = json.loads(r.read().decode("utf-8")).get("packages", [])
        for m in pk:
            hay = " ".join([m.get("name", ""), m.get("description", ""), " ".join(m.get("tags", []))]).lower()
            if q in hay:
                out.append({"id": m.get("identifier"), "name": m.get("name"), "type": m.get("type"),
                            "repo": repo.get("name")})
    return out
