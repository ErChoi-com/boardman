#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Random play over the gamepad's real Bluetooth code: its main.c and ble.c with Zephyr's whole Bluetooth part run on BabbleSim's simulated nRF52 chip,
beside two simulated hosts, far faster than real time. Hands press, hold, switch it off and on and plug the cable; the hosts come, go, vanish, forget,
pair, rumble, all in any order. Then these must hold, whatever came:

  alive      the program never stands still: its watchdog never has to bite, and simulated time goes on
  neutral    half a second after the last finger has left, no host sees anything pressed
  arrives    a button pressed for 80 ms or more reaches the host that listens
  quiet      every rumble ends when it should, and at once when the host is gone
  private    nobody pairs unless the gamepad knows no host or HOME + START has asked for a new one
  faithful   a host it is paired with gets its link back by itself
  reachable  after all that: HOME + START pairs a new host, every button arrives, it finds its way back after a break and after a sleep

    ./build.sh FOLDER                          # once, needs Zephyr with BabbleSim, see there
    ./air.py FOLDER                            # 40 rounds, from seed 1
    ./air.py FOLDER --seed 7 --rounds 1 -v     # one round again, as it was
    ./air.py FOLDER --seed 7 --shorten         # which of its actions does a failure need?
    ./air.py FOLDER --hosts phone old          # other kinds of hosts
"""
import argparse
import concurrent.futures
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BUTTONS = "A B X Y L R SELECT START HOME LS RS UP DOWN LEFT RIGHT".split()
HOSTS = {"h1": "host", "h2": "host"}
QUIET = 2200            # ms: a rumble without a length of its own ends then


# ---------------------------------------------------------------- what may happen: each gives (length in ms, [(ms, who, what)])
def tap(r, b, ms, at=0):
    bounce = [(at + x, "pad", f"{'+-'[i % 2]} {b}") for i, x in enumerate(sorted(r.sample(range(1, 5), 2 * r.randint(0, 1))), 1)]
    return [(at, "pad", f"+ {b}"), *bounce, (at + ms, "pad", f"- {b}")]


def hands(r):
    what = r.choices(["tap", "taps", "chord", "stick", "pull", "pair", "keys", "off", "on", "cable", "cell", "rest", "sleep", "mode"],
                     [8, 8, 4, 3, 3, 4, 2, 3, 5, 2, 1, 3, .4, 2])[0]
    some = [b for b in BUTTONS if b != "HOME"]
    if what == "tap":
        ms = r.choice([6, 15, 40, 90, 200, 900])
        return ms + 30, tap(r, r.choice(some), ms)
    if what == "taps":
        b, n, ms = r.choice(some), r.randint(3, 12), r.choice([20, 45, 100])
        return 2 * n * ms, [x for i in range(n) for x in tap(r, b, ms, 2 * i * ms)]
    if what == "chord":
        bs = r.sample(some, r.randint(2, 5))
        return 700, [x for b in bs for x in tap(r, b, r.randint(100, 500), r.randint(0, 150))]
    if what == "stick":
        s = r.randint(0, 1)
        return 600, [(0, "pad", f"stick {s} {r.uniform(-1, 1):.2f} {r.uniform(-1, 1):.2f}"), (r.randint(50, 500), "pad", f"stick {s} 0 0")]
    if what == "pull":
        s = r.randint(0, 1)
        return 600, [(0, "pad", f"pull {s} {r.uniform(.2, 1):.2f}"), (r.randint(50, 500), "pad", f"pull {s} 0")]
    if what in ("pair", "keys"):
        b, ms = "START" if what == "pair" else "SELECT", r.choice([1000, 2900, 3100, 3300, 4000])
        late, early = r.randint(0, 200), r.randint(0, 200)
        out = [(0, "pad", "+ HOME"), (late, "pad", f"+ {b}"), (late + ms, "pad", f"- {b}"), (late + ms + early, "pad", "- HOME")]
        end = late + ms + early + 100
        if what == "keys" and ms > 3000:
            for _ in range(r.randint(1, 4)):
                ms = r.choice([100, 200, 1000])
                out += tap(r, r.choice(some), ms, end + 50)
                end += ms + 200
            out += tap(r, "HOME", 100, end + 50)
            end += 200
        return end, out
    if what == "off":
        ms = r.choice([500, 2900, 3200, 3500, 5000])
        return ms + 200, tap(r, "HOME", ms)
    if what == "on":
        return 600, tap(r, "HOME", r.choice([30, 100, 400]))
    if what == "mode":          # only means something while it is off: off first, then on with a button held
        b = r.choice(["A", "B", "SELECT", "DOWN"])
        return 5500, tap(r, "HOME", 3300) + [(4300, "pad", f"+ {b}")] + tap(r, "HOME", 300, 4320) + [(5300, "pad", f"- {b}")]
    if what == "cable":
        ms = r.choice([100, 1000, 6000])
        return ms + 100, [(0, "pad", f"cable {r.randint(1, 2)}"), (ms, "pad", "cable 0")]
    if what == "cell":
        ms = r.choice([800, 1500, 5000])
        return ms + 100, [(0, "pad", f"cell {r.choice([3100, 3300, 3500])}"), (ms, "pad", "cell 3900")]
    return r.randint(200, 6000) if what == "rest" else r.randint(200000, 330000), []


def a_host(r, h):
    what = r.choices(["on", "off", "blink", "new", "known", "gone", "back", "forget", "rumble", "deaf", "slow", "fast", "rest"],
                     [6, 2, 3, 6, 1, 2, 4, 1, 8, 1, 1, 1, 4])[0]
    if what == "blink":
        ms = r.choice([10, 100, 400, 1500])
        return ms + 50, [(0, h, "off"), (ms, h, "on")]
    if what == "gone":          # shorter than a link endures, or longer
        ms = r.choice([10, 40, 300, 2000, 8000])
        return ms + 50, [(0, h, "gone"), (ms, h, "back")]
    if what == "new":
        return 500, [(0, h, "new"), (1, h, "on")]
    if what == "deaf":
        ms = r.choice([200, 1500])
        return ms + 50, [(0, h, "deaf"), (ms, h, "listen")]
    if what == "rumble":
        return r.choice([20, 300, 1500]), [(0, h, f"rumble {r.choice([0, 30, 100])} {r.choice([0, 30, 100])} {r.choice([0, 1, 20, 255])} {r.choice([0, 0, 3])}")]
    return r.randint(50, 4000), [] if what == "rest" else [(0, h, what)]


def a_round(seed, seconds):
    """Three tracks, each a list of (pause before, length, lines): the hands, and two hosts."""
    r = random.Random(seed)
    first = r.choice([[], [], ["B"], ["A"], ["DOWN"], ["SELECT"]])
    start = [(5, "pad", f"+ {b}") for b in first] + [(10, "pad", "+ HOME"), (r.choice([60, 300, 1500]), "pad", "- HOME")] + [(1600, "pad", f"- {b}") for b in first]
    tracks = [[(0, 1700, start)], [(0, 100, [(0, "h1", "new"), (5, "h1", "on")])], []]
    for k, one in enumerate((hands, lambda r: a_host(r, "h1"), lambda r: a_host(r, "h2"))):
        t = sum(p + n for p, n, _ in tracks[k])
        while t < seconds * 1000:
            pause = r.choice([0, 20, 100, 500, 2000])
            n, lines = one(r)
            tracks[k].append((pause, n, lines))
            t += pause + n
    return tracks


def lines_of(tracks):
    out = []
    for track in tracks:
        t = 0
        for pause, n, lines in track:
            t += pause
            out += [(t + at, who, what) for at, who, what in lines]
            t += n
    return sorted(out, key=lambda x: x[0]), max([x[0] for x in out] or [0]) + 500


def afterwards(t):
    """Everything let go, then: a new host while the old one stays near, every button, a break, a sleep. Gives the lines, when all ends, and what must be true when."""
    out = [(t, "pad", f"- {b}") for b in BUTTONS] + [(t, "pad", x) for x in ("stick 0 0 0", "stick 1 0 0", "pull 0 0", "pull 1 0", "cable 0", "cell 3900")]
    out += [(t, "h2", "known"), (t, "h2", "back"), (t, "h2", "on"), (t + 29000, "h2", "off"), (t, "h1", "back"), (t + 1000, "h1", "off")]
    out += [(t + 1500, "pad", "+ HOME"), (t + 1600, "pad", "- HOME")]           # on, if it was off; and out of changing its buttons
    out += [(t + 5000, "pad", "+ HOME"), (t + 5010, "pad", "+ START"), (t + 8300, "pad", "- START"), (t + 8310, "pad", "- HOME")]
    out += [(t + 9000, "h1", x) for x in ("forget", "new", "on")]
    must = [(t + 29000, "h1", "a new host pairs within 20 s")]
    for i, b in enumerate(x for x in BUTTONS if x != "HOME"):
        out += [(t + 30000 + 300 * i, "pad", f"+ {b}"), (t + 30110 + 300 * i, "pad", f"- {b}")]
    out += [(t + 35000, "h1", "rumble 50 50 255 0"), (t + 36000, "h1", "known"), (t + 36000, "h1", "off"), (t + 39000, "h1", "on")]
    must.append((t + 54000, "h1", "it is back within 15 s of a break"))
    out += [(t + 55000, "pad", "+ HOME"), (t + 58400, "pad", "- HOME"), (t + 61000, "pad", "+ HOME"), (t + 61200, "pad", "- HOME")]
    must.append((t + 78000, "h1", "it is back within 15 s of switching on"))
    out += [(t + 78500, "pad", "+ A"), (t + 78700, "pad", "- A")]
    return out, t + 80000, must


# ---------------------------------------------------------------- running it
def simulate(folder, work, scripts, away, ms, seed, wall):
    """The three programs and the air between them, from switching on. Gives their lines, (ms, who, text), and whether time stood still."""
    env = {**os.environ, "LD_LIBRARY_PATH": str(Path(os.environ["BSIM_OUT_PATH"]) / "lib")}
    name, procs, froze = f"air{os.getpid()}_{work.name}", [], False
    try:
        for d, who in enumerate(("pad", "h1", "h2")):
            (work / f"{who}.txt").write_text("".join(f"{t} {x}\n" for t, x in scripts[who]))
            # real encryption, or every phone that changes its address would pass for every other one
            exe = folder / ("pad" if who == "pad" else HOSTS[who]) / "zephyr/zephyr.exe"
            procs.append(subprocess.Popen([exe, f"-s={name}", f"-d={d}", f"-rs={seed * 3 + d + 1}", f"-script={work / who}.txt", f"-flash={work / who}.bin",
                                           "-disconnect_on_exit=1", "-RealEncryption=1"], stdout=open(work / f"{who}.out", "w"), stderr=subprocess.STDOUT, env=env))
        # the air between the gamepad and each host: 60 dB, or 100 more while that one is away
        paths = ""
        for d, who in enumerate(("h1", "h2"), 1):
            far = ([x for t, x in away[who] if t <= 0] or ["back"])[-1] == "gone"
            steps = [(0, 60 + 100 * far)]
            for t, x in away[who]:
                if t <= 0:
                    continue
                if (x == "gone") != far:
                    steps += [(int(t * 1000), 60 + 100 * far), (int(t * 1000) + 1, 160 - 100 * far)]
                    far = not far
            (work / f"{who}.air").write_text("".join(f"{t} {db}\n" for t, db in steps))
            paths += "".join(f'{a} {b} : "{work / who}.air"\n' for a, b in ((0, d), (d, 0)))
        (work / "air").write_text(paths)
        air = subprocess.Popen(["./bs_2G4_phy_v1", f"-s={name}", "-D=3", f"-sim_length={ms}e3", "-nodump", "-channel=multiatt", "-argschannel", f"-file={work / 'air'}"], cwd=Path(os.environ["BSIM_OUT_PATH"]) / "bin", env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(air)
        try:
            began = time.monotonic()
            while air.poll() is None and procs[0].poll() is None:          # once the gamepad is off, the hosts alone are of no interest
                if time.monotonic() - began > wall:
                    raise subprocess.TimeoutExpired("air", wall)
                time.sleep(0.02)
            if air.poll() is not None:
                for p in procs:
                    p.wait(10)
        except subprocess.TimeoutExpired:
            froze = True
    finally:
        for p in procs:
            p.poll() is None and p.kill()
            p.wait()
        shutil.rmtree(f"/tmp/bs_{os.environ.get('USER', '')}/{name}", ignore_errors=True)
        for d in Path("/tmp").glob(f"bs_*/{name}"):
            shutil.rmtree(d, ignore_errors=True)
    out = []
    for who in ("pad", "h1", "h2"):
        for x in (work / f"{who}.out").read_text(errors="replace").splitlines():
            if m := re.match(r"d_\d+: @(\d+):(\d+):(\d+\.\d+) +(.*)", x):
                out.append(((int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])) * 1000, who, m[4]))
    return out, froze


def play(folder, lines, end, seed, wall):
    """All its lives one after the other, flash kept. Gives the log in one time, with what the hands and the script did in it."""
    log = [(t, who, f"> {x}") for t, who, x in lines]
    with tempfile.TemporaryDirectory(prefix="air") as tmp:
        work, now, life, went = Path(tmp), 0, 0, 0
        while True:
            # it sleeps until HOME goes down or the cable goes in
            on = next((t for t, who, x in lines if t >= now and who == "pad" and (x == "+ HOME" or x.startswith("cable") and x != "cable 0")), None)
            if on is None:
                break
            life += 1
            w = work / f"s{seed}_{life}"
            w.mkdir()
            for who in ("pad", "h1", "h2"):
                if life > 1 and (work / f"s{seed}_{life - 1}/{who}.bin").exists():
                    shutil.copy(work / f"s{seed}_{life - 1}/{who}.bin", w / f"{who}.bin")
            scripts = {who: [(0, x) for x in as_it_is(who, lines, on, went)] + [(t - on, x) for t, a, x in lines if a == who and t > on] for who in ("pad", "h1", "h2")}
            away = {h: [(t - on, x) for t, a, x in lines if a == h and x in ("gone", "back")] for h in ("h1", "h2")}
            log.append((on, "pad", "* on"))
            got, froze = simulate(folder, w, scripts, away, end - on, seed * 100 + life, wall)
            if froze:
                last = on + max(t for t, _, _ in got)
                log = [x for x in log if x[0] <= last] + [(on + t, who, x) for t, who, x in got]
                return sorted(log, key=lambda x: x[0]), "its time stood still: the program runs in a circle"
            off = next((t for t, who, x in got if who == "pad" and x in ("off", "a drive now")), None)
            dog = any(who == "pad" and x.startswith("THE WATCHDOG") for _, who, x in got)
            died = any(who == "pad" and re.search(r"ASSERT|FATAL|Halting", x) for _, who, x in got)
            stop = end
            if off is not None:
                stop = next((t for t, who, x in lines if t > on + off and who == "pad" and (x == "+ HOME" or x.startswith("cable") and x != "cable 0")), end)
            log += [(on + t, who, x) for t, who, x in got if on + t < stop]
            if dog or died:
                return sorted(log, key=lambda x: x[0]), "the watchdog had to restart it" if dog else "it crashed"
            if off is None or stop >= end:
                break
            now, went = stop, on + off
    return sorted(log, key=lambda x: x[0]), None


def as_it_is(who, lines, t, went):
    """The state at time t, as script lines. The gamepad went off at `went`: what a host has forgotten since, it forgets now."""
    if who == "pad":
        last = {}
        for at, a, x in lines:
            if a == who and at <= t:
                w = x.split()
                last[w[1] if w[0] in "+-" else w[0] + w[1] if w[0] in ("stick", "pull") else w[0]] = x
        return [x for x in last.values() if x[0] != "-"]
    on, new = False, False
    for at, a, x in lines:
        if a == who and at <= t:
            on, new = {"on": True, "off": False}.get(x, on), {"new": True, "known": False}.get(x, new)
    return ["forget"] * any(a == who and x == "forget" and went < at <= t for at, a, x in lines) + ["new"] * new + ["on"] * on


# ---------------------------------------------------------------- what must hold
def rests(hexa):
    b = bytes.fromhex(hexa)
    if len(b) == 15:            # the standard gamepad
        return all(abs(int.from_bytes(b[i:i + 2], "little") - 32768) < 3000 for i in (0, 2, 4, 6)) and not any(b[8:15])
    return not any(b[2:6]) and all(abs(int.from_bytes(b[i:i + 2], "little", signed=True)) < 3000 for i in (6, 8, 10, 12)) and b[14:18] == b"\0\x80\0\x80"


def pressed(hexa):
    b = bytes.fromhex(hexa)
    return any(b[12:15] if len(b) == 15 else b[2:6])


def judge(log, must, end):
    bad = []
    say = lambda t, what: bad.append(f"{t / 1000:.3f} s: {what}")       # noqa: E731
    # the hands
    held, free_since, cable, powered, changing, mode = set(), 0, 0, False, -1e9, "standard"
    home_select, opened, bonds = None, -1e9, {"standard": 0, "SInput": 0}
    # the hosts
    H = {h: dict(up=None, ear=None, last=None, told=False, on=False, alive=True, bond=set(), alone=None) for h in ("h1", "h2")}
    motors, motor_end, asked = False, 0, []
    wanted = []                 # presses that must arrive: [until, host, text]
    must = sorted(must)

    def check_rest(t):
        if held or t - free_since < 500 or not powered:
            return
        for h, s in H.items():
            if s["ear"] is not None and t - s["ear"] > 1500 and not s["last"] and not s["told"] and not cable and t - free_since > 1000:
                say(t, f"arrives: {h} listens for {t - s['ear']:.0f} ms and hears nothing")
                s["told"] = True
            if s["ear"] is not None and t - s["ear"] > 500 and s["last"] and not rests(s["last"]):
                say(t, f"neutral: {h} still sees {s['last']}, {t - free_since:.0f} ms after the last finger left")
                s["last"] = None

    def check_back(t):
        """faithful: whoever is paired and near gets a link, unless someone else has it or may not."""
        busy = not powered or cable == 2 or t - opened < 181000 or any(s["up"] is not None for s in H.values())
        for h, s in H.items():
            if busy or not (s["on"] and s["alive"] and mode in s["bond"]):
                s["alone"] = None
            elif s["alone"] is None:
                s["alone"] = t
            elif t - s["alone"] > 25000:
                say(t, f"faithful: {h} is paired and looks for it, without a link for 25 s")
                s["alone"] = t + 1e9

    for t, who, x in [*log, (end, "", "")]:
        while must and must[0][0] <= t:
            at, h, what = must.pop(0)
            if H[h]["ear"] is None:
                say(at, f"reachable: {what}: it isn't")
        for w in [w for w in wanted if w[0] < t]:
            wanted.remove(w)
            say(w[0], f"arrives: {w[2]} never reached {w[1]}")
        check_rest(t)
        check_back(t)
        if motors and t > motor_end and powered:
            say(t, f"quiet: the motors still run, {t - motor_end:.0f} ms too long")
            motor_end = 1e12
        if who == "pad" and x[0] == ">":
            w = x[2:].split()
            if w[0] == "+":
                wanted[:] = [] if w[1] == "HOME" else wanted
                calm = not held and powered and t - changing > 16500 and not cable
                held.add(w[1])
                if w[1] == "SELECT" and "HOME" in held or w[1] == "HOME" and "SELECT" in held:
                    home_select = t
                up_at = next((a for a, b, y in log if b == "pad" and y == f"> - {w[1]}" and a >= t), end)
                for h, s in H.items():
                    if calm and w[1] != "HOME" and up_at - t >= 80 and s["ear"] is not None and t - s["ear"] > 1000 and s["last"] and rests(s["last"]):
                        wanted.append([t + 130, h, f"{w[1]}, held for {up_at - t:.0f} ms,"])
            elif w[0] == "-":
                if w[1] in ("HOME", "SELECT") and home_select is not None:
                    changing = t if t - home_select > 2900 else changing
                    home_select = None
                was = bool(held)
                held.discard(w[1])
                free_since = t if was else free_since
            elif w[0] in ("stick", "pull"):
                key, rest = w[0] + w[1], all(float(y) == 0 for y in w[2:])
                free_since = t if key in held or not rest else free_since
                (held.discard if rest else held.add)(key)
            elif w[0] == "cable":
                cable = int(w[1])
                free_since = t
        elif who == "pad":
            if x == "* on":
                powered, motors, opened, free_since = True, False, -1e9, max(free_since, t + 500)
            elif x in ("off", "a drive now"):
                powered = False
                for h, s in H.items():
                    if s["ear"] is not None and s["alive"]:
                        say(t, f"neutral: it is off, and {h} was never told: for that one it is still there, with all that was pressed")
            elif x.startswith("Bluetooth: "):
                mode = x.split()[1].rstrip(".")
            elif x.startswith("a new host may pair"):
                opened = t
            elif x.startswith("paired"):
                if t - opened > 180100 and bonds[mode]:
                    say(t, "private: somebody paired though nobody asked for a new host")
                opened = -1e9
                bonds[mode] += 1
            elif x.startswith("motors"):
                motors = x != "motors 0 0"
            elif m := re.match(r"rumble: left (\d+), right (\d+), for (\d+) ms", x):
                again = next((k for some, ms, k in reversed(asked) if some and ms == int(m[3])), 0)
                motor_end = t + 150 + ((min(int(m[3]) * (again + 1), QUIET) or QUIET) if int(m[1]) or int(m[2]) else 0)
            elif x.startswith("disconnected"):
                motor_end = min(motor_end, t + 150)         # switching off takes a tenth of a second
        elif who in H:
            s = H[who]
            if x[0] == ">":
                x = x[2:]
                s["on"] = {"on": True, "off": False}.get(x, s["on"])
                s["alive"] = {"gone": False, "back": True}.get(x, s["alive"])
                s["bond"] = set() if x == "forget" else s["bond"]
                if x in ("off", "gone", "deaf", "slow"):
                    wanted[:] = [w for w in wanted if w[1] != who]
            elif x.startswith("link up"):
                s["up"], s["ear"], s["last"] = t, None, None
            elif x.startswith("link down"):
                s["up"], s["ear"], s["last"] = None, None, None
                wanted[:] = [w for w in wanted if w[1] != who]
            elif x.startswith("listening"):
                s["ear"], s["told"] = t, False           # the first report may have come just before
            elif x == "deaf":
                wanted[:] = [w for w in wanted if w[1] != who]         # pressed while that was on its way
                s["ear"], s["last"] = None, None
            elif x == "paired":
                s["new bond"] = t
            elif x.startswith("in "):
                s["last"] = x[3:]
                wanted[:] = [w for w in wanted if w[1] != who or not pressed(x[3:])]
            elif x.startswith("rumbles"):
                a, b, n, again = map(int, x.split()[1:])
                asked.append((a or b, n * 10, again))
            if s.get("new bond") and s["ear"] is not None:
                s["bond"].add(mode)         # both sides have had time to write it down
                s["new bond"] = None
    return bad


# ---------------------------------------------------------------- rounds
def one(folder, seed, seconds, wall, tracks=None):
    lines, t = lines_of(tracks or a_round(seed, seconds))
    after, end, must = afterwards(t)
    lines = sorted([*lines, *after], key=lambda x: x[0])
    log, stopped = play(folder, lines, end, seed, wall)
    bad = [f"{log[-1][0] / 1000:.3f} s: alive: {stopped}"] if stopped else judge(log, must, end)
    return bad, log, end


def kind(bad):
    return {b.split(": ")[1] for b in bad}


def shorten(folder, seed, seconds, wall, jobs):
    """Leaves out actions as long as the same rule stays broken."""
    tracks = a_round(seed, seconds)
    bad, log, _ = one(folder, seed, seconds, wall)
    if not bad:
        return None
    what, want = [(k, i) for k, tr in enumerate(tracks) for i in range(len(tr)) if (k, i) != (0, 0)], kind(bad)

    def still(left):
        keep = set(left)
        cut = [[a if (k, i) in keep or (k, i) == (0, 0) else (a[0] + a[1] if k else 0, 0, []) for i, a in enumerate(tr)] for k, tr in enumerate(tracks)]
        b, log, _ = one(folder, seed, seconds, wall, cut)
        return (b, log) if kind(b) & want else None
    n, best = max(1, len(what) // 2), (bad, log)
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        while True:
            tries = [[w for w in what if w not in what[i:i + n]] for i in range(0, len(what), n)]
            hit = next(((left, got) for left, got in zip(tries, pool.map(still, tries)) if got), None)
            if hit:
                what, best = hit
            elif n == 1:
                return best
            n = max(1, min(n, len(what)) if hit else n // 2)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder", type=Path)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--rounds", type=int)
    p.add_argument("--seconds", type=int, default=60, help="of random play in each round, before the end that is always the same")
    p.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    p.add_argument("--wall", type=int, default=90, help="real seconds after which its time counts as standing still")
    p.add_argument("--hosts", nargs=2, default=("host", "host"), choices=("host", "phone", "old"), help="phone: changes its address all the time; old: pairs as before Bluetooth 4.2")
    p.add_argument("--shorten", action="store_true")
    p.add_argument("-v", action="store_true", help="the whole log")
    a = p.parse_args()
    folder = a.folder.resolve()
    HOSTS.update(h1=a.hosts[0], h2=a.hosts[1])
    if a.shorten:
        got = shorten(folder, a.seed, a.seconds, a.wall, a.jobs)
        if not got:
            return print("nothing is wrong with this seed") or 0
        print(*[f"{t / 1000:9.3f} {who:4}{x}" for t, who, x in got[1]], *got[0], sep="\n")
        return 1
    seeds, wrong, played, presses, pairs = range(a.seed, a.seed + (a.rounds or 40)), 0, 0, 0, 0
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        for seed, (bad, log, end) in zip(seeds, pool.map(lambda s: one(folder, s, a.seconds, a.wall), seeds)):
            wrong += bool(bad)
            played += end / 1000
            presses += sum(who == "pad" and x.startswith("> + ") for _, who, x in log)
            pairs += sum(who == "pad" and x.startswith("paired") for _, who, x in log)
            if a.v:
                print(*[f"{t / 1000:9.3f} {who:4}{x}" for t, who, x in log], sep="\n")
            for b in bad[:6]:
                print(f"seed {seed}, {b}", flush=True)
    print(f"{len(seeds)} rounds, {played / 60:.0f} minutes of play, {presses} presses, {pairs} pairings: {wrong} rounds with something wrong")
    return bool(wrong)


if __name__ == "__main__":
    sys.exit(main())
