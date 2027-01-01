"""check_copper follows each power net's current through the copper actually drawn (tracks, vias,
thermal spokes, filled zones) and fails exactly when a piece of copper carries more than IPC-2221
allows or a load sees more drop (rail plus ground return) than the intent allows.

A copper check that signs off a starved load is worse than none. The usual ways to get it wrong:
the conductor taken at 20 C instead of at its working temperature, the ground return left out of
the drop, a load spread evenly over its consumers (passes boards where one part draws the whole
budget), a via's length or plating wrong, a regulator's pins taken for the wrong end of the
current, two tracks in parallel counted once, a zone's sheet resistance or a neck in it missed,
thermal spokes treated as solid copper, a break in the copper passing silently, a stale zone fill
trusted. Every number here is worked out by hand from the geometry and the intent.

Boards are built with the server's own tools: schematic -> sync -> move -> tracks / vias / zones.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.app import forget, load
from kicad_mcp.sch import schematic as SC
from kicad_mcp.pcb.board import move_footprint, set_board_outline
from kicad_mcp.design.project import create_project
from kicad_mcp.pcb.routing import add_track, add_via, add_zone, delete_tracks, fill_zones
from kicad_mcp.design.sync import sync_pcb_from_schematic

ALLOWED = (ValueError, TypeError, KeyError)
RHO20, ALPHA = 1.724e-8, 0.00393     # annealed copper (IACS) at 20 C, and its temperature coefficient
TA = 40.0                            # stress.AMBIENT_C_MAX, written out: the test must notice it changing
DT_DEFAULT, DROP_DEFAULT = 10.0, 0.02
K_OUTER = 0.048                      # IPC-2221 outer-layer constant (I = k dT^0.44 A^0.725, A in mil^2)
MIL = 0.0254
HDR = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
_n = [0]


def _C():
    from kicad_mcp.checks import copper_check  # late: written alongside this test
    return copper_check


def _rho(T):
    return RHO20 * (1 + ALPHA * (T - 20))


def _R(L, w, t, T):
    """ohm: a track L mm long, w mm wide, t mm thick at T C."""
    return _rho(T) * (L * 1e-3) / (w * 1e-3 * t * 1e-3)


def _ipc(area_mm2, dT, k=K_OUTER):
    return k * dT ** 0.44 * (area_mm2 / MIL ** 2) ** 0.725


def _ap(a, b, rel=2e-3, abs_=1e-12):
    return abs(a - b) <= max(rel * max(abs(a), abs(b)), abs_)


def _t(board, layer="F.Cu"):
    from kicad_mcp.calc.calculators import board_stackup
    return next(s["thickness_mm"] for s in board_stackup(board) if s["name"] == layer)


def _between(board, a="F.Cu", b="B.Cu"):
    """Barrel length between two copper layers: everything in the stack strictly between them."""
    from kicad_mcp.calc.calculators import board_stackup
    st = board_stackup(board)
    i, j = sorted((next(k for k, s in enumerate(st) if s["name"] == n) for n in (a, b)))
    return sum(s["thickness_mm"] for s in st[i + 1:j])


def _proj(work, parts, where, footprints=()):
    """parts: [(ref, lib symbol, footprint, value, {pin: net})]; where: {ref: (x, y)};
    footprints: create_footprint arguments, made in the project first. -> (sch, pcb)."""
    from kicad_mcp.lib.custom_parts import create_footprint
    _n[0] += 1
    p = create_project(str(work / f"cu{_n[0]}"), "cu")
    sch, pcb = p["schematic"], p["board"]
    for f in footprints:
        create_footprint(p["project"], **f)
    for i, (ref, sym, fp, val, pins) in enumerate(parts):
        SC.add_symbol(sch, sym, 40 + 40 * i, 50, ref=ref, value=val, footprint=fp)
        for pin, net in pins.items():
            if net.startswith(("+", "GND")):
                SC.connect_power(sch, f"{ref}.{pin}", net)
            else:
                SC.label_pin(sch, f"{ref}.{pin}", net)
    set_board_outline(pcb, 100, 95, 70, 40)
    sync_pcb_from_schematic(sch)
    for ref, (x, y) in where.items():
        move_footprint(pcb, ref, x, y)
    return sch, pcb


def _hdr(ref, a="+5V", b="GND"):
    return (ref, "Connector_Generic:Conn_01x02", HDR, ref, {"1": a, "2": b})


def _intent(c, loads, feeds=None, rails=None):
    cu = {k: c[k] for k in ("temp_rise_c", "drop_max") if k in c}
    if feeds:
        cu["feeds"] = feeds
    return {"rails": rails or {"+5V": {"nom": 5, "min": 4.75, "max": 5.25}}, "sources": ["+5V"],
            "loads": loads, "copper": cu, **({"ambient_c_max": c["ta"]} if "ta" in c else {})}


def _worst(res, check, net):
    fs = [f for f in res["findings"] if f["check"] == check and f["net"] == net]
    assert fs, f"no {check} finding for {net}: {res['findings']}"
    return max(fs, key=lambda f: f["value"] / f["limit"])


# ----------------------------------------------------------------------------- one track out, one back
def _pair(work, w5=0.5, wg=1.0, L=30.0):
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (110 + L, 110)})
    add_track(pcb, [[110, 110], [110 + L, 110]], width_mm=w5, layer="F.Cu", net="+5V")
    add_track(pcb, [[110, 112.54], [110 + L, 112.54]], width_mm=wg, layer="B.Cu", net="GND")
    return sch, pcb


def test_track_drop_and_current_are_the_hand_formula(work):
    w5, wg, L = 0.5, 1.0, 30.0
    sch, pcb = _pair(work, w5, wg, L)
    t5, tg = _t(pcb, "F.Cu"), _t(pcb, "B.Cu")

    def gen(rng):
        return {"i": rng.choice([0.05, 0.5, 1.5, 3.0]), "temp_rise_c": rng.choice([5.0, 10.0, 20.0, 40.0]),
                "drop_max": rng.choice([0.002, 0.01, 0.02, 0.05]), "ta": rng.choice([25.0, 40.0, 70.0])}

    def check(c):
        res = _C().check_copper(sch, _intent(c, {"+5V": {"J2": c["i"]}}, feeds={"+5V": "J1"}))
        T = c["ta"] + c["temp_rise_c"]
        r5, rg = _R(L, w5, t5, T), _R(L, wg, tg, T)
        d = res["drops"]["J2"]
        assert d["net"] == "+5V"
        assert _ap(d["rail_v"], c["i"] * r5), (d, c["i"] * r5)
        assert _ap(d["gnd_v"], c["i"] * rg), (d, c["i"] * rg)
        assert _ap(d["total_v"], c["i"] * (r5 + rg))
        assert _ap(d["limit_v"], c["drop_max"] * 5.0)
        assert d["ok"] == (c["i"] * (r5 + rg) <= c["drop_max"] * 5.0)
        for net, w, t in (("+5V", w5, t5), ("GND", wg, tg)):
            f = _worst(res, "track_current", net)
            lim = _ipc(w * t, c["temp_rise_c"])
            assert _ap(f["value"], c["i"]) and _ap(f["limit"], lim), (net, f, lim)
            assert f["ok"] == (c["i"] <= lim)
        want = d["ok"] and all(c["i"] <= _ipc(w * t, c["temp_rise_c"]) for w, t in ((w5, t5), (wg, tg)))
        assert res["passed"] == want, (res["passed"], want, [f for f in res["findings"] if not f["ok"]], res["needs"])
    P.for_all(gen, check, seeds=range(8))


def test_parallel_tracks_halve_and_a_via_adds_its_barrel(work):
    L, w = 30.0, 0.5
    sch, pcb = _pair(work, w, 2.0, L)
    for _ in range(2):          # drawn again on itself, the track is no more copper
        add_track(pcb, [[110, 110], [110 + L, 110]], width_mm=w, layer="F.Cu", net="+5V")
    once = _C().check_copper(sch, _intent({"i": 1.0, "drop_max": 0.05}, {"+5V": {"J2": 1.0}}, feeds={"+5V": "J1"}))
    assert _ap(once["drops"]["J2"]["rail_v"], _R(L, w, _t(pcb), TA + 10)) and _ap(_worst(once, "track_current", "+5V")["value"], 1.0)
    add_track(pcb, [[110, 110], [110 + L, 110]], width_mm=w, layer="B.Cu", net="+5V")  # a second one, on the other side
    c = {"i": 1.0, "temp_rise_c": 10.0, "drop_max": 0.05}
    T = TA + c["temp_rise_c"]
    t5, tg = _t(pcb), _t(pcb, "B.Cu")
    res = _C().check_copper(sch, _intent(c, {"+5V": {"J2": 1.0}}, feeds={"+5V": "J1"}))
    assert _ap(res["drops"]["J2"]["rail_v"], _R(L, w, t5, T) / 2)
    assert _ap(_worst(res, "track_current", "+5V")["value"], 0.5)
    assert _ap(res["drops"]["J2"]["gnd_v"], _R(L, 2.0, tg, T))

    # the +5V path again, now F.Cu -> via -> B.Cu (the B.Cu GND return moves to F.Cu, out of the way);
    # short and wide, so the via's barrel is a good part of the drop and an error in it shows
    L, w = 5.0, 2.0
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (110 + L, 110)})
    xv, drill, size = 111.6, 0.3, 0.6
    add_track(pcb, [[110, 110], [xv, 110]], width_mm=w, layer="F.Cu", net="+5V")
    add_via(pcb, xv, 110, net="+5V", size_mm=size, drill_mm=drill)
    add_track(pcb, [[xv, 110], [110 + L, 110]], width_mm=w, layer="B.Cu", net="+5V")
    add_track(pcb, [[110, 112.54], [110 + L, 112.54]], width_mm=2.0, layer="F.Cu", net="GND")
    res = _C().check_copper(sch, _intent(c, {"+5V": {"J2": 1.0}}, feeds={"+5V": "J1"}))
    plating = 0.025
    barrel = math.pi / 4 * (drill ** 2 - (drill - 2 * plating) ** 2)
    rv = _rho(T) * _between(pcb) * 1e-3 / (barrel * 1e-6)
    want = _R(xv - 110, w, _t(pcb), T) + rv + _R(110 + L - xv, w, _t(pcb, "B.Cu"), T)
    assert _ap(res["drops"]["J2"]["rail_v"], want), (res["drops"]["J2"], want)
    v = _worst(res, "via_current", "+5V")
    assert _ap(v["value"], 1.0) and _ap(v["limit"], _ipc(barrel, c["temp_rise_c"]))

    # a break: the via gone, J2 is no longer fed through copper -> a failure, never a pass
    from kicad_mcp.app import load
    b = load(pcb)
    via = next(t for t in b.GetTracks() if t.GetClass() == "PCB_VIA")
    from kicad_mcp.pcb.pcb_more import delete_items
    delete_items(pcb, [via.m_Uuid.AsString()])
    res = _C().check_copper(sch, _intent(c, {"+5V": {"J2": 1.0}}, feeds={"+5V": "J1"}))
    assert not res["passed"]
    assert any(f["check"] == "copper_open" and "J2" in f["item"] and not f["ok"] for f in res["findings"]), res


def test_an_inner_track_carries_half_and_a_curve_is_as_long_as_its_arc(work):
    """+5V out on the top with a bend of r mm in it, the ground back on a layer of a 4-layer board. An outer track's limit
    is 0.048 dT^0.44 A^0.725, an inner one's, wrapped in laminate, 0.024 ... (IPC-2221); a bend through an angle a is r a long.
    Catches: inner layers rated as outer ones (twice what they carry), a bend counted as its chord, its radius alone or
    its angle in degrees."""
    from kicad_mcp.pcb.pcb_vias_arcs import add_arc_track
    from kicad_mcp.pcb.routing import set_copper_layers

    def gen(rng):
        return {"back": rng.choice(["In1.Cu", "In2.Cu", "B.Cu"]), "wg": rng.choice([0.4, 0.8]), "r": rng.choice([3.0, 5.0, 8.0]),
                "a": rng.choice([60, 90, 180, 250]), "i": rng.choice([0.6, 1.4])}

    def check(c):
        w, r, a = 0.5, c["r"], math.radians(c["a"])
        # the bend's ends on y = 110, its middle above them; the straight tracks reach it from both sides
        half, x0 = r * math.sin(a / 2), 124.0
        cy, xe = 110 + r * math.cos(a / 2), x0 + 2 * half + 8
        sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (112, 110), "J2": (xe, 110)})
        set_copper_layers(pcb, 4)
        add_track(pcb, [[112, 110], [x0, 110]], width_mm=w, layer="F.Cu", net="+5V")
        add_arc_track(pcb, [x0, 110], [x0 + half, cy - r], [x0 + 2 * half, 110], width_mm=w, net="+5V")
        add_track(pcb, [[x0 + 2 * half, 110], [xe, 110]], width_mm=w, layer="F.Cu", net="+5V")
        add_track(pcb, [[112, 112.54], [xe, 112.54]], width_mm=c["wg"], layer=c["back"], net="GND")
        it = {"temp_rise_c": 10.0, "drop_max": 0.05}
        res = _C().check_copper(sch, _intent(it, {"+5V": {"J2": c["i"]}}, feeds={"+5V": "J1"}))
        T, d = TA + 10.0, res["drops"]["J2"]
        out = _R(x0 - 112 + r * a + 8, w, _t(pcb), T)
        assert _ap(d["rail_v"], c["i"] * out), (d, c["i"] * out)
        assert _ap(d["gnd_v"], c["i"] * _R(xe - 112, c["wg"], _t(pcb, c["back"]), T)), d
        lim = _ipc(c["wg"] * _t(pcb, c["back"]), 10.0, K_OUTER if c["back"] == "B.Cu" else K_OUTER / 2)
        f = _worst(res, "track_current", "GND")
        assert _ap(f["limit"], lim) and f["ok"] == (c["i"] <= lim), (f, lim)
        assert _ap(_worst(res, "track_current", "+5V")["limit"], _ipc(w * _t(pcb), 10.0))
    P.for_all(gen, check, seeds=range(8))


def test_an_unplaced_load_is_put_at_the_worst_consumer(work):
    """1 A on +5V, not said where: J2 halfway along, J3 at the end. Spread evenly, J3 would see 1.5 IR;
    the whole amp at J3 (allowed by the intent, so possible) gives 2 IR. The check must take 2 IR."""
    L, w = 20.0, 0.4
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2"), _hdr("J3")],
                     {"J1": (110, 110), "J2": (110 + L, 110), "J3": (110 + 2 * L, 110)})
    for x0 in (110, 110 + L):
        add_track(pcb, [[x0, 110], [x0 + L, 110]], width_mm=w, layer="F.Cu", net="+5V")
        add_track(pcb, [[x0, 112.54], [x0 + L, 112.54]], width_mm=w, layer="B.Cu", net="GND")
    c = {"temp_rise_c": 10.0, "drop_max": 0.05}
    res = _C().check_copper(sch, _intent(c, {"+5V": 1.0}, feeds={"+5V": "J1"}))
    T = TA + 10.0
    R = _R(L, w, _t(pcb), T) + _R(L, w, _t(pcb, "B.Cu"), T)   # one segment out and back
    assert _ap(res["drops"]["J3"]["total_v"], 2 * R), (res["drops"], 2 * R)
    assert _ap(res["drops"]["J2"]["total_v"], R)
    assert "J1" not in res["drops"], "the feed is not a load"
    # the same amp named on J2 only: J3 draws nothing, so it sees J2's drop and no more
    res = _C().check_copper(sch, _intent(c, {"+5V": {"J2": 1.0}}, feeds={"+5V": "J1"}))
    assert _ap(res["drops"]["J2"]["total_v"], R) and _ap(res["drops"]["J3"]["total_v"], R)


def test_a_regulator_feeds_its_output_and_loads_its_input(work):
    """J1 5 V -> U1 AMS1117 (tab and pin 2 are one output) -> J2 draws I on +3V3. The +5V track carries
    I + iq into U1's VI pin; J2's ground return is measured against U1's GND pin, not J1's."""
    I, iq, w = 0.6, 0.005, 0.4
    ldo = ("U1", "Regulator_Linear:AMS1117-3.3", "Package_TO_SOT_SMD:SOT-223-3_TabPin2", "AMS1117-3.3",
           {"1": "GND", "2": "+3V3", "3": "+5V"})
    sch, pcb = _proj(work, [_hdr("J1"), ldo, _hdr("J2", "+3V3")],
                     {"J1": (110, 110), "U1": (130, 110), "J2": (145, 110)})
    F, B = "F.Cu", "B.Cu"
    p5 = [[110, 110], [118, 110], [118, 112.3], [126.85, 112.3]]
    p3 = [[133.15, 110], [145, 110]]
    ga = [[110, 112.54], [110, 116], [124, 116], [124, 107.7]]           # J1.2 -> via (B.Cu)
    gd = [[124, 107.7], [126.85, 107.7]]                                  # via -> U1.1 (F.Cu)
    ge = [[124, 107.7], [124, 104], [148, 104], [148, 112.54], [145, 112.54]]  # via -> J2.2 (B.Cu)
    add_track(pcb, p5, width_mm=w, layer=F, net="+5V")
    add_track(pcb, p3, width_mm=w, layer=F, net="+3V3")
    add_track(pcb, ga, width_mm=w, layer=B, net="GND")
    add_via(pcb, 124, 107.7, net="GND", size_mm=0.8, drill_mm=0.4)
    add_track(pcb, gd, width_mm=w, layer=F, net="GND")
    add_track(pcb, ge, width_mm=w, layer=B, net="GND")
    rails = {"+5V": {"nom": 5, "min": 4.75, "max": 5.25}, "+3V3": {"nom": 3.3, "min": 3.2, "max": 3.4}}
    it = _intent({"drop_max": 0.05}, {"+3V3": {"J2": I}}, feeds={"+5V": "J1"}, rails=rails)
    it["parts"] = {"U1": {"iq": iq}}
    res = _C().check_copper(sch, it)
    T = TA + DT_DEFAULT
    ln = lambda pts: sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))  # noqa: E731
    Rf = lambda pts: _R(ln(pts), w, _t(pcb, F), T)                       # noqa: E731
    Rb = lambda pts: _R(ln(pts), w, _t(pcb, B), T)                       # noqa: E731
    barrel = math.pi / 4 * (0.4 ** 2 - 0.35 ** 2)
    rv = _rho(T) * _between(pcb) * 1e-3 / (barrel * 1e-6)
    assert _ap(_worst(res, "track_current", "+5V")["value"], I + iq)
    assert _ap(_worst(res, "track_current", "+3V3")["value"], I)
    j2 = res["drops"]["J2"]
    assert j2["net"] == "+3V3"
    assert _ap(j2["rail_v"], I * Rf(p3)), (j2, I * Rf(p3))
    assert _ap(j2["gnd_v"], I * Rb(ge) - iq * (rv + Rf(gd))), (j2, I * Rb(ge) - iq * (rv + Rf(gd)))
    u1 = res["drops"]["U1"]
    assert u1["net"] == "+5V"
    assert _ap(u1["rail_v"], (I + iq) * Rf(p5))
    assert _ap(u1["gnd_v"], (I + iq) * Rb(ga) + iq * (rv + Rf(gd))), (u1, (I + iq) * Rb(ga) + iq * (rv + Rf(gd)))
    assert _ap(u1["limit_v"], 0.05 * 5.0) and _ap(j2["limit_v"], 0.05 * 3.3)


# ----------------------------------------------------------------------------- zones
def _strip(work, L, notch=None, W=2.0, conn="solid", spoke=None, I=1.0):
    """+5V as a W mm wide zone on B.Cu from J1 to J2 (L mm apart); GND a wide F.Cu track."""
    from kicad_mcp.pcb.pcb_more import edit_zone
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (110 + L, 110)})
    x0, x1, y0, y1 = 110 - W / 2, 110 + L + W / 2, 110 - W / 2, 110 + W / 2
    poly = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    if notch:  # bite the top half out over notch mm, centred
        xm = 110 + L / 2
        poly = [[x0, y0], [xm - notch / 2, y0], [xm - notch / 2, 110], [xm + notch / 2, 110],
                [xm + notch / 2, y0], [x1, y0], [x1, y1], [x0, y1]]
    add_zone(pcb, "+5V", layer="B.Cu", polygon_mm=poly, clearance_mm=0.3, min_width_mm=0.2, fill=False)
    edit_zone(pcb, net="+5V", pad_connection=conn, thermal_spoke_mm=spoke, thermal_gap_mm=0.5 if spoke else None)
    fill_zones(pcb)
    add_track(pcb, [[110, 112.54], [110 + L, 112.54]], width_mm=2.5, layer="F.Cu", net="GND")
    c = {"temp_rise_c": 10.0, "drop_max": 0.05}
    return sch, pcb, _C().check_copper(sch, _intent(c, {"+5V": {"J2": I}}, feeds={"+5V": "J1"}))


ZONE_REL = 0.1   # a raster of the fill: within 10 % of the sheet formula


def test_a_zone_strip_has_its_sheet_resistance_and_a_neck_raises_it(work):
    W, L = 2.0, 20.0
    _, pcb, r1 = _strip(work, L, W=W)
    _, _, r2 = _strip(work, 2 * L, W=W)
    T = TA + DT_DEFAULT
    rs = _rho(T) / (_t(pcb, "B.Cu") * 1e-3)                 # ohm per square
    got = r2["drops"]["J2"]["rail_v"] - r1["drops"]["J2"]["rail_v"]   # the pad ends cancel
    assert abs(got - rs * L / W) <= ZONE_REL * rs * L / W, (got, rs * L / W)
    s = 10.0
    _, _, rn = _strip(work, 2 * L, notch=s, W=W)
    extra = rn["drops"]["J2"]["rail_v"] - r2["drops"]["J2"]["rail_v"]
    assert extra >= (1 - ZONE_REL) * rs * s / W, (extra, rs * s / W)   # s mm at half width: s/W more squares


def test_thermal_spokes_carry_the_pad_current(work):
    spoke, T = 0.25, 10.0
    t = None
    for I, ok in ((0.05, True), (3.0, False)):
        _, pcb, res = _strip(work, 20.0, W=6.0, conn="thermal", spoke=spoke, I=I)
        t = t or _t(pcb, "B.Cu")
        f = _worst(res, "spoke_current", "+5V")
        assert I / 4 * (1 - 1e-6) <= f["value"] <= I * (1 + 1e-6), (f, I)
        assert _ap(f["limit"], _ipc(spoke * t, T))
        assert f["ok"] == ok and res["passed"] == ok, (f, res["passed"])
    # the same strip, solid: no spokes, and less drop than through four 0.25 mm spokes
    _, _, solid = _strip(work, 20.0, W=6.0, I=3.0)
    assert not [f for f in solid["findings"] if f["check"] == "spoke_current"]
    assert solid["drops"]["J2"]["rail_v"] < res["drops"]["J2"]["rail_v"]


def test_a_stale_zone_fill_fails(work):
    _, pcb, res = _strip(work, 20.0, W=2.0)
    assert res["passed"], res["findings"]
    move_footprint(pcb, "J2", 120, 107.46)   # J2's GND pin now sits in the +5V strip: a refill would cut around it
    from kicad_mcp.checks.design_check import _project  # noqa: F401  (the project still loads)
    sch = pcb.replace(".kicad_pcb", ".kicad_sch")
    res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"J2": 1.0}}, feeds={"+5V": "J1"}))
    assert any(f["check"] == "zone_fill" and not f["ok"] for f in res["findings"]), res["findings"]
    assert not res["passed"]


def test_drc_refill_still_compares_with_the_schematic(work):
    from kicad_mcp.checks.cli_tools import run_drc
    from kicad_mcp.pcb.pcb_more import set_footprint_field
    sch, pcb = _pair(work)
    set_footprint_field(pcb, "J2", "Value", value="NOT_IN_SCHEMATIC")
    for refill in (False, True):
        rep = run_drc(pcb, refill_zones=refill)
        assert rep["schematic_parity"] >= 1, (refill, rep)


# ----------------------------------------------------------------------------- the rest
def test_unknowns_and_breaks_never_pass(work):
    sch, pcb = _pair(work)
    c = {"drop_max": 0.05}
    # two connectors on +5V, none named as the feed: where the current enters is unknown -> a need
    res = _C().check_copper(sch, _intent(c, {"+5V": {"J2": 0.1}}))
    assert not res["passed"]
    assert any(n["check"] == "feed" and n["net"] == "+5V" for n in res["needs"]), res["needs"]
    # two rails fed by two connectors, both with ground: named feeds, so each supply's own is its way back; said once
    sch2, pcb2 = _proj(work, [_hdr("J1"), _hdr("J2", "+3V3"), _hdr("J3"), _hdr("J4", "+3V3")],
                       {"J1": (110, 110), "J2": (130, 110), "J3": (120, 110), "J4": (140, 110)})
    add_track(pcb2, [[110, 112.54], [130, 112.54]], width_mm=1.0, layer="F.Cu", net="GND")
    rails = {"+5V": {"nom": 5, "min": 4.75, "max": 5.25}, "+3V3": {"nom": 3.3, "min": 3.2, "max": 3.4}}
    res = _C().check_copper(sch2, _intent(c, {"+5V": {"J3": 0.1}, "+3V3": {"J4": 0.1}}, feeds={"+5V": "J1", "+3V3": "J2"}, rails=rails))
    said = [w["why"] for w in res["warnings"] if w["check"] == "feed"]
    assert len(said) == 1 and "J1" in said[0] and "J2" in said[0], res["warnings"]
    assert not res["passed"]        # J4's ground isn't joined to anything
    assert any(f["check"] == "copper_open" and "J4" in f["item"] and f["net"] == "GND" for f in res["findings"]), res["findings"]
    # the GND return removed: J2's ground is not connected to the feed's
    delete_tracks(pcb, net="GND")
    res = _C().check_copper(sch, _intent(c, {"+5V": {"J2": 0.1}}, feeds={"+5V": "J1"}))
    assert not res["passed"]
    assert any(f["check"] == "copper_open" and f["net"] == "GND" and not f["ok"] for f in res["findings"])


def test_bad_copper_intent_is_refused(work):
    sch, _ = _pair(work)
    bad = [{"copper": {"drop_max": 0}}, {"copper": {"drop_max": 1.5}}, {"copper": {"temp_rise_c": 0}},
           {"copper": {"temp_rise_c": "hot"}}, {"copper": {"feeds": {"+5V": "J9"}}},
           {"copper": {"feeds": {"NOPE": "J1"}}}, {"copper": {"feeds": ["J1"]}}, {"copper": {"bogus": 1}},
           {"copper": "x"}, {"loads": {"+5V": {"J2": -1}}}, {"loads": {"+5V": {"J9": 0.1}}},
           {"loads": {"+5V": {"J2": "lots"}}}]
    for extra in bad:
        it = {**_intent({}, {"+5V": 0.1}, feeds={"+5V": "J1"}), **extra}
        try:
            _C().check_copper(sch, it)
        except ALLOWED:
            continue
        raise AssertionError(f"accepted a bad intent: {extra}")


def test_what_a_power_switch_hands_on_does_not_come_back_at_its_own_ground_pin(work):
    """J1 feeds U1, U1 feeds J2 with 1.5 A: J2's ground track brings it back. U1's own 0.2 mm one carries
    what U1 takes less what it hands on: nothing for a switch, 1.9 A when U1 draws 2 and hands on 0.1."""
    h3 = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"
    for v, into, on, back in ((5, 1.5, 1.5, 0.0), (5, 2.0, 0.1, 1.9), (3.3, 1.0, 1.5, -0.5), (5, 2.0, 0, 2.0)):
        sch, pcb = _proj(work, [_hdr("J1"), ("U1", "Connector_Generic:Conn_01x03", h3, "SW", {"1": "+5V", "2": "VSW", "3": "GND"}),
                                _hdr("J2", a="VSW")], {"J1": (110, 110), "U1": (125, 110), "J2": (140, 110)})
        add_track(pcb, [[110, 110], [125, 110]], width_mm=2, layer="F.Cu", net="+5V")
        add_track(pcb, [[125, 112.54], [130, 112.54], [132.54, 110], [140, 110]], width_mm=1, layer="F.Cu", net="VSW")
        add_track(pcb, [[110, 112.54], [110, 125], [140, 125], [140, 112.54]], width_mm=3, layer="B.Cu", net="GND")
        add_track(pcb, [[125, 115.08], [125, 125]], width_mm=0.2, layer="B.Cu", net="GND")
        res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"U1": into}, **({"VSW": {"J2": on}} if on else {})},
                                             feeds={"+5V": "J1", "VSW": "U1"}, rails={"+5V": 5, "VSW": v}))
        gnd = _worst(res, "track_current", "GND")       # the worst for its width: the thin one as soon as it carries much
        thin = [f for f in res["findings"] if f["check"] == "track_current" and f["net"] == "GND" and "0.2 mm" in f["formula"]]
        assert abs(max((f["value"] for f in thin), default=0) - abs(back)) < 1e-6 and gnd, (v, thin, res["needs"])


def test_a_power_switch_brings_its_ports_current_from_the_rail_before_it(work):
    """J1 feeds U1, a USB port's switch, and that J2 with 0.5 A; only J2's load is stated. J2, alone on its net, was taken for where
    that net is fed and the switch for its load, so the supply before the switch was laid and checked for nothing (0.87 A for 1.43)."""
    sot = "Package_TO_SOT_SMD:SOT-23-5"
    pins = {"1": "VSW", "2": "GND", "4": "+5V", "5": "+5V"}
    sch, pcb = _proj(work, [_hdr("J1"), ("U1", "Power_Management:TPS2051CDBV", sot, "TPS2051C", pins), _hdr("J2", a="VSW")],
                     {"J1": (110, 110), "U1": (125, 110), "J2": (140, 110)})
    at = {n: [p.GetPosition().x / 1e6, p.GetPosition().y / 1e6] for p in load(pcb).FindFootprintByReference("U1").Pads() for n in [p.GetNumber()]}
    add_track(pcb, [[110, 110], [110, 104], [at["5"][0], 104], at["5"]], width_mm=0.5, layer="F.Cu", net="+5V")
    add_track(pcb, [at["1"], [at["1"][0], 102], [140, 102], [140, 110]], width_mm=0.5, layer="F.Cu", net="VSW")
    add_track(pcb, [[110, 112.54], [110, 125], [140, 125], [140, 112.54]], width_mm=1, layer="B.Cu", net="GND")
    five = {"nom": 5, "min": 4.75, "max": 5.25}
    said = _intent({"drop_max": 0.05}, {"VSW": 0.5}, rails={"+5V": five, "VSW": five})
    res = _C().check_copper(sch, said)
    assert {n: _worst(res, "track_current", n)["value"] for n in ("+5V", "VSW", "GND")} == {"+5V": 0.5, "VSW": 0.5, "GND": 0.5}, res["findings"]
    assert not [n for n in res["needs"] if n["check"] == "feed"], res["needs"]
    from kicad_mcp.checks.stress import check_stress
    said["parts"] = {"U1": {"i_max": 0.5}}
    hot = [f for f in check_stress(sch, said)["findings"] if f["check"] == "link_current"]
    assert [(f.get("part") or f.get("item"), f["value"], f["limit"], f["ok"]) for f in hot] == [("U1", 0.5, 0.5, True)], hot
    said["loads"]["+5V"] = {"U1": 0.6}         # the chip's own figure on the rail before it stands: nothing is added to it
    said["copper"]["feeds"] = {"VSW": "U1", "GND": "J1"}
    assert _worst(_C().check_copper(sch, said), "track_current", "+5V")["value"] == 0.6


def test_check_board_has_a_copper_section(work):
    from kicad_mcp.checks.design_check import _SECTIONS, check_board
    assert "copper" in _SECTIONS
    sch, pcb = _pair(work, w5=0.1)
    it = _intent({"drop_max": 0.05}, {"+5V": {"J2": 3.0}}, feeds={"+5V": "J1"})
    res = check_board(sch, it, skip=["erc", "voltages", "design", "worst_case", "stress", "drawing", "pcb"])
    assert not res["sections"]["copper"]["passed"]
    assert any(f.startswith("copper: track_current") for f in res["failures"]), res["failures"]


def test_a_zone_cut_in_two_is_open_even_on_a_coarse_raster(work):
    """A thin GND track across the +5V strip splits its fill in two, 0.3 mm apart. The raster's cells
    are bigger than that gap here (forced coarse, as on a big board); they must still not bridge it.
    The cut is tried at four offsets a quarter cell apart, so cells straddle the gap in some of them."""
    from kicad_mcp.pcb.pcb_more import edit_zone
    C = _C()
    keep = C.ZONE_MAX_CELLS
    for k, cut in enumerate((None, 120.0, 120.18, 120.36, 120.54)):
        sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (130, 110)})
        add_zone(pcb, "+5V", layer="B.Cu", polygon_mm=[[107, 107], [133, 107], [133, 111], [107, 111]],
                 clearance_mm=0.1, min_width_mm=0.1, fill=False)
        edit_zone(pcb, net="+5V", pad_connection="solid")
        if cut is not None:
            add_track(pcb, [[cut, 104], [cut, 111.2]], width_mm=0.1, layer="B.Cu", net="GND")
        add_track(pcb, [[110, 112.54], [130, 112.54]], width_mm=1.0, layer="F.Cu", net="GND")
        fill_zones(pcb)
        try:
            C.ZONE_MAX_CELLS = 200      # about 100 mm2 of fill -> 0.7 mm cells, over twice the 0.3 mm gap
            res = C.check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"J2": 0.1}}, feeds={"+5V": "J1"}))
        finally:
            C.ZONE_MAX_CELLS = keep
        assert res["nets"]["+5V"]["pitch_mm"] > 2 * 0.3, res["nets"]
        opened = any(f["check"] == "copper_open" and f["item"] == "J2.1" for f in res["findings"])
        assert opened == (cut is not None), (cut, res["findings"])   # uncut: the coarse raster still joins J1 to J2
        assert res["passed"] == (cut is None)


def test_a_row_of_vias_through_a_plane_only_necks_it(work):
    """KiCad stores a fill with holes 'fractured': zero-width slits join each hole to the outline.
    Copper either side of a slit is one sheet. A row of six 1 mm antipads across a 10 mm plane
    leaves 4 mm of straight channels 1 mm long; keeping only those channels can only raise R,
    so the row adds at most rs D (1/4 - 1/10)."""
    from kicad_mcp.pcb.pcb_more import edit_zone
    W, D, pitch, n, y = 10.0, 1.0, 1.5, 6, 117.0
    got = {}
    for holes in (False, True):
        sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 106), "J2": (110, 128)})
        add_zone(pcb, "+5V", layer="B.Cu", polygon_mm=[[110 - W / 2, 104], [110 + W / 2, 104], [110 + W / 2, 129],
                                                        [110 - W / 2, 129]], clearance_mm=0.2, min_width_mm=0.2, fill=False)
        edit_zone(pcb, net="+5V", pad_connection="solid")
        if holes:
            x0 = 110 - (n - 1) * pitch / 2
            for k in range(n):
                add_via(pcb, x0 + pitch * k, y, net="GND", size_mm=D - 2 * 0.2, drill_mm=0.3)
        add_track(pcb, [[110, 108.54], [116.5, 108.54], [116.5, 130.54], [110, 130.54]], width_mm=1.0, layer="F.Cu", net="GND")
        fill_zones(pcb)
        res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"J2": 1.0}}, feeds={"+5V": "J1"}))
        assert not [f for f in res["findings"] if f["check"] == "copper_open"], res["findings"]
        got[holes] = res["drops"]["J2"]["rail_v"]
        pitch_mm = res["nets"]["+5V"]["pitch_mm"]
    rs = _rho(TA + DT_DEFAULT) / (_t(pcb, "B.Cu") * 1e-3)
    # a raster can lose a cell's width from each of the n + 1 channels
    bound = rs * (1 / (W - n * D - (n + 1) * pitch_mm) - 1 / W) * D
    extra = got[True] - got[False]
    assert 0 <= extra <= bound, (got, bound)



def test_a_fill_made_with_the_projects_clearances_is_not_stale(work):
    """Net class clearances live in the .kicad_pro, not the board: a refill of the board file alone
    would cut around a GND via with the default clearance instead and call a fresh fill stale."""
    from kicad_mcp.pcb.pcb_more import edit_zone
    from kicad_mcp.pcb.rules import set_net_class
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (130, 110)})
    add_zone(pcb, "+5V", layer="B.Cu", polygon_mm=[[109, 109], [131, 109], [131, 111], [109, 111]],
             clearance_mm=0.3, min_width_mm=0.2, fill=False)
    edit_zone(pcb, net="+5V", pad_connection="solid")
    add_via(pcb, 120, 110, net="GND", size_mm=0.6, drill_mm=0.3)
    add_track(pcb, [[110, 112.54], [130, 112.54]], width_mm=1.0, layer="F.Cu", net="GND")
    set_net_class(pcb, "Default", clearance_mm=0.6)
    fill_zones(pcb)
    res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"J2": 0.1}}, feeds={"+5V": "J1"}))
    assert not [f for f in res["findings"] if f["check"] == "zone_fill"], res["findings"]
    # and the same board with its fill made at the default clearance is stale
    set_net_class(pcb, "Default", clearance_mm=0.2)
    res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"J2": 0.1}}, feeds={"+5V": "J1"}))
    assert [f for f in res["findings"] if f["check"] == "zone_fill" and not f["ok"]], res["findings"]


def test_a_boards_own_names_for_its_copper_layers_change_nothing(work):
    """Nine of 115 foreign boards call In2.Cu "PWR" or F.Cu "Front": the copper check broke off on the first, and judged the second's
    outer tracks as inner ones, at half their current."""
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (130, 110)})
    add_track(pcb, [[110, 110], [130, 110]], width_mm=0.5, layer="F.Cu", net="+5V")
    add_track(pcb, [[110, 112.54], [130, 112.54]], width_mm=0.5, layer="B.Cu", net="GND")
    it = _intent({}, {"+5V": {"J2": 1.0}}, feeds={"+5V": "J1"})
    want = _C().check_copper(sch, it)
    assert want["nets"], want
    text = Path(pcb).read_text(encoding="utf-8")
    named = re.sub(r'(\(\d+ "B\.Cu" \w+)', r'\1 "PWR, back"', re.sub(r'(\(\d+ "F\.Cu" \w+)', r'\1 "Front"', text, count=1), count=1)
    assert named.count("Front") == 1 and named.count("PWR, back") == 1
    Path(pcb).write_text(named, encoding="utf-8")
    forget(pcb)
    got = _C().check_copper(sch, it)
    same = lambda r: [{k: v for k, v in f.items() if k != "src"} for f in r["findings"]]  # noqa: E731
    assert same(got) == same(want) and got["status"] == want["status"] and got["nets"] == want["nets"], (got, want)


def test_a_diode_across_a_regulator_and_a_ring_of_two(work):
    """A maker's board has the usual diode from a regulator's output back to its input, and the whole copper check broke off with
    "power tree loops back". That diode is no way for power to come; a real ring is named, and nothing is called checked."""
    def board(extra):
        ldo = lambda ref, a, b: (ref, "Regulator_Linear:AMS1117-3.3", "Package_TO_SOT_SMD:SOT-223-3_TabPin2", "AMS1117-3.3",  # noqa: E731
                                 {"1": "GND", "2": b, "3": a})
        d = ("D1", "Device:D_Schottky", "Diode_SMD:D_SMA", "SS14", {"1": "+5V", "2": "+3V3"})
        parts = [_hdr("J1"), ldo("U1", "+5V", "+3V3"), _hdr("J2", "+3V3"), d if extra == "diode" else ldo("U2", "+3V3", "+5V")]
        return _proj(work, parts, {"J1": (105, 100), "U1": (125, 110), "J2": (150, 100), parts[3][0]: (125, 122)})
    it = {"rails": {"+5V": 5, "+3V3": 3.3}, "sources": ["+5V"], "loads": {"+3V3": {"J2": 0.1}}, "copper": {"feeds": {"+5V": "J1"}}}
    sch, pcb = board("diode")
    res = _C().check_copper(sch, it)
    assert {"+5V", "+3V3"} <= set(res["nets"]) and not any("ring" in n["why"] for n in res["needs"]), res
    sch, pcb = board("ring")
    res = _C().check_copper(sch, it)
    assert res["status"] == "not checked" and "no current can be worked out round a ring" in res["why"] and not res["nets"], res


def test_nothing_checked_is_not_a_pass(work):
    """A board whose rails have no known voltage (VSUPPLY: no intent, no voltage in the name) gives
    the copper check nothing to solve. 'passed' with nothing checked would read as a clean board:
    it says "not checked", with a need naming what to add, and is no failure of the board either."""
    sch, pcb = _proj(work, [_hdr("J1", "VSUPPLY"), _hdr("J2", "VSUPPLY")], {"J1": (110, 110), "J2": (130, 110)})
    add_track(pcb, [[110, 110], [130, 110]], width_mm=0.5, layer="F.Cu", net="VSUPPLY")
    res = _C().check_copper(sch, {})
    assert not res["passed"] and res["status"] == "not checked" and not res["nets"], res
    assert "no power net has a known voltage" in res["why"] and any(n["check"] == "rails" for n in res["needs"]), res
    # named, the same board is checked
    it = {"rails": {"VSUPPLY": {"nom": 5, "min": 4.75, "max": 5.25}}, "sources": ["VSUPPLY"],
          "loads": {"VSUPPLY": {"J2": 0.1}}, "copper": {"feeds": {"VSUPPLY": "J1"}}}
    res = _C().check_copper(sch, it)
    assert "VSUPPLY" in res["nets"] and not any(n["check"] == "rails" for n in res["needs"]), res
    # a rail the schematic powers with no pads on the board (not synced) is not checked: it says so
    from kicad_mcp.pcb.board import delete_footprint
    delete_footprint(pcb, "J1")
    delete_footprint(pcb, "J2")
    res = _C().check_copper(sch, it)
    assert not res["passed"] and any(n["net"] == "VSUPPLY" and n["power_path"] for n in res["needs"]), res["needs"]


def test_a_refill_too_slow_to_wait_for_is_reported_not_raised(work):
    """The stale-fill check refills a copy; on a very large board (KiCad's Jetson AGX Thor demo)
    that took longer than the time allowed, and the timeout ended the whole copper check. Now the
    rest is checked and the fill's freshness is listed as not known."""
    C = _C()
    keep = C.FILL_TIMEOUT_S
    try:
        C.FILL_TIMEOUT_S = 0.01
        _, pcb, res = _strip(work, 20.0, W=2.0)
    finally:
        C.FILL_TIMEOUT_S = keep
    assert "J2" in res["drops"], res
    assert any(n["check"] == "zone_fill" and not n["power_path"] for n in res["needs"]), res["needs"]


def test_pads_whose_copper_overlaps_are_one_conductor(work):
    """A split exposed pad (KiCad's Jetson AGX Thor demo, U33: a 4.7 x 2.7 mm pad and six small
    ones over it, all number 41) is one piece of copper: a small pad with no track of its own is
    not open. Pads that only share a number are not joined: the same pad off to the side, on
    nothing, is open. Each case also with the part turned 90 degrees, as U33 is on that board."""
    from kicad_mcp.pcb.board import rotate_footprint
    # the big pad spans -1.5..1.5. "corner": two round pads whose boxes overlap but whose copper is
    # 0.12 mm apart (centres 2.12 mm apart, radii 1.5 + 0.5) - not one conductor
    cases = {"over": (1.8, 0, "rect", False), "apart": (4.5, 0, "rect", True), "corner": (1.5, 1.5, "circle", True)}
    for (case, (x2, y2, shape, opened)), turn in ((c, t) for c in cases.items() for t in (0, 90)):
        fp = {"name": "SPLIT", "pads": [{"number": "1", "x_mm": 0, "y_mm": 0, "w_mm": 3, "h_mm": 3, "shape": shape},
                                         {"number": "1", "x_mm": x2, "y_mm": y2, "w_mm": 1, "h_mm": 1, "shape": shape},
                                         {"number": "2", "x_mm": 0, "y_mm": 4, "w_mm": 1, "h_mm": 1, "shape": "rect"}]}
        part = ("U1", "Connector_Generic:Conn_01x02", "cu_lib:SPLIT", "U1", {"1": "+5V", "2": "GND"})
        sch, pcb = _proj(work, [_hdr("J1"), part], {"J1": (110, 110), "U1": (130, 110)}, footprints=[fp])
        add_track(pcb, [[110, 110], [130, 110]], width_mm=1.0, layer="F.Cu", net="+5V")
        add_track(pcb, [[110, 112.54], [110, 114], [130, 114]], width_mm=1.0, layer="F.Cu", net="GND")
        if turn:
            rotate_footprint(pcb, "U1", turn)        # about the big pad's centre: the +5V track still ends on it
        res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"U1": 0.1}}, feeds={"+5V": "J1"}))
        opens = [f for f in res["findings"] if f["check"] == "copper_open" and f["net"] == "+5V"]
        assert bool(opens) == opened, (case, turn, res["findings"])


def test_a_via_in_a_pad_joins_it(work):
    """A surface pad fed only through vias inside it (thermal vias under an exposed pad, U33 on the
    Jetson AGX Thor demo) is joined to them: the track runs on the other side. A via whose copper
    stops short of the pad joins nothing, and the pad is open. Catches: vias joined to pads only
    at track ends, a via near a pad taken as in it, a via whose centre lies in another cell of
    the search grid than the pad it reaches (run on a grid finer than the via)."""
    import kicad_mcp.checks.copper_check as C
    fp = {"name": "EPAD", "pads": [{"number": "1", "x_mm": 0, "y_mm": 0, "w_mm": 3, "h_mm": 3, "shape": "rect"},
                                   {"number": "2", "x_mm": 0, "y_mm": 4, "w_mm": 1, "h_mm": 1, "shape": "rect"}]}
    part = ("U1", "Connector_Generic:Conn_01x02", "cu_lib:EPAD", "U1", {"1": "+5V", "2": "GND"})
    # the pad spans 128.5..131.5; a via of size d at x reaches x +- d/2
    cases = [(130.8, 0.6, False), (131.85, 0.6, True), (132.4, 2.0, False), (132.6, 2.0, True)]
    cell = C.PAD_GRID_MM
    try:
        for (vx, d, opened), C.PAD_GRID_MM in ((c, g) for c in cases for g in (cell, 0.5)):
            sch, pcb = _proj(work, [_hdr("J1"), part], {"J1": (110, 110), "U1": (130, 110)}, footprints=[fp])
            add_via(pcb, vx, 110, net="+5V", size_mm=d, drill_mm=d / 2)
            add_track(pcb, [[110, 110], [vx, 110]], width_mm=1.0, layer="B.Cu", net="+5V")
            add_track(pcb, [[110, 112.54], [110, 114], [130, 114]], width_mm=1.0, layer="F.Cu", net="GND")
            res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"U1": 0.1}}, feeds={"+5V": "J1"}))
            opens = [f for f in res["findings"] if f["check"] == "copper_open" and f["net"] == "+5V"]
            assert bool(opens) == opened, (vx, d, C.PAD_GRID_MM, res["findings"])
    finally:
        C.PAD_GRID_MM = cell


def test_zones_with_no_uuid_are_still_checked_for_stale_fills(work):
    """Boards from older KiCad carry zones with no UUID or one UUID repeated (KiCad then issues new
    ones on load, and a saved copy may differ), so zones are told apart by net, outline and layer.
    Two pours on one layer, neither with a UUID: the GND one a pad moved into is found stale, the
    +5V one is not."""
    import re
    from pathlib import Path
    from kicad_mcp.pcb.board import move_footprint
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (130, 110)})
    add_zone(pcb, "+5V", layer="B.Cu", polygon_mm=[[100, 100], [118, 100], [118, 106], [100, 106]], fill=False)
    add_zone(pcb, "GND", layer="B.Cu", polygon_mm=[[122, 100], [140, 100], [140, 106], [122, 106]], fill=False)
    add_track(pcb, [[110, 110], [130, 110]], width_mm=1.0, layer="F.Cu", net="+5V")
    fill_zones(pcb)
    move_footprint(pcb, "J2", 130, 102)          # J2's +5V pin now sits in the GND pour
    add_track(pcb, [[110, 110], [110, 102], [130, 102]], width_mm=1.0, layer="F.Cu", net="+5V")
    txt = Path(pcb).read_text(encoding="utf-8")
    zs = [m.start() for m in re.finditer(r"\(zone\s", txt)]
    assert len(zs) == 2, zs
    for z in reversed(zs):
        m = re.compile(r'\s*\(uuid "[^"]+"\)').search(txt, z)
        assert m and "(zone" not in txt[z + 1:m.start()], "no uuid found in the zone"
        txt = txt[:m.start()] + txt[m.end():]
    Path(pcb).write_text(txt, encoding="utf-8")
    res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+5V": {"J2": 0.1}}, feeds={"+5V": "J1"}))
    stale = [f for f in res["findings"] if f["check"] == "zone_fill" and not f["ok"]]
    assert {f["net"] for f in stale} == {"GND"}, res["findings"]


def test_a_custom_rule_making_pads_solid_is_seen_in_the_fill(work):
    """catches: a pad that a custom rule (zone_connection solid) joins solidly to its zone taken as
    unconnected (copper_open) or as hanging on thermal spokes because the zone's own setting says
    thermal. pcbnew does not read a .kicad_dru, so the fill is the only witness (practice run F24:
    three MCU ground pins reported open on a board with 0 DRC errors)."""
    from kicad_mcp.checks.cli_tools import run_drc
    sch, pcb = _proj(work, [_hdr("J1"), _hdr("J2")], {"J1": (110, 110), "J2": (130, 110)})
    Path(pcb).with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "pads solid" (condition "A.Type == \'Pad\'") (constraint zone_connection solid))\n',
        encoding="utf-8")
    from kicad_mcp.pcb.pcb_more import edit_zone
    add_zone(pcb, "+5V", layer="B.Cu", polygon_mm=[[107, 107], [133, 107], [133, 111], [107, 111]],
             clearance_mm=0.3, min_width_mm=0.2, fill=False)
    edit_zone(pcb, net="+5V", pad_connection="thermal", thermal_spoke_mm=0.25, thermal_gap_mm=0.5)
    run_drc(pcb, refill_zones=True)     # kicad-cli fills with the custom rules, as KiCad does
    add_track(pcb, [[110, 112.54], [130, 112.54]], width_mm=2.5, layer="F.Cu", net="GND")
    c = {"temp_rise_c": 10.0, "drop_max": 0.05}
    res = _C().check_copper(sch, _intent(c, {"+5V": {"J2": 3.0}}, feeds={"+5V": "J1"}))
    bad = [f for f in res["findings"] if not f["ok"] and f["net"] == "+5V"]
    assert not bad, bad   # 3 A on solid 4 mm copper is fine; 3 A on 0.25 mm spokes would fail


def test_a_connector_that_takes_a_lower_rail_out_again_is_still_the_way_in(work):
    """J1 brings +5V in and carries U1's +3V3 out: a load on one rail and the feed of another, but no power switch. The
    2 A of J2 still go back by J1, through 0.2 mm of ground track that can't carry them."""
    h3 = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"
    three = lambda ref, a, b: (ref, "Connector_Generic:Conn_01x03", h3, ref, {"1": a, "2": b, "3": "GND"})  # noqa: E731
    sch, pcb = _proj(work, [three("J1", "+5V", "+3V3"), three("U1", "+5V", "+3V3"), _hdr("J2")],
                     {"J1": (110, 110), "U1": (125, 110), "J2": (140, 110)})
    add_track(pcb, [[110, 110], [140, 110]], width_mm=2, layer="F.Cu", net="+5V")
    add_track(pcb, [[110, 112.54], [125, 112.54]], width_mm=1, layer="F.Cu", net="+3V3")
    add_track(pcb, [[110, 115.08], [125, 115.08], [137, 115.08], [140, 112.54]], width_mm=0.2, layer="B.Cu", net="GND")
    res = _C().check_copper(sch, _intent({"drop_max": 0.05}, {"+3V3": {"J1": 0.3}, "+5V": {"J2": 2.0, "U1": 0.3}},
                                         feeds={"+5V": "J1", "+3V3": "U1"}, rails={"+5V": 5, "+3V3": 3.3}))
    worst = _worst(res, "track_current", "GND")
    assert worst["value"] >= 2.0 - 1e-6 and not worst["ok"] and not res["needs"], (worst, res["needs"])


def test_a_neck_finer_than_the_raster_has_the_width_the_zone_allows():
    """Two cells of one pour with nothing between them on the raster, 1 mm apart, in a zone of 0.25 mm least width: 4 squares of copper, not 1."""
    from types import SimpleNamespace

    import numpy as np
    c = object.__new__(_C()._Copper)
    c.N, c.necks = SimpleNamespace(res=[]), 0
    c._outline_at = lambda grid, xy: 0
    mask = np.array([[True, False, True]])
    grid = {"ids": np.array([[7, 0, 9]]), "xc": np.array([10.0, 10.5, 11.0]), "yc": np.array([5.0]), "rs": 0.0005,
            "outs": [(SimpleNamespace(GetMinThickness=lambda: 250_000), None, None)]}
    c._outlines(grid, mask, mask[:, :-1] & mask[:, 1:], np.zeros((0, 3), dtype=bool))
    (a, b, ohm, _), = c.N.res
    assert {a, b} == {7, 9} and abs(ohm - 0.0005 * 1.0 / 0.25) < 1e-9 and c.necks == 1, c.N.res
