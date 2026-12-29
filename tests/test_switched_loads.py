"""Current that leaves a board by a connector and comes back by a transistor, and which connector it came in by.

Why: a 12 V LED dimmer came out of finish_board with its 3 A return in 0.2 mm track and passed every check: the net behind
the transistor was solved at 0 A. The plainest power board of all, input terminal, fuse, output terminal, had the output
taken for the supply, its input laid for 0 A. Both must fail or ask until they are right. The currents expected here are
worked out by hand from the netlist, not by the code under test.
"""
from __future__ import annotations

import json

import pcbnew
import pytest

from kicad_mcp.app import forget, load, save
from kicad_mcp.checks.copper_check import check_copper
from kicad_mcp.checks.power_widths import needed_widths
from kicad_mcp.checks.stress import check_stress
from kicad_mcp.design.netlist_design import design_from_netlist
from kicad_mcp.pcb.routing import add_track

HDR = "Connector_Generic:Conn_01x02 X Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
DIMMER = f"""J1 {HDR}
J2 {HDR}
J3 {HDR}
Q1 Transistor_FET:IRLML6244 IRLML6244 SOT23
D1 DS SS54 SMC
R1 R 100 0603
+12V: J1.1 J2.1 D1.K
GND: J1.2 Q1.S J3.2
STRIP: J2.2 Q1.D D1.A
GATE: Q1.G R1.2
PWM: R1.1 J3.1
"""
FUSED = f"""J1 {HDR}
J2 {HDR}
F1 F 4A Fuse:Fuse_1812_4532Metric
VIN: J1.1 F1.1
+12V: F1.2 J2.1
GND: J1.2 J2.2
"""
RAIL = {"rails": {"+12V": {"nom": 12, "min": 11.4, "max": 12.6}}, "loads": {"+12V": 3.0}}


def _made(work, name, net, intent, widths=None) -> str:
    """The design with its parts in a row and each net joined pad to pad by tracks: {net: mm}, others 3 mm."""
    design_from_netlist(str(work / name), name, net + "intent " + json.dumps(intent))
    pcb = str(work / name / f"{name}.kicad_pcb")
    b = load(pcb)
    for i, f in enumerate(sorted(b.GetFootprints(), key=lambda f: f.GetReference())):
        f.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(50 + 12 * i), pcbnew.FromMM(50 + 3 * (i % 2))))
    save(b, pcb)
    pads: dict = {}
    for f in load(pcb).GetFootprints():
        for p in f.Pads():
            if p.GetNetname():
                pads.setdefault(p.GetNetname(), []).append((p.GetPosition().x / 1e6, p.GetPosition().y / 1e6))
    for n, at in pads.items():
        w = (widths or {}).get(n.lstrip("/"), 3.0)
        for a, z in zip(sorted(at), sorted(at)[1:]):
            add_track(pcb, [list(a), list(z)], width_mm=w, layer="F.Cu", net=n)
    forget(pcb)
    return pcb


def _most(res, net) -> float:
    return max((f["value"] for f in res["findings"] if f["check"] == "track_current" and f["net"] == net), default=0.0)


def test_the_net_behind_a_transistor_carries_the_load_and_so_does_the_ground_it_goes_to(work):
    pcb = _made(work, "thin", DIMMER, RAIL, {"STRIP": 0.2})
    res = check_copper(pcb)
    assert not res["passed"] and any(f["net"] == "STRIP" and not f["ok"] for f in res["findings"]), res["findings"]
    assert needed_widths(pcb)["/STRIP"]["amps"] == 3.0
    pcb = _made(work, "wide", DIMMER, RAIL)
    res = check_copper(pcb)
    assert res["passed"], (res["needs"], [f for f in res["findings"] if not f["ok"]])
    assert [round(_most(res, n), 3) for n in ("+12V", "STRIP", "GND")] == [3.0, 3.0, 3.0]
    # the same with the load given to the connector it leaves by, and half of it
    res = check_copper(pcb, {**RAIL, "loads": {"+12V": {"J2": 1.5}}})
    assert res["passed"] and [round(_most(res, n), 3) for n in ("+12V", "STRIP", "GND")] == [1.5, 1.5, 1.5]


def test_a_sense_resistor_behind_the_transistor_and_a_relay_on_the_board_carry_it_too(work):
    net = DIMMER.replace("Q1.S ", "R2.2 ") + "SENSE: Q1.S R2.1\nR2 R 50m 2512\n"
    res = check_copper(_made(work, "sensed", net, RAIL, {"SENSE": 0.3}))
    bad = {f["net"] for f in res["findings"] if not f["ok"]}
    assert bad == {"SENSE"} and round(_most(res, "SENSE"), 3) == 3.0 and round(_most(res, "GND"), 3) == 3.0, res["findings"]
    relay = DIMMER.replace(f"J2 {HDR}", "L1 L 1m 2512").replace("J2.1", "L1.1").replace("J2.2", "L1.2")
    res = check_copper(_made(work, "relay", relay, RAIL))
    assert round(_most(res, "STRIP"), 3) == 3.0, res["findings"]


def test_a_transistor_that_pulls_a_signal_down_is_no_load(work):
    """A 10 k pull-up from the rail and an open-drain transistor: nothing of the 3 A goes there."""
    net = FUSED + "Q1 Transistor_FET:IRLML6244 IRLML6244 SOT23\nR1 R 10k 0603\nJ3 " + HDR + \
        "\n+12V: R1.1\nFLAG: R1.2 Q1.D J3.1\nGND: Q1.S\nEN: Q1.G J3.2\n"
    pcb = _made(work, "flag", net, {**RAIL, "sources": ["VIN"]})
    assert "/FLAG" not in needed_widths(pcb) and "FLAG" not in check_copper(pcb)["nets"]


def test_which_side_of_a_fuse_power_enters_by_is_asked_and_not_guessed(work):
    pcb = _made(work, "fused", FUSED, RAIL, {"VIN": 0.4})
    res = check_copper(pcb)
    said = " ".join(n["why"] for n in res["needs"])
    assert not res["passed"] and "VIN" in said and "sources" in said, res["needs"]
    w = needed_widths(pcb)
    assert w["/VIN"]["amps"] == w["+12V"]["amps"] == 3.0            # laid wide enough whichever it is
    st = check_stress(str(work / "fused" / "fused.kicad_sch"))
    assert any(n["part"] == "F1" and "sources" in n["why"] for n in st["needs"]), st["needs"]
    # each of the three ways to say it settles it, and the 0.4 mm way in is then seen
    for more in ({"sources": ["VIN"]}, {"copper": {"feeds": {"VIN": "J1"}}}, {"loads": {"+12V": {"J2": 3.0}}}):
        res = check_copper(pcb, {**RAIL, **more})
        assert not [n for n in res["needs"] if n["power_path"]], (more, res["needs"])
        assert round(_most(res, "VIN"), 3) == 3.0 and not res["passed"], (more, res["findings"])
    assert check_copper(_made(work, "fused2", FUSED, {**RAIL, "sources": ["VIN"]}))["passed"]


def test_a_potentiometers_current_is_counted_where_it_leaves_the_rail(work):
    """KiCad writes a potentiometer as a code model. Left out, 0.5 mA was missing at the rail and the solved circuit was
    called another one."""
    net = f"""J1 {HDR}
J2 {HDR}
RV1 Device:R_Potentiometer 10k Potentiometer_THT:Potentiometer_Bourns_3386P_Vertical
R1 R 10k 0603
F1 F 1A Fuse:Fuse_1812_4532Metric
VIN: J1.1 F1.1
+5V: F1.2 RV1.1 R1.1
GND: J1.2 RV1.3 J2.2
W: RV1.2 J2.1
S: R1.2 J2.3
"""
    net = net.replace(f"J2 {HDR}", "J2 Connector_Generic:Conn_01x03 X Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical")
    it = {"rails": {"+5V": {"nom": 5, "min": 4.9, "max": 5.1}}, "sources": ["VIN"], "loads": {"+5V": 0.01}}
    design_from_netlist(str(work / "pot"), "pot", net + "intent " + json.dumps(it), pcb=False)
    res = check_stress(str(work / "pot" / "pot.kicad_sch"))
    assert not [f for f in res["findings"] if f["check"] == "kcl"], res["findings"]


@pytest.mark.parametrize("intent, says", [
    ({"loads": {"+12": 3.0}}, "no net '+12'"), ({"sources": ["VINN"]}, "no net 'VINN'"), ({"loads": {"+12V": "three"}}, "loads"),
    ({"loads": {"+12V": {"J9": 3.0}}}, "no part 'J9'"), ({"rails": {"+12V": {"nom": 12, "max_a": 3}}}, "max_a"),
    ({"copper": {"temp_rise": 10}}, "temp_rise")])
def test_an_intent_the_checks_would_refuse_is_refused_with_the_netlist(work, intent, says):
    with pytest.raises(ValueError, match="intent") as e:
        design_from_netlist(str(work / "x"), "x", FUSED + "intent " + json.dumps(intent), check_only=True)
    assert says in str(e.value)
    assert design_from_netlist(str(work / "x"), "x", FUSED + "intent " + json.dumps(RAIL), check_only=True)
