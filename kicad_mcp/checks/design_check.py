"""Design maths and worst case: is each value right for what the designer meant?

ERC, DRC and check_voltages say whether a board is wired and powered sanely. They can not say that
a regulator's feedback resistors give 11.4 V when 12 V was meant, that an LED runs at 35 mA, or that
a divider clips an ADC once every resistor sits at the edge of its tolerance. This module checks
those against an intent: a small JSON of what was meant, kept in the project as intent.json.

intent = {
  "rails":      {"VBUS": 48, "+5V": {"nom": 5, "min": 4.75, "max": 5.25}},  # a number is exact
  "nets":       {"VREF": "2.5±2%", "MID": [1.0, 2.0]},           # DC ranges (as check_voltages expect)
  "regulators": {"U1": {"vref": 1.25, "vref_tol": "1%", "want": "12±5%"},
                 "U5": {"fb": "FB", "vref": 2.495, "vref_tol": "1%"}},   # fb: a discrete loop's FB net
  "leds":       {"default": {"vf": 2.0, "vf_tol": 0.2, "min_ma": 1, "max_ma": 20},
                 "D3": {"vf": 3.0, "cathode_v": [0, 0.4]}},       # a GPIO sinks D3: its VOL range
  "crystals":   {"Y1": {"load_pf": 18, "stray_pf": 3, "want": "±15%",
                        "esr_ohm": 150, "c0_pf": 7, "gm_ma_v": 25}},          # the last three: start-up margin
  "i2c":        {"I2C_SCL": {"mode": "fast", "cb_pf": 50}},       # bus_checks.py: I2C and USB maths
  "usb":        {"rd_tol": "10%"},
  "filters":    {"FILT": "1.6k±10%"},                            # RC corner (Hz) at that net
  "adc":        {"SENSE": {"full_scale": 3.3}},                  # worst-case max must stay below
  "tolerance":  {"R": "1%", "C": "10%", "R5": "5%"},             # by kind or by ref
}

check_design finds the usual topologies in the netlist and computes them with fixed formulas, each
over every corner of its parts' tolerances (the formulas are monotonic in each part, so the corners
give the exact worst case):
  regulator_output  Vref·(1 + Rtop/Rbot) on a FB pin,             want: the output rail's min and max, else ±5 %
                    (or on the net named by regulators.<ref>.fb: a discrete regulator, such as a
                    comparator or op-amp loop with a TL431 reference, has no FB pin to find)
                    Vref·(1 + Rbot/Rtop) + Iadj·Rbot on an ADJ pin (LM317 style)
                    Vref from its lowest to its highest: the intent's vref_tol, else the datasheet's (_VREF), else ±1 %,
                    and the answer says which
                    a fixed regulator's voltage (its Value, or KiCad's description of it) against its rail
  min_load          Vref/Rtop + loads.<output>                      at least what the regulator needs (an ADJ pin); no load given: said in the formula
  led_current       (Vsrc − Vf − Vsink) / R                       want: 1 to 20 mA; straight across two rails fails
  base_current      a base on a rail or a logic pin with no resistor, its emitter on ground or a rail: fails
  crystal_load      C1·C2/(C1 + C2) + Cstray                      want: the crystal's CL ±15 %
  osc_margin        gm / (4·ESR·(2πf)²·(C0 + CL)²)                want: at least 5 (ST AN2867)
  filter_corner     1 / (2π·R·C), only for nets named in filters  want: as given; R: the one the signal comes in by, in parallel
                    with those to ground or a supply
  i2c_*, usb_*      I2C pull-up rise time and sink current, USB-C Rd and the USB pull-up: bus_checks.py
worst_case runs ngspice with every resistor at the edge of its tolerance and every rail at its min
or max: one run to see which way each part pushes each net, one run with every net's two worst
corners. In a resistive network each net voltage is monotonic in each resistor, so this is the
true worst case there; with diodes in the path it is a close estimate.
check_board runs everything (ERC, voltages, design, worst case, drawing, PCB) into one pass/fail list.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
from pathlib import Path

from ..answer import elsewhere, near
from . import check_voltages as CV
from . import simulate as SIM
from ..app import mcp
from ..kicad.cli import meanwhile
from ..sch.netlist import called, nets_apart, parts_and_nets
from .verdict import NO_SUCH_THING, not_there, overall, unchecked, verdict

_KEYS = ("rails", "nets", "regulators", "leds", "crystals", "filters", "adc", "tolerance", "i2c", "usb",
         "loads", "sources", "parts", "derating", "ambient_c_max", "copper", "signals", "firmware", "environment",
         "analog",  # analog_check.py
         "layout")  # the layout constraints (explore_core.load); the design checks ignore it
# loads..ambient_c_max: stress.py; copper: copper_check.py; signals: signals.py; firmware: fw_props.py;
# environment: circuit_props.py; i2c, usb: bus_checks.py
_DEFAULT_TOL = {"R": 0.01, "C": 0.10, "L": 0.20}
_OSC_KEYS = ("esr_ohm", "c0_pf", "gm_ma_v", "freq_mhz", "min_margin")
_OSC_MIN_MARGIN = 5.0      # ST AN2867: gain margin gm / gm_crit of at least 5 for a reliable start
_NO_LIMIT = 1e9
_GROUNDS = {"GND", "GNDA", "GNDD", "AGND", "DGND", "PGND", "GNDPWR", "GNDREF", "VSS", "EARTH", "0"}
_FB_PINS = ("FB", "ADJ", "VFB", "FEEDBACK", "ADJ/GND", "VSENSE")  # VSENSE: TI TPS5430 / TPS5450
# Vref of common adjustable regulators: (part, typical, its lowest and highest, ADJ pin current, least load it regulates with, datasheet).
# intent regulators.<ref>.vref overrides. The limits are those over the whole temperature range, or at 25 °C where the datasheet has no
# others (it says so). An ADJ pin: Vref sits across the top resistor, plus the pin's own current Iadj through the bottom one;
# the load is the typical minimum, below which the output rises.
# A whole part number each, with the order codes of its adjustable version: one of a fixed version (LM2596S-5.0,
# LMR16006YQ5, TPS62133) or of a part that isn't here gives no Vref, never a neighbour's
_VREF = [(re.compile(rf"(?:{p})(?:/NOPB)?(?:-?Q1)?", re.I), *row) for p, *row in (
    (r"LM317A(?:EMP|MDT|T)?X?", 1.25, 1.225, 1.27, 50e-6, 3.5e-3, "TI SNVSAC2"),
    (r"LM317(?:[MLTKD]|HV|EMP|DCY|KCS|KTT|BT|BD2T|LZ|LD|MDT|D2T)?R?", 1.25, 1.2, 1.3, 50e-6, 3.5e-3, "TI SLVS044"),
    (r"LM1117(?:(?:DTX?|MPX?|LDX?|SX?|T)?-ADJ)?", 1.25, 1.225, 1.27, 60e-6, 1.7e-3, "TI SNOS412"),
    (r"LM1117I(?:DTX?|MPX?|LDX?)-ADJ", 1.25, 1.2, 1.29, 60e-6, 1.7e-3, "TI SNOS412"),
    (r"AMS1117(?:C[DS])?(?:-ADJ)?", 1.25, 1.225, 1.27, 55e-6, 5e-3, "AMS1117"),
    (r"LD1117(?:V|S(?:TR)?|DT(?:TR)?)?", 1.25, 1.225, 1.275, 60e-6, 2e-3, "ST LD1117"),
    (r"TLV1117C(?:DCY|DRJ|KCS|KTT|KVU)R?", 1.25, 1.225, 1.27, 80e-6, 1.7e-3, "TI SLVS561"),
    (r"TLV1117(?:-ADJ|C|I(?:DCY|DRJ|KCS|KTT|KVU)R?)?", 1.25, 1.2, 1.29, 80e-6, 1.7e-3, "TI SLVS561"),
    (r"LM2596(?:(?:[ST]X?)?-ADJ|D?SADJR?4?G?|TV?ADJG)?", 1.23, 1.18, 1.28, 0, 0, "TI SNVS124"),
    (r"LM2576HV(?:[ST]X?)?(?:-ADJ)?", 1.23, 1.18, 1.286, 0, 0, "TI SNVS107"),
    (r"LM2576(?:(?:[ST]X?)?-ADJ|D2T-ADJR?4?G?)?", 1.23, 1.18, 1.28, 0, 0, "TI SNVS107"),
    (r"LM5017(?:MRX?E?|SDX?E?)?", 1.225, 1.2, 1.25, 0, 0, "TI SNVS783"), (r"LM5018(?:MRX?E?|SDX?E?)?", 1.225, 1.2, 1.25, 0, 0, "TI SNVS787"),
    (r"LMR16006(?:[XY]Q?(?:DDC[RT]?)?)?", 0.765, 0.747, 0.782, 0, 0, "TI SNVSA24"),
    (r"LMR16010(?:P?DDAR?)?", 0.75, 0.735, 0.765, 0, 0, "TI SNVSAH7"), (r"LMR16020(?:P?DDAR?)?", 0.75, 0.735, 0.765, 0, 0, "TI SNVSAH8"),
    (r"LMR16030(?:[SP]?DDAR?|[SP])?", 0.75, 0.735, 0.765, 0, 0, "TI SNVSAH9"),
    (r"LMR14020(?:S(?:DDAR?|DPR[RT]?)?)?", 0.75, 0.735, 0.765, 0, 0, "TI SNVSAA5"),
    (r"LMR14030(?:S(?:DDAR?|DPR[RT]?)?)?", 0.75, 0.735, 0.765, 0, 0, "TI SNVSA81"),
    (r"TPS62130A?(?:RGT[RT]?)?", 0.8, 0.7816, 0.8224, 0, 0, "TI SLVSAG7"),      # power save mode, its widest
    (r"MP1584(?:EN)?(?:-LF)?(?:-Z)?", 0.8, 0.776, 0.824, 0, 0, "MPS MP1584, 25 °C"),
    (r"TPS543[01](?:DDAR?)?", 1.221, 1.196, 1.245, 0, 0, "TI SLVS632"), (r"TPS5450(?:DDAR?)?", 1.221, 1.196, 1.245, 0, 0, "TI SLVS757"),
    (r"TPS56[23]200(?:DDC[RT]?)?", 0.765, 0.758, 0.772, 0, 0, "TI SLVSCB0, 25 °C"),
    (r"TPS54302(?:DDC[RT]?)?", 0.596, 0.581, 0.611, 0, 0, "TI SLVSDG6"), (r"TPS54202(?:DDC[RT]?)?", 0.596, 0.581, 0.611, 0, 0, "TI SLVSD26"),
    (r"XL4015(?:E1)?", 1.25, 1.225, 1.275, 0, 0, "XLSEMI XL4015, 25 °C"),
    (r"XL4016(?:E1)?", 1.25, None, None, 0, 0, "XLSEMI XL4016"))]
_VREF_TOL = 0.01        # taken, and said, where neither the table nor the intent has the reference's own
_OUT_TOL = 0.05         # how far from its rail an output may be when the intent gives neither want nor the rail's min and max
_PACKAGE = re.compile(r"[\s_,(]+(?:\w+[-_])?(?:SOT|TO|SO|SOIC|HSOP|WSON|VQFN|QFN|[DT]?D2?PAK)[-_]?\d*[\w.-]*\)?$", re.I)
_FIXED = re.compile(r"[-A-Z]\d{1,2}(\.\d+)?(TR)?$", re.I)      # AMS1117-3.3, LD1117S33TR, LMR16006YQ5
_LED_VF = (("blue", 3.0), ("white", 3.0), ("uv", 3.2), ("green", 2.2), ("yellow", 2.1), ("orange", 2.1),
           ("amber", 2.1), ("red", 2.0))
_PCT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*%")


# ----------------------------------------------------------------------------- intent
_PREFIX = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3,
           "M": 1e6, "meg": 1e6, "G": 1e9}
_UNITS = {"V": r"V(?:DC)?|volts?", "A": "A|amps?", "Hz": "Hz", "F": "F", "H": "H", "W": "W|watts?", "s": "s", "A/V": "A/V|S",
          "ohm": r"Ω|Ω|ohms?|R", "C": r"°?\s?C|deg\s?C", "C/W": "°?[CK]/W", "dB": "dB", "deg": "°|deg", "V/V": "V/V"}
_QUANTITY = re.compile(r"([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*((?i:meg)|[fpnuµμmkKMG])?\s*((?i:"
                       + "|".join(_UNITS.values()) + "))?")
_RKM_VALUE = re.compile(r"([+-]?\d*)((?<=\d)[kKMmunpVA]|[Rr])(\d+)\s*(?:Ω|Ω|(?i:ohms?))?")     # 4k7, 3V3, 0R1
# a key's own unit, from its name: load_pf 18 is 18 pF, freq_mhz 8 is 8 MHz
_KEY_UNIT = re.compile(r"_([pnumk]?)(f|vpp|v|a|hz|s|a_v|ohm|c|db|deg)$")
# (keys, unit, least and most that is not a slip of the pen, in the key's own unit). What must stay in a range
# may be small or 0; a rail or a frequency may not. The first that fits a key counts
_SANE = [(re.compile(p), u, lo, hi) for p, u, lo, hi in (
    (r"^rails\[", "V", 0.01, 1e4), (r"^nets\[|^adc\[|^regulators\[.*(vref|want)$|^leds\[.*(vf|vf_tol|_v)$", "V", 0, 1e4),
    (r"^loads\[", "A", 0, 1e4), (r"^filters\[|f3db$", "Hz", 1e-3, 1e12), (r"freq_mhz$", "Hz", 1e-3, 1e5),
    (r"\.fsw$", "Hz", 1, 1e9), (r"^crystals\[.*(want|_pf)$", "F", 0, 1e6), (r"_ma_v$", "A/V", 0, 1e4), (r"_ma$", "A", 0, 1e6),
    (r"esd_kv$", "V", 0, 100),                                 # the strongest parts say 30 kV: a bare 2000 is volts
    (r"^parts\[.*\.clamp amps$", "A", 0, 1e4), (r"^parts\[.*\.clamp volts$", "V", 0, 1e4), (r"^parts\[.*\.vout_tc$", "1/C", 0, 0.1),
    (r"^analog\.models\[.*\.(is|ibv)$", "A", 0, 1e4), (r"^analog\.models\[.*\.(bv|vbr|volts)$", "V", 0, 1e4),
    (r"^analog\.models\[.*\.(rs|r_dc|r_out)$", "ohm", 0, 1e12), (r"^analog\.temperature$", "C", 0, 1e3),
    (r"^analog\..*(\.hold\[|\.(vcm|dc|out_limit|linear|range|to)$)", "V", 0, 1e4),
    (r"^analog\..*(\.(passband|sweep|band|at)| frequency)$", "Hz", 0, 1e12),
    (r"^parts\[.*\.(i_max|iq|isat|irms|if_avg|ihold|ripple_a|vf_i|vbr_i|i_lim)$", "A", 0, 1e4),
    (r"^parts\[.*\.(vdo|vrrm|vf|vds_max|vgs_max|vrwm|vz|v_max|vin_max|vih|vgs_drive|vth|rds_vgs|vbr|vbr_max|v_abs)$", "V", 0, 2e4),
    (r"^parts\[.*\.p_max$", "W", 0, 5e4), (r"^parts\[.*\.theta_ja$", "C/W", 0, 1e4), (r"^parts\[.*\.rds_on$", "ohm", 0, 1e4), (r"^parts\[.*\.r$", "ohm", 0, 1e12),
    (r"^parts\[.*\.l$", "H", 0, 1e3), (r"^parts\[.*\.(eff|vout_tol)$|^copper\.drop_max$", "a part of 1", 0, 1),
    (r"^parts\[.*\.tj_max$|_c(_max)?$|^derating\['tj_margin_c'", "C", 0, 1e3), (r"^derating\['cap_reverse_v'", "V", 0, 1e4),
    (r"^derating\[", "a part of 1", 0, 100), (r"^parts\[", None, 0, 1e5))]
_MOST = {"V": 1e5, "A": 1e5, "W": 1e5, "A/V": 1e3, "F": 1e3, "H": 1e3, "s": 1e6}      # whatever the key


def _num(v, what: str) -> float:
    """A number of the intent, or text as people write it: '1M' is mega and '1m' milli ('1meg' works too), '4k7',
    '3V3', '3.3 V', '100 mA'. For a key named after its unit (load_pf, freq_mhz, stop_ms) text with a unit or prefix
    is converted: '18pF' is 18. Text it can't read, the wrong unit, or a value absurd for the quantity is a ValueError."""
    x, key = v, re.sub(r"(?<=\w)\[[^\]]*\]$", "", what)     # extra_uv['OUT'] is an extra_uv
    own = _KEY_UNIT.search(key) or (_KEY_UNIT.search("_pf") if key.startswith("crystals[") and key.endswith("].want") else None)
    sane = next((r for r in _SANE if r[0].search(what) or r[0].search(key)), (None, None, 0, math.inf))
    if isinstance(v, str):
        t, unit, scaled = v.strip().replace("−", "-").replace("℃", "°C"), None, True
        t = re.sub(r"(?i)(?<![a-z])ppm\b(?=\s*(/|$))", "ppm", re.sub(r"(?i)deg\s*C\b", "°C", t))
        if what.startswith("parts["):
            t = re.sub(r"^(±|\+/?-)\s*", "", t)                  # '±12 V' as a datasheet gives a rating
        if key.endswith("noise_nv"):
            t = re.sub(r"\s*/\s*(?:√|rt|sqrt)\s*\(?Hz\)?$", "", t)
        if m := _RKM_VALUE.fullmatch(t):
            x = float(f"{m[1] or 0}.{m[3]}") * _PREFIX.get(m[2], 1.0)
            unit = {"V": "V", "A": "A", "R": "ohm", "r": "ohm"}.get(m[2])
        elif t.endswith("%") and sane[1] == "a part of 1":
            x, scaled = _num(t[:-1], "percent") / 100, False
        elif sane[1] == "1/C" and (m := re.fullmatch(r"(.+?)\s*(ppm|%)(?:\s*/\s*°?\s*[CK])?", t)):
            x, scaled = _num(m[1], "number") * (1e-6 if m[2] == "ppm" else 1e-2), False
        elif m := _QUANTITY.fullmatch(t):
            pre = m[2] or ""
            x, scaled = float(m[1]) * _PREFIX["meg" if len(pre) == 3 else pre], bool(m[2] or m[3])
            unit = "A/V" if m[3] == "S" else next((u for u, p in _UNITS.items() if m[3] and re.fullmatch(p, m[3], re.I)), None)
            if pre == "m" and unit == "Hz":
                raise ValueError(f"{what}: {v!r} is millihertz: write MHz for mega")
        else:
            raise ValueError(f"{what}: {v!r} is not a number like 3.3, '4.7k', '100m' (milli) or '1M' (mega)")
        want = sane[1] or own and {"f": "F", "vpp": "V", "v": "V", "a": "A", "hz": "Hz", "s": "s", "a_v": "A/V", "ohm": "ohm",
                                   "c": "C", "db": "dB", "deg": "deg"}[own[2]]
        if unit and want and unit != want:
            raise ValueError(f"{what}: {v!r} is in {unit}, and this is in {want}")
        if unit and abs(x) > _MOST.get(unit, math.inf):
            raise ValueError(f"{what}: {v!r} reads as {x:g} {unit}, which can't be meant ('M' is mega, 'm' is milli)")
        if scaled and own:
            x /= 1e6 if own[1] + own[2] == "mhz" else _PREFIX[own[1]]
    x = CV._finite(x, what)
    if abs(x) > sane[3] or 0 < abs(x) < sane[2]:
        raise ValueError(f"{what}: {v!r} reads as {x:g}, which can't be meant ('M' is mega, 'm' is milli)")
    return x


def _tol(v, what: str) -> float:
    """'1%' -> 0.01, 0.01 -> 0.01; must be in [0, 1)."""
    if isinstance(v, str):
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%\s*", v)
        if not m:
            raise ValueError(f"{what}: {v!r} is not a tolerance like '1%'")
        t = float(m.group(1)) / 100
    else:
        t = CV._finite(v, what)
    if not 0 <= t < 1:
        raise ValueError(f"{what}: tolerance {v!r} must be from 0 % to under 100 %")
    return t


def _want(spec, nominal: float | None, what: str) -> tuple[float, float]:
    """[lo, hi]; '12±5%'; '1.6k±10%'; '±15%' (around nominal); a bare number: ±1 %."""
    if isinstance(spec, (list, tuple)):
        if len(spec) != 2:
            raise ValueError(f"{what}: give [min, max], got {spec!r}")
        lo, hi = (_num(v, what) for v in spec)
        if lo > hi:
            raise ValueError(f"{what}: min {lo} is above max {hi}")
        return lo, hi
    if isinstance(spec, str):
        m = re.fullmatch(r"\s*(.*?)\s*(?:(±|\+/?-)\s*(.+?)\s*(%?))?\s*", spec)
        if not m or not (m.group(1) or m.group(2)):
            raise ValueError(f"{what}: {spec!r} is not like '12±5%', '1.6k±10%', '±15%' or [min, max]")
        if m.group(1):
            v = _num(m.group(1), what)
        elif nominal is None:
            raise ValueError(f"{what}: {spec!r} needs a value to be relative to")
        else:
            v = nominal
        if not m.group(2):
            d = abs(v) * 0.01
        else:
            t = _num(m.group(3), "percent" if m.group(4) else what)
            if t < 0:
                raise ValueError(f"{what}: {spec!r}: the tolerance can't be negative")
            d = abs(v) * t / 100 if m.group(4) else t
        return v - d, v + d
    v = _num(spec, what)
    return v - abs(v) * 0.01, v + abs(v) * 0.01


def _dict(v, what: str) -> dict:
    if not isinstance(v, dict):
        raise TypeError(f"{what} must be a dict, got {type(v).__name__}")
    return v


def _only(d: dict, keys: tuple, what: str):
    bad = [k for k in d if k not in keys]
    if bad:
        raise ValueError(f"{what}: unknown key(s) {bad}; allowed: {list(keys)}")


def load_intent(intent, schematic_path: str, missing: list | None = None, known: tuple | None = None) -> dict:
    """Read and check an intent: a dict, a path to a JSON file, or None for <project>/intent.json
    (an empty intent when there is none). Refs and nets must exist in the schematic; with a
    `missing` list, one that no longer does (renamed or deleted by an edit) is left out and listed
    there as (section, name, message) instead of raising KeyError. known: the parts ({ref: {"pins": {number: {"name"}}}})
    and nets to hold it against while there is no schematic yet."""
    from ..sch.hierarchy import project_root
    if intent is None and known is None:
        f = Path(project_root(schematic_path)).parent / "intent.json"
        intent = f if f.exists() else {}
    if isinstance(intent, (str, Path)):
        f = Path(intent)
        if not f.is_file():
            raise FileNotFoundError(f"No intent file at {f}")
        try:
            intent = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise ValueError(f"{f.name} is not valid JSON: {e}") from None
    it = _dict(intent, "intent")
    _only(it, _KEYS, "intent")
    parts, knets = known or nets_apart(*parts_and_nets(schematic_path))
    nets = {n.lstrip("/") for n in knets}
    by_label: dict = {}         # a net inside one sheet is '/usb/VBUS_HOST' to KiCad and VBUS_HOST to whoever named it
    for n in sorted(nets):
        by_label.setdefault(n.rsplit("/", 1)[-1], []).append(n)

    gone = []

    def net(n, what):
        if isinstance(n, str) and n.lstrip("/") not in nets and "/" not in n and n in by_label:
            if len(by_label[n]) > 1:
                raise KeyError(f"{what}: {n!r} names a net on more than one sheet: {by_label[n]}; give its sheet too")
            return by_label[n][0]
        if not isinstance(n, str) or called(n, nets) not in nets:
            if missing is not None and isinstance(n, str):
                gone.append((what, n.lstrip("/"), f"intent {what} names net {n!r}, which is not in the schematic "
                                                  f"(renamed or removed?)"))
                return n.lstrip("/")
            raise KeyError(f"{what}: no net {n!r}; nets: {near(nets, n)}")
        return called(n, nets)

    def ref(r, what):
        if not isinstance(r, str) or r not in parts:
            if missing is not None and isinstance(r, str):
                gone.append((what, r, f"intent {what} names part {r!r}, which is not in the schematic"))
                return r
            raise KeyError(f"{what}: no part {r!r}; parts: {near(parts, r)}")
        return r

    out = {k: {} for k in _KEYS}
    from . import stress
    out.update(stress.parse_intent(it, net, ref, _num, _dict, _only))
    from . import copper_check
    out.update(copper_check.parse_intent(it, net, ref, _num, _dict, _only))
    from . import bus_checks
    out.update(bus_checks.parse_intent(it, net, ref, _num, _dict, _only, _tol))
    from ..generated_tests import circuit_props
    out.update(circuit_props.parse_intent(it, net, ref, _num, _dict, _only))
    from . import signals
    out.update(signals.parse_intent(it, net, ref, _num, _dict, _only,
                                    {r: p.get("pins", {}) for r, p in parts.items()}))
    from . import analog_check
    out.update(analog_check.parse_intent(it, net, ref, _num, _dict, _only))
    out["firmware"] = dict(_dict(it.get("firmware", {}), "firmware"))   # checked where it's used (fw_props.spec)
    for n, v in _dict(it.get("rails", {}), "rails").items():
        n = net(n, "rails")
        if isinstance(v, dict):
            _only(v, ("nom", "min", "max"), f"rails[{n!r}]")
            nom = _num(v["nom"], f"rails[{n!r}].nom") if "nom" in v else None
            lo = _num(v.get("min", nom), f"rails[{n!r}].min") if v.get("min", nom) is not None else None
            hi = _num(v.get("max", nom), f"rails[{n!r}].max") if v.get("max", nom) is not None else None
            if lo is None or hi is None:
                raise ValueError(f"rails[{n!r}]: give nom, or min and max")
            nom = (lo + hi) / 2 if nom is None else nom
            if not lo <= nom <= hi:
                raise ValueError(f"rails[{n!r}]: need min <= nom <= max, got {lo}, {nom}, {hi}")
            out["rails"][n] = (nom, lo, hi)
        else:
            x = _num(v, f"rails[{n!r}]")
            out["rails"][n] = (x, x, x)
    for n, v in _dict(it.get("nets", {}), "nets").items():
        out["nets"][net(n, "nets")] = _want(v, None, f"nets[{n!r}]")
    for r, v in _dict(it.get("regulators", {}), "regulators").items():
        v = _dict(v, f"regulators[{r!r}]")
        _only(v, ("vref", "vref_tol", "want", "fb"), f"regulators[{r!r}]")
        out["regulators"][ref(r, "regulators")] = {
            **({"fb": net(v["fb"], f"regulators[{r!r}].fb")} if "fb" in v else {}),
            **({"vref": _num(v["vref"], f"regulators[{r!r}].vref")} if "vref" in v else {}),
            **({"vref_tol": _tol(v["vref_tol"], f"regulators[{r!r}].vref_tol")} if "vref_tol" in v else {}),
            **({"want": v["want"]} if "want" in v else {})}
        if out["regulators"][r].get("vref", 1.0) <= 0:
            raise ValueError(f"regulators[{r!r}].vref must be above 0 V")
        if "want" in v:
            _want(v["want"], 1.0, f"regulators[{r!r}].want")
    for r, v in _dict(it.get("leds", {}), "leds").items():
        v = _dict(v, f"leds[{r!r}]")
        _only(v, ("vf", "vf_tol", "min_ma", "max_ma", "anode_v", "cathode_v"), f"leds[{r!r}]")
        k = r if r == "default" else ref(r, "leds")
        d = {x: _num(v[x], f"leds[{r!r}].{x}") for x in ("vf", "vf_tol", "min_ma", "max_ma") if x in v}
        if any(d.get(x, 0) < 0 for x in d):
            raise ValueError(f"leds[{r!r}]: values must be >= 0")
        for x in ("anode_v", "cathode_v"):   # [min, max] at a driven end, e.g. a pin's output low level
            if x in v:
                lo, hi = _want(v[x], None, f"leds[{r!r}].{x}")
                d[x] = ((lo + hi) / 2, lo, hi)
        out["leds"][k] = d
    for r, v in _dict(it.get("crystals", {}), "crystals").items():
        v = _dict(v, f"crystals[{r!r}]")
        _only(v, ("load_pf", "stray_pf", "want") + _OSC_KEYS, f"crystals[{r!r}]")
        d = {x: _num(v[x], f"crystals[{r!r}].{x}") for x in ("load_pf", "stray_pf") + _OSC_KEYS if x in v}
        if any(x < 0 for x in d.values()):
            raise ValueError(f"crystals[{r!r}]: values must be >= 0")
        if "want" in v:
            _want(v["want"], 1.0, f"crystals[{r!r}].want")
            d["want"] = v["want"]
        out["crystals"][ref(r, "crystals")] = d
    for n, v in _dict(it.get("filters", {}), "filters").items():
        out["filters"][net(n, "filters")] = _want(v, None, f"filters[{n!r}]")
    for n, v in _dict(it.get("adc", {}), "adc").items():
        v = _dict(v, f"adc[{n!r}]")
        _only(v, ("full_scale",), f"adc[{n!r}]")
        if "full_scale" not in v:
            raise ValueError(f"adc[{n!r}]: give full_scale (volts)")
        fs = _num(v["full_scale"], f"adc[{n!r}].full_scale")
        if fs <= 0:
            raise ValueError(f"adc[{n!r}].full_scale must be above 0 V, got {fs}")
        out["adc"][net(n, "adc")] = {"full_scale": fs}
    for k, v in _dict(it.get("tolerance", {}), "tolerance").items():
        if k not in ("R", "C", "L"):
            ref(k, "tolerance")
        out["tolerance"][k] = _tol(v, f"tolerance[{k!r}]")
    for what, name, msg in gone:
        for per in out["load_parts"].values():
            per.pop(name, None)
        for n, r in list(out["copper"].get("feeds", {}).items()):
            if name in (n, r):
                out["copper"]["feeds"].pop(n)
        out["signals"]["allow_tied"].pop(name, None)
        if name in out["signals"]["pulled_internally"]:
            out["signals"]["pulled_internally"].remove(name)
        if isinstance(out.get(what), dict):
            out[what].pop(name, None)
        elif isinstance(out.get(what), list) and name in out[what]:
            out[what].remove(name)
        missing.append((what, name, msg))
    return out


# ----------------------------------------------------------------------------- netlist helpers
def fitted_loads(it: dict, fitted) -> tuple[dict, list[str]]:
    """(the intent without what its loads give to parts that are not in `fitted`, what was left out)."""
    per_net = it.get("load_parts", {})
    gone = [f"loads.{n}: {r} is not fitted (do not populate): its {a:g} A are left out" for n, per in per_net.items() for r, a in per.items() if r not in fitted]
    if not gone:
        return it, []
    left = {n: {r: a for r, a in per.items() if r in fitted} for n, per in per_net.items()}
    return {**it, "load_parts": left, "loads": {**it.get("loads", {}), **{n: sum(per.values()) for n, per in left.items()}}}, gone


class _Board:
    def __init__(self, schematic_path: str, it: dict):
        self.path = schematic_path
        parts, knets = nets_apart(*parts_and_nets(schematic_path))
        self.parts = {r: info for r, info in parts.items() if not info.get("dnp")}      # one not fitted connects nothing and carries nothing
        self.not_fitted = set(parts) - set(self.parts)
        self.left_open = {n.lstrip("/"): gone for n, pins in knets.items() if (gone := sorted({r for r, *_ in pins if r in self.not_fitted}))}
        self.it, self.not_drawn = fitted_loads(it, self.parts)
        self.nets = {n.lstrip("/"): [(r, p) for r, p, _ in pins if r in self.parts] for n, pins in knets.items()}
        self.pins: dict = {}
        for n, pins in self.nets.items():
            for r, p in pins:
                self.pins.setdefault(r, {})[p] = n
        self._volts = None

    def two_pin(self, ref):
        p = self.pins.get(ref, {})
        return list(p.values()) if len(p) == 2 else None

    def on(self, net, kind):
        """[(ref, other net)] for two-pin parts of kind (R, C, ...) with a pin on net."""
        out = []
        for r, _ in self.nets.get(net, []):
            if r[:1] != kind or r.startswith("#"):
                continue
            ns = self.two_pin(r)
            if ns and net in ns and ns[0] != ns[1]:
                out.append((r, ns[1] if ns[0] == net else ns[0]))
        return sorted(set(out))

    def cut_off_by(self, net) -> list[str]:
        """The parts that are not fitted and would join this net, or one that fitted two-pin parts join it to, to something: what it has no
        voltage for. None of a rail's: that has its own."""
        seen, todo, gone = set(), [net], set()
        while todo:
            n = todo.pop()
            if n in seen or self.rail(n) is not None:
                continue
            seen.add(n)
            gone |= set(self.left_open.get(n, ()))
            todo += [x for r, _ in self.nets.get(n, []) for x in self.two_pin(r) or ()]
        return sorted(gone)

    def dc_dead_end(self, net, via) -> bool:
        """True when net's only connections besides part `via` are capacitor pins: no DC path on."""
        others = [r for r, _ in self.nets.get(net, []) if r != via]
        return bool(others) and not self.ground(net) and self.rail(net) is None and \
            all(r[:1] == "C" and not r.startswith("#") for r in others)

    def value(self, ref) -> float:
        try:
            x = SIM.read_value(self.parts[ref]["value"], ref)   # the Value as drawn (SI: '1M' is mega)
        except ValueError as e:
            raise ValueError(f"{ref}: {e}") from None
        if not math.isfinite(x) or x <= 0:
            raise ValueError(f"{ref} value {self.parts[ref]['value']!r} is not a number")
        return x

    def tol(self, ref) -> float:
        t = self.it["tolerance"]
        if ref in t:
            return t[ref]
        info = self.parts.get(ref, {})
        m = _PCT.search(str(info.get("value", "")))
        if m:
            return min(float(m.group(1)) / 100, 0.99)
        for k, v in info.get("fields", {}).items():
            if k.lower() == "tolerance":
                m = _PCT.search(str(v))
                if m:
                    return min(float(m.group(1)) / 100, 0.99)
        if ref[:1] in t:
            return t[ref[:1]]
        if ref[:1] == "C":  # small caps are C0G / NP0, usually 5 %; bigger ones X7R / X5R, 10 %
            try:
                return 0.05 if self.value(ref) <= 1e-9 else _DEFAULT_TOL["C"]
            except ValueError:
                pass
        return _DEFAULT_TOL.get(ref[:1], 0.0)

    @staticmethod
    def ground(net) -> bool:
        n = net.lstrip("/").upper()
        return n in _GROUNDS or n.startswith("GND")

    def rail(self, net):
        """(nom, min, max) from the intent or the net's name; None when unknown."""
        if self.ground(net):
            return (0.0, 0.0, 0.0)
        if net in self.it["rails"]:
            return self.it["rails"][net]
        v = CV._rail_volts(net)
        return (v, v, v) if v is not None else None

    def volts(self, net):
        """(nom, min, max): a rail, else check_voltages' nominal value (rails at nominal); else None."""
        r = self.rail(net)
        if r is not None:
            return r
        if self._volts is None:
            res = CV.check_voltages(self.path, rails={n: v[0] for n, v in self.it["rails"].items()})
            self._volts = res["nets"]
        v = self._volts.get(net)
        return (v, v, v) if v is not None else None


def _corners(f, ranges: list[tuple[float, float]]):
    vals = [f(*c) for c in itertools.product(*ranges)]
    return min(vals), max(vals)


def _finding(check, part, parts, formula, value, unit, rng, want):
    lo, hi = rng
    return {"check": check, "part": part, "parts": parts, "formula": formula, "value": SIM._sig(value),
            "unit": unit, "range": [SIM._sig(lo), SIM._sig(hi)], "want": [SIM._sig(want[0]), SIM._sig(want[1])],
            "ok": bool(want[0] - 1e-12 <= lo and hi <= want[1] + 1e-12)}


def _table_vref(info: dict) -> tuple | None:
    """(Vref, its lowest, its highest, ADJ pin current, least load, datasheet) of the adjustable regulator the Value names, as a whole part number and maybe
    its package. None for any other, and for a bare 'LM2596' drawn with the symbol of a fixed version."""
    value = _PACKAGE.sub("", str(info.get("value", "")).strip())
    for p, *row in _VREF:
        if p.fullmatch(value):
            own = re.sub(r"_.*", "", str(info.get("lib", "")).split(":")[-1])
            stem = re.match(r"[A-Z]+\d+", value, re.I)[0].upper()
            return None if own.upper().startswith(stem) and _FIXED.search(own[len(stem):]) else tuple(row)
    return None


_NUM_V = r"(-?\d{1,2}(?:\.\d{1,3})?)"
# 'Fixed Output 5V', '3.3V fixed positive output', 'Fixed 3.3V output voltage', 'Fixed Vo 2.5V'
_SAID_FIXED = re.compile(rf"\bfixed(?:\s+(?:Vo|Vout|output)(?:\s+voltage)?)?(?:\s+of)?\s*:?\s*{_NUM_V}\s?V\b|{_NUM_V}\s?V,?\s+fixed\b", re.I)
# '1.2V output', '12V, 3A SIMPLE SWITCHER', '2.5Vout', 'LDO, 3.3V', 'Low Drop 1.8V Regulator': may be what goes in, or the most it can
# give, so the part's own number must say it too (LM2576S-12, TPS73018)
_SAID_NEAR = re.compile(rf"{_NUM_V}\s?V,?\s+(?:\w+\s+)?output\b|^{_NUM_V}\s?V,?\s+\d|\bVout\s?{_NUM_V}\s?V\b|{_NUM_V}\s?Vout\b|"
                        rf"(?:LDO|Regulator)(?: Regulator)?,?\s+{_NUM_V}\s?V\b|{_NUM_V}\s?V\s+(?:LDO|Regulator)\b", re.I)
_RANGE_END = re.compile(r"(\bto|[\dV]\s*[-–/]|[\d.V–-])\s*$|\d\s*V?-$", re.I)      # what stands before the upper end of a range
_7805 = re.compile(r"(?!TPS|TLV)[A-Z]{0,3}7([89])[LMST]?(05|06|08|09|10|12|15|18|20|24)(?!\d)", re.I)      # the family that is named by its voltage
_CODED = re.compile(r"(?:XC6206P|HT7[1357])(\d\d)", re.I)        # tenths of a volt in the order code: Torex XC6206P332MR, Holtek HT7533-1
_IN_VALUE = re.compile(r"(?<![\w.])" + _NUM_V + r"\s?V(?:DC)?(?![\w])|(?<=-)(\d{1,2}\.\d{1,2})(?!\d)", re.I)


def _fixed_volts(info: dict) -> float | None:
    """The output voltage of a fixed regulator: what its Value states ('AMS1117-1.8', '7805 5V'), else what KiCad's description of the
    symbol says, when the Value is that symbol's part. None when neither says one voltage."""
    value, own = str(info.get("value", "")).strip(), re.sub(r"_.*", "", str(info.get("lib", "")).split(":")[-1])
    said = {float(x) for m in _IN_VALUE.finditer(value) for x in m.groups() if x}
    if said:
        return said.pop() if len(said) == 1 else None
    if m := _7805.match(value):
        return float(m[2]) * (1 if m[1] == "8" else -1)
    if m := _CODED.match(value):
        return int(m[1]) / 10
    # the order code of the symbol's part, whose name may leave letters open (MCP1700x-330xxTT), or a shorter name for it (7805)
    same = own and re.match(re.escape(own).replace("x", "."), value.replace("/", ""), re.I) or \
        re.fullmatch(r"\w*\d{3}\w*", value) and value.upper() in own.upper()
    if not same or "adjustable" in str(info.get("description", "")).lower():
        return None
    text, name = str(info.get("description", "")), re.sub(r"[.V]", "", own.upper())

    def said_by(pattern) -> set:
        return {float(m[i]) for m in pattern.finditer(text) for i in range(1, pattern.groups + 1) if m[i] and not _RANGE_END.search(text[:m.start(i)])}
    got = said_by(_SAID_FIXED) or {v for v in said_by(_SAID_NEAR) if any(f"{abs(v):{f}}".replace(".", "") in name for f in (".2f", ".1f", "g"))}
    return got.pop() if len(got) == 1 else None


def _output_net(b: _Board, ref: str) -> str | None:
    """The one net a regulator's output is on; behind its inductor, when that is where the output pin leads."""
    nets = {str(d["net"]) for d in b.parts[ref].get("pins", {}).values() if _OUT_NAME.fullmatch(str(d.get("name", "")).upper())}
    if len(nets) != 1 or (net := nets.pop()).startswith("unconnected-"):
        return None
    coils = b.on(net, "L")
    return net if not coils else coils[0][1] if len(coils) == 1 else None


_OUT_NAME = re.compile(r"\+?V?_?OUT|VO")


def _lifted(b: _Board, info: dict) -> str | None:
    """Why a fixed regulator's output is not its rail's voltage: it is that above its ground pin, which a resistor, a diode or an LED may lift."""
    at = {(re.sub(r"_?[{}]", "", str(d.get("name", ""))), str(d.get("net", ""))) for d in info["pins"].values()}
    at = {(name, net) for name, net in at if CV.GROUND_PIN.fullmatch(name.upper()) and not net.startswith("unconnected-")}
    if not at:
        return "which of its pins is its ground isn't known"
    off = sorted((name, net) for name, net in at if not b.ground(net))
    return f"its {off[0][0]} pin is on {off[0][1]}, not on ground, and its volts count from there" if off else None


def _fixed_regulators(b: _Board, findings, needs):
    """A fixed regulator against its rail: a 1.8 V part on +3V3 is the wrong part. Only with its ground pin on ground."""
    for ref, info in sorted(b.parts.items()):
        names = {str(d.get("name", "")).upper() for d in info.get("pins", {}).values()}
        if ref.startswith("#") or not str(info.get("lib", "")).startswith("Regulator_") or not (out := _output_net(b, ref)) or b.ground(out):
            continue
        adj = next((d["net"] for d in info["pins"].values() if str(d.get("name", "")).upper() in _FB_PINS), None)
        if adj and not b.ground(adj) and b.on(adj, "R") and adj != out:
            continue        # a divider sets it: _regulators' matter
        volts, rail = _fixed_volts(info), b.rail(out)
        if volts is None:
            if not names & set(_FB_PINS) and not re.search(r"\bswitch\b|controller", str(info.get("description", "")), re.I):
                needs.append({"check": "regulator_output", "part": ref, "why": f"the output voltage of {info.get('value')} isn't known, so it isn't held "
                              f"against {out}: write it in its Value, like '{info.get('value')} 3.3V'"})
            continue
        if why := _lifted(b, info):
            needs.append({"check": "regulator_output", "part": ref, "why": f"{info.get('value')} gives a fixed {volts:g} V, but {why}: not held against {out}"})
            continue
        try:
            want = _want(b.it["regulators"][ref]["want"], rail[0] if rail else None, f"regulators[{ref!r}].want") \
                if "want" in b.it["regulators"].get(ref, {}) else rail and (min(rail[1], rail[0] - _OUT_TOL * abs(rail[0])), max(rail[2], rail[0] + _OUT_TOL * abs(rail[0])))
        except ValueError as e:
            needs.append({"check": "regulator_output", "part": ref, "why": str(e)})
            continue
        if not want:
            needs.append({"check": "regulator_output", "part": ref, "why": f"output net {out} has no known voltage: give rails.{out}"})
            continue
        findings.append(_finding("regulator_output", ref, [ref], f"{info.get('value')} gives a fixed {volts:g} V, on {out} (its own tolerance is not counted)",
                                 volts, "V", (volts, volts), want))


def _regulators(b: _Board, findings, needs):
    for ref, info in sorted(b.parts.items()):
        fn = info.get("pinfn", {})
        pin = next((k for k in _FB_PINS if k in fn), None)
        fb = fn[pin].lstrip("/") if pin else None
        if "fb" in b.it["regulators"].get(ref, {}):   # named in the intent: a loop with no FB pin
            pin, fb = "FB", b.it["regulators"][ref]["fb"]
        if not fb or b.rail(fb) is not None:  # tied to a rail or ground: not a feedback divider
            continue
        # a resistor whose far end meets only capacitors (an RC compensation leg) carries no DC current
        rs = [(r, n) for r, n in b.on(fb, "R") if not b.dc_dead_end(n, r)]
        top = [(r, n) for r, n in rs if not b.ground(n)]
        bot = [(r, n) for r, n in rs if b.ground(n)]
        if not rs:
            continue
        if len(top) != 1 or len(bot) != 1:
            needs.append({"check": "regulator_output", "part": ref,
                          "why": f"feedback net {fb} is not one resistor to the output and one to ground: {rs}"})
            continue
        (rt, out), (rb, _) = top[0], bot[0]
        it = b.it["regulators"].get(ref, {})
        vref, known = it.get("vref"), _table_vref(info)
        src = "intent" if vref is not None else f"table, {known[5]}" if known else None
        if vref is None and known:  # by the part's Value: an LM317 symbol valued 'XYZ9000' is not an LM317
            vref = known[0]
        if vref is None:
            needs.append({"check": "regulator_output", "part": ref,
                          "why": f"no Vref known for {info.get('value')} (a fixed version, or not in the table): give regulators.{ref}.vref"})
            continue
        if "vref_tol" in it:
            v_lo, v_hi, how = vref * (1 - it["vref_tol"]), vref * (1 + it["vref_tol"]), f"±{100 * it['vref_tol']:g} %"
        elif known and known[0] == vref and known[1]:
            v_lo, v_hi, how = known[1], known[2], f"{known[1]:g} to {known[2]:g} V"
        else:
            v_lo, v_hi, how = vref * (1 - _VREF_TOL), vref * (1 + _VREF_TOL), f"±{100 * _VREF_TOL:g} % taken, give regulators.{ref}.vref_tol"
        src += f", {how}"
        rail = b.rail(out)
        try:
            want = _want(it["want"], rail[0] if rail else None, f"regulators[{ref!r}].want") if "want" in it else \
                rail[1:] if rail and rail[1] < rail[2] else _want(f"±{100 * _OUT_TOL:g}%", rail[0], "rail") if rail else None
        except ValueError as e:
            needs.append({"check": "regulator_output", "part": ref, "why": str(e)})
            continue
        if want is None:
            needs.append({"check": "regulator_output", "part": ref,
                          "why": f"output net {out} has no known voltage: give regulators.{ref}.want"})
            continue
        try:
            Rt, Rb = b.value(rt), b.value(rb)
        except ValueError as e:
            needs.append({"check": "regulator_output", "part": ref, "why": str(e)})
            continue
        tt, tb = b.tol(rt), b.tol(rb)
        if pin.startswith("ADJ"):  # LM317 style: Vref between OUT and ADJ
            iadj = known[3] if known else 0.0
            f = lambda v, a, c: v * (1 + c / a) + iadj * c  # noqa: E731
            formula = f"{vref:g} V ({src}) · (1 + {rb} {Rb:g} / {rt} {Rt:g})" + \
                (f" + {iadj * 1e6:g} µA · {rb}" if iadj else "") + f" on {fb}, out {out}"
        else:  # FB pin: Vref between FB and ground
            f = lambda v, a, c: v * (1 + a / c)  # noqa: E731
            formula = f"{vref:g} V ({src}) · (1 + {rt} {Rt:g} / {rb} {Rb:g}) on {fb}, out {out}"
        if pin.startswith("ADJ") and known and v_lo / Rt < known[4]:
            draws, load = v_lo / Rt, b.it.get("loads", {}).get(out)
            formula += f"; needs {1e3 * known[4]:g} mA of load ({known[5]}), {rt} draws {1e3 * draws:.3g} mA"
            if load is not None and draws + load < known[4]:
                needs.append({"check": "min_load", "part": ref, "why": f"{info.get('value')} holds its output only with about {1e3 * known[4]:g} mA of load "
                              f"({known[5]}), and {rt} with loads.{out} draws {1e3 * (draws + load):.3g} mA: take a smaller {rt}"})
        rs_ = [(Rt * (1 - tt), Rt * (1 + tt)), (Rb * (1 - tb), Rb * (1 + tb))]
        rng = _corners(f, [(v_lo, v_hi), *rs_])
        got = _finding("regulator_output", ref, [ref, rt, rb], formula, f(vref, Rt, Rb), "V", rng, want)
        if not got["ok"] and "want" not in it and rail[1] == rail[2]:
            # past the ±5 % that nobody asked for, by the reference's own spread alone: the designer's to say, not a mistake
            near_ = _corners(f, [(max(v_lo, vref * (1 - _VREF_TOL)), min(v_hi, vref * (1 + _VREF_TOL))), *rs_])
            if want[0] <= near_[0] and near_[1] <= want[1]:
                needs.append({"check": "regulator_output", "part": ref, "why": f"{out} is {got['value']:g} V, {got['range'][0]:g} to {got['range'][1]:g} V "
                              f"over tolerances ({formula}): more than ±{100 * _OUT_TOL:g} %. Say what is allowed: rails.{out} with min and max, or regulators.{ref}.want"})
                continue
        findings.append(got)


def _leds(b: _Board, findings, needs):
    led_it = b.it["leds"]
    for ref, info in sorted(b.parts.items()):
        if "LED" not in (info.get("lib", "") + " " + ref).upper() or ref.startswith("#"):
            continue
        fn = info.get("pinfn", {})
        a, k = fn.get("A", "").lstrip("/"), fn.get("K", "").lstrip("/")
        if not a or not k or not b.two_pin(ref):
            continue
        d = {"vf": None, "vf_tol": 0.2, "min_ma": None, "max_ma": 20.0, **led_it.get("default", {}), **led_it.get(ref, {})}
        guessed = None
        if d["vf"] is None:
            low = str(info.get("value", "")).lower()
            d["vf"] = next((v for c, v in _LED_VF if c in low), 2.0)
            guessed = f"Vf {d['vf']:g} V is a guess from the value {info.get('value')!r}, not this part's figure: give leds.{ref}.vf from its datasheet"
        series = None
        for side, net, other in (("A", a, k), ("K", k, a)):
            pins = [(r, p) for r, p in b.nets.get(net, []) if not CV._NO_PART.search(b.parts[r].get("lib", ""))]      # a test point drives nothing
            rs = b.on(net, "R")
            if len(pins) == 2 and len(rs) == 1:
                series = (side, rs[0][0], rs[0][1], other)
                break
        if not series:
            va, vk = b.rail(a), b.rail(k)
            made_for_it = re.search(r"\d\s*V\b|resistor", f"{info.get('value', '')} {info.get('description', '')}", re.I)     # a 5 V LED has its own
            if va and vk and va[0] > vk[0] and not made_for_it:
                findings.append(_finding("led_current", ref, [ref], f"{ref} is straight across {a} and {k}, {va[0] - vk[0]:g} V: nothing limits its "
                                         f"current. It needs a resistor in series", 0, "resistors", (0, 0), (1, 1)))
                continue
            pin = next((f"{r}.{p}" for n in (a, k) if not b.on(n, "R") for r, p in b.nets.get(n, []) if _LOGIC.match(b.parts[r].get("lib", ""))
                        and b.parts[r].get("pins", {}).get(p, {}).get("type") in _PUSHES), None)
            needs.append({"check": "led_current", "part": ref, "why": f"no resistor in series: only what {pin} can deliver limits its current"
                          if pin and (va or vk) else "no single series resistor on the anode or cathode"})
            continue
        side, r, far, other = series
        src, sink = (far, other) if side == "A" else (other, far)
        vs, vk = d.get("anode_v") or b.volts(src), d.get("cathode_v") or b.volts(sink)
        if vs is None or vk is None:
            end = ("anode_v", src) if vs is None else ("cathode_v", sink)
            needs.append({"check": "led_current", "part": ref,
                          "why": f"no known voltage on {end[1]}: give it in rails, or leds.{ref}.{end[0]} "
                                 f"[min, max] (a driving pin's output level)"})
            continue
        try:
            R = b.value(r)
        except ValueError as e:
            needs.append({"check": "led_current", "part": ref, "why": str(e)})
            continue
        t, vf, vft = b.tol(r), d["vf"], d["vf_tol"]
        f = lambda s, k_, v, rr: (s - v - k_) / rr * 1000  # noqa: E731
        rng = _corners(f, [(vs[1], vs[2]), (vk[1], vk[2]), (vf - vft, vf + vft), (R * (1 - t), R * (1 + t))])
        least = _LED_DARK_MA if d["min_ma"] is None else d["min_ma"]
        if rng[1] <= 0 and (gone := [x for n in (src, sink) if n not in b.it["rails"] for x in b.cut_off_by(n)]):
            needs.append({"check": "led_current", "part": ref, "why": f"off: {', '.join(gone)} {'is' if len(gone) == 1 else 'are'} not fitted (do not populate), and nothing "
                          f"else known feeds it. If something does, give leds.{ref}.anode_v or cathode_v [min, max]"})
            continue
        findings.append(_finding("led_current", ref, [ref, r],
                                 f"({src} {vs[0]:g} V − Vf {vf:g} V − {sink} {vk[0]:g} V) / {r} {R:g} Ω",
                                 f(vs[0], vk[0], vf, R), "mA", rng, (least, d["max_ma"])))
        if guessed:
            findings[-1]["guessed"] = guessed
        if d["min_ma"] is None and findings[-1]["ok"] and rng[0] < _LED_DIM_MA:
            findings[-1]["dim"] = (f"{rng[0]:.2g} mA at the least: dim, though many LEDs still show it. If it should be bright, make {r} "
                                   f"smaller; leds.{ref}.min_ma sets the least it may have")


_LED_DARK_MA, _LED_DIM_MA = 0.1, 1.0      # with no min_ma given: below the first an LED is as good as off, below the second it is only told
_LOGIC = re.compile(r"MCU_|RF_Module:|74\w*:|4xxx\w*:|Logic_|FPGA_|CPLD_", re.I)
_PUSHES = ("output", "bidirectional", "tri_state")


def _bases(b: _Board, findings, needs):
    """A bipolar transistor's base tied straight to a supply or a logic pin, its emitter at the other end: base to emitter is a
    diode, and nothing limits its current. Not a transistor with a resistor inside, nor one whose emitter goes on through a part."""
    for ref, info in sorted(b.parts.items()):
        what = f"{info.get('lib', '')} {info.get('description', '')}"
        kinds = set(re.findall(r"NPN|PNP", what.upper()))
        if ref[:1] != "Q" or len(kinds) != 1 or re.search(r"resistor|bias|digital|RET\b|BRT", what, re.I):
            continue
        fn, npn = {k: v.lstrip("/") for k, v in (info.get("pinfn", {}) or {}).items()}, kinds == {"NPN"}
        base, emitter = fn.get("B"), fn.get("E")
        ve = b.rail(emitter) if emitter else None
        if not base or base == emitter or ve is None or fn.get("C") == base:
            continue
        vb = b.rail(base)
        away = lambda v: (v[1] - ve[2] if npn else ve[1] - v[2]) > 0.8  # noqa: E731 - more than the diode takes
        if vb is not None:
            by = base if away(vb) else None
        elif any(b.rail(o) is not None and not (b.ground(o) if npn else o == emitter) for _, o in b.on(base, "R")):
            continue                # pulled there through a resistor, by a pin that may only pull the other way
        else:
            by = next((f"{r}.{p}" for r, p in sorted(b.nets.get(base, [])) if _LOGIC.match(b.parts[r].get("lib", ""))
                       and b.parts[r].get("pins", {}).get(p, {}).get("type") in _PUSHES), None)
        if by:
            findings.append(_finding("base_current", ref, [ref], f"{by} drives {ref}'s base straight, and base to emitter is a diode to {emitter}: "
                                     f"nothing limits its current. It needs a resistor in series", 0, "resistors", (0, 0), (1, 1)))


def _crystals(b: _Board, findings, needs):
    for ref, info in sorted(b.parts.items()):
        if "CRYSTAL" not in info.get("lib", "").upper() or ref.startswith("#"):
            continue
        ends = [n for n in b.pins.get(ref, {}).values() if not b.ground(n) and not n.startswith("unconnected-")]
        sig = sorted(set(ends))
        if len(sig) == 1 and len(ends) > 1:
            findings.append(_finding("crystal_short", ref, [ref], f"{ref}'s two pins are both on {sig[0]}: it is shorted and can't swing",
                                     0, "", (0, 0), (1, 1)))
            continue
        if len(sig) < 2:
            needs.append({"check": "crystal_load", "part": ref, "why": f"two nets that aren't ground were looked for on its pins, and it has {sig or 'none'}"})
        if len(sig) != 2:           # more: an oscillator with a supply and an output
            continue
        caps = []
        for n in sig:
            cs = [r for r, o in b.on(n, "C") if b.ground(o)]
            if len(cs) != 1:
                break
            caps.append(cs[0])
        if len(caps) != 2:
            needs.append({"check": "crystal_load", "part": ref, "why": "not one capacitor to ground on each crystal pin"})
            continue
        it = b.it["crystals"].get(ref, {})
        load = it.get("load_pf")
        if load is None:
            src = " ".join([str(info.get("value", ""))] + [str(v) for v in info.get("fields", {}).values()])
            m = re.search(r"(\d+(?:\.\d+)?)\s*pF", src, re.I)
            load = float(m.group(1)) if m else None
        if load is None:
            needs.append({"check": "crystal_load", "part": ref,
                          "why": f"no load capacitance: give crystals.{ref}.load_pf (from the crystal's datasheet)"})
            continue
        stray = it.get("stray_pf", 3.0)
        try:
            c1, c2 = (b.value(c) * 1e12 for c in caps)
        except ValueError as e:
            needs.append({"check": "crystal_load", "part": ref, "why": str(e)})
            continue
        want = _want(it.get("want", "±15%"), load, f"crystals[{ref!r}].want")
        f = lambda x, y: x * y / (x + y) + stray  # noqa: E731
        t1, t2 = b.tol(caps[0]), b.tol(caps[1])
        rng = _corners(f, [(c1 * (1 - t1), c1 * (1 + t1)), (c2 * (1 - t2), c2 * (1 + t2))])
        findings.append(_finding("crystal_load", ref, [ref, *caps],
                                 f"{caps[0]} {c1:g}p · {caps[1]} {c2:g}p / ({c1:g}p + {c2:g}p) + {stray:g}p stray",
                                 f(c1, c2), "pF", rng, want))
        _osc_margin(b, ref, info, it, f(c1, c2), rng, findings, needs)


def _osc_margin(b, ref, info, it, cl, cl_rng, findings, needs):
    """Pierce oscillator start-up: gm / gm_crit, gm_crit = 4·ESR·(2πf)²·(C0 + CL)² (ST AN2867)."""
    freq = it.get("freq_mhz")
    if freq is None:
        m = re.search(r"(\d+(?:\.\d+)?)\s*MHz", " ".join([str(info.get("value", ""))] +
                                                        [str(v) for v in info.get("fields", {}).values()]), re.I)
        freq = float(m.group(1)) if m else None
    have = {"esr_ohm": it.get("esr_ohm"), "c0_pf": it.get("c0_pf"), "gm_ma_v": it.get("gm_ma_v"), "freq_mhz": freq}
    lack = [k for k, v in have.items() if v is None]
    if lack:
        needs.append({"check": "osc_margin", "part": ref,
                      "why": f"give crystals.{ref}.{', '.join(lack)} (ESR max and C0 from the crystal's datasheet, "
                             f"gm from the chip's oscillator table) to check it starts"})
        return
    want_min = it.get("min_margin", _OSC_MIN_MARGIN)
    w = 2 * math.pi * freq * 1e6
    f = lambda c: have["gm_ma_v"] * 1e-3 / (4 * have["esr_ohm"] * w ** 2 * ((have["c0_pf"] + c) * 1e-12) ** 2)  # noqa: E731
    findings.append(_finding("osc_margin", ref, [ref],
                             f"gm {have['gm_ma_v']:g} mA/V / (4 · ESR {have['esr_ohm']:g} Ω · (2π · {freq:g} MHz)² · "
                             f"(C0 {have['c0_pf']:g}p + CL {cl:.3g}p)²)",
                             f(cl), "×", _corners(f, [cl_rng]), (want_min, _NO_LIMIT)))


def _filters(b: _Board, findings, needs):
    for net, want in sorted(b.it["filters"].items()):
        on = b.on(net, "R")
        rs, held = [r for r, o in on if not b.ground(o)], [r for r, o in on if b.ground(o)]
        # a supply stands still: a resistor to one works like one to ground. What the signal comes in by stays, a rail or not
        still = [r for r, o in on if r in rs and b.rail(o) is not None]
        if len(rs) - len(still) <= 1 < len(rs):
            rs, held = [r for r in rs if r not in still] or still[:1], held + (still if len(rs) > len(still) else still[1:])
        cs = [c for c, o in b.on(net, "C") if b.ground(o)]
        if len(rs) != 1 or len(cs) != 1:
            needs.append({"check": "filter_corner", "part": net,
                          "why": f"not one resistor in and one capacitor to ground at {net}: R {rs}, C {cs}"})
            continue
        try:
            Rs, C = [b.value(r) for r in (rs[0], *held)], b.value(cs[0])
        except ValueError as e:
            needs.append({"check": "filter_corner", "part": net, "why": str(e)})
            continue
        f = lambda c, *r: sum(1 / x for x in r) / (2 * math.pi * c)  # noqa: E731 - the capacitor sees them all in parallel
        tc = b.tol(cs[0])
        rng = _corners(f, [(C * (1 - tc), C * (1 + tc)), *((x * (1 - b.tol(r)), x * (1 + b.tol(r))) for r, x in zip((rs[0], *held), Rs))])
        each = " ∥ ".join(f"{r} {x:g} Ω" for r, x in zip((rs[0], *held), Rs))
        findings.append(_finding("filter_corner", net, [rs[0], *held, cs[0]],
                                 f"1 / (2π · {f'({each})' if held else each} · {cs[0]} {C:g} F)", f(C, *Rs), "Hz", rng, want))


@mcp.tool()
def check_design(schematic_path: str, intent: dict | str | None = None) -> dict:
    """Check the circuit's maths against what was meant (intent: a dict, a JSON path, or None for the
    project's intent.json). Finds regulator feedback dividers (Vref·(1+Rtop/Rbot), Vref over its datasheet's limits, against the
    output rail's min and max, else ±5 %), fixed regulators on a rail of another voltage, LED currents ((V − Vf)/R against 0.1–20 mA, a warning under 1),
    LEDs and transistor bases with no resistor, two like I2C chips at one address, crystal load caps (against the
    crystal's CL ±15 %) and its start-up margin (gm over the critical gm: at least 5), I2C
    pull-ups (rise time and sink current for the bus mode), USB-C Rd and the USB D+/D− pull-up, and
    RC filters named in intent filters, each over the worst-case corners of
    its parts' tolerances (R 1 %, C 10 % unless the Value, a Tolerance field or the intent says).
    Returns {passed, findings [{check, part, formula, value, range, want, ok}], needs [...]}
    (passed None, with why, when there was nothing to compute): 'needs' lists what it found but could not compute (e.g. a regulator with no known Vref)."""
    it = load_intent(intent, schematic_path)
    b = _Board(schematic_path, it)
    findings, needs = [], []
    from . import bus_checks
    for step in (_regulators, _fixed_regulators, _leds, _bases, _crystals, _filters):
        step(b, findings, needs)
    for step in (bus_checks.i2c, bus_checks.i2c_order, bus_checks.i2c_addresses, bus_checks.usb):
        step(b, findings, needs, _corners, _finding)
    judged = [f for f in findings if not f.get("stated")]     # what only the intent says is no result
    if needs:
        why = ("not settled: " if judged else "nothing it found could be settled: ") + "; ".join(
            f"{n['check']} {n['part']}: {n['why']}" for n in needs)
    elif not judged:
        why = "only what the intent states" if findings else \
            "no regulator divider, LED, crystal, filter or bus found to compute"
    else:
        why = None
    return {**verdict(not all(f["ok"] for f in findings), why, partly=bool(judged)), "findings": findings, "needs": needs}


# ----------------------------------------------------------------------------- worst case (ngspice)
_NODES = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "B": 2, "F": 2, "H": 2, "Q": 3, "J": 3,
          "M": 4, "E": 4, "G": 4, "S": 4, "W": 2}


def _split(netlist: list[str]):
    """(kept once: title, models, options, subcircuits; elements: [[line, continuation...]])."""
    once, elems, depth = [], [], 0
    for ln in netlist:
        s = ln.strip()
        low = s.lower()
        if low.startswith(".subckt"):
            depth += 1
        if depth or not s or s.startswith(("*", ".")):
            if low != ".end":
                once.append(ln)
            if low.startswith(".ends"):
                depth -= 1
            continue
        if s.startswith("+") and elems:
            elems[-1].append(ln)
            continue
        elems.append([ln])
    return once, elems


def _copy(elem: list[str], i: int, value: str | None = None) -> list[str]:
    t = elem[0].split()
    k = t[0][0].upper()
    if k == "X":
        plain = [j for j in range(1, len(t)) if "=" not in t[j]]
        nodes = plain[:-1]
    elif k == "K":
        nodes = []
        t[1], t[2] = f"{t[1]}__{i}", f"{t[2]}__{i}"
    else:
        nodes = list(range(1, 1 + _NODES.get(k, 0)))
        if k in "FH" and len(t) > 3:
            t[3] = f"{t[3]}__{i}"
    for j in nodes:
        if j < len(t) and t[j] != "0":
            t[j] = f"{t[j]}__{i}"
    t[0] = f"{t[0]}__{i}"
    if value is not None:
        pos = 4 if k == "V" and len(t) > 4 and t[3].upper() == "DC" else 3
        t[pos] = value
    return [" ".join(t)] + elem[1:]


@mcp.tool()
def worst_case(schematic_path: str, intent: dict | str | None = None, timeout_s: float = 180) -> dict:
    """Worst-case DC over part tolerances with ngspice: every resistor at the edge of its tolerance
    (R 1 % unless the Value, a Tolerance field or intent tolerance says) and every rail at its intent
    min / max. Checks the nets in intent nets against their ranges and the nets in intent adc against
    full_scale. Returns {passed, nets {net: {nominal, min, max, want, ok}}, adc {net: {max,
    full_scale, ok}}, tolerances {ref: fraction}, rails {net: [min, max]}}. A net the simulation can
    not compute is reported with 'unknown' and ok None (not a failure). One that only a connector feeds is given, not
    computed: its range is what comes in (given true, ok None), and an adc on it is held to that range."""
    it = load_intent(intent, schematic_path)
    timeout = CV._finite(timeout_s, "timeout_s")
    b = _Board(schematic_path, it)
    targets = sorted(set(it["nets"]) | set(it["adc"]))
    out_nets, out_adc, tols, rails_used = {}, {}, {}, {}

    def then(ctx, work):
        sp, unknown = ctx["sp"], {k.lstrip("/"): v for k, v in ctx["unknown"].items()}
        once, elems = _split(ctx["netlist"])
        full = {n.lstrip("/"): n for n in ctx["knets"]}
        names = {sp(f): n for n, f in full.items()}
        vars_ = []  # (element name, low value, high value, nominal)
        for e in elems:
            t = e[0].split()
            name = t[0]
            if name[:1].upper() == "R" and len(t) >= 4 and name in b.parts:
                try:
                    r = SIM._spice_value(t[3])
                except AttributeError:
                    continue
                tl = b.tol(name)
                tols[name] = tl
                if tl > 0 and r > 0:
                    vars_.append((name, r * (1 - tl), r * (1 + tl), r))
            elif name.upper().startswith("VRAIL") and len(t) >= 5:
                net = names.get(t[1], t[1].lstrip("/"))
                if net in it["rails"] or net in ctx["inputs"]:
                    nom, lo, hi = it["rails"].get(net) or (ctx["inputs"][net][1], *ctx["inputs"][net])
                    rails_used[net] = [lo, hi]
                    if hi > lo:
                        vars_.append((name, lo, hi, nom))
        for n, (lo, hi) in ctx["inputs"].items():
            out_nets[n] = {"given": True, "min": lo, "max": hi, "ok": None}
        live = [n for n in targets if n not in unknown and n not in ctx["inputs"] and n in full and sp(full[n]) != "0"]
        for n in targets:
            if n in unknown:
                out_nets.setdefault(n, {"unknown": unknown[n], "ok": None})

        def run(copies: list[dict]) -> list[dict]:
            lines = list(once)
            for i, over in enumerate(copies):
                for e in elems:
                    name = e[0].split()[0]
                    v = over.get(name)
                    lines += _copy(e, i, None if v is None else f"{v:.12g}")
            vecs = SIM._run_worker(lines + [".end"], "op", work, timeout)["vectors"]
            low = {SIM._pretty(k).lower(): v["re"][0] for k, v in vecs.items() if v.get("re") and "#branch" not in k}
            res = []
            for i in range(len(copies)):
                row = {}
                for n in live:
                    node = sp(full[n])
                    key = f"{node.lstrip('/')}__{i}".lower()
                    if key in low:
                        row[n] = low[key]
                    elif full[n] in ctx["rail_v"]:
                        row[n] = copies[i].get(_rail_elem.get(node), ctx["rail_v"][full[n]])
                res.append(row)
            return res

        _rail_elem = {e[0].split()[1]: e[0].split()[0] for e in elems if e[0].split()[0].upper().startswith("VRAIL")}
        if not live:
            return
        base = {name: nom for name, _, _, nom in vars_}
        # probe each part toward its wider edge (a rail with max == nom moves only downward)
        up = [hi - nom >= nom - lo for _, lo, hi, nom in vars_]
        rows = run([base] + [{**base, name: hi if u else lo} for (name, lo, hi, _), u in zip(vars_, up)])
        nominal = rows[0]

        def corner(n, sign, rows, which) -> dict:
            """Each part of which (indices of vars_) at the edge that moves net n toward sign, by rows: the state itself, then each probe."""
            scale, out = max(abs(rows[0].get(n, 0.0)), 1e-9), {}
            for row, j in zip(rows[1:], which):
                name, lo, hi, _ = vars_[j]
                d = row.get(n, 0.0) - rows[0].get(n, 0.0)
                if abs(d) < 1e-12 * scale:  # no effect on this net (float noise)
                    d = 0.0
                d = d if up[j] else -d  # d > 0: raising this part raises the net
                out[name] = hi if d * sign >= 0 else lo
            return out
        corners = [(n, sign, corner(n, sign, rows, range(len(vars_)))) for n in live for sign in (1, -1)]
        # Which edge of a resistor is the bad one can turn with the rails (a sensor that swings below ground, a part
        # between two rails of which either may be the higher): so ask again with the rails where each corner has them.
        rails = [j for j, v in enumerate(vars_) if v[0].upper().startswith("VRAIL")]
        parts = [j for j in range(len(vars_)) if j not in rails]
        states = list({tuple(c[vars_[j][0]] for j in rails): None for _, _, c in corners}) if rails and parts else []
        probes = []
        for st in states:
            at = {**base, **{vars_[j][0]: v for j, v in zip(rails, st)}}
            probes += [at] + [{**at, vars_[j][0]: vars_[j][2 if up[j] else 1]} for j in parts]
        rows = run(probes) if probes else []
        for n, sign, c in corners if probes else ():
            i = states.index(tuple(c[vars_[j][0]] for j in rails)) * (1 + len(parts))
            c.update(corner(n, sign, rows[i:i + 1 + len(parts)], parts))
        got = run([c for _, _, c in corners]) if corners else []
        for (n, sign, _), row in zip(corners, got):
            e = out_nets.setdefault(n, {"nominal": SIM._sig(nominal.get(n, float("nan")))})
            e["max" if sign > 0 else "min"] = SIM._sig(row.get(n, float("nan")))

    # expect: a net the intent gives a range keeps its value when it is also on a connector pin
    CV._check_voltages(schematic_path, expect={n: list(w) for n, w in it["nets"].items()},
                       rails={n: v[0] for n, v in it["rails"].items()}, then=then, timeout_s=timeout, closed=True, sensed=it["adc"])
    for n, e in out_nets.items():
        if "unknown" in e or "given" in e:
            continue
        lo, hi = min(e["min"], e["max"]), max(e["min"], e["max"])
        e["min"], e["max"] = lo, hi
        if n in it["nets"]:
            w = it["nets"][n]
            e["want"] = [SIM._sig(w[0]), SIM._sig(w[1])]
            e["ok"] = bool(w[0] - 1e-9 <= lo and hi <= w[1] + 1e-9)
    for n, a in it["adc"].items():
        e = out_nets.get(n, {})
        if "unknown" in e:
            out_adc[n] = {"unknown": e["unknown"], "full_scale": a["full_scale"], "ok": None}
        else:
            out_adc[n] = {"max": e.get("max"), "min": e.get("min"), "full_scale": a["full_scale"],
                          "ok": bool(e.get("max") is not None and e["max"] <= a["full_scale"] + 1e-9
                                     and e["min"] >= -1e-9)}
    nets = {n: e for n, e in out_nets.items() if n in it["nets"]}
    ends = [e.get("ok") for e in [*nets.values(), *out_adc.values()] if "given" not in e]
    dark = [f"{n}: {e.get('unknown') or 'not computed'}" for n, e in [*nets.items(), *out_adc.items()] if e.get("ok") is None and "given" not in e]
    some = any(ok is not None for ok in ends)
    why = ("; ".join(dict.fromkeys(dark)) or None) if some else "no net with a wanted range or full scale could be computed" \
        if dark or not nets else "the intent's nets only say what is plugged in: nothing to compute"
    return {**verdict(False in ends, why, partly=some), "nets": nets, "adc": out_adc, "tolerances": dict(sorted(tols.items())),
            "rails": dict(sorted(rails_used.items()))}


# ----------------------------------------------------------------------------- everything together
# what no section looks at, told with every result. A line leaves only when a test plants its fault and it is caught
NOT_LOOKED_AT = [
    "whether each chip has the capacitors its datasheet asks for",
    "enable and boot pins left open or held the wrong way, a chip's supply unit not placed, and optional supply pins "
    "(VBAT, VREF) marked no-connect",
    "SWD lines swapped, I2C lines swapped at pins whose names don't say SCL or SDA, two I2C chips of different kinds at one address, and UART TX wired to TX "
    "(check_firmware_pins finds the wrong pins when the firmware's pin file is given)",
    "an LED drawn the wrong way round, and a motor, relay or other coil switched with no flyback diode",
    "a footprint with fewer pads than the symbol has pins, before there is a board",
    "whether a symbol or footprint made for this project matches its datasheet",
    "vias in pads",
    "resistor power and capacitor voltage on nets driven by a part with no SPICE model, and "
    "resistor power between two nets the intent gives a range each (the stress warnings name them)",
    "what is plugged into a connector: its voltages, levels and current",
    "how a supply starts, and RC filters the intent does not name",
]


def _same_kind_of_name(items: list) -> bool:
    """Whether KiCad's two items are two local, two global or two hierarchical labels, or two power symbols."""
    kinds = {"power symbol" if re.match(r"Symbol #", str(i)) else str(i).partition("'")[0].strip() if "'" in str(i) else None
             for i in items}
    return len(items) > 1 and len(kinds) == 1 and None not in kinds


def joins_two_nets(v: dict) -> bool:
    """Whether an ERC message of run_erc says that two nets are one, and nobody excluded it. KiCad only warns when a net has
    two names. Two of one kind is what two labels on one spot look like; a net named once more in another way (a local
    name for a rail) is common practice."""
    return v.get("type") == "multiple_net_names" and not v.get("excluded") and _same_kind_of_name(v.get("items", []))


_NO_VOLTS = next(i for i, n in enumerate(NOT_LOOKED_AT) if n.startswith("resistor power and capacitor voltage"))
# "Doesn't apply" is said only when every part is one of these, by KiCad's own library names: a part from any other
# library, the project's own too, could be anything, whatever it is called
_PLAIN = re.compile(r"DEVICE:(R|C|L|FERRITEBEAD|FUSE|POLYFUSE|NETTIE)(_(?!POT|PHOTO|VARIABLE|TRIM)\w+)?$|DEVICE:FUSE|CONNECTOR\w*:(?!.*USB)|"
                    r"SWITCH:|MECHANICAL:|JUMPER:|74\w*:|4XXX\w*:")
_LED_IN_IT = re.compile(r"(?<![A-Z])LEDS?(?![A-Z])")     # a switch or socket with a lamp in it
_AUDIO = re.compile(r"AUDIO|COAX")      # a connector for a signal that is analog
_NO_MATHS = re.compile(r"DEVICE:(D|Q|R)(_\w+)?$|DIODE:|TRANSISTOR_\w+:|AMPLIFIER_\w+:|COMPARATOR:")
_NO_ANALOG = re.compile(r"DEVICE:(LED|CRYSTAL|RESONATOR)(_\w+)?$|LED:|OSCILLATOR:|CONNECTOR\w*:|MCU_\w+:|MEMORY_\w+:|REGULATOR_\w+:|"
                        r"INTERFACE(_USB|_UART|_EXPANSION)?:|SENSOR\w*:")
_BUS_NAME = re.compile(r"(?<![A-Z])(SDA|SCL|USB|D[+-]|DP|DM|CC[12]?)(?![A-Z])")
_SIGNAL_NAME = re.compile(r"(?<![A-Z])(S?CLK|CLOCK|SCK|MCLK|BCK|BCLK|LRCK|MISO|MOSI|SDI|SDO|CIPO|COPI|N?CS|N?SS|TXD?|RXD?|RTS|CTS|SWDIO|SWO|TCK|TMS|TDI|TDO|"
                          r"CAN[HL]?|LIN|I2[CS]|SPI|UART|USART|RS-?(232|422|485)|LVDS|MDI|MDIO|MDC|HDMI|TMDS|SDIO|QSPI|ETH|PWM|ONEWIRE|1-?WIRE)(?![A-Z])")
_AMP_PIN = re.compile(r"[+-]|(?!D[+-]|VREF)\w*[+-]|[+-]\w+|\w*IN_?[A-D]?_?[PNM]\d*|AIN\d*")


def _parts_of(b: _Board):
    """(library name, pin names) of every part, in capitals."""
    for ref, info in sorted(b.parts.items()):
        if not ref.startswith("#"):
            yield info.get("lib", "").upper(), {
                t for d in info.get("pins", {}).values()
                for t in re.split(r"[/\s,()]+", re.sub(r"~?\{|\}", "", str(d.get("name", ""))).upper()) if t}


def _no_design_maths(b: _Board) -> dict | None:
    """'Doesn't apply' for check_design when every part is a kind known to have none of what it computes, and
    no pin or net is named like a bus; None in any doubt, or when the intent names something to compute."""
    for lib, names in _parts_of(b):
        if not (_PLAIN.match(lib) or _NO_MATHS.match(lib)) or _LED_IN_IT.search(lib) or any(_BUS_NAME.search(n) for n in names):
            return None
    if (any(b.it[k] for k in ("filters", "regulators", "crystals", "i2c", "usb")) or not b.parts
            or any(_BUS_NAME.search(n.upper()) for n in b.nets)):
        return None
    return not_there("every part is a resistor, capacitor, inductor, fuse, diode, transistor, amplifier, switch, connector or "
                     "plain logic chip: no LED, crystal or regulator, and no pin or net named as USB or I2C")


def _no_analog(b: _Board) -> dict | None:
    """'Doesn't apply' for the analog section when every part is a kind known to make no analog signal; None in any doubt."""
    for lib, names in _parts_of(b):
        if not (_PLAIN.match(lib) or _NO_ANALOG.match(lib)) or _AUDIO.search(lib) or any(_AMP_PIN.fullmatch(n) for n in names):
            return None
        if lib.startswith("SENSOR") and not names & {"SDA", "SDI", "SCL", "SCK", "SCLK"}:    # a sensor with an analog output
            return None
    for n in b.nets:    # a filter of plain parts: a capacitor behind an inductor, a series resistor or a divider
        if b.rail(n) is None and b.on(n, "C"):
            rs = b.on(n, "R")
            if b.on(n, "L") or len(rs) > 1 or any(b.rail(o) is None for _, o in rs):
                return None
    if b.it["filters"] or b.it["adc"] or not b.parts:
        return None
    return not_there("every part is of a kind with no analog signal of its own (no amplifier, comparator, reference, transistor, "
                     "diode but an LED, potentiometer or thermistor), no RC or LC filter was found, and the intent "
                     "names no filter or adc net")


# parts that neither send nor take a signal, and connectors that carry no fast one by their name
_NO_SIGNALS = re.compile(r"DEVICE:(R|C|L|FERRITEBEAD|FUSE|POLYFUSE|NETTIE|D|LED|Q)(_\w+)?$|DEVICE:FUSE|DIODE:|TRANSISTOR_\w+:|"
                         r"SWITCH:|MECHANICAL:|JUMPER:|CONNECTOR_GENERIC\w*:|"
                         r"CONNECTOR:(CONN_\d+X\d+|SCREW_TERMINAL|BARREL_JACK|TESTPOINT)|DEVICE:BATTERY(_CELL)?$")
_SIGNAL_TYPES = ("input", "output", "bidirectional", "tri_state", "open_collector", "open_emitter")
_FAST_RULE = re.compile(r"\(constraint\s+(length|skew|diff_pair_\w+)", re.I)
_TRANSISTOR = re.compile(r"DEVICE:Q(_\w+)?$|TRANSISTOR_\w+:")


def _pairs(nets) -> list[str]:
    """Nets named as the two halves of a differential pair, X+ and X-, X_P and X_N, XP and XN as KiCad pairs them,
    their numbered kind (LVDS_P1 and LVDS_N1), and _H/_L and _A/_B as CAN and RS-485 name theirs."""
    have = set(nets)
    return [f"{n}/{m[1]}{o}{m[3]}" for n in sorted(have) for e, o in (("[+]", "-"), ("P", "N"), ("(?<=_)H", "L"), ("(?<=_)A", "B"))
            if (m := re.fullmatch(rf"(.+)({e})(\d*)", n)) and f"{m[1]}{o}{m[3]}" in have]


def _signal_parts(b: _Board, sch: Path) -> list[str]:
    """What on the board could carry a signal worth checking: empty when every part is a kind known to send and take
    none, and nothing points to a bus, a pair or a length goal."""
    out = []
    for ref, info in sorted(b.parts.items()):
        if ref.startswith("#"):
            continue
        lib = info.get("lib", "").upper()
        if not _NO_SIGNALS.match(lib) or _LED_IN_IT.search(lib.split(":")[-1].removeprefix("LED")) or any(
                d.get("type") in _SIGNAL_TYPES for d in info.get("pins", {}).values()):
            out.append(f"{ref} ({info.get('lib') or 'no library'})")
    out += [f"nets {x}" for x in _pairs(b.nets)]
    out += [f"net {n}" for n in sorted(b.nets) if _BUS_NAME.search(n.upper()) or _SIGNAL_NAME.search(n.upper())]
    for f in sch.parent.glob("*.kicad_dru"):
        if m := _FAST_RULE.search(f.read_text(encoding="utf-8", errors="replace")):
            out.append(f"a {m[1].lower()} rule in {f.name}")
    return out


def _transistors(b: _Board) -> str | None:
    """Why the analog section left the transistors alone, with the intent that would have them looked at."""
    qs = [(r, i) for r, i in sorted(b.parts.items()) if _TRANSISTOR.match(i.get("lib", "").upper())]
    if not qs:
        return None
    pins = {str(d.get("name", "")).upper(): d.get("net") for d in qs[0][1].get("pins", {}).values()
            if not str(d.get("net") or "").startswith("unconnected-(")}
    i, o = pins.get("B") or pins.get("G") or "<input net>", pins.get("C") or pins.get("D") or "<output net>"
    return (f"transistor(s) {', '.join(r for r, _ in qs)} not looked at: say in the intent what the circuit does. "
            f"For {qs[0][0]} as a switch, swept from off to on: "
            + json.dumps({"analog": {"clamp": {i: {"out": o, "range": [0, 3.3], "out_limit": [0, 5]}}}})
            + "; as an amplifier: " + json.dumps({"analog": {"ac": {qs[0][0]: {"in": i, "out": o, "gain_db": "20±1"}}}})
            + ", with your own values. The transistor needs a SPICE model on its symbol")


_STRESS_OWNS = ("cap_voltage", "resistor_power")
_RECORD = Path(".kicad-mcp") / "check_board.json"   # how check_board last ended, and on which files
_SECTIONS = ("erc", "voltages", "design", "worst_case", "stress", "signals", "analog", "drawing", "pcb", "copper")


def _project(path) -> tuple[Path, Path]:
    from ..kicad.paths import KICAD5
    from ..sch.hierarchy import project_root
    p = Path(path)
    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if len(pros) != 1:
            old = not pros and any(p.glob("*.sch"))
            raise FileNotFoundError(f"{p}: expected one .kicad_pro, found {len(pros)}" + (f". It holds a .sch: {KICAD5}" if old else ""))
        p = pros[0]
    if p.suffix in (".kicad_pro", ".kicad_pcb"):
        p = p.with_suffix(".kicad_sch")
    if p.suffix != ".kicad_sch" or not p.exists():
        old = p.with_suffix(".sch")
        raise FileNotFoundError(f"{old.name}: {KICAD5}" if old.exists() else f"No schematic at {p}")
    root = Path(project_root(p))
    return root, root.with_suffix(".kicad_pcb")


def design_files(sch: Path, pcb: Path) -> dict[str, str]:
    """{file: its hash} of the board and every sheet of its schematic."""
    from ..sch.hierarchy import tree
    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    try:
        files = {Path(s["file"]) for s in tree(sch)}
    except ValueError:   # as in sch/netlist.py
        files = set(sch.parent.glob("*.kicad_sch"))
    real = lambda f: f.parent.resolve() / f.name  # noqa: E731 - tree() gives resolved paths, the caller any: one folder, one name
    def name(f):
        try:
            return os.path.relpath(f, sch.parent.resolve()).replace("\\", "/")
        except ValueError:      # a sheet on another Windows drive: there is no way from here to there
            return f.as_posix()
    return {name(f): sha(f.read_bytes()) for f in map(real, {*files, pcb}) if f.exists()}


def _state(sch: Path, pcb: Path, it: dict) -> dict:
    """What a check_board result is about: design_files and the intent's hash."""
    text = json.dumps(raw_intent(it), sort_keys=True, default=str)
    return {**design_files(sch, pcb), "intent": hashlib.sha256(text.encode()).hexdigest()}


def last_check(board_path: str) -> dict:
    """How check_board ended on exactly this board, its schematic sheets and the project's intent, for
    fab_package: {status, passed, why?, failures?, not_checked?}. Not checked when it never ran, or ran on another version."""
    pcb = Path(board_path)
    sch = pcb.with_suffix(".kicad_sch")
    try:
        was = json.loads((pcb.parent / _RECORD).read_text(encoding="utf-8"))
        made_of = dict(was["checked"])
        ended = {k: was[k] for k in ("status", "passed", "why", "failures", "not_checked") if k in was}
        said = f"it said: {ended['status']}"
    except (OSError, ValueError, KeyError, TypeError):
        return verdict([], "check_board has not been run on this board")
    try:
        now = _state(sch, pcb, load_intent(None, str(sch), missing=[]))
    except Exception as e:  # noqa: BLE001 - no schematic, or one that can't be read: nothing to match the record with
        return verdict([], f"check_board ran before ({said}), and whether this is what it checked can't be told: {e}")
    if changed := sorted(k for k in {*now, *made_of} if now.get(k) != made_of.get(k)):
        return verdict([], f"check_board last ran on another version ({said}); not the same now: {', '.join(changed)}")
    return ended


def _fmt(v: dict) -> str:
    if v.get("why"):
        return f"{v['check']}: {v.get('pin') or v.get('part') or v.get('net')}: {v['why']}"
    rest = ", ".join(f"{k} {x}" for k, x in v.items() if k != "check")
    return f"{v['check']}: {rest}"


def raw_intent(it: dict) -> dict:
    """A loaded intent back in intent form, for check_board's calls of the other checks:
    load_intent(raw_intent(it)) == it."""
    from . import analog_check, bus_checks, stress
    leds = {k: {x: (list(v[1:]) if x in ("anode_v", "cathode_v") else v) for x, v in d.items()}
            for k, d in it["leds"].items()}
    return {"rails": {n: {"nom": v[0], "min": v[1], "max": v[2]} for n, v in it["rails"].items()},
            "nets": {n: list(w) for n, w in it["nets"].items()},
            "regulators": it["regulators"], "leds": leds,
            "crystals": it["crystals"], "filters": {n: list(w) for n, w in it["filters"].items()},
            "adc": it["adc"], "tolerance": it["tolerance"], "copper": it["copper"], "signals": it["signals"],
            "environment": {k: (list(v) if k == "temp_c" else v) for k, v in it.get("environment", {}).items()},
            "firmware": dict(it.get("firmware", {})),
            **bus_checks.raw_intent(it), **stress.raw_intent(it), **analog_check.raw_intent(it)}


@mcp.tool()
def check_board(path: str, intent: dict | str | None = None, skip: list[str] | None = None) -> dict:
    """Every check in one pass: ERC (and lint errors), DC voltages (check_voltages with the intent's
    rails and net ranges), design maths (check_design), worst case over tolerances (worst_case),
    component stress against derated ratings (check_stress: owns cap voltage and resistor power),
    how the chips talk (check_signals: tied inputs, cross-domain drive, logic levels, pull-ups),
    the drawing (wires through parts, diagonal wires, overlapping or crowded parts, sideways power
    symbols, overlapping text, floating caps), the PCB (DRC errors, unrouted nets, schematic mismatch, edge connectors set back from the edge,
    project footprints with no datasheet, order packages made from an older board)
    and the copper (check_copper: track / via / spoke current, IR drop to each load, open copper,
    stale fills); those two are not checked when the board has no footprints. path: the project folder, .kicad_pro or .kicad_sch.
    intent: dict, JSON path, or None for the project's intent.json. skip: section names to leave out.
    Returns {passed, sections {name: {status, passed, failures, warnings}}, failures ['section: ...'],
    not_checked ['section: why'], not_applicable, not_looked_at}. A section's status is passed, failed, not checked
    (skipped, no board, nothing in the intent to check it against), partly checked, or doesn't apply (the design
    has no such part). The whole is passed only when every section that applies passed; with no failure and
    something not checked it is 'partly checked', passed is None and why says in one sentence what was and
    wasn't checked: tell the user that sentence. A drawing that only looks bad (text on text, a cap drawn far from its pin)
    fails its own section and is listed in looks, not in failures: it does not turn the whole. not_looked_at is a fixed list of what no section covers. The
    result is kept in <project>/.kicad-mcp for fab_package.

    intent (every key optional; a range is '2.5±2%', '12±5%', [min, max] or a number ±1 %; in text M is mega,
    m is milli, and '18pF' works for load_pf):
      rails {"+5V": 5, "VBUS": {"nom": 5, "min": 4.75, "max": 5.25}}   rail voltages
      nets {"VREF": "2.5±2%", "ADC_IN": [0, 3.3]}       DC ranges (what check_voltages calls expect)
      regulators {"U1": {"vref": 1.25, "vref_tol": "1%", "want": "12±5%"}}   (+ "fb": "NET" for a
                 discrete loop with no FB pin: the divider on that net, Vref across the bottom resistor)
      leds {"default": {"vf": 2.0, "vf_tol": 0.2, "min_ma": 1, "max_ma": 20}, "D3": {"vf": 3.0}}
      crystals {"Y1": {"load_pf": 18, "stray_pf": 3, "want": "±15%"}}   filters {"FILT": "1.6k±10%"} (Hz)
      adc {"SENSE": {"full_scale": 3.3}}   tolerance {"R": "1%", "C": "10%", "R5": "5%"}
      loads {"+3V3": 0.25} (A)   sources ["Net-(J1-Pin_1)"]   ambient_c_max 50   derating {"semi_voltage": 0.7}
      parts {"L1": {"isat": 3.2, "irms": 2.8}, "Q9": {"waive": "why"}}   (ratings for check_stress)
      copper {"temp_rise_c": 10, "drop_max": 0.05, "feeds": {"+3V3": "U2"}}
      signals {"allow_tied": {"U1": ["A0", "A1"]}, "pulled_internally": ["NRST"]}
      i2c {"I2C_SCL": {"mode": "fast", "cb_pf": 50}}   usb {"rd_tol": "10%"}   (bus maths: rise time, CC pull-downs)
      analog {"tempco": ..., "monte_carlo": ..., "ac": ...}   (analog_check: models, tempco, temperature,
        monte_carlo, ac, match, noise, clamp, startup)
      layout {"hard": {...}, "weights": {...}, "params": {...}}   (explore_pcb / explore_sch constraints;
        the checks here ignore it)
      environment {"temp_c": [-20, 70], "esd_kv": 8}   (property_tests: the circuit layer)
      firmware {"dir": "../firmware", "elf": "out/fw.elf", "pins": "pins.json", "debounce_ms": 5}
        (property_tests: the logic and embedded layers; fw_props.py lists every key)"""
    skip = list(skip or [])
    if not isinstance(skip, list) or any(s not in _SECTIONS for s in skip):
        raise ValueError(f"skip: names must be from {list(_SECTIONS)}, got {skip!r}")
    sch, pcb = _project(path)
    gone: list = []
    it = load_intent(intent, str(sch), missing=gone)
    owner = {"rails": "voltages", "nets": "voltages", "adc": "worst_case",  # the rest: design
             "loads": "stress", "sources": "stress", "parts": "stress", "copper": "copper",
             "signals": "signals", "analog": "analog"}
    secs: dict = {}

    def section(name, fn):
        if name in skip:
            secs[name] = {**verdict([], "you asked to skip it"), "failures": [], "warnings": [], "skipped": True}
            return
        fails = [msg for what, _, msg in gone if owner.get(re.split(r"[.\[]", what)[0], "design") == name]
        warns = []
        none = no_parts() if name not in ("pcb", "copper") else None
        try:   # ERC and the drawing check still look at a sheet with no parts: it can hold stray wires
            extra = (fn(fails, warns) or {}) if none is None or name in ("erc", "drawing") else {}
        except Exception as e:  # one broken section must not hide the others' results
            fails.append(f"could not run: {type(e).__name__}: {e}")
            extra = {}
        why, gaps, absent = extra.pop("why", None) or none, extra.pop("gaps", None), extra.pop("absent", None)
        end = absent if absent and not fails else verdict(fails, why or "; ".join(gaps or ()) or None, partly=not why)
        secs[name] = {**end, "failures": fails, "warnings": warns, **extra}

    def no_parts() -> str | None:
        """Why a schematic section says nothing: a sheet with no parts has nothing to be wrong."""
        try:
            parts, _ = parts_and_nets(str(sch))
        except Exception:  # noqa: BLE001 - the sections that need the netlist report this themselves
            return None
        return None if any(not r.startswith("#") for r in parts) else "the schematic has no parts"

    def erc(fails, warns):
        from .cli_tools import counts, not_reported, run_erc
        from ..sch.schematic_extra import lint_schematic
        gaps = []
        rep = run_erc(str(sch), max_items=None)
        if off := not_reported(rep.get("ignored_by_project", [])):
            gaps.append(off)
        for v in rep["details"]:
            twice, joined = v.get("type") == "multiple_net_names", joins_two_nets(v)
            (fails if joined or counts(v) else warns).append(
                f"{v.get('type')}: {v.get('description')} {'; '.join(map(str, v.get('items', [])))}".strip()
                + (" (KiCad names two names per net, there may be more)" if twice else "")
                + (" (an error, excluded in KiCad's ERC)" if v.get("excluded") and v.get("severity") == "error" else "")
                + (" - two nets are joined here; if that is meant, exclude this message in KiCad's ERC" if joined else ""))
        for i in lint_schematic(str(sch)).get("issues", []):
            if i.get("severity") == "error":
                fails.append(f"lint {i.get('kind')}: {i.get('message') or i.get('ref') or i}")
        return {"gaps": gaps}

    stress_res: dict = {}

    def stressed():
        from .stress import check_stress
        if not stress_res:
            stress_res.update(check_stress(str(sch), it_raw))
        return stress_res

    def dark_parts(key: str) -> set | None:
        """The rated parts the stress check has no voltage for (rated), or whose voltage the intent can give (gap)."""
        try:
            return None if "stress" in skip else {n["part"] for n in stressed()["needs"] if n.get(key)}
        except Exception:  # noqa: BLE001 - the stress section reports it
            return None

    def voltages(fails, warns):
        res = CV._check_voltages(str(sch), expect={n: list(w) for n, w in it["nets"].items()},
                                 rails={n: v[0] for n, v in it["rails"].items()}, sensed=it["adc"],
                                 vin_max={r: p["vin_max"] for r, p in it["parts"].items() if "vin_max" in p})
        mine = lambda v: v.get("check") not in _STRESS_OWNS  # noqa: E731 - stress judges ratings at the corners
        # a pin that takes what it is pulled to, by its datasheet: said in the intent
        res["warnings"] = [v for v in res["warnings"] if v["check"] != "pulled_above" or v["volts"] > it["parts"].get(v["part"], {}).get("vin_max", 0.0)]
        fails += [_fmt(v) for v in res["violations"] if mine(v)]
        warns += [f"{v['net']}: {v['why']}" if v["check"] == "given" else _fmt(v) for v in res["warnings"] if mine(v)]
        if res.get("rails_unknown"):
            warns.append(f"rails with no voltage (give them in intent rails): {res['rails_unknown']}")
        gaps = [f"no voltage known for {', '.join(res['rails_unknown'])}: give intent rails"] if res["rails_unknown"] else []
        dark = dark_parts("gap") if any(v.get("give") for v in res["warnings"]) else set()   # it knows a regulator's output
        # one it can't judge and this can: solved with something plugged in, behind a fuse
        ours = [v for v in res["violations"] if not mine(v)]
        fails += [_fmt(v) for v in ours if v["part"] in ((dark_parts("rated") or set()) if ours else ())]
        gaps += [f"{v.get('part') or v['net']}: {v['why']}" for v in res["warnings"] if v["check"] in ("expected", "supply_unknown", "pulled_above")
                 or (v.get("give") and (v["part"] in dark if dark is not None else "waive" not in it["parts"].get(v["part"], {})))]
        # a part's rating is the stress section's; what is left to this one is chips and the nets named in the intent
        judged = [x for x in res["judged"] if x in it["nets"] or not re.match(r"[CR]\d", x) or res["given"]]
        return {"gaps": gaps} if judged or fails else {"why": "; ".join(gaps) or (
            "no chip with a known supply and no net with a wanted range: give intent rails and nets")}

    def design(fails, warns):
        res = check_design(str(sch), it_raw)
        for f in res["findings"]:
            if not f["ok"]:
                u = f["unit"]
                if u in ("resistors", ""):        # the sentence says it: nothing is there, or no figure
                    fails.append(f"{f['check']}: {f['part']}: {f['formula']}")
                    continue
                fails.append(f"{f['check']}: {f['part']} {f['value']} {u} "
                             f"(worst case {f['range'][0]}–{f['range'][1]} {u}), want {f['want'][0]}–{f['want'][1]} {u}: "
                             f"{f['formula']}")
        warns += [f"{n['check']}: {n['part']}: {n['why']}" for n in res["needs"]]
        if not res["findings"] and not res["needs"] and (absent := _no_design_maths(_Board(str(sch), it))):
            return {"absent": absent}
        warns += [f"{f['check']}: {f['part']}: {f['formula']}" for f in res["findings"] if f.get("stated")]
        warns += [f"{f['check']}: {f['part']}: {f['guessed']}" for f in res["findings"] if f.get("guessed")]
        warns += [f"{f['check']}: {f['part']}: {f['dim']}" for f in res["findings"] if f.get("dim")]
        gaps = [f"{n['part']}: {n['why']}" for n in res["needs"]]
        return {"gaps": gaps} if gaps and any(not f.get("stated") for f in res["findings"]) else {"why": res.get("why"), "gaps": gaps}

    def worst(fails, warns):
        if not it["nets"] and not it["adc"]:
            return {"why": "nothing to check: list nets or adc in the intent"}
        res = worst_case(str(sch), it_raw)
        for n, e in res["nets"].items():
            if e.get("ok") is False:
                fails.append(f"{n}: {e['min']}–{e['max']} V over tolerances, want {e['want'][0]}–{e['want'][1]} V")
            elif e.get("ok") is None and not e.get("given"):
                warns.append(f"{n}: {e.get('unknown')}")
        for n, e in res["adc"].items():
            if e.get("ok") is False:
                fails.append(f"adc {n}: reaches {e['max']} V (min {e['min']} V), full scale {e['full_scale']} V")
            elif e.get("ok") is None:
                warns.append(f"adc {n}: {e.get('unknown')}")
        ends = [(n, e) for k in ("nets", "adc") for n, e in res[k].items() if not e.get("given")]
        if not ends:
            return {"absent": not_there(res["why"])}
        gaps = [f"{n}: {e.get('unknown')}" for n, e in ends if e.get("ok") is None]
        return {"gaps": gaps} if any(e.get("ok") is not None for _, e in ends) else {"why": res.get("why"), "gaps": gaps}

    def stress_(fails, warns):
        res = stressed()
        for f in res["findings"]:
            if not f["ok"]:
                fails.append(f"{f['check']}: {f['part']} {f['value']} {f['unit']}, limit {f['limit']} {f['unit']}: "
                             f"{f['formula']} [{f['src']}]")
        for n in res["needs"]:
            (fails if n["power_path"] else warns).append(f"{n['check']}: {n['part']}: {n['why']}")
        warns += res["dc_currents"]["not_checked"] + res["not_drawn"]
        if res["waived"]:
            warns += [f"waived: {r}: {why}" for r, why in res["waived"].items()]
        gaps = [f"{n['part']}: {n['why']}" for n in res["needs"] if n.get("gap")]
        return {"power": res["power"], **({"gaps": gaps} if res["findings"] else {
            "why": "; ".join(gaps) or "no part with a rating to compare found"})}

    def signals_(fails, warns):
        from .signals import check_signals_board
        res = check_signals_board(_Board(str(sch), it), it)
        fails += [f"{f['check']}: {f['why']}" for f in res["findings"] if not f["ok"]]
        warns += [f"{w['check']}: {w['why']}" for w in res["warnings"]]
        if res["unknown"]:
            warns.append(f"cross_domain not judged for {len(res['unknown'])} driver/receiver pair(s) "
                         f"(supply unknown or several): e.g. {res['unknown'][0]['driver']} -> {res['unknown'][0]['receiver']}; check_signals lists all")
        if res.get("why") and not (fails or warns or res["unknown"]):
            if not (there := _signal_parts(_Board(str(sch), it), sch)) and not any((it.get("signals") or {}).values()):
                return {"absent": not_there("every part is a resistor, capacitor, inductor, fuse, diode, transistor, switch or plain "
                                            "connector: no chip, no USB, Ethernet or other signal connector, no net named as one of a pair or a bus, and "
                                            "no length rule")}
            if there:
                return {"why": f"{res['why']}. Not judged: {', '.join(there)}"}
        # what is plugged into a connector is off the board, and no intent can settle it: told, not a gap
        own = [u for u in res["unknown"] if not any(CV.CONNECTOR_REF.match(u[k].split(".")[0]) for k in ("driver", "receiver"))]
        return {"why": res.get("why"), "gaps": [f"{len(own)} driver/receiver pair(s) with a supply not known, e.g. {own[0]['driver']} -> "
                                                f"{own[0]['receiver']}: give rails or parts.{own[0]['receiver'].split('.')[0]}.vin_max and vih"]
                if own else []}

    def analog(fails, warns):
        from . import analog_check
        if not analog_check.wanted(it):
            if absent := _no_analog(_Board(str(sch), it)):
                return {"absent": absent}
            why = "nothing to check: give analog ac, noise, clamp or startup in the intent"
            return {"why": "; ".join(filter(None, (why, _transistors(_Board(str(sch), it)))))}
        res = analog_check.run(str(sch), it)
        for f in res["findings"]:
            if not f["ok"]:
                fails.append(f"{f['check']}: {f['item']}: {f['what']}: {f['range'][0]} to {f['range'][1]} {f['unit']} "
                             f"(nominal {f['value']}), want {f['want'][0]} to {f['want'][1]} {f['unit']}")
        for n in res["needs"]:  # asked for and not computed: a failure, never a pass
            fails.append(f"{n['check']}: {n['item']}: {n['why']}")
        warns += res.get("notes", [])
        return {"findings": res["findings"], **({"monte_carlo": res["monte_carlo"]} if "monte_carlo" in res else {})}

    def drawing(fails, warns):
        from ..sch.sch_drawing_check import MISREAD, check_drawing
        res = check_drawing(str(sch))
        for i in res["issues"]:
            fails.append(f"{i['kind']}: {i['what']}")
        return {"looks_only": bool(res["issues"]) and not any(i["kind"] in MISREAD for i in res["issues"])}

    def board(fails, warns):
        if not has_parts:
            return {"skipped": True, "why": no_board}
        from .cli_tools import PARITY_KINDS, counts, not_reported
        from ..app import load
        from ..output.fab import differences, stale_packages, unsourced_footprints, unsourced_say
        from ..pcb.edge_check import check_edge_connectors
        edge = check_edge_connectors(str(pcb))
        fails += edge["failures"]
        warns += edge["notes"]
        gaps = [f"edge connector {x}" for x in edge["not_checked"]]
        rep = drc.result()
        for v in rep["details"]:
            (fails if counts(v) else warns).append(
                f"{v.get('type')}: {v.get('description')} {'; '.join(map(str, v.get('items', [])))}".strip()
                + (" (an error, excluded in KiCad's DRC)" if v.get("excluded") and v.get("severity") == "error" else ""))
        if rep["unconnected"]:
            fails.append(f"{rep['unconnected']} unrouted connection(s)")
        fps = load(str(pcb))
        differ, read_only = differences(rep, fps, sch)
        if differ:
            fails.append(f"{len(differ)} difference(s) between schematic and PCB: {'; '.join(differ[:6])}" + (f"; and {len(differ) - 6} more, in run_drc's parity_details"
                                                                                                             if len(differ) > 6 else ""))
        if read_only:
            warns.append(f"{len(read_only)} difference(s) between schematic and PCB that change nothing on the board or in the order: {'; '.join(read_only[:3])}")
        if off := not_reported([k for k in rep.get("ignored_by_project", []) if k not in PARITY_KINDS]):
            gaps.append(off)
        if rep.get("schematic_parity_not_checked"):
            gaps.append(f"schematic against PCB: {rep['schematic_parity_not_checked']}")
        from ..pcb.part import spare_pads
        drawn = nets_apart(*parts_and_nets(str(sch)))[0] if sch.exists() else {}
        for fp in sorted(fps.GetFootprints(), key=lambda f: f.GetReference()):
            pins = drawn.get(fp.GetReference(), {}).get("pins", {})
            if spare := spare_pads([p.GetNumber() for p in fp.Pads() if p.IsOnCopperLayer()], pins):
                warns.append(f"{fp.GetReference()}'s footprint {fp.GetFPID().GetLibItemName()} has pad{'s' * (len(spare) > 1)} {', '.join(spare[:6])}{' ...' if len(spare) > 6 else ''}, "
                             f"and its symbol ({len(pins)} pins) has none of that number: joined to nothing. Hold the symbol's pin numbers against the datasheet")
        old = stale_packages(pcb)
        fails += old
        for lib_name, refs in unsourced_footprints(fps, pcb.parent).items():
            fails.append(unsourced_say(lib_name, refs))
        return {"gaps": gaps, "old_packages": old}

    def copper(fails, warns):
        if not has_parts:
            return {"skipped": True, "why": no_board}
        from .copper_check import check_copper_board
        res = check_copper_board(sch, pcb, it, lambda _: stale.result())
        for f in res["findings"]:
            if not f["ok"]:
                fails.append(f"{f['check']}: {f['net']} {f['item']} {f['value']} {f['unit']}, limit {f['limit']} "
                             f"{f['unit']}: {f['formula']}")
        for n in res["needs"]:
            (fails if n["power_path"] else warns).append(f"{n['check']}: {n['net']}: {n['why']}")
        warns += res["warnings"]
        return {"drops": res["drops"], **({} if res["findings"] else {"why": res.get("why") or "no net with a known current: only stale fills were looked for"})}

    from .cli_tools import run_drc
    from .copper_check import stale_zones
    it_raw = raw_intent(it)
    no_board = f"no board with parts on it ({pcb.name})"
    checked = _state(sch, pcb, it)     # before the checks: a file saved while they run is another version
    has_parts = pcb.exists() and "(footprint " in pcb.read_text(encoding="utf-8", errors="replace")
    if has_parts and "pcb" not in skip:
        drc = meanwhile(run_drc, str(pcb), max_items=None)
    if has_parts and "copper" not in skip:
        stale = meanwhile(stale_zones, pcb)
    for name, fn in (("erc", erc), ("voltages", voltages), ("design", design), ("worst_case", worst),
                     ("stress", stress_), ("signals", signals_), ("analog", analog), ("drawing", drawing), ("pcb", board), ("copper", copper)):
        section(name, fn)
    # how a sheet looks does not say whether the board works: told apart, and no part of the whole's verdict
    looks = [f"drawing: {f}" for f in secs["drawing"]["failures"]] if secs["drawing"].pop("looks_only", False) else []
    counts = [n for n in _SECTIONS if n != "drawing" or not looks]
    said = f"The drawing breaks {len(looks)} rule{'s' if len(looks) > 1 else ''} of looks, which this verdict leaves out (looks)." if looks else None

    def whole(of: dict) -> dict:
        got = overall({n: of[n] for n in counts})
        return {**got, "why": " ".join(filter(None, (got.get("why"), said)))} if said else got
    failures = [f"{n}: {f}" for n in counts for f in secs[n]["failures"]]
    blind = sorted({n["part"] for n in stress_res.get("needs", ()) if n.get("rated") and not n.get("gap")})
    res = {**whole(secs), "sections": secs, "failures": elsewhere(failures, "the failures of each of the sections"), **({"looks": looks} if looks else {}),
           "not_checked": elsewhere(unchecked({n: secs[n] for n in _SECTIONS}), "the why of each of the sections"),
           "not_applicable": [f"{n}: {secs[n]['why']}" for n in _SECTIONS if secs[n]["status"] == NO_SUCH_THING],
           "not_looked_at": [n + (f": {', '.join(blind)}" if blind and n == NOT_LOOKED_AT[_NO_VOLTS] else "") for n in NOT_LOOKED_AT]}
    # kept for fab_package, which replaces the old package: that one being old is no fault of the board
    kept = dict(secs)
    if old := secs["pcb"].get("old_packages"):
        left = [f for f in secs["pcb"]["failures"] if f not in old]
        kept["pcb"] = {**verdict(left, secs["pcb"].get("why"), partly=True), "failures": left}
    record = {**whole(kept), "not_checked": res["not_checked"],
              "failures": [f"{n}: {f}" for n in counts for f in kept[n]["failures"]]}
    try:
        (sch.parent / _RECORD).parent.mkdir(exist_ok=True)
        (sch.parent / _RECORD).write_text(json.dumps({"checked": checked, **record}, indent=1), encoding="utf-8")
    except OSError:   # a folder we may not write to: the answer stands, and fab_package says it wasn't run
        pass
    return res
