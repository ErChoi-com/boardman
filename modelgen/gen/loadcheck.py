"""Load each chip's hybrid model (compare.py's) in headless Renode; print the first load error per chip,
and what the model gave up: SVD peripherals the generator left out, references and windows it dropped
or changed (adjusted), shipped blocks that stood inside a generated block's registers (covered),
references to replaced blocks the hybrid pruned from the shipped file, and generated blocks left out
because a variant or board of the chip declares its own block at their address (yielded).
Details per chip go to <out dir>/loadcheck.json.
usage: python -I loadcheck.py <renode dir> <pairs.tsv> <out dir> [chips...]"""
import json, re, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import svdrepl as G
G.ENUMS = json.loads((Path(__file__).parent / "enums.json").read_text())
G.PROBE = json.loads((Path(__file__).parent / "class_probe.json").read_text())["chips"]  # noqa: E402
from compare import hybrid
from common import read_pairs, renode_cmd

LOAD_SECONDS = 40
LOADED = "PLATFORM_LOADED"     # printed only when the load command returned without error


def load(R: Path, repl: Path, log: Path) -> str:
    """Load one platform file in headless Renode; the first load error, LOADS, or NO RESULT."""
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        pr = subprocess.Popen(renode_cmd(R) + ["--disable-gui", "--plain", "--console", "-e",       # console: no shared telnet port
                               "".join(f"include @{n.as_posix()}; " for n in G.needs(repl)) +   # our C# models first
                               f"mach create; machine LoadPlatformDescription @{repl.as_posix()}; echo \"{LOADED}\"; quit"],
                              cwd=R, stdout=fh, stderr=subprocess.STDOUT)
        try:
            pr.wait(timeout=LOAD_SECONDS)
        except subprocess.TimeoutExpired:          # a failed load leaves Renode waiting at its prompt
            pr.kill()
            pr.wait()
    text = log.read_text(encoding="utf-8", errors="replace")
    err = re.findall(r"(Error E\d+:.*?)(?:\n\S|\Z)", text, re.S)
    return err[0].strip()[:160] if err else "LOADS" if re.search(rf"^{LOADED}\s*$", text, re.M) \
        else "NO RESULT (Renode did not run)"


def main(R, pairs, out, *chips):
    R, out = Path(R).resolve(), Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    P = read_pairs(pairs, R / "platforms" / "cpus")
    cat = json.loads((Path(__file__).parent / "classes.json").read_text())
    report = {}
    for repl, svd in P:
        if chips and repl.stem not in chips or "nvic" not in G.read_repl(repl):
            continue
        dev = (G.read_svd(svd)["name"] or "").upper()
        known = G.learn([(r, s) for r, s in P if r != repl and (G.read_svd(s)["name"] or "").upper() != dev])
        text, st = hybrid(repl, svd, known, cat, R, out)
        f = out / f"{repl.stem}.hybrid.repl"
        f.write_text(text, encoding="utf-8")
        logf = out / f"{repl.stem}.log"
        verdict = load(R, f, logf)
        at = re.findall(r"At [^\n]*:(\d+):\d+", logf.read_text(encoding="utf-8", errors="replace"))
        line = text.splitlines()[int(at[0]) - 1].strip() if at and verdict.startswith("Error") else ""
        report[repl.stem] = {"verdict": verdict, "at": line, "left_out": st["left_out"],
                             "adjusted": st["adjusted"], "covered": st["covered"], "pruned": st["pruned"],
                             "yielded": st["yielded"]}
        print(f"{repl.stem:20s} {verdict}  {('@ ' + line) if line else ''}", flush=True)
        print(f"{'':20s} left out {len(st['left_out'])}, adjusted {len(st['adjusted'])}, shipped blocks inside "
              f"generated ones {len(st['covered'])}, references pruned {len(st['pruned'])}, "
              f"yielded to a variant's or board's block {len(st['yielded'])}", flush=True)
    (out / "loadcheck.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


if __name__ == "__main__":
    main(*sys.argv[1:])
