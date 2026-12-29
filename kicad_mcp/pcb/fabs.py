"""The board fabs, as data: data/fabs.json, and a project's own boardman_fabs.json beside the board, which adds a fab
or changes one here field by field. Nothing else in the code names a fab's numbers or formats.

An entry: name; source (the fab's own page and when it was read); preset (what set_design_rules gives a project); limits
(what it can make, by copper layers and weight: the largest layers not over the board's counts, up to most_layers); silk
(text_mm, stroke_mm at least); order (what fab_package writes: assembly, bom and cpl columns, sides, rotations, notes).
What an entry leaves out is not checked or not supported, and is told by that name."""
from __future__ import annotations

import json
from pathlib import Path

DATA = Path(__file__).parents[1] / "data" / "fabs.json"
OWN = "boardman_fabs.json"
DEFAULT = "jlcpcb"      # the one whose limits are the most complete here; every tool that uses it takes another
PLAIN_ORDER = {"assembly": True, "bom": ["Comment", "Designator", "Footprint", "Part Number"],
               "cpl": ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"], "sides": {"top": "top", "bottom": "bottom"},
               "rotations": False, "notes": []}
_BOARD = {"min_clearance_mm", "min_track_width_mm", "min_via_diameter_mm", "min_via_annular_width_mm", "min_through_hole_mm",
          "min_hole_clearance_mm", "min_hole_to_hole_mm", "min_copper_edge_clearance_mm"}
_FIELDS = {     # field -> the names it may hold; None: a plain value
    "name": None, "source": None, "notes": None, "most_layers": None, "preset": _BOARD | {"min_silk_clearance_mm"},
    "limits": _BOARD | {"layers", "oz", "part_ring_mm", "part_hole_to_track_mm", "part_hole_to_inner_mm",
                        "part_hole_to_hole_mm", "smd_pad_gap_mm"},
    "silk": {"text_mm", "stroke_mm"}, "order": {*PLAIN_ORDER, "cheapest_up_to_mm"}}


def _merged(name: str, entry, onto: dict, where) -> dict:
    """entry over onto, preset, silk and order name by name; a name nothing reads is refused, or it would pass for a
    check that was made."""
    if not isinstance(entry, dict) or set(entry) - set(_FIELDS):
        raise ValueError(f"{where}: {name!r} must be an object with some of {sorted(_FIELDS)}")
    out = {"name": name, **onto, **entry}
    for field, known in _FIELDS.items():
        if known is None or field not in entry:
            continue
        rows = entry[field] if field == "limits" else [entry[field]]
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError(f"{where}: {name}.{field} must be {'a list of objects' if field == 'limits' else 'an object'}")
        for r in rows:
            if set(r) - known:
                raise ValueError(f"{where}: {name}.{field} has {sorted(set(r) - known)}; it may hold {sorted(known)}")
            if field == "limits" and not {"layers", "oz"} <= set(r):
                raise ValueError(f"{where}: each row of {name}.limits needs layers and oz, the board it is for")
        if field != "limits":
            out[field] = {**onto.get(field, {}), **entry[field]}
    return out


def fabs(board_path: str | Path | None = None) -> dict[str, dict]:
    """{fab: its entry}, those of the board's project included."""
    out = json.loads(DATA.read_text(encoding="utf-8"))
    own = Path(board_path).parent / OWN if board_path else None
    if own and own.is_file():
        try:
            mine = json.loads(own.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ValueError(f"{own} is not valid JSON: {e}") from e
        for name, entry in mine.items() if isinstance(mine, dict) else [(str(own), None)]:
            out[name.lower()] = _merged(name, entry, out.get(name.lower(), {}), own)
    return out


def fab(name: str, board_path: str | Path | None = None, needs: str | None = None) -> dict:
    """One fab's entry. needs: a field it must have for what is asked of it."""
    every = fabs(board_path)
    have = sorted(n for n, e in every.items() if not needs or e.get(needs))
    if name.lower() not in every:
        raise ValueError(f"unknown fab {name!r}; choose from {have}, or describe it in {OWN} beside the board")
    if needs and not every[name.lower()].get(needs):
        raise ValueError(f"fab {name!r} has no {needs} on record; {have} have, or add it in {OWN} beside the board")
    return every[name.lower()]


def order(entry: dict) -> dict:
    """What fab_package writes for a fab: its own formats, plain ones where it names none."""
    return {**PLAIN_ORDER, **entry.get("order", {})}
