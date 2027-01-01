"""A second device beside the board, in the same simulation and on the same air: a simulated computer for a Bluetooth gamepad, or a second board's firmware.

data/peers/peers.json has an entry for each that comes with boardman: its program, its chip, the lines it takes on its serial port and how its output is read.
Any other program for a chip with a radio (chip_platforms) can stand there too: "<elf> on nRF52840"; its serial output is given as it is.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

from . import hid_report, chip_platforms
from .usb_overlay import KEEP, report_fields

FOLDER = Path(__file__).parents[1] / "data" / "peers"
MACHINE = "boardman_peer"               # its name in Renode, beside the board's
AIR = "boardman_air"
TEXT_KEEP = 64 * 1024           # characters of a second device's own serial text kept
REASONS = {5: "the keys don't match: one side has forgotten the pairing", 6: "one side has no key", 8: "nothing heard for the supervision timeout", 19: "the other side ended it",
           22: "ended from this side", 34: "no answer in time", 59: "the connection values were not accepted", 61: "a packet's check value was wrong: the two sides encrypt differently", 62: "the connection never started: the first packets were not answered"}
PAIRING = {1: "authentication failed", 2: "the key is missing", 4: "authentication is required", 5: "pairing isn't supported by the device", 6: "pairing isn't allowed", 7: "wrong parameters",
           9: "unspecified"}


@cache
def shipped() -> dict:
    return json.loads((FOLDER / "peers.json").read_text(encoding="utf-8"))


class Peer:
    def __init__(self, what: str | dict):
        entry = {}
        if isinstance(what, str) and (other := re.fullmatch(r"(.+\S)\s+on\s+(nRF\w+|STM32\w+)", what.strip(), re.I)):
            what = {"elf": other[1], "chip": other[2]}
        if isinstance(what, str):
            if what not in shipped():
                raise ValueError(f"peer {what!r}: boardman has {', '.join(shipped())}; or give '<its ELF> on nRF52840'")
            entry, what = shipped()[what], {"elf": str(FOLDER / shipped()[what]["elf"]), "chip": shipped()[what]["chip"]}
        if not isinstance(what, dict) or set(what) != {"elf", "chip"}:
            raise ValueError("peer: a name of boardman's own, or '<its ELF> on nRF52840'")
        if not Path(what["elf"]).is_file():
            raise FileNotFoundError(f"peer: no program at {what['elf']}")
        self.elf, self.cpu = Path(what["elf"]), chip_platforms.cpu_for(what["chip"])
        if not self.cpu or not chip_platforms.index()[self.cpu]["radio"]:
            raise ValueError(f"peer: {what['chip']} has no simulated radio; these have: {', '.join(c['chip'] for c in chip_platforms.index().values() if c['radio'])}")
        self.chip, self.entry = chip_platforms.index()[self.cpu], entry
        self.console = self.chip["uarts"][0]
        self.baud = entry.get("baud", 115200)

    def load(self, out: Path, mon_path, reset_vectors: str) -> list[str]:
        """Monitor lines that make it and the air, before the board's own machine; its files go into out."""
        for u in self.chip["uarts"]:
            (out / f"peer_{u}.txt").unlink(missing_ok=True)
        folder = out / "peer"
        folder.mkdir(exist_ok=True)
        return [f'emulation {chip_platforms.AIR} "{AIR}"', f'mach create "{MACHINE}"', f"machine LoadPlatformDescription {mon_path(chip_platforms.write(self.cpu, folder))}",
                f"sysbus LoadELF {mon_path(self.elf)}", reset_vectors, *chip_platforms.ready(self.cpu), self.connect(self.cpu),
                *(f"sysbus.{u} CreateFileBackend {mon_path(out / f'peer_{u}.txt')} true" for u in self.chip["uarts"])]

    @staticmethod
    def connect(cpu: str) -> str:
        return f"connector Connect sysbus.{chip_platforms.index()[cpu]['radio'][0]} {AIR}"

    def say(self, line: str, board: str) -> list[str]:
        """Monitor lines that type a line into it; board: the machine that the other commands are for."""
        return [f'mach set "{MACHINE}"', f'sysbus.{self.console} Type "{(line + chr(10)).encode().hex()}" {self.baud}', f"mach set {json.dumps(board)}"]

    def reader(self):
        """What takes its printed lines in (add) and has the summary of them (out)."""
        return HidHost() if self.entry.get("reads") == "hid_host" else Printed()

    def result(self, out: Path) -> dict:
        text = {u: p.read_text(encoding="utf-8", errors="replace").replace("\r", "") for u in self.chip["uarts"] if (p := out / f"peer_{u}.txt").is_file() and p.stat().st_size}
        if self.entry.get("reads") == "hid_host":
            host = HidHost()
            host.add(text.get(self.console, ""))
            return {**host.end(), "not_simulated": self.entry["not_simulated"]}
        return {"uart": text, "errors": []}


class Printed:
    """Any other second device: its serial text, the last of it."""

    def __init__(self):
        self.out: dict = {"text": "", "errors": []}

    def add(self, text: str) -> dict:
        self.out["text"] = (self.out["text"] + text)[-TEXT_KEEP:]
        return self.out


class HidHost:
    """What ble_hid_host saw, from the lines it printed: {device, connected, encrypted, paired, interval_ms, battery, reports: [{t, id, data, fields}], reports_total, sent, log, errors}.
    A report is listed when it differs from the one before with the same ID; the list keeps its last KEEP entries."""

    def __init__(self):
        self.out = {"device": None, "connected": False, "encrypted": False, "paired": False, "interval_ms": None, "battery": None, "reports": [], "reports_total": 0,
                    "sent": [], "ready": False, "log": [], "errors": []}
        self.outputs: list = []         # the IDs of the device's output reports
        self._map: list | None = None
        self._outs: list = []
        self._last: dict = {}

    def add(self, text: str) -> dict:
        for line in text.splitlines():
            if m := re.fullmatch(r"(\d+) ([A-Z_]+) ?(.*)", line):
                self._one(int(m[1]) / 1e6, m[2], m[3])
        return self.out

    def end(self) -> dict:
        """The summary of a run that is over."""
        out = self.out
        if not out["device"] and not out["errors"]:
            out["errors"].append("the simulated computer heard no device that offers HID: nothing advertises the service 0x1812 so that it can be connected to")
        return out

    def _one(self, t: float, word: str, rest: str):
        out, v = self.out, rest.split()
        if word == "IN":
            out["reports_total"] += 1
            if self._last.get(v[0]) != v[1:]:
                self._last[v[0]] = v[1:]
                out["reports"] = [*out["reports"], self._report(t, int(v[0]), v[1] if len(v) > 1 else "")][-KEEP:]
            return
        out["log"].append({"t": round(t, 6), "what": f"{word.lower().replace('_', ' ')} {rest}".strip()})
        if word == "FOUND":
            out["device"] = {"address": v[0], "name": " ".join(v[2:])}
        elif word == "NAME":
            out["device"]["name"] = rest
        elif word == "IDS":
            out["device"] |= {"vid": v[1], "pid": v[2], "version": v[3]}
        elif word in ("CONNECTED", "INTERVAL"):
            out.update(connected=True, interval_ms=int(v[0]) / 1000)
        elif word == "READY":
            out["ready"] = True
        elif word == "REPORT" and v[1] == "2":
            self.outputs.append(int(v[0]))
        elif word == "ENCRYPTED":
            out["encrypted"] = True
        elif word == "PAIRED":
            out["paired"] = True
        elif word == "FORGOTTEN":
            out["paired"] = False
        elif word == "BATTERY":
            out["battery"] = int(v[0])
        elif word == "MAP":
            try:
                parsed = hid_report.parse(bytes.fromhex(rest))
                self._map, self._outs = parsed["input"], parsed["output"]
            except ValueError as err:
                out["errors"].append(f"{t:.3f} s: report map: {err}")
        elif word == "OUT":
            out["sent"].append({"t": t, "id": int(v[0]), "error": int(v[1])})
        elif word == "DISCONNECTED":
            out.update(connected=False, encrypted=False, ready=False)
            self.outputs = []
            out["log"][-1]["what"] = why = f"disconnected: {REASONS.get(int(v[0]), 'reason ' + v[0])}"
            if int(v[0]) not in (19, 22):
                out["errors"].append(f"{t:.3f} s: {why}")
        elif word == "PAIRING_FAILED":
            out["errors"].append(f"{t:.3f} s: pairing failed: {PAIRING.get(int(v[0]), 'reason ' + v[0])}")
        elif word in ("FAILED", "NO_HID_SERVICE", "NOT_CONNECTED", "NOT_ENCRYPTED"):
            out["errors"].append(f"{t:.3f} s: {word.lower().replace('_', ' ')} {rest.replace('_', ' ')}".strip())

    def _report(self, t: float, rid: int, data: str) -> dict:
        r = {"t": round(t, 6), "id": rid, "data": data}
        if self._map:
            r["fields"] = report_fields(self._map, self.as_usb(r))
        return r

    def output_bytes(self) -> int:
        """Bytes of the device's first output report."""
        return hid_report.report_bytes(self._outs, self.outputs[0]) or hid_report.report_bytes(self._outs) or 1

    def as_usb(self, report: dict) -> bytes:
        """The bytes as a USB host would have them: with the report's ID first if the device uses IDs, which over the air come apart."""
        numbered = self._map and any(f["report_id"] is not None for f in self._map)
        return (bytes([report["id"]]) if numbered else b"") + bytes.fromhex(report["data"])
