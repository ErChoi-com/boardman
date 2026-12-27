"""The check of a whole chip takes longer than a caller waits (up to hours), so it runs in a process of its own. The same call says where
it stands, and gives the result once it is there. When the chip or the tools have changed since, the old one is stopped and a new
one starts. A chip for two makers, sizes or kits is two checks, which don't touch each other.

One folder for each under <tools folder>/silicon/jobs: of (what was asked: the chip's files and the tools), pid, result.json. The process
holds a lock on `lock` as long as it lives, so one that died is never taken for one at work, nor its number for its own. Callers
that come at once take turns at `door`.
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from .build import builds_dir
from .description import Description
from .layout import FOLDER, WHOLE_FOLDER, standing, whole_folder

WAIT_S = 20.0               # a chip that can't be built says so within the first call
MADE = {"waves", FOLDER, WHOLE_FOLDER, "__pycache__"}       # in the chip's folder, but not of the chip
TOOLS = ("LIBRELANE", "KLAYOUT", "PDK_ROOT", "PATH")
_STARTED: list = []         # this process's own, to be reaped when they end
CHILD = """import sys
sys.path[0] = sys.argv[1]
sys.path.append("")
from kicad_mcp.silicon.later import _child
_child(*sys.argv[2:])
"""


def _asked(desc: Description) -> str:
    """Of all that the result depends on: every file in the chip's folder, boardman's own steps and where the tools are."""
    h = hashlib.sha256(repr([os.environ.get(k) for k in TOOLS]).encode())
    for root in (desc.folder, Path(__file__).parent):
        for f in sorted(root.rglob("*")):
            at = f.relative_to(root)
            if not MADE & set(at.parts) and f.suffix != ".md" and f.is_file():
                h.update(at.as_posix().encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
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
        with open(d / "lock", "a") as lock, open(d / "log.txt", "wb") as log:
            fcntl.flock(lock, fcntl.LOCK_EX)        # the process inherits it
            p = subprocess.Popen([sys.executable, "-c", CHILD, str(Path(__file__).resolve().parents[2]), str(desc.path), str(result), desc.kit, maker],
                                 cwd=desc.folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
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
            of.unlink(missing_ok=True)              # nothing was made: what was in the way may be gone by the next call
            raise RuntimeError(out["raised"])
        return out
    return {"part": desc.part, "status": "running", "passed": None, "maker": maker, "minutes": round((time.time() - of.stat().st_mtime) / 60),
            "step": standing(desc, folder.name),
            "why": "the whole chip is still being made and checked, which can take over an hour: call again with the same arguments"}


def _child(path: str, result: str, kit: str, maker: str) -> None:
    from .check import whole
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        out = whole(path, kit, maker)
    except Exception as e:
        out = {"passed": None, "raised": f"{type(e).__name__}: {e}"}
    new = Path(result).with_suffix(".new")
    new.write_text(json.dumps(out), encoding="utf-8")
    os.replace(new, result)
