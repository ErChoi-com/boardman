"""KiCad's own check of a board file, asked once for each state of the file."""
from __future__ import annotations

import hashlib
import json
import tempfile
import time
from collections import OrderedDict
from pathlib import Path

from ..kicad import env
from ..mcp.registry import ToolError


def board_path(pr) -> Path:
    return pr.pcb


_REPORTS: OrderedDict[str, str] = OrderedDict()       # what KiCad said of the last boards it checked, by what is in their files


def _state(pcb: Path, parity: bool) -> str:
    h = hashlib.sha256(b"parity" if parity else b"")
    for f in (pcb, pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_dru"), pcb.with_name("fp-lib-table"),
              *(sorted(pcb.parent.rglob("*.kicad_sch")) if parity else ())):
        h.update(f.read_bytes() if f.exists() else b"-")
    return h.hexdigest()


_FILLED: OrderedDict[str, None] = OrderedDict()       # boards whose pours are as KiCad fills them, in the same way


def _teardrops(pcb: Path) -> bool:
    return any(b"(enabled yes)" in part[:400] for part in pcb.read_bytes().split(b"(teardrops")[1:])


LAST_CHECK_S = [0.0]                 # how long KiCad took over the last board it checked, its pours filled for it
UNFILLED = 1.7                       # ... that is so many times what it takes where they are filled already


def mark_filled(pcb: Path) -> None:
    """The pours in this file have just been filled by KiCad, nothing was changed since."""
    _FILLED[_state(Path(pcb), False)] = None
    while len(_FILLED) > 64:
        _FILLED.popitem(last=False)


def report(pcb: Path, parity: bool = False) -> dict:
    """KiCad's check of a board file, its pours filled for it (the file stays as it is) unless they are known to be. A board that was checked before,
    in this folder or another, isn't checked again: on a large one that takes KiCad 5 to 15 seconds, and a run asks after the same board several times."""
    pcb = Path(pcb)
    key = _state(pcb, parity)
    if key not in _REPORTS:
        # (with teardrops on, filling for the check also makes them anew)
        fill = (key if not parity else _state(pcb, False)) not in _FILLED or _teardrops(pcb)
        with tempfile.TemporaryDirectory(prefix="kmcp-drc-") as tmp:
            rep = Path(tmp) / "drc.json"
            begun = time.monotonic()
            r = env.run(["pcb", "drc", "--format", "json", "--units", "mm", "--severity-all", *(["--refill-zones"] if fill else []), "-o", str(rep),
                         *(["--schematic-parity"] if parity else []), str(pcb)], timeout=600)
            if not rep.exists():
                raise ToolError(f"kicad-cli pcb drc failed: {(r.stderr or r.stdout).strip()[-600:]}")
            _REPORTS[key] = rep.read_text(encoding="utf-8")
            LAST_CHECK_S[:] = [(time.monotonic() - begun) * (1.0 if fill else UNFILLED)]
        while len(_REPORTS) > 8:
            _REPORTS.popitem(last=False)
    _REPORTS.move_to_end(key)
    return json.loads(_REPORTS[key])


def filled(pcb: Path, fill) -> None:
    """fill() fills the board's pours in its file, if they aren't. The check fills them for itself, so what it said of the board before holds after too."""
    was = _state(Path(pcb), False)
    if was in _FILLED:
        return
    fill()
    mark_filled(pcb)
    if was in _REPORTS:
        _REPORTS[_state(Path(pcb), False)] = _REPORTS[was]


def checked_as_filled(pcb: Path, said: str) -> None:
    """said: KiCad's check of the board as it is, just after its pours were filled. With its pours filled it says the same."""
    _REPORTS[_state(pcb, False)] = said


def drc(pr, parity: bool = True, limit: int = 12) -> dict:
    d = report(pr.pcb, parity and pr.sch.exists())
    viol, unc, par = d.get("violations", []), d.get("unconnected_items", []), d.get("schematic_parity", [])
    out = {"errors": sum(1 for v in viol if v.get("severity") == "error"),
           "warnings": sum(1 for v in viol if v.get("severity") == "warning"),
           "unconnected": len(unc), **({"parity": len(par)} if parity else {}), "by_type": {}}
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
