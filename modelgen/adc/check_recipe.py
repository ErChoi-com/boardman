"""Check an ADC recipe against the chip's SVD, the section list and the manual. It never fills anything in.

    python3 -I check_recipe.py <recipe.json> <svd dir root> <manual text dir> [sections.json]

Checks, each reported in plain words:
  registers   every register the recipe names is in the SVD's ADC block at that offset with that reset value,
              and every register the SVD has there is named in the recipe;
  fields      every field the recipe gives is an SVD field at that register and bits (or is covered exactly
              by SVD fields), and no SVD field of the same name sits elsewhere in the block;
  sections    every section names a version that sections.json lists, has the fields that version needs,
              goes with the other sections' versions, and uses only the keys and values listed;
  not_modelled  each is a field, with what it switches on;
  svd_wrong   where the recipe says the SVD is wrong, it is given a source, and the SVD does differ there;
  sources     every section and flag has a source; each cited manual page mentions a field or bit the
              section uses.
Exit code 0 when nothing is wrong, 1 otherwise. Notes are not faults.
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))


def num(x):
    if isinstance(x, int):
        return x
    return int(x, 16) if str(x).lower().startswith("0x") else int(x)


def svd_block(path, name):
    root = ET.parse(path).getroot()
    ps = {p.findtext("name"): p for p in root.iter("peripheral")}
    p = ps[name]
    base = ps[p.get("derivedFrom")] if p.get("derivedFrom") else p
    regs = {}
    for r in base.iter("register"):
        off = num(r.findtext("addressOffset"))
        rst = r.findtext("resetValue")
        fields = []
        for f in r.iter("field"):
            lo, w = f.findtext("bitOffset"), f.findtext("bitWidth")
            if lo is None:
                rng = f.findtext("bitRange") or ""
                m = re.match(r"\[(\d+):(\d+)\]", rng)
                hi, lo = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
                w = hi - lo + 1
            fields.append((f.findtext("name"), int(lo), int(w or 1)))
        regs.setdefault(off, []).append({"name": r.findtext("name"), "reset": num(rst) if rst else None,
                                         "fields": fields})
    return regs


def short(n):
    return re.sub(r"^ADC\d*_", "", n or "")


# A reference manual's name in a citation: ST's RMnnnn, or another maker's <CHIP>_RM (PY32F030_RM). Its text is
# <name in lower case>.txt in the manual directory.
DOC = r"RM\d{4}|[A-Z][A-Z0-9]+_RM"
LEADER = r"(?:(?:\s\.)+|\s*\.{3,})"   # contents dot leaders: ST's " . . ." or Puya's "......"


def manual_pages(txt):
    pages = {}
    with open(txt, encoding="utf-8", errors="replace") as f:
        text = f.read()
    for pg in text.split("\f"):
        m = re.search(r"\b(\d{1,4})/\d{3,4}\b", pg[-600:]) or re.search(r"\b(\d{1,4})/\d{3,4}\b", pg[:600])
        if m:
            pages.setdefault(int(m.group(1)), "")
            pages[int(m.group(1))] += pg
    return pages


def contents(txt):
    """{section number: (first page, page of the next section)} from the manual's table of contents."""
    toc, pending = [], None
    with open(txt, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    for ln in lines:
        m = re.match(rf"^\s*(\d+(?:\.\d+)+)\.?\s+\S.*?{LEADER}\s*(\d+)\s*$", ln)
        if m:
            toc.append((m.group(1), int(m.group(2))))
            pending = None
            continue
        if pending:                                    # a title that wrapped: the page is on the next line
            m = re.match(rf"^\s*\S.*?{LEADER}\s*(\d+)\s*$", ln)
            if m:
                toc.append((pending, int(m.group(1))))
            pending = None
        m = re.match(r"^\s+(\d+(?:\.\d+)+)\s+[A-Z]\S*(?:\s\S+)*\s*$", ln)
        if m and "/" not in ln and len(m.group(1)) < 9:
            pending = m.group(1)
    out = {}
    for i, (sec, pg) in enumerate(toc):
        if sec not in out:
            out[sec] = (pg, toc[i + 1][1] if i + 1 < len(toc) else pg)
    return out


def figures(txt):
    """{figure number: page} from the manual's list of figures; for a manual with none (Puya's), from the
    captions on the pages ("图 14-3 ...")."""
    out = {}
    for pg, text in manual_pages(txt).items():
        for m in re.finditer(r"^\s*图\s*(\d+-\d+)\s", text, re.M):
            out.setdefault(m.group(1), pg)
    with open(txt, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    for ln in lines:
        m = re.match(r"^\s*Figure\s+(\d+)\..*?(?:\s\.)+\s*(\d+)\s*$", ln)
        if m:
            out.setdefault(m.group(1), int(m.group(2)))
    return out


def check(recipe_path, svd_root, manual_dir, sections_path=os.path.join(HERE, "sections.json")):
    with open(recipe_path, encoding="utf-8") as f:
        rc = json.load(f)
    with open(sections_path, encoding="utf-8") as f:
        spec = json.load(f)["sections"]
    faults, notes = [], []
    svd = svd_block(os.path.join(svd_root, rc["svd_file"]), rc["svd_peripheral"])

    wrong = rc.get("svd_wrong", {})             # "REG.reset" or "REG.FIELD": the manual's word against the SVD's
    differs = set()

    def svd_fault(key, text):
        differs.add(key)
        if key in wrong:
            notes.append(f"{text}; the recipe follows {wrong[key]}")
        else:
            faults.append(text)

    # registers
    named = {}
    for n, r in rc["registers"].items():
        off = num(r["offset"])
        named[n] = off
        if off not in svd:
            faults.append(f"register {n}: the SVD has no register at 0x{off:X}")
            continue
        names = [short(x["name"]) for x in svd[off]]
        if short(n) not in names:
            notes.append(f"register {n} at 0x{off:X}: the SVD names it {'/'.join(names)}")
        resets = {x["reset"] for x in svd[off] if x["reset"] is not None}
        if resets and num(r.get("reset", 0)) not in resets:
            svd_fault(f"{n}.reset", f"register {n}: reset 0x{num(r.get('reset', 0)):X}, the SVD says "
                                    f"{'/'.join(f'0x{v:X}' for v in sorted(resets))}")
    for off, rs in sorted(svd.items()):
        if off not in named.values():
            faults.append(f"the SVD has {'/'.join(x['name'] for x in rs)} at 0x{off:X}, which the recipe does not name")

    # fields
    allf = {}
    for off, rs in svd.items():
        for x in rs:
            for fn, lo, w in x["fields"]:
                allf.setdefault(fn.upper(), []).append((off, lo, w))
    for role, f in rc["fields"].items():
        reg, lo = f[0], f[1]
        w = f[2] if len(f) > 2 else 1
        if reg not in named:
            faults.append(f"field {role}: register {reg} is not in the recipe's registers")
            continue
        off = named[reg]
        sf = [y for x in svd.get(off, []) for y in x["fields"]]
        exact = [n for n, l, ww in sf if l == lo and ww == w]
        if not exact:
            bits = set(range(lo, lo + w))
            cover = [(n, l, ww) for n, l, ww in sf if set(range(l, l + ww)) <= bits]
            got = set().union(*[set(range(l, l + ww)) for _, l, ww in cover]) if cover else set()
            if got == bits:
                notes.append(f"field {role} ({reg} bits {lo}..{lo + w - 1}) is made of the SVD's fields "
                             f"{cover[0][0]}..{cover[-1][0]}")
            else:
                inside = [n for n, l, ww in sf if l <= lo and lo + w <= l + ww]
                if inside:
                    notes.append(f"field {role} ({reg} bits {lo}..{lo + w - 1}) is part of the SVD's field {inside[0]}")
                else:
                    svd_fault(f"{reg}.{role}", f"field {role}: the SVD has no field at {reg} bits {lo}..{lo + w - 1}")
        same = allf.get(role.upper(), [])
        if same and not any(o == off and l == lo for o, l, _ in same):
            o, l, _ = same[0]
            faults.append(f"field {role}: the recipe puts it at {reg} bit {lo}, the SVD has {role} at "
                          f"offset 0x{o:X} bit {l}")

    for key in wrong:
        if key not in differs:
            faults.append(f"svd_wrong {key}: the SVD does not differ from the recipe there")
    for role, what in rc.get("not_modelled", {}).items():
        if role not in rc["fields"]:
            faults.append(f"not_modelled {role} is not a field")
        if not what:
            faults.append(f"not_modelled {role}: what it switches on is not given")

    # sections
    secs = rc.get("sections", {})
    for name in spec:
        if name not in secs:
            faults.append(f"section {name} is missing")
    for name, s in secs.items():
        if name not in spec:
            faults.append(f"section {name} is not a known section")
            continue
        sp = spec[name]
        s = s if isinstance(s, dict) else {"version": s}
        if "versions" in sp:
            v = s.get("version")
            if v == "none_fits":
                faults.append(f"section {name}: the chip fits no version ({s.get('why', 'no reason given')})")
                continue
            if v not in sp["versions"]:
                faults.append(f"section {name}: version '{v}' is not one of {', '.join(sp['versions'])}")
                continue
            vs = sp["versions"][v]
            for n in vs.get("needs", []):
                if n not in rc["fields"]:
                    faults.append(f"section {name} version {v} needs field {n}, which the recipe does not give")
            for other, allowed in vs.get("with", {}).items():
                ov = (secs.get(other) or {}).get("version") if isinstance(secs.get(other), dict) else secs.get(other)
                if ov not in allowed:
                    faults.append(f"section {name} version {v} goes only with {other} {'/'.join(allowed)}, "
                                  f"the recipe has {other} {ov}")
            for k, allowed in vs.get("keys", {}).items():
                if k in s and isinstance(allowed, list) and s[k] not in allowed:
                    faults.append(f"section {name}: {k} '{s[k]}' is not one of {', '.join(allowed)}")
                if k in s and allowed == "field" and s[k] not in rc["fields"]:
                    faults.append(f"section {name}: {k} {s[k]} is not a field")
            if v == "until_read":
                for k in ("field", "value"):
                    if k not in s:
                        faults.append(f"section {name}: {k} is not given")
            if v == "adcal" and "factor_table" in s:
                t = s["factor_table"]
                if t.get("register") not in rc["registers"]:
                    faults.append(f"section calibration: factor_table register {t.get('register')} is not a register")
                for k in ("index", "capture"):
                    if t.get(k) not in rc["fields"]:
                        faults.append(f"section calibration: factor_table {k} {t.get(k)} is not a field")
            if v == "sqr":
                for slot in s.get("slots", []):
                    if slot not in rc["fields"]:
                        faults.append(f"section channels: slot {slot} is not a field")
            if v == "swstart":
                for k in s.get("requires", {}):
                    if k not in rc["fields"]:
                        faults.append(f"section start: requires {k}, which is not a field")
        for n in sp.get("needs", []):
            if n not in rc["fields"]:
                faults.append(f"section {name} needs field {n}, which the recipe does not give")
        if name == "flags":
            for fl, d in s.items():
                if fl == "source":
                    continue
                if fl not in rc["fields"]:
                    faults.append(f"flag {fl} is not a field")
                for k, allowed in sp["keys"].items():
                    vals = d.get(k)
                    for x in (vals if isinstance(vals, list) else [vals] if vals else []):
                        if x not in allowed:
                            faults.append(f"flag {fl}: {k} '{x}' is not one of {', '.join(allowed)}")
                if "source" not in d:
                    faults.append(f"flag {fl} has no source")
        if name == "overrun":
            for k, allowed in sp["keys"].items():
                if k in s and s[k] not in allowed:
                    faults.append(f"section overrun: {k} '{s[k]}' is not one of {', '.join(allowed)}")
            for n in sp["with_field"].get(s.get("when"), []):
                if n not in rc["fields"]:
                    faults.append(f"section overrun when={s.get('when')} needs field {n}")
            if s.get("keep") == "ovrmod" and "OVRMOD" not in rc["fields"]:
                faults.append("section overrun keep=ovrmod needs field OVRMOD")
        # Every behaviour the module would otherwise default is required here, so nothing is filled in
        # silently: write the value, or not_known where the key allows it.
        if name == "flags":
            for fl, d in s.items():
                if fl != "source" and isinstance(d, dict) and "clear" not in d:
                    faults.append(f"flag {fl}: how it clears (clear) is not given")
            if isinstance(s.get("EOC"), dict) and "when" not in s["EOC"]:
                faults.append("flag EOC: when it is set (when) is not given")
        if name == "overrun":
            need = ["when"] if s.get("when") == "never" else list(sp["keys"])
            for k in need:
                if k not in s:
                    faults.append(f"section overrun: {k} is not given")
        if name == "data":
            if "left_shift" in s and s["left_shift"] not in rc["fields"]:
                faults.append(f"section data: left_shift {s['left_shift']} is not a field")
            if "fifo" in s and "OVRMOD" not in rc["fields"]:
                faults.append("section data: a fifo needs field OVRMOD, which switches it off")
            res = s.get("resolution")
            if res is None:
                faults.append("section data: resolution is not given")
            elif isinstance(res, dict):
                if res.get("field") not in rc["fields"]:
                    faults.append(f"section data: resolution field {res.get('field')} is not a field")
                w = rc["fields"].get(res.get("field"), [None, 0, 0])[2]
                vals = res.get("values", {})
                if w and len(vals) != 2 ** w:
                    faults.append(f"section data: resolution gives {len(vals)} values for a {w}-bit field")
                if 6 in vals.values() and "align6" not in s:
                    faults.append("section data: 6-bit data, but align6 is not given")
        if name == "interrupts":
            for fl, en in s.items():
                if fl != "source" and (fl not in rc["fields"] or en not in rc["fields"]):
                    faults.append(f"interrupt {fl} -> {en}: both must be fields")
        if name == "data":
            res = s.get("resolution")
            if isinstance(res, dict) and res.get("field") not in rc["fields"]:
                faults.append(f"section data: resolution field {res.get('field')} is not a field")
        if "source" not in s and name != "flags":
            faults.append(f"section {name} has no source")

    # the DMA request line (chip wiring, not ADC behaviour): needs a source that mentions ADC
    dr = rc.get("dma_request")
    if dr is None:
        notes.append("no dma_request: the ADC's DMA requests go nowhere")
    elif not isinstance(dr.get("number"), int) or not dr.get("to") or "source" not in dr:
        faults.append("dma_request needs 'to', an integer 'number' and a 'source'")

    # sources: each cited page mentions something the section uses
    cache = {}
    if "size_source" not in rc:
        faults.append("the block size has no source (size_source)")
    checked = list(secs.items()) + ([("dma_request", dict(dr, words="ADC"))] if dr and "source" in dr else []) \
        + ([("size", {"source": rc["size_source"]})] if "size_source" in rc else []) \
        + [(f"svd_wrong {k}", {"source": v}) for k, v in wrong.items()]
    for name, s in checked:
        if not isinstance(s, dict):
            continue
        items = [(name, s)] + ([(f"flag {k}", v) for k, v in s.items() if isinstance(v, dict)] if name == "flags" else [])
        for what, d in items:
            src = d.get("source", "")
            words = set()
            for v in d.values():
                for x in (v if isinstance(v, list) else [v] if isinstance(v, str) else list(v) if isinstance(v, dict) else []):
                    if isinstance(x, str) and x in rc["fields"]:
                        words.add(x)
            if what.startswith("flag "):
                words.add(what[5:])
            if what in ("dma_request", "size"):
                words = {"ADC", "ADC1", "adc1_dma"}
            if what.startswith("svd_wrong "):           # the register, by itself: its page is cited for it
                words = {"ADC_" + what[10:].split(".")[0]}
            if "versions" in spec.get(name, {}) and d.get("version") in spec[name]["versions"]:
                vs = spec[name]["versions"][d["version"]]
                words |= set(vs.get("needs", [])) | {f for f in vs.get("optional", []) if f in rc["fields"]}
            for w in list(words):
                if w in rc["fields"]:
                    reg = short(rc["fields"][w][0])
                    words |= {reg, re.sub(r"\d+$", "x", reg)}
            words |= {w for w in re.findall(r"\b[A-Z][A-Z0-9_]{2,}\b", src) if not re.fullmatch(DOC, w)}
            words = {w.replace("DR_DATA", "DR").replace("DMA_EN", "DMA") for w in words}
            cites, rm, sec, fig = [], None, None, None
            for part in re.finditer(rf"({DOC})|§(\d+(?:\.\d+)+)|(?:Fig(?:ure)?\.?|图)\s*(\d+(?:-\d+)?)|p\.(\d+)(?:-(\d+))?", src):
                if part.group(1):
                    rm, sec, fig = part.group(1), None, None
                elif part.group(2):
                    sec = part.group(2)
                elif part.group(3):
                    fig = part.group(3)
                elif rm:
                    a = int(part.group(4))
                    txt = os.path.join(manual_dir, rm.lower() + ".txt")
                    if fig:                            # a figure is a picture: check the list of figures instead
                        figs = cache.setdefault(rm + " figs", figures(txt) if os.path.exists(txt) else {})
                        if figs.get(fig) != a:
                            faults.append(f"{what}: {rm} Figure {fig} is on p.{figs.get(fig)}, not p.{a}")
                        fig = None
                        continue
                    cites.append((rm, a, int(part.group(5) or a)))
                    if sec and os.path.exists(txt):
                        toc = cache.setdefault(rm + " toc", contents(txt))
                        if sec not in toc:
                            faults.append(f"{what}: {rm} has no section {sec} in its contents")
                        elif not toc[sec][0] <= a <= toc[sec][1]:
                            faults.append(f"{what}: {rm} §{sec} is on p.{toc[sec][0]}-{toc[sec][1]}, not p.{a}")
                    sec = None
            for rm, a, b in cites:
                txt = os.path.join(manual_dir, rm.lower() + ".txt")
                if not os.path.exists(txt):
                    notes.append(f"{what}: {rm} is not in {manual_dir}, page not checked")
                    continue
                pages = cache.setdefault(rm, manual_pages(txt))
                text = "".join(pages.get(p, "") for p in range(a, b + 1))
                if not text:
                    faults.append(f"{what}: {rm} has no page {a}" + (f"-{b}" if b != a else ""))
                elif words and not any(re.search(rf"\b{re.escape(w)}\b", text) for w in words):
                    faults.append(f"{what}: {rm} p.{a}{'-' + str(b) if b != a else ''} mentions none of "
                                  f"{', '.join(sorted(words))}")
            if what.startswith("svd_wrong ") and not cites:
                faults.append(f"{what}: no page of the manual is cited for it")
            if src and not re.search(rf"{DOC}|ES\d{{4}}|AN\d{{4}}", src):
                notes.append(f"{what}: source names no maker's document: {src}")
    return faults, notes


def main(argv):
    faults, notes = check(*argv[1:5])
    for n in notes:
        print("note: " + n)
    for f in faults:
        print("WRONG: " + f)
    print(f"{len(faults)} faults, {len(notes)} notes")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
