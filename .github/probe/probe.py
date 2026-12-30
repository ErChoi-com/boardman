import hashlib, os, re, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path
sys.path.insert(0, ".")
import install as I
V = "13.3.rel1"
B = f"https://developer.arm.com/-/media/Files/downloads/gnu/{V}/binrel/arm-gnu-toolchain-{V}-"
LEAVE = r"/share/|/plugin/|gfortran|f951|lto-dump|/(arm|thumb)/(?!v6-m|v7-m|v7e-m|v8-m)"
for f in ("x86_64-arm-none-eabi.tar.xz", "aarch64-arm-none-eabi.tar.xz", "mingw-w64-i686-arm-none-eabi.zip"):
    subprocess.run(["curl", "-sSLo", f, B + f], check=True)
    h = hashlib.sha256(open(f, "rb").read()).hexdigest()
    said = subprocess.run(["curl", "-sSL", B + f + ".sha256asc"], capture_output=True, text=True).stdout.strip()
    print(f, os.path.getsize(f), h, "ARM SAYS", said[:120], flush=True)
    leave = LEAVE + ("|/bin/arm-none-eabi-gdb" if "tar" in f else "")
    I.unpack(Path(f), Path("out-" + f), leave)
    print("   on disk", subprocess.run(["du", "-sm", "out-" + f], capture_output=True, text=True).stdout, flush=True)
    if "aarch64" in f: os.remove(f)
g = next(Path("out-x86_64-arm-none-eabi.tar.xz").iterdir()) / "bin"
os.environ["PATH"] = f"{g.resolve()}:{os.environ['PATH']}"
Path("a.c").write_text("#include <stdio.h>\n#include <math.h>\nvolatile float x; int main(void){ printf(\"%f\", (double)sinf(x)); return 0; }\n")
Path("a.cpp").write_text("#include <vector>\n#include <string>\nint main(){ std::vector<int> v; v.push_back(3); std::string s(\"a\"); s += \"b\"; return v.size() + s.size(); }\n")
for m in ("-mcpu=cortex-m0", "-mcpu=cortex-m0plus", "-mcpu=cortex-m3", "-mcpu=cortex-m4", "-mcpu=cortex-m4 -mfloat-abi=hard -mfpu=fpv4-sp-d16", "-mcpu=cortex-m4 -mfloat-abi=softfp -mfpu=fpv4-sp-d16",
          "-mcpu=cortex-m7 -mfloat-abi=hard -mfpu=fpv5-d16", "-mcpu=cortex-m7 -mfloat-abi=hard -mfpu=fpv5-sp-d16", "-mcpu=cortex-m23", "-mcpu=cortex-m33 -mfloat-abi=hard -mfpu=fpv5-sp-d16", "-mcpu=cortex-m55"):
    for cc, src in (("arm-none-eabi-gcc", "a.c"), ("arm-none-eabi-g++", "a.cpp")):
        for specs in ("nosys.specs", "nano.specs -specs=nosys.specs"):
            r = subprocess.run([cc, *m.split(), "-mthumb", "-Os", "-flto", f"-specs={specs.split()[0]}", *specs.split()[1:], src, "-o", "a.elf", "-lm"], capture_output=True, text=True)
            print(m, cc, specs, "OK" if not r.returncode else "FAILS " + r.stderr[-300:], flush=True)
r = subprocess.run(["sh", "examples/gamepad-two-stick/firmware/build.sh"], capture_output=True, text=True); print(r.stdout, r.stderr)
sys.path.insert(0, "tests")
print("same machine code as the kept ELF:", open("examples/gamepad-two-stick/firmware/out/gamepad.bin", "rb").read() == (subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", "examples/gamepad-two-stick/firmware/gamepad.elf", "k.bin"]), open("k.bin", "rb").read())[1])
