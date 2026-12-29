"""Every name the router takes from one of its own modules is there. A stage that fails is undone and only noted in the answer,
so a name that is gone would show as a board routed a little worse, and nowhere else."""
from __future__ import annotations

import ast
import builtins
import dis
import importlib
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASKED = ("_module", "_dep")         # the router's own ways to name a module: _module("pairs")


def _asked(call, engine):
    """The module of a call like _module("pairs"), or None for any other expression."""
    if isinstance(call, ast.Call) and getattr(call.func, "attr", getattr(call.func, "id", "")) in ASKED and isinstance(call.args[0], ast.Constant):
        return engine._module(call.args[0].value)


def _missing(path: Path, engine) -> list[str]:
    name = ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")
    package = name if path.name == "__init__.py" else name.rpartition(".")[0]
    out = []

    def scope(node, known: dict):
        inner, known, later = list(ast.iter_child_nodes(node)), dict(known), []
        while inner:
            n = inner.pop(0)
            later.append(n)
            if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            inner += ast.iter_child_nodes(n)
            if isinstance(n, ast.ImportFrom) and n.level:
                base = importlib.import_module("." * n.level + (n.module or ""), package)
                for a in n.names:
                    got = getattr(base, a.name) if hasattr(base, a.name) else importlib.import_module(f"{base.__name__}.{a.name}")
                    if isinstance(got, types.ModuleType):
                        known[a.asname or a.name] = got
            elif isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
                got = _asked(n.value, engine)
                known.pop(n.targets[0].id, None) if got is None else known.update({n.targets[0].id: got})
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and not isinstance(known.get(n.id), types.ModuleType):
                known.pop(n.id, None)
        for n in later:
            if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Lambda)):
                own = {a.arg for a in [*n.args.args, *n.args.kwonlyargs]} if not isinstance(n, ast.ClassDef) else set()
                scope(n, {k: v for k, v in known.items() if k not in own})
            elif isinstance(n, ast.Attribute):
                module = known.get(n.value.id) if isinstance(n.value, ast.Name) else _asked(n.value, engine)
                if module is not None and not hasattr(module, n.attr):
                    out.append(f"{path.name}:{n.lineno} {module.__name__.rpartition('.')[2]}.{n.attr}")
    scope(ast.parse(path.read_text(encoding="utf-8")), {})
    return out


def _files() -> list[Path]:
    files = [p for p in (ROOT / "kicad_mcp/_copper/pcb").rglob("*.py") if "workers" not in p.parts]
    return files + [ROOT / "kicad_mcp/pcb" / f"{n}.py" for n in ("guided_route", "pour_vias", "track_ends", "route_conditions")]


def _unknown(path: Path) -> list[str]:
    """Names a function reads from its module that the module doesn't have."""
    module = importlib.import_module(".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__"))
    todo, out = [compile(path.read_text(encoding="utf-8"), path.name, "exec")], []
    while todo:
        code = todo.pop()
        todo += [c for c in code.co_consts if isinstance(c, types.CodeType)]
        out += [f"{path.name}:{code.co_firstlineno} {i.argval}" for i in dis.get_instructions(code)
                if i.opname == "LOAD_GLOBAL" and not hasattr(module, i.argval) and not hasattr(builtins, i.argval)]
    return out


def test_every_name_a_function_reads_is_there():
    assert not [m for p in _files() for m in _unknown(p)]


def test_every_name_taken_from_a_module_of_the_router_is_there():
    from kicad_mcp._copper.pcb.v2 import engine
    assert not [m for p in _files() for m in _missing(p, engine)]
