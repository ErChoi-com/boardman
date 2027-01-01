"""Everything on a board and in its program that a bench element can be joined to, each with one address.

    button:SW5            a switch: read whether it is pressed, or press it
    input:STICK_X         an analog input's volts: what the outside puts on the net
    pin:PB8               a pin's level; written, it is held high (true), low (false) or let go (null)
    duty:PA6  hz:PA6  pulse:PA6    a PWM's share of time high, its frequency, its pulse in microseconds
    led:D2  load:M1       an LED's light and a switched load's drive, 0 to 1
    volts:+5V  amps:M1    the circuit's own voltages and currents, from ngspice: nothing without a co-simulation
    supply                the volts the board is fed, in a co-simulation
    part:U2/Temperature   a value of a simulated part (a sensor's reading)
    screen:U3             what a display shows
    turn:EN1              a rotary encoder; written, it is turned by so many steps
    text:usart1           a serial port's text; written, it is typed in
    print:usart1/temp     the number the firmware last printed after a name ("temp=21.5"), or a column of numbers
    var:counter  var:gain:f32      a variable of the firmware
    usb:X  usb:out        a field of the last USB report; the host's own report, as hex

describe() says what one is, read() and write() use it, `offered` lists those there are. A value's source is part of
its description: what is an ideal input, what the firmware does, what the circuit does. Nothing here knows of the page.
"""
from __future__ import annotations

import math
import re
import struct

from .bench import by_name, is_pressed
from .elf_info import OBJECT, read_elf

NUMBER = re.compile(r"(?<![\w.])((?:[A-Za-z_]\w*)(?:[ ./-][A-Za-z_]\w*){0,2})\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)(?![\w.]*[xX])"
                    r"\s*(%|°C|°F|deg|[CFVA](?!\w)|mV(?!\w)|mA(?!\w)|rpm(?!\w)|k?Hz(?!\w)|[mu]?s(?!\w)|[cm]?m(?!\w)|h?Pa(?!\w)|lu?x(?!\w)|g(?!\w)|dps(?!\w))?(?!\s*[:=])", re.I)
LONE = re.compile(r"\s*([A-Za-z_]\w*(?: [A-Za-z_]\w*){0,2})\s+([-+]?\d+(?:\.\d+)?)\s*(%|°?[CF]|[VA]|mV|mA|rpm|k?Hz|[mu]?s)?\s*")     # "position 5", a line of its own
COLUMNS = re.compile(r"\s*[-+]?\d+(?:\.\d+)?(?:[\s,;]+[-+]?\d+(?:\.\d+)?)*\s*")
UNITS = {"c": "°C", "°c": "°C", "f": "°F", "deg": "°", "lx": "lux"}
SHORT = {"LED", "USB", "PWM", "ADC", "RGB", "PIR", "SDA", "SCL", "NTC", "LDR", "ESC", "IRQ", "GPS", "CAN", "RTC", "IMU"}      # stay in capitals
MOST_PRINTED = 64                   # names kept of what the firmware prints
TYPES = {"u8": ("<B", 1), "i8": ("<b", 1), "u16": ("<H", 2), "i16": ("<h", 2), "u32": ("<I", 4), "i32": ("<i", 4), "f32": ("<f", 4),
         "f64": ("<d", 8), "u64": ("<Q", 8), "i64": ("<q", 8)}
BY_SIZE = {1: "u8", 2: "u16", 4: "u32", 8: "u64"}
MOST_VARIABLES = 400
MOST_TURN = 24                      # steps of an encoder in one go
TURN_EDGE_S = 0.002                 # between two of its edges, as fast as a hand turns one
TYPE_AT_ONCE = 256                  # characters of one write into a serial port
IDEAL, FIRMWARE, CIRCUIT, MODEL = "ideal input", "firmware", "circuit", "simulated part"
# what a simulated part's values are called in Renode -> (unit, from, to), for the ones whose range isn't the part's own
QUANTITIES = (("temperature", "°C", -40, 125), ("humidity", "%", 0, 100), ("pressure", "hPa", 300, 1100), ("acceleration", "g", -4, 4),
              ("angularrate", "°/s", -250, 250), ("magneticflux", "nT", -100000, 100000), ("voltage", "V", 0, 5), ("current", "A", 0, 3),
              ("distance", "mm", 0, 4000), ("illuminance", "lux", 0, 10000), ("light", "lux", 0, 10000))


def quantity(name: str) -> tuple:
    """(unit, from, to) of a sensor's value by its name; no unit and 0 to 100 when the name says nothing."""
    n = re.sub(r"[^a-z]", "", name.lower())
    return next(((u, lo, hi) for q, u, lo, hi in QUANTITIES if q in n), ("", 0, 100))


class Printed:
    """The numbers in what the firmware prints: name=value anywhere in a line, lines of nothing but numbers, or a name and
    its number alone on a line, once it comes a second time: a banner comes once."""

    def __init__(self):
        self.values: dict[str, tuple] = {}      # 'usart1/temp' -> (number, unit)
        self._rest: dict[str, str] = {}
        self._lone: set = set()

    def feed(self, uart: str, text: str):
        *lines, rest = (self._rest.get(uart, "") + text).split("\n")
        self._rest[uart] = rest[-1000:]
        for line in lines:
            if COLUMNS.fullmatch(line):
                for i, n in enumerate(re.findall(r"[-+]?\d+(?:\.\d+)?", line)):
                    self._keep(f"{uart}/column {i + 1}", n, "")
                continue
            if m := LONE.fullmatch(line):
                if (uart, m[1]) in self._lone:
                    self._keep(f"{uart}/{m[1]}", m[2], UNITS.get((m[3] or "").lower(), m[3] or ""))
                if len(self._lone) < MOST_PRINTED:
                    self._lone.add((uart, m[1]))
                continue
            for name, n, unit in NUMBER.findall(line):
                self._keep(f"{uart}/{name}", n, UNITS.get(unit.lower(), unit))

    def _keep(self, key: str, number: str, unit: str):
        if (key in self.values or len(self.values) < MOST_PRINTED) and math.isfinite(float(number)):
            self.values[key] = (float(number), unit)


def pretty(net: str) -> str:
    """A net's or a part value's name as people read it: STICK2 -> Stick 2, BTN_A -> A, /mcu/LED_STATUS -> LED status."""
    name = str(net).rsplit("/", 1)[-1].replace("{slash}", "/").replace("~{", "").strip("~{}").replace("}", "")
    if name.startswith("Net-("):
        return name[5:].rstrip(")")
    name = re.sub(r"^(?:BTN|BUTTON|KEY|SW)[_\s-]+(?=\w)", "", name, flags=re.I)
    words = [w for part in re.split(r"[_\s]+", name) for w in re.findall(r"^[A-Za-z]{3,}(?=\d+$)|\d+$|^\D\S*$|^\S+$", part) or [part]]
    text = " ".join(w if len(w) < 3 or w.upper() in SHORT or re.search(r"\d", w) else w.lower() for w in words if w)
    return text[:1].upper() + text[1:]


def meta(kind: str, title: str, *, unit: str = "", least=None, most=None, way: str = "out", live: str | None = None, circuit: str | None = None, **more) -> dict:
    return {"type": kind, "title": title, "unit": unit, "min": least, "max": most, "way": way, "live": live, "circuit": circuit, **more}


class Signals:
    """The addresses of one bench. bench: bench.Bench; circuit: the cosim.Cosim the board runs in, when it does."""

    def __init__(self, bench, circuit=None, run=None):
        self.bench, self.circuit = bench, circuit
        self.run = run or bench.run     # lets the board run a moment, for an encoder's edges
        self.plan = bench.plan
        self.printed = Printed()
        self._elf = None
        self.turned: dict = {}          # encoder -> the steps it was turned

    # -- the parts of an address
    def _pin(self, name: str) -> str:
        if name in self.plan["pins"]:
            return name
        for pin, q in self.plan["pins"].items():
            if q["net"].lstrip("/") == name.lstrip("/"):
                return pin
        raise KeyError(f"no wired pin or net {name!r} on {self.plan['mcu']}")

    @staticmethod
    def _of(rows: list, name: str, what: str, *keys) -> dict:
        if r := by_name(rows, name, what, *[k for k in keys if k != "label"], label="label" if "label" in keys else None):
            return r
        raise KeyError(f"no {what} {name!r}; there are {', '.join(str(r[keys[0]]) for r in rows) or 'none'}")

    def _variable(self, name: str) -> tuple[int, str]:
        """(address, type) of 'gain', 'gain:f32' or 'adc+2:u16'."""
        at, _, kind = name.partition(":")
        if self._elf is None:
            self._elf = read_elf(self.bench.elf)
        address = self._elf.address(at)
        s = self._elf.near(address)
        kind = kind or BY_SIZE.get(s[0].size if s and not s[1] else 0, "u32")
        if kind not in TYPES:
            raise ValueError(f"{name}: a type is one of {', '.join(TYPES)}")
        return address, kind

    # -- what the board is like, for bench_suggest
    can_circuit = True                  # whether there is an ngspice for it; bench_desk says so

    def encoders(self) -> list[dict]:
        return self.plan["encoders"]

    def encoders_pushes(self) -> list[str]:
        return [e["press"] for e in self.plan["encoders"] if e["press"]]

    def part_kind(self, ref: str | None) -> str:
        return self.plan["kinds"].get(ref, "").upper()

    def on_simulated(self, pin: str) -> bool:
        """Whether a simulated part or an encoder is on this pin: what is there is no lamp or switch."""
        q = self.plan["pins"][pin]
        return bool(set(q["parts"]) & {d["ref"] for d in [*self.plan["parts"], *self.plan["screens"]]}
                    | ({pin} & {e[x] for e in self.plan["encoders"] if not e["part"] for x in ("a", "b")}))

    # -- what there is
    def describe(self, addr: str) -> dict:
        """What this address is: type, title, unit, range, whether it can be set, and where its value comes from in each mode
        (None: nothing there). KeyError or ValueError says why there is no such thing."""
        head, _, name = addr.partition(":")
        p, vref = self.plan, self.plan["vref"]
        if head == "supply" and not name:
            return meta("number", "Supply", unit="V", least=0, most=6, way="in", circuit=CIRCUIT)
        if head == "button":
            b = self._of(p["buttons"], name, "button", "id", "net", "label")
            return meta("switch", b["label"] or b["ref"], way="both", live=IDEAL, circuit=CIRCUIT, part=b["ref"])
        if head == "input":
            a = self._of(p["analog"], name, "analog input", "net", "pin")
            return meta("number", pretty(a["net"]), unit="V", least=0, most=vref, way="both", live=IDEAL, circuit=CIRCUIT, part=a["part"])
        if head == "setup":
            return meta("setup", self._pin(name), live=FIRMWARE, circuit=FIRMWARE)
        if head in ("pin", "duty", "hz", "pulse"):
            q = p["pins"][self._pin(name)]
            title = pretty(q["net"])
            if head == "pin":
                return meta("level", title, least=0, most=1, way="both" if any(d["pin"] == q["pin"] for d in p["digital"]) else "out", live=FIRMWARE, circuit=FIRMWARE, pin=q["pin"])
            unit, most = {"duty": ("%", 100), "hz": ("Hz", None), "pulse": ("us", None)}[head]
            return meta("number", title, unit=unit, least=0, most=most, live=FIRMWARE, circuit=FIRMWARE, pin=q["pin"])
        if head == "led":
            d = self._of(p["leds"] + [{**r, "id": r["ref"]} for r in p["rail_leds"]], name, "LED", "id")
            return meta("number", f"{d['ref']} {d['colour']}", least=0, most=1, live=FIRMWARE, circuit=FIRMWARE, colour=d["colour"], part=d["ref"])
        if head == "load":
            d = self._of(p["loads"], name, "switched load", "ref")
            return meta("number", d["value"] or d["ref"], least=0, most=1, live=FIRMWARE, circuit=FIRMWARE, part=d["ref"], what=d["kind"])
        if head == "volts":
            if name not in self.nets():
                raise KeyError(f"no net {name!r} on this board")
            return meta("number", name, unit="V", circuit=CIRCUIT)
        if head == "amps":
            c = self.circuit
            if c and name not in c.board.currents:
                raise KeyError(f"no measured current {name!r}; there are {', '.join(c.board.currents) or 'none'}")
            return meta("number", f"{name} current", unit="A", circuit=CIRCUIT)
        if head == "part":
            ref, _, what = name.partition("/")
            have = self.bench.parts().get(ref)
            if not have or what not in have["values"]:
                raise KeyError(f"no simulated part with a value {name!r}; there are " + (", ".join(f"{r}/{v}" for r, d in self.bench.parts().items() for v in d["values"]) or "none"))
            unit, lo, hi = quantity(what)
            return meta("number", pretty(what), unit=unit, least=lo, most=hi, way="both", live=MODEL, circuit=MODEL, part=ref)
        if head == "turn":
            e = self._of(p["encoders"], name, "encoder", "id")
            return meta("turn", e["title"], way="both", live=IDEAL, circuit=IDEAL, part=e["id"])
        if head == "screen":
            d = self._of(p.get("screens", []), name, "display", "ref")
            return meta("screen", d["value"] or d["ref"], live=FIRMWARE, circuit=FIRMWARE, part=d["ref"], columns=d["columns"], rows=d["rows"], looks=d["looks"])
        if head == "text":
            if name not in p["uarts"]:
                raise KeyError(f"no serial port {name!r}; there are {', '.join(p['uarts'])}")
            return meta("text", f"Serial ({name})", way="both", live=FIRMWARE, circuit=FIRMWARE)
        if head == "print":
            uart, _, what = name.partition("/")
            if uart not in p["uarts"] or not what:
                raise KeyError(f"print:<serial port>/<name>; the ports are {', '.join(p['uarts'])}")
            unit = self.printed.values.get(name, (0, ""))[1]
            return meta("number", what, unit=unit, **({"least": 0, "most": 100} if unit == "%" else {}), live=FIRMWARE, circuit=FIRMWARE)
        if head == "var":
            _, kind = self._variable(name)
            return meta("number", name.partition(":")[0], way="both", live=FIRMWARE, circuit=FIRMWARE, as_type=kind)
        if head == "usb" and p["usb"]:
            if name == "out":
                return meta("text", "Report to the board", way="in", live=IDEAL, circuit=IDEAL)
            if name == "state":
                return meta("setup", "USB host", live=FIRMWARE, circuit=FIRMWARE)
            return meta("number", name, live=FIRMWARE, circuit=FIRMWARE)
        raise KeyError(f"{addr!r} is nothing on this board")

    def whole(self, what: str) -> list[str]:
        """The addresses of an element that shows all of something."""
        p = self.plan
        if what == "board":
            return [*(f"button:{b['id']}" for b in p["buttons"]), *(f"led:{d['id']}" for d in p["leds"]), *(f"led:{d['ref']}" for d in p["rail_leds"]),
                    *(f"load:{d['ref']}" for d in p["loads"]), *(f"input:{st[x]}" for st in p["sticks"] for x in ("x", "y"))]
        if what == "pins":
            return [f"{h}:{x}" for x in p["pins"] for h in ("setup", "pin")]
        return ["usb:state"]

    def nets(self) -> list[str]:
        """The board's nets that a circuit could tell the volts of."""
        if not hasattr(self, "_nets"):
            from ..sch.netlist import parts_and_nets
            self._nets = sorted({n.lstrip("/") for n, pins in parts_and_nets(self.bench.schematic)[1].items()
                                 if len(pins) > 1 and not n.startswith("unconnected-") and n.lstrip("/").upper() != "GND"})
        return self._nets

    def offered(self) -> list[dict]:
        """Every address to choose from, with its description and the group to list it under."""
        p, out = self.plan, []

        def add(group: str, addrs):
            for a in addrs:
                try:
                    out.append({"to": a, "group": group, **self.describe(a)})
                except (KeyError, ValueError):
                    continue
        add("Buttons and switches", [f"button:{b['id']}" for b in p["buttons"]])
        add("Encoders", [f"turn:{e['id']}" for e in p["encoders"]])
        add("Analog inputs", [f"input:{a['net']}" for a in p["analog"]])
        add("Sensors and parts", [f"part:{ref}/{v}" for ref, d in self.bench.parts().items() for v in d["values"]])
        add("Lights and loads", [*(f"led:{d['id']}" for d in p["leds"]), *(f"led:{d['ref']}" for d in p["rail_leds"]), *(f"load:{d['ref']}" for d in p["loads"])])
        add("Displays", [f"screen:{d['ref']}" for d in p.get("screens", [])])
        add("Printed by the firmware", [f"print:{k}" for k in self.printed.values])
        add("Serial ports", [f"text:{u}" for u in p["firmware_uarts"] or p["uarts"]])
        if p["usb"]:
            report = self.bench.state().get("usb", {}).get("report") or {}
            add("USB", ["usb:out", *(f"usb:{f}" for f, v in (report.get("fields") or {}).items() if isinstance(v, (int, float)))])
        add("Pins", [f"pin:{x}" for x in p["pins"]])
        add("PWM", [f"{h}:{x}" for x, q in self.bench.last.get("pins", {}).items() if q.get("duty") is not None for h in ("duty", "hz", "pulse")])
        add("Circuit", ["supply", *(f"volts:{n}" for n in self.nets()), *(f"amps:{c}" for c in (self.circuit.board.currents if self.circuit else [d["ref"] for d in p["loads"] if d["kind"] == "motor"]))])
        add("Firmware variables", [f"var:{n}" for n in self.variables()])
        return out

    def variables(self) -> list[str]:
        """The firmware's own variables of a size a number has."""
        try:
            if self._elf is None:
                self._elf = read_elf(self.bench.elf)
        except (ValueError, OSError):
            return []
        ram = [s.name for s in self._elf.symbols.values() if s.kind == OBJECT and s.size in BY_SIZE and s.address >= 0x800000 and not s.address >> 24 == 0x08 and not s.name.startswith("_")]
        return sorted(ram, key=str.lower)[:MOST_VARIABLES]

    def address_of(self, name: str) -> str:
        """The address of an input by its bare name: a button's, an analog net's or a pin's, as Bench.set takes them."""
        kind, row = self.bench._find(name)
        return {"button": f"button:{row['id']}", "analog": f"input:{row.get('net')}", "digital": f"pin:{row['pin']}"}[kind]

    # -- reading
    def of_slice(self, addrs, vectors: dict) -> dict:
        """{address: value} of the voltages and currents among them, in one slice of the co-simulation."""
        out = {}
        for a in addrs:
            head, _, name = a.partition(":")
            if head in ("input", "volts", "amps"):
                try:
                    out[a] = self._circuit(vectors, head, name)
                except (KeyError, ValueError):
                    continue
        return {a: v for a, v in out.items() if v is not None}

    def read(self, addrs) -> dict:
        """{address: value} now; an address that says nothing in this mode is left out. In a co-simulation a voltage or a
        current is [last, least, most] over the slice, since it moves within one."""
        s, out, memory = self.bench.last, {}, []
        pins, report = s.get("pins", {}), None
        latest = self.circuit.trace[-1:] if self.circuit else []       # one look: the circuit's own thread goes on meanwhile
        slice_ = latest[0]["v"] if latest else {}
        for a in addrs:
            head, _, name = a.partition(":")
            try:
                if head == "button":
                    v = self.bench.pressed[self._of(self.plan["buttons"], name, "button", "id", "net", "label")["id"]]
                elif head in ("input", "volts", "amps") and self.circuit:
                    v = self._circuit(slice_, head, name)
                elif head == "input":
                    v = self.bench.volts[self._of(self.plan["analog"], name, "analog input", "net", "pin")["pin"]]
                elif head in ("pin", "duty", "hz", "pulse"):
                    v = self._of_pin(head, pins.get(self._pin(name), {}))
                elif head == "setup":
                    q = pins.get(self._pin(name), {})
                    v = {k: q[k] for k in ("mode", "pull", "timer", "volts") if q.get(k) is not None}
                elif head == "led":
                    d = s.get("leds", {}).get(name) or {}
                    v = float(d.get("duty", 1.0 if d.get("on") else 0.0))
                elif head == "supply":
                    v = self.circuit.fed() if self.circuit else None
                elif head == "turn":
                    v = self.turned.get(name, 0)
                elif head == "load":
                    v = (s.get("loads", {}).get(name) or {}).get("drive")
                elif head == "print":
                    v = self.printed.values.get(name, (None,))[0]
                elif head == "var":
                    memory.append((a, *self._variable(name)))
                    continue
                elif head == "part":
                    ref, _, what = name.partition("/")
                    v = self.bench.parts()[ref]["values"].get(what)
                elif head == "screen":
                    v = (s.get("screens") or {}).get(name)
                elif head == "usb" and name == "state":
                    u = self.bench.state().get("usb") or {}
                    v = {"configured": u.get("configured", False), "interfaces": u.get("interfaces", []), "errors": u.get("errors", []), "fields": (u.get("report") or {}).get("fields")}
                elif head == "usb" and name != "out":
                    if report is None:
                        report = ((self.bench.state().get("usb") or {}).get("report") or {}).get("fields") or {}
                    v = report.get(name)
                    v = v if isinstance(v, (int, float)) else None
                else:
                    continue
            except (KeyError, ValueError, IndexError):
                continue
            if v is not None:
                out[a] = v
        if memory:
            data = self.bench.peek_all([(at, TYPES[t][1]) for _, at, t in memory])
            for (a, _, t), raw in zip(memory, data):
                v, = struct.unpack(TYPES[t][0], raw)
                out[a] = v if v == v and abs(v) != float("inf") else None
        return out

    def _circuit(self, vectors: dict, head: str, name: str):
        c = self.circuit
        if head == "amps":
            key = f"i({c.board.currents[name]})"
        else:
            if head == "input":
                name = self._of(self.plan["analog"], name, "analog input", "net", "pin")["net"]
            key = f"v({c.node(name)})"
        v = vectors.get(key)
        return None if v is None else [_short(v[k]) for k in ("last", "min", "max")]

    def _of_pin(self, head: str, q: dict):
        duty = q.get("duty")
        if head == "pin":
            return duty if duty is not None else q.get("level")
        if duty is None:
            return None
        if head == "duty":
            return round(duty * 100, 3)
        hz = q.get("hz") or self.bench.pwm_hz(q.get("timer"))
        if not hz:
            return None
        return round(hz, 3) if head == "hz" else round(duty / hz * 1e6, 2)

    # -- writing
    def write(self, addr: str, v) -> None:
        """Set it, in the mode the bench is in. ValueError: not a value it takes, or it can't be set."""
        head, _, name = addr.partition(":")
        d = self.describe(addr)
        if d["way"] == "out":
            raise ValueError(f"{addr} can only be watched")
        c = self.circuit
        if d["type"] == "number" and (isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(v) == float("inf")):
            raise ValueError(f"{addr} takes a number, got {v!r}")
        if head == "button":
            ref = self._of(self.plan["buttons"], name, "button", "id", "net", "label")["id"]
            down = is_pressed(next(b for b in self.plan["buttons"] if b["id"] == ref), v)
            c.press(ref, down) if c else self.bench.press(ref, down)
        elif head == "input":
            net = self._of(self.plan["analog"], name, "analog input", "net", "pin")["net"]
            if not 0 <= v <= self.plan["vref"]:
                raise ValueError(f"{addr}: 0 to {self.plan['vref']:g} V, got {v:g}")
            c.put(net, float(v)) if c else self.bench.set(net, float(v))
        elif head == "pin":
            pin, level = self._pin(name), None if v is None else bool(v)
            if c:
                c.put(self.plan["pins"][pin]["net"], None if level is None else level * c.supply_volts())
            else:
                self.bench.set(pin, "auto" if level is None else "high" if level else "low")
        elif head == "supply":
            if not c:
                raise ValueError("the supply only counts in the circuit")
            c.supply(float(v))
        elif head == "part":
            ref, _, what = name.partition("/")
            self.bench.set_part(ref, what, v)
        elif head == "turn":
            self._turn(self._of(self.plan["encoders"], name, "encoder", "id"), v)
        elif head == "text":
            self.bench.uart_write(name, str(v)[:TYPE_AT_ONCE])
        elif head == "var":
            at, t = self._variable(name)
            try:
                raw = struct.pack(TYPES[t][0], float(v) if t.startswith("f") else int(v))
            except (struct.error, OverflowError):
                raise ValueError(f"{addr} is {t}: {v:g} doesn't fit") from None
            self.bench.write_memory(at, raw)
        elif head == "usb":
            self.bench.usb_report(str(v))

    def _turn(self, e: dict, steps):
        """An encoder turned by so many steps, one full cycle of A and B each: A leads when it goes up."""
        if isinstance(steps, bool) or not isinstance(steps, int) or abs(steps) > MOST_TURN:
            raise ValueError(f"turn takes a whole number of steps, at most {MOST_TURN} at once, got {steps!r}")
        first, second = ("a", "b") if steps > 0 else ("b", "a")
        up = bool(e["part"])
        for _ in range(abs(steps)):
            # an encoder's contacts are open at rest, pulled up; a chip's inputs rest at 0
            for line, level in ((first, up), (second, up), (first, not up), (second, not up)):
                if e["part"]:
                    self.bench.set_part(e["part"], e[line], level)
                elif self.circuit:
                    self.circuit.put(self.plan["pins"][e[line]]["net"], level * self.circuit.supply_volts())
                else:
                    self.bench.set(e[line], "high" if level else "low")
                self.run(TURN_EDGE_S)
        self.turned[e["id"]] = self.turned.get(e["id"], 0) + steps


def _short(x: float) -> float:
    """Enough digits for a screen: 0.1 mV, 1 uA."""
    return round(x, 4) if abs(x) >= 1 else round(x, 7)
