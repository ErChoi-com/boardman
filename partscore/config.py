"""Loading and checking the scorer's config and a board's requirements.

Config is JSON, built from layers: partscore/data/defaults.json, then every profile in
partscore/data/profiles/ and supplier in partscore/data/suppliers/, then whatever files or dicts
the caller passes, each deep-merged over the last. A key set to null in a later layer removes it.
Relative paths inside a file are taken from that file's folder.

No value in here is a default for the scorer: a key the scorer needs and no layer gives is an
error that names the key, so nothing silently falls back to a number written in code.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parent / "data"
FACTORS = ("E", "R", "gate")
DIRECTIONS = ("higher", "lower", "within")
KINDS = ("headroom", "flags", "second_source")


class ConfigError(ValueError):
    """The config or requirements are malformed, incomplete or contradictory."""


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ConfigError(f"can't read {path}: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be an object")
    return _resolve_paths(data, path.parent)


def _resolve_paths(node: Any, base: Path) -> Any:
    """Keys named 'path' or ending in '_path' are made absolute against the file's folder."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if isinstance(v, str) and (k == "path" or k.endswith("_path")):
                p = Path(v)
                out[k] = str(p if p.is_absolute() else (base / p).resolve())
            else:
                out[k] = _resolve_paths(v, base)
        return out
    if isinstance(node, list):
        return [_resolve_paths(v, base) for v in node]
    return node


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if v is None:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def builtin_layers() -> list[dict]:
    layers = [_read_json(DATA / "defaults.json")]
    for sub, key in (("profiles", "profiles"), ("suppliers", "suppliers")):
        for p in sorted((DATA / sub).glob("*.json")):
            layers.append({key: {p.stem: _read_json(p)}})
    return layers


def load_config(*overrides: str | Path | dict, builtin: bool = True) -> dict:
    """Merge the built-in data files (unless builtin=False) with each override, in order."""
    cfg: dict = {}
    for layer in (builtin_layers() if builtin else []) + list(overrides):
        if isinstance(layer, (str, Path)):
            layer = _read_json(Path(layer))
        if not isinstance(layer, dict):
            raise ConfigError(f"config layer must be a path or dict, got {type(layer).__name__}")
        cfg = deep_merge(cfg, layer)
    validate_config(cfg)
    return cfg


def need(cfg: dict, dotted: str) -> Any:
    """cfg['a']['b'] for 'a.b', or ConfigError naming the missing key."""
    node: Any = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ConfigError(f"config has no '{dotted}'")
        node = node[part]
    return node


def _num(v: Any, what: str, lo: float | None = None, hi: float | None = None) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        raise ConfigError(f"{what} must be a number, got {v!r}")
    if lo is not None and v < lo:
        raise ConfigError(f"{what} must be >= {lo}, got {v}")
    if hi is not None and v > hi:
        raise ConfigError(f"{what} must be <= {hi}, got {v}")
    return float(v)


def validate_profile(name: str, prof: dict) -> None:
    specs = prof.get("specs")
    if not isinstance(specs, dict) or not specs:
        raise ConfigError(f"profile '{name}' has no specs")
    used: dict[str, str] = {}
    for sname, s in specs.items():
        where = f"profile '{name}' spec '{sname}'"
        if not isinstance(s, dict):
            raise ConfigError(f"{where} must be an object")
        factor = s.get("factor")
        if factor not in FACTORS:
            raise ConfigError(f"{where}: factor must be one of {FACTORS}, got {factor!r}")
        kind = s.get("kind", "headroom")
        if kind not in KINDS:
            raise ConfigError(f"{where}: kind must be one of {KINDS}, got {kind!r}")
        if kind == "headroom":
            if s.get("direction") not in DIRECTIONS:
                raise ConfigError(f"{where}: direction must be one of {DIRECTIONS}, got {s.get('direction')!r}")
            if factor != "gate" and s["direction"] == "within":
                raise ConfigError(f"{where}: a 'within' spec has no headroom to score; make it factor 'gate'")
            if factor != "gate":
                _num(s.get("target_margin"), f"{where} target_margin", lo=0)
                if s["target_margin"] == 0:
                    raise ConfigError(f"{where}: target_margin must be > 0")
            attrs = [s.get("attr", sname)]
        elif kind == "flags":
            if factor == "gate" or not isinstance(s.get("flags"), dict) or not s["flags"]:
                raise ConfigError(f"{where}: a flags spec needs factor E or R and a non-empty 'flags' map")
            for f, w in s["flags"].items():
                _num(w, f"{where} flag '{f}' weight", lo=0)
            attrs = list(s["flags"])
        else:  # second_source
            if factor == "gate":
                raise ConfigError(f"{where}: a second_source spec needs factor E or R")
            _num(s.get("target"), f"{where} target", lo=0)
            if s["target"] == 0:
                raise ConfigError(f"{where}: target must be > 0")
            attrs = [s.get("attr", "second_sources")]
        if factor != "gate":
            _num(s.get("weight"), f"{where} weight", lo=0)
        # one spec, one factor: an attribute that feeds two specs is counted twice (edge case 7)
        for a in attrs:
            if a in used:
                raise ConfigError(f"profile '{name}': attribute '{a}' feeds both spec '{used[a]}' and "
                                  f"spec '{sname}'; each spec must feed only one factor")
            used[a] = sname
        for wa in s.get("worst_case", []) or []:
            if not isinstance(wa, str):
                raise ConfigError(f"{where}: worst_case entries are attribute names")
    for fac in ("E", "R"):
        ws = [s["weight"] for s in specs.values() if s["factor"] == fac]
        if ws and sum(ws) <= 0:
            raise ConfigError(f"profile '{name}': {fac} weights add to 0")
    assume = prof.get("assume", {})
    if not isinstance(assume, dict):
        raise ConfigError(f"profile '{name}': assume must be an object")


def validate_config(cfg: dict) -> None:
    for name, prof in (cfg.get("profiles") or {}).items():
        validate_profile(name, prof)
    for name, sup in (cfg.get("suppliers") or {}).items():
        if not isinstance(sup, dict) or not isinstance(sup.get("adapter"), str) or ":" not in sup["adapter"]:
            raise ConfigError(f"supplier '{name}' needs an 'adapter' given as 'module:Class'")
    from .constraints import validate as _validate_constraints
    _validate_constraints(cfg.get("constraints"), "config")
    fx = cfg.get("fx", {})
    for cur, rate in fx.items():
        _num(rate, f"fx rate {cur}", lo=0)


def load_requirements(src: str | Path | dict) -> dict:
    """A board's lines: {'board': name, 'lines': [{ref, type, qty, need, candidates, ...}],
    'groups': {...}, 'parts': {...} or 'parts_path'}. Parts give each candidate's attributes."""
    req = _read_json(Path(src)) if isinstance(src, (str, Path)) else copy.deepcopy(src)
    if "parts_path" in req:
        parts = _read_json(Path(req["parts_path"])).get("parts", {})
        req["parts"] = deep_merge(parts, req.get("parts", {}))
    lines = req.get("lines")
    if not isinstance(lines, list) or not lines:
        raise ConfigError("requirements need a non-empty 'lines' list")
    seen = set()
    for ln in lines:
        ref = ln.get("ref")
        if not ref or ref in seen:
            raise ConfigError(f"each line needs a unique 'ref', got {ref!r}")
        seen.add(ref)
        if not ln.get("type"):
            raise ConfigError(f"line {ref}: no 'type'")
        _num(ln.get("qty"), f"line {ref} qty", lo=0)
        if not isinstance(ln.get("candidates"), list) or not ln["candidates"]:
            raise ConfigError(f"line {ref}: no candidates")
        for c in ln["candidates"]:
            if not isinstance(c, dict) or "part" not in c or "supplier" not in c:
                raise ConfigError(f"line {ref}: a candidate is {{'part':..., 'supplier':...}}, got {c!r}")
        if not isinstance(ln.get("need", {}), dict):
            raise ConfigError(f"line {ref}: 'need' must be an object")
        g = ln.get("group")
        if g is not None and g not in (req.get("groups") or {}):
            raise ConfigError(f"line {ref}: group '{g}' is not defined in 'groups'")
    return req
