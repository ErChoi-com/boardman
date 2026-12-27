"""Write the stand-in manual texts the ADC recipe tests read (tests/data/modelgen_adc/manuals), from the real texts.

    python3 -I make_test_manuals.py <real manual text dir> <out dir>

The manuals are copyrighted and the repository is public, so no sentence of a manual is copied. A stand-in keeps
only what check_recipe reads, in the manual's own layout:
  - contents lines: section number, a placeholder title, dot leaders, page (the sections a recipe cites, and the
    entry after each, which ends its range);
  - list of figures lines (ST) or captions on the page (Puya's 图 n-m): figure number, placeholder, page;
  - pages a recipe cites, and the pages either side of each: the page's "n/total" marker and, of the names
    printed on the page, those a recipe or the chip's ADC block uses (register, field and signal names).
Which page names which field is a fact the tests check against, so it is taken from the real page; nothing else
of the page is.
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_recipe as C  # noqa: E402

NAME = re.compile(r"\b[A-Za-z][A-Za-z0-9_]{2,}\b")
IDENT = re.compile(r"[A-Z][A-Z0-9_]+|[a-z0-9]+_[a-z0-9_]+")   # a register, field or signal name, not a word


def cited():
    """{manual: (sections, pages, figures)} the recipes cite, and the words a cited page may need."""
    out, vocab = {}, {"ADC", "ADC1", "adc1_dma"}
    for path in sorted(glob.glob(os.path.join(HERE, "recipes", "*.json"))):
        text = open(path).read()
        rc = json.loads(text)
        vocab |= {w for w in NAME.findall(text) if IDENT.fullmatch(w)}
        def sources(x):                       # every *source string, as the parsed JSON has it (\u00a7 is §)
            if isinstance(x, dict):
                for k, v in x.items():
                    yield from ([v] if k.endswith("source") and isinstance(v, str) else sources(v))
            elif isinstance(x, list):
                for v in x:
                    yield from sources(v)
        for src in [*sources(rc), *rc.get("svd_wrong", {}).values()]:
            rm = None
            for part in re.finditer(rf"({C.DOC})|§(\d+(?:\.\d+)+)|(?:Fig(?:ure)?\.?|图)\s*(\d+(?:-\d+)?)|"
                                    r"p\.(\d+)(?:-(\d+))?", src):
                if part.group(1):
                    rm = part.group(1)
                    continue
                if not rm:
                    continue
                secs, pages, figs = out.setdefault(rm, (set(), set(), set()))
                if part.group(2):
                    secs.add(part.group(2))
                elif part.group(3):
                    figs.add(part.group(3))
                else:
                    a = int(part.group(4))
                    pages.update(range(a - 1, int(part.group(5) or a) + 2))
        svd = os.path.join(os.environ.get("SVD_ROOT", os.path.join(HERE, "..", "dl")), rc["svd_file"])
        if os.path.exists(svd):
            for off, regs in C.svd_block(svd, rc["svd_peripheral"]).items():
                for r in regs:
                    vocab |= {r["name"], C.short(r["name"])} | {f[0] for f in r["fields"]}
    return out, vocab


def stand_in(real, secs, pages, figs, vocab, puya=False):
    toc = C.contents(real)
    order = list(toc)
    keep = set()
    for s in secs:
        if s in toc:
            i = order.index(s)
            keep |= set(order[i:i + 2])
    for s in list(keep):                     # the entry after a kept one ends its range: keep it too
        i = order.index(s)
        keep |= set(order[i:i + 2])
    lead = "......" if puya else " . . . . . . . ."
    lines = [f"{s}     Section {s}{lead} {toc[s][0]}" for s in order if s in keep]
    if not puya:
        allfig = C.figures(real)
        lines += [f"Figure {f}.  Figure {f}{lead} {allfig[f]}" for f in sorted(figs) if f in allfig]
        figpages = {}
    else:
        allfig = C.figures(real)
        figpages = {}
        for f in figs:
            if f in allfig:
                figpages.setdefault(allfig[f], []).append(f)
        pages = pages | set(figpages)
    real_pages = C.manual_pages(real)
    total = re.search(r"\b\d{1,4}/(\d{3,4})\b", "".join(real_pages.values())).group(1)
    body = ["\n".join(lines)]
    for p in sorted(pages):
        if p not in real_pages:
            continue
        names = sorted({w for w in NAME.findall(real_pages[p]) if w in vocab})
        caps = [f"图 {f} Figure {f}" for f in sorted(figpages.get(p, []))] if puya else []
        body.append("\n".join(caps + [" ".join(names[i:i + 8]) for i in range(0, len(names), 8)]
                              + ["", f"{p}/{total}"]))
    return ("Stand-in for the manual's contents and the pages the ADC recipes cite; not the manual's text "
            "(modelgen/adc/make_test_manuals.py).\n\f" + "\n\f".join(body) + "\n")


def main(real_dir, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    want, vocab = cited()
    want.setdefault("PY32F030_RM", (set(), set(), set()))
    if "PY32F030_RM" in want:                # the reader's test of Puya's layout (tests/test_modelgen_adc.py)
        s, p, f = want["PY32F030_RM"]
        want["PY32F030_RM"] = (s | {"14.3", "14.10.8"}, p, f | {"14-1"})
    for rm, (secs, pages, figs) in sorted(want.items()):
        real = os.path.join(real_dir, rm.lower() + ".txt")
        if not os.path.exists(real):
            print(f"{rm}: no text in {real_dir}, skipped")
            continue
        text = stand_in(real, secs, pages, figs, vocab, puya=not rm.startswith("RM"))
        with open(os.path.join(out_dir, rm.lower() + ".txt"), "w", encoding="utf-8") as f:
            f.write(text)
        print(f"{rm}: {len(secs)} sections, {len(pages)} pages, {len(figs)} figures")


if __name__ == "__main__":
    main(*sys.argv[1:3])
