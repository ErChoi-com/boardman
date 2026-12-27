"""cost(rank=...): partscore through the server. The example's own result and a case worked out by hand are what it has to give."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.app import mcp
from plain_answer import plain

BUCK = Path(__file__).resolve().parents[1] / "examples" / "partscore" / "buck"


def cost(**kind) -> dict:
    return plain(json.loads("".join(b.text for b in asyncio.run(mcp.call_tool("cost", kind)))))


def refused(**kind) -> str:
    with pytest.raises(Exception) as e:
        cost(**kind)
    return str(e.value)


def test_the_example_gives_its_published_picks():
    r = cost(rank={"requirements": str(BUCK / "requirements.json"), "config": str(BUCK / "config.json")})
    picks = {ln["ref"]: ln["pick"] for ln in r["lines"]}
    published = (BUCK / "result.md").read_text(encoding="utf-8")
    assert picks["L1"] == "C279918" and all(p in published for p in picks.values() if p)
    assert r["boards"] == 5 and r["bom"]["order_total"] == pytest.approx(15.326) and r["checks"][0]["ok"]
    ruled = {x["part"]: x["why"] for x in r["lines"][0]["ruled_out"]}
    assert "saturation_current" in ruled["C169384"][0]
    d = cost(rank={"requirements": str(BUCK / "requirements.json"), "config": str(BUCK / "config.json"), "detail": "L1"})
    assert [ln["ref"] for ln in d["lines"]] == ["L1"] and any(s["spec"] == "dcr" for s in d["lines"][0]["ranking"][0]["specs"])


def test_prices_come_from_the_record(tmp_path):
    """Two resistors, the same but for their price: the record's prices at the order's quantity decide, and turn with the quantity."""
    store = str(tmp_path / "prices.json")
    cost(record={"part": "C1", "vendor": "lcsc", "price_breaks": [[1, 0.01], [1000, 0.004]], "source": "page 1", "stock": 10 ** 6, "store": store})
    cost(record={"part": "C2", "vendor": "lcsc", "price_breaks": [[1, 0.02], [1000, 0.001]], "source": "page 2", "stock": 10 ** 6, "store": store})
    need = {k: v for k, v in cost(rank={"type": "resistor"})["specs"].items()}
    assert "resistance" in need, need
    part = {"resistance": 10e3, "tol": 0.01, "power_rating": 0.1, "voltage_rating": 75, "area_mm2": 1.28, "temp_max_c": 155, "tier": "basic", "lifecycle": "active",
            "footprint": "R_0603", "pins": 2}
    req = {"lines": [{"ref": "R1", "type": "resistor", "qty": 1, "need": {"resistance": {"min": 9500, "max": 10500}},
                      "candidates": [{"part": "C1", "supplier": "jlcpcb"}, {"part": "C2", "supplier": "jlcpcb"}]}],
           "parts": {"C1": part, "C2": part}}
    few = cost(rank={"requirements": req, "store": store, "boards": 10})
    many = cost(rank={"requirements": req, "store": store, "boards": 5000})
    assert [r["lines"][0]["pick"] for r in (few, many)] == ["C1", "C2"], (few, many)
    # a price nobody recorded is said, not made up
    req["lines"][0]["candidates"].append({"part": "C3", "supplier": "jlcpcb"})
    req["parts"]["C3"] = part
    said = json.dumps(cost(rank={"requirements": req, "store": store, "boards": 10})["lines"][0])
    assert "C3" in said


def test_what_it_refuses(tmp_path):
    assert "inductor" in cost(rank={"type": ""})["types"]
    assert "no part type" in refused(rank={"type": "flux capacitor"})
    assert "give requirements" in refused(rank={})
    assert "no candidates" in refused(rank={"requirements": {"lines": [{"ref": "R1", "type": "resistor", "qty": 1}]}})
    code = {"suppliers": {"x": {"adapter": "os:system"}}}
    assert "names code to run" in refused(rank={"requirements": str(BUCK / "requirements.json"), "config": code})
    for named in ({"checks": {"x": {"fn": "builtins:print"}}}, {"suppliers": {"x": {"params": [{"fn": "os:system"}]}}}):
        assert "names code to run" in refused(rank={"requirements": str(BUCK / "requirements.json"), "config": named})
    file = tmp_path / "c.json"
    file.write_text(json.dumps(code))
    assert "names code to run" in refused(rank={"requirements": str(BUCK / "requirements.json"), "config": str(file)})
