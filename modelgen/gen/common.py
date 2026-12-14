"""Paths and the Renode command, the same on Windows and Linux.

Sample paths in samples.json / pairs.tsv are written relative to the modelgen folder, with either
separator (the evaluation first ran on Windows): local_path() turns them into paths on this machine.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

MODELGEN = Path(__file__).resolve().parents[1]
RENODE_ENV = "RENODE"
LAUNCHERS = ("renode.exe", "renode", "Renode.exe")   # portable Windows / portable Linux packages
DOTNET_DLL = Path("bin") / "Renode.dll"               # the .deb / dotnet package: no launcher in the folder


def local_path(p: str | Path) -> Path:
    """'dl\\svd\\X.svd' or 'dl/svd/X.svd' -> MODELGEN/dl/svd/X.svd; absolute paths stay."""
    s = str(p).replace("\\", "/")
    q = Path(s)
    return q if q.is_absolute() else MODELGEN / q


def renode_root(arg: str | Path | None = None) -> Path:
    """The Renode folder (the one holding platforms/): the argument, else $RENODE, else modelgen/renode/*,
    else the folder of the renode on PATH."""
    for cand in (arg, os.environ.get(RENODE_ENV)):
        if cand:
            return Path(cand).resolve()
    for d in sorted((MODELGEN / "renode").glob("*")) if (MODELGEN / "renode").is_dir() else []:
        if (d / "platforms").is_dir():
            return d
    w = shutil.which("renode")
    if w:
        for d in (Path(w).resolve().parent, Path("/opt/renode")):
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


def read_pairs(tsv: str | Path, cpus: Path) -> list[tuple[Path, Path]]:
    """pairs.tsv rows -> [(platforms/cpus/<chip>.repl, local svd path)]."""
    out = []
    for line in Path(tsv).read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            r, s = line.split("\t")[:2]
            out.append((cpus / r, local_path(s)))
    return out
