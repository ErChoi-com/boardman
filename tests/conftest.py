"""Shared fixtures for tests/test_*.py, after ErChoi-com/DiscordBot's tests/conftest.py (MIT).

Works under pytest when it is installed, and under tests/run_tests.py (no install needed), which
injects these fixtures by argument name the same way.

Isolation lives here, autouse, so it never depends on which file the next test lands in: every
test runs in its own scratch folder as the working directory, and fails if it leaves files in
the repository.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTDATA = Path(__file__).resolve().parent / "testdata"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import pytest
except ImportError:
    pytest = None

# run_tests.py reads the plain functions from here, whether or not pytest is installed
FIXTURES: dict[str, tuple] = {}     # name -> (function, autouse)


def fixture(fn=None, *, autouse=False):
    def mark(f):
        FIXTURES[f.__name__] = (f, autouse)
        return pytest.fixture(autouse=autouse)(f) if pytest else f
    return mark(fn) if fn else mark


def _repo_files() -> set[Path]:
    """Every file of the repository but what is made by running it. Asked for twice a test: the folders left out aren't gone into,
    of which .venv alone holds more files than all the rest."""
    skip, out = {".git", ".venv", "__pycache__", ".kicad-mcp", ".pytest_cache"}, set()
    for folder, below, files in os.walk(ROOT):
        below[:] = [d for d in below if d not in skip]
        out.update(Path(folder, f) for f in files)
    return out


class _MonkeyPatch:
    """pytest's monkeypatch for tests/run_tests.py (pytest's own is used under pytest): setattr,
    setenv and delenv, all undone after the test."""

    def __init__(self):
        self._undo = []

    def setattr(self, obj, name, value):
        old = getattr(obj, name)
        self._undo.append(lambda: setattr(obj, name, old))
        setattr(obj, name, value)

    def setenv(self, name, value):
        old = os.environ.get(name)
        self._undo.append(lambda: os.environ.pop(name, None) if old is None else os.environ.__setitem__(name, old))
        os.environ[name] = str(value)

    def delenv(self, name, raising=True):
        if name not in os.environ:
            if raising:
                raise KeyError(name)
            return
        self.setenv(name, os.environ[name])
        del os.environ[name]

    def undo(self):
        while self._undo:
            self._undo.pop()()


def _monkeypatch():
    mp = _MonkeyPatch()
    yield mp
    mp.undo()


FIXTURES["monkeypatch"] = (_monkeypatch, False)    # read by run_tests.py only; pytest brings its own


@fixture
def work():
    """A fresh scratch folder, removed afterwards."""
    d = Path(tempfile.mkdtemp(prefix="kicad_test_"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


@fixture
def project(work):
    """A new empty KiCad project in the scratch folder: {'project','board','schematic'} paths."""
    import kicad_mcp  # noqa: F401  (registers every tool)
    from kicad_mcp.design.project import create_project
    return create_project(str(work), "t")


@fixture
def board(project):
    """A 50 x 40 mm two-layer board with an outline, ready for parts."""
    from kicad_mcp.pcb.board import set_board_outline
    set_board_outline(project["board"], 100, 100, 50, 40)
    return project["board"]


@fixture(autouse=True)
def _isolated_cwd(work):
    """Run in the scratch folder, and fail a test that writes into the repository."""
    before = _repo_files()
    old = os.getcwd()
    os.chdir(work)
    yield
    os.chdir(old)
    stray = sorted(str(p.relative_to(ROOT)) for p in _repo_files() - before)
    assert not stray, f"test wrote files into the repository: {stray[:10]}"


@fixture(autouse=True)
def _fresh_board_cache():
    """Boards are cached between calls in production; a test must not see another test's board.
    Without KiCad's Python modules there is no cache, so tests that don't need KiCad (partscore)
    still run; tests that do need it fail on their own import."""
    try:
        from kicad_mcp import app
    except ModuleNotFoundError as e:
        if e.name not in ("wx", "pcbnew"):
            raise
        yield
        return
    app._CACHE.clear()
    yield
    app._CACHE.clear()


@fixture
def kicads_models():
    """For a test that measures the 3D models KiCad ships. `install.py dev` leaves them out (280 MB, 3.4 GB on the disk); the public test
    runs install them, and tests/ci_skips.json allows no such skip there."""
    from kicad_mcp.kicad.paths import KICAD_SHARE
    if not (KICAD_SHARE / "3dmodels").is_dir():
        raise unittest.SkipTest("KiCad's 3D models aren't here. To install them: python3 install.py models3d")


def unconnected(brd: str) -> int:
    """How many connections the board still lacks, by KiCad's count."""
    from kicad_mcp.app import load
    b = load(brd)
    b.BuildConnectivity()
    return b.GetConnectivity().GetUnconnectedCount(False)
