"""The backend for chips Renode doesn't have: the firmware runs in one of fwsim.py's simulators, for bench.Bench.
plan_worker is the bench's plan of such a board, run_board is run_firmware for these chips.

Differences a caller can see: PWM is measured from the pin's edges ("hz" and "duty" on the pin) instead of
read from timer registers; an analog input takes the real volts on the pin, and the chip's own reference
decides what the ADC makes of them; mips has no meaning (the firmware runs at the chip's clock).
What the firmware uses and the simulator hasn't got is added to not_simulated when it happens.
"""
from __future__ import annotations

import codecs
import re
from pathlib import Path

from . import fwsim
from .backend import Backend, Snapshot
from .bench import Bench, around, board_plan
from ..checks.check_voltages import _rail_volts
from .firmware import MAX_RUN_SECONDS, _head, _leds_buttons, _only_keys, _Sch, pin_name, read_firmware

PORT = re.compile(r"(P[A-Z]|GPIO)(\d+)")
FLICKER_HZ = 60                         # an LED toggled faster than this is dimmed, not blinking
CRYSTAL = re.compile(r"CRYSTAL|RESONATOR|OSCILLATOR", re.I)
FREQ = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(k|M)(?:Hz)?(?![a-z0-9])", re.I)
MAIN_CRYSTAL_HZ = 400e3                 # below it, on an AVR, a watch crystal for a timer (datasheets: the low-power oscillator starts at 0.4 MHz)
CRYSTAL_HZ = (30e3, 60e6)               # a value outside this isn't a frequency


def _frequency(value: str) -> float | None:
    """The frequency in a crystal's value: 16MHz, 16M, 32.768kHz, ABM3-16.000MHZ-B2-T, 8,000 MHz, or a bare 16 (MHz)."""
    said = [m for m in FREQ.finditer(value)]
    said = [m for m in said if m[0].upper().endswith("HZ")] or said         # "FC-12M 32.768kHz": what has its unit, not the type's name
    found = [float(m.group(1).replace(",", ".")) * {"K": 1e3, "M": 1e6}[m.group(2).upper()] for m in said]
    if re.fullmatch(r"\d+(\.\d+)?", value.strip()):
        found = [float(value) * 1e6]
    return next((hz for hz in found if CRYSTAL_HZ[0] <= hz <= CRYSTAL_HZ[1]), None)


def _crystal(S: _Sch, pins) -> tuple[str | None, float | None]:
    """(ref, frequency) of the crystal or resonator on these MCU pins; the frequency is None if its value has none."""
    named = {str(d.get("name", "")).upper(): d.get("net", "") for d in S.parts[S.mcu].get("pins", {}).values()}
    for pin in pins:                    # the RP2040's crystal pins are no GPIO
        net = S.gpio[pin][1] if pin in S.gpio else named.get(pin, "")
        for ref, _ in S.nets.get(net, []) if net else ():
            info = S.parts.get(ref, {})
            if ref == S.mcu or not (_head(ref) in ("Y", "X", "XTAL") or CRYSTAL.search(str(info.get("lib", "")))):
                continue
            return ref, _frequency(str(info.get("value", "")))
    return None, None


def _net_volts(S: _Sch, names, rails: dict) -> tuple[str | None, float | None]:
    """(net, volts) of the MCU pin with one of these names."""
    for d in S.parts[S.mcu].get("pins", {}).values():
        if set(re.split(r"[/\s]+", str(d.get("name", "")).upper())) & set(names):
            net = d.get("net", "").lstrip("/")
            v = rails.get(net)
            return net, float(v) if v is not None else _rail_volts(net.rsplit("/", 1)[-1])
    return None, None


def _avr_clock(chip: dict, fw: dict, crystal: float | None, fuse: bytes | None) -> tuple[float, bool, str]:
    """(oscillator Hz, divided by 8 at reset, where that comes from)."""
    c = chip["clock"]
    if fw.get("sysclk_hz"):
        return float(fw["sysclk_hz"]), False, "the firmware's pin file"
    if fuse:
        source, div8 = fuse[0] & 15, not fuse[0] & 0x80
        names = {n: k for k, v in c["fuses"].items() for n in v}
        kind = names.get(source, "external")
        hz = {"internal": c["internal_hz"], "pll": c.get("pll_hz"), "slow": 128e3, "external": crystal}[kind]
        if hz:
            return float(hz), div8, f"the fuses in the ELF ({kind})"
        return float(c["internal_hz"]), div8, "a guess: the fuses choose an external clock and the board shows none"
    if crystal and crystal >= MAIN_CRYSTAL_HZ:
        return crystal, False, "the crystal on the board"
    return float(c["internal_hz"]), c["reset_prescaler"] == 8, "a new chip's fuses (nothing on the board or in the ELF says)"


def _clock(name: str, chip: dict, fw: dict, crystal: float | None, elf: str, fitted: str | None = None,
           module: bool = False) -> tuple[dict, str]:
    """(what the worker is told of the clock, the line that says where it comes from)."""
    if chip["family"] == "avr":
        fuse = next((s["data"] for s in fwsim.elf_image(elf)["segments"] if s["space"] == "fuse"), None)
        osc, div8, why = _avr_clock(chip, fw, crystal, fuse)
        if fitted and crystal is None and not fw.get("sysclk_hz"):
            why += (f". {fitted} is a crystal, but its value gives no frequency: write it there (16MHz), or sysclk_hz in "
                    f"the firmware's pin file")
        return {"osc_hz": osc, "ckdiv8": div8}, f"Clock: {osc / (8 if div8 else 1) / 1e6:g} MHz at reset, from {why}."
    want = chip["clock"]["crystal_hz"]
    if crystal and abs(crystal / want - 1) > 1e-3:
        raise ValueError(f"the board's crystal is {crystal / 1e6:g} MHz: {name} is simulated with {want / 1e6:g} MHz only")
    what = f"a {want / 1e6:g} MHz crystal"
    if module:
        said = f"the module's own crystal ({want / 1e6:g} MHz), and from it what the firmware sets."
    elif crystal:
        said = f"{fitted}, {what}, and from it what the firmware sets."
    elif fitted:
        said = f"{fitted} is a crystal, but its value gives no frequency: taken as {want / 1e6:g} MHz, the only one simulated."
    else:
        said = (f"the board shows no crystal on {' / '.join(chip['clock']['crystal_pins'])}. Simulated as with {what}; on the real "
                f"board firmware built with the vendor's SDK waits for it for ever.")
    return {"osc_hz": want}, "Clock: " + said


def _unchecked(chip: dict, part: str, own_clock: bool) -> list:
    """What to say of the chip file's figures nobody compared with the datasheet ("verified": false)."""
    io, lines = chip["io"], []
    if not chip["verified"]["electrical"]:
        level = {k: " + ".join(x for x in (f"{a:g} x VCC" if a else "", f"{b:g} V" if b else "") if x) for k, (a, b) in
                 (("vil", io["vil"]), ("vih", io["vih"]))}
        lines.append(f"Not checked against the {part} datasheet: an input is low up to {level['vil']} and high from {level['vih']}, "
                     f"pull-ups of {io['pull_up_ohms'][0] / 1e3:g}k, outputs of {io['ron_ohms'][0]:g} ohm, {io['idd_amp'][0] * 1e3:g} mA "
                     f"of supply current. A result that hangs on one of these needs the datasheet.")
    if own_clock and not chip["verified"]["clock"]:
        lines.append(f"Not checked against the {part} datasheet: its internal oscillator's {chip['clock']['internal_hz'] / 1e6:g} MHz.")
    return lines


def plan_worker(schematic: str, elf: str, firmware: str | None = None, mcu: str | None = None) -> dict:
    """The bench's view of a board whose chip fwsim covers (the counterpart of bench.plan_bench)."""
    from .cosim import _intent
    S = _Sch(schematic, mcu, fitted=True)
    name = next(c for c in map(fwsim.chip_for, S.part_names) if c)
    chip = fwsim.CHIPS[name]
    fw = read_firmware(firmware) if firmware else {"mcu": None, "pins": {}}
    rails = {str(k).lstrip("/"): v for k, v in (_intent(schematic).get("rails") or {}).items()}
    rails = {k: v for k, v in rails.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    not_simulated = list(fwsim.LIMITS[chip["family"]])

    fitted, crystal = _crystal(S, chip["clock"]["crystal_pins"])
    has = {str(d.get("name", "")).upper() for d in S.parts[S.mcu].get("pins", {}).values()}
    clock_from = {"fw": {"sysclk_hz": fw.get("sysclk_hz")}, "crystal": crystal, "fitted": fitted, "module": not has & set(chip["clock"]["crystal_pins"])}
    clock, said = _clock(name, chip, elf=elf, **clock_from)
    not_simulated.append(said)
    not_simulated += _unchecked(chip, S.part_names[0], "internal" in said or "a new chip" in said)

    # pins that aren't free I/O on this board: the crystal's, and the reset pin
    special = {chip["reset_pin"]} | (set(chip["clock"]["crystal_pins"]) if fitted else set())
    analog_only = {str(d.get("name", "")).upper(): (num, d.get("net", "").lstrip("/"))
                   for num, d in S.parts[S.mcu].get("pins", {}).items()
                   if str(d.get("name", "")).upper() in chip["adc"]["channels"] and not PORT.fullmatch(str(d["name"]).upper())}
    S.gpio = {**{p: v for p, v in S.gpio.items() if p not in special}, **analog_only}

    def place(pin):
        m = PORT.fullmatch(pin)
        return (f"port{m.group(1)[1:]}" if m.group(1) != "GPIO" else "gpio", int(m.group(2))) if m else ("adc", chip["adc"]["channels"][pin]) \
            if pin in analog_only else None
    leds, buttons = _leds_buttons(S, place)
    board = board_plan(S, fw, leds, buttons, place, chip["adc"]["channels"].get, True)
    for p in analog_only:                       # no digital input behind these
        board["digital"] = [d for d in board["digital"] if d["pin"] != p]

    vcc_net, vcc = _net_volts(S, chip["supply"]["core"], rails)
    if vcc is None:
        vcc = chip["supply"]["default"]
        not_simulated.append(f"Supply: nothing says what {vcc_net or 'the VCC net'} is: taken as {vcc:g} V "
                             f"(name the net like +5V, or give intent.json its rails).")
    _, avcc = _net_volts(S, chip["supply"]["adc"], rails)
    _, aref = _net_volts(S, chip["supply"]["reference"], rails)
    if board["usb_parts"]:
        on = ", ".join(board["usb_parts"])
        not_simulated.append(f"USB: this chip has none, so what is on {on} isn't connected." if not chip.get("usb") else
                             f"USB: nothing is plugged into {on} until the device is offered to a Linux computer (bench_open's usbip).")
    uarts = list(chip["uarts"])
    return {"schematic": str(schematic), "cpu": name, "mcu": S.mcu, "mcu_part": S.part_names[0], "simulator": chip["package"],
            "repl": None, "includes": [], "usb": None, "usbip": bool(chip.get("usb")), "gpio_layout": None, "ports": {}, "adc": "adc", "vref": vcc,
            "vcc": vcc, "avcc": avcc if avcc is not None else vcc, "aref": aref, "clock": clock, "clock_from": clock_from, "analog_only": sorted(analog_only),
            "reset_pin": chip["reset_pin"], "io": chip["io"], "timers": {}, "timer_af": {}, "parts": [], "screens": [], "uarts": uarts,
            "firmware_uarts": uarts, "not_simulated": not_simulated,
            "pulls": {p: q["pull_external"] for p, q in board["pins"].items() if q["pull_external"]}, **around(S, board), **board}


class WorkerBackend(Backend):
    """A chip in an fwsim worker process."""
    analog_levels = True

    def __init__(self, plan: dict, elf: str):
        self.plan, self.elf = plan, str(elf)
        self.sim: fwsim.Worker | None = None
        self.hz = 0.0

    def start(self):
        self.stop()
        p = self.plan
        self._levels: dict = {}         # analog pin -> the logic level its volts make
        self._text: dict = {}           # UART -> its UTF-8 decoder: a character may come in two steps
        self._lit: dict = {}
        self._sent = ({}, {})
        self._supply = {"avcc": p["avcc"], "aref": p["aref"]}
        self._vcc = p["vcc"]
        p["clock"], said = _clock(p["cpu"], fwsim.CHIPS[p["cpu"]], elf=self.elf, **p["clock_from"])      # a rebuilt ELF may have other fuses
        p["not_simulated"][:] = [said if n.startswith("Clock: ") else n for n in p["not_simulated"]]
        self.sim = fwsim.Worker(p["cpu"], self.elf, **p["clock"], avcc=p["avcc"], aref=p["aref"],
                                pins=sorted(p["pins"]), pulls=p["pulls"])
        self.sim.wall_s = self.wall_s

    @property
    def process(self):
        return self.sim and self.sim._p

    def stop(self):
        sim, self.sim = self.sim, None
        if sim:
            sim.close()

    def _call(self, msg: dict) -> dict:
        if self.sim is None:
            raise fwsim.SimError("the board isn't running (its last start failed, or its simulator stopped); restart it")
        return self.sim.call(msg)

    # -- the board's side
    def _level(self, pin: str, volts: float) -> int:
        """What a digital read of a pin at `volts` gives, keeping the last level between the thresholds."""
        io = self.plan["io"]
        lo, hi = (io[k][0] * self._vcc + io[k][1] for k in ("vil", "vih"))
        self._levels[pin] = 1 if volts >= hi else 0 if volts <= lo else self._levels.get(pin, 0)
        return self._levels[pin]

    def set_inputs(self, pins, volts, driven=frozenset()):
        pins, volts = dict(pins), dict(volts)
        for a in self.plan["analog"]:
            pin = a["pin"]
            if pins.get(pin) is not None:
                volts[pin] = self._vcc * pins[pin]
            elif pin in driven:
                pins[pin] = self._level(pin, volts[pin])
            if pin in self.plan["analog_only"]:
                pins.pop(pin, None)
        was_pins, was_volts = self._sent
        dp = {k: v for k, v in pins.items() if k not in was_pins or was_pins[k] != v}
        dv = {k: v for k, v in volts.items() if was_volts.get(k) != v}
        if dp or dv:
            self._call({"op": "set", "pins": dp, "volts": dv})
        self._sent = (pins, volts)
        return []

    def set_supply(self, vcc, avcc=None, aref=None):
        self._vcc = vcc
        want = {"avcc": round(avcc if avcc is not None else vcc, 4),
                "aref": round(aref, 4) if aref is not None else self.plan["aref"]}
        if want != self._supply:
            self._call({"op": "supply", **want})
            self._supply = want

    # -- time
    def advance(self, seconds):
        if self.sim is None:
            self._call({})                      # says why
        self.sim.wall_s = self.wall_s
        try:
            return self._snapshot(self.sim.run(seconds))
        except fwsim.SimError:
            self.stop()                         # nothing after this can be trusted: only a restart goes on
            raise

    def snapshot(self):
        return self._snapshot(self._call({"op": "snap"}))

    def _snapshot(self, s: dict) -> Snapshot:
        self.hz = s["hz"]
        out = Snapshot(t=float(s["t"]), pins={}, leds={}, errors=[f"{f[0].upper()}{f[1:]}" for f in s["faults"]])
        for name, codes in s["uart"].items():
            dec = self._text.setdefault(name, codecs.getincrementaldecoder("utf-8")(errors="replace"))
            out.uart[name] = dec.decode(bytes(codes)).replace("\r", "")
        for n in s["notes"]:
            plain = n.startswith(("the firmware", "more pin", "a watchdog")) or n.endswith("reset the chip")
            out.notes.append(f"{n[0].upper()}{n[1:]}." if plain else f"The firmware used what isn't simulated: {n}.")
        for pin in self.plan["pins"]:
            w = s["pins"].get(pin)
            if w is None:                       # an analog-only pin
                out.pins[pin] = {"mode": "analog"}
                continue
            d = {"mode": "af" if w.get("af") else "out" if w["oe"] else "in", "level": w["level"]}
            if w["oe"] is not None:
                d["oe"] = bool(w["oe"])
            if w["pull"]:
                d["pull"] = w["pull"]
            if w.get("af"):
                d["timer"] = w["af"]
            if "hz" in w:
                d["hz"], d["duty"] = w["hz"], round(w["duty"], 5)
            elif str(w.get("af", "")).startswith(("timer", "pwm")) and w["oe"]:
                d["duty"] = float(w["level"])   # a compare output that isn't moving: 0 % or 100 %
            out.pins[pin] = d
        self._leds(s, out)
        return out

    def _leds(self, s: dict, out: Snapshot):
        """LED events from the pins' edges, at the times they happened; a PWM counts as on (dimmed)."""
        for led in self.plan["leds"]:
            ref, lit, w = led["id"], 1 if led["active"] == "high" else 0, s["pins"][led["pin"]]
            for t, on in [*((t, v == lit) for pin, t, v in s["edges"] if pin == led["pin"] and w.get("hz", 0) < FLICKER_HZ),
                          (w.get("since", s["t"]), bool(w["oe"]) and (w.get("hz", 0) >= FLICKER_HZ or w["level"] == lit))]:
                if self._lit.get(ref, False) != on:
                    self._lit[ref] = on
                    out.led_events.append({"t": t, "led": ref, "on": on})
            q = out.pins[led["pin"]]
            out.leds[ref] = {"on": self._lit.get(ref, False)}
            if q.get("oe") and "duty" in q:
                out.leds[ref]["duty"] = round(q["duty"] if lit else 1 - q["duty"], 5)
        out.led_events.sort(key=lambda e: e["t"])       # they were gathered LED by LED

    # -- the rest
    def _address(self, a: int) -> int:
        """avr-gcc's RAM symbols are 0x800000 up; elsewhere an address is what it says."""
        return a & 0x7FFFFF if fwsim.CHIPS[self.plan["cpu"]]["family"] == "avr" and a >= 0x800000 else a

    def write_memory(self, address, data):
        self._call({"op": "write", "addr": self._address(address), "bytes": list(data)})

    def read_memory(self, address, n):
        return bytes(self._call({"op": "read", "addr": self._address(address), "n": n})["bytes"])

    def uart_write(self, uart, codes):
        self._call({"op": "uart", "name": uart, "bytes": codes})

    def usbip(self, port):
        return int(self._call({"op": "usbip", "port": int(port)})["port"])

    def usbip_status(self):
        return self._call({"op": "usbip_status"})["status"]

    def set_speed(self, mips):
        raise ValueError(f"{self.plan['cpu']} runs at its own clock ({self.hz / 1e6:g} MHz); mips is a Renode setting")


# ----------------------------------------------------------------------------- run_firmware
ACTIONS = {"press": (), "release": (), "adc": ("volts",), "pin": ("level",), "uart": ("text",), "read": ()}


def _event(b: Bench, i: int, e, seconds: float):
    """One of run_firmware's inputs, checked against the board: (at, what to do, the input)."""
    w, p = f"inputs[{i}]", b.plan
    if not isinstance(e, dict) or "at" not in e:
        raise ValueError(f"{w}: give {{at, ...}}, got {e!r}")
    acts = [k for k in ACTIONS if k in e]
    if len(acts) != 1:
        raise ValueError(f"{w}: give exactly one of {', '.join(ACTIONS)} on {p['cpu']}, got {sorted(e)}")
    act, t = acts[0], e["at"]
    _only_keys(e, ("at", act) + ACTIONS[act], w)
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 <= t < seconds:
        raise ValueError(f"{w}: at must be a time in seconds in [0, {seconds}) (the run), got {t!r}")
    if act in ("press", "release"):
        known = sorted(x["id"] for x in p["buttons"])
        if e[act] not in known:
            raise ValueError(f"{w}: {e[act]!r} is not a button on this board (buttons: {known})")
        return t, lambda: b.press(e[act], act == "press"), e
    if act == "uart":
        if e["uart"] not in p["uarts"]:
            raise ValueError(f"{w}.uart: {e['uart']!r} is not a UART of this board's MCU ({p['uarts']})")
        if not isinstance(e.get("text"), str) or not e["text"]:
            raise ValueError(f"{w}.text: the characters to type")
        return t, lambda: b.uart_write(e["uart"], e["text"]), e
    if act == "read":
        a = e["read"]
        spans = [[int(x, 16) for x in m] for m in fwsim.CHIPS[p["cpu"]]["memory"]]
        if isinstance(a, bool) or not isinstance(a, int) or not any(lo <= a < hi for lo, hi in spans):
            raise ValueError(f"{w}: read takes a data memory address "
                             f"({', '.join(f'{lo:#x} to {hi - 1:#x}' for lo, hi in spans)}), got {a!r}")
        return t, lambda: b.peek(a)[0], e
    pin = pin_name(e[act]) or str(e[act]).upper()
    if pin not in p["pins"]:
        raise ValueError(f"{w}: {e[act]!r} is not a wired I/O pin of {p['mcu']} ({p['mcu_part']})")
    if act == "pin":
        if e.get("level") not in (0, 1) or isinstance(e["level"], bool):
            raise ValueError(f"{w}: level must be 0 or 1, got {e.get('level')!r}")
        d = next((x for x in p["digital"] if x["pin"] == pin), None)
        if d is None and not any(x["pin"] == pin and pin not in p["analog_only"] for x in p["analog"]):
            raise ValueError(f"{w}: {pin} has a button or an LED on it, or is an analog input only: use press or adc")
        return t, lambda: b.held.__setitem__(pin, bool(e["level"])), e
    v = e.get("volts")
    if pin not in {a["pin"] for a in p["analog"]}:
        raise ValueError(f"{w}: {pin} has no analog input on this board ({[a['pin'] for a in p['analog']]})")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= p["vref"]:
        raise ValueError(f"{w}: volts must be in [0, {p['vref']}] (the supply), got {v!r}")
    return t, lambda: b.set(pin, float(v)), e


def run_board(schematic: str, elf: str, firmware: str | None, seconds: float, out_dir: str, mcu: str | None,
              inputs: list | None, register_tables=None) -> dict:
    """run_firmware on a chip fwsim covers: the same result keys, but for `outputs`. ADC inputs start at 0 V, as there."""
    if inputs is not None and not isinstance(inputs, list):
        raise TypeError("inputs must be a list of {at, press|release|adc|pin|read|uart: ...}")
    if not 0 < seconds <= MAX_RUN_SECONDS:
        raise ValueError(f"seconds must be in (0, {MAX_RUN_SECONDS}]")
    out = Path(out_dir)
    b = Bench(schematic, elf, firmware, mcu=mcu, work_dir=str(out))
    try:
        todo = sorted((_event(b, i, e, seconds) for i, e in enumerate(inputs or [])), key=lambda x: x[0])
        b.volts = dict.fromkeys(b.volts, 0.0)
        b.uart_keep = b.led_keep = 1 << 40      # the whole run's output, as on Renode
        errors, applied, cur, sent = [], [], {}, None

        def until(t):
            if t - b.t > 1e-9:
                b.run(t - b.t)
        try:
            for t, do, e in [*todo, (seconds, None, None)]:
                until(t)
                new, cur = b.uart_since(cur)
                if sent is not None:
                    sent["uart"] = new
                if do is None:
                    break
                got = do()
                sent = {**{k: v for k, v in e.items() if k != "uart"}, "at": b.t, "uart": {}}
                if "uart" in e:
                    sent["into"] = e["uart"]
                if e.get("read") is not None:
                    sent["value"] = got
                applied.append(sent)
        except fwsim.SimError as err:
            errors.append(str(err))
        errors += b.errors
        if register_tables:
            b.plan["not_simulated"].append("Register tables: parts on a bus aren't simulated with this chip, so they were not used.")
        return {"uart": {k: v for k, v in b.uart_text.items() if v}, "leds": list(b.led_events), "inputs": applied,
                "held": {p: v == "up" for p, v in b.plan["pulls"].items()}, "errors": errors,
                "not_modelled": b.plan["not_simulated"], "ran_seconds": round(b.t, 6), "dir": str(out)}
    finally:
        b.close()

