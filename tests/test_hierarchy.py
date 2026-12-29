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
    from kicad_mcp.sch import hierarchy as H, schematic as sc
    from kicad_mcp.design.project import create_project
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
    from kicad_mcp.sch.netlist import read as read_netlist
    comps, nets = read_netlist(root)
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


def test_new_parts_get_numbers_that_no_copy_has(work):
    """Parts without a number on a project whose sheet is used two or three times. Catches: annotate giving a new part the number that a second copy's part
    has, which its symbol doesn't show: two parts, one reference."""
    from kicad_mcp.sch.netlist import read as read_netlist
    from kicad_mcp.sch import schematic as sc, schematic_extra as SX

    def run(c):
        root = _build(c["copies"], True)
        for i in range(c["new"]):
            sc.add_symbol(root, "Device:R", 50.8 + 12.7 * i, 152.4, ref=f"R9{i}", value="NEW", footprint=R_FP)
            text = Path(root).read_text(encoding="utf-8")
            Path(root).write_text(text.replace(f'"R9{i}"', '"R?"'), encoding="utf-8")
        SX.annotate_schematic(root)
        return [x["ref"] for x in read_netlist(root)[0]]

    def holds(c, refs):
        assert len(refs) == len(set(refs)) == 2 * c["copies"] + c["new"] and not any("?" in r for r in refs), sorted(refs)
    P.postcondition(run, lambda rng: {"copies": rng.choice([2, 3]), "new": rng.randint(1, 3)}, holds, seeds=range(4))
