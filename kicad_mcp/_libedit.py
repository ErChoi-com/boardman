"""Shared helpers for editing library files in place (symbol_editor, footprint_editor).

Edits splice text: only the node that changes is re-written, so the rest of the file keeps KiCad's
own formatting, and an insert followed by a delete of the same node gives back the file byte for
byte. Quoted strings are kept in their escaped (on-disk) form while editing (`QStr`), so a name with
a `\\n` or a quote survives a re-write unchanged.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from . import sexpr as S
from .app import check_not_open
from .kicad import paths

Sym = S.Sym
INDENT = "\t"
PTS_PER_LINE = 6  # (xy ..) atoms KiCad puts on one line inside (pts ...)
_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class QStr(str):
    """A quoted string, held as written in the file (escapes not decoded)."""


def esc(s: str) -> QStr:
    """User text -> QStr in KiCad's escaped form."""
    return QStr(str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
                .replace("\t", "\\t"))


def unesc(s) -> str:
    """QStr (or plain str) -> user text."""
    if not isinstance(s, QStr):
        return str(s)
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m.group(1), m.group(1)), s)


def parse(text: str):
    """Like sexpr.parse, but quoted strings stay escaped (QStr) and bare atoms are S.Sym."""
    stack, cur, pos, n = [], [], 0, len(text)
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
            done, cur = cur, stack.pop()
            cur.append(done)
        elif m.group(3) is not None:
            cur.append(QStr(m.group(3)))
        else:
            cur.append(S.Sym(m.group(4)))
    if stack:
        raise ValueError("unbalanced '(': the expression is not closed")
    return cur[0] if len(cur) == 1 else cur


def atom(v) -> str:
    if isinstance(v, QStr):
        return f'"{v}"'
    if isinstance(v, S.Sym):
        return str(v)
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float)):
        return S.fmt(v)
    return f'"{esc(v)}"'


def dump(node, indent: str = "") -> str:
    """A node in KiCad's layout: atoms after the head, each child list on its own line, (xy ..)
    points side by side inside (pts ..)."""
    if not isinstance(node, list):
        return atom(node)
    atoms = [atom(c) for c in node if not isinstance(c, list)]
    kids = [c for c in node if isinstance(c, list)]
    head = "(" + " ".join(atoms)
    if not kids:
        return head + ")"
    inner = indent + INDENT
    if node and node[0] == "pts" and all(k and k[0] == "xy" for k in kids):
        rows = [" ".join(dump(k) for k in kids[i:i + PTS_PER_LINE]) for i in range(0, len(kids), PTS_PER_LINE)]
        return head + "".join(f"\n{inner}{r}" for r in rows) + f"\n{indent})"
    return head + "".join(f"\n{inner}{dump(k, inner)}" for k in kids) + f"\n{indent})"


# ----------------------------------------------------------------------------- tree helpers
def kids(node, head: str | None = None):
    return [c for c in node if isinstance(c, list) and c and (head is None or c[0] == head)]


def kid(node, head: str):
    r = kids(node, head)
    return r[0] if r else None


def tset(node, head: str, *vals, order: list[str] | None = None):
    """Replace the child (head ...) with (head *vals), or add it (before the first child whose
    head comes later in `order`, else at the end)."""
    new = [S.Sym(head), *vals]
    for i, c in enumerate(node):
        if isinstance(c, list) and c and c[0] == head:
            node[i] = new
            return new
    if order and head in order:
        rank = order.index(head)
        for i, c in enumerate(node):
            if isinstance(c, list) and c and c[0] in order and order.index(c[0]) > rank:
                node.insert(i, new)
                return new
    node.append(new)
    return new


def tdel(node, head: str) -> int:
    before = len(node)
    node[:] = [c for c in node if not (isinstance(c, list) and c and c[0] == head)]
    return before - len(node)


def fnum(v) -> float:
    return float(str(v))


def sym(v) -> S.Sym:
    return S.Sym(S.fmt(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v))


def xy(head: str, x: float, y: float) -> list:
    return [S.Sym(head), sym(x), sym(y)]


# ----------------------------------------------------------------------------- text spans
def children(text: str, start: int) -> list[tuple[int, int, str]]:
    """(start, end, head) of each direct child list of the list opening at text[start]."""
    out, depth, i, n, in_str = [], 0, start, len(text), False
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
            if depth == 2:
                e = S.block_end(text, i)
                m = re.match(r"\(\s*([^\s()\"]+)", text[i:i + 80])
                out.append((i, e, m.group(1) if m else ""))
                i = e
                depth -= 1
                continue
        elif c == ")":
            depth -= 1
            if depth == 0:
                return out
        i += 1
    raise ValueError("Unbalanced s-expression")


def _line_indent(text: str, pos: int) -> str:
    ls = text.rfind("\n", 0, pos) + 1
    m = re.match(r"[ \t]*", text[ls:pos])
    return m.group(0) if m else ""


def child_indent(text: str, start: int) -> str:
    kids_ = children(text, start)
    if kids_:
        return _line_indent(text, kids_[0][0])
    return _line_indent(text, start) + INDENT


def insert_child(text: str, start: int, node, order: list[str] | dict | None = None, anchor: int | None = None) -> str:
    """Insert `node` as a child of the list at text[start]: before the child at index `anchor`,
    or before the first child whose head comes later in `order`, else last. Written as
    '\\n<indent><node>' right after the previous non-blank character, so remove_span undoes it."""
    ks = children(text, start)
    ind = child_indent(text, start)
    at = None
    if anchor is not None and anchor < len(ks):
        at = ks[anchor][0]
    elif order and node[0] in order:
        rk = order if isinstance(order, dict) else {h: i for i, h in enumerate(order)}
        rank = rk[node[0]]
        for s, _e, h in ks:
            if h in rk and rk[h] > rank:
                at = s
                break
    if at is None:
        at = S.block_end(text, start) - 1  # the closing paren
    p = len(text[:at].rstrip())
    return text[:p] + "\n" + ind + dump(node, ind) + text[p:]


def remove_span(text: str, s: int, e: int) -> str:
    p = len(text[:s].rstrip(" \t\r\n"))
    return text[:p] + text[e:]


def replace_span(text: str, s: int, e: int, node) -> str:
    return text[:s] + dump(node, _line_indent(text, s)) + text[e:]


# ----------------------------------------------------------------------------- safety
def _under(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def guard_writable(path: Path) -> Path:
    """Refuse KiCad's installed (stock) libraries and files open in the GUI."""
    for root in (paths.KICAD_SHARE, paths.KICAD_BIN.parent):
        if _under(path, root):
            raise PermissionError(f"{path} is part of KiCad's installed libraries; copy the part into a project "
                                  "library first (copy_library_symbol / copy_library_footprint)")
    check_not_open(path)
    return path


def write(path: Path, text: str):
    """Write text (with \\n line ends) keeping the file's own line ends (CRLF stays CRLF)."""
    parse(text)  # never write something that does not parse
    guard_writable(path)
    crlf = path.exists() and b"\r\n" in path.read_bytes()[:4096]
    path.write_text(text, encoding="utf-8", newline="\r\n" if crlf else "\n")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ----------------------------------------------------------------------------- argument checks
def num(v, what: str, lo: float = -1000.0, hi: float = 1000.0) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TypeError(f"{what} must be a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{what} {v!r} out of range [{lo:g}, {hi:g}]")
    return v


def pair(v, what: str, lo: float = -1000.0, hi: float = 1000.0) -> tuple[float, float]:
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise ValueError(f"{what} must be [x, y], got {v!r}")
    return num(v[0], what, lo, hi), num(v[1], what, lo, hi)


def text(v, what: str, max_len: int = 200, empty: bool = False) -> str:
    if not isinstance(v, str):
        raise TypeError(f"{what} must be a string, got {type(v).__name__}")
    if (not empty and not v.strip()) or len(v) > max_len or _CTRL.search(v):
        raise ValueError(f"Bad {what} {v!r}: 1..{max_len} characters, no control characters")
    return v


def choice(v, what: str, allowed) -> str:
    if v not in allowed:
        raise ValueError(f"{what} must be one of {sorted(allowed)}, got {v!r}")
    return v


def arc_mid(cx: float, cy: float, r: float, a0: float, a1: float) -> tuple[float, float, float, float, float, float]:
    """start, mid, end points of the arc of radius r about (cx, cy) from angle a0 to a1 (degrees,
    counter-clockwise in a Y-up frame)."""
    am = (a0 + a1) / 2
    p = lambda a: (cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
    (sx, sy), (mx, my), (ex, ey) = p(a0), p(am), p(a1)
    return sx, sy, mx, my, ex, ey


def arc_points(s, m, e, steps: int = 64) -> list[tuple[float, float]]:
    """Points along the arc through s, m, e (for bounding boxes)."""
    (x1, y1), (x2, y2), (x3, y3) = s, m, e
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return [s, m, e]
    ux = ((x1 ** 2 + y1 ** 2) * (y2 - y3) + (x2 ** 2 + y2 ** 2) * (y3 - y1) + (x3 ** 2 + y3 ** 2) * (y1 - y2)) / d
    uy = ((x1 ** 2 + y1 ** 2) * (x3 - x2) + (x2 ** 2 + y2 ** 2) * (x1 - x3) + (x3 ** 2 + y3 ** 2) * (x2 - x1)) / d
    r = math.hypot(x1 - ux, y1 - uy)
    a1, a2, a3 = (math.atan2(y - uy, x - ux) for x, y in (s, m, e))
    tau = 2 * math.pi
    sweep = (a3 - a1) % tau
    if (a2 - a1) % tau > sweep:  # the mid point is on the other way round
        sweep -= tau
    return [(ux + r * math.cos(a1 + sweep * k / steps), uy + r * math.sin(a1 + sweep * k / steps))
            for k in range(steps + 1)]
