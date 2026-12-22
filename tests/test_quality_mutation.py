"""The mutation tool finds what a planted module's tests don't notice, and nothing they do.

A tool that reports a survivor for code its tests check wastes the reader's time; one that calls a mutant
killed because the program broke in some other way hides the gap. So the planted module has one of each.
"""
from __future__ import annotations

import sys
import textwrap

from quality import mutation as M

MODULE = '''
    """Docstring with 5 < 6."""
    from __future__ import annotations
    import functools
    LIMIT = 10
    def checked(x: int, gain=2):
        return x * gain < LIMIT
    def edge_untested(x):
        return x <= 3
    def reported(x):
        if x < 0:
            raise ValueError(f"{x:.3f} is under " + str(1 + 1))
        return round(x, 2)
    def never_run(x):
        return x + 1
    class Box:
        size = 4
        def full(self, n):
            return n == self.size
    @functools.lru_cache(maxsize=None)
    def cached(x):
        return x - 1
    if __name__ == "__main__":
        open(__file__ + ".ran", "w").close()
'''
USER = "from planted_mod import LIMIT, checked\ndef both(x):\n    return checked(x) and x < LIMIT"
TESTS = '''
    import runpy
    import planted_mod as P, planted_user as U
    def test_checked():
        assert P.checked(4) and not P.checked(5) and U.both(4) and not U.both(5)
        assert P.checked(9, 1) and not P.checked(10, 1)
        assert P.LIMIT == 10 == U.LIMIT
    def test_edge():
        assert P.edge_untested(1) and not P.edge_untested(9)
    def test_reported():
        assert P.reported(1.234) == 1.23
        try:
            P.reported(-1)
        except ValueError:
            return
        assert False
    def test_zero_is_fine():
        assert P.reported(0) == 0
    def test_box():
        assert P.Box().full(4) and not P.Box().full(3)
    def test_cached():
        assert P.cached(3) == 2
    def test_run_as_a_script():
        assert runpy.run_path(P.__file__)["cached"](3) == 2
'''


def _plant(work, tests=TESTS):
    (work / "tests").mkdir()
    for m in ("planted_mod", "planted_user", "test_planted"):       # another test's copy
        sys.modules.pop(m, None)
    for name, text in {"planted_mod.py": MODULE, "planted_user.py": USER, "tests/test_planted.py": tests}.items():
        (work / name).write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
    return work / "planted_mod.py"


def test_only_what_the_tests_miss_survives(work):
    """Catches: a mutant judged against the unchanged function (a default, a cached function, a constant
    another module imported), an edit to a docstring or an error message, a line no test runs mutated,
    the script part of a module run (its default arguments can be real files)."""
    target = _plant(work)
    r = M.run(target, ["planted"], root=work.resolve())
    assert {(m.line, m.change) for m, o in r.results if o != "killed"} == {(8, "<= -> <"), (8, "3 -> 4")}, r.results
    assert r.untested == [14], r.untested
    assert {m.line for m, _ in r.results} == {4, 5, 6, 8, 10, 12, 16, 18, 21}, r.results
    assert "survived  planted_mod.py:8  <= -> <" in r.render(target.read_text())
    assert target.read_text() == textwrap.dedent(MODULE).lstrip(), "the source was edited"
    assert "__name__" not in " ".join(target.read_text().splitlines()[m.line - 1] for m, _ in r.results)


def test_every_mutant_differs_from_the_source():
    """Catches: a small number whose change is rounded away (1e-12 to 1e-12), listed as a survivor for ever."""
    src = "def f(x):\n    return x * 1e-12 + 1.5e-300 - 0.0 + 0 + 2.5 + 1e18 if x < 3 or not x else min(x, True)\n"
    import ast
    seen = [ast.dump(M.apply(src, m)) for m in M.mutants(src)]
    assert len(seen) >= 15 and ast.dump(ast.parse(src)) not in seen and len(set(seen)) == len(seen), seen


def test_a_mutant_that_never_ends_is_killed(work):
    """Catches: a loop made endless by its mutant stopping the whole run."""
    target = _plant(work, "import planted_mod as P\ndef test_a():\n    n = 9\n    while not P.edge_untested(n): n -= 1\n")
    r = M.run(target, ["planted"], root=work.resolve(), lines={8}, most=1, grace=1)
    assert [o for _, o in r.results] == ["timeout"], r.results


def test_failing_tests_judge_nothing(work):
    """Catches: every mutant counted as killed by a test that fails anyway."""
    target = _plant(work, "import planted_mod as P\ndef test_a():\n    assert P.cached(1) == 5, 'off'\n")
    try:
        M.run(target, ["planted"], root=work.resolve())
    except M.BaselineFailed as e:
        assert "test_planted::test_a: off" in str(e), e
    else:
        raise AssertionError("judged mutants by a failing test")


def test_changed_lines_are_those_since_the_commit(work):
    """Catches: deleted lines or the commit's own changes counted, a new file left out, line numbers off by one."""
    import shutil
    import subprocess
    import unittest
    if not shutil.which("git"):
        raise unittest.SkipTest("needs git")
    f = work / "a.py"
    f.write_text("1\n2\n3\n4\n5\n")

    def git(*a):
        subprocess.run(["git", "-C", str(work), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c",
                        "commit.gpgsign=false", *a], check=True, capture_output=True)

    git("init")
    git("add", "a.py")
    git("commit", "-m", "x")
    f.write_text("1\ntwo\n3\n5\n6\n7\n")
    (work / "b.py").write_text("1\n2\n")
    assert M.changed_lines(work, f, "HEAD") == {2, 5, 6}
    assert M.changed_lines(work, work / "b.py", "HEAD") == {1, 2}
    assert M.ranges([2, 5, 6]) == "2, 5-6"
