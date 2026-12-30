"""What a caller gave, checked: a number, a text. The error names the argument, what it must be and what it was.
Stdlib only."""
from __future__ import annotations

import math
import re

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_CONTROL_BUT_LINES = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")   # tab and newline may stay


def number(v, what: str, lo: float = -1000.0, hi: float = 1000.0) -> float:
    """v as a float in [lo, hi]. TypeError when it isn't a number."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TypeError(f"{what} must be a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{what} {v!r} out of range [{lo:g}, {hi:g}]")
    return v


def to_number(v, what: str, lo: float = -5000.0, hi: float = 5000.0) -> float:
    """As number, but a text that reads as one ("1.5") will do, and what doesn't is a ValueError."""
    if isinstance(v, bool):
        raise ValueError(f"{what} must be a number, got {v!r}")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number, got {v!r}") from None
    if not math.isfinite(f) or not lo <= f <= hi:
        raise ValueError(f"{what} {v!r} out of range [{lo:g}, {hi:g}]")
    return f


def within(v, what: str, lo: float, hi: float, lo_open: bool = False) -> float:
    """v as a float in [lo, hi], or in (lo, hi] with lo_open. ValueError also when it isn't a number."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v) or v < lo or v > hi or (lo_open and v == lo):
        raise ValueError(f"{what} must be in {'(' if lo_open else '['}{lo:g}, {hi:g}], got {v!r}")
    return v


def finite(v, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{what} must be a finite number, got {v!r}")
    return float(v)


def text(v, what: str, max_len: int = 200, empty: bool = False, lines: bool = False) -> str:
    """v, a text of at most max_len characters. empty: it may be empty; lines: it may hold tabs and new lines."""
    if not isinstance(v, str):
        raise TypeError(f"{what} must be a string, got {type(v).__name__}")
    if (not empty and not v.strip()) or len(v) > max_len or (_CONTROL_BUT_LINES if lines else _CONTROL).search(v):
        raise ValueError(f"Bad {what} {v!r}: 1..{max_len} characters, no control characters")
    return v


def one_line(v, what: str, max_len: int = 200) -> str:
    """v, a text of one line that isn't empty. ValueError also when it isn't a text."""
    if not isinstance(v, str) or not v.strip() or _CONTROL.search(v) or len(v) > max_len:
        raise ValueError(f"{what} must be a non-empty single-line string (max {max_len}), got {v!r}")
    return v
