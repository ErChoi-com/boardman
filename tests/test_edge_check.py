"""check_edge_connectors: a socket a cable plugs into must have its mouth on the board edge."""
import pytest

from kicad_mcp.board import move_footprint, place_footprint
from kicad_mcp.edge_check import check_edge_connectors

USB_C = "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12"   # no "PCB Edge" marker: mouth from its pads
MARKED = "Connector_USB:USB3_Micro-B_Connfly_DS1104-01"        # "PCB Edge" text 2.65 mm in front of its origin
# the board fixture: x 100..150, y 100..140. HRO body 3.65 mm from its origin to the mouth
SIDES = {-90: ("left", (100 + 3.65 + 2, 120), (-2, 0)), 90: ("right", (150 - 3.65 - 2, 120), (2, 0)),
         180: ("top", (125, 100 + 3.65 + 2), (0, -2)), 0: ("bottom", (125, 140 - 3.65 - 2), (0, 2))}


def _row(r, ref):
    return next(e for e in r["connectors"] if e["ref"] == ref)


def test_a_set_back_mouth_fails_with_the_move_that_makes_it_flush(board):
    for i, (rot, (side, (x, y), move)) in enumerate(SIDES.items()):   # one socket per side
        place_footprint(board, USB_C, f"J{i + 1}", "USB_C", x, y, rotation_deg=rot)
    r = check_edge_connectors(board)
    assert not r["passed"] and len(r["failures"]) == 4, r
    for i, (rot, (side, _, move)) in enumerate(SIDES.items()):
        ref = f"J{i + 1}"
        e = _row(r, ref)
        assert e["faces"] == side and e["set_back_mm"] == pytest.approx(2, abs=1e-3), (rot, e)
        assert e["move_mm"] == pytest.approx(list(move), abs=1e-3), (rot, e)
        assert any(f.startswith(ref + " ") and side in f and "fit_edge_connector" in f for f in r["failures"]), \
            (rot, r["failures"])
        assert e["marked"] is False
        move_footprint(board, ref, *e["move_mm"], relative=True)
    r = check_edge_connectors(board)
    assert r["passed"] and r["failures"] == [], r
    assert all(e["set_back_mm"] == pytest.approx(0, abs=1e-3) for e in r["connectors"]), r


def test_flush_within_a_tenth_passes_and_past_the_edge_passes(board):
    place_footprint(board, USB_C, "J1", "USB_C", 100 + 3.65 + 0.09, 115, rotation_deg=-90)
    place_footprint(board, USB_C, "J2", "USB_C", 100 + 3.65 - 0.5, 128, rotation_deg=-90)
    r = check_edge_connectors(board)
    assert r["passed"], r
    assert _row(r, "J1")["set_back_mm"] == pytest.approx(0.09, abs=1e-3)
    assert _row(r, "J2")["set_back_mm"] == pytest.approx(-0.5, abs=1e-3)
    move_footprint(board, "J1", 0.02, 0, relative=True)   # 0.11 mm in: just past the tolerance
    assert not check_edge_connectors(board)["passed"]


def test_the_library_edge_marker_sets_the_mouth(board):
    place_footprint(board, MARKED, "J1", "USB3", 125, 140 - 2.65, rotation_deg=0)   # marker on the bottom edge
    place_footprint(board, MARKED, "J2", "USB3", 100 + 2.65 + 1, 120, rotation_deg=-90)
    r = check_edge_connectors(board)
    assert _row(r, "J1")["faces"] == "bottom" and _row(r, "J1")["set_back_mm"] == pytest.approx(0, abs=1e-3), r
    assert _row(r, "J2")["faces"] == "left" and _row(r, "J2")["set_back_mm"] == pytest.approx(1, abs=1e-3), r
    assert [f for f in r["failures"] if f.startswith("J2")] and not [f for f in r["failures"] if f.startswith("J1")]
    assert _row(r, "J1")["marked"] is True and "fit_edge_connector" not in r["failures"][0], r


def test_a_bottom_side_socket_is_judged_on_its_own_body(board):
    place_footprint(board, USB_C, "J1", "USB_C", 125, 140 - 3.65 - 1, rotation_deg=0, side="bottom")
    e = _row(check_edge_connectors(board), "J1")
    assert e["faces"] == "bottom" and e["set_back_mm"] == pytest.approx(1, abs=1e-3), e


def test_a_mouth_that_cant_be_told_is_not_checked_and_other_parts_are_not_listed(board):
    """A barrel jack in the middle of the board, whose footprint doesn't tell its mouth, and a socket at 45 degrees: neither
    passes nor fails. Catches: a board nobody can plug into passing with only a note."""
    place_footprint(board, "Connector_BarrelJack:BarrelJack_Horizontal", "J1", "DC", 125, 120)
    place_footprint(board, USB_C, "J2", "USB_C", 115, 130, rotation_deg=45)
    place_footprint(board, "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", "J3", "HDR", 140, 120)
    r = check_edge_connectors(board)
    assert sorted(e["ref"] for e in r["connectors"]) == ["J1", "J2"], r
    assert r["passed"] is None and not r["failures"] and not r["notes"], r
    assert sorted(n.split()[0] for n in r["not_checked"]) == ["J1", "J2"] and all("not checked" in n for n in r["not_checked"]), r
    place_footprint(board, USB_C, "J4", "USB_C", 140, 130, rotation_deg=0)      # a mouth that is wrong fails all the same
    r = check_edge_connectors(board)
    assert r["passed"] is False and len(r["failures"]) == 1 and len(r["not_checked"]) == 2, r


def test_a_socket_plugged_from_above_needs_no_edge(board):
    """By the footprint's name, or by the library's description where the name doesn't say. Catches: good boards told
    that something was not checked."""
    place_footprint(board, "Connector_USB:USB_A_Molex_105057_Vertical", "J1", "USB_A", 125, 120)
    place_footprint(board, "Connector_USB:USB_C_Receptacle_GCT_USB4115-03-C", "J2", "USB_C", 110, 120, rotation_deg=30)
    r = check_edge_connectors(board)
    assert r["passed"] is True and not r.get("not_checked") and len(r["notes"]) == 2, r


def test_a_board_with_no_outline_fails_a_socket_that_faces_no_edge(project):
    place_footprint(project["board"], USB_C, "J1", "USB_C", 120, 120, rotation_deg=-90)
    r = check_edge_connectors(project["board"])
    assert not r["passed"] and "no board edge lies left" in r["failures"][0], r


def test_a_project_copy_of_a_library_socket_is_still_checked(board):
    """A USB-C socket whose footprint was copied into a project library (another library name, no
    "PCB Edge" marker) is judged like the library's own: set back 2 mm, it fails. Catches: only
    KiCad's library names counted, so a project copy slips through unchecked."""
    import pcbnew
    from kicad_mcp import app
    side, at, _ = SIDES[0]
    place_footprint(board, USB_C, "J1", "USB_C", *at)
    b = app.load(board)
    fp = app.find_fp(b, "J1")
    fp.SetFPID(pcbnew.LIB_ID("myproj", fp.GetFPID().GetLibItemName().wx_str()))
    app.save(b, board)
    r = check_edge_connectors(board)
    e = _row(r, "J1")
    assert e["footprint"].startswith("myproj:") and e["faces"] == side, e
    assert not r["passed"] and e["set_back_mm"] == pytest.approx(2, abs=1e-3), r


def test_auto_place_puts_a_socket_with_no_edge_marker_on_the_edge(board):
    """auto_place seats an edge socket whose footprint has no "PCB Edge" marker (HRO's USB-C) with
    its mouth flush on the board edge, as it does a marked one: check_edge_connectors passes on what
    auto_place wrote, with no courtyard overlap, from three different starting spots. Before, the
    socket's courtyard was kept inside the edge clearance and the mouth ended 1.35 mm inside, with
    nothing said."""
    from kicad_mcp.app import forget
    from kicad_mcp.layout import auto_place
    place_footprint(board, USB_C, "J1", "USB_C", 125, 120)
    place_footprint(board, MARKED, "J2", "USB3", 125, 110)
    place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 125, 130)
    for seed, (x, y, rot) in enumerate(((125, 120, 0), (110, 132, 90), (140, 108, 180))):
        move_footprint(board, "J1", x, y)
        r = auto_place(board, seed=seed)
        forget()
        assert r["unplaced"] == [] and r["overlaps_after"] == [], r
        e = check_edge_connectors(board)
        assert e["passed"], e["failures"]
        assert _row(e, "J1")["set_back_mm"] == pytest.approx(0, abs=0.1), e   # flush, not past the edge
        assert _row(e, "J2")["set_back_mm"] <= 0.1, e


def test_a_socket_too_long_for_its_first_edge_is_seated_on_another(project):
    """On a board 60 x 11.5 mm the HRO socket does not fit the short left edge: auto_place puts its
    mouth flush on an edge it does fit. Catches: a socket with an edge point skipping the other
    edges and ending inside the board (1.85 mm inside the top edge here)."""
    from kicad_mcp.app import forget
    from kicad_mcp.board import set_board_outline
    from kicad_mcp.layout import auto_place
    b = project["board"]
    set_board_outline(b, 100, 100, 60, 11.5)
    place_footprint(b, USB_C, "J1", "USB_C", 130, 105)
    r = auto_place(b, seed=0)
    forget()
    assert r["unplaced"] == [], r
    e = check_edge_connectors(b)
    assert e["passed"] and _row(e, "J1")["set_back_mm"] == pytest.approx(0, abs=0.1), e


def test_a_vertical_socket_is_not_seated_on_an_edge(board):
    """A vertical RJ45 takes its plug from above: it needs no edge (a note, not a failure),
    and auto_place keeps it inside the edge clearance like any part. Catches: its pads sitting at one
    end of the body being read as a side-entry socket."""
    from kicad_mcp.app import forget, load
    from kicad_mcp.courtyard import courtyard_bbox_mm
    from kicad_mcp.layout import auto_place
    place_footprint(board, "Connector_RJ:RJ45_Molex_0855135013_Vertical", "J1", "RJ45", 125, 120)
    r = check_edge_connectors(board)
    assert r["passed"] and any(n.startswith("J1:") for n in r["notes"]), r
    auto_place(board, seed=0)
    forget()
    cy = courtyard_bbox_mm(load(board).FindFootprintByReference("J1"))[0]
    forget()
    assert cy[0] >= 100.5 - 1e-6 and cy[1] >= 100.5 - 1e-6 and cy[2] <= 149.5 + 1e-6 and cy[3] <= 139.5 + 1e-6, cy


def test_a_socket_hanging_off_the_board_is_reported(board):
    """layout_report lists an edge socket whose body is over the outline while its mouth is inside
    the board (it only overhangs where its mouth is). Catches: any part with an edge point excused."""
    from kicad_mcp.app import forget
    from kicad_mcp.layout import layout_report
    place_footprint(board, USB_C, "J1", "USB_C", 125, 139, rotation_deg=180)   # mouth faces up, body over the bottom edge
    forget()
    assert layout_report(board)["outside_outline"] == ["J1"]
    move_footprint(board, "J1", 125, 100 + 3.65)
    forget()
    assert layout_report(board)["outside_outline"] == []   # mouth on the top edge: where it belongs
    # the same on the bottom side, where the footprint is mirrored: flush on each edge is not "outside"
    for i, rot in enumerate((0, 90, 180, 270)):
        ref = f"JB{i}"
        place_footprint(board, USB_C, ref, "USB_C", 125, 120, rotation_deg=rot, side="bottom")
        e = _row(check_edge_connectors(board), ref)
        move_footprint(board, ref, *e["move_mm"], relative=True)
        forget()
        assert _row(check_edge_connectors(board), ref)["set_back_mm"] == pytest.approx(0, abs=1e-3), rot
        assert layout_report(board)["outside_outline"] == [], (rot, e["faces"])
        move_footprint(board, ref, 125, 120)   # back inside, out of the next one's way
        forget()

def test_layout_report_judges_courtyard_overlap_on_the_shapes_as_drc_does(board):
    """A 0603 tucked into the corner a SOT-23-5's stepped courtyard leaves free: the two boxes
    overlap by 0.02 mm, the courtyards do not, KiCad's DRC reports no courtyards_overlap, and neither
    does layout_report (it did, from the boxes: the gamepad example's C11 / U2). Pushed 0.5 mm
    further in, both report it."""
    from kicad_mcp.app import forget
    from kicad_mcp.cli_tools import run_drc
    from kicad_mcp.layout import layout_report
    place_footprint(board, "Package_TO_SOT_SMD:SOT-23-5", "U2", "LDO", 131.0, 121.5)
    place_footprint(board, "Capacitor_SMD:C_0603_1608Metric", "C11", "1u", 134.6, 120.3)

    def both():
        forget()
        drc = {v.get("type") for v in run_drc(board, max_items=200)["details"]}
        forget()
        return layout_report(board)["overlaps"], "courtyards_overlap" in drc
    assert both() == ([], False)
    move_footprint(board, "C11", -0.5, 1.0, relative=True)
    assert both() == ([["C11", "U2"]], True)


def test_layout_report_finds_an_overlap_under_a_repeated_reference(board):
    """Two mounting holes both named REF**, one of them under R1: the overlap is reported every time,
    as DRC reports it, whichever of the two holes KiCad lists first. Catches: one footprint kept per
    reference, so the pair was judged on the wrong hole at random."""
    from kicad_mcp.app import forget, load
    from kicad_mcp.cli_tools import run_drc
    from kicad_mcp.layout import layout_report
    place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 120, 120)
    for i, (x, y) in enumerate(((110, 110), (120.5, 120))):
        place_footprint(board, "MountingHole:MountingHole_3.2mm_M3", f"H{i}", "M3", x, y)
    forget()
    b = load(board)
    for fp in b.GetFootprints():
        if fp.GetReference().startswith("H"):
            fp.SetReference("REF**")
    b.Save(board)
    forget()
    assert "courtyards_overlap" in {v.get("type") for v in run_drc(board, max_items=200)["details"]}
    for _ in range(4):
        forget()
        assert ["R1", "REF**"] in [sorted(p) for p in layout_report(board)["overlaps"]]


def test_auto_place_says_what_to_check_on_each_edge_socket(board):
    """auto_place's answer names, under edge_sockets, a socket seated flush from its body because its
    footprint has no "PCB Edge" marker (the overhang is the datasheet's to give), says nothing about a
    marked one, and names a socket that fitted no edge and ended inside the board with the move that
    seats it. Catches: applied true and unplaced [] with the mouth 20 mm inside and nothing said."""
    from kicad_mcp.app import forget
    from kicad_mcp.layout import auto_place
    place_footprint(board, USB_C, "J1", "USB_C", 125, 120)
    place_footprint(board, MARKED, "J2", "USB3", 125, 110)
    r = auto_place(board, seed=0)
    forget()
    notes = r["edge_sockets"]
    assert len(notes) == 1 and notes[0].startswith("J1:") and "overhang" in notes[0] and "datasheet" in notes[0], notes
    assert r["overlaps_after"] == []
    # keep-outs along all four edges: no edge takes it
    ko = [[100, 100, 150, 104], [100, 136, 150, 140], [100, 100, 104, 140], [146, 100, 150, 140]]
    r = auto_place(board, seed=0, constraints={"keepouts": ko})
    forget()
    e = {c["ref"]: c for c in check_edge_connectors(board)["connectors"]}
    inside = sorted(ref for ref, c in e.items() if c.get("set_back_mm", 0) > 0.1)
    assert inside, e   # the case exists: at least one socket could not reach an edge
    for ref in inside:
        note = next((n for n in r["edge_sockets"] if n.startswith(ref + ":")), None)
        assert note and "inside the board edge" in note and str(e[ref]["move_mm"]) in note, (ref, r["edge_sockets"])
        assert "it fitted no edge" in note, note
    # a socket the caller keeps where it is, inside the board or past the edge: said as it is
    move_footprint(board, "J1", 125, 120, )
    forget()
    r = auto_place(board, seed=0, keep=["J1"])
    forget()
    note = next(n for n in r["edge_sockets"] if n.startswith("J1:"))
    assert "auto_place did not move it" in note and "fitted no edge" not in note, note
    e = _row(check_edge_connectors(board), "J1")
    move_footprint(board, "J1", e["move_mm"][0] * 1.2, e["move_mm"][1] * 1.2, relative=True)   # well past the edge
    forget()
    r = auto_place(board, seed=0, keep=["J1"])
    forget()
    assert not any(n.startswith("J1:") for n in r["edge_sockets"]), r["edge_sockets"]   # not "flush", not "inside"
