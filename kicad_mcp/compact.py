"""An answer's JSON written shorter, with nothing left out.

What repeats is written once; rows keep their order unless they are a list of complaints (ANY_ORDER). The forms, which the
server's instructions explain to the client:
- like rows: {"same": {what every row has}, "usual": {what a row has unless it says otherwise}, "columns": [...], "rows":
  [[...], ...]}. A null is a field the row hasn't. A last {...} in a row, the column "...", holds the fields that few rows have
  and those that aren't as usual. "at.x" is the x of at. A map's rows are a map: "rows": {"GND": [...], ...}. With a single
  column a row is just its value;
- rows that share values: {"columns": [...], "groups": [{"type": "clearance", "rows": [[...], ...]}, ...]};
- like texts: {"text": "{} crosses {}", "values": [["U1.2", "U3.4"], ...]};
- pairs: {"pairs": {"R1": ["C1", "C2"]}} for [["R1", "C1"], ["R1", "C2"]];
- a number without the noise of its last digits: to the nanometre in mm, and to six digits below 1.
"""
from __future__ import annotations

import json
import re

MIN_ROWS = 3
WORTH = 0.9                     # a form is used when it takes at most this share of the plain one
EXTRA = "..."                   # the column of a row's rare fields, a dict
ANY_ORDER = {"failures", "warnings", "errors", "failed", "issues", "details", "problems", "violations", "needs", "unchecked",
             "not_checked", "findings"}
TELLING = {"type", "kind", "severity", "status", "verdict", "result", "level", "passed", "ok", "error", "excluded", "ref", "net"}  # never "usual"
_WORD = re.compile(r"[\w.\-+/:#%°µΩ]+|\s+|[^\w\s]")
_IS_WORD = re.compile(r"[\w.\-+/:#%°µΩ]+\Z")
_NUMBER = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d*[1-9])?\Z")


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def size(value) -> int:
    return len(dumps(value))


def number(x: float):
    """x without the digits that are only noise."""
    if x != x or x in (float("inf"), float("-inf")):
        return x
    x = round(x, 6) if abs(x) >= 1 else float(f"{x:.6g}")
    return int(x) if x == int(x) and abs(x) < 1e15 else x


def compact(node, key: str = ""):
    """The JSON value `node`, found under `key`, in the shortest of the forms above."""
    if isinstance(node, float):
        return number(node)
    if isinstance(node, dict):
        out = {k: compact(v, k) for k, v in node.items()}
        if len(out) > MIN_ROWS and all(isinstance(v, dict) for v in out.values()):
            return _shortest(out, _tables(list(out.values()), False, list(out)))
        return out
    if not isinstance(node, list):
        return node
    rows = [compact(v) for v in node]
    more = rows[-1:] if rows and isinstance(rows[-1], str) and isinstance(rows[0], dict) else []      # "+3 more"
    body = rows[:len(rows) - len(more)]
    if len(body) >= MIN_ROWS:
        if all(isinstance(r, dict) for r in body):
            tables = _tables(body, key in ANY_ORDER)
            return _shortest(rows, [{**t, "more": more[0]} for t in tables] if more else tables)
        if all(isinstance(r, str) for r in body):
            return _shortest(rows, [_texts(body, key in ANY_ORDER)])
        if all(isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) for x in r) for r in body):
            return _shortest(rows, _pairs(body))
    return rows


def _shortest(plain, others: list):
    best = min(others, key=size, default=plain)
    return best if size(best) <= WORTH * size(plain) else plain


# ----------------------------------------------------------------------------- rows
def _flat(rows: list) -> list:
    """Rows with the small dicts that all of them have at one key written as fields: at: {x, y} -> at.x, at.y."""
    for k in list(rows[0]):
        first = rows[0][k]
        if isinstance(first, dict) and 0 < len(first) <= 6 and not any("." in str(f) or isinstance(v, (dict, list)) for f, v in first.items()) \
                and all(isinstance(r.get(k), dict) and r[k].keys() == first.keys() for r in rows):
            rows = [{n: v for f, x in r.items() for n, v in ([(f"{k}.{i}", y) for i, y in x.items()] if f == k else [(f, x)])} for r in rows]
    return rows


def _cells(rows: list, columns: list, rare: set, same: dict, names: list | None):
    out = []
    flat = len(columns) == 1 and not rare and not any(isinstance(r.get(columns[0]), (list, dict)) for r in rows)
    for r in rows:
        cells = [r.get(c) for c in columns]
        if extra := {k: r.get(k) for k in [*r, *same] if k in rare and (k in r if k not in same else dumps(r.get(k)) != dumps(same[k]))}:
            cells.append(extra)
        out.append(cells[0] if flat else cells)
    return out if names is None else dict(zip(names, out))


def _usual(texts: list, name: str) -> int | None:
    """The row whose value stands for the whole column: all or nearly all rows have it."""
    if name in TELLING and len(set(texts)) > 1:
        return None
    n: dict = {}
    for t in texts:
        n[t] = n.get(t, 0) + 1
    top = max(n, key=n.get)
    others = [t for t in texts if t != top]
    return texts.index(top) if len(others) * (len(name) + 8) + sum(map(len, others)) < 0.4 * n[top] * (len(top) + 1) else None


def _tables(rows: list, any_order: bool, names: list | None = None) -> list:
    """The rows (of a map: the values of `names`) as one table, and as groups by the columns that would save most."""
    if any("." in str(k) for r in rows for k in r):         # would read as a field of a field
        return []
    rows = _flat(rows)
    count, nulls = {}, set()
    for r in rows:
        for k, v in r.items():
            count[k] = count.get(k, 0) + 1
            if v is None:
                nulls.add(k)
    if "rows" in count or EXTRA in count:
        return []
    # a column's null says that the row hasn't the field, so a field with nulls of its own is a column only when all rows have it
    rare = {k for k, n in count.items() if n < len(rows) and (k in nulls or n < len(rows) / 2)}
    columns = [k for k in count if k not in rare]
    text = {k: [dumps(r.get(k)) for r in rows] for k in columns}
    same = {k: rows[i][k] for k in columns if (i := _usual(text[k], k)) is not None and k in rows[i]}
    rare |= {k for k in same if len(set(text[k])) > 1}
    columns = [k for k in columns if k not in same]
    if not columns:                         # rows all alike: something has to stand for each
        if not same:
            return []
        columns = [k := next(iter(same))]
        same.pop(k)
        rare.discard(k)
    head = {n: found for n, found in (("same", {k: v for k, v in same.items() if k not in rare}), ("usual", {k: v for k, v in same.items() if k in rare})) if found}
    tail = [EXTRA] if rare else []
    out = [{**head, "columns": columns + tail, "rows": _cells(rows, columns, rare, same, names)}]

    def saving(k):
        return sum(map(len, text[k])) - sum(map(len, set(text[k])))
    for by in sorted((k for k in columns if len(set(text[k])) <= len(rows) / 2), key=saving, reverse=True)[:3]:
        groups: list = []
        at: dict = {}
        for i, v in enumerate(text[by]):
            if v in at and (any_order or at[v] == len(groups) - 1):
                groups[at[v]].append(i)
            else:
                at[v] = len(groups)
                groups.append([i])
        if len(groups) > len(rows) / 2:
            continue
        shared = [k for k in columns if all(len({text[k][i] for i in g}) == 1 for g in groups)]
        left = [k for k in columns if k not in shared] or [by]
        shared = [k for k in shared if k not in left]
        out.append({**head, "columns": left + tail, "groups": [
            {**{k: rows[g[0]][k] for k in shared if k in rows[g[0]]},
             "rows": _cells([rows[i] for i in g], left, rare, same, names and [names[i] for i in g])} for g in groups]})
    return out


def _pairs(rows: list) -> list:
    firsts: dict = {}
    for a, b in rows:
        if a in firsts and next(reversed(firsts)) != a:
            return []
        firsts.setdefault(a, []).append(b)
    return [{"pairs": firsts}]


# ----------------------------------------------------------------------------- texts
def _value(word: str):
    return json.loads(word) if _NUMBER.match(word) and len(word) < 15 else word


def _texts(texts: list, any_order: bool) -> list:
    """Texts of one pattern as the pattern and what differs."""
    split = [_WORD.findall(t) for t in texts]
    runs: list = []                 # (pattern's key, members)
    at: dict = {}
    for i, words in enumerate(split):
        key = i if "{}" in texts[i] else tuple(w if not _IS_WORD.match(w) else "" for w in words)
        if key in at and (any_order or at[key] == len(runs) - 1):
            runs[at[key]].append(i)
        else:
            at[key] = len(runs)
            runs.append([i])
    out, single = [], []
    for run in runs:
        made = _pattern([split[i] for i in run]) if len(run) > 1 else None
        if made and size(made) < 0.8 * sum(size(texts[i]) + 1 for i in run):
            out.append(made)
        else:
            out += [texts[i] for i in run]
    return _tails(out, any_order)


def _pattern(split: list) -> dict | None:
    differ = [len(set(ws)) > 1 for ws in zip(*split)]
    if not any(differ):             # all the same text
        return {"text": "".join(split[0]), "times": len(split)}
    values = [[_value(w) for w, d in zip(ws, differ) if d] for ws in split]
    return {"text": "".join("{}" if d else w for w, d in zip(split[0], differ)), "values": [v[0] for v in values] if len(values[0]) == 1 else values}


def _tails(items: list, any_order: bool) -> list:
    """The texts left over that end alike, however long the rest of them is: the end once."""
    ends: dict = {}
    out: list = []
    for t in items:
        key = t[-30:] if isinstance(t, str) and len(t) > 60 and "{}" not in t else None
        if key and key in ends and (any_order or out[-1] is ends[key]):
            ends[key].append(t)
        else:
            out.append([t])
            if key:
                ends[key] = out[-1]
    done: list = []
    for g in out:
        if len(g) > 1:
            head, tail = _shared(g), _shared([t[::-1] for t in g])[::-1]
            tail = tail[max(0, len(head) + len(tail) - min(map(len, g))):]
            made = {"text": head + "{}" + tail, "values": [t[len(head):len(t) - len(tail)] for t in g]}
            if size(made) < 0.8 * sum(size(t) + 1 for t in g):
                done.append(made)
                continue
        done += g
    return done


def _shared(texts: list) -> str:
    """What all of them start with, up to the end of a word."""
    a, b = min(texts), max(texts)
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    while n and n < len(a) and not a[n - 1].isspace():
        n -= 1
    return a[:n]
