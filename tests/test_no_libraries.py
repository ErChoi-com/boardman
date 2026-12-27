"""With no KiCad libraries where the server looks, search and list say so and name the folder; they
never answer an empty success, which reads as 'nothing matches'.

Why: on a machine where the server looked in the wrong folder, search answered ok with an empty
string, and the client could not tell a bad query from a missing install (practice run F2).
"""
from __future__ import annotations

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp import app
from kicad_mcp.pcb import board as B
from kicad_mcp.sch import schematic as SC

CALLS = [("search", {"symbols": {"query": "resistor"}}), ("search", {"footprints": {"query": "0805"}}),
         ("list", {"symbol_libraries": {}}), ("list", {"footprint_libraries": {}})]


def test_no_libraries_is_an_error_naming_the_folder(work, monkeypatch):
    empty = work / "no_kicad"
    empty.mkdir()
    monkeypatch.setattr(SC, "SYMBOL_DIR", empty)
    monkeypatch.setattr(B, "FOOTPRINT_DIR", empty)
    for family, args in CALLS:
        with pytest.raises(FileNotFoundError, match="No (symbol|footprint) libraries loaded") as e:
            app.call_family(family, **args)
        assert str(empty) in str(e.value), (family, args)


def test_installed_libraries_still_found(work):
    assert any(h["lib_id"] == "Device:R" for h in app.call_family("search", symbols={"query": "R", "limit": 500}))
    assert "Resistor_SMD:R_0805_2012Metric" in app.call_family("search", footprints={"query": "R_0805_2012"})
    assert "Device" in app.call_family("list", symbol_libraries={})
