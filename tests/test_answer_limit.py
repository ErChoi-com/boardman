"""No tool's answer dumps and none loses anything: one is at most answer.LIMIT characters, says what it left out, keeps what
failed, and read_answer returns the rest.

The mistakes worth catching: a list shortened with nothing said (a reader takes 50 of 8,000 tracks for all of them), a
failed check among the rows left out, a page skipped or read twice, and a new tool that answers past the limit.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import random
import re
import shutil
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp import answer, app
from kicad_mcp.compact import compact
from plain_answer import complete, plain, same, sorted_lists


def _call(name, **args):
    """What a client reads: the text of the answer, and its JSON."""
    out = asyncio.run(app.mcp.call_tool(name, args))
    assert isinstance(out, list), f"{name}: sent as data as well as text"
    text = "".join(b.text for b in out)
    return text, json.loads(text)


def _read(**k) -> dict:
    return json.loads(answer.dumps(answer.fit(answer.read(k["id"], k["path"], offset=k["offset"]))))


def _value(rng, depth=0):
    kind = rng.choice(["rows", "map", "text", "number", "record"] if depth < 3 else ["text", "number"])
    if kind == "rows":
        return [_value(rng, depth + 1) for _ in range(rng.choice([0, 3, 40, 400] if depth < 1 else [0, 3, 30]))]
    if kind == "map":
        return {f"/net {i}.{rng.randint(0, 9)}": _value(rng, depth + 2) for i in range(rng.choice([2, 30, 200]))}
    if kind == "record":
        return {"ref": f"R{rng.randint(1, 99)}", "layer": rng.choice(["F.Cu", "B.Cu"]), "at": [1.5, 2], "more": _value(rng, depth + 1)}
    return "x" * rng.choice([1, 30, 3000]) if kind == "text" else rng.random()


def _cut_paths(whole, sent, path=""):
    """Every place where the sent answer has less than the whole one."""
    if isinstance(whole, dict):
        gone = [k for k in whole if k not in sent]
        return ([path] if gone else []) + [p for k in whole if k in sent for p in _cut_paths(whole[k], sent[k], answer.key_path(path, k))]
    if isinstance(whole, list):
        sent = [x for x in sent if not (isinstance(x, str) and x.startswith("+"))]
        return ([path] if len(sent) < len(whole) else []) + [p for a, b in zip(whole, sent) for p in _cut_paths(a, b, f"{path}[*]")]
    return [] if whole == sent else [path]


def _any_row(path: str) -> str:
    """A path without which row or map key it goes through."""
    return re.sub(r'\[(?:"(?:[^"\\]|\\.)*"|\d+)\]', "[*]", path)


def test_texts_full_of_quotes_and_errors_keep_the_limit():
    """Catches: a text measured before it is escaped, and an error that lists thousands of lines."""
    rows = [{"text": '"quoted"\n' * 40, "n": i} for i in range(200)]
    assert len(answer.dumps(answer.fit({"rows": rows}))) <= answer.LIMIT
    whole = "first " + "x" * 50_000 + " the middle " + "x" * 50_000 + " last"
    said = answer.fit_error(whole)
    assert len(said) < answer.ERROR_LIMIT + 100 and said.startswith("first") and said.endswith("last") and "characters left out" in said
    key, got, at = re.search(r"id='(a\d+)'", said)[1], "", 0
    while at is not None:
        page = answer.read(key, offset=at)
        got, at = got + page["text"], page.get("next_offset")
    assert got == whole


def test_not_also_matches_rows_without_the_field():
    key = answer.STORE.keep(answer.dumps([{"net": None}, {"net": "GND"}, {"net": "SDA"}, {}]))
    assert answer.read(key, where={"net": {"not": "GND"}})["matching"] == 3


@pytest.mark.parametrize("seed", range(60))
def test_an_answer_fits_and_says_what_it_left_out(work, seed):
    rng = random.Random(seed)
    whole = {"passed": True, "count": 3, "a": _value(rng), "b": _value(rng), "c": _value(rng)}
    size = len(answer.dumps(whole))
    sent = answer.fit(whole, 6000)
    assert len(answer.dumps(sent)) <= 6000, len(answer.dumps(sent))
    if "cut" not in sent:
        assert same(plain(sent)) == same(whole)
        return
    assert size > 6000 and sent["passed"] is True and sent["count"] == 3
    note = sent["cut"]
    said = {_any_row(p) for p in note["shown"]}
    cut = {_any_row(p) for p in _cut_paths({k: same(whole)[k] for k in "abc"}, same(plain(sent)))}
    assert cut, "nothing seems cut, but the answer was too long"
    assert note.get("also_cut") or cut <= said, f"cut without a word: {cut - said}"
    # and what it names leads to all of it
    if size < 400_000:
        assert same(complete(sent, _read)) == same(whole)


def test_what_failed_is_kept(work):
    """Catches a failure lost among the rows left out."""
    rows = [{"check": f"c{i}", "status": "fail" if i % 100 == 7 else "pass", "text": "y" * 60} for i in range(1000)]
    sent = answer.fit({"passed": False, "checks": rows, "errors": [f"error {i}" for i in range(150)]}, 6000)
    assert [r for r in plain(sent["checks"]) if r["status"] == "fail"] == [r for r in rows if r["status"] == "fail"]
    assert plain(sent["errors"]) == [f"error {i}" for i in range(150)]
    assert sent["cut"]["shown"]["checks"]["by"]["status"] == {"pass": 990, "fail": 10}
    # the failed rows shown from further down don't count as read: `next` is the first row left out
    first_left = next(i for i, r in enumerate(rows) if r not in plain(sent["checks"]))
    assert sent["cut"]["shown"]["checks"]["next"] == first_left < len(plain(sent["checks"]))
    assert f"path='checks', offset={first_left}" in sent["cut"]["rest"]
    # more failures than any answer can hold: cut as well, and said so
    many = answer.fit({"errors": [f"error {i} " + "zy"[i % 2] * (50 + i % 60) for i in range(5000)]}, 6000)
    assert len(answer.dumps(many)) <= 6000 and "errors" in many["cut"]["warning"] and many["cut"]["shown"]["errors"].endswith("of 5000")


def test_the_rest_reads_back_whole(work):
    """The pages of a cut list, one after the other, are the list; filters and counts agree with it."""
    rows = [{"net": f"/N{i % 7}", "layer": ["F.Cu", "B.Cu"][i % 2], "len": i, "pads": [f"U{i}.{j}" for j in range(i % 40)]} for i in range(900)]
    sent = answer.fit({"tracks": rows, "+3V3 of": {"x.y": 1}})
    key = sent["cut"]["rest"].split("id='")[1].split("'")[0]
    got, at = [], 0
    while at is not None:
        text, page = _call("read_answer", id=key, path="tracks", offset=at, limit=400)
        assert len(text) <= answer.LIMIT
        got += plain(page["items"])
        at = page.get("next_offset")
    assert got == rows
    _, some = _call("read_answer", id=key, path="tracks", where={"layer": "B.Cu", "len": {">": 890}}, fields=["net", "len"])
    assert some["matching"] == 5 and plain(some["items"]) == [{"net": r["net"], "len": r["len"]} for r in rows if r["layer"] == "B.Cu" and r["len"] > 890]
    _, n = _call("read_answer", id=key, path="tracks", count_by="net")
    assert sum(r["count"] for r in plain(n["count_by"])) == 900 and len(plain(n["count_by"])) == 7
    _, one = _call("read_answer", id=key, path='["+3V3 of"]["x.y"]')
    assert one == {"value": 1}
    for bad, why in ((dict(id="a99999"), "call the tool again"), (dict(id=key, path="nope"), "tracks"), (dict(id=key, path="tracks[x"), "path")):
        with pytest.raises(Exception, match=why):
            _call("read_answer", **bad)


def test_a_list_the_tool_shortened_says_so(work):
    """Catches a tool's own limit read as everything there is, also in a short answer; all of it can be read without
    running the tool again."""
    assert answer.first([1, 2], 5) == [1, 2]
    assert answer.fit({"hits": answer.first([1, 2], 5)}) == {"hits": [1, 2]}
    sent = answer.fit({"hits": answer.first(range(90), 3)})
    assert sent["cut"]["shown"]["hits"] == "3 of 90" and sent["hits"] == [0, 1, 2]
    key = sent["cut"]["rest"].split("id='")[1].split("'")[0]
    assert answer.read(key, "hits", offset=3, limit=99)["items"] == list(range(3, 90))
    late = answer.fit({"log": answer.last(range(90), 3)})
    assert late["log"] == [87, 88, 89] and late["cut"]["shown"]["log"] == {"shown": "3 of 90", "next": 0} and "offset=0" in late["cut"]["rest"]
    assert complete(late, _read) == {"log": list(range(90))}
    bare = answer.fit(answer.first(range(90), 3))
    assert bare["count"] == 90 and bare["items"] == [0, 1, 2]
    long = answer.fit({"rows": answer.first([f"{i}" + "rs"[i % 2] * (30 + i % 50) for i in range(900)], 800)}, 3000)    # cut by the tool, then by the limit
    assert long["cut"]["shown"]["rows"] == f"{len(long['rows'])} of 900" and len(long["rows"]) < 60


def test_rows_given_twice_are_sent_once():
    """check_board gave every failure under its section and again in one list. Catches: the list sent twice, or lost for a caller
    in the package."""
    fails = answer.elsewhere(["erc: a", "erc: b"], "sections")
    assert fails == ["erc: a", "erc: b"]
    assert answer.fit({"failures": fails, "sections": {"erc": ["a", "b"]}}) == {"failures": {"count": 2, "in": "sections"}, "sections": {"erc": ["a", "b"]}}
    many = [f"part {i // 2}: x" for i in range(40)] + ["drawing: y"] * 9
    sent = answer.fit({"failures": answer.elsewhere(many, "sections")})["failures"]
    assert sent["count"] == 49 == sum(sent["kind"].values()) and sent["kind"]["drawing"] == 9
    assert answer.fit({"failures": answer.elsewhere([], "sections")}) == {"failures": []}


def test_a_name_that_is_not_there():
    """Catches: 40 names in alphabetical order for one mistyped letter, and nothing said of the others."""
    nets = [f"/bus/D{i}" for i in range(300)] + ["/USB_DP"]
    said = answer.near(nets, "USB_PD")
    assert said.startswith("/USB_DP") and said.endswith("of 301)") and len(said) < 200
    assert answer.near(["B", "A"], "x") == "A, B" and answer.near([], "x") == "none"


# ----------------------------------------------------------------------------- the short forms (compact.py)
def _row(rng, i):
    r = {"ref": f"R{i}", "type": rng.choice(["clearance", "courtyard"]), "severity": "error", "net": rng.choice(["GND", None, "/A.B"]),
         "at": {"x": rng.random() * 200, "y": float(i)}, "locked": rng.random() < 0.03, "count": rng.choice([0, 1, "1", 1.5]),
         "pads": [f"U{j}.{i}" for j in range(rng.randint(0, 4))]}
    if rng.random() < 0.2:
        r["note"] = rng.choice(["a {} b", "", 'say "x"', None])
    if rng.random() < 0.8:
        r["layer"] = rng.choice(["F.Cu", "B.Cu"])
    if rng.random() < 0.5:
        del r["count"]
    return r


@pytest.mark.parametrize("seed", range(80))
def test_the_short_forms_lose_nothing(seed):
    """Whatever compact writes reads back as the same rows in the same order; only complaints may come in groups. Catches: a
    row's own value lost under the usual one, 1 read for "1", a field that only a few rows have, a text with {} of its own."""
    rng = random.Random(seed)
    n = rng.choice([1, 2, 3, 4, 12, 60])
    rows = [_row(rng, i) for i in range(n)]
    texts = [rng.choice([f"wires_cross: U{i}.{rng.randint(1, 9)} crosses R{i} at ({i}.50, {i * 1.27:.2f})", f"{'a' * rng.randint(1, 40)} is a footprint with no datasheet here: draw it again",
                         "the same", f"set {{}} to {i}", "", f"U{i}"]) for i in range(n)]
    whole = {"rows": rows, "of": {r["ref"]: {k: v for k, v in r.items() if k != "ref"} for r in rows}, "texts": texts,
             "pairs": [[f"A{i // 5}", f"B{i}"] for i in range(n)], "sorted": sorted(rows, key=lambda r: r["type"]), "deep": [[rows], {"x": texts}]}
    short = compact(whole)
    assert same(plain(short)) == same(whole)
    assert len(answer.dumps(short)) <= len(answer.dumps(whole))
    for name in ("failures", "details"):        # in any order, but each of them
        for given in (rows, texts):
            got = plain(compact({name: given}))[name]
            assert sorted_lists(same(got)) == sorted_lists(same(given))


def test_the_short_forms_are_short():
    rows = [{"net": f"/bus/D{i % 40}", "layer": "F.Cu", "width_mm": 0.2, "locked": False, "x_mm": i * 0.1 + 0.2} for i in range(200)]
    assert len(answer.dumps(compact(rows))) < 0.35 * len(answer.dumps(rows))
    crossings = [f"wires_cross: the wire from U{i}.1 crosses the wire from U{i + 1}.2 at ({i}.5, 2.5) (51 crossings on the sheet)" for i in range(60)]
    assert len(answer.dumps(compact({"failures": crossings}))) < 0.35 * len(answer.dumps(crossings))
    # what tells one row from another is never only an exception to the usual
    mostly = [{"type": "clearance" if i else "short", "severity": "error" if i else "warning", "n": i} for i in range(50)]
    assert "usual" not in compact(mostly)


def test_no_limit_when_switched_off(work, monkeypatch):
    monkeypatch.setenv("KICAD_MCP_ANSWER_CHARS", "0")
    assert answer.fit(list(range(9999))) == list(range(9999))


def test_a_large_board_through_the_server(board):
    """The tools that answered with a whole board (1.6 million characters for list.tracks on KiCad's video demo)."""
    import pcbnew
    b = app.load(board)
    nets = [app.get_or_create_net(b, f"/bus/D{i}") for i in range(150)]
    for i in range(1500):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(app.pt(i % 50 * 2, i // 50 * 2))
        t.SetEnd(app.pt(i % 50 * 2 + 1.5, i // 50 * 2))
        t.SetWidth(app.width(0.2))
        t.SetNet(nets[i % 150])
        b.Add(t)
    for i in range(200):
        fp = app.load_footprint("Resistor_SMD:R_0402_1005Metric")
        fp.SetReference(f"R{i}")
        fp.SetPosition(app.pt(100 + i % 20 * 3, i // 20 * 3))
        b.Add(fp)
        for j, pad in enumerate(fp.Pads()):
            pad.SetNet(nets[(i + j) % 150])
    app.save(b, board)
    for name, kind in (("list", "tracks"), ("list", "footprints"), ("get", "ratsnest"), (None, "query_tracks")):
        args = {"board_path": board}
        text, got = _call(name, **{kind: args}) if name else _call(kind, **args)
        assert len(text) <= answer.LIMIT, (kind, len(text))
        assert isinstance(got, dict) and ("cut" in got or kind == "footprints" and len(plain(got)) == 200), (kind, len(text))
    _, tracks = _call("list", tracks={"board_path": board})
    assert tracks["count"] == 1500 and 0 < len(plain(tracks["items"])) < 1500


DESIGN = Path(__file__).resolve().parent / "testdata" / "gamepad" / "board"
GIVEN = {"board_path": "gamepad.kicad_pcb", "schematic_path": "gamepad.kicad_sch", "path": "gamepad.kicad_sch"}
CHIP = DESIGN.parents[3] / "examples" / "chips" / "qdec16"      # for a tool whose path is that of a chip
LEFT_OUT = {"check-property_tests", "check-edit", "check-stress",       # long; stress is a section of check-board
            "list-drawing_sheet_items", "list-symbol_units", "get-schematic_style"}     # these need more than a design


def _readers():
    """Every reading tool that needs no more than a board or a schematic, so also one that is added later."""
    named = [(f, k, m) for f in ("list", "get", "check") for k, m in app.FAMILIES[f].items()] + [(t, None, t) for t in ("run_drc", "run_erc")]
    for tool, kind, member in named:
        need = [p.name for p in inspect.signature(app._ALL[member][0]).parameters.values() if p.default is p.empty]
        if set(need) <= set(GIVEN) and f"{tool}-{kind}" not in LEFT_OUT:
            yield pytest.param(tool, kind, member, need, id=f"{tool}-{kind}" if kind else tool)


@pytest.mark.parametrize("tool, kind, member, need", list(_readers()))
def test_every_fact_is_in_the_answer_or_a_read_away(work, monkeypatch, tool, kind, member, need):
    """On a real design, with little room: what the tool found, and what a client has once it has read back what `cut` names,
    are the same. Catches: a list shortened in silence, a wrong offset, a row too long for any answer, a value changed on
    the way."""
    monkeypatch.setenv("KICAD_MCP_ANSWER_CHARS", "2500")
    shutil.copytree(DESIGN, work / "p")
    found, fit = [], answer.fit
    monkeypatch.setattr(answer, "fit", lambda result: (found.append(result), fit(result))[1])
    args = {n: str(work / "p" / GIVEN[n]) for n in need}
    if member == "check_own_chip":
        args = {"path": shutil.copytree(CHIP, work / "chip").as_posix()}
    text, sent = _call(tool, **({kind: args} if kind else args))
    monkeypatch.setattr(answer, "fit", fit)
    whole = json.loads(answer._json(answer._whole(found[0])))
    assert len(text) <= 2500, len(text)
    if sent != whole:
        assert sorted_lists(same(complete(sent, _read))) == sorted_lists(same(whole))


def test_all_that_finish_board_leaves_open_can_be_read(work, monkeypatch):
    """A crowded board with hundreds of things left to fix: ok is false in what is sent, and every one of them, every try and its
    error can be read back."""
    from kicad_mcp.explore import finish
    shutil.copytree(DESIGN, work / "p")
    left = [f"Missing connection between items: Pad {i % 9} [NET{i}] of U{i % 40}; Track [NET{i}] on F.Cu, length {i / 7:.4f} mm" for i in range(400)]

    def rounds(base, *_):
        return [{"name": f"placement-{i}", "pcb": base, **({"error": f"no room for U{i}"} if i % 3 == 2 else
                 {"open": 400 + i, "errors": i, "tracks_mm": 900.5 - i, "vias": 80, "seconds": 61.5, "unplaced": [f"C{i}"] if i else []})} for i in range(24)]
    monkeypatch.setattr(finish, "_rounds", rounds)
    monkeypatch.setattr(finish, "_finishing", lambda pcb, unplaced: {"left": left, "open": 400, "errors": 0, "tracks_mm": 900.5, "vias": 80})
    found, fit = [], answer.fit
    monkeypatch.setattr(answer, "fit", lambda result: (found.append(result), fit(result))[1])
    text, sent = _call("finish_board", board_path=str(work / "p" / GIVEN["board_path"]), tries=24)
    monkeypatch.setattr(answer, "fit", fit)
    assert len(text) <= answer.LIMIT and sent["ok"] is False and found[0]["left"] == left
    assert same(complete(sent, _read)) == same(json.loads(answer._json(found[0])))
