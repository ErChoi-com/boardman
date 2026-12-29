"""A pad left to its pour (here GND) that signal copper closes in is routed again together with the nets
that close it in, when the call allowed those nets to be ripped up; copper the caller asked to keep stays.

Why: the pours pass joins pour pads after the signals, and its bridge search only looks for a way
THROUGH the tracks round the pad. On the practice gamepad a full re-route twice left a chip GND pin
walled in by its neighbours' tracks; routing that GND net with the walling nets again fixed it each time.
These tests fail if the rescue goes (pad left open), if it moves copper a ripup='none' call keeps, or if a
rescue that leaves the board worse is kept.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.pcb import board as B, routing as R
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.guided_route import _pr, route_board
from kicad_mcp._copper.pcb.guided import session

PLAN = {"global": {"time_budget_s": 20}}


def _walled(brd: str) -> None:
    """R3.1 (GND) inside a ring of net A drawn too tight for a track or a via; A runs R1.2 to R2.1 through it."""
    for ref, x, y in (("R1", 110, 110), ("R2", 140, 110), ("R3", 125, 120), ("R4", 140, 130)):
        B.place_footprint(brd, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, y)
    R.assign_net(brd, "A", ["R1.2", "R2.1"])
    R.assign_net(brd, "GND", ["R3.1", "R4.1", "R4.2"])
    R.assign_net(brd, "N", ["R3.2"])
    l, r, t, b = 123.235, 124.94, 118.96, 121.04          # 0.215 mm inside the ring round pad 1
    R.add_track(brd, [[110.9125, 110], [l, 110], [l, t]], width_mm=0.25, net="A")
    R.add_track(brd, [[l, t], [r, t], [r, b], [l, b], [l, t]], width_mm=0.25, net="A")
    R.add_track(brd, [[l, 110], [139.0875, 110]], width_mm=0.25, net="A")
    for layer in ("F.Cu", "B.Cu"):
        R.add_zone(brd, "GND", layer)
    R.fill_zones(brd)


def _open(brd: str) -> list:
    return [d["items"] for d in run_drc(brd)["unconnected_details"]]


def test_ripup_none_keeps_the_wall_and_names_it(board):
    """The walls are the caller's copper: no rescue, the A tracks stay byte for byte, the pad is reported."""
    _walled(board)
    before = Path(board).read_bytes()
    r = route_board(board, plan=PLAN)
    assert "pour_rescue" not in r
    assert Path(board).read_bytes() == before
    e = [f for f in r["failed"] if f.get("from") == "R3.1"]
    assert e and e[0]["to"] == "pour" and e[0]["blocked_by"] == ["A"]


def test_the_rescue_routes_the_pad_and_its_walls_again(board):
    """Given the failed run, a run allowed to rip up A (ripup 'all') re-routes GND and A: the pad reaches the
    pour, A is still joined, nothing is left open and DRC has no errors."""
    _walled(board)
    pr = _pr(board)
    first = session.route(pr, PLAN, pour_rescue=False)
    assert any(f.get("from") == "R3.1" for f in first["failed"])
    out = session._rescue_pour_pads(pr, PLAN, first, ripup="all", sel=None)
    assert out["pour_rescue"]["kept"] is True and out["pour_rescue"]["nets"] == ["A", "GND"]
    assert not [f for f in out["failed"] if f.get("from") == "R3.1"]
    assert _open(board) == []
    assert not [d for d in run_drc(board)["details"] if d["severity"] == "error"]


def test_a_rescue_that_does_not_help_or_fails_is_undone(board, monkeypatch):
    """The second run's board is put back byte for byte when it leaves as many open connections, when it
    closes one but adds a DRC error, and when it raises after writing."""
    _walled(board)
    pr = _pr(board)
    first = session.route(pr, PLAN, pour_rescue=False)
    before = Path(board).read_bytes()
    open0, err0 = first["unrouted_after"], first["drc"]["errors"]
    for r2 in ({"written": True, "unrouted_after": open0, "drc": {"errors": err0}, "failed": []},
               {"written": True, "unrouted_after": open0 - 1, "drc": {"errors": err0 + 1}, "failed": []},
               RuntimeError("KiCad went away")):
        def fake(pr_, plan, r2=r2, **kw):
            Path(board).write_bytes(before + b"\n")
            if isinstance(r2, Exception):
                raise r2
            return r2
        monkeypatch.setattr(session, "route", fake)
        out = session._rescue_pour_pads(pr, PLAN, dict(first), ripup="all", sel=None)
        assert out["pour_rescue"]["kept"] is False and out["pour_rescue"]["nets"] == ["A", "GND"]
        assert Path(board).read_bytes() == before
        assert ("why" in out["pour_rescue"]) == isinstance(r2, Exception)


def test_a_dry_run_never_rescues(board):
    """dry_run routes on a scratch copy only: no second run, the file is untouched."""
    _walled(board)
    before = Path(board).read_bytes()
    r = route_board(board, ripup="all", plan=PLAN, dry_run=True)
    assert "pour_rescue" not in r and Path(board).read_bytes() == before


def test_nets_the_call_did_not_name_are_not_ripped(board):
    """ripup='nets' naming only GND: A is the caller's to keep, so no rescue is tried."""
    _walled(board)
    pr = _pr(board)
    first = session.route(pr, PLAN, pour_rescue=False)
    before = Path(board).read_bytes()
    out = session._rescue_pour_pads(pr, PLAN, first, ripup="nets", sel={"GND"})
    assert "pour_rescue" not in out and Path(board).read_bytes() == before


def test_a_pad_far_from_its_small_pour_is_joined(board):
    """The search for a way to a pour looked at 30 mm at most, with both ends outside of it: a battery board's supply plugs, 60 mm from the
    regulators whose pour they belong to, stayed open."""
    for ref, x, y in (("R1", 104, 104), ("R2", 144, 134), ("R3", 144, 137)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, y)
    R.assign_net(board, "V", ["R1.1", "R2.1", "R3.1"])
    R.add_zone(board, "V", "F.Cu", polygon_mm=[[141, 132], [144.5, 132], [144.5, 138.5], [141, 138.5]])
    r = route_board(board, plan=PLAN)
    assert not r["failed"] and _open(board) == [] and not r["drc"]["errors"], r


def test_a_track_stays_though_it_costs_a_ground_pad_a_spoke(board):
    """The only way past a ground pad runs over one of the two spokes it has: KiCad asks for two and calls one an error.
    The finished track was taken off again for that, and an open connection is worse than a pad with one spoke."""
    import pcbnew as P
    from kicad_mcp.app import forget, iu, load, save
    for ref, x in (("R1", 110), ("R2", 140)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, 120)
    for ref, x, y in (("TP1", 125, 120), ("TP2", 125, 135)):
        B.place_footprint(board, "TestPoint:TestPoint_THTPad_1.5x1.5mm_Drill0.7mm", ref, "GND", x, y)
    R.assign_net(board, "A", ["R1.2", "R2.1"])
    R.assign_net(board, "GND", ["TP1.1", "TP2.1"])
    R.add_zone(board, "GND", "F.Cu")
    b = load(board)

    def area(x0, y0, x1, y1, pour):
        z = P.ZONE(b)
        z.SetIsRuleArea(True)
        z.SetDoNotAllowTracks(True)
        z.SetDoNotAllowVias(True)
        z.SetDoNotAllowZoneFills(not pour)
        z.SetDoNotAllowPads(False)
        z.SetLayer(P.F_Cu)
        z.Outline().NewOutline()
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
            z.Outline().Append(iu(x), iu(y))
        z.thisown = False
        b.Add(z)
    area(122, 119, 124.3, 121, False)       # nothing on either side of the pad: it has a spoke up and one down
    area(125.7, 119, 128, 121, False)
    area(100.5, 101, 149.5, 118.6, True)     # and the track has to pass right above or below it
    area(100.5, 121.4, 149.5, 139, True)
    save(b, board)
    forget(board)
    r = route_board(board, plan={"global": {"time_budget_s": 20, "layers": ["F.Cu"]}})
    assert r["failed"] == [] and "removed_after_drc" not in r, r["failed"]
    d = run_drc(board)
    assert d["unconnected"] == 0 and {v["type"] for v in d["details"] if v["severity"] == "error"} == {"starved_thermal"}


def test_a_track_keeps_out_of_a_buttons_bare_contacts(board):
    """A part's own mask opening (the bare contacts of a button) is for the nets of its pads. The router didn't know of it and
    laid other nets' tracks bare across it, had them refused by KiCad and laid again, until one stayed open. Its own two
    nets lie bare side by side before any track comes: that is no reason to refuse theirs."""
    import pcbnew as P
    from kicad_mcp.app import forget, iu, load, save
    for ref, x in (("R1", 110), ("R2", 140)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, 120)
    B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "SW1", "button", 125, 116)
    R.assign_net(board, "A", ["R1.2", "R2.1"])
    R.assign_net(board, "KEY", ["SW1.1", "R1.1"])
    R.assign_net(board, "COM", ["SW1.2", "R2.2"])
    b = load(board)
    sw = b.FindFootprintByReference("SW1")
    for x0, y0, x1, y1 in ((121, 114, 129, 124),):
        g = P.PCB_SHAPE(sw, P.SHAPE_T_RECT)
        g.SetStart(P.VECTOR2I(iu(x0), iu(y0)))
        g.SetEnd(P.VECTOR2I(iu(x1), iu(y1)))
        g.SetFilled(True)
        g.SetLayer(P.F_Mask)
        g.thisown = False
        sw.Add(g)
    save(b, board)
    forget(board)
    assert "solder_mask_bridge" in {v["type"] for v in run_drc(board)["details"]}
    r = route_board(board, plan={"global": {"time_budget_s": 20, "layers": ["F.Cu"]}})
    assert r["failed"] == [] and "gave_way" not in r, r
    ends = [p for t in load(board).GetTracks() if t.GetNetname() == "A" for p in (t.GetStart(), t.GetEnd())]
    assert not [p for p in ends if iu(121) < p.x < iu(129) and iu(114) < p.y < iu(124)] and max(p.y for p in ends) > iu(124)
