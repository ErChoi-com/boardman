"""Minimal KiCad s-expression helpers.

Reading: parse() turns text into nested lists of str (quoted strings keep no quotes; use Sym for
bare atoms). Editing is done by splicing text so untouched parts of a file keep their formatting.
"""
from __future__ import annotations

import re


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
            if not stack:
                raise ValueError(f"unbalanced ')' at {pos}")
            done = cur
            cur = stack.pop()
            cur.append(done)
        elif m.group(3) is not None:
            cur.append(m.group(3).replace('\\"', '"').replace("\\\\", "\\"))
        else:
            cur.append(Sym(m.group(4)))
    if stack:
        raise ValueError("unbalanced '(': the expression is not closed (a file cut short?)")
    return cur[0] if len(cur) == 1 else cur


_SCAN = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|[()"]', re.S)


def check(text: str, many: bool = False):
    """Raise ValueError unless text is one complete expression (many: any number of them) and nothing
    else. Much faster than parse(), for a check before every write."""
    depth = end = 0
    for m in _SCAN.finditer(text):
        c = m.group()
        if c == "(":
            if depth == 0 and (text[end:m.start()].strip() or end and not many):
                raise ValueError(f"text outside the expression at {end}")
            depth += 1
        elif c == ")":
            depth -= 1
            end = m.end()
            if depth < 0:
                raise ValueError(f"unbalanced ')' at {end}")
        elif c == '"':
            raise ValueError(f"the string starting at {m.start()} is not closed")
    if depth:
        raise ValueError("unbalanced '(': the expression is not closed (a file cut short?)")
    if text[end:].strip() or not end and not many:
        raise ValueError(f"text outside the expression at {end}" if text.strip() else "empty")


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


def block_end(text: str, start: int) -> int:
    """Index just past the s-expression starting at text[start] == '('."""
    depth, i, in_str = 0, start, False
    n = len(text)
    while i < n:
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("Unbalanced s-expression")


def top_level_blocks(text: str, head: str, container_start: int = 0):
    """(start, end) of each direct child '(head ...' of the expression starting at container_start."""
    depth, i, in_str = 0, container_start, False
    n = len(text)
    pat = re.compile(r"\(" + re.escape(head) + r"[\s)]")
    while i < n:
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
            if depth == 2 and pat.match(text, i):
                e = block_end(text, i)
                yield i, e
                i = e
                depth -= 1
                continue
        elif c == ")":
            depth -= 1
            if depth == 0:
                return
        i += 1


def fmt(v: float) -> str:
    v = round(float(v), 4)
    return f"{v:g}" if v != 0 else "0"
