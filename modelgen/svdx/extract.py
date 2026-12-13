"""Copy only the .svd members out of CMSIS packs (zip) into <pack dir>/svd/, flat, safe names.

usage: python -I extract.py <pack> [<pack> ...]
Nothing in a pack is executed; members other than *.svd are never written.
"""
import re, sys, zipfile, zlib
from pathlib import Path

MAX_SVD_BYTES = 200 * 1024 * 1024     # refuse absurd members (zip bombs)


def extract(pack: Path) -> list[Path]:
    out_dir = pack.parent / "svd"
    out_dir.mkdir(exist_ok=True)
    got = []
    with zipfile.ZipFile(pack) as z:
        listed = set()                    # SVDs the pack description names (NXP ships them as .xml)
        for pd in (n for n in z.namelist() if n.lower().endswith(".pdsc")):
            listed |= {s.replace("\\", "/").lstrip("./") for s in
                       re.findall(r'svd="([^"]+)"', z.read(pd).decode("utf-8", "replace"))}
        for m in z.infolist():
            is_svd = m.filename.lower().endswith(".svd") or m.filename in listed
            if m.is_dir() or not is_svd or m.file_size > MAX_SVD_BYTES:
                continue
            name = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(m.filename).stem) + ".svd"
            dst = out_dir / name
            if dst.exists() and dst.stat().st_size != m.file_size:   # same name, other content: keep both
                dst = out_dir / f"{Path(name).stem}__{zlib.crc32(m.filename.encode()):08x}.svd"
            dst.write_bytes(z.read(m))
            got.append(dst)
    return got


if __name__ == "__main__":
    for p in sys.argv[1:]:
        g = extract(Path(p))
        print(f"{Path(p).name}: {len(g)} svd")
