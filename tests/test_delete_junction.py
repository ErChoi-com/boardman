"""Adding a junction and deleting it again leaves the schematic file exactly as it was, through the
tool, the delete family and sch_apply; a point with no junction is refused.

Why: there was no way to remove a junction left dangling after its wires were deleted (practice run
F16): the delete family and sch_apply could only add one.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import app
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.batch import sch_apply


def _sch(project):
    sch = project["schematic"]
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, value="1k")  # not an empty sheet
    return sch


def test_add_then_delete_junction_restores_the_file(project):
    sch = _sch(project)
    ways = [lambda x, y: SC.delete_junction(sch, x, y),
            lambda x, y: app.call_family("delete", junction={"schematic_path": sch, "x_mm": x, "y_mm": y}),
            lambda x, y: sch_apply(sch, [{"op": "delete_junction", "x_mm": x, "y_mm": y}], verify=False)]

    def gen(rng):
        return sch, (round(rng.randint(10, 200) * 1.27, 2), round(rng.randint(10, 150) * 1.27, 2),
                     rng.randrange(len(ways)))

    def do(path, c):
        SC.add_junction(path, c[0], c[1])
        return c

    def undo(path, c):
        ways[c[2]](c[0], c[1])

    P.undoes(do, undo, gen, snapshot=lambda path: Path(path).read_text(encoding="utf-8"), seeds=range(9))


def test_only_the_junction_at_the_point_goes(project):
    """catches: deleting by a loose match (wrong junction, or every junction)."""
    sch = _sch(project)
    SC.add_junction(sch, 25.4, 25.4)
    SC.add_junction(sch, 50.8, 25.4)
    out = SC.delete_junction(sch, 50.8, 25.4)
    assert out["deleted"] == 1 and out["junctions"] == [[50.8, 25.4]]
    assert SC.list_schematic_items(sch)["junctions"] == [[25.4, 25.4]]
    with pytest.raises(KeyError, match="No junction"):
        SC.delete_junction(sch, 50.8, 25.4)


def test_a_no_connect_flag_can_be_taken_off_a_pin(project):
    """A pin marked no-connect has to lose the flag before it is wired, or ERC flags the wire.
    Why: adding a second thumbstick needed spare MCU pins, and every spare pin carried a flag
    that no tool could remove. catches: a flag that stays, or flags on other pins going too."""
    sch = _sch(project)
    SC.add_symbol(sch, "Device:R", 101.6, 50.8, value="1k")
    before = Path(sch).read_text(encoding="utf-8")
    SC.add_no_connect(sch, "R1.1")
    SC.add_no_connect(sch, "R2.1")
    sch_apply(sch, [{"op": "delete_no_connect", "pin": "R2.1"}], verify=False)
    assert len(SC.list_schematic_items(sch)["no_connects"]) == 1
    app.call_family("delete", no_connect={"schematic_path": sch, "pin": "R1.1"})
    assert Path(sch).read_text(encoding="utf-8") == before
    with pytest.raises(KeyError, match="No no_connect"):
        SC.delete_no_connect(sch, "R1.1")
