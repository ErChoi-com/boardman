"""User constraints: a hard filter that runs before any scoring.

A candidate that breaks a constraint is filtered out: it never enters a ranking, a group
combination or the sensitivity check, so no price or rating can make it win. Every filtered part
is reported with the constraint it broke.

Constraints come from config ("constraints": [...], for every line) and from a line's own
"constraints" list. Each is:

    {"attr": "<name>", "<op>": <value>, "types": [...optional part types...], "why": "..."}

op is one of eq, ne, in, not_in, min, max (several ops in one constraint must all hold).
attr is a part attribute (footprint, package, height_mm, voltage_rating ...) or one of the
candidate's own fields:

    _supplier      the supplier's name
    _tier          the supplier's listing tier for this part (e.g. basic / extended)
    _lifecycle     lifecycle state: the first report that is not allowed, else the first
                   report (reports come from the snapshot, then the part's attributes)
    _stock         stock in the snapshot
    _unit_price    unit price at this order's quantity, in the order currency
    _line_cost     cost per board of the line (parts, assembly, listing fee), checked at
                   ranking time, since a shared listing fee depends on the rest of the BOM

A part missing the attribute a constraint reads is filtered out too: an unknown can't be shown
to meet the user's rule.
"""
from __future__ import annotations

from typing import Any

from .config import ConfigError

OPS = ("eq", "ne", "in", "not_in", "min", "max")
COST_ATTRS = ("_line_cost",)


def validate(cons: Any, where: str) -> list[dict]:
    if cons is None:
        return []
    if not isinstance(cons, list):
        raise ConfigError(f"{where}: constraints must be a list")
    for i, c in enumerate(cons):
        if not isinstance(c, dict) or not isinstance(c.get("attr"), str):
            raise ConfigError(f"{where}: constraint {i} needs an 'attr'")
        ops = [k for k in c if k in OPS]
        if not ops:
            raise ConfigError(f"{where}: constraint on '{c['attr']}' has no operator (one of {OPS})")
        for k in ("in", "not_in"):
            if k in c and not isinstance(c[k], list):
                raise ConfigError(f"{where}: '{k}' on '{c['attr']}' takes a list")
        extra = set(c) - set(OPS) - {"attr", "types", "why"}
        if extra:
            raise ConfigError(f"{where}: constraint on '{c['attr']}' has unknown keys {sorted(extra)}")
    return cons


def applies(c: dict, ptype: str) -> bool:
    return not c.get("types") or ptype in c["types"]


def _num(v: Any):
    if isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def broken(c: dict, value: Any) -> str | None:
    """None if value meets the constraint, else a sentence saying why not."""
    a = c["attr"]
    why = f" ({c['why']})" if c.get("why") else ""
    if value is None:
        return f"{a} unknown, so it can't be shown to meet the constraint{why}"
    if "eq" in c and value != c["eq"]:
        return f"{a} is {value!r}, needs {c['eq']!r}{why}"
    if "ne" in c and value == c["ne"]:
        return f"{a} is {value!r}, which is excluded{why}"
    if "in" in c and value not in c["in"]:
        return f"{a} is {value!r}, needs one of {c['in']}{why}"
    if "not_in" in c and value in c["not_in"]:
        return f"{a} is {value!r}, which is excluded{why}"
    for op in ("min", "max"):
        if op in c:
            v, lim = _num(value), _num(c[op])
            if v is None or lim is None:
                return f"{a} is {value!r}, not a number to compare with {op} {c[op]!r}{why}"
            if (op == "min" and v < lim) or (op == "max" and v > lim):
                return f"{a} is {v:g}, needs {'>=' if op == 'min' else '<='} {lim:g}{why}"
    return None
