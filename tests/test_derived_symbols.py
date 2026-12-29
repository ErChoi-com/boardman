"""A derived library symbol (one that `extends` another, like MMBT3906 from Q_PNP_BEC or LM393 from
LM2903) is embedded the way KiCad flattens it: the parent's graphics and every parent property, the
child's properties replacing the parent's of the same name.

The engine used to keep only the child's properties. Parent-only ones vanished: Sim.Device and
Sim.Pins of every MMBT390x / BC8xx (so the part had no SPICE model) and ki_locked of LM393, and ERC
flagged each such part with lib_symbol_mismatch. Found building the discrete buck converter.
"""
from __future__ import annotations

import re
from pathlib import Path

from kicad_mcp.design import netlist_design as ND
from kicad_mcp.sch import schematic as SC
from kicad_mcp.kicad import sexpr as S


def _props(block: str) -> dict[str, str]:
    """Top-level property name -> value of a symbol block (sub-symbols are not looked at)."""
    out = {}
    for s, e in S.top_level_blocks(block, "property"):
        m = re.match(r'\(property\s+"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"', block[s:e])
        assert m.group(1) not in out, f"property {m.group(1)} twice"
        out[m.group(1)] = m.group(2)
    return out


def _lib(lib: str, name: str) -> str:
    return SC._lib_block(SC._lib_text(str(SC._lib_file(lib, None))), name)


def test_parent_only_properties_survive_and_child_ones_win():
    q = _props(SC._resolve_symbol("Transistor_BJT:MMBT3906", None))
    assert q["Sim.Device"] == "PNP" and q["Sim.Pins"] == "1=B 2=E 3=C", q     # from Q_PNP_BEC
    assert q["Value"] == "MMBT3906" and "pzt3906" in q["Datasheet"], q         # from MMBT3906
    assert q["Footprint"] == "Package_TO_SOT_SMD:SOT-23", q
    u = _props(SC._resolve_symbol("Comparator:LM393", None))
    assert "ki_locked" in u and u["Value"] == "LM393", u                       # units stay locked


def test_every_derived_symbol_in_several_libraries_flattens_to_the_union():
    """Any derived symbol, not just the two above: the flattened property names are the parent's
    plus the child's, each value the child's where it has one."""
    checked = 0
    for lib in ("Transistor_BJT", "Transistor_FET", "Comparator", "Diode", "Amplifier_Operational"):
        text = SC._lib_text(str(SC._lib_file(lib, None)))
        for s, e in S.top_level_blocks(text, "symbol"):
            block = text[s:e]
            name = re.match(r'\(symbol\s+"((?:[^"\\]|\\.)*)"', block).group(1)
            ext = re.search(r'\(extends\s+"([^"]+)"\)', block)
            if not ext or S.first(S.parse(_lib(lib, ext.group(1))), "extends"):
                continue          # over several levels: the test below
            child, parent = _props(block), _props(_lib(lib, ext.group(1)))
            got = _props(SC._resolve_symbol(f"{lib}:{name}", None))
            assert set(got) == set(parent) | set(child), (lib, name, set(got) ^ (set(parent) | set(child)))
            for k, v in got.items():
                assert v == child.get(k, parent.get(k)), (lib, name, k)
            checked += 1
    assert checked > 50, checked


def _stock_lines() -> dict[str, list]:
    """{lib_id: [its own tree, what it extends, ..., the root]} for each stock symbol derived over two levels or more,
    read from the files here and not by the code under test."""
    out = {}
    for f in sorted(SC._lib_file("Device", None).parent.glob("*.kicad_sym")):
        text = f.read_text(encoding="utf-8")
        ups = dict(re.findall(r'\(symbol "([^"]+)"\s*\(extends "([^"]+)"\)', text))
        if not set(ups) & set(ups.values()):        # one level at most: not worth parsing
            continue
        trees = {t[1]: t for t in S.find(S.parse(text), "symbol")}
        for name, t in trees.items():
            line = [t]
            while ext := S.first(line[-1], "extends"):
                line.append(trees[ext[1]])
            if len(line) > 2:
                out[f"{f.stem}:{name}"] = line
    return out


def _pins(tree) -> list[tuple]:
    """(unit, number, name, type, x, y) of every pin drawn in a symbol's tree."""
    return sorted((sub[1].rsplit("_", 2)[1], S.first(p, "number")[1], S.first(p, "name")[1], p[1], *map(float, S.first(p, "at")[1:3]))
                  for sub in S.find(tree, "symbol") for p in S.find(sub, "pin"))


def test_a_symbol_derived_over_several_levels_has_the_pins_of_the_root(work):
    """Every such stock symbol, 144 in KiCad 10 (MAX485E extends MAX481E extends LTC2850xS8). Fails if only one level is
    followed: the symbol came out without a pin, so a net on it was refused and a sheet got an empty box."""
    lines = _stock_lines()
    assert len(lines) > 100, len(lines)      # 144 in 10.0.9
    empty = work / "t.kicad_sch"
    empty.write_text('(kicad_sch\n\t(version 20250114)\n\t(uuid "0")\n\t(paper "A4")\n\t(lib_symbols)\n)\n', encoding="utf-8")
    for lib_id, line in lines.items():
        want, name = _pins(line[-1]), lib_id.split(":")[1]
        t = ND._symbol_tree(lib_id, None)                       # what design_from_netlist asks
        assert want and _pins(t) == want and t[1] == lib_id and S.first(t, "extends") is None, lib_id
        assert {x[1].rsplit("_", 2)[0] for x in S.find(t, "symbol")} == {name}, lib_id
        assert set(ND._symbol_pins(lib_id, None)[0]) >= {p[1] for p in want}, lib_id
        props = {}
        for level in reversed(line):
            props |= {p[1]: p[2] for p in S.find(level, "property")}
        assert _props(SC._resolve_symbol(lib_id, None)) == {S.q(k)[1:-1]: S.q(v)[1:-1] for k, v in props.items()}, lib_id
        sch = SC.Sch(str(empty))                                # what add_symbol puts on the sheet
        sch.ensure_lib_symbol(lib_id)
        assert [_pins(x) for x in S.find(S.first(S.parse(sch.text), "lib_symbols"), "symbol")] == [want], lib_id


def test_built_design_has_no_lib_symbol_mismatch(work):
    """End to end: ERC on a design using derived symbols reports no lib_symbol_mismatch."""
    t = ("U1 Comparator:LM393 LM393 SOIC8\nQ1 Transistor_BJT:MMBT3904 MMBT3904 SOT23\n"
         "Q2 Transistor_BJT:MMBT3906 MMBT3906 SOT23\nR1-R3 R 10k 0603\n"
         "+5V: U1.V+ R1.1 Q2.E\nGND: U1.V- Q1.E R3.2\nA: U1.3 U1.5 R1.2 R3.1\nB: U1.2 U1.6 Q2.C\n"
         "O: U1.1 U1.7 Q1.B R2.1\nC: Q1.C Q2.B R2.2\n")
    out = ND.design_from_netlist(str(Path(work) / "d"), "d", t, pcb=False)
    assert out["ok"] == 1 and out["erc"]["e"] == 0, out
    assert "lib_symbol_mismatch" not in out["erc"].get("types", []), out["erc"]
