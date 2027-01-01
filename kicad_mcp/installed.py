"""What install.py put on this computer: the variables and folders it wrote to environment.json in the tools folder, added to this
process's environment, so that nobody has to set them by hand. Imported before everything else, because modules read the environment
when they are imported. What the user has set wins, and what isn't there any more is left out. And what to say when something isn't
there: the call of install.py that gets it. Stdlib only."""
import importlib
import json
import os
import re
import subprocess
import sys
from contextvars import ContextVar
from pathlib import Path

TOOLS_ENV = "BOARDMAN_TOOLS"            # where the fetched programs are kept, when not in the usual place
INSTALL_PY = Path(__file__).resolve().parents[1] / "install.py"


def tools_dir() -> Path:
    v = os.environ.get(TOOLS_ENV)
    return Path(v) if v else Path.home() / ".boardman" / "tools"


def command(what: str) -> str:
    return f"{'py' if os.name == 'nt' else 'python3'} \"{INSTALL_PY}\" {what}"


def how_to_get(what: str) -> str:
    """The end of a message about something that is missing. what: the items of dependencies.json that bring it. on_demand.py finds it
    again in the message, and offers to install it."""
    return f"To install it: {command(what)}. Then try again"


def asked_for(message: str) -> tuple:
    """The items that how_to_get names in this message."""
    return tuple(dict.fromkeys(w for m in re.findall(r'install\.py" ([\w+\- ]+)\. Then try again', message) for w in m.split()))


OFFERS: ContextVar = ContextVar("OFFERS", default=None)    # in a call whose client asks its user: the items that were settled in it
REFUSED: set = set()                    # the user said no to these since the server started


def offers(message: str) -> bool:
    """Whether the user will be asked for what this message says is missing. A tool that could go on without it raises then."""
    over, what = OFFERS.get(), asked_for(message)
    return over is not None and bool(what) and not set(what) & (over | REFUSED)


def add_to(env, file: Path) -> None:
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        names, folders = dict(d["set"]), list(d["path"])
    except (OSError, ValueError, KeyError, TypeError):
        return
    for name, value in names.items():
        if name not in env and os.path.exists(value):
            env[name] = value
    path = env.get("PATH", "").split(os.pathsep)
    env["PATH"] = os.pathsep.join([*path, *(f for f in folders if f not in path and os.path.isdir(f))])


AT_START = dict(os.environ)             # as the user has it, for install.py


def look_again() -> None:
    """Takes up what was installed since."""
    add_to(os.environ, tools_dir() / "environment.json")
    importlib.invalidate_caches()


def in_terminal(do):
    """do(), and when it lacks a program, install.py, which says what it would install and asks, and then do() again."""
    done: set = set()
    while True:
        try:
            return do()
        except Exception as e:
            what = asked_for(str(e))
            if not what or set(what) <= done:
                raise
            print(e, flush=True)
            done.update(what)
            # 0, 1, 2: else what it asks is lost on Windows where the terminal is no console of its own, as in Git Bash
            if subprocess.run([sys.executable, str(INSTALL_PY), *what], env=AT_START, stdin=0, stdout=1, stderr=2).returncode:
                raise SystemExit(1) from None
            look_again()


look_again()
