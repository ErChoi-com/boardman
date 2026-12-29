"""Split the test suite over CI's parallel jobs, and check that together they ran all of it.

    ci_parts.py plan OS PARTS                 which files each part gets, and its expected minutes
    ci_parts.py collect RECORD                write what a plain `pytest` collects, and the whole-flow scripts
    ci_parts.py tests OS PART PARTS RECORD    run this part's tests/test_*.py, as `python -m pytest` would
    ci_parts.py scripts OS PART PARTS RECORD  run this part's whole-flow scripts (tests/*_test.py)
    ci_parts.py random OS PART PARTS          run this part's files with random cases on new ones, those that
                                              PROPERTY_SEED_OFFSET asks for (the weekly run, .github/workflows/new-cases.yml)
    ci_parts.py check RECORDS OS:PARTS...     fail unless the parts of each OS ran every test of the plain run once,
                                              and skipped no more than ci_skips.json allows; name what was skipped
    ci_parts.py times RECORDS                 write ci_times.json anew from the jobs' records

A file is never cut in two: tests in one file may share a board (test_board_e2e runs in stages). Files are dealt
out by the seconds in ci_times.json, the longest first, each to the part with the least so far. A file that isn't
in there still runs, taken as a middling one; a stale time only makes the parts uneven.
RECORD is a folder: plain.txt has a test per line, ran.txt an outcome, the seconds and the test per line, written
as each test ends, so a crashed run shows what is missing. `check` needs nothing but Python.
ci_skips.json has, per OS, how many tests of a file may be skipped and why. A skipped test has shown nothing.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TIMES = HERE / "ci_times.json"
SKIPS = HERE / "ci_skips.json"
# a test stuck inside a library's own code holds Python still, --timeout's thread too: this one ends it and says where
STUCK = ["-o", "faulthandler_timeout=930", "-o", "faulthandler_exit_on_timeout=true"]
PYTEST = ["-p", "no:cacheprovider", "-q", "-rfE", "--timeout=900", *STUCK, "-W", "error::ResourceWarning",
          "--continue-on-collection-errors"]


def test_files(tests: Path = HERE) -> list[str]:
    """Every pytest file under tests/, as pytest names it."""
    return sorted(p.relative_to(tests.parent).as_posix() for p in tests.rglob("test_*.py"))


def scripts(tests: Path = HERE) -> list[str]:
    """The older whole-flow scripts, each run on its own (as tests/run_tests.py does)."""
    return sorted(p.relative_to(tests.parent).as_posix() for p in tests.glob("*_test.py") if p.stem != "TEMPLATE_test")


def plan(files: list[str], seconds: dict[str, float], parts: int) -> list[list[str]]:
    """The files of each part, in the order a plain run has them. The same on every machine."""
    known = [seconds[f] for f in files if f in seconds]
    middling = statistics.mean(known) if known else 1.0
    took = {f: seconds.get(f, middling) for f in files}
    out, load = [[] for _ in range(parts)], [0.0] * parts
    for f in sorted(files, key=lambda f: (-took[f], f)):
        i = load.index(min(load))
        out[i].append(f)
        load[i] += took[f]
    return [sorted(p) for p in out]


def _part(system: str, part: int, parts: int) -> list[str]:
    if not 1 <= part <= parts:
        raise SystemExit(f"part {part} of {parts}?")
    return plan(test_files() + scripts(), json.loads(TIMES.read_text(encoding="utf-8"))[system], parts)[part - 1]


class _Record:
    """pytest plugin: each test into ran.txt when it has ended, teardown included."""

    def __init__(self, folder: Path):
        self.file, self.outcome, self.seconds = folder / "ran.txt", {}, {}

    def pytest_runtest_logreport(self, report):
        t = report.nodeid
        self.seconds[t] = self.seconds.get(t, 0.0) + report.duration
        if report.outcome != "passed" or t not in self.outcome:
            self.outcome[t] = report.outcome
        if report.when == "teardown":
            _ran(self.file, self.outcome.pop(t), self.seconds.pop(t), t)


class _Collected:
    """pytest plugin: what was collected, into plain.txt."""

    def __init__(self, folder: Path):
        self.file = folder / "plain.txt"

    def pytest_collection_finish(self, session):
        self.file.write_text("".join(f"{i.nodeid}\n" for i in session.items), encoding="utf-8")


def _ran(file: Path, outcome: str, seconds: float, test: str) -> None:
    with open(file, "a", encoding="utf-8") as f:
        f.write(f"{outcome} {seconds:.2f} {test}\n")


def _pytest(args: list[str], plugin) -> int:
    """`python -m pytest` from the repository's folder, with one plugin more."""
    import pytest
    os.chdir(HERE.parent)
    sys.path.insert(0, str(HERE.parent))
    return int(pytest.main(args, plugins=[plugin]))


def collect(record: Path) -> int:
    code = _pytest(["--collect-only", "-qq", "-p", "no:cacheprovider"], _Collected(record))
    with open(record / "plain.txt", "a", encoding="utf-8") as f:
        f.writelines(f"{s}\n" for s in scripts())
    return code


def run_tests(files: list[str], record: Path) -> int:
    files = [f for f in files if Path(f).name.startswith("test_")]
    print(f"{len(files)} test files: {' '.join(files)}", flush=True)
    return _pytest([*files, *PYTEST], _Record(record)) if files else 0      # no files would mean all of them


def random_files(tests: Path = HERE) -> list[str]:
    """The files whose cases move with PROPERTY_SEED_OFFSET: those that use the property templates."""
    return [f for f in test_files(tests) if re.search(r"\bproperties\b|\bfor_all\b", (tests.parent / f).read_text(encoding="utf-8"))]


class _Repeat:
    """pytest plugin: how to run each failed test again on the same cases, after everything else."""

    def __init__(self, offset: int):
        self.offset, self.failed = offset, []

    def pytest_runtest_logreport(self, report):
        if report.failed and report.nodeid not in self.failed:
            self.failed.append(report.nodeid)

    def pytest_terminal_summary(self, terminalreporter):
        for t in self.failed:
            terminalreporter.write_line(f'repeat with: PROPERTY_SEED_OFFSET={self.offset} python -m pytest "{t}"')


def run_random(system: str, part: int, parts: int) -> int:
    offset = int(os.environ.get("PROPERTY_SEED_OFFSET") or 0)
    if offset <= 0:
        raise SystemExit("set PROPERTY_SEED_OFFSET to a number: 0 is what every plain run tries already")
    if not 1 <= part <= parts:
        raise SystemExit(f"part {part} of {parts}?")
    files = plan(random_files(), json.loads(TIMES.read_text(encoding="utf-8"))[system], parts)[part - 1]
    print(f"PROPERTY_SEED_OFFSET={offset}: the random cases of this run are new ones. A test that fails here and not without it "
          f"has found something, or is wrong itself; its message names the seed and the case.\n"
          f"To repeat one: PROPERTY_SEED_OFFSET={offset} python -m pytest FILE::TEST\n{len(files)} files: {' '.join(files)}", flush=True)
    return _pytest([*files, *PYTEST], _Repeat(offset)) if files else 0


def run_scripts(files: list[str], record: Path) -> int:
    failed = 0
    for s in (f for f in files if not Path(f).name.startswith("test_")):
        print(f"::group::{s}", flush=True)
        t = time.monotonic()
        code = subprocess.run([sys.executable, str(HERE.parent / s)], cwd=HERE.parent,
                              # named, because on Windows the Python of an environment starts another one, which gets no
                              # sys.stdout at all from handles that were only passed on
                              stdout=sys.stdout, stderr=sys.stderr, env={**os.environ, "PYTHONHASHSEED": "0"}).returncode
        _ran(record / "ran.txt", "failed" if code else "passed", time.monotonic() - t, s)
        print(f"::endgroup::\n{'FAIL' if code else 'PASS'} {s}", flush=True)
        failed += code != 0
    return 1 if failed else 0


def _read(record: Path) -> tuple[list[str], list[tuple[str, float, str]]]:
    plain, ran = record / "plain.txt", record / "ran.txt"
    lines = ran.read_text(encoding="utf-8").splitlines() if ran.is_file() else []
    return (plain.read_text(encoding="utf-8").splitlines() if plain.is_file() else [],
            [(o, float(s), t) for o, s, t in (ln.split(" ", 2) for ln in lines)])


def skipped(records: Path, system: str, parts: int) -> dict[str, list[str]]:
    """{file: its tests that were skipped} on one OS."""
    out = {}
    for part in range(1, parts + 1):
        for outcome, _, t in _read(records / f"{system}-{part}")[1]:
            if outcome == "skipped":
                out.setdefault(t.split("::")[0], []).append(t)
    return dict(sorted(out.items()))


def check(records: Path, systems: dict[str, int], may_skip: dict | None = None) -> list[str]:
    """What is wrong with the records RECORDS/<os>-<part>, systems giving each OS's number of parts: [] when each
    OS ran the plain run's tests once each and skipped only what may_skip (ci_skips.json) allows."""
    may_skip = json.loads(SKIPS.read_text(encoding="utf-8")) if may_skip is None else may_skip
    bad = []
    for system, parts in systems.items():
        plain, by = None, {}
        for part in range(1, parts + 1):
            name = f"{system}-{part}"
            want, ran = _read(records / name)
            if not want:
                bad.append(f"{name}: no record of what a plain run collects")
                continue
            if len(set(want)) != len(want):
                bad.append(f"{name}: a plain run names a test twice")
            if plain is not None and set(want) != plain:
                bad.append(f"{name}: a plain run collects other tests here: {_some(set(want) ^ plain)}")
            plain = set(want) if plain is None else plain
            for _, _, t in ran:
                by.setdefault(t, []).append(part)
        plain = plain or set()
        for what, tests in (("ran in no part", plain - set(by)), ("not in a plain run", set(by) - plain),
                            ("ran more than once", {t for t, p in by.items() if len(p) > 1})):
            if tests:
                bad.append(f"{system}: {len(tests)} {what}: {_some(tests)}")
        for f, tests in skipped(records, system, parts).items():
            most = may_skip.get(system, {}).get(f, [0])[0]
            if len(tests) > most:
                bad.append(f"{system}: {len(tests)} skipped in {f}, {most} allowed: {_some(set(tests))}")
    return bad


def _some(tests: set[str]) -> str:
    return ", ".join(sorted(tests)[:10]) + (", ..." if len(tests) > 10 else "")


def times(records: Path) -> dict:
    """{os: {file: seconds}} of the records; an OS without any keeps its old times."""
    new = {}
    for d in sorted(p for p in records.iterdir() if p.is_dir()):
        per = new.setdefault(d.name.rsplit("-", 1)[0], {})
        for _, s, t in _read(d)[1]:
            f = t.split("::")[0]
            per[f] = per.get(f, 0.0) + s
    old = json.loads(TIMES.read_text(encoding="utf-8")) if TIMES.is_file() else {}
    return {**old, **{k: {f: round(s, 1) for f, s in sorted(v.items())} for k, v in new.items() if v}}


def main(argv: list[str]) -> int:
    match argv:
        case ["plan", system, parts]:
            sec = json.loads(TIMES.read_text(encoding="utf-8"))[system]
            for i, files in enumerate(plan(test_files() + scripts(), sec, int(parts)), 1):
                print(f"part {i}: {sum(sec.get(f, 0) for f in files) / 60:.1f} min, {len(files)} files")
                for f in files:
                    print(f"    {sec[f]:7.1f} s  {f}" if f in sec else f"  not timed  {f}")
            return 0
        case ["collect", record]:
            Path(record).mkdir(parents=True, exist_ok=True)
            return collect(Path(record).resolve())
        case ["tests" | "scripts" as what, system, part, parts, record]:
            Path(record).mkdir(parents=True, exist_ok=True)
            run = run_tests if what == "tests" else run_scripts
            return run(_part(system, int(part), int(parts)), Path(record).resolve())
        case ["random", system, part, parts]:
            return run_random(system, int(part), int(parts))
        case ["check", records, *systems] if systems:
            systems = {name: int(n) for name, n in (s.split(":") for s in systems)}
            bad = check(Path(records), systems)
            for system, parts in systems.items():
                gone = skipped(Path(records), system, parts)
                print(f"{system}: {sum(map(len, gone.values()))} skipped, so not tested there")
                for t in (t for tests in gone.values() for t in tests):
                    print(f"    {t}")
            print("\n".join(bad) or f"every test of a plain run ran or was skipped as agreed on {' and '.join(systems)}")
            return 1 if bad else 0
        case ["times", records]:
            TIMES.write_text(json.dumps(times(Path(records)), indent=1) + "\n", encoding="utf-8")
            return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
