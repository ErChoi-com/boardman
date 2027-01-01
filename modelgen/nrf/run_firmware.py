"""Run firmware that checks itself (Zephyr's test programs) on a chip's model and count what it says.

    python3 -I run_firmware.py <folder with .elf files> [name ...] [chip=nrf52840] [list=firmware/zephyr/tests.txt] [seconds=60] [work=<folder>]

The list has a program's name and the wires it needs on the board (P1.01-P1.02). Without names, every program of the list that needs nothing but wires is run.
"""
import concurrent.futures
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_tests as T  # noqa: E402

WIRE = re.compile(r"^P(\d)\.(\d+)-P(\d)\.(\d+)$")


def run(elf, chip="nrf52840", wires=(), seconds=60, work=None, step_us=100):
    work = Path(work) / Path(elf).stem
    work.mkdir(parents=True, exist_ok=True)
    repl, files = T.platform(chip, "ours", work, "fw")
    text = repl.read_text(encoding="utf-8")
    uarts = [u for u in ("uart0", "uart1", "uart20", "uart30") if f"{u}: " in text]
    lines = []
    for w in wires:
        a, b, c, d = map(int, WIRE.match(w).groups())
        lines.append(f"gpio0 Wire {32 * a + b} {32 * c + d}")
    logs = [work / f"{u}.txt" for u in uarts]
    for x in logs:
        x.unlink(missing_ok=True)

    def heard():
        every = [x.read_text(encoding="utf-8", errors="replace") if x.exists() else "" for x in logs]
        return next((x for x in every if "START - " in x), max(every, key=len))
    resc = work / "fw.resc"
    resc.write_text("\n".join([*(f"include @{f}" for f in files), "using sysbus", "emulation SetGlobalAdvanceImmediately true", "emulation SetGlobalSerialExecution true",
                               f'emulation SetGlobalQuantum "{step_us / 1e6:.7f}"', "mach create", f"machine LoadPlatformDescription @{repl}", f"sysbus LoadELF @{Path(elf).resolve()}",
                               *(f"{u} CreateFileBackend @{x} true" for u, x in zip(uarts, logs)), *lines, f'emulation RunFor "{seconds}"', "quit"]) + "\n", encoding="utf-8")
    t = time.time()
    with open(work / "renode.log", "w+", encoding="utf-8", errors="replace") as f:
        p = subprocess.Popen([str(Path(os.environ["RENODE"]) / "renode"), "--disable-gui", "--plain", "--console", str(resc)], stdin=subprocess.PIPE, stdout=f, stderr=subprocess.STDOUT, text=True, cwd=work)
        p.stdin.write("quit\n")
        p.stdin.flush()
        said = ""
        while p.poll() is None and time.time() - t < float(os.environ.get("RUN_TIMEOUT", 300)) and not re.search("PROJECT EXECUTION \\w+", said):
            time.sleep(0.3)
            said = heard()
        p.kill()
        p.wait()
        f.seek(0)
        out = f.read()
    tests = re.findall(r"^ *(PASS|FAIL|SKIP) - (\S+) in", said, re.M)
    end = re.findall(r"PROJECT EXECUTION (\w+)", said)
    return {"name": Path(elf).stem, "passed": [n for r, n in tests if r == "PASS"], "failed": [n for r, n in tests if r == "FAIL"], "skipped": [n for r, n in tests if r == "SKIP"],
            "end": end[-1] if end else "no end", "wall": time.time() - t,
            "why": re.findall(r"^\s*(?:Assertion failed at .*|.*FATAL ERROR.*)$", said, re.M)[:3], "log": sorted(set(re.sub(r"^\[[\d.:]+\] ", "", x) for x in out.splitlines() if re.search(r"\[(WARNING|ERROR)\]", x)))[:4]}


def main(argv):
    opts = dict(a.split("=", 1) for a in argv[2:] if re.match(r"^(chip|list|seconds|work|step_us)=", a))
    names = [a for a in argv[2:] if "=" not in a and not a.startswith("-")]
    wanted = {}
    for line in Path(opts.get("list", T.HERE / "firmware" / "zephyr" / "tests.txt")).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            n, *w = line.split()
            wanted[n] = [] if w == ["-"] else w
    todo = [n for n in wanted if n in names] if names else [n for n, w in wanted.items() if all(map(WIRE.match, w))]
    work = Path(opts.get("work") or tempfile.mkdtemp(prefix="nrf_firmware_"))
    total = [0, 0, 0]
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for r in pool.map(lambda n: run(Path(argv[1]) / f"{n}.elf", opts.get("chip", "nrf52840"), [w for w in wanted[n] if WIRE.match(w)], int(opts.get("seconds", 60)), work, float(opts.get("step_us", 100))), todo):
            total = [total[0] + len(r["passed"]), total[1] + len(r["failed"]), total[2] + (r["end"] != "SUCCESSFUL")]
            print(f"{r['name']:48} {len(r['passed']):3} passed {len(r['failed']):3} failed {len(r['skipped']):3} skipped  {r['end']:10} {r['wall']:5.0f} s", flush=True)
            for x in [f"failed: {' '.join(r['failed'])}"] * bool(r["failed"]) + r["why"] + (r["log"] if "-v" in argv and r["end"] != "SUCCESSFUL" else []):
                print("      " + x.strip()[:230], flush=True)
    print(f"{total[0]} tests passed, {total[1]} failed; {len(todo) - total[2]} of {len(todo)} programs end well")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
