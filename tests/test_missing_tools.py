"""A missing external program is named, with where to get it, instead of failing vaguely.
Fails if kicad-cli's absence surfaces as a bare OS error."""
from __future__ import annotations

from kicad_mcp import app
from kicad_mcp.kicad import paths


def test_missing_kicad_cli_is_named(work):
    old = paths.KICAD_CLI
    paths.KICAD_CLI = work / "no-such-kicad-cli"
    try:
        app.cli("version")
        raise AssertionError("ran without kicad-cli")
    except FileNotFoundError as e:
        assert "kicad-cli not found" in str(e) and "Setup" in str(e), e
    finally:
        paths.KICAD_CLI = old
