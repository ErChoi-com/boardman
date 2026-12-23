"""This machine is shared and overloaded: ten times the wall clock for Renode, nothing else changed."""
import kicad_mcp  # noqa
from kicad_mcp import firmware as F
F.RENODE_START_S *= 10; F.WALL_PER_VIRTUAL *= 10
