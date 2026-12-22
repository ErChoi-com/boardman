"""USB on the simulated STM32F072 (kicad_mcp/usb_overlay.py): two drivers written by different people,
unmodified, enumerated by the simulated host; and the peripheral's own rules, checked register by register.

The drivers: the gamepad example's bare-metal HID one (examples/gamepad-two-stick/firmware/usb.c), run on
its board, and libopencm3's, under a CDC echo (tests/firmware/usb_cdc_echo.c). libopencm3 is LGPL, so it
isn't here: set LIBOPENCM3 to a checkout of LIBOPENCM3_COMMIT built with `make TARGETS=stm32/f0 lib`.

Needs Renode (RENODE), kicad-cli and arm-none-eabi-gcc. About a minute.
"""
from __future__ import annotations

import atexit
import functools
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp import usb_overlay as U
from kicad_mcp.bench import Renode, _mon_path
from kicad_mcp.firmware import run_firmware

HERE = Path(__file__).resolve().parent
GAMEPAD = HERE.parent / "examples" / "gamepad-two-stick"
LIBOPENCM3_COMMIT = "a3977e14519e4cff8d1feb96445655465797908b"
BASE = 0x40005C00
CNTR, ISTR, FNR, DADDR, BTABLE, BCDR = (BASE + o for o in (0x40, 0x44, 0x48, 0x4C, 0x50, 0x58))
PMA = 0x40006000
CTR, WKUP, SUSP, RESET, SOF, ESOF = 0x8000, 0x1000, 0x0800, 0x0400, 0x0200, 0x0100
DISABLED, STALL, NAK, VALID = range(4)


# ---------------------------------------------------------------------------- the overlay's own logic
def _hid_events() -> list:
    # device, configuration and report descriptors of a two-byte device: 3 buttons + padding, then signed X
    report = "05010905a1010509190129031500250175019503810275059501810105010930158125 7f750895018102c0".replace(" ", "")
    return [{"t": 0.1, "event": "control", "name": "device_descriptor", "error": None,
             "data": "120100020000004009120147000101020301"},
            {"t": 0.1, "event": "control", "name": "configuration_descriptor", "error": None,
             "data": "0902220001010080320904000001030000000921110100012229000705810308000a"},
            {"t": 0.1, "event": "control", "name": "string_1", "error": None, "data": "0803440049005900"},
            {"t": 0.1, "event": "configured"},
            {"t": 0.1, "event": "control", "name": "set_idle", "error": "stall", "data": ""},
            {"t": 0.1, "event": "control", "name": "report_descriptor", "error": None, "data": report},
            {"t": 0.2, "event": "report", "ep": 1, "data": "05fe"},
            {"t": 0.3, "event": "out", "ep": 1, "data": "80"},
            {"t": 0.4, "event": "error", "why": "endpoint 1 IN stalled: no longer used"}]


def test_summary_names_every_value_of_a_report():
    """Catches: the padding shifting later fields, a signed axis read unsigned, a tolerated SET_IDLE stall
    reported as an error, and a real error left out."""
    s = U.summary(_hid_events())
    assert s["configured"] and s["interfaces"] == ["HID"] and s["strings"] == {1: "DIY"}
    assert s["device"] == {"vid": "1209", "pid": "4701", "version": "1.00", "packet_size": 64}
    assert s["reports"] == [{"t": 0.2, "ep": 1, "data": "05fe",
                             "fields": {"Button 1": 1, "Button 2": 0, "Button 3": 1, "X": -2}}]
    assert s["out"] == [{"t": 0.3, "ep": 1, "data": "80"}]
    assert s["errors"] == [{"t": 0.4, "why": "endpoint 1 IN stalled: no longer used"}]


def test_summary_reports_a_failed_enumeration():
    e = _hid_events()[:1] + [{"t": 0.1, "event": "control", "name": "set_configuration", "error": "stall", "data": ""}]
    s = U.summary(e)
    assert not s["configured"] and s["errors"] == [{"t": 0.1, "why": "set_configuration: stall"}]
    assert not U.summary(_hid_events() + [{"t": 0.5, "event": "detached"}])["configured"]


def test_a_repeated_usage_keeps_all_its_values():
    """A keyboard's key array is several fields of one name: catches all but the last being dropped."""
    desc = bytes.fromhex("05010906a101050719002965150025657508950381 00c0".replace(" ", ""))
    fields = U.hid_report.parse(desc)["input"]
    assert list(U.report_fields(fields, bytes([4, 5, 0])).values()) == [[4, 5, 0]]


def test_the_overlay_goes_only_where_the_chip_has_usb():
    """Catches: a USB peripheral given to a chip without one (STM32F030), which would hide a wrong part choice."""
    pins = {"PA11": {"function": "USB_DM"}, "PA12": {"function": "USB_DP"}}
    assert U.overlay("stm32f072", pins, []) and U.overlay("stm32f042", {}, ["PA11", "PA12"])
    assert U.overlay("stm32f0", pins, ["PA11", "PA12"]) is None
    assert U.overlay("stm32f072", {"PA11": {"function": "CAN_RX"}}, ["PA11", "PA12"]) is None
    assert U.overlay("stm32f072", {}, ["PA11"]) is None
    for bad in ("", "8", "zz", b"", bytes(65)):
        with pytest.raises(ValueError):
            U.output_report(bad)


# ---------------------------------------------------------------------------- machines
class Machine:
    """A bare STM32F072 with the overlay, driven through Renode's monitor."""

    def __init__(self, folder: Path, elf: Path | None):
        o = U.overlay("stm32f072", {}, [U.DM, U.DP])
        repl = folder / "usb.repl"
        repl.write_text("\n".join(['using "platforms/cpus/stm32f072.repl"', "", *o["lines"],
                                   "nvic:", "    systickFrequency: 48000000", ""]), encoding="utf-8")
        self.r = Renode(log=folder / "renode.log")
        for c in o["includes"]:
            self.r.cmd(f"include {_mon_path(c)}", 60)
        self.r.cmd('mach create "usb"')
        self.r.cmd(f"machine LoadPlatformDescription {_mon_path(repl)}", 60)
        if elf:
            self.r.cmd(f"sysbus LoadELF {_mon_path(elf)}")
        else:
            self.r.cmd("cpu IsHalted true")
        self.r.cmd("cpu PerformanceInMips 48")
        self.r.cmd("emulation SetGlobalAdvanceImmediately true")
        self.r.py("d = monitor.Machine['sysbus.usb']")
        self.r.py("from System import Array, Byte")
        self.events: list = []
        self.typed = ""
        self.r.py("o = []")
        self.r.py("monitor.Machine['sysbus.usbHost'].CharReceived += lambda c: o.append(int(c))")

    def run(self, seconds: float):
        self.r.cmd(f'emulation RunFor "{seconds:.6f}"', 60)
        new = json.loads(self.ask(f"monitor.Machine['sysbus.{U.HOST}'].Drain()"))
        self.events += new
        return new

    def host(self, what: str):
        self.r.cmd(f"sysbus.{U.HOST} {what}")

    def type(self, text: str):
        for b in text.encode():
            self.host(f"WriteChar {b}")

    def echoed(self) -> str:
        return bytes(int(x) for x in re.findall(r"\d+", self.ask("o"))).decode()

    def read(self, address: int, size: str = "Word") -> int:
        return int(re.findall(r"0x[0-9A-Fa-f]+", self.r.cmd(f"sysbus Read{size} {address:#x}"))[-1], 16)

    def write(self, address: int, value: int, size: str = "Word"):
        self.r.cmd(f"sysbus Write{size} {address:#x} {value:#x}")

    # the peripheral as a bus sees it: one packet at a time
    def ask(self, expression: str) -> str:
        """What a Python expression prints in Renode, log lines around it left out."""
        return re.findall(r"<<(.*?)>>", self.r.py(f"print('<<%s>>' % ({expression},))"))[-1]

    def setup(self, data: bytes, address=0):
        return self.ask(f"d.Setup({address}, 0, Array[Byte]({list(data)}))")

    def out(self, ep: int, data: bytes, data1: bool, address=0):
        return self.ask(f"d.Out({address}, {ep}, Array[Byte]({list(data)}), {data1})")

    def in_(self, ep: int, address=0):
        """(handshake, bytes, DATA1?)"""
        self.r.py(f"r = d.In({address}, {ep})")
        h, data, pid = self.ask("'%s|%s|%s' % (r[0], list(r[1] or []), r[2])").split("|")
        return h, bytes(int(x) for x in re.findall(r"\d+", data)), pid == "True"


def _folder(name: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix=f"usb_{name}_"))
    atexit.register(shutil.rmtree, d, True)
    return d


@functools.lru_cache(None)              # one Renode for all the tests of a kind: it takes seconds to boot
def _bare() -> Machine:
    """The peripheral with no firmware: the test is the driver."""
    m = Machine(_folder("bare"), None)
    atexit.register(m.r.close)
    m.host("Paused true")
    return m


def _epr(n: int) -> int:
    return BASE + 4 * n


def _toggle(m: Machine, n: int, want: dict) -> int:
    """What a driver does: the write that brings EPnR's toggle fields to `want`, the rest kept."""
    old = m.read(_epr(n))
    w = old & 0x070F | 0x8080
    for shift, v in want.items():
        w |= ((old >> shift & 3) ^ v) << shift
    m.write(_epr(n), w)
    return m.read(_epr(n))


def _powered(m: Machine, rx_blocks: int = 0x8400):
    """Powered, pulled up, reset, EP0 a control endpoint ready to receive 64 bytes at 0x80 and send from 0x40."""
    m.write(CNTR, 3)
    m.r.py("d.HostDisconnect()")
    m.write(CNTR, 0)
    m.write(ISTR, 0)
    m.write(BTABLE, 0)
    m.write(BCDR, 0x8000)
    m.r.py("d.HostConnect()")
    m.r.py("d.HostReset()")
    m.r.cmd('emulation RunFor "0.012"')
    for off, v in ((0, 0x40), (2, 0), (4, 0x80), (6, rx_blocks)):
        m.write(PMA + off, v)
    m.write(DADDR, 0x80)
    for n in range(8):
        left = m.read(_epr(n)) & 0x7070
        m.write(_epr(n), left)              # toggles back to 0, CTR written 0
    m.write(_epr(0), 0x0200)
    _toggle(m, 0, {12: VALID, 4: NAK})
    m.write(ISTR, 0)


def test_endpoint_register_bits_toggle_clear_and_keep():
    """EPnR: STAT and DTOG bits flip where 1 is written, CTR bits clear where 0 is written and can't be set,
    SETUP can't be written. Catches a register that just stores what is written, which every driver breaks on."""
    m = _bare()
    _powered(m)
    m.write(_epr(3), 0x0203 | 0x3000 | 0x0020)          # from 0: RX 11, TX 10
    assert m.read(_epr(3)) == 0x3223
    m.write(_epr(3), 0x0203 | 0x1000 | 0x0800 | 0x8080)  # flips one RX bit; SETUP and CTR writes do nothing
    assert m.read(_epr(3)) == 0x2223
    assert m.setup(bytes(8)) == "Ack"
    assert m.read(_epr(0)) & 0x8800 == 0x8800
    m.write(_epr(0), 0x8200)                            # CTR_RX written 1: kept
    assert m.read(_epr(0)) & 0x8000
    m.write(_epr(0), 0x0200)
    assert not m.read(_epr(0)) & 0x8000


def test_setup_is_never_refused_but_waits_for_the_last_one():
    """SETUP is taken in any enabled state (also STALL), leaves both directions NAK and both toggles DATA1, and
    gets no answer while the last packet's CTR_RX is up. Catches SETUP data overwritten before it is read."""
    m = _bare()
    _powered(m)
    _toggle(m, 0, {12: STALL, 4: STALL})
    assert m.out(0, b"x", False) == "Stall" and m.in_(0)[0] == "Stall"
    assert m.setup(bytes(range(1, 9))) == "Ack"
    assert [m.read(PMA + 0x80 + i, "Byte") for i in range(8)] == list(range(1, 9))
    assert m.read(PMA + 6) == 0x8400 | 8
    e = m.read(_epr(0))
    assert (e >> 12 & 3, e >> 4 & 3, e & 0x4040) == (NAK, NAK, 0x4040)
    assert m.read(ISTR) & 0x801F == 0x8010              # CTR, DIR = OUT, endpoint 0
    assert m.setup(bytes(8)) == "None"
    assert m.setup(bytes(8), address=9) == "None"


def test_receive_buffer_holds_what_its_block_count_says():
    """COUNT_RX: BL_SIZE 1 counts (blocks + 1) x 32 bytes, BL_SIZE 0 counts blocks x 2. Exactly that many bytes fit
    and one more is refused, with the memory after the buffer untouched. Catches Renode's own model's 32 bytes short."""
    m = _bare()
    for count_rx, room in ((0x8000, 32), (0x8400, 64), (0x7C00, 62), (0x0800, 4)):
        _powered(m, count_rx)
        m.write(PMA + 0x80 + room, 0xBEEF)
        data = bytes((i * 7 + 1) & 0xFF for i in range(room))
        assert m.out(0, data, False) == "Ack"
        assert m.read(PMA + 6) & 0x3FF == room
        assert [m.read(PMA + 0x80 + i, "Byte") for i in (0, room - 1)] == [data[0], data[-1]]
        m.write(_epr(0), m.read(_epr(0)) & 0x070F | 0x0080)
        _toggle(m, 0, {12: VALID})
        assert m.out(0, bytes(room + 1), True) == "Stall"
        assert m.read(PMA + 0x80 + room) == 0xBEEF


def test_data_toggles_follow_the_packets():
    """IN sends DATA0 then DATA1; an OUT with the wrong toggle is acknowledged but not stored (a repeat).
    Catches a lost or doubled packet after a missed handshake."""
    m = _bare()
    _powered(m)
    pids = []
    for word in (0x4142, 0x4344):
        m.write(PMA + 0x40, word)
        m.write(PMA + 2, 2)
        assert m.in_(0)[0] == "Nak"
        _toggle(m, 0, {4: VALID})
        h, data, pid = m.in_(0)
        assert (h, data) == ("Ack", word.to_bytes(2, "little"))
        assert m.read(ISTR) & 0x801F == 0x8000
        m.write(_epr(0), m.read(_epr(0)) & 0x070F | 0x8000)
        pids.append(pid)
    assert pids == [False, True]
    assert m.out(0, b"ab", True) == "Ack"
    assert not m.read(_epr(0)) & 0x8000 and m.read(PMA + 6) & 0x3FF == 0


def test_32_bit_access_works_too():
    """libopencm3 writes these registers as 32-bit words. Catches the upper half-word's write being lost or an
    access size Renode drops with only a warning."""
    m = _bare()
    _powered(m)
    m.write(BTABLE, 0x38, "DoubleWord")
    assert m.read(BTABLE) == 0x38 and m.read(BTABLE, "DoubleWord") == 0x38
    m.write(BTABLE, 0)


def test_suspend_resume_and_the_missed_frames():
    """An idle bus raises SUSP after 3 ms and ESOF each missed frame until FSUSP is set; a resume the firmware
    drives is timed by ESOFs, reaches the host, and ends in WKUP and frames again.
    Catches a remote wakeup that never ends (TinyUSB counts ESOFs to release RESUME)."""
    m = _bare()
    _powered(m)
    m.r.cmd('emulation RunFor "0.003"')
    assert m.read(ISTR) & (SOF | ESOF | SUSP) == SOF
    m.r.py("d.HostSuspend()")
    m.write(ISTR, 0)
    m.r.cmd('emulation RunFor "0.0015"')
    assert m.read(ISTR) & (SOF | ESOF | SUSP) == ESOF
    m.r.cmd('emulation RunFor "0.003"')
    assert m.read(ISTR) & (SOF | ESOF | SUSP) == ESOF | SUSP
    m.write(CNTR, 0x0008)
    m.write(ISTR, 0)
    m.r.cmd('emulation RunFor "0.005"')
    assert m.read(ISTR) & (SOF | ESOF | SUSP) == 0
    m.r.py("w = []")
    m.r.py("d.RemoteWakeup += lambda: w.append(1)")
    m.write(CNTR, 0x0018)
    m.r.cmd('emulation RunFor "0.002"')
    assert m.read(ISTR) & (SOF | ESOF | WKUP) == ESOF and m.ask("len(w)") == "1"
    m.r.py("d.HostResume()")
    assert m.read(ISTR) & WKUP
    m.write(CNTR, 0)
    m.write(ISTR, 0)
    m.r.cmd('emulation RunFor "0.018"')
    assert not m.read(ISTR) & SOF
    m.r.cmd('emulation RunFor "0.004"')
    assert m.read(ISTR) & SOF


# ---------------------------------------------------------------------------- a whole board: HID
def _gamepad() -> Path:
    if not shutil.which("arm-none-eabi-gcc"):
        raise unittest.SkipTest("no arm-none-eabi-gcc")
    d = _folder("gamepad")
    shutil.copytree(GAMEPAD / "board", d / "board")
    shutil.copytree(GAMEPAD / "firmware", d / "firmware", ignore=shutil.ignore_patterns("out"))
    subprocess.run(["sh", str(d / "firmware" / "build.sh")], check=True, capture_output=True, timeout=300)
    return d


def test_gamepad_enumerates_and_its_reports_follow_the_board():
    """The board's own firmware: descriptors as the source has them, a button and an axis in the report as the host
    reads it, and the host's output report turned into the motor's PWM.
    Catches: an enumeration that stops half way, a report whose bits don't match its descriptor, an output report
    acknowledged but never used."""
    gamepad = _gamepad()
    ccr1 = 0x40000434                   # TIM3_CCR1: the motor's duty of ARR + 1 = 2400
    out = run_firmware(str(next((gamepad / "board").glob("*.kicad_sch"))),
                       str(gamepad / "firmware" / "out" / "gamepad.elf"), str(gamepad / "firmware"), seconds=0.4,
                       inputs=[{"at": 0.2, "press": "SW5"}, {"at": 0.23, "adc": "PA0", "volts": 0.825},
                               {"at": 0.26, "release": "SW5"}, {"at": 0.29, "read": ccr1},
                               {"at": 0.3, "usb": "80"}, {"at": 0.35, "read": ccr1}])
    u = out["usb"]
    assert out["errors"] == [] and u["errors"] == [] and u["configured"], (out["errors"], u["errors"])
    assert u["interfaces"] == ["HID"] and u["device"]["vid"] == "1209"

    def at(t):
        return [r for r in u["reports"] if r["t"] <= t][-1]["fields"]
    before, held, moved, after = at(0.2), at(0.23), at(0.26), at(0.29)
    changed = {k for k in before if before[k] != held[k]}
    assert len(changed) == 1 and changed <= {f"Button {i}" for i in range(1, 11)} | {"Hat switch"}, changed
    assert abs(moved["X"] - 64) <= 1, f"0.825 V of 3.3 V is a quarter: 64 of 255, not {moved['X']}"
    assert {k: v for k, v in after.items() if k != "X"} == {k: v for k, v in before.items() if k != "X"}
    assert u["out"] == [{"t": u["out"][0]["t"], "ep": 1, "data": "80"}]
    assert 0 <= u["out"][0]["t"] - 0.3 <= 0.0015, "the endpoint is polled every millisecond"
    duty = [i["value"] for i in out["inputs"] if "value" in i]
    assert duty == [0, 2400 * (128 * 60 // 255) // 100], duty     # logic.c caps the motor at 60 %


# ---------------------------------------------------------------------------- the second driver: CDC
@functools.lru_cache(None)
def _cdc() -> Machine:
    lib = Path(os.environ.get("LIBOPENCM3") or "/nonexistent")
    if not (lib / "lib" / "libopencm3_stm32f0.a").is_file():
        raise unittest.SkipTest(f"LIBOPENCM3 isn't a built checkout of libopencm3 {LIBOPENCM3_COMMIT[:12]}")
    d = _folder("cdc")
    elf = d / "cdc.elf"
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m0", "-mthumb", "-Os", "-DSTM32F0", f"-I{lib / 'include'}",
                    str(HERE / "firmware" / "usb_cdc_echo.c"), "-nostartfiles", "-T",
                    str(HERE / "firmware" / "stm32f072_opencm3.ld"), f"-L{lib / 'lib'}", "-lopencm3_stm32f0",
                    "--specs=nosys.specs", "-o", str(elf)], check=True, capture_output=True, timeout=120)
    m = Machine(d, elf)
    atexit.register(m.r.close)
    m.enumeration = m.run(0.2)
    return m


def test_libopencm3_cdc_enumerates_echoes_and_survives_a_suspend():
    """Catches: a driver that waits for HSI48 without a time limit, 32-bit register writes, a reset while a
    status packet is unread, and serial data lost or doubled across a packet boundary or a suspend."""
    m = _cdc()
    s = U.summary(m.enumeration)
    seen, before = len(m.events), m.echoed()
    assert s["configured"] and s["errors"] == [] and s["interfaces"] == ["CDC", "CDC data"], s
    assert s["strings"] == {1: "boardman", 2: "CDC echo", 3: "0001"}
    text = "".join(chr(97 + i % 26) for i in range(150))        # three packets
    m.type(text)
    m.run(0.05)
    assert m.echoed() == before + text.upper()
    m.host("Suspend")
    m.run(0.02)
    m.host("Resume")
    m.run(0.05)
    m.type("ok")
    m.run(0.02)
    assert m.echoed() == before + text.upper() + "OK"
    assert U.summary(m.events[seen:])["errors"] == []


def test_a_request_the_device_lacks_ends_in_stall():
    """Catches a host that hangs on STALL, and a control endpoint left dead by one."""
    cdc = _cdc()
    cdc.host('Request 0xC0 0x77 0 0 4 ""')
    cdc.run(0.02)
    cdc.host('Request 0x80 6 0x0100 0 18 ""')
    new = cdc.run(0.02)
    got = [(e["error"], e["data"][:4]) for e in cdc.events if e["event"] == "control" and e["name"] == "request"]
    assert got == [("stall", ""), (None, "1201")], new
