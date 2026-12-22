"""open_in_kicad starts the right KiCad program on each platform, apart from the server's own input and output,
and says what is missing when it can't. No window is opened: the programs here are small scripts."""
from __future__ import annotations

import os
import unittest
from pathlib import Path

from kicad_mcp import project
from kicad_mcp.kicad import paths


def _program(path: Path, text: str = "exit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + text)
    path.chmod(0o755)
    return path


def _raises(kind, fn) -> str:
    try:
        fn()
    except kind as e:
        return str(e)
    raise AssertionError(f"no {kind.__name__}")


def test_the_program_for_each_file_on_each_platform(work, monkeypatch):
    """Catches: Windows' .exe names looked for elsewhere, the project manager opened for a board, the editors
    not found inside macOS's KiCad.app, where each has an app of its own."""
    monkeypatch.setattr(paths.shutil, "which", lambda name: None)
    contents = work / "KiCad.app" / "Contents"
    where = {"win32": lambda n: work / "win" / f"{n}.exe", "linux": lambda n: work / "linux" / n,
             "darwin": lambda n: contents / "MacOS" / n if n == "kicad" else
             contents / "Applications" / f"{n}.app" / "Contents" / "MacOS" / n}
    for platform, at in where.items():
        monkeypatch.setattr(paths, "KICAD_BIN", at("kicad").parent)
        for name, file in (("pcbnew", "a.kicad_pcb"), ("eeschema", "a.kicad_sch"), ("kicad", "a.kicad_pro")):
            exe = _program(at(name))
            assert paths.gui_exe(file, platform) == exe, (platform, file)


def test_a_missing_program_is_named(work, monkeypatch):
    """Catches: a bare 'No such file or directory' where KiCad's editors aren't installed."""
    monkeypatch.setattr(paths.shutil, "which", lambda name: None)
    monkeypatch.setattr(paths, "KICAD_BIN", work / "bin")
    monkeypatch.setenv("DISPLAY", ":99")
    why = _raises(FileNotFoundError, lambda: project.open_in_kicad(str(work / "a.kicad_pcb")))
    assert "pcbnew" in why and str(work / "bin") in why and "KICAD_BIN" in why, why


def test_no_display_is_said(work, monkeypatch):
    """Catches: 'Launched' said on a machine without a screen, where the program ends at once."""
    if os.name == "nt":
        raise unittest.SkipTest("Windows has no DISPLAY")
    monkeypatch.setattr(paths, "KICAD_BIN", _program(work / "bin" / "pcbnew").parent)
    monkeypatch.setattr(project.sys, "platform", "linux")
    for v in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(v, raising=False)
    why = _raises(RuntimeError, lambda: project.open_in_kicad(str(work / "a.kicad_pcb")))
    assert "display" in why and "DISPLAY" in why, why


def test_the_program_runs_with_the_file_and_its_own_input_and_output(work, monkeypatch):
    """Catches: the wrong file opened, and the program sharing the server's input and output, where a line it
    prints would land in the middle of the protocol's messages."""
    if os.name == "nt":
        raise unittest.SkipTest("the program is a shell script")
    log = work / "log"
    script = "a=$(readlink /proc/$$/fd/0) b=$(readlink /proc/$$/fd/1) c=$(readlink /proc/$$/fd/2)\n"
    script += f'printf "%s\\n" "$1" "$a" "$b" "$c" > "{log}"\n'
    monkeypatch.setattr(paths, "KICAD_BIN", _program(work / "bin" / "eeschema", script).parent)
    monkeypatch.setattr(project.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":99")
    file = work / "my board.kicad_sch"
    assert project.open_in_kicad(str(file)) == f"Launched eeschema {file}"
    assert project._OPENED[-1].wait(20) == 0
    assert log.read_text().splitlines() == [str(file)] + ["/dev/null"] * 3, log.read_text()
