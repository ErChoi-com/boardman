"""Chips whose whole Renode platform is boardman's own: made from the maker's register data by modelgen/nrf, with models in data/renode/BoardmanNrf*.cs.

data/renode/chips/index.json has an entry for each: the part numbers it takes, the names of its ports, buses, serial ports and radio, which pins are
analog, and what the real chip has at which address. A new chip is a new entry there; nothing here knows a chip by name.
Where Renode has a file for the same chip, this one is taken.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

CS = Path(__file__).parents[1] / "data" / "renode"
FOLDER = CS / "chips"
BLOCK = 0x1000                  # Nordic lays its peripherals out on 4 KB steps
RADIO_STEP_US = 10              # what two chips on one air may be apart: an answer comes 150 us after its question, and is looked for some us wide
AIR = "CreateBoardmanAir"
SUPPLY = 3.3                    # volts: what the chip is taken to run from where nothing says it


@cache
def index() -> dict:
    return json.loads((FOLDER / "index.json").read_text(encoding="utf-8"))


def cpu_for(part: str) -> str | None:
    return next((cpu for cpu, c in index().items() if re.match(c["parts"], str(part).strip(), re.I)), None)


def source(cpu: str) -> Path | None:
    """The platform as shipped, to read; write() makes the one that Renode loads."""
    return FOLDER / f"{cpu}.repl" if cpu in index() else None


def write(cpu: str, folder: Path) -> Path:
    """The platform in folder, with the path of its data filled in."""
    path = Path(folder) / f"{cpu}.repl"
    path.write_text(source(cpu).read_text(encoding="utf-8").replace("{data}", (FOLDER / f"{cpu}.json").resolve().as_posix()), encoding="utf-8")
    return path


def ready(cpu: str, plugged: bool = False) -> list[str]:
    """Monitor lines for a machine of ours once it is loaded. plugged: a USB host's cable is in it from the start."""
    a = adc(cpu)
    return ([f"sysbus.{a[0]} Supply {SUPPLY}", f"sysbus.{a[0]} SupplyHigh {SUPPLY}"] if a else []) + [x for x in (plugged and cable(cpu, True),) if x]


def code(cpu: str) -> list[str]:
    """The models, in the order in which Renode can compile them: each file may use the ones before."""
    if cpu not in index():
        return []
    files = sorted(CS.glob("BoardmanNrf*.cs"), key=lambda p: (p.stem != "BoardmanNrf", p.name))
    return [p.resolve().as_posix() for p in (CS / "BoardmanUsbDevice.cs", *files)]


def block_at(cpu: str, address: int) -> str | None:
    """What the real chip has at an address ('NFCT'), or None."""
    blocks = {int(a, 16): n for a, n in index()[cpu]["blocks"].items()}
    at = max((a for a in blocks if a <= address), default=None)
    return blocks[at] if at is not None and address < at - at % BLOCK + BLOCK else None


@cache
def registers(cpu: str, base: int) -> tuple[dict, frozenset]:
    """({name: offset}, those that reading would change or tell nothing of) of the blocks at an address; where several share it, all of theirs."""
    at, no = {}, set()
    for b in json.loads((FOLDER / f"{cpu}.json").read_text(encoding="utf-8"))["blocks"].values() if cpu in index() else ():
        if b["base"] == base:
            tasks = {f"TASKS_{n}": o for n, o in b["tasks"].items()}
            at |= tasks | {f"EVENTS_{n}": o for n, o in b["events"].items()} | {n: r[0] for n, r in b["regs"].items()}
            no |= set(tasks) | {n for n, r in b["regs"].items() if r[2] == "w" or n == "RXD"}
    return at, frozenset(no)


def is_real(cpu: str, address: int) -> bool:
    """Whether the real chip has something there: a peripheral of the maker's list, or one of the places that only its errata name."""
    return block_at(cpu, address) is not None or any(int(a, 16) <= address < int(b, 16) for a, b in index()[cpu]["unlisted"])


def cable(cpu: str, plugged: bool) -> str | None:
    """The monitor line that plugs the USB cable in or pulls it out, or None for a chip that doesn't feel the cable's 5 V."""
    return f"sysbus.clock SetVbus {5 if plugged else 0}" if index().get(cpu, {}).get("usb") else None


def adc(cpu: str) -> tuple[str, dict] | None:
    """(the ADC's name, {pin: its number}) of a chip whose ADC takes volts by pin: SetPinVolts <number> <volts>, and its supply is <adc> Supply"""
    a = index().get(cpu, {}).get("adc")
    return (a["at"], a["pins"]) if a else None


def together(names) -> list[str]:
    """What Renode has to be told before chips of ours talk to each other over the air; names: their cpu files."""
    if sum(bool(index().get(n, {}).get("radio")) for n in names) < 2:
        return []
    # one after the other, in the order in which they were made: only then is the same run the same every time
    return ["emulation SetGlobalSerialExecution true", f'emulation SetGlobalQuantum "{RADIO_STEP_US / 1e6:.6f}"']
