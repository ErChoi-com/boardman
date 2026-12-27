"""The property templates now live in kicad_mcp/generated_tests/properties.py (the board property tests use them
too); this name stays so tests can keep writing `from quality import properties as P`."""
import sys

from kicad_mcp.generated_tests import properties as _properties

sys.modules[__name__] = _properties
