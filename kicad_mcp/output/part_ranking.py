"""rank_parts: partscore/ as a tool, with prices from the record that record_price keeps."""
from __future__ import annotations

import json
import tempfile
from datetime import date
from pathlib import Path

from ..answer import first
from ..app import mcp

COST = {"higher": "at least", "lower": "at most", "within": "{'min': , 'max': }"}


def _specs(kind: str | None) -> dict:
    from partscore.config import load_config
    profiles = load_config()["profiles"]
    if kind is None:
        return {"types": {k: str(v.get("_about", "")) for k, v in sorted(profiles.items())}}
    if kind not in profiles:
        raise KeyError(f"no part type {kind!r}; there are {', '.join(sorted(profiles))}")
    out = {}
    for name, s in profiles[kind]["specs"].items():
        if s.get("kind") == "flags":
            out[name] = {"part's attributes": sorted(s["flags"])}
        elif s.get("kind") != "second_source":
            out[name] = {"need": COST.get(s.get("direction"), "a number"), **({"wish": True} if s.get("hard") is False else {})}
    return {"type": kind, "specs": out, "note": "need gives a limit for each spec that matters; a part's attributes use the same names, in H, F, A, "
            "V, ohm, mm2 and degrees C, plus tol, mpn, footprint, pins, lifecycle"}


def _snapshots(requirements: dict, folder: Path, store: str | None) -> dict:
    """A price snapshot for each supplier named, from the price record. LCSC's record serves JLCPCB, which sells LCSC's parts."""
    from .cost import _read, _store
    record = _read(_store(store))
    wanted: dict[str, set] = {}
    for ln in requirements.get("lines") or []:
        for c in ln.get("candidates") or [] if isinstance(ln, dict) else []:
            if isinstance(c, dict) and "part" in c and "supplier" in c:
                wanted.setdefault(str(c["supplier"]), set()).add(str(c["part"]))
    layers = {}
    for supplier, parts in wanted.items():
        offers, days, money = {}, [], set()
        for p in sorted(parts):
            got = record.get(p.upper(), {})
            r = got.get(supplier.lower()) or (got.get("lcsc") if supplier.lower() == "jlcpcb" else None)
            if r:
                offers[p] = {"price_breaks": r["price_breaks"], "stock": r.get("stock"), "currency": r["currency"], "price_source": r["source"],
                             **{k: v for k, v in (requirements.get("parts", {}).get(p) or {}).items() if k in ("tier", "lifecycle")}}
                days.append(r["checked"])
                money.add(r["currency"])
        file = folder / f"{len(layers)}.json"
        file.write_text(json.dumps({"supplier": supplier, "as_of": min(days, default=date.today().isoformat()), "source": "the price record (cost(record=...))",
                                    "currency": money.pop() if len(money) == 1 else "USD", "offers": offers}), encoding="utf-8")
        layers[supplier] = {"params": {"path": str(file)}}
    return layers


def _code(node, path: str = "") -> list[str]:
    """Where a config names a Python function or class (partscore loads 'module:name' wherever one stands)."""
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in ([f"{path}{k}"] if k in ("adapter", "fn") else _code(v, f"{path}{k}."))]
    return [p for i, v in enumerate(node) for p in _code(v, f"{path}{i}.")] if isinstance(node, list) else []


def _row(c: dict, detail: bool) -> dict:
    row = {"part": c["part"], **({"mpn": c["mpn"]} if c.get("mpn") else {}), "score": round(c["score"], 4) if c["score"] is not None else None}
    if c["pass"]:
        row |= {"effectiveness": round(c["E"], 3), "resilience": round(c["R"], 3), "cost_per_board": round(c["C"], 4)}
    if c.get("reasons"):
        row["fails"] = c["reasons"]
    if c.get("flags"):
        row["flags"] = c["flags"]
    if detail:
        row |= {"cost": c.get("cost"), "specs": [{k: v for k, v in s.items() if v not in (None, "")} for s in c.get("specs", [])], "offer": c.get("offer_notes")}
    return row


@mcp.tool()
def rank_parts(requirements: dict | str | None = None, boards: int | None = None, config: dict | str | None = None, detail: str | None = None,
               type: str | None = None, store: str | None = None) -> dict:
    """Which of several candidate parts to buy: each line's candidates ranked by how far they are inside their limits at worst
    case and how easily they are replaced, over what one board pays for them (price at the quantity, assembly, fees).
    requirements (or a .json file): {'lines': [{'ref': 'L1', 'type': 'inductor', 'qty': 1, 'need': {'inductance': {'min': 1e-5,
    'max': 2.2e-5}, 'current_rating': 2.5}, 'candidates': [{'part': 'C169384', 'supplier': 'jlcpcb'}, ...]}], 'parts':
    {'C169384': {'inductance': 1.5e-5, 'tol': 0.2, 'current_rating': 3.3}}}: need is what the design asks, parts what the
    datasheets say. Prices come from cost(record=...). type alone: the specs of that part type ('' lists the types).
    boards: how many are built (default 5); config: settings over partscore/data's, such as {'constraints': [...]};
    detail: a line's ref, for every figure behind its ranking."""
    from partscore import ConfigError, load_config, load_requirements, run
    if type is not None:
        return _specs(type or None)
    if requirements is None:
        raise ValueError("give requirements, or type for what they may hold")
    try:
        req = load_requirements(requirements)
        given = json.loads(Path(config).read_text(encoding="utf-8")) if isinstance(config, str) else dict(config or {})
        if named := _code(given):
            raise ValueError(f"config: {', '.join(named)} names code to run, which this tool doesn't take")
        with tempfile.TemporaryDirectory(prefix="kicad_rank_") as tmp:
            layers = [{"suppliers": _snapshots(req, Path(tmp), store)}, config if isinstance(config, str) else given]
            res = run(load_config(*layers), req, boards=boards if boards is not None else None if (given.get("order") or {}).get("boards") else 5,
                      as_of=None if (given.get("run") or {}).get("as_of") else date.today().isoformat())
    except ConfigError as e:
        raise ValueError(str(e)) from None
    lines = []
    for ln in res["lines"]:
        if detail is not None and ln["ref"] != detail:
            continue
        rows = ln.get("ranking") or []
        good, bad = [r for r in rows if r["pass"]], [r for r in rows if not r["pass"]]
        row = {"ref": ln["ref"], "pick": ln.get("pick"), **{k: ln[k] for k in ("close_call", "weight_sensitive") if ln.get(k)}}
        if detail is None:
            row |= {"ranking": first([_row(r, False) for r in good], 5),
                    **({"ruled_out": first([{"part": r["part"], "why": r["reasons"]} for r in bad], 5)} if bad else {})}
        else:
            row["ranking"] = [_row(r, True) for r in rows]
        if ln.get("filtered"):
            row["filtered"] = first(ln["filtered"], 5)
        lines.append(row)
    if detail is not None and not lines:
        raise KeyError(f"no line {detail!r}; there are {', '.join(ln['ref'] for ln in res['lines'])}")
    out = {"boards": res["boards"], "currency": res["currency"], "lines": lines}
    if detail is None:
        out |= {"bom": res["bom"], "checks": [{k: g[k] for k in ("group", "ok", "message", "metrics")} for g in res["groups"]],
                "prices": [{k: s[k] for k in ("supplier", "as_of", "source", "stale")} for s in res["snapshots"]]}
    if res.get("flags"):
        out["flags"] = res["flags"]
    return out
