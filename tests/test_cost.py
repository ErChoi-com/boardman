"""Cost tools: record_price keeps what the agent looked up, lookup_price reads it back with its age,
and estimate_cost totals a board's BOM from it, naming every line it could not price.

Filled from tests/TEMPLATE_test.py (quality/properties.py)."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.output import cost as C
from kicad_mcp.pcb.board import place_footprint, set_board_outline
from kicad_mcp.pcb.pcb_more import set_footprint_field
from kicad_mcp.design.project import create_project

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
    C.record_price("C25804", "mouser", [[1, 0.001]], "d", currency="EUR", store=store)
    assert [x["vendor"] for x in C.lookup_price("C25804", store=store)["found"]] == ["mouser", "lcsc", "digikey"]
    # names that share an "@" or a case stay apart
    C.record_price("C1@2", "a", [[1, 1.0]], "e", store=store)
    C.record_price("C1", "2@a", [[1, 2.0]], "f", store=store)
    assert [x["source"] for x in C.lookup_price("c1@2", store=store)["found"]] == ["e"]
    assert [x["source"] for x in C.lookup_price("C1", store=store)["found"]] == ["f"]


def test_concurrent_writers_keep_every_record(work):
    """Twenty writers at once, as when two servers share the price file: every record is kept and
    the file stays valid JSON. Fails on a lost record, a crash or a lock left behind."""
    from concurrent.futures import ThreadPoolExecutor
    store = str(work / "p.json")
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: C.record_price(f"C{i}", "lcsc", [[1, i / 100]], "s", store=store), range(20)))
    assert all(C.lookup_price(f"C{i}", store=store)["found"][0]["unit_price"] == i / 100 for i in range(20))
    assert sorted(p.name for p in work.iterdir()) == ["p.json", "p.json.lock"]


def test_a_lock_file_left_by_a_crash_does_not_block_and_a_failed_write_leaves_nothing(work):
    """The .lock file a crashed server leaves is no lock (the OS lock went with it), and a write that
    fails half way keeps the old file and leaves no temp file. Fails on a wait, a lost record or
    a stray file."""
    import time
    store = work / "p.json"
    (work / "p.json.lock").write_text("", encoding="utf-8")
    t = time.monotonic()
    C.record_price("C1", "lcsc", [[1, 1.0]], "x", store=str(store))
    assert time.monotonic() - t < 2
    text = store.read_text(encoding="utf-8")
    real = C.json.dump

    def broken(*a, **k):
        raise OSError("disk full")
    C.json.dump = broken
    try:
        C.record_price("C2", "lcsc", [[1, 2.0]], "y", store=str(store))
        raise AssertionError("the failed write was not reported")
    except OSError:
        pass
    finally:
        C.json.dump = real
    assert store.read_text(encoding="utf-8") == text
    assert sorted(p.name for p in work.iterdir()) == ["p.json", "p.json.lock"]


def test_the_store_must_be_a_json_price_file(work):
    """A store path that isn't .json, or a .json file that doesn't hold {part: {vendor: record}}:
    a plain ValueError naming the file, and the file left as it was (a design intent.json too, whose
    values are dicts of dicts but not price records). A store under ~ is under the home folder.
    Fails on a crash of another kind or an overwritten file."""
    for name, body in (("p.txt", None), ("list.json", "[1, 2]"), ("bad.json", "{not json"),
                       ("flat.json", '{"C1": 5}'),
                       ("intent.json", '{"rails": {"+3V3": {"nom": 3.3}}, "leds": {"default": {"vf": 2}}}'),
                       ("empty.json", '{"nets": {}}')):
        f = work / name
        if body is not None:
            f.write_text(body, encoding="utf-8")
        for call in (lambda: C.record_price("C1", "lcsc", [[1, 1.0]], "x", store=str(f)),
                     lambda: C.lookup_price("C1", store=str(f))):
            try:
                call()
                raise AssertionError(f"accepted {name}")
            except ValueError as e:
                assert name in str(e), e
        assert (f.read_text(encoding="utf-8") if body is not None else not f.exists()) in (body, True)
    assert C._store("~/p.json") == Path.home() / "p.json"


def test_the_cheapest_for_the_quantity_comes_first(work):
    """A lower unit price with a minimum order of 1000 is dearer for 10 parts than a higher price
    from 1: lookup_price lists by what the quantity costs. Fails if the unit price decides."""
    store = str(work / "p.json")
    C.record_price("C7", "lcsc", [[1000, 0.005]], "a", store=store)
    C.record_price("C7", "digikey", [[1, 0.01]], "b", store=store)
    assert [r["vendor"] for r in C.lookup_price("C7", quantity=10, store=store)["found"]] == ["digikey", "lcsc"]
    assert [r["vendor"] for r in C.lookup_price("C7", quantity=5000, store=store)["found"]] == ["lcsc", "digikey"]


def test_missing_or_stale_prices_say_where_to_look(work):
    """No record, or only an old one: look_at lists the vendors that sell parts, with their sites,
    and a stale record is marked stale. Fails if a stale price reads as fresh or no vendor is offered."""
    store = str(work / "p.json")
    r = C.lookup_price("C1", store=store)
    assert r["found"] == [] and [v["id"] for v in r["look_at"]] == ["lcsc", "digikey", "mouser"]
    assert all(v["site"].startswith("https://") for v in r["look_at"])
    assert [v["id"] for v in C.lookup_price("C1", vendor="jlcpcb", store=store)["look_at"]] == ["jlcpcb"]
    assert [v["id"] for v in C.lookup_price("C1", vendor="nobody", store=store)["look_at"]] == ["lcsc", "digikey", "mouser"]
    C.record_price("C1", "lcsc", [[1, 1.0]], "x", checked=OLD, store=store)
    r = C.lookup_price("C1", store=store)
    assert r["found"][0]["stale"] and r["found"][0]["age_days"] == 90 and r["look_at"]
    assert not C.lookup_price("C1", max_age_days=90, store=store)["found"][0]["stale"]
    r = C.lookup_price("C1", max_age_days=89, store=store)
    assert r["found"][0]["stale"] and r["look_at"]
    C.record_price("C1", "digikey", [[1, 2.0]], "y", currency="USD", store=store)       # dearer, and of today
    C.record_price("C1", "mouser", [[1, 0.5]], "z", currency="EUR", checked=OLD, store=store)
    assert [(f["vendor"], f["stale"]) for f in C.lookup_price("C1", store=store)["found"]] == [
        ("digikey", False), ("mouser", True), ("lcsc", True)]


def test_minimum_order_and_short_stock_are_priced_and_named(work):
    """Below the smallest break you buy that many, and the cost says so; stock below what you buy is
    named. Fails if a minimum order is priced as the quantity asked for, or short stock is silent."""
    store = str(work / "p.json")
    C.record_price("C9", "lcsc", [[100, 0.5], [1000, 0.4]], "x", stock=150, store=store)
    (r,) = C.lookup_price("C9", quantity=1, store=store)["found"]
    assert (r["buy_qty"], r["unit_price"], r["cost"]) == (100, 0.5, 50.0) and "short_stock" not in r
    C.record_price("C10", "lcsc", [[1, 0.5]], "x", stock=0, store=store)       # sold out is the shortest stock there is
    (r,) = C.lookup_price("C10", quantity=1, store=store)["found"]
    assert r["short_stock"] == 0
    (r,) = C.lookup_price("C9", quantity=200, store=store)["found"]
    assert (r["buy_qty"], r["cost"], r["short_stock"]) == (200, 100.0, 150)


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
           dict(currency="dollars"), dict(stock=-1), dict(stock=True), dict(part=""), dict(vendor=None),
           dict(price_breaks=[[float("inf"), 1]]), dict(price_breaks=[[1, 10**400]]), dict(price_breaks=[[1.7, 1]]),
           dict(price_breaks=[["5", "0.1"]]), dict(price_breaks=[[True, 1]]), dict(checked="20261201"),
           dict(checked=[]), dict(checked={}), dict(store=5), dict(store=[]), dict(stock=10**400)]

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
    assert r["stale"] == ["C14663"] and r["no_price"] == [] and [v["id"] for v in r["look_at"]] == ["lcsc"]
    assert r["total"] == {"USD": round(100 * 0.0011 + 50 * 0.005, 2)}
    # a part priced in another currency is totalled in it; a minimum order and short stock are named
    C.record_price("C14663", "lcsc", [[4000, 0.001]], "lcsc", currency="EUR", stock=10, store=store)
    r = C.estimate_cost(b, 50, store=store)
    assert r["total"] == {"USD": 0.11, "EUR": 4.0}
    assert r["above_need_minimum"] == ["C14663"] and r["short_stock"] == ["C14663"]


def test_one_part_on_several_lines_is_bought_together(work):
    """Two BOM lines on one LCSC number (a 10k and a 10k_PULLUP, so fab_package keeps them apart):
    the price break is chosen for their combined quantity and a minimum order is bought once, on
    the first line. Catches: each line priced at its own quantity (a missed break, the minimum
    order counted twice), a shared part named twice."""
    b = _board(work)
    set_footprint_field(b, "R3", "LCSC", "C25804")   # R3 is a 1k with another value: its own line
    store = str(work / "p.json")
    C.record_price("C25804", "lcsc", [[1, 0.002], [100, 0.0011]], "lcsc", store=store)
    r = C.estimate_cost(b, 40, store=store)        # 80 + 40 = 120 together: the 100 break
    lines = {tuple(x["refs"]): x for x in r["lines"]}
    assert lines[("R1", "R2")]["unit_price"] == lines[("R3",)]["unit_price"] == 0.0011, r["lines"]
    assert r["total"] == {"USD": round(120 * 0.0011, 2)} and r["no_price"] == ["C14663"], r
    C.record_price("C25804", "lcsc", [[500, 0.001]], "lcsc", store=store)   # a 500 minimum order
    r = C.estimate_cost(b, 40, store=store)
    lines = {tuple(x["refs"]): x for x in r["lines"]}
    assert lines[("R1", "R2")]["buy_qty"] == 500 - 40 and lines[("R3",)]["buy_qty"] == 40, r["lines"]
    assert r["total"] == {"USD": 0.5} and r["above_need_minimum"] == ["C25804"], r
    C.record_price("C14663", "lcsc", [[1, 0.01]], "lcsc", store=store)
    set_footprint_field(b, "C1", "LCSC", "C25804")   # a third line on it, still named once
    r = C.estimate_cost(b, 40, store=store)
    assert r["above_need_minimum"] == ["C25804"] and r["total"] == {"USD": 0.5}, r


def test_estimate_cost_keeps_currencies_apart_and_refuses_bad_input(work):
    """A EUR extra is totalled on its own, never added to USD. A bad quantity or extra is refused.
    Fails if currencies are mixed or bad input is accepted."""
    b = _board(work)
    store = str(work / "p.json")
    C.record_price("C25804", "lcsc", [[1, 0.01]], "lcsc", store=store)
    r = C.estimate_cost(b, 1, extra=[{"item": "stencil", "cost": 5, "currency": "eur", "source": "q"}], store=store)
    assert r["total"] == {"USD": 0.02, "EUR": 5.0}
    bad = [dict(quantity=0), dict(quantity=True), dict(quantity=10**400), dict(extra=5),
           dict(extra=[{"item": "x", "cost": -1, "source": "q"}]), dict(extra=[{"item": "x", "cost": 1}]),
           dict(extra=["x"]), dict(extra=[{"item": "x", "cost": 10**400, "source": "q"}]),
           dict(extra=[{"item": "x", "cost": 1, "source": "q", "currency": "dollars"}]), dict(max_age_days=None),
           dict(max_age_days="30"), dict(store=5), dict(vendor=None)]
    for kw in bad:
        try:
            C.estimate_cost(**(dict(board_path=b, quantity=1, store=store) | kw))
        except ValueError:
            continue
        raise AssertionError(f"accepted {kw}")
    for kw in (dict(quantity=0), dict(max_age_days=None), dict(store=5), dict(vendor=3), dict(part=None)):
        try:
            C.lookup_price(**(dict(part="C1", store=store) | kw))
        except ValueError:
            continue
        raise AssertionError(f"accepted {kw}")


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
