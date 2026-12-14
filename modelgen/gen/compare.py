"""Does a generated chip model run the same firmware as the shipped one?

usage: python -I compare.py <renode dir> <shadow renode dir> <official robot_output.xml> <pairs.tsv> <out dir> [chips...]
(Renode's robot runner needs robotframework etc. from Renode's tests/requirements.txt in the Python running this.)
If the official results file does not exist, the suites are first run on the unmodified shadow and their
results written there.

For each paired Cortex-M chip: learn from every other chip (leave-one-out), generate its peripherals from
its SVD, and build a hybrid model = the shipped file with every peripheral the SVD describes replaced by
the generated one (memories, core, and blocks outside the SVD stay: an SVD does not describe them).  A shipped
block at an SVD peripheral the generator left out is not kept: it is missing from the hybrid, as from a
generated model, and counted in "left_out".
The hybrid is written over platforms/cpus/<chip>.repl in a shadow copy of Renode, and every robot test
that passed officially and loads that chip is rerun there.  Same verdict = recreated.
"""
import json, re, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import svdrepl as G
G.ENUMS = json.loads((Path(__file__).parent / "enums.json").read_text())

from common import HOST_TAG, read_pairs, renode_server

CORE_PRIVATE = 0xE0000000
SUITE_SECONDS = 900                 # runner time allowed per suite file, beyond its tests' own limit
TEST_SECONDS = 300                  # the runner stops a test after this long
RUNNER_ARGS = ["--exclude", f"exclude_{HOST_TAG}", "--exclude", "exclude_portable", "--skip", f"skip_{HOST_TAG}",
               "--test-timeout", str(TEST_SECONDS), "-j", "2", "-P", "0"]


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
    """The repl text without the named entries; an entry runs to the next declaration (a multi-line string
    and a multi-line '@ { ... }' registration, whose '}' may stand in the first column, belong to it)."""
    out, skip, string, depth = [], False, False, 0
    for line in text.splitlines():
        code = line.split("//")[0]
        if line and not string and depth <= 0 and not line[0].isspace() and not line.startswith("//"):
            m = re.match(r"^(\w+)\s*:", line)
            skip = bool(m and m.group(1) in names)
            depth = 0
        if not string:
            depth += code.count("{") - code.count("}")
        string ^= line.count(G.MULTILINE) % 2 == 1         # lines of a multi-line string declare nothing
        if not skip:
            out.append(line)
    return "\n".join(out)


DECLARATION = re.compile(r"^(\w+)\s*:\s*[\w.]+\s*@(.*)$", re.M)          # declarations, not updates
SYSBUS_AT = re.compile(r"^\s*sysbus\s+<?\s*(0x[0-9A-Fa-f_]+)")


def declared_by_dependents(chip: str, R: Path) -> dict:
    """Blocks declared in repl files that build on this chip (variants, boards) -> the sysbus address they
    are declared at (None elsewhere).  Generated blocks take neither their names nor their addresses: a
    variant or board adds what the shipped chip leaves out (stm32l072's rng, ramn's pwr shim)."""
    found, reach, changed = {}, {f"cpus/{chip}.repl", f"./{chip}.repl"}, True
    files = list((R / "platforms").rglob("*.repl"))
    while changed:
        changed = False
        for f in files:
            t = f.read_text(errors="replace")
            key = f.relative_to(R / "platforms").as_posix()
            if key not in reach and any(r in t for r in reach):
                reach |= {key, "./" + f.name}
                for name, where in DECLARATION.findall(t):
                    m = SYSBUS_AT.match(where)
                    found.setdefault(name, int(m.group(1).replace("_", ""), 16) if m else None)
                changed = True
    return found


def fit_inside(model: dict, rest: dict, at, known) -> set:
    """Shipped blocks left standing inside a generated block's SVD address block: one at a register the
    generated block models (svdrepl.models: a ticker shim on CNT inside a TIM5 built as STM32_Timer) goes; any
    other stays (FDCAN message RAM past FDCAN1's registers; a flipflop shim on CSR1 inside a PWR built from
    another chip's CR1 shim), and the generated block is narrowed clear of those: to its register window,
    aligned as _windows does, else to what lies before the first of them.  rest holds no block at a generated
    block's own address (hybrid replaces those first).  Returns the names that go; the model's notes record
    each narrowing."""
    gone = set()
    for gname, g in model["peripherals"].items():
        lo, hi = g["addr"], g["addr"] + (g.get("size") or 1)
        inside = {n: a for n, e in rest.items() for a in at(e) if lo <= a < hi and a < CORE_PRIVATE}
        stay = {n: a for n, a in inside.items() if not G.models(g, a, known)}
        a0, a1 = lo, hi
        if stay:
            regs = g.get("registers")
            windows = [(regs[0] - regs[0] % al, regs[1] + -regs[1] % al) for al in (G.REGISTER_WINDOW_ALIGN, G.WORD)
                       if regs] + [(lo, min(stay.values()))]
            a0, a1 = next(w for w in windows if not any(w[0] <= a < w[1] for a in stay.values()))
            g["addr"], g["size"] = a0, a1 - a0
            model.setdefault("notes", []).append(f"{gname}: narrowed to <0x{a0:X}, +0x{a1 - a0:X}> "
                                                 f"clear of {', '.join(sorted(stay))}")
        gone |= {n for n, a in inside.items() if n not in stay and a0 <= a < a1}
    return gone


def hybrid(chip_repl: Path, svd: Path, known, catalogue, root: Path, out: Path = None) -> tuple[str, dict]:
    ship = G.read_repl(chip_repl)
    bases = {p["base"] for p in G.read_svd(svd)["peripherals"].values()}
    dependents = declared_by_dependents(chip_repl.stem, root)
    model, missing = G.generate(svd, known, catalogue, reserved=G.outside_svd(ship, G.read_svd(svd)))
    claimed = [a for a in dependents.values() if a is not None]
    yielded = sorted(n for n, g in model["peripherals"].items()
                     if any(g["addr"] <= a < g["addr"] + (g.get("size") or 1) for a in claimed))
    for n in yielded:                            # a variant or board declares its own block there
        model["peripherals"].pop(n)
    bases |= {g["addr"] for g in model["peripherals"].values()}     # a block placed at its register window
    at = lambda e: e.get("addrs") or ([e["addr"]] if e.get("addr") is not None else [])
    replaced = {n for n, e in ship.items() if any(a in bases and a < CORE_PRIVATE for a in at(e))}
    replaced |= fit_inside(model, {n: e for n, e in ship.items() if n not in replaced}, at, known)
    keep = (set(ship) - replaced) | set(dependents)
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
    if out:
        G.write_repl(model, Path(out) / f"{chip_repl.stem}.gen.repl")
    blocks = [b for b in G.repl_text(model, core=False).split("\n\n") if b.strip()]   # the shipped core stays
    renamed = []
    for b in blocks:
        name = b.split(":", 1)[0]
        if name in keep:
            b = f"{name}_gen" + b[len(name):]
        renamed.append(b)
    text, pruned = G.prune_dangling(text.rstrip() + "\n\n" + "\n\n".join(renamed) + "\n")
    return text, {"replaced": len(replaced), "generated": len(model["peripherals"]), "missing": len(missing),
                  "covered": sorted(replaced - {n for n, e in ship.items() if any(a in bases for a in at(e))}),
                  "renamed": len(mapping), "pruned": pruned, "left_out": missing, "adjusted": model.get("notes", []),
                  "yielded": yielded}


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


def run_suites(shadow: Path, suites, out: Path, tests: int = 0):
    """Robot results of the suites, run in the shadow. tests: how many tests they hold, so that a model whose
    firmware hangs (each test running to the runner's own limit) still gets every test's verdict."""
    n = 0
    while (out / f"try{n}").exists():
        n += 1
    out = out / f"try{n}"                       # Renode's log naming fails on reused absolute result dirs
    out.mkdir(parents=True)
    py = Path(sys.executable)
    server_dir, server = renode_server(shadow)
    cmd = [str(py), str(shadow / "tests" / "run_tests.py"), "--css-file", str(shadow / "tests" / "robot.css"),
           *RUNNER_ARGS, "--robot-framework-remote-server-full-directory", str(server_dir),
           f"--robot-framework-remote-server-name={server}", "-r", ".", *map(str, suites)]
    p = subprocess.run(cmd, cwd=out, capture_output=True, text=True, errors="replace",
                       timeout=SUITE_SECONDS * len(suites) + TEST_SECONDS * tests)
    (out / "runner.log").write_text(p.stdout + p.stderr, encoding="utf-8")
    x = out / "robot_output.xml"
    return official(x) if x.exists() else {}


def main(R, shadow, off_xml, pairs_tsv, out, *chips):
    R, shadow, out = Path(R).resolve(), Path(shadow).resolve(), Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    P = read_pairs(pairs_tsv, R / "platforms" / "cpus")
    catalogue = json.loads((Path(__file__).parent / "classes.json").read_text())
    only = set(chips)
    nvic = [(r, s) for r, s in P if "nvic" in G.read_repl(r)]          # the generator writes NVIC wiring only
    chosen = [(r, s) for r, s in nvic if not only or r.stem in only]
    off_xml = Path(off_xml)
    if not off_xml.exists():     # no reference results: run every NVIC chip's suites on the unmodified shadow
        suites = sorted({s for r, _ in nvic for s in suites_loading(r.stem, shadow / "tests", shadow)})
        res = run_suites(shadow, suites, out / "reference")
        if not res:
            sys.exit(f"reference run produced no results: see {out / 'reference'}")
        newest = max((out / "reference").glob("try*"), key=lambda d: int(d.name[3:]))
        off_xml.write_bytes((newest / "robot_output.xml").read_bytes())
    base = official(off_xml)
    report = {}
    for repl, svd in chosen:
        dev = (G.read_svd(svd)["name"] or "").upper()
        known = G.learn([(r, s) for r, s in P if r != repl and (G.read_svd(s)["name"] or "").upper() != dev])
        text, stats = hybrid(repl, svd, known, catalogue, R, out)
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
            names = {k[0] for k in passed}
            got = run_suites(shadow, sorted(s for s in suites if s.name in names), out / repl.stem,
                             sum(k[0] in names for k in base))
        finally:
            target.write_text(original, encoding="utf-8")
        same = sorted(f"{s}::{t}" for (s, t) in passed if got.get((s, t)) == "PASS")
        lost = sorted(f"{s}::{t}" for (s, t) in passed if got.get((s, t)) != "PASS")
        report[repl.stem] = {**stats, "reference_tests": len(passed), "still_pass": len(same), "lost": lost}
        print(f"{repl.stem:22s} reference tests {len(passed):3d}  still pass {len(same):3d}  "
              f"(replaced {stats['replaced']}, generated {stats['generated']})", flush=True)
    (out / "compare.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
