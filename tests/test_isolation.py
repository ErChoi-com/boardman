"""The check that no test writes into the repository (conftest.py) blames a test only for what it can have done."""
from __future__ import annotations

import os

import conftest


def _run(work, monkeypatch, writable: bool) -> str:
    """The check's complaint when a file appears in the repository during a test, or ''."""
    repo = work / "repo"
    repo.mkdir()
    monkeypatch.setattr(conftest, "ROOT", repo)
    monkeypatch.setattr(os, "access", lambda path, mode: writable)
    check = conftest.FIXTURES["_isolated_cwd"][0](work)
    next(check)
    (repo / "stray.txt").write_text("x")
    try:
        next(check)
    except StopIteration:
        return ""
    except AssertionError as e:
        return str(e)
    raise AssertionError("the check didn't end")


def test_a_file_left_in_the_repository_fails_the_test(work, monkeypatch):
    """Catches: the check looking at nothing."""
    assert "stray.txt" in _run(work, monkeypatch, True)


def test_a_file_saved_outside_a_read_only_repository_is_not_the_tests(work, monkeypatch):
    """Catches: a random test failing because someone saved a file while it ran in a container, as
    test_bus_checks did once."""
    assert _run(work, monkeypatch, False) == ""
