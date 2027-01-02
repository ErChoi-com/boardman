#!/usr/bin/env python3
"""Plays the computer for the gamepad's cable side: starts the test program, asks it everything Windows and Linux ask when a
pad is plugged in, and reads the answers against the rules. Needs no USB and no special rights.

python3 check.py <build>/zephyr/zephyr.exe [Linux' xpad.c]"""
import os
import re
import socket
import struct
import subprocess
import sys
import time

MS_OS_20 = "df60ddd88945c74c9cd2659d9e648a9f"       # Microsoft OS 2.0 Descriptors Specification, table 4
wrong = 0


def check(ok, what):
    global wrong
    wrong += not ok
    print("ok   " if ok else "WRONG", what)


class Plug:
    """One USB/IP connection: docs.kernel.org/usb/usbip_protocol.html"""
    def __init__(self):
        for _ in range(50):
            try:
                self.s = socket.create_connection(("198.51.100.1", 3240), 2)
                break
            except OSError:
                time.sleep(.1)
        self.n = 0
        self.s.sendall(struct.pack(">HHI", 0x0111, 0x8003, 0) + b"1-1".ljust(32, b"\0"))
        code = struct.unpack(">HHI", self.get(8))
        check(code[1:] == (3, 0), "the plug is there")
        self.get(312)

    def get(self, n):
        d = b""
        while len(d) < n:
            part = self.s.recv(n - len(d))
            if not part:
                raise EOFError
            d += part
        return d

    def go(self, ep, into, setup=bytes(8), data=b"", length=0):
        self.n += 1
        length = length if into else len(data)
        self.s.sendall(struct.pack(">IIIIIIIII", 1, self.n, 0x10001, into, ep, 0, length, 0, 0) + struct.pack(">I", 1) + setup + (b"" if into else data))
        h = struct.unpack(">IIIIIiIIII", self.get(40))
        self.get(8)
        return (h[5], self.get(h[6]) if into and h[6] else b"")

    def ask(self, kind, request, value, index, length):
        status, d = self.go(0, 1, struct.pack("<BBHHH", kind, request, value, index, length), length=length)
        return d if status == 0 else None

    def descriptor(self, kind, n=0, length=255, lang=0):
        return self.ask(0x80, 6, kind << 8 | n, lang, length)


def parts(d):
    while d:
        yield d[:d[0]]
        d = d[d[0]:]


def text(p, n):
    return p.descriptor(3, n, 255, 0x409)[2:].decode("utf-16le")


def common(p, want_usb):
    dev = p.descriptor(1, length=18)
    usb, cls, sub, proto, ep0, vid, pid, rev, maker, product, serial, configs = struct.unpack("<HBBBBHHHBBBB", dev[2:])
    check((vid, pid) == (0x1209, 1) and usb == want_usb and ep0 == 64 and configs == 1, f"device {vid:04x}:{pid:04x}, USB {usb:04x}, revision {rev:04x}")
    print("      names:", text(p, maker), "/", text(p, product), "/", text(p, serial))
    cfg = p.descriptor(2, length=9)
    total = struct.unpack("<H", cfg[2:4])[0]
    cfg = p.descriptor(2, length=total)
    check(len(cfg) == total and sum(len(x) for x in parts(cfg)) == total, f"configuration of {total} bytes: " + cfg.hex(" "))
    return list(parts(cfg)), text(p, serial)


def xbox(p, xpad):
    cfg, serial = common(p, 0x0210)
    face = [x for x in cfg if x[1] == 4]
    eps = {x[2]: x for x in cfg if x[1] == 5}
    cls = face[0][5:8]
    check(len(face) == 1 and tuple(cls) == (0xFF, 0x5D, 0x01), "one interface, class ff 5d 01")
    check(face[0][4] == 2 and all(e[3] == 3 for e in eps.values()) and {e >> 7 for e in eps} == {0, 1}, "two interrupt endpoints, one each way (xpad_probe)")
    check(eps[0x81][6] == 1, "fetched every millisecond")
    own = next(x for x in cfg if x[1] == 0x21)
    check(own[0] == 17 and own[6] in eps and own[13] in eps and own[7] == 20 and own[14] == 8, "the pad's own descriptor names these endpoints, 20 and 8 bytes")
    if xpad:
        c = open(xpad).read()
        table = [int(v, 16) for v in re.findall(r"\{?\s*XPAD_XBOX360_VENDOR\((0x[0-9a-fA-F]+)\)", c)]
        macro = re.search(r"XPAD_XBOX360_VENDOR_PROTOCOL\(vend, pr\) \\(.*?)\n\n", c, re.S).group(1)
        rule = {k: v for k, v in re.findall(r"\.(bInterface\w+) = (\S+?),", macro)}
        check(0x1209 in table and int(rule["bInterfaceSubClass"]) == cls[1] and cls[2] in (1, 129), f"Linux' xpad.c takes it: vendor in its table, {rule}")
        check("0x1209, 0x0001" not in c, "and has no other idea of 1209:0001")
    # Windows
    bos = p.descriptor(15, length=5)
    bos = p.descriptor(15, length=struct.unpack("<H", bos[2:4])[0])
    caps = list(parts(bos))[1:]
    ms = [x for x in caps if x[2] == 5 and x[4:20].hex() == MS_OS_20]
    check(bos[4] == len(caps) and len(ms) == 1 and len(ms[0]) == 28, "BOS: " + bos.hex(" "))
    version, total, code, alt = struct.unpack("<IHBB", ms[0][20:])
    check(version >= 0x06030000 and alt == 0, f"for Windows {version:08x} and up, request {code:#x}, {total} bytes")
    d = p.ask(0xC0, code, 0, 7, total)
    check(d is not None and len(d) == total, "the set: " + (d or b"").hex(" "))
    head = struct.unpack("<HHIH", d[:10])
    check(head == (10, 0, version, total), "its head: 10 bytes, type 0, same version, same length")
    n, kind = struct.unpack("<HH", d[10:14])
    check(n == 20 and kind == 3 and d[14:22] == b"XUSB10\0\0" and d[22:30] == bytes(8) and 10 + n == total,
          "one feature: 20 bytes, type 3 (compatible ID), XUSB10. No function subset, right for a device with one interface")
    check(p.ask(0xC1, 1, 0x0100, 0, 20) is not None, "answers the question that xpad and Windows ask at the start")
    p.go(0, 0, struct.pack("<BBHHH", 0, 9, 1, 0, 0))
    seen, sticks, t = set(), set(), time.time()
    while time.time() - t < 5:
        status, r = p.go(1, 1, length=32)
        seen |= {k for k in range(16) if struct.unpack("<H", r[2:4])[0] >> k & 1}
        sticks.add(r[4:14])
    check(len(r) == 20 and r[0] == 0 and r[1] == 20, "reports: " + r.hex(" "))
    check(seen == set(range(16)) - {11} and len(sticks) >= 7, "all 15 buttons at their own bit, sticks and triggers move")
    p.go(1, 0, data=bytes((0, 8, 0, 200, 90, 0, 0, 0)))
    return serial


def plain(p, _):
    cfg, serial = common(p, 0x0200)
    face = [x for x in cfg if x[1] == 4]
    check(len(face) == 1 and face[0][5] == 3, "one interface, HID: xpad leaves it alone")
    hid = next(x for x in cfg if x[1] == 0x21)
    n = struct.unpack("<H", hid[7:9])[0]
    d = p.ask(0x81, 6, 0x2200, 0, n)
    here = os.path.dirname(os.path.abspath(__file__))
    c = re.search(r"pad_report_map\[\] = \{(.*?)\};", open(here + "/../../src/pad_report.h").read(), re.S).group(1)
    c = re.sub(r"/\*.*?\*/", "", c, flags=re.S).replace("PAD_REPORT_IN", "1").replace("PAD_REPORT_RUMBLE", "3")
    check(d == bytes(int(x, 0) for x in c.replace("\n", "").split(",") if x.strip()), f"the description is pad_report.h's, {n} bytes")
    p.go(0, 0, struct.pack("<BBHHH", 0, 9, 1, 0, 0))
    seen, t = set(), time.time()
    while time.time() - t < 5:
        status, r = p.go(1, 1, length=16)
        seen |= {k for k in range(16) if r[14] | r[15] << 8 and (r[14] | r[15] << 8) >> k & 1}
    check(len(r) == 16 and r[0] == 1, "reports: " + r.hex(" "))
    check(seen == {0, 1, 3, 4, 6, 7, 10, 11, 12, 13, 14}, "all 11 buttons at their own bit")
    p.go(1, 0, data=bytes((3, 3, 0, 0, 80, 40, 100, 0, 0)))
    return serial


serials = []
for name, look, more in (("computers", xbox, {}), ("phones", plain, {"PLAIN": "1"})):
    print("---- mode for", name)
    program = subprocess.Popen([sys.argv[1]], env={**os.environ, **more}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        serials.append(look(Plug(), sys.argv[2] if len(sys.argv) > 2 else None))
        time.sleep(.3)
    finally:
        program.kill()
    rumble = [x for x in program.stdout.read().splitlines() if x.startswith("rumble")]
    check(rumble in (["rumble 200 90"], ["rumble strong 80 weak 40 for 1000 ms"]), f"rumble arrived: {rumble}")
check(len(set(serials)) == 2, "two serial numbers, so Windows keeps the modes apart")
print(f"{wrong} wrong")
sys.exit(wrong > 0)
