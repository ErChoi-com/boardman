"""What goes into the board and what comes out of it, as the bench has it: a press, a voltage, a USB report, a lamp, a serial line."""
from __future__ import annotations

from ..events import GIVEN, SHOWN, Batch, Event
from ..source import Source

CLOCK_S = 1e-3                  # the simulators tell when a lamp or a report was in steps of their clock, this long at most
MARK = 8                        # characters of a button's name
LONGEST = 60                    # characters of a serial line told
GIVES = {"button": "part", "part": "part", "turn": "part", "input": "net", "text": "in", "usb": "in"}


class OutsideSource(Source):
    order = 10

    @classmethod
    def fits(cls, run):
        return True

    def open(self):
        b = self.run.bench
        self.plan, self.new = b.plan, []
        last = b.usb.out["reports"][-1:] if b.plan["usb"] else []
        self.uart, self.line = b.uart_since({})[1], {"usb": self._numbers(last[0]) if last else {}}
        self.usb, self.lamps = b.usb_total, b.led_events[-1:]
        self.loads = self._loads()

    def close(self):
        pass

    def given(self, address, value):
        head, _, name = address.partition(":")
        what = name.partition("/")[0]
        pin = self.plan["pins"].get(what) if head == "pin" else None
        name = pin["net"].lstrip("/") if pin else name or head
        if head == "button":                    # with what is written on it, where that is short
            mark = next((str(b["label"]) for b in self.plan["buttons"] if b["id"] == what), "")
            name += f" ({mark})" if 0 < len(mark) <= MARK and mark != name else ""
        say = {"button": f"{name} is {'pressed' if value else 'let go'}", "text": f"The computer sends {str(value)[:LONGEST]!r}", "usb": f"The computer sends {str(value)[:LONGEST]}",
               "turn": f"{name} is turned by {value}"}.get(head) or (
            f"{name} is let go" if value is None else f"{name} gets a wave" if isinstance(value, dict) else f"{name} is held {'high' if value else 'low'}" if pin
            else f"{name} is set to {value:g}{' V' if head in ('input', 'supply') else ''}")
        place = f"net:{name}" if pin else "in:usb" if head == "usb" else f"{GIVES[head]}:{what}" if head in GIVES else address
        self.new.append(Event(GIVEN, place, self.run.bench.t, say, value=None if isinstance(value, dict) else value, gives=(place, f"put:{place}")))

    def _loads(self) -> dict:
        return {ref: -d["drive"] if d.get("reversed") else d["drive"] for ref, d in self.run.bench.last.get("loads", {}).items()}

    def take(self):
        b, out = self.run.bench, Batch(self.new)
        self.new = []
        for d in self._reports():
            now = self._numbers(d)
            moved = {k: v for k, v in now.items() if self.line["usb"].get(k, 0) != v}
            self.line["usb"] = now
            what = ", ".join(f"{k} = {v:g}" for k, v in moved.items()) or d["data"]
            out.events.append(Event(SHOWN, "out:usb", d["t"], f"The computer gets a USB report: {what}", value=d["data"], needs=("out:usb",), late=CLOCK_S))
        i = next((k + 1 for k in range(len(b.led_events) - 1, -1, -1) if self.lamps and b.led_events[k] is self.lamps[0]), 0)
        for d in b.led_events[i:]:
            pin = next((x["pin"] for x in self.plan["leds"] if x["id"] == d["led"]), None)
            out.events.append(Event(SHOWN, f"part:{d['led']}", d["t"], f"{d['led']} goes {'on' if d['on'] else 'off'}", value=bool(d["on"]), late=CLOCK_S,
                                    needs=(f"pin:{pin}",), gives=(f"part:{d['led']}",)))
        self.lamps = b.led_events[-1:]
        loads = self._loads()
        for ref, drive in loads.items():
            if abs(drive - self.loads.get(ref, 0)) > 0.01:
                pin = b.last["loads"][ref]["pin"]
                out.events.append(Event(SHOWN, f"part:{ref}", None, f"{ref} is driven at {abs(drive):.0%}{' backwards' if drive < 0 else ''}", value=drive, needs=(f"pin:{pin}", *self._drivers(pin)), gives=(f"part:{ref}",)))
        self.loads = loads
        text, self.uart = b.uart_since(self.uart)
        for uart, new in text.items():
            *whole, self.line[uart] = (self.line.get(uart, "") + new).split("\n")
            for ln in filter(str.strip, whole):
                out.events.append(Event(SHOWN, f"out:{uart}", None, f"{uart} prints {ln.strip()[:LONGEST]}", value=ln.strip(), needs=(f"out:{uart}",)))
        out.now = {**{f"part:{k}": float(d.get("duty", d.get("on") or 0)) for k, d in b.last.get("leds", {}).items()}, **{f"part:{k}": v for k, v in loads.items()},
                   **{f"part:{k}": float(v) for k, v in b.pressed.items()}}
        return out

    @staticmethod
    def _numbers(report: dict) -> dict:
        return {k: v for k, v in (report.get("fields") or {}).items() if isinstance(v, (int, float))}

    def _drivers(self, pin: str) -> tuple:
        timer = (self.plan["pins"][pin]["timer"] or str(self.run.bench.last["pins"].get(pin, {}).get("timer") or "").split(" "))[0]
        return (f"out:{timer}",) if timer else ()

    def _reports(self) -> list:
        """The reports since the last time; those that repeat the one before aren't listed."""
        b = self.run.bench
        if not b.plan["usb"]:
            return []
        n, self.usb = b.usb_total - self.usb, b.usb_total
        first = next((e["t"] for e in b.usb_events[-n:]), None) if n > 0 else None
        return [] if first is None else [r for r in b.usb.out["reports"] if r["t"] >= first]
