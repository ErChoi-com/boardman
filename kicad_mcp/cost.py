"""What a board costs to build: a price record the agent keeps up to date, and the arithmetic.

Prices change, so nothing here fetches or hard-codes them. The agent looks a price up with its own
tools (vendors.json says which vendor is for what), stores what it found with record_price (price
breaks, stock, where and when it saw them), reads it back with lookup_price, and estimate_cost
totals a board's BOM from the record, naming every part with no part number, no price or a price
older than max_age_days. Nothing is ordered or added to a cart."""
from __future__ import annotations

import json
import math
import os
from datetime import date, datetime, timezone
from pathlib import Path

from .app import load, mcp

_VENDORS = Path(__file__).parent / "data" / "vendors.json"


def _store(store: str | None) -> Path:
    return Path(store or os.environ.get("KICAD_MCP_PRICES") or Path.home() / ".kicad-mcp" / "prices.json")


def _read(store: str | None) -> dict:
    p = _store(store)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _vendors() -> list[dict]:
    return json.loads(_VENDORS.read_text(encoding="utf-8"))["vendors"]


def _key(part: str, vendor: str) -> str:
    return f"{part.strip().upper()}@{vendor.strip().lower()}"


def _unit(breaks: list, qty: int) -> float:
    """Unit price at qty: the price of the largest break not above qty (the first break below it)."""
    fit = [p for q, p in breaks if q <= qty]
    return fit[-1] if fit else breaks[0][1]


def _age(checked: str, today: date) -> int:
    return (today - date.fromisoformat(checked)).days


@mcp.tool()
def record_price(part: str, vendor: str, price_breaks: list[list[float]], source: str, currency: str = "USD",
                 stock: int | None = None, checked: str | None = None, store: str | None = None) -> dict:
    """Store a price you looked up, replacing the older record for that part at that vendor.
    part: the vendor's part number (LCSC 'C25804') or the manufacturer part number. vendor: an id
    from vendors.json ('lcsc', 'jlcpcb', 'digikey', ...) or another vendor's name.
    price_breaks: [[min_qty, unit_price], ...] as the vendor lists them, e.g. [[1, 0.0021], [100, 0.0011]].
    source: the page or document you read it on. checked: the day you saw it, YYYY-MM-DD (default today).
    store: the price file (default ~/.kicad-mcp/prices.json, or KICAD_MCP_PRICES)."""
    if not isinstance(part, str) or not part.strip() or not isinstance(vendor, str) or not vendor.strip():
        raise ValueError("part and vendor are required")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source is required: the page or document the price came from")
    if not isinstance(currency, str) or not currency.strip().isalpha() or len(currency.strip()) != 3:
        raise ValueError("currency is a 3-letter code such as USD")
    try:
        br = sorted((int(q), float(p)) for q, p in price_breaks)
    except (TypeError, ValueError):
        raise ValueError("price_breaks is [[min_qty, unit_price], ...]") from None
    if not br or br[0][0] < 1 or any(not math.isfinite(p) or p < 0 for _, p in br) \
            or len({q for q, _ in br}) != len(br):
        raise ValueError("price_breaks needs at least one [min_qty >= 1, unit_price >= 0], each min_qty once")
    if stock is not None and (not isinstance(stock, int) or isinstance(stock, bool) or stock < 0):
        raise ValueError("stock is a whole number >= 0")
    day = checked or datetime.now(timezone.utc).date().isoformat()
    try:
        if date.fromisoformat(day) > datetime.now(timezone.utc).date():
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("checked is a past or present day, YYYY-MM-DD") from None
    rec = {"part": part.strip(), "vendor": vendor.strip().lower(), "price_breaks": [list(b) for b in br],
           "currency": currency.strip().upper(), "stock": stock, "source": source.strip(), "checked": day}
    data = _read(store)
    data[_key(part, vendor)] = rec
    p = _store(store)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(p)
    return rec


@mcp.tool()
def lookup_price(part: str, vendor: str | None = None, quantity: int = 1, max_age_days: int = 30,
                 store: str | None = None) -> dict:
    """What the price record holds for a part: each vendor's record with its unit price at quantity,
    where and when it was seen, and whether it is older than max_age_days. When there is no record,
    or it is stale, 'look_at' lists the vendors that sell parts and their sites, to look it up and
    record_price."""
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
        raise ValueError("quantity is a whole number >= 1")
    today = datetime.now(timezone.utc).date()
    want = part.strip().upper() if isinstance(part, str) else None
    if not want or not (vendor is None or isinstance(vendor, str)):
        raise ValueError("part is required, and vendor is a vendor id or None")
    found = []
    for rec in _read(store).values():
        if rec["part"].upper() == want and (vendor is None or rec["vendor"] == vendor.strip().lower()):
            age = _age(rec["checked"], today)
            found.append({**rec, "unit_price": _unit(rec["price_breaks"], quantity), "quantity": quantity,
                          "age_days": age, "stale": age > max_age_days})
    found.sort(key=lambda r: (r["stale"], r["unit_price"]))
    out = {"part": part.strip(), "found": found}
    if not found or all(r["stale"] for r in found):
        out["look_at"] = [{k: v[k] for k in ("id", "name", "site", "part_numbers")} for v in _vendors()
                          if "parts" in v["for"] and (vendor is None or v["id"] == vendor.strip().lower())]
    return out


@mcp.tool()
def estimate_cost(board_path: str, quantity: int, vendor: str = "lcsc", extra: list[dict] | None = None,
                  max_age_days: int = 30, store: str | None = None) -> dict:
    """Total what building `quantity` boards costs from the price record. Each BOM line (grouped as
    fab_package groups it, by value, footprint and part number) is priced at the break for
    refs x quantity, using the record at `vendor`. extra: other costs you looked up, e.g. the PCB and
    assembly quote, [{"item": "PCB, 5 pcs", "cost": 7.0, "currency": "USD", "source": "..."}].
    Returns each line, totals per currency, the per-board cost, and the lines left out: no part
    number, no price at that vendor, or a price older than max_age_days (still counted, but named)."""
    from .fab import bom_lines
    if not isinstance(vendor, str) or not vendor.strip():
        raise ValueError("vendor is a vendor id such as 'lcsc'")
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
        raise ValueError("quantity is a whole number >= 1")
    today = datetime.now(timezone.utc).date()
    records = _read(store)
    lines, totals = [], {}
    no_part, no_price, stale = [], [], []
    for (value, fp, part), refs in bom_lines(load(board_path)).items():
        line = {"refs": refs, "value": value, "footprint": fp, "part": part, "qty": len(refs) * quantity}
        lines.append(line)
        if not part:
            no_part.append(refs)
            continue
        rec = records.get(_key(part, vendor))
        if rec is None:
            no_price.append(part)
            continue
        unit = _unit(rec["price_breaks"], line["qty"])
        line.update(unit_price=unit, cost=round(unit * line["qty"], 4), currency=rec["currency"],
                    source=rec["source"], checked=rec["checked"])
        if _age(rec["checked"], today) > max_age_days:
            stale.append(part)
        totals[rec["currency"]] = totals.get(rec["currency"], 0.0) + unit * line["qty"]
    others = []
    for e in extra or []:
        if not isinstance(e, dict) or not isinstance(e.get("item"), str) or not isinstance(e.get("source"), str) \
                or not isinstance(e.get("cost"), (int, float)) or isinstance(e.get("cost"), bool) \
                or not math.isfinite(e["cost"]) or e["cost"] < 0:
            raise ValueError("each extra is {'item': str, 'cost': number >= 0, 'source': str, 'currency'?: str}")
        cur = e.get("currency", "USD")
        if not isinstance(cur, str) or not cur.isalpha() or len(cur) != 3:
            raise ValueError("an extra's currency is a 3-letter code such as USD")
        cur = cur.upper()
        others.append({"item": e["item"], "cost": float(e["cost"]), "currency": cur, "source": e["source"]})
        totals[cur] = totals.get(cur, 0.0) + float(e["cost"])
    complete = not (no_part or no_price)
    return {"quantity": quantity, "vendor": vendor, "lines": lines, "extra": others,
            "total": {c: round(v, 2) for c, v in totals.items()},
            "per_board": {c: round(v / quantity, 4) for c, v in totals.items()},
            "complete": complete, "no_part_number": no_part, "no_price": no_price, "stale": stale,
            "note": "Totals cover only priced lines." if not complete else
                    ("Some prices are older than max_age_days: look them up again." if stale else "")}
