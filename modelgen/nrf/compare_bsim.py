"""Run BabbleSim's 72 register scenarios (oracle/oracle.c) on our nRF52840 models and compare the event times with oracle/events.csv.

    python3 -I compare_bsim.py <nrfx folder> [scenario ...] [step_us=10] [work=<folder>] [-v]

BabbleSim rounds to whole microseconds, so an event agrees within 1.05 us; what follows a packet on the air within 2 us, because Zephyr's measured delays, which our config has, put
events 0.6 us after the air when sending and 9.4 us when receiving, and BabbleSim 1 us before and 8 us after
(3 us for a packet sent after a received one). What its models say they get wrong (oracle/README.md) isn't compared. Needs RENODE, arm-none-eabi-gcc.
"""
import concurrent.futures
import csv
import json
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_tests as T  # noqa: E402

# Not run, and why (all said in oracle/README.md): BabbleSim rounds compares to microseconds; has no delay of the CLEAR task; takes 140 us to start at 2M where Zephyr measured 145.
SKIPPED = {"timer_p0_fraction", "rtc_clear", "txrx_tifs150_2m"}
# Single rows left out: CCM takes no time there and isn't finished after a bad CRC; received bytes are in RAM from ADDRESS on; 140 us again; not read after 512 s.
LEFT_OUT = [("ccm", "CCM_EVENTS"), ("ccm_rx_1m_badcrc", "MICSTATUS"), ("rx_1m_disable_mid", "MEM"), ("rxtx_tifs150_2m", "READY"), ("rtc_overflow", "REG")]
NOT_COMPARED = re.compile(r"EVENTS_(SYNC|FRAMESTART|PHYEND|RSSIEND|DEVMATCH|DEVMISS|HFCLKSTARTED|LFCLKSTARTED|MHRMATCH|RATEBOOST|CTEPRESENT|TICK)$|TIMER4|RTC2|RXCRC|RADIO.DAI|CCM.OUT\b.*|TEMP.TEMP|CLOCK_EVENTS_SLEEP")
def bits(data):
    return [b >> i & 1 for b in data for i in range(8)]


def octets(bs):
    return bytes(sum(b << j for j, b in enumerate(bs[i:i + 8])) for i in range(0, len(bs), 8))


def whiten(data, channel):
    """Core 6.2 Vol 6 Part B 3.2"""
    p = [1] + [channel >> (5 - i) & 1 for i in range(6)]
    out = []
    for b in bits(data):
        o = p[6]
        out.append(b ^ o)
        p = [o] + p[:6]
        p[4] ^= o
    return octets(out)


def rows():
    out = defaultdict(list)
    with open(HERE / "oracle" / "events.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[r["scenario"]].append((int(r["time_us"]), r["event"]))
    return out


def firmware(nrfx, work):
    src = (HERE / "oracle" / "oracle.c").read_text(encoding="utf-8")
    cut = src[src.index("#define T0 "):src.index("/* ---- log ---- */")] + "static const scen_t *S;\n" \
        + src[src.index("static void row_u("):src.index("void __real_nrf_ppi_event")] \
        + src[src.index("/* ---- building blocks"):src.index("/* ---- the partner")]
    cut = cut.replace("static void go(NRF_TIMER_Type *t) {", "static void go(NRF_TIMER_Type *t) { align();")
    cut = cut.replace("  nrf_rtc_task_trigger(NRF_RTC0, NRF_RTC_TASK_START);", "  align_lf(); nrf_rtc_task_trigger(NRF_RTC0, NRF_RTC_TASK_START);")
    (work / "scenarios.inc").write_text(cut, encoding="utf-8")
    elf = work / "on_chip.elf"
    (work / "nrfx_config.h").write_text('#define NRFX_CONFIG_H__\n#include "nrfx_config_common.h"\n#include "nrfx_config_nrf52840.h"\n')
    nrfx = Path(nrfx)
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m4", "-mthumb", "-Os", "-w", "-DNRF52840_XXAA", "-nostartfiles", "--specs=nano.specs", "--specs=nosys.specs", f"-I{work}", f"-I{nrfx}",
                    f"-I{nrfx / 'templates'}", f"-I{nrfx / 'bsp/stable'}", f"-I{nrfx / 'bsp/stable/mdk'}", f"-I{nrfx / 'bsp/stable/templates'}", f"-I{CMSIS}", "-T", str(HERE / "oracle" / "on_chip.ld"), "-o", str(elf),
                    str(HERE / "oracle" / "on_chip.c")], check=True)
    names = re.findall(r'\{ "(\w+)", s_|TXM\("(\w+)", \w+\)', cut[cut.index("all[] = {"):])
    order = []
    for one, m in names:
        order += [one] if one else [f"tx_{m}_{r}_p{n}" for n in (0, 9, 37, 251) for r in ("fast", "slow")]
    return elf, order


def run(part, elf, order, want, work, step, t0, tag):
    repl, files = T.platform("nrf52840", "ours", work, tag)
    lines = [f"include @{T.one_file(files, work / (tag + '.cs'))}", "using sysbus", "emulation SetGlobalAdvanceImmediately true", "emulation SetGlobalSerialExecution true", f'emulation SetGlobalQuantum "{float(step) / 1e6:.7f}"']
    at = 0.0
    for n in part:
        end = max(t for t, _ in want[n])
        seconds = 514.0 if end > 1e6 else 0.33 if n.startswith("rtc") else 0.006
        peer = [(t, e) for t, e in want[n] if e.startswith("AIR_START dev=peer")]
        lines += [f'mach create "{n}"', f"machine LoadPlatformDescription @{repl}", f"sysbus LoadELF @{elf}", f"sysbus WriteDoubleWord 0x20000000 {order.index(n)}",
                  f'emulation CreateBoardmanAir "air_{n}"', f"connector Connect sysbus.radio air_{n}", "clock Trace true"]
        if peer and t0:
            f = dict(x.split("=") for x in peer[0][1].split()[1:])
            raw = bytes.fromhex(f["bytes"])
            white = whiten(raw, 37)
            play = work / f"{n}.play.json"
            play.write_text(json.dumps({"send": [{"at_us": at * 1e6 + t0 + peer[0][0], "mhz": 2402, "mode": "ble_" + f["phy"].lower(),
                                                  "bytes": (int(f["aa"], 16).to_bytes(4, "little") + white).hex()}]}))
            lines.append(f'air_{n} Play "{play}"')
        lines += ['emulation SetGlobalQuantum "0.01"'] if seconds > 100 else []            # one chip alone for 512 s
        lines += [f'emulation RunFor "{seconds}"', f'emulation SetGlobalQuantum "{float(step) / 1e6:.7f}"', f'clock WriteTrace "{work / (n + ".trace")}"', f'air_{n} WriteHeard "{work / (n + ".air.json")}"',
                  *(f'sysbus ReadDoubleWord {0x20000100 + 4 * i:#x}' for i in range(60)), f'mach rem "{n}"']
        at += seconds
    (work / f"{tag}.resc").write_text("\n".join(lines + ["quit"]) + "\n", encoding="utf-8")
    out = T.renode(work / f"{tag}.resc", work)
    (work / f"{tag}.log").write_text(out, encoding="utf-8")
    vals = [int(v, 16) for v in re.findall(r"^(0x[0-9A-Fa-f]{8})\s*$", out, re.M)]
    return {n: b"".join(v.to_bytes(4, "little") for v in vals[60 * i:60 * i + 60]).split(b"\0")[0].decode(errors="replace") for i, n in enumerate(part)}, out


def start_of(name, trace):
    """Time 0 of the scenario in this trace, ns."""
    for want in (("RTC0_TASKS_START",) if name.startswith("rtc") else ("TIMER0_TASKS_START", "TIMER1_TASKS_START")):
        for t, e in trace:
            if e == want:
                return t
    for t, e in trace:
        if e in ("CCM_TASKS_KSGEN", "TEMP_TASKS_START", "ECB_TASKS_STARTECB"):
            return t - 100000
    raise SystemExit(f"{name}: never started")


def norm(e):
    return re.sub(r"(COMPARE|TRIGGERED|CAPTURE)_(\d)", r"\1\2", e)


def compare(name, want, text, work):
    trace = [(int(a), b) for a, b in (x.split(" ", 1) for x in (work / f"{name}.trace").read_text().splitlines())]
    zero = start_of(name, trace)
    if name.startswith("rtc"):                               # its first edge, which BabbleSim has at 0
        first = next(t for t, e in trace if t > zero and re.match("RTC0_EVENTS_(COMPARE|OVRFLW)", e))
        ref = next(t for t, e in want if re.match("RTC0_EVENTS_(COMPARE|OVRFLW)", e))
        zero = first - ref * 1000
    end = max(t for t, _ in want)
    ours = [((t - zero) / 1000, e) for t, e in trace if "_EVENTS_" in e and -1 <= (t - zero) / 1000 <= end + 2]
    for p in json.loads((work / f"{name}.air.json").read_text()):
        raw = bytes.fromhex(p["bytes"])
        plain = whiten(raw[4:], 37)
        base = p["start_ns"]
        cut = p["bits"] < 8 * len(raw)
        ours += [(base, f"AIR_START dev=dut phy={p['mode'][-2:].upper()} mhz={int(p['mhz'])} aa={raw[:4][::-1].hex()} bytes={plain.hex()}"), (p["end_ns"], "AIR_CUT dev=dut" if cut else "AIR_END dev=dut")]
    return ours, zero


def main(argv):
    opts = dict(a.split("=", 1) for a in argv[2:] if "=" in a)
    only = [a for a in argv[2:] if re.fullmatch(r"\w+", a)]
    work = Path(opts.get("work") or tempfile.mkdtemp(prefix="bsim_"))
    work.mkdir(parents=True, exist_ok=True)
    want = rows()
    elf, order = firmware(argv[1], work)
    names = [n for n in order if n in want and (not only or n in only) and n not in SKIPPED]
    _, _ = run(["tx_1m_fast_p0"], elf, order, want, work, opts.get("step_us", 10), None, "cal")
    t0 = start_of("tx_1m_fast_p0", [(int(a), b) for a, b in (x.split(" ", 1) for x in (work / "tx_1m_fast_p0.trace").read_text().splitlines())]) / 1000
    parts = [names[i::3] for i in range(3)]
    starts, texts = {}, {}
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for part, (t, out) in zip(parts, pool.map(lambda x: run(x[1], elf, order, want, work, opts.get("step_us", 10), t0, f"part{x[0]}"), enumerate(parts))):
            texts.update(t)
            at = 0.0
            for n in part:
                starts[n] = at * 1e9
                end = max(t for t, _ in want[n])
                at += 514.0 if end > 1e6 else 0.33 if n.startswith("rtc") else 0.006
    same = differ = 0
    notes = defaultdict(list)
    for n in names:
        ours, zero = compare(n, want[n], texts.get(n, ""), work)
        ours = [((t - starts[n] - zero) / 1000 if e.startswith("AIR") else t, norm(e)) for t, e in ours]
        end = max(t for t, _ in want[n])
        out = lambda e: bool(NOT_COMPARED.search(e)) or any(n.startswith(a) and b in e for a, b in LEFT_OUT)  # noqa: E731
        left = [(t, e) for t, e in ours if not out(e) and t <= end + 2]
        bad = []
        radio = any(e.startswith("AIR") for _, e in want[n])
        for t, e in want[n]:
            e = norm(e)
            if out(e) or "dev=peer" in e:
                continue
            if e.startswith(("REG", "MEM")):
                got = e in texts.get(n, "").splitlines()
                m = re.match(r"REG (TIMER\d.CC\[\d\]|RTC0.COUNTER)=(\d+)", e)
                if m:
                    mine = re.search(re.escape(m[1]) + r"=(\d+)", texts.get(n, ""))
                    got = mine is not None and abs(int(mine[1]) - int(m[2])) <= (32 if "TIMER1" in e else 1)
                if not got:
                    bad.append(f"{e}; ours: " + " ".join(x for x in texts.get(n, "").splitlines() if x[:12] == e[:12])[:150])
                    differ += 1
                else:
                    same += 1
                continue
            near = [x for x in left if x[1] == e and abs(x[0] - t) <= (3 if radio and n.startswith("rxtx") else 2 if radio else 1.05)]
            if near:
                left.remove(near[0])
                same += 1
            else:
                other = sorted((abs(x[0] - t), x) for x in left if x[1].split(" ")[0] == e.split(" ")[0])
                bad.append(f"{t} {e[:60]}; ours: {round(other[0][1][0], 2) if other else 'none'}")
                if other:
                    left.remove(other[0][1])
                differ += 1
        bad += [f"only ours: {t:.2f} {e[:60]}" for t, e in left]
        differ += len(left)
        for b in bad:
            notes[n].append(b)
    for n, b in notes.items():
        print(n, *b[:12], sep="\n    ")
    print(f"{same} events and values agree, {differ} differ, in {len(names)} scenarios")
    return 0


CMSIS = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("cmsis=")), "")
if __name__ == "__main__":
    sys.exit(main(sys.argv))
