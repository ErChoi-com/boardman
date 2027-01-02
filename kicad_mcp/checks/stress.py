"""Component stress: does every part stay inside its ratings, with margin, at the worst corner?

check_design asks whether a value is what was meant; this asks whether the parts survive it
(PSpice's "Smoke" analysis, kept to closed-form maths plus ngspice DC). It walks the power tree
from the netlist: regulators by their pin names (VIN/VI/IN in, VOUT/VO/OUT out; a switcher's OUT is
the switch node, its inductor's far side is the rail; a buck built of parts is found by its FET: a
channel from a rail to a node with one inductor on and a catch diode up from ground), series links that carry a rail through
(fuses, ferrite beads, 0 Ω resistors, series inductors, series FETs and diodes), and the loads the
intent gives per net. Every current then follows: a rail's current is its loads plus the input
current of every regulator it feeds (a linear one: Iout + Iq; a buck: Vout·Iout / (eff·Vin_min)).

intent additions (load_intent checks them):
  "loads":   {"+3V3": 0.25, "+3.3VA": 0.02}      amps drawn by parts with no model, per net (0 is allowed)
  "sources": ["Net-(J1-Pin_1)"]                   where power enters, when no regulator feeds the rail
  "parts":   {"L1": {"isat": 3.2, "irms": 2.8}, "FB1": {"i_max": 0.5}, "Q9": {"waive": "why"},
              "Q4": {"fsw": 130e3, "eff": 0.85, "vgs_drive": 8.5}}   # a discrete buck's switch FET
  "derating": {"semi_voltage": 0.7}               overrides of DERATING, by key
  "ambient_c_max": 50                             °C, for junction temperatures (default AMBIENT_C_MAX)

Ratings come from the intent's parts, else a small datasheet table matched on the part's Value
(each finding says which: src intent / table / value / package). A power-path part (regulator, its
inductor and catch diode, a series link, a TVS on a rail, a polarised cap on a regulator's input or
output) whose rating is unknown is a failure, not a pass: give it in parts, or waive it there.

Checks, each against its rating times a derating fraction (DERATING):
  reg_current        Iout ≤ i_max                         ldo_dropout     Vin_min − Vout_max ≥ vdo
  linear_heat        Ta + ((Vin_max − Vout_min)·Iout + Vin_max·Iq)·θja ≤ tj_max − tj_margin_c
  buck_headroom      Vin_min − Vout_max ≥ vdo
  inductor_peak      Iout + ΔI/2 ≤ isat,  ΔI = (Vin_max − Vout)·D / (L_min·fsw),  D = (Vout + Vf)/(Vin_max + Vf)
  inductor_rms       √(Iout² + ΔI²/12) ≤ irms
  diode_current      Iout·(1 − D_min) ≤ if_avg            diode_voltage   Vin_max ≤ vrrm
  diode_polarity     the volts a diode sees from anode to cathode ≤ 0: a catch diode, a diode from a rail to ground,
                     and a flyback diode (across a load that a transistor switches to ground) each must block. A
                     buck known to need a catch diode (_CATCH, or its symbol's description) and drawn without fails
  cin_ripple         √Σ(Iout·√(D(1−D)))² over the regulators on one input net ≤ Σ ripple_a of its caps
  cout_ripple        ΔI/√12 ≤ Σ ripple_a of the caps on the output net
  link_current       a fuse's ihold, a bead / jumper / inductor's i_max or irms, a FET's or diode's
  fet_vgs, fet_vds   rail max (or the gate zener's Vz max) ≤ vgs_max; rail max ≤ vds_max
  link_heat          Ta + (I²·Rds_on or I·Vf)·θja ≤ tj_max − tj_margin_c; a series resistor of at most
                     SERIES_R_MAX in a rail (a shunt, a damping resistor): I²·R ≤ its power rating
  link_drop          such a resistor, of any value, between two rails of the intent with the same voltage: min of
                     the first − I·R ≥ min of the second
  discrete buck FET  switch_current  inductor peak ≤ i_max;  fet_vds  Vin_max + Vf ≤ vds_max;
                     fet_vgs  parts.<ref>.vgs_drive (or a gate zener, else the rail) ≤ vgs_max;
                     switch_heat  Ta + Iout²·D_max·Rds_on·θja (conduction only)
  tvs_standoff       rail max ≤ vrwm (a TVS that conducts at its working voltage burns)
  cap_voltage, cap_polarity, resistor_power: ngspice DC with the intent rails at their corners
                     (every min/max combination up to CORNER_RAILS_MAX rails; beyond that all-min,
                     all-max and each rail alone at its other end); a net no model drives takes its
                     rail's voltage when a series link joins it to one. A resistor or cap on a net
                     no DC run can solve (a comparator output, a switching node) is listed under needs
                     (not blocking) instead of being skipped.
Not checked (listed under not_checked): inrush, polyfuse trip time, track and via current (PCB
copper), switching-regulator dissipation, discontinuous-mode bucks.
"""
from __future__ import annotations

import itertools
import math
import re

from . import check_voltages as CV
from . import dc_currents as DCI
from . import simulate as SIM
from . import verdict as VD
from ..app import mcp

# derating: the share of a rating a part may use (fractions), plus margins; the intent overrides any key
DERATING = {
    "resistor_power": 0.5,
    "cap_voltage_ceramic": 0.5,        # X5R / X7R lose capacitance under DC bias
    "cap_voltage_electrolytic": 0.8,
    "cap_voltage_tantalum": 0.5,
    "cap_voltage_unknown": 0.5,        # dielectric not known: the strictest
    "cap_ripple": 0.8,
    "semi_voltage": 0.8,
    "semi_current": 0.8,
    "inductor_current": 0.8,
    "fuse_hold": 0.8,
    "tj_margin_c": 25.0,               # °C kept below a part's maximum junction temperature
    "theta_ja_scale": 1.0,             # multiplies table θja (minimum-pad figures)
    "cap_reverse_v": 0.1,              # V a polarised cap may sit reversed (solver noise, not a design)
}
_FRACTIONS = tuple(k for k in DERATING if k not in ("tj_margin_c", "theta_ja_scale", "cap_reverse_v"))
AMBIENT_C_MAX = 40.0                   # °C, inside an enclosure
CORNER_RAILS_MAX = 4                   # rails varied in every combination (2^n DC runs in one ngspice call)
L_TOL_DEFAULT = 0.2                    # inductor tolerance when nothing says
SWITCHED_R_MAX = 100.0                 # Ω: a resistor this small from a rail to a switched net is a load, not a pull-up
SERIES_R_MAX = 1.0                     # Ω: a resistor this small between two non-signal nets carries a rail
ZENER_TOL = {"A": 0.01, "B": 0.02, "C": 0.05, "D": 0.10}  # BZT52C10: 'C' = ±5 %

PART_KEYS = ("kind", "i_max", "vdo", "iq", "eff", "fsw", "tj_max", "theta_ja", "isat", "irms", "if_avg",
             "vrrm", "vf", "vds_max", "vgs_max", "rds_on", "ihold", "vrwm", "vz", "ripple_a", "p_max", "v_max",
             "waive", "vin_max", "vih", "vgs_drive",
             # circuit_props.py: models for the ngspice property tests
             "r", "l", "vth", "rds_vgs", "vf_i", "vbr", "vbr_max", "vbr_i", "clamp", "esd_kv", "v_abs", "vout_tol", "vout_tc", "i_lim",
             # dc_currents: an LED's or signal diode's maximum forward current, a connector's current per pin
             "if_max", "i_pin")
_KINDS = ("linear", "buck")
_IN_PINS = ("VIN", "VI", "IN")
SIGNAL_PIN_TYPES = ("input", "output", "bidirectional", "tri_state", "open_collector", "open_emitter")
POWER_PIN_TYPES = ("power_in", "power_out")
_OUT_PINS = ("VOUT", "VO", "OUT")
_SW_PINS = ("SW", "LX", "PH")  # a switcher's switch node, when it has no OUT pin (TPS5430: PH)
NOT_CHECKED = ["inrush and hot-plug (needs a transient run)", "polyfuse trip time",
               "track and via current on the PCB copper", "switching-regulator dissipation",
               "discontinuous-mode bucks at light load"]

# datasheet facts (maximum or worst-case figures, over temperature), matched on the part's Value; the first that fits counts.
# fsw: the lowest, where an inductor's ripple is largest. vdo of a buck: what its switch drops at full current.
_TABLE = [
    (r"LM2596", {"kind": "buck", "i_max": 3.0, "fsw": 110e3, "eff": 0.73, "vdo": 1.5, "tj_max": 125.0}),                # TI SNVS124
    (r"LM2576", {"kind": "buck", "i_max": 3.0, "fsw": 42e3, "eff": 0.75, "vdo": 2.0, "tj_max": 125.0}),                 # TI SNVS107
    (r"(TLV|LM)1117I", {"kind": "linear", "i_max": 0.8, "vdo": 1.4, "iq": 0.015, "tj_max": 125.0}),                     # TI SLVS561, SNOS412
    (r"AMS1117|LD1117|TLV1117|LM1117", {"kind": "linear", "i_max": 0.8, "vdo": 1.3, "iq": 0.01, "tj_max": 125.0}),      # and AMS, ST
    (r"LM317", {"kind": "linear", "i_max": 1.5, "vdo": 3.0, "iq": 0.01, "tj_max": 125.0}),
    (r"AO3401", {"vds_max": 30.0, "vgs_max": 12.0, "i_max": 4.0, "rds_on": 0.085, "tj_max": 150.0}),
]
# whether a buck's low side is a diode outside the chip (the datasheets' own typical circuits: TI SNVS124, SNVS107, SLVS632, SLVS757,
# SNVSAA5, SNVSA81, SNVSA24, SNVSAH7..9, MPS MP1584, XLSEMI XL4015) or a second switch in it (SNVS783, SNVS787, SLVSAG7, SLVSCB0,
# SLVSDG6, SLVSD26). For another part its symbol's description may say
_CATCH = [(re.compile(p, re.I), need) for p, need in (
    (r"LM2596|LM2576|TPS54(3[01]|50)(?!\d)|LMR1(40[23]|60[0123])\d|MP1584|XL401[56]", True),
    (r"LM501[78]|TPS6213\d|TPS56[23]200|TPS54[23]02", False))]
_SS = re.compile(r"^SS([1-9])([2-9]|10)\b", re.I)           # SS34: 3 A, 40 V Schottky
_TVS = re.compile(r"^(?:SMA|SMB|SMC)J(\d+(?:\.\d+)?)C?A?\b", re.I)  # SMBJ16A: Vrwm 16 V
_AMPS = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(m?)A\b")
_THETA_JA = [("SOT-223", 90.0), ("TO-263", 50.0), ("TO-252", 80.0), ("TO-220", 65.0), ("SOT-23", 250.0),
             ("SOD-123", 340.0), ("D_SMA", 100.0), ("D_SMB", 75.0), ("D_SMC", 60.0), ("SOIC-8", 160.0)]
_SS_VF = 0.55     # V, Schottky forward drop at rated current (SS1x-SS3x, 40 V class)


# ----------------------------------------------------------------------------- intent
def parse_intent(it: dict, net, ref, num, dictv, only) -> dict:
    """The stress keys of an intent, checked (net/ref/num/dictv/only: load_intent's helpers)."""
    out = {"loads": {}, "load_parts": {}, "sources": [], "parts": {}, "derating": {}, "ambient_c_max": None}
    for n, v in dictv(it.get("loads", {}), "loads").items():
        if isinstance(v, dict):  # {ref: amps}: where the load is drawn (the copper check places it)
            per = {}
            for r, x in v.items():
                a = num(x, f"loads[{n!r}][{r!r}]")
                if a < 0:
                    raise ValueError(f"loads[{n!r}][{r!r}]: amps must be >= 0, got {a}")
                per[ref(r, "loads")] = a
            out["load_parts"][net(n, "loads")] = per
            out["loads"][n.lstrip("/")] = sum(per.values())
            continue
        a = num(v, f"loads[{n!r}]")
        if a < 0:
            raise ValueError(f"loads[{n!r}]: amps must be >= 0, got {a}")
        out["loads"][net(n, "loads")] = a
    src = it.get("sources", [])
    if not isinstance(src, list):
        raise TypeError(f"sources must be a list of net names, got {type(src).__name__}")
    out["sources"] = [net(n, "sources") for n in src]
    for r, v in dictv(it.get("parts", {}), "parts").items():
        v = dictv(v, f"parts[{r!r}]")
        only(v, PART_KEYS, f"parts[{r!r}]")
        d = {}
        for k, x in v.items():
            if k == "waive":
                if not isinstance(x, str) or not x.strip():
                    raise ValueError(f"parts[{r!r}].waive: give the reason as text")
                d[k] = x.strip()
            elif k == "clamp":
                if not (isinstance(x, list) and len(x) >= 1 and all(isinstance(p, list) and len(p) == 2 for p in x)):
                    raise ValueError(f"parts[{r!r}].clamp: give [[amps, volts], ...] from the datasheet (one point or more)")
                d[k] = [[num(a, f"parts[{r!r}].clamp amps"), num(v, f"parts[{r!r}].clamp volts")] for a, v in x]
            elif k == "kind":
                if x not in _KINDS:
                    raise ValueError(f"parts[{r!r}].kind: one of {list(_KINDS)}, got {x!r}")
                d[k] = x
            else:
                d[k] = num(x, f"parts[{r!r}].{k}")
                if (d[k] < 0 and k != "vout_tc") or (k in ("eff", "vbr_i") and not 0 < d[k] <= (1 if k == "eff" else 1e3)):
                    raise ValueError(f"parts[{r!r}].{k}: out of range: {x!r}"
                                     + (" (give the size of the rating, without a minus sign)" if d[k] < 0 else ""))
        if d.get("vbr_max", math.inf) < d.get("vbr", 0):
            raise ValueError(f"parts[{r!r}]: vbr_max {d['vbr_max']:g} V is below vbr {d['vbr']:g} V")
        out["parts"][ref(r, "parts")] = d
    for k, v in dictv(it.get("derating", {}), "derating").items():
        if k not in DERATING:
            raise ValueError(f"derating: unknown key {k!r}; allowed: {list(DERATING)}")
        x = num(v, f"derating[{k!r}]")
        if k in _FRACTIONS and not 0 < x <= 1:
            raise ValueError(f"derating[{k!r}]: a fraction above 0 and at most 1, got {x}")
        if k not in _FRACTIONS and x < 0:
            raise ValueError(f"derating[{k!r}]: must be >= 0, got {x}")
        out["derating"][k] = x
    if it.get("ambient_c_max") is not None:
        out["ambient_c_max"] = num(it["ambient_c_max"], "ambient_c_max")
    return out


def raw_intent(it: dict) -> dict:
    """The stress keys of a loaded intent, back in intent form (for check_board's re-calls)."""
    loads = {n: (dict(it["load_parts"][n]) if n in it.get("load_parts", {}) else a) for n, a in it["loads"].items()}
    return {"loads": loads, "sources": list(it["sources"]),
            "parts": {r: dict(d) for r, d in it["parts"].items()}, "derating": dict(it["derating"]),
            **({"ambient_c_max": it["ambient_c_max"]} if it["ambient_c_max"] is not None else {})}


# ----------------------------------------------------------------------------- part data
def _data(b, ref) -> tuple[dict, dict]:
    """(ratings, source per key): the table by Value, then the intent's parts (which win)."""
    info = b.parts[ref]
    val = str(info.get("value", "")).strip()
    d, src = {}, {}
    for pat, row in _TABLE:
        if re.search(pat, val, re.I):
            d.update(row)
            src.update({k: f"table {pat}" for k in row})
            break
    m = _SS.match(val)
    if m:
        d.update({"if_avg": float(m.group(1)), "vrrm": float(m.group(2)) * 10, "vf": _SS_VF, "tj_max": 125.0})
        src.update({k: "table SSxy" for k in ("if_avg", "vrrm", "vf", "tj_max")})
    m = _TVS.match(val)
    if m:
        d["vrwm"], src["vrwm"] = float(m.group(1)), "table SMxJ"
    if _is_zener(info):
        m = re.search(r"([ABCD])(\d+)V?(\d*)$", val.split()[0] if val else "", re.I) or \
            re.search(r"(?:^|[^\d])()(\d+)V(\d*)", val, re.I)
        if m:
            vz = float(f"{m.group(2)}.{m.group(3) or 0}")
            d["vz"] = vz * (1 + ZENER_TOL.get((m.group(1) or "C").upper(), ZENER_TOL["C"]))
            src["vz"] = "value (Vz max)"
    if _is_fuse(info) and "ihold" not in d:
        m = _AMPS.search(val)
        if m:
            d["ihold"] = float(m.group(1)) * (1e-3 if m.group(2) else 1.0)
            src["ihold"] = "value (hold current)"
    fp = str(info.get("footprint", ""))
    th = next((t for p, t in _THETA_JA if p.lower() in fp.lower()), None)
    if th is not None:
        d["theta_ja"], src["theta_ja"] = th, "package"
    over = b.it["parts"].get(ref, {})
    d.update(over)
    src.update({k: "intent" for k in over})
    return d, src


CHIP_REF = re.compile(r"^(U|IC|A|M)\d")  # ICs and modules: they draw current no part model on the board gives


def _chips_on(b, tree, comp) -> list[str]:
    """ICs, modules and motors drawing from this rail component, other than its regulators: those with a
    power_in pin on it (an ESD array's I/O pins, a pot's ends or a chip's EN input draw nothing worth a
    budget). A part whose pins carry no type at all counts: nothing says it does not draw."""
    regs, out = set(tree.regs), set()
    for n in comp:
        for r, p in b.nets.get(n.lstrip("/"), []):
            if not CHIP_REF.match(r) or r in regs:
                continue
            pins = (b.parts.get(r, {}) or {}).get("pins", {}) or {}
            typed = [x.get("type") for x in pins.values() if isinstance(x, dict) and x.get("type")]
            if not typed or (pins.get(p) or {}).get("type") == "power_in":
                out.add(r)
    return sorted(out)


def _budgets(run, tree) -> dict:
    """{name: verdict} of the power budget, from the findings and needs check_stress made:
      rail_loads       every rail with something drawing from it has a load (loads.<rail>); a missing one
                       is counted as 0 A in every budget above it, so it is 'not checked' and names the chips
      regulator_budget each regulator's output current (the loads below it) ≤ i_max · semi_current; not
                       checked where a load below it is missing, or a switcher below it has no sourced
                       efficiency (its input current is then only its output current, a lower bound)
      regulator_heat   linear regulators' (Vin − Vout) · Iout + Vin · Iq against tj_max − margin at
                       ambient_c_max (linear_heat); switchers: not checked (switching losses: NOT_CHECKED)"""
    b = run.b
    needs = {(n["check"], n["part"]): n for n in run.needs}
    missing = [n for n in run.needs if n["check"] == "loads"]
    checks = {}
    if not tree.power:
        checks["rail_loads"] = VD.not_there("no powered rail")
    else:
        checks["rail_loads"] = VD.verdict(False, "; ".join(n["why"] for n in missing) or None)
    if not tree.regs:
        checks["regulator_budget"] = VD.not_there("no regulator")
        checks["regulator_heat"] = VD.not_there("no regulator")
        return checks
    miss_comps = {tree.comp_of.get(n["part"]) for n in missing}
    no_eff = {ref for ref, r in tree.regs.items() if r["kind"] != "linear" and "eff" not in _data(b, ref)[0]}

    def below(ref, seen=None):
        """Rail components fed by this regulator, and by the regulators those feed."""
        seen = set() if seen is None else seen
        comp = tree.comp_of.get(tree.regs[ref]["vout"])
        if comp is None or comp in seen:
            return seen
        seen.add(comp)
        for r2, r in tree.regs.items():
            if tree.comp_of.get(r["vin"]) == comp:
                below(r2, seen)
        return seen
    failed, gaps, judged = False, [], 0
    waived = sorted(ref for ref in tree.regs if ref in run.waived)
    for ref in sorted(tree.regs):
        if ref in run.waived:
            continue
        r = tree.regs[ref]
        comps = below(ref)
        # a discrete switch's current is judged at its peak (switch_current), not as Iout against i_max
        mine = ("switch_current",) if r.get("switch") else ("reg_current",)
        f = [x for x in run.findings if x["part"] == ref and x["check"] in mine]
        why = []
        if comps & miss_comps:
            why.append("a load below it is not given")
        sw = sorted(r2 for r2 in no_eff if r2 != ref and tree.comp_of.get(tree.regs[r2]["vin"]) in comps)
        if sw:
            why.append(f"no efficiency for {', '.join(sw)} below it")
        if not f:
            n = needs.get((mine[0], ref)) or needs.get(("regulator", ref))
            why.append(n["why"] if n else "its output current was not judged")
        failed |= any(not x["ok"] for x in f)
        judged += bool(f) and not why
        if why:
            gaps.append(f"{ref}: {'; '.join(why)}")
    if waived:
        gaps.append(f"waived: {', '.join(waived)}")
    checks["regulator_budget"] = VD.verdict(failed, "; ".join(gaps) or None, partly=judged > 0)
    # heat: every regulator not waived is judged or named
    heat, gaps = [], []
    for ref in sorted(tree.regs):
        if ref in run.waived:
            continue
        r = tree.regs[ref]
        if r["kind"] == "linear":
            f = [x for x in run.findings if x["part"] == ref and x["check"] == "linear_heat"]
            heat += f
            if not f:
                n = needs.get(("linear_heat", ref)) or needs.get(("regulator", ref))
                gaps.append(f"{ref}: {n['why'] if n else 'its dissipation was not worked out'}")
        else:
            sh = [x for x in run.findings if x["part"] == ref and x["check"] == "switch_heat"]
            heat += sh
            gaps.append(f"{ref}: a switching regulator's switching losses and catch-diode heat are not modelled"
                        + (" (its switch's conduction heat is judged: switch_heat)" if sh else ""))
    if waived:
        gaps.append(f"waived: {', '.join(waived)}")
    checks["regulator_heat"] = VD.verdict(any(not x["ok"] for x in heat), "; ".join(gaps) or None,
                                          partly=bool(heat))
    return checks


def _is_zener(info) -> bool:
    return "ZENER" in str(info.get("lib", "")).upper() or bool(re.match(r"(BZT52|BZX|MMSZ)", str(info.get("value", "")), re.I))


def _is_tvs(info) -> bool:
    return "TVS" in str(info.get("lib", "")).upper() or bool(_TVS.match(str(info.get("value", "")).strip()))


def _is_fuse(info) -> bool:
    lib = str(info.get("lib", "")).upper()
    return "FUSE" in lib or "POLYFUSE" in lib


def _is_led(ref, info) -> bool:
    return "LED" in (str(info.get("lib", "")) + " " + ref).upper()


def _is_polarised(info) -> bool:
    lib = str(info.get("lib", "")).upper()
    return "POLARIZED" in lib or "POLARISED" in lib or lib.endswith(":CP") or "C_POL" in lib


_TYPE_FIELD = {"dielectric", "type", "technology", "material"}      # a field that says what a part is made of
_MAKER_FIELD = {"manufacturer", "maker", "mfr", "mfg", "mf", "manf", "brand", "vendor", "supplier", "distributor", "datasheet"}
_TANTALUM = {"tant", "tantal", "tantalum"}
_CERAMIC = re.compile(r"[xyz][2-9][c-hj-np-v]|[cb][0o][gh]|np[0o]|u2j|ceramic|mlcc")     # EIA codes: X7R, Y5V, C0G


def _words(*texts) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", " ".join(str(t) for t in texts).lower()))


def _field(name) -> set[str]:
    """The words of a field's name: 'CapacitorType', 'capacitor_type' and 'Capacitor Type' are {capacitor, type}."""
    return _words(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(name)))


def _dielectric(info) -> str:
    """'ceramic', 'tantalum', 'electrolytic' or 'unknown', in whole words of what the part states. A ceramic code wins; then
    "tantalum" anywhere but in a maker's or supplier's name; electrolytic, the loosest limit, only where the Value, a
    field that states a type or the footprint's own name (CP_Elec, C_Elec, CP_Radial, CP_Axial) says so. A polarised
    symbol alone says neither. A library's nickname counts for nothing."""
    own = lambda lib_id: str(lib_id).split(":")[-1]  # noqa: E731
    fields = {k: v for k, v in info.get("fields", {}).items() if k.lower() not in ("footprint", "sim.library", "sim.name")}
    fp = own(info.get("footprint", ""))
    stated = _words(info.get("value", ""), *(v for k, v in fields.items() if _field(k) & _TYPE_FIELD))
    if any(_CERAMIC.fullmatch(w) for w in stated):
        return "ceramic"
    if _TANTALUM & (stated | _words(fp, own(info.get("lib", "")), *(v for k, v in fields.items() if not _field(k) & _MAKER_FIELD))):
        return "tantalum"
    if any(re.fullmatch(r"electrolytics?|alumini?um|alumini?umelectrolytic", w) for w in stated) \
            or re.match(r"(CP?_Elec|CP_Radial|CP_Axial)(_|$)", fp, re.I):
        return "electrolytic"
    if re.match(r"c_\d{4}_", fp.lower()) and not _is_polarised(info):
        return "ceramic"
    return "unknown"


def _ohms(b, ref) -> float | None:
    return SIM.kicad_value(b.parts[ref].get("value", ""), "R")


def which_supply(nets: list[str]) -> str:
    return f"power could enter on {' or '.join(nets)}: each has a connector. List the one it enters by in the intent's sources"


# ----------------------------------------------------------------------------- the power tree
class _Tree:
    def __init__(self, b, nominal: bool = False):
        self.b = b
        self.nominal = nominal  # True: buck input currents at nominal Vin (the budget); else at Vin min (the checks)
        it = b.it
        self.loads = it["loads"]
        self.regs: dict = {}      # ref -> {kind, vin, vout, sw, ind, diode}
        self.needs: list = []
        self.power_parts: set = set()
        for ref, info in sorted(b.parts.items()):
            if ref.startswith("#"):
                continue
            fn = info.get("pinfn", {}) or {}
            vin = next((fn[p].lstrip("/") for p in _IN_PINS if p in fn), None)
            out = next((fn[p].lstrip("/") for p in _OUT_PINS + _SW_PINS if p in fn), None)
            if not vin or not out or b.ground(vin) or b.ground(out):
                continue
            data, _ = _data(b, ref)
            lib = str(info.get("lib", ""))
            kind = data.get("kind") or ("linear" if lib.startswith("Regulator_Linear")
                                        else "buck" if lib.startswith("Regulator_Switching") else None)
            if kind is None:
                continue  # an IC with IN / OUT pins that is not a regulator (a switch, a buffer)
            r = {"kind": kind, "vin": vin, "vout": out, "sw": None, "ind": None, "diode": None}
            if kind == "buck":
                ls = b.on(out, "L")
                if len(ls) != 1:
                    self.needs.append({"check": "regulator", "part": ref, "power_path": True,
                                       "why": f"switcher with {len(ls)} inductor(s) on its OUT {out}: only bucks "
                                              f"(one inductor to the rail) are supported"})
                    continue
                r["sw"], (r["ind"], r["vout"]) = out, ls[0]
                r["catch"] = self._catch(ref, out)
                ds = [d for d in r["catch"]["right"] if b.two_pin(d)]
                r["diode"] = ds[0] if len(ds) == 1 else None
            self.regs[ref] = r
        for ref, info in sorted(b.parts.items()):     # bucks built from parts: a FET switch, no IC
            if not ref.startswith("#") and ref not in self.regs:
                r = self._discrete_buck(ref, info)
                if r:
                    self.regs[ref] = r
        sw_nets = {r["sw"] for r in self.regs.values() if r["sw"]}
        self.flybacks: dict = {}  # diode -> (anode net, cathode net, transistor, does it block)
        self.switched = self._switched(sw_nets)
        self.links = {}           # ref -> (net a, net b, kind)
        for ref, info in sorted(b.parts.items()):
            if ref.startswith("#") or ref in self.regs:
                continue
            k = self._link_kind(ref, info, sw_nets)
            if k:
                self.links[ref] = k
        # components: nets joined by links
        self.comp_of: dict = {}
        parent: dict = {}

        def find(x):
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for a, c, _ in self.links.values():
            parent[find(a)] = find(c)
        nets = set(b.nets) | {n for a, c, _ in self.links.values() for n in (a, c)}
        groups: dict = {}
        for n in nets:
            groups.setdefault(find(n), set()).add(n)
        for g in groups.values():
            for n in g:
                self.comp_of[n] = frozenset(g)
        # which components carry power
        marks = set(self.loads) | set(it["sources"]) | set(it["rails"])
        for r in self.regs.values():
            marks |= {r["vin"], r["vout"]}
        self.power = {self.comp_of[n] for n in marks if n in self.comp_of and not b.ground(n)}
        self.links = {r: k for r, k in self.links.items() if self.comp_of[k[0]] in self.power}
        self._iout: dict = {}
        self._busy: set = set()

    def _catch(self, ref, sw) -> dict:
        """The diodes between a buck's switch node and its ground: {right: cathode on the node, reversed: anode on it}."""
        b = self.b
        own = {d["net"] for d in b.parts[ref].get("pins", {}).values() if re.fullmatch(r"[AP]?GND\d*|VSS", str(d["name"]).upper())}
        out = {"right": [], "reversed": []}
        for d in sorted({r for r, _ in b.nets.get(sw, []) if r[:1] == "D"}):
            info = b.parts[d]
            if _is_zener(info) or _is_tvs(info) or _is_led(d, info):
                continue
            pins = [(str(p["name"]).upper()[:1], p["net"]) for p in info.get("pins", {}).values()]
            for way, here, there in (("right", "K", "A"), ("reversed", "A", "K")):
                if (here, sw) in pins and any(name == there and (b.ground(n) or n in own) for name, n in pins):
                    out[way].append(d)
        return out

    def _pulled_low(self, net) -> str | None:
        """The transistor that switches net to ground: its drain or collector is there, its source or emitter on ground,
        maybe through a resistor that senses the current."""
        b = self.b
        for ref in sorted({r for r, _ in b.nets.get(net, []) if r[:1] == "Q" or str(b.parts[r].get("lib", "")).startswith("Transistor_")}):
            pins = {str(p["name"]).upper(): p["net"] for p in b.parts[ref].get("pins", {}).values()}
            for name, n in pins.items():
                low = pins.get({"D": "S", "C": "E"}.get(name[:1], "") + name[1:]) if n == net else None
                if low and (b.ground(low) or any(b.ground(o) and (v := SIM.kicad_value(b.parts[r].get("value", ""), "R")) is not None
                                                 and v <= SERIES_R_MAX for r, o in b.on(low, "R"))):
                    return ref
        return None

    def _flyback(self, ref, a, k):
        """A diode across a load that a transistor switches to ground: no series link, it carries nothing until the
        transistor lets go. Either way round. Not a boost's: there an inductor or transformer brings the current from another net."""
        b = self.b
        for way, low, rail in ((True, a, k), (False, k, a)):
            if q := self._pulled_low(low):
                fed = [set(b.pins.get(r, {}).values()) - {low} for r, _ in b.nets[low] if r[:1] in "LT" and not _is_led(r, b.parts[r])]
                if way and any(o != {rail} for o in fed):
                    return False
                self.flybacks[ref] = (a, k, q, way)
                return True
        return False

    def _discrete_buck(self, ref, info):
        """A buck converter made of discrete parts (no regulator IC): a FET whose channel joins a rail
        to a switch node, where one inductor goes on to another net and a catch diode comes up from
        ground (anode on ground, cathode on the node). Without this the FET read as a series pass
        element carrying the input rail straight to the output (fet_vgs from the full rail, the whole
        load current as DC heat), and the inductor and diode went unchecked. The FET's ref then
        stands for the converter: its parts entry gives kind, fsw and eff as for an IC."""
        b = self.b
        fn = info.get("pinfn", {}) or {}
        if ref[:1] != "Q" or not {"D", "S"} <= set(fn):
            return None
        d, s = fn["D"].lstrip("/"), fn["S"].lstrip("/")
        for vin, sw in ((s, d), (d, s)):     # P-FET high side: source on the rail; N-FET: drain
            if b.ground(vin) or b.ground(sw) or b.rail(vin) is None or b.rail(sw) is not None:
                continue
            ls = [(lr, o) for lr, o in b.on(sw, "L") if not b.ground(o)]
            ds = [dr for dr, o in b.on(sw, "D") if b.ground(o)
                  and (b.parts[dr].get("pinfn", {}) or {}).get("K", "").lstrip("/") == sw]
            if len(ls) == 1 and len(ds) == 1:
                kind = _data(b, ref)[0].get("kind", "buck")
                return {"kind": kind, "vin": vin, "vout": ls[0][1], "sw": sw, "ind": ls[0][0], "diode": ds[0],
                        "switch": ref}
        return None

    def _switched(self, sw_nets) -> dict:
        """{net: {rail, by, enters, exits, sense, home}} for each net a transistor to ground switches: the loaded rail whose
        current comes back by it, the parts that current leaves the rail by, where it enters the net and leaves it (as
        (ref, pin)), {net: (enters, exits)} of a sense resistor's net behind the transistor, and where it meets ground.
        A load between a rail and such a net (a strip, a motor, a relay on a connector or on the board) has no ground pin."""
        b, out = self.b, {}
        at = lambda r, net: [(r, p) for p, n in b.pins.get(r, {}).items() if n == net]  # noqa: E731
        for ref, info in sorted(b.parts.items()):
            fn = {k: v.lstrip("/") for k, v in (info.get("pinfn", {}) or {}).items() if v}
            hot, cold = (fn.get(k) or fn.get(j) for k, j in (("D", "C"), ("S", "E")))
            if ref[:1] != "Q" or ref in self.regs or not hot or not cold or b.ground(hot) or hot in sw_nets or b.rail(hot) is not None:
                continue
            sense = [] if b.ground(cold) else [r for r, o in b.on(cold, "R") if b.ground(o) and (_ohms(b, r) or 1e9) <= SERIES_R_MAX]
            if not b.ground(cold) and not sense:
                continue
            if hot in out:                          # transistors side by side share it
                out[hot]["exits"] += at(ref, hot)
                (out[hot]["sense"][cold][0] if cold in out[hot]["sense"] else out[hot]["home"]).extend(at(ref, cold))
                continue
            here = [r for r in dict.fromkeys(r for r, _ in b.nets.get(hot, [])) if r != ref and not r.startswith(("#", "Q", "C", "TP"))]
            for rail in sorted((n for n, a in self.loads.items() if a > 0), key=lambda n: -self.loads[n]):
                both = [r for r in here if at(r, rail)]
                back = [r for r in both if r[:1] == "D" and not _is_led(r, b.parts[r])]       # a flyback diode: names the rail
                direct = [r for r in both if r not in back and (r[:1] != "R" or (_ohms(b, r) or 1e9) <= SWITCHED_R_MAX)]
                lone = [r for r in here if r[:1] == "J" and r not in both]
                off = direct or [r for r in dict.fromkeys(r for r, _ in b.nets.get(rail, [])) if r[:1] == "J"
                                 and not any(b.ground(n) for n in b.pins[r].values())]
                into = direct or (lone if back else [])
                if into and off:
                    out[hot] = {"rail": rail, "by": ref, "off": off, "enters": [x for r in into for x in at(r, hot)],
                                "exits": at(ref, hot),
                                "sense": {cold: (at(ref, cold), [x for r in sense for x in at(r, cold)])} if sense else {},
                                "home": [(r, p) for r in sense for p, n in b.pins[r].items() if b.ground(n)] or at(ref, cold)}
                    break
        return out

    def switched_amps(self, net) -> float:
        """The most a switched net carries: the load on its rail, or the shares of the parts it leaves the rail by."""
        x = self.switched[net]
        shares = (self.b.it.get("load_parts") or {}).get(x["rail"])
        return sum(shares.get(r, 0.0) for r in x["off"]) if shares else self.loads.get(x["rail"], 0.0)

    def _link_kind(self, ref, info, sw_nets):
        b = self.b
        pins = b.pins.get(ref, {})
        fn = info.get("pinfn", {}) or {}
        if ref[:1] == "Q" and {"D", "S"} <= set(fn):
            d, s = fn["D"].lstrip("/"), fn["S"].lstrip("/")
            if d != s and not b.ground(d) and not b.ground(s):
                return (d, s, "fet")
            return None
        ns = b.two_pin(ref)
        if not ns:
            return self._power_switch(ref, info)
        if ns[0] == ns[1] or any(b.ground(n) for n in ns) or any(n in sw_nets for n in ns):
            return None
        if _is_fuse(info):
            return (ns[0], ns[1], "fuse")
        lib = str(info.get("lib", "")).upper()
        if "FERRITE" in lib or ref.startswith("FB"):
            return (ns[0], ns[1], "ferrite")
        if ref[:1] == "R":
            r = SIM.kicad_value(info.get("value", ""), "R")   # the Value as drawn (SI: '1M' is mega)
            if r is None:
                return None
            if r == 0:
                return (ns[0], ns[1], "jumper")
            if r <= SERIES_R_MAX and not any(self._signal_net(n) for n in ns):
                return (ns[0], ns[1], "resistor")
            va, vb = b.rail(ns[0]), b.rail(ns[1])       # a PLL's supply behind its 100 ohm: one rail of the intent feeds the other
            if va and vb and va[0] and abs(va[0] - vb[0]) <= 0.05 * abs(va[0]):
                return (ns[0], ns[1], "resistor")
            return None
        if ref[:1] == "L":
            return (ns[0], ns[1], "inductor")
        if ref[:1] == "D" and not (_is_zener(info) or _is_tvs(info) or _is_led(ref, info)):
            a, k = fn.get("A", "").lstrip("/"), fn.get("K", "").lstrip("/")
            back = any((r["vout"], r["vin"]) == (a, k) for r in self.regs.values())      # across a regulator: it conducts when the input has gone
            if a and k and not back and not (self._signal_net(a) or self._signal_net(k)) and not self._flyback(ref, a, k) and a not in self.switched:
                return (a, k, "diode")
        return None

    def _power_switch(self, ref, info):
        """A chip that hands a rail on, as a USB port's power switch does: one supply output, to a net with a load, and one
        supply input at that voltage. Without this the port's current was on no net before the switch. Not where the intent
        already gives the chip a load on the net before it: then what it hands on is in that figure."""
        b, nets = self.b, {t: {p["net"].lstrip("/") for p in (info.get("pins") or {}).values() if p.get("type") == t and p.get("net")}
                           for t in POWER_PIN_TYPES}
        outs = [n for n in nets["power_out"] if self.loads.get(n) or b.it.get("load_parts", {}).get(n)]
        if len(outs) != 1 or b.ground(outs[0]) or not b.rail(outs[0]):
            return None
        v = b.rail(outs[0])[0]
        ins = [n for n in nets["power_in"] - nets["power_out"] if not b.ground(n) and b.rail(n) and v and abs(b.rail(n)[0] - v) <= 0.1 * abs(v)]
        if len(ins) != 1 or ref in b.it.get("load_parts", {}).get(ins[0], {}):
            return None
        return (ins[0], outs[0], "switch")

    def _signal_net(self, n):
        """A net of chip signal pins and no supply pin (SCL, a GPIO): a diode to it is a clamp, not a
        series link carrying a rail."""
        b = self.b
        if b.rail(n) is not None:
            return False
        types = {b.parts.get(r, {}).get("pins", {}).get(p, {}).get("type") for r, p in b.nets.get(n, [])}
        return bool(types & set(SIGNAL_PIN_TYPES)) and not types & set(POWER_PIN_TYPES)

    # supplies and currents
    def supply(self, comp):
        """The nets where power enters this component: regulator outputs, else intent sources and nets whose feed is named
        as a connector (copper.feeds), else those with a connector pin (see unsure)."""
        outs = sorted({r["vout"] for r in self.regs.values() if self.comp_of.get(r["vout"]) == comp})
        if outs:
            return outs
        fed = {n for n, r in ((self.b.it.get("copper") or {}).get("feeds") or {}).items() if r[:1] == "J" and not self.b.ground(n)}
        src = sorted(n for n in {*self.b.it["sources"], *fed} if self.comp_of.get(n) == comp)
        if src:
            return src
        return sorted(n for n in comp if self.inlets(n))

    def inlets(self, net, loaded: bool = False) -> list[str]:
        """The connectors on a net that power may come in by: not one whose current comes back by a transistor, nor, but
        for loaded, one that the intent gives a load there."""
        out = {r for x in self.switched.values() if x["rail"] == net for r in x["off"]}
        out |= set() if loaded else set((self.b.it.get("load_parts") or {}).get(net) or ())
        return sorted({r for r, _ in self.b.nets.get(net, []) if r[:1] == "J" and r not in out})

    def unsure(self, comp) -> list[str]:
        """The nets of this component that each have a connector, where more than one does and nothing says which of them
        power enters by. [] when that is known, or when the component carries nothing."""
        it, sup = self.b.it, self.supply(comp)
        fed = ((it.get("copper") or {}).get("feeds") or {})
        if len(sup) < 2 or any(self.comp_of.get(n) == comp for n in it["sources"]) or any(n in fed for n in comp) \
                or any(self.comp_of.get(r["vout"]) == comp for r in self.regs.values()):
            return []
        try:
            return sup if self.comp_demand(comp) > 0 else []
        except ValueError:
            return sup

    def demand(self, net) -> float:
        """Current drawn at one net: its load plus the input current of every regulator on it."""
        i = self.loads.get(net, 0.0)
        for ref, r in self.regs.items():
            if r["vin"] == net:
                i += self.iin(ref)
        return i

    def comp_demand(self, nets) -> float:
        return sum(self.demand(n) for n in nets)

    def iout(self, ref) -> float:
        if ref in self._iout:
            return self._iout[ref]
        if ref in self._busy:
            r = self.regs[ref]
            raise ValueError(f"{ref} makes {r['vout']}, which comes back to its own input {r['vin']}: no current can be worked out round a ring")
        self._busy.add(ref)
        comp = self.comp_of[self.regs[ref]["vout"]]
        i = self.comp_demand(comp)
        self._busy.discard(ref)
        self._iout[ref] = i
        return i

    def iin(self, ref) -> float:
        r = self.regs[ref]
        d, _ = _data(self.b, ref)
        io = self.iout(ref)
        if r["kind"] == "linear":
            return io + d.get("iq", 0.0)
        vin, vout = self.volts(r["vin"]), self.volts(r["vout"])
        eff = d.get("eff")
        if vin is None or vout is None or not eff:
            return io  # reported elsewhere as a need; count at least the output current
        return vout[0] * io / (eff * (vin[0] if self.nominal else vin[1]))

    def link_current(self, ref) -> float:
        return self.comp_demand(self.fed_through(ref))

    def sides(self, ref) -> tuple[set, set]:
        """The nets that hang together with each end of a link (its first, its second) without crossing it."""
        a, c, _ = self.links[ref]
        adj: dict = {}
        for r2, (x, y, _) in self.links.items():
            if r2 != ref and self.comp_of[x] == self.comp_of[a]:
                adj.setdefault(x, set()).add(y)
                adj.setdefault(y, set()).add(x)

        def reach(start):
            seen, todo = {start}, [start]
            while todo:
                for m in adj.get(todo.pop(), ()):
                    if m not in seen:
                        seen.add(m)
                        todo.append(m)
            return seen
        return reach(a), reach(c)

    def fed_through(self, ref) -> set:
        """The nets on the side of a link that its current feeds."""
        a, c, _ = self.links[ref]
        comp = self.comp_of[a]
        sup = set(self.supply(comp))
        side_a, side_c = self.sides(ref)
        if sup & side_a and sup & side_c and (two := self.unsure(comp)):
            raise ValueError(which_supply(two))
        down = side_c if sup & side_a else side_a if sup & side_c else None
        if down is None:
            raise ValueError(f"no supply found on either side of {ref} ({a} / {c}): give intent sources")
        return down

    def volts(self, net):
        """(nom, min, max) of a net: its own rail, else the rail of its component's supply side, else the range the intent's nets give for
        what comes in there by a connector, as check_voltages takes it."""
        v = self.b.rail(net)
        if v is not None:
            return v
        comp = self.comp_of.get(net)
        if comp is None:
            return None
        for n in self.supply(comp) + sorted(comp):
            v = self.b.rail(n)
            if v is not None:
                return v
        for n in self.supply(comp):
            if n in self.b.it.get("nets", {}) and any(CV.CONNECTOR_REF.match(r) for r, _ in self.b.nets.get(n, [])):
                lo, hi = self.b.it["nets"][n]
                return (lo + hi) / 2, lo, hi
        return None


def driven_currents(tree) -> dict[str, float]:
    """{net: amps at most} for the nets a chip passes a rail's load on to, as a motor driver or a load switch does: each
    power output of a part fed by the rail that is no regulator, and each of its pins with a sense resistor to ground,
    may carry the rail's whole load (or the part's own share, where the intent gives loads per part)."""
    b, out = tree.b, {}
    for ref, info in b.parts.items():
        pins = [p for p in (info.get("pins") or {}).values() if p.get("net") and not b.ground(p["net"].lstrip("/"))]
        fed = {p["net"].lstrip("/") for p in pins if p["type"] == "power_in"}
        shares = b.it.get("load_parts") or {}
        amps = max((shares.get(n, {}).get(ref, tree.loads.get(n, 0.0)) for n in fed), default=0.0)
        driven = {p["net"].lstrip("/") for p in pins if p["type"] == "power_out"} - fed
        if not amps or not driven or ref in tree.regs or ref in tree.links:
            continue
        for net in driven | {p["net"].lstrip("/") for p in pins if _senses(b, p["net"].lstrip("/"))}:
            out[net] = max(out.get(net, 0.0), amps)
    return out


def _senses(b, net: str) -> bool:
    """A resistor of an ohm or less stands between net and ground."""
    for r, other in b.on(net, "R"):
        try:
            if b.ground(other) and b.value(r) <= 1.0:
                return True
        except ValueError:
            continue
    return False


# ----------------------------------------------------------------------------- the checks
class _Run:
    def __init__(self, b):
        self.b = b
        self.it = b.it
        self.pol = {**DERATING, **self.it["derating"]}
        self.ta = self.it["ambient_c_max"] if self.it["ambient_c_max"] is not None else AMBIENT_C_MAX
        self.findings: list = []
        self.needs: list = []
        self.waived = {r: d["waive"] for r, d in self.it["parts"].items() if "waive" in d}
        self.power_parts: set = set()

    def need(self, check, part, why, power_path, rated=False, gap=False):
        """rated: a part with a rating and nothing to hold against it. gap: the intent can settle that, so check_board
        is not passed without it."""
        if part in self.waived:
            return
        self.needs.append({"check": check, "part": part, "why": why, "power_path": bool(power_path), **({"rated": True} if rated else {}), **({"gap": True} if gap else {})})

    def find(self, check, part, value, limit, unit, formula, src, ok_if="le", **extra):
        if part in self.waived:
            return
        ok = value <= limit + 1e-12 if ok_if == "le" else value >= limit - 1e-12
        self.findings.append({"check": check, "part": part, "value": SIM._sig(value), "limit": SIM._sig(limit),
                              "unit": unit, "formula": formula, "src": src, "ok": bool(ok), **extra})

    def rating(self, ref, key, check, why_extra=""):
        d, src = _data(self.b, ref)
        if key in d:
            return d[key], src[key]
        self.need(check, ref, f"no {key} known for {self.b.parts[ref].get('value')}: give parts.{ref}.{key}"
                  + why_extra, ref in self.power_parts)
        return None, None

    def tj(self, ref, p, check, what):
        d, src = _data(self.b, ref)
        th, tmax = d.get("theta_ja"), d.get("tj_max")
        if th is None or tmax is None:
            self.need(check, ref, f"no {'theta_ja' if th is None else 'tj_max'} known: give parts.{ref}."
                                  f"{'theta_ja' if th is None else 'tj_max'}", ref in self.power_parts)
            return
        th *= self.pol["theta_ja_scale"]
        t = self.ta + p * th
        self.find(check, ref, t, tmax - self.pol["tj_margin_c"], "°C",
                  f"{self.ta:g} °C + {what} = {p:.3g} W · {th:g} °C/W", f"θja {src['theta_ja']}, tj_max {src['tj_max']}",
                  power_w=SIM._sig(p))


def check_stress_board(b) -> dict:
    run = _Run(b)
    tree = _Tree(b)
    run.needs += tree.needs
    pol = run.pol
    # the power path (unknown ratings there fail)
    for ref, r in tree.regs.items():
        run.power_parts |= {ref} | {x for x in (r["ind"], r["diode"]) if x}
    run.power_parts |= set(tree.links)
    tvs = {}
    for ref, info in b.parts.items():
        if ref.startswith("#") or not _is_tvs(info):
            continue
        rails = [n for n in b.pins.get(ref, {}).values() if not b.ground(n) and tree.volts(n) is not None
                 and tree.comp_of.get(n) in tree.power]
        if rails:
            tvs[ref] = rails[0]
            run.power_parts.add(ref)
    reg_nets = {r["vin"] for r in tree.regs.values()} | {r["vout"] for r in tree.regs.values()}
    for ref, info in b.parts.items():
        if ref[:1] == "C" and _is_polarised(info) and any(n in reg_nets for n in b.pins.get(ref, {}).values()):
            run.power_parts.add(ref)

    # loads: every powered component with a supply must say what it draws
    for comp in sorted(tree.power, key=lambda c: sorted(c)):
        sup = tree.supply(comp)
        if not sup:
            continue
        if any(n in tree.loads for n in comp):
            continue
        feeds_reg = any(r["vin"] in comp for r in tree.regs.values())
        chips = _chips_on(b, tree, comp)
        if feeds_reg and not chips:
            continue                             # all it carries is the regulators' input current
        names = sorted(n for n in comp if b.rail(n) is not None) or sorted(comp)
        on = f" ({', '.join(chips)} draw from it, with no circuit model for their current)" if chips else ""
        run.needs.append({"check": "loads", "part": names[0], "power_path": True, "chips": chips,
                          "why": f"rail {names[0]} has no load given{on}: give loads.{names[0]} (amps; 0 if "
                                 f"nothing draws from it). Until then its budget counts them as 0 A and is not "
                                 f"checked"})

    # regulators
    cin: dict = {}   # input net -> [(ref, Irms)]
    for ref, r in sorted(tree.regs.items()):
        if ref in run.waived:
            continue
        vin, vout = tree.volts(r["vin"]), tree.volts(r["vout"])
        if vin is None or vout is None:
            run.need("regulator", ref, f"no voltage known for {r['vin'] if vin is None else r['vout']}: give it in rails",
                     True)
            continue
        try:
            io = tree.iout(ref)
        except ValueError as e:
            run.need("regulator", ref, str(e), True)
            continue
        imax, s = (None, None) if r.get("switch") else run.rating(ref, "i_max", "reg_current")
        if imax is not None:   # a discrete switch's current is checked at the inductor peak (switch_current)
            run.find("reg_current", ref, io, imax * pol["semi_current"], "A",
                     f"Iout {io:.4g} A (loads of {r['vout']}) ≤ {imax:g} A · {pol['semi_current']:g}", s)
        vdo, s = (_data(b, ref)[0].get("vdo"), "intent") if r.get("switch") else \
            run.rating(ref, "vdo", "ldo_dropout" if r["kind"] == "linear" else "buck_headroom")
        if vdo is not None:
            run.find("ldo_dropout" if r["kind"] == "linear" else "buck_headroom", ref, vin[1] - vout[2], vdo, "V",
                     f"{r['vin']} min {vin[1]:g} V − {r['vout']} max {vout[2]:g} V ≥ dropout {vdo:g} V", s, ok_if="ge")
        if r["kind"] == "linear":
            iq = _data(b, ref)[0].get("iq", 0.0)
            p = (vin[2] - vout[1]) * io + vin[2] * iq
            run.tj(ref, p, "linear_heat", f"({vin[2]:g} − {vout[1]:g}) V · {io:.4g} A + {vin[2]:g} V · {iq:g} A")
            continue
        # buck
        d, src = _data(b, ref)
        fsw = d.get("fsw")
        if fsw is None:
            run.need("inductor_peak", ref, f"no fsw known: give parts.{ref}.fsw", True)
            continue
        if "eff" not in d:
            run.need("regulator", ref, f"no eff known: give parts.{ref}.eff", True)
        vf = _data(b, r["diode"])[0].get("vf", 0.0) if r["diode"] else 0.0
        duty = lambda v: (vout[0] + vf) / (v + vf)  # noqa: E731
        dmin, dmax = duty(vin[2]), duty(vin[1])
        try:
            L = b.value(r["ind"])
        except ValueError as e:
            run.need("inductor_peak", r["ind"], str(e), True)
            continue
        lt = b.it["tolerance"].get(r["ind"], b.it["tolerance"].get("L", L_TOL_DEFAULT))
        lmin = L * (1 - lt)
        di = (vin[2] - vout[0]) * dmin / (lmin * fsw)
        ipk = io + di / 2
        isat, s = run.rating(r["ind"], "isat", "inductor_peak")
        if isat is not None:
            run.find("inductor_peak", r["ind"], ipk, isat * pol["inductor_current"], "A",
                     f"Iout {io:.4g} A + ΔI/2, ΔI = ({vin[2]:g} − {vout[0]:g}) V · D {dmin:.3f} / "
                     f"({L:g} H · {1 - lt:g} · {fsw:g} Hz) = {di:.4g} A", s)
        irms_l = math.sqrt(io ** 2 + di ** 2 / 12)
        irms, s = run.rating(r["ind"], "irms", "inductor_rms")
        if irms is not None:
            run.find("inductor_rms", r["ind"], irms_l, irms * pol["inductor_current"], "A",
                     f"√(Iout² + ΔI²/12) = √({io:.4g}² + {di:.4g}²/12)", s)
        if r["diode"]:
            ifa, s = run.rating(r["diode"], "if_avg", "diode_current")
            if ifa is not None:
                run.find("diode_current", r["diode"], io * (1 - dmin), ifa * pol["semi_current"], "A",
                         f"Iout {io:.4g} A · (1 − D {dmin:.3f})", s)
            vr, s = run.rating(r["diode"], "vrrm", "diode_voltage")
            if vr is not None:
                run.find("diode_voltage", r["diode"], vin[2], vr * pol["semi_voltage"], "V",
                         f"{r['vin']} max {vin[2]:g} V", s)
        if r.get("switch"):
            run._switch(ref, r, vin, io, ipk, dmax, vf)
        dw = min(max(0.5, dmin), dmax)
        cin.setdefault(r["vin"], []).append((ref, io * math.sqrt(dw * (1 - dw))))
        run._ripple("cout_ripple", ref, r["vout"], di / math.sqrt(12),
                    f"ΔI {di:.4g} A / √12 into the caps on {r['vout']}")
    for net, rs in sorted(cin.items()):
        tot = math.sqrt(sum(x * x for _, x in rs))
        run._ripple("cin_ripple", rs[0][0], net, tot,
                    "√Σ(Iout·√(D(1−D)))² of " + ", ".join(f"{r} {x:.3g} A" for r, x in rs))

    # series links
    for ref, (a, c, kind) in sorted(tree.links.items()):
        if ref in run.waived:
            continue
        try:
            i = tree.link_current(ref)
        except ValueError as e:
            run.need("link_current", ref, str(e), True)
            continue
        v = tree.volts(a) or tree.volts(c)
        if kind == "fuse":
            ih, s = run.rating(ref, "ihold", "link_current")
            if ih is not None:
                run.find("link_current", ref, i, ih * pol["fuse_hold"], "A",
                         f"{i:.4g} A through {a} → {c} ≤ hold {ih:g} A · {pol['fuse_hold']:g}", s)
        elif kind == "switch":      # its rated load current is what it is made to pass, not a maximum to stay well below
            im, s = run.rating(ref, "i_max", "link_current")
            if im is not None:
                run.find("link_current", ref, i, im, "A", f"{i:.4g} A through {a} → {c}, its rated load current", s)
        elif kind in ("ferrite", "jumper", "inductor"):
            key = "irms" if kind == "inductor" else "i_max"
            im, s = run.rating(ref, key, "link_current")
            if im is not None:
                run.find("link_current", ref, i, im * pol["semi_current" if kind != "inductor" else "inductor_current"],
                         "A", f"{i:.4g} A through {a} → {c}", s)
        elif kind == "resistor":
            R, (rating, src) = b.value(ref), _r_rating(b, ref)
            if rating is None:
                run.need("link_heat", ref, f"no power rating for footprint {b.parts[ref].get('footprint')}: "
                                           f"give parts.{ref}.p_max", True)
            else:
                run.find("link_heat", ref, i * i * R, rating * pol["resistor_power"], "W",
                         f"I² · R = {i:.4g}² A² · {R:g} Ω", src)
            up, down = (a, c) if c in tree.fed_through(ref) else (c, a)
            if i and not set(tree.supply(tree.comp_of[a])) & tree.fed_through(ref) and (vu := b.rail(up)) and (vd := b.rail(down)):
                run.find("link_drop", ref, vu[1] - i * R * (1 + b.tol(ref)), vd[1], "V",
                         f"{up} min {vu[1]:g} V − {i:.4g} A · {R:g} Ω + {b.tol(ref):.0%} ≥ {down} min", "intent", "ge")
        elif kind == "fet":
            im, s = run.rating(ref, "i_max", "link_current")
            if im is not None:
                run.find("link_current", ref, i, im * pol["semi_current"], "A", f"{i:.4g} A through {a} → {c}", s)
            if v is not None:
                fn = b.parts[ref].get("pinfn", {})
                g, src_n = fn.get("G", "").lstrip("/"), fn.get("S", "").lstrip("/")
                vgs, how = v[2], f"rail max {v[2]:g} V across gate and source"
                for z, info in b.parts.items():
                    if _is_zener(info) and set(b.pins.get(z, {}).values()) == {g, src_n}:
                        vz = _data(b, z)[0].get("vz")
                        if vz is not None and vz < vgs:
                            vgs, how = vz, f"clamped by {z} at Vz max {vz:.3g} V"
                gm, s = run.rating(ref, "vgs_max", "fet_vgs")
                if gm is not None:
                    run.find("fet_vgs", ref, vgs, gm * pol["semi_voltage"], "V", how, s)
                dm, s = run.rating(ref, "vds_max", "fet_vds")
                if dm is not None:
                    run.find("fet_vds", ref, v[2], dm * pol["semi_voltage"], "V",
                             f"rail max {v[2]:g} V (the full input when reversed)", s)
            rds, _ = run.rating(ref, "rds_on", "link_heat")
            if rds is not None:
                run.tj(ref, i * i * rds, "link_heat", f"I² · Rds_on = {i:.4g}² A² · {rds:g} Ω")
        elif kind == "diode":
            ifa, s = run.rating(ref, "if_avg", "link_current")
            if ifa is not None:
                run.find("link_current", ref, i, ifa * pol["semi_current"], "A", f"{i:.4g} A through {a} → {c}", s)
            if v is not None:
                vr, s = run.rating(ref, "vrrm", "diode_voltage")
                if vr is not None:
                    run.find("diode_voltage", ref, v[2], vr * pol["semi_voltage"], "V", f"rail max {v[2]:g} V", s)
            vf, _ = run.rating(ref, "vf", "link_heat")
            if vf is not None:
                run.tj(ref, i * vf, "link_heat", f"I · Vf = {i:.4g} A · {vf:g} V")

    run._diode_ways(tree)

    # TVS on rails
    for ref, net in sorted(tvs.items()):
        v = tree.volts(net)
        vr, s = run.rating(ref, "vrwm", "tvs_standoff")
        if vr is not None:
            run.find("tvs_standoff", ref, v[2], vr, "V", f"{net} max {v[2]:g} V ≤ standoff {vr:g} V", s)

    run._passives(tree)

    # every power-path part shows up somewhere (the DC current checks below do not count: one nominal run)
    seen = {f["part"] for f in run.findings} | {n["part"] for n in run.needs} | set(run.waived)
    for ref in sorted(run.power_parts - seen):
        run.need("coverage", ref, "power-path part with no check that applies: give its ratings in parts or waive it",
                 True)
    budgets = _budgets(run, tree)
    dc = run._dc_parts(tree)

    dark = [f"{n['part']}: {n['why']}" for n in run.needs if n.get("rated")]
    return {**VD.verdict(any(not f["ok"] for f in run.findings) or any(n["power_path"] for n in run.needs),
                         "; ".join(dark) or (None if run.findings or run.waived else "no part with a rating to compare found"),
                         partly=bool(run.findings)),
            "findings": run.findings, "needs": run.needs, "waived": run.waived, "not_drawn": b.not_drawn,
            "power": _power(_Tree(b, nominal=True)), "budgets": budgets, "dc_currents": dc, "derating": pol,
            "ambient_c_max": run.ta, "not_checked": NOT_CHECKED + VD.unchecked(budgets) + dc["not_checked"]}


def _needs_catch(info) -> bool | None:
    """Whether this buck needs a catch diode: by its Value, else by what its symbol's description says; None: not known."""
    for p, need in _CATCH:
        if p.match(str(info.get("value", "")).strip()):
            return need
    m = re.search(r"(no[nt][-\s]*|a)?synchronous", str(info.get("description", "")), re.I)
    return bool(m[1]) if m else None


def _diode_ways(self, tree):
    """diode_polarity: no diode may conduct from a supply straight to ground, by itself or through the transistor it is
    meant to protect. LEDs are check_design's; one with more pins than two is judged only as a catch diode."""
    b, seen = self.b, set()

    def way(ref, volts, what):
        seen.add(ref)
        self.find("diode_polarity", ref, volts, 0.0, "V", what, "netlist")
    for ref, r in sorted(tree.regs.items()):
        if "catch" not in r or ref in self.waived:
            continue
        v = tree.volts(r["vin"]) or (0.0, 0.0, 0.0)
        for d in r["catch"]["right"]:
            way(d, -v[2], f"catch diode, cathode on {r['sw']}: blocks {r['vin']} while {ref} drives the node")
        for d in r["catch"]["reversed"]:
            way(d, v[2] or 1.0, f"{d} is the wrong way round: its anode is on {r['sw']}, so {ref} drives {r['vin']} through it into "
                         f"ground. The cathode goes to {r['sw']}")
        two = [d for d in r["catch"]["right"] if b.two_pin(d)]
        if len(two) > 1 or r["catch"]["right"] and not two:
            self.need("diode_current", r["catch"]["right"][0], f"{ref}'s catch diode is {', '.join(r['catch']['right'])}: how they share "
                      f"the current isn't known, so it is not checked", False)
        elif not r["catch"]["right"] and not r["catch"]["reversed"] and not tree._pulled_low(r["sw"]) \
                and r["vout"] != r["vin"] and not b.ground(r["vout"]):      # not a boost or an inverting converter
            need = _needs_catch(b.parts[ref])
            if need is not False:
                self.need("diode_polarity", ref, f"no diode from ground to {r['sw']}" + (
                    f": {b.parts[ref].get('value')} needs a catch diode there, anode on ground" if need else
                    f": right only if {b.parts[ref].get('value') or ref} has its own low-side switch, which isn't known here"), bool(need))
    for ref, (a, k, q, blocks) in sorted(tree.flybacks.items()):
        rail = k if blocks else a
        v = tree.volts(rail)
        if v is None or v[2] <= 0 or ref in self.waived:
            continue
        if not blocks:
            way(ref, v[2], f"{ref} is the wrong way round: its anode is on {a}, so it shorts {a} to ground each time {q} conducts. "
                           f"The cathode goes to {a}")
            continue
        way(ref, -v[2], f"flyback diode, cathode on {k}: blocks while {q} conducts; the current it takes over when {q} lets go is not checked")
        if (vr := _data(b, ref)[0].get("vrrm")) is None:
            self.need("diode_voltage", ref, f"no vrrm known for {b.parts[ref].get('value')}: give parts.{ref}.vrrm", False)
        else:
            self.find("diode_voltage", ref, v[2], vr * self.pol["semi_voltage"], "V", f"{k} max {v[2]:g} V", _data(b, ref)[1]["vrrm"])
    for ref, info in sorted(b.parts.items()):
        fn = info.get("pinfn", {}) or {}
        a, k = fn.get("A", "").lstrip("/"), fn.get("K", "").lstrip("/")
        if ref[:1] != "D" or ref in seen or not a or not k or not b.two_pin(ref) or _is_led(ref, info) or not b.ground(k):
            continue
        v = tree.volts(a) if tree.comp_of.get(a) in tree.power else None
        if v and v[2] > 0:
            way(ref, v[2], f"{ref} is the wrong way round: its anode is on {a} and its cathode on {k}, a short. Swap them")


_Run._diode_ways = _diode_ways


def _switch(self, ref, r, vin, io, ipk, dmax, vf):
    """The FET of a discrete buck: peak current, Vds (input plus the catch diode's drop when it
    conducts), Vgs from the drive the intent states (parts.<ref>.vgs_drive) or a gate zener, else the
    full rail (what a driver that pulls the gate to ground applies), and conduction heat
    Iout²·D·Rds_on at the lowest input (switching loss is not counted: see not_checked)."""
    b, pol = self.b, self.pol
    im, s = self.rating(ref, "i_max", "switch_current")
    if im is not None:
        self.find("switch_current", ref, ipk, im * pol["semi_current"], "A",
                  f"inductor peak {ipk:.4g} A ≤ {im:g} A · {pol['semi_current']:g}", s)
    dm, s = self.rating(ref, "vds_max", "fet_vds")
    if dm is not None:
        self.find("fet_vds", ref, vin[2] + vf, dm * pol["semi_voltage"], "V",
                  f"{r['vin']} max {vin[2]:g} V + catch diode Vf {vf:g} V (ringing not counted)", s)
    d, src = _data(b, ref)
    fn = b.parts[ref].get("pinfn", {}) or {}
    g, sn = fn.get("G", "").lstrip("/"), fn.get("S", "").lstrip("/")
    if "vgs_drive" in d:
        vgs, how = d["vgs_drive"], f"gate drive {d['vgs_drive']:g} V (parts.{ref}.vgs_drive)"
    else:
        vgs, how = vin[2], f"{r['vin']} max {vin[2]:g} V: the drive is not known, give parts.{ref}.vgs_drive"
        for z, info in b.parts.items():
            if _is_zener(info) and set(b.pins.get(z, {}).values()) == {g, sn}:
                vz = _data(b, z)[0].get("vz")
                if vz is not None and vz < vgs:
                    vgs, how = vz, f"clamped by {z} at Vz max {vz:.3g} V"
    gm, s = self.rating(ref, "vgs_max", "fet_vgs")
    if gm is not None:
        self.find("fet_vgs", ref, vgs, gm * pol["semi_voltage"], "V", how, s)
    rds, _ = self.rating(ref, "rds_on", "switch_heat")
    if rds is not None:
        self.tj(ref, io * io * dmax * rds, "switch_heat",
                f"Iout² · D · Rds_on = {io:.4g}² A² · {dmax:.3f} · {rds:g} Ω (conduction only)")


_Run._switch = _switch


def _ripple(self, check, ref, net, irms, formula):
    caps = [c for c, o in self.b.on(net, "C")]
    rated, unrated = [], []
    for c in caps:
        d, src = _data(self.b, c)
        (rated if "ripple_a" in d else unrated).append(c)
    pol_caps = [c for c in unrated if _is_polarised(self.b.parts[c])]
    if not rated:
        self.need(check, ref, f"no ripple current rating for the caps on {net} ({', '.join(caps) or 'none'}): "
                              f"give parts.<cap>.ripple_a", True)
        return
    tot = sum(_data(self.b, c)[0]["ripple_a"] for c in rated)
    self.find(check, ref, irms, tot * self.pol["cap_ripple"], "A",
              formula + f" ≤ ({' + '.join(rated)}) {tot:g} A · {self.pol['cap_ripple']:g}"
              + (f"; unrated polarised caps not counted: {pol_caps}" if pol_caps else ""), "intent/table")


_Run._ripple = _ripple


def _passives(self, tree):
    """cap_voltage, cap_polarity, resistor_power over DC runs at the rail corners."""
    b = self.b
    rows, err, corners, ranged = _corner_volts(b, tree)
    if rows is None:
        self.need("cap_voltage", "(simulation)", f"ngspice DC could not run, caps and resistors unchecked: {err}", True)
        return

    def v_at(row, net):
        if b.ground(net):
            return 0.0
        return row.get(net)
    for ref, info in sorted(b.parts.items()):
        if ref.startswith("#") or ref in self.waived:
            continue
        pins = b.pins.get(ref, {})
        if len(pins) != 2 or ref[:1] not in "CR":
            continue
        if ref[:1] == "R" and ref in tree.links:
            continue        # a shunt between two rails: link_heat judges it by its current, its ends move together
        (p1, n1), (p2, n2) = sorted(pins.items())
        vals = [(v_at(r, n1), v_at(r, n2)) for r in rows]
        vals = [(x, y) for x, y in vals if x is not None and y is not None]
        rated = (b.it["parts"].get(ref, {}).get("v_max") or CV.cap_rating(info)) if ref[:1] == "C" else _r_rating(b, ref)[0]
        rated = rated is not None
        if len(vals) < len(rows):
            def known(n):
                """The net over the corners, or the range the intent gives one that can't be solved."""
                v = [x for r in rows if (x := v_at(r, n)) is not None]
                return (min(v), max(v)) if v else b.it["nets"].get(n)
            a, z = known(n1), known(n2)
            if a and z:
                vals = [(a[1], z[0]), (a[0], z[1])]
            elif ask := CV.to_give([n1, n2], b.parts, known):
                self.need("cap_voltage" if ref[:1] == "C" else "resistor_power", ref, f"{ask}, or waive it with parts.{ref}.waive "
                          f"and the reason", ref in self.power_parts, rated=rated, gap=rated)
                continue
            else:
                vals = []
        if not vals:
            # a net no DC run can solve (no model on it, or it switches): name the part and the net rather
            # than skip it without a word, since a pull-up on a switching node can run hot
            dark = sorted({n for r in rows for n in (n1, n2) if v_at(r, n) is None})
            self.need("cap_voltage" if ref[:1] == "C" else "resistor_power", ref,
                      f"no DC voltage for {', '.join(dark)}: the DC runs could not solve it (no simulation model "
                      f"drives it, or it switches), so it is not checked: check it in a transient run, or waive it "
                      f"with parts.{ref}.waive and the reason", ref in self.power_parts, rated=rated)
            continue
        apart = CV.move_apart([n1, n2], [{n: (r[n], r[n]) for n in (n1, n2) if n in r} for r in rows], corners, ranged)
        dark = f"{apart}: not checked, or waive it with parts.{ref}.waive and the reason"
        if ref[:1] == "C":
            dv = max(abs(x - y) for x, y in vals)
            rating = CV.cap_rating(info)
            od = b.it["parts"].get(ref, {})
            if "v_max" in od:
                rating = od["v_max"]
            kind = _dielectric(info)
            if rating is None:
                self.need("cap_voltage", ref, f"no voltage rating ('100n 16V' or a Voltage field, or parts.{ref}.v_max); "
                                              f"sees up to {dv:.3g} V", ref in self.power_parts)
            else:
                f = self.pol[f"cap_voltage_{kind}"]
                if apart and dv > rating * f:
                    self.need("cap_voltage", ref, dark, ref in self.power_parts, rated=True, gap=True)
                    continue
                self.find("cap_voltage", ref, dv, rating * f, "V",
                          f"max |V({n1}) − V({n2})| over rail corners ≤ {rating:g} V · {f:g} ({kind})",
                          "intent" if "v_max" in od else "value")
            if _is_polarised(info) and "1" in pins and "2" in pins:
                plus, minus = pins["1"], pins["2"]
                worst = min(x - y for x, y in vals)          # pin 1 is the plus
                if apart and worst < -self.pol["cap_reverse_v"]:
                    self.need("cap_polarity", ref, dark, ref in self.power_parts, rated=rated, gap=True)
                    continue
                self.find("cap_polarity", ref, worst, -self.pol["cap_reverse_v"], "V",
                          f"min V(+ {plus}) − V(− {minus}) over rail corners", "netlist", ok_if="ge")
        else:
            try:
                R = b.value(ref)
            except ValueError:
                if SIM.kicad_value(info.get("value", ""), "R") == 0:
                    continue        # a link: nothing across it, nothing to dissipate
                self.need("resistor_power", ref, f"value {info.get('value')!r} is not a resistance: unchecked", False, rated=rated)
                continue
            p = max((x - y) ** 2 / R for x, y in vals)
            if p == 0:
                continue
            rating, src = _r_rating(b, ref)
            if rating is None:
                self.need("resistor_power", ref, f"no power rating for footprint {info.get('footprint')}: give "
                                                 f"parts.{ref}.p_max; dissipates up to {p:.3g} W", False)
                continue
            if apart and p > rating * self.pol["resistor_power"]:   # no gap: a filter's own resistor holds the two together
                self.need("resistor_power", ref, dark, ref in self.power_parts, rated=True)
                continue
            self.find("resistor_power", ref, p, rating * self.pol["resistor_power"], "W",
                      f"max V²/R over rail corners, {R:g} Ω", src)


_Run._passives = _passives


DC_CHECKS = ("kcl", "diode_forward", "part_power", "connector_pin")


class _DcSolveError(RuntimeError):
    """A fault in working out the currents, not in running ngspice: raised, never reported as 'could not run'."""


def _dc_parts(self, tree):
    """Currents of every simulated part at the nominal rails (dc_currents: Ohm's law, the branch currents
    ngspice reports, then Kirchhoff), each against its rating:
      kcl              the solved result adds up at every node where every current is known without
                       Kirchhoff.  Where it does not, the numbers are of another circuit: the other checks
                       and the currents are then 'not checked', never judged on them
      diode_forward    a diode's or LED's forward current ≤ if_max (LED) or if_avg, times semi_current
      part_power       |V| · |I| of a two-pin simulated part that is not a resistor or capacitor element ≤
                       p_max times semi_current (resistors: resistor_power, at the rail corners; a capacitor
                       carries no DC current)
      connector_pin    a budget, not a measured current: a connector that is where a rail's power enters
                       (tree.supply) carries the rail's whole demand from the power budget, shared evenly by
                       its pins on that net, ≤ i_pin times semi_current.  A connector that only taps a rail
                       is not judged (what it carries is not known), nor are ground and return pins
    A part whose current no rule gives (two LEDs straight in parallel: Kirchhoff gives their sum only) or
    whose rating is unknown is 'not checked' with the reason, never passed.  Returns {currents {ref: A},
    kcl_nodes (how many nodes tested the result), checks {name: verdict}, overall, not_checked}.  The
    findings these add are DC_CHECKS, and do not count as a power-path part being covered."""
    b = self.b
    got = {}

    def then(ctx, work):
        try:
            volts, branch = DCI.from_vectors(ctx["vecs"])
            els = DCI.elements(ctx["netlist"])
            got.update(DCI.solve(els, volts, branch), _volts=volts, _sp=ctx.get("sp"),
                       _dark={n.lstrip("/"): why for n, why in ctx.get("unknown", {}).items()},
                       _letter={e[0]: e[1] for e in els})
        except Exception as e:  # noqa: BLE001 - re-raised past the 'could not run' handler below
            raise _DcSolveError(f"{type(e).__name__}: {e}") from e

    def all_not_checked(why):
        checks = {k: VD.verdict(False, why) for k in DC_CHECKS}
        return {"currents": {}, "kcl_nodes": 0, "checks": checks, "overall": VD.overall(checks),
                "not_checked": VD.unchecked(checks)}
    try:
        CV._check_voltages(b.path, rails={n: v[0] for n, v in self.it["rails"].items()}, then=then, closed=True)
    except _DcSolveError:
        raise
    except Exception as e:  # noqa: BLE001 - ngspice or the netlist: reported as not checked
        return all_not_checked(f"ngspice DC could not run: {type(e).__name__}: {e}")
    if not got:
        return all_not_checked("check_voltages solved nothing")
    ref_of = {}
    for name in list(got["currents"]) + list(got["unknown"]):
        ref = name if name in b.parts else name[1:] if name[1:] in b.parts else None
        if ref:
            ref_of[name] = ref
    letter = {ref_of[n]: got["_letter"].get(n, "") for n in ref_of}
    cur = {ref_of[n]: i for n, i in got["currents"].items() if n in ref_of}
    unknown = {ref_of[n] for n in got["unknown"] if n in ref_of}
    # on a net whose voltage is not known (driven by a chip without a model) the solved 0 A is of a circuit with that left out
    for ref in {r for r in cur if any(n in got["_dark"] for n in b.pins.get(r, {}).values())}:
        unknown.add(ref)
        del cur[ref]
    checks = {}
    bad = got["kcl_failed"]
    for f in bad:
        self.find("kcl", f["node"], abs(f["residual_a"]), f["limit_a"], "A",
                  f"currents into {f['node']} add up to {f['residual_a']:.3g} A, not 0: the solved voltages are "
                  f"not of the circuit read", "Kirchhoff's current law")
    n_test = len(got["kcl"])
    checks["kcl"] = VD.verdict(bool(bad), None if n_test else "no node had every current known without Kirchhoff")
    if bad:
        why = "the solved currents do not add up (kcl failed): nothing is judged on them"
        for k in DC_CHECKS[1:]:
            checks[k] = VD.verdict(False, why)
        return {"currents": {}, "kcl_nodes": n_test, "checks": checks, "overall": VD.overall(checks),
                "not_checked": VD.unchecked(checks)}

    def sig(i):
        if isinstance(i, dict):
            return {n: SIM._sig(x) for n, x in i.items()}
        return [SIM._sig(x) for x in i] if isinstance(i, list) else SIM._sig(i)
    out = {"currents": {r: sig(i) for r, i in sorted(cur.items())}, "kcl_nodes": n_test}

    def judge(name, items, looked_for):
        """passed, failed, partly checked (some parts judged, some not), not checked, or doesn't apply."""
        if not items:
            checks[name] = VD.not_there(looked_for)
            return
        failed, skipped = False, []
        for ref, why_skip, value, limit, unit, formula, src in items:
            if why_skip:
                skipped.append(f"{ref}: {why_skip}")
                continue
            self.find(name, ref, value, limit, unit, formula, src)
            failed |= value > limit + 1e-12
        checks[name] = VD.verdict(failed, "; ".join(skipped) or None, partly=len(skipped) < len(items))

    def skip(ref, why):
        return (ref, why, 0, 0, "", "", "")

    sc = self.pol["semi_current"]
    items = []
    for ref, info in sorted(b.parts.items()):
        led = _is_led(ref, info)
        is_diode = led or letter.get(ref) == "D" or ref[:1] == "D"
        if not is_diode or ref in self.waived or _is_tvs(info) or _is_zener(info):
            continue
        d, src = _data(b, ref)
        key = "if_max" if led else "if_avg"
        i = cur.get(ref)
        if len(b.pins.get(ref, {})) > 2 or (i is not None and not isinstance(i, (int, float))):
            items.append(skip(ref, "more than two terminals (a dual diode or bridge): no one forward current"))
        elif ref in unknown or ref not in cur:
            items.append(skip(ref, "its current is not known (not simulated, or in parallel with another part "
                                   "Kirchhoff can not separate, or driven by a part with no SPICE model)"))
        elif key not in d:
            items.append(skip(ref, f"no {key} known: give parts.{ref}.{key}"))
        else:
            items.append((ref, None, max(i, 0.0), d[key] * sc, "A",
                          f"forward {i:.4g} A ≤ {key} {d[key]:g} A × {sc:g}", src[key]))
    judge("diode_forward", items, "no diode or LED")

    items = []
    for ref, info in sorted(b.parts.items()):
        pins = b.pins.get(ref, {})
        if letter.get(ref) in ("R", "C", "") or ref in self.waived or len(pins) != 2 or ref not in letter:
            continue                             # R: resistor_power; C: no DC current, nothing to dissipate
        i = cur.get(ref)
        d, src = _data(b, ref)
        if not isinstance(i, (int, float)):
            items.append(skip(ref, "its current is not known"))
            continue
        if "p_max" not in d:
            items.append(skip(ref, f"no p_max known: give parts.{ref}.p_max"))
            continue
        (_, n1), (_, n2) = sorted(pins.items())
        v1 = 0.0 if b.ground(n1) else got_volt(b, n1, got)
        v2 = 0.0 if b.ground(n2) else got_volt(b, n2, got)
        if v1 is None or v2 is None:
            items.append(skip(ref, "a pin's voltage is not known"))
            continue
        p = abs(v1 - v2) * abs(i)
        items.append((ref, None, p, d["p_max"] * sc, "W", f"|{v1 - v2:.4g} V| · |{i:.4g} A|", src["p_max"]))
    judge("part_power", items, "no two-pin simulated part other than a resistor")

    items = []
    rails = _power(_Tree(b, nominal=True)).get("rails", {})
    for ref, info in sorted(b.parts.items()):
        if not CV.CONNECTOR_REF.match(ref) or ref in self.waived:
            continue
        pins = b.pins.get(ref, {})
        d, src = _data(b, ref)
        for net in sorted({n for n in pins.values() if not b.ground(n)}):
            comp = tree.comp_of.get(net)
            if comp not in tree.power or net not in tree.supply(comp):
                continue                         # a signal pin, or a tap on a rail fed elsewhere
            rail = next((r for r in rails if tree.comp_of.get(r) == comp), None)
            if rail is None or rails[rail].get("i_a") is None:
                items.append(skip(ref, f"no current budget for the rail on {net}"))
                continue
            n_pins = sum(1 for n in pins.values() if n == net)
            i = abs(rails[rail]["i_a"]) / n_pins
            if "i_pin" not in d:
                items.append(skip(ref, f"no i_pin known: give parts.{ref}.i_pin (amps per contact)"))
                break
            items.append((ref, None, i, d["i_pin"] * sc, "A",
                          f"budget: {rail} demand {rails[rail]['i_a']:.4g} A enters here, over {n_pins} pin(s) on "
                          f"{net}", src["i_pin"]))
    judge("connector_pin", items, "no connector where a rail's power enters")
    out["checks"] = checks
    out["overall"] = VD.overall(checks)
    out["not_checked"] = VD.unchecked(checks)
    return out


def got_volt(b, net, got) -> float | None:
    """A net's solved DC voltage from a dc_currents run (by the node name check_voltages gave it), else None."""
    sp = got.get("_sp") or SIM._spice_node
    return got.get("_volts", {}).get(sp(net).lower())


_Run._dc_parts = _dc_parts


def _r_rating(b, ref) -> tuple:
    """(watts, source) a resistor is rated for: parts.<ref>.p_max, else its package; (None, None)."""
    od = b.it["parts"].get(ref, {})
    if "p_max" in od:
        return od["p_max"], "intent"
    m = re.search(r"(?:^|[_:])R_(\d{4})_", str(b.parts[ref].get("footprint", "")))
    return (CV._R_PKG_W[m.group(1)], f"package {m.group(1)}") if m and m.group(1) in CV._R_PKG_W else (None, None)


def _corners(rails: list) -> list[dict]:
    """Rail settings to simulate: every min/max combination for a few rails, else the two extremes and
    each rail alone at its other end (a part between two rails sees its worst there)."""
    if not rails:
        return [{}]
    if len(rails) <= CORNER_RAILS_MAX:
        return [dict(zip([n for n, _, _ in rails], c)) for c in itertools.product(*[(lo, hi) for _, lo, hi in rails])]
    lo_all = {n: lo for n, lo, _ in rails}
    hi_all = {n: hi for n, _, hi in rails}
    out = [lo_all, hi_all]
    for n, lo, hi in rails:
        out.append({**lo_all, n: hi})
        out.append({**hi_all, n: lo})
    return out


def _corner_volts(b, tree):
    """([{net: V}], error, corners, nets given a range), a row per rail corner: ngspice DC for what it can solve, a linked rail's value for nets no
    model drives (the far side of a fuse, a bead, a buck's inductor)."""
    from .design_check import _copy, _split
    it = b.it
    rows_out: list = []
    moved: dict = {}

    def then(ctx, work):
        moved.update(ctx["moved"])
        # a range given for a net on a connector is what can be plugged in: solved at its ends, as a rail is
        plugged = {**ctx["inputs"], **ctx["plugged"]}
        corners = _corners([(n, lo, hi) for n, (nom, lo, hi) in sorted(it["rails"].items()) if hi > lo] + [(n, *r) for n, r in sorted(plugged.items())])
        sp, unknown = ctx["sp"], {k.lstrip("/") for k in ctx["unknown"]}
        once, elems = _split(ctx["netlist"][:-1] + ctx["plug_lines"] + [".end"])
        rail_elem = {e[0].split()[1]: e[0].split()[0] for e in elems if e[0].split()[0].upper().startswith("VRAIL")}
        full = {n.lstrip("/"): n for n in ctx["knets"]}
        copies = []
        for c in corners:
            over = {}
            for n, v in c.items():
                node = sp(full[n]) if n in full else None
                if node in rail_elem:
                    over[rail_elem[node]] = v
            copies.append(over)
        lines = list(once)
        for i, over in enumerate(copies):
            for e in elems:
                name = e[0].split()[0]
                v = over.get(name)
                lines += _copy(e, i, None if v is None else f"{v:.12g}")
        vecs = SIM._run_worker(lines + [".end"], "op", work, ctx["timeout"])["vectors"]
        low = {SIM._pretty(k).lower(): v["re"][0] for k, v in vecs.items() if v.get("re") and "#branch" not in k}
        for i, c in enumerate(corners):
            row = {}
            for short, f in full.items():
                if short in unknown or short in ctx["moved"]:
                    continue
                node = sp(f)
                if node == "0":
                    row[short] = 0.0
                    continue
                key = f"{node.lstrip('/')}__{i}".lower()
                if key in low:
                    row[short] = low[key]
                elif f in ctx["rail_v"]:
                    row[short] = c.get(short, ctx["rail_v"][f])
            rows_out.append((c, row))

    try:
        CV._check_voltages(b.path, expect={n: list(r) for n, r in it["nets"].items()}, rails={n: v[0] for n, v in it["rails"].items()},
                           then=then, closed=True, sensed=it["adc"])
    except Exception as e:  # noqa: BLE001 - reported, the formula checks still stand
        return None, f"{type(e).__name__}: {e}", [], set()
    rows = []
    # behind an inductor the rail's own value is not it, unless a regulator holds it there (a buck's output)
    held = {n for n in tree.comp_of if b.rail(n) is not None} | {r["vout"] for r in tree.regs.values()}
    for _ in tree.links:
        held |= {n for a, z, kind in tree.links.values() if kind in ("fuse", "ferrite", "jumper", "resistor") and held & {a, z} for n in (a, z)}
    for c, row in rows_out:
        for n, comp in tree.comp_of.items():
            if n in row or comp not in tree.power or (n in moved and n not in held):
                continue
            v = tree.volts(n)
            if v is None:
                continue
            src = next((m for m in tree.supply(comp) + sorted(comp) if b.rail(m) is not None), None)
            row[n] = c.get(src, v[0]) if src else v[0]
        rows.append(row)
    return rows, None, [c for c, _ in rows_out], {n for n, (lo, hi) in it["nets"].items() if hi > lo and b.rail(n) is None}


def _power(tree) -> dict:
    """Nominal power budget: what each rail carries, what the sources give, what the regulators lose.
    p_in_w − p_out_w − losses_w is 0 when the tree is walked right (series links are taken as lossless here)."""
    rails, p_in, losses = {}, 0.0, 0.0
    try:
        for comp in sorted(tree.power, key=lambda c: sorted(c)):
            v = next((tree.volts(n) for n in tree.supply(comp) + sorted(comp) if tree.volts(n) is not None), None)
            i = tree.comp_demand(comp)
            name = next((n for n in sorted(comp) if tree.b.rail(n) is not None), sorted(comp)[0])
            rails[name] = {"v": v[0] if v else None, "i_a": SIM._sig(i)}
            if v and not any(tree.comp_of.get(r["vout"]) == comp for r in tree.regs.values()):
                p_in += v[0] * i
        for ref, r in tree.regs.items():
            vi, vo = tree.volts(r["vin"]), tree.volts(r["vout"])
            if vi and vo:
                io = tree.iout(ref)
                if r["kind"] == "linear":
                    losses += (vi[0] - vo[0]) * io + vi[0] * _data(tree.b, ref)[0].get("iq", 0.0)
                else:
                    eff = _data(tree.b, ref)[0].get("eff")
                    if eff:
                        losses += vo[0] * io * (1 / eff - 1)
        p_out = sum(a * (tree.volts(n)[0] if tree.volts(n) else 0.0) for n, a in tree.loads.items())
    except ValueError as e:
        return {"error": str(e)}
    return {"rails": rails, "p_in_w": SIM._sig(p_in), "p_out_w": SIM._sig(p_out), "losses_w": SIM._sig(losses)}


@mcp.tool()
def check_stress(schematic_path: str, intent: dict | str | None = None) -> dict:
    """Component stress against ratings with derating (a Smoke-style check). Walks the power tree
    (regulators by VIN/OUT pins, buck inductor and catch diode, series fuses / beads / FETs / diodes)
    with the intent's loads {net: amps}, then checks regulator current, LDO dropout and junction
    temperature, buck headroom, inductor peak / RMS, catch-diode current and voltage, input and
    output cap ripple current, link currents, series FET Vgs / Vds and heat, diodes the wrong way round
    (catch, flyback, rail to ground), TVS standoff vs rail max, and cap voltage / polarity and resistor power by ngspice at the rail corners. Ratings: intent
    parts {ref: {isat, irms, i_max, ...}} or a datasheet table by Value. Unknown ratings on power-path
    parts fail (waive with parts.{ref}.waive). Returns {passed, findings [{check, part, value, limit,
    unit, formula, src, ok}], needs [{check, part, why, power_path}], waived, power, not_checked}."""
    from .design_check import _Board, load_intent
    it = load_intent(intent, schematic_path)
    return check_stress_board(_Board(schematic_path, it))
