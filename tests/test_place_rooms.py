"""What leaves room and what says that it is missing: via places under a grid chip (via_room.py), setting parts down (legalize.py), the
trouble report (trouble.py), the rules in words (placement_guide.py), room asked for and rules that were loosened (auto_place)."""
from __future__ import annotations

import math
import random

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import bounds as B, legalize as Z, place_anneal as PA, placement_guide as G, placer as P, settle as S, trouble as T, via_room as V
from kicad_mcp.pcb.part_gaps import rect_gap
from test_place_stages import _board, _chip, _placer, _two

TECH = {**B.TECH, "via": 0.45, "clearance": 0.1, "track": 0.1, "layers": 4}


def _grid_chip(n=8, pitch=0.8, ball=0.35, x=20.0, y=20.0, ref="U1", net=None):
    net = net or (lambda i, j: "GND" if (i + j) % 5 == 0 else f"S{i}_{j}")
    h = (n - 1) * pitch / 2
    b = h + 0.6
    return {"ref": ref, "x": x, "y": y, "rot": 0, "value": "FPGA", "footprint": "Package_BGA:BGA-64", "lbbox": [-b - .5, -b - .5, b + .5, b + .5], "lsolids": [[-b, -b, b, b]],
            "pad_list": [{"num": f"{'ABCDEFGHJKLM'[j]}{i + 1}", "net": net(i, j), "lx": i * pitch - h, "ly": j * pitch - h, "w": ball, "h": ball, "type": "smd"}
                         for i in range(n) for j in range(n)]}


def _room(fps, sides=None, rules=None):
    parts = [P.Part(d) for d in fps]
    for p in parts:
        p.placed, p.side = True, (sides or {}).get(p.ref, "top")
    return V.ViaRoom(parts, P.validate_rules(rules), TECH), {p.ref: p for p in parts}


def test_a_grid_chip_alone_has_a_via_place_for_every_inner_pad():
    v, _ = _room([_grid_chip()])
    assert v.lost == 0 and v.cost == 0 and len(v.chips["U1"].want) > 10 and v.missed() == []


def test_a_part_behind_the_chip_shuts_places_and_the_answer_names_it():
    """A big part right behind the chip takes the way out of pads; on the same side it is no matter, and pads that are lost make a missed limit."""
    big = _two("C1", 20, 20, "S9_9", "GND", size=(6, 6))
    big["pad_list"][0].update(w=3.0, h=6.0), big["pad_list"][1].update(w=3.0, h=6.0)
    v, by = _room([_grid_chip(), big], {"C1": "bottom"})
    assert v.lost > 0 and v.cost > 5
    m, = v.missed()
    assert m["bound"] == "escape" and m["parts"] == ["U1", "C1"]
    by["C1"].x += 30
    new = v.by([by["C1"]])
    assert v.change(new)[0] == -v.lost
    v.keep(new)
    assert v.lost == 0
    assert _room([_grid_chip(), big], {"C1": "bottom"}, {"without": ["escape"]})[0].lost == 0


def test_pads_that_count_on_one_place_are_not_both_served():
    """The largest matching: with only one place left for two pads, one of them is lost."""
    v, _ = _room([_grid_chip()])
    u = v.chips["U1"]
    a = next(k for k, (net, ways, _) in enumerate(u.want) if len(ways) == 4)
    b = next(k for k, (net, ways, _) in enumerate(u.want) if k != a and set(ways) & set(u.want[a][1]) and net != u.want[a][0])
    both = set(u.want[a][1]) | set(u.want[b][1])
    left = min(set(u.want[a][1]) & set(u.want[b][1]))
    lost = {num for _, _, num in u.lost({s: None for s in both - {left}})}
    assert len(lost & {u.want[a][2], u.want[b][2]}) >= 1


@pytest.mark.parametrize("pitch, ball, some", [(0.8, 0.35, True), (0.4, 0.25, False)])
def test_a_pitch_too_fine_for_a_via_keeps_no_place(pitch, ball, some):
    v, _ = _room([_grid_chip(pitch=pitch, ball=ball)])
    assert bool(v.chips) is some


def test_a_layout_misses_no_via_place_when_there_is_room_elsewhere():
    """Capacitors may stand behind the chip: they do it so that every inner pad keeps its via."""
    caps = [_two(f"C{i}", 2 + 2 * i, 2, "S1_1", "GND", size=(1.0, 0.5), fp="Capacitor_SMD:C_0402_1005Metric") for i in range(8)]
    snap = {"footprints": [_grid_chip(), *caps], "outline": {"bbox": [0, 0, 40, 40]}, "tech": TECH, "facts": {}}
    r = PA.place(snap, sides="both", effort=0.05)
    assert r["principles_report"]["via_places"]["U1"]["pads_without"] == 0


# ── setting down ──
def _settled(fps, size=(40, 40), first=(), tied=False):
    pl = _placer(fps, size)
    pl.goals = {p.ref: ((p.rect()[0] + p.rect()[2]) / 2, (p.rect()[1] + p.rect()[3]) / 2) for p in pl.parts}
    Z.set_down(pl, first, tied)
    return pl


@pytest.mark.parametrize("tied", [False, True])
def test_every_part_is_set_down_near_where_it_came_to_rest_and_none_overlap(tied):
    fps = [*_board(4), *(_two(f"R{i}", 20 + 2 * i, 30, f"S{i + 2}", "S9", "10k", "Resistor_SMD:R_0603_1608Metric") for i in range(6))]
    pl = _settled(fps, tied=tied)
    assert not pl.unplaced_refs and all(p.placed for p in pl.parts)
    rects = [p.rect() for p in pl.parts]
    assert not any(a[0] < b[2] - 1e-6 and a[2] > b[0] + 1e-6 and a[1] < b[3] - 1e-6 and a[3] > b[1] + 1e-6 for i, a in enumerate(rects) for b in rects[:i])
    u = pl.by_ref["U1"]
    assert math.hypot(u.x - 20, u.y - 20) < 1.0


def test_the_largest_is_set_down_first_whatever_it_is_called():
    pl = _placer([*_board(2), _two("A1", 5, 5, "S1", "S2", size=(12, 9))])
    assert [p.ref for p in Z.order(pl, [p for p in pl.parts if p.ref[0] != "C"], ())] == ["A1", "U1"]


def test_a_layout_that_is_mended_stays_where_it_is():
    """start "here": what stands legally keeps its place when it is set down again."""
    fps = [*_board(4)]
    for k, d in enumerate(fps[1:]):
        d["x"], d["y"] = 10 + 5 * k, 35
    pl = _placer(fps)
    Z.stay_put(pl)
    assert [(p.ref, p.x, p.y) for p in pl.parts] == [(d["ref"], d["x"], d["y"]) for d in fps]


def test_a_part_below_takes_no_room_above():
    """A one-sided run fills the top: what is soldered to the bottom is only in the way where it goes through the board."""
    below = _two("R9", 20, 20, "S1", "S2", size=(30, 30))
    below["side"] = "bottom"
    r = PA.place({"footprints": [*_board(2), below], "outline": {"bbox": [0, 0, 32, 32]}, "tech": B.TECH, "facts": {}}, effort=0.02)
    assert r["unplaced"] == []


# ── the same board under other names ──
def _shuffled(fps, seed):
    rng = random.Random(seed)
    names = {d["ref"]: f"{d['ref'][0]}{n}" for d, n in zip(fps, rng.sample(range(100, 999), len(fps)))}
    out = [{**d, "ref": names[d["ref"]]} for d in fps]
    rng.shuffle(out)
    return out


def test_names_and_order_in_the_file_do_not_change_how_good_it_gets():
    fps = [*_board(4), *(_two(f"R{i}", 5, 5 + i, f"S{i + 2}", f"S{i + 14}", "10k", "Resistor_SMD:R_0603_1608Metric") for i in range(6))]
    ends = []
    for k in range(4):
        r = PA.place({"footprints": fps if not k else _shuffled(fps, k), "outline": {"bbox": [0, 0, 40, 40]}, "tech": B.TECH, "facts": {}}, effort=0.1)
        assert r["unplaced"] == [] and r["principles_report"]["limits_missed"] == []
        ends.append(r["score_after"])
    assert max(ends) < 1.15 * min(ends), ends


def test_the_same_seed_gives_the_same_layout():
    run = lambda: PA.place({"footprints": _board(4), "outline": {"bbox": [0, 0, 40, 40]}, "tech": B.TECH, "facts": {}}, effort=0.05, seed=3)["moves"]  # noqa: E731
    assert run() == run()


def test_the_rest_scales_with_the_board():
    """The same parts drawn twice as large on a board twice as large come to rest in the same shape: no length in it is a set one."""
    def grown(d, k):
        return {**d, "x": d["x"] * k, "y": d["y"] * k, "lbbox": [v * k for v in d["lbbox"]], "lsolids": [[v * k for v in r] for r in d["lsolids"]],
                "pad_list": [{**p, **{c: p[c] * k for c in ("lx", "ly", "w", "h")}} for p in d["pad_list"]]}
    rules = {"bounds": "fixed", "room_weight": 0}
    fps = [*_board(0), *(_two(f"R{i}", 5, 5 + i, f"S{i + 2}", f"S{i + 14}", "10k", "Resistor_SMD:R_0603_1608Metric") for i in range(6))]
    ends = []
    for k in (1, 2):
        pl = _placer([grown(d, k) for d in fps], (40 * k, 40 * k), rules)
        pl.limits = []
        ends.append(S.settle(pl, NO, 1)[0]["wire"] / k)
    assert abs(ends[0] - ends[1]) < 0.1 * ends[0], ends


NO = {"regions": {}, "keepouts": [], "together": [], "apart": [], "hot": [], "hot_spacing": 0, "side": {}, "room": {}}


# ── the report ──
def _open(a, b, net):
    item = lambda pad, ref, at: {"description": f"Pad {pad} [{net}] of {ref} on F.Cu", "pos": {"x": at[0], "y": at[1]}}  # noqa: E731
    return {"items": [item(*a), item(*b)]}


def _reported(fps, opens, limits=()):
    pl = _placer(fps)
    for p in pl.parts:
        p.placed = True
    return T.report(pl.parts, opens, list(limits), {"over_full": []}, B.TECH, pl.rules)


def test_an_open_connection_says_what_stands_in_its_way_and_how_much_is_missing():
    """A resistor hard against the chip's side: its strip is too shallow for the vias of that side's pins, and the chip is to get more room."""
    fps = [_chip([f"S{k}" for k in range(32)]), _two("R1", 14.0, 20.0, "S3", "S40", size=(1.6, 0.8)), _two("R2", 5, 5, "S3", "S41")]
    r = _reported(fps, [_open(("4", "U1", (16.0, 20.0)), ("1", "R2", (4.2, 5.0)), "S3")])
    row, = r["open"]
    assert row["net"] == "S3" and row["tightest_at"] == "U1.4" and row["in_the_way"] == ["R1"] and row["missing_mm"] > 0
    assert r["room"]["U1"] > row["missing_mm"] and not r["ok"]


def test_a_limit_that_is_too_long_names_what_stands_between():
    fps = [_two("C1", 5, 20, "A", "GND"), _two("C2", 35, 20, "A", "GND"), _two("R1", 20, 20, "B", "C"), _two("R2", 20, 35, "B", "C")]
    r = _reported(fps, [], [{"bound": "related", "what": "x", "parts": ["C1", "C2"], "wanted_mm": 10, "reached_mm": 30, "means": ""}])
    assert r["limits_missed"][0]["between"] == ["R1"] and r["open"] == [] and not r["ok"]
    assert _reported(fps, [])["ok"]


def test_a_longer_side_or_fewer_pins_need_a_shallower_strip():
    deep = [B.fan_out(n, mm, TECH) for n, mm in ((0, 10), (5, 10), (30, 10), (30, 40), (60, 10))]
    assert deep[0] < deep[1] <= deep[3] <= deep[2] < deep[4]


# ── what the caller asks for ──
def test_room_asked_for_round_a_part_is_kept_clear():
    fps = [*_board(0), *(_two(f"R{i}", 5, 5 + i, f"S{i + 2}", f"S{i + 14}", "10k", "Resistor_SMD:R_0603_1608Metric") for i in range(6))]
    snap = {"footprints": fps, "outline": {"bbox": [0, 0, 40, 40]}, "tech": B.TECH, "facts": {}}

    def nearest(room):
        r = PA.place(snap, effort=0.1, constraints={"room": room} if room else None)
        at = {m["ref"]: m for m in r["moves"]}
        ps = {d["ref"]: P.Part(d) for d in fps}
        for ref, p in ps.items():
            p.x, p.y, p.rot = at[ref]["x"], at[ref]["y"], at[ref]["rot"]
        return min(rect_gap(ps["U1"].solid_rect(), p.solid_rect()) for ref, p in ps.items() if ref != "U1")
    assert nearest({"U1": 6.0}) > max(4.0, nearest(None))
    for bad in ({"U1": -1}, {"X9": 1}, [1]):
        with pytest.raises((ValueError, KeyError)):
            PA.place(snap, effort=0, constraints={"room": bad})


@pytest.mark.parametrize("name, rect", [("left", [0, 0, 20, 30]), ("top right", [20, 0, 40, 15]), ("center", [10, 7.5, 30, 22.5]), ("Bottom-Left", [0, 15, 20, 30])])
def test_a_region_can_be_named(name, rect):
    assert PA.named_region(name, (0, 0, 40, 30)) == rect


@pytest.mark.parametrize("name", ["", "middle", "left right", "top left center"])
def test_a_region_that_is_none_is_refused(name):
    with pytest.raises(ValueError):
        PA.named_region(name, (0, 0, 40, 30))


def test_every_limit_has_its_words():
    assert set(G.LIMITS) == set(B.NAMES) and all(len(t) > 20 for row in G.LIMITS.values() for t in row)
    rules = P.validate_rules({"without": ["heat"]})
    assert [r["limit"] for r in G.for_board(rules, [], 0) if "LEFT_OUT" in r] == ["heat"]


def test_a_limit_that_was_loosened_shows_in_the_answer():
    """Rules that move a limit are named with their defaults and with what the layout would miss under those; other rules are not."""
    from kicad_mcp.pcb.layout import _loosened
    fps = _board(2)
    snap = {"footprints": fps, "outline": {"bbox": [0, 0, 40, 40]}, "tech": B.TECH, "facts": {}}
    moves = [{"ref": "C0", "x": 5, "y": 35, "rot": 0, "side": "top"}]        # far from its pin

    def says(given):
        rules = P.validate_rules(given)
        rep = PA.principles_report(snap, moves, rules)
        return _loosened(snap, {"moves": moves, "principles_report": rep, "unplaced": []}, rules, "top", None)
    assert says({}) == {} and says({"cross_weight": 5}) == {}
    got = says({"decap_max_mm": 90, "without": ["inductance"]})["loosened"]
    assert {g["rule"]: (g["default"], g["used"]) for g in got["rules"]} == {"decap_max_mm": (3.0, 90.0), "without": ([], ["inductance"])}
    assert any("C0" in m["parts"] for m in got["limits_missed_with_the_defaults"])


def test_a_regulators_output_gets_the_bulk_capacitor_and_not_a_small_one():
    """The outside boards showed it: the 100 nF went to the regulator, and the 1 uF it is only stable with stood 13 mm away at the chip."""
    reg = {"ref": "U2", "x": 5, "y": 30, "rot": 0, "value": "AP2112K-3.3", "footprint": "Package_TO_SOT_SMD:SOT-23-5", "lbbox": [-2, -2, 2, 2], "lsolids": [[-1.5, -1.5, 1.5, 1.5]],
           "pad_list": [{"num": str(k + 1), "net": net, "fn": fn, "lx": x, "ly": y, "w": .6, "h": .6, "type": "smd"}
                        for k, (net, fn, x, y) in enumerate((("VBUS", "VIN_1", -1, -1), ("GND", "GND_2", -1, 0), ("VBUS", "EN_3", -1, 1), ("S9", "NC_4", 1, 1), ("+3V3", "VOUT_5", 1, -1)))]}
    fps = [*_board(4), reg, _two("C20", 9, 9, "+3V3", "GND", "1u"), _two("C21", 9, 9, "VBUS", "GND", "1u"), _two("C22", 9, 9, "VBUS", "GND", "100n")]
    of = {p.ref: p.anchor for p in _placer(fps).parts if p.anchor}
    assert (of["C20"][0].ref, of["C20"][1]["num"]) == ("U2", "5") and of["C21"][0].ref == "U2"
    assert all(of[f"C{i}"][0].ref == "U1" for i in range(4))


# ---- the two lines of a pair
def test_pairs_are_named_as_kicad_names_them_and_supplies_are_none():
    from kicad_mcp.pcb import pairs as PR
    got = PR.lines(["/D+", "/D-", "USB_DP", "USB_DN", "CAN_H", "CAN_L", "LVDS_P1", "LVDS_N1", "BTN_A", "BTN_B", "+5V", "-5V", "SDA", "SCL"], [("SDA", "SCL")])
    assert got["/D+"] == "/D-" and got["USB_DN"] == "USB_DP" and got["CAN_H"] == "CAN_L" and got["LVDS_P1"] == "LVDS_N1"
    assert got["SDA"] == "SCL"          # the board's own rule said so
    assert not {"BTN_A", "BTN_B", "+5V", "-5V"} & set(got)


def test_like_parts_in_the_two_lines_come_side_by_side_and_the_lines_out_equal():
    from kicad_mcp.pcb import pairs as PR
    plug = _two("J1", 5, 15, "D+", "D-", fp="X:Plug")
    ic = _two("U1", 25, 15, "A+", "A-", fp="X:Chip")
    fps = [plug, ic, _two("R1", 12, 5, "D+", "A+"), _two("R2", 18, 25, "D-", "A-"), _two("R3", 9, 9, "D+", "VBUS", value="1M")]
    parts = [P.Part(d) for d in fps]
    pairs = PR.Pairs(parts, {"D+", "D-", "A+", "A-", "VBUS"})
    assert {(a, b) for a, _, b, _ in pairs.mates} == {("R1", "R2")}
    out = PA.place({"outline": {"bbox": [0, 0, 30, 30]}, "footprints": fps, "tech": TECH, "facts": {}}, effort=0.3, keep=["J1", "U1"])
    at = {m["ref"]: (m["x"], m["y"]) for m in out["moves"]}
    assert math.dist(at["R1"], at["R2"]) < 4
