"""The board's own KiCad sheets: their drawing as KiCad makes it, and where each net's wires and each part is on it."""
from __future__ import annotations

import re
import shutil
from functools import cached_property
from pathlib import Path

from ....sch import schematic
from ....sch.netlist import parts_and_nets
from ....sch.sch_project_more import _Conn, _kicad_refs, _symbol_boxes, _union
from ....sch.sheets import tree
from ..pane import Pane


class SchematicPane(Pane):
    name, title, order = "schematic", "Schematic", 10

    @cached_property
    def _drawings(self) -> dict[str, Path]:
        """KiCad's own drawing of each sheet: name -> file."""
        from ....app import cli
        out = Path(self.bench.dir) / "sheets"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        cli("sch", "export", "svg", "--exclude-drawing-sheet", "--no-background-color", "-o", str(out), str(self.bench.schematic))
        return {f.stem: f for f in out.glob("*.svg")}

    @cached_property
    def _net_of(self) -> dict[str, str]:
        """'U1.7' -> its net, as KiCad's netlist has it."""
        return {f"{ref}.{pin}": net.lstrip("/") for net, pins in parts_and_nets(self.bench.schematic)[1].items() for ref, pin, *_ in pins}

    def ground(self):
        sheets, names = [], {}
        for s in tree(Path(self.bench.schematic)):
            names[s["path"]] = names[s["path"].rpartition("/")[0]] + "-" + s["name"] if s["depth"] else Path(self.bench.schematic).stem
            f = self._drawings.get(names[s["path"]])
            if f:
                sheets.append({"name": s["name"] if s["depth"] else Path(self.bench.schematic).stem, "file": f.stem, **self._places(s, f)})
        return {"sheets": sheets, "pins": {p: q["net"].lstrip("/") for p, q in self.bench.plan["pins"].items()}, "chip": self.bench.plan["mcu"], "top": self.bench.top}

    def _places(self, sheet: dict, drawing: Path) -> dict:
        """The sheet's size, its nets' wires and its parts' outlines, in the drawing's millimetres."""
        size = [float(x) for x in re.search(r'viewBox="([^"]+)"', drawing.read_text(encoding="utf-8")[:2000])[1].split()]
        sch = schematic.Sch(str(sheet["file"]))
        refs = _kicad_refs(sch, sheet["path"])
        c = _Conn(sch, by_name=True, refs=refs)
        net = {c.find(node): n for p, node, power in c.pins if (n := self._net_of.get(p["pin"]))}
        wires, ends = {}, {}
        for node, a, b in c.wires:
            if n := net.get(c.find(node)):
                wires.setdefault(n, []).append([*a, *b])
        for p, node, _ in c.pins:
            if n := net.get(c.find(node)):
                ends.setdefault(n, []).append([p["x_mm"], p["y_mm"]])
        return {"box": size, "wires": wires, "ends": ends, "parts": {ref: _union(boxes) for ref, _, boxes in _symbol_boxes(sch, refs) if not ref.startswith("#")}}

    def more(self, name):
        f = self._drawings.get(name)
        return (f.read_bytes(), "image/svg+xml") if f else None
