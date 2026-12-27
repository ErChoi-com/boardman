"""The check of a whole chip takes longer than a caller waits (up to hours), so it runs in a process of its own. Every call with the
same chip, kit and maker says where it stands, and gives the result once it is there. When the chip has changed since, the old
one is stopped and a new one starts.

One folder for each chip under <tools folder>/silicon/jobs: of (what was asked, and the chip's files), pid, result.json. The process
holds a lock on `lock` as long as it lives, so one that died is never taken for one at work.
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
from .layout import standing

WAIT_S = 20.0               # a chip that can't be built says so within the first call
_STARTED: list = []         # this process's own, to be reaped when they end
CHILD = """import sys
sys.path[0] = sys.argv[1]
sys.path.append("")
from kicad_mcp.silicon.later import _child
_child(*sys.argv[2:])
"""


def _asked(desc: Description, kit: str | None, maker: str | None) -> str:
    h = hashlib.sha256(repr((kit, maker)).encode())
    for f in sorted({desc.path, *desc.sources, *desc.folder.glob("*.py"), *(p for s in desc.sources for p in s.parent.glob("*.*v*"))}):
        if f.is_file():
            h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def whole_chip(desc: Description, kit: str | None, maker: str | None, wait: float = WAIT_S) -> dict:
    """The result of check._whole for this chip as it is now, or {status: "running", passed: None, step, minutes, why}."""
    try:
        import fcntl
    except ImportError:
        raise RuntimeError("LibreLane, which lays chips out, doesn't run on Windows itself: use WSL 2, with boardman in it too") from None
    _STARTED[:] = [p for p in _STARTED if p.poll() is None]
    d = builds_dir() / "jobs" / hashlib.sha256(str(desc.path).encode()).hexdigest()[:16]
    d.mkdir(parents=True, exist_ok=True)
    of, pid, result, asked = d / "of", d / "pid", d / "result.json", _asked(desc, kit, maker)

    def free() -> bool:
        with open(d / "lock", "w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                return False

    same = of.is_file() and of.read_text() == asked
    if not same and not free():
        try:
            os.kill(int(pid.read_text()), signal.SIGTERM)       # it stops what it started
        except (OSError, ValueError):
            pass
        end = time.monotonic() + wait
        while not free():
            if time.monotonic() > end:
                raise RuntimeError(f"an earlier check of this chip doesn't stop (process {pid.read_text()})")
            time.sleep(0.2)
    if not same or (free() and not result.is_file()):
        result.unlink(missing_ok=True)
        with open(d / "lock", "w") as lock, open(d / "log.txt", "wb") as log:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            p = subprocess.Popen([sys.executable, "-c", CHILD, str(Path(__file__).resolve().parents[2]), str(desc.path), str(result), kit or "", maker or ""],
                                 cwd=desc.folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                 pass_fds=(lock.fileno(),))
            _STARTED.append(p)
            pid.write_text(str(p.pid))
            of.write_text(asked)
    end = time.monotonic() + wait
    while not result.is_file() and not free() and time.monotonic() < end:
        time.sleep(0.2)
    if result.is_file():
        out = json.loads(result.read_text(encoding="utf-8"))
        if out.get("passed") is None:           # what kept it from being checked may be gone by the next call
            result.unlink()
        if "raised" in out:
            raise RuntimeError(out["raised"])
        return out
    minutes = round((time.time() - of.stat().st_mtime) / 60)
    if free():
        of.unlink(missing_ok=True)
        raise RuntimeError(f"the check of the whole chip died after {minutes} minutes: {(d / 'log.txt').read_text(errors='replace')[-600:]}")
    return {"part": desc.part, "status": "running", "passed": None, "minutes": minutes, "step": standing(desc),
            "why": "the whole chip is still being made and checked, which can take over an hour: call again with the same arguments"}


def _child(path: str, result: str, kit: str, maker: str) -> None:
    from .check import whole
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        out = whole(path, kit or None, maker or None)
    except Exception as e:
        out = {"passed": None, "raised": f"{type(e).__name__}: {e}"}
    new = Path(result).with_suffix(".new")
    new.write_text(json.dumps(out), encoding="utf-8")
    os.replace(new, result)
