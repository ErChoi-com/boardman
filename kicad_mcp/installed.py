"""What install.py put on this computer: the variables and folders it wrote to environment.json in the tools folder, added to this
process's environment, so that nobody has to set them by hand. Imported before everything else, because modules read the environment
when they are imported. What the user has set wins, and what isn't there any more is left out. Stdlib only."""
import json
import os
from pathlib import Path

TOOLS_ENV = "BOARDMAN_TOOLS"            # where the fetched programs are kept, when not in the usual place


def tools_dir() -> Path:
    v = os.environ.get(TOOLS_ENV)
    return Path(v) if v else Path.home() / ".boardman" / "tools"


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


add_to(os.environ, tools_dir() / "environment.json")
