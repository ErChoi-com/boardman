"""Circuit layer of the generated property tests: the board's power and USB circuits in ngspice,
under the stress its own parts bring.

Nothing here is written for one board. The netlist comes from the schematic, each part gets a model
from its datasheet figures (intent parts.<ref>), and the stress comes from what is on the board:

  a USB connector   VBUS 4.4-5.5 V, hot-plug through a cable's inductance and resistance, the
                    inrush charge USB allows, and an IEC 61000-4-2 strike on each data line
  a motor           its start (stall current through the switch) and its flyback at turn-off
  the intent        temperature (environment.temp_c), part tolerances (tolerance), loads (loads)

Every property is a template from properties.py over seeded cases. A failing case is shrunk back
towards nominal (each deviation dropped that still fails), so the report names the one supply, part
or temperature that breaks it. Data a check needs and the intent doesn't give is listed as missing
data and the check is not counted as passed; a part with no circuit model is listed with the reason.

Part data (intent parts.<ref>, from the datasheet; stress.PART_KEYS):
  linear regulator  vdo, vin_max (operating), v_abs (absolute max input), vout_tol, vout_tc (/°C)
  TVS array         vbr (at vbr_i, default 1 mA), vf and vf_i (steering diode), clamp [[A, V], [A, V]] (8/20 µs), esd_kv
  TVS / zener       vbr and vbr_max (breakdown range at vbr_i, default 1 mA; a zener's vbr_max can come from
                    its value), clamp [[A, V], ...] (one point is enough), esd_kv on a data line: a
                    two-pin clamp, cathode on pin K or 1; a case puts its breakdown anywhere in range
  N-MOSFET          rds_on at rds_vgs, vth, vds_max, vgs_max
  diode             vf at vf_i (else at if_avg), vrrm
  fuse              r (cold resistance)            motor   r, l
  any IC            v_abs: absolute max on its supply pins
"""
from __future__ import annotations

import itertools
import math
import random
import re
import tempfile
from pathlib import Path

from . import properties as P
from ..checks import simulate as SIM
from ..checks.check_voltages import cap_rating
from ..checks import stress as ST

# What a part on the board brings to the test (sources in the comments; the intent can't loosen them).
USB = {
    "vbus": (4.40, 5.50),       # V: USB 2.0 §7.2.1 (4.40 V at a device behind a bus-powered hub) to Type-C's 5.5 V
    "cable_l": (0.3e-6, 1.5e-6),  # H: the VBUS-GND loop of a 0.5-2 m cable (about 0.7 µH per metre)
    "cable_r": (0.1, 0.5),      # Ω: that loop's resistance, cable plus contacts
    "rise_s": 100e-9,           # s: plugging in closes the contacts in well under a microsecond
    "inrush_c": 50e-6,          # C: USB-IF's inrush test limit (USB 2.0 §7.2.4.1 allows 10 µF unthrottled)
    "esd_kv": 8.0,              # kV: IEC 61000-4-2 level 4 contact, for a connector people touch
}
IEC_8KV = [(0.0, 0.0), (0.8e-9, 30.0), (30e-9, 16.0), (60e-9, 8.0), (150e-9, 0.0)]  # A at 8 kV (IEC 61000-4-2 Table 2)
MOTOR = {"on_s": 5e-3, "off_s": 2e-3}
HOT_S, HOT_STEP = 300e-6, 20e-9
ESR = 0.005                     # Ω in series with every capacitor (an MLCC's)
LDO_ROUT = 0.05                 # Ω: how stiff a linear regulator holds its output
CIRCUIT_SEEDS = range(12)
SHRINK_SIMS = 10
EPS = 1e-3                      # V a solved rail may move the "wrong" way (solver noise)
_GROUNDS = {"GND", "GNDA", "GNDD", "AGND", "DGND", "PGND", "VSS", "0"}


def parse_intent(it: dict, net, ref, num, dictv, only) -> dict:
    """The intent's environment: {"temp_c": [lo, hi], "esd_kv": kV} (load_intent's helpers)."""
    env = dictv(it.get("environment", {}), "environment")
    only(env, ("temp_c", "esd_kv"), "environment")
    out = {}
    if "temp_c" in env:
        t = env["temp_c"]
        if not (isinstance(t, list) and len(t) == 2):
            raise ValueError("environment.temp_c: give [lowest, highest] in °C")
        lo, hi = (num(x, "environment.temp_c") for x in t)
        if lo > hi:
            raise ValueError("environment.temp_c: lowest above highest")
        out["temp_c"] = (lo, hi)
    if "esd_kv" in env:
        out["esd_kv"] = num(env["esd_kv"], "environment.esd_kv")
    return {"environment": out}


# ----------------------------------------------------------------------------- the board as models
class Board:
    """Every part of the schematic either gets a circuit model or is left out with a reason."""

    def __init__(self, schematic: str, it: dict):
        from ..checks.design_check import _DEFAULT_TOL, fitted_loads
        from ..sch.netlist import nets_apart, parts_and_nets
        self.parts, knets = nets_apart(*parts_and_nets(schematic))
        it, _ = fitted_loads(it, {r for r, info in self.parts.items() if not info.get("dnp")})
        self.it, self.missing, self.left_out, self.models = it, [], {}, {}
        self.nets = {n.lstrip("/") for n in knets}
        self.tol = {**_DEFAULT_TOL, **it.get("tolerance", {})}
        self.tol_assumed = sorted(k for k in _DEFAULT_TOL if k not in it.get("tolerance", {}))
        self.env = it.get("environment", {})
        self.usb = self.motors = None
        for ref, info in sorted(self.parts.items()):
            if ref.startswith("#"):
                continue
            if info.get("dnp"):   # not fitted: the built board doesn't have it
                self.left_out[ref] = "marked do-not-populate: not on the built board"
            else:
                self._classify(ref, info)
        self.usb = next(((r, m) for r, m in self.models.items() if m["kind"] == "usb"), None)
        self.motors = [r for r, m in self.models.items() if m["kind"] == "motor"]

    # data ------------------------------------------------------------------
    def data(self, ref):
        return ST._data(self, ref)[0]

    def need(self, ref, keys, why, area):
        d = self.data(ref)
        gone = [k for k in keys if d.get(k) is None]
        for k in gone:
            self.missing.append({"part": ref, "key": k, "why": why, "for": area})
        return None if gone else d

    def assume(self, ref, key, why, area, note="assumed, still run"):
        """Data the check runs without: listed with what was done instead (never silent)."""
        if not any(m["part"] == ref and m["key"] == key for m in self.missing):
            self.missing.append({"part": ref, "key": key, "why": why, "for": area, "note": note})

    def blocked(self, area) -> list:
        return [m for m in self.missing if m["for"] == area and not m.get("note")]

    # parts ------------------------------------------------------------------
    def _classify(self, ref, info):
        lib, fn = info.get("lib", ""), {k.upper(): v.lstrip("/") for k, v in info.get("pinfn", {}).items()}
        pins = {p: v["net"] for p, v in info.get("pins", {}).items()}
        two = list(pins.values()) if len(pins) == 2 else None
        val = str(info.get("value", ""))
        m = None
        if ST._is_fuse(info) and two:
            d = self.data(ref)
            if d.get("r") is None:
                self.missing.append({"part": ref, "key": "r", "why": "cold resistance: taken as a short, the harsher "
                                     "case for inrush and hot-plug", "for": "dc", "note": True})
            m = {"kind": "R", "nets": two, "value": d.get("r", 1e-3), "tol": None}
        elif re.match(r"Device:(R|C|L)(_Small)?(_US)?$", lib) and two:
            k = lib.split(":")[1][0]
            try:
                v = SIM.read_value(val, k)          # the Value as drawn (SI: '1M' is mega)
            except ValueError as e:
                self.left_out[ref] = str(e)
                return
            if not v:
                self.left_out[ref] = f"value {val!r} is zero"
                return
            m = {"kind": k, "nets": two, "value": v, "tol": self.tol.get(ref, self.tol.get(k)),
                 "rating": cap_rating(info) if k == "C" else None}
        elif ST._is_led(ref, info) and {"A", "K"} <= set(fn):
            m = {"kind": "led", "a": fn["A"], "k": fn["K"]}
        elif two and _is_clamp(info):
            k, a = fn.get("K", pins.get("1")), fn.get("A", pins.get("2"))
            d = self.data(ref)
            if d.get("vbr_max") is None and d.get("vz") is not None:
                d = {**d, "vbr_max": d["vz"]}   # a zener's Vz max, read from its value
            gone = [x for x in ("vbr", "vbr_max", "clamp") if d.get(x) is None]
            why = ("bidirectional clamps have no model here yet" if _both_ways(info)
                   else "no cathode or anode pin" if not (k and a)
                   else f"no {', '.join(gone)}: left out, so it clamps nothing" if gone else None)
            if why:   # left out errs harsh (nothing clamps), so it is listed, never blocking
                self.missing += [{"part": ref, "key": x, "why": "breakdown range and clamping voltage",
                                  "for": "dc", "note": "left out"} for x in gone]
                self.left_out[ref] = why
                return
            m = {"kind": "tvs", "io": [], "vbus": k.lstrip("/"), "gnd": a.lstrip("/"), "steer": False, **d, "tol": 1.0}
        elif lib.startswith("Device:D") and {"A", "K"} <= set(fn):
            d = self.need(ref, ("vf",), "forward drop", "motor") or {}
            m = {"kind": "D", "a": fn["A"], "k": fn["K"], "vf": d.get("vf"),
                 "vf_i": d.get("vf_i", d.get("if_avg")), "vrrm": self.data(ref).get("vrrm")}
        elif lib.startswith("Motor:") and {"+", "-"} <= set(fn):
            d = self.need(ref, ("r", "l"), "winding resistance and inductance (stall current, flyback energy)", "motor")
            m = {"kind": "motor", "p": fn["+"], "n": fn["-"], **({"r": d["r"], "l": d["l"]} if d else {})}
            if not d:   # kept as a model so its properties are listed (as missing data), but drawn open
                m["open"] = "no winding resistance or inductance: left open"
        elif {"G", "D", "S"} <= set(fn) and "FET" in lib.upper():
            if "P-CHANNEL" in str(info.get("fields", {}).get("Description", "")).upper():
                self.left_out[ref] = "P-channel FETs have no model here yet"
                return
            d = self.need(ref, ("rds_on", "rds_vgs", "vth", "vds_max"), "on-resistance, threshold, drain rating", "motor")
            m = {"kind": "nmos", "g": fn["G"], "d": fn["D"], "s": fn["S"], **(d or {})}
        elif "USB" in lib.upper() and lib.startswith("Connector") and any(k.startswith("VBUS") for k in fn):
            data = sorted({v for k, v in fn.items() if re.match(r"D[+-]", k)})
            m = {"kind": "usb", "vbus": next(v for k, v in fn.items() if k.startswith("VBUS")), "lines": data}
        elif any(k.startswith("I/O") for k in fn) and "VBUS" in fn:
            d = self.need(ref, ("vbr", "vf", "clamp", "esd_kv"), "clamp figures", "esd")
            m = {"kind": "tvs", "io": [v for k, v in sorted(fn.items()) if k.startswith("I/O")], "vbus": fn["VBUS"],
                 "gnd": fn.get("GND", "GND"), **(d or {})}
            if not d:
                self.left_out[ref] = "no clamp figures: left out, so nothing clamps its lines"
                m = None
        else:
            vin = next((fn[p] for p in ST._IN_PINS if p in fn), None)
            vout = next((fn[p] for p in ST._OUT_PINS if p in fn), None)
            if vin and vout and (self.data(ref).get("kind") == "linear" or "Regulator_Linear" in lib):
                nom = self.it["rails"].get(vout, (None,))[0]
                d = self.need(ref, ("vdo",), "dropout", "dc") or {}
                if nom is None:
                    self.missing.append({"part": ref, "key": f"rails.{vout}", "why": "output voltage", "for": "dc"})
                m = {"kind": "ldo", "vin": vin, "vout": vout, "gnd": fn.get("GND", "GND"), "vnom": nom,
                     "vdo": d.get("vdo"), "tol": self.data(ref).get("vout_tol", 0.0), "tc": self.data(ref).get("vout_tc", 0.0),
                     "ilim": self.data(ref).get("i_lim", 10.0)}
                for k, why in (("vout_tol", "output accuracy: taken as exact"),
                               ("vout_tc", "output drift with temperature: taken as none")):
                    if self.data(ref).get(k) is None:
                        self.assume(ref, k, why, "dc")
                if nom is None or d.get("vdo") is None:
                    self.left_out[ref] = "no output voltage or dropout: left out"
                    m = None
            elif ref not in self.left_out:
                self.left_out[ref] = ("no circuit model: its supply current is in the intent's loads"
                                      if any(p.get("type") == "power_in" for p in info.get("pins", {}).values())
                                      else "no circuit model (switches, pots, mechanical parts)")
        if m:
            self.models[ref] = m

    def supplies(self, ref) -> list:
        """The nets on a part's power-input pins (or a regulator's input)."""
        m = self.models.get(ref)
        if m and m["kind"] == "ldo":
            return [m["vin"]]
        return sorted({p["net"] for p in self.parts[ref].get("pins", {}).values() if p.get("type") == "power_in"}
                      - _GROUNDS)


# ----------------------------------------------------------------------------- cases
def _nominal(B: Board) -> dict:
    lo, hi = B.env.get("temp_c", (25.0, 25.0))
    return {"vbus": 5.0, "temp": min(max(25.0, lo), hi), "load": 1.0,
            "cable_l": math.sqrt(USB["cable_l"][0] * USB["cable_l"][1]), "cable_r": sum(USB["cable_r"]) / 2}


def sample(B: Board, rng: random.Random) -> tuple:
    """One stress case as its deviations from nominal: (("vbus", 4.4), ("tol", "C1", 0.8), ...).
    A range's ends come up often (a worst case sits at an end); dropping a deviation makes it nominal."""
    def pick(lo, hi):
        r = rng.random()
        return lo if r < 0.2 else hi if r < 0.4 else rng.uniform(lo, hi)
    out = [("vbus", pick(*USB["vbus"])), ("load", pick(0.1, 1.0)),
           ("cable_l", pick(*USB["cable_l"])), ("cable_r", pick(*USB["cable_r"]))]
    if "temp_c" in B.env:
        out.append(("temp", pick(*B.env["temp_c"])))
    out += [("tol", r, pick(-1.0, 1.0)) for r, m in sorted(B.models.items()) if m.get("tol")]
    return tuple(out)


def corners(**ends) -> list:
    """Every combination of the ends given, {deviation: (values)}, as cases. The worst case mostly is one of them, and a few
    cases drawn at random can miss it (a stiff 5.5 V port with a short cable, say)."""
    return [tuple(zip(ends, v)) for v in itertools.product(*ends.values())]


def _case(B: Board, devs) -> dict:
    c = {**_nominal(B), "tol": {}}
    for d in devs:
        if d[0] == "tol":
            c["tol"][d[1]] = d[2]
        else:
            c[d[0]] = d[1]
    return c


# ----------------------------------------------------------------------------- netlist
def _node(net: str, i: int) -> str:
    """A net's node in copy i. One-to-one: letters and digits kept (ngspice ignores case, so a
    lower-case letter is escaped too), anything else as _<hex>_; the N_ prefix keeps nets apart from a
    part's own inner nodes (C1__0_esr, src__0)."""
    n = net.lstrip("/")
    if n.upper() in _GROUNDS:
        return "0"
    return "N_" + "".join(c if c.isascii() and (c.isupper() or c.isdigit()) else f"_{ord(c):x}_" for c in n) + f"__{i}"


def _is_clamp(info: dict) -> bool:
    """A two-pin TVS or zener, by its symbol, value or description."""
    return ST._is_zener(info) or ST._is_tvs(info) or bool(
        re.search(r"TVS|SUPPRESSOR|ZENER", str(info.get("fields", {}).get("Description", "")).upper()))


def _both_ways(info: dict) -> bool:
    """A bidirectional TVS: said in the description, KiCad's two-anode symbol, or a ...CA part number."""
    return bool(re.search(r"BI-?DIRECTIONAL", str(info.get("fields", {}).get("Description", "")).upper())
                or re.match(r"Device:D_TVS(_Small)?(_Filled)?$", str(info.get("lib", "")))
                or re.search(r"\dCA$", str(info.get("value", "")).strip().upper()))


def _fit_tvs(m: dict) -> tuple:
    """Zener emission coefficient and series resistance through the datasheet's clamp points:
    V(I) = Vf_steer(I) + Vbr + NBV·Vt·ln(I / Ibr) + Rs·I, steering diode (an array's) from (vf, vf_i) with
    N = 1. The datasheet's clamping voltage is for its highest breakdown (vbr_max when given); with one
    point NBV is 1."""
    vt = 0.02585
    ibr, top = m.get("vbr_i", 1e-3), m.get("vbr_max") or m["vbr"]
    vf = (lambda i: m["vf"] + vt * math.log(i / m.get("vf_i", 0.01))) if m.get("steer", True) else (lambda i: 0.0)
    pts = sorted(m["clamp"])
    (i1, v1), (i2, v2) = pts[0], pts[-1]
    a1, a2 = vt * math.log(i1 / ibr), vt * math.log(i2 / ibr)
    y1, y2 = v1 - vf(i1) - top, v2 - vf(i2) - top
    if i1 == i2 or i1 == ibr:   # one point (or none to fit a slope from): NBV 1, the resistance through the top one
        return 1.0, max((y2 - a2) / i2, 0.0)
    rs = (y2 - y1 * a2 / a1) / (i2 - i1 * a2 / a1)
    nbv = (y1 - rs * i1) / a1
    return max(nbv, 1.0), max(rs, 0.0)


def _diode_is(vf, i, n=1.0):
    return i / math.exp(vf / (n * 0.02585))


def netlist(B: Board, c: dict, i: int, vbus_src: str, extra=None) -> list:
    """One copy (suffix __i) of the board under case c; vbus_src is the source's waveform, extra(i)
    any lines the analysis adds (a strike, a gate drive)."""
    L, t = [], c["temp"]
    at = lambda m, ref: m["value"] * (1 + (m["tol"] or 0) * c["tol"].get(ref, 0.0))   # noqa: E731
    for ref, m in sorted(B.models.items()):
        k, nm = m["kind"], f"{ref}__{i}"
        if k in "RCL":
            a, b = (_node(x, i) for x in m["nets"])
            if k == "C":
                L += [f"C{nm} {a} {nm}_esr {at(m, ref):.6g}", f"RESR{nm} {nm}_esr {b} {ESR}"]
            else:
                L.append(f"{k}{nm} {a} {b} {at(m, ref) if k != 'R' or m['tol'] else m['value']:.6g}")
        elif k == "led":
            L.append(f"D{nm} {_node(m['a'], i)} {_node(m['k'], i)} DLED temp={t:g}")
        elif k == "D":
            if m["vf"] is None:
                L.append(f"D{nm} {_node(m['a'], i)} {_node(m['k'], i)} DGEN temp={t:g}")
            else:
                bv = f" BV={m['vrrm']:g}" if m.get("vrrm") else ""
                L += [f".model D{nm} D(IS={_diode_is(m['vf'], m['vf_i'] or 1.0):.4g} N=1 RS=0.01{bv})",
                      f"D{nm} {_node(m['a'], i)} {_node(m['k'], i)} D{nm} temp={t:g}"]
        elif k == "motor" and "r" in m:
            L += [f"R{nm} {_node(m['p'], i)} {nm}_w {m['r']:g}", f"L{nm} {nm}_w {_node(m['n'], i)} {m['l']:g}"]
        elif k == "nmos" and "rds_on" in m:
            kp = 1.0 / (m["rds_on"] * max(m["rds_vgs"] - m["vth"], 0.1))
            d, g, s = (_node(m[x], i) for x in "dgs")
            L += [f".model M{nm} NMOS(LEVEL=1 VTO={m['vth']:g} KP={kp:.4g})",
                  f"M{nm} {d} {g} {s} {s} M{nm} temp={t:g}", f"DB{nm} {s} {d} DGEN temp={t:g}"]
        elif k == "tvs":
            nbv, rs = _fit_tvs(m)
            vb, gn = _node(m["vbus"], i), _node(m["gnd"], i)
            vbr = m["vbr"] + ((m.get("vbr_max") or m["vbr"]) - m["vbr"]) * (c["tol"].get(ref, 0.0) + 1) / 2
            L += [f".model DZ{nm} D(IS=1e-14 BV={vbr:.6g} IBV={m.get('vbr_i', 1e-3):g} NBV={nbv:.4g} RS={rs:.4g})",
                  f"DZ{nm} {gn} {vb} DZ{nm} temp={t:g}"]
            if m["io"]:
                L.append(f".model DS{nm} D(IS={_diode_is(m['vf'], m.get('vf_i', 0.01)):.4g} N=1)")
            for j, io in enumerate(m["io"]):
                L += [f"DU{nm}_{j} {_node(io, i)} {vb} DS{nm} temp={t:g}",
                      f"DD{nm}_{j} {gn} {_node(io, i)} DS{nm} temp={t:g}"]
        elif k == "ldo":
            vo = m["vnom"] * (1 + (m["tol"] + m["tc"] * abs(t - 25)) * c["tol"].get(ref, 0.0))
            vi, gn = _node(m["vin"], i), _node(m["gnd"], i)
            out = _node(m["vout"], i)   # a pass element: what leaves the input is what reaches the output
            L.append(f"B{nm} {vi} {out} I=max(0, min({m['ilim']:g}, {1 / LDO_ROUT:g}*(min({vo:.6g}, "
                     f"V({vi},{gn})-{m['vdo']:g})-V({out},{gn}))))")
        elif k == "usb":
            L += [f"VSRC__{i} src__{i} 0 {vbus_src}", f"RCAB__{i} src__{i} cab__{i} {c['cable_r']:.4g}",
                  f"LCAB__{i} cab__{i} {_node(m['vbus'], i)} {c['cable_l']:.4g}"]
    for n, a in sorted(B.it.get("loads", {}).items()):
        nom = B.it["rails"].get(n, (None,))[0]
        if nom and a > 0 and n in B.nets:
            L.append(f"RLOAD{_node(n, i)} {_node(n, i)} 0 {nom / (a * c['load']):.6g}")
    return L + (extra(i) if extra else [])


# rshunt: 1 nA per volt from every node, below any part's leakage. It keeps a node that only
# junctions touch (a switch whose load isn't modelled) from stalling the solver when cold.
_MODELS = [".model DGEN D(IS=1e-14 N=1 RS=0.1)", ".model DLED D(IS=1e-19 N=2 RS=5)", ".options rshunt=1e9"]


def simulate(B: Board, copies: list, analysis: str) -> dict:
    """Run copies [(case, vbus_src, extra)] in one ngspice call; {vector: values} with time."""
    lines = ["* boardman circuit properties"] + _MODELS
    for i, (c, src, extra) in enumerate(copies):
        lines += netlist(B, c, i, src, extra)
    with tempfile.TemporaryDirectory(prefix="tw_circ_") as tmp:
        vec = SIM._run_worker(lines + [".end"], analysis, Path(tmp), 600)["vectors"]
    return {k.lower(): v["re"] for k, v in vec.items() if v.get("re")}


def _v(vec, net, i):
    n = _node(net, i)
    return [0.0] if n == "0" else vec.get(n.lower())


# ----------------------------------------------------------------------------- the analyses
def dc(B: Board, cases: list) -> list:
    """{net: V} per case: the board in steady state, VBUS at the case's level."""
    vec = simulate(B, [(_case(B, d), f"DC {_case(B, d)['vbus']:.6g}", None) for d in cases], "op")
    return [{n: _v(vec, n, i)[0] for n in B.nets if _v(vec, n, i)} for i in range(len(cases))]


def hot(B: Board, cases: list) -> list:
    """Plug-in: VBUS steps from 0 through the cable. Peak per net, and the inrush charge (what the
    source gave beyond the steady current, over the run)."""
    copies = [(c := _case(B, d), f"PWL(0 0 {USB['rise_s']:g} {c['vbus']:.6g})", None) for d in cases]
    vec = simulate(B, copies, f"tran {HOT_STEP:g} {HOT_S:g} 0 {HOT_STEP:g}")
    t, out = vec["time"], []
    for i in range(len(cases)):
        cur = [-x for x in vec[f"vsrc__{i}#branch"]]
        q = sum((cur[j] + cur[j + 1]) / 2 * (t[j + 1] - t[j]) for j in range(len(t) - 1)) - cur[-1] * t[-1]
        out.append({"peak": {n: max(_v(vec, n, i)) for n in B.nets if _v(vec, n, i)}, "charge": q})
    return out


def esd(B: Board, kv: float) -> list:
    """An IEC 61000-4-2 contact strike on each data line, both polarities, with the board powered."""
    m = B.models[B.usb[0]]
    shots = [(ln, s) for ln in m["lines"] for s in (1, -1)]
    pwl = " ".join(f"{t:g} {a * kv / 8.0:g}" for t, a in IEC_8KV)
    def strike(ln, s):   # a current source pushes the strike into the line (s = 1) or pulls it out
        return lambda i: [f"IESD__{i} {'0 ' + _node(ln, i) if s > 0 else _node(ln, i) + ' 0'} PWL({pwl})"]
    copies = [(_case(B, ()), "DC 5", strike(ln, s)) for ln, s in shots]
    vec = simulate(B, copies, "tran 5e-11 2e-07 0 5e-11")
    return [{"line": ln, "polarity": s, "peak": max((s * x for x in _v(vec, ln, i)), default=0.0)}
            for i, (ln, s) in enumerate(shots)]


def motor_run(B: Board, cases: list, ref: str) -> list:
    """The motor switched on for MOTOR on_s, then off: each net's low and high, and the rails after."""
    m, fet = B.models[ref], _switch(B, ref)
    drive, high = _gate_drive(B, fet)
    on, off = 10e-6, 10e-6 + MOTOR["on_s"]
    extra = lambda i: [f"VDRV__{i} {_node(drive, i)} 0 PWL(0 0 {on:g} 0 {on + 1e-7:g} {high:g} "   # noqa: E731
                       f"{off:g} {high:g} {off + 1e-7:g} 0)"]
    copies = [(c := _case(B, d), f"DC {c['vbus']:.6g}", extra) for d in cases]
    vec = simulate(B, copies, f"tran 1e-06 {off + MOTOR['off_s']:g} 0 1e-07")
    t, out = vec["time"], []
    for i in range(len(cases)):
        row = {"low": {}, "high": {}, "before": {}, "after": {}}
        for n in B.nets:
            v = _v(vec, n, i)
            if not v or len(v) < 2:
                continue
            during = [x for x, tt in zip(v, t) if on < tt <= off]
            row["low"][n], row["high"][n] = min(during), max(v)
            row["before"][n], row["after"][n] = v[0], v[-1]
        out.append(row)
    return out


def _switch(B: Board, motor: str) -> str | None:
    nets = {B.models[motor]["p"], B.models[motor]["n"]}
    return next((r for r, x in B.models.items() if x["kind"] == "nmos" and x["d"] in nets), None)


def _gate_drive(B: Board, fet: str) -> tuple:
    """The net the firmware drives the switch from (through a gate resistor), and its high level."""
    g = B.models[fet]["g"]
    up = next((n for r, x in B.models.items() if x["kind"] == "R" and g in x["nets"]
               for n in x["nets"] if n != g and n not in _GROUNDS), g)
    drv = next((r for r, p in B.parts.items() for q in p.get("pins", {}).values()
                if q["net"] == up and q.get("type") in ("output", "bidirectional", "tri_state")), None)
    sup = B.supplies(drv) if drv else []
    if not (sup and sup[0] in B.it["rails"]):
        B.assume(fet, "gate drive", "the level its driver swings to: no driving chip with a rail found, "
                 "3.3 V used", "motor")
    return up, B.it["rails"][sup[0]][0] if sup and sup[0] in B.it["rails"] else 3.3


# ----------------------------------------------------------------------------- properties
def _limits(B: Board) -> list:
    """(net, lo, hi, why) every solved net must keep: intent nets ranges, regulator inputs, IC supplies."""
    out = [(n, lo, hi, f"intent nets.{n}") for n, (lo, hi) in B.it.get("nets", {}).items() if n in B.nets]
    for ref in sorted(B.parts):
        d = B.data(ref)
        m = B.models.get(ref, {})
        if m.get("kind") == "ldo" and d.get("vin_max"):
            out.append((m["vin"], 0.0, d["vin_max"], f"{ref} vin_max (operating)"))
        if d.get("v_abs"):
            out += [(n, -0.3, d["v_abs"], f"{ref} v_abs (absolute max)") for n in B.supplies(ref)]
        elif B.supplies(ref):
            B.assume(ref, "v_abs", f"absolute maximum supply voltage: {', '.join(B.supplies(ref))} not "
                     "checked against it", "dc", note="not checked")
    return out


def _outside(volts: dict, limits, which=None) -> list:
    return [f"{n} {volts[n]:.4g} V outside [{lo:g}, {hi:g}] ({why})" for n, lo, hi, why in limits
            if n in volts and (which is None or n in which) and not lo - 1e-6 <= volts[n] <= hi + 1e-6]


def _memo(run):
    """run(cases) -> results, remembered per case; the cases not seen yet go to ngspice in one call."""
    memo = {}

    def f(cases):
        todo = [c for c in dict.fromkeys(cases) if c not in memo]
        if todo:
            memo.update(zip(todo, run(todo)))
        return [memo[c] for c in cases]
    return f


def _shrunk(fails, case) -> str:
    if fails(()):   # the board itself, before any deviation: nothing to shrink
        return "shrunk to: nominal (fails with every part at its value, 5 V, 25 °C)"
    small = P.shrink(list(case), lambda h: fails(tuple(h)), budget=SHRINK_SIMS)
    show = [d[0] if d[0] != "tol" else f"{d[1]} at {d[2]:+.2f} of its tolerance" for d in small]
    vals = {d[0]: d[1] for d in small if d[0] != "tol"}
    return "shrunk to: " + (", ".join(f"{k} = {v:.4g}" if k in vals else k
                                      for k, v in ((s, vals.get(s)) for s in show)) or "nominal")


def _prop(results, name, template, catches, area, fn, B):
    row = {"name": name, "template": template, "layer": "circuit", "catches": catches}
    gone = [m for a in (area if isinstance(area, tuple) else (area,)) for m in B.blocked(a)]
    if gone:
        row.update(passed=None, missing="; ".join(sorted({f"{m['part']} {m['key']} ({m['why']})" for m in gone})))
    else:
        try:
            got = fn()
            row.update(passed=True, **(got if isinstance(got, dict) else {"cases": got}))
            notes = sorted({f"{m['part']} {m['key']} ({m['note']}: {m['why']})" for a in
                            (area if isinstance(area, tuple) else (area,)) for m in B.missing
                            if m["for"] == a and m.get("note") and m["note"] is not True})
            if notes:
                row["unchecked"] = notes
        except AssertionError as e:   # PropertyFailure, or a single check's own
            row.update(passed=False, failure=str(e))
        except RuntimeError as e:     # the simulation itself didn't finish: not run, not passed
            row.update(passed=None, not_run=str(e))
    results.append(row)


def _sampled(B, run, check, seeds, first=()):
    """bounded: the cases in first (the supply's corners), then for_all over seeded cases, all simulated in one batch (run is _memo'd); a failing
    case is shrunk towards nominal, each shrink step one more ngspice run."""
    off = P._seed_offset()
    cases = [*first] + [sample(B, random.Random(s + off)) for s in seeds]
    run(cases)

    def one(case):
        bad = check(case, run([case])[0])
        if bad:
            raise AssertionError("; ".join(bad))
    try:
        for c in first:
            try:
                one(c)
            except AssertionError as e:
                raise P.PropertyFailure(f"bounded broken at a corner of the supply: {e}\n  case: {c}") from None
        return len(first) + P.for_all(lambda rng: sample(B, rng), one, seeds=seeds, template="bounded")
    except P.PropertyFailure as e:
        first = next(c for c in cases if check(c, run([c])[0]))
        raise P.PropertyFailure(f"{e}\n  {_shrunk(lambda c: bool(check(c, run([c])[0])), first)}") from None


def circuit_layer(schematic: str, intent, seeds=CIRCUIT_SEEDS) -> tuple[list, dict]:
    """Every property the templates can state about this board's circuits, with what it couldn't run."""
    from ..checks.design_check import load_intent
    it = load_intent(intent, schematic)
    B = Board(schematic, it)
    res = []
    if "temp_c" not in B.env:
        B.missing.append({"part": "intent", "key": "environment.temp_c", "why": "the temperature range the board "
                          "lives in: every case runs at 25 °C", "for": "dc", "note": True})
    if B.tol_assumed:
        B.missing.append({"part": "intent", "key": "tolerance." + "/".join(B.tol_assumed), "why": "tolerances: "
                          "the defaults (R 1 %, C 10 %, L 20 %) are used", "for": "dc", "note": True})
    limits = _limits(B)
    rails = [n for n in B.it["rails"] if n in B.nets and any(m.get("vout") == n for m in B.models.values())]

    # nothing_lost: the generator's own bookkeeping. Every part is modelled or listed with a reason.
    _prop(res, "nothing_lost", "nothing_lost", "a part silently dropped from the circuit model", "none",
          lambda: P.nothing_lost(lambda _: sorted(B.models) + sorted(B.left_out),
                                 lambda rng: sorted(r for r in B.parts if not r.startswith("#")), seeds=range(1)), B)
    if not B.usb:
        B.missing.append({"part": "board", "key": "USB connector", "why": "no supply to stress: the supply "
                          "checks need a USB connector (other connectors are not generated yet)", "for": "dc"})

    run_dc = _memo(lambda cs: dc(B, cs))
    _prop(res, "rails_in_range", "bounded", "a rail or a chip's supply that leaves its range at some supply "
          "voltage, load, part tolerance or temperature", "dc",
          lambda: _sampled(B, run_dc, lambda c, v: _outside(v, limits), seeds,
                           corners(vbus=USB["vbus"], load=(0.1, 1.0), cable_r=USB["cable_r"])), B)

    def mono():
        def pairs(rng):
            a = list(sample(B, rng))
            lo, hi = sorted(rng.uniform(*USB["vbus"]) for _ in range(2))
            return tuple(a[1:]) + (("vbus", lo),), tuple(a[1:]) + (("vbus", hi),)
        return P.monotonic(lambda c: tuple(run_dc([c])[0][n] for n in rails),
                           pairs, eps=EPS, seeds=list(seeds)[:4])
    _prop(res, "rail_follows_supply", "monotonic", "a rail that rises when the supply falls (a regulator fed "
          "from its output side, a reversed diode in the power path)", "dc", mono, B)

    def more_load():
        def case(rng):
            return tuple(d for d in sample(B, rng) if d[0] != "load") + (("load", 0.3),)
        heavier = lambda c: tuple(d for d in c if d[0] != "load") + (("load", 1.0),)   # noqa: E731
        f = lambda c: tuple(run_dc([c])[0][n] for n in rails)   # noqa: E731
        return P.metamorphic(f, case, change=heavier, expect=lambda a, b: all(y <= x + EPS for x, y in zip(a, b)),
                             seeds=list(seeds)[:4])
    _prop(res, "more_load_never_raises_a_rail", "metamorphic", "a load wired to the wrong rail, or a "
          "regulator that overshoots under load", "dc", more_load, B)

    _prop(res, "deterministic", "deterministic", "a model that depends on something outside the case "
          "(a leftover node, an unseeded value)", "dc",
          lambda: P.deterministic(lambda c: dc(B, [c])[0], lambda rng: sample(B, rng), seeds=range(2)), B)

    if B.usb:
        caps = {r: m for r, m in B.models.items() if m["kind"] == "C" and m.get("rating")}
        run_hot = _memo(lambda cs: hot(B, cs))
        stiff = corners(vbus=USB["vbus"][1:], load=(0.1,), cable_l=USB["cable_l"], cable_r=USB["cable_r"])

        absmax = [x for x in limits if "absolute" in x[3]]

        def hot_ok(c, h):
            bad = _outside(h["peak"], absmax)
            for r, m in caps.items():
                a, b = (h["peak"].get(n, 0.0) for n in m["nets"])
                if abs(a - b) > m["rating"]:
                    bad.append(f"{r} {abs(a - b):.3g} V across a {m['rating']:g} V capacitor")
            return bad
        _prop(res, "hot_plug_peak", "bounded", "plugging in rings the cable against the input capacitors past "
              "a part's absolute maximum (a regulator input, a capacitor, a chip's supply)", "dc",
              lambda: _sampled(B, run_hot, hot_ok, seeds, stiff), B)
        _prop(res, "inrush_charge", "bounded", "more capacitance on VBUS than USB lets a device charge at once",
              "dc", lambda: _sampled(B, run_hot, lambda c, h: [
                  f"{h['charge'] * 1e6:.1f} µC drawn at plug-in, USB allows {USB['inrush_c'] * 1e6:g} µC"]
                  if h["charge"] > USB["inrush_c"] else [], seeds, stiff), B)

        def strike():
            kv = max(B.env.get("esd_kv", 0.0), USB["esd_kv"])   # the intent can raise the strike, not lower it
            m, bad = B.models[B.usb[0]], []
            clamps = {io: r for r, x in B.models.items() if x["kind"] == "tvs" for io in x["io"] or [x["vbus"]]}
            for ln in m["lines"]:
                rated = B.data(clamps[ln]).get("esd_kv") if ln in clamps else None
                if ln not in clamps:
                    bad.append(f"{ln}: nothing clamps it")
                elif rated is None:
                    bad.append(f"{ln}: {clamps[ln]} has no ESD rating (esd_kv)")
                elif rated < kv:
                    bad.append(f"{ln}: {clamps[ln]} is rated {rated:g} kV, the strike is {kv:g} kV")
            shots = esd(B, kv)
            for s in shots:
                if s["line"] not in clamps:
                    bad.append(f"{s['line']} reaches {s['polarity'] * s['peak']:.0f} V with nothing to clamp it")
                    continue
                vmax = max(v for _, v in B.data(clamps[s["line"]])["clamp"])
                if s["peak"] > vmax:    # the clamp isn't what holds the line: a series part, a long path
                    bad.append(f"{s['line']} reaches {s['polarity'] * s['peak']:.1f} V, past {clamps[s['line']]}'s "
                               f"highest clamping voltage of {vmax:g} V")
            if bad:
                raise AssertionError("; ".join(bad))
            ic = [r for r in B.parts if any(p["net"].lstrip("/") in m["lines"] and p.get("type") != "passive"
                                            for p in B.parts[r].get("pins", {}).values()) and r not in clamps.values()
                  and B.models.get(r, {}).get("kind") != "usb"]
            peak = max(s["peak"] for s in shots)
            note = (f"the clamps hold, peak {peak:.1f} V on the lines at {kv:g} kV; what then reaches "
                    f"{', '.join(ic)} needs its pins' strike limit, which its datasheet gives only as HBM "
                    "(a 1.5 kΩ source, not the gun's 330 Ω)") if ic else None
            return {"cases": len(shots), **({"unchecked": [note]} if note else {})}
        _prop(res, "esd_on_data_lines", "bounded", "a USB data line with no clamp, or a clamp rated below the "
              "strike", "esd", strike, B)

    for mot in B.motors:
        fet = _switch(B, mot)
        if not fet:
            B.missing.append({"part": mot, "key": "switch", "why": "no N-MOSFET drives it", "for": "motor"})
        run_m = _memo(lambda cs, mot=mot: motor_run(B, cs, mot))
        diode = next((r for r, x in B.models.items()   # a plain diode, or a zener / TVS, across the motor
                      if {x.get("a", x.get("gnd")), x.get("k", x.get("vbus"))} == {B.models[mot]["p"], B.models[mot]["n"]}
                      and x["kind"] in ("D", "tvs") and not x.get("io")), None)

        def start_ok(c, r, fet=fet):
            bad = [x + " while the motor starts" for x in _outside(r["low"], [l for l in limits if "nets." in l[3]])]
            vgs, high = B.data(fet).get("vgs_max"), _gate_drive(B, fet)[1]
            if vgs is None:
                B.assume(fet, "vgs_max", "gate rating: the gate drive is not checked against it", "motor",
                         note="not checked")
            elif high > vgs:
                bad.append(f"{fet} gate driven to {high:g} V, rated {vgs:g} V")
            return bad

        def fly_ok(c, r, fet=fet, diode=diode, mot=mot):
            f, bad = B.models[fet], []
            vd = r["high"].get(f["d"], 0.0) - r["low"].get(f["s"], 0.0)
            if vd > f["vds_max"]:
                bad.append(f"{fet} drain reaches {vd:.3g} V at turn-off, rated {f['vds_max']:g} V"
                           + ("" if diode else f" (no diode across {mot})"))
            if diode and B.models[diode].get("vrrm") and vd > B.models[diode]["vrrm"]:
                bad.append(f"{diode} sees {vd:.3g} V reverse, rated {B.models[diode]['vrrm']:g} V")
            return bad

        def undo(c, r):
            return [f"{n} was {r['before'][n]:.4g} V before the motor ran, {r['after'][n]:.4g} V after"
                    for n in rails if abs(r["after"].get(n, 0) - r["before"].get(n, 0)) > 0.01]
        seeds_m = list(seeds)[:4]
        _prop(res, f"{mot}_start_keeps_rails", "bounded", "a motor's stall current that pulls a rail out of "
              "range (too little input capacitance, a weak regulator)", "motor",
              lambda: _sampled(B, run_m, start_ok, seeds_m), B)
        _prop(res, f"{mot}_flyback", "bounded", "a motor's flyback at turn-off past the switch's or the "
              "diode's rating (no flyback diode, or one the wrong way)", "motor",
              lambda: _sampled(B, run_m, fly_ok, seeds_m), B)
        _prop(res, f"{mot}_on_then_off", "undoes", "a node left latched after the motor runs (a body diode "
              "conducting into a rail, a regulator stuck in current limit)", "motor",
              lambda: _sampled(B, run_m, undo, seeds_m), B)
    info = {"missing_data": [{**m, "note": "assumed, still run"} if m.get("note") is True else m for m in B.missing],
            "not_modelled": {**B.left_out, **{r: m["open"] for r, m in B.models.items() if "open" in m}},
            "not_simulated": NOT_SIMULATED}
    return res, info


NOT_SIMULATED = [
    "capacitance falling with DC bias and temperature (X5R / X7R): only the part's tolerance is applied",
    "a linear regulator's current limit, unless parts.<ref>.i_lim gives it, and its start-up delay",
    "PCB trace inductance on the data lines: the strike meets the clamp and the chip at one node",
    "what a strike does inside the chip: its datasheet gives HBM only",
    "polyfuse trip time and heating",
    "the motor's back-EMF while it spins: only its winding (R, L) is modelled",
]
