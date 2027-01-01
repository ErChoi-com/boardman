"""Both views of the netlist (sch/netlist.py) come from one export and read it the same way.

kicad-cli's answer is given here as text, so each case is exactly the one meant; the tools' own tests read real ones.
"""
from __future__ import annotations

import os
from pathlib import Path

NETLIST = '''(export (version "E")
  (components
    (comp (ref "C1") (value "100n") (footprint "C_0805") (libsource (lib "Device") (part "C"))
      (fields (field (name "Value") "100n") (field (name "MPN") "X1"))
      (property (name "Sheetfile") (value "t.kicad_sch"))
      (variants (variant (name "A") (property (name "exclude_from_bom")) (property (name "dnp")))))
    (comp (ref "R1") (value "1k") (property (name "exclude_from_bom")) (property (name "dnp"))))
  (nets
    (net (code "1") (name "/OUT")
      (node (ref "C1") (pin "1") (pinfunction "K_1") (pintype "passive"))
      (node (ref "R1") (pin "2") (pintype "passive+no_connect")))))'''


def _give(monkeypatch, project, text=NETLIST):
    from kicad_mcp.sch import netlist as NL
    runs = []

    def cli(*args):
        runs.append(args)
        Path(args[args.index("-o") + 1]).write_text(text, encoding="utf-8")
    monkeypatch.setattr(NL, "cli", cli)
    NL._CACHE.clear()
    return NL, project["schematic"], runs


def test_what_a_variant_leaves_out_is_still_in_the_design(project, monkeypatch):
    """Fails if a part that one assembly variant leaves out (KiCad lists that inside the part) counts as left out
    of the default board's BOM, or as not fitted on it."""
    NL, sch, _ = _give(monkeypatch, project)
    assert {c["ref"]: "exclude_from_bom" in c["flags"] for c in NL.read(sch)[0]} == {"C1": False, "R1": True}
    assert {r: p["dnp"] for r, p in NL.parts_and_nets(sch)[0].items()} == {"C1": False, "R1": True}


def test_both_views_tell_the_same(project, monkeypatch):
    NL, sch, _ = _give(monkeypatch, project)
    comps, nets = NL.read(sch)
    parts, by_name = NL.parts_and_nets(sch)
    assert comps[0]["sheet_file"] == "t.kicad_sch" and comps[0]["fields"] == {"MPN": "X1"}
    assert parts["C1"]["fields"] == {"Value": "100n", "MPN": "X1"} and parts["C1"]["lib"] == "Device:C"
    assert {n["name"]: n["nodes"] for n in nets} == {k: [(r, p) for r, p, _ in v] for k, v in by_name.items()}
    assert parts["C1"]["pins"] == {"1": {"name": "K", "type": "passive", "net": "OUT"}}
    assert parts["C1"]["pinfn"] == {"K": "/OUT"} and parts["R1"]["pins"]["2"]["type"] == "passive"


def test_it_is_exported_once_until_a_sheet_changes_and_nobody_shares_it(project, monkeypatch):
    """Fails if a check that edits its parts changes the next check's, if an unchanged sheet is exported again, or
    if a changed one is not."""
    NL, sch, runs = _give(monkeypatch, project)
    NL.parts_and_nets(sch)[0]["C1"]["value"] = "changed"
    assert NL.parts_and_nets(sch)[0]["C1"]["value"] == "100n" and len(runs) == 1
    NL.read(sch)
    assert len(runs) == 1           # the same export, read another way
    for f in (Path(sch), Path(sch).with_suffix(".kicad_pro")):      # a text variable of the project can stand in any field
        was, s = len(runs), f.stat()
        os.utime(f, ns=(s.st_atime_ns, s.st_mtime_ns + 10**9))
        NL.parts_and_nets(sch)
        assert len(runs) == was + 1, f


def test_a_netlist_with_a_nameless_part_net_or_pin_is_refused(project, monkeypatch):
    for bad in (NETLIST.replace('(ref "C1") (value', '(value'), NETLIST.replace('(name "/OUT")', ""),
                NETLIST.replace('(ref "C1") (pin', "(pin"), NETLIST.replace('(pin "1")', "")):
        NL, sch, _ = _give(monkeypatch, project, bad)
        for view in (NL.read, NL.parts_and_nets):
            try:
                view(sch)
            except ValueError as e:
                assert "without its" in str(e)
            else:
                raise AssertionError("read as a part or net without a name")
