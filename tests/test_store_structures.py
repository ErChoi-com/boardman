"""Every small store boardman keeps answers as the plain Python structure it stands for: a library
table, a part's fields and the net colours as a dict, the router's shape index as a set, whatever the
order of the edits, and again after the file is read back.

The other tests set one key and undo it. These run random histories of set, overwrite, read, delete and
reopen over several keys at once, where an edit can land on the wrong part, a second set can add a
duplicate, or a value can be lost on reload.

Filled from tests/TEMPLATE_test.py with DiscordBot's structure templates (quality/structures.py).
"""
from __future__ import annotations

import contextlib
import itertools
import shutil
from pathlib import Path

from quality import structures as ST

from kicad_mcp import app
from kicad_mcp.pcb import pcb_more as PM
from kicad_mcp.sch import sch_project_more as SPM
from kicad_mcp.kicad import sexpr as S
from kicad_mcp.sch import schematic as SC
from kicad_mcp._copper.pcb.guided.geom import Shape, ShapeIndex

R0805 = "Resistor_SMD:R_0805_2012Metric"
# one name inside another, a space, and a letter-case twin: each is its own field
FIELDS = ["MPN", "MPN2", "mpn", "Note x"]
VALUES = ["", "C1234", 'a "quoted" one', "back\\slash", "\\1 \\g<0>", ") (property", "ünï Ω"]


def _copies(src: Path, into: Path):
    """make(): a fresh copy of the project folder `src` for each case. `into` may be inside `src`
    (the project fixture is the scratch folder itself), so it is left out of the copy."""
    n = itertools.count()
    return lambda: Path(shutil.copytree(src, into / f"case{next(n)}", ignore=shutil.ignore_patterns(into.name)))


def _pairs(rows) -> list[tuple]:
    """The rows as given: a key listed twice is a fault that dict() would hide."""
    rows = list(rows)
    keys = [k for k, _ in rows]
    assert len(keys) == len(set(keys)), f"a key is listed twice: {rows}"
    return rows


def _key(rng):
    return rng.choice(["R1", "R2"]), rng.choice(FIELDS)


def _value(rng):
    return rng.choice(VALUES)


def _delete(remove):
    """`remove` refuses a key that is not there with KeyError; to a map that is no change."""
    def delete(real, key):
        with contextlib.suppress(KeyError):
            remove(real, key)
    return delete


# ------------------------------------------------------------------------------- library tables
def _library_table(project, work, kind):
    """Fails if a name is registered twice, a URI change edits the entry of a library whose name
    contains this one, or a removal takes a neighbouring entry with it."""
    names = ["lib", "lib2", "my-lib", "Lib"]

    def path(pd, value):
        p = pd / "parts" / f"{value}{'.kicad_sym' if kind == 'sym' else '.pretty'}"
        p.parent.mkdir(exist_ok=True)
        if kind == "sym":
            p.write_text("(kicad_symbol_lib\n\t(version 20241209)\n)\n", encoding="utf-8")
        else:
            p.mkdir(exist_ok=True)
        return p

    def rows(pd):
        return [r for r in SPM.list_library_table(kind, str(pd / "t.kicad_pro")) if r["scope"] == "project"]

    def put(pd, name, value):
        p, pro = path(pd, value), str(pd / "t.kicad_pro")
        if any(r["name"] == name for r in rows(pd)):
            SPM.set_library_table_uri(pro, kind, name, "${KIPRJMOD}/parts/" + p.name)
        else:
            SPM.register_library(pro, kind, name, str(p))

    def items(pd):
        return _pairs((r["name"], Path(r["path"]).stem) for r in rows(pd))

    ST.behaves_like(_copies(Path(project["project"]).parent, work / "cases"), ST.a_map(
        lambda rng: rng.choice(names),
        lambda rng: rng.choice(["a", "b", "a b", "x(1)"]), put=put, get=lambda pd, n: dict(items(pd))[n],
        delete=_delete(lambda pd, n: SPM.remove_library_table_entry(str(pd / "t.kicad_pro"), kind, n)),
        items=items), seeds=range(25))


def test_the_symbol_library_table_is_a_map(project, work):
    _library_table(project, work, "sym")


def test_the_footprint_library_table_is_a_map(project, work):
    _library_table(project, work, "fp")


# ------------------------------------------------------------------------------- fields on parts
def test_schematic_fields_are_a_map(project, work):
    """Fails if a field is set or removed on the wrong symbol, matched by part of its name, added a
    second time instead of overwritten, or written with its quotes or backslashes changed."""
    for i, ref in enumerate(("R1", "R2")):
        SC.add_symbol(project["schematic"], "Device:R", 76.2 + 25.4 * i, 76.2, ref=ref, value="1k")

    def items(pd):
        out = []
        for ref in ("R1", "R2"):
            got = SPM.get_schematic_symbol(str(pd / "t.kicad_sch"), ref)["fields"]
            out += [((ref, f), v["value"]) for f, v in got.items() if f in FIELDS]
        return _pairs(out)

    ST.behaves_like(_copies(Path(project["project"]).parent, work / "cases"), ST.a_map(
        _key, _value,
        put=lambda pd, k, v: SC.set_symbol_field(str(pd / "t.kicad_sch"), k[0], k[1], v),
        get=lambda pd, k: dict(items(pd))[k],
        delete=_delete(lambda pd, k: SPM.remove_symbol_field(str(pd / "t.kicad_sch"), *k)),
        items=items), seeds=range(25))


def test_board_fields_are_a_map_that_survives_a_reload(board, project, work):
    """Fails if a field lands on the wrong footprint, is added twice, or is right in the cached board
    but wrong or missing in the file (the reopen step drops the cache and loads the file)."""
    from kicad_mcp.pcb.board import place_footprint
    for i, ref in enumerate(("R1", "R2")):
        place_footprint(board, R0805, ref, "1k", 110 + 10 * i, 110)

    def items(pd):
        return _pairs(((ref, f["name"]), f["value"]) for ref in ("R1", "R2")
                      for f in PM.footprint_properties(str(pd / "t.kicad_pcb"), ref)["fields"] if f["name"] in FIELDS)

    def reopen(pd):
        app.forget()
        return pd

    ST.behaves_like(_copies(Path(project["project"]).parent, work / "cases"), ST.a_map(
        _key, _value,
        put=lambda pd, k, v: PM.set_footprint_field(str(pd / "t.kicad_pcb"), k[0], k[1], v),
        get=lambda pd, k: dict(items(pd))[k],
        delete=_delete(lambda pd, k: PM.set_footprint_field(str(pd / "t.kicad_pcb"), k[0], k[1], remove=True)),
        items=items), reopen=reopen, seeds=range(12))


def test_library_symbol_fields_are_a_map(project, work):
    """Fails if a field of one library symbol is set on the other (their names share a beginning),
    added twice, or written with its quotes or backslashes changed."""
    from kicad_mcp.lib import custom_parts as CP
    for name in ("PART", "PART2"):
        CP.create_symbol(project["project"], name, [{"number": "1", "name": "A"}], library="mine")

    def items(pd):
        text = (pd / "mine.kicad_sym").read_text(encoding="utf-8")
        return _pairs(((sym[1], p[1]), p[2]) for sym in S.find(S.parse(text), "symbol")
                      for p in S.find(sym, "property") if p[1] in FIELDS)

    def edit(pd, key, value):
        SPM.set_library_symbol_field(str(pd / "t.kicad_pro"), "mine", key[0], key[1], value)

    ST.behaves_like(_copies(Path(project["project"]).parent, work / "cases"), ST.a_map(
        lambda rng: (rng.choice(["PART", "PART2"]), rng.choice(FIELDS)), _value,
        put=edit, get=lambda pd, k: dict(items(pd))[k], delete=_delete(lambda pd, k: edit(pd, k, None)),
        items=items), seeds=range(25))


# ------------------------------------------------------------------------------- net colours
def test_net_colours_are_a_map_that_board_saves_keep(board, project, work):
    """Fails if setting one net's colour drops another's, or if saving the board (which rewrites the
    project file beside it) loses the colours."""
    from kicad_mcp.pcb.board import add_text, place_footprint
    from kicad_mcp.app import load, save
    import pcbnew
    place_footprint(board, R0805, "R1", "1k", 110, 110)
    b = load(board)
    for name in ("GND", "/A", "/A1"):
        b.Add(pcbnew.NETINFO_ITEM(b, name))
    pads = list(b.FindFootprintByReference("R1").Pads())
    for pad, name in zip(pads, ("GND", "/A")):
        pad.SetNet(b.FindNet(name))
    save(b, board)

    def reopen(pd):
        add_text(str(pd / "t.kicad_pcb"), "x", 120, 120)       # an unrelated edit that saves the board
        app.forget()
        return pd

    ST.behaves_like(_copies(Path(project["project"]).parent, work / "cases"), ST.a_map(
        lambda rng: rng.choice(["GND", "/A"]),
        lambda rng: f"rgb({rng.randint(0, 255)}, {rng.randint(0, 255)}, 7)",
        put=lambda pd, n, c: PM.set_net_color(str(pd / "t.kicad_pcb"), n, c),
        get=lambda pd, n: PM.get_net_colors(str(pd / "t.kicad_pcb"))[n],
        delete=lambda pd, n: PM.set_net_color(str(pd / "t.kicad_pcb"), n, clear=True),
        items=lambda pd: PM.get_net_colors(str(pd / "t.kicad_pcb")).items()), reopen=reopen, seeds=range(12))


# ------------------------------------------------------------------------------- the router's index
def test_the_shape_index_is_a_set():
    """Fails if a removed shape still blocks the router in one of the cells or layers it spans, or a
    shape is missed where it only touches a cell (negative coordinates and cell edges included)."""
    boxes = [(0, 0, 0.4, 0.4), (0.9, 0.9, 1.1, 1.1), (-1.0, -1.0, 2.0, 0.0), (-0.1, -3.5, 0.1, 3.5), (5, 5, 5, 5)]
    everywhere = (-10, -10, 10, 10)

    class Index:
        def __init__(self):
            self.ix, self.shapes = ShapeIndex(cell=1.0), {}

        def add(self, key):
            if key not in self.shapes:              # the router adds each shape object once
                box, layers = boxes[key[0]], key[1]
                g = [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])]
                self.shapes[key] = s = Shape("poly", g, "cu", 1, 0.2, layers, tag=key)
                self.ix.add(s)

        def remove(self, key):
            if key in self.shapes:
                self.ix.remove(self.shapes.pop(key))

        def contains(self, key):
            """Found on every layer it is on, looking only at its own box."""
            found = [any(s.tag == key for s in self.ix.near(lay, boxes[key[0]], 0.0)) for lay in key[1]]
            assert len(set(found)) == 1, f"{key} is on some of its layers only: {found}"
            return found[0]

        def members(self):
            out = []
            for lay in (0, 1):
                hits = [s.tag for s in self.ix.near(lay, everywhere, 0.0)]
                assert len(hits) == len(set(hits)), f"listed twice on layer {lay}: {hits}"
                assert all(lay in k[1] for k in hits), f"on the wrong layer {lay}: {hits}"
                out += hits
            return set(out)                 # a shape on both layers is rightly found once on each

    ST.behaves_like(Index, ST.a_set(lambda rng: (rng.randrange(len(boxes)), rng.choice([(0,), (1,), (0, 1)])),
                                    add=Index.add, remove=Index.remove, contains=Index.contains,
                                    members=Index.members))
