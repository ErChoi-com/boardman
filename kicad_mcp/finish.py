"""finish_board: from a synced board to one that can be ordered, in one call.

Which placement routes well can't be told before routing it: the same netlist and the same rules come out fully
routed from one random seed and with five nets open from the next. So a few placements are made and routed side by
side, each in its own process and copy of the project, and the best routed one is kept. Nothing in the project
changes until the whole of it has worked."""
from __future__ import annotations

import math
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

import pcbnew

from . import explore_core as E
from .app import check_not_open, forget, load, mcp, mm

FILL = 0.34             # share of the board its parts' courtyards take when finish_board picks the size
GROW = 1.12             # each way, when no placement of a board it sized came out clean
ASPECT = 4 / 3
FINE_PITCH_MM = 0.5     # pins this close need the finer class below to be reached
FINE_CLASS = {"track_width_mm": 0.15, "clearance_mm": 0.15, "via_diameter_mm": 0.5, "via_drill_mm": 0.3}
VIA_AS_MM = 2.0         # a via counts as this much track when two clean boards are compared
KICAD_RULES = {"min_clearance_mm": 0.0, "min_track_width_mm": 0.2, "min_via_diameter_mm": 0.5,
               "min_via_annular_width_mm": 0.1, "min_through_hole_mm": 0.3, "min_hole_clearance_mm": 0.25}
KICAD_CLASS = {"track_width_mm": 0.2, "clearance_mm": 0.2, "via_diameter_mm": 0.6, "via_drill_mm": 0.3}


def _finest_pitch(b) -> float:
    """The smallest distance between two pads of one part (mm); inf for a board with none."""
    best = math.inf
    for f in b.GetFootprints():
        at = sorted((p.GetPosition().x, p.GetPosition().y) for p in f.Pads() if p.IsOnCopperLayer() and p.GetNumber())
        for i, a in enumerate(at):
            for c in at[i + 1:]:
                if c[0] - a[0] > best:
                    break
                best = min(best, math.dist(a, c) or math.inf)
    return best / 1e6


def _size_for(b) -> tuple[float, float]:
    """(width, height) mm that hold the parts at FILL of the area, and the longest of them along the longer side."""
    from .layout import _courtyard
    boxes = [_courtyard(f)[0] for f in b.GetFootprints()]
    sides = [(max(r[2] - r[0], r[3] - r[1]), min(r[2] - r[0], r[3] - r[1])) for r in boxes]
    area = sum(a * c for a, c in sides) / FILL
    h = max(math.sqrt(area / ASPECT), max(c for _, c in sides) + 4)
    w = max(area / h, max(a for a, _ in sides) + 4)
    return math.ceil(w), math.ceil(h)


def _ground_net(b) -> str | None:
    """The ground net with the most pads."""
    from .netlist_design import GROUND
    n = {}
    for f in b.GetFootprints():
        for p in f.Pads():
            name = p.GetNetname()
            if name and GROUND.match(name.rsplit("/", 1)[-1]):
                n[name] = n.get(name, 0) + 1
    return max(n, key=n.get) if n else None


def _set_up(pcb: str, size, fab: str) -> dict:
    """What the board still lacks before it can be laid out: the fab's limits, a net class its finest pins can take,
    an outline, a ground pour. What the user has set is left alone. Returns what was set."""
    from . import board, rules, routing
    did = {}
    b = load(pcb)
    ds = b.GetDesignSettings()
    if all(abs(mm(getattr(ds, rules._RULE_FIELDS[k])) - v) < 1e-6 for k, v in KICAD_RULES.items()):
        rules.set_design_rules(pcb, preset=fab)
        did["rules"] = fab
    now = rules._class_info(rules._classes(load(pcb))["Default"])
    pitch = _finest_pitch(b)
    if pitch <= FINE_PITCH_MM + 1e-6 and all(abs(now[k] - v) < 1e-6 for k, v in KICAD_CLASS.items()):
        least = rules.FAB_PRESETS[fab]
        fine = {"track_width_mm": max(FINE_CLASS["track_width_mm"], least["min_track_width_mm"]),
                "clearance_mm": max(FINE_CLASS["clearance_mm"], least["min_clearance_mm"]),
                "via_diameter_mm": max(FINE_CLASS["via_diameter_mm"], least["min_via_diameter_mm"]),
                "via_drill_mm": max(FINE_CLASS["via_drill_mm"], least["min_through_hole_mm"])}
        rules.set_net_class(pcb, "Default", **fine)
        did["net_class"] = {**fine, "why": f"pins {pitch:.2f} mm apart"}
    if size or load(pcb).GetBoardEdgesBoundingBox().GetWidth() <= 0:
        w, h = size or _size_for(load(pcb))
        board.set_board_outline(pcb, 100, 100, w, h)
        did["board_mm"] = [w, h]
    b = load(pcb)
    net = _ground_net(b)
    if net and not any(not z.GetIsRuleArea() for z in b.Zones()):
        layer = "B.Cu" if b.GetCopperLayerCount() == 2 else "In1.Cu"
        routing.add_zone(pcb, net, layer=layer, fill=False)
        did["pour"] = f"{net} on {layer}"
    return did


def layout_worker(spec: dict) -> dict:
    """One try: place (spec['seed'] not None), route, measure. Runs in a process of its own (explore_core.run_all)."""
    from .guided_route import route_board
    from .layout import auto_place
    pcb, t0, out = spec["pcb"], time.time(), {"name": spec["name"]}
    if spec["seed"] is not None:
        r = auto_place(pcb, seed=spec["seed"])
        out["unplaced"] = r.get("unplaced") or []
    out["place_s"] = round(time.time() - t0, 1)
    route_board(pcb, plan={"global": {**spec["route"], "time_budget_s": spec["route_s"]}})
    return {**out, **_measure(pcb), "seconds": round(time.time() - t0, 1)}


def _measure(pcb: str) -> dict:
    """Connections left open, DRC errors, track length and vias of the board as saved, its pours filled afresh."""
    from .cli_tools import run_drc
    d = run_drc(pcb, max_items=None, refill_zones=True)
    forget(pcb)
    tracks = list(load(pcb).GetTracks())
    vias = [t for t in tracks if t.Type() == pcbnew.PCB_VIA_T]
    return {"open": d["unconnected"], "errors": sum(1 for v in d["details"] if v["severity"] == "error"),
            "tracks_mm": round(sum(t.GetLength() for t in tracks if t.Type() != pcbnew.PCB_VIA_T) / 1e6, 1),
            "vias": len(vias)}


def _rank(r: dict) -> tuple:
    """Fewest parts left off, then nets left open, then DRC errors, then copper."""
    return len(r.get("unplaced") or ()), r["open"], r["errors"], r["tracks_mm"] + VIA_AS_MM * r["vias"], r["name"]


def _clean(r: dict) -> bool:
    return "error" not in r and not (r.get("unplaced") or r["open"] or r["errors"])


def _needs_place(pcb: str) -> bool:
    """No tracks yet, and parts that overlap or lie outside the board: nobody has placed them."""
    from .layout import layout_report
    if len(load(pcb).GetTracks()):
        return False
    r = layout_report(pcb)
    return not r["has_outline"] or bool(r["overlaps"] or r["outside_outline"])


def _starved(pcb: str) -> list[str]:
    """Pads with too little room round them for the spokes of the new pour: one with a hole (a socket's shield tab at
    the board edge) is joined to it solidly, a surface-mount one, which has its own via, is left out of it. Returns
    the solid ones."""
    from .app import save
    from .cli_tools import run_drc
    said = [i for v in run_drc(pcb, max_items=None)["details"] if v["type"] == "starved_thermal" for i in v["items"]]
    pads = {(m.group(2), m.group(1)) for i in said if (m := re.match(r"(?:\w+ )?[Pp]ad (\S+) \[.*\] of (\S+)", i))}
    b, solid = load(pcb), set()
    for f in b.GetFootprints():
        for p in f.Pads():
            if (f.GetReference(), p.GetNumber()) in pads:
                hole = p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH
                p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL if hole else pcbnew.ZONE_CONNECTION_NONE)
                if hole:
                    solid.add(f"{f.GetReference()}.{p.GetNumber()}")
    if pads:
        save(b, pcb)
    return sorted(solid)


def _top_pour(pcb: str) -> dict:
    """A ground pour on the top layer too, kept only if DRC finds no more errors and nothing more open with it."""
    from .routing import add_zone
    b = load(pcb)
    zones = [z for z in b.Zones() if not z.GetIsRuleArea()]
    if b.GetCopperLayerCount() != 2 or len(zones) != 1 or not zones[0].IsOnLayer(pcbnew.B_Cu):
        return {}
    before, was = _measure(pcb), Path(pcb).read_bytes()
    add_zone(pcb, zones[0].GetNetname(), layer="F.Cu", fill=False)
    after, solid = _measure(pcb), []
    for _ in range(3):              # one left out can take the last spoke of its neighbour's
        if after["errors"] <= before["errors"]:
            break
        solid += _starved(pcb)
        after = _measure(pcb)
    if (after["open"], after["errors"]) <= (before["open"], before["errors"]):
        return {"ground_pour": "both sides", **({"solid_pads": solid} if solid else {})}
    Path(pcb).write_bytes(was)
    forget(pcb)
    return {}


ROUTES = ({}, {"via_cost": 2}, {"ripup_rounds": 6, "effort": 2}, {"bend_cost": 1.0}, {"via_cost": 12},
          {"via_cost": 2, "ripup_rounds": 6, "effort": 2})      # ways to route a placement that stays as it is


@mcp.tool()
def finish_board(board_path: str, size_mm: list[float] | None = None, place: bool | None = None, tries: int = 6,
                 seconds: int = 240, fab: str = "jlcpcb", order_files: bool = False) -> dict:
    """Lay a board out in one call: the step after design_from_netlist (or sync_pcb_from_schematic). Sets what is still
    missing (the fab's limits, a net class fine enough for the closest pins, a board size, a ground pour), then places
    and routes the board in several ways side by side, keeps the one with nothing open, no DRC error and the least
    copper, pours ground on the top, tidies the labels and runs DRC. What you have set or placed yourself stays.
    size_mm: [width, height] of the board; left out, an outline already drawn stays, else one is picked from the parts.
    place: true places every part that isn't locked again; left out, only a board nobody has placed yet is placed.
    tries: how many ways at most (it stops at the first round with a clean one). seconds: start no more rounds after
    this long. fab: 'jlcpcb' | 'pcbway' | 'oshpark'. order_files=True: fab_package too, when the board is clean.
    Returns ok, what is left to fix (left), and the board's figures. A checkpoint is taken before the board is written."""
    from .checkpoints import checkpoint
    from .rules import FAB_PRESETS
    if fab not in FAB_PRESETS:
        raise ValueError(f"unknown fab {fab!r}; choose from {sorted(FAB_PRESETS)}")
    if size_mm is not None and (not isinstance(size_mm, (list, tuple)) or len(size_mm) != 2 or
                                not all(isinstance(v, (int, float)) and 5 <= v <= 500 for v in size_mm)):
        raise ValueError("size_mm wants [width, height], each 5 to 500")
    if not 1 <= tries <= 24 or not 10 <= seconds <= 3600:
        raise ValueError("tries wants 1 to 24, seconds 10 to 3600")
    pcb = Path(board_path).resolve()
    if pcb.suffix != ".kicad_pcb" or not pcb.exists():
        raise FileNotFoundError(f"{board_path} is not an existing .kicad_pcb")
    check_not_open(pcb)
    if not list(load(str(pcb)).GetFootprints()):
        raise ValueError("the board has no parts yet: design_from_netlist or sync_pcb_from_schematic puts them there")
    work = Path(tempfile.mkdtemp(prefix="boardman-finish-"))
    try:
        base = str(E.copy_design(str(pcb), work / "base"))
        place = _needs_place(base) if place is None else place
        did = _set_up(base, size_mm, fab)
        rows = _rounds(base, work, did, place, tries, seconds)
        good = sorted((r for r in rows if "error" not in r), key=_rank)
        if not good:
            raise RuntimeError(f"no try finished: {rows[0]['error']}")
        best = good[0]
        out = _finishing(best["pcb"])
        check_not_open(pcb)             # it took a while: KiCad may have opened the board since
        cp = checkpoint(str(pcb), "before-finish")
        for ext in (".kicad_pro", ".kicad_pcb"):
            src, dst = Path(best["pcb"]).with_suffix(ext), pcb.with_suffix(ext)
            if src.exists():
                new = dst.with_name(dst.name + ".new")
                shutil.copy2(src, new)
                new.replace(dst)
    finally:
        forget()
        shutil.rmtree(work, ignore_errors=True)
    bb = load(str(pcb)).GetBoardEdgesBoundingBox()
    res = {"ok": not out["left"], **out, "board_mm": [round(mm(bb.GetWidth()), 1), round(mm(bb.GetHeight()), 1)],
           "set": {k: v for k, v in did.items() if k != "board_mm"}, "kept": best["name"],
           "tries": [{k: r[k] for k in ("name", "open", "errors", "tracks_mm", "vias", "unplaced", "seconds", "error")
                      if r.get(k) not in (None, [])} for r in rows],
           "checkpoint": cp["id"]}
    if order_files and res["ok"]:
        from .fab import fab_package
        res["order"] = fab_package(str(pcb), fab="jlcpcb" if fab == "jlcpcb" else "generic")
    return res


def _rounds(base: str, work: Path, did: dict, place: bool, tries: int, seconds: float) -> list[dict]:
    """The tries, a round of as many as run at once at a time, until one is clean, the tries run out or the time does.
    A board whose size was picked here grows after a round with nothing clean."""
    from .board import set_board_outline
    at_once = min(tries, max(1, (os.cpu_count() or 2) - 1))
    t0, rows, size = time.time(), [], did.get("board_mm")
    while len(rows) < tries and (not rows or time.time() - t0 < seconds):
        specs = []
        for i in range(len(rows), min(tries, len(rows) + at_once)):
            name = f"{'placement' if place else 'routing'}-{i + 1}"
            specs.append({"worker": "kicad_mcp.finish:layout_worker", "name": name, "seed": i if place else None,
                          "route": {} if place else ROUTES[i % len(ROUTES)], "route_s": 90,
                          "pcb": str(E.copy_design(base, work / name)), "timeout": 900})
        got = E.run_all(specs, at_once, work / "runs")
        rows += [{**r, "pcb": s["pcb"]} for s, r in zip(specs, got)]
        if any(_clean(r) for r in rows):
            break
        if size and place and len(rows) < tries:
            size = [math.ceil(v * GROW) for v in size]
            set_board_outline(base, 100, 100, *size)
            _refit_pour(base)
    return rows


def _refit_pour(pcb: str):
    """The pours drawn over the whole board follow its new outline."""
    from .app import save
    b = load(pcb)
    bb = b.GetBoardEdgesBoundingBox()
    for z in b.Zones():
        if not z.GetIsRuleArea():
            line = z.Outline()
            line.RemoveAllContours()
            line.NewOutline()
            for x, y in ((bb.GetX(), bb.GetY()), (bb.GetRight(), bb.GetY()), (bb.GetRight(), bb.GetBottom()),
                         (bb.GetX(), bb.GetBottom())):
                line.Append(x, y)
    save(b, pcb)


def _finishing(pcb: str) -> dict:
    """The top pour, a second go at what is open or wrong, the labels, and the board's figures with what is left."""
    from .board_repair import _trim_stubs, repair_routing
    from .cli_tools import SILK_KINDS, run_drc
    from .layout import tidy_silkscreen
    forget(pcb)
    m = _measure(pcb)
    if m["open"] or m["errors"]:
        repair_routing(pcb)
    _trim_stubs(pcb)
    both = _top_pour(pcb)
    silk = tidy_silkscreen(pcb)
    m = _measure(pcb)
    d = run_drc(pcb, max_items=None)
    say = lambda v: f"{v['description']}: " + "; ".join(v["items"][:2])  # noqa: E731
    left = [say(v) for v in d["unconnected_details"]] + [say(v) for v in d["details"] if v["severity"] == "error"
                                                         or v["type"] in SILK_KINDS]
    out = {"left": left[:12], **m, **both}
    if len(left) > 12:
        out["left_more"] = len(left) - 12
    if silk["hidden"]:
        out["labels_with_no_room"] = silk["hidden"]
    return out
