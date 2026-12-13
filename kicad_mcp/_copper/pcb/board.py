"""Shim for copper's pcb.board: drc() in copper's result shape."""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from ..kicad import env
from ..mcp.registry import ToolError


def board_path(pr) -> Path:
    return pr.pcb


def drc(pr, parity: bool = True, refill: bool = True, limit: int = 12, save_refill: bool = False,
        record: bool = True) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="kmcp-drc-"))
    try:
        rep = tmp / "drc.json"
        args = ["pcb", "drc", "--format", "json", "--units", "mm", "--severity-all", "-o", str(rep)]
        if parity and pr.sch.exists():
            args.append("--schematic-parity")
        if refill:
            args.append("--refill-zones")
            if save_refill:
                args.append("--save-board")
        r = env.run(args + [str(pr.pcb)], timeout=600)
        if not rep.exists():
            raise ToolError(f"kicad-cli pcb drc failed: {(r.stderr or r.stdout).strip()[-600:]}")
        d = json.loads(rep.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    viol, unc, par = d.get("violations", []), d.get("unconnected_items", []), d.get("schematic_parity", [])
    out = {"errors": sum(1 for v in viol if v.get("severity") == "error"),
           "warnings": sum(1 for v in viol if v.get("severity") == "warning"),
           "unconnected": len(unc), "parity": len(par), "by_type": {}}
    for v in viol:
        k = f"{v.get('severity')}:{v.get('type')}"
        out["by_type"][k] = out["by_type"].get(k, 0) + 1

    def brief(v):
        items = v.get("items", [])
        e = {"severity": v.get("severity"), "type": v.get("type"), "message": v.get("description"),
             "items": [i.get("description") for i in items][:3]}
        uu = [i.get("uuid") for i in items[:3] if i.get("uuid")]
        if uu:
            e["uuids"] = uu
        if items and items[0].get("pos"):
            e["at"] = [items[0]["pos"].get("x"), items[0]["pos"].get("y")]
        return e
    errs = sorted(viol, key=lambda v: 0 if v.get("severity") == "error" else 1)
    out["top"] = [brief(v) for v in errs[:limit]]
    if unc:
        out["unconnected_top"] = [brief(v) for v in unc[:limit]]
    if par:
        out["parity_top"] = [brief(v) for v in par[:limit]]
    return out
