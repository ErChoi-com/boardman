"""What the firmware should do with each of the MCU's pins, read from the schematic: plan_pins.

Only what the drawing settles is decided, and each decision says from what:
- an LED or a button on the pin, with the level that lights or presses it (firmware._leds_buttons);
- a bus line: the pin at the far end, or the net's name, says SCL, MOSI, TXD..., its electrical type allows it, the MCU's pin can be
  that line, and the rest of the bus is there too. Of two units that fit the same pins the lower number is taken, and said;
- an input or an output: by the electrical type of the pins at the far end. An output starts at the level where a resistor holds the net,
  else at the one that its far pins' names call inactive;
- a potentiometer's wiper: an analog input.
A pin with none of these (a header, a two-way pin, a P-channel gate that no resistor holds) is listed as undecided and left as the chip
has it after reset. The caller settles it with `pins`, which also wins over the drawing.
"""
from __future__ import annotations

import re

from .bench_worker import CRYSTAL
from .firmware import CONNECTOR_PREFIXES, _bus_class, _entry, _ground, _head, _leds_buttons, _Sch, pin_name
from .fw_chips import Chip
from .fwsim import CHIPS

PASSIVE = ("R", "C", "L", "FB", "TP", "RN", "JP", "D", "MH", "H")
TOKENS = {      # a pin's or a net's word -> (bus, the MCU's line)
    "SCL": ("I2C", "SCL"), "SDA": ("I2C", "SDA"),
    **dict.fromkeys(("SCK", "SCLK", "SPC", "CLK"), ("SPI", "SCK")),
    **dict.fromkeys(("MOSI", "COPI", "SDI", "DI", "DIN", "SI"), ("SPI", "MOSI")), **dict.fromkeys(("MISO", "CIPO", "SDO", "DO", "DOUT", "SO"), ("SPI", "MISO")),
}
FAR_UART = {"TX": "RX", "TXD": "RX", "TXO": "RX", "RX": "TX", "RXD": "TX", "RXI": "TX"}     # the far part's line -> ours
SELECT = {"CS", "NCS", "CSN", "NSS", "SS", "CSB", "SCS"}
USB = {"D+", "D-", "DP", "DM", "UD+", "UD-", "USBDP", "USBDM", "USB+", "USB-"}
DEBUG = {"PA13": "SWDIO", "PA14": "SWCLK"}
DRIVES = ("output", "tri_state", "power_out")
OPEN = ("open_collector", "open_emitter")
NOT_A_RAIL = {"EN", "ENABLE", "SENSE", "SNS", "MON", "DIV", "PG", "PGOOD", "FB", "CTRL", "ADC", "DET", "FAULT", "FLT", "OK", "SHDN"}     # 3V3_EN
TURNED_ON_BY_LOW = re.compile(r"P-?Ch(?:annel)?\b|PMOS|P-MOS|\bPNP\b", re.I)
TAKEN_NAMES = {"COUNT", "TABLE"}         # PIN_COUNT and PIN_TABLE are board_pins.h's own
FUNCTION_KEYS = {"function", "label", "pull", "on"}


def _words(name) -> set[str]:
    return {w for w in re.split(r"[/\s()_,.]+", str(name).upper().replace("~{", "").replace("}", "")) if w}


class Plan:
    """pins: {pin: {name, function, net, pull, on, why, unit, line, how, open_drain}}; left: {pin: why}; undecided: {pin: {net, why}};
    problems: what is wrong on the board or can't be done."""
    def __init__(self):
        self.pins: dict = {}
        self.left: dict = {}
        self.undecided: dict = {}
        self.problems: list[str] = []
        self.select_free = True                     # an ATmega's PB2 may be driven


class _Reader:
    def __init__(self, S: _Sch, chip: Chip, schematic: str):
        self.S, self.chip, self.schematic, self.plan = S, chip, schematic, Plan()
        self.wired = {p: net for p, (num, net) in S.gpio.items() if S.wired(net, num)}
        self.far = {p: self._far(net) for p, net in self.wired.items()}

    def _far(self, net: str) -> list[dict]:
        """The pins of other parts that the net reaches, series resistors passed through."""
        S, out = self.S, []
        for n, _ in S.through_r(net):
            for r, p in S.nets.get(n, []):
                if r != S.mcu and not r.startswith("#") and _head(r) not in PASSIVE:
                    d = S.pin(r, p)
                    info = S.parts[r]
                    out.append({"ref": r, "num": p, "name": str(d.get("name", "")), "type": d.get("type", ""), "at": f"{r}.{p}",
                                "lib": str(info.get("lib", "")), "connector": _head(r) in CONNECTOR_PREFIXES,
                                "says": " ".join([str(info.get("lib", "")), str(info.get("value", "")), *map(str, (info.get("fields") or {}).values())]),
                                "beside": {w for q in info.get("pins", {}).values() for w in _words(q.get("name", ""))}})
        return out

    def pulled(self, net: str) -> str | None:
        """The way a resistor to a rail pulls the net, or the net behind its series resistor: up, down or None."""
        S = self.S
        ways = {"down" if _ground(o) else "up" for n, _ in S.through_r(net) for r, _ in S.nets.get(n, []) if _head(r) == "R" and S.two_pin(r)
                for o in S.two_pin(r) if o != n and S.supply(o) and not self._signal(o)}
        return ways.pop() if len(ways) == 1 else None

    @staticmethod
    def _signal(net: str) -> bool:
        """A net with a rail's name in front that is none: 5V_EN, VBAT_SENSE."""
        return bool(set(re.split(r"[_\W]+", net.rsplit("/", 1)[-1].upper())) & NOT_A_RAIL)

    def take(self, pin: str, function: str, why: str, **more) -> None:
        self.plan.pins[pin] = {"function": function, "net": self.wired.get(pin, ""), "pull": None, "on": 1, "why": why, **more}

    def undecided(self, pin: str, why: str) -> None:
        self.plan.undecided[pin] = {"net": self.wired[pin], "why": why}

    # -- the order in which a pin is looked at
    def read(self, settled: dict) -> Plan:
        for pin, want in settled.items():
            self._settled(pin, want)
        self._own_pins()
        self._leds_buttons()
        self._buses()
        for pin in self.wired:
            if self._open(pin):
                self._by_type(pin)
        self._check_buses()
        self.plan.select_free = self.free_select()
        self._name()
        return self.plan

    def _open(self, pin: str) -> bool:
        p = self.plan
        return pin not in p.pins and pin not in p.left and pin not in p.undecided

    def _settled(self, raw: str, want) -> None:
        """A pin that the caller settles: "GPIO_Output", "USART3_TX", "none", or {function, label, pull, on}."""
        pin = pin_name(raw)
        if pin not in self.S.gpio:
            raise ValueError(f"pins: {raw!r} is not a GPIO pin of {self.S.mcu} ({self.S.part_names[0]})")
        self.wired.setdefault(pin, "")
        self.far.setdefault(pin, [])
        want = dict(want) if isinstance(want, dict) else {"function": want}
        if bad := set(want) - FUNCTION_KEYS:
            raise ValueError(f"pins.{raw}: unknown keys {sorted(bad)}; it takes {', '.join(sorted(FUNCTION_KEYS))}")
        if str(want.get("function")).lower() == "none":
            self.plan.left[pin] = "you said so"
            return
        d = _entry(pin, want.get("function"), want.get("label"), want.get("pull"), "pins")
        if want.get("on", 1) not in (0, 1):
            raise ValueError(f"pins.{raw}: on is the level that counts as on: 0 or 1")
        more = {"pull": d["pull"], "on": int(want.get("on", 1)), "label": d["label"]}
        if d["function"].upper().startswith("GPIO"):
            self.take(pin, {"out": "GPIO_Output", "analog": "GPIO_Analog"}.get(d["dir"], "GPIO_Input"), "you said so", **more)
            return
        can = self.chip.functions(pin)
        hit = next((f for f in can if d["role"] == (f[0], f[1])), None)
        if not hit:
            raise ValueError(f"pins.{raw}: {self.chip.name} has no {want.get('function')} there; it can be GPIO_Output, GPIO_Input, GPIO_Analog"
                             + "".join(f", {u}_{ln}" for u, ln, _ in can))
        self._bus_pin(pin, hit, "you said so", **{k: v for k, v in more.items() if v is not None and k != "on"})

    def _own_pins(self) -> None:
        reset = (CHIPS.get(self.chip.name) or {}).get("reset_pin")
        for pin, net in self.wired.items():
            if not self._open(pin):
                continue
            crystal = next((f["ref"] for f in self.far[pin] if _head(f["ref"]) in ("Y", "X", "XTAL") or CRYSTAL.search(f["lib"])), None)
            if crystal:
                self.plan.left[pin] = f"{crystal}, the crystal"
            elif pin == reset:
                self.plan.left[pin] = "the reset pin"
            elif self.chip.family == "stm32" and pin in DEBUG:
                self.plan.left[pin] = f"{DEBUG[pin]}: the programmer's"
            elif self.S.supply(net) and not self._signal(net):
                self.plan.left[pin] = f"tied to {net}"
            elif any(_words(f["name"]) & USB for f in self.far[pin]) or _words(net) & USB and self.chip.family == "stm32" and pin in ("PA11", "PA12"):
                self.plan.left[pin] = "USB: needs a USB library, none is set up here"

    def _leds_buttons(self) -> None:
        leds, buttons = _leds_buttons(self.S, lambda pin: pin)
        for ref, d in sorted(leds.items()):
            if self._open(d["pin"]):
                self.take(d["pin"], "GPIO_Output", f"{ref} lights when {d['active']}", on=int(d["active"] == "high"), part=ref, kind="led")
        for ref, d in sorted(buttons.items()):
            pin = d["pin"]
            if not self._open(pin):
                continue
            idle = "up" if d["pressed"] == "low" else "down"
            pull = None if self.pulled(self.wired[pin]) == idle else idle
            if pull == "down" and self.chip.family == "avr":
                self.plan.problems.append(f"{ref} on {pin} is pressed high and nothing pulls it low: this chip can't, so fit a resistor to ground")
                pull = None
            self.take(pin, "GPIO_Input", f"{ref} pulls it {d['pressed']} when pressed", pull=pull, on=int(d["pressed"] == "high"), part=ref, kind="button")

    # -- buses
    def _wanted(self, pin: str) -> tuple[set, str]:
        """(the bus lines that the far end or the net's name asks for, who asks). A line that would drive against a far output, or
        listen to a far input, is not among them."""
        want, who = set(), ""
        chips = [f for f in self.far[pin] if not f["connector"]]
        for f in chips:
            words = _words(f["name"])
            got = {TOKENS[w] for w in words if w in TOKENS} | {("UART", FAR_UART[w]) for w in words if w in FAR_UART}
            if {"RO", "DI"} <= f["beside"] and f["beside"] & {"DE", "RE"}:      # an RS-485 driver
                got |= {("UART", "TX")} if "DI" in words else {("UART", "RX")} if "RO" in words else set()
            if any(cls == "UART" for cls, _ in got):    # a transceiver's TXD is an input: named from our side
                got |= {("UART", "TX"), ("UART", "RX")}
            if got:
                want |= got
                who = who or f"{f['at']} {f['name']}"
        words = _words(self.wired[pin].rsplit("/", 1)[-1])
        named = {TOKENS[w] for w in words if w in TOKENS}
        if words & set(FAR_UART):                       # whose TX a net named TX is, only the pin itself can say
            named |= {("UART", "TX"), ("UART", "RX")}
        who = who or (f"the net's name, {self.wired[pin]}" if named else "")
        want |= named
        if any(f["type"] in (*DRIVES, *OPEN) for f in chips):
            want -= {("UART", "TX"), ("SPI", "SCK"), ("SPI", "MOSI")}
        if chips and all(f["type"] == "input" for f in chips):
            want -= {("UART", "RX"), ("SPI", "MISO")}
        sides = {FAR_UART[w] for f in chips for w in _words(f["name"]) if w in FAR_UART} if all(f["type"] not in ("input", *DRIVES) for f in chips) else set()
        if len(sides) == 1:                             # no type says it: the far name does
            want -= {("UART", ln) for ln in ("TX", "RX") if ln not in sides}
        return want, who

    def _buses(self) -> None:
        units: dict = {}            # (unit, its remap on an F1) -> {line: [pins]}
        asked, can = {}, {}
        for pin in self.wired:
            if not self._open(pin):
                continue
            if can_bus := next((f for f in self.far[pin] if {"CANH", "CANL"} <= f["beside"] and _words(f["name"]) & set(FAR_UART)), None):
                self.undecided(pin, f"{can_bus['at']} {can_bus['name']}: CAN, which is not set up here")
                continue
            want, who = self._wanted(pin)
            if not want:
                continue
            asked[pin] = (want, who)
            said = _words(self.wired[pin].rsplit("/", 1)[-1])
            fits = [f for f in self.chip.functions(pin) if (_bus_class(f[0]), f[1]) in want]
            named = [f for f in fits if f[0] in said]
            can[pin] = named or fits
        for pin, d in self.plan.pins.items():           # the caller's own lines complete a bus as well
            if d.get("unit"):
                can[pin] = [(d["unit"], d["line"], d["how"])]
        for pin, fits in can.items():
            for f in fits:
                units.setdefault(self._unit(f), {}).setdefault(f[1], []).append(pin)

        def lines_of(unit) -> dict:
            """The unit's lines by pins still open, or settled by the caller for this very unit."""
            return {ln: free for ln, ps in units[unit].items()
                    if (free := [p for p in ps if self._open(p) or self.plan.pins.get(p, {}).get("unit") == unit[0]])}

        def whole(unit, lines) -> bool:
            return {"I2C": "SCL" in lines and "SDA" in lines, "SPI": "SCK" in lines and ("MOSI" in lines or "MISO" in lines),
                    "UART": bool(lines)}[_bus_class(unit[0])]
        # units with all their lines first, so that a serial port isn't made of two halves; the lower number of two that fit alike
        for need in (2, 1):
            for unit in sorted(units):
                lines = lines_of(unit)
                if len(lines) < need or not whole(unit, lines) or any(d.get("unit") == unit[0] and not d["why"] == "you said so" for d in self.plan.pins.values()):
                    continue
                if any(len(ps) > 1 for ps in lines.values()):
                    continue
                alike = {u for u in units if u[0] != unit[0] and set(lines_of(u)) >= set(lines) and all(lines[ln][0] in lines_of(u)[ln] for ln in lines)}
                others = sorted({u for u, _ in alike})
                for ln, (pin,) in lines.items():
                    if self._open(pin):
                        self._bus_pin(pin, next(f for f in can[pin] if self._unit(f) == unit and f[1] == ln),
                                      asked[pin][1] + (f" ({', '.join(others)} would do as well)" if others else ""))
        for pin in can:
            fits = [f"{u}_{ln} (also on {', '.join(p for p in units[self._unit((u, ln, how))][ln] if p != pin)})" for u, ln, how in can[pin]
                    if self._open(pin) and len(lines_of(self._unit((u, ln, how))).get(ln, ())) > 1]
            if fits:
                self.undecided(pin, f"{asked[pin][1]}: it could be {' or '.join(fits)}")
        self._not_a_bus(asked)

    def _unit(self, f) -> tuple:
        return f[0], f[2] if self.chip.facts.get("series") == "stm32f1" else None

    def _not_a_bus(self, asked: dict) -> None:
        """An I2C or serial line whose pin can't be one: said, not turned into a plain input or output."""
        lines = {ln for pin, (want, _) in asked.items() for cls, ln in want if cls == "I2C" and self._open(pin)}
        for pin, (want, who) in asked.items():
            if not self._open(pin):
                continue
            classes = {cls for cls, _ in want}
            if classes == {"I2C"} and len(lines) == 2 or classes == {"UART"}:
                wants = " or ".join(sorted({ln for _, ln in want}))
                self.undecided(pin, f"{who} asks for {wants} of {'an I2C bus' if classes == {'I2C'} else 'a serial port'}, "
                               f"which {pin} can't be together with the other lines")

    def _bus_pin(self, pin: str, f, why: str, **more) -> None:
        unit, line, how = f
        cls = _bus_class(unit)
        pull = None
        if cls == "I2C" and self.pulled(self.wired[pin]) != "up" or line == "RX":
            pull = "up"
        self.take(pin, f"{unit}_{line}", why, **{"pull": pull, "unit": unit, "line": line, "how": how, "open_drain": cls == "I2C", **more})

    # -- the rest
    def _by_type(self, pin: str) -> None:
        far = self.far[pin]
        chips = [f for f in far if not f["connector"]]
        types = {f["type"] for f in chips}
        amplifier = next((f for f in chips if f["type"] == "output" and f["lib"].startswith("Amplifier")), None)
        at = ", ".join(f"{f['at']} {f['name']}".strip() for f in far[:4]) or ", ".join(
            f"{r}.{p}" for r, p in self.S.others(self.wired[pin], self.S.gpio[pin][0])[:4])
        wiper = next((f for f in chips if "POTENTIOMETER" in f["lib"].upper() and f["num"] == "2"), None)
        if wiper and self._analog(pin):
            self.take(pin, "GPIO_Analog", f"{wiper['ref']}'s wiper")
        elif amplifier:
            self.undecided(pin, f"{amplifier['at']}, an amplifier's output: analog, or read as a level?")
        elif types & {*DRIVES, *OPEN}:
            driver = next(f for f in chips if f["type"] in (*DRIVES, *OPEN))
            pull = "up" if types & {"open_collector"} and self.pulled(self.wired[pin]) is None else None
            self.take(pin, "GPIO_Input", f"{driver['at']} {driver['name']} drives it", pull=pull)
        elif types == {"input"} and len(chips) < len(far):
            self.undecided(pin, f"{at}: the signal may come from the connector")
        elif types == {"input"}:
            self._output(pin, chips, at)
        else:
            self.undecided(pin, f"{at}: nothing says which way it goes" if at else "nothing says what is on it")

    def _output(self, pin: str, chips: list[dict], at: str) -> None:
        """An output starts at rest: where the board's resistor holds it, else where the far pins' names say inactive."""
        held = self.pulled(self.wired[pin])
        low = {bool("~{" in f["name"] or _words(f["name"]) & SELECT) for f in chips}
        inverted = next((f for f in chips if TURNED_ON_BY_LOW.search(f["says"]) and _words(f["name"]) & {"G", "B"}), None)
        if held:
            self.take(pin, "GPIO_Output", f"{at}: an input; rests {'high' if held == 'up' else 'low'}, as its resistor holds it", on=int(held == "down"))
        elif len(low) > 1:
            self.undecided(pin, f"{at}: inputs that are active at opposite levels, and no resistor holds it at one")
        elif inverted:
            self.undecided(pin, f"{inverted['at']}: {inverted['ref']} is switched on by a low, and no resistor holds it off")
        else:
            self.take(pin, "GPIO_Output", f"{at}: an input" + (", active low" if True in low else ""), on=int(True not in low))

    def _analog(self, pin: str) -> bool:
        sim = CHIPS.get(self.chip.name.lower())
        if sim:
            return pin in sim["adc"]["channels"]
        from .renode_parts import _alternates
        info = self.S.parts[self.S.mcu]
        return any(str(a).startswith("ADC") for a in _alternates(self.schematic, str(info.get("lib", ""))).get(self.S.gpio[pin][0], ()))

    def _check_buses(self) -> None:
        bare: dict = {}
        for pin, d in self.plan.pins.items():
            if d.get("open_drain") and d["net"] and self.pulled(d["net"]) != "up":
                bare.setdefault(d["unit"], []).append(f"{d['line']} ({pin})")
        self.plan.problems += [f"{unit}: no pull-up resistor to a rail on {' and '.join(at)}. The chip's own is switched on, too weak for "
                               "100 kHz on most boards: fit 4.7k" for unit, at in bare.items()]
        if self.chip.facts.get("series") == "stm32f1":
            self.plan.problems = [p.replace("The chip's own is switched on, too weak for 100 kHz on most boards", "This chip has none of its own there")
                                  for p in self.plan.problems]
        if self.chip.name == "atmega328p" and any(d.get("unit") == "SPI0" for d in self.plan.pins.values()):
            if not self.free_select():
                self.plan.problems.append(f"PB2 is on {self.wired['PB2']}: while it is low the chip can't be the SPI master, and spi_transfer returns false")

    def free_select(self) -> bool:
        """Whether an ATmega's PB2 may be driven, as its SPI wants: nothing else is on it, or it is an output anyway."""
        return "PB2" not in self.wired or self.plan.pins.get("PB2", {}).get("function") == "GPIO_Output"

    def _name(self) -> None:
        """Each GPIO pin's name in the program: its net's, or its part's where KiCad named the net."""
        taken = set()
        for pin, d in sorted(self.plan.pins.items(), key=lambda x: _order(x[0])):
            net = d["net"].rsplit("/", 1)[-1]
            auto = not net or net.startswith(("Net-(", "unconnected-", "NetName"))
            d["label"] = d.get("label") or (net if not auto else d.get("part"))
            name = re.sub(r"\W+", "_", str(d["label"] or pin).replace("~{", "").replace("+", "P"), flags=re.ASCII).strip("_").upper() or pin
            name = name if name not in taken | TAKEN_NAMES else f"{name}_{pin.replace('.', '_')}"
            taken.add(name)
            d["name"] = f"PIN_{name}"


def _order(pin: str) -> tuple:
    m = re.match(r"(\D+)(\d+)", pin)
    return m[1], int(m[2])


def plan_pins(S: _Sch, chip: Chip, schematic: str, settled: dict | None = None) -> Plan:
    """The firmware's use of each wired pin. settled: {pin: function or {function, label, pull, on}} from the caller."""
    if settled is not None and not isinstance(settled, dict):
        raise TypeError("pins must be {pin: function}, like {'PA3': 'GPIO_Output', 'PC10': 'UART4_TX'}")
    return _Reader(S, chip, schematic).read(settled or {})


def units(plan: Plan, bus: str) -> list[str]:
    """The plan's units of a bus class, in the order the program numbers them."""
    return sorted({d["unit"] for d in plan.pins.values() if d.get("unit") and _bus_class(d["unit"]) == bus})
