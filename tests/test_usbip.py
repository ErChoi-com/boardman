"""The simulated USB device handed to a real computer over USB/IP (data/renode/BoardmanUsbIp.cs).

Two clients: one written here, which sends the protocol's bytes one by one, and a stock Linux kernel in QEMU, whose own
hid-generic, evdev and cdc-acm drivers take the device. Two devices: the STM32F072 in Renode, and
the RP2040 in rp2040js with TinyUSB's own examples, unmodified (TINYUSB_PATH: a checkout). The kernel needs qemu-system-x86_64, busybox (static), zstd, cpio
and BOARDMAN_LINUX: a folder with an Ubuntu kernel's packages unpacked (linux-image, linux-modules, linux-modules-extra).
"""
import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
import test_fwsim_rp2040 as R
import test_usb as T
from kicad_mcp.sim import bench as B
from kicad_mcp.sim import fwsim
from kicad_mcp.sim import usb_overlay as U

HERE = Path(__file__).resolve().parent
MODULES = ("hid/hid", "hid/hid-generic", "hid/usbhid/usbhid", "usb/usbip/usbip-core", "usb/usbip/vhci-hcd", "usb/class/cdc-acm",
           "usb/storage/usb-storage",
           "input/joydev")


def _listen(m) -> int:
    m.host("Paused true")
    return int(m.r.cmd(f"sysbus.{U.USBIP} Listen 0").strip().split()[-1], 0)


class Client:
    """One connection to the server; the machine only moves when this waits for an answer."""

    def __init__(self, m, port: int):
        self.m, self.seq = m, 0
        self.s = socket.create_connection(("127.0.0.1", port), 10)

    def read(self, n: int) -> bytes:
        b = b""
        for _ in range(200):
            self.s.settimeout(0.05)
            try:
                while len(b) < n:
                    got = self.s.recv(n - len(b))
                    if not got:
                        raise EOFError
                    b += got
                return b
            except TimeoutError:
                self.m.run(0.005)
        raise AssertionError(f"{len(b)} of {n} bytes: {b.hex()}")

    def attach(self, bus: bytes = b"1-1") -> tuple[int, bytes]:
        self.s.sendall(struct.pack(">HHI32s", 0x0111, 0x8003, 0, bus))
        status = struct.unpack(">HHI", self.read(8))
        assert status[:2] == (0x0111, 3), status
        return status[2], self.read(312) if status[2] == 0 else b""

    def submit(self, ep: int, into: bool, length: int, data: bytes = b"", setup: bytes = bytes(8), interval=0, flags=0, packets=0) -> int:
        self.seq += 1
        self.s.sendall(struct.pack(">10I", 1, self.seq, 0x10005, int(into), ep, flags, length, 0, packets, interval) + setup + data)
        return self.seq

    def answer(self, into: bool) -> tuple[int, int, int, bytes]:
        """(command, seqnum, status, data)"""
        h = struct.unpack(">5I5i8x", self.read(48))
        return h[0], h[1], h[5], self.read(h[6]) if into and h[0] == 3 else b""

    def control(self, *setup, data: bytes = b"") -> tuple[int, bytes]:
        into = bool(setup[0] & 0x80)
        n = self.submit(0, into, setup[4], data, struct.pack("<BBHHH", *setup))
        command, seq, status, got = self.answer(into)
        assert (command, seq) == (3, n), (command, seq, n)
        return status, got


def _the_rest_goes_on(c: Client, status):
    """On a serial port that echoes: a request for one interface or endpoint leaves the others alone, and too many end the connection."""
    conf = c.control(0x80, 6, 0x0200, 0, 255)[1]
    i, bulk = 0, {}
    while i < len(conf):
        if conf[i + 1] == 5 and conf[i + 3] == 2:
            bulk.setdefault(bool(conf[i + 2] & 0x80), conf[i + 2] & 15)         # the serial port's come first
        i += conf[i]
    assert c.control(0, 9, 1, 0, 0) == (0, b"") and c.control(0x21, 0x22, 3, 0, 0) == (0, b"")

    def echo(word: bytes) -> bytes:
        back, out = c.submit(bulk[True], True, 64), c.submit(bulk[False], False, len(word), word)
        got = {}
        while len(got) < 2:
            _, seq, _, _, _, st, n, *_ = struct.unpack(">5I5i8x", c.read(48))
            got[seq] = (st, c.read(n) if seq == back else b"")
        assert got[out][0] == 0, got
        return got[back][1]
    assert echo(b"ONE") == b"ONE"                       # each endpoint's next packet is DATA1 now
    assert c.control(1, 11, 0, 0, 0) == (0, b"")        # SET_INTERFACE of the port's control interface, not of its data
    assert [echo(w) for w in (b"TWO", b"THREE")] == [b"TWO", b"THREE"]
    # an isochronous request: 16 bytes a packet follow its data, and its answer has them too
    for into in (False, True):
        lost = c.submit(bulk[into], into, 192, bytes(0 if into else 192) + b"".join(struct.pack(">4I", 64 * k, 64, 0, 0) for k in range(3)), packets=3)
        head = struct.unpack(">5I5i8x", c.read(48))
        assert (head[0], head[1], head[5], head[6], head[8]) == (3, lost, 0, 0, 3), head
        assert [struct.unpack(">4i", c.read(16)) for _ in range(3)] == [(64 * k, 64, 0, -18) for k in range(3)]
    assert echo(b"FOUR") == b"FOUR" and ";" not in status(), status()
    try:
        for _ in range(1100):               # the end can come while the last of them are being sent
            c.submit(bulk[True], True, 64)
        c.read(1)
        raise AssertionError("over 1000 requests are kept")
    except (EOFError, ConnectionError):
        pass
    assert "over 1000 requests" in status(), status()


def test_a_usbip_client_gets_the_device_and_every_answer_the_protocol_asks_for():
    """Devlist, import, descriptors, a stalled request, reports, an URB taken back, and a second client after the first.
    Catches: a wrong field in the import reply, a STALL not told as -EPIPE, data toggles kept over a reset, an URB that
    never comes back, two clients at once."""
    d = T._gamepad()
    m = T.Machine(d, d / "firmware" / "out" / "gamepad.elf")
    open_: list = []

    def client() -> Client:
        open_.append(Client(m, port))
        return open_[-1]
    try:
        port = _listen(m)
        early = client()
        assert early.attach()[0] == 1                   # not enumerated yet
        m.run(0.3)
        ls = client()
        ls.s.sendall(struct.pack(">HHI", 0x0111, 0x8005, 0))
        assert ls.read(12) == bytes.fromhex("011100050000000000000001")
        dev, faces = ls.read(312), ls.read(4)
        assert dev[256:288].rstrip(b"\0") == b"1-1" and faces[0] == 3, (dev[256:], faces)
        assert client().attach(b"9-9")[0] == 1
        for turn in range(2):
            c = client()
            status, info = c.attach()
            assert status == 0 and info == dev, (status, info[256:].hex())
            busnum, devnum, speed, vid, pid = struct.unpack(">IIIHH", info[288:304])
            assert (busnum, devnum, speed) == (1, 5, 2)
            status, desc = c.control(0x80, 6, 0x0100, 0, 64)
            assert status == 0 and len(desc) == 18 and struct.unpack("<HH", desc[8:12]) == (vid, pid), (status, desc.hex())
            status, conf = c.control(0x80, 6, 0x0200, 0, 255)
            assert status == 0 and len(conf) == struct.unpack("<H", conf[2:4])[0] and conf[4] == info[311] == 1, (status, conf.hex())
            assert c.control(0xC0, 0x77, 0, 0, 4) == (-32, b"")              # a request the device lacks
            assert c.control(0x00, 9, 1, 0, 0) == (0, b"")
            first = [c.submit(1, True, 64, interval=1) for _ in range(5)]
            got = [c.answer(True) for _ in first]
            assert [g[1] for g in got] == first and all(g[2] == 0 and len(g[3]) == len(got[0][3]) > 0 for g in got), got
            assert c.submit(9, True, 64) and c.answer(True)[2] == -32        # an endpoint it hasn't got
            slow = c.submit(1, True, 64, interval=1)                         # taken back before the machine runs on
            c.seq += 1
            c.s.sendall(struct.pack(">6I24x", 2, c.seq, 0x10005, 0, 0, slow))
            assert c.answer(False)[:3] == (4, c.seq, -104)
            quiet, other = client(), client()                                # one says nothing
            other.s.sendall(struct.pack(">HHI", 0x0111, 0x8005, 0))
            assert other.read(12)[11] == 1 and client().attach()[0] == 1, "a device in use is listed, and refused"
            quiet.s.settimeout(10)
            assert quiet.s.recv(1) == b"", "a client that says nothing keeps its connection"
            assert ";" not in m.r.cmd(f"sysbus.{U.USBIP} Status"), "an error, and nothing went wrong"
            if turn:                                    # and one that takes no answers must not stop the machine
                c.s.settimeout(20)
                one = struct.pack(">10I", 1, 1, 0x10005, 1, 9, 0, 64, 0, 0, 1) + bytes(8)
                for _ in range(300):
                    c.s.sendall(one * 1000)
                time.sleep(1)
                t0 = time.monotonic()
                m.run(0.01)
                assert time.monotonic() - t0 < 30 and "took no data" in m.r.cmd(f"sysbus.{U.USBIP} Status")
            c.s.close()
            time.sleep(0.2)
            m.run(0.3)                                  # the port is reset for the next one
        assert "ready" in m.r.cmd(f"sysbus.{U.USBIP} Status")
    finally:
        for c in open_:
            c.s.close()
        m.r.close()


def test_one_interfaces_requests_leave_the_others_alone():
    """Renode's server, on libopencm3's serial port: see _the_rest_goes_on.
    Catches: SET_INTERFACE that starts every endpoint's toggles over, so that the others lose a packet; an isochronous request
    whose packet list is taken for the next command, which unplugs the device; requests kept without a limit."""
    m = T._cdc.__wrapped__()                            # one of its own: the shared one stays as it is
    try:
        port = _listen(m)
        m.run(0.3)
        c = Client(m, port)
        with c.s:
            assert c.attach()[0] == 0
            _the_rest_goes_on(c, lambda: m.r.cmd(f"sysbus.{U.USBIP} Status"))
    finally:
        m.r.close()


def test_the_bench_offers_usbip_again_after_a_restart():
    """Catches: a power-cycle that closes the port without a word."""
    d = T._gamepad()
    b = B.make_bench(str(next((d / "board").glob("*.kicad_sch"))), str(d / "firmware" / "out" / "gamepad.elf"), str(d / "firmware"))
    try:
        port = b.usbip()
        b.run(0.3)
        b.restart()
        b.run(0.3)
        assert b.usbip_port == port and "ready" in b.usbip_status() and b.errors == [], (b.usbip_status(), b.errors)
        socket.create_connection(("127.0.0.1", port), 5).close()
    finally:
        b.close()


def test_a_port_that_is_taken_leaves_the_simulated_host_its_device():
    """Catches: the host paused for a server that never listened, so that the board's reports stopped without a word."""
    d = T._gamepad()
    b = B.make_bench(str(next((d / "board").glob("*.kicad_sch"))), str(d / "firmware" / "out" / "gamepad.elf"), str(d / "firmware"))
    try:
        with socket.create_server(("127.0.0.1", 0)) as taken:
            with pytest.raises(ValueError, match="port"):
                b.usbip(taken.getsockname()[1])
        b.run(0.3)
        assert b.usbip_port is None and "False" in b.backend._r.cmd(f"sysbus.{b.plan['usb']} Paused")
    finally:
        b.close()


# ---------------------------------------------------------------------------- a real Linux host
def _skip(why: str):
    """Not here; but the Linux CI job installs everything, so there it is a failure."""
    assert not (os.environ.get("CI") and sys.platform == "linux"), why
    raise unittest.SkipTest(why)


def _linux() -> tuple[Path, Path]:
    """(kernel, initramfs with this test's client)"""
    root = Path(os.environ.get("BOARDMAN_LINUX") or "/nonexistent")
    kernel = next(iter(sorted((root / "boot").glob("vmlinuz-*"))), None)
    missing = [x for x in ("qemu-system-x86_64", "busybox", "zstd", "cpio", "gcc") if not shutil.which(x)]
    if not kernel or missing:
        _skip(f"no Linux to run: BOARDMAN_LINUX has {'a' if kernel else 'no'} kernel, missing {missing}")
    d = T._folder("linux")
    for x in ("bin", "mod", "dev", "proc", "sys"):
        (d / "root" / x).mkdir(parents=True, exist_ok=True)
    subprocess.run(["gcc", "-static", "-O1", "-w", "-o", str(d / "root" / "bin" / "guest"), str(HERE / "firmware" / "usbip_guest.c")],
                   check=True)
    shutil.copy(shutil.which("busybox"), d / "root" / "bin" / "busybox")
    drivers = root / "lib" / "modules" / kernel.name.removeprefix("vmlinuz-") / "kernel" / "drivers"
    for x in MODULES:
        subprocess.run(["zstd", "-dqf", str(drivers / f"{x}.ko.zst"), "-o", str(d / "root" / "mod" / (Path(x).name + ".ko"))], check=True)
    init = d / "root" / "init"
    init.write_text("""#!/bin/busybox sh
B=/bin/busybox
$B mount -t devtmpfs d /dev; $B mount -t proc p /proc; $B mount -t sysfs s /sys
cd /mod; /bin/guest mod hid.ko hid-generic.ko usbhid.ko usbip-core.ko vhci-hcd.ko cdc-acm.ko usb-storage.ko joydev.ko
$B ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up
/bin/guest 10.0.2.2 $($B sed 's/.*bport=\\([0-9]*\\).*/\\1/' /proc/cmdline) $($B sed 's/.*bsec=\\([0-9]*\\).*/\\1/' /proc/cmdline)
$B dmesg | $B grep -E "usb 1-|hid|input:|cdc_acm|usb-storage|sda|FAT"
$B poweroff -f
""", encoding="utf-8")
    init.chmod(0o755)
    subprocess.run("find . | cpio -o -H newc 2>/dev/null | gzip -1 > ../init.gz", shell=True, check=True, cwd=d / "root")
    return kernel, d / "init.gz"


def _boot(port: int, seconds: int):
    kernel, init = _linux()
    return subprocess.Popen(["qemu-system-x86_64", "-M", "q35", "-accel", "tcg", "-m", "256", "-nographic", "-no-reboot", "-kernel", str(kernel),
                             "-initrd", str(init), "-nic", "user,model=virtio-net-pci", "-append",
                             f"console=ttyS0 quiet bport={port} bsec={seconds}"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def _until_done(m, q) -> str:
    """The machine in step with the wall clock until the Linux is off again; what that printed."""
    try:
        start, t = time.monotonic(), 0.0
        while q.poll() is None and time.monotonic() - start < 100:
            m.run(0.02)
            t += 0.02
            time.sleep(max(0.0, start + t - time.monotonic()))
        return q.communicate(timeout=10)[0].decode("utf-8", "replace")
    finally:
        q.kill()
        m.host("Paused false")


# the board's buttons and the kernel's codes for a gamepad's buttons 1, 2, ... (BTN_GAMEPAD on)
BUTTONS = {n: 0x130 + i for i, n in enumerate(("A", "B", "X", "Y", "L", "R", "SELECT", "START"))}


def test_linux_takes_the_gamepad_and_its_axes_follow_the_board():
    """The kernel's HID and input drivers name the device, report the stick's volts x 255 / 3.3 and each button pressed on
    the board as that button; the report Linux sends (200 of 255) sets the motor's PWM, which the firmware scales to 60 %
    at most. Catches: a report descriptor only this project's own host understands, input reports late or doubled, buttons
    swapped, output reports lost."""
    _linux()
    d = T._gamepad()
    sch = str(next((d / "board").glob("*.kicad_sch")))
    b = B.make_bench(sch, str(d / "firmware" / "out" / "gamepad.elf"), str(d / "firmware"))
    q = None
    try:
        nets = [a["net"] for a in b.plan["analog"]][:2]
        b.set(nets[0], 0.3)
        b.set(nets[1], 3.0)
        b.run(0.3)
        q = _boot(b.usbip(), 16)
        b.speed = 1.0
        b.resume()
        end = time.monotonic() + 90
        while "attached" not in b.usbip_status() and time.monotonic() < end and q.poll() is None:
            time.sleep(0.2)
        time.sleep(4)
        b.set(nets[0], 1.65)
        for name in (*BUTTONS, "UP"):
            for down in (True, False):
                b.press(name, down)
                time.sleep(0.2)
        time.sleep(4)
        drive = [x["drive"] for x in b.state()["loads"].values()]
        out = q.communicate(timeout=60)[0].decode("utf-8", "replace")
        errors, status = b.errors, b.usbip_status()
    finally:
        if q and q.poll() is None:
            q.kill()
        b.close()
    lines = [x for x in out.splitlines() if x.startswith("G ")]
    assert any(re.search(r"evdev .*Gamepad.* 1209:4701", x) for x in lines), lines or out[-2000:]
    ax = [re.findall(r"code 0 value (\d+)", x)[0] for x in lines if re.search(r"type 3 code 0 value", x)]
    assert ax and abs(int(ax[-1]) - round(1.65 / 3.3 * 255)) <= 1, lines
    assert any("output report written 2" in x for x in lines) and abs(max(drive) - 200 / 255 * 0.6) < 0.01, (drive, lines)
    keys = [tuple(map(int, re.findall(r"code (\d+) value (\d+)", x)[0])) for x in lines if "type 1 " in x]
    assert keys == [(code, v) for code in BUTTONS.values() for v in (1, 0)], keys
    assert re.findall(r"type 3 code 17 value (-?\d+)", out) == ["-1", "0"], lines       # the d-pad: ABS_HAT0Y
    assert "hid-generic 0003:1209:4701" in out and "Gamepad" in out, out[-2000:]
    assert errors == [] and ";" not in status, (errors, status)


def test_linux_refuses_a_broken_report_descriptor():
    """The gamepad with its descriptor's last byte, End Collection, turned into padding: the kernel still enumerates it, and its HID
    driver says what is wrong and makes no input device. Catches: a run called recognised because the device was attached."""
    _linux()
    d = T._gamepad(("    0xC0               /* End Collection */", "    0x00"))
    m = T.Machine(d, d / "firmware" / "out" / "gamepad.elf")
    q = _boot(_listen(m), 4)
    out = _until_done(m, q)
    assert "New USB device found, idVendor=1209, idProduct=4701" in out, out[-2500:]
    assert "unbalanced collection at end of report description" in out and "failed with error -22" in out, out[-2500:]
    assert "G evdev" not in out and "input: DIY" not in out, out[-2500:]


def test_linux_opens_the_cdc_port_and_gets_every_byte_back():
    """libopencm3's unmodified CDC driver under Linux's cdc-acm: three lines of 180 characters, each several packets.
    Catches: bytes lost or doubled over packets, a zero-length packet missing at the end of a transfer."""
    _linux()
    m = T._cdc()
    out = _until_done(m, _boot(_listen(m), 6))
    lines = re.findall(r"G tty (\d+) chars '(.*?)'", out)
    abc = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    assert lines == [("180", "".join(abc[(i + k) % 26] for i in range(180))) for k in range(3)], (lines, out[-2500:])


# ----------------------------------------------------------------------------- the RP2040, with TinyUSB's firmware
class Pico:
    """TinyUSB's example on an RP2040 alone, with the few things Client and _until_done use of a machine."""

    def __init__(self, example: str):
        root = Path(os.environ.get("TINYUSB_PATH") or "/nonexistent")
        sdk = Path(os.environ.get("PICO_SDK_PATH") or "/nonexistent")
        missing = [x for x in ("arm-none-eabi-gcc", "cmake", "ninja") if not shutil.which(x)]
        if missing or not (root / "examples").is_dir() or not (sdk / "pico_sdk_init.cmake").is_file():
            _skip(f"TinyUSB's examples need TINYUSB_PATH, PICO_SDK_PATH and {missing or 'nothing else'}")

        def build():
            d = T._folder(example)
            for cmd in (["cmake", "-S", root / "examples" / "device" / example, "-B", d, "-G", "Ninja", "-DBOARD=raspberry_pi_pico",
                         "-DFAMILY=rp2040", f"-DPICO_SDK_PATH={sdk}", f"-DPICO_TINYUSB_PATH={root}", "-DPICO_NO_PICOTOOL=1"], ["ninja", "-C", d]):
                r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=600)
                assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
            return str(d / f"{example}.elf")
        self.said: list = []
        self.elf = R._once(f"tinyusb {example}", build)
        self.w = fwsim.Worker("rp2040", self.elf, avcc=3.3, aref=None, pins=["GPIO25"], pulls={})
        self.port = self.w.call({"op": "usbip", "port": 0})["port"]

    def run(self, seconds: float):
        s = self.w.run(seconds)
        self.said += s["notes"] + s["faults"]

    def host(self, _command: str):
        pass

    def status(self) -> str:
        return self.w.call({"op": "usbip_status"})["status"]


def test_the_rp2040s_usb_port_packet_by_packet():
    """The controller's registers without firmware or network: what usb.h in the Pico SDK says of each.
    Catches: the second of two finished buffers lost or taken for the first, a repeated packet stored twice, a revoked buffer sent,
    a stall without its arm bit, frames that never end their interrupt, a wakeup or a device that never answers without a word."""
    try:
        cmd = [fwsim.node_exe(), str(HERE / "firmware" / "rp2040_usb_port.mjs"), str(fwsim.find_package("rp2040js")),
               str(Path(fwsim.WORKER).parent / "rp2040_usb.mjs")]
    except FileNotFoundError as e:
        _skip(str(e))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    ack = {"is": "ack"}
    in2, out2 = 1 << 4, 1 << 5
    assert json.loads(r.stdout) == {
        "off": False, "on": True, "reset": [1, 0], "afterReset": [0, 1],
        "address": ["none", "ack", 0x04030201, 1], "closed": "none", "idle": ["nak", "nak"],
        "in": [{**ack, "data": [10, 11], "data1": False}, {**ack, "data": [20], "data1": True}, {"is": "nak"}],
        "inEvents": [[in2, 0], [in2, in2], [0, 0]], "inLeft": 0,
        "out": ["ack", "ack", 1, "ack", "nak"], "outEvents": [[out2, 0], [out2, out2]], "outData": [[1, 2, 3], 4, 3, 1],
        "first": [10], "abort": ["nak", in2, 1], "again": [[10], 0], "stall": ["nak", "stall", "nak", "stall"],
        "sof": [1, 2, 0], "dropped": [False, 0, 0], "notes": ["USB remote wakeup: the bus is never suspended here, so it wakes nothing"],
        "deaf": ["no device, 0 transfers", "no device, 0 transfers; the device failed request 6 (-110, 0 of 8 bytes)"]}


def test_the_rp2040_answers_a_usbip_client_as_the_protocol_asks():
    """TinyUSB's serial port and disk: the descriptors, a request it lacks, bulk data of every awkward length both ways, a
    transfer taken back, one client at a time, a client that says nothing, and one that comes after another has gone.
    Catches: lost or doubled packets (the data toggles, the second buffer), a buffer finished before the host asks."""
    m, open_ = Pico("cdc_msc"), []

    def client() -> Client:
        open_.append(Client(m, m.port))
        return open_[-1]
    try:
        m.run(0.3)
        c = client()
        c.s.sendall(struct.pack(">HHI", 0x0111, 0x8005, 0))
        assert c.read(12)[8:] == bytes([0, 0, 0, 1])
        dev, faces = c.read(312), c.read(12)
        assert struct.unpack(">HH", dev[300:304]) == (0xCAFE, 0x4007) and [faces[i] for i in (0, 4, 8)] == [2, 10, 8], faces.hex()
        c = client()
        assert c.attach() == (0, dev) and client().attach()[0] == 1
        status, conf = c.control(0x80, 6, 0x0200, 0, 255)
        assert status == 0 and len(conf) == struct.unpack("<H", conf[2:4])[0] == 98, (status, conf.hex())
        assert c.control(0xC0, 0x77, 0, 0, 4) == (-32, b"") and c.control(0x00, 9, 1, 0, 0) == (0, b"")
        assert c.control(0x21, 0x22, 3, 0, 0) == (0, b"")                      # DTR and RTS: a program has opened the port
        # sixteen reads waiting, as Linux's cdc-acm has: this firmware's echo drops what nobody reads
        reads = [c.submit(2, True, 512) for _ in range(16)]
        for n in (1, 63, 64, 65, 127, 128, 200, 256, 448):
            data, back, turn = bytes((7 * n + i) % 251 for i in range(n)), b"", 0
            c.submit(2, False, n, data)
            while len(back) < n and turn < 200:
                turn += 1
                head = struct.unpack(">5I5i8x", c.read(48))
                assert head[0] == 3 and head[5] == 0, head
                if head[1] in reads:
                    assert head[1] == reads.pop(0), "reads answered out of order"
                    back += c.read(head[6])
                    reads.append(c.submit(2, True, 512))
            assert back == data, (n, len(back), turn)
        slow = reads[-1]
        c.seq += 1
        c.s.sendall(struct.pack(">6I24x", 2, c.seq, 0x10005, 0, 0, slow))
        assert c.answer(False)[:3] == (4, c.seq, -104)
        quiet = client()
        quiet.s.settimeout(10)
        assert quiet.s.recv(1) == b"", "a client that says nothing keeps its connection"
        assert ";" not in m.status() and "attached" in m.status(), m.status()
        c.s.close()
        time.sleep(0.2)
        m.run(0.3)
        c = client()
        assert "ready" in m.status() and c.attach() == (0, dev), m.status()
        _the_rest_goes_on(c, m.status)
        assert m.said == [], m.said
    finally:
        for c in open_:
            c.s.close()
        m.w.close()


def test_a_reset_of_the_rp2040_unplugs_its_usb_device():
    """The USB block reset by the firmware, and the whole chip twice: the client's connection ends, and the device is offered again
    once the firmware has set it up. Catches: a client left attached to nothing, a device that never comes back."""
    m = Pico("cdc_msc")
    m.w.close()
    image = fwsim.elf_image(m.elf)
    load = {"chip": "rp2040", "lib": str(fwsim.find_package("rp2040js").resolve()), "avcc": 3.3, "aref": None, "pins": [], "pulls": {}, "segments": [
        {"space": s["space"], "addr": s["addr"], "b64": base64.b64encode(s["data"]).decode()} for s in image["segments"]]}
    r = subprocess.run([fwsim.node_exe(), str(HERE / "firmware" / "rp2040_usb_reset.mjs"), str(Path(fwsim.WORKER).parent)],
                       input=json.dumps(load), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    assert json.loads(r.stdout) == {"start": "ready", "attached": ["attached", 320, False], "block": ["no device", True], "chip": "ready",
                                    "whileAttached": ["no device", True], "again": "ready", "errors": []}


def test_linux_takes_tinyusbs_serial_port_and_disk():
    """The kernel's cdc-acm driver echoes text through the port, and its usb-storage and file system drivers read the disk's
    file and write one. Catches: a composite device or a bulk endpoint only this project's own client understands."""
    _linux()
    m = Pico("cdc_msc")
    try:
        out = _until_done(m, _boot(m.port, 8))
    finally:
        m.w.close()
    abc = "abcdefghijklmnopqrstuvwxyz"
    lines = re.findall(r"G tty (\d+) chars '(.*?)'", out)
    assert lines == [("180", "".join(abc[(i + k) % 26] for i in range(180))) for k in range(3)], (lines, out[-2500:])
    assert "ttyACM0: USB ACM device" in out and "usb-storage 1-1:1.2: USB Mass Storage device detected" in out, out[-2500:]
    assert re.search(r"G disk readme \d+ 'This is tinyusb's MassStorage Class demo\.", out), out[-2500:]
    assert "G disk file 16 'written by Linux'" in out and "I/O error" not in out, out[-2500:]


def test_linux_takes_tinyusbs_composite_hid():
    """One interface with a keyboard, a mouse, a stylus and a gamepad behind report IDs: four input devices of the kernel's, and the
    serial number the firmware reads from its flash chip. Catches: a long report descriptor cut or repeated in its packets."""
    _linux()
    m = Pico("hid_composite")
    try:
        out = _until_done(m, _boot(m.port, 4))
    finally:
        m.w.close()
    names = re.findall(r"input: TinyUSB TinyUSB Device ?(.*?) as /devices/platform/vhci_hcd", out)
    assert names == ["Keyboard", "Mouse", "Stylus", ""], (names, out[-2500:])
    assert "SerialNumber: B0B1B2B3B4B5B6B7" in out and "hid-generic 0003:CAFE:400F.0001: input,hidraw0" in out, out[-2500:]


def test_the_bench_offers_an_rp2040_boards_usb():
    """Catches: a Pico board whose USB the bench refuses, or forgets at a restart."""
    m = Pico("hid_composite")
    m.w.close()
    b = B.make_bench(R._board("MCU_Module:RaspberryPi_Pico", "RaspberryPi_Pico"), m.elf)
    try:
        port = b.usbip()
        b.run(0.3)
        b.restart()
        b.run(0.3)
        assert b.usbip_port == port and "ready" in b.usbip_status() and b.errors == [], (b.usbip_status(), b.errors)
        assert not [n for n in b.state().get("notes", []) + b.plan["not_simulated"] if "USB: no" in n], b.plan["not_simulated"]
    finally:
        b.close()
