"""The output voltage of a fixed linear regulator, by what its symbol's description says and by its part number.

Makers write it into the number in a few ways (3.3, 3V3, 33, 330, 3302, the whole volts of a 7805). They contradict each other: -12 is
1.2 V on most low-drop parts and 12 V on a few, so `volts` prefers the description and says when it read the number."""
from __future__ import annotations

import re

_V = r"(-?\d{1,2}(?:\.\d+)?)"
# "Fixed Output 3.3V", "3.3V fixed output", "Vout = 8.0V", "3.3Vout", "1.8V output voltage", "Fixed Vo 1.9V", "fixed 2.7V output"
_SAID = [re.compile(p, re.I) for p in (
    rf"fixed\s+(?:output(?:\s+voltage)?|vo(?:ut)?)\s*(?:of|=|:)?\s*{_V}\s*V\b", rf"fixed\s+{_V}\s*V\s+output",
    rf"\b{_V}\s*V[\s,]+(?:positive\s+|negative\s+)?fixed\s+(?:positive\s+|negative\s+)?(?:output|vo)",
    rf"\bv(?:out|o)\s*[=:]?\s*{_V}\s*V\b", rf"\b{_V}\s*V(?:out\b|\s+output\b)")]
_RANGE = re.compile(r"\d\s*V?\s*(?:-|to|\.\.|~)\s*\d+(?:\.\d+)?\s*V", re.I)
_SERIES_78 = re.compile(r"(?<!\d)3?7([89])(?:[LMNSTR]|HT|DT)?(\d\d)(?!\d)", re.I)       # LM7805, L78M33, MC79L12, UA78L05; 33 is 3.3 V
# volts in a part number, and what its digits are divided by; what is tried first is what can hardly be anything else
_WRITTEN = [(re.compile(p, re.I), by) for p, by in (
    (r"(?<![\d.])(\d{1,2}\.\d{1,2})(?![\d.])", 1),             # AMS1117-3.3
    (r"(\dV\d)(?!\d)", 1),                                      # 3V3
    (r"[-_](\d-\d)(?![\d.])", 1),                               # SPX3819M5-L-3-3
    (r"(?:TPS|TLV)7\d\d(\d\d\d)(?!\d)", 100), (r"(?:TPS|TLV)7\d\d(\d\d)(?!\d)", 10),    # TLV713285, TLV70033
    (r"\d-(\d\d)0\d(?=\D|$)", 10), (r"TPS7A\d\d(\d\d)", 10),   # MCP1700-3302E: 3.3 V, 2 %
    (r"\dP(\d\d\d)(?=[A-Z]|$)", 100),                           # XC6206P332MR: 3.3 V and a code for its tolerance, cut below
    (r"\d[A-Z]*[A-Z-](\d\d\d)(?=[A-Z_]|$)", 100),              # NCP163ASN330T1G
    (r"78LC(\d\d)", 10), (r"-(\d\d)(?=\D|$)", 10),             # AP131-33, RT9013-33GB
    (r"\d[A-Z]*[A-Z](\d\d)(?=[A-Z_]|$)", 10),                   # LD1117S33TR, ME6211C33M5
    (r"HT7\d(\d\d)", 10), (r"\d-(\d)(?=[A-Z_]|$)", 1))]           # HT7333; LT1175-5


def said(description: str) -> float | None:
    """The one fixed output voltage that a description gives, or None: also for two of them, and for an adjustable part."""
    text = re.sub(r"(\d),(\d)", r"\1.\2", str(description or ""))
    if re.search(r"adjust|variable", text, re.I):
        return None
    ranges = [m.span() for m in _RANGE.finditer(text)]
    found = {abs(float(m[1])) for p in _SAID for m in p.finditer(text) if not any(a <= m.start(1) < b for a, b in ranges)}
    return None if len(found) != 1 else -found.pop() if re.search(r"negative|output\s+-\d", text, re.I) else found.pop()


def of_number(name: str) -> float | None:
    """The output voltage in a part number, by the usual ways to write one; None for an adjustable part, or where none is seen."""
    name = str(name or "").split("/")[0].strip().upper()
    if re.search(r"ADJ", name):
        return None
    if m := _SERIES_78.search(name):
        v = 3.3 if m[2] == "33" else float(m[2])
        return (-v if m[1] == "9" else v) if v else None
    for p, by in _WRITTEN:
        if m := p.search(name):
            t = m[1].replace("V", ".").replace("-", ".")
            v = float(t) / by
            if 0.5 <= v <= 30:
                return round(v, 1) if p.pattern.startswith(r"\dP") else v
    return None


def volts(value: str, symbol: str = "", description: str = "") -> tuple[float | None, str]:
    """(the output voltage, where it was read). The description counts where it is this part's: of the symbol the Value names."""
    key = re.compile(r"[^A-Z0-9]")
    v, s = (key.sub("", str(x or "").upper()) for x in (value, symbol))
    short = key.sub("", str(symbol or "").split("_")[0].upper())
    mine = not v or v.startswith(short) or s.startswith(v)
    if mine and (got := said(description)) is not None:
        return got, "its symbol's description"
    for what in (value, symbol):
        if (got := of_number(what)) is not None:
            return got, f"its part number {what}"
    return None, "nothing says it"
