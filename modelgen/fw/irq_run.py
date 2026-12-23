"""Run fw/irq.c on Renode models: a timer interrupt, a USART byte received under interrupt, a button on PA0
through EXTI line 0, and the port select: with EXTICR giving line 1 to port B, PA1 must not fire it and PB1
must, once. Then the EXTI's own rules: a rising edge is filed as rising (G0/C0 style), releasing PA0 (a
falling edge, no falling trigger) adds nothing, and line 2 (PA2), triggered but masked, never interrupts.
A repl's `// needs: <file>.cs` lines are compiled first (`include @`), relative to the repl.
usage: RENODE=<renode binary> [PLANT=1] python -I irq_run.py <out dir> <name>=<repl> ...
PLANT=1 also runs each model with a planted fault (plant()), which must fail.
A name is a CHIPS key; its repl is a generated model (newchip.py) or a shipped one (the control: the same
firmware on a model Renode ships for a chip of the same register layout must pass, or the firmware is
wrong, not the model). Prints per model: timer, usart (and the byte), exti counts, and a verdict per item.
IRQ numbers are the vendor SVD's (TIM2/TIM3, USART1, EXTI0 or EXTI0_1); register offsets are the reference
manual's, in irq.c."""
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gen"))
import svdrepl as G  # noqa: E402
RENODE = os.environ.get("RENODE", "renode")
RCC_G4 = ("-DRCC_GPIOA=0x4002104Cu -DRCC_GPIOA_BIT=3u -DRCC_TIM=0x40021058u -DRCC_TIM_BIT=1u "
          "-DRCC_USART=0x40021060u -DRCC_USART_BIT=0x4000u -DRCC_SYSCFG=0x40021060u -DRCC_SYSCFG_BIT=1u")
RCC_C0 = ("-DRCC_GPIOA=0x40021034u -DRCC_GPIOA_BIT=3u -DRCC_TIM=0x4002103Cu -DRCC_TIM_BIT=2u "
          "-DRCC_USART=0x40021040u -DRCC_USART_BIT=0x4000u")
# name: (cpu, code base, code size, ram base, ram size, timer, usart, defines)
CHIPS = {
    # STM32G431 (RM0440): TIM2 IRQ 28, USART1 IRQ 37, EXTI0 IRQ 6, EXTI1 IRQ 7, EXTI2 IRQ 8 (STM32G431.svd)
    "stm32g431": ("cortex-m4", 0x08000000, 0x20000, 0x20000000, 0x8000, "timer2", "usart1",
                  "-DGPIOA=0x48000000u -DTIM=0x40000000u -DTIM_IRQ=28 -DUSART=0x40013800u -DUSART_IRQ=37 -DEXTI=0x40010400u "
                  "-DEXTI_IRQ=6 -DEXTI1_IRQ=7 -DEXTI2_IRQ=8 -DEXTI_F4 -DSYSCFG=0x40010000u " + RCC_G4),
    # STM32C011 (RM0490): TIM3 IRQ 16, USART1 IRQ 27, EXTI0_1 IRQ 5, EXTI2_3 IRQ 6 (STM32C011.svd)
    "stm32c011": ("cortex-m0plus", 0x08000000, 0x8000, 0x20000000, 0x1800, "timer3", "usart1",
                  "-DGPIOA=0x50000000u -DTIM=0x40000400u -DTIM_IRQ=16 -DUSART=0x40013800u -DUSART_IRQ=27 -DEXTI=0x40021800u "
                  "-DEXTI_IRQ=5 -DEXTI1_IRQ=5 -DEXTI2_IRQ=6 -DEXTI_G0 " + RCC_C0),
    # control: Renode's shipped STM32F746 (RM0385): the same F4-style EXTI behind SYSCFG and an F7 USART.
    # TIM2 IRQ 28, USART1 IRQ 37, EXTI0 IRQ 6, EXTI1 IRQ 7, EXTI2 IRQ 8 (STM32F746.svd)
    "stm32f746": ("cortex-m7", 0x08000000, 0x100000, 0x20010000, 0x40000, "timer2", "usart1",
                  "-DGPIOA=0x40020000u -DTIM=0x40000000u -DTIM_IRQ=28 -DUSART=0x40011000u -DUSART_IRQ=37 -DEXTI=0x40013C00u "
                  "-DEXTI_IRQ=6 -DEXTI1_IRQ=7 -DEXTI2_IRQ=8 -DEXTI_F4 -DSYSCFG=0x40013800u"),
    # STM32H7 (RM0433, H743): TIM2 0x40000000 IRQ 28, USART1 0x40011000 IRQ 37, EXTI 0x58000000 with EXTI0-2 IRQ
    # 6-8 (Table 147); GPIOA 0x58020000, GPIOB 0x58020400, SYSCFG 0x58000400 (Table 8); RCC 0x58024400:
    # AHB4ENR 0x0E0 GPIOAEN/GPIOBEN bits 0-1, APB1LENR 0x0E8 TIM2EN bit 0, APB2ENR 0x0F0 USART1EN bit 4, APB4ENR
    # 0x0F4 SYSCFGEN bit 1 (8.7.43-48). Its F7-style USART (CR1 0x00, RDR 0x24).
    "stm32h7": ("cortex-m7", 0x08000000, 0x100000, 0x24000000, 0x80000, "timer2", "usart1",
                "-DGPIOA=0x58020000u -DTIM=0x40000000u -DTIM_IRQ=28 -DUSART=0x40011000u -DUSART_IRQ=37 "
                "-DEXTI=0x58000000u -DEXTI_IRQ=6 -DEXTI1_IRQ=7 -DEXTI2_IRQ=8 -DEXTI_H7 -DSYSCFG=0x58000400u "
                "-DRCC_GPIOA=0x580244E0u -DRCC_GPIOA_BIT=3u -DRCC_TIM=0x580244E8u -DRCC_TIM_BIT=1u "
                "-DRCC_USART=0x580244F0u -DRCC_USART_BIT=0x10u -DRCC_SYSCFG=0x580244F4u -DRCC_SYSCFG_BIT=2u"),
    # control: Renode's shipped STM32F4 (RM0090, STM32F407): F4 USART, the EXTICR in SYSCFG.
    # TIM2 IRQ 28, USART1 IRQ 37, EXTI0 IRQ 6, EXTI1 IRQ 7, EXTI2 IRQ 8 (STM32F407.svd)
    "stm32f4": ("cortex-m4", 0x08000000, 0x100000, 0x20000000, 0x20000, "timer2", "usart1",
                "-DGPIOA=0x40020000u -DTIM=0x40000000u -DTIM_IRQ=28 -DUSART=0x40011000u -DUSART_IRQ=37 -DUSART_F4 "
                "-DEXTI=0x40013C00u -DEXTI_IRQ=6 -DEXTI1_IRQ=7 -DEXTI2_IRQ=8 -DEXTI_F4 -DSYSCFG=0x40013800u"),
}


def build(name, out):
    cpu, cb, cs, rb, rs, _, _, defs = CHIPS[name]
    out.mkdir(parents=True, exist_ok=True)
    ld = (HERE / "link.ld.in").read_text().replace("CODE_BASE", hex(cb)).replace("CODE_SIZE", hex(cs)) \
        .replace("RAM_BASE", hex(rb)).replace("RAM_SIZE", hex(rs))
    (out / "link.ld").write_text(ld)
    elf = out / "irq.elf"
    subprocess.run(["arm-none-eabi-gcc", f"-mcpu={cpu}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib",
                    "-nostartfiles", f"-DRAM_BASE={hex(rb)}u", *defs.split(), "-T", str(out / "link.ld"),
                    "-o", str(elf), str(HERE / "irq.c"), "-lgcc"], check=True)
    return elf


def verdicts(got: dict, g0: bool) -> dict:
    """The seven items from what the firmware counted. Item 4 applies only to an EXTI with separate rising and
    falling pending registers (g0: the C0/G0 layout); with one PR (F4 layout) there is nothing to file it in, so
    None (n/a). The masked-line item needs both halves: quiet while masked AND one count once unmasked (the
    positive control: a model with no line 2 interrupt at all stays quiet too)."""
    ok = got["booted"]
    return {"timer interrupt": ok and got["timer"] > 0,
            "usart rx interrupt": ok and got["usart"] == 2 and got["byte"] == 0x42,
            "exti button PA0 on line 0": ok and got["exti0_before_release"] == 1,
            "rising edge filed in RPR1, not FPR1": (ok and got["rising_edge_in_FPR1"] == 0) if g0 else None,
            "release (falling edge, no falling trigger) ignored": ok and got["exti0_before_release"] == 1
                                                                  and got["exti0"] == 1,
            "masked line 2 (PA2) quiet, fires once unmasked": ok and got["masked_line2"] == 0
                                                               and got["line2_unmasked"] == 1,
            "exti line 1 from port B only (PA1 ignored, PB1 taken)": ok and got["exti1_after_pa1"] == 0
                                                                     and got["exti1"] == 1}


def run(name, repl, outdir, ports=("gpioPortA", "gpioPortB")):
    cpu, cb, cs, rb, rs, tim, usart, _ = CHIPS[name]
    pa, pb = ports
    out = pathlib.Path(outdir) / name
    elf = build(name, out)
    reads = "; ".join(f'echo "R{i}"; sysbus ReadDoubleWord {hex(rb + 0x100 + 4 * i)}' for i in range(8))
    needs = G.needs(repl)
    script = ("".join(f"include @{n}; " for n in needs) +
              f"mach create; machine LoadPlatformDescription @{repl}; sysbus LoadELF @{elf}; "
              f"cpu VectorTableOffset {hex(cb)}; logLevel 3; "   # errors only: an INFO line can split an echo
              f'emulation RunFor "0.01"; sysbus.{usart} WriteChar 0x41; emulation RunFor "0.01"; '
              f'sysbus.{pa} OnGPIO 0 true; emulation RunFor "0.01"; sysbus.{pa} OnGPIO 1 true; '
              f'emulation RunFor "0.01"; echo "PA1"; sysbus ReadDoubleWord {hex(rb + 0x114)}; '
              f'sysbus.{pb} OnGPIO 1 true; emulation RunFor "0.01"; echo "L0"; sysbus ReadDoubleWord {hex(rb + 0x110)}; '
              f'sysbus.{pa} OnGPIO 2 true; emulation RunFor "0.01"; '
              f'sysbus.{pa} OnGPIO 0 false; emulation RunFor "0.01"; echo "M2"; sysbus ReadDoubleWord {hex(rb + 0x11C)}; '
              f'sysbus.{usart} WriteChar 0x42; emulation RunFor "0.01"; sysbus.{pa} OnGPIO 2 false; '
              f'emulation RunFor "0.01"; sysbus.{pa} OnGPIO 2 true; emulation RunFor "0.01"; {reads}; quit')
    p = subprocess.run(["timeout", "180", RENODE, "--disable-gui", "--plain", "--console", "-e", script],
                       capture_output=True, text=True)
    (out / "renode.log").write_text(p.stdout + p.stderr)
    bad = next((ln for ln in p.stdout.splitlines() if "No such command or device" in ln), None)
    if bad:                                      # the script stopped there: every later item would read FAILED
        raise RuntimeError(f"the test script stopped: {bad.strip()}")
    vals, lines = {}, p.stdout.splitlines()
    for i, ln in enumerate(lines):
        m = re.fullmatch(r"\s*R(\d+)\s*", ln)
        if m:
            for nxt in lines[i + 1:i + 4]:
                v = re.search(r"0x[0-9A-Fa-f]+", nxt)
                if v:
                    vals[int(m.group(1))] = int(v.group(0), 16)
                    break
    def read(label):
        return next((int(v.group(0), 16) for i, ln in enumerate(lines) if ln.strip() == label
                     for nxt in lines[i + 1:i + 4] for v in [re.search(r"0x[0-9A-Fa-f]+", nxt)] if v), None)
    pa1, line0_pressed, masked = read("PA1"), read("L0"), read("M2")
    got = {"booted": vals.get(0) == 0xD0D0, "timer": vals.get(1, 0), "usart": vals.get(2, 0),
           "byte": vals.get(3, 0), "exti0": vals.get(4, 0), "exti1": vals.get(5, 0), "exti1_after_pa1": pa1,
           "rising_edge_in_FPR1": vals.get(6, 0), "exti0_before_release": line0_pressed,
           "masked_line2": masked, "line2_unmasked": vals.get(7, 0)}
    verdict = verdicts(got, "-DEXTI_G0" in CHIPS[name][7])
    errs = sorted(set(re.findall(r"(?:error|Error)[^\n]{0,160}", p.stdout + p.stderr)))[:5]
    return got, verdict, errs


def plant(name, repl, outdir):
    """The model with a planted fault: each EXTI output wired straight to an NVIC line moved to a line no
    handler of the firmware serves (above every line it enables). Moving output 0 alone shows nothing: line 1's
    handler (the same one) also counts a pending line 0, as on the chip. The button items must then fail.
    None if the EXTI wires no output straight to the NVIC (nothing to move)."""
    defs = CHIPS[name][7]
    used = [int(v) for v in re.findall(r"-D\w+_IRQ=(\d+)", defs)]
    text = pathlib.Path(repl).read_text()
    m = re.search(r"^exti\b[^\n]*\n((?:[ \t]+[^\n]*\n)*)", text, re.M)
    if not m:
        return None
    body = m.group(1)
    free = iter(range(max(used) + 1, 1000))      # a handler of line 1 also counts a pending line 0, so every
    new = re.sub(r"^(\s*\d+ -> )nvic@\d+", lambda x: f"{x.group(1)}nvic@{next(free)}", body, flags=re.M)   # one moves
    if new == body:
        return None
    out = pathlib.Path(outdir) / f"{name}.planted.repl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text[:m.start(1)] + new + text[m.end(1):])
    return out


if __name__ == "__main__":
    outdir = sys.argv[1]
    for arg in sys.argv[2:]:
        name, repl = arg.split("=", 1)
        got, verdict, errs = run(name, repl, outdir)
        print(name, repl, got, {k: "n/a" if v is None else "passed" if v else "FAILED" for k, v in verdict.items()}, errs)
        if os.environ.get("PLANT"):
            bad = plant(name, repl, outdir)
            if bad is None:
                print("  planted: n/a (no `n -> nvic@` on the EXTI)")
                continue
            got, verdict, _ = run(name, str(bad), pathlib.Path(outdir) / "planted")
            caught = got["booted"] and not verdict["exti button PA0 on line 0"]
            print(f"  planted (EXTI outputs -> NVIC lines with no handler): {'caught' if caught else 'MISSED'}",
                  {k: "n/a" if v is None else "passed" if v else "FAILED" for k, v in verdict.items()})
