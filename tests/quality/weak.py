"""Tests that can't fail, found in their source.

    python tests/quality/weak.py [tests/test_x.py ...]

    no check          a test that reaches no assert, raise, pytest.raises or property template
    constant          an assert whose value is known without running anything: assert True, (x, "msg"), x or True
    same twice        both sides of a comparison, or a template's function and its reference, are the same code
    swallowed         an assert inside a try whose except catches AssertionError and carries on
    always skipped    a SkipTest or pytest.skip that no condition guards
    pytest.skip       run_tests.py stops at it (it is no Exception); raise unittest.SkipTest works in both
    any error passes  never_crashes(allowed=(Exception,)), pytest.raises(Exception) that looks at nothing, and
                      `except Exception: pass` around a call that must be refused: a TypeError from a
                      renamed argument passes too
    verdict ignored   a property's check that returns something other than True or False: only False
                      fails, so `return out.get("ok")` passes on None, 0 and []

It reads one file at a time and only what is written there; quality/mutation.py is what shows that a
test which looks right doesn't notice a mistake.
"""
from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from pathlib import Path

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
TEMPLATES = {"idempotent", "idempotent_in_place", "round_trip", "bounded", "monotonic", "order_independent",
             "deterministic", "postcondition", "catches", "nothing_lost", "check_nothing_lost", "in_order",
             "check_in_order", "metamorphic", "undoes", "matches_reference", "never_crashes", "stateful", "for_all",
             "behaves_like_set", "behaves_like_map", "behaves_like_queue", "behaves_like_counter", "raises",
             "assert_allclose", "assert_array_equal"}
# template -> where its check is, as (position, keyword)
CHECKS = {"for_all": (1, "check"), "postcondition": (2, "holds"), "catches": (0, "check")}
CATCH_ALL = {"Exception", "BaseException", "AssertionError"}
YES_NO = {"all", "any", "bool", "isinstance", "issubclass", "hasattr", "callable", "startswith", "endswith", "exists",
          "is_file", "is_dir", "isclose", "isfinite", "issubset", "issuperset", "isdisjoint", "is_integer", "isdigit"}


def _name(f: ast.expr) -> str:
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")


def _constant(e: ast.expr) -> bool:
    """Whether e has the same truth value on every run."""
    if isinstance(e, ast.Constant):
        return True
    if isinstance(e, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
        return bool(getattr(e, "elts", None) or getattr(e, "keys", None)) or isinstance(e, ast.Tuple)
    if isinstance(e, ast.UnaryOp):
        return _constant(e.operand)
    if isinstance(e, ast.BoolOp):       # `x or True`, `x and False`: one constant decides
        ends = isinstance(e.op, ast.Or)
        return all(map(_constant, e.values)) or any(isinstance(v, ast.Constant) and bool(v.value) == ends for v in e.values)
    if isinstance(e, ast.Compare):
        return all(isinstance(v, ast.Constant) for v in (e.left, *e.comparators))
    return False


def _same(a: ast.expr, b: ast.expr) -> bool:
    return ast.dump(a) == ast.dump(b) and not isinstance(a, ast.Constant)


def _catches_assert(h: ast.ExceptHandler) -> bool:
    kinds = h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]
    return h.type is None or any(_name(k) in CATCH_ALL for k in kinds)


def _walk(nodes, into_defs: bool = True) -> Iterator[ast.AST]:
    todo = list(nodes)
    while todo:
        n = todo.pop()
        yield n
        if into_defs or not isinstance(n, (*DEFS, ast.Lambda)):
            todo += ast.iter_child_nodes(n)


def _boolean(e: ast.expr | None, defs: dict[str, ast.AST]) -> bool:
    """Whether a check's return value is a yes/no (or nothing), so that a wrong answer reads as False."""
    if e is None or isinstance(e, ast.Constant) and e.value in (None, True, False):
        return True
    if isinstance(e, ast.BoolOp):       # `seen.append(x) or a == b`: append gives None, so a == b decides
        raises = isinstance(e.op, ast.Or) and isinstance(e.values[-1], ast.Call) and _name(e.values[-1].func) == "throw"
        return raises or all(_boolean(v, defs) or isinstance(v, ast.Call) and _name(v.func) in ("append", "add")
                             for v in e.values)
    if isinstance(e, ast.IfExp):
        return _boolean(e.body, defs) and _boolean(e.orelse, defs)
    if isinstance(e, ast.Call):
        name = _name(e.func)
        if name in YES_NO or name in TEMPLATES or name in ("throw", "bool_"):
            return True
        return name in defs and (_checks([defs[name]], defs) or all(
            _boolean(r.value, defs) for r in _walk(defs[name].body, into_defs=False) if isinstance(r, ast.Return)))
    return ast.unparse(e).startswith("np.") or isinstance(e, ast.Compare) or isinstance(e, ast.UnaryOp) and isinstance(e.op, ast.Not)


def _checks(nodes, defs: dict[str, ast.AST], seen: frozenset = frozenset()) -> bool:
    """Whether running these nodes can raise a failure: here, or in a function of the file they use."""
    names = set()
    for n in _walk(nodes):
        if isinstance(n, (ast.Assert, ast.Raise)) or isinstance(n, ast.Call) and _name(n.func) in TEMPLATES:
            return True
        if isinstance(n, ast.Name) and n.id in defs and n.id not in seen:
            names.add(n.id)
        elif isinstance(n, ast.Attribute) and n.attr in defs and n.attr not in seen:
            names.add(n.attr)
    return any(_checks([defs[k]], defs, seen | names) for k in names)


def findings(source: str) -> list[tuple[int, str]]:
    """(line, what is wrong) for one test file."""
    tree = ast.parse(source)
    defs = {n.name: n for n in ast.walk(tree) if isinstance(n, (*DEFS, ast.ClassDef))}
    imported = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                and not (n.module or "").startswith("kicad_mcp") for a in n.names}
    out: set[tuple[int, str]] = set()
    for n in ast.walk(tree):
        if isinstance(n, DEFS) and n.name.startswith("test"):
            helpers = {_name(c.func) for c in _walk(n.body) if isinstance(c, ast.Call)} & imported
            if not _checks(n.body, defs) and not helpers:
                out.add((n.lineno, f"no check: {n.name}"))
            for s in _walk(n.body[:1] if not isinstance(n.body[0], ast.Expr) else n.body[:2], into_defs=False):
                call = s.exc if isinstance(s, ast.Raise) else s
                if isinstance(call, ast.Call) and _name(call.func) in ("SkipTest", "skip") and s in _top(n):
                    out.add((n.lineno, f"always skipped: {n.name}"))
            for d in n.decorator_list:
                if _name(getattr(d, "func", d)) == "skip" or isinstance(d, ast.Call) and _name(d.func) in ("skipif", "skipIf") \
                        and d.args and _constant(d.args[0]):
                    out.add((n.lineno, f"always skipped: {n.name}"))
        elif isinstance(n, ast.Assert):
            if _constant(n.test) and not (isinstance(n.test, ast.Constant) and not n.test.value):
                out.add((n.lineno, "constant: " + ast.unparse(n.test)[:80]))
            for c in ast.walk(n.test):
                if isinstance(c, ast.Compare) and any(_same(a, b) for a, b in zip([c.left, *c.comparators], c.comparators)):
                    out.add((n.lineno, "same twice: " + ast.unparse(c)[:80]))
        elif isinstance(n, ast.Try):
            inside = next((a for a in _walk(n.body, into_defs=False) if isinstance(a, ast.Assert)), None)
            for h in n.handlers:
                if _catches_assert(h) and all(isinstance(x, (ast.Pass, ast.Continue)) for x in h.body) and not inside \
                        and any(_name(k) != "AssertionError" for k in ([h.type] if h.type else [ast.Name("bare")])):
                    out.add((h.lineno, "any error passes: except " + (ast.unparse(h.type) if h.type else "") + ": pass"))
                if _catches_assert(h):
                    if inside and not any(isinstance(x, (ast.Raise, ast.Assert, ast.Return, ast.Call, ast.Assign, ast.AugAssign))
                                          for x in _walk(h.body)):
                        out.add((inside.lineno, "swallowed by the except at line " + str(h.lineno)))
                    break
        elif isinstance(n, ast.With):
            for i in n.items:
                if i.optional_vars is None and isinstance(i.context_expr, ast.Call):
                    out |= {(n.lineno, w) for w in _raises_any(i.context_expr)}
        elif isinstance(n, ast.Call):
            out |= {(n.lineno, what) for what in _call(n, defs)}
    return sorted(out)


def _top(fn) -> list[ast.AST]:
    """fn's own statements and the calls they consist of: what runs whenever fn does."""
    return [x for s in fn.body for x in ((s, s.value) if isinstance(s, ast.Expr) else (s,))]


def _any_error(allowed: ast.expr | None) -> bool:
    return any(_name(e) in ("Exception", "BaseException") for e in getattr(allowed, "elts", [allowed]))


def _raises_any(n: ast.Call) -> Iterator[str]:
    if _name(n.func) == "raises" and n.args and _any_error(n.args[0]) and not n.keywords:
        yield "any error passes: " + ast.unparse(n)[:80]


def _call(n: ast.Call, defs: dict[str, ast.AST]) -> Iterator[str]:
    name, kw = _name(n.func), {k.arg: k.value for k in n.keywords}
    if name == "matches_reference" and len(n.args) > 1 and _same(n.args[0], n.args[1]):
        yield "same twice: " + ast.unparse(n.args[0])[:80]
    if name == "skip" and ast.unparse(n.func) == "pytest.skip":
        yield "pytest.skip: raise unittest.SkipTest"
    if name == "never_crashes" and _any_error(kw.get("allowed")):
        yield "any error passes: " + ast.unparse(n)[:80]
    if name in CHECKS:
        pos, key = CHECKS[name]
        check = n.args[pos] if len(n.args) > pos else kw.get(key)
        fn = defs.get(check.id) if isinstance(check, ast.Name) else check
        if isinstance(fn, ast.Lambda) and not _boolean(fn.body, defs):
            yield "verdict ignored: " + ast.unparse(fn.body)[:80]
        elif isinstance(fn, DEFS):
            for r in _walk(fn.body, into_defs=False):
                if isinstance(r, ast.Return) and not _boolean(r.value, defs) and not _checks(fn.body, defs):
                    yield f"verdict ignored: {fn.name} returns {ast.unparse(r.value)[:60]}"


def main(argv: list[str]) -> int:
    tests = Path(__file__).resolve().parents[1]
    files = [Path(a) for a in argv] or sorted({*tests.glob("test_*.py"), *tests.glob("*_test.py")} - {tests / "TEMPLATE_test.py"})
    for p in files:
        for line, what in findings(p.read_text(encoding="utf-8-sig")):
            print(f"{p.name}:{line}  {what}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
