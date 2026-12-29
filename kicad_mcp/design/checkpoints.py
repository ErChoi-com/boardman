"""Checkpoints (undo for file edits) and a post-edit check.

checkpoint copies the project's design files (schematics, board, project, custom rules, library
tables and the project's own libraries) into <project>/.checkpoints/<id>/ with a manifest of
hashes. restore_checkpoint puts them back, after first taking a checkpoint of the current state,
so a restore can itself be undone. edit_check runs ERC/DRC on the files now and on a checkpoint
and reports what changed, by violation type, so an edit that broke something is seen at once.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import time
from collections import Counter
from pathlib import Path

from ..kicad.files import write_bytes, write_text
from ..app import check_not_open, forget, mcp

DIR = ".checkpoints"
_FILE_GLOBS = ("*.kicad_sch", "*.kicad_pcb", "*.kicad_pro", "*.kicad_dru", "*.kicad_sym",
               "sym-lib-table", "fp-lib-table")
_SKIP_PARTS = {DIR, "backups", "__pycache__", ".history"}
_ID = re.compile(r"^\d{8}-\d{6}-\d{6}(-[A-Za-z0-9_.-]{1,40})?$")
ROUTER = Path(".kicad-mcp") / "snapshots"      # where the router puts the board and its project before it writes (_copper/project.py)


def project_dir(path: str) -> Path:
    """The folder holding the .kicad_pro, from that folder or any file in it (a sub-sheet too)."""
    p = Path(path).resolve()
    if not p.exists():  # a typo must not climb to some stray .kicad_pro high up (a whole temp folder)
        raise FileNotFoundError(f"No such file or folder: {p}")
    d = p if p.is_dir() else p.parent
    for cand in (d, *d.parents):
        if list(cand.glob("*.kicad_pro")):
            return cand
        if cand == d.anchor or len(cand.parts) <= 1:
            break
    raise FileNotFoundError(f"No .kicad_pro in {d} or above it")


def _tracked(pd: Path) -> list[Path]:
    """Design files under the project, relative paths, including footprints in *.pretty folders."""
    out = set()
    for g in _FILE_GLOBS + ("*.pretty/*.kicad_mod",):
        for f in pd.rglob(g):
            rel = f.relative_to(pd)
            if f.is_file() and not _SKIP_PARTS & set(rel.parts) and not f.name.startswith("~"):
                out.add(rel)
    return sorted(out)


def _sha(f: Path) -> str:
    return hashlib.sha256(f.read_bytes()).hexdigest()


def _cp_root(pd: Path) -> Path:
    return pd / DIR


def _manifest(cp: Path) -> dict:
    m = cp / "manifest.json"
    if not m.exists():
        raise FileNotFoundError(f"{cp.name} is not a checkpoint (no manifest.json)")
    return json.loads(m.read_text(encoding="utf-8"))


def _router_files(pd: Path, cid: str) -> dict[Path, Path]:
    """{file in the project: its copy} of a snapshot that the router took; {} when there is none of that name."""
    at = pd / ROUTER / cid
    if not cid or Path(cid).name != cid or not at.is_dir():
        return {}
    return {pd / f.name: f for f in sorted(at.iterdir()) if f.is_file() and any(f.match(g) for g in _FILE_GLOBS)}


def _find(pd: Path, cid: str) -> Path:
    if cid in ("last", "latest"):
        ids = _ids(pd)
        if not ids:
            raise FileNotFoundError(f"No checkpoints in {pd}")
        cid = ids[-1]
    if not _ID.match(cid or ""):
        raise ValueError(f"Bad checkpoint id {cid!r}; see list_checkpoints")
    cp = _cp_root(pd) / cid
    if not cp.is_dir():
        raise FileNotFoundError(f"No checkpoint {cid!r} in {pd}; see list_checkpoints")
    return cp


def _taken(cp: Path) -> float:
    try:
        return float(_manifest(cp)["time"])
    except (ValueError, KeyError, TypeError):
        return 0.0  # an unreadable manifest: listed as the oldest, never taken for the newest


def _ids(pd: Path) -> list[str]:
    """Oldest first, by the time in the manifest: an id is local time, which runs backwards for an
    hour when summer time ends."""
    root = _cp_root(pd)
    if not root.is_dir():
        return []
    cps = [d for d in root.iterdir() if d.is_dir() and _ID.match(d.name) and (d / "manifest.json").exists()]
    return [d.name for d in sorted(cps, key=lambda d: (_taken(d), d.name))]


@mcp.tool()
def checkpoint(project: str, label: str | None = None) -> dict:
    """Save a copy of the project's design files (every .kicad_sch, .kicad_pcb, .kicad_pro,
    .kicad_dru, sym/fp-lib-table and the project's own .kicad_sym / .pretty libraries) to
    <project>/.checkpoints/<id>/. project: the project folder or any file in it. label: a short
    name (letters, digits, - _ ., not ending in .). Use before a risky edit; restore_checkpoint
    undoes it and edit_check(path, since=id) shows what the edit changed in ERC/DRC."""
    return keep_copy(project, label)


def keep_copy(project: str, label: str | None = None, instead: dict[Path, Path] | None = None) -> dict:
    """checkpoint, with some of the project's files taken from elsewhere: a version that isn't written to the project but can be restored."""
    pd = project_dir(project)
    # no trailing '.': Windows drops it from folder names, so the id would not match its folder
    if label is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{0,39}[A-Za-z0-9_-]", label):
        raise ValueError("label: 1-40 letters, digits, '-', '_' or '.', not ending in '.'")
    files = _tracked(pd)
    if not files:
        raise FileNotFoundError(f"No design files in {pd}")
    root = _cp_root(pd)
    ids = _ids(pd)
    newest = _taken(root / ids[-1]) if ids else 0.0
    while True:
        # each one is later than all before it, also when the clock stands still (Windows' moves in
        # steps of 16 ms) or was set back: 'last' has to be the one taken last
        t = newest = max(time.time(), newest + 2e-6)
        cid = time.strftime("%Y%m%d-%H%M%S", time.localtime(t)) + f"-{int(t * 1e6) % 1000000:06d}"
        cid += f"-{label}" if label else ""
        if not (root / cid).exists():
            break
    cp = root / cid
    cp.mkdir(parents=True)
    man = {"id": cid, "label": label, "time": t, "files": {}}
    for rel in files:
        dst = cp / "files" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile((instead or {}).get(pd / rel, pd / rel), dst)
        man["files"][rel.as_posix()] = _sha(dst)
    write_text(cp / "manifest.json", json.dumps(man, indent=1))
    return {"id": cid, "project": str(pd), "files": len(files), "path": str(cp)}


def _status(pd: Path, man: dict) -> dict:
    now = {rel.as_posix() for rel in _tracked(pd)}
    then = set(man["files"])
    changed = sorted(r for r in now & then if _sha(pd / r) != man["files"][r])
    return {"changed": changed, "added_since": sorted(now - then), "removed_since": sorted(then - now)}


@mcp.tool()
def list_checkpoints(project: str, compare: bool = False) -> list[dict]:
    """Checkpoints of the project, oldest first: id, label, time, file count. compare=True also
    says which files differ from the project now (changed / added_since / removed_since)."""
    pd = project_dir(project)
    out = []
    for cid in _ids(pd):
        man = _manifest(_cp_root(pd) / cid)
        row = {"id": cid, "label": man.get("label"), "files": len(man["files"]),
               "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(man["time"]))}
        if compare:
            row |= _status(pd, man)
        out.append(row)
    return out


@mcp.tool()
def restore_checkpoint(project: str, checkpoint_id: str) -> dict:
    """Put the project's design files back as they were at checkpoint_id ('last' = newest; the id that route(board=...) gives works too).
    First takes a checkpoint of the current state (returned as undo_id), so restoring that one
    undoes this restore. Design files created after the checkpoint are removed (they are kept in
    undo_id). Files open in KiCad are refused: close them first."""
    pd = project_dir(project)
    if of_router := _router_files(pd, checkpoint_id):       # the board and its settings alone: nothing else had changed
        for f in of_router:
            check_not_open(f)
        undo = checkpoint(str(pd), label="before-restore")
        changed = [f.name for f, was in of_router.items() if not f.exists() or _sha(f) != _sha(was)]
        for f, was in of_router.items():
            shutil.copyfile(was, f)
        forget()
        return {"restored": checkpoint_id, "undo_id": undo["id"], "changed": changed, "recreated": [], "removed": []}
    cp = _find(pd, checkpoint_id)
    man = _manifest(cp)
    for rel in man["files"]:  # verify the checkpoint before touching anything
        src = cp / "files" / rel
        if not src.exists() or _sha(src) != man["files"][rel]:
            raise RuntimeError(f"Checkpoint {cp.name} is damaged: {rel} is missing or changed")
    st = _status(pd, man)
    for rel in st["changed"] + st["removed_since"] + st["added_since"]:
        check_not_open(pd / rel)
    undo = checkpoint(str(pd), label="before-restore")
    for rel in st["changed"] + st["removed_since"]:
        dst = pd / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        write_bytes(dst, (cp / "files" / rel).read_bytes())
    for rel in st["added_since"]:
        (pd / rel).unlink()
    forget()  # boards cached by path: drop them, the files changed under them
    return {"restored": cp.name, "undo_id": undo["id"], "changed": st["changed"],
            "recreated": st["removed_since"], "removed": st["added_since"]}


# ----------------------------------------------------------------------------- edit_check
def _erc_types(sch: Path) -> Counter:
    from ..checks.cli_tools import run_erc
    rep = run_erc(str(sch), max_items=0)
    data = json.loads(Path(rep["report"]).read_text(encoding="utf-8"))
    Path(rep["report"]).unlink(missing_ok=True)
    return Counter(v.get("type") for s in data.get("sheets", []) for v in s.get("violations", []))


def _drc_types(pcb: Path) -> Counter:
    from ..checks.cli_tools import run_drc
    rep = run_drc(str(pcb), max_items=0)
    data = json.loads(Path(rep["report"]).read_text(encoding="utf-8"))
    Path(rep["report"]).unlink(missing_ok=True)
    c = Counter(v.get("type") for v in data.get("violations", []))
    c["unconnected_items"] += len(data.get("unconnected_items", []))
    c["schematic_parity"] += len(data.get("schematic_parity", []))
    return +c  # drop zero counts


def _counts(kind: str, f: Path) -> Counter:
    return _erc_types(f) if kind == "erc" else _drc_types(f)


@mcp.tool()
def edit_check(path: str, since: str | None = None, preview: bool = False) -> dict:
    """Check a schematic (ERC) or board (DRC) after an edit. Counts violations by type; with
    since=<checkpoint id> ('last' = newest) runs the same check on the checkpoint's copy and
    reports the change per type (before, after, delta) and the types that got worse, so a broken
    edit stands out. Take the checkpoint (checkpoint tool) before editing. preview=True also
    renders a picture with kicad-cli: a PNG for a board, SVGs for a schematic."""
    f = Path(path).resolve()
    if f.suffix not in (".kicad_sch", ".kicad_pcb"):
        raise ValueError("path must be a .kicad_sch or .kicad_pcb file")
    if not f.exists():
        raise FileNotFoundError(f)
    kind = "erc" if f.suffix == ".kicad_sch" else "drc"
    after = _counts(kind, f)
    out: dict = {"check": kind, "file": str(f), "after": dict(sorted(after.items())),
                 "total_after": sum(after.values())}
    if since is not None:
        pd = project_dir(str(f))
        cp = _find(pd, since)
        man = _manifest(cp)
        rel = f.relative_to(pd).as_posix()
        if rel not in man["files"]:
            raise FileNotFoundError(f"{rel} is not in checkpoint {cp.name} (it was added later)")
        with tempfile.TemporaryDirectory(prefix="kicad_editcheck_") as td:
            # the whole project, so ERC sees every sheet and the project's libraries
            shutil.copytree(cp / "files", td, dirs_exist_ok=True)
            before = _counts(kind, Path(td) / rel)
        types = sorted(set(before) | set(after))
        delta = {t: {"before": before[t], "after": after[t], "delta": after[t] - before[t]}
                 for t in types if before[t] != after[t]}
        out |= {"since": cp.name, "before": dict(sorted(before.items())), "total_before": sum(before.values()),
                "changed": delta, "worse": sorted(t for t, d in delta.items() if d["delta"] > 0),
                "better": sorted(t for t, d in delta.items() if d["delta"] < 0)}
        out["ok"] = not out["worse"]
    if preview:
        from ..app import cli
        if kind == "drc":
            png = Path(tempfile.gettempdir()) / f"{f.stem}_editcheck.png"
            cli("pcb", "render", "--side", "top", "-w", "800", "-h", "600", "--background", "opaque",
                "-o", str(png), str(f), timeout=600)
            out["preview"] = [str(png)]
        else:
            d = Path(tempfile.mkdtemp(prefix="sch_editcheck_"))
            from ..sch.hierarchy import project_root
            cli("sch", "export", "svg", "--exclude-drawing-sheet", "-o", str(d) + "/", str(project_root(f)))
            out["preview"] = [str(p) for p in sorted(d.glob("*.svg"))]
    return out
