"""No test in tests/ is one that can't fail: quality/weak.py finds none, and does find each kind planted here.

Why: `out["errors"] == 0 or out["issues"][:3]` was meant to show the issues when the check failed;
a property fails only on False, so the list made it pass every time.
"""
from __future__ import annotations

from pathlib import Path

from quality import weak as W

TESTS = Path(__file__).resolve().parent

WEAK = {     # source -> the finding it must give
    "def test_a():\n    x = 1": "no check",
    "def _h():\n    return 1\ndef test_a():\n    _h()": "no check",
    "def test_a(x):\n    assert True": "constant",
    "def test_a(x):\n    assert (x == 1, 'x is not 1')": "constant",
    "def test_a(x):\n    assert x == 1 or True": "constant",
    "def test_a(f):\n    assert f(2) == f(2)": "same twice",
    "def test_a(f, g):\n    P.matches_reference(f, f, g)": "same twice",
    "def test_a(f):\n    try:\n        assert f() == 1\n    except Exception:\n        pass": "swallowed",
    "def test_a(f):\n    '''doc'''\n    raise unittest.SkipTest('later')\n    assert f()": "always skipped",
    "@pytest.mark.skip\ndef test_a(f):\n    assert f()": "always skipped",
    "@pytest.mark.skipif(True, reason='x')\ndef test_a(f):\n    assert f()": "always skipped",
    "def test_a(f):\n    if f():\n        pytest.skip('x')\n    assert f()": "pytest.skip",
    "def test_a(f):\n    with pytest.raises(Exception):\n        f(1)": "any error passes",
    "def test_a(f, g):\n    P.never_crashes(f, g, allowed=(ValueError, Exception))": "any error passes",
    "def test_a(f):\n    try:\n        f(-1)\n    except Exception:\n        pass\n    assert f.n == 0": "any error passes",
    "def test_a(f, g):\n    P.postcondition(f, g, lambda c, out: out['n'] == 0 or out['why'])": "verdict ignored",
    "def test_a(f, g):\n    P.for_all(g, check=lambda c: f(c).get('ok'))": "verdict ignored",
    "def test_a(f, g):\n    def holds(c, out):\n        return out['ok']\n    P.postcondition(f, g, holds)": "verdict ignored",
}
SOUND = [
    "def _h(x):\n    if x:\n        raise AssertionError(x)\ndef test_a(x):\n    _h(x)",
    "def test_a(f, g):\n    P.postcondition(f, g, lambda c, out: out['n'] == 0 and all(out['ok']))",
    "def test_a(f, g):\n    P.postcondition(f, g, lambda c, out: out['ok'] or (_ for _ in ()).throw(AssertionError(out)))",
    "def test_a(f, g):\n    def same(a, b):\n        return a == b\n    P.for_all(g, lambda c: same(c, f(c)))",
    "def test_a(f):\n    with pytest.raises(Exception) as e:\n        f(1)\n    assert 'x' in str(e.value)",
    "def test_a(f):\n    try:\n        f(-1)\n    except ValueError:\n        pass\n    assert f.n == 0",
    "def test_a(f):\n    if f():\n        raise unittest.SkipTest('no Renode')\n    assert f(1) == f(2)",
]


def test_each_kind_of_weak_test_is_found(work):
    """Catches: a rule of the finder that no longer finds what it is for."""
    for src, kind in WEAK.items():
        got = W.findings(src)
        assert [w for _, w in got if w.startswith(kind)], (src, got)


def test_sound_tests_are_left_alone(work):
    """Catches: a rule so wide that people would stop reading its findings."""
    for src in SOUND:
        assert W.findings(src) == [], (src, W.findings(src))


def test_no_test_here_is_one_that_cannot_fail(work):
    """Catches: a test written, or edited later, so that no mistake makes it fail."""
    files = sorted({*TESTS.glob("test_*.py"), *TESTS.glob("*_test.py")} - {TESTS / "TEMPLATE_test.py"})
    assert len(files) > 100, "the scan found too few tests"
    bad = [f"{p.name}:{line} {what}" for p in files for line, what in W.findings(p.read_text(encoding="utf-8-sig"))]
    assert not bad, "tests that can't fail:\n" + "\n".join(bad)
