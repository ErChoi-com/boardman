"""CI's parallel parts (ci_parts.py) together run every test of a plain run exactly once, and the final check says so
when they don't.

Why: a test that falls between two parts never fails again, and the run stays green.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

import ci_parts as C
from quality import properties as P

SYSTEMS = {"ubuntu-24.04": 3, "windows-2022": 3}
PLANTED_SKIPS = {"here": {"tests/test_b.py": [1, "planted"]}}


def test_every_file_is_in_one_part_and_no_part_is_far_behind():
    """Random files, times and numbers of parts. Catches: a file without a time left out, a file in two parts, a
    plan that depends on the order files are listed in, everything heaped on one part."""
    def gen(rng):
        files = [f"tests/test_{i}.py" for i in range(rng.randint(0, 40))]
        times = {f: round(rng.expovariate(1 / 60), 1) for f in files if rng.random() < 0.8}
        return files, times, rng.randint(1, 8), rng

    def holds(c, parts):
        files, seconds, n, rng = c
        assert len(parts) == n and sorted(f for p in parts for f in p) == sorted(files), parts
        assert all(p == sorted(p) for p in parts), parts
        shuffled = rng.sample(files, len(files))
        assert C.plan(shuffled, {**seconds, "tests/gone.py": 1e6}, n) == parts, "the order or a stale time counts"
        if set(files) == set(seconds):       # a part got its last file when it had the least
            load = [sum(seconds[f] for f in p) for p in parts]
            best = max([sum(seconds.values()) / n, *seconds.values()])
            assert max(load) <= best + max(seconds.values(), default=0) + 1e-6, load

    P.postcondition(lambda c: C.plan(*c[:3]), gen, holds, seeds=range(200))


def test_ci_times_are_for_both_systems_and_for_files_that_exist():
    """Catches: a system without times (its jobs would stop at once), times kept for a renamed file."""
    times = json.loads(C.TIMES.read_text(encoding="utf-8"))
    files = set(C.test_files() + C.scripts())
    for system in SYSTEMS:
        assert set(times[system]) <= files, sorted(set(times[system]) - files)
        assert sorted(f for p in C.plan(sorted(files), times[system], 5) for f in p) == sorted(files)


def _records(work: Path, parts: int) -> tuple[Path, list[str]]:
    """The records of a good run on both systems."""
    tests = [f"tests/test_{f}.py::test_{t}" for f in "abcd" for t in range(3)] + ["tests/e2e_test.py"]
    for system in SYSTEMS:
        for i in range(1, parts + 1):
            d = work / f"{system}-{i}"
            d.mkdir(parents=True)
            (d / "plain.txt").write_text("\n".join(tests) + "\n")
            (d / "ran.txt").write_text("".join(f"passed 1.50 {t}\n" for t in tests[i - 1::parts]))
    return work, tests


def test_the_check_sees_each_way_a_test_can_be_missed(work):
    """Catches: a check that passes when a part has no record, a test ran in no part, in two or isn't in a plain
    run, or one job collects other tests than the rest."""
    def spoil(name, change):
        records, tests = _records(work / name, 3)
        assert C.check(records, SYSTEMS) == []
        change(records, tests)
        return " | ".join(C.check(records, SYSTEMS))

    def edit(file, change):
        file.write_text(change(file.read_text()))

    def ran(name, change):
        return lambda r, t: edit(r / name / "ran.txt", change)

    first = "tests/test_a.py::test_0"
    again = f"passed 1.00 {first}\n"
    cases = {
        "gone": (lambda r, t: shutil.rmtree(r / "windows-2022-2"), ["windows-2022-2: no record", "ran in no part"]),
        "died": (lambda r, t: (r / "ubuntu-24.04-1" / "ran.txt").unlink(), ["ubuntu-24.04: 5 ran in no part", first]),
        "lost": (ran("ubuntu-24.04-1", lambda s: s.split("\n", 1)[1]), ["1 ran in no part", first]),
        "twice": (ran("windows-2022-2", lambda s: s + again), ["windows-2022: 1 ran more than once", first]),
        "again": (ran("windows-2022-1", lambda s: s + again), ["windows-2022: 1 ran more than once", first]),
        "extra": (ran("ubuntu-24.04-3", lambda s: s + "passed 1.00 tests/test_z.py::test_new\n"),
                  ["1 not in a plain run", "test_z.py::test_new"]),
        "skipped": (ran("ubuntu-24.04-1", lambda s: s.replace("passed", "skipped", 1)),
                    ["ubuntu-24.04: 1 skipped in tests/test_a.py, 0 allowed", first]),
        "other": (lambda r, t: edit(r / "ubuntu-24.04-3" / "plain.txt", lambda s: s.replace(first, first + "9")),
                  ["ubuntu-24.04-3: a plain run collects other tests here", first + "9"]),
    }
    for name, (change, words) in cases.items():
        said = spoil(name, change)
        assert said and all(w in said for w in words), (name, said)
    assert C.check(_records(work / "more", 3)[0], {**SYSTEMS, "ubuntu-24.04": 4}), "a fourth part that never ran"


def test_only_the_agreed_skips_pass_the_check(work):
    """Catches: a run where everything was skipped called complete, one skip more than agreed, an agreement for one
    system used on the other, an agreed skip without a reason or for a renamed file."""
    records, _ = _records(work, 3)
    for ran in records.glob("windows-2022-*/ran.txt"):
        ran.write_text(ran.read_text().replace("passed", "skipped"))
    allowed = {f"tests/test_{f}.py": [3, "why"] for f in "abcd"} | {"tests/e2e_test.py": [1, "why"]}
    assert C.check(records, SYSTEMS, {"windows-2022": allowed}) == []
    assert len(C.check(records, SYSTEMS, {})) == len(C.check(records, SYSTEMS, {"ubuntu-24.04": allowed})) == 5
    said = C.check(records, SYSTEMS, {"windows-2022": {**allowed, "tests/test_b.py": [2, "why"]}})
    assert len(said) == 1 and "3 skipped in tests/test_b.py, 2 allowed" in said[0], said

    files = set(C.test_files() + C.scripts())
    for system, agreed in json.loads(C.SKIPS.read_text(encoding="utf-8")).items():
        assert system in SYSTEMS and set(agreed) <= files, (system, set(agreed) - files)
        assert all(n > 0 and why.strip() for n, why in agreed.values()), agreed


def _plant(work: Path) -> Path:
    """A small repository with ci_parts.py, tests that pass, fail, skip and break, one file without a time, and
    a script."""
    tests = work / "repo" / "tests"
    (tests / "sub").mkdir(parents=True)
    shutil.copy(C.__file__, tests)
    (tests.parent / "pytest.ini").write_text("[pytest]\ntestpaths = tests\npython_files = test_*.py\n")
    (tests / "conftest.py").write_text("import pytest\n\n@pytest.fixture\ndef broken():\n    yield\n    1 / 0\n")
    for name, text in {
        "test_a": "import pytest\n\n@pytest.mark.parametrize('v', ['x y', 'é', 'a::b'])\ndef test_v(v):\n    pass\n",
        "test_b": "import pytest\n\ndef test_bad():\n    assert 0\n\ndef test_skip():\n    pytest.skip('no')\n",
        "test_c": "def test_teardown(broken):\n    pass\n\nclass TestC:\n    def test_in(self):\n        pass\n",
        "sub/test_d": "def test_new_file():\n    pass\n", "ok_test": "print('hello')\n",
        "bad_test": "raise SystemExit(3)\n", "TEMPLATE_test": "raise SystemExit(9)\n"}.items():
        (tests / f"{name}.py").write_text(text, encoding="utf-8")
    times = {"tests/test_a.py": 5, "tests/test_b.py": 3, "tests/gone.py": 9}
    (tests / "ci_times.json").write_text(json.dumps({"here": times}))
    (tests / "ci_skips.json").write_text(json.dumps(PLANTED_SKIPS))
    return tests


def _go(tests: Path, *args) -> int:
    return subprocess.run([sys.executable, str(tests / "ci_parts.py"), *map(str, args)], cwd=tests.parent,
                          capture_output=True, timeout=120).returncode


def test_the_parts_of_a_small_suite_run_all_of_it(work):
    """The real commands on a planted suite, cut in 1, 2 and 9 parts (more than there are files). Catches: a new
    file or one in a subfolder not run, a part without files running everything, a failure that leaves its job
    green, a skip or a failed teardown taken for a test that never ran, a crash nobody notices."""
    if not (importlib.util.find_spec("pytest") and importlib.util.find_spec("pytest_timeout")):
        raise unittest.SkipTest("needs pytest and pytest-timeout")
    tests = _plant(work)
    for parts in (1, 2, 9):
        records, codes = work / f"r{parts}", []
        for i in range(1, parts + 1):
            rec = records / f"here-{i}"
            assert _go(tests, "collect", rec) == 0
            codes += [_go(tests, what, "here", i, parts, rec) for what in ("tests", "scripts")]
        assert C.check(records, {"here": parts}, PLANTED_SKIPS) == [] and _go(tests, "check", records, f"here:{parts}") == 0
        assert len([c for c in codes if c]) == (2 if parts == 1 else 3), codes      # test_b, test_c and bad_test
        ran = dict(ln.split(" ", 2)[::2][::-1] for d in records.iterdir() if (d / "ran.txt").is_file()
                   for ln in (d / "ran.txt").read_text(encoding="utf-8").splitlines())
        assert len(ran) == 10 and ran["tests/sub/test_d.py::test_new_file"] == "passed", ran
        assert {t: o for t, o in ran.items() if o != "passed"} == {
            "tests/test_b.py::test_bad": "failed", "tests/test_b.py::test_skip": "skipped",
            "tests/test_c.py::test_teardown": "failed", "tests/bad_test.py": "failed"}, ran
    assert set(C.times(work / "r2")["here"]) == set(ln.split("::")[0] for ln in ran), "new times name every file"

    (tests / "test_b.py").write_text("import os\n\ndef test_bad():\n    os._exit(0)\n\ndef test_skip():\n    pass\n")
    rec = work / "crash" / "here-1"
    assert _go(tests, "collect", rec) == 0
    assert _go(tests, "tests", "here", 1, 1, rec) == 0         # a crash that even exits with 0
    _go(tests, "scripts", "here", 1, 1, rec)
    said = C.check(work / "crash", {"here": 1})
    assert len(said) == 1 and "ran in no part" in said[0] and "test_b.py::test_bad" in said[0], said


def test_the_workflow_runs_and_checks_the_same_parts():
    """Catches: a part added to the workflow's list but not to the final check, or left out of the list, before a
    run of hours says so; a final job that is skipped (which reads as passed) when a part fails."""
    text = (Path(C.__file__).parents[1] / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    listed = {}
    for system, part, parts in re.findall(r"- \{os: (\S+), part: (\d+), parts: (\d+)\}", text):
        listed.setdefault((system, int(parts)), []).append(int(part))
    asked = {(s, int(n)) for s, n in re.findall(r"(\S+):(\d+)", re.search(r"ci_parts.py check records (.*)", text)[1])}
    assert set(listed) == asked and {s for s, _ in asked} == set(SYSTEMS), (listed, asked)
    assert all(got == list(range(1, n + 1)) for (_, n), got in listed.items()), listed
    last = text[text.index("\n  all:"):]
    assert "\n    needs: [test, layout]\n    if: always()" in last, last
    assert '[ "${{ needs.test.result }}" = success ] && [ "${{ needs.layout.result }}" = success ]' in last, last


def test_the_weekly_run_tries_new_cases_and_says_how_to_repeat_them(work):
    """The real command on a planted suite: a file without random cases stays out, the number comes first, and a failure ends with
    the command that repeats it. Catches: the plain run's cases tried again under another name, a failure nobody can repeat."""
    tests = work / "tests"
    tests.mkdir()
    shutil.copy(C.__file__, tests)
    (tests / "ci_times.json").write_text('{"here": {}}', encoding="utf-8")
    (tests / "test_plain.py").write_text("def test_never(): assert False\n", encoding="utf-8")
    (tests / "test_drawn.py").write_text(
        "import os\n# drawn with for_all\ndef test_x(): assert os.environ['PROPERTY_SEED_OFFSET'] == '7'\n", encoding="utf-8")

    def go(offset):
        r = subprocess.run([sys.executable, str(tests / "ci_parts.py"), "random", "here", "1", "1"], cwd=work, capture_output=True,
                           text=True, encoding="utf-8", timeout=120, env={**os.environ, "PROPERTY_SEED_OFFSET": offset})
        return r.returncode, r.stdout + r.stderr
    code, said = go("7")
    assert code == 0 and "1 passed" in said and "test_plain" not in said and said.startswith("PROPERTY_SEED_OFFSET=7"), said
    code, said = go("9000")
    assert code == 1 and 'repeat with: PROPERTY_SEED_OFFSET=9000 python -m pytest "tests/test_drawn.py::test_x"' in said, said
    assert all(go(o)[0] not in (0, None) for o in ("0", ""))


def test_the_weekly_run_is_no_check_on_a_pull_request_and_runs_every_part():
    """Catches: a trigger that makes new cases block somebody's change, a right to write, a part left out."""
    text = (Path(C.__file__).parents[1] / ".github" / "workflows" / "new-cases.yml").read_text(encoding="utf-8")
    asked_by = re.findall(r"^  (\w+):", text[text.index("\non:"):text.index("\npermissions:")], re.M)
    assert asked_by == ["schedule", "workflow_dispatch"]
    assert "\npermissions:\n  contents: read\n" in text and "write" not in text
    parts = [int(x) for x in re.search(r"part: \[(.*)\]", text)[1].split(",")]
    of = {int(n) for n in re.findall(r"part \$\{\{ matrix.part \}\} of (\d+)|matrix.part \}\} (\d+)'", text) for n in n if n}
    assert of == {len(parts)} and parts == list(range(1, len(parts) + 1)), (parts, of)
    drawn = C.random_files()
    assert "tests/test_calculators.py" in drawn and len(drawn) > 60
