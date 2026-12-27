"""Check a schematic's DC voltages: ngspice (through simulate.py's worker) computes every net, then
plain rules judge them. SPICE only gives numbers; these rules say which numbers can not be right.

- Rails come from the power nets' names (+3V3, +5V, +12V, -5V, +1V8, +3.3V) or rails={...}; a rail
  already driven by a simulation source is left alone. So a plain schematic needs no sources.
- A fuse or a ferrite bead is a closed one, SHORT_OHM, and what it joins to a rail has the rail's voltage. A push-to-make button is open, as nobody presses it. Both
  are listed in assumed_models. Other parts without a SPICE model (most ICs,
  transistors, zeners, Schottky diodes, connectors) are left out of the simulation. Any net one of them could
  set (every pin but an input or a supply input: a drain, a zener's cathode, an output), what that net reaches
  through other parts, and one with no DC path to ground or a rail, can not be computed: it is reported in
  'unknown', never as 0 V and never as a violation. An expect on such a net is not checked, so not passed.
- The values of resistors, capacitors and inductors are read as drawn, by simulate.read_value; a part whose
  Value can't be read is left out like one with no model. Parts marked do-not-populate are not there.
- Checks: 'expected' (a net outside the range given in expect), 'above_supply' / 'below_ground' (an
  IC pin more than margin_v past the chip's own supply or ground pins: the usual absolute maximum),
  'no_supply' (a chip whose supply pin sits at 0 V), 'open_supply' (a fitted chip's supply or ground pin wired to
  nothing; one marked no-connect fails too when it is a VDD, VCC, VSS or GND, else it is a warning), 'cap_voltage' (over the cap's rating from its
  Value like '100n 16V' or a Voltage field: a violation; above 80 %: a warning), 'resistor_power'
  (V^2/R over the rating of its footprint size: a violation; above 50 %: a warning),
  'output_grounded' (a regulator's output pin on its own ground net), 'pulled_above' (a warning: resistors pull a chip's pin past
  its supply when nothing drives it; whether it takes that is its datasheet's to say),
  'sim_value_mismatch' (a resistor ngspice was given a value other than its drawn Value: the numbers are
  for another circuit; a warning when the part has its own Sim.* fields).
- Values are read as drawn (SI: '1M' is 1 MΩ, '10 k' is 10 kΩ), not as SPICE tokens (where M is milli).
"""
from __future__ import annotations

import itertools
import math
import re
import tempfile
from pathlib import Path

from ..answer import near
from ..kicad import sexpr as S
from . import simulate as SIM
from ..app import cli, mcp
from .verdict import verdict

_DRIVES = {"output", "power_out", "tri_state", "bidirectional", "open_collector", "open_emitter"}
_NO_EFFECT = {"input", "power_in", "no_connect"}   # pins that don't set their net's DC voltage
_DIODE = re.compile(r"Device:D(_|$)|Diode:")
_TWO_WAY = re.compile(r"zener|tvs", re.I)          # a diode that also conducts backwards, past its voltage
SHORT_OHM = 0.01                                   # a closed fuse, a ferrite bead's winding
_DC_OPEN = re.compile(r"Device:(C(_|P|$)|Crystal|Resonator)")
# push-to-make buttons, nobody pressing. Not SW_Push_Dual: two of its four pins are one contact, always joined
_AT_REST_OPEN = re.compile(r"Switch:SW_Push(_45deg|_Shielded)?$")
_R_PKG_W = {"0201": 0.05, "0402": 1 / 16, "0603": 0.1, "0805": 0.125, "1206": 0.25, "1210": 0.5,
            "2010": 0.75, "2512": 1.0}
_RATING = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*V(?:DC)?(?![\w])", re.I)


CONNECTOR_REF = re.compile(r"(J|P|CN|CON|USB)\d")   # a connector's reference: J1, P2, CN3, USB1


def _rail_volts(name: str) -> float | None:
    """+3V3 -> 3.3, +5V -> 5, -12V -> -12, +1V8 -> 1.8, +3.3V -> 3.3; anything else None."""
    n = name.lstrip("/")
    m = re.fullmatch(r"([+-]?)(\d+)V(\d+)", n, re.I)
    if m:
        v = float(f"{m.group(2)}.{m.group(3)}")
    else:
        m = re.fullmatch(r"([+-]?)(\d+(?:\.\d+)?)V", n, re.I)
        if not m:
            return None
        v = float(m.group(2))
    return -v if m.group(1) == "-" else v


def _finite(v, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{what} must be a finite number, got {v!r}")
    return float(v)


def _range(spec, net: str) -> tuple[float, float]:
    """3.3 (±1 %), [lo, hi], '3.3±5%', '3.3+-0.1', '3.3' -> (lo, hi)."""
    if isinstance(spec, (list, tuple)):
        if len(spec) != 2:
            raise ValueError(f"expect[{net!r}]: give [min, max], got {spec!r}")
        lo, hi = (_finite(v, f"expect[{net!r}]") for v in spec)
        if lo > hi:
            raise ValueError(f"expect[{net!r}]: min {lo} is above max {hi}")
        return lo, hi
    if isinstance(spec, str):
        m = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*(?:(?:±|\+/?-)\s*(\d+(?:\.\d+)?)\s*(%?))?\s*V?\s*",
                         spec, re.I)
        if not m:
            raise ValueError(f"expect[{net!r}]: {spec!r} is not like '3.3', '3.3±5%' or '3.3+-0.1'")
        v = float(m.group(1))
        tol = float(m.group(2)) if m.group(2) else 1.0
        d = abs(v) * tol / 100 if (m.group(3) or not m.group(2)) else tol
        return v - d, v + d
    v = _finite(spec, f"expect[{net!r}]")
    return v - abs(v) * 0.01, v + abs(v) * 0.01


def _kicad_netlist(schematic_path: str, work: Path):
    """Parts {ref: {value, footprint, fields}} and nets {name: [(ref, pin, type)]} from kicad-cli."""
    from ..sch.hierarchy import project_root
    out = work / "net.net"
    cli("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(project_root(schematic_path)))
    tree = S.parse(out.read_text(encoding="utf-8"))
    parts = {}
    for c in S.walk(S.first(tree, "components"), "comp"):
        f = {S.first(x, "name")[1]: (x[2] if len(x) > 2 else "")
             for x in S.walk(S.first(c, "fields") or [], "field") if S.first(x, "name")}
        ls = S.first(c, "libsource")
        parts[S.first(c, "ref")[1]] = {"lib": f"{S.first(ls, 'lib')[1]}:{S.first(ls, 'part')[1]}"
                                       if ls and S.first(ls, "lib") and S.first(ls, "part") else "",
                                       "value": S.first(c, "value")[1] if S.first(c, "value") else "",
                                       "footprint": S.first(c, "footprint")[1] if S.first(c, "footprint") else "",
                                       "fields": f, "description": (S.first(ls, "description") or ["", ""])[1] if ls else "",
                                       "dnp": any(S.first(x, "name") and S.first(x, "name")[1] == "dnp"
                                                  for x in S.walk(c, "property"))}
    nets = {}
    for n in S.walk(S.first(tree, "nets"), "net"):
        nets[S.first(n, "name")[1]] = [(S.first(nd, "ref")[1], S.first(nd, "pin")[1],
                                        S.first(nd, "pintype")[1] if S.first(nd, "pintype") else "")
                                       for nd in S.find(n, "node")]
        for nd in S.find(n, "node"):  # pin names (A, K, ...) per part, for pins SPICE needs in order
            fn = S.first(nd, "pinfunction")
            r = S.first(nd, "ref")[1]
            if r in parts:  # every pin: its name, electrical type and net (for the signal checks)
                pt = S.first(nd, "pintype")
                pin = str(S.first(nd, "pin")[1])
                parts[r].setdefault("pins", {})[pin] = {  # KiCad writes a shared name as NAME_<pin>
                    "name": re.sub(rf"_{re.escape(pin)}$", "", str(fn[1])) if fn else "",
                    "type": str(pt[1]).split("+")[0] if pt else "",
                    "net": S.first(n, "name")[1].lstrip("/")}
            if fn and S.first(nd, "ref")[1] in parts:
                parts[S.first(nd, "ref")[1]].setdefault("pinfn", {})[re.sub(r"_\d+$", "", str(fn[1])).upper()] = S.first(n, "name")[1]
    return parts, nets


def _power_names(schematic_path: str) -> set:
    """Values of the power symbols on every sheet of the project (their net names)."""
    from ..sch.hierarchy import project_root
    names = set()
    for f in Path(project_root(schematic_path)).parent.glob("*.kicad_sch"):
        text = f.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'\(lib_id "power:[^"]*"\).*?\(property "Value" "([^"]*)"', text, re.S):
            names.add(m.group(1))
    return names - {"PWR_FLAG"}


def _mos_nodes(t: list[str], models: set) -> int:
    """How many nodes the MOSFET line t has: 'M1 d g s b MODEL' has 4, ngspice's VDMOS 'M1 d g s MODEL' 3. The
    model's name tells; where no .model line has it, the number of words before the parameters does."""
    if len(t) > 5 and t[5].lower() in models:
        return 4
    if len(t) > 4 and t[4].lower() in models:
        return 3
    words = [x for x in re.sub(r"\s*=\s*", "=", " ".join(t)).split() if "=" not in x and x.lower() not in ("off", "thermal")]
    return 4 if len(words) > 5 else 3


def _elements(lines: list[str]):
    """(name, kind, nodes, value) per element line of a SPICE netlist (enough for a DC-path graph)."""
    out = []
    models = {t[1].lower() for t in (ln.split() for ln in lines) if len(t) > 1 and t[0].lower() == ".model"}
    for ln in lines:
        t = ln.split()
        if not t or ln.lstrip().startswith(("*", ".", "+")):
            continue
        k = t[0][0].upper()
        n = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "B": 2, "F": 2, "H": 2, "Q": 3, "J": 3,
             "M": 4, "E": 4, "G": 4, "S": 4, "W": 2, "K": 0}.get(k)
        if k == "X":
            nodes = [x for x in t[1:-1] if "=" not in x]
            out.append((t[0], k, nodes, t[-1]))
        elif n is not None:
            n = _mos_nodes(t, models) if k == "M" else n
            out.append((t[0], k, t[1:1 + n], t[1 + n] if len(t) > 1 + n else ""))
    return out


def _ref(name: str, parts: dict) -> str:
    """The part an element is: kicad-cli puts the SPICE letter before a reference that has another (XU1, VBT1)."""
    return name if name in parts else name[1:] if name[1:] in parts else name


def _cap_rating(info: dict) -> float | None:
    """The volts a capacitor is rated for, from its Value ('100n 16V') or a Voltage field."""
    src = " ".join([info["value"]] + [str(v) for k, v in info["fields"].items()
                                      if k.lower() in ("voltage", "rating", "voltage rating", "v")])
    m = _RATING.search(src)
    return float(m.group(1)) if m else None


_REGULATOR = re.compile(r"(Regulator_\w+|Converter_DCDC):")
_OUTPUT_PIN = re.compile(r"V?OUT\d*|VO\d*")
_SERIES = re.compile(r"Device:(R|L|D|Fuse|Polyfuse|FerriteBead)(_|$)|Diode:")      # by its KiCad symbol, not its reference
_USB_PIN = re.compile(r"CC[12]?|D\d?[+\-PMN]\d?|SBU[12]?|USB_?D\w*")
_NO_PART = re.compile(r":\w*(TestPoint|MountingHole|Fiducial|Logo)", re.I)      # a symbol nothing comes in by


# a whole pin name, with a number or a voltage behind it: GND_1, AVDD_3V3. Not 'VDD/NC' or 'VDD_USB', which some parts
# may leave open (TI DRV2605L pin 6, VDD/NC: "tied to VDD or left floating")
_MAIN_SUPPLY = re.compile(r"[ADP]?(V(DD|CC|SS|EE)(IO|A|D)?|GND[AD]?)\d*(_\d+(V\d*)?)?")


def _joined_inside(schematic_path: str) -> dict:
    """{lib id: [sets of pin numbers]} that a symbol says are joined inside the part (KiCad's jumper pin groups)."""
    from ..sch.hierarchy import project_root
    out: dict = {}
    for f in Path(project_root(schematic_path)).parent.glob("*.kicad_sch"):
        text = f.read_text(encoding="utf-8", errors="replace")
        if "(jumper_pin_groups" not in text:
            continue
        tree = S.parse(text)
        for sym in S.find(S.first(tree, "lib_symbols") or [], "symbol"):
            if groups := S.first(sym, "jumper_pin_groups"):
                out[str(sym[1])] = [{str(p) for p in g} for g in groups[1:] if isinstance(g, list)]
        for t in S.find(tree, "symbol"):        # KiCad's netlist names the library's symbol, not the sheet's drawing of it
            if S.first(t, "lib_name") and (g := out.get(str(S.first(t, "lib_name")[1]))):
                out.setdefault(str(S.first(t, "lib_id")[1]), g)
    return out


def open_supplies(schematic_path: str, parts: dict, knets: dict) -> tuple[list, list]:
    """(violations, warnings): supply and ground pins of fitted chips that are wired to nothing. A net with no other pin
    than supply pins of the same chip is nothing too, unless it is a power net or the pin's own name (a hidden pin)."""
    power, where, inside = _power_names(schematic_path), {}, _joined_inside(schematic_path)
    for full, pins in knets.items():
        for ref, pin, typ in pins:
            where.setdefault(ref, {}).setdefault(str(pin), []).append((full, typ))
    bad, marked = [], []
    for ref, pins in sorted(where.items()):
        info = parts.get(ref)
        if not info or ref.startswith("#") or info.get("dnp") or CONNECTOR_REF.match(ref) or info["lib"].startswith("Connector"):
            continue

        def loose(pin):
            for full, typ in pins[pin]:
                short, name = full.lstrip("/"), str(info["pins"].get(pin, {}).get("name", ""))
                alone = all(r == ref and t.split("+")[0] == "power_in" for r, _, t in knets[full])
                if not short.startswith("unconnected-") and (not alone or full in power or short in power or short == name
                                                             or _rail_volts(full) is not None):
                    return False
            return True
        for pin in sorted(pins):
            if pins[pin][0][1].split("+")[0] != "power_in" or not loose(pin):
                continue
            if any(pin in g and any(q in pins and not loose(q) for q in g - {pin}) for g in inside.get(info["lib"], ())):
                continue
            name = str(info["pins"].get(pin, {}).get("name", "")).strip("~{}")
            said = any("no_connect" in t for _, t in pins[pin])
            twin = any(q != pin and d.get("name", "").strip("~{}") == name and q in pins and not loose(q) for q, d in info["pins"].items())
            item = {"check": "open_supply", "part": ref, "pin": f"{ref}.{pin}", "why": f"{ref}'s supply pin {pin} ({name}) is wired to nothing"
                    + (", and marked no-connect" if said else "")}
            # a module's spare ground pins, and supplies a chip may do without, are left open on purpose
            if said and (not _MAIN_SUPPLY.fullmatch(name.upper()) or twin and "Module" in info["lib"].split(":")[0]):
                marked.append(item)
            else:
                bad.append(item)
    return bad, marked


def _is_coil(ref: str, info: dict) -> bool:
    return info["lib"].startswith("Device:L") and not info["lib"].startswith("Device:LED") or bool(re.match(r"L\d", ref))


def to_give(ends: list, parts: dict, known) -> str | None:
    """What the user can say of the nets a rated part sits on, when that settles it: the intent key of each regulator
    output or connector net these are, or join through series parts (not from a transistor's gate to its drain), whose
    voltage isn't known. None: only chips' pins and the like reach them. A USB connector's data and CC lines are not
    the user's to give. known(net) -> (lowest, highest) volts or None; net names without the leading '/'."""
    on: dict = {}
    for ref, info in parts.items():
        if not ref.startswith("#") and not info.get("dnp"):
            for pin, d in info.get("pins", {}).items():
                on.setdefault(d["net"], []).append((ref, pin, d))
    seen, todo, said = set(), [n for n in ends if known(n) is None], {}
    while todo:
        n = todo.pop(0)
        if n in seen:
            continue
        seen.add(n)
        for ref, pin, d in on.get(n, ()):
            info, name = parts[ref], str(d.get("name", "")).upper()
            if CONNECTOR_REF.match(ref) or info["lib"].startswith("Connector") and not _NO_PART.search(info["lib"]):
                if not ("USB" in info["lib"].upper() and _USB_PIN.fullmatch(name)):
                    said.setdefault(n, f"{n} is on connector pin {ref}.{pin}: give intent rails.{n}, its highest voltage, "
                                       f"or nets.{n} [lowest, highest]")
            elif _OUTPUT_PIN.fullmatch(name) and (_REGULATOR.match(info["lib"]) or d["type"] == "power_out"):
                # a switching regulator's pin: its output voltage is behind the inductor
                coil = next((r for r, *_ in on[n] if r != ref and len(parts[r]["pins"]) == 2 and _is_coil(r, parts[r])), None)
                out = n if coil is None else next((p["net"] for p in parts[coil]["pins"].values() if p["net"] != n), n)
                if out == n or out != "GND" and known(out) is None:
                    said.setdefault(out, f"{out} is the output of {ref}: give intent rails.{out}, its output voltage")
            elif _SERIES.match(info["lib"]) and len(info["pins"]) == 2:
                todo += [p["net"] for p in info["pins"].values() if known(p["net"]) is None and not p["net"].startswith("unconnected-")]
    return "; ".join(said.values()) or None


def move_apart(ends: list, rows: list, corners: list, ranged: set) -> str | None:
    """Why the largest drop across a part between these two nets need not occur: they follow different nets the user gave
    a range, whose voltages may well move together (a filter's input and output, two lines of one plug). None when the
    drop is known: one end holds still, or one range moves both. rows: [{net: (lowest, highest)}], one per corner."""
    def follows(n):
        if n in ranged:
            return {n}
        out = set()
        for (c1, r1), (c2, r2) in itertools.combinations(zip(corners, rows), 2):
            moved = [k for k in c1 if c1[k] != c2.get(k)]
            if len(moved) == 1 and moved[0] in ranged and n in r1 and n in r2 and abs(r1[n][0] - r2[n][0]) > 1e-3:
                out.add(moved[0])
        return out
    a, z = (follows(n) for n in ends)
    return f"{ends[0]} and {ends[1]} both move ({', '.join(sorted(a | z))} given a range), so the drop between them isn't known" \
        if a and z and len(a | z) > 1 else None


def _fed_by_board(parts, knets, names, elems, absent, sp, live: set, sensed: set, plug: set):
    """fed(net): can something on the board feed this connector net: a rail, an output, a chip's pin that may drive? Followed
    along what conducts: a resistor, coil, fuse or switch both ways, a diode from anode to cathode only (so one to ground or
    up to a rail feeds nothing, and one from a rail or another plug does), a transistor between its two power pins.
    sensed: nets the intent says are read (adc), where a microcontroller's pin drives nothing."""
    feeds, strong = {}, set()
    def link(x, y, both=True):
        if x != y:
            feeds.setdefault(x, set()).add(y)
            if both:
                feeds.setdefault(y, set()).add(x)
    for name, k, ns, _ in elems:
        if k == "D":
            link(ns[1], ns[0], bool(_TWO_WAY.search(parts.get(_ref(name, parts), {}).get("lib", ""))))
        elif k != "C":
            ns = [n for i, n in enumerate(ns) if k not in "MJ" or i != 1]        # not a gate
            for x, y in itertools.combinations(ns, 2):
                link(x, y)
    for ref in absent:
        info = parts[ref]
        lib, pins = info["lib"], [(str(d["name"]).upper(), d["type"], sp(names[d["net"]])) for d in info.get("pins", {}).values() if d["net"] in names]
        if CONNECTOR_REF.match(ref) or lib.startswith("Connector") or _NO_PART.search(lib):
            continue
        if _DIODE.match(lib):
            for (a, _, x), (b, _, y) in itertools.permutations(pins, 2):
                if _TWO_WAY.search(lib) or b.startswith("A") and not a.startswith("A") or a.startswith("K") and not b.startswith("K"):
                    link(x, y, False)
        elif re.match(r"Transistor_|Device:Q_", lib):
            for (_, _, x), (_, _, y) in itertools.combinations([p for p in pins if p[0] not in ("G", "B")], 2):
                link(x, y)
        elif all(typ == "passive" for _, typ, _ in pins) and not lib.startswith("Power_Protection:"):
            for (_, _, x), (_, _, y) in itertools.combinations(pins, 2):
                link(x, y)
        else:
            strong |= {x for _, typ, x in pins if typ not in _NO_EFFECT and not (typ == "bidirectional" and x in sensed)
                       and not (lib.startswith("Power_Protection:") and typ not in _DRIVES - {"bidirectional"})}

    def fed(net):
        start = sp(names[net])
        seen, todo = set(), [(start, False)]
        while todo:
            x, one_way = todo.pop()
            if x == "0" or (x, one_way) in seen:
                continue
            seen.add((x, one_way))
            if x in live or x in strong or one_way and x in plug and x != start:
                return True
            todo += [(y, one_way or x not in feeds.get(y, ())) for y in feeds.get(x, ())]
        return False
    return fed


def _not_its_dc(parts, names, unknown, held, adj, sp, kn) -> dict:
    """{net: why} of the nets whose DC solution is not the voltage they see: one behind an inductor that doesn't join two
    rails (a switch node, a boost's output), one a chip's pin drives through a capacitor (a voltage doubler), and what
    these join. held(net): a rail or ground."""
    out, todo = {}, []
    fitted = {r: i for r, i in parts.items() if not r.startswith("#") and not i.get("dnp") and len(i.get("pins", {})) == 2}
    pushed = {d["net"] for r, i in parts.items() if not i.get("dnp") and not CONNECTOR_REF.match(r) and re.match(r"(U|IC)\d", r)
              for d in i.get("pins", {}).values() if d["type"] in _DRIVES and d["type"] != "power_out"}
    for ref, info in sorted(fitted.items()):
        ends = [p["net"] for p in info["pins"].values()]
        for n, far in (ends, ends[::-1]):
            if held(names.get(n, n)) or n.startswith("unconnected-"):
                continue
            if _is_coil(ref, info):
                todo.append((n, f"{n} is on {ref}, an inductor that doesn't join two rails: switching can lift it past its DC value"))
            elif (info["lib"].startswith("Device:C") and "Crystal" not in info["lib"] or re.match(r"C\d", ref)) and far in pushed \
                    and not held(names.get(far, far)):
                todo.append((n, f"{n} is driven through {ref} from {far}, a chip's pin: it can go past its DC value"))
    while todo:
        n, why = todo.pop(0)
        if n in out:
            continue
        out[n] = why
        full = names.get(n, n)
        todo += [(o.lstrip("/"), f"{o.lstrip('/')} is joined to {n}: {why}") for x in sorted(adj.get(sp(full), ()))
                 if (o := kn.get(x)) and not held(o) and o.lstrip("/") not in out]
    return out


def _pulled(vecs, knets, unknown, moved, seen, adj, fixed, parts, gone, sp) -> dict:
    """{net: volts} that resistors and the like pull the nets of unknown voltage to, with no pin driving them: a pin meets that whenever
    everything on its net lets go. Not a net that a diode with no model may clamp."""
    low = {SIM._pretty(k).lower(): v["re"][0] for k, v in vecs.items() if v.get("re") and "#branch" not in k}
    held = {sp(full) for full, pins in knets.items() for ref, *_ in pins if ref in gone and (_DIODE.match(parts[ref]["lib"]) or _odd_diode(parts[ref])
                                                                                               or parts[ref]["lib"].startswith("Power_Protection"))}
    out = {}
    for full in unknown:
        node, short = sp(full), full.lstrip("/")
        if short in moved or node not in seen or node.lstrip("/").lower() not in low:
            continue
        near_, todo = set(), [node]
        while todo:
            if (a := todo.pop()) not in near_ and a not in fixed:
                near_.add(a)
                todo += adj.get(a, ())
        if not near_ & held:
            out[short] = SIM._sig(low[node.lstrip("/").lower()])
    return out


def _outputs_on_ground(parts, volts) -> list:
    """Regulators whose output pin is on the net of their own ground pin, or on 0 V with nothing of theirs below it. A regulator hung
    between other rails (an isolated or negative supply made with a positive part) has its ground pin elsewhere."""
    out = []
    for ref, info in sorted(parts.items()):
        if ref.startswith("#") or info.get("dnp") or CONNECTOR_REF.match(ref):
            continue
        pins = {p: (str(d["name"]).upper().strip("~{}"), d["type"], d["net"]) for p, d in info.get("pins", {}).items()}
        outs = [(p, net) for p, (name, typ, net) in pins.items() if _OUTPUT_PIN.fullmatch(name) and (typ == "power_out" or _REGULATOR.match(info["lib"]))]
        own = {net for name, _, net in pins.values() if re.fullmatch(r"([AP]?GND|VSS)\w*", name)}
        # with no ground pin (an LM317), all its other pins at known voltages, none below 0 V and one above
        rest = [volts.get(net) for name, typ, net in pins.values() if not _OUTPUT_PIN.fullmatch(name) and typ != "no_connect"]
        alone = not own and rest and None not in rest and min(rest) >= 0 < max(rest)
        bad = [(p, net) for p, net in outs if net in own or alone and volts.get(net) == 0]
        if bad and len({net for _, net in outs}) == 1:       # one output of several on ground may be an unused one
            out.append({"check": "output_grounded", "part": ref, "pin": f"{ref}.{bad[0][0]}", "net": bad[0][1],
                        "why": f"{info['value'] or ref}'s output pin {bad[0][0]} is on {bad[0][1]}: the regulator is shorted"})
    return out


def _ohms(value: str) -> float | None:
    try:
        return SIM.read_value(value, "R")
    except ValueError:
        return None


def _own_model(info: dict) -> bool:
    """The part's simulation fields say what it is: KiCad's own line stands."""
    return any(str(v).strip() for k, v in info.get("fields", {}).items()
               if k in ("Sim.Device", "Sim.Params", "Sim.Library", "Sim.Name"))


def _odd_diode(info: dict) -> str | None:
    """'zener', 'TVS' or 'Schottky' for a diode a plain silicon model would get wrong."""
    from . import stress as ST
    text = f"{info.get('lib', '')} {info.get('fields', {}).get('Description', '')}".lower()
    if ST._is_zener(info) or "zener" in text:
        return "zener"
    if ST._is_tvs(info) or "suppressor" in text or "tvs" in text:
        return "TVS"
    if "schottky" in text or re.match(r"(SS|SK|SR|MBR|BAT|PMEG|RB|B)\d|1N581\d", str(info.get("value", "")), re.I):
        return "Schottky"
    return None


def _board_lines(lines: list[str], parts: dict) -> tuple[list[str], dict]:
    """KiCad's SPICE netlist as the built board: a part not fitted left out, each resistor, capacitor and
    inductor with the number its Value states (KiCad passes '1M 5%' and '4k02' on as written, and SPICE reads
    them as 1 milliohm and 4k), a fuse or ferrite as SHORT_OHM. Returns the lines and {ref: why} of parts whose
    Value can't be read, left out."""
    from . import stress as ST
    out, unread = [], {}
    for ln in lines:
        t = ln.split()
        info = parts.get(_ref(t[0], parts)) if t and not ln.lstrip().startswith(("*", ".", "+")) else None
        if info is None:
            out.append(ln)
            continue
        ref, k = _ref(t[0], parts), t[0][0].upper()
        if info.get("dnp"):
            continue
        if k in "RCL" and ref == t[0] and len(t) > 3:
            if _own_model(info):
                ln = " ".join(t[:4]) if len(t) > 4 and "=" not in ln else ln
            else:
                try:
                    ln = " ".join(t[:3] + [f"{SIM.read_value(info.get('value', ''), k):.12g}"])
                except ValueError as e:
                    unread[ref] = f"{e}: left out"
                    continue
        elif k in "VI" and len(t) > 4 and t[3].upper() == "DC" and not SIM._NUM.match(t[4]):
            unread[ref] = f"value {info.get('value', '')!r} is not a voltage: left out"
            continue
        out.append(ln)
    there = {_ref(ln.split()[0], parts) for ln in out if ln.split()}
    shorts = []
    for ref, info in sorted(parts.items()):
        nets = [p["net"] for p in info.get("pins", {}).values()]
        if ref not in there and not info.get("dnp") and len(nets) == 2 and _closed(ref, info, ST):
            shorts.append(ref)
    return out, {**unread, **{r: None for r in shorts}}


def _closed(ref: str, info: dict, ST) -> bool:
    return ST._is_fuse(info) or "FERRITE" in str(info.get("lib", "")).upper() or bool(re.match(r"FB\d", ref))


SIM_FIELDS = re.compile(r"^Sim\.|^Spice_", re.I)   # a part whose simulation model is given apart from its Value
VALUE_MATCH = 0.01                                # relative: 4k7 drawn and 4.7k simulated are one value


def value_mismatches(parts: dict, sim_r: dict) -> list:
    """[(ref, simulated token, why)] for each resistor whose value in the netlist ngspice ran is not its drawn
    Value: kicad-cli or a model swapped something in, so the solved voltages are of another circuit.
    why is '' when nothing explains it (a violation), else the reason it may be intended: the part has its
    own Sim.* fields. A resistor not in the netlist, or whose Value or token is not a number, is not judged."""
    out = []
    for ref, info in sorted(parts.items()):
        tok = sim_r.get(ref, sim_r.get("R" + ref))
        if not ref.startswith("R") or tok is None:
            continue
        drawn = SIM.kicad_value(info.get("value"), "R")
        if drawn is None:
            continue
        ran = SIM.ngspice_value(tok)             # as ngspice reads it: no RKM ('R47' is no number to it)
        if ran is None:
            own = sorted(k for k in info.get("fields", {}) if SIM_FIELDS.match(k))
            out.append((ref, str(tok), f"its own simulation fields ({', '.join(own)}) set {tok}" if own else ""))
            continue
        if abs(drawn - ran) > VALUE_MATCH * max(abs(drawn), abs(ran), 1e-12):
            own = sorted(k for k in info.get("fields", {}) if SIM_FIELDS.match(k))
            out.append((ref, str(tok), f"its own simulation fields ({', '.join(own)}) set {tok}" if own else ""))
    return out


@mcp.tool()
def check_voltages(schematic_path: str, expect: dict | None = None, rails: dict | None = None,
                   margin_v: float = 0.3, timeout_s: float = 120) -> dict:
    """Compute every net's DC voltage with KiCad's ngspice and flag the ones that can not be right.
    No simulation sources needed: rails come from power-net names (+3V3, +5V, -12V, +1V8) or
    rails {'VBUS': 48}. expect {'VREF': '2.5±2%', 'ADC_IN': [0, 3.3], 'MID': 1.65}: nets that must
    sit in a range (an intent calls these 'nets'). Also checked on its own: IC pins more than
    margin_v above the chip's supply or below its ground, or pulled above it when nothing drives them (a warning), chips with a
    dead supply pin, a regulator's output on ground, capacitors
    past their rating (Value '100n 16V' or a Voltage field), resistors past their package's power
    (0402 1/16 W ... 2512 1 W). A diode / LED whose Value names no model gets a stated generic one.
    A fuse or ferrite counts as closed, a push button as not pressed (assumed_models names them). Other parts without a SPICE model (ICs, transistors, zeners) are left
    out; every net they could set, or with no DC path, is 'unknown', and an expect on one is not checked.
    A net on a connector pin is driven from off the board, so unknown too, unless expect names it:
    then it is worked out with nothing plugged in. Where only the connector feeds it, its range is taken as what comes in
    (listed in given): the parts on it and behind it are held to its worst end.
    Each resistor's simulated value is checked against its drawn Value (sim_value_mismatch: the voltages would
    be for another circuit), and its DC current is given (currents {ref: A}, pin 1 to pin 2).
    Returns {status, passed (None: partly or not checked, with why), judged [nets and parts], given [nets], nets {name: V}, currents, unknown {name: why}, violations,
    warnings, rails, rails_unknown}."""
    return _check_voltages(schematic_path, expect, rails, margin_v, timeout_s)


def _check_voltages(schematic_path: str, expect: dict | None = None, rails: dict | None = None,
                    margin_v: float = 0.3, timeout_s: float = 120, then=None, closed: bool = False, sensed=()) -> dict:
    """check_voltages, plus then(ctx, work): more ngspice runs on the same solved netlist, inside the
    same scratch folder (worst_case uses it). Its answer comes back under '_then'. closed: fuses and ferrites are closed for then too.
    sensed: nets that a microcontroller's pin only reads (the intent's adc)."""
    if expect is not None and not isinstance(expect, dict):
        raise TypeError("expect must be a dict {net: range}, e.g. {'VREF': '2.5±2%'}")
    if rails is not None and not isinstance(rails, dict):
        raise TypeError("rails must be a dict {net: volts}, e.g. {'VBUS': 48}")
    margin = _finite(margin_v, "margin_v")
    if margin < 0:
        raise ValueError("margin_v must be >= 0")
    want = {str(k).lstrip("/"): _range(v, str(k)) for k, v in (expect or {}).items()}
    given = {str(k).lstrip("/"): _finite(v, f"rails[{k!r}]") for k, v in (rails or {}).items()}

    with tempfile.TemporaryDirectory(prefix="kicad_vchk_") as tmp:
        work = Path(tmp)
        parts, knets = _kicad_netlist(schematic_path, work)
        power = _power_names(schematic_path)
        skipped: list[str] = []
        try:
            body = SIM._netlist(schematic_path, work, skipped)
        except ValueError:  # nothing simulatable at all
            body = [".title kicad-mcp", ".end"]
        body, dropped = _board_lines(body, parts)
        # a part naming a model nobody defined: a diode / LED gets a stated generic one, anything
        # else is left out (its nets become unknown); then run again
        assumed, vecs = {}, {}
        has_gnd = any("GND" in ns for _, _, ns, _ in _elements(body))
        full_net = {n.lstrip("/"): n for n in knets}
        shorts = [r for r, why in dropped.items() if why is None]
        for ref in shorts:
            del dropped[ref]
        if then and not closed:      # check_analog and check_stress have their own model of a bead or a fuse: none here,
            shorts = []      # so what is behind it is unknown to them unless they put theirs in
        for ref in shorts:
            a, z = (full_net[p["net"]] for p in parts[ref]["pins"].values())
            node = [("0" if n == "GND" and not has_gnd else SIM._spice_node(n)) for n in (a, z)]
            body.insert(-1, f"RSHORT_{ref} {node[0]} {node[1]} {SHORT_OHM:g}")
            assumed[ref] = f"closed, {SHORT_OHM:g} ohm"
        bare = {m[1].lower() for ln in body if (m := re.fullmatch(r"\s*\.model\s+(\S+)\s+D\s*", ln, re.I))}
        for name, k, _, model in _elements(body):        # KiCad's plain diode for a zener or a Schottky
            ref = _ref(name, parts)
            if k == "D" and model.lower() in bare and (odd := _odd_diode(parts.get(ref, {}))):
                dropped[ref] = f"a {odd} diode with no SPICE model: left out"
                body = [ln for ln in body if not ln.split() or ln.split()[0] != name]
        elems = _elements(body)
        spice_nodes = {nd for _, _, ns, _ in elems for nd in ns}

        def sp(name):  # kicad net name -> spice node
            return "0" if name == "GND" and "GND" not in spice_nodes else SIM._spice_node(name)

        kn = {sp(n): n for n in knets}  # spice node -> kicad net name

        driven = {nd for _, k, ns, _ in elems if k in "VEHB" for nd in ns}
        names = {n.lstrip("/"): n for n in knets}
        for k in given:
            if k not in names:
                raise KeyError(f"rails: no net {k!r}; nets: {near(names, k)}")
        for k in want:
            if k not in names:
                raise KeyError(f"expect: no net {k!r}; nets: {near(names, k)}")
        rail_v, rails_unknown = {}, []
        for short, full in sorted(names.items()):
            if sp(full) == "0" or sp(full) in driven:
                continue
            v = given.get(short, _rail_volts(full))
            if v is not None and (short in given or full in power or not full.startswith("/")
                                  or _rail_volts(full) is not None):
                rail_v[full] = v
            elif full in power:
                rails_unknown.append(short)
        extra = [f"VRAIL{i} {sp(n)} 0 DC {SIM._num(v, f'rail {n}')}"
                 for i, (n, v) in enumerate(sorted(rail_v.items()), 1) if sp(n) in spice_nodes]
        if body and body[-1].strip() == ".end":
            body = body[:-1]
        timeout = float(_finite(timeout_s, "timeout_s"))
        for _ in range(25):
            netlist = body + extra + [".options rshunt=1e12", ".end"]
            if not _elements(netlist):
                break
            try:
                vecs = SIM._run_worker(netlist, "op", work, timeout)["vectors"]
                break
            except RuntimeError as e:
                m = re.search(r"can't find model '([^']+)'", str(e), re.I) or \
                    re.search(r"unknown subckt[^']*?'?([\w.+-]+)'?", str(e), re.I)
                if not m:
                    raise
                name = m.group(1).lower()
                users = [(n_, k) for n_, k, _, mdl in _elements(body) if mdl.lower() == name]
                if not users:
                    raise
                odd = {n_: o for n_, _ in users if (o := _odd_diode(parts.get(_ref(n_, parts), {})))}
                if odd:
                    for n_, o in odd.items():
                        dropped[_ref(n_, parts)] = f"a {o} diode with no SPICE model '{name}': left out"
                    body = [ln for ln in body if not ln.split() or ln.split()[0] not in odd]
                elif all(k == "D" for _, k in users):
                    led = any("LED" in parts.get(n_, {}).get("lib", "").upper() for n_, _ in users)
                    body.append(f".model {name} D(IS=1e-19 N=2 RS=5)" if led else f".model {name} D(IS=1e-14 N=1 RS=0.1)")
                    for n_, _ in users:  # with no Sim.Pins kicad-cli keeps symbol order (K, A): SPICE wants A, K
                        fn = parts.get(n_, {}).get("pinfn", {})
                        a_, k_ = fn.get("A"), fn.get("K")
                        if a_ and k_:
                            body = [f"{n_} {sp(a_)} {sp(k_)} {name}" if ln.split() and ln.split()[0] == n_ else ln
                                    for ln in body]
                    for n_, _ in users:
                        assumed[n_] = ("generic LED, about 2 V at 10 mA" if led else
                                       "generic silicon diode, about 0.7 V") + f" (no model '{name}' given)"
                else:
                    gone = {n_ for n_, _ in users}
                    for n_ in gone:
                        dropped[_ref(n_, parts)] = f"no SPICE model '{name}': left out"
                    body = [ln for ln in body if not ln.split() or ln.split()[0] not in gone]
        else:
            raise RuntimeError("ngspice kept failing on missing models")
        elems = _elements(netlist)
        spice_nodes = {nd for _, _, ns, _ in elems for nd in ns}

        # which nets the simulation can not know: reached from an unmodelled driver, or no DC path
        adj: dict = {}
        for _, k, ns, _ in elems:
            if k in "C":
                continue
            for a in ns:
                for b in ns:
                    if a != b:
                        adj.setdefault(a, set()).add(b)
        fixed = {"0"} | {sp(n) for n in rail_v} | driven
        unknown = {}
        drivers = {}
        # every fitted part the simulation has no element for (no model, or excluded from it)
        buttons = {ref for ref, info in parts.items() if _AT_REST_OPEN.match(info.get("lib", "")) and not info.get("dnp")}
        assumed.update({ref: "open, not pressed" for ref in sorted(buttons)})
        there = {_ref(n_, parts) for n_, *_ in elems} | set(shorts) | buttons
        absent = {ref for ref, info in parts.items() if ref not in there and not ref.startswith("#")
                  and not info.get("dnp") and not _DC_OPEN.match(info.get("lib", ""))}
        plug = {n for n in want if names[n] not in rail_v and sp(names[n]) not in driven | {"0"} and any(
            CONNECTOR_REF.match(ref) or parts[ref]["lib"].startswith("Connector") for ref, *_ in knets[names[n]])}
        # a net that only a plug feeds is a source like a rail, at both ends of the range the intent gives it; one the
        # board feeds too keeps its value with nothing plugged in, and only ratings look at the range's ends as well
        fed, but_for_pins = (_fed_by_board(
            parts, knets, names, elems, absent, sp, {sp(names[n]) for n in rails_unknown if n not in plug} | {sp(n) for n, v in rail_v.items() if v} | driven,
            read_, {sp(names[n]) for n in plug}) for read_ in ({sp(names[n]) for n in sensed if n in names}, {sp(n) for n in knets}))
        inputs = {n: want[n] for n in sorted(plug) if not fed(n)}
        only_pins = {n for n in plug if n not in inputs and not but_for_pins(n)}     # nothing but a chip's two-way pin could
        rails_unknown = [n for n in rails_unknown if n not in inputs]
        lines_ = [f"VRAILIN{i} {sp(names[n])} 0 DC {SIM._num(hi, n)}" for i, (n, (_, hi)) in enumerate(inputs.items()) if sp(names[n]) in spice_nodes]
        rail_v.update({names[n]: hi for n, (_, hi) in inputs.items()})
        fixed |= {sp(names[n]) for n in inputs}
        # what a closed fuse, a ferrite or a 0 ohm resistor joins to a rail is at its voltage, whatever pin is on it
        closed_ = [[sp(full_net[p["net"]]) for p in parts[ref]["pins"].values()] for ref in shorts] + \
            [ns for n_, k, ns, v in elems if k == "R" and n_ in parts and SIM.ngspice_value(v) == 0]
        for _ in closed_:
            fixed |= {n for pair in closed_ if fixed & set(pair) for n in pair}
        rails_unknown = [n for n in rails_unknown if sp(names[n]) not in fixed]
        netlist = netlist[:-1] + lines_ + [".end"]
        seen, todo = set(), ["0"] + sorted(fixed - {"0"})
        while todo:
            a = todo.pop()
            if a in seen:
                continue
            seen.add(a)
            todo += [b for b in adj.get(a, ()) if b not in seen]
        for full, pins in knets.items():
            for ref, pin, typ in pins:
                typ = typ.split("+")[0]
                if ref not in absent or typ in _NO_EFFECT or typ == "bidirectional" and full.lstrip("/") in sensed:
                    continue
                said = f"{ref}.{pin} ({parts[ref].get('value', '')}), which has no SPICE model"
                if typ in _DRIVES:
                    drivers.setdefault(full, f"driven by {said}")
                elif not CONNECTOR_REF.match(ref) and not _NO_PART.search(parts[ref].get("lib", "")):
                    drivers.setdefault(full, f"can be set by {said}")
        # a connector's pin: whatever is plugged in drives it. A net named in expect keeps its value
        # with nothing plugged in, so its range is still checked.
        for full, pins in knets.items():
            for ref, pin, typ in pins:
                if (ref in absent and CONNECTOR_REF.match(ref) and full not in rail_v
                        and full.lstrip("/") not in want):
                    drivers.setdefault(full, f"on connector pin {ref}.{pin}: driven from off the board")
        for full, pins in knets.items():
            for ref, pin, typ in pins:
                if ref in dropped:
                    drivers.setdefault(full, f"touches {ref}.{pin}, {dropped[ref]}")
        for short in rails_unknown:  # a power net nobody gave a voltage: it and what hangs off it
            drivers[names[short]] = f"power net {short} has no known voltage: pass rails={{'{short}': volts}}"
        todo = [n for n in drivers if sp(n) not in fixed]
        while todo:
            a = todo.pop()
            if a in unknown or sp(a) in fixed:
                continue
            unknown[a] = drivers.get(a) or "joined through parts to a net driven by a part with no SPICE model"
            todo += [kn.get(b, b) for b in adj.get(sp(a), ()) if kn.get(b, b) not in unknown and b not in fixed]
        for full in knets:
            if full in unknown or sp(full) in fixed:
                continue
            if sp(full) not in spice_nodes:
                unknown[full] = "touches only parts with no SPICE model"
            elif sp(full) not in seen:
                unknown[full] = "no DC path to ground or a rail (only capacitors or nothing)"
        moved = _not_its_dc(parts, {n.lstrip("/"): n for n in knets}, unknown, lambda n: sp(n) in fixed or n in rail_v, adj, sp, kn)
        plugged = {n: want[n] for n in sorted(plug) if n not in inputs and names[n] not in unknown}
        said = {n: r for n, r in want.items() if names[n] in unknown}
        plug_lines = [f"VRAILPL{i} {sp(names[n])} 0 DC {SIM._num(hi, n)}" for i, (n, (_, hi)) in enumerate(plugged.items()) if sp(names[n]) in spice_nodes]

        def solve(net_lines, swept):
            """[({net: V} of the swept nets, its solution)], one per corner of their ranges."""
            from .stress import _corners
            at_ = {ln.split()[1]: ln.split()[0] for ln in net_lines if ln.startswith("VRAIL")}
            out = []
            for c in _corners([(n, lo, hi) for n, (lo, hi) in swept.items()]):
                over = {at_[sp(names[n])]: v for n, v in c.items() if sp(names[n]) in at_}
                out.append((c, SIM._run_worker([" ".join([*ln.split()[:4], SIM._num(over[ln.split()[0]], "a plug")]) if ln.split()[0] in over else ln
                                                for ln in net_lines], "op", work, timeout)["vectors"]))
            return out
        # wanted ranges and chips' pins: every corner of what comes in. Ratings: also the ends of what else can be plugged in
        corners = [({}, vecs)] if then or not inputs else solve(netlist, inputs)
        rated_at = corners if then or not plugged else solve(netlist[:-1] + plug_lines + [".end"], {**inputs, **plugged})
        then_out = then({"inputs": inputs, "plugged": plugged, "plug_lines": plug_lines, "moved": moved, "netlist": netlist, "sp": sp, "rail_v": dict(rail_v), "unknown": dict(unknown),
                         "parts": parts, "knets": knets, "timeout": timeout, "vecs": vecs}, work) if then else None


    def read(corner, vecs_):
        """{net: volts} at one corner."""
        low = {SIM._pretty(k).lower(): v["re"][0] for k, v in vecs_.items() if v.get("re") and "#branch" not in k}
        out = {}
        for full in knets:
            short = full.lstrip("/")
            if full in unknown:
                continue
            if sp(full) == "0":
                out[short] = 0.0
            elif full in rail_v:  # set from its name or rails=, whatever it touches
                out[short] = corner.get(short, rail_v[full])
            elif sp(full).lstrip("/").lower() in low:
                out[short] = corner.get(short, SIM._sig(low[sp(full).lstrip("/").lower()]))
        return out
    at_corner = [read(c, v) for c, v in corners]
    pulled = _pulled(vecs, knets, unknown, moved, seen, adj, fixed, parts, {*absent, *dropped}, sp)
    volts = max(at_corner, key=lambda row: sum(row.get(n, 0.0) for n in inputs))      # what comes in at its highest
    unknown_out = {k.lstrip("/"): why for k, why in unknown.items()}
    # {net: (lowest, highest)} a rating is held against, one row per corner
    plugs = [c for c, _ in rated_at]
    rated_rows = [{**{n: (v, v) for n, v in read(c, vec).items() if n not in moved}, **said} for c, vec in rated_at]

    ranged = {n for n, (lo, hi) in {**said, **plugged, **inputs}.items() if hi > lo}

    def rated_known(n):
        return next((row[n] for row in rated_rows if n in row), None)
    violations, warnings, cant = [], [], []
    judged = [n for n in want if n not in unknown_out and n not in inputs]     # what a value was held against

    for net, (lo, hi) in sorted(want.items()):
        if net in inputs:
            warnings.append({"check": "given", "net": net, "why": "range taken as what the plug brings, not checked"})
        elif net in unknown_out:
            hint = "; if the chip's pin only reads it, name that pin's net in the intent's adc" if net in only_pins else ""
            warnings.append({"check": "expected", "net": net, "why": f"can not check: {unknown_out[net]}{hint}"})
            cant.append(f"{net}: {unknown_out[net]}{hint}")
        else:
            got = [row.get(net, float("nan")) for row in at_corner]
            off = [v for v in got if not lo - 1e-9 <= v <= hi + 1e-9]
            if off:
                violations.append({"check": "expected", "net": net, "volts": max(off, key=lambda v: max(lo - v, v - hi)), "want": [lo, hi]})

    violations += _outputs_on_ground(parts, volts)
    opened, marked = open_supplies(schematic_path, parts, knets)
    violations += opened
    warnings += marked

    # IC pins against the chip's own supply and ground
    pin_net = {}
    for full, pins in knets.items():
        for ref, pin, typ in pins:
            pin_net[(ref, pin)] = (full.lstrip("/"), typ)
    by_ref: dict = {}
    for (ref, pin), (net, typ) in pin_net.items():
        by_ref.setdefault(ref, []).append((pin, net, typ))
    for ref, pins in sorted(by_ref.items()):
        sup = [volts[n] for _, n, t in pins if t == "power_in" and n in volts]
        if len(sup) < 2 or ref.startswith("#") or parts.get(ref, {}).get("dnp"):
            continue
        # a supply pin on a net of unknown voltage (VIN with only caps on it): the known ones may be
        # only its grounds, so the chip's real supply is not known and its pins can't be judged
        blind = sorted({n for _, n, t in pins if t == "power_in" and n not in volts})
        if blind:
            warnings.append({"check": "supply_unknown", "part": ref, "nets": blind,
                             "why": f"can not check {ref}'s pins: no voltage known for its supply "
                                    f"{', '.join(blind)} (pass rails={{'{blind[0]}': volts}})"})
            cant.append(f"{ref}'s pins: no voltage known for its supply {', '.join(blind)}")
            continue
        top, bot = max(sup), min(sup)
        alike = [row for row in at_corner if all(abs(row.get(n, 0.0) - volts[n]) < 0.01 * max(top - bot, 0.01) for _, n, t in pins if t == "power_in")]
        judged.append(ref)
        for pin, net, t in pins:
            if t == "power_in" and net in volts and abs(volts[net]) < 1e-6 and top > 0 and \
                    net not in ("GND",) and _rail_volts(net) is None and net not in {k.lstrip("/") for k in rail_v}:
                violations.append({"check": "no_supply", "part": ref, "pin": f"{ref}.{pin}", "net": net, "volts": 0.0})
            if t not in ("power_in", "power_out", "no_connect") and pulled.get(net, 0.0) > top + margin:
                warnings.append({"check": "pulled_above", "part": ref, "pin": f"{ref}.{pin}", "net": net, "volts": pulled[net], "supply": top,
                                 "why": f"{net} rises to {pulled[net]:.3g} V when no pin drives it, on a chip powered at {top:.3g} V: not checked "
                                        f"whether {ref} takes that; give parts.{ref}.vin_max from its datasheet"})
                cant.append(f"{ref}.{pin} on {net}: pulled to {pulled[net]:.3g} V, on a chip powered at {top:.3g} V")
            if t in ("power_in", "power_out", "no_connect") or net not in volts:
                continue
            now = [row[net] for row in alike if net in row]      # at every corner that leaves the chip its supply
            v = max(now) if max(now) > top + margin else min(now)
            if v > top + margin:
                violations.append({"check": "above_supply", "part": ref, "pin": f"{ref}.{pin}", "net": net,
                                   "volts": v, "supply": top, "why": f"{v:.3g} V on a chip powered at {top:.3g} V"})
            elif v < bot - margin:
                violations.append({"check": "below_ground", "part": ref, "pin": f"{ref}.{pin}", "net": net,
                                   "volts": v, "ground": bot, "why": f"{v:.3g} V below the chip's ground {bot:.3g} V"})

    # the circuit ngspice solved is the one drawn: each resistor's value in the netlist against its Value
    sim_r = {n: v for n, k, _, v in elems if k == "R"}
    for ref, sim_tok, why in value_mismatches(parts, sim_r):
        (warnings if why else violations).append(
            {"check": "sim_value_mismatch", "part": ref, "value": parts[ref]["value"], "simulated": sim_tok,
             "why": why or f"{ref} is drawn as {parts[ref]['value']!r} but ngspice was given {sim_tok}: "
                           f"every voltage here is for a different circuit"})
    currents = {}

    # passives: cap ratings, resistor power
    dark = []
    for ref, info in sorted(parts.items()):
        pins = sorted(by_ref.get(ref, []))
        if len(pins) != 2 or info.get("dnp") or any(n.startswith("unconnected-") for _, n, _ in pins):
            continue          # not two pins, not fitted, or hanging open: no voltage across it to judge
        ends = [n for _, n, _ in pins]
        r = SIM.ngspice_value(sim_r[ref]) if ref in sim_r else None      # as solved: its Value, or its Sim.* fields
        if r is not None and r > 0 and all(n in volts for n in ends):       # from pin 1 to pin 2 (Ohm's law)
            currents[ref] = SIM._sig((volts[ends[0]] - volts[ends[1]]) / r)
        pkg = re.search(r"(?:^|[_:])R_(\d{4})_", info["footprint"])
        rating = _cap_rating(info) if ref[:1] == "C" else _R_PKG_W.get(pkg.group(1)) if ref[:1] == "R" and pkg else None
        if not rating or r == 0:
            continue
        check = "cap_voltage" if ref[:1] == "C" else "resistor_power"
        spans = [(a, b_) for row in rated_rows if (a := row.get(ends[0])) and (b_ := row.get(ends[1]))]
        if len(spans) < len(rated_rows):          # no voltage computed, given or a rail's: never a guess
            lost = [n for n in ends if any(n not in row for row in rated_rows)]
            ask = to_give(ends, parts, rated_known)
            why = ask or "; ".join(dict.fromkeys(moved.get(n) or f"{n}: {unknown_out.get(n, 'no voltage')}" for n in lost))
            warnings.append({"check": check, "part": ref, "why": f"can not check: {why}", **({"give": True} if ask else {})})
            dark.append(f"{ref}: {why}")
            continue
        dv = max(max(a[1] - b_[0], b_[1] - a[0]) for a, b_ in spans)
        if why := move_apart(ends, rated_rows, plugs, ranged):
            with_r = r if r is not None else _ohms(info["value"]) if ref[:1] == "R" else None
            if check == "cap_voltage" and dv > rating or check == "resistor_power" and with_r and dv * dv / with_r > rating:
                warnings.append({"check": check, "part": ref, "why": f"can not check: {why}"})
                dark.append(f"{ref}: {why}")
                continue
        if check == "cap_voltage":
            judged.append(ref)
            item = {"check": check, "part": ref, "volts": SIM._sig(dv), "rating": rating}
            if dv > rating:
                violations.append(item)
            elif dv > 0.8 * rating:
                warnings.append(item)
            continue
        if r is None:
            try:
                r = SIM.read_value(info["value"], "R")
                if r == 0:
                    continue
            except ValueError as e:
                warnings.append({"check": check, "part": ref, "why": f"can not check: {e}"})
                cant.append(f"{ref}'s power: {e}")
                continue
        judged.append(ref)
        p = dv * dv / r
        item = {"check": check, "part": ref, "watts": SIM._sig(p), "rating_w": rating, "package": pkg.group(1)}
        if p > rating:
            violations.append(item)
        elif p > 0.5 * rating:
            warnings.append(item)

    cant += dark
    if not judged and not cant:
        cant.append("nothing to hold a voltage against: no chip with a known supply, no rated part between known "
                    "nets, no net with a wanted range")
    return {**verdict(violations, "; ".join(cant) or None, partly=bool(judged)), "judged": sorted(judged), "given": sorted(inputs), "nets": volts, "currents": currents,
            "unknown": unknown_out, "violations": violations,
            "warnings": warnings, "rails": {k.lstrip("/"): v for k, v in rail_v.items()},
            "rails_unknown": sorted(rails_unknown), "skipped": sorted(set(skipped) | set(dropped)),
            **({"assumed_models": assumed} if assumed else {}),
            **({"_then": then_out} if then else {})}
