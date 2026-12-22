"""USB for the STM32F042 / F072: the lines that add boardman's USB device and host to a board's
Renode machine, and what the host saw, read back.

Renode's STM32F0 files only tag the USB peripheral. The overlay puts BoardmanStm32Usb.cs in its
place, with the oscillator it runs from, and connects BoardmanUsbHost.cs, which does what a PC does:
reset, enumeration, polling every IN endpoint at its interval. The host is also a UART in Renode
(HOST), so a CDC device's serial data is read and typed like any other UART's.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import hid_report

HOST = "usbHost"
MODELS = Path(__file__).parent / "data" / "renode"
SOURCES = ("BoardmanStm32F0Hsi48.cs", "BoardmanStm32Usb.cs", "BoardmanUsbHost.cs")     # the host names the device
CPUS = ("stm32f042", "stm32f072")       # the STM32F0 with a USB peripheral and a Renode CPU file
DM, DP = "PA11", "PA12"
CLASSES = {0x02: "CDC", 0x03: "HID", 0x08: "mass storage", 0x0A: "CDC data", 0xFF: "vendor"}
LIMITS = ("USB: a full-speed device on a simulated host. Not simulated: isochronous and double-buffered endpoints, "
          "link power management, charger detection, bit errors and the cable; the host starts when the firmware "
          "turns the D+ pull-up on, whatever VBUS is.")

_LINES = f"""usb_pma: Memory.ArrayMemory @ sysbus 0x40006000
    size: 1024

usb: USB.BoardmanStm32Usb @ sysbus 0x40005C00
    packetMemory: usb_pma
    IRQ -> nvic@31

{HOST}: USB.BoardmanUsbHost @ sysbus
    device: usb

hsi48: Miscellaneous.BoardmanStm32F0Hsi48 @ sysbus
    rcc: rcc
"""


def overlay(cpu: str, fw_pins: dict, wired) -> dict | None:
    """{lines, includes} for a board whose MCU's USB is in use, else None. fw_pins: the pin file's
    pins; without one, D- and D+ both going somewhere (`wired`, pin names) counts as in use."""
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


def summary(events: list) -> dict:
    """What the host saw, from its events (Drain): {configured, device, interfaces, strings, reports:
    [{t, ep, data, fields}], out: [{t, ep, data}], errors: [{t, why}]}. A report is listed when it
    differs from the one before; fields are its values by the names in the report descriptor."""
    out = {"configured": False, "device": None, "interfaces": [], "strings": {}, "reports": [], "out": [], "errors": []}
    fields = None
    for e in events:
        kind = e["event"]
        if kind == "detached":
            out["configured"], fields = False, None
        elif kind == "configured":
            out["configured"] = True
        elif kind == "error":
            out["errors"].append({"t": e["t"], "why": e["why"]})
        elif kind == "out":
            out["out"].append({"t": e["t"], "ep": e["ep"], "data": e["data"]})
        elif kind == "report":
            r = {"t": e["t"], "ep": e["ep"], "data": e["data"]}
            if fields:
                r["fields"] = report_fields(fields, bytes.fromhex(e["data"]))
            out["reports"].append(r)
        elif kind == "control":
            if e["error"]:
                # a device may stall SET_IDLE and a string it lacks (HID 1.11 7.2.4, USB 2.0 9.4.3)
                if not (e["error"] == "stall" and (e["name"] == "set_idle" or e["name"].startswith("string_"))):
                    out["errors"].append({"t": e["t"], "why": f"{e['name']}: {e['error']}"})
                continue
            d = bytes.fromhex(e["data"])
            if e["name"] == "device_descriptor" and len(d) >= 18:
                out["device"] = {"vid": f"{d[8] | d[9] << 8:04x}", "pid": f"{d[10] | d[11] << 8:04x}",
                                 "version": f"{d[13]:x}.{d[12]:02x}", "packet_size": d[7]}
            elif e["name"] == "configuration_descriptor":
                out["interfaces"] = _interfaces(d)
            elif e["name"].startswith("string_") and e["name"][7:].isdigit():
                out["strings"][int(e["name"][7:])] = d[2:].decode("utf-16-le", errors="replace")
            elif e["name"] == "report_descriptor":
                try:
                    fields = hid_report.parse(d)["input"]
                except ValueError as err:
                    out["errors"].append({"t": e["t"], "why": f"report descriptor: {err}"})
    return out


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
