"""Shim for copper's pcb.worker: run workers/<script>.py with this interpreter (it has pcbnew)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from ..mcp.registry import ToolError

WORKERS = Path(__file__).with_name("workers")
MARK = "@@COPPER_RESULT@@"


def run(script: str, request: dict, timeout: int = 300) -> dict:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", str(WORKERS / f"{script}.py")], input=json.dumps(request),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           env=env, cwd=str(WORKERS), creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        raise ToolError(f"pcbnew worker '{script}' timed out after {timeout}s; the board was not modified")
    payload = None
    for line in reversed((r.stdout or "").splitlines()):
        if line.startswith(MARK):
            try:
                payload = json.loads(line[len(MARK):])
            except ValueError:
                pass
            break
    if payload is None:
        tail = ((r.stderr or "") + "\n" + (r.stdout or "")).strip()[-1500:]
        raise ToolError(f"pcbnew worker '{script}' crashed (exit {r.returncode}); board not modified. {tail}")
    if not payload.get("ok"):
        raise ToolError(payload.get("error", "worker failed"), code=payload.get("code"), fix=payload.get("fix"))
    return payload.get("result", {})
