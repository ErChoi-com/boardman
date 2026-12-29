"""Values a tool decides by when nobody says: a table {name: (default, least, most, what it is and why that)} that the
caller's own values change by name."""
from __future__ import annotations


def chosen(table: dict, given: dict | None, what: str, objects: tuple = ()) -> dict:
    """The table's defaults with given in their place; what names the argument in an error. objects: further names that
    take an object of their own."""
    given = {} if given is None else given
    if not isinstance(given, dict) or set(given) - {*table, *objects}:
        raise ValueError(f"{what} wants an object with some of {sorted([*table, *objects])}")
    out = {k: d for k, (d, *_) in table.items()}
    for k, v in given.items():
        if k in objects:
            if not isinstance(v, dict):
                raise ValueError(f"{what}.{k} wants an object")
        else:
            lo, hi = table[k][1:3]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                raise ValueError(f"{what}.{k} wants a number from {lo:g} to {hi:g}: {table[k][3]}")
        out[k] = v
    return out
