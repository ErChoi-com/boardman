"""Run the manual-written tests (tests/<name>.c) on a chip's model in Renode and compare with tests/<name>.expected.json.

    python3 -I run_tests.py [name ...] [chip=nrf52840 or <config.jsonc>] [on=ours|renode] [step_us=10] [work=<folder>] [plant=<name>:<C# text>=><C# text>] [inside=<part>,...|all] [-v]

on=renode: the same firmware on the platform file that Renode itself ships, for the chips it has.
step_us: the time step between chips (Renode's quantum); the results must not depend on it.
faults: as the only name, each fault of faults.json is put in by itself, and its test has to fail. The exit code is 1 if a test fails, or doesn't notice its fault.
inside: the parts that stay in the chip's own file (../gen/parts.py), on a copy of the chip; the results must not depend on it.
plant: a fault put into the C# of one file before it is loaded, to see whether the tests notice.
Needs RENODE (the folder), arm-none-eabi-gcc. Several names run side by side.
"""
import concurrent.futures
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE / "tests"


def _sim(name):
    """A module of kicad_mcp/sim by itself: the package needs KiCad."""
    spec = importlib.util.spec_from_file_location(name, HERE.parents[1] / "kicad_mcp" / "sim" / f"{name}.py")
    made = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(made)
    return made


CP, CFG = _sim("chip_platforms"), _sim("chip_config")
sys.path.insert(0, str(HERE.parent / "gen"))
import parts  # noqa: E402

SECONDS = {"clock": 1.5, "timer": 1.4, "pwm": 1.7, "wdt": 1.0, "nvmc": 1.5, "power": 1.5, "usbd": 2.0, "rtc": 1.0, "contract": 1.0}
DONE = 0x52F0D0D0
EXES = ("renode", "Renode.exe", "renode.exe", "bin/Renode.exe")


def at(path):
    """A file for Renode's monitor, which takes forward slashes and no bare space."""
    return "@" + Path(path).resolve().as_posix().replace(" ", "\\ ")


def program():
    there = Path(os.environ["RENODE"])
    return there if there.is_file() else next((there / n for n in EXES if (there / n).is_file()), there / EXES[0])


def one_file(files, path):
    """C# files as one: Renode compiles that in a few seconds, and a file for each part in three times as long."""
    texts = [Path(f).read_text(encoding="utf-8") for f in files]
    uses = dict.fromkeys(u for t in texts for u in re.findall(r"^using .*;$", t, re.M))
    path.write_text("\n".join([*uses, *(re.sub(r"^using .*;$", "", t, flags=re.M) for t in texts)]), encoding="utf-8")
    return path


def words(name):
    text = (TESTS / f"{name}.c").read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    body = re.search(r"#define\s+WORDS\(X\)((?:.*\\\n)*.*)", text)[1]
    return ["DONE", "TIMEOUTS", *re.findall(r"X\((\w+)\)", body)]


def firmware(name, work):
    elf = work / f"{name}.elf"
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m4", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", f"-I{TESTS}", "-T", str(TESTS / "link.ld"),
                    "-o", str(elf), str(TESTS / f"{name}.c"), "-lgcc"], check=True)
    return elf


def platform(chip, on, work, tag, inside=None):
    """The .repl to load and the C# files it needs."""
    if chip.endswith(CFG.SUFFIX):
        config, chip = chip, Path(chip).stem
        CP.add(chip, *CFG.build(config))
    if on == "renode":
        return Path(os.environ["RENODE"]) / "platforms" / "cpus" / f"{chip}.repl", []
    folder = work / f"{tag}.chip"
    folder.mkdir(exist_ok=True)
    repl = CP.write(chip, folder)
    if inside is not None:
        data = folder / f"{chip}.json"
        parts.write(repl, CP.text(chip).replace("{data}", data.resolve().as_posix()), inside)
        parts.write_registers(data, parts.registers(CP.FOLDER / data.name))
    return repl, [Path(f) for f in CP.code(chip)]


def planted(files, plant, work, tag):
    if not plant:
        return files
    which, change = plant.split(":", 1)
    old, new = change.split("=>", 1)
    out = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        if f.stem == which:
            if text.count(old) < 1:
                raise SystemExit(f"{which} has no {old!r}")
            f = work / f"{tag}.{f.name}"
            f.write_text(text.replace(old, new, 1), encoding="utf-8")
        out.append(f)
    return out


def steps(exp, seconds):
    """The run, cut at the times where something changes outside the chip."""
    now, out = 0.0, []
    for e in sorted(exp.get("inputs", []), key=lambda e: e["at_us"]):
        if e["at_us"] > now:
            out.append(f'emulation RunFor "{(e["at_us"] - now) / 1e6:.6f}"')
            now = e["at_us"]
        if "pin" in e:
            port, pin = e["pin"][1:].split(".")
            if "volts" in e:
                out.append(f"saadc SetPinVolts {int(port) * 32 + int(pin)} {e['volts']}")
            else:
                out.append(f"gpio{port} OnGPIO {int(pin)} {'true' if e['level'] else 'false'}")
        elif "vbus" in e:
            out.append(f"clock SetVbus {float(e['vbus'])}")
        elif "uart" in e:
            out.append(f"uart{e['uart']} Type \"{e['hex']}\" {e.get('baud', 115200)}")
    out.append(f'emulation RunFor "{seconds - now / 1e6:.6f}"')
    return out


def renode(resc, work):
    """Renode on a script, and what it printed. Its input stays open: at the end of it Renode's console reads on for ever and fills the memory."""
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out:
        p = subprocess.Popen([str(program()), "--disable-gui", "--plain", "--console", "-e", f"include {at(resc)}"], stdin=subprocess.PIPE, stdout=out,
                             stderr=subprocess.STDOUT, text=True, cwd=work)
        try:
            p.stdin.write("quit\n")             # after a script that failed
            p.stdin.flush()
            p.wait(float(os.environ.get("RUN_TIMEOUT", 300)))
            late = ""
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            late = "\n[ERROR] the run took too long"
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass
        out.seek(0)
        return out.read() + late


def run(name, chip="nrf52840", on="ours", step_us="10", work=None, plant=None, extra=(), inside=None):
    work = Path(work)
    tag = f"{name}.{on}.{step_us}" + (f".{abs(hash(plant)) % 99999}" if plant else "")
    exp = json.loads((TESTS / f"{name}.expected.json").read_text(encoding="utf-8"))
    names, elf = words(name), firmware(name, work)
    repl, files = platform(chip, on, work, tag, inside)
    files = planted(files, plant, work, tag)
    air = "send" in exp and on == "ours"
    heard = work / f"{tag}.heard.json"
    lines = [f"include {at(one_file(files, work / (tag + '.cs')))}"] * bool(files) + ["using sysbus", "emulation SetGlobalAdvanceImmediately true", "emulation SetGlobalSerialExecution true", f'emulation SetGlobalQuantum "{float(step_us) / 1e6:.7f}"', "mach create", f"machine LoadPlatformDescription {at(repl)}",
                                                f"sysbus LoadELF {at(elf)}"]
    if air:
        lines += ['emulation CreateBoardmanAir "air"', "connector Connect sysbus.radio air", f'air Play "{(TESTS / (name + ".expected.json")).as_posix()}"']
    if on == "ours":
        if exp.get("i2c"):
            lines += [f'twi0 Partners "{(TESTS / (name + ".expected.json")).as_posix()}"']
        if exp.get("usb"):
            lines += [f'usbd Script "{(TESTS / (name + ".expected.json")).as_posix()}"']
        if exp.get("supply"):
            lines += [f"clock HighVoltage {'true' if exp['supply'].get('vddh') != exp['supply'].get('vdd') else 'false'}"]
        if exp.get("pins"):
            lines += ["gpio0 Record true"]
        if exp.get("uart0"):
            lines += [f"uart0 CreateFileBackend {at(work / (tag + '.uart'))} true"]
            (work / (tag + ".uart")).unlink(missing_ok=True)
        if exp.get("spim0"):
            lines += ["twi0 RecordMosi"]
    lines += list(extra) + steps(exp, SECONDS.get(name, 0.6))
    lines += [f"sysbus ReadDoubleWord {0x20000400 + 4 * i:#x}" for i in range(len(names))]
    if air:
        lines.append(f'air WriteHeard "{heard.as_posix()}"')
    if on == "ours":
        lines += [f'gpio0 WriteEdges "{(work / (tag + ".edges")).as_posix()}"'] if exp.get("pins") else []
        lines += [f'twi0 WriteMosi "{(work / (tag + ".mosi")).as_posix()}"'] if exp.get("spim0") else []
        lines += [f'usbd WriteScript "{(work / (tag + ".usb.json")).as_posix()}"'] if exp.get("usb") else []
    lines.append("quit")
    resc = work / f"{tag}.resc"
    resc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = renode(resc, work)
    (work / f"{tag}.log").write_text(out, encoding="utf-8")
    got = [int(v, 16) for v in re.findall(r"^(0x[0-9A-Fa-f]{8})\s*$", out, re.M)][-len(names):]
    bad, good, open_, notes = [], 0, 0, []
    if len(got) < len(names) or got[0] != DONE:
        notes.append("the firmware didn't reach its end" if len(got) == len(names) else "Renode stopped: " + " ".join(re.findall(r"(?:error|ERROR)[^\n]*", out)[:3])[:400])
    values = dict(zip(names, got if len(got) == len(names) else [0] * len(names)))
    if values["TIMEOUTS"]:
        notes.append(f"{values['TIMEOUTS']} waits ran out")
    for word in names[2:]:
        e = exp["results"][word]["expect"]
        v = values[word]
        if e == "not known":
            open_ += 1
        elif (e["min"] <= v <= e["max"]) if isinstance(e, dict) else v == e & 0xFFFFFFFF:
            good += 1
        else:
            bad.append(f"{word}: {v if v < 1 << 24 else hex(v)}, expected {e}  [{exp['results'][word]['source'][:110]}]")
    if air:
        more, ok = on_air(exp, json.loads(heard.read_text()) if heard.is_file() else [])
        bad += more
        good += ok
    if on == "ours":
        more, ok = outside(exp, work, tag)
        bad += more
        good += ok
    return {"name": name, "good": good, "bad": bad, "not_known": open_, "notes": notes, "values": values,
            "log": sorted(set(re.findall(r"\[(?:WARNING|ERROR)\] ([^\n]*)", out)))[:12]}


def outside(exp, work, tag):
    """What the chip did on its pins, serial lines and USB."""
    bad, ok = [], 0

    def read(end):
        p = work / (tag + end)
        return p.read_bytes() if p.is_file() else b""
    if exp.get("uart0"):
        sent, want = read(".uart").hex(), exp["uart0"]["hex"]
        if sent == want:
            ok += 1
        else:
            bad.append(f"uart0 sent {len(sent) // 2} bytes {sent[:80]}, expected {len(want) // 2}")
    if exp.get("spim0"):
        sent = read(".mosi").decode()
        if sent.startswith(exp["spim0"]["mosi_starts"]):
            ok += 1
        else:
            bad.append(f"MOSI {sent[:80]}, expected {exp['spim0']['mosi_starts']}")
    edges = [tuple(int(x) for x in e.split()) for e in read(".edges").decode().splitlines()]
    for pin, w in exp.get("pins", {}).items():
        mine = [(t / 1000, v) for t, p, v in edges if p == int(pin[3:]) and w["from_us"] <= t / 1000 <= w["to_us"]]
        up = [t for t, v in mine if v]
        hz = (len(up) - 1) * 1e6 / (up[-1] - up[0]) if len(up) > 1 else 0
        high = sum(b[0] - a[0] for a, b in zip(mine, mine[1:]) if a[1] and up and up[0] <= a[0] < up[-1])
        duty = high / (up[-1] - up[0]) if len(up) > 1 else 0
        for what, v, lim in (("Hz", hz, w["freq_hz"]), ("high of 1", duty, w["duty"])):
            if lim["min"] <= v <= lim["max"]:
                ok += 1
            else:
                bad.append(f"{pin}: {v:.4g} {what}, expected {lim}")
    if exp.get("usb"):
        steps_ = json.loads(read(".usb.json") or b"[]")
        for i, s in enumerate(steps_):
            if s["ok"]:
                ok += 1
            else:
                bad.append(f"usb step {i}: {s['why'][:200]}  {json.dumps(exp['usb'][i])[:160]}")
        if len(steps_) < len(exp["usb"]):
            bad.append(f"usb: only {len(steps_)} of {len(exp['usb'])} steps were reached")
    return bad, ok


def on_air(exp, heard):
    """What the chip sent against `heard` in the test."""
    bad, ok, want = [], 0, exp.get("heard", [])
    sent = {i: s for i, s in enumerate(exp["send"])}

    def end_of(which, i):
        if which == "heard":
            return heard[i]["end_ns"] if i < len(heard) else None
        s = sent[i]
        start = s["at_us"] * 1000 if "at_us" in s else (end_of("heard", s["after"]["heard"]) or 0) + s["after"]["us"] * 1000
        bits = len(bytes.fromhex(s["bytes"])) * 8
        m = s["mode"]
        if m.startswith("ble_lr"):
            return start + 1000 * (80 + 256 + 40 + (8 if m == "ble_lr125k" else 2) * (bits - 32) + (24 if m == "ble_lr125k" else 6))
        return start + (bits + 16) * 500 if m == "ble_2m" else start + (bits + 8) * (500 if m.endswith("2m") else 1000)
    for i, w in enumerate(want):
        if i >= len(heard):
            bad.append(f"packet {i} was never sent [{w.get('source', '')[:90]}]")
            continue
        h = heard[i]
        wrong = [f"{k} {h[k]}" for k in ("mhz", "mode") if k in w and h[k] != w[k]]
        full = bytes.fromhex(w["bytes"])
        bits = len(full) * 8
        if "sent_bits" in w:
            if not w["sent_bits"]["min"] <= h["bits"] <= w["sent_bits"]["max"]:
                wrong.append(f"{h['bits']} bits went out, expected {w['sent_bits']}")
            n = h["bits"] // 8
            if bytes.fromhex(h["bytes"])[:n] != full[:n]:
                wrong.append("other bytes")
        elif h["bits"] != bits or bytes.fromhex(h["bytes"]) != full:
            wrong.append(f"bytes {h['bytes']}, expected {w['bytes']}")
        at = w.get("at_us")
        if at and not at["min"] <= h["start_ns"] / 1000 <= at["max"]:
            wrong.append(f"at {h['start_ns'] / 1000} us, expected {at}")
        if "after" in w:
            which = "sent" if "sent" in w["after"] else "heard"
            before = end_of(which, w["after"][which])
            gap = None if before is None else (h["start_ns"] - before) / 1000
            lim = w["after"]["us"]
            if gap is None or not lim["min"] <= gap <= lim["max"]:
                wrong.append(f"{gap} us after {which} {w['after'][which]}, expected {lim}")
        if wrong:
            bad.append(f"packet {i}: " + "; ".join(wrong)[:300] + f" [{w.get('source', '')[:90]}]")
        else:
            ok += 1
    if exp.get("heard_nothing_else") and len(heard) > len(want):
        bad.append(f"{len(heard) - len(want)} packets too many")
    return bad, ok


def faults(work, opts):
    """Each planted fault, one at a time: the ones that no test noticed."""
    listed = json.loads((HERE / "faults.json").read_text(encoding="utf-8"))

    def one(f):
        own = work / f"fault{listed.index(f)}"
        own.mkdir(exist_ok=True)
        return run(f["test"], work=own, plant=f"{f['file']}:{f['old']}=>{f['new']}", **opts)
    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        got = list(pool.map(one, listed))
    for f, r in zip(listed, got):
        stopped = [n for n in r["notes"] if n.startswith("Renode stopped")]
        print(f"{f['test']:12} {'not run: ' + stopped[0] if stopped else str(len(r['bad'])) + ' failed' if r['bad'] else 'NOT NOTICED'}  {f['what']}")
    return sum(not r["bad"] or any(n.startswith("Renode stopped") for n in r["notes"]) for r in got)


def main(argv):
    if any(a.startswith("inside=") for a in argv):
        argv, inside = parts.chosen(argv)
    else:
        inside = None
    opts = dict(a.split("=", 1) for a in argv[1:] if re.match(r"^(chip|on|step_us|work|plant)=", a))
    opts |= {"inside": inside} if inside is not None else {}
    names = [a for a in argv[1:] if re.fullmatch(r"\w+", a)] or sorted(p.stem for p in TESTS.glob("*.c"))
    work = Path(opts.pop("work", None) or tempfile.mkdtemp(prefix="nrf_tests_"))
    work.mkdir(parents=True, exist_ok=True)
    if names == ["faults"]:
        return int(faults(work, opts) > 0)
    total = [0, 0, 0]
    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        for r in pool.map(lambda n: run(n, work=work, **opts), names):
            total = [total[0] + r["good"], total[1] + len(r["bad"]), total[2] + r["not_known"]]
            print(f"{r['name']:12} {r['good']:4} passed {len(r['bad']):4} failed {r['not_known']:3} not known  {'; '.join(r['notes'])}")
            if "-v" in argv and not any(n.startswith("Renode stopped") for n in r["notes"]):
                print("\n".join("    " + b for b in r["bad"]))
                print("\n".join("    log: " + b[:220] for b in r["log"]))
    print(f"{total[0]} passed, {total[1]} failed, {total[2]} not known")
    return int(total[1] > 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
