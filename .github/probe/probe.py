import io, lzma, os, re, struct, subprocess, sys, tarfile, urllib.request, zipfile, time
B = "https://developer.arm.com/-/media/Files/downloads/gnu/"
KEEP = r"thumb/(v6-m/nofp|v7-m/nofp|v7e-m/nofp|v7e-m\+fp/(hard|softfp)|v7e-m\+dp/(hard|softfp))/"
def wanted(p):
    p = p.split("/", 1)[1] if "/" in p else p
    if re.match(r"(share|include|lib/bfd-plugins)/", p) or re.search(r"f951|/plugin/|install-tools|lib/gcc/.*/(arm|finclude)/", p): return ""
    if re.match(r"bin/", p): return "bin" if not re.search(r"gfortran|gdb|lto-dump|gcov|-cpp|gprof|elfedit|dwp", p) else ""
    if p.startswith("arm-none-eabi/bin/"): return "bin2"
    if p.startswith("arm-none-eabi/include/c++/"):
        return "" if re.search(r"/arm-none-eabi/(arm|thumb)/", p) and not re.search(KEEP, p) else "cxx headers"
    if p.startswith("arm-none-eabi/include/"): return "headers"
    if p.startswith("libexec/"): return "compiler"
    if p.startswith("lib/gcc/"):
        if re.search(r"/(arm|thumb)/", p): return "libgcc" if re.search(KEEP, p) else ""
        return "libgcc" if "/include" in p else ("libgcc0" if p.endswith((".a", ".o")) else "compiler")
    if p.startswith("arm-none-eabi/lib/"):
        if re.search(r"/(arm|thumb)/", p):
            if not re.search(KEEP, p): return ""
            return "cxx lib" if re.search(r"lib(std|sup)c", p) else "newlib"
        return "ldscripts" if "ldscripts" in p or p.endswith(".specs") else ""
    return ""
def head(u, rng=None):
    r = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0", **({"Range": rng} if rng else {})})
    return urllib.request.urlopen(r, timeout=60)
class Web(io.RawIOBase):
    def __init__(s, u):
        s.u, s.at, s.got, s.n = u, 0, 0, 0
        with head(u, "bytes=0-0") as r: s.size = int(r.headers["Content-Range"].split("/")[1])
    def seekable(s): return True
    def readable(s): return True
    def tell(s): return s.at
    def seek(s, o, w=0): s.at = o + (0, s.at, s.size)[w]; return s.at
    def readinto(s, b):
        end = min(s.size, s.at + len(b))
        if end <= s.at: return 0
        with head(s.u, f"bytes={s.at}-{end-1}") as r: d = r.read()
        b[:len(d)] = d; s.at += len(d); s.got += len(d); s.n += 1
        return len(d)
for v in ("12.3.rel1", "13.2.rel1", "13.3.rel1", "14.2.rel1", "14.3.rel1", "15.2.rel1"):
    for f in ("x86_64-arm-none-eabi.tar.xz", "aarch64-arm-none-eabi.tar.xz", "mingw-w64-i686-arm-none-eabi.zip", "mingw-w64-x86_64-arm-none-eabi.zip", "mingw-w64-i686-arm-none-eabi.exe", "mingw-w64-x86_64-arm-none-eabi.exe", "mingw-w64-x86_64-arm-none-eabi.msi"):
        u = f"{B}{v}/binrel/arm-gnu-toolchain-{v}-{f}"
        try:
            with head(u, "bytes=0-0") as r: print(v, f, r.status, r.headers.get("Content-Range"), flush=True)
        except Exception as e: print(v, f, e, flush=True)
def show(title, rows):
    s = {}
    for k, a, b in rows:
        x = s.setdefault(k or "-", [0, 0]); x[0] += a; x[1] += b
    print("==", title); [print(f"   {k:12} packed {a/1e6:8.1f} MB   real {b/1e6:8.1f} MB") for k, (a, b) in s.items()]
    print("   WANTED", round(sum(a for k, (a, b) in s.items() if k != "-")/1e6, 1), round(sum(b for k, (a, b) in s.items() if k != "-")/1e6, 1), flush=True)
for v in ("13.2.rel1", "13.3.rel1"):
    try:
        w = Web(f"{B}{v}/binrel/arm-gnu-toolchain-{v}-mingw-w64-i686-arm-none-eabi.zip")
        z = zipfile.ZipFile(io.BufferedReader(w, 1 << 20))
        show(v + " zip", [(wanted(i.filename), i.compress_size, i.file_size) for i in z.infolist()]); print("   read", w.got, "in", w.n)
        for i in sorted(z.infolist(), key=lambda i: -i.compress_size)[:25]: print("     ", i.compress_size, i.file_size, i.filename)
    except Exception as e: print(v, "zip", repr(e))
for v in ("13.2.rel1", "13.3.rel1", "14.2.rel1"):
    f = f"{v}.tar.xz"
    subprocess.run(["curl", "-sSLo", f, f"{B}{v}/binrel/arm-gnu-toolchain-{v}-x86_64-arm-none-eabi.tar.xz"], check=True)
    print(subprocess.run(["xz", "-l", "-v", f], capture_output=True, text=True).stdout[:3500])
    p = subprocess.Popen(["xz", "-dc", f], stdout=subprocess.PIPE)
    rows, big = [], []
    with tarfile.open(fileobj=p.stdout, mode="r|") as t:
        for m in t: rows.append((wanted(m.name), 0, m.size)); big.append((m.offset, m.size, m.name))
    show(v + " tar", rows)
    if v == "13.2.rel1":
        for o, s, n in big:
            if s > 3e6 or not n.count("/") > 2: print("     ", o, s, n)
    os.remove(f)
