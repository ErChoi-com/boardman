"""Render helpers for visual checks: SVG -> PNG and side-by-side comparison, via headless Chromium."""
import base64
from pathlib import Path

from playwright.sync_api import sync_playwright

# Crop the SVG to the bounding box of its drawn content (kicad-cli exports the whole sheet,
# so the board is otherwise a tiny speck on an A4 page), then scale it to the requested width.
_FIT_JS = """
([width, margin]) => {
  const svg = document.querySelector('svg');
  const bb = svg.getBBox();
  const m = Math.max(bb.width, bb.height) * margin;
  const vb = [bb.x - m, bb.y - m, bb.width + 2 * m, bb.height + 2 * m];
  svg.setAttribute('viewBox', vb.join(' '));
  const h = Math.round(width * vb[3] / vb[2]);
  svg.setAttribute('width', width);
  svg.setAttribute('height', h);
  svg.style.display = 'block';
  return h;
}
"""


def svg_to_png(svg_path, png_path, width=1200, crop=True, margin=0.05):
    """Render an SVG file to a PNG on a white background. Returns the PNG path."""
    svg_path, png_path = Path(svg_path), Path(png_path)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 800})
        page.set_content(
            "<html><body style='margin:0;background:#fff'>"
            + svg_path.read_text(encoding="utf-8").split("?>", 1)[-1]  # drop XML prolog
            + "</body></html>"
        )
        if crop:
            height = page.evaluate(_FIT_JS, [width, margin])
        else:
            page.evaluate(f"(() => {{const s=document.querySelector('svg');"
                          f"s.setAttribute('width',{width});s.removeAttribute('height');}})()")
            height = page.evaluate("document.querySelector('svg').getBoundingClientRect().height")
        page.set_viewport_size({"width": width, "height": int(height)})
        page.locator("svg").screenshot(path=str(png_path))
        browser.close()
    return png_path


def _data_uri(png):
    return "data:image/png;base64," + base64.b64encode(Path(png).read_bytes()).decode()


def side_by_side(before_png, after_png, out_png, labels=("before", "after")):
    """Compose two PNGs next to each other with captions into out_png."""
    out_png = Path(out_png)
    html = f"""<html><body style="margin:0;background:#fff;font:bold 28px sans-serif">
    <div id="w" style="display:inline-flex;gap:24px;padding:16px">
      <figure style="margin:0;text-align:center"><figcaption>{labels[0]}</figcaption>
        <img src="{_data_uri(before_png)}" style="border:2px solid #888"></figure>
      <figure style="margin:0;text-align:center"><figcaption>{labels[1]}</figcaption>
        <img src="{_data_uri(after_png)}" style="border:2px solid #888"></figure>
    </div></body></html>"""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 2600, "height": 1200})
        page.set_content(html)
        page.wait_for_load_state("load")
        page.locator("#w").screenshot(path=str(out_png))
        browser.close()
    return out_png
