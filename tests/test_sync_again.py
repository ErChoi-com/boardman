"""A board that already has its parts placed is brought up to date from a changed schematic: what the schematic says is
on it afterwards, and what the board says itself (place, side, angle, lock) is as it was.

Random parts, nets and flags, before and after; the answer is worked out from the case here, and KiCad's own comparison
(kicad-cli pcb drc --schematic-parity) must have nothing to say either. Fails if
  - 'do not populate' or a position-file exclusion doesn't reach the board: the fab fits a part that must stay off;
  - a part put back in the BOM, or fitted again, stays out of it on the board;
  - a changed footprint turns, changes side or loses its lock (30 degrees on the bottom came back as 150);
  - a pin taken off its net in the schematic keeps the net on the board.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pcbnew
from quality import properties as P

from kicad_mcp.app import flip, iu, load, run_cli, save
from kicad_mcp.design.project import create_project
from kicad_mcp.design.sync import sync_pcb_from_schematic
from kicad_mcp.pcb.routing import add_zone
from kicad_mcp.sch import schematic as SC

KINDS = {"R": ("Device:R", ["Resistor_SMD:R_0402_1005Metric", "Resistor_SMD:R_0603_1608Metric", "Resistor_SMD:R_0805_2012Metric"]),
         "C": ("Device:C", ["Capacitor_SMD:C_0402_1005Metric", "Capacitor_SMD:C_0805_2012Metric"]),
         "Q": ("Transistor_BJT:MMBT3904", ["Package_TO_SOT_SMD:SOT-23", "Package_TO_SOT_SMD:SOT-23_Handsoldering"]),
         "TP": ("Connector:TestPoint", ["TestPoint:TestPoint_Pad_D1.0mm", "TestPoint:TestPoint_Pad_D1.5mm"])}
PINS = {"R": 2, "C": 2, "Q": 3, "TP": 1}
FLAGS = {"dnp": "(dnp yes)", "bom": "(in_bom no)", "pos": "(in_pos_files no)"}


def _sheet_state(rng, kinds) -> dict:
    """{ref: (footprint, flags, [net or None per pin])}"""
    return {f"{k}{i}": (rng.choice(KINDS[k][1]), sorted(f for f in FLAGS if rng.random() < 0.35),
                        [rng.choice(["A", "B", "VOUT", None]) for _ in range(PINS[k])]) for i, k in enumerate(kinds, 1)}


def _gen(rng):
    kinds = [rng.choice(list(KINDS)) for _ in range(3)]
    return {"before": _sheet_state(rng, kinds), "after": _sheet_state(rng, kinds),
            "placed": [(rng.randrange(100, 160), rng.randrange(60, 100), rng.choice([0, 30, 45, 90, 137.5, 180, 270]),
                        rng.random() < 0.5, rng.random() < 0.5) for _ in kinds]}


def _draw(sch: str, state: dict) -> None:
    Path(sch).write_text('(kicad_sch\n\t(version 20250114)\n\t(generator "t")\n\t(uuid "11111111-1111-4111-8111-111111111111")\n'
                         '\t(paper "A4")\n\t(lib_symbols)\n\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n)\n',
                         encoding="utf-8")
    for i, (ref, (fp, flags, nets)) in enumerate(state.items()):
        SC.add_symbol(sch, KINDS[ref.rstrip("0123456789")][0], 50.8 + 50.8 * i, 50.8, ref=ref, value="1", footprint=fp)
        s = SC.Sch(sch)
        a, e, _ = s.find_units(ref)[0]
        block = s.text[a:e].replace("(dnp no)", "").replace("(in_bom yes)", "", 1)
        block = block.replace("(on_board yes)", "(on_board yes) " + " ".join(FLAGS.get(f) for f in flags), 1)
        s.text = s.text[:a] + block + s.text[e:]
        s.save()
        for n, net in enumerate(nets, 1):
            if net:
                SC.label_pin(sch, f"{ref}.{n}", net, kind="global")


def _parity(board: str) -> list:
    out = Path(board).with_name("drc.json")
    run_cli("pcb", "drc", "--schematic-parity", "--severity-all", "--format", "json", "-o", str(out), board)
    return [(v["type"], v["description"]) for v in json.loads(out.read_text(encoding="utf-8"))["schematic_parity"]]


def test_a_changed_schematic_reaches_a_placed_board(work):
    def run(c):
        shutil.rmtree(work / "p", ignore_errors=True)
        made = create_project(str(work / "p"), "t")
        sch, board = made["schematic"], made["board"]
        _draw(sch, c["before"])
        sync_pcb_from_schematic(sch)
        b = load(board)
        fps = {f.GetReference(): f for f in b.GetFootprints()}
        for ref, (x, y, angle, bottom, locked) in zip(c["before"], c["placed"]):
            fps[ref].SetPosition(pcbnew.VECTOR2I(iu(x), iu(y)))
            if bottom:
                flip(fps[ref])
            fps[ref].SetOrientationDegrees(angle)
            fps[ref].SetLocked(locked)
        save(b, board)
        _draw(sch, c["after"])
        sync_pcb_from_schematic(sch)
        got = {}
        for f in load(board).GetFootprints():
            at = f.GetPosition()
            got[f.GetReference()] = {
                "at": (at.x, at.y), "angle": round(f.GetOrientationDegrees() % 360, 3), "bottom": f.IsFlipped(),
                "locked": f.IsLocked(), "footprint": f.GetFPIDAsString(), "dnp": f.IsDNP(), "bom": f.IsExcludedFromBOM(),
                "pos": f.IsExcludedFromPosFiles(), "nets": {p.GetNumber(): p.GetNetname() for p in f.Pads()}}
        return got, _parity(board)

    def holds(c, r):
        got, parity = r
        assert not parity, parity
        assert set(got) == set(c["after"]), got
        for ref, (x, y, angle, bottom, locked) in zip(c["after"], c["placed"]):
            fp, flags, nets = c["after"][ref]
            g = got[ref]
            assert (g["at"], g["angle"], g["bottom"], g["locked"]) == ((iu(x), iu(y)), angle, bottom, locked), (ref, g)
            assert g["footprint"] == fp, (ref, g)
            # a test point's footprint is itself out of the BOM and the position file: the BOM is the schematic's to say
            assert (g["dnp"], g["bom"], g["pos"]) == ("dnp" in flags, "bom" in flags, "pos" in flags or ref.startswith("TP")), (ref, g)
            for n, net in enumerate(nets, 1):
                is_net = g["nets"][str(n)]
                assert is_net == net if net else is_net == "" or is_net.startswith("unconnected-("), (ref, n, g["nets"])
        return True

    P.postcondition(run, _gen, holds, seeds=range(12))


def test_a_footprint_that_no_library_holds_stops_only_its_own_part(work):
    """Foreign projects often come without a library of theirs (kbd, Pin_Headers), or name a footprint without one: the whole update
    was refused. The part's footprint on the board stays, the others are updated, and the answer names it."""
    p = create_project(str(work / "gone"), "g")
    sch, pcb = p["schematic"], p["board"]
    _draw(sch, {"R1": ("Resistor_SMD:R_0805_2012Metric", [], ["A", "B"]), "R2": ("Resistor_SMD:R_0805_2012Metric", [], ["A", "B"])})
    sync_pcb_from_schematic(sch, pcb)
    SC.add_symbol(sch, "Device:R", 200, 50.8, ref="R3", value="1", footprint="kbd:R_Axial")
    SC.set_symbol_field(sch, "R1", "Footprint", "SW_B3U")
    SC.set_symbol_field(sch, "R2", "Footprint", "Resistor_SMD:R_0402_1005Metric")
    got = sync_pcb_from_schematic(sch, pcb)
    assert got["replaced_footprint"] == ["R2"] and got["added"] == [], got
    assert set(got["footprint_not_found"]) == {"R1", "R3"} and "stays" in got["footprint_not_found"]["R1"] and "not on the board" in got["footprint_not_found"]["R3"], got
    assert {f.GetReference(): str(f.GetFPID().GetLibItemName()) for f in load(pcb).GetFootprints()} == {
        "R1": "R_0805_2012Metric", "R2": "R_0402_1005Metric"}


def test_pins_without_a_pad_are_told(work):
    """A symbol with more pins than its footprint has pads (a maker's USB socket, S2 to S4): KiCad's check tells it, the update said nothing."""
    p = create_project(str(work / "pads"), "g")
    SC.add_symbol(p["schematic"], "Transistor_BJT:MMBT3904", 50.8, 50.8, ref="Q1", footprint="Resistor_SMD:R_0805_2012Metric")
    SC.add_symbol(p["schematic"], "Device:R", 101.6, 50.8, ref="R1", footprint="Resistor_SMD:R_0805_2012Metric")
    for n in (1, 2, 3):
        SC.label_pin(p["schematic"], f"Q1.{n}", f"N{n}")
    assert sync_pcb_from_schematic(p["schematic"])["pins_without_pad"] == {"Q1": ["3"]}


def test_old_tracks_that_no_longer_fit_are_told(work):
    """A keyboard whose schematic had moved on from its board: the update made 106 shorts and said nothing. A net that only has
    another name takes its tracks along, and is not told."""
    p = create_project(str(work / "old"), "g")
    sch, pcb = p["schematic"], p["board"]
    part = "Resistor_SMD:R_0805_2012Metric"
    _draw(sch, {"R1": (part, [], ["A", "B"]), "R2": (part, [], ["A", "B"])})
    assert "old_tracks_join" not in sync_pcb_from_schematic(sch, pcb)
    b = load(pcb)
    for ref, x in (("R1", 100), ("R2", 110)):
        next(f for f in b.GetFootprints() if f.GetReference() == ref).SetPosition(pcbnew.VECTOR2I(iu(x), iu(100)))
    ends = [next(q for q in f.Pads() if q.GetNumber() == "1") for f in sorted(b.GetFootprints(), key=lambda f: f.GetReference())]
    way = [ends[0].GetPosition(), pcbnew.VECTOR2I(iu(104), iu(95)), ends[1].GetPosition()]
    for u, v in zip(way, way[1:]):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(u), t.SetEnd(v), t.SetWidth(iu(0.25)), t.SetLayer(pcbnew.F_Cu), t.SetNet(ends[0].GetNet())
        b.Add(t)
    own = pcbnew.Cast_to_FOOTPRINT(b.GetFootprints()[0].Duplicate(False))      # a part of the board alone, with a stub of its own
    own.SetReference("X1")
    own.SetPosition(pcbnew.VECTOR2I(iu(120), iu(100)))
    b.Add(own)
    for q in own.Pads():
        q.SetNet(ends[0].GetNet())
    stub = pcbnew.PCB_TRACK(b)
    at = own.Pads()[0].GetPosition()
    stub.SetStart(at), stub.SetEnd(at + pcbnew.VECTOR2I(0, iu(3))), stub.SetWidth(iu(0.25)), stub.SetLayer(pcbnew.F_Cu), stub.SetNet(ends[0].GetNet())
    b.Add(stub)
    save(b, pcb)
    add_zone(pcb, "A", "F.Cu", polygon_mm=[[97, 93], [113, 93], [113, 103], [97, 103]])
    _draw(sch, {"R1": (part, [], ["NEW", "B"]), "R2": (part, [], ["NEW", "B"])})
    got = sync_pcb_from_schematic(sch, pcb)
    assert "old_tracks_join" not in got and {x.GetNetname() for x in [*load(pcb).GetTracks(), *load(pcb).Zones()]} == {"NEW"}, got      # (a pour on the old
    # name lay over the net's own tracks as a stranger: 198 clearance errors on a keyboard)
    assert {q.GetNetname() for f in load(pcb).GetFootprints() if f.GetReference() == "X1" for q in f.Pads()} == {"NEW"}
    _draw(sch, {"R1": (part, [], ["A", "B"]), "R2": (part, [], ["B", "A"])})
    assert sync_pcb_from_schematic(sch, pcb)["old_tracks_join"] == [{"A": ["R1.1"], "B": ["R2.1"]}]


def test_parts_with_no_number_yet_are_not_put_on_one_footprint(work):
    """rusEFI's sheet has 25 parts called C?, R?, D?: the update made one footprint of each name, with all their nets on it. KiCad asks for numbers first."""
    p = create_project(str(work / "open"), "g")
    for i in (1, 2):
        SC.add_symbol(p["schematic"], "Device:R", 50.8 * i, 50.8, ref=f"R{i}", footprint="Resistor_SMD:R_0805_2012Metric")
    f = Path(p["schematic"])
    f.write_text(f.read_text(encoding="utf-8").replace('"R2"', '"R?"'), encoding="utf-8")
    was = Path(p["board"]).read_bytes()
    try:
        sync_pcb_from_schematic(p["schematic"])
    except ValueError as e:
        assert "R?" in str(e) and "annotate" in str(e) and Path(p["board"]).read_bytes() == was
    else:
        raise AssertionError("one footprint for all of them")


def test_pads_without_a_pin_are_told(work):
    """An LED of two pins on SOT-23, whose third pad may be its anode, and a chip whose pad for heat the symbol lacks. Catches: taken without a word, here, by
    design_from_netlist and by check_board. Shields and lugs have letters, and are not told."""
    from kicad_mcp.checks import design_check as DC
    from kicad_mcp.design.netlist_design import design_from_netlist
    p = create_project(str(work / "spare"), "g")
    for i, (ref, sym, fp) in enumerate((("D1", "Device:LED", "Package_TO_SOT_SMD:SOT-23"), ("R1", "Device:R", "Resistor_SMD:R_0805_2012Metric"),
                                        ("U1", "Timer:NE555D", "Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm"),
                                        ("J1", "Connector_Generic:Conn_01x02", "Connector_JST:JST_PH_S2B-PH-SM4-TB_1x02-1MP_P2.00mm_Horizontal"))):
        SC.add_symbol(p["schematic"], sym, 50.8 + 50.8 * i, 50.8, ref=ref, footprint=fp)
        SC.label_pin(p["schematic"], f"{ref}.1", "N1")
    got = sync_pcb_from_schematic(p["schematic"])
    assert got["pads_without_pin"] == {"D1": ["3"], "U1": ["9"]} and "datasheet" in got["note"], got
    warned = DC.check_board(p["project"], skip=[s for s in DC._SECTIONS if s != "pcb"])["sections"]["pcb"]["warnings"]
    assert [w.split("'")[0] for w in warned if "joined to nothing" in w] == ["D1", "U1"], warned
    out = design_from_netlist(str(work / "n"), "n", "D1 Device:LED red Package_TO_SOT_SMD:SOT-23\nR1 R 1k 0603\nJ1 Connector_Generic:Conn_01x02 IN "
                              "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical\n+5V: J1.1 R1.1\nA: R1.2 D1.2\nGND: J1.2 D1.1")
    assert out["pcb"]["pads_without_pin"] == {"D1": ["3"]}, out


def test_a_sheets_own_net_and_a_global_one_of_that_name_stay_two(project):
    """The label OUT of the root sheet is /OUT to KiCad, a global label OUT on another sheet is OUT. Catches: the second taken for the first as its name was looked up
    loosely, which joins two nets of the schematic on the board."""
    from kicad_mcp.sch.hierarchy import add_sheet
    sch = project["schematic"]
    sub = str(Path(sch).with_name("sub.kicad_sch"))
    for sheet, ref, kind in ((sch, "R1", "local"), (sub, "R2", "global")):
        if sheet == sub:
            add_sheet(sch, "sub")
        SC.add_symbol(sheet, "Device:R", 50.8, 50.8, ref=ref, footprint=KINDS["R"][1][0])
        SC.label_pin(sheet, f"{ref}.1", "OUT", kind=kind)
        b = load(sync_pcb_from_schematic(sch)["board"])
    nets = {f.GetReference(): f.FindPadByNumber("1").GetNetname() for f in b.GetFootprints()}
    assert nets == {"R1": "/OUT", "R2": "OUT"}
