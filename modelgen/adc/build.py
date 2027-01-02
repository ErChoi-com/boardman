"""Build a chip's ADC from its recipe: put a BoardmanAdc block in place of the generated model's ADC block.

    python3 -I build.py <recipe.json> <generated .repl> <out .repl> [name=base:size ...] [inside=timer,rcc]

The optional name=base:size arguments set a memory block's place and size (the generated models carry
synthetic memory sized for the interrupt test; the chip's own sizes come from its datasheet).

The block keeps the generated block's IRQ lines and its address, and gets the recipe's DMA request line. The
recipe is checked first (check_recipe.py); a recipe with faults is not built. Nothing is chosen here.
"""
import json
import os
import re
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "gen"))
import check_recipe  # noqa: E402
import parts  # noqa: E402
from newchip import drop_block  # noqa: E402


def block(text, name):
    for b in re.split(r"\n\s*\n", text):
        if re.match(rf"^(?:[ \t]*//[^\n]*\n)*{name}\s*:", b):
            return b
    return None


def build(recipe_path, repl_text, svd_root, manual_dir, faults_ok=False):
    faults, _ = check_recipe.check(recipe_path, svd_root, manual_dir)
    if faults and not faults_ok:
        raise SystemExit("the recipe has faults; run check_recipe.py:\n  " + "\n  ".join(faults))
    with open(recipe_path, encoding="utf-8") as f:
        rc = json.load(f)
    name = rc["svd_peripheral"].lower()
    old = block(repl_text, name)
    if old is None:
        raise SystemExit(f"the model has no block named {name}")
    at = re.search(rf"^{name}\s*:\s*[\w.]+\s*@\s*sysbus\s*<?\s*(0x[0-9A-Fa-f]+)", old, re.M)
    if not at:
        raise SystemExit(f"cannot read {name}'s address")
    irqs = [ln.strip() for ln in old.splitlines() if re.match(r"\s*(IRQ\s*)?->", ln)]
    lines = [f"// needs: kicad_mcp/data/renode/BoardmanAdc.cs",
             f"// The ADC built from {os.path.basename(recipe_path)} (modelgen/adc).",
             f"{name}: Analog.BoardmanAdc @ sysbus {at.group(1)}",
             f'    recipe: "{Path(recipe_path).resolve().as_posix()}"']
    for ln in irqs:
        lines.append("    " + (ln if ln.startswith("IRQ") else "IRQ " + ln))
    dr = rc.get("dma_request")
    if dr:
        lines.append(f"    DMARequest -> {dr['to']}@{dr['number']}")
        if "second" in dr:
            lines.append(f"    DMARequest2 -> {dr['to']}@{dr['second']}")
    return drop_block(repl_text, name).rstrip() + "\n\n" + "\n".join(lines) + "\n"


def set_memory(text, specs):
    for spec in specs:
        name, rest = spec.split("=")
        base, size = rest.split(":")
        new = f"{name}: Memory.MappedMemory @ sysbus {base}\n    size: {size}"
        old = block(text, name)
        # in place: dropping the block would also prune what refers to it (the flash controller's 'flash')
        text = text.replace(old, new) if old else new + "\n\n" + text
    return text


def main(argv):
    argv, inside = parts.chosen(argv)
    recipe, repl, out = argv[1:4]
    svd_root = os.environ.get("SVD_ROOT", os.path.join(HERE, "..", "dl"))
    manual_dir = os.environ.get("MANUALS", os.path.join(HERE, "..", "..", "tests", "data", "modelgen_adc", "manuals"))
    parts.write(out, set_memory(build(recipe, parts.whole(repl), svd_root, manual_dir), argv[4:]), inside)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
