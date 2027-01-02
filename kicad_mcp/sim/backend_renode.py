"""Renode as the bench's firmware simulator: its process, driven through the monitor, and the chip read back from
its GPIO and timer registers."""
from __future__ import annotations

import codecs
import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import chip_config, chip_platforms, renode_chip
from .backend import Backend, BackendError, Snapshot
from .firmware import BOARD_PY, LOADED, _mon_path, nothing_at, renode_args, renode_exe, watch_owner
from .peers import MACHINE, Peer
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
# STM32's timers whose outputs a break register switches: nothing leaves the chip until BDTR.MOE is set (RM0091 17.4.18)
MOE_TIMERS = ("timer1", "timer8", "timer15", "timer16", "timer17", "timer20")
BDTR = 0x44
MOE = 1 << 15 | 1 << 14         # set by the firmware, or with AOE by the timer itself at its next update
MODES = {0: "in", 1: "out", 2: "af", 3: "analog"}
RENODE_START_S = 90.0           # wall-clock allowance for Renode to start and load the machine
COMMAND_S = 60.0                # wall-clock allowance for one monitor command (a long step is split)


EM_ARM = 40
FLICKER_HZ = 60                 # an LED switched this fast is dimmed, not blinking
NUMBER_TYPES = ("Decimal", "Double", "Single", "Int32", "UInt32", "Int16", "UInt16", "Byte", "Boolean")      # of a part's settings
UNKNOWN_LINES = 2000            # warnings in one step after which Renode is told to stop giving them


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
        # its own configuration and history, which Renode rewrites on every command
        self._home = Path(tempfile.mkdtemp(prefix=f"boardman-renode-{os.getpid()}-"))
        # its own hidden console on Windows, as app.cli: no window for the session, no shared Ctrl+C
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.p = subprocess.Popen([str(exe), *renode_args(self._home)], cwd=exe.parent, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0, creationflags=flags)
        except BaseException:
            if self._log:
                self._log.close()
            shutil.rmtree(self._home, ignore_errors=True)
            raise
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
            self.cmd(watch_owner())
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
            raise RenodeError(f"{line[:300]!r}: {out.strip()[-2000:]}")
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
            shutil.rmtree(self._home, ignore_errors=True)


# IronPython defined once in Renode: taps on every UART and LED, input helpers, one-call snapshot.
_SETUP_PY = r'''
import clr
import json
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
if PEER:                                         # the second device's serial port, beside the board's own
    from Antmicro.Renode.Core import EmulationManager
    _em = EmulationManager.Instance.CurrentEmulation
    _uart_out[PEER[0]] = []
    [_x for _x in _em.Machines if _em[_x] == PEER[0]][0]['sysbus.' + PEER[1]].CharReceived += _uart_tap(PEER[0])
def _led_tap(name):
    def h(led, on):
        _led_ev.append('%r %s %d' % (_now(), name, 1 if on else 0))
    return h
for _name, _path in LEDS:
    _m[_path].StateChanged += _led_tap(_name)
''' + BOARD_PY + r'''def _f1_ports():                                # Renode's come out of a reset as analog, the chip's as floating inputs
    for port in F1_PORTS:
        for offset in (0, 4):
            _m['sysbus.' + port].WriteDoubleWord(offset, 0x44444444)
_f1_ports()
def _was_reset(m):
    _odr.clear()
    _f1_ports()
    for again in list(_board.values()):
        again()
_m.MachineReset += _was_reset
# Renode's STM32F1 port has no output register of its own: it ignores what is written there for an input, which is where that
# input's pull is chosen, and reads back the pin instead. So the register is kept here, for the port's two hooks. Hooks and
# monitor share one Python, and `sys` is where they meet.
import sys
_odr = {}
def _f1_cfg(p):
    return int(p.ReadDoubleWord(0)) | (int(p.ReadDoubleWord(4)) << 32)
def _f1_inputs(c):
    return sum([1 << n for n in range(16) if (c >> 4 * n) & 3 == 0])
def _f1_pull(c, o, n, ext):
    k = (c >> 4 * n) & 15
    return 'up' if k == 8 and (o >> n) & 1 else 'down' if k == 8 else ext if k == 4 else None
def _f1_write(p, name, offset, value, auto):
    if offset not in (0, 4, 12, 16, 20):
        return value
    v, o, c = int(value), _odr.get(name, 0), _f1_cfg(p)
    was = _f1_inputs(c)
    if offset < 8:
        p.WriteDoubleWord(offset, v)            # first, so that the pins below are inputs or outputs already
        c = _f1_cfg(p)
        for n in range(16):                     # an output starts with the level its register was given before
            if (was >> n) & 1 and (c >> 4 * n) & 3 and not (c >> 4 * n) & 8:
                p.WriteDoubleWord(16, 1 << n if (o >> n) & 1 else 1 << (n + 16))
    elif offset == 12:
        o = v & 0xFFFF
        out = ~was & 0xFFFF                     # by BSRR: a write to ODR leaves what an output reads back as it was
        p.WriteDoubleWord(16, (o & out) | ((~o & out) << 16))
    elif offset == 16:
        o = (o & ~(v >> 16)) | (v & 0xFFFF)
    else:
        o &= ~v
    _odr[name] = o
    now, idr = _f1_inputs(c), int(p.ReadDoubleWord(8))
    for n, ext in auto:
        up = _f1_pull(c, o, n, ext) == 'up'
        if (now >> n) & 1 and ((idr >> n) & 1) != up:
            p.OnGPIO(n, up)
    return (v & ~now) | (int(p.ReadDoubleWord(12)) & now) if offset == 12 else value
def _f1_read(p, name, offset, value, auto):
    if offset != 12:
        return value
    now = _f1_inputs(_f1_cfg(p))
    return (int(value) & ~now) | (_odr.get(name, 0) & now)
sys.tw_f1_write, sys.tw_f1_read = _f1_write, _f1_read
def _free(port, n, ext, f1):
    _board[port, n] = lambda: _free(port, n, ext, f1)
    p = _m['sysbus.' + port]
    if f1:
        up = _f1_pull(_f1_cfg(p), _odr.get(port, 0), n, ext) == 'up'
    else:
        q = (int(p.ReadDoubleWord(12)) >> 2 * n) & 3
        up = q == 1 or q == 0 and ext == 'up'
    p.OnGPIO(n, bool(up))
def _let(port, n, ext):                         # as _free, for a chip that knows its own pulls
    _board[port, n] = lambda: _let(port, n, ext)
    _m['sysbus.' + port].Resistor(n, ext or '')
    _m['sysbus.' + port].Float(n)
def _pin_volts(adc, pin, v):
    _board[adc, pin] = lambda: _pin_volts(adc, pin, v)
    _m['sysbus.' + adc].SetPinVolts(pin, v)
def _back(port, n, part, out):                  # a pin someone held, to the simulated part that drives it
    _board.pop((port, n), None)
    line = _m[part].Connections[int(out)] if out.isdigit() else getattr(_m[part], out)
    _m['sysbus.' + port].OnGPIO(n, line.IsSet)
def _uin(name, codes):
    u = _m['sysbus.' + name]
    for c in codes:
        u.WriteChar(c)
def _peek(places):
    print('PEEK' + json.dumps([[int(_bus.ReadByte(a + i)) for i in range(n)] for a, n in places]))
def _values(path):                              # the numbers and switches a sensor's or a chip's model lets one set
    p, out = _m[path], {}
    for q in clr.GetClrType(type(p)).GetProperties():
        if q.CanWrite and q.GetSetMethod() is not None and q.PropertyType.Name in NUMBERS:
            try:
                v = q.GetValue(p, None)
                out[q.Name] = [q.PropertyType.Name, str(v)]
            except Exception:
                pass
    print('VALUES' + json.dumps(out))
_shown = {}
def _frames():
    out = {}
    for name, path in SCREENS:
        p = _m[path]
        if _shown.get(name) != p.Version:
            _shown[name] = p.Version
            out[name] = str(p.Frame())
    return json.dumps(out)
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
    hz = ','.join(['"%s":%d' % (n, int(_m['sysbus.' + n].Frequency)) for n in TIMERS])     # an H7's change with its clock registers
    print('SNAP{"t":%r,"regs":[%s],"leds":[%s],"uart":{%s},"ev":[%s],"usb":%s,"hz":{%s},"screens":%s,"pins":%s}' % (t, regs, leds, ','.join(uarts), ev, usb, hz, _frames(), _m['sysbus.' + PORT].States(PINS) if PINS else 'null'))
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


def centred(regs: dict) -> bool:
    """Whether a timer counts up and down (CR1.CMS): a period is then 2 ARR, not ARR + 1."""
    return bool(_bits(regs["CR1"], 5, 2))


def timer_hz(regs: dict, clock: float, pin_timer: str) -> float | None:
    """The frequency of the output that a pin's `timer` names (timer3 ch2), from the timer's registers and the clock it counts at; None while
    it has no period."""
    arr = regs.get("ARR", 0)
    if not arr:
        return None
    ch = int(m[1]) - 1 if (m := re.search(r"ch(\d)", pin_timer)) else None
    toggles = ch is not None and _bits(regs["CCMR1"] if ch < 2 else regs["CCMR2"], 4 if ch % 2 == 0 else 12, 3) == 3
    return clock / (regs["PSC"] + 1) / (2 * arr if centred(regs) else arr + 1) / (2 if toggles else 1)


def timer_duty(regs: dict, ch: int, n: bool = False):
    """A timer channel's output duty 0..1 from its registers, or None while the channel is not driving. n: its complementary
    output, CHxN. regs has BDTR for a timer that drives nothing without its MOE bit."""
    on, on_n = _bits(regs["CCER"], 4 * ch, 1), _bits(regs["CCER"], 4 * ch + 2, 1)
    if not regs["CR1"] & 1 or not (on_n if n else on) or not regs.get("BDTR", MOE) & MOE:
        return None
    ccmr = regs["CCMR1"] if ch < 2 else regs["CCMR2"]
    if _bits(ccmr, 0 if ch % 2 == 0 else 8, 2):
        return None                     # CCxS: an input, and the bits below are its filter
    ocm = _bits(ccmr, 4 if ch % 2 == 0 else 12, 3)
    arr = regs["ARR"]
    ccr = regs[f"CCR{ch + 1}"]
    if ocm == 3 and 0 < arr >= ccr:
        duty = 0.5                      # toggled at each match: a square wave of half the rate (timer_hz)
    elif ocm == 4:
        duty = 0.0
    elif ocm == 5:
        duty = 1.0
    elif ocm in (6, 7):
        duty = min(1.0, ccr / (arr + 1 - centred(regs))) if arr else 0.0
        if ocm == 7:
            duty = 1.0 - duty
    else:
        return None                     # frozen / match modes: no steady duty
    if n and on:
        duty = 1.0 - duty               # with both outputs on, CHxN is CHx's opposite; alone it follows the reference
    if _bits(regs["CCER"], 4 * ch + (3 if n else 1), 1):
        duty = 1.0 - duty               # active low output
    return round(duty, 4)


def elf_machine(path) -> int | None:
    """e_machine of an ELF file, None for another file."""
    with open(path, "rb") as f:
        head = f.read(20)
    return int.from_bytes(head[18:20], "little") if head[:4] == b"\x7fELF" else None


class RenodeBackend(Backend):
    """An STM32, or a chip of chip_platforms, in a Renode process of its own. The pins of an STM32 are read from its registers (gpio_layout v2 or f1); a chip of ours
    tells them itself, pulls and PWM included, as they are at the pin (gpio_layout told).

    plan: bench.plan_bench's. folder: where the log and the start-up script go. mips: instructions per virtual microsecond."""
    cannot = {
        "open_drain": "An open-drain output reads as the level the firmware gave it, also while something else pulls the line low.",
        "adc_time": "An ADC conversion takes no time: the firmware sees its result at once.",
        "uart_time": "Sending on a serial port takes no time: firmware that waits for its text to go out, or sends too much, looks fine.",
        "supply": "The ADC's reference stays at the nominal supply (a co-simulation scales the pins' volts to make up for it).",
        "analog_levels": "An analog input read as a digital one sees its pull-up or pull-down, not the volts on it.",
    }

    def __init__(self, plan: dict, elf: str, folder: Path, mips: float, peer: Peer | None = None):
        self.peer = peer
        used = {q["port"] for q in plan["pins"].values()}
        if not plan["gpio_layout"] or not used or not used <= set(plan["ports"]):
            raise ValueError(f"the bench reads STM32 GPIO registers and boardman's own chips, and {plan['cpu']} "
                             f"({plan['mcu_part']}) isn't one it can read yet; run_firmware still runs it")
        self.plan, self.elf, self.dir, self.mips = plan, str(elf), Path(folder), plan.get("mips") or mips
        self.renode: Renode | None = None
        self._addr_list()

    def _addr_list(self):
        p = self.plan
        self._told = p["gpio_layout"] == "told"
        if self._told:
            self.cannot = {}                    # its ADC, serial ports, supply and open drains are as on the chip
            self._addrs, self._reg_index, self._moe, self._timers = [], [], [], []
            return
        layout = GPIO_F1 if p["gpio_layout"] == "f1" else GPIO_V2
        used_ports = sorted({q["port"] for q in p["pins"].values()})
        self._addrs, self._reg_index = [], []
        for port in used_ports:
            for name, off in layout:
                self._reg_index.append((port, name))
                self._addrs.append(p["ports"][port] + off)
        timers = {q["timer"][0] for q in p["pins"].values() if q["timer"]} | {t for could in p.get("timer_could", {}).values() for t, *_ in could}
        for key, (timer, _) in p["timer_af"].items():
            port, rest = key.split("#")
            line = int(rest.split("@")[0])
            if any(q["port"] == port and q["line"] == line for q in p["pins"].values()):
                timers.add(timer)
        self._moe = [t for t in sorted(timers) if t in p["timers"] and t in MOE_TIMERS]
        self._timers = sorted(t for t in timers if t in p["timers"])
        for timer in self._timers:
            for name, off in TIMER_REGS + ((("BDTR", BDTR),) if timer in self._moe else ()):
                self._reg_index.append((timer, name))
                self._addrs.append(p["timers"][timer] + off)

    def start(self):
        self.stop()
        self._buttons: dict = {}        # what Renode was last told
        self._levels: dict = {}
        self._volts: dict = {}
        self._hooks: dict = {}
        self._supply = None
        machine = elf_machine(self.elf)
        if machine != EM_ARM:
            raise ValueError(f"{self.elf} is not ARM firmware (ELF machine {machine}), and the board's chip is {self.plan['mcu_part']}")
        self._due, self._ran = 0.0, 0           # ns asked for since the start, and run
        self._text: dict = {}                   # UART -> its UTF-8 decoder: a character may come in two steps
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

    @property
    def _r(self) -> Renode:
        if self.renode is None:
            raise RenodeError("the board isn't running (its last start failed); restart it")
        return self.renode

    def stop(self):
        if self.renode:
            self.renode.close()
            self.renode = None

    def _load(self):
        r = self.renode
        r.cmd("logLevel 3")             # errors, and once the machine is there, accesses to what it hasn't got
        name = re.sub(r"\W", "_", Path(self.plan["schematic"]).stem) or "board"
        for c in renode_chip.load_models(self.plan["includes"], renode_exe()):
            out = r.cmd(c, RENODE_START_S, check=False)
            if MONITOR_ERROR.search(out):
                raise RenodeError(chip_config.faults(out, chip_platforms.index().get(self.plan["cpu"], {}).get("code", [])) or out.strip()[-2000:])
        for line in [*self.peer.load(self.dir, _mon_path, LOADED), *chip_platforms.together([self.plan["cpu"], self.peer.cpu])] if self.peer else ():
            r.cmd(line, RENODE_START_S)
        self._machine, self._peer_rest = name, b""
        r.cmd(f'mach create "{name}"', RENODE_START_S)
        r.cmd(f"machine LoadPlatformDescription {_mon_path(self.plan['repl'])}", RENODE_START_S)
        r.cmd("logLevel 2 sysbus")
        r.cmd(f"sysbus LoadELF {_mon_path(self.elf)}", RENODE_START_S)
        r.cmd(LOADED)
        for line in chip_platforms.ready(self.plan["cpu"], bool(self.plan["usb"]) and not self.peer):
            r.cmd(line)
        if self.peer:
            r.cmd(self.peer.connect(self.plan["cpu"]))
        if renode_chip.follows(self.plan["includes"]):
            r.cmd("sysbus.clocks CyclesPerInstruction 0")       # the bench says how fast the processor computes
        r.cmd(f"cpu PerformanceInMips {int(self.mips)}")
        r.cmd("emulation SetGlobalAdvanceImmediately true")
        setup = self.dir / "bench_setup.py"
        leds = [(d["id"], d["path"]) for d in self.plan["leds"]]
        screens = [(d["ref"], d["path"]) for d in self.plan["screens"]]
        setup.write_text(f"LEDS = {leds!r}\nSCREENS = {screens!r}\nNUMBERS = {tuple(NUMBER_TYPES)!r}\nADDRS = {self._addrs!r}\nUSB = {self.plan['usb']!r}\n"
                         f"PEER = {(MACHINE, self.peer.console) if self.peer else None!r}\nTIMERS = {self._timers!r}\nPINS = {' '.join(self.plan['pins']) if self._told else ''!r}\nPORT = {min(self.plan['ports'])!r}\n"
                         f"F1_PORTS = {sorted(self.plan['ports']) if self.plan['gpio_layout'] == 'f1' else []!r}\n" + _SETUP_PY, encoding="utf-8")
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
        own = p.get("driven") or {}             # a simulated part's to say, unless someone holds one
        paths = {d["path"].rsplit(".", 1)[-1]: d["path"] for d in p.get("parts", ())} if own else {}
        for d in p["digital"]:
            pin = p["pins"][d["pin"]]
            level = pins.get(d["pin"])
            if level is None and d["pin"] in own:
                if self._levels.pop(d["pin"], None) is not None and own[d["pin"]][0] in paths:
                    py.append(f"_back('{pin['port']}', {pin['line']}, '{paths[own[d['pin']][0]]}', '{own[d['pin']][1]}')")
                continue
            if self._levels.get(d["pin"], "") != level:
                py.append((f"_let('{pin['port']}', {pin['line']}, {pin['pull_external']!r})" if self._told else
                           f"_free('{pin['port']}', {pin['line']}, {pin['pull_external']!r}, {p['gpio_layout'] == 'f1'})")
                          if level is None else f"_pin('{pin['port']}', {pin['line']}, {bool(level)})")
                self._levels[d["pin"]] = level
        held = {pin for pin, v in pins.items() if v is not None} | set(own)
        for when, scripts in (("AfterPeripheralRead", self._pull_hooks(held)), ("BeforePeripheralWrite", self._pull_edges(held))) if not self._told else ():
            for port, script in scripts.items():
                if self._hooks.get((when, port)) != script:
                    hooks.append(f"sysbus SetHook{when} sysbus.{port} \"{script}\"")
                    self._hooks[when, port] = script
        if p["adc"]:
            for a in p["analog"]:
                v = volts[a["pin"]]
                if self._volts.get(a["pin"]) != v:
                    py.append(f"_pin_volts('{p['adc']}', {a['channel']}, {float(v)!r})" if self._told else f"_volts('{p['adc']}', {int(round(v * 1e6))}, {a['channel']})")
                    self._volts[a["pin"]] = v
        for do, lines in ((self._r.py, py), (self._r.cmd, hooks)):
            for c in lines:
                try:
                    do(c)
                except RenodeError as e:
                    refused.append(str(e))
        return refused

    def set_supply(self, vcc, avcc=None, aref=None):
        if not self._told:
            return super().set_supply(vcc, avcc, aref)
        vdd = vcc
        if self.plan["adc"] and self._supply != round(vdd, 3):       # the others' ADC takes a share of its reference
            self._supply = round(vdd, 3)
            for name in ("Supply", "SupplyHigh"):
                self._r.cmd(f"sysbus.{self.plan['adc']} {name} {self._supply}")

    def _pull_hooks(self, held: set) -> dict:
        """Renode applies no pull-ups or pull-downs: a read hook on each port's input register puts the
        pulls in, for the pins nothing else drives (not a button, not held by the user): the firmware's
        own pull as it is set in the registers, else a pull resistor on the board."""
        p = self.plan
        if p["gpio_layout"] not in ("v2", "f1"):
            return {}
        if p["gpio_layout"] == "f1":
            return self._f1_hooks("read", held, p["digital"])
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
            # MODER 00 = input; PUPDR 01 up, 10 down, 00 none
            out[port] = (f"if offset == 16: m = self.ReadDoubleWord(0); q = self.ReadDoubleWord(12); "
                         f"up = sum([1 << n for n in {auto} if (m >> 2*n) & 3 == 0 and ((q >> 2*n) & 3 == 1 or "
                         f"((q >> 2*n) & 3 == 0 and n in {ext_up}))]); "
                         f"dn = sum([1 << n for n in {auto} if (m >> 2*n) & 3 == 0 and ((q >> 2*n) & 3 == 2 or "
                         f"((q >> 2*n) & 3 == 0 and n in {ext_dn}))]); value = (value | up) & ~dn")
        return out

    def _pull_edges(self, held: set) -> dict:
        """The read hook only changes what the firmware reads. So that a pin's interrupt sees it too, a pin nothing holds is
        moved when the firmware writes the register its pull is in."""
        p, by_port = self.plan, {}
        if p["gpio_layout"] == "f1":
            return self._f1_hooks("write", held, p["digital"])
        for d in p["digital"]:
            q = p["pins"][d["pin"]]
            by_port.setdefault(q["port"], [])
            if d["pin"] not in held:
                by_port[q["port"]].append((q["line"], q["pull_external"] == "up"))
        return {port: ("if offset == 12: v = int(value); o = int(self.ReadDoubleWord(12)); "
                       "up = lambda r, n, e: (r >> 2*n) & 3 == 1 or (r >> 2*n) & 3 == 0 and e; "
                       f"any([self.OnGPIO(n, up(v, n, e)) for n, e in {sorted(lines)} if up(v, n, e) != up(o, n, e)])")
                for port, lines in sorted(by_port.items())}

    def _f1_hooks(self, what: str, held: set, inputs: list) -> dict:
        """Every port in use has them, for its output register; the pins listed are those only a pull acts on."""
        pins = self.plan["pins"]
        free = {port: [] for port in sorted({q["port"] for q in pins.values()})}
        for d in inputs:
            if d["pin"] not in held:
                free[pins[d["pin"]]["port"]].append((pins[d["pin"]]["line"], pins[d["pin"]]["pull_external"]))
        return {port: f"import sys; value = sys.tw_f1_{what}(self, '{port}', offset, value, {sorted(lines)})"
                for port, lines in free.items()}

    # -- time
    def advance(self, seconds):
        self._r.wall_s = self.wall_s
        self._due += seconds * 1e9              # Renode counts whole nanoseconds: what a step leaves over goes to the next
        ns, self._ran = round(self._due) - self._ran, round(self._due)
        self._r.cmd(f'emulation RunFor "{ns // 10**9}.{ns % 10**9:09d}5"', self.wall_s + 30 * seconds)    # it cuts off, so half a ns more
        return self.snapshot()

    def snapshot(self):
        out = self._r.py("_snap()")
        line = next((ln for ln in out.splitlines() if ln.startswith("SNAP")), None)
        if line is None:
            raise RenodeError(f"no snapshot from Renode: {out[-500:]}")
        s = json.loads(line[4:])
        if self.peer:                           # with two machines each line says whose it is; the other device's own warnings aren't the board's
            at = f"{self._machine}/"
            self._r.warned[:] = [w.removeprefix(at) for w in self._r.warned if not w.startswith(MACHINE + "/")]
            self._r.logged[:] = [w.removeprefix(at) for w in self._r.logged]
        errors = [f"Renode: {msg}" for msg in self._r.logged]
        self._r.logged.clear()
        notes = self._accesses(errors)
        regs: dict = {}
        for (owner, name), v in zip(self._reg_index, s["regs"]):
            regs.setdefault(owner, {})[name] = v
        for timer, hz in s["hz"].items():
            regs[timer]["HZ"] = hz              # what it counts at, before its prescaler
        events = []
        for e in s["ev"]:
            t, ref, on = e.split()
            events.append({"t": float(t), "led": ref, "on": on == "1"})
        pins, leds = self._as_told(s["pins"]) if self._told else self._decode(regs), {d["id"]: {"on": bool(on)} for d, on in zip(self.plan["leds"], s["leds"])}
        for d in self.plan["leds"]:
            duty = pins.get(d["pin"], {}).get("duty")
            if duty is not None:
                leds[d["id"]]["duty"] = duty if d["active"] == "high" else round(1 - duty, 4)
            if pins.get(d["pin"], {}).get("hz", 0) >= FLICKER_HZ:       # dimmed: its edges aren't told one by one
                events = [e for e in events if e["led"] != d["ref"]]
                leds[d["id"]]["on"] = leds[d["id"]]["duty"] > 0
        peer = self._peer_lines(s["uart"].pop(MACHINE, []))
        return Snapshot(
            t=float(s["t"]), pins=pins, leds=leds,
            uart={n: self._text.setdefault(n, codecs.getincrementaldecoder("utf-8")(errors="replace")).decode(bytes(codes)).replace("\r", "")
                  for n, codes in s["uart"].items()},
            led_events=events, usb=s["usb"], peer=peer, errors=errors, notes=notes, regs=regs,
            screens={k: json.loads(v) for k, v in s["screens"].items()})

    def _peer_lines(self, new: list) -> str:
        """The whole lines that the second device has printed, from its new bytes."""
        text = self._peer_rest + bytes(new)
        end = text.rfind(b"\n") + 1
        self._peer_rest = text[end:]
        return text[:end].decode("utf-8", errors="replace").replace("\r", "")

    def peer_say(self, line):
        if not self.peer:
            return super().peer_say(line)
        for c in self.peer.say(line, self._machine):
            self._r.cmd(c)
        return None

    def cable(self, plugged):
        line = chip_platforms.cable(self.plan["cpu"], plugged) if self.plan["usb"] else None
        if not line:
            return super().cable(plugged)
        self._r.cmd(line)
        return None

    def _accesses(self, errors: list) -> list:
        """The firmware's accesses to addresses where Renode has nothing, once for each peripheral (or 1 KB). Fetching an
        instruction there goes to `errors`."""
        seen, self._r.warned = self._r.warned, []
        notes = []
        for line in seen if self._unknown is not None else ():
            if not (hit := nothing_at(line)):
                continue
            pc, tag, at = hit
            what = tag or f"{at & ~0x3FF:#010x}"
            if pc == at:
                what = f"{pc:#x} as code"
                if what not in self._unknown:
                    errors.append(f"The firmware jumped to {pc:#x}, where there is no memory: a real chip stops at a HardFault.")
                    self._unknown.add(what)
            elif what not in self._unknown:
                self._unknown.add(what)
                notes.append(f"The firmware used what isn't simulated: {'the peripheral ' if tag else 'the address range at '}{what}"
                             " (reads give 0 or a fixed value, writes do nothing).")
        if self._unknown is not None and len(seen) > UNKNOWN_LINES:     # a loop that polls one: Renode would log each read
            self._r.cmd("logLevel 3 sysbus")
            self._unknown = None
            notes.append("The firmware keeps using addresses where nothing is simulated: further ones are not listed.")
        return notes

    @staticmethod
    def _as_told(pins: dict) -> dict:
        for q in pins.values():
            if q["pull"] is None:
                del q["pull"]
            if str(q.get("timer", "")).startswith("pwm") and q["oe"] and "duty" not in q:
                q["duty"] = float(q["level"])   # an output that isn't moving: 0 % or 100 %
        return pins

    def _decode(self, regs: dict) -> dict:
        p = self.plan
        pins = {}
        for pin, q in p["pins"].items():
            d = decode_pin(p["gpio_layout"] or "v2", regs.get(q["port"], {}), q["line"]) if q["port"] in regs else {}
            timer, n = q["timer"], bool(q.get("timer_n"))
            if timer is None and d.get("mode") == "af" and d.get("af") is not None:
                at = f"{q['port']}#{q['line']}@{d['af']}"
                t = p["timer_af"].get(at)
                timer, n = tuple(t) if t else None, at in p.get("timer_n_af", ())
            if timer is None and d.get("mode") == "af" and pin in p.get("timer_could", ()):
                on = [(t, ch, inverse) for t, ch, inverse in p["timer_could"][pin] if timer_duty(regs[t], ch, inverse) is not None]
                if len(on) == 1:
                    timer, n = on[0][:2], on[0][2]
                elif on:
                    d["off"] = (f"{' and '.join(f'{t} ch{ch + 1}' + 'n' * inverse for t, ch, inverse in on)} both run, and which of them this pin "
                                "carries can't be read on an STM32F1: give its function in the pin file")
            if d.get("mode") == "af" and timer and timer[0] in regs:
                d["timer"] = f"{timer[0]} ch{timer[1] + 1}{'n' if n else ''}"
                d["duty"] = timer_duty(regs[timer[0]], timer[1], n)
                if not regs[timer[0]].get("BDTR", MOE) & MOE and regs[timer[0]]["CR1"] & 1:
                    d["off"] = f"{timer[0]}'s main output enable (BDTR.MOE) isn't set: the chip drives none of its outputs"
            pins[pin] = d
        return pins

    # -- the rest
    def uart_write(self, uart, codes):
        for i in range(0, len(codes), 64):
            self._r.py(f"_uin('{uart}', {codes[i:i + 64]!r})")

    @contextlib.contextmanager
    def _quiet(self):
        """What the user looks at isn't something the firmware used."""
        on = self._unknown is not None
        if on:
            self._r.cmd("logLevel 3 sysbus")
        try:
            yield
        finally:
            if on and self.renode:
                self.renode.cmd("logLevel 2 sysbus")

    def read_memory(self, address, n):
        with self._quiet():
            return bytes(int(re.findall(r"0x[0-9A-Fa-f]+", self._r.cmd(f"sysbus ReadByte {address + i:#x}"))[-1], 16) for i in range(n))

    def _answer(self, word: str, code: str):
        out = self._r.py(code)
        line = next((ln for ln in out.splitlines() if ln.startswith(word)), None)
        if line is None:
            raise RenodeError(f"no answer from Renode: {out[-300:]}")
        return json.loads(line[len(word):])

    def read_many(self, places):
        with self._quiet():
            return [bytes(x) for x in self._answer("PEEK", f"_peek({[(int(a), int(n)) for a, n in places]!r})")]

    def part_values(self, path):
        self._kinds = getattr(self, "_kinds", {})
        got = self._answer("VALUES", f"_values('{path}')")
        self._kinds.update({(path, k): t for k, (t, _) in got.items()})
        return {k: (v == "True") * 1.0 if t == "Boolean" else float(v.replace(",", ".")) for k, (t, v) in got.items()}

    def set_part(self, path, name, value):
        kind = self._kinds.get((path, name)) or (self.part_values(path) and self._kinds[path, name])
        text = str(bool(value)).lower() if kind == "Boolean" else f"{float(value):.6f}" if kind in ("Decimal", "Double", "Single") else str(round(value))
        self._r.cmd(f"{path} {name} {text}")

    def write_memory(self, address, data):
        with self._quiet():
            for i, b in enumerate(data):
                self._r.cmd(f"sysbus WriteByte {address + i:#x} {b}")

    def set_speed(self, mips):
        if self.plan.get("mips"):
            raise ValueError(f"{self.plan['mcu_part']} runs at its own speed ({self.mips:g} million instructions a second): its waiting loops and its radio need it")
        self._r.cmd(f"cpu PerformanceInMips {int(mips)}")
        self.mips = mips

    def systick_load(self):
        try:
            out = self._r.cmd("sysbus ReadDoubleWord 0xE000E014")
            return int(re.findall(r"0x[0-9A-Fa-f]+|\d+", out)[-1], 0) or None
        except (RenodeError, IndexError, ValueError):
            return None

    def usb_report(self, report):
        self._r.cmd(f"sysbus.{self.plan['usb']} SendReport \"{report}\"")

    def usbip(self, port):
        try:
            got = int(self._r.cmd(f"sysbus.{USBIP} Listen {int(port)}").strip().split()[-1], 0)
        except RenodeError as e:
            raise ValueError(f"the USB/IP server can't use port {port} (another program has it?), so the simulated host keeps the device: {str(e)[-200:]}") from None
        self._r.cmd(f"sysbus.{self.plan['usb']} Paused true")
        return got

    def usbip_status(self):
        return self._r.cmd(f"sysbus.{USBIP} Status").strip()
