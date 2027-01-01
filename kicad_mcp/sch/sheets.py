"""Which sheets a schematic project has: its root, the tree of sheet files below it, and the references on them.
Reading only; hierarchy.py makes and changes sheets."""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..kicad import sexpr as S
from ..kicad.files import read_text
from ..kicad.paths import project_root

MADE_FROM = "Stretched from"     # the property in which a longer copy of a symbol (symbol_stretch) names what it is a copy of


def _file_uuid(path: Path) -> str:
    text = read_text(path)
    for s, e in S.top_level_blocks(text, "uuid"):
        return str(S.parse(text[s:e])[1])
    raise ValueError(f"{path.name} has no top-level uuid")


def sheet_blocks(text: str) -> list[dict]:
    """Top-level (sheet ...) blocks of a schematic file: name, file, uuid, at, size, pins, span."""
    out = []
    for s, e in S.top_level_blocks(text, "sheet"):
        t = S.parse(text[s:e])
        props = {p[1]: p[2] for p in S.find(t, "property")}
        at, size = S.first(t, "at"), S.first(t, "size")
        pins = []
        for p in S.find(t, "pin"):
            pa = S.first(p, "at")
            pins.append({"name": p[1], "shape": str(p[2]), "x_mm": float(pa[1]), "y_mm": float(pa[2]),
                         "angle": float(pa[3]) if len(pa) > 3 else 0.0})
        out.append({"name": props.get("Sheetname") or props.get("Sheet name"),
                    "file": props.get("Sheetfile") or props.get("Sheet file"),
                    "uuid": S.first(t, "uuid")[1], "x_mm": float(at[1]), "y_mm": float(at[2]),
                    "w_mm": float(size[1]), "h_mm": float(size[2]), "pins": pins, "span": (s, e)})
    return out


def tree(root: Path | None = None, start=None) -> list[dict]:
    """Walk the hierarchy from the root: [{file, path (instance path), name, depth}]. A sheet file used
    twice appears twice with different paths."""
    root = Path(root or project_root(start)).resolve()
    out = []

    def walk(f: Path, path: str, name: str, depth: int, seen: tuple):
        out.append({"file": f, "path": path, "name": name, "depth": depth})
        if not f.exists() or depth > 20:
            return
        for b in sheet_blocks(read_text(f)):
            child = (f.parent / b["file"]).resolve()
            if child in seen:
                continue
            walk(child, f"{path}/{b['uuid']}", b["name"], depth + 1, seen + (child,))

    walk(root, "/" + _file_uuid(root), "Root", 0, (root,))
    return out


def bus_aliases(start) -> dict[str, list[str]]:
    """{name: the members it stands for} of the project: in its .kicad_pro since KiCad 10, before that on its sheets."""
    root, out = project_root(start), {}
    for f in {n["file"] for n in tree(root)} | {Path(start).resolve()}:
        if f.exists():
            text = read_text(f)
            for s, e in S.top_level_blocks(text, "bus_alias"):
                t = S.parse(text[s:e])
                out[t[1]] = [str(m) for m in S.first(t, "members")[1:]]
    try:
        named = json.loads(root.with_suffix(".kicad_pro").read_text(encoding="utf-8"))["schematic"]["bus_aliases"]
        out |= {k: [str(m) for m in v] for k, v in named.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return out


def instance_paths(sch_file) -> tuple[str, list[str]]:
    """(project name, instance paths) for symbols placed in sch_file."""
    f = Path(sch_file).resolve()
    root = project_root(f)
    paths = [n["path"] for n in tree(root) if n["file"] == f]
    if not paths:  # stand-alone file or not linked yet
        paths = ["/" + _file_uuid(f)]
    return root.stem, paths


def used_refs(start, text: str | None = None) -> set[str]:
    """Every reference used anywhere in the project (all sheets, all instances). text: what the sheet `start` holds now,
    where it isn't on disk yet."""
    refs = set()
    files = {n["file"] for n in tree(start=start)} | {Path(start).resolve()}
    for f in files:
        if text is not None and f == Path(start).resolve():
            refs.update(re.findall(r'\(reference "([^"]+)"\)', text))
        elif f.exists():
            refs.update(re.findall(r'\(reference "([^"]+)"\)', read_text(f)))
    return refs


def symbol_places(start) -> dict[str, list]:
    """{reference: [sheet instance path, x, y]} (mm) of every part drawn in the project, on whichever sheet: the first
    unit of a part drawn in several, power symbols left out."""
    out, blocks = {}, {}
    for n in tree(start=start):
        f = n["file"]
        if f not in blocks:
            text = read_text(f) if f.exists() else ""
            blocks[f] = [text[s:e] for s, e in S.top_level_blocks(text, "symbol")]
        for block in blocks[f]:
            refs = dict(re.findall(r'\(path "([^"]+)"\s*\(reference "([^"]+)"\)', block))
            at = re.search(r"\(at ([-\d.]+) ([-\d.]+)", block)
            ref = refs.get(n["path"])
            if at and ref and not ref.startswith("#"):
                out.setdefault(ref, [n["path"], float(at[1]), float(at[2])])
    return out
