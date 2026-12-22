"""Check a schematic's DC voltages: ngspice (through simulate.py's worker) computes every net, then
plain rules judge them. SPICE only gives numbers; these rules say which numbers can not be right.

- Rails come from the power nets' names (+3V3, +5V, +12V, -5V, +1V8, +3.3V) or rails={...}; a rail
  already driven by a simulation source is left alone. So a plain schematic needs no sources.
- Parts without a SPICE model (most ICs, connectors) are left out of the simulation. A net one of
  them drives (an output, a bidirectional or power-out pin), or one with no DC path to ground or a
  rail, can not be computed: it is reported in 'unknown', never as 0 V and never as a violation.
- Checks: 'expected' (a net outside the range given in expect), 'above_supply' / 'below_ground' (an
  IC pin more than margin_v past the chip's own supply or ground pins: the usual absolute maximum),
  'no_supply' (a chip whose supply pin sits at 0 V), 'cap_voltage' (over the cap's rating from its
  Value like '100n 16V' or a Voltage field: a violation; above 80 %: a warning), 'resistor_power'
  (V^2/R over the rating of its footprint size: a violation; above 50 %: a warning),
  'sim_value_mismatch' (a resistor ngspice was given a value other than its drawn Value: the numbers are
  for another circuit; a warning when the part has its own Sim.* fields).
- Values are read as drawn (SI: '1M' is 1 MΩ, '10 k' is 10 kΩ), not as SPICE tokens (where M is milli).
"""
from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path

from . import sexpr as S
from . import simulate as SIM
from .app import cli, mcp

_DRIVES = {"output", "power_out", "tri_state", "bidirectional", "open_collector", "open_emitter"}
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
    from .hierarchy import project_root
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
                                       "fields": f,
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
    from .hierarchy import project_root
    names = set()
    for f in Path(project_root(schematic_path)).parent.glob("*.kicad_sch"):
        text = f.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'\(lib_id "power:[^"]*"\).*?\(property "Value" "([^"]*)"', text, re.S):
            names.add(m.group(1))
    return names - {"PWR_FLAG"}


def _elements(lines: list[str]):
    """(name, kind, nodes, value) per element line of a SPICE netlist (enough for a DC-path graph)."""
    out = []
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
            out.append((t[0], k, t[1:1 + n], t[1 + n] if len(t) > 1 + n else ""))
    return out


def _tidy_passives(lines: list[str]) -> list[str]:
    """'C1 a b 100n 16V' -> 'C1 a b 100n': a rating or tolerance after the value is not SPICE."""
    out = []
    for ln in lines:
        t = ln.split()
        if len(t) > 4 and t[0][:1].upper() in "RCL" and not ln.lstrip().startswith(("*", ".")) \
                and "=" not in ln:
            ln = " ".join(t[:4])
        out.append(ln)
    return out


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
        drawn = SIM.kicad_value(info.get("value"))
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
    margin_v above the chip's supply or below its ground, chips with a dead supply pin, capacitors
    past their rating (Value '100n 16V' or a Voltage field), resistors past their package's power
    (0402 1/16 W ... 2512 1 W). A diode / LED whose Value names no model gets a stated generic one.
    Parts without a SPICE model are left out; nets they drive, or with no DC path, are 'unknown'.
    A net on a connector pin is driven from off the board, so unknown too, unless expect names it:
    then it is worked out with nothing plugged in (give an input fed from the connector as a rail).
    Each resistor's simulated value is checked against its drawn Value (sim_value_mismatch: the voltages would
    be for another circuit), and its DC current is given (currents {ref: A}, pin 1 to pin 2).
    Returns {passed, nets {name: V}, currents, unknown {name: why}, violations, warnings, rails, rails_unknown}."""
    return _check_voltages(schematic_path, expect, rails, margin_v, timeout_s)


def _check_voltages(schematic_path: str, expect: dict | None = None, rails: dict | None = None,
                    margin_v: float = 0.3, timeout_s: float = 120, then=None) -> dict:
    """check_voltages, plus then(ctx, work): more ngspice runs on the same solved netlist, inside the
    same scratch folder (worst_case uses it). Its answer comes back under '_then'."""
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
        body = _tidy_passives(body)
        elems = _elements(body)
        spice_nodes = {nd for _, _, ns, _ in elems for nd in ns}

        def sp(name):  # kicad net name -> spice node
            return "0" if name == "GND" and "GND" not in spice_nodes else SIM._spice_node(name)

        kn = {sp(n): n for n in knets}  # spice node -> kicad net name

        driven = {nd for _, k, ns, _ in elems if k in "VEHB" for nd in ns}
        names = {n.lstrip("/"): n for n in knets}
        for k in given:
            if k not in names:
                raise KeyError(f"rails: no net {k!r}; nets: {sorted(names)[:40]}")
        for k in want:
            if k not in names:
                raise KeyError(f"expect: no net {k!r}; nets: {sorted(names)[:40]}")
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
        # a part naming a model nobody defined: a diode / LED gets a stated generic one, anything
        # else is left out (its nets become unknown); then run again
        assumed, dropped, vecs = {}, {}, {}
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
                if all(k == "D" for _, k in users):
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
                        dropped[n_] = f"no SPICE model '{name}': left out"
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
        seen, todo = set(), ["0"] + sorted(fixed - {"0"})
        while todo:
            a = todo.pop()
            if a in seen:
                continue
            seen.add(a)
            todo += [b for b in adj.get(a, ()) if b not in seen]
        unknown = {}
        drivers = {}
        for full, pins in knets.items():
            for ref, pin, typ in pins:
                if ref in skipped and typ in _DRIVES:
                    drivers.setdefault(full, f"driven by {ref}.{pin} ({parts.get(ref, {}).get('value', '')}), "
                                             f"which has no SPICE model")
        # a connector's pin: whatever is plugged in drives it. A net named in expect keeps its value
        # with nothing plugged in, so its range is still checked.
        for full, pins in knets.items():
            for ref, pin, typ in pins:
                if (ref in skipped and CONNECTOR_REF.match(ref) and full not in rail_v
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
        then_out = then({"netlist": netlist, "sp": sp, "rail_v": dict(rail_v), "unknown": dict(unknown),
                         "parts": parts, "knets": knets, "timeout": timeout, "vecs": vecs}, work) if then else None


    low = {SIM._pretty(k).lower(): v["re"][0] for k, v in vecs.items() if v.get("re") and "#branch" not in k}
    volts = {}
    for full in knets:
        short = full.lstrip("/")
        if full in unknown:
            continue
        if sp(full) == "0":
            volts[short] = 0.0
        elif full in rail_v:  # set from its name or rails=, whatever it touches
            volts[short] = rail_v[full]
        elif sp(full).lstrip("/").lower() in low:
            volts[short] = SIM._sig(low[sp(full).lstrip("/").lower()])
    unknown_out = {k.lstrip("/"): why for k, why in unknown.items()}
    violations, warnings = [], []

    for net, (lo, hi) in sorted(want.items()):
        if net in unknown_out:
            warnings.append({"check": "expected", "net": net, "why": f"can not check: {unknown_out[net]}"})
        elif not (lo - 1e-9 <= volts.get(net, float("nan")) <= hi + 1e-9):
            violations.append({"check": "expected", "net": net, "volts": volts.get(net), "want": [lo, hi]})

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
        if len(sup) < 2 or ref.startswith("#"):
            continue
        # a supply pin on a net of unknown voltage (VIN with only caps on it): the known ones may be
        # only its grounds, so the chip's real supply is not known and its pins can't be judged
        blind = sorted({n for _, n, t in pins if t == "power_in" and n not in volts})
        if blind:
            warnings.append({"check": "supply_unknown", "part": ref, "nets": blind,
                             "why": f"can not check {ref}'s pins: no voltage known for its supply "
                                    f"{', '.join(blind)} (pass rails={{'{blind[0]}': volts}})"})
            continue
        top, bot = max(sup), min(sup)
        for pin, net, t in pins:
            if t == "power_in" and net in volts and abs(volts[net]) < 1e-6 and top > 0 and \
                    net not in ("GND",) and _rail_volts(net) is None and net not in {k.lstrip("/") for k in rail_v}:
                violations.append({"check": "no_supply", "part": ref, "pin": f"{ref}.{pin}", "net": net, "volts": 0.0})
            if t in ("power_in", "power_out", "no_connect") or net not in volts:
                continue
            v = volts[net]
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
    for ref, info in sorted(parts.items()):
        pins = sorted(by_ref.get(ref, []))
        if len(pins) != 2 or any(n not in volts for _, n, _ in pins):
            continue
        dv = abs(volts[pins[0][1]] - volts[pins[1][1]])
        if ref[:1] == "C":
            src = " ".join([info["value"]] + [str(v) for k, v in info["fields"].items()
                                              if k.lower() in ("voltage", "rating", "voltage rating", "v")])
            m = _RATING.search(src)
            if m:
                rating = float(m.group(1))
                item = {"check": "cap_voltage", "part": ref, "volts": SIM._sig(dv), "rating": rating}
                if dv > rating:
                    violations.append(item)
                elif dv > 0.8 * rating:
                    warnings.append(item)
        elif ref[:1] == "R":
            r = SIM.kicad_value(info["value"])     # the Value as drawn: '1M' is a megohm, not a milliohm
            if r is None:
                continue
            if r > 0:                               # from pin 1 to pin 2 (Ohm's law on the solved voltages)
                currents[ref] = SIM._sig((volts[pins[0][1]] - volts[pins[1][1]]) / r)
            m = re.search(r"(?:^|[_:])R_(\d{4})_", info["footprint"])
            if not m or m.group(1) not in _R_PKG_W or r <= 0:
                continue
            p, rating = dv * dv / r, _R_PKG_W[m.group(1)]
            item = {"check": "resistor_power", "part": ref, "watts": SIM._sig(p), "rating_w": rating,
                    "package": m.group(1)}
            if p > rating:
                violations.append(item)
            elif p > 0.5 * rating:
                warnings.append(item)

    return {"passed": not violations, "nets": volts, "currents": currents, "unknown": unknown_out,
            "violations": violations,
            "warnings": warnings, "rails": {k.lstrip("/"): v for k, v in rail_v.items()},
            "rails_unknown": sorted(rails_unknown), "skipped": sorted(set(skipped) | set(dropped)),
            **({"assumed_models": assumed} if assumed else {}),
            **({"_then": then_out} if then else {})}
