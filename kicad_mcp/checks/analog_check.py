"""Analog checks with ngspice beyond the DC operating point: what a filter does across frequency,
how well channels match, how much noise reaches a converter, what the input protection does when
someone puts 30 V on a terminal, and what every chip pin sees while the rails come up.

check_voltages, worst_case and check_stress solve the circuit at DC only. A wrong capacitor in an
anti-aliasing filter, an LC rail filter that rings, a reference filtered too little, a TVS that
clips the signal it protects, or a reference that powers up before the converter it feeds all
pass a DC check. These checks run the same solved netlist (rails from check_voltages, missing
diode models handled the same way) through ngspice's ac, noise, dc-sweep and tran analyses,
judged against the intent's "analog" section:

"analog": {
  "models":  {"D1":  {"kind": "tvs", "vbr": 6.4, "rs": 1, "cj_pf": 500},    # parts with no SPICE model
              "FB1": {"kind": "bead", "z_ohm": 600, "at_hz": "100meg", "r_dc": 0.15},
              "U5":  {"kind": "source", "pin": "Vout", "volts": 2.5, "r_out": 0.1,
                      "noise_nv": 120, "flicker_hz": 10},                     # a reference, as a source
              "U2":  {"kind": "clamp", "pins": ["AIN0P", "AIN0N"], "high": "AVDD", "low": "GND"},
              "U7":  {"kind": "input", "pins": ["PA0"], "c_pf": 5},          # an MCU pin that only reads
              "JP1": {"kind": "short"}, "D7": {"kind": "diode", "is": "1e-14", "n": 1, "bv": 30}},
  "tempco":  {"R": "100ppm", "R12": "25ppm", "C": "30ppm"},   # per kind or per ref, for temperature
  "temperature": [-40, 85],                 # °C; 25 is always run as well
  "monte_carlo": {"runs": 200, "seed": 1},  # optional: spread and yield next to the worst case
  "ac":      {"CH1": {"in": ["AIN1P", "AIN1N"], "out": ["ADC1P", "ADC1N"], "f3db": "1k±20%",
                      "gain_db": "0±0.2", "atten_db": {"16k": 20}, "peak_db": 0.5,
                      "phase_deg": {"100": [-10, 0]}, "passband": 10, "sweep": [1, "1meg"],     # passband: 1 Hz if not given
                      "hold": {"AGND_IN": 0}, "vcm": 0}},
  "match":   [{"items": ["CH1", "CH2", "CH3", "CH4"], "at": 100, "gain_db": 0.05, "phase_deg": 0.5}],
  "noise":   {"CH1": {"out": ["ADC1P", "ADC1N"], "in": ["AIN1P", "AIN1N"], "band": [0.1, "1k"],
                      "max_uv": 2, "extra_uv": {"ADS131M04 at 1 kSPS, gain 1": 1.9}}},
  "clamp":   {"AIN1P": {"out": "ADC1P", "range": [-30, 30], "out_limit": [-1.5, 3.6],
                        "max_ma": {"R11": 10}, "max_in_ma": 100, "linear": [-1.2, 1.2],
                        "linear_err_mv": 1, "hold": {"AIN1N": 0}}},
  "startup": {"rails": {"+5V": {"rise_ms": 1}, "AVDD": {"delay_ms": 2, "rise_ms": 1},
                        "U5": {"delay_ms": 0.2, "rise_ms": 0.5}},
              "stop_ms": 20, "margin_v": 0.3, "settle": {"VREF": {"by_ms": 10, "to": "2.5±0.1%"}},
              "inrush_a": {"+5V": 0.5}}
}

What each check finds (check names as they appear in findings):
  ac_gain / ac_f3db / ac_atten / ac_peak / ac_phase   a filter's response from "in" to "out": the
        passband gain, the -3 dB corner, the attenuation at a frequency (aliasing at Nyquist, a
        switcher's frequency on a rail), peaking anywhere (an LC filter that amplifies), phase.
        Each over its parts' tolerance corners (and every temperature): one run per part to see
        which way it pushes the metric, then the two corners per metric.
  match_gain / match_phase   the worst difference between any two channels at one frequency, from
        each channel's own corners (exact when the channels share no parts, safe when they do).
  noise      ngspice's noise analysis (resistor thermal noise, diode shot noise, the models'
        noise) integrated over the band at "out", the declared noise of "source" models
        (white plus 1/f below flicker_hz) through the circuit's own transfer, plus extra_uv
        (a converter's own noise from its datasheet), all root-sum-square. Nominal parts, at
        the hottest temperature.
  clamp_out / clamp_current / clamp_in_current / clamp_linear   a DC sweep of "in" over "range": the
        protected pin stays in out_limit, the named resistors and the input carry at most their
        current, and inside "linear" the output follows the input (a TVS whose breakdown sits
        inside the signal range clips the signal it protects).
  startup_pin / startup_settle / inrush   a transient with the rails ramped as given: every chip
        pin stays within margin_v of the chip's own supply and ground at every moment (a
        reference that comes up before the converter's supply drives current into its ESD
        diodes), named nets settle into range by a time, and each rail's peak charging current.

A part with no SPICE model and no intent model is left out. When "out" can't be reached from "in"
through modelled parts, a net on the way is touched by a chip pin with no model (one that may
drive it, or an input whose capacitance and protection would be missing), a two or three pin part
with no model sits on it (a TVS, a bead, a jumper), an item names a net the circuit doesn't have,
or ngspice gives no answer for it, the item is reported in "needs" as unchecked and fails, never
passed. The power-up check is the exception: pins on nets that an unmodelled part drives can't be
judged and are counted in "notes" (a board with an MCU always has some). An
"input" model says a chip's pins only read (with their capacitance and leakage resistance to
"to", GND by default), which is how an MCU's ADC or GPIO pin on a filter gets checked. Vendor models go on the symbol with KiCad's own
Sim.Library / Sim.Name fields; analog.models is a quick stand-in when there is none.
"""
from __future__ import annotations

import cmath
import math
import random
import re
import statistics
from pathlib import Path

from . import check_voltages as CV
from . import simulate as SIM
from . import verdict as VD
from ..app import mcp

KEYS = ("analog",)
SECTION_KEYS = ("models", "tempco", "temperature", "monte_carlo", "ac", "match", "noise", "clamp", "startup")
_KINDS = {"diode": ("is", "n", "rs", "bv", "ibv", "cj_pf"),
          "tvs": ("vbr", "rs", "cj_pf", "is", "bidirectional"),
          "bead": ("z_ohm", "at_hz", "r_dc"),
          "source": ("pin", "volts", "r_out", "noise_nv", "flicker_hz"),
          "clamp": ("pins", "high", "low"),
          "input": ("pins", "c_pf", "r_ohm", "to"),
          "short": ()}
_AC_KEYS = ("in", "out", "f3db", "gain_db", "atten_db", "peak_db", "phase_deg", "passband", "sweep", "hold",
            "vcm", "dc")
_NOISE_KEYS = ("out", "in", "band", "max_uv", "max_uvpp", "extra_uv", "hold", "vcm")
_CLAMP_KEYS = ("out", "range", "out_limit", "max_ma", "max_in_ma", "linear", "linear_err_mv", "gain", "hold")
_START_KEYS = ("rails", "stop_ms", "margin_v", "settle", "inrush_a", "default_rise_ms")
_DRIVES = CV._DRIVES
_TNOM = 25.0
_K = 1.380649e-23
_PTS_DEC = 50          # ac / noise points per decade
_MAX_COPIES = 4000     # circuit copies in one ngspice run
_PP_PER_RMS = 6.6      # peak-to-peak of Gaussian noise, the convention reference datasheets use


# ============================================================================= intent
def parse_intent(it: dict, net, ref, num, dictv, only) -> dict:
    """The "analog" key of an intent, checked (net/ref/num/dictv/only: load_intent's helpers)."""
    from .design_check import _want
    raw = dictv(it.get("analog", {}), "analog")
    only(raw, SECTION_KEYS, "analog")
    an = {"models": {}, "tempco": {}, "temperature": [], "monte_carlo": None, "ac": {}, "match": [],
          "noise": {}, "clamp": {}, "startup": None, "_raw": raw}

    def nets(v, what, pair_ok=True):
        if isinstance(v, str):
            return [net(v, what)]
        if pair_ok and isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(x, str) for x in v):
            a, b = (net(x, what) for x in v)
            if a == b:
                raise ValueError(f"{what}: the two nets of a pair must differ, got {v!r}")
            return [a, b]
        raise ValueError(f"{what}: give a net name" + (" or [plus, minus]" if pair_ok else "") + f", got {v!r}")

    def freq(v, what):
        f = num(v, what)
        if not 0 < f <= 1e12:
            raise ValueError(f"{what}: a frequency above 0 Hz, got {v!r}")
        return f

    def pos(v, what, zero=False):
        x = num(v, what)
        if x < 0 or (x == 0 and not zero):
            raise ValueError(f"{what}: must be {'>= 0' if zero else 'above 0'}, got {v!r}")
        return x

    def holds(v, what):
        return {net(n, f"{what}.hold"): num(x, f"{what}.hold[{n!r}]") for n, x in dictv(v, f"{what}.hold").items()}

    def band(v, what):
        if not isinstance(v, (list, tuple)) or len(v) != 2:
            raise ValueError(f"{what}: give [fstart, fstop], got {v!r}")
        a, b = freq(v[0], what), freq(v[1], what)
        if a >= b:
            raise ValueError(f"{what}: fstart must be below fstop, got {v!r}")
        return a, b

    for r, v in dictv(raw.get("models", {}), "analog.models").items():
        v = dictv(v, f"analog.models[{r!r}]")
        kind = v.get("kind")
        if kind not in _KINDS:
            raise ValueError(f"analog.models[{r!r}].kind: one of {list(_KINDS)}, got {kind!r}")
        only(v, ("kind",) + _KINDS[kind], f"analog.models[{r!r}]")
        w = f"analog.models[{r!r}]"
        m = {"kind": kind}
        for k in ("is", "n", "rs", "bv", "ibv", "vbr", "z_ohm", "at_hz", "r_dc", "r_out", "noise_nv", "flicker_hz"):
            if k in v:
                m[k] = pos(v[k], f"{w}.{k}", zero=k in ("rs", "r_dc", "noise_nv", "flicker_hz"))
        if "cj_pf" in v:
            m["cj_pf"] = pos(v["cj_pf"], f"{w}.cj_pf", zero=True)
        if "volts" in v:
            m["volts"] = num(v["volts"], f"{w}.volts")
        if "bidirectional" in v:
            if not isinstance(v["bidirectional"], bool):
                raise TypeError(f"{w}.bidirectional: true or false")
            m["bidirectional"] = v["bidirectional"]
        if kind == "tvs" and "vbr" not in m:
            raise ValueError(f"{w}: give vbr, the breakdown voltage (VBR at its test current) from the datasheet")
        if kind == "bead" and "z_ohm" not in m:
            raise ValueError(f"{w}: give z_ohm, the impedance at at_hz (default 100 MHz) from the datasheet")
        if kind == "source":
            if "pin" not in v or "volts" not in m:
                raise ValueError(f"{w}: give pin (the output pin's number or name) and volts")
            if not isinstance(v["pin"], (str, int)) or isinstance(v["pin"], bool):
                raise TypeError(f"{w}.pin: a pin number or name")
            m["pin"] = str(v["pin"])
        if kind == "input":
            ps = v.get("pins")
            if ps is not None and (not isinstance(ps, list) or not ps or
                                   not all(isinstance(p, (str, int)) and not isinstance(p, bool) for p in ps)):
                raise ValueError(f"{w}.pins: a list of pin numbers or names (leave it out for every pin)")
            m["pins"] = [str(p) for p in ps] if ps is not None else None
            for k in ("c_pf", "r_ohm"):
                if k in v:
                    m[k] = pos(v[k], f"{w}.{k}")
            m["to"] = net(v.get("to", "GND"), f"{w}.to")
        if kind == "clamp":
            ps = v.get("pins")
            if not isinstance(ps, list) or not ps or not all(isinstance(p, (str, int)) for p in ps):
                raise ValueError(f"{w}.pins: a list of the protected pins' numbers or names")
            m["pins"] = [str(p) for p in ps]
            if "high" not in v:
                raise ValueError(f"{w}: give high, the supply net the pins clamp to")
            m["high"] = net(v["high"], f"{w}.high")
            m["low"] = net(v.get("low", "GND"), f"{w}.low")
        an["models"][ref(r, "analog.models")] = m

    for k, v in dictv(raw.get("tempco", {}), "analog.tempco").items():
        if k not in ("R", "C"):
            ref(k, "analog.tempco")
        s = str(v).strip().lower()
        mm = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*ppm(?:/c|/°c)?", s)
        if not mm:
            raise ValueError(f"analog.tempco[{k!r}]: like '100ppm', got {v!r}")
        an["tempco"][k] = float(mm.group(1)) * 1e-6

    temps = raw.get("temperature", [])
    if not isinstance(temps, list):
        raise TypeError("analog.temperature: a list of °C, like [-40, 85]")
    for t in temps:
        x = num(t, "analog.temperature")
        if not -60 <= x <= 200:
            raise ValueError(f"analog.temperature: -60 to 200 °C, got {t!r}")
        an["temperature"].append(x)

    if "monte_carlo" in raw:
        mc = dictv(raw["monte_carlo"], "analog.monte_carlo")
        only(mc, ("runs", "seed"), "analog.monte_carlo")
        runs, seed = mc.get("runs", 200), mc.get("seed", 1)
        if isinstance(runs, bool) or not isinstance(runs, int) or not 2 <= runs <= 2000:
            raise ValueError("analog.monte_carlo.runs: a whole number from 2 to 2000")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("analog.monte_carlo.seed: a whole number")
        an["monte_carlo"] = {"runs": runs, "seed": seed}

    for name, v in dictv(raw.get("ac", {}), "analog.ac").items():
        w = f"analog.ac[{name!r}]"
        v = dictv(v, w)
        only(v, _AC_KEYS, w)
        if "in" not in v or "out" not in v:
            raise ValueError(f"{w}: give in and out (a net, or [plus, minus] for a difference)")
        a = {"in": nets(v["in"], f"{w}.in"), "out": nets(v["out"], f"{w}.out"),
             "hold": holds(v.get("hold", {}), w), "vcm": num(v.get("vcm", 0), f"{w}.vcm"),
             "dc": num(v.get("dc", 0), f"{w}.dc")}
        if "passband" in v:
            a["passband"] = freq(v["passband"], f"{w}.passband")
        if "sweep" in v:
            a["sweep"] = band(v["sweep"], f"{w}.sweep")
        if "f3db" in v:
            a["f3db"] = _want(v["f3db"], None, f"{w}.f3db")
        if "gain_db" in v:
            a["gain_db"] = _want(v["gain_db"], None, f"{w}.gain_db") if not isinstance(v["gain_db"], (int, float)) \
                else (num(v["gain_db"], f"{w}.gain_db") - 0.1, num(v["gain_db"], f"{w}.gain_db") + 0.1)
        if "peak_db" in v:
            a["peak_db"] = pos(v["peak_db"], f"{w}.peak_db", zero=True)
        a["atten_db"] = {freq(f, f"{w}.atten_db frequency"): pos(x, f"{w}.atten_db[{f!r}]", zero=True)
                         for f, x in dictv(v.get("atten_db", {}), f"{w}.atten_db").items()}
        a["phase_deg"] = {freq(f, f"{w}.phase_deg frequency"): _want(x, None, f"{w}.phase_deg[{f!r}]")
                          for f, x in dictv(v.get("phase_deg", {}), f"{w}.phase_deg").items()}
        if set(a["in"]) & set(a["out"]):
            raise ValueError(f"{w}: in and out share a net")
        if not any(k in a for k in ("f3db", "gain_db", "peak_db")) and not a["atten_db"] and not a["phase_deg"]:
            a["report_only"] = True  # still worth it: match groups and the response itself
        an["ac"][str(name)] = a

    match = raw.get("match", [])
    if not isinstance(match, list):
        raise TypeError("analog.match: a list of {items, at, gain_db, phase_deg}")
    for i, g in enumerate(match):
        w = f"analog.match[{i}]"
        g = dictv(g, w)
        only(g, ("items", "at", "gain_db", "phase_deg"), w)
        items = g.get("items")
        if not isinstance(items, list) or len(items) < 2 or any(x not in an["ac"] for x in items):
            raise ValueError(f"{w}.items: two or more names from analog.ac, got {items!r}")
        if "gain_db" not in g and "phase_deg" not in g:
            raise ValueError(f"{w}: give gain_db and/or phase_deg, the largest difference allowed")
        an["match"].append({"items": [str(x) for x in items], "at": freq(g.get("at", 0) or 0, f"{w}.at")
                            if "at" in g else None,
                            **({"gain_db": pos(g["gain_db"], f"{w}.gain_db", zero=True)} if "gain_db" in g else {}),
                            **({"phase_deg": pos(g["phase_deg"], f"{w}.phase_deg", zero=True)}
                               if "phase_deg" in g else {})})
        if an["match"][-1]["at"] is None:
            raise ValueError(f"{w}: give at, the frequency to compare the channels at")

    for name, v in dictv(raw.get("noise", {}), "analog.noise").items():
        w = f"analog.noise[{name!r}]"
        v = dictv(v, w)
        only(v, _NOISE_KEYS, w)
        if "out" not in v or "band" not in v:
            raise ValueError(f"{w}: give out and band [fstart, fstop]")
        n = {"out": nets(v["out"], f"{w}.out"), "band": band(v["band"], f"{w}.band"),
             "in": nets(v["in"], f"{w}.in") if "in" in v else [], "hold": holds(v.get("hold", {}), w),
             "vcm": num(v.get("vcm", 0), f"{w}.vcm"),
             "extra_uv": {str(k): pos(x, f"{w}.extra_uv[{k!r}]", zero=True)
                          for k, x in dictv(v.get("extra_uv", {}), f"{w}.extra_uv").items()}}
        for k in ("max_uv", "max_uvpp"):
            if k in v:
                n[k] = pos(v[k], f"{w}.{k}")
        an["noise"][str(name)] = n

    for name, v in dictv(raw.get("clamp", {}), "analog.clamp").items():
        w = f"analog.clamp[{name!r}]"
        v = dictv(v, w)
        only(v, _CLAMP_KEYS, w)
        if "out" not in v or "range" not in v:
            raise ValueError(f"{w}: give out (the protected net) and range [min, max] volts to sweep the input")
        lo, hi = _want(v["range"], None, f"{w}.range") if isinstance(v["range"], (list, tuple)) else (None, None)
        if lo is None or lo >= hi:
            raise ValueError(f"{w}.range: [min, max] volts with min below max")
        c = {"in": net(name, w), "out": net(v["out"], f"{w}.out"), "range": (lo, hi),
             "hold": holds(v.get("hold", {}), w), "gain": num(v.get("gain", 1), f"{w}.gain"),
             "max_ma": {ref(r, f"{w}.max_ma"): pos(x, f"{w}.max_ma[{r!r}]")
                        for r, x in dictv(v.get("max_ma", {}), f"{w}.max_ma").items()}}
        for r in c["max_ma"]:
            if r[:1].upper() != "R":
                raise ValueError(f"{w}.max_ma: currents are measured through resistors, got {r!r}")
        if "out_limit" in v:
            c["out_limit"] = _want(v["out_limit"], None, f"{w}.out_limit")
        if "max_in_ma" in v:
            c["max_in_ma"] = pos(v["max_in_ma"], f"{w}.max_in_ma")
        if "linear" in v:
            c["linear"] = _want(v["linear"], None, f"{w}.linear")
            if not (lo <= c["linear"][0] < c["linear"][1] <= hi):
                raise ValueError(f"{w}.linear: [min, max] volts with min below max, inside range")
            c["linear_err_mv"] = pos(v.get("linear_err_mv", 1), f"{w}.linear_err_mv")
        an["clamp"][str(name)] = c

    if "startup" in raw:
        w = "analog.startup"
        v = dictv(raw["startup"], w)
        only(v, _START_KEYS, w)
        s = {"rails": {}, "stop_ms": pos(v.get("stop_ms", 20), f"{w}.stop_ms"),
             "margin_v": pos(v.get("margin_v", 0.3), f"{w}.margin_v", zero=True),
             "default_rise_ms": pos(v.get("default_rise_ms", 1), f"{w}.default_rise_ms"),
             "settle": {}, "inrush_a": {}}
        if s["stop_ms"] > 10_000:
            raise ValueError(f"{w}.stop_ms: at most 10 s")
        for k, x in dictv(v.get("rails", {}), f"{w}.rails").items():
            x = dictv(x, f"{w}.rails[{k!r}]")
            only(x, ("delay_ms", "rise_ms"), f"{w}.rails[{k!r}]")
            key = k if k in an["models"] else net(k, f"{w}.rails")
            s["rails"][key] = (pos(x.get("delay_ms", 0), f"{w}.rails[{k!r}].delay_ms", zero=True),
                               pos(x.get("rise_ms", s["default_rise_ms"]), f"{w}.rails[{k!r}].rise_ms"))
        for n, x in dictv(v.get("settle", {}), f"{w}.settle").items():
            x = dictv(x, f"{w}.settle[{n!r}]")
            only(x, ("by_ms", "to"), f"{w}.settle[{n!r}]")
            if "by_ms" not in x or "to" not in x:
                raise ValueError(f"{w}.settle[{n!r}]: give by_ms and to (a range)")
            s["settle"][net(n, f"{w}.settle")] = (pos(x["by_ms"], f"{w}.settle[{n!r}].by_ms", zero=True),
                                                 _want(x["to"], None, f"{w}.settle[{n!r}].to"))
        for n, x in dictv(v.get("inrush_a", {}), f"{w}.inrush_a").items():
            s["inrush_a"][net(n, f"{w}.inrush_a")] = pos(x, f"{w}.inrush_a[{n!r}]")
        an["startup"] = s
    return {"analog": an}


def raw_intent(it: dict) -> dict:
    a = it.get("analog") or {}
    return {"analog": dict(a.get("_raw") or {})} if a.get("_raw") else {}


def wanted(it: dict) -> bool:
    a = it.get("analog") or {}
    return bool(a.get("ac") or a.get("noise") or a.get("clamp") or a.get("startup"))


# ============================================================================= the circuit
_NODE_COUNT = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "B": 2, "F": 2, "H": 2, "Q": 3, "J": 3,
               "M": 4, "E": 4, "G": 4, "S": 4, "W": 2, "K": 0}


def _nodes_of(line: str) -> list[str]:
    t = line.split()
    if not t:
        return []
    k = t[0][0].upper()
    if k == "X":
        return [x for x in t[1:-1] if "=" not in x]
    return t[1:1 + _NODE_COUNT.get(k, 0)]


class Circuit:
    """The solved netlist of check_voltages, with the intent's models put in, split into
    `once` lines (title, models, subcircuits) and elements [[line, continuations...]]."""

    def __init__(self, ctx: dict, b, an: dict):
        from .design_check import _split
        self.ctx, self.b, self.an = ctx, b, an
        self.parts, self.knets = ctx["parts"], ctx["knets"]
        self.full = {n.lstrip("/"): n for n in self.knets}
        once, elems = _split([ln for ln in ctx["netlist"] if ln.strip().lower() != ".end"])
        self.once = [ln for ln in once if not re.match(r"\s*\.options?\s+.*\btemp\b", ln, re.I)]
        self.modelled = {_ref_of(e[0].split()[0], self.parts) for e in elems}
        self.notes: list[str] = []
        self.nodes = {nd for e in elems for nd in _nodes_of(e[0])}
        self.elems = self._models(elems)
        self.elems = [self._tempco(e) for e in self.elems]
        self.nodes = {nd for e in self.elems for nd in _nodes_of(e[0])}
        self.let_go: set = set()    # rails another one feeds, solved instead of held
        self.rails = {}  # spice node -> VRAIL element name
        for e in self.elems:
            t = e[0].split()
            if t[0].upper().startswith("VRAIL"):
                self.rails[t[1]] = t[0]
        # a rail that only the intent's models touch (an ADC's clamp diodes to AVDD) has no source
        # yet: give it one, or it floats wherever the diodes pull it
        for i, (full, v) in enumerate(sorted(ctx.get("rail_v", {}).items()), 1):
            nd = self.node(full)
            if nd in self.nodes and nd != "0" and nd not in self.rails:
                self.elems.append([f"VRAILM{i} {nd} 0 DC {v:.9g}"])
                self.rails[nd] = f"VRAILM{i}"
        # a part with no model of its own counts as simulated: whole (an intent model standing in for
        # all of it), or pin by pin (a clamp, input or source model says what those pins do, and only those)
        self.covered = self.modelled | {r.upper() for r, m in an["models"].items()
                                        if m["kind"] in ("diode", "tvs", "bead", "short")}
        self.covered_pins = set()
        for r, m in an["models"].items():
            if m["kind"] == "source":
                names = [m["pin"]]
            elif m["kind"] == "input" and not m.get("pins"):
                names = list(self.parts.get(r, {}).get("pins", {}))
            else:
                names = m.get("pins") or []
            for p in names:
                self.covered_pins.add((r, self.pin_number(r, p)))
        self._let_go()

    def _let_go(self):
        """Take the source off a rail that another rail feeds through a resistor, an inductor or a bead (a PLL's or
        an analog supply behind its filter). Held at its nominal voltage such a rail has no ripple, comes up before
        the rail that feeds it, and its filter can't be looked at. Its source stays when something else may feed it (a
        regulator's output, a connector, a transistor or a part with no model), when the two rails' voltages differ,
        and when the intent gives the rail its own startup ramp."""
        volts = {self.node(f): v for f, v in self.ctx.get("rail_v", {}).items()}
        ramped = {self.node(n) for n in (self.an.get("startup") or {}).get("rails", {}) if n not in self.an["models"]}
        links: dict = {}
        for e in self.elems:
            t = e[0].split()
            if t[0][:1].upper() in "RL" and len(t) > 3:
                links.setdefault(t[1], []).append((t[2], t[0]))
                links.setdefault(t[2], []).append((t[1], t[0]))
        fed = {nd for nd in self.rails if not volts.get(nd) or nd in ramped}
        for ref, info in self.parts.items():
            quiet = ref.upper() in self.covered and ref[:1].upper() in "RCL" or \
                self.an["models"].get(ref, {}).get("kind") in ("bead", "short", "tvs", "clamp", "input") or ref.startswith(("#", "TP"))
            pins = list(info.get("pins", {}).values())
            takes = {d["net"] for d in pins if d.get("type") == "power_in"}     # KiCad types a supply's further pins passive
            for d in pins:
                if d.get("type") in ("output", "power_out") or not quiet and (_connector(ref, info) or not (
                        d["net"] in takes or d.get("type") in ("power_in", "input", "bidirectional", "no_connect"))):
                    fed.add(self.node(d["net"]))
        for nd in list(self.rails):             # a switcher's output: its driven pin is behind the inductor
            if any(name[:1].upper() == "L" and far in fed and far not in self.rails for far, name in links.get(nd, [])):
                fed.add(nd)
        for nd in [n for n in self.rails if n not in fed]:
            seen, todo, by, via = {nd}, [nd], None, []
            while todo and not by:
                for far, name in links.get(todo.pop(), []):
                    if far == "0" or far in seen:
                        continue
                    seen.add(far)
                    if far in self.rails and far in fed:
                        if abs(volts.get(far, 0) - volts[nd]) <= 0.05 * abs(volts[nd]):
                            by, via = far, name
                            break
                    elif far not in fed:
                        todo.append(far)
            if by:
                self.elems = [e for e in self.elems if e[0].split()[0] != self.rails[nd]]
                via = next((r for r in self.an["models"] if re.fullmatch(rf"[RL]M_{re.escape(re.sub(r'[^A-Za-z0-9_]', '_', r))}[ab]?", via)), via)
                self.notes.append(f"{nd.rsplit('/', 1)[-1]} is fed from {by.rsplit('/', 1)[-1]} through {via}: solved, not held at "
                                  f"its rail voltage")
                self.let_go.add(nd)
        for nd in self.let_go:
            del self.rails[nd]

    # --------------------------------------------------------------- names
    def node(self, net: str) -> str:
        """kicad net -> spice node ('0' for ground)."""
        full = self.full.get(net.lstrip("/"), net)
        n = self.ctx["sp"](full)
        if n not in self.nodes:
            alt = n.replace("(", "_").replace(")", "_")  # kicad-cli spells Net-(D1-A) as Net-_D1-A_
            if alt in self.nodes:
                return alt
        return n

    def pin_number(self, ref: str, pin: str) -> str:
        pins = self.parts.get(ref, {}).get("pins", {})
        if pin in pins:
            return pin
        hit = next((k for k, p in sorted(pins.items()) if p.get("name", "").upper() == pin.upper()), None)
        if hit is None:
            raise KeyError(f"{ref} has no pin {pin!r}; pins: " +
                           ", ".join(f"{k} {p.get('name', '')}".strip() for k, p in sorted(pins.items())))
        return hit

    def simulated(self, ref: str, pin: str) -> bool:
        """Whether the circuit knows what this pin does (its part's model, or an intent model for it)."""
        return ref.upper() in self.covered or (ref, pin) in self.covered_pins

    def pin_node(self, ref: str, pin: str) -> str:
        return self.node(self.parts[ref]["pins"][self.pin_number(ref, pin)]["net"])

    # --------------------------------------------------------------- intent models
    def _models(self, elems: list) -> list:
        out = [e for e in elems if _ref_of(e[0].split()[0], self.parts) not in {r.upper() for r in self.an["models"]}]
        for ref, m in sorted(self.an["models"].items()):
            pins = self.parts.get(ref, {}).get("pins", {})
            kind = m["kind"]
            tag = re.sub(r"[^A-Za-z0-9_]", "_", ref)
            if kind in ("diode", "tvs", "bead", "short") and len(pins) != 2 and kind != "tvs":
                raise ValueError(f"analog.models[{ref!r}]: a {kind} needs two pins, {ref} has {len(pins)}")
            byname = {p.get("name", "").upper(): k for k, p in pins.items()}
            if kind == "diode" or (kind == "tvs" and not m.get("bidirectional", "A1" in byname or "A" not in byname)):
                if "A" not in byname or "K" not in byname:
                    raise ValueError(f"analog.models[{ref!r}]: no pins named A and K on {ref}")
                a, k = self.pin_node(ref, byname["A"]), self.pin_node(ref, byname["K"])
                bv = m.get("bv") if kind == "diode" else m["vbr"]
                params = {"IS": m.get("is", 1e-12 if kind == "tvs" else 1e-14), "N": m.get("n", 1),
                          "RS": m.get("rs", 1.0 if kind == "tvs" else 0.1)}
                if bv is not None:
                    params.update(BV=bv, IBV=m.get("ibv", 1e-3))
                if m.get("cj_pf"):
                    params["CJO"] = m["cj_pf"] * 1e-12
                self.once.append(f".model DM_{tag} D({_params(params)})")
                out.append([f"DM_{tag} {a} {k} DM_{tag}"])
            elif kind == "tvs":  # bidirectional: two diodes back to back; vbr is the whole part's
                ks = sorted(pins)
                if len(ks) != 2:
                    raise ValueError(f"analog.models[{ref!r}]: a bidirectional TVS needs two pins")
                n1, n2 = self.pin_node(ref, ks[0]), self.pin_node(ref, ks[1])
                params = {"IS": m.get("is", 1e-12), "N": 1, "RS": m.get("rs", 1.0) / 2,
                          "BV": max(m["vbr"] - 0.6, 0.1), "IBV": 1e-3}
                if m.get("cj_pf"):
                    params["CJO"] = 2 * m["cj_pf"] * 1e-12  # two in series give the part's CJ
                self.once.append(f".model DM_{tag} D({_params(params)})")
                out += [[f"DM_{tag}a {n1} xm_{tag} DM_{tag}"], [f"DM_{tag}b {n2} xm_{tag} DM_{tag}"]]
            elif kind == "bead":  # R_dc, then L parallel with the resistive peak z
                ks = sorted(pins)
                n1, n2 = self.pin_node(ref, ks[0]), self.pin_node(ref, ks[1])
                # |Z| at at_hz is z (the datasheet's number), there half reactive, half resistive:
                # wL = R and |jwL || R| = R/sqrt(2) = z
                z, f = m["z_ohm"] * math.sqrt(2), m.get("at_hz", 100e6)
                out += [[f"RM_{tag}a {n1} xm_{tag} {max(m.get('r_dc', 0.05), 1e-4):.6g}"],
                        [f"LM_{tag} xm_{tag} {n2} {z / (2 * math.pi * f):.6g}"],
                        [f"RM_{tag}b xm_{tag} {n2} {z:.6g}"]]
            elif kind == "short":
                ks = sorted(pins)
                out.append([f"RM_{tag} {self.pin_node(ref, ks[0])} {self.pin_node(ref, ks[1])} 1m"])
            elif kind == "source":
                nd = self.pin_node(ref, m["pin"])
                if nd == "0":
                    raise ValueError(f"analog.models[{ref!r}]: pin {m['pin']} is on ground")
                out += [[f"VM_{tag} xm_{tag} 0 DC {m['volts']:.9g}"],
                        [f"RM_{tag} xm_{tag} {nd} {max(m.get('r_out', 0.01), 1e-6):.6g}"]]
            elif kind == "input":
                to = self._model_net(ref, m["to"])
                for p in (m["pins"] or sorted(pins)):
                    nd = self.pin_node(ref, p)
                    pt = re.sub(r"[^A-Za-z0-9_]", "_", p)
                    if nd == to:
                        continue
                    if m.get("c_pf"):
                        out.append([f"CM_{tag}_{pt} {nd} {to} {m['c_pf'] * 1e-12:.6g}"])
                    if m.get("r_ohm"):
                        out.append([f"RM_{tag}_{pt} {nd} {to} {m['r_ohm']:.6g}"])
            elif kind == "clamp":
                hi, lo = self._model_net(ref, m["high"]), self._model_net(ref, m["low"])
                self.once.append(f".model DC_{tag} D(IS=1e-15 N=1 RS=2)")
                for p in m["pins"]:
                    nd = self.pin_node(ref, p)
                    pt = re.sub(r"[^A-Za-z0-9_]", "_", p)
                    out += [[f"DC_{tag}_{pt}h {nd} {hi} DC_{tag}"], [f"DC_{tag}_{pt}l {lo} {nd} DC_{tag}"]]
        return out

    def _model_net(self, ref: str, net: str) -> str:
        """The node of a net an intent model connects to: one of the circuit's, or a rail with a
        known voltage (it gets its own source)."""
        nd = self.node(net)
        rails = {self.node(f) for f in self.ctx.get("rail_v", {})}
        if nd != "0" and ((nd not in self.nodes and nd not in rails) or not SIM._NODE.fullmatch(nd)):
            raise ValueError(f"analog.models[{ref!r}]: {net!r} is not a net of the circuit nor a rail with a known voltage")
        return nd

    def _tempco(self, e: list) -> list:
        t = e[0].split()
        name = t[0]
        k = name[:1].upper()
        if k not in "RC" or len(t) < 4 or "=" in e[0] or name not in self.parts:
            return e
        tc = self.an["tempco"].get(name, self.an["tempco"].get(k))
        return [e[0] + f" tc1={tc:.6g}"] + e[1:] if tc else e

    # --------------------------------------------------------------- reachability
    def reach(self, starts: list[str], through_caps: bool = True, held: set = frozenset()) -> tuple[list, set]:
        """(elements, nodes) reached from the start nodes, not through ground, nor rails (unless a
        rail is a start), nor the nodes in held. The rails' own sources come along."""
        stop = {"0"} | set(self.rails)
        stop = (stop - set(starts)) | set(held)
        by_node: dict = {}
        for i, e in enumerate(self.elems):
            t = e[0].split()
            if not through_caps and t[0][:1].upper() == "C":
                continue
            for nd in _nodes_of(e[0]):
                by_node.setdefault(nd, []).append(i)
        seen_n, seen_e, todo = set(), set(), [s for s in starts if s != "0"]
        while todo:
            nd = todo.pop()
            if nd in seen_n:
                continue
            seen_n.add(nd)
            if nd in stop:
                continue
            for i in by_node.get(nd, []):
                if i in seen_e:
                    continue
                seen_e.add(i)
                todo += [x for x in _nodes_of(self.elems[i][0]) if x not in seen_n]
        for nd in list(seen_n):
            if nd in self.rails:
                seen_e |= {i for i, e in enumerate(self.elems) if e[0].split()[0] == self.rails[nd]}
        # an inductor's coupling comes with it
        names = {self.elems[i][0].split()[0].upper() for i in seen_e}
        for i, e in enumerate(self.elems):
            t = e[0].split()
            if t[0][:1].upper() == "K" and len(t) > 2 and t[1].upper() in names and t[2].upper() in names:
                seen_e.add(i)
        return [self.elems[i] for i in sorted(seen_e)], seen_n

    def blind(self, nodes: set) -> list[str]:
        """Why the circuit can't be trusted on these nodes: parts with no model that drive one,
        or that sit between them (a missing link). Leave out the nodes a source holds: nothing on one changes it."""
        why = []
        node_net = {}
        for full in self.knets:
            node_net.setdefault(self.node(full), full.lstrip("/"))
        for ref, info in sorted(self.parts.items()):
            if ref.startswith("#") or ref.upper() in self.covered:
                continue
            on = [(p, d) for p, d in info.get("pins", {}).items() if self.node(d["net"]) in nodes
                  and self.node(d["net"]) != "0" and self.node(d["net"]) not in self.rails
                  and not self.simulated(ref, p)]
            if not on:
                continue
            nets = lambda ds: ", ".join(sorted({node_net.get(self.node(d["net"]), "?") for d in ds}))     # noqa: E731
            chip = [(p, d) for p, d in on if self.node(d["net"]) not in self.let_go]     # a pin tied to a rail doesn't drive it
            pushing = [(p, d) for p, d in chip if d.get("type") in _DRIVES]
            drives = [f"{ref}.{p}" for p, _ in pushing]
            reads = [(f"{ref}.{p}", d) for p, d in chip if d.get("type") == "input"]
            if drives:
                why.append(f"{', '.join(drives)} ({info.get('value', '')}) drives {nets(d for _, d in pushing)} "
                           f"and has no SPICE model")
            elif reads:
                why.append(f"{', '.join(r for r, _ in reads)} ({info.get('value', '')}) reads "
                           f"{nets(d for _, d in reads)} with no SPICE model: its input "
                           f"capacitance and protection diodes would be left out (give it analog.models, kind "
                           f"input or clamp)")
            elif _in_path(ref, info):
                why.append(f"{ref} ({info.get('value', '')}) sits on "
                           f"{nets(d for _, d in on)} with no SPICE "
                           f"model: a series part would be missing and a shunt part's capacitance or clamping "
                           f"ignored (give it analog.models or a vendor model)")
        return why

    def missing_on(self, nodes: set) -> list[str]:
        """Parts with no model that touch these nodes (what might be missing between two nets)."""
        out = []
        for ref, info in sorted(self.parts.items()):
            if ref.startswith("#") or ref.upper() in self.covered or _connector(ref, info):
                continue
            if any(self.node(d["net"]) in nodes and self.node(d["net"]) not in ("0", *self.rails)
                   and not self.simulated(ref, p) for p, d in info.get("pins", {}).items()):
                out.append(f"{ref} ({info.get('value', '')})")
        return out

    # --------------------------------------------------------------- tolerances
    def params(self, elems: list) -> list[tuple[str, float, float, float]]:
        """(element, low, high, nominal) for every R, C and L of the schematic in elems."""
        out = []
        for e in elems:
            t = e[0].split()
            name = t[0]
            if name[:1].upper() not in "RCL" or name not in self.parts or len(t) < 4:
                continue
            try:
                v = SIM._spice_value(t[3])
            except AttributeError:
                continue
            tl = self.b.tol(name)
            if tl > 0 and v > 0:
                out.append((name, v * (1 - tl), v * (1 + tl), v))
        return out

    def run(self, copies: list[list], cmd: str, temp: float, work: Path, timeout: float, outs: list | None = None) -> dict:
        """One ngspice run of several renamed copies (each a list of element line-lists, values
        already set). outs: the nodes wanted of each copy, for an ac run; None: every curve there is."""
        from .design_check import _copy
        lines = [ln for ln in self.once if not ln.strip().lower().startswith(".title")]
        lines = [".title analog-check"] + lines + [f".options temp={temp:g} tnom={_TNOM:g}"]
        for i, elems in enumerate(copies):
            for e in elems:
                lines += _copy(e, i)
        keep = outs and {"keep": ["frequency", *{f"{n}__{i}" for i, nodes in enumerate(outs) for o in nodes for n in (o, o.lstrip("/"))}]}
        return SIM._run_worker(lines + [".end"], cmd, work, timeout, keep)


_CONNECTOR_REF = re.compile(r"(J|P|TP|H|MH|FID|CN)\d", re.I)


def _ref_of(name: str, parts: dict) -> str:
    """The schematic ref of a netlist element, upper case: kicad-cli names a part with a subcircuit
    model X<ref> (XU1)."""
    if name[:1] in "Xx" and any(name[1:].upper() == r.upper() for r in parts):
        return name[1:].upper()
    return name.upper()


def _connector(ref: str, info: dict) -> bool:
    """A connector, test point or mounting hole: where a signal comes in, or nothing at all."""
    return bool(_CONNECTOR_REF.match(ref)) or info.get("lib", "").lower().startswith(("connector", "mechanical"))


def _in_path(ref: str, info: dict) -> bool:
    """A part with no model that changes what the circuit does when it is left out: a two or three
    pin part with only passive pins (a TVS, a bead, a jumper, a fuse), not a connector, test
    point or mounting hole (where the signal comes in, or nothing at all)."""
    pins = info.get("pins", {})
    if _connector(ref, info):
        return False
    types = {d.get("type") for d in pins.values()} - {"no_connect"}
    return 2 <= len(pins) <= 3 and types <= {"passive", ""}


def _params(d: dict) -> str:
    return " ".join(f"{k}={v:.6g}" for k, v in d.items())


def _with_value(e: list, v: float) -> list:
    t = e[0].split()
    t[3] = f"{v:.12g}"
    return [" ".join(t)] + e[1:]


def _set(elems: list, values: dict) -> list:
    return [_with_value(e, values[e[0].split()[0]]) if e[0].split()[0] in values else e for e in elems]


def _low(vecs: dict) -> dict:
    return {SIM._pretty(k).lower(): v for k, v in vecs.items()}


def _vec(low: dict, node: str, i: int):
    if node == "0":
        return None
    return low.get(f"{node.lstrip('/')}__{i}".lower())


# ============================================================================= frequency response
def _interp(fs: list, ys: list, f: float) -> float:
    if f <= fs[0]:
        return ys[0]
    if f >= fs[-1]:
        return ys[-1]
    lf = math.log10(f)
    for j in range(1, len(fs)):
        if fs[j] >= f:
            a, b = math.log10(fs[j - 1]), math.log10(fs[j])
            return ys[j - 1] + (ys[j] - ys[j - 1]) * (lf - a) / (b - a if b > a else 1)
    return ys[-1]


def response(fs: list[float], h: list[complex], item: dict) -> dict:
    """The metrics of one frequency response: gain at the passband (dB), the -3 dB corner (Hz: the
    first frequency above the passband where the gain is 3 dB down, or, when it never falls above
    it (a high-pass), the first below it; inf when it never falls 3 dB within the sweep),
    attenuation at each named frequency (dB below the passband), the peak over the passband (dB)
    and phase (degrees)."""
    db = [20 * math.log10(abs(x)) if abs(x) > 0 else -400.0 for x in h]
    ph, last, off = [], None, 0.0
    for x in h:
        p = math.degrees(cmath.phase(x)) if abs(x) > 0 else 0.0
        if last is not None:
            while p + off - last > 180:
                off -= 360
            while p + off - last < -180:
                off += 360
        ph.append(p + off)
        last = p + off
    fp = item.get("passband", item["sweep"][0] if "sweep" in item else fs[0])
    g0 = _interp(fs, db, fp)
    m = {"gain_db": g0, "peak_db": max(db) - g0}
    f3 = math.inf
    start = next((j for j, f in enumerate(fs) if f >= fp), len(fs) - 1)      # the last point may be a rounding under fp
    if db[start] < g0 - 3:
        f3 = 0.0
    else:
        for j in range(start + 1, len(fs)):
            if db[j] < g0 - 3:
                a, b = math.log10(fs[j - 1]), math.log10(fs[j])
                y0, y1 = db[j - 1], db[j]
                t = (g0 - 3 - y0) / (y1 - y0) if y1 != y0 else 0
                f3 = 10 ** (a + t * (b - a))
                break
        else:
            for j in range(start - 1, -1, -1):
                if db[j] < g0 - 3:
                    a, b = math.log10(fs[j]), math.log10(fs[j + 1])
                    y0, y1 = db[j], db[j + 1]
                    t = (g0 - 3 - y0) / (y1 - y0) if y1 != y0 else 0
                    f3 = 10 ** (a + t * (b - a))
                    break
    m["f3db"] = f3
    for f in item.get("atten_db", {}):
        m[f"atten_db@{f:g}"] = g0 - _interp(fs, db, f)
    for f in item.get("phase_deg", {}):
        m[f"phase_deg@{f:g}"] = _interp(fs, ph, f)
    for f in item.get("_at", ()):
        m[f"gain_abs@{f:g}"] = _interp(fs, db, f)
        m[f"phase_abs@{f:g}"] = _interp(fs, ph, f)
    return m


def _stimulus(c: Circuit, ins: list[str], vcm: float, dc: float, holds: dict, ac: bool = True) -> tuple[list, list]:
    """(extra elements, elements to replace) driving `ins` (AC 1, or ±0.5 for a pair) and holding nets.
    A rail's own source gets the AC instead of a second source."""
    extra, replace = [], []
    nodes = [c.node(n) for n in ins]
    for nd in nodes:
        if nd == "0":
            raise ValueError("the input can't be ground")
    if not nodes:
        pass
    elif len(nodes) == 1:
        nd = nodes[0]
        if nd in c.rails:
            e = next(e for e in c.elems if e[0].split()[0] == c.rails[nd])
            replace.append((e, [e[0] + (" AC 1" if ac else "")]))
        else:
            extra.append([f"VSTIM {nd} 0 DC {dc:.9g}" + (" AC 1" if ac else "")])
    else:
        for nd, tag, ph in ((nodes[0], "P", ""), (nodes[1], "N", " 180")):
            if nd in c.rails:
                raise ValueError(f"a differential input can't be a rail ({nd})")
            extra.append([f"VSTIM{tag} {nd} 0 DC {vcm:.9g}" + (f" AC 0.5{ph}" if ac else "")])
    for n, v in holds.items():
        nd = c.node(n)
        if nd != "0" and nd not in c.rails:
            extra.append([f"VHOLD_{re.sub(r'[^A-Za-z0-9_]', '_', n)} {nd} 0 DC {v:.9g}"])
    return extra, replace


def _sweep_of(an: dict) -> tuple[float, float]:
    lo, hi = math.inf, 0.0
    for a in an["ac"].values():
        if "sweep" in a:
            lo, hi = min(lo, a["sweep"][0]), max(hi, a["sweep"][1])
            continue
        fs = [a.get("passband", 0)] + list(a["atten_db"]) + list(a["phase_deg"]) + list(a.get("_at", ()))
        if "f3db" in a:
            fs += list(a["f3db"])
        fs = [f for f in fs if f > 0]
        if fs:
            # with no passband named, everything is measured against the sweep's first frequency: low enough to be DC
            lo, hi = min(lo, min(fs) / 100, *(() if "passband" in a else (1.0,))), max(hi, max(fs) * 100)
    if not math.isfinite(lo):
        lo, hi = 1.0, 1e6
    return max(lo, 1e-3), max(hi, lo * 10)


def _judged(c: Circuit, item: dict, outs: list[str]) -> set:
    """The nodes that can change what comes out: from the outputs back to where a source holds the voltage (the
    inputs, the rails). A chip that drives the input itself is what the source stands for."""
    held = {c.node(n) for n in (*item["in"], *item["hold"])}
    return c.reach(outs, held=held)[1] - held


def _ac_item(c: Circuit, name: str, a: dict, needs: list):
    """(elements of the copy, its parameters, out nodes) or None (reported in needs)."""
    try:
        extra, replace = _stimulus(c, a["in"], a["vcm"], a["dc"], a["hold"])
    except ValueError as e:
        needs.append({"check": "ac", "item": name, "why": str(e)})
        return None
    starts = [c.node(n) for n in a["in"]]
    comp, reached = c.reach(starts)
    outs = [c.node(n) for n in a["out"]]
    miss = [n for n, nd in zip(a["out"], outs) if nd != "0" and nd not in reached]
    if miss:
        needs.append({"check": "ac", "item": name,
                      "why": f"unchecked: {', '.join(miss)} can't be reached from {', '.join(a['in'])} through parts "
                             f"with a SPICE model; parts with none on the way: {', '.join(map(str, c.missing_on(reached))) or 'none'} "
                             f"(give them analog.models or a vendor model)"})
        return None
    if stiff := [n for n, nd in zip(a["out"], outs) if nd in c.rails]:
        needs.append({"check": "ac", "item": name, "why": f"unchecked: {', '.join(stiff)} is held at its rail voltage by an ideal "
                      f"source, so nothing gets through to it. Take it out of rails, unless it is fed by a part with no SPICE model"})
        return None
    blind = c.blind(_judged(c, a, outs))
    if blind:
        needs.append({"check": "ac", "item": name, "why": "unchecked: " + "; ".join(blind)})
        return None
    rep = {e[0].split()[0]: new for e, new in replace}
    elems = [rep.get(e[0].split()[0], e) for e in comp] + extra
    return elems, c.params(comp), outs


def _h(low: dict, outs: list[str], i: int, n: int) -> list[complex] | None:
    vs = []
    for nd in outs:
        v = _vec(low, nd, i)
        if nd == "0":
            vs.append([0j] * n)
        elif v is None:
            return None
        else:
            vs.append([complex(r, im) for r, im in zip(v["re"], v.get("im", [0.0] * n))])
    return vs[0] if len(vs) == 1 else [p - q for p, q in zip(vs[0], vs[1])]


def _corners(c: Circuit, jobs: dict, metric_fn, cmd: str, temp: float, work: Path, timeout: float,
             scale_key: str) -> dict:
    """Worst case over part tolerances by sensitivity: one copy per part pushed to its high edge,
    then for each metric the copy with every part at the edge that raises it and the one that lowers
    it. jobs: {item: (elems, params, outs)}. Returns {item: {metric: (nominal, lo, hi)}}."""
    copies, index = [], []
    for name, (elems, params, outs) in jobs.items():
        base = {p: nom for p, _, _, nom in params}
        copies.append(_set(elems, base))
        index.append((name, None))
        for p, lo, hi, nom in params:
            copies.append(_set(elems, {**base, p: hi}))
            index.append((name, p))
    got = _run_copies(c, copies, metric_fn, jobs, index, cmd, temp, work, timeout, scale_key)
    nominal = {name: m for (name, p), m in zip(index, got) if p is None}
    sens: dict = {}
    broken = set()
    for (name, p), m in zip(index, got):
        if p is not None and nominal.get(name) is not None:
            if m is None:
                broken.add(name)
                continue
            sens.setdefault(name, {})[p] = {k: _diff(m.get(k), nominal[name].get(k)) for k in nominal[name]}
    copies2, index2 = [], []
    for name, (elems, params, outs) in jobs.items():
        if nominal.get(name) is None:
            continue
        for k in nominal[name]:
            for sign in (1, -1):
                vals = {}
                for p, lo, hi, nom in params:
                    d = sens.get(name, {}).get(p, {}).get(k, 0.0)
                    vals[p] = hi if d * sign >= 0 else lo
                copies2.append(_set(elems, vals))
                index2.append((name, k, sign))
    got2 = _run_copies(c, copies2, metric_fn, jobs, [(n, 0) for n, _, _ in index2], cmd, temp, work, timeout,
                       scale_key) if copies2 else []
    out = {name: {k: [v, v, v] for k, v in (m or {}).items()} for name, m in nominal.items()}
    for (name, k, sign), m in zip(index2, got2):
        if m is None or k not in m:
            broken.add(name)
            continue
        e = out[name][k]
        e[1], e[2] = _min(e[1], m[k]), _max(e[2], m[k])
    for name in broken & set(out):  # corners unknown: the range can't be trusted
        out[name] = {k: [v[0], None, None] for k, v in out[name].items()}
    return {n: {k: tuple(v) for k, v in d.items()} for n, d in out.items()}


def _diff(a, b):
    if a is None or b is None or not math.isfinite(a) or not math.isfinite(b):
        return 0.0
    d = a - b
    return 0.0 if abs(d) < 1e-12 * max(abs(a), abs(b), 1e-30) else d


def _min(a, b):
    return b if (a is None or (b is not None and b < a)) else a


def _max(a, b):
    return b if (a is None or (b is not None and b > a)) else a


def _run_copies(c: Circuit, copies, metric_fn, jobs, index, cmd, temp, work, timeout, scale_key):
    """Run copies in chunks; metric_fn(low, i, n, item) per copy."""
    out = []
    for at in range(0, len(copies), _MAX_COPIES):
        part = copies[at:at + _MAX_COPIES]
        res = c.run(part, cmd, temp, work, timeout, [jobs[name][2] for name, _ in index[at:at + _MAX_COPIES]])
        vecs = res["vectors"]
        low = _low(vecs)
        xs = next((v["re"] for k, v in vecs.items() if k.lower() == scale_key), None)
        for j in range(len(part)):
            name = index[at + j][0]
            out.append(metric_fn(low, j, xs, name))
    return out


def _ac(c: Circuit, an: dict, findings: list, needs: list, temps: list, work: Path, timeout: float,
        mc: dict | None, curves: dict) -> dict:
    items = dict(an["ac"])
    for g in an["match"]:
        for n in g["items"]:
            items[n] = {**items[n], "_at": tuple(sorted(set(items[n].get("_at", ())) | {g["at"]}))}
    jobs = {}
    for name, a in items.items():
        j = _ac_item(c, name, a, needs)
        if j:
            jobs[name] = j
    if not jobs:
        return {}
    f0, f1 = _sweep_of({"ac": items})
    for name in list(jobs):
        a = items[name]
        fs_ = [a["passband"]] if "passband" in a else []
        fs_ += list(a["atten_db"]) + list(a["phase_deg"]) + list(a.get("_at", ()))
        out_ = [f for f in fs_ if not f0 * (1 - 1e-9) <= f <= f1 * (1 + 1e-9)]
        if out_:
            needs.append({"check": "ac", "item": name, "why": f"unchecked: {', '.join(f'{f:g}' for f in out_)} Hz "
                          f"is outside the sweep ({f0:g} to {f1:g} Hz)"})
            del jobs[name]
    if not jobs:
        return {}
    cmd = f"ac dec {_PTS_DEC} {f0:.6g} {f1:.6g}"

    def metric(low, i, fs, name):
        if not fs:
            return None
        h = _h(low, jobs[name][2], i, len(fs))
        return response(fs, h, items[name]) if h is not None else None

    per_t = {}
    for T in temps:
        per_t[T] = _corners(c, jobs, metric, cmd, T, work, timeout, "frequency")
    # the nominal curve at 25 °C, for plots
    base = [_set(e, {p: nom for p, _, _, nom in ps}) for e, ps, _ in jobs.values()]
    res = c.run(base, cmd, _TNOM, work, timeout, [outs for _, _, outs in jobs.values()])
    low = _low(res["vectors"])
    fs = next((v["re"] for k, v in res["vectors"].items() if k.lower() == "frequency"), [])
    for i, (name, (_, _, outs)) in enumerate(jobs.items()):
        h = _h(low, outs, i, len(fs)) if fs else None
        if h:
            curves[name] = (fs, [20 * math.log10(abs(x)) if abs(x) > 0 else -400.0 for x in h])
    # the worst over every temperature; the nominal value at 25 °C
    agg: dict = {}
    for T, d in per_t.items():
        for name, ms in d.items():
            for k, (nom, lo, hi) in ms.items():
                e = agg.setdefault(name, {}).setdefault(k, [None, None, None])
                if T == _TNOM:
                    e[0] = nom
                e[1], e[2] = _min(e[1], _min(lo, nom)), _max(e[2], _max(hi, nom))
    for name, ms in agg.items():
        if any(not per_t[T].get(name) for T in temps):
            continue
        a = items[name]
        temp_note = f" over {', '.join(f'{t:g}' for t in temps)} °C" if len(temps) > 1 else ""

        def add(check, key, unit, want, what):
            if key not in ms:
                return
            nom, lo, hi = ms[key]
            findings.append({"check": check, "item": name, "what": what + temp_note, "value": _sig(nom), "unit": unit,
                             "range": [_sig(lo), _sig(hi)], "want": [_sig(want[0]), _sig(want[1])],
                             "ok": bool(lo is not None and hi is not None and want[0] - 1e-9 <= lo and hi <= want[1] + 1e-9)})
        io = f"{'-'.join(a['in'])} -> {'-'.join(a['out'])}"
        ref = a.get("passband", a["sweep"][0] if "sweep" in a else f0)
        if "gain_db" in a:
            add("ac_gain", "gain_db", "dB", a["gain_db"], f"gain at {ref:g} Hz, {io}")
        if "f3db" in a:
            add("ac_f3db", "f3db", "Hz", a["f3db"], f"-3 dB corner, {io}")
        for f, x in a["atten_db"].items():
            add("ac_atten", f"atten_db@{f:g}", "dB", (x, math.inf), f"attenuation at {f:g} Hz against {ref:g} Hz, {io}")
        if "peak_db" in a:
            add("ac_peak", "peak_db", "dB", (-math.inf, a["peak_db"]), f"peak above the gain at {ref:g} Hz, {io}")
        for f, w in a["phase_deg"].items():
            add("ac_phase", f"phase_deg@{f:g}", "°", w, f"phase at {f:g} Hz, {io}")
    for name in jobs:
        if any(not per_t[T].get(name) for T in temps):
            needs.append({"check": "ac", "item": name, "why": "unchecked: ngspice gave no response for this item"})
    for g in an["match"]:
        _match(g, per_t, findings, needs)
    stats = _monte_carlo(c, jobs, items, metric, cmd, work, timeout, mc) if mc else {}
    return stats


def _match(g: dict, per_t: dict, findings: list, needs: list):
    """The worst difference between two channels, temperature by temperature (both channels see the
    same temperature, so a tempco they share is no mismatch)."""
    f = g["at"]
    have = [n for n in g["items"] if all(per_t[T].get(n) for T in per_t)]
    if len(have) < len(g["items"]):
        needs.append({"check": "match", "item": ", ".join(g["items"]),
                      "why": "unchecked: not every channel of this group could be simulated"})
        return
    for key, check, unit in (("gain_abs", "match_gain", "dB"), ("phase_abs", "match_phase", "°")):
        lim = g.get("gain_db" if key == "gain_abs" else "phase_deg")
        if lim is None:
            continue
        k = f"{key}@{f:g}"
        worst, pair = 0.0, None
        for T, d in per_t.items():
            for i, a in enumerate(have):
                for b in have[i + 1:]:
                    na, la, ha = d[a][k]
                    nb, lb, hb = d[b][k]
                    if None in (la, ha, lb, hb):
                        worst, pair = math.inf, (a, b)
                        continue
                    la, ha, lb, hb = min(la, na), max(ha, na), min(lb, nb), max(hb, nb)
                    spread = max(abs(ha - lb), abs(hb - la))
                    if spread >= worst:
                        worst, pair = spread, (a, b)
        nom_worst = abs(per_t[_TNOM][pair[0]][k][0] - per_t[_TNOM][pair[1]][k][0])
        findings.append({"check": check, "item": " vs ".join(pair), "what": f"largest difference at {f:g} Hz "
                         f"between {', '.join(have)}", "value": _sig(nom_worst), "unit": unit,
                         "range": [0.0, _sig(worst)], "want": [0.0, lim], "ok": worst <= lim + 1e-12})


def _monte_carlo(c: Circuit, jobs, items, metric, cmd, work, timeout, mc) -> dict:
    rng = random.Random(mc["seed"])
    copies, index = [], []
    for name, (elems, params, outs) in jobs.items():
        for _ in range(mc["runs"]):
            copies.append(_set(elems, {p: rng.uniform(lo, hi) for p, lo, hi, _ in params}))
            index.append((name, 0))
    got = _run_copies(c, copies, metric, jobs, index, cmd, _TNOM, work, timeout, "frequency")
    by: dict = {}
    for (name, _), m in zip(index, got):
        for k, v in (m or {}).items():
            if v is not None and math.isfinite(v):
                by.setdefault(name, {}).setdefault(k, []).append(v)
    out = {}
    for name, ms in by.items():
        out[name] = {}
        for k, vs in ms.items():
            if k.startswith(("gain_abs", "phase_abs")):
                continue
            out[name][k] = {"mean": _sig(statistics.fmean(vs)), "sd": _sig(statistics.pstdev(vs)),
                            "min": _sig(min(vs)), "max": _sig(max(vs)), "runs": len(vs)}
        a = items[name]
        ok_runs = 0
        n_all = len(next(iter(ms.values()), []))
        for r in range(n_all):
            ok = True
            if "f3db" in a and "f3db" in ms and r < len(ms["f3db"]):
                ok &= a["f3db"][0] <= ms["f3db"][r] <= a["f3db"][1]
            if "gain_db" in a and "gain_db" in ms and r < len(ms["gain_db"]):
                ok &= a["gain_db"][0] <= ms["gain_db"][r] <= a["gain_db"][1]
            for f, x in a["atten_db"].items():
                k = f"atten_db@{f:g}"
                if k in ms and r < len(ms[k]):
                    ok &= ms[k][r] >= x
            ok_runs += ok
        if n_all:
            out[name]["yield_pct"] = _sig(100.0 * ok_runs / n_all)
    return {"runs": mc["runs"], "seed": mc["seed"], "distribution": "uniform within each part's tolerance",
            "items": out}


# ============================================================================= noise
def _noise(c: Circuit, an: dict, findings: list, needs: list, temps: list, work: Path, timeout: float,
           curves: dict):
    T = max(temps)
    for name, n in an["noise"].items():
        outs = [c.node(x) for x in n["out"]]
        starts = outs + [c.node(x) for x in n["in"]]
        comp, reached = c.reach(starts)
        blind = c.blind(_judged(c, n, outs))
        if blind:
            needs.append({"check": "noise", "item": name, "why": "unchecked: " + "; ".join(blind)})
            continue
        if any(o != "0" and o not in reached for o in outs):
            needs.append({"check": "noise", "item": name, "why": "unchecked: the output is not in the simulated circuit"})
            continue
        # the input held at vcm (shorted): the board's own noise, as a datasheet measures it
        try:
            extra, _ = _stimulus(c, n["in"], n["vcm"], n["vcm"], n["hold"], ac=False)
        except ValueError as e:
            needs.append({"check": "noise", "item": name, "why": str(e)})
            continue
        extra.append(["VNREF xnref 0 DC 0 AC 1"])
        extra.append(["RNREF xnref 0 1"])
        base = _set(comp, {p: nom for p, _, _, nom in c.params(comp)}) + extra
        f0, f1 = n["band"]
        pts = max(int(_PTS_DEC * math.log10(f1 / f0)), 10)
        # lower case: libngspice reads these node names case-sensitively in lower case and answers
        # all zeros, with no error, for a node spelt in capitals
        out_expr = ",".join(f"{o}__0".lower() if o != "0" else "0" for o in outs)
        cmd = f"noise v({out_expr}) vnref__0 dec {_PTS_DEC} {f0:.6g} {f1:.6g}"
        res = c.run([base], cmd, T, work, timeout)
        plots = res.get("plots") or {res["plot"]: res["vectors"]}
        tot = next((v["re"][0] for p in plots.values() for k, v in p.items() if k == "onoise_total"), None)
        spec = next((p for p in plots.values() if "frequency" in p), None)
        if tot is None:
            needs.append({"check": "noise", "item": name, "why": "ngspice gave no total noise"})
            continue
        parts = {"circuit (ngspice)": tot}
        # declared sources (references etc.): their density through the circuit's own transfer
        srcs = [(r, m) for r, m in sorted(c.an["models"].items()) if m["kind"] == "source" and m.get("noise_nv")]
        srcs = [(r, m) for r, m in srcs if any(e[0].split()[0] == f"VM_{re.sub(r'[^A-Za-z0-9_]', '_', r)}" for e in comp)]
        if srcs:
            copies = []
            for r, m in srcs:
                tag = f"VM_{re.sub(r'[^A-Za-z0-9_]', '_', r)}"
                copies.append([[e[0] + " AC 1"] if e[0].split()[0] == tag else e for e in base])
            ac = c.run(copies, f"ac dec {_PTS_DEC} {f0:.6g} {f1:.6g}", T, work, timeout, [outs] * len(copies))
            low = _low(ac["vectors"])
            fs = next((v["re"] for k, v in ac["vectors"].items() if k.lower() == "frequency"), [])
            lost = False
            for i, (r, m) in enumerate(srcs):
                h = _h(low, outs, i, len(fs)) if fs else None
                if h is None:
                    needs.append({"check": "noise", "item": name, "why": f"ngspice gave no transfer from {r}'s noise"})
                    lost = True
                    break
                en, fc = m["noise_nv"] * 1e-9, m.get("flicker_hz", 0.0)
                parts[f"{r} (declared {m['noise_nv']:g} nV/√Hz" + (f", 1/f below {fc:g} Hz)" if fc else ")")] = \
                    math.sqrt(integrate(fs, [en * en * (1 + fc / f) * abs(x) ** 2 for f, x in zip(fs, h)]))
            if lost:
                continue
        for k, uv in n["extra_uv"].items():
            parts[k] = uv * 1e-6
        total = math.sqrt(sum(v * v for v in parts.values()))
        if spec:
            curves[f"noise {name}"] = (spec["frequency"]["re"], [math.log10(max(x, 1e-30)) for x in
                                                                   spec.get("onoise_spectrum", {}).get("re", [])])
        what = f"rms noise at {'-'.join(n['out'])}, {f0:g} to {f1:g} Hz, at {T:g} °C" + \
               (f", {'-'.join(n['in'])} shorted" if n["in"] else "")
        contrib = {k: _sig(v * 1e6) for k, v in sorted(parts.items(), key=lambda kv: -kv[1])}
        if "max_uv" in n:
            findings.append({"check": "noise", "item": name, "what": what, "value": _sig(total * 1e6), "unit": "µV rms",
                             "range": [_sig(total * 1e6)] * 2, "want": [0.0, n["max_uv"]],
                             "ok": total * 1e6 <= n["max_uv"] + 1e-12, "contributions_uv": contrib})
        if "max_uvpp" in n:
            pp = total * 1e6 * _PP_PER_RMS
            findings.append({"check": "noise", "item": name, "what": what + f" (peak-to-peak = {_PP_PER_RMS} × rms)",
                             "value": _sig(pp), "unit": "µV pp", "range": [_sig(pp)] * 2, "want": [0.0, n["max_uvpp"]],
                             "ok": pp <= n["max_uvpp"] + 1e-12, "contributions_uv": contrib})
        if "max_uv" not in n and "max_uvpp" not in n:
            findings.append({"check": "noise", "item": name, "what": what, "value": _sig(total * 1e6), "unit": "µV rms",
                             "range": [_sig(total * 1e6)] * 2, "want": [0.0, math.inf], "ok": True,
                             "contributions_uv": contrib})


def integrate(fs: list[float], ys: list[float]) -> float:
    """∫ y df over the sweep, trapezoids in log f (exact for a power law between points)."""
    tot = 0.0
    for j in range(1, len(fs)):
        f0, f1, y0, y1 = fs[j - 1], fs[j], ys[j - 1], ys[j]
        if f1 <= f0:
            continue
        if y0 > 0 and y1 > 0 and y0 != y1:
            k = math.log(y1 / y0) / math.log(f1 / f0)  # y = y0 (f/f0)^k
            tot += y0 * f0 * ((f1 / f0) ** (k + 1) - 1) / (k + 1) if abs(k + 1) > 1e-9 else y0 * f0 * math.log(f1 / f0)
        else:
            tot += (y0 + y1) / 2 * (f1 - f0)
    return tot


# ============================================================================= input protection
def _clamp(c: Circuit, an: dict, findings: list, needs: list, temps: list, work: Path, timeout: float):
    for name, k in an["clamp"].items():
        nin, nout = c.node(k["in"]), c.node(k["out"])
        if nin in c.rails or nin == "0":
            needs.append({"check": "clamp", "item": name, "why": f"{k['in']} is a rail or ground, not an input"})
            continue
        comp, reached = c.reach([nin], through_caps=False)
        if nout not in reached:
            needs.append({"check": "clamp", "item": name,
                          "why": f"unchecked: no DC path from {k['in']} to {k['out']} through parts with a SPICE model; "
                                 f"parts with none on the way: {', '.join(map(str, c.missing_on(reached))) or 'none'}"})
            continue
        blind = c.blind(reached)
        if blind:
            needs.append({"check": "clamp", "item": name, "why": "unchecked: " + "; ".join(blind)})
            continue
        comp_all, _ = c.reach([nin])  # caps too: harmless at DC, and they keep every node defined
        extra = [[f"VCLAMP {nin} 0 DC 0"]]
        hold, _ = _stimulus(c, [], 0, 0, k["hold"], ac=False)
        base = _set(comp_all, {p: nom for p, _, _, nom in c.params(comp_all)}) + extra + hold
        lo, hi = k["range"]
        step = (hi - lo) / 400
        rs = {}
        for r in k["max_ma"]:
            e = next((e for e in comp_all if e[0].split()[0] == r), None)
            if e is None:
                needs.append({"check": "clamp", "item": name, "why": f"{r} is not between {k['in']} and {k['out']}"})
                continue
            t = e[0].split()
            rs[r] = (t[1], t[2], SIM._spice_value(t[3]))
        worst: dict = {}
        for T in temps:
            res = c.run([base], f"dc vclamp__0 {lo:.9g} {hi:.9g} {step:.9g}", T, work, timeout)
            vecs = res["vectors"]
            low = _low(vecs)
            vin = next((v["re"] for kk, v in vecs.items() if kk.lower().endswith("-sweep")), None)
            vo = _vec(low, nout, 0)
            if vin is None or (vo is None and nout != "0"):
                needs.append({"check": "clamp", "item": name, "why": "ngspice gave no sweep"})
                break
            vo = vo["re"] if vo else [0.0] * len(vin)
            iin = low.get("i(vclamp__0)", {}).get("re")
            if iin is None and "max_in_ma" in k:
                needs.append({"check": "clamp", "item": name, "why": "ngspice gave no input current"})
                break
            iin = iin or []

            def node_v(nd):
                if nd == "0":
                    return [0.0] * len(vin)
                v = _vec(low, nd, 0)
                if v is None:
                    raise LookupError(nd)
                return v["re"]

            w = worst
            w.setdefault("out_min", (math.inf, None))
            w.setdefault("out_max", (-math.inf, None))
            for x, y in zip(vin, vo):
                if y < w["out_min"][0]:
                    w["out_min"] = (y, x, T)
                if y > w["out_max"][0]:
                    w["out_max"] = (y, x, T)
            ima = max(abs(i) for i in iin) * 1e3 if iin else 0.0
            if ima > w.get("in_ma", (-1,))[0]:
                w["in_ma"] = (ima, T)
            for r, (a, b, rv) in rs.items():
                tc = an["tempco"].get(r, an["tempco"].get("R", 0.0))
                rt = rv * (1 + tc * (T - _TNOM))
                try:
                    va, vb = node_v(a), node_v(b)
                except LookupError as e:
                    needs.append({"check": "clamp", "item": name, "why": f"ngspice gave no voltage at {e} ({r})"})
                    continue
                ma = max(abs(p - q) / rt for p, q in zip(va, vb)) * 1e3
                if ma > w.get(f"r_{r}", (-1,))[0]:
                    w[f"r_{r}"] = (ma, T)
            if "linear" in k:
                l0, l1 = k["linear"]
                inside = [j for j in range(len(vin)) if l0 - 1e-9 <= vin[j] <= l1 + 1e-9]
                if not inside:
                    needs.append({"check": "clamp", "item": name, "why": "the sweep has no point inside linear"})
                    break
                zero = min(inside, key=lambda j: abs(vin[j]))  # the reference point is inside the window
                dev = max(abs((vo[j] - vo[zero]) - k["gain"] * (vin[j] - vin[zero])) for j in inside) * 1e3
                if dev > w.get("lin", (-1,))[0]:
                    w["lin"] = (dev, T)
        else:
            tn = f" over {', '.join(f'{t:g}' for t in temps)} °C" if len(temps) > 1 else ""
            sweep = f"{k['in']} swept {lo:g} to {hi:g} V"
            if "out_limit" in k:
                (ymin, xmin, tmin), (ymax, xmax, tmax) = worst["out_min"], worst["out_max"]
                ol = k["out_limit"]
                findings.append({"check": "clamp_out", "item": name, "what": f"{k['out']} with {sweep}{tn}",
                                 "value": _sig(ymax), "unit": "V", "range": [_sig(ymin), _sig(ymax)],
                                 "want": [_sig(ol[0]), _sig(ol[1])], "ok": ol[0] - 1e-9 <= ymin and ymax <= ol[1] + 1e-9,
                                 "at": {"min": f"in {xmin:.3g} V", "max": f"in {xmax:.3g} V"}})
            for r, lim in k["max_ma"].items():
                if f"r_{r}" in worst:
                    ma, T = worst[f"r_{r}"]
                    findings.append({"check": "clamp_current", "item": name, "what": f"current in {r} with {sweep}{tn}",
                                     "value": _sig(ma), "unit": "mA", "range": [0.0, _sig(ma)], "want": [0.0, lim],
                                     "ok": ma <= lim + 1e-12})
            if "max_in_ma" in k:
                ma, T = worst["in_ma"]
                findings.append({"check": "clamp_in_current", "item": name, "what": f"current into {k['in']} with {sweep}{tn}",
                                 "value": _sig(ma), "unit": "mA", "range": [0.0, _sig(ma)],
                                 "want": [0.0, k["max_in_ma"]], "ok": ma <= k["max_in_ma"] + 1e-12})
            if "linear" in k:
                dev, T = worst["lin"]
                findings.append({"check": "clamp_linear", "item": name,
                                 "what": f"error at {k['out']} for {k['in']} from {k['linear'][0]:g} to {k['linear'][1]:g} V{tn}",
                                 "value": _sig(dev), "unit": "mV", "range": [0.0, _sig(dev)],
                                 "want": [0.0, k["linear_err_mv"]], "ok": dev <= k["linear_err_mv"] + 1e-12})


# ============================================================================= power-up
def _startup(c: Circuit, an: dict, findings: list, needs: list, work: Path, timeout: float):
    s = an["startup"]
    stop = s["stop_ms"] * 1e-3
    ramps, rail_names = {}, {}
    full_of = {c.node(f): f.lstrip("/") for f in c.knets}
    for nd, vname in c.rails.items():
        net = full_of.get(nd, nd.lstrip("/"))
        d, r = s["rails"].get(net, (0.0, s["default_rise_ms"]))
        ramps[vname] = (d * 1e-3, r * 1e-3)
        rail_names[vname] = net
    for ref, m in an["models"].items():
        if m["kind"] == "source":
            d, r = s["rails"].get(ref, (0.0, s["default_rise_ms"]))
            ramps[f"VM_{re.sub(r'[^A-Za-z0-9_]', '_', ref)}"] = (d * 1e-3, r * 1e-3)
    for k in s["rails"]:
        if k not in an["models"] and c.node(k) not in c.rails:
            needs.append({"check": "startup", "item": k, "why": f"nothing simulated is powered from {k} (no rail, "
                          f"or only parts with no SPICE model on it): its ramp changes nothing"})
    elems = []
    for e in c.elems:
        t = e[0].split()
        if t[0] in ramps and len(t) >= 5 and t[3].upper() == "DC":
            d, r = ramps[t[0]]
            v = float(t[4])
            pts = [(0, 0)] + ([(d, 0)] if d > 0 else []) + [(d + r, v)]
            if d + r < stop:
                pts.append((stop, v))
            elems.append([f"{t[0]} {t[1]} {t[2]} PWL(" + " ".join(f"{a:.9g} {b:.9g}" for a, b in pts) + ")"])
        else:
            elems.append(e)
    elems = _set(elems, {p: nom for p, _, _, nom in c.params(elems)})
    step = stop / 2000
    res = c.run([elems], f"tran {step:.6g} {stop:.6g} 0 {step:.6g}", _TNOM, work, timeout)
    vecs = res["vectors"]
    low = _low(vecs)
    ts = next((v["re"] for k, v in vecs.items() if k.lower() == "time"), [])
    if not ts:
        needs.append({"check": "startup", "item": "startup", "why": "ngspice gave no transient"})
        return

    def wave(nd):
        if nd == "0":
            return [0.0] * len(ts)
        v = _vec(low, nd, 0)
        return v["re"] if v else None

    known = set(c.nodes)
    blind_nets = set()
    for ref, info in c.parts.items():
        for p, d in info.get("pins", {}).items():
            if d.get("type") in _DRIVES and not c.simulated(ref, p):
                blind_nets.add(c.node(d["net"]))
    blind_nets -= set(c.rails) | c.let_go       # a rail's own regulator drives it, and its source or its feed stands for that
    margin = s["margin_v"]
    unjudged, skipped = 0, []
    for ref, info in sorted(c.parts.items()):
        if ref.startswith("#"):
            continue
        pins = info.get("pins", {})
        sup = [c.node(d["net"]) for d in pins.values() if d.get("type") == "power_in"]
        sup = [n for n in sup if n == "0" or (n in known and n not in blind_nets)]
        if not any(d.get("type") == "power_in" for d in pins.values()):
            continue  # not a chip
        if len(sup) < 2 or all(n == "0" for n in sup):
            skipped.append(ref)
            continue
        sw = [wave(n) for n in sup]
        if any(w is None for w in sw):
            skipped.append(ref)
            continue
        top = [max(col) for col in zip(*sw)]
        bot = [min(col) for col in zip(*sw)]
        worst_hi, worst_lo = (0.0, None), (0.0, None)
        for p, d in sorted(pins.items()):
            if d.get("type") in ("power_in", "power_out", "no_connect") or d.get("type") == "passive" and _connector(ref, info):
                continue        # a socket's own contact (a card's detect switch) hangs on no supply of the socket's
            nd = c.node(d["net"])
            if nd == "0" or nd not in known:
                continue
            if nd in blind_nets:
                unjudged += 1
                continue
            w = wave(nd)
            if w is None:
                continue
            for j, (v, a, b) in enumerate(zip(w, top, bot)):
                if v - a > worst_hi[0]:
                    worst_hi = (v - a, (p, d["net"], ts[j], v, a))
                if b - v > worst_lo[0]:
                    worst_lo = (b - v, (p, d["net"], ts[j], v, b))
        for over, info2, side in ((worst_hi[0], worst_hi[1], "above its supply"), (worst_lo[0], worst_lo[1], "below its ground")):
            if info2 is None or over < 1e-6:        # ngspice's rounding
                continue
            p, netn, t, v, ref_v = info2
            findings.append({"check": "startup_pin", "item": f"{ref}.{p}", "what": f"{netn} {side} during power-up "
                             f"(worst at {t * 1e3:.3g} ms: {v:.3g} V against {ref_v:.3g} V)",
                             "value": _sig(over), "unit": "V", "range": [0.0, _sig(over)], "want": [0.0, margin],
                             "ok": over <= margin + 1e-12})
    # not failures (a board with an MCU always has such pins), but said, never passed in silence
    if unjudged:
        c.notes.append(f"startup: {unjudged} chip pin(s) on nets driven by parts with no SPICE model were not judged")
    if skipped:
        c.notes.append(f"startup: no pins judged on {', '.join(skipped)}: "
                       f"fewer than two of their supply pins (typed power_in, ground included) are simulated")
    for n, (by, (lo, hi)) in s["settle"].items():
        nd = c.node(n)
        w = wave(nd)
        if w is None or nd in blind_nets:
            needs.append({"check": "startup_settle", "item": n, "why": "unchecked: the net is not simulated "
                          "(it touches only parts with no SPICE model, or one of them drives it)"})
            continue
        last_out = max((j for j, v in enumerate(w) if not lo - 1e-9 <= v <= hi + 1e-9), default=None)
        settled = 0.0 if last_out is None else (ts[last_out + 1] if last_out + 1 < len(ts) else math.inf)
        findings.append({"check": "startup_settle", "item": n, "what": f"time until {n} stays in {lo:.4g} to {hi:.4g} V",
                         "value": _sig(settled * 1e3), "unit": "ms", "range": [0.0, _sig(settled * 1e3)],
                         "want": [0.0, by], "ok": settled * 1e3 <= by + 1e-9, "final_v": _sig(w[-1])})
    for vname, net in sorted(rail_names.items()):
        i = low.get(f"i({vname.lower()}__0)")
        if i is None:
            continue
        peak = max(abs(x) for x in i["re"])
        if net in s["inrush_a"]:
            lim = s["inrush_a"][net]
            findings.append({"check": "inrush", "item": net, "what": f"peak current from {net} during power-up",
                             "value": _sig(peak), "unit": "A", "range": [0.0, _sig(peak)], "want": [0.0, lim],
                             "ok": peak <= lim + 1e-12})
    for net in s["inrush_a"]:
        if net not in rail_names.values():
            needs.append({"check": "inrush", "item": net, "why": f"unchecked: nothing simulated draws from {net} "
                          f"(its loads have no SPICE model)"})


def _drop_unknown(c: Circuit, an: dict, needs: list):
    """Take out of `an` (in place, on copies) every item that names a net the solved circuit
    doesn't have, as unchecked: an unknown net would otherwise read as fine, and a net name goes
    into ngspice commands."""
    def bad(nets):
        out = []
        for n in nets:
            nd = c.node(n)
            if nd != "0" and (nd not in c.nodes or not SIM._NODE.fullmatch(nd)):
                out.append(n)
        return out

    for sec in ("ac", "noise", "clamp"):
        keep = {}
        for name, a in an[sec].items():
            nets = list(a["in"]) if isinstance(a["in"], (list, tuple)) else [a["in"]]
            nets += list(a["out"]) if isinstance(a["out"], (list, tuple)) else [a["out"]]
            nets += list(a.get("hold", {}))
            miss = bad(nets)
            if miss:
                needs.append({"check": sec, "item": name, "why": f"unchecked: {', '.join(map(str, miss))} is not a net "
                              f"of the simulated circuit (no such net, or only parts with no SPICE model on it)"})
            else:
                keep[name] = a
        an[sec] = keep
    an["match"] = [g for g in an["match"] if all(n in an["ac"] for n in g["items"]) or
                   needs.append({"check": "match", "item": ", ".join(g["items"]),
                                 "why": "unchecked: a channel of this group could not be simulated"})]
    if an["startup"]:
        st = dict(an["startup"])
        settle = {}
        for n, v in st["settle"].items():
            if bad([n]):
                needs.append({"check": "startup_settle", "item": n, "why": "unchecked: the net is not simulated"})
            else:
                settle[n] = v
        st["settle"] = settle
        an["startup"] = st


# ============================================================================= the tool
def _sig(v):
    if v is None:
        return None
    return SIM._sig(v) if math.isfinite(v) else v


def run(schematic_path: str, it: dict, plot_dir: str | None = None, timeout_s: float = 300) -> dict:
    """check_analog with a loaded intent (check_board calls this)."""
    from .design_check import _Board
    an = dict(it.get("analog") or {})
    findings, needs, extra = [], [], {}
    if not wanted(it):                           # nothing was looked at: not a pass (verdict.py)
        return {**VD.verdict(False, "nothing to check: give analog ac, noise, clamp or startup in the intent"),
                "findings": [], "needs": []}
    timeout = CV._finite(timeout_s, "timeout_s")
    b = _Board(schematic_path, it)
    temps = sorted({_TNOM, *an["temperature"]})
    curves: dict = {}

    def then(ctx, work):
        c = Circuit(ctx, b, an)
        _drop_unknown(c, an, needs)
        if an["ac"]:
            st = _ac(c, an, findings, needs, temps, work, timeout, an["monte_carlo"], curves)
            if st:
                extra["monte_carlo"] = st
        if an["noise"]:
            _noise(c, an, findings, needs, temps, work, timeout, curves)
        if an["clamp"]:
            _clamp(c, an, findings, needs, temps, work, timeout)
        if an["startup"]:
            _startup(c, an, findings, needs, work, timeout)
        if c.notes:
            extra["notes"] = c.notes

    CV._check_voltages(schematic_path, rails={n: v[0] for n, v in it["rails"].items()}, then=then, timeout_s=timeout)
    if plot_dir:
        d = Path(plot_dir)
        d.mkdir(parents=True, exist_ok=True)
        extra["plots"] = []
        for name, (fs, ys) in curves.items():
            if not fs or not ys:
                continue
            f = d / (re.sub(r"[^A-Za-z0-9_.-]+", "_", name) + ".png")
            noise = name.startswith("noise ")
            SIM._plot_png(f, fs, "frequency", {name: ys}, "log10 V/sqrt(Hz)" if noise else "dB", True,
                          f"{'noise density' if noise else 'response'}: {name}")
            extra["plots"].append(str(f))
    # an item that was asked for and not judged fails, whatever stopped it
    for n in needs:
        if not n["why"].startswith("unchecked"):
            n["why"] = "unchecked: " + n["why"]
    failed = not all(f["ok"] for f in findings)
    v = VD.verdict(failed or bool(needs))       # an item asked for and not judged fails (see above)
    return {**v, "findings": findings, "needs": needs, "temperatures": temps, **extra}


@mcp.tool()
def check_analog(schematic_path: str, intent: dict | str | None = None, plot_dir: str | None = None,
                 timeout_s: float = 300) -> dict:
    """Check the analog behaviour the intent's "analog" section asks for, with ngspice: frequency
    response (ac: passband gain, -3 dB corner, attenuation at a frequency, peaking, phase; each over
    the parts' tolerance corners and every analog.temperature), channel matching (match), noise
    integrated over a band (noise: resistor and model noise, declared source noise with 1/f, and
    datasheet extras), input protection under a DC sweep (clamp: protected pin voltage, resistor and
    input current, linearity inside the signal range) and power-up (startup: pins within their chip's
    supply while rails ramp, settling, inrush). Parts with no SPICE model take analog.models (tvs,
    bead, source, clamp, diode, short) or are left out; what can't then be computed is listed in
    needs as unchecked and fails. plot_dir: write each response and noise density as a PNG.
    Returns {status, passed, findings [{check, item, what, value, range, want, ok}], needs, temperatures,
    monte_carlo?, plots?}: passed None with status 'not checked' and why when the intent asks for nothing."""
    from .design_check import load_intent
    it = load_intent(intent, schematic_path)
    return run(schematic_path, it, plot_dir, timeout_s)
