"""Every number or "passed" these tools give agrees with a source that shares no code with them.

Each test here plants a known fault, or a circuit whose answer is known exactly, that a tool misses or gets
wrong: the reference is a closed form, an exact solution, KiCad's own export or the part's datasheet."""
from __future__ import annotations

import csv
import math
from pathlib import Path

import pcbnew

import _validation as V
from quality import properties as P

from kicad_mcp.calc import calculators as C
from kicad_mcp.checks.check_voltages import check_voltages
from kicad_mcp.checks.design_check import check_board, check_design


# ------------------------------------------------------------------ part values
def test_part_values_are_read_as_kicad_reads_them(work):
    """Catches a megohm read as a milliohm (SPICE's 'M' is milli, a schematic's is mega), '10 k' read as
    10 ohm and '100 nF' as 100 F: KiCad's SPICE export of the same Values gives 1Meg, 10k and 100n."""
    for i, (r, c, hz) in enumerate([("1M", "10n", 15.9155), ("10 k", "100n", 159.155), ("10k", "100 nF", 159.155),
                                    ("1k", "10µF", 15.9155), ("2.2MΩ", "1n", 72.3432)]):
        sch = V.schematic(work / str(i), {"R1": r, "C1": c, "R2": "10k", "R3": "10k"},
                          {"+3V3": ["R2.1"], "IN": ["R2.2", "R3.1", "R1.1"], "FILT": ["R1.2", "C1.1"],
                           "GND": ["C1.2", "R3.2"]})
        found = check_design(sch, {"filters": {"FILT": [1, 1e6]}})["findings"]
        got = [f["value"] for f in found if f["check"].startswith("filter")]
        assert len(got) == 1 and abs(got[0] / hz - 1) < 0.02, f"R {r}, C {c}: corner {got} Hz, 1/(2 pi R C) = {hz}"


# ------------------------------------------------------------------ DC voltages
def test_a_net_behind_a_part_with_no_model_is_not_given_a_voltage(work):
    """Catches a supply behind a fuse, a ferrite bead or a Schottky diode reported as a known 0 V: the part
    is dropped from the simulation, so the net must be near 5 V or listed as unknown."""
    for ref, p, near in [("F1", "500mA", "1"), ("FB1", "600R", "1"), ("D1", ("Device:D_Schottky", "SS34"), "2")]:
        far = "2" if near == "1" else "1"       # a diode's pin 2 is its anode
        sch = V.schematic(work / ref, {ref: p, "R1": "10k"}, {"+5V": [f"{ref}.{near}"], "OUT": [f"{ref}.{far}", "R1.1"],
                                                               "GND": ["R1.2"]})
        r = check_voltages(sch)
        assert "OUT" in r["unknown"] or r["nets"]["OUT"] > 4, f"{ref} {p}: OUT = {r['nets'].get('OUT')} V, as known"


def test_a_net_a_transistor_switches_is_not_given_a_voltage(work):
    """Catches a false OK: an N-channel FET held on by 5 V on its gate pulls OUT to ground, but it is dropped
    from the simulation, so OUT is reported as 5 V and passes a check that wants 5 V."""
    sch = V.schematic(work / "p", {"R1": "10k", "Q1": ("Transistor_FET:2N7002", "2N7002"), "R2": "1k"},
                      {"+5V": ["R1.1", "R2.1", "Q1.1"], "OUT": ["R1.2", "Q1.3"], "GND": ["Q1.2", "R2.2"]})
    r = check_voltages(sch, expect={"OUT": [4.5, 5.5]})
    assert not r["passed"] or "OUT" in r["unknown"], f"OUT is near 0 V; reported {r['nets'].get('OUT')} V, passed"


# ------------------------------------------------------------------ known design faults
def test_lmr16006_output_uses_the_datasheet_reference(work):
    """Catches a wrong reference voltage in the built-in table: the LMR16006's is 0.765 V (TI datasheet), so
    56k / 10k gives 5.05 V and 52.3k / 10k gives 4.77 V, not 5.28 V and 4.98 V."""
    for i, (top, volts) in enumerate([("56k", 0.765 * 6.6), ("52.3k", 0.765 * 6.23)]):
        sch = V.schematic(work / str(i), {"U1": ("Regulator_Switching:LMR16006YQ", "LMR16006Y"), "R1": top, "R2": "10k"},
                          {"+5V": ["R1.1"], "FB": ["R1.2", "R2.1", "U1.3"], "GND": ["R2.2", "U1.2"]})
        got = [f["value"] for f in check_design(sch, {})["findings"] if f["check"] == "regulator_output"]
        assert len(got) == 1 and abs(got[0] - volts) < 0.02, f"{top}: {got} V, want {volts:.3f} V"


def test_an_led_with_no_resistor_does_not_pass(work):
    """Catches a red LED straight across 3.3 V counted as a warning: check_design and check_board pass it."""
    sch = V.schematic(work / "p", {"D1": "red", "C1": "100n"}, {"+3V3": ["D1.2", "C1.1"], "GND": ["D1.1", "C1.2"]})
    assert not check_design(sch, {})["passed"], "an LED with nothing to limit its current passed"


def test_type_c_cc_pins_sharing_one_resistor_do_not_pass(work):
    """Catches CC1 and CC2 tied to one 5.1k: an e-marked cable then reads as an audio accessory and the port
    gets no power. USB Type-C wants a separate Rd on each pin; the check reports 5100 ohm, ok."""
    sch = V.schematic(work / "p", {"J1": ("Connector:USB_C_Receptacle_USB2.0_16P", "USB"), "R1": "5.1k"},
                      {"CC": ["J1.A5", "J1.B5", "R1.1"], "GND": ["R1.2", "J1.A1"]})
    r = check_design(sch, {})
    ok = [f for f in r["findings"] if f["check"] == "usb_cc_rd" and f["ok"]]
    assert not r["passed"] or not ok, f"one Rd shared by both CC pins passed: {ok}"


def test_swapped_i2c_lines_are_noticed(work):
    """Catches a sensor's SDA wired to the net the intent calls the bus clock, and its SCL to the data net:
    every check passes with nothing said, so the bus is dead on arrival."""
    nets = {"+3V3": ["R1.1", "R2.1", "U1.6", "U1.8", "U1.2"], "I2C_SCL": ["R1.2", "U1.3"], "I2C_SDA": ["R2.2", "U1.4"],
            "GND": ["U1.1", "U1.7", "U1.5"]}
    sch = V.schematic(work / "p", {"U1": ("Sensor:BME280", "BME280"), "R1": "4.7k", "R2": "4.7k"}, nets)
    r = check_board(sch, intent={"i2c": {"I2C_SCL": {"mode": "fast", "cb_pf": 50}, "I2C_SDA": {"mode": "fast", "cb_pf": 50}}},
                    skip=["erc", "stress", "analog", "drawing", "pcb", "copper"])
    said = r["failures"] + [w for s in r["sections"].values() for w in s["warnings"]]
    assert any("I2C_S" in x and "rise" not in x for x in said), f"SDI on I2C_SCL and SCK on I2C_SDA: {said}"


# ------------------------------------------------------------------ impedance
def test_an_inner_track_near_one_plane_is_not_treated_as_centred(work):
    """Catches a wrong OK on a 4-layer board: 0.15 mm on In1, 0.21 mm from one plane and 1.065 mm from the
    other, is reported as 78 ohm. The far plane can only lower Z0, so it is below the same strip over the
    near plane alone in solid FR4: Hammerstad's 60 ln(8 h/w + w/4h) / sqrt(er) = 69 ohm (a field solution: 60)."""
    from kicad_mcp.explore.layout_checks import check_impedance
    from kicad_mcp.pcb.pcb_models_stackup import set_stackup
    path = work / "b.kicad_pcb"
    b = V.new_board(path, ["SIG"], layers=4)
    V.track(b, "SIG", pcbnew.In1_Cu, (105, 60), (145, 60), 0.15)
    pcbnew.SaveBoard(str(path), b)
    set_stackup(str(path), copper_layers=4, dielectrics=[
        {"index": i, "thickness_mm": h, "epsilon_r": 4.5} for i, h in ((1, 0.2104), (2, 1.065), (3, 0.2104))])
    most = 60 * math.log(8 * 0.2104 / 0.15 + 0.15 / 4 / 0.2104) / math.sqrt(4.5)
    z = check_impedance(str(path), {"SIG": 80})["findings"][0]["z_ohm"]
    assert z <= most, f"{z} ohm, but it can not be above {most:.1f}"


def test_impedance_is_not_judged_with_no_plane(work):
    """Catches a wrong OK: a microstrip on a board with no copper under it has no such impedance, yet
    check_impedance reports 49 ohm against 50 and passes."""
    from kicad_mcp.explore.layout_checks import check_impedance
    path = work / "b.kicad_pcb"
    b = V.new_board(path, ["SIG"])
    V.track(b, "SIG", pcbnew.F_Cu, (105, 60), (145, 60), 2.9)
    pcbnew.SaveBoard(str(path), b)
    r = check_impedance(str(path), {"SIG": 50})
    assert not r["passed"] or r["not_checked"], f"no plane anywhere on the board: {r['findings']}"


def test_differential_impedance_of_close_pairs():
    """Catches the coupling factor 1 - 0.347 exp(-2.9 s/b) used for gaps too small for it, with no notice:
    18 % high at s/b 0.1. Reference: Cohn's exact solution for zero-thickness coupled strips."""
    def gen(rng):
        b = rng.choice([0.4, 0.6, 1.0])
        return b * rng.uniform(0.15, 1.0), b * rng.uniform(0.1, 1.0), b, rng.uniform(3, 5)

    P.matches_reference(lambda g: C.calc_impedance(g[0], "diff_stripline", g[2], g[3], 0, g[1])["zdiff_ohm"],
                        lambda g: V.cohn_coupled(*g), gen, eq=lambda a, b: abs(a / b - 1) < 0.05, seeds=range(60))


# ------------------------------------------------------------------ calculators
def test_trace_width_says_when_it_is_outside_ipc2221():
    """Catches 100 A answered with a 174 mm trace and no notice: the fit holds to 35 A outside, 17.5 A inside,
    100 C and 400 mil (KiCad's calculator states the same limits)."""
    inside = set(C.calc_trace_width(1, 10))
    for amps, rise, layer in ((100, 10, "external"), (30, 10, "internal"), (5, 150, "external")):
        extra = set(C.calc_trace_width(amps, rise, 1, layer)) - inside
        assert extra, f"{amps} A, {rise} C, {layer}: answered with nothing said about the range"


def test_electrical_spacing_a5_at_300_v():
    """Catches the A5 column of IPC-2221 table 6-1 off by one band: 251-300 V is 0.4 mm, as in KiCad's
    calculator; 0.8 mm starts at 301 V."""
    from kicad_mcp.calc.calculators_more import IPC2221B_SPACING_MM, SPACING_BAND_TOP_V
    a5 = dict(zip(SPACING_BAND_TOP_V, IPC2221B_SPACING_MM["A5"]))
    assert (a5[250], a5[300], a5[500]) == (0.4, 0.4, 0.8)


# ------------------------------------------------------------------ lengths and pairs
def test_the_reported_pair_gap_is_the_gap(work):
    """Catches net_lengths giving a pair's gap 0.02 mm too small at every width: the tracks here are drawn
    exactly s apart, edge to edge."""
    from kicad_mcp.pcb.highspeed import net_lengths
    for i, (w, s) in enumerate(((0.3, 0.2), (0.25, 0.1), (0.8, 0.15), (0.2, 0.6))):
        path = work / f"{i}.kicad_pcb"
        b = V.new_board(path, ["USB_D+", "USB_D-"])
        V.track(b, "USB_D+", pcbnew.F_Cu, (105, 60), (145, 60), w)
        V.track(b, "USB_D-", pcbnew.F_Cu, (105, 60 + w + s), (145, 60 + w + s), w)
        pcbnew.SaveBoard(str(path), b)
        gap = net_lengths(str(path))["pairs"][0]["gap_mm"]
        assert abs(gap - s) < 0.011, f"width {w}: gap {gap} mm, drawn {s}"


def test_the_length_of_an_unknown_net_is_an_error(work):
    """Catches a misspelt net name answered with 0 mm, which reads as an unrouted net."""
    from kicad_mcp.pcb.highspeed import net_lengths
    path = work / "b.kicad_pcb"
    pcbnew.SaveBoard(str(path), V.new_board(path, ["CLK"]))
    try:
        r = net_lengths(str(path), ["CLOCK"])
    except (KeyError, ValueError):
        return
    assert "CLOCK" not in r["nets"], f"a net that is not on the board: {r['nets']}"


# ------------------------------------------------------------------ order files
def _package(work, parts):
    from kicad_mcp.output.fab import fab_package
    path = work / "b.kicad_pcb"
    b = V.new_board(path)
    for p in parts:
        V.part(b, *p)
    pcbnew.SaveBoard(str(path), b)
    r = fab_package(str(path), waive=["all"])
    assert r["ok"], r
    with open(r["cpl"], newline="", encoding="utf-8") as f:
        return r, {row["Designator"]: row for row in csv.DictReader(f)}, Path(r["bom"]).read_text(encoding="utf-8")


def test_placement_is_the_part_centre_at_any_angle(work):
    """Catches a SOT-23 turned 45 degrees placed 0.48 mm off: the centre was taken from the pads' upright
    box after rotation, which moves with the angle. KiCad's position file gives (130, -60) at every angle."""
    at = [0, 45, 90, 30, 200]
    _, rows, _ = _package(work, [("Package_TO_SOT_SMD", "SOT-23", f"Q{i}", "AO3400", 110 + 7 * i, 60, a)
                                 for i, a in enumerate(at)])
    off = {a: round(math.hypot(float(rows[f"Q{i}"]["Mid X"]) - (110 + 7 * i), float(rows[f"Q{i}"]["Mid Y"]) + 60), 3)
           for i, a in enumerate(at)}
    assert max(off.values()) < 0.01, f"distance from the part's centre by angle: {off}"


def test_a_part_left_out_of_the_order_is_named(work):
    """Catches an LED called HL1 or a heater called HTR1 silently missing from the BOM and the placement file:
    every reference starting with H is taken for a mounting hole, and the answer does not say so."""
    r, rows, bom = _package(work, [("LED_SMD", "LED_0603_1608Metric", "HL1", "red", 110, 60),
                                   ("Resistor_SMD", "R_0603_1608Metric", "R1", "10k", 120, 60)])
    assert ("HL1" in rows and "HL1" in bom) or "HL1" in str(r), "HL1 is in neither file, and the answer does not say so"


def test_an_open_supply_pin_is_noticed(work):
    """Catches a sensor whose VDD and second GND pin are marked no-connect: ERC is quiet about a marked pin,
    and check_voltages, which looks for chips with a dead supply pin, says nothing either."""
    sch = V.schematic(work / "p", {"U1": ("Sensor:BME280", "BME280")}, {"+3V3": ["U1.6"], "GND": ["U1.1"]},
                      nc=["U1.8", "U1.7", "U1.2", "U1.3", "U1.4", "U1.5"])
    r = check_voltages(sch)
    assert "U1" in str(r["violations"]) + str(r["warnings"]), f"VDD (pin 8) is open: {r['violations']}, {r['warnings']}"


def test_an_order_needs_the_board_to_match_the_schematic(work):
    """Catches fab_package answering ok and writing the order for a board that is missing a capacitor the
    schematic has, or carries another resistor value: KiCad's own parity check reports both."""
    import shutil

    from kicad_mcp.output.fab import fab_package
    good = V.good_board(work / "good")
    assert fab_package(str(good))["ok"], "the unchanged board"
    passed = []
    for name in ("no C1", "R1 999k"):
        d = work / name.replace(" ", "_")
        shutil.copytree(good.parent, d, ignore=shutil.ignore_patterns("fab"))
        pcb = d / good.name
        b = pcbnew.LoadBoard(str(pcb))
        if name == "no C1":
            b.Delete(b.FindFootprintByReference("C1"))
        else:
            b.FindFootprintByReference("R1").SetValue("999k")
        pcbnew.SaveBoard(str(pcb), b)
        r = fab_package(str(pcb))
        if r["ok"] and "schematic" not in " ".join(r["notes"]):
            passed.append(name)
    assert not passed, f"ordered with nothing said: {passed}"
