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

from .backend import Backend, BackendError, Snapshot
from .firmware import BOARD_PY, RESET_VECTORS, _mon_path, renode_args, renode_exe, watch_owner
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
CCER, BDTR = 0x20, 0x44
MOE = 1 << 15 | 1 << 14         # set by the firmware, or with AOE by the timer itself at its next update
MODES = {0: "in", 1: "out", 2: "af", 3: "analog"}
RENODE_START_S = 90.0           # wall-clock allowance for Renode to start and load the machine
QUANTUM_S = 0.001                # virtual time between two meetings of the processor and Renode's clock when no timer needs one:
                                # each costs about as much as 100 us of running (Renode's own default), and timers fire on time anyway
POLL_KEPT = 4                   # live: a register the firmware reads over and over, with no other access between, is really read every 4th time
USB_ISTR = 0x44                 # of BoardmanStm32Usb, the only USB model with a host
# .NET's compiler: methods called often get their fast form at once, not after seconds of watching a slower one. Half the time of a
# run's first seconds; a user's own settings win
DOTNET = {"DOTNET_TieredPGO": "0", "DOTNET_TC_CallCountingDelayMs": "0"}
COMMAND_S = 60.0                # wall-clock allowance for one monitor command (a long step is split)


EM_ARM = 40
UNKNOWN_LINES = 2000            # warnings in one step after which Renode is told to stop giving them
NO_PERIPHERAL = re.compile(r"(?:\[cpu: (0x[0-9A-Fa-f]+)\] )?(?:\(tag: '([^']+)'\) )?\w+ (?:from|to) non existing "
                           r"peripheral at (0x[0-9A-Fa-f]+)")


BAKE = Path(__file__).resolve().parents[1] / "data" / "bake"
LIVE = "liveCircuit"            # its name in Renode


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
        self.p = subprocess.Popen([str(exe), *renode_args(self._home)], cwd=exe.parent, env={**DOTNET, **os.environ}, stdin=subprocess.PIPE,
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
            shutil.rmtree(self._home, ignore_errors=True)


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
''' + BOARD_PY + r'''def _f1_ports():                                # Renode's come out of a reset as analog, the chip's as floating inputs
    for port in F1_PORTS:
        for offset in (0, 4):
            _m['sysbus.' + port].WriteDoubleWord(offset, 0x44444444)
_f1_ports()
def _was_reset(m):
    _odr.clear()
    _kept.clear()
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
_kept = {}          # Renode's timers don't keep BDTR (MOE) nor CCER's bits for CHxN: both are kept here, for two hooks each
def _timer_write(name, offset, value):
    if offset in KEPT:
        _kept[name, offset] = int(value)
    return value
def _timer_read(name, offset, value):
    return _kept.get((name, offset), 0) if offset in KEPT else value
sys.tw_timer_write, sys.tw_timer_read = _timer_write, _timer_read
def _free(port, n, ext, f1):
    _board[port, n] = lambda: _free(port, n, ext, f1)
    p = _m['sysbus.' + port]
    if f1:
        up = _f1_pull(_f1_cfg(p), _odr.get(port, 0), n, ext) == 'up'
    else:
        q = (int(p.ReadDoubleWord(12)) >> 2 * n) & 3
        up = q == 1 or q == 0 and ext == 'up'
    p.OnGPIO(n, bool(up))
def _uin(name, codes):
    u = _m['sysbus.' + name]
    for c in codes:
        u.WriteChar(c)
from Antmicro.Renode.Core import EmulationManager
from Antmicro.Renode.Time import TimeInterval
def _go(ns, rows):
    EmulationManager.Instance.CurrentEmulation.RunFor(TimeInterval.FromNanoseconds(ns))
    _snap()
    print('ROWS ' + _m['sysbus.' + LIVE].Drain(rows))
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
    """An STM32 (or what else has its GPIO registers) in a Renode process of its own.

    plan: bench.plan_bench's. folder: where the log and the start-up script go. mips: instructions per virtual microsecond."""
    cannot = {
        "open_drain": "An open-drain output reads as the level the firmware gave it, also while something else pulls the line low.",
        "adc_time": "An ADC conversion takes no time: the firmware sees its result at once.",
        "uart_time": "Sending on a serial port takes no time: firmware that waits for its text to go out, or sends too much, looks fine.",
        "supply": "The ADC's reference stays at the nominal supply (a co-simulation scales the pins' volts to make up for it).",
        "analog_levels": "An analog input read as a digital one sees its pull-up or pull-down, not the volts on it.",
    }

    def __init__(self, plan: dict, elf: str, folder: Path, mips: float):
        used = {q["port"] for q in plan["pins"].values()}
        if not plan["gpio_layout"] or not used or not used <= set(plan["ports"]):
            raise ValueError(f"the bench reads STM32 GPIO registers, and {plan['cpu']} "
                             f"({plan['mcu_part']}) isn't one it can read yet; run_firmware still runs it")
        self.plan, self.elf, self.dir, self.mips = plan, str(elf), Path(folder), mips
        self._kept = False              # live: polled registers are kept for a few reads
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
        self._moe = [t for t in sorted(timers) if t in p["timers"] and t in MOE_TIMERS]
        for timer in sorted(t for t in timers if t in p["timers"]):
            for name, off in TIMER_REGS + ((("BDTR", BDTR),) if timer in self._moe else ()):
                self._reg_index.append((timer, name))
                self._addrs.append(p["timers"][timer] + off)

    def start(self):
        self.stop()
        self._buttons: dict = {}        # what Renode was last told
        self._levels: dict = {}
        self._volts: dict = {}
        self._hooks: dict = {}
        self._circuit = False           # LiveCircuit is loaded
        self._rows: str | None = None   # the file its results go to
        self._drained: list = []        # what came in it since circuit_rows()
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
        for c in self.plan["includes"]:
            r.cmd(f"include {_mon_path(c)}", RENODE_START_S)
        r.cmd(f'mach create "{name}"', RENODE_START_S)
        r.cmd(f"machine LoadPlatformDescription {_mon_path(self.plan['repl'])}", RENODE_START_S)
        r.cmd("logLevel 2 sysbus")
        r.cmd(f"sysbus LoadELF {_mon_path(self.elf)}", RENODE_START_S)
        r.cmd(RESET_VECTORS)
        r.cmd(f"cpu PerformanceInMips {int(self.mips)}")
        r.cmd("emulation SetGlobalAdvanceImmediately true")
        r.cmd(f'emulation SetGlobalQuantum "{QUANTUM_S}"')
        setup = self.dir / "bench_setup.py"
        leds = [(d["id"], d["path"]) for d in self.plan["leds"]]
        setup.write_text(f"LEDS = {leds!r}\nADDRS = {self._addrs!r}\nUSB = {self.plan['usb']!r}\nLIVE = {LIVE!r}\nKEPT = {(CCER, BDTR)}\n"
                         f"F1_PORTS = {sorted(self.plan['ports']) if self.plan['gpio_layout'] == 'f1' else []!r}\n" + _SETUP_PY, encoding="utf-8")
        codes = [ord(c) for c in str(setup.resolve())]     # any path: quotes, spaces, non-ASCII
        r.py(f"execfile(''.join(map(unichr, {codes})))")
        for t in self._moe:
            for when, what in (("BeforePeripheralWrite", "write"), ("AfterPeripheralRead", "read")):
                r.cmd(f"sysbus SetHook{when} sysbus.{t} \"import sys; value = sys.tw_timer_{what}('{t}', offset, value)\"")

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
            level = pins.get(d["pin"])
            if self._levels.get(d["pin"], "") != level:
                py.append(f"_free('{pin['port']}', {pin['line']}, {pin['pull_external']!r}, {p['gpio_layout'] == 'f1'})"
                          if level is None else f"_pin('{pin['port']}', {pin['line']}, {bool(level)})")
                self._levels[d["pin"]] = level
        held = {pin for pin, v in pins.items() if v is not None}
        for when, scripts in (("AfterPeripheralRead", self._pull_hooks(held)), ("BeforePeripheralWrite", self._pull_edges(held))):
            for port, script in scripts.items():
                if self._hooks.get((when, port)) != script:
                    hooks.append(f"sysbus SetHook{when} sysbus.{port} \"{script}\"")
                    self._hooks[when, port] = script
        if p["adc"]:
            for a in p["analog"]:
                v = volts.get(a["pin"])
                if v is not None and self._volts.get(a["pin"]) != v:
                    py.append(f"_volts('{p['adc']}', {int(round(v * 1e6))}, {a['channel']})")
                    self._volts[a["pin"]] = v
        for do, lines in ((self._r.py, py), (self._r.cmd, hooks)):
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
        limit = self.wall_s + 30 * seconds
        if self._rows is not None:      # with a circuit: one command for what follows each other anyway, for each costs a millisecond
            out = self._r.py(f"_go({ns}, '{self._rows}')", limit)
            n, spent, state = re.search(r"ROWS (\d+) (\S+) (\w+)", out).groups()
            self._drained.append((int(n), float(spent), state != "ok", Path(self._rows).read_bytes()))
            return self._read_snapshot(out)
        self._r.cmd(f'emulation RunFor "{ns // 10**9}.{ns % 10**9:09d}5"', limit)    # it cuts off, so half a ns more
        return self.snapshot()

    def snapshot(self):
        return self._read_snapshot(self._r.py("_snap()"))

    def _read_snapshot(self, out: str) -> Snapshot:
        line = next((ln for ln in out.splitlines() if ln.startswith("SNAP")), None)
        if line is None:
            raise RenodeError(f"no snapshot from Renode: {out[-500:]}")
        s = json.loads(line[4:])
        errors = [f"Renode: {msg}" for msg in self._r.logged]
        self._r.logged.clear()
        notes = self._accesses(errors)
        regs: dict = {}
        for (owner, name), v in zip(self._reg_index, s["regs"]):
            regs.setdefault(owner, {})[name] = v
        events = []
        for e in s["ev"]:
            t, ref, on = e.split()
            events.append({"t": float(t), "led": ref, "on": on == "1"})
        pins, leds = self._decode(regs), {d["id"]: {"on": bool(on)} for d, on in zip(self.plan["leds"], s["leds"])}
        for d in self.plan["leds"]:
            duty = pins.get(d["pin"], {}).get("duty")
            if duty is not None:
                leds[d["id"]]["duty"] = duty if d["active"] == "high" else round(1 - duty, 4)
        return Snapshot(
            t=float(s["t"]), pins=pins, leds=leds,
            uart={n: self._text.setdefault(n, codecs.getincrementaldecoder("utf-8")(errors="replace")).decode(bytes(codes)).replace("\r", "")
                  for n, codes in s["uart"].items()},
            led_events=events, usb=s["usb"], errors=errors, notes=notes, regs=regs)

    def _accesses(self, errors: list) -> list:
        """The firmware's accesses to addresses where Renode has nothing, once for each peripheral (or 1 KB). Fetching an
        instruction there goes to `errors`."""
        seen, self._r.warned = self._r.warned, []
        notes = []
        for line in seen if self._unknown is not None else ():
            m = NO_PERIPHERAL.search(line)
            if not m:
                continue
            pc, tag, at = m[1], m[2], m[3]
            what = tag or f"{int(at, 16) & ~0x3FF:#010x}"
            if pc and int(pc, 16) == int(at, 16):
                what = f"{pc} as code"
                if what not in self._unknown:
                    errors.append(f"The firmware jumped to {pc}, where there is no memory: a real chip stops at a HardFault.")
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
            if d.get("mode") == "af" and timer and timer[0] in regs:
                d["timer"] = f"{timer[0]} ch{timer[1] + 1}{'n' if n else ''}"
                d["duty"] = timer_duty(regs[timer[0]], timer[1], n)
                if not regs[timer[0]].get("BDTR", MOE) & MOE and regs[timer[0]]["CR1"] & 1:
                    d["off"] = f"{timer[0]}'s main output enable (BDTR.MOE) isn't set: the chip drives none of its outputs"
            pins[pin] = d
        return pins

    # -- a baked circuit beside the chip (data/bake/LiveCircuit.cs)
    runs_circuits = True

    def _live(self, do: str, *text) -> str:
        """One call of the object in Renode that has the circuit; it is made at the first one."""
        if not self._circuit:
            for f in ("BakedCircuit.cs", "LiveCircuit.cs"):
                self._r.cmd(f"include {_mon_path(BAKE / f)}", RENODE_START_S)
            self._r.cmd(f'machine LoadPlatformDescriptionFromString "{LIVE}: Miscellaneous.LiveCircuit @ sysbus"', RENODE_START_S)
            self._circuit = True
        return self._r.cmd(" ".join([f"sysbus.{LIVE} {do}", *(f'"{t}"' for t in text)])).strip()

    def _file(self, name: str, what: dict | None = None) -> str:
        f = self.dir.resolve() / name
        if what is not None:
            f.write_text(json.dumps(what), encoding="utf-8")
        return f.as_posix()

    def try_circuit(self, question):
        f = self._file("bake_try.json", question)
        self._live("Try", f)
        return json.loads(Path(f).read_text(encoding="utf-8"))

    def start_circuit(self, spec):
        p, timers = self.plan, {}
        n_af = p.get("timer_n_af") or ()
        for q in spec["pins"]:
            own, q["timers"] = p["pins"][q["name"]], {}
            if own["timer"]:
                q["timers"]["-1"] = [*own["timer"], bool(own.get("timer_n"))]
            for key, t in p["timer_af"].items():
                at, af = key.split("@")
                if at == f"{q['port']}#{q['line']}":
                    q["timers"][af] = [*t, key in n_af]
            timers.update({t[0]: {"at": p["timers"][t[0]], "moe": t[0] in self._moe} for t in q["timers"].values() if t[0] in p["timers"]})
        # every pin of the circuit is held from now on: the hooks for pulls see to the others only
        mine, held = {q["name"] for q in spec["pins"]}, {}
        for d in p["digital"]:
            if d["pin"] in mine:
                held[d["pin"]] = self._levels.get(d["pin"]) or 0
        self.set_inputs(held, {}, frozenset())
        if p["gpio_layout"] == "v2":
            free: dict = {q["port"]: [] for q in p["pins"].values()}
            for d in p["digital"] + p["analog"]:
                q = p["pins"][d["pin"]]
                if d["pin"] not in mine:
                    free[q["port"]].append(f"{q['line']} {({'up': 1, 'down': 2}).get(q['pull_external'], 0)}")
            for port, lines in free.items():
                self._live("Pulls", port, ";".join(lines))
        spec |= {"timers": timers, "layout": p["gpio_layout"], "adc": p["adc"] or None, "schmitt": [0.3, 0.45, 0.398]}
        if "ok" not in self._live("Attach", self._file("bake_live.json", spec)):
            raise RenodeError("the baked circuit has no operating point")
        self._rows = self._file("bake_rows.bin")
        for at in self._polled():
            self._r.cmd(f"cpu EnableReadCache {at} 1 {POLL_KEPT}")
        self._kept = True

    def _polled(self) -> list:
        """Registers firmware waits on and whose reading changes nothing: the pins' levels and the USB's events. Each real read
        leaves the simulated processor and costs as much as some 50 instructions."""
        out = [at for (_, name), at in zip(self._reg_index, self._addrs) if name == "IDR"]
        if self.plan["usb"]:
            got = self._r.py("print([int(q.RegistrationPoint.Range.StartAddress) for q in _bus.GetRegisteredPeripherals() "
                             "if q.Peripheral.GetType().Name == 'BoardmanStm32Usb'])")
            out += [int(at) + USB_ISTR for at in re.findall(r"\d+", got)]
        return out

    def stop_circuit(self):
        self._rows = None
        self._live("Detach")
        if self._kept:                          # Renode has no way to end it: from a count no run reaches
            self._kept = False
            for at in self._polled():
                self._r.cmd(f"cpu EnableReadCache {at} {2 ** 62} {2 ** 62 + 1}")
        self._hooks.clear()             # Pulls() took their place

    def set_circuit(self, changes):
        self._live("Set", ";".join(" ".join(repr(float(x)) for x in c) for c in changes))

    def circuit_rows(self):
        got, self._drained = self._drained, []
        return {"n": sum(g[0] for g in got), "spent": sum(g[1] for g in got), "failed": any(g[2] for g in got), "rows": b"".join(g[3] for g in got)}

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

    def write_memory(self, address, data):
        with self._quiet():
            for i, b in enumerate(data):
                self._r.cmd(f"sysbus WriteByte {address + i:#x} {b}")

    def set_speed(self, mips):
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
        self._r.cmd(f"sysbus.{self.plan['usb']} Paused true")
        return int(self._r.cmd(f"sysbus.{USBIP} Listen {int(port)}").strip().split()[-1], 0)

    def usbip_status(self):
        return self._r.cmd(f"sysbus.{USBIP} Status").strip()
