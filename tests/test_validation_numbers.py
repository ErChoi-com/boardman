"""The numbers and files these tools give agree with sources that share no code with them: exact stripline
theory, a field solution of the microstrip, resistor-network corners worked by hand, copper resistance from
the tracks as drawn, KiCad's own position export and the drill and copper files read back line by line."""
from __future__ import annotations

import csv
import itertools
import math
import re
from pathlib import Path

import pcbnew

import _validation as V
from quality import properties as P

from kicad_mcp.calc import calculators as C
from kicad_mcp.app import cli


def test_centred_stripline_is_the_exact_solution():
    """Catches a wrong constant or a swapped plane spacing in the stripline formula. Reference: Cohn's exact
    solution for a zero-thickness strip, by elliptic integrals."""
    def gen(rng):
        b = rng.uniform(0.2, 2)
        return b * rng.uniform(0.05, 3), b, rng.uniform(1, 10)

    P.matches_reference(lambda g: C.calc_impedance(g[0], "stripline", g[1], g[2], 0)["z0_ohm"],
                        lambda g: V.cohn_stripline(*g), gen, eq=lambda a, b: abs(a / b - 1) < 0.01, seeds=range(100))


def test_microstrip_is_the_field_solution():
    """Catches a wrong thickness or permittivity correction. References: a two-dimensional finite-difference
    solution of Laplace's equation for each cross-section (grid error under 1 %)."""
    for w, h, er, t, ohm in FIELD:
        z = C.calc_impedance(w, "microstrip", h, er, t)["z0_ohm"]
        assert abs(z / ohm - 1) < 0.02, f"w {w} h {h} er {er} t {t}: {z} ohm, the field solution is {ohm}"


FIELD = ((0.1, 0.2, 4.5, 0.035, 84.8),
         (0.36, 0.2, 4.5, 0.035, 48.7),
         (0.2, 0.2104, 4.4, 0.035, 67.5),
         (0.3, 1.5, 4.5, 0.035, 122.1),
         (3, 1.53, 4.5, 0.035, 48.1),
         (1, 0.1, 4.2, 0.035, 14.8),
         (0.2, 0.2, 10, 0.018, 46.9))


def test_worst_case_is_the_worst_corner(work):
    """Catches a corner left out (a rail held at nominal, a tolerance taken the wrong way): all 32 corners of
    a node fed from two rails are worked by hand, V = sum(Vi / Ri) / sum(1 / Ri)."""
    from kicad_mcp.checks.design_check import worst_case
    sch = V.schematic(work / "p", {"R1": "10k", "R2": "22k 5%", "R3": "47k"},
                      {"+5V": ["R1.1"], "+3V3": ["R3.1"], "MID": ["R1.2", "R2.1", "R3.2"], "GND": ["R2.2"]})
    got = worst_case(sch, {"rails": {"+5V": {"nom": 5, "min": 4.75, "max": 5.25},
                                     "+3V3": {"nom": 3.3, "min": 3.2, "max": 3.4}}, "nets": {"MID": [3, 4]}})["nets"]["MID"]
    volts = [(v / a + w / c) / (1 / a + 1 / b + 1 / c) for a, b, c, v, w in itertools.product(
        (9900, 10100), (20900, 23100), (46530, 47470), (4.75, 5.25), (3.2, 3.4))]
    assert abs(got["min"] - min(volts)) < 1e-3 and abs(got["max"] - max(volts)) < 1e-3, (got, min(volts), max(volts))


def test_ac_of_a_two_stage_filter(work):
    """Catches a corner or an attenuation read off the wrong net or in the wrong unit. The two loaded RC
    stages have H = 1 / (1 + s(R1C1 + R2C2 + R1C2) + s^2 R1C1R2C2)."""
    from kicad_mcp.checks.analog_check import check_analog
    sch = V.schematic(work / "p", {"R1": "1k", "C1": "100n", "R2": "10k", "C2": "10n"},
                      {"IN": ["R1.1"], "MID": ["R1.2", "C1.1", "R2.1"], "OUT": ["R2.2", "C2.1"], "GND": ["C1.2", "C2.2"]})
    r = check_analog(sch, {"tolerance": {"R": "0%", "C": "0%"}, "analog": {"ac": {"F": {
        "in": "IN", "out": "OUT", "atten_db": {"10k": 1, "100k": 1}, "phase_deg": {"1k": [-180, 0]}}}}})
    got = {f["check"] + re.sub(r"\D*(\d+) Hz.*", r" \1", f["what"]): f["value"] for f in r["findings"]}

    def h(hz):
        s = 2j * math.pi * hz
        return 1 / (1 + s * (1e-4 + 1e-4 + 1e-5) + s * s * 1e-8)
    want = {"ac_atten 10000": -20 * math.log10(abs(h(1e4))), "ac_atten 100000": -20 * math.log10(abs(h(1e5))),
            "ac_phase 1000": math.degrees(math.atan2(h(1e3).imag, h(1e3).real))}
    for k, v in want.items():
        assert abs(got[k] - v) < 0.05, f"{k}: {got.get(k)}, by hand {v:.3f} ({got})"


def test_supply_drop_is_the_resistance_of_the_tracks(work):
    """Catches a via, a layer change or the ground return left out of the supply drop, resistance taken cold,
    or a track's current limit from the wrong formula: 1 A over tracks of known length and width."""
    from kicad_mcp.checks.copper_check import check_copper
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    sch = V.schematic(work / "p", {"J1": V.HEADER2, "J2": V.HEADER2}, {"+3V3": ["J1.1", "J2.1"], "GND": ["J1.2", "J2.2"]})
    pcb = str(Path(sch).with_suffix(".kicad_pcb"))
    sync_pcb_from_schematic(sch, pcb)
    b = pcbnew.LoadBoard(pcb)
    V.outline(b, 0, 0, 80, 60)
    for ref, x in (("J1", 10), ("J2", 60)):
        b.FindFootprintByReference(ref).SetPosition(V.xy(x, 20))
    F, B = pcbnew.F_Cu, pcbnew.B_Cu
    V.track(b, "+3V3", F, (10, 20), (30, 20), 0.25)
    V.via(b, "+3V3", (30, 20))
    V.track(b, "+3V3", B, (30, 20), (60, 20), 0.5)
    for p, q in (((10, 22.54), (10, 30)), ((10, 30), (60, 30)), ((60, 30), (60, 22.54))):
        V.track(b, "GND", B, p, q, 1)
    pcbnew.SaveBoard(pcb, b)
    r = check_copper(sch, {"rails": {"+3V3": 3.3}, "loads": {"+3V3": {"J2": 1.0}}, "ambient_c_max": 40,
                           "copper": {"feeds": {"+3V3": "J1", "GND": "J1"}, "temp_rise_c": 10}})
    rho = 1.724e-8 * (1 + 0.00393 * (50 - 20))      # annealed copper at ambient + rise
    rail = rho * (0.020 / 0.25e-3 + 0.030 / 0.5e-3) / 35e-6
    barrel = rho * 1.53e-3 / (math.pi / 4 * (0.3 ** 2 - 0.25 ** 2) * 1e-6)
    gnd = rho * 64.92e-3 / 1e-3 / 35e-6
    drop = r["drops"]["J2"]
    assert abs(drop["rail_v"] / (rail + barrel) - 1) < 0.01 and abs(drop["gnd_v"] / gnd - 1) < 0.01, (drop, rail + barrel, gnd)
    amps = sorted(f["limit"] for f in r["findings"] if f["check"] == "track_current")
    ipc = 0.048 * 10 ** 0.44 * (0.25 * 0.035 / 0.0254 ** 2) ** 0.725
    assert abs(amps[0] / ipc - 1) < 0.01, f"0.25 mm carries {ipc:.3f} A by IPC-2221, the check says {amps}"


def test_net_length_counts_arcs(work):
    """Catches an arc counted as its chord, or not at all."""
    from kicad_mcp.pcb.highspeed import net_lengths
    path = work / "b.kicad_pcb"
    b = V.new_board(path, ["CLK"])
    V.track(b, "CLK", pcbnew.F_Cu, (110, 80), (120, 80), 0.2)
    a = pcbnew.PCB_ARC(b)
    a.SetStart(V.xy(120, 80))
    a.SetMid(V.xy(125, 75))
    a.SetEnd(V.xy(130, 80))
    a.SetWidth(200000)
    a.SetNet(b.FindNet("CLK"))
    b.Add(a)
    pcbnew.SaveBoard(str(path), b)
    got = net_lengths(str(path))["nets"]["CLK"]["length_mm"]
    assert abs(got - (10 + 5 * math.pi)) < 0.01, got


def test_order_files_describe_the_board(work):
    """Catches a mirrored or shifted bottom side, inches for millimetres, a lost hole, or a part missing from
    the BOM: the drill, top copper, BOM and placement files are read back and held to the parts as placed."""
    from kicad_mcp.output.fab import fab_package
    path = work / "b.kicad_pcb"
    b = V.new_board(path, ["N"])
    parts = {"R1": ("10k", 110, 60, 0, False), "R2": ("10k", 110, 65, 90, False), "R3": ("10k", 120, 60, 30, True),
             "R4": ("4k7", 120, 65, 90, True), "R5": ("4k7", 130, 65, 270, False)}
    for ref, (val, x, y, rot, bottom) in parts.items():
        V.part(b, "Resistor_SMD", "R_0603_1608Metric", ref, val, x, y, rot, bottom)
    V.part(b, "Connector_PinHeader_2.54mm", "PinHeader_1x04_P2.54mm_Vertical", "J1", "IO", 140, 60, 0)
    V.via(b, "N", (105, 55))
    V.track(b, "N", pcbnew.F_Cu, (103, 80), (108, 80), 0.25)
    pcbnew.SaveBoard(str(path), b)
    r = fab_package(str(path), waive=["all"])
    gerbers = Path(r["dir"]) / "gerbers"

    drill = next(gerbers.glob("*-PTH.drl")).read_text()
    assert "METRIC" in drill
    tools = {t: float(d) for t, d in re.findall(r"^T(\d+)C([\d.]+)", drill, re.M)}
    holes, tool = [], None
    for ln in drill.split("%", 1)[1].splitlines():
        if m := re.fullmatch(r"T(\d+)", ln):
            tool = m.group(1)
        elif m := re.fullmatch(r"X([-\d.]+)Y([-\d.]+)", ln):
            holes.append((tools[tool], float(m.group(1)), float(m.group(2))))
    assert sorted(holes) == [(0.3, 105, -55)] + sorted((1.0, 140, round(-60 - 2.54 * i, 2)) for i in range(4)), holes

    top = next(gerbers.glob("*F_Cu*")).read_text()
    assert "%MOMM*%" in top and "%FSLAX46Y46*%" in top
    flashes = {(int(x) / 1e6, int(y) / 1e6) for x, y in re.findall(r"X(-?\d+)Y(-?\d+)D03", top)}
    pads = {(round(p.GetPosition().x / 1e6, 6), round(-p.GetPosition().y / 1e6, 6))
            for f in b.GetFootprints() for p in f.Pads() if p.IsOnLayer(pcbnew.F_Cu)}
    assert flashes == pads | {(105, -55)}, flashes ^ pads
    assert "X103000000Y-80000000D02*" in top and "X108000000Y-80000000D01*" in top

    cli("pcb", "export", "pos", "--format", "csv", "--units", "mm", "-o", str(work / "pos.csv"), str(path))
    with open(work / "pos.csv", newline="") as f:
        kicad = {row["Ref"]: row for row in csv.DictReader(f)}
    with open(r["cpl"], newline="", encoding="utf-8") as f:
        cpl = {row["Designator"]: row for row in csv.DictReader(f)}
    for ref in parts:
        k, c = kicad[ref], cpl[ref]
        assert abs(float(k["PosX"]) - float(c["Mid X"])) < 1e-3 and abs(float(k["PosY"]) - float(c["Mid Y"])) < 1e-3, (k, c)
        assert c["Layer"].lower() == k["Side"], (k, c)
        # the fab turns bottom parts seen from below: the angle is mirrored
        want = float(k["Rot"]) if k["Side"] == "top" else 180 - float(k["Rot"])
        assert (float(c["Rotation"]) - want) % 360 == 0, (k, c)
    with open(r["bom"], newline="", encoding="utf-8") as f:
        bom = {row["Comment"]: sorted(row["Designator"].split(",")) for row in csv.DictReader(f)}
    assert bom == {"10k": ["R1", "R2", "R3"], "4k7": ["R4", "R5"], "IO": ["J1"]}, bom
