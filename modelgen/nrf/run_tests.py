"""Run the manual-written tests (tests/<name>.c) on a chip's model in Renode and compare with tests/<name>.expected.json.

    python3 -I run_tests.py [name ...] [chip=nrf52840] [on=ours|renode] [step_us=10] [work=<folder>] [plant=<name>:<C# text>=><C# text>] [-v]

on=renode: the same firmware on the platform file that Renode itself ships, for the chips it has.
step_us: the time step between chips (Renode's quantum); the results must not depend on it.
plant: a fault put into the C# of one file before it is loaded, to see whether the tests notice.
Needs RENODE (the folder), arm-none-eabi-gcc. Several names run side by side.
"""
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE / "tests"
CS = HERE.parents[1] / "kicad_mcp" / "data" / "renode"
SECONDS = {"clock": 1.5, "timer": 1.4, "pwm": 1.7, "wdt": 1.0, "nvmc": 1.5, "power": 1.5, "usbd": 2.0, "rtc": 1.0, "contract": 1.0}
DONE = 0x52F0D0D0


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


def platform(chip, on, work, tag):
    """The .repl to load and the C# files it needs."""
    if on == "renode":
        return Path(os.environ["RENODE"]) / "platforms" / "cpus" / f"{chip}.repl", []
    text = (CS / "chips" / f"{chip}.repl").read_text(encoding="utf-8")
    repl = work / f"{tag}.{chip}.repl"
    repl.write_text(text.replace("{data}", (CS / "chips" / f"{chip}.json").as_posix()), encoding="utf-8")
    return repl, sorted(CS.glob("BoardmanNrf*.cs"), key=lambda p: (p.stem != "BoardmanNrf", p.name))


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
        p = subprocess.Popen([str(Path(os.environ["RENODE"]) / "renode"), "--disable-gui", "--plain", "--console", str(resc)], stdin=subprocess.PIPE, stdout=out,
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


def run(name, chip="nrf52840", on="ours", step_us="10", work=None, plant=None, extra=()):
    work = Path(work)
    tag = f"{name}.{on}.{step_us}" + (f".{abs(hash(plant)) % 99999}" if plant else "")
    exp = json.loads((TESTS / f"{name}.expected.json").read_text(encoding="utf-8"))
    names, elf = words(name), firmware(name, work)
    repl, files = platform(chip, on, work, tag)
    files = planted(files, plant, work, tag)
    air = "send" in exp and on == "ours"
    heard = work / f"{tag}.heard.json"
    lines = [f"include @{f}" for f in files] + ["using sysbus", "emulation SetGlobalAdvanceImmediately true", "emulation SetGlobalSerialExecution true", f'emulation SetGlobalQuantum "{float(step_us) / 1e6:.7f}"', "mach create", f"machine LoadPlatformDescription @{repl}",
                                                f"sysbus LoadELF @{elf}"]
    if air:
        lines += ['emulation CreateBoardmanAir "air"', "connector Connect sysbus.radio air", f'air Play "{TESTS / (name + ".expected.json")}"']
    if on == "ours":
        if exp.get("i2c"):
            lines += [f'twi0 Partners "{TESTS / (name + ".expected.json")}"']
        if exp.get("usb"):
            lines += [f'usbd Script "{TESTS / (name + ".expected.json")}"']
        if exp.get("supply"):
            lines += [f"clock HighVoltage {'true' if exp['supply'].get('vddh') != exp['supply'].get('vdd') else 'false'}"]
    lines += list(extra) + steps(exp, SECONDS.get(name, 0.6))
    lines += [f"sysbus ReadDoubleWord {0x20000400 + 4 * i:#x}" for i in range(len(names))]
    if air:
        lines.append(f'air WriteHeard "{heard}"')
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
    return {"name": name, "good": good, "bad": bad, "not_known": open_, "notes": notes, "values": values,
            "log": sorted(set(re.findall(r"\[(?:WARNING|ERROR)\] ([^\n]*)", out)))[:12]}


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


def main(argv):
    opts = dict(a.split("=", 1) for a in argv[1:] if re.match(r"^(chip|on|step_us|work|plant)=", a))
    names = [a for a in argv[1:] if re.fullmatch(r"\w+", a)] or sorted(p.stem for p in TESTS.glob("*.c"))
    work = Path(opts.pop("work", None) or tempfile.mkdtemp(prefix="nrf_tests_"))
    work.mkdir(parents=True, exist_ok=True)
    total = [0, 0, 0]
    with concurrent.futures.ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        for r in pool.map(lambda n: run(n, work=work, **opts), names):
            total = [total[0] + r["good"], total[1] + len(r["bad"]), total[2] + r["not_known"]]
            print(f"{r['name']:12} {r['good']:4} passed {len(r['bad']):4} failed {r['not_known']:3} not known  {'; '.join(r['notes'])}")
            if "-v" in argv and not any(n.startswith("Renode stopped") for n in r["notes"]):
                print("\n".join("    " + b for b in r["bad"]))
                print("\n".join("    log: " + b[:220] for b in r["log"]))
    print(f"{total[0]} passed, {total[1]} failed, {total[2]} not known")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
