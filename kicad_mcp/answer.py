"""How much of a tool's answer is sent. One limit for every tool, applied where an answer leaves the server (app._Meta),
so a caller inside the package always gets the whole result.

An answer over the limit is shortened: its long lists, maps and texts are cut, what failed is kept, and `cut` says for each
list how many were shown of how many, with counts by the fields that sort them. The whole answer is kept in a file;
read_answer pages and filters it. A tool that shortens a list itself returns first(...), so that shows up in `cut` as well.
"""
from __future__ import annotations

import atexit
import itertools
import json
import os
import re
import shutil
import tempfile
from collections import Counter, OrderedDict
from pathlib import Path

LIMIT = 12_000                  # characters of one answer: about 4,000 tokens of JSON
FAILED_LIMIT = 4                # what failed may take an answer to this many times the limit
KEPT = 50                       # answers whose whole text is kept
STEPS = [0.6 * 0.72 ** i for i in range(18)]     # share of the limit one list may take, tried from the largest
MIN_CAP = 60
MAP_KEYS = 12                   # a dict of more keys than this, all with values of one kind, is a map: cut like a list
WIDE = 60                       # a dict of more keys than this is a map whatever it holds
GROUPS = 8                      # a field with at most this many different values sorts a list: its counts are given
GROUP_FIELDS = 3
FIRST_GROUPS = ("severity", "status", "type", "kind", "layer", "side")
# lists under these names, and rows that say so of themselves, are what the caller must not miss
FAILED_KEYS = {"error", "errors", "failed", "failures", "blocked_by", "refused", "unrouted"}
FAILED_WORDS = {"error", "fail", "failed", "failure", "refused"}
VERDICT_KEYS = ("severity", "status", "verdict", "result", "level")
_PLAIN_KEY = re.compile(r"[A-Za-z_][\w\-+]*\Z")
_STEP = re.compile(r'\.?([^.\[\]"]+)|\[(\d+)\]|\[("(?:[^"\\]|\\.)*")\]')


def limit_chars() -> int:
    """The limit in force; KICAD_MCP_ANSWER_CHARS changes it (0: none)."""
    try:
        return max(0, int(os.environ.get("KICAD_MCP_ANSWER_CHARS", LIMIT)))
    except ValueError:
        return LIMIT


class First(list):
    """The first rows of a longer list, which remembers all of them."""
    whole: list = []


def first(rows, n: int) -> list:
    """The first n rows of a list for an answer. When there are more, `cut` says so and read_answer has them all."""
    out = First(rows[:n])
    out.whole = list(rows)
    return out


# ----------------------------------------------------------------------------- the whole answers
class Store:
    """The last KEPT whole answers, each a JSON file, until the server stops."""
    def __init__(self):
        self._dir: Path | None = None
        self._files: OrderedDict = OrderedDict()
        self._ids = itertools.count(1)

    def keep(self, text: str) -> str:
        if self._dir is None:
            self._dir = Path(tempfile.mkdtemp(prefix=f"boardman-answers-{os.getpid()}-"))
            atexit.register(self.clear)
        key = f"a{next(self._ids)}"
        path = self._dir / f"{key}.json"
        path.write_text(text, encoding="utf-8")
        self._files[key] = path
        while len(self._files) > KEPT:
            self._files.popitem(last=False)[1].unlink(missing_ok=True)
        return key

    def load(self, key: str):
        path = self._files.get(str(key))
        if path is None or not path.is_file():
            raise KeyError(f"no kept answer {key!r} (the last {KEPT} are kept, until the server stops): call the tool again")
        return json.loads(path.read_text(encoding="utf-8"))

    def clear(self):
        self._files.clear()
        if self._dir:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = None


STORE = Store()


# ----------------------------------------------------------------------------- shortening
def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def key_path(path: str, key) -> str:
    """The path of a member, as read_answer takes it."""
    if isinstance(key, int):
        return f"{path}[{key}]"
    if _PLAIN_KEY.match(key):
        return f"{path}.{key}" if path else key
    return f"{path}[{json.dumps(key, ensure_ascii=False)}]"


def _failed(row) -> bool:
    if not isinstance(row, dict):
        return False
    if row.get("passed") is False or row.get("ok") is False:
        return True
    return any(isinstance(row.get(k), str) and row[k].lower() in FAILED_WORDS for k in VERDICT_KEYS)


def _is_map(d: dict) -> bool:
    return len(d) > WIDE or len(d) > MAP_KEYS and len({type(v) for v in d.values()} - {type(None)}) <= 1


def counts_by(rows: list) -> dict:
    """{field: {value: count}} for the fields that sort these rows into a few groups."""
    if not rows or not all(isinstance(r, dict) for r in rows):
        return {}
    out = {}
    for k in sorted({k for r in rows[:50] for k in r}, key=lambda k: (k not in FIRST_GROUPS, k)):
        values = [r.get(k) for r in rows]
        if all(isinstance(v, (str, bool, type(None))) for v in values):
            n = Counter("none" if v is None else str(v) for v in values)
            if 1 < len(n) <= GROUPS and len(n) < len(rows) / 2:
                out[k] = dict(n.most_common())
                if len(out) == GROUP_FIELDS:
                    break
    return out


class _Cutter:
    """One attempt at an answer in which no list, map or text takes more than `cap` characters, but for what failed."""
    def __init__(self, cap: int, keep_failed: bool, hard: bool = False):
        self.cap, self.keep_failed, self.hard = cap, keep_failed, hard      # hard: even a record's keys and texts
        self.kept_failed = False
        self.cuts: dict = {}            # path ([*] for any row) -> [shown, of, unit]

    def _note(self, path: str, shown: int, of: int, unit: str = "shown"):
        """Several rows may be cut at one path: the longest list stands for them, a text only where no list was cut."""
        was = self.cuts.get(path)
        if was is None or (unit == "shown", of) > (was[2] == "shown", was[1]):
            self.cuts[path] = [shown, of, unit]

    def cut(self, node, cap: int, path: str, keep: bool) -> tuple:
        """(the node, shortened, and its size)"""
        if isinstance(node, str):
            room = max(cap, MIN_CAP if self.hard else 200)
            if len(node) > room and not keep:
                self._note(path, room, len(node), "characters")
                node = f"{node[:room]}... ({len(node) - room} more characters)"
            return node, len(dumps(node))       # as it is sent: a quote or a line break takes two
        if not isinstance(node, (list, dict)):
            return node, len(json.dumps(node))
        if isinstance(node, dict) and (len(node) <= (MAP_KEYS // 2 if self.hard else WIDE) if not path else
                                       not _is_map(node) and not (self.hard and len(node) > MAP_KEYS // 2)):
            return self._record(node, cap, path, keep)
        return self._many(node, cap, path, keep)

    def _record(self, node: dict, cap: int, path: str, keep: bool) -> tuple:
        """A dict whose keys are fields: it keeps every key."""
        out, size = {}, 2
        for k, v in node.items():
            if path:
                room = max(cap // 2, MIN_CAP)
            else:
                room = cap
            out[k], s = self.cut(v, room, key_path(path, k), keep or self.keep_failed and k in FAILED_KEYS)
            size += s + len(k) + 4
        return out, size

    def _many(self, node, cap: int, path: str, keep: bool) -> tuple:
        rows = isinstance(node, list)
        out, size, full = [], 2, False
        for i, (k, v) in enumerate(enumerate(node) if rows else node.items()):
            must = keep or self.keep_failed and (_failed(v) or not rows and k in FAILED_KEYS)
            self.kept_failed |= must
            if full and not must:
                continue
            v, s = self.cut(v, max(cap // 4, MIN_CAP), f"{path}[*]", must)
            s += 1 if rows else len(k) + 4
            if out and size + s > cap and not must:
                full = True
                continue
            out.append(v if rows else (k, v))
            size += s
        if len(out) < len(node):
            self._note(path, len(out), len(node))
            if "[" in path:                     # inside a row: said there too, or the row reads as whole
                more = f"+{len(node) - len(out)} more"
                size += len(more) + 6
                if rows:
                    out.append(more)
                else:
                    out.append((more, "..."))
        return (out if rows else dict(out)), size


def _whole(node):
    """The result with every list that a tool shortened itself whole again."""
    if isinstance(node, First):
        node = node.whole
    if isinstance(node, dict):
        return {k: _whole(v) if isinstance(v, (dict, list, tuple)) else v for k, v in node.items()}
    if isinstance(node, (list, tuple)):
        return [_whole(v) if isinstance(v, (dict, list, tuple)) else v for v in node]
    return node


def _limits_named(node, path: str = "") -> dict:
    """The lists a tool shortened itself: {path: [shown, of, unit]}."""
    out = {}
    if isinstance(node, First) and len(node.whole) > len(node):
        out[path] = [len(node), len(node.whole), "shown"]
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                out.update(_limits_named(v, key_path(path, str(k))))
    elif isinstance(node, (list, tuple)):
        for i, v in enumerate(node):
            if isinstance(v, (dict, list)):
                out.update(_limits_named(v, key_path(path, i)))
    return out


def _shorten(whole, limit: int) -> tuple:
    """(the answer, {path: [shown, of, unit]}, whether something that failed was cut too)"""
    caps = [max(int(limit * share), MIN_CAP) for share in STEPS]
    for cap in caps:
        c = _Cutter(cap, True)
        out, size = c.cut(whole, cap, "", False)
        if size <= limit:
            return out, c.cuts, False
    if c.kept_failed and size <= FAILED_LIMIT * limit:
        return out, c.cuts, False
    lost = c.kept_failed
    for hard in (False, True):
        for cap in caps:
            c = _Cutter(cap, False, hard)
            out, size = c.cut(whole, cap, "", False)
            if size <= limit:
                return out, c.cuts, lost
    return out, c.cuts, lost


def at(whole, path: str):
    """The part of an answer at a path such as 'nets[3].pads' or 'nets["+3V3"]'."""
    node, pos, path = whole, 0, path.strip()
    while pos < len(path):
        m = _STEP.match(path, pos)
        if not m:
            raise ValueError(f"path {path!r}: can't read it from {path[pos:]!r}; like 'nets[3].pads' or 'nets[\"+3V3\"]'")
        pos = m.end()
        key = int(m[2]) if m[2] is not None else json.loads(m[3]) if m[3] is not None else m[1]
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            has = sorted(node) if isinstance(node, dict) else f"{len(node)} rows" if isinstance(node, list) else "no members"
            has = f"{', '.join(has[:20])}{' ...' if len(has) > 20 else ''}" if isinstance(has, list) else has
            raise KeyError(f"path {path!r}: nothing at {key!r}; there: {has}") from None
    return node


def fit(result, limit: int | None = None):
    """The answer to send for a result: the result itself when it is short enough and whole."""
    limit = limit_chars() if limit is None else limit
    named = _limits_named(result)
    text = _json(result)
    if not named and (not limit or len(text) <= limit):
        return result
    sent = json.loads(text)
    whole = json.loads(_json(_whole(result))) if named else sent
    key = STORE.keep(dumps(whole))
    if not limit or len(text) + 700 <= limit:
        return _with_note(sent, named, False, whole, key)
    room = limit - 700                  # for the note, whose size is only known once the cuts are
    for _ in range(4):
        out, cuts, failed_cut = _shorten(sent, max(room, 500))
        for path, (shown, of, unit) in named.items():       # cut again, or not: it is of the tool's whole list
            cuts[path] = [cuts[path][0] if path in cuts else shown, of, unit]
        noted = _with_note(out, cuts, failed_cut, whole, key)
        over = len(dumps(noted)) - limit
        if over <= 0 or len(dumps(out)) > room:     # what failed may take more
            break
        room -= over + 50
    return noted


def _with_note(out, cuts: dict, failed_cut: bool, whole, key: str) -> dict:
    """The answer with its `cut`: verdicts and counts first, then what was left out, then the rows."""
    lists = {}
    for path, (shown, of, unit) in sorted(cuts.items(), key=lambda c: ("[*]" in c[0], c[0]))[:12]:
        lists[path or "items"] = e = {unit: shown, "of": of}
        if "[*]" not in path and isinstance(rows := at(whole, path), list) and (by := counts_by(rows)):
            e["by"] = by
    some = next((p for p in cuts if "[*]" not in p), "")
    note = {"lists": lists, "rest": f"read_answer(id='{key}', path='{some}', offset={cuts[some][0] if some in cuts else 0}); "
                                    "where={field: value} filters, fields=[...] picks"}
    if len(cuts) > 12:
        note["also_cut"] = len(cuts) - 12
    if failed_cut:
        note["warning"] = "errors and failures were cut too: read the rest"
    if not isinstance(out, dict):
        return {"count": len(whole), "cut": note, "items": out}
    short = {k: v for k, v in out.items() if not isinstance(v, (list, dict)) and len(str(v)) <= 300}
    return {**short, "cut": note, **{k: v for k, v in out.items() if k not in short}}


def _json(result) -> str:
    import pydantic_core
    return pydantic_core.to_json(result, fallback=str, inf_nan_mode="constants").decode()


def fit_error(text: str) -> str:
    """An error's text within the limit: its start and its end, which say what and where."""
    limit = limit_chars()
    if not limit or len(text) <= limit:
        return text
    head = limit * 3 // 4
    return f"{text[:head]}\n... ({len(text) - limit} characters left out) ...\n{text[head - limit:]}"


# ----------------------------------------------------------------------------- reading the rest
def _matches(row, where: dict) -> bool:
    for field, want in where.items():
        have = row
        for part in str(field).split("."):
            have = have.get(part) if isinstance(have, dict) else None
        if isinstance(want, dict):
            ops = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
                   "not": lambda a, b: a != b, "has": lambda a, b: str(b).lower() in dumps(a).lower()}
            if set(want) - set(ops):
                raise ValueError(f"where: {field}: {sorted(set(want) - set(ops))} unknown; use {', '.join(ops)}")
            if set(want) == {"not"}:            # a row without the field isn't that value either
                if have == want["not"]:
                    return False
                continue
            if have is None or not all(ops[o](have, v) for o, v in want.items()):
                return False
        elif isinstance(want, list):
            if have not in want:
                return False
        elif have != want:
            return False
    return True


def read(key: str, path: str = "", where: dict | None = None, fields: list | None = None, offset: int = 0,
         limit: int = 50, count_by: str | None = None) -> dict:
    node = at(STORE.load(key), path)
    if offset < 0 or limit < 1:
        raise ValueError("offset must be 0 or more and limit 1 or more")
    if isinstance(node, str) and not where:
        room = limit_chars() or len(node)
        return {"characters": len(node), "offset": offset, "text": node[offset:offset + room - 200],
                **({"next_offset": offset + room - 200} if offset + room - 200 < len(node) else {})}
    if isinstance(node, dict) and _is_map(node):
        node = [{"key": k, **(v if isinstance(v, dict) else {"value": v})} for k, v in node.items()]
    if not isinstance(node, list):
        if where or count_by:
            raise ValueError(f"path {path!r} is one thing, not a list: where and count_by need a list")
        return {"value": {k: node.get(k) for k in fields} if fields and isinstance(node, dict) else node}
    rows = [r for r in node if _matches(r, where)] if where else node
    out = {"of": len(node), **({"matching": len(rows)} if where else {})}
    if count_by:
        n = Counter(dumps(r.get(count_by)) if isinstance(r, dict) else dumps(r) for r in rows)
        out["count_by"] = first([{count_by: json.loads(k), "count": c} for k, c in n.most_common()], limit)
        return out
    page = rows[offset:offset + limit]
    if fields:
        page = [{k: r.get(k) for k in fields} if isinstance(r, dict) else r for r in page]
    room = (limit_chars() or 1 << 62) - 300
    shown, size = [], 0
    for r in page:                      # as many whole rows as fit: a page is never cut inside
        size += len(dumps(r)) + 1
        if shown and size > room:
            break
        shown.append(r)
    out.update(offset=offset, shown=len(shown), items=shown)
    if offset + len(shown) < len(rows):
        out["next_offset"] = offset + len(shown)
    return out
