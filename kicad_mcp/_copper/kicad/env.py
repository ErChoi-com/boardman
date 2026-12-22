"""Shim for copper's kicad.env: only run() (kicad-cli) is used by the router."""
from ... import app
from ...kicad import cli


def run(args, timeout=600):
    return cli.run(*args, timeout=timeout, utf8=True, exe=app.KICAD_CLI)
