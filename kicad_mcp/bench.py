"""Test bench: run a board's firmware live in Renode and play with it, by hand in a browser page or
by tool calls, to see how the board behaves.

The bench builds the same Renode machine as export_renode / run_firmware (the MCU's CPU file, the
board's LEDs and buttons on their pins from the schematic, the bus parts Renode models), loads the
firmware ELF and keeps Renode running, a slice of virtual time at a time. Between slices it applies
what the user changed and reads back what the board does.

Inputs (what you can change):
- buttons: each switch export_renode found (pressed / released);
- pins: any other wired MCU pin the firmware reads as an input can be held high or low; left alone it
  sits where the firmware's pull-up / pull-down or an external pull resistor puts it (Renode itself
  applies no pulls, so a pulled-up input would otherwise read low);
- analog: the voltage on any ADC pin (0..the ADC's reference); two ADC pins wired to one part (a
  thumbstick) are grouped as one stick, and a third pin from that part (its push switch) rides along;
- serial: text typed into a UART;
- USB, on a chip usb_overlay.py covers: a HID output report from the simulated host.
Outputs (what you can watch): every MCU pin's mode, pull and level, read from the GPIO registers
(STM32 GPIO and STM32F1 GPIO layouts); PWM duty of timer channels, from the timer registers; LEDs on
GPIOs (lit / dark, with their colour) and LEDs wired straight to a rail; loads switched by a
transistor from an MCU pin (a motor, buzzer or relay: driven 0..100 %); each UART's output; what
the simulated USB host read. Peripherals Renode only stubs are listed in not_simulated.

bench_open starts a bench and a page on http://127.0.0.1:<port>/ that draws the board from its PCB
with the controls on the parts (click a button, drag the stick, watch the LEDs and the motor);
bench drives it from a tool call; bench_close stops it. From a shell:
python -m kicad_mcp.bench <board folder or .kicad_sch> <firmware.elf> [--firmware pins.json].
"""
from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .app import mcp
from .fwsim import chip_for
from .usb_overlay import USBIP, Summary, output_report
from .firmware import (CONNECTOR_PREFIXES, RENODE_ARGS, _head, _ident, _mon_path, _renode_port, _Sch, export_renode,
                       pin_name, read_firmware, renode_exe)

STEP_MAX_S = 0.05              # run(seconds) steps at most this long, so inputs and pulls apply in time
SLICE_S = 0.02                  # virtual seconds per step of the run loop (inputs apply between steps)
DEFAULT_MIPS = 10               # Renode instructions per virtual microsecond: low runs near real time
MIN_MIPS, MAX_MIPS = 1, 1000
RENODE_START_S = 90.0           # wall-clock allowance for Renode to start and load the machine
COMMAND_S = 60.0                # wall-clock allowance for one monitor command (a long step is split)
MAX_STEP_S = 600.0              # longest single run(seconds) call
UART_KEEP = 64 * 1024           # characters of each UART's output kept
LED_EVENTS_KEEP = 2000
USB_EVENTS_KEEP = 2000
# the monitor's prompt at the start of a line; log lines Renode prints after it may follow, so not anchored at the end
PROMPT = re.compile(rb"(?:^|\n)\r?\([\w.\-]+\) (?=[^\n]*$)")
# Renode logs from another thread: a line can land after the prompt, or in the middle of it
LOG_LINE = re.compile(rb"\[\d\d:\d\d:\d\d\.\d+\] \[([A-Z]+)\] ([^\n]*?)\r?\n")
MONITOR_ERROR = re.compile(r"There was an error executing command|Could not find|not provide a field|Error:|"
                           r"Could not tokenize")
# ADC1 input channel of each pin on the STM32 families Renode models (F0, F1, F4, F7, L0): PA0-7 = 0-7,
# PB0-1 = 8-9, PC0-5 = 10-15. A pin file's ADC_IN<n> overrides it.
STM32_ADC_CH = {**{f"PA{i}": i for i in range(8)}, "PB0": 8, "PB1": 9, **{f"PC{i}": 10 + i for i in range(6)}}
ADC_TABLE_CPUS = ("stm32f0", "stm32f042", "stm32f072", "stm32f103", "stm32f4", "stm32f412", "stm32f429",
                  "stm32f746", "stm32f777", "stm32l072")
# GPIO register offsets: STM32 (F0/F4/F7/L0/H7 style) and STM32F1
GPIO_V2 = ("MODER", 0x00), ("PUPDR", 0x0C), ("IDR", 0x10), ("ODR", 0x14), ("AFRL", 0x20), ("AFRH", 0x24)
GPIO_F1 = ("CRL", 0x00), ("CRH", 0x04), ("IDR", 0x08), ("ODR", 0x0C)
TIMER_REGS = (("CR1", 0x00), ("CCMR1", 0x18), ("CCMR2", 0x1C), ("CCER", 0x20), ("PSC", 0x28), ("ARR", 0x2C),
              ("CCR1", 0x34), ("CCR2", 0x38), ("CCR3", 0x3C), ("CCR4", 0x40))
MODES = {0: "in", 1: "out", 2: "af", 3: "analog"}
# net names that say a line is digital, for boards with no pin file (an ADC-capable pin is otherwise an analog input)
DIGITAL_NET = re.compile(r"(^|[_\-/])(SW|BTN|BUTTON|KEY|PUSH|PWM|LED|TX|RX|EN|CS|NSS|SCK|SCL|SDA|MOSI|MISO|INT|IRQ|"
                         r"N?RST|RESET|DIR|STEP|CLK|BOOT|DE|RE|CTS|RTS)\d*($|[_\-/])", re.I)
PASSIVE_HEADS = ("R", "C", "L", "FB", "TP", "JP", "NT")
SWITCHED_LOAD_HEADS = {"M": "motor", "MOT": "motor", "BZ": "buzzer", "LS": "speaker", "SP": "speaker",
                       "K": "relay", "RL": "relay", "LED": "led", "H": "heater", "FAN": "fan"}
LED_COLOURS = ("red", "green", "blue", "yellow", "orange", "white", "amber", "pink", "purple", "cyan")
USB_PIN_FUNCTION = re.compile(r"USB|OTG", re.I)
NOT_SIMULATED_USB = ("USB: Renode has no working USB device for this chip (only a stub), so the PC side "
                     "(enumeration, HID / serial reports) can't be shown; watch what the firmware prints "
                     "on a UART instead")

_BENCHES: dict = {}
_IDS = itertools.count(1)


# ----------------------------------------------------------------------------- Renode's CPU files
def renode_platform_dir() -> Path:
    exe = renode_exe()
    for base in (exe.parent, exe.parent.parent, exe.parent / "share" / "renode", Path("/opt/renode")):
        if (base / "platforms" / "cpus").is_dir():
            return base / "platforms" / "cpus"
    raise FileNotFoundError(f"Renode's platforms/cpus folder not found next to {exe}")


_PERIPH = re.compile(r"^(\w+):\s*([\w.]+)\s*@\s*sysbus\s*<?\s*(0x[0-9A-Fa-f]+|\d+)")
_EXTEND = re.compile(r"^(\w+):\s*$")
_PROP = re.compile(r"^\s+(\w+):\s*(.+?)\s*(?://.*)?$")
_CONN = re.compile(r"^\s+(\d+)\s*->\s*(.+)$")
_AF = re.compile(r"(gpioPort[A-K])#(\d+)@(\d+)")


def repl_info(cpu: str, folder: Path | None = None) -> dict:
    """What a Renode CPU file (with its `using` includes) declares that the bench needs:
    {periph: {name: {type, addr, props}}, timer_af: {(port, pin, af): (timer, channel)}}."""
    folder = folder or renode_platform_dir()
    info = {"periph": {}, "timer_af": {}}

    def read(path: Path, seen: set):
        if path in seen or not path.is_file():
            return
        seen.add(path)
        cur = None
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r'^using\s+"(.+)"', line)
            if m:
                inc = m.group(1)
                read((path.parent / inc).resolve() if inc.startswith(".") else folder.parent.parent / inc, seen)
                continue
            m = _PERIPH.match(line)
            if m:
                cur = m.group(1)
                info["periph"][cur] = {"type": m.group(2), "addr": int(m.group(3), 0), "props": {}}
                continue
            m = _EXTEND.match(line)
            if m:
                cur = m.group(1)
                continue
            if not line.strip() or not line[:1].isspace():
                cur = None if line.strip() else cur
                continue
            if cur is None:
                continue
            m = _CONN.match(line)
            if m and cur.startswith("timer"):
                for port, pin, af in _AF.findall(m.group(2)):
                    info["timer_af"][(port, int(pin), int(af))] = (cur, int(m.group(1)))
                continue
            m = _PROP.match(line)
            if m and cur in info["periph"]:
                info["periph"][cur]["props"][m.group(1)] = m.group(2)
    read(folder / f"{cpu}.repl", set())
    return info


# ----------------------------------------------------------------------------- the board, as a bench sees it
def _float(v, default):
    try:
        return float(str(v).strip().rstrip("fF"))
    except (TypeError, ValueError):
        return default


def _passive(ref: str) -> bool:
    return _head(ref) in PASSIVE_HEADS or ref.startswith("#")


def _far_parts(S: _Sch, net: str, num) -> list:
    """Parts on a pin's net (and beyond a series resistor) other than the MCU, passives first out."""
    seen, out = set(), []
    for n, _ in S.through_r(net):
        for r, p in S.nets.get(n, []):
            if r == S.mcu or r in seen or _passive(r):
                continue
            seen.add(r)
            out.append((r, p))
    return out


def _external_pull(S: _Sch, net: str):
    """'up' / 'down' when a resistor ties the net to a rail / to ground, else None."""
    from .firmware import _ground
    for r, _ in S.nets.get(net, []):
        ns = S.two_pin(r)
        if _head(r) != "R" or not ns or net not in ns:
            continue
        other = ns[1] if ns[0] == net else ns[0]
        if _ground(other):
            return "down"
        if S.supply(other):
            return "up"
    return None


def _led_colour(info: dict) -> str:
    text = f"{info.get('value', '')} {info.get('lib', '')}".lower()
    return next((c for c in LED_COLOURS if c in text), "red")


def _is_led(ref: str, info: dict) -> bool:
    return "LED" in str(info.get("lib", "")).upper() or _head(ref).startswith("LED")


def _rail_leds(S: _Sch, gpio_leds: set) -> list:
    """LEDs wired from a supply rail to ground (through resistors): lit whenever the board has power."""
    from .firmware import _ground
    out = []
    for ref, info in S.parts.items():
        if ref in gpio_leds or not _is_led(ref, info):
            continue
        pins = info.get("pins", {})
        if len(pins) != 2:
            continue
        a = next((d.get("net", "").lstrip("/") for d in pins.values() if d.get("name", "").upper() == "A"), None)
        k = next((d.get("net", "").lstrip("/") for d in pins.values() if d.get("name", "").upper() == "K"), None)
        if a is None or k is None:
            continue

        def ends(net, want_ground):
            nets = [net] + [S.two_pin(r)[1] if S.two_pin(r)[0] == net else S.two_pin(r)[0]
                            for r, _ in S.nets.get(net, []) if _head(r) == "R" and S.two_pin(r)]
            return any(_ground(n) if want_ground else (S.supply(n) and not _ground(n)) for n in nets)
        if ends(a, False) and ends(k, True):
            out.append({"ref": ref, "colour": _led_colour(info), "value": info.get("value", "")})
    return out


def _switched_loads(S: _Sch, pin: str, net: str) -> list:
    """Loads a transistor switches from this pin: pin -> (series R) -> gate/base of Q -> its drain or
    collector net -> the motor / buzzer / relay on it."""
    out = []
    for n, _ in S.through_r(net):
        for q, p in S.nets.get(n, []):
            if not _head(q).startswith("Q"):
                continue
            pins = S.parts[q].get("pins", {})
            if pins.get(p, {}).get("name", "").upper() not in ("G", "B"):
                continue
            for qp, d in pins.items():
                if d.get("name", "").upper() not in ("D", "C"):
                    continue
                dnet = d.get("net", "").lstrip("/")
                for r, _ in S.nets.get(dnet, []):
                    if r == q or _passive(r):
                        continue
                    info = S.parts.get(r, {})
                    head = _head(r)
                    kind = "led" if _is_led(r, info) else SWITCHED_LOAD_HEADS.get(head)
                    if kind is None and head in CONNECTOR_PREFIXES:
                        kind = "connector"
                    if kind is None:
                        continue
                    out.append({"ref": r, "kind": kind, "value": info.get("value", ""), "via": q, "pin": pin})
    return out


def plan_bench(schematic: str, out_dir: str, firmware: str | None = None, mcu: str | None = None) -> dict:
    """The bench's view of a board: its Renode machine (written to out_dir) and every input and
    output the bench offers. No Renode needed."""
    S = _Sch(schematic, mcu)
    fw = read_firmware(firmware) if firmware else {"mcu": None, "pins": {}}
    ex = export_renode(schematic, out_dir, firmware, None, mcu)
    info = repl_info(ex["cpu"])
    periph = info["periph"]
    gpio_layout = None
    ports = {}
    for name, d in periph.items():
        if name.startswith("gpioPort"):
            ports[name] = d["addr"]
            gpio_layout = "f1" if "F1" in d["type"] else ("v2" if "STM32" in d["type"] else gpio_layout)
    adcs = [n for n, d in periph.items() if d["type"].startswith("Analog.") and "ADC" in d["type"].upper()]
    adc = adcs[0] if adcs else None
    vref = _float(periph.get(adc, {}).get("props", {}).get("referenceVoltage"), 3.3) if adc else 3.3
    board = board_plan(S, fw, ex["leds"], ex["buttons"], _renode_port, lambda pin: (
        STM32_ADC_CH.get(pin) if ex["cpu"] in ADC_TABLE_CPUS else None) if adc else None, bool(adc))

    has_usb_model = any("USB" in d["type"].upper() for d in periph.values())
    not_simulated = list(ex["not_modelled"])
    if board["usb_parts"] and not has_usb_model and not ex["usb"]:
        not_simulated.append(NOT_SIMULATED_USB + f" ({', '.join(board['usb_parts'])})")
    uarts = sorted(n for n, d in periph.items() if d["type"].startswith("UART."))
    return {"schematic": str(schematic), "cpu": ex["cpu"], "mcu": S.mcu, "mcu_part": S.part_names[0],
            "repl": ex["repl"], "includes": ex["includes"], "usb": ex["usb"], "gpio_layout": gpio_layout,
            "ports": ports, "adc": adc, "vref": vref,
            "timers": {n: d["addr"] for n, d in periph.items() if n.startswith("timer") and "Timer" in d["type"]},
            "timer_af": {f"{k[0]}#{k[1]}@{k[2]}": list(v) for k, v in info["timer_af"].items()},
            "uarts": uarts + ([ex["usb"]] if ex["usb"] else []),
            "firmware_uarts": ex["uarts"] + ([ex["usb"]] if ex["uarts"] and ex["usb"] else []),
            "not_simulated": not_simulated, **board}


def board_plan(S: _Sch, fw: dict, ex_leds: dict, ex_buttons: dict, place, adc_channel, has_adc: bool) -> dict:
    """The MCU's wired pins and what the board has on them, whichever simulator runs the firmware.
    ex_leds, ex_buttons: as _leds_buttons gives them; place(pin) -> (port, line) or None for a pin the
    simulator hasn't got; adc_channel(pin) -> the chip's ADC channel or None."""
    button_pins = {d["pin"]: ref for ref, d in ex_buttons.items()}
    led_pins = {d["pin"]: ref for ref, d in ex_leds.items()}

    pins = {}
    for pin, (num, net) in sorted(S.gpio.items()):
        if not S.wired(net, num) or place(pin) is None:
            continue
        port, line = place(pin)
        f = fw["pins"].get(pin, {})
        function = str(f.get("function") or "")
        m = re.search(r"ADC\d*_IN(\d+)", function, re.I)
        ch = int(m.group(1)) if m else adc_channel(pin)
        m = re.search(r"TIM(\d+)_CH(\d+)", function, re.I)
        timer = (f"timer{m.group(1)}", int(m.group(2)) - 1) if m else None
        far = _far_parts(S, net, num)
        pins[pin] = {"pin": pin, "net": net, "port": port, "line": line, "function": function or None,
                     "label": f.get("label"), "button": button_pins.get(pin), "led": led_pins.get(pin),
                     "adc_channel": ch if has_adc else None, "timer": timer,
                     "pull_external": _external_pull(S, net), "parts": [r for r, _ in far],
                     "usb": bool(USB_PIN_FUNCTION.search(function) or USB_PIN_FUNCTION.search(net))}
    buttons = [{"id": ref, "ref": ref, "pin": d["pin"], "net": pins.get(d["pin"], {}).get("net"),
                "label": S.parts[ref].get("value", ""), "pressed_level": d["pressed"],
                "path": f"sysbus.{place(d['pin'])[0]}.{_ident(ref)}"} for ref, d in sorted(ex_buttons.items())]
    leds = [{"id": ref, "ref": ref, "pin": d["pin"], "active": d["active"], "colour": _led_colour(S.parts[ref]),
             "value": S.parts[ref].get("value", ""), "path": f"sysbus.{place(d['pin'])[0]}.{_ident(ref)}"}
            for ref, d in sorted(ex_leds.items())]
    rail_leds = _rail_leds(S, set(ex_leds))
    loads = [ld for pin, p in pins.items() for ld in _switched_loads(S, pin, p["net"])]

    # analog: ADC pins grouped by the part they read; a group of two is a stick, its digital pin its push
    analog, groups = [], {}
    for pin, p in pins.items():
        if p["adc_channel"] is None or p["button"] or p["led"] or p["usb"] or p["timer"]:
            continue
        if fw["pins"] and not re.search(r"ADC", p["function"] or "", re.I):
            continue                    # a pin file says what each pin is: only its ADC pins get a voltage
        if not fw["pins"] and DIGITAL_NET.search(p["net"]):
            continue                    # no pin file: a net named as a switch, PWM, bus or LED line is digital
        owner = p["parts"][0] if p["parts"] else None
        analog.append({"id": p["net"], "pin": pin, "net": p["net"], "channel": p["adc_channel"], "part": owner})
        if owner:
            groups.setdefault(owner, []).append(p["net"])
    analog_pins = {a["pin"] for a in analog}
    # digital pins the user may hold: every wired pin that is not a button, LED or analog input
    digital = [{"id": p["net"], "pin": pin, "net": p["net"], "parts": p["parts"], "pull_external": p["pull_external"]}
               for pin, p in pins.items() if not p["button"] and not p["led"] and pin not in analog_pins]
    sticks = []
    for part, nets in sorted(groups.items()):
        if len(nets) != 2:
            continue
        nets = sorted(nets, key=lambda n: (not re.search(r"X", n, re.I), n))
        # its push: a button export_renode made for the stick itself, else a pin wired to the part
        press = next((b["net"] for b in buttons if b["ref"] == part), None) or \
            next((d["net"] for d in digital if part in d["parts"]), None)
        sticks.append({"part": part, "x": nets[0], "y": nets[1], "press": press,
                       "value": S.parts[part].get("value", "")})

    usb_parts = sorted({r for p in pins.values() if p["usb"] for r in p["parts"]} |
                       {r for r, i in S.parts.items() if _head(r) in CONNECTOR_PREFIXES
                        and "USB" in f"{i.get('lib', '')} {i.get('value', '')}".upper()})
    return {"pins": pins, "buttons": buttons, "leds": leds, "rail_leds": rail_leds, "loads": loads,
            "analog": analog, "sticks": sticks, "digital": digital, "usb_parts": usb_parts}


class RenodeError(RuntimeError):
    pass


class Renode:
    """A Renode process driven through its monitor on stdin / stdout, one command at a time."""

    def __init__(self, exe: Path | None = None, log: Path | None = None):
        exe = Path(exe or renode_exe())
        self._log = open(log, "ab") if log else None
        # its own hidden console on Windows, as app.cli: no window for the session, no shared Ctrl+C
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.p = subprocess.Popen([str(exe), *RENODE_ARGS], cwd=exe.parent, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0, creationflags=flags)
        self._buf = b""
        self.logged: list = []          # the errors Renode logged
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
                self.logged += [m[2].decode("utf-8", errors="replace") for m in LOG_LINE.finditer(self._buf) if m[1] == b"ERROR"]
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

    def cmd(self, line: str, limit: float = COMMAND_S, check: bool = True) -> str:
        """Run one monitor command; returns its output (the echoed command removed)."""
        if "\n" in line:
            raise ValueError("one line per monitor command")
        with self._lock:
            if self.p.poll() is not None:
                raise RenodeError("Renode is not running")
            try:
                self.p.stdin.write((line + "\n").encode("utf-8"))
                self.p.stdin.flush()
                out = self._read_prompt(limit)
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

    def py(self, code: str, limit: float = COMMAND_S) -> str:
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


class Bench:
    """One board, its firmware and a Renode machine kept running.

    What is Renode's own is in the methods from _make_plan to _set_speed; bench_worker.WorkerBench
    replaces those for the chips other simulators run. make_bench picks the class."""
    uart_keep, led_keep = UART_KEEP, LED_EVENTS_KEEP

    def __init__(self, schematic: str, elf: str, firmware: str | None = None, pcb: str | None = None,
                 mcu: str | None = None, mips: float = DEFAULT_MIPS, work_dir: str | None = None):
        if not Path(elf).is_file():
            raise FileNotFoundError(f"No firmware ELF at {elf}")
        if not MIN_MIPS <= mips <= MAX_MIPS:
            raise ValueError(f"mips must be in [{MIN_MIPS}, {MAX_MIPS}]")
        self.schematic, self.elf, self.firmware, self.mcu = str(schematic), str(elf), firmware, mcu
        self.pcb = pcb
        self.mips = float(mips)
        self._own_dir = not work_dir
        self.dir = Path(work_dir or tempfile.mkdtemp(prefix="boardman-bench-"))
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            self.plan = self._make_plan()
            self._planned = len(self.plan["not_simulated"])        # what comes after these was noticed while running
        except BaseException:
            self._remove_dir()
            raise
        self._lock = threading.RLock()
        self._waiting, self._wlock = 0, threading.Lock()
        self._renode: Renode | None = None
        self._running = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.speed = 1.0                # free run: virtual seconds per wall second (0 = as fast as it goes)
        self.errors: list = []
        self._closed = False
        self._ulock = threading.Lock()  # serial text and its counts change together
        self._reset_inputs()
        self.uart_text = {u: "" for u in self.plan["uarts"]}
        self.uart_total = {u: 0 for u in self.plan["uarts"]}       # characters ever received (never reset)
        try:
            self._boot()
        except BaseException:
            self._remove_dir()
            raise

    def _remove_dir(self):
        if self._own_dir:
            import shutil
            shutil.rmtree(self.dir, ignore_errors=True)

    def _make_plan(self) -> dict:
        plan = plan_bench(self.schematic, str(self.dir), self.firmware, self.mcu)
        used = {q["port"] for q in plan["pins"].values()}
        if not plan["gpio_layout"] or not used or not used <= set(plan["ports"]):
            raise ValueError(f"the bench reads STM32 GPIO registers, and {plan['cpu']} "
                             f"({plan['mcu_part']}) isn't one it can read yet; run_firmware still runs it")
        return plan

    # -- inputs and their defaults
    def _reset_inputs(self):
        self.pressed = {b["id"]: False for b in self.plan["buttons"]}
        self.held = {}                  # pin -> True / False: held by the user (else follows the pulls)
        self.volts = {a["pin"]: round(self.plan["vref"] / 2, 4) for a in self.plan["analog"]}
        self.usbip_port = None
        self._applied_pin: dict = {}
        self._applied_volts: dict = {}
        self._applied_hooks: dict = {}
        self.led_events: list = []
        self.usb_total = 0
        self.usb = Summary()
        self.usb_events: list = []      # the last of what the simulated USB host saw since the board started
        self.last: dict = {"t": 0.0}
        self.regs: dict = {}
        self.t = 0.0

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

    def _boot(self):
        with self._lock:
            self._halt()
            self._addr_list()
            self._renode = Renode(log=self.dir / "renode.log")
            try:
                self._load()
            except BaseException:
                self._renode.close()
                self._renode = None
                raise

    def _halt(self):
        if self._renode:
            self._renode.close()
            self._renode = None

    def _load(self):
            r = self._renode
            r.cmd("logLevel 3")
            name = re.sub(r"\W", "_", Path(self.schematic).stem) or "board"
            for c in self.plan["includes"]:
                r.cmd(f"include {_mon_path(c)}", RENODE_START_S)
            r.cmd(f'mach create "{name}"', RENODE_START_S)
            r.cmd(f"machine LoadPlatformDescription {_mon_path(self.plan['repl'])}", RENODE_START_S)
            r.cmd(f"sysbus LoadELF {_mon_path(self.elf)}", RENODE_START_S)
            r.cmd(f"cpu PerformanceInMips {int(self.mips)}")
            r.cmd("emulation SetGlobalAdvanceImmediately true")
            setup = self.dir / "bench_setup.py"
            leds = [(d["id"], d["path"]) for d in self.plan["leds"]]
            setup.write_text(f"LEDS = {leds!r}\nADDRS = {self._addrs!r}\nUSB = {self.plan['usb']!r}\n" + _SETUP_PY, encoding="utf-8")
            codes = [ord(c) for c in str(setup.resolve())]     # any path: quotes, spaces, non-ASCII
            r.py(f"execfile(''.join(map(unichr, {codes})))")
            self._apply(force=True)
            self._read()

    # -- one step
    def _apply(self, force: bool = False):
        """Push the inputs that changed into Renode: buttons, held / pulled pins, ADC voltages."""
        r, p = self._renode, self.plan
        calls = []
        for b in p["buttons"]:
            want = self.pressed[b["id"]]
            if force or self._applied_pin.get(b["id"]) != want:
                calls.append(f"_btn('{b['path']}', {want})")
                self._applied_pin[b["id"]] = want
        for d in p["digital"]:
            pin = p["pins"][d["pin"]]
            level = self.held.get(d["pin"], False)      # let go: low under the pull, which the hook applies
            if force or self._applied_pin.get(d["pin"]) != level:
                calls.append(f"_pin('{pin['port']}', {pin['line']}, {level})")
                self._applied_pin[d["pin"]] = level
        hooks = self._pull_hooks()
        if force or hooks != self._applied_hooks:
            calls += [f"sysbus SetHookAfterPeripheralRead sysbus.{port} \"{script}\"" for port, script in hooks.items()
                      if force or self._applied_hooks.get(port) != script]
            self._applied_hooks = hooks
        if p["adc"]:
            for a in p["analog"]:
                v = self.volts[a["pin"]]
                if force or self._applied_volts.get(a["pin"]) != v:
                    calls.append(f"sysbus.{p['adc']} SetVoltage {int(round(v * 1e6))} {a['channel']}")
                    self._applied_volts[a["pin"]] = v
        for c in calls:
            try:
                r.cmd(c) if c.startswith("sysbus") else r.py(c)
            except RenodeError as e:
                self._error(str(e))

    def _pull_hooks(self) -> dict:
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
            if d["pin"] not in self.held:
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

    def _error(self, msg: str):
        if msg not in self.errors:
            self.errors.append(msg)
            del self.errors[:-20]

    def _read(self):
        out = self._renode.py("_snap()")
        line = next((ln for ln in out.splitlines() if ln.startswith("SNAP")), None)
        if line is None:
            raise RenodeError(f"no snapshot from Renode: {out[-500:]}")
        s = json.loads(line[4:])
        for msg in self._renode.logged:
            self._error(f"Renode: {msg}")
        self._renode.logged.clear()
        self.t = float(s["t"])
        regs: dict = {}
        for (owner, name), v in zip(self._reg_index, s["regs"]):
            regs.setdefault(owner, {})[name] = v
        for name, codes in s["uart"].items():
            self._uart_add(name, bytes(codes).decode("utf-8", errors="replace").replace("\r", ""))
        for e in s["ev"]:
            t, ref, on = e.split()
            self.led_events.append({"t": float(t), "led": ref, "on": on == "1"})
        del self.led_events[:-self.led_keep]
        self.usb_total += len(s["usb"])
        self.usb_events += s["usb"]
        del self.usb_events[:-USB_EVENTS_KEEP]
        for e in self.usb.add(s["usb"]):
            self._error(f"USB: {e['why']}")
        notes = self.plan["not_simulated"]
        notes += [n for n in (f"USB: {w}" for w in self.usb.out["not_simulated"]) if n not in notes]
        self.regs = regs                # the raw registers read this step (timers, ports), for co-simulation
        self.last = self._decode(regs, s["leds"])

    def _advance(self, seconds: float):
        if self._renode is None:
            raise RenodeError("the board isn't running (its last start failed); restart it")
        self._apply()
        self._renode.cmd(f'emulation RunFor "{seconds:.6f}"', COMMAND_S + 30 * seconds)
        self._read()

    def _poke(self, address: int, data: bytes):
        for i, b in enumerate(data):
            self._renode.cmd(f"sysbus WriteByte {address + i:#x} {b}")

    def _type(self, uart: str, codes: list):
        for i in range(0, len(codes), 64):
            self._renode.py(f"_uin('{uart}', {codes[i:i + 64]!r})")

    def _set_speed(self, mips: float):
        self._renode.cmd(f"cpu PerformanceInMips {int(mips)}")

    def systick_load(self) -> int | None:
        """SysTick's reload value, when the chip has one the firmware set."""
        try:
            out = self._renode.cmd("sysbus ReadDoubleWord 0xE000E014")
            return int(re.findall(r"0x[0-9A-Fa-f]+|\d+", out)[-1], 0) or None
        except (RenodeError, IndexError, ValueError):
            return None

    def _uart_add(self, name: str, text: str):
        with self._ulock:
            if name not in self.uart_text:
                self.uart_text[name], self.uart_total[name] = "", 0
            self.uart_text[name] = (self.uart_text[name] + text)[-self.uart_keep:]
            self.uart_total[name] += len(text)

    def uart_since(self, cursors: dict) -> tuple[dict, dict]:
        """Serial text after each cursor (characters received so far, as a previous call returned),
        and the new cursors, from one consistent read."""
        with self._ulock:
            out = {}
            for u, total in self.uart_total.items():
                n = total - min(max(int(cursors.get(u, 0)), 0), total)
                if n > 0:
                    out[u] = self.uart_text[u][-n:]
            return out, dict(self.uart_total)

    def _decode(self, regs: dict, led_states: list) -> dict:
        p = self.plan
        pins = {}
        for pin, q in p["pins"].items():
            d = decode_pin(p["gpio_layout"] or "v2", regs.get(q["port"], {}), q["line"]) if q["port"] in regs else {}
            d.update(net=q["net"])
            timer = q["timer"]
            if timer is None and d.get("mode") == "af" and d.get("af") is not None:
                t = p["timer_af"].get(f"{q['port']}#{q['line']}@{d['af']}")
                timer = tuple(t) if t else None
            if d.get("mode") == "af" and timer and timer[0] in regs:
                d["timer"] = f"{timer[0]} ch{timer[1] + 1}"
                d["duty"] = timer_duty(regs[timer[0]], timer[1])
            if pin in self.held:
                d["held"] = "high" if self.held[pin] else "low"
            if pin in self.volts and d.get("mode") == "analog":
                d["volts"] = self.volts[pin]
            pins[pin] = d
        return self._board_state(pins, led_states)

    def _board_state(self, pins: dict, led_states: list) -> dict:
        p = self.plan
        leds = {}
        for led, on in zip(p["leds"], led_states):
            leds[led["id"]] = {"on": bool(on), "colour": led["colour"], "pin": led["pin"]}
        for led in p["rail_leds"]:
            leds[led["ref"]] = {"on": True, "colour": led["colour"], "pin": None, "rail": True}
        loads = {}
        for ld in p["loads"]:
            q = pins.get(ld["pin"], {})
            if q.get("mode") in ("out", "af") and q.get("duty") is not None:
                drive = q["duty"]
            elif q.get("mode") == "out":
                drive = float(q.get("level", 0))
            else:
                drive = 0.0
            loads[ld["ref"]] = {"kind": ld["kind"], "drive": round(drive, 4), "pin": ld["pin"], "via": ld["via"]}
        buttons = {b["id"]: {"pressed": self.pressed[b["id"]], "pin": b["pin"],
                             "level": pins.get(b["pin"], {}).get("level")} for b in p["buttons"]}
        return {"t": round(self.t, 6), "pins": pins, "leds": leds, "loads": loads, "buttons": buttons,
                "analog": {a["net"]: self.volts[a["pin"]] for a in p["analog"]},
                "noticed": list(p["not_simulated"][self._planned:])}

    @contextlib.contextmanager
    def _turn(self, closing: bool = False):
        """The machine, taken ahead of the free run (it would otherwise take the lock straight back)."""
        with self._wlock:
            self._waiting += 1
        try:
            self._lock.acquire()
        finally:
            with self._wlock:
                self._waiting -= 1
        if self._closed and not closing:
            self._lock.release()
            raise RuntimeError("this bench is closed")
        try:
            yield
        finally:
            self._lock.release()

    def _step(self, seconds: float):
        with self._lock:
            self._advance(seconds)

    # -- public
    def run(self, seconds: float) -> dict:
        """Advance virtual time by `seconds` (also while free-running: waits for it)."""
        if not 0 < seconds <= MAX_STEP_S:
            raise ValueError(f"seconds must be in (0, {MAX_STEP_S}]")
        if self._running.is_set():
            end = self.t + seconds
            deadline = time.monotonic() + COMMAND_S + 30 * seconds
            while self.t < end - 1e-9 and time.monotonic() < deadline and self._running.is_set():
                time.sleep(0.02)
            if self.t >= end - 1e-9 or not self._running.is_set():
                return self.state()
        left = seconds
        while left > 1e-9:
            dt = min(left, STEP_MAX_S)
            self._step(dt)
            left -= dt
        return self.state()

    def state(self) -> dict:
        # no lock: `last` is replaced whole after each step, so the page never waits on a running step
        s = dict(self.last)
        with self._ulock:
            totals = dict(self.uart_total)
        if self.plan["usb"]:
            u = self.usb.out
            s["usb"] = {**{k: u[k] for k in ("configured", "device")},
                        "interfaces": list(u["interfaces"]), "errors": list(u["errors"]),
                        "report": next(iter(u["reports"][-1:]), None)}
        s.update(running=self._running.is_set(), speed=self.speed, mips=self.mips, errors=list(self.errors),
                 uart_total=totals, closed=self._closed)
        return s

    def _find(self, name: str, kinds=("button", "analog", "digital")):
        """A button by ref or net, an analog input or a pin by net or pin name."""
        p = self.plan
        key = str(name).strip()
        pn = pin_name(key) or key
        if "button" in kinds:
            for b in p["buttons"]:
                if key in (b["id"], b["net"], b["pin"]) or key.upper() == str(b["label"]).upper():
                    return "button", b
        if "analog" in kinds:
            for a in p["analog"]:
                if key in (a["id"], a["net"]) or pn == a["pin"]:
                    return "analog", a
        if "digital" in kinds:
            for d in p["digital"]:
                if key in (d["id"], d["net"]) or pn == d["pin"]:
                    return "digital", d
        known = ([b["id"] for b in p["buttons"]] + [a["net"] for a in p["analog"]] + [d["net"] for d in p["digital"]])
        raise KeyError(f"{name!r} is not an input of this board; inputs: {', '.join(known)}")

    def press(self, name: str, pressed: bool = True):
        """A button, or a pin wired to a switch the schematic doesn't draw as one (a stick's push):
        pressing it pulls the pin the other way from its pull (to ground for a pull-up)."""
        kind, b = self._find(name, ("button", "digital"))
        with self._turn():
            if kind == "button":
                self.pressed[b["id"]] = bool(pressed)
            elif pressed:
                pull = self.last.get("pins", {}).get(b["pin"], {}).get("pull") or b["pull_external"] or "up"
                self.held[b["pin"]] = pull != "up"
            else:
                self.held.pop(b["pin"], None)

    def set(self, name: str, value):
        """An analog input to `value` volts, or a pin to 'high' / 'low' / 'auto' (follow the pulls),
        or a button to pressed (True) / released (False)."""
        kind, d = self._find(name)
        with self._turn():
            if kind == "button":
                self.pressed[d["id"]] = _truthy(value)
            elif kind == "analog":
                v = float(value)
                if not 0 <= v <= self.plan["vref"] + 1e-9:
                    raise ValueError(f"{d['net']}: {v} V is outside 0..{self.plan['vref']} V (the ADC's reference)")
                self.volts[d["pin"]] = round(v, 4)
            else:
                s = str(value).lower()
                if s in ("auto", "none", "release", "pull"):
                    self.held.pop(d["pin"], None)
                elif s in ("1", "high", "true", "h", "on"):
                    self.held[d["pin"]] = True
                elif s in ("0", "low", "false", "l", "off"):
                    self.held[d["pin"]] = False
                else:
                    raise ValueError(f"{d['net']}: give high, low or auto, not {value!r}")

    def write_memory(self, address: int, data: bytes):
        """Write bytes into the machine's memory (what a host would have sent, for example: the
        co-simulation sets output-report variables this way on a chip whose USB isn't simulated)."""
        if not 0 <= int(address) < 1 << 32 or not 0 < len(data) <= 64:
            raise ValueError("address must be 32-bit and data 1..64 bytes")
        with self._turn():
            self._poke(int(address), bytes(data))

    def usb_report(self, data):
        """A HID output report from the simulated USB host: bytes, byte values or a hex string, with the
        report ID first if the device uses IDs."""
        if not self.plan["usb"]:
            raise KeyError("this board's machine has no simulated USB host")
        if self.usbip_port:
            raise ValueError("the USB device is handed to a USB/IP client: its own host sends the reports")
        report = output_report(data)
        with self._turn():
            self._renode.cmd(f"sysbus.{self.plan['usb']} SendReport \"{report}\"")

    def usbip(self, port: int = 0) -> int:
        """Hand the USB device to a real Linux PC in place of the simulated host: a USB/IP server on this machine's
        127.0.0.1 only. Returns its port; there, `usbip attach -r 127.0.0.1 -b 1-1` (standard port 3240) plugs it in."""
        if not self.plan["usb"]:
            raise KeyError("this board's machine has no simulated USB")
        with self._turn():
            self._renode.cmd(f"sysbus.{self.plan['usb']} Paused true")
            out = self._renode.cmd(f"sysbus.{USBIP} Listen {int(port)}")
            self.usbip_port = int(out.strip().split()[-1], 0)
        return self.usbip_port

    def usbip_status(self) -> str:
        with self._turn():
            return self._renode.cmd(f"sysbus.{USBIP} Status").strip()

    def uart_write(self, uart: str, text: str):
        if uart not in self.plan["uarts"]:
            raise KeyError(f"no UART {uart!r}; this chip has {', '.join(self.plan['uarts'])}")
        codes = list(text.encode("utf-8"))
        with self._turn():
            self._type(uart, codes)

    def set_mips(self, mips: float):
        if not MIN_MIPS <= mips <= MAX_MIPS:
            raise ValueError(f"mips must be in [{MIN_MIPS}, {MAX_MIPS}]")
        with self._turn():
            self._set_speed(mips)
            self.mips = float(mips)

    def restart(self):
        """Power-cycle: a fresh machine with the firmware ELF as it is on disk now (reload after a rebuild)."""
        was = self._running.is_set()
        self.pause()
        with self._turn():
            pressed, held, volts, last = dict(self.pressed), dict(self.held), dict(self.volts), self.last
            self._reset_inputs()
            self.last = dict(last, t=0.0)   # the page keeps showing the board while it boots
            for u in self.plan["firmware_uarts"] or self.uart_text:
                self._uart_add(u, "\n--- board restarted ---\n")
            self.pressed.update(pressed)
            self.held.update(held)
            self.volts.update(volts)
            self.errors = []
            self._boot()
        if was and not self._closed:
            self.resume()

    def _loop(self):
        wall0, virt0 = time.monotonic(), self.t
        while not self._stop.is_set():
            if not self._running.is_set():
                self._running.wait(0.2)
                wall0, virt0 = time.monotonic(), self.t
                continue
            while self._waiting and not self._stop.is_set():
                time.sleep(0.001)       # let a press, a set or a restart in first
            try:
                self._step(SLICE_S)
            except Exception as e:      # noqa: BLE001  (shown on the page, the loop stops)
                self._error(f"run stopped: {e}")
                self._running.clear()
                continue
            if self.speed > 0:
                ahead = (self.t - virt0) / self.speed - (time.monotonic() - wall0)
                if ahead > 0:
                    time.sleep(min(ahead, 0.5))
                elif ahead < -0.25:     # running behind: don't try to catch up a backlog
                    wall0, virt0 = time.monotonic(), self.t

    def resume(self):
        if self._closed:
            raise RuntimeError("this bench is closed")
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="bench-run", daemon=True)
            self._thread.start()
        self._running.set()

    def pause(self):
        self._running.clear()
        with self._turn(closing=True):    # wait for the step in flight
            pass

    def close(self):
        with self._turn(closing=True):    # after a restart in flight, which may resume the run
            self._closed = True
        self._stop.set()
        self._running.clear()
        if self._thread:
            self._thread.join(5)
        with self._turn(closing=True):
            self._halt()
        self._remove_dir()


def make_bench(schematic: str, elf: str, firmware: str | None = None, pcb: str | None = None,
               mcu: str | None = None, mips: float = DEFAULT_MIPS, work_dir: str | None = None) -> Bench:
    """A running bench on the simulator that has the board's chip."""
    from .bench_worker import WorkerBench
    S = _Sch(schematic, mcu)
    cls = WorkerBench if any(chip_for(n) for n in S.part_names) else Bench
    return cls(schematic, elf, firmware, pcb, mcu, mips, work_dir)


def _truthy(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "pressed", "press", "down", "on")
    return bool(v)


# ----------------------------------------------------------------------------- tools
def _find_files(path: str, elf: str | None, firmware: str | None, pcb: str | None):
    """A board folder or .kicad_sch -> (schematic, pcb); a pins.json beside the ELF's folder is taken."""
    p = Path(path)
    if p.is_dir():
        sch = sorted(p.glob("*.kicad_sch"))
        roots = [s for s in sch if (p / (s.stem + ".kicad_pro")).is_file()] or sch
        if not roots:
            raise FileNotFoundError(f"no .kicad_sch in {p}")
        p = roots[0]
    if p.suffix != ".kicad_sch" or not p.is_file():
        raise FileNotFoundError(f"no schematic at {path}")
    if pcb is None and p.with_suffix(".kicad_pcb").is_file():
        pcb = str(p.with_suffix(".kicad_pcb"))
    if firmware is None and elf:
        for d in (Path(elf).parent, Path(elf).parent.parent):
            if (d / "pins.json").is_file():
                firmware = str(d / "pins.json")
                break
    return str(p), pcb, firmware


def controls(b: Bench) -> dict:
    p = b.plan
    return {"buttons": [f"{x['id']} ({x['label']}, {x['pin']})" for x in p["buttons"]],
            "analog": [f"{a['net']} ({a['pin']}, 0..{p['vref']} V)" for a in p["analog"]],
            "sticks": [f"{s['part']}: x={s['x']} y={s['y']}" + (f" press={s['press']}" if s["press"] else "")
                       for s in p["sticks"]],
            "pins": [f"{d['net']} ({d['pin']})" for d in p["digital"]],
            "uarts": p["firmware_uarts"] or p["uarts"]}


@mcp.tool()
def bench_open(path: str, elf: str, firmware: str | None = None, pcb: str | None = None, mcu: str | None = None,
               run: bool = True, open_browser: bool = True, port: int = 0, mips: float = DEFAULT_MIPS,
               usbip: int | None = None) -> dict:
    """Start an interactive test bench: the firmware ELF running live in Renode on this board, and a
    page (url) that draws the board with its controls on the parts: press buttons, move a stick or set
    an ADC voltage, hold a pin high or low, type into a UART; watch LEDs, PWM, motors and serial output.
    path: the board folder or its .kicad_sch; firmware: its pin file (default pins.json beside the ELF).
    usbip: a port (0: a free one, 3240 is the standard) that offers the board's USB device to this Linux PC in
    place of the simulated host: `usbip attach -r 127.0.0.1 -b 1-1` plugs it in, the PC's own drivers take it.
    Returns id (for bench / bench_close), url, the controls and what the simulator can't show."""
    sch, pcb, firmware = _find_files(path, elf, firmware, pcb)
    b = make_bench(sch, elf, firmware, pcb, mcu, mips)
    bid = f"b{next(_IDS)}"
    _BENCHES[bid] = b
    from .bench_web import serve
    try:
        url = serve(b, port=port)
        if usbip is not None:
            b.usbip(usbip)
    except Exception:
        b.close()
        _BENCHES.pop(bid, None)
        raise
    if run:
        b.resume()
    if open_browser:
        _open_browser(url)
    return {"id": bid, "url": url, "mcu": f"{b.plan['mcu']} ({b.plan['mcu_part']})", "controls": controls(b),
            "outputs": {"leds": [d["id"] for d in b.plan["leds"]] + [d["ref"] for d in b.plan["rail_leds"]],
                        "loads": [f"{d['ref']} ({d['kind']}, from {d['pin']} via {d['via']})" for d in b.plan["loads"]],
                        "uarts": b.plan["firmware_uarts"] or b.plan["uarts"]},
            "not_simulated": b.plan["not_simulated"], "running": run, "dir": str(b.dir),
            **({"usbip_port": b.usbip_port} if b.usbip_port else {})}


def _open_browser(url: str):
    """Open the page in the user's browser, in a child process whose output goes nowhere: a browser
    started from here would otherwise print into the MCP server's stdout, which is the protocol."""
    import sys
    try:
        subprocess.Popen([sys.executable, "-c", "import sys, webbrowser; webbrowser.open(sys.argv[1])", url],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:                     # no browser to open: the url is returned
        pass


def _bench(bid: str) -> Bench:
    if bid not in _BENCHES:
        raise KeyError(f"no open bench {bid!r}; open: {', '.join(_BENCHES) or 'none'}")
    return _BENCHES[bid]


@mcp.tool()
def bench(id: str, press: list[str] | None = None, release: list[str] | None = None, set: dict | None = None,
          uart: dict | None = None, usb: str | None = None, run_s: float | None = None, pause: bool | None = None,
          restart: bool = False) -> dict:
    """Drive an open bench and read it back. press / release: buttons (ref, net or label: 'SW5', 'A') or
    switch pins; set: {input: value}, an analog net to volts, a pin to 'high' / 'low' / 'auto', a
    button to true / false; uart: {name: text} typed into a UART; usb: a HID output report from
    the simulated USB host, as hex bytes ('80'), on a chip that has one; run_s: virtual seconds to run first
    (also while it free-runs); pause: true stops the free run (the page's Run), false starts it;
    restart: power-cycle the board first, loading the ELF again (after a rebuild), inputs kept.
    Returns the board's state: pins (mode, level, pull, PWM duty), leds, loads, buttons, analog, usb
    (configured, device, the last report), noticed (what the firmware used since the bench opened that isn't
    simulated), and the UART output since the last bench call."""
    b = _bench(id)
    if restart:
        b.restart()
    for n in press or []:
        b.press(n, True)
    for n in release or []:
        b.press(n, False)
    for k, v in (set or {}).items():
        b.set(k, v)
    for u, text in (uart or {}).items():
        b.uart_write(u, str(text))
    if usb is not None:
        b.usb_report(usb)
    if pause is True:
        b.pause()
    elif pause is False:
        b.resume()
    s = b.run(run_s) if run_s else b.state()
    new, b._tool_cursor = b.uart_since(getattr(b, "_tool_cursor", {}))
    s = dict(s)
    s.pop("uart_total", None)
    s["uart"] = new
    return s


@mcp.tool()
def bench_close(id: str) -> dict:
    """Stop a bench: its Renode and its page."""
    b = _BENCHES.pop(id, None)
    if b is None:
        raise KeyError(f"no open bench {id!r}")
    from .bench_web import stop
    stop(b)
    b.close()
    return {"closed": id}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m kicad_mcp.bench", description=__doc__.split("\n\n")[0])
    ap.add_argument("board", help="board folder or .kicad_sch")
    ap.add_argument("elf", help="firmware .elf")
    ap.add_argument("--firmware", help="pin file (pins.json / .ioc / .overlay); default pins.json beside the ELF")
    ap.add_argument("--pcb", help=".kicad_pcb (default: beside the schematic)")
    ap.add_argument("--mcu", help="the MCU's reference, if it can't be told")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--mips", type=float, default=DEFAULT_MIPS)
    ap.add_argument("--usbip", type=int, metavar="PORT", help="offer the board's USB device to this Linux PC over USB/IP (3240)")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    r = bench_open(a.board, a.elf, a.firmware, a.pcb, a.mcu, True, not a.no_browser, a.port, a.mips, a.usbip)
    print(f"Test bench for {r['mcu']} at {r['url']}  (Ctrl+C to stop)")
    for item in r["not_simulated"]:
        print("not simulated:", item)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        bench_close(r["id"])
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
