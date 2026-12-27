"""Register-table -> Renode peripheral stub generator: command-line wrapper.

The generator lives in kicad_mcp/datasheets/renode_stub.py, where the board export (export_renode) uses it for
parts Renode has no class for; it is loaded here by path, so this script still needs only the
standard library (importing the kicad_mcp package would pull in KiCad and the MCP server).
Table format: that module's docstring. Shipped tables: kicad_mcp/data/register_tables/*.json;
gen/stub_examples/demo_mmio.json shows an MMIO block.

Usage: python -I gen/stub.py table.json outdir [mmio_base | i2c/spi parent]
Verified by run/stub/verify.py.
"""
import importlib.util
import os
import sys

CORE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "kicad_mcp", "datasheets", "renode_stub.py")

_spec = importlib.util.spec_from_file_location("renode_stub", CORE)
_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_core)
# the generator's names (generate, load, masks, DEFAULTS, ...) as this module's, for `import stub`
globals().update({k: v for k, v in vars(_core).items() if not k.startswith("__")})

if __name__ == "__main__":
    _core.main(sys.argv[1:])
