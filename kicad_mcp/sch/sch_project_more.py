"""Schematic, library and project tools that close the remaining gap with the two reference servers.

Libraries: the symbol / footprint library tables (global and project), creating, registering,
re-pointing and removing libraries, listing and inspecting library symbols, copying symbols and
footprints between libraries, renaming / deleting symbols, symbol fields, a library validator, a
duplicate finder, and pad edits in project footprints.
Schematic: one symbol in full, field removal and placement, base-design DNP / BOM / board flags,
wires and labels (delete, move), connectivity at a point, items in a region, layout checks
(overlapping bodies, wires through bodies), grid snapping, swapping a symbol's library part,
renaming a net, unconnected pins, sheet properties, net-class directives, back-annotation from
the board.
Project: summary, snapshots, text variables, ERC severities and exclusions, generic settings, BOM rows.

Tool set after mixelpixx/KiCAD-MCP-Server (MIT): src/tools/library.ts, library-symbol.ts,
symbol-creator.ts, footprint.ts, schematic.ts, schematic-batch.ts, schematic-layout.ts,
schematic-hierarchy.ts, project.ts, validation.ts (python/commands/library_symbol.py,
symbol_creator.py, schematic_layout.py), and copper-kicad-mcp (MIT): tools/library_tools.py
(library list), tools/sch_tools.py (sch_read 'unconnected', sch_apply rename_net / swap),
tools/project_tools.py (project_summary, checkpoint). Written fresh against KiCad 10's file formats;
ERC exclusion keys follow KiCad's SCH_MARKER::SerializeToString and are checked with kicad-cli.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import uuid as _uuidlib
from contextlib import nullcontext
from pathlib import Path

from . import hierarchy as H
from . import schematic as SC
from ..kicad import sexpr as S
from ..kicad.files import read_text, write_text
from ..kicad.given import number as _num, text as _text
from ..kicad.paths import expand_uri, lib_table
from ..answer import first
from ..app import KICAD_CONFIG, check_not_open, mcp

GRID = 1.27
_LIB_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-+]{0,63}$")
_MANDATORY = ("Reference", "Value", "Footprint", "Datasheet", "Description")


def _uuid() -> str:
    return str(_uuidlib.uuid4())


def _lib_name(v, what: str = "library name") -> str:
    if not isinstance(v, str) or not _LIB_NAME.match(v) or v in (".", ".."):
        raise ValueError(f"Bad {what} {v!r}: letters, digits, _ . - + only (max 64, no spaces, ':' or quotes)")
    return v


def _item_name(v, what: str = "symbol name") -> str:
    """Symbol / footprint names: what KiCad accepts in a lib id (no ':' or '/'), and safe as a file name."""
    _text(v, what, 100)
    if re.search(r'[:/\\"<>|?*]', v) or v.strip() != v or v in (".", ".."):
        raise ValueError(f"Bad {what} {v!r}: no : / \\ \" < > | ? * and no leading/trailing spaces")
    return v


def _project_dir(project) -> Path:
    if not isinstance(project, str) or not project.strip():
        raise ValueError("project must be the project folder or any of its files")
    p = Path(project)
    if p.suffix in (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_prl"):
        p = p.parent
    if not p.is_dir() or not list(p.glob("*.kicad_pro")):
        raise FileNotFoundError(f"No KiCad project in {p} (give the project folder or any of its files)")
    return p.resolve()


# ============================================================================ library tables
_TABLE_FILE = {"sym": "sym-lib-table", "fp": "fp-lib-table"}
_TABLE_HEAD = {"sym": "sym_lib_table", "fp": "fp_lib_table"}


def _kind(kind) -> str:
    k = {"sym": "sym", "symbol": "sym", "symbols": "sym", "fp": "fp", "footprint": "fp",
         "footprints": "fp"}.get(kind if isinstance(kind, str) else None)
    if k is None:
        raise ValueError(f"kind must be 'sym' or 'fp', got {kind!r}")
    return k


def _table_entries(path: Path, project_dir: Path | None, scope: str) -> list[dict]:
    if not path.exists():
        return []
    tree = S.parse(read_text(path))
    out = []
    for lib in S.find(tree, "lib"):
        g = lambda h: (S.first(lib, h) or [None, ""])[1]
        uri = g("uri")
        out.append({"name": g("name"), "type": g("type"), "uri": uri, "path": str(expand_uri(uri, project_dir)),
                    "description": g("descr"), "options": g("options"), "scope": scope,
                    "disabled": S.first(lib, "disabled") is not None})
    return out


def _table_path(project_dir: Path, kind: str) -> Path:
    return project_dir / _TABLE_FILE[kind]


def _table_text(project_dir: Path, kind: str) -> str:
    t = _table_path(project_dir, kind)
    return t.read_text(encoding="utf-8") if t.exists() else f"({_TABLE_HEAD[kind]}\n\t(version 7)\n)\n"


def _entry_span(text: str, name: str):
    start = text.index("(")
    for s, e in S.top_level_blocks(text, "lib", start):
        if (S.first(S.parse(text[s:e]), "name") or [None, None])[1] == name:
            return s, e
    return None


def _write_table(project_dir: Path, kind: str, text: str):
    S.parse(text)  # never write a table that does not parse
    t = _table_path(project_dir, kind)
    check_not_open(t)
    write_text(t, text)


def _uri_for(project_dir: Path, path: Path) -> str:
    try:
        rel = path.resolve().relative_to(project_dir)
        return "${KIPRJMOD}/" + rel.as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _add_entry(project_dir: Path, kind: str, name: str, uri: str, descr: str = ""):
    text = _table_text(project_dir, kind)
    if _entry_span(text, name):
        raise FileExistsError(f"{name!r} is already in the project's {_TABLE_FILE[kind]}")
    entry = (f'\t(lib (name {S.q(name)}) (type "KiCad") (uri {S.q(uri)}) (options "") '
             f'(descr {S.q(descr)}))\n')
    i = text.rstrip().rfind(")")
    _write_table(project_dir, kind, text[:i] + entry + text[i:])


@mcp.tool()
def list_library_table(kind: str = "sym", project: str | None = None) -> list[dict]:
    """Libraries KiCad sees: the global sym-lib-table / fp-lib-table plus the project's own table
    (project entries win over global ones with the same name). kind 'sym' or 'fp'. Each row: name,
    scope (global | project), uri, resolved path, exists, description, shadowed (a global entry a
    project entry hides)."""
    k = _kind(kind)
    pd = _project_dir(project) if project else None
    rows = _table_entries(KICAD_CONFIG / _TABLE_FILE[k], pd, "global")
    if pd:
        proj = _table_entries(pd / _TABLE_FILE[k], pd, "project")
        names = {r["name"] for r in proj}
        for r in rows:
            r["shadowed"] = r["name"] in names
        rows += proj
    for r in rows:
        r["exists"] = Path(r["path"]).exists()
    return rows


@mcp.tool()
def create_library(project: str, kind: str, name: str, description: str = "") -> dict:
    """Create an empty project library and register it in the project's table: kind 'sym' makes
    <project>/<name>.kicad_sym, 'fp' makes <project>/<name>.pretty. Refuses a name already used."""
    k = _kind(kind)
    pd = _project_dir(project)
    _lib_name(name)
    _text(description, "description", 200, empty=True)
    path = pd / (f"{name}.kicad_sym" if k == "sym" else f"{name}.pretty")
    if _entry_span(_table_text(pd, k), name):
        raise FileExistsError(f"{name!r} is already in the project's {_TABLE_FILE[k]}")
    if path.exists():
        raise FileExistsError(f"{path} already exists; use register_library to add it")
    if k == "sym":
        write_text(path, '(kicad_symbol_lib\n\t(version 20241209)\n\t(generator "kicad_mcp")\n'
                               '\t(generator_version "10.0")\n)\n')
    else:
        path.mkdir()
    try:
        _add_entry(pd, k, name, _uri_for(pd, path), description)
    except Exception:
        shutil.rmtree(path) if path.is_dir() else path.unlink()
        raise
    return {"name": name, "kind": k, "path": str(path)}


@mcp.tool()
def register_library(project: str, kind: str, name: str, path: str, description: str = "") -> dict:
    """Add an existing library to the project's table: a .kicad_sym file (kind 'sym') or a .pretty
    folder (kind 'fp'). Paths inside the project are stored as ${KIPRJMOD}/... so the project moves."""
    k = _kind(kind)
    pd = _project_dir(project)
    _lib_name(name)
    _text(path, "path", 1000)
    _text(description, "description", 200, empty=True)
    p = Path(path)
    if k == "sym" and not (p.is_file() and p.suffix == ".kicad_sym"):
        raise FileNotFoundError(f"No .kicad_sym file at {p}")
    if k == "fp" and not (p.is_dir() and p.suffix == ".pretty"):
        raise FileNotFoundError(f"No .pretty folder at {p}")
    if k == "sym":
        S.parse(read_text(p))
    _add_entry(pd, k, name, _uri_for(pd, p), description)
    return {"name": name, "kind": k, "uri": _uri_for(pd, p)}


@mcp.tool()
def remove_library_table_entry(project: str, kind: str, name: str) -> dict:
    """Remove a library from the project's table (the library file itself stays). The global table
    is KiCad's own configuration and is not edited."""
    k = _kind(kind)
    pd = _project_dir(project)
    _text(name, "library name", 100)
    text = _table_text(pd, k)
    span = _entry_span(text, name)
    if not span:
        raise KeyError(f"{name!r} is not in the project's {_TABLE_FILE[k]} (global entries are not edited)")
    s, e = span
    ls = text.rfind("\n", 0, s) + 1
    _write_table(pd, k, text[:ls] + text[e:].lstrip(" \t").removeprefix("\n"))
    return {"removed": name, "kind": k}


@mcp.tool()
def set_library_table_uri(project: str, kind: str, name: str, uri: str) -> dict:
    """Point a project library entry at another file or folder (e.g. '${KIPRJMOD}/libs/my.kicad_sym')."""
    k = _kind(kind)
    pd = _project_dir(project)
    _text(name, "library name", 100)
    _text(uri, "uri", 1000)
    text = _table_text(pd, k)
    span = _entry_span(text, name)
    if not span:
        raise KeyError(f"{name!r} is not in the project's {_TABLE_FILE[k]}")
    s, e = span
    block = re.sub(r'\(uri\s+"(?:[^"\\]|\\.)*"\)', lambda m: f"(uri {S.q(uri)})", text[s:e], count=1)
    _write_table(pd, k, text[:s] + block + text[e:])
    p = expand_uri(uri, pd)
    return {"name": name, "uri": uri, "path": str(p), "exists": p.exists()}


def _project_lib(project: str, kind: str, name: str) -> tuple[Path, Path]:
    """(project dir, library path) for a library in the project's table: only these are edited."""
    pd = _project_dir(project)
    _text(name, "library name", 100)
    for r in _table_entries(pd / _TABLE_FILE[kind], pd, "project"):
        if r["name"] == name:
            return pd, Path(r["path"])
    raise KeyError(f"{name!r} is not a project library (only libraries in the project's "
                   f"{_TABLE_FILE[kind]} are edited; copy parts into one first)")


# ============================================================================ library symbols
def _sym_lib_path(library: str, project: str | None) -> Path:
    _text(library, "library", 1000)
    p = Path(library)
    if p.suffix == ".kicad_sym" and p.is_file():
        return p
    _lib_name(library)
    return SC._lib_file(library, _project_dir(project) if project else None)


def _symbols(text: str) -> list[tuple[int, int, str]]:
    start = text.index("(kicad_symbol_lib")
    out = []
    for s, e in S.top_level_blocks(text, "symbol", start):
        m = re.match(r'\(symbol\s+"((?:[^"\\]|\\.)*)"', text[s:e])
        out.append((s, e, m.group(1).replace('\\"', '"').replace("\\\\", "\\") if m else ""))
    return out


def _props(tree) -> dict:
    return {p[1]: (p[2] if len(p) > 2 else "") for p in S.find(tree, "property")}


def _units(tree) -> int:
    return max([int(m.group(1)) for sub in S.find(tree, "symbol")
                if (m := re.search(r"_(\d+)_(\d+)$", sub[1]))] + [1])


def _pins(tree) -> list[dict]:
    out = []
    for sub in S.find(tree, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", sub[1])
        unit, style = (int(m.group(1)), int(m.group(2))) if m else (0, 1)
        if style > 1:
            continue
        for p in S.find(sub, "pin"):
            at = S.first(p, "at")
            num, nm = S.first(p, "number"), S.first(p, "name")
            out.append({"number": num[1] if num else "", "name": nm[1] if nm else "", "type": str(p[1]),
                        "shape": str(p[2]) if len(p) > 2 and not isinstance(p[2], list) else "line",
                        "unit": unit, "x_mm": float(at[1]), "y_mm": float(at[2]),
                        "angle": float(at[3]) if len(at) > 3 else 0.0,
                        "length_mm": float(S.first(p, "length")[1]) if S.first(p, "length") else 0.0,
                        "hidden": any(isinstance(c, list) and c[:2] == ["hide", "yes"] for c in p)
                        or "hide" in [str(c) for c in p if not isinstance(c, list)]})
    return out


@mcp.tool()
def list_library_symbols(library: str, project: str | None = None, query: str | None = None,
                         limit: int = 500) -> list[dict]:
    """Symbols in one library (nickname from the tables, or a .kicad_sym path): name, lib_id,
    description, keywords, pin count, units, extends (parent of a derived symbol), power.
    query keeps symbols whose name, description or keywords contain every word."""
    path = _sym_lib_path(library, project)
    text = SC._lib_text(str(path))
    words = (query or "").lower().split()
    nick = library if Path(library).suffix != ".kicad_sym" else Path(library).stem
    out, trees = [], {name: S.parse(text[s:e]) for s, e, name in _symbols(text)}
    for name, t in trees.items():
        ext = S.first(t, "extends")
        pr, line = _props(t), [name]
        while (up := S.first(t, "extends")) and up[1] in trees and up[1] not in line:   # pins and power are the root symbol's
            line.append(up[1])
            t = trees[up[1]]
            pr = _props(t) | pr
        row = {"name": name, "lib_id": f"{nick}:{name}", "description": pr.get("Description", ""),
               "keywords": pr.get("ki_keywords", ""), "pins": len(_pins(t)), "units": _units(t),
               "extends": ext[1] if ext else None, "power": S.first(t, "power") is not None}
        hay = f"{name} {row['description']} {row['keywords']}".lower()
        if all(w in hay for w in words):
            out.append(row)
    return first(out, max(1, int(limit)))


@mcp.tool()
def get_symbol_info(lib_id: str, project: str | None = None) -> dict:
    """One library symbol in full, read from the library (no schematic needed): properties, units,
    power flag, extends (derived symbols are shown flattened, as KiCad places them), pins with
    number, name, electrical type, shape, unit (0 = common to all units), position and length."""
    _text(lib_id, "lib_id", 300)
    if ":" not in lib_id:
        raise ValueError(f"lib_id must be 'Library:Name', got {lib_id!r}")
    lib, name = lib_id.split(":", 1)
    pd = _project_dir(project) if project else None
    raw = SC._lib_text(str(SC._lib_file(_lib_name(lib), pd)))
    try:
        own = S.parse(SC._lib_block(raw, name))
    except KeyError:
        raise KeyError(f"No symbol {name!r} in library {lib!r}. Try list_library_symbols / search_symbols.") from None
    t = S.parse(SC._resolve_symbol(lib_id, pd))
    ext = S.first(own, "extends")
    pr = _props(t)
    return {"lib_id": lib_id, "extends": ext[1] if ext else None, "power": S.first(t, "power") is not None,
            "properties": pr, "units": _units(t), "fp_filters": pr.get("ki_fp_filters", "").split(),
            "pins": _pins(t)}


def _write_lib(path: Path, text: str):
    S.parse(text)
    check_not_open(path)
    write_text(path, text)


def _rename_block(block: str, old: str, new: str) -> str:
    """Rename a top-level library symbol and its unit sub-symbols (old_U_B -> new_U_B)."""
    block = block.replace(f"(symbol {S.q(old)}", f"(symbol {S.q(new)}", 1)
    pat = re.compile(r'\(symbol\s+"' + re.escape(S.q(old)[1:-1]) + r'_(\d+_\d+)"')
    return pat.sub(lambda m: f"(symbol {S.q(new + '_' + m.group(1))}", block)


def _insert_symbol(text: str, block: str) -> str:
    i = text.rstrip().rfind(")")
    return text[:i].rstrip("\n\t ") + "\n\t" + block.strip() + "\n" + text[i:]


@mcp.tool()
def copy_library_symbol(lib_id: str, project: str, dest_library: str, new_name: str | None = None,
                        overwrite: bool = False, flatten: bool = True) -> dict:
    """Copy a symbol from any library into a project library (created and registered if missing),
    optionally under a new name: KiCad's import/export symbol. Derived symbols are flattened into a
    stand-alone symbol (flatten=False copies the derived symbol and its parents instead).
    overwrite replaces a symbol of that name in the destination."""
    _text(lib_id, "lib_id", 300)
    if ":" not in lib_id:
        raise ValueError(f"lib_id must be 'Library:Name', got {lib_id!r}")
    lib, name = lib_id.split(":", 1)
    _lib_name(lib)
    new = _item_name(new_name if new_name is not None else name)
    pd = _project_dir(project)
    _lib_name(dest_library, "dest_library")
    src_text = SC._lib_text(str(SC._lib_file(lib, pd)))
    try:
        SC._lib_block(src_text, name)
    except KeyError:
        raise KeyError(f"No symbol {name!r} in library {lib!r}") from None
    try:
        _, dest = _project_lib(project, "sym", dest_library)
    except KeyError:
        dest = Path(create_library(project, "sym", dest_library)["path"])
    text = read_text(dest)
    blocks = []
    if flatten:
        blocks.append((new, _rename_block(SC._resolve_symbol(lib_id, pd), lib_id, new)))
    else:
        cur, chain = name, []
        while cur:
            b = SC._lib_block(src_text, cur)
            chain.append((cur, b))
            m = re.search(r'\(extends\s+"((?:[^"\\]|\\.)*)"\)', b)
            cur = m.group(1) if m else None
            if cur and any(c == cur for c, _ in chain):
                raise ValueError(f"{lib_id} has a circular extends chain")
        have = {n for _, _, n in _symbols(text)}
        for i, (n, b) in enumerate(chain):
            if i == 0:
                blocks.append((new, _rename_block(b, n, new)))
            elif n not in have:
                blocks.append((n, b))
    existing = {n: (s, e) for s, e, n in _symbols(text)}
    for n, b in reversed(blocks):
        if n in existing and n == new:
            if not overwrite:
                raise FileExistsError(f"{dest_library} already has {n!r} (overwrite=True replaces it)")
            s, e = existing[n]
            text = text[:s] + b.strip() + text[e:]
            existing = {nn: (ss, ee) for ss, ee, nn in _symbols(text)}
        elif n in existing:
            continue
        else:
            text = _insert_symbol(text, b)
            existing = {nn: (ss, ee) for ss, ee, nn in _symbols(text)}
    _write_lib(dest, text)
    return {"lib_id": f"{dest_library}:{new}", "name": new, "library": str(dest),
            "copied": [n for n, _ in blocks]}


def _project_sheets(pd: Path) -> list[Path]:
    files = []
    for pro in pd.glob("*.kicad_pro"):
        root = pro.with_suffix(".kicad_sch")
        if root.exists():
            files += [Path(n["file"]) for n in H.tree(root) if Path(n["file"]).exists()]
    files += [p.resolve() for p in pd.glob("*.kicad_sch")]
    out = []
    for f in files:
        if f.resolve() not in out:
            out.append(f.resolve())
    return out


@mcp.tool()
def rename_library_symbol(project: str, library: str, name: str, new_name: str,
                          update_schematics: bool = True) -> dict:
    """Rename a symbol in a project library: its units, the Value field when it was the name, the
    'extends' of symbols derived from it, and (update_schematics) every placed symbol and embedded
    copy in the project's sheets, so nothing is left pointing at the old name."""
    pd, path = _project_lib(project, "sym", library)
    _item_name(name)
    _item_name(new_name, "new_name")
    text = read_text(path)
    spans = {n: (s, e) for s, e, n in _symbols(text)}
    if name not in spans:
        raise KeyError(f"No symbol {name!r} in {library}")
    if new_name in spans:
        raise FileExistsError(f"{library} already has {new_name!r}")
    if new_name == name:
        return {"renamed": 0}
    s, e = spans[name]
    block = _rename_block(text[s:e], name, new_name)
    block = re.sub(r'(\(property\s+"Value"\s+)' + re.escape(S.q(name)), lambda m: m.group(1) + S.q(new_name),
                   block, count=1)
    text = text[:s] + block + text[e:]
    text = text.replace(f"(extends {S.q(name)})", f"(extends {S.q(new_name)})")
    sheets_changed = []
    old_id, new_id = f"{library}:{name}", f"{library}:{new_name}"
    if update_schematics:
        for f in _project_sheets(pd):
            st = read_text(f)
            if S.q(old_id) not in st:
                continue
            check_not_open(f)
            ls = st.find("(lib_symbols")
            if ls >= 0:
                le = S.block_end(st, ls)
                lib_part = st[ls:le]
                for bs, be in reversed(list(S.top_level_blocks(lib_part, "symbol"))):
                    if lib_part.startswith(f"(symbol {S.q(old_id)}", bs):
                        b = lib_part[bs:be].replace(f"(symbol {S.q(old_id)}", f"(symbol {S.q(new_id)}", 1)
                        pat = re.compile(r'\(symbol\s+"' + re.escape(S.q(name)[1:-1]) + r'_(\d+_\d+)"')
                        b = pat.sub(lambda m: f"(symbol {S.q(new_name + '_' + m.group(1))}", b)
                        lib_part = lib_part[:bs] + b + lib_part[be:]
                st = st[:ls] + lib_part + st[le:]
            st = st.replace(f"(lib_id {S.q(old_id)})", f"(lib_id {S.q(new_id)})")
            S.parse(st)
            write_text(f, st)
            sheets_changed.append(f.name)
    _write_lib(path, text)
    return {"renamed": f"{old_id} -> {new_id}", "sheets_changed": sheets_changed}


@mcp.tool()
def delete_library_symbol(project: str, library: str, name: str) -> dict:
    """Delete a symbol from a project library. Refused while other symbols derive from it. Placed
    copies in schematics keep working (schematics embed their own copy)."""
    _, path = _project_lib(project, "sym", library)
    _item_name(name)
    text = read_text(path)
    spans = {n: (s, e) for s, e, n in _symbols(text)}
    if name not in spans:
        raise KeyError(f"No symbol {name!r} in {library}")
    children = [n for s, e, n in _symbols(text) if f"(extends {S.q(name)})" in text[s:e]]
    if children:
        raise ValueError(f"{name} is the parent of {children}; delete or re-parent those first")
    s, e = spans[name]
    ls = text.rfind("\n", 0, s) + 1
    _write_lib(path, text[:ls] + text[e:].lstrip(" \t").removeprefix("\n"))
    return {"deleted": f"{library}:{name}"}


@mcp.tool()
def set_library_symbol_field(project: str, library: str, symbol: str, field: str, value: str | None,
                             visible: bool | None = None) -> dict:
    """Set a property on a symbol in a project library (MPN, LCSC, Manufacturer, Datasheet,
    ki_keywords, ki_fp_filters, any custom field); new fields are hidden unless visible=True.
    value=None removes a custom field (Reference/Value/Footprint/Datasheet/Description stay).
    Placed symbols pick the change up with update_symbol_from_library."""
    _, path = _project_lib(project, "sym", library)
    _item_name(symbol)
    _text(field, "field", 100)
    if value is not None:
        _text(value, "value", 2000, empty=True)
    if visible is not None and not isinstance(visible, bool):
        raise TypeError("visible must be true, false or null")
    text = read_text(path)
    spans = {n: (s, e) for s, e, n in _symbols(text)}
    if symbol not in spans:
        raise KeyError(f"No symbol {symbol!r} in {library}")
    s, e = spans[symbol]
    block = text[s:e]
    props = list(S.top_level_blocks(block, "property"))
    hit = next(((ps, pe) for ps, pe in props if S.parse(block[ps:pe])[1] == field), None)
    previous = S.parse(block[hit[0]:hit[1]])[2] if hit else None
    if value is None:
        if field in _MANDATORY:
            raise ValueError(f"{field} is a mandatory field; set it to '' instead of removing it")
        if not hit:
            raise KeyError(f"{symbol} has no field {field!r}")
        ps, pe = hit
        ls = block.rfind("\n", 0, ps) + 1
        block = block[:ls] + block[pe:].lstrip(" \t").removeprefix("\n")
    elif hit:
        ps, pe = hit
        pb = re.sub(r'^(\(property\s+"(?:[^"\\]|\\.)*"\s+)"(?:[^"\\]|\\.)*"', lambda m: m.group(1) + S.q(value),
                    block[ps:pe], count=1)
        if visible is not None:
            pb = re.sub(r"\s*\(hide yes\)", "", pb)
            ei = pb.find("(effects")
            if not visible and ei >= 0:
                ee = S.block_end(pb, ei)
                pb = pb[:ee - 1].rstrip() + "\n\t\t\t\t(hide yes)\n\t\t\t)" + pb[ee:]
        block = block[:ps] + pb + block[pe:]
    else:
        hide = "" if visible else "\n\t\t\t\t(hide yes)"
        new = (f"(property {S.q(field)} {S.q(value)}\n\t\t\t(at 0 0 0)\n\t\t\t(effects\n\t\t\t\t(font\n"
               f"\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t){hide}\n\t\t\t)\n\t\t)")
        at = props[-1][1] if props else block.index("\n") + 1
        block = block[:at] + "\n\t\t" + new + block[at:]
    _write_lib(path, text[:s] + block + text[e:])
    return {"symbol": f"{library}:{symbol}", "field": field, "value": value, "previous": previous}


def _pin_on_grid(v: float) -> bool:
    return abs(v / GRID - round(v / GRID)) < 1e-6


@mcp.tool()
def validate_symbol_library(library: str, project: str | None = None) -> dict:
    """Check a symbol library (nickname or .kicad_sym path) for what breaks schematics: file does not
    parse, duplicate symbol names, 'extends' pointing at a missing symbol, missing Reference/Value,
    duplicate pin numbers in one unit (errors); pins off the 1.27 mm grid, symbols without pins
    (warnings). Returns counts and the issues."""
    path = _sym_lib_path(library, project)
    text = read_text(path)
    issues = []
    try:
        S.parse(text)
    except ValueError as e:
        return {"errors": 1, "warnings": 0, "symbols": 0,
                "issues": [{"severity": "error", "kind": "parse", "symbol": None, "message": str(e)}]}
    syms = _symbols(text)
    names = [n for _, _, n in syms]
    add = lambda sev, kind, sym, msg: issues.append({"severity": sev, "kind": kind, "symbol": sym, "message": msg})
    for n in sorted({n for n in names if names.count(n) > 1}):
        add("error", "duplicate_symbol", n, f"{n} is defined {names.count(n)} times")
    for s, e, n in syms:
        t = S.parse(text[s:e])
        ext = S.first(t, "extends")
        pr = _props(t)
        if ext and ext[1] not in names:
            add("error", "missing_parent", n, f"extends {ext[1]!r}, which is not in the library")
        for f in ("Reference", "Value"):
            if f not in pr:
                add("error", "missing_field", n, f"no {f} field")
        if ext:
            continue
        pins = _pins(t)
        if not pins and S.first(t, "power") is None:
            add("warning", "no_pins", n, "symbol has no pins")
        seen = {}
        for p in pins:
            key = (p["unit"], p["number"])
            if p["number"] and key in seen and seen[key] != (p["x_mm"], p["y_mm"]):
                add("error", "duplicate_pin", n, f"pin number {p['number']} used twice in unit {p['unit']}")
            seen.setdefault(key, (p["x_mm"], p["y_mm"]))
            if not (_pin_on_grid(p["x_mm"]) and _pin_on_grid(p["y_mm"])):
                add("warning", "off_grid_pin", n, f"pin {p['number']} at ({p['x_mm']}, {p['y_mm']}) is off the 1.27 mm grid")
    return {"symbols": len(syms), "errors": sum(i["severity"] == "error" for i in issues),
            "warnings": sum(i["severity"] == "warning" for i in issues), "issues": first(sorted(issues, key=lambda i: i["severity"] != "error"), 500)}


_MPN_KEYS = {"mpn", "mp", "manufacturer part number", "manufacturer_part_number", "part number", "pn",
             "mfr part", "mfr. part #", "mfg part number"}
_DIST_KEYS = {"lcsc", "lcsc part", "lcsc part #", "jlcpcb", "digikey", "digi-key_pn", "digikey_pn",
              "digikey part number", "mouser", "mouser part number"}


def _body_key(tree) -> str:
    subs = []
    for sub in S.find(tree, "symbol"):
        m = re.search(r"_(\d+_\d+)$", sub[1])
        subs.append(repr([m.group(1) if m else ""] + [c for c in sub[2:]]))
    return "|".join(sorted(subs))


@mcp.tool()
def find_duplicate_symbols(library: str, project: str | None = None) -> dict:
    """Groups of symbols in one library that are the same part under different names: same
    manufacturer part number (MPN / MP / 'Manufacturer Part Number' ...), same distributor number
    (LCSC, Digikey, Mouser), same Value + Footprint, or an identical drawn body and pins. Derived
    symbols share their parent's body on purpose and are matched by part numbers only."""
    path = _sym_lib_path(library, project)
    text = SC._lib_text(str(path))
    keys: dict[tuple, list[str]] = {}
    for s, e, n in _symbols(text):
        t = S.parse(text[s:e])
        pr = {k.strip().lower(): str(v).strip() for k, v in _props(t).items()}
        for k, v in pr.items():
            if v and v not in ("~", "-") and k in _MPN_KEYS:
                keys.setdefault(("mpn", v.upper()), []).append(n)
            if v and v not in ("~", "-") and k in _DIST_KEYS:
                keys.setdefault(("distributor", v.upper()), []).append(n)
        if pr.get("value") and pr.get("footprint"):
            keys.setdefault(("value+footprint", f"{pr['value']}|{pr['footprint']}"), []).append(n)
        if not S.first(t, "extends") and S.find(t, "symbol"):
            keys.setdefault(("body", _body_key(t)), []).append(n)
    groups, seen = [], set()
    for (kind, key), names in keys.items():
        names = sorted(set(names))
        if len(names) > 1 and tuple(names) not in seen:
            seen.add(tuple(names))
            groups.append({"match": kind, "key": key if kind != "body" else "identical body", "symbols": names})
    return {"library": str(path), "groups": groups}


# ============================================================================ footprint libraries
def _fp_lib_path(library: str, project: str | None) -> Path:
    from ..app import resolve_fp_lib
    _text(library, "library", 1000)
    p = Path(library)
    if p.suffix == ".pretty" and p.is_dir():
        return p
    _lib_name(library)
    return resolve_fp_lib(library, _project_dir(project) if project else None)


@mcp.tool()
def list_library_footprints(library: str, project: str | None = None, query: str | None = None) -> list[str]:
    """Footprint names in one library (nickname from the tables, or a .pretty path); query keeps
    names containing every word (case-insensitive)."""
    d = _fp_lib_path(library, project)
    words = (query or "").lower().split()
    return sorted(p.stem for p in d.glob("*.kicad_mod") if all(w in p.stem.lower() for w in words))


def _check_fp_loads(lib_dir: Path, name: str):
    import pcbnew
    fp = pcbnew.FootprintLoad(str(lib_dir), name)
    if fp is None:
        raise RuntimeError(f"pcbnew cannot read {lib_dir.name}/{name}.kicad_mod")
    return fp


def _name_source(text: str, source: str) -> str:
    """Set the footprint's Datasheet property to the library it was copied from."""
    value = S.q(f"copied from {source}")
    if re.search(r'\(property\s+"Datasheet"\s+"', text):
        return re.sub(r'(\(property\s+"Datasheet"\s+)"(?:[^"\\]|\\.)*"', lambda m: m.group(1) + value, text, count=1)
    prop = (f'\t(property "Datasheet" {value} (at 0 0 0) (layer "F.Fab") (hide yes) '
            f'(effects (font (size 1.27 1.27) (thickness 0.15))))\n')
    m = re.search(r"^\s*\((?:property|attr|fp_|pad)", text, re.M)
    return text[:m.start()] + prop + text[m.start():] if m else text


@mcp.tool()
def copy_library_footprint(footprint: str, project: str, dest_library: str, new_name: str | None = None,
                           overwrite: bool = False) -> dict:
    """Copy a footprint ('Lib:Name') from any library into a project footprint library (created and
    registered if missing), optionally renamed. overwrite replaces one of the same name."""
    _text(footprint, "footprint", 300)
    if ":" not in footprint:
        raise ValueError(f"footprint must be 'Library:Name', got {footprint!r}")
    lib, name = footprint.split(":", 1)
    _item_name(name, "footprint name")
    new = _item_name(new_name if new_name is not None else name, "new_name")
    pd = _project_dir(project)
    _lib_name(dest_library, "dest_library")
    src = _fp_lib_path(lib, project) / f"{name}.kicad_mod"
    if not src.is_file():
        raise FileNotFoundError(f"No footprint {name!r} in {lib}")
    try:
        _, dest = _project_lib(project, "fp", dest_library)
        dest.mkdir(exist_ok=True)
    except KeyError:
        dest = Path(create_library(project, "fp", dest_library)["path"])
    out = dest / f"{new}.kicad_mod"
    if out.exists() and not overwrite:
        raise FileExistsError(f"{dest_library} already has {new!r} (overwrite=True replaces it)")
    text = read_text(src)
    text = re.sub(r'^\((footprint|module)\s+(?:"(?:[^"\\]|\\.)*"|\S+)', lambda m: f"({m.group(1)} {S.q(new)}",
                  text, count=1)
    from ..output.fab import datasheet_of
    if not datasheet_of(text) and lib not in lib_table(pd / "fp-lib-table", pd):
        text = _name_source(text, footprint)  # drawn in a library elsewhere: say which, for fab_package
    old = read_text(out) if out.exists() else None
    write_text(out, text)
    try:
        _check_fp_loads(dest, new)
    except Exception:
        write_text(out, old) if old is not None else out.unlink()
        raise
    return {"footprint": f"{dest_library}:{new}", "name": new, "path": str(out)}


@mcp.tool()
def delete_library_footprint(project: str, library: str, name: str) -> dict:
    """Delete a footprint file from a project footprint library (stock and global libraries are
    never touched). Boards keep their own copy of placed footprints."""
    _, d = _project_lib(project, "fp", library)
    _item_name(name, "footprint name")
    f = d / f"{name}.kicad_mod"
    if not f.is_file():
        raise KeyError(f"No footprint {name!r} in {library}")
    f.unlink()
    return {"deleted": f"{library}:{name}"}


# ============================================================================ schematic
_FLAGS = ("in_bom", "on_board", "dnp", "exclude_from_sim")
_LABEL_HEADS = ("label", "global_label", "hierarchical_label")
_LABEL_KIND = {"local": "label", "label": "label", "global": "global_label", "global_label": "global_label",
               "hierarchical": "hierarchical_label", "hierarchical_label": "hierarchical_label"}


def _sch(schematic_path) -> SC.Sch:
    _text(schematic_path, "schematic_path", 1000)
    if not schematic_path.endswith(".kicad_sch"):
        raise ValueError(f"schematic_path must be a .kicad_sch file, got {schematic_path!r}")
    return SC.Sch(schematic_path)


def _ref(v, what: str = "ref") -> str:
    return _text(v, what, 64)


def _refs(v) -> list[str]:
    """One reference or a list of them."""
    if isinstance(v, str):
        return [_ref(v)]
    if not isinstance(v, (list, tuple)) or not v or len(v) > 1000:
        raise TypeError("refs must be a reference ('R1') or a non-empty list of references")
    return list(dict.fromkeys(_ref(r) for r in v))


def _cut_line(text: str, s: int, e: int) -> str:
    """Remove text[s:e] and, when it sits on its own line, that whole line (indent and newline), so a
    block inserted as one line comes out leaving the file exactly as before."""
    ls = text.rfind("\n", 0, s) + 1
    rest = text[e:]
    if text[ls:s].strip() == "" and rest.lstrip(" \t").startswith("\n"):
        return text[:ls] + rest.lstrip(" \t")[1:]
    return text[:s] + text[e:]


def _blocks(text: str, heads) -> list[tuple[int, int, str, list]]:
    """(start, end, head, tree) of every top-level item of the given kinds, in file order."""
    out = []
    for h in heads:
        out += [(s, e, h, S.parse(text[s:e])) for s, e in S.top_level_blocks(text, h)]
    return sorted(out, key=lambda b: b[0])


def _hidden(p) -> bool:
    eff = S.first(p, "effects")
    h = S.first(eff, "hide") if eff else None
    return bool((h and (len(h) == 1 or str(h[1]) == "yes")) or S.first(p, "hide"))


def _fields(t) -> dict:
    out = {}
    for p in S.find(t, "property"):
        at = S.first(p, "at") or [None, 0, 0]
        out[p[1]] = {"value": p[2], "x_mm": float(at[1]), "y_mm": float(at[2]),
                     "rotation_deg": float(at[3]) if len(at) > 3 else 0.0, "visible": not _hidden(p)}
    return out


def _flags(t) -> dict:
    return {f: (str(S.first(t, f)[1]) == "yes") if S.first(t, f) else (f != "dnp" and f != "exclude_from_sim")
            for f in _FLAGS}


def _prop_spans(block: str, name: str) -> list[tuple[int, int]]:
    return [(s, e) for s, e in S.top_level_blocks(block, "property") if S.parse(block[s:e])[1] == name]


def _set_field_block(block: str, field: str, value: str) -> str:
    """Set an existing field's value in one placed-symbol block (no-op if the field is missing)."""
    for s, e in _prop_spans(block, field):
        p = block[s:e]
        p = re.sub(r'^\(property\s+"(?:[^"\\]|\\.)*"\s+"(?:[^"\\]|\\.)*"',
                   lambda m: f"(property {S.q(field)} {S.q(value)}", p, count=1)
        block = block[:s] + p + block[e:]
        break
    return block


@mcp.tool()
def get_schematic_symbol(schematic_path: str, ref: str) -> dict:
    """Everything about one placed symbol: lib_id, position, rotation, mirror, unit(s), uuid, every
    field ({name: {value, x_mm, y_mm, rotation_deg, visible}}), the flags (in_bom, on_board, dnp,
    exclude_from_sim) and the absolute position of every pin of every placed unit."""
    sch = _sch(schematic_path)
    units = sch.find_units(_ref(ref))
    t = units[0][2]
    out = SC._sym_summary(t)
    out["uuid"] = (S.first(t, "uuid") or [None, None])[1]
    out["units_placed"] = sorted(SC._sym_summary(u)["unit"] for _, _, u in units)
    out["fields"] = _fields(t)
    out["flags"] = _flags(t)
    pins = []
    for _, _, u in units:
        try:
            pins += SC._pin_positions(sch, u)
        except KeyError:
            continue
    out["pins"] = pins
    return out | _not_read(sch, {ref})


@mcp.tool()
def set_symbol_flags(schematic_path: str, refs: str | list[str], dnp: bool | None = None,
                     in_bom: bool | None = None, on_board: bool | None = None,
                     exclude_from_sim: bool | None = None) -> dict:
    """Set the base-design flags of one or more symbols (every placed unit): dnp (Do Not Populate:
    marked DNP in the BOM and on the board), in_bom (False leaves it out of the BOM), on_board (False:
    no footprint on the PCB), exclude_from_sim. Flags left as None are not touched.
    Returns each symbol's flags after the change."""
    want = {"dnp": dnp, "in_bom": in_bom, "on_board": on_board, "exclude_from_sim": exclude_from_sim}
    for k, v in want.items():
        if v is not None and not isinstance(v, bool):
            raise TypeError(f"{k} must be true, false or null, got {v!r}")
    want = {k: v for k, v in want.items() if v is not None}
    refs = _refs(refs)
    sch = _sch(schematic_path)
    spans = [(s, e) for r in refs for s, e, _ in sch.find_units(r)]
    if not want:
        raise ValueError("Give at least one of dnp, in_bom, on_board, exclude_from_sim")
    text = sch.text
    for s, e in sorted(spans, reverse=True):
        block = text[s:e]
        for flag, v in want.items():
            yn = "yes" if v else "no"
            hit = list(S.top_level_blocks(block, flag))
            if hit:
                fs, fe = hit[0]
                block = block[:fs] + f"({flag} {yn})" + block[fe:]
            else:  # older files lack a flag: put it after (unit n) or the position
                anchor = list(S.top_level_blocks(block, "unit")) or list(S.top_level_blocks(block, "at"))
                i = anchor[0][1]
                block = block[:i] + f"\n\t\t({flag} {yn})" + block[i:]
        text = text[:s] + block + text[e:]
    sch.text = text
    sch.save()
    sch = SC.Sch(schematic_path)
    return {"symbols": {r: _flags(sch.find_units(r)[0][2]) for r in refs}}


@mcp.tool()
def remove_symbol_field(schematic_path: str, ref: str, field: str) -> dict:
    """Remove a custom field (MPN, LCSC, Note, ...) from a symbol (every placed unit). The mandatory
    fields Reference, Value, Footprint, Datasheet and Description can not be removed; set them to ''
    with set_symbol_field instead."""
    _text(field, "field", 100)
    if field in _MANDATORY:
        raise ValueError(f"{field} is a mandatory field and can not be removed (set it to '' instead)")
    sch = _sch(schematic_path)
    units = sch.find_units(_ref(ref))
    text, n = sch.text, 0
    for s, e, _ in sorted(units, key=lambda u: u[0], reverse=True):
        block = text[s:e]
        for ps, pe in reversed(_prop_spans(block, field)):
            block = _cut_line(block, ps, pe)
            n += 1
        text = text[:s] + block + text[e:]
    if not n:
        raise KeyError(f"{ref} has no field {field!r}")
    sch.text = text
    sch.save()
    return {"ref": ref, "field": field, "removed": n}


def _on_segment(px, py, a, b, tol) -> bool:
    (x0, y0), (x1, y1) = a, b
    dx, dy = x1 - x0, y1 - y0
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return math.hypot(px - x0, py - y0) <= tol
    u = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / L2))
    return math.hypot(px - (x0 + u * dx), py - (y0 + u * dy)) <= tol


def _wire_pts(t) -> list[tuple[float, float]]:
    return [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(t, "pts") or [], "xy")]


@mcp.tool()
def delete_wire(schematic_path: str, x_mm: float, y_mm: float, tolerance_mm: float = 0.1) -> dict:
    """Delete the wire segment(s) passing through the point (x_mm, y_mm), within tolerance_mm (pick a
    point in the middle of the segment to hit only that one). Junctions and labels stay.
    Returns how many were deleted and their end points; KeyError when no wire is there."""
    x, y = _num(x_mm, "x_mm"), _num(y_mm, "y_mm")
    tol = _num(tolerance_mm, "tolerance_mm", 0, 5)
    sch = _sch(schematic_path)
    hits = []
    for s, e, _, t in _blocks(sch.text, ("wire",)):
        pts = _wire_pts(t)
        if any(_on_segment(x, y, a, b, tol) for a, b in zip(pts, pts[1:])):
            hits.append((s, e, pts))
    if not hits:
        raise KeyError(f"No wire through ({x:g}, {y:g}); see list_schematic_items")
    text = sch.text
    for s, e, _ in reversed(hits):
        text = _cut_line(text, s, e)
    sch.text = text
    sch.save()
    return {"deleted": len(hits), "wires": [[list(p) for p in pts] for _, _, pts in hits]}


def _label_hits(text: str, name: str, kind, x, y, tol: float = 0.01) -> list:
    heads = _LABEL_HEADS if kind is None else (_LABEL_KIND[kind],)
    out = []
    for s, e, h, t in _blocks(text, heads):
        if t[1] != name:
            continue
        at = S.first(t, "at")
        if x is not None and abs(float(at[1]) - x) > tol:
            continue
        if y is not None and abs(float(at[2]) - y) > tol:
            continue
        out.append((s, e, h, t))
    return out


def _label_args(name, kind, x_mm, y_mm):
    _text(name, "label name", 500)
    if kind is not None and kind not in _LABEL_KIND:
        raise ValueError("kind must be local, global or hierarchical (or null for any)")
    x = None if x_mm is None else _num(x_mm, "x_mm")
    y = None if y_mm is None else _num(y_mm, "y_mm")
    return x, y


@mcp.tool()
def delete_label(schematic_path: str, name: str, x_mm: float | None = None, y_mm: float | None = None,
                 kind: str | None = None) -> dict:
    """Delete net labels with this text. kind ('local', 'global', 'hierarchical') and the point
    (x_mm, y_mm: the label's connection point) narrow it down; without them every label with that
    text on this sheet goes. Wires stay. KeyError when none matches."""
    x, y = _label_args(name, kind, x_mm, y_mm)
    sch = _sch(schematic_path)
    hits = _label_hits(sch.text, name, kind, x, y)
    if not hits:
        raise KeyError(f"No label {name!r}" + (f" at ({x_mm}, {y_mm})" if x is not None or y is not None else ""))
    text = sch.text
    for s, e, _, _ in reversed(hits):
        text = _cut_line(text, s, e)
    sch.text = text
    sch.save()
    return {"deleted": len(hits), "labels": [{"kind": h, "x_mm": float(S.first(t, "at")[1]),
                                              "y_mm": float(S.first(t, "at")[2])} for _, _, h, t in hits]}


@mcp.tool()
def move_label(schematic_path: str, name: str, x_mm: float, y_mm: float, relative: bool = False,
               kind: str | None = None, from_x_mm: float | None = None, from_y_mm: float | None = None,
               rotation_deg: float | None = None) -> dict:
    """Move a net label to (x_mm, y_mm), or by that offset with relative=True (snapped to the 1.27 mm
    grid). When several labels share the text, pick one with kind and/or its current point
    (from_x_mm, from_y_mm); relative=True moves all that match. rotation_deg (0/90/180/270) turns it.
    Only the label moves: it names a net only where its point touches a wire end or pin."""
    x, y = _label_args(name, kind, from_x_mm, from_y_mm)
    tx, ty = _num(x_mm, "x_mm"), _num(y_mm, "y_mm")
    if not isinstance(relative, bool):
        raise TypeError("relative must be true or false")
    if rotation_deg is not None and _num(rotation_deg, "rotation_deg", -360, 360) % 90:
        raise ValueError("rotation_deg must be a multiple of 90")
    sch = _sch(schematic_path)
    hits = _label_hits(sch.text, name, kind, x, y)
    if not hits:
        raise KeyError(f"No label {name!r} to move")
    if not relative and len(hits) > 1:
        raise ValueError(f"{len(hits)} labels named {name!r}: pick one with kind / from_x_mm, from_y_mm")
    text, moved = sch.text, []
    for s, e, h, t in reversed(hits):
        at = S.first(t, "at")
        ox, oy = float(at[1]), float(at[2])
        dx, dy = (SC._snap(tx), SC._snap(ty)) if relative else (v - o for v, o in zip(SC._spots(sch, [(tx, ty)])[0], (ox, oy)))
        rot = None if rotation_deg is None else float(rotation_deg) % 360
        block = SC._shift_block(text[s:e], dx, dy, rot)
        text = text[:s] + block + text[e:]
        moved.append({"kind": h, "from": [ox, oy], "to": [round(ox + dx, 4), round(oy + dy, 4)]})
    sch.text = text
    sch.save()
    return {"name": name, "moved": moved[::-1]}


def _net_of(nets: list[dict], pin: str | None = None, label: str | None = None):
    for n in nets:
        if pin is not None and any(f"{r}.{p}" == pin for r, p in n["nodes"]):
            return n
        if label is not None and (n["name"] == label or n["name"].endswith("/" + label)):
            return n
    return None


_key = SC._pk


class _Conn:
    """Connectivity of one sheet the way KiCad builds it from the file (checked with kicad-cli):
    things connect where their connection points coincide (pin ends, wire ends, labels, junctions,
    no-connects, sheet pins, bus-entry ends). Along a wire's middle only a junction or a label joins
    it: a pin end or another wire's end resting on a wire's middle does not connect. Labels of the
    same text join, whatever their kind, and so do power symbols by value
    and a part's hidden power inputs by pin name. A bus entry's end on a bus joins nothing."""

    MEMBERS = ("pin", "label", "nc", "spin", "entry")  # what makes a pin 'connected' for ERC

    def __init__(self, sch: SC.Sch, by_name: bool = True, refs: dict | None = None):
        self.p: dict = {}
        self.kinds: dict = {}   # node -> kind
        self.pins: list = []    # (pin dict, node, is_power)
        self.labels: list = []  # (head, text, key, node)
        self.wires: list = []   # (node, a, b)
        self.at: dict = {}      # key -> [node]
        self.by_pin_name: set = set()   # hidden power inputs: on the net of their own name with no wire
        tree = sch.tree
        n = 0

        def add(kind, x, y, name=None):
            nonlocal n
            n += 1
            node = (kind, n) if name is None else (kind, n, name)
            self.kinds[node] = kind
            self.at.setdefault(_key(x, y), []).append(node)
            return node

        for w in S.find(tree, "wire"):
            pts = _wire_pts(w)
            for a, b in zip(pts, pts[1:]):
                n += 1
                node = ("wire", n)
                self.kinds[node] = "wire"
                self.wires.append((node, a, b))
                for q in (a, b):
                    self.at.setdefault(_key(*q), []).append(node)
        for head in _LABEL_HEADS:
            for lb in S.find(tree, head):
                at = S.first(lb, "at")
                node = add("label", float(at[1]), float(at[2]))
                self.labels.append((head, str(lb[1]), _key(at[1], at[2]), node))
                if by_name:
                    self.union(node, ("NAME", str(lb[1])))
        for head, kind in (("junction", "junction"), ("no_connect", "nc")):
            for j in S.find(tree, head):
                at = S.first(j, "at")
                add(kind, float(at[1]), float(at[2]))
        buses = [seg for bus in S.find(tree, "bus") for pts in [_wire_pts(bus)] for seg in zip(pts, pts[1:])]
        for be in S.find(tree, "bus_entry"):
            at, size = S.first(be, "at"), S.first(be, "size")
            x0, y0 = float(at[1]), float(at[2])
            ends = [(x, y) for x, y in ((x0, y0), (x0 + float(size[1]), y0 + float(size[2])))
                    if not any(_on_segment(x, y, a, b, 1e-3) for a, b in buses)]
            nodes = [add("entry", x, y) for x, y in ends]
            if len(nodes) == 2:
                self.union(*nodes)
        for b in H.sheet_blocks(sch.text):
            for sp in b["pins"]:
                add("spin", sp["x_mm"], sp["y_mm"], f"{b['name']}.{sp['name']}")
        for _, _, sym in sch.placed():
            try:
                pins = SC._pin_positions(sch, sym)
            except KeyError:
                continue
            if ref := (refs or {}).get(str((S.first(sym, "uuid") or [None, None])[1])):
                pins = [p | {"pin": f"{ref}.{p['pin'].rpartition('.')[2]}"} for p in pins]
            power = _is_power(sch, sym)
            hidden = {p["number"] for p in SC._lib_pins(sch.lib_symbol_tree(SC._lib_key(sym)), SC._sym_summary(sym)["unit"]) if p["hidden"]}
            for pin in pins:
                node = add("pin", pin["x_mm"], pin["y_mm"], pin["pin"])
                self.pins.append((pin, node, power))
                if power and by_name and pin["type"] == "power_in":   # a PWR_FLAG names no net
                    self.union(node, ("NAME", SC._prop(sym, "Value") or ""))
                elif not power and pin["type"] == "power_in" and S.ref_pin(pin["pin"])[1] in hidden:
                    self.by_pin_name.add(node)
                    if by_name:
                        self.union(node, ("NAME", pin["name"]))
        for k, nodes in self.at.items():
            for node in nodes:
                self.union(node, ("PT", k))
            if any(self.kinds[nd] in ("junction", "label") for nd in nodes):
                for node, a, b in self.wires:
                    if _on_segment(k[0], k[1], a, b, 1e-3):
                        self.union(node, ("PT", k))

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb

    def members(self) -> dict:
        out: dict = {}
        for node, kind in self.kinds.items():
            if kind in self.MEMBERS:
                out.setdefault(self.find(node), []).append(node)
        return out


def _kicad_refs(sch: SC.Sch, path: str | None = None) -> dict:
    """{symbol uuid: the reference KiCad gives it} for a sheet used once, or for one use of it (path, as sheets.tree has it). KiCad reads
    it from the symbol's instances; the Reference field may hold another project's, as after a sheet is copied."""
    refs = {str(S.first(t, "uuid")[1]): {str(q[1]): str(S.first(q, "reference")[1]) for p in S.find(S.first(t, "instances"), "project")
                                         for q in S.find(p, "path")} for _, _, t in sch.placed()
            if S.first(t, "instances") and S.first(t, "uuid")}
    if path is not None:
        return {u: r[path] for u, r in refs.items() if path in r}
    if all(len(set(r.values())) < 2 for r in refs.values()):
        return {}
    _, paths = H.instance_paths(sch.path)
    return {u: r[paths[0]] for u, r in refs.items() if len(paths) == 1 and paths[0] in r}


@mcp.tool()
def schematic_connections_at(schematic_path: str, x_mm: float, y_mm: float) -> dict:
    """What is connected at a point (a pin end, a wire anywhere along it, a junction or a label):
    the net name as KiCad names it (from kicad-cli's netlist of the whole project), the pins on this
    sheet on that net (joined through wires, junctions and same-named labels or power symbols),
    every pin of the net in the project (net_pins), and the labels involved. When things meet at the
    point without connecting (a pin end on the middle of a wire, with no junction) the pin's net is
    reported and the others are listed in not_connected_here. Nothing there: net is null. On a sheet that the project doesn't
    use, net is null too and a note says so: KiCad's netlist has other parts under the same references."""
    from .netlist import read
    x, y = _num(x_mm, "x_mm"), _num(y_mm, "y_mm")
    sch = _sch(schematic_path)
    c = _Conn(sch, by_name=True, refs=_kicad_refs(sch))
    k = _key(x, y)
    here = list(c.at.get(k, []))
    here += [node for node, a, b in c.wires if node not in here and _on_segment(x, y, a, b, 1e-3)]
    if not here:
        return {"x_mm": x, "y_mm": y, "net": None, "pins": [], "net_pins": [], "labels": [],
                "not_connected_here": [], **_not_read(sch)}
    rank = {"pin": 0, "label": 1, "spin": 2, "junction": 3, "entry": 4, "nc": 5, "wire": 6}
    best = min(here, key=lambda nd: rank.get(c.kinds[nd], 9))
    comp = c.find(best)
    pins = sorted(p["pin"] for p, node, power in c.pins if not power and c.find(node) == comp)
    labels = sorted({text for _, text, _, node in c.labels if c.find(node) == comp})
    power = sorted({str(nm[1]) for nm in list(c.p) if isinstance(nm, tuple) and nm[0] == "NAME"
                    and c.find(nm) == comp})
    others = sorted({p["pin"] for p, node, pw in c.pins
                     if not pw and c.find(node) != comp and any(c.find(h) == c.find(node) for h in here)})
    if not _in_project(sch.path):
        return {"x_mm": x, "y_mm": y, "net": None, "pins": pins, "net_pins": pins, "labels": labels, "not_connected_here": others,
                "note": f"no sheet of this project places {sch.path.name}, so KiCad gives its nets no names: this is what the sheet's own drawing joins", **_not_read(sch)}
    _, nets = read(str(sch.path))
    net = None
    for p in pins:
        net = _net_of(nets, pin=p)
        if net:
            break
    for name in labels + power:
        if net:
            break
        net = _net_of(nets, label=name)
    return {"x_mm": x, "y_mm": y, "net": net["name"] if net else None, "pins": pins,
            "net_pins": sorted(f"{r}.{p}" for r, p in net["nodes"]) if net else [], "labels": labels,
            "not_connected_here": others, **_not_read(sch)}


def _in_project(sheet: Path) -> bool:
    """Whether the design that the sheet's folder holds has it: as its root, or placed by a sheet of it."""
    from .sheets import project_root, tree
    root = Path(project_root(str(sheet))).resolve()
    try:
        return sheet.resolve() in {root, *(Path(s["file"]).resolve() for s in tree(root))}
    except ValueError:          # a root with no uuid: nothing says what it places
        return True


def _not_read(sch: SC.Sch, refs=None) -> dict:
    """The parts (all, or of refs) whose drawing is not in the sheet, for a tool's answer: what it says is without them."""
    gone = set()
    for _, _, t in sch.placed():
        try:
            sch.lib_symbol_tree(SC._lib_key(t))
        except KeyError:
            gone.add(SC._prop(t, "Reference") or "?")
    gone = sorted(gone if refs is None else gone & set(refs))
    return {"not_looked_at": [f"{r}: its symbol's drawing is not in the sheet, so its pins and body are not known" for r in gone]} if gone else {}


def _symbol_boxes(sch: SC.Sch, refs: dict | None = None) -> list[tuple[str, int, list]]:
    """(ref, unit, [(l, t, r, b) per drawn shape]) of every placed unit. refs: as _kicad_refs() gives them."""
    from . import sch_router as R
    out = []
    for _, _, t in sch.placed():
        info = SC._sym_summary(t)
        try:
            boxes = R._placed_shapes(sch, t, sch.lib_symbol_tree(SC._lib_key(t)))
        except KeyError:
            continue
        if boxes:
            out.append(((refs or {}).get(str((S.first(t, "uuid") or [None, None])[1]), info["ref"]), info["unit"], boxes))
    return out


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _box_overlap(a, b, eps: float = 0.01) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > eps and min(a[3], b[3]) - max(a[1], b[1]) > eps


def _seg_hits_box(p, q, box, eps: float = 0.05) -> bool:
    """Does segment p-q pass through the inside of box? A box flat on one axis (a line drawn in the
    symbol) counts on that axis edge to edge; the other axis is shrunk by eps so a wire ending at a
    pin, or running along the outline, does not count."""
    l, t, r, b = box
    if r - l > 2 * eps:
        l, r = l + eps, r - eps
    if b - t > 2 * eps:
        t, b = t + eps, b - eps
    u0, u1 = 0.0, 1.0
    dx, dy = q[0] - p[0], q[1] - p[1]
    for d, lo, hi, s in ((dx, l, r, p[0]), (dy, t, b, p[1])):
        if abs(d) < 1e-12:
            if s < lo - 1e-9 or s > hi + 1e-9:
                return False
            continue
        a0, a1 = (lo - s) / d, (hi - s) / d
        if a0 > a1:
            a0, a1 = a1, a0
        u0, u1 = max(u0, a0), min(u1, a1)
        if u0 > u1 + 1e-12:
            return False
    return True


@mcp.tool()
def schematic_items_in_region(schematic_path: str, x0_mm: float, y0_mm: float, x1_mm: float, y1_mm: float) -> dict:
    """Everything in (or crossing) a rectangle given by two corners: symbols whose anchor is inside or
    whose body reaches in, wire segments that cross it, labels, junctions and no-connects inside."""
    xs = sorted((_num(x0_mm, "x0_mm"), _num(x1_mm, "x1_mm")))
    ys = sorted((_num(y0_mm, "y0_mm"), _num(y1_mm, "y1_mm")))
    region = (xs[0], ys[0], xs[1], ys[1])
    inside = lambda x, y: region[0] <= x <= region[2] and region[1] <= y <= region[3]
    sch = _sch(schematic_path)
    boxes = {}
    for ref, unit, bs in _symbol_boxes(sch):
        boxes[(ref, unit)] = bs
    symbols = []
    for _, _, t in sch.placed():
        info = SC._sym_summary(t)
        bs = boxes.get((info["ref"], info["unit"]), [])
        if inside(info["x_mm"], info["y_mm"]) or any(
                min(b[2], region[2]) >= max(b[0], region[0]) and min(b[3], region[3]) >= max(b[1], region[1])
                for b in bs):
            symbols.append(info)
    wires = []
    for _, _, _, t in _blocks(sch.text, ("wire",)):
        pts = _wire_pts(t)
        for a, b in zip(pts, pts[1:]):
            if inside(*a) or inside(*b) or _seg_hits_box(a, b, region, eps=0):
                wires.append([list(a), list(b)])
    labels, junctions, ncs = [], [], []
    for _, _, h, t in _blocks(sch.text, _LABEL_HEADS + ("junction", "no_connect")):
        at = S.first(t, "at")
        x, y = float(at[1]), float(at[2])
        if not inside(x, y):
            continue
        if h in _LABEL_HEADS:
            labels.append({"kind": h, "text": t[1], "x_mm": x, "y_mm": y})
        else:
            (junctions if h == "junction" else ncs).append([x, y])
    return {"region": list(region), "symbols": symbols, "wires": wires, "labels": labels,
            "junctions": junctions, "no_connects": ncs, **_not_read(sch)}


@mcp.tool()
def check_schematic_layout(schematic_path: str) -> dict:
    """Layout problems a reviewer would circle: overlapping_symbols (two bodies drawn over each
    other), wires_through_symbols (a wire crossing a body instead of ending at a pin) and
    fields_over_own_body (a visible Reference / Value printed over its own symbol; fix with
    autoplace_fields). Empty lists mean a clean sheet."""
    from . import sch_router as R
    sch = _sch(schematic_path)
    units = _symbol_boxes(sch)
    overlaps = []
    for i, (ra, ua, ba) in enumerate(units):
        for rb, ub, bb in units[i + 1:]:
            if ra == rb:
                continue
            if _box_overlap(_union(ba), _union(bb)) and any(_box_overlap(p, q) for p in ba for q in bb):
                overlaps.append({"symbols": [ra, rb], "boxes": [[round(v, 3) for v in _union(ba)],
                                                                [round(v, 3) for v in _union(bb)]]})
    through = []
    for _, _, _, t in _blocks(sch.text, ("wire",)):
        pts = _wire_pts(t)
        for a, b in zip(pts, pts[1:]):
            for ref, unit, bs in units:
                if any(_seg_hits_box(a, b, box) for box in bs):
                    through.append({"symbol": ref, "unit": unit, "wire": [list(a), list(b)]})
    by_ref: dict = {}
    for ref, _, bs in units:
        by_ref.setdefault(ref, []).extend(bs)
    fields = []
    for ref, field, box in R.text_boxes(sch, owners=True):
        if any(_box_overlap(box, b) for b in by_ref.get(ref, [])):
            fields.append({"ref": ref, "field": field, "box": [round(v, 3) for v in box]})
    return {"overlapping_symbols": overlaps, "wires_through_symbols": through, "fields_over_own_body": fields, **_not_read(sch)}


def _snapv(v: float, g: float) -> float:
    return round(round(v / g) * g, 4)


@mcp.tool()
def snap_schematic_to_grid(schematic_path: str, grid_mm: float = 1.27) -> dict:
    """Put everything that connects back on the grid: wire and bus end points, labels, junctions,
    no-connects, bus entries, symbols (their fields move with them) and sheets (with their pins).
    Off-grid items are what make wires that look connected not connect. grid_mm defaults to KiCad's
    1.27 mm (50 mil). A symbol goes by its pins: one whose pins can't all be on the grid moves by its origin. Nothing is written
    when a connection would change. Running it twice changes nothing the second time."""
    g = _num(grid_mm, "grid_mm", 0.01, 25.4)
    sch = _sch(schematic_path)
    text = sch.text
    edits, counts = [], {}
    xy_re = re.compile(r"\(xy\s+(-?[\d.]+)\s+(-?[\d.]+)\)")
    for s, e, h, t in _blocks(text, ("wire", "bus")):
        block = text[s:e]
        new = xy_re.sub(lambda m: f"(xy {S.fmt(_snapv(float(m.group(1)), g))} {S.fmt(_snapv(float(m.group(2)), g))})",
                        block)
        if S.parse(new) != t:
            edits.append((s, e, new))
            counts[h] = counts.get(h, 0) + 1
    for s, e, h, t in _blocks(text, _LABEL_HEADS + ("junction", "no_connect", "bus_entry", "symbol", "sheet")):
        at = S.first(t, "at")
        if not at:
            continue
        x, y = float(at[1]), float(at[2])
        dx, dy = round(_snapv(x, g) - x, 4), round(_snapv(y, g) - y, 4)
        if h == "symbol":
            try:
                pins = SC._pin_positions(sch, t)
            except KeyError:            # its drawing is missing: it goes by its origin
                pins = []
            steps = {(round(_snapv(p["x_mm"], g) - p["x_mm"], 4), round(_snapv(p["y_mm"], g) - p["y_mm"], 4)) for p in pins}
            if len(steps) == 1:
                (dx, dy), = steps
        if dx or dy:
            edits.append((s, e, SC._shift_block(text[s:e], dx, dy)))
            counts[h] = counts.get(h, 0) + 1
    for s, e, new in sorted(edits, reverse=True):
        text = text[:s] + new + text[e:]
    if edits:
        from .project_nets import nets_must_stay
        with nets_must_stay(schematic_path, f"putting this sheet on a {g:g} mm grid"):
            sch.text = text
            sch.save()
    return {"grid_mm": g, "snapped": counts, "items": len(edits)}


def _lib_id(v) -> str:
    _text(v, "lib_id", 200)
    if v.count(":") != 1 or not all(v.split(":")) or re.search(r'["\\/\s]', v):
        raise ValueError(f"lib_id must be 'Library:Symbol', got {v!r}")
    return v


def _remove_unused_lib_symbols(text: str, lib_ids) -> str:
    ls = text.find("(lib_symbols")
    if ls < 0:
        return text
    for lid in lib_ids:
        if re.search(r"\(lib_id\s+" + re.escape(S.q(lid)) + r"\)", text[S.block_end(text, ls):]):
            continue
        ls = text.find("(lib_symbols")
        for s, e in S.top_level_blocks(text, "symbol", ls):
            if text.startswith(f"(symbol {S.q(lid)}", s):
                text = _cut_line(text, s, e)
                break
    return text


@mcp.tool()
def replace_symbol(schematic_path: str, refs: str | list[str], lib_id: str, keep_value: bool = True) -> dict:
    """Swap the library part behind placed symbols (e.g. 'Device:R' -> 'Device:R_Small', or a
    project-library copy) keeping reference, position, rotation, footprint and every field.
    The Value is kept unless it was just the old part's default name (keep_value=False: always take
    the new part's default). Pins are matched by number: pins_moved lists pins that now sit
    somewhere else (their wires no longer reach them), pins_dropped those the new part lacks."""
    refs = _refs(refs)
    _lib_id(lib_id)
    if not isinstance(keep_value, bool):
        raise TypeError("keep_value must be true or false")
    sch = _sch(schematic_path)
    units = [(r, u) for r in refs for u in sch.find_units(r)]
    sch.ensure_lib_symbol(lib_id)
    new_lib = sch.lib_symbol_tree(lib_id)
    n_units = max([int(m.group(1)) for sub in S.find(new_lib, "symbol")
                   if (m := re.search(r"_(\d+)_(\d+)$", sub[1]))] + [1])
    new_default = SC._prop(new_lib, "Value") or lib_id.split(":")[1]
    old_ids, moved, dropped, unread = set(), [], [], _not_read(sch, refs)
    # positions are worked out on the file as it is before any edit (spans shift once we splice)
    plan = []
    for ref, (s0, e0, t0) in units:
        info = SC._sym_summary(t0)
        if info["unit"] > n_units:
            raise ValueError(f"{ref} is unit {info['unit']}; {lib_id} has only {n_units} unit(s)")
        old_ids.add(info["lib_id"])
        try:
            old_pins = {p["pin"]: (p["x_mm"], p["y_mm"]) for p in SC._pin_positions(sch, t0)}
            old_lib = sch.lib_symbol_tree(SC._lib_key(t0))
            old_default = SC._prop(old_lib, "Value") or info["lib_id"].split(":")[1]
        except KeyError:
            old_pins, old_default = {}, info["lib_id"].split(":")[-1]
        plan.append((ref, info, t0, old_pins, old_default))
    text = sch.text
    for ref, info, t0, old_pins, old_default in plan:
        s, e, _ = _find_same(text, t0)
        block = text[s:e]
        block = re.sub(r'\(lib_id\s+"(?:[^"\\]|\\.)*"\)', lambda m: f"(lib_id {S.q(lib_id)})", block, count=1)
        for ls_, le_ in reversed(list(S.top_level_blocks(block, "lib_name"))):
            block = _cut_line(block, ls_, le_)
        if not keep_value or info["value"] == old_default:
            block = _set_field_block(block, "Value", new_default)
        pin_spans = list(S.top_level_blocks(block, "pin"))
        uuids = {S.parse(block[a:b])[1]: (S.first(S.parse(block[a:b]), "uuid") or [None, None])[1]
                 for a, b in pin_spans}
        new_pins = SC._lib_pins(new_lib, info["unit"])
        pin_txt = "".join(f"\t\t(pin {S.q(p['number'])}\n\t\t\t(uuid {S.q(uuids.get(p['number']) or _uuid())})\n\t\t)\n"
                          for p in new_pins)
        if pin_spans:
            at = block.rfind("\n", 0, pin_spans[0][0]) + 1
            for a, b in reversed(pin_spans):
                block = _cut_line(block, a, b)
        else:
            i = block.index("(instances")
            at = block.rfind("\n", 0, i) + 1
        block = block[:at] + pin_txt + block[at:]
        text = text[:s] + block + text[e:]
        t_new = S.parse(block)
        sch.text = text
        try:
            now = {p["pin"]: (p["x_mm"], p["y_mm"]) for p in SC._pin_positions(sch, t_new)}
        except KeyError:
            now = {}
        moved += [p for p in now if p in old_pins and (abs(now[p][0] - old_pins[p][0]) > 1e-3
                                                        or abs(now[p][1] - old_pins[p][1]) > 1e-3)]
        dropped += [p for p in old_pins if p not in now]
    text = _remove_unused_lib_symbols(text, old_ids - {lib_id})
    sch.text = text
    sch.save()
    return {"replaced": refs, "lib_id": lib_id, "pins_moved": sorted(set(moved)),
            "pins_dropped": sorted(set(dropped)), **unread}


def _find_same(text: str, t0):
    """(start, end, tree) of the placed symbol whose uuid is t0's."""
    u = (S.first(t0, "uuid") or [None, None])[1]
    for s, e in S.top_level_blocks(text, "symbol"):
        t = S.parse(text[s:e])
        if (u and (S.first(t, "uuid") or [None, None])[1] == u) or (not u and t == t0):
            return s, e, t
    raise KeyError("symbol vanished while editing")


def _project_files(sch: SC.Sch) -> list[Path]:
    """Every sheet file of the project this sheet belongs to (this one first)."""
    me = sch.path.resolve()
    files = [me]
    try:
        for n in H.tree(start=me):
            f = Path(n["file"]).resolve()
            if f.exists() and f not in files:
                files.append(f)
    except (ValueError, OSError):
        pass
    return files


_is_power = SC._is_power


def _net_names(sch: SC.Sch) -> set[str]:
    """Label texts and power-symbol values in this sheet."""
    names = {t[1] for _, _, _, t in _blocks(sch.text, _LABEL_HEADS)}
    names |= {SC._prop(t, "Value") for _, _, t in sch.placed() if _is_power(sch, t)}
    return names


_LABEL_HEAD_RE = re.compile(r'^(\((?:label|global_label|hierarchical_label)\s+)"(?:[^"\\]|\\.)*"')


@mcp.tool()
def rename_net(schematic_path: str, old: str, new: str, merge: bool = False) -> dict:
    """Rename a net by renaming what names it: the local and hierarchical labels with that text on
    this sheet (and the matching pins on the parent's sheet box), and global labels and power
    symbols with that name on every sheet of the project. old may be the bare name ('VBUS') or the
    netlist name ('/VBUS'). Renaming onto a name that is already in use merges the two nets, so
    that needs merge=True."""
    from . import sch_router as R
    _text(old, "old net name", 200)
    _text(new, "new net name", 200)
    if not R._NAME_OK.fullmatch(new) or " " in new:
        raise ValueError(f"Bad net name {new!r}: no spaces or quotes, and braces only as in ~{{RESET}}")
    if not isinstance(merge, bool):
        raise TypeError("merge must be true or false")
    sch = _sch(schematic_path)
    files = _project_files(sch)
    sheets = {f: (sch if f == files[0] else SC.Sch(str(f))) for f in files}
    names = set().union(*(_net_names(s) for s in sheets.values()))
    if old not in names and "/" in old:
        old = old.rsplit("/", 1)[1]
    if old not in names:
        raise KeyError(f"No label or power symbol names the net {old!r}")
    if new == old:
        raise ValueError("new name is the old name")
    if new in names and not merge:
        raise ValueError(f"A net named {new!r} already exists; renaming onto it merges the nets (merge=True)")
    changed = {}
    # a sheet where the name is global has its local and hierarchical labels of that name on the same net
    whole = {files[0]} | {f for f, s in sheets.items() if any(h == "global_label" and t[1] == old for _, _, h, t in _blocks(s.text, _LABEL_HEADS))
                          or any(_is_power(s, t) and SC._prop(t, "Value") == old for _, _, t in s.placed())}
    hier = {f for f in whole if any(h == "hierarchical_label" and t[1] == old for _, _, h, t in _blocks(sheets[f].text, _LABEL_HEADS))}
    for f, s in sheets.items():
        text = s.text
        edits = []
        for bs, be, h, t in _blocks(text, _LABEL_HEADS):
            if t[1] == old and (f in whole or h == "global_label"):
                edits.append((bs, be, _LABEL_HEAD_RE.sub(lambda m: m.group(1) + S.q(new), text[bs:be], count=1)))
        for bs, be, t in s.placed():
            if _is_power(s, t) and SC._prop(t, "Value") == old:
                edits.append((bs, be, _set_field_block(text[bs:be], "Value", new)))
        # the parent's sheet pins for a renamed hierarchical label
        for b in H.sheet_blocks(text) if hier else []:
            if (f.parent / (b["file"] or "")).resolve() not in hier:
                continue
            bs, be = b["span"]
            blk = re.sub(r'(\(pin\s+)' + re.escape(S.q(old)) + r'(\s)', lambda m: m.group(1) + S.q(new) + m.group(2),
                         text[bs:be])
            if blk != text[bs:be]:
                edits.append((bs, be, blk))
        if edits:
            for bs, be, blk in sorted(edits, reverse=True):
                text = text[:bs] + blk + text[be:]
            changed[f] = (s, text, len(edits))
    if not changed:
        raise KeyError(f"Nothing on this sheet (or a global label / power symbol elsewhere) names {old!r}")
    for f, (s, text, _) in changed.items():
        check_not_open(f)
    from .project_nets import nets_must_stay
    with nullcontext() if merge else nets_must_stay(schematic_path, f"renaming {old} to {new}", called=False):
        for f, (s, text, _) in changed.items():
            s.text = text
            s.save()
    return {"old": old, "new": new, "items_renamed": sum(n for _, _, n in changed.values()),
            "files": [str(f) for f in changed]}


@mcp.tool()
def list_unconnected_pins(schematic_path: str) -> dict:
    """Pins on this sheet that connect to nothing: no wire to another pin, label, power symbol or
    sheet pin, and no no-connect flag (exactly what ERC reports as 'pin not connected'; a pin with
    only a dangling wire still counts). No-connect type pins are left out, as ERC does. Fix each by
    wiring it, labelling it (label_pin) or marking it with add_no_connect."""
    sch = _sch(schematic_path)
    c = _Conn(sch, by_name=False, refs=_kicad_refs(sch))
    members = c.members()
    out = []
    for p, node, power in c.pins:
        if power or p["type"] == "no_connect" or node in c.by_pin_name:
            continue
        if len(members.get(c.find(node), ())) <= 1:
            out.append({k: p[k] for k in ("pin", "name", "type", "x_mm", "y_mm")})
    return {"pins": out, "count": len(out), **_not_read(sch)}


@mcp.tool()
def set_sheet_property(schematic_path: str, sheet: str, new_name: str | None = None,
                       fields: dict | None = None) -> dict:
    """Edit a sub-sheet box in its parent (schematic_path = the parent file): new_name renames the
    sheet (net names inside become '/<new_name>/...'), fields sets custom fields
    ({'Note': 'text'}; a value of null removes that field; new fields are hidden).
    Sheetname / Sheetfile can not be set through fields."""
    _text(sheet, "sheet", 200)
    if new_name is not None:
        _text(new_name, "new_name", 200)
        if "/" in new_name:
            raise ValueError("A sheet name can not contain '/'")
    if fields is not None:
        if not isinstance(fields, dict):
            raise TypeError("fields must be an object {name: value or null}")
        for k, v in fields.items():
            _text(k, "field name", 100)
            if k in ("Sheetname", "Sheet name", "Sheetfile", "Sheet file"):
                raise ValueError(f"{k} is set with new_name (or by moving the file), not through fields")
            if v is not None:
                _text(v, f"value of {k}", 1000, empty=True)
    if new_name is None and not fields:
        raise ValueError("Nothing to change: give new_name and/or fields")
    sch = _sch(schematic_path)
    blocks = H.sheet_blocks(sch.text)
    blk = next((b for b in blocks if b["name"] == sheet), None)
    if blk is None:
        raise KeyError(f"No sheet {sheet!r} in {sch.path.name}; sheets: {[b['name'] for b in blocks]}")
    if new_name is not None and new_name != sheet and any(b["name"] == new_name for b in blocks):
        raise ValueError(f"{sch.path.name} already has a sheet named {new_name!r}")
    s, e = blk["span"]
    block = sch.text[s:e]
    if new_name is not None:
        for name_field in ("Sheetname", "Sheet name"):
            if _prop_spans(block, name_field):
                block = _set_field_block(block, name_field, new_name)
                break
    previous = {}
    for k, v in (fields or {}).items():
        spans = _prop_spans(block, k)
        previous[k] = S.parse(block[spans[0][0]:spans[0][1]])[2] if spans else None
        if v is None:
            for ps, pe in reversed(spans):
                block = _cut_line(block, ps, pe)
        elif spans:
            block = _set_field_block(block, k, v)
        else:
            last = list(S.top_level_blocks(block, "property"))[-1][1]
            i = block.index("\n", last) + 1
            new = (f"\t\t(property {S.q(k)} {S.q(v)}\n\t\t\t(at {S.fmt(blk['x_mm'])} {S.fmt(blk['y_mm'] + blk['h_mm'])} 0)\n"
                   f"\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t\t(justify left top)\n"
                   f"\t\t\t\t(hide yes)\n\t\t\t)\n\t\t)\n")
            block = block[:i] + new + block[i:]
    sch.text = sch.text[:s] + block + sch.text[e:]
    sch.save()
    return {"sheet": new_name or sheet, "previous_name": sheet, "previous_fields": previous}


def _define_netclass(sch: SC.Sch, name: str) -> bool:
    """Make sure the project defines the net class (a copy of Default); True when it was added."""
    pro = H.project_root(sch.path).with_suffix(".kicad_pro")
    if not pro.exists():
        return False
    raw = pro.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except ValueError:
        raise RuntimeError(f"{pro.name} is not valid JSON") from None
    ns = data.setdefault("net_settings", {})
    classes = ns.setdefault("classes", [])
    if any(c.get("name") == name for c in classes):
        return False
    default = next((c for c in classes if c.get("name") == "Default"), {})
    new = {**default, "name": name, "priority": sum(1 for c in classes if c.get("name") != "Default")}
    classes.append(new)
    check_not_open(pro)
    write_text(pro, json.dumps(data, indent=2) + ("\n" if raw.endswith("\n") else ""))
    return True


@mcp.tool()
def add_netclass_directive(schematic_path: str, net_class: str, pin: str | None = None,
                           x_mm: float | None = None, y_mm: float | None = None) -> dict:
    """Assign a net to a net class from the schematic: puts a net class directive flag (Eeschema's
    'directive label' with a Netclass field) on a pin ('R1.2') or on a wire point (x_mm, y_mm).
    Every net it touches gets that class in the netlist and on the board after
    sync_pcb_from_schematic. A class the project does not define yet is added as a copy of Default
    (set its widths with set_net_class)."""
    if not isinstance(net_class, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.\-+]{0,63}", net_class):
        raise ValueError(f"Bad net class name {net_class!r}: letters, digits, _ . - + (max 64)")
    sch = _sch(schematic_path)
    if pin is not None:
        _text(pin, "pin", 100)
        if "." not in pin:
            raise ValueError(f"pin must be 'REF.NUMBER' like 'R1.2', got {pin!r}")
        if x_mm is not None or y_mm is not None:
            raise ValueError("Give pin or x_mm/y_mm, not both")
        p = SC._pin_xy(sch, pin)
        x, y = p["x_mm"], p["y_mm"]
        out = tuple(round(v) for v in p.get("outward", (0, -1)))
    else:
        if x_mm is None or y_mm is None:
            raise ValueError("Give pin, or both x_mm and y_mm")
        x, y = SC._spots(sch, [(_num(x_mm, "x_mm"), _num(y_mm, "y_mm"))])[0]
        out = (0, -1)
    ang = SC._DIR_ANGLE.get(out, 90)
    ox, oy = {0: (2.54, -0.7), 90: (0.7, -3.3), 180: (-2.54, -0.7), 270: (0.7, 3.3)}[ang]
    block = (f'(netclass_flag ""\n\t\t(length 2.54)\n\t\t(shape round)\n\t\t(at {S.fmt(x)} {S.fmt(y)} {ang})\n'
             f'\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n\t\t\t(justify left bottom)\n\t\t)\n'
             f'\t\t(uuid {S.q(_uuid())})\n'
             f'\t\t(property "Netclass" {S.q(net_class)}\n\t\t\t(at {S.fmt(x + ox)} {S.fmt(y + oy)} 0)\n'
             f'\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t\t(italic yes)\n\t\t\t\t)\n'
             f'\t\t\t\t(justify left)\n\t\t\t)\n\t\t)\n\t)')
    defined = _define_netclass(sch, net_class)
    sch.insert(block)
    sch.save()
    return {"net_class": net_class, "at": [x, y], "pin": pin, "class_added_to_project": defined}


@mcp.tool()
def backannotate_from_pcb(schematic_path: str, board_path: str, values: bool = True) -> dict:
    """Copy footprint changes made on the board back to the schematic (KiCad's 'Update Schematic
    from PCB'): each symbol whose reference is on the board gets the board footprint's library id
    in its Footprint field, and (values=True) its Value. Covers every sheet of the project.
    Running it again right after reports no changes."""
    from ..app import load
    if not isinstance(values, bool):
        raise TypeError("values must be true or false")
    _text(board_path, "board_path", 1000)
    if not Path(board_path).is_file():
        raise FileNotFoundError(f"No board at {board_path}")
    sch = _sch(schematic_path)
    b = load(board_path)
    board = {}
    for fp in b.GetFootprints():
        ref = fp.GetReference()
        if ref and not ref.startswith("#") and "*" not in ref:
            board[ref] = {"Footprint": fp.GetFPIDAsString(), "Value": fp.GetValue()}
    changes, pending = [], []
    for f in _project_files(sch):
        s = sch if f == sch.path.resolve() else SC.Sch(str(f))
        text = s.text
        edits = []
        for bs, be, t in s.placed():
            ref = SC._prop(t, "Reference")
            if ref not in board or _is_power(s, t):
                continue
            blk = text[bs:be]
            for field in ("Footprint", "Value") if values else ("Footprint",):
                want, have = board[ref][field], SC._prop(t, field)
                if have is None or not want or want == have:
                    continue
                blk = _set_field_block(blk, field, want)
                if not any(c["ref"] == ref and c["field"] == field for c in changes):
                    changes.append({"ref": ref, "field": field, "old": have, "new": want, "sheet": f.name})
            if blk != text[bs:be]:
                edits.append((bs, be, blk))
        if edits:
            for bs, be, blk in sorted(edits, reverse=True):
                text = text[:bs] + blk + text[be:]
            pending.append((s, text))
    for s, text in pending:
        check_not_open(s.path)
    for s, text in pending:
        s.text = text
        s.save()
    missing = sorted({SC._prop(t, "Reference") for _, _, t in sch.placed() if not _is_power(sch, t)} - set(board))
    return {"changes": changes, "not_on_board": missing}


def _pick_unit(sch: SC.Sch, ref: str, unit):
    units = sch.find_units(_ref(ref))
    if unit is None:
        return min(units, key=lambda u: SC._sym_summary(u[2])["unit"])
    if isinstance(unit, bool) or not isinstance(unit, int):
        raise TypeError("unit must be an integer")
    for u in units:
        if SC._sym_summary(u[2])["unit"] == unit:
            return u
    raise KeyError(f"{ref} unit {unit} is not placed")


def _set_prop_at(block: str, field: str, x: float, y: float, angle: float, drop_justify: bool = False) -> str:
    spans = _prop_spans(block, field)
    if not spans:
        raise KeyError(f"No field {field!r}")
    ps, pe = spans[0]
    p = block[ps:pe]
    if re.search(r"\(at\s", p):
        p = re.sub(r"\(at\s+[-\d.e]+\s+[-\d.e]+(?:\s+[-\d.e]+)?\s*\)",
                   f"(at {S.fmt(x)} {S.fmt(y)} {S.fmt(angle)})", p, count=1)
    else:
        i = p.index("\n") if "\n" in p else len(p) - 1
        p = p[:i] + f"\n\t\t\t(at {S.fmt(x)} {S.fmt(y)} {S.fmt(angle)})" + p[i:]
    if drop_justify:
        p = re.sub(r"\s*\(justify[^()]*\)", "", p)
    return block[:ps] + p + block[pe:]


def _drop_autoplaced(block: str) -> str:
    for s, e in reversed(list(S.top_level_blocks(block, "fields_autoplaced"))):
        block = _cut_line(block, s, e)
    return block


@mcp.tool()
def set_field_position(schematic_path: str, ref: str, field: str, x_mm: float, y_mm: float,
                       rotation_deg: float | None = None, unit: int | None = None) -> dict:
    """Move one field's text (Reference, Value or any field) of a placed symbol to (x_mm, y_mm),
    absolute sheet millimetres; rotation_deg 0 or 90 turns the text. For a multi-unit part the
    lowest placed unit, or the one given by unit. Nothing else moves."""
    _text(field, "field", 100)
    x, y = _num(x_mm, "x_mm"), _num(y_mm, "y_mm")
    if rotation_deg is not None and _num(rotation_deg, "rotation_deg", -360, 360) % 90:
        raise ValueError("rotation_deg must be a multiple of 90")
    sch = _sch(schematic_path)
    s, e, t = _pick_unit(sch, ref, unit)
    cur = _fields(t).get(field)
    if cur is None:
        raise KeyError(f"{ref} has no field {field!r}; fields: {sorted(_fields(t))}")
    ang = cur["rotation_deg"] if rotation_deg is None else float(rotation_deg) % 180
    block = _drop_autoplaced(_set_prop_at(sch.text[s:e], field, x, y, ang))
    sch.text = sch.text[:s] + block + sch.text[e:]
    sch.save()
    return {"ref": ref, "field": field, "x_mm": round(x, 4), "y_mm": round(y, 4), "rotation_deg": ang}


@mcp.tool()
def autoplace_fields(schematic_path: str, refs: str | list[str] | None = None) -> dict:
    """Put each symbol's Reference and Value beside its body where no pin or wire lane goes, like
    Eeschema's autoplace (above / below a part with side pins, right or left of one with top /
    bottom pins), horizontal and readable. All non-power symbols, or just refs."""
    sch = _sch(schematic_path)
    want = None if refs is None else set(_refs(refs))
    if want:
        for r in want:
            sch.find_units(r)
    text, n = sch.text, 0
    edits = []
    for s, e, t in sch.placed():
        info = SC._sym_summary(t)
        if (want is not None and info["ref"] not in want) or _is_power(sch, t):
            continue
        try:
            lib = sch.lib_symbol_tree(SC._lib_key(t))
        except KeyError:
            continue
        spots = SC._field_spots(lib, info["unit"], info["x_mm"], info["y_mm"], info["rotation_deg"],
                                info["mirror"], info["ref"] or "", info["value"] or "")
        ang = 90 if round(info["rotation_deg"]) % 180 == 90 else 0
        block = text[s:e]
        for field, (px, py) in spots.items():
            if _prop_spans(block, field):
                block = _set_prop_at(block, field, px, py, ang, drop_justify=True)
        if block != text[s:e]:
            edits.append((s, e, block))
            n += 1
    for s, e, block in sorted(edits, reverse=True):
        text = text[:s] + block + text[e:]
    if edits:
        sch.text = text
        sch.save()
    return {"symbols_placed": n, **_not_read(sch, want)}
