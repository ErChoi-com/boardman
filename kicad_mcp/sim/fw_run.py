"""run_firmware on a project's folder: compile it, hold its pins against the schematic, run the ELF on the simulated board."""
from __future__ import annotations

from pathlib import Path

from . import fw_build
from .firmware import _Sch, check_pins, read_firmware, run_firmware
from .fw_chips import chip_of, limits_of


def _limits(folder: Path, S: _Sch | None, pin_file: dict | None) -> dict | None:
    """The chip's flash and RAM: what create(firmware=...) noted, else from the board's chip, else from the one the pin file names."""
    own = fw_build.own_facts(folder)
    if own.get("flash") and own.get("ram"):
        return {"flash": own["flash"], "ram": own["ram"]}
    chip = S and chip_of(S.part_names)
    return chip.limits() if chip else limits_of(pin_file and pin_file.get("mcu"))


def run_project(schematic: str | None, project: str, firmware: str | None, options: dict | None, mcu: str | None, **run) -> dict:
    """{build, pins, and what run_firmware returns}: without the run when the build fails or the caller wants no more than that."""
    options = fw_build.check_options(options)
    only = options.pop("only", False)
    if not schematic and not only:
        raise ValueError("schematic: the board to run it on (or build={'only': True} to compile alone)")
    S = _Sch(schematic, mcu) if schematic else None
    try:
        pin_file = firmware or read_firmware(project)["source"]
    except FileNotFoundError:                   # an Arduino sketch has none
        pin_file = None
    pins = read_firmware(pin_file) if pin_file else None
    built = fw_build.build(project, options, _limits(Path(project), S, pins))
    out = {"build": built}
    if S and pins:
        c = check_pins(S, pins)
        out["pins"] = {k: c[k] for k in ("passed", "findings", "warnings", "unknown") if k in c}
    elif S:
        out["pins"] = {"passed": None, "why": f"not checked: no pin file ({', '.join(('.ioc', 'pins.json', '.overlay', '.dts'))}) in the project"}
    if only:
        return out
    if not built["ok"]:
        return {**out, "ran_seconds": 0.0, "errors": ["not run: the build failed"]}
    if isinstance(built["elf"], list):
        raise ValueError(f"the project makes several programs: {', '.join(built['elf'])}. Give the one to run as elf, or name it in build={{'target': ...}}")
    return {**out, **run_firmware(schematic, built["elf"], pin_file, mcu=mcu, **run)}
