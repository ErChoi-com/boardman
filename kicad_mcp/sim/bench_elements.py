"""The kinds of element a bench page can hold (button, knob, gauge, scope ...), each described by one small file.

A kind is bench_ui/elements/<kind>.js: a comment with its description as JSON, then the code that draws it. A file
<kind>.json is a variant of another kind with its own name and settings, no code: {"like": "gauge", "props": {...}}.
The user's own go into <project>/bench_elements/, are found by themselves, and one with a known name replaces that kind.

The description: kind, title, group, about, size [columns, rows], least [columns, rows];
bind {slot: {way: in|out|both, takes: [signal types], many: true, optional: true}}, the things it can be joined to;
props {name: {type: number|text|colour|choice|bool, default, label, choices}}, what can be set on it;
whole: "board", "pins" or "usb", for one that shows all of that and is joined to nothing in particular;
grows: true for one that shows more when it is higher; dock: true for one that is read at length: it starts as a tab in the strip at the bottom of the page;
fits {role: points}, how well it suits a thing of the board: bench_suggest takes the kind with the most points.
No Renode, no files but these: the rules on what a layout may say are here, so the page and the tools keep the same ones.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

HERE = Path(__file__).with_name("bench_ui") / "elements"
FOLDER = "bench_elements"           # the user's own kinds, beside the board
NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
HEADER = re.compile(r"\s*/\*\s*element\s*(\{.*?\})\s*\*/", re.S)
COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
MOST_TEXT = 200
PROP_TYPES = ("number", "text", "colour", "choice", "bool")
WAYS = ("in", "out", "both")
WHOLES = (None, "board", "pins", "usb")
SIGNAL_TYPES = ("switch", "level", "number", "text", "screen", "edges", "turn")


def _describe(f: Path) -> dict:
    text = f.read_text(encoding="utf-8-sig")
    if f.suffix == ".js":
        m = HEADER.match(text)
        if not m:
            raise ValueError("it has to start with /* element {...} */, its description")
        text = m[1]
    d = json.loads(text)
    if not isinstance(d, dict):
        raise ValueError("its description is not an object")
    return {**d, "kind": d.get("kind", f.stem)}


def _pair(v, what: str) -> list[int]:
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) and 1 <= x <= 48 for x in v)):
        raise ValueError(f"{what}: [columns, rows], whole numbers from 1")
    return v


def _check(d: dict) -> dict:
    """A kind's description, complete, or ValueError saying what is wrong with it."""
    if not NAME.fullmatch(str(d["kind"])):
        raise ValueError(f"kind {d['kind']!r}: small letters, digits, - and _ only")
    out = {"kind": d["kind"], "title": str(d.get("title") or d["kind"]), "group": str(d.get("group") or "Other"), "about": str(d.get("about") or ""),
           "size": _pair(d.get("size", [4, 4]), "size"), "least": _pair(d.get("least", [2, 2]), "least"),
           "bind": {}, "props": {}, "fits": dict(d.get("fits") or {}), "whole": d.get("whole"), "dock": bool(d.get("dock")), "grows": bool(d.get("grows"))}
    if out["whole"] not in WHOLES:
        raise ValueError("whole is board, pins or usb")
    for slot, b in (d.get("bind") or {}).items():
        takes = b.get("takes") or []
        if b.get("way") not in WAYS or not takes or set(takes) - set(SIGNAL_TYPES):
            raise ValueError(f"bind {slot}: way is one of {', '.join(WAYS)}, takes some of {', '.join(SIGNAL_TYPES)}")
        out["bind"][slot] = {"way": b["way"], "takes": takes, "many": bool(b.get("many")), "optional": bool(b.get("optional")),
                             "label": str(b.get("label") or slot)}
    for name, p in (d.get("props") or {}).items():
        if p.get("type") not in PROP_TYPES:
            raise ValueError(f"props {name}: type is one of {', '.join(PROP_TYPES)}")
        out["props"][name] = {"type": p["type"], "default": p.get("default"), "label": str(p.get("label") or name),
                              **({"choices": [str(c) for c in p["choices"]]} if p["type"] == "choice" else {})}
        value(out["props"][name], p.get("default"), f"props {name}: default")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in out["fits"].values()):
        raise ValueError("fits: {role: points}")
    return out


def value(p: dict, v, what: str):
    """v as a prop of p's type takes it; None (as the signal says, or nothing) always passes."""
    kind = p["type"]
    if v is None:
        return None
    if kind == "number":
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"{what}: a number, got {v!r}")
    elif kind == "bool":
        if not isinstance(v, bool):
            raise ValueError(f"{what}: true or false, got {v!r}")
    elif kind == "colour":
        if not isinstance(v, str) or not COLOUR.fullmatch(v):
            raise ValueError(f"{what}: a colour like #d9480f, got {v!r}")
    elif kind == "choice":
        if v not in p["choices"]:
            raise ValueError(f"{what}: one of {', '.join(p['choices'])}, got {v!r}")
    elif not isinstance(v, str) or len(v) > MOST_TEXT:
        raise ValueError(f"{what}: text of at most {MOST_TEXT} characters")
    return v


class Kinds:
    """Every kind there is: boardman's, then the project's. A file that can't be read is in `wrong`, not in the way."""

    def __init__(self, *folders: Path):
        self.all: dict[str, dict] = {}
        self.code: dict[str, Path] = {}         # kind -> the file that draws it
        self.wrong: list[str] = []
        variants = []
        for folder in (HERE, *folders):
            for f in sorted(folder.glob("*.js*")) if folder.is_dir() else []:
                try:
                    d = _describe(f)
                    if f.suffix == ".json":
                        variants.append((f, d))
                        continue
                    k = _check(d)
                except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
                    self.wrong.append(f"{f.name}: {e}")
                    continue
                self.all[k["kind"]], self.code[k["kind"]] = {**k, "draws": k["kind"]}, f
        for f, d in variants:
            try:
                like = self.all[d["like"]]
                props = {n: dict(p) for n, p in like["props"].items()}
                for n, v in (d.get("props") or {}).items():
                    props[n]["default"] = value(props[n], v, f"props {n}")
                k = _check({**like, "fits": {}, **{x: d[x] for x in ("title", "group", "about", "size", "least", "fits") if x in d}, "kind": d["kind"], "props": props})
                self.all[k["kind"]] = {**k, "draws": like["draws"]}
            except KeyError as e:
                self.wrong.append(f"{f.name}: there is no {e}")
            except (ValueError, TypeError, AttributeError) as e:
                self.wrong.append(f"{f.name}: {e}")

    def get(self, kind: str) -> dict:
        if kind not in self.all:
            raise KeyError(f"no kind of element called {kind!r}; there are {', '.join(sorted(self.all))}")
        return self.all[kind]

    def best(self, role: str) -> str | None:
        """The kind that suits a role best; the first by name of two alike."""
        fit = [(-k["fits"][role], n) for n, k in self.all.items() if k["fits"].get(role, 0) > 0]
        return min(fit)[1] if fit else None
