"""The cosimulate tool, called as a client calls it: the example gamepad's circuit in ngspice with its firmware in Renode.
What the parts do is on the schematic: a stick's wiper is a divider of 3.3 V, SW5 pulls its pin to ground, M1 hangs on 5 V."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import cosim_tools as CT
from kicad_mcp.app import mcp
from plain_answer import plain

GAMEPAD = Path(__file__).resolve().parent / "testdata" / "gamepad"


def ask(tool: str = "cosimulate", **k) -> dict:
    return plain(json.loads("".join(b.text for b in asyncio.run(mcp.call_tool(tool, k)))))


def refused(**k) -> str:
    with pytest.raises(Exception) as e:
        ask(**k)
    return str(e.value)


@pytest.fixture
def pad(tmp_path):
    shutil.copytree(GAMEPAD, tmp_path / "pad")      # KiCad writes beside the board it opens
    first = ask(path=str(tmp_path / "pad" / "board"), elf=str(tmp_path / "pad" / "firmware" / "gamepad.elf"), watch=["STICK_X"], run_s=0.01)
    yield first
    if first["id"] in CT._OPEN:
        ask(id=first["id"], close=True)


def _x(r: dict) -> int:
    return int(re.search(r" x=(\d+)", r["serial"][-1]["line"])[1])


def test_the_circuit_and_the_firmware_agree(pad):
    """Catches: the firmware fed with ideal levels instead of the circuit's, a reading of another run, watch without effect."""
    i = pad["id"]
    assert {"STICK_X", "STICK_Y"} <= set(pad["sticks"]) and "SW5" in pad["switches"] and "M1" in pad["currents"]
    assert pad["volts"]["+3V3"]["mean"] == pytest.approx(3.3, rel=0.03)
    r = ask(id=i, set={"STICK_X": 0.3}, run_s=0.02)
    v = r["volts"]["STICK_X"]["last"]
    assert v == pytest.approx(0.3 * 3.3, rel=0.05) and _x(r) == pytest.approx(v / 3.3 * 4095, abs=12)
    assert r["reports"][-1]["bytes"] and r["reports_seen"] >= 1
    r = ask(id=i, set={"SW5": True}, bounce_ms=2, run_s=0.02)
    names = [ln["line"].rsplit("btn=", 1)[1] for ln in r["serial"]]
    assert names[-1] != "-" and len(set(names)) <= 2, names             # the firmware's debounce lets one change through
    r = ask(id=i, set={"SW5": False}, run_s=0.02)
    assert r["serial"][-1]["line"].endswith("btn=-")
    assert ask(id=i, run_s=0.005).get("serial") is None                 # nothing new: nothing said twice
    # its id also works for looking into the firmware, not for moving its time
    assert ask("renode", stack={"id": i})["frames"][-1]["call"].startswith("main")
    with pytest.raises(Exception, match="moves its time"):
        ask("renode", run={"id": i})


def test_a_seed_is_another_board(pad):
    """A seed draws every part within its tolerance: another current, and the same one for the same seed."""
    i = pad["id"]
    before = pad["milliamps"]["usb"]["mean"]
    r = ask(id=i, circuit={"seed": 5}, watch=["STICK_X", "STICK_Y"], run_s=0.01)
    assert set(r["volts"]) >= {"STICK_X", "STICK_Y", "+3V3"}
    assert r["milliamps"]["usb"]["mean"] != before                      # every part drawn within its tolerance
    assert ask(id=i, circuit={"seed": 5}, run_s=0.01)["volts"] == r["volts"]        # the same each time


def test_a_start_that_fails_leaves_nothing_open(tmp_path):
    shutil.copytree(GAMEPAD, tmp_path / "pad")
    board = {"path": str(tmp_path / "pad" / "board"), "elf": str(tmp_path / "pad" / "firmware" / "gamepad.elf")}
    assert "at most 2" in refused(**board, run_s=9)
    assert "nothing called" in refused(**board, set={"nope": 1})
    assert "no part 'R999'" in refused(**board, circuit={"override": {"R999": "1k"}})
    assert not CT._OPEN


def test_what_cant_be_done_is_said(pad):
    i = pad["id"]
    assert "would be left out" in refused(id=i, circuit={"override": {"R3": "0"}})
    assert "is not a number" in refused(id=i, circuit={"override": {"R3": "banana"}})
    assert "the sticks STICK_X" in refused(id=i, set={"nope": 1})
    assert "no net" in refused(id=i, circuit={}, watch=["nope"])
    assert "at the start or with circuit" in refused(id=i, watch=["STICK_Y"])
    assert "at most 2" in refused(id=i, run_s=9)
    assert "circuit is" in refused(id=i, circuit={"parts": 1})
    assert "give path and elf" in refused()
    assert ask(id=i, close=True) == {"closed": i}
    assert "no open co-simulation" in refused(id=i, run_s=0.01)
