"""Audit SVD cover for Renode cpu repls.

usage: python -I svdcover.py <renode dir> <gen dir> repl=svd[,svd] ...
Cover of a repl's non-memory addresses below CORE_PRIVATE by each SVD: exact base, base with the
TrustZone secure-alias bit flipped, or inside a peripheral's addressBlock (either form).
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[2])
import svdrepl as G  # noqa: E402

CORE_PRIVATE = 0xE0000000
ALIAS_BIT = 1 << 28
MEMORY_TYPES = ("Memory.",)
R = Path(sys.argv[1])
ENTRY = re.compile(r"^([A-Za-z_]\w*)\s*:\s*([\w.]+)?", re.M)
ADDR = re.compile(r"(?:sysbus\s+<?\s*|address:\s*)(0x[0-9A-Fa-f_]+)")


def all_addrs(path):
    """Every address each entry is registered at, over the file and its using parents: {addr: (name, type)}."""
    out = {}
    text = path.read_text(errors="replace")
    for u in re.findall(r'^using\s+"([^"]+)"', text, re.M):
        p = (path.parent / u) if u.startswith(".") else (R / u)
        if p.exists():
            out.update(all_addrs(p))
    ms = list(ENTRY.finditer(text))
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(text)
        blk = text[m.start():end]
        t = m.group(2) or ""
        if not t:  # an override of a parent's entry keeps the parent's type
            t = next((v[1] for v in out.values() if v[0] == m.group(1)), "")
        for a in ADDR.findall(blk):
            out[int(a.replace("_", ""), 16)] = (m.group(1), t)
    return out


def main():
    for spec in sys.argv[3:]:
        repl, svds = spec.split("=")
        path = R / "platforms" / "cpus" / repl
        M = {a: v for a, v in all_addrs(path).items() if a < CORE_PRIVATE}
        gm = {e["addr"] for e in G.read_repl(path).values() if e.get("addr") is not None and e["addr"] < CORE_PRIVATE}
        mem = {a for a, (n, t) in M.items() if t.startswith(MEMORY_TYPES)}
        A = sorted(set(M) - mem)
        blocks = {}
        for a in A:
            blocks.setdefault(M[a][0], []).append(a)
        print(f"\n### {repl}: {len(M)} addresses ({len(mem)} memory), {len(A)} peripheral addresses in {len(blocks)} blocks;"
              f" gen read_repl sees {len(gm)}")
        rows = {a: [] for a in A}
        for svd in svds.split(","):
            S = G.read_svd(Path(svd))
            P = S["peripherals"]
            at = {}
            for pn, p in P.items():
                at.setdefault(p["base"], []).append(pn)

            def hit(a):
                if a in at:
                    return "exact", at[a]
                if a ^ ALIAS_BIT in at:
                    return "alias", at[a ^ ALIAS_BIT]
                for b in (a, a ^ ALIAS_BIT):
                    for pn, p in P.items():
                        if p["size"] and p["base"] <= b < p["base"] + p["size"]:
                            return "inside" if b == a else "inside-alias", [pn]
                return None, []
            res = {a: hit(a) for a in A}
            cnt = {k: sum(1 for v in res.values() if v[0] == k) for k in ("exact", "alias", "inside", "inside-alias")}
            blk_cov = sum(1 for b, ads in blocks.items() if any(res[a][0] for a in ads))
            print(f"  {Path(svd).name}: device={S['name']} cpu={S['cpu']['name']} periph={len(P)} {cnt} "
                  f"addr={sum(cnt.values())}/{len(A)} blocks={blk_cov}/{len(blocks)}")
            for a in A:
                k, names = res[a]
                rows[a].append(f"{Path(svd).stem[-12:]}:{k or '-'}:{','.join(names[:2])}")
        for a in A:
            n, t = M[a]
            print(f"   {a:#010x} {n:24s} {t.split('.')[-1][:24]:24s} " + " | ".join(rows[a]))


if __name__ == "__main__":
    main()
