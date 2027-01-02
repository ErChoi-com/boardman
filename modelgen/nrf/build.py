"""Build a Nordic chip's Renode platform from its SVD and its recipe.

    python3 -I build.py <mdk folder> [chip ...] [inside=ecb,ccmaar]       # recipes/<chip>.json -> kicad_mcp/data/renode/chips/<chip>.json and .repl

<mdk folder>: bsp/stable/mdk of NordicSemiconductor/nrfx, which has every chip's SVD. The JSON holds what the models run on: each block's layout, read by layout.py,
and the recipe's own figures. In the .repl, {data} stands for that file's path; boardman fills it in.
The main chip and each kind of block beside it come out in files of their own, chips/<chip>/<part>.repl and .json, which the chip's two files name; inside= says which parts stay in those
two (inside=all: everything). The chip is the same either way: see ../gen/parts.py, which also changes it later, without the SVD.
chips/index.json tells boardman what it has to know of each chip to put it on a board: kicad_mcp/sim/chip_platforms.py reads it.
"""
import copy
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "gen"))
import layout  # noqa: E402
import parts  # noqa: E402

OUT = HERE.parents[1] / "kicad_mcp" / "data" / "renode" / "chips"
NOT_OPTIONS = ("svd", "model", "with", "source", "lines", "from", "space", "window", "alone", "names", "line", "irq")


def merged(blocks, names):
    """Two functions on one address that are on together (CLOCK and POWER): one block with the registers of both."""
    first = blocks[0]
    for i, b in enumerate(blocks[1:], 1):
        for k in ("tasks", "events", "regs", "shorts", "links"):
            if b.get(k):
                have = first.setdefault(k, {})
                have.update({f"{names[i]}.{n}" if n in have else n: v for n, v in b[k].items()})
        for mine, more in zip(first["ints"], b["ints"]):
            mine["bits"].update(more["bits"])
        first["ints"] += b["ints"][len(first["ints"]):]
    return first


def over(a, b):
    """b laid over a; null takes an entry away"""
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return b
    out = {k: over(a[k], b[k]) if k in b and k in a else a.get(k, b.get(k)) for k in [*a, *(k for k in b if k not in a)]}
    return {k: v for k, v in out.items() if not (k in b and b[k] is None)}


def read(chip):
    r = json.loads((HERE / "recipes" / f"{chip}.json").read_text(encoding="utf-8"))
    return over(read(r["like"]), r) if "like" in r else r


def build(recipe, mdk):
    svd = layout.chip(Path(mdk) / recipe["svd"])
    blocks, text = {}, []
    for at, size in ((m[1], m[2]) for m in recipe["memory"]):
        int(at, 0), int(size, 0)
    prefix = recipe.get("svd_prefix", ["{}"])

    def find(n):
        return next(svd[p.format(n)] for p in prefix if p.format(n) in svd)
    for name, b in recipe["blocks"].items():
        names = [b["svd"]] if isinstance(b["svd"], str) else b["svd"]
        one = copy.deepcopy(merged([find(n) for n in names], names))
        if "names" in b:
            layout.renamed(one, recipe["names"][b["names"]])
        one["options"] = {k: v for k, v in b.items() if k not in NOT_OPTIONS}
        for to, source in b.get("from", {}).items():                     # factory copies of another block's reset values
            other = find(source.split(".")[0])
            one["options"].setdefault("values", {}).update(
                {r: other["regs"][r[len(to):]][1] for r in one["regs"] if r.startswith(to) and r[len(to):] in other["regs"]})
        one["irq"] = b.get("irq", one["irq"])
        blocks[names[0]] = one
        for extra in b.get("with", []):
            blocks[extra] = copy.deepcopy(find(extra))
            if "names" in b:
                layout.renamed(blocks[extra], recipe["names"][b["names"]])
            blocks[extra]["options"] = one["options"]
        at = f"<{one['base'] + b['window'][0]:#x}, +{b['window'][1]:#x}>" if "window" in b else f"{one['base']:#x}"
        lines = [f"{name}: {b.get('space', 'Miscellaneous')}.{b['model']} @ sysbus {at}", '    data: "{data}"']
        if "with" not in b and not b.get("alone"):                # the model finds its blocks itself
            lines.append(f'    block: "{names[0]}"')
        lines += [f"    {x}" for x in b.get("lines", [])]
        if one["irq"] is not None and b.get("line", True):
            lines += [f"    IRQ{i or ''} -> nvic@{n}" for i, n in enumerate(one.get("irqs", [one["irq"]]))]
        text.append("\n".join(lines))
    unresolved = {n: b.pop("unresolved") for n, b in blocks.items() if b.get("unresolved")}
    core = [f"nvic: IRQControllers.NVIC @ sysbus 0xE000E000\n    priorityMask: {recipe.get('priority_mask', '0xE0')}\n    systickFrequency: {recipe.get('clock_mhz', recipe['mips']) * 1000000}\n    IRQ -> cpu@0",
            f"cpu: CPU.CortexM @ sysbus\n    cpuType: \"{recipe['core']}\"\n    nvic: nvic\n    PerformanceInMips: {recipe['mips']}"]
    memory = ["\n    ".join([f"{n}: Memory.{(more or ['MappedMemory'])[0]} @ sysbus {at}", f"size: {size}", *more[1:]]) for n, at, size, *more in recipe["memory"]]
    head = f"// {recipe['chip']}, made by modelgen/nrf/build.py from Nordic's SVD ({recipe['svd']}) and recipes/{recipe['chip'].lower()}.json. Don't edit."
    repl = "\n\n".join([head, *core, *memory, *text, *recipe.get("renode", [])]) + "\n"
    return {"chip": recipe["chip"], "blocks": blocks}, repl, unresolved, about(recipe, svd)


def about(recipe, svd):
    """The chip's entry in index.json"""
    of = {}
    for name, b in recipe["blocks"].items():
        of.setdefault(b["model"], {})[name] = b
    saadc = of.get("BoardmanNrfSaadc", {})
    there = {}
    for n, b in svd.items():
        there.setdefault(b["base"], []).append(re.sub(r"^GLOBAL_|_N?S$", "", n))
    return {
        "chip": recipe["chip"], "parts": recipe["parts"], "clock_hz": recipe.get("clock_mhz", recipe["mips"]) * 1000000, "mips": recipe["mips"],
        "radio": [*of.get("BoardmanNrfRadio", {})], "usb": [*of.get("BoardmanNrfUsbd", {})], "uarts": [*of["BoardmanNrfUart"]], "ports": [*of["BoardmanNrfGpio"]],
        "io": recipe["io"],
        "buses": {n: "spi" if "i2c: false" in b["lines"] else "i2c spi" for n, b in of["BoardmanNrfSerial"].items()},
        "wires": "Miscellaneous.BoardmanNrfWires",            # any pin can be any serial line: what parts hang on
        "adc": {"at": [*saadc][0], "pins": {f"P{p // 32}.{p % 32}": p for b in saadc.values() for p in b["pins"]}} if saadc else None,
        # where the chip has something, for what has no model here; unlisted: where Nordic's errata write to registers that are in no manual
        "unlisted": recipe["unlisted"],
        "blocks": {f"{at:#x}": "/".join(dict.fromkeys(there[at])) for at in sorted(there)}}


def main(argv):
    OUT.mkdir(exist_ok=True)
    index = OUT / "index.json"
    have = json.loads(index.read_text(encoding="utf-8")) if index.is_file() else {}
    args, inside = parts.chosen(argv[1:])
    for chip in args[1:] or sorted(p.stem for p in (HERE / "recipes").glob("*.json")):
        recipe = read(chip)
        data, repl, unresolved, have[chip] = build(recipe, args[0])
        parts.write(OUT / f"{chip}.repl", repl, inside)
        parts.write_registers(OUT / f"{chip}.json", {"chip": data["chip"], "licence": "Registers from Nordic Semiconductor's SVD, BSD-3-Clause: see THIRD_PARTY_NOTICES.md",
                                                     "blocks": data["blocks"]})
        print(f"{chip}: {len(data['blocks'])} blocks", f"names not understood: {unresolved}" if unresolved else "")
    index.write_text("{\n" + ",\n".join(f"{json.dumps(c)}: {json.dumps(have[c])}" for c in sorted(have)) + "\n}\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
