"""Renode as the bench's firmware simulator: its process, driven through the monitor, and the chip read back from
its GPIO and timer registers."""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

from .backend import Backend, BackendError, Snapshot
from .firmware import RENODE_ARGS, _mon_path, renode_exe
from .usb_overlay import USBIP

# the monitor's prompt at the start of a line; log lines Renode prints after it may follow, so not anchored at the end
PROMPT = re.compile(rb"(?:^|\n)\r?\([\w.\-]+\) (?=[^\n]*$)")
# Renode logs from another thread: a line can land after the prompt, or in the middle of it
LOG_LINE = re.compile(rb"\[\d\d:\d\d:\d\d\.\d+\] \[([A-Z]+)\] ([^\n]*?)\r?\n")
MONITOR_ERROR = re.compile(r"There was an error executing command|Could not find|not provide a field|Error:|"
                           r"Could not tokenize")
# GPIO register offsets: STM32 (F0/F4/F7/L0/H7 style) and STM32F1
GPIO_V2 = ("MODER", 0x00), ("PUPDR", 0x0C), ("IDR", 0x10), ("ODR", 0x14), ("AFRL", 0x20), ("AFRH", 0x24)
GPIO_F1 = ("CRL", 0x00), ("CRH", 0x04), ("IDR", 0x08), ("ODR", 0x0C)
TIMER_REGS = (("CR1", 0x00), ("CCMR1", 0x18), ("CCMR2", 0x1C), ("CCER", 0x20), ("PSC", 0x28), ("ARR", 0x2C),
              ("CCR1", 0x34), ("CCR2", 0x38), ("CCR3", 0x3C), ("CCR4", 0x40))
MODES = {0: "in", 1: "out", 2: "af", 3: "analog"}
RENODE_START_S = 90.0           # wall-clock allowance for Renode to start and load the machine
COMMAND_S = 60.0                # wall-clock allowance for one monitor command (a long step is split)


EM_ARM = 40
UNKNOWN_LINES = 2000            # warnings in one step after which Renode is told to stop giving them
NO_PERIPHERAL = re.compile(r"non existing peripheral at (0x[0-9A-Fa-f]+)(?:.*\(tag: '([^']+)'\))?")


class RenodeError(BackendError):
    pass


class Renode:
    """A Renode process driven through its monitor on stdin / stdout, one command at a time."""

    # Renode keeps its files in <temp folder>/renode-<its process id>, and on starting clears those whose process is gone
    # (TemporaryFilesManager.cs in 1.17.1). Any number of them can run on one machine; two containers that share a
    # temp folder can't see each other's processes, and there each needs a TMPDIR of its own.
    def __init__(self, exe: Path | None = None, log: Path | None = None):
        exe = Path(exe or renode_exe())
        self._log = open(log, "ab") if log else None
        # its own hidden console on Windows, as app.cli: no window for the session, no shared Ctrl+C
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.p = subprocess.Popen([str(exe), *RENODE_ARGS], cwd=exe.parent, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0, creationflags=flags)
        self._buf = b""
        self.wall_s = COMMAND_S
        self.logged: list = []          # the errors Renode logged
        self.warned: list = []          # and its warnings, of the parts that were asked for them
        self._eof = False
        self._got = threading.Condition()
        self._lock = threading.RLock()
        # a reader thread, since a pipe can't be polled with a timeout on Windows
        self._rthread = threading.Thread(target=self._reader, name="renode-out", daemon=True)
        self._rthread.start()
        try:
            self._read_prompt(RENODE_START_S)
        except Exception:
            self.close()
            raise

    def _reader(self):
        while True:
            try:
                data = self.p.stdout.read(65536)
            except (OSError, ValueError):
                data = b""
            with self._got:
                if not data:
                    self._eof = True
                    self._got.notify_all()
                    return
                if self._log:
                    try:
                        self._log.write(data)
                        self._log.flush()
                    except (OSError, ValueError):
                        pass
                self._buf += data
                self._got.notify_all()

    def _read_prompt(self, limit: float) -> str:
        end = time.monotonic() + limit
        with self._got:
            while True:
                for m in LOG_LINE.finditer(self._buf):
                    if m[1] in (b"ERROR", b"WARNING"):
                        (self.logged if m[1] == b"ERROR" else self.warned).append(m[2].decode("utf-8", errors="replace"))
                self._buf = LOG_LINE.sub(b"", self._buf)
                m = PROMPT.search(self._buf)
                if m:
                    out, self._buf = self._buf[:m.start()], self._buf[m.end():]
                    return out.decode("utf-8", errors="replace")
                if self._eof:
                    raise RenodeError("Renode stopped: " + self._buf.decode("utf-8", errors="replace")[-2000:])
                left = end - time.monotonic()
                if left <= 0:
                    raise RenodeError(f"Renode did not answer within {limit:g} s")
                self._got.wait(min(left, 0.5))

    def cmd(self, line: str, limit: float | None = None, check: bool = True) -> str:
        """Run one monitor command; returns its output (the echoed command removed)."""
        if "\n" in line:
            raise ValueError("one line per monitor command")
        with self._lock:
            if self.p.poll() is not None:
                raise RenodeError("Renode is not running")
            try:
                self.p.stdin.write((line + "\n").encode("utf-8"))
                self.p.stdin.flush()
                out = self._read_prompt(self.wall_s if limit is None else limit)
            except (RenodeError, OSError) as e:
                # a command still in flight would answer the next one: this Renode can't be trusted again
                self.kill()
                raise RenodeError(f"Renode stopped answering ({line[:60]}): {e}; restart the board") from None
        out = out.replace("\r", "")
        i = out.find(line)              # the echoed command (log lines may come before it)
        if i >= 0:
            out = out[:i] + out[i + len(line):]
        out = out.strip("\n")
        if check and MONITOR_ERROR.search(out):
            raise RenodeError(f"{line!r}: {out.strip()}")
        return out

    def py(self, code: str, limit: float | None = None) -> str:
        """Run one line of IronPython in the monitor's Python scope; returns what it printed."""
        if '"' in code:
            raise ValueError("no double quotes in monitor Python")
        return self.cmd(f'python "{code}"', limit)

    def kill(self):
        if self.p.poll() is None:
            self.p.kill()
            try:
                self.p.wait(10)
            except subprocess.TimeoutExpired:
                pass

    def close(self):
        with self._lock:
            if self.p.poll() is None:
                try:
                    self.p.stdin.write(b"quit\n")
                    self.p.stdin.flush()
                    self.p.wait(10)
                except (OSError, subprocess.TimeoutExpired):
                    self.kill()
            self._rthread.join(5)       # it reads to the end of Renode's output first
            for f in (self.p.stdin, self.p.stdout):
                try:
                    f.close()
                except OSError:
                    pass
            if self._log:
                with self._got:
                    self._log.close()
                    self._log = None


# IronPython defined once in Renode: taps on every UART and LED, input helpers, one-call snapshot.
_SETUP_PY = r'''
from Antmicro.Renode.Peripherals.UART import IUART
_m = monitor.Machine
_bus = _m.SystemBus
_uart_out = {}
_led_ev = []
def _uart_tap(name):
    def h(c):
        _uart_out[name].append(int(c))
    return h
for _u in _m.GetPeripheralsOfType[IUART]():
    _n = _m.GetLocalName(_u)
    _uart_out[_n] = []
    _u.CharReceived += _uart_tap(_n)
def _led_tap(name):
    def h(led, on):
        _led_ev.append('%r %s %d' % (_m.ElapsedVirtualTime.TimeElapsed.TotalSeconds, name, 1 if on else 0))
    return h
for _name, _path in LEDS:
    _m[_path].StateChanged += _led_tap(_name)
def _btn(path, pressed):
    if pressed:
        _m[path].Press()
    else:
        _m[path].Release()
def _pin(port, n, level):
    _m['sysbus.' + port].OnGPIO(n, level)
def _uin(name, codes):
    u = _m['sysbus.' + name]
    for c in codes:
        u.WriteChar(c)
def _snap():
    t = _m.ElapsedVirtualTime.TimeElapsed.TotalSeconds
    regs = ','.join(['%d' % int(_bus.ReadDoubleWord(a)) for a in ADDRS])
    leds = ','.join(['%d' % (1 if _m[p].State else 0) for _n, p in LEDS])
    uarts = []
    for k in _uart_out.keys():
        v = _uart_out[k]
        if v:
            uarts.append('"%s":[%s]' % (k, ','.join(['%d' % c for c in v])))
            del v[:]
    ev = ','.join(['"%s"' % e for e in _led_ev])
    del _led_ev[:]
    usb = _m['sysbus.' + USB].Drain() if USB else '[]'
    print('SNAP{"t":%r,"regs":[%s],"leds":[%s],"uart":{%s},"ev":[%s],"usb":%s}' % (t, regs, leds, ','.join(uarts), ev, usb))
'''


def _bits(v: int, shift: int, width: int) -> int:
    return (v >> shift) & ((1 << width) - 1)


def decode_pin(layout: str, regs: dict, line: int) -> dict:
    """Mode ('in', 'out', 'af', 'analog'), pull and level of one pin from its port's registers."""
    if layout == "f1":
        cfg = _bits(regs["CRL"] if line < 8 else regs["CRH"], 4 * (line % 8), 4)
        mode, cnf = cfg & 3, cfg >> 2
        odr = _bits(regs["ODR"], line, 1)
        if mode == 0:
            kind = {0: "analog", 1: "in", 2: "in"}.get(cnf, "in")
            pull = ("up" if odr else "down") if cnf == 2 else None
            return {"mode": kind, "pull": pull, "level": _bits(regs["IDR"], line, 1), "af": None}
        return {"mode": "af" if cnf & 2 else "out", "pull": None,
                "level": odr if not cnf & 2 else _bits(regs["IDR"], line, 1), "af": None}
    mode = MODES[_bits(regs["MODER"], 2 * line, 2)]
    pull = {1: "up", 2: "down"}.get(_bits(regs["PUPDR"], 2 * line, 2))
    af = _bits(regs["AFRL"] if line < 8 else regs["AFRH"], 4 * (line % 8), 4)
    level = _bits(regs["ODR"] if mode == "out" else regs["IDR"], line, 1)
    return {"mode": mode, "pull": pull, "level": level, "af": af if mode == "af" else None}


def timer_duty(regs: dict, ch: int):
    """A timer channel's output duty 0..1 from its registers, or None while the channel is not driving."""
    if not regs["CR1"] & 1 or not _bits(regs["CCER"], 4 * ch, 1):
        return None
    ccmr = regs["CCMR1"] if ch < 2 else regs["CCMR2"]
    ocm = _bits(ccmr, 4 if ch % 2 == 0 else 12, 3)
    arr = regs["ARR"]
    ccr = regs[f"CCR{ch + 1}"]
    if ocm == 4:
        duty = 0.0
    elif ocm == 5:
        duty = 1.0
    elif ocm in (6, 7):
        duty = min(1.0, ccr / (arr + 1)) if arr else 0.0
        if ocm == 7:
            duty = 1.0 - duty
    else:
        return None                     # frozen / toggle / match modes: no steady duty
    if _bits(regs["CCER"], 4 * ch + 1, 1):
        duty = 1.0 - duty               # active low output
    return round(duty, 4)


def elf_machine(path) -> int | None:
    """e_machine of an ELF file, None for another file."""
    with open(path, "rb") as f:
        head = f.read(20)
    return int.from_bytes(head[18:20], "little") if head[:4] == b"\x7fELF" else None


class RenodeBackend(Backend):
    """An STM32 (or what else has its GPIO registers) in a Renode process of its own.

    plan: bench.plan_bench's. folder: where the log and the start-up script go. mips: instructions per virtual microsecond."""
    cannot = {
        "open_drain": "An open-drain output reads as the level the firmware gave it, also while something else pulls the line low.",
        "adc_time": "An ADC conversion takes no time: the firmware sees its result at once.",
        "analog_levels": "An analog input read as a digital one sees its pull-up or pull-down, not the volts on it.",
    }

    def __init__(self, plan: dict, elf: str, folder: Path, mips: float):
        used = {q["port"] for q in plan["pins"].values()}
        if not plan["gpio_layout"] or not used or not used <= set(plan["ports"]):
            raise ValueError(f"the bench reads STM32 GPIO registers, and {plan['cpu']} "
                             f"({plan['mcu_part']}) isn't one it can read yet; run_firmware still runs it")
        self.plan, self.elf, self.dir, self.mips = plan, str(elf), Path(folder), mips
        self.renode: Renode | None = None
        self._addr_list()

    def _addr_list(self):
        p = self.plan
        layout = GPIO_F1 if p["gpio_layout"] == "f1" else GPIO_V2
        used_ports = sorted({q["port"] for q in p["pins"].values()})
        self._addrs, self._reg_index = [], []
        for port in used_ports:
            for name, off in layout:
                self._reg_index.append((port, name))
                self._addrs.append(p["ports"][port] + off)
        timers = {q["timer"][0] for q in p["pins"].values() if q["timer"]}
        for key, (timer, _) in p["timer_af"].items():
            port, rest = key.split("#")
            line = int(rest.split("@")[0])
            if any(q["port"] == port and q["line"] == line for q in p["pins"].values()):
                timers.add(timer)
        for timer in sorted(t for t in timers if t in p["timers"]):
            for name, off in TIMER_REGS:
                self._reg_index.append((timer, name))
                self._addrs.append(p["timers"][timer] + off)

    def start(self):
        self.stop()
        self._buttons: dict = {}        # what Renode was last told
        self._levels: dict = {}
        self._volts: dict = {}
        self._hooks: dict = {}
        machine = elf_machine(self.elf)
        if machine != EM_ARM:
            raise ValueError(f"{self.elf} is not ARM firmware (ELF machine {machine}), and the board's chip is {self.plan['mcu_part']}")
        self._unknown: set | None = set()       # accesses to nothing, told already; None: too many, no longer asked for
        self.renode = Renode(log=self.dir / "renode.log")
        self.renode.wall_s = self.wall_s
        try:
            self._load()
        except BaseException:
            self.stop()
            raise

    @property
    def process(self):
        return self.renode and self.renode.p

    def stop(self):
        if self.renode:
            self.renode.close()
            self.renode = None

    def _load(self):
        r = self.renode
        r.cmd("logLevel 3")             # errors, and once the machine is there, accesses to what it hasn't got
        name = re.sub(r"\W", "_", Path(self.plan["schematic"]).stem) or "board"
        for c in self.plan["includes"]:
            r.cmd(f"include {_mon_path(c)}", RENODE_START_S)
        r.cmd(f'mach create "{name}"', RENODE_START_S)
        r.cmd(f"machine LoadPlatformDescription {_mon_path(self.plan['repl'])}", RENODE_START_S)
        r.cmd("logLevel 2 sysbus")
        r.cmd(f"sysbus LoadELF {_mon_path(self.elf)}", RENODE_START_S)
        r.cmd(f"cpu PerformanceInMips {int(self.mips)}")
        r.cmd("emulation SetGlobalAdvanceImmediately true")
        setup = self.dir / "bench_setup.py"
        leds = [(d["id"], d["path"]) for d in self.plan["leds"]]
        setup.write_text(f"LEDS = {leds!r}\nADDRS = {self._addrs!r}\nUSB = {self.plan['usb']!r}\n" + _SETUP_PY, encoding="utf-8")
        codes = [ord(c) for c in str(setup.resolve())]     # any path: quotes, spaces, non-ASCII
        r.py(f"execfile(''.join(map(unichr, {codes})))")

    # -- the board's side
    def set_inputs(self, pins, volts, driven=frozenset()):
        """A digital read of an analog pin sees its pulls here, whatever `driven` says."""
        p, py, hooks, refused = self.plan, [], [], []
        for b in p["buttons"]:
            want = pins.get(b["pin"]) is not None
            if self._buttons.get(b["id"]) != want:
                py.append(f"_btn('{b['path']}', {want})")
                self._buttons[b["id"]] = want
        for d in p["digital"]:
            pin = p["pins"][d["pin"]]
            level = bool(pins.get(d["pin"]))        # let go: low under the pull, which the hook applies
            if self._levels.get(d["pin"]) != level:
                py.append(f"_pin('{pin['port']}', {pin['line']}, {level})")
                self._levels[d["pin"]] = level
        for port, script in self._pull_hooks({pin for pin, v in pins.items() if v is not None}).items():
            if self._hooks.get(port) != script:
                hooks.append(f"sysbus SetHookAfterPeripheralRead sysbus.{port} \"{script}\"")
                self._hooks[port] = script
        if p["adc"]:
            for a in p["analog"]:
                v = volts[a["pin"]]
                if self._volts.get(a["pin"]) != v:
                    hooks.append(f"sysbus.{p['adc']} SetVoltage {int(round(v * 1e6))} {a['channel']}")
                    self._volts[a["pin"]] = v
        for do, lines in ((self.renode.py, py), (self.renode.cmd, hooks)):
            for c in lines:
                try:
                    do(c)
                except RenodeError as e:
                    refused.append(str(e))
        return refused

    def _pull_hooks(self, held: set) -> dict:
        """Renode applies no pull-ups or pull-downs: a read hook on each port's input register puts the
        pulls in, for the pins nothing else drives (not a button, not held by the user): the firmware's
        own pull as it is set in the registers, else a pull resistor on the board."""
        p = self.plan
        if p["gpio_layout"] not in ("v2", "f1"):
            return {}
        by_port: dict = {}
        for d in p["digital"] + p["analog"]:    # an analog input the firmware reads as a plain input gets them too
            q = p["pins"][d["pin"]]
            lines = by_port.setdefault(q["port"], [])   # a port whose pins are all held keeps a hook that pulls none
            if d["pin"] not in held:
                lines.append((q["line"], q["pull_external"]))
        out = {}
        for port, lines in sorted(by_port.items()):
            auto = sorted(n for n, _ in lines)
            ext_up = sorted(n for n, e in lines if e == "up")
            ext_dn = sorted(n for n, e in lines if e == "down")
            if p["gpio_layout"] == "f1":    # CNF/MODE 0b1000 = pulled input (ODR picks up / down), 0b0100 floating
                out[port] = (f"if offset == 8: c = self.ReadDoubleWord(0) | (self.ReadDoubleWord(4) << 32); "
                             f"o = self.ReadDoubleWord(12); "
                             f"up = sum([1 << n for n in {auto} if ((c >> 4*n) & 15 == 8 and (o >> n) & 1) or "
                             f"((c >> 4*n) & 15 == 4 and n in {ext_up})]); "
                             f"dn = sum([1 << n for n in {auto} if ((c >> 4*n) & 15 == 8 and not (o >> n) & 1) or "
                             f"((c >> 4*n) & 15 == 4 and n in {ext_dn})]); value = (value | up) & ~dn")
            else:                           # MODER 00 = input; PUPDR 01 up, 10 down, 00 none
                out[port] = (f"if offset == 16: m = self.ReadDoubleWord(0); q = self.ReadDoubleWord(12); "
                             f"up = sum([1 << n for n in {auto} if (m >> 2*n) & 3 == 0 and ((q >> 2*n) & 3 == 1 or "
                             f"((q >> 2*n) & 3 == 0 and n in {ext_up}))]); "
                             f"dn = sum([1 << n for n in {auto} if (m >> 2*n) & 3 == 0 and ((q >> 2*n) & 3 == 2 or "
                             f"((q >> 2*n) & 3 == 0 and n in {ext_dn}))]); value = (value | up) & ~dn")
        return out

    # -- time
    def advance(self, seconds):
        if self.renode is None:
            raise RenodeError("the board isn't running (its last start failed); restart it")
        self.renode.wall_s = self.wall_s
        self.renode.cmd(f'emulation RunFor "{seconds:.6f}"', self.wall_s + 30 * seconds)
        return self.snapshot()

    def snapshot(self):
        out = self.renode.py("_snap()")
        line = next((ln for ln in out.splitlines() if ln.startswith("SNAP")), None)
        if line is None:
            raise RenodeError(f"no snapshot from Renode: {out[-500:]}")
        s = json.loads(line[4:])
        errors = [f"Renode: {msg}" for msg in self.renode.logged]
        self.renode.logged.clear()
        notes = self._accesses()
        regs: dict = {}
        for (owner, name), v in zip(self._reg_index, s["regs"]):
            regs.setdefault(owner, {})[name] = v
        events = []
        for e in s["ev"]:
            t, ref, on = e.split()
            events.append({"t": float(t), "led": ref, "on": on == "1"})
        return Snapshot(
            t=float(s["t"]), pins=self._decode(regs), leds={d["id"]: {"on": bool(on)} for d, on in zip(self.plan["leds"], s["leds"])},
            uart={n: bytes(codes).decode("utf-8", errors="replace").replace("\r", "") for n, codes in s["uart"].items()},
            led_events=events, usb=s["usb"], errors=errors, notes=notes, regs=regs)

    def _accesses(self) -> list:
        """The firmware's accesses to addresses where Renode has nothing, once for each peripheral (or 1 KB)."""
        seen, self.renode.warned = self.renode.warned, []
        notes = []
        for line in seen if self._unknown is not None else ():
            m = NO_PERIPHERAL.search(line)
            if not m:
                continue
            what = m[2] or f"{int(m[1], 16) & ~0x3FF:#010x}"
            if what not in self._unknown:
                self._unknown.add(what)
                notes.append(f"The firmware used what isn't simulated: {'the peripheral ' if m[2] else 'the address range at '}{what}"
                             " (reads give 0 or a fixed value, writes do nothing).")
        if self._unknown is not None and len(seen) > UNKNOWN_LINES:     # a loop that polls one: Renode would log each read
            self.renode.cmd("logLevel 3 sysbus")
            self._unknown = None
            notes.append("The firmware keeps using addresses where nothing is simulated: further ones are not listed.")
        return notes

    def _decode(self, regs: dict) -> dict:
        p = self.plan
        pins = {}
        for pin, q in p["pins"].items():
            d = decode_pin(p["gpio_layout"] or "v2", regs.get(q["port"], {}), q["line"]) if q["port"] in regs else {}
            timer = q["timer"]
            if timer is None and d.get("mode") == "af" and d.get("af") is not None:
                t = p["timer_af"].get(f"{q['port']}#{q['line']}@{d['af']}")
                timer = tuple(t) if t else None
            if d.get("mode") == "af" and timer and timer[0] in regs:
                d["timer"] = f"{timer[0]} ch{timer[1] + 1}"
                d["duty"] = timer_duty(regs[timer[0]], timer[1])
            pins[pin] = d
        return pins

    # -- the rest
    def uart_write(self, uart, codes):
        for i in range(0, len(codes), 64):
            self.renode.py(f"_uin('{uart}', {codes[i:i + 64]!r})")

    def read_memory(self, address, n):
        return bytes(int(re.findall(r"0x[0-9A-Fa-f]+", self.renode.cmd(f"sysbus ReadByte {address + i:#x}"))[-1], 16) for i in range(n))

    def write_memory(self, address, data):
        for i, b in enumerate(data):
            self.renode.cmd(f"sysbus WriteByte {address + i:#x} {b}")

    def set_speed(self, mips):
        self.renode.cmd(f"cpu PerformanceInMips {int(mips)}")
        self.mips = mips

    def systick_load(self):
        try:
            out = self.renode.cmd("sysbus ReadDoubleWord 0xE000E014")
            return int(re.findall(r"0x[0-9A-Fa-f]+|\d+", out)[-1], 0) or None
        except (RenodeError, IndexError, ValueError):
            return None

    def usb_report(self, report):
        self.renode.cmd(f"sysbus.{self.plan['usb']} SendReport \"{report}\"")

    def usbip(self, port):
        self.renode.cmd(f"sysbus.{self.plan['usb']} Paused true")
        return int(self.renode.cmd(f"sysbus.{USBIP} Listen {int(port)}").strip().split()[-1], 0)

    def usbip_status(self):
        return self.renode.cmd(f"sysbus.{USBIP} Status").strip()
