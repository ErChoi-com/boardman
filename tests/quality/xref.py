"""Cross-reference of tests and code: which test calls which tool, read from the source alone (no KiCad).

    python tests/quality/xref.py                 counts, what has no test, names that don't exist
    python tests/quality/xref.py --tests NAME    the tests that call one tool or function

Targets are every @mcp.tool in kicad_mcp/ and every public function of the firmware modules
(FIRMWARE) and of modelgen/{gen,svdx,fw}. A test covers a target when code it runs, helpers in tests/
included, does one of:

    calls it, or hands it on          M.add_via(...), P.idempotent(M.fill_zones, gen), getattr(M, "add_via")
    calls it through the server       call_tool("add_via", {...}), call_family("add", via={...}), or any
                                      local wrapper around those: call("add_via", board_path=...)
    lists it as a batch op            sch_apply(ops=[{"op": "place", ...}]), pcb_apply the same
    runs its script                   run_script("validate.py", ...) calls validate.main

A name in a docstring, a message or a comparison is not a call. getattr(M, f"add_{kind}") counts for each
add_* function whose kind the file spells out. What this can't see: whether a line runs (a skip, an
early return). A target reached only from inside other code is a gap, printed with the tested caller
that reaches it, if any.
"""
from __future__ import annotations

import ast
import re
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

FIRMWARE = ("firmware", "fw_props", "register_check", "register_draft", "renode_parts", "renode_stub", "cosim",
            "cosim_spice", "hid_report", "bench", "bench_web")
MODELGEN = ("gen", "svdx", "fw")     # modelgen/run holds one-off scripts of past runs
SINKS = {"call_tool": "tool", "get_tool": "tool", "call_family": "tool", "run_script": "script"}
SAME = {"modelgen.gen.stub": "kicad_mcp.renode_stub"}      # stub.py loads this file by path, as its own names
NOT_CALLS = {"signature", "getsource", "getdoc", "hasattr", "setattr", "isinstance", "callable", "patched"}
APPLY = {"sch_apply": "_OPS", "pcb_apply": "_PCB_OPS"}
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"), str(path))


def _is_tool(dec: ast.expr) -> bool:
    f = dec.func if isinstance(dec, ast.Call) else dec
    return ast.unparse(f) in ("mcp.tool", "_tool")        # _tool: simulate.py's name for it


def tool_defs(tree: ast.Module) -> list[tuple[str, str]]:
    """(tool name, function name) of each @mcp.tool() in a file; @mcp.tool(name="x") registers as x."""
    out = []
    for n in ast.walk(tree):
        if isinstance(n, DEFS) and (decs := [d for d in n.decorator_list if _is_tool(d)]):
            given = [_literal(k.value) for d in decs if isinstance(d, ast.Call) for k in d.keywords if k.arg == "name"]
            out.append((given[0] if given else n.name, n.name))
    return out


def _literal(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _bound(body: list[ast.stmt]) -> set[str]:
    """Every name a module body defines, those inside its if / try / with / for blocks too."""
    out, todo = set(), list(body)
    while todo:
        n = todo.pop()
        if isinstance(n, (*DEFS, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            out |= {(a.asname or a.name).split(".")[0] for a in n.names}
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.add(n.id)
        elif not isinstance(n, ast.Lambda):
            todo += ast.iter_child_nodes(n)
    return out


@dataclass
class Module:
    name: str                       # kicad_mcp.board, modelgen.gen.svdrepl, tests.test_board
    path: Path
    tree: ast.Module
    names: set[str]
    imports: dict[str, tuple] = field(default_factory=dict)   # local name -> (module,) or (module, object)
    gives: dict[str, tuple] = field(default_factory=dict)     # def _F(): from kicad_mcp import x; return x


class Repo:
    def __init__(self, root: Path):
        self.root = root
        self.modules: dict[str, Module] = {}
        self.packages = {"kicad_mcp", "tests"}
        for p in sorted((root / "kicad_mcp").glob("*.py")):
            self._add("kicad_mcp" if p.stem == "__init__" else f"kicad_mcp.{p.stem}", p)
        for d in MODELGEN:
            for p in sorted((root / "modelgen" / d).glob("*.py")):
                self._add(f"modelgen.{d}.{p.stem}", p)
        for p in sorted((root / "tests").glob("*.py")):
            if p.stem != "TEMPLATE_test":
                self._add(f"tests.{p.stem}", p)
        # tests import modelgen/gen and their own helpers by bare name, from a folder put on sys.path
        self.bare = {m.split(".")[-1]: SAME.get(m, m) for m in self.modules if m.startswith(("tests.", "modelgen.gen."))}
        for m in self.modules.values():
            m.imports = self.imports(m.tree.body, m)
            m.gives = {n.name: ref for n in m.tree.body if isinstance(n, DEFS) and isinstance(n.body[-1], ast.Return)
                       and (ref := self.resolve(n.body[-1].value, self.imports(n.body, m))) and len(ref) == 1}
        for m in self.modules.values():       # _D imported from another test file gives what it gives there
            m.gives.update({k: g for k, v in m.imports.items() if len(v) == 2 and v[0] in self.modules
                            and (g := self.modules[v[0]].gives.get(v[1]))})
            m.imports.update(self.aliases(m.tree.body, m, m.imports))
        self.tools: dict[str, tuple[str, str]] = {}           # tool name -> (module, function)
        for m in self.modules.values():
            if m.name.startswith("kicad_mcp"):
                self.tools.update({tool: (m.name, fn) for tool, fn in tool_defs(m.tree)})
        self.families = self._families()
        self.ops = self._ops()
        self.functions = {(m.name, n.name) for m in self.modules.values()
                          if m.name.startswith("modelgen.") or m.name in {f"kicad_mcp.{f}" for f in FIRMWARE}
                          for n in m.tree.body if isinstance(n, DEFS) and not n.name.startswith("_")}
        self.targets = self.functions | set(self.tools.values())

    def _add(self, name: str, path: Path) -> None:
        tree = _parse(path)
        self.modules[name] = Module(name, path, tree, _bound(tree.body))

    # ---------------------------------------------------------------- what names mean

    def imports(self, body, mod: Module) -> dict[str, tuple]:
        """Local name -> what it was imported as, for the imports among these statements (nested blocks
        included, nested functions not); only names from this repo."""
        out, todo = {}, list(body)
        while todo:
            n = todo.pop()
            if isinstance(n, ast.Import):
                for a in n.names:
                    full = self.bare.get(a.name, a.name)
                    if full in self.modules or full.split(".")[0] in self.packages:
                        out[a.asname or a.name.split(".")[0]] = (full,) if a.asname or "." not in a.name else (full.split(".")[0],)
            elif isinstance(n, ast.ImportFrom):
                base = n.module or ""
                if n.level:
                    base = ".".join(filter(None, [mod.name.split(".")[0], base]))
                base = self.bare.get(base, base)
                if base in self.modules or base in self.packages:
                    for a in n.names:
                        sub = f"{base}.{a.name}"
                        out[a.asname or a.name] = (sub,) if sub in self.modules else (base, a.name)
            elif not isinstance(n, (*DEFS, ast.ClassDef, ast.Lambda)):
                todo += ast.iter_child_nodes(n)
        return out

    def aliases(self, body, mod: Module, env: dict[str, tuple]) -> dict[str, tuple]:
        """M = sch_tidy and F = _F(): other names for an imported module."""
        out = {}
        for n in body:
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
                v = n.value
                if ref := mod.gives.get(getattr(v.func, "id", "")) if isinstance(v, ast.Call) else self.resolve(v, env):
                    if len(ref) == 1:
                        out[n.targets[0].id] = ref
        return out

    def follow(self, ref: tuple) -> tuple:
        """(module, name) -> where name is defined, through re-exports."""
        for _ in range(10):
            if len(ref) != 2 or ref[0] not in self.modules or ref[1] not in self.modules[ref[0]].imports:
                break
            m = self.modules[ref[0]]
            if any(isinstance(n, (*DEFS, ast.ClassDef)) and n.name == ref[1] for n in m.tree.body):
                break
            ref = m.imports[ref[1]]
        return ref

    def resolve(self, node: ast.expr, env: dict[str, tuple]) -> tuple | None:
        """What a Name or dotted name stands for: (module,), (module, object) or None."""
        if isinstance(node, ast.Name):
            return env.get(node.id)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.args:
            return env.get(node.func.id + "()")
        if isinstance(node, ast.Attribute) and (base := self.resolve(node.value, env)) and len(base) == 1:
            sub = f"{base[0]}.{node.attr}"
            return (sub,) if sub in self.modules else (base[0], node.attr)
        return None

    # ---------------------------------------------------------------- tables the server builds

    def _load_order(self, name: str, seen: list[str]) -> list[str]:
        """The modules importing `name` loads, in order (a module comes after those it imports)."""
        if name in seen or name not in self.modules:
            return seen
        at = len(seen)
        seen.append(name)
        todo = list(self.modules[name].tree.body)
        while todo:
            n = todo.pop(0)
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    for ref in self.imports([type(n)(**{**vars(n), "names": [a]})], self.modules[name]).values():
                        self._load_order(ref[0], seen)
            elif not isinstance(n, (*DEFS, ast.ClassDef)):
                todo = [*ast.iter_child_nodes(n), *todo]
        seen.append(seen.pop(at))
        return seen

    def _families(self) -> dict[str, dict[str, str]]:
        """families.py run as it stands, with the registry it needs replaced by the names of the tools
        registered by then: a module kicad_mcp/__init__.py imports after families.py is in no family."""
        m = self.modules.get("kicad_mcp.families")
        if m is None:
            return {}
        out: dict = {}
        body = [n for n in m.tree.body if not isinstance(n, ast.ImportFrom)]
        order = self._load_order("kicad_mcp", [])
        before = set(order[:order.index(m.name)]) if m.name in order else set()
        env = {"_ALL": {t for t, (mod, _) in self.tools.items() if mod in before}, "family": lambda name, doc, kinds: out.__setitem__(name, dict(kinds))}
        exec(compile(ast.Module(body, []), str(m.path), "exec"), env)
        return out

    def _ops(self) -> dict[str, dict[str, tuple]]:
        """{apply tool: {op name: (module, function)}} from batch.py's tables."""
        m = self.modules.get("kicad_mcp.batch")
        out: dict = {t: {} for t in APPLY}
        if m is None:
            return out
        for table, tool in {v: k for k, v in APPLY.items()}.items():
            for n in m.tree.body:
                names = [t.id for t in getattr(n, "targets", ()) if isinstance(t, ast.Name)]
                call = n.value if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) else None
                if call and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
                    names = [call.func.value.id]
                if table not in names:
                    continue
                for d in ast.walk(n):
                    if isinstance(d, ast.Dict):
                        for k, v in zip(d.keys, d.values):
                            if _literal(k) and isinstance(v, ast.Tuple) and (ref := self.resolve(v.elts[0], m.imports)):
                                out[tool][k.value] = self.follow(ref)
                    elif isinstance(d, ast.DictComp):
                        for e in getattr(d.generators[0].iter, "elts", ()):
                            if ref := self.resolve(e, m.imports):
                                out[tool][ref[1]] = self.follow(ref)
        for n in m.tree.body:
            if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_PCB_ALIASES":
                for short, name in ast.literal_eval(n.value).items():
                    if name in out["pcb_apply"]:
                        out["pcb_apply"][short] = out["pcb_apply"][name]
        return out


@dataclass
class Unit:
    """One top-level function or class of a file, or its module-level statements ('<module>')."""
    calls: set[tuple[str, str]] = field(default_factory=set)
    uses: set[tuple[str, str]] = field(default_factory=set)       # other units it runs
    unknown: list[tuple[int, str]] = field(default_factory=list)  # (line, name that doesn't exist)


class _Reader(ast.NodeVisitor):
    def __init__(self, repo: Repo, mod: Module, unit: Unit, own: set[str], wrappers: dict[str, tuple[str, int, str]]):
        self.repo, self.mod, self.unit, self.own, self.wrappers = repo, mod, unit, own, wrappers
        self.env = {**mod.imports, **{f"{k}()": v for k, v in mod.gives.items()}}
        self.literals: dict[str, set[str]] = {}      # loop variable -> the strings a literal table gives it
        self.apply: list[str] = []                   # the apply tools around this node
        self.ops: list[tuple[int, str]] = []         # ops listed outside an apply call
        self.applies: set[str] = set()

    # ---- names

    def _touch(self, node: ast.expr, ref: tuple | None) -> None:
        if not ref or len(ref) != 2:
            return
        m = self.repo.modules.get(ref[0])
        if m is None:
            return
        if ref[1] not in m.names and "__getattr__" not in m.names:
            if not ref[1].startswith("__"):
                self.unit.unknown.append((node.lineno, f"{ref[0]}.{ref[1]}"))
            return
        ref = self.repo.follow(ref)
        if len(ref) == 2:
            (self.unit.uses if ref[0].startswith("tests.") else self.unit.calls).add(ref)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            if node.id in self.own and node.id not in self.env:
                self.unit.uses.add((self.mod.name, node.id))
            self._touch(node, self.env.get(node.id))

    def visit_Attribute(self, node):
        ref = self.repo.resolve(node, self.env)
        if ref and isinstance(node.ctx, ast.Load):
            return self._touch(node, ref)
        inner = self.repo.resolve(node.value, self.env)
        if inner and len(inner) == 2:                 # f.__doc__: f is named, not called
            return None
        self.visit(node.value)

    def visit_Compare(self, node):                    # `x is M.f` names f; a call inside still counts
        for n in (node.left, *node.comparators):
            if not isinstance(n, (ast.Name, ast.Attribute)):
                self.visit(n)

    # ---- scopes

    def visit_FunctionDef(self, node):
        env, literals = self.env, self.literals
        self.env, self.literals = {**env, **self.repo.imports(node.body, self.mod)}, dict(literals)
        self.env.update(self.repo.aliases(node.body, self.mod, self.env))
        for n in ast.walk(node):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                self.visit(n)
        a = node.args
        for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs):       # a parameter hides an import; a fixture runs
            self.env.pop(arg.arg, None)
            if arg.arg in self.own:
                self.unit.uses.add((self.mod.name, arg.arg))
        for n in (*node.decorator_list, *a.defaults, *filter(None, a.kw_defaults), *node.body):
            if not isinstance(n, (ast.Import, ast.ImportFrom)):
                self.visit(n)
        self.env, self.literals = env, literals

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ImportFrom(self, node):
        for a in node.names:
            ref = self.repo.imports([node], self.mod).get(a.asname or a.name)
            if ref and len(ref) == 2 and ref[0] in self.repo.modules and ref[1] not in self.repo.modules[ref[0]].names:
                self.unit.unknown.append((node.lineno, f"{ref[0]}.{ref[1]}"))

    def _loop(self, target, it) -> None:
        """for name, args in [("add_via", {...}), ...]: what the loop variables can be."""
        rows = getattr(it, "elts", None) or (it.keys if isinstance(it, ast.Dict) else [])
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and it.func.attr == "items" \
                and isinstance(it.func.value, ast.Dict):
            rows = [ast.Tuple([k, v]) for k, v in zip(it.func.value.keys, it.func.value.values)]
        for i, t in enumerate(target.elts if isinstance(target, ast.Tuple) else [target]):
            if isinstance(t, ast.Name):
                cells = [r.elts[i] if isinstance(target, ast.Tuple) and len(getattr(r, "elts", ())) > i else r for r in rows]
                self.literals[t.id] = {s for c in cells if (s := _literal(c))}

    def visit_For(self, node):
        self._loop(node.target, node.iter)
        self.generic_visit(node)

    def _comprehension(self, node):
        for g in node.generators:
            self._loop(g.target, g.iter)
        self.generic_visit(node)

    visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = _comprehension

    # ---- calls

    def visit_Call(self, node):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name in NOT_CALLS:
            return
        ref = self.repo.resolve(node.func, self.env)
        pushed = 0
        if ref and len(ref) == 2 and ref[1] in APPLY:
            self.apply.append(ref[1])
            pushed = 1
        if name == "getattr" and len(node.args) >= 2 and (base := self.repo.resolve(node.args[0], self.env)) and len(base) == 1:
            for s in self._strings(node.args[1]) | self._built(node.args[1], base[0]):
                self._touch(node, (base[0], s))
        wrapper = self.wrappers.get(name) or ((SINKS[name], 0, "name") if name in SINKS else None)
        if wrapper:
            kind, pos, kw = wrapper
            arg = node.args[pos] if len(node.args) > pos else next((k.value for k in node.keywords if k.arg == kw), None)
            for s in self._strings(arg):
                pushed += self._sink(kind, s, node)
        self.applies |= set(self.apply)
        self.generic_visit(node)
        del self.apply[len(self.apply) - pushed:]

    def _strings(self, arg) -> set[str]:
        if isinstance(arg, ast.IfExp):
            return self._strings(arg.body) | self._strings(arg.orelse)
        if isinstance(arg, ast.Name):
            return self.literals.get(arg.id, set())
        return {s} if (s := _literal(arg)) else set()

    def _built(self, arg, module: str) -> set[str]:
        """f"add_{kind}": the module's add_* names whose rest is a string somewhere in this file."""
        if not (isinstance(arg, ast.JoinedStr) and len(arg.values) == 2 and (start := _literal(arg.values[0]))):
            return set()
        spelled = {s for n in ast.walk(self.mod.tree) if (s := _literal(n))}
        return {n for n in self.repo.modules[module].names if n.startswith(start) and n[len(start):] in spelled}

    def _sink(self, kind: str, name: str, node: ast.Call) -> int:
        """The target a server call names. Returns 1 when it opened an apply tool."""
        repo, unit = self.repo, self.unit
        if kind.startswith("module:"):
            self._touch(node, (kind[7:], name))
        elif kind == "script":
            m = repo.bare.get(name.removesuffix(".py"))
            if m and "main" in repo.modules[m].names:
                unit.calls.add((m, "main"))
            elif not m:
                unit.unknown.append((node.lineno, name))
        elif name in repo.families:
            kinds = [k.arg for k in node.keywords if k.arg]
            for a in node.args:
                kinds += [s for k in getattr(a, "keys", ()) if (s := _literal(k))]
            for k in kinds:
                if k in repo.families[name]:
                    unit.calls.add(repo.tools[repo.families[name][k]])
                else:
                    unit.unknown.append((node.lineno, f"{name}.{k}"))
        elif name in repo.tools:
            unit.calls.add(repo.tools[name])
            if name in APPLY:
                self.apply.append(name)
                return 1
        else:
            unit.unknown.append((node.lineno, name))
        return 0

    def visit_Dict(self, node):
        for k, v in zip(node.keys, node.values):
            if _literal(k) == "op" and _literal(v):
                if self.apply:
                    self._op(self.apply[-1], v.value)
                else:
                    self.ops.append((v.lineno, v.value))
        self.generic_visit(node)

    def _op(self, tool: str, op: str) -> None:
        if ref := self.repo.ops[tool].get(op):
            self.unit.calls.add(ref)

    def finish(self) -> None:
        """Ops built before the apply call: it is that call's op when the unit has one apply tool."""
        if len(self.applies) == 1:
            for _line, op in self.ops:
                self._op(next(iter(self.applies)), op)


def _wrappers(repo: Repo, mod: Module) -> dict[str, tuple[str, int, str]]:
    """Functions of this file that hand one of their arguments to call_tool and the like:
    name -> (what the argument names, its position, its keyword)."""
    found: dict[str, tuple[str, int, str]] = {}
    for m in {v[0] for v in mod.imports.values() if v[0].startswith("tests.") and v[0] != mod.name}:
        if m in repo.modules:
            found.update(_wrappers(repo, repo.modules[m]))
    defs = [n for n in ast.walk(mod.tree) if isinstance(n, DEFS)]
    for _ in range(3):                                # a wrapper around a wrapper around call_tool
        for d in defs:
            params = [a.arg for a in (*d.args.posonlyargs, *d.args.args)]
            env = {**mod.imports, **repo.imports(d.body, mod)}
            for c in ast.walk(d):
                if not isinstance(c, ast.Call) or not c.args:
                    continue
                name = c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", "")
                kind, pos = SINKS.get(name) or found.get(name, (None,))[0], found.get(name, (0, 0))[1]
                if name == "getattr" and len(c.args) >= 2 and (base := repo.resolve(c.args[0], env)) and len(base) == 1:
                    kind, pos = f"module:{base[0]}", 1
                if kind and len(c.args) > pos and isinstance(c.args[pos], ast.Name) and c.args[pos].id in params:
                    p = c.args[pos].id
                    found.setdefault(d.name, (kind, params.index(p) - (params[0] == "self"), p))
    for name in SINKS:
        found.pop(name, None)
    return found


def units(repo: Repo, mod: Module) -> dict[str, Unit]:
    tops = [n for n in mod.tree.body if isinstance(n, (*DEFS, ast.ClassDef))]
    own, wrap = {n.name for n in tops}, _wrappers(repo, mod) if mod.name.startswith("tests.") else {}
    out: dict[str, Unit] = {}
    for name, nodes in [("<module>", [n for n in mod.tree.body if n not in tops]), *((n.name, [n]) for n in tops)]:
        u = out.setdefault(name, Unit())
        r = _Reader(repo, mod, u, own, wrap)
        for n in nodes:
            r.visit(n)
        r.finish()
    return out


@dataclass
class Report:
    repo: Repo
    tests: dict[tuple[str, str], set[str]]            # function -> the tests that call it
    unknown: list[str]                                # "tests/x.py:12 name"
    callers: dict[tuple[str, str], set[tuple]]        # function -> the functions that call it

    def label(self, target: tuple[str, str]) -> str:
        """add_via for a tool, firmware.export_renode for a function."""
        tool = next((t for t, v in self.repo.tools.items() if v == target), None)
        return tool or f"{target[0].removeprefix('kicad_mcp.')}.{target[1]}"

    def reached_from(self, target: tuple[str, str]) -> str:
        """The nearest tested function that calls target, directly or through others ('' if none)."""
        seen, todo = {target}, [target]
        for at in todo:
            for c in sorted(self.callers.get(at, ())):
                if self.tests.get(c):
                    return self.label(c)
                if c not in seen:
                    seen.add(c)
                    todo.append(c)
        return ""

    def untested(self) -> list[str]:
        return sorted(self.label(t) for t in self.repo.targets if not self.tests.get(t))


def report(root: Path) -> Report:
    repo = Repo(root)
    every = {name: units(repo, m) for name, m in repo.modules.items()}
    tests: dict = defaultdict(set)
    unknown: set[tuple[str, int, str]] = set()
    callers: dict = defaultdict(set)
    for name, us in every.items():
        path = repo.modules[name].path.relative_to(root).as_posix()
        for u_name, u in us.items():
            if not name.startswith("tests."):
                for t in u.calls | u.uses if u_name != "<module>" else ():
                    if t != (name, u_name):
                        callers[t].add((name, u_name))
                continue
            unknown |= {(path, line, what) for line, what in u.unknown}
            is_test = Path(path).stem.startswith("test_") or Path(path).stem.endswith("_test")
            if not is_test or not (u_name == "<module>" or u_name.startswith("test")):
                continue
            seen, todo = set(), [(name, u_name)]
            while todo:
                at = todo.pop()
                if at in seen or at[1] not in every.get(at[0], {}):
                    continue
                seen.add(at)
                todo += every[at[0]][at[1]].uses
                for t in every[at[0]][at[1]].calls:
                    tests[t].add(path if u_name == "<module>" else f"{path}::{u_name}")
    return Report(repo, tests, [f"{p}:{ln} {w}" for p, ln, w in sorted(unknown)], callers)


# -------------------------------------------------------------------- README

_WORD = re.compile(r"(?<![\w./\\$<-])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w/\\*]|\.\w)")


def _words(repo: Repo) -> set[str]:
    """Every name the code itself uses: functions, parameters, attributes, and strings that are one word
    (a config key, an op). Longer strings don't count: a message or a docstring can be as out of date as
    the README. Of tests/, only the names it defines."""
    out: set[str] = set()
    for m in repo.modules.values():
        if m.name.startswith("tests."):
            continue
        for n in ast.walk(m.tree):
            out |= {v for f in ("id", "attr", "arg", "name", "module") if isinstance(v := getattr(n, f, None), str)}
            out |= {_literal(n) or ""}
    for p in (repo.root / "tests").rglob("*.py"):
        if p.stem != "TEMPLATE_test":
            out |= _bound(_parse(p).body)
    return out


def readme_unknown(repo: Repo, readme: Path) -> list[str]:
    """'README.md:12 name' for each snake_case word that is no tool, file or name the code uses, and each
    family.kind or family(kind=...) the family lacks."""
    known, out = _words(repo) | {k for kinds in repo.families.values() for k in kinds}, []
    skip = {".git", ".venv", "node_modules", ".claude"}
    files = {p.name.split(".")[0] for p in repo.root.rglob("*") if not skip & set(p.relative_to(repo.root).parts)}
    for i, line in enumerate(readme.read_text(encoding="utf-8").splitlines(), 1):
        out += [f"{readme.name}:{i} {w}" for w in _WORD.findall(line) if w not in known and w not in files]
        for fam, kind in re.findall(r"(?<![\w./])([a-z]+)(?:\.|\()([a-z0-9_]+)\b(?!\.\w)", line):
            if fam in repo.families and kind not in repo.families[fam] and kind != "py":
                out.append(f"{readme.name}:{i} {fam}.{kind}")
    return out


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[2]
    r = report(root)
    if argv[:1] == ["--tests"]:
        for t in sorted(r.repo.targets):
            if r.label(t) in argv[1:]:
                print(r.label(t), *sorted(r.tests.get(t, ["(no test)"])), sep="\n  ")
        return 0
    tools = set(r.repo.tools.values())
    for what, group in (("tools", tools), ("firmware functions", {t for t in r.repo.functions - tools if t[0].startswith("kicad_mcp.")}),
                        ("modelgen functions", {t for t in r.repo.functions if t[0].startswith("modelgen.")})):
        gaps = sorted((t for t in group if not r.tests.get(t)), key=r.label)
        print(f"{what}: {len(group) - len(gaps)} of {len(group)} called by a test")
        for t in gaps:
            print(f"  no test  {r.label(t)}" + (f"  (reached from {via})" if (via := r.reached_from(t)) else ""))
    print("names that don't exist:", *(r.unknown + readme_unknown(r.repo, root / "README.md") or ["none"]), sep="\n  ")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
