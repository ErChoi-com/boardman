"""USB for the STM32F042 / F072 and the chips of own_chips that have it: the lines that add boardman's USB device and host to a
board's Renode machine, and what the host saw, read back.

Renode's STM32F0 files only tag the USB peripheral. The overlay puts BoardmanStm32Usb.cs in its
place, with the oscillator it runs from, and connects BoardmanUsbHost.cs, which does what a PC does:
reset, enumeration, polling every IN endpoint at its interval. The host is also a UART in Renode
(HOST), so a CDC device's serial data is read and typed like any other UART's.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import hid_report, own_chips

HOST = "usbHost"
USBIP = "usbIp"                 # the USB/IP server that can take the host's place (bench.Bench.usbip)
MODELS = Path(__file__).parents[1] / "data" / "renode"
SOURCES = ("BoardmanUsbDevice.cs", "BoardmanStm32F0Hsi48.cs", "BoardmanStm32Usb.cs", "BoardmanUsbHost.cs", "BoardmanUsbIp.cs")     # the last two name the device
CPUS = ("stm32f042", "stm32f072")       # the STM32F0 with a USB peripheral and a Renode CPU file
DM, DP = "PA11", "PA12"
CLASSES = {0x02: "CDC", 0x03: "HID", 0x08: "mass storage", 0x0A: "CDC data", 0xFF: "vendor"}
LIMITS = ("USB: a full-speed device on a simulated host. Not simulated: isochronous and double-buffered endpoints, "
          "alternate settings, classes other than HID and one CDC serial port, link power management, "
          "charger detection, bit errors and the cable; the host starts when the firmware "
          "turns the D+ pull-up on, whatever VBUS is.")

KEEP = 2000                     # reports, output reports and errors kept, each

_HOST = f"""{HOST}: USB.BoardmanUsbHost @ sysbus
    device: %(device)s

{USBIP}: USB.BoardmanUsbIp @ sysbus
    device: %(device)s
"""
_LINES = """usb_pma: Memory.ArrayMemory @ sysbus 0x40006000
    size: 1024

usb: USB.BoardmanStm32Usb @ sysbus 0x40005C00
    packetMemory: usb_pma
    IRQ -> nvic@31

hsi48: Miscellaneous.BoardmanStm32F0Hsi48 @ sysbus
    rcc: rcc

""" + _HOST % {"device": "usb"}


def overlay(cpu: str, fw_pins: dict, wired, usb_pins=()) -> dict | None:
    """{lines, includes} for a board whose MCU's USB is in use, else None. fw_pins: the pin file's
    pins; without one, D- and D+ both going somewhere (`wired`, pin names) counts as in use.
    A chip of own_chips brings its USB device with it, on pins of their own: usb_pins, those of them that go somewhere."""
    if device := next(iter(own_chips.index().get(cpu, {}).get("usb", ())), None):
        if not {"D+", "D-"} <= set(usb_pins):
            return None
        return {"lines": [*(_HOST % {"device": device}).split("\n"), *own_chips.CABLE], "includes": [(MODELS / s).resolve().as_posix() for s in SOURCES[-2:]]}
    if cpu not in CPUS:
        return None
    if fw_pins:
        if not any(re.search("USB", str(d.get("function") or ""), re.I) for d in fw_pins.values()):
            return None
    elif not {DM, DP} <= set(wired):
        return None
    return {"lines": _LINES.split("\n"), "includes": [(MODELS / s).resolve().as_posix() for s in SOURCES]}


def output_report(data) -> str:
    """The hex the host's SendReport takes, from bytes, a list of byte values or a hex string."""
    if isinstance(data, str):
        data = bytes.fromhex(data)
    b = bytes(data)
    if not 0 < len(b) <= 64:
        raise ValueError("a USB output report is 1..64 bytes")
    return b.hex()


class Summary:
    """What the host saw, from its events (Drain), as they come: `out` is {configured, device, interfaces,
    strings, reports: [{t, ep, data, fields}], reports_total, out: [{t, ep, data}], notifications: the same,
    errors: [{t, why}], not_simulated: [what the device has that this host can't do]}. A report is listed when it differs from the one before; fields are its values by the
    names in its interface's report descriptor. The lists keep their last KEEP entries."""

    def __init__(self):
        self.out = {"configured": False, "device": None, "interfaces": [], "strings": {}, "reports": [],
                    "reports_total": 0, "out": [], "notifications": [], "errors": [], "not_simulated": []}
        self._new: list = []
        self._fields: dict = {}         # interface number -> its input report's fields

    def _keep(self, name: str, entry: dict):
        self.out[name].append(entry)
        del self.out[name][:-KEEP]

    def _error(self, t: float, why: str):
        self._new.append({"t": t, "why": why})
        self._keep("errors", self._new[-1])

    def add(self, events: list) -> list:
        """Takes more events in; returns the errors among them."""
        out, self._new = self.out, []
        for e in events:
            kind = e["event"]
            if kind == "detached":
                out["configured"], self._fields = False, {}
            elif kind == "configured":
                out["configured"] = True
            elif kind == "error":
                self._error(e["t"], e["why"])
            elif kind == "limit":
                if e["why"] not in out["not_simulated"]:
                    out["not_simulated"].append(e["why"])
            elif kind in ("out", "notification"):
                self._keep("out" if kind == "out" else "notifications", {"t": e["t"], "ep": e["ep"], "data": e["data"]})
            elif kind == "report":
                r = {"t": e["t"], "ep": e["ep"], "data": e["data"]}
                fields = self._fields.get(e["interface"])
                if fields:
                    r["fields"] = report_fields(fields, bytes.fromhex(e["data"]))
                self._keep("reports", r)
                out["reports_total"] += 1
            elif kind == "control":
                self._control(e)
        return self._new

    def _control(self, e: dict):
        name, out = e["name"], self.out
        if e["error"]:
            # a device may stall SET_IDLE, a string it lacks and the line requests it doesn't announce
            # (HID 1.11 7.2.4, USB 2.0 9.4.3, PSTN 1.2 5.3.2)
            if not (e["error"] == "stall" and name.startswith(("set_idle", "string_", "set_line_coding", "set_control_line"))):
                self._error(e["t"], f"{name}: {e['error']}")
            return
        d = bytes.fromhex(e["data"])
        if name == "device_descriptor" and len(d) >= 18:
            out["device"] = {"vid": f"{d[8] | d[9] << 8:04x}", "pid": f"{d[10] | d[11] << 8:04x}",
                             "version": f"{d[13]:x}.{d[12]:02x}", "packet_size": d[7]}
        elif name == "configuration_descriptor":
            out["interfaces"] = _interfaces(d)
        elif name.startswith("string_") and name[7:].isdigit():
            out["strings"][int(name[7:])] = d[2:].decode("utf-16-le", errors="replace")
        elif name == "report_descriptor":
            try:
                self._fields[bytes.fromhex(e["setup"])[4]] = hid_report.parse(d)["input"]    # wIndex: the interface
            except ValueError as err:
                self._error(e["t"], f"report descriptor: {err}")


def summary(events: list) -> dict:
    """Summary's `out` for a whole list of events."""
    s = Summary()
    s.add(events)
    return s.out


def _interfaces(d: bytes) -> list:
    out, i = [], 0
    while i + 1 < len(d) and d[i] >= 2:
        if d[i + 1] == 4 and d[i] >= 9 and i + 5 < len(d):
            out.append(CLASSES.get(d[i + 5], f"class 0x{d[i + 5]:02X}"))
        i += d[i]
    return out


def report_fields(fields: list, data: bytes) -> dict:
    """{name: value} of an input report, the padding left out; a name used by several fields (a
    keyboard's six keys) has a list."""
    ids = {f["report_id"] for f in fields} - {None}
    rid = None
    if ids:
        rid, data = (data[0] if data else None), data[1:]
    out: dict = {}
    for f, v in zip([f for f in fields if f["report_id"] == rid], hid_report.decode(fields, data, rid)):
        if not f["const"]:
            out.setdefault(f["name"], []).append(v)
    return {k: v[0] if len(v) == 1 else v for k, v in out.items()}
