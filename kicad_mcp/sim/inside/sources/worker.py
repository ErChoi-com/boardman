"""The chip and its firmware in avr8js or rp2040js: data/inside/probe.mjs, in their worker process."""
from __future__ import annotations

from ...bench_worker import WorkerBackend
from ...elf_info import AVR, read_elf
from .probe import ProbeSource


class WorkerSource(ProbeSource):
    @classmethod
    def fits(cls, run):
        return isinstance(run.bench.backend, WorkerBackend)

    def open(self):
        if read_elf(self.run.bench.elf).machine == AVR:
            self.registers = (32, 28, 36)
        super().open()

    def _ask(self, do: str, **what):
        return self.run.bench.backend._call({"op": "inside", "do": do, **what})

    def describe(self):
        return self._ask("describe")

    def start(self, how):
        self._ask("open", **how)

    def drain(self):
        return self._ask("drain")

    def stop(self):
        if self.run.bench.backend.process is not None:
            self._ask("close")
