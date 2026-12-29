"""The test bench's page: which elements it starts with, how they are arranged and kept, what they are joined to, the
displays, and the circuit behind the same page. The first half needs no simulator.

The room station (examples/room-station) and the LCD board drawn here have their firmware built by arm-none-eabi-gcc.
"""
from __future__ import annotations

import json
import random
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import bench_flow as FL
from kicad_mcp.sim import bench_layout as L
from kicad_mcp.sim import bench_tools as T
from kicad_mcp.sim.bench_elements import FOLDER, Kinds
from kicad_mcp.sim.bench_signals import Printed, pretty
from kicad_mcp.sim.elf_info import read_elf
from test_bench import _copy

ROOT = Path(__file__).resolve().parents[1]
STATION, QDEC16 = ROOT / "examples" / "room-station", ROOT / "examples" / "chips" / "qdec16"


def _fails(call, *kinds) -> str:
    try:
        call()
    except kinds as e:
        return str(e)
    raise AssertionError(f"wanted {' or '.join(k.__name__ for k in kinds)}")


def _covers(places: list) -> bool:
    return any(L.overlap(a, b) for i, a in enumerate(places) for b in places[:i])


# ----------------------------------------------------------------------------- the kinds of element
def test_every_shipped_kind_can_be_read():
    k = Kinds()
    assert k.wrong == [] and len(k.all) > 25
    for role in ("board", "stick", "buttons", "button", "inputs", "level", "encoder", "sensor", "pot", "thermistor", "analog", "led", "rgb", "levels", "motor",
                 "buzzer", "relay", "load", "servo", "pwm", "screen", "numbers", "serial", "usb", "rails", "pins", "happened"):
        assert k.best(role), role


def test_the_users_own_kinds_replace_and_add(work):
    """A variant without code, a kind of one's own, and one with a mistake in it, which is named and in nobody's way."""
    own = Path(work) / FOLDER
    own.mkdir()
    (own / "oven.json").write_text(json.dumps({"like": "bar", "title": "Oven", "props": {"max": 250}, "fits": {"pwm": 99}}))
    (own / "dial.js").write_text('/* element {"title": "Dial", "size": [3, 3], "bind": {"value": {"way": "out", "takes": ["number"]}}} */\n')
    (own / "bad.js").write_text("let x = 1;")
    (own / "odd.json").write_text(json.dumps({"like": "bar", "props": {"max": "high"}}))
    k = Kinds(own)
    assert k.best("pwm") == "oven" and k.get("oven")["draws"] == "bar" and k.get("oven")["props"]["max"]["default"] == 250
    assert k.get("dial")["bind"]["value"]["label"] == "value"
    assert len(k.wrong) == 2 and "bad.js" in k.wrong[0] and "odd.json" in k.wrong[1], k.wrong


# ----------------------------------------------------------------------------- the arrangement
def _layout(work, name="fw") -> L.Layout:
    return L.Layout(Kinds(), Path(work) / "bench.json", name)


def test_steps_change_the_page_and_are_kept(work):
    """Catches: an arrangement that is lost, another firmware's overwritten, elements left on top of one another."""
    a = _layout(work)
    assert a.edit([{"add": {"kind": "knob", "title": "Speed", "bind": {"value": "input:POT"}}}, {"add": {"kind": "gauge", "at": [0, 0, 6, 4]}}]) == ["knob1", "gauge1"]
    assert not _covers([e["at"] for e in a.elements]), a.elements           # what was there moved down
    a.edit([{"change": "gauge1", "title": "RPM", "props": {"max": 3000}, "bind": {"value": "print:usart1/rpm"}}])
    other = _layout(work, "another")
    other.edit([{"add": {"kind": "note"}}])
    b = _layout(work)
    assert b.elements == a.elements and b.saved
    assert b.elements[1]["props"] == {"max": 3000} and b.elements[1]["title"] == "RPM"
    assert b.edit([{"change": "gauge1", "props": {"max": None}}]) and "max" not in b.elements[1]["props"]
    b.edit([{"undo": True}])
    assert b.elements == a.elements
    b.edit([{"redo": True}])
    assert "max" not in b.elements[1]["props"]
    assert set(json.loads((Path(work) / "bench.json").read_text())["layouts"]) == {"fw", "another"}
    assert a.reload() and a.elements == b.elements                          # another session's change is taken over


def test_steps_are_all_done_or_none(work):
    a = _layout(work)
    a.edit([{"add": {"kind": "led"}}])
    before, on_disk = json.dumps(a.elements), (Path(work) / "bench.json").read_text()
    for bad, said in (({"add": {"kind": "ledd"}}, "no kind"), ({"change": "led1", "at": [22, 0, 4, 3]}, "outside the page"), ({"change": "led1", "at": [0, 0, 0, 0]}, "at least"),
                      ({"change": "led1", "bind": {"lamp": "x"}}, "no 'lamp'"), ({"change": "led1", "props": {"colour": "red"}}, "colour like"),
                      ({"remove": "led7"}, "led1"), ({"change": "led1", "kind": "knob"}, "can change"), ({"add": {"kind": "led", "id": "a/b"}}, "letter")):
        why = _fails(lambda: a.edit([{"add": {"kind": "note"}}, bad]), KeyError, ValueError)
        assert said in why, (bad, why)
        assert json.dumps(a.elements) == before and (Path(work) / "bench.json").read_text() == on_disk


def test_a_file_this_version_cannot_read_is_left_alone(work):
    f = Path(work) / "bench.json"
    for text in ('{"boardman_bench": 99, "layouts": {}}', "{", "[]"):
        f.write_text(text)
        assert "left as it is" in _fails(lambda: _layout(work), ValueError) or "left as it was" in _fails(lambda: _layout(work), ValueError)
        assert f.read_text() == text
    for text in ('{"boardman_bench": "1", "layouts": {}}', '{"layouts": {"fw": []}}'):
        f.write_text(text)
        assert "left as it is" in _fails(lambda: _layout(work), ValueError)
    # whatever is wrong with one element, the others and the page go on
    bad = [{"kind": "led", "at": [0, 0, 4, 3]}, {"id": 5, "kind": ["led"], "at": 7}, {"id": "a", "kind": "led", "at": [0, 0, 4, 3], "bind": ["x"]},
           {"id": "b", "kind": "led", "at": [0, 0, 4, 3], "phone": 5}, {"id": "c"}, {"id": "d", "kind": "led", "at": [0, 0, 4, 3], "props": 3}, "text"]
    f.write_text(json.dumps({"boardman_bench": 1, "layouts": {"fw": {"elements": bad}}}))
    a = _layout(work)
    assert len(a.elements) == 6 and len(a.unread) == 5 and [bool(e.get("wrong")) for e in a.page()].count(True) == 5, a.unread
    # an element of an unknown kind stays in the file, and says so on the page
    f.write_text(json.dumps({"boardman_bench": 1, "layouts": {"fw": {"elements": [{"id": "x1", "kind": "hologram", "at": [0, 0, 4, 4], "deep": 1}]}}}))
    a = _layout(work)
    assert "x1" in a.unread and a.page()[0]["wrong"]
    a.edit([{"add": {"kind": "led"}}])
    assert json.loads(f.read_text())["layouts"]["fw"]["elements"][0] == {"id": "x1", "kind": "hologram", "at": [0, 0, 4, 4], "deep": 1}


def test_another_sessions_arrangement_is_there_to_undo_to(work):
    a, b = _layout(work), _layout(work)
    a.edit([{"add": {"kind": "note", "title": "mine"}}])
    b.fill([{"kind": "led", "title": "", "at": [0, 0, 4, 3], "bind": {}, "props": {}}])
    b.edit([{"undo": True}])
    assert [e["title"] for e in b.elements] == ["mine"]
    # and a suggestion nobody asked for replaces nothing
    c = _layout(work, "other")
    _layout(work, "other").edit([{"add": {"kind": "note", "title": "theirs"}}])
    c.fill([{"kind": "led", "title": "", "at": [0, 0, 4, 3], "bind": {}, "props": {}}], asked=False)
    assert [e["title"] for e in c.elements] == ["theirs"]


def test_a_tab_takes_no_room_on_the_page(work):
    a = _layout(work)
    a.edit([{"add": {"kind": "console"}}, {"add": {"kind": "led"}}])
    console, led = a.elements
    assert console["dock"] and led["at"][:2] == [0, 0]                      # read at length: in the strip at the bottom by itself
    a.edit([{"change": "console1", "dock": False}])
    assert "dock" not in a.elements[0] and not _covers([e["at"] for e in a.elements])
    a.edit([{"change": "led1", "dock": True}, {"change": "console1", "at": [0, 0, 11, 6]}])
    assert [e["id"] for e in L.on_page(a.elements)] == ["console1"]


def test_pages_have_no_overlaps_and_no_gaps_between_the_sides():
    """Any mix of controls and displays, on the wide page and on a phone's."""
    rnd = random.Random(4)
    kinds = Kinds()
    names = [n for n, k in kinds.all.items() if n != "board" and not k["dock"]]

    def items(n: int, controls: bool, name: str = "") -> list:
        out = []
        for i in range(n):
            k = kinds.get(rnd.choice([x for x in names if (kinds.get(x)["group"] == "Inputs") == controls]))
            out.append({"e": {"kind": k["kind"], "id": f"{name}{'c' if controls else 'd'}{i}"}, "w": k["size"][0], "h": k["size"][1], "least": k["least"][0], "least_h": k["least"][1],
                        "grows": k["grows"], "alone": False, "level": i // 2 if rnd.random() < .5 else None, "x": rnd.random()})
        return out
    for _ in range(400):
        board = [{"e": {"kind": "board", "id": "b"}, "w": 12, "h": rnd.randint(4, 12), "least": 5, "least_h": 4, "grows": False, "alone": True}] if rnd.random() < .8 else []
        put = FL.page(board + items(rnd.randint(0, 7), True), items(rnd.randint(0, 7), False), [items(rnd.randint(0, 2), False, "low ")])
        places = [at for _, at in put]
        assert not _covers(places), places
        assert all(x >= 0 and y >= 0 and x + w <= 24 and w > 0 and h > 0 for x, y, w, h in places), places
        assert all(at[2] >= min(kinds.get(e["kind"])["least"][0], 24) for e, at in put), put
        phone = FL.narrow([{**e, "at": at} for e, at in put], kinds.all, 8)
        assert len(phone) == len(put) and not _covers(list(phone.values())) and all(x + w <= 8 for x, _, w, _ in phone.values())


# ----------------------------------------------------------------------------- what the firmware prints, and names
@pytest.mark.parametrize("lines, want", [
    (["temp=23.4 C set=21.0 C fan=40%"], {"temp": (23.4, "°C"), "set": (21.0, "°C"), "fan": (40.0, "%")}),
    (["Speed: 1200 rpm, dir: -1"], {"Speed": (1200.0, "rpm"), "dir": (-1.0, "")}),
    (["1.5, 2, -3"], {"column 1": (1.5, ""), "column 2": (2.0, ""), "column 3": (-3.0, "")}),
    (["position 4", "position 5"], {"position": (5.0, "")}),
    (["GAMEPAD fw 0.1", "id 81 ok"], {}),
    (["addr=0x3C"], {}),
    (["x=1e999 y=2"], {"y": (2.0, "")}),
])
def test_numbers_are_found_in_what_is_printed(lines, want):
    p = Printed()
    text = "".join(x + "\r\n" for x in lines)
    for k in range(0, len(text), 5):                # as it comes: in pieces
        p.feed("u", text[k:k + 5])
    assert p.values == {f"u/{n}": v for n, v in want.items()}


def test_figures_keep_their_size():
    """The page's own way of writing a number, run by Node. Catches: 1200.4 written as 12."""
    code = (Path(kicad_mcp.__file__).parent / "sim" / "bench_ui" / "bench.js").read_text(encoding="utf-8")
    at = code.index("  function figure(")
    code = code[at:code.index("\n  }\n", at) + 5]
    asked = [(1200.4, "rpm"), (1500.25, "us"), (1000, "Hz"), (0.25, "V"), (100.04, ""), (12.5, "%"), (-2000.6, ""), (0, "V"), (3.3, "V")]
    got = subprocess.run(["node", "-e", f"{code}; console.log(JSON.stringify({json.dumps(asked)}.map(([x, u]) => figure(x, u))))"], capture_output=True, text=True, check=True).stdout
    assert json.loads(got) == ["1200 rpm", "1500 us", "1000 Hz", "250 mV", "100", "12.5%", "-2001", "0 V", "3.3 V"]


def test_names_read_like_words():
    assert [pretty(x) for x in ("BTN_A", "/mcu/LED_STATUS", "STICK2", "SW5", "3V3", "Net-(U1-PA3)", "~{crst}{slash}out2")] == ["A", "LED status", "Stick 2", "SW5", "3V3", "U1-PA3", "Crst/out2"]


# ----------------------------------------------------------------------------- with the simulators
def _get(url: str, path: str):
    with urllib.request.urlopen(url + path) as f:
        return json.load(f)


def _post(url: str, path: str, body: dict, **headers) -> tuple[int, dict]:
    r = urllib.request.Request(url + path, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(r) as f:
            return f.status, json.load(f)
    except urllib.error.HTTPError as e:
        with e:
            return e.code, json.load(e)


def _values(url: str) -> dict:
    return _get(url, "api/samples")["samples"][0][1]


def _open(path, elf, pins=None, run=False, **more) -> SimpleNamespace:
    r = T.bench_open(str(path), str(elf), firmware=pins and str(pins), run=run, open_browser=False, **more)
    return SimpleNamespace(id=r["id"], url=r["url"], elements=r["elements"], desk=T._BENCHES[r["id"]].desk, answer=r)


def _build(folder: Path, out: Path, *files) -> Path:
    gcc = shutil.which("arm-none-eabi-gcc")
    assert gcc, "arm-none-eabi-gcc is needed to build the test firmware"
    r = subprocess.run([gcc, "-mcpu=cortex-m0", "-mthumb", "-Os", "-Wall", "-ffreestanding", "-nostdlib", "-fno-tree-loop-distribute-patterns", "-T",
                        str(STATION / "firmware" / "link.ld"), *map(str, files), "-lgcc", "-o", str(out)], capture_output=True, text=True, cwd=folder)
    assert r.returncode == 0, r.stderr
    return out


def test_the_gamepads_page(work):
    """Controls and displays that suit it; a press, a wave and a change of the page, from the tool and from the page alike."""
    board, elf = _copy(work)
    b = _open(board, elf)
    try:
        titles = {e["title"]: e for e in b.desk.layout.elements}
        assert {"Board", "Buttons", "D-pad", "A B X Y", "Status light", "USB, seen by the computer", "What happened", "Serial text", "All pins"} <= set(titles), titles
        assert not (Path(board) / "bench.json").exists()                    # nothing is written before the first change
        assert not _covers([e["at"] for e in L.on_page(b.desk.layout.elements)])
        assert _post(b.url, "api/act", {"do": "give", "values": {"button:SW5": True, "input:STICK_X": 3.0}})[0] == 200
        _post(b.url, "api/act", {"do": "step", "seconds": 0.6})
        v = _values(b.url)
        assert v["button:SW5"] is True and v["print:usart1/x"] > 3500, v
        T.bench(b.id, set={"input:STICK_X": {"wave": "triangle", "hz": 5, "low": 0, "high": 3.3}})
        seen = set()
        for _ in range(6):
            T.bench(b.id, run_s=0.23)
            seen.add(_values(b.url)["print:usart1/x"])
        assert len(seen) > 3 and max(seen) - min(seen) > 800, seen
        r = T.bench(b.id, elements=[{"add": {"kind": "gauge", "title": "X", "bind": {"value": "print:usart1/x"}, "props": {"max": 4095}}}])
        assert r["changed"][0]["id"] == "gauge1" and (Path(board) / "bench.json").exists()
        assert "gauge1" in [e["id"] for e in _get(b.url, "api/desk")["elements"]]
        for what in ("elements", "kinds", "joins"):
            assert len(json.dumps(T.bench(b.id, show=what))) > 100
    finally:
        T.bench_close(b.id)
    again = _open(board, elf, run=True)
    try:
        assert "gauge1: X" in again.elements                                # kept beside the board
        # another site's page can't reach it, and no other file is served
        assert _post(again.url, "api/desk", {"suggest": True}, Origin="http://evil.example")[0] == 403
        assert _post(again.url, "api/act", {"do": "give", "values": {}}, Host="evil.example")[0] == 403
        for path in ("elements/../bench.js", "elements/%2e%2e/bench.js", "elements/nope.js", "bench.json"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(again.url + path)
            e.value.close()
            assert e.value.code == 404, path
    finally:
        T.bench_close(again.id)


def test_a_thermostat_with_a_sensor_and_a_display(work):
    """The page has its sensor, knob, display, fan and buzzer; the display shows exactly what the firmware drew in its memory."""
    board = Path(work) / "station"
    shutil.copytree(STATION / "board", board)
    fw = STATION / "firmware"
    elf = _build(fw, Path(work) / "station.elf", "startup.c", "main.c")
    b = _open(board, elf, fw / "pins.json")
    try:
        T.bench(b.id, run_s=0.6)
        kinds = {e["kind"] for e in b.desk.layout.elements}
        assert {"board", "knob", "sensor", "keypad", "display", "led", "motor", "buzzer", "history", "console"} <= kinds, kinds
        assert "readout" in kinds, "what it prints gets its place once it prints"
        T.bench(b.id, set={"part:U2/Temperature": 45, "input:SET_POINT": 1.65}, run_s=0.5)
        v = _values(b.url)
        assert v["print:usart1/temp"] == 45 and v["load:M1"] == 1 and abs(v["hz:PB1"] - 2000) < 1 and v["duty:PB1"] == 50, v
        T.bench(b.id, set={"part:U2/Temperature": 12}, run_s=0.5)
        v = _values(b.url)
        assert v["led:D1"] == 1 and v["load:M1"] == 0 and v["duty:PB1"] == 0
        here = b.desk.bench
        ram, shown = here.peek(read_elf(str(elf)).symbols["fb"].address, 1024), v["screen:U3"]
        # the panel's column 0 is its right edge and row 0 its bottom one until 0xA1 and 0xC8 turn it: then as the memory lies
        want = [[ram[x + y // 8 * 128] >> (y & 7) & 1 for x in range(128)] for y in range(64)]
        assert shown["on"] is True
        raw = bytes.fromhex(shown["bits"])
        got = [[raw[y * 16 + x // 8] >> (7 - x % 8) & 1 for x in range(128)] for y in range(64)]
        assert got == want and 200 < sum(map(sum, got)) < 3000
    finally:
        T.bench_close(b.id)


def test_the_circuit_behind_the_same_page(work):
    """The knob's volts come through the circuit, and what is changed in one run holds in the other."""
    board = Path(work) / "station"
    shutil.copytree(STATION / "board", board)
    elf = _build(STATION / "firmware", Path(work) / "station.elf", "startup.c", "main.c")
    b = _open(board, elf, STATION / "firmware" / "pins.json", run=True)
    assert any(e.startswith("buzzer") for e in b.elements), "running from the start, the firmware is looked at before the page is made"
    T.bench(b.id, pause=True)

    def settle():
        end = time.monotonic() + 60
        while time.monotonic() < end and (b.desk.circuit.state in ("starting", "running")):
            time.sleep(0.1)
        return T.bench(b.id)
    try:
        T.bench(b.id, set={"input:SET_POINT": 1.0})
        T.bench(b.id, mode="circuit")
        assert settle()["mode"] == "circuit"
        r = T.bench(b.id, run_s=0.004)
        (volts, lo, hi), supply = r["volts"]["SET_POINT"], r["elements_show"]["volts:+3V3"][0]
        assert r["elements_show"]["supply"] == 5, r
        assert lo <= volts <= hi and abs(volts - 1.0) < 0.05 and 3.2 < supply < 3.4, r
        T.bench(b.id, mode="live")
        T.bench(b.id, set={"input:SET_POINT": 2.5}, press=["BTN_MENU"])
        T.bench(b.id, mode="circuit")
        time.sleep(1)
        r = T.bench(b.id, run_s=0.01)
        assert abs(r["volts"]["SET_POINT"][0] - 2.5) < 0.1, r["volts"]
        assert r["elements_show"]["button:SW1"] is True
        # given while a circuit starts, and back in Live before it is up; then a pin that no element is joined to
        b.desk.restart()
        b.desk.give({"input:SET_POINT": 0.9, "button:SW2": True})
        assert b.desk.circuit.state == "starting", "an input given meanwhile doesn't wait for it"
        T.bench(b.id, mode="live")
        now = b.desk.signals["live"].read(["input:SET_POINT", "button:SW2"])
        assert now == {"input:SET_POINT": 0.9, "button:SW2": True}, now
        T.bench(b.id, set={"SWDIO": "low"}, release=["BTN_OK"])
        T.bench(b.id, mode="circuit")
        settle()
        r = T.bench(b.id, run_s=0.01)
        read = b.desk.signals["circuit"].read(["button:SW2", "volts:SWDIO"])
        assert read["button:SW2"] is False and abs(read["volts:SWDIO"][0]) < 0.3 and abs(r["volts"]["SET_POINT"][0] - 0.9) < 0.05, (read, r["volts"])
        T.bench(b.id, set={"SWDIO": "auto"})
        # by its bare name too, a pin held low, and one given while the circuit begins anew
        T.bench(b.id, mode="live")
        T.bench(b.id, set={"SET_POINT": 0.6, "UART_RX": "low"})
        T.bench(b.id, mode="circuit", restart=True)
        T.bench(b.id, set={"BTN_OK": True})
        settle()
        r = T.bench(b.id, run_s=0.01)
        assert abs(r["volts"]["SET_POINT"][0] - 0.6) < 0.05, r["volts"]
        read = b.desk.signals["circuit"].read(["button:SW2", "volts:UART_RX"])
        assert read["button:SW2"] is True and abs(read["volts:UART_RX"][0]) < 0.3, read
        assert b.desk.status()["given"]["pin:PA10"] is False
        T.bench(b.id, set={"UART_RX": "auto"})
        assert "pin:PA10" not in b.desk.status()["given"]
    finally:
        T.bench_close(b.id)


def test_a_circuit_that_cannot_start_says_so(work, monkeypatch):
    from kicad_mcp.sim import bench_circuit, cosim_live
    board, elf = _copy(work)
    b = _open(board, elf)

    def no(*_, **__):
        raise RuntimeError("no ngspice here")
    monkeypatch.setattr(bench_circuit, "Cosim", no)
    monkeypatch.setattr(cosim_live, "LiveCosim", no)
    try:
        for engine in ("circuit", "exact"):
            assert "no ngspice" in _fails(lambda: T.bench(b.id, mode=engine, run_s=0.01), RuntimeError)
            s = _get(b.url, "api/samples?after=0&mode=live")
            assert s["mode"] == "circuit" and s["state"] == "failed" and "no ngspice" in s["failed"] and "error" not in s
        assert T.bench(b.id, mode="live", run_s=0.01)["t"] > 0
    finally:
        T.bench_close(b.id)


def test_a_running_board_is_arranged_and_restarted(work):
    """Catches: the page's change and the running board waiting for each other for ever; old values after a restart."""
    board, elf = _copy(work)
    b = _open(board, elf, run=True)
    try:
        for i in range(12):
            T.bench(b.id, elements=[{"add": {"kind": "number", "bind": {"value": "var:ms_ticks"}}}])
            _post(b.url, "api/act", {"do": "give", "values": {"button:SW5": bool(i % 2)}})
            seen = _get(b.url, "api/samples?after=0&mode=live")
        assert seen["samples"][0][1]["var:ms_ticks"] > 100
        T.bench(b.id, pause=True)
        _post(b.url, "api/act", {"do": "restart"})
        now = _get(b.url, f"api/samples?after={seen['seq']}&mode=live")
        assert now["whole"] and now["t"] == 0 and now["samples"][0][1]["var:ms_ticks"] == 0 and "print:usart1/x" not in now["samples"][0][1], now
        assert now["samples"][0][1]["button:SW5"] is True and now["given"] == {"button:SW5": True}
        # while it stands still, what a variable is given is told each time
        for v in (5, 80, 120):
            _post(b.url, "api/act", {"do": "give", "values": {"var:ms_ticks": v}})
            assert _values(b.url)["var:ms_ticks"] == v
    finally:
        T.bench_close(b.id)


def test_an_encoder_on_a_chip_of_ones_own(work):
    """Turning it on the page reaches the chip, and the chip's interrupt line reaches the firmware. Catches: the bench putting a
    pull's level on a line that a simulated part drives."""
    from test_own_chips import _board, _elf, _spi_nets
    sch, pins = _board(Path(work), "wheel", {"U2": QDEC16}, _spi_nets("U2"))
    b = _open(Path(sch).parent, _elf(QDEC16 / "firmware" / "main.c", Path(work) / "wheel.elf"), pins, chips=[str(QDEC16)])
    try:
        assert "encoder1: QDEC16 encoder" in b.elements and not any("CSN" in e or "RST" in e for e in b.elements), b.elements
        T.bench(b.id, run_s=0.02)
        T.bench(b.id, set={"turn:U2": 3}, run_s=0.01)
        T.bench(b.id, set={"turn:U2": -1}, run_s=0.01)
        assert b.desk.bench.uart_text["usart1"].splitlines()[-1] == "position 8"
        # held by hand, and let go: the chip's line has its say again
        T.bench(b.id, set={"PA3": "high"}, run_s=0.01)
        T.bench(b.id, set={"PA3": "auto"}, run_s=0.01)
        T.bench(b.id, set={"turn:U2": 1}, run_s=0.01)
        assert b.desk.bench.uart_text["usart1"].splitlines()[-1] == "position 12"
        assert "print:usart1/position" in [a for e in b.desk.layout.elements for a in L.addresses(e)]
    finally:
        T.bench_close(b.id)


LCD = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define B 0x48000400u
void SysTick_Handler(void) { }
static void nibble(int rs, int v) { R(B + 0x18) = 0x3F0000u | (uint32_t)rs | (uint32_t)(v & 15) << 2; R(B + 0x18) = 2; R(B + 0x18) = 2u << 16; }
static void put(int rs, int v) { nibble(rs, v >> 4); nibble(rs, v); }
static void text(const char *s) { while (*s) put(1, *s++); }
int main(void)
{
    R(0x40021014) |= 1u << 18; R(B) = (R(B) & ~0xFFFu) | 0x555;
    nibble(0, 3); nibble(0, 3); nibble(0, 3); nibble(0, 2); put(0, 0x28); put(0, 0x0C); put(0, 1); put(0, 6);
    text("Hello, bench"); put(0, 0x80 | 0x44); text("row two");
    put(0, 0x40); for (int i = 0; i < 8; i++) put(1, 0x15);
    for (;;) { }
}
"""


def test_a_character_display_on_four_wires(work):
    from fw_boards import board as draw
    pins = {"RS": "PB0", "EN": "PB1", "D4": "PB2", "D5": "PB3", "D6": "PB4", "D7": "PB5"}
    sch = draw("MCU_ST_STM32F0:STM32F072C8Tx", "STM32F072C8T6", pins, {"U3": ("Display_Character:RC1602A", "RC1602A")},
               {"RS": "U3.4", "EN": "U3.6", "D4": "U3.11", "D5": "U3.12", "D6": "U3.13", "D7": "U3.14", "GND": "U3.1 U3.3 U3.5", "+3V3": "U3.2"})
    (Path(work) / "lcd.c").write_text(LCD)
    elf = _build(Path(work), Path(work) / "lcd.elf", STATION / "firmware" / "startup.c", "lcd.c")
    b = _open(sch, elf)
    try:
        T.bench(b.id, run_s=0.05)
        shown = _values(b.url)["screen:U3"]
        ram = bytes.fromhex(shown["text"]).decode("ascii")
        assert ram[:16] == "Hello, bench    " and ram[40:56] == "    row two     " and shown["font"].startswith("15" * 8), shown
        assert [e["kind"] for e in b.desk.layout.elements if e["kind"] in ("slider", "switch", "keypad", "display")] == ["display"], "its wires are no inputs"
    finally:
        T.bench_close(b.id)
