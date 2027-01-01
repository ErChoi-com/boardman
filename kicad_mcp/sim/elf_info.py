"""What an ELF file says of itself: its symbols both ways (name -> address, address -> name) and, with the toolchain's
addr2line, the source line of an address. Standard library only."""
from __future__ import annotations

import bisect
import functools
import re
import shutil
import struct
import subprocess
from pathlib import Path

ARM, RISCV, XTENSA, AVR = 40, 243, 94, 83
FUNC, OBJECT, FILE = 2, 1, 4
TOOLS = {ARM: ("arm-none-eabi-", "arm-none-linux-gnueabihf-"), RISCV: ("riscv64-unknown-elf-", "riscv32-unknown-elf-", "riscv-none-elf-"),
         XTENSA: ("xtensa-esp32-elf-",), AVR: ("avr-",)}
_AT = re.compile(r"\s*([A-Za-z_.$][\w.$]*(?:@[\w.$\-]+){0,2})?\s*(?:([+-])?\s*(0x[0-9A-Fa-f]+|\d+))?\s*\Z")


class Symbol:
    __slots__ = ("name", "address", "size", "kind")

    def __init__(self, name: str, address: int, size: int, kind: int):
        self.name, self.address, self.size, self.kind = name, address, size, kind


class Elf:
    """One ELF file: machine, entry, symbols and sections that are loaded."""
    def __init__(self, path: str | Path):
        self.path = Path(path)
        data = self.path.read_bytes()
        if data[:4] != b"\x7fELF" or data[4] not in (1, 2):
            raise ValueError(f"{path} is not an ELF file")
        self.bits, e = 32 * data[4], "<" if data[5] == 1 else ">"
        self.machine, = struct.unpack_from(e + "H", data, 18)
        if self.bits == 32:
            self.entry, _, shoff = struct.unpack_from(e + "3I", data, 24)
            size, count = struct.unpack_from(e + "HH", data, 46)
            section, symbol = e + "10I", e + "IIIBBH"
        else:
            self.entry, _, shoff = struct.unpack_from(e + "3Q", data, 24)
            size, count = struct.unpack_from(e + "HH", data, 58)
            section, symbol = e + "IIQQQQIIQQ", e + "IBBHQQ"
        sections = [struct.unpack_from(section, data, shoff + i * size) for i in range(count)] if shoff else []
        taken = [x for x in sections if x[2] & 2]       # those that take memory; type 8 is only zeros, bit 0 of the flags writable
        self.flash, self.ram = sum(x[5] for x in taken if x[1] != 8), sum(x[5] for x in taken if x[2] & 1)
        found: dict[str, list] = {}             # name -> [(symbol, the source file it is static in, or "")]
        self.debug = False
        for s in sections:
            if s[1] == 2:                       # a symbol table
                strings, file = sections[s[6]], ""
                for off in range(s[4], s[4] + s[5], struct.calcsize(symbol)):
                    if self.bits == 32:
                        name, value, length, info, _, where = struct.unpack_from(symbol, data, off)
                    else:
                        name, info, _, where, value, length = struct.unpack_from(symbol, data, off)
                    if not name or not where or info & 15 > FUNC and info & 15 != FILE:
                        continue
                    end = data.index(b"\0", strings[4] + name)
                    text = data[strings[4] + name:end].decode("utf-8", "replace")
                    if info & 15 == FILE:       # the static symbols after it are this file's
                        file = re.sub(r"[^\w.$\-]", "_", text.replace("\\", "/").rpartition("/")[2])
                        continue
                    if text.startswith(("$t", "$d", "$a", "$x", ".L")):
                        continue
                    kind = info & 15
                    if self.machine == ARM and kind == FUNC:
                        value &= ~1             # the Thumb bit
                    if all(x.address != value for x, _ in found.get(text, ())):
                        found.setdefault(text, []).append((Symbol(text, value, length, kind), "" if info >> 4 else file))
        self.symbols: dict[str, Symbol] = {}
        self.shared: dict[str, list[str]] = {}  # a name that several have -> the names to tell them apart by
        for text, same in found.items():
            if len(same) > 1:
                files = [f for _, f in same]
                for x, f in same:               # the global one keeps the plain name, as for the linker
                    x.name = text + (f"@{f}" if f else "") + (f"@{x.address:#x}" if files.count(f) > 1 else "")
                self.shared[text] = [x.name for x, _ in same]
            self.symbols.update({x.name: x for x, _ in same})
        self.debug = b".debug_line\0" in data
        by = sorted((s for s in self.symbols.values()), key=lambda s: (s.address, s.kind != FUNC, -s.size))
        self._sorted: list[Symbol] = []
        for s in by:
            if not self._sorted or self._sorted[-1].address != s.address:
                self._sorted.append(s)
        self._starts = [s.address for s in self._sorted]

    def near(self, address: int) -> tuple[Symbol, int] | None:
        """(the symbol an address is in, the offset in it)"""
        i = bisect.bisect_right(self._starts, address) - 1
        if i < 0:
            return None
        s = self._sorted[i]
        off = address - s.address
        return (s, off) if off < max(s.size, 1) or not s.size and off < 4096 and s.kind == FUNC else None

    def name(self, address: int) -> str:
        """'main+0x12', or the address when no symbol covers it."""
        n = self.near(address)
        return f"{address:#010x}" if n is None else n[0].name + (f"+{n[1]:#x}" if n[1] else "")

    def address(self, at: str | int) -> int:
        """'main', 'counter+4', '0x20000010' -> an address."""
        if isinstance(at, int) and not isinstance(at, bool):
            return at
        m = _AT.match(str(at))
        if not m or not (m[1] or m[3]):
            raise ValueError(f"{at!r}: give a symbol, symbol+4 or an address like 0x20000000")
        if not m[1]:
            if m[2]:
                raise ValueError(f"{at!r}: give a symbol, symbol+4 or an address like 0x20000000")
            return int(m[3], 0)
        if m[3] and not m[2]:
            raise ValueError(f"{at!r}: give a symbol, symbol+4 or an address like 0x20000000")
        s = self.symbols.get(m[1])
        if s is None and m[1] in self.shared:
            raise KeyError(f"several are called {m[1]!r} in {self.path.name}: say which, {' or '.join(self.shared[m[1]])}")
        if s is None:
            near = [n for n in self.symbols if m[1].lower() in n.lower()][:8]
            raise KeyError(f"no symbol {m[1]!r} in {self.path.name}" + (f"; there are {', '.join(near)}" if near else ""))
        return s.address + (int(m[3], 0) if m[3] else 0) * (-1 if m[2] == "-" else 1)

    def lines(self, addresses: list[int]) -> dict[int, str]:
        """{address: 'main.c:42'} for those the debug information covers; empty without it or without addr2line."""
        exe = self.tool("addr2line")
        if not exe or not self.debug or not addresses:
            return {}
        r = subprocess.run([exe, "-e", str(self.path), *(hex(a) for a in addresses)], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), encoding="utf-8", errors="replace")
        out = {}
        for a, ln in zip(addresses, r.stdout.splitlines()):
            file, _, line = ln.split(" (")[0].rpartition(":")
            if file and not file.startswith("?") and line.isdigit() and line != "0":
                out[a] = f"{Path(file.replace(chr(92), '/')).name}:{line}"
        return out

    def tool(self, name: str) -> str | None:
        """The toolchain's `name` for this ELF's processor, from PATH; for gdb the first that starts, gdb-multiarch among them:
        the one in Arm's own toolchain needs a library that newer Linux systems don't have."""
        found = [w for p in TOOLS.get(self.machine, ()) if (w := shutil.which(p + name))]
        if name == "gdb":
            found = [w for w in (*found, shutil.which("gdb-multiarch")) if w and _starts(w)]
        return next(iter(found), None)


@functools.lru_cache(maxsize=16)
def _starts(exe: str) -> bool:
    try:
        return subprocess.run([exe, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@functools.lru_cache(maxsize=8)
def _read(path: str, stamp: tuple) -> Elf:
    return Elf(path)


def read_elf(path: str | Path) -> Elf:
    """The file as it is on disk now."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"No firmware ELF at {p}")
    st = p.stat()
    return _read(str(p.resolve()), (st.st_mtime_ns, st.st_size))
