"""What a board costs to build: a price record the agent keeps up to date, and the arithmetic.

Prices change, so nothing here fetches or hard-codes them. The agent looks a price up with its own
tools (vendors.json says which vendor is for what), stores what it found with record_price (price
breaks, stock, where and when it saw them), reads it back with lookup_price, and estimate_cost
totals a board's BOM from the record, naming every part with no part number, no price, a price
older than max_age_days, a minimum order above what is needed or too little stock. Nothing is
ordered or added to a cart."""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from datetime import date
from pathlib import Path

from .app import load, mcp

_VENDORS = Path(__file__).parent / "data" / "vendors.json"


def _store(store) -> Path:
    if store is not None and not isinstance(store, str):
        raise ValueError("store is the path of a price file")
    return Path(store or os.environ.get("KICAD_MCP_PRICES") or Path.home() / ".kicad-mcp" / "prices.json")


def _read(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


@contextlib.contextmanager
def _locked(p: Path, wait_s: float = 10.0):
    """Hold <store>.lock while reading and rewriting the store, so two servers never lose a record."""
    lock = p.with_name(p.name + ".lock")
    end = time.monotonic() + wait_s
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.monotonic() > end:
                raise TimeoutError(f"{lock} is held; remove it if no other server is writing prices") from None
            time.sleep(0.02)
    try:
        yield
    finally:
        os.close(fd)
        os.unlink(lock)


def _vendors() -> list[dict]:
    return json.loads(_VENDORS.read_text(encoding="utf-8"))["vendors"]


def _look_at(vendor: str | None) -> list[dict]:
    """The vendor named, if vendors.json knows it, else every vendor that sells parts."""
    vs = _vendors()
    pick = [v for v in vs if v["id"] == vendor] or [v for v in vs if "parts" in v["for"]]
    return [{k: v[k] for k in ("id", "name", "site", "part_numbers")} for v in pick]


def _whole(x, what: str, low: int) -> int:
    if not isinstance(x, int) or isinstance(x, bool) or not low <= x <= 10**9:
        raise ValueError(f"{what} is a whole number from {low} to 1e9")
    return x


def _price(rec: dict, qty: int, today: date, max_age_days: int) -> dict:
    """What qty costs from one record: the unit price of the largest break not above qty; below the
    smallest break you buy that many."""
    br = rec["price_breaks"]
    buy = max(qty, br[0][0])
    unit = [p for q, p in br if q <= buy][-1]
    age = (today - date.fromisoformat(rec["checked"])).days
    out = {"unit_price": unit, "buy_qty": buy, "cost": round(unit * buy, 4), "age_days": age,
           "stale": age > max_age_days}
    if rec.get("stock") is not None and rec["stock"] < buy:
        out["short_stock"] = rec["stock"]
    return out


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
    def num(v) -> bool:  # a JSON number in range: no bool, no inf or nan, nothing past 1e9
        return isinstance(v, (int, float)) and not isinstance(v, bool) and -1e9 <= v <= 1e9

    if not isinstance(price_breaks, list) or not price_breaks or not all(
            isinstance(b, (list, tuple)) and len(b) == 2 and all(map(num, b)) for b in price_breaks):
        raise ValueError("price_breaks is [[min_qty, unit_price], ...] of finite numbers")
    if any(q != int(q) or q < 1 or p < 0 for q, p in price_breaks):
        raise ValueError("each break is [whole min_qty from 1, unit_price >= 0]")
    br = sorted((int(q), float(p)) for q, p in price_breaks)
    if len({q for q, _ in br}) != len(br):
        raise ValueError("each min_qty appears once")
    if stock is not None:
        _whole(stock, "stock", 0)
    try:
        day = date.today() if checked is None else date.fromisoformat(checked) if isinstance(checked, str) \
            and len(checked) == 10 else None
    except ValueError:
        day = None
    if day is None or day > date.today():
        raise ValueError("checked is a past or present day, YYYY-MM-DD")
    p = _store(store)
    rec = {"part": part.strip(), "vendor": vendor.strip().lower(), "price_breaks": [list(b) for b in br],
           "currency": currency.strip().upper(), "stock": stock, "source": source.strip(), "checked": day.isoformat()}
    p.parent.mkdir(parents=True, exist_ok=True)
    with _locked(p):
        data = _read(p)
        data.setdefault(rec["part"].upper(), {})[rec["vendor"]] = rec
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, p)
    return rec


@mcp.tool()
def lookup_price(part: str, vendor: str | None = None, quantity: int = 1, max_age_days: int = 30,
                 store: str | None = None) -> dict:
    """What the price record holds for a part: each vendor's record with what quantity costs there
    (unit price at that break, how many you must buy, short_stock when the stock seen was less),
    where and when it was seen, and whether it is older than max_age_days. Fresh records come first,
    cheapest first within a currency. With no fresh record, 'look_at' says where to look it up;
    then record_price what you find."""
    _whole(quantity, "quantity", 1)
    _whole(max_age_days, "max_age_days", 0)
    if not isinstance(part, str) or not part.strip() or not (vendor is None or isinstance(vendor, str)):
        raise ValueError("part is required, and vendor is a vendor id or None")
    v = vendor.strip().lower() if vendor else None
    today = date.today()
    found = [{**rec, **_price(rec, quantity, today, max_age_days), "quantity": quantity}
             for vid, rec in _read(_store(store)).get(part.strip().upper(), {}).items() if v in (None, vid)]
    found.sort(key=lambda r: (r["stale"], r["currency"], r["unit_price"]))
    out = {"part": part.strip(), "found": found}
    if all(r["stale"] for r in found):
        out["look_at"] = _look_at(v)
    return out


@mcp.tool()
def estimate_cost(board_path: str, quantity: int, vendor: str = "lcsc", extra: list[dict] | None = None,
                  max_age_days: int = 30, store: str | None = None) -> dict:
    """Total what building `quantity` boards costs from the price record. Each BOM line (grouped as
    fab_package groups it, by value, footprint and part number) is priced at `vendor` for
    refs x quantity, buying at least the smallest break. extra: other costs you looked up, e.g. the
    PCB and assembly quote, [{"item": "PCB, 5 pcs", "cost": 7.0, "currency": "USD", "source": "..."}].
    Returns each line, totals per currency, the per-board cost, and what needs a look: no part
    number or no price (left out of the totals), stale prices, minimum orders above the need and
    short stock (counted, but named), with look_at saying where to look them up."""
    from .fab import bom_lines
    if not isinstance(vendor, str) or not vendor.strip():
        raise ValueError("vendor is a vendor id such as 'lcsc'")
    _whole(quantity, "quantity", 1)
    _whole(max_age_days, "max_age_days", 0)
    if extra is not None and not isinstance(extra, list):
        raise ValueError("extra is a list of {'item', 'cost', 'source', 'currency'?}")
    others = []
    for e in extra or []:
        c, cur = (e.get("cost"), e.get("currency", "USD")) if isinstance(e, dict) else (None, None)
        if not isinstance(e, dict) or not isinstance(e.get("item"), str) or not isinstance(e.get("source"), str) \
                or not isinstance(c, (int, float)) or isinstance(c, bool) or not 0 <= c <= 1e12 \
                or not isinstance(cur, str) or not cur.isalpha() or len(cur) != 3:
            raise ValueError("each extra is {'item': str, 'cost': number >= 0, 'source': str, 'currency'?: 'USD'}")
        others.append({"item": e["item"], "cost": float(c), "currency": cur.upper(), "source": e["source"]})
    v = vendor.strip().lower()
    today = date.today()
    records = _read(_store(store))
    lines, totals = [], {}
    no_part, no_price, stale, moq, short = [], [], [], [], []
    for (value, fp, part), refs in bom_lines(load(board_path)).items():
        line = {"refs": refs, "value": value, "footprint": fp, "part": part, "qty": len(refs) * quantity}
        lines.append(line)
        rec = records.get(part.upper(), {}).get(v) if part else None
        if rec is None:
            (no_price if part else no_part).append(part or refs)
            continue
        pr = _price(rec, line["qty"], today, max_age_days)
        line.update({k: pr[k] for k in ("unit_price", "buy_qty", "cost")}, currency=rec["currency"],
                    source=rec["source"], checked=rec["checked"])
        stale += [part] if pr["stale"] else []
        moq += [part] if pr["buy_qty"] > line["qty"] else []
        short += [part] if "short_stock" in pr else []
        totals[rec["currency"]] = totals.get(rec["currency"], 0.0) + pr["cost"]
    for o in others:
        totals[o["currency"]] = totals.get(o["currency"], 0.0) + o["cost"]
    out = {"quantity": quantity, "vendor": v, "lines": lines, "extra": others,
           "total": {c: round(t, 2) for c, t in totals.items()},
           "per_board": {c: round(t / quantity, 4) for c, t in totals.items()},
           "complete": not (no_part or no_price), "no_part_number": no_part, "no_price": no_price,
           "stale": stale, "above_need_minimum": moq, "short_stock": short}
    if no_price or stale or short:
        out["look_at"] = _look_at(v)
    return out
