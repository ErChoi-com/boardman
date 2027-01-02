"""Build a Nordic chip's Renode platform from its SVD and its config.

    python3 -I build.py <mdk folder> [chip ...] [inside=ecb,ccmaar]       # configs/<chip>.jsonc -> <chip>.json and .repl

In kicad_mcp/data/renode/chips. <mdk folder>: bsp/stable/mdk of NordicSemiconductor/nrfx, which has every chip's SVD. The JSON holds what the models run on: each block's layout, read by layout.py,
and the config's own figures. In the .repl, {data} stands for that file's path; boardman fills it in.
The main chip and each kind of block beside it come out in files of their own, chips/<chip>/<part>.repl and .json, which the chip's two files name; inside= says which parts stay in those
two (inside=all: everything). The chip is the same either way: see ../gen/parts.py, which also changes it later, without the SVD.
What a config says, and how it becomes a platform: kicad_mcp/sim/chip_config.py, which a project's own chip goes through too, without the SVD.
chips/index.json tells boardman what it has to know of each chip to put it on a board: kicad_mcp/sim/chip_platforms.py reads it.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "gen"))
import layout  # noqa: E402
import parts  # noqa: E402

_spec = importlib.util.spec_from_file_location("chip_config", HERE.parents[1] / "kicad_mcp" / "sim" / "chip_config.py")     # by itself: the package needs KiCad
CFG = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CFG)
OUT = CFG.CHIPS


def build(config, mdk):
    """(blocks, platform text, register names not understood, entry for index.json) of a whole config, from the maker's register file"""
    svd = layout.chip(Path(mdk) / config["svd"])
    prefix = config.get("svd_prefix", ["{}"])
    there = {}
    for n, b in svd.items():
        there.setdefault(b["base"], []).append(re.sub(r"^GLOBAL_|_N?S$", "", n))

    def find(n):
        return next(svd[p.format(n)] for p in prefix if p.format(n) in svd)
    head = f"// {config['chip']}, made by modelgen/nrf/build.py from Nordic's SVD ({config['svd']}) and chips/configs/{config['from']}.jsonc. Don't edit."
    blocks, repl, entry = CFG.assemble({**config, "head": head}, find, {at: "/".join(dict.fromkeys(names)) for at, names in there.items()}, layout.renamed)
    unresolved = {n: b.pop("unresolved") for n, b in blocks.items() if b.get("unresolved")}
    return blocks, repl, unresolved, entry


def main(argv):
    OUT.mkdir(exist_ok=True)
    index = OUT / "index.json"
    have = json.loads(index.read_text(encoding="utf-8")) if index.is_file() else {}
    args, inside = parts.chosen(argv[1:])
    for chip in args[1:] or CFG.shipped():
        config = CFG.read(CFG.CONFIGS / f"{chip}.jsonc")
        blocks, repl, unresolved, have[chip] = build(config, args[0])
        parts.write(OUT / f"{chip}.repl", repl, inside)
        parts.write_registers(OUT / f"{chip}.json", {"chip": config["chip"], "licence": "Registers from Nordic Semiconductor's SVD, BSD-3-Clause: see THIRD_PARTY_NOTICES.md",
                                                     "blocks": blocks})
        print(f"{chip}: {len(blocks)} blocks", f"names not understood: {unresolved}" if unresolved else "")
    index.write_text("{\n" + ",\n".join(f"{json.dumps(c)}: {json.dumps(have[c])}" for c in sorted(have)) + "\n}\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
