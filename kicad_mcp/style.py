"""Per-project drawing style: the choices where reasonable people differ (which ground symbol, how
much room between parts), kept in <project folder>/kicad_mcp_style.json. Every tool that draws
(connect_power, decouple, auto_layout_schematic, ...) takes its defaults from here, and the drawing
check (check_board's 'drawing' section) holds sheets to the same numbers. A tool argument given
explicitly still wins for that call.

The ways to draw (decaps wired to their pin, ground points down, few crossings, ...) each have an
on/off switch here, default on, listed in drawing_rules.py with the numbers that belong to them. A
rule that is off is not drawn to and not judged; the check lists it as off. Two rules have no
switch: nothing drawn may overlap anything else, and nothing that changes or hides a connection.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from .app import mcp
from .drawing_rules import RULES, notes, switched_off, table

FILE = "kicad_mcp_style.json"

GROUND_SYMBOLS = {"earth": "power:Earth", "gnd": "power:GND", "gndref": "power:GNDREF",
                  "chassis": "power:GNDPWR"}

# name: (default, kind, lo, hi, what)
FIELDS = {
    "ground_symbol": ("gnd", "symbol", None, None,
                      "how ground rails are drawn: 'gnd' (signal ground, flat bars), 'earth' (protective "
                      "earth), 'gndref', 'chassis', or any power lib_id; the net stays the rail's name"),
    "clearance": (5.08, "mm", 0.0, 50.8, "auto-layout gap between part outlines"),
    "text_clearance": (1.27, "mm", 0.0, 25.4, "auto-layout margin round reference/value text"),
    "pin_lane": (5.08, "mm", 0.0, 50.8, "free run kept in front of IC/connector pins"),
    "sat_lane": (2.54, "mm", 0.0, 50.8, "free run kept in front of small-part pins"),
    "block_gap": (12.7, "mm", 0.0, 101.6, "gap between blocks of parts"),
    "margin": (25.4, "mm", 0.0, 101.6, "border kept free at the page edge"),
    "label_length": (63.5, "mm", 0.0, 2000.0, "a wire longer than this becomes a pair of net labels (0: never)"),
    "min_clearance": (1.27, "mm", 0.0, 50.8, "the drawing check: part bodies closer than this fail"),
    "decap_max": (38.1, "mm", 0.0, 254.0,
                  "the drawing check: a cap with a ground side may be at most this far (across plus down) "
                  "on the sheet from the nearest chip, crystal or connector pin on its net (0: not checked)"),
    "flow": ("left_to_right", "choice", None, None,
             "which way signals run, driver to what it drives: 'left_to_right', 'right_to_left', "
             "'top_to_bottom', 'bottom_to_top', or 'none' to not check it"),
    "flow_share": (0.75, "share", 0.0, 1.0,
                   "least share of driver-to-input hops between parts that must run the flow's way "
                   "(feedback and odd nets make up the rest)"),
    "max_crossings": (10, "count", 0, 1000,
                      "the drawing check: most places per sheet where wires of different nets may cross"),
}
FIELDS["text_room"] = (0.5, "mm", 0.0, 25.4, "the drawing check: a text closer than this to a foreign wire, pin or "
                                              "text fails (rule 'spacing')")
for _r in RULES:   # one on/off switch per drawing rule that may be turned off (drawing_rules.py)
    if _r.switch:
        FIELDS[_r.name] = (True, "switch", None, None, f"on/off: {_r.means}")
FLOWS = {"left_to_right": (1, 0), "right_to_left": (-1, 0), "top_to_bottom": (0, 1), "bottom_to_top": (0, -1),
         "none": None}

_CACHE: dict = {}


def _folder(path) -> Path:
    p = Path(path)
    return p if p.is_dir() else p.parent


def _check(name, v):
    if name not in FIELDS:
        raise ValueError(f"unknown style setting {name!r}; settings: {sorted(FIELDS)}")
    default, kind, lo, hi, _ = FIELDS[name]
    if kind == "symbol":
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"{name} must be one of {sorted(GROUND_SYMBOLS)} or a power lib_id like 'power:GND'")
        v = v.strip()
        if v.lower() in GROUND_SYMBOLS:
            return v.lower()
        if not v.startswith("power:"):
            raise ValueError(f"{name}: {v!r} is not one of {sorted(GROUND_SYMBOLS)} and not a power:... lib_id")
        return v
    if kind == "switch":
        if not isinstance(v, bool):
            raise ValueError(f"{name} is a switch: true or false, got {v!r}")
        return v
    if kind == "choice":
        if v not in FLOWS:
            raise ValueError(f"{name} must be one of {sorted(FLOWS)}, got {v!r}")
        return v
    if kind == "count":
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ValueError(f"{name} must be a whole number from {lo} to {hi}, got {v!r}")
        return v
    unit = "a share" if kind == "share" else "a number of mm"
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{name} must be {unit} from {lo} to {hi}, got {v!r}")
    return float(v)


def load(path=None) -> dict:
    """The style for the project holding `path` (a .kicad_sch, .kicad_pro or folder): defaults, with
    the project's kicad_mcp_style.json on top. No path: the defaults."""
    out = {k: f[0] for k, f in FIELDS.items()}
    if path is None:
        return out
    f = _folder(path) / FILE
    if not f.exists():
        return out
    key = (str(f), f.stat().st_mtime_ns)
    if key not in _CACHE:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ValueError(f"{f} is not valid JSON: {e}") from e
        if not isinstance(raw, dict):
            raise ValueError(f"{f} must hold an object of settings")
        _CACHE[key] = {k: _check(k, v) for k, v in raw.items()}
    out.update(_CACHE[key])
    return out


def ground_lib_id(choice: str) -> str:
    return GROUND_SYMBOLS.get(choice.lower(), choice) if ":" not in choice else choice


def _path(path, schematic_path):
    if (path is None) == (schematic_path is None):
        raise ValueError("give one of path (any file of the project, or its folder) or schematic_path")
    return path if schematic_path is None else schematic_path


@mcp.tool()
def get_schematic_style(path: str | None = None, schematic_path: str | None = None) -> dict:
    """The project's drawing style (ground symbol, spacing, label length, the drawing check's minimum
    clearance) with what each setting means. path: any file of the project, or its folder
    (schematic_path works too)."""
    path = _path(path, schematic_path)
    cur = load(path)
    return {"file": str(_folder(path) / FILE), "settings": cur, "rules": table(), "off": switched_off(cur),
            "notes": notes(cur),
            "about": {k: {"default": f[0], "means": f[4], **({"range_mm": [f[2], f[3]]} if f[1] == "mm" else {}),
                         **({"range": [f[2], f[3]]} if f[1] == "share" else {}),
                         **({"choices": sorted(FLOWS)} if f[1] == "choice" else {}),
                         **({"choices": [True, False]} if f[1] == "switch" else {})}
                      for k, f in FIELDS.items()}}


@mcp.tool()
def set_schematic_style(path: str | None = None, settings: dict | None = None,
                        schematic_path: str | None = None) -> dict:
    """Change the project's drawing style, e.g. {'ground_symbol': 'gndref', 'clearance': 7.62}. Every
    drawing tool then uses it by default (an explicit argument still wins), and check_board holds the
    sheets to it. Settings not given keep their value; null puts one back to its default. Run
    auto_layout_schematic again to redraw existing sheets in the new style. path: any file of the
    project, or its folder (schematic_path works too)."""
    path = _path(path, schematic_path)
    if not isinstance(settings, dict) or not settings:
        raise ValueError(f"settings must be an object of style settings: {sorted(FIELDS)}")
    folder = _folder(path)
    if not folder.exists():
        raise FileNotFoundError(f"No project folder {folder}")
    f = folder / FILE
    cur = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    for k, v in settings.items():
        if v is None:
            if k not in FIELDS:
                raise ValueError(f"unknown style setting {k!r}; settings: {sorted(FIELDS)}")
            cur.pop(k, None)
        else:
            cur[k] = _check(k, v)
    f.write_text(json.dumps(cur, indent=2) + "\n", encoding="utf-8")
    return get_schematic_style(str(folder))
