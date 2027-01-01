"""The one way kicad-cli is run, and the one way a Python worker that runs pcbnew is started."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from . import paths

# kicad-cli gets its own (hidden) console: it can raise a console Ctrl-C event, which would otherwise
# also stop every process sharing ours (the server, a test run, another kicad-cli: 0xC000013A)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STOPPED = 0xC000013A
SERIES_VAR = "COPPER_EXPECT_KICAD_SERIES"   # read by _copper/pcb/workers/_kiguard.py
WORKER_VAR = "BOARDMAN_WORKER"              # set in a Python process that works for the server, read by app.activate
KEPT = 8                                    # reports of checks: a few states of the board or two that are being worked on
_SAID: OrderedDict = OrderedDict()          # (a check's command, the state of every file it reads) -> (what it did, its report)
ROOT = str(Path(__file__).resolve().parents[2])   # the folder holding kicad_mcp


def _check(args) -> bool:
    return tuple(args[:2]) in (("pcb", "drc"), ("sch", "erc"))


def cli_env(args) -> dict | None:
    """The environment for a kicad-cli call: for a DRC or ERC, settings that name only the libraries the design
    uses (same report, a fifth of the time); else None, ours as it is. KICAD_MCP_FULL_LIBS=1 turns it off."""
    if not _check(args) or os.environ.get("KICAD_MCP_FULL_LIBS") == "1":
        return None
    from .lib_config import slim_config_home
    home = slim_config_home(Path(args[-1]).resolve(), paths.KICAD_CONFIG,
                            {"KICAD10_TEMPLATE_DIR": str(paths.KICAD_SHARE / "template"),
                             "KICAD10_FOOTPRINT_DIR": str(paths.FOOTPRINT_DIR), "KICAD10_SYMBOL_DIR": str(paths.SYMBOL_DIR),
                             **paths.kicad_vars()})
    return {**os.environ, "KICAD_CONFIG_HOME": str(home)} if home else None


SAVES = {"--refill-zones", "--save-board"}          # fills the board's pours, saves it, and checks what it saved
PARITY = "--schematic-parity"                       # adds to the report and changes nothing in it


def _asked(args, env, utf8: bool) -> tuple | None:
    """What tells one check of the files as they are now from another; None for a command whose answer is not kept."""
    if not _check(args) or not env or "-o" not in args:
        return None
    from .lib_config import state
    at, said = args.index("-o"), set(args)
    return frozenset(said - {args[at + 1]} - (SAVES if SAVES <= said else set())), utf8, env["KICAD_CONFIG_HOME"], state(Path(args[-1]).resolve())


def run(*args: str, timeout: int | None = 300, utf8: bool = False) -> subprocess.CompletedProcess:
    """Run kicad-cli and return what it did, whatever its exit code. A missing kicad-cli is
    named, with where to get it. utf8: decode its output as UTF-8, replacing what isn't.
    A DRC or ERC of a design that has not changed since it was last asked for gives the same report again: a tool that tries
    an edit wants the check before it and after it, and what follows starts with the one before."""
    env = cli_env(args)
    out = Path(args[args.index("-o") + 1]) if "-o" in args else None
    saves = "--save-board" in args
    asked = None if saves else _asked(args, env, utf8)
    if asked and (known := next((k for k in (asked, (asked[0] | {PARITY}, *asked[1:])) if k in _SAID), None)):
        _SAID.move_to_end(known)
        r, report = _SAID[known]
        out.write_bytes(report)
        return r
    enc = {"encoding": "utf-8", "errors": "replace"} if utf8 else {}
    for _ in range(3):
        try:
            r = subprocess.run([str(paths.KICAD_CLI), *args], capture_output=True, text=True, timeout=timeout,
                               stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, env=env, **enc)
        except FileNotFoundError:
            raise FileNotFoundError(f"kicad-cli not found at {paths.KICAD_CLI}: install KiCad 10 (README, Setup) "
                                    "or set KICAD_BIN to its bin folder") from None
        # STOPPED with no output: the process was stopped while starting (seen when several
        # kicad-cli start at once), not a real failure: try again
        if not (r.returncode == STOPPED and not ((r.stdout or "") + (r.stderr or "")).strip()):
            break
    if r.returncode == 0 and out and out.is_file() and (now := _asked(args, env, utf8)) and (saves or now == asked):
        _SAID[now] = r, out.read_bytes()
        while len(_SAID) > KEPT:
            _SAID.popitem(last=False)
    return r


def meanwhile(ask, *args, **kw) -> Future:
    """ask(*args, **kw) in a thread, while the caller goes on: for KiCad's long runs, which are processes of their own.
    ask must not touch pcbnew, which is not made for two threads."""
    pool = ThreadPoolExecutor(1)
    asked = pool.submit(ask, *args, **kw)
    pool.shutdown(wait=False)
    return asked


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
    env = {**(os.environ if env is None else env), WORKER_VAR: "1"}
    if SERIES_VAR not in env and series():
        env[SERIES_VAR] = series()
    head = ["-c", f"import runpy, sys; sys.path.insert(0, {ROOT!r}); "
                  f"runpy.run_module({module!r}, run_name='__main__', alter_sys=True)"] if module else []
    return subprocess.run([sys.executable, *head, *args], env=env, **kw)
