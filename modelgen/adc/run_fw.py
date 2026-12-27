"""Run firmware on a model in Renode and read its result words.

    python3 -I run_fw.py <repl> <elf> <adc block> <results address> <words> <seconds> ch=volts...

Prints one line per word: index and value (hex). Every kicad_mcp/data/renode/Boardman*.cs is included, as
the run_firmware tool does. The ADC block must have SetChannelVolts (BoardmanAdc); for a model whose ADC is
one of Renode's classes, give the channel voltages as 'renode:' + ch=volts and they are fed with Renode's
own per-channel sources (sysbus.<adc>.<adc>-channelN Volts) where the class has them, else FeedSample.
"""
import glob
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CS = sorted(glob.glob(os.path.join(HERE, "..", "..", "kicad_mcp", "data", "renode", "Boardman*.cs")))


def run(repl, elf, adc, addr, words, seconds, volts, renode=None, feed="boardman", extra=""):
    if not renode and "RENODE" not in os.environ:
        raise SystemExit("set RENODE to the Renode folder")
    renode = renode or os.path.join(os.environ["RENODE"], "renode")
    lines = [f"include @{os.path.abspath(c)}" for c in CS]
    lines += ["mach create", f"machine LoadPlatformDescription @{os.path.abspath(repl)}",
              f"sysbus LoadELF @{os.path.abspath(elf)}"]
    for ch, v in volts.items():
        if feed == "boardman":
            lines.append(f"{adc} SetChannelVolts {ch} {v}")
        elif feed == "channel":
            lines.append(f"{adc}.{adc}-channel{ch} Volts {v}")
        elif feed == "feedsample":
            lines.append(f"{adc} FeedSample {int(round(v / 3.3 * 4095))} {ch} -1")
        elif feed == "setvoltage":
            lines.append(f"{adc} SetVoltage {int(round(v * 1000))} {ch}")
    lines += [extra] if extra else []
    lines += [f'emulation RunFor "{seconds}"']
    lines += [f"sysbus ReadDoubleWord {addr + 4 * i:#x}" for i in range(words)]
    lines += ["quit"]
    with tempfile.NamedTemporaryFile("w", suffix=".resc", delete=False) as f:
        f.write("\n".join(lines) + "\n")
        resc = f.name
    try:
        out = subprocess.run([renode, "--disable-gui", "--plain", "--console", resc], capture_output=True,
                             input="quit\n", text=True,       # a script that fails leaves Renode at its prompt
                             timeout=float(os.environ.get('RUN_TIMEOUT', 600))).stdout
    finally:
        os.unlink(resc)
    vals = re.findall(r"^(0x[0-9A-Fa-f]{8})\s*$", out, re.M)
    if len(vals) < words:
        raise RuntimeError("Renode did not print every word:\n" + out[-3000:])
    return [int(v, 16) for v in vals[-words:]], out


def main(argv):
    repl, elf, adc, addr, words, seconds = argv[1:7]
    feed = "boardman"
    volts = {}
    for a in argv[7:]:
        if a.startswith("feed="):
            feed = a[5:]
            continue
        ch, v = a.split("=")
        volts[int(ch)] = float(v)
    vals, out = run(repl, elf, adc, int(addr, 0), int(words), seconds, volts, feed=feed)
    for i, v in enumerate(vals):
        print(f"{i:3d} 0x{v:08X} {v}")
    warn = sorted(set(re.findall(r"\[WARNING\] (" + re.escape(adc) + r"[^\n]*)", out)))
    for w in warn[:40]:
        print("log:", w)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
