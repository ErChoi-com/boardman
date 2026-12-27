"""What the firmware did in a stretch of time: Renode writes it to a file, and the answer is a summary of that file.

record() switches a trace on, runs, and switches it off; the summarise_* functions only read text."""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from ..answer import first
from .backend_renode import RenodeError
from .elf_info import Elf
from .renode_debug import _code, _known, _stopped, stack
from .renode_session import Session

KINDS = ("profile", "calls", "instructions", "peripherals")
MOST_BYTES = 40_000_000         # of one trace file
LONGEST = {"profile": 10.0, "calls": 1.0, "instructions": 0.005, "peripherals": 1.0}    # virtual seconds
ROWS = 25
_ACCESS = re.compile(r"\[(?:NOISY|DEBUG|INFO|WARNING|ERROR)\] (?:\w+/)?(\w+): (?:\[cpu: (0x[0-9A-Fa-f]+)\] )?"
                     r"(Read|Write)(\w+) (?:from|to) (0x[0-9A-Fa-f]+)(?: \((\w+)\))?, (?:returned|value) (0x[0-9A-Fa-f]+)\.?(?: \((\d+)\))?")
_CODE = re.compile(r"^(?:\[?cpu\d*\]?:?\s*)?0x([0-9A-Fa-f]+)", re.M)


def _plain(name: str) -> str:
    return re.sub(r" \((?:entry|guessed)\)$", "", name)


def summarise_profile(text: str, before: int = 0, start: tuple = ("?",), ran: int | None = None, end: tuple = ()) -> dict:
    """Collapsed stacks ('main;usb_poll 18', instructions): each function's own share, and its share with what ran on top of
    it. Renode writes a line when the stack changes and knows only what was entered since the trace began, so:
    - the first line also counts the `before` instructions since the chip started;
    - a line without a name is a function that was running already: the innermost of `start` (names, innermost first), and after
      two such lines in a row, for that is a return, the one that had called it;
    - of the `ran` instructions, those after the last line belong to the stack at the `end`."""
    own, total = Counter(), Counter()

    def count(names: list, n: int):
        own[names[-1]] += n
        for f in set(names):
            total[f] += n
    under, unnamed = list(start), False
    for ln in text.splitlines():
        path, _, n = ln.rpartition(" ")
        if not n.isdigit():
            continue
        names = [_plain(p) for p in path.split(";") if p]
        if not names and unnamed and len(under) > 1:
            under.pop(0)
        unnamed = not names
        n, before = max(0, int(n) - before), 0
        count([*reversed(under), *names], n)
    if ran is not None and (rest := ran - sum(own.values())) > 0:
        count(list(reversed(end or under)), rest)
    whole = sum(own.values())
    return {"instructions": whole, "functions": first([
        {"function": f, "own_pct": round(100 * n / (whole or 1), 1), "with_calls_pct": round(100 * total[f] / (whole or 1), 1)} for f, n in own.most_common()], ROWS)}


def summarise_calls(text: str, start_us: float = 0.0) -> dict:
    """Trace events (JSON, B and E pairs, microseconds): how often each function was called and how long it took, from
    start_us on. ' (entry)' marks a call; a name without it is a function gone on with, after an interrupt or at the start."""
    try:
        events = json.loads(text)
    except ValueError:          # cut at the size limit: what is whole of it
        events = json.loads(text[:text.rfind("}") + 1].rstrip(", \n") + "]")
    events = events.get("traceEvents", []) if isinstance(events, dict) else events
    calls, open_calls, entered = defaultdict(list), defaultdict(list), Counter()
    total: Counter = Counter()
    for e in events:
        if e.get("ph") == "B":
            open_calls[e.get("tid")].append((e["name"], max(start_us, float(e["ts"]))))
        elif e.get("ph") == "E" and open_calls[e.get("tid")]:
            name, t = open_calls[e.get("tid")].pop()
            took = max(0.0, float(e["ts"]) - t)
            calls[_plain(name)].append(took)
            if all(_plain(n) != _plain(name) for n, _ in open_calls[e.get("tid")]):       # a call inside itself is in that one's time
                total[_plain(name)] += took
            entered[_plain(name)] += name.endswith("(entry)")
    rows = [{"function": f, "calls": entered[f], "total_us": round(total[f], 2), "longest_us": round(max(d), 2)}
            for f, d in sorted(calls.items(), key=lambda kv: -total[kv[0]])]
    still = [_plain(n) for stack in open_calls.values() for n, _ in stack]
    return {"calls": sum(r["calls"] for r in rows), "functions": first(rows, ROWS), **({"not_returned": first(still, 10)} if still else {})}


def summarise_instructions(text: str, elf: Elf) -> dict:
    at = Counter(int(a, 16) for a in _CODE.findall(text))
    per = Counter()
    for a, n in at.items():
        s = elf.near(a)
        per[s[0].name if s else f"{a:#010x}"] += n
    lines = elf.lines([a for a, _ in at.most_common(ROWS)])
    return {"instructions": sum(at.values()), "functions": first([{"function": f, "count": n} for f, n in per.most_common()], ROWS),
            "hottest": first([{"at": elf.name(a), "count": n, **({"line": lines[a]} if a in lines else {})} for a, n in at.most_common()], 10)}


def summarise_peripherals(text: str, elf: Elf) -> dict:
    """Renode's access log: reads and writes of each register, what was written last, and from where."""
    rows: dict = {}
    for part, pc, how, _width, offset, register, value, nth in _ACCESS.findall(text):
        r = rows.setdefault((part, register or offset), {"peripheral": part, "register": register or offset, "reads": 0, "writes": 0, "last": "", "from": Counter()})
        r["reads" if how == "Read" else "writes"] += int(nth or 2) - 1      # (n): the n-th of the same in a row
        r["last"] = f"{'read' if how == 'Read' else 'wrote'} {value}"
        if pc and (s := elf.near(int(pc, 16) & ~1)):
            r["from"][s[0].name] += 1
    out = [{**r, "from": [n for n, _ in r["from"].most_common()]} for r in rows.values()]
    out.sort(key=lambda r: -(r["reads"] + r["writes"]))
    return {"accesses": sum(r["reads"] + r["writes"] for r in out), "registers": first(out, 40)}


def _on_the_stack(s: Session, m, cpu: str) -> tuple:
    """The functions running now, innermost first; only the innermost where no gdb can say who called it."""
    here = m.elf.near(s.now["pc"][f"{m.name}.{cpu}"][0])
    names = [here[0].name if here else "?"]
    try:
        names = [f["call"].split(" (")[0] for f in stack(s, machine=f"{m.name}.{cpu}")["frames"] if "call" in f and not f["call"].startswith("<")] or names
    except RenodeError:
        if s.dead:
            raise
    return tuple(dict.fromkeys(n.split("@")[0] for n in names))         # Renode's file has no @file either


def _executed(s: Session, cpu: str) -> int:
    return int(s.cmd(f"{cpu} ExecutedInstructions").strip(), 0)


def record(s: Session, what: str, seconds: float = 0.005, only: list | None = None, machine: str | None = None) -> dict:
    if what not in KINDS:
        raise ValueError(f"what must be one of {', '.join(KINDS)}")
    if not 0 < seconds <= LONGEST[what]:
        raise ValueError(f"seconds of a {what} trace: above 0 and at most {LONGEST[what]:g} (its file grows fast)")
    if (what == "peripherals") != bool(only):
        raise ValueError("only names the peripherals to watch, like ['usart1', 'i2c1']" if what == "peripherals"
                         else "only is for a trace of peripherals")
    m, cpu = s.machine(machine)
    for name in only or []:
        _known(s, m, name)
    s.at(m.name)
    suffix = {"profile": ".txt", "calls": ".json", "instructions": ".txt", "peripherals": ".log"}[what]
    file = s.file(what, suffix)
    at = "@" + file.as_posix().replace(" ", "\\ ")
    if what == "profile":
        on = [f"{cpu} EnableProfilerCollapsedStack {at} true {MOST_BYTES}", f"{cpu} ClearTranslationCache"]
        off = [f"{cpu} DisableProfiler"]
    elif what == "calls":
        on, off = [f"{cpu} EnableProfilerTraceEvent {at} true true {MOST_BYTES}", f"{cpu} ClearTranslationCache"], [f"{cpu} DisableProfiler"]
    elif what == "instructions":
        on, off = [f'{cpu} CreateExecutionTracing "t{file.stem}" {at} PC'], [f"{cpu} DisableExecutionTracing"]
    else:
        s.detailed()            # what came before isn't this trace's
        on = [c for n in only for c in (f"logLevel -1 file sysbus.{n}", f"sysbus LogPeripheralAccess sysbus.{n} true")]
        off = [c for n in only for c in (f"sysbus LogPeripheralAccess sysbus.{n} false", f"logLevel {s.levels.get((m.name, n), 2)} file sysbus.{n}")]
    if what == "instructions":
        s.traced = True
        s.run(1e-6) if not s.now["pc"][f"{m.name}.{cpu}"][0] else None
        _code(s, m, cpu, s.now["pc"][f"{m.name}.{cpu}"][0], 4)      # makes Renode's disassembler now: the tracer's own thread
        # making one while where() makes another ends Renode
    s._to_run()
    begin, done, before, start, end, ran = s.now["t"], [], 0, (), (), 0
    try:
        if what == "profile":
            start, before = _on_the_stack(s, m, cpu), _executed(s, cpu)
        for c in on:
            s.cmd(c)
        done = _stopped(s, s.run(float(seconds)))
        if what == "profile":
            s.at(m.name)
            ran, end = _executed(s, cpu) - before, _on_the_stack(s, m, cpu)
    finally:
        for c in off:
            if not s.dead:
                try:
                    s.at(m.name)
                    s.cmd(c)
                except Exception:       # noqa: BLE001  (a profiler that met its size limit is off already)
                    if s.dead:
                        raise
    if what == "peripherals":
        shutil.copyfile(s.detailed()[1], file)
    found = next((p for p in (file, *sorted(file.parent.glob(file.name + "*"))) if p.is_file()), None)
    if found is None:
        raise RuntimeError(f"Renode wrote no {what} trace: the processor may not have run (see state)")
    text = Path(found).read_text(encoding="utf-8", errors="replace")
    summary = (summarise_calls(text, begin * 1e6) if what == "calls" else
               summarise_profile(text, before, start, ran, end) if what == "profile" else
               {"instructions": summarise_instructions, "peripherals": summarise_peripherals}[what](text, m.elf))
    return {"what": what, "ran_s": seconds, **summary, "stopped": done["stopped"], "t": done["t"], "file": str(found),
            "lines": text.count("\n"), "note": "the file goes when the simulation is closed"}
