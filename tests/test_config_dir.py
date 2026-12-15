"""The KiCad settings folder is found the way KiCad finds it, so kicad-cli (which inherits the
server's environment) and the server read the same sym-lib-table / fp-lib-table.

Why: with KICAD_CONFIG_HOME pointing at .../kicad/10.0, the server read .../10.0 but kicad-cli read
.../10.0/10.0, which holds no library tables, so every ERC and DRC came back with 130+ false
"configuration does not include the library" warnings (practice run F8/F12). On Linux with it unset
the server looked in ~/kicad while KiCad uses ~/.config/kicad."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from kicad_mcp.app import KICAD_CLI, config_dir


def _kicad_writes_settings(env):
    """Where kicad-cli itself puts its settings under env: the folder holding the kicad_common.json
    it writes on start."""
    subprocess.run([str(KICAD_CLI), "version"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                   timeout=120, check=True)
    return config_dir(env) / "kicad_common.json"


def test_server_and_kicad_cli_use_the_same_settings_folder(work, monkeypatch):
    """catches: the server reading a different settings folder from the one KiCad reads, with
    KICAD_CONFIG_HOME set (any platform) and, where a test can move it, with it unset."""
    env = dict(os.environ, KICAD_CONFIG_HOME=str(work / "cfg"))
    assert _kicad_writes_settings(env).exists(), sorted(p.name for p in (work / "cfg").rglob("*"))
    if sys.platform.startswith("linux"):     # the default follows HOME / XDG_CONFIG_HOME there
        for v in ("KICAD_CONFIG_HOME", "XDG_CONFIG_HOME"):
            monkeypatch.delenv(v, raising=False)
        monkeypatch.setenv("HOME", work / "home")          # '~' in the server's answer is this HOME too
        f = _kicad_writes_settings(dict(os.environ))
        assert f == work / "home" / ".config" / "kicad" / "10.0" / "kicad_common.json" and f.exists(), f
        monkeypatch.setenv("XDG_CONFIG_HOME", work / "xdg")
        f = _kicad_writes_settings(dict(os.environ))
        assert f == work / "xdg" / "kicad" / "10.0" / "kicad_common.json" and f.exists(), f


def test_platform_defaults():
    """catches: a platform sent to another platform's settings folder."""
    home = Path("~").expanduser()
    assert config_dir({"APPDATA": "/appdata"}, "win32") == Path("/appdata/kicad/10.0")
    assert config_dir({}, "darwin") == home / "Library/Preferences/kicad/10.0"
    assert config_dir({}, "linux") == home / ".config/kicad/10.0"
    assert config_dir({"KICAD_CONFIG_HOME": "/cfg"}, "win32") == Path("/cfg/10.0")
