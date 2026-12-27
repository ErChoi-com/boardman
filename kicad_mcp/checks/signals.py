"""Signal check: what ERC can not see about how the parts talk to each other, from the pins' types
(input, output, bidirectional, open collector, power in) and the supply each chip sits on.

- 'tied_inputs' (warns): two or more input pins of one chip with different names on one signal
  net (DRV8833 BIN1 and BIN2 shorted). A warning: real boards tie inputs on purpose (ganged
  enables, mode straps, an unused op-amp's inputs). A supply is not a signal: a rail or ground,
  a net named like one (SUPPLY_NAME: VCC_IO, P3V3_AUX, FLASH_PWR), one with a power output on
  it, or one that powers SUPPLY_MIN_PARTS chips. Connectors are not chips. A deliberate tie is
  named in signals.allow_tied {ref: [pin names]}; it covers only the pins it names.
- 'cross_domain' (fails): a chip that drives a net (output, tri-state, bidirectional pin) from a
  supply above what a receiving input tolerates: the receiver's parts.vin_max, else its supply's
  max + CROSS_MARGIN_V (the usual absolute maximum). A chip's supply is the voltage of its power
  input pins; one whose power pins sit at different voltages (a level shifter, an MCU with a
  separate I/O supply) or on a net of no known voltage (DRV8833 VINT, an internal regulator) is
  listed in 'unknown' instead of guessed.
- 'logic_level' (warns): the driver's high level (its supply's min) below the receiver's input
  threshold (parts.vih, else VIH_RATIO x its supply's max: CMOS).
- 'pull_up' (warns): a net with an open-collector / open-drain pin, or a pin named like an
  open-drain line (PULL_NAMES: SDA, SCL, ALERT...), and no push-pull output, with no resistor to a
  rail and no LED that reaches one (an open drain sinking an LED). signals.pulled_internally lists
  nets pulled up inside a chip; a pin with no wire at all is skipped.
"""
from __future__ import annotations

import re

from ..answer import near
from ..app import mcp
from .bus_checks import talks_spi, usb_side
from .verdict import verdict

CROSS_MARGIN_V = 0.3
# a supply by its name (the leaf after the sheet path): +3V3, 5V_VIN, P3V3_AUX, VCC_IO, FLASH_PWR
SUPPLY_NAME = re.compile(r"^[+-]?\d+V\d*(?:$|_)|^P\d+V\d+|^(?:VCC|VDD|VBAT|VBUS|VIN|VSYS|AVDD|DVDD|VIO|VREF)|PWR$", re.I)
SUPPLY_MIN_PARTS = 2        # power_in pins of this many parts make a net a supply; one part's may be mistyped
CONNECTOR_PREFIXES = ("J", "P", "CN", "CON")
UNCONNECTED = "unconnected-("   # KiCad's name for the net of a pin with no wire: nothing to pull
VIH_RATIO = 0.7
DRIVES = ("output", "tri_state", "bidirectional")
RECEIVES = ("input", "bidirectional")
OPEN = ("open_collector", "open_emitter")
PULL_NAMES = ("SDA", "SCL", "SMBDAT", "SMBCLK", "SMBALERT", "ALERT", "INT", "IRQ", "OS", "FAULT", "DQ")
USB_LINE_V = (3.3, 2.8, 3.6)     # a USB data line driven high: 2.8 to 3.6 V (USB 2.0, table 7-7), whatever supplies the port
SIGNAL_KEYS = ("allow_tied", "pulled_internally")
PART_KEYS = ("vin_max", "vih")
_TOKEN = re.compile(r"[A-Z0-9]+")


def parse_intent(it: dict, net, ref, num, dictv, only, parts_pins) -> dict:
    """The signals keys, checked. parts_pins: ref -> {pin: {name, type, net}} (pin names to check)."""
    sg = dictv(it.get("signals", {}), "signals")
    only(sg, SIGNAL_KEYS, "signals")
    out = {"allow_tied": {}, "pulled_internally": []}
    for r, names in dictv(sg.get("allow_tied", {}), "signals.allow_tied").items():
        r = ref(r, "signals")
        if not isinstance(names, list) or len(names) < 2 or not all(isinstance(x, str) for x in names):
            raise TypeError(f"signals.allow_tied[{r!r}]: a list of two or more pin names, got {names!r}")
        known = {_pin_label(p, d) for p, d in parts_pins.get(r, {}).items()}
        for x in names:
            if known and x not in known:
                raise ValueError(f"signals.allow_tied[{r!r}]: {r} has no pin {x!r}; pins: {near(known, x)}")
        out["allow_tied"][r] = sorted(set(names))
    pi = sg.get("pulled_internally", [])
    if not isinstance(pi, list):
        raise TypeError(f"signals.pulled_internally: a list of net names, got {type(pi).__name__}")
    out["pulled_internally"] = [net(n, "signals") for n in pi]
    return {"signals": out}


def _pin_label(pin, d) -> str:
    return d.get("name") or pin


def _clean(name: str) -> str:
    return re.sub(r"[~{}/]", "", name or "").upper()


def _is_passive(ref: str) -> bool:
    from .copper_check import _is_passive as p
    return p(ref)


def check_signals_board(b, it) -> dict:
    from . import stress as ST
    tree = ST._Tree(b)
    sg = it.get("signals") or {"allow_tied": {}, "pulled_internally": []}
    parts_cfg = it.get("parts", {})
    findings, warnings, unknown = [], [], []
    judged = 0      # parts, pairs and lines a rule was held against
    pins = {r: info.get("pins", {}) for r, info in b.parts.items()}

    def volts(n):
        return tree.volts(n)

    power_nets = {x for c in tree.power for x in c}

    def power_net(n):
        return b.ground(n) or b.rail(n) is not None or n in power_nets

    # a supply the intent may not name: by name, a power output on it, or chips powered from it
    pwr_in: dict = {}
    pwr_out: set = set()
    for r, ps in pins.items():
        for d in ps.values():
            if d.get("net") and d.get("type") == "power_in":
                pwr_in.setdefault(d["net"], set()).add(r)
            elif d.get("net") and d.get("type") == "power_out":
                pwr_out.add(d["net"])

    def supply_net(n):
        return (power_net(n) or n in pwr_out or len(pwr_in.get(n, ())) >= SUPPLY_MIN_PARTS
                or bool(SUPPLY_NAME.search(n.rsplit("/", 1)[-1])))

    def lib(ref):
        return str(b.parts.get(ref, {}).get("lib", "")).upper()

    def connector(ref):
        head = "".join(ch for ch in ref if ch.isalpha()).upper()
        return head in CONNECTOR_PREFIXES or "CONN" in lib(ref)

    def domain(ref):
        doms = set()
        for p, d in pins.get(ref, {}).items():
            n = d.get("net")
            if d.get("type") == "power_in" and n and not b.ground(n):
                v = volts(n)
                if v is None:            # a supply pin on a net of no known voltage (an internal regulator's)
                    return "multi"
                doms.add(tuple(v))
        if len(doms) == 1:
            return next(iter(doms))
        return "multi" if doms else None

    # tied inputs (a warning: real boards tie inputs on purpose far more often than by mistake)
    for ref, ps in sorted(pins.items()):
        if ref.startswith("#") or _is_passive(ref) or connector(ref):
            continue
        by_net: dict = {}
        for p, d in ps.items():
            if d.get("type") == "input" and d.get("net") and not supply_net(d["net"]):
                by_net.setdefault(d["net"], set()).add(_pin_label(p, d))
        judged += sum(map(len, by_net.values())) > 1
        for n, labels in sorted(by_net.items()):
            if len(labels) < 2:
                continue
            allowed = set(sg["allow_tied"].get(ref, []))
            if labels <= allowed:
                continue
            warnings.append({"check": "tied_inputs", "net": n, "part": ref, "pins": sorted(labels),
                             "why": f"{ref} inputs {', '.join(sorted(labels))} are tied together on {n}"
                                    + (f" (allowed: {sorted(allowed)})" if allowed else "")})
    # drivers and receivers per signal net
    nets: dict = {}
    for ref, ps in pins.items():
        if ref.startswith("#") or _is_passive(ref):
            continue
        for p, d in ps.items():
            n = d.get("net")
            if n and not power_net(n):
                nets.setdefault(n, []).append((ref, p, d))
    for n, members in sorted(nets.items()):
        drivers = [(r, p) for r, p, d in members if d.get("type") in DRIVES]
        receivers = [(r, p) for r, p, d in members if d.get("type") in RECEIVES]
        for dr, dp in drivers:
            ddom = domain(dr)
            if connector(dr) and usb_side(pins[dr][dp].get("name")):
                ddom = USB_LINE_V       # the port's 5 V pin supplies the far end; its data lines don't swing to that
            for rr, rp in receivers:
                if rr == dr:
                    continue
                rdom = domain(rr)
                vin_max = parts_cfg.get(rr, {}).get("vin_max")
                r_known = rdom is not None and rdom != "multi"
                if ddom is None or ddom == "multi" or (vin_max is None and not r_known):
                    unknown.append({"check": "cross_domain", "net": n, "driver": f"{dr}.{dp}", "receiver": f"{rr}.{rp}",
                                    "why": "a supply not known or more than one (give parts.vin_max)"})
                    if ddom is None or ddom == "multi":
                        continue        # nor the driver's high level
                limit = vin_max if vin_max is not None else (rdom[2] + CROSS_MARGIN_V if r_known else None)
                judged += limit is not None
                if limit is not None and ddom[2] > limit + 1e-12:
                    findings.append({"check": "cross_domain", "net": n, "driver": f"{dr}.{dp}", "receiver": f"{rr}.{rp}",
                                     "value": ddom[2], "limit": limit, "unit": "V", "ok": False,
                                     "why": f"{dr} drives {n} up to {ddom[2]} V; {rr}.{rp} takes at most {limit:g} V"})
                vih = parts_cfg.get(rr, {}).get("vih")
                if vih is None:
                    if not r_known:
                        unknown.append({"check": "logic_level", "net": n, "driver": f"{dr}.{dp}", "receiver": f"{rr}.{rp}",
                                        "why": "the receiver's supply is not known or more than one (give parts.vih)"})
                        continue
                    vih = VIH_RATIO * rdom[2]
                if ddom[1] < vih - 1e-12:
                    warnings.append({"check": "logic_level", "net": n, "driver": f"{dr}.{dp}", "receiver": f"{rr}.{rp}",
                                     "value": ddom[1], "limit": vih, "unit": "V",
                                     "why": f"{dr}.{dp} high is {ddom[1]} V at least; {rr}.{rp} needs {vih:g} V"})
    def to_rail(n):
        v = volts(n)
        return v is not None and v[0] > 0

    def leds(n):
        """[(ref, other net)] for LEDs with a pin on n: an open drain sinking an LED is pulled up by it."""
        out = []
        for r, _ in b.nets.get(n, []):
            head = "".join(ch for ch in r if ch.isalpha()).upper()
            if r.startswith("#") or not ("LED" in lib(r) or head.startswith("LED")):
                continue
            ns = b.two_pin(r)
            if ns and n in ns and ns[0] != ns[1]:
                out.append((r, ns[1] if ns[0] == n else ns[0]))
        return out

    # pull-ups
    for n, members in sorted(nets.items()):
        if n in sg["pulled_internally"] or n.startswith(UNCONNECTED):
            continue
        is_open = any(d.get("type") in OPEN for _, _, d in members)
        named = any(set(_TOKEN.findall(_clean(d.get("name") or ""))) & set(PULL_NAMES) and not talks_spi(b, r)
                    for r, _, d in members)
        push = any(d.get("type") == "output" for _, _, d in members)
        if not (is_open or named) or push:
            continue
        judged += 1
        pulled = [r for r, other in b.on(n, "R") if to_rail(other)]
        pulled += [r for r, other in leds(n) if to_rail(other) or any(to_rail(o) for _, o in b.on(other, "R"))]
        if not pulled:
            warnings.append({"check": "pull_up", "net": n, "why": f"{n} is open-drain and has no resistor to a rail"})
    failed = [f for f in findings if not f["ok"]]
    why = None if judged else (
        f"no supply known for any of the {len(unknown)} driver/receiver pair(s)" if unknown else
        "no chip drives another, no chip has two signal inputs and no line is open-drain: nothing to compare")
    return {**verdict(failed, why),
            "findings": findings, "warnings": warnings, "unknown": unknown}


@mcp.tool()
def check_signals(path: str, intent: dict | str | None = None) -> dict:
    """How the parts talk, from pin types and each chip's supply: tied_inputs (two different inputs
    of one chip on one signal net: warns), cross_domain (a chip driving a net above what a receiver takes:
    its parts.vin_max, else its supply + 0.3 V: fails), logic_level (high level under the receiver's
    threshold, parts.vih else 0.7 x supply: warns), pull_up (open-drain line with no resistor or
    LED to a rail: warns). intent signals: {allow_tied {ref: [pins]}, pulled_internally [nets]}.
    Returns {passed (None, with why, when there was nothing to compare), findings, warnings, unknown}."""
    from .design_check import _Board, _project, load_intent
    sch, _ = _project(path)
    it = load_intent(intent, str(sch))
    return check_signals_board(_Board(str(sch), it), it)
