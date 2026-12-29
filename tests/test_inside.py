"""The bench's inside view: what a press sets off, followed through the circuit, the chip and the firmware.

First the frame alone, with a source and a pane made up here. Then real runs in each simulator: the example gamepad (Renode), a doorbell
whose pins, names and parts are drawn by lot (avr8js), and a board on the Pico SDK (rp2040js). What the view tells is held against the
source code, the circuit's own voltages and what the bench measured outside.
"""
from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import fw_boards
import test_backends as K
import kicad_mcp  # noqa: F401
from kicad_mcp.design.project import create_project
from kicad_mcp.sim import bench as B
from kicad_mcp.sim import bench_web
from kicad_mcp.sim.bench_desk import Desk
from kicad_mcp.sim.inside import view as V
from kicad_mcp.sim.inside.events import BY, GIVEN, READ, SHOWN, STORE, THEN, USE, WRITE, Batch, Code, Event
from kicad_mcp.sim.inside.pane import Pane
from kicad_mcp.sim.inside.source import Run, Source, classes
from kicad_mcp.sim.inside.steps import steps

FW = Path(__file__).parent / "firmware"
GAMEPAD = Path(__file__).resolve().parents[1] / "examples" / "gamepad-two-stick"
SEED = 20261229


# ----------------------------------------------------------------------------- the frame, without a simulator
class Weather(Source):
    """A source of this test's own: tells what the test puts into `soon`."""
    soon: list = []
    calls: list = []

    @classmethod
    def fits(cls, run):
        return run.circuit is None

    def open(self):
        self.calls.append("open")
        self.about = {"sky": "blue"}
        self.cannot = ["No wind here."]

    def close(self):
        self.calls.append("close")

    def given(self, address, value):
        self.soon.append(Event(GIVEN, address, self.run.bench.t, f"{address} is {value}", value=value, gives=(address,)))

    def take(self):
        out, self.soon[:] = Batch(list(self.soon), {"part:sky": 1}, {"block:cloud": 3}), []
        return out


class Window(Pane):
    name, title = "window", "Window"

    def ground(self):
        return {"sky": self.about["sky"]}

    def more(self, name):
        return (b"<svg/>", "image/svg+xml") if name == "sky" else None


def _view(kinds=(Weather,), panes=(Window,)):
    bench = SimpleNamespace(t=1.0, backend=SimpleNamespace(process=object()))
    Weather.soon, Weather.calls = [], []
    return bench, V.View(lambda: Run(bench), lambda job: job(), list(kinds), list(panes))


def _did(function, kind, at, t, value, was=None, **more):
    return Event(kind, at, t, f"{at} {value}", value=value, was=was, code=Code(((function, "a.c", 1),)), flow="cpu", **more)


def test_a_new_source_and_a_new_pane_need_nothing_else():
    """Catches: a source or a pane that some other part has to know of. The view, its page's answers and the stories come from these two."""
    bench, v = _view()
    assert v.panes() == [{"name": "window", "title": "Window"}] and Weather.calls == []
    first = v.look()
    assert Weather.calls == ["open"] and first["stories"] == [] and first["cannot"] == ["No wind here."] and first["ideal"]
    assert v.ground("window") == {"sky": "blue"} and v.more("window", "sky") == (b"<svg/>", "image/svg+xml")
    v.given("button:rain", True)
    Weather.soon.append(Event(SHOWN, "part:grass", 1.001, "The grass is wet", value=True, needs=("button:rain",)))
    bench.t = 1.1
    v.heard()
    got = v.look(first["count"], first["starts"])
    story, = got["stories"]
    assert story["given"] and [s["say"] for s in story["steps"]] == ["button:rain is True", "The grass is wet"]
    assert story["steps"][1]["after"] == 0 and story["steps"][1]["how"] == BY and story["steps"][1]["set"] == {"part:grass": True}
    assert got["now"]["part:sky"] == 1 and v.look(got["count"], got["starts"])["stories"] == []


def test_the_classes_of_a_folder_are_found_by_being_there(work, monkeypatch):
    home = Path(work) / "more_sources"
    home.mkdir()
    (home / "__init__.py").write_text("")
    (home / "half.py").write_text("from kicad_mcp.sim.inside.source import Source\nclass Half(Source):\n    pass\n")
    (home / "whole.py").write_text("from .half import Half\nclass Whole(Half):\n    fits = classmethod(lambda c, r: True)\n    open = close = take = lambda s: None\n")
    monkeypatch.setattr(sys, "path", [str(work), *sys.path])
    assert [c.__name__ for c in classes("more_sources", Source)] == ["Whole"], "one that is unfinished, or only imported, is none"
    assert {c.name for c in classes(".panes", Pane)} == {"schematic", "chip", "firmware"}
    for c in classes(".panes", Pane):
        assert (bench_web.UI / "panes" / f"{c.name}.js").is_file(), f"no drawing for {c.name}"


def test_nobody_looking_costs_nothing(monkeypatch):
    """Closed until a page asks; closed again when no page has asked for a while, and at the end."""
    bench, v = _view()
    v.heard()
    v.given("button:rain", True)
    assert Weather.calls == [] and Weather.soon == []
    v.look()
    now = time.monotonic()
    monkeypatch.setattr(V.time, "monotonic", lambda: now + V.LOOKED_S + 1)
    v.heard()
    assert Weather.calls == ["open", "close"]
    v.look()
    bench.backend.process = object()            # the board was restarted
    v.look()
    assert Weather.calls == ["open", "close"] * 2 + ["open"]
    v.close()
    assert Weather.calls[-1] == "close"


def test_what_goes_back_to_what():
    """By the place that changed; else to what the same doer did just before. What goes on all the time belongs to no press."""
    bench, v = _view()
    v.look()
    for k in range(6):                          # a tick that counts, whatever is pressed
        Weather.soon += [_did("tick", STORE, "memory:1", 1.995 + k * 1e-3, k + 1, k, gives=("memory:1",))]
    bench.t = 2.0
    v.heard()
    v.given("button:rain", True)
    Weather.soon += [
        _did("poll", READ, "block:port", 2.001, 1, needs=("button:rain",)),
        _did("poll", USE, "memory:9", 2.001001, 5, needs=("memory:9",)),
        _did("count", STORE, "memory:2", 2.001002, 1, 0, gives=("memory:2",)),
        _did("tick", STORE, "memory:1", 2.001003, 7, 6, gives=("memory:1",)),
        _did("lamp", WRITE, "block:port", 2.4, 8, 0, needs=("memory:2",)),
        Event(SHOWN, "part:lamp", None, "The lamp is on", needs=("nothing",)),
    ]
    v.heard()
    story = next(s for s in v._recorder.stories.values() if s.given)
    told = [(e.at, e.how) for e in story.events]
    assert told == [("button:rain", ""), ("block:port", BY), ("memory:9", THEN), ("memory:2", THEN), ("block:port", BY)], (told, [(s.root.say, [e.say for e in s.events]) for s in v._recorder.stories.values()])
    ticks = next(s for s in v._recorder.stories.values() if not s.given and s.root.at == "memory:1")
    assert ticks.times > 3 and abs(ticks.every - 0.001) < 1e-4
    seen = steps(story)
    assert [s.kind for s in seen] == [GIVEN, READ, STORE, WRITE] and seen[2].after == 1, "a value only looked at is no step, and breaks no chain"


def test_a_knob_on_its_way_is_one_story():
    bench, v = _view()
    v.look()
    for k in range(5):
        v.given("input:pot", k / 5)
        bench.t += 0.1
        v.heard()
    v.given("button:rain", True)
    v.given("button:rain", False)
    v.heard()
    assert [len(s.events) for s in v._recorder.stories.values() if s.given] == [5, 1, 1]


# ----------------------------------------------------------------------------- real runs
class Look:
    """A bench with its inside view open."""

    def __init__(self, schematic, elf, firmware=None, pcb=None, circuit=False):
        self.bench = B.make_bench(schematic, elf, firmware, pcb=pcb)
        self.desk = Desk(self.bench)
        if circuit:
            self.desk.switch("circuit")
            end = time.monotonic() + 240
            while self.desk.circuit.state in ("starting", "compiling") or not self.desk.circuit.cosim:
                assert time.monotonic() < end and self.desk.circuit.state != "failed", self.desk.circuit.error
                time.sleep(0.05)

    def go(self, seconds):
        if self.desk.mode == "circuit":
            self.desk.play(seconds)
            while self.desk.circuit.left > 1e-4 and self.desk.circuit.state != "failed":
                self.desk.inside._asked = time.monotonic()
                time.sleep(0.01)
            assert self.desk.circuit.state != "failed", self.desk.circuit.error
        else:
            for _ in range(max(1, round(seconds / 0.05))):       # a page would ask all the while
                self.desk.inside._asked = time.monotonic()
                self.bench.run(min(seconds, 0.05))

    def press(self, address, value=True, seconds=0.1) -> list[dict]:
        """The steps of the story that this begins."""
        self.desk.inside.look()
        self.desk.give({address: value})
        self.go(seconds)
        got = self.desk.inside.look()
        return [s for s in got["stories"] if s["given"]][-1]["steps"]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.desk.close()
        self.bench.close()


def _functions(told: list[dict]) -> list[str]:
    return [s["code"]["chain"][0][0] for s in told if s.get("code")]


def _line(look: Look, step: dict) -> str:
    """The source line a step names, as the firmware pane shows it."""
    _, file, line = step["code"]["chain"][0]
    return look.desk.inside.more("firmware", file)[0].decode().splitlines()[line - 1]


def _chain(told: list[dict], last: int) -> list[int]:
    """The steps that led to this one."""
    out = [last]
    while "after" in told[out[-1]]:
        out.append(told[out[-1]]["after"])
    return out[::-1]


def _gamepad(work) -> tuple:
    """The example's board and its firmware built from its sources as build.sh does, so that lines and callers can be told."""
    src, out = Path(work) / "firmware", Path(work) / "gamepad.elf"
    shutil.copytree(GAMEPAD / "firmware", src, ignore=shutil.ignore_patterns("out"))
    shutil.copytree(GAMEPAD / "board", Path(work) / "board")
    command = re.search(r"^arm-none-eabi-gcc .*?-o out/gamepad\.elf$", (src / "build.sh").read_text(encoding="utf-8"), re.S | re.M)[0]
    r = subprocess.run([*command.replace("\\\n", " ").replace("out/gamepad.elf", "").split()[:-1], "-o", str(out)], cwd=src, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    schematic, pcb, fw = B.find_files(str(Path(work) / "board"), str(out), None, None)
    return schematic, str(out), str(src / "pins.json"), pcb


def test_a_press_of_the_gamepad_reaches_the_computer(work):
    """From the switch to the USB report on ideal pins; each step names the line that did it, and the view leaves nothing behind when closed."""
    with Look(*_gamepad(work)) as x:
        x.go(0.4)
        x.desk.inside.look()
        x.go(0.3)
        told = x.press("button:SW5")
        end = next(i for i, s in enumerate(told) if s["say"].startswith("The computer gets a USB report"))
        way = [told[i] for i in _chain(told, end)]
        assert "Button 1 = 1" in way[-1]["say"] and [s["kind"] for s in way[:3]] == ["given", "level", "read"], way
        net = next(q["net"].lstrip("/") for q in x.bench.plan["pins"].values() if q["button"] == "SW5")
        assert f"net:{net}" in way[1]["lit"] and way[1]["set"][f"net:{net}"] == 0 and f"{net} is low" in way[2]["say"]
        # the functions are those of the source, and each line says what the step does
        want = ["hal_buttons", "debounce_step", "usb_send_report", "pma_write"]
        assert list(dict.fromkeys(f for f in _functions(told) if f in want)) == want and _functions(way)[-1] == want[-1], (_functions(told), _functions(way))
        assert "IDR" in _line(x, way[2]) and "cnt" in _line(x, next(s for s in way if s.get("code", {}).get("chain", [[0]])[0][0] == "debounce_step"))
        late = way[-1]["t"] - way[0]["t"]
        assert 0.004 < late < 0.02, f"four samples a millisecond apart, then the report: {late}"
        assert all(a["t"] <= b["t"] for a, b in zip(told, told[1:]))
        # held on, nothing more comes of it
        assert len(x.press("button:SW1", seconds=0.2)) > 3
        assert len([s for s in x.desk.inside._recorder.stories.values() if s.given][0].events) < 60
        blocks = {b["name"]: b for b in x.desk.inside.ground("chip")["blocks"]}
        assert {"gpioPortB", "adc", "usart1"} <= set(blocks)
        x.desk.inside._asked = -1e9
        x.bench.run(0.05)
        assert x.desk.inside._recorder is None
        x.bench.run(0.1)
        assert x.bench.t > 0.9 and not x.bench.last.get("errors")


def _doorbell(work, seed) -> SimpleNamespace:
    """A doorbell of which nothing is known here but its idea: pins, parts' numbers and nets' names are drawn by lot."""
    r = random.Random(seed)
    if not shutil.which("avr-gcc"):
        pytest.fail("avr-gcc is needed to build the test firmware")
    name = lambda: "".join(r.choice("ABDEGKLMNRTZ") for _ in range(5))  # noqa: E731
    bell, lamp, sw, res, led = r.randrange(2), r.randrange(6), f"SW{r.randrange(2, 90)}", f"R{r.randrange(2, 90)}", f"D{r.randrange(2, 90)}"
    push, out, anode = name(), name(), name()
    sch = create_project(str(Path(work) / "bell"), "bell")["schematic"]
    fw_boards.draw(sch, {"U1": ("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU"), sw: ("Switch:SW_Push", "Bell"), res: ("Device:R", "1k"),
                         led: ("Device:LED", "green LED"), "C1": ("Device:C", "100n")},
                   {"+5V": "U1.4 U1.6 U1.18 C1.1", "GND": f"U1.3 U1.5 U1.21 {sw}.2 {led}.1 C1.2", push: f"U1.PD{2 + bell} {sw}.1", out: f"U1.PB{lamp} {res}.1",
                    anode: f"{res}.2 {led}.2", "TXD": "U1.PD1"})
    elf = Path(work) / "bell.elf"
    subprocess.run(["avr-gcc", "-mmcu=atmega328p", "-DF_CPU=16000000UL", f"-DBELL={bell}", f"-DLAMP={lamp}", "-Os", "-gdwarf-4", "-Wall",
                    str(FW / "avr_doorbell.c"), "-o", str(elf)], check=True)
    return SimpleNamespace(schematic=sch, elf=str(elf), button=sw, push=push, out=out, anode=anode, led=led, lamp=lamp, bell=bell)


def test_a_board_drawn_by_lot_with_its_circuit(work):
    """Another chip, another simulator, names nobody has seen: an interrupt this time, and real volts from the compiled circuit."""
    d = _doorbell(work, SEED)
    with Look(d.schematic, d.elf, circuit=True) as x:
        x.go(0.3)
        first = x.desk.inside.look()
        assert not first["ideal"] and first["stories"] == []
        x.go(0.3)
        told = x.press(f"button:{d.button}", seconds=0.1)
        say = [s["say"] for s in told]
        assert say[0].startswith(f"{d.button}") and any(re.fullmatch(rf"{d.push}: [45]\.\d\d → -?0\.\d\d V", s) for s in say), say
        assert f"The chip breaks off for INT{d.bell}" in say and any(s.startswith("rings = 1") or s == "rings: 0 → 1" for s in say), say
        assert f"writes portB.PORT: {1 << d.lamp}" in say and f"{d.led} goes on" in say and "usart0 prints ring" in say, say
        light = _chain(told, say.index(f"{d.led} goes on"))
        assert _functions([told[i] for i in light])[-1] == "lamp" and light[0] == 0, say
        lit = next(s for s in told if s["say"].startswith(f"{d.anode}: "))
        now = x.desk.inside.look()["now"]
        assert abs(lit["set"][f"net:{d.anode}"] - x.desk.circuit.cosim.trace[-1]["v"][f"v({x.desk.circuit.cosim.node(d.anode)})"]["last"]) < 0.05
        assert now["circuit:engine"]["engine"] == "live" and now["circuit:engine"]["error"]["volts"] < 0.05
        # the sheet: every net that moved has its place on the drawing, the button too
        sheet, = x.desk.inside.ground("schematic")["sheets"]
        assert {d.push, d.out, d.anode} <= set(sheet["ends"]) and {d.button, d.led} <= set(sheet["parts"])
        assert b"<svg" in x.desk.inside.more("schematic", sheet["file"])[0][:300]


@pytest.mark.parametrize("chip", K.CHIPS)
def test_an_interrupt_from_a_pin_on_every_chip(work, chip):
    """The firmware that every simulator runs the same (firmware/contract.c): an edge, its interrupt, the count, and what the main loop does
    about it. Then it resets the chip, and the view still hears each thing once."""
    sch, pins = K._board(chip)
    uart, pin = K.CHIPS[chip][3], {n: p for p, n in K.CHIPS[chip][2].items()}
    with Look(sch, K._elf(chip), pins) as x:
        x.go(0.3)
        x.press(f"pin:{pin['IN']}", True)
        x.go(0.5)
        for again in range(2):
            told = x.press(f"pin:{pin['IN']}", False, 0.05)
            say = [s["say"] for s in told]
            count = next(i for i, s in enumerate(told) if any(e[0].startswith("falls") for e in s.get("events", ())))
            way = [told[i]["kind"] for i in _chain(told, count)]
            assert way[:3] == ["given", "level", "interrupt"], (way, say)
            out = next(i for i, s in enumerate(say) if s == f"OD ({pin['OD']}) goes low")
            assert _chain(told, out)[0] == 0 and told[out]["t"] - told[0]["t"] < 0.005, say
            x.press(f"pin:{pin['IN']}", True)
            x.go(0.3)
            often = x.desk.inside.look()["often"]
            if again:
                assert all(0.6 < often.get(k, 0) / n < 1.6 for k, n in before.items() if n > 200), {k: (round(n), round(often.get(k, 0))) for k, n in before.items()}
            else:
                before = often
                assert len([n for n in before.values() if n > 200]) > 1
                x.desk.give({f"text:{uart}": "r"})
                x.go(0.3)
                assert x.bench.uart_text[uart].count("boot") == 2, x.bench.uart_text


# ----------------------------------------------------------------------------- its page
def test_the_pages_answers(work):
    d = _doorbell(work, SEED + 1)
    bench = B.make_bench(d.schematic, d.elf, None)
    url = bench_web.serve(bench, 0, look=True)

    def get(path):
        with urllib.request.urlopen(url + path, timeout=30) as r:
            return r.headers["Content-Type"], r.read()
    try:
        assert b"inside.js" in get("inside")[1]
        got = json.loads(get("api/inside")[1])
        assert [p["name"] for p in got["panes"]] == ["schematic", "chip", "firmware"]
        bench.run(0.1)
        for p in got["panes"]:
            assert json.loads(get(f"api/inside/{p['name']}")[1])
            assert get(f"panes/{p['name']}.js")[0].startswith("text/javascript")
        bench.desk.give({f"button:{d.button}": True})
        bench.run(0.1)
        story, = [x for x in json.loads(get("api/inside")[1])["stories"] if x["given"]]
        file, = {c[1] for x in story["steps"] if x.get("code") for c in x["code"]["chain"] if c[1]}
        kind, text = get("api/inside/firmware/" + urllib.parse.quote(file, safe=""))
        assert kind.startswith("text/plain") and text.decode() == (FW / "avr_doorbell.c").read_text(encoding="utf-8")
        for path in ("panes/nope.js", "panes/../inside.js", "api/inside/firmware/..%2F..%2Fetc%2Fpasswd", "api/inside/firmware/%2Fetc%2Fpasswd", "api/inside/schematic/nope"):
            with pytest.raises(urllib.error.HTTPError) as e:
                get(path)
            assert e.value.code in (400, 404), path
            e.value.close()
    finally:
        bench.close()
