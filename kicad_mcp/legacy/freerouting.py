"""ARCHIVED: routing through Freerouting (Specctra DSN out, SES back in). Not a tool any more.

Why archived: on the run01 gamepad (44 parts, 2 layers) Freerouting ran about 35 minutes, still left nets
unrouted and failed DRC, while route_board routed the same board in 42 s with no DRC errors. It also needs a
JAR, Java 21+ or Docker, and reaches out to api.freerouting.app. The built-in router (route_board) is now
the only router the tools and docs point to.

Nothing in the server imports this module and it registers no tool. To compare it with route_board,
call route() from Python on a machine with the JAR (FREEROUTING_JAR or ~/.kicad-mcp/freerouting.jar).
To bring it back as a tool: add `from ..app import mcp`, decorate route() with
@mcp.tool(name="autoroute") and freerouting_status() with @mcp.tool(), add "freerouting": "pcb" to
app.GROUP_OF_MODULE, and import kicad_mcp.legacy.freerouting from kicad_mcp/__init__.py.

Runtime discovery adapted from mixelpixx/KiCAD-MCP-Server (python/commands/freerouting.py, MIT,
Copyright (c) 2024 mixelpixx).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from ..specctra import _import, export_dsn

DEFAULT_JAR = Path(os.environ.get("FREEROUTING_JAR", Path.home() / ".kicad-mcp" / "freerouting.jar"))
MIN_JAVA = 21
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW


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


def freerouting_status() -> dict:
    """Whether route() can run here: the JAR, the Java version it needs and Docker."""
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


def route(board_path: str, passes: int = 100, timeout_s: int = 600, keep_existing_tracks: bool = True,
          runtime: str = "auto") -> dict:
    """Route the board with Freerouting: export DSN, run the JAR headless, import the session. runtime:
    'auto' (Java if new enough, else Docker), 'java' or 'docker'. Raises when neither is there."""
    rt = _runtime(DEFAULT_JAR, runtime)
    work = Path(tempfile.mkdtemp(prefix="kicad_freerouting_"))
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
