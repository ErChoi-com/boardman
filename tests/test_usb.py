"""USB on the simulated STM32F072 (kicad_mcp/sim/usb_overlay.py): two drivers, unmodified, enumerated by the
simulated host; and the peripheral's own rules, checked register by register.

The drivers: this project's own gamepad example's bare-metal HID one (examples/gamepad-two-stick/firmware/usb.c), run on
its board, and an independent one, libopencm3's, under a CDC echo (tests/firmware/usb_cdc_echo.c). libopencm3 is LGPL, so it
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import renode_chip, usb_overlay as U
from kicad_mcp.sim.backend_renode import Renode, _mon_path
from kicad_mcp.sim.firmware import export_renode, renode_cpus, renode_exe, run_firmware
from quality import properties as P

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
            {"t": 0.1, "event": "control", "name": "report_descriptor", "error": None, "data": report,
             "setup": "8106002200002200"},
            {"t": 0.2, "event": "report", "ep": 1, "interface": 0, "data": "05fe"},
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


def test_each_interface_has_its_own_report_descriptor():
    """A composite device: the second interface's descriptor must not decode the first one's reports.
    Catches: one set of fields for the whole device, and a list that grows without limit."""
    second = "05010902a10109301581257f750895018106c0"          # one relative X byte
    e = _hid_events()[:6] + [{"t": 0.1, "event": "control", "name": "report_descriptor", "error": None, "data": second,
                              "setup": "8106002201001300"},
                             {"t": 0.2, "event": "report", "ep": 1, "interface": 0, "data": "05fe"},
                             {"t": 0.3, "event": "report", "ep": 2, "interface": 1, "data": "fe"}]
    s = U.Summary()
    assert s.add(e) == [] and s.add([{"t": 1, "event": "error", "why": "x"}]) == [{"t": 1, "why": "x"}]
    assert [x["fields"] for x in s.out["reports"]] == [{"Button 1": 1, "Button 2": 0, "Button 3": 1, "X": -2}, {"X": -2}]
    s.add(e[-1:] * (U.KEEP + 5))
    assert len(s.out["reports"]) == U.KEEP and s.out["reports_total"] == U.KEEP + 7


def test_every_value_of_a_report_comes_back_as_it_was_sent():
    """Descriptors of random fields, of 1 to 32 bits, lying across bytes, some signed; reports packed here, low bit first, as HID
    1.11 section 8 says. The least value a field can hold (-128 in 8 bits), the largest and the ones by zero come often.
    Catches: the least value read as positive, a sign taken from the wrong bit, fields shifted by one bit."""
    def gen(rng):
        out = []
        for _ in range(rng.randint(1, 6)):
            size, signed = rng.choice([4, 8, 8, 10, 12, 16, 16, 32]), rng.random() < 0.6
            lo, hi = (-(1 << size - 1), (1 << size - 1) - 1) if signed else (0, min((1 << size) - 1, 2 ** 31 - 1))
            out.append((size, lo, hi, rng.choice([lo, hi, -1 if signed else 1, 0, rng.randint(lo, hi)])))
        return out

    def check(fields):
        desc, bits, at = b"\x05\x01\x09\x05\xa1\x01", 0, 0
        for k, (size, lo, hi, v) in enumerate(fields):
            desc += bytes([0x09, 0x30 + k, 0x17]) + lo.to_bytes(4, "little", signed=True) + b"\x27" + hi.to_bytes(4, "little", signed=True) \
                + bytes([0x75, size, 0x95, 1, 0x81, 2])
            bits |= (v & (1 << size) - 1) << at
            at += size
        got = U.hid_report.decode(U.hid_report.parse(desc + b"\xc0")["input"], bits.to_bytes((at + 7) // 8, "little"))
        assert got == [f[3] for f in fields], (fields, got)
    P.for_all(gen, check, seeds=range(150))


def test_a_repeated_usage_keeps_all_its_values():
    """A keyboard's key array is several fields of one name: catches all but the last being dropped."""
    desc = bytes.fromhex("05010906a101050719002965150025657508950381 00c0".replace(" ", ""))
    fields = U.hid_report.parse(desc)["input"]
    assert list(U.report_fields(fields, bytes([4, 5, 0])).values()) == [[4, 5, 0]]


@pytest.mark.parametrize("items, want", [
    ("0509 1901 2903 0905 1508 2501 7501 9504", ["Button 1", "Button 2", "Button 3", "Button 5"]),
    ("0501 0930 1931 2932 1935 2935 7508 9504", ["X", "Y", "Z", "Rz"]),
    ("0501 0b02000900 0930 1b0a000900 2b0b000900 7508 9504", ["Button 2", "X", "Button 10", "Button 11"]),
])
def test_usages_are_named_in_the_order_of_their_items(items, want):
    """HID 1.11 6.2.2.8: usages and ranges go to the fields in the order they are written, and one of four bytes has its own page. Catches: a range put
    after every single usage, the second range lost, and a four-byte usage read as a number on the page in force."""
    fields = U.hid_report.parse(bytes.fromhex(f"1500 26ff00 {items} 8102".replace(" ", "")))["input"]
    assert [f["name"] for f in fields] == want


def test_a_maximum_of_one_byte_is_read_as_linux_reads_it():
    """0x25 0xFF is 255 where the minimum isn't negative, whatever the field's size. Catches: 65535 for a field of 16 bits."""
    for size in (8, 16):
        f, = U.hid_report.parse(bytes([0x05, 1, 0x09, 0x30, 0x15, 0, 0x25, 0xFF, 0x75, size, 0x95, 1, 0x81, 2]))["input"]
        assert (f["min"], f["max"]) == (0, 255)
    f, = U.hid_report.parse(bytes.fromhex("05010930158125 7f7508950181 02".replace(" ", "")))["input"]
    assert (f["min"], f["max"]) == (-127, 127)


def test_a_limit_of_the_host_is_not_a_fault_of_the_device():
    """Catches: right firmware given errors for what only the simulator lacks, or the lack not said at all."""
    s = U.Summary()
    assert s.add([{"t": 1, "event": "limit", "why": "x"}, {"t": 2, "event": "limit", "why": "x"},
                  {"t": 3, "event": "control", "name": "set_line_coding", "error": "stall", "data": ""}]) == []
    assert s.out["errors"] == [] and s.out["not_simulated"] == ["x"]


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
        models, _ = renode_chip.write("stm32f072", folder, "STM32F072CBT6", {}, renode_cpus)
        repl.write_text("\n".join(['using "./stm32f072.repl"', "", *o["lines"], ""]), encoding="utf-8")
        self.r = Renode(log=folder / "renode.log")
        for c in renode_chip.load_models(models + o["includes"], renode_exe()):
            self.r.cmd(c, 60)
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


def test_a_bus_reset_clears_the_device_but_not_received_packets():
    """USB reset: address and EF 0, endpoints disabled with their toggles 0, a CTR not yet served kept, the reset
    lasting 10 ms before frames. Catches a stale address or toggle surviving into the next enumeration."""
    m = _bare()
    _powered(m)
    assert m.setup(bytes(8)) == "Ack"
    m.write(DADDR, 0x85)
    m.r.py("d.HostReset()")
    assert m.read(DADDR) == 0 and m.read(_epr(0)) & 0xF870 == 0x8000, hex(m.read(_epr(0)))
    assert m.read(ISTR) & RESET
    m.write(ISTR, 0)
    m.r.cmd('emulation RunFor "0.008"')
    assert not m.read(ISTR) & SOF
    m.r.cmd('emulation RunFor "0.004"')
    assert m.read(ISTR) & SOF
    first = m.read(FNR) & 0x7FF
    m.r.cmd('emulation RunFor "0.005"')
    assert (m.read(FNR) & 0x7FF) - first == 5


def test_enable_mask_table_and_status_bits():
    """EF off: no answer. The interrupt line: only flags whose CNTR mask is set. BTABLE: the table where it says.
    A SETUP leaves an unserved CTR_TX. EP_KIND on a control endpoint: an OUT that isn't empty is refused.
    Catches each of these ignored, which works with a driver that never depends on it."""
    m = _bare()
    _powered(m)
    irq = "d.IRQ.IsSet"
    m.write(DADDR, 0)
    assert m.setup(bytes(8)) == "None"
    m.write(DADDR, 0x80)
    m.write(BTABLE, 0x200)
    for off, v in ((0x200, 0x240), (0x202, 0), (0x204, 0x280), (0x206, 0x8400)):
        m.write(PMA + off, v)
    m.write(CNTR, WKUP)
    _toggle(m, 0, {4: VALID})
    assert m.in_(0)[0] == "Ack" and m.setup(b"abcdefgh") == "Ack"
    assert m.read(PMA + 0x280) == 0x6261 and m.read(PMA + 0x206) & 0x3FF == 8
    assert m.read(_epr(0)) & 0x8080 == 0x8080
    assert m.ask(irq) == "False"
    m.write(CNTR, CTR)
    assert m.ask(irq) == "True"
    m.write(BTABLE, 0)
    _powered(m)
    m.write(_epr(0), 0x0300 | m.read(_epr(0)) & 0x8080)
    assert m.out(0, b"x", False) == "Stall" and m.out(0, b"", False) == "Ack"


def test_what_is_not_simulated_is_logged_as_an_error():
    """Catches: firmware that sets up an isochronous or double-buffered endpoint, or charger detection, running on
    with no word that it gets nothing."""
    m = _bare()
    for epr, what in ((0x0403, "isochronous"), (0x0103, "double-buffered")):
        _powered(m)
        m.r.logged.clear()
        m.write(_epr(3), epr | VALID << 4 | VALID << 12)
        assert m.in_(3)[0] == "None" and m.out(3, b"x", False) == "None"
        assert any(what in x for x in m.r.logged), (what, m.r.logged)
    m.r.logged.clear()
    m.write(BCDR, 0x8001)
    m.write(BCDR, 0x8000)
    assert m.ask("d.Attached") == "True"
    assert any("charger" in x for x in m.r.logged), m.r.logged
    m.write(CNTR, 2)
    assert m.ask("d.Attached") == "False"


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
    m.r.py("d.HostResume()")
    assert not m.read(ISTR) & WKUP, "WKUP is for a peripheral in suspend mode"
    m.r.py("d.HostSuspend()")
    m.write(CNTR, 0x000C)
    m.write(ISTR, 0)
    m.r.cmd('emulation RunFor "0.005"')
    assert m.read(ISTR) & (SOF | ESOF | SUSP) == 0
    m.r.py("w = []")
    m.r.py("d.RemoteWakeup += lambda: w.append(1)")
    m.write(CNTR, 0x001C)
    m.r.cmd('emulation RunFor "0.002"')
    assert m.read(ISTR) & (SOF | ESOF | WKUP) == ESOF and m.ask("len(w)") == "1"
    m.r.py("d.HostResume()")
    assert m.read(ISTR) & WKUP and not m.read(CNTR) & 0x0004
    m.write(CNTR, 0)
    m.write(ISTR, 0)
    m.r.cmd('emulation RunFor "0.018"')
    assert not m.read(ISTR) & SOF
    m.r.cmd('emulation RunFor "0.004"')
    assert m.read(ISTR) & SOF


# ---------------------------------------------------------------------------- a whole board: HID
def _gamepad(*subs) -> Path:
    if not shutil.which("arm-none-eabi-gcc"):
        raise unittest.SkipTest("no arm-none-eabi-gcc")
    d = _folder("game pad")             # a space: paths go through Renode's monitor
    shutil.copytree(GAMEPAD / "board", d / "board")
    shutil.copytree(GAMEPAD / "firmware", d / "firmware", ignore=shutil.ignore_patterns("out"))
    usb_c = d / "firmware" / "usb.c"
    text = usb_c.read_text(encoding="utf-8")
    for old, new in subs:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    usb_c.write_text(text, encoding="utf-8")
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
    assert 0 <= u["out"][0]["t"] - 0.3 <= 0.0015, "an endpoint left alone for its interval is served at once"
    duty = [i["value"] for i in out["inputs"] if "value" in i]
    assert duty == [0, 2400 * (128 * 60 // 255) // 100], duty     # logic.c caps the motor at 60 %


# ---------------------------------------------------------------------------- the host, against devices that differ
OUT_EP = "    7, 5, 0x01, 3, 64, 0, 8                      /* EP1 OUT interrupt, 8 ms */\n"
IN_EP, INTERFACE = "7, 5, 0x81, 3, 64, 0, 1,", "9, 4, 0, 0, 2, 3, 0, 0, 0,"
CFG_LEN, ONE = "#define CFG_LEN (9 + 9 + 9 + 7 + 7)", "9, 2, CFG_LEN, 0, 1, 1,"


def _device(*subs) -> Machine:
    """The gamepad's firmware with its usb.c changed, on a bare chip."""
    d = _gamepad(*subs)
    m = Machine(d, d / "firmware" / "out" / "gamepad.elf")
    m.run(0.25)
    return m


def test_the_host_keeps_the_times_of_a_real_one():
    """USB 2.0 7.1.7.3 and 7.1.7.5: 100 ms from attach to reset, 10 ms of reset and 10 of recovery, twice (once to
    learn EP0's size); then EP1 IN every bInterval = 1 ms; a remote wakeup is answered; an MCU reset is a detach.
    Catches firmware that is too slow for a PC but passes on an impatient, or a too patient, host."""
    m = _device()
    try:
        assert U.summary(m.events)["errors"] == []
        at = {k: [e["t"] for e in m.events if e["event"] == k] for k in ("attached", "reset", "control")}
        assert len(at["reset"]) == 2 and abs(at["reset"][0] - at["attached"][0] - 0.1) < 1e-3, at
        for r in at["reset"]:
            assert next(t for t in at["control"] if t > r) - r >= 0.02, at
        n = int(m.ask(f"monitor.Machine['sysbus.{U.HOST}'].ReportCount"))
        m.run(0.1)
        assert abs(int(m.ask(f"monitor.Machine['sysbus.{U.HOST}'].ReportCount")) - n - 100) <= 10
        m.host("Suspend")
        m.run(0.01)
        cntr = m.read(CNTR)
        m.write(CNTR, cntr | 0x10)                  # RESUME, as firmware that wakes the PC sets it
        m.run(0.003)
        m.write(CNTR, cntr)
        m.run(0.05)
        assert [e["event"] for e in m.events if e["event"] in ("suspend", "remote_wakeup", "resume")] == [
            "suspend", "remote_wakeup", "resume"]
        m.r.cmd("machine Reset")
        m.run(0.01)
        assert "detached" in [e["event"] for e in m.events] and not U.summary(m.events)["configured"]
    finally:
        m.r.close()


def test_a_report_without_an_out_endpoint_goes_by_set_report():
    """Catches: SET_REPORT never sent or with the wrong data; text typed at a HID device vanishing unsaid; a wrong
    toggle from the device taken as good."""
    m = _device((OUT_EP, ""), (IN_EP, IN_EP[:-1]), (INTERFACE, INTERFACE.replace("0, 0, 2, 3", "0, 0, 1, 3")),
                (CFG_LEN, CFG_LEN.replace("7 + 7", "7")))
    try:
        m.host('SendReport "80"')
        m.type("hi")
        m.run(0.02)
        sent = [e for e in m.events if e["event"] == "control" and e["name"] == "set_report"]
        assert [(e["data"], e["error"], e["setup"]) for e in sent] == [("80", None, "2109000200000100")], sent
        assert [x["why"][:21] for x in U.summary(m.events)["errors"]] == ["2 typed bytes dropped"], m.events[-4:]
        e = m.read(_epr(1))
        m.write(_epr(1), e & 0x070F | 0x8080 | 0x40)            # flips DTOG_TX
        m.run(0.01)
        assert "data toggle" in U.summary(m.events)["errors"][-1]["why"]
    finally:
        m.r.close()


BAD = {     # what is wrong: (the change to the gamepad's usb.c, the error the host reports)
    "a 4-byte configuration header": ([("if (type == 2) {", "if (type == 2 && wLength == 9) { ep0_send(cfg_desc, 4, 9); return; }\n"
                                        "        if (type == 2) {")], "enumeration stopped at configuration_header: 4 bytes"),
    "a 9-byte device descriptor": ([("ep0_send(dev_desc, sizeof dev_desc, wLength)", "ep0_send(dev_desc, 9, wLength)")],
                                   "enumeration stopped at device_descriptor: 9 bytes"),
    "isochronous audio": ([(CFG_LEN, CFG_LEN[:-1] + " + 9 + 9 + 7)"), (ONE, ONE.replace("0, 1, 1", "0, 2, 1")), (
        OUT_EP, OUT_EP.replace("0, 8 ", "0, 8,") + "9,4,1,0,0,1,2,0,0, 9,4,1,1,1,1,2,0,0, 7,5,0x83,1,32,0,1\n")],
        "not simulated: endpoint 3 is isochronous"),
    "mass storage": ([(INTERFACE, "9, 4, 0, 0, 2, 8, 6, 0x50, 0,"), (IN_EP, "7, 5, 0x81, 2, 64, 0, 1,"),
                      (OUT_EP, OUT_EP.replace("0x01, 3", "0x01, 2"))], "not simulated: interface 0 (class 8, subclass 6)"),
    "a network function's data interface": ([(CFG_LEN, CFG_LEN[:-1] + " + 9 + 9)"), (ONE, ONE.replace("0, 1, 1", "0, 3, 1")), (
        OUT_EP, OUT_EP.replace("0, 8 ", "0, 8,") + "9,4,1,0,0,2,6,0,0, 9,4,2,0,0,10,0,0,0\n")],
        "not simulated: interface 2 (class 10, subclass 0) is enumerated and left alone: the simulated host has no driver"),
    "a total length one short": ([(CFG_LEN, CFG_LEN.replace("7)", "7 - 1)")), ("static const uint8_t cfg_desc[CFG_LEN]", "static const uint8_t cfg_desc[]")],
                                 "enumeration stopped at configuration_descriptor: the descriptor at byte 34"),
    "a report longer than its endpoint": ([(IN_EP, IN_EP.replace("64", "4"))], "endpoint 1 IN sent 7 bytes"),
    "a status stage with data": ([("    BT_COUNT_TX(BT_EP0) = 0;\n    tx_left = 0;", "    BT_COUNT_TX(BT_EP0) = 1;\n    tx_left = 0;")],
                                 "status stage was not an empty DATA1"),
    "a data stage starting with DATA0": ([("    tx_zlp = (len < wlength)", "    USB_EPR(0) = (USB_EPR(0) & EP_MASK) | EP_CTR_RX | "
                                           "EP_CTR_TX | EP_DTOG_TX;\n    tx_zlp = (len < wlength)")], "wrong data toggle in the data stage"),
}


def test_the_host_says_why_a_device_fails():
    """Catches: an enumeration that stops, or a function left unused, with an empty error list."""
    def errors(what):
        m = _device(*BAD[what][0])
        try:
            s = U.summary(m.events)
            return [e["why"] for e in s["errors"]] + [f"not simulated: {w}" for w in s["not_simulated"]]
        finally:
            m.r.close()
    with ThreadPoolExecutor(min(3, os.cpu_count() or 1)) as pool:
        got = dict(zip(BAD, pool.map(errors, BAD)))
    unsaid = {what: got[what] for what, (_, why) in BAD.items() if not any(why in e for e in got[what])}
    assert not unsaid, unsaid


# ---------------------------------------------------------------------------- the second driver: CDC
def test_other_peripherals_without_a_model_are_still_named():
    """The DAC next to USB in the pin file. Catches: the USB note taking the place of all the other notes."""
    d = _gamepad()
    pins = d / "firmware" / "pins.json"
    data = json.loads(pins.read_text(encoding="utf-8"))
    data["pins"]["PA4"] = {**data["pins"].get("PA4", {}), "function": "DAC_OUT1"}
    pins.write_text(json.dumps(data), encoding="utf-8")
    ex = export_renode(str(next((d / "board").glob("*.kicad_sch"))), str(d / "out"), str(d / "firmware"))
    notes = [x for x in ex["not_modelled"] if x.startswith(("DAC", "USB"))]
    assert len(notes) == 2 and notes[0].startswith("DAC (PA4)") and notes[1] == U.LIMITS, notes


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


@pytest.mark.parametrize("length", [16, 20])
def test_a_report_longer_than_its_packets_is_one_report(length):
    """usb_long_report.c sends each report in packets of 8 bytes. Catches: every packet taken for a report (the descriptor says 16 or 20 bytes, so all
    were "the wrong length"), and a report that ends with a full packet never told."""
    d = _folder("long")
    (d / "fw.ld").write_text("""MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 16K RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 4K }
_estack = 0x20001000; SECTIONS { .text : { KEEP(*(.isr_vector)) *(.text*) *(.rodata*) } > FLASH .bss (NOLOAD) : { *(.bss*) *(.data*) } > RAM }
""", encoding="utf-8")
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m0", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", f"-DLEN={length}", "-T", str(d / "fw.ld"),
                    str(HERE / "firmware" / "usb_long_report.c"), "-lgcc", "-o", str(d / "fw.elf")], check=True, capture_output=True, timeout=60)
    m = Machine(d, d / "fw.elf")
    try:
        m.run(0.2)
    finally:
        m.r.close()
    got = [e["data"] for e in m.events if e["event"] == "report"]
    assert len(got) > 5 and [e for e in m.events if e["event"] in ("error", "limit")] == [], m.events[:20]
    assert got == [bytes((n + i) % 256 for i in range(length)).hex() for n in range(len(got))]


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
