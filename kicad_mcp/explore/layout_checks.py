"""Board checks the layout search scores candidates with, also usable on their own (and as test stages):

- check_impedance: each routed track of a net with an impedance target, worked out from its width, its
  layer's stackup, the plane copper that lies under and over it, the pours beside it, and (for a differential
  pair) its gap to the other half, against the target. Where no plane runs along it, the result is "not checked".
- check_part_heat: each part's dissipation and junction temperature, from the stress power tree, and which
  parts run hot enough to keep apart.

Copper current and voltage drop are check_copper (copper_check.py); the search uses it as it is.
"""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path

import numpy as np

from ..calc import line_field
from ..app import load, mcp
from ..calc.calculators import differential, impedance, layer_geometry
from ..checks.verdict import verdict

PLANE_STEP_MM = 0.5         # how finely the copper under a track is looked at
PLANE_HOLE_MM = 0.5         # the opening a plane has around a hole's pad, no gap in the plane
PLANE_GAP_MM = 0.5          # length without a plane, away from holes, that is still let pass
BESIDE_H = 3                # copper beside a track further off than this many plane distances changes nothing (< 1 %)
BESIDE_STEP = 1.04          # gaps are told apart by this factor: under 0.5 % in the impedance
BESIDE_MIN_MM = 1.0         # a shorter stretch with another gap beside it counts with the rest of its segment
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


def _side(s, o) -> int:
    """Which side of segment s the middle of o lies on: 1 to the left of its direction (x right, y up), else -1."""
    mx, my = (o[0] + o[2]) / 2 - s[0], (o[1] + o[3]) / 2 - s[1]
    return 1 if (s[2] - s[0]) * my - (s[3] - s[1]) * mx > 0 else -1


def _alongside(s, w, o, wo):
    """Edge gap between segments s and o where they run side by side, within 10 degrees, for BESIDE_MIN_MM or more
    (or for all of a shorter s); None when they don't."""
    ls, lo = math.hypot(s[2] - s[0], s[3] - s[1]), math.hypot(o[2] - o[0], o[3] - o[1])
    if not ls or not lo:
        return None
    d = ((s[2] - s[0]) / ls, (s[3] - s[1]) / ls)
    if abs(d[0] * (o[3] - o[1]) - d[1] * (o[2] - o[0])) / lo > math.sin(math.radians(10)):
        return None
    v = [(o[i] - s[0]) * d[0] + (o[i + 1] - s[1]) * d[1] for i in (0, 2)]
    u = [(o[i + 1] - s[1]) * d[0] - (o[i] - s[0]) * d[1] for i in (0, 2)]
    a, b = max(0.0, min(v)), min(ls, max(v))
    if b - a < min(BESIDE_MIN_MM, 0.9 * ls):
        return None
    at = lambda x: abs(u[0] + (x - v[0]) / (v[1] - v[0]) * (u[1] - u[0]))  # noqa: E731
    return min(at(a), at(b)) - (w + wo) / 2


class _Planes:
    """The filled zones of a board, asked which copper lies over, under and beside a point of a track."""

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
        self.edges, self.copper = {}, defaultdict(list)      # copper: a net's pads, vias and tracks
        for t in [*b.GetPads(), *b.GetTracks()]:
            self.copper[t.GetNetname()].append(t)
        self.holes = [(t.GetPosition(), t.GetWidth(self.stack[0]) / 2) for t in b.GetTracks()
                      if t.Type() == pcbnew.PCB_VIA_T]
        self.holes += [(p.GetPosition(), p.GetBoundingRadius()) for p in b.GetPads() if p.GetDrillSize().x > 0]

    def _at(self, net, layers, p):
        for lay in layers:                 # nearest first; the track's own pour is not its return path
            if any(n != net and box.Contains(p) and poly.Contains(p) for n, poly, box in self.fills.get(lay, ())):
                return self.name[lay]
        return None

    def _outline(self, lay) -> list:
        """[(net, tied to it, edges [(x1, y1, x2, y2)] in mm)] of a layer's fills; a pour with no net, or a piece of one
        that touches nothing, is not tied."""
        if lay not in self.edges:
            self.edges[lay] = []
            for net, poly, _ in self.fills.get(lay, ()):
                rows: dict = {True: [], False: []}
                for i in range(poly.OutlineCount()):
                    unit = poly.UnitSet(i)
                    box = unit.BBox()
                    tied = bool(net) and any(t.IsOnLayer(lay) and box.Intersects(t.GetBoundingBox())
                                             and unit.Collide(t.GetEffectiveShape(lay), 1000) for t in self.copper[net])
                    for line in (poly.Outline(i), *(poly.Hole(i, k) for k in range(poly.HoleCount(i)))):
                        p = np.array([(line.CPoint(k).x, line.CPoint(k).y) for k in range(line.PointCount())]) / 1e6
                        rows[tied].append(np.hstack([p, np.roll(p, -1, axis=0)]))
                self.edges[lay] += [(net, tied, np.vstack(r)) for tied, r in rows.items() if r]
        return self.edges[lay]

    def beside(self, net, lay, s, w, reach, pair=None) -> list:
        """[(mm of segment s, (far a, far b), (near a, near b))]: how far off the pours on its two sides are, in mm, None
        for none within reach. far and near differ where the gap changes from place to place in stretches under
        BESIDE_MIN_MM, or where a pour is tied to nothing (far: without it). With pair (the side the other half is on,
        the gap to it, its width) b is the gap on the far side of that half, not on this side of s.
        ValueError where the track runs in a pour of its own net (it is no track of width w there), or a pour between
        the two halves."""
        length = math.hypot(s[2] - s[0], s[3] - s[1])
        pours = self._outline(lay)
        if not length or not pours:
            return [(length, (None, None), (None, None))]
        d = ((s[2] - s[0]) / length, (s[3] - s[1]) / length)
        n, out, inside, between = max(1, math.ceil(length / PLANE_STEP_MM)), defaultdict(float), 0.0, 0.0
        near = []
        for name, tied, e in pours:       # across the track (u) and along it (v), from its start
            u = -(e[:, ::2] - s[0]) * d[1] + (e[:, 1::2] - s[1]) * d[0]
            v = (e[:, ::2] - s[0]) * d[0] + (e[:, 1::2] - s[1]) * d[1]
            keep = (v.max(1) >= 0) & (v.min(1) <= length) & (v[:, 0] != v[:, 1])
            near.append((name, tied, u[keep], v[keep]))
        a_side = -pair[0] if pair else -1
        beyond = pair[1] + pair[2] if pair else 0.0      # from s's edge to the other half's far edge
        for k in range(n):
            at, best = (k + 0.5) * length / n, {(side, t): None for side in (-1, 1) for t in (True, False)}
            for name, tied, u, v in near:
                hit = (v.min(1) <= at) & (v.max(1) > at)
                if not hit.any():
                    continue
                uh, vh = u[hit], v[hit]
                x = np.sort(uh[:, 0] + (at - vh[:, 0]) / (vh[:, 1] - vh[:, 0]) * (uh[:, 1] - uh[:, 0]))
                if name == net:            # inside, just past the track's edge, when an odd number of edges lie beyond
                    inside += any(np.count_nonzero(x * side > w / 2 + 0.01) % 2 for side in (-1, 1)) * length / n
                    continue
                for side in (-1, 1):
                    far = x[x * side > 0] * side
                    if len(far) and far.min() - w / 2 <= reach + (beyond if side != a_side else 0):
                        gap = max(float(far.min()) - w / 2, 0.01)
                        for t in (True, False) if tied else (False,):       # False: every pour counts
                            best[side, t] = gap if best[side, t] is None else min(best[side, t], gap)
            key = []
            for t in (True, False):
                a, b = best[a_side, t], best[-a_side, t]
                if pair and b is not None and b < pair[1]:
                    between += (not t) * length / n
                    b = a                  # what is past the other half can't be seen from here
                elif pair and b is not None:
                    b = max(b - beyond, 0.01)
                key.append(tuple(None if g is None else round(BESIDE_STEP ** round(math.log(g, BESIDE_STEP)), 4) for g in (a, b)))
            out[tuple(key)] += length / n
        if inside > max(BESIDE_MIN_MM, w):
            raise ValueError(f"{inside:.3g} mm of it runs in a pour of its own net, so its width is not the track's there")
        if between > min(BESIDE_MIN_MM, 0.9 * length):
            raise ValueError(f"a pour runs between the two halves of the pair for {between:.3g} mm: not worked out")
        stretches = [(mm, far, near_) for (far, near_), mm in out.items()]
        most = max(stretches, key=lambda q: q[0])
        short = [q for q in stretches if q is not most and q[0] < BESIDE_MIN_MM]
        rest = [q for q in stretches if q is most or q[0] >= BESIDE_MIN_MM]
        if short:                          # judged as one, from its widest gap to its narrowest
            def end(i, pick):
                return tuple((None if pick is max and None in g else pick((x for x in g if x is not None), default=None))
                             for g in zip(*(q[i] for q in short)))
            rest.append((sum(q[0] for q in short), end(1, max), end(2, min)))
        return rest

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
    from .._copper.pcb.guided.model import dp_complement
    nets = {n for n, *_ in segs}
    by = defaultdict(list)
    for n, lay, s, w in segs:
        by[(n, lay)].append((s, w))
    planes = _Planes(load(board_path))
    geo, groups, bare, not_checked = {}, defaultdict(float), defaultdict(float), []
    on_layer = defaultdict(list)
    for n, lay, s, w in segs:
        on_layer[lay].append((n, s, w))

    def neighbours(net, other, lay, s, w, reach) -> dict:
        """{side: (gap, width, net)} of the nearest track of another net along s on each side."""
        out = {}
        for n, o, wo in on_layer[lay]:
            if n not in (net, other) and max(o[0], o[2]) >= min(s[0], s[2]) - reach - w - wo and \
                    min(o[0], o[2]) <= max(s[0], s[2]) + reach + w + wo and \
                    max(o[1], o[3]) >= min(s[1], s[3]) - reach - w - wo and \
                    min(o[1], o[3]) <= max(s[1], s[3]) + reach + w + wo:
                g, side = _alongside(s, w, o, wo), _side(s, o)
                if g is not None and g <= reach and (side not in out or g < out[side][0]):
                    out[side] = (max(g, 0.01), wo, n)
        return out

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
        t = g["thickness_mm"]
        strip = g["kind"] == "stripline"
        below = near if near is not None else (g["height_mm"] - t) / 2 if strip else g["height_mm"]
        shape = (round(w, 6), below, g["er"], t, g["height_mm"] - t - below if strip else None,
                 None if gap is None else round(max(gap, 0.01), 3))
        reach = BESIDE_H * below
        inner = None                       # the side the pair's other half is on
        if gap is not None:
            inner = _side(s, min(by[(other, lay)], key=lambda o: q if (q := _gap(s, w, [o])) is not None else math.inf)[0])
        if pair and gap is not None:       # to the micron: the same shape is worked out once
            z = differential(g["kind"], round(w, 6), g["height_mm"], round(max(gap, 0.01), 3), g["er"],
                             g["thickness_mm"], to_plane_mm=near)["zdiff_ohm"]
        else:
            z = impedance(g["kind"], *geom, to_plane_mm=near) * (2 if pair else 1)
        tracks = neighbours(net, other, lay, s, w, reach)
        if inner in tracks and tracks.pop(inner)[0] < gap:
            raise ValueError(f"a track runs between {net} and {other} on {name}: not worked out")

        def factor(a, b) -> float:
            """What grounded copper (gap, width) on the two sides makes of the impedance without it; of a pair, on both
            halves' outer sides."""
            sides = tuple((k, *g) for k, g in ((-1, a), (1, b)) if g and not (gap is not None and k == -1))
            return line_field.impedance(*shape, beside=sides) / line_field.impedance(*shape) if sides else 1.0

        def told(mm):
            return mm and (mm, round(3 * (below + mm), 4))

        def side_of(z_) -> int:
            return (z_ > target * (1 + tolerance_pct / 100)) - (z_ < target * (1 - tolerance_pct / 100))
        if gap is not None:
            wp = min(by[(other, lay)], key=lambda o: q if (q := _gap(s, w, [o])) is not None else math.inf)[1]
        stretches = planes.beside(net, lay, s, w, reach, None if gap is None else (inner, gap, wp))
        whole = sum(mm for mm, *_ in stretches)
        for mm, far, near_ in stretches:
            why, ends = [], {}
            for q in (far, near_):
                a, b = map(told, q)
                if gap is None:
                    ends[q] = z * factor(a, b)
                else:                      # with different gaps the pair lies between the two like pairs
                    ends[q + (0,)], ends[q + (1,)] = z * factor(None, a), z * factor(None, b)
            if gap is not None and far[0] != far[1]:
                why.append("the pour is not as far from one half of the pair as from the other")
            if far != near_:
                why.append("the gap to the pour changes along it, or the pour is tied to nothing")
            z1, first = round(next(iter(ends.values()))), {k: v for k, v in ends.items()}
            for k, (off, wide, name_) in tracks.items():     # held still it counts as ground, switching along it does not
                a, b = map(told, near_)
                here = a if k == -1 or gap is not None else b
                if here is None or off < here[0]:
                    t = (round(off, 3), wide)
                    first[name_] = z * (factor(None, t) if gap is not None else factor(t, b) if k == -1 else factor(a, t))
                    why.append(f"{name_} runs {off:.3g} mm beside it")
            sides = {side_of(round(v)) for v in first.values()}
            doubt = None if len(sides) == 1 else \
                f"{'; '.join(why)}: {round(min(first.values()))} to {round(max(first.values()))} ohm"
            key = (net, name, round(w, 3), None if gap is None else round(round(gap / 0.05) * 0.05, 2),
                   "diff" if pair else "single", target, z1, over_under is not None,
                   min((round(g, 2) for g in near_ if g is not None), default=None), doubt)
            groups[key] += length * mm / whole if whole else length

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
    for p in sorted(targets):
        if not any(E.matches(n, [p]) for n in nets):
            not_checked.append({"net": p, "why": f"no track on a net named {p}"})
    findings, off = [], 0.0
    for (net, name, w, gap, kind, target, z, plane, pour, doubt), L in sorted(groups.items(), key=lambda kv: [str(x) for x in kv[0]]):
        near_target = abs(z - target) <= target * tolerance_pct / 100
        ok = near_target if plane or (net, name) not in bare else None
        if doubt and ok is not None:
            ok = None
            not_checked.append({"net": net, "layer": name, "length_mm": round(L, 2), "why": f"{net} on {name}: {doubt}, and "
                                "only a part of that is in tolerance"})
        off += L if ok is False else 0
        findings.append({"net": net, "layer": name, "kind": kind, "width_mm": w, "gap_mm": gap,
                         **({"pour_gap_mm": pour} if pour is not None else {}), "length_mm": round(L, 2), "z_ohm": z, "target_ohm": target, "ok": ok,
                         **({} if ok is not None else {"if_plane_ok": near_target})})
    why = None
    if not_checked:
        why = "; ".join(sorted({n["why"] for n in not_checked})[:5])
    elif not findings:
        why = "no track on a net with an impedance target"
    assumed = sorted({x for g in geo.values() for x in g.get("assumed", ())}
                     | {f"er {g['er_note']}" for g in geo.values() if "er_note" in g})
    return {**verdict(any(f["ok"] is False for f in findings), why, partly=any(f["ok"] for f in findings)), "off_target_mm": round(off, 2),
            "findings": findings, "not_checked": not_checked, **({"assumed": assumed} if assumed else {})}


@mcp.tool()
def check_impedance(board_path: str, targets: dict | None = None, tolerance_pct: float | None = None) -> dict:
    """Routed tracks against impedance targets. targets {net pattern: ohms}: a net whose other half of a
    differential pair (USB_D+ / USB_D-, X_P / X_N, ...) is on the board is held to the differential impedance,
    from its gap to that half where they run side by side (uncoupled where they don't); other nets to their
    single-ended impedance. Each track's width with its layer's stackup (microstrip outside, stripline inside)
    and the filled zones that lie over and under it. Where no plane runs along a track it is not checked: its
    finding has ok None and the figure it would have over the next copper layer. A pour beside it on its own layer
    counts as ground (pour_gap_mm, up to 3 plane distances away). Not checked, with the reason: a pour between the halves
    of a pair; and, when they decide whether it is in tolerance, a pour nearer one half of a pair than the other, a
    gap that changes along the track, a pour tied to nothing, a track of another net beside it. Pads and copper
    drawings beside it are ignored.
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
    from ..checks.design_check import _project
    from ..checks.stress import check_stress
    from ..checks.verdict import verdict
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
    open_ = any(n.get("power_path") for n in needs)
    nothing = None if parts or open_ else ("no linear regulator, series transistor or diode with a known current and thermal resistance: give loads, and theta_ja and "
                                           "tj_max under parts")
    return {**verdict(open_ or not all(q["ok"] for q in parts), nothing), "parts": parts, "hot": hot, "needs": needs}
