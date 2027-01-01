"""A name that isn't there is said to be missing, with the names nearest to it, never answered with nothing.

Why: a search for a part one digit off gave [], which read as 'KiCad has no such part', and 'deleted 0 tracks' for a
misspelt net read as if it had none.
"""
from __future__ import annotations


def test_a_search_with_no_match_says_what_is_near():
    """[] read as 'KiCad has no such part'; a name one digit off now comes with its neighbours."""
    from kicad_mcp.pcb.board import search_footprints
    from kicad_mcp.sch.schematic import search_symbols
    for find, query, want in ((search_symbols, "TPS54331", "TPS5430"), (search_footprints, "LQFP48 7x7", "LQFP-48_7x7mm")):
        try:
            find(query)
        except ValueError as e:
            assert want in str(e)
        else:
            raise AssertionError(f"{query} matched")


def test_the_library_asked_for_comes_first_among_the_near_names():
    from kicad_mcp.sch.schematic import near_symbols
    near = near_symbols("Conn_01x03_Pins", "Connector_Generic")
    assert near[0] == "Connector_Generic:Conn_01x03" and any(n.startswith("Connector:") for n in near[1:]), near


def test_a_net_the_board_does_not_have_is_an_error_not_nothing(board):
    """list, delete and modify used to answer 'none' for a misspelt net. KiCad's '/SDA' answers to SDA too."""
    from kicad_mcp.pcb import board as B, pcb_extra as X, routing as R
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    R.assign_net(board, "/SDA", ["R1.1"])
    R.add_track(board, [[110, 115], [120, 115]], net="/SDA")
    assert len(R.list_tracks(board, "SDA")) == len(R.list_tracks(board, "/SDA")) == 1
    for act in (R.list_tracks, R.delete_tracks, X.delete_zones, lambda b, n: X.modify_tracks(b, n, width_mm=0.5)):
        try:
            act(board, "SDAA")
        except ValueError as e:
            assert "no net 'SDAA'" in str(e) and "/SDA" in str(e)
        else:
            raise AssertionError(act)
    assert len(R.list_tracks(board)) == 1 and R.delete_tracks(board, "SDA") == "Deleted 1 tracks/vias"
