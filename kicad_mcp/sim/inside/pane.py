"""One way to look at the line of events. What it draws on comes from here, once; the drawing is bench_ui/panes/<name>.js."""
from __future__ import annotations

import abc


class Pane(abc.ABC):
    name = ""                       # of its script too
    title = ""
    order = 50                      # its place on the page, from the left

    def __init__(self, bench, about: dict):
        """about: what the sources know of this run that doesn't change (Source.about)."""
        self.bench, self.about = bench, about

    @abc.abstractmethod
    def ground(self) -> dict:
        """What it draws on: a sheet, a list of blocks. Asked once, when the page opens it."""

    def more(self, name: str) -> tuple[bytes, str] | None:
        """A file its script asks for by name, too large for ground(): (bytes, type)."""
        return None
