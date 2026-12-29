"""After auto_place(optimize="anneal"), every hard constraint holds on the saved board (no courtyard
overlaps, inside the outline with edge clearance, clear of every keep-out and footprint rule area,
inside its region, locked / keep parts unmoved), the wiring is never longer than the greedy
placement's, soft constraints (together / apart / hot) move the board in their direction, the same
seed gives the same board, the result still routes with a clean DRC, hostile constraints are refused
without touching the file, and optimize="greedy" is exactly the greedy placer it always was.

Simulated annealing is a random search on top of a placer that was already legal: the easy bug is
an accepted move that is legal for the cost function but not for the board (a courtyard nudged into
a keep-out, a part swapped out of its region, a locked part "swapped"), or a final state that is the
last one visited instead of the best one. So geometry is checked from the saved file with pcbnew,
not only from the tool's own constraints_report, and anneal is compared against greedy on the same
board.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
Each case builds a board and places it, so few seeds; EFFORT keeps the annealer short.
"""
from __future__ import annotations

import itertools
import math
import shutil
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp.pcb import layout as M
from kicad_mcp.pcb import placer
from kicad_mcp.app import find_pad, forget, get_or_create_net, load, load_footprint, pt, save
from kicad_mcp.pcb.board import set_board_outline
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.guided_route import route_board
from kicad_mcp.pcb.pcb_extra import add_keepout
from kicad_mcp.design.project import create_project

ALLOWED = (ValueError, KeyError, FileNotFoundError)
EFFORT = 0.5          # annealing effort used by the tests (the default 1.0 is for users)
EDGE = 0.5            # edge_clearance_mm passed to every auto_place call
TOL = 1e-3            # mm, geometric slack for "touching is fine"
X0, Y0 = 100.0, 100.0  # board outline origin

FP = {
    "R0603": "Resistor_SMD:R_0603_1608Metric", "R0805": "Resistor_SMD:R_0805_2012Metric",
    "C0603": "Capacitor_SMD:C_0603_1608Metric", "C0805": "Capacitor_SMD:C_0805_2012Metric",
    "SOIC8": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
    "HDR4": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
}


# ----------------------------------------------------------------------------- board generation
def _gen_board(rng, *, constrained=True, two_ics=None, roomy=False, size=None):
    """A random small board spec (plain data, so a failure prints it): U1 (SOIC-8), maybe U2, a
    4-pin header J1, 2-5 resistors and 2-4 capacitors in 0603/0805, power/ground/signal nets, one
    locked resistor R90 and one keep capacitor C90 already on the board, every other part parked
    off-board. With constrained=True: a keep-out from `constraints`, a footprint rule area on the
    board, and (feasible) regions for J1 and sometimes U1 - all laid out so they cannot conflict:
    keep-outs and the rule area in the right part of the board, regions on the left, the locked /
    keep parts in a bottom band."""
    W = round(rng.uniform(60, 70) if roomy else rng.uniform(48, 60), 2)
    H = round(rng.uniform(46, 52) if roomy else rng.uniform(38, 46), 2)
    if size:
        W, H = size
    two_ics = rng.random() < 0.5 if two_ics is None else two_ics
    parts = [{"ref": "U1", "fp": "SOIC8", "value": "OPAMP"}, {"ref": "J1", "fp": "HDR4", "value": "CONN"}]
    if two_ics:
        parts.append({"ref": "U2", "fp": "SOIC8", "value": "OPAMP"})
    nr, nc = rng.randint(2, 5), rng.randint(2, 4)
    parts += [{"ref": f"R{i + 1}", "fp": rng.choice(["R0603", "R0805"]), "value": "10k"} for i in range(nr)]
    parts += [{"ref": f"C{i + 1}", "fp": rng.choice(["C0603", "C0805"]), "value": "100n"} for i in range(nc)]
    for i, p in enumerate(parts):  # parked in a row right of the board: the placer must place them
        p.update(x=X0 + W + 10 + 8 * i, y=Y0 + 5, rot=0)
    lx = X0 + rng.uniform(32, W - 6)
    kx = X0 + rng.uniform(17, 24)
    parts.append({"ref": "R90", "fp": "R0805", "value": "1k", "x": round(lx, 2), "y": Y0 + H - 3.5,
                  "rot": 0, "locked": True})
    parts.append({"ref": "C90", "fp": "C0805", "value": "1u", "x": round(kx, 2), "y": Y0 + H - 3.5, "rot": 0})

    nets = {"+3V3": ["U1.8", "J1.1"], "GND": ["U1.4", "J1.2"]}
    if two_ics:
        nets["+3V3"].append("U2.8")
        nets["GND"].append("U2.4")
    for i in range(nc):
        nets["+3V3"].append(f"C{i + 1}.1")
        nets["GND"].append(f"C{i + 1}.2")
    nets["+3V3"].append("C90.1")
    nets["GND"].append("C90.2")
    free = ["U1.1", "U1.2", "U1.3", "U1.5", "U1.6", "U1.7"] + (
        ["U2.1", "U2.2", "U2.3", "U2.5", "U2.6", "U2.7"] if two_ics else [])
    rng.shuffle(free)
    far = ["J1.3", "J1.4"] + (free[nr + 1:] if two_ics else [])
    for i in range(nr):  # U pin -> R -> (header pin | other IC pin | nothing)
        nets[f"N{i + 1}"] = [free[i], f"R{i + 1}.1"]
        if far and rng.random() < 0.8:
            nets[f"M{i + 1}"] = [f"R{i + 1}.2", far.pop(rng.randrange(len(far)))]
    nets["NL"] = [free[nr], "R90.1"]
    nets["+3V3"].append("R90.2")

    case = {"W": W, "H": H, "parts": parts, "nets": nets, "keep": ["C90"],
            "locked": ["R90"], "rule_areas": [], "constraints": {}}
    if constrained:
        kx0, ky0 = X0 + rng.uniform(30, W - 14), Y0 + rng.uniform(1, 6)
        ko = [round(kx0, 2), round(ky0, 2), round(kx0 + rng.uniform(6, 12), 2), round(ky0 + rng.uniform(5, 9), 2)]
        rx0, ry0 = X0 + rng.uniform(30, W - 12), Y0 + H / 2 + rng.uniform(-2, 2)
        case["rule_areas"] = [[round(rx0, 2), round(ry0, 2), round(rx0 + rng.uniform(5, 10), 2),
                               round(ry0 + rng.uniform(4, 7), 2)]]
        cons = {"keepouts": [ko]}
        regions = {}
        if rng.random() < 0.8:
            regions["J1"] = [X0, Y0, round(X0 + rng.uniform(9, 14), 2), Y0 + H]
        if rng.random() < 0.5:
            ux0, uy0 = X0 + 15, Y0 + rng.uniform(2, 6)
            regions["U1"] = [ux0, round(uy0, 2), X0 + 27, round(uy0 + rng.uniform(12, 18), 2)]
        if regions:
            cons["regions"] = regions
        case["constraints"] = cons
    return case


def _build(work: Path, case: dict, tag: str) -> str:
    """Write the board for `case` into work/<tag>/ and return its path. Uses the library's own
    helpers (create_project, set_board_outline, load_footprint, add_keepout) and saves once."""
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
        for pr in pads:
            find_pad(b, pr).SetNet(n)
    save(b, pcb)
    for r in case["rule_areas"]:
        add_keepout(pcb, rect_mm=r, no_footprints=True, name="no_parts")
    forget()
    return pcb


def _copy(src: str, work: Path, tag: str) -> str:
    """A byte copy of a built board in its own folder (no schematic next to it)."""
    d = work / tag
    d.mkdir(parents=True, exist_ok=True)
    dst = d / "t.kicad_pcb"
    shutil.copyfile(src, dst)
    return str(dst)


# ----------------------------------------------------------------------------- reading the saved board
def _geometry(path: str) -> dict:
    """Straight from the saved file with a fresh pcbnew load (no cache): per footprint its
    position, rotation, side, locked flag and courtyard bbox [x0,y0,x1,y1] (mm, board coords);
    plus the footprint rule areas as bboxes."""
    forget(path)
    b = pcbnew.LoadBoard(str(path))
    fps = {}
    for fp in b.GetFootprints():
        fp.BuildCourtyardCaches()
        cy = fp.GetCourtyard(pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd)
        assert cy.OutlineCount() > 0, f"{fp.GetReference()} has no courtyard; the test boards only use parts that do"
        bb = cy.BBox()
        pos = fp.GetPosition()
        fps[fp.GetReference()] = {
            "x": round(pcbnew.ToMM(pos.x), 4), "y": round(pcbnew.ToMM(pos.y), 4),
            "rot": round(fp.GetOrientationDegrees(), 3) % 360, "side": "bottom" if fp.IsFlipped() else "top",
            "locked": fp.IsLocked(),
            "cy": [pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop()), pcbnew.ToMM(bb.GetRight()),
                   pcbnew.ToMM(bb.GetBottom())]}
    areas = []
    for z in b.Zones():
        if z.GetIsRuleArea() and z.GetDoNotAllowFootprints():
            bb = z.Outline().BBox()
            areas.append([pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop()), pcbnew.ToMM(bb.GetRight()),
                          pcbnew.ToMM(bb.GetBottom())])
    return {"fps": fps, "rule_areas": areas}


def _positions(path: str) -> dict:
    return {r: (g["x"], g["y"], g["rot"], g["side"]) for r, g in _geometry(path)["fps"].items()}


def _hit(a, b) -> bool:
    """Interiors of two rectangles overlap (touching edges do not count)."""
    return a[0] < b[2] - TOL and b[0] < a[2] - TOL and a[1] < b[3] - TOL and b[1] < a[3] - TOL


def _inside(r, box, margin=0.0) -> bool:
    return (r[0] >= box[0] + margin - TOL and r[1] >= box[1] + margin - TOL and
            r[2] <= box[2] - margin + TOL and r[3] <= box[3] - margin + TOL)


def _centre(g) -> tuple[float, float]:
    c = g["cy"]
    return (c[0] + c[2]) / 2, (c[1] + c[3]) / 2


def _dist(g, a, b) -> float:
    (ax, ay), (bx, by) = _centre(g["fps"][a]), _centre(g["fps"][b])
    return math.hypot(ax - bx, ay - by)


def _spread(g, refs) -> float:
    """Largest centre-to-centre distance in a group (courtyard centres, mm)."""
    return max(_dist(g, a, b) for a, b in itertools.combinations(refs, 2))


def _hard_violations(case: dict, geo: dict, before: dict) -> list[str]:
    """Every hard rule the placed board breaks, checked independently of the tool."""
    out = []
    fps = geo["fps"]
    board = [X0, Y0, X0 + case["W"], Y0 + case["H"]]
    for (a, ga), (b, gb) in itertools.combinations(sorted(fps.items()), 2):
        if ga["side"] == gb["side"] and _hit(ga["cy"], gb["cy"]):
            out.append(f"courtyards of {a} {ga['cy']} and {b} {gb['cy']} overlap")
    for r, g in fps.items():
        if not _inside(g["cy"], board, EDGE):
            out.append(f"{r} courtyard {g['cy']} not inside outline {board} with {EDGE} mm edge clearance")
    keepouts = list(case["constraints"].get("keepouts", []))
    assert len(geo["rule_areas"]) == len(case["rule_areas"]), \
        f"board has rule areas {geo['rule_areas']}, the case added {case['rule_areas']}"
    for kind, rects in (("keepout", keepouts), ("rule area", geo["rule_areas"])):
        for k in rects:
            for r, g in fps.items():
                if _hit(g["cy"], k):
                    out.append(f"{r} courtyard {g['cy']} overlaps {kind} {k}")
    for r, box in case["constraints"].get("regions", {}).items():
        if not _inside(fps[r]["cy"], box):
            out.append(f"{r} courtyard {fps[r]['cy']} not inside its region {box}")
    for r in case["locked"] + case["keep"]:
        if (fps[r]["x"], fps[r]["y"], fps[r]["rot"]) != (before[r]["x"], before[r]["y"], before[r]["rot"]):
            out.append(f"{r} moved: {before[r]['x'], before[r]['y'], before[r]['rot']} -> "
                       f"{fps[r]['x'], fps[r]['y'], fps[r]['rot']}")
        if r in case["locked"] and not fps[r]["locked"]:
            out.append(f"{r} lost its lock")
    return out


def _place(path, case, **kw):
    """auto_place with the case's keep list and constraints (unless overridden)."""
    kw.setdefault("constraints", case["constraints"] or None)
    kw.setdefault("effort", EFFORT)
    return M.auto_place(path, keep=list(case["keep"]), edge_clearance_mm=EDGE, **kw)


# ----------------------------------------------------------------------------- 1. hard constraints
def test_anneal_keeps_every_hard_constraint(work):
    n = [0]

    def f(case):
        n[0] += 1
        path = _build(work, case, f"hard{n[0]}")
        before = _geometry(path)["fps"]
        res = _place(path, case, optimize="anneal", seed=n[0])
        return res, path, before

    def holds(case, out):
        res, path, before = out
        assert res["applied"] and res["optimize"] == "anneal" and res["seed"] == n[0], \
            f"result header wrong: applied={res.get('applied')} optimize={res.get('optimize')} seed={res.get('seed')}"
        assert not res["unplaced"], f"feasible board but unplaced {res['unplaced']}"
        geo = _geometry(path)
        bad = _hard_violations(case, geo, before)
        assert not bad, "hard constraints broken on the saved board:\n  " + "\n  ".join(bad)
        rep = res["constraints_report"]
        assert rep["hard_ok"] is True, f"constraints_report.hard_ok is {rep['hard_ok']}: {rep}"
        assert rep["keepout_violations"] == [] and rep["region_violations"] == [], \
            f"constraints_report disagrees with the board (which is clean): {rep}"
        assert res["overlaps_after"] == [], f"overlaps_after {res['overlaps_after']} on a board with none"
        assert M.layout_report(path)["outside_outline"] == [], "layout_report says parts are outside the outline"

    P.postcondition(f, lambda rng: _gen_board(rng, constrained=True), holds, seeds=range(8))


# ----------------------------------------------------------------------------- 2. anneal vs greedy
def test_anneal_never_worse_than_greedy(work):
    n = [0]
    gains = []

    def gen(rng):
        case = _gen_board(rng, constrained=False)
        n[0] += 1
        case["_base"] = _build(work, case, f"cmpbase{n[0]}")
        case["optimize"] = "greedy"
        return case

    def f(case):
        """Place a fresh copy of the case's board with case['optimize']."""
        n[0] += 1
        path = _copy(case["_base"], work, f"cmp{n[0]}_{case['optimize']}")
        res = _place(path, case, optimize=case["optimize"], seed=3, constraints=None)
        return {"tool": res["ratsnest_after_mm"], "measured": M.layout_report(path)["ratsnest_mm"],
                "unplaced": res["unplaced"]}

    def expect(greedy, anneal):
        eps = 0.2
        assert not anneal["unplaced"], f"anneal left {anneal['unplaced']} unplaced"
        assert anneal["tool"] <= greedy["tool"] + eps,             f"anneal ratsnest {anneal['tool']} mm > greedy {greedy['tool']} mm (tool's own figure)"
        assert anneal["measured"] <= greedy["measured"] + eps,             f"anneal ratsnest {anneal['measured']} mm > greedy {greedy['measured']} mm (layout_report)"
        assert abs(anneal["tool"] - anneal["measured"]) <= 0.5,             f"ratsnest_after_mm {anneal['tool']} disagrees with layout_report {anneal['measured']}"
        gains.append(greedy["measured"] - anneal["measured"])
        return True

    # the change: the same board, placed with anneal instead of greedy
    P.metamorphic(f, gen, change=lambda c: {**c, "optimize": "anneal"}, expect=expect, seeds=range(6))
    better = sum(g > 0.05 for g in gains)
    mean = sum(gains) / len(gains)
    print(f"    anneal vs greedy: mean ratsnest gain {mean:.2f} mm, strictly better on {better}/{len(gains)} boards; "
          f"gains {[round(g, 1) for g in gains]}")
    assert better >= len(gains) / 2, \
        f"anneal improved on greedy on only {better}/{len(gains)} boards (gains {gains}); expected at least half"


# ----------------------------------------------------------------------------- 3. soft constraints
def test_soft_constraints_pull_their_way(work):
    n = [0]
    stats = {"together": [], "apart": [], "hot": []}
    GROUP = ["J1", "R1", "C2"]
    APART = {"refs": ["U1", "C1"], "min_mm": 20}
    HOT = ["U1", "U2", "R2"]

    def gen(rng):
        case = _gen_board(rng, constrained=False, two_ics=True, roomy=True)
        n[0] += 1
        case["_base"] = _build(work, case, f"softbase{n[0]}")
        return case

    def run(case, cons):
        n[0] += 1
        path = _copy(case["_base"], work, f"soft{n[0]}")
        res = _place(path, case, optimize="anneal", seed=7, constraints=cons)
        assert not res["unplaced"], f"unplaced {res['unplaced']} with constraints {cons}"
        return _geometry(path), res

    def f(case):
        g0, _ = run(case, None)
        gt, rt = run(case, {"together": [GROUP]})
        ga, ra = run(case, {"apart": [APART]})
        gh, rh = run(case, {"hot": HOT, "hot_spacing_mm": 8})
        return {"together": (_spread(g0, GROUP), _spread(gt, GROUP)),
                "apart": (_dist(g0, *APART["refs"]), _dist(ga, *APART["refs"])),
                "hot": (min(_dist(g0, a, b) for a, b in itertools.combinations(HOT, 2)),
                        min(_dist(gh, a, b) for a, b in itertools.combinations(HOT, 2))),
                "reports": (rt["constraints_report"], ra["constraints_report"], rh["constraints_report"])}

    def holds(case, out):
        slack = 0.5  # one grid step
        (t0, t1), (a0, a1), (h0, h1) = out["together"], out["apart"], out["hot"]
        rt, ra, rh = out["reports"]
        stats["together"].append(t0 - t1)
        stats["apart"].append(a1 - a0)
        stats["hot"].append(h1 - h0)
        assert t1 <= t0 + slack, f"together {GROUP}: spread {t1:.2f} mm with the constraint > {t0:.2f} mm without"
        assert a1 >= a0 - slack, f"apart {APART['refs']}: {a1:.2f} mm with the constraint < {a0:.2f} mm without"
        assert a1 >= APART["min_mm"] - slack, \
            f"apart {APART['refs']}: {a1:.2f} mm on a roomy board, wanted >= {APART['min_mm']}"
        assert h1 >= h0 - slack, f"hot {HOT}: min distance {h1:.2f} mm with the constraint < {h0:.2f} mm without"
        assert rt["together_spread_mm"] and rt["hard_ok"], f"together not reported: {rt}"
        assert ra["apart_distance_mm"] and ra["hard_ok"], f"apart not reported: {ra}"
        assert isinstance(rh["hot_min_distance_mm"], (int, float)), f"hot_min_distance_mm missing: {rh}"
        assert abs(rh["hot_min_distance_mm"] - h1) <= 4.0, \
            f"hot_min_distance_mm {rh['hot_min_distance_mm']} far from the measured {h1:.2f} mm"

    # 1000000 (as found with an offset): a board on which the chain with the penalties found nothing from the greedy
    # start and the constraint was dropped without a word
    P.postcondition(f, gen, holds, seeds=(0, 1, 1000000))
    for k, v in stats.items():
        print(f"    {k}: mean gain {sum(v) / len(v):.2f} mm over {len(v)} boards {[round(x, 1) for x in v]}")
    for k, v in stats.items():
        assert sum(v) > 0, f"soft constraint {k!r} made no difference on average: gains {v}"
    assert all(g > 0 for g in stats["together"]), stats


# ----------------------------------------------------------------------------- 4. deterministic
def test_same_seed_same_board(work):
    n = [0]

    def gen(rng):
        case = _gen_board(rng, constrained=True)
        n[0] += 1
        case["_base"] = _build(work, case, f"detbase{n[0]}")
        case["_seed"] = rng.randint(0, 10_000)
        return case

    def f(case):
        n[0] += 1
        path = _copy(case["_base"], work, f"det{n[0]}")
        res = _place(path, case, optimize="anneal", seed=case["_seed"])
        dry = _place(_copy(case["_base"], work, f"det{n[0]}dry"), case, optimize="anneal", seed=case["_seed"],
                     apply=False)
        assert dry["moves"] == res["moves"], "apply=False proposed different moves than apply=True with the same seed"
        return _positions(path), res["ratsnest_after_mm"], sorted(map(str, res["moves"]))

    P.deterministic(f, gen, seeds=range(3))


# ----------------------------------------------------------------------------- 5. routable
def test_annealed_board_routes_drc_clean(work):
    n = [0]

    def f(case):
        n[0] += 1
        path = _build(work, case, f"route{n[0]}")
        res = _place(path, case, optimize="anneal", seed=n[0])
        assert res["constraints_report"]["hard_ok"], f"placement not legal: {res['constraints_report']}"
        # GND has no pour on these boards: route it as tracks (route_board leaves it for a pour otherwise)
        rt = route_board(path, plan={"nets": {"GND": {"skip": False}}})
        forget()
        return rt, run_drc(path, max_items=50)

    def holds(case, out):
        rt, drc = out
        errors = [d for d in drc["details"] if d["severity"] == "error"]
        assert not errors, f"DRC errors after placing + routing: {errors[:5]}"
        assert drc["unconnected"] == 0, \
            f"{drc['unconnected']} unconnected after route_board ({rt.get('routed')}/{rt.get('total')}): " \
            f"{drc['unconnected_details'][:5]}"

    P.postcondition(f, lambda rng: _gen_board(rng, constrained=True), holds, seeds=range(3))


# ----------------------------------------------------------------------------- 6. hostile input
def _gen_hostile(rng):
    """One bad argument at a time, on a valid board (built once by the test)."""
    W, H = 50, 40
    nan, inf = float("nan"), float("inf")
    bad = rng.choice([
        {"constraints": []}, {"constraints": "keepouts"}, {"constraints": 5}, {"constraints": {"foo": []}},
        {"constraints": {"keepouts": "x"}}, {"constraints": {"keepouts": [[1, 2, 3]]}},
        {"constraints": {"keepouts": [["a", 100, 110, 110]]}},
        {"constraints": {"keepouts": [[110, 110, 110, 120]]}},               # zero width
        {"constraints": {"keepouts": [[120, 120, 110, 110]]}},               # inverted
        {"constraints": {"keepouts": [[nan, 100, 110, 110]]}},
        {"constraints": {"keepouts": [[100, 100, inf, 110]]}},
        {"constraints": {"keepouts": [[X0 - 5, Y0 - 5, X0 + W + 5, Y0 + H + 5]]}},  # covers the whole board
        {"constraints": {"regions": {"Z99": [100, 100, 120, 120]}}},          # no such part
        {"constraints": {"regions": {"GND": [100, 100, 120, 120]}}},          # a net, not a footprint
        {"constraints": {"regions": {"": [100, 100, 120, 120]}}},
        {"constraints": {"regions": ["U1"]}},
        {"constraints": {"regions": {"U1": [300, 300, 320, 320]}}},           # outside the outline
        {"constraints": {"regions": {"U1": [X0 + W - 10, Y0, X0 + W + 10, Y0 + 10]}}},  # straddles the edge
        {"constraints": {"regions": {"U1": [110, 110, 111, 111]}}},           # too small for SOIC-8
        {"constraints": {"regions": {"U1": [110, 110, 110, 130]}}},           # zero area
        {"constraints": {"regions": {"U1": [110, 110, 125, 125]}, "keepouts": [[109, 109, 126, 126]]}},
        {"constraints": {"together": [["U1", "Z99"]]}}, {"constraints": {"together": "U1"}},
        {"constraints": {"together": [["U1", 3]]}},
        {"constraints": {"apart": [{"refs": ["U1", "C1"], "min_mm": -1}]}},
        {"constraints": {"apart": [{"refs": ["U1", "Z99"], "min_mm": 5}]}},
        {"constraints": {"apart": [{"refs": ["U1"], "min_mm": 5}]}},
        {"constraints": {"apart": [{"min_mm": 5}]}},
        {"constraints": {"hot": ["U1", "Z99"]}}, {"constraints": {"hot": "U1"}},
        {"constraints": {"hot": ["U1", "C1"], "hot_spacing_mm": -3}},
        {"optimize": "magic"}, {"optimize": ""}, {"optimize": None},
    ])
    return {"apply": rng.random() < 0.8, **bad}


def test_hostile_constraints_refused_file_untouched(work):
    rng0 = __import__("random").Random(0)
    case = _gen_board(rng0, constrained=False, two_ics=False, size=(50, 40))
    path = _build(work, case, "hostile")
    data = Path(path).read_bytes()
    refused = {"n": 0}

    def f(c):
        try:
            res = M.auto_place(path, keep=["C90"], effort=EFFORT, **c)
        except ALLOWED:
            refused["n"] += 1
            assert Path(path).read_bytes() == data, f"board file changed by a refused call {c}"
            raise
        raise AssertionError(f"accepted hostile input {c} (file {'changed' if Path(path).read_bytes() != data else 'unchanged'}): "
                             f"returned keys {sorted(res)}")

    P.never_crashes(f, _gen_hostile, allowed=ALLOWED, seeds=range(60))
    try:
        M.auto_place(str(work / "missing.kicad_pcb"), constraints={"keepouts": [[100, 100, 110, 110]]})
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("a missing board was not refused with FileNotFoundError")
    assert refused["n"] > 0


# ----------------------------------------------------------------------------- 7. greedy unchanged
def test_greedy_is_todays_placer(work):
    n = [0]

    def gen(rng):
        case = _gen_board(rng, constrained=False)
        n[0] += 1
        case["_base"] = _build(work, case, f"grbase{n[0]}")
        return case

    def norm(moves):
        return sorted((m["ref"], round(m["x"], 3), round(m["y"], 3), m["rot"] % 360) for m in moves)

    def f(case):
        n[0] += 1
        path = _copy(case["_base"], work, f"gr{n[0]}")
        res = M.auto_place(path, keep=list(case["keep"]), edge_clearance_mm=EDGE, optimize="greedy", seed=123)
        assert res["optimize"] == "greedy", f"optimize reported as {res['optimize']}"
        bad = _hard_violations(case, _geometry(path), _geometry(case["_base"])["fps"])
        assert not bad, "greedy placement illegal:\n  " + "\n  ".join(bad)
        return norm(res["moves"]), res["ratsnest_after_mm"]

    def reference(case):
        """Today's greedy placer called directly on the snapshot, as layout.auto_place always did."""
        n[0] += 1
        path = _copy(case["_base"], work, f"grref{n[0]}")
        snap = M.snapshot(load(path), path)
        res = placer.auto_place(snap, keep=list(case["keep"]), edge_clearance=EDGE, grid=0.5)
        forget()
        return norm(res["moves"]), res["score_after"]

    P.matches_reference(f, reference, gen, seeds=range(4))
