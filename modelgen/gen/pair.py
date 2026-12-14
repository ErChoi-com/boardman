"""Pair every shipped Renode cpu model with the validated SVD that describes it.

usage: python -I pair.py <renode dir> <samples.json> [pairs.tsv]   -> gen/pairs.tsv (or the file named)
A pair is accepted only when the SVD has a peripheral at nearly every address the model puts one at
(the register map and the model describe the same silicon).  Core-private addresses, memories and
bit-band regions are left out (no SVD lists them).  An address counts when the SVD has a peripheral
based there, based at its TrustZone secure alias (Armv8-M SVDs list one of the two), or covering it
inside its address block (a Python shim, a register sub-block); the shared count and name agreement are
judged on the peripherals based there only.  An SVD whose cpu is not the model's is never paired (an EZH-V coprocessor
file for a Cortex-M33 model), nor one whose names (device, vendor, vendor folder) share nothing with the
model's (its file, its classes' vendor tokens): same addresses alone do not make the same part.  The SVDs
of one chip's cores (_cm33_core0 / _cm33_core1) may pair together as one description.  Of the covering SVDs the best ranked must agree on names: a stronger source
(samples.json "source") first, then the name closest to the model's, then a file for one device over a
family union (STM32H753x over STM32H7x5), then a single file over a multi-core union.
A row is "<repl>\t<svd>" plus, for a multi-core pair, "\t<the other cores' SVDs, ';'-separated>".
"""
import collections, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import svdrepl as G
from common import local_path
from validate import STRENGTH

CORE_PRIVATE = 0xE0000000       # NVIC, SysTick, debug: in no vendor SVD
MIN_COVER = 0.8                 # share of the model's addresses the SVD must have
MIN_SHARED = 5                  # and at least this many
MEMORY_TYPES = ("Memory.",)     # RAM / flash / ROM: no SVD lists them
BITBAND = "BitBanding"          # bit-band alias regions (Miscellaneous.BitBanding): no SVD lists them either
MIN_NAME_AGREE = 0.5            # share of shared addresses whose SVD and Renode names name the same block
SECURE_ALIAS_BIT = 1 << 28      # Armv8-M TrustZone: a peripheral is also at its base with this bit flipped
TRUSTZONE_CPUS = ("CM23", "CM33", "CM35P", "CM55", "CM85")
CORE_SUFFIX = re.compile(r"_(?:CM\d+[A-Z]*(?:_CORE\d+)?|CORE\d+)$", re.I)   # one core's view of a chip
FAMILY_WILDCARD = re.compile(r"x+[0-9A-Za-wyz]")   # the x of STM32F0x2 stands for parts; STM32F103xx(_v2): packages
PART_WILDCARD = re.compile(r"(?<=[A-Z0-9])x(?=[A-Z0-9])")   # K6xF, STM32F7x6: an x among capitals is any part


def _part(n):
    """Capitals and digits of a name; an x standing for parts (K6xF) becomes '?', which matches anything."""
    return re.sub(r"[^A-Z0-9?]", "", PART_WILDCARD.sub("?", n or "").upper())


def _run(a, b):
    """Longest run on which a and b agree ('?' agrees with anything)."""
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while i + k < len(a) and j + k < len(b) and (a[i + k] == b[j + k] or "?" in (a[i + k], b[j + k])):
                k += 1
            best = max(best, k)
    return best


def _related(model_names, svd_names):
    """Some name of the model (its file, the vendor token of a class it uses) and some name of the SVD (its
    device, vendor, the vendor folder it is filed under) share a run of G.MIN_VENDOR_PREFIX letters or digits:
    the file describes a part of the model's maker or family (K6xF ~ MK64F12, sifive-fu540 ~ SiFive-Community),
    not only one with blocks at the same addresses (ut32m0r500's Gaisler/ARM/CAES blocks vs STM32F7x)."""
    return any(_run(_part(m), _part(n)) >= G.MIN_VENDOR_PREFIX for m in model_names for n in svd_names)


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


def _core(name):
    """'cortex-m4f' / 'CM4' -> 'cortex-m4' (the FPU suffix names no other core); None when unknown."""
    if not name:
        return None
    n = name.strip().strip('"').lower()
    if n.startswith("cortex-"):
        return n[:-1] if n.endswith("f") and n[-2].isdigit() else n
    return G.CORES.get(name.upper().replace("_", ""))


def _cpu_fits(svd_cpu, repl_cores):
    """An SVD may describe the model only if its cpu is one of the model's: a Cortex-M SVD needs that
    core in the model, an SVD for another kind of core (EZHV, RISC-V) a model with no Cortex-M."""
    if not svd_cpu or not repl_cores:
        return True                    # one side does not say: cannot judge
    c = _core(svd_cpu)
    if c is not None:
        return c in repl_cores
    return not any(r.startswith("cortex-m") for r in repl_cores)


def _index(keep):
    """Per kept SVD: peripheral names by base, sorted address blocks, cpu, name as written, TrustZone or not."""
    out = []
    for s in keep:
        f = local_path(s["file"])
        S = G.read_svd(f)
        bases = collections.defaultdict(list)
        for pn, p in S["peripherals"].items():
            bases[p["base"]].append(pn)
        spans = [(p["base"], p["base"] + max(p["size"] or 0, (p["window"] or (0, 0))[1]))   # registers may
                 for p in S["peripherals"].values()]                                     # pass the 1st block
        cpu = (S["cpu"]["name"] or "").upper()
        out.append({"bases": dict(bases), "spans": spans, "cpu": cpu,
                    "name": S["name"] or Path(s["file"]).stem, "tz": cpu.replace("_", "") in TRUSTZONE_CPUS,
                    "device": s["device"], "strength": STRENGTH.get(s.get("source", "unknown"), 0),
                    "score": s["score"], "file": s["file"],
                    "names": [S["name"], s["device"], *S["vendor"], f.parent.name]})
    return out


def _inside(x, a):
    """Some peripheral of SVD x covers address a (its address block, or its registers where they go further)."""
    return any(lo <= a < hi for lo, hi in x["spans"])


def _based(x, a):
    """Names of SVD x's peripherals based at a, or at a's secure alias on a TrustZone part."""
    return x["bases"].get(a) or (x["bases"].get(a ^ SECURE_ALIAS_BIT) if x["tz"] else None)


def _judge(members, M):
    """SVDs read as one description of the model: (addresses covered, {address: names based there},
    share of those whose names agree with the model's)."""
    based = {a: [n for x in members for n in (_based(x, a) or [])] for a in M}
    based = {a: v for a, v in based.items() if v}
    covered = set(based) | {a for a in M if any(_inside(x, a) for x in members)}
    agree = sum(_same_block(v, *M[a]) for a, v in based.items()) / len(based) if based else 0.0
    return covered, based, agree


def main(R, samples, out=Path(__file__).parent / "pairs.tsv"):
    R = Path(R)
    S = json.load(open(samples))
    keep = [s for s in S["svd"] if not s["defects"] and "score" in s and not s.get("superseded_by")]
    X = _index(keep)
    at = collections.defaultdict(set)
    family = collections.defaultdict(list)          # one chip's per-core SVDs
    for i, x in enumerate(X):
        for b in x["bases"]:
            at[b].add(i)
            if x["tz"]:
                at[b ^ SECURE_ALIAS_BIT].add(i)
        if CORE_SUFFIX.search(x["name"]):
            family[CORE_SUFFIX.sub("", x["name"]).upper()].append(i)
    rows = []
    for repl in sorted((R / "platforms" / "cpus").glob("*.repl")):
        if re.search(r'^using\s+"[^"]*cpus/[^"]+\.repl"', repl.read_text(errors="replace"), re.M):
            continue                       # a variant of another model: not an independent reference
        blocks = G.read_repl(repl)
        cores = {_core(e["props"].get("cpuType")) for e in blocks.values()
                 if (e.get("type") or "").startswith("CPU.") and e["props"].get("cpuType")} - {None}
        M = {a: (n, e.get("type") or "") for n, e in blocks.items()
             for a in (e.get("addrs") or [e.get("addr")]) if a is not None and a < CORE_PRIVATE
             and not (e.get("type") or "").startswith(MEMORY_TYPES) and G._cls(e.get("type")) != BITBAND}
        if len(M) < MIN_SHARED:
            continue
        seeds = {i for a in M for i in at.get(a, ()) if _cpu_fits(X[i]["cpu"], cores)}
        if not seeds:
            print(f"{repl.stem:28s} no svd")
            continue
        cands = [(i,) for i in seeds]
        for fam in {CORE_SUFFIX.sub("", X[i]["name"]).upper() for i in seeds if CORE_SUFFIX.search(X[i]["name"])}:
            group = tuple(sorted(j for j in family[fam] if _cpu_fits(X[j]["cpu"], cores)))
            if len(group) > 1:
                cands.append(group)
        judged = [(c, *_judge([X[i] for i in c], M)) for c in cands]
        mine = [repl.stem] + [G._cls(e.get("type")).partition("_")[0] for e in blocks.values() if e.get("type")]
        covering = [t for t in judged if len(t[1]) / len(M) >= MIN_COVER and len(t[2]) >= MIN_SHARED
                    and _related(mine, [n for i in t[0] for n in X[i]["names"]])]

        def rank(t):
            xs = [X[i] for i in t[0]]
            return (min(x["strength"] for x in xs), max(G._common(G._alnum(repl.stem), G._alnum(x["device"]))
                                                        for x in xs),
                    all(not FAMILY_WILDCARD.search(x["name"]) for x in xs), -len(xs), len(t[1]),
                    max(x["score"] for x in xs))
        best = max(covering, key=rank) if covering else max(judged, key=lambda t: (len(t[1]), rank(t)))
        c, covered, based, agree = best
        good = bool(covering) and agree >= MIN_NAME_AGREE
        first = max(c, key=lambda i: (sum(1 for a in based if _based(X[i], a)), -i))
        others = [X[i]["file"] for i in c if i != first]
        print(f"{repl.stem:28s} {'OK ' if good else 'no '} {Path(X[first]['file']).name:28s} "
              f"{len(covered)}/{len(M)} (based {len(based)}) names {agree:.2f}"
              + (f" + {', '.join(Path(f).name for f in others)}" if others else ""))
        if good:
            rows.append("\t".join([repl.name, X[first]["file"]] + ([";".join(others)] if others else [])))
    Path(out).write_text("\n".join(rows) + "\n")
    print(len(rows), "pairs")


if __name__ == "__main__":
    main(*sys.argv[1:])
