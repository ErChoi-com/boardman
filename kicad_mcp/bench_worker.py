"""The bench for chips Renode doesn't have: the same board, inputs and outputs as bench.Bench, with the
firmware running in one of fwsim.py's simulators. run_board is run_firmware for these chips.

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
from .bench import STEP_MAX_S, Bench, board_plan
from .check_voltages import _rail_volts
from .firmware import MAX_RUN_SECONDS, _head, _leds_buttons, _only_keys, _Sch, pin_name, read_firmware

PORT = re.compile(r"(P[A-Z]|GPIO)(\d+)")
FLICKER_HZ = 60                         # an LED toggled faster than this is dimmed, not blinking
CRYSTAL = re.compile(r"CRYSTAL|RESONATOR|OSCILLATOR", re.I)
FREQ = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(k|M)(?:Hz)?(?![a-z0-9])", re.I)
CRYSTAL_HZ = (30e3, 60e6)               # a value outside this isn't a frequency


def _frequency(value: str) -> float | None:
    """The frequency in a crystal's value: 16MHz, 16M, 32.768kHz, ABM3-16.000MHZ-B2-T, 8,000 MHz, or a bare 16 (MHz)."""
    found = [float(m.group(1).replace(",", ".")) * {"K": 1e3, "M": 1e6}[m.group(2).upper()] for m in FREQ.finditer(value)]
    if re.fullmatch(r"\d+(\.\d+)?", value.strip()):
        found = [float(value) * 1e6]
    return next((hz for hz in found if CRYSTAL_HZ[0] <= hz <= CRYSTAL_HZ[1]), None)


def _crystal(S: _Sch, pins) -> tuple[str | None, float | None]:
    """(ref, frequency) of the crystal or resonator on these MCU pins; the frequency is None if its value has none."""
    for pin in pins:
        for ref, _ in S.nets.get(S.gpio.get(pin, (None, ""))[1], []):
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
    if crystal:
        return crystal, False, "the crystal on the board"
    return float(c["internal_hz"]), c["reset_prescaler"] == 8, "a new chip's fuses (nothing on the board or in the ELF says)"


def _clock(name: str, chip: dict, fw: dict, crystal: float | None, elf: str, fitted: str | None = None) -> tuple[dict, str]:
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
    return {"osc_hz": want}, f"Clock: a {want / 1e6:g} MHz crystal, and from it what the firmware sets."


def plan_worker(schematic: str, elf: str, firmware: str | None = None, mcu: str | None = None) -> dict:
    """The bench's view of a board whose chip fwsim covers (the counterpart of bench.plan_bench)."""
    from .cosim import _intent
    S = _Sch(schematic, mcu)
    name = next(c for c in map(fwsim.chip_for, S.part_names) if c)
    chip = fwsim.CHIPS[name]
    fw = read_firmware(firmware) if firmware else {"mcu": None, "pins": {}}
    rails = {str(k).lstrip("/"): v for k, v in (_intent(schematic).get("rails") or {}).items()}
    rails = {k: v for k, v in rails.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    not_simulated = list(fwsim.LIMITS[chip["family"]])

    fitted, crystal = _crystal(S, chip["clock"]["crystal_pins"])
    clock, said = _clock(name, chip, fw, crystal, elf, fitted)
    not_simulated.append(said)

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
        not_simulated.append(f"USB: {'no host is simulated for this chip' if chip.get('usb') else 'this chip has none'}, so what is on {', '.join(board['usb_parts'])} isn't connected.")
    uarts = list(chip["uarts"])
    return {"schematic": str(schematic), "cpu": name, "mcu": S.mcu, "mcu_part": S.part_names[0], "simulator": chip["package"],
            "repl": None, "includes": [], "usb": None, "gpio_layout": None, "ports": {}, "adc": "adc", "vref": vcc,
            "vcc": vcc, "avcc": avcc if avcc is not None else vcc, "aref": aref, "clock": clock, "analog_only": sorted(analog_only),
            "reset_pin": chip["reset_pin"], "io": chip["io"], "timers": {}, "timer_af": {}, "uarts": uarts,
            "firmware_uarts": uarts, "not_simulated": not_simulated,
            "pulls": {p: q["pull_external"] for p, q in board["pins"].items() if q["pull_external"]}, **board}


class WorkerBench(Bench):
    """A bench whose chip runs in an fwsim worker process."""

    def _make_plan(self) -> dict:
        return plan_worker(self.schematic, self.elf, self.firmware, self.mcu)

    def _boot(self):
        with self._lock:
            self._halt()
            p = self.plan
            self._levels: dict = {}         # analog pin -> the logic level its volts make
            self._decode_text: dict = {}    # UART -> its UTF-8 decoder: a character may come in two steps
            self._led_seen: dict = {}
            self._sent = ({}, {})
            self._supply = {"avcc": p["avcc"], "aref": p["aref"]}
            self._vcc = p["vcc"]
            self._sim = fwsim.Worker(p["cpu"], self.elf, **p["clock"], avcc=p["avcc"], aref=p["aref"],
                                     pins=sorted(p["pins"]), pulls=p["pulls"])
            try:
                self._apply()
                self._take(self._sim.call({"op": "snap"}))
            except BaseException:
                self._halt()
                raise

    @property
    def _driven(self) -> set:
        """The analog pins that were given a voltage."""
        return self.__dict__.setdefault("_driven_pins", set())

    def set(self, name: str, value):
        """As Bench.set; an analog pin also takes 'high', 'low' and 'auto', since it may be used as a digital one."""
        kind, d = self._find(name)
        if kind != "analog":
            return super().set(name, value)
        word = str(value).lower()
        with self._turn():
            if word in ("auto", "none", "release", "pull"):
                self.held.pop(d["pin"], None)
                self._driven.discard(d["pin"])
                return None
            if word in ("high", "low"):
                self.held[d["pin"]] = word == "high"
                return None
        super().set(name, value)
        self.held.pop(d["pin"], None)
        self._driven.add(d["pin"])
        return None

    def _halt(self):
        sim, self._sim = getattr(self, "_sim", None), None
        if sim:
            sim.close()

    def _level(self, pin: str, volts: float) -> int:
        """What a digital read of a pin at `volts` gives, keeping the last level between the thresholds."""
        io = self.plan["io"]
        lo, hi = (io[k][0] * self._vcc + io[k][1] for k in ("vil", "vih"))
        self._levels[pin] = 1 if volts >= hi else 0 if volts <= lo else self._levels.get(pin, 0)
        return self._levels[pin]

    def _apply(self, force: bool = False):
        p, pins, volts = self.plan, {}, {}
        for b in p["buttons"]:                  # released: nothing drives the pin but its pulls
            pins[b["pin"]] = (1 if b["pressed_level"] == "high" else 0) if self.pressed[b["id"]] else None
        for d in p["digital"]:
            held = self.held.get(d["pin"])
            pins[d["pin"]] = None if held is None else int(held)
        for a in p["analog"]:
            v = self.volts[a["pin"]]
            held = self.held.get(a["pin"])
            volts[a["pin"]] = v if held is None else self._vcc * held
            if a["pin"] in p["analog_only"]:
                continue
            if held is not None:
                pins[a["pin"]] = int(held)
            else:                               # until someone gives it volts, a digital read sees the pulls
                pins[a["pin"]] = self._level(a["pin"], v) if a["pin"] in self._driven else None
        was_pins, was_volts = ({}, {}) if force else self._sent
        dp = {k: v for k, v in pins.items() if k not in was_pins or was_pins[k] != v}
        dv = {k: v for k, v in volts.items() if was_volts.get(k) != v}
        if dp or dv:
            self._sim.call({"op": "set", "pins": dp, "volts": dv})
        self._sent = (pins, volts)

    def _advance(self, seconds: float):
        if self._sim is None:
            raise fwsim.SimError("the board isn't running (its last start failed, or its simulator stopped); restart it")
        try:
            self._apply()
            self._take(self._sim.run(seconds))
        except fwsim.SimError:
            self._halt()                        # nothing after this can be trusted: only a restart goes on
            raise

    def _take(self, s: dict):
        """A worker's snapshot into the bench's state."""
        self.t = float(s["t"])
        for name, codes in s["uart"].items():
            dec = self._decode_text.setdefault(name, codecs.getincrementaldecoder("utf-8")(errors="replace"))
            self._uart_add(name, dec.decode(bytes(codes)).replace("\r", ""))
        for f in s["faults"]:
            self._error(f"{f[0].upper()}{f[1:]}")
        for n in s["notes"]:
            plain = n.startswith(("the firmware", "more pin", "a watchdog")) or n.endswith("reset the chip")
            text = f"{n[0].upper()}{n[1:]}." if plain else f"The firmware used what isn't simulated: {n}."
            if text not in self.plan["not_simulated"]:
                self.plan["not_simulated"].append(text)
        self.hz = s["hz"]
        pins, by_pin = {}, {}
        for pin, q in self.plan["pins"].items():
            w = s["pins"].get(pin)
            if w is None:                       # an analog-only pin
                pins[pin] = {"mode": "analog", "net": q["net"], "volts": self.volts.get(pin)}
                continue
            d = {"mode": "af" if w.get("af") else "out" if w["oe"] else "in", "level": w["level"], "net": q["net"]}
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
            if pin in self.held:
                d["held"] = "high" if self.held[pin] else "low"
            if pin in self.volts:
                d["volts"] = self.volts[pin]
            pins[pin] = d
            by_pin[pin] = w
        self._leds(s, by_pin)
        self.last = self._board_state(pins, [self._led_seen.get(d["id"], False) for d in self.plan["leds"]])
        for d in self.plan["leds"]:
            q = pins[d["pin"]]
            if q.get("oe") and "duty" in q:
                self.last["leds"][d["id"]]["duty"] = round(q["duty"] if d["active"] == "high" else 1 - q["duty"], 5)

    def _leds(self, s: dict, by_pin: dict):
        """LED events from the pins' edges, at the times they happened; a PWM counts as on (dimmed)."""
        for led in self.plan["leds"]:
            lit = 1 if led["active"] == "high" else 0

            def event(t, on, led=led):
                if self._led_seen.get(led["id"], False) != on:
                    self._led_seen[led["id"]] = on
                    self.led_events.append({"t": t, "led": led["id"], "on": on})
            w = by_pin[led["pin"]]
            for pin, t, v in s["edges"] if w.get("hz", 0) < FLICKER_HZ else ():
                if pin == led["pin"]:
                    event(t, v == lit)
            event(w.get("since", s["t"]), bool(w["oe"]) and (w.get("hz", 0) >= FLICKER_HZ or w["level"] == lit))
        del self.led_events[:-self.led_keep]

    def _address(self, a: int) -> int:
        """avr-gcc's RAM symbols are 0x800000 up; elsewhere an address is what it says."""
        return a & 0x7FFFFF if fwsim.CHIPS[self.plan["cpu"]]["family"] == "avr" and a >= 0x800000 else a

    def _poke(self, address: int, data: bytes):
        self._sim.call({"op": "write", "addr": self._address(address), "bytes": list(data)})

    def peek(self, address: int, n: int = 1) -> bytes:
        with self._turn():
            return bytes(self._sim.call({"op": "read", "addr": self._address(address), "n": n})["bytes"])

    def _type(self, uart: str, codes: list):
        self._sim.call({"op": "uart", "name": uart, "bytes": codes})

    def _set_speed(self, mips: float):
        raise ValueError(f"{self.plan['cpu']} runs at its own clock ({self.hz / 1e6:g} MHz); mips is a Renode setting")

    def systick_load(self):
        return None

    def set_supply(self, vcc: float, avcc: float | None = None, aref: float | None = None):
        """The chip's supply, its ADC supply and its AREF pin (None: as planned), as the circuit has them now."""
        self._vcc = vcc
        want = {"avcc": round(avcc if avcc is not None else vcc, 4),
                "aref": round(aref, 4) if aref is not None else self.plan["aref"]}
        if want != self._supply:
            with self._turn():
                self._sim.call({"op": "supply", **want})
            self._supply = want


# ----------------------------------------------------------------------------- run_firmware
ACTIONS = {"press": (), "release": (), "adc": ("volts",), "pin": ("level",), "uart": ("text",), "read": ()}


def _event(b: WorkerBench, i: int, e, seconds: float):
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
    """run_firmware on a chip fwsim covers: the same result keys. ADC inputs start at 0 V, as there."""
    if inputs is not None and not isinstance(inputs, list):
        raise TypeError("inputs must be a list of {at, press|release|adc|pin|read|uart: ...}")
    if not 0 < seconds <= MAX_RUN_SECONDS:
        raise ValueError(f"seconds must be in (0, {MAX_RUN_SECONDS}]")
    out = Path(out_dir)
    b = WorkerBench(schematic, elf, firmware, mcu=mcu, work_dir=str(out))
    try:
        todo = sorted((_event(b, i, e, seconds) for i, e in enumerate(inputs or [])), key=lambda x: x[0])
        b.volts = dict.fromkeys(b.volts, 0.0)
        b.uart_keep = b.led_keep = 1 << 40      # the whole run's output, as on Renode
        errors, applied, cur, sent = [], [], {}, None

        def until(t):
            while b.t < t - 1e-9:
                b._step(min(t - b.t, STEP_MAX_S))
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

