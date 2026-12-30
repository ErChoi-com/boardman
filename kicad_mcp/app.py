"""Shared MCP instance, paths and pcbnew helpers."""
from __future__ import annotations

import asyncio
import functools
import json
import os
import re
import shutil
import sys
import subprocess
import threading
import time
import weakref
from collections import OrderedDict
from pathlib import Path

import wx  # noqa: E402  (before pcbnew: its first wx log must not become a dialog)

# No window here: a wx log message (KiCad saying it substituted a missing font) would open a modal
# dialog that nobody sees, and pcbnew.LoadBoard would wait on it forever. Send the log to stderr.
wx.Log.SetActiveTarget(wx.LogStderr())

import pcbnew  # noqa: E402

# The same for KiCad's assertions (a via asked for its width without a layer): on Windows each opened a dialog, and the
# server stood still until somebody closed it. KiCad goes on after one either way.
wx.DisableAsserts()

import pydantic_core  # noqa: E402
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from . import answer
from .kicad.files import save_board

# Windows installs keep kicad-cli in ...\KiCad\10.0\bin; elsewhere it is on PATH (/usr/bin on Linux)
_CLI_ON_PATH = shutil.which("kicad-cli") if os.name != "nt" else None
KICAD_BIN = Path(os.environ.get("KICAD_BIN") or (Path(_CLI_ON_PATH).parent if _CLI_ON_PATH
                                                 else r"C:\Program Files\KiCad\10.0\bin"))
KICAD_SHARE = Path(os.environ.get("KICAD_SHARE", KICAD_BIN.parent / "share" / "kicad"))
KICAD_CLI = KICAD_BIN / ("kicad-cli.exe" if os.name == "nt" else "kicad-cli")
FOOTPRINT_DIR = Path(os.environ.get("KICAD_FOOTPRINT_DIR", KICAD_SHARE / "footprints"))
SYMBOL_DIR = Path(os.environ.get("KICAD_SYMBOL_DIR", KICAD_SHARE / "symbols"))
def config_dir(env=os.environ, platform: str = sys.platform) -> Path:
    """KiCad 10's user settings folder (global sym-lib-table / fp-lib-table, kicad_common.json), found
    the way KiCad finds it, so the server and kicad-cli (which inherits our environment) read the same
    one: KICAD_CONFIG_HOME plus the version when set, else the platform's own settings folder."""
    if env.get("KICAD_CONFIG_HOME"):
        base = Path(env["KICAD_CONFIG_HOME"])
    elif platform == "win32":
        base = Path(env.get("APPDATA") or "~") / "kicad"
    elif platform == "darwin":
        base = Path("~/Library/Preferences/kicad")
    else:
        base = Path(env.get("XDG_CONFIG_HOME") or "~/.config") / "kicad"
    return base.expanduser() / "10.0"


def kicad_vars(folder: Path | None = None) -> dict:
    """Path variables set in KiCad's Preferences (kicad_common.json environment.vars)."""
    try:
        common = (folder or KICAD_CONFIG) / "kicad_common.json"
        v = json.loads(common.read_text(encoding="utf-8"))["environment"]["vars"]
        return {str(k): str(x) for k, x in v.items()} if isinstance(v, dict) else {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


KICAD_CONFIG = config_dir()

mcp = FastMCP(
    "kicad",
    instructions=(
        "Drive KiCad 10. All coordinates are millimetres; KiCad's Y axis points DOWN. "
        "Pads are addressed as 'REF.PAD' (e.g. 'R1.2'). File tools edit files on disk: close the "
        "board/schematic in the KiCad GUI first or it will overwrite them. Tools named for a verb (add, set, "
        "list, get, delete, move, connect, check, export...) take a keyword naming what they act on, with its "
        "arguments: add(symbol={...}), list(nets={'board_path': ...}); tool_help('add.symbol') explains one. Several in one call run in turn, "
        "all or none of them where files change: move(footprint=[{...}, {...}]), get(pads=[{...}, {...}], net_info={...}); one that leaves out the "
        "file means the one before it. "
        "Like rows are sent as {same, usual, columns, rows}: `same` holds for every row, `usual` unless the row's last {...} (column \"...\") "
        "says otherwise, null means the row has no such field, a map's rows are a map, groups share the fields beside their rows. Like texts are {text, values}: the "
        "values go in the {}. A long answer is shortened: its `cut` says what is missing, and read_answer returns the rest of every list it names. "
        "The live tool acts on the board open in a running PCB editor. A new board in three calls: "
        "design_from_netlist (parts and nets as text; tool_help shows the format, check_only=True tries it) -> "
        "finish_board (size, placement, routing, ground pours, labels, DRC) -> fab_package. To lay out a board that is there: "
        "placement_guide(board_path) once, then finish_board with your big choices as `constraints`, and again with one of them changed until "
        "it says ok; that takes minutes a call. check(board=...) says "
        "what is wrong with the design itself, check(layout=...) how the layout stands, render(board=...) shows it. By hand, the same flow is "
        "create(project=...) -> add(symbol=...) and connect(label=...) -> sync_pcb_from_schematic -> "
        "set(board_shape=...) -> place(board=...) -> add(zone=...) -> route(board=...) -> fill_zones -> "
        "tidy(silkscreen=...) -> run_drc. "
        "Use pcb_apply / sch_apply to make many edits in one call. To change part of a finished design "
        "(remove a part, move parts into an area, any selective edit), follow the prompts (recipes) of the "
        "same name: checkpoint, smallest change, sync, route(repair=...), check."
    ),
)

_orig_tool = mcp.tool

# ----------------------------------------------------------------------------- tool groups / token budget
# Every tool's description + schema is sent to the client: with 300+ tools that is ~64k tokens. So tools
# are collected first and registered by activate() (end of kicad_mcp/__init__.py) per profile:
#   KICAD_MCP_TOOLS = comma list of groups and/or tool names; "all" (default) or e.g. "design" / "sch,lib".
#   KICAD_MCP_DOCS  = "short" (default: first sentences, full text via tool_help) or "full".
# Groups loaded later at run time with enable_tools (clients that honour tools/list_changed).
GROUP_OF_MODULE = {
    "project": "core", "cli_tools": "core", "sync": "core", "batch": "core", "checkpoints": "core",
    "netlist_design": "core", "finish": "core", "tool_profiles": "meta",
    "schematic": "sch", "schematic_extra": "sch", "hierarchy": "sch", "sch_units_buses": "sch",
    "sch_graphics_variants": "sch", "sch_router": "sch", "sch_power": "sch", "sch_autoplace": "sch",
    "sch_project_more": "sch", "sch_nets": "sch", "sch_tidy": "sch", "style": "sch", "explore_sch": "sch", "redraw": "sch",
    "board": "pcb", "board_shapes": "pcb", "layout": "pcb", "pcb_extra": "pcb", "pcb_more": "pcb",
    "pcb_vias_arcs": "pcb", "pcb_models_stackup": "pcb", "routing": "pcb", "rules": "pcb", "specctra": "pcb",
    "guided_route": "pcb", "place_route": "pcb", "arrange_board": "pcb", "arrange_route": "pcb", "place_board": "pcb", "board_repair": "pcb", "edge_check": "pcb", "diff_pairs": "pcb", "highspeed": "pcb",
    "panelize": "pcb", "explore_pcb": "pcb", "stands": "pcb", "picture": "pcb",
    "live": "live", "live_edit": "live",
    "custom_parts": "lib", "symbol_editor": "lib", "footprint_editor": "lib", "image_convert": "lib", "pcm": "lib",
    "fab": "fab", "exports": "fab", "cost": "fab", "part_ranking": "fab", "gerber_view": "fab", "drawing_sheet": "fab", "circuit_tests": "fab",
    "design_check": "check", "check_voltages": "check", "simulate": "check", "copper_check": "check",
    "signals": "check", "stress": "check", "analog_check": "check", "firmware": "check", "fw_create": "check", "bench_tools": "check", "cosim_tools": "check", "renode_tools": "check", "layout_checks": "check",
    "datasheet_tools": "check", "property_tests": "check", "own_chips": "check", "families": "meta", "calculators": "calc",
    "calculators_more": "calc",
}
LIB_TOOL = re.compile(r"librar|_library_|^copy_library|^validate_symbol|^find_duplicate_symbols")  # lib tools in sch/pcb modules
# the tools a netlist-first design agent needs end to end (profile "design" = core + these)
DESIGN_TOOLS = {
    "board_info", "set_board_shape", "place_board", "layout_rules", "fit_board_outline",
    "tidy_silkscreen", "route_board", "repair_routing", "reconnect_pin", "name_net", "add_zone", "fill_zones",
    "set_net_class", "set_design_rules",
    "check_design", "check_board", "check_layout", "render_3d", "fab_package", "export_fabrication",
    "search_symbols", "search_footprints", "get_symbol_info", "define_diff_pair", "add_mounting_holes",
    "check_edge_connectors", "check_3d_models", "estimate_cost", "lookup_price", "record_price",
}
DESC_MAX_CHARS = 160        # short docs: whole sentences up to this many characters ...
DESC_CORE_MAX_CHARS = 900   # ... more for the core group (design_from_netlist's grammar, the flow tools)
                            # and for families, whose one doc stands for all their kinds
LONG_DOCS = {"simulate", "cosimulate"}      # their texts hold a small language of their own: whole, or it is guessed at
MORE = " [tool_help]"       # marks a cut description
_ALL: dict = {}             # name -> (guarded fn, decorator args, kwargs, group)
_ACTIVE: set = set()
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[])")


def _group(fn, name):
    g = GROUP_OF_MODULE.get(fn.__module__.rsplit(".", 1)[-1], "misc")
    return "lib" if g in ("sch", "pcb") and LIB_TOOL.search(name) else g


def _tool(*args, **kwargs):
    """mcp.tool, plus: a tool that raises drops the cached boards, since it may have changed one
    in memory without saving. Returns the undecorated function so other modules can call it.
    Registration waits for activate()."""
    def deco(fn):
        @functools.wraps(fn)
        def guarded(*a, **kw):
            try:
                return fn(*a, **kw)
            except BaseException:
                if _BATCH["key"] is None:
                    undo()
                raise
        name = kwargs.get("name") or fn.__name__
        _ALL[name] = (guarded, args, kwargs, _group(fn, name))
        if _ACTIVATED[0]:      # defined after activate(): register right away
            _register([name])
        return fn
    return deco


mcp.tool = _tool
_ACTIVATED = [False]


def short_doc(doc: str, limit: int) -> str:
    """Whole sentences of the first paragraph, up to limit characters; MORE appended if cut."""
    text = " ".join((doc or "").split())
    if len(text) <= limit:
        return text
    out = ""
    for s in _SENT.split(text):
        if out and len(out) + 1 + len(s) > limit:
            break
        out = f"{out} {s}".strip()
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0] + "..."
    return out + MORE


def doc_limit(name: str) -> int:
    if name in LONG_DOCS:
        return 4000
    return DESC_CORE_MAX_CHARS if _ALL[name][3] == "core" or name in FAMILIES else DESC_MAX_CHARS


def slim_schema(node):
    """JSON schema minus what pydantic adds for humans: titles, Optional's anyOf [X, null], default null."""
    if isinstance(node, list):
        return [slim_schema(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k == "title" and isinstance(v, str):
            continue
        if k == "default" and v is None or k == "additionalProperties" and v is True:       # both are what is meant without the word
            continue
        out[k] = slim_schema(v) if k != "properties" else {pk: slim_schema(pv) for pk, pv in v.items()}
    alts = out.get("anyOf")
    if isinstance(alts, list):
        rest = [a for a in alts if a != {"type": "null"}]
        if len(rest) == 1 and len(rest) < len(alts):
            del out["anyOf"]
            out.update(rest[0])
        elif rest:
            out["anyOf"] = rest
    return out


def _register(names):
    """Register tools by name; 'family.kind' adds one kind to a family, a bare family name all of them."""
    docs = os.environ.get("KICAD_MCP_DOCS", "short").lower()
    touched = set()
    for n in names:
        fam, _, kind = n.partition(".")
        if fam in FAMILIES:
            _KINDS.setdefault(fam, set()).update([kind] if kind else FAMILIES[fam])
            touched.add(fam)
            n = fam
        if n in _ACTIVE or n not in _ALL:
            continue
        fn, args, kwargs, group = _ALL[n]
        # no output schema: it would send every answer twice, as text and as data
        _orig_tool(*args, **{"structured_output": False, **kwargs})(fn)
        t = mcp._tool_manager.get_tool(n)
        t.fn_metadata = _Meta(t.fn_metadata, n)
        t.parameters = slim_schema(t.parameters)
        if docs != "full":
            t.description = short_doc(t.description, doc_limit(n))
        _ACTIVE.add(n)
    for fam in touched:
        _family_tool(fam)


def select(spec: str) -> list[str]:
    """Profile spec -> tool names ('family.kind' for one kind of a family). Unknown words raise
    ValueError naming them."""
    words = [w.strip().lower() for w in (spec or "all").split(",") if w.strip()]
    groups = sorted({g for *_, g in _ALL.values()})
    kinds = {f"{f}.{k}" for f, ks in FAMILIES.items() for k in ks}
    bad = [w for w in words if w not in ("all", "design", *groups) and w not in _ALL and w not in kinds]
    if bad:
        raise ValueError(f"unknown tool groups/names {bad}; groups: all, design, {', '.join(groups)}")
    out = set()
    for w in words:
        if w == "all":
            out |= {n for n, v in _ALL.items() if v[3] != COMPAT}
        elif w == "design":
            out |= {n for n, v in _ALL.items() if v[3] == "core"}
            out |= {kind_name(n) or n for n in DESIGN_TOOLS & set(_ALL)}
        elif w in groups:
            out |= {n for n, v in _ALL.items() if v[3] == w}
        else:
            out.add(w)
    return sorted(out | {n for n, v in _ALL.items() if v[3] == "meta"})


# ----------------------------------------------------------------------------- tool families
# One registered tool stands for several: family("calc", {"impedance": "calc_impedance", ...}) takes one
# keyword per kind, whose value is that kind's own arguments: calc(impedance={"width_mm": 0.2, ...}).
# Each kind's schema is the member tool's own (same names, types, required fields), and a call is
# validated by the member's own argument model, so errors stay as specific as the member's. Members
# move to the "compat" group: still callable from Python, and as tools when a profile names them.
COMPAT = "compat"
FAMILIES: dict = {}          # family name -> {kind: member tool name}
RETIRED: dict = {}           # family name -> {kind: member}: kinds another one covers; they answer but aren't listed
REPLACED: dict = {}          # tool that another one covers -> what to call now; it answers but isn't listed
ARGUMENTS_NOW: dict = {}     # member tool -> {argument its kind took before: what it is called now}
HINTS: dict = {}             # 'family.kind' -> what a caller would otherwise guess at (families.py)
_KINDS: dict = {}            # family name -> kinds the active profile advertises


def family(name: str, doc: str, kinds: dict, retired: dict | None = None) -> None:
    """Register tool `name` dispatching to the member tools in kinds ({kind: member name}). retired: kinds that still
    answer, for a script or a prompt written before another kind took their job, but cost nothing in the tool list."""
    retired = dict(retired or {})
    missing = [m for m in (*kinds.values(), *retired.values()) if m not in _ALL]
    if missing:
        raise KeyError(f"family {name}: no tools {missing}")
    RETIRED[name] = retired
    group = next((g for m in kinds.values() if (g := _ALL[m][3]) != COMPAT), COMPAT)
    if kinds:                   # a family with retired kinds alone is retired itself
        FAMILIES[name] = dict(kinds)
    for m in (*kinds.values(), *retired.values()):
        fn, a, kw, _ = _ALL[m]
        _ALL[m] = (fn, a, kw, COMPAT)

    def placeholder():          # FastMCP builds no schema from **kw: _family_tool swaps in the real one
        pass

    placeholder.__name__ = name
    placeholder.__doc__ = doc
    _ALL[name] = (placeholder, (), {"name": name}, group)
    if _ACTIVATED[0]:
        _register([name])


def replaced(name: str, now: str) -> None:
    """A tool whose job another one does: it keeps answering, unlisted. now: the call that does its job."""
    fn, a, kw, _ = _ALL[name]
    _ALL[name] = (fn, a, kw, COMPAT)
    REPLACED[name] = now


@functools.lru_cache(maxsize=None)
def _old_names() -> tuple:
    now = {m: f"{f}({k}=...)" for f, ks in FAMILIES.items() for k, m in ks.items() if m != f} | REPLACED
    return now, re.compile(rf"(?<![\w./'\"\\-])({'|'.join(sorted(now, key=len, reverse=True))})(?![\w(/\\-]|\.\w)")


def now_names(text: str) -> str:
    """A text for the caller, with the tools it names called what they are listed as: list_nets -> list(nets=...)."""
    now, pattern = _old_names()
    return pattern.sub(lambda m: now[m[1]], text)


def family_of(member: str) -> str | None:
    """The family a member tool now belongs to, or None."""
    return next((f for f, kinds in FAMILIES.items() if member in kinds.values()), None)


def kind_name(member: str) -> str | None:
    """'family.kind' for a member tool ('add_zone' -> 'add.zone'), or None."""
    f = family_of(member)
    return f and f"{f}.{next(k for k, m in FAMILIES[f].items() if m == member)}"


def family_schema(name: str, kinds=None) -> dict:
    """The input schema family `name` advertises for these kinds (default: all): each kind's
    exact arguments, named by the kind; the family's description explains them all."""
    return {"type": "object", "properties": {
        k: slim_schema(_member_meta(m).arg_model.model_json_schema())
        for k, m in FAMILIES[name].items() if kinds is None or k in kinds}}


def _type_word(s: dict) -> str:
    """A JSON schema's type in a word: 'number', '[[number]]', '{name: string}'."""
    if "anyOf" in s:
        return "|".join(dict.fromkeys(_type_word(a) for a in s["anyOf"]))
    if "enum" in s:
        return "|".join(json.dumps(e) for e in s["enum"])
    t = s.get("type")
    if t == "array":
        return f"[{_type_word(s['items']) if s.get('items') else 'any'}]"
    if t == "object":
        extra = s.get("additionalProperties")
        return f"{{name: {_type_word(extra)}}}" if isinstance(extra, dict) and extra else "object"
    return t if isinstance(t, str) else "any"


def signature(member: str) -> str:
    """'board_path: string, layer: string = "F.Cu", net?: string': a kind's arguments the way a program writes them, a third
    of its JSON schema's length."""
    s = slim_schema(_member_meta(member).arg_model.model_json_schema())
    need = set(s.get("required", []))
    return ", ".join(f"{n}: {_type_word(p)}" if n in need else f"{n}: {_type_word(p)} = {json.dumps(p['default'])}" if "default" in p
                     else f"{n}?: {_type_word(p)}" for n, p in s.get("properties", {}).items())


def family_signatures(name: str, kinds=None) -> dict:
    """The input schema a family is listed with: each kind an object, its description the arguments and, where their names
    don't say it all, what goes into them (HINTS). A call is checked against the member's full schema all the same."""
    out = {}
    for k, m in FAMILIES[name].items():
        if kinds is None or k in kinds:
            text = signature(m) + (f". {HINTS[f'{name}.{k}']}" if f"{name}.{k}" in HINTS else "")
            out[k] = {"type": "object", **({"description": text} if text else {})}
    return {"type": "object", "properties": out}


def _members_of(name: str, kw: dict) -> list:
    """The tools behind family `name` that a call with these keywords runs."""
    kinds = FAMILIES.get(name, {}) | RETIRED[name]
    return [kinds[k] for k in kw if k in kinds and kw[k] is not None]


def call_family(name: str, /, **kw):       # a kind may be called name, too
    """Run family `name` with its kind=arguments keywords, as the MCP tool does: one, or several in turn (several.py)."""
    from . import several
    kinds = FAMILIES.get(name, {}) | RETIRED[name]
    kw = {_meant(name, kinds, k): v for k, v in kw.items()}
    unknown, jobs = sorted(set(kw) - set(kinds)), several.jobs_of(kw)
    if unknown or not jobs:
        listed = sorted(FAMILIES.get(name) or kinds)
        near = [k for k in listed if any(u.rstrip("s") in k or k.rstrip("s") in u for u in unknown)]
        raise ValueError(f"{name}: " + (f"no kind {', '.join(unknown)}; {elsewhere(unknown, near)}. " if unknown else "")
                         + f"Give one or more of {listed}, each with its arguments or a list of them")
    if len(jobs) > 1:
        return several.run(name, kinds, jobs)
    kind, args = jobs[0]
    return _ALL[kinds[kind]][0](**_member_args(kinds[kind], args))


def _meant(name: str, kinds: dict, kind: str) -> str:
    """get(footprint=...) means footprint_properties: a read whose first word only one kind here begins with is that kind. What changes something
    is never guessed at."""
    from .several import PUT_BACK
    begin = [k for k in kinds if k.startswith(f"{kind}_")]
    return begin[0] if kind not in kinds and name not in PUT_BACK and len(begin) == 1 else kind


def elsewhere(kinds: list[str], near: list[str]) -> str:
    """Where a kind is that the family asked for doesn't have: under another verb, or here by a similar name."""
    under = [f"{f}({k}=...)" for k in kinds for f, ks in FAMILIES.items() if k in ks]
    return "; ".join(x for x in (f"did you mean {' or '.join(under)}" if under else "", f"near it here: {', '.join(near)}" if near else "") if x) or "nothing near it"


@functools.lru_cache(maxsize=None)
def _member_meta(member: str):
    from mcp.server.fastmcp.utilities.func_metadata import func_metadata
    return func_metadata(_ALL[member][0])


def _member_args(member: str, args) -> dict:
    if not isinstance(args, dict):
        raise ValueError(f"arguments for {member} must be an object, got {type(args).__name__}")
    meta = _member_meta(member)
    args = _known(member, meta.arg_model, args)
    return meta.arg_model.model_validate(meta.pre_parse_json(args)).model_dump_one_level()


def _known(tool: str, model, args: dict) -> dict:
    """The arguments, under the names they have now. One the tool hasn't got is refused: pydantic would drop it, and a
    misspelt width would be a default width without a word."""
    now = ARGUMENTS_NOW.get(tool, {})
    args = {now.get(k, k): v for k, v in args.items()}
    has = [f.alias or n for n, f in model.model_fields.items()]
    whole = next((k for k in ("footprint", "symbol", "lib_id") if k in has and k not in args), None)
    if whole and {"library", "name"} <= set(args) and not {"library", "name"} & set(has):       # the two halves of 'Library:Name'
        args[whole] = f"{args.pop('library')}:{args.pop('name')}"
    if other := _file_by_another_name(args, has, [f.alias or n for n, f in model.model_fields.items() if f.is_required()]):
        args[other[1]] = args.pop(other[0])
    if wrong := sorted(set(args) - set(has)):
        import difflib
        near = {w: difflib.get_close_matches(w, has, 1) for w in wrong}
        raise ValueError(f"{kind_name(tool) or tool} takes no " + ", ".join(
            repr(w) + (f" (did you mean {n[0]!r}?)" if n else "") for w, n in near.items()) + f"; it takes {', '.join(has) or 'nothing'}")
    return args


# What tools call the design they work on. Which of the names a tool has is no choice of its caller's, so one stands for another as
# long as the kind of file is the one the tool wants (None: any).
THE_FILE = {"board_path": ".kicad_pcb", "schematic_path": ".kicad_sch", "path": None, "project": None}


def _file_by_another_name(args: dict, has: list, required: list) -> tuple | None:
    """(name given, name the tool has) when the caller gave the design's file under the name that another tool has for it, or an id as
    plain `id`, and there is one place only where it can go."""
    open_ = [n for n in required if n not in args]
    for k in set(args) - set(has):
        if k in THE_FILE:
            to = [n for n in open_ if n in THE_FILE and (THE_FILE[n] is None or str(args[k]).lower().endswith(THE_FILE[n]))]
        else:
            to = [n for n in open_ if k == "id" and n.endswith("_id")]
        if len(to) == 1:
            return k, to[0]
    return None


def _family_tool(name: str):
    """Swap the placeholder schema of a family for the real one (_Meta already dispatches it)."""
    full = os.environ.get("KICAD_MCP_SCHEMAS", "short").lower() == "full"
    listed = (family_schema if full else family_signatures)(name, _KINDS.get(name))
    for kind in listed["properties"].values():      # its arguments, or a list of them (several.py)
        kind["type"] = ["object", "array"]
    mcp._tool_manager.get_tool(name).parameters = listed


# ----------------------------------------------------------------------------- long runs
# Tools that may take minutes. They run in a thread, so that the server still answers a ping or a list meanwhile, and tell a client that
# asked for progress how far they are. pcbnew isn't made for two threads: one tool at a time all the same (_ONE).
LONG = {"finish_board", "auto_place", "route_board", "place_and_route", "explore_layouts", "repair_routing", "check_board", "place_board", "check_layout"}
NO_BOARD = {"tool_help", "read_answer"}      # texts and kept answers: they needn't wait for a long tool
TELL_S = 5.0                 # seconds between two reports: often enough for a client that gives up on a silent server
_ONE = threading.Lock()
_SAID: dict = {"text": ""}


def progress(text: str) -> None:
    """What a long tool is at, in a few words, for the next report to the client. Costs nothing where nobody listens."""
    _SAID["text"] = text


async def _tell(ctx, seconds: float) -> None:
    try:
        await ctx.report_progress(round(seconds, 1), None, _SAID["text"] or "working")
    except Exception:  # noqa: BLE001 - no client that listens (a direct call, one that is gone): the work goes on
        pass


async def _aside(tool: str, run):
    """run() in a thread, with a report every TELL_S. A client that gives up leaves the thread to its end, and the next tool waits for it."""
    def work():
        try:
            return run()
        finally:
            _ONE.release()
    if not _ONE.acquire(blocking=False):
        await asyncio.to_thread(_ONE.acquire)
    progress(now_names(tool).partition("(")[0])
    t0, ctx, task = time.time(), mcp.get_context(), asyncio.ensure_future(asyncio.to_thread(work))
    while not (await asyncio.wait({task}, timeout=TELL_S))[0]:
        await _tell(ctx, time.time() - t0)
    return task.result()


async def _here(run, waits: bool = True):
    """run() in place, once no long tool is at work; at once when it touches no board (waits=False)."""
    if not waits:
        return run()
    if not _ONE.acquire(blocking=False):
        await asyncio.to_thread(_ONE.acquire)
    try:
        return run()
    finally:
        _ONE.release()


BRIEF: dict = {}             # tool -> f(result): what a client is sent of it; the whole is kept for read_answer


def _briefly(tool: str, result):
    if tool in BRIEF and isinstance(result, list):      # a picture and what is said of it
        return [_briefly(tool, r) for r in result]
    if tool not in BRIEF or not isinstance(result, dict):
        return result
    out = BRIEF[tool](result)
    left = ", ".join(k for k in result if k not in out)
    return {**out, "more": f"read_answer(id='{answer.STORE.keep(answer._json(answer._whole(result)))}', path=...) has {left}"} if left else out


class _Meta:
    """FastMCP's own metadata for a tool, plus: a family's call goes to call_family, and an answer is one text block of
    compact JSON, no longer than answer.py's limit. FastMCP sends one block per item of a list, which a client that joins
    blocks reads as '{...}\n{...}', not JSON. A list holding a picture (render_3d show=True) keeps its blocks."""
    def __init__(self, base, tool: str):
        self._base, self._tool, self._name = base, tool, tool if tool in RETIRED else None

    def __getattr__(self, attr):
        return getattr(self._base, attr)

    def pre_parse_json(self, a):
        return a if self._name else self._base.pre_parse_json(a)

    async def call_fn_with_arg_validation(self, fn, is_async, arguments, direct):
        try:
            if self._name:
                run, tools = functools.partial(call_family, self._name, **arguments), _members_of(self._name, arguments)
                got = await (_aside(long[0], run) if (long := [t for t in tools if t in LONG]) else _here(run))
                from .several import jobs_of
                return _briefly(tools[0], got) if len(tools) == 1 and len(jobs_of(arguments)) == 1 else got       # of several, each is short already
            arguments = _known(self._tool, self._base.arg_model, arguments)
            if is_async or direct:
                return await self._base.call_fn_with_arg_validation(fn, is_async, arguments, direct)
            args = self._base.arg_model.model_validate(self._base.pre_parse_json(arguments)).model_dump_one_level()
            run = functools.partial(fn, **args)
            return _briefly(self._tool, await (_aside(self._tool, run) if self._tool in LONG else _here(run, self._tool not in NO_BOARD)))
        except Exception as e:
            said = str(e)
            if (now := answer.fit_error(now_names(said))) != said:
                raise ToolError(now) from e
            raise

    def convert_result(self, result):
        from mcp.server.fastmcp.utilities.types import Audio, Image
        from mcp.types import ContentBlock, TextContent
        blocks = (ContentBlock, Image, Audio)
        if isinstance(result, blocks) or result is None:
            return self._base.convert_result(result)
        if isinstance(result, (list, tuple)) and any(isinstance(i, blocks) for i in result):
            return self._base.convert_result([i if isinstance(i, (*blocks, str)) else _text(i) for i in result])
        return [TextContent(type="text", text=_text(result))]


ADVICE = {"fix", "hint", "next", "note", "why", "warning", "how", "advice", "message", "blocked_by"}


def _advice(node, key: str = ""):
    """The result with now_names in what it tells the caller to do. Everything else in it is the design's own text."""
    if isinstance(node, dict):
        return {k: _advice(v, k) if isinstance(v, (str, dict, list)) else v for k, v in node.items()}
    if isinstance(node, list):
        out = [_advice(v, key) if isinstance(v, (str, dict, list)) else v for v in node]
        if isinstance(node, answer.Elsewhere):
            return answer.elsewhere(out, node.where)
        if isinstance(node, answer.First):
            rows = [_advice(v, key) if isinstance(v, (str, dict, list)) else v for v in node.whole]
            return (answer.first if node.left else answer.last)(rows, len(node))
        return out
    return now_names(node) if key in ADVICE and isinstance(node, str) else node


def _text(result) -> str:
    """What a client reads of a result: text as it is, anything else as JSON."""
    out = answer.fit(_advice(result))
    return out if isinstance(out, str) else pydantic_core.to_json(out, fallback=str, inf_nan_mode="constants").decode()


_HIDDEN: dict = {}           # old member name -> its Tool, built on first call, never listed


def _get_tool(name, _orig=mcp._tool_manager.get_tool):
    """Old member names (add_track, list_nets...) still answer calls, unlisted: scripts and prompts
    written before families keep working without costing a token in the tool list."""
    t = _orig(name)
    if t is None and name in _ALL and _ALL[name][3] == COMPAT:
        if name not in _HIDDEN:
            from mcp.server.fastmcp.tools import Tool
            _HIDDEN[name] = Tool.from_function(_ALL[name][0], name=name, structured_output=False)
            _HIDDEN[name].fn_metadata = _Meta(_HIDDEN[name].fn_metadata, name)
        t = _HIDDEN[name]
    return t


mcp._tool_manager.get_tool = _get_tool


def activate(spec: str | None = None) -> int:
    """Register the profile's tools (KICAD_MCP_TOOLS when spec is None). Returns how many are active."""
    _register(select(os.environ.get("KICAD_MCP_TOOLS", "all") if spec is None else spec))
    _ACTIVATED[0] = True
    return len(_ACTIVE)


# ----------------------------------------------------------------------------- units
def mm(v: int) -> float:
    return round(pcbnew.ToMM(v), 4)


MAX_MM = 2000.0  # KiCad stores nanometres in 32-bit ints: about +-2147 mm before it overflows


def iu(v_mm: float, what: str = "coordinate") -> int:
    """mm -> KiCad internal units, refusing values that would overflow (and crash pcbnew)."""
    import math
    v = float(v_mm)
    if not math.isfinite(v) or abs(v) > MAX_MM:
        raise ValueError(f"{what} {v_mm!r} mm is out of range (KiCad's limit is +-{MAX_MM:g} mm)")
    return pcbnew.FromMM(v)


def pt(x_mm: float, y_mm: float):
    return pcbnew.VECTOR2I(iu(x_mm, "x"), iu(y_mm, "y"))


def offset(pos, dx_mm: float, dy_mm: float):
    """pos (internal units) moved by (dx, dy) mm; the resulting position is range-checked too."""
    return pt(mm(pos.x) + float(dx_mm), mm(pos.y) + float(dy_mm))


def angle(deg: float, what: str = "rotation") -> float:
    """A finite angle reduced to [0, 360). pcbnew's own normalisation loops forever on huge values
    (360 is below the float's ulp) and writes an unreadable board for NaN."""
    import math
    try:
        v = float(deg)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number of degrees, got {deg!r}") from None
    if not math.isfinite(v):
        raise ValueError(f"{what} must be a finite number of degrees, got {deg!r}")
    return math.fmod(v, 360.0) % 360.0


def movable(fp):
    """Refuse to move or rotate a locked footprint."""
    if fp.IsLocked():
        raise PermissionError(f"{fp.GetReference()} is locked; unlock it with set_items_locked first")
    return fp


# ----------------------------------------------------------------------------- board io
# Boards stay loaded between calls. An entry is reused only while the board file and its
# .kicad_pro are unchanged on disk (mtime + size), so edits by KiCad, kicad-cli or the zone-fill
# worker force a reload.
_CACHE: "OrderedDict[str, tuple[tuple, object]]" = OrderedDict()
_CACHE_MAX = 4
# board as spelled -> [its .kicad_pro's stamp when pcbnew last read or wrote it, weak boards...]
_PROJECTS: dict[str, list] = {}
_BATCH: dict = {"key": None, "board": None, "dirty": False}


def _ckey(p: Path) -> str:
    return os.path.normcase(str(p.resolve()))


def _stamp(p: Path) -> tuple:
    st = p.stat()
    pro = p.with_suffix(".kicad_pro")
    ps = pro.stat() if pro.exists() else None
    return (st.st_mtime_ns, st.st_size, ps.st_mtime_ns if ps else 0, ps.st_size if ps else 0)


def _spelled(p: Path) -> str:
    """The path pcbnew is given: it keeps a project for each way of writing it (a link, another case, a short name)."""
    return os.path.abspath(p)


def _reread_project(p: Path) -> None:
    """pcbnew keeps a project's settings for as long as it runs: reloading the board gives the old ones again, and the
    next save writes them over what is on disk. Where the .kicad_pro has changed since, drop them."""
    name = _spelled(p)
    known = _PROJECTS.get(name)     # None: only a tool that reads boards by itself has met it, some time ago
    if known and known[0] == _stamp(p)[2:]:
        return
    sm = pcbnew.GetSettingsManager()
    project = sm.GetProject(_spelled(p.with_suffix(".kicad_pro")))
    if project is not None:
        for board in filter(None, (b() for b in _PROJECTS.pop(name, [None])[1:])):
            board.lost_project = True       # saving a board whose project is gone ends the program
        sm.UnloadProject(project, False)


def _remember(name: str, p: Path, board) -> None:
    """board and its project, under the path it was loaded by, are now as they are on disk."""
    held = [b for b in _PROJECTS.get(name, [None])[1:] if b() is not None and b() is not board]
    _PROJECTS[name] = [_stamp(p)[2:], *held, weakref.ref(board)]


def read_board(board_path: str):
    """A copy of the board as it is on disk, for a tool's own use: not the cached one."""
    p = Path(board_path)
    _reread_project(p)
    b = pcbnew.LoadBoard(_spelled(p))
    b.spelled = _spelled(p)
    _remember(b.spelled, p, b)
    return b


def forget(board_path: str | None = None):
    """Drop one cached board, or all of them."""
    if board_path is None:
        _CACHE.clear()
    else:
        _CACHE.pop(_ckey(Path(board_path)), None)


def undo(board_path: str | None = None):
    """Drop what a failed edit left in memory of one board, or of all: the board, and at its next reading the project too
    (a net class lives there)."""
    forget(board_path)
    key = None if board_path is None else _ckey(Path(board_path))
    for name, known in _PROJECTS.items():
        if key is None or _ckey(Path(name)) == key:
            known[0] = None


def load(board_path: str):
    p = Path(board_path)
    if not p.exists():
        raise FileNotFoundError(f"No board at {p}")
    k = _ckey(p)
    if _BATCH["key"] == k:
        return _BATCH["board"]
    hit = _CACHE.get(k)
    if hit and hit[0] == _stamp(p):
        _CACHE.move_to_end(k)
        return hit[1]
    b = read_board(p)
    _CACHE[k] = (_stamp(p), b)
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    if _BATCH["key"] == k:
        _BATCH["board"] = b
    return b


def open_in_gui(path: str | Path) -> bool:
    """KiCad writes ~<name>.<ext>.lck next to a file it has open."""
    p = Path(path)
    return (p.parent / f"~{p.name}.lck").exists()


def check_not_open(path: str | Path):
    if os.environ.get("KICAD_MCP_ALLOW_OPEN") != "1" and open_in_gui(path):
        raise RuntimeError(
            f"{Path(path).name} is open in KiCad, which would overwrite this change when it saves. "
            "Close it in KiCad first, or use the live_* tools for the open board "
            "(set KICAD_MCP_ALLOW_OPEN=1 to override).")


def save(board, board_path: str):
    p = Path(board_path)
    k = _ckey(p)
    if _BATCH["key"] == k:  # inside pcb_apply: write once at the end
        _BATCH["dirty"] = True
        return
    check_not_open(board_path)
    if getattr(board, "lost_project", False):
        raise RuntimeError(f"{p.name}'s project file changed on disk while this edit was made: nothing was saved, run it again")
    name = getattr(board, "spelled", "")        # where its project is: another spelling would get a project of its own
    if not name or _ckey(Path(name)) != k:
        name = _spelled(p)
    was = [(t, t.GetNetname()) for t in board.GetTracks()]
    save_board(board, name)
    # KiCad gives loose copper that touches another net's that net, without a word: no check would call it a short then
    board.touching = [{"at": [round(mm(t.GetPosition().x), 3), round(mm(t.GetPosition().y), 3)], "layer": t.GetLayerName(), "net": n, "touches": t.GetNetname()}
                      for t, n in was if n and t.GetNetname() != n]
    _CACHE[k] = (_stamp(p), board)
    _remember(name, p, board)


def find_fp(board, ref: str):
    for fp in board.GetFootprints():
        if fp.GetReference() == ref:
            return fp
    raise KeyError(f"No footprint {ref!r}. Use list_footprints to see what exists.")


def find_pad(board, pad_ref: str):
    """'R1.2' -> PAD."""
    if "." not in pad_ref:
        raise ValueError(f"Pad must be 'REF.PAD', got {pad_ref!r}")
    ref, num = pad_ref.rsplit(".", 1)
    fp = find_fp(board, ref)
    for pad in fp.Pads():
        if pad.GetNumber() == num:
            return pad
    raise KeyError(f"{ref} has no pad {num!r}; pads: {[p.GetNumber() for p in fp.Pads()]}")


def find_net(board, name: str):
    """The board's net for a name as KiCad shows it: a local label VSUPPLY is the board net
    '/VSUPPLY'. None when neither exists."""
    net = board.FindNet(name)
    if net is None and isinstance(name, str) and name and not name.startswith("/"):
        net = board.FindNet("/" + name)
    return net


def known_net(board, name: str | None) -> str | None:
    """The board's own spelling of a net a tool is to act on (None stays None: every net). A net that nothing on the
    board carries is an error with the near ones: "0 tracks" for a misspelt name reads as if there were none."""
    if name is None or name == "":
        return name
    here = {i.GetNetname() for i in (*board.GetPads(), *board.GetTracks(), *board.Zones())} - {""}
    if got := next((n for n in (name, f"/{name}") if n in here), None):
        return got
    from .sch.schematic import near_names
    near = near_names(name, here)
    raise ValueError(f"the board has no net {name!r}" + (f" (near: {', '.join(near)})" if near else ""))


def get_or_create_net(board, name: str):
    net = find_net(board, name)
    if net is None:
        net = pcbnew.NETINFO_ITEM(board, name)
        board.Add(net)
    return net


_LAYER_ALIASES = {  # KiCad 5/6 short names, still what most people (and other tools) write
    "f.silks": "F.Silkscreen", "b.silks": "B.Silkscreen", "f.adhes": "F.Adhesive", "b.adhes": "B.Adhesive",
    "f.crtyd": "F.Courtyard", "b.crtyd": "B.Courtyard", "dwgs.user": "User.Drawings",
    "cmts.user": "User.Comments", "eco1.user": "User.Eco1", "eco2.user": "User.Eco2",
}


def layer_id(board, name: str) -> int:
    """board None: KiCad's standard names alone. Don't pass a throwaway pcbnew.BOARD(): freeing one
    breaks the boards already open in this process (the next GetBoardEdgesBoundingBox segfaults)."""
    lid = board.GetLayerID(name) if board is not None else pcbnew.LSET.NameToLayer(name)
    if not 0 <= lid < pcbnew.PCB_LAYER_ID_COUNT:   # NameToLayer('In99.Cu') is 200
        lid = -1
    if lid < 0 and isinstance(name, str):
        want = _LAYER_ALIASES.get(name.strip().lower(), name.strip()).lower()
        for i in range(pcbnew.PCB_LAYER_ID_COUNT):
            names = (pcbnew.LayerName(i), pcbnew.BOARD.GetStandardLayerName(i),
                     *((board.GetLayerName(i),) if board is not None else ()))
            if want in (n.lower() for n in names):
                lid = i
                break
    if lid < 0:
        raise ValueError(f"Unknown layer {name!r} (use names like F.Cu, B.Cu, In1.Cu, F.SilkS, Edge.Cuts)")
    return lid


def copper_layer(board, name: str) -> int:
    """layer_id for copper only. A track on a non-copper layer makes BOARD::Add fail a wx assert,
    which opens a modal dialog and hangs the server."""
    lid = layer_id(board, name)
    if not pcbnew.IsCopperLayer(lid):
        raise ValueError(f"{name!r} is not a copper layer (use F.Cu, B.Cu or In1.Cu ... )")
    return lid


def width(v_mm: float, what: str = "width") -> int:
    """A positive width/size in mm -> internal units."""
    v = iu(v_mm, what)
    if v <= 0:
        raise ValueError(f"{what} must be above 0 mm, got {v_mm!r}")
    return v


def fp_info(fp) -> dict:
    pos = fp.GetPosition()
    return {
        "ref": fp.GetReference(),
        "value": fp.GetValue(),
        "footprint": fp.GetFPIDAsString(),
        "x_mm": mm(pos.x),
        "y_mm": mm(pos.y),
        "rotation_deg": round(fp.GetOrientationDegrees(), 3),
        "side": "bottom" if fp.IsFlipped() else "top",
        "locked": fp.IsLocked(),
        "pads": fp.GetPadCount(),
    }


def flip(fp):
    try:
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    except (AttributeError, TypeError):
        fp.Flip(fp.GetPosition(), False)


# ----------------------------------------------------------------------------- kicad-cli
def cli_env(args) -> dict | None:
    """The environment for a kicad-cli call: for a DRC or ERC, settings that name only the libraries the design
    uses (same report, a fifth of the time); else None, ours as it is. KICAD_MCP_FULL_LIBS=1 turns it off."""
    if tuple(args[:2]) not in (("pcb", "drc"), ("sch", "erc")) or os.environ.get("KICAD_MCP_FULL_LIBS") == "1":
        return None
    from .kicad.lib_config import slim_config_home
    home = slim_config_home(Path(args[-1]).resolve(), KICAD_CONFIG,
                            {"KICAD10_TEMPLATE_DIR": str(KICAD_SHARE / "template"), "KICAD10_FOOTPRINT_DIR": str(FOOTPRINT_DIR),
                             "KICAD10_SYMBOL_DIR": str(SYMBOL_DIR), **kicad_vars()})
    return {**os.environ, "KICAD_CONFIG_HOME": str(home)} if home else None


def run_cli(*args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    """Run kicad-cli and return what it did, whatever its exit code. A missing kicad-cli is
    named, with where to get it."""
    env = cli_env(args)
    # its own (hidden) console: kicad-cli can raise a console Ctrl-C event, which would otherwise
    # also stop every process sharing ours (the server, a test run, another kicad-cli: 0xC000013A)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for _ in range(3):
        try:
            r = subprocess.run([str(KICAD_CLI), *args], capture_output=True, text=True, timeout=timeout,
                               stdin=subprocess.DEVNULL, creationflags=flags, env=env)
        except FileNotFoundError:
            raise FileNotFoundError(f"kicad-cli not found at {KICAD_CLI}: install KiCad 10 (README, Setup) "
                                    "or set KICAD_BIN to its bin folder") from None
        # 0xC000013A with no output: the process was stopped while starting (seen when several
        # kicad-cli start at once), not a real failure: try again
        if not (r.returncode == 0xC000013A and not ((r.stdout or "") + (r.stderr or "")).strip()):
            break
    return r


def cli(*args: str, timeout: int = 300) -> str:
    r = run_cli(*args, timeout=timeout)
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        raise RuntimeError(f"kicad-cli {' '.join(args[:3])} failed ({r.returncode}): {out}")
    return out


# ----------------------------------------------------------------------------- footprint libs
def _lib_table(path: Path, project_dir: Path | None) -> dict[str, Path]:
    if not path.exists():
        return {}
    env = {
        "KICAD10_FOOTPRINT_DIR": str(FOOTPRINT_DIR),
        "KICAD9_FOOTPRINT_DIR": str(FOOTPRINT_DIR),
        "KICAD8_FOOTPRINT_DIR": str(FOOTPRINT_DIR),
        "KIPRJMOD": str(project_dir or ""),
    }
    out = {}
    for name, uri in re.findall(r'\(lib\s+\(name\s+"([^"]+)"\).*?\(uri\s+"([^"]+)"\)', path.read_text(encoding="utf-8")):
        uri = re.sub(r"\$\{(\w+)\}", lambda m: env.get(m.group(1), os.environ.get(m.group(1), m.group(0))), uri)
        out[name] = Path(uri)
    return out


def resolve_fp_lib(lib: str, project_dir: Path | None = None) -> Path:
    """Footprint library nickname (or a .pretty path) -> folder. Project table wins over global."""
    p = Path(lib)
    if p.suffix == ".pretty" and p.exists():
        return p
    tables = {}
    tables.update(_lib_table(KICAD_CONFIG / "fp-lib-table", project_dir))
    if project_dir:
        tables.update(_lib_table(Path(project_dir) / "fp-lib-table", project_dir))
    if lib in tables and tables[lib].exists():
        return tables[lib]
    cand = FOOTPRINT_DIR / f"{lib}.pretty"
    if cand.exists():
        return cand
    raise FileNotFoundError(f"Footprint library {lib!r} not found. Use list_footprint_libraries.")


def load_footprint(lib_and_name: str, project_dir: Path | None = None):
    """'Resistor_SMD:R_0805_2012Metric' -> FOOTPRINT (not yet on a board)."""
    if ":" not in lib_and_name:
        raise ValueError(f"Footprint must be 'Library:Name', got {lib_and_name!r}")
    lib, name = lib_and_name.split(":", 1)
    fp = pcbnew.FootprintLoad(str(resolve_fp_lib(lib, project_dir)), name)
    if fp is None:
        raise FileNotFoundError(f"{name} not in {lib}. Try search_footprints.")
    fp.SetFPID(pcbnew.LIB_ID(lib, name))
    return fp
