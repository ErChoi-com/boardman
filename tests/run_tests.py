"""Run tests/test_*.py without pytest: discovers test_* functions, injects conftest fixtures by
argument name (yield fixtures included), treats ResourceWarning as an error (as DiscordBot's
pytest.ini does), and prints one line per test. A test that raises unittest.SkipTest (pytest reads it as a
skip too) is reported SKIP with its reason, not as a pass.

    .venv/Scripts/python.exe tests/run_tests.py                 all tests
    .venv/Scripts/python.exe tests/run_tests.py fab_cpl -k rot  files matching 'fab_cpl', tests matching 'rot'

With pytest installed, `pytest tests` runs the same files.
"""
from __future__ import annotations

import gc
import importlib.util
import inspect
import os
import subprocess
import sys
import time
import traceback
import unittest
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import conftest  # noqa: E402

FIXTURES = {n: f for n, (f, _) in conftest.FIXTURES.items()}
AUTOUSE = [n for n, (_, auto) in conftest.FIXTURES.items() if auto]


def _resolve(name, cache, teardown, stack=()):
    if name in cache:
        return cache[name]
    if name not in FIXTURES:
        raise LookupError(f"unknown fixture {name!r}")
    if name in stack:
        raise LookupError(f"fixture cycle {stack + (name,)}")
    fn = FIXTURES[name]
    args = {a: _resolve(a, cache, teardown, stack + (name,)) for a in inspect.signature(fn).parameters}
    out = fn(**args)
    if inspect.isgenerator(out):
        gen = out
        out = next(gen)
        teardown.append(gen)
    cache[name] = out
    return out


def run_one(fn) -> tuple[bool | None, str]:
    """(True, "") passed, (False, traceback) failed, (None, reason) skipped."""
    cache, teardown = {}, []
    ok, msg = True, ""
    unraisable, hook = [], sys.unraisablehook
    # a ResourceWarning raised in __del__ (a file or subprocess left to the garbage collector)
    # never reaches the warnings filter: it goes to sys.unraisablehook, so catch it there too
    sys.unraisablehook = unraisable.append
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", ResourceWarning)
            try:
                for a in AUTOUSE:
                    _resolve(a, cache, teardown)
                args = {a: _resolve(a, cache, teardown) for a in inspect.signature(fn).parameters}
                for params in getattr(fn, "_cases", [None]):  # @cases(...) from the template
                    fn(**args, **(params or {}))
            except unittest.SkipTest as e:
                ok, msg = None, str(e)
            except Exception:
                ok, msg = False, traceback.format_exc(limit=6)
            for gen in reversed(teardown):
                try:
                    next(gen)
                except StopIteration:
                    pass
                except Exception:
                    ok, msg = False, msg + traceback.format_exc(limit=4)
            # collect here, failed or not, so a leak is blamed on this test and not a later one
            gc.collect()
    finally:
        sys.unraisablehook = hook
    if unraisable:
        ok, msg = False, msg + "".join(f"unraisable in {u.object!r}: {u.exc_type.__name__}: {u.exc_value}\n"
                                       for u in unraisable)
    return ok, msg


def main(argv):
    k = None
    if "-k" in argv:
        i = argv.index("-k")
        k = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    files = sorted(p for p in HERE.glob("test_*.py") if not argv or any(a in p.stem for a in argv))
    failed, skipped, total, t0 = [], [], 0, time.time()
    for f in files:
        spec = importlib.util.spec_from_file_location(f.stem, f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for name, fn in inspect.getmembers(mod, inspect.isfunction):
            if not name.startswith("test_") or fn.__module__ != mod.__name__ or (k and k not in name):
                continue
            total += 1
            t = time.time()
            ok, msg = run_one(fn)
            if ok is None:
                skipped.append(f"{f.stem}::{name}")
                print(f"SKIP  {f.stem}::{name}  ({msg})")
                continue
            print(f"{'PASS' if ok else 'FAIL'}  {f.stem}::{name}  ({time.time() - t:.1f}s)")
            if not ok:
                failed.append(f"{f.stem}::{name}")
                print("      " + msg.replace("\n", "\n      "))
    # the older whole-flow scripts (<name>_test.py): each runs on its own and passes by exiting 0
    scripts = sorted(p for p in HERE.glob("*_test.py") if p.stem != "TEMPLATE_test"
                     and (not argv or any(a in p.stem for a in argv)) and (not k or k in p.stem))
    for f in scripts:
        total += 1
        t = time.time()
        env = dict(os.environ, PYTHONHASHSEED="0")
        r = subprocess.run([sys.executable, str(f)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, cwd=str(HERE.parent))
        ok = r.returncode == 0
        print(f"{'PASS' if ok else 'FAIL'}  {f.stem}  ({time.time() - t:.1f}s)")
        if not ok:
            failed.append(f.stem)
            out = (r.stdout + r.stderr).splitlines()
            tail = [ln for ln in out if "FAIL" in ln or "Error" in ln][-12:] or out[-12:]
            print("      " + "\n      ".join(tail))
    print(f"\n{total - len(failed) - len(skipped)}/{total} passed" + (f", {len(skipped)} skipped" if skipped else "")
          + f" in {time.time() - t0:.0f}s")
    if not total:
        print("RESULT: NO TESTS matched", argv, "-k", k)
        return 1
    print("RESULT:", "PASS" if not failed else f"{len(failed)} FAILURES: {failed}")
    return 1 if failed or not total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
