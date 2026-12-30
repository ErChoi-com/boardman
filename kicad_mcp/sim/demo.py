"""One HTML file of a board that anyone can open and work, with nothing to install: its buttons and sticks, and what each sets off in the
schematic, the chip and the firmware.

    python -m kicad_mcp.sim.demo <board folder> <firmware.elf> [-o board.html]

The file simulates nothing. Here the board runs on its circuit as on the bench, each input is worked on its own from rest, and what happened is
kept: the values on the board, and the story that the inside view tells of it. The page shows the kept run of what one does on it, and says so.

    controls()      the inputs a board has, with the places each is put to, from the board's own plan
    Recording       works them one after another on a bench_desk.Desk and keeps the runs
    page()          the recording and the pages' own scripts (bench_ui) in one file; bench_ui/demo/ has what is only for it: demo.html, demo.css, demo.js and recording.js, which plays the runs
"""
from __future__ import annotations

import argparse
import base64
import datetime
import gzip
import html
import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import hid_report
from .bench import find_files, make_bench
from .bench_desk import CIRCUIT, LIVE, Desk
from .bench_signals import pretty
from .bench_web import UI, _page_desk, _page_plan, board_picture

STEPS = 5                       # places of a stick or a knob from its middle to its end
SETTLE_S = 0.5                  # board time before the first run, past the start-up of firmware and circuit
STRETCH_S, LONGEST_S = 0.02, 0.4        # a run is over when a stretch brings nothing more of what the input set off
LOOK_S = 0.12                   # board time before each run in which the view learns what goes on by itself
STARTING_S = 600                # wall seconds the circuit may take to be compiled
OWN = UI / "demo"
FACES = ("usb", "screen")       # what someone at the board sees beside it: the roles of the elements (bench_elements' fits) that show it
UNPACKED = 24                   # characters: shorter pieces aren't worth a number of their own


# ----------------------------------------------------------------------------- what is worked
@dataclass(frozen=True)
class Control:
    """An input, or two that one hand moves together. A place is a value for each address; every run starts at rest and goes back there."""
    name: str
    addresses: tuple
    rest: tuple
    places: tuple

    def at(self, place: tuple) -> dict:
        return dict(zip(self.addresses, place))


def _track(top: float, steps: int) -> list[float]:
    return [round(top * i / (2 * steps), 4) for i in range(2 * steps + 1)]


def controls(desk: Desk, steps: int = STEPS) -> list[Control]:
    """What there is to work on this board. A stick is round: only the places inside its circle are there."""
    plan, out = desk.bench.plan, []
    for b in plan["buttons"]:
        out.append(Control(str(b["label"] or b["ref"]), (f"button:{b['id']}",), (False,), ((True,),)))
    track, inside = _track(plan["vref"], steps), [(i, j) for i in range(-steps, steps + 1) for j in range(-steps, steps + 1) if 0 < i * i + j * j <= steps * steps]
    paired = set()
    for s in plan["sticks"]:
        paired |= {s["x"], s["y"]}
        out.append(Control(f"Stick {s['part']}", (f"input:{s['x']}", f"input:{s['y']}"), (track[steps],) * 2, tuple((track[i + steps], track[j + steps]) for i, j in inside)))
    for a in plan["analog"]:
        if a["net"] not in paired:
            out.append(Control(pretty(a["net"]), (f"input:{a['net']}",), (track[steps],), tuple((v,) for i, v in enumerate(track) if i != steps)))
    for size, name in _reports_taken(desk.bench):
        out.append(Control(name, ("usb:out",), ("00" * size,), (("ff" * size,),)))
    return out


def _reports_taken(bench) -> list[tuple[int, str]]:
    """The reports that the device takes from the computer, by its own report descriptors: (bytes, name)."""
    out = []
    for e in bench.usb_events if bench.plan["usb"] else ():
        if e.get("name") == "report_descriptor" and not e.get("error"):
            fields = [f for f in hid_report.parse(bytes.fromhex(e["data"]))["output"] if f["report_id"] is None]
            if any(not f["const"] for f in fields):
                out.append((hid_report.report_bytes(fields), f"The computer sends {'ff' * hid_report.report_bytes(fields)}"))
    return out


# ----------------------------------------------------------------------------- the recording
def _text(data: bytes) -> str:
    """A drawing or a source with the same line ends wherever the file was made: Windows writes and checks out its own."""
    return data.decode("utf-8").replace("\r\n", "\n")


@dataclass
class Recording:
    """Every control of a desk, worked once from rest to each of its places and back."""
    desk: Desk
    steps: int = STEPS
    tell: object = lambda text: None
    runs: list = field(default_factory=list)            # [{give, samples, story}]
    rest: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.desk.mode == CIRCUIT:
            self._bench = self.desk.circuit.cosim.bench
        else:
            self._bench = self.desk.bench
            self._bench.pause()

    def make(self) -> "Recording":
        desk = self.desk
        desk.inside.look()
        self._on(SETTLE_S)
        for c in controls(desk, self.steps):
            desk.give(c.at(c.rest))
        self._on(SETTLE_S)
        self.controls = controls(desk, self.steps)
        self.rest = {"values": desk.since(0, desk.mode)["samples"][0][1], "look": desk.inside.look()}
        own = [desk.inside.story(s["id"]) for s in self.rest["look"]["stories"] if not s["given"] and s["times"] > 2]
        self.rest["look"]["stories"] = [s for s in own if s["steps"]]
        for n, c in enumerate(self.controls, 1):
            for place in c.places:
                self.run(c, place)
                self.run(c, c.rest)
            self.tell(f"{n} of {len(self.controls)}: {c.name}, {len(c.places)} place{'s' * (len(c.places) > 1)}")
        return self

    def run(self, control: Control, place: tuple) -> dict:
        """Put the control there and let the board go on until nothing more comes of it. The view begins anew each time: to one who has seen many runs
        a change that comes back in each is nothing new."""
        desk, give = self.desk, control.at(place)
        desk.inside.close()
        desk.inside.look()
        self._on(LOOK_S)
        after, count, t0 = desk.since(0, desk.mode)["seq"], desk.inside.look()["count"], self._t()
        desk.give(give)
        story, ran = None, 0.0
        while ran < LONGEST_S:
            self._on(STRETCH_S)
            ran += STRETCH_S
            got = desk.inside.look(count, desk.inside.starts)
            mine = [s for s in got["stories"] if s["given"]]
            if not mine:
                break
            story, count = mine[-1], got["count"]
        got = {"give": give, "samples": [[round(t - t0, 6), v] for t, v in desk.since(after, desk.mode)["samples"] if v], "story": story}
        self.runs.append(got)
        return got

    def _t(self) -> float:
        return self.desk.circuit.cosim.t if self.desk.mode == CIRCUIT else self._bench.t

    def _on(self, seconds: float):
        """Let the board run so long, while someone looks inside."""
        desk = self.desk
        if desk.mode == LIVE:
            for _ in range(max(1, round(seconds / STRETCH_S))):
                desk.inside._asked = time.monotonic()
                desk.play(STRETCH_S)
            return
        desk.play(seconds)
        while desk.circuit.state != "failed" and (desk.circuit.left > desk.circuit.cosim.slice / 2 or desk.circuit.state == "running"):
            desk.inside._asked = time.monotonic()
            time.sleep(0.001)
        if desk.circuit.state == "failed":
            raise RuntimeError(f"the circuit stopped: {desk.circuit.error}")

    # -- for the page
    def elements(self) -> tuple[list[dict], set]:
        """Those of the bench's elements that the page shows: the board; what has an input that the board's picture hasn't; and what someone there
        sees. And the inputs that can be worked on them."""
        desk, given = self.desk, {a for c in self.controls for a in c.addresses}
        pictured = set(desk.signals[LIVE].whole("board")) if getattr(desk.bench, "picture", None) else set()
        worked = set(pictured)
        out = []
        for e in desk.layout.page():
            k = desk.kinds.get(e["kind"])
            works = {w if isinstance(w, str) else w["to"] for slot, b in k["bind"].items() if b["way"] != "out" for v in [e["bind"].get(slot) or []] for w in (v if isinstance(v, list) else [v])}
            if k["whole"] == "board" and pictured or works & given - pictured or set(k["fits"]) & set(FACES):
                out.append(e)
                worked |= works
        return out, worked

    def told(self) -> dict:
        """All that the page needs."""
        desk = self.desk
        shown, worked = self.elements()
        page = _page_desk(desk)
        kinds = {e["kind"] for e in shown}
        view = desk.inside
        grounds = {p["name"]: view.ground(p["name"]) for p in view.panes()}
        files = {f"schematic/{s['file']}": _text(view.more("schematic", s["file"])[0]) for s in grounds.get("schematic", {}).get("sheets", ())}
        named = {e[2][0] for s in self._stories() for st in s["steps"] for e in st.get("events", ()) if e[2]} | {c[0][1] for s in self._stories() for st in s["steps"] if st.get("code") for c in [st["code"]["chain"]]}
        files.update({f"firmware/{n}": _text(t[0]) for n in sorted(filter(None, named)) if (t := view.more("firmware", n))})
        picture = getattr(desk.bench, "picture", None)
        return {"plan": _page_plan(desk.bench), "mode": desk.mode, "vref": desk.bench.plan["vref"],
                "desk": {"kinds": {k: v for k, v in page["kinds"].items() if k in kinds}, "elements": shown, "joined": page["joined"]},
                "controls": [{"name": c.name, "addresses": c.addresses, "rest": c.rest, "shown": worked.issuperset(c.addresses)} for c in self.controls],
                "rest": self.rest, "runs": self.runs, "panes": view.panes(), "grounds": grounds, "files": files,
                "board": Path(picture["svg"]).read_text(encoding="utf-8") if picture else None}

    def _stories(self):
        return [*(r["story"] for r in self.runs if r["story"]), *self.rest["look"]["stories"]]


# ----------------------------------------------------------------------------- one file
def pack(value) -> dict:
    """{"pieces": [...], "whole": ...}: what comes more than once is kept once, as {"$": its number}. bench_ui/demo/recording.js takes it apart."""
    seen: dict[str, int] = {}

    def count(v):
        if isinstance(v, (dict, list, tuple)):
            for x in v.values() if isinstance(v, dict) else v:
                count(x)
            key = json.dumps(v)
            if len(key) >= UNPACKED:
                seen[key] = seen.get(key, 0) + 1
    pieces, number = [], {}

    def put(v):
        if not isinstance(v, (dict, list, tuple)):
            return v
        key = json.dumps(v)
        if key in number:
            return {"$": number[key]}
        new = {k: put(x) for k, x in v.items()} if isinstance(v, dict) else [put(x) for x in v]
        if seen.get(key, 0) > 1:
            pieces.append(new)
            number[key] = len(pieces) - 1
            return {"$": number[key]}
        return new
    count(value)
    whole = put(value)
    return {"pieces": pieces, "whole": whole}


def _module(text: str) -> str:
    return "data:text/javascript;base64," + base64.b64encode(text.encode("utf-8")).decode()


def _script(text: str) -> str:
    return "<script>\n" + text.replace("</script", "<\\/script") + "\n</script>"


def page(told: dict, note: str = "") -> str:
    """The whole page. Its scripts are the bench's own: the elements and the inside view don't know that they are shown a recording."""
    def text(f: Path) -> str:
        return f.read_text(encoding="utf-8")

    # the inside view's modules ask for one another at the bench's server; here an import map has them, and it knows only names
    modules = {"inside.js": UI / "inside.js", **{f"panes/{p['name']}.js": UI / "panes" / f"{p['name']}.js" for p in told["panes"]}}
    imports = {name: _module(re.sub(r"""(?<=["'`])/(?=inside\.js|panes/)""", "", text(f))) for name, f in modules.items()}
    data = base64.b64encode(gzip.compress(json.dumps(pack(told), separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 9, mtime=0)).decode()
    kinds = sorted({k["draws"] for k in told["desk"]["kinds"].values()})
    fill = {"title": html.escape(told["plan"]["board"]), "note": html.escape(note), "css": text(UI / "inside.css") + text(OWN / "demo.css"),
            "inside": re.search(r"<body>\n(.*?)<script", text(UI / "inside.html"), re.S)[1], "data": data, "imports": json.dumps({"imports": imports}),
            "code": "\n".join(_script(text(f)) for f in [UI / "stage.js", OWN / "recording.js", OWN / "demo.js", *(UI / "elements" / f"{k}.js" for k in kinds)])}
    return re.sub(r"\{\{(\w+)\}\}", lambda m: fill[m[1]], text(OWN / "demo.html"))


def note(told: dict, day: datetime.date) -> str:
    """The page's own word on what it is."""
    where = "with ideal levels at its pins" if told["rest"]["look"]["ideal"] else "in the simulated circuit"
    return f"You see recordings, made on {day.day} {day:%B %Y}: the real firmware on a simulated {told['plan']['mcu_part']} {where}."


def record(schematic: str, elf: str, firmware: str | None = None, pcb: str | None = None, steps: int = STEPS, tell=lambda text: None) -> dict:
    """Recording.told() of a board, worked on its circuit where that can be compiled, else on ideal inputs."""
    bench = make_bench(schematic, elf, firmware, pcb=pcb)
    try:
        if pcb:
            bench.picture = board_picture(pcb, str(bench.dir))
        desk = bench.desk = Desk(bench)
        try:
            desk.switch(CIRCUIT)
            end = time.monotonic() + STARTING_S
            while desk.circuit.state in ("starting", "compiling") and time.monotonic() < end:
                time.sleep(0.05)
            if desk.circuit.state != "paused" or desk.circuit.engine["engine"] != "live":
                tell(f"No compiled circuit ({desk.circuit.error or '; '.join(desk.circuit.engine['why_exact'])}): the runs are on ideal inputs.")
                desk.switch(LIVE)
            else:
                checked = desk.circuit.cosim.live.checked
                if checked:                         # how far it is from ngspice belongs on the page
                    checked.wait()
            return Recording(desk, steps, tell).make().told()
        finally:
            desk.close()
    finally:
        bench.close()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m kicad_mcp.sim.demo", description="One HTML file of a board that anyone can open and work.")
    p.add_argument("board", help="the project's folder or its .kicad_sch")
    p.add_argument("elf", help="the firmware, built with -g for its source lines")
    p.add_argument("--firmware", help="the firmware's pin file; pins.json beside the ELF is found by itself")
    p.add_argument("-o", "--out", help="the file to write; the board's name with .html, unless told")
    p.add_argument("--steps", type=int, default=STEPS, help=f"places of a stick or a knob from its middle to its end ({STEPS})")
    a = p.parse_args(argv)
    schematic, pcb, firmware = find_files(a.board, a.elf, a.firmware, None)
    began = time.monotonic()
    told = record(schematic, a.elf, firmware, pcb, a.steps, lambda text: print(text, flush=True))
    out = Path(a.out or Path(schematic).with_suffix(".html").name)
    out.write_text(page(told, note(told, datetime.date.today())), encoding="utf-8", newline="\n")
    print(f"{out}: {len(told['runs'])} runs, {out.stat().st_size / 1e6:.1f} MB, {time.monotonic() - began:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
