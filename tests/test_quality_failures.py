"""The failure templates themselves (quality/failures.py): each passes correct code and catches a
planted mistake. The mistakes follow ErChoi-com/agent-harness templates/c/test_templates.c."""
from __future__ import annotations

import functools
import os

from quality import failures as F
from quality import properties as P
from test_quality_properties import _broken, _raises, ints


def _two_notes(rng):
    return f"old {rng.randint(0, 999)}", f"new {rng.randint(0, 999)} and longer"


def _load(folder):
    return (folder / "note").read_text(encoding="utf-8")


def _save_whole(folder, text):
    new = folder / "note.new"
    new.write_text(text, encoding="utf-8")
    os.replace(new, folder / "note")


def _save_in_place(folder, text):
    (folder / "note").write_text(text, encoding="utf-8")


def _save_and_hide(folder, text):
    try:
        _save_whole(folder, text)
    except OSError:
        pass


def _save_behind_a_lock(folder, text):
    lock = folder / "lock"
    with open(lock, "x", encoding="utf-8"):
        pass
    _save_whole(folder, text)
    os.remove(lock)


# ------------------------------------------------------------------ survives_faults
def test_a_save_beside_the_file_then_a_rename_survives():
    F.survives_faults(_save_whole, _load, _two_notes)


def test_a_save_in_place_is_caught():
    """The file is emptied before the new text is in it: killed there, both versions are gone."""
    assert "with the process killed at step" in _broken(F.survives_faults, _save_in_place, _load, _two_notes)


def test_a_save_that_hides_a_full_disk_is_caught_unless_it_may():
    assert "hid the error" in _broken(F.survives_faults, _save_and_hide, _load, _two_notes)
    F.survives_faults(_save_and_hide, _load, _two_notes, reports=False)


def test_a_lock_file_left_by_a_killed_save_is_caught():
    assert "saving again then raised FileExistsError" in _broken(F.survives_faults, _save_behind_a_lock, _load,
                                                                 _two_notes)


def test_a_save_that_shows_the_template_nothing_is_not_a_pass():
    kept = {}
    assert "wrote no file" in _broken(F.survives_faults, kept.__setitem__, kept.__getitem__, _two_notes)
    assert "load the same" in _broken(F.survives_faults, _save_whole, lambda folder: "x", _two_notes)


# ------------------------------------------------------------------ what is taken and kept
def test_resources_returned():
    """Catches a slot kept only when the use raises."""
    held = []

    def use(x):
        held.append(x)
        if x < 0:
            raise ValueError(x)
        held.pop()

    def tidy(x):
        try:
            use(x)
        finally:
            held.clear()
    F.resources_returned(tidy, lambda: len(held), ints)
    assert "after the use raised ValueError" in _broken(F.resources_returned, use, lambda: len(held), ints)


def test_no_leak():
    """Catches a list that grows with every call; a cache that fills up once is no leak."""
    kept, cache = [], {}
    F.no_leak(lambda x: cache.setdefault(x % 10, "x" * 1000), ints)
    assert "each use keeps about" in _broken(F.no_leak, lambda x: kept.append("x" * 100 + str(x)), ints)
    assert "every generated case was skipped" in _broken(F.no_leak, abs, lambda rng: P.SKIP)


def test_calls_at_most():
    """Catches an answer worked out again for every question."""
    def ask_twice(x, counted):
        slow = counted(abs)
        return slow(x), slow(x)

    def ask_cached(x, counted):
        slow = functools.lru_cache(counted(abs))
        return slow(x), slow(x)
    F.calls_at_most(ask_cached, ints)
    F.calls_at_most(ask_twice, ints, times=2)
    _broken(F.calls_at_most, ask_twice, ints)


# ------------------------------------------------------------------ one bad item
def _items(rng):
    return rng.sample(range(100), rng.randint(1, 8))


def _run_all(work, items):
    out = {}
    for x in items:
        try:
            out[x] = work(x)
        except Exception:  # noqa: BLE001  - the template plants any kind
            continue
    return out


def test_spares_the_rest():
    """Catches a run that stops at the first failure, and one that invents a result for a failed item."""
    F.spares_the_rest(_run_all, _items)

    def stops(work, items):
        out = {}
        try:
            for x in items:
                out[x] = work(x)
        except Exception:  # noqa: BLE001
            pass
        return out

    def invents(work, items):
        return {**dict.fromkeys(items), **_run_all(work, items)}
    assert "lost the results of" in _broken(F.spares_the_rest, stops, _items)
    assert "wrong or invented results" in _broken(F.spares_the_rest, invents, _items)
    assert "no item ever failed" in _broken(F.spares_the_rest, _run_all, lambda rng: [])


def test_a_mistake_in_the_save_itself_is_reported_not_swallowed():
    def save(folder, text):
        _save_whole(folder, text)
        if text.startswith("new"):
            raise KeyError("a bug, with nothing planted")
    with _raises(P.PropertyFailure, "KeyError"):
        F.survives_faults(save, _load, _two_notes)
