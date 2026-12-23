"""Layout: automatic placement, overlap / outline checks, ratsnest, fitting the outline.

auto_place uses the placer ported from claynicholson/copper-kicad-mcp (kicad_mcp/placer.py, MIT);
the snapshot it reads is built here from pcbnew.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import pcbnew

from . import placer as P
from .app import iu, flip, load, mcp, mm, save
from .courtyard import courtyard_bbox_mm as _courtyard
from .edge_check import _mouth, edge_connectors, is_edge_connector


# ----------------------------------------------------------------------------- snapshot
def _bbox_mm(bb) -> list[float]:
    return [mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())]


def _local_geom(fp) -> dict:
    """Front-side, unrotated, at-origin courtyard and pads of a copy of fp."""
    c = pcbnew.FOOTPRINT(fp)
    if c.IsFlipped():
        flip(c)
    c.SetOrientationDegrees(0)
    c.SetPosition(pcbnew.VECTOR2I(0, 0))
    bbox, has_cy = _courtyard(c)
    nets = [p.GetNetname() for p in fp.Pads()]
    pads = []
    for i, p in enumerate(c.Pads()):
        rp = p.GetPosition()  # footprint at origin, rot 0: absolute == local
        attr = p.GetAttribute()
        sz = p.GetDrillSize() if attr == pcbnew.PAD_ATTRIB_NPTH else p.GetSize(pcbnew.F_Cu)
        d = {"num": p.GetNumber(), "net": nets[i] if i < len(nets) else "", "lx": mm(rp.x), "ly": mm(rp.y),
             "w": mm(sz.x), "h": mm(sz.y), "type": _PAD_TYPE.get(attr, "smd")}
        if p.GetPinFunction():
            d["fn"] = p.GetPinFunction()
        if p.GetPinType():
            d["pt"] = p.GetPinType()
        pads.append(d)
    out = {"lbbox": bbox, "courtyard": has_cy, "pad_list": pads}
    ant = _antenna_region(c, bbox, pads)
    if ant:
        out["antenna"] = ant
    # library connectors mark where the board edge goes with a "PCB Edge" text (USB, RJ45, ...)
    for g in c.GraphicalItems():
        if g.GetClass() == "PCB_TEXT" and "pcb edge" in g.GetText().lower():
            out["edge_hint"] = [mm(g.GetPosition().x), mm(g.GetPosition().y)]
            break
    else:
        # an edge socket whose footprint has no marker (HRO's USB-C): its mouth, as check_edge_connectors
        # finds it (the body side away from the pads), goes on the edge all the same, or the plug can't seat
        mouth = _mouth(c) if is_edge_connector(c) else None
        if mouth:
            out["edge_hint"] = [round(mouth[0][0], 4), round(mouth[0][1], 4)]
    return out


_PAD_TYPE = {pcbnew.PAD_ATTRIB_SMD: "smd", pcbnew.PAD_ATTRIB_PTH: "tht", pcbnew.PAD_ATTRIB_NPTH: "npth",
             pcbnew.PAD_ATTRIB_CONN: "conn"}
# antenna detection from copper-kicad-mcp pcb/workers/board.py (MIT)
_RF_RE = re.compile(r"wifi|wlan|wroom|wrover|esp32|esp8266|esp-\d|-mini-1|nrf5\d|ble|bluetooth|rf.?module|"
                    r"antenna|lora|rfm9\d|sx12\d\d|cc1101|xbee|mdbt|hm-1\d|bc832|rak\d{4}|wfm|wifim|bl602|w600|rtl87", re.I)


def _antenna_region(fp, lbbox, pads):
    """RF modules whose courtyard extends well past the pads on one side -> {'side','rect'} local mm."""
    text = " ".join([fp.GetFPIDAsString(), fp.GetValue(), fp.GetLibDescription() or "", fp.GetKeywords() or ""])
    if not _RF_RE.search(text) or not pads or not lbbox:
        return None
    px0 = min(p["lx"] - p.get("w", 0) / 2 for p in pads)
    px1 = max(p["lx"] + p.get("w", 0) / 2 for p in pads)
    py0 = min(p["ly"] - p.get("h", 0) / 2 for p in pads)
    py1 = max(p["ly"] + p.get("h", 0) / 2 for p in pads)
    x0, y0, x1, y1 = lbbox
    gaps = {"top": (py0 - y0, y1 - y0), "bottom": (y1 - py1, y1 - y0),
            "left": (px0 - x0, x1 - x0), "right": (x1 - px1, x1 - x0)}
    side, (g, dim) = max(gaps.items(), key=lambda kv: kv[1][0])
    if g < 3.5 or g < 0.2 * dim:
        return None
    rect = {"top": [x0, y0, x1, py0 - 0.3], "bottom": [x0, py1 + 0.3, x1, y1],
            "left": [x0, y0, px0 - 0.3, y1], "right": [px1 + 0.3, y0, x1, y1]}[side]
    return {"side": side, "rect": [round(v, 3) for v in rect]}


def _outline(b) -> dict | None:
    bb = b.GetBoardEdgesBoundingBox()
    if bb.GetWidth() <= 0:
        return None
    d = {"bbox": _bbox_mm(bb)}
    try:
        ps = pcbnew.SHAPE_POLY_SET()
        if b.GetBoardPolygonOutlines(ps, False) and ps.OutlineCount() > 0:
            o = ps.Outline(0)
            pts = [[mm(o.CPoint(i).x), mm(o.CPoint(i).y)] for i in range(o.PointCount())]
            # the nominal edge: GetBoardEdgesBoundingBox includes half the Edge.Cuts line width,
            # which let parts sit up to 0.05 mm closer to the edge than edge_clearance allows
            nb = ps.BBox()
            if nb.GetWidth() > 0 and nb.GetHeight() > 0:
                d["bbox"] = _bbox_mm(nb)
            if 3 <= len(pts) <= 400:
                d["polygon"] = pts
    except Exception:
        pass
    return d


def _sch_positions(board_path: str) -> dict:
    sch = Path(board_path).with_suffix(".kicad_sch")
    if not sch.exists():
        return {}
    try:
        from .schematic import list_schematic_symbols
        return {s["ref"]: ["/", s["x_mm"], s["y_mm"]] for s in list_schematic_symbols(str(sch))
                if not s["ref"].startswith("#")}
    except Exception:
        return {}


def _by_ref(b) -> list:
    """The board's footprints by reference, then position, then UUID. KiCad keeps them in UUID
    order, which is random for a new board, so anything that walks them in that order differs run
    to run."""
    def key(f):
        p = f.GetPosition()
        return f.GetReference(), p.x, p.y, f.m_Uuid.AsString()
    return sorted(b.GetFootprints(), key=key)


def snapshot(b, board_path: str | None = None) -> dict:
    sch = _sch_positions(board_path) if board_path else {}
    fps = []
    for fp in _by_ref(b):
        pos = fp.GetPosition()
        d = {"ref": fp.GetReference(), "value": fp.GetValue(), "footprint": fp.GetFPIDAsString(),
             "x": mm(pos.x), "y": mm(pos.y), "rot": round(fp.GetOrientationDegrees(), 3) % 360,
             "side": "bottom" if fp.IsFlipped() else "top", "locked": fp.IsLocked()}
        d.update(_local_geom(fp))
        if d["ref"] in sch:
            d["sch"] = sch[d["ref"]]
        fps.append(d)
    # KiCad stores footprints in an order of its own (by random ids), so walk them by reference:
    # the same board then places the same every time.
    fps.sort(key=lambda d: (_natural(d["ref"]), d["footprint"], d["x"], d["y"]))
    keep = sorted(_footprint_keepouts(b), key=lambda d: (d["name"], d["bbox"]))
    return {"footprints": fps, "outline": _outline(b), "keepouts": keep}


def _natural(ref: str) -> list:
    """C2 before C10: digits compare as numbers (text and numbers never meet at one index)."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", ref)]


def _footprint_keepouts(b) -> list[dict]:
    """Rule areas that forbid footprints on the front side: [{name, bbox, polygon?}] (mm). The
    placer treats them as hard keep-outs."""
    out = []
    for z in b.Zones():
        try:
            if not (z.GetIsRuleArea() and z.GetDoNotAllowFootprints()) or not z.IsOnLayer(pcbnew.F_Cu):
                continue
            ol = z.Outline()
            d = {"name": z.GetZoneName() or "rule area", "bbox": _bbox_mm(ol.BBox())}
            if ol.OutlineCount() == 1 and ol.HoleCount(0) == 0:
                o = ol.Outline(0)
                pts = [[mm(o.CPoint(i).x), mm(o.CPoint(i).y)] for i in range(o.PointCount())]
                if 3 <= len(pts) <= 400:
                    d["polygon"] = pts
            out.append(d)
        except Exception:
            continue
    return out


_EDGE_TOL = 0.1   # mm: a mouth this close to the outline is on it (edge_check._TOL)


def _outside(snap: dict, edge: float = 0.0) -> list[str]:
    ol = snap.get("outline")
    if not ol:
        return []
    x0, y0, x1, y1 = ol["bbox"]
    out = []
    for d in snap["footprints"]:
        part = P.Part(d)
        r = part.rect()
        if d.get("edge_hint") and r[0] < x1 and r[2] > x0 and r[1] < y1 and r[3] > y0:
            # edge connector (USB, RJ45...): its mouth is meant to sit on / past the edge. Only then:
            # with the mouth inside the board, a body hanging over another edge is simply off the board
            hx, hy = part.ltf(d["edge_hint"][0], d["edge_hint"][1], part.rot)   # ltf: a bottom part is mirrored
            mx, my = part.x + hx, part.y + hy
            if mx <= x0 + _EDGE_TOL or mx >= x1 - _EDGE_TOL or my <= y0 + _EDGE_TOL or my >= y1 - _EDGE_TOL:
                continue
        if r[0] < x0 + edge or r[1] < y0 + edge or r[2] > x1 - edge or r[3] > y1 - edge:
            out.append(d["ref"])
    return out


def _shape_overlaps(b, pairs: list, gap: float = 0.0) -> list:
    """Of the pairs whose courtyard boxes overlap, those whose courtyards really do, as KiCad's DRC
    judges it (courtyards_overlap): a stepped courtyard (SOT-23, a fuse) leaves room in its corners
    that its box does not. A part with no courtyard is judged by its box, as before."""
    fps: dict = {}   # a reference can repeat (REF** on mounting holes and logos): every footprint of the name
    for fp in b.GetFootprints():
        fps.setdefault(fp.GetReference(), []).append(fp)

    def meet(fa, fb) -> bool:
        ca = fa.GetCourtyard(pcbnew.B_CrtYd if fa.IsFlipped() else pcbnew.F_CrtYd)
        cb = fb.GetCourtyard(pcbnew.B_CrtYd if fb.IsFlipped() else pcbnew.F_CrtYd)
        if not ca.OutlineCount() or not cb.OutlineCount():
            return True   # no courtyard to compare: the boxes' verdict stands
        x = pcbnew.SHAPE_POLY_SET(ca)
        if gap > 0:
            x.Inflate(iu(gap), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, iu(0.005))
        x.BooleanIntersection(cb)
        return x.Area() > 0
    out = []
    for ra, rb in pairs:
        la, lb = fps.get(ra), fps.get(rb)
        if not la or not lb or any(meet(fa, fb) for fa in la for fb in lb if fa is not fb):
            out.append([ra, rb])
    return out


# ----------------------------------------------------------------------------- tools
@mcp.tool()
def layout_report(board_path: str, gap_mm: float = 0.0) -> dict:
    """How good is the placement? Courtyard overlaps (pairs of refs, same side or involving a
    fixed part; the courtyards' own shapes, as KiCad's DRC compares them, grown by gap_mm), parts sticking out of the board outline, total ratsnest length (sum of per-net
    minimum spanning trees, mm: lower = shorter wiring), and unrouted connection count."""
    b = load(board_path)
    snap = snapshot(b, board_path)
    b.BuildConnectivity()
    try:
        unrouted = b.GetConnectivity().GetUnconnectedCount(False)
    except Exception:
        unrouted = None
    return {"overlaps": _shape_overlaps(b, P.overlaps(snap, gap_mm), gap_mm), "outside_outline": _outside(snap),
            "ratsnest_mm": P.score(snap), "unrouted_connections": unrouted,
            "footprints": len(snap["footprints"]), "has_outline": snap["outline"] is not None}


@mcp.tool()
def auto_place(board_path: str, refs: list[str] | None = None, keep: list[str] | None = None,
               spacing_mm: float | None = None, edge_clearance_mm: float = 0.5, grid_mm: float = 0.5,
               apply: bool = True, constraints: dict | None = None, optimize: str = "anneal", seed: int = 0,
               effort: float = 1.0, rules: dict | None = None, fit: dict | None = None) -> dict:
    """Automatic placement inside the board outline, driven by connectivity:
    connectors on the edge, the main IC central, decoupling caps next to the power pins they serve,
    crystal and load caps by the IC, pull-ups and series parts by their pin, the rest by shortest
    wiring; no courtyard overlaps, on a grid, rotations 0/90/180/270.
    refs limits it to those parts (others stay put); keep lists parts to leave where they are.
    Locked and bottom-side parts and mounting holes are treated as fixed obstacles.
    optimize="anneal" (default): the greedy placement above, then simulated annealing (moves, swaps,
    rotations) for shorter wiring; never worse than greedy; deterministic for a given seed; effort
    scales the run time (0.5 quick, 1 default, 3 thorough). optimize="greedy": greedy only.
    constraints (all optional; mm, board coordinates):
      keepouts [[x0,y0,x1,y1],...]  no courtyard inside (hard). Footprint rule areas on the board
                                    (add_keepout no_footprints=True) always count as keep-outs.
      regions {ref: [x0,y0,x1,y1]}  that part's courtyard stays inside the rect (hard).
      together [[refs],...]         keep each group close (soft).
      apart [{"refs":[a,b],"min_mm":d}]  keep a and b at least d apart (soft).
      hot [refs], hot_spacing_mm (5)  spread heat sources at least that far apart (soft).
    Bad or infeasible constraints raise an error and leave the board unchanged. The result's
    constraints_report gives hard_ok, violations and the soft-constraint distances.
    rules not given come from the project's kicad_mcp_layout.json (see layout_rules), then defaults.
    Layout principles are always applied (found from the netlist, no names needed): a switching
    regulator's hot loop (input cap, VIN, SW, catch diode, ground) and switch node are kept small,
    the crystal sits by the MCU oscillator pins, decaps by their pins, switcher inductors / diodes
    away from the crystal. rules tunes them (mm / weights; defaults in brackets):
      decap_max_mm (3), crystal_max_mm (5), xtal_cap_max_mm (3), noise_clearance_mm (10),
      loop_ratio (2.0: hot-loop perimeter within this x (input cap + diode larger sides + VIN-SW pin gap)),
      sw_ratio (1.0: switch-node wiring within this x the inductor's larger courtyard side),
      stage_ratio (1.0: a power-stage part's pad within this x its larger courtyard side of its
      regulator pin), fill_max_ratio (0.85, for fit), loop_weight (3, 0 = off), sw_weight (5).
    The mm and ratio limits are hard: greedy only takes a spot that breaks one when no legal spot
    meets it, and annealing never makes any limit worse. principles_report.limits_broken lists any
    that could not be met.
    principles_report gives per power stage loop_mm / sw_mm, crystal_mm, decap_worst_mm,
    noise_min_mm and the rules used.
    fit {"width": w, "height": h} (mm): first redraw the rectangular outline at that size from the
    same top-left corner (corner radius kept), moving locked parts near a corner (mounting holes)
    so they keep their offset from that corner; refused if the board has tracks, the outline is
    not a rectangle, or the parts do not fit (the file is then left unchanged).
    apply=False only reports the proposed moves. Needs a board outline (set_board_outline).
    overlaps_after: courtyard overlaps left on the board, judged on the courtyards' shapes as
    layout_report and KiCad's DRC do. edge_sockets: what to check on each edge socket after placing: one
    that fitted no edge and sits inside the board, and one seated flush from its body because its
    footprint has no "PCB Edge" marker (most are meant to overhang)."""
    from . import place_anneal as PA
    if optimize not in ("anneal", "greedy"):
        raise ValueError(f"optimize must be 'anneal' or 'greedy', got {optimize!r}")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(f"seed must be an integer, got {seed!r}")
    if isinstance(effort, bool) or not isinstance(effort, (int, float)) or not 0 <= effort <= 20:
        raise ValueError(f"effort must be a number from 0 to 20, got {effort!r}")
    if rules is not None and not isinstance(rules, dict):
        P.validate_rules(rules)   # raises the ValueError naming what rules must be
    rules = {**project_rules(board_path), **(rules or {})}
    rules_in = P.validate_rules(rules)
    b = load(board_path)
    snap = snapshot(b, board_path)
    if not snap["outline"]:
        raise ValueError("No board outline. Call set_board_outline (or fit_board_outline) first.")
    resize = _plan_fit(b, snap, fit, rules_in) if fit is not None else None
    res = PA.place(snap, refs=refs, keep=keep, spacing=spacing_mm, edge_clearance=edge_clearance_mm,
                   grid=grid_mm, constraints=constraints, optimize=optimize, seed=seed, effort=effort, rules=rules)
    if resize and res["unplaced"]:
        raise ValueError(f"fit {fit['width']} x {fit['height']} mm is too small: no room for {res['unplaced']} "
                         "(nothing was changed)")
    skipped = P.auto_skipped(snap, [m["ref"] for m in res["moves"]], refs=refs, keep=keep,
                             unplaced=res["unplaced"])
    for s in skipped:  # copper's fix hints name its own tools
        s.pop("fix", None)
    if apply and resize:
        from .board import draw_outline
        by = {fp.GetReference(): fp for fp in b.GetFootprints()}
        for ref, (x, y) in resize["moved"].items():
            by[ref].SetPosition(pcbnew.VECTOR2I(iu(x), iu(y)))
        x0, y0 = resize["origin"]
        draw_outline(b, x0, y0, fit["width"], fit["height"], resize["radius"])
        if not res["moves"]:
            save(b, board_path)
    if apply and res["moves"]:
        by = {fp.GetReference(): fp for fp in b.GetFootprints()}
        for m in res["moves"]:
            fp = by[m["ref"]]
            if fp.IsFlipped():
                flip(fp)
            fp.SetPosition(pcbnew.VECTOR2I(iu(m["x"]), iu(m["y"])))
            fp.SetOrientationDegrees(m["rot"])
        save(b, board_path)
    after = snapshot(b, board_path) if apply else None
    # what the placement leaves wrong although every part has a place: an edge socket whose mouth is
    # not on the edge (it fitted none, or its mouth can only be guessed), said here rather than left
    # for check_edge_connectors to find
    sockets = []
    placed_now = {m["ref"] for m in res["moves"]}
    for e in (edge_connectors(b) if apply else []):
        back = e.get("set_back_mm")
        if back is None:
            continue
        if back > _EDGE_TOL:
            why = "it fitted no edge" if e["ref"] in placed_now else "auto_place did not move it"
            sockets.append(f"{e['ref']}: its mouth is {back} mm inside the board edge ({why}): move it by "
                           f"{e['move_mm']} mm or make room on an edge, or a plug may not seat")
        elif abs(back) <= _EDGE_TOL and not e["marked"] and e["ref"] in placed_now:
            sockets.append(f"{e['ref']}: seated with its body flush on the edge; its footprint has no \"PCB Edge\" "
                           "marker, and most sockets are meant to overhang by 0.5-1.5 mm: check the datasheet's "
                           "board-edge dimension (the fit_edge_connector prompt makes a marked copy)")
    return {"applied": apply, "edge_sockets": sockets, "moves": res["moves"], "ratsnest_before_mm": res["score_before"],
            "ratsnest_after_mm": res["score_after"], "unplaced": res["unplaced"], "skipped": skipped,
            "roles": res["roles"], "spacing_mm": res["spacing"], "fill_ratio": res["fill_ratio"],
            "overlaps_after": _shape_overlaps(b, P.overlaps(after)) if after else None, "optimize": optimize,
            "seed": seed,
            "constraints_report": res["constraints_report"], "anneal": res["anneal"],
            "principles_report": res["principles_report"],
            "fit": ({"width_mm": fit["width"], "height_mm": fit["height"], "moved": sorted(resize["moved"])}
                    if resize else None)}


def _plan_fit(b, snap, fit, rules) -> dict:
    """Validate `fit`, then rewrite the snapshot's outline (bbox, no polygon) to the new size and
    move locked corner parts in it. The board itself is untouched: auto_place applies the returned
    plan only once the placement is known to fit."""
    if not isinstance(fit, dict) or set(fit) != {"width", "height"}:
        raise ValueError(f"fit must be {{'width': mm, 'height': mm}}, got {fit!r}")
    for k in ("width", "height"):
        v = fit[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise ValueError(f"fit {k} must be a number > 0 mm, got {v!r}")
    if len(b.GetTracks()):
        raise ValueError("fit resizes the board before placing; this board already has tracks / vias")
    edges = [d for d in b.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]
    kinds = sorted(d.GetShape() for d in edges)
    radius = 0.0
    if kinds == [pcbnew.SHAPE_T_RECT]:
        pass
    elif kinds == sorted([pcbnew.SHAPE_T_SEGMENT] * 4 + [pcbnew.SHAPE_T_ARC] * 4) or \
            kinds == [pcbnew.SHAPE_T_SEGMENT] * 4:
        arcs = [d for d in edges if d.GetShape() == pcbnew.SHAPE_T_ARC]
        radius = round(mm(arcs[0].GetRadius()), 4) if arcs else 0.0
    else:
        raise ValueError("fit only resizes a rectangular outline (set_board_outline); this one is another shape")
    x0, y0, x1, y1 = snap["outline"]["bbox"]
    W, H = fit["width"], fit["height"]
    area = sum((d["lbbox"][2] - d["lbbox"][0]) * (d["lbbox"][3] - d["lbbox"][1]) for d in snap["footprints"]
               if d.get("lbbox") and d.get("side", "top") == "top")
    fill_max = rules["fill_max_ratio"]
    if area > fill_max * W * H:
        raise ValueError(f"fit {W} x {H} mm is too small: the top-side courtyards take {area:.0f} mm2, "
                         f"{area / (W * H):.0%} of {W * H:.0f} mm2; rules fill_max_ratio allows {fill_max:.0%} "
                         "(nothing was changed)")
    moved = {}
    zone = rules["corner_zone_ratio"] * min(x1 - x0, y1 - y0)   # old board: what counts as "in a corner"
    for d in snap["footprints"]:
        if not d.get("locked"):
            continue
        x, y = d["x"], d["y"]
        nx = x - x0 if x - x0 <= zone else (x - x1 if x1 - x <= zone else None)
        ny = y - y0 if y - y0 <= zone else (y - y1 if y1 - y <= zone else None)
        if nx is not None and ny is not None:
            d["x"] = round(x0 + nx if nx >= 0 else x0 + W + nx, 4)
            d["y"] = round(y0 + ny if ny >= 0 else y0 + H + ny, 4)
            moved[d["ref"]] = (d["x"], d["y"])
        elif not (x0 <= x <= x0 + W and y0 <= y <= y0 + H):
            raise ValueError(f"locked {d['ref']} at ({x}, {y}) would be outside a {W} x {H} mm board")
    snap["outline"] = {"bbox": [x0, y0, x0 + W, y0 + H]}
    return {"moved": moved, "origin": (x0, y0), "radius": radius}


RULES_FILE = "kicad_mcp_layout.json"
# place_near's search for a free spot, as ratios of the part's courtyard size
NEAR_STEP_RATIO = 0.25   # slide step, x the part's shorter side
NEAR_SLIDE_RATIO = 1.5   # how far along the anchor's side to slide, x the larger of part / anchor size
NEAR_PUSH_RATIO = 2.0    # how far outward to step when the whole side is taken, x the part's larger side


def project_rules(board_path: str) -> dict:
    """The project's saved layout rules ({} if none): <board folder>/kicad_mcp_layout.json {"rules": {...}}."""
    import json
    f = Path(board_path).parent / RULES_FILE
    if not f.exists():
        return {}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"{f} is not valid JSON: {e}") from None
    r = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(r, dict):
        raise ValueError(f"{f} must be {{\"rules\": {{name: value}}}}")
    P.validate_rules(r)
    return r


@mcp.tool()
def layout_rules(board_path: str, rules: dict | None = None, save: bool = False, reset: list[str] | None = None) -> dict:
    """Every auto_place layout rule: hard limits (mm, and ratios that scale with part / board size),
    spacing, weights and annealing settings, each with its default, kind, allowed range, meaning and
    the value in force for this project. Nothing in the placer is a fixed number: all of these are.
    rules {name: value} previews new values (validated); save=True writes them into the project's
    kicad_mcp_layout.json (next to the board), which auto_place reads before its own rules argument.
    reset [names] removes saved overrides (back to the default)."""
    import json
    if rules is not None and not isinstance(rules, dict):
        P.validate_rules(rules)
    if reset is not None and (not isinstance(reset, list) or not all(isinstance(k, str) for k in reset)):
        raise ValueError("reset must be a list of rule names")
    saved = project_rules(board_path)
    if reset:
        bad = [k for k in reset if k not in P.RULES]
        if bad:
            raise ValueError(f"unknown rules {bad}")
        saved = {k: v for k, v in saved.items() if k not in reset}
    new = {**saved, **(rules or {})}
    used = P.validate_rules(new)
    if save or reset:
        f = Path(board_path).parent / RULES_FILE
        f.write_text(json.dumps({"rules": {k: used[k] for k in new}}, indent=2), encoding="utf-8")
    return {"file": str(Path(board_path).parent / RULES_FILE), "saved": bool(save or reset),
            "rules": {k: {"value": used[k], "default": d, "kind": kind, "range": [lo, hi], "meaning": doc,
                          "overridden": k in new}
                      for k, (d, kind, lo, hi, doc) in P.RULES.items()}}


@mcp.tool()
def fit_board_outline(board_path: str, margin_mm: float = 2.0, corner_radius_mm: float = 0.0,
                      refs: list[str] | None = None, grid_mm: float = 0.5) -> dict:
    """Redraw the board outline as a rectangle around the parts' courtyards (all parts, or refs)
    plus margin_mm, rounded out to grid_mm. Use after auto_place or manual placement to shrink the
    board, or before auto_place to size it from where parts were dropped."""
    from .board import set_board_outline
    b = load(board_path)
    rects = []
    for fp in b.GetFootprints():
        if refs and fp.GetReference() not in refs:
            continue
        rects.append(_courtyard(fp)[0])
    if not rects:
        raise ValueError("No footprints to fit")
    import math
    g = grid_mm or 0.01
    x0 = math.floor((min(r[0] for r in rects) - margin_mm) / g) * g
    y0 = math.floor((min(r[1] for r in rects) - margin_mm) / g) * g
    x1 = math.ceil((max(r[2] for r in rects) + margin_mm) / g) * g
    y1 = math.ceil((max(r[3] for r in rects) + margin_mm) / g) * g
    set_board_outline(board_path=board_path, x_mm=round(x0, 4), y_mm=round(y0, 4), width_mm=round(x1 - x0, 4),
                      height_mm=round(y1 - y0, 4), corner_radius_mm=corner_radius_mm)
    return {"x_mm": round(x0, 4), "y_mm": round(y0, 4), "width_mm": round(x1 - x0, 4),
            "height_mm": round(y1 - y0, 4)}


@mcp.tool()
def place_near(board_path: str, ref: str, anchor: str, side: str = "right", gap_mm: float = 0.5,
               rotation_deg: float | None = None) -> dict:
    """Put a part right next to another: side 'left'/'right'/'above'/'below' of anchor (a ref, or a
    pad 'U1.4' to sit beside that pad), courtyards gap_mm apart, centred on the anchor.
    Handy for decoupling caps, pull-ups and LEDs. If that spot is taken it slides along the anchor's
    side, then steps outward, to the nearest free spot (reported as shifted_mm); none -> ValueError."""
    b = load(board_path)
    by = {fp.GetReference(): fp for fp in b.GetFootprints()}
    if ref not in by:
        raise KeyError(f"No footprint {ref!r}")
    fp = by[ref]
    if fp.IsLocked():
        raise ValueError(f"{ref} is locked")
    if "." in anchor:
        from .app import find_pad
        pad = find_pad(b, anchor)
        ar = _bbox_mm(pad.GetBoundingBox())
    else:
        if anchor not in by:
            raise KeyError(f"No footprint {anchor!r}")
        ar = _courtyard(by[anchor])[0]
    if rotation_deg is not None:
        fp.SetOrientationDegrees(rotation_deg)
    r = _courtyard(fp)[0]
    pos = fp.GetPosition()
    px, py = mm(pos.x), mm(pos.y)
    off_l, off_t, off_r, off_b = px - r[0], py - r[1], r[2] - px, r[3] - py  # position inside its courtyard
    cx, cy = (ar[0] + ar[2]) / 2, (ar[1] + ar[3]) / 2
    if side == "right":
        x, y = ar[2] + gap_mm + off_l, cy - ((r[1] + r[3]) / 2 - py)
    elif side == "left":
        x, y = ar[0] - gap_mm - off_r, cy - ((r[1] + r[3]) / 2 - py)
    elif side in ("above", "top"):
        x, y = cx - ((r[0] + r[2]) / 2 - px), ar[1] - gap_mm - off_b
    elif side in ("below", "bottom"):
        x, y = cx - ((r[0] + r[2]) / 2 - px), ar[3] + gap_mm + off_t
    else:
        raise ValueError("side must be left, right, above or below")
    # the spot beside the anchor may hold another part: slide along the anchor's side (nearest first),
    # then step outward, until the courtyard is gap_mm clear of every other part
    others = [_courtyard(o)[0] for o in b.GetFootprints() if o is not fp and o.GetReference() != anchor]
    w, h = r[2] - r[0], r[3] - r[1]
    along = (0, 1) if side in ("right", "left") else (1, 0)
    out = {"right": (1, 0), "left": (-1, 0), "above": (0, -1), "top": (0, -1)}.get(side, (0, 1))
    step = NEAR_STEP_RATIO * min(w, h)
    reach = NEAR_SLIDE_RATIO * max(w, h, ar[2] - ar[0], ar[3] - ar[1])
    slides = [0.0] + [s * k * step for k in range(1, int(reach / step) + 1) for s in (1, -1)]
    pushes = [k * step for k in range(int(NEAR_PUSH_RATIO * max(w, h) / step) + 1)]

    def clear(dx, dy):
        q = (r[0] + x - px + dx, r[1] + y - py + dy, r[2] + x - px + dx, r[3] + y - py + dy)
        return all(q[2] + gap_mm <= o[0] or o[2] + gap_mm <= q[0] or q[3] + gap_mm <= o[1] or o[3] + gap_mm <= q[1]
                   for o in others)
    shift = next(((along[0] * t + out[0] * u, along[1] * t + out[1] * u) for u in pushes for t in slides
                  if clear(along[0] * t + out[0] * u, along[1] * t + out[1] * u)), None)
    if shift is None:
        raise ValueError(f"no free spot {side} of {anchor} for {ref} within {reach:.1f} mm; move a neighbour")
    x, y = x + shift[0], y + shift[1]
    fp.SetPosition(pcbnew.VECTOR2I(iu(x), iu(y)))
    save(b, board_path)
    from .app import fp_info
    info = fp_info(fp)
    if shift != (0, 0):
        info["shifted_mm"] = [round(shift[0], 2), round(shift[1], 2)]
    return info


def _hit(a, b, gap=0.0) -> bool:
    return a[0] < b[2] + gap and a[2] + gap > b[0] and a[1] < b[3] + gap and a[3] + gap > b[1]


def _gap(a, b) -> float:
    """Distance between two boxes, 0 where they touch or overlap."""
    return math.hypot(max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0))


# silkscreen reference placement (tidy_silkscreen): every spacing a named value
SILK_EDGE_MM = 0.3             # label to board edge: our own margin, no fab's published limit
SILK_OBSTACLE_GAP_MM = 0.1     # label to other parts' pads / courtyards
SILK_OWN_PAD_GAP_MM = 0.15     # label to its own pads
SILK_LABEL_GAP_MM = 0.15       # label to label
SILK_OWN_MARGIN_MM = 0.2        # a label is this much nearer its own part than any other part
SILK_UNCLEAR_MM = 0.75          # reported as unclear: another part within this of as near, whose own label is further off
SILK_UNCLEAR_BARE_MM = 0.3      # ... or an unlabelled part within this of as near (nothing else tells the two apart)
SILK_UNCLEAR_PAD_MM = 0.25      # ... or another part's pads nearer the label than its own part's by more than this,
SILK_UNCLEAR_PAD_REACH_MM = 1.5 # ... when those pads are within this of the label
TIDY_SLIDES = (0.0, 0.25, -0.25, 0.5, -0.5)   # along a side, x the room the label has to slide in
TIDY_STEP_RATIO = 0.5          # outward step, x the label height
TIDY_NEAR_STEPS = 2            # steps tried first (upright, then on the body, then turned 90 degrees)
TIDY_FAR_STEPS = 4             # total steps outward before shrinking
TIDY_SCAN_REACH = 2.5          # last, before a label is left out: every place within this x its height of the part
TIDY_SCAN_STEP_MM = 0.25       # ... on this grid
TIDY_SWAP_TRIES = 40           # ... and this many of those spots tried by moving the one label in the way
TIDY_SHRINK = (0.8,)           # text size ratios tried when nothing fits at full size
# Fab minimums, from search extracts of the fabs' own pages on 2026-12-22 (the pages themselves could
# not be opened from here, so not read in full):
#   JLCPCB  text height >= 1.0 mm, stroke >= 0.15 mm, silk within 0.15 mm of a pad is removed
#           (jlcpcb.com/help/article/instructions-for-ordering; its font guide allows 0.8 mm only with a
#           high-precision option: jlcpcb.com/blog/pcb-silkscreen-font-guide)
#   PCBWay  height >= 0.8 mm, stroke >= 0.15 mm (pcbway.com/pcb_prototype/PCB_Manufacturing_tolerances.html)
#   OSH Park  line 5 mil (0.127 mm) recommended, 3 mil for short lines and text; no minimum height given
#           (docs.oshpark.com/services/two-layer/, docs.oshpark.com/design-tools/kicad/kicad-design-rules/)
# 1.0 mm / 0.15 mm are safe for all three; tidy_silkscreen's default gap_mm (0.25) covers JLCPCB's 0.15.
SILK_MIN_TEXT_MM = 1.0         # never shrink below this text height
SILK_MIN_STROKE_MM = 0.15      # ... nor this stroke (about 1:6 of the height)


def _label_spots(cy, w, h, gap, steps, outward):
    """Centres round a courtyard for a w x h label: steps x (above, below, left, right) x slides."""
    cx, cyc = (cy[0] + cy[2]) / 2, (cy[1] + cy[3]) / 2
    sw, sh = cy[2] - cy[0], cy[3] - cy[1]
    out = []
    for k in steps:
        d = gap + k * outward
        for s in TIDY_SLIDES:
            dx = s * max(0.0, sw - w) if sw > w else s * w
            dy = s * max(0.0, sh - h) if sh > h else s * h
            out += [(cx + dx, cy[1] - d - h / 2), (cx + dx, cy[3] + d + h / 2),
                    (cy[0] - d - w / 2, cyc + dy), (cy[2] + d + w / 2, cyc + dy)]
    return out


_LABEL_FIRST = ("J", "P", "CN", "X", "USB", "U", "IC", "D", "LED", "Q", "TP", "SW", "BT", "Y")
_LABEL_LAST = ("R", "C", "L", "FB")


def label_priority(ref: str, footprint: str = "") -> int:
    """Whose reference label matters most on a crowded board: 0 connectors, ICs, polarised parts
    (diodes, LEDs, transistors, polarised capacitors by their CP_ footprint), test points, switches,
    crystals; 2 plain resistors, capacitors, inductors and beads; 1 everything else."""
    pre = re.match(r"[A-Za-z]*", ref).group(0).upper()
    if pre in _LABEL_FIRST or footprint.upper().startswith("CP_"):
        return 0
    return 2 if pre in _LABEL_LAST else 1


def _fab_reference(fp) -> bool:
    """The footprint shows its reference on its fab layer (the assembly drawing), as KiCad's library
    footprints do with a ${REFERENCE} text."""
    fab = pcbnew.B_Fab if fp.IsFlipped() else pcbnew.F_Fab
    ref = fp.GetReference()
    return any(g.GetClass() == "PCB_TEXT" and g.GetLayer() == fab and g.IsVisible()
               and ("${REFERENCE}" in g.GetText() or g.GetText() == ref or g.GetShownText(False) == ref)
               for g in fp.GraphicalItems())


@mcp.tool()
def tidy_silkscreen(board_path: str, gap_mm: float = 0.25, hide_if_no_room: bool = True) -> dict:
    """Move each footprint's reference label to a free spot next to its courtyard: above, below,
    left or right, sliding along the side and stepping out a little, then on the part's own body,
    then turned 90 degrees, then anywhere within 2.5 label heights of the part, then at a smaller size (not below 1.0 mm high, 0.15 mm
    stroke: JLCPCB's standard process) - clear of every pad, other parts, other labels and the board
    edge, and always nearer its own part than any other, so nobody reads it as a neighbour's.
    A label with no such spot is hidden and named in `hidden` (hide_if_no_room; with False it stays
    where it was and is named in `left_in_place`, and where it then lies on another label the pair is
    in `printed_over`: those two print on top of each other until one is moved by hand); one an earlier run hid is tried
    again (shown_again) unless its part is off the BOM. Connectors, ICs, polarised parts, test
    points, switches and crystals take their spots first, so the labels left out are plain resistors
    and capacitors where they can be. A part with no label on the board is still on the assembly
    drawing (export_board_plot of the Fab layer): its fab-layer reference is added where the
    footprint has none (fab_reference_added). `unclear` lists the labels that pass the rule and could
    still be taken for a neighbour's, each with that neighbour and why (the neighbour has no label, its
    own label lies further from it, or the label is nearer the neighbour's pads than its own part's): check those on the assembly drawing before assembling by hand.
    Fixes most silk_overlap / silk_over_copper DRC warnings."""
    if isinstance(gap_mm, bool) or not isinstance(gap_mm, (int, float)) or not 0 <= gap_mm <= 10:
        raise ValueError("gap_mm must be 0..10")
    b = load(board_path)
    fps = _by_ref(b)
    ol = _outline(b)
    edge = ol["bbox"] if ol else None
    # everything keyed by index into fps: references can repeat (REF** on holes and logos)
    cys = {i: _courtyard(fp)[0] for i, fp in enumerate(fps)}
    pads = {i: [_bbox_mm(p.GetBoundingBox()) for p in fp.Pads()] for i, fp in enumerate(fps)}
    placed: dict = {}   # index -> the box its label sits in
    labels = {i: fp.Reference() for i, fp in enumerate(fps)}
    side = {i: fp.GetLayer() for i, fp in enumerate(fps)}
    moved, hidden, shrunk, was_hidden, left = [], [], [], [], []

    def free(r, ref):
        if edge and (r[0] < edge[0] + SILK_EDGE_MM or r[1] < edge[1] + SILK_EDGE_MM
                     or r[2] > edge[2] - SILK_EDGE_MM or r[3] > edge[3] - SILK_EDGE_MM):
            return False
        for other, c in cys.items():
            if other != ref and (_hit(r, c, SILK_OBSTACLE_GAP_MM)
                                 or any(_hit(r, p, SILK_OBSTACLE_GAP_MM) for p in pads[other])):
                return False
        return not (any(_hit(r, p, SILK_OWN_PAD_GAP_MM) for p in pads[ref])
                    or any(_hit(r, o, SILK_LABEL_GAP_MM) for k, o in placed.items() if k != ref))

    def measure(t, angle):
        t.SetTextAngleDegrees(angle)
        t.SetPosition(pcbnew.VECTOR2I(0, 0))
        bb = _bbox_mm(t.GetBoundingBox())
        return bb[2] - bb[0], bb[3] - bb[1], -(bb[0] + bb[2]) / 2, -(bb[1] + bb[3]) / 2

    def plans(t, cy, last=False):
        """(angle, centre) candidates in order of preference for the label's current size.
        last: the spots further out still, tried only before the label is left out."""
        w0, h0, *_ = measure(t, 0)
        out = []
        near, far = range(TIDY_NEAR_STEPS), range(TIDY_NEAR_STEPS, TIDY_FAR_STEPS)
        step = TIDY_STEP_RATIO * h0
        if last:
            # every place within TIDY_SCAN_REACH label heights of the part, nearest first: the listed
            # spots miss a gap that sits off the part's sides and centre lines
            reach, spots = TIDY_SCAN_REACH * h0, []
            for ang, w, h in ((0, w0, h0), (90, h0, w0)):
                nx = int((cy[2] - cy[0] + 2 * reach + w) / TIDY_SCAN_STEP_MM) + 1
                ny = int((cy[3] - cy[1] + 2 * reach + h) / TIDY_SCAN_STEP_MM) + 1
                for i in range(nx + 1):
                    for j in range(ny + 1):
                        x = cy[0] - reach - w / 2 + i * TIDY_SCAN_STEP_MM
                        y = cy[1] - reach - h / 2 + j * TIDY_SCAN_STEP_MM
                        d = _gap((x - w / 2, y - h / 2, x + w / 2, y + h / 2), cy)
                        if d <= reach:
                            spots.append((round(d, 3), ang, round(x, 3), round(y, 3)))
            return [(ang, (x, y)) for _, ang, x, y in sorted(spots)]
        out += [(0, c) for c in _label_spots(cy, w0, h0, gap_mm, near, step)]
        if cy[2] - cy[0] >= w0 and cy[3] - cy[1] >= h0:   # on the part's own body
            out.append((0, ((cy[0] + cy[2]) / 2, (cy[1] + cy[3]) / 2)))
        out += [(90, c) for c in _label_spots(cy, h0, w0, gap_mm, near, step)]
        out += [(0, c) for c in _label_spots(cy, w0, h0, gap_mm, far, step)]
        out += [(90, c) for c in _label_spots(cy, h0, w0, gap_mm, far, step)]
        return out

    def mine(r, ref):
        """The label is clearly nearer its own part than any other on its side (by SILK_OWN_MARGIN_MM:
        a tie, or a hair's difference, still reads as either part's)."""
        own = _gap(r, cys[ref]) + SILK_OWN_MARGIN_MM
        return all(_gap(r, c) >= own for k, c in cys.items() if k != ref and side[k] == side[ref])

    def try_place(t, ref, strict, last=False):
        """strict: only a spot that reads as this part's (mine)."""
        for angle, (x, y) in plans(t, cys[ref], last):
            w, h, ox, oy = measure(t, angle)
            r = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
            if free(r, ref) and (not strict or mine(r, ref)):
                t.SetTextAngleDegrees(angle)
                t.SetPosition(pcbnew.VECTOR2I(iu(x + ox), iu(y + oy)))
                placed[ref] = r
                return angle
        return None

    def make_room(t, ref, strict, last=False):
        """Place the label on a spot only one other label is in the way of, moving that label to
        another free spot of its own; None when no such swap works. Greedy order alone hides a
        small part's label next to a bigger one whose label took the only spot both could use.
        last: over the fine scan's spots too (the first TIDY_SWAP_TRIES that would do)."""
        tries = 0
        for angle, (x, y) in plans(t, cys[ref], last):
            w, h, ox, oy = measure(t, angle)
            r = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
            inway = [k for k, o in placed.items() if _hit(r, o, SILK_LABEL_GAP_MM)]
            if len(inway) != 1 or (strict and not mine(r, ref)):
                continue
            tries += 1
            if last and tries > TIDY_SWAP_TRIES:
                return None
            other = inway[0]
            ot, was = labels[other], placed.pop(other)
            pos, ang = ot.GetPosition(), ot.GetTextAngleDegrees()
            if free(r, ref):
                placed[ref] = r
                if try_place(ot, other, strict) is not None:
                    t.SetTextAngleDegrees(angle)
                    t.SetPosition(pcbnew.VECTOR2I(iu(x + ox), iu(y + oy)))
                    return angle
                del placed[ref]
            placed[other] = was
            ot.SetTextAngleDegrees(ang)
            ot.SetPosition(pos)
        return None

    # the labels a person needs most get their spots first (connectors, ICs, polarised parts, test
    # points), plain resistors and capacitors last, so those are the ones left out when room runs
    # short; within a class the biggest parts first: they have the fewest good spots
    def big_first(i):  # largest part first; same size by reference, not KiCad's file order
        r = cys[i]
        return (label_priority(fps[i].GetReference(), str(fps[i].GetFPID().GetLibItemName())),
                -(r[2] - r[0]) * (r[3] - r[1]), _natural(fps[i].GetReference()), i)
    for ref in sorted(range(len(fps)), key=big_first):   # ref: the footprint's index in fps
        fp = fps[ref]
        t = fp.Reference()
        if not t.IsVisible():   # hidden by an earlier tidy that had no room: tried again, unless off the BOM
            if fp.IsExcludedFromBOM() or fp.IsDNP():   # (a mounting hole, a logo, a part not fitted)
                continue
            t.SetVisible(True)
            was_hidden.append(ref)
        if mm(t.GetTextSize().y) < SILK_MIN_TEXT_MM or mm(t.GetTextThickness()) < SILK_MIN_STROKE_MM:
            k = max(1.0, SILK_MIN_TEXT_MM / max(mm(t.GetTextSize().y), 1e-3))   # a label shrunk below the fab's minimum
            t.SetTextSize(pcbnew.VECTOR2I(round(t.GetTextSize().x * k), round(t.GetTextSize().y * k)))  # (an older tidy, a footprint)
            t.SetTextThickness(max(round(t.GetTextThickness() * k), iu(SILK_MIN_STROKE_MM)))
        size, thick, pos0 = t.GetTextSize(), t.GetTextThickness(), t.GetPosition()
        # only a spot that reads as this part's (nearer it than any other part), even by moving one
        # label or going further out: a label beside the wrong part misleads whoever assembles or
        # probes the board, which is worse than no label
        angle = try_place(t, ref, True)
        angle = make_room(t, ref, True) if angle is None else angle
        angle = try_place(t, ref, True, last=True) if angle is None else angle
        angle = make_room(t, ref, True, last=True) if angle is None else angle
        for ratio in TIDY_SHRINK:
            if angle is not None:
                break
            if mm(size.y) * ratio < SILK_MIN_TEXT_MM:
                break
            t.SetTextSize(pcbnew.VECTOR2I(int(size.x * ratio), int(size.y * ratio)))
            t.SetTextThickness(max(int(thick * ratio), iu(SILK_MIN_STROKE_MM)))
            angle = try_place(t, ref, True)
            if angle is not None:
                shrunk.append(ref)
        if angle is None:
            t.SetTextSize(size)
            t.SetTextThickness(thick)
            t.SetTextAngleDegrees(0)
            t.SetPosition(pos0)
            if hide_if_no_room or ref in was_hidden:   # one already hidden stays so while there is no room
                t.SetVisible(False)
                hidden.append(ref)
            else:
                left.append(ref)
                placed[ref] = _bbox_mm(t.GetBoundingBox())   # it stays and prints: later labels keep off it
            continue
        moved.append(ref)
    rotated = [k for k in placed if labels[k].GetTextAngleDegrees() and k not in left]
    # Labels a person could still take for a neighbour's: another part stands almost as near the label
    # as its own and has no nearer label of its own to tell them apart (it has none, within
    # SILK_UNCLEAR_BARE_MM, or its label lies further from it than this one does, within SILK_UNCLEAR_MM). They pass the own-part rule, so
    # they are named rather than hidden: the assembly drawing settles them.
    unclear = []
    for ref, r in placed.items():
        if ref in left or not labels[ref].IsVisible():
            continue
        own = _gap(r, cys[ref])
        own_pad = min((_gap(r, p) for p in pads[ref]), default=None)
        for k, c in cys.items():
            if k == ref or side[k] != side[ref]:
                continue
            theirs = placed.get(k) if labels[k].IsVisible() else None
            why = None
            if _gap(r, c) - own < SILK_UNCLEAR_MM:
                if theirs is None and _gap(r, c) - own < SILK_UNCLEAR_BARE_MM:
                    why = "the other part has no label"
                elif theirs is not None and _gap(theirs, c) > _gap(r, c):
                    why = "the other part's own label is further from it"
            # courtyards can mislead (a connector's is far larger than its pads): the eye goes by the copper
            their_pad = min((_gap(r, p) for p in pads[k]), default=None)
            if why is None and own_pad is not None and their_pad is not None and \
                    their_pad < own_pad - SILK_UNCLEAR_PAD_MM and their_pad < SILK_UNCLEAR_PAD_REACH_MM:
                why = "it is nearer the other part's pads than its own"
            if why:
                unclear.append({"label": fps[ref].GetReference(), "could_be_read_as": fps[k].GetReference(),
                                "own_mm": round(own, 2), "other_mm": round(_gap(r, c), 2), "why": why,
                                **({"own_pad_mm": round(own_pad, 2), "other_pad_mm": round(their_pad, 2)}
                                   if why.startswith("it is nearer") else {})})
    unclear.sort(key=lambda u: (_natural(u["label"]), _natural(u["could_be_read_as"])))
    # a part with no label on the board must still be found on the assembly drawing: its reference on
    # its fab layer, added at the part's centre where the footprint has none
    fab_added = []
    for ref in hidden:
        fp = fps[ref]
        if _fab_reference(fp):
            continue
        ft = pcbnew.PCB_TEXT(fp)
        ft.SetText("${REFERENCE}")
        ft.SetLayer(pcbnew.B_Fab if fp.IsFlipped() else pcbnew.F_Fab)
        ft.SetMirrored(fp.IsFlipped())
        ft.SetTextSize(pcbnew.VECTOR2I(iu(SILK_MIN_TEXT_MM), iu(SILK_MIN_TEXT_MM)))
        ft.SetTextThickness(iu(SILK_MIN_STROKE_MM))
        ft.SetPosition(fp.GetPosition())
        fp.Add(ft)
        fab_added.append(ref)
    save(b, board_path)
    def names(ks):
        return sorted({fps[k].GetReference() for k in ks}, key=_natural)
    return {"moved": names(moved), "hidden": names(hidden), "rotated": names(rotated), "shrunk": names(shrunk),
            "shown_again": names(set(was_hidden) - set(hidden)), "left_in_place": names(left),
            "printed_over": sorted(sorted([fps[a].GetReference(), fps[k].GetReference()], key=_natural)
                                   for a in left for k, o in placed.items()
                                   if k != a and (k not in left or k > a) and _hit(placed[a], o, 0.0)),
            "fab_reference_added": names(fab_added), "unclear": unclear}
