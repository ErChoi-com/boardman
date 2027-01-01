"""What the schematic and its intent say of a board's parts that bears on where they stand: currents, volts, the heat each
part gives off, the crystal's figures. auto_place asks for it through pcb.bounds.SOURCES, as pcb/ uses no higher folder."""
from __future__ import annotations

import re
from pathlib import Path

from ..app import load
from ..pcb import bounds
from ..pcb.rules import net_class_widths
from . import stress
from .design_check import _Board, load_intent
from .power_widths import needed_widths, net_currents


def _mhz(info) -> float | None:
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*MHz", str((info or {}).get("value", "")), re.I)
    return float(m[1]) if m else None


def facts(board_path: str) -> dict:
    """{"amps": {net: A}, "volts": {net: V}, "watts": {ref: (W, how)}, "bucks": {ref: {vin, vout, amps, eff, diode, coil,
    diode_w}}, "feeds": [(net, regulator or its coil, chip, A)], "crystals": {ref: the intent's}, "unknown": {ref: why}}; {} without a schematic. Nets as the board has them.
    watts holds what follows from the intent's loads and rails: linear regulators (Vin - Vout) I + Vin Iq, chips V x I
    of what they draw. A chip that passes its current on (a motor driver) gives off less, how much is not known here."""
    sch = Path(board_path).with_suffix(".kicad_sch")
    if not sch.exists():
        return {}
    it = load_intent(None, str(sch), missing=[])
    b = _Board(str(sch), it)
    tree = stress._Tree(b, nominal=True)
    volts = {n: v[0] for n in b.nets if (v := tree.volts(n)) is not None}
    out = {"amps": net_currents(tree) if it.get("loads") else {}, "volts": volts, "watts": {}, "bucks": {}, "unknown": {}, "feeds": [],
           "crystals": {ref: {**c, "freq_mhz": c.get("freq_mhz") or _mhz(b.parts.get(ref))} for ref, c in (it.get("crystals") or {}).items()}}
    for ref, r in tree.regs.items():
        vi, vo, amps = volts.get(r["vin"]), volts.get(r["vout"]), tree.iout(ref)
        if vi is None or vo is None or not amps:
            out["unknown"][ref] = "its volts or its load are not in the intent"
            continue
        data = stress._data(b, ref)[0]
        if r["kind"] == "linear":
            out["watts"][ref] = ((vi - vo) * amps + vi * data.get("iq", 0.0), "(Vin - Vout) I + Vin Iq")
        else:
            vf = stress._data(b, r["diode"])[0].get("vf") if r["diode"] else None
            out["bucks"][ref] = {"vin": vi, "vout": vo, "amps": amps, "eff": data.get("eff"), "diode": r["diode"], "coil": r["ind"],
                                 "diode_w": vf * amps * (1 - vo / vi) if vf and vi > vo else None}
    passes_on = stress.driven_currents(tree)
    for net, parts in (it.get("load_parts") or {}).items():
        for ref, amps in parts.items():
            if ref[:1] != "U" or volts.get(net) is None:
                continue            # a plug's load gives off its heat elsewhere
            pins = (b.parts.get(ref) or {}).get("pins") or {}
            at = tree.comp_of.get(net)
            out["feeds"] += [(net, r["ind"] or s, ref, amps) for s, r in tree.regs.items() if tree.comp_of.get(r["vout"]) == at]
            if any(p.get("net", "").lstrip("/") in passes_on for p in pins.values()):
                out["unknown"][ref] = "passes its load on: what it keeps depends on its own resistance"
            else:
                out["watts"][ref] = (out["watts"].get(ref, (0.0,))[0] + volts[net] * amps, "V x I of what it draws")
    return out


def widths(board_path: str) -> dict:
    """{"widths": {net: mm}}: what the tracks of each net will be laid at where that is more than the board's own: its net class's, or its current's."""
    b = load(board_path)
    wide = lambda n: net_class_widths(b, n)["track"] / 1e6  # noqa: E731
    out = {n: w for p in b.GetPads() if (n := p.GetNetname()) and (w := wide(n)) > wide(None)}
    return {"widths": {**out, **{n: w["width_mm"] for n, w in needed_widths(board_path).items()}}}


bounds.SOURCES += [facts, widths]
