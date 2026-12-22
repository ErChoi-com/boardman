"""Read the Value written on a resistor, capacitor or inductor: '1M' -> 1e6, '4k7' -> 4700, '100 nF' -> 1e-7.

A schematic's Value is not SPICE text. In SPICE 'M' is milli, a space ends the number and 'F' is femto; on a part
'M' is mega and '10 k' is ten kilohms. SPICE text keeps its own reader (simulate._spice_value); everything that
reads a part's Value comes here. The rules are KiCad's own, from SIM_MODEL::InferSimModel
(eeschema/sim/sim_model.cpp, KiCad 10), which writes the SPICE netlist from the same Values:

- prefixes f p n u m k M G T; 'Meg' is mega too; k, p, n and u also as capitals; either micro sign.
- '10 k', '10kΩ', '10 kohm', '100 nF': spaces and the unit are allowed.
- 4k7, 4R7, 0R47, 2u2: the letter is the decimal point.
- one '.' or ',' is a decimal point, unless exactly three digits follow a ',' ('3,300u' is 3300u; '0,100u' is
  0.1u). With both, the last is the decimal point.

Read here though KiCad does not: R47 and 4k02 (IEC 60062), and a tolerance, rating, size or word after the
value ('10k 1%', '100n 16V X7R'). Refused though KiCad reads them, because the text has two meanings: '10 5'
(KiCad: 105), '4E7' (4.7 or 4e7), a capacitor '104' (KiCad: 104 farad), a capacitor or inductor in kilo or mega.
And 'F' alone on a capacitor is farad here ('1F'), where SPICE would take femto.

Anything else raises ValueError with the reason: a caller reports it, or lists the part as not checked. It never
guesses.
"""
from __future__ import annotations

import re
import unicodedata

_MULT = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
_UNIT = {"R": r"(?:Ω|[Oo][Hh][Mm][Ss]?|OHMS?|R)", "C": r"(?:[Ff](?:arads?)?)", "L": r"(?:[Hh](?:enrys?|enries)?)"}
_ANY_UNIT = "(?:" + "|".join(_UNIT.values()) + ")"
_PREFIX = r"(?:[Mm][Ee][Gg]|[pPnNuUμmkKMGgTt]|f)"
_NUMBER = r"(?:\d{1,3}(?: \d{3})+(?:[.,]\d+)?|[\d.,]*\d[\d.,]*(?:e[+-]?\d+|E[+-]\d+)?)"
_END = r"(?=$|[\s,;/_(±+-])"
_PLAIN = re.compile(rf"({_NUMBER}) ?({_PREFIX}?) ?({_ANY_UNIT}?){_END}")
_RKM = re.compile(rf"(\d*)({_PREFIX}|[RΩ])(\d+)({_ANY_UNIT}?){_END}")
_SIZE = re.compile(r"0075|0100|0201|0402|0603|0805|1008|1206|1210|1218|1806|1808|1812|2010|2220|2225|2512|2816|"
                   r"3216|3225|1005|1608|2012|2520")
_NOTE = re.compile(r"[±+-]?/?-?\d+(?:[.,]\d+)?\s*(?:%|ppm(?:/.*)?|[mkµμ]?V(?:DC|AC|dc|ac)?\d*|m?A|m?W)|\d+/\d+\s*W", re.A)


def _number(s: str) -> float:
    """The digits, with '.' and ',' read as KiCad reads them."""
    exp = re.search(r"[eE][+-]?\d+$", s)
    tail, s = (exp[0], s[:exp.start()]) if exp else ("", s)
    s = s.replace(" ", "")
    marks = [c for c in s if c in ".,"]
    if len(set(marks)) == 2:                       # both: the last is the decimal point
        dec = marks[-1]
        if marks.count(dec) > 1 or not re.fullmatch(rf"\d{{1,3}}(?:[.,]\d{{3}})*{re.escape(dec)}\d*", s):
            raise ValueError
        s = s.replace("," if dec == "." else ".", "").replace(dec, ".")
    elif len(marks) > 1:                           # the same one twice: thousands
        if not re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s):
            raise ValueError
        s = re.sub("[.,]", "", s)
    elif marks == [","]:
        whole, _, frac = s.partition(",")
        s = whole + frac if len(frac) == 3 and whole not in ("", "0") else f"{whole}.{frac}"
    return float(s + tail)


def part_value(text, kind: str = "") -> float:
    """The number a part's Value states, in ohm, farad or henry. kind 'R', 'C' or 'L' (a reference like 'R12'
    works too) refuses another kind's unit and sizes no such part has. ValueError when it can't be read."""
    raw = str(text)
    kind = kind[:1].upper()

    def no(why):
        return ValueError(f"value {raw!r} {why}")
    s = " ".join(unicodedata.normalize("NFKC", raw).replace("Ω", "Ω").split())
    if m := _RKM.match(s):
        whole, prefix, frac, unit = m.groups()
        if prefix in "RΩ":
            prefix, unit = "", unit or "R"
        num = float(f"{whole or 0}.{frac}")
    elif m := _PLAIN.match(s):
        try:
            num = _number(m[1])
        except ValueError:
            raise no("is not a number") from None
        prefix, unit = m[2], m[3]
    else:
        raise no("is not a number with an optional prefix and unit, like 4.7k, 4k7, 100 nF")
    if prefix.lower() == "meg":
        prefix = "M"
    prefix = prefix if prefix in ("m", "M", "") else {"μ": "u", "g": "G", "t": "T"}.get(prefix.lower(), prefix.lower())
    if unit:
        is_a = next(k for k, u in _UNIT.items() if re.fullmatch(u, unit))
        if kind in _UNIT and is_a != kind:
            raise no(f"has the unit of {({'R': 'a resistor', 'C': 'a capacitor', 'L': 'an inductor'})[is_a]}")
    if not (prefix or unit) and re.match(r"/\d+\s*W", s[m.end():]):
        raise no("is a power rating")
    for note in re.split(r"[\s;,/_()]+(?!\d+\s*W)", s[m.end():].strip()):
        note = note.strip()
        if not note or _NOTE.fullmatch(note) or _SIZE.fullmatch(note):
            continue
        if not (prefix or unit) or note[0].isdigit() and (note.isdigit() or _PLAIN.match(note) or _RKM.match(note)):
            raise no(f"can be read more than one way (what is {note!r}?)")
    if kind in ("C", "L"):
        if prefix in ("k", "M", "G", "T"):
            raise no(f"would be {'a capacitor' if kind == 'C' else 'an inductor'} of {num:g} "
                     f"{({'k': 'kilo', 'M': 'mega', 'G': 'giga', 'T': 'tera'})[prefix]}{'farad' if kind == 'C' else 'henry'}")
        if not prefix and not unit and num >= 1:
            raise no("has no prefix or unit: pF, µF, or a three-digit code?")
    return num * _MULT[prefix]


def try_value(info: dict, kind: str = "") -> tuple[float | None, str | None]:
    """(value, None) of a part's info {'value': ...}, or (None, why it can't be read), for a check that lists
    what it did not look at: verdict(failed, why)."""
    try:
        return part_value(info.get("value", ""), kind), None
    except ValueError as e:
        return None, str(e)
