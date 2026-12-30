"""Paths and the Renode command, the same on Windows and Linux.

Sample paths in samples.json / pairs.tsv are written relative to the modelgen folder, with either
separator (the evaluation first ran on Windows): local_path() turns them into paths on this machine.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

MODELGEN = Path(__file__).resolve().parents[1]
CORE_SUFFIX = re.compile(r"_(?:CM\d+[A-Z]*(?:_CORE\d+)?|CORE\d+)$", re.I)   # one core's view of a chip: STM32H7x5_CM4
RENODE_ENV = "RENODE"
LAUNCHERS = ("renode.exe", "renode", "Renode.exe")   # portable Windows / portable Linux packages
DOTNET_DLL = Path("bin") / "Renode.dll"               # the .deb / dotnet package: no launcher in the folder
INSTALL_DIRS = (Path("/opt/renode"),)                 # where the Linux package puts Renode beside a launcher elsewhere


def local_path(p: str | Path) -> Path:
    """'dl\\svd\\X.svd' or 'dl/svd/X.svd' -> MODELGEN/dl/svd/X.svd; absolute paths stay."""
    s = str(p).replace("\\", "/")
    q = Path(s)
    return q if q.is_absolute() else MODELGEN / q


def renode_root(arg: str | Path | None = None) -> Path:
    """The Renode folder (the one holding platforms/): the argument, else $RENODE, else modelgen/renode/*,
    else the folder of the renode on PATH or, with a renode on PATH, an INSTALL_DIRS folder."""
    for cand in (arg, os.environ.get(RENODE_ENV)):
        if cand:   # $RENODE may name the folder or its launcher (as run_firmware and the README take it)
            p = Path(cand).resolve()
            return p.parent if p.is_file() else p
    for d in sorted((MODELGEN / "renode").glob("*")) if (MODELGEN / "renode").is_dir() else []:
        if (d / "platforms").is_dir():
            return d
    w = shutil.which("renode")
    if w:
        for d in (Path(w).resolve().parent, *INSTALL_DIRS):
            if (d / "platforms").is_dir():
                return d
    raise FileNotFoundError(f"Renode not found: pass its folder or set {RENODE_ENV}")


def renode_cmd(root: str | Path) -> list[str]:
    """The command that starts Renode from its folder."""
    root = Path(root)
    for n in LAUNCHERS:
        if (root / n).is_file():
            return [str(root / n)]
    if (root / DOTNET_DLL).is_file() and shutil.which("dotnet"):
        return [shutil.which("dotnet"), str(root / DOTNET_DLL)]
    w = shutil.which("renode")
    if w:
        return [w]
    raise FileNotFoundError(f"no Renode launcher in {root}")


def renode_server(root: str | Path) -> tuple[Path, str]:
    """Folder and file name of the Renode binary Renode's robot test runner starts: the launcher of a portable
    package, or bin/Renode.dll of the dotnet package (the runner puts dotnet before a .dll)."""
    root = Path(root)
    for n in LAUNCHERS:
        if (root / n).is_file():
            return root, n
    if (root / DOTNET_DLL).is_file():
        return (root / DOTNET_DLL).parent, DOTNET_DLL.name
    raise FileNotFoundError(f"no Renode binary in {root}")


HOST_TAG = {"win32": "windows", "darwin": "osx"}.get(sys.platform, "linux")   # Renode's per-host test tags


def read_pairs(tsv: str | Path, cpus: Path) -> list[tuple[Path, Path]]:
    """pairs.tsv rows -> [(platforms/cpus/<chip>.repl, local svd path)]."""
    out = []
    for line in Path(tsv).read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            r, s = line.split("\t")[:2]
            out.append((cpus / r, local_path(s)))
    return out


# where the inputs under dl/ come from, by the start of their path (README.md, Inputs)
SOURCES = {
    "dl/cmsis-svd-data/": "git clone https://github.com/cmsis-svd/cmsis-svd-data into dl/",
    "dl/cmsis-svd-stm32/": "git clone https://github.com/modm-io/cmsis-svd-stm32 into dl/",
    "dl/svd/": "the line of urls.txt with this name (https://dl.antmicro.com/projects/renode/...), unpacked if it ends in .gz",
}


def missing_inputs(paths) -> str | None:
    """What to fetch when some of these input files aren't there, each with its source; None when all are."""
    gone = [p for p in dict.fromkeys(map(Path, paths)) if not p.is_file()]
    if not gone:
        return None
    lines = []
    for p in gone:
        name = p.relative_to(MODELGEN).as_posix() if p.is_relative_to(MODELGEN) else str(p)
        lines.append(f"  {name}: " + next((how for start, how in SOURCES.items() if name.startswith(start)), "not one of the listed sources"))
    return f"{len(gone)} input file(s) are missing in {MODELGEN}:\n" + "\n".join(lines)


_LEARNED = {}


def learned(learn, known) -> dict:
    """learn() over the example chips behind svdrepl.learn's known blocks (each carries its repl and SVD path);
    worked out once for each `known`."""
    key = learn, id(known)
    if key not in _LEARNED:
        import svdrepl as G
        chips = {}
        for k in known:
            if k.get("repl_path") and k.get("svd_path"):
                chips.setdefault(k["chip"], (k["repl_path"], k["svd_path"]))
        ex = [(c, G.read_svd(s)["name"] or "", G.read_repl(r)) for c, (r, s) in sorted(chips.items())]
        _LEARNED[key] = (known, learn(ex))
    return _LEARNED[key][1]


def build_firmware(source: str, out: Path, cpu: str, code: tuple[int, int], ram: tuple[int, int], *flags: str, cc=None) -> Path:
    """fw/<source> as an ELF in out, for a chip with its code and its RAM at these (address, size). cc: another
    compiler with its CPU flags, for a chip that isn't an ARM."""
    fw = MODELGEN / "fw"
    out.mkdir(parents=True, exist_ok=True)
    ld = (fw / "link.ld.in").read_text().replace("CODE_BASE", hex(code[0])).replace("CODE_SIZE", hex(code[1])) \
        .replace("RAM_BASE", hex(ram[0])).replace("RAM_SIZE", hex(ram[1]))
    (out / "link.ld").write_text(ld)
    elf = out / f"{Path(source).stem}.elf"
    subprocess.run([*(cc or ["arm-none-eabi-gcc", f"-mcpu={cpu}", "-mthumb"]), "-Os", "-ffreestanding", "-nostdlib",
                    "-nostartfiles", f"-DRAM_BASE={hex(ram[0])}u", *flags, "-T", str(out / "link.ld"),
                    "-o", str(elf), str(fw / source), "-lgcc"], check=True)
    return elf
