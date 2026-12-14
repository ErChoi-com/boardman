"""Does a generated chip model run the same firmware as the shipped one?

usage: python -I compare.py <renode dir> <shadow renode dir> <official robot_output.xml> <pairs.tsv> <out dir>

For each paired Cortex-M chip: learn from every other chip (leave-one-out), generate its peripherals from
its SVD, and build a hybrid model = the shipped file with every peripheral the SVD describes replaced by
the generated one (memories, core, and blocks outside the SVD stay: an SVD does not describe them).
The hybrid is written over platforms/cpus/<chip>.repl in a shadow copy of Renode, and every robot test
that passed officially and loads that chip is rerun there.  Same verdict = recreated.
"""
import json, re, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import svdrepl as G
G.ENUMS = json.loads((Path(__file__).parent / "enums.json").read_text())

CORE_PRIVATE = 0xE0000000
RUNNER_ARGS = ["--exclude", "exclude_windows", "--exclude", "exclude_portable", "--skip", "skip_windows",
               "--test-timeout", "300", "-j", "2", "-P", "0"]


def flatten(repl: Path, root: Path, seen=None) -> str:
    seen = seen or set()
    if repl in seen:
        return ""
    seen.add(repl)
    out = []
    for line in repl.read_text(errors="replace").splitlines():
        m = re.match(r'^using\s+"([^"]+)"', line)
        if m:
            inc = (repl.parent / m.group(1)) if m.group(1).startswith(".") else (root / m.group(1))
            out.append(flatten(inc.resolve(), root, seen))
        else:
            out.append(line)
    return "\n".join(out)


def drop_blocks(text: str, names: set) -> str:
    out, skip, string = [], False, False
    for line in text.splitlines():
        if line and not string and not line[0].isspace() and not line.startswith("//"):
            m = re.match(r"^(\w+)\s*:", line)
            skip = bool(m and m.group(1) in names)
        string ^= line.count(G.MULTILINE) % 2 == 1         # lines of a multi-line string declare nothing
        if not skip:
            out.append(line)
    return "\n".join(out)


def declared_by_dependents(chip: str, R: Path) -> set:
    """Names declared in repl files that build on this chip (variants, boards): generated names must not take them."""
    names, reach, changed = set(), {f"cpus/{chip}.repl", f"./{chip}.repl"}, True
    files = list((R / "platforms").rglob("*.repl"))
    while changed:
        changed = False
        for f in files:
            t = f.read_text(errors="replace")
            key = f.relative_to(R / "platforms").as_posix()
            if key not in reach and any(r in t for r in reach):
                reach |= {key, "./" + f.name}
                names |= set(re.findall(r"^(\w+)\s*:\s*[\w.]+\s*@", t, re.M))   # declarations, not updates
                changed = True
    return names


def hybrid(chip_repl: Path, svd: Path, known, catalogue, root: Path, out: Path = None) -> tuple[str, dict]:
    ship = G.read_repl(chip_repl)
    bases = {p["base"] for p in G.read_svd(svd)["peripherals"].values()}
    dependents = declared_by_dependents(chip_repl.stem, root)
    model, missing = G.generate(svd, known, catalogue, reserved=G.outside_svd(ship, G.read_svd(svd)))
    bases |= {g["addr"] for g in model["peripherals"].values()}     # a block placed at its register window
    at = lambda e: e.get("addrs") or ([e["addr"]] if e.get("addr") is not None else [])
    replaced = {n for n, e in ship.items() if any(a in bases and a < CORE_PRIVATE for a in at(e))}
    keep = (set(ship) - replaced) | dependents
    # the platform's other files and the tests name blocks as the shipped file does: a generated block
    # standing where a shipped one stood takes its name
    by_addr = {a: n for n in sorted(replaced) for a in at(ship[n])}
    taken, mapping = set(), {}
    for gname, g in sorted(model["peripherals"].items(), key=lambda t: t[1]["addr"]):
        sname = by_addr.get(g["addr"])
        if sname and sname not in taken and sname not in dependents:
            mapping[gname] = sname
            taken.add(sname)
    G.rename(model, mapping)
    text = drop_blocks(flatten(chip_repl, root), replaced)
    G.write_repl(model, Path(out or sys.argv[5]) / f"{chip_repl.stem}.gen.repl")
    blocks = [b for b in G.repl_text(model, core=False).split("\n\n") if b.strip()]   # the shipped core stays
    renamed = []
    for b in blocks:
        name = b.split(":", 1)[0]
        if name in keep:
            b = f"{name}_gen" + b[len(name):]
        renamed.append(b)
    text, pruned = G.prune_dangling(text.rstrip() + "\n\n" + "\n\n".join(renamed) + "\n")
    return text, {"replaced": len(replaced), "generated": len(model["peripherals"]), "missing": len(missing),
                  "renamed": len(mapping), "pruned": pruned}


def official(xml_path: Path):
    """{(suite file, test name): 'PASS'|'FAIL'|'SKIP'}."""
    res = {}
    for suite in ET.parse(xml_path).getroot().iter("suite"):
        src = suite.get("source")
        for t in suite.findall("test"):
            st = t.find("status")
            res[(Path(src).name if src else "?", t.get("name"))] = st.get("status")
    return res


PATH_TOKEN = re.compile(r"[\w./$\-]+\.(?:repl|resc)(?![\w.])")
COMMENT = {".repl": "//", ".resc": "#", ".robot": "#"}


def references(f: Path, R: Path) -> set:
    """Root-relative paths of the repl/resc files that f really refers to (comments ignored)."""
    refs = set()
    for line in f.read_text(errors="replace").splitlines():
        mark = COMMENT[f.suffix]
        if f.suffix == ".repl" or line.lstrip().startswith(mark):    # '#' may be inside a robot/resc value
            line = line.split(mark)[0]
        for tok in PATH_TOKEN.findall(line):
            tok = tok.lstrip("@").replace("$ORIGIN/", "./")
            if tok.startswith(("platforms/", "scripts/", "tests/")):
                target = R / tok
            else:                                   # ./x, ../x or bare name: relative to the referring file
                target = f.parent / tok
            try:
                refs.add(target.resolve().relative_to(R.resolve()).as_posix())
            except ValueError:
                pass
    return refs


def suites_loading(chip: str, tests: Path, R: Path):
    """Robot files whose setup reaches platforms/cpus/<chip>.repl, directly or via a board, resc or variant."""
    reach = {f"platforms/cpus/{chip}.repl"}
    files = {f.relative_to(R).as_posix(): references(f, R)
             for f in list((R / "platforms").rglob("*.repl")) + list((R / "scripts").rglob("*.resc"))}
    changed = True
    while changed:
        changed = False
        for rel, refs in files.items():
            if rel not in reach and refs & reach:
                reach.add(rel)
                changed = True
    return [rb for rb in tests.rglob("*.robot") if references(rb, R) & reach]


def run_suites(shadow: Path, suites, out: Path):
    n = 0
    while (out / f"try{n}").exists():
        n += 1
    out = out / f"try{n}"                       # Renode's log naming fails on reused absolute result dirs
    out.mkdir(parents=True)
    py = Path(sys.executable)
    cmd = [str(py), str(shadow / "tests" / "run_tests.py"), "--css-file", str(shadow / "tests" / "robot.css"),
           *RUNNER_ARGS, "--robot-framework-remote-server-full-directory", str(shadow),
           "--robot-framework-remote-server-name=renode.exe", "-r", ".", *map(str, suites)]
    p = subprocess.run(cmd, cwd=out, capture_output=True, text=True, errors="replace", timeout=3600)
    (out / "runner.log").write_text(p.stdout + p.stderr, encoding="utf-8")
    x = out / "robot_output.xml"
    return official(x) if x.exists() else {}


def main(R, shadow, off_xml, pairs_tsv, out):
    R, shadow, out = Path(R).resolve(), Path(shadow).resolve(), Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    cpus = R / "platforms" / "cpus"
    P = [(cpus / l.split("\t")[0], Path(l.split("\t")[1])) for l in Path(pairs_tsv).read_text().splitlines() if l]
    catalogue = json.loads((Path(__file__).parent / "classes.json").read_text())
    base = official(Path(off_xml))
    report = {}
    only = set(sys.argv[6:])
    for repl, svd in P:
        if only and repl.stem not in only:
            continue
        if "nvic" not in G.read_repl(repl):
            continue                                                # generator writes NVIC wiring only
        dev = (G.read_svd(svd)["name"] or "").upper()
        known = G.learn([(r, s) for r, s in P if r != repl and (G.read_svd(s)["name"] or "").upper() != dev])
        text, stats = hybrid(repl, svd, known, catalogue, R)
        suites = suites_loading(repl.stem, shadow / "tests", shadow)
        passed = {k for k, v in base.items() if v == "PASS" and k[0] in {s.name for s in suites}}
        if not passed:
            report[repl.stem] = {**stats, "note": "no officially passing test loads it"}
            print(repl.stem, "no reference test", flush=True)
            continue
        (out / f"{repl.stem}.hybrid.repl").write_text(text, encoding="utf-8")
        target = shadow / "platforms" / "cpus" / repl.name
        original = target.read_text(errors="replace")
        try:
            target.write_text(text, encoding="utf-8")
            got = run_suites(shadow, sorted({s for s in suites if s.name in {k[0] for k in passed}}), out / repl.stem)
        finally:
            target.write_text(original, encoding="utf-8")
        same = sorted(f"{s}::{t}" for (s, t) in passed if got.get((s, t)) == "PASS")
        lost = sorted(f"{s}::{t}" for (s, t) in passed if got.get((s, t)) != "PASS")
        report[repl.stem] = {**stats, "reference_tests": len(passed), "still_pass": len(same), "lost": lost}
        print(f"{repl.stem:22s} reference tests {len(passed):3d}  still pass {len(same):3d}  "
              f"(replaced {stats['replaced']}, generated {stats['generated']})", flush=True)
    (out / "compare.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:6])
