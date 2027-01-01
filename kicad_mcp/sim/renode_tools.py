"""The renode tool: firmware debugged in a simulation that stays open between calls. This module checks and passes on;
renode_session owns the process, renode_debug and renode_trace do the work."""
from __future__ import annotations

import contextlib
import re
from collections import Counter

from . import renode_debug as D
from . import renode_session as R
from . import renode_trace as T
from ..answer import first
from ..app import mcp
from .elf_info import read_elf
from .firmware import _renode_port, pin_name

LEVELS = {"noisy": -1, "debug": 0, "info": 1, "warning": 2, "error": 3}
_LOGGED = re.compile(r"^(?:\[[\d:.]+\]\s+)?\[([A-Z]+)\] (.*?)(?: \((\d+)\))?$")         # (n): the n-th of the same in a row


@contextlib.contextmanager
def _looking(id: str):
    """A simulation to look into: one of renode(open), or an open bench's while it stands still."""
    if id in R.sessions():
        yield R.session(id)
        return
    from .backend_renode import RenodeBackend
    from .bench import _BENCHES
    from .cosim_tools import _OPEN
    if id not in _BENCHES and id not in _OPEN:
        R.session(id)           # says what is open
    b = _BENCHES[id] if id in _BENCHES else _OPEN[id].bench
    if not isinstance(b.backend, RenodeBackend):
        raise ValueError(f"{id} runs in {type(b.backend).__name__}, which this can't look into: only Renode's benches")
    with b._turn():
        yield R.Session.attach(b.backend._r, "bench", b.elf, b.plan["cpu"])


def _mine(id: str) -> R.Session:
    """A simulation whose time this tool moves."""
    from .bench import _BENCHES
    from .cosim_tools import _OPEN
    if id in _OPEN:
        raise ValueError(f"{id} is a co-simulation: cosimulate(id, run_s=...) moves its time; registers, memory, peripheral, stack and symbols work here")
    if id in _BENCHES:
        raise ValueError(f"{id} is a bench: move its time with bench(id, run_s=...); registers, memory, peripheral, stack and symbols work here")
    return R.session(id)


@mcp.tool()
def list_renode_platforms(match: str | None = None) -> dict:
    """The chips and boards for renode(open), those with every word of match: cpus and boards by the names that Renode itself has, and
    boardman's own chips, which have models of everything a Bluetooth program uses."""
    return R.platforms(match)


@mcp.tool()
def renode_open(elf: str | None = None, platform: str | None = None, firmware: str | None = None, machines: dict[str, dict] | None = None,
                links: list[dict] | None = None, mips: float | None = None) -> dict:
    """Load firmware (an ELF, best built with -g) on a simulated chip and leave it standing at its start. platform: a name
    from list(renode_platforms={}), or a .kicad_sch: that board's chip with its LEDs, buttons and the bus parts Renode
    models (firmware: its pin file). Several chips: machines={'a': {'elf': ..., 'platform': ...}, 'b': ...} joined by
    links=[{'type': 'uart', 'ends': ['a.usart1', 'b.usart1']}] (also can, ethernet, 802154, and ble between the radios of two nRF chips,
    ends ['a.radio', 'b.radio']). mips: million
    instructions per simulated second. Returns the id for the other kinds; close it when done (the server closes all
    when it stops)."""
    if machines is None:
        if not elf or not platform:
            raise ValueError("give elf and platform, or machines")
        machines = {"chip": {"elf": elf, "platform": platform, **({"firmware": firmware} if firmware else {})}}
    elif elf or platform or firmware:
        raise ValueError("give elf and platform for one chip, or machines for several, not both")
    if not machines:
        raise ValueError("machines is empty")
    key, s = R.open_session(machines, links, mips)
    out = {"id": key, "machines": {m.name: {
        "platform": m.platform, "cpu": m.model, "entry": m.elf.name(m.elf.entry & ~1), "uarts": D.uart_names(s, m),
        "peripherals": len(D._peripherals(s, m)), "lines": m.elf.debug,
        **({"leds": sorted(m.board["leds"]), "buttons": sorted(m.board["buttons"]), "not_modelled": m.board["not_modelled"]} if m.board else {})}
        for m in s.machines.values()}}
    if s.links:
        out["links"] = s.links
    s.said = []
    return out


@mcp.tool()
def renode_close(id: str) -> dict:
    """End a simulation; its files (traces, snapshots) go with it."""
    _mine(id)
    R.close_session(id)
    return {"closed": id, "open": list(R.sessions())}


@mcp.tool()
def renode_state(id: str | None = None) -> dict:
    """Where a simulation stands: its time, each processor's place, breakpoints, links, snapshots. No id: every open one."""
    if id is None:
        from .bench import _BENCHES
        return {"open": {k: {"t": s.now["t"], "machines": {m.name: m.platform for m in s.machines.values()}, **({"dead": s.dead} if s.dead else {})}
                         for k, s in R.sessions().items()}, "benches": list(_BENCHES)}
    with _looking(id) as s:
        return {"t": s.now["t"], **D.where(s), **D.breakpoints(s), "links": s.links, "snapshots": list(getattr(s, "saved", {})),
                **({"fault": f} if (f := {m.name: x for m in s.machines.values() if (x := s.fault(m))}) else {})}


@mcp.tool()
def renode_run(id: str, seconds: float = 0.1, until: list[str] | None = None, machine: str | None = None) -> dict:
    """Let simulated time pass: `seconds`, or less when a breakpoint or one of `until` comes first ('main' and the other
    forms a breakpoint has, 'uart:ready' or 'uart:usart1:ready' for printed text). Returns why and where it stopped,
    what the serial ports sent meanwhile, a fault's cause, and what the firmware used that isn't simulated."""
    return D.run(_mine(id), seconds, until, machine)


@mcp.tool()
def renode_step(id: str, count: int = 1, by: str = "instruction", machine: str | None = None) -> dict:
    """Go on by single steps (count, at most 1000). by: 'instruction', 'over' (a call counts as one), 'line' (of the
    source; the ELF needs -g), 'out' (until the function returns)."""
    return D.step(_mine(id), count, by, machine)


@mcp.tool()
def renode_breakpoints(id: str, add: list[str] | None = None, remove: list[int] | None = None, machine: str | None = None) -> dict:
    """Set and remove breakpoints; returns all with how often each was hit. add: 'main', 'main+0x12' or '0x8000124' (that
    code is reached), 'write:counter' or 'read:usart1.BaudRate' (that variable or peripheral register is accessed),
    'irq:SysTick' (that interrupt's handler starts)."""
    return D.breakpoints(_mine(id), add, remove, machine)


@mcp.tool()
def renode_registers(id: str, names: list[str] | None = None, set: dict[str, int] | None = None, machine: str | None = None) -> dict:
    """The processor's registers, with the symbol each points into. names: only these, or special ones like CONTROL.
    set: {'R0': 5} changes some first."""
    if set:
        _mine(id)
    with _looking(id) as s:
        return D.registers(s, names, set, machine)


@mcp.tool()
def renode_memory(id: str, at: str, size: int | None = None, format: str = "hex", write: str | None = None, machine: str | None = None) -> dict:
    """Memory at a variable's name, 'name+4' or an address. size: bytes (default the variable's own). format: hex, words,
    text (up to its 0 byte) or code (disassembled). write: bytes in hex to put there first ('01 ff'). Peripherals are
    refused: reading one can change it."""
    if write is not None:
        _mine(id)
    with _looking(id) as s:
        return D.memory(s, at, size, format, write, machine)


@mcp.tool()
def renode_peripheral(id: str, name: str | None = None, register: str | None = None, write: int | None = None, machine: str | None = None) -> dict:
    """The chip's peripherals: no name lists them; a name gives its registers by name, but for those that reading
    changes; register (a name, or an offset like '0x04') gives that one, whatever reading it does; write puts a 32-bit
    value there first."""
    if write is not None:
        _mine(id)
    with _looking(id) as s:
        return D.peripheral(s, name, register, write, machine)


@mcp.tool()
def renode_symbols(find: str | None = None, id: str | None = None, elf: str | None = None, machine: str | None = None) -> dict:
    """Functions and variables of an ELF: find is part of a name (a regular expression) or an address, which gives the
    symbol and source line it is in; without find, the flash and RAM it takes and the largest of each. From an open simulation (id) or a file (elf); needs no Renode for a file."""
    if (id is None) == (elf is None):
        raise ValueError("give id or elf")
    if elf is not None:
        return D.symbols(read_elf(elf), find)
    with _looking(id) as s:
        return D.symbols(s.machine(machine)[0].elf, find)


@mcp.tool()
def renode_stack(id: str, locals: bool = False, show: list[str] | None = None, machine: str | None = None) -> dict:
    """The calls that led to where the processor is, with arguments and source lines, also through interrupts.
    locals: the innermost function's variables; show: values by name ('st.count', '*p', 'buf[2]'). Uses the gdb of the
    chip's toolchain or gdb-multiarch; without one the frames are guesses, marked so."""
    with _looking(id) as s:
        return D.stack(s, locals, show, machine)


@mcp.tool()
def renode_trace(id: str, what: str, seconds: float = 0.005, only: list[str] | None = None, machine: str | None = None) -> dict:
    """Run on for `seconds` and record: 'profile' (which functions the time goes to), 'calls' (how often each was called
    and how long it took), 'instructions' (the hottest addresses; at most 0.005 s), 'peripherals' (reads and writes of
    each register of the ones in `only`, and from where). Returns a summary and the file with all of it."""
    return T.record(_mine(id), what, seconds, only, machine)


@mcp.tool()
def renode_log(id: str, element: str | None = None, level: str | None = None, find: str | None = None, machine: str | None = None) -> dict:
    """What Renode and its chip models said: counts per message and the last 20. element, level: from now on log this
    peripheral ('usart1', or everything) in this detail: noisy, debug, info, warning, error; find: only messages with
    this text."""
    s = _mine(id)
    m = s.machine(machine)[0] if element else None
    if level is not None:
        if level not in LEVELS:
            raise ValueError(f"level must be one of {', '.join(LEVELS)}")
        if element is not None:
            D._known(s, m, element)
        s.log_level(m.name if element else None, element, LEVELS[level])
    file, _ = s.detailed()
    rows = [(m[1].lower(), m[2], int(m[3] or 2) - 1) for ln in file.read_text(encoding="utf-8", errors="replace").splitlines() if (m := _LOGGED.match(ln))]
    rows = [r for r in rows if (find is None or find.lower() in r[1].lower()) and (element is None or f"{element}:" in r[1])]
    same, levels = Counter(), Counter()
    for lv, t, n in rows:
        same[lv, re.sub(r"0x[0-9A-Fa-f]+|\b\d+\b", "#", t)] += n
        levels[lv] += n
    return {"messages": sum(levels.values()), "by_level": dict(levels),
            "kinds": first([{"count": n, "level": lv, "message": t} for (lv, t), n in same.most_common()], 20),
            "last": [f"{lv}: {t}" for lv, t, _ in rows[-20:]], "file": str(file)}


@mcp.tool()
def renode_snapshot(id: str, save: str | None = None, load: str | None = None) -> dict:
    """Keep the whole simulation as it is under a name, or go back to one: time, memory, every chip. Breakpoints stay as
    they are now. Snapshots go when the simulation is closed."""
    s = _mine(id)
    if (save is None) == (load is None):
        raise ValueError("give save or load")
    if save is not None:
        if not R.NAME.match(save):
            raise ValueError(f"snapshot name {save!r}: letters, digits and _ only")
        s.save(save)
        D.rearm(s)
        return {"saved": save, "t": s.now["t"], "snapshots": list(s.saved)}
    s.load(load)
    D.rearm(s)
    return {"loaded": load, "t": s.now["t"], **D.where(s)}


@mcp.tool()
def renode_input(id: str, uart: dict[str, str] | None = None, pins: dict[str, bool] | None = None, set: dict[str, dict] | None = None,
                 link: dict[str, bool] | None = None, reset: bool = False, machine: str | None = None) -> dict:
    """What the world does to the chip, before the next run. uart: {'usart1': 'ping\\r'} typed in; pins: {'PA3': true} a
    level, or a button of the board by its reference (true: pressed); set: {'i2c1.bme280': {'Temperature': 21.5}} a
    simulated part's values (an empty {} lists what it has); link: {'uart1': false} cuts a link; reset: restart the chip."""
    s = _mine(id)
    out: dict = {"t": s.now["t"]}
    if not (uart or pins or set or reset or link):
        raise ValueError("give uart, pins, set, link or reset")
    m = s.machine(machine)[0] if uart or pins or set or reset else next(iter(s.machines.values()))
    if reset:
        s._to_run()
        s.at(m.name)
        s.cmd("machine Reset")
        out["reset"] = m.name
    for name, on in (link or {}).items():
        s.set_link(name, bool(on))
    s.at(m.name)
    for port, text in (uart or {}).items():
        if port not in D.uart_names(s, m):
            raise KeyError(f"no serial port {port!r} in {m.name}; there are {', '.join(D.uart_names(s, m))}")
        codes = list(str(text).encode("utf-8"))
        for i in range(0, len(codes), 64):
            s.py(f"_tw_type('{m.name}', '{port}', {codes[i:i + 64]})")
    for pin, level in (pins or {}).items():
        buttons = (m.board or {}).get("buttons", {})
        if pin in buttons:
            from .firmware import _ident
            s.cmd(f"sysbus.{buttons[pin]['port']}.{_ident(pin)} {'Press' if level else 'Release'}")
        elif p := _renode_port(pin_name(str(pin)) or ""):
            D._known(s, m, p[0])
            s.cmd(f"sysbus.{p[0]} OnGPIO {p[1]} {'true' if level else 'false'}")
        else:
            raise ValueError(f"pin {pin!r}: give one like 'PA3' or 'P0.13'" + (f", or a button: {', '.join(buttons)}" if buttons else ""))
    for path, values in (set or {}).items():
        if not re.fullmatch(r"\w+(?:\.\w+)*", str(path)):
            raise ValueError(f"set {path!r}: a part's path, like 'i2c1.bme280'")
        have = s.ask(f"_tw_properties('{m.name}', 'sysbus.{path}')")
        if wrong := sorted(k for k in values if k not in have):
            raise KeyError(f"{path} has no {', '.join(wrong)}; it has {', '.join(have) or 'nothing to set'}")
        for k, v in values.items():
            s.cmd(f"sysbus.{path} {k} " + (("true" if v else "false") if isinstance(v, bool) else repr(float(v)) if not float(v).is_integer() else str(int(v))))
        out.setdefault("set", {})[path] = s.ask(f"_tw_properties('{m.name}', 'sysbus.{path}')")
    if link:
        out["links"] = s.links
    return out
