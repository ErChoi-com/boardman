"""The nets of a whole project by KiCad's own reading, and a guard for tools that only change how a sheet looks."""
from __future__ import annotations

import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from ..app import cli
from ..kicad import sexpr as S
from ..kicad.files import held_back, read_text
from .sheets import project_root, tree


def project_nets(path) -> dict[str, frozenset]:
    """{name: {'REF.PIN'}} of the whole project that a sheet belongs to, by kicad-cli, with what held_back() keeps already in."""
    root = project_root(path)
    files = {n["file"] for n in tree(root)} | {Path(path).resolve()}
    top = Path(os.path.commonpath([f.parent for f in files]))
    with tempfile.TemporaryDirectory(prefix="kicad_net_") as tmp:
        for f in files:
            if f.exists():
                copy = Path(tmp) / f.relative_to(top)
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_text(read_text(f), encoding="utf-8")
        if (pro := root.with_suffix(".kicad_pro")).is_file():
            shutil.copy2(pro, Path(tmp) / pro.relative_to(top))
        out = Path(tmp) / "net.net"
        cli("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(Path(tmp) / root.relative_to(top)))
        nets = S.parse(out.read_text(encoding="utf-8"))
    return {str(S.first(n, "name")[1]): frozenset(f"{S.first(d, 'ref')[1]}.{S.first(d, 'pin')[1]}" for d in S.find(n, "node"))
            for n in S.walk(S.first(nets, "nets"), "net")}


@contextmanager
def nets_must_stay(path, doing: str, called: bool = True):
    """For a tool that only changes how a sheet looks: what is done inside is written when KiCad reads the same nets from it, and taken back with an error
    that names the first pins otherwise. called: and the nets' names too."""
    before = project_nets(path)
    with held_back():
        yield
        after = project_nets(path)
        was, now = ({pins for pins in nets.values() if len(pins) > 1} for nets in (before, after))
        names = {n for nets in (before, after) for n in nets if called and before.get(n) != after.get(n) and not n.startswith(("Net-(", "unconnected-("))}
        if was != now or names:
            gone = sorted(was - now, key=lambda g: (len(g), sorted(g)))
            say = f"the connection of {', '.join(sorted(gone[0])[:4])}" if gone else f"the net {sorted(names)[0]}" if names else \
                f"{', '.join(sorted(min(now - was, key=len))[:4])}, which are not connected"
            raise ValueError(f"{doing} would change {say} ({len(was ^ now) or len(names)} nets in all); nothing was written")
