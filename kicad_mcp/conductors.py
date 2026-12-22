"""What of a drawn board is there and conducts, for the firmware simulators and the co-simulation: the parts that are
fitted, and the parts that only join two nets (a resistor, each one of an array, a closed jumper, a net tie, a fuse, a
ferrite bead). A part left out here is an open connection in the simulation, so each kind has to be known by its KiCad symbol."""
from __future__ import annotations

import re

from . import simulate as SIM

BEAD_OHMS = 0.1                 # a ferrite bead's DC resistance, typical of a 600 ohm 0603 one: at the speeds here it is a wire
JOINT_OHMS = 1e-3               # a closed jumper, a net tie, a 0 ohm resistor: ngspice takes no 0
FUSE_OHMS = 0.5                 # a small polyfuse, cold; the co-simulation has its own range for it
ONE_NET_OHMS = 1.0              # below this the two nets are one for what reads or drives a pin


NOT_FITTED = re.compile(r"(DNP|DNF|DNM|DNI|NC|NM)", re.I)       # as a Value, where KiCad's own mark wasn't used
OTHER_KIND = re.compile(r"pot|therm|varistor|ldr|led|diode")    # not a fixed resistor, whatever its reference


def fitted(parts: dict, nets: dict) -> tuple[dict, dict, list[str]]:
    """(parts, nets, refs left out) of design_check._netlist without the parts marked "do not populate"."""
    out = sorted(r for r, p in parts.items() if p.get("dnp") or NOT_FITTED.fullmatch(str(p.get("value") or "").strip()))
    gone = set(out)
    return ({r: p for r, p in parts.items() if r not in gone},
            {n: [x for x in pins if x[0] not in gone] for n, pins in nets.items()}, out)


def conductors(ref: str, part: dict, value: str | None = None) -> list[tuple[str, str, str, float | None]] | None:
    """[(name, net, net, ohms)] for a part that only joins nets, [] for an open jumper, None for any other part.
    ohms: None when a resistor's value can't be read. value: in place of the drawn one."""
    lib = str(part.get("lib") or "").lower()
    kind = lib.split(":")[-1]
    pins = {str(k): (str(d.get("name") or ""), str(d.get("net", "")).lstrip("/")) for k, d in (part.get("pins") or {}).items()}
    nets = [pins[k][1] for k in sorted(pins, key=lambda k: (len(k), k))]
    if kind.startswith("nettie"):
        return [(f"{ref}.{i}", a, b, JOINT_OHMS) for i, (a, b) in enumerate(zip(nets, nets[1:]), 1)]
    if lib.startswith("jumper:") or re.fullmatch(r"JP\d+", ref) and "bridged" in kind:
        m = re.search(r"bridged(\d*)", kind)
        closed = [int(c) for c in m[1]] if m and m[1] else list(range(1, len(nets) + 1)) if m else []
        return [(f"{ref}.{a}", nets[a - 1], nets[b - 1], JOINT_OHMS) for a, b in zip(closed, closed[1:]) if b <= len(nets)]
    if kind.startswith("ferritebead") and len(nets) == 2:
        return [(ref, *nets, BEAD_OHMS)]
    if re.match(r"(poly)?fuse", kind) and len(nets) == 2:
        return [(ref, *nets, FUSE_OHMS)]
    # a symbol made for one part is named after it (0603WAF1002T5E): there the reference says what it is
    known = re.fullmatch(r"r(_.*)?", kind) or re.fullmatch(r"R\d+", ref) and len(nets) == 2
    if not known or OTHER_KIND.search(kind) or "divider" in kind:
        return None
    if kind.startswith("r_shunt") and len(nets) == 4:   # 1 and 2 are one end, 3 and 4 the other
        ohms = SIM.kicad_value(part.get("value") if value is None else value, "R")
        return [(f"{ref}.1", nets[0], nets[1], JOINT_OHMS), (ref, nets[1], nets[2], None if ohms is None else ohms or JOINT_OHMS),
                (f"{ref}.2", nets[2], nets[3], JOINT_OHMS)]
    if kind.startswith("r_network"):                    # the common pin is number 1
        pairs = [(k, pins["1"][1], net) for k, (_n, net) in pins.items() if k != "1"] if "1" in pins else []
    elif kind.startswith("r_pack"):                     # R3.1 and R3.2 are the ends of the third
        end = {name.upper(): net for name, net in pins.values()}
        pairs = [(n[1:-2], net, end[f"{n[:-1]}2"]) for n, net in end.items() if n.endswith(".1") and f"{n[:-1]}2" in end]
    else:
        pairs = [("", *nets)] if len(nets) == 2 else []
    if not pairs:
        return None
    ohms = SIM.kicad_value(part.get("value") if value is None else value, "R")
    return [(f"{ref}.{k}" if k else ref, a, b, None if ohms is None else ohms or JOINT_OHMS) for k, a, b in pairs]
