"""The interactive test bench runs a board's firmware live and answers to its inputs the way the
board would: press a button and the firmware sees it, move the thumbstick and it reads the new
voltages, and what it drives (an LED, a PWM-driven motor) shows on the bench.

The board is the run01 gamepad (STM32F072, 12 buttons, a thumbstick, a rumble motor on TIM3 via a
MOSFET, a status LED, USB-C), drawn with these tools; its firmware prints its HID report on USART1
('HID ... x=.. y=.. hat=.. rumble=..% btn=..'), which is how the tests read what the firmware saw.
The ELF is built from tests/testdata/gamepad/firmware by its build.sh.
"""
from __future__ import annotations

import json
import re
import shutil
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp import bench as B
from kicad_mcp.backend_renode import RenodeBackend
from kicad_mcp import bench_web as W

DATA = Path(__file__).resolve().parent / "testdata" / "gamepad"
HID = re.compile(r"HID [0-9A-F ]+ x=(\d+) y=(\d+) hat=(\d+) rumble=(\d+)% btn=(\S+)")


def _copy(work) -> tuple[str, str]:
    """The gamepad board folder and its ELF, copied to the scratch folder (the bench writes nothing
    into the board folder, but a test must not depend on that)."""
    dst = Path(work) / "gamepad"
    shutil.copytree(DATA, dst)
    return str(dst / "board"), str(dst / "firmware" / "gamepad.elf")


def _reports(text: str) -> list[tuple]:
    return [(int(x), int(y), int(h), int(r), b) for x, y, h, r, b in HID.findall(text)]


def _last_report(b: B.Bench) -> tuple:
    reps = _reports(b.uart_text.get("usart1", ""))
    assert reps, b.uart_text
    return reps[-1]


# ---------------------------------------------------------------------------- no Renode needed
def test_decode_pin_reads_stm32_gpio_registers():
    """Mode, pull, level and alternate function of a pin, from both STM32 GPIO register layouts.
    Catches: bit fields off by a pin (2 bits a pin in MODER, 4 in AFR / CRL), output pins read
    from IDR instead of ODR, F1 pull direction (from ODR) inverted."""
    regs = {"MODER": 0b10 << 12 | 0b01 << 16 | 0b11 << 0, "PUPDR": 0b01 << 14 | 0b10 << 4,
            "IDR": 1 << 7, "ODR": 1 << 8, "AFRL": 1 << 24, "AFRH": 0}
    assert B.decode_pin("v2", regs, 6) == {"mode": "af", "pull": None, "level": 0, "af": 1}
    assert B.decode_pin("v2", regs, 7) == {"mode": "in", "pull": "up", "level": 1, "af": None}
    assert B.decode_pin("v2", regs, 8) == {"mode": "out", "pull": None, "level": 1, "af": None}
    assert B.decode_pin("v2", regs, 0)["mode"] == "analog"
    assert B.decode_pin("v2", regs, 2)["pull"] == "down"
    f1 = {"CRL": 0x8 << 4 | 0x3 << 8 | 0xB << 12, "CRH": 0, "IDR": 1 << 1, "ODR": 1 << 1 | 1 << 2}
    assert B.decode_pin("f1", f1, 1) == {"mode": "in", "pull": "up", "level": 1, "af": None}
    assert B.decode_pin("f1", f1, 2)["mode"] == "out" and B.decode_pin("f1", f1, 2)["level"] == 1
    assert B.decode_pin("f1", f1, 3)["mode"] == "af"
    assert B.decode_pin("f1", f1, 0)["mode"] == "analog"


def test_timer_duty_follows_pwm_mode_and_polarity():
    """PWM duty from a timer's registers: CCR/(ARR+1) in PWM mode 1, inverted in mode 2 or with an
    active-low output, none while the counter or the channel is off.
    Catches: duty from the wrong CCMR half (channels 2 and 4), ARR+1 vs ARR, a disabled timer read
    as driving."""
    base = {"CR1": 1, "CCMR1": 6 << 4 | 7 << 12, "CCMR2": 6 << 4, "CCER": 1 | 1 << 4 | 1 << 8 | 1 << 9,
            "PSC": 0, "ARR": 2399, "CCR1": 1440, "CCR2": 600, "CCR3": 1200, "CCR4": 0}
    assert B.timer_duty(base, 0) == 0.6
    assert B.timer_duty(base, 1) == 0.75            # PWM mode 2: 1 - 600/2400
    assert B.timer_duty(base, 2) == 0.5             # active low: 1 - 1200/2400
    assert B.timer_duty(base, 3) is None            # channel 4 not enabled
    assert B.timer_duty(dict(base, CR1=0), 0) is None


def test_bench_page_refuses_cross_origin_and_non_json_posts(work):
    """The page's server listens on 127.0.0.1 only and takes actions only as same-origin JSON, so
    another web page open in the user's browser can't press buttons on their bench.
    Catches: a form post or a cross-site fetch accepted, an unknown action taken silently."""
    class Fake:
        pcb, schematic = None, "x.kicad_sch"
        uart_total, uart_text = {}, {}

        def __init__(self):
            self.done = []

        def press(self, name, pressed):
            self.done.append((name, pressed))

        def state(self):
            return {"t": 0.0, "running": False, "uart_total": {}}
    fake = Fake()
    url = W.serve(fake)
    try:
        assert url.startswith("http://127.0.0.1:")

        def post(body, **headers):
            req = urllib.request.Request(url + "api/act", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", **headers})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.loads(e.read())
        assert post({"do": "press", "name": "SW1"}) == (200, {"ok": True})
        assert post({"do": "press", "name": "SW1"}, Origin="https://evil.example")[0] == 403
        assert post({"do": "press", "name": "SW1"}, **{"Content-Type": "text/plain"})[0] == 415
        assert post({"do": "fly"})[0] == 400
        assert post({"do": "press", "name": "SW1"}, Host="evil.example:80")[0] == 403    # DNS rebinding
        assert fake.done == [("SW1", True)]
        req = urllib.request.Request(url + "api/plan", headers={"Host": "attacker.example"})
        try:
            urllib.request.urlopen(req).close()
            raise AssertionError("served a page asked for under another site's name")
        except urllib.error.HTTPError as e:
            e.close()
            assert e.code == 403
        with urllib.request.urlopen(url) as r:
            assert b"Test bench" in r.read()
            assert r.headers["X-Frame-Options"] == "DENY"
    finally:
        W.stop(fake)


def test_uart_text_since_a_cursor():
    """The page and the bench tool ask for serial output after what they have, and get the new
    cursor from the same read as the text, so nothing comes twice or goes missing.
    Catches: text and count read at different moments, a cursor from the page that is garbage."""
    import threading

    class Fake:
        _ulock = threading.Lock()
        uart_total = {"usart1": 5, "usart2": 0}
        uart_text = {"usart1": "boot\n", "usart2": ""}
    since = B.Bench.uart_since
    assert since(Fake, {"usart1": 3}) == ({"usart1": "t\n"}, {"usart1": 5, "usart2": 0})
    assert since(Fake, {"usart1": 5}) == ({}, {"usart1": 5, "usart2": 0})
    assert since(Fake, {"usart1": 900})[0] == {}
    assert since(Fake, {"usart1": -4})[0] == {"usart1": "boot\n"}
    assert since(Fake, {})[0] == {"usart1": "boot\n"}
    assert W._cursors("usart1:3,usart2:x,bad") == {"usart1": 3}


def test_pull_hook_stays_on_a_port_whose_pins_are_all_held():
    """Each port's read hook puts in the pulls of the pins nobody holds; when the user holds the
    last such pin on a port, the port must get a hook that pulls nothing, not keep its old one
    (which would go on pulling the held pin back up)."""
    class Fake:
        plan = {"gpio_layout": "v2", "digital": [{"pin": "PA7"}], "analog": [],
                "pins": {"PA7": {"port": "gpioPortA", "line": 7, "pull_external": None}}}
    held = set()
    free = RenodeBackend._pull_hooks(Fake, held)["gpioPortA"]
    assert "[7]" in free
    held = {"PA7"}
    hook = RenodeBackend._pull_hooks(Fake, held)["gpioPortA"]
    assert "[7]" not in hook and "for n in []" in hook
    Fake.plan = dict(Fake.plan, gpio_layout=None)
    assert RenodeBackend._pull_hooks(Fake, held) == {}      # registers it can't read: no hooks at all


# ---------------------------------------------------------------------------- with Renode
def test_plan_finds_the_gamepads_inputs_and_outputs(work):
    """The bench reads from the schematic what a user can drive and watch.
    Catches: a button missed, the thumbstick's axes not paired (or its push missed), the rumble
    motor behind its MOSFET not found, the flyback diode taken for a load, the power LED missed,
    what the simulated USB leaves out not said."""
    board, elf = _copy(work)
    sch = str(Path(board) / "gamepad.kicad_sch")
    p = B.plan_bench(sch, str(work), str(Path(elf).with_name("pins.json")), None)
    labels = {b["label"] for b in p["buttons"]}
    assert labels >= {"UP", "DOWN", "LEFT", "RIGHT", "A", "B", "X", "Y", "L", "R", "START", "SELECT"}, labels
    assert all(b["pressed_level"] == "low" for b in p["buttons"])
    assert p["sticks"] == [{"part": "U4", "x": "STICK_X", "y": "STICK_Y", "press": "STICK_SW",
                            "value": p["sticks"][0]["value"]}]
    assert {a["net"]: a["channel"] for a in p["analog"]} == {"STICK_X": 0, "STICK_Y": 1}
    assert [(ld["ref"], ld["kind"], ld["via"], ld["pin"]) for ld in p["loads"]] == [("M1", "motor", "Q1", "PA6")]
    assert [(d["ref"], d["pin"], d["colour"]) for d in p["leds"]] == [("D2", "PB8", "red")]
    assert [d["ref"] for d in p["rail_leds"]] == ["D1"]
    assert "usart1" in p["firmware_uarts"]
    assert any(n.startswith("USB") for n in p["not_simulated"]), p["not_simulated"]


def test_the_board_plan_is_the_same_board_whichever_simulator_asks(work):
    """board_plan on the gamepad, for a made-up simulator that names ports and channels its own way and lacks PB15
    (button Y). Read off the schematic by hand: PA0 / PA1 are the stick, PA7 its push, PA6 drives M1 through Q1.
    Catches: Renode's port names or ADC table used for another simulator, a pin it hasn't got listed as there, an
    ADC channel given where it has no ADC, the pin file's channel not preferred to the chip's own."""
    from kicad_mcp import firmware as FW
    board, elf = _copy(work)
    S = FW._Sch(str(Path(board) / "gamepad.kicad_sch"), None)
    leds, buttons = FW._leds_buttons(S)
    fw = FW.read_firmware(str(Path(elf).with_name("pins.json")))

    def place(pin):
        return None if pin == "PB15" else (f"port{pin[1]}", int(pin[2:]))

    buttons = {r: b for r, b in buttons.items() if b["pin"] != "PB15"}
    p = B.board_plan(S, fw, leds, buttons, place, {"PA0": 7, "PA5": 5}.get, True)
    assert "PB15" not in p["pins"] and (p["pins"]["PB12"]["port"], p["pins"]["PB12"]["line"]) == ("portB", 12)
    assert {b["label"]: (b["pin"], b["path"].split(".")[1]) for b in p["buttons"]}["A"] == ("PB12", "portB")
    assert {b["label"] for b in p["buttons"]} >= {"UP", "DOWN", "X", "SELECT"}
    assert {a["net"]: a["channel"] for a in p["analog"]} == {"STICK_X": 0, "STICK_Y": 1}, "the pin file says IN0"
    assert [(s["part"], s["x"], s["y"], s["press"]) for s in p["sticks"]] == [("U4", "STICK_X", "STICK_Y", "STICK_SW")]
    assert [(ld["ref"], ld["via"], ld["pin"]) for ld in p["loads"]] == [("M1", "Q1", "PA6")]
    assert p["pins"]["PA6"]["timer"] == ("timer3", 0) and p["pins"]["PA11"]["usb"] and not p["pins"]["PA6"]["usb"]
    no_file = B.board_plan(S, {"pins": {}}, leds, buttons, place, {"PA0": 7, "PA5": 5}.get, True)
    assert {a["net"]: a["channel"] for a in no_file["analog"]} == {"STICK_X": 7}, "a button's pin is no input voltage"
    none = B.board_plan(S, fw, leds, buttons, place, lambda pin: 3, False)
    assert none["analog"] == [] == none["sticks"] and all(d["adc_channel"] is None for d in none["pins"].values())


def test_gamepad_answers_buttons_stick_and_drives_the_motor(work):
    """The firmware running on the bench sees what the user does and drives what it should.
    Catches: the stick's push read as held at boot (Renode applies no pull-ups: the bench must),
    a press not reaching the pin, ADC voltages on the wrong channel, the motor's PWM duty not read
    back from TIM3 through PA6's alternate function, inputs lost on a restart, a USB host that never
    configures the board (its LED then blinks)."""
    board, elf = _copy(work)
    b = B.Bench(str(Path(board) / "gamepad.kicad_sch"), elf, None, str(Path(board) / "gamepad.kicad_pcb"),
                None, B.DEFAULT_MIPS, str(Path(work) / "bench"))
    try:
        b.run(1.7)                     # not configured, the LED would blink: on from 1.5 to 2 s
        x, y, hat, rumble, btn = _last_report(b)
        assert "GAMEPAD fw" in b.uart_text["usart1"]
        assert btn == "-" and rumble == 0, (x, y, hat, rumble, btn)      # nothing pressed at boot
        assert abs(x - 2048) <= 8 and abs(y - 2048) <= 8                 # stick in the middle
        usb = b.state()["usb"]
        assert usb["configured"] and usb["interfaces"] == ["HID"] and usb["errors"] == [], usb
        assert usb["report"]["fields"]["X"] == x >> 4 and b.errors == [], (usb["report"], b.errors)
        assert b.state()["leds"]["D2"]["on"] is False
        assert b.state()["leds"]["D1"] == {"on": True, "colour": "green", "pin": None, "rail": True}

        b.press("A")
        b.set("STICK_X", 3.3)
        b.set("STICK_Y", 0.825)
        b.run(0.6)
        x, y, _, _, btn = _last_report(b)
        assert btn == "A" and x == 4095 and abs(y - 1024) <= 8, (x, y, btn)
        assert b.state()["leds"]["D2"]["on"] is True                     # lit while a button is held
        b.press("A", False)

        b.press("STICK_SW")
        b.run(0.6)
        assert _last_report(b)[4] == "STICK"
        u4 = b.state()["buttons"]["U4"]                                  # the stick's push is a button on PA7
        assert u4["pressed"] is True and u4["pin"] == "PA7" and u4["level"] in (0, False, "low"), u4
        b.press("STICK_SW", False)

        b.press("START")
        b.press("SELECT")
        s = b.run(0.6)
        assert _last_report(b)[3] == 60
        assert s["pins"]["PA6"]["duty"] == 0.6 and s["pins"]["PA6"]["timer"] == "timer3 ch1", s["pins"]["PA6"]
        assert s["loads"]["M1"]["drive"] == 0.6
        assert b.errors == []

        before = b.uart_total["usart1"]
        b.restart()                     # power-cycle with START and SELECT still held
        b.run(1.2)
        after = b.uart_text["usart1"].split("--- board restarted ---")
        assert len(after) == 2 and after[1].count("GAMEPAD fw") == 1, after[-1][:300]
        assert b.uart_total["usart1"] > before                       # counts go on: cursors stay valid
        assert _last_report(b)[3:] == (60, "SELECT+START")
    finally:
        b.close()


def test_bench_page_shows_the_board_and_takes_presses(work):
    """bench_open serves a page with the board drawn from its PCB and the parts' places on it, and
    a press from the page reaches the firmware.
    Catches: the board picture or part positions missing, the page's state not following the board."""
    board, elf = _copy(work)
    r = B.bench_open(board, elf, run=False, open_browser=False)
    try:
        url = r["url"]
        assert r["controls"]["sticks"] == ["U4: x=STICK_X y=STICK_Y press=STICK_SW"], r["controls"]
        with urllib.request.urlopen(url + "api/plan") as f:
            plan = json.load(f)
        pic = plan["picture"]
        assert 150 < pic["width"] < 170 and 60 < pic["height"] < 72, pic          # 160 x 66 mm board
        with urllib.request.urlopen(url + "board.svg") as f:
            svg = f.read().decode()
        assert svg.startswith("<svg")
        # the parts' places line up with the drawing: a small part's pads are within a mm of its centre
        cu = svg[svg.index('id="F_Cu"'):svg.index('id="F_Mask"')]
        pts = [(float(x), float(y)) for x, y in re.findall(r"(\d+\.\d+),(\d+\.\d+)", cu)]
        for ref in ("D1", "D2", "R5", "C14"):
            q = pic["parts"][ref]
            near = min((x - q["cx"]) ** 2 + (y - q["cy"]) ** 2 for x, y in pts) ** 0.5
            assert near < 1.2, (ref, q, near)

        def act(body):
            req = urllib.request.Request(url + "api/act", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req) as f:
                return json.load(f)
        assert act({"do": "press", "name": "SW5"}) == {"ok": True}
        assert act({"do": "step", "seconds": 1.2}) == {"ok": True}
        with urllib.request.urlopen(url + "api/state?since=") as f:
            s = json.load(f)
        assert s["buttons"]["SW5"]["pressed"] is True and s["t"] >= 1.2
        assert _reports(s["uart"]["usart1"])[-1][4] == "A", s["uart"]
        out = B.bench(r["id"], release=["SW5"], run_s=0.6)
        assert _reports(out["uart"]["usart1"])[-1][4] == "-"
    finally:
        B.bench_close(r["id"])


def test_a_log_line_does_not_hide_the_prompt():
    """Renode logs from another thread, also into the middle of its prompt. Catches: a logged error leaving the
    bench waiting out its time limit, the error itself being lost, and a look-alike ending a command early."""
    import threading
    from kicad_mcp.bench import Renode, RenodeError
    log = b"[04:27:34.0956] [ERROR] usb: not simulated\r\n"

    def read(raw):
        r = object.__new__(Renode)
        r._buf, r._eof, r._got, r.logged = raw, False, threading.Condition(), []
        return r._read_prompt(0.05), r.logged
    for raw in (b"0x10\r\n(usb) ", log + b"0x10\r\n(usb) ", b"0x10\r\n(usb) " + log, b"0x10\r\n(" + log + b"usb) "):
        out, logged = read(raw)
        assert out.strip() == "0x10" and logged == ["usb: not simulated"] * raw.count(b"ERROR"), raw
    with pytest.raises(RenodeError):
        read(b"\n(usb) sysbus Read\r\n0x10\r\n")
