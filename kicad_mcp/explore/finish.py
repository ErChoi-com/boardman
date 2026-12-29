"""finish_board: from a synced board to one that can be ordered, in one call.

Which placement routes well can't be told before routing it: the same netlist and the same rules come out fully
routed from one random seed and with five nets open from the next. So a few placements are made and routed side by
side, each in its own process and copy of the project, and the best routed one is kept. Nothing in the project
changes until the whole of it has worked."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
import time
from collections import Counter
from pathlib import Path

import pcbnew

from . import explore_core as E
from . import explore_pcb as XP
from . import told as T
from ..app import check_not_open, forget, load, mcp, mm, progress
from ..pcb.edge_silk import outline_of, stands_on

FILL = 0.34             # share of the board its parts' courtyards take when finish_board picks the size
BELOW_TOO = 0.6         # sides='both': room the bottom adds, as a share of the top's (a board that comes out open grows anyway)
PIN_WIDE = ", as wide as the pad of"    # what _too_thin says of a track that no other layout makes wider
GROW = 1.12             # each way, when no placement of a board it sized came out clean
SIZES = (1.0, 0.9, 1.0)   # of the size picked from the parts, tried side by side: labels need the room more often than parts do
ASPECT = 4 / 3
FINE_PITCH_MM = 0.5     # pins this close need the finer class below to be reached
FINE_CLASS = {"track_width_mm": 0.15, "clearance_mm": 0.15, "via_diameter_mm": 0.5, "via_drill_mm": 0.3}
AROUND_MM = 2.0         # board left round parts that stood there before it had an outline
HOLE_IN_MM = 0.5        # between a corner hole's courtyard and the board edge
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


def _size_for(b, part: float = 1.0, sides: str = "top") -> tuple[float, float]:
    """(width, height) mm that hold the parts at FILL of the area, each way times part; never too short for the longest
    of them along the longer side. sides 'both': the bottom holds BELOW_TOO as much again."""
    from ..pcb.layout import _courtyard
    boxes = [_courtyard(f)[0] for f in b.GetFootprints()]
    long_short = [(max(r[2] - r[0], r[3] - r[1]), min(r[2] - r[0], r[3] - r[1])) for r in boxes]
    area = sum(a * c for a, c in long_short) / FILL / (1 + BELOW_TOO if sides == "both" else 1)
    least_w, least_h = max(a for a, _ in long_short) + 4, max(c for _, c in long_short) + 4
    h = max(math.sqrt(area / ASPECT), least_h)
    w = max(area / h, least_w)
    return math.ceil(max(w * part, least_w)), math.ceil(max(h * part, least_h))


def _largest_net(b, *named) -> str | None:
    """The net with the most pads among those whose name, without its sheet, one of the patterns matches."""
    n = Counter(p.GetNetname() for f in b.GetFootprints() for p in f.Pads()
                if any(rx.match(p.GetNetname().rsplit("/", 1)[-1]) for rx in named))
    return max(sorted(n), key=n.get) if n else None


def _boxes(b, refs) -> list:
    from ..pcb.layout import _courtyard
    return [_courtyard(f)[0] for f in b.GetFootprints() if f.GetReference() in refs]


def _off_board(b) -> set[str]:
    """The parts with no pad on the board. One that hangs over the edge (an antenna, a socket) stands on it."""
    edge = outline_of(b)
    return set() if edge is None else {f.GetReference() for f in b.GetFootprints() if not stands_on(edge, f)}


def _to_place(pcb: str) -> set[str]:
    """The parts nobody has placed yet: those off the board, and those still where sync_pcb_from_schematic sets new
    parts down (rows of five, 6 mm apart, from its first spot). None once there are tracks."""
    b = load(pcb)
    if len(b.GetTracks()):
        return set()
    parts, down = list(b.GetFootprints()), {}
    for f in parts:
        x, y = ((mm(v) - 100) / 6 for v in (f.GetPosition().x, f.GetPosition().y))
        as_set_down = abs(f.GetOrientationDegrees()) % 360 == (180 if f.IsFlipped() else 0)    # turning over leaves it at 180
        if not f.IsLocked() and as_set_down and abs(x - round(x)) + abs(y - round(y)) < 1e-6 \
                and 0 <= round(x) < 5 and y >= 0:
            down[f.GetReference()] = round(x), round(y)
    spots = set(down.values())
    if (0, 0) not in spots and not (len(down) >= len(parts) / 4 and any((x + 1, y) in spots for x, y in spots)):
        down = {}       # a part or two on such a spot by chance, or a grid of the user's own
    return set(down) | _off_board(b)


def _board_box(b) -> list[float] | None:
    """[left, top, right, bottom] mm of the outline, without the width of its line; None when none is drawn."""
    from ..pcb.layout import _outline
    ol = _outline(b)
    return ol and ol["bbox"]


def _resize(pcb: str, w: float, h: float) -> bool:
    """Give the board a new size, its top left corner staying put; a pour over the whole board follows. False: it had
    that size."""
    from ..app import save
    from ..pcb.board import set_board_outline
    x0, y0, x1, y1 = _board_box(load(pcb))
    if abs(x1 - x0 - w) < 0.05 and abs(y1 - y0 - h) < 0.05:
        return False
    set_board_outline(pcb, x0, y0, w, h)
    b = load(pcb)
    for z in b.Zones():
        r = z.Outline().BBox()
        near = (mm(r.GetLeft()) - x0, mm(r.GetTop()) - y0, mm(r.GetRight()) - x1, mm(r.GetBottom()) - y1)
        if not z.GetIsRuleArea() and max(map(abs, near)) < 0.5:
            line = z.Outline()
            line.RemoveAllContours()
            line.NewOutline()
            for x, y in ((x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)):
                line.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
            z.UnFill()
    save(b, pcb)
    return True


def _set_up(pcb: str, size, fab: str, loose=None, layers: int | None = None, sides: str = "top") -> dict:
    """What the board still lacks before it can be laid out: the fab's limits, a net class its finest pins can take,
    an outline, a ground pour (from four layers on, inside the board, with the supply that has the most pads on the
    layer below it). What the user has set is left alone. loose: the parts not placed yet (None: all).
    Returns what was set."""
    from ..pcb import board, rules, routing
    from ..design.netlist_design import GROUND, POWER
    from ..checks.signals import SUPPLY_NAME
    did = {}
    if layers and layers > load(pcb).GetCopperLayerCount():
        routing.set_copper_layers(pcb, layers)
        did["copper_layers"] = layers
    b = load(pcb)
    ds = b.GetDesignSettings()
    now = {k: mm(getattr(ds, f)) for k, f in rules._RULE_FIELDS.items()}
    if all(abs(now[k] - v) < 1e-6 for k, v in KICAD_RULES.items()):
        rules.set_design_rules(pcb, preset=fab)
        did["rules"] = fab
    elif low := {k: v for k, v in (rules.fab_limits(pcb, fab)[0] or {}).items() if k in now and now[k] < v - 1e-6}:
        rules.set_design_rules(pcb, **low)      # the owner's rules stand, but for what the fab can't make: the router would draw to it
        did["rules_raised_to_what_the_fab_makes"] = {k: [now[k], v] for k, v in low.items()}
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
    b = load(pcb)
    if _board_box(b):
        if size and _resize(pcb, *size):
            did["board_mm"] = list(size)
    else:
        x, y, (w, h) = 100, 100, size or _size_for(b, sides=sides)
        stand = _boxes(b, {f.GetReference() for f in b.GetFootprints()} - loose) if loose is not None else []
        if stand:       # round the parts that have their place already
            x, y = math.floor(min(r[0] for r in stand) - AROUND_MM), math.floor(min(r[1] for r in stand) - AROUND_MM)
            if not size:
                need = [math.ceil(max(r[i + 2] for r in stand) + AROUND_MM) - (x, y)[i] for i in (0, 1)]
                w, h = [max(n, s) for n, s in zip(need, (w, h))] if loose else need
        board.set_board_outline(pcb, x, y, w, h)
        did["board_mm"] = [w, h]
        did["picked"] = not size and not stand
    b = load(pcb)
    has = {b.GetLayerName(x) for z in b.Zones() if not z.GetIsRuleArea() for x in z.GetLayerSet().CuStack()}
    inside = b.GetCopperLayerCount() > 2
    if not has or (layers and inside and not has & {"In1.Cu", "In2.Cu"}):   # asked for layers: pours outside may stay
        ground, supply = _largest_net(b, GROUND), _largest_net(b, POWER, SUPPLY_NAME) if inside else None
        last = b.GetCopperLayerCount() - 2      # from six layers on: ground beside both outer layers, the supply between
        pours = [(ground, "In1.Cu" if inside else "B.Cu"), (supply, f"In{max(2, last - 1)}.Cu")] + [(ground, f"In{last}.Cu")] * (last > 3)
        two = sides != "top" and not inside        # parts and tracks cut up a pour on either side, so each side's joins what the other's can't
        if two:
            pours = [(ground, "F.Cu"), (ground, "B.Cu")]
        pours = [(net, layer) for net, layer in pours if net]
        for net, layer in pours:
            routing.add_zone(pcb, net, layer=layer, fill=False)
        if two and pours:
            _joined_solidly(pcb)
            did["ground_pads"] = "surface-mount ones joined to the pour without thermal spokes: on a board this full there is no room for those"
        if pours:
            did["pour"] = ", ".join(f"{net} on {layer}" for net, layer in pours)
    return did


def _joined_solidly(pcb: str) -> None:
    """Pours that take surface-mount pads whole and give spokes only to pins with a hole. Spokes need free copper on two sides of a pad; a pad
    that finds none is an error, and the router then gives up good tracks beside it."""
    from ..app import save
    b = load(pcb)
    for z in b.Zones():
        if not z.GetIsRuleArea():
            z.SetPadConnection(pcbnew.ZONE_CONNECTION_THT_THERMAL)
    save(b, pcb)


SIDES = ("top", "small", "both")
OWN_POUR = "ground on top, by finish_board"


def layout_worker(spec: dict) -> dict:
    """One try: place (spec['place']: all, or the named parts), route, measure, and finish a clean one. Runs in a process of its own (explore_core.run_all)."""
    from ..pcb.guided_route import route_board
    from ..pcb.arrange_choices import limits_missed, loosened, placed
    pcb, t0, out = spec["pcb"], time.time(), {"name": spec["name"]}
    if spec["place"]:
        every = {f.GetReference() for f in load(pcb).GetFootprints() if not f.IsLocked()}
        placing = every if spec["place"] is True else set(spec["place"])
        holes = _holes_to_corners(pcb, placing)
        refs = None if spec["place"] is True else sorted(placing - holes)
        if refs is None or refs:
            steer = spec.get("steer") or {}
            if spec["place"] is True:
                _bare(pcb)
            r = placed(pcb, sides=spec["sides"], refs=refs, seed=spec["seed"], mend=bool(spec.get("mend")), **steer)
            out["unplaced"] = r["unplaced"]
            if spec.get("until") == "place":
                out["wires_mm"] = r["wire_mm"]
            how = {k: steer.get(k) for k in ("constraints", "rules")}
            out["limits_missed"] = len(limits_missed(pcb, **how))
            out.update(loosened(pcb, **how))
    out["place_s"] = round(time.time() - t0, 1)
    if spec.get("until") == "place" or out.get("unplaced"):       # a board that lacks a part isn't worth minutes of routing
        out.update(_not_routed(pcb))
        return {**out, "seconds": round(time.time() - t0, 1)}
    _other_grounds(pcb)
    _so_far(pcb).write_text(json.dumps(out), encoding="utf-8")
    route_board(pcb, plan={"global": {**spec["route"], "time_budget_s": spec["route_s"]}})
    out.update(_measure(pcb))
    if _clean(out):
        out["done"] = _finishing(pcb, [])
    elif spec["place"]:
        out["room"] = T.trouble_of(pcb, spec.get("steer")).get("room") or {}
    return {**out, "seconds": round(time.time() - t0, 1)}


OTHER_GROUND = "a second ground, by finish_board"
MANY = 6                # pads from which on the router leaves a ground net to a pour


def _other_grounds(pcb: str) -> list[str]:
    """A ground of its own (a power stage's, an analog part's) that nobody has poured: an area round its pads on both outer layers, over the board-wide
    pours. The router takes such a net for poured and would leave every pad of it open."""
    from ..app import save
    from ..design.netlist_design import GROUND
    from ..output.gerber_view import _hull
    from ..pcb.routing import add_zone
    b = load(pcb)
    poured, at = {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea()}, {}
    for p in b.GetPads():
        if GROUND.match(p.GetNetname().rpartition("/")[2] or "") and p.GetNetname() not in poured:
            box = p.GetBoundingBox()
            at.setdefault(p.GetNetname(), []).append([(mm(x), mm(y)) for x in (box.GetLeft(), box.GetRight()) for y in (box.GetTop(), box.GetBottom())])
    if not poured:          # there is no board-wide ground either: that is somebody's choice
        return []
    done = []
    for net, pads in sorted(at.items()):
        if len(pads) < MANY:
            continue
        xy = [(x + dx, y + dy) for pad in pads for x, y in pad for dx, dy in ((-ROUND_MM, 0), (ROUND_MM, 0), (0, -ROUND_MM), (0, ROUND_MM))]
        for layer in ("F.Cu", "B.Cu"):
            add_zone(pcb, net, layer=layer, polygon_mm=[list(p) for p in _hull(xy)], priority=1 + len(done), fill=False)
        done.append(net)
    if done:
        b = load(pcb)
        for z in b.Zones():
            if z.GetNetname() in done:
                z.SetZoneName(OTHER_GROUND)
        save(b, pcb)
    return done


ROUND_MM = 0.5          # so much pour beyond a ground's outermost pads: a via's room


def _so_far(pcb: str) -> Path:
    return Path(pcb).with_suffix(".so-far.json")


def _cut_short(row: dict, pcb: str) -> dict:
    """A try that ran out of time while it was routing, as far as it had come: the router writes the board after each of its stages, and half an
    hour's work with a few connections open is worth more than an error."""
    if "timed out" not in str(row.get("error")) or not _so_far(pcb).exists():
        return row
    try:
        forget(pcb)
        return {**{k: v for k, v in row.items() if k != "error"}, **json.loads(_so_far(pcb).read_text(encoding="utf-8")), **_measure(pcb),
                "stopped": row["error"].rpartition(": ")[2]}
    except Exception:           # it was cut off while the file was being written
        return row


def _bare(pcb: str) -> None:
    """Every part is placed anew: the tracks that joined the old places go, but for locked ones, and so does the pour that _top_pour laid
    round them. The router then starts from what it had the first time; with the top poured already it takes longer and does worse."""
    from ..app import save
    b = load(pcb)
    old = [t for t in b.GetTracks() if not t.IsLocked()] + [z for z in b.Zones() if z.GetZoneName() in (OWN_POUR, OTHER_GROUND)]
    for t in old:
        b.Delete(t)
    if old:
        save(b, pcb)


def _holes_to_corners(pcb: str, placing: set[str]) -> set[str]:
    """The mounting holes nobody has placed go to the board's corners, then to the middles of its sides, clear of what
    stands there already; the placer takes holes as they stand. placing: the parts that will move, so they are in
    nobody's way. Returns the holes moved."""
    from ..app import save
    from ..pcb.layout import _courtyard
    b, loose = load(pcb), _to_place(pcb)
    x0, y0, x1, y1 = _board_box(b)
    is_hole = lambda f: str(f.GetFPID().GetLibItemName()).startswith("MountingHole")  # noqa: E731
    holes = sorted((f for f in b.GetFootprints() if is_hole(f) and f.GetReference() in loose and not f.IsLocked()),
                   key=lambda f: f.GetReference())
    moving = {f.GetReference() for f in holes}
    stay = [_courtyard(f)[0] for f in b.GetFootprints() if f.GetReference() not in moving | placing]
    moved = set()
    for f in holes:
        r = _courtyard(f)[0]
        half = max(r[2] - r[0], r[3] - r[1]) / 2 + HOLE_IN_MM
        (l, t), (r, u), (cx, cy) = (x0 + half, y0 + half), (x1 - half, y1 - half), ((x0 + x1) / 2, (y0 + y1) / 2)
        for x, y in ((l, t), (r, u), (r, t), (l, u), (cx, t), (cx, u), (l, cy), (r, cy)):
            box = (x - half, y - half, x + half, y + half)
            if any(box[0] < s[2] and s[0] < box[2] and box[1] < s[3] and s[1] < box[3] for s in stay):
                continue
            f.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
            stay.append(box)
            moved.add(f.GetReference())
            break
    if moved:
        save(b, pcb)
    return moved


def _across_edge(b) -> set[str]:
    """Parts with a hole that isn't wholly on the board: the fab would mill into it, and DRC says nothing."""
    edge = outline_of(b)
    if edge is None:
        return set()
    lines = [pcbnew.SEG(c.CPoint(k), c.CPoint((k + 1) % c.PointCount())) for i in range(edge.OutlineCount())
             for c in [edge.COutline(i)] for k in range(c.PointCount())]
    return {f.GetReference() for f in b.GetFootprints() if stands_on(edge, f) for p in f.Pads() if p.HasHole() and (
        not edge.Contains(p.GetPosition())
        or min(s.Distance(p.GetPosition()) for s in lines) < max(p.GetDrillSize().x, p.GetDrillSize().y) // 2)}


def _not_routed(pcb: str) -> dict:
    """_measure of a layout that isn't to be routed yet: no connection counts as open; what the parts themselves do wrong is an error."""
    return {**_measure(pcb), "open": 0}


def _measure(pcb: str) -> dict:
    """Connections left open, DRC errors, track length and vias of the board as saved, its pours filled afresh."""
    from ..checks.cli_tools import run_drc
    d = run_drc(pcb, max_items=None, refill_zones=True)
    forget(pcb)
    tracks = list(load(pcb).GetTracks())
    vias = [t for t in tracks if t.Type() == pcbnew.PCB_VIA_T]
    return {"open": d["unconnected"], "errors": sum(1 for v in d["details"] if v["severity"] == "error"),
            "tracks_mm": round(sum(t.GetLength() for t in tracks if t.Type() != pcbnew.PCB_VIA_T) / 1e6, 1),
            "vias": len(vias)}


def _power(pcb: str) -> tuple[list[str], list[str]]:
    """(the power tracks and vias that check_copper finds too thin for the currents in the intent, the supplies whose current nobody
    has said, so that no width was judged): the first [] when the intent gives no loads or the check can't be made: check_board says why."""
    from ..checks.copper_check import check_copper
    try:
        if not json.loads((Path(pcb).parent / "intent.json").read_text(encoding="utf-8")).get("loads"):
            raise ValueError("no loads")
        got = check_copper(pcb)
    except (OSError, ValueError, KeyError, RuntimeError):
        return [], sorted({t.GetNetname() for t in load(pcb).GetTracks() if XP.is_power(t.GetNetname())})
    found = got["findings"]
    known = {f["net"] for f in found if f["check"] in ("track_current", "via_current") and f["value"] > 1e-4}
    unsaid = sorted(n for n in got["nets"] if n not in known and not XP.is_ground(n)
                    and any(t.GetNetname() == n for t in load(pcb).GetTracks()))
    tracks, pads = {t.m_Uuid.AsString()[:8]: t for t in load(pcb).GetTracks()}, list(load(pcb).GetPads())

    def why(f):
        """Said of a track no wider than the pin's own pad it runs into: no layout can do better."""
        t = tracks.get(f["item"].split()[-1])
        pin = t and t.Type() != pcbnew.PCB_VIA_T and next(
            (p for p in pads if p.GetNetCode() == t.GetNetCode() and min(p.GetSize().x, p.GetSize().y) <= t.GetWidth()
             and (p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd()))), None)
        return f"{PIN_WIDE} {pin.GetParentFootprint().GetReference()}.{pin.GetNumber()}: thicker copper or a higher " \
               "copper.temp_rise_c in the intent settles it" if pin else ""
    return [f"{f['net']}: {f['item']} at {f['at']} carries {f['value']:g} A, {f['limit']:g} A allowed{why(f)}" for f in found
            if f["check"] in ("track_current", "via_current") and not f["ok"]], unsaid


def _too_thin(pcb: str) -> list[str]:
    return _power(pcb)[0]


def _rank(r: dict) -> tuple:
    """Fewest parts left off, then nets left open, then DRC errors, then limits of the placement that are missed, then power copper too
    thin for its current, then what an engineer would want to see (told.look_at: a line that goes all round, a pair that differs), then labels with no room, then the smallest board where the tries differ in size, then copper."""
    done = r.get("done") or {}
    return (len(r.get("unplaced") or ()), r["open"], r["errors"], r.get("limits_missed") or 0, len(done.get("left") or ()) + len(done.get("print_flaws") or ()),
            len(done.get("power_too_thin") or ()), len(done.get("look_at") or ()), len(done.get("labels_with_no_room") or ()), math.prod(r.get("board_mm") or ()),
            r.get("wires_mm") or r["tracks_mm"] + VIA_AS_MM * r["vias"], r["name"])


def _clean(r: dict) -> bool:
    return "error" not in r and not (r.get("unplaced") or r["open"] or r["errors"] or r.get("limits_missed"))


def _starved(pcb: str) -> list[str]:
    """Pads with too little room round them for the spokes of the new pour: one with a hole (a socket's shield tab at
    the board edge) is joined to it solidly, a surface-mount one, which has its own via, is left out of it. Returns
    the solid ones."""
    from ..app import save
    from ..checks.cli_tools import run_drc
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
    from ..app import save
    from ..pcb.routing import add_zone
    b = load(pcb)
    zones = [z for z in b.Zones() if not z.GetIsRuleArea()]
    if b.GetCopperLayerCount() != 2 or len(zones) != 1 or not zones[0].IsOnLayer(pcbnew.B_Cu):
        return {}
    before, was = _measure(pcb), Path(pcb).read_bytes()
    add_zone(pcb, zones[0].GetNetname(), layer="F.Cu", fill=False)
    b = load(pcb)
    next(z for z in b.Zones() if not z.GetIsRuleArea() and z.IsOnLayer(pcbnew.F_Cu)).SetZoneName(OWN_POUR)
    save(b, pcb)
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


def _vias_under_chips(pcb: str) -> dict:
    """Vias in the heat pads that have none, down to the copper on the other side: as many of the net class's own as fit a grid one
    drill and a half apart and stay off everything else. Kept only where KiCad's check finds nothing new."""
    from ..app import save
    b = load(pcb)
    todo = T.bare_heat_pads(b)
    if not todo:
        return {}
    was, before, put = Path(pcb).read_bytes(), _measure(pcb), {}
    b = load(pcb)
    pads = {f"{f.GetReference()}.{p.GetNumber()}": p for f in b.GetFootprints() for p in f.Pads()}
    for name in todo:
        p = pads[name]
        spots = T.via_spots(b, p) if any(z.GetNetCode() == p.GetNetCode() and not z.GetIsRuleArea() for z in b.Zones()) else []
        for x, y, size, drill in spots:             # only where a pour of its net takes the heat over
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(pcbnew.VECTOR2I(x, y))
            v.SetWidth(pcbnew.F_Cu, size)
            v.SetDrill(drill)
            v.SetNet(p.GetNet())
            b.Add(v)
        if spots:
            put[name] = len(spots)
    if put:
        save(b, pcb)
        after = _measure(pcb)
        if (after["open"], after["errors"]) <= (before["open"], before["errors"]):
            return {"vias_under_chips": put}
        Path(pcb).write_bytes(was)
        forget(pcb)
    return {}


ROUTES = ({}, {"via_cost": 2}, {"ripup_rounds": 6, "effort": 2}, {"bend_cost": 1.0}, {"via_cost": 12},
          {"via_cost": 2, "ripup_rounds": 6, "effort": 2})      # ways to route a placement that stays as it is


@mcp.tool()
def finish_board(board_path: str, size_mm: list[float] | None = None, place: bool | None = None, tries: int = 6,
                 seconds: int = 240, fab: str = "jlcpcb", order_files: bool = False, layers: int | None = None, sides: str = "top",
                 constraints: dict | None = None, rules: dict | None = None, keep: list[str] | None = None, keep_better: bool = True,
                 until: str = "finish") -> dict:
    """Lay a board out in one call: the step after design_from_netlist (or sync_pcb_from_schematic). Read placement_guide first if you want
    a say in it: `constraints` takes your big choices, and calling again with one of them changed never leaves the board worse.
    until="place" stops once the parts are placed, long before the routing would be done; place=false routes the parts as they stand. Sets what is still
    missing (the fab's limits, a net class fine enough for the closest pins, a board size, a ground pour), then places
    and routes the board in several ways side by side, pours ground on the top, tidies the labels, runs DRC
    and keeps the one with nothing open, no DRC error, room for every label, and the smallest board or least copper. What you have set or placed yourself stays;
    mounting holes nobody has placed go to its corners. size_mm keeps the top left corner of an outline that is there.
    size_mm: [width, height] of the board; left out, an outline already drawn stays, else one is picked from the parts.
    place: true places every part that isn't locked again; false none; left out, those nobody has placed yet: off the
    board, or where sync_pcb_from_schematic set them down.
    tries: how many ways at most (it stops at the first round with a clean one). seconds: start no more rounds after
    this long. fab: 'jlcpcb' | 'pcbway' | 'oshpark'. order_files=True: fab_package too, when the board is clean.
    layers: 4 (or 6, 8) for a board that two layers can't hold: ground and the busiest supply each get a layer inside,
    ground a second one from six on.
    sides: "both" places parts on the bottom too, for a small or crowded board, "small" only resistors, beads and ceramic capacitors; put
    connectors that belong there on the bottom first (set_footprint_side), as those stay on their side.
    constraints: the big choices, as auto_place takes them: {"regions": {"U1": "center", "U4": "right"}, "edge": {"J1": "left"},
    "room": {"U1": 3}, "apart": [{"refs": ["U3", "U5"], "min_mm": 15}], "hot": ["U2"], "at_pin": {"C2": "U2.5"},
    "rotation": {"U1": 180}, "side": {"U4": "bottom"}}.
    With them, or with rules (auto_place's; every limit loosened shows in the answer) or keep (parts that stay where they are), all
    other unlocked parts are placed anew, and their old tracks go. keep_better: a layout that comes out worse than a routed board that was
    there is not written; the answer says what went wrong with it all the same.
    Returns ok, what is left to fix (left), what of the print is clipped or covered (print_flaws), power copper too thin for the intent's loads (power_too_thin), and the board's
    figures; when it isn't done, `trouble`: which connections and limits failed, where, what stood in the way, how much room was
    missing, and what to change next. A checkpoint is taken before the board is written."""
    from ..design.checkpoints import checkpoint, keep_copy
    from ..pcb.arrange_choices import no_place
    from ..pcb.rules import FAB_PRESETS
    if fab not in FAB_PRESETS:
        raise ValueError(f"unknown fab {fab!r}; choose from {sorted(FAB_PRESETS)}")
    if size_mm is not None and (not isinstance(size_mm, (list, tuple)) or len(size_mm) != 2 or
                                not all(isinstance(v, (int, float)) and 5 <= v <= 500 for v in size_mm)):
        raise ValueError("size_mm wants [width, height], each 5 to 500")
    if not 1 <= tries <= 24 or not 10 <= seconds <= 3600:
        raise ValueError("tries wants 1 to 24, seconds 10 to 3600")
    if sides not in SIDES:
        raise ValueError(f"sides must be 'top', 'small' or 'both', got {sides!r}")
    if layers not in (None, 2, 4, 6, 8):
        raise ValueError("layers wants 2, 4, 6 or 8")
    if until not in ("place", "finish"):
        raise ValueError(f"until must be 'place' or 'finish', got {until!r}")
    if until == "place" and (place is False or order_files):
        raise ValueError("until='place' only places: leave place=false and order_files out")
    pcb = Path(board_path).resolve()
    if pcb.suffix != ".kicad_pcb" or not pcb.exists():
        raise FileNotFoundError(f"{board_path} is not an existing .kicad_pcb")
    check_not_open(pcb)
    steer = {k: v for k, v in {"constraints": constraints, "rules": rules, "keep": keep}.items() if v}
    if steer and place is False:
        raise ValueError(f"{', '.join(steer)} steer the placing, and place=false leaves every part where it is: leave place out")
    if not list(load(str(pcb)).GetFootprints()):
        raise ValueError("the board has no parts yet: design_from_netlist or sync_pcb_from_schematic puts them there")
    work = Path(tempfile.mkdtemp(prefix="boardman-finish-"))
    try:
        was = _as_it_is(pcb)
        base = str(E.copy_design(str(pcb), work / "base"))
        loose = _to_place(base) if place is None and not steer else set() if place is False else None
        if until == "place" and loose == set():
            raise ValueError("every part is placed already: place=true places them again, constraints say what to change")
        old = T.standing(base, _measure) if loose is None and keep_better and until == "finish" else None
        did = _set_up(base, size_mm, fab, loose, layers, sides)
        if steer:
            T.try_out(base, steer, sides)
        # every part that may move is still to place: the same as placing them all anew, plugs that are locked or not
        place = True if loose is None or loose and loose >= {f.GetReference() for f in load(base).GetFootprints() if not f.IsLocked()} else sorted(loose)
        rows = _rounds(base, work, did, place, tries, seconds, sides, steer or None, until)
        good = sorted((r for r in rows if "error" not in r), key=_rank)
        if not good:
            raise RuntimeError("no try finished: " + "; ".join(dict.fromkeys(r["error"] for r in rows)))
        best = good[0]
        if best.get("unplaced"):
            until = "place"         # nothing was routed, and why a part has no place is what to know now
        progress("ground on top, labels, checks" if until == "finish" else "checks")
        out = (best.get("done") or _finishing(best["pcb"], best.get("unplaced") or [])) if until == "finish" else _only_placed(best)
        now = {**T.judged(best, out), **({"not_routed": True} if until == "place" else {})}
        worse = T.why_worse(old, now) if old and "board_mm" not in did else None
        told = T.trouble(best["pcb"], now, steer) if place else {}
        if best.get("unplaced"):
            told = {"trouble": {"no_place": no_place(best["pcb"], best["unplaced"], constraints, rules, keep, sides), **told.get("trouble", {})}}
        look = T.look_at(best["pcb"]) if until == "place" else {}
        shown = {**({"before": old} if old else {}), "now": now, "written": not worse}
        check_not_open(pcb)             # it took a while: KiCad may have opened the board since
        if _as_it_is(pcb) != was:
            raise RuntimeError(f"{pcb.name} or its project or schematic was changed while finish_board was working: "
                               "nothing was written, run it again")
        cp = checkpoint(str(pcb), "before-finish")
        if not worse:
            _write(Path(best["pcb"]), pcb)
        else:           # kept all the same: who asked for it may want it
            shown["kept_as_checkpoint"] = keep_copy(str(pcb), "not-written", {pcb.with_suffix(x): Path(best["pcb"]).with_suffix(x) for x in (".kicad_pcb", ".kicad_pro")})["id"]
    finally:
        forget()
        shutil.rmtree(work, ignore_errors=True)
    x0, y0, x1, y1 = _board_box(load(str(pcb)))
    said = T.next_step(now, told, steer, sides, worse)
    thin = [t for t in out.get("power_too_thin") or () if PIN_WIDE not in t]
    if thin:
        said["verdict"] += f"; {len(thin)} supply tracks or vias too thin for their current"
        said["next"] = [*said.get("next", ()), "power_too_thin names them: edit(tracks=...) widens a track, a second via beside one shares its current"]
    res = {"ok": not out["left"] and not now["limits_missed"] and not worse and not thin, **said, **({"compared": shown} if old else {}), **out, **told, **look,
           **({"loosened": best["loosened"]} if best.get("loosened") else {}), "board_mm": [round(x1 - x0, 1), round(y1 - y0, 1)],
           "set": {k: v for k, v in did.items() if k not in ("board_mm", "picked")}, "kept": best["name"],
           "placed": "every part" if place is True else
                     place or "nothing: the parts stay where they stood (place=true places them again)",
           "tries": [{**{k: len(r["done"][k]) for k in ("power_too_thin", "look_at", "labels_with_no_room") if (r.get("done") or {}).get(k)}, **{k: r[k] for k in ("name", "board_mm", "open", "errors", "limits_missed", "wires_mm", "tracks_mm", "vias", "unplaced", "seconds", "stopped", "error")
                      if r.get(k) not in (None, [])}} for r in rows],
           "checkpoint": cp["id"]}
    if order_files and res["ok"]:
        from ..output.fab import fab_package
        res["order"] = fab_package(str(pcb), fab="jlcpcb" if fab == "jlcpcb" else "generic")
    return res


def _as_it_is(pcb: Path) -> dict:
    """The project's board, settings and sheets as they are on disk."""
    return {f.name: f.read_bytes() for f in pcb.parent.iterdir()
            if f.suffix in (".kicad_pcb", ".kicad_pro", ".kicad_sch", ".kicad_dru") and f.is_file()}


def _write(src: Path, dst: Path) -> None:
    """The board and the project settings it was made with, both or neither."""
    old = {}
    try:
        for ext in (".kicad_pcb", ".kicad_pro"):
            to = dst.with_suffix(ext)
            if src.with_suffix(ext).exists():
                before = to.read_bytes() if to.exists() else None
                new = to.with_name(to.name + ".new")
                try:
                    shutil.copy2(src.with_suffix(ext), new)
                    new.replace(to)
                finally:
                    new.unlink(missing_ok=True)
                old[to] = before
    except BaseException:
        for to, before in old.items():
            to.unlink() if before is None else to.write_bytes(before)
        raise


def _mend(best: dict, steer: dict, room: dict) -> dict:
    """The steering for a layout made from the best one so far, with room where its open connections lacked it. What was asked for before
    and didn't do gets half as much again on top (room: {ref: mm} so far, kept up to date here)."""
    for ref, mm_ in (best.get("room") or {}).items():
        room[ref] = round(max(room[ref] + mm_ / 2, mm_), 2) if ref in room else mm_
    cons = steer.get("constraints") or {}
    return {**steer, "constraints": {**cons, "room": {**room, **(cons.get("room") or {})}}}


def _rounds(base: str, work: Path, did: dict, place: bool | list[str], tries: int, seconds: float,
            sides: str = "top", steer: dict | None = None, until: str = "finish") -> list[dict]:
    """The tries, a round of as many as run at once at a time, until one is clean with its power copper as wide as it can be, the
    tries run out or the time does.
    A board whose size was picked here is tried in several sizes, and grows after a round with nothing clean. On one whose size stands,
    the first try of a later round mends the best layout so far where it got stuck; the others are new ones.
    steer: auto_place's constraints, rules and keep, for every try."""
    at_once = min(tries, max(1, (os.cpu_count() or 2) - 1))
    t0, rows, grown, room = time.time(), [], 1.0, {}
    sizing = did.get("picked") and place
    while len(rows) < tries and (not rows or time.time() - t0 < seconds):
        specs, stuck = [], min((r for r in rows if r.get("room") and not r.get("unplaced") and "error" not in r), key=_rank, default=None)
        progress(f"{'placing' if until == 'place' else 'placing and routing' if place else 'routing'} in {min(at_once, tries - len(rows))} ways at once"
                 + (f"; best of {len(rows)} so far: {min(r['open'] for r in rows if 'error' not in r)} open" if any("error" not in r for r in rows) else ""))
        for i in range(len(rows), min(tries, len(rows) + at_once)):
            name = f"{'placement' if place else 'routing'}-{i + 1}"
            mend = i == len(rows) and place is True and not sizing and stuck
            specs.append({"worker": "kicad_mcp.explore.finish:layout_worker", "name": name, "seed": i, "place": place, "sides": sides,
                          "route": {} if place else ROUTES[i % len(ROUTES)], "route_s": 90, "until": until,
                          "pcb": str(E.copy_design(stuck["pcb"] if mend else base, work / name)), "timeout": 1800})
            if steer or mend:
                specs[-1] |= {"steer": _mend(stuck, steer or {}, room) if mend else steer, "mend": bool(mend)}
            if sizing:
                specs[-1]["board_mm"] = list(_size_for(load(base), grown * SIZES[i % len(SIZES)], sides))
                _resize(specs[-1]["pcb"], *specs[-1]["board_mm"])
        got = E.run_all(specs, at_once, work / "runs")
        rows += [{**_cut_short(r, s["pcb"]), **{k: s[k] for k in ("pcb", "board_mm") if k in s}} for s, r in zip(specs, got)]
        clean = [r for r in rows if _clean(r)]
        if any(all(PIN_WIDE in t for t in (r.get("done") or {}).get("power_too_thin") or ()) for r in clean):
            break
        if not clean:
            grown *= GROW
    return rows


def _only_placed(best: dict) -> dict:
    """What _finishing says, of a layout that isn't routed yet."""
    off = [f"{r} found no place on the board" for r in best.get("unplaced") or ()]
    return {"left": off, "open": 0, "errors": best["errors"], "wires_mm": best.get("wires_mm"), "tracks_mm": 0.0, "vias": 0,
            "routed": "no: finish_board(place=false) routes the parts as they stand now"}


def _finishing(pcb: str, unplaced: list[str]) -> dict:
    """The top pour, a second go at what is open or wrong, the labels, and the board's figures with what is left."""
    from ..pcb.board_repair import _trim_stubs, repair_routing
    from ..checks.cli_tools import SILK_KINDS, run_drc
    from ..pcb.layout import tidy_silkscreen
    forget(pcb)
    m = _measure(pcb)
    if m["open"] or m["errors"]:
        repair_routing(pcb)
    _trim_stubs(pcb)
    both = {**_top_pour(pcb), **_vias_under_chips(pcb)}
    silk = tidy_silkscreen(pcb)
    m = _measure(pcb)
    d = run_drc(pcb, max_items=None)
    say = lambda v: f"{v['description']}: " + "; ".join(v["items"])  # noqa: E731
    left = [say(v) for v in d["unconnected_details"]] + [say(v) for v in d["details"] if v["severity"] == "error"]
    print_flaws = [say(v) for v in d["details"] if v["severity"] != "error" and v["type"] in SILK_KINDS]      # the board works all the same
    b = load(pcb)
    off = {**{r: "has a hole that runs over the board edge" for r in _across_edge(b)},
           **{r: "lies off the board" for r in _off_board(b)}, **{r: "found no place on the board" for r in unplaced}}
    left = [f"{r} {why}" for r, why in sorted(off.items())] + left
    out = {"left": left, **m, **both, **({"print_flaws": print_flaws} if print_flaws else {})}
    out |= T.look_at(pcb)
    if silk["hidden"]:
        out["labels_with_no_room"] = silk["hidden"]
    thin, unsaid = _power(pcb)
    if thin:
        out["power_too_thin"] = thin
    if unsaid:
        out["power_not_judged"] = f"{', '.join(unsaid)}: the intent gives no current for them, so their width was judged by nothing (intent.json loads: {{net: amps}})"
    return out
