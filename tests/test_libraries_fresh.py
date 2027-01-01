"""A library changed by another program, KiCad's own editors for one, is read as it is now.

Why: what has been read of a library is kept, and a design would otherwise get the part as it was when the server started.
"""
from __future__ import annotations

import os
from pathlib import Path

from kicad_mcp import app
from kicad_mcp.app import load_footprint
from kicad_mcp.lib import custom_parts as CP
from kicad_mcp.sch import schematic as SC


def _edit(file: Path, old: str, new: str) -> None:
    """A file put in the old one's place with the old one's time, as two quick edits have on Windows, where the clock stands still
    for 15 ms at a time."""
    was = file.stat()
    text = file.read_text(encoding="utf-8")
    assert old in text
    (other := file.with_suffix(".new")).write_text(text.replace(old, new), encoding="utf-8")
    os.utime(other, ns=(was.st_atime_ns, was.st_mtime_ns))
    os.replace(other, file)


def test_a_symbol_and_a_footprint_changed_outside_come_as_they_are_now(project):
    here = Path(project["project"]).parent
    made = CP.create_symbol(str(here), "CHIP", [{"number": "1", "name": "AAA"}, {"number": "2", "name": "BBB"}])
    assert "AAA" in SC._resolve_symbol(made["lib_id"], here)
    _edit(Path(made["file"]), '"AAA"', '"CCC"')
    assert "CCC" in SC._resolve_symbol(made["lib_id"], here)

    (lib := here / "Own.pretty").mkdir()
    pad = '(footprint "P" (version 20241229) (generator "x") (layer "F.Cu") (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")))\n'
    (lib / "P.kicad_mod").write_text(pad, encoding="utf-8")
    (here / "fp-lib-table").write_text('(fp_lib_table\n  (version 7)\n  (lib (name "Own")(type "KiCad")(uri "${KIPRJMOD}/Own.pretty")'
                                       '(options "")(descr ""))\n)\n', encoding="utf-8")
    first, second = load_footprint("Own:P", here), load_footprint("Own:P", here)
    assert first.Pads()[0].m_Uuid.AsString() != second.Pads()[0].m_Uuid.AsString(), "two parts on a board are two"
    _edit(lib / "P.kicad_mod", "(size 1 1)", "(size 2 1)")
    assert app.mm(load_footprint("Own:P", here).Pads()[0].GetSize().x) == 2 and app.mm(first.Pads()[0].GetSize().x) == 1
