"""Two simulated chips with real firmware, on one air, in Renode.

    python3 -I run_pair.py <seconds> <elf or chip:elf> [<elf> ...] [step_us=10] [work=<folder>] [loss=<percent>] [do="<monitor line at 2.5 s>@2.5"]

Prints what each chip wrote on its UART 0, with the simulated time of each line, and how many packets were on the air. Needs RENODE.
"""
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_tests as T  # noqa: E402


def pair(seconds, elfs, step_us="10", work=None, loss=None, do=(), chip="nrf52840", uart=None, trace=False, before=()):
    work = Path(work or tempfile.mkdtemp(prefix="nrf_pair_"))
    work.mkdir(parents=True, exist_ok=True)
    chips = [e.split(":", 1) if re.match(r"^nrf\w+:", e) else [chip, e] for e in elfs]
    lines, seen, console = [], [], {}
    for c, _ in chips:
        repl, files = T.platform(c, "ours", work, "pair")
        console[c] = uart or next(u for u in ("uart0", "uart20") if f"{u}: " in repl.read_text(encoding="utf-8"))
        seen += [f for f in files if f not in seen]
    lines += [f"include {T.at(f)}" for f in seen] + ["using sysbus", "emulation SetGlobalAdvanceImmediately true", "emulation SetGlobalSerialExecution true", f'emulation SetGlobalQuantum "{float(step_us) / 1e6:.7f}"', 'emulation CreateBoardmanAir "air"']
    lines += [f"air LossPercent {loss}"] if loss else []
    logs = []
    for i, (c, elf) in enumerate(chips):
        log = work / f"chip{i}.uart.txt"
        log.unlink(missing_ok=True)
        logs.append(log)
        lines += [f'mach create "chip{i}"', f"machine LoadPlatformDescription {T.at(work / f"pair.{c}.repl")}", f"sysbus LoadELF {T.at(elf)}",
                  f"{console[c]} CreateFileBackend {T.at(log)} true", "connector Connect sysbus.radio air", *before]
    now = 0.0
    for at, line in sorted(do):
        lines += [f'emulation RunFor "{at - now:.6f}"', *line.split("; ")]
        now = at
    lines += [f'emulation RunFor "{seconds - now:.6f}"', "air PacketsSent", f'air WriteHeard "{work / "air.json"}"', "quit"]
    resc = work / "pair.resc"
    resc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    t = time.time()
    out = T.renode(resc, work)
    (work / "renode.log").write_text(out, encoding="utf-8")
    return [p.read_text(encoding="utf-8", errors="replace") if p.is_file() else "" for p in logs], out, time.time() - t


def main(argv):
    opts = dict(a.split("=", 1) for a in argv[1:] if re.match(r"^(step_us|work|loss|chip)=", a))
    do = [(float(a[3:].rsplit("@", 1)[1]), a[3:].rsplit("@", 1)[0]) for a in argv[1:] if a.startswith("do=")]
    elfs = [a for a in argv[2:] if a.endswith(".elf")]
    texts, out, wall = pair(float(argv[1]), elfs, do=do, **opts)
    for i, t in enumerate(texts):
        print(f"--- chip {i}: {elfs[i]}\n{t}")
    print("--- Renode:", *sorted(set(re.findall(r"\[(?:WARNING|ERROR)\] ([^\n]*)", out)))[:25], sep="\n    ")
    sent = re.findall(r"^0x([0-9A-Fa-f]{8})\s*$", out, re.M)
    print(f"{int(sent[-1], 16) if sent else '?'} packets, {wall:.1f} s for {argv[1]} simulated")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
