"""Autorouting through Freerouting (Specctra DSN out, SES back in).

Technique and the SES/lock handling adapted from mixelpixx/KiCAD-MCP-Server
(python/commands/freerouting.py, MIT, Copyright (c) 2024 mixelpixx).

Nothing is downloaded here. The tools need a Freerouting JAR (FREEROUTING_JAR, or
~/.kicad-mcp/freerouting.jar) and either Java 21+ (JAVA_HOME or PATH) or Docker.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pcbnew

from .app import load, mcp, save

DEFAULT_JAR = Path(os.environ.get("FREEROUTING_JAR", Path.home() / ".kicad-mcp" / "freerouting.jar"))
MIN_JAVA = 21
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW


# ----------------------------------------------------------------------------- s-expr helpers
def _sexpr_end(text: str, start: int) -> int:
    """Index just past the parenthesised expression opening at text[start]; quotes respected."""
    depth, in_str = 0, False
    for i in range(start, len(text)):
        ch = text[i]
        if ch == '"':
            in_str = not in_str
        elif in_str:
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


_PLACEMENT_RE = re.compile(r"\(placement(?=[\s)])")


def _strip_ses_placement(ses: str) -> str:
    """Drop the SES (placement ...) block: ImportSpecctraSES aborts the whole import when a placed
    reference isn't unique on the board, and a headless Freerouting run never moves parts."""
    m = _PLACEMENT_RE.search(ses)
    if not m:
        return ses
    end = _sexpr_end(ses, m.start())
    return ses if end < 0 else ses[:m.start()] + ses[end:]


def _api_ok(result) -> bool:
    return result is True or (type(result) is int and result == 0)


# ----------------------------------------------------------------------------- runtime discovery
def _jar_required_java(jar: Path) -> int:
    """Java release the JAR's Main-Class was compiled for (class major version - 44)."""
    try:
        with zipfile.ZipFile(jar) as z:
            manifest = z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
            main = next(l.split(":", 1)[1].strip() for l in manifest.splitlines() if l.startswith("Main-Class:"))
            header = z.read(main.replace(".", "/") + ".class")[:8]
        if header[:4] == b"\xca\xfe\xba\xbe":
            return max(MIN_JAVA, int.from_bytes(header[6:8], "big") - 44)
    except Exception:
        pass
    return MIN_JAVA


def _java_major(java: str) -> int | None:
    try:
        r = subprocess.run([java, "-version"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20,
                           creationflags=_NO_WINDOW)
    except Exception:
        return None
    m = re.search(r'version "(\d+)(?:\.(\d+))?', r.stderr + r.stdout)
    if not m:
        return None
    major = int(m.group(1))
    return int(m.group(2)) if major == 1 and m.group(2) else major


def _find_java(required: int) -> tuple[str | None, int | None]:
    cands = []
    if os.environ.get("JAVA_HOME"):
        j = shutil.which("java", path=str(Path(os.environ["JAVA_HOME"]) / "bin"))
        if j:
            cands.append(j)
    if shutil.which("java"):
        cands.append(shutil.which("java"))
    for root in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / d
                 for d in ("Eclipse Adoptium", "Java", "Microsoft", "Zulu", "BellSoft")):
        if root.exists():
            cands += [str(p) for p in root.glob("*/bin/java.exe")]
    best = (None, None)
    for c in dict.fromkeys(cands):
        v = _java_major(c)
        if v and v >= required:
            return c, v
        if v and best[1] is None:
            best = (c, v)
    return best


def _find_docker() -> str | None:
    d = shutil.which("docker")
    if not d:
        return None
    try:
        r = subprocess.run([d, "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=20, creationflags=_NO_WINDOW)
        return d if r.returncode == 0 else None
    except Exception:
        return None


def _runtime(jar: Path, mode: str) -> dict:
    """Pick how to run the JAR: {'mode': 'java'|'docker', ...} or raise with what's missing."""
    if not jar.exists():
        raise FileNotFoundError(
            f"No Freerouting JAR at {jar}. Download freerouting-<version>.jar from "
            "https://github.com/freerouting/freerouting/releases and save it there, or set FREEROUTING_JAR.")
    need = _jar_required_java(jar)
    if mode in ("auto", "java"):
        java, ver = _find_java(need)
        if java and ver and ver >= need:
            return {"mode": "java", "java": java, "java_version": ver, "needs_java": need}
        if mode == "java":
            raise RuntimeError(f"Freerouting needs Java {need}+; found {ver or 'none'} ({java or 'no java'}).")
    docker = _find_docker()
    if docker:
        return {"mode": "docker", "docker": docker, "image": f"eclipse-temurin:{need}-jre", "needs_java": need}
    raise RuntimeError(
        f"Freerouting needs Java {need}+ or a running Docker. Install a JRE (e.g. Eclipse Temurin {need}) "
        "or start Docker Desktop, then retry.")


# ----------------------------------------------------------------------------- tools
@mcp.tool()
def freerouting_status() -> dict:
    """Report whether autoroute can run here: the JAR, Java version and Docker."""
    jar = DEFAULT_JAR
    need = _jar_required_java(jar) if jar.exists() else MIN_JAVA
    java, ver = _find_java(need)
    out = {"jar": str(jar), "jar_found": jar.exists(), "needs_java": need, "java": java, "java_version": ver,
           "docker": _find_docker()}
    try:
        out["will_use"] = _runtime(jar, "auto")["mode"]
    except Exception as e:
        out["will_use"] = None
        out["problem"] = str(e)
    return out


@mcp.tool()
def export_dsn(board_path: str, dsn_path: str | None = None) -> str:
    """Export the board as a Specctra DSN file (for Freerouting or another autorouter).
    Net classes from the .kicad_pro become DSN classes with their widths and clearances."""
    b = load(board_path)
    out = Path(dsn_path) if dsn_path else Path(board_path).with_suffix(".dsn")
    if not _api_ok(pcbnew.ExportSpecctraDSN(b, str(out))):
        raise RuntimeError("ExportSpecctraDSN failed (does the board have an Edge.Cuts outline?)")
    return str(out)


def _import(board_path: str, ses_path: Path, keep_routed_nets: bool) -> dict:
    b = load(board_path)
    before = sum(1 for _ in b.GetTracks())
    ses = _strip_ses_placement(ses_path.read_text(encoding="utf-8", errors="replace"))
    tmp = Path(tempfile.mkdtemp(prefix="kicad_ses_")) / ses_path.name
    tmp.write_text(ses, encoding="utf-8")
    # ImportSpecctraSES deletes every unlocked track before adding the session's wires. Lock what's
    # there so existing routing survives, then put the lock flags back.
    was = []
    if keep_routed_nets:
        for t in b.GetTracks():
            was.append((t, bool(t.IsLocked())))
            t.SetLocked(True)
    ok = pcbnew.ImportSpecctraSES(b, str(tmp))
    for t, l in was:
        t.SetLocked(l)
    if not _api_ok(ok):
        raise RuntimeError(f"ImportSpecctraSES failed for {ses_path}")
    save(b, board_path)
    tracks = [t for t in b.GetTracks()]
    return {"tracks_before": before, "tracks_after": len(tracks),
            "vias": sum(isinstance(t, pcbnew.PCB_VIA) for t in tracks)}


@mcp.tool()
def import_ses(board_path: str, ses_path: str, keep_existing_tracks: bool = True) -> dict:
    """Import a Specctra session (.ses) from an autorouter into the board. With
    keep_existing_tracks (default) the tracks already on the board stay; otherwise KiCad replaces
    all unlocked tracks with the session's."""
    return _import(board_path, Path(ses_path), keep_existing_tracks)


@mcp.tool()
def autoroute(board_path: str, passes: int = 100, timeout_s: int = 600, keep_existing_tracks: bool = True,
              runtime: str = "auto") -> dict:
    """Autoroute the board with Freerouting: export DSN, run Freerouting headless, import the
    result. Uses net-class widths/clearances. keep_existing_tracks keeps tracks you already drew.
    runtime: 'auto' (Freerouting via Java 21+ or Docker if available, else the built-in router),
    'java', 'docker' or 'builtin' (route_board). Run fill_zones and run_drc afterwards."""
    if runtime == "builtin":
        from .guided_route import route_board
        return {"runtime": "builtin"} | route_board(board_path, ripup="none" if keep_existing_tracks else "all")
    try:
        rt = _runtime(DEFAULT_JAR, runtime)
    except Exception as e:
        if runtime != "auto":
            raise
        from .guided_route import route_board
        return {"runtime": "builtin", "freerouting_unavailable": str(e)[:200]} | route_board(
            board_path, ripup="none" if keep_existing_tracks else "all")
    work = Path(tempfile.mkdtemp(prefix="kicad_autoroute_"))
    stem = Path(board_path).stem
    dsn, ses = work / f"{stem}.dsn", work / f"{stem}.ses"
    export_dsn(board_path, str(dsn))
    common = ["--gui.enabled=false", "-mp", str(passes)]
    if rt["mode"] == "java":
        cmd = [rt["java"], "-jar", str(DEFAULT_JAR), "-de", str(dsn), "-do", str(ses), *common]
    else:
        cmd = [rt["docker"], "run", "--rm", "-v", f"{DEFAULT_JAR}:/app/freerouting.jar:ro",
               "-v", f"{work}:/work", rt["image"], "java", "-jar", "/app/freerouting.jar",
               "-de", f"/work/{dsn.name}", "-do", f"/work/{ses.name}", *common]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout_s, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Freerouting didn't finish in {timeout_s}s; raise timeout_s or lower passes")
    if not ses.exists():
        raise RuntimeError(f"Freerouting wrote no session (exit {r.returncode}): {(r.stderr or r.stdout)[-1500:]}")
    res = _import(board_path, ses, keep_existing_tracks)
    unrouted = None
    m = re.findall(r"(\d+)\s+unrouted", r.stdout + r.stderr)
    if m:
        unrouted = int(m[-1])
    return res | {"runtime": rt["mode"], "unrouted_reported": unrouted, "work_dir": str(work)}
