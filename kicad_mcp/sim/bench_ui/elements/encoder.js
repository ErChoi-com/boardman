/* element {"kind":"encoder","title":"Rotary encoder","group":"Inputs","about":"Turns without an end, a step at a time: drag round it, scroll over it, or press its arrows.",
 "size":[4,4],"least":[3,3],
 "bind":{"turn":{"way":"in","takes":["turn"],"label":"Encoder"},"press":{"way":"in","takes":["switch","level"],"optional":true,"label":"Push"}},
 "props":{"steps":{"type":"number","default":20,"label":"Steps in a turn"},"colour":{"type":"colour","default":"#2c3335","label":"Knob"}},
 "fits":{"encoder":10}} */
Bench.element("encoder", {
  draw(body, me) {
    const { s, h } = Bench, w = me.wire("turn"), push = me.wire("press"), per = 360 / Math.max(1, me.props.steps);
    const dial = s("g", { "pointer-events": "none" }, s("circle", { cx: 60, cy: 60, r: 40, fill: me.props.colour }), Array.from({ length: 24 }, (_, i) => s("line", { x1: 60, y1: 20, x2: 60, y2: 25, stroke: "#fff3", "stroke-width": 2, transform: `rotate(${i * 15} 60 60)` })), s("circle", { cx: 60, cy: 32, r: 4, fill: "#fff" }));
    const node = s("g", { tabindex: 0, role: "spinbutton", "aria-label": me.cfg.title }, s("circle", { cx: 60, cy: 60, r: 54, fill: "var(--ring)" }), dial);
    const text = h("span", { class: "num", style: "font-weight:600" });
    let count = 0, sent = 0, from = null, rest = 0;
    const step = (n) => { if (!n) return; count += n; me.send(w.to, n); sent = Date.now(); paint(); };
    const paint = () => { dial.setAttribute("transform", `rotate(${count * per} 60 60)`); text.textContent = `${count > 0 ? "+" : ""}${count}`; };
    me.drag(node, (x, y, bw, bh) => {
      const a = Math.atan2(x - bw / 2, bh / 2 - y) * 180 / Math.PI;
      if (from != null) { rest += ((a - from + 540) % 360) - 180; const n = Math.trunc(rest / per); rest -= n * per; step(n); }
      from = a;
    }, () => { from = null; rest = 0; });
    node.addEventListener("wheel", (e) => { e.preventDefault(); step(e.deltaY > 0 ? -1 : 1); }, { passive: false });
    node.addEventListener("keydown", (e) => { const n = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[e.key]; if (n) { e.preventDefault(); step(n); } });
    const side = (t, n) => h("button", { text: t, "aria-label": n > 0 ? "one step up" : "one step down", style: "border:0;background:var(--well);border-radius:4px;min-width:34px;min-height:30px", onclick: () => step(n) });
    const pushed = push ? h("div", { text: "push", style: "padding:5px 9px;border-radius:14px;background:var(--cap,#4b5558);color:#fff;font-size:12px;font-weight:600" }) : null;
    const press = push ? me.press(pushed, push.to) : null;
    const svg = s("svg", { viewBox: "4 4 112 112" }, node); svg.style.cssText = "flex:1;min-height:0;width:100%";
    body.append(h("div", { style: "display:flex;flex-direction:column;flex:1;min-width:0;gap:4px" }, svg, h("div", { style: "display:flex;align-items:center;justify-content:space-between" }, side("–", -1), pushed || text, side("+", 1)), pushed ? h("div", { style: "text-align:center" }, text) : null));
    return { show() { const v = me.last(w.to); if (v != null && Date.now() - sent > 800 && !node.dataset.dragged) count = v; paint(); press?.show(me.last(push.to)); } };
  },
});
