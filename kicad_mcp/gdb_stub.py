"""gdb reads a stopped simulation through this: gdb's remote protocol, read only, on 127.0.0.1 for one connection.

Renode has a gdb server of its own, which listens on every network interface and whose `monitor` command runs Renode's
monitor, code on this computer included. This one gives registers and memory and nothing else.
"""
from __future__ import annotations

import re
import socket
import subprocess
import threading

from .backend_renode import RenodeError

NAMES = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc", "xpsr"]
OURS = {**{f"r{i}": f"R{i}" for i in range(13)}, "sp": "SP", "lr": "LR", "pc": "PC", "xpsr": "CPSR"}
_XML = ('<?xml version="1.0"?><!DOCTYPE target SYSTEM "gdb-target.dtd"><target version="1.0"><architecture>arm</architecture>'
        '<feature name="org.gnu.gdb.arm.m-profile">' + "".join(
            f'<reg name="{n}" bitsize="32"' + {"sp": ' type="data_ptr"', "pc": ' type="code_ptr"'}.get(n, "") + "/>" for n in NAMES)
        + "</feature></target>")
GDB_S = 40
# a value to show: names, members, indices, * and &. gdb's own expressions can call functions and run a shell
VALUE = re.compile(r"[*&\s]*[A-Za-z_]\w*(?:(?:\.|->)[A-Za-z_]\w*|\[(?:\d+|[A-Za-z_]\w*)\])*\Z")
_FRAME = re.compile(r"^#(\d+)\s+(?:(0x[0-9a-f]+) in )?(.+)$")
_AT = re.compile(r"^(.*?) at (\S+:\d+)$")


class Stub:
    """Serves one gdb until it hangs up. registers: 17 numbers, as NAMES; read(address, size) -> bytes."""
    def __init__(self, registers: list[int], read):
        self.registers, self.read = registers, read
        self._listen = socket.socket()
        self._listen.bind(("127.0.0.1", 0))
        self._listen.listen(1)
        self._listen.settimeout(GDB_S)
        self.port = self._listen.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, name="gdb-stub", daemon=True)
        self._thread.start()

    def close(self):
        self._listen.close()
        self._thread.join(5)

    def _serve(self):
        try:
            conn, _ = self._listen.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(GDB_S)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)      # or each short answer waits for the last one's receipt
            try:
                with conn.makefile("rb") as f:
                    while (packet := self._packet(f, conn)) is not None:
                        said = self._answer(packet)
                        body = said.encode("latin-1")
                        conn.sendall(b"$" + body + b"#%02x" % (sum(body) % 256))
                        if packet[:1] in ("D", "k"):
                            return
            except (OSError, ValueError):
                return

    @staticmethod
    def _packet(f, conn) -> str | None:
        while (c := f.read(1)) != b"$":
            if not c:
                return None
        body = b""
        while (c := f.read(1)) != b"#":
            if not c or len(body) > 8192:
                return None
            body += c
        f.read(2)
        conn.sendall(b"+")
        return body.decode("latin-1")

    def _answer(self, p: str) -> str:
        if p.startswith("qSupported"):
            return "PacketSize=1000;qXfer:features:read+"
        if p == "?":
            return "S05"
        if p.startswith("qXfer:features:read:target.xml:"):
            at, n = (int(v, 16) for v in p.rsplit(":", 1)[1].split(","))
            return ("l" if at + n >= len(_XML) else "m") + _XML[at:at + n]
        if p == "g":
            return "".join(v.to_bytes(4, "little").hex() for v in self.registers)
        if p[:1] == "p":
            i = int(p[1:], 16)
            return self.registers[i].to_bytes(4, "little").hex() if i < len(self.registers) else "E01"
        if p[:1] == "m":
            at, n = (int(v, 16) for v in p[1:].split(","))
            try:
                return self.read(at, min(n, 2048)).hex()
            except RenodeError:
                return "E01"
        return "OK" if p[:1] in ("H", "D") else ""


def ask_gdb(exe: str, elf, registers: list[int], read, commands: list[str]) -> list[str]:
    """What gdb prints for each command."""
    stub = Stub(registers, read)
    try:
        args = [exe, "-nx", "-nh", "-batch", "-iex", "set auto-load off", "-iex", "set may-call-functions off", "-ex", "set pagination off",
                "-ex", "set width 0", "-ex", "set print pretty off", "-ex", "set print elements 64", "-ex", "set print entry-values no",
                "-ex", f"target remote 127.0.0.1:{stub.port}"]
        for i, c in enumerate(commands):
            args += ["-ex", f"echo \\n=={i}==\\n", "-ex", c]
        r = subprocess.run([*args, str(elf.path)], capture_output=True, text=True, timeout=GDB_S, stdin=subprocess.DEVNULL, encoding="utf-8",
                           errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RenodeError(f"gdb did not answer within {GDB_S} s") from None
    finally:
        stub.close()
    parts = re.split(r"\n==\d+==\n", "\n" + r.stdout)[1:]
    if len(parts) != len(commands):
        raise RenodeError(f"gdb could not read the simulation: {(r.stderr or r.stdout).strip()[-500:]}")
    return [p.strip("\n") for p in parts]


def _as_gdb_says(value: str, elf) -> str:
    """A value to show, checked; 'count@a.c', as symbols names one of two, is 'a.c'::count to gdb."""
    shared = max((n for n in elf.symbols if "@" in n and n in value), key=len, default=None)
    plain, says = value, value
    if shared:
        name, _, file = shared.partition("@")
        plain, says = value.replace(shared, name), value.replace(shared, f"'{file}'::{name}")
    if not VALUE.match(plain):
        raise ValueError(f"show {value!r}: names, members, [indices], * and & only")
    return says


def backtrace(exe: str, s, m, cpu: str, regs: dict, locals: bool, show: list | None) -> dict:
    wanted = [_as_gdb_says(str(v), m.elf) for v in show or []]
    values = [regs.get(OURS[n], 0) & 0xFFFFFFFF for n in NAMES]
    commands = ["backtrace 30", *(["info locals"] if locals else []), *(f"output {v}" for v in wanted)]
    said = ask_gdb(exe, m.elf, values, lambda at, n: s.read(m.name, at, n), commands)
    frames = []
    for ln in said[0].splitlines():
        f = _FRAME.match(ln)
        if not f:
            if ln.strip():
                frames.append({"note": ln.strip()})
            continue
        at = _AT.match(f[3])
        frames.append({"call": (at[1] if at else f[3]).strip(), **({"line": at[2].replace("\\", "/").rsplit("/", 1)[-1]} if at else {}),
                       "pc": f[2] or f"{regs['PC']:#010x}"})
    out = {"t": s.now["t"], "frames": frames}
    if locals:
        out["locals"] = dict(ln.split(" = ", 1) for ln in said[1].splitlines() if " = " in ln)
    if show:
        out["values"] = {v: text or "not here (out of scope, or optimised away)" for v, text in zip(show, said[len(said) - len(show):])}
    return out
