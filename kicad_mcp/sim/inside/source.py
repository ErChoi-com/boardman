"""What a source of events is, and which ones there are."""
from __future__ import annotations

import abc
import importlib
import inspect
import pkgutil
from dataclasses import dataclass

from .events import Batch


@dataclass(frozen=True)
class Run:
    """What the bench has going: its bench.Bench, and the co-simulation the board's circuit is in, if it is."""
    bench: object
    circuit: object = None

    @property
    def key(self) -> tuple:
        """Of this moment: another one later means another simulator, and whoever listened to the old one has to begin anew."""
        return self.bench, self.bench.backend.process, self.circuit


class Source(abc.ABC):
    """Tells what happens in one part of a run. open() and close() are called between two steps; closed, it costs the run nothing."""
    order = 50                      # among events of the same moment, the lower source's come first

    def __init__(self, run: Run):
        self.run = run
        self.cannot: list[str] = []         # what of its part it can't tell, for the user
        self.about: dict = {}               # what the panes need of it that doesn't change; known once it is open

    @classmethod
    @abc.abstractmethod
    def fits(cls, run: Run) -> bool:
        """Whether it has something to tell of this run."""

    @abc.abstractmethod
    def open(self) -> None: ...

    @abc.abstractmethod
    def close(self) -> None: ...

    @abc.abstractmethod
    def take(self) -> Batch:
        """What happened since the last take() or open()."""

    def given(self, address: str, value) -> None:
        """Someone changed an input of the bench (bench_signals' address)."""


def classes(package: str, base: type) -> list[type]:
    """The finished classes of a kind in the modules of a package, by their module's name."""
    home = importlib.import_module(package, __package__)
    found = []
    for m in sorted(m.name for m in pkgutil.iter_modules(home.__path__)):
        module = importlib.import_module(f"{home.__name__}.{m}")
        found += [c for _, c in inspect.getmembers(module, inspect.isclass) if issubclass(c, base) and not inspect.isabstract(c) and c.__module__ == module.__name__]
    return found
