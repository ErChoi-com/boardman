"""DRC and ERC through kicad-cli (exports and renders are in exports.py)."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from ..answer import first
from ..app import check_not_open, cli, mcp

PARITY_KINDS = ("missing_footprint", "extra_footprint", "duplicate_footprints", "net_conflict",
                "footprint_symbol_mismatch", "footprint_symbol_field_mismatch")
SILK_KINDS = ("silk_over_copper", "silk_overlap", "silk_edge_clearance")
# what KiCad 10 calls an error in a new project: one set to 'ignore' is a fault nobody will hear of
DRC_ERROR_KINDS = ("annular_width", "clearance", "copper_edge_clearance", "courtyards_overlap", "creepage",
                   "diff_pair_gap_out_of_range", "diff_pair_uncoupled_length_too_long", "drill_out_of_range",
                   "footprint", "hole_clearance", "invalid_outline", "item_on_disabled_layer",
                   "items_not_allowed", "length_out_of_range", "malformed_courtyard", "microvia_drill_out_of_range", "npth_inside_courtyard",
                   "pth_inside_courtyard", "shorting_items", "skew_out_of_range", "solder_mask_bridge", "starved_thermal",
                   "text_on_edge_cuts", "through_hole_pad_without_hole", "too_many_vias", "track_angle",
                   "track_on_post_machined_layer", "track_segment_length", "track_width", "tracks_crossing",
                   "unconnected_items", "unresolved_variable", "zones_intersect")
ERC_ERROR_KINDS = ("bus_definition_conflict", "bus_entry_needed", "bus_to_bus_conflict", "bus_to_net_conflict", "conflicting_netclasses",
                   "different_unit_footprint", "different_unit_net", "duplicate_reference", "duplicate_sheet_names",
                   "extra_units", "hier_label_mismatch", "label_dangling", "missing_power_pin", "multiple_net_names", "pin_not_connected",
                   "pin_not_driven", "pin_to_pin", "power_pin_not_driven", "unannotated", "unit_value_mismatch", "unresolved_variable",
                   "wire_dangling")


def _not_compared(board: Path, said: str, out: Path) -> str | None:
    """Why KiCad did not compare the board with its schematic, or None when it did. kicad-cli exits
    0 with an empty parity list when it could not read the schematic; it then prints two 'Found <n>
    ...' totals (violations, unconnected) and not the third, whatever the language."""
    if not board.with_suffix(".kicad_sch").exists():
        return f"no schematic beside the board ({board.stem}.kicad_sch)"
    lines = [ln.strip() for ln in said.splitlines() if str(out) not in ln]
    if sum(bool(re.search(r"(?<!\S)\d+(?!\S)", ln)) for ln in lines) < 3:
        return f"KiCad could not compare the board with {board.stem}.kicad_sch: {' '.join(lines)}"
    return None


def _ignored(design: Path, kinds: tuple, *where: str) -> list[str]:
    """Those of kinds the project sets to 'ignore', which takes them out of KiCad's report altogether."""
    try:
        sev = json.loads(design.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
        for k in (*where, "rule_severities"):
            sev = sev[k]
        return [k for k in kinds if sev.get(k) == "ignore"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def not_reported(kinds: list[str]) -> str | None:
    """The reason a check that relies on these ignored kinds was not made, None for no kinds."""
    return f"the project sets {', '.join(kinds)} to 'ignore', so KiCad does not report them" if kinds else None


@mcp.tool()
def run_drc(board_path: str, max_items: int = 25, refill_zones: bool = False, severity: str = "all",
            types: list[str] | None = None) -> dict:
    """Design-rule check. Returns counts plus the first violations with their location and items.
    Zones are checked as last filled; refill_zones=True refills and saves them first in the same
    kicad-cli run (cheaper than fill_zones followed by run_drc). When the project has a schematic,
    the board is also compared with it (schematic_parity: footprints, fields and attributes that
    'Update PCB from Schematic' would change; parity_details lists them, unless types names other kinds). schematic_parity is None
    when they could not be compared; schematic_parity_not_checked then says why (also when the project
    turns some of the comparison off). ignored_by_project lists the kinds of fault the project's severities
    hide: KiCad says nothing about them, found or not.
    severity ('error', 'warning' or 'excluded') and types (['clearance', ...]) pick the violations in details, which
    then also have their index in the report (for exclude_drc_violations) and each item's uuid and position."""
    chosen = severity != "all" or types is not None
    picked([], severity, types)
    out = Path(board_path).with_suffix(".drc.json")
    extra = []
    if Path(board_path).with_suffix(".kicad_sch").exists():
        extra.append("--schematic-parity")
    if refill_zones:
        check_not_open(board_path)
        extra += ["--refill-zones", "--save-board"]  # keep --schematic-parity
    said = cli("pcb", "drc", "--format", "json", "--severity-all", "--units", "mm", *extra, "-o", str(out), board_path)
    rep = json.loads(out.read_text(encoding="utf-8"))
    viol = rep.get("violations", [])
    rows = sorted(picked(viol, severity, types), key=lambda iv: iv[1].get("severity") != "error")
    unc = rep.get("unconnected_items", [])
    parity = rep.get("schematic_parity", [])
    blind = _not_compared(Path(board_path), said, out)
    off = _ignored(Path(board_path), DRC_ERROR_KINDS + SILK_KINDS + PARITY_KINDS, "board", "design_settings")
    gap = blind or not_reported([k for k in off if k in PARITY_KINDS])
    return {"violations": len(viol), "unconnected": len(unc),
            "schematic_parity": None if blind else len(parity),
            **({"schematic_parity_not_checked": gap} if gap else {}),
            "by_type": dict(Counter(v.get("type") for v in viol).most_common()),
            **({"picked": len(rows)} if chosen else {}),
            "details": first([violation_row(i, v) if chosen else brief(v) for i, v in rows], max_items),
            "unconnected_details": first([brief(v) for v in unc], max_items),
            **({"ignored_by_project": off} if off else {}),
            **({} if blind or types is not None and not {v.get("type") for v in parity} & set(types) else {"parity_details": first([brief(v) for v in parity], max_items)}),
            "report": str(out)}


def brief(v: dict) -> dict:
    """One violation in a line."""
    items = v.get("items", [])
    return {"type": v.get("type"), "severity": v.get("severity"), **({"excluded": True} if v.get("excluded") else {}), "description": v.get("description"), **_items(items),
            "at_mm": [items[0]["pos"]["x"], items[0]["pos"]["y"]] if items and "pos" in items[0] else None}


def counts(v: dict) -> bool:
    """Whether a message of run_erc or run_drc is an error that nobody excluded in KiCad."""
    return v.get("severity") == "error" and not v.get("excluded")


def picked(violations: list, severity: str = "all", types: list[str] | None = None) -> list[tuple]:
    """(index in the report, violation) of those with this severity and one of these types."""
    if severity not in ("all", "error", "warning", "excluded"):
        raise ValueError("severity must be all, error, warning or excluded")
    if types is not None and (not isinstance(types, list) or not all(isinstance(t, str) for t in types)):
        raise TypeError("types must be a list of violation type names")
    out = []
    for i, v in enumerate(violations):
        excluded = bool(v.get("excluded"))
        if (not types or v.get("type") in types) and (severity == "all" or severity == "excluded" and excluded
                                                      or not excluded and v.get("severity") == severity):
            out.append((i, v))
    return out


def violation_row(i: int, v: dict) -> dict:
    """One violation in full."""
    return {"index": i, "type": v.get("type"), "severity": v.get("severity"), "excluded": bool(v.get("excluded")),
            "comment": v.get("comment"), "description": v.get("description"),
            "items": [{"description": it.get("description"), "uuid": it.get("uuid"),
                       "at_mm": [it["pos"]["x"], it["pos"]["y"]] if "pos" in it else None}
                      for it in v.get("items", [])]}


def _items(items: list) -> dict:
    """What a violation is about."""
    return {"items": [i.get("description") for i in items]}


def _same_message(a: dict, b: dict) -> bool:
    """Whether two ERC entries are about the same things. Where several labels carry one name KiCad picks any of them,
    another on the next run (seen on Windows), so there one item in common and the same names are enough."""
    if a.get("type") != b.get("type"):
        return False
    ids, says = ([{i.get(k) for i in v.get("items", [])} for v in (a, b)] for k in ("uuid", "description"))
    return ids[0] == ids[1] or (a.get("type") == "multiple_net_names" and bool(ids[0] & ids[1]) and says[0] == says[1])


@mcp.tool()
def run_erc(schematic_path: str, max_items: int = 25, severity: str = "all") -> dict:
    """Electrical-rule check on the whole project (root sheet and every sub-sheet), whichever sheet
    you pass. severity ('error', 'warning' or 'excluded') picks what details shows; by_severity counts them all.
    ignored_by_project lists the kinds of error the project's severities hide."""
    from ..sch.hierarchy import project_root
    picked([], severity, None)
    schematic_path = str(project_root(schematic_path))
    out = Path(schematic_path).with_suffix(".erc.json")
    cli("sch", "erc", "--format", "json", "--severity-all", "--units", "mm", "-o", str(out), schematic_path)
    rep = json.loads(out.read_text(encoding="utf-8"))
    viol = [v for s in rep.get("sheets", []) for v in s.get("violations", [])]
    # kicad-cli lists an exclusion as an entry of its own and still reports the violation it excludes beside it
    meant = [v for v in viol if v.get("excluded")]
    live = [v for v in viol if not v.get("excluded")]
    viol = [{**v, "excluded": True} if any(_same_message(v, m) for m in meant) else v
            for v in viol if not (v.get("excluded") and any(_same_message(v, x) for x in live))]
    off = _ignored(Path(schematic_path), ERC_ERROR_KINDS, "erc")
    kind = lambda v: "excluded" if v.get("excluded") else v.get("severity")      # noqa: E731
    shown = [v for v in viol if severity in ("all", kind(v))]
    return {"violations": len(viol), "by_severity": dict(Counter(map(kind, viol))), "report": str(out), **({"ignored_by_project": off} if off else {}),
            "details": first([{"type": v.get("type"), "severity": v.get("severity"),
                               **({"excluded": True} if v.get("excluded") else {}),
                               "description": v.get("description"), **_items(v.get("items", []))}
                              for v in sorted(shown, key=lambda v: v.get("severity") != "error")], max_items)}
