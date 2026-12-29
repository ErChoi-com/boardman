"""auto_place follows the standard layout principles on every board, without being told which parts
they apply to: a switching regulator's hot loop (input cap -> VIN pin, SW pin -> catch diode -> GND
-> input cap) and its switch node stay small, the crystal sits by the MCU's oscillator pins, each
decoupling cap sits by its pin, switchers' inductors stay away from the crystal. The limits are
parameters (`rules`), and the placer fits a board size it is given (`fit` resizes the outline before
placing, mounting holes move with the corners; a size that cannot hold the parts is refused with the
file untouched).

The bug these guard against was seen on NodeX-F407: a ratsnest-only objective scattered two LM2596
bucks (inductor 25-32 mm from its regulator, 35-50 mm of switch-node track) and put the crystal
17.8 mm from the MCU. Every limit is checked on the saved board with pcbnew, not from the tool's
own report.

Sources for the defaults (layout sections of TI LMR33630 / LM25149 datasheets, ADI AN-136,
Microchip oscillator layout guidance, Arrow crystal layout article): hot loop of minimum area, SW
copper minimal, crystal and load caps as close as possible to the oscillator pins, decaps at the
pin, noisy power stages zoned away from clocks and analog.
"""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp.pcb import layout as M
from kicad_mcp.app import forget, get_or_create_net, load, load_footprint, pt, save
from kicad_mcp.pcb.board import set_board_outline
from kicad_mcp.design.project import create_project

ALLOWED = (ValueError, KeyError, FileNotFoundError)
EFFORT = 0.5
X0, Y0 = 100.0, 100.0

FP = {
    "TO263": "Package_TO_SOT_SMD:TO-263-5_TabPin3", "SOT223": "Package_TO_SOT_SMD:SOT-223-3_TabPin2",
    "L12": "Inductor_SMD:L_12x12mm_H8mm", "L10": "Inductor_SMD:L_10.4x10.4_H4.8",
    "SMA": "Diode_SMD:D_SMA", "SMB": "Diode_SMD:D_SMB",
    "CP63": "Capacitor_SMD:CP_Elec_6.3x7.7", "C1206": "Capacitor_SMD:C_1206_3216Metric",
    "C0603": "Capacitor_SMD:C_0603_1608Metric", "R0603": "Resistor_SMD:R_0603_1608Metric",
    "LQFP48": "Package_QFP:LQFP-48_7x7mm_P0.5mm", "XTAL": "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
    "HDR2": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
    "HDR6": "Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical",
    "MH": "MountingHole:MountingHole_3.2mm_M3",
}


# ----------------------------------------------------------------------------- the board
def _buck(i: int, vin: str, out: str, rng) -> tuple[list, dict]:
    """One LM2596-style buck (TO-263-5: 1 VIN, 2 SW, 3 GND/tab, 4 FB, 5 ON): bulk + ceramic input
    caps, catch diode, inductor, output cap."""
    u, cb, ch, d, l, co = f"U{10 + i}", f"C{20 + 10 * i}", f"C{21 + 10 * i}", f"D{1 + i}", f"L{1 + i}", f"C{22 + 10 * i}"
    parts = [{"ref": u, "fp": "TO263", "value": "LM2596S-5"},
             {"ref": cb, "fp": "CP63", "value": "220u"}, {"ref": ch, "fp": "C1206", "value": "10u"},
             {"ref": d, "fp": rng.choice(["SMA", "SMB"]), "value": "SS34"},
             {"ref": l, "fp": rng.choice(["L12", "L10"]), "value": "33u"},
             {"ref": co, "fp": "CP63", "value": "220u"}]
    sw = f"SW{i}"
    nets = {vin: [f"{u}.1", f"{cb}.1", f"{ch}.1"], sw: [f"{u}.2", f"{d}.1", f"{l}.1"],
            out: [f"{l}.2", f"{co}.1", f"{u}.4"], "GND": [f"{u}.3", f"{u}.5", f"{cb}.2", f"{ch}.2", f"{d}.2", f"{co}.2"]}
    return parts, nets


def gen_board(rng, *, bucks=None, holes=None, size=None):
    """A random mixed board: 12 V in on a 2-pin header, one or two bucks, an LDO to 3V3, an LQFP-48
    MCU with a 3225 crystal + load caps and 3-4 decaps, a 6-pin I/O header with series resistors.
    Parts are parked off-board so the placer places all of them."""
    bucks = rng.choice([1, 2]) if bucks is None else bucks
    W, H = size or (round(rng.uniform(85, 100), 1), round(rng.uniform(65, 80), 1))
    parts = [{"ref": "J1", "fp": "HDR2", "value": "12V"}, {"ref": "J2", "fp": "HDR6", "value": "IO"},
             {"ref": "U1", "fp": "LQFP48", "value": "STM32F103C8T6"},
             {"ref": "U3", "fp": "SOT223", "value": "AMS1117-3.3"},
             {"ref": "C3", "fp": "C1206", "value": "10u"},
             {"ref": "Y1", "fp": "XTAL", "value": "8MHz"},
             {"ref": "C10", "fp": "C0603", "value": "20p"}, {"ref": "C11", "fp": "C0603", "value": "20p"}]
    nets = {"VIN": ["J1.1"], "GND": ["J1.2", "U3.1", "C3.2", "Y1.2", "Y1.4", "C10.2", "C11.2", "J2.6"],
            "+3V3": ["U3.2", "C3.1", "J2.5"], "XIN": ["U1.5", "Y1.1", "C10.1"], "XOUT": ["U1.6", "Y1.3", "C11.1"]}
    for i in range(bucks):
        ps, ns = _buck(i, "VIN", "+5V" if i == 0 else "+9V", rng)
        parts += ps
        for k, v in ns.items():
            nets.setdefault(k, []).extend(v)
    nets["+5V"].append("U3.3")
    decaps = {}
    for k, (vdd, vss) in enumerate(((24, 23), (36, 35), (48, 47), (9, 8))[:rng.choice([3, 4])]):
        c = f"C{40 + k}"
        decaps[c] = f"U1.{vdd}"
        parts.append({"ref": c, "fp": "C0603", "value": "100n"})
        nets["+3V3"] += [f"U1.{vdd}", f"{c}.1"]
        nets["GND"] += [f"U1.{vss}", f"{c}.2"]
    for k, pin in enumerate((10, 11, 12, 13)):
        r = f"R{k + 1}"
        parts.append({"ref": r, "fp": "R0603", "value": "330"})
        nets[f"IO{k}"] = [f"U1.{pin}", f"{r}.1"]
        nets[f"PIN{k}"] = [f"{r}.2", f"J2.{k + 1}"]
    for i, p in enumerate(parts):
        p.update(x=X0 + W + 15 + 9 * (i % 8), y=Y0 + 10 + 15 * (i // 8), rot=0)
    holes = rng.random() < 0.5 if holes is None else holes
    if holes:
        for k, (hx, hy) in enumerate(((4, 4), (W - 4, 4), (4, H - 4), (W - 4, H - 4))):
            parts.append({"ref": f"H{k + 1}", "fp": "MH", "value": "M3", "x": X0 + hx, "y": Y0 + hy, "rot": 0,
                          "locked": True})
    return {"W": W, "H": H, "parts": parts, "nets": nets, "bucks": bucks, "holes": holes, "decaps": decaps}


def build(work: Path, case: dict, tag: str) -> str:
    pcb = create_project(str(work / tag), "t")["board"]
    set_board_outline(pcb, X0, Y0, case["W"], case["H"])
    b = load(pcb)
    for p in case["parts"]:
        fp = load_footprint(FP[p["fp"]], Path(pcb).parent)
        fp.SetReference(p["ref"])
        fp.SetValue(p["value"])
        b.Add(fp)
        fp.SetPosition(pt(p["x"], p["y"]))
        fp.SetOrientationDegrees(p.get("rot", 0))
        if p.get("locked"):
            fp.SetLocked(True)
    for net, pads in case["nets"].items():
        n = get_or_create_net(b, net)
        for pr in pads:   # every pad with that number (a TO-263 / SOT-223 tab repeats a pin number)
            r, num = pr.split(".")
            hits = [q for q in b.FindFootprintByReference(r).Pads() if q.GetNumber() == num]
            assert hits, f"no pad {pr}"
            for q in hits:
                q.SetNet(n)
    save(b, pcb)
    forget()
    return pcb


# ----------------------------------------------------------------------------- measuring the saved board
def measure(path: str, case: dict) -> dict:
    """Fresh pcbnew load. Per buck: hot-loop perimeter (input ceramic+ -> U.VIN -> U.SW -> D.K -> D.A ->
    input ceramic- -> back), switch-node MST (U.SW, D.K, L.1); crystal pad -> MCU osc pin (worst of
    the two); worst decap (pin -> nearest cap, cap -> nearest pin); nearest inductor courtyard -> crystal courtyard; outline."""
    forget(path)
    b = pcbnew.LoadBoard(str(path))

    def pad(ref_pin):
        r, n = ref_pin.split(".")
        fp = b.FindFootprintByReference(r)
        p = [q for q in fp.Pads() if q.GetNumber() == n][0].GetPosition()
        return pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)

    def cy(ref):
        fp = b.FindFootprintByReference(ref)
        fp.BuildCourtyardCaches()
        bb = fp.GetCourtyard(pcbnew.F_CrtYd).BBox()
        return [pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop()), pcbnew.ToMM(bb.GetRight()), pcbnew.ToMM(bb.GetBottom())]

    def gap(a, c):
        dx = max(0.0, max(a[0], c[0]) - min(a[2], c[2]))
        dy = max(0.0, max(a[1], c[1]) - min(a[3], c[3]))
        return math.hypot(dx, dy)

    d = math.dist
    out = {"loops": [], "sw": []}
    for i in range(case["bucks"]):
        u, ch, dd, l = f"U{10 + i}", f"C{21 + 10 * i}", f"D{1 + i}", f"L{1 + i}"
        ring = [pad(f"{ch}.1"), pad(f"{u}.1"), pad(f"{u}.2"), pad(f"{dd}.1"), pad(f"{dd}.2"), pad(f"{ch}.2")]
        out["loops"].append(sum(d(ring[k], ring[(k + 1) % len(ring)]) for k in range(len(ring))))
        a, k_, li = pad(f"{u}.2"), pad(f"{dd}.1"), pad(f"{l}.1")
        out["sw"].append(min(d(a, k_) + d(a, li), d(a, k_) + d(k_, li), d(a, li) + d(li, k_)))
    out["xtal"] = max(d(pad("Y1.1"), pad("U1.5")), d(pad("Y1.3"), pad("U1.6")))
    out["xtal_caps"] = max(d(pad("C10.1"), pad("Y1.1")), d(pad("C11.1"), pad("Y1.3")))
    # the caps are interchangeable: every VDD pin has a cap pad near it, and every cap is near a VDD pin
    caps = [pad(f"{c}.1") for c in case["decaps"]]
    pins = [pad(pin) for pin in case["decaps"].values()]
    out["decap"] = max(max(min(d(c, q) for c in caps) for q in pins), max(min(d(c, q) for q in pins) for c in caps))
    out["noise"] = min(gap(cy(f"L{1 + i}"), cy("Y1")) for i in range(case["bucks"]))
    bb = b.GetBoardEdgesBoundingBox()
    out["outline"] = [round(pcbnew.ToMM(v), 2) for v in (bb.GetLeft(), bb.GetTop(), bb.GetWidth(), bb.GetHeight())]
    out["holes"] = {f.GetReference(): (pcbnew.ToMM(f.GetPosition().x), pcbnew.ToMM(f.GetPosition().y))
                    for f in b.GetFootprints() if f.GetReference().startswith("H")}
    return out


# ----------------------------------------------------------------------------- tests
LOOP_MAX = 30.0      # mm, hot-loop perimeter through the pads (ideal TO-263 + SMB + 1206 layout ~20 mm)
SW_MAX = 16.0        # mm, switch-node MST (U.SW, D.K, L.1); a 12x12 inductor's pad alone sits ~5 mm in
TOL = 0.3            # mm


def _place(path, **kw):
    kw.setdefault("effort", EFFORT)
    return M.auto_place(path, **kw)


def _limits_hold(m, rules=None):
    """Every principle limit, measured on the saved board. Returns the list of broken ones."""
    r = {"decap_max_mm": 3.0, "crystal_max_mm": 5.0, "noise_clearance_mm": 10.0, **(rules or {})}
    bad = []
    for i, (lp, sw) in enumerate(zip(m["loops"], m["sw"])):
        if lp > LOOP_MAX:
            bad.append(f"buck {i}: hot loop {lp:.1f} mm > {LOOP_MAX}")
        if sw > SW_MAX:
            bad.append(f"buck {i}: switch node {sw:.1f} mm > {SW_MAX}")
    if m["xtal"] > r["crystal_max_mm"] + TOL:
        bad.append(f"crystal {m['xtal']:.1f} mm from the osc pins > {r['crystal_max_mm']}")
    if m["xtal_caps"] > 3.0 + TOL:
        bad.append(f"load cap {m['xtal_caps']:.1f} mm from the crystal > 3")
    if m["decap"] > r["decap_max_mm"] + TOL:
        bad.append(f"worst decap {m['decap']:.1f} mm from its pin > {r['decap_max_mm']}")
    if m["noise"] < r["noise_clearance_mm"] - TOL:
        bad.append(f"inductor {m['noise']:.1f} mm from the crystal < {r['noise_clearance_mm']}")
    return bad


def test_principles_hold_by_default(work):
    """Default auto_place keeps every buck's hot loop and switch node small, the crystal by the osc
    pins, decaps by their pins and inductors away from the crystal. Fails today's ratsnest-only
    placer (loops 27-62 mm, crystal 7-15 mm, decaps up to 20 mm on these boards)."""
    n = [0]

    def f(case):
        n[0] += 1
        path = build(work, case, f"def{n[0]}")
        res = _place(path, seed=n[0])
        return res, measure(path, case)

    def holds(case, out):
        res, m = out
        assert not res["unplaced"], f"unplaced {res['unplaced']}"
        assert res["overlaps_after"] == [], f"overlaps {res['overlaps_after']}"
        bad = _limits_hold(m)
        assert not bad, "layout principles broken on the saved board:\n  " + "\n  ".join(bad)
        rep = res["principles_report"]
        stages = rep["power_stages"]
        assert len(stages) == case["bucks"], f"found {len(stages)} power stages, the board has {case['bucks']}: {stages}"
        for st, lp in zip(sorted(stages, key=lambda s: s["regulator"]), m["loops"]):
            assert abs(st["loop_mm"] - lp) <= 2.0, f"report loop {st['loop_mm']} mm vs measured {lp:.1f} mm ({st})"
        assert abs(rep["crystal_mm"] - m["xtal"]) <= 1.0, f"report crystal {rep['crystal_mm']} vs measured {m['xtal']:.1f}"
        assert rep["limits_checked"] >= 3 + 2 * case["bucks"], f"only {rep['limits_checked']} hard limits checked"
        assert rep["limits_broken"] == [], f"report says limits broken: {rep['limits_broken']}"

    P.postcondition(f, gen_board, holds, seeds=range(4))


def test_rules_are_parameters(work):
    """A rule passed in moves the board its way: a 25 mm noise clearance is met on a roomy board, a
    2 mm decap limit is met, and the report echoes the rules in force. Fails if `rules` is ignored or
    a default is hard-wired."""
    n = [0]
    RULES = {"noise_clearance_mm": 25.0, "decap_max_mm": 2.0}

    def f(case):
        n[0] += 1
        path = build(work, case, f"par{n[0]}")
        res = _place(path, seed=n[0], rules=RULES)
        return res, measure(path, case)

    def holds(case, out):
        res, m = out
        bad = _limits_hold(m, RULES)
        assert not bad, f"rules {RULES} not met:\n  " + "\n  ".join(bad)
        for k, v in RULES.items():
            assert res["principles_report"]["rules"][k] == v, f"report rules {res['principles_report']['rules']}"

    P.postcondition(f, lambda rng: gen_board(rng, bucks=1, size=(100, 80)), holds, seeds=range(2))


def test_fit_resizes_board_and_keeps_corner_holes(work):
    """fit={"width","height"} redraws the outline at that size from the same top-left corner, moves
    the corner mounting holes so each keeps its offset from its corner, and places every part inside
    with the principles intact. Fails if the outline is not resized, a hole is left behind (outside
    or mid-board), or a part ends up outside the new outline."""
    n = [0]

    def gen(rng):
        case = gen_board(rng, holes=True, size=(110, 90))
        case["fit"] = {"width": round(rng.uniform(80, 90), 1), "height": round(rng.uniform(62, 70), 1)}
        return case

    def f(case):
        n[0] += 1
        path = build(work, case, f"fit{n[0]}")
        before = measure(path, case)
        res = _place(path, seed=n[0], fit=case["fit"])
        return res, before, measure(path, case), M.layout_report(path)

    def holds(case, out):
        res, before, m, lr = out
        w, h = case["fit"]["width"], case["fit"]["height"]
        x, y, mw, mh = m["outline"]
        assert abs(x - X0) <= 0.1 and abs(y - Y0) <= 0.1 and abs(mw - w) <= 0.2 and abs(mh - h) <= 0.2, \
            f"outline {m['outline']} (with line width), wanted {w} x {h} at ({X0}, {Y0})"
        W, H = case["W"], case["H"]
        for ref, (hx, hy) in before["holes"].items():
            ox = hx - X0 if hx - X0 < W / 2 else hx - (X0 + W)
            oy = hy - Y0 if hy - Y0 < H / 2 else hy - (Y0 + H)
            want = (X0 + ox if ox >= 0 else X0 + w + ox, Y0 + oy if oy >= 0 else Y0 + h + oy)
            got = m["holes"][ref]
            assert math.dist(got, want) <= 0.05, f"{ref} at {got}, wanted {want} (same offset from its corner)"
        assert lr["outside_outline"] == [] and lr["overlaps"] == [], f"layout_report {lr}"
        assert not res["unplaced"], f"unplaced {res['unplaced']}"
        bad = _limits_hold(m)
        assert not bad, "principles broken after fit:\n  " + "\n  ".join(bad)

    P.postcondition(f, gen, holds, seeds=range(2))


def test_bad_rules_and_impossible_fit_refused_file_untouched(work):
    """Hostile rules and a board too small for its parts raise a clear error and leave the file
    byte-identical. Fails if a bad value is accepted silently or the outline is rewritten before the
    placement is known to fit."""
    base = build(work, gen_board(__import__("random").Random(5), bucks=1), "hostile")
    raw = Path(base).read_bytes()
    BAD = [{"rules": {"decap_max": 3}}, {"rules": {"decap_max_mm": -1}}, {"rules": {"crystal_max_mm": "5"}},
           {"rules": {"loop_weight": float("nan")}}, {"rules": {"noise_clearance_mm": True}}, {"rules": [1]},
           {"fit": {"width": 30, "height": 30}}, {"fit": {"width": 80}}, {"fit": {"width": -80, "height": 60}},
           {"fit": {"width": 80, "height": 60, "depth": 1}}, {"rules": {"fill_max_ratio": 1.5}},
           {"rules": {"stage_ratio": 0}}, {"fit": {"width": 60, "height": 50}, "rules": {"fill_max_ratio": 0.2}}]

    for case in BAD:
        try:
            _place(base, seed=0, **case)
        except ALLOWED:
            pass
        else:
            raise AssertionError(f"{case} was accepted")
        assert Path(base).read_bytes() == raw, f"{case} changed the file"


def test_project_rules_file_is_read_by_auto_place(work):
    """layout_rules previews without writing, save=True writes kicad_mcp_layout.json, auto_place
    uses the saved value (the call's own rules win over it), reset drops it, and a bad value or a
    bad reset list is refused with the saved file untouched. Fails if the project file is ignored,
    written on a preview, or overrides the call's argument."""
    base = build(work, gen_board(__import__("random").Random(9), bucks=1), "projrules")
    f = Path(base).parent / M.RULES_FILE
    r = M.layout_rules(base, rules={"noise_clearance_mm": 14})
    assert not f.exists() and r["rules"]["noise_clearance_mm"]["value"] == 14 and not r["saved"]
    assert r["rules"]["decap_max_mm"]["overridden"] is False
    M.layout_rules(base, rules={"noise_clearance_mm": 14, "decap_max_mm": 2.5}, save=True)
    assert M.project_rules(base) == {"noise_clearance_mm": 14, "decap_max_mm": 2.5}
    saved = f.read_bytes()
    for bad in ({"rules": {"decap_max_mm": -2}, "save": True}, {"rules": [1], "save": True},
                {"reset": ["nope"]}, {"reset": "decap_max_mm"}):
        try:
            M.layout_rules(base, **bad)
        except ALLOWED:
            pass
        else:
            raise AssertionError(f"{bad} accepted")
        assert f.read_bytes() == saved, f"{bad} changed the saved file"
    res = _place(base, seed=0, rules={"decap_max_mm": 2.8})
    used = res["principles_report"]["rules"]
    assert used["noise_clearance_mm"] == 14 and used["decap_max_mm"] == 2.8, used
    M.layout_rules(base, reset=["decap_max_mm"])
    assert M.project_rules(base) == {"noise_clearance_mm": 14}
    f.write_text("{not json", encoding="utf-8")
    try:
        _place(base, seed=0)
    except ValueError as e:
        assert M.RULES_FILE in str(e), e
    else:
        raise AssertionError("broken rules file accepted")


def test_placement_does_not_depend_on_footprint_order_in_the_file(work):
    """The same board with its footprints stored in another order places the same. KiCad stores
    footprints in an order of its own (new parts get random ids), so a placer that walks them in
    file order gives a different layout for the same board from run to run. Mistake: reading the
    parts in file order (seen as tidy_silkscreen's test passing or failing between runs)."""
    from kicad_mcp.kicad import sexpr as S
    n = [0]

    def f(case):
        n[0] += 1
        pcb = build(work, case, f"ord{n[0]}")
        text = Path(pcb).read_text(encoding="utf-8")
        blocks = list(S.top_level_blocks(text, "footprint"))
        body = [text[s:e] for s, e in blocks]
        flipped = text[:blocks[0][0]] + "\n\t".join(reversed(body)) + text[blocks[-1][1]:]
        other = str(Path(pcb).with_name("flipped.kicad_pcb"))
        Path(other).write_text(flipped, encoding="utf-8")
        out = []
        for path in (pcb, other):
            forget()
            _place(path, seed=0)
            forget()
            out.append(sorted((fp.GetReference(), fp.GetPosition().x, fp.GetPosition().y,
                               fp.GetOrientationDegrees()) for fp in load(path).GetFootprints()))
            forget()
        return out

    def same(case, out):
        a, b = out
        diff = [(x, y) for x, y in zip(a, b) if x != y]
        assert not diff, f"{len(diff)} parts placed differently, e.g. {diff[:2]}"

    P.postcondition(f, gen_board, same, seeds=range(2))


def test_a_buck_built_from_a_fet_gets_its_hot_loop_kept_small(work):
    """Catches: a buck with no regulator IC (P-FET switch, catch diode, inductor, driven by a
    comparator) not seen as a power stage, so its input caps were taken as decaps of the comparator
    and the FET, diode and caps were spread by wiring length alone: power_stages came back empty on
    the discrete buck converter. The switch transistor now stands as the regulator: one stage, the
    FET and its diode named, the hot loop (Cin+ -> S -> D -> D.K -> D.A -> Cin-) and switch node
    within the same limits as an IC buck, measured on the saved board."""
    fp = dict(FP, SOT23="Package_TO_SOT_SMD:SOT-23", SOIC8="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    parts = [{"ref": "J1", "fp": "HDR2", "value": "VIN"}, {"ref": "J2", "fp": "HDR2", "value": "5V"},
             {"ref": "U1", "fp": "SOIC8", "value": "LM393"}, {"ref": "C4", "fp": "C0603", "value": "100n"},
             {"ref": "C1", "fp": "CP63", "value": "100u"}, {"ref": "C2", "fp": "C1206", "value": "10u"},
             {"ref": "Q4", "fp": "SOT23", "value": "AO3401A"}, {"ref": "R10", "fp": "R0603", "value": "10"},
             {"ref": "R11", "fp": "R0603", "value": "10k"}, {"ref": "D1", "fp": "SMA", "value": "SS34"},
             {"ref": "L1", "fp": "L12", "value": "22u"}, {"ref": "C6", "fp": "C1206", "value": "22u"},
             {"ref": "R12", "fp": "R0603", "value": "10k"}, {"ref": "R13", "fp": "R0603", "value": "10k"}]
    nets = {"VIN": ["J1.1", "U1.8", "C4.1", "C1.1", "C2.1", "Q4.2", "R11.2"],
            "GND": ["J1.2", "J2.2", "U1.4", "C4.2", "C1.2", "C2.2", "D1.2", "C6.2", "R13.2"],
            "GD": ["U1.7", "R10.1"], "G": ["R10.2", "R11.1", "Q4.1"], "SW": ["Q4.3", "D1.1", "L1.1"],
            "+5V": ["L1.2", "C6.1", "R12.1", "J2.1"], "FB": ["R12.2", "R13.1", "U1.6"]}
    for i, p in enumerate(parts):
        p.update(x=X0 + 75 + 9 * (i % 6), y=Y0 + 10 + 15 * (i // 6), rot=0)
    case = {"W": 60.0, "H": 40.0, "parts": parts, "nets": nets}
    old = dict(FP)
    FP.update(fp)
    try:
        path = build(work, case, "dbuck")
    finally:
        FP.clear()
        FP.update(old)
    res = _place(path)
    st = res["principles_report"]["power_stages"]
    assert len(st) == 1 and st[0]["regulator"] == "Q4", st
    assert st[0]["inductor"] == "L1", st
    forget(path)
    b = pcbnew.LoadBoard(str(path))

    def pad(rp):
        r, n = rp.split(".")
        p = [q for q in b.FindFootprintByReference(r).Pads() if q.GetNumber() == n][0].GetPosition()
        return pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)
    loops = {}
    for c in ("C4", "C2"):      # the ceramics at the input: the fast current takes the tightest way round, the bigger one refills it
        ring = [pad(x) for x in (f"{c}.1", "Q4.2", "Q4.3", "D1.1", "D1.2", f"{c}.2")]
        loops[c] = sum(math.dist(ring[k], ring[(k + 1) % 6]) for k in range(6))
    assert max(loops.values()) <= LOOP_MAX, f"hot loops {loops} mm, at most {LOOP_MAX}"
    assert st[0]["input_cap"] == min(loops, key=loops.get), (st[0], loops)
    assert abs(st[0]["loop_mm"] - loops[st[0]["input_cap"]]) <= 2.0, (st[0], loops)
    a, k_, li = pad("Q4.3"), pad("D1.1"), pad("L1.1")
    sw = min(math.dist(a, k_) + math.dist(a, li), math.dist(a, k_) + math.dist(k_, li),
             math.dist(a, li) + math.dist(li, k_))
    assert sw <= SW_MAX, f"switch node {sw:.1f} mm > {SW_MAX}"
    assert res["principles_report"]["limits_broken"] == [], res["principles_report"]["limits_broken"]
