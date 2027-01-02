"""How wide the tracks of a board's power nets must be, from the currents its intent states: the numbers
check_copper judges the finished copper by, worked out before routing so that route_board can lay them."""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from ..app import iu, load, save
from ..calc.calculators import ALPHA_CU, MIL, RHO_CU, ipc2221_area_mil2, ipc2221_current_a
from ..calc.copper_heat import MOST_OVER, rises
from ..pcb.rules import net_class_widths
from ..sch.netlist import called, nets_apart, parts_and_nets

MARGIN = 1.02          # over the IPC-2221 width, so the check that judges it never fails it by a rounding
PIECE_MM = 1.0         # a long track is widened in pieces this long, each as far as there is room
MAX_WIDTH_MM = 4.0     # above this a track is the wrong tool: the net wants a copper area


def net_currents(tree) -> dict[str, float]:
    """{net: amps} (names as the intent has them) for each net of a stress power tree whose current is known:
    a rail carries its loads and what the regulators on it draw, a net behind a fuse or bead what passes the
    link, a switch node its inductor's current, a driver's outputs what it draws."""
    from .stress import driven_currents
    out: dict[str, float] = {}

    def add(net, amps):
        if amps > 0:
            out[net] = max(out.get(net, 0.0), amps)
    for comp in tree.power:
        for net in comp:
            if not tree.b.ground(net):
                add(net, tree.demand(net))
    for ref, (a, c, _) in tree.links.items():
        try:
            amps = tree.link_current(ref)
        except ValueError:          # the intent doesn't say which way it flows: wide enough for either
            amps = tree.comp_demand(tree.comp_of[a])
        add(a, amps)
        add(c, amps)
    for ref, r in tree.regs.items():
        add(r["vout"], tree.iout(ref))
        if r["sw"]:
            add(r["sw"], tree.iout(ref))
    for net, x in tree.switched.items():
        for n in (net, *x["sense"]):
            add(n, tree.switched_amps(net))
    for net, amps in driven_currents(tree).items():
        out.setdefault(net, amps)
    return out


def _narrowest_pin(board, net: str, wide_mm: float):
    """The narrowest surface-mount pad thinner than wide_mm that a chip, transistor or connector has on net, or None."""
    from .copper_check import PASSIVE_PREFIXES
    pads = [p for p in board.GetPads() if p.GetNetname() == net and p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD
            and min(p.GetSize().x, p.GetSize().y) < iu(wide_mm)
            and p.GetParentFootprint().GetReference().rstrip("0123456789") not in PASSIVE_PREFIXES]
    return min(pads, key=lambda p: min(p.GetSize().x, p.GetSize().y), default=None)


def width_beside_pin(amps: float, wide_mm: float, pin_mm: float, neck_mm: float, copper_mm: float, rise: float, rho: float) -> float | None:
    """How wide the track to a pin must be, wide_mm or more, for the stretch neck_mm long and pin_mm wide at its end to
    stay within rise by what check_copper goes by: the wide copper has to be cooler itself to take the stretch's heat.
    None when not even MAX_WIDTH_MM does it."""
    from .copper_check import _Net

    def limit(w):
        return ipc2221_current_a(w * copper_mm / MIL ** 2, rise)

    def warm(w):
        n, far = _Net(), 40.0          # mm of track before the pin: long enough to be a long one
        a, b, c = n.node(), n.node(), n.node()
        for u, v, length, x in ((a, b, far, w), (b, c, neck_mm, pin_mm)):
            n.add(u, v, rho * length / (x * copper_mm) * 1e3, {"check": "track_current", "w": x, "t": copper_mm, "limit": limit(x)})
        return max(rises(n, {0: amps, 1: amps}, rho, rise).values())
    if amps > MOST_OVER * limit(pin_mm) or warm(MAX_WIDTH_MM) > rise:
        return None
    lo, hi = wide_mm, MAX_WIDTH_MM
    if warm(lo) <= rise:
        return lo
    while hi - lo > 0.005:
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if warm(mid) <= rise else (mid, hi)
    return hi


def _carried(board_path: str) -> list[tuple]:
    """(net, amps, width in mm its current asks for outside, whether its class width carries it inside too, the bare widths
    without margin or cap it asks for outside and inside, (the width beside its narrowest pin that keeps the thin stretch there
    cool enough, uncapped, and that pin; None where the pin asks for no more)) of every net of the board whose current is known."""
    from . import stress
    from ..calc.calculators import board_stackup
    from .copper_check import DT_DEFAULT
    from .design_check import _Board, load_intent
    sch = Path(board_path).with_suffix(".kicad_sch")
    if not sch.exists():
        return []
    it = load_intent(None, str(sch), missing=[])
    if not it.get("loads"):
        return []
    drawn = _Board(str(sch), it)
    amps = net_currents(stress._Tree(drawn))
    rise = (it.get("copper") or {}).get("temp_rise_c", DT_DEFAULT)
    copper = {x["name"]: x["thickness_mm"] for x in board_stackup(board_path) if x.get("type") == "copper" and x.get("thickness_mm")}
    outer = min((t for n, t in copper.items() if n in ("F.Cu", "B.Cu")), default=0.035)
    inner = min((t for n, t in copper.items() if n not in ("F.Cu", "B.Cu")), default=None)
    board = load(board_path)
    rho = RHO_CU * (1 + ALPHA_CU * ((stress.AMBIENT_C_MAX if it.get("ambient_c_max") is None else it["ambient_c_max"]) + rise - 20))
    out, poured = [], {z.GetNetname() for z in board.Zones()}
    for name in (str(n) for n in board.GetNetsByName().keys()):
        i = amps.get(called(name, drawn.nets))
        if not i:
            continue
        bare = ipc2221_area_mil2(i, rise) / (outer / MIL) * MIL
        within = ipc2221_area_mil2(i, rise, "internal") / (inner / MIL) * MIL if inner else bare
        own = net_class_widths(board, name)["track"] / 1e6
        inside = not inner or name in poured or within <= own
        w, pin = bare * MARGIN, _narrowest_pin(board, name, bare * MARGIN)
        if pin:
            across, along = sorted((pin.GetSize().x / 1e6, pin.GetSize().y / 1e6))
            more = width_beside_pin(i, w, across, along + pin.GetOwnClearance(pcbnew.F_Cu) / 1e6 + w / 2, outer, rise, rho)
            pin = None if more is None or more <= w else (math.ceil(more * 100) / 100, f"{pin.GetParentFootprint().GetReference()}.{pin.GetNumber()}")
        out.append((name, i, min(math.ceil(w * 100) / 100, MAX_WIDTH_MM), inside, (bare, within), pin))    # no wider: 0.54 mm still reaches a pin where 0.6 does not
    return out


def needed_widths(board_path: str) -> dict[str, dict]:
    """{board net: {"amps", "width_mm"}} for the nets that need a track wider than their net class to stay within
    the intent's temperature rise (copper.temp_rise_c, 10 C) on an outer layer. A net that ends at a pin thinner than
    that gets as much more as keeps the thin stretch there within it too ("for_pin" names the pin). On four layers and more
    also those whose class is wide enough outside but not on the thinner copper inside, at that width (but not one with a
    pour): they are to stay outside. Empty with no schematic or no loads in the intent: then no current is known."""
    out, board = {}, load(board_path)
    for name, i, w, inside, (bare, _), pin in _carried(board_path):
        own = net_class_widths(board, name)["track"] / 1e6
        want = pin[0] if pin else math.ceil(bare * MARGIN * 100) / 100
        if max(w, want) > own:
            out[name] = {"amps": round(i, 3), "width_mm": round(min(want, MAX_WIDTH_MM), 2)}
            if pin:
                out[name]["for_pin"] = pin[1]
            if want > MAX_WIDTH_MM:
                out[name]["note"] = f"wants {want:g} mm: give this net a copper area (add_zone), or its width in the plan"
        elif not inside:
            out[name] = {"amps": round(i, 3), "width_mm": round(own, 3)}
    return out


def least_widths(board_path: str) -> dict[str, float]:
    """{board net: mm} below which no track of the net may go, whatever width it is laid at: what its current asks for
    outside, for every net whose current is known and asks for more than the router goes down to by itself (its class or the
    Default class, the thinner of the two)."""
    board = load(board_path)
    floor = lambda n: min(net_class_widths(board, m)["track"] for m in (n, None)) / 1e6  # noqa: E731
    return {name: round(w, 2) for name, _, w, *_ in _carried(board_path) if w > floor(name)}


def too_thin(board_path: str, mine: set | None = None) -> list[dict]:
    """The tracks (of mine, uuids) thinner than the current in them asks for, worst first: net, layer, middle, length, amps,
    width, the width it takes, and the pin it runs into where that is narrower still. The current is the one check_copper finds in that very piece, so a branch to a small
    load may be thin; a net that check doesn't follow (a switch node) counts with its whole current in every piece. It
    is that check's own verdict: none here means none fails there."""
    from .copper_check import check_copper_board
    from .design_check import load_intent
    whole = {n: (i, bare) for n, i, _, _, bare, _ in _carried(board_path)}
    if not whole:
        return []
    sch = Path(board_path).with_suffix(".kicad_sch")
    r = check_copper_board(sch, Path(board_path), load_intent(None, str(sch), missing=[]))
    followed, drawn = {n.lstrip("/") for n in r["nets"]}, {n.lstrip("/") for n in nets_apart(*parts_and_nets(str(sch)))[1]}
    over = {f["item"].split()[-1]: f for f in r["findings"] if f["check"] == "track_current" and not f["ok"]}
    b, out = load(board_path), []
    for t in b.GetTracks():
        uuid, net, w = t.m_Uuid.AsString(), t.GetNetname(), t.GetWidth() / 1e6 if t.Type() != pcbnew.PCB_VIA_T else 0
        if not w or mine is not None and uuid not in mine:
            continue
        if f := over.get(uuid[:8]):
            amps, need = f["value"], w * (f["value"] / f["limit"]) ** (1 / 0.725)       # I = k dT^0.44 A^0.725
        elif net in whole and called(net, drawn) not in followed and w < whole[net][1][pcbnew.IsInnerCopperLayer(t.GetLayer())] - 0.01:
            amps, need = whole[net][0], whole[net][1][pcbnew.IsInnerCopperLayer(t.GetLayer())]
        else:
            continue
        mid = (t.GetStart() + t.GetEnd()) / 2
        need = math.ceil(need * 100) / 100
        pin = next((p for p in b.GetPads() if p.GetNetCode() == t.GetNetCode() and p.IsOnLayer(t.GetLayer())
                    and min(p.GetSize()) < iu(need) and (p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd()))), None)
        out.append({"net": net, "layer": b.GetLayerName(t.GetLayer()), "at": [round(mid.x / 1e6, 2), round(mid.y / 1e6, 2)],
                    "length_mm": round(t.GetLength() / 1e6, 2), "amps": round(amps, 3), "width_mm": round(w, 3), "needs_mm": need,
                    **({"pin": f"{pin.GetParentFootprint().GetReference()}.{pin.GetNumber()}"} if pin else {})})
    return sorted(out, key=lambda x: (x["width_mm"] / x["needs_mm"], x["net"], x["at"]))


def beside_thin(b, need: dict[str, float], mine: set, spare: set) -> tuple[float, dict]:
    """(mm of track in mine on the nets in need thinner than the width there, times what it lacks; {uuid of such a track:
    the uuids of mine that stand where it would have its width}), those of the nets in spare left out."""
    from ..pcb.pour_vias import _Space
    lack, by, tracks = 0.0, {}, [t for t in b.GetTracks() if t.m_Uuid.AsString() in mine]
    for net, want in need.items():
        thin = [t for t in tracks if t.GetNetname() == net and t.Type() == pcbnew.PCB_TRACE_T and t.GetWidth() < iu(want * 0.98)]
        if not thin:
            continue
        space = _Space(b, thin[0].GetNetCode(), 0, 0)
        for t in thin:
            lack += t.GetLength() / 1e6 * (want - t.GetWidth() / 1e6)
            line, lid = pcbnew.SHAPE_SEGMENT(t.GetStart(), t.GetEnd(), iu(want)), t.GetLayer()
            by[t.m_Uuid.AsString()] = {
                o.m_Uuid.AsString() for o in tracks if o.GetNetCode() != t.GetNetCode() and o.IsOnLayer(lid)
                and o.GetNetname() not in spare and o.GetEffectiveShape(lid).Collide(line, space.clear)}
    return lack, by


def widen(board_path: str, need: dict[str, float], mine: set) -> int:
    """Make the tracks in mine (uuids) of the nets in need ({net: mm}) that are thinner than that as wide as the copper
    round them allows, a long one in pieces. The path stays. Returns how many pieces grew."""
    from ..pcb.pour_vias import _Space
    b, grown = load(board_path), 0
    for net, want in need.items():
        info = b.FindNet(net)
        thin = [t for t in b.GetTracks() if t.GetNetname() == net and t.Type() == pcbnew.PCB_TRACE_T
                and t.m_Uuid.AsString() in mine and t.GetWidth() < iu(want)]
        if not info or not thin:
            continue
        space = _Space(b, info.GetNetCode(), 0, 0)
        for t in thin:
            a, z, old, lid = t.GetStart(), t.GetEnd(), t.GetWidth(), t.GetLayer()
            n = max(1, round(t.GetLength() / iu(PIECE_MM)))
            at = [pcbnew.VECTOR2I(a.x + (z.x - a.x) * i // n, a.y + (z.y - a.y) * i // n) for i in range(n)] + [z]
            widths = [_room(space, p, q, lid, old, iu(want)) for p, q in zip(at, at[1:])]
            if max(widths) <= old:
                continue
            runs = [[0, 0, widths[0]]]          # neighbouring pieces of one width are one track
            for i, w in enumerate(widths[1:], 1):
                if w == runs[-1][2]:
                    runs[-1][1] = i
                else:
                    runs.append([i, i, w])
            grown += sum(w > old for *_, w in runs)
            for i, j, w in runs[1:]:
                more = pcbnew.PCB_TRACK(b)
                more.SetStart(at[i])
                more.SetEnd(at[j + 1])
                more.SetWidth(w)
                more.SetLayer(lid)
                more.SetNet(info)
                b.Add(more)
            t.SetEnd(at[runs[0][1] + 1])
            t.SetWidth(runs[0][2])
    if grown:
        save(b, board_path)
    return grown


def _room(space, a, z, lid: int, least: int, most: int) -> int:
    """The widest a track from a to z can be: least (what it is now) up to most, in steps of 0.05 mm."""
    box = pcbnew.BOX2I(pcbnew.VECTOR2I(min(a.x, z.x) - most, min(a.y, z.y) - most),
                       pcbnew.VECTOR2L(abs(a.x - z.x) + 2 * most, abs(a.y - z.y) + 2 * most))
    near, line = space.near(box), pcbnew.SEG(a, z)
    edge = min((e.Distance(line) for e in space.edges), default=most * 10) - space.edge
    w = min(most, 2 * edge)
    while w > least:
        if space.track_ok(a, z, w, lid, near):
            return w
        w -= iu(0.05)
    return least
