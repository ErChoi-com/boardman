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
  usb_cc_rd            the resistor from a Type-C CC pin to ground     want: 5.1 kΩ ± rd_tol
      USB Type-C spec, sink Rd: ±20 % for a sink that does not read CC to learn the current it may
      draw, ±10 % for one that does (intent usb.rd_tol). A CC pull-up (a source's Rp) is listed in needs.
  usb_pullup           the resistor from D+ (full speed) or D− (low speed) to a rail, also behind
                       a series resistor                                want: 1.5 kΩ ± 5 %
  usb_pullup_rail      that rail                                        want: 3.0 to 3.6 V
      USB 2.0 §7.1.5, table 7-7. No pull-up on either line is listed in needs (a host, or a chip
      with its own pull-up).

intent = {"i2c": {"I2C_SCL": {"mode": "fast", "cb_pf": 50}}, "usb": {"rd_tol": "10%"}}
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
I2C_LINES = ("SCL", "SDA")
CC_PINS = ("CC", "CC1", "CC2")
DATA_PINS = {"D+": "D+", "DP": "D+", "D-": "D−", "DM": "D−", "DN": "D−"}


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
    only(u, ("rd_tol",), "usb")
    if "rd_tol" in u:
        out["usb"]["rd_tol"] = tol(u["rd_tol"], "usb.rd_tol")
    return out


def raw_intent(it: dict) -> dict:
    """The i2c and usb keys of a loaded intent, back in intent form."""
    return {"i2c": {n: {"mode": d["mode"], "cb_pf": d["cb_pf"]} for n, d in it["i2c"].items()},
            "usb": dict(it["usb"])}


def _tokens(name) -> set:
    return {t for t in re.split(r"[^A-Z0-9+\-]+", str(name).replace("~{", "").replace("}", "").upper()) if t}


def _pin_names(b, net) -> set:
    return {t for r, p in b.nets.get(net, []) for t in _tokens(b.parts.get(r, {}).get("pins", {}).get(p, {}).get("name", ""))}


def _rails_on(b, net):
    """[(resistor, rail net, (nom, min, max))] for resistors from net to a known non-ground rail."""
    out = []
    for r, o in b.on(net, "R"):
        if b.ground(o):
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


def i2c(b, findings, needs, corners, finding):
    seen, power = set(), None
    for net in sorted(b.nets):
        if not (set(I2C_LINES) & (_tokens(net) | _pin_names(b, net))) and net not in b.it["i2c"]:
            continue
        ups = _rails_on(b, net)
        if not ups:
            if power is None:
                from .check_voltages import _power_names
                power = _power_names(b.path)
            odd = sorted((r, o) for r, o in b.on(net, "R") if o in power and b.rail(o) is None)
            if odd:           # pulled up to a power net of unknown voltage: the maths can't be done
                seen.add(net)
                needs.append({"check": "i2c_rise", "part": net,
                              "why": ", ".join(f"{r} pulls {net} up to {o}" for r, o in odd)
                              + f", whose voltage isn't known: give rails.{odd[0][1]}"})
            continue          # no pull-up: check_signals warns of an open-drain line without one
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


def _connector_pins(b, names):
    """{net: (connector, line)} for connector pins named in names {pin name: line}."""
    out = {}
    for r, info in sorted(b.parts.items()):
        if r.startswith("#") or not CONNECTOR_REF.match(r):
            continue
        for p, d in info.get("pins", {}).items():
            lab = str(d.get("name", "")).upper()
            n = str(d.get("net", "")).lstrip("/")
            if lab in names and n and not n.startswith("unconnected-"):
                out.setdefault(n, (r, names[lab]))
    return out


def usb(b, findings, needs, corners, finding):
    tol = b.it["usb"].get("rd_tol", USB_RD_TOL)
    for net, (conn, _) in sorted(_connector_pins(b, {p: p for p in CC_PINS}).items()):
        downs = [r for r, o in b.on(net, "R") if b.ground(o)]
        if _rails_on(b, net):
            needs.append({"check": "usb_cc_rd", "part": net,
                          "why": f"{conn} {net} is pulled up (a source's Rp): its current advertisement is not checked"})
            continue
        if len(downs) != 1:
            needs.append({"check": "usb_cc_rd", "part": net, "why": f"not one resistor to ground on {net}: {downs}"})
            continue
        try:
            (lo, hi), = _corner_ranges(b, downs)
        except ValueError as e:
            needs.append({"check": "usb_cc_rd", "part": net, "why": str(e)})
            continue
        findings.append(finding("usb_cc_rd", net, downs, f"{downs[0]} {b.value(downs[0]):g} Ω to ground",
                                b.value(downs[0]), "Ω", (lo, hi), (USB_RD * (1 - tol), USB_RD * (1 + tol))))
    lines = _connector_pins(b, DATA_PINS)
    if not lines:
        return
    found = False
    for net, (conn, line) in sorted(lines.items()):
        reach = [net] + [o for _, o in b.on(net, "R") if not b.ground(o) and b.rail(o) is None]
        for n in reach:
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
    if not found:
        conn = sorted({c for c, _ in lines.values()})
        needs.append({"check": "usb_pullup", "part": ", ".join(conn),
                      "why": "no pull-up on D+ or D−: a host, or the chip's own pull-up (not checked)"})
