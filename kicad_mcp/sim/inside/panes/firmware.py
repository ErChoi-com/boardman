"""The firmware: the function and source line at work, and the calls that led there."""
from __future__ import annotations

from ..pane import Pane


class FirmwarePane(Pane):
    name, title, order = "firmware", "Firmware", 30

    def ground(self):
        code = self.about.get("code")
        return {"name": code.elf.path.name if code else "", "interrupts": self.about.get("interrupts", {})}

    def more(self, name):
        text = self.about["code"].source(name) if "code" in self.about else None
        return None if text is None else (text.encode("utf-8"), "text/plain")
