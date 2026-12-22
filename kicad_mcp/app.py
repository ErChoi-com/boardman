"""Shared MCP instance, paths and pcbnew helpers."""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import sys
import subprocess
import tempfile
import uuid
import weakref
from collections import OrderedDict
from contextlib import contextmanager, suppress
from pathlib import Path

import wx  # noqa: E402  (before pcbnew: its first wx log must not become a dialog)

# No window here: a wx log message (KiCad saying it substituted a missing font) would open a modal
# dialog that nobody sees, and pcbnew.LoadBoard would wait on it forever. Send the log to stderr.
wx.Log.SetActiveTarget(wx.LogStderr())

import pcbnew  # noqa: E402
import pydantic_core  # noqa: E402
from mcp.server.fastmcp import FastMCP

from . import storage  # noqa: E402
from .kicad.cli import lock_file, no_empty_lock_left  # noqa: E402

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
        "list, get, delete, move, check, export...) take one keyword naming what they act on, with its "
        "arguments: add(symbol={...}), list(nets={'board_path': ...}); tool_help('add.symbol') explains one. "
        "The live tool acts on the board open in a running PCB editor. Typical flow: create(project=...) -> "
        "add(symbol=...)/label_pin in the schematic -> sync_pcb_from_schematic -> place/move footprints -> "
        "route_pads/add(zone=...) -> fill_zones -> run_drc -> render_3d(show=True) to look at the result. "
        "Use pcb_apply / sch_apply to make many edits in one call. To change part of a finished design "
        "(remove a part, move parts into an area, any selective edit), follow the prompts (recipes) of the "
        "same name: checkpoint, smallest change, sync, repair_routing, check."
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
    "netlist_design": "core", "tool_profiles": "meta",
    "schematic": "sch", "schematic_extra": "sch", "hierarchy": "sch", "sch_units_buses": "sch",
    "sch_graphics_variants": "sch", "sch_router": "sch", "sch_power": "sch", "sch_autoplace": "sch",
    "sch_project_more": "sch", "sch_nets": "sch", "sch_tidy": "sch", "style": "sch", "explore_sch": "sch",
    "board": "pcb", "board_shapes": "pcb", "layout": "pcb", "pcb_extra": "pcb", "pcb_more": "pcb",
    "pcb_vias_arcs": "pcb", "pcb_models_stackup": "pcb", "routing": "pcb", "rules": "pcb", "specctra": "pcb",
    "guided_route": "pcb", "board_repair": "pcb", "edge_check": "pcb", "diff_pairs": "pcb", "highspeed": "pcb",
    "panelize": "pcb", "explore_pcb": "pcb",
    "live": "live",
    "custom_parts": "lib", "symbol_editor": "lib", "footprint_editor": "lib", "image_convert": "lib", "pcm": "lib",
    "fab": "fab", "exports": "fab", "cost": "fab", "gerber_view": "fab", "drawing_sheet": "fab", "circuit_tests": "fab",
    "design_check": "check", "check_voltages": "check", "simulate": "check", "copper_check": "check",
    "signals": "check", "stress": "check", "analog_check": "check", "firmware": "check", "bench": "check", "layout_checks": "check",
    "datasheet_tools": "check", "property_tests": "check", "families": "meta", "calculators": "calc",
    "calculators_more": "calc",
}
LIB_TOOL = re.compile(r"librar|_library_|^copy_library|^validate_symbol|^find_duplicate_symbols")  # lib tools in sch/pcb modules
# the tools a netlist-first design agent needs end to end (profile "design" = core + these)
DESIGN_TOOLS = {
    "board_info", "set_board_outline", "auto_place", "layout_rules", "layout_report", "fit_board_outline",
    "tidy_silkscreen", "route_board", "repair_routing", "reconnect_pin", "name_net", "add_zone", "fill_zones",
    "set_net_class", "set_design_rules",
    "drc_violations", "check_design", "check_board", "render_3d", "fab_package", "export_fabrication",
    "search_symbols", "search_footprints", "get_symbol_info", "define_diff_pair", "add_mounting_holes",
    "check_edge_connectors", "check_3d_models", "estimate_cost", "lookup_price", "record_price",
}
DESC_MAX_CHARS = 160        # short docs: whole sentences up to this many characters ...
DESC_CORE_MAX_CHARS = 900   # ... more for the core group (design_from_netlist's grammar, the flow tools)
                            # and for families, whose one doc stands for all their kinds
MORE = " [tool_help]"       # marks a cut description
_ALL: dict = {}             # name -> (guarded fn, decorator args, kwargs, group)
_ACTIVE: set = set()
_USED: set[str] = set()     # boards the running tool has loaded
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[])")


def _group(fn, name):
    g = GROUP_OF_MODULE.get(fn.__module__.rsplit(".", 1)[-1], "misc")
    return "lib" if g in ("sch", "pcb") and LIB_TOOL.search(name) else g


def _tool(*args, **kwargs):
    """mcp.tool, plus: a tool that raises drops the cached boards, and the project settings it changed,
    since it may have changed them in memory without saving. Returns the undecorated function so other
    modules can call it. Registration waits for activate()."""
    def deco(fn):
        @functools.wraps(fn)
        def guarded(*a, **kw):
            _USED.clear()
            try:
                return fn(*a, **kw)
            except BaseException:
                if _BATCH["key"] is None:
                    forget()
                    drop_boards([p for p in _USED if _settings_changed(p)])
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
        if k == "default" and v is None:
            continue
        out[k] = slim_schema(v) if k != "properties" else {pk: slim_schema(pv) for pk, pv in v.items()}
    alts = out.get("anyOf")
    if isinstance(alts, list):
        rest = [a for a in alts if a != {"type": "null"}]
        if len(rest) == 1 and len(rest) < len(alts):
            del out["anyOf"]
            out.update(rest[0])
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
        _orig_tool(*args, **kwargs)(fn)
        t = mcp._tool_manager.get_tool(n)
        t.fn_metadata = _Meta(t.fn_metadata, n if n in FAMILIES else None)
        t.parameters = slim_schema(t.parameters)
        if docs != "full":
            lim = DESC_CORE_MAX_CHARS if group == "core" or n in FAMILIES else DESC_MAX_CHARS
            t.description = short_doc(t.description, lim)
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
_KINDS: dict = {}            # family name -> kinds the active profile advertises


def family(name: str, doc: str, kinds: dict) -> None:
    """Register tool `name` dispatching to the member tools in kinds ({kind: member name})."""
    missing = [m for m in kinds.values() if m not in _ALL]
    if missing:
        raise KeyError(f"family {name}: no tools {missing}")
    FAMILIES[name] = dict(kinds)
    group = _ALL[next(iter(kinds.values()))][3]
    for m in kinds.values():
        fn, a, kw, _ = _ALL[m]
        _ALL[m] = (fn, a, kw, COMPAT)

    def placeholder():          # FastMCP builds no schema from **kw: _family_tool swaps in the real one
        pass

    placeholder.__name__ = name
    placeholder.__doc__ = doc
    _ALL[name] = (placeholder, (), {"name": name}, group)
    if _ACTIVATED[0]:
        _register([name])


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


def call_family(name: str, **kw):
    """Run family `name` with one kind=arguments keyword, as the MCP tool does."""
    kinds = FAMILIES[name]
    unknown = sorted(set(kw) - set(kinds))
    given = [k for k in kinds if kw.get(k) is not None]
    if unknown or len(given) != 1:
        raise ValueError(f"{name}: give exactly one of {sorted(kinds)}, got {unknown + given or 'none'}")
    member = kinds[given[0]]
    return _ALL[member][0](**_member_args(member, kw[given[0]]))


@functools.lru_cache(maxsize=None)
def _member_meta(member: str):
    from mcp.server.fastmcp.utilities.func_metadata import func_metadata
    return func_metadata(_ALL[member][0])


def _member_args(member: str, args) -> dict:
    if not isinstance(args, dict):
        raise ValueError(f"arguments for {member} must be an object, got {type(args).__name__}")
    meta = _member_meta(member)
    return meta.arg_model.model_validate(meta.pre_parse_json(args)).model_dump_one_level()


def _family_tool(name: str):
    """Swap the placeholder schema of a family for the real one (_Meta already dispatches it)."""
    mcp._tool_manager.get_tool(name).parameters = family_schema(name, _KINDS.get(name))


class _Meta:
    """FastMCP's own metadata for a tool, plus: a family's call goes to call_family, and a returned
    list is one text block holding the JSON list. FastMCP sends one block per item, which a client
    that joins blocks reads as '{...}\n{...}', not JSON. A list holding a picture (render_3d
    show=True) keeps its blocks."""
    def __init__(self, base, family_name=None):
        self._base, self._name = base, family_name

    def __getattr__(self, attr):
        return getattr(self._base, attr)

    def pre_parse_json(self, a):
        return a if self._name else self._base.pre_parse_json(a)

    async def call_fn_with_arg_validation(self, fn, is_async, arguments, direct):
        if self._name:
            return call_family(self._name, **arguments)
        return await self._base.call_fn_with_arg_validation(fn, is_async, arguments, direct)

    def convert_result(self, result):
        from mcp.server.fastmcp.utilities.types import Audio, Image
        from mcp.types import ContentBlock, TextContent
        out = self._base.convert_result(result)
        if not isinstance(result, (list, tuple)) or any(isinstance(i, (ContentBlock, Image, Audio)) for i in result):
            return out
        block = [TextContent(type="text", text=pydantic_core.to_json(result, fallback=str, indent=2).decode())]
        return (block, out[1]) if isinstance(out, tuple) else block


_HIDDEN: dict = {}           # old member name -> its Tool, built on first call, never listed


def _get_tool(name, _orig=mcp._tool_manager.get_tool):
    """Old member names (add_track, list_nets...) still answer calls, unlisted: scripts and prompts
    written before families keep working without costing a token in the tool list."""
    t = _orig(name)
    if t is None and name in _ALL and _ALL[name][3] == COMPAT:
        if name not in _HIDDEN:
            from mcp.server.fastmcp.tools import Tool
            _HIDDEN[name] = Tool.from_function(_ALL[name][0], name=name)
            _HIDDEN[name].fn_metadata = _Meta(_HIDDEN[name].fn_metadata)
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
        raise PermissionError(f"{fp.GetReference()} is locked; unlock it with set_footprint_locked first")
    return fp


# ----------------------------------------------------------------------------- board io
# Boards stay loaded between calls. An entry is reused only while the board file and its
# .kicad_pro are unchanged on disk (mtime + size), so edits by KiCad, kicad-cli or the zone-fill
# worker force a reload.
# The project (net classes, design rules, text variables...) is not part of the board: pcbnew's settings
# manager loads the .kicad_pro once, every board loaded from that path shares it, and it stays, edits
# included, when the board is forgotten and loaded again. drop_boards() is what gets rid of it; load() calls
# it when something other than pcbnew changed the .kicad_pro, or the next save would bring the old one back.
_CACHE: "OrderedDict[str, tuple[tuple, object]]" = OrderedDict()
_CACHE_MAX = 4
_BATCH: dict = {"key": None, "board": None, "dirty": False}
_SAVED_SETTINGS: dict[str, dict | None] = {}  # .kicad_pro -> pcbnew's settings when last loaded or saved
_PRO_STAMP: dict[str, tuple | None] = {}      # .kicad_pro -> how the file was then; pcbnew's copy is stale when it changed
_LOADED_LOCKED: set[str] = set()    # .kicad_pro loaded while locked: pcbnew keeps such a project read-only
_ATTACHED: dict[str, tuple[set, list]] = {}  # board key -> (its .kicad_pro as pcbnew was given it, weak refs to boards)


def _ckey(p: Path) -> str:
    return os.path.normcase(str(p.resolve()))


def _stamp(p: Path) -> tuple:
    return _file_stamp(p), _file_stamp(p.with_suffix(".kicad_pro"))


def _file_stamp(p: Path) -> tuple | None:
    st = p.stat() if p.exists() else None
    return st and (st.st_mtime_ns, st.st_size)


def forget(board_path: str | None = None):
    """Drop one cached board, or all of them."""
    if board_path is None:
        _CACHE.clear()
    else:
        _CACHE.pop(_ckey(Path(board_path)), None)


@contextmanager
def _loading(pro: str | Path):
    """Around pcbnew loading this project: note how its file was, and whether it was locked."""
    key = os.path.abspath(pro)
    _PRO_STAMP[key] = _file_stamp(Path(pro))
    with no_empty_lock_left(pro) as lock:
        yield
        _LOADED_LOCKED.add(key) if lock.exists() else _LOADED_LOCKED.discard(key)


def _attach(k: str, board_path, board):
    """Remember that board uses pcbnew's loaded project."""
    pros, refs = _ATTACHED.setdefault(k, (set(), []))
    pros.add(os.path.abspath(Path(board_path).with_suffix(".kicad_pro")))
    refs[:] = [r for r in refs if r() is not None and r() is not board] + [weakref.ref(board)]


@storage.on_rollback
def drop_boards(board_paths):
    """Forget these boards and the project settings pcbnew holds for them, so the next load reads both
    from disk. The loaded project is not unloaded, that frees it: Python may still hold its net settings
    (in a traceback, say), which touch it when they go, and the server would crash. It is renamed out of
    the way instead and stays in memory. A board still held somewhere is moved to the project as on disk."""
    sm = pcbnew.GetSettingsManager()
    for path in board_paths:
        k = _ckey(Path(path))
        if _BATCH["key"] == k:  # pcb_apply is still working on it, and drops it itself if it fails
            continue
        forget(path)
        pros, refs = _ATTACHED.pop(k, (set(), []))
        for pro in pros | {os.path.abspath(Path(path).with_suffix(".kicad_pro"))}:
            project = sm.GetProject(pro)
            if project is None:
                continue
            held = [b for r in refs if (b := r()) is not None and b.GetProject() == project]
            for b in held:
                b.ClearProject()
            _SAVED_SETTINGS.pop(pro, None)
            _PRO_STAMP.pop(pro, None)
            # below the project file no file can be made, so nothing is written; the rename works all the same
            quiet = wx.LogNull()
            sm.SaveProjectAs(f"{pro}/{uuid.uuid4().hex}.kicad_pro", project)
            del quiet
            if sm.GetProject(pro) is not None:
                raise RuntimeError(f"KiCad did not let go of the settings of {pro}: restart the server")
            if held:
                with _loading(pro):
                    sm.LoadProject(pro, False)      # False: not as the active project, as LoadBoard does
                for b in held:
                    b.SetProject(sm.GetProject(pro))
                    _attach(k, path, b)


def load(board_path: str):
    p = Path(board_path)
    if not p.exists():
        raise FileNotFoundError(f"No board at {p}")
    k = _ckey(p)
    storage.use_board(p)
    _USED.add(os.path.abspath(p))
    if _BATCH["key"] == k:
        return _BATCH["board"]
    pro = p.with_suffix(".kicad_pro")
    if os.path.abspath(pro) in _LOADED_LOCKED and not lock_file(pro).exists():
        drop_boards([p])
    hit = _CACHE.get(k)
    if hit and hit[0] == _stamp(p):
        _CACHE.move_to_end(k)
        return hit[1]
    if pcbnew.GetSettingsManager().GetProject(os.path.abspath(pro)) is not None \
            and _PRO_STAMP.get(os.path.abspath(pro)) != _file_stamp(pro):
        drop_boards([p])        # LoadBoard would give the board the project as pcbnew still holds it
    with _loading(pro):
        b = pcbnew.LoadBoard(str(p))
    _attach(k, p, b)
    try:
        _SAVED_SETTINGS[os.path.abspath(pro)] = _project_settings(pro)
    except (OSError, ValueError):       # no room for the copy: the save will say so
        _SAVED_SETTINGS.pop(os.path.abspath(pro), None)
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
    with storage.transaction():
        storage.use_board(p)
        _attach(k, p, board)
        pro = p.with_suffix(".kicad_pro")
        with storage.external(p, pro, p.with_suffix(".kicad_prl")):  # SaveBoard writes all three
            ok = pcbnew.SaveBoard(str(board_path), board)
        if not ok:
            raise OSError(f"KiCad could not write {p} (disk full, or no write access?). Nothing was saved.")
        _check_project_saved(pro)
        _PRO_STAMP[os.path.abspath(pro)] = _file_stamp(pro)
    _CACHE[k] = (_stamp(p), board)


def _project_settings(pro: Path) -> dict | None:
    """The project settings pcbnew holds in memory for this .kicad_pro, None if it has none loaded."""
    sm = pcbnew.GetSettingsManager()
    project = sm.GetProject(os.path.abspath(pro))
    if project is None:
        return None
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_") as td:
        copy = Path(td) / pro.name
        sm.SaveProjectCopy(str(copy), project)
        return json.loads(copy.read_text(encoding="utf-8"))


def _settings_changed(board_path: str) -> bool:
    """Whether pcbnew holds project settings for this board that are not saved."""
    pro = Path(board_path).with_suffix(".kicad_pro")
    try:
        return _project_settings(pro) != _SAVED_SETTINGS.get(os.path.abspath(pro))
    except (OSError, ValueError):       # cannot tell
        return True


def _check_project_saved(pro: Path):
    """SaveBoard writes the .kicad_pro too, but returns True when that part failed, or was skipped because
    the project is read-only or open in KiCad's project manager. It also leaves the file alone when no
    setting changed, whatever the file says by now, so only settings changed since the load or the last
    save must be in it."""
    key, lock = os.path.abspath(pro), lock_file(pro)
    why = f"KiCad could not write the project settings to {pro}"
    if lock.exists() and not lock.stat().st_size:
        why += (f": {lock} is an empty lock file, left when the disk was full. If the project is not open in "
                "KiCad, delete that file and try again.")
    else:
        why += " (disk full, a read-only file, or the project is open in KiCad?)."
    why += " Nothing was saved."
    try:
        now = _project_settings(pro)
        if now is not None and _SAVED_SETTINGS.get(key, now) != now:
            if json.loads(pro.read_text(encoding="utf-8")) != now:
                raise OSError(why)
    except (FileNotFoundError, ValueError):     # not even the copy, or a file cut short
        raise OSError(why) from None
    _SAVED_SETTINGS[key] = now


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
def run_cli(*args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    """Run kicad-cli and return what it did, whatever its exit code (kicad/cli.py, with this module's
    KICAD_CLI)."""
    from .kicad import cli as kc
    return kc.run(*args, timeout=timeout, exe=KICAD_CLI)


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
