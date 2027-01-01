"""Minimal KiCad s-expression helpers.

Reading: parse() turns text into nested lists of str (quoted strings keep no quotes; use Sym for
bare atoms). Editing is done by splicing text so untouched parts of a file keep their formatting.
"""
from __future__ import annotations

import re
from functools import lru_cache

NEAR = "Near"               # a symbol's and footprint's field: "REF.number" of the pin the part belongs at
GROUND = re.compile(r"^(GND\w*|\w*GND|VSS\w*|0V|EARTH)$", re.I)     # a ground net, by its name


class Sym(str):
    """A bare (unquoted) atom."""


_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)


def parse(text: str):
    stack, cur = [], []
    pos = 0
    n = len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip() == "":
                break
            raise ValueError(f"s-expr parse error at {pos}")
        pos = m.end()
        if m.group(1):
            stack.append(cur)
            cur = []
        elif m.group(2):
            done = cur
            cur = stack.pop()
            cur.append(done)
        elif m.group(3) is not None:
            cur.append(m.group(3).replace('\\"', '"').replace("\\\\", "\\"))
        else:
            cur.append(Sym(m.group(4)))
    return cur[0] if len(cur) == 1 else cur


def copy_tree(node: list) -> list:
    """A copy whose lists are its own; the atoms are strings, which nothing can change."""
    return [copy_tree(c) if isinstance(c, list) else c for c in node]


_parse_block = lru_cache(maxsize=16384)(parse)


@lru_cache(maxsize=8)
def _parse_file(text: str):
    """parse by way of the text's own items, so that after an edit only the item that changed is read again."""
    out, pos = [], text.find("(") + 1
    for s, e in _items(text):
        out += _parse_block(f"({text[pos:s]})") if text[pos:s].strip() else []
        out.append(_parsed(text[s:e]))
        pos = e
    return out + (_parse_block(f"({text[pos:text.rfind(')')]})") if text[pos:text.rfind(")")].strip() else [])


def _parsed(text: str):
    """The tree of a sheet or of its library parts by their items, of anything else as it is."""
    return (_parse_file if text.startswith(("(kicad_sch", "(lib_symbols")) else _parse_block)(text)


def parse_again(text: str):
    """parse for text that comes round again and again, such as each symbol of a sheet being drawn: the same text
    is read once, and each caller gets a tree of its own to change."""
    tree = _parsed(text)
    return copy_tree(tree) if isinstance(tree, list) else tree


def find(node, head: str):
    """Direct children of node whose head atom is `head`."""
    return [c for c in node if isinstance(c, list) and c and c[0] == head]


def first(node, head: str):
    r = find(node, head)
    return r[0] if r else None


def walk(node, head: str):
    """All descendants (depth-first) whose head is `head`."""
    if isinstance(node, list):
        if node and node[0] == head:
            yield node
        for c in node:
            yield from walk(c, head)


def q(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


# a whole string (its brackets don't count), one bracket, or the quote of a string that never ends
_MARK = re.compile(r'"(?:[^"\\]|\\.)*"|["()]', re.S)


def block_end(text: str, start: int) -> int:
    """Index just past the s-expression starting at text[start] == '('."""
    depth = 0
    for m in _MARK.finditer(text, start):
        c = text[m.start()]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return m.end()
        elif m.end() - m.start() == 1:
            break
    raise ValueError("Unbalanced s-expression")


def _spans(text: str, start: int):
    """(start, end) of each direct child list of the expression starting at start."""
    depth, child = 0, 0
    for m in _MARK.finditer(text, start):
        c = text[m.start()]
        if c == "(":
            depth += 1
            if depth == 2:
                child = m.start()
        elif c == ")":
            depth -= 1
            if depth == 1:
                yield child, m.end()
            elif depth == 0:
                return
        elif m.end() - m.start() == 1:
            return


@lru_cache(maxsize=32)      # the sheets of a project, which are gone through for each part that is added
def _items(text: str) -> tuple[tuple[int, int], ...]:
    """_spans of a whole file, which is asked for several times between two edits."""
    return tuple(_spans(text, 0))


def top_level_blocks(text: str, head: str, container_start: int = 0):
    """(start, end) of each direct child '(head ...' of the expression starting at container_start."""
    pat = re.compile(r"\(" + re.escape(head) + r"[\s)]")
    for s, e in _spans(text, container_start) if container_start else _items(text):
        if pat.match(text, s):
            yield s, e


def fmt(v: float) -> str:
    """A length as KiCad writes it: to its own step of 0.0001 mm, however large (153.6698, never 153.67)."""
    return f"{round(float(v), 4) + 0.0:.4f}".rstrip("0").rstrip(".")


_REF_PIN = re.compile(r"([A-Za-z#_]+\d+[A-Za-z]?)\.(.+)", re.S)


def ref_pin(q: str) -> tuple[str, str]:
    """'U1.7' -> ('U1', '7'). A pin's number or name can hold a dot (RM3.1.1, J2.3.3V), and so can a part's name that is none of KiCad's own (1.1V_1.2)."""
    m = _REF_PIN.fullmatch(q)
    return (m[1], m[2]) if m else tuple(q.rsplit(".", 1)) if "." in q else (q, "")


def one_by_one(number: str) -> list[str]:
    """The pads behind a pin number: KiCad 10 writes pins that stand in one place as one, [1,15,38-39]."""
    if not re.fullmatch(r"\[.+\]", number):
        return [number]
    out = []
    for x in number[1:-1].split(","):
        m = re.fullmatch(r"\s*([A-Za-z]*)(\d+)-\1?(\d+)\s*", x)
        out += [f"{m[1]}{k}" for k in range(int(m[2]), int(m[3]) + 1)] if m else [x.strip()]
    return out
