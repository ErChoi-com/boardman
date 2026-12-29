"""Writes kicad_mcp/data/firmware/stm32.json: what fw_create.py needs to start a firmware project for an STM32.

    python -I modelgen/gen/fwdata.py <folder with the checkouts> kicad_mcp/data/firmware/stm32.json

The folder holds STMicroelectronics' repositories, each at the tag in REPOS: STM32_open_pin_data (BSD-3-Clause: which pin
carries which serial signal, flash and RAM sizes) and cmsis_core, cmsis_device_<family> (Apache-2.0: the files themselves
stay out of this repository, only their hashes go in, so that a download can be checked, and from the headers which bit of the
RCC switches each peripheral's clock on).
"""
import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPOS = {"STM32_open_pin_data": "STM32CubeMX-DB.6.0.190", "cmsis_core": "v5.9.0_20250520", "cmsis_device_f0": "v2.3.8",
         "cmsis_device_f1": "v4.3.5", "cmsis_device_f4": "v2.6.12", "cmsis_device_f7": "v1.2.11", "cmsis_device_h7": "v1.10.8",
         "cmsis_device_l0": "v1.9.4"}
# line: (core, flash code -> the chip's header; "pkg": by the package's letter). The lines Renode runs a model of by name
LINES = {
    "STM32F030": ("cm0", {"4": "stm32f030x6", "6": "stm32f030x6", "8": "stm32f030x8", "C": "stm32f030xc"}),
    "STM32F042": ("cm0", {"4": "stm32f042x6", "6": "stm32f042x6"}),
    "STM32F072": ("cm0", {"8": "stm32f072xb", "B": "stm32f072xb"}),
    "STM32F103": ("cm3", {"4": "stm32f103x6", "6": "stm32f103x6", "8": "stm32f103xb", "B": "stm32f103xb", "C": "stm32f103xe",
                          "D": "stm32f103xe", "E": "stm32f103xe", "F": "stm32f103xg", "G": "stm32f103xg"}),
    "STM32F401": ("cm4", {"B": "stm32f401xc", "C": "stm32f401xc", "D": "stm32f401xe", "E": "stm32f401xe"}),
    "STM32F405": ("cm4", "stm32f405xx"), "STM32F407": ("cm4", "stm32f407xx"), "STM32F411": ("cm4", "stm32f411xe"),
    "STM32F412": ("cm4", {"pkg": "stm32f412{}x"}), "STM32F429": ("cm4", "stm32f429xx"), "STM32F439": ("cm4", "stm32f439xx"),
    "STM32F746": ("cm7", "stm32f746xx"), "STM32F777": ("cm7", "stm32f777xx"), "STM32H753": ("cm7", "stm32h753xx"),
    "STM32L072": ("cm0plus", "stm32l072xx"),
}
# where the linker puts variables when that isn't all RAM at 0x20000000: (address, KB). F777: its DTCM and SRAM adjoin
RAM = {"STM32F777": (0x20000000, 512), "STM32H753": (0x24000000, 512)}
CORE = {c: ["cmsis_version.h", "cmsis_compiler.h", "cmsis_gcc.h", f"core_{c}.h"] + ["mpu_armv7.h"] * (c != "cm0")
        + ["cachel1_armv7.h"] * (c == "cm7") for c in ("cm0", "cm0plus", "cm3", "cm4", "cm7")}
# LPUART is left out: its rate is set another way
SIGNAL = re.compile(r"((?:USART|UART|I2C|SPI)\d)_(TX|RX|SCL|SDA|SCK|MOSI|MISO)$")
NS = "{http://dummy.com}"


def sha(root: Path, repo: str, path: str) -> str:
    return hashlib.sha256((root / repo / path).read_bytes()).hexdigest()


def pins(f: Path) -> dict:
    """{signal: {pin: alternate function number, or on an F1 the AFIO_MAPR bits (0: the reset mapping)}}"""
    out: dict = {}
    for pin in ET.parse(f).getroot().iter(NS + "GPIO_Pin"):
        name = re.match(r"P[A-K]\d+", pin.get("Name"))
        for sig in pin.iter(NS + "PinSignal") if name else ():
            if not SIGNAL.match(sig.get("Name")):
                continue
            blocks, value = list(sig.iter(NS + "RemapBlock")), None
            if blocks:                          # F1. The first block that applies; the reset mapping wins
                block = next((b for b in blocks if b.get("DefaultRemap") == "true"), blocks[0])
                macro = next((v.text for v in block.iter(NS + "PossibleValue")), None)
                m = re.match(r"__HAL_AFIO_REMAP_(\w+?)_(PARTIAL|ENABLE)$", macro or "")
                value = 0 if block.get("DefaultRemap") == "true" else m and (
                    "AFIO_MAPR_USART3_REMAP_" + ("PARTIALREMAP" if m[2] == "PARTIAL" else "FULLREMAP") if m[1] == "USART3"
                    else f"AFIO_MAPR_{m[1]}_REMAP")
            else:
                m = next((m for v in sig.iter(NS + "PossibleValue") if (m := re.match(r"GPIO_AF(\d+)_", v.text or ""))), None)
                value = m and int(m[1])
            if value is None:
                sys.exit(f"{f.name}: {pin.get('Name')} {sig.get('Name')}: no alternate function found")
            out.setdefault(sig.get("Name"), {})[name[0]] = value
    return {k: dict(sorted(v.items())) for k, v in sorted(out.items())}


def of_chip(mcu, table: dict, f1: bool, name: str) -> dict:
    """The chip's own signals, {signal: {pin: how}}. The GPIO file is one for several chips: it lists units that this one lacks, may
    call a unit by its number on another, and for an F1 has only the signals that can move (the others are at their one place)."""
    out: dict = {}
    for p in mcu.iter(NS + "Pin"):
        pin = re.match(r"P[A-K]\d+", p.get("Name"))
        for sig in {s.get("Name") for s in p.iter(NS + "Signal") if SIGNAL.match(s.get("Name"))} if pin else ():
            how = table.get(sig, {}).get(pin[0])
            if how is None and f1:
                how = 0
            if how is None:
                kind, line = re.match(r"([A-Z2]+)\d_(\w+)", sig).groups()
                like = {t[pin[0]] for n, t in table.items() if re.fullmatch(rf"{kind}\d_{line}", n) and pin[0] in t}
                how = like.pop() if len(like) == 1 else None
            if how is None:                         # an F030's I2C on PF6 and PF7: ST doesn't say how it is chosen
                print(f"left out: {name} {pin[0]} {sig}, no alternate function given")
                continue
            out.setdefault(sig, {})[pin[0]] = how
    return out


def enables(headers: list[str]) -> dict:
    """{"rcc": base address, register: {"at": offset, peripheral: bit}} of the clock enables that a family's headers define."""
    out: dict = {}
    for h in headers:
        value = {m[1]: m[2] for m in re.finditer(r"^#define\s+(\w+_BASE)\s+(.+?)\s*(?:/\*.*)?$", h, re.M)}

        def base(text: str) -> int:
            return sum(base(value[t]) if t in value else int(re.sub("[ULul]+$", "", t), 0) for t in re.findall(r"\w+", re.sub(r"\(uint32_t\)", "", text)))
        rcc = re.search(r"typedef struct\s*\{([^}]*)\}\s*RCC_TypeDef;", h)[1]
        offset, at = {}, 0
        for name, many in re.findall(r"uint32_t\s+(\w+)(?:\[(\d+)[^\]]*\])?\s*;", rcc):
            if re.fullmatch(r"(AHB|APB|IOP)\d?[LH]?ENR", name):
                offset[name] = hex(at)
            at += 4 * int(many or 1)
        found = {"rcc": hex(base("RCC_BASE")), **{r: {"at": at} for r, at in offset.items()}}
        for reg, what, bit in re.findall(r"^#define\s+RCC_(\w+?ENR)_(\w+?)EN_Pos\s+\((\d+)U\)", h, re.M):
            if reg in offset:
                found[reg]["GPIO" + what[3] if re.fullmatch("IOP[A-K]", what) else what] = int(bit)
        for reg, at in found.items():
            if reg == "rcc":
                if out.setdefault(reg, at) != at:
                    sys.exit("the family's RCC is at two addresses")
                continue
            for what, bit in at.items():
                if out.setdefault(reg, {}).setdefault(what, bit) != bit:
                    sys.exit(f"{reg} {what}: {out[reg][what]} in one header of the family, {bit} in another")
    return {k: v for k, v in out.items() if k == "rcc" or len(v) > 1}


def main(root: Path, target: Path) -> None:
    for repo, tag in REPOS.items():
        have = subprocess.run(["git", "-C", str(root / repo), "describe", "--tags", "--exact-match"], capture_output=True, text=True).stdout.strip()
        if have != tag:
            sys.exit(f"{repo} is at {have or 'no tag'}, not {tag}")
    lines, tables, files = {}, {}, {}
    for line, (core, headers) in LINES.items():
        family = "stm32" + line[5:7].lower()
        repo = f"cmsis_device_{family[5:]}"
        sizes: dict = {}
        used = {}
        for f in sorted((root / "STM32_open_pin_data" / "mcu").glob(f"{line}*.xml")):
            mcu = ET.parse(f).getroot()
            codes = re.match(rf"{line}[A-Z]\(?([0-9A-Z](?:-[0-9A-Z])*)\)?", mcu.get("RefName"))[1].split("-")
            flash = [int(x.text) for x in mcu.findall(NS + "Flash")]
            ram = [int(x.text) for x in mcu.findall(NS + "Ram")] * (len(flash) if len(mcu.findall(NS + "Ram")) == 1 else 1)
            gpio = next(ip.get("Version") for ip in mcu.findall(NS + "IP") if ip.get("Name") == "GPIO")
            mine = of_chip(mcu, pins(root / "STM32_open_pin_data" / "mcu" / "IP" / f"GPIO-{gpio}_Modes.xml"), family == "stm32f1", f.stem)
            for code, fl, ra in zip(codes, flash, ram, strict=True):
                if sizes.setdefault(code, [fl, ra]) != [fl, ra]:
                    sys.exit(f"{line} {code}: {sizes[code]} or {[fl, ra]} KB")
                every = used.setdefault(code, {})       # a small package has fewer of the pins
                for sig, at in mine.items():
                    if any(every.get(sig, {}).get(p, how) != how for p, how in at.items()):
                        sys.exit(f"{line} {code}: two alternate functions for {sig}")
                    every.setdefault(sig, {}).update(at)
        if line in RAM:
            sizes = {c: [fl, RAM[line][1]] for c, (fl, _) in sizes.items()}
        chips = ({"pkg": headers["pkg"]} if isinstance(headers, dict) and "pkg" in headers
                 else {c: headers if isinstance(headers, str) else headers[c] for c in sizes})
        named = {}
        for code, table in sorted(used.items()):
            table = {k: dict(sorted(v.items())) for k, v in sorted(table.items())}
            named[code] = next((n for n, t in tables.items() if t == table), f"{line}x{code}")
            tables[named[code]] = table
        lines[line] = {"family": family, "core": core, "ram_at": hex(RAM.get(line, (0x20000000,))[0]), "kb": sizes, "chip": chips,
                       "pins": named if len(set(named.values())) > 1 else next(iter(named.values()))}
        every = [chips["pkg"].format(p) for p in "crvz"] if "pkg" in chips else sorted(set(chips.values()))
        for p in [f"Include/{family}xx.h", f"Include/system_{family}xx.h", f"Source/Templates/system_{family}xx.c",
                  "License.md" if family == "stm32f1" else "LICENSE.md",
                  *(x for c in every for x in (f"Include/{c}.h", f"Source/Templates/gcc/startup_{c}.s"))]:
            files.setdefault(repo, {})[p] = sha(root, repo, p)
        for p in [f"Include/{n}" for n in CORE[core]] + ["LICENSE.md"]:
            files.setdefault("cmsis_core", {})[p] = sha(root, "cmsis_core", p)
    clocks = {f: enables([(root / f"cmsis_device_{f[5:]}" / p).read_text(encoding="utf-8", errors="replace") for p in sorted(files[f"cmsis_device_{f[5:]}"])
                          if re.fullmatch(rf"Include/{f}\d\w*\.h", p)]) for f in sorted({ln["family"] for ln in lines.values()})}
    out = {"source": "STMicroelectronics on GitHub, " + ", ".join(f"{r} {t}" for r, t in REPOS.items())
           + ". Written by modelgen/gen/fwdata.py", "tags": {r: t for r, t in REPOS.items() if r in files},
           "lines": lines, "pins": tables, "clocks": clocks, "files": {r: dict(sorted(v.items())) for r, v in sorted(files.items())}}
    write(out, target)


def write(out: dict, target: Path) -> None:
    # one line for each chip line, signal and file: a change reads well in a diff
    text = json.dumps(out, indent=1)
    text = re.sub(r"\{([^{}]*)\}", lambda m: "{" + re.sub(r"\s*\n\s*", " ", m[1]).strip() + "}" if len(m[1]) < 4000 and ".h" not in m[1] else m[0], text)
    text = re.sub(r"\[\s*(\d+),\s*(\d+)\s*\]", r"[\1, \2]", text)
    target.write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
