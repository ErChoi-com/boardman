"""The first arrangement of a bench page: what the board has and what its program does, each given the kind of element
that suits it best (the points in a kind's `fits`), the controls in the order they lie on the board. bench_flow places them.

things() lists them, each with a role: a stick, a group of buttons that sit together on the board, a servo, what the
firmware prints. An element's slots are named by the role, so a new kind that fits a role takes over by its points alone.
"""
from __future__ import annotations

import math
import re

from .bench_elements import Kinds
from .bench_flow import HALF, page
from .bench_signals import Signals, pretty

DEBUG_NET = re.compile(r"(?:^|[/_])(SWDIO|SWCLK|SWO|TCK|TMS|TDI|TDO|N?RST|RESET|N?JRST|BOOT\d?)$", re.I)
CHIP_RESET = re.compile(r"N?_?(RST|RESET)", re.I)      # held as it should be when nothing drives it
SERVO = re.compile(r"SERVO|(?:^|[_\W])ESC(?:$|[_\W\d])", re.I)
SERVO_HZ = (30, 400)                    # what servos and motor controllers are driven at
PADS = (("UP", "DOWN", "LEFT", "RIGHT"), ("A", "B", "X", "Y"))     # buttons that belong together by their names
NEAR_MM = 26.0                          # buttons closer than this to one another are one group
MOST_IN_READOUT, MOST_IN_LAMPS, MOST_SENSOR_VALUES = 8, 16, 6
MOST_SWITCHES = 3                       # more inputs than this are one element
MOST_LIGHTS = 6                         # more lights than this are one element
SAME_HEIGHT = .15                       # of the board's height: controls no further apart than this lie side by side
BUS = re.compile(r"I2C|SPI|TWI|USART|UART|USB|CAN|SDIO|SAI|I2S|QUADSPI|OCTOSPI|ETH", re.I)
LED_COLOURS = {"red": "#ff3b30", "green": "#2fbf4f", "blue": "#2f7bff", "yellow": "#ffd60a", "orange": "#ff9f0a", "white": "#f4f4f0", "amber": "#ffb000",
               "pink": "#ff6fb5", "purple": "#b36bff", "cyan": "#30d5e8"}


def _groups(places: dict) -> list[list[str]]:
    """Names that sit near one another, as groups: each within NEAR_MM of some other of its group."""
    left, out = list(places), []
    while left:
        group, todo = [], [left.pop(0)]
        while todo:
            a = todo.pop()
            group.append(a)
            near = [b for b in left if math.dist(places[a], places[b]) <= NEAR_MM]
            left = [b for b in left if b not in near]
            todo += near
        out.append(group)
    return out


def _cells(places: dict) -> dict:
    """The names on a small grid that keeps how they lie to one another: a D-pad stays a cross."""
    def lines(axis: int) -> dict:
        order, out, n, last = sorted(places, key=lambda k: places[k][axis]), {}, -1, None
        for k in order:
            if last is None or places[k][axis] - last > 3.0:        # mm: closer than this is the same row
                n, last = n + 1, places[k][axis]
            out[k] = n
        return out
    x, y = lines(0), lines(1)
    if len({(x[k], y[k]) for k in places}) < len(places):
        return {k: [i % 4, i // 4] for i, k in enumerate(places)}
    return {k: [x[k], y[k]] for k in places}


def _spread(places: dict) -> dict:
    """Names in one row, left to right, with gaps where the board has them: L and R stay at the shoulders."""
    order = sorted(places, key=lambda k: places[k][0])
    first, wide = places[order[0]][0], (places[order[-1]][0] - places[order[0]][0]) or 1
    out, last, cells = {}, -1, min(2 * len(order), 8)
    for n, k in enumerate(order):
        last = min(max(last + 1, round((places[k][0] - first) / wide * (cells - 1))), cells - len(order) + n)
        out[k] = [last, 0]
    return out


def _light(net: str) -> str:
    """LED_STATUS -> Status light."""
    name = pretty(re.sub(r"(?:^|(?<=[/_\W]))LED(?=$|[_\W\d])[_\W]*", "", net, flags=re.I).strip("_/ ") or "")
    return f"{name} light".strip().capitalize() if not name.isdigit() else f"Light {name}"


def _buttons(s: Signals, picture: dict | None) -> list[dict]:
    p, out = s.plan, []
    taken = {b["id"] for b in p["buttons"] for st in p["sticks"] if b["ref"] == st["part"]} | set(s.encoders_pushes())
    names = {b["id"]: b for b in p["buttons"] if b["id"] not in taken}
    at = {i: (picture["parts"][b["ref"]]["cx"], picture["parts"][b["ref"]]["cy"]) for i, b in names.items() if picture and b["ref"] in picture["parts"]}
    known = {x: i for i, b in names.items() for x in (str(b["label"]).upper(), pretty(b["net"] or "").upper())}
    groups = [[known[x] for x in pad] for pad in PADS if set(pad) <= set(known)]
    rest = [i for i in names if not any(i in g for g in groups)]
    groups += (_groups({i: at[i] for i in rest if i in at}) + [[i] for i in rest if i not in at]) if at else [rest] if rest else []
    loose = [g[0] for g in groups if len(g) == 1 and g[0] in at]
    row = loose if 2 <= len(loose) <= 8 else []           # single buttons all over the board make one row of keys
    groups = [g for g in groups if g[0] not in row or len(g) > 1] + ([row] if row else [])
    for g in groups:
        label = {i: str(names[i]["label"] or "").strip() if 0 < len(str(names[i]["label"] or "").strip()) <= 8 and "SW" not in str(names[i]["label"]).upper() else pretty(names[i]["net"] or i) for i in g}
        if len(g) == 1:
            out.append({"role": "button", "title": label[g[0]], "bind": {"press": f"button:{g[0]}"}, "parts": [names[g[0]]["ref"]]})
            continue
        cells = _spread({i: at[i] for i in g}) if g is row else _cells({i: at[i] for i in g}) if at else {i: [n % 4, n // 4] for n, i in enumerate(g)}
        w, h = (max(c[a] for c in cells.values()) + 1 for a in (0, 1))
        out.append({"role": "buttons", "title": "D-pad" if {x.upper() for x in label.values()} == set(PADS[0]) else " ".join(sorted(label.values())) if len(g) > 1 and all(len(x) == 1 for x in label.values()) else "Buttons",
                    "bind": {"keys": [{"to": f"button:{i}", "label": label[i], "at": cells[i]} for i in g]}, "parts": [names[i]["ref"] for i in g],
                    "size": [min(HALF, max(3, math.ceil(1.5 * w))), math.ceil(h + .9)]})
    return out


def things(s: Signals, picture: dict | None = None) -> list[dict]:
    """What is worth an element: [{role, title, bind, props?, size?, part?, spare?}], the most telling first.
    spare: it says what another one says already, so it is offered under Add but not put on the page."""
    p, state = s.plan, s.bench.last
    pins, out, used = state.get("pins", {}), [], set()

    def add(role: str, title: str, bind: dict, **more):
        out.append({"role": role, "title": title, "bind": bind, **more})
    if picture:
        add("board", "Board", {}, size=[HALF, min(max(4, round(HALF * 55 * picture["height"] / picture["width"] / 44)), 12)])
    for d in p.get("screens", []):
        add("screen", d["value"] or d["ref"], {"screen": f"screen:{d['ref']}"}, part=d["ref"])
    # what one works it with
    x = {st["part"]: picture["parts"][st["part"]]["cx"] for st in p["sticks"] if picture and st["part"] in picture["parts"]}
    sides = dict(zip(sorted(x, key=x.get), ("Left stick", "Right stick"))) if len(x) == len(p["sticks"]) == 2 else {}
    for st in p["sticks"]:
        push = next((f"button:{b['id']}" for b in p["buttons"] if b["ref"] == st["part"]), None)
        name = pretty(re.sub(r"[_\-]?(X|HOR\w*|VRX)$", "", st["x"], flags=re.I)) or st["part"]
        if re.fullmatch(r"(?:Thumb|Joy)?\s*stick\s*\d*", name, re.I):
            name = sides.get(st["part"], name)
        add("stick", name, {"x": f"input:{st['x']}", "y": f"input:{st['y']}", **({"press": push} if push else {})}, part=st["part"])
        used |= {st["x"], st["y"]}
    for e in s.encoders():
        add("encoder", e["title"], {"turn": f"turn:{e['id']}", **({"press": f"button:{e['press']}"} if e["press"] else {})}, part=e["id"])
    out += _buttons(s, picture)
    for ref, d in s.bench.parts().items():
        values = [v for v in d["values"] if d["chip"] or s.describe(f"part:{ref}/{v}")["unit"]] or list(d["values"])
        if d["chip"]:
            values = [v for v in values if not any(v in (e.get("a"), e.get("b")) and e["part"] == ref for e in s.encoders())]
            for v in values[:MOST_IN_LAMPS]:
                add("level", f"{ref} {v}", {"level": f"part:{ref}/{v}"}, part=ref, spare=bool(CHIP_RESET.match(v)))
        elif values:
            add("sensor", f"{s.describe(f'part:{ref}/{values[0]}')['title'].removeprefix(ref).strip()} ({d['value'] or ref})" if len(values) == 1 else d["value"] or ref, {"values": [f"part:{ref}/{v}" for v in values[:MOST_SENSOR_VALUES]]}, part=ref, size=[5, 2 + 2 * min(len(values), 4)])
    for a in p["analog"]:
        if a["net"] in used or pins.get(a["pin"], {}).get("mode") == "out" or s.on_simulated(a["pin"]):
            continue
        role = next((r for r, what in (("thermistor", "THERMISTOR"), ("light", "PHOTO"), ("pot", "POTENTIOMETER")) if what in s.part_kind(a["part"])), "analog")
        add(role, pretty(a["net"]), {"value": f"input:{a['net']}"}, part=a["part"])
    levels, listed = [], any(q.get("function") for q in p["pins"].values())
    for d in p["digital"]:
        q = p["pins"][d["pin"]]
        if q["usb"] or DEBUG_NET.search(d["net"]) or BUS.search(q["function"] or "") or pins.get(d["pin"], {}).get("mode") != "in" or s.on_simulated(d["pin"]):
            continue
        if listed and not q["function"] and pins[d["pin"]].get("pull") != "up":
            continue                        # an input only because nothing set it up: every pin is one after a reset
        if re.search(r"PIR|MOTION", d["net"], re.I):
            add("motion", pretty(d["net"]), {"level": f"pin:{d['pin']}"}, part=(d["parts"] or [None])[0])
        else:
            levels.append(d)
    levels.sort(key=lambda d: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", d["net"].rsplit("/", 1)[-1])])
    if len(levels) > MOST_SWITCHES:         # many of them are one row of keys that stay down
        for k in range(0, len(levels), MOST_IN_LAMPS):
            some = levels[k:k + MOST_IN_LAMPS]
            add("inputs", "Input pins", {"keys": [{"to": f"pin:{d['pin']}", "label": pretty(d["net"])[:12], "at": [i % 8, i // 8]} for i, d in enumerate(some)]}, props={"latch": True},
                size=[min(HALF, max(3, math.ceil(1.5 * min(len(some), 8)))), 1 + math.ceil(len(some) / 8)])
    else:
        for d in levels:
            add("level", pretty(d["net"]), {"level": f"pin:{d['pin']}"}, part=(d["parts"] or [None])[0])
    # what it does
    colours: dict = {}
    lights = []
    for d in p["leds"]:
        m = re.fullmatch(r"(.*?)[_\-]?(R|G|B|RED|GREEN|BLUE)", p["pins"][d["pin"]]["net"], re.I)
        colours.setdefault((m[1].upper() if m else d["id"]), {})[m[2][0].lower() if m else ""] = d
    for name, by in colours.items():
        if set(by) >= {"r", "g", "b"}:
            add("rgb", pretty(name) or "RGB light", {k: f"led:{by[c]['id']}" for k, c in (("red", "r"), ("green", "g"), ("blue", "b"))})
            continue
        for d in by.values():
            lights.append((_light(p["pins"][d["pin"]]["net"]), f"led:{d['id']}", LED_COLOURS.get(d["colour"], "#ff3b30"), d["ref"]))
    if len(lights) > MOST_LIGHTS:
        add("levels", "Lights", {"levels": [{"to": to, "label": name.removesuffix(" light"), "colour": c} for name, to, c, _ in lights[:MOST_IN_LAMPS]]}, size=[6, 1 + math.ceil(min(len(lights), MOST_IN_LAMPS) / 3)])
    else:
        for name, to, c, ref in lights:
            add("led", name, {"light": to}, props={"colour": c}, part=ref)
    driven = set()
    for d in p["loads"]:
        driven.add(d["pin"])
        role = d["kind"] if d["kind"] in ("motor", "buzzer", "relay") else "led" if d["kind"] == "led" else "buzzer" if d["kind"] == "speaker" else "load"
        bind = {"light": f"load:{d['ref']}"} if role in ("led", "relay") else {"value": f"load:{d['ref']}"} if role == "load" else {"drive": f"load:{d['ref']}", **({"tone": f"hz:{d['pin']}"} if role == "buzzer" else {}), **({"current": f"amps:{d['ref']}"} if role == "motor" else {})}
        add(role, d["value"] or d["ref"], bind, part=d["ref"])
    lamps = []
    for pin, q in p["pins"].items():
        now = pins.get(pin, {})
        if pin in driven or q["led"] or q["button"] or q["usb"] or DEBUG_NET.search(q["net"]) or BUS.search(q["function"] or "") or s.on_simulated(pin):
            continue
        name = " ".join([q["net"], *(s.part_kind(r) for r in q["parts"])])
        hz = now.get("hz") or (s.bench.pwm_hz(now.get("timer")) if now.get("duty") is not None else None)
        if now.get("duty") is not None and SERVO.search(name) and (hz is None or SERVO_HZ[0] <= hz <= SERVO_HZ[1]):
            add("servo", pretty(q["net"]), {"pulse": f"pulse:{pin}"})
        elif re.search(r"BUZ|BEEP|PIEZO|SPEAKER", name, re.I) and now.get("mode") in ("out", "af"):
            add("buzzer", pretty(q["net"]), {"tone": f"hz:{pin}", "drive": f"duty:{pin}"})
        elif now.get("duty") is not None:
            add("pwm", pretty(q["net"]), {"value": f"duty:{pin}"})
        elif now.get("mode") == "out":
            lamps.append({"to": f"pin:{pin}", "label": q["net"].rsplit("/", 1)[-1][:12]})
    lamps.sort(key=lambda w: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", w["label"])])
    if lamps:
        add("levels", "Output pins", {"levels": lamps[:MOST_IN_LAMPS]}, size=[6, 1 + math.ceil(min(len(lamps), MOST_IN_LAMPS) / 3)])
    numbers = list(s.printed.values)[:MOST_IN_READOUT]
    if numbers:
        add("numbers", "Printed values", {"values": [f"print:{n}" for n in numbers]}, size=printed_size(len(numbers)))
        add("curves", "Printed values over time", {"values": [f"print:{n}" for n in numbers[:4]]}, spare=True)
    said = [u for u in (p["firmware_uarts"] or p["uarts"]) if u != p["usb"]]
    said = [u for u in said if s.bench.uart_total.get(u)] or (said[:1] if p["firmware_uarts"] else [])
    for u in said[:2]:
        add("serial", f"Serial text ({u.upper()})" if len(said) > 1 else "Serial text", {"text": f"text:{u}"})
    if p["usb"]:
        add("usb", "USB, seen by the computer", {})
    rails = [n for n in s.nets() if re.fullmatch(r"\+?\d+V\d*|VBUS|VCC|VDD|\+?BATT?|VMOT\w*|VSYS", n, re.I)][:4]
    if s.can_circuit:
        add("rails", "Circuit voltages", {"values": [f"volts:{n}" for n in rails]})
        add("supply", "Supply voltage", {"value": "supply"})
    add("pins", "All pins", {})
    add("happened", "What happened", {})
    return out


def printed_size(n: int) -> list[int]:
    return [6, math.ceil(1 + n * .65)]


def _by_board(controls: list[dict], picture: dict | None) -> list[dict]:
    """The controls as they lie on the board: from the top down, those of one height left to right; the rest after them."""
    def middle(t: dict):
        at = [picture["parts"][r] for r in t.get("parts") or [t.get("part")] if r in picture["parts"]] if picture else []
        return (sum(p["cx"] for p in at) / len(at), sum(p["cy"] for p in at) / len(at)) if at else None
    placed = sorted(((middle(t), n) for n, t in enumerate(controls) if middle(t)), key=lambda m: m[0][1])
    lines, last = [], None
    for (x, y), n in placed:
        if last is None or y - last > SAME_HEIGHT * picture["height"]:
            lines.append([])
            last = y
        lines[-1].append((x, n))
        controls[n]["x"] = x
    order = [(n, level) for level, line in enumerate(lines) for _, n in sorted(line)]
    return [{**controls[n], "level": level} for n, level in order] + [t for n, t in enumerate(controls) if n not in dict(order)]


def suggest(s: Signals, kinds: Kinds, picture: dict | None = None, spare: bool = False) -> list[dict]:
    """The elements to start with, placed by bench_flow.page. spare: with those that say what another one says already."""
    controls, shows, circuit_only, board, strip = [], [], [], [], []
    for t in things(s, picture):
        kind = kinds.best(t["role"])
        if kind is None or t.get("spare") and not spare:
            continue
        k = kinds.get(kind)
        bind = {slot: v for slot, v in t["bind"].items() if slot in k["bind"]}
        if any(not b["optional"] and slot not in bind for slot, b in k["bind"].items()):
            continue
        w, h = (max(a, b) for a, b in zip(t.get("size") or k["size"], k["least"]))
        e = {"kind": kind, "title": t["title"][:80], "bind": bind, "props": t.get("props") or {}}
        item = {"e": e, "w": w, "h": h, "least": k["least"][0], "least_h": k["least"][1], "alone": kind == "board", "parts": t.get("parts") or [t.get("part")],
                "grows": k["grows"]}
        if k["dock"]:
            strip.append({**e, "dock": True, "size": [w, h]})
            continue
        works_it = any(b["way"] == "in" and slot in bind for slot, b in k["bind"].items())
        (board if kind == "board" else circuit_only if t["role"] in ("rails", "supply") else controls if works_it else shows).append(item)
    out = [{**e, "at": at} for e, at in page(board + _by_board(controls, picture), shows, [circuit_only])]
    end = max((e["at"][1] + e["at"][3] for e in out), default=0)
    for e in sorted(strip, key=lambda e: e["kind"] != kinds.best("happened")):        # what happened is the first tab
        w, h = e.pop("size")
        out.append({**e, "at": [0, end, w, h]})
        end += h
    return out
