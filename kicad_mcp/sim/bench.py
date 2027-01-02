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
import re
import tempfile
import threading
import time
from pathlib import Path

from . import chip_platforms, renode_chip
from .backend import Backend, Snapshot
from .backend_renode import COMMAND_S, Renode, RenodeBackend, RenodeError, decode_pin, timer_duty, timer_hz  # noqa: F401  (used from here too)
from .fwsim import chip_for
from .peers import Peer
from .usb_overlay import Summary, output_report
from .firmware import (CONNECTOR_PREFIXES, _head, _ident, _renode_port, _Sch, export_renode, p_channel,
                       pin_name, read_firmware, renode_root)

STEP_MAX_S = 0.05              # run(seconds) steps at most this long, so inputs and pulls apply in time
SLICE_S = 0.02                  # virtual seconds per step of the run loop (inputs apply between steps)
DEFAULT_MIPS = 10               # Renode instructions per virtual microsecond: low runs near real time
MIN_MIPS, MAX_MIPS = 1, 1000
MAX_STEP_S = 600.0              # longest single run(seconds) call
UART_KEEP = 64 * 1024           # characters of each UART's output kept
LED_EVENTS_KEEP = 2000
USB_EVENTS_KEEP = 2000
# ADC1 input channel of each pin on the STM32 families Renode models (F0, F1, F4, F7, L0): PA0-7 = 0-7,
# PB0-1 = 8-9, PC0-5 = 10-15. A pin file's ADC_IN<n> overrides it.
STM32_ADC_CH = {**{f"PA{i}": i for i in range(8)}, "PB0": 8, "PB1": 9, **{f"PC{i}": 10 + i for i in range(6)}}
ADC_TABLE_CPUS = ("stm32f0", "stm32f042", "stm32f072", "stm32f103", "stm32f4", "stm32f412", "stm32f429",
                  "stm32f746", "stm32f777", "stm32l072")
# net names that say a line is digital, for boards with no pin file (an ADC-capable pin is otherwise an analog input)
DIGITAL_NET = re.compile(r"(^|[_\-/])(SW|BTN|BUTTON|KEY|PUSH|PWM|LED|TX|RX|EN|CS|NSS|SCK|SCL|SDA|MOSI|MISO|INT|IRQ|"
                         r"N?RST|RESET|DIR|STEP|CLK|BOOT|DE|RE|CTS|RTS)\d*($|[_\-/])", re.I)
STICK_NET = re.compile(r"(^|[_\-/])(STICK|JOY(STICK)?)[_\-]?R[XY]\d*($|[_\-/])", re.I)      # STICK_RX: the right stick's X, no receive line
PASSIVE_HEADS = ("R", "C", "L", "FB", "TP", "JP", "NT")
SWITCHED_LOAD_HEADS = {"M": "motor", "MOT": "motor", "BZ": "buzzer", "LS": "speaker", "SP": "speaker",
                       "K": "relay", "RL": "relay", "LED": "led", "H": "heater", "FAN": "fan"}
LED_COLOURS = ("red", "green", "blue", "yellow", "orange", "white", "amber", "pink", "purple", "cyan")
USB_PIN_FUNCTION = re.compile(r"USB|OTG", re.I)
NOT_SIMULATED_USB = ("USB: Renode has no working USB device for this chip (only a stub), so the PC side "
                     "(enumeration, HID / serial reports) can't be shown; watch what the firmware prints "
                     "on a UART instead")

_BENCHES: dict = {}


# ----------------------------------------------------------------------------- Renode's CPU files
def renode_platform_dir() -> Path:
    return renode_root() / "platforms" / "cpus"


_PERIPH = re.compile(r"^(\w+):\s*([\w.]+)\s*@\s*sysbus\s*<?\s*(0x[0-9A-Fa-f]+|\d+)")
_PERIPH_AT = re.compile(r"^(\w+):\s*([\w.]+)\s*@\s*\{\s*$")            # its addresses on lines of their own, as the H7's
_AT = re.compile(r"^\s+sysbus\s*<?\s*(0x[0-9A-Fa-f]+|\d+)")
_EXTEND = re.compile(r"^(\w+):\s*$")
_PROP = re.compile(r"^\s+(\w+):\s*(.+?)\s*(?://.*)?$")
_CONN = re.compile(r"^\s+(\d+)\s*->\s*(.+)$")
_AF = re.compile(r"(gpioPort[A-K])#(\d+)@(\d+)")


def repl_info(cpu: str, folder: Path | None = None) -> dict:
    """What a Renode CPU file (with its `using` includes) declares that the bench needs:
    {periph: {name: {type, addr, props}}, timer_af: {(port, pin, af): (timer, channel)}}."""
    folder = folder or renode_platform_dir()
    info = {"periph": {}, "timer_af": {}}
    cur = kind = None
    for line in renode_chip.lines(cpu, folder):
        m = _PERIPH.match(line)
        if m:
            cur = m.group(1)
            info["periph"][cur] = {"type": m.group(2), "addr": int(m.group(3), 0), "props": {}}
            continue
        m = _PERIPH_AT.match(line)
        if m:
            cur, kind = m.groups()
            continue
        m = kind and _AT.match(line)
        if m:
            info["periph"][cur] = {"type": kind, "addr": int(m.group(1), 0), "props": {}}
            kind = None
            continue
        m = _EXTEND.match(line)
        if m:
            cur, kind = m.group(1), None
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
    """Loads a transistor switches from this pin: pin -> (series R) -> gate/base of Q -> the net it switches (its drain's, or a
    high-side NMOS's source's) -> the motor / buzzer / relay on it. on: the pin's level that turns it on; to: where it pulls that net."""
    from .firmware import _ground
    out = []
    for n, _ in S.through_r(net):
        for q, p in S.nets.get(n, []):
            if not _head(q).startswith("Q"):
                continue
            pins = S.parts[q].get("pins", {})
            if pins.get(p, {}).get("name", "").upper() not in ("G", "B"):
                continue
            main = {d.get("name", "").upper(): d.get("net", "").lstrip("/") for d in pins.values()}
            for drain, source in ((main.get("D"), main.get("S")), (main.get("C"), main.get("E"))):
                fixed = drain is not None and S.supply(drain)
                dnet, other = (source, drain) if fixed else (drain, source)
                if dnet is None or fixed and S.supply(dnet):
                    continue
                to = "low" if other and _ground(other) else "high" if other and S.supply(other) or p_channel(S.parts[q]) else "low"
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
                    out.append({"ref": r, "kind": kind, "value": info.get("value", ""), "via": q, "pin": pin,
                                "on": "low" if p_channel(S.parts[q]) else "high", "net": dnet, "to": to})
    return out


def _as_loads(S: _Sch, switched: list) -> list:
    """One entry for each load, with all the transistors on it (`by`). A part of more than two pins, a connector, is one load for each of its nets."""
    from .firmware import _ground
    out: dict = {}
    for d in switched:
        ends = S.two_pin(d["ref"])
        several = not ends and len({x["net"] for x in switched if x["ref"] == d["ref"]}) > 1
        ref = f"{d['ref']} {d['net']}" if several else d["ref"]
        ld = out.setdefault(ref, {**{k: d[k] for k in ("kind", "value", "via", "pin", "on")}, "ref": ref, "by": [], "ends": []})
        if {k: d[k] for k in ("via", "pin", "on", "to", "net")} not in ld["by"]:
            ld["by"].append({k: d[k] for k in ("via", "pin", "on", "to", "net")})
        ld["ends"] = [[n, "low" if _ground(n) else "high" if S.supply(n) else None] for n in ends or ()]
    return list(out.values())


def load_drive(ld: dict, on_time: dict) -> float:
    """How much of the time current flows through a load, by the share of time {transistor: 0 to 1} that each is on: 1 always, negative
    from its second end to its first (an H-bridge's other direction). Two switches in series are taken as on together."""
    def pulls(net, to, rail=None):
        return max([on_time[d["via"]] for d in ld["by"] if d["net"] == net and d["to"] == to] + [float(rail == to)])
    if len(ld["ends"]) != 2 or ld["ends"][0][0] == ld["ends"][1][0]:
        return max(on_time.values(), default=0.0)
    (a, at_a), (b, at_b) = ld["ends"]
    known = {d["net"] for d in ld["by"]} | {n for n, rail in ld["ends"] if rail}
    if {a, b} - known:                              # its other end goes somewhere that isn't followed: taken as the supply that it needs
        return max(on_time.values())
    forth = min(pulls(a, "high", at_a), pulls(b, "low", at_b))
    back = min(pulls(b, "high", at_b), pulls(a, "low", at_a))
    return forth if forth >= back else -back


def plan_bench(schematic: str, out_dir: str, firmware: str | None = None, mcu: str | None = None, chips=None) -> dict:
    """The bench's view of a board: its Renode machine (written to out_dir) and every input and
    output the bench offers. No Renode needed."""
    S = _Sch(schematic, mcu, fitted=True, chips=chips)
    fw = read_firmware(firmware) if firmware else {"mcu": None, "pins": {}}
    ex = export_renode(schematic, out_dir, firmware, None, mcu, None, chips)
    info = repl_info(ex["cpu"])
    periph = info["periph"]
    gpio_layout = None
    ports = {}
    for name, d in periph.items():
        if name.startswith("gpioPort"):
            ports[name] = d["addr"]
            gpio_layout = "f1" if "F1" in d["type"] else ("v2" if "STM32" in d["type"] else gpio_layout)
    own = chip_platforms.index().get(ex["cpu"])
    if own:
        gpio_layout, ports = "told", {n: periph[n]["addr"] for n in own["ports"]}
    adcs = [n for n, d in periph.items() if d["type"].startswith("Analog.") and "ADC" in d["type"].upper()]
    adc = adcs[0] if adcs else None
    vref = _float(periph.get(adc, {}).get("props", {}).get("referenceVoltage"), 3.3) if adc else 3.3
    adc, analog_pins = chip_platforms.adc(ex["cpu"]) or ((None, {}) if own else (adc, STM32_ADC_CH if ex["cpu"] in ADC_TABLE_CPUS else {}))
    vref = chip_platforms.supply(ex["cpu"]) if own else vref
    board = board_plan(S, fw, ex["leds"], ex["buttons"], _renode_port, lambda pin: analog_pins.get(pin) if adc else None, bool(adc))

    # pins that a simulated part drives (an interrupt line, a chip's output): their level is that part's, no pull's
    wired, of = {}, ""                  # (port, line) -> (the part, its output)
    for line in Path(ex["repl"]).read_text(encoding="utf-8").splitlines():
        if m := re.match(r"(\w+):", line):
            of = m[1]
        elif "->" in line:
            out, _, to = line.partition("->")
            wired.update({(m[0], int(m[1])): (of, out.strip()) for m in re.findall(r"(gpio\w+)@(\d+)", to)})
    has_usb_model = any("USB" in d["type"].upper() for d in periph.values())
    not_simulated = [*ex["not_modelled"], *ex["clock"]]
    if board["usb_parts"] and not has_usb_model and not ex["usb"]:
        not_simulated.append(NOT_SIMULATED_USB + f" ({', '.join(board['usb_parts'])})")
    uarts = sorted(n for n, d in periph.items() if d["type"].startswith("UART."))
    return {"schematic": str(schematic), "cpu": ex["cpu"], "mcu": S.mcu, "mcu_part": S.part_names[0],
            "repl": ex["repl"], "driven": {d["pin"]: wired[_renode_port(d["pin"])] for d in board["digital"] if _renode_port(d["pin"]) in wired}, "includes": ex["includes"], "usb": ex["usb"], "gpio_layout": gpio_layout,
            "ports": ports, "adc": adc, "vref": vref, "mips": own and own["mips"],
            **({"io": own["io"]} if own else {}),
            "timers": {n: d["addr"] for n, d in periph.items() if n.startswith("timer") and "Timer" in d["type"] and not own},
            "timer_af": {f"{k[0]}#{k[1]}@{k[2]}": list(v) for k, v in info["timer_af"].items()},
            # the pins and alternate functions on which a timer's channel comes out complementary (CHxN)
            "timer_n_af": sorted(f"{port}#{pin}@{int(af)}" for port in ports for pin, *afs in
                                 (re.findall(r"\d+", x) for x in re.findall(r"\[([\d,\s]+)\]", periph[port]["props"].get("invertedAFPins", "")))
                                 for af in afs),
            "timer_could": _f1_timers(S, board["pins"], set(periph)) if gpio_layout == "f1" else {},
            "uarts": uarts + ([ex["usb"]] if ex["usb"] else []),
            "firmware_uarts": ex["uarts"] + ([ex["usb"]] if ex["uarts"] and ex["usb"] else []),
            "not_simulated": not_simulated, "clock_hz": fw.get("sysclk_hz"), **(own := _board_parts(S, ex["attached"])),
            **around(S, board, own["parts"]), **board}


def _board_parts(S: _Sch, attached: list) -> dict:
    """The simulated parts and displays, for plan["parts"] and plan["screens"]. fixed: what the board itself drives on one, so
    that nobody else should: a chip's input on a net that the MCU is on too."""
    parts, screens = [], []
    for d in attached:
        info = S.parts[d["ref"]]
        if d.get("screen"):
            screens.append({"ref": d["ref"], "path": d["path"], "value": info.get("value", ""), **d["screen"]})
            continue
        fixed = [re.sub(r"[\W_]", "", str(q.get("name", ""))).upper() for q in info.get("pins", {}).values()
                 if any(r == S.mcu for n, _ in S.through_r(q.get("net", "")) for r, _ in S.nets.get(n, []))] if d.get("chip") else []
        parts.append({"ref": d["ref"], "path": d["path"], "value": info.get("value", ""), "fixed": fixed, "chip": bool(d.get("chip"))})
    return {"parts": parts, "screens": screens}


def around(S: _Sch, board: dict, parts: list = ()) -> dict:
    """What an arrangement of the bench's page goes by besides the pins: each part's library name and value, and the rotary
    encoders: a part, or two inputs A and B of a chip of the user's own that nothing on the board drives."""
    on_net = {q["net"]: pin for pin, q in board["pins"].items()}

    def pin_at(info: dict, name: str):
        net = next((q.get("net", "").lstrip("/") for q in info.get("pins", {}).values() if str(q.get("name", "")).upper() == name), "")
        return next((on_net[n.lstrip("/")] for n, _ in S.through_r(net) if n.lstrip("/") in on_net), None) if net else None
    encoders = []
    for ref, info in sorted(S.parts.items()):
        if "ENCODER" not in str(info.get("lib", "")).upper():
            continue
        a, b = pin_at(info, "A"), pin_at(info, "B")
        if a and b:
            push = next((x["id"] for x in board["buttons"] if x["ref"] == ref), None)
            encoders.append({"id": ref, "title": str(info.get("value") or ref), "part": None, "a": a, "b": b, "press": push})
    for d in parts:
        loose = {str(q.get("name", "")).upper() for q in S.parts[d["ref"]].get("pins", {}).values()} - set(d["fixed"])
        if d["chip"] and {"A", "B"} <= loose:
            encoders.append({"id": d["ref"], "title": f"{d['value']} encoder", "part": d["ref"], "a": "A", "b": "B", "press": None})
    return {"encoders": encoders, "kinds": {r: f"{i.get('lib', '')} {i.get('value', '')}" for r, i in S.parts.items() if not r.startswith("#")}}


def _f1_timers(S: _Sch, pins: dict, has: set) -> dict:
    """{pin: [(timer, channel, complementary)]} that an STM32F1's pin may carry, for those whose function the pin file doesn't say: its
    registers have no alternate function number to tell it by. By the symbol's alternate functions."""
    from ..sch.netlist import pin_alternates
    alts = pin_alternates(S.schematic, str(S.parts[S.mcu].get("lib", "")))
    out = {}
    for pin, q in pins.items():
        got = [m for f in sorted(alts.get(S.gpio[pin][0], ())) if (m := re.fullmatch(r"TIM(\d+)_CH(\d)(N?)", f)) and f"timer{m[1]}" in has]
        if got and not q["timer"]:
            out[pin] = [(f"timer{m[1]}", int(m[2]) - 1, bool(m[3])) for m in got]
    return out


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
        m = re.search(r"TIM(\d+)_CH(\d+)(N?)", function, re.I)
        timer = (f"timer{m.group(1)}", int(m.group(2)) - 1) if m else None
        far = _far_parts(S, net, num)
        pins[pin] = {"pin": pin, "net": net, "port": port, "line": line, "function": function or None,
                     "label": f.get("label"), "button": button_pins.get(pin), "led": led_pins.get(pin),
                     "adc_channel": ch if has_adc else None, "timer": timer, "timer_n": bool(m and m.group(3)),
                     "pull_external": _external_pull(S, net), "parts": [r for r, _ in far],
                     "usb": bool(USB_PIN_FUNCTION.search(function) or USB_PIN_FUNCTION.search(net))}
    buttons = [{"id": ref, "ref": ref, "pin": d["pin"], "net": pins.get(d["pin"], {}).get("net"),
                "label": S.parts[ref].get("value", ""), "pressed_level": d["pressed"],
                "path": f"sysbus.{place(d['pin'])[0]}.{_ident(ref)}"} for ref, d in sorted(ex_buttons.items())]
    leds = [{"id": ref, "ref": ref, "pin": d["pin"], "active": d["active"], "colour": _led_colour(S.parts[ref]),
             "value": S.parts[ref].get("value", ""), "path": f"sysbus.{place(d['pin'])[0]}.{_ident(ref)}"}
            for ref, d in sorted(ex_leds.items())]
    rail_leds = _rail_leds(S, set(ex_leds))
    loads = _as_loads(S, [ld for pin, p in pins.items() for ld in _switched_loads(S, pin, p["net"])])

    # analog: ADC pins grouped by the part they read; a group of two is a stick, its digital pin its push
    analog, groups = [], {}
    for pin, p in pins.items():
        if p["adc_channel"] is None or p["button"] or p["led"] or p["usb"] or p["timer"]:
            continue
        if fw["pins"] and not re.search(r"ADC|ANALOG", p["function"] or "", re.I):
            continue                    # a pin file says what each pin is: only its analog ones (ADC1_IN0, GPIO_Analog) get a voltage
        if not fw["pins"] and DIGITAL_NET.search(p["net"]) and not STICK_NET.search(p["net"]):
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


class Bench:
    """One board and its firmware kept running: the plan of the board, its inputs, the session and what is shown.

    The chip runs in a backend.Backend, the one that has it (backend_for). mips only counts in Renode."""
    uart_keep, led_keep = UART_KEEP, LED_EVENTS_KEEP
    screens: dict = {}                      # what each display shows: set for the whole at once, never changed in place

    def __init__(self, schematic: str, elf: str, firmware: str | None = None, pcb: str | None = None,
                 mcu: str | None = None, mips: float = DEFAULT_MIPS, work_dir: str | None = None, chips=None, peer: str | dict | None = None):
        if not Path(elf).is_file():
            raise FileNotFoundError(f"No firmware ELF at {elf}")
        if not MIN_MIPS <= mips <= MAX_MIPS:
            raise ValueError(f"mips must be in [{MIN_MIPS}, {MAX_MIPS}]")
        self.schematic, self.elf, self.firmware, self.mcu = str(schematic), str(elf), firmware, mcu
        self.pcb, self.chips, self.peer = pcb, chips, peer
        self.mips = float(mips)
        self._own_dir = not work_dir
        self.dir = Path(work_dir or tempfile.mkdtemp(prefix="boardman-bench-"))
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            self.plan, self.backend = backend_for(self.schematic, self.elf, self.firmware, self.mcu, self.dir, self.mips, chips, peer)
            self.mips = self.plan.get("mips") or self.mips
            self.plan["not_simulated"] += [why for why in self.backend.cannot.values() if why not in self.plan["not_simulated"]]
            self._planned = len(self.plan["not_simulated"])        # what comes after these was noticed while running
        except BaseException:
            self._remove_dir()
            raise
        self._lock = threading.RLock()
        self._waiting, self._wlock = 0, threading.Lock()
        self._running = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.speed = 1.0                # free run: virtual seconds per wall second (0 = as fast as it goes)
        self.errors: list = []
        self.slice_s = SLICE_S          # virtual seconds of a step of the free run
        self.before_step: list = []     # called with (this bench, the seconds to come) and, after it, with (this bench)
        self.after_step: list = []
        self._part_values: dict | None = None
        self._given: dict = {}          # (part, value's name) -> what someone set it to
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

    # -- inputs and their defaults
    def _reset_inputs(self):
        self.pressed = {b["id"]: False for b in self.plan["buttons"]}
        self.held = {}                  # pin -> True / False: held by the user (else follows the pulls)
        self.volts = {a["pin"]: round(self.plan["vref"] / 2, 4) for a in self.plan["analog"]}
        self.top = self.plan["vref"]    # the most volts an analog input takes: the supply, as the circuit has it
        self.usbip_port = None
        self.driven: set = set()        # the analog inputs someone gave volts: a digital read sees those too
        self.led_events: list = []
        self.usb_total = 0
        self.usb = Summary()
        self.usb_events: list = []      # the last of what the simulated USB host saw since the board started
        self.beside = self.backend.peer.reader() if getattr(self.backend, "peer", None) else None       # what the second device saw
        self.last: dict = {"t": 0.0}
        self.regs: dict = {}
        self.t = 0.0

    def _boot(self):
        with self._lock:
            self.backend.start()
            try:
                for (ref, name), v in self._given.items():
                    self.backend.set_part(self._part(ref)["path"], name, v)
                self._push()
                self._take(self.backend.snapshot())
            except BaseException:
                self.backend.stop()
                raise

    # -- one step
    def _push(self):
        """The inputs as they are now, to the chip: buttons, held pins, volts. Nothing pressed or held: only pulls act."""
        p, pins = self.plan, {}
        for b in p["buttons"]:
            if self.pressed[b["id"]] or b["pin"] not in pins:
                pins[b["pin"]] = (1 if b["pressed_level"] == "high" else 0) if self.pressed[b["id"]] else None
        for d in p["digital"] + p["analog"]:
            held = self.held.get(d["pin"])
            pins[d["pin"]] = None if held is None else int(held)
        for e in self.backend.set_inputs(pins, dict(self.volts), frozenset(self.driven)):
            self.add_error(e)

    def add_note(self, msg: str):
        """Something about this run the user has to know: it shows in `noticed` and not_simulated, once."""
        if msg not in self.plan["not_simulated"]:
            self.plan["not_simulated"].append(msg)

    def add_error(self, msg: str):
        if msg not in self.errors:
            self.errors.append(msg)
            del self.errors[:-20]

    def _take(self, s: Snapshot):
        """What the chip did in a step, into the bench's state."""
        self.t = s.t
        for name, text in s.uart.items():
            self._uart_add(name, text)
        self.led_events += s.led_events
        del self.led_events[:-self.led_keep]
        self.usb_total += len(s.usb)
        self.usb_events += s.usb
        del self.usb_events[:-USB_EVENTS_KEEP]
        if s.peer:
            for e in self.beside.add(s.peer)["errors"]:
                self.add_error(f"Peer: {e}")
        for e in s.errors + [f"USB: {e['why']}" for e in self.usb.add(s.usb)]:
            self.add_error(e)
        for n in s.notes + [f"USB: {w}" for w in self.usb.out["not_simulated"]]:
            self.add_note(n)
        self.regs = s.regs              # for co-simulation, which works a PWM's frequency out of them
        for pin, d in s.pins.items():
            d["net"] = self.plan["pins"][pin]["net"]
            if pin in self.held:
                d["held"] = "high" if self.held[pin] else "low"
            if pin in self.volts and (d.get("mode") == "analog" or "oe" in d):
                d["volts"] = self.volts[pin]
        self.screens = {**self.screens, **s.screens}
        self.last = self._board_state(s.pins, s.leds)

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

    def _board_state(self, pins: dict, lit: dict) -> dict:
        p = self.plan
        leds = {}
        for led in p["leds"]:
            leds[led["id"]] = {"on": False, "colour": led["colour"], "pin": led["pin"], **lit.get(led["id"], {})}
        for led in p["rail_leds"]:
            leds[led["ref"]] = {"on": True, "colour": led["colour"], "pin": None, "rail": True}
        loads = {}
        for ld in p["loads"]:
            on_time = {}
            for by in ld["by"]:
                q = pins.get(by["pin"], {})
                if q.get("mode") in ("out", "af") and q.get("duty") is not None:
                    high = q["duty"]
                elif q.get("mode") == "out":
                    high = float(q.get("level", 0))
                else:
                    high = None             # nothing drives the gate: off
                on_time[by["via"]] = 0.0 if high is None else 1 - high if by["on"] == "low" else high
            drive = load_drive(ld, on_time)
            loads[ld["ref"]] = {"kind": ld["kind"], "drive": round(abs(drive), 4), **({"reversed": True} if drive < 0 else {}), "pin": ld["pin"], "via": ld["via"]}
        buttons = {b["id"]: {"pressed": self.pressed[b["id"]], "pin": b["pin"],
                             "level": pins.get(b["pin"], {}).get("level")} for b in p["buttons"]}
        return {**({"screens": self.screens} if self.screens else {}), "t": round(self.t, 6), "pins": pins, "leds": leds, "loads": loads, "buttons": buttons,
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

    def hold(self):
        """The machine for the caller alone, between two steps: `with bench.hold():`. Who also takes a lock of its own takes this one first."""
        return self._turn()

    def _step(self, seconds: float):
        with self._lock:
            for told in self.before_step:
                told(self, seconds)
            self._push()
            self._take(self.backend.advance(seconds))
            for told in self.after_step:
                told(self)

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
        if self.beside:
            u = self.beside.out
            s["peer"] = {k: u[k] for k in ("device", "connected", "encrypted", "paired", "interval_ms", "battery", "ready", "reports_total", "text", "errors") if k in u}
            if "reports" in u:
                s["peer"]["report"] = next(iter(u["reports"][-1:]), None)
        s.update(running=self._running.is_set(), speed=self.speed, mips=self.mips, errors=list(self.errors),
                 uart_total=totals, closed=self._closed)
        return s

    def _find(self, name: str, kinds=("button", "analog", "digital")):
        """A button by ref or net, an analog input or a pin by net or pin name."""
        p = self.plan
        key = str(name).strip()
        pn = pin_name(key) or key
        if "button" in kinds:
            if b := by_name(p["buttons"], key, "button", "id", "net", "pin", label="label"):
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
        or a button to pressed (True) / released (False), which 'high' or 'low' say by the level that it then gives."""
        kind, d = self._find(name)
        with self._turn():
            if kind == "button":
                self.pressed[d["id"]] = is_pressed(d, value)
            elif kind == "analog" and str(value).lower() in ("auto", "none", "release", "pull", "high", "low"):
                self._analog_level(d, str(value).lower())
            elif kind == "analog":
                v = float(value)
                if not 0 <= v <= self.top + 1e-9:
                    raise ValueError(f"{d['net']}: {v} V is outside 0..{self.top:g} V (the ADC's reference)")
                self.volts[d["pin"]] = round(v, 4)
                self.held.pop(d["pin"], None)
                self.driven.add(d["pin"])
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

    def _analog_level(self, d: dict, word: str):
        """An analog input used as a digital one: held at a level, or let go to its pulls."""
        if not self.backend.analog_levels:
            raise ValueError(f"{d['net']}: give volts; this simulator can't hold an analog input at a logic level")
        self.held.pop(d["pin"], None)
        self.driven.discard(d["pin"])
        if word in ("high", "low"):
            self.held[d["pin"]] = word == "high"

    def write_memory(self, address: int, data: bytes):
        """Write bytes into the machine's memory (what a host would have sent, for example: the
        co-simulation sets output-report variables this way on a chip whose USB isn't simulated)."""
        if not 0 <= int(address) < 1 << 32 or not 0 < len(data) <= 64:
            raise ValueError("address must be 32-bit and data 1..64 bytes")
        with self._turn():
            self.backend.write_memory(int(address), bytes(data))

    def peek(self, address: int, n: int = 1) -> bytes:
        """Bytes of the machine's memory."""
        with self._turn():
            return self.backend.read_memory(int(address), n)

    def peek_all(self, places: list) -> list:
        """The bytes at each (address, n) of the machine's memory, in one go."""
        with self._turn():
            return self.backend.read_many(places)

    def pwm_hz(self, timer: str | None) -> float | None:
        """A timer's PWM frequency from its registers, and the clock it counts at; None where neither is known."""
        r = self.regs.get((timer or "").split(" ")[0], {})
        clock = r.get("HZ") or self.plan.get("clock_hz")
        return timer_hz(r, clock, timer) if clock and "ARR" in r else None

    def _part(self, ref: str) -> dict:
        for d in self.plan.get("parts", ()):
            if d["ref"] == ref:
                return d
        raise KeyError(f"no simulated part {ref!r}; there are {', '.join(d['ref'] for d in self.plan.get('parts', ())) or 'none'}")

    def parts(self) -> dict:
        """{ref: {value, values: {name: number}}} of the simulated parts one can set something on."""
        if self._part_values is None:
            with self._turn():
                self._part_values = {}
                for d in self.plan.get("parts", ()):
                    got = {k: v for k, v in self.backend.part_values(d["path"]).items() if re.sub(r"[\W_]", "", k).upper() not in d["fixed"]}
                    if got:
                        self._part_values[d["ref"]] = {"value": d["value"], "chip": d["chip"], "values": got}
        return self._part_values

    def set_part(self, ref: str, name: str, value: float):
        """A sensor's reading, or an input of a chip of the user's own that the board leaves to the outside."""
        d = self._part(ref)
        if name not in self.parts().get(ref, {}).get("values", {}):
            raise KeyError(f"{ref} has no {name!r} to set; it has {', '.join(self.parts().get(ref, {}).get('values', {})) or 'nothing'}")
        with self._turn():
            self.backend.set_part(d["path"], name, float(value))
            self._given[ref, name] = float(value)
            self._part_values[ref]["values"][name] = float(value)

    def set_supply(self, vcc: float, avcc: float | None = None, aref: float | None = None):
        with self._turn():
            self.backend.set_supply(vcc, avcc, aref)
            self.top = max(self.plan["vref"], vcc)

    def systick_load(self) -> int | None:
        with self._turn():
            return self.backend.systick_load()

    def usb_report(self, data):
        """A HID output report from the simulated USB host: bytes, byte values or a hex string, with the
        report ID first if the device uses IDs."""
        if not self.plan["usb"]:
            raise KeyError("this board's machine has no simulated USB host")
        if self.usbip_port:
            raise ValueError("the USB device is handed to a USB/IP client: its own host sends the reports")
        report = output_report(data)
        with self._turn():
            self.backend.usb_report(report)

    def peer_say(self, line: str):
        """A line typed into the second device: peers.json says which ones it takes."""
        if not isinstance(line, str) or not line.isprintable():
            raise ValueError("one line of text for the second device")
        with self._turn():
            self.backend.peer_say(line)

    def cable(self, plugged: bool):
        """Plug the simulated USB host's cable in, or pull it out. With a second device beside the board it starts out, else in."""
        if not isinstance(plugged, bool):
            raise ValueError("cable: true plugs it in, false pulls it out")
        with self._turn():
            self.backend.cable(plugged)

    def usbip(self, port: int = 0) -> int:
        """Hand the USB device to a real Linux PC in place of the simulated host: a USB/IP server on this machine's
        127.0.0.1 only. Returns its port; there, `usbip attach -r 127.0.0.1 -b 1-1` (standard port 3240) plugs it in."""
        if not (self.plan["usb"] or self.plan.get("usbip")):
            raise KeyError("this board's machine has no simulated USB")
        with self._turn():
            self.usbip_port = self.backend.usbip(port)
        return self.usbip_port

    def usbip_status(self) -> str:
        with self._turn():
            return self.backend.usbip_status()

    def uart_write(self, uart: str, text: str):
        if uart not in self.plan["uarts"]:
            raise KeyError(f"no UART {uart!r}; this chip has {', '.join(self.plan['uarts'])}")
        codes = list(text.encode("utf-8"))
        with self._turn():
            self.backend.uart_write(uart, codes)

    def set_mips(self, mips: float):
        if not MIN_MIPS <= mips <= MAX_MIPS:
            raise ValueError(f"mips must be in [{MIN_MIPS}, {MAX_MIPS}]")
        with self._turn():
            self.backend.set_speed(mips)
            self.mips = float(mips)

    def restart(self):
        """Power-cycle: a fresh machine with the firmware ELF as it is on disk now (reload after a rebuild)."""
        was = self._running.is_set()
        self.pause()
        with self._turn():
            pressed, held, volts, last, driven = dict(self.pressed), dict(self.held), dict(self.volts), self.last, self.driven
            port = self.usbip_port
            self._reset_inputs()
            self.last = dict(last, t=0.0)   # the page keeps showing the board while it boots
            for u in self.plan["firmware_uarts"] or self.uart_text:
                self._uart_add(u, "\n--- board restarted ---\n")
            self.pressed.update(pressed)
            self.held.update(held)
            self.volts.update(volts)
            self.driven |= driven
            self.errors = []
            self._boot()
            if port:                    # the same port again: whoever was attached has to attach anew
                self.usbip_port = None
                try:
                    self.usbip_port = self.backend.usbip(port)
                except ValueError as e:
                    self.add_error(f"after the restart {e}")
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
                self._step(self.slice_s)
            except Exception as e:      # noqa: BLE001  (shown on the page, the loop stops)
                self.add_error(f"run stopped: {e}")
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
            self.backend.stop()
        self._remove_dir()


def backend_for(schematic: str, elf: str, firmware: str | None, mcu: str | None, folder: Path, mips: float, chips=None, peer=None) -> tuple[dict, Backend]:
    """The plan of the board and the backend that has its chip, not started yet."""
    if any(chip_for(n) for n in _Sch(schematic, mcu).part_names):
        from .bench_worker import WorkerBackend, plan_worker
        if chips:
            raise ValueError("chips of your own run only beside a microcontroller that Renode has, not beside this one")
        if peer:
            raise ValueError("peer: this board's microcontroller has no simulated radio")
        plan = plan_worker(schematic, elf, firmware, mcu)
        return plan, WorkerBackend(plan, elf)
    plan = plan_bench(schematic, str(folder), firmware, mcu, chips)
    beside = Peer(peer) if peer else None
    if beside:
        if not chip_platforms.index().get(plan["cpu"], {}).get("radio"):
            raise ValueError(f"peer: {plan['mcu_part']} has no simulated radio")
        plan["peer"] = beside.entry.get("what") or f"{beside.elf.name} on an {beside.chip['chip']}"
        plan["not_simulated"] += [f"Radio: {w}" for w in beside.entry.get("not_simulated", ())]
    return plan, RenodeBackend(plan, elf, folder, mips, beside)


def make_bench(schematic: str, elf: str, firmware: str | None = None, pcb: str | None = None,
               mcu: str | None = None, mips: float = DEFAULT_MIPS, work_dir: str | None = None, chips=None, peer: str | dict | None = None) -> Bench:
    """A running bench on the simulator that has the board's chip."""
    return Bench(schematic, elf, firmware, pcb, mcu, mips, work_dir, chips, peer)


def by_name(rows: list, name: str, what: str, *keys, label: str | None = None) -> dict | None:
    """The row whose ref, net or pin (keys) is this name, else the one whose label is; a label that several have says nothing."""
    for r in rows:
        if name in [str(r.get(k)) for k in keys]:
            return r
    same = [r for r in rows if label and str(r.get(label)).upper() == name.upper()]
    if len(same) > 1:
        raise KeyError(f"{len(same)} {what}s are labelled {name!r}: give one of {', '.join(str(r[keys[0]]) for r in same)}")
    return same[0] if same else None


PRESSED = {"pressed": True, "press": True, "yes": True, "down": True, "closed": True, "on": True, "true": True, "1": True, "1.0": True,
           "released": False, "up": False, "open": False, "off": False, "false": False, "0": False, "0.0": False, "none": False, "auto": False}


def is_pressed(button: dict, value) -> bool:
    """What a value says of a button: pressed or not in words, or the level that its pin is to have."""
    word = str(value).strip().lower()
    if word in ("high", "low"):
        return word == button["pressed_level"]
    if word not in PRESSED:
        raise ValueError(f"{button['id']}: give pressed or released, or high or low for its pin's level, not {value!r}")
    return PRESSED[word]


def find_files(path: str, elf: str | None, firmware: str | None, pcb: str | None):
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
