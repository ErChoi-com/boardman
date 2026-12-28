"""The formulas auto_place works its distances out from (pcb/bounds.py), each against a sum of its own: by hand from the physics,
or, for the heat, against a finite-difference sheet that knows the board's edges. No board and no placer in here."""
from __future__ import annotations

import math

import numpy as np
import pytest

from kicad_mcp.pcb import bounds as B
from kicad_mcp.pcb.place_rules import RULES, validate_rules

R = validate_rules(None)
T = {**B.TECH, "track": 0.2, "clearance": 0.15}


def _solved_sheet(watts, size, at, G, h, n):
    """T (C over air) on an n x n grid of a square board that conducts G W/K and loses 2h W/m2K, no heat through its edges."""
    d, t = size / n, np.zeros((n, n))
    src = np.zeros((n, n))
    src[int(at[1] / d), int(at[0] / d)] = watts
    loss = 2 * h * 1e-6 * d * d
    for _ in range(12000):          # successive over-relaxation, red and black cells in turn
        for colour in (0, 1):
            p = np.pad(t, 1, mode="edge")
            around = p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]
            sides = np.full((n, n), 4.0)
            sides[0] -= 1; sides[-1] -= 1; sides[:, 0] -= 1; sides[:, -1] -= 1          # noqa: E702
            edge = np.zeros((n, n))
            edge[0] += t[0]; edge[-1] += t[-1]; edge[:, 0] += t[:, 0]; edge[:, -1] += t[:, -1]          # noqa: E702
            new = (G * (around - edge) + src) / (G * sides + loss)
            mask = np.add.outer(np.arange(n), np.arange(n)) % 2 == colour
            step = np.where(mask, new - t, 0)
            t += 1.9 * step
        if np.abs(step).max() < 1e-7:
            break
    return t, d


def test_the_warmth_beside_a_part_is_what_a_solved_sheet_gives():
    """Within 10 % from 5 to 30 mm of a part in the middle of a 200 mm board. On a small board the edges hold the heat in: 2 W in
    the middle of 60 mm make every place warmer than the formula says, which is why its docstring says so."""
    G, l = B.sheet(R, T)
    t, d = _solved_sheet(2.0, 200, (100, 100), G, R["air_w_m2k"], 160)
    mid = int(100 / d)
    for r in (5, 10, 20, 30):
        k = round(r / d)
        want = B.rise(2.0, k * d, R, T)
        assert t[mid, mid + k] == pytest.approx(want, rel=0.10), (r, t[mid, mid + k], want)
    small, d = _solved_sheet(2.0, 60, (30, 30), G, R["air_w_m2k"], 60)
    assert small[30, 40] > 1.5 * B.rise(2.0, 10, R, T)
    # what all of it takes away is what is put in
    assert 2 * R["air_w_m2k"] * 1e-6 * small.sum() * d * d == pytest.approx(2.0, rel=0.01)


def test_the_gap_for_heat_is_where_the_warmth_has_fallen_far_enough():
    for watts, limit in ((0.5, 10), (2, 10), (2, 5), (0.01, 10)):
        r = B.cooler_than(limit, watts, R, T)
        if r:
            assert B.rise(watts, r, R, T) == pytest.approx(limit, rel=1e-3)
        else:
            assert B.rise(watts, 0.1, R, T) <= limit
    assert B.cooler_than(5, 2, R, T) > B.cooler_than(10, 2, R, T) > B.cooler_than(10, 1, R, T)
    thick = {**T, "copper_mm": 0.14}
    assert B.rise(2, 5, R, thick) < B.rise(2, 5, R, T)          # more copper spreads it


def test_k0_is_the_tables():
    for x, want in ((0.1, 2.4270690), (1.0, 0.4210244), (2.0, 0.1138939), (5.0, 0.0036911)):
        assert B.k0(x) == pytest.approx(want, rel=1e-5)


def test_a_track_over_its_plane_has_a_microstrips_inductance():
    """Against the thin-strip formula with its image, 0.2 ln(8 h / w + w / 4 h) nH per mm: within 10 %, as the
    track is thick too."""
    for w, h in ((0.2, 1.53), (0.2, 0.2), (0.5, 1.53)):
        nh, pf = B.per_mm(w, {**T, "height": h})
        assert nh == pytest.approx(0.2 * math.log(8 * h / w + w / (4 * h)), rel=0.10), (w, h)
        assert math.sqrt(nh * pf * 1e3) == pytest.approx(math.sqrt(3.1) / 0.2998, rel=0.06)      # ps/mm: er_eff about 3.1
    assert B.per_mm(0.2, {**T, "height": 0.2})[0] < B.per_mm(0.2, T)[0]        # the nearer plane


class _Part:
    def __init__(self, ref, role, pads, half):
        self.ref, self.role, self.pads, self.solid = ref, role, pads, [-half[0], -half[1], half[0], half[1]]


CAP = _Part("C1", "decap", [{"num": "1", "net": "+3V3", "lx": -0.775, "ly": 0, "w": .8, "h": .95}, {"num": "2", "net": "GND", "lx": 0.775, "ly": 0}], (1.2, .5))
CHIP = _Part("U1", "mcu", [{"num": "9", "net": "+3V3", "lx": -4.2, "ly": 0, "w": 1.5, "h": .3}], (4.95, 4.95))


def _cap(rules=None, facts=None, held=0.0, advice=3.0):
    return B.farthest(CAP, CAP.pads[0], CHIP, CHIP.pads[0], advice, {**R, **(rules or {})}, T, facts or {}, 0.5, held)


def test_a_capacitors_distance_is_what_the_dip_allows():
    got = _cap(advice=100)
    nh = B.per_mm(T["track"], T)[0]
    loop = (got["formula_mm"] + 1.55) * nh             # nH, the capacitor's own length with it
    dip = loop * 0.05 / 1.0                              # V: 50 mA in 1 ns
    assert dip == pytest.approx(0.05 * 3.3, rel=0.03)
    assert set(got["assumed"]) == {"pin_step_ma", "ripple_ratio", "pin_edge_ns"}      # the rail's name said its volts
    assert _cap({"pin_step_ma": 100.0}, advice=100)["at_most_mm"] < got["at_most_mm"]
    assert _cap()["by"] == "makers' advice" or got["formula_mm"] < 3
    # one that holds the rail longer may stand farther; one asked for less than the pads allow says so
    assert _cap(held=1e-6, advice=1e6)["formula_mm"] > 100 * got["formula_mm"]
    near = _cap({"pin_step_ma": 1000.0})
    assert near["by"] == "the pads' own size" and near["at_most_mm"] == pytest.approx(0.5 + 0.425 + 0.75 + B.GRID / math.sqrt(2), abs=0.1)


def test_volts_are_read_off_a_rails_name():
    assert [B.rail_volts(n) for n in ("+3V3", "+3.3VA", "VDD_1V8", "+12V", "VCC", "/pwr/+5V")] == [3.3, 3.3, 1.8, 12.0, None, 5.0]


def test_a_crystals_track_adds_no_more_than_its_load_can_take():
    y = _Part("Y1", "crystal", [{"num": "1", "net": "XI", "lx": -1.1, "ly": 0}], (1.6, 1.25))
    u = _Part("U1", "mcu", [{"num": "5", "net": "XI", "lx": -4.2, "ly": 0}], (4.95, 4.95))
    got = B.farthest(y, y.pads[0], u, u.pads[0], 1e6, {**R, "xtal_stray_pf": 2.0}, T, {}, 0.5)
    pf = B.per_mm(T["track"], T)[1]
    assert got["formula_mm"] * pf / 2 == pytest.approx(2.0, rel=0.02)     # two arms in series: half is seen
    known = {"crystals": {"Y1": {"load_pf": 8.0, "want": "8 pF +-5 %"}}}
    assert B.farthest(y, y.pads[0], u, u.pads[0], 1e6, R, T, known, 0.5)["formula_mm"] * pf / 2 == pytest.approx(0.4, rel=0.05)


def test_voltage_drop_by_ohms_law():
    got = B.fed_from("+5V", 1.0, R, T, {"volts": {"+5V": 5.0}})
    width = got["inputs"]["track_mm"]
    ohm = B.RHO_CU * got["at_most_mm"] / (width * T["foil"])
    assert ohm * 1.0 == pytest.approx(0.02 * 5.0, rel=0.03)


def test_a_sensitive_pin_by_the_charge_a_neighbour_puts_on_it():
    pf = B.per_mm(T["track"], T)[1] * R["side_coupling"]
    c = B.sensitive(None, 100e-12, 3.3, 1.0, 1e6, R, T)
    assert 3.3 * c["formula_mm"] * pf / 100 * 1e3 == pytest.approx(R["sense_mv"], rel=0.02)          # mV on 100 pF
    r = B.sensitive(10e3, None, 12.0, 20.0, 1e6, R, T)
    assert 10e3 * 12 * r["formula_mm"] * pf * 1e-12 / 20e-9 * 1e3 == pytest.approx(R["sense_mv"], rel=0.05)
    assert B.sensitive(1e3, None, 12.0, 20.0, 1e6, R, T)["formula_mm"] == pytest.approx(10 * r["formula_mm"], rel=0.05)


def test_a_related_part_is_short_beside_the_edge_and_protection_by_the_discharge():
    nh, pf = B.per_mm(T["track"], T)
    got = B.related(False, {**R, "related_max_mm": 1e6}, T)
    assert got["formula_mm"] * math.sqrt(nh * pf * 1e3) == pytest.approx(1000 / B.SHORT, rel=0.02)          # ps, of a 1 ns edge
    esd = B.related(True, {**R, "related_max_mm": 1e6}, T)
    assert esd["formula_mm"] * nh * 30 / 0.8 == pytest.approx(R["esd_over_v"], rel=0.02)
    assert B.related(False, R, T)["by"] == "our default" and B.related(True, R, T)["by"] == "formula"


def test_the_bend_an_edge_makes_dies_away_with_the_boards_thickness():
    gap = B.bend_clear(R, T)
    strain = R["edge_strain_ue"] * math.exp(-gap / T["thick"])
    assert strain == pytest.approx(6 * T["thick"] * 1 / 90 ** 2 * 1e6, rel=1e-6)          # 1 mm over 90 mm, three points
    assert B.bend_clear({**R, "edge_strain_ue": 500.0}, T) == 0.0


def test_two_coils_and_a_loop_by_the_dipoles_field():
    v = 12 * 12 * 8.0
    r = B.coils_apart(v, v, R)
    assert v / (4 * math.pi * r ** 3) == pytest.approx(R["coil_coupling"])
    far = B.coil_to_loop(v, 33e-6, 12.0, 8.0, R)         # mm
    moment_v = math.sqrt(v * 1e-9 / (B.U0 * 33e-6)) * 12.0 * B.U0        # the coil's field energy as a dipole, times its rate
    assert moment_v / (4 * math.pi * (far * 1e-3) ** 3) * 8e-6 * 1e3 == pytest.approx(R["pickup_mv"], rel=0.01)


def test_spacing_for_volts_is_ipc_2221s():
    """Column A6 of its table 6-1: 0.13 to 15 V and 30 V 0.25, 0.4 to 50 and 100 V 0.5, 0.8 to 300 V."""
    assert [round(B.spacing_for_volts(v), 2) for v in (12, 48, 90, 300)] == [0.13, 0.4, 0.5, 0.8]


def test_every_input_of_a_formula_is_a_rule_that_says_what_it_is():
    for name, (default, *_, what) in B.INPUTS.items():
        assert RULES[name][0] == default and len(what) > 10
