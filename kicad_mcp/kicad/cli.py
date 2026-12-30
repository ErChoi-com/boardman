"""The one way kicad-cli is run, and the one way a Python worker that runs pcbnew is started."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from . import paths

# kicad-cli gets its own (hidden) console: it can raise a console Ctrl-C event, which would otherwise
# also stop every process sharing ours (the server, a test run, another kicad-cli: 0xC000013A)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STOPPED = 0xC000013A
SERIES_VAR = "COPPER_EXPECT_KICAD_SERIES"   # read by _copper/pcb/workers/_kiguard.py
ROOT = str(Path(__file__).resolve().parents[2])   # the folder holding kicad_mcp


def cli_env(args) -> dict | None:
    """The environment for a kicad-cli call: for a DRC or ERC, settings that name only the libraries the design
    uses (same report, a fifth of the time); else None, ours as it is. KICAD_MCP_FULL_LIBS=1 turns it off."""
    if tuple(args[:2]) not in (("pcb", "drc"), ("sch", "erc")) or os.environ.get("KICAD_MCP_FULL_LIBS") == "1":
        return None
    from .lib_config import slim_config_home
    home = slim_config_home(Path(args[-1]).resolve(), paths.KICAD_CONFIG,
                            {"KICAD10_TEMPLATE_DIR": str(paths.KICAD_SHARE / "template"),
                             "KICAD10_FOOTPRINT_DIR": str(paths.FOOTPRINT_DIR), "KICAD10_SYMBOL_DIR": str(paths.SYMBOL_DIR),
                             **paths.kicad_vars()})
    return {**os.environ, "KICAD_CONFIG_HOME": str(home)} if home else None


def run(*args: str, timeout: int | None = 300, utf8: bool = False) -> subprocess.CompletedProcess:
    """Run kicad-cli and return what it did, whatever its exit code. A missing kicad-cli is
    named, with where to get it. utf8: decode its output as UTF-8, replacing what isn't."""
    env = cli_env(args)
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
