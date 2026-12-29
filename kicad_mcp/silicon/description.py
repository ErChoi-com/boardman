"""chip.json: what boardman needs to know of a chip that its Verilog doesn't say.

  part     the part number its symbol has on a schematic (letters and digits, a letter first)
  top      the Verilog module that is the whole chip; its ports are the chip's pins. A port of several bits is as many
           pins: btn[1:0] is BTN1 and BTN0
  sources  the Verilog files, in this folder or below it
  clock    {pin, hz}: the input that is the chip's clock, and its frequency
  reset    optional {pin, active: low | high}: held active for the chip's first clocks
  must     optional {"R1": what the chip must do, in a sentence, "R2": ...}. A test says in its name which it is about,
           test_r1_a_press_counts_once; one without a test keeps the chip from passing
  spi      optional {sck, mosi, miso, cs, mode: 0..3, hz}: the pins of an SPI peripheral and the clock rate the chip is
           simulated at (or just below, in whole clocks of the chip). cs is active low
  blocks   optional: the ready blocks it is made of; registers, number and events are what boardman made of them (blocks.py)
  block    of a chip that is itself such a block: what of it goes where (blocks.py)
  kit      optional: the chip kit that a layout uses, by LibreLane's name for it (gf180mcuD, sky130A, ihp-sg13g2 ...), and
  cells    optional: the cell library in it. Left out: DEFAULT_KIT, and the library that the kit itself starts with
  maker    optional: who makes the whole chip, and its size: "wafer.space", "Tiny Tapeout:1x2" (see makers.py)
  layout   optional settings for LibreLane, by its own names, such as {"FP_CORE_UTIL": 40}: see layout.py
  fpga     optional {device, pins: {chip pin: package pin}}: the FPGA it is fitted to (see fpga_families.py), and where its
           pins go (a number, or a ball's name such as "K9"). fpga.py adds made_from to the one it writes
Pin names are compared as the symbol's are: case and punctuation don't count, so RST_N is rst_n.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

PART = re.compile(r"[A-Za-z][A-Za-z0-9]{3,31}")     # 4 characters: what renode_parts takes as a part number
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")  # names are written into generated code
SPI_PINS = ("sck", "mosi", "miso", "cs")
SUFFIXES = (".v", ".sv")
MAX_HZ = 1_000_000_000
DEFAULT_KIT = "gf180mcuD"       # 5 V logic, as most boards with a microcontroller of 3.3 to 5 V can use without a level shifter
NUMBER = re.compile(r"R[1-9][0-9]{0,2}")          # of a sentence in must
KIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")     # it becomes a folder's name and a program's argument


@dataclass(frozen=True)
class Spi:
    sck: str
    mosi: str
    miso: str
    cs: str
    mode: int
    hz: int


@dataclass(frozen=True)
class Description:
    path: Path
    part: str
    top: str
    sources: tuple[Path, ...]
    clock: str
    hz: int
    reset: str | None
    reset_active: int
    spi: Spi | None
    must: dict = field(default_factory=dict, hash=False)
    blocks: dict = field(default_factory=dict, hash=False)
    registers: dict = field(default_factory=dict, hash=False)
    events: dict = field(default_factory=dict, hash=False)
    number: int = 0
    block: dict = field(default_factory=dict, hash=False)
    layout: dict = field(default_factory=dict, hash=False)
    fpga: dict = field(default_factory=dict, hash=False)
    kit: str = DEFAULT_KIT
    cells: str | None = None
    maker: str | None = None

    @property
    def folder(self) -> Path:
        return self.path.parent

    @property
    def spi_half(self) -> int:
        """The chip's clocks in half a period of SCK, rounded up: SCK is never faster than spi.hz. 1 for a chip without SPI."""
        return -(-self.hz // (2 * self.spi.hz)) if self.spi else 1


def pin_key(name: str) -> str:
    """A pin's name with case and punctuation gone, as renode_parts reads a symbol's: ~{CS} is CS, RST_N is RSTN."""
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def _object(v, what: str, required: tuple, optional: tuple = ()) -> dict:
    if not isinstance(v, dict):
        raise ValueError(f"{what} must be an object with {', '.join(required or optional)}, got {v!r}")
    if missing := [k for k in required if k not in v]:
        raise ValueError(f"{what}: missing {', '.join(missing)}")
    if unknown := sorted(set(v) - {*required, *optional}):
        raise ValueError(f"{what}: unknown {', '.join(unknown)}; it takes {', '.join((*required, *optional))}")
    return v


def _name(v, what: str) -> str:
    if not isinstance(v, str) or not IDENTIFIER.fullmatch(v):
        raise ValueError(f"{what} must be a Verilog name (letters, digits and _), got {v!r}")
    return v


def _whole(v, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what} must be a whole number from {lo} to {hi}, got {v!r}")
    return v


def _sources(v, folder: Path) -> tuple[Path, ...]:
    if not isinstance(v, list) or not v or not all(isinstance(s, str) for s in v):
        raise ValueError(f"sources must be a list of Verilog files, got {v!r}")
    out = []
    for s in v:
        f = (folder / s).resolve()
        if not f.is_relative_to(folder):
            raise ValueError(f"source {s!r} is outside the chip's folder {folder}")
        if f.suffix not in SUFFIXES:
            raise ValueError(f"source {s!r}: want a {' or '.join(SUFFIXES)} file")
        if not f.is_file():
            raise FileNotFoundError(f"no source file {f}")
        out.append(f)
    return tuple(out)


def _spi(v, hz: int) -> Spi:
    _object(v, "spi", (*SPI_PINS, "mode", "hz"))
    spi = Spi(*(_name(v[k], f"spi.{k}") for k in SPI_PINS), _whole(v["mode"], "spi.mode", 0, 3), _whole(v["hz"], "spi.hz", 1, MAX_HZ))
    if hz < 2 * spi.hz:
        raise ValueError(f"spi.hz {spi.hz}: the chip's clock of {hz} Hz has no two cycles in one of SCK, so it can't be simulated")
    return spi


def _must(v) -> dict:
    if not isinstance(v, dict) or any(not NUMBER.fullmatch(k) or not isinstance(t, str) or not t.strip() for k, t in v.items()):
        raise ValueError(f'must is an object of numbered sentences, such as {{"R1": "a press counts once the pin has been still for 5 ms"}}, got {v!r}')
    return v


def _fpga(v) -> dict:
    _object(v, "fpga", (), ("device", "pins", "made_from"))
    pins = v.get("pins", {})
    if not isinstance(pins, dict) or any(isinstance(n, bool) or not isinstance(n, (int, str)) for n in pins.values()):
        raise ValueError(f"fpga.pins must be an object of chip pins and package pins, such as {{\"clk\": 35}} or {{\"clk\": \"G2\"}}, got {pins!r}")
    return v


def load(path) -> Description:
    """The chip.json at path (or in the folder path), checked. Whether its pins are the Verilog's is build()'s to check."""
    path = Path(path).resolve()
    if path.is_dir():
        path /= "chip.json"
    if not path.is_file():
        raise FileNotFoundError(f"no chip description at {path}")
    try:
        d = _object(json.loads(path.read_text(encoding="utf-8-sig")), "a chip.json", ("part", "top", "sources", "clock"), ("reset", "must", "blocks", "registers", "number", "events", "block", "spi", "layout", "kit", "cells", "maker", "fpga"))
        if not isinstance(d["part"], str) or not PART.fullmatch(d["part"]):
            raise ValueError(f"part must be 4 to 32 letters and digits, a letter first, got {d['part']!r}")
        clock = _object(d["clock"], "clock", ("pin", "hz"))
        hz = _whole(clock["hz"], "clock.hz", 1, MAX_HZ)
        reset = _object(d["reset"], "reset", ("pin", "active")) if d.get("reset") is not None else None
        if reset and reset["active"] not in ("low", "high"):
            raise ValueError(f"reset.active must be low or high, got {reset['active']!r}")
        out = Description(
            path=path, part=d["part"], top=_name(d["top"], "top"), sources=_sources(d["sources"], path.parent),
            clock=_name(clock["pin"], "clock.pin"), hz=hz, reset=_name(reset["pin"], "reset.pin") if reset else None,
            reset_active=int(bool(reset) and reset["active"] == "high"), spi=_spi(d["spi"], hz) if d.get("spi") is not None else None, must=_must(d.get("must") or {}),
            **{k: d.get(k) or {} for k in ("blocks", "registers", "events", "block")}, number=d.get("number") or 0,
            layout=d.get("layout") or {}, fpga=_fpga(d.get("fpga") or {}), kit=d.get("kit") or DEFAULT_KIT, cells=d.get("cells"), maker=d.get("maker"))
        for key in ("kit", "cells"):
            if (v := getattr(out, key)) is not None and not (isinstance(v, str) and KIT_NAME.fullmatch(v)):
                raise ValueError(f"{key} must be a name like {DEFAULT_KIT}, got {v!r}")
        if out.maker is not None and not isinstance(out.maker, str):
            raise ValueError(f"maker must be a name like \"wafer.space\", with :size after it if you like, got {out.maker!r}")
        if not isinstance(out.layout, dict):
            raise ValueError(f"layout must be an object of LibreLane's settings, got {out.layout!r}")
        roles = [out.clock, *([out.reset] if out.reset else []), *([getattr(out.spi, k) for k in SPI_PINS] if out.spi else [])]
        if len({pin_key(r) for r in roles}) != len(roles):
            raise ValueError(f"one pin has two jobs among clock, reset and spi: {', '.join(roles)}")
    except ValueError as e:                     # JSONDecodeError is one
        raise ValueError(f"{path}: {e}") from None
    return out
