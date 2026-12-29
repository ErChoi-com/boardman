"""explore_schematic: many layouts of one schematic sheet, scored against the constraints, best kept.

Schematic side of the candidate search (explore_core.py has the engine and the constraints file, shared
with explore_layouts). Terms come from the drawing check (check_drawing's rules, counted one by one)
plus wire length, corners, labels and how far apart each function group is spread.

Candidates come from the existing tools: with the sheet's connections given (the same nets / power /
no_connect that auto_layout_schematic takes), auto_layout_schematic runs with different spacings;
without them, tidy_schematic runs with its options, which keeps the connectivity as drawn.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from . import explore_core as E
from ..kicad import sexpr as S
from ..app import check_not_open, mcp

SIDE = "schematic"

T = E.term
T(SIDE, "text_overlap", 20, True, "references, values and labels on each other, on a part's body, or crossed by "
                                  "a wire")
T(SIDE, "wire_through_part", 20, True, "wires running through a part's body")
T(SIDE, "parts_overlap", 50, True, "pairs of parts whose bodies overlap")
T(SIDE, "diagonal_wire", 10, True, "wires that are not horizontal or vertical")
T(SIDE, "off_grid", 10, True, "pin ends off the 1.27 mm grid")
T(SIDE, "wire_crossings", 3, False, "places where wires of two nets cross")
T(SIDE, "too_close", 2, False, "pairs of parts closer than the style's min_clearance")
T(SIDE, "power_upside_down", 2, False, "ground symbols pointing up or supply symbols pointing down")
T(SIDE, "power_sideways", 2, False, "power symbols turned sideways")
T(SIDE, "flow_backwards", 2, False, "signals flowing against the style's flow (inputs left, outputs right)")
T(SIDE, "power_entry_late", 2, False, "connectors that bring a rail onto the board away from where the flow starts")
T(SIDE, "floating_cap", 20, True, "decoupling caps joined to the chip they serve only by name, not by wire")
T(SIDE, "cap_far_from_pin", 5, False, "caps with a ground side further than the style's decap_max from the "
                                      "nearest chip, crystal or connector pin on their net")
T(SIDE, "unwired_part", 20, True, "parts with nothing wired to any pin")
T(SIDE, "power_entry_late", 2, False, "connectors that bring power in but stand past the first quarter of the flow")
T(SIDE, "text_tight", 2, False, "texts nearer than the style's text_gap to something that isn't their own")
T(SIDE, "text_adrift", 2, False, "references and values far from their own part, or nearer to another")
T(SIDE, "wires_side_by_side", 2, False, "wires of two nets that run closer together than the style's wire_gap")
T(SIDE, "wire_detour", 2, False, "wires much longer than the pins they join need (max_detour)")
T(SIDE, "wire_bends", 1, False, "wires with more turns than the style's max_bends for each end")
T(SIDE, "near_but_named", 1, False, "pins within wire_reach of each other that are joined only by name")
T(SIDE, "wire_length", 0.01, False, "wire length, mm")
T(SIDE, "bends", 0.2, False, "wire corners")
T(SIDE, "labels", 0.3, False, "local net labels (each is a jump the reader has to follow)")
T(SIDE, "group_spread", 0.02, False, "for each of params.groups, the width plus height of the box round its parts, mm")
T(SIDE, "netlist_changed", 100, True, "connections the layout broke or made against the expected nets (the sheet "
                                     "as drawn, plus the nets / power given to explore_schematic): nets split in two, "
                                     "plus nets joined that should not be", fixed=True)
E.param(SIDE, "groups", {}, E.is_groups)
E.param(SIDE, "decap_max_mm", 0.0)   # how far a cap may sit from the pin it serves; 0: the project style's decap_max

CHECK_KINDS = {"text_overlap": "text_overlap", "wire_through_part": "wire_through_part",
               "parts_overlap": "parts_overlap", "diagonal_wire": "diagonal_wire", "off_grid": "off_grid",
               "wires_cross": "wire_crossings", "too_close": "too_close", "power_upside_down": "power_upside_down",
               "power_sideways": "power_sideways", "flow_backwards": "flow_backwards", "floating_cap": "floating_cap",
               "cap_far_from_pin": "cap_far_from_pin", "unwired_part": "unwired_part",
               "power_entry_late": "power_entry_late", "text_tight": "text_tight", "text_adrift": "text_adrift",
               "wires_side_by_side": "wires_side_by_side", "wire_detour": "wire_detour", "wire_bends": "wire_bends",
               "near_but_named": "near_but_named"}

# auto_layout_schematic spacings (mm); every other spacing stays the project style's
for _n, _s in (("style", {}), ("roomy", {"clearance": 7.62, "pin_lane": 7.62, "block_gap": 17.78}),
               ("compact", {"clearance": 3.81, "pin_lane": 3.81, "block_gap": 10.16}),
               ("wide_lanes", {"pin_lane": 7.62, "sat_lane": 3.81}), ("text_room", {"text_clearance": 2.54}),
               ("short_labels", {"label_length": 25.4}), ("long_wires", {"label_length": 127.0})):
    E.variant(SIDE, "auto_layout", _n, _s)
for _n, _s in (("tidy", {"orient_passives": True}), ("tidy_keep_turns", {"orient_passives": False})):
    E.variant(SIDE, "tidy", _n, _s)


@E.measurer(SIDE, "sheet", *CHECK_KINDS.values())
def m_drawing(path: str, P: dict) -> dict:
    """check_drawing's rules on this sheet, every crossing counted (max_crossings 0); a cap may sit
    params.decap_max_mm from the pin it serves, or the project style's decap_max when that is 0."""
    from ..sch.sch_drawing_check import _sheet
    out = dict.fromkeys(CHECK_KINDS.values(), 0)
    own = {"decap_max": float(P["decap_max_mm"])} if P["decap_max_mm"] else {}
    for i in _sheet(Path(path), max_crossings=0, **own):
        out[CHECK_KINDS[i["kind"]]] += 1
    return out


@E.measurer(SIDE, "sheet", "wire_length", "bends", "labels", "group_spread")
def m_wires(path: str, P: dict) -> dict:
    from ..sch import schematic as SC
    sch = SC.Sch(path)
    ends, length = {}, 0.0
    for w in S.find(sch.tree, "wire"):
        pts = [(round(float(p[1]), 2), round(float(p[2]), 2)) for p in S.find(S.first(w, "pts"), "xy")]
        for a, b in zip(pts, pts[1:]):
            if a == b:
                continue
            length += abs(a[0] - b[0]) + abs(a[1] - b[1]) if a[0] == b[0] or a[1] == b[1] else \
                ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
            d = "h" if a[1] == b[1] else "v" if a[0] == b[0] else "d"
            ends.setdefault(a, []).append(d)
            ends.setdefault(b, []).append(d)
    bends = sum(1 for ds in ends.values() if len(ds) == 2 and ds[0] != ds[1])
    pos = {}
    for _, _, t in sch.placed():
        info = SC._sym_summary(t)
        at = S.first(t, "at")
        if not str(info.get("ref", "#")).startswith("#"):
            pos[info["ref"]] = (float(at[1]), float(at[2]))
    spread = 0.0
    for pats in (P.get("groups") or {}).values():
        pts = [xy for r, xy in pos.items() if E.matches(r, pats)]
        if len(pts) > 1:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            spread += max(xs) - min(xs) + max(ys) - min(ys)
    return {"wire_length": round(length, 1), "bends": bends, "labels": len(S.find(sch.tree, "label")),
            "group_spread": round(spread, 1)}


def measure(path: str, cons: dict) -> dict:
    return E.measure(SIDE, path, cons, ("sheet",))


def connectivity(path: str, singles: bool = False) -> list:
    """The project's nets as sorted 'REF.PIN' lists (kicad-cli's netlist): those with two pins or more, or
    with singles every net, an unconnected pin being a net of its own."""
    from ..sch.netlist import parts_and_nets
    _, nets = parts_and_nets(path)
    return [sorted({f"{r}.{p}" for r, p, _ in nodes}) for nodes in nets.values() if singles or len(nodes) > 1]


def merged(*groupings) -> list:
    """Pin groups joined wherever they share a pin (union-find)."""
    root = {}

    def top(a):
        while root.setdefault(a, a) != a:
            a = root[a]
        return a
    for groups in groupings:
        for g in groups:
            for p in g[1:]:
                root[top(p)] = top(g[0])
    out = {}
    for p in root:
        out.setdefault(top(p), []).append(p)
    return sorted(sorted(g) for g in out.values() if len(g) > 1)


def netlist_changed(path: str, expect: list) -> int:
    """How far the sheet's connections are from the expected nets (lists of 'REF.PIN'): each expected net it
    splits, plus, for each net on the sheet, each further expected net it joins and any pin it takes in that
    no expected net has, and each net it makes of such pins alone."""
    want = {pin: k for k, g in enumerate(expect) for pin in g}
    parts = {k: set() for k in range(len(expect))}
    n, present = 0, set()
    for i, g in enumerate(connectivity(path, singles=True)):
        present.update(g)
        ks = {want[p] for p in g if p in want}
        for k in ks:
            parts[k].add(i)
        if ks:
            n += len(ks) - 1 + any(p not in want for p in g)
        elif len(g) > 1:                # free pins wired to each other
            n += 1
    for k, g in enumerate(expect):      # a pin gone from the sheet altogether is a piece of its own
        n += len(parts[k]) + sum(p not in present for p in g) > 1
    return n


def worker(spec: dict) -> dict:
    s = dict(spec["settings"])
    if spec["kind"] == "auto_layout":
        from ..sch.sch_autoplace import auto_layout_schematic
        a = spec["layout"]
        auto_layout_schematic(spec["sch"], a["nets"], a.get("power"), a.get("no_connect"), a.get("anchors"),
                              ground_symbol=a.get("ground_symbol"), **s)
    else:
        from ..sch.sch_tidy import tidy_schematic
        tidy_schematic(spec["sch"], **s)
    return {"counts": {**measure(spec["sch"], spec["cons"]),
                       "netlist_changed": netlist_changed(spec["sch"], spec["expect"])}}


@mcp.tool()
def explore_schematic(schematic_path: str, nets: dict | None = None, power: dict | None = None,
                      no_connect: list | None = None, anchors: dict | None = None, ground_symbol: str | None = None,
                      candidates: int | None = None, constraints: dict | None = None, workers: int = 0,
                      apply: bool = False,
                      out_dir: str | None = None) -> dict:
    """Lay out one schematic sheet several ways, score each against the schematic constraints, keep the
    best. Nothing is written unless apply=True.
    With nets (and power / no_connect / anchors / ground_symbol, as auto_layout_schematic takes them), the
    candidates are auto_layout_schematic runs with different spacings (the project style's, roomy, compact,
    wide pin lanes, more text room, shorter / longer wires before labels); a candidate must make those nets
    and keep every net already drawn (auto_layout redraws all wires, so a drawn net left out of nets is lost
    and the candidate rejected); not for a sheet placed more than once. Without nets they are
    tidy_schematic runs, which keep the connectivity.
    candidates (1..7 with nets, 1..2 without; default all of them): how many layouts to try.
    constraints: overrides on top of the project's ({"weights", "hard", "soft", "params"};
    get_layout_constraints(path, side='schematic') shows them).
    workers: candidates run at once (0 = CPUs / 2).
    apply: write the best layout over the sheet, after a checkpoint, if it makes no hard limit worse than the
    sheet has it now and scores better than it; its connections must be exactly the expected ones (a sheet
    that lacks a net asked for can't trade a drawn net for it).
    Returns each candidate's score with every term on its own, the best one and where its files are."""
    check_not_open(schematic_path)
    sch = Path(schematic_path)
    if sch.suffix != ".kicad_sch" or not sch.exists():
        raise FileNotFoundError(f"{schematic_path} is not an existing .kicad_sch")
    kind = "auto_layout" if nets is not None else "tidy"
    if kind == "auto_layout":
        from ..sch.hierarchy import instance_paths
        if len(instance_paths(sch)[1]) > 1:   # nets given by one copy's refs can't be held for the others
            raise ValueError(f"{sch.name} is placed more than once in the hierarchy: auto-layout candidates "
                             f"can't be checked against one copy's nets; leave nets out to tidy it instead")
    if candidates is None:
        candidates = len(E.variants(SIDE, kind))
    for name, v, lo, hi in (("candidates", candidates, 1, len(E.variants(SIDE, kind))), ("workers", workers, 0, 64)):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ValueError(f"{name} must be a whole number from {lo} to {hi}, got {v!r}")
    if not isinstance(apply, bool):
        raise ValueError("apply must be true or false")
    for what, d in (("nets", nets), ("power", power)):
        if d is not None and (not isinstance(d, dict) or not all(
                isinstance(v, list) and all(isinstance(x, str) for x in v) for v in d.values())):
            raise ValueError(f"{what} must be an object like {{'VOUT': ['U1.5', 'R1.1']}}")
    cons = E.load(str(sch), SIDE, constraints)
    t0 = time.time()
    work = Path(out_dir).resolve() if out_dir else Path(tempfile.mkdtemp(prefix="tw-explore-sch-"))
    expect = connectivity(str(sch))     # auto_layout redraws every wire: what is drawn now must come back too
    if kind == "auto_layout":        # a rail is one net across the project: its pins here join the rail's pins there
        from ..sch.netlist import parts_and_nets
        rails = {name: {f"{r}.{q}" for r, q, _ in nodes} for name, nodes in parts_and_nets(str(sch))[1].items()}
        expect = merged(expect, [sorted(set(p)) for p in nets.values()],
                        [sorted(set(p) | rails.get(r, set())) for r, p in (power or {}).items()])
    base = {**measure(str(sch), cons), "netlist_changed": netlist_changed(str(sch), expect)}
    cur = E.score(base, cons)
    vs = E.variants(SIDE, kind)[:candidates]
    layout = {"nets": nets, "power": power, "no_connect": no_connect, "anchors": anchors,
              "ground_symbol": ground_symbol}
    specs = [{"worker": "kicad_mcp.explore.explore_sch:worker", "name": n, "kind": kind, "settings": s, "cons": cons,
              "layout": layout, "expect": expect, "sch": str(E.copy_design(str(sch), work / n))} for n, s in vs]
    runs = E.run_all(specs, workers or max(1, (os.cpu_count() or 2) // 2), work / "_runs")
    # the netlist is held to what is expected outright, not to the sheet as it is: a sheet that lacks a net
    # asked for would otherwise let a candidate trade one of its drawn nets for it
    allowed = {**base, "netlist_changed": 0}
    rows = [E.scored(r, cons, allowed, sch=spec["sch"], settings=spec["settings"]) for spec, r in zip(specs, runs)]
    return {"constraints": {"sources": cons["sources"], "hard": cons["hard"]}, "generator": kind,
            **E.choose(rows, cur, sch, "sch", apply), "work_dir": str(work), "seconds": round(time.time() - t0, 1)}
