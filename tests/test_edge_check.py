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


def test_an_unknown_mouth_is_a_note_that_does_not_fail_and_other_parts_are_not_listed(board):
    place_footprint(board, "Connector_USB:USB_A_Molex_105057_Vertical", "J1", "USB_A", 125, 120)
    place_footprint(board, USB_C, "J2", "USB_C", 115, 120, rotation_deg=45)
    place_footprint(board, "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", "J3", "HDR", 140, 120)
    r = check_edge_connectors(board)
    assert sorted(e["ref"] for e in r["connectors"]) == ["J1", "J2"], r
    assert r["passed"] and len(r["notes"]) == 2 and all("can't be told" in n for n in r["notes"]), r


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
    auto_place wrote, with no courtyard overlap, from several starts. Before, the socket's courtyard
    was kept inside the edge clearance and the mouth ended 1.35 mm inside, with nothing said."""
    from kicad_mcp.app import forget
    from kicad_mcp.layout import auto_place
    place_footprint(board, USB_C, "J1", "USB_C", 125, 120)
    place_footprint(board, MARKED, "J2", "USB3", 125, 110)
    place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 125, 130)
    for seed in (0, 1, 2):
        r = auto_place(board, seed=seed)
        forget()
        assert r["unplaced"] == [] and r["overlaps_after"] == [], r
        e = check_edge_connectors(board)
        assert e["passed"], e["failures"]
        assert {c["ref"]: c["set_back_mm"] <= 0.1 for c in e["connectors"]} == {"J1": True, "J2": True}, e
