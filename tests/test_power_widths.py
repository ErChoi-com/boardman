"""route_board lays power nets as wide as the currents in the intent need, before anyone has to ask.

Why: a 1.8 A buck came out with 0.2 mm tracks and a motor driver with 0.15 mm ones, which check_copper then failed.
These tests fail if a net whose current is stated keeps its class width, if a driver's outputs are forgotten, if a
signal is widened, or if a width the caller gave is overruled.
"""
from __future__ import annotations

import json

import pcbnew

from conftest import unconnected
from kicad_mcp.app import forget, load
from kicad_mcp.pcb.guided_route import _with_current_widths
from kicad_mcp.design.netlist_design import design_from_netlist
from kicad_mcp.checks.power_widths import needed_widths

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
    assert named["*MA?"] == {"width": 0.3} and "MA1" not in named and named["SENSE"]["priority"] == 2
    assert named["SENSE"]["width"] == w["SENSE"]["width_mm"] and "/MB1" in said["widths_for_current"]


def test_a_width_or_priority_the_caller_gave_stands_however_the_net_was_named(work):
    """The router takes SENSE for /SENSE and a pattern for either: so does this, or the caller's 0.4 mm became 0.6."""
    pcb = _board(work, {**RAIL, "loads": {"VMOT": 1.5}})
    for name in ("SENSE", "/SENSE", "SEN*", "/SEN*"):
        plan, _ = _with_current_widths(pcb, {"nets": {name: {"width": 0.4}}})
        assert not any(n != name and "SENSE" in n for n in plan["nets"]), name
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
    """While the board is empty, at its width or not at all; signals and ground vias come after. What doesn't go at full
    width is still routed, thinner, by the main run. Before, the vias and the router's fallback left a buck's 1.8 A
    thin in places on most layouts."""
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
    assert not any("neck" in f for f in calls[1]["plan"]["nets"].values())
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
