"""Library tables, library symbols / footprints, schematic queries and edits, and project settings
added to close the gap with mixelpixx/KiCAD-MCP-Server and copper-kicad-mcp each do exactly what
they say, can be undone, and leave files that KiCad (kicad-cli, pcbnew) still reads.

These tools splice S-expression text and JSON. The risks: an edit that lands in the wrong symbol
(a sub-unit named like its parent, a derived symbol), a rename that misses the embedded copies in
schematics, a lib-table edit that breaks the table's syntax, a project-file edit that KiCad
silently resets, and an ERC exclusion key KiCad does not recognise (it then shows up as a stale
extra marker instead of hiding the violation). kicad-cli is the reference for every file.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pcbnew
import pytest
from quality import properties as P

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp.sch import hierarchy as H
from kicad_mcp.sch import sch_project_more as M
from kicad_mcp.sch import schematic as SC
from kicad_mcp.kicad import sexpr as S
from kicad_mcp.app import FOOTPRINT_DIR, KICAD_CLI, SYMBOL_DIR

ALLOWED = (ValueError, KeyError, FileNotFoundError, FileExistsError, TypeError, RuntimeError)
STOCK_SYMBOLS = ["Device:R", "Device:C", "Device:LED", "Device:Q_Photo_NPN_CE", "Device:Filter_EMI_C",
                 "Amplifier_Operational:LM358", "power:GND", "Connector:Conn_01x04_Pin",
                 "Device:Microphone_Ultrasound", "Regulator_Linear:AMS1117-3.3"]
STOCK_FPS = ["Resistor_SMD:R_0603_1608Metric", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
             "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Capacitor_THT:C_Disc_D3.0mm_W1.6mm_P2.50mm"]


def _cli(*args):
    r = subprocess.run([str(KICAD_CLI), *args], capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0, f"kicad-cli {args[:3]} failed: {r.stdout}{r.stderr}"
    return r.stdout + r.stderr


def _netlist(sch: str) -> dict:
    """kicad-cli reads the project: {net name: sorted pins}; fails on a file it cannot parse."""
    out = Path(sch).with_suffix(".check.net")
    _cli("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), sch)
    tree = S.parse(out.read_text(encoding="utf-8"))
    nets = {}
    for n in S.walk(S.first(tree, "nets"), "net"):
        nets[S.first(n, "name")[1]] = sorted(f"{S.first(nd, 'ref')[1]}.{S.first(nd, 'pin')[1]}"
                                             for nd in S.find(n, "node"))
    return nets


def _name(rng, n=6):
    return "".join(rng.choice("abcdefghijKLMNOP0123456789_-") for _ in range(n)).lstrip("-") or "x"


# ============================================================================ library tables
def test_register_then_remove_restores_the_table(project):
    """register_library then remove_library_table_entry leaves the project table as it was."""
    pd = Path(project["project"]).parent
    M.create_library(project["project"], "sym", "base_sym")
    M.create_library(project["project"], "fp", "base_fp")

    def gen(rng):
        kind = rng.choice(["sym", "fp"])
        name = "L" + _name(rng)
        target = pd / (f"{name}.kicad_sym" if kind == "sym" else f"{name}.pretty")
        if kind == "sym":
            target.write_text('(kicad_symbol_lib\n\t(version 20241209)\n)\n', encoding="utf-8")
        else:
            target.mkdir(exist_ok=True)
        return pd, {"kind": kind, "name": name, "path": str(target), "description": rng.choice(["", 'q"uote', "x y"])}

    def snap(d):
        return {k: (d / k).read_text(encoding="utf-8") for k in ("sym-lib-table", "fp-lib-table")}

    def do(d, a):
        out = M.register_library(project["project"], **a)
        listed = {e["name"]: e for e in M.list_library_table(a["kind"], project["project"])}
        assert listed[a["name"]]["scope"] == "project" and listed[a["name"]]["exists"], listed[a["name"]]
        return a

    def undo(d, a):
        M.remove_library_table_entry(project["project"], a["kind"], a["name"])

    P.undoes(do, undo, gen, snapshot=snap, seeds=range(8))


def test_library_table_lists_global_and_project_entries(project):
    """list_library_table shows KiCad's global libraries and a project library shadowing none of them."""
    M.create_library(project["project"], "sym", "mine")
    rows = M.list_library_table("sym", project["project"])
    by = {r["name"]: r for r in rows}
    assert by["Device"]["scope"] == "global" and by["Device"]["exists"]
    assert by["mine"]["scope"] == "project" and Path(by["mine"]["path"]).exists()
    fps = {r["name"] for r in M.list_library_table("fp", project["project"])}
    assert "Resistor_SMD" in fps


def test_set_library_table_uri_round_trips(project):
    M.create_library(project["project"], "fp", "mine_fp")
    pd = Path(project["project"]).parent
    before = (pd / "fp-lib-table").read_text(encoding="utf-8")
    (pd / "other.pretty").mkdir()
    M.set_library_table_uri(project["project"], "fp", "mine_fp", "${KIPRJMOD}/other.pretty")
    row = {r["name"]: r for r in M.list_library_table("fp", project["project"])}["mine_fp"]
    assert Path(row["path"]).resolve() == (pd / "other.pretty").resolve()
    M.set_library_table_uri(project["project"], "fp", "mine_fp", "${KIPRJMOD}/mine_fp.pretty")
    assert (pd / "fp-lib-table").read_text(encoding="utf-8") == before


# ============================================================================ library symbols
def test_copied_symbol_has_the_source_pins_and_places(project):
    """copy_library_symbol makes a stand-alone copy (derived symbols flattened) whose pins match the
    source, and a schematic using it loads in kicad-cli with those pins."""
    sch = project["schematic"]

    def gen(rng):
        return {"lib_id": rng.choice(STOCK_SYMBOLS), "new_name": rng.choice([None, "X" + _name(rng)])}

    def f(case):
        out = M.copy_library_symbol(case["lib_id"], project["project"], "copies", new_name=case["new_name"],
                                    overwrite=True)
        return M.get_symbol_info(out["lib_id"], project["project"])

    def ref(case):
        return M.get_symbol_info(case["lib_id"], project["project"])

    pins = lambda info: sorted((p["number"], p["name"], p["type"], p["unit"], p["x_mm"], p["y_mm"]) for p in info["pins"])
    P.matches_reference(f, ref, gen, eq=lambda a, b: pins(a) == pins(b) and a["units"] == b["units"]
                        and a["extends"] is None, seeds=range(10))
    M.copy_library_symbol("Amplifier_Operational:LM358", project["project"], "copies", overwrite=True)
    info = M.get_symbol_info("copies:LM358", project["project"])
    assert info["units"] == 3
    M.copy_library_symbol("Device:R", project["project"], "copies", overwrite=True)
    r = SC.add_symbol(sch, "copies:R", 50.8, 50.8)
    SC.label_pin(sch, r["pins"][0]["pin"], "N1")
    nets = _netlist(sch)
    assert nets["/N1"] == [r["pins"][0]["pin"]], nets


def test_rename_symbol_there_and_back_restores_library_and_schematic(project):
    """rename_library_symbol a->b->a restores the library and the schematic text exactly, and in
    between the schematic still loads and uses the new name."""
    sch = project["schematic"]
    for lid in ("Device:R", "Device:Filter_EMI_C", "Device:LED"):
        M.copy_library_symbol(lid, project["project"], "mylib", flatten=False)
    SC.add_symbol(sch, "mylib:R", 50.8, 50.8)
    SC.add_symbol(sch, "mylib:Filter_EMI_C", 76.2, 50.8)
    lib = Path(project["project"]).parent / "mylib.kicad_sym"

    def gen(rng):
        return lib, (rng.choice(["R", "C_Feedthrough", "Filter_EMI_C", "LED"]), "N" + _name(rng))

    def snap(_):
        return lib.read_text(encoding="utf-8"), Path(sch).read_text(encoding="utf-8")

    def do(_, a):
        old, new = a
        M.rename_library_symbol(project["project"], "mylib", old, new)
        names = [s["name"] for s in M.list_library_symbols("mylib", project["project"])]
        assert new in names and old not in names, names
        _netlist(sch)
        return a

    def undo(_, a):
        M.rename_library_symbol(project["project"], "mylib", a[1], a[0])

    P.undoes(do, undo, gen, snapshot=snap, seeds=range(6))
    out = M.rename_library_symbol(project["project"], "mylib", "C_Feedthrough", "CF")
    assert M.get_symbol_info("mylib:Filter_EMI_C", project["project"])["extends"] == "CF", out


def test_library_field_set_then_remove_undoes(project):
    M.copy_library_symbol("Device:R", project["project"], "flib")
    M.copy_library_symbol("Device:Filter_EMI_C", project["project"], "flib", flatten=False)
    lib = Path(project["project"]).parent / "flib.kicad_sym"

    def gen(rng):
        return lib, (rng.choice(["R", "Filter_EMI_C"]), rng.choice(["MPN", "LCSC", "Manufacturer", "ki_keywords"]),
                     rng.choice(["RC0603FR-0710KL", "C25804", 'odd "quoted" value', "ünïcode"]))

    def do(_, a):
        sym, field, value = a
        out = M.set_library_symbol_field(project["project"], "flib", sym, field, value)
        assert M.get_symbol_info(f"flib:{sym}", project["project"])["properties"][field] == value
        return a, out["previous"]

    def undo(_, receipt):
        (sym, field, _v), previous = receipt  # put back what was there, or remove what was added
        M.set_library_symbol_field(project["project"], "flib", sym, field, previous)

    P.undoes(do, undo, gen, snapshot=lambda _: S.parse(lib.read_text(encoding="utf-8")), seeds=range(8))
    try:
        M.set_library_symbol_field(project["project"], "flib", "R", "Reference", None)
        raise AssertionError("removing Reference must be refused")
    except ValueError:
        pass


def test_delete_symbol_undoes_copy(project):
    M.copy_library_symbol("Device:R", project["project"], "dlib")
    lib = Path(project["project"]).parent / "dlib.kicad_sym"

    def gen(rng):
        return lib, (rng.choice(STOCK_SYMBOLS), "D" + _name(rng))

    def do(_, a):
        return M.copy_library_symbol(a[0], project["project"], "dlib", new_name=a[1])

    def undo(_, out):
        M.delete_library_symbol(project["project"], "dlib", out["name"])

    P.undoes(do, undo, gen, snapshot=lambda _: lib.read_text(encoding="utf-8"), seeds=range(6))
    M.copy_library_symbol("Device:Filter_EMI_C", project["project"], "dlib", flatten=False)
    try:
        M.delete_library_symbol(project["project"], "dlib", "C_Feedthrough")
        raise AssertionError("deleting a parent of a derived symbol must be refused")
    except ValueError:
        pass


def test_stock_libraries_validate_and_planted_faults_are_found(project):
    """validate_symbol_library finds no errors in KiCad's own libraries, and finds each planted fault."""
    libs = sorted(p.stem for p in SYMBOL_DIR.glob("*.kicad_sym"))

    def gen(rng):
        return rng.choice(libs)

    P.postcondition(lambda lib: M.validate_symbol_library(lib),
                    gen, lambda lib, out: out["errors"] == 0, seeds=range(6))
    pd = Path(project["project"]).parent
    M.copy_library_symbol("Device:R", project["project"], "bad")
    M.copy_library_symbol("Device:C", project["project"], "bad")
    lib = pd / "bad.kicad_sym"
    text = lib.read_text(encoding="utf-8")
    c = text[text.index('\t(symbol "C"'):S.block_end(text, text.index('(symbol "C"'))]
    text = text.rstrip()[:-1] + "\t" + c + "\n" + '\t(symbol "orphan"\n\t\t(extends "nothere")\n\t)\n)\n'
    text = text.replace('(number "2"', '(number "1"', 1)
    lib.write_text(text, encoding="utf-8")
    kinds = {i["kind"] for i in M.validate_symbol_library("bad", project["project"])["issues"]}
    assert {"duplicate_symbol", "missing_parent", "duplicate_pin"} <= kinds, kinds


def test_duplicates_are_grouped(project):
    """The same part stored under two names is reported once as a group; distinct parts are not."""
    def gen(rng):
        return rng.choice(STOCK_SYMBOLS[:6]), ["A" + _name(rng), "B" + _name(rng)]

    def f(case):
        lib_id, names = case
        lib = "dup" + _name(__import__("random").Random("+".join(names)), 4)
        for n in names:
            M.copy_library_symbol(lib_id, project["project"], lib, new_name=n)
            M.set_library_symbol_field(project["project"], lib, n, "MPN", "PART-1")
        M.copy_library_symbol("Device:Crystal", project["project"], lib)
        return names, M.find_duplicate_symbols(lib, project["project"])

    def holds(case, out):
        names, res = out
        groups = [sorted(g["symbols"]) for g in res["groups"]]
        assert sorted(names) in groups, groups
        assert not any("Crystal" in g for g in groups), groups

    P.postcondition(f, gen, holds, seeds=range(4))


# ============================================================================ footprint libraries
def test_copied_footprint_loads_with_the_same_pads(project):
    def gen(rng):
        return {"footprint": rng.choice(STOCK_FPS), "new_name": rng.choice([None, "F" + _name(rng)])}

    def pads(fp):
        return sorted((p.GetNumber(), pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y),
                       pcbnew.ToMM(p.GetSize(pcbnew.F_Cu).x)) for p in fp.Pads())

    def f(case):
        out = M.copy_library_footprint(case["footprint"], project["project"], "fcopies",
                                       new_name=case["new_name"], overwrite=True)
        assert out["name"] in M.list_library_footprints("fcopies", project["project"])
        return pads(pcbnew.FootprintLoad(str(Path(out["path"]).parent), out["name"]))

    def ref(case):
        lib, name = case["footprint"].split(":")
        return pads(pcbnew.FootprintLoad(str(FOOTPRINT_DIR / f"{lib}.pretty"), name))

    P.matches_reference(f, ref, gen, seeds=range(6))


def test_footprint_copy_then_delete_undoes(project):
    M.copy_library_footprint(STOCK_FPS[0], project["project"], "fdel")
    lib = Path(project["project"]).parent / "fdel.pretty"

    def gen(rng):
        return lib, (rng.choice(STOCK_FPS), "Z" + _name(rng))

    def do(_, a):
        return M.copy_library_footprint(a[0], project["project"], "fdel", new_name=a[1])

    def undo(_, out):
        M.delete_library_footprint(project["project"], "fdel", out["name"])

    P.undoes(do, undo, gen, snapshot=lambda d: sorted((p.name, p.read_text(encoding="utf-8")) for p in d.iterdir()),
             seeds=range(5))


def test_library_tools_never_crash_on_hostile_input(project):
    """Hostile names and paths get a clean error, never a crash, and never write outside the project."""
    bad = ["", " ", "a:b", "../x", "x\"y", "a" * 300, "\x00", "Device", "nul", "x\ny", None, 5, "."]

    def gen(rng):
        tool = rng.choice(["create", "register", "remove", "uri", "copy", "rename", "delete", "field", "fpcopy",
                           "fpdel", "info", "list"])
        return tool, rng.choice(bad), rng.choice(bad)

    def f(case):
        tool, a, b = case
        pj = project["project"]
        {"create": lambda: M.create_library(pj, "sym", a),
         "register": lambda: M.register_library(pj, "fp", a, b),
         "remove": lambda: M.remove_library_table_entry(pj, "sym", a),
         "uri": lambda: M.set_library_table_uri(pj, "sym", a, b),
         "copy": lambda: M.copy_library_symbol(a, pj, "ok", new_name=b),
         "rename": lambda: M.rename_library_symbol(pj, "Device", a, b),
         "delete": lambda: M.delete_library_symbol(pj, "Device", "R"),
         "field": lambda: M.set_library_symbol_field(pj, a, "R", b, "v"),
         "fpcopy": lambda: M.copy_library_footprint(a, pj, "ok", new_name=b),
         "fpdel": lambda: M.delete_library_footprint(pj, "Resistor_SMD", "R_0603_1608Metric"),
         "info": lambda: M.get_symbol_info(a),
         "list": lambda: M.list_library_symbols(a)}[tool]()

    P.never_crashes(f, gen, allowed=ALLOWED, seeds=range(40))
    assert (SYMBOL_DIR / "Device.kicad_sym").exists()
    assert (FOOTPRINT_DIR / "Resistor_SMD.pretty" / "R_0603_1608Metric.kicad_mod").exists()


# ============================================================================ schematic
TWO_PIN = ["Device:R", "Device:C", "Device:L", "Device:R_Small", "Device:C_Small"]


def _circuit(sch: str, rng, n: int = 4) -> list[dict]:
    """n two-pin parts on a 25.4 mm pitch with rotations, wired in a chain, the ends labelled."""
    parts = []
    for i in range(n):
        lid = rng.choice(TWO_PIN[:3])
        parts.append(SC.add_symbol(sch, lid, 50.8 + 25.4 * (i % 4), 50.8 + 25.4 * (i // 4),
                                   rotation_deg=rng.choice([0, 90, 180, 270]), value=f"v{i}"))
    for a, b in zip(parts, parts[1:]):
        SC.connect_pins(sch, a["pins"][1]["pin"], b["pins"][0]["pin"], vertical_first=rng.random() < 0.5)
    SC.label_pin(sch, parts[0]["pins"][0]["pin"], "IN")
    SC.label_pin(sch, parts[-1]["pins"][1]["pin"], "OUT")
    return parts


def _pinnets(sch: str) -> dict:
    """pin -> net name, from kicad-cli."""
    return {p: n for n, pins in _netlist(sch).items() for p in pins}


def test_get_schematic_symbol_agrees_with_kicad(project):
    """get_schematic_symbol's fields match kicad-cli's netlist and its pins match get_symbol_pins."""
    sch = project["schematic"]

    def gen(rng):
        lid = rng.choice(STOCK_SYMBOLS[:4] + ["Connector:Conn_01x04_Pin"])
        r = SC.add_symbol(sch, lid, rng.randint(20, 80) * 2.54, rng.randint(20, 60) * 2.54,
                          rotation_deg=rng.choice([0, 90, 180, 270]), mirror=rng.choice([None, "x", "y"]),
                          footprint=rng.choice([None, "Resistor_SMD:R_0603_1608Metric"]))
        SC.set_symbol_field(sch, r["ref"], "MPN", "P-" + _name(rng))
        return r["ref"]

    def holds(ref, out):
        assert out["ref"] == ref and out["fields"]["MPN"]["value"].startswith("P-")
        assert sorted(p["pin"] for p in out["pins"]) == sorted(p["pin"] for p in SC.get_symbol_pins(sch, ref))
        assert out["flags"]["in_bom"] is True and out["flags"]["dnp"] is False
        assert out["fields"]["Reference"]["value"] == ref

    P.postcondition(lambda ref: M.get_schematic_symbol(sch, ref), gen, holds, seeds=range(6))
    comps = {c["ref"]: c for c in __import__("kicad_mcp.design.sync", fromlist=["x"]).get_netlist(sch)["components"]}
    for ref in comps:
        assert M.get_schematic_symbol(sch, ref)["fields"]["Value"]["value"] == comps[ref]["value"]


def test_symbol_flags_reach_the_bom(project):
    """set_symbol_flags(dnp / in_bom) shows up in kicad-cli's BOM exactly for the refs it was given."""
    sch = project["schematic"]
    refs = [SC.add_symbol(sch, "Device:R", 50.8 + 12.7 * i, 50.8)["ref"] for i in range(5)]

    def gen(rng):
        return {"refs": rng.sample(refs, rng.randint(1, 3)), "dnp": rng.choice([True, False]),
                "in_bom": rng.choice([True, False])}

    def f(case):
        M.set_symbol_flags(sch, **case)
        out = Path(sch).parent / "bom.csv"
        _cli("sch", "export", "bom", "--fields", "Reference,DNP", "--group-by", "", "-o", str(out), sch)
        import csv
        with open(out, encoding="utf-8", newline="") as fh:
            return {r["Reference"]: r for r in csv.DictReader(fh)}

    def holds(case, bom):
        for r in case["refs"]:
            assert (r in bom) == case["in_bom"], (r, bom.keys())
            if r in bom:
                assert bool(bom[r]["DNP"].strip()) == case["dnp"], bom[r]
            info = M.get_schematic_symbol(sch, r)["flags"]
            assert info["dnp"] == case["dnp"] and info["in_bom"] == case["in_bom"]

    P.postcondition(f, gen, holds, seeds=range(6))


def test_remove_symbol_field_undoes_set(project):
    sch = project["schematic"]
    refs = [SC.add_symbol(sch, "Device:C", 50.8 + 12.7 * i, 50.8)["ref"] for i in range(3)]

    def gen(rng):
        return Path(sch), (rng.choice(refs), rng.choice(["MPN", "LCSC", "Note", "ünï"]), "v" + _name(rng))

    def do(_, a):
        SC.set_symbol_field(sch, *a)
        return a

    def undo(_, a):
        M.remove_symbol_field(sch, a[0], a[1])

    P.undoes(do, undo, gen, snapshot=lambda p: p.read_text(encoding="utf-8"), seeds=range(6))
    try:
        M.remove_symbol_field(sch, refs[0], "Value")
        raise AssertionError("removing Value must be refused")
    except ValueError:
        pass


def test_wire_and_label_delete_undo_their_add(project):
    """delete_wire at a point on a wire added by add_wire, and delete_label of a label added by
    add_label, give back the file exactly as it was."""
    sch = project["schematic"]
    _circuit(sch, __import__("random").Random(1), 3)

    def gen(rng):
        kind = rng.choice(["wire", "label", "global", "hierarchical"])
        x, y = rng.randint(10, 100) * 2.54, rng.randint(10, 80) * 2.54
        return Path(sch), (kind, x, y, rng.choice([2.54, 5.08, 12.7]), "N" + _name(rng))

    def do(_, a):
        kind, x, y, length, name = a
        if kind == "wire":
            SC.add_wire(sch, [[x, y], [x + length, y]])
        else:
            SC.add_label(sch, name, x, y, kind=kind if kind != "label" else "local")
        return a

    def undo(_, a):
        kind, x, y, length, name = a
        if kind == "wire":
            assert M.delete_wire(sch, x + length / 2, y)["deleted"] >= 1
        else:
            assert M.delete_label(sch, name, x_mm=x, y_mm=y)["deleted"] == 1

    P.undoes(do, undo, gen, snapshot=lambda p: p.read_text(encoding="utf-8"), seeds=range(10))


def test_move_label_there_and_back(project):
    sch = project["schematic"]
    parts = _circuit(sch, __import__("random").Random(2), 3)
    for i, kind in enumerate(("local", "global", "hierarchical")):
        SC.add_label(sch, f"L{i}", 127, 127 + 5.08 * i, kind=kind)

    def snap(p):
        tree = S.parse(p.read_text(encoding="utf-8"))
        return [(k, l[1], [round(float(v), 3) for v in S.first(l, "at")[1:3]]) for k in
                ("label", "global_label", "hierarchical_label") for l in S.find(tree, k)]

    def gen(rng):
        return Path(sch), (rng.choice(["L0", "L1", "L2", "IN", "OUT"]), rng.randint(-20, 20) * 1.27,
                           rng.randint(-20, 20) * 1.27)

    def do(_, a):
        name, dx, dy = a
        out = M.move_label(sch, name, dx, dy, relative=True)
        return a, out

    def undo(_, receipt):
        (name, dx, dy), out = receipt
        M.move_label(sch, name, -dx, -dy, relative=True)

    P.undoes(do, undo, gen, snapshot=snap, seeds=range(8))
    _netlist(sch)


def test_connections_at_a_pin_match_kicad_netlist(project):
    """schematic_connections_at on any pin, wire bend or label reports the net kicad-cli gives that pin."""
    sch = project["schematic"]
    parts = _circuit(sch, __import__("random").Random(3), 5)
    pinnet = _pinnets(sch)
    pins = [p for r in parts for p in r["pins"]]

    def gen(rng):
        return rng.choice(pins)

    def f(p):
        return M.schematic_connections_at(sch, p["x_mm"], p["y_mm"])

    def holds(p, out):
        assert out["net"] == pinnet[p["pin"]], (out["net"], pinnet[p["pin"]])
        assert p["pin"] in out["pins"]
        assert sorted(out["net_pins"]) == sorted(q for q, n in pinnet.items() if n == out["net"])

    P.postcondition(f, gen, holds, seeds=range(12))
    nothing = M.schematic_connections_at(sch, 5.08, 5.08)
    assert nothing["net"] is None and not nothing["pins"]


def test_items_in_region_finds_what_is_inside(project):
    sch = project["schematic"]
    parts = _circuit(sch, __import__("random").Random(4), 6)

    def gen(rng):
        x0, y0 = rng.uniform(0, 150), rng.uniform(0, 120)
        return x0, y0, x0 + rng.uniform(1, 120), y0 + rng.uniform(1, 80)

    def holds(box, out):
        x0, y0, x1, y1 = box
        inside = {r["ref"] for r in parts if x0 <= r["x_mm"] <= x1 and y0 <= r["y_mm"] <= y1}
        got = {s["ref"] for s in out["symbols"]}
        assert inside <= got, (inside, got)
        for w in out["wires"]:
            xs, ys = [w[0][0], w[1][0]], [w[0][1], w[1][1]]
            assert min(xs) <= x1 and max(xs) >= x0 and min(ys) <= y1 and max(ys) >= y0, w

    P.postcondition(lambda b: M.schematic_items_in_region(sch, *b), gen, holds, seeds=range(15))


def test_layout_check_finds_planted_overlaps_only(project):
    """check_schematic_layout reports nothing for parts 25 mm apart, and reports a part dropped on
    another and a wire drawn straight through a body."""
    sch = project["schematic"]
    rng = __import__("random").Random(5)
    parts = [SC.add_symbol(sch, rng.choice(STOCK_SYMBOLS[:4] + ["Amplifier_Operational:LM358"]),
                           50.8 + 25.4 * (i % 5), 50.8 + 30.48 * (i // 5), rotation_deg=rng.choice([0, 90]))
             for i in range(8)]
    clean = M.check_schematic_layout(sch)
    assert not clean["overlapping_symbols"] and not clean["wires_through_symbols"], clean

    def gen(rng):
        a = rng.choice(parts)
        return a, rng.choice(["overlap", "wire"])

    def f(case):
        a, kind = case
        if kind == "overlap":
            r = SC.add_symbol(sch, "Device:R", a["x_mm"], a["y_mm"])
            out = M.check_schematic_layout(sch)
            SC.delete_symbol(sch, r["ref"])
            return {"ref": r["ref"], **out}
        SC.add_wire(sch, [[a["x_mm"] - 12.7, a["y_mm"]], [a["x_mm"] + 12.7, a["y_mm"]]])
        out = M.check_schematic_layout(sch)
        M.delete_wire(sch, a["x_mm"] - 11.43, a["y_mm"])
        return out

    def holds(case, out):
        a, kind = case
        if kind == "overlap":
            assert any({a["ref"], out["ref"]} == set(o["symbols"]) for o in out["overlapping_symbols"]), out
        else:
            assert any(w["symbol"] == a["ref"] for w in out["wires_through_symbols"]), out

    P.postcondition(f, gen, holds, seeds=range(8))


def test_snap_to_grid_is_idempotent_and_leaves_nothing_off_grid(project):
    sch = project["schematic"]
    _circuit(sch, __import__("random").Random(6), 3)

    def gen(rng):
        text = Path(sch).read_text(encoding="utf-8")
        for _ in range(rng.randint(1, 4)):
            x, y = round(rng.uniform(20, 200), 3), round(rng.uniform(20, 150), 3)
            if rng.random() < 0.5:
                blk = SC._wire([(x, y), (x + rng.uniform(1, 9), y)])
            else:
                blk = SC._label_block("local", "Q" + _name(rng, 3), x, y, 0)
            m = text.rfind("\n\t(sheet_instances")
            text = text[:m + 1] + "\t" + blk + "\n" + text[m + 1:]
        Path(sch).write_text(text, encoding="utf-8")
        return Path(sch)

    def act(p):
        M.snap_schematic_to_grid(sch)

    def observe(p):
        return p.read_text(encoding="utf-8")

    P.idempotent_in_place(act, gen, observe=observe, seeds=range(5))
    tree = S.parse(Path(sch).read_text(encoding="utf-8"))
    for w in S.find(tree, "wire"):
        for xy in S.find(S.first(w, "pts"), "xy"):
            for v in xy[1:]:
                assert abs(float(v) / 1.27 - round(float(v) / 1.27)) < 1e-6, xy
    _netlist(sch)


def test_a_grid_that_would_part_pins_writes_nothing(project):
    """A maker's keyboard is drawn on a 1.27 mm grid with a part whose pins stand off it: put on the grid by its origin it lost 17 nets.
    Now it goes by its pins, and where two parts that touch can't both, the sheet stays as it was."""
    sch = project["schematic"]
    SC.add_symbol(sch, "Device:R", 100.33, 100.33, ref="R1")
    SC.add_symbol(sch, "Device:R", 100.33, 107.95, ref="R2")        # R1.2 on R2.1
    text = Path(sch).read_text(encoding="utf-8")
    nets = _pinnets(sch)
    assert nets["R1.2"] == nets["R2.1"]
    # both parts 0.6 mm off the grid, R2 by 0.7: they no longer touch the same grid point after rounding
    off = lambda t, ref, d: re.sub(rf'(\(symbol\s+\(lib_id "Device:R"\)\s+\(at )([\d.]+)( [\d.]+ [\d.]+\)(?:(?!\(symbol\s).)*?"Reference" "{ref}")',  # noqa: E731
                                   lambda m: f"{m[1]}{float(m[2]) + d:g}{m[3]}", t, count=1, flags=re.S)
    Path(sch).write_text(off(off(text, "R1", 0.3), "R2", 0.3), encoding="utf-8")
    M.snap_schematic_to_grid(sch)
    assert _pinnets(sch)["R1.2"] == _pinnets(sch)["R2.1"]
    SC.add_wire(sch, [[100.33, 96.52], [100.33, 90.17]])
    SC.label_pin(sch, "R1.1", "TOP") if "TOP" not in Path(sch).read_text(encoding="utf-8") else None
    was = Path(sch).read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="would change .*nothing was written"):
        M.snap_schematic_to_grid(sch, grid_mm=20)          # everything falls on a few points
    assert Path(sch).read_text(encoding="utf-8") == was


def test_replace_symbol_keeps_connectivity_for_same_footprint_parts(project):
    """replace_symbol between two-pin parts with the same pin layout keeps every pin on its net, keeps
    the reference and custom fields, and kicad-cli loads the result."""
    sch = project["schematic"]
    parts = _circuit(sch, __import__("random").Random(7), 4)
    for r in parts:
        SC.set_symbol_field(sch, r["ref"], "MPN", "keep-me")
    before = _pinnets(sch)

    def gen(rng):
        return rng.choice(parts)["ref"], rng.choice(["Device:R", "Device:C", "Device:L"])

    def f(case):
        M.replace_symbol(sch, [case[0]], case[1])
        return _pinnets(sch)

    def holds(case, after):
        assert after == before, (case, after, before)
        info = M.get_schematic_symbol(sch, case[0])
        assert info["lib_id"] == case[1] and info["fields"]["MPN"]["value"] == "keep-me", info

    P.postcondition(f, gen, holds, seeds=range(6))


def test_rename_net_renames_exactly_that_net(project):
    """After rename_net(old, new) kicad-cli's netlist is the old one with that net renamed."""
    sch = project["schematic"]
    parts = _circuit(sch, __import__("random").Random(8), 4)
    SC.label_pin(sch, parts[1]["pins"][0]["pin"], "MID", kind="global")

    def gen(rng):
        return rng.choice(["IN", "OUT", "MID"]), "R" + _name(rng)

    state = {"names": {"IN": "IN", "OUT": "OUT", "MID": "MID"}}

    def f(case):
        old = state["names"][case[0]]
        before = _netlist(sch)
        M.rename_net(sch, old, case[1])
        state["names"][case[0]] = case[1]
        return old, before, _netlist(sch)

    def holds(case, out):
        old, before, after = out
        ren = lambda n: re.sub(r"(^|/)" + re.escape(old) + "$", lambda m: m.group(1) + case[1], n)
        assert after == {ren(k): v for k, v in before.items()}, (old, case[1], before.keys(), after.keys())

    P.postcondition(f, gen, holds, seeds=range(5))


def test_a_global_net_is_renamed_on_every_sheet(project):
    """One net over three sheets by its global labels, renamed from any of them. Catches: the label on another sheet left with the old name, so that the
    net falls in two."""
    sch = project["schematic"]
    children = [H.add_sheet(sch, f"Sub{i}", 152.4, 50.8 + 40 * i, 30.48, 20.32)["file"] for i in range(2)]
    for i, f in enumerate([sch, *children]):
        SC.add_symbol(f, "Device:R", 60.96, 76.2, ref=f"R{50 + i}", value="1k", footprint="Resistor_SMD:R_0805_2012Metric")
        SC.label_pin(f, f"R{50 + i}.1", "SHARED", kind="global")
        SC.label_pin(f, f"R{50 + i}.2", "OWN")
    now = ["SHARED"]

    def run(c):
        M.rename_net([sch, *children][c["from"]], now[0], c["new"])
        now[0] = c["new"]
        return _netlist(sch)

    def holds(c, nets):
        assert nets[c["new"]] == ["R50.1", "R51.1", "R52.1"] and len(nets) == 4, nets       # the others: each sheet's own
    P.postcondition(run, lambda rng: {"from": rng.randrange(3), "new": "G" + _name(rng)}, holds, seeds=range(6))


def test_unconnected_pins_match_erc(project):
    """list_unconnected_pins names exactly the pins ERC flags as 'pin not connected'."""
    sch = project["schematic"]
    from kicad_mcp.checks.cli_tools import run_erc

    def gen(rng):
        r = SC.add_symbol(sch, rng.choice(["Device:R", "Device:C", "Connector:Conn_01x04_Pin"]),
                          rng.randint(10, 60) * 5.08, rng.randint(10, 40) * 5.08)
        if rng.random() < 0.5:
            SC.add_no_connect(sch, r["pins"][0]["pin"])
        if rng.random() < 0.5:
            SC.label_pin(sch, r["pins"][-1]["pin"], "NET" + _name(rng, 2))
        return r

    def erc_pins():
        rep = json.loads(Path(run_erc(sch, max_items=0)["report"]).read_text(encoding="utf-8"))
        out = set()
        for s in rep["sheets"]:
            for v in s["violations"]:
                if v["type"] == "pin_not_connected":
                    m = re.match(r"Symbol (\S+) Pin (\S+)", v["items"][0]["description"])
                    out.add(f"{m.group(1)}.{m.group(2)}")
        return out

    P.matches_reference(lambda _: {p["pin"] for p in M.list_unconnected_pins(sch)["pins"]},
                        lambda _: erc_pins(), gen, seeds=range(6))


def test_sheet_property_round_trip(project):
    from kicad_mcp.sch import hierarchy as HY
    sch = project["schematic"]
    HY.add_sheet(sch, "power")

    def gen(rng):
        return Path(sch), ("P" + _name(rng), {"Note": "n" + _name(rng)})

    def snap(p):
        return p.read_text(encoding="utf-8")

    def do(_, a):
        new, fields = a
        out = M.set_sheet_property(sch, "power", new_name=new, fields=fields)
        assert new in {s["name"] for s in HY.list_sheets(sch)}
        _netlist(sch)
        return a, out

    def undo(_, receipt):
        (new, fields), out = receipt
        M.set_sheet_property(sch, new, new_name="power", fields={k: None for k in fields})

    P.undoes(do, undo, gen, snapshot=snap, seeds=range(4))


def test_netclass_directive_assigns_the_class(project):
    """A net class directive on a pin puts that pin's net in the class in kicad-cli's netlist."""
    sch = project["schematic"]
    parts = _circuit(sch, __import__("random").Random(9), 3)

    def gen(rng):
        return rng.choice([p for r in parts for p in r["pins"]])["pin"], rng.choice(["Power", "HS_90", "Analog"])

    def classes():
        out = Path(sch).with_suffix(".cls.net")
        _cli("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), sch)
        tree = S.parse(out.read_text(encoding="utf-8"))
        return {f"{S.first(nd, 'ref')[1]}.{S.first(nd, 'pin')[1]}": (S.first(n, "class") or [None, None])[1]
                for n in S.walk(S.first(tree, "nets"), "net") for nd in S.find(n, "node")}

    def f(case):
        M.add_netclass_directive(sch, case[1], pin=case[0])
        return classes()

    # a net flagged twice has both classes; the flag beside the pin and not on it gives none
    P.postcondition(f, gen, lambda case, cls: case[1] in (cls[case[0]] or "").split(","), seeds=range(4))


def test_backannotate_copies_board_footprints_and_is_idempotent(board, project):
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    from kicad_mcp.app import load, save
    sch = project["schematic"]
    refs = [SC.add_symbol(sch, "Device:R", 50.8 + 12.7 * i, 50.8, footprint="Resistor_SMD:R_0603_1608Metric")["ref"]
            for i in range(4)]
    sync_pcb_from_schematic(sch, board)
    fps = ["Resistor_SMD:R_0805_2012Metric", "Resistor_SMD:R_1206_3216Metric", "Resistor_SMD:R_0402_1005Metric"]

    def gen(rng):
        return {r: rng.choice(fps) for r in rng.sample(refs, rng.randint(1, 4))}

    def f(case):
        b = load(board)
        for fp in b.GetFootprints():
            if fp.GetReference() in case:
                lib, name = case[fp.GetReference()].split(":")
                fp.SetFPID(pcbnew.LIB_ID(lib, name))
        save(b, board)
        first = M.backannotate_from_pcb(sch, board)
        second = M.backannotate_from_pcb(sch, board)
        return first, second

    def holds(case, out):
        first, second = out
        assert not second["changes"], second
        for r, fp in case.items():
            assert M.get_schematic_symbol(sch, r)["fields"]["Footprint"]["value"] == fp

    P.postcondition(f, gen, holds, seeds=range(4))
    _netlist(sch)


def test_field_position_and_autoplace(project):
    """set_field_position moves exactly that field; autoplace_fields leaves no visible Reference or
    Value over its own body, and both keep the file loadable."""
    sch = project["schematic"]
    rng0 = __import__("random").Random(10)
    parts = [SC.add_symbol(sch, rng0.choice(STOCK_SYMBOLS[:4] + ["Amplifier_Operational:LM358", "Regulator_Linear:AMS1117-3.3"]),
                           50.8 + 30.48 * (i % 4), 50.8 + 30.48 * (i // 4), rotation_deg=rng0.choice([0, 90, 180, 270]))
             for i in range(8)]

    def gen(rng):
        return rng.choice(parts)["ref"], rng.choice(["Reference", "Value"]), rng.randint(-10, 10) * 1.27, rng.randint(-10, 10) * 1.27

    def holds(case, out):
        ref, field, dx, dy = case
        info = M.get_schematic_symbol(sch, ref)["fields"]
        assert (round(info[field]["x_mm"], 2), round(info[field]["y_mm"], 2)) == (round(out["x_mm"], 2), round(out["y_mm"], 2))

    def f(case):
        ref, field, dx, dy = case
        before = M.get_schematic_symbol(sch, ref)["fields"][field]
        return M.set_field_position(sch, ref, field, x_mm=before["x_mm"] + dx, y_mm=before["y_mm"] + dy)

    P.postcondition(f, gen, holds, seeds=range(6))
    M.autoplace_fields(sch)
    out = M.check_schematic_layout(sch)
    assert not out["fields_over_own_body"], out["fields_over_own_body"]
    _netlist(sch)


def test_schematic_tools_never_crash(project):
    sch = project["schematic"]
    _circuit(sch, __import__("random").Random(11), 2)
    bad = ["", "R1", "R999", "Value", "Reference", None, 3, float("nan"), 1e9, -5, "x\"y", [], {}, "a" * 500]

    def gen(rng):
        return rng.choice(["get", "rmfield", "flags", "delwire", "dellabel", "move", "conn", "region", "replace",
                           "rename", "sheet", "ncd", "fieldpos", "snap"]), rng.choice(bad), rng.choice(bad)

    def f(case):
        t, a, b = case
        {"get": lambda: M.get_schematic_symbol(sch, a),
         "rmfield": lambda: M.remove_symbol_field(sch, a, b),
         "flags": lambda: M.set_symbol_flags(sch, a, dnp=b),
         "delwire": lambda: M.delete_wire(sch, a, b),
         "dellabel": lambda: M.delete_label(sch, a, x_mm=b),
         "move": lambda: M.move_label(sch, a, b, b),
         "conn": lambda: M.schematic_connections_at(sch, a, b),
         "region": lambda: M.schematic_items_in_region(sch, a, b, 1, 1),
         "replace": lambda: M.replace_symbol(sch, a, b),
         "rename": lambda: M.rename_net(sch, a, b),
         "sheet": lambda: M.set_sheet_property(sch, a, new_name=b),
         "ncd": lambda: M.add_netclass_directive(sch, a, pin=b),
         "fieldpos": lambda: M.set_field_position(sch, a, b, x_mm=1, y_mm=1),
         "snap": lambda: M.snap_schematic_to_grid(sch, grid_mm=a)}[t]()

    P.never_crashes(f, gen, allowed=ALLOWED, seeds=range(60))
    _netlist(sch)
