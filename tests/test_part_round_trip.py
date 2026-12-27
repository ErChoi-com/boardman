"""A part made with create_symbol + create_footprint goes all the way through: both libraries are
registered in the project tables, add_symbol finds the symbol, kicad-cli loads both libraries, and
sync_pcb_from_schematic places the footprint with every pad on the net its schematic pin is on.

Why: a library that is written but not registered, a ${KIPRJMOD} uri that doesn't resolve, a pin
number that doesn't match the pad number, or a symbol file kicad-cli can't parse all leave a part
that looks fine in its own tool and fails only at sync or fab time.
"""
from __future__ import annotations

from pathlib import Path

from quality import properties as P

from kicad_mcp.app import cli


def _gen_part(rng):
    """1-12 pins (a single-pin part is the edge case), a row or a dual package, numbered names."""
    n = rng.choice([1, 2, 3, 5, 8, 12])
    kind = "dual" if n % 2 == 0 and rng.random() < 0.5 else "row"
    pat = {"kind": kind, "pins": n, "pitch_mm": rng.choice([1.27, 2.54])}
    if kind == "dual":
        pat.update(span_mm=5.4 if pat["pitch_mm"] == 1.27 else 7.62, pad_mm=[1.5, 0.6])
    else:
        pat.update(pitch_mm=2.54, pad_mm=[1.7, 1.7], drill_mm=1.0)
    types = ["input", "output", "passive", "bidirectional", "power_in"]
    pins = [{"number": str(i + 1), "name": f"P{i + 1}", "type": rng.choice(types)} for i in range(n)]
    return {"n": n, "pattern": pat, "pins": pins}


def test_created_part_round_trips_to_the_board(project):
    """Fails if the part's libraries aren't registered/resolvable, kicad-cli can't load them, or a
    synced pad lands on a different net than its schematic pin."""
    from kicad_mcp.pcb import board as B
    from kicad_mcp.lib import custom_parts as CP
    from kicad_mcp.sch import sch_project_more as SPM, schematic as SC
    from kicad_mcp.design import sync
    proj, sch, brd = project["project"], project["schematic"], project["board"]
    pd = Path(proj).parent
    k = [0]

    def check(case):
        k[0] += 1
        name = f"PART{k[0]}"
        fp = CP.create_footprint(proj, name, pattern=case["pattern"])["footprint"]
        sy = CP.create_symbol(proj, name, case["pins"], footprint=fp, ref_prefix="U")
        lib, _ = sy["lib_id"].split(":")
        for kind in ("sym", "fp"):
            rows = [r for r in SPM.list_library_table(kind, proj) if r["name"] == lib and r["scope"] == "project"]
            assert rows and rows[0]["exists"], f"{kind} library {lib} not registered or its uri doesn't resolve: {rows}"
        # kicad-cli loads both libraries (it fails on a file it can't parse or a missing symbol/footprint)
        out = pd / f"svg{k[0]}"
        (out / "sym").mkdir(parents=True)
        (out / "fp").mkdir()
        cli("sym", "export", "svg", "-o", str(out / "sym"), "-s", name, str(pd / f"{lib}.kicad_sym"))
        cli("fp", "export", "svg", "-o", str(out / "fp"), "--fp", name, str(pd / f"{lib}.pretty"))
        assert list((out / "sym").glob("*.svg")), "kicad-cli wrote no symbol svg"
        assert list((out / "fp").glob("*.svg")), "kicad-cli wrote no footprint svg"
        placed = SC.add_symbol(sch, sy["lib_id"], 50.8 + 50.8 * (k[0] % 4), 50.8 + 50.8 * (k[0] // 4))
        ref = placed["ref"]
        for p in case["pins"]:
            SC.label_pin(sch, f"{ref}.{p['number']}", f"{ref}_N{p['number']}")
        sync.sync_pcb_from_schematic(sch, brd)
        pads = {p["pad"].split(".", 1)[1]: p["net"] for p in B.get_pads(brd, ref)}
        assert len(pads) == case["n"], f"{ref}: {len(pads)} pads on the board, symbol has {case['n']} pins"
        for p in case["pins"]:
            want = f"{ref}_N{p['number']}"
            got = pads.get(p["number"]) or ""
            assert got.lstrip("/") == want, f"{ref} pad {p['number']} on net {got!r}, schematic pin on {want!r}"

    P.for_all(_gen_part, check, seeds=range(8))
