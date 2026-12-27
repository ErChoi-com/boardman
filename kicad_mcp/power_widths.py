"""How wide the tracks of a board's power nets must be, from the currents its intent states: the numbers
check_copper judges the finished copper by, worked out before routing so that route_board can lay them."""
from __future__ import annotations

import math
from pathlib import Path

from .app import load
from .calculators import MIL, ipc2221_area_mil2
from .rules import net_class_widths

MARGIN = 1.05          # over the IPC-2221 width: a width rounded for the grid still passes the check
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


def needed_widths(board_path: str) -> dict[str, dict]:
    """{board net: {"amps", "width_mm"}} for the nets that need a track wider than their net class to stay within
    the intent's temperature rise (copper.temp_rise_c, 10 C) on an outer layer. Empty with no schematic or no
    loads in the intent: then no current is known."""
    from . import stress
    from .calculators import board_stackup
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
    out = {}
    for name in (str(n) for n in board.GetNetsByName().keys()):
        i = amps.get(name.lstrip("/"))
        if not i:
            continue
        w = ipc2221_area_mil2(i, rise) / (outer / MIL) * MIL * MARGIN
        w = min(math.ceil(w * 20) / 20, MAX_WIDTH_MM)
        if w > net_class_widths(board, name)["track"] / 1e6:
            out[name] = {"amps": round(i, 3), "width_mm": round(w, 2)}
    return out
