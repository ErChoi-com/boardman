"""One simulation kept running between calls: a Renode with one or more machines, each an ELF on a chip, and what is known of
it on this side: its symbols, its breakpoints, the text its serial ports sent.

Session is the only owner of its process and its folder. The registry holds the open ones; whatever ends this server ends
them (atexit), and a Renode whose server was killed ends itself (data/renode/watch.py, started with every Renode).
Time stands still between calls: only run() and step() move it.
"""
from __future__ import annotations

import atexit
import itertools
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import chip_platforms, renode_chip
from .backend_renode import RENODE_START_S, Renode, RenodeError
from .cortex_fault import FAULT_REGISTERS, fault
from .elf_info import ARM, Elf, read_elf
from .firmware import LOADED, _mon_path, export_renode, renode_exe

HELPERS = Path(__file__).parents[1] / "data" / "renode" / "debug.py"
MOST_OPEN = 4                   # sessions at a time: each is a Renode of a few hundred MB
MAX_SECONDS = 60.0              # virtual seconds of one run
WALL_S = 45.0                   # wall seconds one run may take: the server answers nobody else meanwhile
STEP_WALL_S = 50.0
LOG_KEEP = 40_000_000           # bytes of one simulation's log file
UART_KEEP = 256 * 1024          # characters of each serial port kept for a later look
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,30}\Z")
LINKS = {"uart": "CreateUARTHub", "can": "CreateCANHub", "ethernet": "CreateSwitch", "ble": "CreateBLEMedium",
         "802154": "CreateIEEE802_15_4Medium"}

_SESSIONS: dict[str, "Session"] = {}
_IDS = itertools.count(1)


def _sweep():
    """Folders of servers that were killed: nothing else would ever delete them."""
    for d in (d for kind in ("session", "renode") for d in Path(tempfile.gettempdir()).glob(f"boardman-{kind}-*-*")):
        pid = d.name.split("-")[2]
        if pid.isdigit() and not _runs(int(pid)):
            shutil.rmtree(d, ignore_errors=True)


def _runs(pid: int) -> bool:
    if os.name == "nt":                 # os.kill would end it there
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        code = ctypes.c_ulong()
        up = bool(h) and bool(ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259    # STILL_ACTIVE
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
        return up
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


class Machine:
    """One chip of a session."""
    def __init__(self, name: str, elf: Elf, platform: str, cpus: list):
        self.name, self.elf, self.platform = name, elf, platform
        self.cpus = [c[0] for c in cpus]
        self.model = cpus[0][2] if cpus else ""
        self.board: dict | None = None          # export_renode's answer, when it was drawn from a schematic


def platforms_dir() -> Path:
    from .bench import renode_platform_dir
    return renode_platform_dir().parent


def platforms(match: str | None = None) -> dict[str, list[str]]:
    """Renode's own chip and board files by kind, those whose name holds every word of match; boardman: chips with models made here (chip_platforms)."""
    words = (match or "").lower().split()
    return {"boardman": [n for n in chip_platforms.shipped() if all(w in n for w in words)]} | {kind: sorted(p.stem for p in (platforms_dir() / kind).glob("*.repl") if all(w in p.stem.lower() for w in words))
            for kind in ("cpus", "boards")}


def platform_file(name: str) -> Path:
    """'stm32f072' or 'boards/stm32f4_discovery' -> Renode's file, and a chip of chip_platforms -> boardman's ('cpus/nrf52840': Renode's). No others: a .repl can hold code for this computer."""
    if own := chip_platforms.source(str(name).lower().removeprefix("boardman/")):
        return own
    m = re.fullmatch(r"(?:(cpus|boards)/)?([\w.\-]+?)(?:\.repl)?", str(name))
    if m:
        for kind in (m[1],) if m[1] else ("cpus", "boards"):
            p = platforms_dir() / kind / f"{m[2]}.repl"
            if p.is_file():
                return p
    word = re.sub(r"[^a-z0-9]", "", str(name).lower())[:7]
    near = [f"{k}/{n}" for k, ns in platforms().items() for n in ns if word and word in n.lower()][:12]
    raise FileNotFoundError(f"no Renode platform {name!r}: give a name from list(renode_platforms={{}}) or a .kicad_sch"
                            + (f"; near it: {', '.join(near)}" if near else ""))


class Session:
    def __init__(self, machines: dict[str, dict], links: list | None = None, mips: float | None = None):
        """machines: {name: {elf, platform, firmware?}}; links: [{type, ends: ['a.usart1', 'b.usart1']}]"""
        chips = {}
        for name, m in machines.items():
            if not NAME.match(name):
                raise ValueError(f"machine name {name!r}: letters, digits and _ only")
            extra = sorted(set(m) - {"elf", "platform", "firmware"})
            if extra or "elf" not in m or "platform" not in m:
                raise ValueError(f"machine {name!r}: give elf and platform (and firmware, a pin file, with a .kicad_sch)"
                                 + (f", not {', '.join(extra)}" if extra else ""))
            chips[name] = (read_elf(m["elf"]), m)
        if mips is not None and not 0 < mips <= 10000:
            raise ValueError("mips must be above 0 and at most 10000")
        _sweep()
        self.dir = Path(tempfile.mkdtemp(prefix=f"boardman-session-{os.getpid()}-"))
        self.machines: dict[str, Machine] = {}
        self._blank()
        try:
            self.renode = Renode(log=self.dir / "renode.log")
            self.renode.wall_s = STEP_WALL_S
            self._load(chips, links or [], mips)
        except BaseException:
            self.close()
            raise

    def _blank(self):
        self.links: dict[str, dict] = {}
        self.points: dict[int, dict] = {}
        self._point_ids = itertools.count(1)
        self.uart: dict[str, str] = {}
        self.now: dict = {"t": 0.0, "pc": {}, "stops": []}
        self.stepped = False
        self.files = itertools.count(1)
        self.saved: dict[str, dict] = {}
        self.traced = False             # an instruction trace has run in this emulation (see save)
        self.said: list = []            # what Renode logged since the last look: [level, text]
        self.told: set = set()          # the parts said to be missing already
        self.part: Path | None = None   # Renode's log file, for the levels it doesn't print; detailed() collects them
        self.levels: dict[tuple, int] = {(None, None): 2}       # (machine, peripheral) -> what goes into it
        self.owned = True               # False: another owner's Renode, only looked at (attach)
        self.dead: str | None = None
        self.renode: Renode | None = None

    @classmethod
    def attach(cls, renode: Renode, name: str, elf: str, platform: str) -> "Session":
        """A look into a Renode that something else owns and moves: everything but time."""
        s = getattr(renode, "looked_into", None)        # once for each Renode: every look would add another listener
        if s is None:
            s = cls.__new__(cls)
            s._blank()
            s.renode, s.owned, s.machines, s.dir = renode, False, {}, None
            s.execfile(HELPERS)
            s.machines[name] = Machine(name, read_elf(elf), platform, s.ask(f"_tw_add('{name}')"))
            renode.looked_into = s
        elif not s.ask(f"_tw_say(_tw_machines['{name}'] is monitor.Machine)"):         # the bench made a new machine
            s.machines[name] = Machine(name, read_elf(elf), platform, s.ask(f"_tw_add('{name}')"))
        s.now = s.ask("_tw_state()")
        return s

    def _load(self, chips: dict, links: list, mips: float | None):
        self.cmd("logLevel 3")                  # first: a longer message of a lower level can hide the prompt
        self.execfile(HELPERS)
        boards, files, models, self.own = {}, {}, {}, {}        # own: machine -> its chip in chip_platforms
        for name, (_, m) in chips.items():
            if str(m["platform"]).endswith(".kicad_sch"):
                boards[name] = board = export_renode(m["platform"], str(self.dir / name), m.get("firmware"))
                code, files[name], self.own[name] = board["includes"], Path(board["repl"]), board["cpu"]
            else:
                code, files[name], self.own[name] = [], platform_file(m["platform"]), ""
                if chip_platforms.source(files[name].stem) == files[name]:
                    self.own[name] = cpu = files[name].stem
                    (self.dir / name).mkdir()
                    code, files[name] = chip_platforms.code(cpu), chip_platforms.write(cpu, self.dir / name)
            models |= {Path(c).read_bytes(): c for c in code}           # one that two machines have, once
        for c in renode_chip.load_models([*models.values()], renode_exe()):
            self.cmd(c, RENODE_START_S)
        for name, (elf, m) in chips.items():
            self.cmd(f'mach create "{name}"')
            self.cmd(f"machine LoadPlatformDescription {_mon_path(files[name])}", RENODE_START_S)
            self.cmd(f"sysbus LoadELF {_mon_path(elf.path.resolve())}", RENODE_START_S)
            self.cmd("logLevel 2 sysbus")
            cpus = self.ask(f"_tw_add('{name}')")
            if not cpus:
                raise ValueError(f"{m['platform']} has no processor")
            if cpus[0][0] == "cpu":
                self.cmd(LOADED)
            if mips is not None:
                for c in cpus:
                    self.cmd(f"{c[0]} PerformanceInMips {int(mips) or 1}")
            self.machines[name] = Machine(name, elf, str(m["platform"]), cpus)
            self.machines[name].board = boards.get(name)
            for line in chip_platforms.ready(self.own[name]):
                self.cmd(line)
        for line in chip_platforms.together(self.own.values()):
            self.cmd(line)
        self.cmd("emulation SetGlobalAdvanceImmediately true")
        for link in links:
            self._link(link)
        self.detailed()                         # from the start: what went wrong is asked for afterwards
        self.now = self.ask("_tw_state()")

    def _link(self, link: dict):
        kind, ends = str(link.get("type")), link.get("ends")
        if kind not in LINKS or not isinstance(ends, list) or len(ends) < 2 or set(link) - {"type", "ends", "name"}:
            raise ValueError(f"a link is {{'type': one of {', '.join(LINKS)}, 'ends': ['a.usart1', 'b.usart1']}}, not {link!r}")
        name = str(link.get("name") or f"{kind}{len(self.links) + 1}")
        if not NAME.match(name) or name in self.links:
            raise ValueError(f"link name {name!r}: letters, digits and _ only, each once")
        points = []
        for e in ends:
            m, _, part = str(e).partition(".")
            if m not in self.machines or not re.fullmatch(r"\w+", part):
                raise ValueError(f"link end {e!r}: give 'machine.peripheral' with a machine of {', '.join(self.machines)}")
            points.append((m, part))
        own = [bool(chip_platforms.index().get(self.own[m], {}).get("radio")) for m, _ in points]
        if kind == "ble" and any(own) and not all(own):
            raise ValueError("a ble link joins chips that are all boardman's own (list(renode_platforms={}) names them) or all Renode's: the two kinds of radio don't hear each other")
        self.cmd(f'emulation {chip_platforms.AIR if kind == "ble" and any(own) else LINKS[kind]} "{name}"')
        self.links[name] = {"type": kind, "ends": [f"{m}.{p}" for m, p in points], "on": True}
        for m, part in points:
            self._join(m, part, name, True)

    def _join(self, machine: str, part: str, link: str, on: bool):
        self.at(machine)
        self.cmd(f"connector {'Connect' if on else 'Disconnect'} sysbus.{part} {link}")

    def set_link(self, name: str, on: bool):
        if name not in self.links:
            raise KeyError(f"no link {name!r}; links: {', '.join(self.links) or 'none'}")
        if self.links[name]["on"] != on:
            for e in self.links[name]["ends"]:
                self._join(*e.split(".", 1), name, on)
            self.links[name]["on"] = on

    # -- talking to Renode
    def cmd(self, line: str, limit: float | None = None) -> str:
        if self.renode is None or self.dead:
            raise RenodeError(self.dead or "this session is closed")
        try:
            return self.renode.cmd(line, limit)
        except RenodeError:
            if self.renode.p.poll() is not None:
                self.dead = f"Renode stopped, and this session with it: close it and open another ({line.split(' ')[0]})"
            raise
        finally:
            for level, lines in (("error", self.renode.logged), ("warning", self.renode.warned)):
                self.said += [[level, ln] for ln in lines]
                lines.clear()
            del self.said[:-2000]

    def py(self, code: str, limit: float | None = None) -> str:
        if '"' in code or "\n" in code:
            raise ValueError("no double quotes or line breaks in monitor Python")
        return self.cmd(f'python "{code}"', limit)

    def ask(self, code: str, limit: float | None = None):
        """A call of debug.py's: its answer."""
        out = self.py(code, limit)
        line = next((ln for ln in out.splitlines() if ln.startswith("TW")), None)
        if line is None:
            raise RenodeError(f"Renode's helper gave no answer to {code[:60]}: {out.strip()[-600:]}")
        return json.loads(line[2:])

    def execfile(self, path: Path):
        self.py(f"execfile(''.join(map(unichr, {[ord(c) for c in str(path.resolve())]})))")

    def machine(self, name: str | None = None) -> tuple[Machine, str]:
        """(machine, its processor) for 'a', 'a.cpu1' or, with one machine, nothing or 'cpu1'."""
        only = next(iter(self.machines.values())) if len(self.machines) == 1 else None
        m, _, cpu = str(name or "").partition(".")
        if m in self.machines:
            mach = self.machines[m]
        elif only and not cpu and (not m or m in only.cpus):
            mach, cpu = only, m
        else:
            raise ValueError(f"machine {name!r}: this session has {', '.join(self.machines)}; say which")
        cpu = cpu or mach.cpus[0]
        if cpu not in mach.cpus:
            raise ValueError(f"no processor {cpu!r} in {mach.name}; it has {', '.join(mach.cpus)}")
        return mach, cpu

    def at(self, machine: str):
        """Make a machine the one that the monitor's commands go to."""
        if len(self.machines) > 1:
            self.cmd(f'mach set "{machine}"')

    # -- time
    def _to_run(self):
        if self.stepped:                # a step leaves the processors in single-step mode, in which nothing else runs
            self.cmd("emulation PauseAll")
            for m in self.machines.values():
                self.at(m.name)
                for c in m.cpus:
                    self.cmd(f"{c} ExecutionMode Continuous")
            self.stepped = False

    def run(self, seconds: float, waits: list | None = None, wall: float | None = None) -> dict:
        self._to_run()
        wall = WALL_S if wall is None else wall
        coded = "[" + ", ".join(f"['{u}', {list(t.encode('utf-8'))}]" for u, t in waits or []) + "]"
        state = self.ask(f"_tw_run({seconds!r}, {wall!r}, {coded})", wall + 10)
        for stop in state["stops"]:
            if stop[0] == "uart":           # which of the waits: its text
                stop[3] = waits[stop[3]][1]
        return self._moved(state)

    def step(self, machine: str, cpu: str, count: int) -> dict:
        self.at(machine)
        self.cmd(f"{cpu} Step {count}")
        self.stepped = True
        self.py("del _tw_stops[:]")
        return self._moved(self.ask("_tw_state()"))

    def _moved(self, state: dict) -> dict:
        new = {}
        for key, codes in state.pop("uart").items():
            new[key] = bytes.fromhex(codes).decode("utf-8", "replace").replace("\r\n", "\n")
            self.uart[key] = (self.uart.get(key, "") + new[key])[-UART_KEEP:]
        self.now = state
        return {**state, "uart": new}

    # -- memory: plain, without a peripheral's side effects
    def read(self, machine: str, address: int, size: int) -> bytes:
        self.at(machine)
        said = len(self.said)
        try:
            out = self.cmd(f"sysbus ReadBytes {address:#x} {size} true")
        except RenodeError:
            if self.dead:
                raise
            out = ""
        got = bytes(int(b, 16) for b in re.findall(r"0x([0-9A-Fa-f]{2})\b", out))
        missed = any("non-existing" in t for _, t in self.said[said:])
        del self.said[said:]            # this look's, not the firmware's
        if len(got) != size or missed:
            raise RenodeError(f"no memory at {address:#010x} to {address + size - 1:#010x} (a peripheral's registers: renode(peripheral=...))")
        return got

    def read_register(self, machine: str, address: int) -> int:
        """A 32-bit word of the bus, a peripheral's register included, with whatever reading it does."""
        self.at(machine)
        return int(re.findall(r"0x[0-9A-Fa-f]+", self.cmd(f"sysbus ReadDoubleWord {address:#x}"))[-1], 16)

    def fault(self, m: Machine) -> dict | None:
        """What a Cortex-M's fault registers say, when they say anything."""
        if m.elf.machine != ARM or not m.model.startswith("cortex-m") or m.model in ("cortex-m0", "cortex-m0+"):
            return None
        return fault(*(self.read_register(m.name, a) for a in FAULT_REGISTERS))

    # -- the log in detail: into a file, for what Renode prints has to stay readable to backend_renode
    def detailed(self) -> tuple[Path, Path]:
        """(the whole log up to now, what of it is new). Renode writes its log file late, and Logger.Flush() leaves it unable
        to run on (1.17.1), so each look ends the file it writes and starts the next."""
        whole, new = self.dir / "detail.log", self.part
        self.part = self.file("part", ".log")
        self.cmd(f"logFile {_mon_path(self.part)}")
        for (machine, element), level in self.levels.items():
            self._level(machine, element, level)
        if new is None:
            new = whole
            whole.touch()
        else:
            if whole.stat().st_size > LOG_KEEP:
                whole.write_bytes(b"")
            with open(whole, "ab") as f, open(new, "rb") as g:
                shutil.copyfileobj(g, f)
        return whole, new

    def _level(self, machine: str | None, element: str | None, level: int):
        if machine:
            self.at(machine)
        self.cmd(f"logLevel {level} file" + (f" sysbus.{element}" if element else ""))

    def log_level(self, machine: str | None, element: str | None, level: int):
        """How much of a peripheral's (or of everybody's) messages goes to the log file from now on."""
        self.levels[machine, element] = level
        self._level(machine, element, level)

    def save(self, name: str) -> Path:
        if self.traced:
            raise RuntimeError("after a trace of instructions, Renode writes snapshots that it can't load: save before such a trace, "
                               "or load an earlier snapshot first")
        path = self.dir / f"{name}.save"
        points, self.points = self.points, {}
        for i in points:
            if "access" in points[i]:
                self.at(points[i]["machine"])
                self.cmd(f"sysbus RemoveAllWatchpointHooks {points[i]['address']:#x}")
            else:
                self.py(f"_tw_unbreak({i})")
        self.points = points
        self.py("_tw_deaf()")
        self._to_run()
        self.cmd(f"Save {_mon_path(path)}", RENODE_START_S)
        self.py("[_tw_listen(n) for n in _tw_machines]")
        self.saved[name] = {"path": path, "links": json.loads(json.dumps(self.links))}
        return path

    def load(self, name: str) -> dict:
        if name not in self.saved:
            raise KeyError(f"no snapshot {name!r} in this simulation; there are {', '.join(self.saved) or 'none'}")
        self._to_run()
        self.cmd(f"Load {_mon_path(self.saved[name]['path'])}", RENODE_START_S)
        self.links, self.traced = json.loads(json.dumps(self.saved[name]["links"])), False
        self.cmd(f'mach set "{next(iter(self.machines))}"')
        return self._moved(self.ask("_tw_loaded()"))

    def file(self, stem: str, suffix: str) -> Path:
        return self.dir / f"{stem}{next(self.files)}{suffix}"

    def close(self):
        if self.renode is not None:
            self.renode.close() if not self.dead else self.renode.kill()
            self.renode = None
        shutil.rmtree(self.dir, ignore_errors=True)


# ----------------------------------------------------------------------------- the open ones
def open_session(machines: dict[str, dict], links: list | None = None, mips: float | None = None) -> tuple[str, Session]:
    if len(_SESSIONS) >= MOST_OPEN:
        raise RuntimeError(f"{MOST_OPEN} simulations are open already ({', '.join(_SESSIONS)}): close one with renode(close={{'id': ...}})")
    s = Session(machines, links, mips)
    key = f"r{next(_IDS)}"
    _SESSIONS[key] = s
    return key, s


def session(key: str) -> Session:
    if key not in _SESSIONS:
        raise KeyError(f"no open simulation {key!r}; open: {', '.join(_SESSIONS) or 'none'} (renode(open=...) starts one)")
    return _SESSIONS[key]


def sessions() -> dict[str, Session]:
    return dict(_SESSIONS)


def close_session(key: str):
    session(key)
    _SESSIONS.pop(key).close()


@atexit.register
def _close_all():
    for key in list(_SESSIONS):
        try:
            _SESSIONS.pop(key).close()
        except Exception:       # noqa: BLE001  (the next one has to be closed all the same)
            pass
