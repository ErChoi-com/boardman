"""Names every test that leaves a .kicad_prl in the repository: removes it after each test."""
import pytest
from pathlib import Path
@pytest.hookimpl(trylast=True)
def pytest_runtest_logfinish(nodeid, location):
    for p in Path("/repo").rglob("*.kicad_prl"):
        p.unlink(); open("/x/prl.txt","a").write(f"{nodeid}: {p}\n")
