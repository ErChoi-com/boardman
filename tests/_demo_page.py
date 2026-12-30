"""Works a page of kicad_mcp.sim.demo in a real browser, as a visitor would, and keeps pictures of it.

    python tests/_demo_page.py docs/demo/gamepad.html shots

visit() is what tests/test_demo.py checks; .github/workflows/demo.yml keeps the pictures. The browser is the installed Chrome, or
Playwright's own Chromium. Nothing here knows the board: what there is to work comes from the recording in the page.
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import re
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path

DEVICES = {"computer": {"viewport": {"width": 1360, "height": 860}},
           "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "has_touch": True, "is_mobile": True}}
VALUE = "(to) => globalThis.Recorded.read(to)"


def recording(html: str) -> dict:
    """The recording as the page holds it, put together again."""
    packed = json.loads(gzip.decompress(base64.b64decode(re.search(r'id="data">([^<]*)<', html)[1])))
    pieces: list = []

    def whole(v):
        if isinstance(v, dict):
            return pieces[v["$"]] if list(v) == ["$"] else {k: whole(x) for k, x in v.items()}
        return [whole(x) for x in v] if isinstance(v, list) else v
    for p in packed["pieces"]:
        pieces.append(whole(p))
    return whole(packed["whole"])


def chrome() -> str | None:
    """The installed Chrome."""
    there = [Path(os.environ.get(k, ".")) / "Google/Chrome/Application/chrome.exe" for k in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")]
    return shutil.which("google-chrome") or next((str(f) for f in there if f.exists()), None)


@contextmanager
def _browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome())
        try:
            yield b
        finally:
            b.close()


class Visitor:
    """One device with the page open."""

    def __init__(self, browser, html: Path, device: str, shots: Path | None = None, film: bool = False):
        self.device, self.shots = device, shots
        self.asked, self.wrong = [], []             # what the page wanted from elsewhere, and what went wrong in it
        self.context = browser.new_context(**DEVICES[device], color_scheme="light", **({"record_video_dir": str(shots), "record_video_size": DEVICES[device]["viewport"]} if film else {}))
        self.page = p = self.context.new_page()
        p.on("request", lambda r: self.asked.append(r.url) if not r.url.startswith(("data:", "blob:")) else None)
        p.on("pageerror", lambda e: self.wrong.append(str(e)))
        p.on("console", lambda m: self.wrong.append(m.text) if m.type == "error" else None)
        p.goto(html.resolve().as_uri())
        p.wait_for_selector(".pane .body > *", state="attached", timeout=20_000)
        p.wait_for_timeout(500)

    def close(self):
        self.context.close()

    def value(self, address: str):
        return self.page.evaluate(VALUE, address)

    def shot(self, name: str, whole: bool = False):
        if self.shots:
            self.page.screenshot(path=str(self.shots / f"{self.device}-{name}.jpg"), type="jpeg", quality=80, full_page=whole)

    def _middle(self, spot) -> tuple[float, float]:
        spot.scroll_into_view_if_needed()
        b = spot.bounding_box()
        return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def _pointer(self, spot, kind: str, x: float, y: float):
        """A finger: Playwright has only whole taps."""
        spot.dispatch_event(kind, {"pointerId": 5, "pointerType": "touch", "isPrimary": True, "button": 0, "buttons": 1, "clientX": x, "clientY": y, "bubbles": True})

    def hold(self, spot, dx: float = 0, dy: float = 0):
        """Press there, or drag from there, and stay."""
        x, y = self._middle(spot)
        if self.device == "phone":
            spot.evaluate("(e) => { e.setPointerCapture = () => {}; }")         # there is no such finger to follow
            self._pointer(spot, "pointerdown", x, y)
            if dx or dy:
                self._pointer(spot, "pointermove", x + dx, y + dy)
        else:
            self.page.mouse.move(x, y)
            self.page.mouse.down()
            if dx or dy:
                self.page.mouse.move(x + dx, y + dy, steps=12)
        self.page.wait_for_timeout(350)

    def let_go(self, spot):
        if self.device == "phone":
            self._pointer(spot, "pointerup", 0, 0)
        else:
            self.page.mouse.up()
        self.page.wait_for_timeout(350)

    def steps(self) -> list[str]:
        return self.page.eval_on_selector_all("#steps li", "(all) => all.map((e) => e.innerText)")

    def on(self, times: int = 1):
        for _ in range(times):
            if self.page.locator("#on").is_enabled():
                self.page.locator("#on").click()
        self.page.wait_for_timeout(700)


def look(html: Path, shots: Path):
    """Pictures of both devices: at rest, a button followed through the firmware to the end, a stick held; and a clip."""
    shots.mkdir(parents=True, exist_ok=True)
    told = recording(html.read_text(encoding="utf-8"))
    named = next((b for b in told["plan"]["buttons"] if b["label"] and len(b["label"]) == 1), None)
    with _browser() as browser:
        for device in DEVICES:
            v = Visitor(browser, html, device, shots, film=device == "computer")
            try:
                v.shot("1-start")
                if named:
                    b = v.page.get_by_label(named["label"], exact=True)
                    v.hold(b)
                    v.page.wait_for_timeout(5000)
                    v.shot("2-button-held")
                    v.let_go(b)
                    v.page.wait_for_timeout(9000 if device == "computer" else 500)
                    v.on(3)
                    v.shot("3-button-later")
                for st in told["plan"]["sticks"][:1]:
                    pad = v.page.get_by_label(f"Stick {st['part']}")
                    v.hold(pad, 60, -10)
                    v.page.wait_for_timeout(4000)
                    v.shot("4-stick-held")
                    v.let_go(pad)
                v.page.locator("details summary").first.click()
                v.shot("5-whole", whole=True)
                for line in v.wrong:
                    print(f"{device}: {line}")
            finally:
                v.close()


if __name__ == "__main__":
    look(Path(sys.argv[1]), Path(sys.argv[2]))
