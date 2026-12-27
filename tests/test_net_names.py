"""A net named the way KiCad shows it reaches the board's net of that name.

A local label VSUPPLY is the board net '/VSUPPLY'; KiCad's own editors show it as VSUPPLY. Copper
drawn with net='VSUPPLY' used to make a second, pad-less net 'VSUPPLY' instead: the track looked
right, joined nothing, and only DRC (if run) would say so. A name that is on no pad still makes
a new net (a zone or track drawn before the schematic exists).
"""
from __future__ import annotations

import pcbnew

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.pcb.board import set_board_outline
from kicad_mcp.design.project import create_project
from kicad_mcp.pcb.routing import add_track, add_via, add_zone
from kicad_mcp.design.sync import sync_pcb_from_schematic

HDR = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"


def _board(work):
    p = create_project(str(work / "nn"), "nn")
    for i, ref in enumerate(("J1", "J2")):
        SC.add_symbol(p["schematic"], "Connector_Generic:Conn_01x02", 40 + 40 * i, 50, ref=ref, value=ref, footprint=HDR)
        SC.label_pin(p["schematic"], f"{ref}.1", "VSUPPLY")
        SC.connect_power(p["schematic"], f"{ref}.2", "GND")
    set_board_outline(p["board"], 100, 95, 70, 40)
    sync_pcb_from_schematic(p["board"])
    return p["board"]


def _nets(pcb):
    b = pcbnew.LoadBoard(pcb)
    return b, {str(k) for k in b.GetNetsByName().keys()}


def test_copper_drawn_on_a_local_label_joins_its_net(work):
    pcb = _board(work)
    _, before = _nets(pcb)
    assert "/VSUPPLY" in before and "VSUPPLY" not in before, before
    add_track(pcb, [[110, 110], [130, 110]], width_mm=0.5, layer="F.Cu", net="VSUPPLY")
    add_via(pcb, 120, 110, net="VSUPPLY")
    add_zone(pcb, "VSUPPLY", layer="B.Cu", polygon_mm=[[105, 100], [135, 100], [135, 105], [105, 105]], fill=False)
    b, after = _nets(pcb)
    assert after == before, ("no new net", after - before)
    assert {t.GetNetname() for t in b.GetTracks()} == {"/VSUPPLY"}
    assert {z.GetNetname() for z in b.Zones()} == {"/VSUPPLY"}


def test_a_name_on_no_pad_still_makes_a_net(work):
    pcb = _board(work)
    add_track(pcb, [[110, 120], [130, 120]], width_mm=0.5, layer="F.Cu", net="SHIELD")
    b, after = _nets(pcb)
    assert "SHIELD" in after and {t.GetNetname() for t in b.GetTracks()} == {"SHIELD"}


def test_a_via_keeps_the_net_it_was_given_even_on_other_copper(work):
    """Catches: a GND stitching via dropped onto a VSUPPLY track came back from the file as a VSUPPLY
    via. KiCad re-nets a non-'free' via from the copper it touches when the board is saved, so the
    short vanished: DRC called it a dangling VSUPPLY via instead of a GND-to-VSUPPLY short. A via
    placed on its own with a net must keep that net (KiCad's own via tool marks such vias free), on
    every tool that places one."""
    from kicad_mcp.pcb.pcb_extra import add_stitching_vias
    from kicad_mcp.pcb.pcb_vias_arcs import add_via_advanced
    pcb = _board(work)
    add_track(pcb, [[110, 110], [150, 110]], width_mm=1.0, layer="F.Cu", net="VSUPPLY")
    add_via(pcb, 120, 110, net="GND")
    add_via_advanced(pcb, 130, 110, net="GND")
    add_zone(pcb, "GND", layer="F.Cu", fill=False)
    add_zone(pcb, "GND", layer="B.Cu", fill=True)
    add_stitching_vias(pcb, net="GND", pitch_mm=5)
    b = pcbnew.LoadBoard(pcb)
    on_track = {round(pcbnew.ToMM(v.GetPosition().x)): v.GetNetname() for v in b.GetTracks()
                if isinstance(v, pcbnew.PCB_VIA) and abs(pcbnew.ToMM(v.GetPosition().y) - 110) < 0.01}
    assert on_track.get(120) == "GND" and on_track.get(130) == "GND", on_track
    assert {v.GetNetname() for v in b.GetTracks() if isinstance(v, pcbnew.PCB_VIA)} == {"GND"}
