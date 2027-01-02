"""Design maths for the buses a board talks on: I2C pull-ups and USB terminations.

check_design runs these steps with its own (regulators, LEDs, crystals, filters), each over every
corner of its parts' tolerances, into the same findings / needs lists.

  i2c_rise             0.8473 · Rp · Cb  (30 % -> 70 % of an RC rise)   want: <= tr max of the mode
  i2c_sink             (Vdd − VOL) / Rp  (current a driver sinks low)    want: <= IOL of the mode
  i2c_bus_capacitance  Cb                                              want: <= Cb max of the mode
      NXP UM10204: standard 1000 ns / 3 mA at 0.4 V / 400 pF, fast 300 ns / 3 mA / 400 pF,
      fast plus 120 ns / 20 mA / 550 pF. Rp: the pull-ups to a rail on that line, in parallel.
      A line is I2C when its name or a pin on it says SCL / SDA; Cb (and the mode) come from
      intent i2c.<net>: {mode, cb_pf}, else the line is listed in needs.
  i2c_order            a chip's SCL pin on the clock line, its SDA on the data line (1 = yes)     want: 1
      A line is clock or data by its name, else by the pins on it that can only be one (SCL, SDA2). Pins that also
      have an SPI name (SDA/SDI) count on such a line; SDI and SCK alone only when the chip has both crossed. A pin
      with other uses (a microcontroller's RC3/SCK/SCL) on the wrong line is in needs. Series resistors are followed.
  usb_cc_rd            the resistor from a Type-C CC pin to ground     want: 5.1 kΩ ± rd_tol
      Every CC pin of the connector is looked at. usb_cc_open (fails): nothing on the pin sets a role, so a
      Type-C charger or host never switches the port on. usb_cc_shared (fails): two CC pins on one net, where an
      e-marked cable's Ra pulls both down. A pin that goes to a chip or another connector is listed in needs.
      USB Type-C spec, sink Rd: ±20 % for a sink that does not read CC to learn the current it may
      draw, ±10 % for one that does (intent usb.rd_tol). A CC pull-up (a source's Rp) is listed in needs.
  usb_data_lines       the D+ and D− pins of the connector that are wired      want: all, or none (power only)
  usb_data_order       D+ goes to a chip's D+ and D− to its D− (1 = yes)       want: 1
      Followed through series resistors and protection parts the line runs through. The chip pin's side is its name or, in KiCad's symbol, one of its other
      functions. A line that can't be followed, or a pin that doesn't say, is listed in needs.
  usb_pullup           the resistor from D+ (full speed) or D− (low speed) to a rail, also behind
                       a series resistor                                want: 1.5 kΩ ± 5 %
  usb_pullup_rail      that rail                                        want: 3.0 to 3.6 V
      USB 2.0 §7.1.5, table 7-7. No pull-up on either line is listed in needs, unless the intent says why:
      usb.pullup "internal" (the chip has its own), "host" (a host has none) or "charger" (a charging port: no
      pull-up, and data lines that go to no chip). A pull-up that is there is checked all the same; "device" (it is on
      this board) has it checked even where the lines reach no chip. Ports of different kinds: {"J1": "internal", "J5": "host"}.
A line of signals.pulled_internally needs no I2C pull-up on the board either. What the intent settles this way is a
finding with stated: true, whose formula says it was not checked.
Nothing is passed over in silence: what can't be worked out is in needs, with the reason.

intent = {"i2c": {"I2C_SCL": {"mode": "fast", "cb_pf": 50}}, "usb": {"rd_tol": "10%", "pullup": "internal"}}
"""
from __future__ import annotations

import re

from .check_voltages import CONNECTOR_REF

I2C_MODES = {  # tr max (s), IOL (A) at VOL, VOL (V), Cb max (F): NXP UM10204 rev 7, tables 10 and 11
    "standard": (1000e-9, 3e-3, 0.4, 400e-12),
    "fast": (300e-9, 3e-3, 0.4, 400e-12),
    "fast_plus": (120e-9, 20e-3, 0.4, 550e-12),
}
RISE_K = 0.8473             # ln(0.7/0.3): an RC edge from 30 % to 70 % of Vdd
USB_RD = 5.1e3              # Type-C sink Rd
USB_RD_TOL = 0.20           # a sink that does not read CC (ST AN5225 table 6, from the Type-C spec)
USB_PULLUP = (1425.0, 1575.0)   # 1.5 kΩ ± 5 %, USB 2.0 table 7-7
USB_PULLUP_RAIL = (3.0, 3.6)
USB_NO_PULLUP = {"internal": "the chip has the pull-up inside", "host": "this port is a host, which has no pull-up",
                 "charger": "this port only charges: it has no pull-up and its data lines go to no chip"}
USB_PULLUP_WORDS = (*USB_NO_PULLUP, "device")     # device: the pull-up is on this board, and is checked
I2C_LINE = re.compile(r"(I2C\d*)?(SCL|SDA)\d*")      # SCL, SDA1, I2C2SCL
I2C_SERIES = 1000.0         # a resistor up to this in an I2C line is in series with it, not a pull-up
CC_PINS = ("CC", "CC1", "CC2")


def parse_intent(it: dict, net, ref, num, dictv, only, tol) -> dict:
    """The i2c and usb keys, checked."""
    out = {"i2c": {}, "usb": {}}
    for n, v in dictv(it.get("i2c", {}), "i2c").items():
        v = dictv(v, f"i2c[{n!r}]")
        only(v, ("mode", "cb_pf"), f"i2c[{n!r}]")
        mode = v.get("mode", "standard")
        if mode not in I2C_MODES:
            raise ValueError(f"i2c[{n!r}].mode: one of {list(I2C_MODES)}, got {mode!r}")
        if "cb_pf" not in v:
            raise ValueError(f"i2c[{n!r}]: give cb_pf, the line's capacitance (pins plus traces)")
        cb = num(v["cb_pf"], f"i2c[{n!r}].cb_pf")
        if cb <= 0:
            raise ValueError(f"i2c[{n!r}].cb_pf must be above 0")
        out["i2c"][net(n, "i2c")] = {"mode": mode, "cb": cb * 1e-12, "cb_pf": cb}
    u = dictv(it.get("usb", {}), "usb")
    only(u, ("rd_tol", "pullup"), "usb")
    if "pullup" in u:
        each = u["pullup"] if isinstance(u["pullup"], dict) else {None: u["pullup"]}
        for word in each.values():
            if word not in USB_PULLUP_WORDS:
                raise ValueError(f"usb.pullup: one of {list(USB_PULLUP_WORDS)}, or one for each port "
                                 f"({{'J1': 'internal', 'J5': 'host'}}), got {word!r}")
        out["usb"]["pullup"] = {ref(c, "usb.pullup"): w for c, w in each.items()} if None not in each else u["pullup"]
    if "rd_tol" in u:
        out["usb"]["rd_tol"] = tol(u["rd_tol"], "usb.rd_tol")
    return out


def raw_intent(it: dict) -> dict:
    """The i2c and usb keys of a loaded intent, back in intent form."""
    return {"i2c": {n: {"mode": d["mode"], "cb_pf": d["cb_pf"]} for n, d in it["i2c"].items()},
            "usb": dict(it["usb"])}


def _tokens(name) -> set:
    return {t for t in re.split(r"[^A-Z0-9+\-]+", str(name).replace("~{", "").replace("}", "").upper()) if t}


_SELECT = {"CS", "NCS", "CSN", "CSB", "CS#", "SS", "NSS", "SSN", "SS#"}


def talks_spi(b, ref) -> bool:
    """A sensor with both buses, wired for SPI: its chip select goes to another chip, not to a rail. Its clock and data
    pins may be called SCL and SDA all the same."""
    for p, d in (b.parts.get(ref, {}).get("pins") or {}).items():
        net = b.pins.get(ref, {}).get(p)
        if net and _tokens(d.get("name", "")) & _SELECT and not (_unwired(net) or b.ground(net) or b.rail(net) is not None):
            if any(r != ref and len(b.pins.get(r, {})) > 2 and _fitted(b, r) for r, _ in b.nets.get(net, [])):
                return True
    return False


def _pin_names(b, net) -> set:
    return {t for r, p in b.nets.get(net, []) if not talks_spi(b, r) for t in _tokens(b.parts.get(r, {}).get("pins", {}).get(p, {}).get("name", ""))}


def _rails_on(b, net):
    """[(resistor, rail net, (nom, min, max))] for resistors from net to a known non-ground rail."""
    out = []
    for r, o in b.on(net, "R"):
        if b.ground(o) or not _fitted(b, r):
            continue
        v = b.rail(o)
        if v is not None:
            out.append((r, o, v))
    return out


def _parallel(*rs):
    return 1 / sum(1 / r for r in rs)


def _corner_ranges(b, refs):
    out = []
    for r in refs:
        v, t = b.value(r), b.tol(r)
        out.append((v * (1 - t), v * (1 + t)))
    return out


def _unwired(net) -> bool:
    return not net or str(net).startswith("unconnected-")


def _stated(check, part, parts, what) -> dict:
    """What the user says in the intent and the board can't show: told apart from what was checked."""
    return {"check": check, "part": part, "parts": parts, "formula": f"stated in the intent, not checked: {what}",
            "value": None, "unit": "", "range": None, "want": None, "ok": True, "stated": True}


def _fitted(b, ref) -> bool:
    return not ref.startswith("#") and not b.parts.get(ref, {}).get("dnp")


def _supply_unknown(b, net) -> list:
    """[(resistor, power net)] for resistors from net to a power net whose voltage isn't known."""
    from .check_voltages import _power_names
    if getattr(b, "_power_net_names", None) is None:
        b._power_net_names = _power_names(b.path)
    return sorted((r, o) for r, o in b.on(net, "R")
                  if o in b._power_net_names and b.rail(o) is None and not b.ground(o) and _fitted(b, r))


def i2c(b, findings, needs, corners, finding):
    seen = set()
    for net in sorted(b.nets):
        if not any(I2C_LINE.fullmatch(t) for t in _tokens(net) | _pin_names(b, net)) and net not in b.it["i2c"]:
            continue          # not an I2C line
        if _unwired(net) or b.ground(net) or b.rail(net) is not None:
            continue          # a pin left open, or strapped to a supply (a sensor's SPI mode): no bus here
        ups = _rails_on(b, net)
        if not ups:
            odd = _supply_unknown(b, net)
            if odd:           # pulled up to a power net of unknown voltage: the maths can't be done
                seen.add(net)
                needs.append({"check": "i2c_rise", "part": net,
                              "why": ", ".join(f"{r} pulls {net} up to {o}" for r, o in odd)
                              + f", whose voltage isn't known: give rails.{odd[0][1]}"})
            elif net in (b.it.get("signals") or {}).get("pulled_internally", ()):
                seen.add(net)
                findings.append(_stated("i2c_rise", net, [], f"{net} is pulled up inside a chip (signals.pulled_internally)"))
            elif net not in b.it["i2c"]:      # one the intent names is listed at the end
                seen.add(net)
                needs.append({"check": "i2c_rise", "part": net,
                              "why": "looks like an I2C line, and no resistor pulls it up to a rail on this board: inside "
                                     "a chip (then name it in signals.pulled_internally), in a resistor array, or on another board? "
                                     "(not checked)"})
            continue
        seen.add(net)
        spec = b.it["i2c"].get(net)
        if spec is None:
            needs.append({"check": "i2c_rise", "part": net,
                          "why": f"give i2c.{net}: {{mode, cb_pf}} (the bus speed and the line's capacitance)"})
            continue
        try:
            rr = _corner_ranges(b, [r for r, _, _ in ups])
        except ValueError as e:
            needs.append({"check": "i2c_rise", "part": net, "why": str(e)})
            continue
        tr, iol, vol, cbmax = I2C_MODES[spec["mode"]]
        cb, refs = spec["cb"], [r for r, _, _ in ups]
        nom = [b.value(r) for r in refs]
        vdd = ups[0][2]
        rp = " ∥ ".join(f"{r} {v:g} Ω" for r, v in zip(refs, nom))
        f = lambda *rs: RISE_K * _parallel(*rs) * cb * 1e9  # noqa: E731
        findings.append(finding("i2c_rise", net, refs, f"0.8473 · ({rp}) · {cb * 1e12:g} pF ({spec['mode']} mode)",
                                f(*nom), "ns", corners(f, rr), (0.0, tr * 1e9)))
        g = lambda v, *rs: (v - vol) / _parallel(*rs) * 1e3  # noqa: E731
        findings.append(finding("i2c_sink", net, refs, f"({ups[0][1]} − VOL {vol:g} V) / ({rp})",
                                g(vdd[0], *nom), "mA", corners(g, [(vdd[1], vdd[2])] + rr), (0.0, iol * 1e3)))
        findings.append(finding("i2c_bus_capacitance", net, [net], f"Cb given in intent i2c.{net}.cb_pf",
                                cb * 1e12, "pF", (cb * 1e12, cb * 1e12), (0.0, cbmax * 1e12)))
    for net in sorted(set(b.it["i2c"]) - seen):
        needs.append({"check": "i2c_rise", "part": net, "why": f"intent i2c names {net}, but it has no pull-up to a rail"})


def _joined(b, ref, pin) -> list:
    """The other nets that a part's pin is joined to by copper alone: a jumper drawn bridged, a net tie."""
    info = b.parts[ref]
    m = re.match(r"Jumper:\w*Bridged(\d*)", str(info.get("lib", ""))) or re.match(r"Device:NetTie_2()", str(info.get("lib", "")))
    pins = info.get("pins", {})
    if not m or m[1] and pin not in m[1]:
        return []
    return [d["net"] for q, d in pins.items() if q != pin and (not m[1] or q in m[1]) and d.get("net") not in (None, pins[pin].get("net"))]


def _in_a_name(value: str) -> float | None:
    """The ohms in a Value that is a part's name, R0402_4K7_1% or R_0R_0402: of its one word that can only be ohms. None where none or several can."""
    from . import simulate as SIM
    words = {w for w in re.split(r"[_\s;,/]+", str(value)) if re.fullmatch(r"\d+[RKMΩ]\d*|\d+\.\d+[RKMΩ]", w.replace("k", "K").replace("r", "R"))}
    return SIM.read_value(words.pop(), "R") if len(words) == 1 else None


def _ohms(value) -> float | None:
    from . import simulate as SIM
    try:
        return SIM.read_value(value, "R")
    except ValueError:
        return _in_a_name(value)


def _in_series(b, net, needs) -> set:
    """The nets a slow bus line goes on to: past a resistor up to I2C_SERIES (0 ohm links too), a bead, a bridged jumper."""
    out = set()
    for r, p in b.nets.get(net, []):
        if not _fitted(b, r):
            continue
        out |= set(_joined(b, r, p))
        o = next((x for x in b.two_pin(r) or () if x != net), None)
        if o and "FERRITE" in str(b.parts[r].get("lib", "")).upper():
            out.add(o)
        elif o and r[:1] == "R":
            ohms = _ohms(b.parts[r].get("value", ""))
            if ohms is None:
                needs.append({"check": "i2c_order", "part": net, "why": f"{r}: value {b.parts[r].get('value', '')!r} says no resistance: what is behind it is not looked at"})
            elif ohms <= I2C_SERIES:
                out.add(o)
    return out


_I2C_NAME = re.compile(r"(?:\w*I2C\d*_?|IIC\d*_?)?(SCL|SDA)(?:\d+|[AB]|IN\d*|OUT\d*)?|SMB_?(CLK|DAT|DATA)")
_SERIAL = re.compile(r"SC[LK]\d*|SCLK\d*|SPC|SD[AIO]\d*|SDIO|SPI|CLK|SMBUS|SM(CLK|DAT|DATA)|I2C\d*|CCLK|MOSI|MISO")    # no other use
_CLOCK, _DATA = re.compile(r"SCK|SCLK|SPC"), re.compile(r"SDI|SDIO|SDATA|DIN|MOSI")


_CLOCK_NET, _DATA_NET = re.compile(r"(CLK|SCK|SCLK)\d*"), re.compile(r"(DAT|DATA|SDATA|SDIO)\d*")


def _net_side(name) -> str | None:
    """'SCL' or 'SDA' for a net called like a clock or a data line."""
    words = [t for t in re.split(r"[^A-Z0-9]+", str(name).upper()) if t]
    c, d = any(_CLOCK_NET.fullmatch(t) for t in words), any(_DATA_NET.fullmatch(t) for t in words)
    return "SCL" if c and not d else "SDA" if d and not c else None


def _line_role(net) -> str | None:
    """The side of an I2C line by the net's name: SENS_SCL, or I2C_CLK."""
    own = _i2c_names(net)
    if own:
        return own.pop() if len(own) == 1 else None
    return _net_side(net) if re.search(r"(?<![A-Z0-9])(I2C|IIC|I²C|SMB|SMBUS)\d*(?![A-Z0-9])", str(net).upper()) else None


def _i2c_names(name) -> set:
    return {"SCL" if (m[1] or "SCL") == "SCL" and m[2] in (None, "CLK") else "SDA"
            for t in re.split(r"[^A-Z0-9]+", str(name).upper()) if (m := _I2C_NAME.fullmatch(t))}


def _i2c_role(name) -> tuple:
    """('SCL', 'SDA' or None, sure) of a chip's pin: 'pure' (nothing but I2C), 'serial' (SPI too), 'many' (other uses),
    'spi' (SCK or SDI alone, a clock or data pin of an I2C chip only if it is one)."""
    words = {t for t in re.split(r"[^A-Z0-9]+", str(name).upper()) if t}
    own = _i2c_names(name)
    if len(own) == 1:
        rest = {t for t in words if not _I2C_NAME.fullmatch(t) and not re.fullmatch(r"I2C\d*|IIC\d*|SMB\w*", t)}
        return own.pop(), "pure" if not rest else "serial" if all(_SERIAL.fullmatch(t) for t in rest) else "many"
    if not own and len(words) == 1:
        w = next(iter(words))
        return ("SCL", "spi") if _CLOCK.fullmatch(w) else ("SDA", "spi") if _DATA.fullmatch(w) else (None, "")
    return None, ""


def i2c_order(b, findings, needs, corners, finding):
    """Is each chip's SCL on the clock line and its SDA on the data line?"""
    def open_(net):
        return _unwired(net) or b.ground(net) or b.rail(net) is not None or _supply(b, net)

    def pins(net):
        return [(r, p, *role) for r, p in b.nets.get(net, []) if _fitted(b, r)
                and (role := _i2c_role(b.parts.get(r, {}).get("pins", {}).get(p, {}).get("name", "")))[0]]
    lines, named = {}, {}
    for net in sorted(b.nets):
        if not open_(net) and (own := _line_role(net)):
            named[net] = own
    for net in sorted(b.nets):
        if open_(net) or net in named or _i2c_names(net):
            continue
        by = {}
        for r, p, role, sure in pins(net):
            if sure == "pure":
                by.setdefault(role, []).append(f"{r}.{p}")
        if len(by) == 1:
            lines[net] = next(iter(by))
        elif by:
            findings.append(finding("i2c_order", net, sorted({x.split(".")[0] for v in by.values() for x in v}),
                                    f"{net} joins {', '.join(by['SCL'])} (SCL) to {', '.join(by['SDA'])} (SDA)", 0, "", (0, 0), (1, 1)))
    lines.update(named)
    behind: dict = {}      # net without a name of its own, behind a series resistor -> the roles it is reached from
    for net, role in lines.items():
        for o in _in_series(b, net, needs):
            if o not in named and not open_(o) and (net in named or o not in lines):
                behind.setdefault(o, {}).setdefault(role, []).append(net)
    # a chip whose SDA is on a line called ..._SCLK and whose SCL is on one called ..._SDATA: one alone may be SPI
    for r in sorted(b.parts):
        crossed = {}
        for p, d in b.parts[r].get("pins", {}).items() if _fitted(b, r) else ():
            its, sure = _i2c_role(d.get("name", ""))
            side = _net_side(d.get("net")) if sure == "pure" and d.get("net") not in named else None
            if side and side != its and not open_(d["net"]):
                crossed[its] = (p, d["net"], side)
        for its, (p, net, side) in sorted(crossed.items()) if len(crossed) == 2 else ():
            findings.append(finding("i2c_order", net, [r], f"{r}.{p} {b.parts[r]['pins'][p]['name']}, its {'clock' if its == 'SCL' else 'data'}, "
                                    f"is on {net}, by its name the {'clock' if side == 'SCL' else 'data'}", 0, "", (0, 0), (1, 1)))
    on: dict = {}          # chip -> [(line, its role, pin, pin's role, sure)]
    for net, role in lines.items():
        for n in [net, *(o for o, roles in behind.items() if roles.keys() == {role} and net in roles[role])]:
            for r, p, its, sure in pins(n):
                on.setdefault(r, set()).add((net, role, p, its, sure))
    for r, seen in sorted(on.items()):
        crossed = {its for _, role, _, its, sure in seen if sure == "spi" and its != role}
        for net, role, p, its, sure in sorted(seen):
            pin = f"{r}.{p} {b.parts[r]['pins'][p]['name']}"
            if sure == "spi" and (len(crossed) < 2 or its == role):
                continue
            if sure == "many" and its != role:
                needs.append({"check": "i2c_order", "part": net, "why": f"{pin} is on {net}, the bus's {role}: swapped, unless "
                                                                        f"the pin is used as something else there (not checked)"})
                continue
            ok = int(its == role)
            if ok and net not in named:
                continue          # the line got its role from such pins
            findings.append(finding("i2c_order", net, [r], f"{pin}, its {'clock' if its == 'SCL' else 'data'}, is on {net}, the bus's {role}",
                                    ok, "", (ok, ok), (1, 1)))


# a pin that says which address a chip takes, by the names makers give it
_ADDRESS_PIN = re.compile(r"A\d|AD\d?|AD(D|R|DR|DRESS)?_?(SEL)?\d?|ADDR\w*|SA\d|AS\d?|SDO|CAD\d?")
_WAKE_PIN = re.compile(r"X?SHUTD?N?|XSHUT|N?RE?SE?T|EN|ENABLE|CE|N?CS|CSB|SHDN|LDAC|POR|SDWN")


def _held_by(b, ref: str, net: str, past=()):
    """What sets a pin's level, so that two pins on nets of their own can be told alike or not: the rail it is on, else the two-pin parts there (a
    resistor of this value to that net; one of 0 ohm is a wire); the net itself when any other chip or connector is on it. A value that can't be read
    is like no other: two parts left at "R" may be fitted with anything."""
    if b.ground(net) or b.rail(net) is not None:
        return net
    far, wire = [], None
    for r, _ in b.nets.get(net, []):
        ends = b.two_pin(r)
        if r != ref and not (ends and re.match(r"(R|C|L|FB)\d", r)):
            return net
        if r != ref and ends[0] != ends[1]:
            end = ends[ends[0] == net]
            own = sorted(p for x, p in b.nets.get(end, []) if x == ref) if not (b.ground(end) or b.rail(end) is not None) else []
            kind, value = re.match(r"[A-Z]+", r)[0], str(b.parts[r].get("value", "")).strip().upper()
            if kind == "R":
                value = ohms if (ohms := _ohms(b.parts[r].get("value", ""))) is not None else f"{r}: not known"
                if value == 0 and not own and r not in past:
                    wire = (end, (*past, r))
            far.append((kind, value, str(own) if own else end))      # own: a charge pump's capacitor
    return _held_by(b, ref, *wire) if wire else tuple(sorted(far, key=str)) or net


def i2c_addresses(b, findings, needs, corners, finding):
    """Two parts of the same Value on the same two I2C lines, held alike in every pin that could tell them apart, answer to one address. Only what is
    certain fails: not chips one can be kept asleep of (a pin like XSHUT or EN on a net of its own), nor two processors, nor parts of different Values,
    whose addresses their datasheets say. Where a chip has no address pin by name and some other pin differs (ASEL, ADCIN, CONFIG: makers' names for address pins have no end) it is not checked."""
    at: dict = {}
    for r, info in sorted(b.parts.items()):
        lib = str(info.get("lib", ""))
        if not re.match(r"(U|IC)\d", r) or not _fitted(b, r) or re.match(r"(MCU|CPU|DSP|FPGA|RF_Module|Interface_Expansion:TCA9548|Isolator|Logic_)", lib):
            continue
        line, held, wake, rest, tied = {}, [], [], {}, {}
        for p, d in sorted(info.get("pins", {}).items()):
            name, net = str(d.get("name", "")).replace("~{", "").replace("}", ""), str(d.get("net", ""))
            role, sure = _i2c_role(name)
            words = _tokens(name)
            loose = _unwired(net)
            if role and sure in ("pure", "serial", "spi") and not loose:
                line.setdefault(role, set()).add(net)
            elif any(_ADDRESS_PIN.fullmatch(w) for w in words):
                held.append((p, "open" if loose else _held_by(b, r, net.lstrip("/"))))
            elif any(_WAKE_PIN.fullmatch(w) for w in words):
                wake.append((p, "open" if loose else net))
            elif d.get("type") not in ("output", "open_collector", "open_emitter", "power_out", "no_connect"):
                rest[p] = "open" if loose else _held_by(b, r, net.lstrip("/"))
                if not loose and (b.ground(net) or b.rail(net) is not None):
                    tied[p] = net
        if line.keys() == {"SCL", "SDA"} and all(len(v) == 1 for v in line.values()):
            at.setdefault((lib, str(info.get("value", "")).upper(), line["SCL"].pop(), line["SDA"].pop(), str(held), str(wake)), []).append((r, held, rest, tied))
    for (_, value, _, sda, *_), chips in sorted(at.items()):
        alike: dict = {}
        for r, held, rest, tied in chips:       # a chip with address pins by name has its address from these: its inputs differ as they may, only a strap counts
            alike.setdefault(str(tied if held else rest), []).append(r)
        for refs in alike.values():
            if len(refs) > 1:
                held = chips[0][1]
                pins = f"with pin{'s' if len(held) > 1 else ''} {', '.join(p for p, _ in held)} held alike" if held else "and this part has one address"
                findings.append(finding("i2c_address", sda, refs, f"{' and '.join(refs)} ({value}) share the bus on {sda} {pins}: they answer to one address",
                                        0, "", (0, 0), (1, 1)))
        if len(alike) > 1:
            other = [f"{p} ({name})" if (name := b.parts[chips[0][0]]["pins"][p].get("name")) else p for p in chips[0][2] if len({str(c[2].get(p)) for c in chips}) > 1]
            needs.append({"check": "i2c_address", "part": sda, "why": f"{' and '.join(refs[0] for refs in alike.values())} ({value}) share the bus on {sda}, and differ only "
                          f"in how pin{'s' if len(other) > 1 else ''} {', '.join(other[:4])}{' ...' if len(other) > 4 else ''} {'are' if len(other) > 1 else 'is'} held: whether "
                          "that sets the address is for the datasheet (not checked)"})


def usb_side(name) -> str | None:
    """'D+' or 'D−' for a pin or function named so: D+, DP, DM, DN1, USB_DP, USB_OTG_FS_DM, UD+, GPIO19/USB_D-."""
    sides = set()
    for t in re.split(r"[/,\s()|]+", str(name).upper()):
        if m := re.fullmatch(r"\w*USB_?D_?([PM+\-−])_?(?:DN|UP|DS|US)\d*", t) or re.fullmatch(r"D\d+([+\-−])", t):
            sides.add("D+" if m[1] in "P+" else "D−")      # a hub's port: USBDP_DN1; a stacked socket's: D1+
        elif m := re.fullmatch(r"(?:U|\w*USB\w*_|USB|\w*_[FH]S_|IO_)?_?D_?([P+MN\-−])\d*", t):
            sides.add("D+" if m[1] in "P+" else "D−")
    return sides.pop() if len(sides) == 1 else None


def _usb_connectors(b) -> dict:
    """{ref: {pin: (name, net or None)}} of the fitted connectors with USB pins (VBUS, or USB in the symbol)."""
    out = {}
    for r, info in sorted(b.parts.items()):
        lib = str(info.get("lib", "")).upper()
        if not _fitted(b, r) or not (CONNECTOR_REF.match(r) or lib.startswith("CONNECTOR")):
            continue
        pins = {p: (str(d.get("name", "")).upper(), str(d.get("net", "")).lstrip("/")) for p, d in info.get("pins", {}).items()}
        if "USB" in lib or any(n.startswith("VBUS") for n, _ in pins.values()):
            out[r] = {p: (n, None if _unwired(net) else net) for p, (n, net) in pins.items()}
    return out


def _reaches(b, net, conn) -> list:
    """The other fitted parts with a pin on net that could set it: not capacitors, test points or holes."""
    return sorted({r for r, _ in b.nets.get(net, []) if r != conn and _fitted(b, r)
                   and not re.match(r"(C|TP|H|MH|FID)\d", r)})


def _is_protection(info) -> bool:
    return str(info.get("lib", "")).upper().startswith(("POWER_PROTECTION", "DEVICE:D_", "DIODE:")) or \
        "TVS" in str(info.get("lib", "")).upper()


def _cc(b, conn, pins, findings, needs, finding):
    """Type-C's configuration pins, from the connector's side: each needs a role of its own."""
    tol = b.it["usb"].get("rd_tol", USB_RD_TOL)
    cc = {}
    for p, (name, net) in sorted(pins.items()):
        if name in CC_PINS:
            cc.setdefault(net or f"{conn} {name}", []).append((p, name, net))
    for part, on in sorted(cc.items()):
        names, net = sorted({n for _, n, _ in on}), on[0][2]
        where = f"{conn} {' and '.join(names)}"
        if net and len(names) > 1:
            findings.append(finding("usb_cc_shared", net, [conn], f"{where} are both on {net}: each needs its own "
                                    f"resistor", len(names), "CC pins on one net", (len(names), len(names)), (1, 1)))
            continue
        there = _reaches(b, net, conn) if net else []
        if net and b.ground(net):
            findings.append(finding("usb_cc_rd", net, [conn], f"{where} straight to ground", 0.0, "Ω", (0.0, 0.0),
                                    (USB_RD * (1 - tol), USB_RD * (1 + tol))))
            continue
        if net and b.rail(net) is not None:
            findings.append(finding("usb_cc_open", net, [conn], f"{where} straight to {net}: no resistor sets a role",
                                    0, "resistors", (0, 0), (1, 1)))
            continue
        if not there:
            findings.append(finding("usb_cc_open", part, [conn], f"nothing is on {where}: a sink needs 5.1 kΩ to ground on "
                                    f"it, a source a pull-up; without one a Type-C supply stays off", 0, "resistors",
                                    (0, 0), (1, 1)))
            continue
        downs = [r for r, o in b.on(net, "R") if b.ground(o) and _fitted(b, r)]
        ups = [r for r, _, _ in _rails_on(b, net)] + [r for r, _ in _supply_unknown(b, net)]
        others = [r for r in there if r not in downs and r not in ups and not _is_protection(b.parts.get(r, {}))]
        if ups:
            why = f"{conn} {net} is pulled up (a source's Rp): its current advertisement is not checked"
        elif len(downs) == 1:
            why = None
        elif others:
            why = f"{where} goes to {', '.join(others)}: its resistor is there, or inside it (not checked)"
        elif downs:
            why = f"not one resistor to ground on {net}: {downs}"
        else:
            findings.append(finding("usb_cc_open", part, [conn] + there, f"only {', '.join(there)} on {where}: no resistor "
                                    f"sets its role", 0, "resistors", (0, 0), (1, 1)))
            continue
        if why is None:
            try:
                (lo, hi), = _corner_ranges(b, downs)
            except ValueError as e:
                why = str(e)
        if why:
            needs.append({"check": "usb_cc_rd", "part": net, "why": why})
            continue
        findings.append(finding("usb_cc_rd", net, downs, f"{downs[0]} {b.value(downs[0]):g} Ω to ground",
                                b.value(downs[0]), "Ω", (lo, hi), (USB_RD * (1 - tol), USB_RD * (1 + tol))))


def _through(b, ref, pin) -> list:
    """The other nets of a protection part's line: pins that share one numbered or D+/D− name (USBLC6: I/O1 on 1 and 6)
    are joined inside. Two pins that are both only 'A' or 'K' are two diodes, not one line."""
    pins = b.parts[ref].get("pins", {})
    name = pins.get(pin, {}).get("name", "")
    if not (re.search(r"\d", name) or usb_side(name)):
        return []
    return [d["net"] for p, d in pins.items() if p != pin and d.get("name") == name and d.get("net")]


def _follow(b, net, conn) -> tuple[list, list, set]:
    """What a data line reaches from net through series resistors and protection parts it runs through:
    ([(chip, pin, path)], [parts it stops at], {nets of the line})."""
    ends, stops, seen, todo = [], set(), {net}, [(net, [])]
    while todo:
        n, path = todo.pop(0)
        for r, p in b.nets.get(n, []):
            if r == conn or not _fitted(b, r) or re.match(r"(C|TP|H|MH|FID)\d", r) or r in path:
                continue
            if r[:1] == "R" and b.two_pin(r):
                o = next((x for x in b.two_pin(r) if x != n), None)
                if o and o not in seen and not b.ground(o) and b.rail(o) is None and not _supply(b, o):
                    seen.add(o)
                    todo.append((o, path + [r]))
            elif _is_protection(b.parts[r]) and (on := [o for o in _through(b, r, p) if o not in seen and not b.ground(o)
                                                        and b.rail(o) is None and not _supply(b, o)]):
                seen.update(on)
                todo.extend((o, path + [r]) for o in on)
            elif on := _joined(b, r, p):
                new = [o for o in on if o not in seen]
                seen.update(new)
                todo.extend((o, path + [r]) for o in new)
            elif re.match(r"(R|L|FB|D|RV|F|JP)\d", r) or _is_protection(b.parts[r]) or CONNECTOR_REF.match(r):
                stops.add(r)
            else:
                ends.append((r, p, path))
    return ends, sorted(stops), seen


def _supply(b, net) -> bool:
    from .signals import SUPPLY_NAME
    return bool(SUPPLY_NAME.search(net.rsplit("/", 1)[-1]))


def _data_order(b, conn, lines, findings, needs, finding):
    """lines {net: 'D+' or 'D−'}: does each reach the chip pin of the same side?"""
    from ..sch.netlist import pin_alternates
    functions: dict = {}
    for net, side in sorted(lines.items(), key=lambda kv: kv[1]):
        ends, stops, _ = _follow(b, net, conn)
        told, silent = [], []
        for r, p, path in ends:
            info = b.parts[r]
            lib = str(info.get("lib", ""))
            pin = info.get("pins", {}).get(p, {}).get("name", "")
            got = usb_side(pin)
            if got is None:
                if lib not in functions:
                    functions[lib] = pin_alternates(b.path, lib)
                sides = {x for f in functions[lib].get(p, ()) if (x := usb_side(f))}
                got = sides.pop() if len(sides) == 1 else None
            own = {n for q, d in info.get("pins", {}).items() if usb_side(d.get("name", "")) for n in [d.get("net")]}
            if got is None or got != side and len(own) > 2:   # a hub or switch: some take a pair turned round
                silent.append(f"{r}.{p} {pin}".strip())
            else:
                told.append((r, p, pin, got, path))
        for r, p, pin, got, path in told:
            ok = 1 if got == side else 0
            through = f" through {', '.join(path)}" if path else ""
            findings.append(finding("usb_data_order", net, [conn] + path + [r],
                                    f"{conn} {side} goes{through} to {r}.{p} {pin}, its {got}", ok, "", (ok, ok), (1, 1)))
        if not told:
            needs.append({"check": "usb_data_order", "part": net, "why": f"{conn} {side}: " + (
                f"neither the name nor the other functions of {', '.join(silent)} say whether it is D+ or D−" if silent
                else f"can't be followed past {', '.join(stops)} to a chip" if stops else "goes to no chip")
                + " (not checked)"})


def usb(b, findings, needs, corners, finding):
    for conn, pins in _usb_connectors(b).items():
        _cc(b, conn, pins, findings, needs, finding)
        data = {p: (side, net) for p, (name, net) in pins.items() if (side := usb_side(name))}
        if not data:
            continue          # a connector with no data pins (power only)
        sides = {net: {s for s, n in data.values() if n == net} for _, net in data.values() if net}
        wired = {p: d for p, d in data.items() if d[1] and (_reaches(b, d[1], conn) or len(sides[d[1]]) > 1)}
        n, total = len(wired), len(data)
        gone = sorted(f"{side} ({p})" for p, (side, _) in data.items() if p not in wired)
        findings.append(finding("usb_data_lines", conn, [conn], f"{conn}: no data pin is wired: a power-only port" if not n else
                                f"{conn}: open data pins {', '.join(gone)}" if gone else f"{conn}: every data pin is wired",
                                n, "of its data pins", (n, n), (total, total) if n else (0, 0)))
        if not n:
            continue
        lines: dict = {}
        for side, net in wired.values():
            lines.setdefault(net, set()).add(side)
        both = sorted(net for net, sides in lines.items() if len(sides) > 1)
        chip = any(_follow(b, net, conn)[0] for net in lines)
        lines = {net: next(iter(sides)) for net, sides in lines.items() if len(sides) == 1}
        if not chip:          # a charging port joins D+ and D−, or holds them at a level with resistors
            said = _pullup_said(b, conn)
            if said == "device":
                _pullup(b, conn, lines, findings, needs, finding)
            if said == "charger":
                findings.append(_stated("usb_data_order", conn, [conn], f"{USB_NO_PULLUP[said]} (usb.pullup)"))
                continue
            on = sorted({r for net in [*lines, *both] for r in _reaches(b, net, conn)})
            needs.append({"check": "usb_data_order", "part": conn, "why": f"{conn} "
                          + (f"D+ and D− are both on {', '.join(both)} and reach" if both else "D+ and D− reach")
                          + f" no chip{', only ' + ', '.join(on) if on else ''}: a charging port, or lines that go on past "
                            "those parts? For a charging port give usb.pullup \"charger\" in the intent; \"device\" has a "
                            "pull-up on the lines checked (order not checked)"})
            continue
        for net in both:
            findings.append(finding("usb_data_order", net, [conn], f"{conn} D+ and D− are both on {net}", 0, "", (0, 0), (1, 1)))
        if len(set(lines.values())) == 2:      # with one side missing the port has failed above already
            _data_order(b, conn, lines, findings, needs, finding)
        _pullup(b, conn, lines, findings, needs, finding)


def _pullup_said(b, conn):
    """What the intent says of a port's pull-up: one word for every port, or one for each by its connector."""
    said = b.it["usb"].get("pullup")
    return said.get(conn) if isinstance(said, dict) else said


def _pullup(b, conn, lines, findings, needs, finding):
    found = False
    for net, line in sorted(lines.items()):
        for n in sorted(_follow(b, net, conn)[2]):
            for r, o in _supply_unknown(b, n):
                found = True
                needs.append({"check": "usb_pullup", "part": n,
                              "why": f"{r} pulls {line} up to {o}, whose voltage isn't known: give rails.{o}"})
            for r, rail, v in _rails_on(b, n):
                found = True
                try:
                    (lo, hi), = _corner_ranges(b, [r])
                except ValueError as e:
                    needs.append({"check": "usb_pullup", "part": n, "why": str(e)})
                    continue
                findings.append(finding("usb_pullup", n, [r], f"{r} {b.value(r):g} Ω from {line} ({n}) to {rail}",
                                        b.value(r), "Ω", (lo, hi), USB_PULLUP))
                findings.append(finding("usb_pullup_rail", rail, [r], f"{rail}, the rail {r} pulls {line} to",
                                        v[0], "V", (v[1], v[2]), USB_PULLUP_RAIL))
    said = _pullup_said(b, conn)
    if not found and said in USB_NO_PULLUP and said != "charger":      # this port reaches a chip
        findings.append(_stated("usb_pullup", conn, [conn], f"{USB_NO_PULLUP[said]} (usb.pullup)"))
    elif not found:
        needs.append({"check": "usb_pullup", "part": conn,
                      "why": (f"usb.pullup says \"{said}\", but this port reaches a chip and no pull-up is on D+ or D−"
                              if said == "charger" else "usb.pullup says \"device\", but no pull-up is on D+ or D−" if said else
                              "no pull-up on D+ or D−") + ": a host, or the chip's own pull-up? Say which in the intent, "
                             "usb.pullup \"host\" or \"internal\" (not checked)"})
