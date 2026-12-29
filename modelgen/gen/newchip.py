"""A Renode model for a chip Renode does not ship: its SVD (or one drafted from its reference manual by
pdf2svd.py) gives the peripherals, every shipped chip paired in pairs.tsv is an example to match them
against, and newchips.json gives what only the datasheet says (the core, flash and RAM).

The model is loaded in headless Renode. A block whose construction fails is left out and the load is
tried again, so one bad block does not lose the chip; every block left out this way is reported.

usage: python -I newchip.py <renode dir> <pairs.tsv> <newchips.json> <out dir> [chips...] [--svd chip=path]
Writes <out>/<chip>.repl, <chip>.log and <out>/newchip.json (per chip: verdict, blocks, classes, gaps)."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import svdrepl as G
G.ENUMS = json.loads((Path(__file__).parent / "enums.json").read_text())
G.PROBE = json.loads((Path(__file__).parent / "class_probe.json").read_text())["chips"]  # noqa: E402
from common import local_path, missing_inputs, read_pairs
from loadcheck import load

MAX_REPAIRS = 12        # blocks a load may drop before the chip counts as not loading


RISCV_PAGE = 0x1000     # Renode's RISC-V cores map memory only in whole 4 KB pages


def memory_text(memory: list[dict], page: int = 1) -> tuple[str, list[str]]:
    """Memory blocks, each size rounded up to a whole page (RISC-V); notes say what grew."""
    out, notes = [], []
    for m in memory:
        size = int(str(m["size"]), 0)
        whole = -(-size // page) * page
        if whole != size:
            notes.append(f"{m['name']}: {size:#x} rounded up to {whole:#x} (whole {page:#x} pages)")
        out += [f"{m['name']}: Memory.MappedMemory @ sysbus {m['base']}", f"    size: {whole:#x}", ""]
    return "\n".join(out), notes


def model_for(spec: dict, known, catalogue, svd: Path | None = None) -> tuple[dict, list[str], str]:
    """(model, SVD peripherals left out, repl text) for one chip spec."""
    svd = Path(svd) if svd else local_path(spec["svd"])
    reserved = {m["name"]: "Memory.MappedMemory" for m in spec["memory"]}
    model, missing = G.generate(svd, known, catalogue, reserved=reserved, core=spec.get("core"),
                                manual=spec.get("reference_manual"))
    riscv = bool(G.RISCV_NAME.match((spec.get("core") or "").strip()))
    mem, model["memory_notes"] = memory_text(spec["memory"], RISCV_PAGE if riscv else 1)
    text = mem + "\n" + G.repl_text(model)
    text, _ = G.prune_dangling(text)
    return model, missing, text


def block_at(text: str, line_no: int) -> str | None:
    """Name of the block a 1-based line belongs to."""
    lines = text.splitlines()
    for i in range(min(line_no, len(lines)) - 1, -1, -1):
        m = re.match(r"^(\w+)\s*:", lines[i])
        if m and not lines[i].startswith(" "):
            return m.group(1)
    return None


def drop_block(text: str, name: str) -> str:
    blocks = [b for b in re.split(r"\n\s*\n", text)    # a block's text may start with its comment lines
              if b.strip() and not re.match(rf"^(?:[ \t]*//[^\n]*\n)*{name}\s*:", b)]
    out, _ = G.prune_dangling("\n\n".join(blocks) + "\n")
    return out


def culprit(text: str, log: str) -> str | None:
    """The generated block a failed load blames: the block at the error's line, else (when Renode
    crashed while wiring, with no line) the block of the class it could not cast, or the block
    whose property names a variable that does not exist."""
    at = re.findall(r"At [^\n]*:(\d+):\d+", log)
    if at:
        return block_at(text, int(at[0]))
    cast = re.search(r"Unable to cast object of type '[\w.]*?\.(\w+)'", log)
    if cast:
        m = re.search(rf"^(\w+)\s*:\s*[\w.]*\b{cast.group(1)}\b", text, re.M)
        if m:
            return m.group(1)
    ref = re.search(r"No variable from reference '\[ReferenceValue: (\w+)\]'", log)
    if ref:
        for i, line in enumerate(text.splitlines(), 1):
            if re.search(rf"\b{ref.group(1)}\b", line) and not re.match(rf"^{ref.group(1)}\s*:", line):
                return block_at(text, i)
    return None


def load_with_repairs(R: Path, text: str, repl: Path, log: Path, keep=("cpu", "nvic")) -> tuple[str, str, list]:
    """Load; on an error at a generated block, leave that block out and load again.
    Returns (verdict, final text, [(block, error)])."""
    dropped = []
    for _ in range(MAX_REPAIRS + 1):
        repl.write_text(text, encoding="utf-8")
        verdict = load(R, repl, log)
        if verdict == "LOADS":
            return verdict, text, dropped
        name = culprit(text, log.read_text(encoding="utf-8", errors="replace"))
        if not name or name in keep:
            return verdict, text, dropped
        dropped.append((name, verdict))
        text = drop_block(text, name)
    return verdict, text, dropped


def classes(text: str) -> dict:
    """{block: Renode class} in a repl text."""
    return {m.group(1): m.group(2) for m in re.finditer(r"^(\w+)\s*:\s*([\w.]+)\s*@", text, re.M)}


# a Renode class written for one register layout of a block that ST gave a new one later: (a register that only the new layout has, what
# that means). Names from ST's reference manuals, the classes' layouts from Renode's sources
OLD_LAYOUT = {"I2C.STM32F1_I2C": ("TIMINGR", "no part on the bus answers"), "UART.STM32_UART": ("ISR", "nothing is sent or received"),
              "SPI.STM32SPI": ("CFG1", "nothing is sent or received")}


def not_modelled(text: str, svd: dict) -> list[str]:
    """What a model that loads still can't do, told from its own text and the chip's SVD (G.read_svd's)."""
    at = {p["base"]: {G._unprefixed(r, n, p.get("group")) for r in p["regs"] if "." not in r} for n, p in svd["peripherals"].items()}
    wrong: dict = {}
    fixed: dict = {}
    for m in re.finditer(r"^(\w+)\s*:\s*([\w.]+)\s*@\s*sysbus\s*<?\s*(0x[0-9A-Fa-f]+)[^\n]*\n((?:[ \t]+[^\n]*\n)*)", text, re.M):
        name, cls, base, body = m[1], m[2], int(m[3], 16), m[4]
        if cls in OLD_LAYOUT and OLD_LAYOUT[cls][0] in at.get(base, ()):
            wrong.setdefault(cls, []).append(name)
        if cls == "Timers.STM32_Timer" and (hz := re.search(r"^\s+frequency:\s*(\d+)", body, re.M)):
            fixed.setdefault(int(hz[1]), []).append(name)
    out = [f"{', '.join(names)}: not modelled. {cls} has another register layout than this chip's (which has {OLD_LAYOUT[cls][0]}): {OLD_LAYOUT[cls][1]}"
           for cls, names in wrong.items()]
    out += [f"{', '.join(names)}: count at a fixed {hz / 1e6:g} MHz, taken from a chip that Renode ships, whatever this one's clock is" for hz, names in fixed.items()]
    if m := re.search(r"^// (systickFrequency not set [^\n]*)", text, re.M):
        out.append(m[1])
    return out


def run(R, pairs, specs, out, chips=(), svd_override=None):
    R, out = Path(R).resolve(), Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    cat = json.loads((Path(__file__).parent / "classes.json").read_text())
    wanted = [s for s in json.loads(Path(specs).read_text())["chips"] if not chips or s["chip"] in chips]
    paired = read_pairs(pairs, R / "platforms" / "cpus")
    if gone := missing_inputs([s for _, s in paired] + [(svd_override or {}).get(s["chip"]) or local_path(s["svd"]) for s in wanted]):
        sys.exit(gone)
    known = G.learn(paired)
    report = {}
    for spec in wanted:
        svd = (svd_override or {}).get(spec["chip"])
        model, missing, text = model_for(spec, known, cat, svd)
        verdict, text, dropped = load_with_repairs(R, text, out / f"{spec['chip']}.repl", out / f"{spec['chip']}.log")
        got, read = classes(text), G.read_svd(Path(svd) if svd else local_path(spec["svd"]))
        report[spec["chip"]] = {
            "verdict": verdict, "svd": str(svd or spec["svd"]),
            "svd_peripherals": len(read["peripherals"]),
            "blocks": {n: c for n, c in got.items() if not c.startswith(("Memory.", "CPU.", "IRQControllers.NVIC"))},
            "left_out": missing, "dropped_at_load": [{"block": b, "error": e} for b, e in dropped],
            "irqs_dropped": model.get("irqs_dropped", 0), "notes": not_modelled(text, read) + model.get("notes", []) + model.get("memory_notes", [])}
        r = report[spec["chip"]]
        print(f"{spec['chip']:10s} {verdict[:90]}  blocks {len(r['blocks'])}, left out {len(missing)}, "
              f"dropped at load {len(dropped)}, irq lines dropped {r['irqs_dropped']}, notes {len(r['notes'])}", flush=True)
    (out / "newchip.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def main(argv):
    pos, over = [], {}
    it = iter(argv)
    for a in it:
        if a == "--svd":
            c, _, p = next(it).partition("=")
            over[c] = p
        else:
            pos.append(a)
    R, pairs, specs, out, *chips = pos
    run(R, pairs, specs, out, chips, over)


if __name__ == "__main__":
    main(sys.argv[1:])
