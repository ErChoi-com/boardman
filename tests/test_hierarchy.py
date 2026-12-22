"""A sheet file used N times is N separate circuits: every copy gets its own references (per
instance path), and each copy's sheet pin reaches only that copy's parts in the kicad-cli netlist.

Why: a reused sheet whose symbols carry one (instances) entry netlists as duplicate references
(R1, R1) or drops copies, and a sheet pin that doesn't meet its hierarchical label leaves the copy
unconnected. Both are silent in the schematic picture and only show up on the board.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from quality import properties as P

R_FP = "Resistor_SMD:R_0805_2012Metric"


def _gen_hier(rng):
    """2-3 copies of one sheet; the child's part placed before or after the copies exist (the hard
    case: a symbol added to an already-shared sheet must get an instance for every copy)."""
    return {"copies": rng.choice([2, 2, 3]), "symbol_first": rng.random() < 0.5}


def _build(copies, symbol_first, wiring=None):
    """A fresh project: root with `copies` sheets of ch.kicad_sch (one resistor CHILD, pin 1 on port
    IN), and a ROOTk resistor per copy wired to sheet wiring[k] (default: its own copy k)."""
    from kicad_mcp import hierarchy as H, schematic as sc
    from kicad_mcp.project import create_project
    d = Path(tempfile.mkdtemp(prefix="kicad_hier_", dir="."))
    root = create_project(str(d), "h")["schematic"]
    child = str(Path(root).parent / "ch.kicad_sch")

    def child_part():
        sc.add_symbol(child, "Device:R", 101.6, 76.2, value="CHILD", footprint=R_FP)

    for k in range(copies):
        H.add_sheet(root, f"S{k}", x_mm=50.8 + 40 * k, y_mm=101.6, file="ch.kicad_sch")
        if k == 0 and symbol_first:
            child_part()
    if not symbol_first:
        child_part()
    for k in range(copies):
        H.add_sheet_pin(root, f"S{k}", "IN", shape="input", child_pin="R1.1")
    for k in range(copies):
        s = sc.add_symbol(root, "Device:R", 50.8 + 40 * k, 50.8, value=f"ROOT{k}", footprint=R_FP)
        sc.connect_pins(root, f"{s['ref']}.1", f"S{(wiring or list(range(copies)))[k]}.IN")
    return root


def _check(root, copies):
    """Per copy: one distinct CHILD part, whose pin 1 shares a net with ROOTk.1 and no other copy."""
    from kicad_mcp.sync import _read_netlist
    comps, nets = _read_netlist(root)
    refs = [c["ref"] for c in comps]
    assert len(refs) == len(set(refs)), f"duplicate references across sheet copies: {sorted(refs)}"
    child = {c["ref"] for c in comps if c["value"] == "CHILD"}
    assert len(child) == copies, f"{copies} copies but CHILD parts {sorted(child)}"
    assert len({c["sheet_tstamps"] for c in comps if c["value"] == "CHILD"}) == copies, "copies share a sheet path"
    root_ref = {c["value"]: c["ref"] for c in comps if c["value"].startswith("ROOT")}
    reached = []
    for k in range(copies):
        net = next((n for n in nets if (root_ref[f"ROOT{k}"], "1") in n["nodes"]), None)
        assert net is not None, f"ROOT{k}.1 is on no net"
        hit = [r for r, p in net["nodes"] if r in child and p == "1"]
        assert len(hit) == 1, f"ROOT{k}.1's net {net['name']} reaches child pins {hit} (want exactly one copy)"
        reached.append(hit[0])
    assert len(set(reached)) == copies, f"two sheet pins reach the same copy: {reached}"


def test_reused_sheet_copies_are_distinct_and_connected(work):
    """Fails if a reused sheet's copies share references, or a sheet pin misses its own copy."""
    def check(case):
        _check(_build(**case), case["copies"])

    P.for_all(_gen_hier, check, seeds=range(6))


def test_reused_sheet_check_catches_crossed_wiring(work):
    """The check must not pass by counting parts alone: wire both root parts to copy 0 and it fails."""
    P.catches(lambda root: _check(root, 2), lambda rng: _build(2, rng.random() < 0.5),
              break_it=lambda root: _build(2, True, wiring=[0, 0]), seeds=range(1))


def _parts(root):
    """{ref: (value, sheet)} and the nets of two pins or more, from kicad-cli's netlist of the project."""
    from kicad_mcp.sync import _read_netlist
    comps, nets = _read_netlist(root)
    return ({c["ref"]: (c["value"], c["sheet_names"]) for c in comps},
            {frozenset(f"{r}.{p}" for r, p in n["nodes"]) for n in nets if len(n["nodes"]) > 1})


def test_removing_a_sheet_takes_its_copy_and_nothing_else(work):
    """Two copies of ch.kicad_sch and a sheet of its own (Solo.kicad_sch): the netlist loses exactly the removed
    copy's parts, the others keep their references and nets, and the rest of the root file is as it was.
    delete_file deletes a file only with its last copy. Catches: the wrong box removed, the file of a sheet still
    in use deleted (the other copy's circuit is gone for good), the copies left renumbered."""
    from kicad_mcp import hierarchy as H, schematic as sc
    root = _build(2, True)
    here = Path(root).parent
    H.add_sheet(root, "Solo", x_mm=152.4, y_mm=101.6)
    sc.add_symbol(str(here / "Solo.kicad_sch"), "Device:C", 101.6, 76.2, value="SOLO")
    text = Path(root).read_text(encoding="utf-8")
    box = next(b for b in H.sheet_blocks(text) if b["name"] == "S0")
    before, joined = _parts(root)
    solo = (here / "Solo.kicad_sch").read_bytes()
    assert sorted(v for v, _ in before.values()) == ["CHILD", "CHILD", "ROOT0", "ROOT1", "SOLO"] and len(joined) == 2, (before, joined)

    assert H.remove_sheet(root, "S0", delete_file=True) == {"removed": "S0", "file_deleted": False}
    after, left = _parts(root)
    gone = {r for r, (_, sheet) in before.items() if sheet == "/S0/"}
    assert len(gone) == 1 and after == {r: v for r, v in before.items() if r not in gone}, (before, after)
    assert left == {n for n in joined if not any(p.split(".")[0] in gone for p in n)} and len(left) == 1, (joined, left)
    s, e = box["span"]
    now = Path(root).read_text(encoding="utf-8")
    assert "".join(now.split()) == "".join((text[:s] + text[e:]).split()), "more than the sheet's box changed"
    assert (here / "Solo.kicad_sch").read_bytes() == solo and (here / "ch.kicad_sch").exists()

    assert H.remove_sheet(root, "S1") == {"removed": "S1", "file_deleted": False}
    assert (here / "ch.kicad_sch").exists(), "deleted without being asked to"
    assert H.remove_sheet(root, "Solo", delete_file=True) == {"removed": "Solo", "file_deleted": True}
    assert not (here / "Solo.kicad_sch").exists()
    assert sorted(v for v, _ in _parts(root)[0].values()) == ["ROOT0", "ROOT1"], _parts(root)
    now = Path(root).read_bytes()
    try:
        H.remove_sheet(root, "S0", delete_file=True)
    except KeyError as e:
        assert "S0" in str(e), e
    else:
        raise AssertionError("removed a sheet that isn't there")
    assert Path(root).read_bytes() == now


def test_removing_a_nested_sheet_keeps_a_file_the_root_uses(work):
    """A sheet inside a sub-sheet whose file the root uses too. Catches: only the sub-sheet's own tree searched
    for other uses, so that delete_file takes the root's circuit with it."""
    from kicad_mcp import hierarchy as H, schematic as sc
    from kicad_mcp.project import create_project
    root = create_project(str(work / "n"), "n")["schematic"]
    here = Path(root).parent
    H.add_sheet(root, "Mid")
    H.add_sheet(root, "Shared", x_mm=101.6, file="leaf.kicad_sch")
    mid = str(here / "Mid.kicad_sch")
    H.add_sheet(mid, "Inner", file="leaf.kicad_sch")
    sc.add_symbol(str(here / "leaf.kicad_sch"), "Device:R", 101.6, 76.2, value="LEAF")
    assert sorted(_parts(root)[0].values()) == [("LEAF", "/Mid/Inner/"), ("LEAF", "/Shared/")], _parts(root)
    assert H.remove_sheet(mid, "Inner", delete_file=True)["file_deleted"] is False
    assert (here / "leaf.kicad_sch").exists() and list(_parts(root)[0].values()) == [("LEAF", "/Shared/")], _parts(root)
