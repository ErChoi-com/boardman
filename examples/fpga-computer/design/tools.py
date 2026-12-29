"""t(tool, ...): call one of boardman's MCP tools the way a client does. boardman's folder has to be on PYTHONPATH."""
import asyncio

from kicad_mcp.app import mcp


def t(tool, **args) -> str:
    r = asyncio.run(mcp.call_tool(tool, args))
    return "\n".join(c.text for c in (r[0] if isinstance(r, tuple) else r) if hasattr(c, "text"))
