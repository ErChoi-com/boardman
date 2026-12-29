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
G.PROBE = json.loads((Path(__file__).parent / "class_probe.json").read_text())["chips"]  # noqa: E402

_plain_read_svd = G.read_svd


@functools.lru_cache(maxsize=None)              # each SVD is read once per process, not once per chip
def _read_svd(path, _size, _time):              # a file that was written again is read again
    return _plain_read_svd(path)


def _cached_svd(path):
    s = Path(path).stat()
    return copy.deepcopy(_read_svd(Path(path), s.st_size, s.st_mtime_ns))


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
    """A pair whose SVD is another family's (as pairs.tsv once paired stm32wba52 with STM32U5Gx) is not judged
    by that family's tables: they would be about a different chip."""
    a, b = FAMILY.match(chip.upper()), FAMILY.match(dev.upper())
    return not (a and b) or a.group(1) == b.group(1)


def device(svd):
    return (G.read_svd(svd)["name"] or svd.name.split(".")[0]).upper()


def _out(typ, conn):
    """The output a connection names: '-> nvic@5' (no name) is the class's default, its IRQ or its only output."""
    if conn != "":
        return conn
    outs = CATALOGUE.get(typ, {}).get("outputs") or []
    return "IRQ" if "IRQ" in outs or not outs else outs[0] if len(outs) == 1 else ""


def wiring(typ, irqs):
    """{(output, line)}: each output of a block on each controller line (a range's k-th output on its k-th line;
    lines behind a CombinedInput as read_repl gives them)."""
    return {(_out(typ, src), n) for conn, nv in irqs.items() for src, n in G._wires(conn, nv)}


def _expand_links(typ, links, addr_of):
    """{(output, target address, input)} for links to blocks other than combiners (dma2@1). A link to one of
    the target's numbered inputs (syscfg#1@3) has input (1, 3)."""
    out = set()
    for conn, tgt, idx in links or ():
        base, _, port = tgt.partition("#")
        a = addr_of(base)
        if a is None:
            continue
        srcs = G._range_sources(conn) or [conn]
        pairs = zip(srcs, idx) if len(srcs) == len(idx) else ((conn, i) for i in idx)
        out |= {(_out(typ, s), a, (int(port), i) if port else i) for s, i in pairs}
    return out


def _value(v, addr_of):
    """A constructor value to compare: a block named by its address, a number as a number, else the text."""
    a = addr_of(v)
    if a is not None:
        return ("block", a)
    try:
        return ("num", int(str(v), 0))
    except ValueError:
        return ("text", str(v).strip('"'))


def score(chip_repl, model):
    """Per shipped block: found, class, name; interrupts as a set of line numbers (irq_ok, the old measure) and as
    the exact (output, line) wiring (irq_exact); links to other blocks by their address (links_ok); and the
    constructor values the shipped block sets, each as the generator's own (sourced from this chip), a block
    reference, or copied from its example (props)."""
    R = G.read_repl(chip_repl)
    ship = {n: e for n, e in R.items() if e.get("addr") is not None and e.get("type")}
    ship_addr = lambda t: R[t]["addr"] if t in R and R[t].get("addr") is not None and \
        not str(R[t].get("type", "")).endswith("CombinedInput") else None
    gp_all = model["peripherals"]
    gen_addr = lambda t: gp_all[t]["addr"] if t in gp_all and gp_all[t].get("addr") is not None else None
    gen_by_addr = {p["addr"]: (n, p) for n, p in gp_all.items()}
    rows = []
    for n, e in ship.items():
        g = gen_by_addr.get(e["addr"])
        if g is None:
            rows.append({"ship": n, "addr": hex(e["addr"]), "found": False, "type": e["type"]})
            continue
        gn, gp = g
        si = sorted(v for vs in e["irqs"].values() for v in vs)
        gi = sorted(v for vs in gp["irqs"].values() for v in vs)
        sw, gw = wiring(e["type"], e["irqs"]), wiring(gp["type"], gp["irqs"])
        sl = _expand_links(e["type"], e.get("links"), ship_addr)
        gl = _expand_links(gp["type"], gp.get("links"), gen_addr)
        props = {}
        for k, v in e["props"].items():
            kind = "sourced" if k in gp.get("sourced", ()) else "assumed" if k in gp.get("assumed", ()) else \
                "ref" if ship_addr(v) is not None else "copied"
            props[k] = {"kind": kind, "ok": k in gp["props"] and _value(gp["props"][k], gen_addr) == _value(v, ship_addr),
                        "ship": v, "gen": gp["props"].get(k)}
        rows.append({"ship": n, "gen": gn, "addr": hex(e["addr"]), "found": True, "type_ok": gp["type"] == e["type"],
                     "type": e["type"], "gen_type": gp["type"], "name_ok": gn == n,
                     "irq_ok": set(si) == set(gi), "irqs": si, "gen_irqs": gi,
                     "irq_exact": sw == gw, "wires_missing": sorted(sw - gw), "wires_extra": sorted(gw - sw),
                     "links_judged": bool(sl or gl), "links_ok": sl == gl,
                     "links_missing": sorted((o, hex(a), i) for o, a, i in sl - gl),
                     "links_extra": sorted((o, hex(a), i) for o, a, i in gl - sl),
                     "props": props, "from": gp["from"]})
    return rows


PROP_KINDS = ("sourced", "assumed", "ref", "copied")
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
    ship_addrs = {int(r["addr"], 16) for r in rows}
    extra = sorted(n for n, p in model["peripherals"].items() if p.get("addr") in in_svd and p["addr"] not in ship_addrs)
    pr = [p for r in f for p in r["props"].values()]
    return {"svd": svd.name, "shipped": len(judged), "found": len(f), "found_addrs": [r["addr"] for r in f],
            "type_ok": sum(r["type_ok"] for r in f), "name_ok": sum(r["name_ok"] for r in f),
            "irq_ok": sum(r["irq_ok"] for r in f), "irq_exact": sum(r["irq_exact"] for r in f),
            "links_judged": sum(r["links_judged"] for r in f), "links_ok": sum(r["links_judged"] and r["links_ok"] for r in f),
            **{f"props_{k}": sum(p["kind"] == k for p in pr) for k in PROP_KINDS},
            **{f"props_{k}_ok": sum(p["kind"] == k and p["ok"] for p in pr) for k in PROP_KINDS},
            "extra": len(extra), "extra_blocks": extra, "gen_total": len(model["peripherals"]),
            "unmatched_svd": len(missing), "st_judged": len(st), "irq_st_ok": sum(r["irq_st_ok"] for r in st),
            "renode_st_disagree": [f"{r['ship']}: Renode {r['irqs']} ST {r['st_irqs']}" for r in st
                                   if not r["ship_st_agree"]],
            "wrong": [r for r in judged if not r["found"] or not (r["type_ok"] and r["irq_exact"] and r["links_ok"]
                                                           and all(p["ok"] for p in r["props"].values()))]}


LOSSES = Path(__file__).parent / "losses.tsv"   # chip <TAB> block <TAB> why: losses looked at and explained
WHAT = ("found", "class", "interrupt", "wiring", "links", "values")


def _flags(summary):
    """(chip, block) -> one flag per WHAT for each block in "wrong"; None where the file did not score it (an
    eval file from before the exact wiring, links and values were scored)."""
    def f(r):
        return (r["found"], r.get("type_ok", False), r.get("irq_ok", False), r.get("irq_exact"),
                r.get("links_ok"), None if "props" not in r else all(p["ok"] for p in r["props"].values()))
    return {(c, r["ship"]): f(r) for c, v in summary.items() for r in v["wrong"]}


def losses(prev: dict, now: dict) -> list:
    """[((chip, block), [what got worse])] for each block right on a count in prev and not now (a block not in
    "wrong" is right on all of them); the wiring, link and value counts are compared only when prev scored them
    (its chip has "irq_exact"); chips prev did not judge are left out."""
    a, b = _flags(prev), _flags(now)
    out = []
    for k, fb in sorted(b.items()):
        if k[0] not in prev:
            continue
        n = len(WHAT) if "irq_exact" in prev[k[0]] else 3
        fa = a.get(k, (True,) * len(WHAT))
        worse = [w for w, x, y in list(zip(WHAT, fa, fb))[:n] if x and y is not None and not y]
        if worse:
            out.append((k, worse))
    return out


def explained(path=LOSSES) -> dict:
    rows = [l.split("\t") for l in Path(path).read_text().splitlines() if l.strip() and not l.startswith("#")] \
        if Path(path).exists() else []
    out = {}
    for r in rows:                     # a block listed twice (two losses, at different steps): both reasons
        if len(r) >= 3:
            out[(r[0], r[1])] = out[(r[0], r[1])] + " | " + r[2] if (r[0], r[1]) in out else r[2]
    return out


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
    strict = {k: sum(v[k] for v in summary.values()) for k in
              ["irq_exact", "links_judged", "links_ok", "extra"] + [f"props_{k}{o}" for k in PROP_KINDS for o in ("", "_ok")]}
    for c, v in summary.items():
        print(f"{c:18s} {v['svd']:22s} shipped {v['shipped']:3d} found {v['found']:3d} type {v['type_ok']:3d} "
              f"name {v['name_ok']:3d} irq {v['irq_ok']:3d}  (+{v['gen_total'] - v['found']} not in Renode's file)")
    print("TOTAL", tot)
    print(f"STRICT wiring exact {strict['irq_exact']} of {tot['found']} found (irq as a set of lines: {tot['irq_ok']}); "
          f"links {strict['links_ok']}/{strict['links_judged']}; values: this chip's {strict['props_sourced_ok']}/"
          f"{strict['props_sourced']}, assumed (needed to construct, no source) {strict['props_assumed_ok']}/"
          f"{strict['props_assumed']}, block references {strict['props_ref_ok']}/{strict['props_ref']}, copied from "
          f"the example {strict['props_copied_ok']}/{strict['props_copied']}; generated blocks Renode's file lacks "
          f"{strict['extra']}")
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
