"""Block generations per STM32 family, and which of them the generator covers.

A generation is the register-block version that embassy-rs/stm32-data-generated gives each peripheral
(registers.kind / registers.version, e.g. adc v2_g0): stm32-data groups ST's peripherals by register layout,
from ST's SVDs and CubeMX's IP data. It is the closest per-peripheral IP version our data holds; it is not
ST's own IP version string.

For each block type, every generation that ST's parts of the 27 families (gen/familychips.json) carry is
listed with:
- the families that have it (any part of the family);
- example: the Renode classes the comparison chips' own files (gen/pairs.tsv) use at a block of that
  generation, i.e. the generator has an example to learn it from;
- generated: the class each family's generated model (a newchip.py output dir) gives the block of that
  generation, or "left out".

    python3 -I gen/generations.py <renode> gen/pairs.tsv gen/familychips.json <models dir> out.json
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stdata  # noqa: E402
from common import local_path, read_pairs, renode_root  # noqa: E402
from svdrepl import read_repl, read_svd  # noqa: E402

KINDS = {   # block type -> stm32-data register kinds
    "ADC": ("adc",), "timer": ("timer",), "UART": ("usart",), "I2C": ("i2c",), "SPI": ("spi",),
    "GPIO": ("gpio",), "EXTI": ("exti",), "DMA": ("dma", "bdma", "gpdma", "lpdma", "hpdma", "dmamux"),
    "USB": ("usb", "otg"), "RCC": ("rcc",),
}
KIND_TYPE = {k: t for t, ks in KINDS.items() for k in ks}


def family_versions(families: set, root: Path = stdata.ROOT) -> dict:
    """{(type, kind, version): {families}} over every ST part whose family is one of these."""
    out = defaultdict(set)
    for f in sorted(root.glob("STM32*.json")):
        d = stdata._chip(f)
        fam = d.get("family", "").removeprefix("STM32")
        if fam not in families:
            continue
        for c in d["cores"]:
            for p in c["peripherals"]:
                r = p.get("registers") or {}
                t = KIND_TYPE.get(r.get("kind"))
                if t:
                    out[(t, r["kind"], r["version"])].add(fam)
    return out


def by_address(device: str) -> dict:
    """{address: (type, kind, version)} for the parts an SVD's device name stands for; an address whose parts
    disagree on the version is left out."""
    seen = defaultdict(set)
    _, core = stdata.device_pattern(device)
    for f in stdata.chips(device):
        for p in stdata._core(stdata._chip(f), core)["peripherals"]:
            r = p.get("registers") or {}
            if p.get("address") is not None and KIND_TYPE.get(r.get("kind")):
                seen[p["address"]].add((KIND_TYPE[r["kind"]], r["kind"], r["version"]))
    return {a: next(iter(v)) for a, v in seen.items() if len(v) == 1}


def classes(repl: Path, svd: Path) -> dict:
    """{(type, kind, version): {class}} for a repl's blocks, matched to ST's data by address."""
    vers = by_address(read_svd(svd).get("name") or "")
    out = defaultdict(set)
    for b in read_repl(repl).values():
        v = vers.get(b.get("addr"))
        if v:
            out[v].add(b["type"])
    return out, vers


def main(renode, pairs, spec, models, out):
    cpus = renode_root(renode) / "platforms" / "cpus"
    chips = json.loads(Path(spec).read_text())["chips"]
    fams = {c["family"] for c in chips}
    gens = family_versions(fams)
    example = defaultdict(set)
    for repl, svd in read_pairs(pairs, cpus):
        if repl.name.startswith("stm32"):
            for k, v in classes(repl, svd)[0].items():
                example[k] |= {f"{t} ({repl.stem})" for t in v}
    generated = defaultdict(dict)
    for c in chips:
        repl = Path(models) / f"{c['chip']}.repl"
        if not repl.exists():
            continue
        got, vers = classes(repl, local_path(c["svd"]))
        for k in set(vers.values()):
            generated[k][c["family"]] = sorted(got.get(k, ())) or ["left out"]
    rows = []
    for k in sorted(gens):
        t, kind, ver = k
        rows.append({"type": t, "kind": kind, "version": ver, "families": sorted(gens[k]),
                     "example": sorted(example.get(k, ())), "generated": generated.get(k, {})})
    Path(out).write_text(json.dumps(rows, indent=1))
    for t in KINDS:
        rs = [r for r in rows if r["type"] == t]
        cov = [r for r in rs if r["example"]]
        print(f"{t:6} generations {len(rs):3}  with an example {len(cov):3}  "
              f"missing, by families: " + ", ".join(f"{r['kind']} {r['version']} ({len(r['families'])})" for r in
                                                    sorted((r for r in rs if not r["example"]),
                                                           key=lambda r: -len(r["families"]))[:4]))


if __name__ == "__main__":
    main(*sys.argv[1:6])
