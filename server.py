"""KiCad MCP server entry point (stdio). Tools live in the kicad_mcp package.

Run with the venv built on KiCad's bundled Python (see README.md).
"""
import os
import sys

# pcbnew can print to stdout from C++; stdout is the MCP channel, so move fd 1 to stderr
# and give the MCP transport a private copy of the real stdout. Must happen before pcbnew loads.
_real_stdout_fd = os.dup(1)
os.dup2(2, 1)
sys.stdout = os.fdopen(_real_stdout_fd, "w", encoding="utf-8", buffering=1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kicad_mcp import mcp  # noqa: E402

if __name__ == "__main__":
    mcp.run()
