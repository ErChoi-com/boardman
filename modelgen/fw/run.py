"""Build modelgen/fw/test.c for each new chip and run it on that chip's generated model in Renode.
usage: RENODE=<renode binary> python -I run.py <models dir (newchip.py output)> [chips...]
Prints, per chip, the results the firmware left in RAM, what the UART printed and Renode's unhandled accesses."""
import os, subprocess, sys, re, pathlib
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gen"))
import svdrepl as G  # noqa: E402
RENODE = os.environ.get("RENODE", "renode")
NC = None
CHIPS = {
 "stm32c011": ("arm", "cortex-m0plus", 0x08000000, 0x8000, 0x20000000, 0x1800, "usart1",
               "-DSTM32_NEW -DGPIOA=0x50000000 -DTIM=0x40012C00 -DADC_F0=0x40012400 -DUSART_F7=0x40013800"),
 "stm32g431": ("arm", "cortex-m4", 0x08000000, 0x20000, 0x20000000, 0x8000, "usart1",
               "-DSTM32_NEW -DGPIOA=0x48000000 -DTIM=0x40000000 -DADC_G4=0x50000000 -DUSART_F7=0x40013800"),
 "py32f002a": ("arm", "cortex-m0plus", 0x08000000, 0x5000, 0x20000000, 0xC00, "usart1",
               "-DSTM32_NEW -DGPIOA=0x50000000 -DTIM=0x40012C00 -DADC_F0=0x40012400 -DUSART_F1=0x40013800"),
 "rp2040":    ("arm", "cortex-m0plus", 0x20000000, 0x20000, 0x20020000, 0x20000, "uart0", "-DPL011=0x40034000"),
 "lpc845":    ("arm", "cortex-m0plus", 0x00000000, 0x10000, 0x10000000, 0x4000, "usart0",
               "-DCTIMER=0x40038000 -DLPCUSART=0x40064000"),
 "ch32v003":  ("rv32ec_zicsr", "ilp32e", 0x00000000, 0x4000, 0x20000000, 0x800, "usart1",
               "-DGPIOA=0x40011400 -DTIM=0x40000000 -DUSART_F1=0x40013800"),
 "ch32v203":  ("rv32imac_zicsr", "ilp32", 0x00000000, 0x10000, 0x20000000, 0x5000, "usart1",
               "-DGPIOA=0x40010800 -DTIM=0x40000000 -DUSART_F1=0x40013800"),
 "gd32vf103": ("rv32imac_zicsr", "ilp32", 0x08000000, 0x20000, 0x20000000, 0x8000, "usart0",
               "-DGPIOA=0x40010800 -DTIM=0x40000000 -DUSART_F1=0x40013800"),
 "esp32c3":   ("rv32imc_zicsr", "ilp32", 0x40380000, 0x40000, 0x3FC80000, 0x50000, "uart0",
               "-DTIMG=0x6001F000 -DESPUART=0x60000000"),
}
NAMES = ["done", "gpio_odr", "gpio_idr", "tim_a", "tim_b", "adc_eoc", "adc_dr", "uart_ok", "", "gpio_bit"]

def build(chip):
    arch, cpu, cb, cs, rb, rs, uart, defs = CHIPS[chip]
    out = NC / "fw" / chip; out.mkdir(parents=True, exist_ok=True)
    ld = (HERE / "link.ld.in").read_text().replace("CODE_BASE", hex(cb)).replace("CODE_SIZE", hex(cs)) \
        .replace("RAM_BASE", hex(rb)).replace("RAM_SIZE", hex(rs))
    (out / "link.ld").write_text(ld)
    if arch == "arm":
        cc = ["arm-none-eabi-gcc", f"-mcpu={cpu}", "-mthumb"]
    else:
        cc = ["riscv64-unknown-elf-gcc", f"-march={arch}", f"-mabi={cpu}", "-mcmodel=medany"]
    cmd = cc + ["-Os", "-ffreestanding", "-nostdlib", "-nostartfiles", f"-DRAM_BASE={hex(rb)}u", f'-DCHIP="{chip}"',
                *defs.split(), "-T", str(out / "link.ld"), "-o", str(out / "test.elf"), str(HERE / "test.c"), "-lgcc"]
    subprocess.run(cmd, check=True)
    return out / "test.elf"

def run(chip):
    arch, cpu, cb, cs, rb, rs, uart, defs = CHIPS[chip]
    elf = build(chip)
    out = elf.parent
    uart_file = out / "uart.txt"
    uart_file.unlink(missing_ok=True)
    reads = "; ".join(f'echo "R{i}"; sysbus ReadDoubleWord {hex(rb + 0x100 + 4 * i)}' for i in range(10))
    vtor = f"; cpu VectorTableOffset {hex(cb)}" if arch == "arm" else ""
    script = ("".join(f"include @{n}; " for n in G.needs(NC / (chip + ".repl"))) +
              f"mach create; machine LoadPlatformDescription @{NC / (chip + '.repl')}; "
              f"sysbus.{uart} CreateFileBackend @{uart_file} true; sysbus LoadELF @{elf}{vtor}; "
              f'emulation RunFor "0.05"; {reads}; quit')
    p = subprocess.run(["timeout", "120", RENODE, "--disable-gui", "--plain", "--console", "-e", script],
                       capture_output=True, text=True)
    (out / "renode.log").write_text(p.stdout + p.stderr)
    vals, lines = {}, p.stdout.splitlines()
    for i, l in enumerate(lines):
        m = re.fullmatch(r"\s*R(\d+)\s*", l)
        if m:
            for nxt in lines[i + 1:i + 4]:
                v = re.search(r"0x[0-9A-Fa-f]+", nxt)
                if v:
                    vals[int(m.group(1))] = int(v.group(0), 16); break
    unhandled = sorted(set(re.findall(r"[Uu]nhandled (?:read|write)[^\n]*?(0x[0-9A-Fa-f]+)", p.stdout + p.stderr)))
    uart_txt = uart_file.read_text(errors="replace") if uart_file.exists() else ""
    return vals, unhandled, uart_txt

if __name__ == "__main__":
    NC = pathlib.Path(sys.argv[1])
    for chip in sys.argv[2:] or CHIPS:
        vals, unh, u = run(chip)
        r = {NAMES[i]: hex(v) for i, v in vals.items() if NAMES[i]}
        print(chip, r, "uart:", repr(u.strip()), "unhandled:", unh[:8])
