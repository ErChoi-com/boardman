"""Leave-one-out: recreate each shipped Renode chip model from its SVD, learning only from chips
with a different SVD, and diff against the shipped file.
usage: python -I evaluate.py <renode dir> <svd dir> [extra pairs.tsv] [eval.json]   (default gen/eval.json)
EVAL_AGAINST=<an earlier eval.json>: list every block that got worse (found, class or interrupt) against it, per
chip, and exit 1 if any is not explained in gen/losses.tsv.  MODELGEN_VENDOR_TABLES=0: generate from the SVD
alone, so that ST's tables are an independent check."""
import copy
import functools
import json
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import stdata
import svdrepl as G
from common import read_pairs
G.ENUMS = json.loads((Path(__file__).parent / "enums.json").read_text())  # noqa: E402

_read_svd = functools.lru_cache(maxsize=None)(G.read_svd)   # each SVD is read once per process, not once per chip


def _cached_svd(path):
    return copy.deepcopy(_read_svd(Path(path)))


G.read_svd = _cached_svd
JOBS = int(os.environ.get("EVAL_JOBS", os.cpu_count() or 1))   # chips are independent: one process each


def pairs(REN: Path, SVD: Path, extra=None):
    """(repl, svd) for each chip whose file applies an SVD found in SVD, then the rows of extra pairs.tsv."""
    CPUS, out = Path(REN) / "platforms" / "cpus", []
    for repl in sorted(CPUS.glob("*.repl")):
        m = re.search(r"ApplySVD\s+@\S*/([\w.\-]+?)(?:\.gz)?\s*$", repl.read_text(errors="replace"), re.M)
        if not m:
            continue
        for cand in (SVD / (m.group(1) + ".gz"), SVD / m.group(1), SVD / (m.group(1).replace(".svd", "") + ".svd")):
            if cand.exists():
                out.append((repl, cand))
                break
    for r, s in read_pairs(extra, CPUS) if extra else []:
        if all(x != r for x, _ in out):         # the SVD Renode's authors applied wins
            out.append((r, s))
    return out


FAMILY = re.compile(r"^STM32([A-Z]+\d)")   # STM32WBA52 -> WBA5, STM32U5GX -> U5: a vendor table is about one family


def same_family(chip: str, dev: str) -> bool:
    """A pair whose SVD is another family's (pairs.tsv: stm32wba52 with STM32U5Gx) is not judged by that
    family's tables: they would be about a different chip."""
    a, b = FAMILY.match(chip.upper()), FAMILY.match(dev.upper())
    return not (a and b) or a.group(1) == b.group(1)


def device(svd):
    return (G.read_svd(svd)["name"] or svd.name.split(".")[0]).upper()


def score(chip_repl, model):
    ship = {n: e for n, e in G.read_repl(chip_repl).items() if e.get("addr") is not None and e.get("type")}
    gen_by_addr = {p["addr"]: (n, p) for n, p in model["peripherals"].items()}
    rows = []
    for n, e in ship.items():
        g = gen_by_addr.get(e["addr"])
        if g is None:
            rows.append({"ship": n, "addr": hex(e["addr"]), "found": False, "type": e["type"]})
            continue
        gn, gp = g
        si = sorted(v for vs in e["irqs"].values() for v in vs)
        gi = sorted(v for vs in gp["irqs"].values() for v in vs)
        rows.append({"ship": n, "gen": gn, "addr": hex(e["addr"]), "found": True, "type_ok": gp["type"] == e["type"],
                     "type": e["type"], "gen_type": gp["type"], "name_ok": gn == n,
                     "irq_ok": set(si) == set(gi), "irqs": si, "gen_irqs": gi, "from": gp["from"]})
    return rows


CATALOGUE = json.loads((Path(__file__).parent / "classes.json").read_text())


def one(P, repl, svd):
    """Leave-one-out result for one chip."""
    dev = device(svd)                                   # leave the whole chip out, whatever file it came from
    known = G.learn([(r, s) for r, s in P if r != repl and device(s) != dev])
    in_svd = {p["base"] for p in G.read_svd(svd)["peripherals"].values()}
    model, missing = G.generate(svd, known, CATALOGUE, reserved=G.outside_svd(G.read_repl(repl), G.read_svd(svd)))
    rows = score(repl, model)
    judged = [r for r in rows if int(r["addr"], 16) in in_svd]
    f = [r for r in judged if r["found"]]
    name = G.read_svd(svd)["name"] or ""
    vendor = stdata.for_device(name) if same_family(Path(repl).stem, name) else {}   # ST's own table
    st = []
    for r in f:
        v = vendor.get(int(r["addr"], 16))
        if v:
            r["st_irqs"] = sorted(set(v["irqs"].values()))
            r["irq_st_ok"] = set(r["gen_irqs"]) == set(r["st_irqs"])
            r["ship_st_agree"] = set(r["irqs"]) == set(r["st_irqs"])
            st.append(r)
    return {"svd": svd.name, "shipped": len(judged), "found": len(f),
            "type_ok": sum(r["type_ok"] for r in f), "name_ok": sum(r["name_ok"] for r in f),
            "irq_ok": sum(r["irq_ok"] for r in f), "gen_total": len(model["peripherals"]),
            "unmatched_svd": len(missing), "st_judged": len(st), "irq_st_ok": sum(r["irq_st_ok"] for r in st),
            "renode_st_disagree": [f"{r['ship']}: Renode {r['irqs']} ST {r['st_irqs']}" for r in st
                                   if not r["ship_st_agree"]],
            "wrong": [r for r in judged if not r["found"] or not (r["type_ok"] and r["irq_ok"])]}


LOSSES = Path(__file__).parent / "losses.tsv"   # chip <TAB> block <TAB> why: losses looked at and explained
WHAT = ("found", "class", "interrupt")


def _flags(summary):
    return {(c, r["ship"]): (r["found"], r.get("type_ok", False), r.get("irq_ok", False))
            for c, v in summary.items() for r in v["wrong"]}


def losses(prev: dict, now: dict) -> list:
    """[((chip, block), [what got worse])] for each block found, typed or wired right in prev and not now
    (a block not in "wrong" is right on all three); chips prev did not judge are left out."""
    a, b = _flags(prev), _flags(now)
    out = []
    for k, fb in sorted(b.items()):
        fa = a.get(k, (True, True, True))
        worse = [w for w, x, y in zip(WHAT, fa, fb) if x and not y]
        if worse and k[0] in prev:
            out.append((k, worse))
    return out


def explained(path=LOSSES) -> dict:
    rows = [l.split("\t") for l in Path(path).read_text().splitlines() if l.strip() and not l.startswith("#")] \
        if Path(path).exists() else []
    return {(r[0], r[1]): r[2] for r in rows if len(r) >= 3}


def report_losses(prev_path, summary) -> int:
    """Print every loss against an earlier eval file with its explanation; the number not explained."""
    why, bad = explained(), 0
    for (chip, block), worse in losses(json.loads(Path(prev_path).read_text()), summary):
        w = why.get((chip, block))
        bad += w is None
        print(f"WORSE {chip:16s} {block:16s} {'/'.join(worse):18s} {w or 'UNEXPLAINED'}")
    print(f"losses against {prev_path}: unexplained {bad}")
    return bad


def main(ren, svd_dir, extra=None, out=Path(__file__).parent / "eval.json"):
    P = pairs(Path(ren), Path(svd_dir), extra)
    if JOBS > 1:
        with ProcessPoolExecutor(JOBS) as ex:
            results = list(ex.map(one, [P] * len(P), *zip(*P)))
    else:
        results = [one(P, r, s) for r, s in P]
    summary = {r.stem: v for (r, _), v in zip(P, results)}
    Path(out).write_text(json.dumps(summary, indent=1, default=str))
    tot = {k: sum(v[k] for v in summary.values()) for k in ("shipped", "found", "type_ok", "name_ok", "irq_ok")}
    for c, v in summary.items():
        print(f"{c:18s} {v['svd']:22s} shipped {v['shipped']:3d} found {v['found']:3d} type {v['type_ok']:3d} "
              f"name {v['name_ok']:3d} irq {v['irq_ok']:3d}  (+{v['gen_total'] - v['found']} not in Renode's file)")
    print("TOTAL", tot)
    st = {k: sum(v[k] for v in summary.values()) for k in ("st_judged", "irq_st_ok")}
    st["renode_st_disagree"] = sum(len(v["renode_st_disagree"]) for v in summary.values())
    print("ST's own tables (found blocks ST's data covers): judged", st["st_judged"], "generated = ST",
          st["irq_st_ok"], "Renode's file != ST", st["renode_st_disagree"],
          "(by construction: the generator read these tables)" if G.vendor_tables() else
          "(independent: the generator read the SVD alone)")
    return summary


if __name__ == "__main__":
    s = main(*sys.argv[1:])
    if os.environ.get("EVAL_AGAINST"):
        sys.exit(1 if report_losses(os.environ["EVAL_AGAINST"], s) else 0)
