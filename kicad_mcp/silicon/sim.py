"""A chip of the user's own in Python: the library Renode loads, driven pin by pin. What a chip's test.py is written with.

    from kicad_mcp.silicon.sim import ChipSim
    with ChipSim("path/to/chip.json") as chip:
        chip.set("A", 1)
        chip.run(10)                    # clocks of the chip
        assert chip.get("IRQ_N") == 1
        reply = chip.spi([0x80, 0])     # CS low, the bytes, CS high; the bytes that came back

ChipSim(..., trace="waves.vcd") writes every pin and register over time, for a waveform viewer (GTKWave, Surfer).
"""
from __future__ import annotations

import ctypes
from pathlib import Path

from .build import Built, build
from .description import load

RESET_CLOCKS = 8        # how long the reset pin is held at the start; model.cs does the same


class ChipError(RuntimeError):
    """The chip's Verilog ended the simulation: $stop, $finish, a failed assertion, or a loop that never settles."""


class ChipSim:
    def __init__(self, chip, trace: str | Path | None = None):
        """chip: a chip.json (or its folder), or what build() gave. Its reset has been applied when this returns."""
        self.built: Built = chip if isinstance(chip, Built) else build(load(chip), trace=trace is not None)
        self.description = d = self.built.description
        lib = ctypes.CDLL(str(self.built.library))
        lib.chip_new.restype = ctypes.c_void_p
        lib.chip_new.argtypes = [ctypes.c_char_p]
        lib.chip_error.restype = ctypes.c_char_p
        lib.chip_run.restype = ctypes.c_longlong
        h, i, n = ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong
        for name, args in (("free", [h]), ("error", [h]), ("get", [h, i]), ("given", [h, i]), ("set", [h, i, i]), ("run", [h, n]), ("trace", [h, ctypes.c_char_p])):
            getattr(lib, f"chip_{name}").argtypes = args
        self._lib, self._h = lib, lib.chip_new(str(d.folder).encode())
        if trace is not None:
            self._did(lib.chip_trace(self._h, str(trace).encode()))
        self._spi = {k: self.built.number(getattr(d.spi, k)) for k in ("sck", "mosi", "miso", "cs")} if d.spi else None
        if self._spi:
            self._put(self._spi["cs"], 1)
            self._put(self._spi["sck"], d.spi.mode >> 1)
        if d.reset:
            self.set(d.reset, 1 - d.reset_active)       # first off, so that there is an edge
            self.set(d.reset, d.reset_active)
            self.run(RESET_CLOCKS)
            self.set(d.reset, 1 - d.reset_active)
            self.run(1)

    def close(self):
        if self._h:
            self._lib.chip_trace(self._h, None)
            self._lib.chip_free(self._h)
            self._h = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _did(self, result: int) -> int:
        if result < 0:
            raise ChipError(f"{self.description.part}: {self._lib.chip_error(self._h).decode(errors='replace')}")
        return result

    def _put(self, pin: int, level: int):
        self._did(self._lib.chip_set(self._h, pin, int(bool(level))))

    def set(self, pin: str, level: int):
        """Put an input at 0 or 1. The chip sees it at once; what is clocked in it, at the next clock."""
        n = self.built.number(pin)
        if self.built.pins[n].output:
            raise ValueError(f"{pin} is an output of {self.description.part}")
        self._put(n, level)

    def get(self, pin: str) -> int:
        """The level on a pin. On an inout it is the chip's own while it drives it, and otherwise what set put there."""
        return self._lib.chip_get(self._h, self.built.number(pin))

    def drives(self, pin: str) -> bool:
        """Whether the chip drives an inout now: then the pin doesn't follow what is put there from outside."""
        n = self.built.number(pin)
        if not self.built.pins[n].inout:
            raise ValueError(f"{pin} is no inout of {self.description.part}")
        given, follows = self._lib.chip_given(self._h, n), []
        for level in (1 - given, given):
            self._put(n, level)
            follows.append(self._lib.chip_get(self._h, n) == level)
        return not all(follows)

    def run(self, clocks: int):
        while clocks > 0:
            clocks = self._did(self._lib.chip_run(self._h, clocks))

    def run_until_change(self, clocks: int) -> int:
        """Run until an output changes (MISO aside) or for `clocks`; returns the clocks run."""
        return clocks - self._did(self._lib.chip_run(self._h, clocks))

    def spi(self, data) -> bytes:
        """One SPI transfer at the description's mode and rate."""
        self.select(True)
        out = bytes(self.spi_byte(b) for b in data)
        self.select(False)
        return out

    def select(self, on: bool):
        if not self._spi:
            raise ValueError(f"{self.description.part} has no spi in its description")
        half = self.description.spi_half
        if not on:
            self.run(half)              # after the last edge of SCK
        self._put(self._spi["cs"], not on)
        self.run(half)

    def spi_byte(self, value: int) -> int:
        s, half, got = self._spi, self.description.spi_half, 0
        idle, late = self.description.spi.mode >> 1, self.description.spi.mode & 1
        for i in range(7, -1, -1):
            if late:
                self._put(s["sck"], 1 - idle)
            self._put(s["mosi"], value >> i & 1)
            self.run(half)
            got = got << 1 | self._lib.chip_get(self._h, s["miso"])     # as it is when the edge that samples comes
            self._put(s["sck"], idle if late else 1 - idle)
            self.run(half)
            if not late:
                self._put(s["sck"], idle)
        return got
