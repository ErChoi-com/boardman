/* The board's sheets as KiCad draws them, with the wires of each net coloured by its voltage and what the step is about lit. */
import { h } from "/inside.js";

const LEAST = 95, MOST = 170, ROOM = 14, MOVE_MS = 450;     // millimetres of a sheet: the closest look, the widest that can still be read, and what is left round it

const close = ([a, b, c, d], [l, t, r, u]) => [[a, b], [c, d]].some(([x, y]) => x > l - 9 && x < r + 9 && y > t - 9 && y < u + 9);     // a wire at a part's pin
// the part of a sheet that something is drawn on
function filled(s) {
  const xs = [], ys = [];
  for (const [l, t, r, b] of [...Object.values(s.parts), ...Object.values(s.wires).flat()]) { xs.push(l, r); ys.push(t, b); }
  if (!xs.length) return s.box;
  const [l, t] = [Math.min(...xs) - ROOM / 2, Math.min(...ys) - ROOM / 2];
  return [l, t, Math.max(...xs) + ROOM / 2 - l, Math.max(...ys) + ROOM / 2 - t];
}

export default class {
  constructor({ body, side, file }, ground) {
    this.ground = ground; this.side = side; this.nets = new Map(); this.parts = new Map();
    this.sheets = ground.sheets.map((s) => {
      const svg = h("svg:svg", { viewBox: s.box.join(" "), "aria-label": s.name }), under = h("svg:g", { class: "volts" }), over = h("svg:g", { class: "lit" });
      svg.append(under, h("svg:image", { href: file(s.file), x: 0, y: 0, width: s.box[2], height: s.box[3] }), over);
      const sheet = { ...s, svg, over, whole: filled(s) };
      sheet.view = sheet.whole; svg.setAttribute("viewBox", sheet.whole.join(" "));
      for (const [net, lines] of Object.entries(s.wires)) {
        const path = h("svg:path", { d: lines.map(([a, b, c, d]) => `M${a} ${b}L${c} ${d}`).join("") });
        under.append(path);
        this.nets.set(net, [...(this.nets.get(net) || []), { sheet, path, lines, ends: s.ends[net] || [] }]);
      }
      for (const [ref, box] of Object.entries(s.parts)) this.parts.set(ref, [...(this.parts.get(ref) || []), { sheet, box }]);
      this.steer(sheet);
      return sheet;
    });
    this.tabs = h("div", { class: "sheets" }, this.sheets.length > 1 ? this.sheets.map((s) => s.tab = h("button", { text: s.name, onclick: () => this.turn(s) })) : null);
    side.append(h("button", { text: "Whole sheet", onclick: () => this.fly(this.sheet, this.sheet.whole) }));
    body.append(this.tabs, ...this.sheets.map((s) => s.svg));
    this.turn(this.sheets[0]);
  }
  has(step) { return step.lit.some((p) => /^(net|part|amps):/.test(p)); }

  turn(sheet) {
    this.sheet = sheet;
    for (const s of this.sheets) { s.svg.toggleAttribute("hidden", s !== sheet); s.svg.style.display = s === sheet ? "" : "none"; if (s.tab) s.tab.setAttribute("aria-pressed", s === sheet); }
  }
  // by hand: drag moves, the wheel looks closer
  steer(sheet) {
    const svg = sheet.svg, at = (e) => { const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse()); return [p.x, p.y]; };
    let from = null;
    svg.addEventListener("pointerdown", (e) => { from = at(e); svg.setPointerCapture(e.pointerId); });
    svg.addEventListener("pointermove", (e) => { if (!from) return; const [x, y] = at(e), v = sheet.view; this.look(sheet, [v[0] + from[0] - x, v[1] + from[1] - y, v[2], v[3]]); });
    svg.addEventListener("pointerup", () => { from = null; });
    svg.addEventListener("wheel", (e) => { e.preventDefault(); const [x, y] = at(e), k = Math.exp(e.deltaY / 500), v = sheet.view; this.look(sheet, [x - (x - v[0]) * k, y - (y - v[1]) * k, v[2] * k, v[3] * k]); }, { passive: false });
  }
  look(sheet, v) { cancelAnimationFrame(sheet.flight); sheet.view = v; sheet.svg.setAttribute("viewBox", v.join(" ")); }
  fly(sheet, to) {
    const from = sheet.view, t0 = performance.now(), quiet = matchMedia("(prefers-reduced-motion:reduce)").matches;
    cancelAnimationFrame(sheet.flight);
    const step = (t) => {
      const k = quiet ? 1 : Math.min((t - t0) / MOVE_MS, 1), e = k < .5 ? 2 * k * k : 1 - 2 * (1 - k) * (1 - k);
      sheet.view = from.map((a, i) => a + (to[i] - a) * e); sheet.svg.setAttribute("viewBox", sheet.view.join(" "));
      if (k < 1) sheet.flight = requestAnimationFrame(step);
    };
    sheet.flight = requestAnimationFrame(step);
  }

  volts(v) { return v == null ? null : Array.isArray(v) ? v[0] : v; }
  show(m) {
    const top = this.ground.top, level = (net, v) => typeof v === "boolean" || m.ideal && (v === 0 || v === 1) ? v * top : this.volts(v);
    const known = new Map();
    for (const [p, v] of Object.entries(m.state)) if (p.startsWith("net:")) known.set(p.slice(4), level(p, v));
    for (const [net, rows] of this.nets) {
      const v = known.get(net);
      for (const { path } of rows) { path.setAttribute("class", v == null ? "" : "known"); if (v != null) path.style.setProperty("--v", Math.min(Math.max(v / top, 0), 1).toFixed(3)); }
    }
    for (const s of this.sheets) s.over.replaceChildren();
    const lit = m.step ? m.step.lit : [], nets = new Set(), parts = new Set();
    for (const p of lit) {
      const [head, name] = [p.slice(0, p.indexOf(":")), p.slice(p.indexOf(":") + 1)];
      if (head === "net") nets.add(name); else if (head === "part") parts.add(name); else if (head === "pin" && this.ground.pins[name]) nets.add(this.ground.pins[name]); else if (head === "amps") parts.add(name.split(" ")[0]);
    }
    const spots = [];           // {sheet, box, near: whether it is what the step is about, not the far end of a wire}
    for (const net of nets) for (const { sheet, path, lines, ends } of this.nets.get(net) || []) {
      sheet.over.append(h("svg:path", { d: path.getAttribute("d"), class: "wire" }), ...ends.map(([x, y]) => h("svg:circle", { cx: x, cy: y, r: .7 })));
      const chip = (this.parts.get(this.ground.chip) || []).find((p) => p.sheet === sheet);
      for (const [a, b, c, d] of lines) spots.push({ sheet, box: [Math.min(a, c), Math.min(b, d), Math.max(a, c), Math.max(b, d)], near: !parts.size && chip && close([a, b, c, d], chip.box) });
    }
    for (const ref of parts) for (const { sheet, box: [l, t, r, b] } of this.parts.get(ref) || []) {
      sheet.over.append(h("svg:rect", { x: l - 1.2, y: t - 1.2, width: r - l + 2.4, height: b - t + 2.4, rx: 1 }));
      spots.push({ sheet, box: [l, t, r, b], near: true });
    }
    this.side.dataset.idle = !lit.length;
    if (!spots.length) return;
    const sheet = spots.some((s) => s.sheet === this.sheet) ? this.sheet : spots[0].sheet, here = spots.filter((s) => s.sheet === sheet);
    if (sheet !== this.sheet) this.turn(sheet);
    const pane = sheet.svg.getBoundingClientRect(), shape = pane.height ? pane.width / pane.height : 1.4;
    const fit = (rows) => {
      const [l, t, r, b] = rows.reduce((x, { box: y }) => [Math.min(x[0], y[0]), Math.min(x[1], y[1]), Math.max(x[2], y[2]), Math.max(x[3], y[3])], [1e9, 1e9, -1e9, -1e9]);
      const w = Math.max(r - l + 2 * ROOM, (b - t + 2 * ROOM) * shape, LEAST);
      return [(l + r) / 2 - w / 2, (t + b) / 2 - w / shape / 2, w, w / shape];
    };
    let view = fit(here);
    if (view[2] > MOST) view = fit(here.some((s) => s.near) ? here.filter((s) => s.near) : here.slice(0, 1));
    // a flag with the volts on each net, by the piece of wire that shows
    for (const net of nets) {
      const v = known.get(net), seen = (this.nets.get(net) || []).filter((n) => n.sheet === sheet).flatMap((n) => n.lines).map(([a, b, c, d]) => [(a + c) / 2, (b + d) / 2]).filter(([x, y]) => x > view[0] && x < view[0] + view[2] && y > view[1] && y < view[1] + view[3]);
      if (v != null && seen.length) sheet.over.append(this.flag(...seen[0], `${net}  ${v.toFixed(2)} V`, view[2] / LEAST));
    }
    this.fly(sheet, view);
  }
  flag(x, y, text, size) {
    const w = text.length * 1.75 + 2;
    return h("svg:g", { class: "flag", transform: `translate(${x} ${y}) scale(${size}) translate(0 -5)` }, h("svg:path", { d: "M-1.2 1.8L0 4L1.2 1.8z" }), h("svg:rect", { x: -w / 2, y: -2.3, width: w, height: 4.2, rx: .8 }), h("svg:text", { x: 0, y: .8, text }));
  }
}
