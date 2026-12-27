"""No tool's answer dumps: one is at most answer.LIMIT characters, says what it left out, keeps what failed, and the rest
can be read back whole.

The mistakes worth catching: a list shortened with nothing said (a reader takes 50 of 8,000 tracks for all of them), a
failed check among the rows left out, a page skipped or read twice, and a new tool that answers past the limit.
"""
from __future__ import annotations

import asyncio
import json
import random
import re

import pytest

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp import answer, app


def _call(name, **args):
    """What a client reads: the text of the answer, and its JSON."""
    out = asyncio.run(app.mcp.call_tool(name, args))
    assert isinstance(out, list), f"{name}: sent as data as well as text"
    text = "".join(b.text for b in out)
    return text, json.loads(text)


def _value(rng, depth=0):
    kind = rng.choice(["rows", "map", "text", "number", "record"] if depth < 3 else ["text", "number"])
    if kind == "rows":
        return [_value(rng, depth + 1) for _ in range(rng.choice([0, 3, 40, 400] if depth < 2 else [0, 3, 30]))]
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
    said = answer.fit_error("first " + "x" * 50_000 + " last")
    assert len(said) < answer.LIMIT + 60 and said.startswith("first") and said.endswith("last") and "characters left out" in said


def test_not_also_matches_rows_without_the_field():
    key = answer.STORE.keep(answer.dumps([{"net": None}, {"net": "GND"}, {"net": "SDA"}, {}]))
    assert answer.read(key, where={"net": {"not": "GND"}})["matching"] == 3


@pytest.mark.parametrize("seed", range(60))
def test_an_answer_fits_and_says_what_it_left_out(work, seed):
    rng = random.Random(seed)
    whole = {"passed": True, "count": 3, "a": _value(rng), "b": _value(rng), "c": _value(rng)}
    size = len(answer.dumps(whole))
    sent = answer.fit(whole, 6000)
    if size <= 6000:
        assert sent is whole
        return
    assert len(answer.dumps(sent)) <= 6000, len(answer.dumps(sent))
    assert sent["passed"] is True and sent["count"] == 3
    note = sent["cut"]
    said = {_any_row(p) for p in note["lists"]}
    cut = {_any_row(p) for p in _cut_paths({k: whole[k] for k in "abc"}, sent)}
    assert cut, "nothing seems cut, but the answer was too long"
    assert note.get("also_cut") or cut <= said, f"cut without a word: {cut - said}"


def test_what_failed_is_kept(work):
    """Catches a failure lost among the rows left out."""
    rows = [{"check": f"c{i}", "status": "fail" if i % 100 == 7 else "pass", "text": "y" * 60} for i in range(1000)]
    sent = answer.fit({"passed": False, "checks": rows, "errors": [f"error {i}" for i in range(150)]}, 6000)
    assert [r for r in sent["checks"] if r["status"] == "fail"] == [r for r in rows if r["status"] == "fail"]
    assert len(sent["errors"]) == 150
    assert sent["cut"]["lists"]["checks"]["by"]["status"] == {"pass": 990, "fail": 10}
    # more failures than any answer can hold: cut as well, and said so
    many = answer.fit({"errors": [f"error {i} " + "z" * 100 for i in range(5000)]}, 6000)
    assert len(answer.dumps(many)) <= 6000 and "errors" in many["cut"]["warning"] and many["cut"]["lists"]["errors"]["of"] == 5000


def test_the_rest_reads_back_whole(work):
    """The pages of a cut list, one after the other, are the list; filters and counts agree with it."""
    rows = [{"net": f"/N{i % 7}", "layer": ["F.Cu", "B.Cu"][i % 2], "len": i, "pads": list(range(i % 40))} for i in range(900)]
    sent = answer.fit({"tracks": rows, "+3V3 of": {"x.y": 1}})
    key = sent["cut"]["rest"].split("id='")[1].split("'")[0]
    got, at = sent["tracks"][:0], 0
    while at is not None:
        text, page = _call("read_answer", id=key, path="tracks", offset=at, limit=400)
        assert len(text) <= answer.LIMIT
        got += page["items"]
        at = page.get("next_offset")
    assert got == rows
    _, some = _call("read_answer", id=key, path="tracks", where={"layer": "B.Cu", "len": {">": 890}}, fields=["net", "len"])
    assert some["matching"] == 5 and some["items"] == [{"net": r["net"], "len": r["len"]} for r in rows if r["layer"] == "B.Cu" and r["len"] > 890]
    _, n = _call("read_answer", id=key, path="tracks", count_by="net")
    assert sum(r["count"] for r in n["count_by"]) == 900 and len(n["count_by"]) == 7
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
    assert sent["cut"]["lists"]["hits"] == {"shown": 3, "of": 90} and sent["hits"] == [0, 1, 2]
    key = sent["cut"]["rest"].split("id='")[1].split("'")[0]
    assert answer.read(key, "hits", offset=3, limit=99)["items"] == list(range(3, 90))
    bare = answer.fit(answer.first(range(90), 3))
    assert bare["count"] == 90 and bare["items"] == [0, 1, 2]
    long = answer.fit({"rows": answer.first(["r" * 50] * 900, 800)}, 3000)       # cut by the tool, then by the limit
    assert long["cut"]["lists"]["rows"]["of"] == 900 and long["cut"]["lists"]["rows"]["shown"] == len(long["rows"]) < 60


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
        assert isinstance(got, dict) and got["cut"]["lists"], (kind, len(text))
    _, tracks = _call("list", tracks={"board_path": board})
    assert tracks["count"] == 1500 and 0 < len(tracks["items"]) < 1500
