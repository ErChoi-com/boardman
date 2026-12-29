"""Longer copies of a symbol: the same part with more room between some of its pins, for a chip whose pins carry more
than the usual 2.54 mm between them has room for.

A copy keeps every pin's number, name and type, the footprint and the origin; only distances grow. The copies of a design
live in a library of its own (stretched.kicad_sym, in its symbol library table), so KiCad finds them there and neither its
library check nor its update from library puts the short symbol back. Each remembers what it was made from.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import schematic as SC
from ..kicad import sexpr as S
from ..kicad.files import read_text, write_text
from .sheets import MADE_FROM

LIBRARY = "stretched"
_XY = re.compile(r"\((start|end|mid|center|xy|at) (-?[\d.]+) (-?[\d.]+)")
_HEAD = '(kicad_symbol_lib\n\t(version 20241209)\n\t(generator "kicad_mcp")\n\t(generator_version "10.0")\n'


def origin(sch: SC.Sch, lib_id: str) -> str:
    """The library id a symbol was stretched from, or its own."""
    if not lib_id.startswith(f"{LIBRARY}:"):
        return lib_id
    return SC._prop(sch.lib_symbol_tree(lib_id), MADE_FROM) or lib_id


def stretched(block: str, cuts, name: str, made_from: str) -> str:
    """The text of a symbol with room put in: cuts [(axis, at, mm)] move all that lies past `at` on the 'x' or 'y' axis of
    the symbol's own drawing away by mm. It is called `name` and notes the symbol it was made from."""
    def shift(v: float, axis: str) -> float:
        return v + sum(d for a, c, d in cuts if a == axis and v > c)

    def move(m) -> str:
        return f"({m[1]} {S.fmt(shift(float(m[2]), 'x'))} {S.fmt(shift(float(m[3]), 'y'))}"
    old = S.parse(block)[1]
    out = _XY.sub(move, block)
    bare, new = old.split(":", 1)[-1], name.split(":", 1)[-1]
    out = out.replace(f"(symbol {S.q(old)}", f"(symbol {S.q(name)}", 1).replace(f'(symbol "{bare}_', f'(symbol "{new}_')
    at = next(iter(S.top_level_blocks(out, "symbol")))[0]
    note = (f"(property {S.q(MADE_FROM)} {S.q(made_from)}\n\t\t\t(at 0 0 0)\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t"
            f"(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t\t(hide yes)\n\t\t\t)\n\t\t)\n\t\t")
    return out[:at] + note + out[at:]


def name_of(made_from: str, ref: str) -> str:
    """The library id of one part's longer copy."""
    return f"{LIBRARY}:{made_from.split(':', 1)[-1]}_{ref}"


def keep(folder: Path, sheets) -> list[str]:
    """Write the longer symbols that these sheets use into the design's own library and list it in the design's symbol
    table. Returns their names; with none, the library goes if it is there."""
    found: dict = {}
    for f in sheets:
        text = read_text(f)
        at = text.find("(lib_symbols")
        if at < 0:
            continue
        used = set(re.findall(r'\(lib_id "(' + LIBRARY + r':[^"]+)"\)', text))
        for s, e in S.top_level_blocks(text, "symbol", at):
            name = S.parse(text[s:e])[1]
            if name in used:
                found[name.split(":", 1)[1]] = text[s:e].replace(f"(symbol {S.q(name)}", f"(symbol {S.q(name.split(':', 1)[1])}", 1)
    from .sch_project_more import _add_entry, _entry_span, _table_text, _uri_for
    lib = Path(folder) / f"{LIBRARY}.kicad_sym"
    if not found:
        return []
    write_text(lib, _HEAD + "".join(f"\t{b}\n" for _, b in sorted(found.items())) + ")\n")
    SC._lib_text.cache_clear()
    if not _entry_span(_table_text(Path(folder), "sym"), LIBRARY):
        _add_entry(Path(folder), "sym", LIBRARY, _uri_for(Path(folder).resolve(), lib), "This design's chips with more room between their pins")
    return sorted(found)
