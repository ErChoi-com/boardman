"""The chip: the blocks its simulator has, as that describes them, with the board's pins that each works on."""
from __future__ import annotations

from ..pane import Pane


class ChipPane(Pane):
    name, title, order = "chip", "Chip", 20

    def ground(self):
        plan = self.bench.plan
        return {"name": str(plan["mcu_part"]), "cpu": plan["cpu"], "blocks": self.about.get("blocks", []), "interrupts": self.about.get("interrupts", {}),
                "pins": {p: q["net"].lstrip("/") for p, q in plan["pins"].items()}}
