"""The arrangement of a bench page: which elements, where, joined to what. Edited one step at a time, kept as plain data
in bench.json beside the board, one arrangement for each firmware (by its file name).

    {"boardman_bench": 1, "layouts": {"gamepad": {"elements": [
        {"id": "motor", "kind": "motor", "title": "Rumble", "at": [0, 8, 4, 4], "bind": {"drive": "load:M1"}, "props": {}}]}}}

at: [column, row, columns, rows] on a page COLUMNS wide; phone: the same on a narrow one, PHONE wide, worked out from `at`
until someone moves it there. dock: true: a tab in the strip at the bottom instead, `at` is where it goes when it leaves that. bind: a slot's address (bench_signals), or {"to": address, "label", "colour", "at"}, or a list.
Nothing is written before the first change. An element this version can't read stays in the file and shows why.
"""
from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

from .bench_elements import COLOUR, Kinds, value
from .bench_flow import narrow

FILE, VERSION = "bench.json", 1
COLUMNS, PHONE = 24, 8
MOST_ROWS, MOST_ELEMENTS, MOST_WIRES = 2000, 200, 40
UNDO_KEPT = 100
ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")
KEYS = {"id", "kind", "title", "at", "phone", "dock", "bind", "props"}
WIRE_KEYS = {"to", "label", "colour", "at"}


# ----------------------------------------------------------------------------- places
def overlap(a: list, b: list) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def free_place(taken: list, w: int, h: int, left: int = 0, right: int = COLUMNS) -> list:
    """The highest free place for w x h between two columns, the leftmost of those."""
    for y in range(MOST_ROWS):
        for x in range(left, right - w + 1):
            if not any(overlap([x, y, w, h], t) for t in taken):
                return [x, y, w, h]
    raise ValueError("the page is full")


def push_down(places: dict, first: str) -> None:
    """Make room for `first`: whatever it covers moves down, and what that covers in turn."""
    todo = [first]
    while todo:
        a = places[todo.pop()]
        for k, b in places.items():
            if b is not a and overlap(a, b):
                b[1] = a[1] + a[3]
                todo.append(k)


def on_page(elements: list) -> list:
    """Those that aren't tabs in the strip at the bottom."""
    return [e for e in elements if not e.get("dock")]


def phone_places(elements: list, kinds: Kinds) -> dict:
    """{id: place} on a narrow page: worked out for all (bench_flow), or where someone put them, a new one in what is free."""
    elements = on_page(elements)
    out = {e["id"]: list(e["phone"]) for e in elements if e.get("phone")}
    if not out:
        return narrow(elements, kinds.all, PHONE)
    for e in elements:
        if e["id"] not in out:
            out[e["id"]] = free_place(list(out.values()), min(e["at"][2], PHONE), e["at"][3], 0, PHONE)
    return out


# ----------------------------------------------------------------------------- what an element may be
def _place(v, columns: int, least: list, what: str) -> list:
    if not (isinstance(v, (list, tuple)) and len(v) == 4 and all(isinstance(n, int) and not isinstance(n, bool) for n in v)):
        raise ValueError(f"{what}: [column, row, columns, rows], whole numbers")
    x, y, w, h = v
    lw, lh = min(least[0], columns), least[1]
    if w < lw or h < lh:
        raise ValueError(f"{what}: at least {lw} columns and {lh} rows, got {w} and {h}")
    if x < 0 or y < 0 or x + w > columns or y + h > MOST_ROWS:
        raise ValueError(f"{what}: outside the page, which is {columns} columns wide: {list(v)}")
    return [x, y, w, h]


def _wire(v, what: str):
    if isinstance(v, str):
        v = {"to": v}
    if not isinstance(v, dict) or not isinstance(v.get("to"), str) or set(v) - WIRE_KEYS:
        raise ValueError(f"{what}: an address, or {{to, label, colour, at}}, got {v!r}")
    if len(v["to"]) > 200 or len(str(v.get("label") or "")) > 40:
        raise ValueError(f"{what}: too long")
    if v.get("colour") is not None and not COLOUR.fullmatch(str(v["colour"])):
        raise ValueError(f"{what}: a colour like #d9480f, got {v['colour']!r}")
    if v.get("at") is not None and not (isinstance(v["at"], list) and len(v["at"]) == 2 and all(isinstance(n, int) and 0 <= n < 20 for n in v["at"])):
        raise ValueError(f"{what}: at is [column, row]")
    v = {k: x for k, x in v.items() if x not in (None, "")}
    return v["to"] if set(v) == {"to"} else v


def checked(e: dict, kinds: Kinds) -> dict:
    """The element as it goes into the layout, or an error naming what is wrong with it."""
    if not isinstance(e, dict) or set(e) - KEYS:
        raise ValueError(f"an element has {', '.join(sorted(KEYS))}, got {sorted(e) if isinstance(e, dict) else e!r}")
    ident = str(e.get("id"))
    if not ID.fullmatch(ident):
        raise ValueError(f"id {ident!r}: a letter, then letters, digits, - and _")
    k = kinds.get(e["kind"])
    title = e.get("title")
    if title is not None and (not isinstance(title, str) or len(title) > 80):
        raise ValueError(f"{ident}: title is text of at most 80 characters")
    out = {"id": ident, "kind": e["kind"], "title": k["title"] if title is None else title,
           "at": _place(e["at"], COLUMNS, k["least"], f"{ident}: at"), "bind": {}, "props": {}}
    if e.get("phone") is not None:
        out["phone"] = _place(e["phone"], PHONE, k["least"], f"{ident}: phone")
    if e.get("dock") not in (None, True, False):
        raise ValueError(f"{ident}: dock is true or false")
    if e.get("dock"):
        out["dock"] = True
    for slot, v in (e.get("bind") or {}).items():
        if slot not in k["bind"]:
            raise KeyError(f"{ident}: a {k['kind']} has no {slot!r} to join; it has {', '.join(k['bind']) or 'none'}")
        if v in (None, "", []):
            continue
        many = k["bind"][slot]["many"]
        if isinstance(v, list) != many:
            v = v[0] if isinstance(v, list) and len(v) == 1 else [v] if many else v
        if isinstance(v, list) and len(v) > MOST_WIRES:
            raise ValueError(f"{ident}: at most {MOST_WIRES} in {slot}")
        out["bind"][slot] = [_wire(x, f"{ident}.{slot}") for x in v] if many else _wire(v, f"{ident}.{slot}")
    for name, v in (e.get("props") or {}).items():
        if name not in k["props"]:
            raise KeyError(f"{ident}: a {k['kind']} has no setting {name!r}; it has {', '.join(k['props']) or 'none'}")
        if value(k["props"][name], v, f"{ident}.{name}") is not None:
            out["props"][name] = v
    return out


def addresses(e: dict) -> list[str]:
    """Every address an element is joined to."""
    return [w if isinstance(w, str) else w["to"] for v in e.get("bind", {}).values() for w in (v if isinstance(v, list) else [v])]


# ----------------------------------------------------------------------------- the arrangement
class Layout:
    """The elements of one page. rev goes up with every change; undo and redo cover the tool's changes and the page's alike."""

    def __init__(self, kinds: Kinds, file: Path, name: str):
        self.kinds, self.file, self.name = kinds, Path(file), name
        self.elements: list[dict] = []
        self.unread: dict[str, str] = {}        # id -> why this version can't show it
        self.rev = 0
        self.saved = False                      # whether the file holds this arrangement
        self._undo: list = []
        self._redo: list = []
        self._on_disk = None                    # what the file had when last read or written
        self.reload()

    # -- the file
    def _read(self) -> dict:
        if not self.file.is_file():
            return {}
        try:
            d = json.loads(self.file.read_text(encoding="utf-8-sig"))
            if not isinstance(d, dict) or not isinstance(d.get("layouts"), dict):
                raise ValueError("no layouts in it")
            if type(d.setdefault("boardman_bench", 0)) is not int:
                raise ValueError("boardman_bench is a whole number")
            mine = d["layouts"].get(self.name, {})
            if not isinstance(mine, dict) or not isinstance(mine.get("elements") or [], list):
                raise ValueError('a layout is {"elements": [...]}')
        except ValueError as e:
            raise ValueError(f"{self.file} can't be read, and was left as it is: {e}") from None
        if d["boardman_bench"] > VERSION:
            raise ValueError(f"{self.file} was written by a newer boardman, and was left as it is")
        return d

    def reload(self) -> bool:
        """Take the file's arrangement if it isn't the one last seen there; whether it was taken."""
        found = self._read().get("layouts", {}).get(self.name)
        if found is None or found == self._on_disk:
            return False
        self._on_disk = copy.deepcopy(found)
        self._remember()
        self.elements, self.unread, ids = [], {}, set()
        for i, e in enumerate(found.get("elements") or []):
            if not isinstance(e, dict):
                continue
            e = copy.deepcopy(e)
            if not (isinstance(e.get("id"), str) and ID.fullmatch(e["id"])) or e["id"] in ids:
                e["id"] = self._new_id("element", ids)
            ids.add(e["id"])
            try:
                self.elements.append(checked(e, self.kinds))
            except (KeyError, ValueError, TypeError, AttributeError) as err:     # by hand, anything can be in there
                self.unread[e["id"]] = ("something in it doesn't have the form it should" if isinstance(err, (TypeError, AttributeError)) else
                                        f"it has no {err}" if isinstance(err, KeyError) and err.args[0] in KEYS else str(err.args[0]))
                at = e.get("at")
                if not (isinstance(at, list) and len(at) == 4 and all(isinstance(n, int) and n >= 0 for n in at) and at[0] + at[2] <= COLUMNS and min(at[2:]) > 0):
                    at = free_place([x["at"] for x in on_page(self.elements)], 4, 3)
                self.elements.append({**e, "at": at})
        self.rev += 1
        self.saved = True
        return True

    def save(self):
        d = self._read() or {"boardman_bench": VERSION, "layouts": {}}
        d["boardman_bench"] = VERSION
        d["layouts"][self.name] = mine = {"elements": self.elements}
        text = json.dumps(d, indent=1, ensure_ascii=False) + "\n"
        text = re.sub(r"\[\s+((?:-?\d+,\s+)*-?\d+)\s+\]", lambda m: "[" + re.sub(r"\s+", " ", m[1]) + "]", text)      # a place on one line
        tmp = self.file.with_name(f"{self.file.name}.{os.getpid()}.part")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.file)
        self._on_disk, self.saved = copy.deepcopy(mine), True

    # -- changes
    def _remember(self):
        self._undo.append((copy.deepcopy(self.elements), dict(self.unread)))
        del self._undo[:-UNDO_KEPT]
        self._redo.clear()

    def _new_id(self, kind: str, taken=()) -> str:
        have = {e["id"] for e in self.elements} | set(taken)
        return next(i for n in range(1, 10_000) if (i := f"{kind}{n}") not in have)

    def _find(self, ident: str) -> int:
        for i, e in enumerate(self.elements):
            if e["id"] == ident:
                return i
        raise KeyError(f"no element {ident!r}; there are {', '.join(e['id'] for e in self.elements) or 'none'}")

    def fill(self, elements: list[dict], asked: bool = True):
        """Start from these (the suggested ones). The file is only written when it has an arrangement already. Not asked for by
        anyone: only where nobody has arranged anything."""
        self.reload()                       # someone else's newer arrangement too stays there to undo to
        if self.saved and not asked:
            return
        if self.elements:
            self._remember()
        self.elements, self.unread = [], {}
        for e in elements:
            self.elements.append(checked({"id": self._new_id(e["kind"]), **e}, self.kinds))
        self.rev += 1
        self.saved = False
        if self._on_disk is not None:
            self.save()

    def grow(self, e: dict):
        """One more suggested element, in the first free place, or in place of the one with its id. Only while nothing is saved."""
        have = next((x for x in self.elements if x["id"] == e.get("id")), None)
        e = checked({"id": self._new_id(e["kind"]), "at": free_place([x["at"] for x in on_page(self.elements)], *e.pop("size")), **e, **({"at": have["at"]} if have else {})}, self.kinds)
        if have:
            self.elements[self.elements.index(have)] = e
        else:
            self.elements.append(e)
        self.rev += 1

    def edit(self, steps: list[dict]) -> list[str]:
        """Do the steps, all or none, and save: {add: {kind, ...}}, {change: id, title, at, phone, dock, bind, props}, {remove: id},
        {undo: true}, {redo: true}. bind and props change only what they name; None takes one away. Returns the ids touched."""
        if not isinstance(steps, list) or not steps:
            raise ValueError("give a list of steps: add, change, remove, undo or redo")
        self.reload()
        if len(steps) == 1 and set(steps[0]) & {"undo", "redo"}:
            return self._back("undo" in steps[0])
        before, unread, touched = copy.deepcopy(self.elements), dict(self.unread), []
        try:
            for s in steps:
                touched.append(self._step(s))
        except Exception:
            self.elements, self.unread = before, unread
            raise
        self._undo.append((before, unread))
        del self._undo[:-UNDO_KEPT]
        self._redo.clear()
        self.rev += 1
        self.save()
        return touched

    def _back(self, undo: bool) -> list[str]:
        here, there = (self._undo, self._redo) if undo else (self._redo, self._undo)
        if not here:
            raise ValueError("nothing to undo" if undo else "nothing to redo")
        there.append((copy.deepcopy(self.elements), dict(self.unread)))
        was = {e["id"]: e for e in self.elements}
        self.elements, self.unread = here.pop()
        self.rev += 1
        self.save()
        now = {e["id"]: e for e in self.elements}
        return sorted(i for i in was.keys() | now.keys() if was.get(i) != now.get(i))

    def _step(self, s: dict) -> str:
        if not isinstance(s, dict) or len(set(s) & {"add", "change", "remove"}) != 1:
            raise ValueError(f"one of add, change, remove in each step, got {s!r}")
        if "remove" in s:
            i = self._find(s["remove"])
            self.unread.pop(s["remove"], None)
            del self.elements[i]
            return s["remove"]
        if "add" in s:
            e = dict(s["add"])
            if len(self.elements) >= MOST_ELEMENTS:
                raise ValueError(f"at most {MOST_ELEMENTS} elements on a page")
            k = self.kinds.get(e.get("kind"))
            e.setdefault("id", self._new_id(e["kind"]))
            if any(x["id"] == e["id"] for x in self.elements):
                raise ValueError(f"there is an element {e['id']!r} already")
            if e.get("at") is None:
                e.setdefault("dock", k["dock"])
                e["at"] = free_place([x["at"] for x in on_page(self.elements)], *k["size"])
            elif len(e["at"]) == 2:
                e["at"] = [*e["at"], *k["size"]]
            self.elements.append(checked(e, self.kinds))
            if not self.elements[-1].get("dock"):
                self._settle(e["id"], "at")
            return e["id"]
        ident, i = s["change"], self._find(s["change"])
        if extra := set(s) - KEYS - {"change"} | set(s) & {"id", "kind"}:
            raise ValueError(f"{ident}: title, at, phone, dock, bind and props can change, not {', '.join(sorted(extra))}")
        e = copy.deepcopy(self.elements[i])
        for key in ("bind", "props"):
            if key in s:
                e[key] = {k: v for k, v in {**(e.get(key) or {}), **(s[key] or {})}.items() if v is not None}
        for key in ("title", "at", "phone", "dock"):
            if key in s:
                e[key] = s[key]
        self.elements[i] = checked(e, self.kinds)
        self.unread.pop(ident, None)
        if self.elements[i].get("dock"):
            return ident
        if s.get("dock") is False and "at" not in s:        # out of the strip: where it was, if that is free
            others = [x["at"] for x in on_page(self.elements) if x["id"] != ident]
            if any(overlap(e["at"], t) for t in others):
                self.elements[i]["at"] = free_place(others, *e["at"][2:])
        for key in ("at", "phone"):
            if key in s and s[key] is not None:
                self._settle(ident, key)
        return ident

    def _settle(self, ident: str, key: str):
        if key == "at":
            places = {e["id"]: e["at"] for e in on_page(self.elements)}
        else:                               # once one is moved on a narrow page, all have their place there
            mine = self.elements[self._find(ident)].pop("phone")
            places = {**phone_places(self.elements, self.kinds), ident: mine}
            for e in on_page(self.elements):
                e["phone"] = places[e["id"]]
        push_down(places, ident)

    def page(self) -> list[dict]:
        """The elements with both places, and why one can't be shown."""
        shown = [{"id": e["id"], "kind": str(e.get("kind")), "title": str(e.get("title") or ""), "at": e["at"], "wrong": self.unread[e["id"]]} if e["id"] in self.unread else e
                 for e in self.elements]    # of one that can't be read only its place, whatever else is in it
        narrow = phone_places(shown, self.kinds)
        return [{**e, "phone": narrow.get(e["id"], [0, 0, 1, 1])} for e in shown]
