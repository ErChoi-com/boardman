"""Shim for copper's kicad.env: only run() (kicad-cli) is used by the router."""
import subprocess

from ... import app


def run(args, timeout=600):
    return subprocess.run([str(app.KICAD_CLI), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, env=app.cli_env(args),
                          creationflags=0x08000000 if app.os.name == "nt" else 0)
