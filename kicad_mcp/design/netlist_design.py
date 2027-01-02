"""design_from_netlist: a whole design from a compact netlist - the token-cheap way for an agent to
describe a board. Parts + nets (+ no-connects, + numeric intent) in, hierarchical schematic (auto
laid out), ERC and the synced board out. Everything is validated before a file is written: every
pin name / number exists, no pin is on two nets, every pin is on a net or marked NC, symbols and
footprints resolve. All errors come back at once, one short line each.

Text form (one statement per line, '#' starts a comment, quotes for values with spaces):
    @power                              parts below go on sheet "power" (no @ line: one flat sheet)
    U2 LM2596S-5 LM2596S-5 TO263-5      ref symbol value footprint (aliases below, or Lib:Name)
    U1 STM32F103C8Tx STM32F103C8T6 LQFP48 LCSC=C8734   then any fields as NAME=value (part numbers, MPN)
    R1-R4 R 10k 0603                    a range of refs, same part
    C1 C "100n 50V" 0603
    +12V: J1.1 U2.VIN C1.1              net: pins as REF.number or REF.pinname (all pins of that name)
    +3V3~GND: C10 C11 C12               two-pin parts: pin 1 to the first net, pin 2 to the second
    NC: U1.PA0 U1.GPIO1* U3.*           no connects; * covers the pins left over (never a supply pin)
    C2 C "100n 50V" 0603 NEAR=U1.VDDA   the pin a part belongs at (or NEAR=U1): it is drawn and placed there. Worth saying
                                        for a capacitor on a rail with several chips; left out, it is worked out
    Pin names are matched as KiCad spells them, without its overbars and subscripts (~{WP}/IO_{2} is WP/IO2), by
    one half of a slashed name (IO2), and in any case; a footprint of - (or none) takes the symbol's own.
    intent {"rails": {"+5V": 5}, "loads": {"+5V": 0.5}}     one line of JSON, saved as intent.json
Dict form: {"parts": {ref: [symbol, value, footprint, sheet?]}, "nets": {name: [pins]}, "nc": [pins],
            "intent": {...}, "fields": {ref: {name: value}}}
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
from collections import defaultdict
from pathlib import Path

from ..kicad.files import read_text, write_bytes, write_text
from ..app import mcp, resolve_fp_lib
from ..kicad.sexpr import GROUND, NEAR, one_by_one as _one_by_one
from ..kicad.workers import run_all

SYM = {  # symbol aliases
    "R": "Device:R", "C": "Device:C", "CP": "Device:C_Polarized", "L": "Device:L", "FB": "Device:FerriteBead",
    "D": "Device:D", "DS": "Device:D_Schottky", "DZ": "Device:D_Zener", "TVS": "Device:D_TVS", "LED": "Device:LED",
    "Y": "Device:Crystal", "Y4": "Device:Crystal_GND24", "F": "Device:Polyfuse", "SW": "Switch:SW_Push",
    "TP": "Connector:TestPoint", "NMOS": "Transistor_FET:Q_NMOS_GSD", "PMOS": "Transistor_FET:Q_PMOS_GSD",
    "NPN": "Transistor_BJT:Q_NPN_BEC",      # these four on SOT-23 and its like; on others: _transistor
    "PNP": "Transistor_BJT:Q_PNP_BEC", "MH": "Mechanical:MountingHole", "MHP": "Mechanical:MountingHole_Pad",
}
FP = {  # footprint aliases
    "SOT23": "Package_TO_SOT_SMD:SOT-23", "SOT23-5": "Package_TO_SOT_SMD:SOT-23-5",
    "SOT23-6": "Package_TO_SOT_SMD:SOT-23-6", "SOT223": "Package_TO_SOT_SMD:SOT-223-3_TabPin2",
    "TO263-5": "Package_TO_SOT_SMD:TO-263-5_TabPin3", "SOIC8": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
    "SMA": "Diode_SMD:D_SMA", "SMB": "Diode_SMD:D_SMB", "SMC": "Diode_SMD:D_SMC", "SOD123": "Diode_SMD:D_SOD-123",
    "SOD323": "Diode_SMD:D_SOD-323", "X3225": "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
    "MH3": "MountingHole:MountingHole_3.2mm_M3", "TP1": "TestPoint:TestPoint_Pad_D1.0mm",
}
# size aliases depend on the part's kind: R0603 / C0603 / L0603 / LED0603 / D... ; "0603" alone = by symbol
SIZE = {"Device:R": ("Resistor_SMD", "R"), "Device:C": ("Capacitor_SMD", "C"), "Device:L": ("Inductor_SMD", "L"),
        "Device:FerriteBead": ("Inductor_SMD", "L"), "Device:LED": ("LED_SMD", "LED"),
        "Device:Polyfuse": ("Fuse", "Fuse")}
METRIC = {"0402": "1005", "0603": "1608", "0805": "2012", "1206": "3216", "1210": "3225", "1812": "4532",
          "2512": "6332"}
# pins that feed a part or ground it, whatever type KiCad gave them (a USB-C socket's GND and VBUS are "passive")
SUPPLY_PIN = re.compile(r"^(?:[A-Z]{0,5}[_-]?)(?:GND|VSS|VCC|VDD|VEE|VBUS|VBAT|VSYS|VMOT|VIN)\w*$|^(?:VM|VP|VS|0V|EP|(?:E|EX|POWER|THERMAL)?_?PAD|EARTH)$"
                        r"|^[+-]?\d+V\d*$", re.I)
SOURCES = re.compile(r"Connector|Simulation_SPICE:|Switch:|Jumper:|Transistor_|Diode|Relay|Transformer:|Battery|"
                     r"Device:(?:L|D|Q|Battery|Fuse|FerriteBead|Polyfuse|Solar|Transformer)(?![A-Z])")  # a supply comes in by these
FLAG_PREFER = ("Device:C", "Device:C_Polarized")  # where PWR_FLAGs go first
OWN_PROCESS = 8   # parts on a sheet that make drawing it take longer than starting a process
OWN = "-"  # footprint: the one the symbol names itself
FIXED_FIELDS = {"reference", "value", "footprint"}   # set by the part line itself, not NAME=value
POWER = re.compile(r"^(\+.*|-\d.*|VCC\w*|VDD\w*|VBUS|VBAT|VIN|VSYS|VM|VMOT)$", re.I)


def _power_symbol(net: str, project_dir: Path) -> bool:
    """True when the net is drawn as a power symbol: its name looks like a rail AND KiCad's power
    library (or the project's) has a power symbol of that name. A rail-like name with no symbol
    (VIN, VBAT, VSYS, +5V_USB) is drawn as an ordinary net label instead."""
    if not (GROUND.match(net) or POWER.match(net)):
        return False
    from ..sch import schematic as SC
    from ..kicad import sexpr as S
    try:
        blk = S.parse(SC.flat_block(SC._lib_text(str(SC._lib_file("power", project_dir))), net))
    except Exception:
        return False
    return S.first(blk, "power") is not None


def _name_nets(path: str, nets: dict) -> int:
    """Write each netlist net's own name onto the sheet. Auto layout draws the wires but names only
    nets it had to label, so VSENSE or LED_A would come out as Net-(R1-Pad2), and intent, checks and
    the board that name them would not find them. A local label goes on a plain mid-run cell of one
    of the net's wires (no junction or crossing there), the first whose text is clear of all the drawing check looks at,
    along the wire before across it; with none, the one whose text runs over the least."""
    from ..sch import schematic as SC
    from ..sch import sch_router as R
    from ..sch.sch_drawing_check import label_claimer
    sch = SC.Sch(path)
    m = R._Model(sch, by_name=False)
    claim = label_claimer(sch)
    named = {t for _, t, _ in m._labels}
    added = 0
    for name, pins in nets.items():
        here = [q for q in pins if q in m.pins]
        if name in named or not here:
            continue
        comp = m.comp(m.pins[here[0]]["node"])
        best, cells = None, []
        for cell, items in m.occ.items():
            if len(items) != 1 or items[0][0] != "wint" or m.comp(items[0][1]) != comp:
                continue
            orient = items[0][2]
            cells.append((orient != "H", cell[1], cell[0]))
            dx, dy = (1, 0) if orient == "H" else (0, -1)
            span = [(cell[0] + dx * k, cell[1] + dy * k) for k in range(1, len(name) + 3)]
            clash = sum(1 for c in span if c in m.geo or any(m.comp(n) != comp for _, n, _ in m.occ.get(c, [])))
            key = (clash, orient != "H", cell[1], cell[0])
            if best is None or key < best[0]:
                best = (key, cell, orient)
        if best is None:  # pins joined end to end with no wire: a stub off the first pin
            SC.label_pin(path, here[0], name)
        else:
            clear = next(((x, y, ang) for turn in (0, 90) for v, y, x in sorted(cells) for ang in ((90, 270) if v == (turn == 0) else (0, 180))
                          if claim("label", name, (R._mm(x), R._mm(y)), ang)), None)
            (x, y), ang = (clear[:2], clear[2]) if clear else (best[1], 0 if best[2] == "H" else 90)
            sch = SC.Sch(path)
            sch.insert(SC._label_block("local", name, R._mm(x), R._mm(y), ang))
            sch.save()
            if not clear:
                claim = label_claimer(sch)
        added += 1
    return added


def _expand_refs(tok: str) -> list[str]:
    m = re.fullmatch(r"([A-Za-z_#]+)(\d+)-(?:\1)?(\d+)", tok)
    if m and int(m.group(3)) >= int(m.group(2)):
        return [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
    return [tok]


def _fp(alias: str, sym: str) -> str:
    if ":" in alias:
        return alias
    if alias in METRIC and sym in SIZE:
        lib, pre = SIZE[sym]
        return f"{lib}:{pre}_{alias}_{METRIC[alias]}Metric"
    if alias in FP:
        return FP[alias]
    raise KeyError(alias)


def parse(netlist) -> dict:
    """Text or dict -> {'parts': {ref: (symbol, value, footprint_alias, sheet)}, 'nets': {name: [pins]},
    'nc': [pins], 'intent': dict}; syntax errors collected, raised together."""
    errs = []
    if isinstance(netlist, dict):
        bad = set(netlist) - {"parts", "nets", "nc", "intent", "fields"}
        if bad:
            raise ValueError(f"unknown keys {sorted(bad)}")
        parts = {}
        for ref, v in (netlist.get("parts") or {}).items():
            if not isinstance(v, (list, tuple)) or len(v) not in (2, 3, 4) or not all(isinstance(x, str) for x in v):
                errs.append(f"{ref}: want [symbol, value, footprint?, sheet?]")
                continue
            parts[ref] = (v[0], v[1], v[2] if len(v) > 2 else OWN, v[3] if len(v) == 4 else "main")
        nets = {}
        for k, v in (netlist.get("nets") or {}).items():
            if not isinstance(v, (list, tuple)) or not all(isinstance(x, str) for x in v):
                errs.append(f"net {k}: want a list of 'REF.pin'")
                continue
            nets[k] = list(v)
        nc = list(netlist.get("nc") or [])
        intent = netlist.get("intent") or {}
        fields = {}
        for ref, fs in (netlist.get("fields") or {}).items():
            if not isinstance(fs, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in fs.items()):
                errs.append(f"fields {ref}: want {{name: value}} of strings")
                continue
            fields[ref] = dict(fs)
    elif isinstance(netlist, str):
        parts, nets, nc, intent, sheet, fields = {}, defaultdict(list), [], {}, "main", {}
        for i, raw in enumerate(netlist.splitlines(), 1):
            line = raw.split("#", 1)[0].strip() if not raw.strip().startswith("intent") else raw.strip()
            if not line:
                continue
            try:
                if line.startswith("@"):
                    sheet = line[1:].strip() or "main"
                    if not re.fullmatch(r"[A-Za-z][\w-]*", sheet):
                        errs.append(f"L{i}: bad sheet name {sheet!r}")
                elif line.startswith("intent"):
                    intent = json.loads(line[len("intent"):])
                elif re.match(r"^NC\s*:", line):
                    nc += line.split(":", 1)[1].split()
                elif re.match(r"^[^\s:]+\s*:", line):
                    name, pins = line.split(":", 1)
                    name = name.strip()
                    if "~" in name and not name.startswith("~"):
                        a, b = name.split("~", 1)
                        for t in pins.split():
                            for r in _expand_refs(t):
                                nets[a].append(f"{r}.1")
                                nets[b].append(f"{r}.2")
                    else:
                        nets[name] += [p for t in pins.split() for p in _expand_pin(t)]
                else:
                    tok = shlex.split(line)
                    if len(tok) == 3 or len(tok) > 3 and "=" in tok[3]:
                        if re.match(r"[A-Za-z][\w.-]*:[A-Za-z]", tok[2]) or tok[2] in FP or tok[2] in METRIC:
                            errs.append(f"L{i}: {tok[2]!r} is a footprint, where the value belongs: "
                                        "'REF symbol value footprint'")
                            continue
                        tok.insert(3, OWN)
                    extra = [t for t in tok[4:] if "=" in t]
                    if len(tok) < 4 or len(extra) != len(tok) - 4:
                        errs.append(f"L{i}: part line wants 'REF symbol value footprint [NAME=value ...]', "
                                    f"got {len(tok)} fields" + (f" ({line!r}: put quotes round a value with spaces)"
                                                                if len(tok) > 4 else ""))
                        continue
                    fs = dict(t.split("=", 1) for t in extra)
                    for r in _expand_refs(tok[0]):
                        if r in parts:
                            errs.append(f"L{i}: {r} defined twice")
                        parts[r] = (tok[1], tok[2], tok[3], sheet)
                        if fs:
                            fields[r] = fs
            except ValueError as e:
                errs.append(f"L{i}: {e}")
        nets = dict(nets)
    else:
        raise ValueError("netlist must be text or a dict")
    for ref, fs in fields.items():
        if ref not in parts:
            errs.append(f"fields for {ref}: no such part")
        for k in fs:
            if not k.strip() or k.strip().lower() in FIXED_FIELDS:
                errs.append(f"{ref}: field name {k!r} is empty or set by the part line itself")
    from ..checks.design_check import _KEYS   # intent.json is what check_board reads: refuse what it would refuse
    if not isinstance(intent, dict):
        errs.append(f"intent must be a JSON object, got {type(intent).__name__}")
    elif set(intent) - set(_KEYS):
        errs.append(f"intent: unknown key(s) {sorted(set(intent) - set(_KEYS))}; allowed: {list(_KEYS)} "
                    "(check.board's help says what each holds)")
    if errs:
        raise ValueError("; ".join(errs))
    return {"parts": parts, "nets": nets, "nc": nc, "intent": intent, "fields": fields}


def _expand_pin(t: str) -> list[str]:
    """'R1-R4.2' -> R1.2 .. R4.2; 'U1.5' unchanged."""
    if "." not in t:
        raise ValueError(f"pin {t!r} is not REF.pin")
    ref, pin = t.split(".", 1)
    return [f"{r}.{pin}" for r in _expand_refs(ref)]


def _plain(name: str) -> str:
    """A pin name as a person types it: '~{WP}/IO_{2}' -> 'WP/IO2'."""
    return re.sub(r"[~_^]\{([^{}]*)\}", r"\1", name)


def _spellings(names) -> dict[str, list[str]]:
    """Each other way to write a symbol's pin names, upper case -> the KiCad names it can mean."""
    out = defaultdict(list)
    for n in names:
        plain = _plain(n)
        for w in {plain.upper(), *(h.strip().upper() for h in plain.split("/"))} - {""}:
            out[w].append(n)
    return out


def _symbol_tree(lib_id: str, project_dir: Path | None):
    from ..sch import schematic as SC
    from ..kicad import sexpr as S
    t = S.parse(SC._resolve_symbol(lib_id, project_dir))
    return t[0] if isinstance(t[0], list) else t


def _own_footprint(lib_id: str, project_dir: Path | None) -> str:
    """The footprint a symbol names itself; '' when it leaves the choice open."""
    from ..kicad import sexpr as S
    return next((p[2] for p in S.find(_symbol_tree(lib_id, project_dir), "property") if p[1] == "Footprint"), "")


def _symbol_pins(lib_id: str, project_dir: Path | None):
    """name / number -> [numbers], units, types, and stack: number -> the numbers stacked with it (same
    unit, position and name, like USB-C's hidden VBUS/GND pins), which KiCad joins as one pin."""
    from ..sch import schematic as SC
    from ..kicad import sexpr as S
    t = _symbol_tree(lib_id, project_dir)
    units = {int(m.group(1)) for s in S.find(t, "symbol") if isinstance(s[1], str)
             for m in [re.search(r"_(\d+)_(\d+)$", s[1])] if m} - {0} or {1}
    out, types, at = defaultdict(list), {}, defaultdict(list)
    for u in sorted(units):
        for p in SC._lib_pins(t, u):
            types.setdefault(p["number"], p["type"])
            at[(u, p["x"], p["y"], p["name"])].append(p["number"])
            if p["number"] not in out[p["number"]]:
                out[p["number"]].append(p["number"])
            if p["name"] and p["name"] != "~" and p["number"] not in out[p["name"]]:
                out[p["name"]].append(p["number"])
    stack = {n: ns for ns in at.values() for n in ns}
    return out, sorted(units), types, stack


def _footprint(fp: str, lib: str, project_dir: Path | None) -> str:
    """The full footprint name behind what a part line gave; ValueError says what to give instead."""
    if fp in ("", OWN):
        fp = _own_footprint(lib, project_dir)
        if not fp and lib.startswith("Simulation_SPICE:"):      # a source or a load of the simulation: nothing to solder
            return ""
        if not fp:
            raise ValueError(f"symbol {lib} names no footprint of its own: give one")
    try:
        full = _fp(fp, lib)
    except KeyError:
        raise ValueError(f"footprint {fp!r} is not an alias or Lib:Name" + _near_footprints(fp)) from None
    flib, fname = full.split(":", 1)
    try:
        if (resolve_fp_lib(flib, project_dir) / f"{fname}.kicad_mod").exists():
            return full
    except FileNotFoundError:
        raise ValueError(f"no footprint library {flib}" + _near_footprints(fname)) from None
    raise ValueError(f"no footprint {full}" + _near_footprints(fname, flib))


SMALL_SOT = re.compile(r"SOT-(?:23|323|346|416|523|723|883)(?![-\d])|SC-(?:59|70|75|89|101)(?![-\d])")
TAB_IN_THE_MIDDLE = re.compile(r"TO-(?:220|247|251|252|263|3P)-[23](?!\d)|SOT-223(?:-3)?(?![-\d])")


def _transistor(word: str, footprint: str) -> str:
    """The symbol NMOS, PMOS, NPN or PNP means on a footprint: SOT-23 and smaller have the source (emitter) on pin 2, the
    packages with a tab the drain (collector). ValueError where makers differ: a swapped pair is worse than no answer."""
    lib, name = SYM[word], footprint.split(":")[-1]
    if SMALL_SOT.search(name):
        return lib
    if TAB_IN_THE_MIDDLE.search(name):
        if name == "SOT-223" or re.search(r"TabPin[^2]", name):
            raise ValueError(f"{word} on {name}: the tab, which is the {'drain' if 'MOS' in word else 'collector'}, doesn't have number 2 "
                             f"there, so it would be joined to nothing or to the wrong net; take the footprint whose name ends in _TabPin2")
        return lib.replace("_GSD", "_GDS").replace("_BEC", "_BCE")
    kind = lib.split(":")[1].rsplit("_", 1)[0]
    raise ValueError(f"{word} on {name}: which pin is which differs from part to part there; give the part's own symbol, "
                     f"or {lib.split(':')[0]}:{kind}_ and its pins' letters in order")


def _no_pad(ref: str, part: tuple, pins: _Pins, stack: dict, project_dir: Path | None) -> str:
    """What to say when a pin on a net has no pad on the part's footprint, as the lettered pins of Device:Q_NMOS (G, D, S)
    on SOT-23's 1, 2, 3: the net would end in the drawing and nothing on the board would be joined. '' when all have."""
    lib, _, full, _ = part
    if ":" not in full:             # a source of a simulation has no footprint
        return ""
    flib, fname = full.split(":", 1)
    text = read_text((resolve_fp_lib(flib, project_dir) / f"{fname}.kicad_mod"))
    pads = set(re.findall(r'\(pad\s+"?([^"\s)]+)"?\s', text))
    lost = [n for q, net in pins.used.items() if net for r, _, n in [q.partition(".")]
            if r == ref and not pads & {m for x in (n, *stack.get(n, ())) for m in _one_by_one(x)}]
    if not lost or not pads:
        return ""
    return (f"{ref}: {lib} pin {', '.join(sorted(lost))} has no pad on {full} (pads: {', '.join(sorted(pads)[:8])}"
            f"{', ...' if len(pads) > 8 else ''}): give the symbol or the footprint whose numbers match")


def _near_footprints(name: str, lib: str | None = None) -> str:
    from ..pcb.board import near_footprints
    near = near_footprints(name, lib)
    return f" (near: {', '.join(near)})" if near else ""


class _Pins:
    """The pins of a netlist's parts: what 'REF.pin' means, and which are spoken for."""

    def __init__(self, parts, pins_of, types, stack, errs):
        self.parts, self.pins_of, self.types, self.stack, self.errs = parts, pins_of, types, stack, errs
        self.used: dict[str, str | None] = {}
        self.low: dict[str, str] = {}       # pin -> the name it was given, for active-low pins written without a bar
        self.other = {ref: _spellings(self._names(ref)) for ref in pins_of}
        self.name_of = {ref: {n: _plain(k) for k in self._names(ref) for n in ps[k]} for ref, ps in pins_of.items()}

    def _names(self, ref) -> list[str]:
        """The part's pin names; its other keys are pin numbers, each standing for itself."""
        return [k for k, ns in self.pins_of[ref].items() if ns != [k]]

    def _split(self, p, where) -> tuple[str, str] | None:
        """(part, pin) of a REF.pin that can be looked up, or None once the error is noted."""
        ref, dot, x = p.partition(".")
        if not dot:
            self.errs.append(f"{where}: {p!r} is not REF.pin")
        elif ref not in self.parts:
            self.errs.append(f"{where}: no part {ref}")
        elif ref in self.pins_of:
            return ref, x
        return None

    def find(self, p, where) -> list[str] | None:
        """REF.number of every pin p means; None when it means none (the error is noted, unless the part's own
        symbol error already says it)."""
        got = self._split(p, where)
        if not got:
            return None
        ref, x = got
        pins, meant = self.pins_of[ref], self.other[ref].get(_plain(x).upper(), [])
        if x not in pins and len(meant) == 1:
            x = meant[0]
            if x.startswith("~{") and "~" not in got[1] and not x.endswith(got[1]):
                self.low[f"{ref}.{pins[x][0]}"] = got[1]
        if x in pins:
            return [f"{ref}.{n}" for n in pins[x]]
        if meant:
            say = f"could be {' or '.join(f'{_plain(k)} (pin {pins[k][0]})' for k in meant)}: give the number"
        else:
            say = self._near(ref, x)
        self.errs.append(f"{where}: {ref} has no pin {x!r}; {say}")
        return None

    def _near(self, ref, x) -> str:
        from ..sch.schematic import near_names
        names = sorted(set(self.name_of[ref].values()))
        near = near_names(x, names) or [n for n in names if n.upper().startswith(x.upper()[:2])][:4]
        if not near and len(names) <= 16:
            near = names
        return f"try {', '.join(near)} (of {len(names)})" if near else f"its pins are {self._list(ref, self._numbers(ref))}"

    def _numbers(self, ref) -> list[str]:
        return sorted({n for v in self.pins_of[ref].values() for n in v},
                      key=lambda n: [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|\D+", n)])

    def _list(self, ref, numbers) -> str:
        """'3 GPIO1, 4 GPIO2'."""
        return ", ".join(f"{n} {self.name_of[ref][n]}".strip() if n in self.name_of[ref] else n for n in numbers)

    def use(self, q, net):
        """Mark a pin, and the pins stacked with it (wiring one wires them all)."""
        ref, n = q.split(".", 1)
        for m in self.stack[ref].get(n, [n]):
            self.used[f"{ref}.{m}"] = net

    def left(self, ref) -> list[str]:
        return [n for n in self._numbers(ref) if f"{ref}.{n}" not in self.used]

    def rest(self, p) -> list[str] | None:
        """The pins still free that a 'REF.GPIO*' or 'REF.*' no-connect covers, supply pins aside: a supply pin
        left open is a fault, so it stays an error until it is named. None when the pattern fits no pin at all."""
        got = self._split(p, "NC")
        if not got:
            return None
        ref, pat = got[0], fnmatch.translate(_plain(got[1]).upper())
        fits = [n for n in self._numbers(ref) if any(re.match(pat, t) for t in (n, self.name_of[ref].get(n, "").upper()))]
        if not fits:
            self.errs.append(f"NC: {ref} has no pin like {got[1]!r}; {self._near(ref, got[1].replace('*', ''))}")
            return None
        free = set(self.left(ref))
        return [f"{ref}.{n}" for n in fits if n in free and not self._supply(ref, n)]

    def _supply(self, ref, n) -> bool:
        """A pin that feeds or grounds the part, by its type or its name, or by those of a pin stacked with it."""
        return any(self.types[ref].get(m) in ("power_in", "power_out") or
                   any(SUPPLY_PIN.match(h.strip()) for h in self.name_of[ref].get(m, "").split("/"))
                   for m in self.stack[ref].get(n, [n])) and self.types[ref].get(n) != "no_connect"


def _resolve_near(fields: dict, pins: _Pins, errs: list[str]) -> None:
    """Each part's NEAR field, as "REF" or "REF.pin", becomes "REF.number" of a pin that is on a net with the part."""
    for ref, fs in fields.items():
        key = next((k for k in fs if k.lower() == NEAR.lower()), None)
        if key is None or ref not in pins.name_of:
            continue
        said = fs.pop(key)
        other = said.split(".", 1)[0]
        if other not in pins.name_of or other == ref:
            errs.append(f"{ref}: NEAR={said}: no other part {other}")
            continue
        mine = {pins.used.get(f"{ref}.{n}") for n in pins._numbers(ref)} - {None}
        there = pins.find(said, f"{ref} NEAR") if "." in said else [f"{other}.{n}" for n in pins._numbers(other)]
        joined = [q for q in there or [] if pins.used.get(q) in mine]
        if joined:
            fs[NEAR] = min(joined, key=lambda q: bool(GROUND.match(pins.used[q])))
        elif there:
            errs.append(f"{ref}: NEAR={said}: no net of {ref} is on it")


def check(d: dict, project_dir: Path | None = None) -> tuple[dict, list[str]]:
    """Resolve aliases and pins. Returns (resolved, errors): resolved = parts with full ids, pins per
    ref, nets as REF.number lists."""
    errs, parts, pins_of, units, types, stack = [], {}, {}, {}, {}, {}
    for ref, (sym, value, fp, sheet) in d["parts"].items():
        lib = SYM.get(sym, sym)
        if ":" not in lib:
            from ..sch.schematic import near_symbols
            near = near_symbols(sym)
            errs.append(f"{ref}: symbol {sym!r} is not an alias or Lib:Name"
                        + (f" (near: {', '.join(near)})" if near else ""))
            continue
        try:
            if sym in ("NMOS", "PMOS", "NPN", "PNP"):
                lib = _transistor(sym, FP.get(fp, fp))
            pins_of[ref], units[ref], types[ref], stack[ref] = _symbol_pins(lib, project_dir)
        except (KeyError, FileNotFoundError, ValueError) as e:
            errs.append(f"{ref}: {e.args[0] if e.args else e}")
            continue
        try:
            parts[ref] = (lib, value, _footprint(fp, lib, project_dir), sheet)
        except ValueError as e:
            errs.append(f"{ref}: {e}")
    pins = _Pins(d["parts"], pins_of, types, stack, errs)
    nets = {}
    for name, ps in d["nets"].items():
        out, whole = [], True
        for p in ps:
            found = pins.find(p, name)
            whole &= found is not None
            for q in found or []:
                if q in pins.used and pins.used[q] != name:
                    errs.append(f"{q} on {pins.used[q]} and {name}")
                elif q not in pins.used:
                    pins.use(q, name)
                    out.append(q)
        if len(out) < 2 and whole:  # with a pin already reported above, the count says nothing new
            errs.append(f"net {name}: {len(out)} pin")
        nets[name] = out
    nc = []
    for p in sorted(d["nc"], key=lambda p: "*" in p):   # pins named one by one first, then what is left over
        for q in (pins.rest(p) if "*" in p else pins.find(p, "NC")) or []:
            if pins.used.get(q):
                errs.append(f"{q} NC but on {pins.used[q]}")
            elif q not in pins.used:
                pins.use(q, None)
                nc.append(q)
    for ref in pins_of:
        if SYM.get(d["parts"][ref][0], d["parts"][ref][0]).startswith("Mechanical:"):
            continue
        for n in pins.left(ref):    # a pin the symbol itself calls 'no connect' needs no word from the user
            if types[ref].get(n) == "no_connect" and f"{ref}.{n}" not in pins.used:
                pins.use(f"{ref}.{n}", None)
                nc.append(f"{ref}.{n}")
        left = pins.left(ref)
        if left:
            errs.append(f"{ref}: unconnected {pins._list(ref, left)} (net or NC; 'NC: {ref}.*' for all but supplies)")
    errs += filter(None, (_no_pad(ref, part, pins, stack.get(ref, {}), project_dir) for ref, part in parts.items()))
    _resolve_near(d["fields"], pins, errs)
    from ..checks.design_check import load_intent
    named = {r: {"pins": {n: {"name": x} for n, x in (pins.name_of.get(r) or {}).items()}} for r in d["parts"]}
    try:                        # intent.json is what the checks read: refuse now what they would refuse later
        load_intent(d.get("intent") or {}, "", known=(named, nets))
    except (KeyError, TypeError, ValueError) as e:
        errs.append(f"intent: {e.args[0] if e.args else e}".replace("intent: intent: ", "intent: "))
    stacked = {f"{ref}.{n}": [f"{ref}.{m}" for m in ms] for ref, st in stack.items() for n, ms in st.items() if len(ms) > 1}
    return {"parts": parts, "nets": nets, "nc": nc, "units": units, "types": types, "stacked": stacked,
            "active_low": [f"{q} ({_plain(pins.name_of[q.split('.')[0]].get(q.split('.')[1], ''))})" for q in sorted(pins.low)]}, errs


@mcp.tool()
def design_from_netlist(directory: str, name: str, netlist: str | dict, pcb: bool = True,
                        check_only: bool = False, pwr_flags: bool = True) -> dict:
    """Whole design from a compact netlist, text with one statement a line ('#' starts a comment):
      U1 MCU_ST_STM32F1:STM32F103C8Tx STM32F103C8T6 - LCSC=C8734   REF symbol value footprint [NAME=value ...]
      C2 C "100n 50V" 0603 NEAR=U1.VDDA   the pin it belongs at (or NEAR=U1); say it for a cap on a rail of many chips
      R1-R4 R 10k 0603            a range of refs; footprint - (or none) = the symbol's own
      C1 C "100n 50V" 0603        quotes round a value with spaces
      GND: U1.VSS C1.2 J1.4       net: pins by number or name (a name takes every pin of that name)
      +3V3~GND: C1 C2             two-pin parts: pin 1 to the first net, pin 2 to the second
      NC: U1.PC13 U1.PA* U2.*     no connects; * takes the pins left over, never a supply pin
      @power                      the parts below go on sheet "power" (none: one flat sheet)
      intent {"rails": {"+5V": 5}, "loads": {"+5V": 0.5}}     one line of JSON (check.board's help says what)
    or {"parts": {ref: [sym, value, fp?, sheet?]}, "nets": {...}, "nc": [...], "intent": {...},
        "fields": {ref: {name: value}}}. Fields (LCSC=C8734, MPN=...) go on the symbol and travel to the board.
    Aliases: symbols R C CP L FB D DS DZ TVS LED Y Y4 F SW TP NMOS PMOS NPN PNP MH; footprints 0402..2512
    (by symbol kind), SOT23(-5/-6) SOT223 TO263-5 SOIC8 SMA SMB SMC SOD123 SOD323 X3225 MH3 TP1, or Lib:Name.
    Pin names in any case, overbars and subscripts left out, one half of a slashed name will do. Nets named like GND / +3V3 / VCC* become power symbols.
    Validates everything first and fails with every error (one line each) before writing a file;
    check_only=True stops there. directory: empty, new, or a project create.project made there with
    nothing placed yet (its create.symbol / create.footprint libraries are used); a failed build leaves
    it as it was. pwr_flags: a PWR_FLAG on each power net no power-output pin drives. Builds
    <directory>/<name>.kicad_pro with one sub-sheet per @sheet
    (flat if none), auto-laid-out sheets, intent.json, ERC, and (pcb=True) the synced board.
    Returns {ok, parts, nets, sheets, erc:{e,w}, pcb:{added, nets}} - terse by design."""
    d = parse(netlist)
    out = Path(directory)
    res, errs = check(d, out)
    why = _not_fillable(out, name)
    if errs:
        errs += [why] if why else []
        raise ValueError(f"{len(errs)} errors: " + " | ".join(errs))
    if why:
        raise FileExistsError(why)
    if check_only:
        return {"ok": 1, "parts": len(res["parts"]), "nets": len(res["nets"]), **_active_low(res)}
    before = {q: q.read_bytes() if q.is_file() else None for q in out.rglob("*")} if out.exists() else None
    try:
        return _build(out, name, d, res, pcb, pwr_flags)
    except BaseException:
        _restore(out, before)
        raise


def _active_low(res: dict) -> dict:
    """The pins written without the bar KiCad draws over them: a low level does what the name says."""
    return {"active_low": res["active_low"]} if res["active_low"] else {}


_KEEP = ("sym-lib-table", "fp-lib-table", "fp-info-cache")   # besides *.kicad_sym, *.pretty


def _not_fillable(out: Path, name: str) -> str | None:
    """Why <name> can't be built in out, or None. An empty or missing folder is fine, and so is one
    holding only what create.project / create.symbol / create.footprint made: project <name> with
    nothing placed yet, its libraries and library tables."""
    if not out.exists():
        return None
    if not out.is_dir():
        return f"{out} is a file, not a folder"
    own = {f"{name}{e}" for e in (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_prl")}
    other = sorted(q.name for q in out.iterdir() if q.name not in own and q.name not in _KEEP
                   and not (q.suffix == ".kicad_sym" and q.is_file()) and not (q.suffix == ".pretty" and q.is_dir()))
    hint = (f": {out} must be empty or hold only project {name!r} as create.project made it (nothing placed), "
            f"plus its libraries; use a new folder, or name={name!r} must match the project there")
    sch, pcb = out / f"{name}.kicad_sch", out / f"{name}.kicad_pcb"
    if (out / f"{name}.kicad_pro").exists():
        if not (sch.exists() and pcb.exists()):
            return f"project {name} in {out} lacks its .kicad_sch or .kicad_pcb" + hint
        if re.search(r"\((lib_id|sheet)\s", read_text(sch)):
            return f"{sch.name} already has symbols or sheets" + hint
        if re.search(r"\(footprint\s", pcb.read_text(encoding="utf-8")):
            return f"{pcb.name} already has footprints" + hint
    elif sch.exists() or pcb.exists():
        return f"{out} has {name}.kicad_sch/.kicad_pcb but no {name}.kicad_pro" + hint
    return f"{out} already holds {', '.join(other[:6])}" + hint if other else None


def _restore(out: Path, before: dict | None):
    """Undo a failed build: remove what it added, put back the bytes of what it changed."""
    import shutil
    if before is None:
        shutil.rmtree(out, ignore_errors=True)
        return
    for q in sorted(out.rglob("*"), key=lambda q: len(q.parts), reverse=True):
        if q not in before:
            q.rmdir() if q.is_dir() else q.unlink()
    for q, data in before.items():
        if data is not None and (not q.exists() or q.read_bytes() != data):
            write_bytes(q, data)


def _draw(sheets: dict[str, dict]) -> dict:
    """Draw every sheet; {sheet: paper}. The sheets don't depend on each other, and a big one takes minutes: they are
    drawn side by side, each in a process of its own, when there is more than one worth a process."""
    big = sum(v["parts"] >= OWN_PROCESS for v in sheets.values())
    specs = [{"worker": "kicad_mcp.design.netlist_design:draw_sheet", "name": str(i), **v} for i, v in enumerate(sheets.values())]
    if big > 1:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="boardman-sheets-") as tmp:
            # the longest first, so that none is left alone at the end
            order = sorted(range(len(specs)), key=lambda i: -specs[i]["parts"])
            got = run_all([specs[i] for i in order], min(len(specs), os.cpu_count() or 2), Path(tmp))
        done = dict(zip(order, got))
        for i, s in enumerate(sheets):
            if "error" in done[i]:
                raise ValueError(f"sheet {s}: {done[i]['error']}")
        _number_power(v["path"] for v in sheets.values())
        return {s: done[i]["paper"] for i, s in enumerate(sheets)}
    return {s: draw_sheet(spec)["paper"] for s, spec in zip(sheets, specs)}


def _number_power(paths) -> None:
    """Sheets drawn apart each count their power symbols (#PWR01) from the first: number them through the design."""
    n = 0
    for path in paths:
        text = read_text(Path(path))
        new: dict = {}
        for r in re.findall(r'"Reference" "(#PWR\d+)"', text):
            if r not in new:
                n += 1
                new[r] = f"#PWR0{n}"
        write_text(path, re.sub(r'"(#PWR\d+)"', lambda m: f'"{new.get(m[1], m[1])}"', text))


def draw_sheet(spec: dict) -> dict:
    """One sheet of a design whose parts stand on it anyhow: its labels to other sheets, the layout, the nets' names."""
    from ..sch import sch_autoplace
    from ..sch import schematic as SC
    path, every = spec["path"], spec["nets"]
    ports = spec["ports"] if isinstance(spec["ports"], dict) else {n: ["global", "bidirectional"] for n in spec["ports"]}
    named = spec.get("named", list(every))      # a net the design gives no name keeps none
    for n in every:
        if n in ports:
            SC.label_pin(path, every[n][0], n, kind=ports[n][0])
    if any(shape != "bidirectional" for _, shape in ports.values()):
        s = SC.Sch(path)
        s.text = re.sub(r'(\((?:global|hierarchical)_label "([^"]*)"\s*\(shape )bidirectional\)',
                        lambda m: f"{m[1]}{ports.get(m[2], ['', 'bidirectional'])[1]})", s.text)
        s.save()
    nets = {n: ps for n, ps in every.items() if len(ps) > 1}
    lone = {n: ps[0] for n, ps in every.items() if len(ps) == 1 and n not in ports and n in named}
    r = sch_autoplace.lay_out(path, nets, spec["power"], spec["nc"], names=named, lone=lone, flags=spec.get("flags", ()),
                              rail_symbols=spec.get("rail_symbols"), ways_out=spec.get("ways_out", ()))
    return {"paper": r.get("paper")}


def _build(out: Path, name: str, d: dict, res: dict, pcb: bool, pwr_flags: bool) -> dict:
    from ..sch import hierarchy
    from . import project
    from ..sch import schematic as SC
    from ..checks.cli_tools import run_erc
    if not (out / f"{name}.kicad_pro").exists():
        project.create_project(str(out), name)
    root = out / f"{name}.kicad_sch"
    sheets = list(dict.fromkeys(s for *_, s in res["parts"].values()))
    flat = sheets == ["main"]
    files = {}
    for i, s in enumerate(sheets):
        if flat:
            files[s] = root
        else:
            hierarchy.add_sheet(str(root), s, x_mm=30 + 45 * (i % 4), y_mm=40 + 40 * (i // 4),
                                width_mm=35.56, height_mm=25.4)
            files[s] = out / f"{s}.kicad_sch"
    count = defaultdict(int)
    for ref, (lib, value, fp, sheet) in res["parts"].items():
        k = count[sheet]
        count[sheet] += 1
        x, y = 30 + (k % 8) * 30, 30 + (k // 8) * 30
        SC.add_symbol(str(files[sheet]), lib, x, y, value=value, ref=ref, footprint=fp)
        for fk, fv in d["fields"].get(ref, {}).items():
            SC.set_symbol_field(str(files[sheet]), ref, fk, fv)
        for u in res["units"][ref][1:]:
            SC.add_symbol(str(files[sheet]), lib, x + 12 * u, y, ref=ref, unit=u)
    sheet_of = {ref: v[3] for ref, v in res["parts"].items()}
    per = {s: {"nets": defaultdict(list), "power": defaultdict(list), "nc": []} for s in sheets}
    for n, ps in res["nets"].items():
        pw = _power_symbol(n, out)
        for q in ps:
            (per[sheet_of[q.split(".")[0]]]["power" if pw else "nets"])[n].append(q)
    for q in res["nc"]:
        per[sheet_of[q.split(".")[0]]]["nc"].append(q)
    spans = defaultdict(set)
    for s, v in per.items():
        for n in v["nets"]:
            spans[n].add(s)
    flags, fed_at = [], defaultdict(list)
    type_of = lambda q: res["types"][q.split(".")[0]].get(q.split(".", 1)[1])  # noqa: E731

    def fed(ps) -> bool:
        """Current can come in on this net by something drawn there (a connector, a coil, a diode, a switch), or it is a
        supply a chip makes inside itself: only supply pins and capacitors. Any other is left to ERC to complain about."""
        return any(source(q) for q in ps) or inner(ps)

    def source(q) -> bool:
        ref = q.split(".")[0]
        lib = res["parts"][ref][0]
        if lib == "Device:R":       # a resistor feeds the net if its other end is a rail or comes from outside
            return any(n for n, ps in res["nets"].items() if q not in ps and any(p.split(".")[0] == ref for p in ps) and (
                POWER.match(n) or any(SOURCES.match(res["parts"][p.split(".")[0]][0]) for p in ps)))
        return SOURCES.match(lib) is not None

    def inner(ps) -> bool:
        return all(type_of(q) == "power_in" or res["parts"][q.split(".")[0]][0] in FLAG_PREFER for q in ps)
    if pwr_flags:  # a power net with no power-output pin on it gets one PWR_FLAG (ERC: input power not driven)
        for n, ps in res["nets"].items():
            types = {type_of(q) for q in ps}
            if "power_out" not in types and (GROUND.match(n) or POWER.match(n) or "power_in" in types and fed(ps)):
                # a flag hangs off a lone two-pin part's end (caps first) - connector pins sit a pitch apart
                kind = lambda q: (0 if res["parts"][q.split(".")[0]][0] in FLAG_PREFER else
                                  1 if len(res["types"][q.split(".")[0]]) == 2 else 2, q)
                q = min(ps, key=kind)
                fed_at[sheet_of[q.split(".")[0]]].append(q)
                flags.append(n)
    lay = _draw({s: {"path": str(files[s]), "nets": dict(per[s]["nets"]), "power": dict(per[s]["power"]), "nc": per[s]["nc"], "flags": fed_at[s],
                                "ports": sorted(n for n in per[s]["nets"] if len(spans[n]) > 1),
                                "parts": sum(1 for v in sheet_of.values() if v == s)} for s in sheets})
    if d["intent"]:
        write_text(out / "intent.json", json.dumps(d["intent"], indent=1))
    erc = run_erc(str(root))
    rep = json.loads(Path(erc["report"]).read_text(encoding="utf-8"))
    viol = [v for sh in rep.get("sheets", []) for v in sh.get("violations", [])]
    errs_ = [v for v in viol if v.get("severity") == "error"]
    result = {"ok": 1, "parts": len(res["parts"]), "nets": len(res["nets"]), "sheets": lay,
              "erc": {"e": len(errs_), "w": len(viol) - len(errs_),
                      "types": sorted({v.get("type") for v in viol}),
                      **({"errors": [f"{v.get('description')}: " + "; ".join(i.get("description", "") for i in v.get("items", []))
                                     for v in errs_]} if errs_ else {})},
              "flags": flags, "sch": str(root), **_active_low(res)}
    # a flag tells ERC that a net is fed. Where only supply pins and capacitors hang on it, nothing drawn feeds it.
    unfed = [n for n in flags if not GROUND.match(n) and (inner(res["nets"][n]) or not fed(res["nets"][n]))]
    if unfed:
        result["note"] = (f"{', '.join(unfed)}: nothing drawn there feeds it. Right for a supply a chip makes inside "
                          "itself (its pin wants just a capacitor), a missing source for any other")
    if pcb:
        from .sync import sync_pcb_from_schematic
        sy = sync_pcb_from_schematic(str(root))
        result["pcb"] = {"added": len(sy.get("added", [])), "nets": sy.get("nets"),
                         "no_fp": sy.get("symbols_without_footprint"),
                         **{k: sy[k] for k in ("footprint_not_found", "pins_without_pad", "pads_without_pin") if k in sy}}
    return result
