"""Mutation testing: change one small thing in a module and see whether its tests notice.

    python tests/quality/mutation.py kicad_mcp/bus_checks.py bus_checks          the tests in test_bus_checks.py
    python tests/quality/mutation.py kicad_mcp/sexpr.py part_round_trip sch_neat --lines 10-60 --max 100
    python tests/quality/mutation.py kicad_mcp/fab.py fab_ --changed main        lines changed since main
    python tests/quality/mutation.py kicad_mcp/fab.py fab_ --changed main --lines-only   just which no test runs

Each mutant is one edit: < for >= (and, on its own, for <=), and for or, + for -, * for /, min for max,
a number one more (a decimal 10% more), True for False, `return x` for `return None`, `not x` for x. The
tests that run its line are run against it, fastest first; one that fails kills it. A survivor is a line
whose behaviour could change with no test saying so, or an edit that changes nothing: reading the line
tells which, so the report is advice and always exits 0. A line no test runs is listed instead of mutated.

After ErChoi-com/DiscordBot's scripts/quality/mutation.py and changed_coverage.py (MIT). Importing KiCad
takes seconds, so nothing is copied or imported again: the changed function's code is swapped in the
running program, each mutant in its own process (a fork, or a new interpreter on Windows). What it can't
see: tests that run the module in a program of their own (kicad-cli, a script started by subprocess).
"""
from __future__ import annotations

import __future__
import argparse
import ast
import gc
import importlib.util
import inspect
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import traceback
import types
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
ROOT = TESTS.parent
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
SYMBOL = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=", ast.In: "in",
          ast.NotIn: "not in", ast.Is: "is", ast.IsNot: "is not", ast.Add: "+", ast.Sub: "-", ast.Mult: "*",
          ast.Div: "/", ast.FloorDiv: "//", ast.And: "and", ast.Or: "or"}
NEGATED = {ast.Lt: ast.GtE, ast.LtE: ast.Gt, ast.Gt: ast.LtE, ast.GtE: ast.Lt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
           ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
EDGE = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt}
BINARY = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult, ast.FloorDiv: ast.Mult}


@dataclass(frozen=True)
class Mutant:
    index: int          # position of the node in ast.walk order, the same on every parse
    slot: int           # which operator of a comparison
    edge: bool          # < to <= rather than < to >=
    line: int
    change: str         # "< -> <="


# -------------------------------------------------------------------- the edits

def _not_behaviour(tree: ast.AST) -> set[int]:
    """ids of nodes left alone: annotations, docstrings, format specs, error messages, round()'s digits, and
    `if __name__ == "__main__":`, which turned round would run the script with this tool's arguments."""
    skip: set[int] = set()
    for n in ast.walk(tree):
        leave = []
        if isinstance(n, (ast.arg, ast.AnnAssign)):
            leave = [n.annotation]
        elif isinstance(n, ast.FormattedValue):
            leave = [n.format_spec]
        elif isinstance(n, ast.Raise):
            leave = [n.exc]
        elif isinstance(n, ast.Assert):
            leave = [n.msg]
        elif isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and getattr(n.test.left, "id", "") == "__name__":
            leave = [n]
        elif isinstance(n, ast.Call) and getattr(n.func, "id", "") == "round":
            leave = n.args[1:]
        elif isinstance(n, (ast.Module, ast.ClassDef, *DEFS)) and n.body and isinstance(n.body[0], ast.Expr):
            leave = [n.body[0], getattr(n, "returns", None)]
        skip |= {id(x) for top in leave if top is not None for x in ast.walk(top)}
    return skip


def mutants(source: str, lines: set[int] | None = None) -> Iterator[Mutant]:
    """Every mutant of `source`, on `lines` only when given."""
    tree = ast.parse(source)
    skip = _not_behaviour(tree)
    for i, n in enumerate(ast.walk(tree)):
        line = getattr(n, "lineno", None)
        if line is None or id(n) in skip or (lines is not None and line not in lines):
            continue
        if isinstance(n, ast.Compare):
            for slot, op in enumerate(n.ops):
                for table in (NEGATED, EDGE):
                    if type(op) in table:
                        yield Mutant(i, slot, table is EDGE, line, f"{SYMBOL[type(op)]} -> {SYMBOL[table[type(op)]]}")
        elif isinstance(n, (ast.BinOp, ast.AugAssign)) and type(n.op) in BINARY:
            if not isinstance(getattr(n, "left", None), (ast.JoinedStr, ast.List)) and not (
                    isinstance(getattr(n, "left", None), ast.Constant) and isinstance(n.left.value, str)):
                yield Mutant(i, 0, False, line, f"{SYMBOL[type(n.op)]} -> {SYMBOL[BINARY[type(n.op)]]}")
        elif isinstance(n, ast.BoolOp):
            yield Mutant(i, 0, False, line, "and -> or" if isinstance(n.op, ast.And) else "or -> and")
        elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            yield Mutant(i, 0, False, line, "not x -> x")
        elif isinstance(n, ast.Name) and n.id in ("min", "max"):
            yield Mutant(i, 0, False, line, "min -> max" if n.id == "min" else "max -> min")
        elif isinstance(n, ast.Constant) and type(n.value) in (bool, int, float):
            yield Mutant(i, 0, False, line, f"{n.value} -> {_other(n.value)}")
        elif isinstance(n, ast.Return) and n.value is not None and not (
                isinstance(n.value, ast.Constant) and n.value.value is None):
            yield Mutant(i, 0, False, line, "return x -> return None")


def _other(v):
    return not v if type(v) is bool else v + 1 if type(v) is int else float(f"{v * 1.1:.12g}") or 0.1


def apply(source: str, m: Mutant) -> ast.Module:
    """The parsed source with one mutant applied; line numbers stay as they were."""
    tree = ast.parse(source)
    nodes = list(ast.walk(tree))
    n = nodes[m.index]
    if isinstance(n, ast.Compare):
        n.ops[m.slot] = (EDGE if m.edge else NEGATED)[type(n.ops[m.slot])]()
    elif isinstance(n, (ast.BinOp, ast.AugAssign)):
        n.op = BINARY[type(n.op)]()
    elif isinstance(n, ast.BoolOp):
        n.op = ast.Or() if isinstance(n.op, ast.And) else ast.And()
    elif isinstance(n, ast.Name):
        n.id = "max" if n.id == "min" else "min"
    elif isinstance(n, ast.Constant):
        n.value = _other(n.value)
    elif isinstance(n, ast.Return):
        n.value = ast.copy_location(ast.Constant(None), n)
    else:                                                       # not x: x takes its place
        for parent in nodes:
            for name, value in ast.iter_fields(parent):
                if value is n:
                    setattr(parent, name, n.operand)
                elif isinstance(value, list):
                    value[:] = [n.operand if v is n else v for v in value]
    return tree


def install(tree: ast.Module, target: Path, line: int) -> None:
    """Put the top-level statement of `tree` that holds `line` into the running program: a function's code
    and defaults go into the live function (so `from x import f` elsewhere sees them), a constant into every
    module that imported it. A test that loads the file again gets the changed file."""
    top = next(n for n in tree.body if min([n.lineno, *(d.lineno for d in getattr(n, "decorator_list", ()))]) <= line <= n.end_lineno)
    flags = __future__.annotations.compiler_flag if any(
        isinstance(n, ast.ImportFrom) and n.module == "__future__" for n in tree.body) else 0
    whole = compile(tree, str(target), "exec", flags, True)
    _reload_as(target, whole)
    if isinstance(top, (*DEFS, ast.ClassDef)):
        top.decorator_list = []
    code = compile(ast.Module([top], []), str(target), "exec", flags, True)
    live = [f for f in gc.get_objects() if isinstance(f, types.FunctionType) and _same_file(f.__code__.co_filename, target)]
    for mod in [m for m in list(sys.modules.values()) if _same_file(getattr(m, "__file__", None) or "", target)]:
        space = dict(vars(mod)) if isinstance(top, (*DEFS, ast.ClassDef)) else vars(mod)
        old = dict(vars(mod))
        exec(code, space)
        if isinstance(top, DEFS):
            new = {top.name: space[top.name]}
        elif isinstance(top, ast.ClassDef):
            new = {f.__qualname__: f for v in vars(space[top.name]).values()
                   for f in (inspect.unwrap(getattr(v, "fget", None) or getattr(v, "__func__", v)),) if isinstance(f, types.FunctionType)}
            for k, v in vars(space[top.name]).items():
                if type(v) in (bool, int, float, str, tuple):
                    setattr(old[top.name], k, v)
        else:
            for k in {k for k in space if k in old and space[k] is not old[k]}:
                for other in list(sys.modules.values()):
                    if other is not mod and vars(other).get(k) is old[k]:
                        setattr(other, k, space[k])
            continue
        for f in live:
            if f.__qualname__ in new:
                g = new[f.__qualname__]
                f.__code__, f.__defaults__, f.__kwdefaults__ = g.__code__, g.__defaults__, g.__kwdefaults__


def _same_file(a: str, target: Path) -> bool:
    return a == str(target) or a.endswith(target.name) and os.path.realpath(a) == str(target)


def _reload_as(target: Path, code) -> None:
    import runpy
    from importlib.machinery import SourceFileLoader
    load, run = SourceFileLoader.get_code, runpy._get_code_from_file
    SourceFileLoader.get_code = lambda self, name: code if _same_file(self.path, target) else load(self, name)
    runpy._get_code_from_file = lambda name, *a: code if _same_file(str(name), target) else run(name, *a)


# -------------------------------------------------------------------- the tests

def _load(words: list[str], root: Path) -> tuple[dict[str, Callable], Callable]:
    """{'test_x::test_a': function} from root/tests/test_*.py whose name contains one of `words`, and run_one."""
    sys.path[:0] = [str(root / "tests"), str(root)]
    if root == ROOT:
        import conftest
        import run_tests
        conftest._repo_files = set              # reading the whole folder twice per test is most of a quick test
        run_one = run_tests.run_one
    else:                                       # the planted repo of test_quality_mutation.py
        def run_one(fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                return False, str(e) or type(e).__name__
            return True, ""
    out = {}
    for p in sorted((root / "tests").glob("test_*.py")):
        if any(w in p.stem for w in words):
            spec = importlib.util.spec_from_file_location(p.stem, p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            out.update({f"{p.stem}::{n}": f for n, f in inspect.getmembers(mod, inspect.isfunction)
                        if n.startswith("test_") and f.__module__ == mod.__name__})
    return out, run_one


def _traced(target: Path, run: Callable[[], object]) -> tuple[object, set[int]]:
    """run(), and the lines of target it ran in this thread and those it started."""
    import threading
    lines: set[int] = set()

    def on_line(frame, event, _arg):
        if event == "line":
            lines.add(frame.f_lineno)
        return on_line

    def on_call(frame, _event, _arg):
        if not _same_file(frame.f_code.co_filename, target):
            return None
        lines.add(frame.f_lineno)
        return on_line

    old = sys.gettrace()
    sys.settrace(on_call)
    threading.settrace(on_call)
    try:
        return run(), lines
    finally:
        sys.settrace(old)
        threading.settrace(None)


def _child(job: Callable[[], object], argv: list[str], timeout: float, quiet: bool = True) -> tuple[object, bool]:
    """job()'s JSON answer from a process of its own, and whether it was stopped at the timeout. Without
    fork, argv is what makes a new interpreter do the same job."""
    with tempfile.TemporaryDirectory(prefix="mutation-") as d:
        out = Path(d) / "out.json"
        if not hasattr(os, "fork"):
            try:
                subprocess.run([sys.executable, __file__, *argv, "--answer", str(out)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL if quiet else None, timeout=timeout)
            except subprocess.TimeoutExpired:
                return None, True
            return (json.loads(out.read_text()) if out.exists() else None), False
        pid = os.fork()
        if pid == 0:
            try:
                os.setsid()
                null = os.open(os.devnull, os.O_RDWR)
                for fd in (0, 1, 2) if quiet else (0, 1):
                    os.dup2(null, fd)
                os.environ["TMPDIR"] = tempfile.tempdir = d      # what a killed test leaves goes with it
                out.write_text(json.dumps(job()))
            except BaseException:  # noqa: BLE001  (a killed mutant; for the baseline, say why)
                traceback.print_exc()
            finally:
                os._exit(0)
        end = time.monotonic() + timeout
        while os.waitpid(pid, os.WNOHANG)[0] == 0:
            if time.monotonic() > end:
                os.killpg(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
                return None, True
            time.sleep(0.01)
        return (json.loads(out.read_text()) if out.exists() else None), False


# -------------------------------------------------------------------- the run

@dataclass
class Report:
    target: str
    results: list[tuple[Mutant, str]] = field(default_factory=list)      # killed | survived | timeout
    untested: list[int] = field(default_factory=list)                    # wanted lines no test runs
    left_out: int = 0

    def count(self, outcome: str) -> int:
        return sum(o == outcome for _, o in self.results)

    def render(self, source: str) -> str:
        text = source.splitlines()
        out = [f"{self.target}: {len(self.results)} mutants, {self.count('killed') + self.count('timeout')} killed, "
               f"{self.count('survived')} survived" + (f", {self.left_out} left out (--max)" if self.left_out else "")]
        out += [f"  survived  {self.target}:{m.line}  {m.change:<22} {text[m.line - 1].strip()[:90]}"
                for m, o in self.results if o == "survived"]
        if self.untested:
            out.append(f"  no test runs {len(self.untested)} line(s): {ranges(self.untested)}")
        return "\n".join(out)


def ranges(lines: list[int]) -> str:
    """[3, 4, 5, 9] -> '3-5, 9'."""
    spans: list[list[int]] = []
    for n in lines:
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def function_lines(source: str) -> set[int]:
    """The lines inside functions that hold code: those a test can be asked to run."""
    found: set[int] = set()
    todo = [compile(source, "<target>", "exec")]
    while todo:
        code = todo.pop()
        if code.co_flags & inspect.CO_OPTIMIZED:
            found |= {ln for _, _, ln in code.co_lines() if ln and ln != code.co_firstlineno}
        todo += [c for c in code.co_consts if isinstance(c, types.CodeType)]
    return found


def changed_lines(root: Path, target: Path, since: str) -> set[int]:
    """Lines of target that differ from commit `since`; all of them when git has no such file there."""
    git = ["git", "-C", str(root)]
    rel = target.relative_to(root).as_posix()
    if subprocess.run([*git, "cat-file", "-e", f"{since}:{rel}"], capture_output=True).returncode:
        return set(range(1, len(target.read_text(encoding="utf-8").splitlines()) + 1))
    diff = subprocess.run([*git, "diff", "--unified=0", "--no-color", since, "--", rel], capture_output=True,
                          text=True, encoding="utf-8", check=True).stdout
    return {int(a) + i for a, n in re.findall(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff, re.M) for i in range(int(n or 1))}


class BaselineFailed(RuntimeError):
    """The tests fail before anything is changed, so no mutant can be judged."""


def run(target: Path, words: list[str], *, root: Path = ROOT, lines: set[int] | None = None, most: int = 10 ** 6,
        lines_only: bool = False, grace: float = 20, say: Callable[[str], None] = lambda s: None, part: str = "") -> Report | object:
    """Mutate target's `lines` (default all) against the test files matching words. `part` is the work of
    one process, on systems without fork: 'baseline' or a mutant's place in the list."""
    target, words = target.resolve(), list(words)
    source = target.read_text(encoding="utf-8")
    tests, run_one = _load(words, root)
    report = Report(target.relative_to(root).as_posix())
    argv = [str(target), *words]

    def baseline():
        got = {}
        for name, fn in tests.items():
            t = time.monotonic()
            (ok, why), ran = _traced(target, lambda: run_one(fn))
            got[name] = [ok, why[-1500:], sorted(ran), time.monotonic() - t]
        return got

    base = json.loads(Path(os.environ["MUTATION_BASE"]).read_text()) if part and part != "baseline" else None
    if part == "baseline":
        return baseline()
    if base is None:
        base, _ = _child(baseline, [*argv, "--part", "baseline"], 3600, quiet=False)
        if not base:
            raise BaselineFailed("no test ran" if base == {} else "the test process died")
        if bad := [f"{n}: {r[1]}" for n, r in base.items() if r[0] is False]:
            raise BaselineFailed("\n".join(bad))
        base = {n: r for n, r in base.items() if r[0]}            # a skipped test judges nothing
    code, ran = function_lines(source), {ln for r in base.values() for ln in r[2]}
    wanted = code if lines is None else code & lines
    report.untested = sorted(wanted - ran)
    say(f"{len(base)} tests in {sum(r[3] for r in base.values()):.0f} s; {len(wanted & ran)} of {len(wanted)} lines run")
    if lines_only:
        return report
    chosen = [m for m in mutants(source, lines) if m.line in ran or m.line not in code]
    report.left_out = max(0, len(chosen) - most)
    chosen = chosen[:most]

    def judge(m: Mutant) -> str:
        install(apply(source, m), target, m.line)
        for name in sorted((n for n, r in base.items() if m.line in r[2] or m.line not in code), key=lambda n: base[n][3]):
            if run_one(tests[name])[0] is False:
                return "killed"
        return "survived"

    if part:
        return judge(chosen[int(part)])
    if not hasattr(os, "fork"):
        fd, os.environ["MUTATION_BASE"] = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(base, f)
        argv += ["--lines", ",".join(map(str, sorted(lines)))] if lines else []
    dead: set[tuple[int, int]] = set()
    for i, m in enumerate(chosen):
        if m.edge and (m.index, m.slot) in dead:                  # the comparison already goes unnoticed
            continue
        took = sum(r[3] for r in base.values() if m.line in r[2] or m.line not in code)
        got, late = _child(lambda: judge(m), [*argv, "--part", str(i)], took * 5 + grace)
        outcome = "timeout" if late else got or "killed"          # no answer: the change broke the program
        report.results.append((m, outcome))
        if outcome == "survived":
            dead.add((m.index, m.slot))
            say(f"  [{i + 1}/{len(chosen)}] {report.target}:{m.line} {m.change}  {source.splitlines()[m.line - 1].strip()[:90]}")
    return report


def _line_set(text: str) -> set[int]:
    """'81,303-311' -> {81, 303, ..., 311}."""
    return {n for part in text.split(",") for a, _, b in [part.partition("-")] for n in range(int(a), int(b or a) + 1)}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", type=Path)
    ap.add_argument("tests", nargs="+", help="parts of the test files' names, as tests/run_tests.py takes them")
    ap.add_argument("--lines", type=_line_set)
    ap.add_argument("--changed", metavar="COMMIT", help="only lines changed since this commit")
    ap.add_argument("--lines-only", action="store_true", help="say which of the lines no test runs; mutate nothing")
    ap.add_argument("--max", type=int, default=10 ** 6)
    ap.add_argument("--part", default="", help=argparse.SUPPRESS)
    ap.add_argument("--answer", type=Path, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    lines = a.lines
    if a.changed:
        lines = changed_lines(ROOT, a.target.resolve(), a.changed) & (lines or set(range(10 ** 6)))
    try:
        got = run(a.target, a.tests, lines=lines, most=a.max, lines_only=a.lines_only, part=a.part,
                  say=lambda s: print(s, flush=True))
    except BaselineFailed as e:
        print("the tests fail with nothing changed:", e, sep="\n")
        return 2
    if a.part:
        a.answer.write_text(json.dumps(got))
        return 0
    print(got.render(a.target.read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
