"""The check of a whole chip takes longer than a caller waits (up to hours), so it runs in a process of its own. The same call says where
it stands, and gives the result once it is there. When the chip or the tools have changed since, the old one is stopped and a new
one starts. A chip for two makers, sizes or kits is two checks, which don't touch each other.

One folder for each under <tools folder>/silicon/jobs: of (what was asked: the chip's files and the tools), pid, result.json, and `chip`, a copy
of the chip as it was asked for: that one is checked, so a change in the meantime, or a file that a test writes, touches neither. The process
holds a lock on `lock` as long as it lives, so one that died is never taken for one at work, nor its number for its own. Callers
that come at once take turns at `door`.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from .build import builds_dir
from .description import Description
from .fpga import FOLDER as FPGA
from .layout import FOLDER, WHOLE_FOLDER, _kit, standing, whole_folder

WAIT_S = 20.0               # a chip that can't be built says so within the first call
MADE = ("waves", FOLDER, FPGA, WHOLE_FOLDER)    # what boardman itself puts into the chip's folder
NOT_ASKED = (".md", ".c", ".ld", ".elf", ".o")  # words about the chip, and the firmware beside it
TOOLS = {"LIBRELANE": "librelane", "KLAYOUT": "klayout", "VERILATOR": "verilator"}
_STARTED: list = []         # this process's own, to be reaped when they end
CHILD = """import sys
sys.path[0] = sys.argv[1]
sys.path.append("")
from kicad_mcp.silicon.later import _child
_child(*sys.argv[2:])
"""


def _files(desc: Description) -> list[Path]:
    """The chip's own files, from its folder: all but what boardman made, and hidden ones. A source is one wherever it lies."""
    own = {s.relative_to(desc.folder) for s in desc.sources}
    for f in desc.folder.rglob("*"):
        at = f.relative_to(desc.folder)
        if at.parts[0] not in MADE and "__pycache__" not in at.parts and not any(p.startswith(".") for p in at.parts) and f.is_file():
            own.add(at)
    return sorted(own)


def _tool(env: str, name: str) -> tuple:
    """Which program that is, and when it was put there."""
    v = os.environ.get(env)
    at = shutil.which(name, path=v) if v and Path(v).is_dir() else shutil.which(v or name)
    if not at:
        return (name, None)
    real = Path(at).resolve()
    beside = sorted(p.name for p in Path(at).parent.parent.glob("lib/python*/site-packages/librelane-*"))
    return (at, real.stat().st_mtime_ns, beside)


def _asked(desc: Description) -> str:
    """Of all that the result depends on: the chip's files, boardman's own steps, the tools and the kit."""
    h = hashlib.sha256(repr([_tool(*t) for t in TOOLS.items()]).encode())
    try:
        h.update(str(_kit(desc.kit).resolve()).encode())
    except FileNotFoundError:
        pass                                        # the check says so
    here = Path(__file__).parent
    for root, files in ((desc.folder, [f for f in _files(desc) if f.suffix not in NOT_ASKED]), (here, sorted(f.relative_to(here) for f in here.glob("*.py")))):
        for at in files:
            h.update(at.as_posix().encode() + b"\0" + hashlib.sha256((root / at).read_bytes()).digest())
    return h.hexdigest()


def whole_chip(desc: Description, by, size: str, wait: float = WAIT_S) -> dict:
    """The result of check.whole for this chip as it is now, or {status: "running", passed: None, step, minutes, why}."""
    try:
        import fcntl
    except ImportError:
        raise RuntimeError("LibreLane, which lays chips out, doesn't run on Windows itself: use WSL 2, with boardman in it too") from None
    _STARTED[:] = [p for p in _STARTED if p.poll() is None]
    maker, folder = f"{by.name}:{size}", desc.folder / whole_folder(desc, by, size)
    d = builds_dir() / "jobs" / hashlib.sha256(str(folder).encode()).hexdigest()[:16]
    d.mkdir(parents=True, exist_ok=True)
    copy = d / "chip"
    of, pid, result, asked = d / "of", d / "pid", d / "result.json", _asked(desc)
    end = time.monotonic() + wait

    def works() -> bool:
        with open(d / "lock", "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)       # shared: those who only look don't see each other
                return False
            except OSError:
                return True

    def start() -> None:
        result.unlink(missing_ok=True)
        folder.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(copy, ignore_errors=True)
        for f in _files(desc):
            (copy / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(desc.folder / f, copy / f)
        with open(d / "lock", "a") as lock, open(d / "log.txt", "wb") as log:
            fcntl.flock(lock, fcntl.LOCK_EX)        # the process inherits it
            p = subprocess.Popen([sys.executable, "-c", CHILD, str(Path(__file__).resolve().parents[2]), str(copy / desc.path.name), str(result), desc.kit, maker, str(folder)],
                                 cwd=copy, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                 pass_fds=(lock.fileno(),))
            _STARTED.append(p)
            pid.write_text(str(p.pid))
            of.write_text(asked)

    with open(d / "door", "a") as door:
        fcntl.flock(door, fcntl.LOCK_EX)
        same = of.is_file() and of.read_text() == asked
        if not same and works():
            os.kill(int(pid.read_text()), signal.SIGTERM)           # it holds the lock, so it is ours; it stops what it started
            stopped = time.monotonic() + WAIT_S
            while works():
                if time.monotonic() > stopped:
                    raise RuntimeError(f"an earlier check of this chip doesn't stop (process {pid.read_text()})")
                time.sleep(0.1)
        if same and not works() and not result.is_file():
            of.unlink()                             # told once; the next call starts anew
            raise RuntimeError(f"the check of the whole chip was killed, perhaps for want of memory. The end of what it said: "
                               f"{(d / 'log.txt').read_text(errors='replace').strip()[-600:] or 'nothing'}. Call again to start it anew")
        if not same or (result.is_file() and not folder.is_dir()):  # its files were deleted: the way to have it made again
            start()
    while not result.is_file() and works() and time.monotonic() < end:
        time.sleep(0.1)
    if result.is_file():
        out = json.loads(result.read_text(encoding="utf-8"))
        if "raised" in out:
            with open(d / "door", "a") as door:
                fcntl.flock(door, fcntl.LOCK_EX)
                if not works():
                    of.unlink(missing_ok=True)      # nothing was made: what was in the way may be gone by the next call
            raise RuntimeError(out["raised"])
        return out
    return {"part": desc.part, "status": "running", "passed": None, "maker": maker, "minutes": round((time.time() - of.stat().st_mtime) / 60),
            "step": standing(replace(desc, path=copy / desc.path.name), by.name),
            "why": "it is still being made and checked, some minutes for a tile and up to two hours for a whole chip: call again with the same arguments"}


def _child(path: str, result: str, kit: str, maker: str, folder: str) -> None:
    from .check import whole
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        out = whole(path, kit, maker, Path(folder))
    except Exception as e:
        out = {"passed": None, "raised": f"{type(e).__name__}: {e}"}
    new = Path(result).with_suffix(".new")
    new.write_text(json.dumps(out), encoding="utf-8")
    os.replace(new, result)
