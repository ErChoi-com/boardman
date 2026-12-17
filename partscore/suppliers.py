"""Supplier adapters: where prices, stock, listing tier and lifecycle come from.

The scorer only ever talks to `SupplierAdapter`. Which adapter serves which supplier is config:

    "suppliers": {"<name>": {"adapter": "package.module:Class", "params": {...}, "fees": {...}}}

so adding a supplier means a config entry (and, for a new data source, a new adapter class),
never a change to the scorer. Every adapter answers from a dated snapshot, so a run can be
repeated; an adapter that reads a live source should write a snapshot first (see `capture`)
and score from that.
"""
from __future__ import annotations

import hashlib
import importlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import ConfigError


@dataclass(frozen=True)
class Offer:
    """One supplier's offer for one part, as of the snapshot date."""
    part: str
    supplier: str
    price_breaks: tuple          # ((min_qty, unit_price), ...) ascending min_qty
    stock: float | None          # None: the snapshot doesn't say
    tier: str | None = None      # supplier's listing class, e.g. a fee tier; meaning is config
    listing: str | None = None   # fee is charged once per listing per order; defaults to part
    lifecycle: Any = None        # a state, or a list of states or {state, source, as_of} reports
    currency: str | None = None
    extra: dict = field(default_factory=dict)

    def unit_price(self, qty: float) -> float:
        """Unit price at the break that applies to qty (the smallest break if qty is below it)."""
        if not self.price_breaks:
            raise ConfigError(f"{self.supplier}:{self.part} has no price")
        price = self.price_breaks[0][1]
        for q, p in self.price_breaks:
            if qty >= q:
                price = p
        return float(price)


@dataclass(frozen=True)
class SnapshotInfo:
    supplier: str
    as_of: str
    source: str
    digest: str


class SupplierAdapter:
    """Interface. Subclasses implement offers() and snapshot_info(); attributes() is optional."""

    def __init__(self, name: str, **params: Any):
        self.name = name
        self.params = params

    def offers(self, parts: list[str]) -> dict[str, Offer]:
        """Offers for whichever of `parts` this supplier lists; a part it doesn't list is left out."""
        raise NotImplementedError

    def snapshot_info(self) -> SnapshotInfo:
        raise NotImplementedError

    def attributes(self, parts: list[str]) -> dict[str, dict]:
        """Part attributes this source knows (ratings, footprint ...). Empty by default."""
        return {}


def _offer_from(supplier: str, part: str, d: dict, currency: str | None) -> Offer:
    breaks = d.get("price_breaks")
    if not isinstance(breaks, list) or not breaks:
        raise ConfigError(f"{supplier}:{part}: price_breaks must be a non-empty list of [qty, price]")
    try:
        pb = tuple(sorted((float(q), float(p)) for q, p in breaks))
    except (TypeError, ValueError) as e:
        raise ConfigError(f"{supplier}:{part}: bad price_breaks {breaks!r}") from e
    if any(p < 0 or q < 0 for q, p in pb):
        raise ConfigError(f"{supplier}:{part}: negative price or quantity")
    known = {"price_breaks", "stock", "tier", "listing", "lifecycle", "currency"}
    return Offer(part=part, supplier=supplier, price_breaks=pb, stock=d.get("stock"), tier=d.get("tier"),
                 listing=d.get("listing") or part, lifecycle=d.get("lifecycle"),
                 currency=d.get("currency", currency), extra={k: v for k, v in d.items() if k not in known})


class SnapshotSupplier(SupplierAdapter):
    """Reads a dated JSON snapshot:

        {"supplier": "...", "as_of": "YYYY-MM-DD", "source": "where the numbers came from",
         "currency": "...", "offers": {"<part>": {"price_breaks": [[1, 0.12], [100, 0.08]],
             "stock": 1234, "tier": "...", "listing": "...", "lifecycle": "..."}},
         "parts": {"<part>": {attributes ...}}}           (parts optional)

    params: path (required)."""

    def __init__(self, name: str, path: str | None = None, **params: Any):
        super().__init__(name, path=path, **params)
        if not path:
            raise ConfigError(f"supplier '{name}': SnapshotSupplier needs params.path")
        raw = Path(path).read_bytes()
        try:
            self.data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ConfigError(f"supplier '{name}': snapshot {path} is not JSON: {e}") from e
        for k in ("as_of", "offers"):
            if k not in self.data:
                raise ConfigError(f"supplier '{name}': snapshot {path} has no '{k}'")
        self._info = SnapshotInfo(name, str(self.data["as_of"]), str(self.data.get("source", "")),
                                  hashlib.sha256(raw).hexdigest())

    def offers(self, parts: list[str]) -> dict[str, Offer]:
        cur = self.data.get("currency")
        return {p: _offer_from(self.name, p, self.data["offers"][p], cur) for p in parts if p in self.data["offers"]}

    def attributes(self, parts: list[str]) -> dict[str, dict]:
        src = self.data.get("parts") or {}
        return {p: src[p] for p in parts if p in src}

    def snapshot_info(self) -> SnapshotInfo:
        return self._info


def load_class(dotted: str):
    mod, _, cls = dotted.partition(":")
    try:
        return getattr(importlib.import_module(mod), cls)
    except (ImportError, AttributeError) as e:
        raise ConfigError(f"can't load adapter '{dotted}': {e}") from e


def make_adapters(cfg: dict, names: set[str]) -> dict[str, SupplierAdapter]:
    sups = cfg.get("suppliers") or {}
    out = {}
    for n in sorted(names):
        if n not in sups:
            raise ConfigError(f"no supplier '{n}' in config (known: {sorted(sups)})")
        cls = load_class(sups[n]["adapter"])
        if not (isinstance(cls, type) and issubclass(cls, SupplierAdapter)):
            raise ConfigError(f"supplier '{n}': {sups[n]['adapter']} is not a SupplierAdapter")
        out[n] = cls(n, **(sups[n].get("params") or {}))
    return out


def capture(adapter: SupplierAdapter, parts: list[str], as_of: str, source: str, path: str | Path) -> Path:
    """Write what an adapter (e.g. a live one) says now as a snapshot SnapshotSupplier can read."""
    offers = adapter.offers(parts)
    data = {"supplier": adapter.name, "as_of": as_of, "source": source,
            "offers": {p: {"price_breaks": [list(b) for b in o.price_breaks], "stock": o.stock, "tier": o.tier,
                           "listing": o.listing, "lifecycle": o.lifecycle, "currency": o.currency, **o.extra}
                       for p, o in offers.items()},
            "parts": adapter.attributes(parts)}
    p = Path(path)
    p.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    return p
