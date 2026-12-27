"""How much of a tool's answer is sent. One limit for every tool, applied where an answer leaves the server (app._Meta),
so a caller inside the package always gets the whole result.

An answer is first written shorter with nothing left out (compact.py). What is still over the limit is shortened: its long
lists, maps and texts are cut, what failed last, and `cut` says for each list how many were shown of how many, with counts by
kind. The whole answer is kept in a file, and read_answer returns the rest of it. A tool that shortens a list itself returns
first(...), so that shows up in `cut` as well; one that gives the same rows twice returns the second as elsewhere(...).
"""
from __future__ import annotations

import atexit
import difflib
import itertools
import json
import os
import re
import shutil
import tempfile
from collections import Counter, OrderedDict
from pathlib import Path

from .compact import compact, dumps

LIMIT = 12_000                  # characters of one answer: about 4,000 tokens of JSON
PLAIN = 1_000                   # an answer this short is sent as it is
CUT_LIMIT = 0.5                 # an answer that can't be whole takes this share of the limit: the caller will filter it anyway
FAILED_LIMIT = 2                # what failed may take a cut answer to this many times its share
ERROR_LIMIT = 4_000             # an error's text
KEPT, KEPT_BYTES = 500, 500e6   # answers whose whole text is kept
SHORTER = 10                    # times that a short form can be shorter than the plain one, at the very most
STEPS = [4 * 0.75 ** i for i in range(25)]       # share of the limit one list may take before it is written compactly
MIN_CAP = 60
CUTS_NAMED = 1_200              # characters for the paths that `cut` names; a list inside a row says itself how many more it has
MAP_KEYS = 12                   # a dict of more keys than this, all with values of one kind, is a map: cut like a list
WIDE = 60                       # a dict of more keys than this is a map whatever it holds
GROUPS = 8                      # a field with at most this many different values sorts a list: its counts are given
GROUP_FIELDS = 3
GROUPED_BY = ("severity", "status", "verdict", "passed", "ok", "type", "kind", "layer", "side")     # by the first of these
# lists under these names, and rows that say so of themselves, are what the caller must not miss
FAILED_KEYS = {"error", "errors", "failed", "failures", "blocked_by", "refused", "unrouted"}
WARNED_KEYS = {"warning", "warnings", "unchecked", "not_checked", "needs", "missing", "skipped", "left_out", "notes", "note"}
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
    """The first rows of a longer list, or its last ones, which remembers all of them."""
    whole: list = []
    left = 0                # where the rows begin that aren't in it


def first(rows, n: int) -> list:
    """The first n rows of a list for an answer. When there are more, `cut` says so and read_answer has them all."""
    out = First(rows[:n])
    out.whole, out.left = list(rows), n
    return out


def last(rows, n: int) -> list:
    """The last n rows, in their order: for what happened, of which the newest matters most."""
    out = First(rows[-n:])
    out.whole = list(rows)
    return out


def near(names, want, n: int = 8) -> str:
    """For an error about a name that isn't there: the names most like it, and of how many; all of them when they are few."""
    names = sorted({str(x) for x in names})
    if len(names) <= 2 * n:
        return ", ".join(names) or "none"
    key = str(want).lower().strip("/")
    like = [x for x in names if key and key in x.lower()] + difflib.get_close_matches(str(want), names, n, 0.5)
    like = list(dict.fromkeys(like))[:n] or names[:n]
    return f"{', '.join(like)} (the most like it of {len(names)})"


class Elsewhere(list):
    """Rows that the same answer also gives at `where`."""
    where = ""


def elsewhere(rows, where: str) -> list:
    """Rows that stand at `where` too: a caller in the package gets the list, an answer only their count and the place."""
    out = Elsewhere(rows)
    out.where = where
    return out


# ----------------------------------------------------------------------------- the whole answers
class Store:
    """The last KEPT whole answers, each a JSON file, until the server stops."""
    def __init__(self):
        self._dir: Path | None = None
        self._files: OrderedDict = OrderedDict()
        self._ids = itertools.count(1)
        self._bytes = 0
        self._last: tuple = ("", None)          # read in pages: the one read last stays parsed

    def keep(self, text: str) -> str:
        if self._dir is None:
            self._dir = Path(tempfile.mkdtemp(prefix=f"boardman-answers-{os.getpid()}-"))
            atexit.register(self.clear)
        key = f"a{next(self._ids)}"
        path = self._dir / f"{key}.json"
        path.write_text(text, encoding="utf-8")
        self._files[key] = path
        self._bytes += path.stat().st_size
        while len(self._files) > KEPT or self._bytes > KEPT_BYTES and len(self._files) > 1:
            old = self._files.popitem(last=False)[1]
            self._bytes -= old.stat().st_size if old.is_file() else 0
            old.unlink(missing_ok=True)
        return key

    def load(self, key: str):
        path = self._files.get(str(key))
        if path is None or not path.is_file():
            raise KeyError(f"no kept answer {key!r} (the last {KEPT} are kept, until the server stops): call the tool again")
        if self._last[0] != str(key):
            self._last = (str(key), json.loads(path.read_text(encoding="utf-8")))
        return self._last[1]

    def clear(self):
        self._files.clear()
        self._bytes, self._last = 0, ("", None)
        if self._dir:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = None


STORE = Store()


# ----------------------------------------------------------------------------- shortening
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
    if rows and all(isinstance(r, str) for r in rows):          # 'wires_cross: the wire from ...'
        kinds = Counter(m[1] if (m := re.match(r"([\w. -]{1,40}): ", r)) else "other" for r in rows)
        top = dict(kinds.most_common(GROUPS))
        if rest := len(rows) - sum(top.values()):       # so that the counts add up
            top["other"] = top.get("other", 0) + rest
        return {"kind": top} if 1 < len(kinds) and kinds["other"] < len(rows) / 2 else {}
    if not rows or not all(isinstance(r, dict) for r in rows):
        return {}
    out = {}
    for k in (k for k in GROUPED_BY if any(k in r for r in rows)):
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
    def __init__(self, cap: int, keep: set, hard: bool = False):
        self.cap, self.keep, self.hard = cap, keep, hard        # hard: even a record's keys and texts
        self.kept_failed = False
        self.cuts: dict = {}            # path ([*] for any row) -> [shown, of, unit, the first one left out, a record's fields left out]

    def _note(self, path: str, shown: int, of: int, unit: str = "shown", next: int | None = None, without=()):
        """Several rows may be cut at one path: the longest list stands for them, a text only where no list was cut."""
        was = self.cuts.get(path)
        if was is None or (unit == "shown", of) > (was[2] == "shown", was[1]):
            self.cuts[path] = [shown, of, unit, shown if next is None else next, list(without)]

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
            out[k], s = self.cut(v, room, key_path(path, k), keep or k in self.keep)
            size += s + len(k) + 4
        return out, size

    def _many(self, node, cap: int, path: str, keep: bool) -> tuple:
        rows = isinstance(node, list)
        fields = not rows and not _is_map(node)         # a record that has to lose fields: they are named
        out, size, full, left = [], 2, False, None       # left: the first row left out
        for i, (k, v) in enumerate(enumerate(node) if rows else node.items()):
            must = keep or bool(self.keep) and (_failed(v) or not rows and k in self.keep)
            self.kept_failed |= must
            if full and not must:
                left = i if left is None else left
                continue
            v, s = self.cut(v, max(cap // 4, MIN_CAP), key_path(path, k) if fields else f"{path}[*]", must)
            s += 1 if rows else len(k) + 4
            if out and size + s > cap and not must:
                full, left = True, i if left is None else left
                continue
            out.append(v if rows else (k, v))
            size += s
        if len(out) < len(node):
            self._note(path, len(out), len(node), next=left, without=[k for k in node if k not in dict(out)] if fields else ())
            if "[" in path:                     # inside a row: said there too, or the row reads as whole
                more = f"+{len(node) - len(out)} more"
                size += len(more) + 6
                if rows:
                    out.append(more)
                else:
                    out.append((more, "..."))
        return (out if rows else dict(out)), size


def _whole(node):
    """The result with every list that a tool shortened itself whole again, and rows given twice only once."""
    if isinstance(node, Elsewhere) and node:
        return {"count": len(node), **counts_by(node), "in": node.where}
    if isinstance(node, First):
        node = node.whole
    if isinstance(node, dict):
        return {k: _whole(v) if isinstance(v, (dict, list, tuple)) else v for k, v in node.items()}
    if isinstance(node, (list, tuple)):
        return [_whole(v) if isinstance(v, (dict, list, tuple)) else v for v in node]
    return node


def _once(node):
    """The result with rows given twice only once."""
    if isinstance(node, Elsewhere) and node:
        return {"count": len(node), **counts_by(node), "in": node.where}
    if isinstance(node, dict):
        return {k: _once(v) if isinstance(v, (dict, list)) else v for k, v in node.items()}
    if type(node) is list:
        return [_once(v) if isinstance(v, (dict, list)) else v for v in node]
    return node


def _limits_named(node, path: str = "") -> dict:
    """The lists a tool shortened itself: {path: [shown, of, unit]}."""
    out = {}
    if isinstance(node, First) and len(node.whole) > len(node):
        out[path] = [len(node), len(node.whole), "shown", node.left, []]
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
    """(the answer, {path: [shown, of, unit, next]}, whether something that failed was cut too)"""
    caps = [max(int(limit * share), MIN_CAP) for share in STEPS]

    def attempt(cap, keep, hard):
        c = _Cutter(cap, keep, hard)
        out, plain = c.cut(whole, cap, "", False)
        if plain > SHORTER * limit:             # no form makes that short enough
            return out, plain, c
        out = compact(out)
        return out, len(dumps(out)), c
    failed = False
    # what failed and warned is kept whole while that fits, then what failed, then nothing is spared
    for keep, hard in ((FAILED_KEYS | WARNED_KEYS, False), (FAILED_KEYS, False), (set(), False), (set(), True)):
        least = attempt(caps[-1], keep, hard)
        failed |= least[2].kept_failed and keep == FAILED_KEYS
        room = limit
        if least[1] > limit:
            if keep != FAILED_KEYS or not least[2].kept_failed or least[1] > FAILED_LIMIT * limit:
                continue
            room = min(least[1] + limit // 4, FAILED_LIMIT * limit)      # what failed, and a little of the rest
        best, lo, hi = least, 0, len(caps) - 1
        while lo < hi:                          # the largest share that fits
            mid = (lo + hi) // 2
            if (now := attempt(caps[mid], keep, hard))[1] <= room:
                best, hi = now, mid
            else:
                lo = mid + 1
        return best[0], best[2].cuts, failed and not keep
    return compact(least[0]), least[2].cuts, failed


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
    """The answer to send for a result: as it is when short, compact when that fits, else shortened."""
    limit = limit_chars() if limit is None else limit
    named = _limits_named(result)
    text = _json(_once(result))
    if not named and (not limit or len(text) <= min(PLAIN, limit)):
        return json.loads(text) if isinstance(result, (dict, list)) else result
    sent = json.loads(text)
    if not named and len(text) <= SHORTER * limit and len(dumps(short := compact(sent))) <= limit:
        return short
    whole = json.loads(_json(_whole(result))) if named else sent
    key = STORE.keep(dumps(whole))
    if named and (not limit or len(text) <= SHORTER * limit):
        noted = _with_note(compact(sent) if limit else sent, named, False, whole, key)
        if not limit or len(dumps(noted)) <= limit:
            return noted
    limit = int(limit * CUT_LIMIT)
    room = limit - 300                  # for the note, whose size is only known once the cuts are
    for _ in range(4):
        out, cuts, failed_cut = _shorten(sent, max(room, 500))
        for path, (shown, of, unit, following, _) in named.items():    # cut again, or not: it is of the tool's whole list
            cuts[path] = [cuts[path][0], of, unit, min(following, cuts[path][3]), []] if path in cuts else [shown, of, unit, following, []]
        noted = _with_note(out, cuts, failed_cut, whole, key)
        over = len(dumps(noted)) - limit
        if over <= 0 or len(dumps(out)) > room:     # what failed may take more
            break
        room -= over + 50
    return noted


def _with_note(out, cuts: dict, failed_cut: bool, whole, key: str) -> dict:
    """The answer with its `cut`: verdicts and counts first, then what was left out, then the rows."""
    lists = {}
    told = [v for v in out.values() if isinstance(v, dict)] if isinstance(out, dict) else []      # counts the tool gives itself
    for path, (shown, of, unit, following, without) in sorted(cuts.items(), key=lambda c: ("[*]" in c[0], "[" in c[0], c[0])):
        if len(dumps(lists)) > CUTS_NAMED:
            break
        said = f"{shown} of {of}" + (" characters" if unit == "characters" else "")
        rows = at(whole, path) if "[*]" not in path else None
        by = {k: n for k, n in counts_by(rows).items() if n not in told} if isinstance(rows, list) else {}
        more = {**({"without": without} if without else {"next": following} if following != shown else {}), **({"by": by} if by else {})}
        lists[path or "items"] = {"shown": said, **more} if more else said
    some = max((p for p in cuts if "[*]" not in p), key=lambda p: (cuts[p][2] == "shown", cuts[p][1] - cuts[p][0]), default="")
    note = {"rest": f"read_answer(id='{key}', path='{some}', offset={cuts[some][3] if some in cuts else 0})", "shown": lists}
    if len(cuts) > len(lists):
        note["also_cut"] = f"{len(cuts) - len(lists)} more: there it says how many"
    if failed_cut:
        note["warning"] = "errors and failures were cut too: read the rest"
    if not isinstance(whole, dict):
        return {"count": len(whole), "cut": note, "items": out}
    short = {k: v for k, v in out.items() if not isinstance(v, (list, dict)) and len(str(v)) <= 300}
    return {**short, "cut": note, **{k: v for k, v in out.items() if k not in short}}


def _json(result) -> str:
    import pydantic_core
    return pydantic_core.to_json(result, fallback=str, inf_nan_mode="constants").decode()


def fit_error(text: str) -> str:
    """An error's text within the limit: its start and its end, which say what and where. The whole of it is kept."""
    limit = min(limit_chars(), ERROR_LIMIT)
    if not limit or len(text) <= limit:
        return text
    head = limit * 3 // 4
    key = STORE.keep(dumps(text))
    return f"{text[:head]}\n... ({len(text) - limit} characters left out: read_answer(id='{key}') has them) ...\n{text[head - limit:]}"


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
         limit: int = 1000, count_by: str | None = None) -> dict:
    node = at(STORE.load(key), path)
    if offset < 0 or limit < 1:
        raise ValueError("offset must be 0 or more and limit 1 or more")
    if isinstance(node, str) and not where:
        room = limit_chars() or len(node)
        return {"characters": len(node), "offset": offset, "text": node[offset:offset + room - 200],
                **({"next_offset": offset + room - 200} if offset + room - 200 < len(node) else {})}
    room = (limit_chars() or 1 << 62) - 300
    # a dict is read as rows when it is a map, and when it is too long to be read at once
    is_map = isinstance(node, dict) and (_is_map(node) or len(dumps(node)) > room and len(dumps(compact(node))) > room)
    if is_map:
        spread = all(isinstance(v, dict) and not v.keys() & {"key", "value"} for v in node.values())
        node = [{"key": k, **(v if spread else {"value": v})} for k, v in node.items()]
    if not isinstance(node, list):
        if where or count_by:
            raise ValueError(f"path {path!r} is one thing, not a list: where and count_by need a list")
        return {"value": {k: node.get(k) for k in fields} if fields and isinstance(node, dict) else node}
    rows = [r for r in node if _matches(r, where)] if where else node
    out = {"of": len(node), **({"map": True} if is_map else {}), **({"matching": len(rows)} if where else {})}
    if count_by:
        n = Counter(dumps(r.get(count_by)) if isinstance(r, dict) else dumps(r) for r in rows)
        out["count_by"] = first([{count_by: json.loads(k), "count": c} for k, c in n.most_common()], limit)
        return out
    page = rows[offset:offset + limit]
    if fields:
        page = [{k: r.get(k) for k in fields} if isinstance(r, dict) else r for r in page]
    shown, size = [], 0
    for r in page:                      # as many whole rows as fit: a page is never cut inside
        size += len(dumps(r)) + 1
        if shown and size > 6 * room:   # far more than compact can make up for
            break
        shown.append(r)
    while len(shown) > 1 and (size := len(dumps(compact(shown)))) > room:
        shown = shown[:min(len(shown) - 1, max(1, int(len(shown) * room / size)))]
    out.update(offset=offset, shown=len(shown), items=shown)
    if offset + len(shown) < len(rows):
        out["next_offset"] = offset + len(shown)
    return out
