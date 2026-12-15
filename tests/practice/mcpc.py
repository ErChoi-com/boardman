"""A small MCP client for practice runs: one tracewright server kept running, driven from a shell
the way an assistant's MCP client drives it. Every call and its answer is logged.

    python tests/practice/mcpc.py serve RUN_DIR &          start the server (stdio) for RUN_DIR
    python tests/practice/mcpc.py tools RUN_DIR            tool names and first lines
    python tests/practice/mcpc.py call RUN_DIR TOOL '{"arg": 1}'   (or @args.json, or - for stdin)
    python tests/practice/mcpc.py stop RUN_DIR

The log is RUN_DIR/calls.jsonl: {t, tool, args, ok, seconds, result | error} per call.
Works on Windows and Linux (loopback TCP, no Unix sockets).
"""
import asyncio
import json
import os
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PORT_FILE = ".mcpc.port"
CALL_TIMEOUT_S = 3600


def _send(run: Path, req: dict) -> dict:
    port = int((run / PORT_FILE).read_text())
    with socket.create_connection(("127.0.0.1", port), timeout=CALL_TIMEOUT_S) as s:
        s.sendall(json.dumps(req).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 16)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf)


def _text(result) -> object:
    """The tool's answer: structured content if given, else its text parsed as JSON when it is JSON."""
    if result.structuredContent is not None:
        sc = result.structuredContent
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    parts = [c.text for c in result.content if getattr(c, "text", None) is not None]
    text = "\n".join(parts)
    try:
        return json.loads(text)
    except ValueError:
        return text


async def _serve(run: Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # pass this shell's environment on, as `claude mcp add -e KEY=...` would: the MCP SDK's default
    # environment keeps only HOME, PATH and a few others
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")], cwd=str(run),
                                   env=dict(os.environ))
    log = open(run / "calls.jsonl", "a", encoding="utf-8")
    async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        stop = asyncio.Event()

        async def handle(reader, writer):
            req = json.loads(await reader.readline())
            out: dict
            if req.get("op") == "stop":
                out = {"ok": True}
                stop.set()
            elif req.get("op") == "tools":
                tl = await session.list_tools()
                out = {"ok": True, "result": [{"name": t.name, "doc": (t.description or "").split("\n")[0]}
                                              for t in tl.tools]}
            else:
                t0 = time.time()
                try:
                    res = await session.call_tool(req["tool"], req.get("args") or {})
                    body = _text(res)
                    out = {"ok": not res.isError, ("error" if res.isError else "result"): body}
                except Exception as e:  # transport-level failure: the server died or hung
                    out = {"ok": False, "error": f"client: {type(e).__name__}: {e}"}
                out["seconds"] = round(time.time() - t0, 2)
                log.write(json.dumps({"t": round(t0, 1), "tool": req["tool"], "args": req.get("args"), **out},
                                     default=str) + "\n")
                log.flush()
            writer.write(json.dumps(out, default=str).encode() + b"\n")
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        (run / PORT_FILE).write_text(str(server.sockets[0].getsockname()[1]))
        async with server:
            await stop.wait()
    (run / PORT_FILE).unlink(missing_ok=True)
    log.close()


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd, run = argv[0], Path(argv[1]).resolve()
    if cmd == "serve":
        run.mkdir(parents=True, exist_ok=True)
        (run / PORT_FILE).unlink(missing_ok=True)     # left by a server that was killed
        asyncio.run(_serve(run))
        return
    if not (run / PORT_FILE).is_file():
        sys.exit(f"no server for {run}: start one with `mcpc.py serve {run}`")
    if cmd == "stop":
        try:
            print(json.dumps(_send(run, {"op": "stop"})))
        except ConnectionRefusedError:
            (run / PORT_FILE).unlink(missing_ok=True)
            print(json.dumps({"ok": True, "note": "no server was running"}))
    elif cmd == "tools":
        for t in _send(run, {"op": "tools"})["result"]:
            print(f"{t['name']}: {t['doc']}")
    elif cmd == "call":
        raw = argv[3] if len(argv) > 3 else "{}"
        if raw == "-":
            raw = sys.stdin.read()
        elif raw.startswith("@"):
            raw = Path(raw[1:]).read_text(encoding="utf-8")
        out = _send(run, {"tool": argv[2], "args": json.loads(raw)})
        print(json.dumps(out, indent=1, default=str))
        sys.exit(0 if out.get("ok") else 1)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
