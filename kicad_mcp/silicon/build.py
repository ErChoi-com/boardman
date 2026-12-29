"""A chip's Verilog -> a shared library with the C interface of data/silicon/harness.cpp.

Verilator turns the Verilog into C++ on every call (well under a second) and that text, with the harness, the flags and the
compiler's version, names the build: the same chip is compiled once, and Verilator's own part of it once for all. Builds are kept in <tools folder>/silicon, a folder
each, and never written to again: Renode may have one loaded.

Building a chip runs a compiler on its Verilog, and using it runs the result: Verilog can start programs ($system). So a
chip is only ever built when the caller names it, never because it lies in a project's folder.

Needs Verilator and the GNU C++ compiler. Linux: the package `verilator`. Windows: MSYS2's mingw-w64-ucrt-x86_64-verilator and
-gcc. VERILATOR and CXX name them (the program or its folder) when they aren't on PATH.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import cached_property, lru_cache
from pathlib import Path

from .description import SPI_PINS, Description, pin_key

HARNESS = Path(__file__).parents[1] / "data" / "silicon" / "harness.cpp"
CELLS = HARNESS.with_name("ice40")  # an FPGA's own cells, a file each, for a chip that names one and has no module of that name
VERILATOR_ENV, CXX_ENV = "VERILATOR", "CXX"
VERILATOR_NAMES, CXX_NAMES = ("verilator_bin", "verilator"), ("g++", "c++")
HOW_TO_GET = ("Linux: apt install verilator g++. Windows: in MSYS2, pacman -S mingw-w64-ucrt-x86_64-verilator "
              "mingw-w64-ucrt-x86_64-gcc, then VERILATOR=C:\\msys64\\ucrt64\\bin")
LIBRARY = "chip.dll" if sys.platform == "win32" else "chip.so"
# --x-initial unique: a register starts random until something sets it (the harness gives the seed). A wire that is read and that nothing
# drives would get such a value too, the same in every run, and a test can pass by it: so that is an error.
# An output of a module inside the chip that nothing drives is one too, also where nobody reads it: drive it, or lint_off UNDRIVEN around it
# --no-skip-identical: always read the Verilog. By itself Verilator leaves a folder as it is when the files' sizes and times are the ones it knows,
# which on Windows is also so for a file saved again within the same moment
VERILATE = ["--cc", "--prefix", "Vchip", "--no-timing", "--assert", "--x-initial", "unique", "--x-assign", "unique", "-Wwarn-UNDRIVEN",
            "--no-skip-identical"]
RUNTIME = ("verilated.cpp", "verilated_threads.cpp")
TRACE_RUNTIME = "verilated_vcd_c.cpp"
COMPILE = ["-std=c++17", "-O1", "-fvisibility=hidden", "-DVM_COVERAGE=0", "-DVM_SC=0", "-DVL_USER_FINISH", "-DVL_USER_STOP",
           "-DVL_USER_FATAL", "-DVL_USER_WARN", "-DVL_IGNORE_UNKNOWN_ARCH",
           "-DVL_TIME_CONTEXT"]     # The time comes from the model; the older way needs weak symbols, which Windows lacks
# -static on Windows: the compiler's own DLLs aren't on Renode's PATH
SHARED = ["-shared", "-static"] if sys.platform == "win32" else ["-shared", "-pthread"]
POSITION = [] if sys.platform == "win32" else ["-fPIC", "-fno-gnu-unique"]
VERILATE_S, COMPILE_S = 120, 600
MAX_PORT_PINS = 64                  # a wider port is an array in Verilator's C++
AROUND = "boardman_around"          # the module around a chip with inout ports
INSIDE, OUTSIDE = "boardman_inside_", "boardman_outside_"    # an inout's wire in it, and the port for what the board puts there
MAX_ERROR_LINES = 20
HASH_CHARS = 16
PORT = re.compile(r"VL_(IN|OUT|INOUT)(8|16|64|W)?\(&(\w+),(\d+),(\d+)(?:,\d+)?\)")
PS = 10 ** 12
FAULT_PORT = "boardman_fault"       # says which planted fault is there: no pin of the chip's (planted.py)
FAULT_WIDTH = 16                    # its bits: the highest goes up when the number is there
# names the class Verilator makes has for itself; a port of that name ends in the C++ compiler's words
TAKEN = {"eval", "eval_step", "eval_end_step", "trace", "name", "hierName", "modelName", "threads", "contextp", "rootp", "vlSymsp",
         "prepareClone", "atClone", "eventsPending", "nextTimeSlot", "Vchip"}


@dataclass(frozen=True)
class Pin:
    name: str           # as Verilog has it: rst_n, btn[1]
    port: str
    bit: int
    output: bool
    inout: bool = False     # not an output: what the board puts there is set as an input's

    @property
    def key(self) -> str:
        return pin_key(self.name)

    @property
    def way(self) -> str:
        return "output" if self.output else "inout" if self.inout else "input"

    @property
    def given(self) -> str:
        """The port of the simulated module that takes what the board puts on the pin."""
        return OUTSIDE * self.inout + self.port


@dataclass(frozen=True)
class Built:
    description: Description
    library: Path
    pins: tuple[Pin, ...]   # a pin's place here is its number in the C interface

    @cached_property
    def _numbers(self) -> dict:
        return {p.key: i for i, p in enumerate(self.pins)}

    def number(self, name: str) -> int:
        """The number of the pin a name means (any spelling: see description.pin_key)."""
        if (n := self._numbers.get(pin_key(name))) is not None:
            return n
        raise KeyError(f"{self.description.part} has no pin {name!r} (it has {', '.join(p.name for p in self.pins)})")

    def role(self, pin: Pin) -> str | None:
        """clock, reset, sck, mosi, miso, cs, or None for a pin of the chip's own."""
        d = self.description
        roles = {d.clock: "clock", d.reset: "reset", **({getattr(d.spi, k): k for k in SPI_PINS} if d.spi else {})}
        return next((r for n, r in roles.items() if n and pin_key(n) == pin.key), None)


def shortened(text: str, name: str) -> str:
    """The first lines of a program's output. The rest, if there is one, is in a file that the last line names."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) <= MAX_ERROR_LINES:
        return "\n".join(lines)
    log = builds_dir() / "logs" / f"{name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(text, encoding="utf-8")
    return "\n".join([*lines[:MAX_ERROR_LINES], f"[{MAX_ERROR_LINES} of {len(lines)} lines; all of them: {log}]"])


def _find(env: str, names: tuple, beside: Path | None = None, how: str = HOW_TO_GET) -> Path:
    """A program: the environment variable's (itself or its folder), one in the folder `beside`, or one on PATH."""
    v = os.environ.get(env)
    if v and not Path(v).is_dir():
        if w := shutil.which(v):
            return Path(w)
        raise FileNotFoundError(f"{env}={v}: no such program")
    for folder in [v] if v else [*([str(beside)] if beside else []), None]:
        for n in names:
            if w := shutil.which(n, path=folder):
                return Path(w)
    raise FileNotFoundError(f"{names[0]} not found{f' in {v}' if v else ''}: it is needed for chips of your own. {how}")


@lru_cache(maxsize=None)
def _verilator_root(exe: Path) -> Path:
    """The folder with Verilator's include/: beside the program's folder, or where the program itself says."""
    for d in (exe.parent.parent / "share" / "verilator", exe.parent.parent):
        if (d / "include" / "verilated.h").is_file():
            return d
    said = subprocess.run([str(exe), "--getenv", "VERILATOR_ROOT"], capture_output=True, text=True, timeout=VERILATE_S).stdout.strip()
    if said and (Path(said) / "include" / "verilated.h").is_file():
        return Path(said)
    raise FileNotFoundError(f"{exe}: its include folder was not found; set VERILATOR_ROOT")


def _run(cmd: list, cwd: Path, seconds: float, exe: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    # on Windows a compiler finds its own DLLs through PATH
    env = {**os.environ, **(env or {}), "PATH": f"{exe.parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    return subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=seconds, stdin=subprocess.DEVNULL)


def run_all(cmd: list, cwd: Path, env: dict, out, seconds: float, errors=subprocess.STDOUT) -> int:
    """A program that starts others: its exit code. At the end of the time, or when this process is told to stop, all of them stop."""
    p = subprocess.Popen([str(c) for c in cmd], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=errors, start_new_session=True)
    try:
        return p.wait(seconds)
    except BaseException:
        if hasattr(os, "killpg"):
            os.killpg(p.pid, signal.SIGKILL)
        p.kill()
        p.wait()
        raise


def _named(desc: Description, f: Path) -> str:
    """A source as Verilator is told it: from the chip's folder, where it runs, when it lies there."""
    return (f.relative_to(desc.folder) if f.is_relative_to(desc.folder) else f).as_posix()


def _verilate(desc: Description, out: Path, trace: bool, planted: bool = False, around: Path | None = None) -> Path:
    """Verilator's C++ of the chip (or of the module around it) into out; returns its include folder. Its complaints about the Verilog are
    a ValueError."""
    exe = _find(VERILATOR_ENV, VERILATOR_NAMES)
    env = os.environ.get("VERILATOR_ROOT")
    root = Path(env) if env else _verilator_root(exe)
    names = [_named(desc, f) for f in desc.sources]
    folders = sorted({_named(desc, f.parent) for f in desc.sources})
    # a planted fault is to be noticed by the chip's tests, not by what Verilator asserts of Yosys's Verilog
    r = _run([exe, *(o for o in VERILATE if not (planted and o == "--assert")), *(["--trace"] if trace else []), "--top-module", AROUND if around else desc.top, "--Mdir", out,
              *[f"-I{d}" for d in folders], "-y", CELLS, *names, *([around] if around else [])],
             desc.folder, VERILATE_S, exe, {"VERILATOR_ROOT": str(root)})
    if r.returncode:
        raise ValueError(f"{desc.part}: Verilator refuses the Verilog:\n{shortened(r.stderr + r.stdout, f'{desc.part}-verilator')}")
    return root / "include"


def _pins(desc: Description, header: str) -> tuple[Pin, ...]:
    """The chip's pins from the class Verilator wrote, checked against the description."""
    pins = []
    for way, _, port, msb, lsb in PORT.findall(header):
        if port == FAULT_PORT:
            continue
        if port in TAKEN or "___05F" in port:       # how Verilator writes a __
            raise ValueError(f"{desc.part}: port {port.replace('___05F', '__')} needs another name: Verilator can't pass "
                             f"{'two underscores in a row' if port not in TAKEN else 'this one'} on")
        msb, lsb = int(msb), int(lsb)
        if msb - lsb >= MAX_PORT_PINS:
            raise ValueError(f"{desc.part}: port {port} alone has more than {MAX_PORT_PINS} pins")
        pins += [Pin(port if msb == lsb == 0 else f"{port}[{i}]", port, i - lsb, way == "OUT", way == "INOUT") for i in range(msb, lsb - 1, -1)]
    by_key: dict = {}
    for p in pins:
        if not p.key or p.key[0].isdigit():
            raise ValueError(f"{desc.part}: port {p.port}: a pin's name must begin with a letter")
        if p.key in by_key:
            raise ValueError(f"{desc.part}: ports {by_key[p.key].name} and {p.name} are one pin name ({p.key}) on a schematic")
        by_key[p.key] = p
    wanted = {"clock.pin": (desc.clock, False), **({"reset.pin": (desc.reset, False)} if desc.reset else {}),
              **({f"spi.{k}": (getattr(desc.spi, k), k == "miso") for k in SPI_PINS} if desc.spi else {})}
    for what, (name, output) in wanted.items():
        p = by_key.get(pin_key(name))
        if p is None or p.output != output and not (output and p.inout):
            raise ValueError(f"{desc.path}: {what} is {name!r}, but module {desc.top} has no {'output' if output else 'input'} of that "
                             f"name (it has {', '.join(q.name for q in pins if q.output == output) or 'none'})")
    return tuple(pins)


def ports(pins: tuple[Pin, ...]) -> dict:
    """{port: [the numbers of its pins, highest bit first]}."""
    out: dict = {}
    for i, p in enumerate(pins):
        out.setdefault(p.port, []).append(i)
    return out


def width(pins: tuple[Pin, ...], on: list) -> str:
    """How Verilog writes the width of the port whose pins are on: "[3:0] ", or nothing for one of one bit."""
    ends = [re.search(r"\[(\d+)\]$", pins[i].name) for i in (on[0], on[-1])]
    return f"[{ends[0][1]}:{ends[1][1]}] " if ends[0] else ""


def _around(desc: Description, pins: tuple[Pin, ...], planted: bool = False) -> str:
    """Verilog: the chip with two ports for each inout, the level on it and what the board puts there, which the chip's own output wins over."""
    heads, body, joined = [], [], []
    if planted:
        heads, joined = [f"input wire [{FAULT_WIDTH - 1}:0] {FAULT_PORT}"], [f".{FAULT_PORT}({FAULT_PORT})"]
    for port, on in ports(pins).items():
        p, wide = pins[on[0]], width(pins, on)
        heads.append(f"{'input' if p.way == 'input' else 'output'} wire {wide}{port}")
        joined.append(f".{port}({INSIDE * p.inout}{port})")
        if p.inout:
            heads.append(f"input wire {wide}{OUTSIDE}{port}")
            body += [f"wire {wide}{INSIDE}{port};", f"assign (weak0, weak1) {INSIDE}{port} = {OUTSIDE}{port};", f"assign {port} = {INSIDE}{port};"]
    return "\n ".join([f"module {AROUND} ({', '.join(heads)});", *body, f"{desc.top} {AROUND}_ ({', '.join(joined)});"]) + "\nendmodule\n"


def _harness(desc: Description, pins: tuple[Pin, ...], planted: bool = False) -> str:
    """The harness with this chip's pins in it."""
    def cases(line, which):
        return "\n".join(f"            case {i}: {line.format(p=p)}" for i, p in enumerate(pins) if which(p))
    miso = pin_key(desc.spi.miso) if desc.spi else None     # what it does is read bit by bit: not worth stopping for
    clock = next(i for i, p in enumerate(pins) if p.key == pin_key(desc.clock))
    parts = {"GET": cases("return (top->{p.port} >> {p.bit}) & 1;", lambda p: True),
             "GIVEN": cases("return (top->{p.given} >> {p.bit}) & 1;", lambda p: not p.output),
             "SET": cases("top->{p.given} = (top->{p.given} & ~(1ULL << {p.bit})) | ((unsigned long long)v << {p.bit}); break;", lambda p: not p.output),
             "OUTPUTS": " ".join(f"v[{i}] = get({i});" for i, p in enumerate(pins) if (p.output or p.inout) and p.key != miso),
             "FAULT": f"top->{FAULT_PORT} = fault; top->eval(); top->{FAULT_PORT} = fault | {1 << FAULT_WIDTH - 1};" if planted else "",
             "CLOCK": str(clock), "PINS": str(len(pins)), "HALF_PS": f"{max(1, PS // (2 * desc.hz))}ULL"}
    text = HARNESS.read_text(encoding="utf-8")
    for k, v in parts.items():
        text = text.replace(f"@{k}@", v)
    return text


def _objects(cxx: Path, sources: list, include: Path, trace: bool, out: Path) -> list[Path]:
    """Each source compiled into out, side by side."""
    flags = [*COMPILE, f"-DVM_TRACE={int(trace)}", f"-DVM_TRACE_VCD={int(trace)}", *POSITION]

    def one(f: Path):
        o = out / f"{f.stem}.o"
        return o, _run([cxx, *flags, f"-I{f.parent}", f"-I{include}", f"-I{include / 'vltstd'}", "-c", f, "-o", o], out, COMPILE_S, cxx)
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        done = list(pool.map(one, sources))
    for _, r in done:
        _compiled(cxx, r)
    return [o for o, _ in done]


def _compiled(cxx: Path, r: subprocess.CompletedProcess) -> None:
    if r.returncode:
        raise RuntimeError(f"{cxx} failed on Verilator's C++:\n{shortened(r.stderr or r.stdout, 'compiler')}")


def builds_dir() -> Path:
    from ..sim.fwsim import tools_dir
    return tools_dir() / "silicon"


def _kept(name: str, make) -> Path:
    """The folder `name` of builds_dir(), filled by make(folder) unless it is there already. It appears whole or not at all."""
    dest = builds_dir() / name
    if dest.is_dir():
        return dest
    with tempfile.TemporaryDirectory(prefix="new-", dir=builds_dir(), ignore_cleanup_errors=True) as tmp:
        new = Path(tmp) / "kept"
        new.mkdir()
        make(new)
        try:
            os.replace(new, dest)
        except OSError:                     # another process made the same one first
            if not dest.is_dir():
                raise
    return dest


def build(desc: Description, trace: bool = False, planted: bool = False) -> Built:
    """The chip as a library, compiled unless it has been before. trace: one that can write a waveform file (slower). planted: its
    sources are Verilog with faults to choose from (planted.py)."""
    builds_dir().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gen-", dir=builds_dir(), ignore_cleanup_errors=True) as tmp:
        gen = Path(tmp)
        include = _verilate(desc, gen, trace, planted)
        pins = _pins(desc, (gen / "Vchip.h").read_text(encoding="utf-8"))
        if any(p.inout for p in pins):              # what an inout is given from outside, Verilator (5.020) loses at the outermost module
            for f in gen.iterdir():
                f.unlink()
            around = gen / f"{AROUND}.v"
            around.write_text(_around(desc, pins, planted), encoding="utf-8")
            _verilate(desc, gen, trace, planted, around)
        (gen / "harness.cpp").write_text(_harness(desc, pins, planted), encoding="utf-8")
        cxx = _find(CXX_ENV, CXX_NAMES, _find(VERILATOR_ENV, VERILATOR_NAMES).parent)
        version = _run([cxx, "--version"], gen, VERILATE_S, cxx).stdout
        h = hashlib.sha256(repr((COMPILE, SHARED, POSITION, trace, version, str(include), (include / "verilated_config.h").read_bytes())).encode())
        runtime = _kept(f"runtime-{h.hexdigest()[:HASH_CHARS]}", lambda d: _objects(
            cxx, [include / n for n in (*RUNTIME, *([TRACE_RUNTIME] if trace else []))], include, trace, d))
        for f in sorted([*gen.glob("*.cpp"), *gen.glob("*.h")]):
            h.update(f.name.encode() + b"\0" + f.read_bytes().replace(str(gen).encode(), b""))

        def link(d: Path):
            objects = [*_objects(cxx, sorted(gen.glob("*.cpp")), include, trace, gen), *sorted(runtime.glob("*.o"))]
            _compiled(cxx, _run([cxx, *SHARED, *objects, "-o", d / LIBRARY], gen, COMPILE_S, cxx))
        dest = _kept(f"{desc.part}-{h.hexdigest()[:HASH_CHARS]}", link)
    return Built(desc, dest / LIBRARY, pins)
