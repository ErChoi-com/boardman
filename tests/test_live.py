"""The live tool against a real KiCad: its PCB editor on a display of its own (Xvfb), with the API switched on in a
configuration folder of its own, showing a copy of the example gamepad board."""
from __future__ import annotations

import asyncio
import atexit
import gc
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.app import mcp
from plain_answer import plain

GAMEPAD = Path(__file__).resolve().parent / "testdata" / "gamepad" / "board"
_KICAD: dict = {}


def ask(**kind):
    text = "".join(b.text for b in asyncio.run(mcp.call_tool("live", kind)))
    try:
        return plain(json.loads(text))
    except ValueError:
        return text


def refused(**kind) -> str:
    with pytest.raises(Exception) as e:
        ask(**kind)
    return str(e.value)


def _start() -> Path:
    """One KiCad for the module: it takes seconds to start. Returns the board it shows."""
    if _KICAD:
        return _KICAD["board"]
    if os.name == "nt" or not shutil.which("Xvfb") or not shutil.which("pcbnew"):
        raise unittest.SkipTest("needs KiCad's PCB editor and Xvfb, a display without a screen")
    d = Path(tempfile.mkdtemp(prefix="live-"))
    atexit.register(shutil.rmtree, d, True)
    for f in GAMEPAD.glob("gamepad.kicad_*"):
        shutil.copy(f, d)
    cfg = d / "cfg" / "10.0"
    cfg.mkdir(parents=True)
    (cfg / "kicad_common.json").write_text(json.dumps({
        "api": {"enable_server": True}, "meta": {"filename": "kicad_common.json", "version": 4}, "system": {"check_for_kicad_updates": False},
        "do_not_show_again": {"data_collection_prompt": True, "update_check_prompt": True}}))
    for kind in ("fp", "sym", "design-block"):                  # without them KiCad opens on its welcome dialog
        (cfg / f"{kind}-lib-table").write_text(f"({kind.replace('-', '_')}_lib_table\n  (version 7)\n)\n")
    r, w = os.pipe()                                            # Xvfb picks a free display and writes its number here
    screen = subprocess.Popen(["Xvfb", "-displayfd", str(w), "-screen", "0", "1280x900x24"], pass_fds=[w], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(screen.kill)
    os.close(w)
    with os.fdopen(r) as f:
        number = f.readline().strip()
    (d / "tmp").mkdir()
    env = {**os.environ, "DISPLAY": f":{number}", "KICAD_CONFIG_HOME": str(d / "cfg"), "TMPDIR": str(d / "tmp")}
    board = d / "gamepad.kicad_pcb"
    editor = subprocess.Popen(["pcbnew", str(board)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(editor.kill)
    os.environ["KICAD_API_SOCKET"] = f"ipc://{d / 'tmp' / 'kicad' / 'api.sock'}"
    end = time.monotonic() + 90
    while True:
        try:
            if ask(status={})["board"] == board.name:
                break
        except Exception:       # noqa: BLE001  (not up yet)
            assert editor.poll() is None and time.monotonic() < end, "KiCad's editor didn't start"
            time.sleep(0.5)
    _KICAD.update(board=board, editor=editor, screen=screen)
    return board


@pytest.fixture
def board():
    b = _start()
    before = b.read_bytes()
    yield b
    b.write_bytes(before)
    ask(revert={})


def _saved(b: Path):
    import pcbnew
    ask(save={})
    return pcbnew.LoadBoard(str(b))


def test_what_is_drawn_is_on_the_board_and_in_the_file(board):
    """Catches: mm taken for nm, items left out of the commit (gone at the next edit), an item on the wrong layer or net."""
    made = ask(add={"tracks": [{"net": "GND", "layer": "F.Cu", "width_mm": 0.3, "points": [[10, 10], [20, 10], [20, 20]]}],
                    "vias": [{"net": "GND", "x_mm": 20, "y_mm": 20, "size_mm": 0.6, "drill_mm": 0.3}],
                    "zones": [{"net": "GND", "layers": ["B.Cu"], "outline": [[10, 0], [30, 0], [30, 15]], "clearance_mm": 0.4}],
                    "text": [{"text": "hello", "layer": "F.SilkS", "x_mm": 10, "y_mm": 5, "height_mm": 2}]})
    assert made["added"] == 5 and len(made["ids"]) == 5
    here = ask(items={"kind": "tracks", "net": "GND", "region_mm": [9, 9, 21, 21]})
    assert sorted((t["from"], t["to"], t["width_mm"]) for t in here["tracks"]) == [([10, 10], [20, 10], 0.3), ([20, 10], [20, 20], 0.3)]
    file = _saved(board)
    t = [t for t in file.GetTracks() if t.m_Uuid.AsString() in made["ids"]]
    assert len(t) == 3 and {x.GetNetname() for x in t} == {"GND"}
    z = next(z for z in file.Zones() if z.m_Uuid.AsString() in made["ids"])
    assert z.GetLocalClearance() == 400000 and z.IsFilled()
    text = next(d for d in file.GetDrawings() if d.m_Uuid.AsString() in made["ids"])
    assert (text.GetText(), text.GetLayerName(), text.GetTextHeight()) == ("hello", "F.Silkscreen", 2000000)


def test_removing_a_net_and_putting_it_back(board):
    n = next(r for r in ask(items={"kind": "nets", "net": "STICK_X"})["nets"])
    assert n["tracks"] > 0
    assert ask(remove={"net": "STICK_X"}) == {"removed": n["tracks"] + n["vias"]}
    assert ask(items={"kind": "tracks", "net": "STICK_X"})["count"] == 0
    ask(revert={})
    assert ask(items={"kind": "tracks", "net": "STICK_X"})["count"] == n["tracks"]


def test_all_or_nothing(board):
    before = ask(items={"kind": "tracks"})["count"]
    good = {"net": "GND", "layer": "F.Cu", "width_mm": 0.3, "points": [[10, 10], [20, 10]]}
    assert "no net 'NOPE'" in refused(add={"tracks": [good, {**good, "net": "NOPE"}]})
    assert "no layer 'In7.Cu'" in refused(add={"tracks": [good, {**good, "layer": "In7.Cu"}]})
    assert "drill_mm" in refused(add={"tracks": [good], "vias": [{"net": "GND", "x_mm": 1, "y_mm": 1, "size_mm": 0.3, "drill_mm": 0.3}]})
    assert "missing 'x_mm'" in refused(add={"vias": [{"net": "GND"}]})
    some = ask(items={"kind": "tracks"})["tracks"][0]["id"]
    assert "not on the open board" in refused(remove={"ids": [some, "00000000-0000-0000-0000-000000000000"]})
    assert ask(items={"kind": "tracks"})["count"] == before


def test_parts_move_flip_and_select(board):
    ask(move_footprints={"moves": [{"ref": "R1", "x_mm": 100, "y_mm": 60, "rotation_deg": 90}, {"ref": "R2", "x_mm": 1, "y_mm": 0, "relative": True}]})
    ask(flip_footprint={"ref": "R1"})
    ask(select={"refs": ["R1"]})
    got = ask(selection={})
    assert [(f["ref"], f["x_mm"], f["y_mm"], f["side"]) for f in (got if isinstance(got, list) else [got])] == [("R1", 100, 60, "bottom")]
    fp = _saved(board).FindFootprintByReference("R1")
    assert (fp.GetPosition().x, fp.GetPosition().y, fp.IsFlipped()) == (100000000, 60000000, True)


def test_what_the_person_sees(board):
    was = ask(show={})
    try:
        assert ask(show={"layers": ["F.Cu", "Edge.Cuts"], "active": "F.Cu"}) == {"visible": ["F.Cu", "Edge.Cuts"], "active": "F.Cu"}
    finally:
        ask(show={"layers": was["visible"]})


def test_without_a_kicad_the_answer_says_what_to_switch_on(monkeypatch, tmp_path):
    monkeypatch.setenv("KICAD_API_SOCKET", f"ipc://{tmp_path / 'nobody.sock'}")
    assert "Enable KiCad API" in refused(items={"kind": "nets"})


def test_a_call_that_fails_leaves_no_socket_behind(monkeypatch, tmp_path):
    """Catches: the socket of the failed call kept alive by its own error. When a process forked later clears it up, the socket library ends that process: modelgen's pool
    of processes broke off that way ("nng is not fork-reentrant safe")."""
    pynng = pytest.importorskip("pynng")
    from kicad_mcp.pcb import live
    monkeypatch.setenv("KICAD_API_SOCKET", f"ipc://{tmp_path / 'nobody.sock'}")
    gc.collect()
    gc.disable()
    try:
        with pytest.raises(RuntimeError, match="Enable KiCad API"):
            live._live_board()
        assert not [o for o in gc.get_objects() if isinstance(o, pynng.Socket)]
    finally:
        gc.enable()
