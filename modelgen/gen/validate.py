"""Grade every downloaded sample. A sample is a reference only if it is genuine, complete and usable.

usage: python -I validate.py <dl dir> [samples.json]   -> writes gen/samples.json (or the file named), prints counts

ELF / firmware : size and sha1 equal the ones Antmicro put in the file name; ELF magic; known machine.
SVD            : parses; has a cpu; enough peripherals with base addresses, registers and interrupts;
                 no two distinct blocks at one base; interrupt numbers in range.  Graded by completeness;
                 the best file per device is kept (a stronger source first), the rest are marked as superseded.
                 Each SVD records its SHA-256 and its source strength (SOURCES).
"""
import hashlib, json, re, struct, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from svdrepl import read_svd

MACHINES = {40: "arm", 183: "aarch64", 243: "riscv", 3: "x86", 62: "x86_64", 8: "mips", 20: "ppc",
            21: "ppc64", 6: "iamcu", 94: "xtensa", 83: "avr", 105: "msp430", 164: "hexagon", 92: "openrisc", 189: "microblaze",
            0xF3: "riscv", 50: "ia64", 22: "s390", 18: "sparc32plus", 43: "sparcv9", 2: "sparc", 113: "altera_nios2",
            106: "blackfin", 47: "h8_300", 88: "m32r", 4: "m68k", 87: "v850", 69: "fr30", 46: "h8s"}
NAME_TAG = re.compile(r"-s_(\d+)-([0-9a-f]{40})$")
MAX_IRQ = 496                     # Cortex-M architectural limit; RISC-V PLIC sources stay far below 1024
MAX_PLIC_IRQ = 1023
MIN_PERIPHERALS = 3               # fewer than this is a stub, not a device description
MIN_REG_SHARE = 0.8               # share of peripherals that must describe registers
MIN_IRQ_SHARE = 0.2               # share of peripherals that must declare an interrupt (MCUs have many)

# Where an SVD came from says how far to trust it (reports/svd_audited.md): a vendor's own file, a copy of
# vendor files collected by others, a mechanical conversion of vendor data, or a community-written file.
# A weaker source may pair a chip no stronger one covers, but never outranks a stronger one.
STRENGTH = {"vendor": 3, "vendor-mirror": 2, "converted": 1, "community": 0, "unknown": 0}
SOURCES = [                       # (path prefix under the dl folder, strength); the first match wins
    ("cmsis-svd-data/data/*-Community/", "community"),   # cmsis-svd-data marks community-written files so
    ("cmsis-svd-data/", "vendor-mirror"),                # the rest are vendor files it collected
    ("svd/", "vendor-mirror"),                           # Antmicro's copies, the files Renode's scripts apply
    ("svd_extra/ti/", "converted"),                      # tixml2svd conversion of TI's CCS XML
    ("svd_extra/renesas2/", "vendor-mirror"),            # Renesas-authored, fetched from an unofficial mirror
    ("svd_extra/", "vendor"),                            # vendor packs (NXP mcux-soc-svd, Renesas FSP, ...)
]


def source_of(path: Path) -> str:
    """Source strength of an SVD from where it sits under a dl folder (SOURCES); "unknown" elsewhere."""
    m = re.match(r".*(?:^|/)dl/(.*)$", str(path).replace("\\", "/"))
    rel = m.group(1) if m else ""
    for prefix, strength in SOURCES:
        head, star, tail = prefix.partition("*")
        parts = rel.split("/")
        depth = head.count("/")
        if star and rel.startswith(head) and len(parts) > depth + 1 and parts[depth].endswith(tail.rstrip("/")):
            return strength
        if not star and rel.startswith(prefix):
            return strength
    return "unknown"


def grade_blob(path: Path) -> dict:
    data = path.read_bytes()
    out = {"file": path.name, "size": len(data), "defects": []}
    m = NAME_TAG.search(path.name)
    if m:
        if int(m.group(1)) != len(data):
            out["defects"].append(f"size {len(data)} != {m.group(1)}")
        if hashlib.sha1(data).hexdigest() != m.group(2):
            out["defects"].append("sha1 mismatch")
    else:
        out["unverified"] = True                      # no published checksum to hold it to
    head = data[:512].lstrip().lower()
    if head.startswith((b"<!doctype", b"<html", b"<?xml")) and b"<svd" not in data[:4096].lower():
        out["defects"].append("html/xml error page")
    if data[:4] == b"\x7fELF":
        cls, end = data[4], data[5]
        fmt = "<H" if end == 1 else ">H"
        out["kind"] = "elf"
        out["bits"] = 32 if cls == 1 else 64
        mach = struct.unpack_from(fmt, data, 18)[0]
        out["arch"] = MACHINES.get(mach, f"e_machine {mach}")
        if mach not in MACHINES:
            out["defects"].append(f"unknown e_machine {mach}")
        shoff = struct.unpack_from("<I" if end == 1 else ">I", data, 32)[0] if cls == 1 else \
            struct.unpack_from("<Q" if end == 1 else ">Q", data, 40)[0]
        if shoff > len(data):
            out["defects"].append("truncated (section table past end)")
    else:
        out["kind"] = (path.name.split(".")[-1].split("-")[0] if "." in path.name else "bin")
    return out


def grade_svd(path: Path) -> dict:
    out = {"file": str(path), "defects": [], "notes": [], "source": source_of(path),
           "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    try:
        s = read_svd(path)
    except Exception as e:                            # noqa: BLE001 - any parse failure is a defect
        out["defects"].append(f"parse: {type(e).__name__}: {str(e)[:80]}")
        return out
    P = s["peripherals"]
    out["device"] = (s["name"] or path.stem).upper()
    out["cpu"] = s["cpu"]["name"]
    n = len(P)
    with_regs = sum(1 for p in P.values() if p["regs"])
    with_irq = sum(1 for p in P.values() if p["irqs"])
    irqs = {v for p in P.values() for v in p["irqs"].values() if v is not None}
    out.update(peripherals=n, with_regs=with_regs, with_irq=with_irq, irqs=len(irqs))
    if s["cpu"]["name"] is None:
        out["notes"].append("no cpu element")
    if n < MIN_PERIPHERALS:
        out["defects"].append(f"only {n} peripherals")
        return out
    if with_regs < MIN_REG_SHARE * n:
        out["defects"].append(f"registers missing in {n - with_regs}/{n} peripherals")
    if with_irq < MIN_IRQ_SHARE * n:
        out["notes"].append(f"interrupts on only {with_irq}/{n} peripherals")
    limit = MAX_PLIC_IRQ if (s["cpu"]["name"] or "").upper().startswith(("RV", "RISC")) else MAX_IRQ
    bad = sorted(v for v in irqs if v < 0 or v > limit)
    if bad:
        out["defects"].append(f"interrupt numbers out of range {bad[:5]}")
    by_base = {}
    for name, p in P.items():
        by_base.setdefault(p["base"], []).append((name, p["regs"]))
    clash = [names for names in ([n for n, _ in v] for v in by_base.values() if len(v) > 1
                                 and len({r for _, r in v}) > 1)]
    if clash:                                         # two different register maps at one address
        out["notes"].append(f"{len(clash)} bases hold different blocks, e.g. {clash[0][:3]}")
    out["score"] = with_regs + with_irq + len(irqs) - 5 * len(clash)
    return out


def _files(d: Path):
    """The files directly in d; none when d is absent (a dl folder may hold only some sources)."""
    return sorted(p for p in d.iterdir() if p.is_file()) if d.is_dir() else []


def main(dl: Path, out: Path = Path(__file__).parent / "samples.json"):
    elfs = [grade_blob(p) for p in _files(dl / "elf")]
    svds = [grade_svd(p) for p in _files(dl / "svd") if ".svd" in p.name
            and not (p.suffix == ".gz" and p.with_suffix("").exists())]
    svds += [grade_svd(p) for p in sorted((dl / "cmsis-svd-data" / "data").rglob("*.svd"))]
    best = {}
    for s in svds:
        if s["defects"] or "device" not in s:
            continue
        cur = best.get(s["device"])
        if cur is None or (STRENGTH[s["source"]], s["score"]) > (STRENGTH[cur["source"]], cur["score"]):
            best[s["device"]] = s
    for s in svds:
        if not s["defects"] and "device" in s and best[s["device"]] is not s:
            s["superseded_by"] = best[s["device"]]["file"]
    report = {"elf": elfs, "svd": svds}
    Path(out).write_text(json.dumps(report, indent=1, default=str))
    good_elf = [e for e in elfs if not e["defects"]]
    print(f"firmware: {len(elfs)} files, {len(good_elf)} good, {len(elfs) - len(good_elf)} defective, "
          f"{sum(1 for e in good_elf if e.get('unverified'))} without checksum")
    for e in elfs:
        if e["defects"]:
            print("  BAD", e["file"][:70], e["defects"])
    arch = {}
    for e in good_elf:
        arch[e.get("arch", e["kind"])] = arch.get(e.get("arch", e["kind"]), 0) + 1
    print("  by arch:", dict(sorted(arch.items(), key=lambda kv: -kv[1])))
    bad = [s for s in svds if s["defects"]]
    sup = [s for s in svds if s.get("superseded_by")]
    print(f"svd: {len(svds)} files, {len(best)} devices kept, {len(bad)} defective, {len(sup)} superseded")
    kinds = {}
    for s in bad:
        k = s["defects"][0].split(":")[0].split(" ")[0]
        kinds[k] = kinds.get(k, 0) + 1
    print("  defects:", kinds)
    for s in bad[:15]:
        print("  BAD", Path(s["file"]).name, s["defects"])


if __name__ == "__main__":
    main(Path(sys.argv[1]), *map(Path, sys.argv[2:3]))
