"""The chip's file that a board's Renode machine is built on: Renode's own (platforms/cpus/<cpu>.repl and the files it uses), with our
models in place of what Renode gets wrong, as data/renode/chips/<cpu>.json says.

That description has, each where the chip needs it: `add` (a file with entries of our own), `main_output`
(the timers that drive nothing until BDTR.MOE is set), `triggers` (timer: whose TRGO its ITR0 to ITR3 are), `dma_requests` (peripheral:
signal: controller:channel from 0:request:mask=value, the last of the register `dma_remap`), `clocks` (its clock tree: BoardmanClocks.cs), `cycles_per_instruction` (a processor's usual number, with
the flash's wait states), `pages` (part number: bytes of a page of flash), `tags` (addresses with a fixed value), `recipe` (of BoardmanAdc.cs).
A chip without a description keeps Renode's file, and one of chip_platforms has a file of boardman's in its place.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
from collections.abc import Callable
from pathlib import Path

from . import chip_platforms

MODELS = Path(__file__).parents[1] / "data" / "renode"
CHIPS = MODELS / "chips"
TIMER, DMA = "Timers.BoardmanTimer", "DMA.BoardmanDma"
TIMERS = (TIMER, "Timers.STM32_Timer")
OURS = {"Timers.STM32_Timer": (TIMER, ()), "I2C.STM32F1_I2C": ("I2C.BoardmanI2cF1", ()), "DMA.STM32G0DMA": (DMA, ()), "DMA.STM32DMA": (DMA, ("    numberOfChannels: 8", '    select: "chsel"'))}
# a signal of ST's DMA tables -> the output of Renode's class, or ours, that stands for it
OUTPUTS = {TIMER: {"UP": "UpdateDma", "TRIG": "TriggerDma", "COM": "CommutationDma", **{f"CH{i}": f"Channel{i}Dma" for i in range(1, 5)}},
           "UART.STM32F7_USART": {"RX": "ReceiveDmaRequest"}, "UART.STM32_UART": {"RX": "DMARequest"}, "SPI.STM32SPI": {"RX": "DMAReceive"},
           "I2C.STM32F7_I2C": {"RX": "DmaReceive"}, "I2C.BoardmanI2cF1": {"RX": "RxDMARequest", "TX": "TxDMARequest"},
           "Analog.STM32_ADC": {"ADC": "DMARequest"}, "Analog.BoardmanAdc": {"ADC": "DMARequest"}}
# how "ready to send" shows in the registers of a class that has no output for it: (offset, the bits that are all set), from the manuals'
# USART, SPI and I2C chapters: enabled, its DMA requests on, its data register empty
READY = {"UART.STM32F7_USART": ((0x00, 0x9), (0x08, 0x80), (0x1C, 0x80)), "UART.STM32_UART": ((0x0C, 0x2008), (0x14, 0x80), (0x00, 0x80)),
         "SPI.STM32SPI": ((0x00, 0x40), (0x04, 0x2), (0x08, 0x2)), "I2C.STM32F7_I2C": ((0x00, 0x4001), (0x18, 0x2)),
         "I2C.BoardmanI2cF1": ((0x04, 0x800), (0x14, 0x80))}
OTHER_NAMES = {"adc1": "adc", "dma1": "dma", "uart4": "usart4", "uart5": "usart5", "uart7": "usart7", "uart8": "usart8"}
LIBRARIES = 60
SELECTED_AT_CSELR = ("stm32l0",)        # its DMA takes the request from CSELR (RM0376 11.3.3)
_HEAD = re.compile(r"^(\w+):(?:\s*([\w.]+))?\s*(@.*)?$")
_ADDRESS = re.compile(r"sysbus\s*<?\s*(0x[0-9A-Fa-f]+|\d+)")


@functools.lru_cache(maxsize=None)
def describe(cpu: str) -> dict:
    if chip_platforms.source(cpu):
        return {}
    f = CHIPS / f"{cpu}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}


def follows(models: list[str]) -> bool:
    """Whether a board with these models has the clock its program sets (not where Renode's own file had to do, without ours)."""
    return any(Path(m).name == "BoardmanClocks.cs" for m in models)


def renode_lines(path: Path, root: Path, seen: set | None = None) -> list[str]:
    """The lines of one of Renode's files, those of the files it uses in place of its `using`. root: the folder with platforms/."""
    seen = set() if seen is None else seen
    path = path.resolve()
    if path in seen or not path.is_file():
        return []
    seen.add(path)
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r'^using\s+"(.+)"', line)
        out += renode_lines(path.parent / m[1] if m[1].startswith(".") else root / m[1], root, seen) if m else [line]
    return out


def _entries(lines: list[str]) -> list[list[str]]:
    """The entries of a platform file: a line from the left margin on and what is indented below it."""
    out: list = [[]]
    for line in lines:
        if line[:1] not in ("", " ", "\t", "}", "/"):
            out.append([])
        out[-1].append(line)
    return out


@functools.lru_cache(maxsize=32)
def _platform(cpu: str, folder: Path) -> tuple[str, ...]:
    """Renode's file with our models in it, the board's own figures still as {names}."""
    lines, d = renode_lines(folder / f"{cpu}.repl", folder.parent.parent), describe(cpu)
    if not d or not lines:
        return tuple(lines)
    entries = _entries(lines)
    if "add" in d:
        ours = _entries((CHIPS / d["add"]).read_text(encoding="utf-8").splitlines())
        replaced = {m[1] for e in ours if e and (m := _HEAD.match(e[0])) and m[2]}
        entries = [e for e in entries if not (e and (m := _HEAD.match(e[0])) and m[2] and m[1] in replaced)] + [[""]] + ours
    requests, main = d.get("dma_requests") or {}, {f"timer{n}" for n in d.get("main_output", "").split()}
    types: dict = {}
    address: dict = {}
    for e in entries:
        m = e and _HEAD.match(e[0])
        if not m:
            continue
        if requests:
            e[:] = [x for x in map(_without_dma, e) if x is not None]
        if not m[2]:
            continue
        kind, extra = m[2], ()
        if kind in OURS and (requests or "DMA" not in kind):
            kind, extra = OURS[kind]
            e[0] = e[0].replace(m[2], kind, 1)
            at = next(i for i, x in enumerate(e) if "@" in x and "{" not in x or x.strip() == "}") + 1
            e[at:at] = [*extra, *(["    mainOutput: true"] if m[1] in main else [])]
        types[m[1]] = kind
        if at := _ADDRESS.search("\n".join(e)):
            address[m[1]] = int(at[1], 0)
    lines = [x for e in entries for x in e]
    if s := d.get("syscfg"):        # which port's pin goes to an interrupt line; Renode joins all of them, or the registers do nothing
        lines = _through_syscfg(lines, s["ports"]) + ["", f"syscfg: Miscellaneous.BoardmanSyscfg @ sysbus {s['at']}", f"    size: {s['size']}",
                                                      f'    constants: "{s["constants"]}"', "    [0-15] -> exti@[0-15]"]
    lines += _triggers(d.get("triggers") or {}, types)
    if requests:
        lines += _requests(cpu, d, types, address)
    return tuple(lines)


def _through_syscfg(lines: list[str], ports: dict) -> list[str]:
    """The ports' pins to SYSCFG in place of the interrupt lines themselves. ports: numbers in EXTICR that aren't the letter's place."""
    out, port = [], None
    for e in _entries(lines):
        m = e and _HEAD.match(e[0])
        if m and m[2] and m[1] == "syscfg":
            continue
        port = m[1][-1] if m and m[1].startswith("gpioPort") else None
        out += [re.sub(r"\bexti@", f"syscfg#{ports.get(port, ord(port) - ord('A'))}@", x) for x in e] if port else e
    return out


def _without_dma(line: str) -> str | None:
    """A connection without the DMA controllers among its ends; None where nothing is left."""
    m = re.match(r"^(\s+\S.*?->\s*)(.+?)\s*(//.*)?$", line)
    if not m:
        return line
    ends = [x.strip() for x in m[2].split("|")]
    left = [x for x in ends if not re.match(r"dma\d?@", x)]
    return line if left == ends else m[1] + " | ".join(left) if left else None


def _library_dir() -> Path:
    v = os.environ.get("BOARDMAN_RENODE_MODELS")
    return Path(v) if v else Path.home() / ".boardman" / "renode-models"


def load_models(sources: list[str], exe: Path) -> list[str]:
    """The monitor command that loads C# models: each compiled the first time, then from a folder of ours that keeps the LIBRARIES used last.
    A library belongs to its source's text and to the Renode it was compiled against. Sources that name each other's classes share one."""
    if not sources:
        return []
    texts = {s: Path(s).read_bytes() for s in sources}
    has = {s: {Path(s).stem, *chip_platforms.classes(t.decode("utf-8", "replace"))} for s, t in texts.items()}
    words = {s: set(re.findall(r"\w+", t.decode("utf-8", "replace"))) for s, t in texts.items()}
    groups: list = []
    for s in texts:
        mine = {s}
        for g in [g for g in groups if any(has[o] & words[s] or has[s] & words[o] for o in g)]:
            groups.remove(g)
            mine |= g
        groups.append(mine)
    st, folder = Path(exe).resolve().stat(), _library_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for old in sorted(folder.glob("*.dll*"), key=lambda f: f.stat().st_mtime, reverse=True)[LIBRARIES:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass                # compiled anew then, or in use by another Renode
    spelt = []
    for g in groups:
        key = hashlib.sha256(f"{Path(exe).resolve()} {st.st_size} {st.st_mtime_ns}".encode() + b"".join(texts[s] for s in sorted(g))).hexdigest()[:24]
        spelt.append([[ord(c) for c in x] for x in ((folder / f"{key}.dll").as_posix(), *sorted(g))])        # any path: quotes, spaces
    script = [ord(c) for c in (MODELS / "models.py").resolve().as_posix()]
    return [f"python \"MODELS = {spelt}; execfile(u''.join(map(unichr, {script})))\""]


def _name(name: str, types: dict) -> str | None:
    return name if name in types else OTHER_NAMES.get(name) if OTHER_NAMES.get(name) in types else None


def _triggers(table: dict, types: dict) -> list[str]:
    ends: dict = {}
    for slave, masters in table.items():
        for i, n in enumerate(masters.split()):
            if f"timer{n}" in types and slave in types:
                ends.setdefault(f"timer{n}", []).append(f"{slave}@{16 + i}")
    return [x for master, to in sorted(ends.items()) for x in ("", f"{master}:", f"    TRGO -> {' | '.join(to)}")]


def _requests(cpu: str, d: dict, types: dict, address: dict) -> list[str]:
    """Each peripheral's requests to its DMA channels, and what the controllers look at for those that only show in registers."""
    out, ready, channels, moved, gates = [], {}, {}, {}, {}
    for name, signals in d["dma_requests"].items():
        who = _name(name, types)
        lines = []
        for signal, places in signals.items():
            ends = []
            for dma, channel, *more in (p.split(":") for p in places.split()):
                if (dma := _name(dma, types)) is None:
                    continue
                channels[dma] = max(channels.get(dma, 0), int(channel) + 1)
                if len(more) == 2:              # a line of its own for each setting that moves requests
                    line = 16 * moved.setdefault(more[1], len(moved) + 1) + int(channel)
                    gates.setdefault(dma, {})[line] = f"{line}={d['dma_remap']}:{more[1].replace('=', ':')}"
                else:
                    line = 16 * int(more[0] if more else 0) + int(channel)
                ends.append(f"{dma}@{line}")
                if who and signal == "TX" and types[who] in READY:
                    ready.setdefault(dma, []).append(f"{line}=" + ",".join(f"0x{address[who] + at:X}:0x{bits:X}" for at, bits in READY[types[who]]))
            if who and ends and (output := OUTPUTS.get(types[who], {}).get(signal)):
                lines.append(f"    {output} -> {' | '.join(ends)}")
        if lines:
            out += ["", f"{who}:", *lines]
    for dma, n in sorted(channels.items()):
        select = ['    select: "cselr"'] if cpu.startswith(SELECTED_AT_CSELR) else []
        size = [f"    numberOfChannels: {n}"] if types[dma] == DMA and "chsel" not in _selects(cpu) else []
        out += ["", f"{dma}:", *size, *select, *([f'    transmitters: "{";".join(ready[dma])}"'] if dma in ready else []),
                *([f'    gates: "{";".join(gates[dma].values())}"'] if dma in gates else [])]
    return out


def _selects(cpu: str) -> str:
    return "chsel" if cpu.startswith(("stm32f4", "stm32f7")) else ""


def lines(cpu: str, folder: Path) -> list[str]:
    """The chip's file, for what it says of the chip. folder: Renode's platforms/cpus."""
    if chip_platforms.source(cpu):
        return chip_platforms.text(cpu).splitlines()
    return list(_platform(cpu, folder))


def write(cpu: str, out: Path, part: str, clock: dict, folder: Callable[[], Path]) -> tuple[list[str], list[str]]:
    """Writes <cpu>.repl into out; returns (our C# models that it takes, what has to be said of it). clock: said and hse, in Hz, as BoardmanClocks.cs has them.
    folder: what finds Renode's platforms/cpus."""
    from .fw_chips import limits_of
    if chip_platforms.source(cpu):
        chip_platforms.write(cpu, out)
        return chip_platforms.code(cpu), []
    d = describe(cpu)
    try:
        text = "\n".join(lines(cpu, folder()))
    except FileNotFoundError as e:          # the board can still be written, for a Renode elsewhere
        (out / f"{cpu}.repl").write_text(f'using "platforms/cpus/{cpu}.repl"\n', encoding="utf-8")
        return [], [f"{cpu}: Renode's own file is used as it is, with none of boardman's models of its timers, DMA and clocks, as Renode isn't here to read it from ({e})"] if d else []
    size = limits_of(part) or {}
    page = next((n for like, n in d.get("pages", ()) if re.match(like, part, re.I)), None)
    for name, value in (("flash", size.get("flash")), ("ram", size.get("ram")), ("page", page),
                        ("recipe", (CHIPS / f"{d['recipe']}.json").resolve().as_posix() if "recipe" in d else None)):
        text = text.replace("{" + name + "}", str(value))
    more = []
    if "clocks" in d:
        more = ["", "", "clocks: Miscellaneous.BoardmanClocks @ sysbus", "    rcc: rcc", "    nvic: nvic", "    cpu: cpu",
                f'    tree: "{(CHIPS / (cpu + ".json")).resolve().as_posix()}"', *(f"    {k}: {round(v)}" for k, v in clock.items() if v),
                f"    cyclesPerInstruction: {d['cycles_per_instruction']}"]
    if d:
        more += ["", "polls: Miscellaneous.BoardmanPolls @ sysbus", "    of: nvic", "    cpu: cpu", "    register: 0x10"]       # SysTick's control register
    if d.get("tags"):
        more += ["", "sysbus:", "    init add:"]
        for at, n, what, value in d["tags"]:
            if isinstance(value, list):
                value = next(v for like, v in value if re.match(like, part, re.I))
            value = value.replace("{flash_kb}", hex(size.get("flash", 0) // 1024))
            more.append(f'        Tag <{at} +{n}> "{what}" {value}')
    text += "\n".join(more) + "\n"
    (out / f"{cpu}.repl").write_text(text, encoding="utf-8")
    return [f.resolve().as_posix() for name in sorted(set(re.findall(r"\.(Boardman\w+) @", text))) if (f := MODELS / f"{name}.cs").is_file()], []
