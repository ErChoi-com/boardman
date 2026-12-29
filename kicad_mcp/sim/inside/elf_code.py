"""The firmware's own debug information, for whoever has an instruction's address: its function and line, inlined calls included,
how to get from it to its caller, and the text of a source file. Read with the toolchain's addr2line and readelf."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..elf_info import AVR, OBJECT, read_elf
from .events import Code

NONE = 1 << 40                  # in a row of frames(): not kept on the stack, still in its register
TOOL_S = 30
AVR_RAM = 0x800000              # where avr-gcc puts the data memory in the ELF
_WHERE = re.compile(r"(.*):(\d+|\?)(?: \(discriminator \d+\))?$")
SOURCE_LEVELS = 3               # folders above the ELF in which its sources are looked for
MOST_SOURCE = 2_000_000


class ElfCode:
    def __init__(self, path: str):
        self.elf = read_elf(path)
        self._at: dict[int, tuple] = {}
        self._files: dict[str, Path | None] = {}
        self._tree: dict[str, list[Path]] | None = None
        self.aside: set[int] = set()        # the instructions that put registers aside on the way into a function, once frames() was asked for

    def _tool(self, name: str, *args: str) -> str:
        exe = self.elf.tool(name)
        if not exe:
            return ""
        return subprocess.run([exe, *args], capture_output=True, text=True, timeout=TOOL_S, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout

    # -- where an instruction is
    def look_up(self, addresses) -> None:
        """Read these at once: each call of the tool takes a moment."""
        new = sorted({a for a in addresses if a not in self._at})
        for i in range(0, len(new), 400):
            part, name = new[i:i + 400], None
            for a in part:
                self._at[a] = ((self.function(a), "", 0),)
            if not self.elf.debug:
                continue
            rows: dict[int, list] = {}
            for ln in self._tool("addr2line", "-afi", "-e", str(self.elf.path), *map(hex, part)).splitlines():
                if ln.startswith("0x"):
                    rows[int(ln, 16)] = here = []
                    name = None
                elif name is None:
                    name = ln
                else:
                    m = _WHERE.match(ln)
                    if m and m[2] not in ("?", "0"):
                        here.append((name if name != "??" else self._at[part[len(rows) - 1]][0][0], self._file(m[1]), int(m[2])))
                    name = None
            self._at.update({a: tuple(r) for a, r in rows.items() if r})

    def at(self, address: int, callers=(), interrupt: int = 0) -> Code:
        self.look_up([address, *callers])
        return Code(self._at[address], tuple(self._at[a] for a in callers), interrupt)

    def function(self, address: int) -> str:
        near = self.elf.near(address)
        return near[0].name if near else f"{address:#x}"

    def variable(self, address: int) -> str | None:
        """'ms_ticks', 'last_report+2'; None where no variable of the program has its place."""
        near = self.elf.near(address + (AVR_RAM if self.elf.machine == AVR else 0))
        return near[0].name.split("@")[0] + (f"+{near[1]}" if near[1] else "") if near and near[0].kind == OBJECT else None

    # -- how to get to the caller
    def frames(self, sp: int, fp: int) -> list[list[int]]:
        """[from, to, register the frame hangs on, its distance, where the return address is, where fp is], sorted; the last two from the
        frame's address, or NONE. Empty without the debug information's call frames."""
        rows, head, cur, bare, kept_by = [], None, None, False, 0
        common, entry = "", {}                          # what holds on the way into a function, by the common part it names
        for ln in self._tool("readelf", "--debug-dump=frames-interp", str(self.elf.path)).splitlines():
            if m := re.match(r"([0-9a-f]+) [0-9a-f]+ [0-9a-f]+ (CIE|FDE)", ln):
                cur, common = None, m[1]
                if m[2] == "FDE" and (span := re.search(r"cie=([0-9a-f]+) pc=([0-9a-f]+)\.\.([0-9a-f]+)", ln)):
                    cur, bare, kept_by = [int(x, 16) for x in span.groups()[1:]], True, 0
                    rows.append([*cur, *entry.get(span[1], (sp, 0, NONE, NONE))])          # unless rows of its own follow
                continue
            w = ln.split()
            if w[:2] == ["LOC", "CFA"]:
                head = w
            elif head and w and re.fullmatch(r"[0-9a-f]{8,16}", w[0]):
                at, has = int(w[0], 16), dict(zip(head, w))
                on = re.fullmatch(r"r(\d+)([+-]\d+)", has["CFA"])

                def kept(name):
                    return int(has[name][1:]) if has.get(name, "u").startswith("c") else NONE
                row = (*((int(on[1]), int(on[2])) if on else (sp, 0)), kept("ra"), kept(f"r{fp}"))
                if not cur:
                    entry[common] = row
                    continue
                if bare:
                    rows.pop()
                    bare = False
                else:
                    rows[-1][1] = at
                now = sum(v.startswith("c") for v in has.values())
                if now > kept_by:
                    self.aside |= {at - 2, at - 4}       # the one before this row, of either length
                kept_by = now
                rows.append([at, cur[1], *row])
        return sorted(r for r in rows if r[0] < r[1])

    # -- the source
    def _file(self, name: str) -> str:
        """A source file as the page asks for it: its name, with as much of its folder as tells it from another."""
        name = name.replace("\\", "/")
        short = name.rsplit("/", 1)[-1]
        if short not in self._files:
            self._files[short] = self._find(name, short)
        return short

    def _find(self, name: str, short: str) -> Path | None:
        p = Path(name)
        if p.is_absolute() and p.is_file():
            return p
        if self._tree is None:                  # built elsewhere, or with paths of its own: by its name beside the ELF
            self._tree = {}
            home = self.elf.path.resolve().parent
            for folder in [home, *list(home.parents)[:SOURCE_LEVELS - 1]]:
                for f in sorted(folder.glob("*")) + sorted(folder.glob("*/*")):
                    if f.suffix.lower() in (".c", ".h", ".cpp", ".hpp", ".cc", ".ino", ".s", ".rs"):
                        self._tree.setdefault(f.name, []).append(f)
        return next(iter(self._tree.get(short, [])), None)

    def source(self, short: str) -> str | None:
        """The text of a file that a Code named, or None where it isn't on this computer."""
        f = self._files.get(short)
        return f.read_text(encoding="utf-8", errors="replace") if f and f.is_file() and f.stat().st_size < MOST_SOURCE else None
