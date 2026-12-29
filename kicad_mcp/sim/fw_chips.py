"""What a firmware project needs to know of its chip: flash and RAM, which pin carries which serial signal, and for an STM32
ST's own start-up code and register names.

STM32 facts are in data/firmware/stm32.json (written by modelgen/gen/fwdata.py from ST's repositories), the clock enable bits among them. ST's files (Apache-2.0)
aren't part of this project: vendor_files fetches a chip's eight or so from github.com/STMicroelectronics, once, each checked
by its hash, into the folder that fwsim's simulators use. `python -m kicad_mcp.fw_chips` fetches them all, for a computer that
will be offline.
"""
from __future__ import annotations

import functools
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import urllib.request
from pathlib import Path

from .fwsim import chip_for, tools_dir

DATA = Path(__file__).parents[1] / "data" / "firmware"
KB = 1024
# Another AVR with the same registers is another entry here, and one in data/chips/ for its clock and simulator. From avr-libc's iom328p.h
# and iotn85.h: FLASHEND, RAMSTART and RAMEND, the pins from the same files' alternate names. select: a low on this pin, while it is an
# input, ends the SPI master's work. fuses: (from this frequency on, the low fuse for a crystal, started slowly and not divided); the
# datasheets' Clock Sources, 0xF7 being the full-swing oscillator
AVR = {
    "atmega328p": {"flash": 32 * KB, "ram": 2 * KB, "programmer": "m328p", "select": "PB2",
                   "fuses": [(16_000_001, "0xF7"), (8_000_000, "0xFF"), (3_000_000, "0xFD"), (0, "0xFB")], "pins": {
        "PD0": ("USART0", "RX"), "PD1": ("USART0", "TX"), "PC4": ("TWI0", "SDA"), "PC5": ("TWI0", "SCL"),
        "PB3": ("SPI0", "MOSI"), "PB4": ("SPI0", "MISO"), "PB5": ("SPI0", "SCK")}},
    "attiny85": {"flash": 8 * KB, "ram": 512, "programmer": "t85", "select": None, "fuses": [(8_000_000, "0xFF"), (3_000_000, "0xFD"), (0, "0xFB")], "pins": {}},
}
RP2040_RAM = 264 * KB
SOURCE = "https://raw.githubusercontent.com/STMicroelectronics/{repo}/{tag}/{path}"
ARCHIVE = "https://codeload.github.com/STMicroelectronics/{repo}/tar.gz/refs/tags/{tag}"      # all of it, 1 to 5 MB: when single files are refused


@functools.lru_cache(maxsize=1)
def _stm32() -> dict:
    return json.loads((DATA / "stm32.json").read_text(encoding="utf-8"))


def supported() -> str:
    return f"{', '.join(_stm32()['lines'])}; {', '.join(AVR)}; RP2040"


class Chip:
    """One chip: family (stm32, avr, rp2040), name, flash and ram in bytes (None: not known), and what its pins can do."""
    def __init__(self, family: str, name: str, flash: int | None, ram: int | None, note: str | None = None, **facts):
        self.family, self.name, self.flash, self.ram, self.note, self.facts = family, name, flash, ram, note, facts

    def limits(self) -> dict:
        return {"flash": self.flash, "ram": self.ram}

    def functions(self, pin: str) -> list[tuple[str, str, object]]:
        """[(instance, line, how the pin is told)]: ("USART1", "TX", alternate function 7). On an STM32F1 the last is the remap."""
        if self.family == "stm32":
            return [(*signal.split("_"), pins[pin]) for signal, pins in self.facts["pins"].items() if pin in pins]
        if self.family == "avr":
            f = AVR[self.name]["pins"].get(pin)
            return [(*f, None)] if f else []
        n = int(pin.removeprefix("GPIO")) if re.fullmatch(r"GPIO\d+", pin) else 99
        if n > 29:
            return []
        # hardware_gpio in the Pico SDK: each function's lines repeat every four pins, its instances every eight
        out = [(f"I2C{n // 2 % 2}", ("SDA", "SCL")[n % 2], "GPIO_FUNC_I2C")]
        if n % 4 != 1:
            out.append((f"SPI{n // 8 % 2}", {0: "MISO", 2: "SCK", 3: "MOSI"}[n % 4], "GPIO_FUNC_SPI"))
        if n % 4 < 2:
            out.append((f"UART{(n + 4) // 8 % 2}", ("TX", "RX")[n % 4], "GPIO_FUNC_UART"))
        return out


def chip_of(names) -> Chip | None:
    """The chip that one of a part's names (its value, its symbol) means, or None for one no project can be created for."""
    for name in names:
        plain = str(name).strip()
        plain = re.match(r"[\w-]*", plain)[0] if plain.upper().startswith("STM32") else plain      # "STM32F103C8T6, blue pill"
        if sim := chip_for(plain):
            if sim == "rp2040":
                return Chip("rp2040", "RP2040", None, RP2040_RAM)
            return Chip("avr", sim, AVR[sim]["flash"], AVR[sim]["ram"])
        m = re.match(r"(STM32[A-Z]\d{3})([A-Z])_?([0-9A-Z])(?:-([0-9A-Z])(?:-([0-9A-Z]))?_)?", plain, re.I)
        line = m and _stm32()["lines"].get(m[1].upper())
        if not line:
            continue
        codes = [c.upper() for c in m.groups()[2:] if c]
        if any(c not in line["kb"] for c in codes):
            continue
        code = min(codes, key=lambda c: line["kb"][c][0])
        flash, ram = line["kb"][code]
        note = f"{plain} leaves the flash size open: taken as {flash} KB, the smallest" if len(codes) > 1 else None
        header = line["chip"]["pkg"].format(m[2].lower()) if "pkg" in line["chip"] else line["chip"][code]
        table = line["pins"] if isinstance(line["pins"], str) else line["pins"][code]
        return Chip("stm32", plain, flash * KB, ram * KB, note, line=m[1].upper(), header=header, series=line["family"], core=line["core"],
                    ram_at=line["ram_at"], pins=_stm32()["pins"][table])
    return None


@functools.lru_cache
def clock_enables(series: str) -> dict[str, tuple[str, int, int]]:
    """{peripheral: (its RCC register, that one's offset, the bit)} of an STM32 family, from ST's headers: USART1 -> ("APB2ENR", 0x44, 4)."""
    return {what: (reg, int(bits["at"], 16), bit) for reg, bits in _stm32()["clocks"][series].items() if reg != "rcc" for what, bit in bits.items() if what != "at"}


def rcc_address(series: str) -> int:
    return int(_stm32()["clocks"][series]["rcc"], 16)


def limits_of(name: str | None) -> dict | None:
    """{flash, ram} in bytes of the chip that a pin file or a schematic names, or None."""
    chip = chip_of([name]) if name else None
    return chip and chip.limits()


# ----------------------------------------------------------------------------- ST's files
def _files(chip: Chip) -> list[tuple[str, str]]:
    f, repo = chip.facts, "cmsis_device_" + chip.facts["series"][5:]
    want = re.compile(rf"(LICENSE|License)\.md|Include/(system_)?{f['series']}xx\.h|Include/{f['header']}\.h|Source/Templates/system_{f['series']}xx\.c"
                      rf"|Source/Templates/gcc/startup_{f['header']}\.s")
    core = re.compile(rf"LICENSE\.md|Include/(cmsis_\w+|core_{f['core']}|{'' if f['core'] == 'cm0' else 'mpu_armv7'}|{'cachel1_armv7' if f['core'] == 'cm7' else ''})\.h")
    return [(r, p) for r, w in ((repo, want), ("cmsis_core", core)) for p in _stm32()["files"][r] if w.fullmatch(p)]


def _download(url: str, path: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


@functools.lru_cache(maxsize=1)
def _archive(url: str) -> bytes:
    return _download(url, "")


def _from_archive(url: str, path: str) -> bytes:
    """One file of a repository's archive, in which all is below one folder. Nothing is unpacked to the disk."""
    with tarfile.open(fileobj=io.BytesIO(_archive(url)), mode="r:gz") as tar:
        top = tar.next().name.split("/")[0]
        return tar.extractfile(f"{top}/{path}").read()


def _fetched(repo: str, path: str) -> bytes:
    """One of ST's files, from the folder that keeps them or from GitHub, checked by its hash either way."""
    d = _stm32()
    tag, want = d["tags"][repo], d["files"][repo][path]
    kept = tools_dir() / "st" / f"{repo}-{tag}" / path
    if kept.is_file() and hashlib.sha256(data := kept.read_bytes()).hexdigest() == want:
        return data
    said = []
    for get, url in ((_download, SOURCE), (_from_archive, ARCHIVE)):
        url = url.format(repo=repo, tag=tag, path=path)
        try:
            data = get(url, path)
        except (OSError, KeyError, tarfile.TarError) as e:
            said.append(f"{url}: {e}")
            continue
        if hashlib.sha256(data).hexdigest() == want:
            break
        raise ValueError(f"{path} from {url} is not the file whose hash stm32.json holds: not used")
    else:
        raise ConnectionError(f"ST's file could not be fetched ({'; '.join(said)}). A project for an STM32 needs it once; on a computer with a "
                              f"connection, `python -m kicad_mcp.fw_chips` fills {tools_dir() / 'st'}, which can be copied")
    kept.parent.mkdir(parents=True, exist_ok=True)
    part = kept.with_name(f"{kept.name}.{os.getpid()}.part")
    part.write_bytes(data)
    os.replace(part, kept)
    return data


def vendor_files(chip: Chip) -> dict[str, bytes]:
    """{file name: content} of what the project's vendor/ folder holds."""
    out = {}
    for repo, path in _files(chip):
        name = Path(path).name
        out[f"LICENSE-{repo}.md" if name.lower() == "license.md" else name] = _fetched(repo, path)
    return out


def main() -> int:
    d = _stm32()
    for repo, files in d["files"].items():
        for path in files:
            _fetched(repo, path)
        print(f"{repo} {d['tags'][repo]}: {len(files)} files in {tools_dir() / 'st'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
