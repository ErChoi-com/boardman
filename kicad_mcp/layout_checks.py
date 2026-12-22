"""Board checks the layout search scores candidates with, also usable on their own (and as test stages):

- check_impedance: each routed track of a net with an impedance target, worked out from its width, its
  layer's stackup, the plane copper that lies under and over it, and (for a differential pair) its gap to the
  other half, against the target. Where no plane runs along it, the result is "not checked".
- check_part_heat: each part's dissipation and junction temperature, from the stress power tree, and which
  parts run hot enough to keep apart.

Copper current and voltage drop are check_copper (copper_check.py); the search uses it as it is.
"""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path

from .app import load, mcp
from .calculators import differential, impedance, layer_geometry
from .verdict import verdict

PLANE_STEP_MM = 0.5         # how finely the copper under a track is looked at
PLANE_HOLE_MM = 0.5         # the opening a plane has around a hole's pad, no gap in the plane
PLANE_GAP_MM = 0.5          # length without a plane, away from holes, that is still let pass
HEAT_CHECKS = ("linear_heat", "link_heat")


def _targets(board_path: str, targets, tolerance_pct):
    if targets is None or tolerance_pct is None:
        from . import explore_core as E
        from . import explore_pcb  # noqa: F401  (registers the pcb params)
        P = E.load(board_path, "pcb")["params"]
        targets = P["impedance"] if targets is None else targets
        tolerance_pct = P["impedance_tolerance_pct"] if tolerance_pct is None else tolerance_pct
    if not isinstance(targets, dict) or not all(isinstance(k, str) and isinstance(v, (int, float))
                                                and not isinstance(v, bool) and v > 0 for k, v in targets.items()):
        raise ValueError(f"targets must be {{net pattern: ohms > 0}}, got {targets!r}")
    if isinstance(tolerance_pct, bool) or not isinstance(tolerance_pct, (int, float)) or not 0 < tolerance_pct < 100:
        raise ValueError(f"tolerance_pct must be a number between 0 and 100, got {tolerance_pct!r}")
    return targets, float(tolerance_pct)


def _gap(s, w, others):
    """Edge gap from segment s (width w) to the nearest roughly parallel segment beside it in others
    [(seg, width)], or None when nothing runs alongside."""
    ax, ay = s[2] - s[0], s[3] - s[1]
    la = math.hypot(ax, ay)
    if la == 0:
        return None
    mx, my = (s[0] + s[2]) / 2, (s[1] + s[3]) / 2
    best = None
    for o, wo in others:
        bx, by = o[2] - o[0], o[3] - o[1]
        lb = math.hypot(bx, by)
        if lb == 0 or abs(ax * by - ay * bx) / (la * lb) > math.sin(math.radians(10)):
            continue
        t = ((mx - o[0]) * bx + (my - o[1]) * by) / lb ** 2
        if not 0 <= t <= 1:
            continue
        d = abs((mx - o[0]) * by - (my - o[1]) * bx) / lb - (w + wo) / 2
        best = d if best is None else min(best, d)
    return best


class _Planes:
    """The filled zones of a board, asked which copper layers lie over and under a point of a track."""

    def __init__(self, b):
        import pcbnew
        self.pt = lambda x, y: pcbnew.VECTOR2I(round(x * 1e6), round(y * 1e6))
        self.stack = list(b.GetEnabledLayers().CuStack())
        self.name = {lay: pcbnew.BOARD.GetStandardLayerName(lay) for lay in self.stack}
        self.fills, self.empty = defaultdict(list), False
        for z in b.Zones():
            if z.GetIsRuleArea():
                continue
            for lay in z.GetLayerSet().CuStack():
                poly = z.GetFilledPolysList(lay)
                if poly.OutlineCount():
                    self.fills[lay].append((z.GetNetname(), poly, poly.BBox()))
                else:
                    self.empty = True
        self.holes = [(t.GetPosition(), t.GetWidth(self.stack[0]) / 2) for t in b.GetTracks()
                      if t.Type() == pcbnew.PCB_VIA_T]
        self.holes += [(p.GetPosition(), p.GetBoundingRadius()) for p in b.GetPads() if p.GetDrillSize().x > 0]

    def _at(self, net, layers, p):
        for lay in layers:                 # nearest first; the track's own pour is not its return path
            if any(n != net and box.Contains(p) and poly.Contains(p) for n, poly, box in self.fills.get(lay, ())):
                return self.name[lay]
        return None

    def along(self, net, lay, s) -> dict:
        """{(plane above, plane below): mm of segment s that has them}; None: no plane on a side that needs one,
        away from the openings around holes."""
        length = math.hypot(s[2] - s[0], s[3] - s[1])
        n, out, open_mm = max(1, math.ceil(length / PLANE_STEP_MM)), defaultdict(float), 0.0
        if lay not in self.stack:
            return {None: length}
        i = self.stack.index(lay)
        up, down = self.stack[:i][::-1], self.stack[i + 1:]
        for k in range(n):
            f = (k + 0.5) / n
            p = self.pt(s[0] + f * (s[2] - s[0]), s[1] + f * (s[3] - s[1]))
            pair = (self._at(net, up, p), self._at(net, down, p))
            if (up and not pair[0]) or (down and not pair[1]):
                if any(math.hypot(p.x - c.x, p.y - c.y) <= r + PLANE_HOLE_MM * 1e6 for c, r in self.holes):
                    open_mm += length / n
                else:
                    out[None] += length / n
            else:
                out[pair] += length / n
        if open_mm:                        # an opening belongs with the rest of the segment
            most = max(out, key=out.get) if out else None
            out[most] += open_mm
        return dict(out)


def impedance_findings(board_path: str, segs: list, targets: dict, tolerance_pct: float) -> dict:
    """segs: [(net, layer id, (x1, y1, x2, y2), width mm)] as explore_pcb.Board.segs gives them."""
    import pcbnew
    from . import explore_core as E
    from ._copper.pcb.v2.oracle import dp_complement
    nets = {n for n, *_ in segs}
    by = defaultdict(list)
    for n, lay, s, w in segs:
        by[(n, lay)].append((s, w))
    planes = _Planes(load(board_path))
    geo, groups, bare, not_checked = {}, defaultdict(float), defaultdict(float), []

    def work(net, lay, s, w, target, over_under, length):
        name = pcbnew.BOARD.GetStandardLayerName(lay)
        if (name, over_under) not in geo:
            geo[(name, over_under)] = layer_geometry(board_path, name, over_under)
        g = geo[(name, over_under)]
        near = g.get("to_plane_mm")
        other = dp_complement(net)
        pair = other in nets if other else False
        gap = _gap(s, w, by.get((other, lay), [])) if pair else None
        if gap is not None and gap > 5 * g["height_mm"]:
            gap = None                     # too far apart to couple
        geom = (w, g["height_mm"], g["er"], g["thickness_mm"])
        if pair and gap is not None:       # to the micron: the same shape is worked out once
            z = differential(g["kind"], round(w, 6), g["height_mm"], round(max(gap, 0.01), 3), g["er"],
                             g["thickness_mm"], to_plane_mm=near)["zdiff_ohm"]
        else:
            z = impedance(g["kind"], *geom, to_plane_mm=near) * (2 if pair else 1)
        key = (net, name, round(w, 3), None if gap is None else round(round(gap / 0.05) * 0.05, 2),
               "diff" if pair else "single", target, round(z), over_under is not None)
        groups[key] += length

    for net, lay, s, w in segs:
        pats = [p for p in targets if E.matches(net, [p])]
        if not pats:
            continue
        # the most specific pattern wins: an exact name, then the one with the most literal characters
        target = float(targets[min(pats, key=lambda p: (any(c in p for c in "*?["), -len(p.strip("*?")), p))])
        name = pcbnew.BOARD.GetStandardLayerName(lay)
        try:
            for over_under, length in sorted(planes.along(net, lay, s).items(), key=str):
                work(net, lay, s, w, target, over_under, length)
                if over_under is None:
                    bare[(net, name)] += length
        except ValueError as e:
            not_checked.append({"net": net, "layer": name, "why": str(e)})
    bare = {k: mm for k, mm in bare.items() if mm > PLANE_GAP_MM}
    for (net, name), mm in sorted(bare.items()):
        not_checked.append({"net": net, "layer": name, "length_mm": round(mm, 2),
                            "why": f"no plane along {mm:.3g} mm of {net} on {name}, so it has no such impedance there"
                                   + (" (zones are not filled: fill them first)" if planes.empty else "")})
    findings, off = [], 0.0
    for (net, name, w, gap, kind, target, z, plane), L in sorted(groups.items(), key=lambda kv: [str(x) for x in kv[0]]):
        near_target = abs(z - target) <= target * tolerance_pct / 100
        ok = near_target if plane or (net, name) not in bare else None
        off += L if ok is False else 0
        findings.append({"net": net, "layer": name, "kind": kind, "width_mm": w, "gap_mm": gap,
                         "length_mm": round(L, 2), "z_ohm": z, "target_ohm": target, "ok": ok,
                         **({} if ok is not None else {"if_plane_ok": near_target})})
    why = None
    if not_checked:
        why = "; ".join(sorted({n["why"] for n in not_checked})[:5])
    elif not findings:
        why = "no track on a net with an impedance target"
    assumed = sorted({x for g in geo.values() for x in g.get("assumed", ())}
                     | {f"er {g['er_note']}" for g in geo.values() if "er_note" in g})
    return {**verdict(any(f["ok"] is False for f in findings), why), "off_target_mm": round(off, 2),
            "findings": findings, "not_checked": not_checked, **({"assumed": assumed} if assumed else {})}


@mcp.tool()
def check_impedance(board_path: str, targets: dict | None = None, tolerance_pct: float | None = None) -> dict:
    """Routed tracks against impedance targets. targets {net pattern: ohms}: a net whose other half of a
    differential pair (USB_D+ / USB_D-, X_P / X_N, ...) is on the board is held to the differential impedance,
    from its gap to that half where they run side by side (uncoupled where they don't); other nets to their
    single-ended impedance. Each track's width with its layer's stackup (microstrip outside, stripline inside)
    and the filled zones that lie over and under it. Where no plane runs along a track it is not checked: its
    finding has ok None and the figure it would have over the next copper layer. Copper beside it is ignored.
    Default targets and tolerance_pct: the layout constraints' params.impedance (none by default) and
    params.impedance_tolerance_pct (10). Returns {status, passed (None: not checked, with why), off_target_mm, findings [{net, layer, kind, width_mm,
    gap_mm, length_mm, z_ohm, target_ohm, ok}], not_checked, assumed (figures the stackup leaves out, and
    how a dielectric of several layers was combined)}."""
    p = Path(board_path)
    if p.suffix != ".kicad_pcb" or not p.exists():
        raise FileNotFoundError(f"{board_path} is not an existing .kicad_pcb")
    targets, tol = _targets(board_path, targets, tolerance_pct)
    if not targets:
        return {**verdict([], "no impedance target given"), "off_target_mm": 0.0, "findings": [], "not_checked": []}
    from .explore_pcb import Board
    return impedance_findings(board_path, Board(board_path).segs, targets, tol)


@mcp.tool()
def check_part_heat(path: str, intent: dict | str | None = None, hot_w: float = 0.25) -> dict:
    """Each part's dissipation and junction temperature (ambient + P · θja against tj_max less the margin),
    from the power tree with the intent's loads: linear regulators, series FETs and diodes (check_stress's
    heat checks). θja is the part's datasheet figure: it ignores the board's copper area and heat from
    neighbouring parts, so treat tj_c as a first estimate. path: project folder, .kicad_pro, .kicad_sch or .kicad_pcb. Parts dissipating at least
    hot_w watts are listed in hot (the layout search keeps them apart). Returns {passed, parts [{part, check,
    power_w, tj_c, limit_c, ok}], hot, needs}."""
    from .design_check import _project
    from .stress import check_stress
    if isinstance(hot_w, bool) or not isinstance(hot_w, (int, float)) or hot_w < 0:
        raise ValueError(f"hot_w must be a number of watts >= 0, got {hot_w!r}")
    p = Path(path)
    if p.suffix == ".kicad_pcb":
        p = p.with_suffix(".kicad_pro")
    sch, _ = _project(p)
    st = check_stress(str(sch), intent)
    parts = [{"part": f["part"], "check": f["check"], "power_w": f.get("power_w"), "tj_c": f["value"],
              "limit_c": f["limit"], "ok": f["ok"]} for f in st["findings"] if f["check"] in HEAT_CHECKS]
    needs = [n for n in st["needs"] if n["check"] in HEAT_CHECKS]
    hot = sorted({q["part"] for q in parts if (q["power_w"] or 0) >= hot_w})
    return {"passed": all(q["ok"] for q in parts) and not any(n.get("power_path") for n in needs),
            "parts": parts, "hot": hot, "needs": needs}
