"""Which registers each Renode class really models, measured in Renode: every shipped chip of pairs.tsv is
loaded, and each of its blocks is read at every register offset its SVD twin lists. An offset the block logs
as "Unhandled read" is one the class does not model; any other read is counted as modelled.

Results are kept per chip, so that a leave-one-out run can leave out what the left-out chip's own file showed.
usage: python -I classprobe.py <renode dir> <pairs.tsv> [out json]   (default gen/class_probe.json)"""
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import svdrepl as G
from common import read_pairs, renode_cmd

PROBE_SECONDS = 600
UNHANDLED = re.compile(r"\] (\w+): Unhandled read from offset (0x[0-9A-Fa-f]+)")


def _reader(off):
    return "ReadDoubleWord" if off % 4 == 0 else "ReadWord" if off % 2 == 0 else "ReadByte"


def offsets(sp):
    """Register offsets of an SVD block (from its field layout: every register has one entry)."""
    return sorted({o for o, _, _ in sp.get("shape", ())})


def probe_chip(R, repl, svd, logdir):
    """{block name: {"type", "probed": [offsets], "unhandled": [offsets]}} for one shipped chip."""
    blocks = G.read_repl(repl)
    S = G.chip_svd(svd)
    by_addr = {}
    for n, p in S["peripherals"].items():
        by_addr.setdefault(p["base"], []).append((n, p))
    plan = {}
    for rn, e in blocks.items():
        if e.get("addr") is None or not e.get("type") or e["addr"] not in by_addr \
                or e["type"].startswith(("Memory.", "Python.")):
            continue
        sn, sp = G._svd_twin(by_addr[e["addr"]], rn)
        offs = [o for o in offsets(sp) if e.get("size") is None or o < e["size"]]
        if offs:
            plan[rn] = {"type": e["type"], "addr": e["addr"], "probed": offs}
    cmds = [f"include @{n.as_posix()}" for n in G.needs(repl)]
    cmds += [f"mach create; machine LoadPlatformDescription @{Path(repl).resolve().as_posix()}"]
    for rn, p in plan.items():
        cmds += [f"sysbus {_reader(o)} {hex(p['addr'] + o)}" for o in p["probed"]]
    cmds.append("quit")
    script = Path(logdir) / f"{Path(repl).stem}.resc"
    script.write_text("\n".join(cmds) + "\n")
    log = Path(logdir) / f"{Path(repl).stem}.log"
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        pr = subprocess.Popen(renode_cmd(R) + ["--disable-gui", "--plain", "--console", "-e", f"include @{script}"],
                              cwd=R, stdout=fh, stderr=subprocess.STDOUT)
        try:
            pr.wait(timeout=PROBE_SECONDS)
        except subprocess.TimeoutExpired:
            pr.kill()
            pr.wait()
    text = log.read_text(encoding="utf-8", errors="replace")
    if "Error E" in text or not plan:
        return {"error": (re.findall(r"Error E\d+[^\n]*", text) or ["no block to probe"])[0]}
    bad = {}
    for name, off in UNHANDLED.findall(text):
        bad.setdefault(name, set()).add(int(off, 16))
    for rn, p in plan.items():
        p["unhandled"] = sorted(o for o in bad.get(rn, ()) if o in p["probed"])
        del p["addr"]
    return plan


def main(R, pairs, out=None):
    R = Path(R).resolve()
    out = Path(out) if out else Path(__file__).parent / "class_probe.json"
    logdir = out.parent / (out.stem + "_logs")
    logdir.mkdir(parents=True, exist_ok=True)
    res = {"renode": R.name, "chips": {}}
    for repl, svd in read_pairs(pairs, R / "platforms" / "cpus"):
        r = probe_chip(R, repl, svd, logdir)
        res["chips"][Path(repl).stem] = r
        n = sum(len(b["unhandled"]) for b in r.values()) if "error" not in r else r["error"]
        print(f"{Path(repl).stem:20s} blocks {len(r) if 'error' not in r else 0:3d}  unhandled offsets {n}", flush=True)
    out.write_text(dump(res))


def dump(res) -> str:
    """The results as JSON, one chip per line."""
    chips = ",\n".join(f" {json.dumps(c)}: {json.dumps(r, sort_keys=True, separators=(',', ':'))}"
                        for c, r in sorted(res["chips"].items()))
    return f'{{"renode": {json.dumps(res["renode"])}, "chips": {{\n{chips}\n}}}}\n'



if __name__ == "__main__":
    main(*sys.argv[1:])
