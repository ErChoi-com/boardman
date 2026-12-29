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

MARGIN = 1.02          # over the IPC-2221 width, so the check that judges it never fails it by a rounding
PIECE_MM = 1.0         # a long track is widened in pieces this long, each as far as there is room
MAX_WIDTH_MM = 4.0     # above this a track is the wrong tool: the net wants a copper area


def net_currents(tree) -> dict[str, float]:
    """{net: amps} (names as the intent has them) for each net of a stress power tree whose current is known:
    a rail carries its loads and what the regulators on it draw, a net behind a fuse or bead what passes the
    link, a switch node its inductor's current, a driver's outputs what it draws."""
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
        except ValueError:          # no supply on either side: the intent doesn't say which way it flows
            continue
        add(a, amps)
        add(c, amps)
    for ref, r in tree.regs.items():
        add(r["vout"], tree.iout(ref))
        if r["sw"]:
            add(r["sw"], tree.iout(ref))
    for net, amps in _driven_currents(tree).items():
        out.setdefault(net, amps)
    return out


def _driven_currents(tree) -> dict[str, float]:
    """{net: amps at most} for the nets a chip passes a rail's load on to, as a motor driver or a load switch does: each
    power output of a part fed by the rail that is no regulator, and each of its pins with a sense resistor to ground,
    may carry the rail's whole load (or the part's own share, where the intent gives loads per part)."""
    b, out = tree.b, {}
    for ref, info in b.parts.items():
        pins = [p for p in (info.get("pins") or {}).values() if p.get("net") and not b.ground(p["net"].lstrip("/"))]
        fed = {p["net"].lstrip("/") for p in pins if p["type"] == "power_in"}
        shares = b.it.get("load_parts") or {}
        amps = max((shares.get(n, {}).get(ref, tree.loads.get(n, 0.0)) for n in fed), default=0.0)
        driven = {p["net"].lstrip("/") for p in pins if p["type"] == "power_out"} - fed
        if not amps or not driven or ref in tree.regs:
            continue
        for net in driven | {p["net"].lstrip("/") for p in pins if _senses(b, p["net"].lstrip("/"))}:
            out[net] = max(out.get(net, 0.0), amps)
    return out


def _senses(b, net: str) -> bool:
    """A resistor of an ohm or less stands between net and ground."""
    for r, other in b.on(net, "R"):
        try:
            if b.ground(other) and b.value(r) <= 1.0:
                return True
        except ValueError:
            continue
    return False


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


def needed_widths(board_path: str) -> dict[str, dict]:
    """{board net: {"amps", "width_mm"}} for the nets that need a track wider than their net class to stay within
    the intent's temperature rise (copper.temp_rise_c, 10 C) on an outer layer. A net that ends at a pin thinner than
    that gets as much more as keeps the thin stretch there within it too ("for_pin" names the pin). Empty with no
    schematic or no loads in the intent: then no current is known."""
    from . import stress
    from ..calc.calculators import board_stackup
    from .copper_check import DT_DEFAULT
    from .design_check import _Board, load_intent
    sch = Path(board_path).with_suffix(".kicad_sch")
    if not sch.exists():
        return {}
    it = load_intent(None, str(sch), missing=[])
    if not it.get("loads"):
        return {}
    amps = net_currents(stress._Tree(_Board(str(sch), it)))
    rise = (it.get("copper") or {}).get("temp_rise_c", DT_DEFAULT)
    outer = min((x["thickness_mm"] for x in board_stackup(board_path)
                 if x.get("name") in ("F.Cu", "B.Cu") and x.get("thickness_mm")), default=0.035)
    board = load(board_path)
    rho = RHO_CU * (1 + ALPHA_CU * ((stress.AMBIENT_C_MAX if it.get("ambient_c_max") is None else it["ambient_c_max"]) + rise - 20))
    out = {}
    for name in (str(n) for n in board.GetNetsByName().keys()):
        i = amps.get(name.lstrip("/"))
        if not i:
            continue
        w = ipc2221_area_mil2(i, rise) / (outer / MIL) * MIL * MARGIN
        pin = _narrowest_pin(board, name, w)
        if pin:
            across, along = sorted((pin.GetSize().x / 1e6, pin.GetSize().y / 1e6))
            more = width_beside_pin(i, w, across, along + pin.GetOwnClearance(pcbnew.F_Cu) / 1e6 + w / 2, outer, rise, rho)
            pin = None if more is None or more <= w else pin
            w = max(w, more or 0.0)
        w = math.ceil(w * 100) / 100     # no wider: 0.54 mm still reaches a pin where 0.6 does not
        if w > net_class_widths(board, name)["track"] / 1e6:
            out[name] = {"amps": round(i, 3), "width_mm": round(min(w, MAX_WIDTH_MM), 2)}
            if pin:
                out[name]["for_pin"] = f"{pin.GetParentFootprint().GetReference()}.{pin.GetNumber()}"
            if w > MAX_WIDTH_MM:
                out[name]["note"] = f"wants {w:g} mm: give this net a copper area (add_zone), or its width in the plan"
    return out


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
