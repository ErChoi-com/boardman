"""Firmware simulators other than Renode: which chips they cover, and the worker process that runs one.

Renode has no usable ATmega328P, ATtiny85 or RP2040. Those run on avr8js and rp2040js (MIT), JavaScript simulators,
inside a Node.js process started from data/fwsim/worker.mjs and driven by JSON lines. The packages aren't part of this
project: `python -m kicad_mcp.fwsim` fetches the pinned releases into the tools folder, checked by their hashes.
bench_worker.WorkerBackend makes it a backend of the bench.
"""
import base64
import collections
import hashlib
import io
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import threading
import urllib.request
from pathlib import Path

from .backend import BackendError

NODE_ENV = "NODE"                       # Node.js, when it isn't on PATH
TOOLS_ENV = "BOARDMAN_TOOLS"            # where the fetched packages are kept
NODE_MIN = 18                           # top-level await, node: imports and ?? / ??= in ES modules
WORKER = Path(__file__).parents[1] / "data" / "fwsim" / "worker.mjs"
START_S = 30.0                          # wall seconds for the worker to start and load the firmware
STEP_WALL_S = 60.0                      # wall seconds for one step, plus WALL_PER_VIRTUAL for each second of it
WALL_PER_VIRTUAL = 60.0

# npm packages: (version, the registry's sha512 of the tarball, base64, as `npm view <name> dist.integrity` gives it)
PACKAGES = {
    "avr8js": ("0.21.1", "lS1vPaB0gB2GXoPrHFQOUG/5CRORjvnmjbs8SiPZdJpt4HkV0+v6HnNeXxo/X9lPqumqphls2Qyql8zsw9rBaw=="),
    "rp2040js": ("1.4.4", "wObfqq4bQdneh26HORkdjNmUt8VwoN2JeZBv5Ru79/fQQ7X7y9fuTggliCTF/FGHPra5RzxfnePa5kNwmHdRzw=="),
}

# What the board side needs to know of each chip is in data/chips/<chip>.json, one file per chip: its pins'
# ADC channels, supply and clock pins, and I/O figures as [typical, min, max], with their source. null: the
# chip has none. "verified" says which groups were checked against a primary source.
CHIPS = {d["chip"]: d for d in (json.loads(f.read_text(encoding="utf-8"))
                                for f in sorted((Path(__file__).parents[1] / "data" / "chips").glob("*.json")))}
# always true of these simulators, whatever the firmware does; what it uses and misses is reported as it runs
LIMITS = {
    "rp2040": ["Serial ports pass bytes, not waveforms: a UART pin idles high, and parity and framing errors never happen.",
               "Parts on I2C and SPI don't exist for the firmware: I2C addresses are refused, SPI reads 0.",
               "The boot ROM is a stand-in: its functions give the documented results, in roughly the time they take.",
               "The second core never starts. USB works as a device, for a Linux computer over USB/IP; isochronous endpoints, suspend, wakeup and USB host mode don't.",
               "A peripheral works before the firmware takes it out of reset, and random numbers are the same in each run.",
               "The supply is steady for the firmware: no brown-out reset, and its current doesn't follow what it does."],
    "avr": ["Serial ports pass bytes, not waveforms: a UART pin idles high, and parity and framing errors never happen.",
            "Parts on I2C and SPI don't exist for the firmware: I2C addresses are refused, SPI reads the MISO pin.",
            "Never set, even if the firmware only polls them: timer 1's input capture flag, the analog comparator's "
            "output, and an external interrupt's flag while that interrupt is off.",
            "The supply is steady for the firmware: no brown-out reset, and its current doesn't follow what it does."],
}


class SimError(BackendError):
    pass


def chip_for(part: str) -> str | None:
    """The chip of CHIPS a part name means (ATmega328P-AU, ATtiny85-20S), or None."""
    name = re.sub(r"[^A-Z0-9]", "", str(part).upper())
    return next((c for c, d in CHIPS.items() if re.match(d["part"], name)), None)


# ----------------------------------------------------------------------------- the packages
def tools_dir() -> Path:
    v = os.environ.get(TOOLS_ENV)
    return Path(v) if v else Path.home() / ".boardman" / "tools"


def package_dir(name: str) -> Path:
    return tools_dir() / f"{name}-{PACKAGES[name][0]}"


def find_package(name: str) -> Path:
    p = package_dir(name)
    if (p / "package.json").is_file():
        return p
    raise FileNotFoundError(f"{name} {PACKAGES[name][0]} isn't in {tools_dir()}: run `python -m kicad_mcp.fwsim` "
                            f"once to fetch it (or set {TOOLS_ENV} to the folder that has it)")


def fetch_package(name: str, url: str | None = None) -> Path:
    """Download a pinned package from the npm registry, check its hash and unpack it."""
    version, want = PACKAGES[name]
    dest = package_dir(name)
    if (dest / "package.json").is_file():
        return dest
    with urllib.request.urlopen(url or f"https://registry.npmjs.org/{name}/-/{name}-{version}.tgz", timeout=60) as r:
        data = r.read()
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != want:
        raise SimError(f"{name} {version}: the download does not match its pinned hash; nothing was installed")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".{os.getpid()}.part")
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for m in tar.getmembers():
                rel = Path(*Path(m.name).parts[1:])         # npm puts everything under package/
                if not m.isfile() or rel.is_absolute() or ".." in rel.parts:
                    continue
                (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                (tmp / rel).write_bytes(tar.extractfile(m).read())
        os.replace(tmp, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dest


def node_exe() -> str:
    exe = os.environ.get(NODE_ENV) or shutil.which("node")
    if not exe or not (Path(exe).is_file() or shutil.which(exe)):
        raise FileNotFoundError(f"Node.js not found (version {NODE_MIN} or later): put node on PATH or set {NODE_ENV}")
    return exe


# ----------------------------------------------------------------------------- the firmware file
EM_AVR, EM_ARM = 83, 40
_AVR_SPACES = ((0x850000, None), (0x840000, None), (0x830000, None), (0x820000, "fuse"), (0x810000, "eeprom"),
               (0x800000, None), (0, "flash"))      # avr-gcc puts each memory at its own offset in the ELF


def elf_image(path: str) -> dict:
    """{machine, segments: [{space, addr, data}]} of a 32-bit ELF: what a programmer would write to the chip."""
    b = Path(path).read_bytes()
    if b[:4] != b"\x7fELF" or b[4] != 1 or b[5] != 1:
        raise ValueError(f"{path} is not a 32-bit little-endian ELF file")
    machine, = struct.unpack_from("<H", b, 0x12)
    phoff, = struct.unpack_from("<I", b, 0x1C)
    phsize, phnum = struct.unpack_from("<HH", b, 0x2A)
    out = []
    for i in range(phnum):
        kind, off, _vaddr, paddr, filesz = struct.unpack_from("<5I", b, phoff + i * phsize)
        if kind != 1 or not filesz:
            continue
        space, addr = "flash", paddr
        if machine == EM_AVR:
            base, space = next((lo, s) for lo, s in _AVR_SPACES if paddr >= lo)
            addr = paddr - base
        if space:
            out.append({"space": space, "addr": addr, "data": b[off:off + filesz]})
    return {"machine": machine, "segments": out, "device": _avr_device(b) if machine == EM_AVR else None,
            "arch": struct.unpack_from("<I", b, 0x24)[0] & 0x7F}


def _avr_device(b: bytes) -> str | None:
    """The chip avr-gcc's -mmcu named, from the ELF's .note.gnu.avr.deviceinfo; None without one."""
    shoff, = struct.unpack_from("<I", b, 0x20)
    size, num = struct.unpack_from("<HH", b, 0x2E)
    for i in range(num if shoff else 0):
        kind, _flags, _addr, off, n = struct.unpack_from("<5I", b, shoff + i * size + 4)
        note = b[off:off + n]
        if kind == 7 and note[12:16] == b"AVR\0":
            m = re.search(rb"(at[a-z]+[0-9][0-9a-z]*)\0", note)
            return m.group(1).decode() if m else None
    return None


# ----------------------------------------------------------------------------- the worker
class Worker:
    """One simulator process. call() sends a command and returns its answer, or raises SimError."""

    def __init__(self, chip: str, elf: str, **load):
        spec = CHIPS[chip]
        image = elf_image(elf)
        machine, kind = {"avr": (EM_AVR, "AVR"), "rp2040": (EM_ARM, "ARM")}[spec["family"]]
        if image["machine"] != machine:
            raise ValueError(f"{elf} is not {kind} firmware, and the board's chip is {chip}")
        if spec["family"] == "avr":
            built = image["device"]
            if built and not re.match(spec["firmware"]["device"], built):
                raise ValueError(f"{elf} is built for {built}, and the board's chip is {chip}")
            if image["arch"] != spec["firmware"]["arch"]:
                raise ValueError(f"{elf} is built for avr{image['arch']} chips, and {chip} is an "
                                 f"avr{spec['firmware']['arch']}")
        lib = find_package(spec["package"])
        self._out: queue.Queue = queue.Queue()
        self._err: collections.deque = collections.deque(maxlen=40)
        self._p = subprocess.Popen([node_exe(), str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._errors, daemon=True).start()
        try:
            self.first = self.call({"op": "load", "chip": chip, "lib": str(lib.resolve()), "segments": [
                {"space": s["space"], "addr": s["addr"], "b64": base64.b64encode(s["data"]).decode()}
                for s in image["segments"] if s["space"] != "fuse"], **load}, START_S)
        except BaseException:
            self.close()
            raise

    def _reader(self):
        for line in self._p.stdout:
            self._out.put(line)
        self._out.put(None)

    def _errors(self):
        for line in self._p.stderr:
            self._err.append(line.rstrip())

    wall_s = STEP_WALL_S

    def call(self, msg: dict, limit: float | None = None) -> dict:
        limit = self.wall_s if limit is None else limit
        try:
            self._p.stdin.write(json.dumps(msg) + "\n")
            self._p.stdin.flush()
            line = self._out.get(timeout=limit)
        except queue.Empty:
            self.close()
            raise SimError(f"the simulator gave no answer to {msg['op']!r} in {limit:g} s: stopped") from None
        except (OSError, ValueError):
            line = None
        if line is None:
            raise SimError("the simulator stopped: " + (" | ".join(self._err)[-800:] or "no message"))
        try:
            ans = json.loads(line)
        except ValueError:                      # answers and commands would no longer match
            self.close()
            raise SimError(f"the simulator printed something that is no answer: {line[:200]!r}: stopped") from None
        if "error" in ans:
            raise SimError(ans["error"])
        return ans

    def run(self, seconds: float) -> dict:
        return self.call({"op": "run", "s": seconds}, self.wall_s + WALL_PER_VIRTUAL * seconds)

    def close(self):
        if self._p.poll() is None:
            self._p.kill()
        self._p.wait(10)
        for f in (self._p.stdin, self._p.stdout, self._p.stderr):
            try:
                f.close()
            except OSError:
                pass


def main() -> int:
    for name, (version, _) in PACKAGES.items():
        print(f"{name} {version}: {fetch_package(name)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
