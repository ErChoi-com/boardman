"""The chip and its firmware in Renode: data/inside/Probe.cs, a peripheral of the running machine."""
from __future__ import annotations

import json
from pathlib import Path

from ...backend_renode import RENODE_START_S, RenodeBackend, _mon_path
from .probe import ProbeSource

PROBE = Path(__file__).resolve().parents[3] / "data" / "inside" / "Probe.cs"
NAME = "insideProbe"            # its name in Renode
HERE = "_inside_probe_of"       # on the Renode that has it: a second view of the same run uses it again


class RenodeSource(ProbeSource):
    @classmethod
    def fits(cls, run):
        return isinstance(run.bench.backend, RenodeBackend)

    def _ask(self, what: str, send: dict | None = None):
        """One call of the probe, with a file for what goes in or comes out."""
        r, f = self.run.bench.backend._r, self.run.bench.backend.dir.resolve() / "inside.json"
        if send is not None:
            f.write_text(json.dumps(send), encoding="utf-8")
        r.cmd(f'sysbus.{NAME} {what} "{f.as_posix()}"')
        return json.loads(f.read_text(encoding="utf-8")) if send is None else None

    def describe(self):
        r = self.run.bench.backend._r
        if not getattr(r, HERE, False):
            r.cmd(f"include {_mon_path(PROBE)}", RENODE_START_S)
            r.cmd(f'machine LoadPlatformDescriptionFromString "{NAME}: Miscellaneous.Probe @ sysbus"', RENODE_START_S)
            setattr(r, HERE, True)
        d = self._ask("Describe")
        d["blocks"] = [b for b in d["blocks"] if b["name"] != NAME]
        return d

    def start(self, how):
        self._ask("Open", how)

    def drain(self):
        return self._ask("Drain")

    def stop(self):
        b = self.run.bench.backend
        if b.process is not None and b.process.poll() is None:
            b._r.cmd(f"sysbus.{NAME} Close")
