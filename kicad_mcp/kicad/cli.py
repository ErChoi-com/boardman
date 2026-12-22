"""The one way kicad-cli is run, and the one way a Python worker that runs pcbnew is started."""
from __future__ import annotations

import contextlib
import glob
import os
import re
import subprocess
import sys
import threading
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from . import paths

# kicad-cli gets its own (hidden) console: it can raise a console Ctrl-C event, which would otherwise
# also stop every process sharing ours (the server, a test run, another kicad-cli: 0xC000013A)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STOPPED = 0xC000013A
SERIES_VAR = "COPPER_EXPECT_KICAD_SERIES"   # read by _copper/pcb/workers/_kiguard.py
ROOT = str(Path(__file__).resolve().parents[2])   # the folder holding kicad_mcp


def lock_file(pro: str | Path) -> Path:
    """KiCad's lock on a project."""
    return Path(pro).with_name(f"~{Path(pro).name}.lck")


@contextmanager
def no_empty_lock_left(*pros: str | Path):
    """Around something of ours that loads these projects. KiCad locks a project for the time of the load; on
    a full disk it creates the lock file, cannot write it and leaves it there empty, and from then on no
    program can save the project. Only an empty one that was not there before is removed: one of a running
    KiCad names its user and computer. Yields the (last) lock's path."""
    new = [f for f in map(lock_file, pros) if not f.exists()]
    try:
        yield lock_file(pros[-1]) if pros else None
    finally:
        for f in new:
            with contextlib.suppress(OSError):
                if not f.stat().st_size:
                    f.unlink()


_PRL: dict[Path, list] = {}     # .kicad_prl -> [kicad-cli runs on its project now, its content before them]
_PRL_LOCK = threading.Lock()


def _projects(args) -> set[Path]:
    """The .kicad_pro of each design file among kicad-cli's arguments."""
    return {Path(os.path.realpath(a)).with_suffix(".kicad_pro") for a in map(str, args)
            if a.endswith((".kicad_pro", ".kicad_sch", ".kicad_pcb")) and os.path.isfile(a)}


@contextmanager
def _prl_kept(args):
    """kicad-cli writes <project>.kicad_prl (window state) beside every project it only reads. Remove the
    one it made, or put back the one it rewrote, when the last of our runs on that project ends. Not for a
    command that saves the board, nor while KiCad has the project open and writes that file itself."""
    saves = "--save-board" in args or "upgrade" in args[:2]
    prls = set() if saves else {p.with_suffix(".kicad_prl") for p in _projects(args)}
    with _PRL_LOCK:
        for p in prls:
            _PRL.setdefault(p, [0, p.read_bytes() if p.exists() else None])[0] += 1
    try:
        yield
    finally:
        with _PRL_LOCK:
            for p in prls:
                _PRL[p][0] -= 1
                if _PRL[p][0]:
                    continue
                old = _PRL.pop(p)[1]
                with contextlib.suppress(OSError):      # tidying up is no reason to fail the command
                    if any(p.parent.glob(f"~{glob.escape(p.stem)}.kicad_*.lck")):
                        continue
                    if old is None:
                        p.unlink(missing_ok=True)
                    elif not p.exists() or p.read_bytes() != old:
                        p.write_bytes(old)


def run(*args: str, timeout: int | None = 300, utf8: bool = False, exe: Path | None = None) -> subprocess.CompletedProcess:
    """Run kicad-cli and return what it did, whatever its exit code. A missing kicad-cli is
    named, with where to get it. utf8: decode its output as UTF-8, replacing what isn't. exe: the
    kicad-cli to run (default: paths.KICAD_CLI)."""
    exe = exe or paths.KICAD_CLI
    enc = {"encoding": "utf-8", "errors": "replace"} if utf8 else {}
    for _ in range(3):
        try:
            with _prl_kept(args), no_empty_lock_left(*_projects(args)):
                r = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=timeout,
                                   stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, **enc)
        except FileNotFoundError:
            raise FileNotFoundError(f"kicad-cli not found at {exe}: install KiCad 10 (README, Setup) "
                                    "or set KICAD_BIN to its bin folder") from None
        # STOPPED with no output: the process was stopped while starting (seen when several
        # kicad-cli start at once), not a real failure: try again
        if not (r.returncode == STOPPED and not ((r.stdout or "") + (r.stderr or "")).strip()):
            break
    return r


def output(*args: str, timeout: int = 300) -> str:
    """kicad-cli's output (stdout then stderr); RuntimeError with it when kicad-cli fails."""
    r = run(*args, timeout=timeout)
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        raise RuntimeError(f"kicad-cli {' '.join(args[:3])} failed ({r.returncode}): {out}")
    return out


@lru_cache(maxsize=None)
def series() -> str:
    """KiCad series of kicad-cli ('10.0'); '' when it cannot be run."""
    try:
        m = re.match(r"\s*(\d+)\.(\d+)", run("version", timeout=120).stdout or "")
    except (OSError, subprocess.SubprocessError):
        return ""
    return f"{m.group(1)}.{m.group(2)}" if m else ""


def python(args: list, env: dict | None = None, *, module: str | None = None, **kw) -> subprocess.CompletedProcess:
    """subprocess.run of this interpreter (it has pcbnew) with args, in env (default: ours) plus the
    kicad-cli series, so a worker with a pcbnew of another KiCad series refuses the board. module: run
    that module as `-m` would, with ROOT put on sys.path inside the child, because KiCad's Windows
    python ignores PYTHONPATH. Other keywords go to subprocess.run."""
    env = dict(os.environ if env is None else env)
    if SERIES_VAR not in env and series():
        env[SERIES_VAR] = series()
    head = ["-c", f"import runpy, sys; sys.path.insert(0, {ROOT!r}); "
                  f"runpy.run_module({module!r}, run_name='__main__', alter_sys=True)"] if module else []
    return subprocess.run([sys.executable, *head, *args], env=env, **kw)
