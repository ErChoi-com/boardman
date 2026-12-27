"""Run fw/rcc.c (an STM32L1 clock setup, RM0038) on Renode models: ready flags follow their enables, the
switch status follows the switch. Every number is the manual's (fw/rcc.c).
PLANT=1 also runs each model with a planted fault: the RCC's rule that HSIRDY follows HSION removed (its `follows`
item 0x0:0>1). The planted run must fail.
usage: RENODE=<renode binary> [PLANT=1] [FAMILY_MEMORY=1] python -I rcc_run.py <out dir> <name>=<repl> ..."""
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gen"))
import svdrepl as G  # noqa: E402
RENODE = os.environ.get("RENODE", "renode")

# STM32L151 (RM0038): Cortex-M3; flash 0x08000000, SRAM 0x20000000 (Table 5). FAMILY_MEMORY=1: the memory
# familychips.json puts in its models (16 KB flash, 8 KB SRAM at the same bases).
CHIPS = {"stm32l151": ("cortex-m3", 0x08000000, 0x40000, 0x20000000, 0x8000)}
STEPS = ["MSI ready at reset, SWS = MSI", "HSIRDY after HSION", "SWS = HSI after SW = HSI", "LSIRDY after LSION",
         "PLLRDY after PLLON", "PLLRDY clear after PLLON off", "HSERDY not writable by firmware"]


def chip(name):
    cpu, cb, cs, rb, rs = CHIPS[name]
    return (cpu, cb, 0x4000, rb, 0x2000) if os.environ.get("FAMILY_MEMORY") else CHIPS[name]


def build(name, out):
    cpu, cb, cs, rb, rs = chip(name)
    out.mkdir(parents=True, exist_ok=True)
    ld = (HERE / "link.ld.in").read_text().replace("CODE_BASE", hex(cb)).replace("CODE_SIZE", hex(cs)) \
        .replace("RAM_BASE", hex(rb)).replace("RAM_SIZE", hex(rs))
    (out / "link.ld").write_text(ld)
    elf = out / "rcc.elf"
    subprocess.run(["arm-none-eabi-gcc", f"-mcpu={cpu}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib",
                    "-nostartfiles", f"-DRAM_BASE={hex(rb)}u", "-T", str(out / "link.ld"), "-o", str(elf),
                    str(HERE / "rcc.c"), "-lgcc"], check=True)
    return elf


def run(name, repl, outdir):
    cpu, cb, cs, rb, rs = chip(name)
    out = pathlib.Path(outdir) / name
    elf = build(name, out)
    reads = "; ".join(f'echo "R{i}"; sysbus ReadDoubleWord {hex(rb + 0x100 + 4 * i)}' for i in range(8))
    script = ("".join(f"include @{n}; " for n in G.needs(repl)) +
              f"mach create; machine LoadPlatformDescription @{repl}; sysbus LoadELF @{elf}; "
              f'cpu VectorTableOffset {hex(cb)}; logLevel 3; emulation RunFor "0.5"; {reads}; quit')
    p = subprocess.run(["timeout", "600", RENODE, "--disable-gui", "--plain", "--console", "-e", script],
                       capture_output=True, text=True)
    (out / "renode.log").write_text(p.stdout + p.stderr)
    vals, lines = {}, p.stdout.splitlines()
    for i, ln in enumerate(lines):
        m = re.fullmatch(r"\s*R(\d+)\s*", ln)
        if m:
            v = next((re.search(r"0x[0-9A-Fa-f]+", x) for x in lines[i + 1:i + 4] if re.search(r"0x[0-9A-Fa-f]+", x)), None)
            if v:
                vals[int(m.group(1))] = int(v.group(0), 16)
    ok = vals.get(0) == 0xD0D0
    verdict = {"booted": ok, **{s: ok and vals.get(i + 1) == 1 for i, s in enumerate(STEPS)}}
    errs = sorted(set(re.findall(r"(?:error|Error)[^\n]{0,160}", p.stdout + p.stderr)))[:5]
    return verdict, errs


def plant(name, repl, outdir):
    """The RCC's first follow rule (CR: HSIRDY follows HSION) removed; None if the RCC has no such argument."""
    text = pathlib.Path(repl).read_text()
    m = re.search(r'^([ \t]+follows:\s*")([^"]*)"', text, re.M)
    items = m.group(2).split(";") if m else []
    if "0x0:0>1" not in items:
        return None
    rest = ";".join(i for i in items if i != "0x0:0>1")
    out = pathlib.Path(outdir) / f"{name}.planted.repl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text[:m.start(2)] + rest + text[m.end(2):])
    return out


def show(v):
    return {k: "passed" if x else "FAILED" for k, x in v.items()}


if __name__ == "__main__":
    outdir = sys.argv[1]
    for arg in sys.argv[2:]:
        name, repl = arg.split("=", 1)
        verdict, errs = run(name, repl, outdir)
        print(name, repl, show(verdict), errs)
        if os.environ.get("PLANT"):
            bad = plant(name, repl, outdir)
            if bad is None:
                print("  planted: n/a (no HSION -> HSIRDY rule)")
                continue
            verdict, _ = run(name, str(bad), pathlib.Path(outdir) / "planted")
            caught = verdict["booted"] and not all(verdict.values())
            print(f"  planted (HSIRDY no longer follows HSION): {'caught' if caught else 'MISSED'}", show(verdict))
