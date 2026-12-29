"""A chip of the user's own as a part of a board's Renode simulation: its C# model (data/silicon/model.cs) and what each of
its pins is joined to. renode_parts calls it for the parts that match a chip the caller named."""
from __future__ import annotations

import re
from pathlib import Path

from .build import Built, Pin, build
from .description import SPI_PINS, load, pin_key
from .fpga import device, fresh, notes as pin_notes
from .sim import RESET_CLOCKS

MODEL = Path(__file__).parents[1] / "data" / "silicon" / "model.cs"
NAMESPACE = "SPI"
POLL_HZ = 10_000            # how often the chip is brought up to the machine's time when nothing reaches it
FREE_LINE = 100             # a place on a GPIO port that is no pin of it, for a chip that is on no bus
STM32_SPI = "SPI.STM32SPI"  # Renode's model of the SPI with CR1 at its first address
NOT_CHECKED = ("SPI clock rate, set-up and hold times are not checked against the firmware's (the chip is simulated at its chip.json's "
               "{hz} Hz)")
AN_FPGA = ("it is an FPGA, simulated with {what} in it from the start: a real one's pins do nothing until it has loaded itself from its flash "
           "memory (about {ms} ms by default, by its maker's figures). That memory, its supplies and the pins that load it are not simulated")


def class_name(part: str) -> str:
    return part.upper() + "Chip"


def load_chips(paths) -> dict:
    """{part: entry} of the chips the caller named (chip.json files or their folders), built, each entry in the shape of
    renode_parts.load_register_tables' so that match_table finds a board's part for it. One that is for an FPGA is also found by the
    FPGA's part number."""
    out = {}
    for p in [paths] if isinstance(paths, (str, Path)) else paths or []:
        d = load(p)
        fresh(d)
        built = build(d)
        if d.part.upper() in out:
            raise ValueError(f"two chips are called {d.part}: {out[d.part.upper()]['path']} and {d.path}")
        # an FPGA's name goes on with its speed, temperature and packing (SG48ITR): an ordering code, so its rule is "code"
        parts = {d.part: "part", **({device(d)[0]: "code"} if d.fpga.get("pins") else {})}
        table = {"part": d.part, "parts": list(parts), "order_codes": [], "bus": "spi" if d.spi else None, "datasheet": ""}
        out[d.part.upper()] = {"path": str(d.path), "table": table, "rules": {re.sub(r"\W", "", p.upper()): rule for p, rule in parts.items()}, "maker": None, "chip": built}
    return out


def _settable(built: Built) -> list[tuple[int, Pin]]:
    """The chip's inputs that a run may set by name, each with its number."""
    return [(i, p) for i, p in enumerate(built.pins) if not p.output and built.role(p) not in ("clock", "sck", "mosi")]


def inputs(built: Built) -> list[str]:
    return [p.key for _, p in _settable(built)]


def write_model(built: Built, out: Path) -> Path:
    """The chip's C# model into the folder out."""
    d = built.description
    number = (lambda name: str(built.number(name))) if d.spi else (lambda name: "-1")
    spi = {k.upper(): number(getattr(d.spi, k, "")) for k in SPI_PINS}
    values = {"PART": d.part, "CLASS": class_name(d.part), "LIBRARY": str(built.library).replace('"', '""'),
              "FOLDER": str(d.folder).replace('"', '""'), "HZ": str(d.hz),
              "HALF": str(d.spi_half), "RESET_CLOCKS": str(RESET_CLOCKS), "POLL_HZ": str(POLL_HZ), **spi,
              "RESET": str(built.number(d.reset)) if d.reset else "-1", "RESET_ACTIVE": str(d.reset_active), "MODE": str(d.spi.mode if d.spi else 0),
              "OUTPUTS": ", ".join(str(i) for i, p in enumerate(built.pins) if p.output and built.role(p) != "miso"),
              "PROPERTIES": "\n".join(f"        public int {p.key} {{ get {{ return get(chip, {i}); }} set {{ Input({i}, value != 0); }} }}"
                                      for i, p in _settable(built))}
    text = MODEL.read_text(encoding="utf-8")
    for k, v in values.items():
        text = text.replace(f"@{k}@", v)
    f = out / f"{class_name(d.part)}.cs"
    f.write_text(text, encoding="utf-8")
    return f


def _idle_level(S, net: str) -> int | None:
    """The level a net has when nothing drives it: a rail's, or that of the rail its resistors go to; None if that isn't one."""
    from ..sim.firmware import _ground, _head
    if _ground(net) or S.supply(net):
        return int(not _ground(net))
    ends = [e for r, _ in S.nets.get(net, []) if _head(r) == "R" and (e := S.two_pin(r))]
    rails = {int(not _ground(o)) for e in ends for o in e if o != net and S.supply(o)}
    return rails.pop() if len(rails) == 1 else None


def _fpga_notes(d) -> list[str]:
    """What to know of a chip that is loaded into an FPGA, whichever symbol it has on the board."""
    what = device(d)[1].family.tested if d.fpga.get("made_from") else "the Verilog as written, not its bitstream,"
    return [AN_FPGA.format(what=what, ms=device(d)[1].loads_ms), *pin_notes(d, d.fpga["pins"])]


def _on_fpga(S, ref: str, at: dict, d) -> tuple[dict, dict, list]:
    """({chip pin: net}, {chip pin: symbol pin}, notes) of a symbol of the FPGA itself, whose pins have the FPGA's names: the chip's
    are found by their numbers, at."""
    from ..sim.firmware import _ground
    from ..sim.renode_parts import _mcu_pins_on
    symbol = S.parts[ref].get("pins", {})
    if gone := sorted({n for n in at.values() if n not in symbol}, key=lambda n: (len(n), n)):
        raise ValueError(f"{ref} has no pin {', '.join(gone)}, where the design has pins: every unit of its symbol must be on the schematic")
    notes = _fpga_notes(d)
    nets = {n: p.get("net", "") for n, p in symbol.items()}
    other = [n for n, net in nets.items() if n not in at.values() and net and not _ground(net) and not S.supply(net) and _mcu_pins_on(S, net)]
    if other:
        named = ", ".join(f"{symbol[n].get('name')} ({n})" for n in other)
        notes.append(f"the design has nothing on {named}, which the board joins to the microcontroller")
    return {k: nets[n] for k, n in at.items()}, at, notes


def wire(S, ref: str, built: Built, outputs: set | None) -> dict:
    """What the schematic joins the pins of the part ref to:
    {"lines": the part's .repl lines, "gpio": {port: [[line, pin number]]} for the microcontroller's outputs, "port": a port
    one of the pins is on (or None), "notes": what the simulation leaves out, "spi": {sck, mosi, miso, cs: symbol pin}}.
    outputs: the MCU pins (PA5) the firmware's pin file says it drives; None without that file.
    A symbol of the FPGA the chip is fitted to has the FPGA's pin names: its pins are found by the numbers of the chip.json."""
    from ..sim.firmware import _ground, _renode_port, pin_name
    from ..sim.renode_parts import _mcu_pins_on
    d, symbol = built.description, S.parts[ref].get("pins", {})
    nets, nums, notes = {}, {}, []
    at = {pin_key(n): str(number) for n, number in d.fpga.get("pins", {}).items()}
    names = {pin_key(p.get("name", "")) for p in symbol.values()}
    if at and not {p.key for p in built.pins} <= names:
        nets, nums, notes = _on_fpga(S, ref, at, d)
    else:
        for num, p in symbol.items():
            key = pin_key(p.get("name", ""))
            if key in nets and nets[key] != p.get("net", ""):
                raise ValueError(f"{ref}: two pins of its symbol are called {p['name']}")
            nets[key], nums[key] = p.get("net", ""), num
        if d.fpga.get("made_from"):
            notes += _fpga_notes(d)
    if missing := [p.name for p in built.pins if p.key not in nets]:
        raise ValueError(f"the symbol of {ref} has no pin for {', '.join(missing)} of {d.part} ({d.path}); it has "
                         f"{', '.join(sorted(p.get('name', '') for p in symbol.values()))}")
    out = {"lines": [], "gpio": {}, "port": None, "notes": notes, "releases": bool(d.spi) and built.pins[built.number(d.spi.miso)].inout}
    out["spi"] = {k: nums[pin_key(getattr(d.spi, k))] for k in SPI_PINS} if d.spi else {}
    starts = {"reset": 1 - d.reset_active, "cs": 1}
    levels = []
    for i, p in enumerate(built.pins):
        role, net = built.role(p), nets[p.key].lstrip("/")
        joined = bool(net) and S.wired(net, nums[p.key])
        if role == "clock" and not joined:
            out["notes"].append(f"clock pin {p.name} is joined to nothing: the chip was simulated with its {d.hz} Hz all the same")
        if role in ("clock", "sck", "mosi", "miso"):        # the SPI lines: renode_parts compares them with the bus
            continue
        if not joined:
            if role is None and not p.output:
                out["notes"].append(f"input {p.name} is joined to nothing and was simulated as 0")
            continue
        rail = _ground(net) or S.supply(net)        # over a resistor from a rail lie other nets, which don't move it
        on_net = [n for r, n in S.nets.get(net, []) if r == S.mcu] if rail else _mcu_pins_on(S, net)
        gpios = [g for n in on_net if (g := pin_name(S.pin(S.mcu, n).get("name"))) and _renode_port(g)]
        # a net that the firmware drives is no rail, whatever it is called (EN_PWR)
        level = None if p.output or rail and set(gpios) & (outputs or set()) else _idle_level(S, net)
        if level is not None and gpios and (role != "cs" or rail) and not set(gpios) & (outputs or set()):
            # Renode would give the pin the 0 of an MCU pin that nobody drives
            out["notes"].append(f"{p.name} is held at {level} by the board: that {', '.join(gpios)} on the same net drives it is not in "
                                f"the firmware's pin file{'' if outputs is not None else ' (none was given)'}, so it was left out")
            gpios = []
        for port, line in map(_renode_port, gpios):
            out["port"] = port
            if not p.output:
                out["gpio"].setdefault(port, []).append([line, i])
        if p.inout and gpios:
            out["notes"].append(f"inout {p.name}: the firmware's level reaches the chip, what the chip puts on it doesn't reach the firmware")
        if p.output and gpios:
            out["lines"].append(f"    {i} -> {' | '.join(f'{port}@{line}' for port, line in map(_renode_port, gpios))}")
        if level is not None and level != starts.get(role, 0):
            levels.append(f"        {p.key} {level}")
        elif level is None and not gpios and role is None:
            out["notes"].append(f"{p.way} {p.name} on {net}: what is there isn't simulated"
                                + ("" if p.output else f"; it was 0 (run_firmware's inputs can set it: {{\"part\": \"{ref}\", \"set\": {{\"{p.key}\": 1}}}})"))
    if levels:
        out["lines"] += ["    init:", *levels]
    if d.spi:
        out["notes"].append(NOT_CHECKED.format(hz=d.spi.hz))
    return out


def spi_lines(chip: dict, lines_of: dict, controller: str) -> tuple[list[str], list[str], str | None]:
    """(.repl lines, notes, why not) of a chip's SPI pins against the bus they are on. lines_of: {SCK, MOSI, MISO: [symbol pins on
    that line of the controller]}. A pin on another line than its own, or no clock: such a board doesn't work, so it isn't simulated."""
    repl, notes = [], []
    for line in ("SCK", "MOSI", "MISO"):
        num = chip["spi"][line.lower()]
        if num in lines_of.get(line, ()):
            continue
        on = next((other for other, nums in lines_of.items() if num in nums), None)
        if on or line == "SCK":
            return [], [], f"its {line} pin ({num}) is on {f'{on} of {controller}' if on else 'no SCK'}, not on {line} of {controller}"
        repl.append(f"    {line.lower()}Wired: false")
        notes.append(f"its {line} pin is not on {line} of {controller}: "
                     + ("the chip was given no data" if line == "MOSI" else "the firmware read zeros"))
    return repl, notes, None


def spi_control(cpu: str | None, controller: str) -> tuple[list[str], list[str]]:
    """(the .repl line that tells a chip where the firmware's SPI mode is, none), or (none, the note that the mode isn't compared and why)."""
    from ..sim.firmware import renode_bases
    bases = renode_bases(cpu) if cpu else {}
    kind, base = bases.get(controller, (None, 0))
    if kind == STM32_SPI:
        return [f"    spiControl: {base:#x}"], []
    why = f"{controller} of {cpu} is another kind of SPI ({kind}) than the one that can be read" if kind else f"Renode's file for {cpu or 'this chip'} {'has no ' + controller if bases else 'was not found'}"
    return [], [f"the firmware's SPI mode and bit order are not compared with the chip's: {why}"]
