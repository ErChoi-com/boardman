/* element {"kind":"joystick","title":"Joystick","group":"Inputs","about":"Two voltages in one: it springs back to the middle when you let go. A press on the board's stick has its own button.",
 "size":[5,5],"least":[3,4],
 "bind":{"x":{"way":"in","takes":["number"],"label":"Left and right"},"y":{"way":"in","takes":["number"],"label":"Up and down"},"press":{"way":"in","takes":["switch","level"],"optional":true,"label":"Push"}},
 "props":{"springs":{"type":"bool","default":true,"label":"Springs back"},"up":{"type":"choice","choices":["raises","lowers"],"default":"raises","label":"Up … the voltage"},"colour":{"type":"colour","default":"#2c3335","label":"Cap"}},
 "fits":{"stick":10}} */
Bench.element("joystick", {
  draw(body, me) {
    const { s, h, figure, clamp } = Bench, x = me.wire("x"), y = me.wire("y"), push = me.wire("press"), R = 46;
    const rx = me.range("x"), ry = me.range("y"), sign = me.props.up === "raises" ? -1 : 1;
    const cap = s("g", { "pointer-events": "none" }, s("circle", { r: 26, fill: "#0004", cy: 3 }), s("circle", { r: 25, fill: me.props.colour }), s("circle", { r: 17, fill: "none", stroke: "#fff3", "stroke-width": 2 }));
    const pad = s("g", { tabindex: 0, role: "application", "aria-label": `${me.cfg.title}: drag, or use the arrow keys` }, s("circle", { r: 72, fill: "var(--ring)" }), s("circle", { r: 66, fill: "#1d2224" }), s("path", { d: "M-60 0H60M0 -60V60", stroke: "#ffffff1f" }), cap);
    const svg = s("svg", { viewBox: "-74 -74 148 148" }, pad);
    const text = h("div", { class: "num", style: "font-size:12px;color:var(--ink-dim);flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }), foot = h("div", { style: "display:flex;align-items:center;gap:6px;padding-top:4px" }, text);
    const box = h("div", { style: "display:flex;flex-direction:column;flex:1;min-width:0" }, h("div", { style: "flex:1;min-height:0;display:flex" }, svg), foot);
    svg.style.cssText = "width:100%;height:100%"; body.append(box);
    let press = null, pushNode = null;
    if (push) {
      pushNode = h("div", { text: "Push", "aria-label": "Push the stick", style: "padding:5px 10px;border-radius:14px;background:var(--cap,#4b5558);color:#fff;font-size:12px;font-weight:600" });
      press = me.press(pushNode, push.to); foot.append(pushNode);
    }
    const share = (v, r) => clamp((v - r.min) / (r.max - r.min || 1), 0, 1) * 2 - 1;
    const place = (a, b) => cap.setAttribute("transform", `translate(${a * R} ${b * R})`);
    const give = (a, b) => { place(a, b); me.send(x.to, +(rx.min + (a + 1) / 2 * (rx.max - rx.min)).toFixed(4)); me.send(y.to, +(ry.min + (sign * b + 1) / 2 * (ry.max - ry.min)).toFixed(4)); };
    me.drag(pad, (px, py, w, hh) => { let a = (px - w / 2) / (w / 2) * 72 / R, b = (py - hh / 2) / (hh / 2) * 72 / R; const d = Math.hypot(a, b); if (d > 1) { a /= d; b /= d; } give(a, b); }, () => { if (me.props.springs) give(0, 0); });
    const held = new Set(), ways = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    const steer = () => { const a = [0, 0]; for (const k of held) { a[0] += ways[k][0]; a[1] += ways[k][1]; } give(...a); };
    pad.addEventListener("keydown", (e) => { if (ways[e.key]) { e.preventDefault(); if (!held.has(e.key)) { held.add(e.key); steer(); } } });
    pad.addEventListener("keyup", (e) => { if (held.delete(e.key)) steer(); });
    pad.addEventListener("blur", () => { if (held.size) { held.clear(); steer(); } });
    return { show() {
      const a = me.last(x.to), b = me.last(y.to);
      if (a == null || b == null) return;
      if (!pad.dataset.dragged && !held.size) place(share(a, rx), sign * share(b, ry));
      text.textContent = rx.unit === ry.unit ? `${(+a).toFixed(2)}, ${(+b).toFixed(2)} ${rx.unit}` : `${figure(a, rx.unit)}, ${figure(b, ry.unit)}`;
      if (press) press.show(me.last(push.to));
    } };
  },
});
