"""What the user keeps outlives a kill, a full disk, a file another program holds and two servers at once.

Uses the templates of quality/failures.py and threads.py. Two saves are safe today: the project file when a
drawing sheet is assigned, and the price record. Saving a schematic, or net colours into the project file, is
not: both write in place, so a kill halfway leaves an empty file (docs/known-faults.md has the reproduction).
Add them here when that is fixed (branch storage-layer).
"""
from __future__ import annotations

import json

from quality import failures as F
from quality import threads as T


def test_assigning_a_drawing_sheet_keeps_the_project_file_whole(work):
    """Fails if the .kicad_pro is emptied before its new text is on the disk, or an error is hidden: a project file
    cut short loses the design rules and net classes."""
    from kicad_mcp.output import drawing_sheet as DS

    sheets = ["a.kicad_wks", "b.kicad_wks"]
    for name in sheets:         # outside the folder where things go wrong: only the project file is under test
        (work / name).write_text("(kicad_wks (version 20231118) (generator pl_editor))\n", encoding="utf-8")

    def save(folder, sheet):
        pro = folder / "t.kicad_pro"
        if not pro.exists():
            pro.write_text(json.dumps({"net_settings": {"classes": [{"name": "Default"}]}}), encoding="utf-8")
        DS.assign_drawing_sheet(str(pro), str(work / sheet))

    def load(folder):
        data = json.loads((folder / "t.kicad_pro").read_text(encoding="utf-8"))
        assert data["net_settings"] == {"classes": [{"name": "Default"}]}
        return data["schematic"]["page_layout_descr_file"]

    F.survives_faults(save, load, lambda rng: tuple(rng.sample(sheets, 2)))


def _record(store, part, price):
    from kicad_mcp.output import cost as C
    C.record_price(part, "lcsc", [[1, price]], "a product page", store=str(store))


def _prices(store):
    from kicad_mcp.output import cost as C
    return {part: C.lookup_price(part, store=str(store))["found"][0]["unit_price"]
            for part in json.loads(store.read_text(encoding="utf-8"))}


def test_the_price_record_survives_a_save_that_breaks_off(monkeypatch):
    """Fails if the price file is rewritten in place, so a kill or a full disk loses every price, or if saving one
    part drops another. record_price writes its new file through a descriptor, which the template can't see:
    here the same calls open it by name."""
    from kicad_mcp.output import cost as C

    def mkstemp(dir, prefix, suffix):       # noqa: A002  (tempfile's own argument names)
        path = str(dir / f"{prefix}new{suffix}")
        return path, path
    monkeypatch.setattr(C.tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(C.os, "fdopen", lambda path, *a, **k: open(path, *a, **k))

    def save(folder, price):
        store = folder / "prices.json"
        if not store.exists():
            _record(store, "C2", 0.25)
        _record(store, "C1", price)

    def load(folder):
        prices = _prices(folder / "prices.json")
        assert prices["C2"] == 0.25
        return prices

    F.survives_faults(save, load, lambda rng: (rng.randint(1, 50) / 100, rng.randint(51, 99) / 100))


def test_two_servers_recording_prices_lose_none(work):
    """Fails if a price is read, changed and written back without the lock: two at once would keep only one."""
    stores = iter(range(10**6))

    def new_store():
        d = work / f"s{next(stores)}"
        d.mkdir()
        return d / "prices.json"

    T.safe_under_threads(new_store, lambda store, part, inside: _record(store, part, 0.5),
                         lambda rng: [f"C{n}" for n in rng.sample(range(100), 4)],
                         holds=lambda store, parts, _: _prices(store) == dict.fromkeys(parts, 0.5),
                         seeds=range(6), timeout=60)


def test_a_symbol_library_is_searched_once(monkeypatch):
    """Fails if each symbol looked up scans the whole library again, as it did until e4863ab: a test that looks
    up every derived symbol then ran past CI's 10 minutes on Windows."""
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.kicad import sexpr as S

    def use(names, counted):
        lib = "(kicad_symbol_lib\n" + "".join(f'\t(symbol "{n}"\n\t)\n' for n in sorted(set(names))) + ")\n"
        SC._lib_index.cache_clear()
        blocks, scan = S.top_level_blocks, counted(lambda text, head: list(blocks(text, head)))
        monkeypatch.setattr(S, "top_level_blocks", scan)
        try:
            for n in names:
                assert SC._lib_block(lib, n).startswith(f'(symbol "{n}"')
        finally:
            monkeypatch.setattr(S, "top_level_blocks", blocks)
            SC._lib_index.cache_clear()

    F.calls_at_most(use, lambda rng: [f"P{rng.randint(0, 5)}" for _ in range(8)], seeds=range(30))
