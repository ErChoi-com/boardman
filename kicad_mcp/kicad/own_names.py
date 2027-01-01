"""The names a sheet's parts have in this design.

A part's text has its Reference and its unit written on it, and beside them, under (instances), the ones it has in every design and
at every place the sheet is drawn at. KiCad goes by the second. The first is only what the last save left: on a sheet taken over from
another project, or one numbered anew from the root, it can be another part's name. files.read_text gives such a sheet with the names
of its own design written on the parts, as KiCad would save it, so that what the tools call R4 is what KiCad calls R4."""
from __future__ import annotations

import re
from pathlib import Path

from . import older
from . import sexpr as S

_TEXT = r'"(?:[^"\\]|\\.)*"'
_SAID = re.compile(rf'\(property\s+"Reference"\s+({_TEXT})|\(reference\s+({_TEXT})\s*\)|\(unit\s+(\d+)\)')
_MEMORY: dict = {}


def _all_agree(text: str) -> bool:
    """Whether every part's own name and unit are those of all its instances (a quick look, without reading the file's tree)."""
    name = unit = None
    there = False           # the last thing read was an instance's reference: a unit after it is that instance's
    for m in _SAID.finditer(text):
        if m[1] is not None:
            name, there = m[1], False
        elif m[2] is not None:
            if m[2] != name:
                return False
            there = True
        elif there:
            if m[3] != unit:
                return False
            there = False
        else:
            unit = m[3]
    return True


def _with_own(text: str, paths: set[str]) -> str:
    out, pos = [], 0
    for s, e in S.top_level_blocks(text, "symbol"):
        block = text[s:e]
        if _all_agree(block):
            continue
        tree = S.parse(block)
        here = [p for i in S.find(tree, "instances") for p in S.walk(i, "path") if str(p[1]) in paths and S.first(p, "reference")]
        said = next((str(p[2]) for p in S.find(tree, "property") if p[1] == "Reference"), None)
        unit = S.first(tree, "unit")
        if not here or said is None or any(str(S.first(p, "reference")[1]) == said and (S.first(p, "unit") or unit) == unit for p in here):
            continue        # with several places, the one that is written will do
        ref, own = str(S.first(here[0], "reference")[1]), S.first(here[0], "unit")
        block = older.with_field(block, "Reference", ref)
        if own and unit:
            block = re.sub(r"\(unit \d+\)", f"(unit {own[1]})", block, count=1)
        out += [text[pos:s], block]
        pos = e
    return "".join(out) + text[pos:]


def own_names(path: Path, text: str) -> str:
    """The sheet's text with each part under the reference and the unit it has in the design that the file belongs to."""
    if "(instances" not in text or _all_agree(text):
        return text
    path = Path(path).resolve()
    key = (path, hash(text), older.stamp(older.project_root(path)))
    if key not in _MEMORY:
        root, places, texts = older.project(path)
        top = older.uuid_of(texts[root])
        if len(_MEMORY) > 50:
            _MEMORY.clear()
        _MEMORY[key] = _with_own(text, {f"/{top}{at}" for at in places.get(path, [""])})
    return _MEMORY[key]


def called_otherwise(path: Path, text: str, design: Path) -> bool:
    """Whether the design with this root sheet has another name for a part of the sheet than the text says: a sheet in a folder that
    several projects draw from belongs to none of them, and is read as its last save left it."""
    root, places, texts = older.project(Path(design).resolve())
    top = older.uuid_of(texts[root])
    return _with_own(text, {f"/{top}{at}" for at in places.get(Path(path).resolve(), [])}) != text
