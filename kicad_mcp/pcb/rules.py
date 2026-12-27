"""Net classes and design rules.

KiCad 7+ keeps both in the project file (.kicad_pro), not the board. pcbnew.LoadBoard reads the
project next to the board and SaveBoard writes it back, so these tools edit the board's
in-memory settings and save. Net-name escaping follows mixelpixx/KiCAD-MCP-Server
(utils/project_netclasses.py, MIT): KiCad matches netclass patterns as anchored regexes.
"""
from __future__ import annotations

import re
from pathlib import Path

import pcbnew

from ..app import find_net, iu, load, mcp, mm, save

# How each regex character of a net name is written so KiCad's matcher reads it literally.
_NETCLASS_LITERAL = {c: "\\" + c for c in "\\.^|?*+()[]"}
_NETCLASS_LITERAL.update({"{": "[{]", "}": "[}]", "$": "[$]"})


def netclass_pattern_for_net(net_name: str) -> str:
    """The netclass pattern that matches net_name and nothing else."""
    return "".join(_NETCLASS_LITERAL.get(c, c) for c in net_name)


_CLASS_FIELDS = {  # tool arg -> (getter, setter)
    "track_width_mm": ("GetTrackWidth", "SetTrackWidth"),
    "clearance_mm": ("GetClearance", "SetClearance"),
    "via_diameter_mm": ("GetViaDiameter", "SetViaDiameter"),
    "via_drill_mm": ("GetViaDrill", "SetViaDrill"),
    "diff_pair_width_mm": ("GetDiffPairWidth", "SetDiffPairWidth"),
    "diff_pair_gap_mm": ("GetDiffPairGap", "SetDiffPairGap"),
}

_RULE_FIELDS = {  # tool arg -> BOARD_DESIGN_SETTINGS member
    "min_clearance_mm": "m_MinClearance",
    "min_track_width_mm": "m_TrackMinWidth",
    "min_via_diameter_mm": "m_ViasMinSize",
    "min_via_annular_width_mm": "m_ViasMinAnnularWidth",
    "min_through_hole_mm": "m_MinThroughDrill",
    "min_hole_clearance_mm": "m_HoleClearance",
    "min_hole_to_hole_mm": "m_HoleToHoleMin",
    "min_copper_edge_clearance_mm": "m_CopperEdgeClearance",
    "min_silk_clearance_mm": "m_SilkClearance",
}


def _net_settings(b):
    return b.GetDesignSettings().m_NetSettings


def _class_info(nc) -> dict:
    out = {"name": str(nc.GetName())}
    for arg, (getter, _) in _CLASS_FIELDS.items():
        try:
            out[arg] = mm(getattr(nc, getter)())
        except Exception:
            pass
    return out


def _classes(b) -> dict:
    ns = _net_settings(b)
    out = {"Default": ns.GetDefaultNetclass()}
    for name, nc in ns.GetNetclasses().items():
        out[str(name)] = nc
    return out


def _pro_path(board_path: str) -> Path:
    return Path(board_path).with_suffix(".kicad_pro")


def _require_project(board_path: str):
    if not _pro_path(board_path).exists():
        raise FileNotFoundError(
            f"No {_pro_path(board_path).name} next to the board. Net classes and design rules live in "
            "the project file; create_project makes one.")


def net_class_widths(board, net_name: str | None) -> dict:
    """Track width / via size / drill (nm) for a net, from its effective net class."""
    ns = _net_settings(board)
    nc = ns.GetEffectiveNetClass(net_name) if net_name else ns.GetDefaultNetclass()
    d = ns.GetDefaultNetclass()

    def get(getter):
        try:
            v = getattr(nc, getter)()
            return v if v > 0 else getattr(d, getter)()
        except Exception:
            return getattr(d, getter)()

    return {"track": get("GetTrackWidth"), "via": get("GetViaDiameter"), "drill": get("GetViaDrill"),
            "class": str(nc.GetName())}


@mcp.tool()
def list_net_classes(board_path: str) -> dict:
    """Net classes (widths, clearances, via sizes in mm) and which nets/patterns use each."""
    b = load(board_path)
    b.SynchronizeNetsAndNetClasses(False)
    classes = [_class_info(nc) for nc in _classes(b).values()]
    members: dict[str, list[str]] = {}
    for name, net in b.GetNetsByName().items():
        name = str(name)
        if name:
            members.setdefault(str(net.GetNetClassName()), []).append(name)
    for c in classes:
        c["nets"] = sorted(members.get(c["name"], []))
    import json
    pro = _pro_path(board_path)
    patterns = []
    if pro.exists():
        ns = json.loads(pro.read_text(encoding="utf-8")).get("net_settings", {})
        patterns = ns.get("netclass_patterns") or []
    return {"classes": classes, "patterns": patterns}


def nets_not_on_board(board, nets, wild: bool = False) -> dict:
    """{'not_on_board': [...]} for the net names given to a rule or class that the board doesn't have, so it does nothing for
    them; {} when it has them all. wild: * and ? stand for other letters, as they do in the condition of a custom rule."""
    out, have = [], [str(x) for x in board.GetNetsByName()] if wild else []
    for n in nets or []:
        if wild and n and set(n) & set("*?"):
            rx = re.compile("".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in n), re.I)
            if not any(rx.fullmatch(x) for x in have):
                out.append(f"{n}: no net of the board has such a name")
        elif not n or board.FindNet(n) is None:
            near = find_net(board, n)
            out.append(f"{n}: the board has no net of this name" + (f"; it has {near.GetNetname()}" if near else ""))
    return {"not_on_board": out} if out else {}


@mcp.tool()
def set_net_class(board_path: str, name: str, track_width_mm: float | None = None,
                  clearance_mm: float | None = None, via_diameter_mm: float | None = None,
                  via_drill_mm: float | None = None, diff_pair_width_mm: float | None = None,
                  diff_pair_gap_mm: float | None = None, nets: list[str] | None = None,
                  patterns: list[str] | None = None) -> dict:
    """Create or update a net class (name 'Default' edits the default class), and optionally
    assign nets to it. nets are exact net names (e.g. ['VCC', '+5V']); patterns are KiCad
    wildcard/regex patterns (e.g. ['/PWR_*']). not_on_board lists the nets the board doesn't have (a local
    label VCC is the net '/VCC'): the class holds for them only once it does. Saved in the .kicad_pro; DRC, route_pads, add_track,
    add_via and route_board use these widths."""
    _require_project(board_path)
    b = load(board_path)
    ns = _net_settings(b)
    existing = _classes(b)
    nc = existing.get(name)
    if nc is None:
        nc = pcbnew.NETCLASS(name)
        d = ns.GetDefaultNetclass()
        for getter, setter in _CLASS_FIELDS.values():  # start from the Default class values
            try:
                getattr(nc, setter)(getattr(d, getter)())
            except Exception:
                pass
    args = locals()
    for arg, (_, setter) in _CLASS_FIELDS.items():
        if args[arg] is not None:
            getattr(nc, setter)(iu(args[arg]))
    if name != "Default":
        ns.SetNetclass(name, nc)
    for n in nets or []:
        ns.SetNetclassPatternAssignment(netclass_pattern_for_net(n), name)
    for p in patterns or []:
        ns.SetNetclassPatternAssignment(p, name)
    if hasattr(ns, "ClearAllCaches"):
        ns.ClearAllCaches()
    b.SynchronizeNetsAndNetClasses(True)
    save(b, board_path)
    return _class_info(nc) | {"assigned_nets": nets or [], "patterns": patterns or []} | nets_not_on_board(b, nets)


@mcp.tool()
def delete_net_class(board_path: str, name: str) -> str:
    """Remove a net class and the patterns that assign nets to it (its nets fall back to Default)."""
    import json
    _require_project(board_path)
    if name == "Default":
        raise ValueError("The Default class can't be deleted")
    # pcbnew's settings manager keeps the project loaded, so a change made only in the .kicad_pro
    # would be written back over by the next board save (the deleted class's nets came back with
    # the next set_net_class). Read the remaining patterns from the file, then change the loaded
    # settings and save through pcbnew, which rewrites the .kicad_pro from memory.
    pro = _pro_path(board_path)
    b = load(board_path)
    ns = _net_settings(b)
    if name not in _classes(b):
        raise KeyError(f"No net class {name!r}")
    saved = json.loads(pro.read_text(encoding="utf-8")).get("net_settings", {}).get("netclass_patterns") or []
    keep = [(p["pattern"], p["netclass"]) for p in saved if p.get("netclass") != name and "pattern" in p]
    others = {k: v for k, v in _classes(b).items() if k not in ("Default", name)}
    ns.ClearNetclasses()
    for k, v in others.items():
        ns.SetNetclass(k, v)
    ns.ClearNetclassPatternAssignments()
    for pat, cls in keep:
        ns.SetNetclassPatternAssignment(pat, cls)
    if hasattr(ns, "ClearAllCaches"):
        ns.ClearAllCaches()
    b.SynchronizeNetsAndNetClasses(True)
    save(b, board_path)
    return f"Deleted net class {name}"


@mcp.tool()
def get_design_rules(board_path: str) -> dict:
    """Board-wide minimums (clearance, track width, via, holes, edge clearance) in mm."""
    ds = load(board_path).GetDesignSettings()
    return {arg: mm(getattr(ds, attr)) for arg, attr in _RULE_FIELDS.items()}


# What set_design_rules' preset gives a project: what a fab makes at its normal price, with some room.
FAB_PRESETS = {
    "jlcpcb": dict(min_clearance_mm=0.127, min_track_width_mm=0.127, min_via_diameter_mm=0.45,
                   min_via_annular_width_mm=0.075, min_through_hole_mm=0.3, min_hole_to_hole_mm=0.5,
                   min_copper_edge_clearance_mm=0.3, min_hole_clearance_mm=0.2),
    "pcbway": dict(min_clearance_mm=0.1, min_track_width_mm=0.1, min_via_diameter_mm=0.45,
                   min_via_annular_width_mm=0.15, min_through_hole_mm=0.2, min_hole_to_hole_mm=0.5,
                   min_copper_edge_clearance_mm=0.3, min_hole_clearance_mm=0.2),
    "oshpark": dict(min_clearance_mm=0.1524, min_track_width_mm=0.1524, min_via_diameter_mm=0.508,
                    min_via_annular_width_mm=0.127, min_through_hole_mm=0.254, min_hole_to_hole_mm=0.5,
                    min_copper_edge_clearance_mm=0.381, min_hole_clearance_mm=0.2),
}

# What each fab can make at all, by (copper layers, copper weight in oz); 4 layers stand for more too. fab_package holds
# every board to these, whatever rules the project sets; what is not here is not checked. The first eight are KiCad's
# board minimums, the via's ring among them. KiCad has no setting of its own for the others:
#   part_ring_mm           ring of a plated hole a part's lead goes through
#   part_hole_to_track_mm  such a hole to another net's track; part_hole_to_inner_mm to any inner copper
#   part_hole_to_hole_mm   between two such holes, where vias may be closer. KiCad only warns about holes this close, and
#                          fab_package reads its errors: no hole to hole value here refuses a board yet
#   smd_pad_gap_mm         between surface-mount pads of different nets
# JLCPCB: https://jlcpcb.com/capabilities/pcb-capabilities as read on 2026-12-22, rigid FR-4. Stricter than the page, from
# before: on 2 layers 0.127 for track and gap (page 0.10), 0.5 hole to hole (0.2 vias, 0.45 parts), 0.3 to the edge (0.2),
# and the smallest via that costs nothing extra, 0.45 with a 0.2 hole. On 4, checked only since then, the smallest it makes.
_JLC_2 = dict(min_via_diameter_mm=0.45, min_through_hole_mm=0.2, min_via_annular_width_mm=0.075, min_hole_clearance_mm=0.2,
              min_hole_to_hole_mm=0.5, min_copper_edge_clearance_mm=0.3, part_hole_to_track_mm=0.28)
_JLC_4 = dict(min_via_diameter_mm=0.25, min_through_hole_mm=0.15, min_via_annular_width_mm=0.05, min_hole_clearance_mm=0.2,
              min_hole_to_hole_mm=0.2, min_copper_edge_clearance_mm=0.2, part_hole_to_track_mm=0.28,
              part_hole_to_inner_mm=0.3, part_hole_to_hole_mm=0.45)
FAB_LIMITS = {
    "jlcpcb": {
        (2, 1): dict(_JLC_2, min_clearance_mm=0.127, min_track_width_mm=0.127, smd_pad_gap_mm=0.15, part_ring_mm=0.18),
        (2, 2): dict(_JLC_2, min_clearance_mm=0.16, min_track_width_mm=0.16, smd_pad_gap_mm=0.16, part_ring_mm=0.254),
        (4, 1): dict(_JLC_4, min_clearance_mm=0.09, min_track_width_mm=0.09, smd_pad_gap_mm=0.15, part_ring_mm=0.15),
        (4, 2): dict(_JLC_4, min_clearance_mm=0.15, min_track_width_mm=0.15, smd_pad_gap_mm=0.15, part_ring_mm=0.254),
    },
}
FAB_SOURCES = {"jlcpcb": "https://jlcpcb.com/capabilities/pcb-capabilities, read on 2026-12-22"}    # a preset not here: never compared
OZ_MM = 0.035       # KiCad's 1 oz


def fab_limits(board_path: str, fab: str) -> tuple[dict | None, str]:
    """(the limits `fab` holds this board to, what they are for), or (None, why there are none). The copper weight is
    the heaviest layer's in the board's stackup."""
    from .pcb_models_stackup import get_stackup_layers
    if not (table := FAB_LIMITS.get(fab)):
        return None, f"no limits on record for fab {fab!r}"
    st = get_stackup_layers(board_path)
    n, thick = st["copper_layers"], [x.get("thickness_mm") for x in st["layers"] if x["type"] == "copper"]
    if None in thick:
        return None, "the board's stackup gives no thickness for a copper layer: set it with set_stackup(copper_thickness_mm=...)"
    oz = max(thick) / OZ_MM
    weight = next((w for w in (1, 2) if abs(oz - w) <= 0.2 * w), 1 if oz < 1 else None)
    what = f"{n} copper layers, {oz:.2g} oz copper" + ("" if st["has_stackup"] else " (assumed: the board has no stackup)")
    limits = table.get((min(n, 4), weight))
    if limits is None:
        known = ", ".join(f"{a} layers{' and more' * (a > 2)} at {w} oz" for a, w in table)
        return None, f"no limits on record for {fab} with {what}, only for {known}"
    return limits, what


@mcp.tool()
def set_design_rules(board_path: str, min_clearance_mm: float | None = None,
                     min_track_width_mm: float | None = None, min_via_diameter_mm: float | None = None,
                     min_via_annular_width_mm: float | None = None, min_through_hole_mm: float | None = None,
                     min_hole_clearance_mm: float | None = None, min_hole_to_hole_mm: float | None = None,
                     min_copper_edge_clearance_mm: float | None = None,
                     min_silk_clearance_mm: float | None = None, preset: str | None = None) -> dict:
    """Set board-wide minimum rules checked by run_drc. preset fills in a fab's typical limits first:
    'jlcpcb' (0.127 mm track/space, 0.3 mm via drill, 0.45 mm via; on 2 oz copper what JLCPCB needs there), 'pcbway',
    'oshpark'. fab_package holds the board to the fab's own limits besides.
    Explicit arguments override the preset. Saved in the .kicad_pro."""
    _require_project(board_path)
    values = {}
    if preset:
        if preset.lower() not in FAB_PRESETS:
            raise ValueError(f"Unknown preset {preset!r}; choose from {sorted(FAB_PRESETS)}")
        needs = fab_limits(board_path, preset.lower())[0] or {}
        values.update({k: max(v, needs.get(k, 0)) for k, v in FAB_PRESETS[preset.lower()].items()})
    args = locals()
    values.update({k: args[k] for k in _RULE_FIELDS if args[k] is not None})
    if not values:
        raise ValueError("Nothing to set: pass a preset or at least one *_mm value")
    b = load(board_path)
    ds = b.GetDesignSettings()
    for k, v in values.items():
        setattr(ds, _RULE_FIELDS[k], iu(v))
    save(b, board_path)
    return {**{arg: mm(getattr(ds, attr)) for arg, attr in _RULE_FIELDS.items()},
            **({"preset_source": FAB_SOURCES.get(preset.lower(), "older values, never compared with the fab's own page")} if preset else {})}


@mcp.tool()
def set_custom_rules(board_path: str, rules: str, append: bool = True) -> str:
    """Write KiCad custom DRC rules (<board>.kicad_dru), e.g.
    (rule "HV" (condition "A.NetClass == 'HV'") (constraint clearance (min 1.5mm))).
    The (version 1) header is added for you. append=False replaces existing rules."""
    dru = Path(board_path).with_suffix(".kicad_dru")
    body = rules.strip()
    if body.startswith("(version"):
        body = body.split("\n", 1)[1] if "\n" in body else ""
    old = ""
    if append and dru.exists():
        old = dru.read_text(encoding="utf-8")
        old = "\n".join(l for l in old.splitlines() if not l.strip().startswith("(version")).strip()
    text = "(version 1)\n" + (old + "\n" if old else "") + body + "\n"
    from ..kicad.sexpr import parse
    parse("(" + text + ")")  # balanced-paren check before writing
    dru.write_text(text, encoding="utf-8")
    return str(dru)
