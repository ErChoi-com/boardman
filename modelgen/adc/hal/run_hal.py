"""Run ST's unmodified HAL (hal/g431/main.c) on the G431 model with the recipe-built ADC, and judge it.

    python3 -I run_hal.py <HAL dir> <generated stm32g431.repl> <work dir> [today]

'today' runs it on the generated model's own ADC class instead (today's generator, the comparison).
The harness changes two things in the generated model that are not the ADC, each a generator fault the
report lists: the DMAMUX -> DMA wiring (run_tests.DMAMUX_WIRING) and the NVIC's SysTick frequency, which the
generated model leaves unset (the HAL's millisecond tick then runs far too fast). It is set to 16 MHz: HSI16
is the system clock after reset (RM0440 §7.2 p.272), which main.c does not change.
Memory: flash 128 KB, SRAM 22 KB (SRAM1 16 KB + SRAM2 6 KB, contiguous) for the STM32G431KB.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ADC = os.path.dirname(HERE)
sys.path.insert(0, ADC)
import build as B  # noqa: E402
import run_fw  # noqa: E402
import run_tests as T  # noqa: E402

VOLTS = {1: 0.5, 2: 1.5, 3: 2.5}


def expected():
    """g431/expected.json: written from the HAL sources and RM0440 by the agent that wrote the tests, not by the
    module's author."""
    import json
    with open(os.path.join(HERE, "g431", "expected.json")) as f:
        return json.load(f)


def main(argv):
    hal, gen, work = argv[1:4]
    today = len(argv) > 4 and argv[4] == "today"
    os.makedirs(work, exist_ok=True)
    elf = os.path.join(work, "g431_hal.elf")
    subprocess.run([os.path.join(HERE, "g431", "build.sh"), hal, elf], check=True, capture_output=True)
    text = open(gen).read()
    if not today:
        text = B.build(os.path.join(ADC, "recipes", "stm32g431.json"), text,
                       os.environ.get("SVD_ROOT", os.path.join(ADC, "..", "dl")),
                       os.environ.get("MANUALS", "/home/user/dl/st_rm/txt"))
    text = B.set_memory(text, ["flash=0x08000000:0x20000", "sram=0x20000000:0x5800"])
    b = B.block(text, "dmamux")
    kept = [ln for ln in b.splitlines() if not re.match(r"\s*\[[\d-]+\]\s*->", ln)]
    text = text.replace(b, "\n".join(kept + ["    " + w for w in T.DMAMUX_WIRING["g431"][0]]))
    nv = B.block(text, "nvic")
    text = text.replace(nv, nv.rstrip() + "\n    systickFrequency: 16000000")
    repl = os.path.join(work, f"g431_hal.{'today' if today else 'recipe'}.repl")
    open(repl, "w").write(text)
    vals, out = run_fw.run(repl, elf, "adc1", 0x20002000, 20, "0.2", VOLTS,
                           feed="channel" if today else "tracewright")
    counts = {"passed": 0, "FAILED": 0, "not judged": 0}
    for r in expected()["results"]:
        v = T.judge(r, vals[r["word"]])
        counts[v] += 1
        print(f"{r['word']:3d} {r['name']:28s} got 0x{vals[r['word']]:08X} expected {r['expect']}  {v}")
    print(f"HAL on g431 {'today' if today else 'recipe'}: {counts['passed']} passed, {counts['FAILED']} failed, "
          f"{counts['not judged']} not judged")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
