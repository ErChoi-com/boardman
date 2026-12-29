"""route_board lays power nets as wide as the currents in the intent need, before anyone has to ask.

Why: a 1.8 A buck came out with 0.2 mm tracks and a motor driver with 0.15 mm ones, which check_copper then failed.
These tests fail if a net whose current is stated keeps its class width, if a driver's outputs are forgotten, if a
signal is widened, or if a width the caller gave is overruled.
"""
from __future__ import annotations

import json

import pcbnew

from conftest import unconnected
from kicad_mcp.app import forget, load, save
from kicad_mcp.pcb.guided_route import _with_current_widths
from kicad_mcp.design.netlist_design import design_from_netlist
from kicad_mcp.checks.power_widths import needed_widths, width_beside_pin

NET = """J1 Connector_Generic:Conn_01x02 IN Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical
J2 Connector_Generic:Conn_01x04 MOTORS Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical
J3 Connector_Generic:Conn_01x04 CTRL Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical
U1 Driver_Motor:DRV8833PWP DRV8833PWP -
C1 C 10u 0805
C2 C 2.2u 0603
C3 C 10n 0603
R1 R 200m 1206
R2 R 10k 0603
VMOT: J1.1 U1.VM C1.1 C3.1
GND: J1.2 U1.GND C1.2 C2.2 R1.2
VINT: U1.VINT C2.1 R2.1
SLP: U1.SLEEP R2.2
VCP: U1.VCP C3.2
SENSE: U1.AISEN U1.BISEN R1.1
MA1: U1.AOUT1 J2.1
MA2: U1.AOUT2 J2.2
MB1: U1.BOUT1 J2.3
MB2: U1.BOUT2 J2.4
IN1: U1.AIN1 J3.1
IN2: U1.AIN2 J3.2
IN3: U1.BIN1 J3.3
IN4: U1.BIN2 J3.4
NC: U1.FAULT
"""
RAIL = {"rails": {"VMOT": {"nom": 6, "min": 5, "max": 9}}}


def _board(work, intent) -> str:
    design_from_netlist(str(work / "m"), "m", NET + "intent " + json.dumps(intent))
    return str(work / "m" / "m.kicad_pcb")


def test_the_supply_the_outputs_and_the_sense_line_get_the_loads_width(work):
    """1.5 A at 10 C over ambient on 1 oz outer copper needs about 0.53 mm (IPC-2221): each net it can flow in."""
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 1.5}})
    w = {n.lstrip("/"): v for n, v in needed_widths(pcb).items()}
    assert set(w) == {"VMOT", "MA1", "MA2", "MB1", "MB2", "SENSE"}, w
    assert all(0.5 <= v["width_mm"] <= 0.7 and v["amps"] == 1.5 for v in w.values()), w
    # a width the caller gives stands, by name or by pattern; the rest are added beside it
    plan, said = _with_current_widths(pcb, {"nets": {"*MA?": {"width": 0.3}, "/SENSE": {"priority": 2}}})
    named = {n.lstrip("/"): f for n, f in plan["nets"].items()}
    assert named["*MA?"] == {"width": 0.3} and "width" not in named["MA1"] and named["SENSE"]["priority"] == 2
    assert named["SENSE"]["width"] == w["SENSE"]["width_mm"] and "/MB1" in said["widths_for_current"]


def test_a_net_that_ends_at_a_thinner_pin_gets_enough_copper_to_keep_the_pins_stretch_cool(work):
    """The driver's pads are 0.45 mm. At 2 A the 0.82 mm of a long track leaves the stretch at the pad too warm, so the
    track is wider; what the check makes of such a track is the measure. A net with no thin pin keeps its 0.82 mm, and
    what no copper beside it can cool gets no more either."""
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 2.0}})
    w = {n.lstrip("/"): v for n, v in needed_widths(pcb).items()}
    assert w["VMOT"]["for_pin"] == "U1.12" and 0.9 < w["VMOT"]["width_mm"] < 1.3, w["VMOT"]
    how = {"pin_mm": 0.45, "neck_mm": 1.5, "copper_mm": 0.035, "rise": 10.0, "rho": 2.1e-8}
    widths = [width_beside_pin(a, 0.45, **how) for a in (0.5, 1.4, 1.8, 2.2, 2.6)]
    assert widths[0] == 0.45 and widths == sorted(widths), widths
    assert width_beside_pin(2.7, 1.2, **how) is None        # over twice what IPC-2221 gives 0.45 mm
    assert width_beside_pin(2.0, 0.8, **{**how, "neck_mm": 40.0}) is None
    b = load(pcb)
    for p in b.FindFootprintByReference("U1").Pads():
        p.SetSize(pcbnew.VECTOR2I(1_000_000, 1_000_000))
    save(b, pcb)
    plain = {n.lstrip("/"): v for n, v in needed_widths(pcb).items()}["VMOT"]
    assert "for_pin" not in plain and 0.78 <= plain["width_mm"] <= 0.84, plain


def test_a_width_or_priority_the_caller_gave_stands_however_the_net_was_named(work):
    """The router takes SENSE for /SENSE and a pattern for either: so does this, or the caller's 0.4 mm became 0.6."""
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 1.5}})
    for name in ("SENSE", "/SENSE", "SEN*", "/SEN*"):
        plan, _ = _with_current_widths(pcb, {"nets": {name: {"width": 0.4}}})
        assert not any("width" in f for n, f in plan["nets"].items() if n != name and "SENSE" in n), name
    plan, _ = _with_current_widths(pcb, {"nets": {"*": {"priority": 90}}})
    assert "priority" not in plan["nets"]["/MA1"] and plan["nets"]["/MA1"]["width"] > 0.5
    plan, _ = _with_current_widths(pcb, None)
    assert plan["nets"]["/MA1"]["priority"] > 50        # ahead of the signals


def test_a_thin_stretch_grows_where_there_is_room_and_only_there(board):
    """A 0.15 mm track passes a gap between two others: as wide as asked on both sides of it, thinner in it, DRC clean;
    a track that isn't this run's is left alone."""
    from kicad_mcp.pcb import board as B, routing as R
    from kicad_mcp.checks.cli_tools import run_drc
    from kicad_mcp.checks.power_widths import widen
    for ref, x in (("R1", 105), ("R2", 145)):
        B.place_footprint(board, "Resistor_SMD:R_1206_3216Metric", ref, "1", x, 120)
    R.assign_net(board, "P", ["R1.2", "R2.1"])
    R.assign_net(board, "X", ["R1.1", "R2.2"])
    a, z = (load(board).FindFootprintByReference(r).FindPadByNumber(n).GetPosition().x / 1e6 for r, n in (("R1", "2"), ("R2", "1")))
    for y in (119.4, 120.6):
        R.add_track(board, [[122, y], [128, y]], width_mm=0.2, net="X")
    R.add_track(board, [[a, 120], [z, 120]], width_mm=0.15, net="P")
    R.add_track(board, [[110, 135], [120, 135]], width_mm=0.15, net="P")
    mine = {t.m_Uuid.AsString() for t in load(board).GetTracks() if t.GetNetname() == "P" and t.GetStart().y == 120000000}
    assert widen(board, {"P": 1.0}, mine) >= 3
    forget(board)
    ts = [t for t in load(board).GetTracks() if t.GetNetname() == "P"]
    at = lambda x: next(t.GetWidth() / 1e6 for t in ts if t.GetStart().y == 120000000 and  # noqa: E731
                        min(t.GetStart().x, t.GetEnd().x) <= x * 1e6 <= max(t.GetStart().x, t.GetEnd().x))
    assert at(115) == at(135) == 1.0 and 0.5 <= at(125) <= 0.6
    assert [t.GetWidth() for t in ts if t.GetStart().y == 135000000] == [150000]
    assert not [d for d in run_drc(board, max_items=None)["details"] if d["severity"] == "error" and d["type"] == "clearance"]


def test_widening_that_makes_an_error_is_undone(board, monkeypatch):
    from pathlib import Path
    from kicad_mcp.pcb import board as B, guided_route as G, routing as R
    from kicad_mcp.checks import power_widths as W
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1", 140, 130)
    R.assign_net(board, "P", ["R1.1"])
    R.assign_net(board, "X", ["R1.2"])
    R.add_track(board, [[110, 110], [120, 110]], width_mm=0.2, net="P")
    R.add_track(board, [[110, 110.6], [120, 110.6]], width_mm=0.2, net="X")
    was = Path(board).read_bytes()

    def too_wide(path, need, mine):
        b = load(path)
        for t in b.GetTracks():
            t.SetWidth(500000)
        from kicad_mcp.app import save
        save(b, path)
        return 1
    monkeypatch.setattr(W, "widen", too_wide)
    assert G._widened(board, set(), {"P": {"amps": 1, "width_mm": 1.0}}) == 0 and Path(board).read_bytes() == was


def test_no_loads_no_widths(work):
    """With no current stated nothing is known: the net classes decide, and the plan is passed on untouched."""
    pcb = _board(work, RAIL)
    assert needed_widths(pcb) == {} and _with_current_widths(pcb, {"global": {"grid": 0.1}}) == ({"global": {"grid": 0.1}}, {})


def test_the_routed_board_has_them(work):
    """The tracks themselves, not only the plan: most of each motor line's length is at the width it needs."""
    from kicad_mcp.pcb.board import set_board_outline
    from kicad_mcp.pcb.guided_route import route_board
    from kicad_mcp.pcb.layout import auto_place
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 1.5}})
    set_board_outline(pcb, 100, 100, 40, 30)
    auto_place(pcb, seed=1, effort=0.3)
    r = route_board(pcb, plan={"global": {"time_budget_s": 30}})
    assert "/MA1" in r["widths_for_current"]
    forget(pcb)
    for net in ("/MA1", "/MB2"):
        ts = [t for t in load(pcb).GetTracks() if t.GetNetname() == net and t.Type() != pcbnew.PCB_VIA_T]
        wide = sum(t.GetLength() for t in ts if t.GetWidth() >= 500000)
        assert ts and wide > 0.5 * sum(t.GetLength() for t in ts), net


def test_route_board_widens_what_it_routed(board, monkeypatch):
    """The step is part of route_board: it gets the widths and only this run's tracks."""
    from kicad_mcp.pcb import board as B, guided_route as G, routing as R
    from kicad_mcp.checks import power_widths as W
    for ref, x in (("R1", 110), ("R2", 130)):
        B.place_footprint(board, "Resistor_SMD:R_1206_3216Metric", ref, "1", x, 120)
    R.assign_net(board, "P", ["R1.2", "R2.1"])
    R.add_track(board, [[110, 135], [120, 135]], width_mm=0.2, net="P")
    old = {t.m_Uuid.AsString() for t in load(board).GetTracks()}
    seen = []
    monkeypatch.setattr(W, "needed_widths", lambda p: {"P": {"amps": 2, "width_mm": 0.9}})
    monkeypatch.setattr(W, "widen", lambda p, need, mine: seen.append((need, mine)) or 0)
    G.route_board(board, plan={"global": {"time_budget_s": 10}})
    assert seen and seen[0][0] == {"P": 0.9} and seen[0][1] and not seen[0][1] & old


def test_a_regulators_output_is_not_taken_for_its_inputs_load(work):
    """2 A stated on VIN and nothing on +3V3: the regulator passes on what +3V3 draws, which nobody has said."""
    net = ("U1 Regulator_Linear:AMS1117-3.3 AMS1117-3.3\nJ1-J2 Connector_Generic:Conn_01x02 x "
           "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical\nVIN: J1.1 U1.VI\nGND: J1.2 J2.2 U1.GND\n"
           '+3V3: U1.VO J2.1\nintent {"rails": {"VIN": {"nom": 5}, "+3V3": {"nom": 3.3}}, "loads": {"VIN": 2}}\n')
    design_from_netlist(str(work / "r"), "r", net)
    got = {n.lstrip("/") for n in needed_widths(str(work / "r" / "r.kicad_pcb"))}
    assert "VIN" in got and "+3V3" not in got


def test_power_is_routed_first_at_full_width(work, monkeypatch):
    """While the board is empty, at its width or not at all; signals and ground vias come after, and in the main run it may
    not go thinner either, but where it leaves a pin. Before, the vias and the router's fallback left a buck's 1.8 A
    thin in places on most layouts, and a drone's 5 V at 0.18 mm where it asks for 0.35."""
    from kicad_mcp.pcb import guided_route as G
    from kicad_mcp._copper.pcb.guided import session
    from kicad_mcp.pcb.layout import auto_place
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 1.5}})
    from kicad_mcp.pcb.board import set_board_outline
    set_board_outline(pcb, 100, 100, 60, 45)
    auto_place(pcb)
    calls, real = [], session.route

    def route(pr, **kw):
        calls.append(kw)
        return real(pr, **kw)
    monkeypatch.setattr(session, "route", route)
    out = G.route_board(pcb)
    names = {n.lstrip("/") for n in calls[0]["nets"]}
    assert names == {"VMOT", "MA1", "MA2", "MB1", "MB2", "SENSE"}
    assert calls[1]["ripup"] == "move" and set(calls[0]["nets"]) <= set(calls[1]["nets"])       # then it is copper among other copper
    assert all(calls[0]["plan"]["nets"][n]["neck"] is False for n in calls[0]["nets"])
    assert all(calls[1]["plan"]["nets"][n]["neck"] is False and calls[1]["plan"]["nets"][n]["neck_at_pins"] for n in calls[0]["nets"])
    assert out["routed"] == out["total"] and out["written"], out.get("failed")
    calls.clear()
    G.route_board(pcb, nets=["IN1"], ripup="nets")        # a run of one signal: no power step
    assert len(calls) == 1


def test_inside_a_board_the_width_for_a_current_is_not_enough_so_the_net_stays_outside(work):
    """Mistake caught: on four layers and more, the width worked out for an outer track laid on an inner layer, where the
    same current wants 2.6 times as much: check_copper then failed what route_board had just made."""
    from kicad_mcp.pcb.routing import set_copper_layers
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 1.5}})
    layers = lambda plan: {n.lstrip("/"): f.get("layers") for n, f in _with_current_widths(pcb, plan)[0]["nets"].items()}  # noqa: E731
    assert set(layers(None).values()) == {None}
    set_copper_layers(pcb, 6)
    assert layers(None)["VMOT"] == ["F.Cu", "B.Cu"]
    mine = layers({"nets": {"*VMOT": {"layers": ["In2.Cu"]}}})
    assert mine["*VMOT"] == ["In2.Cu"] and mine["VMOT"] is None and mine["MA1"] == ["F.Cu", "B.Cu"]
    assert set(layers({"global": {"layers": ["F.Cu", "In2.Cu"]}}).values()) == {None}


def test_a_current_the_class_carries_outside_and_not_inside_keeps_its_net_outside(work):
    """0.45 A from a USB socket went over 0.1 mm of thin inner copper that carries 0.17: it needed no wider track, so
    nothing was said of the net and any layer would do."""
    from kicad_mcp.pcb.routing import set_copper_layers
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 0.5}})
    assert _with_current_widths(pcb, None) == (None, {})
    set_copper_layers(pcb, 6)
    plan, said = _with_current_widths(pcb, None)
    f = next(v for n, v in plan["nets"].items() if n.lstrip("/") == "VMOT")
    assert f["layers"] == ["F.Cu", "B.Cu"] and f["width"] == 0.2 and said["widths_for_current"], plan


def test_signals_make_room_for_a_supply_that_stands_too_thin(board):
    """A signal beside the supply's track left it 0.2 mm wide where its current asks for 1: the signal goes round, the supply
    gets its width, and everything is joined. A track that was there before the run stays, and so does the thin place."""
    from kicad_mcp.pcb import board as B, guided_route as G, routing as R
    for ref, x, y in (("R1", 105, 120), ("R2", 145, 120), ("R3", 115, 115), ("R4", 135, 115)):
        B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", ref, "1", x, y)
    R.assign_net(board, "P", ["R1.2", "R2.1"])
    R.assign_net(board, "S", ["R3.2", "R4.1"])
    at = lambda r, n: [c / 1e6 for c in load(board).FindFootprintByReference(r).FindPadByNumber(n).GetPosition()]  # noqa: E731
    R.add_track(board, [at("R1", "2"), at("R2", "1")], width_mm=0.2, net="P")
    R.add_track(board, [at("R3", "2"), [116, 119.6], [134, 119.6], at("R4", "1")], width_mm=0.2, net="S")
    wide, plan = {"P": {"amps": 2, "width_mm": 1.0}}, {"global": {"time_budget_s": 10}, "nets": {"P": {"width": 1.0}}}
    assert G._widened(board, set(), wide) in (0, 1, 2)
    old = {t.m_Uuid.AsString() for t in load(board).GetTracks() if t.GetNetname() == "S"}
    thin = lambda: sum(t.GetLength() for t in load(board).GetTracks() if t.GetNetname() == "P" and t.GetWidth() < 900000) / 1e6  # noqa: E731
    before = thin()
    assert before > 15 and G._room_for_power(board, old, plan, None, {}, wide) == 0 and thin() == before
    assert G._room_for_power(board, set(), plan, None, {}, wide) >= 1
    assert thin() < 2 and unconnected(board) == 0
    assert not [v for v in G._drc_json(board)["violations"] if v["severity"] == "error" and v["type"] == "clearance"]


def test_a_pours_via_makes_room_for_a_supply_too(board):
    """The via that takes a pad to its pour stood 0.6 mm from a supply's track and kept it at 0.2 mm: it goes with its stub,
    the pad gets another via, and the supply its width."""
    from kicad_mcp.pcb import board as B, guided_route as G, routing as R
    for ref, x, y in (("R1", 105, 120), ("R2", 145, 120), ("R3", 125, 122.5)):
        B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", ref, "1", x, y)
    R.assign_net(board, "P", ["R1.2", "R2.1"])
    R.assign_net(board, "GND", ["R3.1"])
    R.add_zone(board, "GND", layer="B.Cu")
    at = lambda r, n: [c / 1e6 for c in load(board).FindFootprintByReference(r).FindPadByNumber(n).GetPosition()]  # noqa: E731
    pad = at("R3", "1")
    R.add_track(board, [at("R1", "2"), at("R2", "1")], width_mm=0.2, net="P")
    R.add_track(board, [pad, [pad[0], 120.6]], width_mm=0.2, net="GND")
    R.add_via(board, pad[0], 120.6, net="GND")
    wide, plan = {"P": {"amps": 2, "width_mm": 1.0}}, {"global": {"time_budget_s": 10}, "nets": {"P": {"width": 1.0}}}
    thin = lambda: sum(t.GetLength() for t in load(board).GetTracks() if t.GetNetname() == "P" and t.GetWidth() < 900000) / 1e6  # noqa: E731
    G._widened(board, set(), wide)
    assert thin() > 0.5 and G._room_for_power(board, set(), plan, None, {}, wide) == 1
    assert thin() == 0 and unconnected(board) == 0
    assert not [v for v in G._drc_json(board)["violations"] if v["type"] in ("clearance", "track_dangling", "via_dangling")]


def test_a_net_wider_than_its_current_asks_goes_no_thinner_than_that(work):
    """A class of 1 mm for a net that needs 0.54: nothing was said of it, and where 1 mm didn't fit it went down to the
    board's ordinary 0.2. A caller who says what the net may do is heard."""
    from kicad_mcp.app import iu, save
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 1.5}})
    b = load(pcb)
    wide = pcbnew.NETCLASS("Wide")
    wide.SetTrackWidth(iu(1.0))
    b.GetDesignSettings().m_NetSettings.SetNetclass("Wide", wide)
    b.GetDesignSettings().m_NetSettings.SetNetclassPatternAssignment("*VMOT", "Wide")
    save(b, pcb)
    forget(pcb)
    plan, said = _with_current_widths(pcb, None)
    f = next(v for n, v in plan["nets"].items() if n.lstrip("/") == "VMOT")
    assert "VMOT" not in {n.lstrip("/") for n in said["widths_for_current"]}
    assert "width" not in f and 0.5 <= f["neck"] <= 0.6 and f["neck_at_pins"], f
    plan, _ = _with_current_widths(pcb, {"nets": {"*VMOT": {"neck": True}, "SENSE": {"neck": False}}})
    assert plan["nets"]["*VMOT"] == {"neck": True} and not any(n.lstrip("/") == "VMOT" for n in plan["nets"])


def test_what_is_too_thin_is_named_with_its_place_and_what_it_takes(work):
    """The router answered "all routed" over a 5 V track half as wide as its current asks, and a converter's switch node at 0.12 mm
    for 0.21 no check saw. Judged by the current in the piece itself: a branch to a small part may be thin."""
    from kicad_mcp.checks.copper_check import check_copper
    from kicad_mcp.checks.power_widths import too_thin
    from kicad_mcp.pcb import routing as R
    net = ("J1-J3 Connector_Generic:Conn_01x02 x Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical\n"
           "+5V: J1.1 J2.1 J3.1\nGND: J1.2 J2.2 J3.2\nintent " + json.dumps({
               "rails": {"+5V": {"nom": 5}}, "loads": {"+5V": {"J2": 2.0, "J3": 0.05}}, "copper": {"feeds": {"+5V": "J1", "GND": "J1"}}}) + "\n")
    design_from_netlist(str(work / "t"), "t", net)
    pcb = str(work / "t" / "t.kicad_pcb")
    from kicad_mcp.app import iu, save
    b = load(pcb)
    for ref, x in (("J1", 110), ("J2", 140), ("J3", 125)):
        b.FindFootprintByReference(ref).SetPosition(pcbnew.VECTOR2I(iu(x), iu(120)))
    save(b, pcb)
    forget(pcb)
    name = next(str(n) for n in load(pcb).GetNetsByName().keys() if str(n).lstrip("/") == "+5V")
    R.add_track(pcb, [[110, 120], [110, 115], [120, 115]], width_mm=1.0, net=name)
    R.add_track(pcb, [[120, 115], [123, 115]], width_mm=0.3, net=name)
    R.add_track(pcb, [[123, 115], [140, 115], [140, 120]], width_mm=1.0, net=name)
    R.add_track(pcb, [[125, 115], [125, 120]], width_mm=0.2, net=name)
    forget(pcb)
    thin = too_thin(pcb)
    assert [(t["at"], t["width_mm"], t["length_mm"]) for t in thin] == [([121.5, 115.0], 0.3, 3.0)], thin
    assert 2.0 <= thin[0]["amps"] <= 2.1 and 0.7 <= thin[0]["needs_mm"] <= 0.9
    over = [f for f in check_copper(pcb)["findings"] if f["check"] == "track_current" and not f["ok"]]
    assert [f["at"] for f in over] == [[121.5, 115.0]]            # the same verdict as the check's
    assert too_thin(pcb, mine=set()) == []


def _row_of_pins(board, pitch: float, pins: int):
    """A part with one row of 0.3 mm wide pads along y at x = 120, and a big pad 15 mm to its left for the middle one, on net P;
    the others on nets of their own."""
    from kicad_mcp.app import iu, save
    b = load(board)
    code = {}
    for n in ("P", *(f"N{i}" for i in range(pins))):
        item = pcbnew.NETINFO_ITEM(b, n)
        b.Add(item)
        code[n] = item
    for ref, pads in (("U1", [(str(i + 1), 120, 120 + (i - pins // 2) * pitch, 1.2, 0.3, "P" if i == pins // 2 else f"N{i}") for i in range(pins)]),
                      ("J1", [("1", 105, 120, 3, 3, "P")])):
        f = pcbnew.FOOTPRINT(b)
        f.SetReference(ref)
        for num, x, y, w, h, net in pads:
            p = pcbnew.PAD(f)
            p.SetNumber(num)
            p.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
            p.SetShape(pcbnew.PAD_SHAPE_RECT)
            p.SetLayerSet(pcbnew.PAD.SMDMask())
            p.SetSize(pcbnew.VECTOR2I(iu(w), iu(h)))
            p.SetPosition(pcbnew.VECTOR2I(iu(x), iu(y)))
            p.SetNet(code[net])
            f.Add(p)
        b.Add(f)
    save(b, board)
    forget(board)


def test_a_track_is_thin_only_where_it_leaves_a_pin_too_close_to_the_next(board):
    """1 mm wide, from a pin whose neighbours stand 0.5 mm away: no such track gets out between them, so the whole
    connection went over at 0.2 mm, or, held at 1 mm, stayed open. Now it is thin past the pins and 1 mm from there."""
    from kicad_mcp._copper.pcb.guided import session
    from kicad_mcp.pcb import guided_route as G
    _row_of_pins(board, 0.5, 9)
    run = lambda f: session.route(G._pr(board), plan={"nets": {"P": {"width": 1.0, "layers": ["F.Cu"], **f}}, "global": {"time_budget_s": 10}},  # noqa: E731
                                  ripup="nets", nets=["P"])
    assert run({"neck": False})["failed"]           # not at all
    forget(board)
    assert not run({"neck": False, "neck_at_pins": True})["failed"]
    forget(board)
    ts = [t for t in load(board).GetTracks() if t.GetNetname() == "P"]
    thin = [t for t in ts if t.GetWidth() < 990000]
    assert thin and sum(t.GetLength() for t in thin) < 2.2e6 and sum(t.GetLength() for t in ts) > 13e6
    assert all(max(abs(p.x - 120e6), abs(p.y - 120e6)) < 2.2e6 for t in thin for p in (t.GetStart(), t.GetEnd()))
    assert unconnected(board) == 0 and not [v for v in G._drc_json(board)["violations"] if v["type"] == "clearance"]


def test_a_net_class_too_wide_for_the_pins_starts_as_thin_as_the_board_allows(board):
    """Every net 0.4 mm wide, pins 0.5 mm apart, 0.2 mm allowed: "no way out for a 0.4 mm track", and a USB socket kept six
    connections open. The track now leaves the pin thinner and is 0.4 mm past the pins; a plan that says no thinner is obeyed."""
    from kicad_mcp._copper.pcb.guided import session
    from kicad_mcp.pcb import guided_route as G, rules
    _row_of_pins(board, 0.5, 9)
    rules.set_net_class(board, "Default", track_width_mm=0.4, clearance_mm=0.2)
    rules.set_design_rules(board, min_track_width_mm=0.2)
    run = lambda f: session.route(G._pr(board), plan={"nets": {"P": f}, "global": {"time_budget_s": 10}}, ripup="nets", nets=["P"])  # noqa: E731
    assert run({"neck": False})["failed"]
    forget(board)
    assert not run({})["failed"]
    forget(board)
    ts = [t for t in load(board).GetTracks() if t.GetNetname() == "P" and t.GetClass() != "PCB_VIA"]
    thin = [t for t in ts if t.GetWidth() < 390000]
    assert thin and min(t.GetWidth() for t in thin) >= 200000 and sum(t.GetLength() for t in thin) < 2.2e6
    assert unconnected(board) == 0 and not [v for v in G._drc_json(board)["violations"] if v["type"] in ("clearance", "track_width")]


def test_a_track_that_only_other_tracks_hem_in_is_no_reason_to_go_thin(board):
    """Those can go somewhere else: thin would hide that."""
    from kicad_mcp._copper.pcb.guided import session
    from kicad_mcp.pcb import board as B, guided_route as G, routing as R
    for ref, x in (("R1", 105), ("R2", 125)):
        B.place_footprint(board, "Resistor_SMD:R_1206_3216Metric", ref, "1", x, 120)
    R.assign_net(board, "P", ["R1.2", "R2.1"])
    R.assign_net(board, "S", ["R1.1"])
    x = load(board).FindFootprintByReference("R1").FindPadByNumber("2").GetPosition().x / 1e6
    R.add_track(board, [[x - 1.0, 118.6], [x + 1.4, 118.6], [x + 1.4, 121.4], [x - 1.0, 121.4]], width_mm=0.2, net="S")
    r = session.route(G._pr(board), plan={"nets": {"P": {"width": 1.0, "layers": ["F.Cu"], "neck": False, "neck_at_pins": True}},
                                          "global": {"time_budget_s": 10}}, ripup="none", nets=["P"])
    assert r["failed"]


def test_a_supply_with_no_way_at_its_width_is_joined_thinner_and_named(board, monkeypatch):
    """Fixed copper leaves one gap of 0.7 mm for a track that should be 1 mm: it is joined, as wide as goes, and the answer says
    where it is too thin. Not where the caller said it may not go thinner."""
    from kicad_mcp.pcb import board as B, guided_route as G, routing as R
    from kicad_mcp.checks import power_widths as W
    for ref, x in (("R1", 110), ("R2", 130)):
        B.place_footprint(board, "Resistor_SMD:R_1206_3216Metric", ref, "1", x, 120)
    R.assign_net(board, "P", ["R1.2", "R2.1"])
    R.assign_net(board, "X", ["R1.1", "R2.2"])
    bb = load(board).GetBoardEdgesBoundingBox()
    for a, z in ((bb.GetTop() / 1e6 - 1, 119.55), (120.45, bb.GetBottom() / 1e6 + 1)):
        R.add_track(board, [[120, a], [120, z]], width_mm=0.2, net="X")
    monkeypatch.setattr(W, "needed_widths", lambda p: {"P": {"amps": 2, "width_mm": 1.0}})
    monkeypatch.setattr(W, "least_widths", lambda p: {"P": 1.0})
    monkeypatch.setattr(W, "too_thin", lambda p, mine: [t.GetWidth() / 1e6 for t in load(p).GetTracks() if t.m_Uuid.AsString() in mine and t.GetWidth() < 1e6])
    plan = {"global": {"time_budget_s": 10, "layers": ["F.Cu"]}}
    held = G.route_board(board, plan={**plan, "nets": {"P": {"neck": False}}}, nets=["P"])
    assert held["failed"] and "P" in str(G._drc_json(board)["unconnected_items"])
    r = G.route_board(board, plan=plan, nets=["P"])
    assert not r["failed"] and r["routed"] == r["total"] == 1 and r["power_too_thin"], r
    assert r["percent"] == 100.0 and r["added"]["tracks"] and "P" in r["nets"] and r["drc"], r
    ts = [t for t in load(board).GetTracks() if t.GetNetname() == "P"]
    assert sum(t.GetLength() for t in ts if t.GetWidth() >= 1e6) > 0.6 * sum(t.GetLength() for t in ts)


def test_joining_thinner_at_last_leaves_older_copper_alone(board):
    """The supply that found no way had a track of the user's own on it. The second try, with the others of its kind movable,
    lifted that track too and laid it anew."""
    from kicad_mcp.pcb import board as B, guided_route as G, pcb_extra, routing as R
    for ref, x, y in (("R1", 110, 120), ("R2", 130, 120), ("R3", 110, 112), ("R4", 113, 126), ("R5", 127, 126)):
        B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", ref, "1", x, y)
    R.assign_net(board, "P", ["R1.2", "R2.1", "R3.2"])
    R.assign_net(board, "Q", ["R4.2", "R5.1"])
    pos = lambda r, n: tuple(c / 1e6 for c in load(board).FindFootprintByReference(r).FindPadByNumber(n).GetPosition())  # noqa: E731
    p1, p3, q4, q5 = pos("R1", "2"), pos("R3", "2"), pos("R4", "2"), pos("R5", "1")
    R.add_track(board, [p1, (p1[0] + 3, p1[1]), (p1[0] + 3, p3[1]), p3], width_mm=0.5, net="P")
    bb = load(board).GetBoardEdgesBoundingBox()
    for y0, y1 in ((bb.GetTop() / 1e6 - 1, 119.45), (120.55, bb.GetBottom() / 1e6 + 1)):       # one gap of 1.1 mm for both
        pcb_extra.add_keepout(board, [[119.8, y0], [120.2, y0], [120.2, y1], [119.8, y1]], layers=["F.Cu", "B.Cu"])
    had = {t.m_Uuid.AsString() for t in load(board).GetTracks()}
    R.add_track(board, [q4, (118, 120), (122, 120), q5], width_mm=0.2, net="Q")
    forget(board)
    plan = {"global": {"time_budget_s": 10, "layers": ["F.Cu"]}, "nets": {n: {"width": 1.2, "neck": False, "neck_at_pins": True} for n in "PQ"}}
    out = G._thin_at_last(board, had, plan, None, None, {"failed": [{"net": "P"}], "unrouted_after": 1, "total": 2, "routed": 1})
    assert had <= {t.m_Uuid.AsString() for t in load(board).GetTracks()}
    assert out["unrouted_after"] == 0, out


def test_a_supply_with_a_pour_still_reaches_it_from_a_tight_pin(board):
    """A pin 0.5 mm from the next, its supply poured on the other side: the way to the pour's via was searched at the full
    1 mm only, and the pin stayed cut off."""
    from kicad_mcp._copper.pcb.guided import session
    from kicad_mcp.app import save
    from kicad_mcp.pcb import guided_route as G
    _row_of_pins(board, 0.5, 9)
    b = load(board)
    bb, z = b.GetBoardEdgesBoundingBox(), pcbnew.ZONE(b)
    z.SetLayer(pcbnew.B_Cu)
    z.SetNet(b.FindNet("P"))
    z.Outline().NewOutline()
    for x, y in ((bb.GetLeft(), bb.GetTop()), (bb.GetRight(), bb.GetTop()), (bb.GetRight(), bb.GetBottom()), (bb.GetLeft(), bb.GetBottom())):
        z.Outline().Append(x, y)
    b.Add(z)
    save(b, board)
    G._look(board, None, {})
    r = session.route(G._pr(board), plan={"nets": {"P": {"width": 1.0, "neck": False, "neck_at_pins": True}}, "global": {"time_budget_s": 10}},
                      ripup="none", nets=["P"])
    assert r["routed"] == r["total"] and not r["failed"], r["failed"]


def test_a_width_for_each_layer_holds_at_the_pins_too(board, monkeypatch):
    from kicad_mcp.checks import power_widths as W
    _row_of_pins(board, 0.5, 9)
    monkeypatch.setattr(W, "needed_widths", lambda p: {"P": {"amps": 2, "width_mm": 0.8}})
    monkeypatch.setattr(W, "least_widths", lambda p: {"P": 0.8})
    user = {"nets": {"P": {"widths": {"F.Cu": 1.0}}}}
    f = _with_current_widths(board, user)[0]["nets"]["P"]
    assert "neck" not in f and "neck_at_pins" not in f, f


def test_a_current_the_ordinary_width_carries_lowers_no_floor(work):
    """0.6 A asks 0.16 mm; the router went no thinner than the 0.25 mm of the class, and did once that number stood in its place."""
    from kicad_mcp.app import iu, save
    from kicad_mcp.checks.power_widths import least_widths
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 0.6}})
    b = load(pcb)
    b.GetDesignSettings().m_TrackMinWidth = iu(0.127)
    b.GetDesignSettings().m_NetSettings.GetDefaultNetclass().SetTrackWidth(iu(0.25))
    save(b, pcb)
    forget(pcb)
    assert least_widths(pcb) == {} and _with_current_widths(pcb, None) == (None, {})


def test_a_plans_wide_net_gets_its_width_back_at_the_pin_too(board, monkeypatch):
    """Laid at 1 mm because the plan says so, for a current that asks as much: its stub out of a tight pin stayed 0.2 mm along
    all of its 2 mm, where one laid for the current was widened."""
    from kicad_mcp.checks import power_widths as W
    from kicad_mcp.pcb import guided_route as G
    _row_of_pins(board, 0.5, 9)
    monkeypatch.setattr(W, "needed_widths", lambda p: {})
    monkeypatch.setattr(W, "least_widths", lambda p: {"P": 1.0})
    monkeypatch.setattr(W, "too_thin", lambda p, mine: [])
    r = G.route_board(board, plan={"global": {"time_budget_s": 10}, "nets": {"P": {"width": 1.0}}}, nets=["P"])
    assert not r["failed"]
    assert sum(t.GetLength() for t in load(board).GetTracks() if t.GetWidth() <= 200000) < 0.5e6


def test_a_switch_node_inside_a_board_is_judged_by_the_copper_there(work, monkeypatch):
    """A net the copper check doesn't follow, inside: half the copper, and nothing carries the heat off, so it takes 2.6 times
    the width at least, but it was held against the width outside."""
    from kicad_mcp.checks import copper_check as C, power_widths as W
    from kicad_mcp.pcb import routing as R
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 1.5}})
    R.set_copper_layers(pcb, 6)
    name = next(str(n) for n in load(pcb).GetNetsByName().keys() if str(n).lstrip("/") == "MA1")
    R.add_track(pcb, [[100, 100], [110, 100]], width_mm=0.6, net=name, layer="F.Cu")
    R.add_track(pcb, [[100, 100], [110, 100]], width_mm=0.6, net=name, layer="In2.Cu")
    forget(pcb)
    monkeypatch.setattr(C, "check_copper_board", lambda *a, **k: {"nets": {}, "findings": []})
    thin = W.too_thin(pcb)
    assert [t["layer"] for t in thin] == ["In2.Cu"] and thin[0]["needs_mm"] > 1.2, thin
