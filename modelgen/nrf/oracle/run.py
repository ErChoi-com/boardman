#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the scenarios and write events.csv: run.py [work directory] [-o events.csv] [scenario ...]

Peripheral events come from the harness's log; packets come from the dump BabbleSim's radio channel ("phy") writes, not from the radio model."""
import argparse, csv, pathlib, shutil, subprocess, sys

here = pathlib.Path(__file__).resolve().parent
ap = argparse.ArgumentParser()
ap.add_argument("work", nargs="?", default=here / "_work", type=pathlib.Path)
ap.add_argument("scenarios", nargs="*")
ap.add_argument("-o", default=here / "events.csv", type=pathlib.Path)
a = ap.parse_args()
bin_ = a.work.resolve() / "bsim" / "bin"
PHY = {"16": "1M", "32": "2M", "0x10": "1M", "0x20": "2M"}
NEVER = 2**64 - 1


def air(results, devices):
    rows = []
    for d in range(devices):
        f = results / f"d_2G4_{d:02d}.Txv2.csv"
        for r in csv.DictReader(f.open(), skipinitialspace=True):
            who = ["dut", "peer"][d]
            start, end, cut = int(r["start_packet_time"]), int(r["end_packet_time"]) + 1, int(r["abort_time"])
            octets = r["packet"].replace(" ", "").lower()
            rows.append((start, f"AIR_START dev={who} phy={PHY[r['modulation']]} mhz={float(r['center_freq']):g} "
                                f"aa={int(r['phy_address'], 16):08x} bytes={octets}"))
            rows.append((cut, f"AIR_CUT dev={who}") if cut < end else (end, f"AIR_END dev={who}"))
    return rows


def run(name, devices):
    sim = f"oracle_{name}"
    results = bin_.parent / "results" / sim
    shutil.rmtree(results, ignore_errors=True)
    log = a.work.resolve() / "out" / f"{name}.log"
    log.unlink(missing_ok=True)
    cmds = [["./bs_2G4_phy_v1", f"-s={sim}", f"-D={devices}", "-sim_length=600e6", "-v=2"], ["./oracle", sim, "dut", name, str(log)]]
    if devices == 2:
        cmds.append(["./oracle", sim, "peer", name])
    ps = [subprocess.Popen(c, cwd=bin_, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for c in cmds]
    try:
        said = [p.communicate(timeout=120)[0] for p in ps]
    finally:
        for p in ps:
            p.kill()
    for p, c, s in zip(ps, cmds, said):
        s = "\n".join(x for x in s.splitlines() if "ld.so.preload" not in x)  # a 64-bit preload on the host, nothing of ours
        if s.strip() or p.returncode:
            print(f"{name}: {c[0]} {c[2] if 'oracle' in c[0] else ''} returned {p.returncode}: {s.strip()}", file=sys.stderr)
    if any(p.returncode for p in ps):
        raise SystemExit(f"{name}: failed")
    rows = []
    for line in log.read_text().splitlines():
        _, t, ev = line.split(",", 2)
        rows.append((int(t), ev))
    rows += air(results, devices)
    return sorted(rows, key=lambda r: r[0])  # stable: inside one microsecond the models' own order stays, packets last


names = [l.split() for l in subprocess.run(["./oracle", "list"], cwd=bin_, capture_output=True, text=True, check=True).stdout.splitlines()]
todo = [(n, int(d)) for n, d in names if not a.scenarios or n in a.scenarios]
with a.o.open("w") as f:
    f.write("scenario,time_us,event\n")
    for n, d in todo:
        f.writelines(f"{n},{t},{e}\n" for t, e in run(n, d))
print(f"{len(todo)} scenarios in {a.o}")
