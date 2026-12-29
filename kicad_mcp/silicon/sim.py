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
import importlib.util
from pathlib import Path

from .build import Built, build
from .description import Description, load

TESTS, TEST_PREFIX = "test.py", "test_"
RESET_CLOCKS = 8        # how long the reset pin is held at the start; model.cs does the same


class ChipError(RuntimeError):
    """The chip's Verilog ended the simulation: $stop, $finish, a failed assertion, or a loop that never settles."""


class ChipSim:
    def __init__(self, chip, trace: str | Path | None = None, seed: int = 1, fault: int = 0, most: float = float("inf")):
        """chip: a chip.json (or its folder), or what build() gave. Its reset has been applied when this returns.
        seed: which random values the registers start with. fault: which planted fault is there (planted.py). most: how much may be done
        with it, in `done`, before it is an error: a chip with a fault can keep a test waiting for ever."""
        self._known: dict = {}
        self.done, self.most, self.looked = 0, most, False      # looked: whether an output was read
        self.built: Built = chip if isinstance(chip, Built) else build(load(chip), trace=trace is not None)
        self.description = d = self.built.description
        lib = ctypes.CDLL(str(self.built.library))
        lib.chip_start.restype = ctypes.c_void_p
        lib.chip_start.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        lib.chip_error.restype = ctypes.c_char_p
        lib.chip_run.restype = ctypes.c_longlong
        h, i, n, all_ = ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong, ctypes.c_ulonglong
        lib.chip_all.restype = all_
        for name, args in (("free", [h]), ("error", [h]), ("get", [h, i]), ("given", [h, i]), ("set", [h, i, i]), ("run", [h, n]), ("trace", [h, ctypes.c_char_p]),
                           ("all", [h, i]), ("put", [h, i, all_, all_])):
            getattr(lib, f"chip_{name}").argtypes = args
        self._lib, self._h = lib, lib.chip_start(str(d.folder).encode(), seed, fault)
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

    def _does(self, much: int):
        self.done += much
        if self.done > self.most:
            raise ChipError(f"{self.description.part}: stopped after {self.most:g} clocks and calls")

    def _put(self, pin: int, level: int):
        self._does(1)
        self._did(self._lib.chip_set(self._h, pin, int(bool(level))))

    def _bits(self, name: str) -> list[int]:
        """The pins that a name means, the lowest bit first: one pin, or all of a port of several bits."""
        if (known := self._known.get(name)) is None:
            on = [i for i, p in enumerate(self.built.pins) if p.port == name]
            known = self._known[name] = sorted(on, key=lambda i: self.built.pins[i].bit) if len(on) > 1 else [self.built.number(name)]
        return known

    def set(self, pin: str, level: int):
        """Put an input at 0 or 1, or a port of several bits at a number. The chip sees it at once; what is clocked in it, at the next clock."""
        on = self._bits(pin)
        if self.built.pins[on[0]].output:
            raise ValueError(f"{pin} is an output of {self.description.part}")
        if len(on) == 1:
            return self._put(on[0], level)
        if not 0 <= level < 1 << len(on):
            raise ValueError(f"{pin} has {len(on)} bits: {level} doesn't fit")
        self._does(1)
        first = min(on)
        self._did(self._lib.chip_put(self._h, first, sum(1 << i - first for i in on), sum((level >> k & 1) << i - first for k, i in enumerate(on))))

    def get(self, pin: str) -> int:
        """The level of a pin, or the number that a port of several bits has. An inout's is the chip's own while it drives it, and otherwise what set
        put there."""
        self._does(1)
        self.looked = True
        on = self._bits(pin)
        if len(on) == 1:
            return self._lib.chip_get(self._h, on[0])
        v = self._lib.chip_all(self._h, first := min(on))
        return sum((v >> i - first & 1) << k for k, i in enumerate(on))

    @property
    def registers(self) -> dict:
        return self.description.registers

    @property
    def events(self) -> dict:
        return self.description.events

    @property
    def number(self) -> int:
        return self.description.number

    def _register(self, name: str, i: int) -> tuple[dict, int, int]:
        if name not in self.registers:
            raise KeyError(f"{self.description.part} has no register {name!r} (it has {', '.join(self.registers) or 'none by name'})")
        r = self.registers[name]
        if not 0 <= i < r["count"]:
            raise IndexError(f"{name} has {r['count']}, so 0 to {r['count'] - 1}: got {i}")
        n = -(-r["bits"] // 8)
        return r, r["address"] + n * i, n

    def read(self, name: str, i: int = 0) -> int:
        """A register of a chip made of blocks, by its name. i: which, of several."""
        r, at, n = self._register(name, i)
        v = int.from_bytes(self.spi([0x80 | at, *[0] * n])[1:], "little")
        return v - (1 << r["bits"]) if r["signed"] and v >> (r["bits"] - 1) else v

    def write(self, name: str, value: int, i: int = 0):
        r, at, n = self._register(name, i)
        if not r["write"]:
            raise ValueError(f"{name} can only be read")
        self.spi([at, *(value & (1 << r["bits"]) - 1).to_bytes(n, "little")])

    def ms(self, much: float):
        """Run for so many milliseconds."""
        self.run(max(1, round(much * self.description.hz / 1000)))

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
        self._does(clocks)
        while clocks > 0:
            clocks = self._did(self._lib.chip_run(self._h, clocks))

    def run_until_change(self, clocks: int) -> int:
        """Run until an output changes (MISO aside) or for `clocks`; returns the clocks run."""
        ran = clocks - self._did(self._lib.chip_run(self._h, clocks))
        self._does(ran + 1)
        self.looked = True
        return ran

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
        self.looked = True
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


def tests_of(desc: Description) -> list[tuple]:
    """[(name, function)] of the chip's test.py, in the order they stand in it."""
    spec = importlib.util.spec_from_file_location("chip_test", desc.folder / TESTS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return [(n, f) for n, f in vars(module).items() if n.startswith(TEST_PREFIX) and callable(f)]
