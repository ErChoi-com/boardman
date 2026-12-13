"""Pair every shipped Renode cpu model with the validated SVD that describes it.

usage: python -I pair.py <renode dir> <samples.json> -> gen/pairs.tsv
A pair is accepted only when the SVD has a peripheral at nearly every address the model puts one at
(the register map and the model describe the same silicon).  Core-private addresses are left out.
"""
import collections, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import svdrepl as G

CORE_PRIVATE = 0xE0000000       # NVIC, SysTick, debug: in no vendor SVD
MIN_COVER = 0.8                 # share of the model's addresses the SVD must have
MIN_SHARED = 5                  # and at least this many
MEMORY_TYPES = ("Memory.",)     # RAM / flash / ROM: no SVD lists them
MIN_NAME_AGREE = 0.5            # share of shared addresses whose SVD and Renode names name the same block


def _alike(a, b):
    """Length of the common prefix of two part names, letters and digits only: stm32f103 ~ STM32F103XX."""
    a, b = (re.sub(r"[^a-z0-9]", "", x.lower()) for x in (a, b))
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def _same_block(svd_names, rname, rtype):
    """Some SVD name at the address and the Renode name or type share a word: UART0 ~ uart0, NRF52840_UART."""
    hay = (rname + " " + rtype.split(".")[-1]).lower()
    for sn in svd_names:
        stem = re.sub(r"[\d_]+$", "", sn.lower())
        if len(stem) >= 2 and stem in hay or re.sub(r"\d+", "", rname.lower()) in sn.lower():
            return True
    return False


def main(R, samples):
    R = Path(R)
    S = json.load(open(samples))
    keep = [s for s in S["svd"] if not s["defects"] and "score" in s and not s.get("superseded_by")]
    at, names = collections.defaultdict(set), {}
    for i, s in enumerate(keep):
        for pn, p in G.read_svd(Path(s["file"]))["peripherals"].items():
            at[p["base"]].add(i)
            names.setdefault((i, p["base"]), []).append(pn)
    rows = []
    for repl in sorted((R / "platforms" / "cpus").glob("*.repl")):
        if re.search(r'^using\s+"[^"]*cpus/[^"]+\.repl"', repl.read_text(errors="replace"), re.M):
            continue                       # a variant of another model: not an independent reference
        M = {e["addr"]: (n, e.get("type") or "") for n, e in G.read_repl(repl).items() if e.get("addr") is not None
             and e["addr"] < CORE_PRIVATE and not (e.get("type") or "").startswith(MEMORY_TYPES)}
        A = set(M)
        if len(A) < MIN_SHARED:
            continue
        hits = collections.Counter(i for a in A for i in at.get(a, ()))
        if not hits:
            print(f"{repl.stem:28s} no svd")
            continue
        top = max(hits.values())
        covering = [j for j, c in hits.items() if c / len(A) >= MIN_COVER and c >= MIN_SHARED]
        pool = covering or [j for j, c in hits.items() if c == top]   # every covering SVD fits: the chip's own wins
        i = max(pool, key=lambda j: (G._common(G._alnum(repl.stem), G._alnum(keep[j]["device"])), hits[j],
                                     keep[j]["score"]))
        n = hits[i]
        cover = n / len(A)
        shared = [a for a in A if i in at.get(a, ())]
        agree = sum(_same_block(names[(i, a)], *M[a]) for a in shared) / len(shared)
        ok = cover >= MIN_COVER and n >= MIN_SHARED and agree >= MIN_NAME_AGREE
        print(f"{repl.stem:28s} {'OK ' if ok else 'no '} {Path(keep[i]['file']).name:28s} {n}/{len(A)} names {agree:.2f}")
        if ok:
            rows.append(f"{repl.name}\t{keep[i]['file']}")
    (Path(__file__).parent / "pairs.tsv").write_text("\n".join(rows) + "\n")
    print(len(rows), "pairs")


if __name__ == "__main__":
    main(*sys.argv[1:])
