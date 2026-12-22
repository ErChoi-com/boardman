"""DRC and ERC through kicad-cli (exports and renders are in exports.py)."""
from __future__ import annotations

import json
from pathlib import Path

from . import storage
from .app import check_not_open, cli, mcp


@mcp.tool()
def run_drc(board_path: str, max_items: int = 25, refill_zones: bool = False) -> dict:
    """Design-rule check. Returns counts plus the first violations with their location and items.
    Zones are checked as last filled; refill_zones=True refills and saves them first in the same
    kicad-cli run (cheaper than fill_zones followed by run_drc). When the project has a schematic,
    the board is also compared with it (schematic_parity: footprints, fields and attributes that
    'Update PCB from Schematic' would change; parity_details lists them)."""
    out = Path(board_path).with_suffix(".drc.json")
    extra, written = [], [out]
    if Path(board_path).with_suffix(".kicad_sch").exists():
        extra.append("--schematic-parity")
    if refill_zones:
        check_not_open(board_path)
        extra += ["--refill-zones", "--save-board"]  # keep --schematic-parity
        written += [Path(board_path).with_suffix(e) for e in (".kicad_pcb", ".kicad_pro", ".kicad_prl")]
    with storage.external(*written):
        cli("pcb", "drc", "--format", "json", "--severity-all", "--units", "mm", *extra, "-o", str(out), board_path)
    rep = json.loads(out.read_text(encoding="utf-8"))

    def brief(v):
        items = v.get("items", [])
        return {"type": v.get("type"), "severity": v.get("severity"), "description": v.get("description"),
                "items": [i.get("description") for i in items][:3],
                "at_mm": [items[0]["pos"]["x"], items[0]["pos"]["y"]] if items and "pos" in items[0] else None}

    viol = rep.get("violations", [])
    unc = rep.get("unconnected_items", [])
    return {"violations": len(viol), "unconnected": len(unc),
            "schematic_parity": len(rep.get("schematic_parity", [])),
            "details": [brief(v) for v in viol[:max_items]],
            "unconnected_details": [brief(v) for v in unc[:max_items]],
            **({"parity_details": [brief(v) for v in rep.get("schematic_parity", [])[:max_items]]}
               if "--schematic-parity" in extra else {}),
            "report": str(out)}


@mcp.tool()
def run_erc(schematic_path: str, max_items: int = 25) -> dict:
    """Electrical-rule check on the whole project (root sheet and every sub-sheet), whichever sheet
    you pass."""
    from .hierarchy import project_root
    schematic_path = str(project_root(schematic_path))
    out = Path(schematic_path).with_suffix(".erc.json")
    with storage.external(out):
        cli("sch", "erc", "--format", "json", "--severity-all", "--units", "mm", "-o", str(out), schematic_path)
    rep = json.loads(out.read_text(encoding="utf-8"))
    viol = [v for s in rep.get("sheets", []) for v in s.get("violations", [])]
    return {"violations": len(viol), "report": str(out),
            "details": [{"type": v.get("type"), "severity": v.get("severity"),
                         "description": v.get("description"),
                         "items": [i.get("description") for i in v.get("items", [])][:3]}
                        for v in viol[:max_items]]}
