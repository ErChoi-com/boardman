"""Cost tools: record_price keeps what the agent looked up, lookup_price reads it back with its age,
and estimate_cost totals a board's BOM from it, naming every line it could not price.

Filled from tests/TEMPLATE_test.py (quality/properties.py)."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import cost as C
from kicad_mcp.board import place_footprint, set_board_outline
from kicad_mcp.pcb_more import set_footprint_field
from kicad_mcp.project import create_project

R0603 = "Resistor_SMD:R_0603_1608Metric"
C0603 = "Capacitor_SMD:C_0603_1608Metric"
TODAY = date.today()
OLD = (TODAY - timedelta(days=90)).isoformat()


def _gen_breaks(rng):
    qs = sorted(rng.sample(range(1, 5000), rng.randint(1, 5)))
    prices = sorted((round(rng.uniform(0.0005, 2.0), 4) for _ in qs), reverse=True)
    return [[q, p] for q, p in zip(qs, prices)], rng.randint(1, 6000)


def _unit_by_hand(breaks, qty):
    best = breaks[0][1]
    for q, p in breaks:
        if q <= qty:
            best = p
    return best


def test_lookup_returns_the_recorded_price_at_each_quantity(work):
    """For random price breaks and quantities, lookup_price gives the price of the largest break
    not above the quantity, with the source and day it was recorded. Fails on a wrong break or a
    lost field."""
    store = str(work / "p.json")

    def run(case):
        breaks, qty = case
        C.record_price("C25804", "lcsc", breaks, "lcsc.com product page", store=store)
        r = C.lookup_price("c25804", quantity=qty, store=store)
        (rec,) = r["found"]
        assert rec["source"] == "lcsc.com product page" and rec["checked"] == TODAY.isoformat()
        assert not rec["stale"] and "look_at" not in r
        return rec["unit_price"]

    P.matches_reference(run, lambda case: _unit_by_hand(*case), _gen_breaks)


def test_a_new_record_replaces_the_old_one_for_that_vendor_only(work):
    """Recording again at the same vendor replaces the record; another vendor's stays. The cheapest
    fresh record comes first. Fails if records pile up or one vendor overwrites another."""
    store = str(work / "p.json")
    C.record_price("C25804", "lcsc", [[1, 0.01]], "a", store=store)
    C.record_price("C25804", "LCSC", [[1, 0.002]], "b", store=store)
    C.record_price("C25804", "digikey", [[1, 0.10]], "c", store=store)
    r = C.lookup_price("C25804", store=store)
    assert [(x["vendor"], x["unit_price"], x["source"]) for x in r["found"]] == \
        [("lcsc", 0.002, "b"), ("digikey", 0.10, "c")]
    assert [x["vendor"] for x in C.lookup_price("C25804", vendor="digikey", store=store)["found"]] == ["digikey"]


def test_missing_or_stale_prices_say_where_to_look(work):
    """No record, or only an old one: look_at lists the vendors that sell parts, with their sites,
    and a stale record is marked stale. Fails if a stale price reads as fresh or no vendor is offered."""
    store = str(work / "p.json")
    r = C.lookup_price("C1", store=store)
    assert r["found"] == [] and {v["id"] for v in r["look_at"]} >= {"lcsc", "digikey", "mouser"}
    assert all(v["site"].startswith("https://") for v in r["look_at"])
    assert [v["id"] for v in C.lookup_price("C1", vendor="lcsc", store=store)["look_at"]] == ["lcsc"]
    C.record_price("C1", "lcsc", [[1, 1.0]], "x", checked=OLD, store=store)
    r = C.lookup_price("C1", store=store)
    assert r["found"][0]["stale"] and r["found"][0]["age_days"] == 90 and r["look_at"]
    assert not C.lookup_price("C1", max_age_days=100, store=store)["found"][0]["stale"]


def test_record_price_refuses_bad_records_and_keeps_the_file(work):
    """Missing source, bad breaks, a future day, wrong types: a plain ValueError and the stored
    file untouched. Fails on a crash of another kind or a bad record saved."""
    store = work / "p.json"
    C.record_price("C1", "lcsc", [[1, 1.0]], "x", store=str(store))
    text = store.read_text(encoding="utf-8")
    future = (TODAY + timedelta(days=2)).isoformat()
    bad = [dict(source=""), dict(source=None), dict(price_breaks=[]), dict(price_breaks=[[0, 1.0]]),
           dict(price_breaks=[[1, -1]]), dict(price_breaks=[[1, 1], [1, 2]]), dict(price_breaks=[[1, float("nan")]]),
           dict(price_breaks="cheap"), dict(price_breaks=[[1]]), dict(checked=future), dict(checked="yesterday"),
           dict(currency="dollars"), dict(stock=-1), dict(stock=True), dict(part=""), dict(vendor=None)]

    def call(kw):
        args = dict(part="C2", vendor="lcsc", price_breaks=[[1, 1.0]], source="s", store=str(store)) | kw
        C.record_price(**args)
        raise AssertionError(f"accepted {kw}")

    P.never_crashes(call, lambda rng: bad[rng.randrange(len(bad))], allowed=(ValueError,), seeds=range(len(bad) * 3))
    assert store.read_text(encoding="utf-8") == text


def _board(work):
    pr = create_project(str(work / "b"), "t")
    b = pr["board"]
    set_board_outline(b, 100, 100, 40, 30)
    for ref, fp, val, x in (("R1", R0603, "10k", 105), ("R2", R0603, "10k", 110), ("R3", R0603, "1k", 115),
                            ("C1", C0603, "100n", 120)):
        place_footprint(b, fp, ref, val, x, 110)
    for ref, part in (("R1", "C25804"), ("R2", "C25804"), ("C1", "C14663")):
        set_footprint_field(b, ref, "LCSC", part)
    return b


def test_estimate_cost_totals_the_bom_and_names_what_it_could_not_price(work):
    """Two 10k on one LCSC number, a 1k with none, a capacitor with no price recorded, a PCB quote
    as an extra. For 50 boards: the 10k line is 100 parts at the 100 break; the total is that plus
    the extra; the 1k and the capacitor are named, and the estimate says it is incomplete. Then the
    capacitor gets an old price: it is counted and named stale. Fails on a wrong break, a wrong sum,
    or a line silently left out."""
    b = _board(work)
    store = str(work / "p.json")
    C.record_price("C25804", "lcsc", [[1, 0.002], [100, 0.0011], [1000, 0.0008]], "lcsc", store=store)
    pcb = {"item": "PCB, 50 pcs", "cost": 12.5, "currency": "USD", "source": "jlcpcb quote"}
    r = C.estimate_cost(b, 50, extra=[pcb], store=store)
    lines = {tuple(x["refs"]): x for x in r["lines"]}
    assert lines[("R1", "R2")]["qty"] == 100 and lines[("R1", "R2")]["unit_price"] == 0.0011
    assert r["total"] == {"USD": round(100 * 0.0011 + 12.5, 2)}
    assert r["per_board"] == {"USD": round((100 * 0.0011 + 12.5) / 50, 4)}
    assert r["no_part_number"] == [["R3"]] and r["no_price"] == ["C14663"] and not r["complete"]
    assert "cost" not in lines[("R3",)] and "cost" not in lines[("C1",)]
    C.record_price("C14663", "lcsc", [[1, 0.005]], "lcsc", checked=OLD, store=store)
    r = C.estimate_cost(b, 50, store=store)
    assert r["stale"] == ["C14663"] and r["no_price"] == []
    assert r["total"] == {"USD": round(100 * 0.0011 + 50 * 0.005, 2)}


def test_estimate_cost_keeps_currencies_apart_and_refuses_bad_input(work):
    """A EUR extra is totalled on its own, never added to USD. A bad quantity or extra is refused.
    Fails if currencies are mixed or bad input is accepted."""
    b = _board(work)
    store = str(work / "p.json")
    C.record_price("C25804", "lcsc", [[1, 0.01]], "lcsc", store=store)
    r = C.estimate_cost(b, 1, extra=[{"item": "stencil", "cost": 5, "currency": "eur", "source": "q"}], store=store)
    assert r["total"] == {"USD": 0.02, "EUR": 5.0}
    for q, extra in ((0, None), (True, None), (1, [{"item": "x", "cost": -1, "source": "q"}]),
                     (1, [{"item": "x", "cost": 1}]), (1, ["x"])):
        try:
            C.estimate_cost(b, q, extra=extra, store=store)
        except ValueError:
            continue
        raise AssertionError(f"accepted {q}, {extra}")


def test_vendor_list_is_guidance_only():
    """Each vendor has an id, a name, its own https home site and what it is for, and nothing that
    ties the tools to one site's pages. Fails on a duplicate id, a non-https site, a path or query in
    a site, or an unknown role."""
    vs = json.loads(Path(C._VENDORS).read_text(encoding="utf-8"))["vendors"]
    assert len({v["id"] for v in vs}) == len(vs)
    for v in vs:
        assert set(v) == {"id", "name", "site", "for", "part_numbers"}, v
        assert v["site"].startswith("https://") and v["site"].count("/") == 2 and "?" not in v["site"], v
        assert set(v["for"]) <= {"parts", "pcb", "assembly"} and v["for"], v
