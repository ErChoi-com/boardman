"""What one does with a simulation that stands still: look at the processor, memory, peripherals and the stack, set
breakpoints, and run or step to the next place of interest. Each function takes a renode_session.Session."""
from __future__ import annotations

import re
import struct

from ..answer import first, near
from ..installed import how_to_get, offers
from . import chip_platforms
from .backend_renode import RenodeError
from .elf_info import ARM
from .firmware import nothing_at
from .renode_session import MAX_SECONDS, Machine, Session

MOST_STEPS = 1000
MOST_BYTES = 4096
MOST_POINTS = 30
# registers whose reading changes them (a byte leaves a queue, a flag is cleared): read only when asked for by name
READ_CHANGES = re.compile(r"data|fifo|receive|rx|buffer|clear|acknowledge|status2|popup|pop\b", re.I)
_POINT = re.compile(r"(write|read|irq):(.+)\Z")
_REGISTER_ROW = re.compile(r"^\|\s*(\w+(?: / \w+)?)\s*\|\s*(\d+)\s*\|\s*(0x[0-9A-Fa-f]+)\s*\|", re.M)
_CODE = re.compile(r"^\s*0x([0-9A-Fa-f]+):\s+((?:[0-9A-Fa-f]{2,8}\s)+)\s*(.*)$", re.M)
FIRST_REGISTERS = ("PC", "SP", "LR")


def _place(m: Machine, address: int, lines: dict | None = None) -> str:
    line = (lines if lines is not None else m.elf.lines([address])).get(address)
    return m.elf.name(address) + (f" ({line})" if line else "")


def _code(s: Session, m: Machine, cpu: str, address: int, size: int) -> list[dict]:
    s.at(m.name)
    out = s.cmd(f"{cpu} DisassembleBlock {address:#x} {size}")
    return [{"at": f"{int(a, 16):#010x}", "code": " ".join(t.split())} for a, _, t in _CODE.findall(out)]


def where(s: Session) -> dict:
    """Each processor's place: {'cpu' or 'a.cpu': {pc, at, next}}."""
    out = {}
    for m in s.machines.values():
        for cpu in m.cpus:
            pc, halted = s.now["pc"].get(f"{m.name}.{cpu}", (0, False))
            row = {"pc": f"{pc:#010x}", "at": _place(m, pc) if pc else "not started"}
            if pc:
                try:
                    code = _code(s, m, cpu, pc, 4)
                    row["next"] = code[0]["code"] if code else None
                except RenodeError:
                    pass
            if halted:
                row["halted"] = True
            out[cpu if len(s.machines) == 1 else f"{m.name}.{cpu}"] = row
    return out


def _stopped(s: Session, state: dict) -> dict:
    """The answer of a run or a step: why it stopped, when, where, and what was printed meanwhile."""
    why, more = [], {}
    for what, ident, _machine, extra in state["stops"]:
        point = s.points.get(ident) if isinstance(ident, int) else None
        if point:
            point["hits"] += 1
        if what in ("breakpoint", "watch") and point:
            why.append(f"breakpoint {ident}: {point['on']}" if ident > 0 else f"until {point['on']}")
        if what == "watch":
            more["value"] = f"{extra[1]:#x}"
            more["note"] = "stopped just before the access: step once to have it done"
        elif what == "uart":
            why.append(f"{ident} printed {extra!r}")
        elif what == "wall":
            why.append("the wall-clock limit: call run again to go on, or ask for less time")
    if any(x[1] == 0 for x in state["stops"]) or not state["stops"]:
        why.append("step done")
    out = {"stopped": "; ".join(dict.fromkeys(why)) or "time", "t": round(state["t"], 9), **where(s), **more}
    for m in s.machines.values():
        if f := s.fault(m):
            out.setdefault("fault", {})[m.name] = f
    out["uart"] = {k if len(s.machines) > 1 else k.split(".", 1)[1]: v for k, v in state["uart"].items()}
    errors = list(dict.fromkeys(t for level, t in s.said if level == "error"))
    missing = []
    for level, t in s.said:
        if level == "warning" and (n := nothing_at(t)):
            pc, name, at = n
            what = name or f"{at & ~0x3FF:#010x}"
            if pc == at:
                errors.append(f"the firmware jumped to {pc:#x}, where there is no memory")
            elif what not in s.told:
                s.told.add(what)
                missing.append(what)
    s.said = []
    if errors:
        out["errors"] = first(list(dict.fromkeys(errors)), 20)
    if missing:         # once each: a loop that polls one would fill every answer
        out["not_simulated"] = missing
    return out


# ----------------------------------------------------------------------------- breakpoints
def _break_address(m: Machine, at: str | int) -> int:
    a = m.elf.address(at)
    return a & ~1 if m.elf.machine == ARM else a


def _on(s: Session, on: str, machine: str | None) -> dict:
    """What a breakpoint's text means: {machine, cpu, address, access?, width?}."""
    m, cpu = s.machine(machine)
    p = _POINT.match(on)
    if not p:
        return {"machine": m.name, "cpu": cpu, "address": _break_address(m, on)}
    what, at = p[1], p[2].strip()
    if what == "irq":
        if m.elf.machine != ARM or not m.model.startswith("cortex-m"):
            raise ValueError("irq: works on a Cortex-M's handlers; elsewhere give the handler's name")
        handler = next((n for n in (at, f"{at}_Handler", f"{at}_IRQHandler", f"{at.lower()}_handler", f"{at.lower()}_isr") if n in m.elf.symbols), None)
        if handler is None:
            raise KeyError(f"no handler for {at!r}: give its function's name as a breakpoint")
        return {"machine": m.name, "cpu": cpu, "address": _break_address(m, handler)}
    name, _, register = at.partition(".")
    if register and at not in m.elf.symbols and name not in m.elf.symbols:
        return {"machine": m.name, "cpu": cpu, "access": what, "width": 4, "address": register_address(s, m, name, register)}
    size = m.elf.symbols[at].size if at in m.elf.symbols else 4
    return {"machine": m.name, "cpu": cpu, "access": what, "width": size if size in (1, 2, 4) else 4, "address": m.elf.address(at)}


def _arm(s: Session, ident: int, p: dict, again: bool = False):
    if "access" in p:
        s.at(p["machine"])
        s.cmd(f"sysbus AddWatchpointHook {p['address']:#x} {p['width']} {p['access'].capitalize()} "
              f"\"import sys; sys.tw_watched({ident}, '{p['machine']}', cpu, address, value)\"")
        if again:
            s.py(f"_tw_watching({ident}, '{p['machine']}', '{p['cpu']}')")
    else:
        s.py(f"_tw_break({ident}, '{p['machine']}', '{p['cpu']}', {p['address']})")


def _disarm(s: Session, ident: int):
    p = s.points.pop(ident)
    if "access" not in p:
        s.py(f"_tw_unbreak({ident})")
        return
    s.at(p["machine"])
    s.cmd(f"sysbus RemoveAllWatchpointHooks {p['address']:#x}")     # Renode takes all at an address: put the others back
    for i, q in s.points.items():
        if "access" in q and (q["machine"], q["address"]) == (p["machine"], p["address"]):
            _arm(s, i, q)


def rearm(s: Session):
    """The breakpoints put back on machines that a snapshot took them off."""
    for i, p in s.points.items():
        _arm(s, i, p, again=True)


def breakpoints(s: Session, add: list | None = None, remove: list | None = None, machine: str | None = None) -> dict:
    gone = [i for i in remove or [] if i not in s.points]
    if gone:
        raise KeyError(f"no breakpoint {', '.join(map(str, gone))}; there are {', '.join(map(str, s.points)) or 'none'}")
    if len(s.points) + len(add or []) > MOST_POINTS:
        raise ValueError(f"at most {MOST_POINTS} breakpoints")
    new = [{"on": str(on), "hits": 0, **_on(s, str(on), machine)} for on in add or []]       # all of them read before any is set
    for i in dict.fromkeys(remove or []):
        _disarm(s, i)
    for p in new:
        ident = next(s._point_ids)
        _arm(s, ident, p)
        s.points[ident] = p
    return {"breakpoints": [{"id": i, "on": p["on"], "address": f"{p['address']:#010x}", "hits": p["hits"],
                             **({"machine": p["machine"]} if len(s.machines) > 1 else {})} for i, p in s.points.items()]}


# ----------------------------------------------------------------------------- time
def run(s: Session, seconds: float = 0.1, until: list | None = None, machine: str | None = None) -> dict:
    if not 0 < seconds <= MAX_SECONDS:
        raise ValueError(f"seconds must be above 0 and at most {MAX_SECONDS:g}")
    waits, stops = [], []
    for u in until or []:
        kind, _, text = str(u).partition(":")
        if kind == "uart":
            m, _ = s.machine(machine)
            port, _, rest = text.partition(":")
            ports = uart_names(s, m)
            if port in ports and rest:
                waits.append((f"{m.name}.{port}", rest))
            elif text:
                waits += [(f"{m.name}.{p}", text) for p in ports]
        else:
            stops.append({"on": str(u), "hits": 0, **_on(s, str(u), machine)})
    armed = []
    try:
        for i, p in enumerate(stops):
            _arm(s, -1 - i, p)
            s.points[-1 - i] = p
            armed.append(-1 - i)
        return _stopped(s, s.run(float(seconds), waits))
    finally:
        for i in armed:
            _disarm(s, i) if not s.dead else s.points.pop(i)


def step(s: Session, count: int = 1, by: str = "instruction", machine: str | None = None) -> dict:
    if by not in ("instruction", "over", "out", "line"):
        raise ValueError("by must be instruction, over, out or line")
    if not 1 <= count <= MOST_STEPS:
        raise ValueError(f"count must be 1 to {MOST_STEPS}")
    m, cpu = s.machine(machine)
    if not s.now["pc"].get(f"{m.name}.{cpu}", (0,))[0]:
        s.run(1e-6)                     # not started: the reset vectors are only taken by running
    if by == "instruction":
        return _stopped(s, s.step(m.name, cpu, count))
    state = None
    for _ in range(count):
        state = _step_line(s, m, cpu) if by == "line" else _step_over(s, m, cpu) if by == "over" else _step_out(s, m, cpu)
        if any(x[1] != 0 for x in state["stops"]):
            break                       # a breakpoint of the user's, or the time limit, came first
    return _stopped(s, state)


def _registers(s: Session, m: Machine, cpu: str) -> dict[str, int]:
    s.at(m.name)
    said = len(s.said)
    out = {n.split(" / ")[0]: int(v, 16) for n, _, v in _REGISTER_ROW.findall(s.cmd(f"{cpu} GetRegistersValues"))}
    del s.said[said:]                   # Renode logs an error for each register that this processor hasn't got
    return out


def _to(s: Session, m: Machine, cpu: str, address: int, sp: int) -> dict:
    """Run to an address with the stack no deeper than now: a call that calls itself doesn't stop it."""
    s.py(f"_tw_break(0, '{m.name}', '{cpu}', {address}, {sp})")
    try:
        return s.run(1.0)
    finally:
        if not s.dead:
            s.py("_tw_unbreak(0)")


CALL = re.compile(r"\b(?:blx?|jalr?|call|c\.jalr?)\b(?!\s+zero)", re.I)


def _step_over(s: Session, m: Machine, cpu: str) -> dict:
    pc = s.now["pc"][f"{m.name}.{cpu}"][0]
    code = _code(s, m, cpu, pc, 8)
    if len(code) > 1 and CALL.match(code[0]["code"]):
        return _to(s, m, cpu, int(code[1]["at"], 16), _registers(s, m, cpu)["SP"])
    return s.step(m.name, cpu, 1)


def _step_out(s: Session, m: Machine, cpu: str) -> dict:
    frames = stack(s, machine=f"{m.name}.{cpu}")["frames"]
    if len(frames) < 2 or frames[1].get("guess"):
        raise RenodeError("the caller isn't known here: set a breakpoint and run instead")
    sp = _registers(s, m, cpu)["SP"]
    return _to(s, m, cpu, _break_address(m, int(frames[1]["pc"], 16)), sp)


def _step_line(s: Session, m: Machine, cpu: str) -> dict:
    key = f"{m.name}.{cpu}"
    start = m.elf.lines([s.now["pc"][key][0]]).get(s.now["pc"][key][0])
    if start is None:
        raise RenodeError(f"no source line here: it needs a build with -g and the compiler's addr2line, or step by instruction. {how_to_get('arm-gcc')}")
    printed: dict = {}
    for _ in range(200):
        state = _step_over(s, m, cpu)
        for k, v in state["uart"].items():
            printed[k] = printed.get(k, "") + v
        pc = s.now["pc"][key][0]
        if any(x[1] != 0 for x in state["stops"]) or m.elf.lines([pc]).get(pc) not in (start, None):
            break
    return {**state, "uart": printed}


# ----------------------------------------------------------------------------- looking
def registers(s: Session, names: list | None = None, set: dict | None = None, machine: str | None = None) -> dict:
    m, cpu = s.machine(machine)
    have = _registers(s, m, cpu)
    wanted = {n.upper() for n in names or []} | {n.upper() for n in set or {}}
    upper = {n.upper(): n for n in have}
    if bad := sorted(wanted - {n for n in upper}):
        raise KeyError(f"no register {', '.join(bad)}; there are {', '.join(have)}")
    for n, v in (set or {}).items():
        s.cmd(f'{cpu} SetRegister "{upper[n.upper()]}" {m.elf.address(v):#x}')
    if set:
        have = _registers(s, m, cpu)
        s.now = {**s.now, "pc": {**s.now["pc"], f"{m.name}.{cpu}": [have.get("PC", 0), False]}}
    pick = [upper[n] for n in upper if n in wanted] if wanted else [n for n in have if n in FIRST_REGISTERS or re.fullmatch(r"[RXA]\d+", n)]
    pick.sort(key=lambda n: (n not in FIRST_REGISTERS, FIRST_REGISTERS.index(n) if n in FIRST_REGISTERS else 0))
    out = {"t": s.now["t"], "registers": {n: f"{have[n]:#010x}" for n in pick},
           "in": {n: m.elf.name(have[n]) for n in pick if m.elf.near(have[n] & ~1 if m.elf.machine == ARM else have[n])}}
    if left := [n for n in have if n not in pick and not re.fullmatch(r"[SDQ]\d+", n)]:
        out["others"] = left
    return out


def _dump(data: bytes, at: int) -> list[str]:
    return [f"{at + i:08x}  {data[i:i + 16].hex(' '):<47}  {''.join(chr(b) if 32 <= b < 127 else '.' for b in data[i:i + 16])}"
            for i in range(0, len(data), 16)]


def memory(s: Session, at: str, size: int | None = None, format: str = "hex", write: str | None = None, machine: str | None = None) -> dict:
    m, cpu = s.machine(machine)
    address = m.elf.address(at)
    if format not in ("hex", "words", "text", "code"):
        raise ValueError("format must be hex, words, text or code")
    known = m.elf.symbols.get(str(at))
    size = size if size is not None else min(max(known.size, 1), MOST_BYTES) if known and known.size else 64
    if not 1 <= size <= MOST_BYTES:
        raise ValueError(f"size must be 1 to {MOST_BYTES}")
    out = {"at": f"{address:#010x}", "is": m.elf.name(address)}
    if write is not None:
        try:
            data = bytes.fromhex(write)
        except ValueError:
            raise ValueError(f"write takes bytes in hex, like '01 ff', not {write!r}") from None
        if not 1 <= len(data) <= MOST_BYTES:
            raise ValueError(f"write 1 to {MOST_BYTES} bytes")
        s.read(m.name, address, len(data))          # refuses a peripheral, where a write would do something
        for i, b in enumerate(data):
            s.cmd(f"sysbus WriteByte {address + i:#x} {b}")
        size, out["wrote"] = len(data), len(data)
    if format == "code":
        return {**out, "code": _code(s, m, cpu, address & ~1 if m.elf.machine == ARM else address, size)}
    data = s.read(m.name, address, size)
    if format == "words":
        n = len(data) // 4
        return {**out, "words": [f"{w:#010x}" for w in struct.unpack(f"<{n}I", data[:4 * n])], "as_int": struct.unpack(f"<{n}i", data[:4 * n])}
    if format == "text":
        return {**out, "text": data.split(b"\0")[0].decode("utf-8", "replace"), "ends": b"\0" in data}
    return {**out, "hex": _dump(data, address)}


def _peripherals(s: Session, m: Machine) -> dict:
    return s.ask(f"_tw_peripherals('{m.name}')")


def uart_names(s: Session, m: Machine) -> list[str]:
    return s.ask(f"_tw_say(sorted([k.split('.', 1)[1] for k in _tw_uart if k.split('.')[0] == '{m.name}']))")


def _known(s: Session, m: Machine, name: str) -> dict:
    have = _peripherals(s, m)
    if name not in have:
        raise KeyError(f"no peripheral {name!r} in {m.name}; there are {near(have, name)}")
    return have[name]


def _find_register(regs: dict, name: str, register: str) -> str:
    low = {r.lower(): r for r in regs}
    if register.lower() in low:
        return low[register.lower()]
    near = [r for r in regs if register.lower() in r.lower()]
    if len(near) == 1:
        return near[0]
    raise KeyError(f"{name} has no register {register!r}; it has {', '.join(near or sorted(regs, key=regs.get))}")


def _registers_of(s: Session, m: Machine, name: str, p: dict) -> tuple[dict, set]:
    """({register: offset}, those that reading may change): from Renode's model, or from the chip's data file for one of chip_platforms."""
    if (regs := s.ask(f"_tw_describe('{m.name}', '{name}')")) or p["at"] is None:
        return regs, {r for r in regs if "GPIO" not in p["type"].upper() and READ_CHANGES.search(r)}
    return chip_platforms.registers(getattr(s, "own", {}).get(m.name, ""), p["at"])


def register_address(s: Session, m: Machine, name: str, register: str) -> int:
    p = _known(s, m, name)
    if p["at"] is None:
        raise ValueError(f"{name} has no address on the bus")
    if re.fullmatch(r"0x[0-9A-Fa-f]+|\d+", register):
        return p["at"] + int(register, 0)
    regs = _registers_of(s, m, name, p)[0]
    return p["at"] + regs[_find_register(regs, name, register)]


def peripheral(s: Session, name: str | None = None, register: str | None = None, write: int | None = None, machine: str | None = None) -> dict:
    m, _ = s.machine(machine)
    if name is None:
        have = _peripherals(s, m)
        return {"count": len(have), "peripherals": [{"name": n, "type": p["type"], "at": f"{p['at']:#010x}" if p["at"] is not None else None}
                                                    for n, p in sorted(have.items(), key=lambda kv: (kv[1]["at"] is None, kv[1]["at"] or 0))]}
    p = _known(s, m, name)
    out = {"name": name, "type": p["type"], "at": f"{p['at']:#010x}" if p["at"] is not None else None}
    if register is None:
        if write is not None:
            raise ValueError("write needs a register")
        regs, changed = _registers_of(s, m, name, p)
        if not regs or p["at"] is None:
            return {**out, "registers": {}, "note": "Renode's model names no registers: read one by its offset, register='0x04'"}
        plain = {r: o for r, o in sorted(regs.items(), key=lambda kv: kv[1]) if r not in changed and o + 4 <= (p["size"] or 1 << 32)}
        out["registers"] = {r: f"{s.read_register(m.name, p['at'] + o):#010x}" for r, o in plain.items()}
        if left := [r for r in regs if r not in out["registers"]]:
            out["not_read"] = left
            out["note"] = "reading those may change the peripheral: ask for one by name"
        return out
    address = register_address(s, m, name, register)
    if write is not None:
        s.at(m.name)
        s.cmd(f"sysbus WriteDoubleWord {address:#x} {int(write) & 0xFFFFFFFF:#x}")
    value = s.read_register(m.name, address)
    return {**out, "register": register, "address": f"{address:#010x}", "value": f"{value:#010x}", "bits_set": [b for b in range(32) if value >> b & 1]}


def symbols(elf, find: str | None) -> dict:
    if find is None:
        by = sorted(elf.symbols.values(), key=lambda x: -x.size)
        rows = {k: first([{"name": x.name, "size": x.size} for x in by if x.kind == kind and x.size], 12) for k, kind in (("functions", 2), ("data", 1))}
        return {"flash": elf.flash, "ram": elf.ram, "largest": rows, "note": "bytes; RAM without stack and heap, unless the linker script sets them aside"}
    if re.fullmatch(r"0x[0-9A-Fa-f]+", find):
        a = int(find, 16)
        n = elf.near(a & ~1 if elf.machine == ARM else a)
        return {"address": find, "is": elf.name(a), "line": elf.lines([a]).get(a), **({"start": f"{n[0].address:#010x}", "size": n[0].size} if n else {})}
    try:
        pattern = re.compile(find, re.I)
    except re.error as e:
        raise ValueError(f"find {find!r} is not a pattern: {e}") from None
    hits = sorted((x for x in elf.symbols.values() if pattern.search(x.name)), key=lambda x: (x.name.lower() != find.lower(), len(x.name), x.name))
    lines = elf.lines([x.address for x in hits])
    return {"count": len(hits), "symbols": first([{"name": x.name, "address": f"{x.address:#010x}", "size": x.size,
                                                   "kind": {1: "data", 2: "function"}.get(x.kind, "label"),
                                                   **({"line": lines[x.address]} if x.address in lines else {})} for x in hits], 40)}


def stack(s: Session, locals: bool = False, show: list | None = None, machine: str | None = None) -> dict:
    """The calls that led here, from the toolchain's gdb; without one, the return addresses found on the stack."""
    from .gdb_stub import backtrace
    m, cpu = s.machine(machine)
    regs = _registers(s, m, cpu)
    exe = m.elf.tool("gdb")
    if exe and m.elf.machine == ARM and "PC" in regs:
        return backtrace(exe, s, m, cpu, regs, locals, show)
    if show or locals or offers(how_to_get("gdb")):
        raise RenodeError(f"the calls with their values need a gdb for this chip. {how_to_get('gdb')}")
    frames = [{"at": _place(m, regs["PC"]), "pc": f"{regs['PC']:#010x}"}]
    found = [regs["LR"]] if "LR" in regs else []
    if "SP" in regs:
        try:
            found += struct.unpack("<64I", s.read(m.name, regs["SP"], 256))
        except RenodeError:
            pass
    for a in found:
        if a & 1 and (n := m.elf.near(a & ~1)) and n[0].kind == 2 and n[1]:
            frames.append({"at": _place(m, (a & ~1) - 1), "pc": f"{a & ~1:#010x}", "guess": True})
    return {"frames": first(frames, 12), "note": f"no gdb for this chip here: the frames marked guess are return addresses found on the stack. {how_to_get('gdb')}"}
