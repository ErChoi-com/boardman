"""The one HTML file of a board (kicad_mcp/sim/demo.py): its recording is what the simulation does, the page plays that and nothing else, and
it stands alone.

The gamepad's file in docs/demo is held against a fresh run of its firmware on its circuit. A board drawn by lot shows that nothing in it is
about the gamepad. Node plays the recordings; where there is Chrome, a visitor works the page on a computer and on a phone.
"""
from __future__ import annotations

import json
import random
import re
import subprocess
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

import pytest

import _demo_page as D
import kicad_mcp  # noqa: F401
from kicad_mcp.sim import demo
from test_inside import SEED, _doorbell, _gamepad

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "demo" / "gamepad.html"
PLAYER = demo.OWN / "recording.js"
# what a visitor did, one after the other, each held for so long; then what every address has
PLAY = """
require(process.argv[2]);
const { packed, does } = JSON.parse(require("fs").readFileSync(0));
(async () => {
  let now = 0;
  const r = new Recording(await Recording.unpacked(packed), () => now), out = [];
  for (const [give, seconds] of does) {
    let error = null;
    try { r.give(give); } catch (e) { error = e.message; }
    for (const end = now + seconds; now < end; now += .004) r.tick();
    const seen = await (await r.fetch(`/api/inside?after=${out.length ? out.at(-1).count : 0}&starts=${out.length ? 1 : 0}`)).json();
    out.push({ error, count: seen.count, stories: seen.stories.filter((s) => s.given), values: r.values });
  }
  console.log(JSON.stringify(out));
})();
"""


def _played(work, html: str, does: list) -> list[dict]:
    f = Path(work) / "play.cjs"
    f.write_text(PLAY, encoding="utf-8")
    r = subprocess.run(["node", str(f), str(PLAYER)], input=json.dumps({"packed": re.search(r'id="data">([^<]*)<', html)[1], "does": does}), capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _ends(told: dict, run: dict) -> dict:
    """What every address has when a run is over."""
    out = dict(told["rest"]["values"])
    for _, values in run["samples"]:
        out.update(values)
    return {**out, **run["give"]}


def _pairs(told: dict) -> list[tuple[dict, dict]]:
    return list(zip(told["runs"][::2], told["runs"][1::2]))


def _stands_alone(html: str):
    """Nothing in the file is an address of somewhere else, but for the name of SVG and the policy that forbids asking for one."""
    assert set(re.findall(r"https?://[^\s\"'<>)]+", html)) <= {"http://www.w3.org/2000/svg"}
    assert not re.search(r"<(script|link|img|iframe)[^>]*\s(src|href)=", html) and "default-src 'none'" in html
    told = D.recording(html)
    for text in (*told["files"].values(), told["board"] or ""):
        assert not re.search(r"""(href|src)\s*=\s*["']?http|url\(["']?http|<script""", text), "the drawings ask for nothing either"


def test_what_comes_twice_is_kept_once(work):
    """pack() and the player's own way back agree on any value; Python's in _demo_page.py too."""
    r = random.Random(SEED)

    def value(deep: int):
        k = r.randrange(7 if deep else 5)
        return [None, True, r.randrange(-9, 9), round(r.uniform(-9, 9), 3), "".join(r.choices('aé"\\$µ ', k=r.randrange(9))), None, None][k] if k < 5 else (
            [value(deep - 1) for _ in range(r.randrange(5))] if k == 5 else {f"k{i}": value(deep - 1) for i in range(r.randrange(2, 5))})
    some = [{f"n{i}": value(3) for i in range(6)} for _ in range(12)]
    whole = {"rest": {"values": {}, "look": {"count": 0, "stories": []}}, "runs": [], "controls": [], "any": [r.choice(some) for _ in range(120)]}
    packed = demo.pack(whole)
    assert len(json.dumps(packed)) < .7 * len(json.dumps(whole)) and packed["pieces"]
    f = Path(work) / "back.cjs"
    f.write_text("require(process.argv[2]); console.log(JSON.stringify(Recording.joined(JSON.parse(require('fs').readFileSync(0)))))", encoding="utf-8")
    got = subprocess.run(["node", str(f), str(PLAYER)], input=json.dumps(packed), capture_output=True, text=True, encoding="utf-8")
    assert json.loads(got.stdout) == whole, got.stderr


def test_the_page_plays_what_was_recorded(work):
    """Any control, in any order: it ends as its own recorded run ended, whatever was worked before, and tells that run's story."""
    html = PAGE.read_text(encoding="utf-8")
    told, r = D.recording(html), random.Random(SEED)
    _stands_alone(html)
    assert len(html) < 1.5e6, "it has to open quickly"
    pairs, does, want = _pairs(told), [], []
    for there, back in r.sample(pairs, 40):
        does.append([there["give"], .5])
        want.append(there)
        if r.random() < .5:
            does.append([back["give"], .5])
            want.append(back)
    for give, run, got in zip(does, want, _played(work, html, does)):
        assert not got["error"] and got["values"] == _ends(told, run), give
        assert [s["say"] for s in got["stories"][-1]["steps"]] == [s["say"] for s in run["story"]["steps"]], give
        t = [s["t"] for s in got["stories"][-1]["steps"]]
        assert t == sorted(t) and got["stories"][-1]["t"] == t[0]


def test_between_the_recorded_places(work):
    """A stick goes to the nearest place that was recorded. A tap shorter than its run is still seen whole. What was not recorded is refused."""
    html = PAGE.read_text(encoding="utf-8")
    told, r = D.recording(html), random.Random(SEED + 1)
    stick = next(s for s in told["plan"]["sticks"])
    x, y, top = f"input:{stick['x']}", f"input:{stick['y']}", told["vref"]
    places = [p["give"] for p, _ in _pairs(told) if x in p["give"]] + [{x: top / 2, y: top / 2}]
    asked = [{x: round(r.uniform(0, top), 4), y: round(r.uniform(0, top), 4)} for _ in range(30)]
    for give, got in zip(asked, _played(work, html, [[a, .5] for a in asked])):
        near = min(places, key=lambda p: (p[x] - give[x]) ** 2 + (p[y] - give[y]) ** 2)
        assert abs(got["values"][x][0] - near[x]) < .02 * top and abs(got["values"][y][0] - near[y]) < .02 * top if isinstance(got["values"][x], list) else {x: got["values"][x], y: got["values"][y]} == near
    b = f"button:{told['plan']['buttons'][0]['id']}"
    first, last = _played(work, html, [[{b: True}, .001], [{b: False}, 1]])
    assert [s["steps"][0]["say"].split()[-1] for got in (first, last) for s in got["stories"]] == ["pressed", "go"] and last["values"] == _ends(told, next(k for p, k in _pairs(told) if b in p["give"]))
    assert _played(work, html, [[{"usb:out": "12"}, .1]])[0]["error"]


def _shapes(svg: str) -> Counter:
    """Every shape and text of one of KiCad's drawings, each with its place and the style that holds for it, and how often it is there. The order
    is KiCad's own affair: on Windows it draws the same sheet's parts one after the other in another one."""
    out = Counter()

    def walk(e, style: dict):
        tag = e.tag.rpartition("}")[2]
        style = {**style, **{k.strip(): v.strip() for k, _, v in (x.partition(":") for x in e.get("style", "").split(";")) if v}}
        if tag in ("title", "desc"):        # the title holds the moment it was drawn
            return
        if tag not in ("svg", "g"):
            style = {k: v for k, v in style.items() if style.get(k.split("-")[0]) != "none" or k in ("fill", "stroke")}       # how thick or clear nothing is
            out[tag, " ".join((e.text or "").split()), *sorted((k, " ".join(v.split())) for k, v in e.attrib.items() if k != "style"), *sorted(style.items())] += 1
        for x in e:
            walk(x, style)
    walk(ElementTree.fromstring(svg), {})
    return out


def _ways(run: dict) -> set:
    """Of all that came out of the board: what it was, and the functions that took a hand in it. Which of them comes first in a millisecond, and
    what the firmware prints, depend on the moment."""
    steps, out = run["story"]["steps"], set()
    for s in steps:
        if s["kind"] == "shown" and " prints " not in s["say"]:
            what, by = s["say"].split(":")[0], []
            while s.get("after") is not None:
                s = steps[s["after"]]
                by += [s["code"]["chain"][0][0]] if s.get("code") else []
            out.add((what, by[0], s["at"] if "at" in s else s["lit"][0]))
    return out


def _least(told: dict, pair: tuple) -> bool:
    """Whether the computer hears of no more than a count here and there."""
    a, b = (_ends(told, run)["usb:state"]["fields"] for run in pair)
    return all(abs(a[k] - b[k]) <= 1 for k in a) and not any(k.startswith(("button:", "input:")) for k in pair[0]["give"])


def test_the_gamepads_page_against_a_fresh_run(work):
    """The file in docs/demo is of this board and this firmware: worked anew, its controls do the same."""
    told, r = D.recording(PAGE.read_text(encoding="utf-8")), random.Random(SEED + 2)
    old = {json.dumps(run["give"], sort_keys=True): (there, back) for there, back in _pairs(told) for run in (there,)}
    schematic, elf, pins, pcb = _gamepad(work)
    wanted = r.sample([k for k in old if "button" in k], 3) + r.sample([k for k in old if "input" in k], 4) + [k for k in old if "usb" in k]
    # only these places, and the board's own picture is as before
    every = demo.controls

    def some(desk, steps):
        out = []
        for c in every(desk, steps):
            places = tuple(p for p in c.places if json.dumps(c.at(p), sort_keys=True) in wanted)
            out += [demo.Control(c.name, c.addresses, c.rest, places)] if places else []
        return out
    demo.controls = some
    try:
        new = demo.record(schematic, elf, pins, pcb)
    finally:
        demo.controls = every
    fresh = _pairs(new)
    assert len(fresh) == len(wanted) and new["mode"] == told["mode"] == "circuit"
    a, b = new["files"], told["files"]
    assert a.keys() == b.keys()
    for name in a:
        if name.startswith("schematic/"):
            now, then = _shapes(a[name]), _shapes(b[name])
            assert len(then) > 1000 and (list((now - then).items())[:3], list((then - now).items())[:3]) == ([], []), name
        else:
            assert a[name].splitlines() == b[name].splitlines(), name
    for pair in fresh:
        for now, then in zip(pair, old[json.dumps(pair[0]["give"], sort_keys=True)]):
            a, b = _ends(new, now), _ends(told, then)
            for k in a:
                if k.startswith(("button:", "led:", "load:", "pin:")):
                    assert a[k] == pytest.approx(b[k], abs=.02), (now["give"], k)
            for field, v in a["usb:state"]["fields"].items():
                assert abs(v - b["usb:state"]["fields"][field]) <= (1 if v > 10 else 0), (now["give"], field)
            still = {"The computer gets a USB report"} if _least(new, pair) else set()        # a reading that wavers by one count makes a report too, or not
            assert {w for w in _ways(now) if w[0] not in still} == {w for w in _ways(then) if w[0] not in still} != set(), now["give"]


def test_a_board_drawn_by_lot(work):
    """Another chip on another simulator, names nobody has seen: the same command makes its page."""
    d = _doorbell(work, SEED + 7)
    told = demo.record(d.schematic, d.elf, steps=1)
    html = demo.page(told, "By lot.")
    _stands_alone(html)
    pairs = _pairs(D.recording(html))
    assert pairs and told["plan"]["mcu_part"] in demo.note(told, demo.datetime.date(2027, 1, 2)) and "2 January 2027" in demo.note(told, demo.datetime.date(2027, 1, 2))
    does = [[run["give"], .5] for p in pairs for run in p]
    for (give, _), run, got in zip(does, told["runs"], _played(work, html, does)):
        assert not got["error"] and got["values"] == json.loads(json.dumps(_ends(told, run))), give
    assert any(len(run["story"]["steps"]) > 4 for run in told["runs"]), "something comes of what is done"


@pytest.mark.parametrize("device", D.DEVICES)
def test_a_visitor_works_the_page(work, device):
    """In Chrome: press, look inside, move the stick, and the keyboard. The page of today's scripts with the recording in docs/demo."""
    pytest.importorskip("playwright.sync_api")
    if not D.chrome():
        pytest.skip("no Chrome on this computer")
    told = D.recording(PAGE.read_text(encoding="utf-8"))
    f = Path(work) / "page.html"
    f.write_text(demo.page(told, "A test."), encoding="utf-8")
    ends = {json.dumps(run["give"], sort_keys=True): _ends(told, run)["usb:state"]["fields"] for run in told["runs"]}
    with D._browser() as browser:
        v = D.Visitor(browser, f, device)
        try:
            for b in random.Random(SEED).sample([b for b in told["plan"]["buttons"] if len(b["label"]) == 1], 2):
                spot = v.page.get_by_label(b["label"], exact=True)
                v.hold(spot)
                assert v.value("usb:state")["fields"] == ends[json.dumps({f"button:{b['id']}": True})], b
                assert v.steps() and b["net"] in v.steps()[1], "the story of this press, not of the one before"
                v.let_go(spot)
                assert v.value("usb:state")["fields"] == ends[json.dumps({f"button:{b['id']}": False})]
            v.page.locator("#play").click()
            v.on(40)
            assert v.page.locator("#count").inner_text().split(" of ")[0] == str(len(v.steps()))
            st = told["plan"]["sticks"][0]
            pad = v.page.get_by_label(f"Stick {st['part']}")
            v.hold(pad, 400, 0)
            top = told["vref"]
            assert v.value("usb:state")["fields"] == ends[json.dumps({f"input:{st['x']}": top, f"input:{st['y']}": top / 2}, sort_keys=True)]
            v.let_go(pad)
            if device == "computer":
                one = next(b for b in told["plan"]["buttons"] if len(b["label"]) == 1)
                v.page.keyboard.down(one["label"].lower())
                v.page.wait_for_timeout(300)
                assert v.value("usb:state")["fields"] == ends[json.dumps({f"button:{one['id']}": True})]
                v.page.keyboard.up(one["label"].lower())
                pad.focus()
                v.page.keyboard.down("ArrowUp")
                v.page.wait_for_timeout(400)
                assert v.value("usb:state")["fields"] == ends[json.dumps({f"input:{st['x']}": top / 2, f"input:{st['y']}": top}, sort_keys=True)]
                v.page.keyboard.up("ArrowUp")
            assert v.page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "nothing sticks out"
            assert not v.wrong and v.asked == [f.resolve().as_uri()], (v.wrong, v.asked)
        finally:
            v.close()
