"""Whether the tracks a placement asks for find room: the board in tiles, in each the mm of track it will likely carry against
the mm there is copper for.

    asked   each net is drawn as its shortest tree of straight wires (as the placer's wire length is); a wire goes there along one
            of its two bends, half of it counted on each
    there   layers x tile area / (track + clearance), less what pads and their clearance take of it on each layer
    full    asked / there; over track_fill the tile is over-full

An estimate, before any track is drawn: it knows nothing of the order nets are routed in or of the way round a pad. How far it
foretells what the router then can't join is in docs/auto-place.md. So it is no limit: the placer's cost counts what is over,
which draws wires and parts apart there, and the answer names the fullest tiles."""
from __future__ import annotations

import math

import numpy as np

TILE = 12               # tiles along the board's longer side, at least TRACKS tracks wide each
TRACKS = 8


class Tiles:
    def __init__(self, outline: dict, tech: dict, rules: dict):
        x0, y0, x1, y1 = outline["bbox"]
        self.pitch = tech["track"] + tech["clearance"]
        side = max(max(x1 - x0, y1 - y0) / TILE, TRACKS * self.pitch)
        self.nx, self.ny = max(1, round((x1 - x0) / side)), max(1, round((y1 - y0) / side))
        self.w, self.h = (x1 - x0) / self.nx, (y1 - y0) / self.ny
        self.x0, self.y0, self.layers = x0, y0, tech.get("layers", 2)
        self.clear, self.most = tech["clearance"], rules["track_fill"]
        self.there = self.asked = None

    def _boxes(self, boxes) -> np.ndarray:
        """mm2 of each tile that the boxes cover."""
        out = np.zeros((self.nx, self.ny))
        if len(boxes):
            b = np.asarray(boxes, float)
            xs, ys = self.x0 + self.w * np.arange(self.nx), self.y0 + self.h * np.arange(self.ny)
            dx = np.clip(np.minimum(b[:, None, 2], xs + self.w) - np.maximum(b[:, None, 0], xs), 0, None)
            dy = np.clip(np.minimum(b[:, None, 3], ys + self.h) - np.maximum(b[:, None, 1], ys), 0, None)
            out = np.einsum("ki,kj->ij", dx, dy)
        return out

    def measure(self, parts, wires):
        """parts: the placed ones, for their pads; wires: [(x0, y0, x1, y1)]."""
        flat, through = [], []
        for p in parts:
            for pd in p.pads:
                x, y = p.pad_pos(pd)
                w, h = pd.get("w", 0) / 2 + self.clear, pd.get("h", 0) / 2 + self.clear
                if p.rot % 180 == 90:
                    w, h = h, w
                (through if pd.get("type") in ("tht", "npth") else flat).append((x - w, y - h, x + w, y + h))
        area = self.w * self.h
        free = (self.layers * area - np.minimum(self._boxes(flat), area) - self.layers * np.minimum(self._boxes(through), area))
        self.there = np.maximum(free, 0.02 * area) / self.pitch
        self.asked = np.zeros((self.nx, self.ny))
        for (i, j), mm in self.trace(wires).items():
            self.asked[i, j] = mm
        return self

    def trace(self, wires) -> dict:
        """{(column, row): mm of track there} of wires, each along both of its bends, half on each."""
        out: dict = {}
        x0, y0, w, h, nx, ny = self.x0, self.y0, self.w, self.h, self.nx, self.ny
        for a, b, c, d in wires:
            i0, i1, j0, j1 = self._at(a, x0, w, nx), self._at(c, x0, w, nx), self._at(b, y0, h, ny), self._at(d, y0, h, ny)
            if i0 == i1 and j0 == j1:
                out[i0, j0] = out.get((i0, j0), 0.0) + abs(a - c) + abs(b - d)
                continue
            lo, hi = min(a, c), max(a, c)
            for i in range(min(i0, i1), max(i0, i1) + 1):
                mm = (min(hi, x0 + (i + 1) * w) - max(lo, x0 + i * w)) / 2
                for j in (j0, j1):
                    out[i, j] = out.get((i, j), 0.0) + mm
            lo, hi = min(b, d), max(b, d)
            for j in range(min(j0, j1), max(j0, j1) + 1):
                mm = (min(hi, y0 + (j + 1) * h) - max(lo, y0 + j * h)) / 2
                for i in (i0, i1):
                    out[i, j] = out.get((i, j), 0.0) + mm
        return out

    @staticmethod
    def _at(v, v0, size, n) -> int:
        return min(n - 1, max(0, int((v - v0) / size)))

    def full(self) -> np.ndarray:
        return self.asked / self.there

    def over(self) -> float:
        """mm of track that find no room, all tiles together."""
        return float(np.maximum(self.asked - self.most * self.there, 0).sum())

    def report(self, parts) -> dict:
        full, out = self.full(), []
        for i, j in sorted(np.argwhere(full > self.most).tolist(), key=lambda t: -full[t[0], t[1]])[:8]:
            x, y = self.x0 + i * self.w, self.y0 + j * self.h
            r = x, y, x + self.w, y + self.h
            here = sorted(p.ref for p in parts if p.placed and p.pads and (lambda q: q[0] < r[2] and q[2] > r[0] and q[1] < r[3] and q[3] > r[1])(p.rect()))
            out.append({"box": [round(v, 1) for v in r], "full": round(float(full[i, j]), 2), "parts": here})
        return {"tile_mm": [round(self.w, 1), round(self.h, 1)], "layers": self.layers, "fullest": round(float(full.max()), 2), "over_full": out}
