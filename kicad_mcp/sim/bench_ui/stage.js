"use strict";
/* What a page needs to put elements (elements/<kind>.js) on it: the small helpers they draw with, and handle(), what one of them gets to
   work with. Where the values come from and where the inputs go is the page's own: the bench's (bench.js) asks its server. */
const Stage = (() => {
  const SVG = "http://www.w3.org/2000/svg";
  let keys = [];                        // the keyboard's keys that press something

  function h(tag, attrs, ...children) {
    const e = tag.startsWith("svg:") ? document.createElementNS(SVG, tag.slice(4)) : document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (k === "text") e.textContent = v; else e.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) if (c != null) e.append(c);
    return e;
  }
  const s = (tag, attrs, ...children) => h("svg:" + tag, attrs, ...children);
  const clamp = (x, a, b) => Math.min(Math.max(x, a), b);
  function figure(x, unit) {            // a number as people read it: at most four figures
    if (x == null || typeof x !== "number" || !isFinite(x)) return "–";
    const a = Math.abs(x);
    let n = x, u = unit || "";
    if ((u === "V" || u === "A") && a > 0 && a < 1) { n = x * 1000; u = "m" + u; }
    if ((u === "V" || u === "A") && a > 0 && a < 1e-3) { n = x * 1e6; u = "µ" + unit; }
    const b = Math.abs(n);
    const text = Number.isInteger(n) ? String(n) : String(+n.toFixed(b >= 1000 ? 0 : b >= 100 ? 1 : b >= 10 ? 2 : 3));
    return text + (u ? (u === "%" || u.startsWith("°") ? "" : " ") + u : "");
  }
  // the least a curve's height stands for: a hundredth of the signal's range, so that a hair's breadth isn't drawn as a cliff
  const least = (is, lo, hi) => Math.max((is.max != null && is.min != null ? is.max - is.min : 0) * .01, Math.max(Math.abs(lo), Math.abs(hi)) * .01, 1e-9);
  const last = (v) => Array.isArray(v) ? v[0] : v;
  const turn = (cx, cy, r, deg) => [cx + r * Math.sin(deg * Math.PI / 180), cy - r * Math.cos(deg * Math.PI / 180)];
  function arc(cx, cy, r, from, to) {
    const [x1, y1] = turn(cx, cy, r, from), [x2, y2] = turn(cx, cy, r, to);
    return `M${x1} ${y1}A${r} ${r} 0 ${Math.abs(to - from) > 180 ? 1 : 0} ${to > from ? 1 : 0} ${x2} ${y2}`;
  }

  function wires(desk, cfg, slot) {
    const v = cfg.bind?.[slot];
    return (v == null ? [] : Array.isArray(v) ? v : [v]).map((w) => {
      w = typeof w === "string" ? { to: w } : w;
      const is = desk.joined[w.to] || { type: "none", title: w.to, wrong: "not on this board" };
      return { ...w, is, label: w.label || is.title };
    });
  }
  // presses that work with mouse, touch and keyboard, several at a time
  function press(send, node, to, { latch = false, key = "" } = {}) {
    let down = false, seen = false, since = 0, finger = false;  // down: by us; seen: what the board says, which comes a moment later
    const paint = () => { node.classList.toggle("down", down || seen); node.setAttribute("aria-pressed", down || seen); };
    const set = (on) => { if (on === down) return; down = on; since = performance.now(); if (!on) seen = false; paint(); send(to, on); };
    node.classList.add("press"); node.setAttribute("role", "button"); node.setAttribute("tabindex", "0");
    node.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      e.preventDefault(); node.classList.add("by-hand"); node.focus({ preventScroll: true });
      if (latch || e.shiftKey || node.dataset.held) { const on = !down; set(on); node.dataset.held = on && !latch ? "1" : ""; if (!node.dataset.held) delete node.dataset.held; return; }
      node.setPointerCapture(e.pointerId); finger = true; set(true);
      const up = () => { finger = false; node.removeEventListener("pointerup", up); node.removeEventListener("pointercancel", up); set(false); };
      node.addEventListener("pointerup", up); node.addEventListener("pointercancel", up);
    });
    const mine = (e) => e.key === " " || e.key === "Enter";
    node.addEventListener("keydown", (e) => { node.classList.remove("by-hand"); if (mine(e) && !e.repeat) { e.preventDefault(); latch ? set(!down) : set(true); } });
    node.addEventListener("keyup", (e) => { if (mine(e) && !latch) set(false); });
    node.addEventListener("blur", () => { if (!latch && !finger && !node.dataset.held) set(false); });      // a second finger on another key takes the focus, not the press
    if (key) keys.push({ key: key.toLowerCase(), node, set, latch, down: () => down });
    return { show: (on) => { seen = !!on; if (latch && performance.now() - since > 400) down = seen; paint(); } };
  }
  // a drag from anywhere on the node: move(x, y) in its own pixels, end() at the end. arrows: the arrow keys hold it at its edges, where it springs back
  function drag(node, move, end, { arrows = false } = {}) {
    node.classList.add("drag");
    if (arrows) steer(node, move, end);
    node.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      e.preventDefault(); node.setPointerCapture(e.pointerId); node.dataset.dragged = "1";
      const at = (ev) => { const b = node.getBoundingClientRect(); move(ev.clientX - b.left, ev.clientY - b.top, b.width, b.height, ev); };
      const up = () => { for (const n of ["pointermove", "pointerup", "pointercancel"]) node.removeEventListener(n, n === "pointermove" ? at : up); delete node.dataset.dragged; end?.(); };
      node.addEventListener("pointermove", at); node.addEventListener("pointerup", up); node.addEventListener("pointercancel", up);
      at(e);
    });
  }
  // what an element's drawing gets to work with. desk: its kinds and what the addresses are; page: {plan, send(to, value), read(to), ...}, passed on as it is
  function handle(cfg, desk, page) {
    const k = desk.kinds[cfg.kind];
    const props = {};
    for (const [n, p] of Object.entries(k.props)) props[n] = cfg.props?.[n] ?? p.default;
    return {
      ...page, cfg, props, wires: (slot) => wires(desk, cfg, slot), wire: (slot) => wires(desk, cfg, slot)[0], last: (to) => last(page.read(to)),
      // a slot's range and unit: what is set on the element, else what the signal says
      range: (slot = "value") => {
        const is = wires(desk, cfg, slot)[0]?.is || {};
        return { min: props.min ?? is.min ?? 0, max: props.max ?? is.max ?? 100, unit: props.unit ?? is.unit ?? "" };
      },
      press: (node, to, how) => press(page.send, node, to, how), drag,
    };
  }
  // the arrow keys as a thumb on a stick: held, it stands at that edge; two of them, in the corner between
  function steer(node, move, end) {
    const held = new Set(), WAY = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    const go = () => { const [x, y] = [...held].reduce(([a, b], k) => [a + WAY[k][0], b + WAY[k][1]], [0, 0]); node.dataset.dragged = "1"; move(x + 1, y + 1, 2, 2); };
    const rest = () => { held.clear(); if (node.dataset.dragged) { delete node.dataset.dragged; end?.(); } };
    node.setAttribute("tabindex", "0");
    node.addEventListener("keydown", (e) => { if (!WAY[e.key]) return; e.preventDefault(); if (!e.repeat) { held.add(e.key); go(); } });
    node.addEventListener("keyup", (e) => { if (!held.delete(e.key)) return; e.preventDefault(); held.size ? go() : rest(); });
    node.addEventListener("blur", rest);
  }
  function onKey(e, on) {
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName) || e.ctrlKey || e.metaKey || e.altKey || e.repeat || document.body.classList.contains("arranging")) return;
    for (const k of keys) if (k.key === e.key.toLowerCase()) { e.preventDefault(); if (k.latch) { if (on) k.set(!k.down()); } else k.set(on); }
  }
  addEventListener("keydown", (e) => onKey(e, true));
  addEventListener("keyup", (e) => onKey(e, false));

  return { h, s, clamp, figure, last, least, turn, arc, wires, handle, press, drag, tidy: () => { keys = keys.filter((x) => x.node.isConnected); } };      // tidy(): once something was taken off the page
})();
