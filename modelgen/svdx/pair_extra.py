"""gen/pair.py with more SVD sources: vendor packs / repos unpacked under dl/svd_extra/<source>/.

usage: python -I pair_extra.py <renode dir> <gen/samples.json> <dl/svd_extra> <out dir>
Same acceptance rules as gen/pair.py (coverage, shared count, name agreement), same validation as
gen/validate.py.  Differences: cpu models in sub-folders of platforms/cpus (silabs/...) are included,
and parsed SVDs are cached.  Writes <out>/pairs_extra.tsv (models gen/pairs.tsv does not pair),
<out>/status.tsv (every model) and <out>/extra_svds.json (grades of the new files).
"""
import collections, json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gen"))
import svdrepl as G
from validate import grade_svd
from pair import CORE_PRIVATE, MIN_COVER, MIN_SHARED, MEMORY_TYPES, MIN_NAME_AGREE, _alike, _same_block


def _cached(path: Path, cache: dict):
    st = path.stat()
    key = f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}"
    if key not in cache:
        try:
            P = G.read_svd(path)["peripherals"]
            cache[key] = [[n, p["base"]] for n, p in P.items()]
        except Exception:                               # noqa: BLE001 - graded as defective elsewhere
            cache[key] = []
    return cache[key]


def main(R, samples, extra, out):
    R, extra, out = Path(R), Path(extra), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    cache_f = out / "svdcache.json"
    cache = json.loads(cache_f.read_text()) if cache_f.exists() else {}
    grades_f = out / "extra_svds.json"
    old_grades = {g["file"]: g for g in json.loads(grades_f.read_text())} if grades_f.exists() else {}

    S = json.load(open(samples))["svd"]
    new = []
    for p in sorted(extra.rglob("*.svd")):
        key = str(p.resolve())
        g = old_grades.get(key)
        if g is None or g.get("size") != p.stat().st_size:
            g = grade_svd(p)
            g["file"], g["size"] = key, p.stat().st_size
        g["source"] = p.relative_to(extra).parts[0]
        new.append(g)
    grades_f.write_text(json.dumps(new, indent=1, default=str))

    pool = [dict(s, source="base") for s in S if not s["defects"] and "score" in s] + \
           [s for s in new if not s["defects"] and "score" in s]
    best = {}
    for s in pool:                                      # best file per device over old + new sources
        cur = best.get(s["device"])
        if cur is None or s["score"] > cur["score"]:
            best[s["device"]] = s
    keep = [s for s in pool if best[s["device"]] is s]
    at, names = collections.defaultdict(set), {}
    for i, s in enumerate(keep):
        for pn, base in _cached(Path(s["file"]) if Path(s["file"]).is_absolute() else HERE.parent / s["file"], cache):
            at[base].add(i)
            names.setdefault((i, base), []).append(pn)
    cache_f.write_text(json.dumps(cache))

    base_pairs = {l.split("\t")[0] for l in (HERE.parent / "gen" / "pairs.tsv").read_text().splitlines() if l}
    cpus = R / "platforms" / "cpus"
    rows, status = [], []
    for repl in sorted(cpus.rglob("*.repl")):
        rel = repl.relative_to(cpus).as_posix()
        if re.search(r'^using\s+"[^"]*cpus/[^"]+\.repl"', repl.read_text(errors="replace"), re.M):
            status.append((rel, "variant", "", "", "", ""))
            continue
        M = {e["addr"]: (n, e.get("type") or "") for n, e in G.read_repl(repl).items() if e.get("addr") is not None
             and e["addr"] < CORE_PRIVATE and not (e.get("type") or "").startswith(MEMORY_TYPES)}
        A = set(M)
        if len(A) < MIN_SHARED:
            status.append((rel, "too-few-addresses", "", f"{len(A)}", "", ""))
            continue
        hits = collections.Counter(i for a in A for i in at.get(a, ()))
        if not hits:
            status.append((rel, "no-svd", "", f"0/{len(A)}", "", ""))
            continue
        top = max(hits.values())
        i, n = max(((j, c) for j, c in hits.items() if c == top),
                   key=lambda t: (_alike(repl.stem, keep[t[0]]["device"]), keep[t[0]]["score"]))
        cover = n / len(A)
        shared = [a for a in A if i in at.get(a, ())]
        agree = sum(_same_block(names[(i, a)], *M[a]) for a in shared) / len(shared)
        ok = cover >= MIN_COVER and n >= MIN_SHARED and agree >= MIN_NAME_AGREE
        f = str(Path(keep[i]["file"]).resolve()) if Path(keep[i]["file"]).is_absolute() else \
            str((HERE.parent / keep[i]["file"]).resolve())
        status.append((rel, "OK" if ok else "below", keep[i]["source"], f"{n}/{len(A)}", f"{agree:.2f}", f))
        if ok and repl.name not in base_pairs:
            rows.append(f"{repl.name}\t{f}")
    (out / "status.tsv").write_text("repl\tstate\tsource\tcover\tnames\tsvd\n" +
                                    "".join("\t".join(r) + "\n" for r in status))
    (out / "pairs_extra.tsv").write_text("".join(r + "\n" for r in rows))
    for r in status:
        print("\t".join(r[:5]), Path(r[5]).name if r[5] else "")
    print(len(rows), "new pairs;", sum(1 for r in status if r[1] == "OK"), "OK in total")


if __name__ == "__main__":
    main(*sys.argv[1:])
