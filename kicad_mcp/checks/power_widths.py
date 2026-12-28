"""How wide the tracks of a board's power nets must be, from the currents its intent states: the numbers
check_copper judges the finished copper by, worked out before routing so that route_board can lay them."""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from ..app import iu, load, save
from ..calc.calculators import MIL, ipc2221_area_mil2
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
        if not amps or not driven or ref in tree.regs or ref in tree.links:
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


def _carried(board_path: str) -> list[tuple]:
    """(net, amps, width in mm its current asks for outside, whether its class width carries it inside too, the bare widths
    without margin or cap it asks for outside and inside) of every net of the board whose current is known."""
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
    amps = net_currents(stress._Tree(_Board(str(sch), it)))
    rise = (it.get("copper") or {}).get("temp_rise_c", DT_DEFAULT)
    copper = {x["name"]: x["thickness_mm"] for x in board_stackup(board_path) if x.get("type") == "copper" and x.get("thickness_mm")}
    outer = min((t for n, t in copper.items() if n in ("F.Cu", "B.Cu")), default=0.035)
    inner = min((t for n, t in copper.items() if n not in ("F.Cu", "B.Cu")), default=None)
    board = load(board_path)
    out, poured = [], {z.GetNetname() for z in board.Zones()}
    for name in (str(n) for n in board.GetNetsByName().keys()):
        i = amps.get(name.lstrip("/"))
        if not i:
            continue
        bare = ipc2221_area_mil2(i, rise) / (outer / MIL) * MIL
        within = ipc2221_area_mil2(i, rise, "internal") / (inner / MIL) * MIL if inner else bare
        own = net_class_widths(board, name)["track"] / 1e6
        inside = not inner or name in poured or within <= own
        out.append((name, i, min(math.ceil(bare * MARGIN * 100) / 100, MAX_WIDTH_MM), inside, (bare, within)))    # no wider: 0.54 mm still reaches a pin where 0.6 does not
    return out


def needed_widths(board_path: str) -> dict[str, dict]:
    """{board net: {"amps", "width_mm"}} for the nets that need a track wider than their net class to stay within
    the intent's temperature rise (copper.temp_rise_c, 10 C) on an outer layer. On four layers and more also those whose
    class is wide enough outside but not on the thinner copper inside, at that width (but not one with a pour): they are
    to stay outside. Empty
    with no schematic or no loads in the intent: then no current is known."""
    out, board = {}, load(board_path)
    for name, i, w, inside, _ in _carried(board_path):
        own = net_class_widths(board, name)["track"] / 1e6
        if w > own:
            out[name] = {"amps": round(i, 3), "width_mm": round(w, 2)}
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
    whole = {n: (i, bare) for n, i, _, _, bare in _carried(board_path)}
    if not whole:
        return []
    sch = Path(board_path).with_suffix(".kicad_sch")
    r = check_copper_board(sch, Path(board_path), load_intent(None, str(sch), missing=[]))
    followed = {n.lstrip("/") for n in r["nets"]}
    over = {f["item"].split()[-1]: f for f in r["findings"] if f["check"] == "track_current" and not f["ok"]}
    b, out = load(board_path), []
    for t in b.GetTracks():
        uuid, net, w = t.m_Uuid.AsString(), t.GetNetname(), t.GetWidth() / 1e6 if t.Type() != pcbnew.PCB_VIA_T else 0
        if not w or mine is not None and uuid not in mine:
            continue
        if f := over.get(uuid[:8]):
            amps, need = f["value"], w * (f["value"] / f["limit"]) ** (1 / 0.725)       # I = k dT^0.44 A^0.725
        elif net in whole and net.lstrip("/") not in followed and w < whole[net][1][pcbnew.IsInnerCopperLayer(t.GetLayer())] - 0.01:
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
