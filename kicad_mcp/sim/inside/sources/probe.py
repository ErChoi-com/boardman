"""The chip and its firmware, told by a probe inside the simulator: base class of the source of each simulator.

A probe answers in numbers, the same in every simulator (data/inside/Probe.cs, probe.mjs):

    describe    {blocks: [{name, type, at, size (0: only its registers' addresses are its own), registers: {name: address},
                           port: the name the board's plan has for it, where that is another}],
                 irqs: {number: [the blocks whose line it is]}, names: {number: an interrupt's own name},
                 from: {block: [the blocks one of whose lines runs into it]}}
    open        {sp, fp, ra, frames, aside, most, window, lines}: see Probe.cs
    drain       {lost: how many events there was no room for, events: [[t, kind, instruction, address, width, value, value before or null, path, interrupt]],
                 used: [[instruction, address of a block, times]], irqs: {number: times},
                 paths: {number: [where each caller goes on; -1 and the instruction that was interrupted]}}

    kinds: 0 a register read that gave another value than before to this instruction, 1 one written so, 2 the first use of a
    value that 3 changed, 3 memory written with another value, 4 an interrupt taken, 5 a pin's level (address: the port's, width: its line)

A place that changes all the time (a counter, a pointer in a loop) is told of a few times, then only counted, and told of again when it gets a
value that it didn't have a moment before. Here the numbers become
events with the names of the firmware, the chip and the board.
"""
from __future__ import annotations

import abc
import re
from collections import Counter

from ..elf_code import ElfCode
from ..events import INTERRUPT, LEVEL, READ, STORE, USE, WRITE, Batch, Event, number
from ..source import Source

MOST, WINDOW_S = 24, 0.25       # changes a place may tell of in this time
CROWDED = f"What changes more than {MOST} times in {WINDOW_S:g} s is told of that often, then only counted."
LOST = "Too much happened at once for all of it to be told."
KINDS = (READ, WRITE, USE, STORE, INTERRUPT, LEVEL)
TICK_S = 2e-6                   # a level put on a pin is told up to so much early: the simulator's clock goes in steps
SOON_S = 5e-6                   # from a pin's level to the interrupt it makes
NEARLY = 0.7                    # of a port's pins
AT_ONCE_S = 2e-6                # a pin that moves within this of a write to its block was moved by it


class ProbeSource(Source):
    """A subclass says how to reach the probe of one simulator."""
    order = 30
    registers = (13, 7, 14)     # the numbers of the stack pointer, the frame pointer and the return address, as the ELF's debug data has them

    # -- one simulator's own
    @abc.abstractmethod
    def describe(self) -> dict: ...

    @abc.abstractmethod
    def start(self, how: dict) -> None: ...

    @abc.abstractmethod
    def drain(self) -> dict: ...

    @abc.abstractmethod
    def stop(self) -> None: ...

    # -- the same for all
    def open(self):
        b = self.run.bench
        self.plan, self.code = b.plan, ElfCode(b.elf)
        d = self.describe()
        self.blocks = sorted(d["blocks"], key=lambda x: x["at"])
        self.irqs = {int(k): v for k, v in d["irqs"].items()}
        self.irq_names = {int(k): v for k, v in d.get("names", {}).items()}
        self.feeds = d.get("from", {})
        self.registers_at = {at: (x, name) for x in self.blocks for name, at in sorted(x["registers"].items(), reverse=True)}
        ports = {x.get("port", x["name"]): x["name"] for x in self.blocks}
        self.lines = {(ports.get(q["port"], q["port"]), q["line"]): pin for pin, q in self.plan["pins"].items()}      # (block, line) -> pin
        self.levels = {pin: d["level"] for pin, d in b.last.get("pins", {}).items() if d.get("level") is not None}
        self.moves, self.moved_at = Counter(), {}       # how often and when last each pin's level changed, as far as told
        self.paths: dict[int, list] = {}
        self.about = {"code": self.code, "interrupts": {n: {"name": self._interrupt(n), "blocks": b} for n, b in self.irqs.items()},
                      "blocks": [{"name": b["name"], "type": b["type"], "at": b["at"], "pins": self.pins_of(b["name"])} for b in self.blocks]}
        sp, fp, ra = self.registers
        frames = self.code.frames(sp, fp)
        self.cannot = [CROWDED]
        if not self.code.elf.debug:
            self.cannot.append("The firmware has no debug information: functions show, their source lines and callers don't. Build it with -g.")
        elif not frames:
            self.cannot.append("The firmware's debug information has no call frames: what called a function isn't known.")
        if not any(b["registers"] for b in self.blocks):
            self.cannot.append("This simulator names no registers: they are told by their distance from the block's start.")
        self.start({"sp": sp, "fp": fp, "ra": ra, "frames": frames, "aside": sorted(self.code.aside), "most": MOST, "window": WINDOW_S, "lines": sorted({p for p, _ in self.lines} & set(ports.values()))})

    def close(self):
        self.stop()

    def block(self, address: int) -> dict | None:
        if own := self.registers_at.get(address):
            return own[0]
        return next((b for b in self.blocks if b["at"] <= address < b["at"] + b["size"]), None) or self.registers_at.get(address - 1, (None,))[0]

    def register(self, b: dict, address: int) -> str:
        for off in range(4):                    # a byte of a wider one
            if (own := self.registers_at.get(address - off)) and own[0] is b:
                return own[1] + (f"+{off}" if off else "")
        return f"+{address - b['at']:#x}"

    def pins_of(self, name: str) -> list[str]:
        """The board's pins that a block works on, as far as the board, its pin file and the pins' present functions say."""
        now, ports, out = self.run.bench.last.get("pins", {}), {x.get("port", x["name"]): x["name"] for x in self.blocks}, []
        for pin, q in self.plan["pins"].items():
            does = now.get(pin, {})
            uses = {q["port"], (q["timer"] or [""])[0], *(str(does.get(k) or "").split(" ")[0] for k in ("timer", "af"))}
            if q["adc_channel"] is not None and any(a["pin"] == pin for a in self.plan["analog"]):
                uses.add(self.plan["adc"])
            uses.add(re.split(r"[_ ]", str(q.get("function") or ""))[0].lower())
            uses = {ports.get(u, u if u in ports else u.rstrip("0123456789")) for u in uses}       # pwm3: one of the block pwm
            if name in uses:
                out.append(pin)
        return out

    def _sets_off(self, name: str, t: float) -> list[str]:
        """The pins that can have made a block interrupt: its own; or, of those whose levels run into it, as into an interrupt controller for
        pins, the ones that moved just now."""
        ports = {p for p, _ in self.lines if p in self.feeds.get(name, ())}
        return self.pins_of(name) or [pin for (p, _), pin in self.lines.items() if p in ports and t - self.moved_at.get(pin, -1.0) < SOON_S]

    def _net(self, pin: str) -> str:
        return self.plan["pins"][pin]["net"].lstrip("/")

    def _levels(self, name: str, value: int, was: int | None) -> list[str] | None:
        """The pins whose level a value read from a port shows to have changed. None where this isn't the register with the level of each line: that
        one agrees with the changed pins' and with nearly all of the others' (a simulator may give a pin that a serial port drives no level there)."""
        agree = {pin: (value >> line & 1) == self.levels[pin] for (b, line), pin in self.lines.items() if b == name and pin in self.levels and self.moves[pin] < MOST}
        moved = [pin for pin in agree if was is not None and (value ^ was) >> self.plan["pins"][pin]["line"] & 1]
        return moved if all(agree[p] for p in moved) and sum(agree.values()) >= NEARLY * len(agree) else None

    def _driven(self, pin: str) -> bool:
        q = self.run.bench.last.get("pins", {}).get(pin, {})
        return bool(q.get("oe", q.get("mode") == "out"))

    def take(self) -> Batch:
        d = self.drain()
        self.paths.update({int(k): v for k, v in d["paths"].items()})
        rows = self._in_order(d["events"])
        self.code.look_up({x for r in rows for x in (r[2], *self.paths.get(r[7], ())) if x > 0} | {u[0] for u in d["used"]})
        out = Batch([e for r in rows if (e := self._event(*r))])
        for pc, at, times in d["used"]:
            if b := self.block(at):
                for place in ("block:" + b["name"], "function:" + self.code.at(pc).function):
                    out.used[place] = out.used.get(place, 0) + times
        out.used.update({f"interrupt:{n}": times for n, times in d["irqs"].items()})
        if d["lost"] and LOST not in self.cannot:
            self.cannot.append(LOST)
        return out

    def _in_order(self, rows: list) -> list:
        """A pin's level is heard of before the write that set it is over: the write goes first."""
        out = list(rows)
        for i in range(len(out) - 1):
            a, b = out[i], out[i + 1]
            if a[1] == 5 and b[1] == 1 and b[0] - a[0] < AT_ONCE_S and (owner := self.block(b[3])) and owner["at"] == a[3]:
                out[i], out[i + 1] = [b[0], *b[1:]], [b[0], *a[1:]]
        return out

    def _interrupt(self, n: int) -> str:
        blocks = self.irqs.get(n, [])
        return self.irq_names.get(n) or ("SysTick" if n == 15 else blocks[0] if len(blocks) == 1 else f"interrupt {n}")

    def _event(self, t, kind, pc, at, width, value, was, path, interrupt) -> Event | None:
        kind, doer = KINDS[kind], f"cpu:{interrupt}"
        if kind == LEVEL:
            port = self.block(at)
            pin = port and self.lines.get((port["name"], width))
            if not pin:
                return None
            net, q = self._net(pin), self.plan["pins"][pin]
            level = "high" if value else "low"
            self.levels[pin] = value
            self.moves[pin] += 1
            self.moved_at[pin] = t
            parts = tuple(f"part:{r}" for r in {q["button"], *q["parts"]} - {None})
            return Event(LEVEL, f"pin:{pin}", t, f"{net} ({pin}) goes {level}", value=value, was=was, late=TICK_S,
                         needs=(f"out:{port['name']}", f"net:{net}", *parts), gives=(f"pin:{pin}", f"net:{net}"))
        if kind == INTERRUPT:
            name, blocks = self._interrupt(at), self.irqs.get(at, [])
            return Event(INTERRUPT, f"interrupt:{at}", t, f"The chip breaks off for {name}", value=at, flow=doer,
                         needs=tuple(f"line:{b}" for b in blocks) + tuple(f"pin:{p}" for b in blocks for p in self._sets_off(b, t)))
        code = self.code.at(pc, self._callers(path), interrupt)
        if kind in (USE, STORE):
            name, place = self.code.variable(at) or "", f"memory:{at:#x}"
            what = name or "a value"
            if kind == USE:
                return Event(USE, place, t, f"uses {what}: {number(value)}", name, value, was, code, needs=(place,), flow=doer)
            say = f"{what} = {number(value)}" if was is None else f"{what}: {number(was)} → {number(value)}"
            return Event(STORE, place, t, say, name, value, was, code, gives=(place,), flow=doer)
        b = self.block(at)
        if b is None:
            return None
        name, register = b["name"], self.register(b, at)
        port = any(p == name for p, _ in self.lines)
        levels = self._levels(name, value, was) if port else None
        pins = levels or []
        if kind == READ and pins and all(self._driven(p) for p in pins):
            return None                         # it only sees what it put out itself
        place, what = f"block:{name}", f"{'reads' if kind == READ else 'writes'} {name}.{register}"
        if kind == WRITE:
            return Event(WRITE, place, t, f"{what}: {number(value)}", what, value, was, code, gives=self._ways(b), flow=doer)
        seen = ", ".join(f"{self._net(p)} is {'high' if value >> self.plan['pins'][p]['line'] & 1 else 'low'}" for p in pins)
        if not pins and (not port or levels is not None and was is None):      # of a port's registers only the one with the levels looks at its pins
            pins = self.pins_of(name)
        return Event(READ, place, t, f"{what}: {seen or number(value)}", what, value, was, code, flow=doer,
                     needs=(*(f"pin:{p}" for p in pins), place, *self._ways(b, "in")))

    @staticmethod
    def _ways(b: dict, way: str = "out") -> tuple:
        """What a write to a block may bring about outside of it; way "in": what from outside a read of it may show."""
        return (f"{way}:{b['name']}", *((f"{way}:usb",) if "usb" in f"{b['name']} {b['type']}".lower() and b["name"] != "usb" else ()))

    def _callers(self, path: int) -> tuple:
        """The calls that led there, up to the interrupt it came through."""
        rows = self.paths.get(path, [])
        return tuple(rows[:rows.index(-1)] if -1 in rows else rows)
